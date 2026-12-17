# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The isolation acknowledges end the pre-reset wait; a timeout records the missing lanes.

Source: ``hw/sys/smc/doc/clk_rst.adoc`` "Isolation Sequence and Cool Reset", the
``ISOLATE_REQ_*`` register text of ``reset_unit.rdl`` and the Programmer's Guide "Identifying the
Reset at Boot".
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_isolate_ack_exit_test_seq import (
    SWEEP_FIRST_K,
    SWEEP_LAST_K,
    smc_isolate_ack_exit_test_seq,
)
from smc_base_test import smc_base_test

#: Directed legs before the sweep, and the sweep's legs.
DIRECTED_LEGS = 10
SWEEP_LEGS = SWEEP_LAST_K - SWEEP_FIRST_K + 1
# Directed stimulus floor:
#   idle reads of ISOLATE_REQ_PINEN_REG, ISOLATE_REQ_SMC_REG, ISOLATE_REQ_VIS and
#   ISOLATE_REQ_ACK_CAPTURE                                                   4
#   per leg: the mask written and read back (2), the two counts written and
#   read back (4), the latch clear and its readback (2), the two records (2)  10
#   the mask and both counts cleared and read back                            6
ISOLATE_ACK_EXIT_MIN_CSR_ACCESSES = 4 + 10 * (DIRECTED_LEGS + SWEEP_LEGS) + 6


@pyuvm.test()
class smc_isolate_ack_exit_test(smc_base_test):
    """Timeout, early-exit and mask legs, then the acknowledge walked across the expiry."""

    required_evidence = (
        "CHK-ISO-ACK-EARLY-EXIT",
        "CHK-ISO-ACK-SAME-CYCLE",
        "CHK-ISO-ACK-SMCEN-QUALIFIED",
        "CHK-ISO-ACK-TIMEOUT-CAPTURE",
    )
    min_evidence = 4

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_isolate_ack_exit_test_seq("smc_isolate_ack_exit_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        legs = len(seq.rows)
        assert legs == DIRECTED_LEGS + SWEEP_LEGS, (
            f"{legs} isolation sequences ran, want {DIRECTED_LEGS} directed and {SWEEP_LEGS} "
            f"sweep legs"
        )
        await self.record_protocol_vip(
            SmcProtocolVipKind.CSR,
            type(self).__name__,
            min_csr_accesses=ISOLATE_ACK_EXIT_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=f"{legs} isolation sequences measured on clk_ref_i",
        )
