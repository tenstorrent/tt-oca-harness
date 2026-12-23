# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A CPU LSU access through the local alias window answers as its direct twin.

The 768 MiB window at ``SEP_LOCAL_BASE_ADDR`` (reset ``0xD000_0000``) rewrites
to ``0x1000_0000`` (``hw/sys/sep/doc/fabric.adoc``, "Address Remapping" and
"Fabric Topology"; ``hw/sys/sep/doc/memory_map.adoc``), so the alias of a local
address is the direct address plus ``0xC000_0000`` at the reset base. After the
reset-base reads the firmware moves the window to a base B that the test draws
from the run seed, 16 MiB aligned in [``0xD100_0000``, ``0xEF00_0000``], inside the
legal range ``0xD000_0000`` to ``0xFFFF_FFFF`` of ``SEP_LOCAL_BASE_ADDR``
(``hw/sys/sep/doc/cpu.adoc:59-62``).

The ``alias_twin_test`` firmware runs on the CPU: the alias remap sits in the
core path, so the ``no_cpu`` splice cannot drive it. The host draws the values
from the run seed and patches them into the firmware parameter block. The
firmware writes the writable words at their direct addresses, reads one static
word of each unit class (cold scratch, AES ``CTRL_SHADOWED``, ``SEP_VERSION_ID``,
SPI host ``CSID``, entropy source ``COMPONENT_ID``) direct, alias, direct, reads
the SRAM start and last words direct then alias, writes a marker through the
alias of the scratch word and reads it back direct. It then writes B to
``SEP_LOCAL_BASE_ADDR`` and reads it back, reads the scratch word and SPI host
``CSID`` direct, through the moved alias at ``B + (direct - 0x1000_0000)``,
direct, writes a second marker through the moved alias of the scratch word and
reads it back direct, and restores the reset base. It prints every value. The
host grades the printed values against the seeded values and the RDL:

* CHK-TWIN: per unit class and SRAM word, the alias read equals the direct read
  and the two direct reads agree; a writable word equals its seeded value; AES
  ``CTRL_SHADOWED`` equals the RDL reset of its fields. Compares use the RDL
  field bits; the Reserved bits are logged. For the SRAM words PR-SRAM shows one
  read request for the direct read and one for the alias read, at one address.
* CHK-TWIN-WR: the marker written through the alias reads back at the direct
  address.
* CHK-TWIN-MOVED: ``SEP_LOCAL_BASE_ADDR`` reads back B; per word, the moved-alias
  read equals the direct read, the two direct reads agree and the direct read
  equals the expected value (the first marker for the scratch word, the seeded
  ``CSID``); the second marker written through the moved alias reads back at the
  direct address; ``SEP_LOCAL_BASE_ADDR`` reads back its reset value after the
  restore.

* CHK-CPU-AXPROT: every PR-CPU-LSU read and write carries AxPROT ``0b001``
  (``hw/sys/sep/doc/cpu.adoc``, table ``sep-cpu-axprot-table``).
* CHK-CPU-AXBURST, CHK-CPU-AXLOCK, CHK-CPU-AXQOS: every LSU AW and AR beat on
  the raw core port (PR-CPU-LSU-ATTR, before the alias remap) carries AxBURST
  ``0b01``, AxLOCK 0 and AxQOS ``0b0000``. The VeeR EL2 Programmer's Reference
  Manual (``complex-ports.md``, core complex signals; delegated by
  ``hw/sys/sep/doc/cpu.adoc``) states ``lsu_axi_awburst`` and
  ``lsu_axi_arburst`` "hardwired to 0b01", ``lsu_axi_awlock`` and
  ``lsu_axi_arlock`` "hardwired to 0", and ``lsu_axi_awqos`` and
  ``lsu_axi_arqos`` "hardwired to 0b0000". One line per beat and field; an X or
  Z fails. These three records and CHK-CPU-AXPROT are graded together, and the
  leaf raises once with every FAIL line.
* CHK-CPU-SINGLE-BEAT: every LSU read and write handshake on PR-LSU-XBAR and
  PR-LSU-ROM inside the graded window carries AxLEN 0, with at least one read
  and one write (``hw/sys/sep/doc/fabric.adoc:38-39``, "The CPU masters and the
  DMA issue single-beat transactions only"). An X or Z AxLEN fails.

* CHK-LSU-AXCACHE-MRAC: before the seed writes the firmware stores to and loads
  from one SRAM word direct (region ``0x1``, side-effect under the crt0
  ``mrac``), then sets region ``0xD`` cacheable and not side-effect, stores to
  and loads from the alias of the same word, then sets region ``0xD`` neither
  cacheable nor side-effect, stores to and loads from the alias of a second
  SRAM word, and restores the crt0 ``mrac``. Each ``mrac`` read-back equals the
  value written; CTRL-LSU-MRAC logs the four read-backs with their written
  values before the beats are graded. Every raw LSU beat (PR-CPU-LSU-ATTR) carries AxCACHE
  ``0b0000`` when the ``mrac`` side-effect bit of its region is set and
  ``0b1111`` otherwise (``hw/sys/sep/doc/cpu.adoc:123-125``); the cacheable
  bit takes no part in the golden. The ``mrac`` of a beat is the leg value for
  the attribute accesses and the crt0 value for every other beat. Each
  attribute access shows at least one beat on each of its channels. One line
  per attribute beat and one summary line for the other beats.
* CHK-LSU-AXREGION: every raw LSU beat carries AxREGION equal to bits [31:28]
  of its address, the address before the alias remap
  (``hw/sys/sep/doc/cpu.adoc:126-127``). One summary line.
* CHK-TWIN-MOVED-BUSERR: with the window at B, before the seed writes, the
  firmware loads from, stores to, and fetches at reset-base alias addresses
  below B, each armed by its own handler (``hw/sys/sep/doc/cpu.adoc:70-76``).
  The load takes exactly one NMI with ``mcause`` ``0xF000_0001``, the store
  exactly one with ``mcause`` ``0xF000_0000``; ``mdseac`` holds the access
  address (VeeR EL2 PRM, ``memory-map.md``, delegated by ``cpu.adoc``). The
  fetch takes exactly one exception with ``mcause`` ``0x1`` (instruction access
  fault) and ``mepc`` at the fetch address. The scratch word still holds the
  control marker after the store, so the store did not reach it. No NMI
  arrives while no access is armed.
* CHK-TWIN-UNMAPPED: with the window back at its reset base, the firmware
  loads from and stores to the alias ``0xDF00_0000``, each armed. The window
  rewrites it to ``0x1F00_0000`` (``hw/sys/sep/doc/cpu.adoc:50-51, 59-68``), a
  Reserved row that answers DECERR on reads and writes
  (``hw/sys/sep/regs/include/sep_memory_map.rdl``, ``OCAH_SEP_DECERR`` gap
  response; generated map, row ``0x1200_0000``-``0x1FFF_FFFF``). The load takes
  exactly one NMI with ``mcause`` ``0xF000_0001``, the store exactly one with
  ``mcause`` ``0xF000_0000``, and ``mdseac`` holds ``0xDF00_0000``
  (``hw/sys/sep/doc/cpu.adoc:72-75``; VeeR EL2 PRM, ``memory-map.md``). On
  PR-LSU-XBAR the request leaves the LSU demux as one AR and one AW at
  ``0x1F00_0000``, and the R and B beat with the ID of each answers DECERR.
* CTRL-TWIN-UNMAPPED: the raw LSU port (PR-CPU-LSU-ATTR) shows one AR and one
  AW at ``0xDF00_0000``, so the accesses reach the alias remap.
* CTRL-TWIN-MOVED-BUSERR: in the same leg, before the faulting accesses, a
  store and a load through the moved alias of the scratch word and a call of a
  two-word SRAM routine through its moved alias complete with no NMI and no
  exception: the load and a direct read return the marker, and the routine
  returns 42. ``SEP_LOCAL_BASE_ADDR`` reads back B, then its reset value.

An X in a read value makes the console byte unknown, and the console sampler
of ``sep_base_test`` raises on it, so the leaf fails on VCS. PR-SRAM records an
unknown field as None, which the SRAM part of CHK-TWIN fails.

Functional coverage: the graded window opens after the CPU is released and
stays open until every check of the run has passed. The ``cp_local_alias_twin``
and ``cp_local_alias_moved`` cells of each LSU request in the window, the LSU
cells of ``cp_cpu_single_beat`` and ``cp_master_ch`` and the ``cp_component_id``
reset-value read are held and sample only when ``twin_pass``
(``env/sep_fcov_gate.set_twin_pass``) rises after the last check; a FAIL closes
the window, which drops them. An LSU AxPROT other than ``0b001`` samples an
illegal bin of ``cp_master_ch`` at once.

The leaf drives no LSU access to the extension window. The only accesses to the
reset-base alias while the window is at B are the armed accesses of
CHK-TWIN-MOVED-BUSERR.

cpu / ``+skip_fuse_sense``: the leaf reads no fuse data.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_boot_scoreboard import SepBootScoreboard
from env.sep_dtcm_param_patch import patch_param_block
from env.sep_fabric_tap import (
    AXPROT_LSU,
    SepFabricTap,
    check_axfield,
    check_axprot,
    log_axprot,
)
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_twin_pass
from env.sep_field_compare import field_compare
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import register_fields, sym

_TEST = "sep_cpu_lsu_alias_window_twin_test"
_DV_ROOT = str(Path(__file__).resolve().parents[3])
_FW_DIR = os.path.join(_DV_ROOT, "fw", "build", "tests", "alias_twin_test")
_ITCM_HEX = os.path.join(_FW_DIR, "alias_twin_test.itcm.hex")
_DTCM_HEX = os.path.join(_FW_DIR, "alias_twin_test.dtcm.hex")

_ICCM_BASE = sym("SEP_ICCM_MEM_BASE_ADDR")
_MAX_RUN_CYCLES = 2_000_000
_NO_BOOT_CYCLES = 80_000
_PROGRESS_EVERY = 5_000
_BANNER = "SEP CPU LSU alias twin test"
# AxLEN of a single-beat transaction: the AXI beat count minus one (AMBA AXI,
# AxLEN). hw/sys/sep/doc/fabric.adoc:38-39 states single-beat CPU transactions.
_SINGLE_BEAT_LEN = 0
# The LSU AXI ports after the core's ROM / crossbar split.
_LSU_SPLIT_TAPS = ("PR-LSU-XBAR", "PR-LSU-ROM")
# Clocks the pass label stays high before it returns to 0.
_LABEL_CLK = 2

# Must equal TWIN_PARAM_MAGIC of fw/tests/alias_twin_test/alias_twin_test.c.
_PARAM_MAGIC = 0xA7C1D3E5

_SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
_SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
_WINDOW_BASE = sym("SEP_CPU_CTRL_SEP_LOCAL_BASE_ADDR_REG_DEFAULT")
# The alias window maps onto the local region, whose direct addresses begin at
# the SEP map base (fabric.adoc, SEP CPU local-alias traffic: 0x1000_0000).
_LOCAL_BASE = sym("SEP_TOP_REG_MAP_BASE_ADDR")
_ALIAS_DELTA = _WINDOW_BASE - _LOCAL_BASE

# LSU side-band fields that the VeeR EL2 PRM (complex-ports.md, core complex
# signals) states as hardwired: (record, tap field, value, width in bits).
_LSU_AXFIELDS = (
    ("CHK-CPU-AXBURST", "burst", 0b01, 2),
    ("CHK-CPU-AXLOCK", "lock", 0, 1),
    ("CHK-CPU-AXQOS", "qos", 0b0000, 4),
)
# SRAM word of the attribute accesses. Must equal ATTR_WORD - SRAM_BASE of
# fw/tests/alias_twin_test/alias_twin_test.c.
_ATTR_OFF = 0x40
# mrac holds two bits per 256 MiB region r: bit 2r cacheable, bit 2r+1
# side-effect (VeeR EL2 PRM, memory-map.md, mrac).
_MRAC_REGION_SHIFT = 28
# SRAM word of the accesses with region 0xD neither cacheable nor side-effect.
# Must equal ATTR_NEUTRAL_WORD - SRAM_BASE of the firmware.
_ATTR_NEUTRAL_OFF = 0x48
# mrac values the firmware writes. _MRAC_BOOT is the crt0 value
# (fw/startup/crt0.s); _MRAC_CACHEABLE sets region 0xD to 0b01 and
# _MRAC_NEUTRAL sets it to 0b00. Must equal MRAC_* of the firmware.
_MRAC_BOOT = 0xA8AA_AAAA
_MRAC_CACHEABLE = 0xA4AA_AAAA
_MRAC_NEUTRAL = 0xA0AA_AAAA
# hw/sys/sep/doc/cpu.adoc:123-125: LSU AxCACHE per the mrac side-effect bit.
_AXCACHE_SIDE_EFFECT = 0b0000
_AXCACHE_OTHER = 0b1111

# Bus-error leg. Must equal CODE_WORD - SRAM_BASE, BUSERR_CTL_MARK and
# CODE_RET_VAL of the firmware.
_CODE_OFF = 0x80
_BUSERR_CTL_MARK = 0xC7A1_1E55
_CODE_RET_VAL = 42
# hw/sys/sep/doc/cpu.adoc:70-76: bus-error NMI causes; an instruction access
# fault is mcause 0x0000_0001 (VeeR EL2 PRM, adaptations.md, table "Machine
# Cause Register", at the veer_el2 rev in Bender.yml).
_MCAUSE_NMI_LOAD = 0xF000_0001
_MCAUSE_NMI_STORE = 0xF000_0000
_MCAUSE_IFETCH_ACCESS = 0x1
_WINDOW_TOP = 0xFFFF_FFFF
# Unmapped-alias leg. Must equal UNMAPPED_OFF of the firmware. At the reset base
# the alias rewrites to a Reserved row of the SEP Local region, which answers
# DECERR (hw/sys/sep/regs/include/sep_memory_map.rdl, OCAH_SEP_DECERR).
_UNMAPPED_OFF = 0x0F00_0000
_UNMAPPED_ALIAS = _WINDOW_BASE + _UNMAPPED_OFF
_UNMAPPED_DIRECT = _LOCAL_BASE + _UNMAPPED_OFF
_RESP_DECERR = 0b11

# Unit class -> (direct address, writable). The firmware reads the same words.
_UNITS: dict[str, tuple[int, bool]] = {
    "scratch": (sym("SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_3__REG_ADDR"), True),
    "aes_word": (sym("AES_CTRL_SHADOWED_REG_ADDR"), False),
    "sys_csr": (sym("SEP_CPU_CTRL_SEP_VERSION_ID_REG_ADDR"), False),
    "spi_word": (sym("SPI_CONTROLLER_CSID_REG_ADDR"), True),
    "esrc_word": (sym("ENTROPY_SOURCE_COMPONENT_ID_REG_ADDR"), False),
}
_SRAM_WORDS: dict[str, int] = {
    "sram_start": _SRAM_BASE,
    "sram_end": _SRAM_BASE + _SRAM_SIZE - 4,
}

_HEX = r"0x([0-9a-f]{8})"
_RE_PARAMS = re.compile(
    rf"TWIN-PARAMS scratch={_HEX} csid={_HEX} sram_start={_HEX} sram_end={_HEX} marker={_HEX}"
    rf" local_base={_HEX} moved_base={_HEX} moved_marker={_HEX}"
)
_RE_STATIC = re.compile(rf"TWIN unit=(\w+) d1={_HEX} a={_HEX} d2={_HEX}\n")
_RE_SRAM = re.compile(rf"TWIN unit=(\w+) d1={_HEX} a={_HEX}\n")
_RE_WR = re.compile(rf"TWIN-WR alias={_HEX} direct={_HEX}")
_RE_MOVED_BASE = re.compile(rf"TWIN-MOVED-BASE base={_HEX} readback={_HEX}")
_RE_MOVED = re.compile(rf"TWIN-MOVED unit=(\w+) d1={_HEX} a={_HEX} d2={_HEX}\n")
_RE_MOVED_WR = re.compile(rf"TWIN-MOVED-WR alias={_HEX} direct={_HEX}")
_RE_MOVED_RESTORE = re.compile(rf"TWIN-MOVED-RESTORE readback={_HEX}")
_RE_ATTR = re.compile(
    rf"TWIN-ATTR word={_HEX} alias={_HEX} neutral={_HEX} mrac_side_effect={_HEX}"
    rf" mrac_cacheable={_HEX} mrac_neutral={_HEX} mrac_restored={_HEX}"
)
_RE_BUSERR_CTL = re.compile(
    rf"TWIN-BUSERR-CTL base={_HEX} readback={_HEX} ld={_HEX} st={_HEX} fn={_HEX}"
    rf" nmi={_HEX} traps={_HEX}"
)
_RE_BUSERR = re.compile(
    rf"TWIN-BUSERR kind=(ld|st|if) addr={_HEX} n={_HEX} mcause={_HEX} addr_csr={_HEX}"
    rf" mepc={_HEX} scratch={_HEX}"
)
_RE_BUSERR_RESTORE = re.compile(rf"TWIN-BUSERR-RESTORE readback={_HEX}")
_RE_UNMAPPED = re.compile(
    rf"TWIN-UNMAPPED kind=(ld|st) addr={_HEX} n={_HEX} mcause={_HEX} addr_csr={_HEX}"
)
_RE_NMI_STRAY = re.compile(rf"TWIN-NMI-STRAY n={_HEX} mcause={_HEX}")

# Moved window base B: 16 MiB aligned in [_MOVED_LO, _MOVED_HI]. The range keeps
# B above the reset base and keeps every moved alias the leaf uses below 2**32.
_MOVED_LO = 0xD100_0000
_MOVED_HI = 0xEF00_0000
_MOVED_ALIGN = 0x0100_0000
# Units read through the moved window.
_MOVED_UNITS = ("scratch", "spi_word")


def _alias(direct: int) -> int:
    return direct + _ALIAS_DELTA


def _moved_alias(direct: int, base: int) -> int:
    return direct + base - _LOCAL_BASE


def _word_fields(addr: int) -> tuple[int, int]:
    """(field mask, RDL reset) of the low 32 bits of the register at ``addr``.

    A 32-bit CPU load of a 64-bit register returns its bits [31:0]. A field with
    no RDL reset contributes 0 to the reset; the leaf grades a reset only for AES
    ``CTRL_SHADOWED``, ``SEP_VERSION_ID`` and the entropy source ``COMPONENT_ID``,
    whose fields all declare one.
    """
    _width, fields = register_fields(addr)
    mask = 0
    reset = 0
    for f in fields:
        if f.lsb >= 32:
            continue
        m = f.mask & 0xFFFF_FFFF
        mask |= m
        if f.reset is not None:
            reset |= (f.reset << f.lsb) & m
    return mask, reset


@dataclass(frozen=True)
class SepAliasTwinCfg:
    """Seeded static values, SRAM values and marker of one run."""

    seed: int
    scratch: int
    csid: int
    sram_start: int
    sram_end: int
    marker: int
    moved_base: int
    moved_marker: int

    @classmethod
    def from_seed(cls, seed: int) -> "SepAliasTwinCfg":
        # A pure function of the seed, so `--stage sim --seed N` replays a leaf.
        rng = SepSeededRng(seed)
        vals: list[int] = []
        while len(vals) < 5:
            # Non-zero and pairwise different: a write that lands on another
            # word, or not at all, then reads back a different value.
            v = rng.getrandbits(32)
            if v != 0 and v not in vals:
                vals.append(v)
        moved_base = _MOVED_LO + _MOVED_ALIGN * rng.randrange(
            (_MOVED_HI - _MOVED_LO) // _MOVED_ALIGN + 1
        )
        # Differs from the first marker, so a moved-alias write that is lost
        # leaves the scratch word at a different value.
        moved_marker = 0
        while moved_marker == 0 or moved_marker in vals:
            moved_marker = rng.getrandbits(32)
        return cls(seed, *vals, moved_base, moved_marker)

    def param_words(self) -> list[int]:
        return [
            _PARAM_MAGIC,
            self.scratch,
            self.csid,
            self.sram_start,
            self.sram_end,
            self.marker,
            _LOCAL_BASE,
            self.moved_base,
            self.moved_marker,
        ]


@pyuvm.test()
class sep_cpu_lsu_alias_window_twin_test(sep_base_test):
    """An alias read of each local unit class and SRAM edge word equals its direct twin."""

    build_env = False
    required_evidence = (
        "CHK-TWIN",
        "CHK-TWIN-WR",
        "CHK-TWIN-MOVED",
        "CHK-CPU-AXPROT",
        "CHK-CPU-AXBURST",
        "CHK-CPU-AXLOCK",
        "CHK-CPU-AXQOS",
        "CHK-CPU-SINGLE-BEAT",
        "CHK-LSU-AXCACHE-MRAC",
        "CHK-LSU-AXREGION",
        "CHK-TWIN-MOVED-BUSERR",
        "CHK-TWIN-UNMAPPED",
    )

    def build_phase(self) -> None:
        super().build_phase()
        self.sb = SepBootScoreboard("sb", self)

    def _stage_dtcm(self) -> str:
        cfg = SepAliasTwinCfg.from_seed(self.random_seed())
        patched = os.path.join(os.getcwd(), "sep_dtcm_alias_twin.hex")
        patch_param_block(_DTCM_HEX, patched, _PARAM_MAGIC, cfg.param_words())
        self.logger.info(
            "alias twin RANDCFG seed=%d scratch=0x%08x csid=0x%08x sram_start=0x%08x "
            "sram_end=0x%08x marker=0x%08x window_base=0x%08x moved_base=0x%08x "
            "moved_marker=0x%08x",
            cfg.seed,
            cfg.scratch,
            cfg.csid,
            cfg.sram_start,
            cfg.sram_end,
            cfg.marker,
            _WINDOW_BASE,
            cfg.moved_base,
            cfg.moved_marker,
        )
        self._cfg = cfg
        return patched

    async def _open_window(self) -> None:
        # The CPU is released; everything the firmware does from here is the
        # graded stimulus of this entry. twin_pass 0 starts the instance.
        open_graded_window(_TEST, self.logger)
        set_twin_pass(False, self.logger)
        for tap in self._lsu_split.values():
            tap.start()

    async def _release(self) -> None:
        """Every check of the run passed: twin_pass 1 samples the held cells."""
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        set_twin_pass(True, self.logger)
        await ClockCycles(clk, _LABEL_CLK)
        set_twin_pass(False, self.logger)
        close_graded_window(self.logger)

    async def run_scenario(self) -> None:
        self.sb.expected_line = _BANNER
        dtcm = self._stage_dtcm()
        sram = SepFabricTap("PR-SRAM").start()
        # CHK-CPU-AXPROT grades the LSU AxPROT; the IFU AxPROT is logged only here.
        cpu_lsu = SepFabricTap("PR-CPU-LSU").start()
        # CHK-CPU-AXBURST/AXLOCK/AXQOS, CHK-LSU-AXCACHE-MRAC and
        # CHK-LSU-AXREGION: the raw LSU port.
        cpu_attr = SepFabricTap("PR-CPU-LSU-ATTR").start()
        cpu_ifu = SepFabricTap("PR-CPU-IFU", xz_fail=False).start()
        # CHK-CPU-SINGLE-BEAT: the LSU AxLEN after the split, over the window.
        self._lsu_split = {n: SepFabricTap(n) for n in _LSU_SPLIT_TAPS}
        try:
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
                await sram.stop()
                await cpu_lsu.stop()
                await cpu_attr.stop()
                await cpu_ifu.stop()
                for tap in self._lsu_split.values():
                    await tap.stop()
                log_axprot(self.logger, cpu_lsu, "lsu", "ar", "M")
                log_axprot(self.logger, cpu_lsu, "lsu", "aw", "M")
                log_axprot(
                    self.logger,
                    cpu_ifu,
                    "ifu",
                    "ar",
                    "M",
                    leaf="sep_cpu_ifu_lsu_alias_remap_matrix_test",
                )
                # Graded also when the boot raised, so a run that stalls still
                # logs every field of every beat.
                attr_fails = self._grade_lsu_attr(cpu_lsu, cpu_attr)

            if attr_fails:
                raise AssertionError(
                    f"{len(attr_fails)} LSU AXI attribute failure(s):\n" + "\n".join(attr_fails)
                )
            self._check_single_beat()

            # Grade the printed values first: a firmware that trapped part way
            # still names the first word whose alias read went wrong.
            console = self.sb.console_text()
            self._check_params(console)
            self._check_attr(console, cpu_attr)
            self._check_buserr(console)
            self._check_unmapped(console, cpu_attr)
            self._check_twin(console, sram)
            self._check_twin_wr(console)
            self._check_twin_moved(console)
            assert "TWIN-DONE" in console, "CHK-TWIN FAIL: firmware console has no TWIN-DONE line"
            assert self.sb.fw_done and self.sb.fw_pass, (
                "CHK-TWIN FAIL: the alias_twin_test firmware did not complete with PASS "
                f"(done={self.sb.fw_done} pass={self.sb.fw_pass})"
            )
        except BaseException:
            # A FAIL closes the window first, which drops the held cells.
            close_graded_window(self.logger)
            raise
        await self._release()

    def _grade_lsu_attr(self, cpu_lsu: SepFabricTap, cpu_attr: SepFabricTap) -> list[str]:
        """CHK-CPU-AXPROT, CHK-CPU-AXBURST, CHK-CPU-AXLOCK, CHK-CPU-AXQOS.

        Grades every record on both channels and returns every FAIL line, so
        one run reports every field that differs.
        """
        fails: list[str] = []
        for ch in ("ar", "aw"):
            try:
                check_axprot(self.logger, "CHK-CPU-AXPROT", cpu_lsu, "lsu", ch, AXPROT_LSU)
            except AssertionError as exc:
                fails.append(str(exc))
            for chk, fld, expect, width in _LSU_AXFIELDS:
                cite = f"VeeR EL2 PRM complex-ports.md, lsu_axi_{ch}{fld}"
                fails += check_axfield(
                    self.logger, chk, cpu_attr, "lsu", ch, fld, expect, width, cite
                )
        return fails

    def _check_attr(self, console: str, cpu_attr: SepFabricTap) -> None:
        """CHK-LSU-AXCACHE-MRAC and CHK-LSU-AXREGION over every raw LSU beat."""
        m = _RE_ATTR.search(console)
        assert m is not None, "CHK-LSU-AXCACHE-MRAC FAIL: firmware console has no TWIN-ATTR line"
        word, alias, neutral, mrac_se, mrac_c, mrac_n, mrac_rst = (int(x, 16) for x in m.groups())
        want = (
            _SRAM_BASE + _ATTR_OFF,
            _alias(_SRAM_BASE + _ATTR_OFF),
            _alias(_SRAM_BASE + _ATTR_NEUTRAL_OFF),
        )
        assert (word, alias, neutral) == want, (
            f"CHK-LSU-AXCACHE-MRAC FAIL: firmware accessed word=0x{word:08x} "
            f"alias=0x{alias:08x} neutral=0x{neutral:08x}, model "
            + " ".join(f"0x{a:08x}" for a in want)
        )
        for kind, got, exp in (
            ("side_effect", mrac_se, _MRAC_BOOT),
            ("cacheable", mrac_c, _MRAC_CACHEABLE),
            ("neutral", mrac_n, _MRAC_NEUTRAL),
            ("restored", mrac_rst, _MRAC_BOOT),
        ):
            assert got == exp, (
                f"CHK-LSU-AXCACHE-MRAC FAIL: mrac {kind} read back 0x{got:08x}, written 0x{exp:08x}"
            )
        # The beat grading below takes the mrac of each leg from the written
        # value; these read-backs show each write landed before its leg.
        self.logger.info(
            "CTRL-LSU-MRAC PASS: side_effect rb=0x%08x wr=0x%08x cacheable rb=0x%08x wr=0x%08x "
            "neutral rb=0x%08x wr=0x%08x restored rb=0x%08x wr=0x%08x",
            mrac_se,
            _MRAC_BOOT,
            mrac_c,
            _MRAC_CACHEABLE,
            mrac_n,
            _MRAC_NEUTRAL,
            mrac_rst,
            _MRAC_BOOT,
        )
        legs = {
            word: ("side_effect", _MRAC_BOOT),
            alias: ("cacheable", _MRAC_CACHEABLE),
            neutral: ("neutral", _MRAC_NEUTRAL),
        }
        fails: list[str] = []
        seen = {(a, ch): 0 for a in legs for ch in ("aw", "ar")}
        other = 0
        for b in cpu_attr.beats:
            if b.addr is None:
                fails.append(f"CHK-LSU-AXCACHE-MRAC FAIL: X/Z address on {b.fmt()}")
                continue
            kind, mrac = legs.get(b.addr, ("other", _MRAC_BOOT))
            region = b.addr >> _MRAC_REGION_SHIFT
            side_effect = (mrac >> (2 * region + 1)) & 1
            exp = _AXCACHE_SIDE_EFFECT if side_effect else _AXCACHE_OTHER
            line = (
                f"kind={kind} ch={b.ch} beat={b.seq} addr=0x{b.addr:08x} region=0x{region:x} "
                f"mrac=0x{mrac:08x} cache={'X' if b.cache is None else f'0b{b.cache:04b}'} "
                f"expect=0b{exp:04b} (cpu.adoc:123-125)"
            )
            if b.cache != exp:
                fails.append(f"CHK-LSU-AXCACHE-MRAC FAIL: {line}")
            elif kind != "other":
                self.logger.info("CHK-LSU-AXCACHE-MRAC PASS: %s", line)
            if kind == "other":
                other += 1
            else:
                seen[(b.addr, b.ch)] += 1
            if b.region != region:
                got = "X" if b.region is None else f"0x{b.region:x}"
                fails.append(
                    f"CHK-LSU-AXREGION FAIL: ch={b.ch} beat={b.seq} addr=0x{b.addr:08x} "
                    f"region={got} expect=0x{region:x} (cpu.adoc:126-127)"
                )
        fails += [
            f"CHK-LSU-AXCACHE-MRAC FAIL: no raw LSU {ch} beat for the {legs[a][0]} access "
            f"at 0x{a:08x}"
            for (a, ch), n in seen.items()
            if n == 0
        ]
        if fails:
            for f in fails:
                self.logger.error(f)
            raise AssertionError(
                f"{len(fails)} LSU AxCACHE/AxREGION failure(s):\n" + "\n".join(fails)
            )
        self.logger.info(
            "CHK-LSU-AXCACHE-MRAC PASS: other beats count=%d mrac=0x%08x mismatches=0 "
            "(cpu.adoc:123-125)",
            other,
            _MRAC_BOOT,
        )
        self.logger.info(
            "CHK-LSU-AXREGION PASS: beats=%d mismatches=0 (cpu.adoc:126-127)",
            len(cpu_attr.beats),
        )

    def _check_buserr(self, console: str) -> None:
        """CTRL-TWIN-MOVED-BUSERR, then CHK-TWIN-MOVED-BUSERR."""
        base = self._cfg.moved_base
        scratch = _UNITS["scratch"][0]
        mask, _ = _word_fields(scratch)
        out = {
            "ld": _alias(scratch),
            "st": _alias(scratch),
            "if": _alias(_SRAM_BASE + _CODE_OFF),
        }
        for kind, addr in out.items():
            assert _WINDOW_BASE <= addr < base <= _WINDOW_TOP, (
                f"CHK-TWIN-MOVED-BUSERR FAIL: model address 0x{addr:08x} of {kind} is not "
                f"in [0x{_WINDOW_BASE:08x}, moved base 0x{base:08x})"
            )

        m = _RE_BUSERR_CTL.search(console)
        assert m is not None, "CTRL-TWIN-MOVED-BUSERR FAIL: firmware console has no TWIN-BUSERR-CTL"
        wrote, rb, ld, rd, fn, nmi, traps = (int(x, 16) for x in m.groups())
        line = (
            f"base=0x{wrote:08x} readback=0x{rb:08x} expect_base=0x{base:08x} "
            f"moved_ld=0x{ld:08x} direct_rd=0x{rd:08x} marker=0x{_BUSERR_CTL_MARK:08x} "
            f"fn=0x{fn:x} expect_fn=0x{_CODE_RET_VAL:x} nmi={nmi} traps={traps}"
        )
        ok = (
            wrote == rb == base
            and field_compare(ld, _BUSERR_CTL_MARK, mask).ok
            and field_compare(rd, _BUSERR_CTL_MARK, mask).ok
            and fn == _CODE_RET_VAL
            and nmi == 0
            and traps == 0
        )
        assert ok, f"CTRL-TWIN-MOVED-BUSERR FAIL: {line}"
        self.logger.info("CTRL-TWIN-MOVED-BUSERR PASS: %s", line)

        recs = {
            r.group(1): [int(x, 16) for x in r.groups()[1:]] for r in _RE_BUSERR.finditer(console)
        }
        for kind, cause in (
            ("ld", _MCAUSE_NMI_LOAD),
            ("st", _MCAUSE_NMI_STORE),
            ("if", _MCAUSE_IFETCH_ACCESS),
        ):
            assert kind in recs, f"CHK-TWIN-MOVED-BUSERR FAIL: no TWIN-BUSERR kind={kind} line"
            addr, n, mcause, mdseac, mepc, after = recs[kind]
            # The fetch fault names its address in mepc, a bus error in mdseac.
            where = mepc if kind == "if" else mdseac
            line = (
                f"kind={kind} base=0x{base:08x} addr=0x{addr:08x} expect_addr=0x{out[kind]:08x} "
                f"n={n} mcause=0x{mcause:08x} expect_mcause=0x{cause:08x} mdseac=0x{mdseac:08x} "
                f"mepc=0x{mepc:08x} scratch=0x{after:08x} expect_scratch=0x{_BUSERR_CTL_MARK:08x} "
                "(cpu.adoc:70-76)"
            )
            ok = (
                addr == where == out[kind]
                and n == 1
                and mcause == cause
                and field_compare(after, _BUSERR_CTL_MARK, mask).ok
            )
            assert ok, f"CHK-TWIN-MOVED-BUSERR FAIL: {line}"
            self.logger.info("CHK-TWIN-MOVED-BUSERR PASS: %s", line)

        m = _RE_BUSERR_RESTORE.search(console)
        assert m is not None, "CTRL-TWIN-MOVED-BUSERR FAIL: no TWIN-BUSERR-RESTORE line"
        restored = int(m.group(1), 16)
        assert restored == _WINDOW_BASE, (
            f"CTRL-TWIN-MOVED-BUSERR FAIL: SEP_LOCAL_BASE_ADDR read 0x{restored:08x} after the "
            f"restore, expected 0x{_WINDOW_BASE:08x}"
        )
        m = _RE_NMI_STRAY.search(console)
        assert m is not None, "CHK-TWIN-MOVED-BUSERR FAIL: no TWIN-NMI-STRAY line"
        stray, stray_mc = (int(x, 16) for x in m.groups())
        assert stray == 0, (
            f"CHK-TWIN-MOVED-BUSERR FAIL: {stray} NMI(s) while no access was armed, "
            f"last mcause=0x{stray_mc:08x}"
        )
        self.logger.info("CHK-TWIN-MOVED-BUSERR PASS: restored=0x%08x stray_nmi=0", restored)

    def _check_unmapped(self, console: str, cpu_attr: SepFabricTap) -> None:
        """CTRL-TWIN-UNMAPPED, then CHK-TWIN-UNMAPPED."""
        raw = {
            ch: [b for b in cpu_attr.since(0, ch) if b.addr == _UNMAPPED_ALIAS]
            for ch in ("ar", "aw")
        }
        line = (
            f"alias=0x{_UNMAPPED_ALIAS:08x} raw_ar={len(raw['ar'])} raw_aw={len(raw['aw'])} "
            "expect=1,1"
        )
        assert len(raw["ar"]) == 1 and len(raw["aw"]) == 1, f"CTRL-MISSING TWIN-UNMAPPED: {line}"
        self.logger.info("CTRL-TWIN-UNMAPPED PASS: %s", line)

        xbar = self._lsu_split["PR-LSU-XBAR"]
        port = {}
        for ch, rsp in (("ar", "r"), ("aw", "b")):
            reqs = [b for b in xbar.since(0, ch) if b.addr == _UNMAPPED_DIRECT]
            resp = None
            if len(reqs) == 1:
                later = [
                    b for b in xbar.since(0, rsp) if b.seq > reqs[0].seq and b.id == reqs[0].id
                ]
                resp = later[0].resp if later else None
            port[ch] = (len(reqs), resp)

        recs = {
            r.group(1): [int(x, 16) for x in r.groups()[1:]] for r in _RE_UNMAPPED.finditer(console)
        }
        for kind, cause, ch in (("ld", _MCAUSE_NMI_LOAD, "ar"), ("st", _MCAUSE_NMI_STORE, "aw")):
            assert kind in recs, f"CHK-TWIN-UNMAPPED FAIL: no TWIN-UNMAPPED kind={kind} line"
            addr, n, mcause, mdseac = recs[kind]
            n_req, resp = port[ch]
            line = (
                f"kind={kind} addr=0x{addr:08x} expect_addr=0x{_UNMAPPED_ALIAS:08x} n={n} "
                f"mcause=0x{mcause:08x} expect_mcause=0x{cause:08x} mdseac=0x{mdseac:08x} "
                f"xbar_{ch}@0x{_UNMAPPED_DIRECT:08x}={n_req} xbar_resp={resp} "
                f"expect_resp={_RESP_DECERR} (cpu.adoc:59-68,72-75; sep_memory_map.rdl gap DECERR)"
            )
            ok = (
                addr == mdseac == _UNMAPPED_ALIAS
                and n == 1
                and mcause == cause
                and n_req == 1
                and resp == _RESP_DECERR
            )
            assert ok, f"CHK-TWIN-UNMAPPED FAIL: {line}"
            self.logger.info("CHK-TWIN-UNMAPPED PASS: %s", line)

    def _check_single_beat(self) -> None:
        """CHK-CPU-SINGLE-BEAT: AxLEN 0 on every LSU AR and AW after the split."""
        expect = _SINGLE_BEAT_LEN
        for ch in ("ar", "aw"):
            per_tap = {n: t.since(0, ch) for n, t in self._lsu_split.items()}
            beats = [b for bs in per_tap.values() for b in bs]
            bad = [b for b in beats if b.len != expect]
            lens = (
                "{" + ",".join(sorted({"X" if b.len is None else str(b.len) for b in beats})) + "}"
            )
            counts = " ".join(f"{n}={len(bs)}" for n, bs in per_tap.items())
            line = (
                f"master=lsu ch={ch} count={len(beats)} {counts} len={lens} "
                f"mismatches={len(bad)} expect={expect}"
            )
            if not beats or bad:
                first = "; ".join(b.fmt() for b in bad[:4])
                msg = (
                    f"CHK-CPU-SINGLE-BEAT FAIL: {line} first_mismatch=[{first}] (fabric.adoc:38-39)"
                )
                self.logger.error(msg)
                raise AssertionError(msg)
            self.logger.info("CHK-CPU-SINGLE-BEAT PASS: %s", line)

    def _check_params(self, console: str) -> None:
        cfg = self._cfg
        m = _RE_PARAMS.search(console)
        assert m is not None, "CHK-TWIN FAIL: firmware console has no TWIN-PARAMS line"
        got = [int(x, 16) for x in m.groups()]
        want = cfg.param_words()[1:]
        assert got == want, (
            "CHK-TWIN FAIL: the firmware did not consume the patched parameter block "
            f"(printed {[hex(x) for x in got]}, patched {[hex(x) for x in want]}); "
            "the patch was inert or the image is stale"
        )

    def _check_twin(self, console: str, sram: SepFabricTap) -> None:
        cfg = self._cfg
        seeded = {"scratch": cfg.scratch, "spi_word": cfg.csid}
        static_lines = {m.group(1): m.groups()[1:] for m in _RE_STATIC.finditer(console)}
        srams = {m.group(1): m.groups()[1:] for m in _RE_SRAM.finditer(console)}

        for unit, (direct, writable) in _UNITS.items():
            assert unit in static_lines, f"CHK-TWIN FAIL: unit={unit} has no TWIN console line"
            d1, a, d2 = (int(x, 16) for x in static_lines[unit])
            mask, rdl_reset = _word_fields(direct)
            alias = _alias(direct)
            if writable:
                expect = seeded[unit]
                src = "seeded"
            else:
                # Every field of these read-only words declares an RDL reset.
                expect = rdl_reset
                src = "rdl_reset"
            cmp_d1 = field_compare(d1, expect, mask)
            cmp_a = field_compare(a, d1, mask)
            cmp_d2 = field_compare(d2, d1, mask)
            line = (
                f"unit={unit} direct=0x{direct:08x} alias=0x{alias:08x} value=0x{d1 & mask:08x} "
                f"field_mask=0x{mask:08x} rsvd=0x{cmp_d1.rsvd:x} "
                f"alias_rsvd=0x{cmp_a.rsvd:x} d2_rsvd=0x{cmp_d2.rsvd:x} expect_src={src} "
                f"expect=0x{expect & mask:08x} alias_value=0x{a & mask:08x} "
                f"direct2_value=0x{d2 & mask:08x}"
            )
            assert cmp_d1.ok, f"CHK-TWIN FAIL: {line} match=0 (direct read differs from expect)"
            assert cmp_a.ok, f"CHK-TWIN FAIL: {line} match=0 (alias read differs from direct)"
            assert cmp_d2.ok, f"CHK-TWIN FAIL: {line} match=0 (second direct read differs)"
            self.logger.info("CHK-TWIN PASS: %s match=1", line)

        # SRAM words: the console values, then the PR-SRAM address compare. The
        # firmware makes exactly two SRAM writes (start word, then last word),
        # then reads start direct, start alias, last direct, last alias, in
        # program order. A partial-word write may add a read-modify-write read
        # before its write, so only the reads after the last write are graded.
        reqs = sram.since(0, "req")
        for b in reqs:
            self.logger.info("INFO-PR-SRAM req %s", b.fmt())
        # The write data and strobe of a read request carry no contract, so only
        # the address and the direction must be known.
        unknown = [b for b in reqs if b.addr is None or b.we is None]
        assert not unknown, "CHK-TWIN FAIL: a PR-SRAM address or direction is X or Z: " + "; ".join(
            b.fmt() for b in unknown
        )
        writes = [b for b in reqs if b.we == 1]
        assert len(writes) >= 2, (
            f"CHK-TWIN FAIL: PR-SRAM shows {len(writes)} SRAM write request(s), expected the two "
            "seed writes of the start and last words"
        )
        w_start, w_end = writes[-2], writes[-1]
        reads = [b for b in reqs if b.seq > w_end.seq and b.we == 0]
        assert len(reads) == 4, (
            f"CHK-TWIN FAIL: PR-SRAM shows {len(reads)} SRAM read request(s) after the seed "
            "writes, expected 4 (start direct, start alias, last direct, last alias): "
            + "; ".join(b.fmt() for b in reads)
        )
        rsps = [b for b in sram.since(0, "rsp") if b.seq > w_end.seq]
        assert rsps and all(b.rdata is not None for b in rsps), (
            "CHK-TWIN FAIL: PR-SRAM read data after the seed writes is missing or X/Z: "
            + "; ".join(b.fmt() for b in rsps)
        )
        pairs = {
            "sram_start": (w_start, reads[0], reads[1]),
            "sram_end": (w_end, reads[2], reads[3]),
        }
        seeded_sram = {"sram_start": cfg.sram_start, "sram_end": cfg.sram_end}
        assert w_start.addr != w_end.addr, (
            f"CHK-TWIN FAIL: the start and last SRAM words wrote one address 0x{w_start.addr:x}"
        )
        for unit, direct in _SRAM_WORDS.items():
            assert unit in srams, f"CHK-TWIN FAIL: unit={unit} has no TWIN console line"
            d1, a = (int(x, 16) for x in srams[unit])
            w, rd_direct, rd_alias = pairs[unit]
            alias = _alias(direct)
            expect = seeded_sram[unit]
            line = (
                f"unit={unit} direct=0x{direct:08x} alias=0x{alias:08x} value=0x{d1:08x} "
                f"field_mask=0xffffffff rsvd=0x0 expect=0x{expect:08x} alias_value=0x{a:08x} "
                f"sram_direct_seen=0x{rd_direct.addr:x} sram_alias_seen=0x{rd_alias.addr:x} "
                f"sram_write_seen=0x{w.addr:x}"
            )
            assert d1 == expect, f"CHK-TWIN FAIL: {line} match=0 (direct read differs from seeded)"
            assert a == d1, f"CHK-TWIN FAIL: {line} match=0 (alias read differs from direct)"
            assert rd_direct.addr == rd_alias.addr == w.addr, (
                f"CHK-TWIN FAIL: {line} match=0 (PR-SRAM direct and alias addresses differ, or "
                "differ from the seed write of the word)"
            )
            self.logger.info("CHK-TWIN PASS: %s match=1", line)

    def _check_twin_wr(self, console: str) -> None:
        cfg = self._cfg
        m = _RE_WR.search(console)
        assert m is not None, "CHK-TWIN-WR FAIL: firmware console has no TWIN-WR line"
        alias, back = (int(x, 16) for x in m.groups())
        direct = _UNITS["scratch"][0]
        mask, _ = _word_fields(direct)
        want_alias = _alias(direct)
        assert alias == want_alias, (
            f"CHK-TWIN-WR FAIL: firmware wrote alias=0x{alias:08x}, model alias=0x{want_alias:08x}"
        )
        cmp = field_compare(back, cfg.marker, mask)
        line = (
            f"alias=0x{alias:08x} marker=0x{cfg.marker:08x} direct_read=0x{back:08x} "
            f"seeded=0x{cfg.scratch:08x} field_mask=0x{mask:08x} rsvd=0x{cmp.rsvd:x}"
        )
        assert cmp.ok, f"CHK-TWIN-WR FAIL: {line}"
        self.logger.info("CHK-TWIN-WR PASS: %s", line)

    def _check_twin_moved(self, console: str) -> None:
        cfg = self._cfg
        base = cfg.moved_base
        m = _RE_MOVED_BASE.search(console)
        assert m is not None, "CHK-TWIN-MOVED FAIL: firmware console has no TWIN-MOVED-BASE line"
        wrote, rb = (int(x, 16) for x in m.groups())
        assert wrote == base and rb == base, (
            f"CHK-TWIN-MOVED FAIL: SEP_LOCAL_BASE_ADDR wrote=0x{wrote:08x} readback=0x{rb:08x}, "
            f"expected 0x{base:08x}"
        )
        moved = {m.group(1): m.groups()[1:] for m in _RE_MOVED.finditer(console)}
        expects = {"scratch": cfg.marker, "spi_word": cfg.csid}
        for unit in _MOVED_UNITS:
            assert unit in moved, f"CHK-TWIN-MOVED FAIL: unit={unit} has no TWIN-MOVED line"
            d1, a, d2 = (int(x, 16) for x in moved[unit])
            direct = _UNITS[unit][0]
            mask, _ = _word_fields(direct)
            cmp_d1 = field_compare(d1, expects[unit], mask)
            cmp_a = field_compare(a, d1, mask)
            cmp_d2 = field_compare(d2, d1, mask)
            line = (
                f"unit={unit} base=0x{base:08x} direct=0x{direct:08x} "
                f"alias=0x{_moved_alias(direct, base):08x} value=0x{d1 & mask:08x} "
                f"expect=0x{expects[unit] & mask:08x} alias_value=0x{a & mask:08x} "
                f"direct2_value=0x{d2 & mask:08x} field_mask=0x{mask:08x} "
                f"alias_rsvd=0x{cmp_a.rsvd:x}"
            )
            assert cmp_d1.ok, (
                f"CHK-TWIN-MOVED FAIL: {line} match=0 (direct read differs from expect)"
            )
            assert cmp_a.ok, (
                f"CHK-TWIN-MOVED FAIL: {line} match=0 (moved-alias read differs from direct)"
            )
            assert cmp_d2.ok, f"CHK-TWIN-MOVED FAIL: {line} match=0 (second direct read differs)"
            self.logger.info("CHK-TWIN-MOVED PASS: %s match=1", line)

        m = _RE_MOVED_WR.search(console)
        assert m is not None, "CHK-TWIN-MOVED FAIL: firmware console has no TWIN-MOVED-WR line"
        alias, back = (int(x, 16) for x in m.groups())
        direct = _UNITS["scratch"][0]
        mask, _ = _word_fields(direct)
        want_alias = _moved_alias(direct, base)
        assert alias == want_alias, (
            f"CHK-TWIN-MOVED FAIL: firmware wrote alias=0x{alias:08x}, "
            f"model alias=0x{want_alias:08x}"
        )
        m = _RE_MOVED_RESTORE.search(console)
        assert m is not None, "CHK-TWIN-MOVED FAIL: firmware console has no TWIN-MOVED-RESTORE line"
        restored = int(m.group(1), 16)
        cmp = field_compare(back, cfg.moved_marker, mask)
        line = (
            f"wr base=0x{base:08x} alias=0x{alias:08x} marker=0x{cfg.moved_marker:08x} "
            f"direct_read=0x{back:08x} prior=0x{cfg.marker:08x} field_mask=0x{mask:08x} "
            f"rsvd=0x{cmp.rsvd:x} restored=0x{restored:08x}"
        )
        assert cmp.ok, f"CHK-TWIN-MOVED FAIL: {line} (moved-alias write not at the direct word)"
        assert restored == _WINDOW_BASE, (
            f"CHK-TWIN-MOVED FAIL: {line} (reset base 0x{_WINDOW_BASE:08x} not restored)"
        )
        self.logger.info("CHK-TWIN-MOVED PASS: %s", line)
