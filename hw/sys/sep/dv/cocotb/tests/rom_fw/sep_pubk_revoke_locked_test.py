# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A read-locked revocation word is never read as "nothing revoked".

``sep_efuse_lc_prod_pubk_revoke_locked.toml`` read-locks ``CHIPLET_PUBK_REVOKE`` (LOCKS
bit 17) with no revocation programmed. Each slot of ``oca_mldsa87_boot.bin`` authorizes
its ROM PQC key, then the ROM checks the lock, prints ``PUBK_REVOKE_LOCKED`` and refuses
the slot with ``OCA_FAIL_CALLBACK_UNAVAILABLE`` (WARN ``MANIFEST_LOAD_FAILED``) instead
of reading the word.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_mldsa87_boot_base import MLDSA87_IMAGE
from rom_fw.sep_root_key_anchor_base import sep_root_key_anchor_base


@pyuvm.test()
class sep_pubk_revoke_locked_test(sep_root_key_anchor_base):
    """CHIPLET_PUBK_REVOKE read-locked -> both slots refused, never 'nothing revoked'."""

    expected_fuses = {"LOCKS": 1 << 17, "CHIPLET_PUBK_REVOKE": 0}

    async def run_scenario(self) -> None:
        self.expect_refused(
            MLDSA87_IMAGE,
            8,
            "OCA_FAIL_CALLBACK_UNAVAILABLE",
            ("PUBK_AUTHORIZED", "PUBK_REVOKE_LOCKED"),
            ("PUBK_REVOKE=",),
        )
        await super().run_scenario()
