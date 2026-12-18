# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
# DV-TESTCASE-CONTRACT: SMC_CPU_RVS ANCHOR: smc_cpu_reset_vector_strap_test
# DV-TESTCASE-CONTRACT-SOURCE: hw/sys/smc/dv/docs/SMC_VPLAN.adoc section 630 `smc_cpu_reset_vector_strap_test` ENV: cocotb
"""smc_cpu_reset_vector_strap_test: boot address straps select each core's reset vector."""

from __future__ import annotations

import pyuvm
from seq_lib._one_shot import _OneShot
from seq_lib.smc_cpu_reset_vector_strap_test_seq import (
    CHECKS,
    STRAP_VECTOR,
    smc_cpu_reset_vector_strap_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_cpu_reset_vector_strap_test(smc_base_test):
    """Cold boot with valid=0 and a non-default vector, then walk the strap and lock legs."""

    core_reset_vector_strap_valid = 0
    core_reset_vector_strap = STRAP_VECTOR

    required_evidence = tuple(sorted(CHECKS))
    min_evidence = len(CHECKS)

    async def run_scenario(self) -> None:
        seq = smc_cpu_reset_vector_strap_test_seq("cpu_reset_vector_strap_seq")

        async def dispatch_reset(item):
            await _OneShot(item, "reset_os").start(self.env.reset_agent.sequencer)

        seq.dispatch_reset = dispatch_reset
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
