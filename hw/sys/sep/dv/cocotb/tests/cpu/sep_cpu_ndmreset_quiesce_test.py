# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A debugger ndmreset with a CPU store in flight: halt first, then reset; or reset after the wait.

``hw/sys/sep/doc/cpu.adoc`` (Debug): a write of ``dmcontrol.ndmreset`` = 1 first
halts the core, and the core reset asserts when the core is halted, so it cuts
no AXI access of the core; a core that does not halt within the bounded wait is
reset anyway. The core reset resets the LSU and IFU AXI masters, while the SEP
fabric behind them keeps its state.

The bench stages a boot ROM stub that jumps to a routine in the SEP SRAM
(``env/sep_rv32_asm``, written by backdoor). The routine sets ``mrac`` to the
SEP firmware start-up value with the outbound mailbox region neither cacheable
nor side-effect, so the core posts several 4-byte writes to the mailbox without
waiting for their responses. It opens the outbound filter window, stores marker
``BOOT`` to the mailbox and then stores an incrementing count to two mailbox
words in turn, in a loop.
Every run of the routine after a core reset stores ``BOOT`` again.

The leaf reads the core side of the reset on ``cpu_ndmreset_probe_o`` on every
``clk_i`` rising edge: ``core_rst_l``, ``dec_tlu_dbg_halted`` and the AW, W and
B handshakes of the LSU master at the core. A write is in flight at the core
from its AW handshake to its B handshake. It drives the core TAP through
``env/sep_jtag_dmi`` with ``dmi_core_enable_i`` = 1.

Leg Q (quiesce). The bench holds W READY of the outbound responder low
(``smn_outbound_ready_stall_i`` bit 1) until a count store is in flight at the
core, then writes ``dmcontrol`` = ``dmactive`` | ``ndmreset``. It keeps the
stall for ``Q_HOLD`` clocks after the DTM write strobe, reads ``dmstatus``,
releases the stall, waits for the core reset, writes ``dmcontrol`` =
``dmactive`` and waits for the restart.

Leg E (early clear). As leg Q, but the bench writes ``dmcontrol`` =
``dmactive`` right after the ``ndmreset`` write and releases the stall after
that clear, so the stores that the core had in flight complete after the
debugger has released the reset.

Leg T (bounded wait). The bench holds the B and R responses of the outbound
responder (``smn_outbound_resp_hold_i``) until a count store is in flight at
the core, so the core cannot halt, and writes ``dmcontrol`` = ``dmactive`` |
``ndmreset``. It releases the hold once the core reset has asserted, so the
held B responses reach the core while it is in reset, then writes ``dmcontrol``
= ``dmactive`` and waits for the restart.

Leg W (CPU reset during the wait). As leg Q up to the ``ndmreset`` write; ``W_WAIT``
clocks after the strobe the bench asserts the CPU reset (``wdt_rst_ni`` = 0).
Once the core reset has asserted it releases the stall, waits until the
stores in flight have taken their B responses, releases ``wdt_rst_ni`` and
waits for the ``ndmreset`` core reset, then writes ``dmcontrol`` =
``dmactive`` and waits for the restart.

Leg W2 (request starts in reset). As leg W, but the bench times the
``wdt_rst_ni`` assertion so that the core reset asserts on the clock after the
DTM write strobe, the clock on which the debug module takes ``ndmreset`` = 1.
The debug module reads the core reset through a two-flop synchroniser, so the
request starts while the core is in reset. The timing uses the strobe latency
of the ``ndmreset`` write and the latency from ``wdt_rst_ni`` to
``core_rst_l`` measured in leg W, both counted from the same clock edge.

Leg WL (long CPU reset). As leg W, but the bench holds ``wdt_rst_ni`` = 0
until the core reset releases ``WL_LEFT`` clocks before ``NDMRESET_HALT_CYCLES``
clocks from the ``ndmreset`` write strobe, fewer clocks than the core took in
leg W from the release to the halt. The release time uses the latency from
``wdt_rst_ni`` = 1 to ``core_rst_l`` = 1 measured in leg W.

Leg H (haltreq with ndmreset). As leg Q, but one ``dmcontrol`` write sets
``dmactive`` | ``haltreq`` | ``ndmreset``; the bench releases the stall
``W_WAIT`` clocks after the write and waits for the core reset. The clear
write of the restart clears ``haltreq`` and ``ndmreset`` together.

After each restart the debug-module system bus writes one word to the mailbox.

Checks:
  CHK-NDM-HOLD     : leg Q, ``core_rst_l`` stays 1 from the ``ndmreset`` write
                     strobe to the stall release, while the store is in flight
                     at the core; ``dmstatus`` read in that window shows
                     ``allunavail`` and ``anyunavail`` 1.
  CHK-NDM-QUIESCE  : leg Q, after the release the core reset asserts within
                     ``FALL_BOUND`` clocks; at the clock it asserts no write is
                     in flight at the core, ``dec_tlu_dbg_halted`` read 1 on
                     an earlier clock after the release, and no AW or W VALID
                     at the core fell without its handshake in the leg.
  CHK-NDM-TIMEOUT  : leg T, the core reset asserts ``NDMRESET_HALT_CYCLES`` to
                     ``NDMRESET_HALT_CYCLES`` + ``T_SLACK`` clocks after the
                     ``ndmreset`` write strobe, and ``dec_tlu_dbg_halted``
                     reads 0 on every clock of that wait. The in-flight count
                     at the reset is logged (INFO-NDM-TIMEOUT-INFLIGHT): the
                     forced reset cuts the held store.
  CHK-NDM-EARLY-CLEAR: leg E, the core reset falls after the core halted and
                     with no write in flight at the core, although
                     ``ndmreset`` was cleared before the halt.
  CHK-NDM-CPU-RESET: legs W, W2 and WL, after the CPU reset releases the core
                     halts, and the ``ndmreset`` core reset asserts after the
                     halt, within ``FALL_BOUND`` clocks of the release. From
                     the release to the halt no instruction retires (CPU trace
                     port); from the release to the ``ndmreset`` core reset the
                     core issues no AW, and at that reset no write is in
                     flight at the core.
  CHK-NDM-HALTREQ  : leg H, ``core_rst_l`` stays 1 from the write strobe to the
                     stall release, then falls within ``FALL_BOUND`` clocks,
                     after ``dec_tlu_dbg_halted`` read 1, with no write in
                     flight at the core.
  CHK-NDM-RESTART  : in each leg, after the ``ndmreset`` clear the core reset
                     releases and the routine stores ``BOOT`` and a count.
  CHK-NDM-HAVERESET: in each leg, ``dmstatus.allhavereset`` and
                     ``anyhavereset`` read 1 after the restart and 0 after a
                     ``dmcontrol`` write with ``ackhavereset`` = 1, and
                     ``allrunning`` reads 1 after the restart (RISC-V External
                     Debug Support 0.13.2, ``dmstatus``, ``dmcontrol``).
  CHK-NDM-SBA      : in each leg, after the restart a debug-module system-bus
                     write of a drawn word to the mailbox returns ``sberror``
                     0, and the mailbox records that word at its offset.
  CHK-NDM-NO-STALE : in each leg, from the core reset release to the end of
                     the leg, the core takes no B response for a write it did
                     not issue after the release.
  CHK-NDM-BALANCE  : after leg T, within ``DRAIN_BOUND`` clocks, the outbound
                     port shows as many W beats and B responses as AW
                     handshakes on one clock, so no cut write is left open.
Control: CTRL-NDM-INFLIGHT (in each leg a store is in flight at the core when
``ndmreset`` is written, and in leg Q its W is not accepted by the outbound
responder); CTRL-NDM-HAVERESET-ACK (``allhavereset`` reads 0 after the
acknowledge before leg Q); CTRL-NDM-CPU-RESET-WAIT (legs W and WL: the CPU reset
asserts the core reset after the ``ndmreset`` strobe, with no core reset and
no halt between them); CTRL-NDM-WINDOW (leg W2: the core reset asserts on the
clock after the strobe); CTRL-NDM-LONG-CPU-RESET (leg WL: at the core reset
release, fewer clocks are left until ``NDMRESET_HALT_CYCLES`` clocks from the
strobe than the core took to halt after the release in leg W).

cpu run mode (real core), real fuse sense of the +sep_efuse_preload image, which
must permit SEP core debug: otherwise the core debug TAP stays in reset and the
DTM cannot reach the debug module. Verilator and VCS.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_fabric_tap import SepFabricTap
from env.sep_jtag_dmi import (
    DM_DMCONTROL,
    DM_DMSTATUS,
    DMCONTROL_DMACTIVE,
    DMCONTROL_HALTREQ,
    DMCONTROL_NDMRESET,
    DmiError,
    SepJtagDmi,
)
from env.sep_mbx_words import SepMbxWords
from env.sep_mem_backdoor import sram_array, sram_ecc_word, wait_sram_init_done
from env.sep_rom_image import rom_word_with_parity
from env.sep_rv32_asm import FENCE, GP, S0, T0, T1, T2, ZERO, Asm, addi, csrw, jalr, li, sw
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, sym

TEST = "sep_cpu_ndmreset_quiesce_test"

ROM_BASE = sym("SEP_BOOT_ROM_MEM_BASE_ADDR")
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
FW_BASE = SRAM_BASE + 0x400

_CPU_CTRL = RegBlock("SEP_CPU_CTRL")
_OUTF = RegBlock("OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0_")
MBX = _CPU_CTRL.reset("SMU_GLOBAL_BASE_ADDR") & _CPU_CTRL.mask("SMU_GLOBAL_BASE_ADDR")
FILTER_CFG_OPEN = (
    _OUTF.field_mask("FILTER_CONFIG", "read_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "write_allowed")
    | _OUTF.field_mask("FILTER_CONFIG", "entry_enabled")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_ns")
    | _OUTF.field_mask("FILTER_CONFIG", "allow_burst")
    | (_OUTF.reset("FILTER_CONFIG") & _OUTF.field_mask("FILTER_CONFIG", "data_bus_width"))
)
# VeeR EL2 mrac as hw/sys/sep/dv/fw/startup/crt0.s writes it (every region side-effect
# except region 12: ICCM, DCCM, PIC), with region 8, the outbound mailbox, neither
# cacheable nor side-effect, so the core posts mailbox stores.
CSR_MRAC = 0x7C0
MRAC = 0xA8AA_AAAA & ~(0b11 << (2 * (MBX >> 28)))

OFF_BOOT = 0x10
OFF_CNT = 0x18
OFF_CNT2 = 0x28
OFF_SBA = 0x20
BOOT = 0xB007_4D4B

# dmi_req_probe_o: bit 8 dmi_en, bit 7 dmi_wr_en, bits 6:0 dmi_addr; the DTM write
# strobe to dmcontrol (DMI 0x10).
DTM_DMCONTROL_WR = (1 << 8) | (1 << 7) | 0x10
DMCONTROL_ACKHAVERESET = 1 << 28
DMSTATUS_ALLHAVERESET = 1 << 19
DMSTATUS_ANYHAVERESET = 1 << 18
DMSTATUS_ALLRUNNING = 1 << 11
DMSTATUS_ALLUNAVAIL = 1 << 13
DMSTATUS_ANYUNAVAIL = 1 << 12

# cpu_ndmreset_probe_o bits.
P_CORE_RST_L, P_HALTED, P_AWV, P_AWR, P_WV, P_WR, P_BV = 6, 5, 4, 3, 2, 1, 0

# el2_dbg parameter NDMRESET_HALT_CYCLES at its default (vendor/chipsalliance/
# Cores-VeeR-EL2/patches/0002-dbg_ndmreset_halt_before_reset.patch).
NDMRESET_HALT_CYCLES = 65536

# Environment choices (logged).
BOOT_BOUND = 200_000  # clk_i cycles from a reset release to the BOOT record
CNT_BOUND = 20_000  # clk_i cycles for the next count record
INFLIGHT_BOUND = 20_000  # clk_i cycles for a store to be in flight at the core
INFLIGHT_SETTLE = 64  # clk_i cycles of the stall before ndmreset is written
Q_HOLD = 4_000  # clk_i cycles of the stall after the ndmreset write strobe
FALL_BOUND = 4_000  # clk_i cycles from the stall release to the core reset
T_SLACK = 4  # clk_i cycles of the strobe-to-reset path beyond the wait
RISE_BOUND = 20_000  # clk_i cycles from the ndmreset clear strobe to the reset release
DRAIN_BOUND = 4_000  # clk_i cycles for the held B responses to reach the core
W_WAIT = 256  # clk_i cycles from the ndmreset write strobe to the CPU reset (leg W)
CPU_FALL_BOUND = 64  # clk_i cycles from wdt_rst_ni = 0 to the core reset
WDT_HOLD = 20  # clk_i cycles of wdt_rst_ni = 0 after the stores in flight drain
WL_LEFT = 4  # clk_i cycles left of NDMRESET_HALT_CYCLES from the strobe at the release (leg WL)
SBA_BOUND = 20_000  # clk_i cycles for the system-bus word to reach the mailbox
TCK_NS = 40


@dataclass
class _Core:
    """Core-side counts of the LSU write channels, the reset and the halt."""

    aw: int = 0
    w: int = 0
    b: int = 0
    prev_awv: int = 0
    prev_awr: int = 0
    prev_wv: int = 0
    prev_wr: int = 0
    prev_rst: int = 0
    drops: list[tuple[int, str]] = field(default_factory=list)
    falls: list[int] = field(default_factory=list)
    rises: list[int] = field(default_factory=list)
    halted: list[int] = field(default_factory=list)
    retired: list[int] = field(default_factory=list)
    inflight_at_fall: list[tuple[int, int, int]] = field(default_factory=list)
    # From the last reset release: writes issued and responses taken, and the
    # first B response that answered no write of the restarted core.
    aw_since: int = 0
    b_since: int = 0
    stale: list[int] = field(default_factory=list)

    def inflight(self) -> int:
        return self.aw - self.b


@pyuvm.test()
class sep_cpu_ndmreset_quiesce_test(sep_base_test):
    """ndmreset with a CPU store in flight: halt, then reset; forced reset after the wait."""

    build_env = False
    required_evidence = (
        "CHK-NDM-HOLD",
        "CHK-NDM-QUIESCE",
        "CHK-NDM-TIMEOUT",
        "CHK-NDM-EARLY-CLEAR",
        "CHK-NDM-CPU-RESET",
        "CHK-NDM-HALTREQ",
        "CHK-NDM-RESTART",
        "CHK-NDM-HAVERESET",
        "CHK-NDM-SBA",
        "CHK-NDM-NO-STALE",
        "CHK-NDM-BALANCE",
    )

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

    # ---------------------------------------------------------------- images
    @staticmethod
    def _code() -> Asm:
        a = Asm(FW_BASE)
        a.li(T0, MRAC).op(csrw(CSR_MRAC, T0))
        a.li(GP, MBX)
        for reg, val in (
            ("START_ADDR", MBX),
            ("END_ADDR", MBX + 0xFF),
            ("FILTER_CONFIG", FILTER_CFG_OPEN),
        ):
            a.li(T1, _OUTF.addr(reg)).li(T2, val & 0xFFFF_FFFF).op(sw(T2, T1, 0))
            a.li(T2, val >> 32).op(sw(T2, T1, 4))
        a.op(FENCE).li(T2, BOOT).op(sw(T2, GP, OFF_BOOT), FENCE, addi(S0, ZERO, 0))
        a.label("loop").op(addi(S0, S0, 1), sw(S0, GP, OFF_CNT), sw(S0, GP, OFF_CNT2)).j("loop")
        return a

    def _stage_rom(self) -> None:
        stub = li(T0, FW_BASE) + [jalr(ZERO, T0, 0)]
        rom = cocotb.top.u_dut.u_sep_ip_integration.u_sep_boot_rom.mem
        words = stub + [addi(ZERO, ZERO, 0)] * (len(stub) % 2)
        for i in range(0, len(words), 2):
            rom[(i * 4) // 8].value = rom_word_with_parity(words[i] | (words[i + 1] << 32))

    async def _stage_sram(self) -> None:
        await wait_sram_init_done()
        image = self._code().to_bytes()
        image += bytes(-len(image) % 8)
        sram = sram_array()
        for i in range(0, len(image), 8):
            sram[(FW_BASE - SRAM_BASE + i) // 8].value = sram_ecc_word(
                int.from_bytes(image[i : i + 8], "little")
            )

    # ---------------------------------------------------------------- sampler
    async def _sampler(self) -> None:
        dut = cocotb.top
        c = self.core
        while not self._stop:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            if self.rd(dut.rst_ni, allow_unknown=True) == 0:
                continue
            p = self.rd(dut.cpu_ndmreset_probe_o)
            bit = lambda n: (p >> n) & 1  # noqa: E731
            rst, halted = bit(P_CORE_RST_L), bit(P_HALTED)
            awv, awr, wv, wr, bv = bit(P_AWV), bit(P_AWR), bit(P_WV), bit(P_WR), bit(P_BV)
            if c.prev_awv and not c.prev_awr and not awv:
                c.drops.append((self.clk, "aw"))
            if c.prev_wv and not c.prev_wr and not wv:
                c.drops.append((self.clk, "w"))
            if c.prev_rst and not rst:
                c.falls.append(self.clk)
                c.inflight_at_fall.append((c.aw - c.w, c.w - c.b, c.inflight()))
            if not c.prev_rst and rst:
                c.rises.append(self.clk)
                c.aw_since = c.b_since = 0
            if halted:
                c.halted.append(self.clk)
            if self.rd(dut.cpu_trace_valid_o):
                c.retired.append(self.clk)
            if awv and awr:
                c.aw += 1
                c.aw_since += rst
            if wv and wr:
                c.w += 1
            if bv:
                c.b += 1
                if c.rises and rst and c.rises[-1] <= self.clk:
                    c.b_since += 1
                    if c.b_since > c.aw_since:
                        c.stale.append(self.clk)
            c.prev_awv, c.prev_awr, c.prev_wv, c.prev_wr, c.prev_rst = awv, awr, wv, wr, rst
            if self.rd(dut.dmi_req_probe_o) == DTM_DMCONTROL_WR:
                self.strobes.append(self.clk)

    async def _clocks_until(self, cond, bound: int) -> bool:
        """Sample ``cond`` after each ``clk_i`` edge; return on the next edge, so a write lands there."""
        ok = cond()
        for _ in range(bound):
            if ok:
                break
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            ok = cond()
        await RisingEdge(cocotb.top.clk_i)
        return ok

    # ---------------------------------------------------------------- steps
    async def _dmcontrol(self, value: int) -> int:
        """Write ``dmcontrol``; return the clock of its DTM write strobe (or -1)."""
        n = len(self.strobes)
        await self.dmi.dmi_write(DM_DMCONTROL, value)
        await RisingEdge(cocotb.top.clk_i)
        return self.strobes[n] if len(self.strobes) > n else -1

    async def _boot(self, mark: int, what: str) -> bool:
        """BOOT and then a count record after ``mark``."""
        ok = await self._clocks_until(
            lambda: self.mbx.find(OFF_BOOT, after=mark, val=BOOT) is not None, BOOT_BOUND
        )
        if not ok:
            self.logger.error("%s: no BOOT record within %d clk_i cycles", what, BOOT_BOUND)
            return False
        boot = self.mbx.find(OFF_BOOT, after=mark, val=BOOT)
        return await self._clocks_until(
            lambda: self.mbx.find(OFF_CNT, after=boot.seq + 1) is not None, CNT_BOUND
        )

    async def _drained(self) -> bool:
        """The core has no write in flight (bounded)."""
        return await self._clocks_until(lambda: self.core.inflight() == 0, INFLIGHT_BOUND)

    async def _in_flight(self) -> tuple[int, int, int]:
        c = self.core
        ok = await self._clocks_until(lambda: c.inflight() > 0, INFLIGHT_BOUND)
        await ClockCycles(cocotb.top.clk_i, INFLIGHT_SETTLE)
        await ReadOnly()
        snap = (c.aw - c.w, c.w - c.b, c.inflight())
        self._ctrl(
            "CTRL-NDM-INFLIGHT",
            ok and snap[2] > 0,
            f"leg={self.leg} core aw_no_w={snap[0]} w_no_b={snap[1]} in_flight={snap[2]}",
        )
        await RisingEdge(cocotb.top.clk_i)
        return snap

    async def _havereset(self, label: str) -> None:
        st = await self.dmi.dmi_read(DM_DMSTATUS)
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_ACKHAVERESET)
        ack = await self.dmi.dmi_read(DM_DMSTATUS)
        both = DMSTATUS_ALLHAVERESET | DMSTATUS_ANYHAVERESET
        self._grade(
            "CHK-NDM-HAVERESET",
            st & both == both and st & DMSTATUS_ALLRUNNING and not ack & both,
            f"leg={label} dmstatus_after_restart=0x{st:08x} after_ack=0x{ack:08x} "
            "expect havereset=1/1 allrunning=1 then havereset=0/0",
        )

    async def _restart_and_sba(self, label: str, mark: int, after_clear=None) -> None:
        """Clear ndmreset; grade the restart, havereset, the system-bus write and stale B."""
        c = self.core
        n_rise = len(c.rises)
        clr = await self._dmcontrol(DMCONTROL_DMACTIVE)
        if after_clear:
            after_clear()
        rose = await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        booted = rose and await self._boot(mark, f"leg {label} restart")
        self._grade(
            "CHK-NDM-RESTART",
            booted,
            f"leg={label} clear_strobe_clk={clr} reset_release_clk="
            f"{c.rises[-1] if rose else 'none'} boot_and_count={int(booted)}",
        )
        await self._havereset(label)
        val = self.rng.randrange(1 << 32)
        smark = self.mbx.mark()
        try:
            err = await self.dmi.sba_write(MBX + OFF_SBA, val, size=4)
        except DmiError as exc:
            err = f"dmi_error({exc})"
        got = await self._clocks_until(
            lambda: self.mbx.find(OFF_SBA, after=smark, val=val) is not None, SBA_BOUND
        )
        self._grade(
            "CHK-NDM-SBA",
            err == 0 and got,
            f"leg={label} addr=0x{MBX + OFF_SBA:08x} data=0x{val:08x} sberror={err} "
            f"mailbox_record={int(got)}",
        )
        await ReadOnly()
        self._grade(
            "CHK-NDM-NO-STALE",
            rose and not [t for t in c.stale if t >= c.rises[-1]],
            f"leg={label} since_release aw={c.aw_since} b={c.b_since} "
            f"stale_b_clk={[t for t in c.stale if rose and t >= c.rises[-1]][:4]}",
        )
        await RisingEdge(cocotb.top.clk_i)

    async def _leg_quiesce(self) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = "Q"
        await self._drained()
        out_mark = self.out.mark()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        n_aw, n_w = self.out.count(0, "aw"), self.out.count(0, "w")
        self._ctrl(
            "CTRL-NDM-INFLIGHT",
            n_aw > n_w,
            f"leg=Q outbound aw={n_aw} w={n_w} since_stall aw={self.out.count(out_mark, 'aw')} "
            "(W READY held)",
        )
        mark = self.mbx.mark()
        n_fall, n_drop = len(c.falls), len(c.drops)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        await self._clocks_until(lambda: self.clk >= set_clk + Q_HOLD, Q_HOLD + 1)
        st = await self.dmi.dmi_read(DM_DMSTATUS)
        await RisingEdge(dut.clk_i)
        release_clk = self.clk
        held_falls = c.falls[n_fall:]
        unavail = DMSTATUS_ALLUNAVAIL | DMSTATUS_ANYUNAVAIL
        self._grade(
            "CHK-NDM-HOLD",
            set_clk > 0 and not held_falls and st & unavail == unavail,
            f"set_strobe_clk={set_clk} release_clk={release_clk} hold_clk="
            f"{release_clk - set_clk} core_rst_falls_in_hold={held_falls[:4]} "
            f"in_flight_at_release={c.inflight()} dmstatus=0x{st:08x} expect falls=[] unavail=1/1",
        )
        dut.smn_outbound_ready_stall_i.value = 0
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FALL_BOUND)
        fall = c.falls[n_fall] if fell else None
        inflight = c.inflight_at_fall[n_fall] if fell else None
        halted_before = fell and any(release_clk <= t < fall for t in c.halted)
        drops = c.drops[n_drop:]
        self._grade(
            "CHK-NDM-QUIESCE",
            fell and inflight == (0, 0, 0) and halted_before and not drops and not held_falls,
            f"release_clk={release_clk} core_rst_fall_clk={fall} in_flight_at_fall(aw_no_w,"
            f"w_no_b,total)={inflight} halted_before_fall={int(bool(halted_before))} "
            f"valid_drops={drops[:4]} expect in_flight=(0, 0, 0) halted=1 drops=[]",
        )
        await self._restart_and_sba("Q", mark)

    async def _leg_early_clear(self) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = "E"
        await self._drained()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)

        def release() -> None:
            dut.smn_outbound_ready_stall_i.value = 0

        await self._restart_and_sba("E", mark, after_clear=release)
        fall = c.falls[n_fall] if len(c.falls) > n_fall else None
        inflight = c.inflight_at_fall[n_fall] if fall is not None else None
        halted_before = fall is not None and any(set_clk <= t < fall for t in c.halted)
        self._grade(
            "CHK-NDM-EARLY-CLEAR",
            inflight == (0, 0, 0) and halted_before,
            f"set_strobe_clk={set_clk} core_rst_fall_clk={fall} in_flight_at_fall(aw_no_w,"
            f"w_no_b,total)={inflight} halted_before_fall={int(bool(halted_before))} "
            "expect in_flight=(0, 0, 0) halted=1",
        )

    async def _leg_cpu_reset(self, label: str) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = label
        window = label == "W2"
        await self._drained()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall, n_rise = len(c.falls), len(c.rises)
        await RisingEdge(dut.clk_i)
        start = self.clk
        write = cocotb.start_soon(self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET))
        if window:
            target = start + self.strobe_lat + 1 - self.cpu_rst_lat
            while self.clk < target:
                await RisingEdge(dut.clk_i)
        else:
            self.strobe_lat = await write - start
            await ClockCycles(dut.clk_i, W_WAIT)
        dut.wdt_rst_ni_i.value = 0
        wdt_clk = self.clk
        set_clk = await write if window else start + self.strobe_lat
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, CPU_FALL_BOUND)
        cpu_fall = c.falls[n_fall] if fell else None
        if window:
            self._ctrl(
                "CTRL-NDM-WINDOW",
                fell and cpu_fall == set_clk + 1,
                f"set_strobe_clk={set_clk} core_rst_fall_clk={cpu_fall} expect set_strobe_clk + 1",
            )
        else:
            self.cpu_rst_lat = cpu_fall - wdt_clk if fell else 0
            self._ctrl(
                "CTRL-NDM-CPU-RESET-WAIT",
                fell
                and set_clk < cpu_fall
                and c.falls[n_fall:] == [cpu_fall]
                and not [t for t in c.halted if set_clk <= t < cpu_fall],
                f"set_strobe_clk={set_clk} wdt_clk={wdt_clk} core_rst_fall_clk={cpu_fall} "
                f"strobe_lat={self.strobe_lat} cpu_rst_lat={self.cpu_rst_lat}",
            )
        dut.smn_outbound_ready_stall_i.value = 0
        drained = await self._clocks_until(lambda: c.inflight() == 0, DRAIN_BOUND)
        self.logger.info(
            "INFO-NDM-CPU-RESET-DRAIN leg=%s B responses taken in reset=%d in_flight=%d",
            label,
            int(drained),
            c.inflight(),
        )
        if label == "WL":
            target = set_clk + NDMRESET_HALT_CYCLES - WL_LEFT - self.cpu_rel_lat
            while self.clk < target:
                await RisingEdge(dut.clk_i)
        else:
            await ClockCycles(dut.clk_i, WDT_HOLD)
        dut.wdt_rst_ni_i.value = 1
        rel_clk = self.clk
        rose = await self._clocks_until(lambda: len(c.rises) > n_rise, RISE_BOUND)
        rise = c.rises[n_rise] if rose else None
        if label == "WL":
            left = set_clk + NDMRESET_HALT_CYCLES - rise if rose else None
            self._ctrl(
                "CTRL-NDM-LONG-CPU-RESET",
                rose and 0 < left < self.halt_lat,
                f"set_strobe_clk={set_clk} cpu_rst_release_clk={rise} clk_left={left} "
                f"leg_W_release_to_halt={self.halt_lat} expect 0 < clk_left < leg_W_release_to_halt",
            )
        fell = rose and await self._clocks_until(
            lambda: len(c.falls) > n_fall + 1, NDMRESET_HALT_CYCLES + 4 * Q_HOLD
        )
        fall = c.falls[n_fall + 1] if fell else None
        aw_since = c.aw_since
        halt = next((t for t in c.halted if rise <= t < fall), None) if fell else None
        retired = [t for t in c.retired if rise <= t < (halt or fall or self.clk)] if rose else []
        if label == "W":
            self.cpu_rel_lat = rise - rel_clk if rose else 0
            self.halt_lat = halt - rise if halt is not None else 0
        self._grade(
            "CHK-NDM-CPU-RESET",
            halt is not None
            and fall - rise <= FALL_BOUND
            and not retired
            and aw_since == 0
            and c.inflight_at_fall[n_fall + 1] == (0, 0, 0),
            f"leg={label} set_strobe_clk={set_clk} cpu_rst_fall_clk={cpu_fall} "
            f"cpu_rst_release_clk={rise} halt_clk={halt} core_rst_fall_clk={fall} "
            f"retired_before_halt={len(retired)} aw_before_fall={aw_since} in_flight_at_fall="
            f"{c.inflight_at_fall[n_fall + 1] if fell else None} expect halt, fall within "
            f"{FALL_BOUND} clk of the release, retired=0 aw=0 in_flight=(0, 0, 0)",
        )
        await self._restart_and_sba(label, mark)

    async def _leg_haltreq(self) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = "H"
        await self._drained()
        dut.smn_outbound_ready_stall_i.value = 0b010
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_HALTREQ | DMCONTROL_NDMRESET)
        await ClockCycles(dut.clk_i, W_WAIT)
        release_clk = self.clk
        held_falls = c.falls[n_fall:]
        dut.smn_outbound_ready_stall_i.value = 0
        fell = await self._clocks_until(lambda: len(c.falls) > n_fall, FALL_BOUND)
        fall = c.falls[n_fall] if fell else None
        inflight = c.inflight_at_fall[n_fall] if fell else None
        halted_before = fell and any(set_clk <= t < fall for t in c.halted)
        self._grade(
            "CHK-NDM-HALTREQ",
            set_clk > 0 and not held_falls and inflight == (0, 0, 0) and halted_before,
            f"set_strobe_clk={set_clk} release_clk={release_clk} core_rst_falls_in_hold="
            f"{held_falls[:4]} core_rst_fall_clk={fall} in_flight_at_fall(aw_no_w,w_no_b,total)="
            f"{inflight} halted_before_fall={int(bool(halted_before))} expect falls=[] "
            "in_flight=(0, 0, 0) halted=1",
        )
        await self._restart_and_sba("H", mark)

    async def _leg_timeout(self) -> None:
        dut = cocotb.top
        c = self.core
        self.leg = "T"
        await self._drained()
        dut.smn_outbound_resp_hold_i.value = 1
        await self._in_flight()
        mark = self.mbx.mark()
        n_fall = len(c.falls)
        set_clk = await self._dmcontrol(DMCONTROL_DMACTIVE | DMCONTROL_NDMRESET)
        fell = await self._clocks_until(
            lambda: len(c.falls) > n_fall, NDMRESET_HALT_CYCLES + 4 * Q_HOLD
        )
        fall = c.falls[n_fall] if fell else None
        wait = None if fall is None or set_clk < 0 else fall - set_clk
        halted = [t for t in c.halted if set_clk <= t < (fall or self.clk)]
        self._grade(
            "CHK-NDM-TIMEOUT",
            wait is not None
            and NDMRESET_HALT_CYCLES <= wait <= NDMRESET_HALT_CYCLES + T_SLACK
            and not halted,
            f"set_strobe_clk={set_clk} core_rst_fall_clk={fall} wait={wait} expect "
            f"{NDMRESET_HALT_CYCLES}..{NDMRESET_HALT_CYCLES + T_SLACK} halted_clk={halted[:4]}",
        )
        self.logger.info(
            "INFO-NDM-TIMEOUT-INFLIGHT in_flight_at_fall(aw_no_w,w_no_b,total)=%s (logged)",
            c.inflight_at_fall[n_fall] if fell else None,
        )
        dut.smn_outbound_resp_hold_i.value = 0
        drained = await self._clocks_until(lambda: c.inflight() == 0, DRAIN_BOUND)
        self.logger.info(
            "INFO-NDM-TIMEOUT-DRAIN held B responses taken in reset=%d in_flight=%d",
            int(drained),
            c.inflight(),
        )
        await RisingEdge(dut.clk_i)
        await self._restart_and_sba("T", mark)

    # ---------------------------------------------------------------- scenario
    async def run_scenario(self) -> None:
        self.seed = self.random_seed()
        self.rng = SepSeededRng(self.seed)
        self.failures: list[str] = []
        self.n_checks = 0
        self.clk = 0
        self._stop = False
        self.strobes: list[int] = []
        self.core = _Core()
        self.leg = "-"
        self.logger.info(
            "ENV boot_bound=%d inflight_settle=%d q_hold=%d fall_bound=%d t_slack=%d "
            "w_wait=%d wdt_hold=%d wl_left=%d ndmreset_halt_cycles=%d tck_ns=%d",
            BOOT_BOUND,
            INFLIGHT_SETTLE,
            Q_HOLD,
            FALL_BOUND,
            T_SLACK,
            W_WAIT,
            WDT_HOLD,
            WL_LEFT,
            NDMRESET_HALT_CYCLES,
            TCK_NS,
        )
        if "skip_fuse_sense" in cocotb.plusargs or "sep_efuse_preload" not in cocotb.plusargs:
            raise AssertionError(
                "this leaf needs real fuse sense of a +sep_efuse_preload image that permits "
                "SEP core debug: otherwise the core debug TAP stays in reset"
            )
        self.write_efuse_image(self.select_efuse_image())
        dut = cocotb.top
        self.out = SepFabricTap("PR-OUT")
        self.rsp = SepFabricTap("PR-OUT-RSP")
        self.mbx = SepMbxWords(self.out, MBX)
        self.dmi = SepJtagDmi.from_dut(dut, tck_period_ns=TCK_NS, log=self.logger)

        async def _pre_reset() -> None:
            self.dmi.take_pins()
            await self.dmi.trst_pulse(tck_cycles=2)
            self._stage_rom()
            self.out.start()
            self.rsp.start()
            cocotb.start_soon(self._sampler())

        await self.bring_up_cpu_boot(0, pre_reset_hook=_pre_reset)
        await self._stage_sram()
        try:
            if not await self._boot(0, "first boot"):
                raise AssertionError("the routine did not boot")
            dut.dmi_core_enable_i.value = 1
            await self.dmi.tlr()
            await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
            await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_ACKHAVERESET)
            st = await self.dmi.dmi_read(DM_DMSTATUS)
            self._ctrl(
                "CTRL-NDM-HAVERESET-ACK",
                not st & (DMSTATUS_ALLHAVERESET | DMSTATUS_ANYHAVERESET),
                f"dmstatus=0x{st:08x}",
            )
            await self._leg_quiesce()
            await self._leg_early_clear()
            await self._leg_cpu_reset("W")
            await self._leg_cpu_reset("W2")
            await self._leg_cpu_reset("WL")
            await self._leg_haltreq()
            await self._leg_timeout()
            counts = lambda: (  # noqa: E731
                self.out.count(0, "aw"),
                self.out.count(0, "w"),
                self.rsp.count(0, "b"),
            )
            balanced = await self._clocks_until(lambda: len(set(counts())) == 1, DRAIN_BOUND)
            n_aw, n_w, n_b = counts()
            self._grade(
                "CHK-NDM-BALANCE",
                balanced,
                f"outbound aw={n_aw} w={n_w} b={n_b} expect equal within {DRAIN_BOUND} clk_i cycles",
            )
        finally:
            self._stop = True
            await RisingEdge(dut.clk_i)
            dut.dmi_core_enable_i.value = 0
            await self.out.stop()
            await self.rsp.stop()
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.seed, self.n_checks)
