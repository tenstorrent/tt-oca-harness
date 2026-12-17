# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The first entry evaluation is forced to its pass constant; the second halts with 0xF004.

The contract is in sep_rom_bl1_entry_base. Once DMA_INIT_OK ([S20], after the [S17] self-hash)
is on the console, check_entry_first returns its own pass constant at once (force_true of
sep_rom_selfcheck_reverify_base). Once both record stores and the hand-off's copy call have
retired, the TCM bit-flip hook flips the delta bit of the complement word, before the
self-check starts.

rom.adoc, SEP-ROM-HOFF-050: "It shall also check the BL1 entry record twice (item 1 of
<<sec:handoff_jump>>), the second evaluation again over independently evaluated operands."
"The checks are evaluated fail-fast: each return is compared with that check's pass constant
as soon as it returns, the first mismatch halts".

Checks: CHK-FORCE-TOOK-EFFECT (the replaced instructions of check_entry_first retired as
replaced, and a0 after its per-check compare is its pass constant), CHK-FLIP-READBACK (the pair
reads the TOC entry and the complement word with exactly the flipped bit, before the
self-check starts), and the halt contract with the halt at the per-check compare in the
iteration of check_entry_second.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_bl1_entry_base import hx, sep_rom_bl1_entry_base
from rom_fw.sep_rom_gate_ledger_base import AFTER_S17_LINE, selfcheck_map, selfcheck_table
from rom_fw.sep_rom_selfcheck_reverify_base import force_true

FORCED = "check_entry_first"


@pyuvm.test()
class sep_rom_bl1_entry_second_eval_test(sep_rom_bl1_entry_base):
    def edits(self) -> dict[int, int]:
        return force_true(self.img, FORCED)

    def extra_watch(self) -> set[int]:
        return set(self.edits()) | self.flip_watch()

    async def inject(self, obs) -> None:
        await self.wait_line(obs, AFTER_S17_LINE)
        await self.patch(self.edits())
        await self.flip_complement(obs)

    def grade(self, obs, chk) -> None:
        took = {f"0x{pc:08x}": len(self.retired_as(obs, pc, w)) for pc, w in self.edits().items()}
        returns = [regs.get(asm.A0) for regs in obs.sampled(selfcheck_map(self.img).eval_branch)]
        at = self.checks.index(FORCED)
        got = returns[at] if len(returns) > at else None
        want = dict(selfcheck_table(self.img))[FORCED]
        chk.ok(
            "FORCE-TOOK-EFFECT",
            all(took.values()) and got == want,
            replaced_retired=took,
            returned=hx(got),
            pass_constant=hx(want),
        )
        self.grade_flip_readback(obs, chk, self.img.syms["rom_handoff_selfcheck"])
        self.grade_halt(obs, chk, kind="eval", check="check_entry_second")
