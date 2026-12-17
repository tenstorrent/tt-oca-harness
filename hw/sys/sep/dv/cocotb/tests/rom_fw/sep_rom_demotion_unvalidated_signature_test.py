# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Under secure boot, a demotion directive in a manifest whose signature fails is not honored.

rom.adoc SEP-ROM-DEM-010: "Demotion directives shall be honored only from a *validated*
manifest (manifest hash always; plus signature when secure boot is active)."
The requirements the base grades are quoted in sep_rom_demotion_refusal_base.
tbl:stage_trace, [S23]: "`MANIFEST_LOAD_START` (per attempt); [...] `CHECK_MANIFEST_HASH`;
`CHECK_USAGE_CONSTRAINTS`; `MANIFEST_VALIDATED`" with the failure code
"`INVALID_MANIFEST_HASH`"; [S24]: "`VALIDATE_CHECK`; `READ_BL1_SECURITY_VERSION`" with the
failure codes "`OCA_FAIL_*` (rollback / revoked / key unauthorized / signature / decrypt)";
[S25]: "`FUSE_SECRETS_LOCK`".

PROD lifecycle with secure boot active (`sep_efuse_lc_prod.toml`), SPI boot of the signed
image. The primary carries `BL1_DEMOTION_VALID` and `BL1_DEMOTION_ENABLE` and is rehashed, so
its manifest hash matches and its unchanged signature no longer covers the signed region. The
backup carries no directive. DV shortcut: `+esrc_noise_force` (forced ESRC noise input driven
by esrc_noise_task), as for the other signed PROD boots.

* CTRL-EFUSE-STIMULUS: the preload is the PROD one and leaves SBOOT_DIS clear.
* CHK-STAGED-SIGNATURE-ONLY-DEFECT: the staging changed only the primary's demotion and hash
  fields, the stored hash equals the one computed over the signed region, the signature is the
  shipped one, and the primary still asks for secure-boot enforcement.
* CHK-HASH-PASSED: the primary attempt reports CHECK_MANIFEST_HASH and no
  INVALID_MANIFEST_HASH.
* CHK-REFUSED-AFTER-VALIDATE: the primary attempt reports VALIDATE_CHECK and no
  FUSE_SECRETS_LOCK, and the next MANIFEST_LOAD_START opens the backup attempt.
* The staged-directive, backup-boot, no-demotion and DEMOTE_1 end-state checks of
  sep_rom_demotion_refusal_base.

Not graded: which `OCA_FAIL_*` code the refusal carries, the console, and `DEMOTE_2`.
"""

from __future__ import annotations

import os
from pathlib import Path

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_rom_fatal_code_base import (
    SRI,
    first_msg_t,
    hx,
    is_msg,
    ps,
    sep_rom_demotion_refusal_base,
)

_BUILD = Path(__file__).resolve().parents[4] / "bootrom" / "prod" / "build"


@pyuvm.test()
class sep_rom_demotion_unvalidated_signature_test(sep_rom_demotion_refusal_base):
    flash_image = os.fspath(_BUILD / "oca_secure_boot.bin")
    preload = "sep_efuse_lc_prod.toml"
    sboot_dis = 0

    def stage(self, buf: bytearray) -> None:
        mm.set_demotion(buf, "primary", bl1_valid=True, bl1_enable=True)

    def check_staged(self, chk, shipped: bytes, buf: bytes) -> None:
        base = mm.slot_base("primary")
        stored = bytes(
            buf[base + mm.OFF_MANIFEST_HASH : base + mm.OFF_MANIFEST_HASH + mm.HASH_FIELD_SIZE]
        )
        calc = mm.manifest_hash_field(buf, base)
        outside = self.staged_outside(shipped, buf)
        same_sig = mm.signature(buf, "primary") == mm.signature(shipped, "primary")
        enforced = bool(mm.secure_boot_control(buf, "primary") & mm.SECURE_BOOT_ENFORCED_BIT)
        chk.ok(
            "STAGED-SIGNATURE-ONLY-DEFECT",
            not outside and stored == calc and same_sig and enforced,
            changed_outside=[f"0x{i:x}" for i in outside[:8]],
            hash_matches=stored == calc,
            signature_shipped=same_sig,
            secure_boot_control=f"0x{mm.secure_boot_control(buf, 'primary'):02x}",
        )

    def grade_refusal(self, obs, chk, attempts) -> None:
        first = attempts[0] if attempts else []
        check_t = first_msg_t(first, "CHECK_MANIFEST_HASH")
        invalid_t = first_msg_t(first, "INVALID_MANIFEST_HASH")
        chk.ok(
            "HASH-PASSED",
            check_t is not None and invalid_t is None,
            check_manifest_hash_ps=ps(check_t),
            invalid_manifest_hash_ps=ps(invalid_t),
        )
        validate_t = first_msg_t(first, "VALIDATE_CHECK")
        lock_t = first_msg_t(first, "FUSE_SECRETS_LOCK")
        chk.ok(
            "REFUSED-AFTER-VALIDATE",
            len(attempts) >= 2 and validate_t is not None and lock_t is None,
            validate_check_ps=ps(validate_t),
            fuse_secrets_lock_ps=ps(lock_t),
            backup_attempt_ps=ps(attempts[1][0][0] if len(attempts) > 1 else None),
        )
        chk.info(
            "PRIMARY-REFUSAL-WORDS",
            words=[
                hx(w)
                for t, w in first
                if validate_t is not None and t >= validate_t and not is_msg(w, SRI)
            ][:8],
        )
