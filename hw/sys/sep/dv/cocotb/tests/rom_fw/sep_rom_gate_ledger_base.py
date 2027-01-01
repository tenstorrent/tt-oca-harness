# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Base of the leaves that grade the Boot ROM pre-hand-off gate ledger and self-check.

rom.adoc, Pre-Hand-off Self-Check (Gate Ledger):

* "Four acceptance gates each record a bit in a `gate_ok` word *and* clear the same bit in a
  complement word `gate_inv` as they pass: `BOOT_GATE_MANIFEST` (bit 0, `0x1` ...),
  `BOOT_GATE_CRYPTO` (bit 1, `0x2` ...), `BOOT_GATE_HASH` (bit 2, `0x4` ...),
  `BOOT_GATE_FUSELOCK` (bit 3, `0x8` ...). `BOOT_GATE_EXPECT` is `0xF`, all four bits, in
  every boot mode."
* SEP-ROM-HOFF-040: "At [S29], after the BL1 copy and before the `EXEC_IMAGE` and
  `STARTING_BL1` reports and the PMP release, the ROM shall require
  `gate_ok == BOOT_GATE_EXPECT` *and* `gate_inv == ~BOOT_GATE_EXPECT` (`0xFFFF_FFF0`)."
* SEP-ROM-HOFF-050: "Each evaluation returns its own build-time pass constant when its
  invariant holds, never a boolean, and the eight constants are distinct. The checks are
  evaluated fail-fast: each return is compared with that check's pass constant as soon as it
  returns, the first mismatch halts, and each return is added to an accumulator." "A final
  tally re-confirms that the loop index and the counter both equal the number of checks and
  that the accumulator equals the sum, modulo 2^32^, of the eight pass constants. Any shortfall
  or disagreement is fatal (`ROM_ERR_HANDOFF_SELFCHECK_FAILED`, `0xF004`)."
* "The self-check returns the accumulator as a token ... The caller compares the token with
  that value; any other value halts with `0xF004` before the `EXEC_IMAGE` and `STARTING_BL1`
  reports, the PMP release and any BL1 fetch."
* "Both backstops halt through the trap handler under SEP-ROM-CPU-070, not with `0xF004`."

A leaf injects one fault at run time through the boot ROM bit-flip hook (an instruction
replaced after the [S17] self-hash, which covers the whole image) or the TCM bit-flip hook
(a DCCM word changed with an ECC-consistent mask), shows the fault took effect, and grades
the halt: the 0xF004 ERROR status, no STARTING_BL1, no PMP write after the cold rule set, no
retirement outside the Boot ROM, and the compare that raised it; or, for a trap backstop, the
trap, the trap handler's report, its ERROR status SEP_MSG_GENERAL_EXCEPTION and its FAIL
verdict.

Flip targets, the check table and its pass constants come from the image the run loads
(+sep_boot_rom_image) and the symbol list the ROM build writes beside it, decoded here; nothing
is a hand-typed address or constant.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cocotb
from cocotb.triggers import RisingEdge
from env import sep_rv32_asm as asm
from env.sep_esrc_noise import esrc_noise_task
from env.sep_rom_image import ROM_BYTES, rom_flip, rom_parity_keeping_mask
from env.sep_rom_observer import Retire, SepRomObserver, load_rom_syms
from env.sep_rv32_trace_decode import (
    CSR_PMPCFG0,
    OP_AUIPC,
    OP_JAL,
    OP_JALR,
    OP_LOAD,
    OP_LUI,
    OP_OP_IMM,
    OP_STORE,
    decode_csr,
    funct3,
    imm_i,
    imm_s,
    opcode,
    rd_of,
    rs1_of,
    writes_rd,
)
from env.sep_tcm_flip import DCCM_BASE, tcm_flip
from rom_fw.sep_rom_observe_base import ROM_BASE, sep_rom_observe_base
from sep_reg_meta import sym

ROM_HI = ROM_BASE + ROM_BYTES
# pmpcfg0 through pmpaddr63.
PMP_CSR_LAST = CSR_PMPCFG0 + 0x4F
OP_BRANCH = 0x63
INSN_NOP = asm.addi(asm.ZERO, asm.ZERO, 0)
INSN_RET = asm.jalr(asm.ZERO, asm.RA, 0)
# The all-zero word: the illegal instruction the build places after a halt call.
INSN_ILLEGAL = 0x0000_0000
CAUSE_INSN_ACCESS = 1
CAUSE_ILLEGAL = 2
_WORD = 0xFFFF_FFFF
VERDICT_FAIL = 0xDEAD_BEEF

# STATUS_ENCODE(type, BL0 1, code) from errors.h; codes from status_values.h.
STATUS_HALT_F004 = 0x0F01_F004
STATUS_STARTING_BL1 = 0x0101_0043
STATUS_EXEC_IMAGE = 0x0101_0054
STATUS_PRESTART_DONE = 0x8001_0056
STATUS_START_PAYLOAD_VALIDATION = 0x8001_0052
STATUS_PAYLOAD_VALIDATED = 0x0101_0055
SCRATCH_STATUS = sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_1__REG_ADDR")
# ERROR (0x0F) SEP_MSG_GENERAL_EXCEPTION (0x0028, hw/sys/sep/doc/gen/status_values.adoc) of BL0
# (SEP_STATUS_ID 1) through rom.adoc's STATUS_ENCODE: the status SEP-ROM-CPU-070 has a trap write.
STATUS_TRAP_ERROR = 0x0F01_0028
BOOT_GATE_EXPECT = 0xF
GATES = ("manifest", "crypto", "hash", "fuselock")
GATE_BIT = {g: 1 << i for i, g in enumerate(GATES)}
# The failure routine of the self-check, by the name each ROM build gives it.
SELFCHECK_FAIL_FNS = ("rom_handoff_selfcheck_fail", "selfcheck_fail")
# Console line of [S20], which runs after the [S17] self-hash and before [S23].
AFTER_S17_LINE = "DMA_INIT_OK"
# Console line of [S27], after [S23] recorded the manifest and before [S29].
AFTER_S23_LINE = "MEAS_BOOT_STATE_OK"
# Post-mret retirements outside the Boot ROM kept for grading.
AFTER_MRET_CAP = 32


def _sext(v: int, bits: int) -> int:
    return v - (1 << bits) if v >> (bits - 1) & 1 else v


def imm_b(insn: int) -> int:
    v = (
        ((insn >> 31) & 1) << 12
        | ((insn >> 7) & 1) << 11
        | ((insn >> 25) & 0x3F) << 5
        | ((insn >> 8) & 0xF) << 1
    )
    return _sext(v, 13)


def imm_j(insn: int) -> int:
    v = (
        ((insn >> 31) & 1) << 20
        | ((insn >> 12) & 0xFF) << 12
        | ((insn >> 20) & 1) << 11
        | ((insn >> 21) & 0x3FF) << 1
    )
    return _sext(v, 21)


def rs2_of(insn: int) -> int:
    return (insn >> 20) & 0x1F


def jump(src: int, dst: int) -> int:
    """jal x0 from src to dst."""
    return asm.jal(asm.ZERO, dst - src)


def force_branch(pc: int, pass_pc: int) -> int:
    """The instruction that sends the branch at pc to pass_pc whatever its operands."""
    return INSN_NOP if pass_pc == pc + 4 else jump(pc, pass_pc)


def rvecc(data: int) -> int:
    """The 7 ECC bits VeeR EL2 stores beside a 32-bit TCM word (rvecc_encode)."""
    d = [(data >> i) & 1 for i in range(32)]
    groups = (
        (0, 1, 3, 4, 6, 8, 10, 11, 13, 15, 17, 19, 21, 23, 25, 26, 28, 30),
        (0, 2, 3, 5, 6, 9, 10, 12, 13, 16, 17, 20, 21, 24, 25, 27, 28, 31),
        (1, 2, 3, 7, 8, 9, 10, 14, 15, 16, 17, 22, 23, 24, 25, 29, 30, 31),
        (4, 5, 6, 7, 8, 9, 10, 18, 19, 20, 21, 22, 23, 24, 25),
        (11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25),
        (26, 27, 28, 29, 30, 31),
    )
    ecc = 0
    for i, g in enumerate(groups):
        bit = 0
        for b in g:
            bit ^= d[b]
        ecc |= bit << i
    overall = bin(data & _WORD).count("1") ^ bin(ecc).count("1")
    return ecc | (overall & 1) << 6


def ecc_consistent_mask(data_mask: int) -> int:
    """39-bit stored-word mask that changes the data by data_mask and keeps the ECC valid.

    rvecc_encode is XOR-linear, so the ECC of (d ^ m) is ecc(d) ^ ecc(m).
    """
    return (data_mask & _WORD) | rvecc(data_mask) << 32


def dccm_stored(addr: int) -> int:
    """The 39-bit stored word (data and ECC) of the DCCM word at addr."""
    off = addr - DCCM_BASE
    ipi = cocotb.top.u_dut.u_sep_ip_integration
    bank = ipi.u_sep_tcm_wrapper.gen_dccm.gen_bank[(off >> 2) & 1]
    return int(bank.gen_dccm_ram.u_ram.ram_core[(off >> 3) & 0x3FFF].value)


def dccm_word(addr: int) -> int:
    return dccm_stored(addr) & _WORD


def gpr(reg: int) -> int | None:
    """x<reg> as the VeeR register file holds it; None when the build does not expose the file."""
    if reg == 0:
        return 0
    try:
        arf = cocotb.top.u_dut.u_sep.u_sep_cpu.u_el2_veer_wrapper.veer.dec.arf
        return (int(arf.gpr_out.value) >> (32 * (reg - 1))) & _WORD
    except (AttributeError, ValueError):
        return None


@dataclass(frozen=True)
class Insn:
    pc: int
    word: int
    mem: int | None  # load/store address when the base register is a known constant
    target: int | None  # direct or auipc+jalr call/jump target
    value: int | None  # stored value when its register is a known constant
    arg0: int | None = None  # a0 at a jalr, when a known constant
    ops: tuple[int | None, int | None] = (None, None)  # rs1 and rs2 at a branch, when known


class RomImage:
    """The loaded Boot ROM image and its symbols, decoded for flip targets."""

    def __init__(self, vmem: str | Path) -> None:
        self.path = Path(vmem)
        self.words: dict[int, int] = {}
        index = 0
        for line in self.path.read_text().split():
            if line.startswith("@"):
                index = int(line[1:], 16)
                continue
            # Drop the parity byte stored above the 64 data bits.
            self.words[index] = int(line, 16) & ((1 << 64) - 1)
            index += 1
        self.syms = load_rom_syms(self.path.with_suffix(".sym"))
        # A static function defined in several files (simputs) has one address per file.
        self.all: dict[str, set[int]] = {}
        for line in self.path.with_suffix(".sym").read_text().splitlines():
            parts = line.split()
            if len(parts) == 3:
                self.all.setdefault(parts[2], set()).add(int(parts[0], 16))
        self._text = sorted(
            {a for addrs in self.all.values() for a in addrs if ROM_BASE <= a < ROM_HI}
        )

    def insn(self, pc: int) -> int:
        word = self.words.get((pc - ROM_BASE) // 8, 0)
        return (word >> (32 * ((pc - ROM_BASE) // 4 % 2))) & _WORD

    def find_bytes(self, needle: bytes) -> int | None:
        blob = bytearray()
        for i in range(max(self.words) + 1):
            blob += self.words.get(i, 0).to_bytes(8, "little")
        off = blob.find(needle)
        return None if off < 0 else ROM_BASE + off

    def has(self, name: str) -> bool:
        return name in self.syms

    def func(self, name: str) -> tuple[int, int]:
        lo = self.syms[name]
        hi = next((a for a in self._text if a > lo), ROM_HI)
        return lo, hi

    def next_func(self, name: str) -> str:
        """The symbol that starts where name ends."""
        return self.owner(self.func(name)[1])

    def scan(self, name: str) -> list[Insn]:
        """Instructions of a function with constant-tracked addresses and call targets."""
        lo, hi = self.func(name)
        return self.scan_range(lo, hi)

    def scan_range(self, lo: int, hi: int) -> list[Insn]:
        regs: dict[int, int] = {0: 0}
        out: list[Insn] = []
        for pc in range(lo, hi, 4):
            w = self.insn(pc)
            op = opcode(w)
            mem = target = value = None
            ops: tuple[int | None, int | None] = (None, None)
            if op == OP_STORE:
                value = regs.get((w >> 20) & 0x1F)
            if op in (OP_LOAD, OP_STORE) and rs1_of(w) in regs:
                imm = imm_s(w) if op == OP_STORE else imm_i(w)
                mem = (regs[rs1_of(w)] + imm) & _WORD
            elif op == OP_JALR and rs1_of(w) in regs:
                target = (regs[rs1_of(w)] + imm_i(w)) & _WORD
            elif op == OP_JAL:
                target = (pc + imm_j(w)) & _WORD
            elif op == OP_BRANCH:
                target = (pc + imm_b(w)) & _WORD
                ops = (regs.get(rs1_of(w)), regs.get(rs2_of(w)))
            arg0 = regs.get(asm.A0) if op == OP_JALR else None
            out.append(Insn(pc, w, mem, target, value, arg0, ops))
            dest = writes_rd(w)
            if op == OP_LUI:
                regs[rd_of(w)] = w & 0xFFFF_F000
            elif op == OP_AUIPC:
                regs[rd_of(w)] = (pc + (w & 0xFFFF_F000)) & _WORD
            elif op == OP_OP_IMM and funct3(w) == 0 and rs1_of(w) in regs:
                regs[rd_of(w)] = (regs[rs1_of(w)] + imm_i(w)) & _WORD
            elif dest is not None:
                regs.pop(dest, None)
            if op == OP_JALR and rd_of(w) == asm.RA:
                # A call clobbers every caller-saved register.
                for r in (1, 5, 6, 7, *range(10, 18), *range(28, 32)):
                    regs.pop(r, None)
            regs[0] = 0
        return out

    def calls(self, callee: str) -> list[int]:
        """PCs of every jalr in the image that calls callee."""
        dst = self.all[callee]
        sites = []
        bounds = self._text + [ROM_HI]
        for lo, hi in zip(bounds, bounds[1:]):
            for i in self.scan_range(lo, hi):
                if opcode(i.word) == OP_JALR and rd_of(i.word) == asm.RA and i.target in dst:
                    sites.append(i.pc)
        return sorted(set(sites))

    def stores_to(self, name: str, addr: int) -> list[int]:
        return [i.pc for i in self.scan(name) if opcode(i.word) == OP_STORE and i.mem == addr]

    def func_pcs(self, *names: str) -> set[int]:
        pcs: set[int] = set()
        for name in names:
            if self.has(name):
                lo, hi = self.func(name)
                pcs.update(range(lo, hi, 4))
        return pcs

    def owner(self, pc: int) -> str:
        best = max((a for a in self._text if a <= pc), default=None)
        return next((n for n, addrs in self.all.items() if best in addrs), "?")


def selfcheck_table(img: RomImage) -> tuple[tuple[str, int | None], ...]:
    """(check, pass constant) of each k_selfchecks entry, in loop order.

    A table of bare function pointers, whose checks return a boolean, gives None as the pass
    constant.
    """
    names = {
        a: n
        for n, addrs in img.all.items()
        if n.startswith("check_")
        for a in addrs
        if ROM_BASE <= a < ROM_HI
    }
    base = img.syms["k_selfchecks"]
    paired = img.insn(base + 4) not in names
    stride = 8 if paired else 4
    out = []
    addr = base
    while img.insn(addr) in names:
        out.append((names[img.insn(addr)], img.insn(addr + 4) if paired else None))
        addr += stride
    assert out, f"k_selfchecks at 0x{base:08x} names no check function"
    return tuple(out)


def token_expect(img: RomImage) -> int | None:
    """The token a completed self-check returns, or None when the checks return booleans."""
    passes = [p for _, p in selfcheck_table(img)]
    return None if None in passes else sum(passes) & _WORD


def fail_fn(img: RomImage) -> str:
    return next(n for n in SELFCHECK_FAIL_FNS if img.has(n))


def hash_bypass(img: RomImage) -> tuple[int, int]:
    """(source, target) of the jump that skips the whole HASH acceptance block.

    The source follows the START_PAYLOAD_VALIDATION status store; the target follows the
    call that prints PAYLOAD_OK. Both are found the same way in any build of oca_boot.c.
    """
    body = img.scan("rom_manifest_boot")
    text = img.find_bytes(b"PAYLOAD_OK\n\x00")
    src = [
        i.pc + 4
        for i in body
        if opcode(i.word) == OP_STORE
        and i.mem == SCRATCH_STATUS
        and i.value == STATUS_START_PAYLOAD_VALIDATION
    ]
    dst = [
        i.pc + 4
        for i in body
        if opcode(i.word) == OP_JALR and i.target in img.all["simputs"] and i.arg0 == text
    ]
    assert len(src) == 1 and len(dst) == 1, (
        f"HASH block bounds not unique in rom_manifest_boot: after the START_PAYLOAD_VALIDATION "
        f"store {[hex(p) for p in src]}, after the PAYLOAD_OK print {[hex(p) for p in dst]}"
    )
    return src[0], dst[0]


def _halt_call(img: RomImage, body: list[Insn], after: int) -> tuple[int, int | None]:
    """(auipc, illegal instruction or None) of the first failure call after a pc."""
    dst = img.syms[fail_fn(img)]
    call = next(i for i in body if i.pc > after and opcode(i.word) == OP_JALR and i.target == dst)
    trap = call.pc + 4
    return call.pc - 4, trap if img.insn(trap) == INSN_ILLEGAL else None


@dataclass(frozen=True)
class SelfcheckMap:
    """Branches of rom_handoff_selfcheck, found from its structure."""

    fail_block: int  # auipc of the call to the failure routine
    fail_trap: int | None  # illegal instruction directly after that call
    loop_top: int
    eval_call: int  # jalr through the check table
    eval_branch: int  # per-check compare
    pass_start: int  # first instruction of the per-check compare's pass path
    seen_store: int
    compare_start: int
    counter_branch: int | None
    back_edge: int
    tally_branches: tuple[int, ...]  # loop-index and counter arms of the tally
    token_branch: int | None  # accumulator arm of the tally


def selfcheck_map(img: RomImage) -> SelfcheckMap:
    body = img.scan("rom_handoff_selfcheck")
    fail_block, fail_trap = _halt_call(img, body, body[0].pc - 4)
    seen = img.syms["g_selfcheck_seen"]

    def after(pc: int) -> list[Insn]:
        return [i for i in body if i.pc > pc]

    eval_call = next(
        i
        for i in body
        if opcode(i.word) == OP_JALR
        and rd_of(i.word) == asm.RA
        and rs1_of(i.word) != asm.RA
        and i.target is None
    )
    eval_branch = next(i for i in after(eval_call.pc) if opcode(i.word) == OP_BRANCH)
    pass_start = eval_branch.target if eval_branch.pc + 4 == fail_block else eval_branch.pc + 4
    seen_store = next(
        i for i in after(eval_branch.pc) if opcode(i.word) == OP_STORE and i.mem == seen
    )
    counter = next(
        (i for i in after(seen_store.pc) if opcode(i.word) == OP_BRANCH and i.target == fail_block),
        None,
    )
    back = next(
        i
        for i in after(seen_store.pc)
        if opcode(i.word) == OP_BRANCH
        and i.target is not None
        and i.target < i.pc
        and i.target != fail_block
    )
    arms = [i for i in after(back.pc) if opcode(i.word) == OP_BRANCH and i.target == fail_block]
    expect = token_expect(img)
    token = next((i for i in arms if expect is not None and expect in i.ops), None)
    return SelfcheckMap(
        fail_block=fail_block,
        fail_trap=fail_trap,
        loop_top=back.target,
        eval_call=eval_call.pc,
        eval_branch=eval_branch.pc,
        pass_start=pass_start,
        seen_store=seen_store.pc,
        compare_start=seen_store.pc + 4,
        counter_branch=counter.pc if counter is not None and counter.pc < back.pc else None,
        back_edge=back.pc,
        tally_branches=tuple(i.pc for i in arms if i is not token),
        token_branch=token.pc if token is not None else None,
    )


@dataclass(frozen=True)
class HandoffMap:
    """The self-check call in the hand-off and the caller's token compare after it."""

    call: int  # jalr that calls rom_handoff_selfcheck
    compare: int | None  # branch on the returned token
    pass_pc: int | None  # first instruction of the compare's pass path
    fail_block: int | None  # auipc of the compare's failure call
    fail_trap: int | None  # illegal instruction directly after that call


def handoff_map(img: RomImage) -> HandoffMap:
    calls = img.calls("rom_handoff_selfcheck")
    assert len(calls) == 1, f"rom_handoff_selfcheck is called from {calls}"
    call = calls[0]
    lo, hi = img.func(img.owner(call))
    body = [i for i in img.scan_range(lo, hi) if i.pc > call]
    expect = token_expect(img)
    compare = next(
        (i for i in body if opcode(i.word) == OP_BRANCH and expect is not None and expect in i.ops),
        None,
    )
    if compare is None:
        return HandoffMap(call, None, None, None, None)
    fail_block, fail_trap = _halt_call(img, body, compare.pc)
    pass_pc = compare.target if compare.pc + 4 == fail_block else compare.pc + 4
    return HandoffMap(call, compare.pc, pass_pc, fail_block, fail_trap)


class LedgerObserver(SepRomObserver):
    """SepRomObserver that also keeps every retirement at a watched PC, with its word.

    ``sample`` maps a PC to registers read from the register file at the next retirement, so
    every older write has landed; ``after_mret`` keeps the post-mret retirements outside the
    Boot ROM.
    """

    def __init__(self, test, watch: set[int], sample=None, **kwargs) -> None:
        super().__init__(test, pc_watch=frozenset(watch), **kwargs)
        self.hits: list[Retire] = []
        self.sample: dict[int, tuple[int, ...]] = dict(sample or {})
        self.samples: list[tuple[Retire, dict[int, int | None]]] = []
        self._pending: tuple[Retire, tuple[int, ...]] | None = None
        self.after_mret: list[Retire] = []

    def record(self, t, pc, insn, exc, ecause, interrupt) -> Retire:
        after_mret = bool(self.pre_mret)
        r = super().record(t, pc, insn, exc, ecause, interrupt)
        if self._pending is not None:
            at, regs = self._pending
            self.samples.append((at, {g: gpr(g) for g in regs}))
            self._pending = None
        if pc in self.sample and not (exc or interrupt):
            self._pending = (r, self.sample[pc])
        if pc in self._pc_watch:
            self.hits.append(r)
        if after_mret and not ROM_BASE <= pc < ROM_HI and len(self.after_mret) < AFTER_MRET_CAP:
            self.after_mret.append(r)
        return r

    def at(self, pc: int) -> list[Retire]:
        return [r for r in self.hits if r.pc == pc]

    def sampled(self, pc: int) -> list[dict[int, int | None]]:
        return [regs for r, regs in self.samples if r.pc == pc]


class sep_rom_gate_ledger_base(sep_rom_observe_base):
    """Bring-up, flip helpers and halt grading for the gate-ledger leaves.

    A leaf sets ``flash_image`` to boot from SPI (else the SMC-SRAM manifest path), adds the
    PCs it needs to ``extra_watch()``, applies its fault in ``inject()`` and grades in
    ``grade()``.
    """

    flash_image: str | None = None
    efuse_from_preload = False
    max_run_cycles = 24_000_000
    observer_kwargs = {"pc_window": (ROM_BASE, ROM_HI)}

    # -- set-up ----------------------------------------------------------------

    def build_efuse_image(self):
        if self.efuse_from_preload:
            return self.select_efuse_image()
        return super().build_efuse_image()

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        return buf

    def extra_watch(self) -> set[int]:
        return set()

    def sample_regs(self) -> dict[int, tuple[int, ...]]:
        """Registers read after a watched PC retires; a0 after each per-check compare."""
        if not self.img.has("rom_handoff_selfcheck"):
            return {}
        return {selfcheck_map(self.img).eval_branch: (asm.A0,)}

    async def inject(self, obs: LedgerObserver) -> None:
        """The leaf's fault; runs from bring-up and waits on the record before it acts."""

    @property
    def checks(self) -> tuple[str, ...]:
        """The self-check's checks in loop order, from the loaded image."""
        if not self.img.has("k_selfchecks"):
            return ()
        return tuple(name for name, _ in selfcheck_table(self.img))

    @property
    def first_ledger(self) -> str:
        """The first ledger evaluation, where a withheld gate halts."""
        return next((n for n in self.checks if n.startswith("check_ledger")), "")

    def watch_set(self) -> set[int]:
        img = self.img
        names = [f"gate_stamp_{g}" for g in GATES] + list(self.checks)
        names += ["gate_ledger_reset", "rom_handoff_selfcheck", *SELFCHECK_FAIL_FNS]
        pcs = img.func_pcs(*names)
        if img.has("rom_err_fail_ext"):
            pcs.add(img.syms["rom_err_fail_ext"])
        if img.has("rom_handoff_selfcheck"):
            h = handoff_map(img)
            pcs |= {p for p in (h.call, h.compare, h.pass_pc, h.fail_block, h.fail_trap) if p}
        return pcs | self.extra_watch()

    async def run_scenario(self) -> None:
        from env.sep_chk_log import SepChkLog

        self.chk = SepChkLog(self, self.get_type_name(), self.random_seed())
        rom_hex = cocotb.plusargs.get("sep_boot_rom_image")
        self.img = RomImage(rom_hex)
        self.log_image_identity("boot_rom", rom_hex)
        self.write_efuse_image(self.build_efuse_image())
        flash = None
        if self.flash_image is not None:
            from ocah_spi_vip import OcahSpiFlash

            dut = cocotb.top
            cocotb.start_soon(esrc_noise_task(dut, logger=self.logger))
            flash = OcahSpiFlash(
                dut.spi_cs_n_o,
                dut.spi_sck_o,
                mosi=dut.spi_mosi_o,
                miso=dut.spi_miso_i,
                name="sep_rom_boot_flash",
            )
            self.log_image_identity("flash", self.flash_image)
            image = bytearray(Path(self.flash_image).read_bytes())
            flash.preload(bytes(self.mutate_flash_image(image)))
            await flash.start()
        self.obs = LedgerObserver(
            self, self.watch_set(), sample=self.sample_regs(), **self.observer_kwargs
        ).start()
        stim = cocotb.start_soon(self.inject(self.obs))
        await self.bring_up_cpu_boot(ROM_BASE >> 1, run_pulse_cycles=40)
        reached = await self.obs.run_until(self.done, self.max_run_cycles)
        stim.cancel()
        await self.obs.stop()
        if flash is not None:
            await flash.stop()
        self.chk.ctrl("RUN-REACHED", reached, cycles=self.obs.cycle, retired=self.obs.retired)
        self.grade(self.obs, self.chk)
        self.chk.finish()

    # -- stimulus helpers ------------------------------------------------------

    async def wait_line(self, obs: SepRomObserver, marker: str, after: int = -1) -> int:
        while True:
            t = next((t for t, line in obs.console if marker in line and t > after), None)
            if t is not None:
                return t
            await RisingEdge(cocotb.top.clk_i)

    async def wait_hit(self, obs: LedgerObserver, pc: int, count: int = 1) -> Retire:
        while len(obs.at(pc)) < count:
            await RisingEdge(cocotb.top.clk_i)
        return obs.at(pc)[count - 1]

    async def patch(self, edits: dict[int, int]) -> None:
        """Replace ROM instructions, one parity-valid hook pulse per 64-bit ROM word."""
        words: dict[int, int] = {}
        for pc, new in edits.items():
            off = pc - ROM_BASE
            words[off // 8] = words.get(off // 8, 0) ^ (
                (self.img.insn(pc) ^ new) << (32 * (off // 4 % 2))
            )
            self.chk.info(
                "ROM-PATCH",
                pc=f"0x{pc:08x}",
                fn=self.img.owner(pc),
                old=f"0x{self.img.insn(pc):08x}",
                new=f"0x{new:08x}",
            )
        for index, mask in sorted(words.items()):
            await rom_flip(cocotb.top, index, rom_parity_keeping_mask(mask))

    async def dccm_flip(self, addr: int, data_mask: int) -> tuple[int, int]:
        """Flip data bits of a DCCM word with a consistent ECC; returns (before, after)."""
        before = dccm_stored(addr)
        await tcm_flip(cocotb.top, addr, ecc_consistent_mask(data_mask))
        after = dccm_stored(addr)
        self.chk.info(
            "DCCM-FLIP",
            addr=f"0x{addr:08x}",
            before=f"0x{before:010x}",
            after=f"0x{after:010x}",
        )
        return before, after

    # -- grading helpers -------------------------------------------------------

    def retired_as(self, obs: LedgerObserver, pc: int, word: int) -> list[Retire]:
        return [r for r in obs.at(pc) if r.insn == word and not (r.exc or r.interrupt)]

    def stamp_stores(self, gate: str) -> tuple[int, int]:
        """PCs of the gate_ok and gate_inv stores of one gate's stamp."""
        name = f"gate_stamp_{gate}"
        ok = self.img.stores_to(name, self.img.syms["g_gate_ok"])
        inv = self.img.stores_to(name, self.img.syms["g_gate_inv"])
        assert len(ok) == 1 and len(inv) == 1, f"{name}: gate_ok stores {ok}, gate_inv stores {inv}"
        return ok[0], inv[0]

    def stamps_retired(self, obs: LedgerObserver, gate: str, since: int = -1) -> bool:
        ok, inv = self.stamp_stores(gate)
        return any(r.t_ps > since for r in obs.at(ok)) and any(r.t_ps > since for r in obs.at(inv))

    def last_reset_t(self, obs: LedgerObserver) -> int:
        lo, _ = self.img.func("gate_ledger_reset")
        hits = obs.at(lo)
        return hits[-1].t_ps if hits else -1

    def ledger_readback(self) -> tuple[int, int]:
        return dccm_word(self.img.syms["g_gate_ok"]), dccm_word(self.img.syms["g_gate_inv"])

    def check_hits(self, obs: LedgerObserver) -> list[str]:
        """Check entries retired, in order."""
        entries = {self.img.syms[n]: n for n in self.checks}
        return [entries[r.pc] for r in obs.hits if r.pc in entries]

    def halt_site(self, obs: LedgerObserver) -> tuple[str, int | None, str, str]:
        """(kind, branch pc, iteration, last check run) of the compare whose failure call retired.

        kind is eval, counter, tally, token, caller or none; iteration names the check of the
        last table call before the halt.
        """
        img = self.img
        if not img.has("rom_handoff_selfcheck"):
            return "none", None, "", ""
        m = selfcheck_map(img)
        h = handoff_map(img)
        fail_lo, _ = img.func(fail_fn(img))
        entry = next((r for r in obs.hits if r.pc == fail_lo), None)
        if entry is None:
            return "none", None, "", ""
        sc_lo, sc_hi = img.func("rom_handoff_selfcheck")
        halt_calls = {m.fail_block, m.fail_block + 4}
        if h.fail_block is not None:
            halt_calls |= {h.fail_block, h.fail_block + 4}
        before = [r for r in obs.hits if r.t_ps < entry.t_ps]
        branch = next(
            (
                r
                for r in reversed(before)
                if r.pc not in halt_calls and (sc_lo <= r.pc < sc_hi or r.pc == h.compare)
            ),
            None,
        )
        start = max((r.t_ps for r in before if r.pc == sc_lo), default=-1)
        evals = [r for r in before if r.pc == m.eval_call and r.t_ps > start]
        iteration = self.checks[len(evals) - 1] if 0 < len(evals) <= len(self.checks) else ""
        check_pcs = {n: img.func_pcs(n) for n in self.checks}
        last_check = next(
            (n for r in reversed(before) for n, pcs in check_pcs.items() if r.pc in pcs), ""
        )
        if branch is None:
            return "none", None, iteration, last_check
        kinds = {
            m.eval_branch: "eval",
            m.counter_branch: "counter",
            m.token_branch: "token",
            h.compare: "caller",
            **{p: "tally" for p in m.tally_branches},
        }
        kind = kinds.get(branch.pc, f"other:{img.owner(branch.pc)}")
        return kind, branch.pc, iteration, last_check

    def grade_halt(
        self, obs: LedgerObserver, chk, *, kind: str, check: str = "", last: str | None = None
    ) -> None:
        """The halt contract shared by every 0xF004 leaf.

        check names the iteration the halt falls in; last names the check that ran last, the
        same check unless the leaf moved execution into another one.
        """
        halt_t = obs.status_t(STATUS_HALT_F004)
        chk.ok(
            "HALT-F004",
            halt_t is not None and obs.verdict_pass() is False,
            status_f004_ps=halt_t if halt_t is not None else -1,
            verdict_pass=obs.verdict_pass(),
            last_status=f"0x{obs.statuses()[-1]:08x}" if obs.status else "none",
        )
        words = obs.statuses()
        chk.ok(
            "NO-STARTING-BL1",
            halt_t is not None
            and STATUS_STARTING_BL1 not in words
            and STATUS_EXEC_IMAGE not in words,
            status_records=len(words),
        )
        self.grade_no_release(obs, chk)
        fail_entry = self.img.syms.get("rom_err_fail_ext")
        halted = [r for r in obs.hits if r.pc == fail_entry]
        chk.ctrl("HALT-PATH-RETIRED", bool(halted), rom_err_fail_ext_hits=len(halted))
        chk.ok(
            "NO-BL1-FETCH",
            bool(halted) and not obs.outside_window and obs.post_mret is None and not obs.pre_mret,
            outside_rom=[f"0x{r.pc:08x}" for r in obs.outside_window[:4]],
            mret_retired=bool(obs.pre_mret),
        )
        got_kind, branch, iteration, last_check = self.halt_site(obs)
        want_last = check if last is None else last
        chk.ok(
            "HALT-SITE",
            got_kind == kind
            and (not check or iteration == check)
            and (not want_last or last_check == want_last),
            kind=got_kind,
            want_kind=kind,
            branch=f"0x{branch:08x}" if branch is not None else "none",
            iteration=iteration or "none",
            want_iteration=check or "any",
            last_check=last_check or "none",
            want_last=want_last or "any",
        )

    def grade_no_release(self, obs: LedgerObserver, chk) -> None:
        """No PMP write after the cold rule set, so BL1's region never became executable."""
        prestart = obs.status_t(STATUS_PRESTART_DONE)
        pmp = obs.csr_writes(CSR_PMPCFG0, PMP_CSR_LAST)
        cold = [r for r in pmp if prestart is not None and r.t_ps < prestart]
        late = [r for r in pmp if prestart is None or r.t_ps >= prestart]
        chk.ctrl("PMP-RECORD-LIVE", bool(cold), cold_pmp_writes=len(cold))
        chk.ok(
            "NO-BL1-PMP-WRITE",
            prestart is not None and not late,
            late=[f"0x{r.pc:08x}:0x{decode_csr(r.insn).csr:03x}" for r in late],
        )

    def grade_trap(
        self, obs: LedgerObserver, chk, *, cause: int, pc: int | None, last_of_run: bool = False
    ) -> Retire | None:
        """A trap: one trap with this cause at pc, the handler's report, ERROR status and FAIL.

        rom.adoc: "Both backstops halt through the trap handler under SEP-ROM-CPU-070, not with
        `0xF004`." SEP-ROM-CPU-070: "Any trap taken during ROM execution is fatal: the trap
        vector shall ... report them through the debug console, encode an `ERROR` status into
        `cold_scratch[1]` and the FAIL verdict (`0xDEADBEEF`) into `cold_scratch[0]`". The
        handler prints TRAP H0, MC= (mcause) and PC= (mepc). CHK-TRAP-ERROR-STATUS: after the
        trap and before the FAIL verdict, cold_scratch[1] changes to the ERROR status
        SEP_MSG_GENERAL_EXCEPTION, written by a store that retired after the trap, and that
        status is the last cold_scratch[1] word before the verdict or, with last_of_run, the last
        word the run records; a run that stops at the verdict records none of the handler's later
        writes.
        """
        trap = obs.traps[0] if obs.traps else None
        chk.ok(
            "TRAP",
            trap is not None
            and len(obs.traps) == 1
            and trap.exc
            and not trap.interrupt
            and trap.ecause == cause
            and trap.pc == pc,
            traps=[f"0x{r.pc:08x}:cause={r.ecause}:exc={int(r.exc)}" for r in obs.traps[:4]],
            want_pc=f"0x{pc:08x}" if pc is not None else "none",
            want_cause=cause,
        )
        lines = [line.strip().lower() for t, line in obs.console if trap and t >= trap.t_ps]
        want = (
            ["trap h0", f"mc=0x{cause:08x}", f"pc=0x{trap.pc:08x}"] if trap is not None else ["?"]
        )
        chk.ok(
            "TRAP-HANDLER-REPORT",
            all(w in lines for w in want),
            want=want,
            handler_lines=lines[:6],
        )
        t_trap = trap.t_ps if trap is not None else None
        t_fail = next(
            (t for t, v in obs.verdict if t_trap is not None and t > t_trap and v == VERDICT_FAIL),
            None,
        )
        t_status = next(
            (
                t
                for t, w in obs.status
                if t_trap is not None and t > t_trap and w == STATUS_TRAP_ERROR
            ),
            None,
        )
        store = obs.last_store(SCRATCH_STATUS, t_status) if t_status is not None else None
        graded = [w for t, w in obs.status if last_of_run or (t_fail is not None and t < t_fail)]
        last = graded[-1] if graded else None
        chk.ok(
            "TRAP-ERROR-STATUS",
            t_status is not None
            and t_fail is not None
            and t_status < t_fail
            and store is not None
            and store.t_ps > t_trap
            and last == STATUS_TRAP_ERROR,
            want=f"0x{STATUS_TRAP_ERROR:08x}",
            status_ps=t_status if t_status is not None else -1,
            fail_verdict_ps=t_fail if t_fail is not None else -1,
            store_pc=f"0x{store.pc:08x}" if store is not None else "none",
            store_ps=store.t_ps if store is not None else -1,
            last_status=f"0x{last:08x}" if last is not None else "none",
            last_of="run" if last_of_run else "before verdict",
        )
        chk.ok(
            "TRAP-FAIL-VERDICT",
            obs.verdict_pass() is False and STATUS_HALT_F004 not in obs.statuses(),
            verdict_pass=obs.verdict_pass(),
            status_f004=STATUS_HALT_F004 in obs.statuses(),
        )
        return trap
