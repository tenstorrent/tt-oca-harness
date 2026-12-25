# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Reusable scenarios for the entropy-source testcase modules."""

from __future__ import annotations

from collections.abc import Iterable

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer
from entropy_source_base_test import ALL_LANES, EntropySourceTb, chk, reg_field, reg_pack
from models.entropy_conditioning_model import (
    EntropyBiwModel,
    EntropySha256Model,
)
from models.entropy_decorrelator_model import EntropyDecorrelatorModel
from models.entropy_noise_model import EntropyNoiseModel

FIFO_DEPTH = 64

CTRL = reg.ENTROPY_SOURCE_CTRL_REG_FIELDS
FIFO_CTRL = reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS
BYTE_MASK = reg.ENTROPY_SOURCE_DECORRELATOR_MASK_REG_FIELDS
FULL_BYTE_MASK = reg_field(BYTE_MASK, "ENTROPY_BYTE_MASK", -1)
LANE_COUNT = ALL_LANES.bit_length()
# The sampler flop and the two-stage synchroniser (architecture.adoc, Noise Generation) and
# the 29-stage decorrelator chain (architecture.adoc, Decorrelation and BIW Mixing) bring a
# constant lane into every byte bit within this many clk_i cycles.
BIW_FLUSH_CYCLES = 64
BIW_WORDS_PER_LEG = 4
BIW_WORD_BYTES = 4
BIW_LEVEL_POLLS = 5000
# A second equal-lane byte, so the equal-lane check does not rest on 0xff alone.
BIW_EQUAL_LANE_MASK = 0x57
# With all lanes held at 1 every byte is 0xFF, so each BIW byte is 0xFF*0xFF+0xFF in GF(2^8)
# (architecture.adoc, Decorrelation and BIW Mixing).
STUCK1_WORD = EntropyBiwModel.gf256_muladd(0xFF, 0xFF, 0xFF) * 0x01010101


def bypass_words(window: int, decorrelator_div: int, rate: int = 0) -> int:
    """Stream pushes in a window of clk_i cycles in compressor bypass.

    The decorrelator outputs every SAMPLE_CLK_DIV+1 cycles (architecture.adoc, Decorrelation
    and BIW Mixing); DOWNSAMPLE_RATE=N keeps every (N+1)th output and each kept output is
    written as three words (entropy_source.rdl, CTRL).
    """
    return 3 * (window // ((decorrelator_div + 1) * (rate + 1)))


async def record_health_words(dut, words: list[int]) -> None:
    """Append each valid word at the 32-bit health test input (entropy_source.sv, u_health_test)."""
    while True:
        await RisingEdge(dut.clk)
        await ReadOnly()
        if int(dut.u_dut.health_test_valid_gated.value):
            words.append(int(dut.u_dut.entropy_stream.value))


async def wait_boot(tb: EntropySourceTb, cycles: int = 5000) -> None:
    for _ in range(cycles):
        if int(tb.dut.dut_boot_phase_done.value):
            return
        await ClockCycles(tb.dut.clk, 1)
    raise AssertionError("integrated entropy-source boot gate did not open")


async def reset_dut(tb: EntropySourceTb) -> None:
    tb.dut.rst_n.value = 0
    await ClockCycles(tb.dut.clk, 5)
    tb.dut.rst_n.value = 1
    await ClockCycles(tb.dut.clk, 5)


async def count_high(tb: EntropySourceTb, signal, cycles: int) -> int:
    """Count clk_i cycles in which a 1-bit port is high."""
    count = 0
    for _ in range(cycles):
        await RisingEdge(tb.dut.clk)
        await ReadOnly()
        count += int(signal.value)
    await FallingEdge(tb.dut.clk)
    return count


async def run_decorrelator_scenario(
    tb: EntropySourceTb,
    *,
    bypass_mask: int,
    divider: int,
    byte_mask: int = 0xFF,
    cycles: int = 320,
    seed: int = 0x12345678,
    noise: EntropyNoiseModel | None = None,
    model: EntropyDecorrelatorModel | None = None,
    preserve_state: bool = False,
    leg: str = "decorrelator",
) -> tuple[int, list[int]]:
    """Drive all 12 leaf decorrelators and grade every cycle against the decorrelator model.

    Each cycle the valid strobes and, on a valid cycle, the 96-bit sample must equal the
    model; the strobes must number cycles // (divider + 1), since the counter holds at zero
    while disabled and a byte follows every divider + 1 enabled cycles (architecture.adoc,
    Decorrelation and BIW Mixing). CHK-DECOR-MODEL logs the counts. Return the comparison
    count and the observed 96-bit samples, lane i in bits [8i +: 8].
    """
    dut = tb.dut
    if noise is None:
        noise = EntropyNoiseModel()
        noise.configure("unbiased", seed_base=seed)
    if model is None:
        model = EntropyDecorrelatorModel()
    if preserve_state:
        for lane in range(12):
            model.set_enable(lane, 0)
            model.set_bypass(lane, (bypass_mask >> lane) & 1)
            model.set_divider(lane, divider)
    else:
        for lane in range(12):
            model.init(lane, divider, (bypass_mask >> lane) & 1, byte_mask)

    dut.decor_enable.value = 0
    dut.decor_bypass.value = bypass_mask
    dut.decor_sample_clk_div.value = divider
    dut.decor_byte_mask.value = byte_mask
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    for lane in range(12):
        model.set_enable(lane, 1)
    dut.decor_enable.value = 0xFFF

    comparisons = 0
    valid_mismatches = 0
    sample_mismatches = 0
    first_mismatch = None
    samples: list[int] = []
    for cycle in range(cycles):
        word = noise.step_all()
        dut.decor_noise.value = word
        model.step_all(word)
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
        valid = int(dut.decor_valid.value)
        expected_valid = sum(model.output_valid(lane) << lane for lane in range(12))
        if valid != expected_valid:
            valid_mismatches += 1
            first_mismatch = first_mismatch or (
                f"cycle {cycle} valid 0x{valid:03x} expected 0x{expected_valid:03x}"
            )
        if valid:
            observed = int(dut.decor_samples.value)
            expected = model.get_all_outputs()
            if observed != expected:
                sample_mismatches += 1
                first_mismatch = first_mismatch or (
                    f"cycle {cycle} sample 0x{observed:024x} expected 0x{expected:024x}"
                )
            comparisons += 1
            samples.append(observed)

    dut.decor_enable.value = 0
    expected_count = cycles // (divider + 1)
    chk(
        "DECOR-MODEL",
        valid_mismatches == 0 and sample_mismatches == 0 and comparisons == expected_count,
        "every valid strobe and sample equals the decorrelator model, one sample per "
        "SAMPLE_CLK_DIV+1 enabled cycles (architecture.adoc, Decorrelation and BIW Mixing)",
        leg=leg,
        bypass_mask=f"0x{bypass_mask:03x}",
        divider=divider,
        byte_mask=f"0x{byte_mask:02x}",
        cycles=cycles,
        expected=expected_count,
        compared=comparisons,
        valid_mismatches=valid_mismatches,
        sample_mismatches=sample_mismatches,
        first_mismatch=first_mismatch,
    )
    return comparisons, samples


async def _drain_output_fifo(tb: EntropySourceTb) -> None:
    status = await tb.seq.read(reg.FIFO_STATUS_REG_ADDR)
    for _ in range(reg_field(reg.ENTROPY_SOURCE_FIFO_STATUS_REG_FIELDS, "LEVEL", status)):
        await tb.seq.read(reg.FIFO_RDATA_REG_ADDR)


async def _production_biw_words(tb: EntropySourceTb, stuck1_lanes: int, mask: int) -> list[int]:
    """Hold each lane at a constant and read BIW_WORDS_PER_LEG words from FIFO_RDATA.

    Lane i is stuck at 1 when bit i of stuck1_lanes is set and at 0 otherwise. With every
    decorrelator bypassed its byte is mask or zero (architecture.adoc, Decorrelation and BIW
    Mixing). With CTRL.BYPASS_ENTROPY_COMPRESSOR and CTRL.SHA256_WHITENING_ENABLE clear,
    BIW words pass directly to the FIFO (entropy_source.rdl, CTRL).
    """
    seq = tb.seq
    await seq.write(reg.CTRL_REG_ADDR, reg_pack(CTRL, MODULE_ENABLE=0))
    await seq.write(reg.FIFO_CTRL_REG_ADDR, reg_pack(FIFO_CTRL, ENABLE=0))
    tb.set_noise([f"stuck{(stuck1_lanes >> lane) & 1}" for lane in range(LANE_COUNT)])
    await seq.write(reg.DECORRELATOR_MASK_REG_ADDR, reg_pack(BYTE_MASK, ENTROPY_BYTE_MASK=mask))
    await ClockCycles(tb.dut.clk, BIW_FLUSH_CYCLES)
    await _drain_output_fifo(tb)
    await seq.write(reg.FIFO_CTRL_REG_ADDR, reg_pack(FIFO_CTRL, ENABLE=1))
    await seq.write(reg.CTRL_REG_ADDR, reg_pack(CTRL, MODULE_ENABLE=1))
    for _ in range(BIW_LEVEL_POLLS):
        status = await seq.read(reg.FIFO_STATUS_REG_ADDR)
        if reg_field(reg.ENTROPY_SOURCE_FIFO_STATUS_REG_FIELDS, "LEVEL", status) >= (
            BIW_WORDS_PER_LEG
        ):
            break
    else:
        raise AssertionError(
            f"BIW leg stuck1_lanes=0x{stuck1_lanes:03x}: FIFO level stayed below "
            f"{BIW_WORDS_PER_LEG} for {BIW_LEVEL_POLLS} polls"
        )
    await seq.write(reg.FIFO_CTRL_REG_ADDR, reg_pack(FIFO_CTRL, ENABLE=0))
    return [await seq.read(reg.FIFO_RDATA_REG_ADDR) for _ in range(BIW_WORDS_PER_LEG)]


def _word_bytes(word: int) -> list[int]:
    """Bytes of a word, byte k from bits [8k+7:8k]."""
    return [(word >> (8 * k)) & 0xFF for k in range(BIW_WORD_BYTES)]


async def run_production_biw_scenario(tb: EntropySourceTb) -> None:
    """Grade the production BIW word on FIFO_RDATA where the lane roles do not change it.

    architecture.adoc (Decorrelation and BIW Mixing) states four gf_muladd instances,
    y = a*b + c over the AES field (0x1B), that reduce the 12 generator bytes to one 32-bit
    word; it does not state which lanes are a, b and c of each instance, or which byte each
    instance drives. Equal lanes give the same y in every byte whatever the assignment. With
    one lane at zero and the rest at m, only the byte of that lane's instance changes: to
    m*m when the lane is c, to m when it is a or b. Over the 12 lanes each byte must then
    see exactly one c lane and two a or b lanes. The assignment itself is logged as
    OBS-BIW-PACKING; a and b cannot be told apart because the product commutes.
    """
    muladd = EntropyBiwModel.gf256_muladd
    # The one-lane-zero legs need x*x + x, x*x and x distinct, which holds for any x other
    # than 0 and 1; they use x = FULL_BYTE_MASK.
    await tb.configure_fast_path(bypass_compressor=False, fifo_enable=False, module_enable=False)

    for stuck1, mask in (
        (0, FULL_BYTE_MASK),
        (ALL_LANES, FULL_BYTE_MASK),
        (ALL_LANES, BIW_EQUAL_LANE_MASK),
    ):
        lane_byte = mask if stuck1 else 0
        expected = muladd(lane_byte, lane_byte, lane_byte) * 0x01010101
        observed = await _production_biw_words(tb, stuck1, mask)
        chk(
            "BIW-EQUAL-LANES",
            all(word == expected for word in observed),
            "with all 12 generator bytes equal to x every BIW byte is x*x + x in GF(2^8) "
            "over 0x1B (architecture.adoc, Decorrelation and BIW Mixing; entropy_source.rdl "
            "CTRL.SHA256_WHITENING_ENABLE)",
            lane_byte=f"0x{lane_byte:02x}",
            expected=f"0x{expected:08x}",
            observed=[f"0x{word:08x}" for word in observed],
        )

    base = muladd(FULL_BYTE_MASK, FULL_BYTE_MASK, FULL_BYTE_MASK)
    c_zero = muladd(FULL_BYTE_MASK, FULL_BYTE_MASK, 0)
    ab_zero = muladd(0, FULL_BYTE_MASK, FULL_BYTE_MASK)
    c_lanes: list[list[int]] = [[] for _ in range(BIW_WORD_BYTES)]
    ab_lanes: list[list[int]] = [[] for _ in range(BIW_WORD_BYTES)]
    for lane in range(LANE_COUNT):
        observed = await _production_biw_words(tb, ALL_LANES & ~(1 << lane), FULL_BYTE_MASK)
        word_bytes = _word_bytes(observed[0])
        changed = [k for k, value in enumerate(word_bytes) if value != base]
        odd = word_bytes[changed[0]] if len(changed) == 1 else None
        chk(
            "BIW-ONE-LANE-ZERO",
            all(word == observed[0] for word in observed) and odd in (c_zero, ab_zero),
            "with one generator byte zero and the rest 0xff exactly one BIW byte leaves "
            "x*x + x and reads x*x (lane is c) or x (lane is a or b) (architecture.adoc, "
            "Decorrelation and BIW Mixing)",
            lane=lane,
            base=f"0x{base:02x}",
            c_zero=f"0x{c_zero:02x}",
            ab_zero=f"0x{ab_zero:02x}",
            changed_bytes=changed,
            observed=[f"0x{word:08x}" for word in observed],
        )
        (c_lanes if odd == c_zero else ab_lanes)[changed[0]].append(lane)

    chk(
        "BIW-GROUPING",
        all(len(c_lanes[k]) == 1 and len(ab_lanes[k]) == 2 for k in range(BIW_WORD_BYTES)),
        "each of the four BIW bytes is one gf_muladd of three distinct generators: one c "
        "and two a or b (architecture.adoc, Decorrelation and BIW Mixing)",
        c_lanes_by_byte=c_lanes,
        ab_lanes_by_byte=ab_lanes,
    )
    cocotb.log.info(
        "OBS-BIW-PACKING: %s; no specification states the lane roles or the byte order",
        " ".join(
            f"bits[{8 * k + 7}:{8 * k}]=c:{c_lanes[k]},ab:{ab_lanes[k]}"
            for k in range(BIW_WORD_BYTES)
        ),
    )


async def fifo_push(tb: EntropySourceTb, value: int, churn: bool = False) -> None:
    dut = tb.dut
    dut.fifo_wdata.value = value
    dut.fifo_churn_enable.value = int(churn)
    dut.fifo_push.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.fifo_push.value = 0


async def fifo_pop(tb: EntropySourceTb) -> int:
    dut = tb.dut
    value = int(dut.fifo_rdata.value)
    dut.fifo_pop.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.fifo_pop.value = 0
    return value


async def fifo_flush(tb: EntropySourceTb) -> None:
    tb.dut.fifo_clear.value = 1
    await RisingEdge(tb.dut.clk)
    await FallingEdge(tb.dut.clk)
    tb.dut.fifo_clear.value = 0


async def sha_condition_words(
    tb: EntropySourceTb,
    words: Iterable[int],
    *,
    enable: bool,
) -> list[int]:
    """Feed words through the standalone SHA-256 leaf and collect its outputs."""
    dut = tb.dut
    words = list(words)
    dut.sha_enable.value = int(enable)
    dut.sha_whitened_ready.value = 1
    outputs: list[int] = []
    if not enable:
        for word in words:
            dut.sha_entropy_data.value = word
            dut.sha_entropy_valid.value = 1
            await Timer(1, unit="ns")
            assert int(dut.sha_entropy_ready.value) == 1
            assert int(dut.sha_whitened_valid.value) == 1
            outputs.append(int(dut.sha_whitened_data.value))
            await RisingEdge(dut.clk)
            await FallingEdge(dut.clk)
            dut.sha_entropy_valid.value = 0
        return outputs

    for word in words:
        dut.sha_entropy_data.value = word
        dut.sha_entropy_valid.value = 1
        for _ in range(1000):
            await RisingEdge(dut.clk)
            if int(dut.sha_entropy_ready.value):
                break
        else:
            raise AssertionError("SHA conditioner did not accept input")
        if int(dut.sha_whitened_valid.value):
            outputs.append(int(dut.sha_whitened_data.value))
        await FallingEdge(dut.clk)
        dut.sha_entropy_valid.value = 0

    target = 8 if enable else len(words)
    for _ in range(1000):
        if int(dut.sha_whitened_valid.value):
            outputs.append(int(dut.sha_whitened_data.value))
        if len(outputs) >= target:
            await RisingEdge(dut.clk)
            await FallingEdge(dut.clk)
            break
        await RisingEdge(dut.clk)
        await FallingEdge(dut.clk)
    return outputs


def expected_sha_words(words: Iterable[int]) -> list[int]:
    model = EntropySha256Model(16)
    for word in words:
        model.push_word(word)
    return model.get_digest_words()
