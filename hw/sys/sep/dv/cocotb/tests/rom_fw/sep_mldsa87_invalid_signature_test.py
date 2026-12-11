# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A bad ML-DSA-87 signature fails the primary slot, and the backup boots.

One bit of the primary's PQC signature is flipped. The signature lies outside the
signed region, so manifest_hash and key authorization pass and Adams Bridge runs the
verify. It rejects the signature, the ROM reports WARN INVALID_SIGNATURE and tries the
backup, which verifies and boots. Each slot issues one ML-DSA command.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    NEVER,
    PQC_ACCEPTED,
    SUCCESS_MARKERS,
    msg,
    sep_mldsa87_boot_base,
    status_word,
    warn_for,
)

_ERR = f"MANIFEST_ERR=0x{mm.boot_err('OCA_FAIL_SIGNATURE'):08x}"


@pyuvm.test()
class sep_mldsa87_invalid_signature_test(sep_mldsa87_boot_base):
    """Primary ML-DSA-87 signature bit flip -> WARN INVALID_SIGNATURE -> backup boots."""

    required_markers = (
        "MANIFEST_SRC=0x00001000",
        _ERR,
        "MANIFEST_BACKUP",
        BACKUP_SRC,
        *SUCCESS_MARKERS,
    )
    forbidden_markers = NEVER
    marker_counts = {
        "MANIFEST_PRIMARY": 1,
        "MANIFEST_BACKUP": 1,
        _ERR: 1,
        "PUBK_AUTHORIZED": 2,
        "MLDSA_VERIFY_OK": 1,
        "MANIFEST_OK": 1,
    }
    expected_status = [PQC_ACCEPTED[0], warn_for("OCA_FAIL_SIGNATURE"), *PQC_ACCEPTED]
    forbidden_status = (status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),)
    abr_cmds_before_backup = 1
    abr_cmds_total = 2

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        mm.flip_signature_byte(buf, "primary", byte_index=0, xor_mask=0x01, cls="pqc")
        mm.verify_layout(buf, "primary")
        self.logger.info("CHK-STIMULUS-SIG: primary ML-DSA-87 signature byte 0 bit 0 flipped")
        return buf


sep_mldsa87_invalid_signature_test.check_contract()
