# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""System Timer OCTS secondary with a STEP that does not divide CREDIT_VAL.

Expected behavior is the Counting and Synchronization section of
``../doc/architecture.adoc``: a secondary adds STEP each clock while credits
remain, and the last step of a credit window adds only the credits left, so
its count never passes the value the next credit edge sets.

On equal clocks the secondary spends each window's credits before the next
credit edge. One case per STEP, with CREDIT_VAL 10:

* STEP 3 and 4 — the window ends on a short step of CREDIT_VAL mod STEP;
* STEP 12 — larger than CREDIT_VAL, so every step is cut to CREDIT_VAL.

Each case checks over many windows that the secondary count never decreases
and that every per-clock change is 0, a full step or the short last step.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, with_timeout
from system_timer_octs_base_test import (
    CREDIT_VAL,
    PRESET_PRIMARY,
    PRIMARY,
    SECONDARY,
    SystemTimerOctsTb,
)

STEPS = (3, 4, 12)
WINDOWS = 30


async def check_step(tb: SystemTimerOctsTb, step: int) -> None:
    dut = tb.dut
    await tb.reset()
    await tb.configure(PRIMARY, preset=PRESET_PRIMARY)
    await tb.configure(SECONDARY, preset=PRESET_PRIMARY, step=step)
    await tb.start_primary()
    await with_timeout(RisingEdge(dut.sync_load), 200 * tb.clocks.primary_ns, "ns")
    await ClockCycles(dut.clk_secondary, 4 * CREDIT_VAL)

    full = min(step, CREDIT_VAL)
    last = CREDIT_VAL % full or full
    allowed = {0, full, last}

    await FallingEdge(dut.clk_secondary)
    previous = tb.count(SECONDARY)
    seen = set()
    for _ in range(WINDOWS * CREDIT_VAL):
        await FallingEdge(dut.clk_secondary)
        current = tb.count(SECONDARY)
        delta = current - previous
        assert delta >= 0, (
            f"STEP {step}: secondary count moved back by {-delta}, "
            f"from 0x{previous:x} to 0x{current:x}"
        )
        assert delta in allowed, (
            f"STEP {step}: secondary moved by {delta} in one clock, expected one of {allowed}"
        )
        seen.add(delta)
        previous = current
    assert last in seen, f"STEP {step}: the short last step of {last} never occurred"
    tb.log.info("STEP %d, CREDIT_VAL %d: per-clock changes %s", step, CREDIT_VAL, sorted(seen))


@cocotb.test()
async def system_timer_octs_step_test(dut) -> None:
    tb = SystemTimerOctsTb(dut, name="system_timer_octs_step_test")
    await tb.start()
    for step in STEPS:
        tb.log.info("=" * 70)
        tb.log.info("STEP %d with CREDIT_VAL %d", step, CREDIT_VAL)
        tb.log.info("=" * 70)
        await check_step(tb, step)
