# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

"""Post-run judges for the SMU boot: SEP BL1 status, its debug report, and the SMC console.

SEP BL1 posts its status values under firmware ID 2, which smu-vp names from
``sep_bl1_status.h``: ``[SEP_STATUS] - BL1 <severity> 0x<value> SEP_BL1_<NAME>``. A debug
build of SEP BL1 also prints a report on its console just before it writes the verdict, one
``BL1_<KEY>=<value>`` line per item; the platform has no memory peek, so this is how a
scenario sees ``bl1_state``, the detail word and ``RESET_CTRL``:

* ``BL1_ERROR``, ``BL1_DETAIL``, ``BL1_WARNINGS``: ``bl1_state.error``, ``.detail`` and
  ``.warnings``;
* ``BL1_RESET_CTRL``: the SMC ``RESET_CTRL`` as read last;
* ``BL1_BL0_PCR0``, ``BL1_BL0_PCR1``: ``bl0_state``'s measurement slots as BL1 stops;
* ``BL1_PCR0`` to ``BL1_PCR2``: ``bl1_state.soft_pcr``, 64 hex digits each;
* ``BL1_RECORD_KIND``: the kind of the record last extended into slot 2.

The SMC side prints on ``[SMC_VCONSOLE]``: the SMC Boot ROM and, in debug builds, SMC BL1.
"""

from __future__ import annotations

import hashlib
import re
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from sepvp.judges import (
    JudgeError,
    _check_process,
    _judge_verdict,
    _match_ordered,
    _tail,
    console_tokens,
)
from sepvp.run_result import RunResult

_BL1_STATUS_RE = re.compile(
    r"^\[SEP_STATUS\]\s+-\s+BL1\s+\S+\s+0x[0-9a-fA-F]{4}\s+SEP_BL1_(?P<name>\w+)\s*$"
)
_SMC_CONSOLE_PREFIX = "[SMC_VCONSOLE] "
_REPORT_RE = re.compile(r"^(?P<key>BL1_[A-Z0-9_]+)=(?P<value>\S+)$")
_DEFINE_RE = re.compile(r"^#define\s+(?P<name>\w+)\s+(?P<value>0x[0-9a-fA-F]+|\d+)u?\b")

DIGEST_BYTES = 32
RECORD_KIND_STAGED = 1
RECORD_KIND_FAILURE = 2


def bl1_statuses(raw: str) -> list[str]:
    """SEP BL1 status names in posting order, without the ``SEP_BL1_`` prefix."""
    names = []
    for line in raw.splitlines():
        match = _BL1_STATUS_RE.match(line.strip())
        if match:
            names.append(match.group("name"))
    return names


def smc_console(raw: str) -> list[str]:
    """``[SMC_VCONSOLE]`` payloads in order."""
    return [
        line.strip()[len(_SMC_CONSOLE_PREFIX) :]
        for line in raw.splitlines()
        if line.strip().startswith(_SMC_CONSOLE_PREFIX)
    ]


def bl1_report(raw: str) -> dict[str, str]:
    """SEP BL1's report lines; a key printed twice keeps its last value."""
    report = {}
    for token in console_tokens(raw):
        match = _REPORT_RE.match(token)
        if match:
            report[match.group("key")] = match.group("value").lower()
    return report


def header_defines(path: Path, prefix: str) -> dict[str, int]:
    """The ``#define <prefix>* <number>`` lines of a C header."""
    values = {}
    for line in Path(path).read_text().splitlines():
        match = _DEFINE_RE.match(line.strip())
        if match and match.group("name").startswith(prefix):
            values[match.group("name")] = int(match.group("value"), 0)
    return values


def read_addresses(path: Path) -> dict[str, int]:
    """The ``NAME 0xVALUE`` lines the SMU image build writes to ``scenario_addrs.txt``."""
    addresses = {}
    for line in Path(path).read_text().splitlines():
        if line.strip():
            name, value = line.split()
            addresses[name] = int(value, 16)
    return addresses


@dataclass(frozen=True)
class SmcImage:
    """The SMC BL1 image as its TOC entry describes it."""

    type: bytes
    load_addr: int
    entry_point: int
    data: bytes


def smc_record(image: SmcImage, kind: int, error: int = 0) -> bytes:
    """The 76-byte slot-2 record: a staged image, or a post-release failure."""
    digest = (
        hashlib.sha256(image.data).digest() if kind == RECORD_KIND_STAGED else bytes(DIGEST_BYTES)
    )
    return struct.pack(
        "<16sQQII32sI",
        image.type,
        image.load_addr,
        image.entry_point,
        len(image.data),
        kind,
        digest,
        error,
    )


def pcr_extend(pcr: bytes, record: bytes) -> bytes:
    """``SHA256(pcr || SHA256(record))``, the SEP ROM's soft-PCR construction."""
    return hashlib.sha256(pcr + hashlib.sha256(record).digest()).digest()


def slot2_staged(image: SmcImage) -> bytes:
    return pcr_extend(bytes(DIGEST_BYTES), smc_record(image, RECORD_KIND_STAGED))


def slot2_failed_after_release(image: SmcImage, error: int) -> bytes:
    return pcr_extend(slot2_staged(image), smc_record(image, RECORD_KIND_FAILURE, error))


def _report_value(report: Mapping[str, str], key: str) -> str:
    if key not in report:
        raise JudgeError(f"SEP BL1 report has no {key}; report: {dict(report)}")
    return report[key]


def _same(key: str, actual: str, wanted) -> bool:
    if isinstance(wanted, bytes):
        return actual == wanted.hex()
    if isinstance(wanted, int):
        try:
            return int(actual, 16) == wanted
        except ValueError:
            raise JudgeError(f"SEP BL1 report {key}={actual} is not a number") from None
    return actual == str(wanted).lower()


def judge_smu_boot(
    result: RunResult,
    *,
    verdict: str,
    expect_status: Sequence[str] = (),
    forbid_status: Sequence[str] = (),
    expect_smc: Sequence[str] = (),
    smc_counts: Mapping[str, int] | None = None,
    report: Mapping[str, object] | None = None,
    same_in_report: Sequence[tuple[str, str]] = (),
) -> None:
    """Raise :class:`JudgeError` unless the run meets the scenario.

    ``verdict`` is ``PASSED`` or ``FAILED``. ``expect_status`` is an ordered subsequence of
    BL1 status names; ``expect_smc`` likewise of SMC console lines. ``report`` maps report
    keys to an int, digest bytes or string; ``same_in_report`` pairs keys that must agree.
    """
    statuses = bl1_statuses(result.output)
    if result.firmware_verdict not in (None, verdict):
        raise JudgeError(
            f"firmware reported {result.firmware_verdict}, expected {verdict}; "
            f"SEP BL1 statuses: {_tail(statuses)}"
        )
    _check_process(result, verdict)
    _judge_verdict(result, verdict)
    if not statuses:
        raise JudgeError("SEP BL1 posted no status")
    for name in forbid_status:
        if name in statuses:
            raise JudgeError(f"forbidden SEP BL1 status {name}; statuses: {_tail(statuses)}")
    try:
        _match_ordered(statuses, expect_status, "SEP BL1 status")
    except JudgeError as error:
        raise JudgeError(f"{error}; statuses: {_tail(statuses)}") from None
    smc = smc_console(result.output)
    try:
        _match_ordered(smc, expect_smc, "SMC console line")
    except JudgeError as error:
        raise JudgeError(f"{error}; SMC console: {_tail(smc)}") from None
    for line, wanted in (smc_counts or {}).items():
        if smc.count(line) != wanted:
            raise JudgeError(
                f"SMC console {line!r} appeared {smc.count(line)} time(s), expected {wanted}"
            )
    found = bl1_report(result.output)
    for key, wanted in (report or {}).items():
        actual = _report_value(found, key)
        if not _same(key, actual, wanted):
            shown = wanted.hex() if isinstance(wanted, bytes) else wanted
            raise JudgeError(f"SEP BL1 report {key}={actual}, expected {shown}")
    for left, right in same_in_report:
        if _report_value(found, left) != _report_value(found, right):
            raise JudgeError(
                f"SEP BL1 report {left}={found[left]} differs from {right}={found[right]}"
            )
