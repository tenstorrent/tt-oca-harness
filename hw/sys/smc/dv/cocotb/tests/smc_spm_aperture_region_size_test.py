# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Scratchpad window reach by aperture alias, unchanged by REGION_SIZE writes, over SEP_IN."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_spm_aperture_region_size_test_seq import smc_spm_aperture_region_size_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_spm_aperture_region_size_test(smc_base_test):
    """Local alias, global aperture and ignored REGION_SIZE writes on one scratchpad word."""

    required_evidence = (
        "CHK-NONVAC",
        "CHK-SPM-ALIAS",
        "CHK-SPM-REGION-B2B",
        "CHK-SPM-REGION-INFLIGHT",
        "CHK-SPM-REGION-WRITE-IGNORED",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 6

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_spm_aperture_region_size_test_seq("spm_aperture_region_size_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
