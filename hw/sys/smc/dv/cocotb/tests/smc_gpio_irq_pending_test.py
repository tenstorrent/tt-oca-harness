# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sticky GPIO interrupt pending bit on one pin of each bank.

Spec sources: hw/ip/gpio/regs/gpio_intf.rdl, hw/sys/smc/doc/interrupts.adoc.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_gpio_irq_pending_test_seq import smc_gpio_irq_pending_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_gpio_irq_pending_test(smc_base_test):
    """Latch, mask, acknowledge, test and set-over-clear priority of INTERRUPT_STATUS.pending."""

    required_evidence = (
        "CHK-GPIO-PEND-DISARMED",
        "CHK-GPIO-PEND-LATCH-UNMASKED",
        "CHK-GPIO-PEND-LEVEL-RESET",
        "CHK-GPIO-PEND-MASK-RAISES",
        "CHK-GPIO-PEND-SET-WINS",
        "CHK-GPIO-PEND-TEST-SETS",
        "CHK-GPIO-PEND-TYPE-CHANGE",
        "CHK-GPIO-PEND-W1C-ONE",
        "CHK-GPIO-PEND-WRITE-ZERO",
        "CHK-NONVAC",
    )
    min_evidence = 10

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_gpio_irq_pending_test_seq("gpio_irq_pending_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
