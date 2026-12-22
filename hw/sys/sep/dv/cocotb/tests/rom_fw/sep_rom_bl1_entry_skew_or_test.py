# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A wrong token and a disagreeing record pair together still trap the first fetch.

The stimulus of sep_rom_selfcheck_token_jump_test (contract in sep_rom_selfcheck_fault_base):
with the MANIFEST gate withheld, the call of rom_handoff_selfcheck becomes a nop and the
caller's token compare is sent to its pass path, so the jump folds in whatever a0 held instead
of a token. Once both record stores and the hand-off's copy call have retired, the TCM bit-flip
hook also flips the delta bit of the complement word, before the jump's record load.

rom.adoc, Release and Jump ([S29]), item 4: "`s` is `0x8000_0000` when the token differs from
its expected value or `v` differs from the complement of the complement word, and 0
otherwise. The two conditions are combined with OR, not XOR, so two wrong terms cannot
cancel."

Both terms are wrong, so `s` is `0x8000_0000` and the first fetch is at the TOC entry XOR
`0x8000_0000`; XOR of the two terms would leave `mepc` at the TOC entry.

Checks: CHK-STAMP-WITHHELD and CHK-OTHER-STAMPS (sep_rom_gate_withheld_base),
CHK-FAULT-TOOK-EFFECT (the nop at the self-check call and the forced compare retired),
CHK-FLIP-READBACK (the pair reads the TOC entry and the complement word with exactly the
flipped bit, before the jump's record load), CHK-FIRST-FETCH-TRAP (the first post-mret
retirement is an instruction-access fault at the TOC entry XOR 0x8000_0000), and the trap
contract at that address.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_rom_bl1_entry_base import (
    SKEW,
    grade_first_fetch_trap,
    jump_record_load,
    sep_rom_bl1_entry_base,
)
from rom_fw.sep_rom_gate_ledger_base import (
    CAUSE_INSN_ACCESS,
    INSN_NOP,
    force_branch,
    handoff_map,
)
from rom_fw.sep_rom_selfcheck_fault_base import sep_rom_selfcheck_fault_base


@pyuvm.test()
class sep_rom_bl1_entry_skew_or_test(sep_rom_bl1_entry_base, sep_rom_selfcheck_fault_base):
    def fault_edits(self) -> dict[int, int]:
        h = handoff_map(self.img)
        return {h.call: INSN_NOP, h.compare: force_branch(h.compare, h.pass_pc)}

    def extra_watch(self) -> set[int]:
        return super().extra_watch() | self.flip_watch() | {jump_record_load(self.img).pc}

    async def inject(self, obs) -> None:
        await super().inject(obs)
        await self.flip_complement(obs)

    def grade_fault(self, obs, chk) -> None:
        self.grade_flip_readback(obs, chk, jump_record_load(self.img).pc)
        want = self.bl1.entry ^ SKEW
        grade_first_fetch_trap(obs, chk, want)
        self.grade_trap(obs, chk, cause=CAUSE_INSN_ACCESS, pc=want)
