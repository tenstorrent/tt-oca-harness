# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The release's region decision is faulted; the SEP SRAM rule opens and the ICCM entry traps.

The contract is in sep_rom_bl1_entry_base. Once DMA_INIT_OK ([S20], after the [S17] self-hash)
is on the console, the branch of rom_handoff_bl1 that chooses between the two release arms (one
writes pmpcfg0, the other pmpcfg1) is sent to the SEP SRAM arm, while BL1 and its TOC entry lie
in ICCM.

rom.adoc, Release and Jump ([S29]), item 3: "That value selects the released rule, ICCM
(entry 5 of <<tbl:pmp_regions>>) when the value lies in ICCM, else SEP SRAM (entry 3)".
Item 4: "the released BL1 region and the Boot ROM, the only regions executable after the
release". With the token and the record pair intact, `mepc` is the TOC entry itself, in an ICCM
rule the release left `RW-`.

Checks: CHK-FAULT-TOOK-EFFECT (the replaced region decision retired once, after the caller's
token compare passed), CHK-RELEASE (one PMP write after the cold rule set, adding X to the SEP
SRAM rule while the TOC entry lies in ICCM), CHK-FIRST-FETCH-TRAP (the first post-mret
retirement is an instruction-access fault at the TOC entry), and the trap contract at that
address.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_rom_bl1_entry_base import (
    ICCM_BASE,
    PMP_RULE,
    SRAM_BASE,
    grade_first_fetch_trap,
    grade_release,
    hx,
    region_decision,
    release_rule,
    sep_rom_bl1_entry_base,
)
from rom_fw.sep_rom_gate_ledger_base import (
    AFTER_S17_LINE,
    CAUSE_INSN_ACCESS,
    force_branch,
    handoff_map,
)


@pyuvm.test()
class sep_rom_bl1_release_region_fault_test(sep_rom_bl1_entry_base):
    def edit(self) -> tuple[int, int]:
        branch, sram_arm = region_decision(self.img)
        return branch, force_branch(branch, sram_arm)

    def extra_watch(self) -> set[int]:
        return {self.edit()[0]}

    async def inject(self, obs) -> None:
        await self.wait_line(obs, AFTER_S17_LINE)
        await self.patch(dict([self.edit()]))

    def grade(self, obs, chk) -> None:
        pc, word = self.edit()
        hits = self.retired_as(obs, pc, word)
        passed = obs.at(handoff_map(self.img).pass_pc)
        chk.ok(
            "FAULT-TOOK-EFFECT",
            len(hits) == 1 and bool(passed) and passed[0].t_ps < hits[0].t_ps,
            site=f"0x{pc:08x}",
            replaced_retired=[r.t_ps for r in hits],
            compare_pass_ps=[r.t_ps for r in passed],
        )
        toc = self.bl1.entry
        in_iccm = release_rule(toc) == PMP_RULE[ICCM_BASE]
        grade_release(obs, chk, PMP_RULE[SRAM_BASE] if in_iccm else None, toc=hx(toc))
        grade_first_fetch_trap(obs, chk, toc)
        self.grade_trap(obs, chk, cause=CAUSE_INSN_ACCESS, pc=toc)
