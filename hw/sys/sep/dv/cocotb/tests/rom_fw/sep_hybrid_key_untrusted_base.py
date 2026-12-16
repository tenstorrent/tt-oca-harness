# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared scenario for a hybrid image whose classical or PQC key no anchor names.

Both slots are affected, so key authorization refuses each with WARN INVALID_KEY_HASH
before any signature of either class is verified, and the boot ends in the final
MANIFEST_LOAD_FAILED. The trusted half of each slot does not carry it.
"""

from __future__ import annotations

from env import sep_manifest_mutate as mm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    msg,
    sep_mldsa87_boot_base,
    status_word,
    warn_for,
)

_ERR = f"MANIFEST_ERR=0x{mm.boot_err('OCA_FAIL_ROOT_KEY_UNAUTHORIZED'):08x}"
_CHECK_HASH = status_word("INFO", msg("CHECK_MANIFEST_HASH"))
_WARN_KEY = warn_for("OCA_FAIL_ROOT_KEY_UNAUTHORIZED")


class sep_hybrid_key_untrusted_base(sep_mldsa87_boot_base):
    halts = True
    required_markers = (
        "MANIFEST_SRC=0x00001000",
        "PUBK_UNAUTHORIZED",
        _ERR,
        "MANIFEST_BACKUP",
        BACKUP_SRC,
        "MANIFEST_ALL_FAILED",
    )
    forbidden_markers = (
        "RSA_EXEC",
        "RSA_VERIFY_OK",
        "MLDSA_VERIFY_OK",
        "MANIFEST_OK",
        "PAYLOAD_OK",
        "SBOOT_OFF",
    )
    marker_counts = {
        "MANIFEST_PRIMARY": 1,
        "MANIFEST_BACKUP": 1,
        "PUBK_UNAUTHORIZED": 2,
        _ERR: 2,
        "MANIFEST_ALL_FAILED": 1,
    }
    expected_status = [
        _CHECK_HASH,
        _WARN_KEY,
        _CHECK_HASH,
        _WARN_KEY,
        status_word("ERROR", _WARN_KEY & 0xFFFF),
        status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),
    ]
    forbidden_status = (status_word("INFO", msg("SIGNATURE_VALIDATED")),)
    abr_cmds_before_backup = 0
    abr_cmds_total = 0
