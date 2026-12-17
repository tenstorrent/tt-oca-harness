# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The complement word is flipped before the self-check; the first entry check halts with 0xF004.

The contract is in sep_rom_bl1_entry_base. Once both record stores of
gate_ledger_record_bl1_entry and the hand-off's copy call have retired, the TCM bit-flip hook
flips the delta bit of the complement word, before the self-check starts.

rom.adoc, Pre-Hand-off Self-Check (Gate Ledger): "The entry record holds when it equals the bitwise
complement of its complement word." "A fault on either derivation that its parse still accepts, or
on a record word before the self-check, leaves a pair that disagrees and halts with `0xF004` at the
first entry check"

Checks: CHK-RECORD-PREMISE (before the flip the pair reads the TOC entry and its complement),
CHK-FLIP-READBACK (the pair reads the TOC entry and the complement word with exactly the
flipped bit, before the self-check starts), and the halt contract with the halt at the
per-check compare in the iteration of check_entry_first.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_rom_bl1_entry_base import hx, sep_rom_bl1_entry_base

_WORD = 0xFFFF_FFFF


@pyuvm.test()
class sep_rom_bl1_entry_record_flip_test(sep_rom_bl1_entry_base):
    def extra_watch(self) -> set[int]:
        return self.flip_watch()

    async def inject(self, obs) -> None:
        await self.flip_complement(obs)

    def grade(self, obs, chk) -> None:
        toc = self.bl1.entry
        premise = getattr(self, "premise", None)
        chk.ok(
            "RECORD-PREMISE",
            premise == (toc, ~toc & _WORD),
            record=hx(premise[0] if premise else None),
            complement=hx(premise[1] if premise else None),
            toc=hx(toc),
        )
        self.grade_flip_readback(obs, chk, self.img.syms["rom_handoff_selfcheck"])
        self.grade_halt(obs, chk, kind="eval", check="check_entry_first")
