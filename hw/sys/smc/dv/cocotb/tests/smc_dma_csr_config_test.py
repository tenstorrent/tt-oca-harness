# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DMA shared configuration registers: storage, fields, retention, aliases, compute settings."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_dma_csr_config_test_seq import smc_dma_csr_config_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_dma_csr_config_test(smc_base_test):
    """Read back the descriptor registers and CONFIG, and check the stored-only registers.

    The compute, MX and scale registers must not change a copy, and a launch that enables a
    compute operation must be refused.
    """

    required_evidence = (
        "CHK-DMA-CSR-COMPUTE-REFUSED",
        "CHK-DMA-CSR-COMPUTE-STORED",
        "CHK-DMA-CSR-CONFIG-FIELDS",
        "CHK-DMA-CSR-GLOBAL-ALIAS",
        "CHK-DMA-CSR-HI-FULL32",
        "CHK-DMA-CSR-OWN-VALUE",
        "CHK-DMA-CSR-RETAIN-AFTER-COPY",
        "CHK-NONVAC",
    )
    min_evidence = 8

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dma_csr_config_test_seq("smc_dma_csr_config_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
