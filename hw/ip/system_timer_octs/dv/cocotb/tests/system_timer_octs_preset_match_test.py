# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""System Timer OCTS primary: START once, then sync-load on a preset match.

Expected behavior is the Counting and Synchronization and the Pulse
Generation and Clock Crossing sections of ``../doc/architecture.adoc``.

Scenarios:

1. START — one ``sync_load`` pulse of PULSE_WIDTH clocks; from then on the
   count advances by one per clock and ``cnt_credit`` rises every CREDIT_VAL
   counts from the START preset.
2. Second START — with a preset the count has already passed committed, a
   second START raises no ``sync_load`` pulse and does not move the count or
   the credit interval.
3. Match — a future preset on a credit boundary raises one ``sync_load``
   pulse, PULSE_WIDTH wide, in the cycle the count equals it, together with a
   credit pulse; the count is not reloaded and the credit interval keeps its
   phase.
4. Low half only — a new TIMER_PRESET_LO without a TIMER_PRESET_HI write
   raises no pulse when the count passes the new value.
5. One match per commit — a committed preset between two credit pulses
   raises one pulse at that count, and none after it.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from system_timer_octs_base_test import (
    PRESET_PRIMARY,
    PRIMARY,
    REG,
    SystemTimerOctsTb,
    random_seed,
)

# Primary clocks between reading the count and the count reaching a preset written after it:
# room for the two register writes that commit the preset.
# CTRL fields off their reset values, so a CTRL write that does not land shows in the pulse
# width and the credit interval.
CREDIT_VAL = 12
PULSE_WIDTH = 3
LOAD_GUARD = 6

PRESET_LEAD = 40 * CREDIT_VAL
# Clocks watched after an event for a pulse that must not come.
QUIET = 6 * CREDIT_VAL
OFF_BOUNDARY = 4


def check_primary(trace, start_index: int, what: str) -> None:
    """From ``start_index`` on: one count per clock, a credit pulse every CREDIT_VAL counts."""
    samples = trace.samples
    for i in range(start_index + 1, len(samples)):
        assert samples[i].primary == samples[i - 1].primary + 1, (
            f"{what}: primary count went 0x{samples[i - 1].primary:x} -> 0x{samples[i].primary:x}"
        )
    credits = [samples[i].primary for i in trace.rises("cnt_credit", start_index)]
    assert credits, f"{what}: no credit pulse"
    for count in credits:
        assert (count - PRESET_PRIMARY) % CREDIT_VAL == 0, (
            f"{what}: credit pulse rose at count 0x{count:x}, not a whole number of "
            f"{CREDIT_VAL}-count intervals from the START preset 0x{PRESET_PRIMARY:x}"
        )
    for earlier, later in zip(credits, credits[1:]):
        assert later - earlier == CREDIT_VAL, (
            f"{what}: credit pulses at counts 0x{earlier:x} and 0x{later:x}"
        )


@cocotb.test()
async def system_timer_octs_preset_match_test(dut) -> None:
    tb = SystemTimerOctsTb(dut, name="system_timer_octs_preset_match_test")
    tb.log.info("seed=%d", random_seed())

    await tb.start()
    tb.set_link(enable=False)
    await tb.configure(
        PRIMARY,
        preset=PRESET_PRIMARY,
        credit_val=CREDIT_VAL,
        pulse_width=PULSE_WIDTH,
        load_guard=LOAD_GUARD,
    )
    trace = tb.watch()

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 1: START raises one sync_load pulse and starts the count")
    tb.log.info("=" * 70)
    await tb.start_primary()
    await ClockCycles(dut.clk_primary, QUIET)
    loads = trace.rises("sync_load")
    assert len(loads) == 1, f"{len(loads)} sync_load pulses after START, expected 1"
    started = loads[0]
    width = trace.width("sync_load", started)
    assert width == PULSE_WIDTH, f"START sync_load pulse {width} clocks wide, not {PULSE_WIDTH}"
    check_primary(trace, started, "after START")
    tb.log.info(
        "START: sync_load rose with the count at 0x%x, %d wide",
        trace.samples[started].primary,
        width,
    )

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 2: a second START is ignored")
    tb.log.info("=" * 70)
    assert tb.count(PRIMARY) > PRESET_PRIMARY, "the count has not passed the START preset"
    await tb.write_preset(PRIMARY, PRESET_PRIMARY)
    await tb.start_primary()
    await ClockCycles(dut.clk_primary, QUIET)
    loads = trace.rises("sync_load")
    assert len(loads) == 1, (
        f"{len(loads) - 1} sync_load pulse(s) after a second START with a passed preset"
    )
    check_primary(trace, started, "after a second START")
    tb.log.info("second START: no sync_load pulse, count and credit interval undisturbed")

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 3: the count reaching a committed preset raises one sync_load pulse")
    tb.log.info("=" * 70)
    match = tb.credit_boundary(PRESET_PRIMARY, PRESET_LEAD, CREDIT_VAL)
    await tb.write_preset(PRIMARY, match)
    assert tb.count(PRIMARY) < match, f"preset 0x{match:x} was committed after the count passed it"
    await tb.run_until(trace, match + QUIET, PRESET_LEAD + 2 * QUIET)
    loads = trace.rises("sync_load")
    assert len(loads) == 2, f"{len(loads) - 1} sync_load pulse(s) for one committed preset"
    at = trace.samples[loads[1]].primary
    assert at == match, f"sync_load rose with the count at 0x{at:x}, preset 0x{match:x}"
    width = trace.width("sync_load", loads[1])
    assert width == PULSE_WIDTH, f"match sync_load pulse {width} clocks wide, not {PULSE_WIDTH}"
    assert (
        trace.samples[loads[1]].cnt_credit == 1 and trace.samples[loads[1] - 1].cnt_credit == 0
    ), f"no credit pulse rose with the sync_load pulse at count 0x{match:x}"
    check_primary(trace, started, "after a preset match")
    tb.log.info("match: sync_load rose at count 0x%x with a credit pulse, %d wide", at, width)

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 4: a preset low half without the high half is not compared")
    tb.log.info("=" * 70)
    uncommitted = tb.credit_boundary(PRESET_PRIMARY, PRESET_LEAD, CREDIT_VAL)
    await tb.write(PRIMARY, REG.TIMER_PRESET_LO_REG_ADDR, uncommitted & 0xFFFF_FFFF)
    low = await tb.read(PRIMARY, REG.TIMER_PRESET_LO_REG_ADDR)
    assert low == uncommitted & 0xFFFF_FFFF, (
        f"TIMER_PRESET_LO read back 0x{low:x} after the write of 0x{uncommitted & 0xFFFF_FFFF:x}"
    )
    assert tb.count(PRIMARY) < uncommitted, "the low half was written after the count passed it"
    await tb.run_until(trace, uncommitted + QUIET, PRESET_LEAD + 2 * QUIET)
    loads = trace.rises("sync_load")
    assert len(loads) == 2, (
        f"sync_load pulsed at count 0x{trace.samples[loads[-1]].primary:x} "
        f"with only TIMER_PRESET_LO written"
    )
    tb.log.info("no sync_load pulse when the count passed the uncommitted 0x%x", uncommitted)

    # ------------------------------------------------------------------
    tb.log.info("=" * 70)
    tb.log.info("TEST 5: each TIMER_PRESET_HI write allows one match")
    tb.log.info("=" * 70)
    match = tb.credit_boundary(PRESET_PRIMARY, PRESET_LEAD, CREDIT_VAL) + OFF_BOUNDARY
    await tb.write_preset(PRIMARY, match)
    assert tb.count(PRIMARY) < match, f"preset 0x{match:x} was committed after the count passed it"
    await tb.run_until(trace, match + 3 * QUIET, PRESET_LEAD + 5 * QUIET)
    loads = trace.rises("sync_load")
    assert len(loads) == 3, f"{len(loads) - 2} sync_load pulse(s) for the second committed preset"
    at = trace.samples[loads[2]].primary
    assert at == match, f"sync_load rose with the count at 0x{at:x}, preset 0x{match:x}"
    check_primary(trace, started, "after a match between credit pulses")
    status = await tb.status(PRIMARY)
    assert status.f.synced == 0, "STATUS.SYNCED set on a primary"
    tb.log.info("one sync_load pulse at count 0x%x, none in the %d clocks after", at, 3 * QUIET)

    tb.log.info("system_timer_octs_preset_match_test PASSED")
