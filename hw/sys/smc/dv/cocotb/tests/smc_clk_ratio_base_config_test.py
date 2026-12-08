# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smc_base_config reset values, threshold round trip and the read-only writes.

Sources: hw/sys/smc/regs/blocks/smc_base_config/smc_base_config.rdl, hw/sys/smc/doc/memmap.adoc
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_clk_ratio_base_config_test_seq import smc_clk_ratio_base_config_test_seq
from smc_base_test import smc_base_test

REQUIRED = (
    "CHK-BASECFG-REGION-SIZE-RO-IGNORED",
    "CHK-BASECFG-RESET-READ",
    "CHK-BASECFG-RO-IGNORED",
    "CHK-BASECFG-THRESHOLD-WRITE",
    "CHK-NONVAC",
    "CHK-TIMEOUT-PATHS",
)


@pyuvm.test()
class smc_clk_ratio_base_config_test(smc_base_test):
    """smc_base_config reset reads, threshold round trip and the read-only writes."""

    required_evidence = REQUIRED
    min_evidence = 6

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_clk_ratio_base_config_test_seq("clk_ratio_base_config_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        missing = [n for n in REQUIRED if n not in seq.chk_seen]
        assert not missing, f"missing CHK evidence tokens: {missing}"
