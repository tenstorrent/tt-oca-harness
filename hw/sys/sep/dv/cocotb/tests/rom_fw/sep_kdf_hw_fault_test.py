# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A KDF fault during payload decryption must halt, not refuse the slot.

``hmac_fifo_drain_stall_i`` holds the HMAC message FIFO's read side idle from INFO
``DECRYPTION_START``. Nothing between there and the key derivation uses the HMAC, so the
first PRF block of ``oca_derive_payload_key()`` times out in the FIFO wait: the ROM prints
``KDF_HMAC_FAIL`` and the halt reports engine KDF with ``HMAC_ERR_FIFO_TIMEOUT``.

``sep_decrypt_fault_halt_base`` describes the halt, the fuse locks and the SRAM clear it
requires.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_decrypt_fault_halt_base import sep_decrypt_fault_halt_base


@pyuvm.test()
class sep_kdf_hw_fault_test(sep_decrypt_fault_halt_base):
    """HMAC FIFO stalled at the decryption stage: the ROM halts on the KDF."""

    lever = "hmac_fifo_drain_stall_i"
    engine = "KDF"
    raw = ("hmac_sha256.h", "HMAC_ERR_FIFO_TIMEOUT")
    lever_marker = "KDF_HMAC_FAIL"
