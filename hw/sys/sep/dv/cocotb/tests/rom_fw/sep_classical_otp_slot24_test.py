# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A classical manifest anchored on OTP key slot 24 boots against SIP_PUBK_HASH1.

``oca_sip_key_boot.bin`` selects slot 24, and ``sep_efuse_lc_prod_sip_key1.toml`` holds
the dev0 RSA-3072 key's digest in ``SIP_PUBK_HASH1``. The ROM verifies the RSA signature
on OTBN and boots without any ML-DSA command.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_root_key_anchor_base import SIP_KEY1_IMAGE, sep_root_key_anchor_base


@pyuvm.test()
class sep_classical_otp_slot24_test(sep_root_key_anchor_base):
    """RSA-3072 on OTP slot 24 -> authorized from SIP_PUBK_HASH1, boots."""

    expected_fuses = {"SIP_PUBK_HASH1": None}

    async def run_scenario(self) -> None:
        self.expect_boot(SIP_KEY1_IMAGE, 24, pqc=False)
        await super().run_scenario()
