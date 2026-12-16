# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A hybrid primary with only its RSA-3072 signature bad is refused; the backup boots.

One bit of the primary's RSA-3072 signature is flipped. The signature lies outside the
signed region, so the manifest hash and both key authorizations pass. RSA-3072 is
verified first and fails, so no ML-DSA command is issued for the primary; a valid
ML-DSA-87 half does not carry the slot. The ROM reports WARN INVALID_SIGNATURE and
boots the backup, which verifies both signatures.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    HYBRID_ACCEPTED,
    HYBRID_IMAGE,
    msg,
    sep_mldsa87_boot_base,
    status_word,
    warn_for,
)

_ERR = f"MANIFEST_ERR=0x{mm.boot_err('OCA_FAIL_SIGNATURE'):08x}"


@pyuvm.test()
class sep_hybrid_classical_invalid_test(sep_mldsa87_boot_base):
    """Primary RSA-3072 signature bad -> WARN INVALID_SIGNATURE, no ML-DSA run -> backup boots."""

    flash_image = HYBRID_IMAGE
    required_markers = (
        "MANIFEST_SRC=0x00001000",
        _ERR,
        "MANIFEST_BACKUP",
        BACKUP_SRC,
        "RSA_VERIFY_OK",
        "MLDSA_VERIFY_OK",
        "MANIFEST_OK",
        "PAYLOAD_OK",
        "BL1_JUMP=",
    )
    forbidden_markers = (
        "MANIFEST_ALL_FAILED",
        "MANIFEST_BOOT_FAIL=",
        "SBOOT_OFF",
    )
    marker_counts = {
        "MANIFEST_PRIMARY": 1,
        "MANIFEST_BACKUP": 1,
        _ERR: 1,
        "PUBK_AUTHORIZED": 4,
        "RSA_EXEC": 2,
        "RSA_VERIFY_OK": 1,
        "RSA_PKCS1_FAIL": 1,
        "MLDSA_VERIFY_OK": 1,
        "MANIFEST_OK": 1,
    }
    expected_status = [HYBRID_ACCEPTED[0], warn_for("OCA_FAIL_SIGNATURE"), *HYBRID_ACCEPTED]
    forbidden_status = (status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),)
    abr_cmds_before_backup = 0
    abr_cmds_total = 1

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        mm.flip_signature_byte(buf, "primary", byte_index=0, xor_mask=0x01, cls="classic")
        mm.verify_layout(buf, "primary")
        self.logger.info("CHK-STIMULUS-SIG: primary signature_classic byte 0 bit 0 flipped")
        return buf


sep_hybrid_classical_invalid_test.check_contract()
