# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_sep_isolate_drain_test - SW_RESET_N written with reads pending in the host isolate unit.

Steps S1-S3; per domain CHK-ISODRAIN-<DOMAIN>-HOLD, -ORDER, -RESP and -RELEASE, and the stimulus
guard GUARD-ISODRAIN-REACHED.
Spec: hw/sys/sep/doc/reset_controller.adoc (software reset sequence, isolation paths).

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_sep_isolate_drain_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_sep_isolate_drain_test_seq import smu_sep_isolate_drain_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_sep_isolate_drain_test(smu_base_test):
    """A domain's software reset requested while its host isolate unit holds accepted reads."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info("DUT_TAG=WRAPPER smu_sep_isolate_drain_test SEP=1 ext_in -> sep_in")
        seq = smu_sep_isolate_drain_test_seq(self)
        await seq.run()
        assert seq.done, f"isolate drain scenario incomplete steps={seq.steps}"
