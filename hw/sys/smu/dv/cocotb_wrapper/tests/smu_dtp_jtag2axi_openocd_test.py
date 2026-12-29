# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_dtp_jtag2axi_openocd_test - OpenOCD on every JTAG2AXI bridge, all enabled."""

from __future__ import annotations

import pyuvm
from seq_lib.smu_dtp_jtag2axi_openocd_test_seq import SmuDtpJtag2axiOpenocdSeq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_dtp_jtag2axi_openocd_test(smu_base_test):
    """OpenOCD writes, reads, loads and verifies through the three bridges in TEST_DEV."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info("DUT_TAG=WRAPPER smu_dtp_jtag2axi_openocd_test SEP=1 TEST_DEV posture")
        seq = SmuDtpJtag2axiOpenocdSeq(self)
        await seq.run()
