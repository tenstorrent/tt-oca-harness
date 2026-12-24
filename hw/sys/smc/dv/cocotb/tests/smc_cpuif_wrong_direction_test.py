# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Register blocks accessed in the direction their contract does not define.

Writes at read-only registers, reads of write-only ones, and reads of the few
registers no leaf reads, across eleven register blocks. Each write must show no
effect, and answer OKAY where a document gives that response; each register no
leaf reads must return its RDL reset; each block's probe register must read the
same value around its accesses; and a read at a register that writes a FIFO must
leave the FIFO empty. The other responses, and the data of the reads of
write-only registers, are logged.
"""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_cpuif_wrong_direction_test_seq import smc_cpuif_wrong_direction_test_seq
from smc_base_test import smc_base_test

# Directed stimulus floor, written out here rather than read back from
# `seq.accesses`: a floor derived from the sequence's own counter shrinks with a
# sequence that silently stopped issuing accesses.
#
# 40 targets at one access at least, plus the before/after probe reads that
# bracket each of the 11 blocks (22), the FIFO level reads either side of the
# three reads at registers that write a FIFO (6) and the AVSBus status read after
# the read of `AVS_CMD` (1). Every write carries two further
# reads -- the register or its FIFO level either side -- so the real count is
# higher; the floor counts the minimum.
CPUIF_WRONG_DIRECTION_MIN_CSR_ACCESSES = 40 + 22 + 6 + 1


@pyuvm.test()
class smc_cpuif_wrong_direction_test(smc_base_test):
    """Write read-only registers, read write-only ones, and read the unread."""

    required_evidence = (
        "CHK-CPUIF-READ-WRITE-ONLY",
        "CHK-CPUIF-UNREAD-RESET",
        "CHK-CPUIF-WRITE-READ-ONLY",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_cpuif_wrong_direction_test_seq("smc_cpuif_wrong_direction_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.DIAGNOSTIC,
            type(self).__name__,
            min_csr_accesses=CPUIF_WRONG_DIRECTION_MIN_CSR_ACCESSES,
            csr_accesses=seq.accesses,
            proxy=False,
            details=(
                f"{seq.writes_ignored} ignored writes, {len(seq.write_only_reads)} write-only reads, "
                f"{seq.plain_reads} plain reads, {seq.blocks_guarded} blocks guarded"
            ),
        )
