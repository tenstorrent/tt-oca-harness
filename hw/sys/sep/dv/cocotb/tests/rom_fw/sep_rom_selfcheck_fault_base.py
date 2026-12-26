# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A gate is withheld and one instruction on the self-check's own path is skipped or forced.

rom.adoc, Pre-Hand-off Self-Check (Gate Ledger):

* SEP-ROM-HOFF-050: "Each evaluation returns its own build-time pass constant when its
  invariant holds, never a boolean, and the eight constants are distinct. The checks are
  evaluated fail-fast: each return is compared with that check's pass constant as soon as it
  returns, the first mismatch halts, and each return is added to an accumulator." "A final
  tally re-confirms ... that the accumulator equals the sum, modulo 2^32^, of the eight pass
  constants. Any shortfall or disagreement is fatal (`ROM_ERR_HANDOFF_SELFCHECK_FAILED`,
  `0xF004`)."
* "The self-check returns the accumulator as a token, and only from its completed pass exit
  after the tally. ... The caller compares the token with that value; any other value halts
  with `0xF004` before the `EXEC_IMAGE` and `STARTING_BL1` reports, the PMP release and any
  BL1 fetch."
* "Two backstops cover a fault on the self-check's own path. Every call of the self-check
  failure routine, and the halt call of the caller's token compare, is directly followed by
  an illegal instruction, so a skipped failure call ends in an illegal-instruction trap. The
  token also enters the BL1 jump address ..., so a skipped self-check call together with a
  forced caller compare ends in an instruction-access fault at the first fetch. Both backstops
  halt through the trap handler under SEP-ROM-CPU-070, not with `0xF004`."
* "The ledger adds no accept path of its own: a fault in the ledger or the self-check alone
  can only cause a false halt. It detects a single fault that skips or bypasses a gate."

Each leaf withholds the MANIFEST gate as sep_rom_gate_skip_manifest_test does (the call of
gate_stamp_manifest becomes a nop) and, in the same patch once DMA_INIT_OK is on the console,
skips or forces instructions of the self-check path, found from the loaded image: the
self-check call, the failure call of the loop, the first ledger evaluation, the caller's token
compare, the return of the first ledger evaluation, or the per-check compare.

On a ROM whose checks return a boolean and whose hand-off neither compares nor uses a token,
a leaf applies only the fault sites that image has, and INFO-BOOT-OUTCOME records whether the
boot reached BL1.

Checks: CHK-STAMP-WITHHELD and CHK-OTHER-STAMPS (as sep_rom_gate_withheld_base),
CHK-FAULT-TOOK-EFFECT (each replaced instruction retired as its replacement), the leaf's own
trace checks, and the 0xF004 halt contract of sep_rom_gate_ledger_base.grade_halt or the trap
contract of sep_rom_gate_ledger_base.grade_trap.

A trap leaf grades the trap, the handler's report, the SEP-ROM-CPU-070 `ERROR` status
SEP_MSG_GENERAL_EXCEPTION as the last cold_scratch[1] word before the FAIL verdict, and that
verdict; the run stops at the verdict, before the handler's ring offer and second status write.
"""

from __future__ import annotations

from rom_fw.sep_rom_gate_ledger_base import (
    AFTER_S17_LINE,
    INSN_NOP,
    STATUS_STARTING_BL1,
    token_expect,
)
from rom_fw.sep_rom_gate_withheld_base import sep_rom_gate_withheld_base
from sep_reg_meta import sym

# The two BL1 destinations of tbl:pmp_regions; the release makes the one holding BL1 executable.
BL1_DESTINATIONS = (
    (sym("SEP_SRAM_MEM_BASE_ADDR"), sym("SEP_SRAM_MEM_SIZE")),
    (sym("SEP_ICCM_MEM_BASE_ADDR"), sym("SEP_ICCM_MEM_SIZE")),
)
_TYPE_INFO_EXT = 0x81


def bl1_region(addr: int | None) -> tuple[int, int] | None:
    """(base, end) of the BL1 destination that holds addr."""
    if addr is None:
        return None
    return next(((b, b + n) for b, n in BL1_DESTINATIONS if b <= addr < b + n), None)


def status_entry(words: list[int]) -> int | None:
    """Entry address from the two INFO_EXT words after STARTING_BL1, high half first."""
    if STATUS_STARTING_BL1 not in words:
        return None
    tail = words[words.index(STATUS_STARTING_BL1) + 1 :]
    ext = [w & 0xFFFF for w in tail if w >> 24 == _TYPE_INFO_EXT]
    return (ext[0] << 16) | ext[1] if len(ext) >= 2 else None


class sep_rom_selfcheck_fault_base(sep_rom_gate_withheld_base):
    gate = "manifest"
    part = "call"
    max_run_cycles = 2_400_000

    def fault_edits(self) -> dict[int, int]:
        raise NotImplementedError

    def grade_fault(self, obs, chk) -> None:
        raise NotImplementedError

    def extra_watch(self) -> set[int]:
        return {self.site(), *self.fault_edits()}

    async def inject(self, obs) -> None:
        await self.wait_line(obs, AFTER_S17_LINE)
        await self.patch({self.site(): INSN_NOP} | self.fault_edits())

    def grade(self, obs, chk) -> None:
        self.grade_withheld(obs, chk)
        took = {
            f"0x{pc:08x}": len(self.retired_as(obs, pc, w)) for pc, w in self.fault_edits().items()
        }
        chk.ok("FAULT-TOOK-EFFECT", all(took.values()), replaced_retired=took)
        post = obs.post_mret
        expect = token_expect(self.img)
        chk.info(
            "BOOT-OUTCOME",
            verdict_pass=obs.verdict_pass(),
            post_mret_pc=f"0x{post.pc:08x}" if post else "none",
            post_mret_trapped=bool(post and (post.exc or post.interrupt)),
            post_mret_in_bl1_destination=bool(post and bl1_region(post.pc)),
            starting_bl1=STATUS_STARTING_BL1 in obs.statuses(),
            token_expect=f"0x{expect:08x}" if expect is not None else "none",
        )
        self.grade_fault(obs, chk)
