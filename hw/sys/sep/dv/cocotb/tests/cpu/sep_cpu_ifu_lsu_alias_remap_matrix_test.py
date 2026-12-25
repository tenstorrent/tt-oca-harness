# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""CPU LSU and IFU accesses at 0xD000_xxxx reach SEP SRAM at 0x1000_xxxx; others pass through.

OCAH provenance: ``sep_cpu_ifu_lsu_alias_remap_matrix_test`` checks IFU and
LSU local-alias remapping.

The test boots VeeR EL2 with the cpu_alias_remap firmware. The firmware programs the CPU-side
alias window base (SEP_LOCAL_BASE_ADDR = 0xD000_0000, its reset value) with bits [11:0] set in
every write, so each check runs under a base the register rounds down to 4 KiB, and checks the
LSU and IFU remap in hw/sys/sep/rtl/sep_cpu.sv (axi_window_remap): 0xD000_xxxx maps to SEP SRAM at
0x1000_xxxx and accesses outside the window pass through. At its reset base the window spans
768 MiB and ends at 0xFFFF_FFFF (memory_map.adoc, SEP Local Alias); it is positioned by the base
CSR only, and REGION_SIZE does not size it. The IFU check fetches and executes an instruction through the alias.

This must be a CPU-firmware test: the no_cpu AXI splice is after the remap, so a no_cpu driver
bypasses the remapper. Firmware-self-checking (fw/startup/crt0.s PASS/FAIL magic); no fuse data
is read, so the testlist entry uses +skip_fuse_sense.

The host grades the IFU AXI port of the core over the run:

* CHK-IFU-AXPROT: every PR-CPU-IFU read carries AxPROT ``0b101``
  (hw/sys/sep/doc/cpu.adoc, table sep-cpu-axprot-table), at least one read.
* CHK-IFU-SINGLE-BEAT: every PR-IFU read handshake inside the graded window
  carries AxLEN 0, at least one read (hw/sys/sep/doc/fabric.adoc:38-39, "The
  CPU masters and the DMA issue single-beat transactions only"). An X or Z
  AxLEN fails.

The host also grades the LSU AXI port in user mode. The firmware enters U-mode
(MPP 0, mret), loads and stores one dedicated SEP SRAM word, and returns by
ecall; it prints one ``UMODE-LEG`` console record.

* CTRL-UMODE-ENTRY: the record shows mcause 8 (ecall from U-mode), trapped MPP
  0, one trap, mepc inside the stub page, the U-mode load equal to the
  machine-mode preset and the machine-mode readback equal to the U-mode store
  marker. The word lies in SEP SRAM, and PR-LSU-XBAR carries exactly two ar and
  two aw beats at its address: the machine-mode preset store and readback load
  are one beat each, so the other beat on each channel is the U-mode access.
* CHK-LSU-UMODE-AXPROT: every PR-CPU-LSU read and write over the run, the U-mode
  beats included, carries AxPROT ``0b001`` (hw/sys/sep/doc/cpu.adoc:76-78, table
  sep-cpu-axprot-table: the value does not follow the privilege mode), at
  least one beat per channel.

Moved window base. Any SEP_LOCAL_BASE_ADDR from 0xD000_0000 to 0xFFFF_FFFF
is legal, the base is a multiple of 4 KiB (bits [11:0] read as zero and ignore
writes, ``sep_cpu_ctrl.rdl`` SEP_LOCAL_BASE_ADDR), and an address X in the
window reaches X - (base - 0x1000_0000) with base the value the register
holds (hw/sys/sep/doc/cpu.adoc:50-52,59-63). Each leg writes a base with low
bits set; held(b) is the written b with bits [11:0] cleared. The firmware
prints one record per leg (fw cpu_alias_remap_test.c header):

* CHK-UBASE-CSR: the firmware writes the legal base bp = 0xD0FF_FFFF and reads
  back held(bp) = 0xD0FF_F000.
* CHK-IFU-UBASE: the CPU calls alias x0 = s0 + 0xC000_0000 with the reset base
  b0, then writes b1 = b0 + 4 KiB + 1 and calls alias x1 = x0 + (s1 - s0) +
  4 KiB. The first PR-IFU read inside one 8-byte bus word of s0 and of s1
  (cpu.adoc:48: 64-bit data), between the console record before UBASE-IFU and
  the UBASE-IFU record, are a0 and a1, and a1 - a0 equals
  (x1 - x0) - (held(b1) - b0). The base register reads held(b1) before the
  call, and the call returns 10 with no trap. A register that keeps bit 0
  moves the fetch off its word; one that drops the write fetches 4 KiB above
  the sled.
  Control (CTRL-UBASE-SLED): the call at b0 returns 10, the value the sled at s0
  loads (``c.li a0, 10``), and x1 - x0 - (held(b1) - b0) = s1 - s0, so the
  call at b1 lands on the sled at s1. INFO-UBASE-IFU-RET logs the return of the
  b1 call, the traps it took, the last mcause, the base register read back
  before and after the call (UBASE-IFU-B1 record) and the RRESP of the first
  PR-IFU R beat on the ID of a1. INFO-UBASE-IFU-AR logs every PR-IFU read of
  the leg with its address, ID, the RRESP of its first R beat and its time.
* CHK-DMA-UBASE: with b0 + 4 KiB + 4 written, the secure DMA copies 16 bytes
  from an alias to an SRAM buffer and from SRAM to an alias. Each copy ends
  DONE without ERROR and every destination word equals its source word, so
  the alias of phys at held(base) reaches phys. The destination holds the
  complement before the copy.
* CHK-DMA-UBASE1-END: with b0 + 8 KiB + 1 written, the base register reads
  back held(b0 + 8 KiB + 1) right after its write and each copy ends with
  DONE or ERROR (STATUS).
* CHK-DMA-UBASE1: each of those copies ends DONE without ERROR, and the 16
  destination bytes equal the 16 source bytes at phys =
  x - (b0 + 8 KiB - 0x1000_0000), for secure DMA accesses
  (sep_cpu_ctrl.rdl SEP_LOCAL_BASE_ADDR; cpu.adoc:59-63).

Two entries run this module. ``sep_cpu_ifu_lsu_alias_remap_matrix_test`` runs
every leg except the DMA legs at the two moved bases and grades every
checker but CHK-DMA-UBASE, CHK-DMA-UBASE1-END and CHK-DMA-UBASE1. The
``_ubase_dma`` entry (``+sep_alias_leg=ubase_dma``) runs only those DMA legs:
the leaf patches the firmware leg word (``g_leg``, located by its magic) in
the DTCM image, and grades CHK-DMA-UBASE, CHK-DMA-UBASE1-END, CHK-DMA-UBASE1
and CHK-DMA-STATUS-CLEAR on the four DMA records.

Contention: the secure DMA copies 4 KiB inside the SRAM while the CPU calls a
counting loop in the SRAM until the DMA is no longer busy.

* CHK-FETCH-CONTEND: every call returns n, so the sum of the results is
  calls x n (RISC-V ISA: the loop adds 1 to a0 n times).
* CHK-DMA-CONTEND: the copy ends DONE without ERROR, no destination word
  differs from the source and the word sums agree (opcode COPY, "Simple
  copy from source to destination",
  vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:467-468).
* CHK-DMA-STATUS-CLEAR: after each DMA run of the UBASE-DMA, UBASE-DMA1 and
  CONTEND legs the firmware writes 1 to STATUS DONE, ERROR and CHUNK_DONE and
  reads STATUS back; a bit of the three that was set reads 0 (STATUS is rw1c,
  vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:606-608). At
  least one of the three was set before the write.
* CTRL-FETCH-CONTEND-OVERLAP: at least one call ends with STATUS.BUSY read as
  1, so the fetches overlap the copy. INFO-FETCH-CONTEND logs the PR-IFU reads
  inside the loop.

The graded window opens after the CPU is released and closes when the run
ends. Its points (sep_master_axprot_cg ifu_ar_101, cp_cpu_single_beat ifu_ar)
hold each IFU read handshake inside the window and sample only when
``ifu_remap_pass`` (``env/sep_fcov_gate.set_ifu_remap_pass``) rises: the leaf
writes 0 when it opens the window, and 1 after CHK-IFU-AXPROT and
CHK-IFU-SINGLE-BEAT passed, so a run whose check fails leaves both cells at 0.
An IFU AxPROT other than ``0b101`` samples an illegal bin at once.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dtcm_param_patch import patch_param_block
from env.sep_fabric_tap import (
    AXPROT_IFU_AR,
    AXPROT_LSU,
    SepFabricTap,
    check_axprot,
    log_axprot,
)
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_ifu_remap_pass
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_dma_ops import ST_CHUNK_DONE, ST_DONE, ST_ERROR

_TEST = "sep_cpu_ifu_lsu_alias_remap_matrix_test"
_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "cpu_alias_remap_test")
_ITCM_HEX = os.path.join(_FW_DIR, "cpu_alias_remap_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "cpu_alias_remap_test.dtcm.hex")

# Firmware leg word (fw cpu_alias_remap_test.c, g_leg): magic, then the leg.
_LEG_MAGIC = 0xA11A5E1E
_LEG_UBASE_DMA = 1
# +sep_alias_leg value that selects the DMA legs at moved bases.
UBASE_DMA_LEG = "ubase_dma"
_UBASE_DMA_EVIDENCE = (
    "CHK-DMA-UBASE",
    "CHK-DMA-UBASE1-END",
    "CHK-DMA-UBASE1",
    "CHK-DMA-STATUS-CLEAR",
)

_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
_SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
_SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
_MAX_RUN_CYCLES = 2_000_000
_NO_BOOT_CYCLES = 80_000
_PROGRESS_EVERY = 5_000
_BANNER = "SEP CPU IFU/LSU alias-remap test"
# AxLEN of a single-beat transaction: the AXI beat count minus one (AMBA AXI,
# AxLEN). hw/sys/sep/doc/fabric.adoc:38-39 states single-beat CPU transactions.
_SINGLE_BEAT_LEN = 0
# Clocks the leaf holds ifu_remap_pass at 1 before it writes 0.
_LABEL_CLK = 2
# RISC-V privileged spec, mcause exception code 8: environment call from U-mode.
_MCAUSE_ECALL_U = 8
# Size of the page that holds the U-mode stub (fw cpu_alias_remap_test.c).
_STUB_PAGE = 4096
# Beats per channel at the U-mode word: one machine-mode access and one U-mode access.
_UMODE_BEATS = 2
_UMODE_KEYS = ("mcause", "mpp", "mepc", "ustub", "ntrap", "uaddr", "pre", "load", "st", "rb")
_UMODE_RE = re.compile(
    r"UMODE-LEG" + "".join(rf" {k}=0x(?P<{k}>[0-9a-f]{{8}})" for k in _UMODE_KEYS)
)
# Bytes per IFU data beat (hw/sys/sep/doc/cpu.adoc:48, 64-bit data).
_BUS_BYTES = 8
# The value the sled loads: c.li a0, 10 (fw cpu_alias_remap_test.c, INSN_SLED).
_SLED_RET = 10
_WORDS = 4
# SEP_LOCAL_BASE_ADDR is a multiple of 4 KiB (sep_cpu_ctrl.rdl description), taken
# from the text and not the generated field mask, so a register that keeps bits
# [11:0] fails.
_BASE_GRANULE = 0x1000


def _held(base: int) -> int:
    """The SEP_LOCAL_BASE_ADDR value after a write of ``base``."""
    return base & ~(_BASE_GRANULE - 1)


# STATUS bits the firmware writes 1 to after each DMA run (RW1C, dma.hjson STATUS).
_DMA_W1C = ST_DONE | ST_ERROR | ST_CHUNK_DONE


def _record_re(tag: str, keys: tuple[str, ...], prefix: str = "") -> re.Pattern:
    return re.compile(tag + prefix + "".join(rf" {k}=0x(?P<{k}>[0-9a-f]{{8}})" for k in keys))


_UB_IFU_KEYS = ("bp", "brb", "b0", "x0", "s0", "r0", "b1", "x1", "s1", "r1")
_UB_IFU_RE = _record_re("UBASE-IFU", _UB_IFU_KEYS)
_UB_IFU_B1_KEYS = ("n1", "c1", "b1pre", "b1post")
_UB_IFU_B1_RE = _record_re("UBASE-IFU-B1", _UB_IFU_B1_KEYS)
_UB_DMA_KEYS = ("base", "x", "phys", "st", "stc") + tuple(
    k for i in range(_WORDS) for k in (f"w{i}", f"e{i}")
)
_UB_DMA_RE = _record_re("UBASE-DMA", _UB_DMA_KEYS, r" dir=(?P<dir>rd|wr)")
_UB1_KEYS = ("base", "brb", "x", "phys", "st", "stc") + tuple(
    k for i in range(_WORDS) for k in (f"w{i}", f"e{i}")
)
_UB1_RE = _record_re("UBASE-DMA1", _UB1_KEYS, r" dir=(?P<dir>rd|wr)")
_CONT_KEYS = ("n", "calls", "busy", "sum", "st", "stc", "nbad", "csrc", "cdst")
_CONT_RE = _record_re("CONTEND", _CONT_KEYS)
_LOOP_PHYS = _SRAM_BASE + 0x4000  # fw cpu_alias_remap_test.c, LOOP_PHYS
_LOOP_BYTES = 16


@pyuvm.test()
class sep_cpu_ifu_lsu_alias_remap_matrix_test(sep_base_test):
    """Alias-window LSU and IFU accesses reach SEP SRAM; other accesses pass through unchanged."""

    build_env = False

    @property
    def required_evidence(self) -> tuple[str, ...]:
        """The leaf's own graded records; the base-class records do not count."""
        if self._leg() == UBASE_DMA_LEG:
            return _UBASE_DMA_EVIDENCE
        return (
            "CHK-IFU-AXPROT",
            "CHK-IFU-SINGLE-BEAT",
            "CHK-LSU-UMODE-AXPROT",
            "CHK-UBASE-CSR",
            "CHK-IFU-UBASE",
            "CHK-FETCH-CONTEND",
            "CHK-DMA-CONTEND",
            "CHK-DMA-STATUS-CLEAR",
        )

    @staticmethod
    def _leg() -> str:
        return cocotb.plusargs.get("sep_alias_leg", "")

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)

    async def _open_window(self) -> None:
        # The CPU is released; every IFU read from here is graded stimulus.
        # ifu_remap_pass 0 starts the instance.
        open_graded_window(_TEST, self.logger)
        set_ifu_remap_pass(False, self.logger)
        self._ifu.start()

    async def _release(self) -> None:
        """CHK-IFU-AXPROT and CHK-IFU-SINGLE-BEAT passed: ifu_remap_pass 1 samples the held cells.

        Only those two checks gate the label; the checks after it do not.
        """
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_ifu_remap_pass(True, self.logger)
        await ClockCycles(clk, _LABEL_CLK)
        set_ifu_remap_pass(False, self.logger)
        await RisingEdge(clk)

    async def run_scenario(self) -> None:
        self.sb.expected_line = _BANNER
        # Arrival time of each console byte, to bound a leg by its records.
        self._char_t: list[int] = []
        note_char = self.sb.note_char

        def _note_char(byte: int) -> None:
            self._char_t.append(get_sim_time("ps"))
            note_char(byte)

        self.sb.note_char = _note_char
        # CHK-IFU-AXPROT: the AxPROT the core drives on IFU fetches.
        cpu_ifu = SepFabricTap("PR-CPU-IFU").start()
        # CHK-IFU-SINGLE-BEAT: the AxLEN on the IFU AXI port, over the window.
        self._ifu = SepFabricTap("PR-IFU")
        # CHK-LSU-UMODE-AXPROT: the AxPROT the core drives on LSU reads and writes.
        cpu_lsu = SepFabricTap("PR-CPU-LSU").start()
        # CTRL-UMODE-ENTRY: LSU addresses after the remap, at the local crossbar.
        lsu_xbar = SepFabricTap("PR-LSU-XBAR").start()
        ubase_dma = self._leg() == UBASE_DMA_LEG
        dtcm = _DTCM_HEX
        if ubase_dma:
            dtcm = os.path.join(os.getcwd(), "sep_dtcm_alias_leg.hex")
            patch_param_block(_DTCM_HEX, dtcm, _LEG_MAGIC, [_LEG_MAGIC, _LEG_UBASE_DMA])
            self.logger.info("INFO-CFG leg=%s dtcm=%s", UBASE_DMA_LEG, dtcm)
        try:
            await self.boot_firmware(
                self.sb,
                _ITCM_HEX,
                dtcm,
                rst_vec=_ICCM_BASE >> 1,
                max_run_cycles=_MAX_RUN_CYCLES,
                no_boot_cycles=_NO_BOOT_CYCLES,
                progress_every=_PROGRESS_EVERY,
                after_bring_up_hook=self._open_window,
            )
        finally:
            close_graded_window(self.logger)
            await cpu_ifu.stop()
            await self._ifu.stop()
            await cpu_lsu.stop()
            await lsu_xbar.stop()
            log_axprot(self.logger, cpu_ifu, "ifu", "ar", "M")
        if ubase_dma:
            self._check_ubase_dma(self.sb.console_text())
            return
        check_axprot(self.logger, "CHK-IFU-AXPROT", cpu_ifu, "ifu", "ar", AXPROT_IFU_AR)
        self._check_single_beat(self._ifu)
        await self._release()
        self._check_umode_entry(lsu_xbar)
        for ch in ("ar", "aw"):
            check_axprot(self.logger, "CHK-LSU-UMODE-AXPROT", cpu_lsu, "lsu", ch, AXPROT_LSU)
        text = self.sb.console_text()
        bad = []
        for step in (self._check_ubase_ifu, self._check_contend):
            try:
                step(text)
            except AssertionError as exc:
                bad.append(str(exc))
        if bad:
            raise AssertionError("; ".join(bad))

    def _fields(self, found: re.Match, keys: tuple[str, ...]) -> dict[str, int]:
        return {k: int(found.group(k), 16) for k in keys}

    def _grade(self, chk: str, ok: bool, line: str) -> None:
        if not ok:
            msg = f"{chk} FAIL: {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("%s PASS: %s", chk, line)

    def _missing(self, what: str) -> None:
        msg = f"CTRL-MISSING {what}: no record on the firmware console"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _one(self, rx: re.Pattern, text: str, what: str) -> re.Match:
        found = rx.search(text)
        if found is None:
            self._missing(what)
        return found

    def _check_status_clear(self, leg: str, r: dict[str, int]) -> None:
        """CHK-DMA-STATUS-CLEAR: a written-1 STATUS bit that was set reads back 0."""
        was_set = r["st"] & _DMA_W1C
        still = r["stc"] & _DMA_W1C
        self._grade(
            "CHK-DMA-STATUS-CLEAR",
            was_set != 0 and still == 0,
            f"leg={leg} st={r['st']:#x} stc={r['stc']:#x} w1c={_DMA_W1C:#x} "
            f"set_before={was_set:#x} set_after={still:#x} "
            f"expect_after=0 (dma.hjson:606-608 STATUS rw1c)",
        )

    def _check_ubase_ifu(self, text: str) -> None:
        """CHK-IFU-UBASE: the first PR-IFU reads at s0 and s1 differ by the shift less the base."""
        found = self._one(_UB_IFU_RE, text, "UBASE-IFU")
        r = self._fields(found, _UB_IFU_KEYS)
        exp_rb = _held(r["bp"])
        self._grade(
            "CHK-UBASE-CSR",
            r["brb"] == exp_rb,
            f"wrote={r['bp']:#010x} read={r['brb']:#010x} expect={exp_rb:#010x} "
            f"(sep_cpu_ctrl.rdl SEP_LOCAL_BASE_ADDR)",
        )
        # The leg runs between the end of the record before it and its own record.
        prev = text.rfind("\n", 0, found.start())
        t0 = self._char_t[prev] if prev >= 0 else 0
        t1 = self._char_t[found.start()]
        ars = [b for b in self._ifu.since(0, "ar") if t0 <= b.t_ps <= t1]

        def first(s: int):
            hits = [
                b for b in ars if b.addr is not None and s - _BUS_BYTES <= b.addr < s + _BUS_BYTES
            ]
            return hits[0] if hits else None

        ar0, ar1 = first(r["s0"]), first(r["s1"])
        a0 = None if ar0 is None else ar0.addr
        a1 = None if ar1 is None else ar1.addr
        b1_held = _held(r["b1"])
        base_term = b1_held - r["b0"]
        expect = (r["x1"] - r["x0"]) - base_term

        def fmt(v: int | None) -> str:
            return "-" if v is None else f"{v:#010x}"

        line = (
            f"b0={r['b0']:#010x} b1={r['b1']:#010x} x0={r['x0']:#010x} x1={r['x1']:#010x} "
            f"s0={r['s0']:#010x} s1={r['s1']:#010x} a0={fmt(a0)} a1={fmt(a1)} "
            f"a1-a0={'-' if a0 is None or a1 is None else a1 - a0} expect={expect} "
            f"window=[{t0}ps,{t1}ps] (cpu.adoc:50-52,59-63)"
        )
        if r["x1"] - r["x0"] - base_term != r["s1"] - r["s0"] or r["r0"] != _SLED_RET or a0 is None:
            msg = (
                f"CTRL-MISSING CTRL-UBASE-SLED: r0={r['r0']} expect={_SLED_RET} "
                f"x_shift={r['x1'] - r['x0']:#x} base_shift={base_term:#x} "
                f"s_shift={r['s1'] - r['s0']:#x} a0={fmt(a0)}"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-UBASE-SLED seen: r0=%d expect=%d a0=%s", r["r0"], _SLED_RET, fmt(a0))
        b1 = self._fields(self._one(_UB_IFU_B1_RE, text, "UBASE-IFU-B1"), _UB_IFU_B1_KEYS)
        rresp = None
        if ar1 is not None:
            rs = [b for b in self._ifu.since(0, "r") if b.seq > ar1.seq and b.id == ar1.id]
            rresp = rs[0].resp if rs else None
        self.logger.info(
            "INFO-UBASE-IFU-RET LOG base=%#010x b1pre=%#010x b1post=%#010x r1=%#010x traps=%d "
            "mcause=%#x rresp=%s chk=CHK-IFU-UBASE",
            r["b1"],
            b1["b1pre"],
            b1["b1post"],
            r["r1"],
            b1["n1"],
            b1["c1"],
            "-" if rresp is None else rresp,
        )
        rs_all = self._ifu.since(0, "r")

        def ar_rec(b) -> str:
            rsp = next((x.resp for x in rs_all if x.seq > b.seq and x.id == b.id), None)
            return f"{fmt(b.addr)}/id{b.id}/{'-' if rsp is None else rsp}@{b.t_ps}ps"

        self.logger.info(
            "INFO-UBASE-IFU-AR LOG n=%d ars=[%s] chk=CHK-IFU-UBASE "
            "(every PR-IFU read in the leg: addr/id/rresp@t)",
            len(ars),
            " ".join(ar_rec(b) for b in ars),
        )
        line += (
            f" b1pre={b1['b1pre']:#010x} expect_b1pre={b1_held:#010x} r1={r['r1']:#010x} "
            f"expect_r1={_SLED_RET:#010x} traps={b1['n1']} expect_traps=0"
        )
        self._grade(
            "CHK-IFU-UBASE",
            a1 is not None
            and a1 - a0 == expect
            and b1["b1pre"] == b1_held
            and r["r1"] == _SLED_RET
            and b1["n1"] == 0,
            line,
        )

    def _check_ubase_dma(self, text: str) -> None:
        """CHK-DMA-UBASE, CHK-DMA-UBASE1-END and CHK-DMA-UBASE1 on the four DMA records.
        Every record is graded before the step fails."""
        bad = []

        def each(grade, *args) -> None:
            try:
                grade(*args)
            except AssertionError as exc:
                bad.append(str(exc))

        recs = list(_UB_DMA_RE.finditer(text))
        if sorted(m.group("dir") for m in recs) != ["rd", "wr"]:
            each(self._missing, f"UBASE-DMA rd and wr (found {len(recs)})")
        for m in recs:
            r = self._fields(m, _UB_DMA_KEYS)
            got = [r[f"w{i}"] for i in range(_WORDS)]
            exp = [r[f"e{i}"] for i in range(_WORDS)]
            st = r["st"]
            each(
                self._grade,
                "CHK-DMA-UBASE",
                bool(st & ST_DONE) and not st & ST_ERROR and got == exp,
                f"dir={m.group('dir')} base={r['base']:#010x} x={r['x']:#010x} "
                f"phys={r['phys']:#010x} st={st:#x} got={[hex(v) for v in got]} "
                f"expect={[hex(v) for v in exp]} (cpu.adoc:50-52,59-63)",
            )
            each(self._check_status_clear, f"UBASE-DMA/{m.group('dir')}", r)
        recs1 = list(_UB1_RE.finditer(text))
        if sorted(m.group("dir") for m in recs1) != ["rd", "wr"]:
            each(self._missing, f"UBASE-DMA1 rd and wr (found {len(recs1)})")
        for m in recs1:
            r = self._fields(m, _UB1_KEYS)
            st = r["st"]
            ended = bool(st & (ST_DONE | ST_ERROR))
            each(
                self._grade,
                "CHK-DMA-UBASE1-END",
                ended and r["brb"] == _held(r["base"]),
                f"dir={m.group('dir')} base={r['base']:#010x} brb={r['brb']:#010x} "
                f"x={r['x']:#010x} st={st:#x} ended={int(ended)} expect_ended=1 "
                f"expect_brb={_held(r['base']):#010x} (sep_cpu_ctrl.rdl SEP_LOCAL_BASE_ADDR)",
            )
            # The window maps byte for byte from the base the register holds,
            # so the copy moves the 16 bytes at phys (cpu.adoc:59-63).
            got = [r[f"w{i}"] for i in range(_WORDS)]
            exp = [r[f"e{i}"] for i in range(_WORDS)]
            each(
                self._grade,
                "CHK-DMA-UBASE1",
                bool(st & ST_DONE) and not st & ST_ERROR and got == exp,
                f"dir={m.group('dir')} base={r['base']:#010x} x={r['x']:#010x} "
                f"phys={r['phys']:#010x} st={st:#x} got={[hex(v) for v in got]} "
                f"expect={[hex(v) for v in exp]} (cpu.adoc:59-63)",
            )
            each(self._check_status_clear, f"UBASE-DMA1/{m.group('dir')}", r)
        if bad:
            raise AssertionError("; ".join(bad))

    def _check_contend(self, text: str) -> None:
        """CHK-FETCH-CONTEND, CHK-DMA-CONTEND and CTRL-FETCH-CONTEND-OVERLAP."""
        r = self._fields(self._one(_CONT_RE, text, "CONTEND"), _CONT_KEYS)
        loop_ars = sum(
            1
            for b in self._ifu.since(0, "ar")
            if b.addr is not None and _LOOP_PHYS <= b.addr < _LOOP_PHYS + _LOOP_BYTES
        )
        self.logger.info(
            "INFO-FETCH-CONTEND LOG ifu_ar_in_loop=%d calls=%d busy_calls=%d chk=CHK-FETCH-CONTEND",
            loop_ars,
            r["calls"],
            r["busy"],
        )
        if r["busy"] < 1 or loop_ars < 1:
            msg = f"CTRL-MISSING CTRL-FETCH-CONTEND-OVERLAP: busy_calls={r['busy']} ifu_ar_in_loop={loop_ars}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CTRL-FETCH-CONTEND-OVERLAP seen: busy_calls=%d ifu_ar_in_loop=%d", r["busy"], loop_ars
        )
        expect_sum = (r["calls"] * r["n"]) & 0xFFFF_FFFF
        self._grade(
            "CHK-FETCH-CONTEND",
            r["calls"] >= 1 and r["sum"] == expect_sum,
            f"n={r['n']} calls={r['calls']} sum={r['sum']} expect={expect_sum}",
        )
        st = r["st"]
        self._grade(
            "CHK-DMA-CONTEND",
            bool(st & ST_DONE) and not st & ST_ERROR and r["nbad"] == 0 and r["csrc"] == r["cdst"],
            f"st={st:#x} nbad={r['nbad']} expect_nbad=0 "
            f"csrc={r['csrc']:#010x} cdst={r['cdst']:#010x}",
        )
        self._check_status_clear("CONTEND", r)

    def _check_umode_entry(self, lsu_xbar: SepFabricTap) -> None:
        """CTRL-UMODE-ENTRY: the U-mode leg ran and its load and store reached the crossbar."""
        found = _UMODE_RE.search(self.sb.console_text())
        if found is None:
            msg = "CTRL-UMODE-ENTRY FAIL: no UMODE-LEG record on the firmware console"
            self.logger.error(msg)
            raise AssertionError(msg)
        r = {k: int(found.group(k), 16) for k in _UMODE_KEYS}
        uaddr = r["uaddr"]
        ar = sum(a == uaddr for a in lsu_xbar.addrs(0, "ar"))
        aw = sum(a == uaddr for a in lsu_xbar.addrs(0, "aw"))
        line = (
            f"mcause={r['mcause']} mpp={r['mpp']:#x} ntrap={r['ntrap']} mepc={r['mepc']:#010x} "
            f"ustub={r['ustub']:#010x} uaddr={uaddr:#010x} pre={r['pre']:#010x} "
            f"load={r['load']:#010x} st={r['st']:#010x} rb={r['rb']:#010x} "
            f"lsu_xbar_ar={ar} lsu_xbar_aw={aw} expect_beats={_UMODE_BEATS}"
        )
        bad = []
        if r["mcause"] != _MCAUSE_ECALL_U or r["mpp"] != 0 or r["ntrap"] != 1:
            bad.append("no single ecall from U-mode")
        if not r["ustub"] <= r["mepc"] < r["ustub"] + _STUB_PAGE:
            bad.append("mepc outside the stub page")
        if r["pre"] == r["st"] or r["load"] != r["pre"] or r["rb"] != r["st"]:
            bad.append("marker round trip broken")
        if not _SRAM_BASE <= uaddr < _SRAM_BASE + _SRAM_SIZE:
            bad.append("uaddr outside SEP SRAM")
        if ar != _UMODE_BEATS or aw != _UMODE_BEATS:
            bad.append("PR-LSU-XBAR beat count at uaddr")
        if bad:
            msg = f"CTRL-UMODE-ENTRY FAIL: {'; '.join(bad)}: {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-UMODE-ENTRY PASS: %s", line)

    def _check_single_beat(self, ifu: SepFabricTap) -> None:
        """CHK-IFU-SINGLE-BEAT: AxLEN 0 on every PR-IFU read handshake, at least one."""
        expect = _SINGLE_BEAT_LEN
        beats = ifu.since(0, "ar")
        bad = [b for b in beats if b.len != expect]
        lens = "{" + ",".join(sorted({"X" if b.len is None else str(b.len) for b in beats})) + "}"
        line = (
            f"master=ifu tap=PR-IFU ch=ar count={len(beats)} len={lens} "
            f"mismatches={len(bad)} expect={expect}"
        )
        if not beats or bad:
            first = "; ".join(b.fmt() for b in bad[:4])
            msg = f"CHK-IFU-SINGLE-BEAT FAIL: {line} first_mismatch=[{first}] (fabric.adoc:38-39)"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-IFU-SINGLE-BEAT PASS: %s", line)
