# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Each reset kind asserted in each phase of each in-flight operation; retention and rerun."""

from __future__ import annotations

import pyuvm
from seq_lib._one_shot import _OneShot
from seq_lib.smc_reset_inflight_phase_walk_test_seq import smc_reset_inflight_phase_walk_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_reset_inflight_phase_walk_test(smc_base_test):
    """A reset in any phase of an operation resets its domain only; a further operation completes."""

    required_evidence = (
        "CHK-NONVAC",
        "CHK-RMT-ALLZERO-X-FREE",
        "CHK-RMT-COLD-ONLY-RETAIN",
        "CHK-RMT-OP-RERUN",
        "CHK-RMT-PRIMARY-RESET-VALUES",
        "CHK-RMT-RECOVERY",
        "CHK-RMT-WARM-EQUATION",
        "CHK-RMT-WARM-RETAIN",
        "CHK-RMT-WARM-SCRATCH-RESET",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 10

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_reset_inflight_phase_walk_test_seq("smc_reset_inflight_phase_walk_test_seq")

        async def dispatch_reset(item):
            await _OneShot(item, "reset_os").start(self.env.reset_agent.sequencer)

        seq.dispatch_reset = dispatch_reset
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert seq.done and len(seq.passes) == len(seq.cells), "phase walk incomplete"
