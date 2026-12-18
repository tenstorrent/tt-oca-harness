# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared expectations for the root-key revocation and OTP-anchor members.

``public_key_select_*`` and ``CHIPLET_PUBK_REVOKE`` index the same key slots: ROM
classical [5:0], ROM PQC [13:8], and the OTP banks [25:16]. A slot is looked up only in
its own class's band, and the ROM reads an OTP anchor's digest from that slot's fuse
bank. A read-locked bank, or a read-locked ``CHIPLET_PUBK_REVOKE``, refuses the slot as
``OCA_FAIL_CALLBACK_UNAVAILABLE``: the ROM checks the lock and never reads the field.
"""

from __future__ import annotations

from env import sep_manifest_mutate as mm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    MLDSA87_IMAGE,
    PQC_ACCEPTED,
    msg,
    sep_mldsa87_boot_base,
    status_word,
    warn_for,
)

CLASSIC_ACCEPTED = [*PQC_ACCEPTED[:-1], status_word("INFO_EXT", 0x0001)]
PQC_OTP_IMAGE = MLDSA87_IMAGE.with_name("oca_mldsa87_otp_key_boot.bin")
PQC_SIP_KEY1_IMAGE = MLDSA87_IMAGE.with_name("oca_mldsa87_sip_key1_boot.bin")
SIP_KEY1_IMAGE = MLDSA87_IMAGE.with_name("oca_sip_key_boot.bin")


def sel(slot: int) -> str:
    return f"PUBK_SEL=0x{slot:08x}"


def err(result: str) -> str:
    return f"MANIFEST_ERR=0x{mm.boot_err(result):08x}"


def refused_both(result: str) -> list[int]:
    """Both slots refused with ``result``, then the terminal words."""
    warn = warn_for(result)
    return [
        warn,
        warn,
        status_word("ERROR", warn & 0xFFFF),
        status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),
    ]


class sep_root_key_anchor_base(sep_mldsa87_boot_base):
    def expect_refused(
        self, image, slot: int, result: str, per_slot: tuple[str, ...], forbidden: tuple[str, ...]
    ) -> None:
        """Both slots select ``slot`` and are refused with ``result`` before any verify."""
        self.flash_image = image
        self.halts = True
        self.required_markers = (sel(slot), *per_slot, err(result), "MANIFEST_BACKUP")
        self.forbidden_markers = (
            *forbidden,
            "FUSE_VER=",
            "RSA_EXEC",
            "MLDSA_VERIFY_OK",
            "MANIFEST_OK",
            "SBOOT_OFF",
        )
        self.marker_counts = {
            sel(slot): 2,
            **{marker: 2 for marker in per_slot},
            err(result): 2,
            "MANIFEST_BACKUP": 1,
        }
        self.expected_status = refused_both(result)
        self.forbidden_status = (status_word("INFO", msg("SIGNATURE_VALIDATED")),)
        self.abr_cmds_before_backup = 0
        self.abr_cmds_total = 0

    def expect_boot(self, image, slot: int, pqc: bool) -> None:
        """The primary authorizes against ``slot``, verifies and boots."""
        verified = "MLDSA_VERIFY_OK" if pqc else "RSA_VERIFY_OK"
        self.flash_image = image
        self.halts = False
        self.required_markers = (
            sel(slot),
            "PUBK_AUTHORIZED",
            verified,
            "MANIFEST_OK",
            "BL1_JUMP=",
        )
        self.forbidden_markers = (
            "PUBK_OTP_EMPTY",
            "PUBK_UNAUTHORIZED",
            "MANIFEST_ERR=",
            "MANIFEST_BACKUP",
            BACKUP_SRC,
            "SBOOT_OFF",
            "RSA_EXEC" if pqc else "MLDSA_VERIFY_OK",
        )
        self.marker_counts = {sel(slot): 1, "PUBK_AUTHORIZED": 1, verified: 1}
        self.expected_status = PQC_ACCEPTED if pqc else CLASSIC_ACCEPTED
        self.forbidden_status = ()
        self.abr_cmds_before_backup = None
        self.abr_cmds_total = 1 if pqc else 0
