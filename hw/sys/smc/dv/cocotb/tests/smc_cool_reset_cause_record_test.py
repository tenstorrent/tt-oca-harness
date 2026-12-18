# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The cool-reset cause and the acknowledge capture across pin, sequence, warm and cold resets.

Source: ``hw/sys/smc/regs/blocks/reset_unit/reset_unit.rdl`` (``ISOLATE_REQ_VIS``,
``ISOLATE_REQ_ACK_CAPTURE``), ``hw/sys/smc/doc/clk_rst.adoc`` "Timing and Recovery" and the
Programmer's Guide "Identifying the Reset at Boot".
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_cool_reset_cause_record_test_seq import smc_cool_reset_cause_record_test_seq
from smc_base_test import smc_base_test

#: Isolation sequences the leaf runs.
SEQUENCE_LEGS = 5
# Directed stimulus floor:
#   idle reads of ISOLATE_REQ_PINEN_REG, ISOLATE_REQ_SMC_REG and the two records  4
#   per sequence: mask (2), counts (4), latch clear and readback (2), records (2) 10
#   the two records after each of four pin resets, the watchdog and the JTAG leg  12
#   ISOLATE_REQ_VIS and ISOLATE_REQ_ACK_CAPTURE after each cold reset, and the
#   mask after the first                                                          7
COOL_RESET_CAUSE_RECORD_MIN_CSR_ACCESSES = 4 + 10 * SEQUENCE_LEGS + 12 + 7


@pyuvm.test()
class smc_cool_reset_cause_record_test(smc_base_test):
    """Each reset kind in turn, starting from a record the kind must change or keep."""

    required_evidence = (
        "CHK-COOL-CAUSE-COLD-CLEAR",
        "CHK-COOL-CAUSE-FIRST-SEQUENCE",
        "CHK-COOL-CAUSE-OVERWRITE",
        "CHK-COOL-CAUSE-PERSIST",
        "CHK-COOL-CAUSE-PIN",
    )
    min_evidence = 5

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_cool_reset_cause_record_test_seq("smc_cool_reset_cause_record_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert len(seq.rows) == SEQUENCE_LEGS, (
            f"{len(seq.rows)} isolation sequences ran, want {SEQUENCE_LEGS}"
        )
        await self.record_protocol_vip(
            SmcProtocolVipKind.CSR,
            type(self).__name__,
            min_csr_accesses=COOL_RESET_CAUSE_RECORD_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=f"{len(seq.rows)} isolation sequences and {seq.resets} other resets",
        )
