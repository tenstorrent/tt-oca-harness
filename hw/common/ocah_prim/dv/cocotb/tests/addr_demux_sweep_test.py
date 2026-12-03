# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Address demux sweep: every word around the ranges' page, then one-bit flips above it.

Writes every word of the page that holds the ranges and of the pages either side of it and
then reads them, then does the same for each range's first word with one address bit above
the page offset flipped, holding each response and each write's range to ``expected``. Each
set's writes all come before its reads, so neither channel's decode can pass on the address
the other channel last carried.
"""

from __future__ import annotations

import cocotb
from addr_demux_base_test import WINDOW_BASE, WINDOW_SIZE, AddrDemuxTb


@cocotb.test()
async def addr_demux_sweep_test(dut) -> None:
    tb = AddrDemuxTb(dut)
    await tb.start()
    pages = range(WINDOW_BASE - WINDOW_SIZE, WINDOW_BASE + 2 * WINDOW_SIZE, 4)
    page_bits = WINDOW_SIZE.bit_length() - 1
    flips = [
        (WINDOW_BASE + offset) ^ (1 << bit)
        for offset, _ in tb.ranges
        for bit in range(page_bits, 32)
    ]
    for addrs in (pages, flips):
        for addr in addrs:
            await tb.check_write(addr, addr)
        for addr in addrs:
            await tb.check_read(addr)
