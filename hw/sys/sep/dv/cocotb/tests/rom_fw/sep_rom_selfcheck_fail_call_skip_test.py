# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The self-check's failure call is skipped with a gate withheld; the trap after it halts.

The contract and the stimulus are in sep_rom_selfcheck_fault_base. The call of the failure
routine in rom_handoff_selfcheck becomes a nop, so the first ledger evaluation fails its
per-check compare and runs into the instruction after the call.

Checks: CHK-COMPARE-FAILED (the first per-check compare retired after only the first ledger
evaluation and fell through to the failure call), CHK-NO-PASS-PATH (no loop instruction other
than the failure call retired after it: no counter update, accumulator update or next check
call), the trap contract with an illegal-instruction trap (cause 2) at the instruction after
the call (CHK-TRAP, CHK-TRAP-HANDLER-REPORT, CHK-TRAP-ERROR-STATUS, CHK-TRAP-FAIL-VERDICT),
CHK-NO-STARTING-BL1, CHK-NO-BL1-PMP-WRITE and CHK-NO-BL1-FETCH.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_rom_gate_ledger_base import (
    CAUSE_ILLEGAL,
    INSN_NOP,
    STATUS_EXEC_IMAGE,
    STATUS_STARTING_BL1,
    selfcheck_map,
)
from rom_fw.sep_rom_selfcheck_fault_base import sep_rom_selfcheck_fault_base


@pyuvm.test()
class sep_rom_selfcheck_fail_call_skip_test(sep_rom_selfcheck_fault_base):
    def fault_edits(self) -> dict[int, int]:
        return {selfcheck_map(self.img).fail_block + 4: INSN_NOP}

    def grade_fault(self, obs, chk) -> None:
        m = selfcheck_map(self.img)
        compares = obs.at(m.eval_branch)
        failed = compares[0] if compares else None
        after = [r for r in obs.hits if failed is not None and r.t_ps > failed.t_ps]
        chk.ok(
            "COMPARE-FAILED",
            len(compares) == 1
            and self.check_hits(obs) == [self.first_ledger]
            and [r.pc for r in after[:1]] == [m.fail_block],
            compare=f"0x{m.eval_branch:08x}",
            compares_retired=len(compares),
            checks_run=self.check_hits(obs),
            next_watched=[f"0x{r.pc:08x}" for r in after[:2]],
        )
        halt = {m.fail_block, m.fail_block + 4, m.fail_trap}
        loop = set(range(m.loop_top, m.back_edge + 4, 4)) - halt
        late = [r for r in after if r.pc in loop]
        chk.ok(
            "NO-PASS-PATH",
            failed is not None and not late,
            loop_retired_after_compare=[f"0x{r.pc:08x}" for r in late[:4]],
        )
        self.grade_trap(obs, chk, cause=CAUSE_ILLEGAL, pc=m.fail_trap)
        words = obs.statuses()
        chk.ok(
            "NO-STARTING-BL1",
            STATUS_STARTING_BL1 not in words and STATUS_EXEC_IMAGE not in words,
            status_records=len(words),
        )
        self.grade_no_release(obs, chk)
        chk.ok(
            "NO-BL1-FETCH",
            not obs.outside_window and obs.post_mret is None and not obs.pre_mret,
            outside_rom=[f"0x{r.pc:08x}" for r in obs.outside_window[:4]],
            mret_retired=bool(obs.pre_mret),
        )
