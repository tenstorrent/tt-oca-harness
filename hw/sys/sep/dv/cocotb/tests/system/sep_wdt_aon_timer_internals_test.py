# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The AON timer wakeup counter, expiry status, watchdog pet and WDOG_REGWEN lock follow the spec.

no_cpu host-AXI CSR test of the SEP WDT aon_timer internals separate from the
bark/bite/NMI story: the WKUP (wakeup) timer + its INTR_STATE.wkup_expired RW1C
status, the WDOG counter advance + pet, and the WDOG_REGWEN config-lock. The WKUP
interrupt OUTPUT is unused in sep, so the expiry is proven via the polled
INTR_STATE.wkup_expired CSR bit (full RW1C clear) -- no ISR/NMI needed. The
test also grades the prescaler divide (CHK-WKUP-PRESCALE), the sticky
WKUP_CAUSE status (CHK-WKUP-CAUSE), INTR_TEST (CHK-INTR-TEST), two registers that
the REGWEN lock leaves writable (CHK-REGWEN-SCOPE) and
SEP_CPU_CTRL.REFERENCE_COUNTER (CHK-REFCNT-RUNS, not an aon_timer register).

Two legs follow the lock legs, each after a wdt_rst_ni_i pulse that returns the
aon_timer registers to their reset values. INFO-WDT-COUNT-WRAP preloads
WDOG_COUNT below 0xFFFF_FFFF and logs the count, the status and the bite request
after the count passes the wrap, then the clear sequence (no line states a wrap
rule for the 32-bit watchdog count). CHK-WDT-COMBO runs the wakeup timer, the
bark threshold, the bite threshold and a pet in one window, with WDOG_REGWEN
locked or not by a seed draw (INFO-DRAW).

CHK-WDT-COUNT-TICK reads the count taps on every clk_wdt edge of the paired stopped
runs of CHK-WKUP-COUNT, CHK-WKUP-PRESCALE and CHK-WDOG-PET: consecutive counts are one
prescaler period apart, with no tolerance in any run mode. The difference of the two
stopped counts of a pair also holds the landing of four control writes, so with a random
synchronizer delay armed (``env/sep_cdc_mode.py``) it has a tolerance of 2 ticks.

Last, after the final watchdog reset, the bench forces the alert pair at the input of
the watchdog alert receiver to a drawn 2'b00 or 2'b11 for a drawn 1 to 4 clocks (WDT
alert sender inject). ``wdt_alert`` and PIC source 13 follow the integrity fail and
drop once the pair is legal again (CHK-WDT-ALERT-INTEG), and
``PERIPH_BUS_ERR_STATUS.wdt`` does not latch it (CHK-WDT-ALERT-INTEG-NOLATCH).
CTRL-WDT-INTEG-TERM counts the forced clocks on which the receiver reports the
integrity fail and no alert pulse.

The graded coverage window of this leaf is open only around the two locked
threshold writes of CHK-REGWEN-LOCK and their readbacks; every other step runs
with it closed.

This test reads the counters frontdoor and on the count taps. It clears the expiry
flags by RW1C and WKUP_CAUSE by a write of 0. The bark to the NMI and the bite to the
reset are not claimed here: cpu/sep_nmi_sanity_test and cpu/sep_reset_wdt_sanity_test
own those legs.

This test runs clk_wdt at WDT_CLK_RATIO (8) core periods, so the counter waits
and poll budgets are sized in core cycles accordingly. The block is always
clocked (no CLOCK_GATE_CTRL ungate). Run mode: no_cpu with +skip_fuse_sense.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, NextTimeStep, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_cdc_mode import cdc_extra_cycles
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_pair_inject import SepPairInject
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import (
    agg_from_pic,
    aon_timer_regwen_gates,
    aon_timer_wkup_ticks_per_count,
)
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_CPU_CTRL, WDT_TIMER
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_irq_aggregator_seq import PERIPH_CLEAR_ADDR, PERIPH_STATUS_ADDR
from seq_lib.sep_wdt_aon_seq import (
    INTR_STATE,
    INTR_TEST,
    INTR_TEST_WKUP_EXPIRED,
    INTR_WDOG_BARK,
    INTR_WKUP_EXPIRED,
    INTR_WKUP_LSB,
    WDOG_BARK_THOLD,
    WDOG_BITE_THOLD,
    WDOG_COUNT,
    WDOG_CTRL,
    WDOG_ENABLE,
    WDOG_REGWEN,
    WKUP_CAUSE,
    WKUP_CAUSE_BIT,
    WKUP_CAUSE_LSB,
    WKUP_COUNT_HI,
    WKUP_COUNT_LO,
    WKUP_CTRL,
    WKUP_ENABLE,
    WKUP_PRESCALER_SHIFT,
    WKUP_THOLD_HI,
    WKUP_THOLD_LO,
    SepWdtAon,
    SepWdtCfg,
)

# How much faster than the silicon 1000x ratio we run clk_wdt for this CSR test
# (sim-timing knob): clk_wdt = WDT_CLK_RATIO x the core period -- still
# slower than the core (a valid CDC ratio) so the aon_timer clk_i->clk_aon register
# CDC (prim_reg_cdc busy-stall on a WKUP_CTRL/WDOG enable write) and the counters
# resolve within the AXI timeout, while still exercising the count/expiry/lock paths.
WDT_CLK_RATIO = 8

# clk_wdt ticks the free-running WDOG_COUNT must climb before the REGWEN-scope
# probe lowers it. A literal: it is the non-vacuity anchor for that check and
# must not move with any seeded value.
_COUNT_RUN_FLOOR = 40

TEST = "sep_wdt_aon_timer_internals_test"

# CHK-WKUP-PRESCALE window, in units of the divided count step: the window is
# _PRESCALE_STEPS_PER_P x P steps of P + 1 ticks. At that length a divisor of P
# gives at least two more counts than the read bound of the P + 1 divisor allows,
# and a divisor of 2 x (P + 1) gives about half the counts, so both fail.
_PRESCALE_STEPS_PER_P = 3

# CHK-WKUP-COUNT window in clk_wdt ticks (prescaler 0): the length difference
# of the two stopped runs.
_COUNT_WINDOW_TICKS = 60

# CHK-WDOG-PET window in clk_wdt ticks: the length difference of the two
# stopped watchdog runs.
_PET_WINDOW_TICKS = 1200

# Length in clk_wdt ticks of the shorter stopped run of each pair. It leaves
# room for the enable readback before the stop write.
_RUN_BASE_TICKS = 32

# CHK-WKUP-EXPIRE point legs (environment choices): each leg starts
# _EXPIRE_GUARD + 1 counts away from the start whose run would end on the
# threshold, and reads INTR_STATE and WKUP_CAUSE _EXPIRE_WAIT_TICKS clk_wdt
# ticks after its stopped count settles.
_EXPIRE_GUARD = 1
_EXPIRE_WAIT_TICKS = 64

# A stopped count is settled when two reads _SETTLE_TICKS clk_wdt ticks apart
# agree; at most _SETTLE_POLLS reads follow the first (environment choices; the
# age of a count read is not stated).
_SETTLE_TICKS = 8
_SETTLE_POLLS = 8

# Generated field masks of the registers the lock legs grade. Both thresholds
# are one 32-bit field (aon_timer.hjson WDOG_BARK_THOLD / WDOG_BITE_THOLD,
# bits 31:0), so the field mask is the whole register word.
_REGWEN_MASK = WDT_TIMER.field_mask("WDOG_REGWEN", "regwen")
_REGWEN_LSB = WDT_TIMER.field_lsb("WDOG_REGWEN", "regwen")
_BARK_MASK = WDT_TIMER.field_mask("WDOG_BARK_THOLD", "threshold")
_BITE_MASK = WDT_TIMER.field_mask("WDOG_BITE_THOLD", "threshold")

# Salt of the leaf's own draw stream for the WDOG_BITE_THOLD lock leg. A
# separate stream leaves every SepWdtCfg draw, and so every recorded seed,
# where it was.
_LOCK_DRAW_SALT = 0xB17E_10C4

# WDOG_BITE_THOLD draw range (an environment choice; the specification gives
# no value). The watchdog stays enabled through the lock legs and the
# REGWEN-scope probe, so the bite threshold is drawn far above any count those
# legs let the counter reach and above the SepWdtCfg bark draw range. The upper
# bound stays below the park value CHK-WDOG-PET writes, so the pre-lock write
# changes the register.
_BITE_DRAW_LO = 0x0010_0000
_BITE_DRAW_HI = 0x00F0_0000


class _LockDraws:
    """WDOG_BITE_THOLD values of the lock legs, from the leaf's salted stream.

    ``bite_postlock`` differs from ``bite_prelock`` by construction: it is drawn
    from the range with one value fewer and stepped over the pre-lock value.
    """

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed ^ _LOCK_DRAW_SALT)
        span = _BITE_DRAW_HI - _BITE_DRAW_LO
        self.bite_prelock = _BITE_DRAW_LO + rng.randrange(span)
        post = _BITE_DRAW_LO + rng.randrange(span - 1)
        if post >= self.bite_prelock:
            post += 1
        self.bite_postlock = post

    def summary(self) -> str:
        return f"bite_prelock=0x{self.bite_prelock:08x} bite_postlock=0x{self.bite_postlock:08x}"


# Seed stream of the wrap and concurrent legs. A separate stream leaves every
# earlier draw, and so every recorded seed, where it was.
_TAIL_DRAW_SALT = 0xC0B0_57A1

# Largest WDOG_COUNT value (one 32-bit field, aon_timer.hjson WDOG_COUNT bits 31:0).
_COUNT_MAX = WDT_TIMER.field_mask("WDOG_COUNT", "count")

# Wrap leg draws (environment choices): WDOG_BARK_THOLD and WDOG_BITE_THOLD sit
# j and i below _COUNT_MAX, and the WDOG_COUNT preload k below it, so the count
# passes the bark threshold, then the bite threshold, then the wrap. The wait
# runs _WRAP_PAST clk_wdt ticks past the wrap.
_WRAP_J = (16, 31)
_WRAP_I = (0, 15)
_WRAP_K = (32, 63)
_WRAP_PAST = 32

# Concurrent leg draws in clk_wdt ticks (environment choices): the wakeup
# threshold Tw (prescaler 0), the bark threshold Tb and the bite-to-bark gap G.
_COMBO_TW = (16, 48)
_COMBO_TB = (64, 96)
_COMBO_G = (128, 192)
# Largest step of the drawn locked WDOG_BITE_THOLD write above the bite threshold.
_COMBO_TRY_MAX = 64
# A: the count allowance of a status read against a count read, in clk_wdt
# ticks (the age of a count copy is not stated, INFO-WDT-COUNT-AGE).
_COUNT_ALLOW = 4
# Least distance in counts from the count read before the pet to the bite threshold.
_PET_MARGIN = 64

# wdt_rst_ni_i pulse: at least _PULSE_CYCLES clk_i cycles low, and held until the
# bite request reads 0 for at most _BITE_FALL_WDT clk_wdt periods. _RESET_BOUND
# bounds the wait for sep_cpu_reset_n_o after the release, in clk_i cycles.
_PULSE_CYCLES = 16
_BITE_FALL_WDT = 4
_RESET_BOUND = 4_000

# Alert integrity leg. The receiver pair idles at {alert_p, alert_n} = 2'b01; the leg
# forces a drawn 2'b00 or 2'b11 for a drawn 1 to 4 clocks from its own salted stream.
_INTEG_SALT = 0x5744_4947
_INTEG_WIDTH = (1, 4)
_PAIR_IDLE = 0b01
_PAIR_ALERT = 0b10
# Idle clocks CTRL-WDT-INTEG-PRE needs in a row, inside a bound that covers the
# receiver init handshake after the last watchdog reset.
_INTEG_PRE_CLOCKS = 8
_INTEG_PRE_BOUND = 2_000
# Clocks after the enable drops before the quiet window, and its length.
_INTEG_POST_SKIP = 2
_INTEG_POST_CLOCKS = 16
_WDT_ALERT_IRQ = agg_from_pic("WDT alert")
_PBE_WDT = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_STATUS", "wdt")
_PBE_WDT_CLR = SEP_CPU_CTRL.field_mask("PERIPH_BUS_ERR_CLEAR", "wdt")
# Negative controls of the alert integrity leg (scratch runs only, never in a
# testlist): legal = value 2'b01, alert = value 2'b10, off = no inject,
# latch = a 1-byte write to WDOG_BARK_THOLD before the PERIPH_BUS_ERR_STATUS read.
_NEG_WDT_INTEG = "sep_neg_wdt_integ"
# Negative controls of CHK-WDT-COUNT-TICK (scratch runs only, never in a testlist), in the
# longer run of each pair: gap = the enable is written 0 and back to 1 during the run,
# step = the count is written during the run.
_NEG_COUNT_TICK = "sep_neg_count_tick"


class _TailDraws:
    """Draws of the wrap and concurrent legs, from the leaf's second salted stream."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed ^ _TAIL_DRAW_SALT)
        self.combo_lock = rng.choice((False, True))
        self.tw = rng.randrange(_COMBO_TW[0], _COMBO_TW[1] + 1)
        self.tb = rng.randrange(_COMBO_TB[0], _COMBO_TB[1] + 1)
        self.g = rng.randrange(_COMBO_G[0], _COMBO_G[1] + 1)
        self.bite_try = self.tb + self.g + rng.randrange(1, _COMBO_TRY_MAX + 1)
        self.wrap_j = rng.randrange(_WRAP_J[0], _WRAP_J[1] + 1)
        self.wrap_i = rng.randrange(_WRAP_I[0], _WRAP_I[1] + 1)
        self.wrap_k = rng.randrange(_WRAP_K[0], _WRAP_K[1] + 1)

    def summary(self) -> str:
        return (
            f"combo_regwen_lock={int(self.combo_lock)} tw={self.tw} tb={self.tb} g={self.g} "
            f"bite_try={self.bite_try} wrap_j={self.wrap_j} wrap_i={self.wrap_i} "
            f"wrap_k={self.wrap_k}"
        )


# SEP_CPU_CTRL.REFERENCE_COUNTER is one 64-bit field. The high 32-bit AXI
# window is the last word of that field.
REFERENCE_COUNTER_LO = SEP_CPU_CTRL.addr("REFERENCE_COUNTER")
_RC_BITS = SEP_CPU_CTRL.field_width("REFERENCE_COUNTER", "rc")
if _RC_BITS % 32:
    raise RuntimeError(f"REFERENCE_COUNTER.rc is {_RC_BITS} bits, not a multiple of 32")
REFERENCE_COUNTER_HI = REFERENCE_COUNTER_LO + 4 * ((_RC_BITS // 32) - 1)


@pyuvm.test()
class sep_wdt_aon_timer_internals_test(sep_base_test):
    """WKUP timer (count + expiry RW1C), WDOG pet, and WDOG_REGWEN config-lock."""

    required_evidence = (
        "CHK-WKUP-COUNT",
        "CHK-WKUP-PRESCALE",
        "CHK-WDT-COUNT-TICK",
        "CHK-WKUP-EXPIRE",
        "CHK-WKUP-CAUSE",
        "CHK-INTR-TEST",
        "CHK-WDOG-PET",
        "CHK-REFCNT-RUNS",
        "CHK-NONVAC",
        "CHK-REGWEN-LOCK",
        "CHK-REGWEN-SCOPE",
        "CHK-WDT-COMBO",
        "CHK-WDT-ALERT-INTEG",
        "CHK-WDT-ALERT-INTEG-NOLATCH",
    )

    async def _grade(self, ok: bool, chk: str, fail: str) -> None:
        """Close the graded window first, then raise ``<chk> FAIL``, on a failed check.

        The close waits for the next time step, so it never writes in a ReadOnly
        phase.
        """
        if not ok:
            await NextTimeStep()
            close_graded_window(self.logger)
            raise AssertionError(f"{chk} FAIL: {fail}")

    async def _poll_bit_set(
        self, addr: int, bit: int, *, timeout_cycles: int, step: int
    ) -> tuple[bool, int]:
        """Poll addr until (val>>bit)&1 == 1 or timeout; the caller grades it."""
        waited = 0
        val = 0
        while waited < timeout_cycles:
            val = await self.wdt.read(addr)
            if (val >> bit) & 1:
                return True, val
            await ClockCycles(cocotb.top.clk_i, step)
            waited += step
        return False, val

    async def _poll_bit_clear(
        self, addr: int, bit: int, *, timeout_cycles: int, step: int
    ) -> tuple[bool, int]:
        """Poll addr until (val>>bit)&1 == 0 or timeout (for AON-domain clears that
        settle over a few clk_wdt cycles via the register CDC)."""
        waited = 0
        val = 0
        while waited < timeout_cycles:
            val = await self.wdt.read(addr)
            if ((val >> bit) & 1) == 0:
                return True, val
            await ClockCycles(cocotb.top.clk_i, step)
            waited += step
        return False, val

    async def _poll_at_least(
        self, addr: int, floor: int, *, timeout_cycles: int, step: int
    ) -> tuple[bool, int]:
        """Poll addr until the read value is >= floor or timeout (for AON-domain
        writes that settle over a few clk_wdt cycles via the register CDC)."""
        waited = 0
        val = 0
        while waited < timeout_cycles:
            val = await self.wdt.read(addr)
            if val >= floor:
                return True, val
            await ClockCycles(cocotb.top.clk_i, step)
            waited += step
        return False, val

    async def _poll_at_most(
        self, addr: int, ceiling: int, *, timeout_cycles: int, step: int
    ) -> tuple[bool, int]:
        """Poll addr until the read value is <= ceiling or timeout. The mirror of
        _poll_at_least, for proving a write that LOWERS a free-running counter."""
        waited = 0
        val = 0
        while waited < timeout_cycles:
            val = await self.wdt.read(addr)
            if val <= ceiling:
                return True, val
            await ClockCycles(cocotb.top.clk_i, step)
            waited += step
        return False, val

    async def run_scenario(self) -> None:
        self.cfg_wdt = SepWdtCfg(self.random_seed())
        self.logger.info("WDT config: %s", self.cfg_wdt.summary())
        self.lock_draws = _LockDraws(self.cfg_wdt.seed)
        self.logger.info("WDT lock draws: %s", self.lock_draws.summary())
        self.tail = _TailDraws(self.cfg_wdt.seed)
        self.logger.info("INFO-DRAW wrap_combo: %s", self.tail.summary())
        # Speed clk_wdt for this CSR test (see WDT_CLK_RATIO). Set before bring-up so
        # start_clocks picks it up. _tick = core cycles per clk_wdt tick.
        self.cfg.wdt_clk_period_ns = WDT_CLK_RATIO * self.cfg.sys_clk_period_ns
        self._tick = WDT_CLK_RATIO
        self.logger.info(
            "WDT sim-timing knob: clk_wdt=%dns (%dx core), _tick=%d core cycles",
            self.cfg.wdt_clk_period_ns,
            WDT_CLK_RATIO,
            self._tick,
        )
        await self.bring_up_no_cpu()
        self.wdt = SepWdtAon(self)

        await self._chk_wkup_count()
        await self._chk_wkup_prescale()
        await self._chk_wkup_expire()
        await self._chk_wkup_expire_point()
        await self._chk_intr_test()
        await self._chk_wdog_pet()
        await self._chk_reference_counter()
        await self._chk_regwen_lock_and_nonvac()
        await self._wdt_rst_pulse("before_wrap")
        await self._info_count_wrap()
        await self._chk_combo()
        await self._chk_alert_integ()
        # Each facet logs its own PASS line, and the plan rows key on those.

    async def _read_refcnt(self) -> int:
        """The 64-bit reference count, high half first.

        Reading high then low, and requiring the high half to be unchanged
        afterwards, is what keeps a carry between the two reads from being
        reported as a count that went backwards.
        """
        hi = await self.wdt.read(REFERENCE_COUNTER_HI)
        lo = await self.wdt.read(REFERENCE_COUNTER_LO)
        hi_again = await self.wdt.read(REFERENCE_COUNTER_HI)
        if hi_again != hi:
            # A carry landed between the halves; take the pair again on the
            # new high half rather than returning a torn value.
            lo = await self.wdt.read(REFERENCE_COUNTER_LO)
            hi = hi_again
        return (hi << 32) | lo

    async def _chk_reference_counter(self) -> None:
        """CHK-REFCNT-RUNS on SEP_CPU_CTRL.REFERENCE_COUNTER.

        hw/sys/sep/doc/clk_rst.adoc:24: clk_ref_i is the "free-running reference
        clock counted by REFERENCE_COUNTER; the count crosses into clk_i for
        software access". A frozen counter reads as a stable CSR, so two reads
        400 core clocks apart must differ.
        """
        first = await self._read_refcnt()
        await ClockCycles(cocotb.top.clk_i, 400)
        second = await self._read_refcnt()
        await self._grade(
            second > first,
            "CHK-REFCNT-RUNS",
            f"REFERENCE_COUNTER did not advance across a "
            f"400-cycle window ({first} -> {second}). The counter runs on "
            "clk_ref_i and resynchronises onto clk_i; a reference clock that is "
            "not running, or a CDC that never hands the value over, both read as "
            "a stable count",
        )
        self.logger.info(
            "CHK-REFCNT-RUNS PASS: REFERENCE_COUNTER %d -> %d across 400 core "
            "cycles, so the clk_ref_i counter and its crossing onto clk_i are live",
            first,
            second,
        )

        # A software load of REFERENCE_COUNTER is not graded. The update crosses a
        # depth-1 async FIFO that drops an update arriving before the previous one
        # has crossed, with no error indication, and CntUpdateAccepted_A is compiled
        # out by COMMON_CELLS_ASSERTS_OFF; with clk_i at 1.25 ns and clk_ref_i at
        # 10 ns the loss is silent.

    async def _timed_read(self, addr: int) -> tuple[int, int, int]:
        """Read ``addr``; return the value and the simulation times (ps) of issue and response."""
        t_issue = int(get_sim_time("ps"))
        val = await self.wdt.read(addr)
        return val, t_issue, int(get_sim_time("ps"))

    async def _settled_count(self, chk: str, count_reg: int) -> tuple[int, int]:
        """Read a stopped counter until two reads ``_SETTLE_TICKS`` apart agree.

        Return the first read and the settled value. The age of a count read is
        not stated (``INFO-WDT-COUNT-AGE``), so the first read after the stop can
        still show an older count; a stopped counter does not change, so equal
        reads give its value.
        """
        clk = cocotb.top.clk_wdt_i
        first = await self.wdt.read(count_reg)
        prev = first
        for _ in range(_SETTLE_POLLS):
            await ClockCycles(clk, _SETTLE_TICKS)
            cur = await self.wdt.read(count_reg)
            if cur == prev:
                return first, cur
            prev = cur
        await self._grade(
            False,
            chk,
            f"precondition: the stopped count at 0x{count_reg:x} did not settle in "
            f"{_SETTLE_POLLS} reads {_SETTLE_TICKS} ticks apart (first {first}, last {prev})",
        )
        return first, prev

    async def _count_steps(self, tap, out: dict) -> None:
        """Record every change of the count ``tap`` with its clk_wdt edge index, until cancelled."""
        clk = cocotb.top.clk_wdt_i
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            v = tap()
            if v != out["last"]:
                out["steps"].append((out["edge"], v))
                out["last"] = v
            out["edge"] += 1

    async def _grade_ticks(self, chk: str, tag: str, rec: dict, count: int, d: int) -> None:
        """CHK-WDT-COUNT-TICK: the count tap steps by one every ``d`` clk_wdt edges.

        "The number of cycles per tick is one more than the 12-bit
        WKUP_CTRL.prescaler field"
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:32``), and the
        watchdog count "increments on every tick of the AON clock" (README.md:52).
        The tap and the edges are in one clock domain, so the check has no tolerance.
        The steps number the settled stopped count ``count``. The longer run (``tag`` b)
        needs two steps or more, so that a step distance is graded.
        """
        steps = rec["steps"]
        bad_step = [(e, v) for i, (e, v) in enumerate(steps) if v != i + 1]
        gaps = [b[0] - a[0] for a, b in zip(steps, steps[1:])]
        bad_gap = [(i + 1, g) for i, g in enumerate(gaps) if g != d]
        line = (
            f"run_chk={chk} run={tag} steps={len(steps)} stopped_count={count} "
            f"edges_per_count={d} gaps={len(gaps)} bad_gaps={len(bad_gap)} "
            f"first_bad_gap={bad_gap[:1] or 'none'} bad_steps={len(bad_step)} "
            f"first_bad_step={bad_step[:1] or 'none'}"
        )
        # The base run ends below one count when d is above its length.
        if tag == "b" and not gaps:
            await self._grade(False, "CTRL-MISSING CHK-WDT-COUNT-TICK", line)
        await self._grade(
            not bad_step and not bad_gap and len(steps) == count, "CHK-WDT-COUNT-TICK", line
        )
        self.logger.info("CHK-WDT-COUNT-TICK PASS: %s", line)

    async def _write_at_tick(self, reg: int, data: int) -> tuple[int, int]:
        """Write ``reg`` after the next rising clk_wdt edge.

        A rising clk_wdt edge is also a rising clk_i edge, and the order of the two
        callbacks depends on the simulator. The write is issued at the falling clk_i
        edge that follows, so the AXI driver always takes the same clk_i edge.
        Return the time of the clk_wdt edge and the time from it to the write
        response, in ps.
        """
        await RisingEdge(cocotb.top.clk_wdt_i)
        t_tick = int(get_sim_time("ps"))
        await FallingEdge(cocotb.top.clk_i)
        await self.wdt.write(reg, data)
        return t_tick, int(get_sim_time("ps")) - t_tick

    async def _stopped_run(
        self,
        chk: str,
        ctrl: int,
        enable: int,
        count_reg: int,
        ticks: int,
        neg: str | None = None,
    ) -> dict[str, int]:
        """Run a counter for exactly ``ticks`` clk_wdt edges between two control writes.

        The counter is stopped on entry, its count preset by the caller. The enable write
        and the stop write (0) to ``ctrl`` follow two rising clk_wdt edges that are
        ``ticks`` edges apart (``_write_at_tick``). Each control write is read back before the next
        step: a read back "will guarantee the completion of all previous
        writes" (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/doc/theory_of_operation.md:26-28``).
        A timer counts only while its enable is set (``theory_of_operation.md:4``),
        so after the stop write the count is fixed and ``_settled_count`` reads
        it. The return holds that count, the first read after the stop, and the
        time from each of the two clk_wdt edges to its write response in ps.
        """
        period = round(self.cfg.wdt_clk_period_ns * 1000)
        t_on, on_resp = await self._write_at_tick(ctrl, enable)
        rb_on = await self.wdt.read(ctrl)
        t_off = t_on + ticks * period
        now = int(get_sim_time("ps"))
        await self._grade(
            rb_on == enable and now <= t_off - period,
            chk,
            f"precondition: enable readback 0x{rb_on:x} expected 0x{enable:x}, done at "
            f"{now} ps, stop edge due at {t_off} ps",
        )
        if neg is not None:
            self.logger.info("INFO-NEG-CONTROL: +%s=%s in the run of %s", _NEG_COUNT_TICK, neg, chk)
            if neg == "gap":
                await self.wdt.write(ctrl, 0)
                await self.wdt.read(ctrl)
                await self.wdt.write(ctrl, enable)
            else:
                await self.wdt.write(count_reg, 0x1000)
            now = int(get_sim_time("ps"))
        await Timer(t_off - now - period // 2, units="ps")
        t_stop, off_resp = await self._write_at_tick(ctrl, 0)
        rb_off = await self.wdt.read(ctrl)
        await self._grade(
            rb_off == 0 and t_stop == t_off,
            chk,
            f"precondition: stop readback 0x{rb_off:x} expected 0x0, stop edge at "
            f"{t_stop} ps expected {t_off} ps",
        )
        first, count = await self._settled_count(chk, count_reg)
        return {
            "count": count,
            "first": first,
            "on_resp": on_resp,
            "off_resp": off_resp,
        }

    async def _run_pair(
        self, chk: str, ctrl: int, enable: int, count_regs: tuple[int, ...], ticks: int, d: int
    ) -> tuple[int, int, int, str]:
        """Count advance between two stopped runs of ``_RUN_BASE_TICKS`` and ``_RUN_BASE_TICKS + ticks``.

        Each run starts from a stopped counter at 0 (written and read back).
        Both runs have the same control writes at the same clk_wdt phase, so
        the clk_wdt edges from a control write to its effect on the count are
        the same in both runs (the write responses must take the same time).
        That latency is not stated, and the difference of the two stopped
        counts cancels it: with ``ticks`` a multiple of the divisor ``d`` and
        the prescaler count reset by each control write, the difference is
        ``ticks / d`` exactly. With a random synchronizer delay armed each control
        write lands up to N = ``cdc_extra_cycles()`` ticks later, so the two run
        lengths differ from ``ticks`` by up to 2N ticks, and the counts by up to
        ceil(2N / d). The steps inside each run are graded with no tolerance on the
        count tap (``_grade_ticks``). Return the advance, ``ticks / d``, that
        tolerance and a log fragment with both runs.
        """
        dut = cocotb.top
        if ctrl == WDOG_CTRL:
            tap = lambda: self.rd(dut.wdt_wdog_count_o)  # noqa: E731
        else:
            tap = lambda: self.rd(dut.aon_wkup_probe_o, 0xFFFF_FFFF)  # noqa: E731
        neg = cocotb.plusargs.get(_NEG_COUNT_TICK)
        runs = []
        for w in (_RUN_BASE_TICKS, _RUN_BASE_TICKS + ticks):
            await self.wdt.write(ctrl, 0)
            rb = await self.wdt.read(ctrl)
            for reg in count_regs:
                await self.wdt.write(reg, 0)
            zero = [await self.wdt.read(reg) for reg in count_regs]
            await self._grade(
                rb == 0 and not any(zero),
                chk,
                f"precondition: stopped counter readback ctrl=0x{rb:x} count={zero}, "
                f"expected 0 and 0",
            )
            longer = w != _RUN_BASE_TICKS
            rec: dict = {"edge": 0, "last": 0, "steps": []}
            mon = cocotb.start_soon(self._count_steps(tap, rec))
            run = await self._stopped_run(
                chk, ctrl, enable, count_regs[-1], w, neg if longer else None
            )
            mon.cancel()
            await self._grade_ticks(chk, "b" if longer else "a", rec, run["count"], d)
            runs.append(run)
        ra, rb_ = runs
        await self._grade(
            ra["on_resp"] == rb_["on_resp"] and ra["off_resp"] == rb_["off_resp"],
            chk,
            f"precondition: control write responses differ between the runs "
            f"(enable {ra['on_resp']}/{rb_['on_resp']} ps, stop {ra['off_resp']}/"
            f"{rb_['off_resp']} ps)",
        )
        adv = (rb_["count"] - ra["count"]) & 0xFFFF_FFFF
        tol = -(-2 * cdc_extra_cycles() // d)
        frag = (
            f"runs {_RUN_BASE_TICKS}/{_RUN_BASE_TICKS + ticks} ticks stopped at "
            f"{ra['count']}/{rb_['count']} tolerance={tol}"
        )
        for tag, w, r in (("a", _RUN_BASE_TICKS, ra), ("b", _RUN_BASE_TICKS + ticks, rb_)):
            self.logger.info(
                "INFO-WDT-COUNT-AGE: %s run=%s ctrl=0x%x ticks=%d d=%d stopped=%d "
                "first_read_after_stop=%d offset=%d",
                chk,
                tag,
                ctrl,
                w,
                d,
                r["count"],
                r["first"],
                r["count"] - w // d,
            )
        return adv, ticks // d, tol, frag

    async def _wkup_pair(
        self, chk: str, prescaler: int, ticks: int, d: int
    ) -> tuple[int, int, int, str]:
        """``_run_pair`` on the wakeup counter with ``prescaler``; the threshold stays high."""
        await self.wdt.write(WKUP_THOLD_HI, 0)
        await self.wdt.write(WKUP_THOLD_LO, self.cfg_wdt.wkup_high_thold)
        return await self._run_pair(
            chk,
            WKUP_CTRL,
            WKUP_ENABLE | (prescaler << WKUP_PRESCALER_SHIFT),
            (WKUP_COUNT_HI, WKUP_COUNT_LO),
            ticks,
            d,
        )

    async def _chk_wkup_count(self) -> None:
        """CHK-WKUP-COUNT: with prescaler 0 WKUP_COUNT advances by one per clk_wdt tick.

        The rate is "one more than the 12-bit WKUP_CTRL.prescaler field" cycles
        per count (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:32``),
        so at prescaler 0 two stopped runs ``_COUNT_WINDOW_TICKS`` edges apart in
        length differ by exactly ``_COUNT_WINDOW_TICKS`` counts (``_run_pair``, which
        states the tolerance with a random synchronizer delay armed).
        ``INTR_STATE.wkup_expired`` stays 0 under the high threshold of both runs.
        """
        adv, exp, tol, frag = await self._wkup_pair(
            "CHK-WKUP-COUNT", 0, _COUNT_WINDOW_TICKS, aon_timer_wkup_ticks_per_count(0)
        )
        await self._grade(
            abs(adv - exp) <= tol,
            "CHK-WKUP-COUNT",
            f"WKUP_COUNT advanced {adv} with prescaler 0 over {_COUNT_WINDOW_TICKS} more "
            f"ticks, expected {exp} ({frag})",
        )
        intr = await self.wdt.read(INTR_STATE)
        exp_quiet = 0
        await self._grade(
            (intr & INTR_WKUP_EXPIRED) == exp_quiet,
            "CHK-WKUP-COUNT",
            f"high threshold expired in the count runs: wkup_expired="
            f"0x{intr & INTR_WKUP_EXPIRED:x} expected 0x{exp_quiet:x} "
            f"(INTR_STATE=0x{intr:08x}, advance={adv}, thold={self.cfg_wdt.wkup_high_thold})",
        )
        # A write of INTR_TEST.wkup_timer_expired forces the status bit.
        await self.wdt.write(INTR_TEST, INTR_TEST_WKUP_EXPIRED)
        forced = await self.wdt.read(INTR_STATE)
        exp_forced = INTR_WKUP_EXPIRED
        await self._grade(
            (forced & INTR_WKUP_EXPIRED) == exp_forced,
            "CHK-WKUP-COUNT",
            f"INTR_TEST did not force INTR_STATE.wkup_expired: "
            f"0x{forced & INTR_WKUP_EXPIRED:x} expected 0x{exp_forced:x} (0x{forced:08x})",
        )
        await self.wdt.write(INTR_STATE, INTR_WKUP_EXPIRED)
        self.logger.info(
            "CHK-WKUP-COUNT PASS: WKUP_COUNT advanced %d with prescaler 0 over %d more "
            "ticks, expected %d (%s); wkup_expired under the high threshold=0x%x expected "
            "0x%x; intr_test_forced=0x%x expected 0x%x (INTR_STATE=0x%08x)",
            adv,
            _COUNT_WINDOW_TICKS,
            exp,
            frag,
            intr & INTR_WKUP_EXPIRED,
            exp_quiet,
            forced & INTR_WKUP_EXPIRED,
            exp_forced,
            forced,
        )

    async def _chk_wkup_prescale(self) -> None:
        """CHK-WKUP-PRESCALE: WKUP_CTRL.prescaler divides the wakeup count rate by prescaler + 1.

        "The number of cycles per tick is one more than the 12-bit
        WKUP_CTRL.prescaler field"
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:32``), and
        each WKUP_CTRL write resets the internal prescaler count
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/doc/registers.md:42``),
        so every stopped run starts its prescaler count at the enable write. The
        rate is carried by ``sep_spec_tables.aon_timer_wkup_ticks_per_count``.
        Two stopped runs whose lengths differ by W = _PRESCALE_STEPS_PER_P x P x D
        ticks, D = prescaler + 1, differ by exactly W / D counts (``_run_pair``);
        the undivided pair differs by exactly W (``_run_pair`` states the tolerance
        with a random synchronizer delay armed). A divisor of P gives 3 x (P + 1)
        counts and a divisor of 2 x D gives 1.5 x P counts, so both fail.
        """
        presc = self.cfg_wdt.wkup_prescaler
        div = aon_timer_wkup_ticks_per_count(presc)
        window = _PRESCALE_STEPS_PER_P * presc * div
        adv_fast, exp_fast, tol_fast, frag_fast = await self._wkup_pair(
            "CHK-WKUP-PRESCALE", 0, window, aon_timer_wkup_ticks_per_count(0)
        )
        await self._grade(
            abs(adv_fast - exp_fast) <= tol_fast,
            "CHK-WKUP-PRESCALE",
            f"prescaler=0 advanced {adv_fast} over {window} more ticks, expected {exp_fast} "
            f"({frag_fast})",
        )
        adv_slow, exp_slow, tol_slow, frag_slow = await self._wkup_pair(
            "CHK-WKUP-PRESCALE", presc, window, div
        )
        await self._grade(
            abs(adv_slow - exp_slow) <= tol_slow,
            "CHK-WKUP-PRESCALE",
            f"prescaler={presc} advanced {adv_slow} over {window} more ticks, expected "
            f"{exp_slow} at {div} ticks per count ({frag_slow})",
        )
        self.logger.info(
            "CHK-WKUP-PRESCALE PASS: over %d more ticks WKUP_COUNT advanced %d with "
            "prescaler=0 (expected %d; %s) and %d with prescaler=%d (expected %d at %d "
            "ticks per count; %s)",
            window,
            adv_fast,
            exp_fast,
            frag_fast,
            adv_slow,
            presc,
            exp_slow,
            div,
            frag_slow,
        )

    async def _expiry_quiet(self, chk: str, thold: int, count: int) -> tuple[int, int]:
        """Stop the wakeup counter, preset its count and threshold, and clear both expiry flags.

        The writes are followed by readbacks (a read back "will guarantee the
        completion of all previous writes",
        ``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/doc/theory_of_operation.md:26-28``).
        As a precondition on the ``chk`` line, the readbacks equal the written
        values and ``INTR_STATE.wkup_expired`` and ``WKUP_CAUSE.cause`` read 0
        before the counter is enabled, so a set read later comes from the run
        that follows. Return the INTR_STATE and WKUP_CAUSE reads.
        """
        await self.wdt.write(WKUP_CTRL, 0)
        await self.wdt.write(WKUP_COUNT_HI, 0)
        await self.wdt.write(WKUP_COUNT_LO, count)
        await self.wdt.write(WKUP_THOLD_HI, 0)
        await self.wdt.write(WKUP_THOLD_LO, thold)
        await self.wdt.write(INTR_STATE, INTR_WKUP_EXPIRED)
        await self.wdt.write(WKUP_CAUSE, 0)
        exp_rb = [0, 0, count, 0, thold]
        rb = [
            await self.wdt.read(reg)
            for reg in (WKUP_CTRL, WKUP_COUNT_HI, WKUP_COUNT_LO, WKUP_THOLD_HI, WKUP_THOLD_LO)
        ]
        intr = await self.wdt.read(INTR_STATE)
        cause = await self.wdt.read(WKUP_CAUSE)
        await self._grade(
            rb == exp_rb and (intr & INTR_WKUP_EXPIRED) == 0 and (cause & WKUP_CAUSE_BIT) == 0,
            chk,
            f"precondition: before the enable WKUP_CTRL/COUNT_HI/COUNT_LO/THOLD_HI/THOLD_LO "
            f"read {[hex(v) for v in rb]} expected {[hex(v) for v in exp_rb]}, "
            f"wkup_expired=0x{intr & INTR_WKUP_EXPIRED:x} cause=0x{cause & WKUP_CAUSE_BIT:x} "
            f"expected 0x0 and 0x0",
        )
        return intr, cause

    async def _chk_wkup_expire(self) -> None:
        """CHK-WKUP-EXPIRE (set): wkup_expired sets with the count at or above WKUP_THOLD.

        The expiry fires "each time the pre-scaler completes when the count is
        at or above the threshold"
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:35``).
        With the counter stopped, the count 0 and both flags read 0
        (``_expiry_quiet``), the counter is enabled with prescaler 0 and
        ``INTR_STATE`` is polled until ``wkup_expired`` sets (bounded; the bound
        FAILs). The counter is then stopped and its count is read until it
        settles (``_settled_count``). A count read while the counter runs is a
        copy of unstated age (``INFO-WDT-COUNT-AGE``: the first read after a stop
        can be several counts behind the stopped count), so a running count
        read is not graded against the threshold. The settled stopped count is
        the count at the stop, which follows the observed set, and the counter
        only counts up from 0 here (``WKUP_COUNT_HI`` reads 0, no wrap), so it
        is at or above the count at the set and must be at or above
        ``WKUP_THOLD``. An expiry that fires further below the threshold than
        the counts between the set and the stop fails here; the point at the
        threshold is graded by ``_chk_wkup_expire_point``.
        """
        chk = "CHK-WKUP-EXPIRE"
        thold = self.cfg_wdt.wkup_thold
        intr_pre, cause_pre = await self._expiry_quiet(chk, thold, 0)
        await self.wdt.write(WKUP_CTRL, WKUP_ENABLE)
        ok, val = await self._poll_bit_set(
            INTR_STATE, INTR_WKUP_LSB, timeout_cycles=300 * self._tick, step=4 * self._tick
        )
        await self._grade(
            ok,
            chk,
            f"WKUP_COUNT>=THOLD never set INTR_STATE.wkup_expired (INTR_STATE=0x{val:08x})",
        )
        await self.wdt.write(WKUP_CTRL, 0)  # stop the counter
        rb_off = await self.wdt.read(WKUP_CTRL)
        await self._grade(
            rb_off == 0,
            chk,
            f"precondition: WKUP_CTRL readback after the stop 0x{rb_off:x} expected 0x0",
        )
        _, stopped = await self._settled_count(chk, WKUP_COUNT_LO)
        stopped_hi = await self.wdt.read(WKUP_COUNT_HI)
        floor = thold
        await self._grade(
            stopped_hi == 0 and stopped >= floor,
            chk,
            f"wkup_expired set with the stopped count HI=0x{stopped_hi:x} LO={stopped}, "
            f"expected HI=0 and LO>={floor} (WKUP_THOLD; INTR_STATE=0x{val:08x})",
        )
        self.logger.info(
            "CHK-WKUP-EXPIRE PASS (set): before the enable wkup_expired=0x%x expected 0x0; "
            "set read wkup_expired=1 (0x%08x); stopped count after the set HI=0x%x LO=%d, "
            "expected HI=0 and LO>=%d (WKUP_THOLD)",
            intr_pre & INTR_WKUP_EXPIRED,
            val,
            stopped_hi,
            stopped,
            floor,
        )

        # CHK-WKUP-CAUSE: WKUP_CAUSE.cause is the wakeup request (registers.md:260),
        # raised on the same expiry as INTR_STATE.wkup_expired (README.md:35-36) and
        # held until software writes 0 (README.md:41). It read 0 before the enable
        # (_expiry_quiet) and must read 1 here, with the stopped count graded at or
        # above the threshold above. To clear it the count is first reset below the
        # threshold, then 0 is written.
        cause = await self.wdt.read(WKUP_CAUSE)
        exp_set = WKUP_CAUSE_BIT
        await self._grade(
            (cause & WKUP_CAUSE_BIT) == exp_set,
            "CHK-WKUP-CAUSE",
            f"WKUP_CAUSE.cause not set after wkup expiry: cause_pre=0x"
            f"{cause_pre & WKUP_CAUSE_BIT:x} cause_set=0x{cause & WKUP_CAUSE_BIT:x} "
            f"expected 0x{exp_set:x} (0x{cause:08x}; stopped count {stopped}, WKUP_THOLD {thold})",
        )
        await self.wdt.write(WKUP_COUNT_HI, 0)  # remove the wakeup condition
        await self.wdt.write(WKUP_COUNT_LO, 0)
        # The COUNT writes are AON-domain too. Read COUNT back below the threshold
        # first, so the cause read below samples the AON state after the condition
        # is gone, not before the write crossed.
        clear_budget = 100 * self._tick
        low, cnt_lo = await self._poll_at_most(
            WKUP_COUNT_LO,
            self.cfg_wdt.wkup_thold - 1,
            timeout_cycles=clear_budget,
            step=4 * self._tick,
        )
        cnt_hi = await self.wdt.read(WKUP_COUNT_HI)
        await self._grade(
            low and cnt_hi == 0,
            "CHK-WKUP-CAUSE",
            f"WKUP_COUNT did not read back below WKUP_THOLD={self.cfg_wdt.wkup_thold} "
            f"after the reset write: count_after_reset HI=0x{cnt_hi:08x} LO=0x{cnt_lo:08x}, "
            f"expected HI=0 and LO<=0x{self.cfg_wdt.wkup_thold - 1:x}",
        )
        # Hold for the same budget the write-0 clear below is given. A level-only
        # cause would drop within it, as the write-0 clear must.
        await ClockCycles(cocotb.top.clk_i, clear_budget)
        # Sticky: dropping the count must leave the cause set, otherwise the write-0
        # below cannot be blamed for the clear.
        cause_held = await self.wdt.read(WKUP_CAUSE)
        exp_held = WKUP_CAUSE_BIT
        await self._grade(
            (cause_held & WKUP_CAUSE_BIT) == exp_held,
            "CHK-WKUP-CAUSE",
            f"WKUP_CAUSE.cause after the COUNT reset: cause_held=0x{cause_held & WKUP_CAUSE_BIT:x} "
            f"expected 0x{exp_held:x} (0x{cause_held:08x}); a cleared cause leaves the "
            f"write-0 clear unattributed",
        )
        # OpenTitan aon_timer WKUP_CAUSE: SW writes 0 to acknowledge/clear the cause.
        await self.wdt.write(WKUP_CAUSE, 0)
        # WKUP_CAUSE is AON-domain (clk_aon=clk_wdt): the clear settles over a few clk_wdt
        # cycles via the register CDC, so poll rather than read back immediately.
        ccleared, cpost = await self._poll_bit_clear(
            WKUP_CAUSE, WKUP_CAUSE_LSB, timeout_cycles=clear_budget, step=4 * self._tick
        )
        await self._grade(
            ccleared,
            "CHK-WKUP-CAUSE",
            f"WKUP_CAUSE.cause not cleared after condition removal + write 0 (0x{cpost:08x})",
        )
        self.logger.info(
            "CHK-WKUP-CAUSE PASS: cause_pre=0x%x expected 0x0; cause_set=0x%x expected 0x%x; "
            "count_after_reset HI=0x%08x LO=0x%08x expected HI=0 and LO<=0x%x; cause_held=0x%x "
            "expected 0x%x; cause_after_write0=0x%x expected 0 (0x%08x)",
            cause_pre & WKUP_CAUSE_BIT,
            cause & WKUP_CAUSE_BIT,
            exp_set,
            cnt_hi,
            cnt_lo,
            self.cfg_wdt.wkup_thold - 1,
            cause_held & WKUP_CAUSE_BIT,
            exp_held,
            cpost & WKUP_CAUSE_BIT,
            cpost,
        )

        # CHK-WKUP-EXPIRE (RW1C): INTR_STATE.wkup_expired is an edge-latched sticky -> W1C clears
        # it (the counter is already reset/disabled, so it cannot re-set). The counter stop,
        # the COUNT reset and the WKUP_CAUSE clear above must leave it set, so it is read
        # as 1 right before the W1C; the W1C is then the only step that can clear it.
        pre_w1c = await self.wdt.read(INTR_STATE)
        exp_pre_w1c = INTR_WKUP_EXPIRED
        await self._grade(
            (pre_w1c & INTR_WKUP_EXPIRED) == exp_pre_w1c,
            "CHK-WKUP-EXPIRE",
            f"precondition (RW1C): wkup_expired before the W1C=0x{pre_w1c & INTR_WKUP_EXPIRED:x} "
            f"expected 0x{exp_pre_w1c:x} (INTR_STATE=0x{pre_w1c:08x}); the counter stop, the "
            f"COUNT reset or the WKUP_CAUSE clear dropped it",
        )
        await self.wdt.write(INTR_STATE, INTR_WKUP_EXPIRED)  # W1C
        post = await self.wdt.read(INTR_STATE)
        await self._grade(
            (post & INTR_WKUP_EXPIRED) == 0,
            "CHK-WKUP-EXPIRE",
            f"INTR_STATE.wkup_expired not cleared by W1C (0x{post:08x})",
        )
        self.logger.info(
            "CHK-WKUP-EXPIRE PASS (RW1C): before the W1C wkup_expired=0x%x expected 0x%x "
            "(0x%08x); W1C cleared wkup_expired -> 0 (0x%08x)",
            pre_w1c & INTR_WKUP_EXPIRED,
            exp_pre_w1c,
            pre_w1c,
            post,
        )

    async def _expire_leg(self, leg: str, thold: int, start: int) -> dict[str, int]:
        """One stopped run of ``_RUN_BASE_TICKS`` from ``start`` under ``thold``; return the reads.

        ``_expiry_quiet`` presets the count and threshold and proves both flags
        0 before the enable. After the stopped run (``_stopped_run``) the
        counter waits ``_EXPIRE_WAIT_TICKS`` clk_wdt ticks, then
        ``INTR_STATE`` and ``WKUP_CAUSE`` are read once.
        """
        chk = "CHK-WKUP-EXPIRE"
        await self._expiry_quiet(chk, thold, start)
        run = await self._stopped_run(chk, WKUP_CTRL, WKUP_ENABLE, WKUP_COUNT_LO, _RUN_BASE_TICKS)
        hi = await self.wdt.read(WKUP_COUNT_HI)
        await ClockCycles(cocotb.top.clk_wdt_i, _EXPIRE_WAIT_TICKS)
        intr = await self.wdt.read(INTR_STATE)
        cause = await self.wdt.read(WKUP_CAUSE)
        self.logger.info(
            "INFO-WDT-COUNT-AGE: %s leg=%s ticks=%d start=%d stopped=%d first_read_after_stop=%d",
            chk,
            leg,
            _RUN_BASE_TICKS,
            start,
            run["count"],
            run["first"],
        )
        return {"count": run["count"], "hi": hi, "intr": intr, "cause": cause}

    async def _wkup_count_at_set(self, out: dict) -> None:
        """Record wkup_count on the first clk_wdt_i edge where the wakeup interrupt reads 1."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_wdt_i)
            await ReadOnly()
            v = self.rd(dut.aon_wkup_probe_o, allow_unknown=True)
            if v >> 32 & 1:
                out["count"] = v & 0xFFFF_FFFF
                return

    async def _chk_wkup_expire_point(self) -> None:
        """CHK-WKUP-EXPIRE (point) and CHK-WKUP-CAUSE (point): the expiry fires at the threshold.

        The expiry fires "each time the pre-scaler completes when the count is
        at or above the threshold"
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:35``),
        and it raises both ``INTR_STATE.wkup_expired`` and the wakeup request
        ``WKUP_CAUSE.cause`` (README.md:35-36, ``doc/registers.md:260``). A
        timer counts only while enabled (``doc/theory_of_operation.md:4``), so
        with prescaler 0 every completion of a stopped run from ``start`` to
        the stopped count C compares a count in ``start`` .. C (the text does
        not say whether the compare sees the count before or after the
        increment of that completion, so both are allowed). The stopped count
        C is exact: it is read until it settles, so the unstated age of a count
        read and the unstated write-to-count latency do not enter the grade.
        Two stopped runs under one threshold T = ``wkup_thold`` +
        ``_RUN_BASE_TICKS``:

        * below: the run starts ``_EXPIRE_GUARD`` + 1 counts under the start
          that would end on T, so C < T is expected; with C < T every compared
          count is below T and both flags must stay 0. The run must advance
          (C > start), so the counter was live.
        * above: the run starts ``_EXPIRE_GUARD`` + 1 counts over that start,
          so C > T is expected; with C >= T + 1 the last completion compared
          C - 1 or C, both at or above T, and both flags must be 1.

        C < T and C > T are preconditions on the check line (the guard leaves
        room for an unstated latency in the run length). Each flag is read once,
        ``_EXPIRE_WAIT_TICKS`` clk_wdt ticks after the stopped count settles: the
        above leg must show the set within that bound, and the below leg is
        read after the same bound. An expiry earlier than the count C of the
        below leg or later than the count C - 1 of the above leg fails. The
        stopped counts are logged as ``INFO-WDT-COUNT-AGE``.
        """
        chk = "CHK-WKUP-EXPIRE"
        thold = self.cfg_wdt.wkup_thold + _RUN_BASE_TICKS
        on_t = thold - _RUN_BASE_TICKS  # the start whose run would end on T
        start_b = on_t - 1 - _EXPIRE_GUARD
        below = await self._expire_leg("below", thold, start_b)
        await self._grade(
            below["hi"] == 0 and start_b < below["count"] < thold,
            chk,
            f"precondition: below leg stopped count HI=0x{below['hi']:x} LO={below['count']}, "
            f"expected HI=0 and {start_b} < LO < {thold} (WKUP_THOLD)",
        )
        exp_below = 0
        b_intr = below["intr"] & INTR_WKUP_EXPIRED
        b_cause = below["cause"] & WKUP_CAUSE_BIT
        await self._grade(
            b_intr == exp_below,
            chk,
            f"below leg: stopped count {below['count']} < WKUP_THOLD {thold}, "
            f"wkup_expired=0x{b_intr:x} expected 0x{exp_below:x} (INTR_STATE=0x{below['intr']:08x})",
        )
        await self._grade(
            b_cause == 0,
            "CHK-WKUP-CAUSE",
            f"below leg: stopped count {below['count']} < WKUP_THOLD {thold}, "
            f"cause=0x{b_cause:x} expected 0x0 (WKUP_CAUSE=0x{below['cause']:08x})",
        )
        start_a = on_t + 1 + _EXPIRE_GUARD
        tap: dict = {}
        sampler = cocotb.start_soon(self._wkup_count_at_set(tap))
        above = await self._expire_leg("above", thold, start_a)
        sampler.cancel()
        # No line states which count the core compares at the completion that
        # sets the expiry: the count on the wakeup tap at that edge is logged.
        self.logger.info(
            "INFO-WKUP-EXPIRE-COUNT thold=%d count_at_set=%s",
            thold,
            tap.get("count", "none"),
        )
        await self._grade(
            above["hi"] == 0 and above["count"] > thold and start_a < thold,
            chk,
            f"precondition: above leg from {start_a} stopped count HI=0x{above['hi']:x} "
            f"LO={above['count']}, expected HI=0 and LO > {thold} (WKUP_THOLD)",
        )
        exp_above = 1
        a_intr = above["intr"] & INTR_WKUP_EXPIRED
        a_cause = above["cause"] & WKUP_CAUSE_BIT
        await self._grade(
            a_intr == exp_above,
            chk,
            f"above leg: stopped count {above['count']} > WKUP_THOLD {thold}, "
            f"wkup_expired=0x{a_intr:x} expected 0x{exp_above:x} (INTR_STATE=0x{above['intr']:08x})",
        )
        await self._grade(
            a_cause == WKUP_CAUSE_BIT,
            "CHK-WKUP-CAUSE",
            f"above leg: stopped count {above['count']} > WKUP_THOLD {thold}, "
            f"cause=0x{a_cause:x} expected 0x{WKUP_CAUSE_BIT:x} (WKUP_CAUSE=0x{above['cause']:08x})",
        )
        self.logger.info(
            "CHK-WKUP-EXPIRE PASS (point): WKUP_THOLD=%d; below leg %d -> %d wkup_expired=0x%x "
            "expected 0x0; above leg %d -> %d wkup_expired=0x%x expected 0x1",
            thold,
            start_b,
            below["count"],
            b_intr,
            start_a,
            above["count"],
            a_intr,
        )
        self.logger.info(
            "CHK-WKUP-CAUSE PASS (point): WKUP_THOLD=%d; below leg stopped at %d cause=0x%x "
            "expected 0x0; above leg stopped at %d cause=0x%x expected 0x1",
            thold,
            below["count"],
            b_cause,
            above["count"],
            a_cause,
        )
        # Leave the wakeup timer stopped at count 0 with both flags clear.
        await self._expiry_quiet(chk, thold, 0)

    async def _chk_intr_test(self) -> None:
        """CHK-INTR-TEST: INTR_TEST.wkup_timer_expired forces INTR_STATE.wkup_expired.

        vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/doc/registers.md:243:
        INTR_TEST.wkup_timer_expired "Write 1 to force wkup_timer_expired
        interrupt"; INTR_STATE.wkup_timer_expired is rw1c (:225). The wakeup
        counter is disabled and zeroed first, so nothing but the INTR_TEST write
        can raise the status bit. W1C then clears it again.
        """
        await self.wdt.write(WKUP_CTRL, 0)  # counter off: the set below is attributable
        await self.wdt.write(WKUP_COUNT_HI, 0)
        await self.wdt.write(WKUP_COUNT_LO, 0)
        await self.wdt.write(INTR_STATE, INTR_WKUP_EXPIRED)  # clear any stale status
        pre = await self.wdt.read(INTR_STATE)
        await self._grade(
            (pre & INTR_WKUP_EXPIRED) == 0,
            "CHK-INTR-TEST",
            f"INTR_STATE.wkup_expired already set before the force "
            f"(0x{pre:08x}); the set below would be unattributed",
        )
        await self.wdt.write(INTR_TEST, INTR_TEST_WKUP_EXPIRED)
        ok, val = await self._poll_bit_set(
            INTR_STATE, INTR_WKUP_LSB, timeout_cycles=100 * self._tick, step=4 * self._tick
        )
        await self._grade(
            ok,
            "CHK-INTR-TEST",
            f"INTR_TEST did not set wkup_expired (INTR_STATE=0x{val:08x})",
        )
        await self.wdt.write(INTR_STATE, INTR_WKUP_EXPIRED)  # W1C
        post = await self.wdt.read(INTR_STATE)
        await self._grade(
            (post & INTR_WKUP_EXPIRED) == 0,
            "CHK-INTR-TEST",
            f"W1C did not clear the forced wkup_expired (0x{post:08x})",
        )
        self.logger.info(
            "CHK-INTR-TEST PASS: INTR_TEST forced INTR_STATE.wkup_expired (0x%08x) with the "
            "wakeup counter off, and W1C cleared it (0x%08x)",
            val,
            post,
        )

    async def _chk_wdog_pet(self) -> None:
        """CHK-WDOG-PET: WDOG_COUNT advances by one per clk_wdt tick, and a write of 0 (pet) resets it.

        "Once the timer is enabled, it increments on every tick of the AON
        clock" (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/README.md:52``),
        and petting is "resetting the count to zero" (README.md:58). Two stopped
        watchdog runs whose lengths differ by ``_PET_WINDOW_TICKS`` ticks differ
        by exactly that many counts (``_run_pair``, which states the tolerance with a
        random synchronizer delay armed). The watchdog then runs
        again from the stopped count of the longer run and is petted. The pet
        write lands in the AON domain after its issue and before the read that
        follows completes (a read back "will guarantee the completion of all
        previous writes", ``doc/theory_of_operation.md:26-28``), so the count
        that read returns is at most the clk_wdt edges from the issue of the pet
        to the response of the read, and that bound is below the stopped count.
        """
        # REGWEN is 1 at reset (unlocked); set high thresholds so no bark/bite fires.
        await self.wdt.write(WDOG_BARK_THOLD, 0x00FF_FFFF)
        await self.wdt.write(WDOG_BITE_THOLD, 0x00FF_FFFF)
        adv, exp, tol, frag = await self._run_pair(
            "CHK-WDOG-PET", WDOG_CTRL, WDOG_ENABLE, (WDOG_COUNT,), _PET_WINDOW_TICKS, 1
        )
        await self._grade(
            abs(adv - exp) <= tol,
            "CHK-WDOG-PET",
            f"WDOG_COUNT advanced {adv} over {_PET_WINDOW_TICKS} more ticks, expected "
            f"{exp} ({frag})",
        )
        count1 = await self.wdt.read(WDOG_COUNT)  # the stopped count of the longer run
        await self.wdt.write(WDOG_CTRL, WDOG_ENABLE)
        rb_on = await self.wdt.read(WDOG_CTRL)
        await self._grade(
            rb_on == WDOG_ENABLE,
            "CHK-WDOG-PET",
            f"precondition: WDOG_CTRL readback 0x{rb_on:x} expected 0x{WDOG_ENABLE:x}",
        )
        await ClockCycles(cocotb.top.clk_wdt_i, _RUN_BASE_TICKS)
        period = round(self.cfg.wdt_clk_period_ns * 1000)
        t_pet = int(get_sim_time("ps"))
        await self.wdt.write(WDOG_COUNT, 0)  # pet
        count2, _, t_rd = await self._timed_read(WDOG_COUNT)
        pet_hi = -(-(t_rd - t_pet) // period)
        await self._grade(
            count2 <= pet_hi and pet_hi < count1,
            "CHK-WDOG-PET",
            f"WDOG_COUNT after the pet is {count2}, expected 0..{pet_hi} (clk_wdt edges "
            f"from the pet issue to the read response); pre-pet count at least {count1}",
        )
        self.logger.info(
            "CHK-WDOG-PET PASS: WDOG_COUNT advanced %d over %d more ticks, expected %d "
            "(%s); after the pet it reads %d, expected 0..%d",
            adv,
            _PET_WINDOW_TICKS,
            exp,
            frag,
            count2,
            pet_hi,
        )

    async def _chk_regwen_lock_and_nonvac(self) -> None:
        """CHK-NONVAC + CHK-REGWEN-LOCK on WDOG_BARK_THOLD and WDOG_BITE_THOLD.

        Spec: aon_timer.hjson:247 "Once cleared, the watchdog configuration will
        be locked until the next reset.", with ``regwen: "WDOG_REGWEN"`` on
        WDOG_BARK_THOLD (:274) and WDOG_BITE_THOLD (:287).

        CHK-NONVAC: with WDOG_REGWEN still 1, a write of a value other than the
        register's current value lands on each threshold, so the same write path
        is live. CHK-REGWEN-LOCK: after WDOG_REGWEN is written 0 and reads 0, a
        write of another value to each threshold is ignored: the readback is the
        whole pre-lock value. The graded window of this leaf opens only around
        the two locked writes and their readbacks; the readback compare of each
        threshold is the compare of its ``cp_lock_scope`` bin.
        """
        chk_nv = "CHK-NONVAC"
        bark_pre = self.cfg_wdt.bark_prelock
        bite_pre = self.lock_draws.bite_prelock
        bark_entry = await self.wdt.read(WDOG_BARK_THOLD)
        bite_entry = await self.wdt.read(WDOG_BITE_THOLD)
        await self._grade(
            bark_pre != (bark_entry & _BARK_MASK) and bite_pre != (bite_entry & _BITE_MASK),
            chk_nv,
            f"CTRL-MISSING pre-lock values equal the entry values (bark 0x{bark_entry:08x} "
            f"vs 0x{bark_pre:08x}, bite 0x{bite_entry:08x} vs 0x{bite_pre:08x}); a write "
            f"that does not land would still read back",
        )
        await self.wdt.write(WDOG_BARK_THOLD, bark_pre)
        bark_rb = await self.wdt.read(WDOG_BARK_THOLD)
        await self._grade(
            bark_rb == bark_pre,
            chk_nv,
            f"reg=WDOG_BARK_THOLD pre-lock write did not land: entry=0x{bark_entry:08x} "
            f"wrote=0x{bark_pre:08x} read=0x{bark_rb:08x}",
        )
        await self.wdt.write(WDOG_BITE_THOLD, bite_pre)
        bite_rb = await self.wdt.read(WDOG_BITE_THOLD)
        await self._grade(
            bite_rb == bite_pre,
            chk_nv,
            f"reg=WDOG_BITE_THOLD pre-lock write did not land: entry=0x{bite_entry:08x} "
            f"wrote=0x{bite_pre:08x} read=0x{bite_rb:08x}",
        )
        self.logger.info(
            "CHK-NONVAC PASS: pre-lock writes landed: WDOG_BARK_THOLD 0x%08x -> 0x%08x "
            "(wrote 0x%08x), WDOG_BITE_THOLD 0x%08x -> 0x%08x (wrote 0x%08x)",
            bark_entry,
            bark_rb,
            bark_pre,
            bite_entry,
            bite_rb,
            bite_pre,
        )

        # WDOG_REGWEN.regwen resets to 1 (aon_timer.hjson:248) and nothing above
        # writes it, so it reads 1 before the lock write; the write of 0 is then the
        # only step that can clear it.
        regwen_pre = await self.wdt.read(WDOG_REGWEN)
        await self._grade(
            (regwen_pre & _REGWEN_MASK) == _REGWEN_MASK,
            "CHK-REGWEN-LOCK",
            f"precondition: WDOG_REGWEN.regwen before the lock write=0x"
            f"{regwen_pre & _REGWEN_MASK:x} expected 0x{_REGWEN_MASK:x} (read 0x{regwen_pre:08x})",
        )
        # Lock the WDOG config (writing 0 to WDOG_REGWEN latches the lock).
        await self.wdt.write(WDOG_REGWEN, 0)
        regwen = await self.wdt.read(WDOG_REGWEN)
        await self._grade(
            (regwen & _REGWEN_MASK) == 0,
            "CHK-REGWEN-LOCK",
            f"WDOG_REGWEN.regwen did not clear on a write of 0 (read 0x{regwen:08x})",
        )

        # CHK-REGWEN-LOCK: a write of a value other than the pre-lock value is
        # ignored on each threshold; the readback is the whole pre-lock value.
        chk = "CHK-REGWEN-LOCK"
        bark_try = self.cfg_wdt.bark_postlock
        bite_try = self.lock_draws.bite_postlock
        await self._grade(
            bark_try != bark_pre and bite_try != bite_pre,
            chk,
            f"CTRL-MISSING locked-write values equal the pre-lock values (bark 0x{bark_try:08x}, "
            f"bite 0x{bite_try:08x}); an ignored write could not be told from a landed one",
        )
        # The window opens one clk_i edge before the first locked write, so the
        # write and its readback both sample with it open.
        await ClockCycles(cocotb.top.clk_i, 1)
        open_graded_window(TEST, self.logger)
        try:
            await ClockCycles(cocotb.top.clk_i, 1)
            resp = await self.wdt.write_tolerant(WDOG_BARK_THOLD, bark_try)
            bark_post = await self.wdt.read(WDOG_BARK_THOLD)
            await self._grade(
                bark_post == bark_pre,
                chk,
                f"reg=WDOG_BARK_THOLD changed under the lock: pre=0x{bark_pre:08x} "
                f"wrote=0x{bark_try:08x} read=0x{bark_post:08x} resp={resp}",
            )
            resp_bite = await self.wdt.write_tolerant(WDOG_BITE_THOLD, bite_try)
            bite_post = await self.wdt.read(WDOG_BITE_THOLD)
            await self._grade(
                bite_post == bite_pre,
                chk,
                f"reg=WDOG_BITE_THOLD changed under the lock: pre=0x{bite_pre:08x} "
                f"wrote=0x{bite_try:08x} read=0x{bite_post:08x} resp={resp_bite}",
            )
            # Two more clk_i edges with the window open, so the close cannot race
            # the sampler at the last readback.
            await ClockCycles(cocotb.top.clk_i, 2)
        finally:
            await NextTimeStep()
            close_graded_window(self.logger)
        self.logger.info(
            "CHK-REGWEN-LOCK PASS: WDOG_REGWEN.regwen before the lock write=0x%x expected 0x%x, "
            "after=0x%08x; locked writes answered on the bus and "
            "ignored: WDOG_BARK_THOLD wrote 0x%08x read 0x%08x (pre-lock 0x%08x), "
            "WDOG_BITE_THOLD wrote 0x%08x read 0x%08x (pre-lock 0x%08x)",
            regwen_pre & _REGWEN_MASK,
            _REGWEN_MASK,
            regwen,
            bark_try,
            bark_post,
            bark_pre,
            bite_try,
            bite_post,
            bite_pre,
        )
        self.logger.info(
            "INFO-WDT-LOCK-RESP: locked-write response WDOG_BARK_THOLD=%d WDOG_BITE_THOLD=%d; "
            "the specification states no response code, not graded",
            resp,
            resp_bite,
        )

        # CHK-REGWEN-SCOPE: the lock covers WDOG_CTRL / WDOG_BARK_THOLD /
        # WDOG_BITE_THOLD only. The scope is read from the OpenTitan register
        # description (aon_timer.hjson, the source aon_timer_reg_top.sv is
        # generated from) via aon_timer_regwen_gates, not from the generated RTL,
        # so a hand-edited src_regwen_i disagrees with this check instead of
        # defining it. The WKUP configuration and WDOG_COUNT must therefore still
        # accept writes while the watchdog thresholds are locked -- a lock wired to
        # the whole block would freeze the wakeup timer and the pet path with it.
        gated = aon_timer_regwen_gates("WDOG_REGWEN")
        await self._grade(
            gated == {"WDOG_CTRL", "WDOG_BARK_THOLD", "WDOG_BITE_THOLD"},
            "CHK-REGWEN-SCOPE",
            f"aon_timer.hjson gates {sorted(gated)} behind "
            "WDOG_REGWEN, expected WDOG_CTRL, WDOG_BARK_THOLD and WDOG_BITE_THOLD; "
            "this check probes WKUP_THOLD_LO and WDOG_COUNT as ungated",
        )
        for ungated in ("WKUP_THOLD_LO", "WDOG_COUNT"):
            await self._grade(
                ungated not in gated,
                "CHK-REGWEN-SCOPE",
                f"{ungated} is gated by WDOG_REGWEN in "
                "aon_timer.hjson, so probing it as still-writable is wrong",
            )
        thold_val = self.cfg_wdt.postlock_wkup_thold
        await self.wdt.write(WKUP_THOLD_LO, thold_val)
        thold_rb = await self.wdt.read(WKUP_THOLD_LO)
        await self._grade(
            thold_rb == thold_val,
            "CHK-REGWEN-SCOPE",
            f"WKUP_THOLD_LO write blocked by the WDOG lock (0x{thold_rb:08x} != 0x{thold_val:08x})",
        )
        # WDOG_COUNT is a FREE-RUNNING counter and WDOG_CTRL is enabled from the
        # pet check -- WDOG_CTRL is itself REGWEN-locked, so it cannot be turned
        # off here. That rules out proving the write by RAISING the counter: it
        # reaches any small target on its own, so a write the lock wrongly blocked
        # would still be seen to "land", and a target near the seeded bark
        # threshold trips a bark instead.
        #
        # Prove the write by LOWERING the counter, which free running can never
        # do. Let it climb past a literal floor first -- the non-vacuity anchor,
        # which does not move with any seeded value -- then write zero and require
        # the readback to fall below the value held just before the write. A
        # blocked write leaves the counter at or above that value, still climbing.
        ran, pre_val = await self._poll_at_least(
            WDOG_COUNT,
            _COUNT_RUN_FLOOR,
            timeout_cycles=400 * self._tick,
            step=4 * self._tick,
        )
        await self._grade(
            ran,
            "CHK-REGWEN-SCOPE",
            f"WDOG_COUNT never reached {_COUNT_RUN_FLOOR} with the "
            f"watchdog enabled (read 0x{pre_val:08x}) -- the counter is not running, so "
            f"the write test below would be vacuous",
        )
        await self.wdt.write(WDOG_COUNT, 0)
        landed, count_rb = await self._poll_at_most(
            WDOG_COUNT, pre_val - 1, timeout_cycles=40 * self._tick, step=4 * self._tick
        )
        await self._grade(
            landed,
            "CHK-REGWEN-SCOPE",
            f"WDOG_COUNT write blocked by the WDOG lock -- the counter "
            f"never fell below the 0x{pre_val:08x} it held before the write "
            f"(read 0x{count_rb:08x})",
        )
        await self.wdt.write(WDOG_COUNT, 0)  # pet again: leave the watchdog far from bark
        self.logger.info(
            "CHK-REGWEN-SCOPE PASS: with WDOG_REGWEN=0, WKUP_THOLD_LO took 0x%08x and "
            "WDOG_COUNT fell from 0x%08x to 0x%08x on a write the lock did not block "
            "(the other registers under the lock: sep_timer_clock_contract_test "
            "CHK-REGWEN-LOCK-SCOPE)",
            thold_rb,
            pre_val,
            count_rb,
        )

    async def _sample(self, *sigs) -> list[int]:
        """``sigs`` in the read-only phase of the next clk_i edge; returns after that phase."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        vals = [self.rd(s) for s in sigs]
        await NextTimeStep()
        return vals

    async def _wdt_rst_pulse(self, tag: str) -> dict[str, int | None]:
        """Pulse ``wdt_rst_ni_i`` low and wait for the aon_timer to leave reset.

        The watchdog reset "resets the watchdog timer and its registers"
        (``hw/sys/sep/doc/clk_rst.adoc:62``; ``hw/sys/sep/doc/watchdog.adoc:23``),
        so ``WDOG_REGWEN`` reads 1 again after it. The pulse holds at least
        ``_PULSE_CYCLES`` clk_i cycles and until ``wdt_timer_rst_req_o`` reads 0,
        for at most ``_BITE_FALL_WDT`` clk_wdt periods ("Holds until `wdt_rst_ni`
        resets the watchdog", ``hw/sys/sep/doc/port_table.adoc:26``). Controls:
        ``sep_cpu_reset_n_o`` reads 0 in the pulse (``clk_rst.adoc:60``),
        ``wdt_timer_rst_req_o`` reads 0 after it (``port_table.adoc:26``;
        ``hw/sys/sep/doc/reset_controller.adoc:58-60``) and ``WDOG_REGWEN`` reads 1
        after it (CTRL-MISSING otherwise). Returns the
        bite request before the pulse, the clk_i edge of the pulse where it read 0
        (None if it did not) and its level after the release.
        """
        dut = cocotb.top
        period = round(self.cfg.wdt_clk_period_ns * 1000)
        (req_before,) = await self._sample(dut.wdt_timer_rst_req_o)
        await RisingEdge(dut.clk_i)
        dut.wdt_rst_ni_i.value = 0
        t0 = int(get_sim_time("ps"))
        n = 0
        cpu_low = 0
        req_fall = None
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            n += 1
            cpu_low |= int(not self.rd(dut.sep_cpu_reset_n_o))
            if req_fall is None and not self.rd(dut.wdt_timer_rst_req_o):
                req_fall = n
            wdt_periods = (int(get_sim_time("ps")) - t0) // period
            if n >= _PULSE_CYCLES and (req_fall is not None or wdt_periods >= _BITE_FALL_WDT):
                break
        await RisingEdge(dut.clk_i)
        dut.wdt_rst_ni_i.value = 1
        for _ in range(_RESET_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.sep_cpu_reset_n_o):
                break
        cpu_up = self.rd(dut.sep_cpu_reset_n_o)
        await NextTimeStep()
        (req_after,) = await self._sample(dut.wdt_timer_rst_req_o)
        ok, regwen = await self._poll_bit_set(
            WDOG_REGWEN, _REGWEN_LSB, timeout_cycles=100 * self._tick, step=4 * self._tick
        )
        line = (
            f"tag={tag} req_before={req_before} pulse_clk_i={n} cpu_reset_low={cpu_low} "
            f"req_fall_clk_i={req_fall} req_after_release={req_after} cpu_reset_up={cpu_up} "
            f"regwen_after=0x{regwen & _REGWEN_MASK:x}"
        )
        if not (
            cpu_low and cpu_up and not req_after and ok and regwen & _REGWEN_MASK == _REGWEN_MASK
        ):
            await self._grade(False, "CTRL-MISSING WDT-RST-PULSE", line)
        self.logger.info("INFO-WDT-RST-PULSE: %s", line)
        return {"req_before": req_before, "req_fall": req_fall, "req_after": req_after}

    async def _info_count_wrap(self) -> None:
        """INFO-WDT-COUNT-WRAP: the watchdog count, status and bite request past 0xFFFF_FFFF.

        The watchdog timer is 32 bits wide
        (``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer/doc/theory_of_operation.md:21``),
        and no line states what the count does after 0xFFFF_FFFF. Both thresholds
        sit below the wrap, so the count passes the bark threshold, then the bite
        threshold (``README.md:55-56``), then the wrap. With the watchdog stopped,
        ``WDOG_BARK_THOLD`` = 0xFFFF_FFFF - j, ``WDOG_BITE_THOLD`` = 0xFFFF_FFFF - i
        and ``WDOG_COUNT`` = 0xFFFF_FFFF - k are written and read back, and the
        bark status and the bite request read 0. The watchdog is enabled and read
        back, and after k + ``_WRAP_PAST`` clk_wdt ticks the leaf logs
        ``WDOG_COUNT``, ``INTR_STATE``, the bite request and the bark line (tap
        ``wdt_bark_probe_o``). It then logs the clear sequence: the watchdog
        disabled, a write of 1 to the bark bit, ``INTR_STATE`` and the request,
        and the request after a ``wdt_rst_ni_i`` pulse. Nothing here is graded;
        a setup read that differs fails the leaf as a precondition.
        """
        tag = "INFO-WDT-COUNT-WRAP"
        dut = cocotb.top
        d = self.tail
        bark = _COUNT_MAX - d.wrap_j
        bite = _COUNT_MAX - d.wrap_i
        pre = _COUNT_MAX - d.wrap_k
        period = round(self.cfg.wdt_clk_period_ns * 1000)
        await self.wdt.write(WDOG_CTRL, 0)
        await self.wdt.write(WDOG_BARK_THOLD, bark)
        await self.wdt.write(WDOG_BITE_THOLD, bite)
        await self.wdt.write(WDOG_COUNT, pre)
        await self.wdt.write(INTR_STATE, INTR_WDOG_BARK)
        exp = [0, bark, bite, pre]
        regs = (WDOG_CTRL, WDOG_BARK_THOLD, WDOG_BITE_THOLD, WDOG_COUNT)
        rb = [await self.wdt.read(r) for r in regs]
        intr = await self.wdt.read(INTR_STATE)
        req0, line0 = await self._sample(dut.wdt_timer_rst_req_o, dut.wdt_bark_probe_o)
        await self._grade(
            rb == exp and not intr & INTR_WDOG_BARK and not req0 and not line0,
            tag,
            f"precondition: WDOG_CTRL/BARK/BITE/COUNT read {[hex(v) for v in rb]} expected "
            f"{[hex(v) for v in exp]}, INTR_STATE=0x{intr:08x} rst_req={req0} bark_line={line0}, "
            f"expected bark 0, rst_req 0 and bark_line 0",
        )
        await self.wdt.write(WDOG_CTRL, WDOG_ENABLE)
        rb_on = await self.wdt.read(WDOG_CTRL)
        t_on = int(get_sim_time("ps"))
        await self._grade(
            rb_on == WDOG_ENABLE,
            tag,
            f"precondition: WDOG_CTRL readback 0x{rb_on:x} expected 0x{WDOG_ENABLE:x}",
        )
        await ClockCycles(dut.clk_wdt_i, d.wrap_k + _WRAP_PAST)
        count, _, t_rd = await self._timed_read(WDOG_COUNT)
        intr = await self.wdt.read(INTR_STATE)
        req, line = await self._sample(dut.wdt_timer_rst_req_o, dut.wdt_bark_probe_o)
        self.logger.info(
            "%s: phase=past_wrap preload=0x%08x k=%d bark_thold=0x%08x bite_thold=0x%08x "
            "clk_wdt_edges_enable_to_count_read=%d wdog_count=0x%08x intr_state=0x%08x "
            "rst_req=%d bark_line=%d",
            tag,
            pre,
            d.wrap_k,
            bark,
            bite,
            (t_rd - t_on) // period,
            count,
            intr,
            req,
            line,
        )
        await self.wdt.write(WDOG_CTRL, 0)
        rb_off = await self.wdt.read(WDOG_CTRL)
        await self.wdt.write(INTR_STATE, INTR_WDOG_BARK)
        intr_clr = await self.wdt.read(INTR_STATE)
        req_clr, line_clr = await self._sample(dut.wdt_timer_rst_req_o, dut.wdt_bark_probe_o)
        pulse = await self._wdt_rst_pulse("after_wrap")
        self.logger.info(
            "%s: phase=clear wdog_ctrl_after_disable=0x%x intr_state_after_w1c=0x%08x "
            "rst_req_after_w1c=%d bark_line_after_w1c=%d rst_req_before_pulse=%d "
            "rst_req_fall_clk_i=%s rst_req_after_pulse=%d",
            tag,
            rb_off,
            intr_clr,
            req_clr,
            line_clr,
            pulse["req_before"],
            pulse["req_fall"],
            pulse["req_after"],
        )
        # The count passed WDOG_BITE_THOLD before the wrap, and a bite "on every AON
        # clock tick when the count is at least WDOG_BITE_THOLD" (README.md:56) holds
        # the request until wdt_rst_ni (port_table.adoc:26). This is the positive
        # control of the no-bite clause of CHK-WDT-COMBO, which reads the same output.
        await self._grade(
            pulse["req_before"] == 1,
            "CTRL-WDT-BITE-REACH",
            f"wdt_timer_rst_req_o={pulse['req_before']} before the watchdog reset pulse "
            f"after the count passed WDOG_BITE_THOLD=0x{bite:08x}, expected 1",
        )
        self.logger.info(
            "CTRL-WDT-BITE-REACH: wdt_timer_rst_req_o=1 after the count passed "
            "WDOG_BITE_THOLD=0x%08x",
            bite,
        )

    async def _chk_combo(self) -> None:
        """CHK-WDT-COMBO: the wakeup timer, bark, bite threshold and a pet in one window.

        Spec: the wakeup expiry comes "each time the pre-scaler completes when the
        count is at or above the threshold" (``README.md:35``); the watchdog
        "increments on every tick of the AON clock" (``README.md:52``) with a bark
        and a bite "when the count is at least" each threshold (``README.md:55-56``);
        a pet is "resetting the count to zero" (``README.md:57-58``;
        ``doc/programmers_guide.md:13``); WDOG_REGWEN locks the watchdog
        configuration (``data/aon_timer.hjson:247``), and ``WDOG_COUNT`` carries no
        ``regwen`` (``data/aon_timer.hjson:295-308``).

        With both timers stopped at count 0, ``WKUP_THOLD`` = Tw (prescaler 0),
        ``WDOG_BARK_THOLD`` = Tb and ``WDOG_BITE_THOLD`` = Tb + G (all read back),
        the wakeup timer and then the watchdog are enabled, and passes of an
        ``INTR_STATE`` read, a ``WDOG_COUNT`` read and a ``WKUP_COUNT_LO`` read run
        until both status bits read 1. Per status bit, a status of 1 comes with a
        count read at or above its threshold - A, and the count read of the pass
        before the first status of 1 is below the threshold + A + D_pass (D_pass:
        the largest step of that count between passes). With the drawn lock,
        ``WDOG_REGWEN`` is written 0 and reads 0, and a write of another value to
        ``WDOG_BITE_THOLD`` leaves it at Tb + G. The pet (``WDOG_COUNT`` = 0)
        follows: the next count read is at most the clk_wdt edges from the pet
        issue to that read's response, and that bound is below the count read
        before the pet. The watchdog then runs G + 2A more ticks, and
        ``wdt_timer_rst_req_o`` reads 0 on every clk_i edge from the enable to the
        end. Controls (CTRL-MISSING otherwise): at least one pass before each
        first status of 1, the count before the pet below Tb + G - ``_PET_MARGIN``,
        the clk_wdt edges of the window at least Tb + G + A (an unpetted count
        would bite), the last count read below Tb + G - A (one tick less with
        a random synchronizer delay armed: the copy can be that much older),
        and both enables read back at the end.
        """
        chk = "CHK-WDT-COMBO"
        dut = cocotb.top
        d = self.tail
        a = _COUNT_ALLOW
        age = a + cdc_extra_cycles()  # the oldest count copy, in clk_wdt ticks
        tw, tb, bite = d.tw, d.tb, d.tb + d.g
        period = round(self.cfg.wdt_clk_period_ns * 1000)
        both = INTR_WDOG_BARK | INTR_WKUP_EXPIRED
        setup = (
            (WKUP_CTRL, 0),
            (WKUP_COUNT_HI, 0),
            (WKUP_COUNT_LO, 0),
            (WKUP_THOLD_HI, 0),
            (WKUP_THOLD_LO, tw),
            (WDOG_CTRL, 0),
            (WDOG_COUNT, 0),
            (WDOG_BARK_THOLD, tb),
            (WDOG_BITE_THOLD, bite),
        )
        for reg, val in setup:
            await self.wdt.write(reg, val)
        await self.wdt.write(INTR_STATE, both)
        await self.wdt.write(WKUP_CAUSE, 0)
        rb = [await self.wdt.read(reg) for reg, _ in setup]
        intr = await self.wdt.read(INTR_STATE)
        cause = await self.wdt.read(WKUP_CAUSE)
        regwen = await self.wdt.read(WDOG_REGWEN)
        (req0,) = await self._sample(dut.wdt_timer_rst_req_o)
        exp = [v for _, v in setup]
        await self._grade(
            rb == exp
            and not intr & both
            and not cause & WKUP_CAUSE_BIT
            and regwen & _REGWEN_MASK == _REGWEN_MASK
            and not req0,
            chk,
            f"precondition: setup read {[hex(v) for v in rb]} expected "
            f"{[hex(v) for v in exp]}, INTR_STATE=0x{intr:08x} "
            f"WKUP_CAUSE=0x{cause:x} WDOG_REGWEN=0x{regwen:x} rst_req={req0}, expected status 0, "
            "cause 0, regwen 1 and rst_req 0",
        )

        mon = {"n": 0, "high": 0}
        stop = {"v": False}

        async def _req_watch() -> None:
            while not stop["v"]:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                mon["n"] += 1
                mon["high"] += self.rd(dut.wdt_timer_rst_req_o)

        watch = cocotb.start_soon(_req_watch())
        t_en = int(get_sim_time("ps"))
        await self.wdt.write(WKUP_CTRL, WKUP_ENABLE)
        await self.wdt.write(WDOG_CTRL, WDOG_ENABLE)
        passes = []
        limit_ps = (bite - _PET_MARGIN) * period
        while True:
            t_st = int(get_sim_time("ps"))
            st = await self.wdt.read(INTR_STATE)
            wc, _, t_wc = await self._timed_read(WDOG_COUNT)
            kc, _, t_kc = await self._timed_read(WKUP_COUNT_LO)
            # clk_wdt edges from the status read issue to each count read response: the
            # count can advance by this much after the status is sampled.
            passes.append((st, wc, kc, -(-(t_wc - t_st) // period), -(-(t_kc - t_st) // period)))
            if st & both == both:
                break
            await self._grade(
                int(get_sim_time("ps")) - t_en < limit_ps,
                chk,
                f"both status bits not set within {bite - _PET_MARGIN} clk_wdt periods of "
                f"the enable: last INTR_STATE=0x{st:08x} WDOG_COUNT={wc} WKUP_COUNT_LO={kc} "
                f"(Tw={tw} Tb={tb})",
            )

        grades = {}
        for name, bit, idx, thr in (
            ("wkup", INTR_WKUP_EXPIRED, 2, tw),
            ("bark", INTR_WDOG_BARK, 1, tb),
        ):
            counts = [p[idx] for p in passes]
            d_pass = max([y - x for x, y in zip(counts, counts[1:])] or [0])
            lag = max(p[idx + 2] for p in passes)
            k = next(i for i, p in enumerate(passes) if p[0] & bit)
            early = [(i, p[idx]) for i, p in enumerate(passes) if p[0] & bit and p[idx] < thr - a]
            before = passes[k - 1][idx] if k else None
            grades[name] = (k, passes[k][idx], before, d_pass, lag)
            frag = (
                f"{name}: thold={thr} status_pass={k} count_at_status={passes[k][idx]} "
                f"count_before={before} early={early} allowance={a} d_pass={d_pass} "
                f"read_lag={lag} early_tolerance={a + lag}"
            )
            if k < 1:
                await self._grade(
                    False, chk, f"CTRL-MISSING no pass before the first status: {frag}"
                )
            await self._grade(not early, chk, f"status early: {frag}")
            await self._grade(before < thr + a + d_pass, chk, f"status late: {frag}")

        lock_txt = "regwen_lock=0"
        if d.combo_lock:
            await self.wdt.write(WDOG_REGWEN, 0)
            rw = await self.wdt.read(WDOG_REGWEN)
            await self._grade(
                rw & _REGWEN_MASK == 0,
                chk,
                f"CTRL-MISSING WDOG_REGWEN read 0x{rw:x} after the lock write, expected 0",
            )
            resp = await self.wdt.write_tolerant(WDOG_BITE_THOLD, d.bite_try)
            bite_rd = await self.wdt.read(WDOG_BITE_THOLD)
            await self._grade(
                bite_rd == bite,
                chk,
                f"WDOG_BITE_THOLD changed under the lock: wrote 0x{d.bite_try:x} read "
                f"0x{bite_rd:x}, expected 0x{bite:x} (resp={resp})",
            )
            lock_txt = (
                f"regwen_lock=1 regwen=0x{rw & _REGWEN_MASK:x} bite_try=0x{d.bite_try:x} "
                f"bite_read=0x{bite_rd:x} resp={resp}"
            )

        c_pre = await self.wdt.read(WDOG_COUNT)
        await self._grade(
            c_pre < bite - _PET_MARGIN,
            chk,
            f"CTRL-MISSING count before the pet {c_pre} not below Tb + G - {_PET_MARGIN} = "
            f"{bite - _PET_MARGIN}",
        )
        t_pet = int(get_sim_time("ps"))
        await self.wdt.write(WDOG_COUNT, 0)
        c_pet, _, t_rd = await self._timed_read(WDOG_COUNT)
        pet_hi = -(-(t_rd - t_pet) // period)
        await self._grade(
            c_pet <= pet_hi < c_pre,
            chk,
            f"pet: WDOG_COUNT after the pet {c_pet}, expected 0..{pet_hi} (clk_wdt edges from "
            f"the pet issue to the read response) with the bound below the count before the "
            f"pet {c_pre} ({lock_txt})",
        )
        await ClockCycles(dut.clk_wdt_i, d.g + 2 * a)
        c_end = await self.wdt.read(WDOG_COUNT)
        edges = (int(get_sim_time("ps")) - t_en) // period
        ctl = [await self.wdt.read(r) for r in (WKUP_CTRL, WDOG_CTRL)]
        stop["v"] = True
        await watch
        await NextTimeStep()
        ctrl_txt = (
            f"window_clk_wdt_edges={edges} need>={bite + a} count_end={c_end} "
            f"need<{bite - age} wkup_ctrl=0x{ctl[0]:x} wdog_ctrl=0x{ctl[1]:x}"
        )
        await self._grade(
            edges >= bite + a and c_end < bite - age and ctl == [WKUP_ENABLE, WDOG_ENABLE],
            chk,
            f"CTRL-MISSING window: {ctrl_txt}",
        )
        await self._grade(
            mon["high"] == 0 and mon["n"] > 0,
            chk,
            f"wdt_timer_rst_req_o high on {mon['high']} of {mon['n']} clk_i edges before the "
            f"bite threshold {bite} ({ctrl_txt})",
        )
        (wk_k, wk_c, wk_b, wk_d, wk_l), (bk_k, bk_c, bk_b, bk_d, bk_l) = (
            grades["wkup"],
            grades["bark"],
        )
        self.logger.info(
            "CHK-WDT-COMBO PASS: %s tw=%d tb=%d bite_thold=%d allowance=%d; wkup status_pass=%d "
            "count_at_status=%d count_before=%d d_pass=%d early_tolerance=%d; bark status_pass=%d "
            "count_at_status=%d count_before=%d d_pass=%d early_tolerance=%d; pet count_before=%d count_after=%d bound=%d; %s "
            "rst_req_high=0 rst_req_samples=%d",
            lock_txt,
            tw,
            tb,
            bite,
            a,
            wk_k,
            wk_c,
            wk_b,
            wk_d,
            a + wk_l,
            bk_k,
            bk_c,
            bk_b,
            bk_d,
            a + bk_l,
            c_pre,
            c_pet,
            pet_hi,
            ctrl_txt,
            mon["n"],
        )
        await self.wdt.write(WDOG_COUNT, 0)
        await self._wdt_rst_pulse("after_combo")

    async def _pbe_access(self, op: SepAxiOp, data: int = 0, *, nbytes: int = 4) -> int:
        """One PERIPH_BUS_ERR_STATUS read or PERIPH_BUS_ERR_CLEAR write; OKAY required."""
        addr = PERIPH_STATUS_ADDR if op is SepAxiOp.READ else PERIPH_CLEAR_ADDR
        seq = SepAxiAccessSeq("wdt_pbe", op=op, addr=addr, wdata=data, length=nbytes)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"PERIPH_BUS_ERR access 0x{addr:08x} not OKAY")
        return seq.rdata & 0xFFFF_FFFF

    async def _chk_alert_integ(self) -> None:
        """CHK-WDT-ALERT-INTEG and CHK-WDT-ALERT-INTEG-NOLATCH: a broken alert pair.

        The bench forces the pair at the input of the watchdog alert receiver to a
        drawn 2'b00 or 2'b11 for a drawn 1 to 4 clocks (WDT alert sender inject,
        ``docs/SEP_TB_ARCH.adoc``). "Their alert pulses and integrity failures are
        ORed into ``wdt_alert_o``, which drives PIC source 13"
        (``hw/sys/sep/doc/watchdog.adoc:23``; ``hw/sys/sep/doc/interrupts.adoc:97-99``),
        so ``wdt_alert`` and vector bit 12 read 1 on every forced clock and 0 once the
        pair is legal again. A ``PERIPH_BUS_ERR_STATUS`` bit latches only on a TL-UL
        error response of its block, and only the spi bit also latches an alert
        (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:407-416``), so the wdt
        bit reads 0 after the inject. Runs last, after the final watchdog reset.
        """
        dut = cocotb.top
        neg = cocotb.plusargs.get(_NEG_WDT_INTEG, "")
        rng = SepSeededRng(self.cfg_wdt.seed ^ _INTEG_SALT)
        value = rng.choice((0b00, 0b11))
        width = rng.randrange(_INTEG_WIDTH[0], _INTEG_WIDTH[1] + 1)
        value = {"legal": _PAIR_IDLE, "alert": _PAIR_ALERT}.get(neg, value)
        if neg == "alert":
            width = max(width, 2)
        self.logger.info(
            "INFO-DRAW alert_integ: value=0b%s width=%d neg=%s",
            format(value, "02b"),
            width,
            neg or "none",
        )
        irq_mask = 1 << _WDT_ALERT_IRQ

        def taps() -> tuple[int, int, int, int]:
            vec = self.rd(dut.sep_internal_interrupts_probe_o, irq_mask)
            return (
                self.rd(dut.wdt_alert_rx_probe_o),
                self.rd(dut.wdt_alert_rx_terms_o),
                self.rd(dut.wdt_alert_probe_o),
                int(bool(vec)),
            )

        dut.wdt_alert_integ_inject_i.value = 0
        await self._pbe_access(SepAxiOp.WRITE, _PBE_WDT_CLR)
        pbe_pre = await self._pbe_access(SepAxiOp.READ)
        run, n, last = 0, 0, None
        while run < _INTEG_PRE_CLOCKS and n < _INTEG_PRE_BOUND:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            n += 1
            last = taps()
            run = run + 1 if last == (_PAIR_IDLE, 0, 0, 0) else 0
        await NextTimeStep()
        pre_txt = (
            f"idle_run={run} clocks={n} bound={_INTEG_PRE_BOUND} last={last} pbe_pre=0x{pbe_pre:x}"
        )
        if run < _INTEG_PRE_CLOCKS or pbe_pre & _PBE_WDT:
            await self._grade(False, "CTRL-MISSING WDT-INTEG-PRE", pre_txt)
        self.logger.info("CTRL-WDT-INTEG-PRE PASS: %s", pre_txt)

        inj = SepPairInject(dut.wdt_alert_integ_inject_i, dut.wdt_alert_integ_inject_val_i, taps)
        if neg != "off":
            await inj.start(value)
            await inj.hold(width)
            await inj.stop(_PAIR_IDLE)
        else:
            await ClockCycles(dut.clk_i, width + 2)
        forced = inj.forced()
        await ClockCycles(dut.clk_i, _INTEG_POST_SKIP)
        post = []
        for _ in range(_INTEG_POST_CLOCKS):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            post.append(taps()[2:])
        await NextTimeStep()
        if neg == "latch":
            seq = SepAxiAccessSeq(
                "wdt_partial_wr",
                op=SepAxiOp.WRITE,
                addr=WDOG_BARK_THOLD,
                wdata=0x5A,
                length=1,
                size=2,
                allow_unverified_write_resp=True,
            )
            await self.start_seq(seq)
        pbe_post = await self._pbe_access(SepAxiOp.READ)

        n_val = sum(1 for t in forced if t[0] == value)
        term_ok = bool(forced) and n_val == width == len(forced)
        term_ok = term_ok and all(t[1] == 0b01 for t in forced)
        term_txt = (
            f"value=0b{value:02b} width={width} forced_clk={len(forced)} value_clk={n_val} "
            f"terms={[f'{t[1]:02b}' for t in forced]}"
        )
        hi_ok = bool(forced) and all(t[2] == 1 and t[3] == 1 for t in forced)
        lo_ok = all(p == (0, 0) for p in post)
        chk_txt = (
            f"value=0b{value:02b} width={width} forced(alert,irq12)="
            f"{[(t[2], t[3]) for t in forced]} quiet_clk={len(post)} "
            f"quiet_high={sum(1 for p in post if p != (0, 0))}"
        )
        latch_txt = f"pbe_pre=0x{pbe_pre:x} pbe_post=0x{pbe_post:x} wdt_mask=0x{_PBE_WDT:x}"
        fails = []
        if not (hi_ok and lo_ok):
            fails.append(f"CHK-WDT-ALERT-INTEG FAIL: {chk_txt}")
        if pbe_post & _PBE_WDT:
            fails.append(f"CHK-WDT-ALERT-INTEG-NOLATCH FAIL: {latch_txt}")
        if not forced:
            fails.append(f"CTRL-MISSING WDT-INTEG-TERM: {term_txt}")
        elif not term_ok:
            fails.append(f"CTRL-WDT-INTEG-TERM FAIL: {term_txt}")
        for line in fails:
            self.logger.error(line)
        if fails:
            raise AssertionError("; ".join(fails))
        self.logger.info("CTRL-WDT-INTEG-TERM PASS: %s", term_txt)
        self.logger.info("CHK-WDT-ALERT-INTEG PASS: %s", chk_txt)
        self.logger.info("CHK-WDT-ALERT-INTEG-NOLATCH PASS: %s", latch_txt)
