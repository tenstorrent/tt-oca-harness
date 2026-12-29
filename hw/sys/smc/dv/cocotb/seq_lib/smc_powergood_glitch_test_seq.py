# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smc_powergood_glitch_test.

Exercises the SMC powergood stretcher: sample baseline, drive powergood low,
prove the DUT actually left its post-stable state while power-good is not
stable, restore powergood high, then wait -- bounded, fail-on-expiry -- until
every reset observable is released again and sample.

Four proof properties, all fail-capable:

* mid-glitch (``clk_rst.adoc`` "SMC reset sources and effects": power-good
  low "Holds functional reset and resets the JTAG/TDR POR path"): with
  ``powergood_stable_o==0`` the cold-stable and both primary resets must read
  asserted -- and at **every** sample of the glitch, not at one instant, since
  a single snapshot also passes for a DUT that releases the functional reset
  path anywhere else inside the same window ([EXACT-EXPECTATION]). Those
  expectations ride on the reset items, so the scoreboard -- not this sequence
  -- owns the verdict, and a DUT that ignores ``powergood_i`` fails instead of
  producing an OBSERVED-ONLY snapshot.
* recovery: a ``WAIT_STATE`` handshake on the released levels, so recovery
  latency is bounded and expiry raises with the last observed state ([NO-BLIND-DELAY-SYNC] / [TIMEOUT-MUST-FAIL]).
* extension after a power-good loss (``clk_rst.adoc`` "SMC Reset Unit": the
  stretched power-good "holds the cold-reset extender"; "Power-Good and Cold
  Reset": "A 255-cycle reference-clock extension holds cold reset after the
  filtered input releases"): with the cold pin high throughout,
  ``rst_cold_stable_ref_clk_no`` stays 0 for the 255 cycles and the four stages
  of the release synchroniser after ``powergood_stable_o`` rises.
* de-glitcher cleared by a power-good loss ("SMC Reset Unit": the stretched
  power-good "clears the de-glitchers while low"): in a second glitch the cold
  pin falls late in the 32-cycle power-good stretch and releases after 16
  checked samples with ``powergood_stable_o`` 1. The pin is low for less than
  the 32 samples of the filter, so only the power-good loss can clear it. A
  filter that keeps its samples from before the glitch, or that takes samples
  during it while the pin is high, starts the extension before the pin
  releases, and the count from the pin release is too short.

Both counts are graded against 255 + 4 cycles ("``smc_reset_sync`` uses
four-stage ``prim_sync_reset`` instances for asynchronous assertion and
destination-clock-synchronous release"). It is a lower bound: the documents do
not state the latency of the filter output, which adds to the measured count.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from env.smc_reset_item import SmcResetItem, SmcResetOp

from .smc_reset_seq_base import SmcResetSeqBase

CHK_EXTENSION = "CHK-COLD-EXTENSION-AFTER-POWERGOOD"
CHK_DEGLITCH = "CHK-DEGLITCH-CLEARED-BY-POWERGOOD"


class smc_powergood_glitch_test_seq(SmcResetSeqBase):
    # Width of the mid-glitch hold, in clk_ref_i edges, and therefore also how
    # long powergood_i stays low (it is restored only after the window closes).
    # As wide as smc_reset_ctrl's 32-sample de-glitch window: the gated state is
    # proven at EVERY sample of the glitch, so a DUT that lets the functional
    # reset path release at any instant while power-good is unstable fails
    # ([EXACT-EXPECTATION]).
    MID_GLITCH_HOLD_REF_CYCLES = 32

    # `clk_rst.adoc`: "A 255-cycle reference-clock extension holds cold reset
    # after the filtered input releases", and the release then passes the
    # "four-stage `prim_sync_reset`" of `smc_reset_sync`.
    COLD_EXTENSION_REF_CYCLES = 255
    RELEASE_SYNC_STAGES = 4
    # `clk_rst.adoc`: "`powergood_i` is stretched by 32 reference clock cycles", and the
    # cold reset "must stay low for 32 reference clock cycles to pass the de-glitcher".
    COLD_FILTER_REF_CYCLES = 32
    # In the second glitch the cold pin falls after this many of the 32 stretch cycles and
    # stays low for the checked samples below with powergood_stable_o 1. The low time must stay
    # under COLD_FILTER_REF_CYCLES, or the pin alone would empty the filter.
    PIN_HIGH_IN_STRETCH_REF_CYCLES = 30
    PIN_LOW_AFTER_STABLE_REF_CYCLES = 16

    # Stimulus-derived floors on the scoreboard's fail-capable counters. Without
    # them nothing in this test would notice if the glitch/recovery legs stopped
    # carrying expectations: the two bookend SAMPLEs and the 11 OBSERVED-ONLY
    # transition snapshots satisfy the global check_phase activity gate on their
    # own ([LIVENESS-COMPLETENESS] / [NO-ZERO-ACTIVITY-PASS]).
    MIN_WAIT_CHECKS = 5  # two glitch effects, one powergood stable, two recoveries
    # Both hold windows, and the stretch and cold-pin-low windows of the second glitch.
    MIN_RAW_CHECKS = (
        2 * MID_GLITCH_HOLD_REF_CYCLES
        + PIN_HIGH_IN_STRETCH_REF_CYCLES
        + PIN_LOW_AFTER_STABLE_REF_CYCLES
    )

    # powergood_stable_o is the stretcher's asynchronously-asserted output, so
    # the glitch must be visible within a few clk_ref_i edges; the bound is a
    # generous ceiling, never the checked quantity.
    GLITCH_EFFECT_BOUND_REF_CYCLES = 64
    # Recovery re-qualifies power-good and then walks the cold-reset extender
    # before primary is released, which takes a few hundred clk_ref_i edges. The
    # bound only has to be a safe ceiling -- expiry fails the test with the last state.
    RECOVER_BOUND_REF_CYCLES = 2000

    def __init__(self, name: str = "smc_powergood_glitch_test_seq") -> None:
        super().__init__(name)
        self.baseline_sample: SmcResetItem | None = None
        self.recovered_sample: SmcResetItem | None = None

    @staticmethod
    def _level(name: str) -> int:
        value = getattr(cocotb.top, name).value
        assert value.is_resolvable, f"{name} is not resolvable: {value}"
        return int(value)

    async def _count_cold_extension(self) -> int:
        """``clk_ref_i`` cycles that the stable cold reset stays 0 with its inputs released.

        Cycle 0 is the first falling edge with ``powergood_stable_o`` 1 and
        ``rst_cold_ni`` 1. The falling edge is half a period from the edge that
        moves the outputs, so every read is of a settled level.
        """
        clk = cocotb.top.clk_ref_i
        bound = self.RECOVER_BOUND_REF_CYCLES
        for _ in range(bound):
            await FallingEdge(clk)
            if self._level("powergood_stable_o") == 1 and self._level("rst_cold_ni") == 1:
                break
        else:
            raise AssertionError(
                f"powergood_stable_o and rst_cold_ni were not both 1 within {bound} clk_ref_i cycles"
            )
        for count in range(bound):
            if self._level("rst_cold_stable_ref_clk_no") == 1:
                return count
            await FallingEdge(clk)
        raise AssertionError(
            f"rst_cold_stable_ref_clk_no still 0 {bound} clk_ref_i cycles after its inputs released"
        )

    def _grade_extension(self, token: str, count: int, what: str) -> None:
        want = self.COLD_EXTENSION_REF_CYCLES + self.RELEASE_SYNC_STAGES
        assert count >= want, (
            f"{token} FAIL: rst_cold_stable_ref_clk_no released {count} clk_ref_i cycles after "
            f"{what}, want at least {want}"
        )
        cocotb.log.info(
            "%s PASS: rst_cold_stable_ref_clk_no stayed 0 for %d clk_ref_i cycles after %s "
            "(want at least %d)",
            token,
            count,
            what,
            want,
        )

    async def _count_cold_pin_low(self) -> int:
        """``clk_ref_i`` rising edges that see ``rst_cold_ni`` 0, from now until it is 1."""
        for count in range(self.RECOVER_BOUND_REF_CYCLES):
            await RisingEdge(cocotb.top.clk_ref_i)
            if self._level("rst_cold_ni") == 1:
                return count
        raise AssertionError("rst_cold_ni did not return to 1")

    async def _glitch_with_cold_pin_low(self) -> None:
        """Second glitch: the cold pin is low from late in the stretch to after its end."""
        await self._send(SmcResetOp.POWERGOOD_LO)
        await self._send(
            SmcResetOp.WAIT_STATE,
            expect_powergood_stable=0,
            expect_left_stable=True,
            timeout_ref_cycles=self.GLITCH_EFFECT_BOUND_REF_CYCLES,
        )
        await self._hold_raw(
            "second powergood glitch, cold pin high",
            hold=self.MID_GLITCH_HOLD_REF_CYCLES,
            expect_powergood_stable=0,
            expect_rst_cold_stable_ref_clk_n=0,
            expect_rst_primary_ref_clk_n=0,
            expect_rst_primary_smc_clk_n=0,
        )
        await self._send(SmcResetOp.POWERGOOD_HI)
        await self._hold_raw(
            "powergood stretch, cold pin high",
            hold=self.PIN_HIGH_IN_STRETCH_REF_CYCLES,
            expect_powergood_stable=0,
            expect_rst_cold_stable_ref_clk_n=0,
            expect_rst_primary_ref_clk_n=0,
            expect_rst_primary_smc_clk_n=0,
        )
        await self._send(SmcResetOp.COLD_RST_LO)
        pin_low = cocotb.start_soon(self._count_cold_pin_low())
        await self._send(
            SmcResetOp.WAIT_STATE,
            expect_powergood_stable=1,
            expect_rst_cold_stable_ref_clk_n=0,
            timeout_ref_cycles=self.GLITCH_EFFECT_BOUND_REF_CYCLES,
        )
        await self._hold_raw(
            "powergood stable, cold pin low",
            hold=self.PIN_LOW_AFTER_STABLE_REF_CYCLES,
            expect_powergood_stable=1,
            expect_rst_cold_stable_ref_clk_n=0,
            expect_rst_primary_ref_clk_n=0,
            expect_rst_primary_smc_clk_n=0,
        )
        counter = cocotb.start_soon(self._count_cold_extension())
        await self._send(SmcResetOp.COLD_RST_HI)
        count = await counter
        low = await pin_low
        assert self.PIN_LOW_AFTER_STABLE_REF_CYCLES < low < self.COLD_FILTER_REF_CYCLES, (
            f"the cold pin was low for {low} clk_ref_i edges, want more than "
            f"{self.PIN_LOW_AFTER_STABLE_REF_CYCLES} and less than {self.COLD_FILTER_REF_CYCLES}"
        )
        self._grade_extension(
            CHK_DEGLITCH,
            count,
            f"the cold pin release, which ended a low of {low} clk_ref_i edges, the last "
            f"{self.PIN_LOW_AFTER_STABLE_REF_CYCLES} checked with powergood_stable_o 1",
        )
        await self._wait_released(bound=self.RECOVER_BOUND_REF_CYCLES)

    async def body(self) -> None:
        dut = cocotb.top
        self.baseline_sample = await self._send(SmcResetOp.SAMPLE)

        await self._send(SmcResetOp.POWERGOOD_LO)
        # FAIL-ON for a DUT that ignores powergood_i: the glitch must move the
        # design off the fully post-stable state within a bounded window.
        await self._send(
            SmcResetOp.WAIT_STATE,
            expect_powergood_stable=0,
            expect_left_stable=True,
            timeout_ref_cycles=self.GLITCH_EFFECT_BOUND_REF_CYCLES,
        )
        # Hold the rest of the glitch and check the gated state exactly at EVERY
        # sample of it, not once: while power-good is not stable the cold-stable
        # and both primary resets must be asserted for the whole window, so an
        # early release anywhere inside the glitch fails.
        await self._hold_raw(
            "powergood glitch (POR gates the functional reset path)",
            hold=self.MID_GLITCH_HOLD_REF_CYCLES,
            expect_powergood_stable=0,
            expect_rst_cold_stable_ref_clk_n=0,
            expect_rst_primary_ref_clk_n=0,
            expect_rst_primary_smc_clk_n=0,
            expect_left_stable=True,
        )
        counter = cocotb.start_soon(self._count_cold_extension())
        await self._send(SmcResetOp.POWERGOOD_HI)
        # Recovery transition diagnostics: the stretcher releases bits over a
        # span of cycles, so these snapshots harvest reset-state diversity in
        # the (powergood, cold_stable, primary_ref, primary_smc) space. They
        # carry no expectation -- the scoreboard books them OBSERVED-ONLY, they
        # are not evidence, and the recovery verdict is the WAIT_STATE below.
        already_waited = 0
        for offset in (1, 3, 5, 8, 12, 16, 22, 30, 45, 70, 120):
            delta = offset - already_waited
            if delta > 0:
                await ClockCycles(dut.clk_ref_i, delta)
                already_waited = offset
            await self._send(SmcResetOp.RAW_SAMPLE)
        # Handshake, not a settle: every reset observable back to released.
        await self._send(
            SmcResetOp.WAIT_STATE,
            expect_powergood_stable=1,
            expect_rst_cold_stable_ref_clk_n=1,
            expect_rst_primary_ref_clk_n=1,
            expect_rst_primary_smc_clk_n=1,
            expect_rst_wdt_smc_clk_n=1,
            timeout_ref_cycles=self.RECOVER_BOUND_REF_CYCLES,
        )

        self._grade_extension(
            CHK_EXTENSION, await counter, "powergood_stable_o rose with the cold pin high"
        )

        await self._glitch_with_cold_pin_low()
        self.recovered_sample = await self._send(SmcResetOp.SAMPLE)

        # Activity gate on the fail-capable legs only: the 11 transition
        # snapshots above are booked OBSERVED-ONLY and cannot satisfy either
        # floor, so a regression that silently stopped comparing the glitch or
        # recovery expectations fails here instead of passing on the bookends.
        sb = self.env.scoreboard
        assert sb.reset_wait_checks_seen >= self.MIN_WAIT_CHECKS, (
            f"expected {self.MIN_WAIT_CHECKS} bounded reset WAIT_STATE checks "
            f"(glitch effects, powergood stable, recoveries), scoreboard saw "
            f"{sb.reset_wait_checks_seen}"
        )
        assert sb.reset_raw_checks_seen >= self.MIN_RAW_CHECKS, (
            f"expected {self.MIN_RAW_CHECKS} checked reset samples (two "
            f"{self.MID_GLITCH_HOLD_REF_CYCLES}-edge glitch windows, the "
            f"{self.PIN_HIGH_IN_STRETCH_REF_CYCLES}-edge stretch window and the "
            f"{self.PIN_LOW_AFTER_STABLE_REF_CYCLES}-edge cold-pin-low window), "
            f"scoreboard saw {sb.reset_raw_checks_seen} (expectation-free "
            f"snapshots are booked separately and do not count)"
        )
