# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Acknowledges of one isolation sequence do not end the wait of the next one.

Source: ``hw/sys/smc/doc/clk_rst.adoc`` "Isolation Sequence and Cool Reset" and the
``ISOLATE_REQ_*`` register text of ``reset_unit.rdl``.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_isolate_ack_carry_over_test_seq import smc_isolate_ack_carry_over_test_seq
from smc_base_test import smc_base_test

#: Isolation sequences of the leaf: two pairs, the re-drive leg and the held leg, and the
#: pair of a timed-out sequence whose acknowledges rise in its hold and the held leg after it.
LEGS = 8
# Directed stimulus floor:
#   idle reads of ISOLATE_REQ_PINEN_REG, ISOLATE_REQ_SMC_REG, ISOLATE_REQ_VIS and
#   ISOLATE_REQ_ACK_CAPTURE                                                   4
#   per leg: the mask written and read back (2), the two counts written and
#   read back (4), the latch clear and its readback (2), the two records (2)  10
#   the mask and both counts cleared and read back                            6
ISOLATE_ACK_CARRY_MIN_CSR_ACCESSES = 4 + 10 * LEGS + 6


@pyuvm.test()
class smc_isolate_ack_carry_over_test(smc_base_test):
    """Acknowledges carried across a cool reset, dropped, raised again and left high."""

    required_evidence = (
        "CHK-ISO-ACK-CARRY-HELD-EXIT",
        "CHK-ISO-ACK-CARRY-NEXT-TIMEOUT",
        "CHK-ISO-ACK-CARRY-REDRIVE-EXIT",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_isolate_ack_carry_over_test_seq("smc_isolate_ack_carry_over_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        legs = len(seq.rows)
        assert legs == LEGS, f"{legs} isolation sequences ran, want {LEGS}"
        await self.record_protocol_vip(
            SmcProtocolVipKind.CSR,
            type(self).__name__,
            min_csr_accesses=ISOLATE_ACK_CARRY_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=f"{legs} isolation sequences measured on clk_ref_i",
        )
