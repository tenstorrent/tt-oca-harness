# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_smc_dm_test_rst_bypass_stap_dis_test - SMC debug module in test mode, SMC STAP disabled.

The sequence ``smu_smc_dm_test_rst_bypass_test_seq`` states the overlap, the random fields and the
checks. The testlist entry selects the build that sets SMC_DM_TEST_RST_BYPASS_ENABLE and
JTAG_TEST_RST_BYPASS_ENABLE.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_smc_dm_test_rst_bypass_test_seq import smu_smc_dm_test_rst_bypass_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_smc_dm_test_rst_bypass_stap_dis_test(smu_base_test):
    """The SMC STAP is disabled: in test mode JTAG does not reach the SMC debug module."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info("DUT_TAG=WRAPPER smu_smc_dm_test_rst_bypass_stap_dis_test SEP=1 JTAG")
        await smu_smc_dm_test_rst_bypass_test_seq(self, is_stap_disabled=True).run()
