# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Top-level sanity and SHA progress scenarios."""

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from entropy_source_base_test import EntropySourceTb
from entropy_source_scenarios import expected_sha_words, sha_condition_words


@cocotb.test()
async def test_entropy_sanity(dut):
    tb = EntropySourceTb(dut, "entropy_sanity")
    await tb.start(disable_dut=False)
    assert (
        await tb.seq.read(reg.COMPONENT_ID_REG_ADDR) == reg.ENTROPY_SOURCE_COMPONENT_ID_REG_DEFAULT
    )
    assert await tb.seq.read(reg.CTRL_REG_ADDR) == reg.ENTROPY_SOURCE_CTRL_REG_DEFAULT
    await tb.seq.write(reg.CTRL_REG_ADDR, 0x10000000)
    assert await tb.seq.read(reg.CTRL_REG_ADDR) == 0x10000000
    assert int(dut.irq.value) == 0
    assert int(dut.signal_monitor.value) in (0, 1)


@cocotb.test()
async def test_sha256_conditioning(dut):
    tb = EntropySourceTb(dut, "sha_progress")
    await tb.start()
    words = [i * 0x04040404 for i in range(16)]
    assert await sha_condition_words(tb, words, enable=True) == expected_sha_words(words)
    await ClockCycles(dut.clk, 1)
    assert int(dut.sha_input_count.value) == 0
    assert int(dut.sha_output_count.value) == 0

    bypass_words = [0xDEADBEEF, 0x01234567]
    assert await sha_condition_words(tb, bypass_words, enable=False) == bypass_words


async def _sha_accept_words(dut, words):
    """Hold each word on the enabled conditioner input until it is accepted."""
    for word in words:
        dut.sha_entropy_data.value = word
        dut.sha_entropy_valid.value = 1
        await RisingEdge(dut.clk)
        while not int(dut.sha_entropy_ready.value):
            await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
    dut.sha_entropy_valid.value = 0


async def _record_whitened_words(dut, seen):
    while True:
        await RisingEdge(dut.clk)
        if int(dut.sha_whitened_valid.value):
            seen.append(int(dut.sha_whitened_data.value))


@cocotb.test()
async def test_sha256_enable_cleared_mid_block(dut):
    """Clearing the enable drops the block in flight; the next 16 words make the next digest."""
    tb = EntropySourceTb(dut, "sha_enable_cleared")
    await tb.start()
    words = [i * 0x01010101 for i in range(16)]
    dut.sha_whitened_ready.value = 1
    seen = []
    cocotb.start_soon(_record_whitened_words(dut, seen))
    # Words accepted before the clear (16 leaves the block in its hash) and the cycles
    # the enable stays clear (200 outlasts the hash).
    for accepted, clear_cycles in ((0, 2), (5, 2), (16, 2), (16, 200)):
        dut.sha_enable.value = 1
        await ClockCycles(dut.clk, 2)
        await FallingEdge(dut.clk)
        await _sha_accept_words(dut, [0xA5A5A5A5] * accepted)
        dut.sha_enable.value = 0
        await ClockCycles(dut.clk, clear_cycles)
        await FallingEdge(dut.clk)
        assert int(dut.sha_input_count.value) == 0
        seen.clear()
        # The first word arrives in the cycle that sets the enable again.
        await sha_condition_words(tb, words, enable=True)
        await ClockCycles(dut.clk, 200)
        assert seen == expected_sha_words(words), f"{accepted=} {clear_cycles=}"
        assert int(dut.sha_busy.value) == 0
