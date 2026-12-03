# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""System Timer OCTS restart by a repeated TIMER_START.

A primary and a secondary run in sync from a first START. Both get a new
preset, and the primary gets a second START while one of its pulses is in
flight:

1. ``system_timer_octs_restart_during_credit`` — the START lands while
   ``cnt_credit`` is high.
2. ``system_timer_octs_restart_during_sync_load`` — the START lands while the
   first START's ``sync_load`` is still high.
3. ``system_timer_octs_restart_during_sync_load_slow_secondary`` — as 2, with
   the secondary clock at twice the primary period and STEP 2.

In all, the primary keeps counting until the pulse ends, then reloads its
preset on the cycle it raises ``sync_load``, and the secondary reloads the
new preset and tracks the primary within the synchronizer latency. After a
sync-load pulse, ``sync_load`` stays low for at least PULSE_WIDTH primary
cycles before it rises again.

Wide pulses (PULSE_WIDTH close to CREDIT_VAL) leave room for the AXI writes
to land inside a pulse.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, with_timeout
from system_timer_octs_base_test import (
    DEFAULT_CLK_PERIOD_NS,
    PORTS,
    PRESET_PRIMARY,
    PRIMARY,
    REG,
    SECONDARY,
    STEP,
    SYNC_LATENCY_CYCLES,
    ClockPair,
    SystemTimerOctsTb,
    random_seed,
)

CREDIT_VAL = 128
PULSE_WIDTH = 96
RESTART_PRESET = 0x1_0000_0040
TRACK_SAMPLES = 50


async def set_presets(tb: SystemTimerOctsTb, preset: int) -> None:
    """Write ``preset`` to both instances concurrently."""

    async def one(port: str) -> None:
        await tb.write(port, REG.TIMER_PRESET_LO_REG_ADDR, preset & 0xFFFF_FFFF)
        await tb.write(port, REG.TIMER_PRESET_HI_REG_ADDR, preset >> 32)

    tasks = [cocotb.start_soon(one(port)) for port in PORTS]
    for task in tasks:
        await task


async def next_rise(tb: SystemTimerOctsTb, signal, cycles: int) -> int | None:
    """Return at the primary falling edge after ``signal`` rises, with the primary cycles it
    was low before rising, or None after ``cycles``."""
    low = 0
    for _ in range(cycles):
        await FallingEdge(tb.dut.clk_primary)
        if int(signal.value):
            if low:
                return low
        else:
            low += 1
    return None


async def start_in_sync(tb: SystemTimerOctsTb, secondary_step: int) -> None:
    """Configure both instances with wide pulses, START the primary, wait for the load."""
    dut = tb.dut
    for port in PORTS:
        await tb.configure(
            port,
            preset=PRESET_PRIMARY,
            credit_val=CREDIT_VAL,
            pulse_width=PULSE_WIDTH,
            step=secondary_step if port == SECONDARY else STEP,
        )
    rise = cocotb.start_soon(
        with_timeout(RisingEdge(dut.sync_load), 200 * tb.clocks.primary_ns, "ns")
    )
    await tb.start_primary()
    await rise
    await ClockCycles(dut.clk_secondary, SYNC_LATENCY_CYCLES)
    secondary = tb.count(SECONDARY)
    assert secondary >= PRESET_PRIMARY, (
        f"secondary count 0x{secondary:x} below the first preset 0x{PRESET_PRIMARY:x}"
    )


async def restart(tb: SystemTimerOctsTb, pulse, what: str) -> None:
    """Second START while ``pulse`` is high; check the reload and the resync."""
    dut = tb.dut
    await set_presets(tb, RESTART_PRESET)
    await tb.start_primary()
    assert int(pulse.value) == 1, f"START did not land inside the {what} pulse"
    early = tb.count(PRIMARY)

    low = await next_rise(tb, dut.sync_load, 4 * CREDIT_VAL)
    at_rise = tb.count(PRIMARY)
    await ClockCycles(dut.clk_secondary, SYNC_LATENCY_CYCLES)

    # The synchronizer latency, in primary cycles.
    tolerance = SYNC_LATENCY_CYCLES * tb.clocks.secondary_ns // tb.clocks.primary_ns
    for primary, secondary in await tb.sample_counts(TRACK_SAMPLES, 5, 30, random):
        diff = primary - secondary
        assert secondary >= RESTART_PRESET and -CREDIT_VAL <= diff <= tolerance, (
            f"after a START during {what}: primary 0x{primary:x}, secondary 0x{secondary:x}"
            f" (difference {diff}); the secondary did not reload 0x{RESTART_PRESET:x}"
        )
    assert low is not None, f"no sync_load pulse after a START during {what}"
    if pulse is dut.sync_load:
        assert low >= PULSE_WIDTH, (
            f"sync_load low for {low} cycle(s) between the two pulses, under {PULSE_WIDTH}"
        )
    assert early < RESTART_PRESET, (
        f"primary reloaded 0x{early:x} while the {what} pulse was in flight"
    )
    assert at_rise == RESTART_PRESET, (
        f"primary count 0x{at_rise:x} when sync_load rose, expected 0x{RESTART_PRESET:x}"
    )
    tb.log.info("START during %s: reloaded on sync_load, secondary in sync", what)


async def setup(
    dut, name: str, clocks: ClockPair | None = None, secondary_step: int = STEP
) -> SystemTimerOctsTb:
    tb = SystemTimerOctsTb(dut, name=name)
    seed = random_seed()
    random.seed(seed)
    tb.log.info("seed=%d", seed)
    await tb.start(clocks)
    await start_in_sync(tb, secondary_step)
    return tb


@cocotb.test()
async def system_timer_octs_restart_during_credit(dut) -> None:
    tb = await setup(dut, "system_timer_octs_restart_during_credit")
    await with_timeout(RisingEdge(dut.cnt_credit), 4 * CREDIT_VAL * tb.clocks.primary_ns, "ns")
    await restart(tb, dut.cnt_credit, "credit")


@cocotb.test()
async def system_timer_octs_restart_during_sync_load(dut) -> None:
    tb = await setup(dut, "system_timer_octs_restart_during_sync_load")
    assert int(dut.sync_load.value) == 1, "first sync_load pulse already over"
    await restart(tb, dut.sync_load, "sync-load")


@cocotb.test()
async def system_timer_octs_restart_during_sync_load_slow_secondary(dut) -> None:
    tb = await setup(
        dut,
        "system_timer_octs_restart_during_sync_load_slow_secondary",
        ClockPair(primary_ns=DEFAULT_CLK_PERIOD_NS, secondary_ns=2 * DEFAULT_CLK_PERIOD_NS),
        secondary_step=2,
    )
    assert int(dut.sync_load.value) == 1, "first sync_load pulse already over"
    await restart(tb, dut.sync_load, "sync-load")
