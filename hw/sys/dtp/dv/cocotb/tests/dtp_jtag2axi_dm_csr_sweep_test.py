# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP VPLAN scenario `dtp_jtag2axi_dm_csr_sweep_test`."""

from __future__ import annotations

import pyuvm
from dtp_base_test import dtp_base_test
from seq_lib.dtp_jtag2axi_dm_csr_sweep_test_seq import (
    REGISTERS_CASE,
    dtp_jtag2axi_dm_csr_sweep_test_seq,
    sweep_case,
    zero_field_targets,
)

# The judged bus write and read that ends each bridge's pass.
_BUS_ACCESS_IDS = (
    "CHK-AXI-RESP",
    "CHK-AXI-RDATA",
    "CHK-AXI-STRB",
    "CHK-AXI-WMEM",
    "CHK-AXI-COMPLETION",
    "CHK-AXI-CREDITS",
    "CHK-AXI-STREAM-MIN",
    "CHK-J2A-BUS-REQ",
)


@pyuvm.test()
class dtp_jtag2axi_dm_csr_sweep_test(dtp_base_test):
    """On every bridge the data and progbuf words read back what was written, each
    abstract command ends with cmderr 2, abstractauto runs the command again on an access,
    dmstatus reports the one unavailable hart, and the words and bits the Debug Module does
    not implement read 0.

    With ``+DTP_J2A_DM_SWEEP_CASE`` naming a reproducer, the visited bridges' fields fixed
    at 0 read 0. Per-bridge IDs bind all three bridges and a reproducer can visit fewer, so
    a reproducer records ``CHK-J2A-DM-RO`` on the shared scoreboard."""

    use_axi_scoreboard = True
    axi_checker_required_ids = _BUS_ACCESS_IDS
    axi_checker_target_required_ids = (
        "CHK-J2A-DM-RW",
        "CHK-J2A-DM-CMD",
        "CHK-J2A-DM-RO",
        "CHK-J2A-FAULT-STATUS",
    )
    axi_checker_stream_minimums = {"smc_axi": 1, "smc_otp": 1, "sep_otp": 1}

    def build_phase(self) -> None:
        case = sweep_case()
        if case != REGISTERS_CASE:
            self.axi_checker_required_ids = (
                *_BUS_ACCESS_IDS,
                "CHK-J2A-DM-RO",
                "CHK-J2A-FAULT-STATUS",
            )
            self.axi_checker_target_required_ids = ()
            self.axi_checker_stream_minimums = dict.fromkeys(zero_field_targets(case), 1)
        super().build_phase()

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_jtag2axi_dm_csr_sweep_test_seq,
            "dm_csr_sweep",
            specific_knob="DTP_JTAG2AXI_DM_CSR_SWEEP_TEST_LOOPS",
            group_knob="DTP_JTAG2AXI_TEST_LOOPS",
        )
