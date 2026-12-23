# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Decorrelator mode, rate, mask, and BIW extraction scenarios."""

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from entropy_source_base_test import ALL_LANES, EntropySourceTb, chk
from entropy_source_scenarios import run_decorrelator_scenario, run_production_biw_scenario
from models.entropy_decorrelator_model import EntropyDecorrelatorModel
from models.entropy_noise_model import EntropyNoiseModel


async def _run(dut, leg: str, bypass: int, divider: int, *, mask: int = 0xFF, cycles: int = 320):
    tb = EntropySourceTb(dut, leg)
    await tb.start()
    return await run_decorrelator_scenario(
        tb, bypass_mask=bypass, divider=divider, byte_mask=mask, cycles=cycles, leg=leg
    )


@cocotb.test()
async def test_1_1_1_full_decorrelation_mode(dut):
    await _run(dut, "1_1_1_full_decorrelation_mode", 0x000, 63, cycles=384)


@cocotb.test()
async def test_1_1_2_full_bypass_mode(dut):
    await _run(dut, "1_1_2_full_bypass_mode", 0xFFF, 7)


@cocotb.test()
async def test_1_1_3_decorrelation_fast_sampling(dut):
    await _run(dut, "1_1_3_decorrelation_fast_sampling", 0x000, 7)


@cocotb.test()
async def test_1_1_4_decorrelation_slow_sampling(dut):
    await _run(dut, "1_1_4_decorrelation_slow_sampling", 0x000, 255, cycles=768)


@cocotb.test()
async def test_1_2_1_single_lane_bypass_lane0(dut):
    await _run(dut, "1_2_1_single_lane_bypass_lane0", 0x001, 31)


@cocotb.test()
async def test_1_2_2_single_lane_bypass_lane11(dut):
    await _run(dut, "1_2_2_single_lane_bypass_lane11", 0x800, 31)


@cocotb.test()
async def test_1_2_3_even_lanes_bypass(dut):
    await _run(dut, "1_2_3_even_lanes_bypass", 0x555, 31)


@cocotb.test()
async def test_1_2_4_odd_lanes_bypass(dut):
    await _run(dut, "1_2_4_odd_lanes_bypass", 0xAAA, 31)


@cocotb.test()
async def test_1_2_5_half_and_half_split(dut):
    await _run(dut, "1_2_5_half_and_half_split", 0x03F, 31)


@cocotb.test()
async def test_1_2_6_single_lane_decorrelate(dut):
    await _run(dut, "1_2_6_single_lane_decorrelate", 0x7FF, 31)


@cocotb.test()
async def test_1_2_7_mixed_mode_fast_sampling(dut):
    await _run(dut, "1_2_7_mixed_mode_fast_sampling", 0xA5A, 7)


@cocotb.test()
async def test_1_2_8_dynamic_bypass_mask_changes(dut):
    tb = EntropySourceTb(dut, "dynamic_bypass")
    await tb.start()
    noise = EntropyNoiseModel()
    noise.configure("unbiased", seed_base=0xABC00000)
    model = EntropyDecorrelatorModel()
    divider = 7
    cycles = 160
    first, _ = await run_decorrelator_scenario(
        tb,
        bypass_mask=0x000,
        divider=divider,
        cycles=cycles,
        noise=noise,
        model=model,
        leg="dynamic_bypass_feedback",
    )
    second, _ = await run_decorrelator_scenario(
        tb,
        bypass_mask=0xFFF,
        divider=divider,
        cycles=cycles,
        noise=noise,
        model=model,
        preserve_state=True,
        leg="dynamic_bypass_raw",
    )
    expected = cycles // (divider + 1)
    chk(
        "DECOR-DYNAMIC",
        first == expected and second == expected,
        "both legs sample once per SAMPLE_CLK_DIV+1 cycles; the bypass change at the next "
        "enable and the carried-over chain state are graded per cycle on the CHK-DECOR-MODEL "
        "line leg=dynamic_bypass_raw (architecture.adoc, Decorrelation and BIW Mixing)",
        divider=divider,
        cycles=cycles,
        expected=expected,
        feedback_compared=first,
        raw_compared=second,
    )


@cocotb.test()
async def test_1_3_1_full_bypass_sample_cadence(dut):
    divider = 63
    cycles = 416
    comparisons, samples = await _run(
        dut, "1_3_1_full_bypass_sample_cadence", 0xFFF, divider, cycles=cycles
    )
    expected = cycles // (divider + 1)
    chk(
        "DECOR-CADENCE",
        comparisons == expected and any(samples),
        "every lane outputs one byte per SAMPLE_CLK_DIV+1 clk_i cycles "
        "(architecture.adoc, Decorrelation and BIW Mixing)",
        divider=divider,
        cycles=cycles,
        expected=expected,
        observed=comparisons,
    )


@cocotb.test()
async def test_1_3_4_production_biw_extraction(dut):
    tb = EntropySourceTb(dut, "production_biw_extraction")
    await tb.start(disable_dut=False)
    await run_production_biw_scenario(tb)


@cocotb.test()
async def test_1_3_2_bypass_slow_sampling(dut):
    await _run(dut, "1_3_2_bypass_slow_sampling", 0xFFF, 255, cycles=768)


@cocotb.test()
async def test_1_3_3_bypass_fast_sampling(dut):
    await _run(dut, "1_3_3_bypass_fast_sampling", 0xFFF, 7)


@cocotb.test()
async def test_1_4_1_decorrelator_byte_mask(dut):
    await _run(dut, "1_4_1_decorrelator_byte_mask", 0x000, 7, mask=0xAA)


@cocotb.test()
async def test_decorrelator_disable(dut):
    tb = EntropySourceTb(dut, "decorrelator_disable")
    await tb.start()
    dut.decor_enable.value = ALL_LANES
    dut.decor_sample_clk_div.value = 0
    dut.decor_noise.value = 0xA55
    await ClockCycles(dut.clk, 4)
    await FallingEdge(dut.clk)
    enabled = int(dut.decor_valid.value)
    dut.decor_enable.value = 0
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    disabled = int(dut.decor_valid.value)
    chk(
        "DECOR-DISABLE",
        enabled == ALL_LANES and disabled == 0,
        "with SAMPLE_CLK_DIV=0 every enabled lane strobes each cycle, and one clk_i edge "
        "after enable falls no lane strobes: a byte follows only the counter reaching "
        "SAMPLE_CLK_DIV, and the counter holds at zero while disabled (architecture.adoc:108, "
        ":114)",
        valid_enabled=f"0x{enabled:03x}",
        valid_disabled=f"0x{disabled:03x}",
    )
