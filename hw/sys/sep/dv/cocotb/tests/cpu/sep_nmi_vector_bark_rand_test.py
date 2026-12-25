# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A WDT bark jumps to the NMI vector that holds, is not masked by the PIC or mstatus.MIE, and moves no PIC pending bit.

Firmware ``nmi_vector_bark_rand_test`` runs two boots of one image with a cold
reset (``rst_ni``) between them. This test draws the trampoline copy, the free
handler address ``A``, the bark thresholds, the second PIC case (b, c or d),
the pending source, its priority and ``priord`` from the run seed, places the
free handler ``Hk`` at ``A`` in the ICCM image outside the image bytes
(``env/sep_dtcm_param_patch.place_words``), patches the parameter block of each
boot, follows the console live (``env/sep_fw_console``: graded window on
``M G`` / ``M C``) and samples the CPU trace. It grades:

* CHK-NMI-TAKEN (host) each of the two barks of the locked-copy boot enters
  the common handler once through the drawn trampoline copy: the firmware
  entry address and run count, and the first retired PC after the wait loop
  on ``cpu_trace_addr_o``, equal the programmed vector. Bark 1 runs with
  mstatus.MIE 0, bark 2 with mstatus.MIE 1: the firmware reads mstatus back
  before each bark (``CTRL-MIE-AT-BARK``), and the check needs that read equal
  to the value of the leg.
* CHK-NMI-BITE-LOW (host) at the first retired PC after the wait loop of each
  of the two barks, ``wdt_timer_rst_req_o`` is a resolvable 0: the bark that
  enters the handler raises no bite request. A 1, X/Z or no sample fails.
* CHK-NMI-STUB (firmware) the reset-vector bark runs the stub at the
  SEP_NMI_VEC reset value once. CHK-NMI-ENTRY (firmware) each locked-copy bark
  enters the drawn copy once, with the ``CTRL-MIE-AT-BARK`` read equal to the
  value of the leg: the firmware copy of the CHK-NMI-TAKEN compare without the
  trace term. ``INFO-NMI-MPIE`` logs the ``mstatus.MPIE`` value the handler
  reads, not graded, and ``mie_at_bark``, graded by ``CHK-NMI-ENTRY``; no open
  specification question.
* CHK-NMI-VEC-WR (firmware) in the vector-class leg of boot 1, after the
  reset-vector leg and before the lock, with SEP_NMI_VEC_LOCK at its reset
  value 0, SEP_NMI_VEC reads back each drawn value of four classes, written in
  this order: a DCCM address, an address of the CPU tail from the DCCM end to
  the PIC base, the RDL reset value, and an address below the ICCM base or at
  or above the PIC base.
  The bark and bite thresholds are 0xFFFF_FFFF and ``WDOG_COUNT`` starts at 0;
  ``WDOG_CTRL.enable`` is written 1 and 0 at each value. After each enable
  ``WDOG_CTRL`` reads back enable 1, which proves the enable at that value (a
  readback completes the earlier writes,
  ``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/doc/theory_of_operation.md:25-28``;
  a dropped enable sets that bit of ``ctrl_off``). At each value the timer
  stays enabled until ``WDOG_COUNT`` reads above the count held after the
  previous value (a timeout fails the check with the value index; the count
  increments on every AON clock tick while enabled and holds while disabled,
  ``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:52``). The wait
  is bounded by ``WDT_CDC_CLKS`` ``clk_wdt_i`` periods of the register crossing
  (``seq_lib/sep_wdt_aon_seq.py``), counted in core clocks by ``mcycle`` at the
  bench clock ratio (``env/sep_env_cfg.py``), and logged as ``rise_bound``. At
  the last value the timer stays enabled until the count reads 2 or more. After
  each disable ``WDOG_CTRL`` reads back enable 0 and two ``WDOG_COUNT`` reads
  agree. A disable write lands after a crossing to the timer clock
  (``theory_of_operation.md:26``), so a count read can still show ticks taken
  before it landed; the rise is graded, but the enable at each value rests on
  the readback. Then
  ``INTR_STATE.wdog_timer_bark`` reads 0 and no NMI handler ran in the leg (bark
  only when the count is at least the threshold, ``README.md:55``). A
  timer that barks below the threshold fails the leaf. The
  leg fills ``cp_vec_class`` (DCCM, CPU tail, reset value, other) and
  ``cp_order_at_enable[written_lock_clear]``.
* CHK-NMI-NOPIC (firmware) each of the eight meip words read in the NMI
  handler equals the same word read before the bark. Source 13 (WDT alert) is
  graded: the bark goes to the NMI pin, not to that source
  (``hw/sys/sep/doc/interrupts.adoc:97-99``). Only the entropy pool low and
  fill stall sources (37, 38), which move on their own while the EDN fills the
  pool, are masked; their bits before and after print on
  ``INFO-NMI-PIC-MOVING``. In case a and in drawn cases b and c, the meip bit
  of the pending source reads 1 before the bark (precondition), and the source
  delivers once after its gate opens.
* CHK-BARK-VEC (host) with SEP_NMI_VEC at its RDL reset value the first retired
  PC after the loop is 0xC000_0100 and the stub prints ``M0`` (control leg);
  after the cold reset, with ``A`` programmed and locked, it is ``A``, ``Hk``
  prints ``Mk`` and ``M0`` does not appear.
* CHK-NMI-IN-EXT (firmware) a bark fired while the external handler of the
  pending source waits is taken inside that handler: the source delivers
  once, one NMI enters the locked trampoline copy (firmware entry address
  equals the programmed vector) while the handler waits, the handler flag
  reads 1 at the NMI entry, and no other NMI enters in the leg (``interrupts.adoc``: no
  ``mstatus.MIE`` or PIC setting suppresses the NMI; VeeR EL2 PRM section
  3.16). The return path to the external handler is not graded.

* CHK-NMI-NESTED (host) in the held-bark leg of boot 1 the NMI handler leaves
  the bark asserted for its hold window, then clears it, and the bark NMI is
  taken once: the firmware counts one NMI entry (``fw_entries``), the CPU
  trace retires the vector PC once in the leg (``trace_entries``), no entry
  nests (``nested_mepc`` and ``nested_mcause`` read 0) and the leg does not
  time out (``timeout`` 0). ``nmi_int`` is a low-to-high edge-triggered input
  that must stay low for two full core clocks before the next NMI request
  (VeeR EL2 PRM ``docs/source/memory-map.md:1249-1251`` at the ``veer_el2``
  ``rev`` in ``Bender.yml``); it is the WDT bark
  (``hw/sys/sep/doc/interrupts.adoc:286-287``), which holds until
  ``INTR_STATE`` is cleared (``hw/sys/sep/rtl/sep_pkg.sv``, delegated by
  ``hw/sys/sep/doc/port_table.adoc:131``). ``CTRL-NMI-NESTED`` (fails the
  leaf) counts the clocks with ``wdt_bark_probe_o`` 1 between the handler's
  ``REQ m t=h0`` and ``t=h1`` lines and needs one or more. The check also logs
  the bark level the handler reads and the ``mepc`` and ``mcause`` of the
  first entry, not graded. After the check passes, the test raises the
  ``nmi_during_handler`` bin of ``sep_open_value_leg_cg``.

The sampler holds the owner-324 bark cells of each graded leg; the test raises
the ``pic_fw_pass`` bits of the leg (``RELEASE``) once every firmware check of
that leg passed: ``PIC_FW_PASS_NMI_BARK`` for the bark cells and, in the
external-handler leg, ``PIC_FW_PASS_NMI_IN_EXT`` for ``cp_nmi_in_ext_handler``.
The test writes bit ``PIC_FW_PASS_DROP_324`` at every ``M G`` line and on
every FAIL line; its rise, the next window open of the owner and a reset (the
cold reset between the boots too) drop them, so a cell of a failed leg never
samples on the pass of a later leg. The ``cp_nmi_target`` cells are held from both boots and
sample when the test raises ``PIC_FW_PASS_NMI_TARGET`` once, after every
check of the run passed, CHK-NMI-TAKEN and CHK-BARK-VEC included.

The expected vectors come from the RDL reset (``sep_reg_meta``), the image
layout (the firmware symbol listing) and the drawn ``A``, never from a DUT
read. cpu run mode, ``+skip_fuse_sense``, Verilator and VCS.
"""

from __future__ import annotations

import glob
import math
import os
import shutil
from dataclasses import dataclass
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dtcm_param_patch import parse_hex_cells, patch_param_block, place_words
from env.sep_fcov_gate import (
    PIC_FW_PASS_DROP_324,
    PIC_FW_PASS_NMI_BARK,
    PIC_FW_PASS_NMI_IN_EXT,
    PIC_FW_PASS_NMI_TARGET,
    close_graded_window,
    set_open_value_leg_pass,
    set_pic_fw_pass,
)
from env.sep_fw_console import SepFwConsole
from env.sep_pic_map import meip_self_moving_words, never_value
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import pic
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym
from seq_lib.sep_wdt_aon_seq import WDT_CDC_CLKS

TEST = "sep_nmi_vector_bark_rand_test"
_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "nmi_vector_bark_rand_test")
_ITCM_HEX = os.path.join(_FW_DIR, "nmi_vector_bark_rand_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "nmi_vector_bark_rand_test.dtcm.hex")
_BANNER = "SEP NMI vector bark test"
_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
_ICCM_SIZE = sym("SEP_ICCM_MEM_SIZE")
_DCCM_BASE = sym("SEP_DCCM_MEM_BASE_ADDR")
_DCCM_SIZE = sym("SEP_DCCM_MEM_SIZE")
_PIC_BASE = sym("PIC_REG_MAP_BASE_ADDR")
_MAX_RUN_CYCLES = 8_000_000
_NO_BOOT_CYCLES = 80_000

_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
VEC_RESET = _CPU_CTRL.reset("SEP_NMI_VEC") & _CPU_CTRL.mask("SEP_NMI_VEC")
LOCK_RESET = _CPU_CTRL.reset("SEP_NMI_VEC_LOCK") & _CPU_CTRL.mask("SEP_NMI_VEC_LOCK")
VEC_MASK = _CPU_CTRL.mask("SEP_NMI_VEC")
LOCK_MASK = _CPU_CTRL.mask("SEP_NMI_VEC_LOCK")

# Parameter block (fw/tests/nmi_vector_bark_rand_test, enum P_*).
P_MAGIC = 0x324A7B0C
N_BARK = 8  # bark thresholds 1..N_BARK; far below the bite threshold 0xFFFF_FFFF
WAIT_ITERS = 200_000  # > N_BARK clk_wdt_i periods of the wait loop
HOLD_ITERS = 3000
# Salt of the open-value leg draws, so the draws above keep their seed mapping.
_LEG_SALT = 0x4F56_4C47 << 32
# Salt of the vector-class draws.
_VCLS_SALT = 0x5643_4C53 << 32
# Stimulus negative control: the firmware locks the vector before the class writes.
_NEG_LOCK_FIRST = "sep_neg_nmi_vec_lock_first"
# OpenTitan event sources the firmware drives (hw/sys/sep/doc/interrupts.adoc).
SOURCES = tuple(
    pic(n)
    for n in (
        "HMAC done",
        "HMAC error",
        "KMAC done",
        "KMAC error",
        "CSRNG command request done",
        "EDN command request done",
        "OTBN done",
    )
)
CASES = {1: "b", 2: "c", 3: "d"}
# The console word and the completion magic of the bench responder
# (tb/sep_outbound_mbx.sv, fw/include/tb.h).
STDOUT = 0x8000_0000
MAGIC0 = 0xA5A5_5A5A
MAGIC_PASS = 0xCAFE_BABE


# ---- Hk: the free handler, RV32I machine code ----
def _lui(rd: int, imm20: int) -> int:
    return ((imm20 & 0xFFFFF) << 12) | (rd << 7) | 0x37


def _addi(rd: int, rs1: int, imm: int) -> int:
    return ((imm & 0xFFF) << 20) | (rs1 << 15) | (rd << 7) | 0x13


def _store(f3: int, rs2: int, rs1: int, off: int = 0) -> int:
    return ((off >> 5) << 25) | (rs2 << 20) | (rs1 << 15) | (f3 << 12) | ((off & 0x1F) << 7) | 0x23


def _li(rd: int, v: int) -> list[int]:
    hi = ((v + 0x800) >> 12) & 0xFFFFF
    lo = (v - (hi << 12)) & 0xFFF
    return [_lui(rd, hi), _addi(rd, rd, lo)]


FENCE = 0x0FF0000F
T0, T1 = 5, 6


def hk_words() -> list[int]:
    """Hk prints "Mk", writes the PASS magic pair to the console word and loops."""
    w = _li(T0, STDOUT)
    for ch in "Mk\n":
        w += [_addi(T1, 0, ord(ch)), _store(0, T1, T0), FENCE]
    for v in (MAGIC0, MAGIC_PASS):
        w += _li(T1, v) + [_store(2, T1, T0), FENCE]
    w.append(0x0000006F)  # jal x0, 0
    return w


def hk_block(a: int) -> tuple[int, list[int]]:
    """(ICCM byte offset, words) that put Hk at ``a``; a halfword-aligned ``a``
    gets a leading c.nop so the block stays word-aligned."""
    words = hk_words()
    off = a - _ICCM_BASE
    if off % 4 == 0:
        return off, words
    data = b"\x01\x00" + b"".join(x.to_bytes(4, "little") for x in words) + b"\x00\x00"
    return off - 2, [int.from_bytes(data[i : i + 4], "little") for i in range(0, len(data), 4)]


def draw_vec_classes(seed: int) -> tuple[int, int, int, int]:
    """One even vector value per class, in the order DCCM, CPU tail (DCCM end to
    PIC base), reset value and other (below ICCM or at or above the PIC base). The
    reset value follows the CPU-tail value, which differs from it, so a dropped
    write of the reset value reads back the CPU-tail value."""
    rng = SepSeededRng(seed ^ _VCLS_SALT)
    dccm = _DCCM_BASE + 2 * rng.randrange(_DCCM_SIZE // 2)
    tail_lo = _DCCM_BASE + _DCCM_SIZE
    tail = tail_lo + 2 * rng.randrange((_PIC_BASE - tail_lo) // 2)
    other = 2 * rng.randrange(1 << 31)
    while _ICCM_BASE <= other < _PIC_BASE:
        other = 2 * rng.randrange(1 << 31)
    return (dccm, tail, VEC_RESET, other)


def load_symbols(fw_dir: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for path in glob.glob(os.path.join(fw_dir, "nmi_vector_bark_rand_test*.sym")):
        with open(path) as fh:
            for line in fh:
                parts = line.split()
                if len(parts) == 3:
                    try:
                        out[parts[2]] = int(parts[0], 16)
                    except ValueError:
                        continue
    return out


# Graded firmware leg -> (checks that release its held cells, pic_fw_pass bits).
_BARK = 1 << PIC_FW_PASS_NMI_BARK
RELEASE: dict[str, tuple[tuple[str, ...], int]] = {
    "reset_vector": (("CHK-NMI-STUB",), _BARK),
    "vec_class": (("CHK-NMI-VEC-WR",), _BARK),
    "case_a": (("CHK-NMI-ENTRY", "CHK-NMI-NOPIC"), _BARK),
    "case_b": (("CHK-NMI-ENTRY", "CHK-NMI-NOPIC"), _BARK),
    "case_c": (("CHK-NMI-ENTRY", "CHK-NMI-NOPIC"), _BARK),
    "case_d": (("CHK-NMI-ENTRY", "CHK-NMI-NOPIC"), _BARK),
    "nest": (("CHK-NMI-IN-EXT",), _BARK | (1 << PIC_FW_PASS_NMI_IN_EXT)),
}


@dataclass(frozen=True)
class NmiCfg:
    """The seeded stimulus. A pure function of the run seed (and the image extent)."""

    seed: int
    copy: int
    case: int
    src: int
    priord: int
    raw: int
    barks: tuple[int, int, int, int]
    a: int
    nest_bark: int
    held_bark: int
    vcls: tuple[int, int, int, int]
    vneg: int

    @classmethod
    def from_seed(cls, seed: int, image_end: int, vneg: int = 0) -> "NmiCfg":
        rng = SepSeededRng(seed)
        copy = rng.randrange(4)
        case = rng.randrange(1, 4)
        src = rng.choice(SOURCES)
        priord = rng.randrange(2)
        never = never_value(priord)
        raw = rng.choice([v for v in range(16) if v != never])
        barks = tuple(rng.randrange(1, N_BARK + 1) for _ in range(4))
        h = 4 * len(hk_words()) + 4
        lo = max(_ICCM_BASE + 0x1000, (image_end + 0x40 + 15) & ~15)
        hi = _ICCM_BASE + _ICCM_SIZE - h
        # A is halfword-aligned and never 256-byte aligned, so it is not a
        # trampoline-copy slot address.
        a = lo + 2 * rng.randrange((hi - lo) // 2)
        while a % 0x100 == 0:
            a = lo + 2 * rng.randrange((hi - lo) // 2)
        nest_bark = rng.randrange(1, N_BARK + 1)
        held_bark = SepSeededRng(seed ^ _LEG_SALT).randrange(1, N_BARK + 1)
        vcls = draw_vec_classes(seed)
        return cls(seed, copy, case, src, priord, raw, barks, a, nest_bark, held_bark, vcls, vneg)

    def words(self, leg: int, rise_clks: int) -> list[int]:
        return [
            P_MAGIC,
            self.seed & 0xFFFF_FFFF,
            leg,
            self.copy,
            self.a,
            self.case,
            self.src,
            self.raw,
            self.priord,
            *self.barks,
            WAIT_ITERS,
            HOLD_ITERS,
            *meip_self_moving_words(),
            self.nest_bark,
            self.held_bark,
            *self.vcls,
            *(v & VEC_MASK for v in self.vcls),
            self.vneg,
            rise_clks,
        ]

    def draw_line(self) -> str:
        return (
            f"DRAW copy={self.copy} case={CASES[self.case]} src={self.src} priord={self.priord} "
            f"raw={self.raw} bark_thold={','.join(str(b) for b in self.barks)} A=0x{self.a:08x} "
            f"H={4 * len(hk_words())} n_bark={N_BARK} nest_bark_thold={self.nest_bark} "
            f"held_bark_thold={self.held_bark} "
            f"vec_cls={','.join('0x%08x' % v for v in self.vcls)} neg_lock_first={self.vneg}"
        )


@pyuvm.test()
class sep_nmi_vector_bark_rand_test(sep_base_test):
    """The WDT bark NMI reaches the vector that holds, unmasked, and leaves the PIC pending state."""

    build_env = False
    required_evidence = (
        "CHK-NMI-TAKEN",
        "CHK-NMI-NOPIC",
        "CHK-BARK-VEC",
        "CHK-NMI-IN-EXT",
        "CHK-NMI-ENTRY",
        "CHK-NMI-STUB",
        "CHK-NMI-BITE-LOW",
        "CHK-NMI-NESTED",
        "CHK-NMI-VEC-WR",
    )

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)

    async def _trace(self) -> None:
        """First retired PC after each stay in the wait loop, with the bite request."""
        dut = cocotb.top
        in_loop = False
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v = dut.cpu_trace_valid_o.value
            if not (v.is_resolvable and int(v)):
                continue
            pc = int(dut.cpu_trace_addr_o.value) & 0xFFFF_FFFF
            e = dut.dbg_cpu_trace_exc_o.value
            exc = int(e) if e.is_resolvable else 1
            if pc == self.vec_pc and not exc:
                self.vec_hits.append(self.con.clk)
            if self.loop[0] <= pc < self.loop[1]:
                in_loop = True
                continue
            if exc:
                self.exc_events.append((self.con.clk, pc))
                continue
            if in_loop:
                self.trans.append((self.con.clk, pc, str(dut.wdt_timer_rst_req_o.value)))
                in_loop = False

    async def _bark_tap(self) -> None:
        """Running count of the clocks with ``wdt_bark_probe_o`` 1."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            v = dut.wdt_bark_probe_o.value
            if v.is_resolvable and int(v):
                self.bark_high += 1

    async def _req_mark(self, kv: dict) -> None:
        self.bark_marks[kv["t"]] = (self.con.clk, self.bark_high)

    def _leg_nmi_held(self) -> int:
        """CTRL-NMI-NESTED, then CHK-NMI-NESTED: one NMI entry for one held bark."""
        seed = self.tcfg.seed
        h0, h1 = self.bark_marks.get("h0"), self.bark_marks.get("h1")
        high = h1[1] - h0[1] if h0 and h1 else 0
        span = h1[0] - h0[0] if h0 and h1 else 0
        body = f"seed={seed} bark_high_in_handler_clk={high} handler_clk={span}"
        if high == 0:
            raise AssertionError(f"CTRL-MISSING NMI-NESTED: {body}")
        self.logger.info("CTRL-NMI-NESTED LOG %s", body)
        kv = self._one("INFO-NMI-HELD").kv
        lo, hi = self._leg("nmi_held")
        fw_entries = int(kv["entries"])
        trace_entries = sum(1 for c in self.vec_hits if lo <= c < hi)
        nested_mepc = int(kv["nested_mepc"])
        nested_mcause = int(kv["nested_mcause"])
        timeout = int(kv["timeout"])
        ok = (
            fw_entries == 1
            and trace_entries == 1
            and nested_mepc == 0
            and nested_mcause == 0
            and timeout == 0
        )
        body = (
            f"seed={seed} bark_thold={self.tcfg.held_bark} fw_entries={fw_entries} "
            f"trace_entries={trace_entries} nested_mepc=0x{nested_mepc:08x} "
            f"nested_mcause=0x{nested_mcause:08x} timeout={timeout} "
            f"bark_in_handler={kv['bark_in_handler']} mepc=0x{int(kv['mepc']):08x} "
            f"mcause=0x{int(kv['mcause']):08x}"
        )
        if not ok:
            raise AssertionError(f"CHK-NMI-NESTED FAIL {body}")
        self.logger.info("CHK-NMI-NESTED PASS %s", body)
        return 1

    async def _pass_label(self) -> None:
        """Raise the ``pic_fw_pass`` bits of this test: release and drop.

        Follows the console lines in order, after each rising edge (a write is
        legal there). A ``M G`` line starts a leg and writes the drop bit
        (``PIC_FW_PASS_DROP_324``), so the bark cells still held from an
        earlier leg never sample in the new one; each CHK record counts toward
        the last graded leg. When every check of ``RELEASE`` for the leg
        printed one PASS line and no CHK line of the leg failed, the bits of
        the leg are written. Any FAIL line writes the drop bit. Each write is
        held two clocks and written 0, in the order of the console lines. The
        free-address leg of the second boot has no firmware check; its held
        bark cells are never released.
        """
        dut = cocotb.top
        drop = 1 << PIC_FW_PASS_DROP_324
        seen = 0
        leg = None
        passed: set[str] = set()
        failed = released = False
        while True:
            await RisingEdge(dut.clk_i)
            lines = self.con.lines
            acts: list[int] = []
            while seen < len(lines):
                text = lines[seen][1]
                seen += 1
                if text.startswith("M G "):
                    leg = text.split(None, 2)[2]
                    passed = set()
                    failed = released = False
                    acts.append(drop)
                    continue
                if not text.startswith("CHK-"):
                    continue
                name, _, rest = text.partition(" ")
                if rest.startswith("FAIL"):
                    failed = True
                    acts.append(drop)
                    continue
                if leg not in RELEASE:
                    continue
                if rest.startswith("PASS"):
                    passed.add(name)
                checks, bits = RELEASE[leg]
                if not failed and not released and set(checks) <= passed:
                    released = True
                    acts.append(bits)
            for bits in acts:
                set_pic_fw_pass(bits, self.logger)
                await ClockCycles(dut.clk_i, 2)
                set_pic_fw_pass(0, self.logger)

    def _leg(self, name: str) -> tuple[int, int]:
        legs = self.con.legs
        for i, (clk, _, leg) in enumerate(legs):
            if leg == name:
                return clk, legs[i + 1][0] if i + 1 < len(legs) else 1 << 62
        raise AssertionError(f"CHK-FW-CONSOLE FAIL: leg '{name}' never started")

    def _first_trans(self, name: str):
        lo, hi = self._leg(name)
        for t in self.trans:
            if lo <= t[0] < hi:
                return t
        return None

    def _one(self, name: str, **match):
        recs = [
            r
            for r in self.con.records(name)
            if all(str(r.kv.get(k)) == str(v) for k, v in match.items())
        ]
        if len(recs) != 1:
            raise AssertionError(f"expected one {name} {match}, got {len(recs)}")
        return recs[0]

    async def _second_boot(self, itcm: str, dtcm: str) -> None:
        """Cold reset (rst_ni) with the clocks running, TCM reload, CPU release."""
        dut = cocotb.top
        await RisingEdge(dut.clk_i)
        dut.rst_ni.value = 0
        self._set_pin(dut, "dbg_rstb_i", 0)
        await ClockCycles(dut.clk_i, 20)
        shutil.copyfile(itcm, os.path.join(os.getcwd(), "sep_itcm.hex"))
        shutil.copyfile(dtcm, os.path.join(os.getcwd(), "sep_dtcm.hex"))
        dut.tcm_load_i.value = 1
        await ClockCycles(dut.clk_i, 4)
        dut.tcm_load_i.value = 0
        await ClockCycles(dut.clk_i, 4)
        self.logger.info("cold reset: TCM reloaded with the leg-2 parameter block")
        dut.rst_ni.value = 1
        self._set_pin(dut, "dbg_rstb_i", 1)
        await self._wait_fuse_sense(20_000)
        await ClockCycles(dut.clk_i, 30)
        dut.i_cpu_run_req_i.value = 1
        await ClockCycles(dut.clk_i, 40)
        dut.i_cpu_run_req_i.value = 0
        await self.poll_boot(
            self.sb, max_run_cycles=_MAX_RUN_CYCLES, no_boot_cycles=_NO_BOOT_CYCLES
        )

    def _chk_taken(self, sy: dict[str, int]) -> int:
        cfg = self.tcfg
        vec = sy[f"nmivb_copy{cfg.copy}"]
        slots = [(sy[f"nmivb_copy{k}"] >> 8) & 3 for k in range(4)]
        if slots != [0, 1, 2, 3] or any(sy[f"nmivb_copy{k}"] % 0x100 for k in range(4)):
            raise AssertionError(
                f"CHK-NMI-TAKEN FAIL: copies not in four consecutive 256-byte slots: {slots}"
            )
        vs = self._one("CTRL-VEC-SET", boot=1)
        if (vs.kv["vec"] & VEC_MASK) != vec or (vs.kv["lock"] & LOCK_MASK) != 1:
            raise AssertionError(
                f"CHK-NMI-TAKEN FAIL: vector or lock not set before the barks: {vs.text}"
            )
        legs = ("case_a", f"case_{CASES[cfg.case]}")
        for bark, (leg, mie) in enumerate(zip(legs, (0, 1), strict=True), start=1):
            rec = self._one("CHK-NMI-ENTRY", bark=bark)
            ctl = self._one("CTRL-MIE-AT-BARK", bark=bark)
            t = self._first_trans(leg)
            pc = t[1] if t else None
            bite = t[2] if t else "na"
            kv = rec.kv
            ok = (
                kv.get("entry") == vec
                and int(kv.get("copy", -1)) == cfg.copy
                and int(kv.get("handler_runs", -1)) == 1
                and int(ctl.kv.get("mie", -1)) == mie
                and int(kv.get("timeout", 1)) == 0
                and pc == vec
            )
            body = (
                f"seed={cfg.seed} copy={cfg.copy} bark={bark} mie_at_bark={ctl.kv.get('mie')} "
                f"mie_exp={mie} vec=0x{vec:08x} "
                f"handler_runs={kv.get('handler_runs')} entry=0x{kv.get('entry', 0):08x} "
                f"retired_pc={'0x%08x' % pc if pc is not None else 'none'}"
            )
            if not ok:
                raise AssertionError(f"CHK-NMI-TAKEN FAIL {body} exc={self.exc_events[-4:]}")
            self.logger.info("CHK-NMI-TAKEN PASS %s", body)
            bite_body = f"seed={cfg.seed} bark={bark} wdt_timer_rst_req_o={bite}"
            if bite != "0":
                raise AssertionError(f"CHK-NMI-BITE-LOW FAIL {bite_body}")
            self.logger.info("CHK-NMI-BITE-LOW PASS %s leg=%s", bite_body, leg)
        for r in self.con.records("INFO-NMI-MPIE"):
            self.logger.info("%s (firmware)", r.text)
        return 4

    def _chk_bark_vec(self, sy: dict[str, int], boot2_clk: int) -> int:
        cfg = self.tcfg
        stub = sy["nmivb_stub"]
        if stub != VEC_RESET:
            raise AssertionError(
                f"CHK-BARK-VEC FAIL: image stub at 0x{stub:08x}, reset vector 0x{VEC_RESET:08x}"
            )
        r1 = self._one("CTRL-VEC-RESET", boot=1)
        st = self.con.records("CHK-NMI-STUB")
        t = self._first_trans("reset_vector")
        pc0 = t[1] if t else None
        lo, hi = self._leg("reset_vector")
        m0 = [c for c, txt in self.con.lines if txt == "M0" and lo <= c < hi]
        pre = (r1.kv["vec"] & VEC_MASK) == VEC_RESET and (r1.kv["lock"] & LOCK_MASK) == LOCK_RESET
        ok = (
            pre
            and pc0 == VEC_RESET
            and len(m0) == 1
            and st
            and int(st[0].kv.get("stub_runs", 0)) == 1
        )
        body = (
            f"leg=reset_vector retired_pc={'0x%08x' % pc0 if pc0 is not None else 'none'} marker=M0 "
            f"m0_lines={len(m0)} vec_before=0x{r1.kv['vec']:08x} lock_before={r1.kv['lock']}"
        )
        if not ok:
            raise AssertionError(f"CHK-BARK-VEC FAIL {body} stub={st[0].text if st else None}")
        self.logger.info("CHK-BARK-VEC PASS %s", body)
        r2 = self._one("CTRL-VEC-RESET", boot=2)
        vs = self._one("CTRL-VEC-SET", boot=2)
        t = self._first_trans("programmed")
        pc = t[1] if t else None
        mk = [c for c, txt in self.con.lines if txt == "Mk" and c >= boot2_clk]
        m0b = [c for c, txt in self.con.lines if txt == "M0" and c >= boot2_clk]
        pre2 = (r2.kv["vec"] & VEC_MASK) == VEC_RESET and (r2.kv["lock"] & LOCK_MASK) == LOCK_RESET
        set2 = (vs.kv["vec"] & VEC_MASK) == (cfg.a & VEC_MASK) and (vs.kv["lock"] & LOCK_MASK) == 1
        ok = pre2 and set2 and pc == cfg.a and len(mk) == 1 and not m0b
        body = (
            f"leg=programmed programmed=0x{cfg.a:08x} retired_pc={'0x%08x' % pc if pc is not None else 'none'} "
            f"marker=Mk reset_marker_seen={int(bool(m0b))} control_pc=0x{pc0:08x} "
            f"vec_after_reset=0x{r2.kv['vec']:08x} lock_after_reset={r2.kv['lock']} "
            f"vec_rd=0x{vs.kv['vec']:08x} lock_rd={vs.kv['lock']}"
        )
        if not ok:
            raise AssertionError(f"CHK-BARK-VEC FAIL {body} mk={len(mk)}")
        self.logger.info("CHK-BARK-VEC PASS %s", body)
        return 2

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        cells = parse_hex_cells(_ITCM_HEX)
        image_end = _ICCM_BASE + max(cells) + 1
        vneg = int(_NEG_LOCK_FIRST in cocotb.plusargs)
        self.tcfg = cfg = NmiCfg.from_seed(seed, image_end, vneg)
        self.logger.info("SEED seed=%d", seed)
        self.logger.info("%s", cfg.draw_line())
        sy = load_symbols(_FW_DIR)
        need = ["nmivb_stub", "nmivb_loop_lo", "nmivb_loop_hi"] + [
            f"nmivb_copy{k}" for k in range(4)
        ]
        missing = [n for n in need if n not in sy]
        if missing:
            raise AssertionError(f"firmware symbol listing lacks {missing} in {_FW_DIR}")
        self.loop = (sy["nmivb_loop_lo"], sy["nmivb_loop_hi"])
        self.vec_pc = sy[f"nmivb_copy{cfg.copy}"]
        itcm = os.path.join(os.getcwd(), "sep_itcm_nmivb.hex")
        off, words = hk_block(cfg.a)
        place_words(_ITCM_HEX, itcm, off, words, limit=_ICCM_SIZE)
        dtcm1 = os.path.join(os.getcwd(), "sep_dtcm_nmivb_leg1.hex")
        dtcm2 = os.path.join(os.getcwd(), "sep_dtcm_nmivb_leg2.hex")
        ratio = math.ceil(self.cfg.wdt_clk_period_ns / self.cfg.sys_clk_period_ns)
        rise_clks = WDT_CDC_CLKS * ratio
        patch_param_block(_DTCM_HEX, dtcm1, P_MAGIC, cfg.words(1, rise_clks))
        patch_param_block(_DTCM_HEX, dtcm2, P_MAGIC, cfg.words(2, rise_clks))
        self.logger.info(
            "Hk placed at ICCM offset 0x%x (%d words), image ends at 0x%08x",
            off,
            len(words),
            image_end,
        )
        self.sb.expected_line = _BANNER
        self.trans: list[tuple[int, int, str]] = []
        self.exc_events: list[tuple[int, int]] = []
        self.vec_hits: list[int] = []
        self.bark_high = 0
        self.bark_marks: dict[str, tuple[int, int]] = {}
        self.con = SepFwConsole(self, graded_test=TEST).start()
        self.con.on_request("m", self._req_mark)
        tr = cocotb.start_soon(self._trace())
        bt = cocotb.start_soon(self._bark_tap())
        lbl = cocotb.start_soon(self._pass_label())
        close_graded_window(self.logger)
        set_pic_fw_pass(0, self.logger)
        try:
            await self.boot_firmware(
                self.sb,
                itcm,
                dtcm1,
                rst_vec=_ICCM_BASE >> 1,
                max_run_cycles=_MAX_RUN_CYCLES,
                no_boot_cycles=_NO_BOOT_CYCLES,
            )
            if not (self.sb.fw_done and self.sb.fw_pass):
                self.con.relay_chk()
                raise AssertionError("boot 1: firmware did not complete with PASS")
            if not self.con.text_lines("BOOT1-END"):
                raise AssertionError("boot 1 ended without its end-of-boot marker")
            close_graded_window(self.logger)
            self.sb.fw_done = False
            self.sb.fw_pass = False
            boot2_clk = self.con.clk
            await self._second_boot(itcm, dtcm2)
        finally:
            tr.cancel()
            bt.cancel()
            lbl.cancel()
            await self.con.stop()
        assert self.sb.fw_done and self.sb.fw_pass, "boot 2: Hk did not write the PASS magic"
        lay = self.con.text_lines("LAYOUT")
        prm = self.con.text_lines("PARAMS")
        if (
            len(prm) != 2
            or f"seed=0x{seed & 0xFFFF_FFFF:08x}" not in prm[0]
            or "leg=2" not in prm[1]
        ):
            raise AssertionError(f"firmware did not run the patched blocks: {prm}")
        if not lay or f"stub=0x{sy['nmivb_stub']:08x}" not in lay[0]:
            raise AssertionError(f"firmware layout {lay} disagrees with the symbol listing")
        n_fw = self.con.relay_chk()
        self.con.require_counts(
            {
                "CHK-NMI-NOPIC": 2,
                "CHK-NMI-IN-EXT": 1,
                "CHK-NMI-ENTRY": 2,
                "CHK-NMI-STUB": 1,
                "CHK-NMI-VEC-WR": 1,
            }
        )
        cases = [r.kv.get("case") for r in self.con.records("CHK-NMI-NOPIC")]
        if cases != ["a", CASES[cfg.case]]:
            raise AssertionError(f"CHK-NMI-NOPIC FAIL: cases {cases}, drawn a,{CASES[cfg.case]}")
        n_host = self._chk_taken(sy) + self._chk_bark_vec(sy, boot2_clk)
        n_host += self._leg_nmi_held()
        await self._release_targets()
        self.result_pass(TEST, seed, n_fw + n_host)

    async def _release_targets(self) -> None:
        """Raise ``PIC_FW_PASS_NMI_TARGET`` once, after every check of the run passed,
        then the ``nmi_during_handler`` leg bin, whose control and check passed before."""
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_pic_fw_pass(1 << PIC_FW_PASS_NMI_TARGET, self.logger)
        await ClockCycles(clk, 2)
        set_pic_fw_pass(0, self.logger)
        await RisingEdge(clk)
        set_open_value_leg_pass("nmi_during_handler", self.logger)
        await ClockCycles(clk, 2)
        set_open_value_leg_pass(None, self.logger)
        await RisingEdge(clk)
