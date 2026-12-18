# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A read-locked REQUIRED_ALGS halts the boot on the first slot.

``sep_efuse_lc_prod_required_algs_locked.toml`` sets ``LOCKS.required_algs_read_lock``
(bit 45) with ``chiplet_algs`` clear, so only the lock can explain the outcome. A locked
field cannot report what the device demands, so with secure boot in force the ROM
reports ERROR ``SIGNATURE_POSTURE_INVALID`` and INFO_EXT the lock bit position, and halts
on ``ROM_ERR_SIGNATURE_POSTURE`` without refusing the slot or reading the backup.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_required_algs_base import CLASSICAL_IMAGE, sep_required_algs_base

_REQUIRED_ALGS_READ_LOCK_BIT = 45


@pyuvm.test()
class sep_required_algs_locked_halt_test(sep_required_algs_base):
    """REQUIRED_ALGS read-locked -> SIGNATURE_POSTURE_INVALID halt, no backup."""

    flash_image = CLASSICAL_IMAGE
    expected_fuses = {"LOCKS": 1 << _REQUIRED_ALGS_READ_LOCK_BIT, "REQUIRED_ALGS": 0}

    async def run_scenario(self) -> None:
        self.expect_halt(_REQUIRED_ALGS_READ_LOCK_BIT)
        await super().run_scenario()
