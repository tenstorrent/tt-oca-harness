# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Base of the leaves that grade the Boot ROM BL1 entry record and the PMP release that follows it.

rom.adoc, Release and Jump ([S29]) and Pre-Hand-off Self-Check (Gate Ledger):

* Item 1: "Before the ICCM ECC pad and the copy, the ROM derives BL1's entry address,
  `load_addr + entry_point` (SEP-ROM-MAN-050), twice: first from the TOC entry the hand-off
  locates, which the copy also uses, then from one further independent parse of the TOC with
  the same validation (SEP-ROM-MAN-060). It records the first as the entry record and the
  bitwise complement of the second as its complement word, two ROM-private DCCM words beside
  the gate ledger that start at 0 and that no other store writes."
* SEP-ROM-HOFF-050: "It shall also check the BL1 entry record twice (item 1 of
  <<sec:handoff_jump>>), the second evaluation again over independently evaluated operands."
  "The entry record holds when it equals the bitwise complement of its complement word."
  "The checks run in this order: ... the lock state twice, the entry record twice — eight
  checks."
* Item 3: "Before the `EXEC_IMAGE` report, the ROM loads the entry record once. That value
  selects the released rule, ICCM (entry 5 of <<tbl:pmp_regions>>) when the value lies in
  ICCM, else SEP SRAM (entry 3), and is the entry of item 4."
* Item 4: "`mepc` receives `v XOR s`, where `v` is the entry record value loaded once in
  item 3, and `s` is `0x8000_0000` when the token differs from its expected value or `v`
  differs from the complement of the complement word, and 0 otherwise. The two conditions are
  combined with OR, not XOR, so two wrong terms cannot cancel."

The TOC entry is `load_addr + entry_point` of the BL1 entry of the staged payload the run
loads (+sep_smc_mem_hex, or the flash image a leaf re-seals), decoded here after any re-seal;
never a ROM print or the ROM's record. Fault sites come from the loaded image
(sep_rom_gate_ledger_base).

A delta is one bit that is 0 in the TOC entry, keeps the target 4-byte aligned inside BL1's
`.text`, lands on an instruction of the staged BL1 that decodes as LUI, AUIPC, OP-IMM or OP,
and keeps `entry_point` plus the delta inside a signed 12-bit immediate; the lowest such bit
is used. On a ROM without the record, a jump to the TOC entry XOR the delta therefore retires
its first instruction without a trap.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.utils import get_sim_time
from env import sep_manifest_mutate as mm
from env import sep_payload_mutate as pm
from env import sep_rv32_asm as asm
from env.sep_rom_observer import load_rom_syms
from env.sep_rv32_trace_decode import (
    CSR_PMPCFG0,
    OP_AUIPC,
    OP_JALR,
    OP_LOAD,
    OP_LUI,
    OP_OP,
    OP_OP_IMM,
    PMPCFG_X,
    decode_csr,
    funct3,
    imm_i,
    opcode,
    rd_of,
    rs1_of,
    writes_rd,
)
from env.sep_smc_mem import SMC_MANIFEST_OFFSET_DEFAULT, SMC_SRAM_BASE, load_verilog_hex
from rom_fw.sep_rom_gate_ledger_base import (
    CAUSE_INSN_ACCESS,
    OP_BRANCH,
    PMP_CSR_LAST,
    STATUS_HALT_F004,
    STATUS_PRESTART_DONE,
    STATUS_STARTING_BL1,
    Insn,
    RomImage,
    dccm_word,
    rs2_of,
    sep_rom_gate_ledger_base,
)
from rom_fw.sep_rom_selfcheck_fault_base import bl1_region
from sep_reg_meta import sym

SLOT = "primary"
RECORD = "g_bl1_entry"
COMPLEMENT = "g_bl1_entry_inv"
ENTRY_CHECKS = ("check_entry_first", "check_entry_second")
# s of item 4 when the token or the record pair is wrong.
SKEW = 0x8000_0000
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
# tbl:pmp_regions: entry 3 is SEP SRAM, entry 5 is ICCM.
PMP_RULE = {SRAM_BASE: 3, ICCM_BASE: 5}
DELTA_OPCODES = (OP_LUI, OP_AUIPC, OP_OP_IMM, OP_OP)
BL1_SYM = mm._SEP_ROOT / "dv" / "fw" / "tests" / "bl1_pass_test" / "build" / "bl1_pass_test.sym"
NO_RECORD = "no entry record in the image"
_WORD = 0xFFFF_FFFF


def hx(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


@dataclass(frozen=True)
class StagedBl1:
    """The BL1 TOC entry of a staged image buffer laid out from its manifest slot base."""

    buf: bytearray
    load_addr: int
    entry_point: int
    length: int

    @property
    def entry(self) -> int:
        return (self.load_addr + self.entry_point) & _WORD

    def insn(self, addr: int) -> int:
        """The staged BL1 word that lands at addr once BL1 is copied to load_addr."""
        e = pm.find_image(self.buf, SLOT)
        at = pm.payload_base(self.buf, SLOT) + pm._u64(self.buf, e + pm.E_OFFSET)
        at += addr - self.load_addr
        return int.from_bytes(bytes(self.buf[at : at + 4]), "little")

    def describe(self) -> str:
        return pm.describe_bl1(self.buf, SLOT)


def load_smc_image(path: str) -> bytearray:
    """The +sep_smc_mem_hex image as bytes from SMC_SRAM_BASE, gaps filled with 0xFF."""
    buf = bytearray()
    for addr, data in load_verilog_hex(path):
        off = addr - SMC_SRAM_BASE
        buf.extend(b"\xff" * max(off + len(data) - len(buf), 0))
        buf[off : off + len(data)] = data
    return buf


def staged_bl1(buf: bytearray) -> StagedBl1:
    """The primary slot's BL1 TOC entry of a staged image."""
    return StagedBl1(
        buf,
        pm.bl1_field(buf, SLOT, pm.E_LOAD_ADDR),
        pm.bl1_field(buf, SLOT, pm.E_ENTRY_POINT),
        pm.bl1_field(buf, SLOT, pm.E_LENGTH),
    )


def plusarg_bl1() -> StagedBl1:
    path = cocotb.plusargs.get("sep_smc_mem_hex")
    assert isinstance(path, str), "the testlist entry must pass +sep_smc_mem_hex=<image>"
    buf = load_smc_image(path)
    assert mm.slot_base(SLOT) == SMC_MANIFEST_OFFSET_DEFAULT and not pm.is_encrypted(buf, SLOT), (
        f"the staged manifest must sit at 0x{SMC_MANIFEST_OFFSET_DEFAULT:x} with a clear payload "
        "so the leaf can decode its TOC; use the default +sep_smc_mem_hex image"
    )
    return staged_bl1(buf)


def bl1_text_bytes() -> int:
    """Length of BL1's .text, which starts at the image's first byte (bl1.ld)."""
    syms = load_rom_syms(BL1_SYM)
    return syms["__data_load_start"] - syms["_start"]


def pick_delta(bl1: StagedBl1, text_bytes: int) -> int:
    for k in range(2, 12):
        d = 1 << k
        target = bl1.entry | d
        if (
            not bl1.entry & d
            and bl1.load_addr <= target < bl1.load_addr + text_bytes
            and bl1.entry_point + d < 2048
            and opcode(bl1.insn(target)) in DELTA_OPCODES
        ):
            return d
    raise AssertionError(
        f"no delta bit 2..11 meets the delta rule for TOC entry {hx(bl1.entry)}; "
        f"{bl1.describe()}, .text {text_bytes} bytes"
    )


def release_rule(addr: int | None) -> int | None:
    """The tbl:pmp_regions entry of the BL1 destination that holds addr."""
    region = bl1_region(addr)
    return PMP_RULE[region[0]] if region else None


def release_mask(rule: int) -> tuple[int, int]:
    """(pmpcfg CSR, operand) of a release that adds X to one rule."""
    return CSR_PMPCFG0 + rule // 4, PMPCFG_X << (8 * (rule % 4))


def _calls_in(img: RomImage, fn: str, callee: str) -> list[int]:
    lo, hi = img.func(fn)
    return [p for p in img.calls(callee) if lo <= p < hi]


def _is_add(i: Insn) -> bool:
    return opcode(i.word) == OP_OP and funct3(i.word) == 0 and i.word >> 25 == 0


@dataclass(frozen=True)
class LocatedEntry:
    """The hand-off's located BL1 entry: its field loads and the add that forms the entry."""

    locate_call: int  # jalr of the hand-off's first bl1_locate
    copy_call: int  # jalr of sep_dma_copy
    entry_point_load: Insn  # lw of the located entry_point
    load_reg: int  # register holding the located load_addr
    entry_reg: int  # register holding the located entry_point


def located_entry(img: RomImage) -> LocatedEntry:
    """Found from structure, so the same code reads a ROM with or without the record.

    load_addr is the register the copy's destination argument comes from; entry_point is the
    other operand of the first add of load_addr with a field loaded after the locate that is
    neither the copy's source nor its length.
    """
    body = img.scan("rom_handoff_bl1")
    locate = _calls_in(img, "rom_handoff_bl1", "bl1_locate")
    copy = _calls_in(img, "rom_handoff_bl1", "sep_dma_copy")
    assert locate and len(copy) == 1, f"rom_handoff_bl1: bl1_locate at {locate}, copy at {copy}"
    first, copy_call = locate[0], copy[0]
    nxt = next(i.pc for i in body if i.pc > first and opcode(i.word) == OP_JALR)
    loads = {
        rd_of(i.word): i
        for i in body
        if first < i.pc < nxt and opcode(i.word) == OP_LOAD and rs1_of(i.word) == asm.SP
    }

    def arg_source(reg: int) -> int:
        """The register a call argument is copied from, by the last write to it before the copy."""
        w = next(i for i in reversed(body) if i.pc < copy_call and writes_rd(i.word) == reg)
        assert opcode(w.word) == OP_OP_IMM and funct3(w.word) == 0 and imm_i(w.word) == 0, (
            f"argument x{reg} of the copy at 0x{copy_call:08x} is not a register move "
            f"(0x{w.pc:08x}: 0x{w.word:08x})"
        )
        return rs1_of(w.word)

    load_reg = arg_source(asm.A0)
    # Left out: the copy's source and length, the other located fields an add may use.
    fields = set(loads) - {load_reg, arg_source(asm.A1), arg_source(asm.A2)}
    add = next(
        i
        for i in body
        if i.pc > first
        and _is_add(i)
        and load_reg in (rs1_of(i.word), rs2_of(i.word))
        and set() < {rs1_of(i.word), rs2_of(i.word)} - {load_reg} <= fields
    )
    entry_reg = rs2_of(add.word) if rs1_of(add.word) == load_reg else rs1_of(add.word)
    return LocatedEntry(first, copy_call, loads[entry_reg], load_reg, entry_reg)


def entry_add_after(img: RomImage, loc: LocatedEntry, after: int) -> Insn | None:
    """The first add of the located load_addr and entry_point after a pc."""
    regs = {loc.load_reg, loc.entry_reg}
    return next(
        (
            i
            for i in img.scan("rom_handoff_bl1")
            if i.pc > after and _is_add(i) and {rs1_of(i.word), rs2_of(i.word)} == regs
        ),
        None,
    )


def record_loads(img: RomImage, fn: str) -> list[Insn]:
    """Loads of either record word in one function."""
    words = {img.syms.get(RECORD), img.syms.get(COMPLEMENT)} - {None}
    return [i for i in img.scan(fn) if opcode(i.word) == OP_LOAD and i.mem in words]


def record_stores(img: RomImage) -> list[int]:
    fn = "gate_ledger_record_bl1_entry"
    pcs = img.stores_to(fn, img.syms[RECORD]) + img.stores_to(fn, img.syms[COMPLEMENT])
    assert len(pcs) == 2, f"{fn} stores the record words at {pcs}"
    return pcs


def jump_record_load(img: RomImage) -> Insn:
    """The load of the record word that the hand-off's single record load runs."""
    loads = [i for i in record_loads(img, "gate_ledger_bl1_entry") if i.mem == img.syms[RECORD]]
    assert len(loads) == 1, f"gate_ledger_bl1_entry loads the record at {loads}"
    return loads[0]


def region_decision(img: RomImage) -> tuple[int, int]:
    """(branch, first pc of the SEP SRAM arm) of the release's choice between the two rules.

    The branch is the one whose two successors reach a pmpcfg0 write first on one path and a
    pmpcfg1 write first on the other.
    """
    lo, hi = img.func("rom_handoff_bl1")
    words = {pc: img.insn(pc) for pc in range(lo, hi, 4)}

    def first_cfg(pc: int) -> int | None:
        while pc < hi:
            op = decode_csr(words[pc])
            if op is not None and op.writes and op.csr in (CSR_PMPCFG0, CSR_PMPCFG0 + 1):
                return op.csr
            pc += 4
        return None

    for i in img.scan_range(lo, hi):
        if opcode(i.word) == OP_BRANCH and i.target is not None:
            arms = {first_cfg(i.pc + 4): i.pc + 4, first_cfg(i.target): i.target}
            if set(arms) == {CSR_PMPCFG0, CSR_PMPCFG0 + 1}:
                return i.pc, arms[release_mask(PMP_RULE[SRAM_BASE])[0]]
    raise AssertionError("rom_handoff_bl1 has no branch between a pmpcfg0 and a pmpcfg1 release")


def grade_release(obs, chk, rule: int | None, **fields) -> None:
    """One PMP write after the cold rule set, and it adds X to rule and nothing else."""
    prestart = obs.status_t(STATUS_PRESTART_DONE)
    late = [
        r
        for r in obs.csr_writes(CSR_PMPCFG0, PMP_CSR_LAST)
        if prestart is not None and r.t_ps >= prestart
    ]
    want = release_mask(rule) if rule is not None else None
    got = [(decode_csr(r.insn).csr, decode_csr(r.insn).kind, r.csr_value) for r in late]
    chk.ok(
        "RELEASE",
        want is not None and got == [(want[0], "rs", want[1])],
        rule=rule if rule is not None else "none",
        want=f"0x{want[0]:03x}|=0x{want[1]:08x}" if want else "none",
        writes=[f"0x{r.pc:08x}:0x{c:03x}:{k}:{hx(v)}" for r, (c, k, v) in zip(late, got)],
        **fields,
    )


def grade_first_fetch_trap(obs, chk, want: int | None, **fields) -> None:
    """The first post-mret retirement is an instruction-access fault at want."""
    post = obs.post_mret
    chk.ok(
        "FIRST-FETCH-TRAP",
        post is not None
        and want is not None
        and post.exc
        and not post.interrupt
        and post.ecause == CAUSE_INSN_ACCESS
        and post.pc == want,
        post_mret_pc=hx(post.pc if post else None),
        exc=bool(post and post.exc),
        cause=post.ecause if post else "none",
        want_pc=hx(want),
        want_cause=CAUSE_INSN_ACCESS,
        **fields,
    )


def info_outcome(obs, chk, want: int | None, grades: str) -> None:
    """Where the boot went, so a ROM without the record shows BL1 starting at the faulted entry."""
    post = obs.post_mret
    released = bl1_region(want)
    chk.info(
        "BOOT-OUTCOME",
        chk=grades,
        starting_bl1=STATUS_STARTING_BL1 in obs.statuses(),
        status_f004=STATUS_HALT_F004 in obs.statuses(),
        post_mret_pc=hx(post.pc if post else None),
        post_mret_trapped=bool(post and (post.exc or post.interrupt)),
        faulted_entry=hx(want),
        post_mret_in_faulted_entry_region=bool(
            post and released and released[0] <= post.pc < released[1]
        ),
        verdict_pass=obs.verdict_pass(),
    )


class sep_rom_bl1_entry_base(sep_rom_gate_ledger_base):
    """Staged TOC entry, record readback and stop condition shared by the entry-record leaves.

    A leaf with ``stop_at_bl1`` ends its record at the first post-mret retirement when that is
    not a trap, so a ROM without the record ends there instead of running BL1 from the faulted
    entry.
    """

    stop_at_bl1 = False

    def done(self, obs) -> bool:
        post = obs.post_mret
        started = post is not None and not (post.exc or post.interrupt)
        return obs.verdict_pass() is not None or (self.stop_at_bl1 and started)

    @property
    def bl1(self) -> StagedBl1:
        if not hasattr(self, "_bl1"):
            self._bl1 = plusarg_bl1()
            self.chk.info("TOC-ENTRY", entry=hx(self._bl1.entry), toc=self._bl1.describe())
        return self._bl1

    @property
    def delta(self) -> int:
        if not hasattr(self, "_delta"):
            self._delta = pick_delta(self.bl1, bl1_text_bytes())
            self.chk.info(
                "DELTA",
                delta=hx(self._delta),
                target=hx(self.bl1.entry ^ self._delta),
                target_insn=hx(self.bl1.insn(self.bl1.entry ^ self._delta)),
            )
        return self._delta

    def has_record(self) -> bool:
        return self.img.has(RECORD) and self.img.has(COMPLEMENT)

    def record_pair(self) -> tuple[int, int] | None:
        """(entry record, complement word) as DCCM holds them now; None without the record."""
        if not self.has_record():
            return None
        return dccm_word(self.img.syms[RECORD]), dccm_word(self.img.syms[COMPLEMENT])

    def copy_call(self) -> int:
        calls = _calls_in(self.img, "rom_handoff_bl1", "sep_dma_copy")
        assert len(calls) == 1, f"rom_handoff_bl1 calls sep_dma_copy at {calls}"
        return calls[0]

    def flip_watch(self) -> set[int]:
        return {*record_stores(self.img), self.copy_call()}

    async def flip_complement(self, obs) -> None:
        """Flip the delta bit of the complement word once the record stores and the copy call
        have retired; the copy runs long after the stores and before the self-check call."""
        delta = self.delta
        for pc in record_stores(self.img):
            await self.wait_hit(obs, pc)
        await self.wait_hit(obs, self.copy_call())
        self.premise = self.record_pair()
        self.flip_t = int(get_sim_time("ps"))
        await self.dccm_flip(self.img.syms[COMPLEMENT], delta)
        self.flip_readback = self.record_pair()

    def grade_flip_readback(self, obs, chk, before_pc: int) -> None:
        """The pair reads the TOC entry and the complement word with exactly the delta bit
        flipped, and the flip came before the first retirement at before_pc."""
        toc = self.bl1.entry
        premise = getattr(self, "premise", None)
        readback = getattr(self, "flip_readback", None)
        flip_t = getattr(self, "flip_t", None)
        hits = obs.at(before_pc)
        chk.ok(
            "FLIP-READBACK",
            premise is not None
            and readback == (toc, premise[1] ^ self.delta)
            and flip_t is not None
            and bool(hits)
            and flip_t < hits[0].t_ps,
            toc=hx(toc),
            complement_before=hx(premise[1] if premise else None),
            record_after=hx(readback[0] if readback else None),
            complement_after=hx(readback[1] if readback else None),
            delta=hx(self.delta),
            flip_ps=flip_t if flip_t is not None else -1,
            before=f"0x{before_pc:08x}@{hits[0].t_ps if hits else -1}",
        )
