# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""What an SMU first-stage boot must leave behind, for the RTL bench checks and the smu-vp judges.

Both read the same inputs: the SEP BL1 and SMC BL1 headers, ``scenario_addrs.txt`` and the
payload configurations ``make -C hw/sys/smu/bl1 images`` writes. Slot 2's expected value is
computed here from the packed SMC BL1 bytes, independently of SEP BL1.
"""

from __future__ import annotations

import hashlib
import re
import struct
from dataclasses import dataclass
from pathlib import Path

import yaml

SMU_BL1_DIR = Path(__file__).resolve().parents[1]

# SEP BL1 posts its status under this firmware ID.
BL1_FW_ID = 0x02
SMC_BL1_TYPE = b"OCAHSMC BLSTAGE1"
DIGEST_BYTES = 32
RECORD_KIND_STAGED = 1
RECORD_KIND_FAILURE = 2

# Every step of a boot that parks hart 0 on request, in posting order.
BOOT_STATUSES = (
    "STARTED",
    "WARM_HANDLER_ARMED",
    "HANDOFF_OK",
    "SECURE_STATE_OK",
    "ZONES_OK",
    "IMAGE_LOCATED",
    "SMC_PARK_REQUESTED",
    "SMC_PARKED",
    "STAGED_VERIFIED",
    "MEASURED",
    "SECURE_STATE_RECHECKED",
    "FILTER_OPEN",
    "RELEASED",
    "CHALLENGE_SENT",
    "CONFIRMED",
    "REHASH_OK",
    "VECTOR_RESTORED",
    "DONE",
)

_DEFINE_RE = re.compile(r"^#define\s+(?P<name>\w+)\s+\(?(?P<value>0x[0-9a-fA-F]+|\d+)u?\)?\b")


def header_defines(path: Path, prefix: str) -> dict[str, int]:
    """A C header's ``#define <prefix>* <number>`` values, keyed without the prefix."""
    values = {}
    for line in Path(path).read_text().splitlines():
        match = _DEFINE_RE.match(line.strip())
        if match and match.group("name").startswith(prefix):
            values[match.group("name")[len(prefix) :]] = int(match.group("value"), 0)
    return values


def read_addresses(path: Path) -> dict[str, int]:
    """The ``NAME 0xVALUE`` lines the image build writes to ``scenario_addrs.txt``."""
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


def smc_image(image_dir: Path, name: str) -> SmcImage:
    """The SMC BL1 boot image ``name`` carries, read from the payload configuration it was
    packed from. Its paths are relative to hw/sys/smu/bl1."""
    payload = yaml.safe_load((Path(image_dir) / f"{name}.payload.yaml").read_text())
    entry = next(e for e in payload["payload_images"] if e["type"].encode() == SMC_BL1_TYPE)
    data = (SMU_BL1_DIR / entry["path"]).read_bytes()
    return SmcImage(SMC_BL1_TYPE, entry["load_addr"], entry.get("entry_point", 0), data)


def smc_record(image: SmcImage, kind: int, error: int = 0) -> bytes:
    """The 76-byte slot-2 record: a staged image, or a failure after its release."""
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
