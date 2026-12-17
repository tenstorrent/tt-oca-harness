# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The entry record changes after the self-check; the jump's record-pair term traps the first fetch.

The contract is in sep_rom_bl1_entry_base. Once the self-check's last read of a record word
(in the last entry check) has retired, the TCM bit-flip hook flips the delta bit of the entry
record. The jump's single record load then reads the TOC entry XOR the delta, which still lies
in BL1's region, while the complement word still holds the complement of the TOC entry.

rom.adoc, Pre-Hand-off Self-Check (Gate Ledger): "A record word changed between the self-check
and the jump's load disagrees, and item 4 of <<sec:handoff_jump>> moves `mepc` 2 GiB from the
loaded value." Item 4: "A record pair that disagrees places `mepc` 2 GiB away from `v` in the
same way".

On a ROM without the record, the only pre-fold entry value the jump uses is the add of
`load_addr` and `entry_point` after the token compare; once DMA_INIT_OK is on the console that
add becomes an addi of `load_addr` and `entry_point` plus the delta. The record then ends at the
first post-mret retirement when that is not a trap, and INFO-BOOT-OUTCOME shows where BL1
started.

Checks: CHK-FAULT-TOOK-EFFECT (the flip was issued after the last self-check record read
retired, the jump's record load wrote the TOC entry XOR the delta, and the complement word is
unchanged; without the record, the replaced add retired once after the token compare passed),
CHK-RELEASE (one PMP write after the cold rule set, adding X to the rule of the region that holds
the TOC entry), CHK-FIRST-FETCH-TRAP (the first post-mret retirement is an instruction-access
fault at the TOC entry XOR the delta XOR 0x8000_0000), and the trap contract at that address.
"""

from __future__ import annotations

import pyuvm
from cocotb.utils import get_sim_time
from env import sep_rv32_asm as asm
from env.sep_rv32_trace_decode import rd_of
from rom_fw.sep_rom_bl1_entry_base import (
    ENTRY_CHECKS,
    RECORD,
    SKEW,
    entry_add_after,
    grade_first_fetch_trap,
    grade_release,
    hx,
    info_outcome,
    jump_record_load,
    located_entry,
    record_loads,
    release_rule,
    sep_rom_bl1_entry_base,
)
from rom_fw.sep_rom_gate_ledger_base import AFTER_S17_LINE, CAUSE_INSN_ACCESS, handoff_map

_WORD = 0xFFFF_FFFF


@pyuvm.test()
class sep_rom_bl1_entry_jump_fault_test(sep_rom_bl1_entry_base):
    stop_at_bl1 = True

    def last_record_read(self) -> int:
        last = [n for n in self.checks if n in ENTRY_CHECKS][-1]
        return record_loads(self.img, last)[-1].pc

    def add_site(self) -> tuple[int, int]:
        """The entry add after the token compare, and its replacement, on a ROM without the record."""
        loc = located_entry(self.img)
        add = entry_add_after(self.img, loc, handoff_map(self.img).pass_pc)
        assert add is not None, (
            "rom_handoff_bl1 has no load_addr + entry_point add after the compare"
        )
        value = self.bl1.entry_point + self.delta
        return add.pc, asm.addi(rd_of(add.word), loc.load_reg, value)

    def sample_regs(self) -> dict[int, tuple[int, ...]]:
        regs = super().sample_regs()
        if self.has_record():
            load = jump_record_load(self.img)
            regs[load.pc] = (rd_of(load.word),)
        return regs

    def extra_watch(self) -> set[int]:
        if self.has_record():
            return {self.last_record_read(), jump_record_load(self.img).pc}
        return {self.add_site()[0]}

    async def inject(self, obs) -> None:
        delta = self.delta
        if not self.has_record():
            await self.wait_line(obs, AFTER_S17_LINE)
            await self.patch(dict([self.add_site()]))
            return
        await self.wait_hit(obs, self.last_record_read())
        self.flip_t = int(get_sim_time("ps"))
        await self.dccm_flip(self.img.syms[RECORD], delta)
        self.pair_after = self.record_pair()

    def grade(self, obs, chk) -> None:
        toc = self.bl1.entry
        faulted = toc ^ self.delta
        h = handoff_map(self.img)
        if self.has_record():
            load = jump_record_load(self.img)
            loaded = [regs.get(rd_of(load.word)) for regs in obs.sampled(load.pc)]
            reads = obs.at(self.last_record_read())
            flip_t = getattr(self, "flip_t", None)
            pair = getattr(self, "pair_after", None)
            chk.ok(
                "FAULT-TOOK-EFFECT",
                flip_t is not None
                and bool(reads)
                and flip_t > reads[-1].t_ps
                and loaded == [faulted]
                and pair is not None
                and pair[1] == ~toc & _WORD,
                last_record_read_ps=reads[-1].t_ps if reads else -1,
                flip_ps=flip_t if flip_t is not None else -1,
                jump_record_load=[hx(v) for v in loaded],
                want_load=hx(faulted),
                complement=hx(pair[1] if pair else None),
                want_complement=hx(~toc & _WORD),
            )
        else:
            pc, word = self.add_site()
            hits = self.retired_as(obs, pc, word)
            passed = obs.at(h.pass_pc)
            chk.ok(
                "FAULT-TOOK-EFFECT",
                len(hits) == 1 and bool(passed) and passed[0].t_ps < hits[0].t_ps,
                site=f"0x{pc:08x}",
                replaced_retired=[r.t_ps for r in hits],
                compare_pass_ps=[r.t_ps for r in passed],
            )
        grade_release(obs, chk, release_rule(toc), toc=hx(toc))
        want = faulted ^ SKEW
        grade_first_fetch_trap(obs, chk, want)
        self.grade_trap(obs, chk, cause=CAUSE_INSN_ACCESS, pc=want)
        info_outcome(obs, chk, faulted, "CHK-FIRST-FETCH-TRAP,CHK-TRAP")
