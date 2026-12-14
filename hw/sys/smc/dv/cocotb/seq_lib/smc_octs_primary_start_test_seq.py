# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The OCTS timer started as PRIMARY from its preset, and a second START that it ignores.

This leaf keeps the bench strap at PRIMARY and starts a timer that has never
run:

* **Programmed before it runs.** `CTRL` is written while the timer is idle
  with the setting it runs on: `CREDIT_VAL` 0xFF and `PULSE_WIDTH` 0xF0, which
  keeps the RDL's rule that the credit value exceed the pulse width.
  `STATUS.RUNNING` must read clear.
* **A first start from the preset.** `TIMER_PRESET_HI:LO` is written
  0x1_4000_0000, low half first as the RDL requires, and both halves are read
  back. `system_timer_octs.rdl`, `TIMER_START.START`: "In PRIMARY mode, the
  first write of 1 after reset loads the preset". `TIMER_COUNT` resets to 0,
  so after `TIMER_START` the first `TIMER_COUNT_LO` read must be at or above
  the preset's low half and `TIMER_COUNT_HI` must read its high half; a start
  that did not load the preset reads below both. `STATUS.RUNNING` must set
  and `TIMER_COUNT` must advance.
* **A second start.** "The first write of 1 to `TIMER_START.START` after
  reset starts the primary and loads `TIMER_PRESET_HI:LO`. The primary
  ignores later START writes." A second start is written while the first
  one's pulse is still out: the count read right after it has to be above
  the count read twice after the first start, where a reload of the preset
  would put it below.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from .smc_csr_seq_utils import SmcCsrSeq
from .smc_octs_dual_sync_test_seq import (
    _OCTS_COUNT_HI,
    _OCTS_COUNT_LO,
    _OCTS_CTRL,
    _OCTS_PRESET_HI,
    _OCTS_PRESET_LO,
    _OCTS_STATUS,
    _OCTS_STATUS_MODE,
    _OCTS_STATUS_RUNNING,
    _OCTS_TIMER_START,
)


def _ctrl(credit: int, pulse: int, step: int = 1) -> int:
    return (credit & 0xFF) | ((pulse & 0xFF) << 8) | ((step & 0xFF) << 16)


#: The credit value above the pulse width, as the RDL requires, and the pulse
#: long enough to still be out when the second start lands.
RUN_CTRL = _ctrl(0xFF, 0xF0)
RUN_CYCLES = 400
#: The preset the first START loads. Both halves differ from the TIMER_COUNT
#: reset value of 0, so a count that did not start from it reads below it.
PRESET_LO = 0x4000_0000
PRESET_HI = 0x1


class smc_octs_primary_start_test_seq(SmcCsrSeq):
    """Start a never-run PRIMARY OCTS timer from its preset, then write a START it ignores."""

    async def _count(self, label: str) -> int:
        lo = await self.csr_read(f"{label}_LO", _OCTS_COUNT_LO)
        hi = await self.csr_read(f"{label}_HI", _OCTS_COUNT_HI)
        return (hi << 32) | lo

    async def body(self) -> None:
        clk = cocotb.top.clk_smc_i
        status = await self.csr_read("STATUS_ENTRY", _OCTS_STATUS)
        assert not status & (_OCTS_STATUS_MODE | _OCTS_STATUS_RUNNING), (
            f"STATUS=0x{status:08x} before anything is written; the timer is PRIMARY and idle"
        )
        await self.csr_write("CTRL_RUN", _OCTS_CTRL, RUN_CTRL)
        await self.csr_read("CTRL_RUN_RB", _OCTS_CTRL, expected=RUN_CTRL)
        await self.csr_write("PRESET_LO", _OCTS_PRESET_LO, PRESET_LO)
        await self.csr_write("PRESET_HI", _OCTS_PRESET_HI, PRESET_HI)
        await self.csr_read("PRESET_LO_RB", _OCTS_PRESET_LO, expected=PRESET_LO)
        await self.csr_read("PRESET_HI_RB", _OCTS_PRESET_HI, expected=PRESET_HI)
        status = await self.csr_read("STATUS_IDLE", _OCTS_STATUS)
        assert not status & _OCTS_STATUS_RUNNING, (
            f"STATUS.RUNNING set before TIMER_START (0x{status:08x})"
        )

        await self.csr_write("START", _OCTS_TIMER_START, 1)
        first = await self.csr_read("COUNT_FIRST", _OCTS_COUNT_LO)
        second = await self.csr_read("COUNT_SECOND", _OCTS_COUNT_LO)
        await self.csr_write("START_AGAIN", _OCTS_TIMER_START, 1)
        again = await self.csr_read("COUNT_AGAIN", _OCTS_COUNT_LO)
        await ClockCycles(clk, RUN_CYCLES)
        later = await self._count("COUNT_LATER")
        status = await self.csr_read("STATUS_RUN", _OCTS_STATUS)
        assert status & _OCTS_STATUS_RUNNING, (
            f"STATUS.RUNNING clear after TIMER_START (0x{status:08x})"
        )
        assert first >= PRESET_LO and later >> 32 == PRESET_HI, (
            f"TIMER_COUNT_LO read 0x{first:x} after the first START and TIMER_COUNT read "
            f"0x{later:x} later; TIMER_PRESET_HI:LO read back 0x{PRESET_HI:x}:0x{PRESET_LO:08x} "
            f"and the first START loads the preset, so the low half starts at or above "
            f"0x{PRESET_LO:08x} and the high half reads 0x{PRESET_HI:x}: the START did not load "
            f"the preset"
        )
        assert first < second, f"TIMER_COUNT did not advance after the start ({first}, {second})"
        assert again > second, (
            f"TIMER_COUNT read {first} and then {second} after the first start, and {again} "
            f"after the second; the primary ignores a later START, so the count keeps its "
            f"course and the read after it is above the second read, where a reload of the "
            f"preset would read below it"
        )
        assert later & 0xFFFF_FFFF >= again + RUN_CYCLES, (
            f"TIMER_COUNT_LO read {later & 0xFFFF_FFFF}, {RUN_CYCLES} clk_smc_i and more after "
            f"it read {again}"
        )
        cocotb.log.info(
            "CHK-OCTS-PRIMARY-START: a never-run PRIMARY timer programmed while idle started "
            "from its preset 0x%x:0x%08x (read back) with STATUS.RUNNING set and read "
            "TIMER_COUNT_LO 0x%x then 0x%x; a second TIMER_START written during the first one's "
            "sync pulse left the count on its course at 0x%x, and TIMER_COUNT read 0x%x after "
            "%d more clk_smc_i",
            PRESET_HI,
            PRESET_LO,
            first,
            second,
            again,
            later,
            RUN_CYCLES,
        )
