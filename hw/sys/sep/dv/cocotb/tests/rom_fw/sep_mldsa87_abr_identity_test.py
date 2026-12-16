# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An Adams Bridge that does not report its ML-DSA identity halts the boot, not the slot.

``+sep_abr_identity_corrupt`` makes ``MLDSA_NAME[0]`` read back inverted, so the
accelerator no longer reports the name and version the ROM's ML-DSA verify driver
requires before it uses the engine. ``plat_verify_signature`` checks the identity
before it starts a verify, so the primary of ``oca_mldsa87_boot.bin`` is never
verified: the driver returns ``ABR_DRV_ERR_IDENTITY``. That is a device fault, not a
bad signature, and the backup would be verified by the same engine, so the ROM must
halt without trying it.

The ROM must report ERROR ``SEP_MSG_CRYPTO_HW_FAULT``, INFO_EXT engine ``ROM_ENGINE_ABR``
and INFO_EXT ``ABR_DRV_ERR_IDENTITY``, then halt on ``ROM_ERR_CRYPTO_HW_FAULT_ABR`` with
a FAIL verdict. No ML-DSA command is issued, no slot is reported as refused and the
backup is never read.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    abr_fault_sequence,
    c_value,
    msg,
    sep_mldsa87_boot_base,
    status_word,
)


@pyuvm.test()
class sep_mldsa87_abr_identity_test(sep_mldsa87_boot_base):
    """Adams Bridge identity wrong -> CRYPTO_HW_FAULT (ABR, ERR_IDENTITY) halt, no backup."""

    halts = True
    required_markers = ("MANIFEST_SRC=0x00001000", "PUBK_AUTHORIZED")
    # The halt itself ends the boot, so NEVER's boot-failure markers are not forbidden.
    forbidden_markers = (
        "RSA_EXEC",
        "RSA_VERIFY_OK",
        "SBOOT_OFF",
        "MANIFEST_ERR=",
        "MANIFEST_BACKUP",
        BACKUP_SRC,
        "MLDSA_VERIFY_OK",
        "MANIFEST_OK",
    )
    marker_counts = {"MANIFEST_PRIMARY": 1, "PUBK_AUTHORIZED": 1}
    expected_status = abr_fault_sequence(c_value("abr_driver.h", "ABR_DRV_ERR_IDENTITY"))
    # The fault is the device's, so no slot is reported as refused.
    forbidden_status = (status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),)
    abr_cmds_total = 0


sep_mldsa87_abr_identity_test.check_contract()
