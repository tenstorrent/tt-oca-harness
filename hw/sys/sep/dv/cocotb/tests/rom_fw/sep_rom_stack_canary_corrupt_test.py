# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A stack canary corrupted before the [S28] check halts the ROM with 0xF001.

rom.adoc SEP-ROM-HOFF-010: "Early in the boot ([S19], immediately after `bl0_state`
initialization) the ROM shall write the stack canary `0xDEAD5741` at `__stack_bottom` — the
lowest usable stack address, directly above `.bss` — and shall re-verify it at [S28], as the
last check of `rom_main()`, before the stack-top check of SEP-ROM-HOFF-020. A corrupted canary
means the stack overflowed into `.bss` during boot and is fatal (`ROM_ERR_STACK_OVERFLOW`,
`0xF001`)."

The boot takes the SMC-SRAM manifest path. Once the slot-1 enrollment has reported its
RECORD_MEASUREMENT and INFO_EXT slot-1 words ([S27]), an ECC-consistent TCM flip changes bit 0
of the DCCM word at `__stack_bottom`. The leaf finds the [S28] compare as the rom_main branch
against 0xDEAD5741, and its canary loads as the loads from `__stack_bottom` in the straight-line
block that ends at that branch.

* CHK-CANARY-FLIP-TOOK-EFFECT: the word reads 0xDEAD5741 before the flip and another value after
  it, and the flip lands before the last retirement of the [S28] check's first canary load.
* CTRL-SLOT1-ENROLLED: the completion wait ends on a read of INTR_STATE.hmac_done or
  STATUS.hmac_idle set between the entry of the slot-1 enrollment and its INFO_EXT slot-1 word,
  before the halt.
* OBS-CANARY-WRITE: the count and first and last times of the ROM's stores into the canary word,
  with the BL0_STATE_INIT and CRYPTO_INIT_CHECK words, since its [S19] position is disputed
  against the stage map.
* The fatal outcome of sep_rom_fatal_code_base with code 0xF001, measured from the flip,
  bl0_state.error_code included.

Not graded: the [S19] write time and the order of [S28] against the stack-top check.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from env.sep_rv32_trace_decode import OP_JAL, OP_JALR, OP_LOAD, is_store, opcode
from rom_fw.sep_rom_fatal_code_base import (
    ITEM5_ALWAYS,
    OP_BRANCH,
    first_msg_t,
    hx,
    ps,
    sep_rom_fatal_code_base,
    slot1_enrolled_t,
)
from rom_fw.sep_rom_gate_ledger_base import dccm_word

CANARY = 0xDEAD_5741
FLIP = 0x1
WORD = 0xFFFF_FFFF
ENROLL_FN = "measurement_enroll_boot_state"


@pyuvm.test()
class sep_rom_stack_canary_corrupt_test(sep_rom_fatal_code_base):
    code = 0xF001
    item5 = ITEM5_ALWAYS

    def check_site(self) -> tuple[int, int]:
        """(first canary load, compare branch) of the [S28] check in rom_main."""
        body = self.img.scan("rom_main")
        bottom = self.img.syms["__stack_bottom"]
        branch = [i.pc for i in body if opcode(i.word) == OP_BRANCH and CANARY in i.ops]
        assert len(branch) == 1, f"rom_main compares against the canary at {branch}"
        # The canary loads are the straight-line block that ends at the compare.
        block = []
        for i in reversed([i for i in body if i.pc < branch[0]]):
            if opcode(i.word) in (OP_BRANCH, OP_JAL, OP_JALR):
                break
            block.append(i)
        loads = [
            i.pc
            for i in block
            if opcode(i.word) == OP_LOAD and i.mem is not None and bottom <= i.mem < bottom + 4
        ]
        assert loads, "no load from __stack_bottom leads straight into the canary compare"
        return min(loads), branch[0]

    def extra_watch(self) -> set[int]:
        return {*self.check_site(), self.img.syms[ENROLL_FN]}

    async def inject(self, obs) -> None:
        while slot1_enrolled_t(obs.status) is None:
            await RisingEdge(cocotb.top.clk_i)
        bottom = self.img.syms["__stack_bottom"]
        self.written = dccm_word(bottom)
        before, after = await self.dccm_flip(bottom, FLIP)
        self.flip = (before & WORD, after & WORD, int(get_sim_time("ps")))

    def grade(self, obs, chk) -> None:
        load_pc, branch_pc = self.check_site()
        before, after, flip_t = getattr(self, "flip", (None, None, None))
        loads = obs.at(load_pc)
        load_t = loads[-1].t_ps if loads else None
        chk.ok(
            "CANARY-FLIP-TOOK-EFFECT",
            getattr(self, "written", None) == CANARY
            and before == CANARY
            and after not in (None, CANARY)
            and flip_t is not None
            and load_t is not None
            and flip_t < load_t,
            stack_bottom=hx(self.img.syms["__stack_bottom"]),
            dccm_before=hx(before),
            dccm_after=hx(after),
            flip_ps=ps(flip_t),
            canary_load_pc=hx(load_pc),
            canary_load_ps=ps(load_t),
            compare_retired=len(obs.at(branch_pc)),
        )
        enter = obs.at(self.img.syms[ENROLL_FN])
        entry_t = enter[0].t_ps if enter else None
        enrolled = slot1_enrolled_t(obs.status)
        done = (
            self.completions(obs, entry_t, enrolled)
            if entry_t is not None and enrolled is not None
            else []
        )
        chk.ctrl(
            "SLOT1-ENROLLED",
            bool(done),
            enroll_entry_ps=ps(entry_t),
            slot1_ps=ps(enrolled),
            wait_ends=len(done),
        )
        bottom = self.img.syms["__stack_bottom"]
        # The ROM writes the canary a byte at a time, so any store into its four bytes counts.
        writes = [
            r
            for r in obs.retires
            if is_store(r.insn) and r.mem_addr is not None and bottom <= r.mem_addr < bottom + 4
        ]
        chk.obs(
            "CANARY-WRITE",
            stores=len(writes),
            first_ps=ps(writes[0].t_ps if writes else None),
            last_ps=ps(writes[-1].t_ps if writes else None),
            bl0_state_init_ps=ps(first_msg_t(obs.status, "BL0_STATE_INIT")),
            crypto_init_check_ps=ps(first_msg_t(obs.status, "CRYPTO_INIT_CHECK")),
        )
        self.grade_fatal(obs, chk, flip_t)
