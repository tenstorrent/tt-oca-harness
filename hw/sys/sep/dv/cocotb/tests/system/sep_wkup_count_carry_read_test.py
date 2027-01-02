# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Documented read of the 64-bit wakeup count, at the carry into the high word.

Contract (``<aon>`` is ``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer``): software
reads the running wakeup count with three 32-bit reads, ``WKUP_COUNT_HI``,
``WKUP_COUNT_LO``, ``WKUP_COUNT_HI``. When the two high words differ, it reads
``WKUP_COUNT_LO`` again and uses the second high word. The method avoids an incorrect
value when the low word overflows between two reads
(``<aon>/doc/programmers_guide.md:24-46``).

The leaf runs rounds. Each round preloads the count a few steps below the carry with the
timer disabled, enables the timer, and does read sets of this method back to back until
one set reads the low word after the last position of the grid.

Check:

* CHK-WKUP-READ-SET, one line for each prescaler. Each read set gives a value in
  ``[prev, preload + E // (prescaler + 1)]``. ``prev`` is the last good value of the round
  (at first the preload) and E the ``clk_wdt_i`` rising edges at the pin from the issue of
  the enable write to the end of the set. ``env/sep_wkup_count_check.py`` holds the bounds
  and their sources. A wrong value is logged (INFO-WKUP-WRONG-READ), never becomes
  ``prev``, and fails the leaf after the last round.

Control:

* CTRL-WKUP-CARRY-GRID. ``lo_offset`` is the completion of the first low-word read of a
  set minus the time of the carry, in whole ``clk_i`` periods, rounded down. A graded set
  exists at each position of the grid: prescaler 0, four consecutive preloads, each
  position from ``GRID_LO`` to ``GRID_HI``; prescaler 2, two preloads, each fifth position.
  An empty cell fails the leaf as ``CTRL-MISSING WKUP-CARRY-GRID``. The seed draws the
  order of the cells, the high word of each round and the phase of ``clk_wdt_i``. It does
  not decide which cells run.
* CTRL-WKUP-AFTER-CARRY. For each prescaler and preload at least one good value has the
  high word after the carry, and at least one set reads the low word again. With the random
  synchronizer delay on, the second count is only logged. Without this control, a count that
  software always reads at the preload passes the bounds.

The low word of the live count (tap ``aon_wkup_probe_o``) gives the time of the carry and
aims the reads. No bound and no expected value uses it.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_cdc_mode import cdc_extra_cycles
from env.sep_edge_timer import SepPinEdgeCounter
from env.sep_seeded_rng import SepSeededRng
from env.sep_trial_wait import poll_until
from env.sep_wkup_count_check import wkup_count_bounds
from sep_base_test import sep_base_test
from seq_lib.sep_wdt_aon_seq import (
    WKUP_COUNT_HI,
    WKUP_COUNT_LO,
    WKUP_CTRL,
    WKUP_ENABLE,
    WKUP_PRESCALER_SHIFT,
    WKUP_THOLD_HI,
    WKUP_THOLD_LO,
    SepWdtAon,
)

TEST = "sep_wkup_count_carry_read_test"
M32 = 0xFFFF_FFFF
CARRY = 1 << 32

# Environment choices.
P_W = 20  # clk_wdt_i period in clk_i periods: longer than one register read
PHASE_GRID_PS = 125  # grid of the drawn clk_wdt_i start phase
GRID_LO = -10  # first lo_offset of the grid, in clk_i periods
GRID_HI = 120  # last lo_offset of the grid
# prescaler -> (preloads as steps below the carry, step of lo_offset). The high and the low
# word reach software through separate clock crossings. Four consecutive preloads reach
# every phase of the low-word crossing at the carry. At prescaler 2 the low word of preload
# 14 catches up on a clk_wdt_i edge with no count step, which prescaler 0 cannot show. The
# low word of preload 15 catches up one period later, on an edge with a count step.
GRID = {0: ((12, 13, 14, 15), 1), 2: ((14, 15), 5)}
AIM_STEPS = {0: 4, 2: 2}  # live count steps before the carry at which a round starts to aim
LO_READ_CLKS = 30  # clk_i periods of a high and a low read: the aim of the first round
GRID_PASSES = 4  # passes over the cells that are still empty
SETS_MAX = 16  # bound on the read sets of one round
POLL_WDT = 64  # bound on the read-back of a timer register write, in clk_wdt_i periods


@dataclass(frozen=True)
class _ReadSet:
    """One read set and its bounds."""

    value: int
    t_lo: int
    reread: bool
    low: int
    top: int

    @property
    def ok(self) -> bool:
        return self.low <= self.value <= self.top


class _Cfg:
    """Seed-drawn configuration of the leaf."""

    def __init__(self, seed: int, clk_ps: int) -> None:
        self.rng = SepSeededRng(seed)
        # Never on a clk_i rising edge: the order of two edges at one time is up to the simulator.
        self.wdt_phase_ps = self.rng.choice(
            [t for t in range(0, P_W * clk_ps, PHASE_GRID_PS) if t % clk_ps]
        )

    def order(self, cells: list[tuple[int, int, int]]) -> list[tuple[int, int, int]]:
        out = list(cells)
        self.rng.shuffle(out)
        return out

    def high_word(self) -> int:
        """High word of a preload, below all ones so that the carry does not wrap it."""
        return self.rng.randrange(0, M32)


@pyuvm.test()
class sep_wkup_count_carry_read_test(sep_base_test):
    """The documented 64-bit wakeup count read is correct at each position around a carry."""

    required_evidence = ("CHK-WKUP-READ-SET",)

    async def _write_verified(self, addr: int, value: int, what: str) -> None:
        await self.wdt.write(addr, value)
        ok, samples = await poll_until(
            lambda: self.wdt.read(addr),
            lambda: self.pins.count["clk_wdt_i"],
            M32,
            value,
            POLL_WDT,
        )
        if not ok:
            raise AssertionError(
                f"CTRL-MISSING WKUP-SETUP: {what} reads 0x{samples[-1][1]:x}, wrote 0x{value:x}"
            )

    async def _read_count(self) -> tuple[int, int, bool]:
        """One read set. Returns (value, end of the first low read, low word read again)."""
        hi = await self.wdt.read(WKUP_COUNT_HI)
        lo = await self.wdt.read(WKUP_COUNT_LO)
        t_lo = int(get_sim_time("ps"))
        hi2 = await self.wdt.read(WKUP_COUNT_HI)
        if hi != hi2:
            lo = await self.wdt.read(WKUP_COUNT_LO)
        return (hi2 << 32) | lo, t_lo, hi != hi2

    async def _live_low(self) -> int:
        """Low word of the live count after the next ``clk_wdt_i`` rising edge."""
        await RisingEdge(cocotb.top.clk_wdt_i)
        await ReadOnly()
        return self.rd(cocotb.top.aon_wkup_probe_o, M32)

    async def _carry_time(self) -> int:
        while await self._live_low() >= CARRY >> 1:
            pass
        return int(get_sim_time("ps"))

    async def _round(self, presc: int, below: int, aim: int) -> None:
        """One carry, with the first read set aimed at ``lo_offset`` = ``aim``."""
        dut = cocotb.top
        ctrl = presc << WKUP_PRESCALER_SHIFT
        hi = self.tcfg.high_word()
        preload = (hi << 32) | (CARRY - below)
        where = f"p={presc} preload=0x{preload:x} aim={aim}"
        await self._write_verified(WKUP_CTRL, ctrl, "WKUP_CTRL")
        await self._write_verified(WKUP_COUNT_LO, preload & M32, "WKUP_COUNT_LO")
        await self._write_verified(WKUP_COUNT_HI, hi, "WKUP_COUNT_HI")

        mark = self.pins.mark()
        await self.wdt.write(WKUP_CTRL, ctrl | WKUP_ENABLE)
        steps = AIM_STEPS[presc]
        for _ in range((below + 8) * (presc + 1)):
            if await self._live_low() == CARRY - steps:
                break
        else:
            raise AssertionError(
                f"CTRL-MISSING WKUP-AIM: {where}: no count {steps} below the carry"
            )
        carry_due = int(get_sim_time("ps")) + steps * (presc + 1) * P_W * self.clk_ps
        carry = cocotb.start_soon(self._carry_time())
        await RisingEdge(dut.clk_i)
        t_lo = int(get_sim_time("ps")) + self.lo_read_clks * self.clk_ps
        wait = aim - (t_lo - carry_due) // self.clk_ps
        if wait < 1:
            raise AssertionError(f"CTRL-MISSING WKUP-AIM: {where}: {wait} clk_i periods left")
        await ClockCycles(dut.clk_i, wait)

        t_start = int(get_sim_time("ps"))
        sets: list[_ReadSet] = []
        prev = preload
        for _ in range(SETS_MAX):
            value, t_lo, reread = await self._read_count()
            low, top = wkup_count_bounds(prev, preload, self.pins.since(mark, "clk_wdt_i"), presc)
            sets.append(_ReadSet(value, t_lo, reread, low, top))
            if sets[-1].ok:
                prev = value
            if carry.done() and t_lo - carry.result() >= GRID_HI * self.clk_ps:
                break
        else:
            raise AssertionError(
                f"CTRL-MISSING WKUP-AIM: {where}: carry window not passed in {SETS_MAX} read sets"
            )
        self.lo_read_clks = (sets[0].t_lo - t_start) // self.clk_ps
        self.rounds += 1
        for s in sets:
            offset = (s.t_lo - carry.result()) // self.clk_ps
            self.hits.add((presc, below, offset))
            self._record(presc, below, preload, offset, s)

    def _record(self, presc: int, below: int, preload: int, offset: int, s: _ReadSet) -> None:
        n = self.stats[presc]
        seen = self.seen[presc, below]
        n["sets"] += 1
        n["rereads"] += s.reread
        seen["rereads"] += s.reread
        if s.ok:
            carried = s.value >> 32 > preload >> 32
            n["after_carry"] += carried
            seen["after_carry"] += carried
            return
        n["wrong_reread" if s.reread else "wrong_first"] += 1
        # The high word after the carry with a low word from before it.
        n["high_by_2p32"] += s.low <= s.value - CARRY <= s.top
        detail = (
            f"preload=0x{preload:x} read=0x{s.value:x} bounds=[0x{s.low:x},0x{s.top:x}] "
            f"lo_offset={offset}"
        )
        self.first_wrong.setdefault(presc, detail)
        self.logger.info(
            "INFO-WKUP-WRONG-READ: p=%d reread=%d %s chk=CHK-WKUP-READ-SET",
            presc,
            s.reread,
            detail,
        )

    def _grade(self, cells: list[tuple[int, int, int]], passes: int) -> None:
        seed = self.random_seed()
        problems = []
        missing = sorted(set(cells) - self.hits)
        per_presc = " ".join(
            f"p{p}={sum(c[0] == p and c in self.hits for c in cells)}/{sum(c[0] == p for c in cells)}"
            for p in GRID
        )
        grid = (
            f"seed={seed} cells={len(cells)} hit={len(cells) - len(missing)} {per_presc} "
            f"lo_offset={GRID_LO}..{GRID_HI} rounds={self.rounds} passes={passes}"
        )
        self.logger.info("CTRL-WKUP-CARRY-GRID: %s", grid)
        if missing:
            problems.append(
                f"CTRL-MISSING WKUP-CARRY-GRID: {grid} first empty cells "
                f"(p, steps below the carry, lo_offset)={missing[:8]}"
            )
        for p, n in self.stats.items():
            counts = f"seed={seed} p={p} " + " ".join(f"{k}={v}" for k, v in n.items())
            if p in self.first_wrong:
                problems.append(f"CHK-WKUP-READ-SET FAIL: {counts} first: {self.first_wrong[p]}")
                self.logger.error(problems[-1])
            else:
                self.logger.info("CHK-WKUP-READ-SET PASS: %s", counts)
        # A random synchronizer delay moves the change of the high word from round to round, so
        # the grid then does not force a set that sees it between its two high reads.
        need = ("after_carry",) if cdc_extra_cycles() else ("after_carry", "rereads")
        seen = f"seed={seed} " + " ".join(
            f"p{p}/{below}:after_carry={c['after_carry']},rereads={c['rereads']}"
            for (p, below), c in self.seen.items()
        )
        self.logger.info("CTRL-WKUP-AFTER-CARRY: %s", seen)
        if any(not c[k] for c in self.seen.values() for k in need):
            problems.append(f"CTRL-MISSING WKUP-AFTER-CARRY: {seen}")
        if problems:
            raise AssertionError("; ".join(problems))

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.clk_ps = round(self.cfg.sys_clk_period_ns * 1000)
        self.tcfg = _Cfg(seed, self.clk_ps)
        self.cfg.wdt_clk_period_ns = P_W * self.cfg.sys_clk_period_ns
        self.clock_phases_ps = {"clk_wdt_i": self.tcfg.wdt_phase_ps}
        self.logger.info(
            "INFO-DRAW: seed=%d clk_i_ps=%d P_w=%d wdt_phase_ps=%d",
            seed,
            self.clk_ps,
            P_W,
            self.tcfg.wdt_phase_ps,
        )
        self.pins = SepPinEdgeCounter(("clk_wdt_i",)).start()
        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        self.wdt = SepWdtAon(self)
        self.lo_read_clks = LO_READ_CLKS
        self.rounds = 0
        self.hits: set[tuple[int, int, int]] = set()
        self.first_wrong: dict[int, str] = {}
        self.stats = {
            p: dict.fromkeys(
                ("sets", "rereads", "after_carry", "wrong_first", "wrong_reread", "high_by_2p32"),
                0,
            )
            for p in GRID
        }
        self.seen = {
            (p, below): {"after_carry": 0, "rereads": 0}
            for p, (preloads, _) in GRID.items()
            for below in preloads
        }

        # The threshold is above every count of the leaf.
        await self._write_verified(WKUP_THOLD_HI, M32, "WKUP_THOLD_HI")
        await self._write_verified(WKUP_THOLD_LO, M32, "WKUP_THOLD_LO")

        cells = [
            (p, below, offset)
            for p, (preloads, step) in GRID.items()
            for below in preloads
            for offset in range(GRID_LO, GRID_HI + 1, step)
        ]
        passes = 0
        while passes < GRID_PASSES and not self.hits.issuperset(cells):
            passes += 1
            # One round covers several cells, so a cell can be full before its turn.
            for cell in self.tcfg.order(cells):
                if cell not in self.hits:
                    await self._round(*cell)
        await self._write_verified(WKUP_CTRL, 0, "WKUP_CTRL")
        self._grade(cells, passes)
        self.result_pass(TEST, seed, len(self.required_evidence))
