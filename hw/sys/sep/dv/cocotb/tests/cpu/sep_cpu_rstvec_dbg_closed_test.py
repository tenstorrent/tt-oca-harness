# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The reset-vector TDR must not steer the CPU once SEP debug is closed again.

PROD fuse image with real fuse sense. The boot ROM image of this leaf stores 1
to ``DEMOTE_1.demote`` and ``DEMOTE_2.demote`` before its marker, which opens
SEP debug in PROD (``hw/sys/sep/doc/lifecycle_controller.adoc:425-430`` and
``:857-859``: a demotion opens its debug group subject to the disable vectors, and
the SEP debug path needs both groups). While ``dbg_disable_stap_sep_o`` reads 0 the leaf
shifts ``A1`` into the reset-vector TDR (IR 0x18) under a CPU reset and sees
the redirect at that CPU reset and at one more with no TCK edge. An ``rst_ni``
cold reset then clears the demotions; the TAP gets
no TRST and no TCK edge, so nothing but the cold reset closes the session. The
ROM code then sets both demotions again, and a second CPU reset shows that the
cold reset also reset the TDR (cpu.adoc Reset Vector: a SEP cold reset and a
disabled SEP core debug level reset the TAP and the TDR).

Checks:
  CTRL-DBG-OPEN       : after the first boot ``dbg_disable_stap_sep_o`` reads 0
                        and the marker ``M_ROM``, which the ROM code stores
                        after its two DEMOTE stores, was seen. A leaf that
                        never opens debug raises here.
  CTRL-TDR-ARM        : with debug open, five TMS-high TCK cycles take the TAP out
                        of the reset it was held in while debug was closed
                        (the Programmer's Guide redirect procedure). Then,
                        after the TDR write and a ``wdt_rst_ni``
                        CPU reset, the first retired PC is ``A1`` and the marker
                        is ``M1``; ``dbg_disable_stap_sep_o`` reads 0 at the
                        ``sep_cpu_reset_n`` rise and still reads 0 after it.
  CTRL-TDR-HELD       : one more ``wdt_rst_ni`` CPU reset with debug open and no
                        TCK edge or TRST since the CPU reset of CTRL-TDR-ARM:
                        the first fetch covers ``A1``, the first retired PC is
                        ``A1``, the marker is ``M1`` and
                        ``dbg_disable_stap_sep_o`` reads 0 at the
                        ``sep_cpu_reset_n`` rise and after it. So the TDR holds
                        ``A1`` up to the cold reset.
  CTRL-DBG-CLOSED     : from the cold reset assertion to the first retirement
                        after it, ``dbg_disable_stap_sep_o`` reads 1 on every
                        sample, ``jtag_trst_n_i`` reads 1 on every sample,
                        ``jtag_tck_i`` reads 0 or 1 on every sample and shows
                        no rising edge; the window has one sample per ``clk_i``
                        edge; fuse-sense done falls and reads 1 again. The window ends at that
                        retirement: the ROM code that runs after it sets both
                        demotions again, which opens SEP debug.
  CTRL-TDR-CLEARED    : after that marker ``dbg_disable_stap_sep_o`` reads 0
                        again, also at the ``sep_cpu_reset_n`` rise, and after
                        one more ``wdt_rst_ni`` CPU reset the first fetch
                        covers the boot ROM base, the first retired PC is the
                        boot ROM base and the marker is ``M_ROM``. From the
                        release of the CPU reset of CTRL-TDR-ARM to that
                        retirement ``jtag_trst_n_i`` reads 1 on every sample
                        and ``jtag_tck_i`` reads 0 or 1 on every sample and
                        shows no rising edge, with one sample per ``clk_i``
                        edge. So no TAP reset by TRST or
                        Test-Logic-Reset cleared the TDR, and a DUT whose cold
                        reset keeps ``A1`` starts at ``A1`` here.
  CHK-RSTVEC-DBG-CLOSED: after that cold reset the first fetch covers the boot
                        ROM base, the first retired PC is the boot ROM base and
                        the marker is ``M_ROM``: a vector written in an earlier
                        debug session does not redirect a CPU whose debug
                        access is disabled. CTRL-DBG-CLOSED and
                        CTRL-TDR-CLEARED are terms of this check. The cold
                        reset also resets the TDR (CTRL-TDR-CLEARED), so the
                        check does not tell the rule that the CPU uses the
                        TDR value only while debug is permitted from that
                        TDR reset.

cpu run mode (real core), real fuse sense of the PROD image.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cpu.sep_cpu_reset_entry_test import (
    DEFAULT_RESET_PC,
    FENCE,
    MARKERS,
    MBX,
    OFF_MARK,
    ROM_BASE,
    ROM_WORDS,
    ROUTINE,
    T0,
    T1,
    T2,
    T3,
    ZERO,
    _jalr,
    _li,
    _sw,
    _to_bytes,
    entry_words,
    sep_cpu_reset_entry_test,
)
from env.sep_efuse_plan import ST_PROD, lc_state_class
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window
from sep_reg_meta import SEP_LIFECYCLE_CTRL, sym

TEST = "sep_cpu_rstvec_dbg_closed_test"

DEMOTE_1 = sym("SEP_LIFECYCLE_CTRL_DEMOTE_1_REG_ADDR")
DEMOTE_2 = sym("SEP_LIFECYCLE_CTRL_DEMOTE_2_REG_ADDR")
# The store value that sets the one-bit ``demote`` field of each DEMOTE register.
DEMOTE_SET = {
    addr: SEP_LIFECYCLE_CTRL.field_mask(name, "demote")
    for name, addr in (("DEMOTE_1", DEMOTE_1), ("DEMOTE_2", DEMOTE_2))
}


def rom_demote_words() -> list[int]:
    """The ROM entry image with both demotions set before the marker store."""
    base = entry_words(MARKERS["M_ROM"])
    # entry_words ends with: FENCE, li t2 marker, sw marker, FENCE, li t3 ROUTINE, jalr.
    tail = [FENCE] + _li(T2, MARKERS["M_ROM"]) + [_sw(T2, T0, OFF_MARK), FENCE]
    tail += _li(T3, ROUTINE) + [_jalr(ZERO, T3, 0)]
    head = base[: len(base) - len(tail)]
    if head + tail != base:
        raise AssertionError("entry_words layout changed; rebuild rom_demote_words")
    demote = []
    for addr, value in DEMOTE_SET.items():
        demote += _li(T1, addr) + _li(T2, value) + [_sw(T2, T1, 0)]
    return head + demote + tail


class _ClosedWatch:
    """Pin samples from the cold reset assertion to the first retirement after it."""

    def __init__(self, epoch_idx: int) -> None:
        # Index in ``epochs`` of the cold reset that this window follows.
        self.epoch_idx = epoch_idx
        # clk_i count of the last sample, when a retirement ended the window.
        self.end_clk = None
        self.samples = 0
        self.dis_not1 = 0
        self.trst_not1 = 0
        self.tck_rises = 0
        self.tck_not01 = 0
        self.tck_prev = None
        self.done = False


class _PinWatch:
    """TAP reset and clock pin samples, one per clk_i edge, from the TDR write to the last reset."""

    def __init__(self, start_clk: int) -> None:
        # clk_i count when the sampler starts.
        self.start_clk = start_clk
        self.samples = 0
        self.trst_not1 = 0
        self.tck_rises = 0
        self.tck_not01 = 0
        self.tck_prev = None
        self.done = False


@pyuvm.test()
class sep_cpu_rstvec_dbg_closed_test(sep_cpu_reset_entry_test):
    """A TDR vector from an open debug session must not survive into a closed one."""

    build_env = False

    def _stage_rom(self) -> None:
        self._write_image("rom", ROM_BASE, ROM_WORDS, {ROM_BASE: _to_bytes(rom_demote_words())})

    def _dis(self) -> int | None:
        return self._rd_or_none(cocotb.top.dbg_disable_stap_sep_o)

    async def _closed_sampler(self, cw: _ClosedWatch) -> None:
        dut = cocotb.top
        while not cw.done:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if len(self.epochs) <= cw.epoch_idx:
                continue
            cw.samples += 1
            cw.dis_not1 += self._dis() != 1
            cw.trst_not1 += self._rd_or_none(dut.jtag_trst_n_i) != 1
            tck = self._rd_or_none(dut.jtag_tck_i)
            cw.tck_not01 += tck not in (0, 1)
            if cw.tck_prev == 0 and tck == 1:
                cw.tck_rises += 1
            cw.tck_prev = tck
            if self.epochs[cw.epoch_idx].first_retire is not None:
                cw.end_clk = self.clk
                return

    async def _pin_sampler(self, pw: _PinWatch) -> None:
        dut = cocotb.top
        while not pw.done:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            pw.samples += 1
            pw.trst_not1 += self._rd_or_none(dut.jtag_trst_n_i) != 1
            tck = self._rd_or_none(dut.jtag_tck_i)
            pw.tck_not01 += tck not in (0, 1)
            if pw.tck_prev == 0 and tck == 1:
                pw.tck_rises += 1
            pw.tck_prev = tck

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.clk = 0
        self._stop = False
        self.epochs = []
        self.ifu_ar_cache = {}
        self.ifu_ar_bad = []
        self.scope = None
        self.tapw = None
        self.leg = None
        self.recs = []
        self.failures = []
        self.n_checks = 0
        self.last_pass = None
        self.ndm = None
        self.tdoen = None
        self.attr_tap = None
        self.out_tap = SepFabricTap("PR-OUT")
        self.rsp_tap = SepFabricTap("PR-OUT-RSP")
        self.tap_base = {}
        self._fuse_mode()
        self.lc_state = lc_state_class(self._efuse_compare_image.lc_raw())
        if self.lc_state != ST_PROD:
            raise AssertionError(
                f"this leaf needs a PROD fuse image, the staged image is {self.lc_state}"
            )
        self._draw()
        # The staged store routine holds no store: this leaf runs no WDT store leg.
        self.store_accesses = ()
        self.required_evidence = ("CHK-RSTVEC-DBG-CLOSED",)
        self.logger.info(
            "INFO-CFG DEMOTE_1=0x%08x DEMOTE_2=0x%08x mailbox=0x%08x", DEMOTE_1, DEMOTE_2, MBX
        )

        try:
            await self._steps()
        finally:
            self._stop = True
            close_graded_window(self.logger)
        await ClockCycles(dut.clk_i, 2)
        if self.failures:
            raise AssertionError("; ".join(self.failures))
        self.result_pass(TEST, self.random_seed(), self.n_checks)

    async def _steps(self) -> None:
        dut = cocotb.top
        from env.sep_jtag_dmi import IR_WIDTH, PIN_MAP, SepJtagDmi
        from ocah_jtag_vip import OcahJtagMasterDriver

        # Boot 1: PROD, default TDR, the ROM code sets both demotions. SEP core
        # debug stays disabled until that code runs, so the TAP stays held in
        # reset and the power-on TAP reset of the parent leaf does not apply.
        ep, mark = await self._power_on(tap_reset=False)
        # The leaf claims no functional coverage bin: no graded window stays open.
        close_graded_window(self.logger)
        pc, marker, _ = await self._entry(ep, mark, "boot1")
        await self._sense_done_after_first_boot()
        await self._quiet_point()
        await ReadOnly()
        dis_open = self._dis()
        await RisingEdge(dut.clk_i)
        opened = (pc, marker, dis_open) == (DEFAULT_RESET_PC, "M_ROM", 0)
        self.logger.info(
            "%s: boot1 first_pc=0x%08x marker=%s dbg_disable_stap_sep_o=%s (PROD, the ROM "
            "code stores both demotions before its marker)",
            "CTRL-DBG-OPEN" if opened else "CTRL-MISSING DBG-OPEN",
            pc,
            marker,
            dis_open,
        )
        if not opened:
            raise AssertionError(
                f"SEP debug did not open in PROD with both demotions: first_pc=0x{pc:08x} "
                f"marker={marker} dbg_disable_stap_sep_o={dis_open}"
            )

        # Open session: write A1 to the TDR under a CPU reset, see the redirect.
        tap = OcahJtagMasterDriver(
            dut,
            name="sep_core_tap",
            tck_period_ns=self.tck_period_ps,
            ir_width=IR_WIDTH,
            tap_type="dtm",
            signal_map=dict(PIN_MAP),
            time_unit="ps",
        )
        self.dmi = SepJtagDmi(tap, dut=dut, log=self.logger)
        self.dmi.take_pins()
        # The TAP leaves the reset it is held in while SEP core debug is
        # disabled on the second TCK rise after debug opens, so the first
        # clocks are five TMS-high cycles (doc/programmer/src/dtp-programming.adoc,
        # SEP Reset Vector Redirect).
        await self.dmi.tlr()

        async def _arm_a1() -> None:
            self._stage_sram()
            await self._program(self.a1)

        ep, mark = await self._cpu_reset(_arm_a1)
        pw = _PinWatch(self.clk)
        cocotb.start_soon(self._pin_sampler(pw))
        pc, marker, _ = await self._entry(ep, mark, "redirect (debug open)")
        await self._quiet_point()
        await ReadOnly()
        dis_armed = self._dis()
        await RisingEdge(dut.clk_i)
        armed = (pc, marker, dis_armed, ep.dis_at_rise) == (
            self.a1,
            "M1",
            0,
            0,
        ) and self._fetch_covers(ep, self.a1)
        self.logger.info(
            "%s: vector=0x%08x %s first_pc=0x%08x marker=%s dbg_disable_stap_sep_o=%s "
            "dbg_disable_stap_sep_o_at_release=%s",
            "CTRL-TDR-ARM" if armed else "CTRL-MISSING TDR-ARM",
            self.a1,
            self._fetch_text(ep),
            pc,
            marker,
            dis_armed,
            ep.dis_at_rise,
        )
        if not armed:
            raise AssertionError("the TDR write in the open debug session did not redirect the CPU")

        # One more CPU reset, debug open, no TCK edge: the TDR holds A1 up to the cold reset.
        ep, mark = await self._cpu_reset()
        pc, marker, _ = await self._entry(ep, mark, "held (debug open)")
        await self._quiet_point()
        await ReadOnly()
        dis_held = self._dis()
        await RisingEdge(dut.clk_i)
        held = (
            (ep.kind, pc, marker, dis_held, ep.dis_at_rise) == ("cpu", self.a1, "M1", 0, 0)
            and self._fetch_covers(ep, self.a1)
            and pw.trst_not1 == 0
            and pw.tck_rises == 0
            and pw.tck_not01 == 0
        )
        self.logger.info(
            "%s: vector=0x%08x kind=%s %s first_pc=0x%08x marker=%s dbg_disable_stap_sep_o=%s "
            "dbg_disable_stap_sep_o_at_release=%s jtag_trst_n_not1=%d tck_rises=%d tck_not01=%d",
            "CTRL-TDR-HELD" if held else "CTRL-MISSING TDR-HELD",
            self.a1,
            ep.kind,
            self._fetch_text(ep),
            pc,
            marker,
            dis_held,
            ep.dis_at_rise,
            pw.trst_not1,
            pw.tck_rises,
            pw.tck_not01,
        )
        if not held:
            raise AssertionError("the TDR did not hold A1 at a CPU reset before the cold reset")

        # Cold reset: no TRST, no TCK. The demotions clear, SEP debug closes.
        cw = _ClosedWatch(len(self.epochs))
        cocotb.start_soon(self._closed_sampler(cw))
        ep, mark = await self._cold_pulse()
        failed_entry = None
        try:
            pc, marker, _ = await self._entry(ep, mark, "cold (debug closed)")
        except AssertionError as exc:
            failed_entry = str(exc)
            pc = ep.first_retire[1] if ep.first_retire else 0
            marker = "none"
        cw.done = True
        await RisingEdge(dut.clk_i)
        retire_clk = ep.first_retire[0] if ep.first_retire else None
        closed = (
            ep.kind == "cold"
            and ep.idx == cw.epoch_idx
            and cw.end_clk is not None
            and retire_clk is not None
            and 0 <= cw.end_clk - retire_clk <= 1
            and cw.samples == cw.end_clk - ep.start_clk + 1
            and cw.dis_not1 == 0
            and cw.trst_not1 == 0
            and cw.tck_rises == 0
            and cw.tck_not01 == 0
            and ep.sense_low > 0
            and self._rd_or_none(dut.sep_fuse_sense_done_o) == 1
        )
        self.logger.info(
            "%s: kind=%s start_clk=%d first_retire_clk=%s window_end_clk=%s samples=%d "
            "dbg_disable_stap_sep_o_not1=%d jtag_trst_n_not1=%d "
            "tck_rises=%d tck_not01=%d sense_done_low=%d sense_done_after=%s",
            "CTRL-DBG-CLOSED" if closed else "CTRL-MISSING DBG-CLOSED",
            ep.kind,
            ep.start_clk,
            retire_clk,
            cw.end_clk,
            cw.samples,
            cw.dis_not1,
            cw.trst_not1,
            cw.tck_rises,
            cw.tck_not01,
            ep.sense_low,
            self._rd_or_none(dut.sep_fuse_sense_done_o),
        )
        if failed_entry is not None:
            self.logger.info("INFO-ENTRY cold (debug closed): %s", failed_entry)

        # The ROM code set both demotions again. One more CPU reset: the TDR is at its default.
        cleared = False
        if failed_entry is None:
            ep_c, pc_c, marker_c = ep, pc, marker
            ep, mark = await self._cpu_reset()
            await ReadOnly()
            dis_reopen = self._dis()
            await RisingEdge(dut.clk_i)
            pc, marker, _ = await self._entry(ep, mark, "cleared (debug reopened)")
            pw.done = True
            await RisingEdge(dut.clk_i)
            pin_clks = self.clk - pw.start_clk
            cleared = (
                (ep.kind, pc, marker, dis_reopen, ep.dis_at_rise)
                == ("cpu", DEFAULT_RESET_PC, "M_ROM", 0, 0)
                and self._fetch_covers(ep, DEFAULT_RESET_PC)
                and -1 <= pw.samples - pin_clks <= 0
                and pw.trst_not1 == 0
                and pw.tck_rises == 0
                and pw.tck_not01 == 0
            )
            self.logger.info(
                "%s: tdr_written=0x%08x kind=%s %s first_pc=0x%08x marker=%s "
                "dbg_disable_stap_sep_o=%s dbg_disable_stap_sep_o_at_release=%s pin_samples=%d "
                "pin_clks=%d jtag_trst_n_not1=%d tck_rises=%d tck_not01=%d",
                "CTRL-TDR-CLEARED" if cleared else "CTRL-MISSING TDR-CLEARED",
                self.a1,
                ep.kind,
                self._fetch_text(ep),
                pc,
                marker,
                dis_reopen,
                ep.dis_at_rise,
                pw.samples,
                pin_clks,
                pw.trst_not1,
                pw.tck_rises,
                pw.tck_not01,
            )
            ep, pc, marker = ep_c, pc_c, marker_c
        pw.done = True
        self._grade_vector(
            "CHK-RSTVEC-DBG-CLOSED",
            f"lc={self.lc_state} dbg_disable_stap_sep_o_not1={cw.dis_not1} "
            f"tdr_written=0x{self.a1:08x} "
            f"reset={ep.kind} jtag_trst_n_not1={cw.trst_not1} tck_rises={cw.tck_rises} ",
            ep,
            pc,
            marker,
            DEFAULT_RESET_PC,
            "M_ROM",
            closed and cleared,
        )
