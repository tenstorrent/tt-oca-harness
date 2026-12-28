# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A read is finished only when r_valid, r_ready and r_last are all high.

Case A: a beat with r_last high finishes the read, so irq_o stays low.
Case B: the same beat with r_last low does not finish the read, so the
detector keeps counting and irq_o goes high.

Only r_last differs between the two cases, so it must be the cause of any
difference in irq_o.
"""

from __future__ import annotations

import cocotb
from ahd_base_test import (
    complete_read,
    configure,
    issue_read,
    reset_dut,
    setup_dut,
    uncomplete_read,
)
from cocotb.triggers import ClockCycles


@cocotb.test()
async def ahd_read_completion_test(dut) -> None:
    THRESH = 32
    await setup_dut(dut)
    await configure(dut, THRESH)

    # Case A: all three read completion signals are high, so the read finishes.
    await issue_read(dut)
    await complete_read(dut)
    await ClockCycles(dut.clk, THRESH + 2)
    assert dut.irq_o.value == 0, "irq_o should stay low after the read completes"

    await reset_dut(dut)

    # Case B: r_last is the only signal not high, so the read does not finish.
    await issue_read(dut)
    await uncomplete_read(dut)
    await ClockCycles(dut.clk, THRESH + 2)
    assert dut.irq_o.value == 1, "a read beat without r_last should not finish the read"
