# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SMC OSS sideband CSR smoke."""

from __future__ import annotations

import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_sideband_protocol_smoke_test_seq import (
    smc_sideband_protocol_smoke_test_seq,
)
from smc_base_test import smc_base_test

# Fail-capable stimulus floor for the SIDEBAND record, written out here rather
# than imported from the sequence's own SIDEBAND_TOTAL_ACCESSES: a floor derived
# from the sequence would shrink together with a sequence that silently stopped
# issuing accesses, which is exactly the failure this floor exists to catch.
# Composition (smc_sideband_protocol_smoke_test_seq):
#   2 x AVS_DEBUG_READBACK (non-destructive-mirror re-read pair)
# + 4 AVS_INTERRUPT reads (entry / after the debug pair / after the
#   pointer-advancing AVS_READBACK / after the write-1-clear)
# + 1 AVS_INTERRUPT_CLEAR write
# + 3 OKAY status reads (AVS_NORMAL_STATUS, AVS_SLAVE_STATUS, AVS_FIFOS_STATUS)
# + 1 AVS_READBACK empty-FIFO read (error response + rdata == 0)
# + 5 AVS_INTERRUPT_MASK accesses (reset read, probe write and read, restore
#   write and read)
# + 13 for the loaded-FIFO leg (two commands, four debug reads, two pops, three
#   counts, the interrupt clear and its read) and at least 2 status polls
SIDEBAND_MIN_CSR_ACCESSES = 31


@pyuvm.test()
class smc_sideband_protocol_smoke_test(smc_base_test):
    """Run the AVSBus sideband CSR representative precheck."""

    required_evidence = (
        "CHK-AVS-DEBUG-READBACK-EMPTY",
        "CHK-AVS-DEBUG-READBACK-NONDESTRUCTIVE",
        "CHK-AVS-FIFOS-STATUS",
        "CHK-AVS-INTERRUPT-MASK",
        "CHK-AVS-INTERRUPT-W1C",
        "CHK-AVS-NORMAL-STATUS",
        "CHK-AVS-READBACK-EMPTY-FIFO-READ",
        "CHK-AVS-READBACK-POINTER-ADVANCE",
        "CHK-AVS-SLAVE-STATUS",
    )
    min_evidence = 9

    # This scenario records its own protocol VIP item from the measured counts
    # below, so the base-test activity stamp is off.
    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_sideband_protocol_smoke_test_seq("sideband_protocol_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        await self.record_protocol_vip(
            SmcProtocolVipKind.SIDEBAND,
            type(self).__name__,
            csr_accesses=seq.accesses,
            # Every access in this sequence leaves `allow_timeout` False, so the
            # driver raises on expiry and `seq.timeouts` is a structural 0, not a
            # measurement.
            timeouts=None,
            min_csr_accesses=SIDEBAND_MIN_CSR_ACCESSES,
            details=(
                f"{seq.accesses} SEP_IN AXI accesses to the AVSBus sideband CSR "
                "window. AVS_DEBUG_READBACK read the documented empty word with the "
                "readback FIFO empty and, with two replies in it, showed the first "
                "one twice while the count stayed at two and AVS_READBACK returned "
                "it afterwards. The AVS_READBACK read of the empty FIFO raised exactly "
                "READBACK_UNDERFLOW_INT and the documented write-1-clear returned it "
                "to 0. AVS_NORMAL_STATUS / "
                "AVS_SLAVE_STATUS / AVS_FIFOS_STATUS value-compared against "
                "exact idle words built from the generated avsbus_controller.h "
                "field masks -- AVS_SLAVE_STATUS and AVS_FIFOS_STATUS from RDL "
                "field resets, AVS_NORMAL_STATUS from the RDL field "
                "descriptions of the idle state (CMD_FIFO_EMPTY and "
                "AVS_BUS_IS_IDLE are hw=w status bits whose RDL resets are 0). "
                "AVS_READBACK asserted to return an error response with "
                "rdata == 0 (architecture.adoc, Response Inspection)"
            ),
        )
