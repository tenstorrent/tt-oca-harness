# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DMA DONE and STATUS reporting: reset values, midend bit, ND-clear and no-data commands, a hold."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_dma_completion_status_test_seq import smc_dma_completion_status_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_dma_completion_status_test(smc_base_test):
    """DONE_0 and STATUS_0 at idle, during copies, for ND-clear and no-data commands and a hold."""

    required_evidence = (
        "CHK-DMA-DONE-RESET",
        "CHK-DMA-FE-QUEUE-DEPTH",
        "CHK-DMA-ND-CLEAR-ONE-ROW",
        "CHK-DMA-NO-DATA-REPS-ZERO",
        "CHK-DMA-POLL-IN-FLIGHT",
        "CHK-DMA-RESET-STATE-COMMAND",
        "CHK-DMA-STATUS-BIT8-QUEUED",
        "CHK-DMA-STATUS-IDLE",
        "CHK-NONVAC",
    )
    min_evidence = 9

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dma_completion_status_test_seq("smc_dma_completion_status_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
