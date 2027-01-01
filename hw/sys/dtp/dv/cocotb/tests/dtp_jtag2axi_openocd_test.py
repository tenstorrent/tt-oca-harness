# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP VPLAN scenario `dtp_jtag2axi_openocd_test`."""

from __future__ import annotations

import pyuvm
from dtp_base_test import dtp_base_test
from env.dtp_types import JTAG2AXI_TARGETS
from seq_lib.dtp_jtag2axi_openocd_test_seq import dtp_jtag2axi_openocd_test_seq


@pyuvm.test()
class dtp_jtag2axi_openocd_test(dtp_base_test):
    """On every bridge OpenOCD, set up as the Programmer's Guide gives, finds the scan
    chain of its setup, fails to examine the target, reads DTMCS, recovers from busy DMI
    statuses, and completes System Bus Access writes and reads at every access size through
    ``riscv dmi_write`` and ``riscv dmi_read``.
    """

    use_axi_scoreboard = True
    # OpenOCD's busy recovery rescans the DMI about 60 TCK cycles after an
    # update. With the system clock slower than TCK, the settle bound can be
    # longer than that, and the bridge model predicts no outcome for such a
    # rescan.
    core_clock_not_slower = True
    axi_checker_required_ids = (
        "CHK-AXI-RESP",
        "CHK-AXI-RDATA",
        "CHK-AXI-STRB",
        "CHK-AXI-WMEM",
        "CHK-AXI-COMPLETION",
        "CHK-AXI-CREDITS",
        "CHK-AXI-STREAM-MIN",
        "CHK-J2A-BUS-REQ",
    )
    axi_checker_target_required_ids = (
        "CHK-J2A-OCD-CHAIN",
        "CHK-J2A-OCD-SESSION",
        "CHK-J2A-OCD-EXAMINE",
        "CHK-J2A-OCD-DTMCS",
        "CHK-J2A-OCD-BUSY",
    )
    # Three transactions per access size: a write, and a full-beat write and a read.
    axi_checker_stream_minimums = {
        name: 3 * (cfg.data_size + 1) for name, cfg in JTAG2AXI_TARGETS.items()
    }

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_jtag2axi_openocd_test_seq,
            "openocd",
            specific_knob="DTP_JTAG2AXI_OPENOCD_TEST_LOOPS",
            group_knob="DTP_JTAG2AXI_TEST_LOOPS",
        )
