# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_sep_abr_mem_kat_test - Adams Bridge known answers through the SMU-routed memory ports.

Steps S1-S3; CHK-ABRMEM-KEYGEN, -SIGN, -VERIFY-READBACK, -VERIFY-ACCEPT, -REJECT-INPUTS,
-VERIFY-REJECT, -KEM-KEYGEN, -KEM-ENCAPS, -KEM-DECAPS, -KEM-REJECT, and the stimulus guard
GUARD-ABRMEM-PORTS.
Spec: hw/sys/sep/doc/adams_bridge.adoc; answers from NIST ACVP (FIPS 204, FIPS 203).

CCACHE_DISABLE=1 python3 tools/dv/run_dv.py --dut smu \\
    --items smu_sep_abr_mem_kat_test --target compile_smu_chiplet
"""

from __future__ import annotations

import pyuvm
from seq_lib.smu_sep_abr_mem_kat_test_seq import smu_sep_abr_mem_kat_test_seq
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_sep_abr_mem_kat_test(smu_base_test):
    """ML-DSA-87 and ML-KEM-1024 answers with the memories behind the SMU's Adams Bridge ports."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        self.logger.info("DUT_TAG=WRAPPER smu_sep_abr_mem_kat_test SEP=1 ext_in -> sep_in")
        seq = smu_sep_abr_mem_kat_test_seq(self)
        await seq.run()
        assert seq.done, f"Adams Bridge known-answer scenario incomplete steps={seq.steps}"
