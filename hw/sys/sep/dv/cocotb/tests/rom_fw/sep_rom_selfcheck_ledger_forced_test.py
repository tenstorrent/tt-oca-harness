# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The first ledger evaluation is forced with a gate withheld; the second halts with 0xF004.

The contract and the stimulus are in sep_rom_selfcheck_fault_base. The first ledger
evaluation returns its own pass constant from the check table at once (lui, addi, ret at its
entry), so only the second ledger evaluation sees the withheld gate.

Checks: CHK-FIRST-LEDGER-FORCED (the forced code wrote the pass constant to a0 and the checks
ran up to the second ledger evaluation) and the halt contract with the halt at the per-check
compare of the second ledger evaluation.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_gate_ledger_base import selfcheck_table
from rom_fw.sep_rom_selfcheck_fault_base import sep_rom_selfcheck_fault_base
from rom_fw.sep_rom_selfcheck_reverify_base import force_true


@pyuvm.test()
class sep_rom_selfcheck_ledger_forced_test(sep_rom_selfcheck_fault_base):
    def fault_edits(self) -> dict[int, int]:
        return force_true(self.img, self.first_ledger)

    def grade_fault(self, obs, chk) -> None:
        value = dict(selfcheck_table(self.img))[self.first_ledger]
        # The forced code ends in ret; the a0 write before it carries the returned value.
        sites = sorted(self.fault_edits())[:-1]
        t_last = [r.t_ps for r in self.retired_as(obs, sites[-1], self.fault_edits()[sites[-1]])]
        a0 = [v for t, reg, v in obs.reg_writes if reg == asm.A0 and t in t_last]
        ledger = [n for n in self.checks if n.startswith("check_ledger")]
        second = ledger[1] if len(ledger) > 1 else ""
        want = list(self.checks[: self.checks.index(second) + 1]) if second else []
        chk.ok(
            "FIRST-LEDGER-FORCED",
            value is not None and a0 == [value] and self.check_hits(obs) == want,
            forced=self.first_ledger,
            want_a0=f"0x{value:08x}" if value is not None else "none",
            a0=[f"0x{v:08x}" for v in a0],
            checks_run=self.check_hits(obs),
        )
        self.grade_halt(obs, chk, kind="eval", check=second)
