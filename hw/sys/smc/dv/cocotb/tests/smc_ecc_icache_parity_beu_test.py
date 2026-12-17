# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""I-cache parity errors reach the BEU as correctable and keep cluster_ded low; so does a flipped ROM word.

Sources: cpu.adoc, port_table.adoc and bus_error_unit.rdl; the sentences are quoted in
`seq_lib/smc_ecc_l1_cache_beu_test_seq.py`.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_ecc_l1_cache_beu_test_seq import smc_ecc_icache_parity_beu_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_ecc_icache_parity_beu_test(smc_base_test):
    """Flip stored cache bits under a running load loop and read the four BEUs."""

    required_evidence = (
        "CHK-ICACHE-DATA-PARITY-BEU",
        "CHK-ICACHE-PARITY-NO-DED",
        "CHK-ICACHE-TAG-PARITY-BEU",
        "CHK-ROM-FLIP-NO-DED",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_ecc_icache_parity_beu_test_seq("smc_ecc_icache_parity_beu_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
