# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Byte-write the DST, DST-sink and funnel MMRs and touch unmapped offsets of each block.

Writes the low byte of every register of the `dst`, `dst_sink` and `funnel`
sub-blocks but the sink's RAM data port as a one-byte store, logs what it left,
and requires a whole write-back to read as written. Then reads and writes offsets inside each block's register
hole and requires the neighbouring registers to hold. Then reads and writes
the sink's ScratchLo/ScratchHi pair, each as one 64-bit AxCACHE 0 access.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_dfd_mmr_lane_test_seq import smc_dfd_mmr_lane_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out here rather than read back from
# `seq.accesses`: a floor derived from the sequence's own counter shrinks with a
# sequence that silently stopped issuing accesses. No polling, every leg
# directed.
#
#   23 registers x (the before read, the byte write, the
#     read after it, the whole write-back and its readback)                 115
#   6 unmapped offsets x (2 neighbour reads, the hole read, the hole write,
#     2 neighbour reads)                                                     36
#   past the window: 23 register reads, 2 addresses x (read and write), 23
#     register reads                                                         50
#   sink ScratchLo/ScratchHi: 2 reads, 2 loads, the 64-bit read and write,
#     2 reads, 2 restores and their readbacks                                12
#                                                                         ------
#                                                                            213
MMR_LANE_MIN_CSR_ACCESSES = 213


@pyuvm.test()
class smc_dfd_mmr_lane_test(smc_base_test):
    """Byte-write and write back every DST, sink and funnel MMR, and touch each block's unmapped offsets."""

    required_evidence = (
        "CHK-DFD-MMR-BYTE",
        "CHK-DFD-MMR-FULL-WIDTH-NONMOD",
        "CHK-DFD-MMR-PAST-WINDOW",
        "CHK-DFD-MMR-UNMAPPED",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dfd_mmr_lane_test_seq("mmr_lane_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.CSR,
            type(self).__name__,
            csr_accesses=seq.accesses,
            min_csr_accesses=MMR_LANE_MIN_CSR_ACCESSES,
            proxy=False,
            details=(
                f"{seq.byte_written} byte writes ({seq.byte_dropped} ignored, "
                f"{seq.byte_taken} taken), unmapped {seq.unmapped}"
            ),
        )
