# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A scratchpad write after an uncore reset raises no cluster_ded."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_ecc_scratch_write_after_reset_test_seq import (
    smc_ecc_scratch_write_after_reset_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_ecc_scratch_write_after_reset_test(smc_base_test):
    """Read an uncorrectable word, reset the uncore, write the same bank."""

    required_evidence = ("CHK-ECC-SCRATCH-WRITE-NO-DED",)
    min_evidence = 1

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_ecc_scratch_write_after_reset_test_seq("ecc_scratch_write_after_reset_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert seq.write_checked, "the write after the reset was not checked"
