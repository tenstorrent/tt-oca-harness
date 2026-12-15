# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Several accesses outstanding at once on one TB master, with its response channels held.

The requests go straight to the VIP master driver so that they overlap; the
SEP sequencer awaits each access. ``held_reads`` holds RREADY while the reads
go out. ``held_writes`` holds W, then BREADY, while the writes go out. The
RREADY and W holds end once every request of the phase is accepted, or after
``PIPE_ISSUE_CYCLES``, and then after ``PIPE_HOLD_CYCLES`` more clocks. The
BREADY hold ends ``PIPE_HOLD_CYCLES`` clocks after the first B it stalls, or
after ``PIPE_ISSUE_CYCLES`` with no B, so a path whose first B trails the W
release by more than ``PIPE_HOLD_CYCLES`` still shows a stalled B. A
response that does not arrive within ``timeout_cycles`` after the release
leaves its event unset, so the caller's check reports it as missing.

The caller owns the ``AbrBusWatch`` whose record (``rec``) the helpers read,
and grades the counts they return.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge

from seq_lib.sep_abr_bus_seq import ACCESS_TIMEOUT_CYCLES, BusRecord

# Bound, in system clocks, on the fabric taking the requests of one phase
# while the responses are held.
PIPE_ISSUE_CYCLES = 200
# Clock edges each held channel stays held once the requests are in.
PIPE_HOLD_CYCLES = 16


async def wait_until(cond: Callable[[], bool], cycles: int) -> bool:
    """Wait up to ``cycles`` system clocks for ``cond``; return whether it held."""
    clk = cocotb.top.clk_i
    for _ in range(cycles):
        if cond():
            return True
        await RisingEdge(clk)
    return cond()


class HandshakeCount:
    """Clocks with VALID and READY both high on one channel of a TB master port.

    Sampled in ReadOnly after each clock edge while started.
    """

    def __init__(self, bus: str, channel: str) -> None:
        top: Any = cocotb.top
        self._valid = getattr(top, f"{bus}_{channel}valid")
        self._ready = getattr(top, f"{bus}_{channel}ready")
        self.count = 0
        self._task: Any = None

    def start(self) -> None:
        self._task = cocotb.start_soon(self._run())

    def stop(self) -> int:
        if self._task is not None:
            self._task.cancel()
            self._task = None
        return self.count

    async def _run(self) -> None:
        clk = cocotb.top.clk_i
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            if str(self._valid.value) == "1" and str(self._ready.value) == "1":
                self.count += 1


@dataclass
class HeldWrites:
    """The write events and the counts taken during the W and B holds."""

    evs: list[Any]
    aw_in_w_hold: int  # AW handshakes by the end of the W hold
    w_in_w_hold: int  # W handshakes while W was held
    wr_in_b_hold: int  # writes with AW accepted and no B taken at the end of the B hold


async def held_reads(
    drv: Any,
    rec: BusRecord,
    reads: list[tuple[int, int]],
    *,
    length: int,
    size: int,
    timeout_cycles: int = ACCESS_TIMEOUT_CYCLES,
) -> list[Any]:
    """Issue ``reads`` ((addr, arid)) with RREADY held; return their events."""
    clk = cocotb.top.clk_i
    r_hold = drv.channels["r_ready_delay"]
    ar0 = len(rec.ar)
    try:
        r_hold.pause = True
        evs = [drv.init_read(addr, length, arid=aid, size=size) for addr, aid in reads]
        await wait_until(lambda: len(rec.ar) - ar0 >= len(reads), PIPE_ISSUE_CYCLES)
        await ClockCycles(clk, PIPE_HOLD_CYCLES)
        r_hold.pause = False
        await wait_until(lambda: all(ev.is_set() for ev in evs), timeout_cycles)
    finally:
        r_hold.pause = False
    return evs


async def held_writes(
    drv: Any,
    rec: BusRecord,
    bus: str,
    writes: list[tuple[int, int, bytes]],
    *,
    size: int,
    timeout_cycles: int = ACCESS_TIMEOUT_CYCLES,
) -> HeldWrites:
    """Issue ``writes`` ((addr, awid, data)) with W, then BREADY, held."""
    clk = cocotb.top.clk_i
    chans = drv.channels
    w_hold, b_hold = chans["w_delay"], chans["b_ready_delay"]
    w_count = HandshakeCount(bus, "w")
    aw0, b0 = len(rec.aw), len(rec.b)
    w_count.start()
    try:
        w_hold.pause = True
        b_hold.pause = True
        evs = [drv.init_write(addr, data, awid=aid, size=size) for addr, aid, data in writes]
        await wait_until(lambda: len(rec.aw) - aw0 >= len(writes), PIPE_ISSUE_CYCLES)
        aw_in_w_hold = len(rec.aw) - aw0
        await ClockCycles(clk, PIPE_HOLD_CYCLES)
        w_in_w_hold = w_count.stop()
        w_hold.pause = False
        b_stall0 = rec.b_stall_cycles
        await wait_until(lambda: rec.b_stall_cycles > b_stall0, PIPE_ISSUE_CYCLES)
        await ClockCycles(clk, PIPE_HOLD_CYCLES)
        wr_in_b_hold = (len(rec.aw) - aw0) - (len(rec.b) - b0)
        b_hold.pause = False
        await wait_until(lambda: all(ev.is_set() for ev in evs), timeout_cycles)
    finally:
        w_hold.pause = b_hold.pause = False
        w_count.stop()
    return HeldWrites(evs, aw_in_w_hold, w_in_w_hold, wr_in_b_hold)
