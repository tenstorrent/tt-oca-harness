# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Capture a predicted debug bus through the CLA and DST and decode the trace RAM.

Puts the four level-2 debug-bus muxes in their identifier mode and selects
their first lanes through the CLA mux, so the traced 64-bit bus is a value
`dfd.adoc` predicts. Starts a trace with the CLA trace-start action, moves one
byte of the bus three times, stops the trace, reads the completed frame out of
the sink RAM and decodes it as the packet stream of `dfd.adoc` (Trace RAM
Format): the start packet, one changed-byte packet per move, the stop packet,
the source ID and the frame fill.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_dfd_trace_packet_decode_test_seq import smc_dfd_trace_packet_decode_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out here rather than read back from
# `seq.accesses`: a floor derived from the sequence's own counter shrinks with a
# sequence that silently stopped issuing accesses.
#
#   DEBUG_CTRL force_clk_en write + readback                                  2
#   funnel control write + readback                                           2
#   4 level-2 muxes to identifier mode                                        4
#   CDbgMuxSelLo mode write + readback, selects write + readback              4
#   source ID write + readback                                                2
#   CDbgDebugTraceCfg, Trdstimpl and Trdstramimpl reads                       3
#   sink armed: off write, 6 window writes, enable write + readback           9
#   baseline: seek write, one data read, the two pointer writes               4
#   CLA pair write, control write, status read, 2 snapshot reads              5
#   DST enable write + readback                                               2
#   mux 4 away and back before the trace start                                2
#   trace start write, hold write                                             2
#   3 mux moves                                                               3
#   DST stop write + readback, one write-pointer poll at least                3
#   read-out: seek write, 16 data reads                                      17
#   restore: 4 level-2 muxes, CDbgMuxSelLo off, 13 reset-value writes        18
#                                                                         ------
#                                                                            82
TRACE_PACKET_DECODE_MIN_CSR_ACCESSES = 82


@pyuvm.test()
class smc_dfd_trace_packet_decode_test(smc_base_test):
    """Trace a predicted debug bus and decode the frame the sink RAM holds."""

    required_evidence = (
        "CHK-DST-DECODE-BASELINE",
        "CHK-DST-DECODE-BUS",
        "CHK-DST-DECODE-DELTA",
        "CHK-DST-DECODE-FRAME",
        "CHK-DST-DECODE-SRCID",
        "CHK-DST-DECODE-START",
        "CHK-DST-DECODE-STOP",
        "CHK-NONVAC",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 9

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dfd_trace_packet_decode_test_seq("trace_packet_decode_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.DIAGNOSTIC,
            type(self).__name__,
            csr_accesses=seq.accesses,
            min_csr_accesses=TRACE_PACKET_DECODE_MIN_CSR_ACCESSES,
            proxy=False,
            details=(
                f"{len(seq.packets)} packets decoded from one frame; bus states "
                f"{','.join(f'0x{value:016x}' for value in seq.states)}"
            ),
        )
