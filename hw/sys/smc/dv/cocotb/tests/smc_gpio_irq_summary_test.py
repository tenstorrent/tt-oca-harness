# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO interrupt summary words and bank interrupt levels.

Spec sources: hw/ip/gpio/regs/gpio_intr_summary.rdl, hw/sys/smc/doc/interrupts.adoc.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_gpio_irq_summary_test_seq import smc_gpio_irq_summary_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_gpio_irq_summary_test(smc_base_test):
    """PENDING and ACTIVE name the pending pins each read may see; the bank levels follow ACTIVE."""

    required_evidence = (
        "CHK-GPIO-SUM-ACTIVE-MASK",
        "CHK-GPIO-SUM-BANK-LINES",
        "CHK-GPIO-SUM-BANK2-WIDTH",
        "CHK-GPIO-SUM-FILTER",
        "CHK-GPIO-SUM-PENDING",
        "CHK-GPIO-SUM-WRITE-IGNORED",
        "CHK-NONVAC",
    )
    min_evidence = 7

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_gpio_irq_summary_test_seq("gpio_irq_summary_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
