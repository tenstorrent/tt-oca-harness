# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The DMA register block merging a sub-word write, at every writable register.

At each writable register: read what it holds, write two bytes over the upper
half and then the lower half, each answered OKAY and read back with only the
writable bits of the enabled lanes replaced, then restore the held word full
width and read it back. Then read and write DST_ADDRESS_LO/HI, each as one
64-bit AxCACHE 0 access.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_dma_reg_byte_lane_merge_test_seq import smc_dma_reg_byte_lane_merge_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out here rather than read back from
# `seq.accesses`: a floor derived from the sequence's own counter shrinks with a
# sequence that silently stopped issuing accesses.
#
#   19 writable registers x (read, upper write, read, lower write, read,
#     restore write, read)                                                  133
#   DST_ADDRESS_LO/HI: 2 reads, 2 loads, the 64-bit read and write, 2 reads,
#     2 restores and their readbacks                                         12
DMA_REG_BYTE_LANE_MERGE_MIN_CSR_ACCESSES = 19 * 7 + 12


@pyuvm.test()
class smc_dma_reg_byte_lane_merge_test(smc_base_test):
    """Merge a sub-word write into every writable DMA register."""

    required_evidence = (
        "CHK-DMA-REG-BYTE-LANE-MERGE",
        "CHK-DMA-REG-BYTE-LANE-RESTORE",
        "CHK-DMA-REG-FULL-WIDTH-NONMOD",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dma_reg_byte_lane_merge_test_seq("smc_dma_reg_byte_lane_merge_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.ZEROER_DMA,
            type(self).__name__,
            min_csr_accesses=DMA_REG_BYTE_LANE_MERGE_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=(
                f"{seq.registers_checked} writable DMA registers merged a sub-word write "
                f"and were restored"
            ),
        )
