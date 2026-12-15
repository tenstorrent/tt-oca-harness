# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP VPLAN scenario `dtp_xtrig_toggle_reset_test`."""

from __future__ import annotations

import pyuvm
from dtp_xtrig_base_test import dtp_xtrig_base_test
from seq_lib.dtp_xtrig_toggle_test_seq import dtp_xtrig_toggle_test_seq


@pyuvm.test()
class dtp_xtrig_toggle_reset_test(dtp_xtrig_base_test):
    """The first level after a system reset and the reset of one end of a toggle lane."""

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_xtrig_toggle_test_seq,
            "toggle_reset",
            scenario="toggle_reset",
            specific_knob="DTP_XTRIG_TOGGLE_RESET_TEST_LOOPS",
            group_knob="DTP_XTRIG_TEST_LOOPS",
        )
