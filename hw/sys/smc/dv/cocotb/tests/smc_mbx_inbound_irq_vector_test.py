# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Inbound mailbox interrupts at raw tb_cpu_interrupts bits 319:288 and PLIC sources 289 to 320."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_mbx_inbound_irq_vector_test_seq import smc_mbx_inbound_irq_vector_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_mbx_inbound_irq_vector_test(smc_base_test):
    """Single, grouped and clear-one pushes: raw bit 288 + m and PLIC source 289 + m per mailbox."""

    required_evidence = (
        "CHK-MBXIN-CLEAR",
        "CHK-MBXIN-MULTI",
        "CHK-MBXIN-POSITION",
        "CHK-NONVAC",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 5

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_mbx_inbound_irq_vector_test_seq("mbx_inbound_irq_vector_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        # Mailbox accesses alone: 42 arms of 2; 10 group members cleared with 6 and disabled
        # with 2; in S4 one IRQEN write, 32 clears of 5, 31 IRQEN reads and 31 disables of 2.
        floor = 42 * 2 + 10 * 8 + 1 + 32 * 5 + 31 + 31 * 2
        assert seq.accesses >= floor, f"only {seq.accesses} SEP_IN accesses issued, want >= {floor}"
