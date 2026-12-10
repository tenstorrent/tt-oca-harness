# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Pad bus bits and idle inputs of UART1 to UART3, and pads 52 and 58 to 61 undriven."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_uart_pad_bus_idle_test_seq import smc_uart_pad_bus_idle_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_uart_pad_bus_idle_test(smc_base_test):
    """UART1 to UART3 pads with UART_EN clear and set, at the pad buses and the UART registers."""

    required_evidence = (
        "CHK-GPIO-UNDRIVEN-DEFAULT-PADS",
        "CHK-NONVAC",
        "CHK-UART-PADBUS-CTS",
        "CHK-UART-PADBUS-INPUT-IDLE",
        "CHK-UART-PADBUS-ISOLATED",
        "CHK-UART-PADBUS-RELEASED",
        "CHK-UART-PADBUS-RTS",
        "CHK-UART-PADBUS-RX",
        "CHK-UART-PADBUS-SELECTED",
        "CHK-UART-PADBUS-TX",
    )
    min_evidence = 10

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_uart_pad_bus_idle_test_seq("smc_uart_pad_bus_idle_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
