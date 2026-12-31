# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The boot ROM byte parity refuses a corrupted word to the CPU load and fetch paths.

Each boot ROM word holds 64 data bits and one odd parity bit per data byte in bits
71:64. The SEP checks every byte of each word it reads; a failing word answers the
read with SLVERR and pulses ``boot_rom_parity_err`` of ``sep_ras_o``
(``doc/integrator/src/smu-sep.adoc``, lines 122-128; ``hw/ip/memory_interface/README.adoc``,
Parity). The CPU reports a load bus error as an NMI with ``mcause`` 0xF000_0001 and an
instruction fetch error as an instruction access fault (``hw/sys/sep/doc/cpu.adoc``,
lines 73-76). The VeeR EL2 PRM that ``cpu.adoc`` names, at tt-Cores-VeeR-EL2@bff442536,
gives the other values: ``mdseac`` holds the target address of the load
(``docs/source/memory-map.md``, "D-Bus First Error Address Capture Register",
lines 766-774), a fetch bus error is a precise instruction access fault
(``memory-map.md``, lines 276-283) and its ``mcause`` is 1
(``docs/source/physical-memory-protection.md``, "Exceptions", lines 99-107).

The bench builds a seeded ROM image (``env/sep_rom_image``) whose boot stub jumps to a
routine in the SEP SRAM, generated with ``env/sep_rv32_asm`` and staged through the
backdoor. Twelve drawn words take part: a clean word, a data-flip word, a parity-flip
word, a fetch word that holds ``addi a0, x0, K`` and ``ret``, and one lane word per
byte lane. The routine runs one
leg per release flag that the bench sets, records each value to the outbound mailbox
(PR-OUT, ``env/sep_mbx_words``), spins so that an imprecise NMI lands inside the leg,
and records the trap and NMI counts at the end of the leg. Between leg 0 and leg 1 the
bench flips two data bits of the data-flip word, in two bytes of one 32-bit half (two
failing bytes in one word), one parity bit of the parity-flip word, one data bit of the
fetch word, and in lane word ``i`` either one data bit of byte ``i``
or parity bit ``i``, with the ROM bit-flip hook (``rom_flip``).

Checks (``boot_rom_parity_err`` is read on ``sep_ras_probe_o`` from before the
``rst_ni`` release):
  CHK-ROM-PAR-CLEAN : leg 0, two 32-bit loads of the clean word return its image
                      data; their PR-LSU-ROM R beats are OKAY; no NMI, no trap and
                      no ``boot_rom_parity_err`` rise in the leg.
  CHK-ROM-PAR-DATA  : leg 1, a 32-bit load of the half of the data-flip word that does
                      not hold the two flipped bytes, so the error shows the whole word is
                      checked: one PR-ROM request at the word, its PR-LSU-ROM R beat
                      is SLVERR, one NMI with ``mcause`` 0xF000_0001 and ``mdseac`` at
                      the load address, no trap, and ``boot_rom_parity_err`` rises
                      once for one clock. A check that cancels an even count of
                      failing bytes answers OKAY.
  CHK-ROM-PAR-PARITY: leg 2, the same for the parity-flip word.
  CHK-ROM-PAR-FETCH : leg 3, a call to the fetch word: one trap with ``mcause`` 1 and
                      ``mepc`` at the word, ``a0`` keeps 0 (``addi`` never retires), no
                      NMI, a PR-IFU R beat with SLVERR, and ``boot_rom_parity_err``
                      rises once, for one clock, per PR-ROM request at the word.
  CHK-ROM-PAR-LANES : leg 4, a 32-bit load of each lane word in lane order, each at the
                      half that does not hold the flipped byte and each followed by a
                      wait for its NMI, then a load of the clean word: one PR-ROM
                      request at each lane word, PR-LSU-ROM R beats SLVERR for the
                      eight lane words and OKAY for the clean word, eight NMIs with
                      ``mcause`` 0xF000_0001 and ``mdseac`` at the eight load addresses
                      in order, no trap, and eight one-clock rises of
                      ``boot_rom_parity_err``. A check that ignores one byte lane
                      answers OKAY for that lane word.
  CHK-ROM-PAR-IDLE  : over the run, from before the ``rst_ni`` release,
                      ``boot_rom_parity_err`` rises only in legs 1 to 4, and it is high
                      on no ``clk_i`` cycle outside them, so a level that is already
                      high in reset fails.
Controls: CTRL-ROM-PAR-PRE (leg 0 also reads the data-flip and parity-flip words and
calls the fetch word before the flips: image data, ``a0`` = K, no trap or NMI) and
CTRL-ROM-PAR-INJECT (after the flips, each flipped macro word reads its image word with
its parity bits XOR the flip mask). A missing control fails the leaf.

The trap handler logs ``mcause``, ``mepc`` and ``mtval``; after an instruction access
fault it returns to ``ra``, otherwise past the trapping instruction. The NMI handler logs
``mcause`` and ``mdseac`` and unlocks ``mdseac``.

The graded window (owner code of this test) is open around legs 1 to 4, so
``sep_ras_cg`` samples the rises of ``boot_rom_parity_err``.

cpu run mode (real core), +skip_fuse_sense; Verilator and VCS.
"""

from __future__ import annotations

import re
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, Timer
from env.sep_bit_watch import SepBitWatch
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_mbx_words import SepMbxWords
from env.sep_mem_backdoor import sram_array, sram_ecc_word, wait_sram_init_done
from env.sep_ras_map import check_tap_width, ras_bit
from env.sep_rom_image import ROM_WORDS, SepRomImage, rom_flip, rom_parity
from env.sep_rv32_asm import (
    A0,
    A1,
    CSR_MCAUSE,
    CSR_MDEAU,
    CSR_MDSEAC,
    CSR_MEPC,
    CSR_MTVAL,
    CSR_MTVEC,
    FENCE,
    GP,
    MRET,
    RA,
    S0,
    S10,
    S11,
    T0,
    T1,
    T2,
    T5,
    T6,
    ZERO,
    Asm,
    addi,
    csrr,
    csrw,
    jalr,
    li,
    lw,
    sw,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym

TEST = "sep_boot_rom_parity_test"

ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
TOP_WORD = ROM_WORDS - 1

_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
_OUTF = RegBlock("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_")
NMI_VEC_ADDR = _CPU_CTRL.addr("SEP_NMI_VEC")
MBX = _CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR") & _CPU_CTRL.mask("SMU_GLOBAL_BASE_ADDR")
FILTER_CFG_OPEN = (
    _OUTF.field_mask("FILTER_CONFIG", "read_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "write_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "entry_enabled")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_ns")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_burst")
    | (_OUTF.reset("FILTER_CONFIG") & _OUTF.field_mask("FILTER_CONFIG", "data_bus_width"))
)

# Mailbox record offsets, one 8-byte slot each.
OFF_FAIL = 0x18
OFF_MRAC = 0x20
OFF_BEGIN = 0x28
OFF_END = 0x30
OFF_TCNT = 0x38
OFF_NCNT = 0x40
OFF_V0 = 0x48  # clean word, low half
OFF_V1 = 0x50  # clean word, high half
OFF_PRE_D = 0x58  # data-flip word before the flip, low half
OFF_PRE_P = 0x60  # parity-flip word before the flip, low half
OFF_PRE_F = 0x68  # a0 after the call of the fetch word before the flip
OFF_LV = 0x70  # value of the corrupted load
OFF_FA0 = 0x78  # a0 after the call of the corrupted fetch word
OFF_TRAP = 0x80
OFF_TRAP_EPC = 0x88
OFF_TRAP_TVAL = 0x90
OFF_NMI = 0x98
OFF_NMI_ADDR = 0xA0
FAIL_FLAG = 1

FW_BASE = SRAM_BASE
FLAGS = SRAM_BASE + 0xC000  # release flag of leg k at FLAGS + 8 * k
LEGS = ("CLEAN", "DATA", "PARITY", "FETCH", "LANES")
LANES = 8  # byte lanes of a ROM word, one parity bit each
FETCH_K = 0x2A5
NMI_LOAD = 0xF000_0001
MCAUSE_INSN_ACCESS = 1
SLVERR = 2

CRT0 = Path(__file__).resolve().parents[3] / "fw" / "startup" / "crt0.s"


def _crt0_mrac(path: Path) -> tuple[int, int]:
    """(CSR number, value) of the first ``li t0, V`` / ``csrw C, t0`` pair of ``_start``."""
    text = path.read_text()
    equ = {m[1]: int(m[2], 0) for m in re.finditer(r"^\s*\.equ\s+(\w+)\s*,\s*(\w+)", text, re.M)}
    body = text.split("_start:", 1)[1]
    m = re.search(r"^\s*li\s+t0\s*,\s*(\w+)\s*\n\s*csrw\s+(\w+)\s*,\s*t0\b", body, re.M)
    if m is None:
        raise RuntimeError(f"{path}: no li t0 / csrw t0 pair in _start")
    csr = equ.get(m[2])
    return (int(m[2], 0) if csr is None else csr), int(m[1], 0)


# VeeR EL2 mrac as fw/startup/crt0.s writes it: the boot ROM is a side-effect region,
# so each load is its own bus read.
CSR_MRAC, MRAC_SEP = _crt0_mrac(CRT0)

# Environment choices (logged).
BOOT_BOUND = 200_000  # clk_i cycles from the reset release to the mrac record
LEG_BOUND = 100_000  # clk_i cycles from a release flag to the end record of its leg
LANES_BOUND = LEG_BOUND * (LANES + 1)  # leg 4 makes LANES + 1 loads
FLAG_POLL = 100_000  # firmware poll iterations for a release flag
NMI_SPIN = 256  # firmware loop iterations after the leg access, for the NMI to land
SETTLE = 16  # clk_i cycles after the end record before a leg is graded


class _Plan:
    def __init__(self, rng: SepSeededRng) -> None:
        stub = li(T0, FW_BASE) + [jalr(ZERO, T0, 0)]
        self.img = SepRomImage(stub=stub)
        self.img.randomize(rng, first=16, last=TOP_WORD)
        words: list[int] = []
        while len(words) < 4:
            w = 16 + rng.randrange(TOP_WORD - 16)
            if all(abs(w - x) > 1 for x in words):
                words.append(w)
        self.w_clean, self.w_data, self.w_par, self.w_fetch = words
        self.img.place_insns(8 * self.w_fetch, [addi(A0, ZERO, FETCH_K), jalr(ZERO, RA, 0)])
        # Parity bits 0 and 4 are equal in the stub and fetch words, so the clean word
        # separates them; with it, each pair of parity bits differs in a word the CPU
        # reads before the flips.
        clean = self.img.word(self.w_clean)
        parity = rom_parity(clean)
        if parity & 1 == parity >> 4 & 1:
            self.img.set_word(self.w_clean, clean ^ 1)
        read = [rom_parity(self.img.word(w)) for w in (0, 1, self.w_fetch, self.w_clean)]
        same = [
            (i, j)
            for i in range(LANES)
            for j in range(i + 1, LANES)
            if all(p >> i & 1 == p >> j & 1 for p in read)
        ]
        if same:
            raise RuntimeError(f"parity bit pairs {same} are equal in every clean word read")
        half, lane0 = 32 * rng.randrange(2), rng.randrange(4)
        lane1 = (lane0 + 1 + rng.randrange(3)) % 4
        self.flips = {
            self.w_data: sum(1 << (half + 8 * n + rng.randrange(8)) for n in (lane0, lane1)),
            self.w_par: 1 << (64 + rng.randrange(8)),
            self.w_fetch: 1 << rng.randrange(64),
        }
        while len(words) < 4 + LANES:
            w = 16 + rng.randrange(TOP_WORD - 16)
            if all(abs(w - x) > 1 for x in words):
                words.append(w)
        self.w_lanes = words[4:]
        for lane, w in enumerate(self.w_lanes):
            bit = 64 + lane if rng.randrange(2) else 8 * lane + rng.randrange(8)
            self.flips[w] = 1 << bit

    def addr(self, word: int) -> int:
        return ROM_BASE + 8 * word

    def load_addr(self, word: int) -> int:
        """Address of the 32-bit half of ``word`` that holds no flipped byte."""
        bit = self.flips[word].bit_length() - 1
        byte = bit // 8 if bit < 64 else bit - 64
        return self.addr(word) + (4 if byte < 4 else 0)


def _mark(a: Asm, off: int, val_reg: int = ZERO) -> None:
    a.op(FENCE, sw(val_reg, GP, off), FENCE)


def build_code(p: _Plan) -> Asm:
    a = Asm(FW_BASE)
    a.li(T0, MRAC_SEP).op(csrw(CSR_MRAC, T0))
    a.li(GP, MBX)
    for reg, val in (
        ("START_ADDR", MBX),
        ("END_ADDR", MBX + 0x1FF),
        ("FILTER_CONFIG", FILTER_CFG_OPEN),
    ):
        a.li(T1, _OUTF.addr(reg)).li(T2, val & 0xFFFF_FFFF).op(sw(T2, T1, 0))
        a.li(T2, val >> 32).op(sw(T2, T1, 4))
    a.li(T1, NMI_VEC_ADDR).la(T2, "nmi").op(sw(T2, T1, 0))
    a.la(T0, "trap").op(csrw(CSR_MTVEC, T0), addi(S11, ZERO, 0), addi(S10, ZERO, 0), FENCE)
    a.op(csrr(T0, CSR_MRAC), sw(T0, GP, OFF_MRAC), FENCE)
    for k, leg in enumerate(LEGS):
        a.li(T0, FLAGS + 8 * k).li(T1, FLAG_POLL)
        a.label(f"poll{k}").op(lw(T2, T0, 0)).br("bne", T2, ZERO, f"go{k}")
        a.op(addi(T1, T1, -1)).br("bne", T1, ZERO, f"poll{k}")
        a.li(T0, FAIL_FLAG).op(sw(T0, GP, OFF_FAIL), FENCE).j("halt")
        a.label(f"go{k}").li(T0, k)
        _mark(a, OFF_BEGIN, T0)
        if leg == "CLEAN":
            a.li(S0, p.addr(p.w_clean)).op(lw(A0, S0, 0), FENCE, lw(A1, S0, 4), FENCE)
            a.op(sw(A0, GP, OFF_V0), sw(A1, GP, OFF_V1), FENCE)
            for w, off in ((p.w_data, OFF_PRE_D), (p.w_par, OFF_PRE_P)):
                a.li(S0, p.addr(w)).op(lw(A0, S0, 0), FENCE, sw(A0, GP, off), FENCE)
            a.li(S0, p.addr(p.w_fetch)).op(addi(A0, ZERO, 0), jalr(RA, S0, 0))
            a.op(sw(A0, GP, OFF_PRE_F), FENCE)
        elif leg in ("DATA", "PARITY"):
            w = p.w_data if leg == "DATA" else p.w_par
            a.li(S0, p.load_addr(w)).op(
                lw(A0, S0, 0), FENCE, addi(T0, A0, 0), sw(T0, GP, OFF_LV), FENCE
            )
        elif leg == "FETCH":
            a.li(S0, p.addr(p.w_fetch)).op(addi(A0, ZERO, 0), jalr(RA, S0, 0))
            a.op(sw(A0, GP, OFF_FA0), FENCE)
        else:
            for lane, w in enumerate(p.w_lanes):
                a.li(S0, p.load_addr(w)).op(lw(A0, S0, 0), FENCE).li(T1, NMI_SPIN)
                a.label(f"lane{lane}").op(addi(T1, T1, -1)).br("bne", T1, ZERO, f"lane{lane}")
            a.li(S0, p.addr(p.w_clean)).op(lw(A0, S0, 0), FENCE)
        a.li(T1, NMI_SPIN)
        a.label(f"spin{k}").op(addi(T1, T1, -1)).br("bne", T1, ZERO, f"spin{k}")
        a.op(FENCE, sw(S11, GP, OFF_TCNT), sw(S10, GP, OFF_NCNT), FENCE)
        a.li(T0, k)
        _mark(a, OFF_END, T0)
    a.label("halt").j("halt")
    # Trap handler: log, count; an instruction access fault returns to ra.
    a.align(64).label("trap")
    a.op(csrr(T6, CSR_MCAUSE), sw(T6, GP, OFF_TRAP), csrr(T5, CSR_MEPC), sw(T5, GP, OFF_TRAP_EPC))
    a.op(csrr(T5, CSR_MTVAL), sw(T5, GP, OFF_TRAP_TVAL), addi(S11, S11, 1), addi(T5, ZERO, 1))
    a.br("bne", T6, T5, "trap_next").op(csrw(CSR_MEPC, RA)).j("trap_ret")
    a.label("trap_next").op(csrr(T6, CSR_MEPC), addi(T6, T6, 4), csrw(CSR_MEPC, T6))
    a.label("trap_ret").op(FENCE, MRET)
    # NMI handler: log mcause and the D-bus error address, unlock it, return.
    a.align(64).label("nmi")
    a.op(csrr(T6, CSR_MCAUSE), sw(T6, GP, OFF_NMI), csrr(T6, CSR_MDSEAC))
    a.op(sw(T6, GP, OFF_NMI_ADDR), addi(S10, S10, 1), csrw(CSR_MDEAU, ZERO), FENCE, MRET)
    if FW_BASE + a.nbytes > FLAGS:
        raise RuntimeError(f"the generated code ({a.nbytes} bytes) overlaps the release flags")
    return a


@pyuvm.test()
class sep_boot_rom_parity_test(sep_base_test):
    """Boot ROM parity: clean reads, data and parity flips on a load, a corrupted fetch."""

    build_env = False
    required_evidence = tuple(f"CHK-ROM-PAR-{x}" for x in (*LEGS, "IDLE"))

    def _grade(self, chk: str, ok: bool, text: str) -> None:
        if ok:
            self.logger.info("%s PASS: seed=%d %s", chk, self.seed, text)
            self.n_checks += 1
        else:
            self.logger.error("%s FAIL: seed=%d %s", chk, self.seed, text)
            self.failures.append(f"{chk}: {text}")

    def _ctrl(self, name: str, ok: bool, text: str) -> None:
        if not ok:
            msg = f"CTRL-MISSING {name}: seed={self.seed} {text}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("%s seen: seed=%d %s", name, self.seed, text)

    async def _tap_default(self) -> None:
        """Reset the core TAP so the reset-vector TDR holds its default, the ROM base."""
        dut = cocotb.top
        for pin, val in (("jtag_tck_i", 0), ("jtag_tms_i", 1), ("jtag_tdi_i", 0)):
            self._set_pin(dut, pin, val)
        self._set_pin(dut, "jtag_trst_n_i", 1)
        self._set_pin(dut, "jtag_bench_own_i", 1)
        await Timer(1, units="ns")
        self._set_pin(dut, "jtag_trst_n_i", 0)
        await Timer(1, units="ns")

    def _stage_rom(self) -> None:
        rom = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        for i in range(ROM_WORDS):
            rom[i].value = self.plan.img.stored(i)

    async def _stage_sram(self, code: Asm) -> None:
        await wait_sram_init_done()
        image = code.to_bytes() + bytes(-code.nbytes % 8)
        sram = sram_array()
        for i in range(0, len(image), 8):
            sram[(FW_BASE - SRAM_BASE + i) // 8].value = sram_ecc_word(
                int.from_bytes(image[i : i + 8], "little")
            )
        for k in range(len(LEGS)):
            sram[(FLAGS - SRAM_BASE) // 8 + k].value = sram_ecc_word(0)

    async def _release(self, k: int) -> None:
        await RisingEdge(cocotb.top.clk_i)
        sram_array()[(FLAGS - SRAM_BASE) // 8 + k].value = sram_ecc_word(1)

    async def _leg(self, k: int) -> dict:
        """Release leg ``k``, wait for its end record and return what it left."""
        marks = {
            "ras": self.ras.mark(),
            "rom": self.rom.mark(),
            "lsu": self.lsu_rom.mark(),
            "ifu": self.ifu.mark(),
            "mbx": self.mbx.mark(),
        }
        await self._release(k)
        bound = LANES_BOUND if LEGS[k] == "LANES" else LEG_BOUND
        end = await self.mbx.wait(
            OFF_END, bound, after=marks["mbx"], val=k, what=f"leg {LEGS[k]} end"
        )
        fail = self.mbx.find(OFF_FAIL, after=marks["mbx"])
        if fail is not None:
            raise AssertionError(f"leg {LEGS[k]}: the routine recorded FAIL {fail.val}")
        await ClockCycles(cocotb.top.clk_i, SETTLE)
        await ReadOnly()
        recs = self.mbx.since(marks["mbx"])
        last = {r.off: r.val for r in recs if r.seq <= end.seq}
        leg = {
            "recs": last,
            "nmi": [r.val for r in recs if r.seq <= end.seq and r.off == OFF_NMI],
            "nmi_addrs": [r.val for r in recs if r.seq <= end.seq and r.off == OFF_NMI_ADDR],
            "tcnt": last[OFF_TCNT],
            "ncnt": last[OFF_NCNT],
            "rises": self.ras.rises_since(marks["ras"]),
            "high": self.ras.high_clocks_since(marks["ras"]),
            "rom_words": [
                None if b.addr is None else b.addr >> 3 for b in self.rom.since(marks["rom"], "req")
            ],
            "lsu_r": [b.resp for b in self.lsu_rom.since(marks["lsu"], "r")],
            "ifu_r": [b.resp for b in self.ifu.since(marks["ifu"], "r")],
        }
        await RisingEdge(cocotb.top.clk_i)
        return leg

    def _inject(self) -> None:
        rom = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        p = self.plan
        bad = []
        for w, m in p.flips.items():
            got = self.rd(rom[w])
            if got != p.img.stored(w) ^ m:
                bad.append(f"word={w} got=0x{got:018x} want=0x{p.img.stored(w) ^ m:018x}")
        text = " ".join(f"word={w}/mask=0x{m:018x}" for w, m in p.flips.items())
        self._ctrl("CTRL-ROM-PAR-INJECT", not bad, text + ("" if not bad else " " + "; ".join(bad)))

    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        self.failures: list[str] = []
        self.n_checks = 0
        p = self.plan = _Plan(SepSeededRng(self.seed))
        code = build_code(p)
        self.logger.info(
            "DRAW clean=%d data=%d/0x%018x parity=%d/0x%018x fetch=%d/0x%018x code=%d bytes",
            p.w_clean,
            p.w_data,
            p.flips[p.w_data],
            p.w_par,
            p.flips[p.w_par],
            p.w_fetch,
            p.flips[p.w_fetch],
            code.nbytes,
        )
        self.logger.info(
            "DRAW lanes=%s",
            " ".join(f"{i}:{w}/0x{p.flips[w]:018x}" for i, w in enumerate(p.w_lanes)),
        )
        self.logger.info(
            "ENV boot_bound=%d leg_bound=%d lanes_bound=%d flag_poll=%d nmi_spin=%d settle=%d",
            BOOT_BOUND,
            LEG_BOUND,
            LANES_BOUND,
            FLAG_POLL,
            NMI_SPIN,
            SETTLE,
        )
        dut = cocotb.top
        self.out = SepFabricTap("PR-OUT")
        self.rom = SepFabricTap("PR-ROM")
        self.lsu_rom = SepFabricTap("PR-LSU-ROM")
        self.ifu = SepFabricTap("PR-IFU")
        self.taps = (self.out, self.rom, self.lsu_rom, self.ifu)
        self.mbx = SepMbxWords(self.out, MBX)
        check_tap_width(dut.sep_ras_probe_o)
        self.ras = SepBitWatch(
            dut.sep_ras_probe_o,
            {"boot_rom_parity_err": ras_bit("boot_rom_parity_err")},
            name="sep_ras_probe_o",
        )

        async def _pre_reset() -> None:
            await self._tap_default()
            self._stage_rom()
            for t in self.taps:
                t.start()
            self.ras.start()
            self.run_mark = self.ras.mark()

        await self.bring_up_cpu_boot(0, pre_reset_hook=_pre_reset)
        await self._stage_sram(code)
        try:
            await self._legs()
        finally:
            close_graded_window(self.logger)
            for t in self.taps:
                await t.stop()
            await self.ras.stop()
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.seed, self.n_checks)

    async def _legs(self) -> None:
        p = self.plan
        mrac = await self.mbx.wait(OFF_MRAC, BOOT_BOUND, what="mrac record")
        self._ctrl(
            "CTRL-ROM-PAR-MRAC",
            mrac.val == MRAC_SEP,
            f"csr=0x{CSR_MRAC:03x} readback=0x{mrac.val:08x} crt0=0x{MRAC_SEP:08x}",
        )
        clean = await self._leg(0)
        r = clean["recs"]
        img = p.img
        pre_ok = (
            r.get(OFF_PRE_D) == img.word(p.w_data) & 0xFFFF_FFFF
            and r.get(OFF_PRE_P) == img.word(p.w_par) & 0xFFFF_FFFF
            and r.get(OFF_PRE_F) == FETCH_K
        )
        self._ctrl(
            "CTRL-ROM-PAR-PRE",
            pre_ok and clean["tcnt"] == 0 and clean["ncnt"] == 0,
            f"data_word=0x{r.get(OFF_PRE_D, 0):08x}/0x{img.word(p.w_data) & 0xFFFF_FFFF:08x} "
            f"parity_word=0x{r.get(OFF_PRE_P, 0):08x}/0x{img.word(p.w_par) & 0xFFFF_FFFF:08x} "
            f"fetch_a0=0x{r.get(OFF_PRE_F, 0):x}/0x{FETCH_K:x} "
            f"traps={clean['tcnt']} nmis={clean['ncnt']}",
        )
        want = img.word(p.w_clean)
        got = r.get(OFF_V0, 0) | (r.get(OFF_V1, 0) << 32)
        rom_clean = [w for w in clean["rom_words"] if w == p.w_clean]
        self._grade(
            "CHK-ROM-PAR-CLEAN",
            got == want
            and clean["lsu_r"]
            and all(c == 0 for c in clean["lsu_r"])
            and clean["rises"] == 0
            and len(rom_clean) == 2
            and clean["tcnt"] == 0
            and clean["ncnt"] == 0,
            f"word={p.w_clean} data=0x{got:016x} want=0x{want:016x} "
            f"parity=0x{rom_parity(want):02x} "
            f"rom_reqs_at_word={len(rom_clean)} lsu_rom_r={clean['lsu_r']} "
            f"parity_err_rises={clean['rises']} traps={clean['tcnt']} nmis={clean['ncnt']}",
        )
        await RisingEdge(cocotb.top.clk_i)
        for w, m in p.flips.items():
            await rom_flip(cocotb.top, w, m)
        self._inject()
        open_graded_window(TEST, self.logger)
        err_rises = err_high = 0
        ncnt, tcnt = clean["ncnt"], clean["tcnt"]
        for k, leg in enumerate(LEGS[1:], start=1):
            res = await self._leg(k)
            r = res["recs"]
            dn, dt = res["ncnt"] - ncnt, res["tcnt"] - tcnt
            ncnt, tcnt = res["ncnt"], res["tcnt"]
            err_rises += res["rises"]
            err_high += res["high"]
            if leg in ("DATA", "PARITY"):
                w = p.w_data if leg == "DATA" else p.w_par
                at_word = [x for x in res["rom_words"] if x == w]
                nmi_addr = r.get(OFF_NMI_ADDR)
                ok = (
                    len(at_word) == 1
                    and res["lsu_r"] == [SLVERR]
                    and dn == 1
                    and r.get(OFF_NMI) == NMI_LOAD
                    and nmi_addr is not None
                    and nmi_addr == p.load_addr(w)
                    and dt == 0
                    and res["rises"] == 1
                    and res["high"] == 1
                )
                self._grade(
                    f"CHK-ROM-PAR-{leg}",
                    ok,
                    f"word={w} mask=0x{p.flips[w]:018x} rom_reqs_at_word={len(at_word)} "
                    f"lsu_rom_r={res['lsu_r']} nmis={dn} "
                    f"nmi_mcause=0x{r.get(OFF_NMI, 0):08x} want=0x{NMI_LOAD:08x} "
                    f"mdseac=0x{nmi_addr or 0:08x} load_addr=0x{p.load_addr(w):08x} traps={dt} "
                    f"parity_err_rises={res['rises']} parity_err_high={res['high']} "
                    f"loaded=0x{r.get(OFF_LV, 0):08x}",
                )
            elif leg == "FETCH":
                w = p.w_fetch
                at_word = [x for x in res["rom_words"] if x == w]
                ok = (
                    dt == 1
                    and r.get(OFF_TRAP) == MCAUSE_INSN_ACCESS
                    and r.get(OFF_TRAP_EPC) == p.addr(w)
                    and r.get(OFF_FA0) == 0
                    and dn == 0
                    and SLVERR in res["ifu_r"]
                    and len(at_word) >= 1
                    and res["rises"] == len(at_word)
                    and res["high"] == res["rises"]
                )
                self._grade(
                    "CHK-ROM-PAR-FETCH",
                    ok,
                    f"word={w} mask=0x{p.flips[w]:018x} traps={dt} "
                    f"mcause=0x{r.get(OFF_TRAP, 0):x} mepc=0x{r.get(OFF_TRAP_EPC, 0):08x} "
                    f"want_mepc=0x{p.addr(w):08x} mtval=0x{r.get(OFF_TRAP_TVAL, 0):08x} "
                    f"a0=0x{r.get(OFF_FA0, 0):x} nmis={dn} ifu_r={res['ifu_r']} "
                    f"rom_reqs_at_word={len(at_word)} parity_err_rises={res['rises']} "
                    f"parity_err_high={res['high']}",
                )
            else:
                reqs = [res["rom_words"].count(w) for w in p.w_lanes]
                want_addrs = [p.load_addr(w) for w in p.w_lanes]
                ok = (
                    reqs == [1] * LANES
                    and res["lsu_r"] == [SLVERR] * LANES + [0]
                    and dn == LANES
                    and res["nmi"] == [NMI_LOAD] * LANES
                    and res["nmi_addrs"] == want_addrs
                    and dt == 0
                    and res["rises"] == LANES
                    and res["high"] == LANES
                )
                self._grade(
                    "CHK-ROM-PAR-LANES",
                    ok,
                    f"words={p.w_lanes} rom_reqs_at_words={reqs} lsu_rom_r={res['lsu_r']} "
                    f"nmis={dn} nmi_mcause={[hex(x) for x in res['nmi']]} "
                    f"mdseac={[hex(x) for x in res['nmi_addrs']]} "
                    f"load_addrs={[hex(x) for x in want_addrs]} traps={dt} "
                    f"parity_err_rises={res['rises']} parity_err_high={res['high']}",
                )
        close_graded_window(self.logger)
        total = self.ras.rises_since(self.run_mark)
        total_high = self.ras.high_clocks_since(self.run_mark)
        self._grade(
            "CHK-ROM-PAR-IDLE",
            total == err_rises and total_high == err_high and err_high > 0,
            f"parity_err_rises_run={total} in_error_legs={err_rises} outside={total - err_rises} "
            f"parity_err_high_run={total_high} in_error_legs_high={err_high} "
            f"outside_high={total_high - err_high}",
        )
