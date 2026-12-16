# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A hybrid image whose classical key no selected anchor names is refused in both slots.

Both slots select ROM classical slot 1, which anchors ROM key 1, while carrying ROM key
0, so the classical key is refused at authorization before the PQC key is looked at.
The selector is inside the signed region; the edit rehashes without re-signing, which
key authorization never reaches.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_hybrid_key_untrusted_base import sep_hybrid_key_untrusted_base
from rom_fw.sep_mldsa87_boot_base import HYBRID_IMAGE

# Bit 1 of the 128-bit slot bitmap: ROM classical slot 1.
_ROM_SLOT_1 = 0x02


@pyuvm.test()
class sep_hybrid_classical_key_untrusted_test(sep_hybrid_key_untrusted_base):
    """Classical key not anchored in either slot -> WARN INVALID_KEY_HASH twice -> final ERROR."""

    flash_image = HYBRID_IMAGE
    forbidden_markers = sep_hybrid_key_untrusted_base.forbidden_markers + ("PUBK_AUTHORIZED",)
    required_markers = sep_hybrid_key_untrusted_base.required_markers + ("PUBK_SEL=0x00000001",)

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        for slot in ("primary", "backup"):
            mm.set_field_int(buf, slot, "public_key_select_classic", _ROM_SLOT_1)
            mm.verify_layout(buf, slot)
        self.logger.info("CHK-STIMULUS-KEY: both slots select ROM classical slot 1")
        return buf


sep_hybrid_classical_key_untrusted_test.check_contract()
