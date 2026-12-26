# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fuse lock in secure test mode with the read locks clear: the ROM stops at the LOCKS write.

Secure test mode keeps the read locks in force but refuses every LOCKS write with SLVERR,
which VeeR-EL2 takes as a store-bus-error NMI. With the six bits clear the secrets would be
readable by BL1, so the boot must not reach it: the ROM's LOCKS write faults, the trap
handler reports the LOCKS address and the verdict is a failure. LOCKS stays as staged.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env import sep_oca_console as oc
from env.sep_efuse_test_lib import StrapHold
from rom_fw.sep_fuse_lock_base import (
    BL1_COPIED,
    BL1_JUMP,
    BL1_MARKER,
    BOOT_FAILURE_TOKENS,
    CRYPTO_MARKERS,
    EFUSE_DIR,
    FUSE_SECRETS_LOCKED,
    FUSE_SECRETS_NOT_LOCKED,
    LC_MARKERS,
    LC_RAW_TEST_DEV,
    MANIFEST_OK,
    PAYLOAD_OK,
    SBOOT_DIS_MARKERS,
    lc_raw_echo,
    sep_fuse_lock_base,
)
from rom_fw.sep_rom_ot_dma_boot_test import sep_rom_ot_dma_boot_test
from sep_reg_meta import sym

_LOCKS_OFFSET = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_REG_OFFSET")
_LOCKS_ADDR = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REG_MAP_BASE_ADDR") + _LOCKS_OFFSET
# efuse_shadow_probe_o puts OTP word i at bits 32*i; LOCKS[31:0] is word 0.
_LOCKS_WORD = _LOCKS_OFFSET // 4
TRAP = "TRAP H0"
LOCKS_FAULT = f"DSEAC=0x{_LOCKS_ADDR:08x}"


@pyuvm.test()
class sep_firmware_fuse_lock_secure_tm_unfused_test(StrapHold, sep_fuse_lock_base):
    """TEST_DEV + SECURE_TM=1 + read locks clear -> LOCKS write faults, no BL1."""

    _strap = 1
    efuse_preload = EFUSE_DIR / "sep_efuse_lc_test_dev_secrets.toml"
    expected_lc_raw = LC_RAW_TEST_DEV
    expected_sboot_dis = 0

    @classmethod
    def _required(cls) -> tuple[str, ...]:
        return (
            sep_rom_ot_dma_boot_test.required_markers
            + (lc_raw_echo(cls.expected_lc_raw), LC_MARKERS[cls.expected_lc_raw])
            + (SBOOT_DIS_MARKERS[cls.expected_sboot_dis],)
            + CRYPTO_MARKERS
            + (MANIFEST_OK, TRAP, LOCKS_FAULT)
        )

    @classmethod
    def _forbidden(cls) -> tuple[str, ...]:
        return (
            sep_rom_ot_dma_boot_test.forbidden_markers
            + (FUSE_SECRETS_LOCKED, FUSE_SECRETS_NOT_LOCKED, BL1_COPIED, BL1_JUMP, BL1_MARKER)
            + BOOT_FAILURE_TOKENS
        )

    @classmethod
    def _attempt_ordered(cls) -> tuple[str, ...]:
        return ("OCA_BODY=", "MFST_VER=") + CRYPTO_MARKERS + (MANIFEST_OK, PAYLOAD_OK, TRAP)

    async def run_boot(self) -> None:
        # Set here, not in build_phase: the scoreboard's own build_phase sets it back.
        self.sb.expect_fw_pass = False
        await super().run_boot()

    def check_transport(self, console: list[str], flash) -> None:
        attempts = oc.split_attempts(console)
        assert len(attempts) == 1, (
            f"{len(attempts)} slot attempts, expected the primary only: an accepted slot "
            f"ends the slot loop before the lock. Console: {console}"
        )
        oc.assert_attempt(
            attempts[0],
            error=None,
            stage="accepted",
            ordered=self._attempt_ordered(),
            absent=self._attempt_absent(),
        )
        i_trap = next(i for i, line in enumerate(console) if oc.count([line], TRAP))
        assert any(oc.count([line], LOCKS_FAULT) for line in console[i_trap:]), (
            f"the trap did not report {LOCKS_FAULT}: the fault is not the LOCKS write. "
            f"Console: {console}"
        )
        self.logger.info("CHK-LOCKS-FAULT PASS: the boot trapped with %s", LOCKS_FAULT)

        probe = self.rd(cocotb.top.efuse_shadow_probe_o)
        locks_lo = (probe >> (32 * _LOCKS_WORD)) & 0xFFFF_FFFF
        assert locks_lo == 0, (
            f"LOCKS[31:0] reads 0x{locks_lo:08x}, expected 0: secure test mode must refuse "
            f"the ROM's write"
        )
        secure_tm = self.rd(cocotb.top.secure_tm_o)
        assert secure_tm == 1, f"secure_tm_o reads {secure_tm} at the end of the boot, want 1"
        self.logger.info("CHK-LOCKS-REFUSED PASS: LOCKS[31:0]=0 and secure_tm_o=1 after the trap")
