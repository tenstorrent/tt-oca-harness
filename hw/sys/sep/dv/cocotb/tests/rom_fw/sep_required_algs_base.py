# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared expectations for the REQUIRED_ALGS posture members.

``REQUIRED_ALGS.chiplet_algs`` is the signature cohort the device demands of the ROOT key:
bit 0 classical, bit 1 PQC. The validator checks it before it authorizes a key or
verifies a signature, so a refused or halted slot never prints ``PUBK_AUTHORIZED`` or
``RSA_EXEC`` and issues no ML-DSA command.
"""

from __future__ import annotations

from env import sep_manifest_mutate as mm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    HYBRID_ACCEPTED,
    HYBRID_IMAGE,
    MLDSA87_IMAGE,
    c_value,
    msg,
    sep_mldsa87_boot_base,
    status_word,
    warn_for,
)

CLASSICAL_IMAGE = MLDSA87_IMAGE.with_name("oca_secure_boot.bin")
UNSIGNED_IMAGE = MLDSA87_IMAGE.with_name("oca_non_secure_boot.bin")
COHORT_ERR = f"MANIFEST_ERR=0x{mm.boot_err('OCA_FAIL_SIGNATURE_COHORT_REQUIRED'):08x}"

# Markers that show the validator went past the posture check.
PAST_POSTURE = ("PUBK_AUTHORIZED", "RSA_EXEC", "MLDSA_VERIFY_OK", "MANIFEST_OK", "BL1_JUMP=")


def root_marker(algs: int) -> str:
    return f"REQUIRED_ALGS_ROOT=0x{algs:08x}"


def posture_halt_sequence(raw: int) -> list[int]:
    """The status words of a posture halt reporting ``raw``."""
    return [
        status_word("ERROR", msg("SIGNATURE_POSTURE_INVALID")),
        status_word("INFO_EXT", raw),
        status_word("ERROR", c_value("errors.h", "ROM_ERR_SIGNATURE_POSTURE")),
    ]


# Both slots refused for the cohort, then the terminal words.
COHORT_REFUSED = [
    warn_for("OCA_FAIL_SIGNATURE_COHORT_REQUIRED"),
    warn_for("OCA_FAIL_SIGNATURE_COHORT_REQUIRED"),
    status_word("ERROR", msg("SIGNATURE_COHORT_REQUIRED")),
    status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),
]
UNSIGNED_ACCEPTED = [
    status_word("INFO", msg("MANIFEST_VALIDATED")),
    status_word("INFO", msg("PAYLOAD_VALIDATED")),
]
SIGNATURE_VALIDATED = status_word("INFO", msg("SIGNATURE_VALIDATED"))


class sep_required_algs_base(sep_mldsa87_boot_base):
    """A REQUIRED_ALGS member whose expectations a plusarg may choose at run time."""

    def expect_halt(self, raw: int) -> None:
        """The first slot halts on the posture before any key or signature work."""
        self.halts = True
        self.required_markers = ("MANIFEST_SRC=0x00001000",)
        self.forbidden_markers = PAST_POSTURE + (
            "REQUIRED_ALGS_ROOT=",
            "MANIFEST_ERR=",
            "MANIFEST_BACKUP",
            BACKUP_SRC,
            "SBOOT_OFF",
        )
        self.marker_counts = {"MANIFEST_PRIMARY": 1}
        self.expected_status = posture_halt_sequence(raw)
        self.forbidden_status = (status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),)
        self.abr_cmds_before_backup = None
        self.abr_cmds_total = 0

    def expect_cohort_refused(self, image, algs: int) -> None:
        """Both slots refused for the demanded cohort they do not carry."""
        self.flash_image = image
        self.halts = True
        self.required_markers = (root_marker(algs), COHORT_ERR, "MANIFEST_BACKUP")
        self.forbidden_markers = PAST_POSTURE + ("SBOOT_OFF",)
        self.marker_counts = {root_marker(algs): 2, COHORT_ERR: 2, "MANIFEST_BACKUP": 1}
        self.expected_status = COHORT_REFUSED
        self.forbidden_status = (SIGNATURE_VALIDATED,)
        self.abr_cmds_before_backup = 0
        self.abr_cmds_total = 0

    def expect_hybrid_boot(self, algs: int) -> None:
        """The hybrid primary meets the demand and boots on both signatures."""
        self.flash_image = HYBRID_IMAGE
        self.halts = False
        self.required_markers = (
            root_marker(algs),
            "RSA_VERIFY_OK",
            "MLDSA_VERIFY_OK",
            "MANIFEST_OK",
            "BL1_JUMP=",
        )
        self.forbidden_markers = ("MANIFEST_ERR=", "MANIFEST_BACKUP", "SBOOT_OFF")
        self.marker_counts = {root_marker(algs): 1}
        self.expected_status = HYBRID_ACCEPTED
        self.forbidden_status = ()
        self.abr_cmds_before_backup = None
        self.abr_cmds_total = 1

    def expect_unsigned_boot(self) -> None:
        """Secure boot is not in effect: the unsigned primary boots and no demand is read."""
        self.flash_image = UNSIGNED_IMAGE
        self.halts = False
        self.required_markers = ("SBOOT_OFF", "MANIFEST_OK", "BL1_JUMP=")
        self.forbidden_markers = (
            "REQUIRED_ALGS_ROOT=",
            "PUBK_AUTHORIZED",
            "RSA_EXEC",
            "MLDSA_VERIFY_OK",
            "MANIFEST_ERR=",
            "MANIFEST_BACKUP",
        )
        self.marker_counts = {}
        self.expected_status = UNSIGNED_ACCEPTED
        self.forbidden_status = (SIGNATURE_VALIDATED,)
        self.abr_cmds_before_backup = None
        self.abr_cmds_total = 0
