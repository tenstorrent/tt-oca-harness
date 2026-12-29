# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A read beat finishes the read only when r_last is high.

Case A: a beat with r_last high finishes the read, so irq_o stays low.
Case B: a beat with r_last low, sent halfway through the count, does not
finish the read or restart the count, so irq_o still rises on time.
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
    wait_for_irq,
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

    # Case B: r_last is low, so the read does not finish and the count goes on.
    await issue_read(dut)
    await ClockCycles(dut.clk, THRESH // 2)
    await uncomplete_read(dut)
    fired = await wait_for_irq(dut, THRESH + 2)
    assert fired == THRESH // 2, f"irq_o rose {fired} cycles after the beat, not {THRESH // 2}"
