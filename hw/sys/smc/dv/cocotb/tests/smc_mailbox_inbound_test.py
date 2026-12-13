# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC OSS inbound mailbox 0 STATUS/ERROR/IRQEN precheck."""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_mailbox_inbound_test_seq import smc_mailbox_inbound_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_mailbox_inbound_test(smc_base_test):
    """Inbound mailbox 0 STATUS/ERROR/IRQEN precheck."""

    required_evidence = ("CHK-MAILBOX-INBOUND-RESET-SURFACE",)
    min_evidence = 1

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_mailbox_inbound_test_seq("smc_mailbox_inbound_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.MAILBOX,
            type(self).__name__,
            # Directed stimulus floor: 7 SEP_IN AXI accesses (the clock-gate
            # read, write and read-back, the STATUS/ERROR/IRQEN reads of the
            # inbound mailbox, and the clock-gate restore). Literal here, not
            # read from `seq.accesses`.
            min_csr_accesses=7,
            csr_accesses=seq.accesses,
            proxy=False,
            details="inbound mailbox 0 STATUS/ERROR/IRQEN precheck",
        )
