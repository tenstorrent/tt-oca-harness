# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A PQC-only manifest boots on its ML-DSA-87 signature alone.

The primary slot of ``oca_mldsa87_boot.bin`` is verified by Adams Bridge, OTBN never
runs, and the ROM reports SIGNATURE_VALIDATED with sig_classes 0x02. Exactly one
ML-DSA command reaches the accelerator, and the engine is zeroized before BL1 runs.
The BL0 boot-state soft PCR must equal the golden over the primary's manifest hash
with sig_classes 0x02.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw import sep_measurement_golden as mg
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    NEVER,
    PQC_ACCEPTED,
    SUCCESS_MARKERS,
    sep_mldsa87_boot_base,
)

# A PROD boot with no BL2 demotion flag locks non-demoted (measurement.h).
_DEMOTE_PROD_NO_FLAG = 0x2
_SIG_CLASSES_PQC = 0x02


@pyuvm.test()
class sep_mldsa87_boot_test(sep_mldsa87_boot_base):
    """oca_mldsa87_boot boots from the primary on ML-DSA-87."""

    required_markers = ("BOOT_SPI", "MANIFEST_SRC=0x00001000", *SUCCESS_MARKERS, "BL0S_BOOT_PCR=")
    forbidden_markers = (*NEVER, "MANIFEST_ERR=", "MANIFEST_BACKUP", BACKUP_SRC)
    marker_counts = {
        "MANIFEST_PRIMARY": 1,
        "PUBK_AUTHORIZED": 1,
        "MLDSA_VERIFY_OK": 1,
        "MANIFEST_OK": 1,
    }
    expected_status = PQC_ACCEPTED
    abr_cmds_total = 1

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        control = mm.secure_boot_control(buf, "primary")
        assert control == mm.SECURE_BOOT_ENFORCED_BIT | mm.SECURE_BOOT_PQC_BIT, (
            f"primary secure_boot_control is 0x{control:02x}; this test needs a PQC-only manifest"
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
            sig_classes=_SIG_CLASSES_PQC,
        )


sep_mldsa87_boot_test.check_contract()
