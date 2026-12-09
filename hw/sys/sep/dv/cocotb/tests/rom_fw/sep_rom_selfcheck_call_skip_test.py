# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The self-check call is skipped with a gate withheld; the caller's token compare halts.

The contract and the stimulus are in sep_rom_selfcheck_fault_base. The call of
rom_handoff_selfcheck in the hand-off becomes a nop, so no check runs and no token returns.

Checks: CHK-SELFCHECK-SKIPPED (no instruction of rom_handoff_selfcheck and no check retired)
and the halt contract with the halt at the caller's token compare.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_rom_gate_ledger_base import INSN_NOP, handoff_map
from rom_fw.sep_rom_selfcheck_fault_base import sep_rom_selfcheck_fault_base


@pyuvm.test()
class sep_rom_selfcheck_call_skip_test(sep_rom_selfcheck_fault_base):
    def fault_edits(self) -> dict[int, int]:
        return {handoff_map(self.img).call: INSN_NOP}

    def grade_fault(self, obs, chk) -> None:
        body = self.img.func_pcs("rom_handoff_selfcheck")
        ran = [r for r in obs.hits if r.pc in body]
        chk.ok(
            "SELFCHECK-SKIPPED",
            not ran and not self.check_hits(obs),
            selfcheck_retired=len(ran),
            checks_run=self.check_hits(obs),
        )
        self.grade_halt(obs, chk, kind="caller")
