# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A debug-module hart reset leaves the hart's bus-error interrupt able to pend and be claimed.

Sources: hw/sys/smc/doc/interrupts.adoc, hw/sys/smc/doc/clk_rst.adoc; the rationale is in
`seq_lib/smc_hart_reset_beu_irq_test_seq.py`.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_hart_reset_beu_irq_test_seq import smc_hart_reset_beu_irq_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_hart_reset_beu_irq_test(smc_base_test):
    """Reset core 0 through the Debug Module with its BEU interrupt pending, then raise it again."""

    required_evidence = (
        "CHK-HART-RESET-BEU-IRQ-AFTER",
        "CHK-HART-RESET-BEU-IRQ-BEFORE",
        "CHK-HART-RESET-TILE-ON-CLK",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_hart_reset_beu_irq_test_seq("smc_hart_reset_beu_irq_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        for token in self.required_evidence:
            assert token in seq.chk_seen, f"missing CHK token {token} (seen={sorted(seq.chk_seen)})"
