# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smc_beu_register_phys_walk_test: PHYS_ADDR walking ones of BEUs 1 to 3."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_beu_register_phys_walk_test_seq import smc_beu_register_phys_walk_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_beu_register_phys_walk_test(smc_base_test):
    """Walk PHYS_ADDR of BEUs 1 to 3 through the Debug Module system bus."""

    required_evidence = (
        "CHK-BEUPHYS-DISTINCT",
        "CHK-BEUPHYS-WALK",
        "CHK-NONVAC",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_beu_register_phys_walk_test_seq("beu_register_phys_walk_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
