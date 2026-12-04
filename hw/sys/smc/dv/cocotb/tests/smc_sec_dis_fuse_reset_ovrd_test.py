# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG fuse-reset override with sep_security_disable_i held at 1 from time 0."""

from __future__ import annotations

import cocotb
import pyuvm
from seq_lib.smc_sec_dis_fuse_reset_ovrd_test_seq import smc_sec_dis_fuse_reset_ovrd_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_sec_dis_fuse_reset_ovrd_test(smc_base_test):
    """With fuse sensing skipped, the fuse override releases every fuse-reset consumer."""

    required_evidence = (
        "CHK-SEC-DIS-OVRD-HELD",
        "CHK-SEC-DIS-OVRD-REASSERT",
        "CHK-SEC-DIS-OVRD-RELEASE",
        "CHK-SEC-DIS-OVRD-RUN",
    )
    min_evidence = 4

    auto_protocol_vip = False

    def build_phase(self) -> None:
        super().build_phase()
        assert cocotb.plusargs.get("smc_sep_security_disable") is not None, (
            "the testlist entry must carry +smc_sep_security_disable"
        )

    async def run_scenario(self) -> None:
        seq = smc_sec_dis_fuse_reset_ovrd_test_seq("smc_sec_dis_fuse_reset_ovrd_test_seq")
        await self.start_seq(seq, self.env.reset_agent.sequencer)
        assert seq.done, "fuse-reset override sequence did not complete"
