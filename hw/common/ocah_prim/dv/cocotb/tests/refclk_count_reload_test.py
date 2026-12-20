# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""prim_refclk_count_w_cdc readback across reloads: never a mix of the old and new count.

The readback crosses into out_clk as a Gray code through a per-bit synchronizer, and a reload
changes many of its bits on one refclk edge. Two rules grade every out_clk sample of the
readback:

* step: the sample is the previous one or one more, or within ``LANDED_WINDOW`` counts above a
  written value that has not yet appeared, after which that write and every earlier one have
  landed;
* hold: after a refclk edge that changes more than one bit of the synchronizer input
  (``gray_count_sync``), the next ``SETTLE_EDGES`` samples equal the sample before that edge,
  so no sample can come from a synchronizer capture that mixes old and new bits.

``+cdc_instrumentation_enabled=1`` lets the synchronizer model delay each changing bit by one
out_clk cycle at random, so a mixed capture shows up in simulation and breaks the step rule.
Below 2:1 the model can delay one bit over several cycles while the source keeps changing,
which no flop does; there the test runs without it and relies on the hold rule.

``+out_clk_ratio=<n>`` sets out_clk to ``n`` times the refclk frequency. Three legs write random
64-bit values:

* poll: ``+reloads`` single writes, each followed by a wait until the readback is at or just
  above the written value;
* spaced: ``+bursts`` runs of ``BURST_WRITES`` writes, consecutive writes exactly
  ``SPACING_REF`` refclk periods apart with no read between, then a wait for the last value;
* accepted: the same runs, each write on the first out_clk cycle the update FIFO accepts one,
  which is sooner than the documented spacing.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, Event, FallingEdge, ReadOnly, RisingEdge, Timer

REF_PERIOD_PS = 10_000
MASK64 = (1 << 64) - 1
LANDED_WINDOW = 64
LAND_TIMEOUT_CYCLES = 2_000
SPACING_REF = 8
BURST_WRITES = 3
# Three synchronizer stages plus the one cycle a bit can resolve late.
SETTLE_EDGES = 4


class ReadbackChecker:
    """Grades every out_clk sample of the readback against the step and hold rules."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.pending: list[int] = []
        self.landed = Event()
        self.errors: list[str] = []
        self.prev: int | None = None
        self.held: int | None = None
        self.settle = 0

    async def watch_sync_input(self) -> None:
        gray = None
        while True:
            await RisingEdge(self.dut.refclk)
            await ReadOnly()
            new = int(self.dut.u_dut.gray_count_sync.value)
            if gray is not None and (new ^ gray).bit_count() > 1 and self.prev is not None:
                self.held = self.prev
                self.settle = SETTLE_EDGES
            gray = new

    async def run(self) -> None:
        cocotb.start_soon(self.watch_sync_input())
        while True:
            await RisingEdge(self.dut.out_clk)
            await ReadOnly()
            count = int(self.dut.count.value)
            prev = self.prev
            if self.settle:
                self.settle -= 1
                if count != self.held:
                    self.errors.append(
                        f"readback {count:#018x} within {SETTLE_EDGES} edges of a multi-bit "
                        f"synchronizer input change, held value {self.held:#018x}"
                    )
            if prev is not None and (count - prev) & MASK64 > 1:
                hit = [
                    i for i, v in enumerate(self.pending) if (count - v) & MASK64 <= LANDED_WINDOW
                ]
                if hit:
                    del self.pending[: hit[-1] + 1]
                    if not self.pending:
                        self.landed.set()
                else:
                    pending = ", ".join(f"{v:#018x}" for v in self.pending) or "none"
                    self.errors.append(
                        f"readback {count:#018x} after {prev:#018x}, writes pending: {pending}"
                    )
            self.prev = count


async def write(dut, checker: ReadbackChecker, value: int) -> None:
    """One update strobe, from the current out_clk falling edge to the next."""
    checker.pending.append(value)
    dut.cnt_update_value.value = value
    dut.cnt_update.value = 1
    await FallingEdge(dut.out_clk)
    dut.cnt_update.value = 0


async def spacing_gap(dut, ratio: int) -> None:
    await ClockCycles(dut.out_clk, SPACING_REF * ratio - 1, rising=False)


async def accepted_gap(dut, ratio: int) -> None:
    while not int(dut.u_dut.cnt_fifo_wready.value):
        await FallingEdge(dut.out_clk)


async def wait_landed(dut, checker: ReadbackChecker, what: str) -> None:
    for _ in range(LAND_TIMEOUT_CYCLES):
        if checker.landed.is_set():
            return
        await RisingEdge(dut.out_clk)
    raise AssertionError(f"{what}: the readback never reached the last written value")


@cocotb.test()
async def refclk_count_reload_test(dut) -> None:
    ratio = int(cocotb.plusargs.get("out_clk_ratio", 2))
    reloads = int(cocotb.plusargs.get("reloads", 300))
    bursts = int(cocotb.plusargs.get("bursts", 100))

    dut.rst_n.value = 0
    dut.cnt_update.value = 0
    dut.cnt_update_value.value = 0
    cocotb.start_soon(Clock(dut.refclk, REF_PERIOD_PS, "ps").start())
    # One picosecond apart, the two clocks never share an edge.
    await Timer(1, "ps")
    cocotb.start_soon(Clock(dut.out_clk, REF_PERIOD_PS // ratio, "ps").start())
    await ClockCycles(dut.refclk, 40)
    dut.rst_n.value = 1
    await ClockCycles(dut.refclk, 40)

    checker = ReadbackChecker(dut)
    cocotb.start_soon(checker.run())
    rng = random.Random(cocotb.RANDOM_SEED)
    for i in range(reloads):
        await ClockCycles(dut.out_clk, rng.randint(30, 120))
        await FallingEdge(dut.out_clk)
        checker.landed.clear()
        await write(dut, checker, rng.getrandbits(64))
        await wait_landed(dut, checker, f"poll reload {i}")
    torn = [f"{len(checker.errors)} in {reloads} polled reloads"]

    for leg, gap in (("spaced", spacing_gap), ("accepted", accepted_gap)):
        before = len(checker.errors)
        for i in range(bursts):
            await ClockCycles(dut.out_clk, rng.randint(30, 120))
            await FallingEdge(dut.out_clk)
            checker.landed.clear()
            for j in range(BURST_WRITES):
                if j:
                    await gap(dut, ratio)
                await write(dut, checker, rng.getrandbits(64))
            await wait_landed(dut, checker, f"{leg} burst {i}")
        torn.append(f"{len(checker.errors) - before} in {bursts} {leg} bursts")

    dut._log.info("out_clk:refclk %d:1: torn readbacks %s", ratio, ", ".join(torn))
    assert not checker.errors, f"{len(checker.errors)} torn readback(s), first: {checker.errors[0]}"
