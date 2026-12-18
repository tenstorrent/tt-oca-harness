# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A PQC demand applies only when secure boot is in effect.

``sep_efuse_lc_prod_sboot_dis_required_algs_pqc.toml`` is PROD with ``SECURE_BOOT_DIS``
set and ``chiplet_algs`` = 0x2. ``+sep_required_algs_image`` selects the image:

* ``unsigned``: ``oca_non_secure_boot.bin`` does not set the secure-boot flag, so secure
  boot is not in effect, the demand is never read, and the image boots.
* ``classical``: ``oca_secure_boot.bin`` sets the flag, which brings the demand back, and
  its classical-only slots are refused with WARN ``SIGNATURE_COHORT_REQUIRED``.
"""

from __future__ import annotations

import cocotb
import pyuvm
from rom_fw.sep_required_algs_base import CLASSICAL_IMAGE, sep_required_algs_base

_PQC = 0x2
_CASES = ("unsigned", "classical")


@pyuvm.test()
class sep_required_algs_pqc_non_secure_test(sep_required_algs_base):
    """SECURE_BOOT_DIS with chiplet_algs = 0x2: unsigned boots, flagged classical refused."""

    expected_sboot_dis = 1
    expected_fuses = {"REQUIRED_ALGS": _PQC}

    async def run_scenario(self) -> None:
        case = cocotb.plusargs.get("sep_required_algs_image", "")
        assert case in _CASES, (
            f"+sep_required_algs_image={case!r} is not one of {_CASES}; set it in the testlist"
        )
        if case == "unsigned":
            self.expect_unsigned_boot()
        else:
            self.expect_cohort_refused(CLASSICAL_IMAGE, _PQC)
        await super().run_scenario()
