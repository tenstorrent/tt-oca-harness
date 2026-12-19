# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP IC_RESET override gate test."""

from __future__ import annotations

import pyuvm
from dtp_base_test import dtp_base_test
from env.dtp_types import DTP_FEATURE_EXT_JTAG_PORTS, DTP_FEATURE_IR_DECODE
from seq_lib.dtp_jtag_ic_reset_gate_test_seq import dtp_jtag_ic_reset_gate_test_seq


@pyuvm.test()
class dtp_jtag_ic_reset_gate_test(dtp_base_test):
    """A closed lifecycle level holds the IC_RESET overrides it gates at 0, with no clock edge."""

    required_features = (DTP_FEATURE_IR_DECODE, DTP_FEATURE_EXT_JTAG_PORTS)

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_jtag_ic_reset_gate_test_seq,
            "jtag_ic_reset_gate_test_seq",
            specific_knob="DTP_JTAG_IC_RESET_GATE_TEST_LOOPS",
            default_loops=16,
            group_knob="DTP_DEBUG_TDR_TEST_LOOPS",
        )
