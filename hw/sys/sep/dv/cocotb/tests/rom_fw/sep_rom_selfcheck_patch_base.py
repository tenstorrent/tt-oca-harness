# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The self-check's iteration counter, final tally and second evaluation each halt their fault.

rom.adoc, Pre-Hand-off Self-Check (Gate Ledger), SEP-ROM-HOFF-050:

* "every second evaluation runs over independently evaluated (optimizer-opaque) operands"
* "The checks are evaluated fail-fast: each return is compared with that check's pass constant
  as soon as it returns, the first mismatch halts, and each return is added to an accumulator.
  An iteration counter is confirmed to equal `i+1` on every iteration; it counts loop
  iterations and does not witness which check ran. A final tally re-confirms that the loop
  index and the counter both equal the number of checks and that the accumulator equals the
  sum, modulo 2^32^, of the eight pass constants. Any shortfall or disagreement is fatal
  (`ROM_ERR_HANDOFF_SELFCHECK_FAILED`, `0xF004`)."

Each leaf replaces self-check instructions once DMA_INIT_OK ([S20], after the [S17]
self-hash) is on the console. The branches come from the structure of
rom_handoff_selfcheck: the indirect call through the check table and the per-check compare on
its result, the store of the iteration counter, the branch on the counter compare, the loop
back-edge and the loop-index and counter arms of the tally after it.

* Iteration skip: the first instruction of the loop body jumps to the counter compare, so
  one iteration's evaluation and its counter increment are skipped while its compare runs.
* Early exit: the back-edge becomes a nop, so the loop ends after its first iteration.
* First evaluation: the [S25] lock write and the [S26] branch are replaced as in
  sep_rom_selfcheck_locks_unset_test, and check_locks_first returns its own pass constant at
  once.

Checks: CHK-FAULT-TOOK-EFFECT, a leaf-specific trace check (CHK-SKIPPED-EVAL,
CHK-COMPLETED-ITERATIONS-PASSED or CHK-FIRST-EVAL-FORCED), and the halt contract with the halt
at the counter compare, at a loop-index or counter arm of the tally, or at the per-check compare
of the second lock evaluation.
"""

from __future__ import annotations

from rom_fw.sep_rom_gate_ledger_base import AFTER_S17_LINE, sep_rom_gate_ledger_base


class sep_rom_selfcheck_patch_base(sep_rom_gate_ledger_base):
    def edits(self) -> dict[int, int]:
        raise NotImplementedError

    def extra_watch(self) -> set[int]:
        return set(self.edits())

    async def inject(self, obs) -> None:
        await self.wait_line(obs, AFTER_S17_LINE)
        await self.patch(self.edits())

    def grade_patched(self, obs, chk) -> None:
        took = {f"0x{pc:08x}": len(self.retired_as(obs, pc, w)) for pc, w in self.edits().items()}
        chk.ok("FAULT-TOOK-EFFECT", all(took.values()), replaced_retired=took)
