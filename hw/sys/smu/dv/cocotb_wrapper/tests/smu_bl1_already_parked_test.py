# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMU first-stage boot with hart 0 already parked by the SMC Boot ROM."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_bl1_boot_checks import BOOT_STATUSES, SmuBl1Boot
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_bl1_already_parked_test(smu_base_test):
    """+smc_park_with_manifest: the ROM parks hart 0 with the manifest, so SEP BL1 does not ask
    and pulses hart 0 only to release it."""

    async def run_scenario(self) -> None:
        boot = SmuBl1Boot.start(self, "smu_bl1_non_secure_image", "SMU_BL1_ALREADY_PARKED_OK")
        statuses = ["SMC_ALREADY_PARKED" if s == "SMC_PARK_REQUESTED" else s for s in BOOT_STATUSES]
        await boot.judge_completed(
            statuses=statuses, forbidden=("SMC_PARK_REQUESTED", "WARN_PARK_FORCED"), pulses=1
        )
