# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU first-stage boot where SMC BL1 never confirms."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_bl1_boot_checks import SmuBl1Boot
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_bl1_confirm_timeout_test(smu_base_test):
    """The silent SMC BL1 fixture, with SEP BL1's confirmation limit shortened: SEP BL1 times
    out, holds hart 0 in reset and extends a failure record into slot 2."""

    async def run_scenario(self) -> None:
        boot = SmuBl1Boot.start(
            self, "smu_bl1_silent_non_secure_image", "SMU_BL1_CONFIRM_TIMEOUT_OK"
        )
        await boot.judge_failed(
            "ERR_CONFIRM_TIMEOUT", released=True, before=("RELEASED", "CHALLENGE_SENT")
        )
