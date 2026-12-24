# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register accesses outstanding together with a read of an external register.

On six register blocks with an external register: one outstanding group that
opens with a read of the external register and follows it at once with a read
and a write of the block's probe, all accepted before the first response. Every
access must get the response its register gives, the external read must return
the value of its register, the probe read must return the value the block held,
and the probe must keep it. On five of the blocks the two values differ, so data
of one given to the other fails; the reset unit's external register is its own
probe.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_cpuif_external_stall_test_seq import smc_cpuif_external_stall_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out here rather than read back from
# `seq.accesses`: a floor derived from the sequence's own counter shrinks with a
# sequence that silently stopped issuing accesses.
#
# 6 blocks at 7 SEP_IN AXI accesses each: the held probe read, the group of two
# external reads, two probe reads and a probe write, and the closing probe read.
# 4 of them (I2C, system timer, UART, reset unit) at 4 more: the original probe
# read, the write of the non-zero value, the restoring write and its readback.
# Then 1 system timer STATUS read, 1 LSR read after the UART's group, 2 I2C FIFO
# status reads (before and after), and 4 for the AVSBus interrupt flags: read
# before, read after, cleared, and read again.
CPUIF_EXTERNAL_STALL_MIN_CSR_ACCESSES = 6 * 7 + 4 * 4 + 1 + 1 + 2 + 4


@pyuvm.test()
class smc_cpuif_external_stall_test(smc_base_test):
    """Overlap a read of each block's external register with accesses to its probe."""

    required_evidence = ("CHK-CPUIF-EXTERNAL-STALL",)
    min_evidence = 1

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_cpuif_external_stall_test_seq("smc_cpuif_external_stall_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.DIAGNOSTIC,
            type(self).__name__,
            min_csr_accesses=CPUIF_EXTERNAL_STALL_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=f"{seq.blocks} register blocks with an external read outstanding",
        )
