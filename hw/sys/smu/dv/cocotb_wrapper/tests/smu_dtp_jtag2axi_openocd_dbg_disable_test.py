# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_dtp_jtag2axi_openocd_dbg_disable_test - OpenOCD reports the bus errors of a restricted state."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_dtp_jtag2axi_openocd_test_seq import SmuDtpJtag2axiOpenocdSeq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_dtp_jtag2axi_openocd_dbg_disable_test(smu_base_test):
    """OpenOCD gets bus errors from the disabled fabric bridge and the restricted OTP bridges."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info(
            "DUT_TAG=WRAPPER smu_dtp_jtag2axi_openocd_dbg_disable_test SEP=1 PROD_END posture"
        )
        seq = SmuDtpJtag2axiOpenocdSeq(self)
        await seq.run()
