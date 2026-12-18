# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_smc_boundary_lane_sweep_i2c_i3c_test - every I2C and I3C interrupt lane.

The I2C and I3C legs of the SMC boundary lane sweep: each of the three I2C
instances raises its own i2c_interrupt_o bit through an enabled
INTR_TEST.CMD_COMPLETE and retires it with the INTR_STATE write-1-to-clear, and
each of the six I3C instances raises its own i3c_interrupt_o bit through
PIO_INTR_FORCE.RESP_READY_FORCE and retires it by clearing the force.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_smc_boundary_lane_sweep_i2c_i3c_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_smc_boundary_lane_sweep_seq import (
    LEG_I2C_IRQ,
    LEG_I3C_IRQ,
    smu_smc_boundary_lane_sweep_seq,
)
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_smc_boundary_lane_sweep_i2c_i3c_test(smu_base_test):
    """Per-lane sweep of the SMC I2C and I3C interrupt lanes."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        await smu_smc_boundary_lane_sweep_seq(self, legs=(LEG_I2C_IRQ, LEG_I3C_IRQ)).run()
