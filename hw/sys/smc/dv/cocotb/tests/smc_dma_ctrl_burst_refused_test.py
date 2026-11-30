# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""INCR bursts to the DMA control page answer SLVERR on every beat; single beats reach the DMA.

dma.adoc: the DMA registers accept single-beat accesses only, and every burst to the page
goes to the error subordinate. The generated memory map states the response: SLVERR with
read data 0xBADCAB1E on every beat, including a burst inside the registers. INCR write and
read bursts are driven from SEP_IN over registers that hold resident patterns and past the
registers inside the page, each beat is graded from the SEP_IN handshakes, and single-beat
readbacks show that no burst reached a register.

Run:
    CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smc \\
        --items smc_dma_ctrl_burst_refused_test --tool verilator
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_dma_ctrl_burst_refused_test_seq import smc_dma_ctrl_burst_refused_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_dma_ctrl_burst_refused_test(smc_base_test):
    """INCR bursts at the DMA control page are refused per beat and change no register."""

    required_evidence = (
        "CHK-DMA-CTRL-BURST-AFTER",
        "CHK-DMA-CTRL-BURST-FLOOR",
        "CHK-DMA-CTRL-BURST-LIVE",
        "CHK-DMA-CTRL-BURST-PAST",
        "CHK-DMA-CTRL-BURST-READ",
        "CHK-DMA-CTRL-BURST-WRITE",
    )
    min_evidence = 6

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dma_ctrl_burst_refused_test_seq("smc_dma_ctrl_burst_refused_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
