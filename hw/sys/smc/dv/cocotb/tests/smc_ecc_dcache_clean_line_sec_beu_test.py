# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A correctable D-cache data error in a clean line reaches the BEU.

Held out in `rtl_issue`, expected to fail against current RTL (issue
#4212): cpu.adoc lists "data-cache correctable errors" among the BEU
events with no condition, and a one-bit flip in a line the core only loads
gives no event. The sentences are quoted in
`seq_lib/smc_ecc_l1_cache_beu_test_seq.py`.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_ecc_l1_cache_beu_test_seq import smc_ecc_dcache_clean_line_sec_beu_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_ecc_dcache_clean_line_sec_beu_test(smc_base_test):
    """Flip one stored bit of a D-cache line core 0 only loads and read its BEU."""

    required_evidence = ("CHK-DCACHE-CLEAN-LINE-SEC-BEU",)
    min_evidence = 1

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_ecc_dcache_clean_line_sec_beu_test_seq(
            "smc_ecc_dcache_clean_line_sec_beu_test_seq"
        )
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
