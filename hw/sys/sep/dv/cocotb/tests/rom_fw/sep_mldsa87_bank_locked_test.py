# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A read-locked PQC anchor bank refuses the slot that selects it.

``sep_efuse_lc_prod_pqc_bank_locked.toml`` holds the test key's digest in
``CHIPLET_PUBK_PQC_HASH0`` and read-locks it (LOCKS bit 47), so only the lock can explain
the outcome. Both slots of ``oca_mldsa87_otp_key_boot.bin`` select slot 18; the ROM
checks the lock, prints ``PUBK_OTP_LOCKED`` and refuses each slot with
``OCA_FAIL_CALLBACK_UNAVAILABLE`` (WARN ``MANIFEST_LOAD_FAILED``) without reading the
bank or authorizing the key.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_root_key_anchor_base import PQC_OTP_IMAGE, sep_root_key_anchor_base


@pyuvm.test()
class sep_mldsa87_bank_locked_test(sep_root_key_anchor_base):
    """CHIPLET_PUBK_PQC_HASH0 read-locked -> both slot-18 manifests refused."""

    expected_fuses = {"LOCKS": 1 << 47, "CHIPLET_PUBK_PQC_HASH0": None}

    async def run_scenario(self) -> None:
        self.expect_refused(
            PQC_OTP_IMAGE,
            18,
            "OCA_FAIL_CALLBACK_UNAVAILABLE",
            ("PUBK_OTP_LOCKED",),
            ("PUBK_AUTHORIZED", "PUBK_OTP_EMPTY"),
        )
        await super().run_scenario()
