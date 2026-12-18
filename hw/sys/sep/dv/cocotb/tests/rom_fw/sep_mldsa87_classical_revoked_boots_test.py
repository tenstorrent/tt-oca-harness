# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Revoking a classical ROM key does not reach a PQC key.

``sep_efuse_lc_prod_pubk_revoke0.toml`` sets ``CHIPLET_PUBK_REVOKE`` bit 0, classical ROM
slot 0. ``oca_mldsa87_boot.bin`` selects PQC ROM slot 8, so the primary reads the
revocation word, finds its own slot clear, verifies on Adams Bridge and boots.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_mldsa87_boot_base import MLDSA87_IMAGE
from rom_fw.sep_root_key_anchor_base import sep_root_key_anchor_base

_REVOKE_WORD = "PUBK_REVOKE=0x00000001"


@pyuvm.test()
class sep_mldsa87_classical_revoked_boots_test(sep_root_key_anchor_base):
    """CHIPLET_PUBK_REVOKE bit 0 -> the PQC-only image on slot 8 still boots."""

    expected_fuses = {"CHIPLET_PUBK_REVOKE": 1 << 0}

    async def run_scenario(self) -> None:
        self.expect_boot(MLDSA87_IMAGE, 8, pqc=True)
        self.required_markers = (*self.required_markers, _REVOKE_WORD)
        self.marker_counts = {**self.marker_counts, _REVOKE_WORD: 1}
        await super().run_scenario()
