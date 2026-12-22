# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A demotion directive in a manifest whose hash does not match is not honored.

rom.adoc SEP-ROM-DEM-010: "Demotion directives shall be honored only from a *validated*
manifest (manifest hash always; plus signature when secure boot is active)."
The requirements the base grades are quoted in sep_rom_demotion_refusal_base.
tbl:stage_trace, [S23]: "`MANIFEST_LOAD_START` (per attempt); [...] `CHECK_MANIFEST_HASH`;
`CHECK_USAGE_CONSTRAINTS`; `MANIFEST_VALIDATED`" with the failure code
"`INVALID_MANIFEST_HASH`"; [S24]: "`VALIDATE_CHECK`".

PROD lifecycle with secure boot disabled by fuse (`sep_efuse_lc_prod_sboot_dis.toml`), SPI
boot of the unsigned image. The primary carries `BL1_DEMOTION_VALID` and
`BL1_DEMOTION_ENABLE`, is rehashed, and then has bit 0 of its stored manifest hash inverted,
so the hash is its only defect. The backup carries no directive.

* CTRL-EFUSE-STIMULUS: the preload is the PROD, SBOOT_DIS one and burns SBOOT_DIS.
* CHK-STAGED-HASH-ONLY-DEFECT: the staging changed only the primary's demotion and hash
  fields, and the stored hash differs from the one computed over the primary's signed region.
* CHK-REFUSED-AT-HASH: the primary attempt reports CHECK_MANIFEST_HASH then
  INVALID_MANIFEST_HASH and neither VALIDATE_CHECK nor MANIFEST_VALIDATED, and the next
  MANIFEST_LOAD_START opens the backup attempt. The VALIDATE_CHECK term is supplementary: the
  INVALID_MANIFEST_HASH word and the absent MANIFEST_VALIDATED, which CHK-BACKUP-BOOTED sees in
  the backup on the same tap, carry the refusal.
* The staged-directive, backup-boot, no-demotion and DEMOTE_1 end-state checks of
  sep_rom_demotion_refusal_base.

Not graded: the console, the retry policy beyond the two slots, and `DEMOTE_2`.
"""

from __future__ import annotations

import os
from pathlib import Path

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_rom_fatal_code_base import first_msg_t, hx, ps, sep_rom_demotion_refusal_base

_BUILD = Path(__file__).resolve().parents[4] / "bootrom" / "prod" / "build"


@pyuvm.test()
class sep_rom_demotion_unvalidated_hash_test(sep_rom_demotion_refusal_base):
    flash_image = os.fspath(_BUILD / "oca_non_secure_boot.bin")
    preload = "sep_efuse_lc_prod_sboot_dis.toml"
    sboot_dis = 1
    max_run_cycles = 6_500_000

    def stage(self, buf: bytearray) -> None:
        mm.set_demotion(buf, "primary", bl1_valid=True, bl1_enable=True)
        mm.corrupt_manifest_hash(buf, "primary", byte_index=0, xor_mask=0x01)

    def check_staged(self, chk, shipped: bytes, buf: bytes) -> None:
        base = mm.slot_base("primary")
        stored = bytes(
            buf[base + mm.OFF_MANIFEST_HASH : base + mm.OFF_MANIFEST_HASH + mm.HASH_FIELD_SIZE]
        )
        calc = mm.manifest_hash_field(buf, base)
        outside = self.staged_outside(shipped, buf)
        chk.ok(
            "STAGED-HASH-ONLY-DEFECT",
            not outside and stored != calc,
            changed_outside=[f"0x{i:x}" for i in outside[:8]],
            stored=stored[:32].hex(),
            computed=calc[:32].hex(),
        )

    def grade_refusal(self, obs, chk, attempts) -> None:
        first = attempts[0] if attempts else []
        check_t = first_msg_t(first, "CHECK_MANIFEST_HASH")
        invalid_t = first_msg_t(first, "INVALID_MANIFEST_HASH")
        later = [
            n for n in ("VALIDATE_CHECK", "MANIFEST_VALIDATED") if first_msg_t(first, n) is not None
        ]
        chk.ok(
            "REFUSED-AT-HASH",
            len(attempts) >= 2
            and check_t is not None
            and invalid_t is not None
            and check_t < invalid_t
            and not later,
            check_manifest_hash_ps=ps(check_t),
            invalid_manifest_hash_ps=ps(invalid_t),
            later_in_attempt=later,
            backup_attempt_ps=ps(attempts[1][0][0] if len(attempts) > 1 else None),
            last_primary_word=hx(first[-1][1] if first else None),
        )
