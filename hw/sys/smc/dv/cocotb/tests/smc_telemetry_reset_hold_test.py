# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Telemetry reset held low on its own: the receivers reject ATB data."""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_telemetry_reset_hold_test_seq import smc_telemetry_reset_hold_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out rather than read from `seq.accesses`.
# Every poll loop is counted at one iteration and every empty window at its
# 16-poll minimum.
#
#   CLOCK_GATE_CONTROL: save, ungate write + readback, the held readback,
#     restore write + readback                                              6
#   per receiver:
#     the entry STATUS read                                                 1
#     control message: one STATUS poll, PROBE_ID, COUNTER_VLDS, 4 counters,
#       the pop write and one STATUS poll                                   9
#     INTR_ENABLE write + readback                                          2
#     the held window, 16 STATUS polls, and the INTR_ENABLE read           17
#     the released window, 16 STATUS polls                                 16
#     the next message, as the control message                              9
#     the trailing window, 16 STATUS polls                                 16
#     INTR_ENABLE clear + readback                                          2
#                                                                         ---
#     3 receivers x 72                                                    216
#                                                                         ---
#                                                                         222
TELEMETRY_RESET_HOLD_MIN_CSR_ACCESSES = 222


@pyuvm.test()
class smc_telemetry_reset_hold_test(smc_base_test):
    """Hold rst_telemetry_ni low with the SMC resets released; no ATB message is captured."""

    required_evidence = (
        "CHK-TELEMETRY-RESET-HOLD-CORE-ALIVE",
        "CHK-TELEMETRY-RESET-HOLD-REJECT",
        "CHK-TELEMETRY-RESET-RELEASE-CAPTURE",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_telemetry_reset_hold_test_seq("smc_telemetry_reset_hold_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.DIAGNOSTIC,
            type(self).__name__,
            min_csr_accesses=TELEMETRY_RESET_HOLD_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=(
                f"control polls {seq.control_polls}, empty windows {seq.window_polls}, "
                f"ready levels while held {seq.offered}"
            ),
        )
