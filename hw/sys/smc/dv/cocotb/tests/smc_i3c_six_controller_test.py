# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A transfer on all six I3C controllers at the same time.

I3C1 to I3C5 each hold a slow private write on their own bus while I3C0 runs a
complete two-target ENTDAA. All six must be inside a transfer together, I3C0's
assignment must be correct, and each of the other five must carry its own
header and answer with its own TID.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_i3c_six_controller_test_seq import smc_i3c_six_controller_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_i3c_six_controller_test(smc_base_test):
    """Run all six I3C controllers at once."""

    required_evidence = (
        "CHK-I3C-SIX-NO-INTERFERENCE",
        "CHK-I3C-SIX-OVERLAP",
        "CHK-I3C-SIX-PADBUS-BITS",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_i3c_six_controller_test_seq("smc_i3c_six_controller_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
