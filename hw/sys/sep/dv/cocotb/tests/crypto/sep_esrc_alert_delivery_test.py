# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An ESRC persistent failure raises the alert on PIC source 16, and W1C clears it.

no_cpu / +skip_fuse_sense / +esrc_noise_force. A short
health-test window plus stuck forced noise accumulates one failing
window and trips ``ALERT_THRESHOLD``. Proves ``MAIN_SM_STATUS.ALERT``,
``INTR_STATUS.PERSISTENT_FAILURE``, and ``sep_internal_interrupts[15]``
(PIC source 16), then leaves AlertHang, requires all three still at 1, and
W1C-clears both bits, which takes the bits and PIC source 16 to 0.
Health-test quality stays out of scope.

The same trip also reads the alert bookkeeping: ANY_FAIL_COUNT is denominated in
failing windows (sampled at every trip poll, it steps by one and passes through
each value below the threshold), REPCNT_TOTAL_FAILS and
ALERT_FAIL_COUNTS.REPCNT_FAIL_COUNT (when its baseline is below saturation)
rise above their pre-arm baseline and so
attribute the trip to the repetition lane,
HEALTH_TEST_STATUS and every per-generator status byte latch bit 0
(repetition; every lane is held at 0), and MAIN_SM_STATUS.ERR must stay 0
so PERSISTENT_FAILURE is attributable to AlertHang rather than to a counter or
state fault. The health tests run from reset on the stuck noise, so before the
sweep ``CTRL-HT-CLEAR`` disables them, cycles CTRL.MODULE_ENABLE 0 then 1 (read back
under ``CTRL-MODULE-OFF`` and ``CTRL-MODULE-ON``) so the alert counters can start the
trip below saturation, and W1C-clears every status latch they set since reset; the
trip re-enables them. ``CTRL-TRIP-BASELINE`` reads MAIN_SM_STATUS.ALERT and ERR,
HEALTH_TEST_STATUS and the generator bytes as 0 after the sweep and before the arm,
with no write to them in between, so a latch read 1 at the trip was set by the trip.
``INFO-HT-RSVD`` logs the reserved bits 1:2 and 6:7 of HEALTH_TEST_STATUS and of the
per-generator status bytes: the RDL allocates them and states no value. An opening
INTR_TEST sweep, before the trip, drives each interrupt source the RDL defines on its own, from ``INTR_STATUS`` = 0 and PIC source 16 at 0.
Each source must set only its own bit and clear on W1C, which leaves ``INTR_STATUS``
= 0 and PIC source 16 at 0. While the source is set with every enable set, PIC source
16 is graded 1: for ``PERSISTENT_FAILURE`` under ``CHK-INTR-TEST``, and for each other
source under ``CHK-INTR-TEST-PIC16`` (each ``INTR_ENABLE`` field "Enables the <cause>
interrupt", ``entropy_source.rdl``:173-208).

A pair walk follows the sweep, with every enable set. Each source is a target i once,
with a partner j != i; one INTR_TEST write sets both. A write of one to i leaves exactly
j set (``INTR_STATUS`` fields are woclr, ``entropy_source.rdl``:108-166; ``INTR_TEST``
fields are singlepulse, :212-262), and a write of one to j leaves ``INTR_STATUS`` = 0
and PIC source 16 at 0. While only j is set, PIC source 16 is graded 1 (the ESRC
interrupt is source 16, ``hw/sys/sep/doc/interrupts.adoc``:22-24, :110-112): under
``CHK-INTR-PAIR-W1C`` when j is ``PERSISTENT_FAILURE`` (entropy_source.rdl:193), and
under ``CHK-INTR-PAIR-PIC16`` for any other j (entropy_source.rdl:173-208). One pair
per seed has j = ``PERSISTENT_FAILURE``; the PASS line counts those pairs
(``pf_j_pairs``).

``CTRL-ALERT-ARM`` reads back ALERT_THRESHOLD, HEALTH_TEST_WINDOW_SIZE and
HEALTH_TEST_CTRL after the trip setup writes them; each must hold the written value.
``CTRL-PF-ENABLE`` reads INTR_ENABLE back as the PERSISTENT_FAILURE bit alone before
the trip. ``CTRL-MODULE-OFF`` reads CTRL.MODULE_ENABLE back as 0 before the alert
W1C, and ``CTRL-HT-OFF`` reads HEALTH_TEST_CTRL.ENABLE back as 0 before the
health-status W1C. A failing control fails the leaf.

Randomization (``SepSeededRng`` from the run seed): the order of the targets, the
target whose partner is ``PERSISTENT_FAILURE``, and the partner of every other target.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE
from seq_lib.sep_esrc_alert_seq import (
    ALERT_BIT,
    ALERT_FAIL_MAX,
    ALERT_MASK,
    ERR_BIT,
    ERR_MASK,
    GENERATOR_HEALTH_ADDR,
    HEALTH_RSVD_MASK,
    INTR_SOURCES,
    IRQ_AGG_IDX,
    PF_MASK,
    TRIP_THRESHOLD,
    TRIP_WINDOW,
    SepEsrcAlert,
)
from seq_lib.sep_esrc_bringup_seq import (
    ESRC_ALERT_THRESHOLD,
    ESRC_CTRL,
    ESRC_HEALTH_TEST_CTRL,
    ESRC_HEALTH_TEST_WINDOW_SIZE,
    ESRC_INTR_ENABLE,
)

_TRIP_TIMEOUT_CYCLES = 80_000
# entropy_source.rdl HEALTH_TEST_STATUS and GENERATOR_k_HEALTH_STATUS: repetition is bit 0.
_REP_BIT = 0x1
_TRIP_POLL_EVERY = 64


@pyuvm.test()
class sep_esrc_alert_delivery_test(sep_base_test):
    """A persistent failure sets ALERT and PIC source 16, and W1C clears both."""

    required_evidence = ("CHK-INTR-PAIR-W1C", "CHK-INTR-TEST-PIC16", "CHK-INTR-PAIR-PIC16")

    async def _check_arm(self, esrc: SepEsrcAlert) -> None:
        """CTRL-ALERT-ARM: each trip setup register reads back its written value."""
        want = {
            "ALERT_THRESHOLD": (ESRC_ALERT_THRESHOLD, TRIP_THRESHOLD),
            "HEALTH_TEST_WINDOW_SIZE": (ESRC_HEALTH_TEST_WINDOW_SIZE, TRIP_WINDOW),
            "HEALTH_TEST_CTRL": (
                ESRC_HEALTH_TEST_CTRL,
                ENTROPY_SOURCE.value("HEALTH_TEST_CTRL", ENABLE=0x7, REPETITION_LIMIT=5),
            ),
        }
        got = {}
        for reg, (addr, value) in want.items():
            mask = ENTROPY_SOURCE.mask(reg)
            got[reg] = (await esrc._rd(addr) & mask, value & mask)
        text = " ".join(f"{reg}=0x{rb:08x}/0x{wr:08x}" for reg, (rb, wr) in got.items())
        assert all(rb == wr for rb, wr in got.values()), f"CTRL-ALERT-ARM FAIL: read/written {text}"
        self.logger.info("CTRL-ALERT-ARM PASS: read/written %s", text)

    async def _check_field(
        self, esrc: SepEsrcAlert, tag: str, addr: int, reg: str, field: str, want: int
    ) -> None:
        """Read ``reg.field`` back and require ``want``; a mismatch fails the leaf."""
        meta = ENTROPY_SOURCE.fields(reg)[field]
        got = (await esrc._rd(addr) & meta["bm"]) >> meta["bp"]
        assert got == want, f"{tag} FAIL: {reg}.{field} reads 0x{got:x}, expected 0x{want:x}"
        self.logger.info("%s PASS: %s.%s reads 0x%x", tag, reg, field, got)

    async def _clear_reset_latches(self, esrc: SepEsrcAlert) -> None:
        """CTRL-HT-CLEAR: start the sweep and the trip from clear status latches.

        HEALTH_TEST_CTRL.ENABLE resets to 0x7 (entropy_source.rdl), so the health
        tests run on the stuck forced noise from reset and can latch
        INTR_STATUS.HEALTH_TEST_FAILED, HEALTH_TEST_STATUS and the per-generator
        status bytes before bring-up ends. "Disabling a test clears its state", so
        with ENABLE = 0 no fail signal re-drives a latch and W1C clears it. The
        trip re-enables the tests, so its bit-0 latch grades start from 0. Before
        the W1C, a CTRL.MODULE_ENABLE 0-to-1 cycle restarts the failure counts.
        """
        await esrc.disable_health_tests()
        await self._check_field(
            esrc, "CTRL-HT-OFF", ESRC_HEALTH_TEST_CTRL, "HEALTH_TEST_CTRL", "ENABLE", 0
        )
        # The reset-on tests saturate the 4-bit ALERT_FAIL_COUNTS lanes. A
        # CTRL.MODULE_ENABLE 0-to-1 transition restarts startup health testing
        # (hw/ip/entropy_source/doc/architecture.adoc:125) and the
        # <lane>_TOTAL_FAILS counts (entropy_source.rdl:821). The spec states no
        # clear of ALERT_FAIL_COUNTS, so the trip grades its rise only from a
        # baseline below saturation and does not grade the clear. With every
        # test off until the arm, no failure moves a count before the arm.
        await esrc.set_module_enable(0)
        await self._check_field(esrc, "CTRL-MODULE-OFF", ESRC_CTRL, "CTRL", "MODULE_ENABLE", 0)
        await esrc.set_module_enable(1)
        await self._check_field(esrc, "CTRL-MODULE-ON", ESRC_CTRL, "CTRL", "MODULE_ENABLE", 1)
        st = await esrc.read_intr()
        ht = await esrc.read_health_status()
        gen = await esrc.read_generator_health()
        self.logger.info(
            "INFO-HT-RESET-LATCH INTR_STATUS=0x%08x HEALTH_TEST_STATUS=0x%02x generators=%s",
            st,
            ht,
            [f"0x{v:02x}" for v in gen],
        )
        await esrc.w1c_intr_status(st)
        await esrc.w1c_health_status(ht)
        for addr, value in zip(GENERATOR_HEALTH_ADDR, gen):
            await esrc._wr(addr, value)
        st = await esrc.read_intr()
        ht = await esrc.read_health_status()
        gen = await esrc.read_generator_health()
        irq = self._irq_bit()
        text = (
            f"INTR_STATUS=0x{st:08x} HEALTH_TEST_STATUS=0x{ht:02x} "
            f"generators={[f'0x{v:02x}' for v in gen]} sep_internal_interrupts[{IRQ_AGG_IDX}]={irq}"
        )
        assert st == 0 and ht == 0 and not any(gen) and irq == 0, (
            f"CTRL-HT-CLEAR FAIL: after ENABLE=0 and W1C {text}, expected all 0"
        )
        self.logger.info("CTRL-HT-CLEAR PASS: after ENABLE=0 and W1C %s", text)

    def _check_any_fail_steps(self, trace: list[int]) -> None:
        """CHK-ANY-FAIL-WINDOWS: ANY_FAIL_COUNT steps by one failing window at a time.

        ``trace`` is the pre-arm value followed by one sample per trip poll; the
        last sample is the poll that saw the trip. A poll is shorter than one
        health-test window, so a window counter ("one count per health-test
        window in which any test failed", hw/ip/entropy_source/doc/architecture.adoc)
        changes by +1 between polls, while a counter of per-test failures jumps
        by the number of tests that failed in the window. An accepted passing
        window clears the count (entropy_source.rdl ALERT_SUMMARY_FAIL_COUNTS),
        so a drop to 0 before the trip is legal. From the last 0, every value
        1..THRESHOLD-1 must be seen by the poll that saw the trip.
        """
        last = len(trace) - 1
        zeros = [k for k in range(last) if trace[k] == 0]
        runs: list[str] = []
        for k, v in enumerate(trace):
            if k == 0 or v != trace[k - 1]:
                runs.append(str(v))
        text = "->".join(runs)
        assert zeros, (
            f"CTRL-ANY-FAIL-START FAIL: ANY_FAIL_COUNT never read 0 before the trip "
            f"(polls {text}); the failing-window run has no start to grade from"
        )
        self.logger.info(
            "CTRL-ANY-FAIL-START PASS: ANY_FAIL_COUNT read 0 at poll %d of %d", zeros[-1], last
        )
        bad = [
            (k, a, b)
            for k, (a, b) in enumerate(zip(trace, trace[1:]), start=1)
            if b != a and b != a + 1 and not (b == 0 and k < last)
        ]
        assert not bad, (
            f"CHK-ANY-FAIL-WINDOWS FAIL: ANY_FAIL_COUNT changed by other than +1 between "
            f"polls (poll, from, to) {bad}; polls {text}"
        )
        seen = set(trace[zeros[-1] :])
        missing = [v for v in range(1, TRIP_THRESHOLD) if v not in seen]
        assert not missing, (
            f"CHK-ANY-FAIL-WINDOWS FAIL: ANY_FAIL_COUNT skipped {missing} up to the trip; "
            f"polls {text}"
        )
        self.logger.info(
            "CHK-ANY-FAIL-WINDOWS PASS: ANY_FAIL_COUNT stepped +1 per change over %d polls "
            "and read each of 1..%d by the trip: %s",
            last,
            TRIP_THRESHOLD - 1,
            text,
        )

    def _irq_bit(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << IRQ_AGG_IDX)
        return (vec >> IRQ_AGG_IDX) & 1

    async def run_scenario(self) -> None:
        await self.bring_up_no_cpu()
        # Routing only: this leaf holds the raw noise at a constant below to
        # trip the persistent health-test failure, so a toggling generator is
        # the opposite of what it needs.
        await self.assert_noise_force_routed()
        esrc = SepEsrcAlert(self)

        sm = await esrc.read_main_sm()
        st = await esrc.read_intr()
        irq = self._irq_bit()
        assert (sm & ALERT_MASK) == 0 and (st & PF_MASK) == 0 and irq == 0, (
            f"CHK-NO-ALERT FAIL: already alert sm=0x{sm:08x} st=0x{st:08x} irq={irq}"
        )
        self.logger.info(
            "CHK-NO-ALERT PASS: MAIN_SM_STATUS.ALERT=0 INTR_STATUS.PF=0 "
            "sep_internal_interrupts[%d]=0 before the trip",
            IRQ_AGG_IDX,
        )

        await self._clear_reset_latches(esrc)

        # INTR_TEST drives each source independently of the block's functional
        # state. Sweep before the trip: INTR_STATUS bits are re-driven every cycle
        # from their live cause, so once a real health-test failure is latched the
        # matching bit cannot clear on W1C. From the clean pre-trip state each
        # source must set only its own bit and clear on W1C. Source 16 is graded 1
        # while each source is set.
        await esrc.enable_all_irq()
        proven: list[str] = []
        pf_sources = 0
        for name, bm in INTR_SOURCES:
            st0 = await esrc.read_intr()
            assert st0 == 0 and self._irq_bit() == 0, (
                f"CHK-INTR-TEST FAIL: INTR_STATUS=0x{st0:08x} or "
                f"sep_internal_interrupts[{IRQ_AGG_IDX}] high before the {name} pulse"
            )
            await esrc.pulse_intr_test(bm)
            st = await esrc.read_intr()
            irq = self._irq_bit()
            assert (st & bm) == bm, (
                f"CHK-INTR-TEST FAIL: {name} pulse left INTR_STATUS=0x{st:08x}, "
                f"expected bit 0x{bm:08x} set"
            )
            assert (st & ~bm & 0xFFFF_FFFF) == 0, (
                f"CHK-INTR-TEST FAIL: {name} pulse also set 0x{st & ~bm & 0xFFFF_FFFF:08x}; "
                f"sources are not independent"
            )
            if bm == PF_MASK:
                pf_sources += 1
                assert irq == 1, (
                    f"CHK-INTR-TEST FAIL: {name} set INTR_STATUS with its enable but "
                    f"sep_internal_interrupts[{IRQ_AGG_IDX}]=0"
                )
            else:
                assert irq == 1, (
                    f"CHK-INTR-TEST-PIC16 FAIL: {name} set INTR_STATUS with its enable but "
                    f"sep_internal_interrupts[{IRQ_AGG_IDX}]=0"
                )
                self.logger.info("CHK-INTR-TEST-PIC16 PASS: %s pic16=%d", name, irq)
            await esrc.w1c_intr_status(bm)
            st_after = await esrc.read_intr()
            irq_after = self._irq_bit()
            assert st_after == 0 and irq_after == 0, (
                f"CHK-INTR-TEST FAIL: {name} W1C left INTR_STATUS=0x{st_after:08x} "
                f"sep_internal_interrupts[{IRQ_AGG_IDX}]={irq_after}, expected both 0; "
                "a single-pulse source must not re-latch"
            )
            proven.append(name)
        assert pf_sources == 1, (
            f"CHK-INTR-TEST FAIL: the sweep graded PERSISTENT_FAILURE {pf_sources} times, "
            "expected 1"
        )
        self.logger.info(
            "CHK-INTR-TEST PASS: all %d INTR_TEST sources set only their own INTR_STATUS bit "
            "and cleared it on W1C with source 16 low; PERSISTENT_FAILURE raised source 16; "
            "pf_sources=%d: %s",
            len(proven),
            pf_sources,
            ", ".join(proven),
        )

        await self._pair_walk(esrc)

        await esrc.enable_persistent_irq()
        en = await esrc._rd(ESRC_INTR_ENABLE) & ENTROPY_SOURCE.mask("INTR_ENABLE")
        assert en == PF_MASK, (
            f"CTRL-PF-ENABLE FAIL: INTR_ENABLE reads 0x{en:08x}, expected only "
            f"PERSISTENT_FAILURE 0x{PF_MASK:08x}"
        )
        self.logger.info("CTRL-PF-ENABLE PASS: INTR_ENABLE reads 0x%08x", en)
        # ALERT, ERR and the health-status latches are sticky (entropy_source.rdl
        # MAIN_SM_STATUS, HEALTH_TEST_STATUS), and the sweep and the pair walk pulse
        # PERSISTENT_FAILURE and HEALTH_TEST_FAILED. With these read 0 here and no
        # write since CTRL-HT-CLEAR, a latch read 1 at the trip was set by the trip.
        sm = await esrc.read_main_sm()
        ht = await esrc.read_health_status()
        gen = await esrc.read_generator_health()
        text = (
            f"MAIN_SM_STATUS.ALERT={(sm & ALERT_MASK) >> ALERT_BIT} "
            f"MAIN_SM_STATUS.ERR={(sm & ERR_MASK) >> ERR_BIT} HEALTH_TEST_STATUS=0x{ht:02x} "
            f"generators={[f'0x{v:02x}' for v in gen]}"
        )
        assert (sm & (ALERT_MASK | ERR_MASK)) == 0 and ht == 0 and not any(gen), (
            f"CTRL-TRIP-BASELINE FAIL: {text} before the arm, expected all 0; a latch "
            "set before the trip makes the trip grades of it vacuous"
        )
        self.logger.info(
            "CTRL-TRIP-BASELINE PASS: %s before the arm, no write to them since CTRL-HT-CLEAR", text
        )
        # <lane>_TOTAL_FAILS clears only on a MODULE_ENABLE rising edge
        # (entropy_source.rdl), and nothing from CTRL-HT-CLEAR to the trip pulses
        # it, so the trip is attributed by the growth from this snapshot.
        totals_before = await esrc.read_total_fails()
        self.logger.info("CTRL-FAIL-ATTRIB-SNAPSHOT: totals before the arm %s", totals_before)
        # The health tests are off from CTRL-HT-CLEAR until the arm, so the alert
        # counters and ANY_FAIL_COUNT hold still here: the trip grades them against
        # this baseline.
        base_alert = await esrc.read_alert_fail_counts()
        any_trace = [await esrc.read_any_fail_count()]
        self.logger.info(
            "INFO-TRIP-BASELINE ANY_FAIL_COUNT=%d totals=%s alert counters=%s before the arm",
            any_trace[0],
            totals_before,
            base_alert,
        )
        await esrc.arm_failing_windows()
        await self._check_arm(esrc)

        dut = cocotb.top
        sm = st = 0
        irq = 0
        for cycle in range(_TRIP_TIMEOUT_CYCLES):
            dut.esrc_noise_ext_i.value = 0
            await RisingEdge(dut.clk_i)
            if cycle % _TRIP_POLL_EVERY != 0:
                continue
            any_trace.append(await esrc.read_any_fail_count())
            sm = await esrc.read_main_sm()
            st = await esrc.read_intr()
            irq = self._irq_bit()
            if (sm & ALERT_MASK) and (st & PF_MASK) and irq:
                break
        else:
            sampled = f"sm=0x{sm:08x} st=0x{st:08x} irq={irq}"
            assert sm & ALERT_MASK, (
                f"CHK-ALERT FAIL: no persistent trip in {_TRIP_TIMEOUT_CYCLES} cycles {sampled}"
            )
            assert st & PF_MASK, (
                f"CHK-PERSISTENT-FAILURE FAIL: INTR_STATUS.PERSISTENT_FAILURE=0, expected 1, "
                f"with MAIN_SM_STATUS.ALERT=1 after {_TRIP_TIMEOUT_CYCLES} cycles {sampled}"
            )
            raise AssertionError(
                f"CHK-PIC-16 FAIL: sep_internal_interrupts[{IRQ_AGG_IDX}] (PIC source 16)=0, "
                f"expected 1, with MAIN_SM_STATUS.ALERT=1 and INTR_STATUS.PERSISTENT_FAILURE=1 "
                f"after {_TRIP_TIMEOUT_CYCLES} cycles {sampled}"
            )
        self.logger.info("CHK-ALERT PASS: MAIN_SM_STATUS.ALERT=1 after threshold")
        self.logger.info("CHK-PERSISTENT-FAILURE PASS: INTR_STATUS.PERSISTENT_FAILURE=1")
        self.logger.info(
            "CHK-PIC-16 PASS: sep_internal_interrupts[%d] (PIC source 16)=1", IRQ_AGG_IDX
        )

        # PERSISTENT_FAILURE is the OR of the AlertHang trip, a main-FSM error and
        # a counter-integrity error. With ERR still 0 the bit is attributable to the
        # threshold trip proved above.
        assert (sm & ERR_MASK) == 0, (
            f"CHK-SM-ERR-ZERO FAIL: MAIN_SM_STATUS.ERR set at the trip (0x{sm:08x}), so "
            f"PERSISTENT_FAILURE is not attributable to AlertHang"
        )
        self.logger.info(
            "CHK-SM-ERR-ZERO PASS: MAIN_SM_STATUS.ERR=0 at the trip, so "
            "PERSISTENT_FAILURE came from the alert threshold"
        )

        self._check_any_fail_steps(any_trace)

        # entropy_source.rdl ALERT_SUMMARY_FAIL_COUNTS counts "consecutive
        # health-test windows containing any failure", so the counter is
        # denominated in failing WINDOWS. ALERT_FAIL_COUNTS counts the individual
        # per-test failures instead, so the sum of its lanes bounds
        # ANY_FAIL_COUNT from above. This read follows the trip poll by less than
        # one health-test window, so, as between two polls, the count is the
        # trip-poll value or one more.
        trip_cnt = any_trace[-1]
        any_fail = await esrc.read_any_fail_count()
        alert_counts = await esrc.read_alert_fail_counts()
        lane_pulses = sum(alert_counts.values())
        assert TRIP_THRESHOLD <= trip_cnt <= any_fail <= trip_cnt + 1, (
            f"CHK-ANY-FAIL-WINDOWS FAIL: ANY_FAIL_COUNT={any_fail} at the read after "
            f"the trip, trip poll read {trip_cnt}; expected >= {TRIP_THRESHOLD} and the "
            f"trip-poll value or one window more; per-lane pulses {alert_counts}"
        )
        assert lane_pulses >= any_fail, (
            f"CHK-ANY-FAIL-WINDOWS FAIL: per-lane fail pulses {lane_pulses} below "
            f"ANY_FAIL_COUNT={any_fail}; a failing window must carry at least one "
            f"failing lane ({alert_counts})"
        )
        self.logger.info(
            "CHK-ANY-FAIL-WINDOWS PASS: ANY_FAIL_COUNT=%d window(s) (trip poll %d, "
            ">= %d, at most +1), under %d per-lane fail pulses %s",
            any_fail,
            trip_cnt,
            TRIP_THRESHOLD,
            lane_pulses,
            alert_counts,
        )

        # Stuck noise with REPETITION_LIMIT=5 fails the repetition lane. Per
        # entropy_source.rdl two separate counters see that one pulse --
        # <lane>_TOTAL_FAILS counts since the last CTRL.MODULE_ENABLE rising
        # edge, and ALERT_FAIL_COUNTS counts for the current alert sequence only
        # -- so the total must cover the alert counter. The reverse does not
        # hold: an accepted passing window ends the alert sequence, so a lane's
        # alert counter can return to zero while its total keeps the history.
        # The trip grades each rise over the pre-arm baseline, not a value.
        totals = await esrc.read_total_fails()
        rep_growth = totals["REPCNT"] - totals_before["REPCNT"]
        assert rep_growth > 0, (
            f"CHK-FAIL-ATTRIB FAIL: REPCNT_TOTAL_FAILS grew by {rep_growth} "
            f"({totals_before['REPCNT']} -> {totals['REPCNT']}) from the arm to the trip "
            f"with stuck noise and REPETITION_LIMIT=5; the trip was not attributed to the "
            f"repetition test (totals={totals})"
        )
        if base_alert["REPCNT"] < ALERT_FAIL_MAX:
            assert alert_counts["REPCNT"] > base_alert["REPCNT"], (
                f"CHK-FAIL-ATTRIB FAIL: ALERT_FAIL_COUNTS.REPCNT_FAIL_COUNT="
                f"{alert_counts['REPCNT']} at the trip, not above {base_alert['REPCNT']} "
                f"before the arm, with stuck noise and REPETITION_LIMIT=5; the alert "
                f"sequence was not attributed to the repetition test "
                f"(alert counters {alert_counts})"
            )
            alert_grade = "graded"
        else:
            alert_grade = "saturated before the arm, logged"
        self.logger.info(
            "INFO-ALERT-REPCNT ALERT_FAIL_COUNTS.REPCNT_FAIL_COUNT %d before the arm, %d at "
            "the trip (%s)",
            base_alert["REPCNT"],
            alert_counts["REPCNT"],
            alert_grade,
        )
        for lane, alert_count in alert_counts.items():
            assert totals[lane] >= alert_count, (
                f"CHK-FAIL-ATTRIB FAIL: {lane}_TOTAL_FAILS={totals[lane]} below "
                f"ALERT_FAIL_COUNTS.{lane}_FAIL_COUNT={alert_count}; the two counters "
                f"take the same fail pulse"
            )
        self.logger.info(
            "CHK-FAIL-ATTRIB PASS: REPCNT_TOTAL_FAILS grew by %d from the arm; "
            "totals %s cover alert counters %s",
            rep_growth,
            totals,
            alert_counts,
        )

        # HEALTH_TEST_STATUS latches which tests failed and is W1C. The RDL
        # allocates repetition [0], APT [3], Markov high [4] and Markov low [5];
        # it states no value for bits 1:2 and 6:7, so they are logged only. The
        # twelve per-generator status registers carry the same allocation.
        # Every lane is held at 0, so every generator fails the repetition test
        # (CHK-FAIL-ATTRIB, REPCNT > 0): bit 0 must latch in the aggregate and in
        # each generator byte.
        ht_status = await esrc.read_health_status()
        assert ht_status & _REP_BIT, (
            "CHK-HT-STATUS FAIL: HEALTH_TEST_STATUS.HEALTH_STATUS bit 0 (repetition) not "
            f"latched while the alert was asserted (0x{ht_status:02x})"
        )
        gen_health = await esrc.read_generator_health()
        self.logger.info(
            "INFO-HT-RSVD graded=0 ht_rsvd=0x%02x gen_rsvd=%s",
            ht_status & HEALTH_RSVD_MASK,
            [f"0x{v & HEALTH_RSVD_MASK:02x}" for v in gen_health],
        )
        missing = [i for i, v in enumerate(gen_health) if not v & _REP_BIT]
        assert len(gen_health) == 12 and not missing, (
            "CHK-GEN-HEALTH FAIL: generator(s) "
            f"{missing} did not latch bit 0 (repetition) with every lane held at 0 "
            f"(bytes {[f'0x{v:02x}' for v in gen_health]}, aggregate 0x{ht_status:02x})"
        )
        self.logger.info(
            "CHK-GEN-HEALTH PASS: twelve per-generator health-status bytes %s latch "
            "bit 0 (repetition)",
            [f"0x{v:02x}" for v in gen_health],
        )
        self.logger.info(
            "INFO-HT-STATUS-LATCHED 0x%02x during the alert, bit 0 set; W1C is proven after "
            "AlertHang is left, where no new failure can re-latch it",
            ht_status,
        )

        await esrc.leave_alert_hang()
        await self._check_field(esrc, "CTRL-MODULE-OFF", ESRC_CTRL, "CTRL", "MODULE_ENABLE", 0)
        sm_before_w1c = await esrc.read_main_sm()
        st_before_w1c = await esrc.read_intr()
        irq_before_w1c = self._irq_bit()
        assert (sm_before_w1c & ALERT_MASK) and (st_before_w1c & PF_MASK) and irq_before_w1c, (
            f"CHK-W1C FAIL: MODULE_ENABLE=0 already cleared ALERT/PF/PIC source 16 "
            f"(sm=0x{sm_before_w1c:08x} st=0x{st_before_w1c:08x} irq={irq_before_w1c}); "
            "the W1C write would have been a no-op"
        )
        await esrc.w1c_alert()
        sm = await esrc.read_main_sm()
        st = await esrc.read_intr()
        irq = self._irq_bit()
        assert (sm & ALERT_MASK) == 0, f"CHK-W1C FAIL: MAIN_SM_STATUS.ALERT still 1 (0x{sm:08x})"
        assert (st & PF_MASK) == 0, (
            f"CHK-W1C FAIL: INTR_STATUS.PERSISTENT_FAILURE still 1 (0x{st:08x})"
        )
        assert irq == 0, "CHK-W1C FAIL: PIC source 16 still asserted"
        self.logger.info(
            "CHK-W1C PASS: ALERT, PERSISTENT_FAILURE and sep_internal_interrupts[%d] read 1 "
            "after MODULE_ENABLE=0 and 0 after the W1C",
            IRQ_AGG_IDX,
        )

        # entropy_source.rdl: HEALTH_TEST_CTRL.ENABLE "Disabling a test clears its
        # state", and HEALTH_TEST_STATUS is a sticky latch, "Write one to clear."
        # With every test disabled no fail signal can re-latch a bit, so the latch
        # still holds the trip bits before the write and reads 0 after it.
        await esrc.disable_health_tests()
        await self._check_field(
            esrc, "CTRL-HT-OFF", ESRC_HEALTH_TEST_CTRL, "HEALTH_TEST_CTRL", "ENABLE", 0
        )
        ht_live = await esrc.read_health_status()
        assert (ht_live & ht_status) == ht_status, (
            f"CHK-HT-STATUS FAIL: HEALTH_TEST_STATUS lost trip bits without a write "
            f"(0x{ht_status:02x} at the trip, 0x{ht_live:02x} after ENABLE=0)"
        )
        await esrc.w1c_health_status(ht_live)
        ht_cleared = await esrc.read_health_status()
        assert ht_cleared == 0, (
            f"CHK-HT-STATUS FAIL: W1C of 0x{ht_live:02x} with every health test "
            f"disabled reads 0x{ht_cleared:02x}, expected 0x00"
        )
        self.logger.info(
            "CHK-HT-STATUS PASS: HEALTH_STATUS latched 0x%02x at the trip, held 0x%02x "
            "after ENABLE=0, and W1C of every latched bit reads back 0x00",
            ht_status,
            ht_live,
        )

    async def _pair_walk(self, esrc: SepEsrcAlert) -> None:
        """CHK-INTR-PAIR-W1C: each target i clears alone from a pair {i, j} set by INTR_TEST."""
        rng = SepSeededRng(self.random_seed())
        targets = list(INTR_SOURCES)
        rng.shuffle(targets)
        pf = next(src for src in INTR_SOURCES if src[1] == PF_MASK)
        pf_target = rng.choice([src for src in INTR_SOURCES if src != pf])
        pairs: list[str] = []
        pf_j_pairs = 0
        for i_name, bi in targets:
            j_name, bj = (
                pf
                if (i_name, bi) == pf_target
                else rng.choice([src for src in INTR_SOURCES if src[1] != bi])
            )
            tag = f"i={i_name} j={j_name}"
            st0 = await esrc.read_intr()
            assert st0 == 0 and self._irq_bit() == 0, (
                f"CHK-INTR-PAIR-W1C FAIL: {tag} INTR_STATUS=0x{st0:08x} or source 16 high "
                "before the pair"
            )
            await esrc.pulse_intr_test(bi | bj)
            st_pair = await esrc.read_intr()
            assert st_pair == bi | bj, (
                f"CHK-INTR-PAIR-W1C FAIL: {tag} INTR_TEST of both left "
                f"INTR_STATUS=0x{st_pair:08x}, expected 0x{bi | bj:08x}"
            )
            await esrc.w1c_intr_status(bi)
            st_j = await esrc.read_intr()
            irq_j = self._irq_bit()
            assert st_j == bj, (
                f"CHK-INTR-PAIR-W1C FAIL: {tag} W1C of i left INTR_STATUS=0x{st_j:08x}, "
                f"expected only j 0x{bj:08x}"
            )
            if bj == PF_MASK:
                pf_j_pairs += 1
                assert irq_j == 1, (
                    f"CHK-INTR-PAIR-W1C FAIL: {tag} PERSISTENT_FAILURE set alone with its enable "
                    f"but sep_internal_interrupts[{IRQ_AGG_IDX}]=0"
                )
            else:
                assert irq_j == 1, (
                    f"CHK-INTR-PAIR-PIC16 FAIL: {tag} j set alone with its enable but "
                    f"sep_internal_interrupts[{IRQ_AGG_IDX}]=0"
                )
                self.logger.info("CHK-INTR-PAIR-PIC16 PASS: %s pic16=%d", tag, irq_j)
            await esrc.w1c_intr_status(bj)
            st_end = await esrc.read_intr()
            irq_end = self._irq_bit()
            assert st_end == 0 and irq_end == 0, (
                f"CHK-INTR-PAIR-W1C FAIL: {tag} W1C of j left INTR_STATUS=0x{st_end:08x} "
                f"sep_internal_interrupts[{IRQ_AGG_IDX}]={irq_end}, expected both 0"
            )
            pairs.append(f"{i_name}/{j_name}")
        assert pf_j_pairs >= 1, "CHK-INTR-PAIR-W1C FAIL: no pair had j = PERSISTENT_FAILURE"
        self.logger.info(
            "CHK-INTR-PAIR-W1C PASS: %d targets each cleared alone from its pair, then the "
            "partner cleared INTR_STATUS to 0 and dropped source 16; pf_j_pairs=%d pairs=%s",
            len(pairs),
            pf_j_pairs,
            ",".join(pairs),
        )
