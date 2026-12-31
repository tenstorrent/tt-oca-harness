# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_sep_otbn_mem_walk_test - OTBN memory walk through the SMU-routed memory ports.

Steps S1-S3; CHK-OTBNMEM-IDLE, -IMEM, -DMEM, -DESCENDING and the stimulus guard
GUARD-OTBNMEM-PORTS.
Spec: hw/sys/sep/doc/otbn.adoc and the OTBN register description (STATUS, IMEM, DMEM).

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_sep_otbn_mem_walk_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_sep_otbn_mem_walk_test_seq import smu_sep_otbn_mem_walk_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_sep_otbn_mem_walk_test(smu_base_test):
    """Words written to the OTBN memories behind the SMU's ports read back unchanged."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info("DUT_TAG=WRAPPER smu_sep_otbn_mem_walk_test SEP=1 ext_in -> sep_in")
        seq = smu_sep_otbn_mem_walk_test_seq(self)
        await seq.run()
        assert seq.done, f"OTBN memory walk incomplete steps={seq.steps}"
