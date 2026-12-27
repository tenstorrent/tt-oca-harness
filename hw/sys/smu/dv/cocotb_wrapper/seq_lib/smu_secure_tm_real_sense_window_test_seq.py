# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_secure_tm_real_sense_window_test.

Spec: hw/sys/sep/doc/test_mode.adoc (TEST_EN latched when fuse sensing is done, cleared only by
chip reset), hw/sys/sep/doc/lifecycle_controller.adoc, doc/integrator/src/smu.adoc.
Port rows: hw/sys/smu/doc/port_table.adoc; response valid bit: hw/ip/efuse/doc/interface.adoc.

secure_tm_req_i is sampled into secure_tm_o when SEP fuse sensing completes and is cleared only
by a reset. Leg 1 latches a 1 from a strap held at 1. Leg 2 asserts a cold reset with the strap
still 1, requires secure_tm_o to read 0, drops the strap, and releases the reset. Over the whole
real sense that follows secure_tm_o is sampled every clk_smu_i and stays 0, including while the
strap pulses to 1 between two drawn response strobe counts. It stays 0 after sep_fuse_sense_done_o
rises with the strap at 0.

The seed draws the strobe count at which the strap rises and the later one at which it drops,
both below 255, so the pulse ends before the completion rise that follows the 256th strobe and
the strap is 0 at the rise. A run whose strap is still 1 at the rise logs a missed window and
does not claim the pulse leg.

The pulse leg also reads ``secure_tm_req_i`` at the wrapper input on each of its samples and
requires 1 on every one: a pulse that is not at the wrapper input port would otherwise read as
"secure_tm_o stays 0 while the strap is 1".

Leg 3 runs four more cold resets, each with a strap pulse placed against the first and the second
rising edge of the SEP wrapper clock after the wrapper's reset release, the two edges of the early
capture: a pulse that ends before the first edge, one that covers only the first, one that covers
only the second and one that covers both. The last two hold the strap into the sense, to response
strobe 64 and to response strobe 128. The early capture is a sampling event only with ``SEC_DIS``
asserted at the early capture point, which this leaf does not hold, and a strap change is not a
sampling event (``hw/sys/sep/doc/test_mode.adoc``, sampling table), so with the strap at 0 at the
completion rise ``secure_tm_o`` reads 0 on every ``clk_smu_i`` sample from the release to the 512
samples after the rise. The pulse is placed on the falling edges of the wrapper clock: the first
falling edge that reads the wrapper reset released is followed by the first capture edge.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from cocotb.utils import get_sim_time

CLEAR = "SEP_SECURE_TM_CLEAR_REAL"
NO_FOLLOW = "SEP_SECURE_TM_NO_EARLY_FOLLOW"
EARLY = "SEP_SECURE_TM_EARLY_CLEAR"
RESET_HOLD_REF_CYCLES = 64
RESET_LOW_BOUND = 20000
DONE_BOUND = 200000
STROBE_BOUND = 200000
STEP_CYCLES = 64
LEG1_SAMPLE_DELAY = 64
TAP_RESET_TCK = 16
MIN_WINDOW_SAMPLES = 1000
STROBE_RAISE_MIN = 1
STROBE_LOWER_MAX = 254
AFTER_EDGE_SAMPLES = 512
HOLD_SAMPLE_BOUND = 20000
RESET_DONE_BOUND = 200000
#: Leg 3: the four early positions, the SEP clock falling edges with the wrapper reset low before
#: an ends-before-first pulse rises and its width, and the bound on the wait for the wrapper reset
#: release.
EARLY_POSITIONS = ("ends_before_first", "covers_first_only", "covers_second_only", "covers_both")
#: The strap at the wrapper input each position must show: high on a rising edge before the
#: wrapper reset release, then on the first and on the second capture edge.
EARLY_STRAP = {
    "ends_before_first": (1, 0, 0),
    "covers_first_only": (0, 1, 0),
    "covers_second_only": (0, 0, 1),
    "covers_both": (0, 1, 1),
}
#: The response strobe at which a pulse still high after the second capture edge drops: one in the
#: first and one in the second third of the 256-word sense.
EARLY_DROP_STROBE = {"covers_second_only": 64, "covers_both": 128}
EARLY_PRE_EDGES = 1
EARLY_PULSE_EDGES = 1
SEP_RST_BOUND = 200000


class smu_secure_tm_real_sense_window_test_seq:
    """secure_tm_o over a cold reset and the real fuse sense that follows it."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.log = test.logger
        self.sb = test.env.scoreboard
        self.probe = test.fuse_probe
        self.stamps: dict[str, float] = {}
        self.sites: dict[str, dict] = {}
        self._hold_over = False
        self.seed = test.random_seed()
        self.rng = random.Random(self.seed)
        self.strobe_raise = 0
        self.strobe_lower = 0
        self.missed_window = False

    def _draw(self) -> None:
        self.strobe_raise = self.rng.randint(STROBE_RAISE_MIN, STROBE_LOWER_MAX - 1)
        self.strobe_lower = self.rng.randint(self.strobe_raise + 1, STROBE_LOWER_MAX)
        self.log.info(
            "SEED: RANDOM_SEED=%d drawn strobe_raise=%d strobe_lower=%d",
            self.seed,
            self.strobe_raise,
            self.strobe_lower,
        )

    def _drawn(self) -> str:
        return f"drawn strobe_raise={self.strobe_raise} strobe_lower={self.strobe_lower}"

    def _site(self, label: str, bound: int, unit: str) -> dict:
        rec = {"bound": bound, "unit": unit, "used": 0, "last": "none", "hit": False}
        self.sites[label] = rec
        return rec

    def _bit(self, name: str) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on this TB top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return int(val) & 1

    def _wrapper_strap(self) -> int:
        """``secure_tm_req_i`` at the wrapper input port, not the bench driver's own net."""
        val = self.dut.u_dut.secure_tm_req_i.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on u_dut.secure_tm_req_i: {val}")
        return int(val) & 1

    def _step(self, step: str, text: str) -> None:
        self.stamps[step] = get_sim_time("ns")
        self.log.info("STEP %s @%.1f ns: %s", step, self.stamps[step], text)

    def _strobes(self) -> int:
        return self.probe.resp_words["sep_efuse_shim"]

    @staticmethod
    def _expired(rec: dict) -> bool:
        return (not rec["hit"]) or rec["used"] > rec["bound"]

    def _timeout(self, label: str) -> None:
        rec = self.sites[label]
        self.log.info("TIMEOUT-PATH %s: bound=%d EXPIRED last=%s", label, rec["bound"], rec["last"])
        raise AssertionError(f"TIMEOUT {label} bound={rec['bound']} {rec['unit']} {rec['last']}")

    async def _wait_reset_done(self) -> None:
        rec = self._site("reset_done", RESET_DONE_BOUND, "clk_smu_i")
        for cycle in range(RESET_DONE_BOUND):
            rec["used"] = cycle
            rec["last"] = f"reset_done_set={self.cfg.reset_done.is_set()}"
            if self.cfg.reset_done.is_set():
                rec["hit"] = True
                return
            await RisingEdge(self.dut.clk_smu_i)
        self._timeout("reset_done")

    async def _wait_done_rise(self, label: str, rises_before: int) -> None:
        rec = self._site(label, DONE_BOUND, "clk_smu_i")
        for polls in range(DONE_BOUND // STEP_CYCLES):
            rec["used"] = polls * STEP_CYCLES
            rec["last"] = (
                f"done_rises={len(self.probe.rises['sep_fuse_sense_done_o'])} "
                f"resp_words={self._strobes()}"
            )
            if len(self.probe.rises["sep_fuse_sense_done_o"]) > rises_before:
                rec["hit"] = True
                return
            await ClockCycles(self.dut.clk_smu_i, STEP_CYCLES)
        rec["used"] = DONE_BOUND
        self._timeout(label)

    async def _hold_sampler(self) -> tuple[int, int]:
        """Sample secure_tm_o on every clk_smu_i edge until the hold ends."""
        rec = self.sites["reset_hold_samples"]
        samples = highs = 0
        for _ in range(HOLD_SAMPLE_BOUND):
            await RisingEdge(self.dut.clk_smu_i)
            if self._hold_over:
                rec["hit"] = True
                rec["last"] = f"samples={samples} highs={highs}"
                return samples, highs
            samples += 1
            highs += self._bit("tb_secure_tm")
            rec["used"] = samples
            rec["last"] = f"samples={samples} highs={highs}"
        self._timeout("reset_hold_samples")

    async def _tck_counter(self) -> None:
        rec = self.sites["tap_reset"]
        for count in range(TAP_RESET_TCK):
            await RisingEdge(self.dut.jtag_tck)
            rec["used"] = count + 1
            rec["last"] = f"tck_pulses={count + 1}"
        rec["hit"] = True

    async def _window(self, rises_before: int, base: int) -> dict:
        """Sample secure_tm_o on every clk_smu_i edge from the release until done rises."""
        dut = self.dut
        probe = self.probe
        done_rec = self.sites["done_rise_2"]
        raise_rec = self.sites["strobe_raise"]
        lower_rec = self.sites["strobe_lower"]
        samples = highs = pulse_samples = pulse_highs = pulse_strap_highs = 0
        strap_high = False
        raised = lowered = False
        for cycle in range(DONE_BOUND):
            await RisingEdge(dut.clk_smu_i)
            strobes = self._strobes() - base
            done_rec["used"] = cycle + 1
            done_rec["last"] = f"strobes={strobes} samples={samples}"
            if (
                self._bit("sep_fuse_sense_done_o")
                and len(probe.rises["sep_fuse_sense_done_o"]) > rises_before
            ):
                done_rec["hit"] = True
                if strap_high:
                    self.missed_window = True
                    dut.tb_secure_tm_req.value = 0
                    lower_rec.update(used=cycle + 1, last=f"strobes={strobes} at done", hit=True)
                    self.log.info(
                        "OBSERVED missed window: strap still 1 at the completion rise "
                        "strobes=%d %s",
                        strobes,
                        self._drawn(),
                    )
                break
            sample = self._bit("tb_secure_tm")
            samples += 1
            highs += sample
            if strap_high:
                pulse_samples += 1
                pulse_highs += sample
                pulse_strap_highs += self._wrapper_strap()
            if not raised and strobes >= self.strobe_raise:
                dut.tb_secure_tm_req.value = 1
                strap_high = raised = True
                raise_rec.update(used=cycle + 1, last=f"strobes={strobes}", hit=True)
                self._step("S5", f"strap raised at response strobe {strobes} ({self._drawn()})")
            if raised and not lowered and strobes >= self.strobe_lower:
                dut.tb_secure_tm_req.value = 0
                strap_high = False
                lowered = True
                lower_rec.update(used=cycle + 1, last=f"strobes={strobes}", hit=True)
        else:
            self._timeout("done_rise_2")
        for label, rec in (("strobe_raise", raise_rec), ("strobe_lower", lower_rec)):
            if not rec["hit"]:
                rec["used"] = DONE_BOUND
                rec["last"] = f"strobes={self._strobes() - base} at done"
                self._timeout(label)
        return {
            "samples": samples,
            "highs": highs,
            "pulse_samples": pulse_samples,
            "pulse_highs": pulse_highs,
            "pulse_strap_highs": pulse_strap_highs,
            "strobes": self._strobes() - base,
        }

    async def _cold_reset(self, label: str) -> None:
        """Assert the cold reset until the wrapper reset and the sense done read 0, then hold."""
        dut = self.dut
        dut.rst_cold_ni.value = 0
        dut.jtag_trst.value = 0
        for _ in range(RESET_LOW_BOUND):
            await RisingEdge(dut.clk_ref_i)
            if self._bit("sep_fuse_sense_done_o") == 0 and self._bit("obs_sep_rst_n_o") == 0:
                break
        else:
            raise AssertionError(f"TIMEOUT {label}: wrapper reset or sense done never read 0")
        await ClockCycles(dut.clk_ref_i, RESET_HOLD_REF_CYCLES)

    async def _place_early(self, position: str, state: dict) -> None:
        """Drive the strap against the two early capture edges on the SEP clock falling edges."""
        dut = self.dut
        clk = dut.obs_sep_clk_o
        low_edges = 0
        for _ in range(SEP_RST_BOUND):
            await FallingEdge(clk)
            if self._bit("obs_sep_rst_n_o"):
                break
            low_edges += 1
            if position == "ends_before_first":
                if low_edges == EARLY_PRE_EDGES:
                    dut.tb_secure_tm_req.value = 1
                elif low_edges == EARLY_PRE_EDGES + EARLY_PULSE_EDGES:
                    dut.tb_secure_tm_req.value = 0
        else:
            raise AssertionError(f"TIMEOUT leg 3 {position}: the wrapper reset never released")
        state["low_edges"] = low_edges
        if position == "ends_before_first" and low_edges < EARLY_PRE_EDGES + EARLY_PULSE_EDGES:
            raise AssertionError(
                f"leg 3 {position}: the wrapper reset released after {low_edges} SEP clock "
                "falling edges, too few to place the pulse before the first capture edge"
            )
        # The next rising edge is the first capture edge, the one after it the second.
        if position in ("covers_first_only", "covers_both"):
            dut.tb_secure_tm_req.value = 1
        await FallingEdge(clk)
        if position == "covers_first_only":
            dut.tb_secure_tm_req.value = 0
        elif position == "covers_second_only":
            dut.tb_secure_tm_req.value = 1
        await FallingEdge(clk)
        state["high"] = position in ("covers_second_only", "covers_both")
        state["placed"] = True

    async def _watch_early(self, position: str) -> tuple[int, int, int]:
        """The strap at the wrapper input before the release and on the two capture edges.

        Finds the two edges on its own, so a pulse ``_place_early`` puts against the wrong edge
        does not read as the position it was meant for. The wrapper reset releases on a rising
        edge, which is not a capture edge, so it is read on the falling edges in between.
        """
        clk = self.dut.obs_sep_clk_o
        before = 0
        for _ in range(SEP_RST_BOUND):
            await FallingEdge(clk)
            if self._bit("obs_sep_rst_n_o"):
                break
            await RisingEdge(clk)
            before |= self._wrapper_strap()
        else:
            raise AssertionError(f"TIMEOUT leg 3 {position}: the wrapper reset never released")
        await RisingEdge(clk)
        first = self._wrapper_strap()
        await RisingEdge(clk)
        return before, first, self._wrapper_strap()

    async def _early_leg(self, position: str) -> None:
        """One cold reset with the strap pulse at ``position``; grade secure_tm_o stays 0."""
        dut = self.dut
        probe = self.probe
        await self._cold_reset(f"leg 3 {position}")
        dut.tb_secure_tm_req.value = 0
        rises_before = len(probe.rises["sep_fuse_sense_done_o"])
        base = self._strobes()
        state = {"placed": False, "high": False, "low_edges": 0}
        dut.tb_fcov_gate.value = 1
        samples = 0
        drop_strobe = None
        try:
            dut.rst_cold_ni.value = 1
            dut.jtag_trst.value = 1
            place = cocotb.start_soon(self._place_early(position, state))
            watch = cocotb.start_soon(self._watch_early(position))
            tap = cocotb.start_soon(self.test.jtag_tap_reset(TAP_RESET_TCK))
            for _ in range(DONE_BOUND):
                await RisingEdge(dut.clk_smu_i)
                strobes = self._strobes() - base
                if (
                    self._bit("sep_fuse_sense_done_o")
                    and len(probe.rises["sep_fuse_sense_done_o"]) > rises_before
                ):
                    break
                samples += 1
                if self._bit("tb_secure_tm"):
                    raise AssertionError(
                        f"CHK-SEP-SECURE-TM-EARLY-CLEAR FAIL leg 3 {position}: secure_tm_o 1 at "
                        f"sample {samples} after the release, strobe {strobes}, strap "
                        f"{self._bit('tb_secure_tm_req')}, placed={state['placed']}"
                    )
                if state["placed"] and state["high"] and strobes >= EARLY_DROP_STROBE[position]:
                    dut.tb_secure_tm_req.value = 0
                    state["high"] = False
                    drop_strobe = strobes
            else:
                raise AssertionError(f"TIMEOUT leg 3 {position}: no completion rise")
            await place
            strap_seen = await watch
            await tap
            strap_at_rise = self._bit("tb_secure_tm_req")
            after_high = 0
            for _ in range(AFTER_EDGE_SAMPLES):
                await RisingEdge(dut.clk_smu_i)
                after_high += self._bit("tb_secure_tm")
        finally:
            dut.tb_fcov_gate.value = 0
        self.log.info(
            "CELL early_%s secure_tm_req_i before_release=%d first_edge=%d second_edge=%d "
            "samples=%d after_highs=%d strap_at_rise=%d sep_clk_edges_before_release=%d "
            "drop_strobe=%s",
            position,
            *strap_seen,
            samples,
            after_high,
            strap_at_rise,
            state["low_edges"],
            drop_strobe,
        )
        self.sb.expect_eq(
            f"leg 3 {position}: secure_tm_req_i before the release and on the two capture edges "
            "as placed, strap 0 at the completion rise, enough samples, secure_tm_o 0 on the 512 "
            "samples after the rise",
            (strap_seen, strap_at_rise, samples >= MIN_WINDOW_SAMPLES, after_high),
            (EARLY_STRAP[position], 0, True, 0),
            evidence=EARLY,
        )

    async def run(self) -> None:
        dut = self.dut
        sb = self.sb
        probe = self.probe

        self._step("S1", "setup: real sense, strap at 1 before the first cold reset")
        if "skip_fuse_sense" in cocotb.plusargs:
            raise AssertionError("+skip_fuse_sense is set; a real sense is required")
        self._draw()
        await self._wait_reset_done()
        await RisingEdge(dut.clk_smu_i)
        strap = self._bit("tb_secure_tm_req")
        self.log.info("CELL strap_before_first_reset tb_secure_tm_req=%d", strap)
        if strap != 1:
            raise AssertionError(f"tb_secure_tm_req={strap}, want 1 held through bring-up")

        self._step("S2", "leg 1: first done rise with the strap at 1")
        await self._wait_done_rise("done_rise_1", 0)
        await ClockCycles(dut.clk_smu_i, LEG1_SAMPLE_DELAY)
        leg1 = self._bit("tb_secure_tm")
        self.log.info(
            "CELL leg1_latched secure_tm_o=%d resp_words=%d",
            leg1,
            probe.resp_words["sep_efuse_shim"],
        )
        sb.expect_eq("secure_tm_o latched 1 by leg 1", leg1, 1, evidence=CLEAR)

        self._step("S3", "leg 2: cold reset with the strap still 1")
        reset_rec = self._site("sep_reset_low", RESET_LOW_BOUND, "clk_ref_i")
        self._site("reset_hold_samples", HOLD_SAMPLE_BOUND, "clk_smu_i")
        dut.rst_cold_ni.value = 0
        dut.jtag_trst.value = 0
        for cycle in range(RESET_LOW_BOUND):
            await RisingEdge(dut.clk_ref_i)
            done = self._bit("sep_fuse_sense_done_o")
            rst_n = self._bit("obs_sep_rst_n_o")
            reset_rec["used"] = cycle + 1
            reset_rec["last"] = f"sep_fuse_sense_done_o={done} obs_sep_rst_n_o={rst_n}"
            if done == 0 and rst_n == 0:
                reset_rec["hit"] = True
                break
        else:
            self._timeout("sep_reset_low")
        self._hold_over = False
        hold_task = cocotb.start_soon(self._hold_sampler())
        await ClockCycles(dut.clk_ref_i, RESET_HOLD_REF_CYCLES)
        self._hold_over = True
        hold_samples, hold_highs = await hold_task
        self.log.info(
            "CELL latched_1_cleared samples=%d highs=%d strap=%d",
            hold_samples,
            hold_highs,
            self._bit("tb_secure_tm_req"),
        )
        sb.expect_eq(
            "secure_tm_o reads 0 on every clk_smu_i sample of the cold-reset hold",
            (hold_samples > 0, hold_highs),
            (True, 0),
            evidence=CLEAR,
        )
        dut.tb_secure_tm_req.value = 0

        self._step("S4", "leg 2: release and sample secure_tm_o every clk_smu_i until done")
        rises_before = len(probe.rises["sep_fuse_sense_done_o"])
        base = self._strobes()
        self._site("tap_reset", TAP_RESET_TCK, "TCK")
        self._site("done_rise_2", DONE_BOUND, "clk_smu_i")
        self._site("strobe_raise", STROBE_BOUND, "clk_smu_i")
        self._site("strobe_lower", STROBE_BOUND, "clk_smu_i")
        # smu_secure_tm_window_cg samples from the release to the 512 samples after the
        # completion rise.
        dut.tb_fcov_gate.value = 1
        try:
            dut.rst_cold_ni.value = 1
            dut.jtag_trst.value = 1
            window_task = cocotb.start_soon(self._window(rises_before, base))
            tck_task = cocotb.start_soon(self._tck_counter())
            await self.test.jtag_tap_reset(TAP_RESET_TCK)
            await tck_task
            window = await window_task
            samples, highs = window["samples"], window["highs"]
            self.log.info("CELL strobes_at_done resp_words=%d (informational)", window["strobes"])
            self.log.info(
                "CELL stays_0_after_release_before_sample samples=%d highs=%d", samples, highs
            )
            sb.expect_eq(
                "secure_tm_o samples from release to done: enough, none high",
                (samples >= MIN_WINDOW_SAMPLES, highs),
                (True, 0),
                evidence=CLEAR,
            )
            self.log.info(
                "CELL strap_1_before_sample pulse_samples=%d highs=%d secure_tm_req_i_highs=%d %s",
                window["pulse_samples"],
                window["pulse_highs"],
                window["pulse_strap_highs"],
                self._drawn(),
            )
            if self.missed_window:
                self.log.info(
                    "CHK-SEP-SECURE-TM-NO-EARLY-FOLLOW: window missed, strap at 1 at the rise; "
                    "leg not claimed %s",
                    self._drawn(),
                )
            else:
                sb.expect_eq(
                    "pulse samples before done: some taken, secure_tm_req_i reads 1 at the "
                    f"wrapper on each, secure_tm_o high on none {self._drawn()}",
                    (
                        window["pulse_samples"] > 0,
                        window["pulse_strap_highs"] == window["pulse_samples"],
                        window["pulse_highs"],
                    ),
                    (True, True, 0),
                    evidence=NO_FOLLOW,
                )

            self._step("S6", "after the done rise with the strap at 0")
            after_high = 0
            for _ in range(AFTER_EDGE_SAMPLES):
                await RisingEdge(dut.clk_smu_i)
                after_high += self._bit("tb_secure_tm")
        finally:
            dut.tb_fcov_gate.value = 0
        self.log.info("CELL after_edge_strap_0 samples=%d highs=%d", AFTER_EDGE_SAMPLES, after_high)
        if not self.missed_window:
            sb.expect_eq(
                f"secure_tm_o samples after done with the strap at 0 {self._drawn()}",
                after_high,
                0,
                evidence=NO_FOLLOW,
            )

        self._step("S7", "leg 3: strap pulses against the two early capture edges")
        for position in EARLY_POSITIONS:
            await self._early_leg(position)

        self._step("S8", "timeout paths and ordered fence")
        for label, rec in self.sites.items():
            if not (0 < rec["bound"] < float("inf")) or not rec["last"] or rec["last"] == "none":
                raise AssertionError(f"TIMEOUT-PATH {label}: no finite bound or last state: {rec}")
            state = "EXPIRED" if self._expired(rec) else "ok"
            self.log.info(
                "TIMEOUT-PATH %s: bound=%d %s used=%d %s last=%s",
                label,
                rec["bound"],
                rec["unit"],
                rec["used"],
                state,
                rec["last"],
            )
        expired = sum(self._expired(rec) for rec in self.sites.values())
        self.log.info("CHK-TIMEOUT-PATHS: sites=%d expired=%d", len(self.sites), expired)
        sb.expect_eq("expired TIMEOUT-PATH records", expired, 0, evidence="CHK_TIMEOUT_PATHS")

        await RisingEdge(dut.clk_smu_i)
        self.log.info(
            "CELL final_strap_and_secure_tm tb_secure_tm_req=%d secure_tm_o=%d",
            self._bit("tb_secure_tm_req"),
            self._bit("tb_secure_tm"),
        )
        self.stamps["PASS"] = get_sim_time("ns")
        order = ["S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8", "PASS"]
        ordered = [self.stamps[b] > self.stamps[a] for a, b in zip(order, order[1:])]
        fence = "<".join(f"{k}@{self.stamps[k]:.1f}" for k in order)
        self.log.info("CHK-NONVAC: %s", fence)
        sb.expect_eq(
            "CHK-NONVAC ordered fence", ordered, [True] * len(ordered), evidence="CHK-NONVAC"
        )
