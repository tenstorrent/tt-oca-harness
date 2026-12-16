# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Read and write responses of the SMC map's past-extent, hole and gap addresses over SEP_IN.

Every declared past-extent, hole and gap address the port reaches answers a single-beat read
and a single-beat write with its declared codes.

Run:
    python3 tools/dv/run_dv.py --dut smc --items smc_bresp_evidence_test --tool verilator
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_bresp_evidence_test_seq import smc_bresp_evidence_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_bresp_evidence_test(smc_base_test):
    """Single-beat past-extent, hole and gap reads and writes over SEP_IN."""

    required_evidence = (
        "CHK-OBS-BRESP-TABLE",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 2

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_bresp_evidence_test_seq("smc_bresp_evidence_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
