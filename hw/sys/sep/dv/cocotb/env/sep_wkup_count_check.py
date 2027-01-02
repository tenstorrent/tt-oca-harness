# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Bounds of a 64-bit wakeup count read while the wakeup timer runs.

Contract: a count from the documented read method is a count that the running timer
has reached. The method reads the high, the low and the high word. When the high words
are equal, the count is that high word with the low word. When they differ, the low
word is read again and the count is the second high word with the new low word.
Sources, in ``vendor/lowRISC/opentitan/upstream/hw/ip/aon_timer``:

* ``doc/programmers_guide.md:24-46``: the read method, which avoids an incorrect value
  when the low word overflows between two reads.
* ``README.md:13-15``: the wakeup timer counts up.
* ``README.md:31-32``: it steps once per ``prescaler + 1`` ``clk_wdt_i`` ticks.
* ``doc/registers.md:42``: a ``WKUP_CTRL`` write resets the prescaler count.
"""

from __future__ import annotations


def wkup_count_bounds(prev: int, preload: int, wdt_edges: int, prescaler: int) -> tuple[int, int]:
    """Lower and upper bound of a count read, both inclusive.

    ``prev`` is the last count read inside its bounds, or ``preload`` when there is none.
    ``wdt_edges`` is the number of ``clk_wdt_i`` rising edges from the issue of the
    ``WKUP_CTRL`` write that enables the timer to the end of the last read of the method.
    The upper bound has no allowance: a count copy that lags is never above the live count.
    """
    return prev, preload + wdt_edges // (prescaler + 1)
