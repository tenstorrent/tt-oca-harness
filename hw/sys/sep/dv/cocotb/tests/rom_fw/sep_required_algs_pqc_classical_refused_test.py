# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A device that demands PQC refuses a classical-only manifest.

``sep_efuse_lc_prod_required_algs_pqc.toml`` sets ``chiplet_algs`` = 0x2 on PROD. Both
slots of ``oca_secure_boot.bin`` carry only an RSA-3072 signature, so each is refused with
WARN ``SIGNATURE_COHORT_REQUIRED`` before any key is authorized, and the boot ends with
the terminal ERROR words.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_required_algs_base import CLASSICAL_IMAGE, sep_required_algs_base


@pyuvm.test()
class sep_required_algs_pqc_classical_refused_test(sep_required_algs_base):
    """chiplet_algs = 0x2, classical-only manifest -> both slots refused."""

    expected_fuses = {"REQUIRED_ALGS": 0x2}

    async def run_scenario(self) -> None:
        self.expect_cohort_refused(CLASSICAL_IMAGE, 0x2)
        await super().run_scenario()
