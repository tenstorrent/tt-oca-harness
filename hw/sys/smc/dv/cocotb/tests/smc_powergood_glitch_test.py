# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC OSS PyUVM powergood-glitch test.

After base bring-up: sample baseline, then drive ``powergood_i`` low twice, the
second time with the cold pin low from late in the power-good stretch (see
``seq_lib/smc_powergood_glitch_test_seq.py``):

* glitch effect -- a bounded ``WAIT_STATE`` until ``powergood_stable_o==0``,
  so a DUT that ignores ``powergood_i`` fails instead of coasting;
* gated state -- while power-good is unstable, the cold-stable and both
  primary resets must read asserted at every sample of the glitch window;
* recovery -- a bounded ``WAIT_STATE`` on all five released observables;
  expiry raises with the last observed state;
* extension -- the stable cold reset stays asserted for at least 255 + 4
  ``clk_ref_i`` cycles after ``powergood_stable_o`` rises, and in the second
  glitch after the cold pin releases.

This exercises the SMC powergood stretcher path beyond the cold-reset
single-shot scenario.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_powergood_glitch_test_seq import (
    CHK_DEGLITCH,
    CHK_EXTENSION,
    smc_powergood_glitch_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_powergood_glitch_test(smc_base_test):
    """Run the SMC OSS powergood-glitch recovery scenario."""

    required_evidence = (CHK_EXTENSION, CHK_DEGLITCH, "CHK-MID-ASSERT-HOLD")
    min_evidence = 3

    async def run_scenario(self) -> None:
        seq = smc_powergood_glitch_test_seq("powergood_glitch_seq")
        await self.start_seq(seq, self.env.reset_agent.sequencer)
