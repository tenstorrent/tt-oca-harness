# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP accesses to SMC CPU_CTRL and SMC SRAM complete while SMC hart 0 is held and pulsed."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_cpu_ctrl_core_reset_access_seq import SmuCpuCtrlCoreResetAccessSeq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_cpu_ctrl_core_reset_access_test(smu_base_test):
    """Require every access of the image to complete within the per-step bound."""

    async def run_scenario(self) -> None:
        await SmuCpuCtrlCoreResetAccessSeq(self).run()
