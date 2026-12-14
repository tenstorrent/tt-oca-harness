# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Per-clock record of one VALID/READY pair of a tb_top port, until stopped.

Samples in the read-only phase after each rising edge of ``clk_i`` and drives
nothing. It counts the handshakes (VALID and READY both 1), the clocks READY
reads 0 whatever VALID is, and the clocks on which either bit resolves to X or
Z (``unknown``); such a clock counts nothing else; ``first_low`` is the clock of
the first READY-low sample. ``sample_level`` reads one bit in the read-only
phase of the next edge and returns after the edge that follows, so the caller
may drive again.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge


async def sample_level(sig) -> str:
    """The value of ``sig`` in the read-only phase of the next rising edge of ``clk_i``."""
    clk = cocotb.top.clk_i
    await RisingEdge(clk)
    await ReadOnly()
    level = str(sig.value)
    await RisingEdge(clk)
    return level


class SepReadyWatch:
    """Handshakes and READY-low clocks of one channel."""

    def __init__(self, valid, ready) -> None:
        self._v = valid
        self._r = ready
        self.clk = 0
        self.handshakes = 0
        self.low = 0
        self.first_low: int | None = None
        self.unknown = 0
        self._task = None

    def start(self) -> "SepReadyWatch":
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def _run(self) -> None:
        clk = cocotb.top.clk_i
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            self.clk += 1
            v, r = self._v.value, self._r.value
            if not (v.is_resolvable and r.is_resolvable):
                self.unknown += 1
                continue
            if int(r) == 0:
                self.low += 1
                if self.first_low is None:
                    self.first_low = self.clk
            elif int(v) == 1:
                self.handshakes += 1
