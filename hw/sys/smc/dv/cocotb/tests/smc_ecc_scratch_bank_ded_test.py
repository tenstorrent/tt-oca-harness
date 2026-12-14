# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Scratchpad SECDED on every bank: one flipped bit is corrected, two raise cluster_ded."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_ecc_scratch_bank_ded_test_seq import smc_ecc_scratch_bank_ded_test_seq
from seq_lib.smc_spm_bank_formula_test_seq import BANKS
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_ecc_scratch_bank_ded_test(smc_base_test):
    """Flip one stored bit, then two, in a codeword of each of the 32 scratch banks."""

    required_evidence = ("CHK-ECC-SCRATCH-BANK-DED", "CHK-ECC-SCRATCH-BANK-SEC")
    min_evidence = 2

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_ecc_scratch_bank_ded_test_seq("ecc_scratch_bank_ded_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert len(seq.rows) == BANKS, f"{len(seq.rows)} bank rows for {BANKS} banks"
