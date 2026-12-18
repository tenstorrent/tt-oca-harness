# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A device that demands both classes boots only a hybrid manifest.

``sep_efuse_lc_prod_required_algs_both.toml`` sets ``chiplet_algs`` = 0x3 on PROD.
``+sep_required_algs_image`` selects the image:

* ``pqc``: both slots of ``oca_mldsa87_boot.bin`` carry only an ML-DSA-87 signature and
  are refused with WARN ``SIGNATURE_COHORT_REQUIRED`` before any ML-DSA command.
* ``hybrid``: the primary of ``oca_hybrid_boot.bin`` carries both signatures, verifies on
  OTBN and Adams Bridge, and boots with ``SIGNATURE_VALIDATED`` and sig_classes 0x03.
"""

from __future__ import annotations

import cocotb
import pyuvm
from rom_fw.sep_required_algs_base import MLDSA87_IMAGE, sep_required_algs_base

_BOTH = 0x3
_CASES = ("pqc", "hybrid")


@pyuvm.test()
class sep_required_algs_both_test(sep_required_algs_base):
    """chiplet_algs = 0x3: PQC-only refused, hybrid boots."""

    expected_fuses = {"REQUIRED_ALGS": _BOTH}

    async def run_scenario(self) -> None:
        case = cocotb.plusargs.get("sep_required_algs_image", "")
        assert case in _CASES, (
            f"+sep_required_algs_image={case!r} is not one of {_CASES}; set it in the testlist"
        )
        if case == "pqc":
            self.expect_cohort_refused(MLDSA87_IMAGE, _BOTH)
        else:
            self.expect_hybrid_boot(_BOTH)
        await super().run_scenario()
