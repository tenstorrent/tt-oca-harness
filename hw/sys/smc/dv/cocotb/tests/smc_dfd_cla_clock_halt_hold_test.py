# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The CLA global clock-halt request is held until the SMC primary reset.

`dfd.adoc`: a halt-clock action sets a request that `CDbgEapStatus`,
`EnableEap`, `EnableCla` and `DisableGlobalClockHalt` do not release, that the
mask gates without clearing, and that the SMC primary reset ends; the
clocks-stopped output follows `tdr_dbg_ctrl_clock_stop_en_i` through a
synchronizer into `clk_smc_i` and an output register.
"""

from __future__ import annotations

import pyuvm
from seq_lib._one_shot import _OneShot
from seq_lib.smc_dfd_cla_clock_halt_hold_test_seq import (
    smc_dfd_cla_clock_halt_hold_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_dfd_cla_clock_halt_hold_test(smc_base_test):
    """Fire the clock-halt action, remove each control, gate with the mask, reset."""

    required_evidence = (
        "CHK-CLA-ACTION-CODE",
        "CHK-CLA-CLOCK-HALT-HOLD",
        "CHK-CLA-CLOCK-HALT-MASK-GATE",
        "CHK-CLA-CLOCK-HALT-PRIMARY-RESET",
        "CHK-CLA-CLOCK-STOP-EN-SYNC",
    )
    min_evidence = 5

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dfd_cla_clock_halt_hold_test_seq("smc_dfd_cla_clock_halt_hold_test_seq")

        async def dispatch_reset(item):
            await _OneShot(item, "reset_os").start(self.env.reset_agent.sequencer)

        seq.dispatch_reset = dispatch_reset
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
