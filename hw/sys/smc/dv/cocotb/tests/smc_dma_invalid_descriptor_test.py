# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DMA ENABLED_ND 0 copies one row, a zero length moves no data; a valid copy is the control."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_dma_invalid_descriptor_test_seq import smc_dma_invalid_descriptor_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_dma_invalid_descriptor_test(smc_base_test):
    """Single-row ENABLED_ND 0 and no-data zero-length outcomes with a copy control."""

    required_evidence = (
        "CHK-DMA-COPY-CONTROL",
        "CHK-DMA-IRQ-PLIC-323",
        "CHK-DMA-IRQ-PULSE-COPY",
        "CHK-DMA-ND-CLEAR-DONE-ADVANCES",
        "CHK-DMA-ND-CLEAR-MEASURED",
        "CHK-DMA-ND-CLEAR-ONE-ROW",
        "CHK-DMA-NEXT-ID-NONZERO",
        "CHK-DMA-SUBMIT-32BIT",
        "CHK-DMA-SUBMIT-64BIT",
        "CHK-DMA-ZEROLEN-MEASURED",
        "CHK-DMA-ZEROLEN-NO-DATA",
        "CHK-NONVAC",
    )
    min_evidence = 12

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dma_invalid_descriptor_test_seq("smc_dma_invalid_descriptor_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
