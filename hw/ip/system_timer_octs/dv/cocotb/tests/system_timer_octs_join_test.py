# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""System Timer OCTS secondary joining a running primary.

Expected behavior is the Synchronizing to a Running Primary, Load Guard and
Secondary Preset sections of ``../doc/architecture.adoc``. M is the primary's
preset, P the secondary's, and D the credit delay: the primary clocks from
the primary raising a credit pulse to the secondary updating its count on
it. The bench measures D on the pins, for the wire delays of each case.

One case per place the credit pulse raised with the load can arrive:

* inside the load guard — dropped, P = M + D;
* before the load — overwritten by the load, P = M + D;
* after the load guard — accepted, P = M + D - CREDIT_VAL.

Each case runs the same scenarios:

1. Unconnected — with the primary started and the wires held low, the
   secondary stays at zero with STATUS.SYNCED clear; credit pulses arriving
   before its first load leave it there.
2. Join — a match on the primary loads the secondary's preset and sets
   STATUS.SYNCED; from the credit pulse the case names, the two counts are
   equal in every clock.
3. Ignored load — with STATUS.SYNCED set, another match pulse on the wire
   changes nothing: the counts stay equal and a rewritten preset is not
   loaded.
4. RESYNC — STATUS.SYNCED clears and the secondary keeps tracking until the
   next match, which loads a preset written OFFSET counts away from the
   equal-count value; the secondary then runs exactly OFFSET ahead.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles
from system_timer_octs_base_test import (
    CREDIT_VAL,
    PRESET_PRIMARY,
    PRIMARY,
    SECONDARY,
    SYNC_LATENCY_CYCLES,
    SystemTimerOctsTb,
    random_seed,
)

# Primary clocks between reading the count and the count reaching a preset written after it:
# room for the register writes that set up the join.
PRESET_LEAD = 60 * CREDIT_VAL
# Clocks in which the two counts are compared after they are due to be equal.
TRACK = 4 * CREDIT_VAL
# How far from the equal-count value the RESYNC join loads the secondary.
OFFSET = 7
# The tb_top delay lines are sixteen taps deep.
WIRE_DELAY_MAX = 15
UNLOADED_PRESET = 0x5A5A_0000


@dataclass(frozen=True)
class JoinCase:
    name: str
    load_delay: int
    credit_delay: int
    load_guard: int
    # Whether the secondary accepts the credit pulse raised with the load.
    credit_accepted: bool


CASES = (
    JoinCase("credit inside the load guard", 0, 1, 3, credit_accepted=False),
    JoinCase("credit before the load", 2, 0, 3, credit_accepted=False),
    JoinCase("credit after the load guard", 0, 5, 3, credit_accepted=True),
)


def credit_delay(trace, start: int, what: str) -> int:
    """D: primary counts from a credit pulse rising to the secondary acting on it.

    The secondary restarts its consumed-credit count, ``secondary_cur_credits``, in the clock it
    acts on a credit pulse.
    """
    samples = trace.samples
    rises = trace.rises("cnt_credit", start)
    # The first pulse after the wires connect can reach the secondary cut short.
    assert len(rises) > 1, f"{what}: no whole credit pulse to measure the delay on"
    rose = rises[1]
    assert samples[rose].secondary_cur_credits != 0, f"{what}: the secondary was acting already"
    for i in range(rose + 1, min(rose + CREDIT_VAL, len(samples))):
        if samples[i].secondary_cur_credits == 0:
            return samples[i].primary - samples[rose].primary
    raise AssertionError(f"{what}: the secondary did not act on a credit pulse")


def check_equal(trace, first_count: int, offset: int, what: str) -> None:
    """From primary count ``first_count`` to the end of the trace: secondary = primary + offset."""
    window = [s for s in trace.samples if s.primary >= first_count]
    assert len(window) >= TRACK, f"{what}: {len(window)} clocks traced, {TRACK} needed"
    for sample in window:
        assert sample.secondary == sample.primary + offset, (
            f"{what}: primary 0x{sample.primary:x}, secondary 0x{sample.secondary:x}, "
            f"expected a difference of {offset}"
        )


def secondary_preset(case: JoinCase, match_from: int, delay: int) -> int:
    """P for a primary preset of ``match_from``."""
    return match_from + delay - (CREDIT_VAL if case.credit_accepted else 0)


async def run_case(tb: SystemTimerOctsTb, case: JoinCase) -> None:
    dut = tb.dut
    assert max(case.load_delay, case.credit_delay) <= WIRE_DELAY_MAX
    tb.log.info("=" * 70)
    tb.log.info(
        "CASE %s: load wire %d, credit wire %d, LOAD_GUARD %d",
        case.name,
        case.load_delay,
        case.credit_delay,
        case.load_guard,
    )
    tb.log.info("=" * 70)

    await tb.reset()
    tb.set_link(enable=False, load_delay=case.load_delay, credit_delay=case.credit_delay)
    await tb.configure(PRIMARY, preset=PRESET_PRIMARY)
    await tb.configure(SECONDARY, preset=UNLOADED_PRESET, load_guard=case.load_guard)
    trace = tb.watch()

    # ------------------------------------------------------------------
    tb.log.info("%s / 1: the secondary stays unloaded until a load reaches it", case.name)
    await tb.start_primary()
    # Past the delay lines, so the START load pulse never reaches the secondary.
    await ClockCycles(dut.clk_primary, WIRE_DELAY_MAX + 2 * CREDIT_VAL)
    tb.set_link(enable=True, load_delay=case.load_delay, credit_delay=case.credit_delay)
    connected = len(trace.samples)
    await ClockCycles(dut.clk_primary, 4 * CREDIT_VAL + SYNC_LATENCY_CYCLES)
    delay = credit_delay(trace, connected, case.name)
    assert all(s.secondary == 0 for s in trace.samples), (
        f"{case.name}: the secondary counted before its first load"
    )
    assert not trace.rises("sync_load_secondary"), f"{case.name}: a load reached the secondary"
    status = await tb.status(SECONDARY)
    assert (status.f.synced, status.f.running) == (0, 0), (
        f"{case.name}: STATUS 0x{status.val:x} before the first load"
    )
    tb.log.info("%s: unloaded secondary at zero through credit pulses, D = %d", case.name, delay)

    # ------------------------------------------------------------------
    tb.log.info("%s / 2: join the running primary", case.name)
    target = tb.credit_boundary(PRESET_PRIMARY, PRESET_LEAD)
    await tb.write_preset(SECONDARY, secondary_preset(case, target, delay))
    seen = len(trace.samples)
    match = await join_at(tb, trace, case, delay, 0, f"{case.name} join", target)
    loaded = next(s.secondary for s in trace.samples[seen:] if s.secondary != 0)
    assert loaded == secondary_preset(case, match, delay), (
        f"{case.name}: the secondary's first count is 0x{loaded:x}, "
        f"preset 0x{secondary_preset(case, match, delay):x}"
    )

    # ------------------------------------------------------------------
    tb.log.info("%s / 3: a synchronized secondary ignores a load", case.name)
    target = tb.credit_boundary(PRESET_PRIMARY, PRESET_LEAD)
    await tb.write_preset(SECONDARY, UNLOADED_PRESET)
    seen = len(trace.samples)
    match = await join_at(tb, trace, case, delay, 0, f"{case.name} ignored load", target)
    assert trace.rises("sync_load_secondary", seen), (
        f"{case.name}: the load pulse did not reach the secondary"
    )
    check_equal(
        trace_from(trace, seen), trace.samples[seen].primary, 0, f"{case.name} ignored load"
    )

    # ------------------------------------------------------------------
    tb.log.info("%s / 4: RESYNC, then a second join", case.name)
    target = tb.credit_boundary(PRESET_PRIMARY, PRESET_LEAD)
    await tb.write_preset(SECONDARY, secondary_preset(case, target, delay) + OFFSET)
    await tb.resync_secondary()
    status = await tb.status(SECONDARY)
    assert status.f.synced == 0, f"{case.name}: STATUS.SYNCED set after RESYNC"
    seen = len(trace.samples)
    match = await join_at(tb, trace, case, delay, OFFSET, f"{case.name} second join", target)
    before_load = [s for s in trace.samples[seen:] if s.primary < match]
    assert len(before_load) >= TRACK, f"{case.name}: RESYNC left no clocks before the load"
    for sample in before_load:
        assert sample.secondary == sample.primary, (
            f"{case.name}: after RESYNC and before the load, primary 0x{sample.primary:x}, "
            f"secondary 0x{sample.secondary:x}"
        )


def trace_from(trace, start: int):
    """The trace from sample ``start`` on."""
    return type(trace)(samples=trace.samples[start:])


async def join_at(tb, trace, case: JoinCase, delay: int, offset: int, what: str, match: int) -> int:
    """Commit ``match`` on the primary; check the pulse and that the counts converge."""
    seen = len(trace.samples)
    await tb.write_preset(PRIMARY, match)
    assert tb.count(PRIMARY) < match, f"{what}: preset 0x{match:x} committed after the count"
    # The credit pulse that makes the counts equal: the one raised with the load when the
    # secondary accepts it, the next one otherwise.
    equal_from = match + delay + (0 if case.credit_accepted else CREDIT_VAL)
    await tb.run_until(trace, equal_from + case.load_delay + TRACK, 2 * PRESET_LEAD)
    loads = trace.rises("sync_load", seen)
    assert len(loads) == 1, f"{what}: {len(loads)} sync_load pulses for one committed preset"
    at = trace.samples[loads[0]].primary
    assert at == match, f"{what}: sync_load rose with the count at 0x{at:x}, preset 0x{match:x}"
    check_equal(trace, equal_from, offset, what)
    status = await tb.status(SECONDARY)
    assert status.f.synced == 1, f"{what}: STATUS.SYNCED clear after the load"
    tb.log.info(
        "%s: M 0x%x, D %d, secondary %d ahead from primary count 0x%x on",
        what,
        match,
        delay,
        offset,
        equal_from,
    )
    return match


@cocotb.test()
async def system_timer_octs_join_test(dut) -> None:
    tb = SystemTimerOctsTb(dut, name="system_timer_octs_join_test")
    tb.log.info("seed=%d", random_seed())
    await tb.start()
    for case in CASES:
        await run_case(tb, case)
    tb.log.info("system_timer_octs_join_test PASSED")
