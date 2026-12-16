# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A hybrid manifest boots when both its RSA-3072 and ML-DSA-87 signatures verify.

The primary slot of ``oca_hybrid_boot.bin`` enforces both classes (secure_boot_control
0x07). The ROM authorizes the classical key on ROM slot 0 and the PQC key on ROM PQC
slot 8, verifies the RSA-3072 signature on OTBN and then the ML-DSA-87 signature on
Adams Bridge, and reports SIGNATURE_VALIDATED with sig_classes 0x03. Exactly one
ML-DSA command is issued, and the boot-state measurement records both classes.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw import sep_measurement_golden as mg
from rom_fw.sep_mldsa87_boot_base import HYBRID_ACCEPTED, HYBRID_IMAGE, sep_mldsa87_boot_base

# A PROD boot with no BL2 demotion flag locks non-demoted (measurement.h).
_DEMOTE_PROD_NO_FLAG = 0x2
_HYBRID_CONTROL = mm.SECURE_BOOT_ENFORCED_BIT | mm.SECURE_BOOT_CLASSIC_BIT | mm.SECURE_BOOT_PQC_BIT


@pyuvm.test()
class sep_hybrid_boot_test(sep_mldsa87_boot_base):
    """Hybrid primary: both signatures verify -> SIGNATURE_VALIDATED, sig_classes 0x03."""

    flash_image = HYBRID_IMAGE
    required_markers = (
        "MANIFEST_SRC=0x00001000",
        "PUBK_SEL=0x00000000",
        "PUBK_SEL=0x00000008",
        "RSA_VERIFY_OK",
        "MLDSA_VERIFY_OK",
        "MANIFEST_OK",
        "PAYLOAD_OK",
        "BL1_JUMP=",
    )
    forbidden_markers = (
        "RSA_PKCS1_FAIL",
        "MANIFEST_ERR=",
        "MANIFEST_BACKUP",
        "MANIFEST_ALL_FAILED",
        "SBOOT_OFF",
    )
    marker_counts = {
        "MANIFEST_PRIMARY": 1,
        "PUBK_AUTHORIZED": 2,
        "RSA_EXEC": 1,
        "RSA_VERIFY_OK": 1,
        "MLDSA_VERIFY_OK": 1,
        "MANIFEST_OK": 1,
    }
    expected_status = HYBRID_ACCEPTED
    abr_cmds_total = 1

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        control = mm.secure_boot_control(buf, "primary")
        assert control == _HYBRID_CONTROL, (
            f"primary secure_boot_control is 0x{control:02x}; this test needs a hybrid manifest"
        )
        mm.verify_layout(buf, "primary")
        self._manifest_hash = bytes(mm.manifest_hash(buf, "primary"))
        return buf

    def check_boot(self, console: list[str]) -> None:
        mg.assert_boot_pcr(
            self.logger,
            console,
            self._manifest_hash,
            lc_state=self._lc_state,
            secure_boot=1,
            sboot_dis=self._sboot_dis,
            demotion_decision=_DEMOTE_PROD_NO_FLAG,
            sig_classes=mg.SIG_CLASS_CLASSIC | mg.SIG_CLASS_PQC,
        )


sep_hybrid_boot_test.check_contract()
