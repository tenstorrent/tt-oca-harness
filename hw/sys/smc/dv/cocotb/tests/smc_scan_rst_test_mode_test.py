# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""`scan_rst_ni` replaces the reset chain in test mode and is ignored in functional mode.

Sources: `hw/sys/smc/doc/clk_rst.adoc` (Reset Unit; Power-Good and Cold Reset),
`hw/sys/smc/doc/port_table.adoc` (`test_en_i`, `scan_rst_ni`).
"""

from __future__ import annotations

import pyuvm
from seq_lib._one_shot import _OneShot
from seq_lib.smc_scan_rst_test_mode_test_seq import smc_scan_rst_test_mode_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_scan_rst_test_mode_test(smc_base_test):
    """Five reset outputs follow `scan_rst_ni` only while `test_en_i` is 1."""

    required_evidence = (
        "CHK-SCAN-RST-DRIVES-RESETS",
        "CHK-SCAN-RST-EXIT-FUNCTIONAL",
        "CHK-SCAN-RST-FUNCTIONAL-IGNORED",
        "CHK-SCAN-RST-REPLACES-COLD",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_scan_rst_test_mode_test_seq("smc_scan_rst_test_mode_test_seq")

        async def dispatch_reset(item):
            await _OneShot(item, "reset_os").start(self.env.reset_agent.sequencer)

        seq.dispatch_reset = dispatch_reset
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
