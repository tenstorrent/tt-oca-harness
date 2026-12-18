# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A reserved REQUIRED_ALGS cohort bit halts the boot on the first slot.

``sep_efuse_lc_prod_required_algs_rsvd.toml`` sets ``chiplet_algs`` bit 2, which this ROM
does not implement. The device's demand is then unknown and no other slot can resolve
it, so with secure boot in force the ROM reports ERROR ``SIGNATURE_POSTURE_INVALID`` and
INFO_EXT the cohort value, and halts on ``ROM_ERR_SIGNATURE_POSTURE`` without refusing
the slot or reading the backup.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_required_algs_base import CLASSICAL_IMAGE, sep_required_algs_base


@pyuvm.test()
class sep_required_algs_rsvd_halt_test(sep_required_algs_base):
    """chiplet_algs = 0x4 -> SIGNATURE_POSTURE_INVALID halt, no backup."""

    flash_image = CLASSICAL_IMAGE
    expected_fuses = {"REQUIRED_ALGS": 0x4}

    async def run_scenario(self) -> None:
        self.expect_halt(0x4)
        await super().run_scenario()
