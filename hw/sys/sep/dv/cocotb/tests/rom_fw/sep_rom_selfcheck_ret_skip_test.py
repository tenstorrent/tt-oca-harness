# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The first ledger evaluation's return is skipped; the check it runs into returns its own value.

The contract and the stimulus are in sep_rom_selfcheck_fault_base. With a gate withheld, the
one ret of the first ledger evaluation becomes a nop, so execution runs into the function the
symbol list places after it. That function must be a check whose invariant holds with only
the MANIFEST gate withheld (a locus or lock check), so it returns its own pass constant to the
loop, and the per-check compare of the first ledger evaluation's iteration must halt.

Checks: CHK-FALLS-INTO-CHECK (the ret is the last instruction of the first ledger evaluation and
the next symbol is such a check), CHK-FELL-THROUGH-RETURNED (the next check retired from its
entry to its one ret before the first per-check compare, and a0 read from the register file at
that compare holds that check's pass constant), and the halt contract with the halt at the
per-check compare of the first ledger evaluation's iteration, the fall-through check last.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_gate_ledger_base import (
    INSN_NOP,
    INSN_RET,
    selfcheck_map,
    selfcheck_table,
)
from rom_fw.sep_rom_selfcheck_fault_base import sep_rom_selfcheck_fault_base


@pyuvm.test()
class sep_rom_selfcheck_ret_skip_test(sep_rom_selfcheck_fault_base):
    def ret_site(self) -> int:
        rets = [i.pc for i in self.img.scan(self.first_ledger) if i.word == INSN_RET]
        assert len(rets) == 1, f"{self.first_ledger} returns at {[hex(p) for p in rets]}"
        return rets[0]

    def fault_edits(self) -> dict[int, int]:
        return {self.ret_site(): INSN_NOP}

    def grade_fault(self, obs, chk) -> None:
        first = self.first_ledger
        nxt = self.img.next_func(first)
        _, end = self.img.func(first)
        holds = nxt in self.checks and not nxt.startswith("check_ledger")
        chk.ok(
            "FALLS-INTO-CHECK",
            self.ret_site() + 4 == end and holds,
            ret=f"0x{self.ret_site():08x}",
            end=f"0x{end:08x}",
            next_function=nxt,
        )
        m = selfcheck_map(self.img)
        compares = obs.at(m.eval_branch)
        compare_t = compares[0].t_ps if compares else -1
        lo, hi = self.img.func(nxt) if holds else (0, 0)
        ran = [r for r in obs.hits if lo <= r.pc < hi and r.t_ps < compare_t]
        rets = [r for r in ran if r.insn == INSN_RET]
        want = dict(selfcheck_table(self.img)).get(nxt)
        sampled = obs.sampled(m.eval_branch)
        a0 = sampled[0].get(asm.A0) if sampled else None
        chk.ok(
            "FELL-THROUGH-RETURNED",
            bool(ran)
            and ran[0].pc == lo
            and len(rets) == 1
            and rets[0] is ran[-1]
            and want is not None
            and a0 == want,
            next_check=nxt,
            first_pc=f"0x{ran[0].pc:08x}" if ran else "none",
            rets=len(rets),
            want_a0=f"0x{want:08x}" if want is not None else "none",
            a0=f"0x{a0:08x}" if a0 is not None else "unread",
        )
        self.grade_halt(obs, chk, kind="eval", check=first, last=nxt)
