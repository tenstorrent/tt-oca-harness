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

import importlib.util
import re
import sys
from collections.abc import Mapping, Sequence

from sepvp.judges import (
    JudgeError,
    _check_process,
    _judge_verdict,
    _match_ordered,
    _tail,
    console_tokens,
)
from sepvp.paths import OCAH_ROOT
from sepvp.run_result import RunResult


def _load_bl1_expect():
    path = OCAH_ROOT / "hw/sys/smu/bl1/test/bl1_expect.py"
    spec = importlib.util.spec_from_file_location("bl1_expect", path)
    module = importlib.util.module_from_spec(spec)
    # Registered first: a dataclass looks its module up while the module runs.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


# The expectations shared with the RTL bench's checks.
bl1_expect = _load_bl1_expect()
BOOT_STATUSES = bl1_expect.BOOT_STATUSES
BL1_FW_ID = bl1_expect.BL1_FW_ID
RECORD_KIND_FAILURE = bl1_expect.RECORD_KIND_FAILURE
RECORD_KIND_STAGED = bl1_expect.RECORD_KIND_STAGED
SmcImage = bl1_expect.SmcImage
header_defines = bl1_expect.header_defines
pcr_extend = bl1_expect.pcr_extend
read_addresses = bl1_expect.read_addresses
slot2_failed_after_release = bl1_expect.slot2_failed_after_release
slot2_staged = bl1_expect.slot2_staged
smc_image = bl1_expect.smc_image
smc_record = bl1_expect.smc_record

_BL1_STATUS_RE = re.compile(
    r"^\[SEP_STATUS\]\s+-\s+BL1\s+\S+\s+0x[0-9a-fA-F]{4}\s+SEP_BL1_(?P<name>\w+)\s*$"
)
_SMC_CONSOLE_PREFIX = "[SMC_VCONSOLE] "
_REPORT_RE = re.compile(r"^(?P<key>BL1_[A-Z0-9_]+)=(?P<value>\S+)$")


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
