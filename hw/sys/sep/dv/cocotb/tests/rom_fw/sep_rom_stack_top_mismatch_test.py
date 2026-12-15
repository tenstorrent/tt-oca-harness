# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A frame deeper than rom_main jumps to the hand-off entry; the boot halts with 0xF00A before [S29].

The contract is in sep_rom_stack_top_base. The boot takes the SMC-SRAM manifest path. After the
[S17] self-hash, the ROM bit-flip hook replaces the `ret` of gate_stamp_fuselock, the fourth
gate-ledger stamp, with a jump to the hand-off entry. rom_main calls that stamp, so the jump
arrives with rom_main's frame still on the stack and sp below `__stack_top`. ra and sp are read
from the register file after the jump retires.

SEP-ROM-RETRY-050 names the effects of the halt: rom_err_fail records the code in
bl0_state.error_code, writes the encoded ERROR status to cold_scratch[1] and the FAIL verdict
0xDEADBEEF to cold_scratch[0].

Checks: CHK-FAULT-TOOK-EFFECT (the jump retired once in gate_stamp_fuselock, after the
gate_ok and gate_inv stores of all four stamps, with ra inside rom_main and sp below
`__stack_top`, and the hand-off entry retired after it), CHK-HALT-F00A (last status word ERROR
0xF00A, bl0_state.error_code 0x0000F00A, cold_scratch[0] 0xDEADBEEF), CHK-HALT-PATH (after the
jump the stack-top compare retires, then the one rom_err_fail_ext entry, then the 0xF00A
status), CHK-NO-S29-STATUS (none of the six [S29] status words), CHK-NO-BL1-COPY (no
rom_handoff_bl1 instruction, and no sep_dma_copy or sep_dma_zero entry after the jump),
CHK-NO-BL1-PMP-WRITE and CHK-NO-BL1-FETCH (no retirement outside the Boot ROM and no mret).
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_gate_ledger_base import AFTER_S17_LINE, GATES, INSN_RET, jump
from rom_fw.sep_rom_selfcheck_fault_base import bl1_region
from rom_fw.sep_rom_stack_top_base import (
    S29_STATUSES,
    STACK_TOP_MISMATCH,
    STATUS_HALT_F00A,
    bl0_error_code,
    sep_rom_stack_top_base,
)

FAULT_FN = "gate_stamp_fuselock"
DMA_FNS = ("sep_dma_copy", "sep_dma_zero")
VERDICT_FAIL = 0xDEAD_BEEF


def _hex(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


@pyuvm.test()
class sep_rom_stack_top_mismatch_test(sep_rom_stack_top_base):
    def fault(self) -> tuple[int, int]:
        """(pc, word): the first ret of the fourth stamp becomes a jump to the hand-off entry."""
        rets = [i.pc for i in self.img.scan(FAULT_FN) if i.word == INSN_RET]
        assert rets, f"{FAULT_FN} has no ret"
        return rets[0], jump(rets[0], self.stub.entry)

    def dma_entries(self) -> set[int]:
        return {self.img.syms[n] for n in DMA_FNS if self.img.has(n)}

    def extra_watch(self) -> set[int]:
        img = self.img
        return (
            self.stub_watch()
            | {self.fault()[0]}
            | img.func_pcs("rom_handoff_bl1")
            | self.dma_entries()
        )

    def sample_regs(self) -> dict[int, tuple[int, ...]]:
        return super().sample_regs() | {self.fault()[0]: (asm.RA, asm.SP)}

    async def inject(self, obs) -> None:
        await self.wait_line(obs, AFTER_S17_LINE)
        await self.patch(dict([self.fault()]))

    def stamped_before(self, obs, gate: str, t: int) -> bool:
        ok, inv = self.stamp_stores(gate)
        return any(r.t_ps < t for r in obs.at(ok)) and any(r.t_ps < t for r in obs.at(inv))

    def grade(self, obs, chk) -> None:
        img = self.img
        s = self.stub
        site, word = self.fault()
        jumps = self.retired_as(obs, site, word)
        fault_t = jumps[0].t_ps if jumps else None
        regs = obs.sampled(site)
        ra = regs[0].get(asm.RA) if regs else None
        sp = regs[0].get(asm.SP) if regs else None
        main_lo, main_hi = img.func("rom_main")
        top = img.syms["__stack_top"]
        stamped = {g: fault_t is not None and self.stamped_before(obs, g, fault_t) for g in GATES}
        entered = [r.t_ps for r in obs.at(s.entry) if fault_t is not None and r.t_ps > fault_t]
        chk.ok(
            "FAULT-TOOK-EFFECT",
            len(jumps) == 1
            and all(stamped.values())
            and ra is not None
            and main_lo <= ra < main_hi
            and sp is not None
            and sp < top
            and bool(entered),
            jump_pc=_hex(site),
            jump_retired=len(jumps),
            stamped_before_jump=stamped,
            ra=_hex(ra),
            rom_main=f"{_hex(main_lo)}-{_hex(main_hi)}",
            sp=_hex(sp),
            stack_top=_hex(top),
            entry=_hex(s.entry),
            entry_after_jump=len(entered),
        )

        words = obs.statuses()
        verdict = obs.verdict[-1][1] if obs.verdict else None
        code = bl0_error_code()
        post = obs.post_mret
        chk.info(
            "BOOT-OUTCOME",
            post_mret_pc=_hex(post.pc if post else None),
            post_mret_in_bl1_destination=bool(post and bl1_region(post.pc)),
        )
        chk.ok(
            "HALT-F00A",
            bool(words)
            and words[-1] == STATUS_HALT_F00A
            and code == STACK_TOP_MISMATCH
            and verdict == VERDICT_FAIL,
            last_status=_hex(words[-1] if words else None),
            bl0_error_code=_hex(code),
            verdict=_hex(verdict),
        )

        compares = [r.t_ps for r in obs.at(s.compare)] if s.compare is not None else []
        compare_t = next((t for t in compares if fault_t is not None and t > fault_t), None)
        fails = [r.t_ps for r in obs.at(img.syms["rom_err_fail_ext"])]
        halt_t = obs.status_t(STATUS_HALT_F00A)
        chk.ok(
            "HALT-PATH",
            compare_t is not None
            and len(fails) == 1
            and halt_t is not None
            and compare_t < fails[0] < halt_t,
            compare=_hex(s.compare),
            compare_after_jump_ps=compare_t,
            rom_err_fail_ext_ps=fails,
            status_f00a_ps=halt_t,
        )

        seen = [n for n, w in S29_STATUSES.items() if w in words]
        chk.ok("NO-S29-STATUS", fault_t is not None and not seen, s29_statuses=seen)

        handoff = img.func_pcs("rom_handoff_bl1")
        ran = [r for r in obs.hits if r.pc in handoff]
        dma = [
            r
            for r in obs.hits
            if r.pc in self.dma_entries() and fault_t is not None and r.t_ps > fault_t
        ]
        chk.ok(
            "NO-BL1-COPY",
            fault_t is not None and not ran and not dma,
            rom_handoff_bl1_retired=len(ran),
            dma_after_jump=[img.owner(r.pc) for r in dma[:4]],
        )

        self.grade_no_release(obs, chk)
        chk.ok(
            "NO-BL1-FETCH",
            fault_t is not None
            and not obs.outside_window
            and obs.post_mret is None
            and not obs.pre_mret,
            outside_rom=[_hex(r.pc) for r in obs.outside_window[:4]],
            mret_retired=bool(obs.pre_mret),
        )
