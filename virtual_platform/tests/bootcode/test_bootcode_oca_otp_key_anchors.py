# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

"""OTP-anchored root keys on sep-vp: the PQC banks, SIP_PUBK_HASH1, and read locks.

The VP counterparts of the rom_fw DV members of the same names. Each image selects one
OTP key slot, so it boots only if the ROM reads the anchor digest from that slot's
fuse bank:

* ``oca_mldsa87_otp_key_boot``: ML-DSA-87, slot 18 (``CHIPLET_PUBK_PQC_HASH0``).
* ``oca_mldsa87_sip_key1_boot``: ML-DSA-87, slot 25 (``SIP_PUBK_PQC_HASH1``).
* ``oca_sip_key_boot``: RSA-3072, slot 24 (``SIP_PUBK_HASH1``).

A read-locked anchor bank, or a read-locked ``CHIPLET_PUBK_REVOKE``, cannot be read, so
the ROM refuses the slot with ``OCA_FAIL_CALLBACK_UNAVAILABLE`` and never treats it as an
empty bank or as "nothing revoked". The preloads are the DV configs of the same names.
"""

import dv_env
import pytest
from sepvp import paths
from sepvp.harness import SEP_STATUS_ERROR_RE
from shared import spawn_primary

pytestmark = pytest.mark.bootcode

TIMEOUT = 240

mm = dv_env.load("sep_manifest_mutate")

CONFIGS = paths.OCAH_ROOT / "hw/sys/sep/dv/tb/efuse_preloads/efuse_configurations"
UNAVAILABLE = mm.boot_err("OCA_FAIL_CALLBACK_UNAVAILABLE")
LOAD_FAILED = mm.rom_status_name_for_result(UNAVAILABLE)

# (oca_images key, preload, selected slot, verify marker)
BOOTS = {
    "pqc_slot18": (
        "mldsa87_otp_key",
        "sep_efuse_lc_prod_pqc_bank_chiplet0.toml",
        18,
        "MLDSA_VERIFY_OK",
    ),
    "pqc_slot25": (
        "mldsa87_sip_key1",
        "sep_efuse_lc_prod_pqc_bank_sip1.toml",
        25,
        "MLDSA_VERIFY_OK",
    ),
    "classical_slot24": (
        "sip_key",
        "sep_efuse_lc_prod_sip_key1.toml",
        24,
        "RSA_VERIFY_OK",
    ),
}
# (oca_images key, preload, selected slot, per-slot markers in order)
LOCKED = {
    "pqc_bank_locked": (
        "mldsa87_otp_key",
        "sep_efuse_lc_prod_pqc_bank_locked.toml",
        18,
        ("PUBK_OTP_LOCKED",),
    ),
    "pubk_revoke_locked": (
        "mldsa87",
        "sep_efuse_lc_prod_pubk_revoke_locked.toml",
        8,
        ("PUBK_AUTHORIZED", "PUBK_REVOKE_LOCKED"),
    ),
}


def _run(vp, elf, image, preload, name):
    t = spawn_primary(vp, elf, image, CONFIGS / preload, name, TIMEOUT)
    t.expect(r"LC=PROD\b", timeout=TIMEOUT)
    return t


@pytest.mark.parametrize("case", sorted(BOOTS))
def test_otp_anchored_key_boots(vp, bootcode_elf, oca_images, case):
    """The primary authorizes against the slot's fuse bank, verifies and boots."""
    image, preload, slot, verified = BOOTS[case]
    t = _run(vp, bootcode_elf, oca_images[image], preload, f"oca_otp_anchor_{case}")
    errors = [SEP_STATUS_ERROR_RE, "MANIFEST_BACKUP", "PUBK_OTP_EMPTY", "PUBK_UNAUTHORIZED"]
    t.expect(f"PUBK_SEL=0x{slot:08x}", error_patterns=errors, timeout=TIMEOUT)
    t.expect("PUBK_AUTHORIZED", error_patterns=errors, timeout=TIMEOUT)
    t.expect(verified, error_patterns=errors, timeout=TIMEOUT)
    t.expect_status("SEP_MSG_MANIFEST_VALIDATED", type="INFO", timeout=TIMEOUT)
    t.expect_status("SEP_MSG_STARTING_BL1", type="INFO", timeout=TIMEOUT)
    t.close()


@pytest.mark.parametrize("case", sorted(LOCKED))
def test_read_locked_field_refuses_both_slots(vp, bootcode_elf, oca_images, case):
    """A read-locked anchor or revocation word refuses each slot as unavailable."""
    image, preload, slot, per_slot = LOCKED[case]
    t = _run(vp, bootcode_elf, oca_images[image], preload, f"oca_otp_anchor_{case}")
    errors = [
        SEP_STATUS_ERROR_RE,
        "PUBK_OTP_EMPTY",
        "PUBK_REVOKE=",
        "MLDSA_VERIFY_OK",
        "MANIFEST_OK",
    ]
    for _slot in ("primary", "backup"):
        t.expect(f"PUBK_SEL=0x{slot:08x}", error_patterns=errors, timeout=TIMEOUT)
        for marker in per_slot:
            t.expect(marker, error_patterns=errors, timeout=TIMEOUT)
        t.expect_status(LOAD_FAILED, type="WARN", timeout=TIMEOUT)
        t.expect(f"MANIFEST_ERR=0x{UNAVAILABLE:08x}", error_patterns=errors, timeout=TIMEOUT)
    t.expect_status(LOAD_FAILED, type="ERROR", timeout=TIMEOUT)
    t.close()
