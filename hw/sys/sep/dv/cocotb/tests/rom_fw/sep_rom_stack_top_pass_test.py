# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A normal boot passes the [S28] stack-top compare with sp at its cold-boot value and reaches BL1.

The contract is in sep_rom_stack_top_base. The boot takes the SMC-SRAM manifest path with no
fault injected. sp is read from the register file after the stub's last write of sp before its
call of rom_main (the value SEP-ROM-CPU-150 says the stub sets) and again when the compare
retires. Times are retirement times from the trace, and the HANDOFF_CHECK status time from the
status stream.

Checks: CHK-STACK-TOP-COMPARE (one equality branch of sp against `__stack_top` in the stub after
the return from rom_main, retired once, with sp equal to the value the stub set, which equals
`__stack_top`), CHK-STACK-TOP-ORDER (canary compare < stack-top compare < HANDOFF_CHECK store <
first rom_handoff_bl1 instruction, and the compare before the HANDOFF_CHECK status word),
CHK-NO-F00A (no 0x0F01F00A status word and no rom_err_fail_ext entry), CHK-REACHED-BL1 (PASS
verdict and the first post-mret retirement outside the Boot ROM).
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from env.sep_rv32_trace_decode import funct3, writes_rd
from rom_fw.sep_rom_gate_ledger_base import ROM_HI
from rom_fw.sep_rom_observe_base import ROM_BASE
from rom_fw.sep_rom_stack_top_base import (
    STATUS_HALT_F00A,
    STATUS_HANDOFF_CHECK,
    sep_rom_stack_top_base,
)

# beq and bne.
EQUALITY_BRANCHES = (0, 1)


def _hex(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


@pyuvm.test()
class sep_rom_stack_top_pass_test(sep_rom_stack_top_base):
    def sp_set(self) -> int:
        """The stub's last write of sp before its call of rom_main."""
        writes = [
            i.pc
            for i in self.img.scan_range(self.img.syms["_start"], self.stub.call)
            if writes_rd(i.word) == asm.SP
        ]
        assert writes, "the reset stub writes no sp before its call of rom_main"
        return writes[-1]

    def extra_watch(self) -> set[int]:
        return self.stub_watch() | {self.sp_set()}

    def sample_regs(self) -> dict[int, tuple[int, ...]]:
        regs = {self.sp_set(): (asm.SP,)}
        if self.stub.compare is not None:
            regs[self.stub.compare] = (asm.SP,)
        return super().sample_regs() | regs

    def grade(self, obs, chk) -> None:
        img = self.img
        s = self.stub
        top = img.syms["__stack_top"]
        set_sp = [regs.get(asm.SP) for regs in obs.sampled(self.sp_set())]
        at_compare = [regs.get(asm.SP) for regs in obs.sampled(s.compare)] if s.compare else []
        kind = funct3(img.insn(s.compare)) if s.compare is not None else None
        chk.ok(
            "STACK-TOP-COMPARE",
            kind in EQUALITY_BRANCHES
            and s.compare_rhs == top
            and len(set_sp) == 1
            and set_sp[0] == top
            and len(at_compare) == 1
            and at_compare[0] == set_sp[0],
            compare=_hex(s.compare),
            funct3=kind if kind is not None else "none",
            compare_rhs=_hex(s.compare_rhs),
            stack_top=_hex(top),
            sp_set=[_hex(v) for v in set_sp],
            sp_at_compare=[_hex(v) for v in at_compare],
        )

        canary_t = self.first_t(obs, s.canary)
        compare_t = self.first_t(obs, s.compare)
        report_t = self.first_t(obs, s.report)
        handoff_t = self.first_t(obs, img.syms["rom_handoff_bl1"])
        status_t = obs.status_t(STATUS_HANDOFF_CHECK)
        seq = [canary_t, compare_t, report_t, handoff_t]
        chk.ok(
            "STACK-TOP-ORDER",
            None not in seq
            and seq == sorted(seq)
            and len(set(seq)) == len(seq)
            and status_t is not None
            and compare_t < status_t,
            canary_compare_ps=canary_t,
            stack_top_compare_ps=compare_t,
            handoff_check_store_ps=report_t,
            rom_handoff_bl1_ps=handoff_t,
            handoff_check_status_ps=status_t,
        )

        fail_entry = img.syms["rom_err_fail_ext"]
        chk.ok(
            "NO-F00A",
            STATUS_HALT_F00A not in obs.statuses() and not obs.at(fail_entry),
            status_f00a=STATUS_HALT_F00A in obs.statuses(),
            rom_err_fail_ext_hits=len(obs.at(fail_entry)),
        )
        post = obs.post_mret
        chk.ok(
            "REACHED-BL1",
            obs.verdict_pass() is True and post is not None and not ROM_BASE <= post.pc < ROM_HI,
            verdict_pass=obs.verdict_pass(),
            post_mret_pc=_hex(post.pc if post else None),
        )
