# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An Adams Bridge that drops the ML-DSA verify command halts the boot, not the slot.

``+sep_abr_cmd_drop`` holds the command Adams Bridge decodes at NONE for the whole
run, so the VERIFY the ROM issues while it validates the primary of
``oca_mldsa87_boot.bin`` never starts; the ROM issues no other ML-DSA command. The
accelerator never preloads ``MLDSA_VERIFY_RES``, so the driver stops at its preload
check with ``ABR_DRV_ERR_STATE``. That is a device fault, not a bad signature: the
backup is verified by the same engine, so trying it cannot recover the boot.

The ROM must report ERROR ``SEP_MSG_CRYPTO_HW_FAULT``, INFO_EXT engine ``ROM_ENGINE_ABR``
and INFO_EXT the driver's code, then halt on ``ROM_ERR_CRYPTO_HW_FAULT_ABR`` with a
FAIL verdict, without reporting the primary as refused or reading the backup. The
halt locks the fuse secrets and clears the staging SRAM first. Both are read from the
bench after the halt, against a control taken while the slot was being validated:
the read locks are still clear at ``CHECK_MANIFEST_HASH``, and SRAM holds the staged
manifest when ``CRYPTO_HW_FAULT`` is reported.
"""

from __future__ import annotations

import re
from pathlib import Path

import cocotb
import pyuvm
from env import sep_mem_backdoor as mem
from rom_fw.sep_fuse_lock_base import FUSE_SECRET_READ_LOCK_MASK
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    msg,
    sep_mldsa87_boot_base,
    status_word,
)
from sep_reg_meta import sym

_INCLUDE = Path(__file__).resolve().parents[4] / "bootrom" / "prod" / "include"
# efuse_shadow_probe_o puts OTP word i at bits 32*i; LOCKS[31:0] is word 0.
_LOCKS_WORD = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_REG_OFFSET") // 4
_MAX_REPORT = 8


def _c_value(header: str, name: str) -> int:
    """An enumerator or a ``#define`` with an integer value, by name."""
    text = (_INCLUDE / header).read_text()
    m = re.search(
        rf"^\s*(?:#define\s+{name}\s+|{name}\s*=\s*)\(?\s*(-?(?:0[xX][0-9a-fA-F]+|\d+))u?\s*\)?",
        text,
        re.M,
    )
    assert m is not None, f"{header} does not define {name}"
    return int(m.group(1), 0)


_ENGINE_ABR = _c_value("errors.h", "ROM_ENGINE_ABR")
_ERR_STATE = _c_value("abr_driver.h", "ABR_DRV_ERR_STATE")
_TERMINAL = _c_value("errors.h", "ROM_ERR_CRYPTO_HW_FAULT_ABR")

_CHECK_HASH = status_word("INFO", msg("CHECK_MANIFEST_HASH"))
_HW_FAULT = status_word("ERROR", msg("CRYPTO_HW_FAULT"))
_FAULT_SEQUENCE = [
    _HW_FAULT,
    status_word("INFO_EXT", _ENGINE_ABR),
    status_word("INFO_EXT", _ERR_STATE & 0xFFFF),
    status_word("ERROR", _TERMINAL),
]


@pyuvm.test()
class sep_mldsa87_abr_cmd_drop_test(sep_mldsa87_boot_base):
    """VERIFY dropped -> CRYPTO_HW_FAULT (ABR, ERR_STATE) halt, no backup, secrets locked."""

    halts = True
    required_markers = ("MANIFEST_SRC=0x00001000", "PUBK_AUTHORIZED")
    # The halt itself ends the boot, so NEVER's boot-failure markers are not forbidden.
    forbidden_markers = (
        "RSA_EXEC",
        "RSA_VERIFY_OK",
        "SBOOT_OFF",
        "MANIFEST_ERR=",
        "MANIFEST_BACKUP",
        BACKUP_SRC,
        "MLDSA_VERIFY_OK",
        "MANIFEST_OK",
    )
    marker_counts = {"MANIFEST_PRIMARY": 1, "PUBK_AUTHORIZED": 1}
    expected_status = _FAULT_SEQUENCE
    # The fault is the device's, so no slot is reported as refused.
    forbidden_status = (status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),)
    abr_cmds_total = 0

    _locks_during: int | None = None
    _sram_during: int | None = None

    def _locks(self) -> int:
        probe = self.rd(cocotb.top.efuse_shadow_probe_o)
        return (probe >> (32 * _LOCKS_WORD)) & 0xFFFF_FFFF

    def _nonzero_sram(self) -> tuple[int, list[tuple[int, int]]]:
        array = mem.sram_array()
        count = 0
        sample: list[tuple[int, int]] = []
        for i in range(mem.SRAM_WORDS):
            value = int(array[i].value) & mem.SRAM_DATA_MASK
            if value:
                count += 1
                if len(sample) < _MAX_REPORT:
                    sample.append((i, value))
        return count, sample

    def on_status(self, status: int) -> None:
        if status == _CHECK_HASH and self._locks_during is None:
            self._locks_during = self._locks()
        elif status == _HW_FAULT and self._sram_during is None:
            self._sram_during, _ = self._nonzero_sram()

    def check_halt(self, console: list[str]) -> None:
        # CHK-MLDSA-FUSE-LOCK: the halt closed the secret read window it found open.
        assert self._locks_during is not None, "CHECK_MANIFEST_HASH was never reported"
        assert self._locks_during & FUSE_SECRET_READ_LOCK_MASK == 0, (
            f"LOCKS was 0x{self._locks_during:08x} while the slot was validated: the "
            f"secret read locks were already set, so the halt's lock proves nothing"
        )
        locks = self._locks()
        assert locks & FUSE_SECRET_READ_LOCK_MASK == FUSE_SECRET_READ_LOCK_MASK, (
            f"LOCKS reads 0x{locks:08x} after the halt; the secret read locks "
            f"0x{FUSE_SECRET_READ_LOCK_MASK:08x} are not all set"
        )
        self.logger.info(
            "CHK-MLDSA-FUSE-LOCK PASS: LOCKS 0x%08x during validation, 0x%08x after the halt",
            self._locks_during,
            locks,
        )

        # CHK-MLDSA-SRAM-CLEAR: the staged manifest was in SRAM at the fault and is gone.
        assert self._sram_during, (
            f"SRAM held {self._sram_during} non-zero words when CRYPTO_HW_FAULT was "
            f"reported; with nothing staged, an all-zero SRAM after the halt proves nothing"
        )
        left, sample = self._nonzero_sram()
        assert left == 0, (
            f"{left} SRAM words are non-zero after the halt, for example "
            f"{[(hex(i), hex(v)) for i, v in sample]}"
        )
        self.logger.info(
            "CHK-MLDSA-SRAM-CLEAR PASS: %d non-zero words at the fault, 0 after the halt",
            self._sram_during,
        )


sep_mldsa87_abr_cmd_drop_test.check_contract()
