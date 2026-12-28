# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Secure SMU boot from SMC SRAM: both production ROMs, then SEP BL1 releases SMC BL1."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_bl1_boot_checks import SmuBl1Boot
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_secure_boot_bl1_smc_sram_test(smu_base_test):
    """PROD fuses and the signed image: SEP BL1 parks hart 0 on request, stages and measures
    SMC BL1, releases it and receives its confirmation."""

    async def run_scenario(self) -> None:
        boot = SmuBl1Boot.start(self, "smu_bl1_image", "SMU_BL1_SECURE_BOOT_OK")
        await boot.judge_completed(
            forbidden=(
                "WARN_NOT_SECURE",
                "WARN_LIFECYCLE",
                "SMC_ALREADY_PARKED",
                "WARN_PARK_FORCED",
            )
        )
