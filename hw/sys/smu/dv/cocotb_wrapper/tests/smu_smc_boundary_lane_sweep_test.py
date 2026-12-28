# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_smc_boundary_lane_sweep_test - every lane of the SMC-facing wrapper buses.

Extends what smu_smc_boundary_io_test proves on one or two lanes to all of
them. This leaf takes the 256 external interrupt lanes on the SMC CPU
interrupt vector, the 32 isolation-request and 32 subsystem-configuration
lanes of the reset unit, and the four UART interrupt lanes. The 32 outbound
mailbox interrupt lanes are in smu_smc_boundary_lane_sweep_mbx_test, and the
67 GPIO pads in smu_smc_boundary_lane_sweep_gpio_lo_test and
smu_smc_boundary_lane_sweep_gpio_hi_test. Each lane is driven both ways, each
compare reads a DUT-produced value, and each aggregate names the lane count it
expects.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_smc_boundary_lane_sweep_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_smc_boundary_lane_sweep_seq import (
    LEG_EXT_IRQ,
    LEG_ISOLATE_REQ,
    LEG_SS_CONFIG,
    LEG_UART_IRQ,
    smu_smc_boundary_lane_sweep_seq,
)
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_smc_boundary_lane_sweep_test(smu_base_test):
    """Per-lane sweep of the interrupt, reset-unit and UART lanes of the SMC boundary."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        await smu_smc_boundary_lane_sweep_seq(
            self, legs=(LEG_EXT_IRQ, LEG_ISOLATE_REQ, LEG_SS_CONFIG, LEG_UART_IRQ)
        ).run()
