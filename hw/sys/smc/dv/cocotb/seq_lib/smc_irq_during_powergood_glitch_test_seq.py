# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smc_irq_during_powergood_glitch_test.

Property under test: a powergood glitch and the recovery that follows, at a
length below, equal to and above the 32-cycle cold de-glitch value, must not
produce a spurious interrupt on any of the three observed aggregates
(``tb_sync_irq`` / ``tb_gpio_irq_any`` / ``tb_uart_irq_any``).

Four things make that claim fail-capable:

* **the glitch is proven to have happened** -- a bounded ``WAIT_STATE`` plus an
  exact mid-glitch ``RAW_SAMPLE`` (``powergood_stable_o==0`` with the
  cold-stable and both primary resets asserted) ride on reset items, so the
  scoreboard owns the verdict. A DUT that ignores ``powergood_i`` fails here
  instead of quietly turning the whole test into a no-op
  ([NO-ALWAYS-PASS-CHECKER]).
* **the window is observed continuously** -- a cycle-accurate ``clk_smc_i``
  watcher runs from before the glitch until after recovery and fails on the
  first resolvable non-zero (or on an unresolvable) IRQ aggregate. Bookend
  samples alone could not catch a transient assert that is gone again by the
  final sample.
* **mid-window SAMPLEs are dispatched** during the glitch hold and while
  recovery is in flight, so the scoreboard books checked (not observed-only)
  IRQ evidence from inside the window as well.
* **recovery is proven, not assumed** -- the recovered idle-IRQ leg is a
  negative check, so it is preceded by a bounded ``WAIT_STATE`` on all five
  reset observables released. Without it, a DUT stuck in reset presents the
  same all-zero IRQ aggregates and passes identically.

  That closes the *reset-chain* half of ``[NEGATIVE-NEEDS-POSITIVE-CONTROL]``
  only. The *probe-liveness* half -- that each aggregate is able to read 1 at all,
  so the zero readings are not those of a tied-off net -- is closed by the
  controls the test declares
  (``probe_positive_controls = ("sync_irq", "uart_irq_any", "gpio_irq_any")``,
  ``seq_lib/smc_probe_positive_control.py``), which run before this scenario and
  credit the ledger the scoreboard consults; the dispatched SAMPLEs below are
  exact-compared rather than booked OBSERVED-ONLY only because of that credit.

Every wait is a bounded poll on a real observable whose expiry fails with the
last observed state; no fixed delay stands in for a completion handshake
([NO-BLIND-DELAY-SYNC] / [TIMEOUT-MUST-FAIL]).
"""

from __future__ import annotations

import os
import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from cocotb.utils import get_sim_time
from env.smc_irq_item import IRQ_SAMPLE_FIELDS, SmcIrqItem, SmcIrqOp
from env.smc_reset_item import SmcResetItem, SmcResetOp

from ._one_shot import _OneShot  # noqa: F401  (re-exported for the test module)
from .smc_base_test_seq import smc_base_test_seq

# tb_top probes of the three interrupt aggregates the IRQ agent samples, keyed
# by the SmcIrqItem field name so the watcher and the scoreboard talk about the
# same signals.
_IRQ_PROBES = {
    "sync_irq": "tb_sync_irq",
    "gpio_irq_any": "tb_gpio_irq_any",
    "uart_irq_any": "tb_uart_irq_any",
}


class smc_irq_during_powergood_glitch_test_seq(smc_base_test_seq):
    # Stimulus quantity: the number of consecutive clk_ref_i samples at which
    # powergood_i reads 0. Each run drives three glitches, one per length class
    # around the 32-cycle cold de-glitch value of clk_rst.adoc: below it, equal
    # to it and above it. The seed draws the order and the two lengths that are
    # not 32. The mid-glitch SAMPLEs take about 17 cycles; the floor adds margin,
    # and the ceiling is a bench bucket. The body compares the counted length with
    # the drawn one.
    GLITCH_REF_CYCLES_MIN = 24
    GLITCH_REF_CYCLES_DEGLITCH = 32
    GLITCH_REF_CYCLES_MAX = 256
    # clk_ref_i edges between the proven recovery and the end of the window, so
    # that a sampler clocked by clk_ref_i registers the recovered levels.
    RECOVERED_HOLD_REF_CYCLES = 2
    # powergood_stable_o is the stretcher output, so the glitch must become
    # visible within a few clk_ref_i edges. Generous ceiling, never the checked
    # quantity -- expiry is a failure.
    GLITCH_EFFECT_BOUND_REF_CYCLES = 64
    # Recovery re-qualifies power-good and walks the cold-reset extender before
    # primary release, which takes a few hundred clk_ref_i edges. Ceiling only.
    RECOVER_BOUND_REF_CYCLES = 2000
    # Mid-window dispatched SAMPLEs and their cadence. The continuous watcher
    # (not this cadence) is what catches a transient assert; these exist so the
    # scoreboard books checked IRQ evidence from inside the window too.
    GLITCH_IRQ_SAMPLES = 2
    RECOVERY_IRQ_SAMPLES = 8
    IRQ_SAMPLE_GAP_REF_CYCLES = 8

    def __init__(self, name: str = "smc_irq_during_powergood_glitch_test_seq") -> None:
        super().__init__(name)
        self.seed = int(os.environ.get("RANDOM_SEED", "1"), 0)
        rng = random.Random(self.seed)
        self.glitch_lengths = [
            rng.randint(self.GLITCH_REF_CYCLES_MIN, self.GLITCH_REF_CYCLES_DEGLITCH - 1),
            self.GLITCH_REF_CYCLES_DEGLITCH,
            rng.randint(self.GLITCH_REF_CYCLES_DEGLITCH + 1, self.GLITCH_REF_CYCLES_MAX),
        ]
        rng.shuffle(self.glitch_lengths)
        self.dispatch_reset = None
        self.dispatch_irq = None
        # Continuous-observer state, cleared at the start of each window.
        self._watch_cycles = 0
        self._watch_smc_cycles = 0
        # clk_ref_i samples of the window at which powergood_i read 0.
        self._watch_low_cycles = 0
        self._watch_violations: list[str] = []
        self._watch_unresolvable: list[str] = []

    # ------------------------------------------------------------------ items --
    async def _irq_sample(self, name: str) -> SmcIrqItem:
        """One IRQ SAMPLE. Expectations default to the idle 0 on every leg."""
        item = SmcIrqItem(name)
        item.op = SmcIrqOp.SAMPLE
        await self.dispatch_irq(item)
        return item

    async def _reset_item(self, name: str, op: SmcResetOp, **expects) -> SmcResetItem:
        item = SmcResetItem(name)
        item.op = op
        for field, value in expects.items():
            setattr(item, field, value)
        await self.dispatch_reset(item)
        return item

    # -------------------------------------------------------------- observer --
    async def _watch_irq(self, dut) -> None:
        """Cycle-accurate observer of the three IRQ aggregates.

        One ``clk_ref_i`` period spans several ``clk_smc_i`` cycles, so a pulse of one
        ``clk_smc_i`` cycle needs this sample rate.
        Records rather than raises: the sequence body owns the verdict so the
        diagnostics (and the observed-cycle count that proves the watcher ran)
        are reported together at the end of the window.
        """
        while True:
            await RisingEdge(dut.clk_smc_i)
            self._watch_smc_cycles += 1
            now = get_sim_time("ns")
            for field, probe in _IRQ_PROBES.items():
                raw = getattr(dut, probe).value
                if not raw.is_resolvable:
                    # An interrupt line to the CPU going X/Z is a defect, not a
                    # don't-care, so it is reported as a failure rather than
                    # resolved arbitrarily by int().
                    self._watch_unresolvable.append(f"{probe} unresolvable ({raw}) at {now}ns")
                    continue
                if int(raw) != 0:
                    self._watch_violations.append(f"{probe} asserted ({int(raw)}) at {now}ns")

    async def _count_ref(self, dut) -> None:
        """Count the clk_ref_i samples of the window and those with powergood_i 0."""
        while True:
            await RisingEdge(dut.clk_ref_i)
            self._watch_cycles += 1
            pg = dut.powergood_i.value
            if pg.is_resolvable and int(pg) == 0:
                self._watch_low_cycles += 1

    def _check_watch(self, label: str) -> None:
        assert self._watch_smc_cycles > self._watch_cycles > 0, (
            f"{label}: the continuous IRQ observer saw {self._watch_smc_cycles} clk_smc_i edges "
            f"over {self._watch_cycles} clk_ref_i edges, so 'no spurious IRQ' is unproven"
        )
        assert not self._watch_unresolvable, (
            f"{label}: IRQ aggregate(s) unresolvable during the "
            f"glitch/recovery window over {self._watch_smc_cycles} clk_smc_i "
            f"cycles: {self._watch_unresolvable[:8]}"
        )
        assert not self._watch_violations, (
            f"{label}: spurious IRQ assertion(s) observed during the "
            f"glitch/recovery window over {self._watch_smc_cycles} clk_smc_i "
            f"cycles: {self._watch_violations[:8]}"
        )

    # ---------------------------------------------------------------- window --
    async def _glitch_window(self, dut, idx: int, length: int) -> None:
        """One glitch of ``length`` clk_ref_i samples, its recovery and its ruling."""
        # S1: pre-glitch idle baseline (scoreboard: resolvable + all aggregates 0).
        baseline = await self._irq_sample(f"irq_baseline_{idx}")

        self._watch_cycles = 0
        self._watch_smc_cycles = 0
        self._watch_low_cycles = 0
        self._watch_violations = []
        self._watch_unresolvable = []
        # smc_powergood_glitch_cg samples the glitch and the recovery; the two idle
        # bookend samples stay outside the window. The gate moves on the falling
        # clk_ref_i edge, away from the edge its trackers are clocked by.
        await FallingEdge(dut.clk_ref_i)
        dut.tb_fcov_gate.value = 1
        cocotb.log.info("CTRL-FCOV-GATE: rise %d ps", get_sim_time("ps"))
        try:
            # S2: arm the continuous observer, then glitch powergood one clk_ref_i cycle later.
            watchers = [cocotb.start_soon(w(dut)) for w in (self._watch_irq, self._count_ref)]
            await FallingEdge(dut.clk_ref_i)
            await self._reset_item(f"pg_lo_{idx}", SmcResetOp.POWERGOOD_LO)
            # Bounded proof that the glitch reached the DUT.
            effect = await self._reset_item(
                f"pg_glitch_effect_{idx}",
                SmcResetOp.WAIT_STATE,
                expect_powergood_stable=0,
                expect_left_stable=True,
                timeout_ref_cycles=self.GLITCH_EFFECT_BOUND_REF_CYCLES,
            )

            # S3: IRQ SAMPLEs from inside the glitch hold.
            for i in range(self.GLITCH_IRQ_SAMPLES):
                await self._irq_sample(f"irq_mid_glitch_{idx}_{i}")
                await ClockCycles(dut.clk_ref_i, self.IRQ_SAMPLE_GAP_REF_CYCLES)

            # Exact gated state while power-good is not stable (SPEC: POR holds the
            # SMC functional resets asserted until power-good is stable).
            await self._reset_item(
                f"pg_mid_glitch_{idx}",
                SmcResetOp.RAW_SAMPLE,
                expect_powergood_stable=0,
                expect_rst_cold_stable_ref_clk_n=0,
                expect_rst_primary_ref_clk_n=0,
                expect_rst_primary_smc_clk_n=0,
                expect_left_stable=True,
            )

            # S4: hold the glitch up to the drawn length. The release is on a
            # falling edge, where the observer's count of low samples is settled.
            await FallingEdge(dut.clk_ref_i)
            while self._watch_low_cycles < length:
                await FallingEdge(dut.clk_ref_i)

            # Release powergood and keep sampling IRQ while recovery is in flight.
            await self._reset_item(f"pg_hi_{idx}", SmcResetOp.POWERGOOD_HI)
            for i in range(self.RECOVERY_IRQ_SAMPLES):
                await self._irq_sample(f"irq_recovering_{idx}_{i}")
                await ClockCycles(dut.clk_ref_i, self.IRQ_SAMPLE_GAP_REF_CYCLES)

            # S5: positive control for the recovered idle-IRQ leg -- prove the DUT
            # really came back (all five reset observables released), bounded.
            recovery = await self._reset_item(
                f"pg_recovered_{idx}",
                SmcResetOp.WAIT_STATE,
                expect_powergood_stable=1,
                expect_rst_cold_stable_ref_clk_n=1,
                expect_rst_primary_ref_clk_n=1,
                expect_rst_primary_smc_clk_n=1,
                expect_rst_wdt_smc_clk_n=1,
                timeout_ref_cycles=self.RECOVER_BOUND_REF_CYCLES,
            )
            await ClockCycles(dut.clk_ref_i, self.RECOVERED_HOLD_REF_CYCLES)
            await FallingEdge(dut.clk_ref_i)

            # S6: close the observation window and rule on it.
            for watcher in watchers:
                watcher.kill()
            self._check_watch(f"powergood glitch {idx + 1} + recovery")
            assert self._watch_low_cycles == length, (
                f"glitch {idx + 1}: powergood_i read 0 at {self._watch_low_cycles} "
                f"clk_ref_i samples, not at the drawn {length}"
            )
        finally:
            dut.tb_fcov_gate.value = 0
            cocotb.log.info("CTRL-FCOV-GATE: fall %d ps", get_sim_time("ps"))

        # S7: post-recovery idle IRQ, now that recovery is proven.
        recovered_item = await self._irq_sample(f"irq_recovered_{idx}")

        # Both bookends are consumed: resolvable, and the recovered aggregates
        # equal the pre-glitch baseline. A sample that is stored and never read
        # is not evidence ([NO-DUMMY-DEAD-CODE]).
        for item in (baseline, recovered_item):
            assert item.resolvable, f"{item.get_name()} IRQ sample unresolvable (X/Z): {item}"
        base = tuple(getattr(baseline, f) for f in IRQ_SAMPLE_FIELDS)
        recovered = tuple(getattr(recovered_item, f) for f in IRQ_SAMPLE_FIELDS)
        assert recovered == base, (
            "IRQ aggregates did not return to their pre-glitch values: baseline "
            f"{dict(zip(IRQ_SAMPLE_FIELDS, base))} vs recovered "
            f"{dict(zip(IRQ_SAMPLE_FIELDS, recovered))}"
        )
        cocotb.log.info(
            "CHK-IRQ-PG-GLITCH-NO-SPURIOUS: glitch %d of %d observed "
            "(powergood_stable=0, primary resets asserted) after %d ref cycles, "
            "powergood_i read 0 at %d clk_ref_i samples (drawn %d), "
            "recovery proven after %d ref cycles, %d dispatched SAMPLEs "
            "(1 baseline + %d mid-glitch + %d recovering + 1 recovered) and %d "
            "continuously observed clk_smc_i cycles with every IRQ aggregate "
            "resolvable and 0; drawn=seed %d glitch_length %d",
            idx + 1,
            len(self.glitch_lengths),
            effect.wait_ref_cycles,
            self._watch_low_cycles,
            length,
            recovery.wait_ref_cycles,
            2 + self.GLITCH_IRQ_SAMPLES + self.RECOVERY_IRQ_SAMPLES,
            self.GLITCH_IRQ_SAMPLES,
            self.RECOVERY_IRQ_SAMPLES,
            self._watch_smc_cycles,
            self.seed,
            length,
        )

    # ------------------------------------------------------------------ body --
    async def body(self) -> None:
        cocotb.log.info(
            "RAND-SEED: %d; RAND-DRAW: glitch lengths %s clk_ref_i samples "
            "(floor %d, de-glitch value %d, bucket %d)",
            self.seed,
            self.glitch_lengths,
            self.GLITCH_REF_CYCLES_MIN,
            self.GLITCH_REF_CYCLES_DEGLITCH,
            self.GLITCH_REF_CYCLES_MAX,
        )
        for idx, length in enumerate(self.glitch_lengths):
            await self._glitch_window(cocotb.top, idx, length)
