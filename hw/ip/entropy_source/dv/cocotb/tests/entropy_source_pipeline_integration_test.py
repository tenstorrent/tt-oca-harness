# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Decorrelator, conditioner, and FIFO integration scenarios.

The leaf legs (test_minimal_pipeline, test_default_pipeline) chain the standalone
decorrelator, SHA-256 and FIFO leaves through the bench: the bench model packs the observed
decorrelator samples in the compressor-bypass word order, feeds them to the SHA-256 leaf and
pushes the digest into the FIFO leaf. test_dut_pipeline_digest grades the production DUT's
own decorrelator, BIW, SHA-256 and FIFO path on FIFO_RDATA.
"""

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import ClockCycles
from entropy_source_base_test import ALL_LANES, EntropySourceTb, chk, ctrl, reg_field, reg_pack
from entropy_source_scenarios import (
    BIW_FLUSH_CYCLES,
    BIW_LEVEL_POLLS,
    CTRL,
    FIFO_CTRL,
    FULL_BYTE_MASK,
    LANE_COUNT,
    expected_sha_words,
    fifo_pop,
    fifo_push,
    run_decorrelator_scenario,
    sha_condition_words,
)
from models.entropy_conditioning_model import EntropyBiwModel
from models.entropy_decorrelator_model import SR_LENGTH, EntropyDecorrelatorModel

SHA_BLOCK_WORDS = 16
SHA_DIGEST_WORDS = 8
DUT_DIGESTS = 2
# With every lane's noise held at 1 and the feedback on, the chain bit sequence repeats
# every 2 * SR_LENGTH shifts (x[n] = 1 ^ x[n - 29]), so this divider gives the same byte on
# every sample and every SHA block holds 16 equal BIW words whichever sample the boot gate
# passes first.
DUT_DECORRELATOR_DIV = 2 * SR_LENGTH - 1
FIFO_STATUS = reg.ENTROPY_SOURCE_FIFO_STATUS_REG_FIELDS
SHA_STATUS = reg.ENTROPY_SOURCE_SHA256_STATUS_REG_FIELDS
DECOR_CTRL = reg.ENTROPY_SOURCE_DECORRELATOR_CTRL_REG_FIELDS
OSC_ENABLE = reg.ENTROPY_SOURCE_RING_OSC_ENABLE_REG_FIELDS


async def _pipeline(dut, *, divider: int, seed: int):
    tb = EntropySourceTb(dut, "pipeline_integration")
    await tb.start()
    _, samples = await run_decorrelator_scenario(
        tb,
        bypass_mask=0,
        divider=divider,
        cycles=(divider + 1) * 18,
        seed=seed,
        leg=f"pipeline_leaf_divider_{divider}",
    )
    words = [
        word for sample in samples for word in EntropyBiwModel.bypass_words_from_packed(sample)
    ]
    inputs = words[:SHA_BLOCK_WORDS]
    chk(
        "PIPE-INPUTS",
        len(inputs) == SHA_BLOCK_WORDS,
        "the graded leaf decorrelator samples fill one 16-word SHA-256 block "
        "(architecture.adoc, SHA-256 Whitening)",
        samples=len(samples),
        words=len(words),
        inputs=len(inputs),
    )
    digest = await sha_condition_words(tb, inputs, enable=True)
    expected = expected_sha_words(inputs)
    chk(
        "PIPE-SHA-DIGEST",
        digest == expected,
        "16 input words give the 8-word SHA-256 digest of their big-endian byte stream "
        "(architecture.adoc, SHA-256 Whitening; FIPS 180-4)",
        inputs=len(inputs),
        expected=[f"0x{word:08x}" for word in expected],
        observed=[f"0x{word:08x}" for word in digest],
    )
    for word in digest:
        await fifo_push(tb, word)
    popped = [await fifo_pop(tb) for _ in digest]
    chk(
        "PIPE-FIFO-ROUNDTRIP",
        popped == digest,
        "the FIFO returns the pushed digest words in order (architecture.adoc, Output FIFO)",
        pushed=[f"0x{word:08x}" for word in digest],
        popped=[f"0x{word:08x}" for word in popped],
    )


@cocotb.test()
async def test_minimal_pipeline(dut):
    await _pipeline(dut, divider=3, seed=1)


@cocotb.test()
async def test_default_pipeline(dut):
    await _pipeline(dut, divider=7, seed=0x12345678)


def _dut_pipeline_golden() -> tuple[int, int, list[int]]:
    """Return the decorrelator byte, the BIW word and the SHA-256 digest of one block.

    Every lane fills its chain with ones in feedback bypass, then runs with feedback on from
    that state, its divider restarted (architecture.adoc, Decorrelation and BIW Mixing).
    """
    model = EntropyDecorrelatorModel()
    for lane in range(LANE_COUNT):
        model.init(lane, DUT_DECORRELATOR_DIV, 1, FULL_BYTE_MASK)
    for _ in range(BIW_FLUSH_CYCLES):
        model.step_all(ALL_LANES)
    for lane in range(LANE_COUNT):
        model.set_enable(lane, 0)
        model.set_bypass(lane, 0)
        model.set_divider(lane, DUT_DECORRELATOR_DIV)
        model.set_enable(lane, 1)
    samples = []
    while len(samples) < 3:
        model.step_all(ALL_LANES)
        if model.output_valid(0):
            samples.append(model.get_output(0))
    if len(set(samples)) != 1:
        raise AssertionError(f"golden decorrelator samples are not constant: {samples}")
    lane_byte = samples[0]
    word = EntropyBiwModel.gf256_muladd(lane_byte, lane_byte, lane_byte) * 0x01010101
    return lane_byte, word, expected_sha_words([word] * SHA_BLOCK_WORDS)


@cocotb.test()
async def test_dut_pipeline_digest(dut):
    """Grade the production decorrelator, BIW, SHA-256 and FIFO path on FIFO_RDATA.

    All 12 lanes carry the same stream, so every BIW byte is x*x + x over 0x1B whichever
    lanes feed each gf_muladd (architecture.adoc, Decorrelation and BIW Mixing), and the
    digest is the SHA-256 of 16 equal words (architecture.adoc, SHA-256 Whitening;
    FIPS 180-4). The stream is constant, so this leg cannot see a word lost, duplicated or
    reordered inside a SHA block, the BIW output byte order, or the SHA input byte order.
    The leaf legs grade SHA word and byte order on distinct words; the BIW byte order has no
    specification source and is logged as OBS-BIW-PACKING.
    """
    tb = EntropySourceTb(dut, "pipeline_dut_digest")
    await tb.start(disable_dut=False)
    seq = tb.seq
    tb.set_noise("stuck1")
    await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        module_enable=False,
        decorrelator_div=DUT_DECORRELATOR_DIV,
    )
    await ClockCycles(dut.clk, BIW_FLUSH_CYCLES)
    await seq.write(reg.RING_OSC_ENABLE_REG_ADDR, 0)
    await seq.write(
        reg.DECORRELATOR_CTRL_REG_ADDR,
        reg_pack(DECOR_CTRL, BYPASS=0, SAMPLE_CLK_DIV=DUT_DECORRELATOR_DIV),
    )
    level = reg_field(FIFO_STATUS, "LEVEL", await seq.read(reg.FIFO_STATUS_REG_ADDR))
    sha_inputs = reg_field(SHA_STATUS, "INPUT_COUNT", await seq.read(reg.SHA256_STATUS_REG_ADDR))
    ctrl(
        "PIPE-DUT-IDLE",
        level == 0 and sha_inputs == 0,
        "before the run the main FIFO is empty and the SHA-256 block holds no word",
        fifo_level=level,
        sha_input_count=sha_inputs,
    )
    await seq.write(reg.FIFO_CTRL_REG_ADDR, reg_pack(FIFO_CTRL, ENABLE=1))
    await seq.write(reg.RING_OSC_ENABLE_REG_ADDR, reg_pack(OSC_ENABLE, ENABLE=ALL_LANES))
    await seq.write(reg.CTRL_REG_ADDR, reg_pack(CTRL, MODULE_ENABLE=1, SHA256_WHITENING_ENABLE=1))
    target = DUT_DIGESTS * SHA_DIGEST_WORDS
    for _ in range(BIW_LEVEL_POLLS):
        level = reg_field(FIFO_STATUS, "LEVEL", await seq.read(reg.FIFO_STATUS_REG_ADDR))
        if level >= target:
            break
    else:
        raise AssertionError(f"FIFO level stayed below {target} for {BIW_LEVEL_POLLS} polls")
    observed = [await seq.read(reg.FIFO_RDATA_REG_ADDR) for _ in range(target)]

    lane_byte, word, digest = _dut_pipeline_golden()
    chk(
        "PIPE-DUT-DIGEST",
        observed == digest * DUT_DIGESTS,
        "with every lane at 1 the decorrelated byte, its BIW word x*x + x over 0x1B and the "
        "SHA-256 digest of 16 such words reach FIFO_RDATA in digest order (architecture.adoc, "
        "Decorrelation and BIW Mixing, SHA-256 Whitening, Output FIFO; FIPS 180-4)",
        divider=DUT_DECORRELATOR_DIV,
        lane_byte=f"0x{lane_byte:02x}",
        biw_word=f"0x{word:08x}",
        expected=[f"0x{value:08x}" for value in digest],
        observed=[f"0x{value:08x}" for value in observed],
    )
