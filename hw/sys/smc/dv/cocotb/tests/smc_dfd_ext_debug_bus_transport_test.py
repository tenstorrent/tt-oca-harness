# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""External debug bus transport: every bit of ext_debug_bus_i on the SMC debug bus.

The leaf also reads the AVS bus controller state lane (lane 26) in four AVS states.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_dfd_ext_debug_bus_transport_test_seq import (
    smc_dfd_ext_debug_bus_transport_test_seq,
)
from smc_base_test import smc_base_test

# Directed stimulus floor, written out rather than read from `seq.accesses`.
#
#   DEBUG_CTRL force write, the CLA arm, one relation try (write, status
#     read)                                                                  4
#   per window: 4 DEBUG_BUS_MUX writes, the CLA mux mode write, its select
#     write + readback, and 68 two-word snapshots (zero, outside, lanes,
#     complement, 64 single bits)                                          143
#   8 windows x 143                                                       1144
#   AVS state lane: 4 DEBUG_BUS_MUX writes, the CLA mux mode write, its
#     select write + readback, four two-word snapshots, the AVS_CFG_1 save
#     read, slow, force and unforce writes and the restore write, the
#     command, one occupancy read, the reply read and its flag clear        24
#   restore: the CLA mux, 8 mux-off writes, DEBUG_BUS_MUX, the pair, the
#     CLA control, DEBUG_CTRL                                               13
#                                                                        -----
#                                                                         1185
EXT_DEBUG_BUS_MIN_CSR_ACCESSES = 1185


@pyuvm.test()
class smc_dfd_ext_debug_bus_transport_test(smc_base_test):
    """Drive ext_debug_bus_i from the bench and read all 512 bits through the mux tree."""

    required_evidence = (
        "CHK-DFD-AVS-STATE-LANE",
        "CHK-DFD-EXT-BUS-BIT-WALK",
        "CHK-DFD-EXT-BUS-LANE-MAP",
        "CHK-DFD-EXT-BUS-WINDOW-ZERO",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_dfd_ext_debug_bus_transport_test_seq("smc_dfd_ext_debug_bus_transport_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.CSR,
            type(self).__name__,
            csr_accesses=seq.accesses,
            min_csr_accesses=EXT_DEBUG_BUS_MIN_CSR_ACCESSES,
            proxy=False,
            details=(
                f"relation value {seq.logical_op}, {len(seq.lane_reads)} windows, "
                f"{seq.bit_reads} single-bit reads, {seq.zero_reads} zero reads"
            ),
        )
