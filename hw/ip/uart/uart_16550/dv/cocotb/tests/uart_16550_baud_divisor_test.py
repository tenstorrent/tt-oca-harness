# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""UART 16550 baud divisor: one bit on tx lasts exactly 16 x DL clocks.

Scenarios:

1. Bit period — for each divisor latch value DL = {DLM, DLL} in
   ``DIVISORS``, an 8N1 ``0x55`` frame (a level change at every bit boundary)
   is sent and the clocks between consecutive tx edges are measured; every
   bit must last ``16 * DL`` clocks. All divisors are measured before the
   check, so one failure lists every deviating DL.
2. Divisor 0 — with DL = 0 a character written to THR stays queued: tx holds
   the idle level and LSR.TEMT reads 0. Programming DL = 1 starts the frame
   within one frame time.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, Edge, FallingEdge, First, with_timeout
from cocotb.utils import get_sim_time
from uart_16550_base_test import CLK_PERIOD_NS, DL, MAIN, WO, LineFormat, Uart16550Tb

# 0x0101 has a non-zero DLM.
DIVISORS = (1, 2, 3, 68, 0x0101)

# 8N1 0x55 alternates 0 and 1 from the start bit to the stop bit.
EDGE_PATTERN = 0x55
FRAME_EDGES = 10

TICKS_PER_BIT = 16
TEMT_POLLS = 64


def now_clocks() -> int:
    return int(get_sim_time("ns")) // CLK_PERIOD_NS


async def write_divisor_latch(tb: Uart16550Tb, divisor: int) -> None:
    """Program DLL/DLM, keeping the line format in LCR."""
    lcr = await tb.read_u(MAIN.UART_16550_MAIN_LCR_reg_u, MAIN.LCR_REG_ADDR)
    lcr.f.dlab = 1
    await tb.write(MAIN.LCR_REG_ADDR, lcr.val)
    await tb.write(DL.DLL_REG_ADDR, divisor & 0xFF)
    await tb.write(DL.DLM_REG_ADDR, (divisor >> 8) & 0xFF)
    lcr.f.dlab = 0
    await tb.write(MAIN.LCR_REG_ADDR, lcr.val)


async def wait_tx_empty(tb: Uart16550Tb, divisor: int) -> None:
    for _ in range(TEMT_POLLS):
        lsr = await tb.read_u(MAIN.UART_16550_MAIN_LSR_reg_u, MAIN.LSR_REG_ADDR)
        if lsr.f.temt:
            return
        await ClockCycles(tb.dut.clk, TICKS_PER_BIT * divisor)
    raise AssertionError(f"DL={divisor}: LSR.TEMT never set")


async def tx_edge_clocks(dut, count: int) -> list[int]:
    stamps = []
    for _ in range(count):
        await Edge(dut.tx)
        stamps.append(now_clocks())
    return stamps


async def measure_bit_clocks(tb: Uart16550Tb, divisor: int) -> list[int]:
    """Clocks per bit of one 8N1 0x55 frame sent at ``divisor``."""
    # DL = 0 clears the baud counter, so the new divisor applies from its first tick.
    await write_divisor_latch(tb, 0)
    fmt = await tb.configure(divisor=divisor, parity_enable=False)
    await wait_tx_empty(tb, divisor)

    edges = cocotb.start_soon(tx_edge_clocks(tb.dut, FRAME_EDGES))
    await tb.write(WO.THR_REG_ADDR, EDGE_PATTERN)
    stamps = await with_timeout(edges, 4 * fmt.frame_ns, "ns")
    return [later - earlier for earlier, later in zip(stamps, stamps[1:])]


async def wait_start_bit(dut) -> None:
    await FallingEdge(dut.tx)


async def check_divisor_zero_holds_tx(tb: Uart16550Tb) -> None:
    """A queued character waits while DL = 0 and starts once DL = 1."""
    dut = tb.dut
    dl1_frame = LineFormat(parity_enable=False, divisor=1)
    await write_divisor_latch(tb, 0)
    await tb.write(WO.THR_REG_ADDR, EDGE_PATTERN)
    hold = ClockCycles(dut.clk, 12 * dl1_frame.frame_cycles)
    fired = await First(Edge(dut.tx), hold)
    assert fired is hold, "DL=0: tx changed with the divisor at 0"
    assert int(dut.tx.value) == 1, "DL=0: tx left the idle level"
    lsr = await tb.read_u(MAIN.UART_16550_MAIN_LSR_reg_u, MAIN.LSR_REG_ADDR)
    assert not lsr.f.temt, "DL=0: LSR.TEMT set with a character queued"

    start_bit = cocotb.start_soon(wait_start_bit(dut))
    await write_divisor_latch(tb, 1)
    await with_timeout(start_bit, dl1_frame.frame_ns, "ns")


@cocotb.test()
async def uart_16550_baud_divisor_test(dut) -> None:
    tb = Uart16550Tb(dut, name="uart_16550_baud_divisor_test")
    await tb.start()

    deviations = []
    for divisor in DIVISORS:
        bit_clocks = await measure_bit_clocks(tb, divisor)
        expected = TICKS_PER_BIT * divisor
        tb.log.info("DL=%d: clocks per bit %s (expected %d)", divisor, bit_clocks, expected)
        if any(clocks != expected for clocks in bit_clocks):
            observed = max(set(bit_clocks), key=bit_clocks.count)
            deviations.append(f"DL={divisor} {observed} clocks/bit (expected {expected})")

    await wait_tx_empty(tb, DIVISORS[-1])
    await check_divisor_zero_holds_tx(tb)
    tb.log.info("DL=0 holds tx idle; DL=1 starts the queued frame")

    assert not deviations, "CHK-BAUD-DIVISOR FAIL: " + "; ".join(deviations)
    tb.log.info("CHK-BAUD-DIVISOR PASS")
