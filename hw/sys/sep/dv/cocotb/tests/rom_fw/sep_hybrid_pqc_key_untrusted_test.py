# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A hybrid image whose ML-DSA-87 key no anchor names is refused in both slots.

``oca_hybrid_pqc_untrusted_boot.bin`` signs both slots' ML-DSA-87 half with
``mldsa87_untrusted_private_key.pem`` while selecting ROM PQC slot 8, whose digest is
the trusted test key's. The classical key on ROM slot 0 is authorized, then the PQC key
is refused, before either signature is verified.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_hybrid_key_untrusted_base import sep_hybrid_key_untrusted_base
from rom_fw.sep_mldsa87_boot_base import HYBRID_PQC_UNTRUSTED_IMAGE


@pyuvm.test()
class sep_hybrid_pqc_key_untrusted_test(sep_hybrid_key_untrusted_base):
    """PQC key not anchored in either slot -> WARN INVALID_KEY_HASH twice -> final ERROR."""

    flash_image = HYBRID_PQC_UNTRUSTED_IMAGE
    required_markers = sep_hybrid_key_untrusted_base.required_markers + (
        "PUBK_SEL=0x00000000",
        "PUBK_SEL=0x00000008",
    )
    marker_counts = {**sep_hybrid_key_untrusted_base.marker_counts, "PUBK_AUTHORIZED": 2}


sep_hybrid_pqc_key_untrusted_test.check_contract()
