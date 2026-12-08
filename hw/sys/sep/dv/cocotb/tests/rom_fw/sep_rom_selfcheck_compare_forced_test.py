# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every per-check compare is forced with a gate withheld; the accumulator arm of the tally halts.

The contract and the stimulus are in sep_rom_selfcheck_fault_base. With a gate withheld, the
per-check compare of the self-check loop is sent to its pass path for the whole run (a nop when
the pass path is its fall-through, else a jump to its target), so both ledger evaluations
continue past their mismatch and only the accumulator compare of the tally can halt.

a0 and the operands of the accumulator compare are read from the register file at the
retirement after each compare, when every older write has landed.

Checks: CHK-EVERY-COMPARE-FORCED (the forced compare retired once per check, in table order),
CHK-CHECK-RETURNS (each ledger evaluation returned a value other than its pass constant, each
locus and lock evaluation its own pass constant), CHK-COUNTER-ARMS-PASSED (every counter
compare and the loop-index and counter arms of the tally retired before the first failure
call), CHK-ACCUMULATOR-COMPARED (one operand of the accumulator compare is the sum of the
returns and the other the expected token, and they differ), and the halt contract with the halt
at the accumulator arm of the tally.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from env.sep_rv32_trace_decode import rs1_of
from rom_fw.sep_rom_gate_ledger_base import (
    force_branch,
    rs2_of,
    selfcheck_map,
    selfcheck_table,
    token_expect,
)
from rom_fw.sep_rom_selfcheck_fault_base import sep_rom_selfcheck_fault_base

_WORD = 0xFFFF_FFFF


def _hex(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


@pyuvm.test()
class sep_rom_selfcheck_compare_forced_test(sep_rom_selfcheck_fault_base):
    def fault_edits(self) -> dict[int, int]:
        m = selfcheck_map(self.img)
        return {m.eval_branch: force_branch(m.eval_branch, m.pass_start)}

    def sample_regs(self) -> dict[int, tuple[int, ...]]:
        m = selfcheck_map(self.img)
        regs = super().sample_regs()
        if m.token_branch is not None:
            w = self.img.insn(m.token_branch)
            regs[m.token_branch] = (rs1_of(w), rs2_of(w))
        return regs

    def grade_fault(self, obs, chk) -> None:
        m = selfcheck_map(self.img)
        table = selfcheck_table(self.img)
        forced = self.retired_as(obs, m.eval_branch, self.fault_edits()[m.eval_branch])
        chk.ok(
            "EVERY-COMPARE-FORCED",
            len(forced) == len(table) and self.check_hits(obs) == list(self.checks),
            forced_retired=len(forced),
            checks=len(table),
            checks_run=self.check_hits(obs),
        )
        returns = [s.get(asm.A0) for s in obs.sampled(m.eval_branch)]
        expect = [
            (name, p, got)
            for (name, p), got in zip(table, returns + [None] * (len(table) - len(returns)))
        ]
        sound = all(
            p is not None
            and got is not None
            and (got != p if name.startswith("check_ledger") else got == p)
            for name, p, got in expect
        )
        chk.ok(
            "CHECK-RETURNS",
            sound and len(returns) == len(table),
            returns={name: _hex(got) for name, _, got in expect},
            pass_constants={name: _hex(p) for name, p, _ in expect},
        )
        fails = [r.t_ps for r in obs.at(m.fail_block)]
        first_fail = min(fails) if fails else None
        arms = [m.counter_branch, *m.tally_branches]
        retired = {_hex(p): [r.t_ps for r in obs.at(p)] for p in arms if p is not None}
        counters = len(obs.at(m.counter_branch)) if m.counter_branch is not None else 0
        chk.ok(
            "COUNTER-ARMS-PASSED",
            None not in arms
            and counters == len(table)
            and all(len(v) >= 1 for v in retired.values())
            and first_fail is not None
            and all(t < first_fail for v in retired.values() for t in v),
            counter_compares=counters,
            arms_retired={k: len(v) for k, v in retired.items()},
            first_fail_ps=first_fail if first_fail is not None else -1,
        )
        want = token_expect(self.img)
        acc = sum(returns) & _WORD if returns and None not in returns else None
        ops = obs.sampled(m.token_branch) if m.token_branch is not None else []
        values = set(ops[0].values()) if ops else set()
        chk.ok(
            "ACCUMULATOR-COMPARED",
            acc is not None and want is not None and values == {acc, want} and acc != want,
            accumulator=_hex(acc),
            want_token=_hex(want),
            operands=sorted(_hex(v) for v in values),
        )
        self.grade_halt(obs, chk, kind="token")
