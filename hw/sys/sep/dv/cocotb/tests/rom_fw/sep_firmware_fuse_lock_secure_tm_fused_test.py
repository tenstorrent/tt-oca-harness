# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fuse lock in secure test mode with the six secret read locks fused: the ROM boots BL1.

Secure test mode refuses every LOCKS write with SLVERR. The preload fuses the six bits the
ROM sets, so the ROM has nothing to write and the boot reaches BL1 as in
``sep_firmware_fuse_lock_secure_test_dev_test``, with BL1's locked reads still faulting.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.sep_efuse_test_lib import StrapHold
from rom_fw.sep_fuse_lock_base import (
    EFUSE_DIR,
    FUSE_SECRET_READ_LOCK_MASK,
    LC_RAW_TEST_DEV,
    sep_fuse_lock_base,
)


@pyuvm.test()
class sep_firmware_fuse_lock_secure_tm_fused_test(StrapHold, sep_fuse_lock_base):
    """TEST_DEV + SECURE_TM=1 + read locks fused -> no LOCKS write, BL1 runs."""

    _strap = 1
    efuse_preload = EFUSE_DIR / "sep_efuse_lc_test_dev_secret_read_locks.toml"
    expected_lc_raw = LC_RAW_TEST_DEV
    expected_sboot_dis = 0
    fused_locks = FUSE_SECRET_READ_LOCK_MASK

    def check_transport(self, console: list[str], flash) -> None:
        super().check_transport(console, flash)
        secure_tm = self.rd(cocotb.top.secure_tm_o)
        assert secure_tm == 1, f"secure_tm_o reads {secure_tm} at the end of the boot, want 1"
        self.logger.info("CHK-SECURE-TM PASS: secure_tm_o=1 through the BL1 hand-off")
