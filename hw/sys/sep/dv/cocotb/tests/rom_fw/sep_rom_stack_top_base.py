# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Base of the leaves that grade the Boot ROM stack-top check at the [S28]/[S29] boundary.

rom.adoc, Stack Integrity ([S19]/[S28]):

* SEP-ROM-HOFF-020: "The hand-off point is the [S28]/[S29] boundary: `rom_main()` returns to
  the reset stub once the [S28] canary check has passed, and the stub then compares `sp` for
  equality with the linker symbol `__stack_top`, the initial top-of-stack it established at
  cold boot." "A mismatch is fatal (`ROM_ERR_STACK_TOP_MISMATCH`, `0xF00A`): the stub sets
  `sp` to `__stack_top`, so that the failure routine runs on a valid stack, and halts through
  `rom_err_fail()` (SEP-ROM-RETRY-050). Only a match starts [S29], whose first action is the
  `HANDOFF_CHECK` report."
* SEP-ROM-HOFF-010: the ROM writes the stack canary `0xDEAD5741` at `__stack_bottom` "and
  shall re-verify it at [S28], as the last check of `rom_main()`".
* SEP-ROM-CPU-150: "The stub sets the stack pointer to `__stack_top`".

The stub's call of rom_main, the hand-off entry, the compare, the HANDOFF_CHECK report and the
canary compare come from the image the run loads (+sep_boot_rom_image) and its symbol list.
The hand-off entry is where [S28] hands over to [S29]: the return address of the stub's call of
rom_main when the stub reports HANDOFF_CHECK itself after that call, else the first
instruction of the HANDOFF_CHECK report.
"""

from __future__ import annotations

from dataclasses import dataclass

from env import sep_manifest_mutate as mm
from env import sep_rv32_asm as asm
from env.sep_rv32_trace_decode import (
    OP_AUIPC,
    OP_LUI,
    OP_OP_IMM,
    OP_STORE,
    funct3,
    opcode,
    rs1_of,
)
from env.sep_tcm_flip import DCCM_BASE, DCCM_BYTES
from rom_fw.sep_rom_gate_ledger_base import (
    OP_BRANCH,
    SCRATCH_STATUS,
    LedgerObserver,
    RomImage,
    dccm_word,
    rs2_of,
    sep_rom_gate_ledger_base,
)

STATUS_HANDOFF_CHECK = mm.rom_status_word("DEBUG", "SEP_MSG_HANDOFF_CHECK")
# [S29] status words of the stage-trace table, in emission order.
S29_STATUSES = {
    "HANDOFF_CHECK": STATUS_HANDOFF_CHECK,
    "COPY_AND_EXEC_IMAGE": mm.rom_status_word("INFO", "SEP_MSG_COPY_AND_EXEC_IMAGE"),
    "BL1_FOUND": mm.rom_status_word("INFO", "SEP_MSG_BL1_FOUND"),
    "BL1_COPY": mm.rom_status_word("INFO", "SEP_MSG_BL1_COPY"),
    "EXEC_IMAGE": mm.rom_status_word("INFO", "SEP_MSG_EXEC_IMAGE"),
    "STARTING_BL1": mm.rom_status_word("INFO", "SEP_MSG_STARTING_BL1"),
}
# STATUS_ENCODE(ERROR, ROM_ERR_STACK_TOP_MISMATCH): type 0x0F, BL0 id 1, code 0xF00A.
STACK_TOP_MISMATCH = 0xF00A
STATUS_HALT_F00A = 0x0F01_0000 | STACK_TOP_MISMATCH
# SEP-ROM-HOFF-010 canary value.
STACK_CANARY = 0xDEAD_5741
# bl0_state, rom.adoc field order under ilp32 alignment: four u32, two bools and two bytes of
# padding, lc_state, feat_ctrl_lo/hi, then error_code; size and end_magic close the block.
BL0_STATE_MAGIC = 0x5330_4C42
BL0_ERROR_CODE_OFFSET = 32
DCCM_END = DCCM_BASE + DCCM_BYTES


@dataclass(frozen=True)
class StubMap:
    """The reset stub around its call of rom_main, decoded from the loaded image."""

    call: int  # jalr of the stub's call of rom_main
    entry: int  # hand-off entry
    compare: int | None  # first branch on sp after the return, when the stub has one
    compare_rhs: int | None  # the other operand of that branch, when a known constant
    report: int  # store of the HANDOFF_CHECK word to the status scratch register
    canary: int  # branch on the canary value in rom_main


def _report_start(img: RomImage, report: int) -> int:
    """First instruction of the constant set-up that ends in the report store."""
    pc = report
    while True:
        w = img.insn(pc - 4)
        if not (opcode(w) in (OP_LUI, OP_AUIPC) or (opcode(w) == OP_OP_IMM and funct3(w) == 0)):
            return pc
        pc -= 4


def stub_map(img: RomImage) -> StubMap:
    calls = img.calls("rom_main")
    assert len(calls) == 1, f"rom_main is called from {[hex(c) for c in calls]}"
    call = calls[0]
    _, hi = img.func(img.owner(call))
    tail = img.scan_range(call + 4, hi)
    reports = [
        i.pc
        for i in tail + img.scan("rom_main")
        if opcode(i.word) == OP_STORE
        and i.mem == SCRATCH_STATUS
        and i.value == STATUS_HANDOFF_CHECK
    ]
    assert len(reports) == 1, f"HANDOFF_CHECK is stored at {[hex(p) for p in reports]}"
    report = reports[0]
    entry = call + 4 if call < report < hi else _report_start(img, report)
    compare = next(
        (
            i
            for i in tail
            if opcode(i.word) == OP_BRANCH and asm.SP in (rs1_of(i.word), rs2_of(i.word))
        ),
        None,
    )
    rhs = None
    if compare is not None:
        rhs = compare.ops[1] if rs1_of(compare.word) == asm.SP else compare.ops[0]
    canaries = [
        i.pc for i in img.scan("rom_main") if opcode(i.word) == OP_BRANCH and STACK_CANARY in i.ops
    ]
    assert len(canaries) == 1, f"rom_main compares the canary at {[hex(p) for p in canaries]}"
    return StubMap(
        call=call,
        entry=entry,
        compare=compare.pc if compare is not None else None,
        compare_rhs=rhs,
        report=report,
        canary=canaries[0],
    )


def bl0_error_code() -> int | None:
    """bl0_state.error_code, the block found as BL1 finds it, from size and end_magic."""
    size = dccm_word(DCCM_END - 8)
    if dccm_word(DCCM_END - 4) != BL0_STATE_MAGIC or not 0 < size <= DCCM_BYTES:
        return None
    base = DCCM_END - size
    if dccm_word(base) != BL0_STATE_MAGIC:
        return None
    return dccm_word(base + BL0_ERROR_CODE_OFFSET)


class sep_rom_stack_top_base(sep_rom_gate_ledger_base):
    """Gate-ledger bring-up and observer, plus the stub decode of the loaded image."""

    @property
    def stub(self) -> StubMap:
        if not hasattr(self, "_stub"):
            self._stub = stub_map(self.img)
        return self._stub

    def stub_watch(self) -> set[int]:
        s = self.stub
        pcs = {s.call, s.entry, s.report, s.canary, self.img.syms["rom_handoff_bl1"]}
        return pcs | ({s.compare} if s.compare is not None else set())

    def first_t(self, obs: LedgerObserver, pc: int | None) -> int | None:
        hits = obs.at(pc) if pc is not None else []
        return hits[0].t_ps if hits else None
