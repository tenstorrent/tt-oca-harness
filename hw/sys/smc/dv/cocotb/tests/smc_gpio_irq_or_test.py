# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO bank interrupts on PLIC sources 284 (bank 0) and 285 (banks 1 and 2).

Spec sources: hw/sys/smc/doc/interrupts.adoc, hw/ip/gpio/doc/architecture.adoc,
hw/ip/gpio/regs/gpio_intf.rdl.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_gpio_irq_or_test_seq import smc_gpio_irq_or_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_gpio_irq_or_test(smc_base_test):
    """Wraps 4, 31, 32, 60 and 61 to 64 drive the two bank interrupt lines until acknowledged."""

    required_evidence = (
        "CHK-NONVAC",
        "CHK-OR-EDGE-LATCH",
        "CHK-OR-HOLD-UNTIL-ALL-CLEAR",
        "CHK-OR-IDLE",
        "CHK-OR-LOWER",
        "CHK-OR-UPPER",
        "CHK-OR-UPPER-TAIL",
    )
    min_evidence = 7

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_gpio_irq_or_test_seq("gpio_irq_or_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
