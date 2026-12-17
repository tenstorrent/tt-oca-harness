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
rom.adoc, Fatal ROM Error Codes: "`0x000300xx` carries a validation-library verdict
(`oca_result_t`) in the low byte". tbl:security_inventory, Signature: "`OCA_FAIL_SIGNATURE`".
status-errors.adoc: "The enumeration is
`tools/tt-oca-manifest/validators/oca/lib/oca_validator.h`".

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
* CHK-REFUSED-BEFORE-LOCK: the primary attempt reports no FUSE_SECRETS_LOCK, and the next
  MANIFEST_LOAD_START opens the backup attempt.
* CTRL-LOCK-TAP-LIVE: the backup attempt reports FUSE_SECRETS_LOCK, so the status tap decodes
  the word CHK-REFUSED-BEFORE-LOCK finds absent in the primary.
* CHK-REFUSAL-CODE: the primary attempt prints a `MANIFEST_ERR=` code on the scratch console,
  the only per-attempt carrier of it, and every such code is `0x000300xx` with the
  `OCA_FAIL_SIGNATURE` value of that enumeration in the low byte. The console supplies only the
  observed code. It shows the refusal at the signature step.
* OBS-STAGE-CODES: per attempt, the time of the first VALIDATE_CHECK and MANIFEST_VALIDATED words.
* The staged-directive, backup-boot, no-demotion and DEMOTE_1 end-state checks of
  sep_rom_demotion_refusal_base.

Not graded: whether and where the refused primary reports VALIDATE_CHECK and
MANIFEST_VALIDATED, which no *shall* sentence settles: the [S24] row of tbl:stage_trace lists
VALIDATE_CHECK with the signature failure, while the table's emission order puts [S24] after the
[S23] MANIFEST_VALIDATED, and a manifest is validated only once its signature passes under
secure boot (SEP-ROM-DEM-010, SEP-ROM-MAN-030). Also not graded: the rest of the console, and
`DEMOTE_2`.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_rom_fatal_code_base import (
    first_msg_t,
    hx,
    ps,
    sep_rom_demotion_refusal_base,
)

_BUILD = Path(__file__).resolve().parents[4] / "bootrom" / "prod" / "build"
VALIDATION_VERDICT = 0x0003_0000
MANIFEST_ERR = re.compile(r"MANIFEST_ERR=0x([0-9a-fA-F]{8})")


@pyuvm.test()
class sep_rom_demotion_unvalidated_signature_test(sep_rom_demotion_refusal_base):
    flash_image = os.fspath(_BUILD / "oca_secure_boot.bin")
    preload = "sep_efuse_lc_prod.toml"
    sboot_dis = 0
    refusal_result = "OCA_FAIL_SIGNATURE"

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
        lock_t = first_msg_t(first, "FUSE_SECRETS_LOCK")
        chk.ok(
            "REFUSED-BEFORE-LOCK",
            len(attempts) >= 2 and lock_t is None,
            fuse_secrets_lock_ps=ps(lock_t),
            backup_attempt_ps=ps(attempts[1][0][0] if len(attempts) > 1 else None),
        )
        backup_lock_t = first_msg_t(attempts[1], "FUSE_SECRETS_LOCK") if len(attempts) > 1 else None
        chk.ctrl(
            "LOCK-TAP-LIVE",
            backup_lock_t is not None,
            backup_fuse_secrets_lock_ps=ps(backup_lock_t),
        )
        lo = first[0][0] if first else None
        hi = attempts[1][0][0] if len(attempts) > 1 else None
        codes = [
            int(m.group(1), 16)
            for t, line in obs.console
            if lo is not None and t > lo and (hi is None or t < hi)
            for m in [MANIFEST_ERR.search(line)]
            if m
        ]
        expect = VALIDATION_VERDICT | mm.oca_result(self.refusal_result)
        chk.ok(
            "REFUSAL-CODE",
            bool(codes) and all(c == expect for c in codes),
            codes=[hx(c) for c in codes[:4]],
            expect=hx(expect),
            result=self.refusal_result,
        )
        chk.obs(
            "STAGE-CODES",
            validate_check_ps=[ps(first_msg_t(a, "VALIDATE_CHECK")) for a in attempts],
            manifest_validated_ps=[ps(first_msg_t(a, "MANIFEST_VALIDATED")) for a in attempts],
        )
