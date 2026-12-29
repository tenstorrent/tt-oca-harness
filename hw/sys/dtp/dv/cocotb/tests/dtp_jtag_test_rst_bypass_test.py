# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP VPLAN scenario `dtp_jtag_test_rst_bypass_test`."""

from __future__ import annotations

import pyuvm
from dtp_base_test import dtp_base_test
from env.dtp_types import (
    DTP_FEATURE_BYPASS,
    DTP_FEATURE_IDCODE,
    DTP_FEATURE_IR_DECODE,
    DTP_FEATURE_TAP_RESET,
)
from ocah_lib import OcahKnobs
from seq_lib.dtp_jtag_test_rst_bypass_test_seq import dtp_jtag_test_rst_bypass_test_seq


@pyuvm.test()
class dtp_jtag_test_rst_bypass_test(dtp_base_test):
    """In test mode the TAP resets follow TRST, and each debug disable keeps its path closed."""

    required_features = (
        DTP_FEATURE_IR_DECODE,
        DTP_FEATURE_IDCODE,
        DTP_FEATURE_BYPASS,
        DTP_FEATURE_TAP_RESET,
    )

    async def run_scenario(self) -> None:
        seq = dtp_jtag_test_rst_bypass_test_seq(
            "jtag_test_rst_bypass",
            scenario_seed=self.base_seed(),
            # The scenario runs once: the instruction rounds and the
            # debug-disable rows are its seeded iterations.
            instruction_rounds=OcahKnobs.get_int_min("DTP_JTAG_TEST_RST_BYPASS_TEST_LOOPS", 2, 1),
            multi_hot_rows=OcahKnobs.get_int_min("DTP_DBG_DISABLE_MULTI_HOT_ROWS", 6, 1),
        )
        await self.start_seq(seq)
