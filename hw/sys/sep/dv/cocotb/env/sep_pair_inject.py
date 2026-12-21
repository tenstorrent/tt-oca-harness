# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Drive a two-bit pair inject hook of the bench and sample its taps on every clock.

The bench forces a differential pair while the enable input is 1 and re-issues the
force on each falling edge of ``clk_i`` (``docs/SEP_TB_ARCH.adoc``, the alert sender
and sensed RMA SiP pair injects). This helper raises the enable just after a rising
edge, so the force takes effect on the next falling edge, and samples the caller's
taps in the ReadOnly phase of every falling edge, after the force of that edge. On
stop it drives the legal code for one clock with the enable still 1, then drops the
enable: the last forced value equals the driver value, so the released net holds a
legal pair under Verilator, where a released net keeps the forced value until its
driver changes.

Each sample is ``(phase, taps)``: ``phase`` is ``"forced"`` while the drawn value is
driven, ``"legal"`` on the legal-code clock and ``"released"`` on the first clock
after the enable drops.

Usage::

    inj = SepPairInject(dut.x_inject_i, dut.x_inject_val_i, lambda: (rd(dut.x_rx_probe_o),))
    await inj.start(0b11)
    await inj.hold(width)
    samples = await inj.stop(0b01)
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import cocotb
from cocotb.triggers import FallingEdge, NextTimeStep, ReadOnly, RisingEdge

Sample = tuple[str, tuple[int, ...]]


class SepPairInject:
    """One pair inject hook: enable input, value input and a tap sampler."""

    def __init__(
        self,
        en: Any,
        val: Any,
        sample: Callable[[], tuple[int, ...]],
        clk: Any = None,
    ) -> None:
        self.en = en
        self.val = val
        self.sample = sample
        self.clk = clk if clk is not None else cocotb.top.clk_i
        self.samples: list[Sample] = []
        self._phase = "idle"
        self._done = False
        self._task: Any = None

    async def start(self, value: int) -> None:
        """Raise the enable with ``value`` just after a rising edge; sample every clock."""
        await RisingEdge(self.clk)
        self.val.value = value
        self.en.value = 1
        self._phase = "forced"
        self._done = False
        self.samples = []
        self._task = cocotb.start_soon(self._watch())

    async def _watch(self) -> None:
        while True:
            await FallingEdge(self.clk)
            if self._done:
                return
            await ReadOnly()
            self.samples.append((self._phase, self.sample()))

    async def hold(self, clocks: int) -> None:
        """Hold the drawn value for ``clocks`` falling edges after ``start``."""
        for _ in range(clocks):
            await FallingEdge(self.clk)

    async def stop(self, legal: int) -> list[Sample]:
        """One clock of ``legal`` with the enable at 1, then drop it; return the samples."""
        await RisingEdge(self.clk)
        self.val.value = legal
        self._phase = "legal"
        await FallingEdge(self.clk)
        await RisingEdge(self.clk)
        self.en.value = 0
        self._phase = "released"
        await FallingEdge(self.clk)
        await ReadOnly()
        await NextTimeStep()
        self._done = True
        await self._task
        return self.samples

    def forced(self) -> list[tuple[int, ...]]:
        """The tap values of the clocks on which the drawn value was forced."""
        return [t for p, t in self.samples if p == "forced"]
