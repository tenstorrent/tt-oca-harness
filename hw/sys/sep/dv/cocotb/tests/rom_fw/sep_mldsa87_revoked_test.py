# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A revoked PQC ROM key refuses the manifest that selects it.

``sep_efuse_lc_prod_pubk_revoke8.toml`` sets ``CHIPLET_PUBK_REVOKE`` bit 8, the ROM PQC
slot both manifests of ``oca_mldsa87_boot.bin`` select. Each slot authorizes the key,
reads the revocation word and is refused with WARN ``REVOKED_KEY`` before the
anti-rollback read and before any ML-DSA command.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_mldsa87_boot_base import MLDSA87_IMAGE
from rom_fw.sep_root_key_anchor_base import sep_root_key_anchor_base


@pyuvm.test()
class sep_mldsa87_revoked_test(sep_root_key_anchor_base):
    """CHIPLET_PUBK_REVOKE bit 8 -> both PQC slots refused as REVOKED_KEY."""

    expected_fuses = {"CHIPLET_PUBK_REVOKE": 1 << 8}

    async def run_scenario(self) -> None:
        self.expect_refused(
            MLDSA87_IMAGE,
            8,
            "OCA_FAIL_ROOT_KEY_REVOKED",
            ("PUBK_AUTHORIZED", "PUBK_REVOKE=0x00000100"),
            (),
        )
        await super().run_scenario()
