# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A primary signed by an ML-DSA-87 key no anchor names is refused before any verify.

The primary slot comes from ``oca_mldsa87_untrusted_boot.bin``, signed with
``mldsa87_untrusted_private_key.pem`` and selecting ROM PQC slot 8, whose digest is
the trusted test key's. The backup slot is grafted from ``oca_mldsa87_boot.bin``.
Key authorization refuses the primary (WARN INVALID_KEY_HASH) before Adams Bridge is
given a command; the backup verifies and boots.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    MLDSA87_IMAGE,
    NEVER,
    PQC_ACCEPTED,
    SUCCESS_MARKERS,
    msg,
    sep_mldsa87_boot_base,
    status_word,
    warn_for,
)

_UNTRUSTED_IMAGE = MLDSA87_IMAGE.with_name("oca_mldsa87_untrusted_boot.bin")
_ERR = f"MANIFEST_ERR=0x{mm.boot_err('OCA_FAIL_ROOT_KEY_UNAUTHORIZED'):08x}"


@pyuvm.test()
class sep_mldsa87_untrusted_key_test(sep_mldsa87_boot_base):
    """Primary signed by an untrusted ML-DSA-87 key -> WARN INVALID_KEY_HASH, no ABR command."""

    flash_image = _UNTRUSTED_IMAGE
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
        "PUBK_AUTHORIZED": 1,
        "MLDSA_VERIFY_OK": 1,
    }
    expected_status = [PQC_ACCEPTED[0], warn_for("OCA_FAIL_ROOT_KEY_UNAUTHORIZED"), *PQC_ACCEPTED]
    forbidden_status = (status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),)
    abr_cmds_before_backup = 0
    abr_cmds_total = 1

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        trusted = MLDSA87_IMAGE.read_bytes()
        untrusted_key = mm.read_field(buf, "primary", "public_key_pqc")
        assert untrusted_key != mm.read_field(trusted, "primary", "public_key_pqc"), (
            f"{self.flash_image.name} carries the trusted key; the primary would authorize"
        )
        assert mm.read_field(buf, "primary", "public_key_select_pqc") == mm.read_field(
            trusted, "primary", "public_key_select_pqc"
        ), "the untrusted primary must select the same anchor slot as the trusted image"
        mm.graft_slot(buf, trusted, "backup")
        mm.verify_layout(buf, "primary")
        mm.verify_layout(buf, "backup")
        self.logger.info("CHK-STIMULUS-KEY: untrusted primary key, trusted backup grafted")
        return buf


sep_mldsa87_untrusted_key_test.check_contract()
