# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Clocked view of the shared open-drain buses of the dual-SMC top, for the bus decoders.

SCL and SDA are taken together on the falling edge of the clock whose rising edge runs the
bench's own bus counters, so both lines have settled and the order in which the simulator
delivers two changes of one clock does not matter. Every channel is read on its own bit. A line
that is not 0 or 1 at a sample, and SCL falls or STARTs that differ from the bench counters, are
faults of the record: a decoder with a fault proves nothing about what the bus did not carry.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import FallingEdge, First, ReadOnly, RisingEdge, ValueChange
from cocotb.utils import get_sim_time


def levels(signal) -> str:
    """The level characters of a net vector, bit 0 first."""
    return str(signal.value)[::-1]


class BusSampler:
    """Start ``run()`` before either CPU leaves reset; await ``finish()`` before reading."""

    def __init__(self, dut, bus: str, channels: list[int]) -> None:
        self.bus = bus.upper()
        self.channels = channels
        self.clk = dut.clk_periph_o
        self.scl = getattr(dut, f"{bus}_scl_bus")
        self.sda = getattr(dut, f"{bus}_sda_bus")
        self._counters = [
            (
                getattr(dut, f"tb_{bus}_scl_fall_count_{pos}"),
                getattr(dut, f"tb_{bus}_start_count_{pos}"),
            )
            for pos in range(len(channels))
        ]
        self._reset_record()

    def _reset_record(self) -> None:
        count = len(self.channels)
        self._scl = ["1"] * count
        self._sda = ["1"] * count
        self.scl_falls = [0] * count
        self.starts = [0] * count
        self.unresolved: list[str] = []
        self._base = [(0, 0)] * count
        self.bench: list[tuple[int, int]] | None = None

    # Bus events of one channel position, for the protocol decoder.
    def _on_start(self, pos: int) -> None:
        raise NotImplementedError

    def _on_stop(self, pos: int) -> None:
        raise NotImplementedError

    def _on_scl_rise(self, pos: int, sda: int) -> None:
        raise NotImplementedError

    def _on_finish(self) -> None:
        """Close what the run ended inside."""

    def note_unresolved(self, pos: int, line: str, level: str) -> None:
        self.unresolved.append(
            f"{self.bus}{self.channels[pos]} {line}={level} at {get_sim_time('ns'):.0f} ns"
        )

    def _resolved(self, pos: int, line: str, level: str, last: str) -> str:
        if level in ("0", "1"):
            return level
        self.note_unresolved(pos, line, level)
        return last

    def step(self, scl: str, sda: str) -> None:
        """Take the next SCL and SDA levels, one character per channel position."""
        for pos in range(len(self.channels)):
            was_scl, was_sda = self._scl[pos], self._sda[pos]
            is_scl = self._resolved(pos, "SCL", scl[pos], was_scl)
            is_sda = self._resolved(pos, "SDA", sda[pos], was_sda)
            self._scl[pos], self._sda[pos] = is_scl, is_sda
            if was_scl == "1" and is_scl == "0":
                self.scl_falls[pos] += 1
            elif was_scl == "0" and is_scl == "1":
                self._on_scl_rise(pos, int(is_sda))
            elif is_scl == "1" and was_sda != is_sda:
                if is_sda == "0":
                    self.starts[pos] += 1
                    self._on_start(pos)
                else:
                    self._on_stop(pos)

    def _bench_counts(self) -> list[tuple[int, int]]:
        return [(int(falls.value), int(starts.value)) for falls, starts in self._counters]

    async def run(self) -> None:
        await FallingEdge(self.clk)
        for pos, (scl, sda) in enumerate(zip(levels(self.scl), levels(self.sda))):
            self._scl[pos] = self._resolved(pos, "SCL", scl, "1")
            self._sda[pos] = self._resolved(pos, "SDA", sda, "1")
        # The counters take the levels of a falling edge on the rising edge that follows it.
        await RisingEdge(self.clk)
        await ReadOnly()
        self._base = self._bench_counts()
        while True:
            await FallingEdge(self.clk)
            if self.bench is not None:
                return
            self.step(levels(self.scl), levels(self.sda))
            await First(ValueChange(self.scl), ValueChange(self.sda))

    async def finish(self) -> None:
        """End the record and take the bench counts of the same span."""
        await RisingEdge(self.clk)
        await ReadOnly()
        self.bench = [
            (falls - base_falls, starts - base_starts)
            for (falls, starts), (base_falls, base_starts) in zip(self._bench_counts(), self._base)
        ]
        self._on_finish()
        await FallingEdge(self.clk)

    def faults(self) -> list[str]:
        """Why the record cannot be trusted; empty for a record that can."""
        if self.bench is None:
            return ["the record was not finished"]
        found = []
        if self.unresolved:
            found.append(f"{len(self.unresolved)} samples not 0 or 1, first {self.unresolved[0]}")
        for pos, channel in enumerate(self.channels):
            own = (self.scl_falls[pos], self.starts[pos])
            if own != self.bench[pos]:
                found.append(
                    f"{self.bus}{channel} (SCL falls, STARTs) {own}, bench {self.bench[pos]}"
                )
        if not any(self.starts):
            found.append("no START on any channel")
        return found

    def activity(self) -> str:
        return ", ".join(
            f"{self.bus}{channel} {self.scl_falls[pos]} SCL falls {self.starts[pos]} STARTs"
            for pos, channel in enumerate(self.channels)
        )


def start_sampler(sampler):
    cocotb.start_soon(sampler.run())
    return sampler
