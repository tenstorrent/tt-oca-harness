# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_dtp_jtag2axi_clock_ratio_test - JTAG2AXI accesses with ``clk_smu_i`` slower than TCK.

The sequence ``smu_dtp_jtag2axi_clock_ratio_test_seq`` states the clock ratios, the random fields
and the checks. The test runs in cocotb only: this bench drives ``clk_smu_i``, and in SV-UVM the
clock model of the SMC runs that clock at 1.25 ns or 10 ns, which is always faster than TCK.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_dtp_jtag2axi_clock_ratio_test_seq import smu_dtp_jtag2axi_clock_ratio_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_dtp_jtag2axi_clock_ratio_test(smu_base_test):
    """The three JTAG2AXI bridges complete every access at each drawn clock ratio."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info("DUT_TAG=WRAPPER smu_dtp_jtag2axi_clock_ratio_test SEP=1 JTAG")
        await smu_dtp_jtag2axi_clock_ratio_test_seq(self).run()
