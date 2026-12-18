# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP VPLAN scenario `dtp_jtag2axi_clock_stop_test`."""

from __future__ import annotations

import pyuvm
from dtp_base_test import dtp_base_test
from seq_lib.dtp_jtag2axi_clock_stop_test_seq import dtp_jtag2axi_clock_stop_test_seq


@pyuvm.test()
class dtp_jtag2axi_clock_stop_test(dtp_base_test):
    """On every bridge, a DMI operation with clk_i stopped stays in progress and completes
    when clk_i runs again, the sticky status clears and the port is reached; the bridge
    reset released with clk_i stopped releases the TCK sides first and the clk_i sides when
    clk_i runs."""

    use_axi_scoreboard = True
    axi_checker_required_ids = (
        "CHK-AXI-RESP",
        "CHK-AXI-RDATA",
        "CHK-AXI-STRB",
        "CHK-AXI-WMEM",
        "CHK-AXI-COMPLETION",
        "CHK-AXI-CREDITS",
        "CHK-AXI-STREAM-MIN",
        "CHK-RESET-COUNT",
    )
    axi_checker_target_required_ids = (
        "CHK-J2A-CLK-STOP",
        "CHK-J2A-FAULT-STATUS",
        "CHK-J2A-DTM-CAPTURE",
    )
    axi_checker_stream_minimums = {"smc_axi": 1, "smc_otp": 1, "sep_otp": 1}

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_jtag2axi_clock_stop_test_seq,
            "clock_stop",
            specific_knob="DTP_JTAG2AXI_CLOCK_STOP_TEST_LOOPS",
            group_knob="DTP_JTAG2AXI_TEST_LOOPS",
        )
