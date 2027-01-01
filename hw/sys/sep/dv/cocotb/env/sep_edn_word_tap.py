# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Monitor of the command words that EDN hands to CSRNG."""

from __future__ import annotations

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge


class EdnWordTap:
    """Every word handed over on the EDN to CSRNG port (``edn_csrng_cmd_*``), in order.

    A word counts at a clock with valid and ready both 1. ``unknown_clocks`` counts the
    clocks where an unknown valid or ready can hide a word: neither of the two is 0 and
    at least one is not 0 or 1. An unknown bit in a word raises. ``stop`` ends the record
    at the next clock edge and waits for the loop.
    """

    def __init__(self, test) -> None:
        self.t = test
        self.words: list[int] = []
        self.unknown_clocks = 0
        self._run = True
        self._task = cocotb.start_soon(self._watch())

    async def _watch(self) -> None:
        dut = cocotb.top
        rd = self.t.rd
        while True:
            await RisingEdge(dut.clk_i)
            if not self._run:
                break
            await ReadOnly()
            if rd(dut.edn_csrng_cmd_valid_o, allow_unknown=True) and rd(
                dut.edn_csrng_cmd_ready_o, allow_unknown=True
            ):
                self.words.append(rd(dut.edn_csrng_cmd_bus_o))
                continue
            pins = (dut.edn_csrng_cmd_valid_o.value, dut.edn_csrng_cmd_ready_o.value)
            if all(p != 0 for p in pins) and not all(p.is_resolvable for p in pins):
                self.unknown_clocks += 1

    async def stop(self) -> None:
        self._run = False
        await self._task
