# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_smc_boundary_lane_sweep_gpio_hi_test - the upper half of the GPIO pads.

The GPIO leg of the SMC boundary lane sweep on the upper half of the pads
(pads ceil(N/2) to N-1 of the N the SMC header enumerates): each pad is taken
from its LSIO owner and armed as an active-high level; driving the half raises
exactly its gpio_interrupt_o lanes and sets DATA_CTRL.PAD2CORE on each of its
interfaces, and both follow the pads back down. In between, each bit pattern
of the pads' index in the half and its complement raises exactly the driven
pads' gpio_interrupt_o lanes, so no two pads of the half can trade lanes.
Last, the first pad of each bank in the half, acknowledged and masked,
raises its own gpio_bank_interrupt_o lane alone, holds it after the pad
falls, and drops it on the acknowledge.
The lower half is
smu_smc_boundary_lane_sweep_gpio_lo_test.

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_smc_boundary_lane_sweep_gpio_hi_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_smc_boundary_lane_sweep_seq import (
    GPIO_HALF_HI,
    LEG_GPIO,
    smu_smc_boundary_lane_sweep_seq,
)
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_smc_boundary_lane_sweep_gpio_hi_test(smu_base_test):
    """Per-lane sweep of the upper half of the GPIO pads."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        await smu_smc_boundary_lane_sweep_seq(self, legs=(LEG_GPIO,), gpio_half=GPIO_HALF_HI).run()
