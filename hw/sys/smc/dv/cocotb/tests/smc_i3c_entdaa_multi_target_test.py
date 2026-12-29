# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ENTDAA on I3C0 with no target, then with two, then a private write to each.

With no target on the bus the command must end with an ADDRESS_HEADER error
response, and the private write already queued behind it must run. Then two
pin-level targets are put on the bus.

The two targets must be given the two different addresses preloaded in the
DAT, in the order the open-drain arbitration of their Provisional IDs decides,
the DCT must hold what each target sent, and each target must then answer at
its own address only. The acknowledged writes go on to a push-pull data
phase, on which the SDA pad gate is checked.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_i3c_entdaa_multi_target_test_seq import smc_i3c_entdaa_multi_target_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_i3c_entdaa_multi_target_test(smc_base_test):
    """Assign two I3C targets their addresses and write to each."""

    required_evidence = (
        "CHK-I3C-ENTDAA-HEADER-NACK",
        "CHK-I3C-ENTDAA-OWN-ADDR",
        "CHK-I3C-ENTDAA-UNIQUE-ADDR",
        "CHK-I3C-SDA-PP-DRIVE",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_i3c_entdaa_multi_target_test_seq("smc_i3c_entdaa_multi_target_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
