# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU first-stage boot where SEP BL1 has to force the park."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_bl1_boot_checks import BOOT_STATUSES, SmuBl1Boot
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_bl1_park_forced_test(smu_base_test):
    """+smc_drop_park_request: the ROM never sees the request, so SEP BL1 (short park limit)
    holds hart 0 in reset and releases it from the hold: no pulse."""

    async def run_scenario(self) -> None:
        boot = SmuBl1Boot.start(
            self, "smu_bl1_park_short_non_secure_image", "SMU_BL1_PARK_FORCED_OK"
        )
        statuses = list(BOOT_STATUSES)
        statuses.insert(statuses.index("SMC_PARKED"), "WARN_PARK_FORCED")
        await boot.judge_completed(statuses=statuses, forbidden=("SMC_ALREADY_PARKED",), pulses=0)
