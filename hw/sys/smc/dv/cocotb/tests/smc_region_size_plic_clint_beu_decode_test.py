# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""REGION_SIZE is fixed at 16 MiB and the PLIC, CLINT and bus-error units answer DECERR from SEP_IN.

``smc_base_config.rdl`` makes REGION_SIZE read-only at 16 MiB, and an inbound
access at or above ``BASE + REGION_SIZE`` answers DECERR (memmap.adoc: SMC
Address Space Layout, SMC Component Address Map; interrupts.adoc: Interrupt
Controller Address Map; fabric.adoc: Local and Remote Resource Access). The
sequence writes 256 MiB to REGION_SIZE, requires it to read 16 MiB afterwards,
and then requires DECERR for reads of PLIC, CLINT and BEU registers and for
writes to them. A local-window register is read at its
generated reset before and after.

Run:
    CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smc \\
        --items smc_region_size_plic_clint_beu_decode_test --tool verilator
"""

from __future__ import annotations

import cocotb
import pyuvm
from env.smc_protocol_vip_item import SmcProtocolVipKind
from seq_lib.smc_region_size_plic_clint_beu_decode_test_seq import (
    EXPECTED_ACCESSES,
    EXPECTED_VALUE_CHECKS,
    smc_region_size_plic_clint_beu_decode_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_region_size_plic_clint_beu_decode_test(smc_base_test):
    """REGION_SIZE read-only at 16 MiB; PLIC / CLINT / BEU DECERR from SEP_IN."""

    required_evidence = (
        "CHK-REGION-SIZE-PLIC-CLINT-BEU",
        "CHK-REGION-SIZE-PLIC-CLINT-BEU-DECODE",
        "CHK-REGION-SIZE-PLIC-CLINT-BEU-FLOOR",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_region_size_plic_clint_beu_decode_test_seq("region_size_plic_clint_beu_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        value_compares = self.env.scoreboard.sys_axi_value_checks_seen
        assert value_compares >= EXPECTED_VALUE_CHECKS, (
            f"scoreboard booked only {value_compares} SEP_IN AXI value compares, expected at "
            f"least {EXPECTED_VALUE_CHECKS}"
        )
        cocotb.log.info(
            "CHK-REGION-SIZE-PLIC-CLINT-BEU-FLOOR: scoreboard sys_axi_value_checks_seen=%d >= %d, "
            "accesses=%d",
            value_compares,
            EXPECTED_VALUE_CHECKS,
            seq.accesses,
        )
        await self.record_protocol_vip(
            SmcProtocolVipKind.CSR,
            type(self).__name__,
            csr_accesses=seq.accesses,
            min_csr_accesses=EXPECTED_ACCESSES,
            proxy=False,
            details=(
                f"REGION_SIZE write ignored and PLIC / CLINT / BEU DECERR over SEP_IN AXI: "
                f"{seq.accesses} accesses, {value_compares} exact-value compares, "
                f"{len(seq.cells)} cells closed"
            ),
        )
