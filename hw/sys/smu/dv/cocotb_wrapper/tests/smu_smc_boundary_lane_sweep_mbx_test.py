# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_smc_boundary_lane_sweep_mbx_test - every outbound mailbox interrupt lane.

The mailbox leg of the SMC boundary lane sweep: each of the 32 outbound
mailboxes raises its own smc_ext_mailbox_interrupts_o bit through IRQEN.WTIRQ
and an outbound push, and clearing IRQEN retires that bit alone.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_smc_boundary_lane_sweep_mbx_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_smc_boundary_lane_sweep_seq import (
    LEG_MBX_IRQ,
    smu_smc_boundary_lane_sweep_seq,
)
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_smc_boundary_lane_sweep_mbx_test(smu_base_test):
    """Per-lane sweep of the SMC outbound mailbox interrupt lanes."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        await smu_smc_boundary_lane_sweep_seq(self, legs=(LEG_MBX_IRQ,)).run()
