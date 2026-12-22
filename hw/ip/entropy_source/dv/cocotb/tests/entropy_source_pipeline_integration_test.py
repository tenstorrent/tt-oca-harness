# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Decorrelator, conditioner, and FIFO integration scenarios.

The conditioner inputs are the observed decorrelator samples, which the bench model packs in
the compressor-bypass word order (architecture.adoc, Decorrelation and BIW Mixing). No DUT
packing is graded here.
"""

import cocotb
from entropy_source_base_test import EntropySourceTb, chk
from entropy_source_scenarios import (
    expected_sha_words,
    fifo_pop,
    fifo_push,
    run_decorrelator_scenario,
    sha_condition_words,
)
from models.entropy_conditioning_model import EntropyBiwModel


async def _pipeline(dut, *, divider: int, seed: int):
    tb = EntropySourceTb(dut, "pipeline_integration")
    await tb.start()
    _, samples = await run_decorrelator_scenario(
        tb,
        bypass_mask=0,
        divider=divider,
        cycles=(divider + 1) * 18,
        seed=seed,
    )
    words = [
        word for sample in samples for word in EntropyBiwModel.bypass_words_from_packed(sample)
    ]
    inputs = words[:16]
    assert len(inputs) == 16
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
