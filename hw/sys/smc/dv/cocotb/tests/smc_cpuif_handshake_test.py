# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every register block's AXI-Lite front end, pipelined, skewed and backpressured.

On a probe register in each of 24 register blocks, and on a second one where the
block has it: an outstanding group of interleaved reads and
writes deep enough that an accept meets an acknowledge on both sides, a write
with W ahead of AW (and on cpu_ctrl and zeroer_ctrl one with AW ahead of W), and
sixteen writes and sixteen reads outstanding against a held BREADY and RREADY.
Every write of a group to a register that allows it carries a new value; every read must
return a value its own register held in that group, after each group each register
must hold the last value written to it. The stimulus must have read every driven bit
back as 0 and as 1.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_cpuif_handshake_test_seq import smc_cpuif_handshake_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out here rather than read back from
# `seq.accesses`: a floor derived from the sequence's own counter shrinks with a
# sequence that silently stopped issuing accesses.
#
# SEP_IN AXI accesses of a block with a read side that runs on R registers:
#   held read, readback after the first values, closing readback         3R
#   pipelined group of four reads and four writes, readback           8 + R
#   W-first write, readback                                           1 + R
#   sixteen writes against a held BREADY, readback                   16 + R
#   sixteen reads against a held RREADY                              16
#   twelve write-write-read groups, each with a readback       12 * (3 + R)
#   twelve write-read groups, each with a readback             12 * (2 + R)
#   eight writes and a read against a held BREADY, readback           9 + R
#   eight reads and a write against a held RREADY, readback           9 + R
_TWO_REGISTER_BLOCK = 119 + 2 * 32
_ONE_REGISTER_BLOCK = 119 + 32
CPUIF_HANDSHAKE_MIN_CSR_ACCESSES = (
    20 * _TWO_REGISTER_BLOCK
    + 3 * _ONE_REGISTER_BLOCK  # output_remap, uart_log_engine_ctrl, straps
    + 38 * 2  # first value and restore of each register that takes new values
    + 2 * 3  # AW-first write on cpu_ctrl and zeroer_ctrl, readback of two registers
    + 21  # enables, status and interrupt flags and the cluster count, read first
    + 5  # LCR read, DLAB write and readback, restore write and readback
    + 22  # uart_16550_main_wo: four, one and sixteen writes, then the IIR read
)


@pyuvm.test()
class smc_cpuif_handshake_test(smc_base_test):
    """Pipeline, skew and backpressure every register block's front end."""

    required_evidence = (
        "CHK-CPUIF-PIPELINED",
        "CHK-CPUIF-READY-BACKPRESSURE",
        "CHK-CPUIF-WRITE-SKEW",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_cpuif_handshake_test_seq("smc_cpuif_handshake_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.DIAGNOSTIC,
            type(self).__name__,
            min_csr_accesses=CPUIF_HANDSHAKE_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=f"{seq.blocks} register blocks, {seq.groups} timed groups",
        )
