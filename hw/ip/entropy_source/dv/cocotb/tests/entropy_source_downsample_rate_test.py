# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Downsample-rate scenarios.

test_5_1 grades CTRL.DOWNSAMPLE_RATE storage and the leaf decorrelator divider.
test_5_2 grades the rate's effect on the production DUT's compressor-bypass stream.
"""

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import ClockCycles
from entropy_source_base_test import EntropySourceTb, chk, ctrl, reg_field, reg_pack
from entropy_source_scenarios import (
    CTRL,
    bypass_words,
    count_high,
    reset_dut,
    run_decorrelator_scenario,
    wait_boot,
)

CSR_RATES = (0, 1, 0x155, reg_field(CTRL, "DOWNSAMPLE_RATE", -1))
LEAF_CYCLES = 128
LEAF_LEGS = ((7, 0x12345678), (31, 0x87654321))
STREAM_RATES = (0, 1, 7)
# One decorrelator output every 4 cycles leaves the three-word push burst room to finish
# before the next kept output at every rate.
STREAM_DECORRELATOR_DIV = 3
# A multiple of every (SAMPLE_CLK_DIV + 1) * (DOWNSAMPLE_RATE + 1) period, so the push count
# over the window does not depend on where the window starts in the period.
STREAM_WINDOW = 1024


@cocotb.test()
async def test_5_1_downsample_rate_configuration(dut):
    tb = EntropySourceTb(dut, "downsample_rate")
    await tb.start()
    for rate in CSR_RATES:
        await tb.seq.write(
            reg.CTRL_REG_ADDR, reg_pack(CTRL, SHA256_WHITENING_ENABLE=1, DOWNSAMPLE_RATE=rate)
        )
        readback = reg_field(CTRL, "DOWNSAMPLE_RATE", await tb.seq.read(reg.CTRL_REG_ADDR))
        chk(
            "DOWNSAMPLE-CSR",
            readback == rate,
            "CTRL.DOWNSAMPLE_RATE is sw=rw: the written rate reads back (entropy_source.rdl, CTRL)",
            written=rate,
            readback=readback,
        )

    counts = []
    for divider, seed in LEAF_LEGS:
        if counts:
            dut.rst_n.value = 0
            await ClockCycles(dut.clk, 2)
            dut.rst_n.value = 1
            await ClockCycles(dut.clk, 2)
        compared, _ = await run_decorrelator_scenario(
            tb,
            bypass_mask=0,
            divider=divider,
            cycles=LEAF_CYCLES,
            seed=seed,
            leg=f"leaf_divider_{divider}",
        )
        counts.append(compared)
    expected = [LEAF_CYCLES // (divider + 1) for divider, _ in LEAF_LEGS]
    chk(
        "DECOR-RATE",
        counts == expected,
        "the leaf decorrelator divider emits one byte per SAMPLE_CLK_DIV+1 clk_i cycles "
        "(architecture.adoc, Decorrelation and BIW Mixing)",
        dividers=[divider for divider, _ in LEAF_LEGS],
        cycles=LEAF_CYCLES,
        expected=expected,
        observed=counts,
    )


@cocotb.test()
async def test_5_2_downsample_rate_stream(dut):
    """DOWNSAMPLE_RATE=N keeps every (N+1)th decorrelator output in compressor bypass and
    writes each kept output as three words (entropy_source.rdl, CTRL; architecture.adoc,
    introduction and Decorrelation and BIW Mixing)."""
    tb = EntropySourceTb(dut, "downsample_rate_stream")
    await tb.start(disable_dut=False)
    for rate in STREAM_RATES:
        await reset_dut(tb)
        await tb.configure_fast_path(
            downsample=rate, fifo_enable=False, decorrelator_div=STREAM_DECORRELATOR_DIV
        )
        readback = await tb.seq.read(reg.CTRL_REG_ADDR)
        ctrl(
            "DOWNSAMPLE-STREAM-CONFIG",
            reg_field(CTRL, "BYPASS_ENTROPY_COMPRESSOR", readback) == 1
            and reg_field(CTRL, "DOWNSAMPLE_RATE", readback) == rate,
            "CTRL holds compressor bypass and the rate under test before the window",
            rate=rate,
            ctrl=f"0x{readback:08x}",
        )
        await wait_boot(tb)
        await ClockCycles(dut.clk, 2 * (STREAM_DECORRELATOR_DIV + 1) * (rate + 1))
        pushes = await count_high(tb, dut.entropy_stream_valid, STREAM_WINDOW)
        expected = bypass_words(STREAM_WINDOW, STREAM_DECORRELATOR_DIV, rate)
        chk(
            "DOWNSAMPLE-RATE",
            pushes == expected,
            "over a whole number of periods the stream carries 3 words per kept output, one "
            "kept output per (SAMPLE_CLK_DIV+1)*(DOWNSAMPLE_RATE+1) clk_i cycles",
            rate=rate,
            decorrelator_div=STREAM_DECORRELATOR_DIV,
            window=STREAM_WINDOW,
            expected=expected,
            pushes=pushes,
        )
