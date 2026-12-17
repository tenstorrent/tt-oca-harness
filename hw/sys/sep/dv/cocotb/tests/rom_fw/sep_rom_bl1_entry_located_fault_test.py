# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The located BL1 entry_point is faulted before the copy; the first entry check halts with 0xF004.

The contract is in sep_rom_bl1_entry_base. Once DMA_INIT_OK ([S20], after the [S17] self-hash)
is on the console, the load of the located entry's entry_point in rom_handoff_bl1, after its
bl1_locate call and before the copy, becomes an addi of entry_point plus the delta. The second
derivation parses the TOC again, so the entry record holds the TOC entry plus the delta while
the complement word holds the complement of the TOC entry.

rom.adoc, Pre-Hand-off Self-Check (Gate Ledger): "A fault on either derivation that its parse
still accepts, or on a record word before the self-check, leaves a pair that disagrees and halts
with `0xF004` at the first entry check"

The record pair is read from DCCM when the self-check starts. On a ROM without the record both
readback checks fail with "no entry record in the image" and the leaf goes on to its outcome
checks; the record then ends at the first post-mret retirement when that is not a trap, and
INFO-BOOT-OUTCOME shows where BL1 started.

Checks: CHK-FAULT-TOOK-EFFECT (the replaced instruction retired once, after the bl1_locate
return and before the copy call), CHK-RECORD-READBACK (the entry record is the TOC entry plus
the delta), CHK-COMPLEMENT-READBACK (the complement word is the complement of the TOC entry),
and the halt contract with the halt at the per-check compare in the iteration of
check_entry_first.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_bl1_entry_base import (
    NO_RECORD,
    hx,
    info_outcome,
    located_entry,
    sep_rom_bl1_entry_base,
)
from rom_fw.sep_rom_gate_ledger_base import AFTER_S17_LINE

_WORD = 0xFFFF_FFFF


@pyuvm.test()
class sep_rom_bl1_entry_located_fault_test(sep_rom_bl1_entry_base):
    stop_at_bl1 = True

    def site(self) -> tuple[int, int]:
        loc = located_entry(self.img)
        value = self.bl1.entry_point + self.delta
        return loc.entry_point_load.pc, asm.addi(loc.entry_reg, asm.ZERO, value)

    def extra_watch(self) -> set[int]:
        loc = located_entry(self.img)
        return {self.site()[0], loc.locate_call + 4, loc.copy_call}

    async def inject(self, obs) -> None:
        pc, word = self.site()
        await self.wait_line(obs, AFTER_S17_LINE)
        await self.patch({pc: word})
        await self.wait_hit(obs, self.img.syms["rom_handoff_selfcheck"])
        self.pair_at_check = self.record_pair()

    def grade(self, obs, chk) -> None:
        loc = located_entry(self.img)
        pc, word = self.site()
        hits = self.retired_as(obs, pc, word)
        ret = obs.at(loc.locate_call + 4)
        copy = obs.at(loc.copy_call)
        chk.ok(
            "FAULT-TOOK-EFFECT",
            len(hits) == 1
            and len(ret) == 1
            and len(copy) == 1
            and ret[0].t_ps < hits[0].t_ps < copy[0].t_ps,
            site=f"0x{pc:08x}",
            replaced_retired=[r.t_ps for r in hits],
            locate_return_ps=[r.t_ps for r in ret],
            copy_call_ps=[r.t_ps for r in copy],
        )
        toc = self.bl1.entry
        pair = getattr(self, "pair_at_check", None)
        why = {} if self.has_record() else {"reason": NO_RECORD}
        chk.ok(
            "RECORD-READBACK",
            pair is not None and pair[0] == (toc + self.delta) & _WORD,
            record=hx(pair[0] if pair else None),
            want=hx((toc + self.delta) & _WORD),
            **why,
        )
        chk.ok(
            "COMPLEMENT-READBACK",
            pair is not None and pair[1] == ~toc & _WORD,
            complement=hx(pair[1] if pair else None),
            want=hx(~toc & _WORD),
            **why,
        )
        self.grade_halt(obs, chk, kind="eval", check="check_entry_first")
        info_outcome(
            obs, chk, toc ^ self.delta, "CHK-HALT-F004,CHK-NO-STARTING-BL1,CHK-NO-BL1-FETCH"
        )
