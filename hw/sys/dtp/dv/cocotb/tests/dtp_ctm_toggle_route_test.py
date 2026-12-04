# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP VPLAN scenario `dtp_ctm_toggle_route_test`."""

from __future__ import annotations

import pyuvm
from dtp_xtrig_base_test import dtp_xtrig_base_test
from seq_lib.dtp_xtrig_toggle_test_seq import dtp_xtrig_toggle_test_seq


@pyuvm.test()
class dtp_ctm_toggle_route_test(dtp_xtrig_base_test):
    """Routes between a toggle lane and a wire-OR lane, a toggle lane and an external CTP in each mode."""

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_xtrig_toggle_test_seq,
            "ctm_toggle_routes",
            scenario="ctm_toggle_routes",
            specific_knob="DTP_CTM_TOGGLE_ROUTE_TEST_LOOPS",
            group_knob="DTP_XTRIG_TEST_LOOPS",
        )
