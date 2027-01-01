# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A passive tap on one AXI-Lite 32/32 link of the SMU, on the packed request and response."""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

__all__ = ["AxilTap"]

# AXI-Lite 32/32 request and response packing, LSB first: r_ready, ar_valid,
# ar {prot, addr}, b_ready, w_valid, w {strb, data}, aw_valid, aw {prot, addr};
# r_valid, r {resp, data}, ar_ready, b_valid, b, w_ready, aw_ready.
AXIL_REQ_BITS = 111
AR_VALID, AR_ADDR = 1, 5
AW_VALID, AW_ADDR = 75, 79
AR_READY, AW_READY = 35, 40


class AxilTap:
    """Address handshakes on one AXI-Lite 32/32 link, in arrival order."""

    def __init__(self, req, resp, clk, seen: list[tuple[str, int]] | None = None) -> None:
        if len(req) != AXIL_REQ_BITS:
            raise AssertionError(f"{req._path} is {len(req)} bits, not an AXI-Lite 32/32 request")
        self._req, self._resp, self._clk = req, resp, clk
        self.seen: list[tuple[str, int]] = [] if seen is None else seen
        self._task = cocotb.start_soon(self._watch())

    async def _watch(self) -> None:
        while True:
            await RisingEdge(self._clk)
            req, resp = self._req.value, self._resp.value
            if not (req.is_resolvable and resp.is_resolvable):
                continue
            req, resp = int(req), int(resp)
            if (req >> AW_VALID) & 1 and (resp >> AW_READY) & 1:
                self.seen.append(("w", (req >> AW_ADDR) & 0xFFFF_FFFF))
            if (req >> AR_VALID) & 1 and (resp >> AR_READY) & 1:
                self.seen.append(("r", (req >> AR_ADDR) & 0xFFFF_FFFF))

    def take(self) -> list[tuple[str, int]]:
        """Return the handshakes since the last call."""
        seen = list(self.seen)
        self.seen.clear()
        return seen

    def stop(self) -> None:
        self._task.cancel()
