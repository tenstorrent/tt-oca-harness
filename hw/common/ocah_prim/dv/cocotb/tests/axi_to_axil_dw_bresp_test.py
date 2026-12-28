# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""prim_axi_to_axil_dw write responses: each write gets the error of its own narrow writes only.

The subordinate answers the narrow writes in order, with the response that ``Bench.errors`` gives
their address and OKAY for every other one. Each write has its own ID, so a response also names the
write it belongs to.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly

OKAY = 0
SLVERR = 2
DECERR = 3
ERROR_ADDR = 0x100
TIMEOUT_CYCLES = 2_000
STALL_CYCLES = 10
# Without a stall a write takes 3 cycles from its AW to its response, and the converter has room for
# eight writes, so 24 cycles after the last expected response no late one can still be on its way.
IDLE_CYCLES = 32


@dataclass
class Write:
    addr: int
    size: int = 2
    beats: int = 1


class Bench:
    """Drives both ports on falling clock edges and samples the handshakes in between."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.w_limit: int | None = None  # narrow W beats the subordinate accepts, None for all
        self.answer = True  # whether the subordinate drives B
        self.errors = {ERROR_ADDR: SLVERR}
        self.narrow_aw: list[int] = []
        self.narrow_w = 0
        self.narrow_b = 0
        self.responses: list[tuple[int, int]] = []
        self.changes: list[tuple] = []  # responses that did not hold until their handshake

    async def start(self) -> None:
        dut = self.dut
        for sig in (dut.s_awvalid, dut.s_wvalid, dut.m_awready, dut.m_wready, dut.m_bvalid):
            sig.value = 0
        dut.s_bready.value = 1
        dut.rst_n.value = 0
        cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
        await ClockCycles(dut.clk, 5, rising=False)
        dut.rst_n.value = 1
        await ClockCycles(dut.clk, 5, rising=False)
        cocotb.start_soon(self._subordinate())
        cocotb.start_soon(self._monitor())

    async def _monitor(self) -> None:
        dut = self.dut
        stalled = None
        while True:
            await ReadOnly()
            response = None
            if int(dut.s_bvalid.value):
                response = (int(dut.s_bid.value), int(dut.s_bresp.value))
            if stalled is not None and response != stalled:
                self.changes.append((stalled, response))
            stalled = response
            if response is not None and int(dut.s_bready.value):
                self.responses.append(response)
                stalled = None
            await FallingEdge(dut.clk)

    async def _subordinate(self) -> None:
        dut = self.dut
        while True:
            pending = self.answer and self.narrow_b < min(len(self.narrow_aw), self.narrow_w)
            dut.m_awready.value = 1
            dut.m_wready.value = int(self.w_limit is None or self.narrow_w < self.w_limit)
            dut.m_bvalid.value = int(pending)
            if pending:
                dut.m_bresp.value = self.errors.get(self.narrow_aw[self.narrow_b], OKAY)
            await ReadOnly()
            if int(dut.m_awvalid.value):
                self.narrow_aw.append(int(dut.m_awaddr.value))
            self.narrow_w += int(dut.m_wvalid.value) and int(dut.m_wready.value)
            self.narrow_b += pending and int(dut.m_bready.value)
            await FallingEdge(dut.clk)

    async def _handshake(self, valid, ready) -> None:
        valid.value = 1
        while True:
            await ReadOnly()
            done = int(ready.value)
            await FallingEdge(self.dut.clk)
            if done:
                break
        valid.value = 0

    async def _send_aw(self, writes: list[Write]) -> None:
        dut = self.dut
        for i, w in enumerate(writes):
            dut.s_awid.value = i
            dut.s_awaddr.value = w.addr
            dut.s_awlen.value = w.beats - 1
            dut.s_awsize.value = w.size
            await self._handshake(dut.s_awvalid, dut.s_awready)

    async def _send_w(self, writes: list[Write]) -> None:
        dut = self.dut
        for w in writes:
            for beat in range(w.beats):
                dut.s_wlast.value = int(beat == w.beats - 1)
                await self._handshake(dut.s_wvalid, dut.s_wready)

    def send(self, writes: list[Write]) -> None:
        cocotb.start_soon(self._send_aw(writes))
        cocotb.start_soon(self._send_w(writes))

    async def wait(self, what: str, condition) -> None:
        for _ in range(TIMEOUT_CYCLES):
            if condition():
                return
            await FallingEdge(self.dut.clk)
        raise AssertionError(f"{what}: not seen in {TIMEOUT_CYCLES} cycles")

    async def check(self, want: list[tuple[int, int]]) -> None:
        """Compare the responses once the converter has had time to give one too many."""
        self.dut.s_bready.value = 1
        await ClockCycles(self.dut.clk, IDLE_CYCLES, rising=False)
        assert not self.changes, f"(ID, response) before and after a change: {self.changes}"
        got = self.responses
        assert got == want, f"(ID, response) of each write: got {got}, want {want}"


@cocotb.test()
async def error_stays_with_its_write(dut) -> None:
    """Write 0 errors and write 1 does not; both responses return while write 2 has no data yet."""
    bench = Bench(dut)
    await bench.start()
    bench.w_limit = 2
    bench.answer = False
    bench.send([Write(ERROR_ADDR), Write(0x200), Write(0x300)])
    await bench.wait("write 2 waits for its W beat", lambda: len(bench.narrow_aw) == 3)
    bench.answer = True
    await bench.wait("responses of writes 0 and 1", lambda: len(bench.responses) == 2)
    bench.w_limit = None
    await bench.wait("response of write 2", lambda: len(bench.responses) == 3)
    await bench.check([(0, SLVERR), (1, OKAY), (2, OKAY)])


@cocotb.test()
async def stalled_response_does_not_change(dut) -> None:
    """Each response waits for s_bready; write 2 gets its data while the response of write 1 waits."""
    bench = Bench(dut)
    await bench.start()
    dut.s_bready.value = 0
    bench.w_limit = 2
    bench.send([Write(ERROR_ADDR), Write(0x200), Write(0x300)])
    for i in range(3):
        await bench.wait(f"response of write {i}", lambda: int(dut.s_bvalid.value))
        if i == 1:
            bench.w_limit = None
        await ClockCycles(dut.clk, STALL_CYCLES, rising=False)
        dut.s_bready.value = 1
        await FallingEdge(dut.clk)
        dut.s_bready.value = 0
    await bench.check([(0, SLVERR), (1, OKAY), (2, OKAY)])


@cocotb.test()
async def split_burst_keeps_its_error(dut) -> None:
    """A burst of more than 256 narrow beats leaves as two bursts; the error is in the first."""
    bench = Bench(dut)
    await bench.start()
    bench.send([Write(ERROR_ADDR, size=3, beats=200), Write(0x2000)])
    await bench.wait("two responses", lambda: len(bench.responses) == 2)
    await bench.check([(0, SLVERR), (1, OKAY)])


@cocotb.test()
@cocotb.parametrize(
    (
        ("first", "second", "answer"),
        [(OKAY, SLVERR, SLVERR), (SLVERR, DECERR, DECERR), (DECERR, SLVERR, DECERR)],
    )
)
async def split_burst_merges_its_errors(dut, first: int, second: int, answer: int) -> None:
    """The answer of a split burst is what axi_pkg::resp_precedence gives for its two parts.

    Each error is on the last narrow beat of its part, where the AXI-Lite side keeps DECERR.
    """
    bench = Bench(dut)
    await bench.start()
    bench.errors = {0x4FC: first, 0x73C: second}
    bench.send([Write(0x100, size=3, beats=200), Write(0x2000)])
    await bench.wait("two responses", lambda: len(bench.responses) == 2)
    await bench.check([(0, answer), (1, OKAY)])
