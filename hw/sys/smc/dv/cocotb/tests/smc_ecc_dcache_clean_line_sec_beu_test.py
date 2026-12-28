# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A correctable D-cache data error in a clean line is repaired by one refill with no BEU event."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_ecc_l1_cache_beu_test_seq import smc_ecc_dcache_clean_line_sec_beu_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_ecc_dcache_clean_line_sec_beu_test(smc_base_test):
    """Flip one stored bit of a D-cache line core 0 only loads; expect one refill, no BEU event."""

    required_evidence = ("CHK-DCACHE-CLEAN-LINE-REFILL", "CHK-DCACHE-CLEAN-LINE-SEC-NO-EVENT")
    min_evidence = 2

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_ecc_dcache_clean_line_sec_beu_test_seq(
            "smc_ecc_dcache_clean_line_sec_beu_test_seq"
        )
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
