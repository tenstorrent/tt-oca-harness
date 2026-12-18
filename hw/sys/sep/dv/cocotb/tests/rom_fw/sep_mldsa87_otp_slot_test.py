# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A PQC manifest anchored on an OTP key slot boots against that slot's fuse bank.

``+sep_mldsa87_otp_slot`` selects the slot and its image:

* ``18``: ``oca_mldsa87_otp_key_boot.bin`` with the test key's digest in
  ``CHIPLET_PUBK_PQC_HASH0`` (``sep_efuse_lc_prod_pqc_bank_chiplet0.toml``).
* ``25``: ``oca_mldsa87_sip_key1_boot.bin`` with it in ``SIP_PUBK_PQC_HASH1``
  (``sep_efuse_lc_prod_pqc_bank_sip1.toml``).

The ROM anchors no PQC key in either slot of its own, so the boot proves it read the
digest from the selected bank.
"""

from __future__ import annotations

import cocotb
import pyuvm
from rom_fw.sep_root_key_anchor_base import (
    PQC_OTP_IMAGE,
    PQC_SIP_KEY1_IMAGE,
    sep_root_key_anchor_base,
)

# Slot -> (image, the fuse bank that must hold its anchor).
_SLOTS = {
    "18": (PQC_OTP_IMAGE, "CHIPLET_PUBK_PQC_HASH0"),
    "25": (PQC_SIP_KEY1_IMAGE, "SIP_PUBK_PQC_HASH1"),
}


@pyuvm.test()
class sep_mldsa87_otp_slot_test(sep_root_key_anchor_base):
    """ML-DSA-87 on OTP slot 18 or 25 -> authorized from the fuse bank, boots."""

    async def run_scenario(self) -> None:
        slot = cocotb.plusargs.get("sep_mldsa87_otp_slot", "")
        assert slot in _SLOTS, (
            f"+sep_mldsa87_otp_slot={slot!r} is not one of {tuple(_SLOTS)}; set it in the testlist"
        )
        image, bank = _SLOTS[slot]
        self.expected_fuses = {bank: None}
        self.expect_boot(image, int(slot), pqc=True)
        await super().run_scenario()
