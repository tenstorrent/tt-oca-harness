# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""BL1 re-sealed to end at the top of SEP SRAM boots from SEP SRAM to its PASS verdict.

The contract is in sep_rom_bl1_entry_base. The ROM boots the signed secure image over SPI on a
PROD eFuse image, as sep_rom_gate_skip_crypto_secure_test does. Before the flash is preloaded,
the leaf moves BL1's load_addr so the image ends at the end of SEP SRAM (set_bl1_load_end,
which re-seals the TOC entry, the payload hashes, the manifest hash and the signature). The TOC
entry is decoded from that re-sealed image.

rom.adoc:

* SEP-ROM-MAN-060: "`[load_addr, load_addr + length)` shall lie entirely within *one permitted
  execution region*" and "*SEP SRAM* — permitted only when the ROM is built with
  `BL1_SRAM_EXEC_ENABLE` non-zero." "**The default is enabled**".
* Release and Jump ([S29]), item 3: "That value selects the released rule, ICCM (entry 5 of
  <<tbl:pmp_regions>>) when the value lies in ICCM, else SEP SRAM (entry 3), and is the entry
  of item 4." Item 4: "Control transfers to `load_addr + entry_point` (SEP-ROM-MAN-050/-060)".

Payload Staging and Image Placement: "The manifest body is loaded to the base of SEP SRAM; the
payload is staged at `payload_offset` from it". A BL1 range that overlapped that span would
overwrite the staged TOC it is copied from, so the placement check also requires the two to be
disjoint.

Checks: CHK-PLACEMENT (the decoded TOC places BL1's load range inside SEP SRAM and disjoint
from the staged manifest and payload), CHK-CONSOLE (one BL1_DST=SRAM, no BL1_DST=ICCM and one
BL1_COPIED), CHK-RELEASE (one PMP write after the cold rule set, adding X to the SEP SRAM rule),
CHK-FIRST-FETCH (the first post-mret retirement is a non-trap retirement at the decoded TOC
entry) and CHK-BL1-PASS (BL1's PASS verdict, with no exception trap; interrupts are listed).

Not graded: a fault on this path.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from env import sep_payload_mutate as pm
from rom_fw.sep_rom_bl1_entry_base import (
    PMP_RULE,
    SLOT,
    SRAM_BASE,
    SRAM_SIZE,
    grade_release,
    hx,
    sep_rom_bl1_entry_base,
    staged_bl1,
)
from rom_fw.sep_rom_gate_withheld_base import SECURE_FLASH_IMAGE


def staged_payload_end(buf: bytearray) -> int:
    """SEP SRAM address just past the staged payload, which sits at payload_offset from the base."""
    return (
        SRAM_BASE
        + pm.payload_base(buf, SLOT)
        - mm.slot_base(SLOT)
        + pm.manifest_payload_length(buf, SLOT)
    )


@pyuvm.test()
class sep_rom_bl1_sram_boot_test(sep_rom_bl1_entry_base):
    flash_image = SECURE_FLASH_IMAGE
    efuse_from_preload = True

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        pm.set_bl1_load_end(buf, SLOT, SRAM_BASE + SRAM_SIZE)
        self._bl1 = staged_bl1(buf)
        return buf

    def grade(self, obs, chk) -> None:
        bl1 = self.bl1
        chk.info("TOC-ENTRY", entry=hx(bl1.entry), toc=bl1.describe())
        staged_end = staged_payload_end(bl1.buf)
        lo, hi = bl1.load_addr, bl1.load_addr + bl1.length
        chk.ok(
            "PLACEMENT",
            SRAM_BASE <= lo < hi <= SRAM_BASE + SRAM_SIZE and lo >= staged_end,
            bl1=f"{hx(lo)}-{hx(hi)}",
            sram=f"{hx(SRAM_BASE)}-{hx(SRAM_BASE + SRAM_SIZE)}",
            staged=f"{hx(SRAM_BASE)}-{hx(staged_end)}",
        )
        lines = [line.strip() for line in obs.lines()]
        chk.ok(
            "CONSOLE",
            lines.count("BL1_DST=SRAM") == 1
            and "BL1_DST=ICCM" not in lines
            and lines.count("BL1_COPIED") == 1,
            bl1_dst_sram=lines.count("BL1_DST=SRAM"),
            bl1_dst_iccm=lines.count("BL1_DST=ICCM"),
            bl1_copied=lines.count("BL1_COPIED"),
        )
        grade_release(obs, chk, PMP_RULE[SRAM_BASE], toc=hx(bl1.entry))
        post = obs.post_mret
        chk.ok(
            "FIRST-FETCH",
            post is not None and not (post.exc or post.interrupt) and post.pc == bl1.entry,
            post_mret_pc=hx(post.pc if post else None),
            trapped=bool(post and (post.exc or post.interrupt)),
            want_pc=hx(bl1.entry),
        )
        exc = [r for r in obs.traps if r.exc and not r.interrupt]
        chk.ok(
            "BL1-PASS",
            obs.verdict_pass() is True and not exc,
            verdict_pass=obs.verdict_pass(),
            exceptions=[f"0x{r.pc:08x}:cause={r.ecause}" for r in exc[:4]],
            interrupts=[f"0x{r.pc:08x}:cause={r.ecause}" for r in obs.traps if r.interrupt][:4],
        )
