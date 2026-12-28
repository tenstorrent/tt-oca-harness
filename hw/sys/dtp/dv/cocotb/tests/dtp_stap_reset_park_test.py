# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP VPLAN scenario `dtp_stap_reset_park_test`."""

from __future__ import annotations

import pyuvm
from dtp_base_test import dtp_base_test
from env.dtp_stap_3dcr_model import STAP_ORDER
from seq_lib.dtp_stap_scan_test_seq import dtp_stap_scan_test_seq


@pyuvm.test()
class dtp_stap_reset_park_test(dtp_base_test):
    """Each 3DCR reset drives every STAP host TMS high and parks the downstream TAPs."""

    # The parked state is read from a downstream TAP behind every port.
    stap_ds_attach = STAP_ORDER

    async def run_scenario(self) -> None:
        await self.start_looped_seq(
            dtp_stap_scan_test_seq,
            "reset_park",
            scenario="reset_park",
            specific_knob="DTP_STAP_RESET_PARK_TEST_LOOPS",
            group_knob="DTP_SCAN_TEST_LOOPS",
        )
