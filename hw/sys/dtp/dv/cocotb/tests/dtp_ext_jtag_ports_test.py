# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP external JTAG block ports test."""

from __future__ import annotations

import pyuvm
from dtp_base_test import dtp_base_test
from env.dtp_types import DTP_FEATURE_EXT_JTAG_PORTS, DTP_FEATURE_IR_DECODE
from seq_lib.dtp_ext_jtag_ports_test_seq import dtp_ext_jtag_ports_test_seq


@pyuvm.test()
class dtp_ext_jtag_ports_test(dtp_base_test):
    """The external JTAG block inputs drive the outputs only in the build without the TAP."""

    required_features = (DTP_FEATURE_IR_DECODE, DTP_FEATURE_EXT_JTAG_PORTS)

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_ext_jtag_ports_test_seq,
            "ext_jtag_ports_test_seq",
            specific_knob="DTP_EXT_JTAG_PORTS_TEST_LOOPS",
            default_loops=16,
            group_knob="DTP_DEBUG_TDR_TEST_LOOPS",
        )
