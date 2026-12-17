# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO pad shim sanity: CONTROL reset value, write/read law, primary path.

Scenarios, each graded on all three parameter sets:

1. Reset value: CONTROL reads drive strength ``3'b010`` with every other
   software control zero (doc/memmap.adoc, "Reset Values"), ``strap_valid``
   equal to the instance's ``INPUT_BY_DEFAULT`` and ``strap_value`` equal to
   the pad level held through cold reset (doc/architecture.adoc, "Reset and
   Strap Capture").
2. Write/read law with an aliasing guard: a distinct value lands in each
   instance before any readback; an all-ones write sets exactly the fields
   the RDL declares read-write and leaves the read-only strap fields alone;
   an all-zeros write clears them.
3. Primary data path: with ``CONTROL.hw2_ovrd`` clear the pad output, output
   enable and input enable follow the primary plane, ``pad2core_o`` carries
   the pad input and ``pad2core_ovrd_o`` is low (doc/architecture.adoc,
   "Operation").
4. Primary reset: ``rst_primary_ni`` alone returns CONTROL to its reset
   value ("Reset and Strap Capture").

Last, the test accesses every word between the end of the ``gpio_ctrl`` slot
and the end of the aperture the shim decodes. No GPIO document states what
the shim answers there, so the responses and the CONTROL value afterwards
are logged as observations and nothing is graded.
"""

from __future__ import annotations

import itertools
import random

import cocotb
from gpio_shim_base_test import (
    CONTROL_ADDR,
    CONTROL_RW_MASK,
    CTRL,
    CTRL_SLOT_END,
    VARIANTS,
    GpioShimTb,
    Planes,
    control_field,
    expected_datapath,
    random_seed,
)

STRAP_VALID_LSB = control_field("strap_valid")[0]
STRAP_VALUE_LSB = control_field("strap_value")[0]

# The shim decodes the low address bits that span the gpio_wrap aperture, so
# the words between the end of the gpio_ctrl slot and the next power of two
# are the ones it can tell from CONTROL.
APERTURE_END = 1 << (CTRL_SLOT_END - 1).bit_length()
OUT_OF_SLOT = tuple(range(CTRL_SLOT_END, APERTURE_END, 4))


def reset_value(variant, pad: int) -> int:
    """CONTROL after reset for an instance whose pad sat at ``pad`` in cold reset."""
    strap = pad if variant.input_by_default else 0
    return (
        CTRL.GPIO_CTRL_CONTROL_REG_DEFAULT
        | (variant.input_by_default << STRAP_VALID_LSB)
        | (strap << STRAP_VALUE_LSB)
    )


@cocotb.test()
async def gpio_shim_sanity_test(dut) -> None:
    tb = GpioShimTb(dut, name="gpio_shim_sanity_test")
    seed = random_seed()
    rng = random.Random(seed)
    tb.log.info("seed=%d", seed)

    pad = 1
    await tb.start(pad=pad)

    # ------------------------------------------------------------------
    tb.log.info("TEST 1: CONTROL reset value")
    for variant in VARIANTS:
        got = await tb.read_control(variant)
        tb.check(got, reset_value(variant, pad), f"{variant.name}: CONTROL after reset")
        tb.log.info("%s: CONTROL after reset = 0x%08x", variant.name, got)

    # ------------------------------------------------------------------
    tb.log.info("TEST 2: CONTROL write/read law")
    read_only = {v.name: reset_value(v, pad) & ~CONTROL_RW_MASK for v in VARIANTS}
    distinct = rng.sample(range(1, 1 << 32), len(VARIANTS))
    for variant, value in zip(VARIANTS, distinct):
        await tb.write_control(variant, value)
    for variant, value in zip(VARIANTS, distinct):
        got = await tb.read_control(variant)
        want = (value & CONTROL_RW_MASK) | read_only[variant.name]
        tb.check(got, want, f"{variant.name}: CONTROL after distinct write 0x{value:08x}")
    for value in (0xFFFF_FFFF, 0x0000_0000):
        for variant in VARIANTS:
            await tb.write_control(variant, value)
            got = await tb.read_control(variant)
            want = (value & CONTROL_RW_MASK) | read_only[variant.name]
            tb.check(got, want, f"{variant.name}: CONTROL after write 0x{value:08x}")
            tb.log.info("%s: wrote 0x%08x, read 0x%08x", variant.name, value, got)

    # ------------------------------------------------------------------
    tb.log.info("TEST 3: primary data path with CONTROL.hw2_ovrd clear")
    steps = 0
    for bits in itertools.product((0, 1), repeat=7):
        planes = Planes(*bits)
        tb.drive_planes(planes)
        await tb.settle()
        want = expected_datapath(planes, hw2_ovrd=0, force_primary=0)
        for variant in VARIANTS:
            tb.check(tb.datapath(variant), want, f"{variant.name}: primary path for {planes}")
        steps += 1
    tb.log.info("primary data path: %d plane combinations on %d instances", steps, len(VARIANTS))

    # ------------------------------------------------------------------
    tb.log.info("TEST 4: primary reset returns CONTROL to its reset value")
    for variant in VARIANTS:
        await tb.write_control(variant, 0xFFFF_FFFF)
        got = await tb.read_control(variant)
        tb.check(
            got & CONTROL_RW_MASK, CONTROL_RW_MASK, f"{variant.name}: CONTROL set before reset"
        )
    await tb.pulse_primary_reset()
    for variant in VARIANTS:
        got = await tb.read_control(variant)
        tb.check(got, reset_value(variant, pad), f"{variant.name}: CONTROL after primary reset")
        tb.log.info("%s: CONTROL after primary reset = 0x%08x", variant.name, got)

    # ------------------------------------------------------------------
    tb.log.info("OBSERVATION: accesses above the gpio_ctrl slot (not graded)")
    graded = tb.checks
    for variant in VARIANTS:
        seq = tb.seqs[variant.name]
        before = await tb.read_control(variant)
        for addr in OUT_OF_SLOT:
            read = await seq.read_result(addr, check_response=False, allow_timeout=True)
            write = await seq.write_result(
                addr, ~before & 0xFFFF_FFFF, check_response=False, allow_timeout=True
            )
            tb.observe(f"read response above the slot (0x{addr:02x})", read.resp)
            tb.observe(f"read data above the slot (0x{addr:02x})", f"0x{read.data:08x}")
            tb.observe(f"write response above the slot (0x{addr:02x})", write.resp)
        after = await seq.read_result(CONTROL_ADDR, check_response=False, allow_timeout=True)
        tb.observe("CONTROL changed by a write above the slot", after.data != before)
    tb.log_observations()
    assert tb.checks == graded, "an observation was counted as a check"

    # Reset value, three write/read passes, 2**7 plane combinations, and the
    # set-then-reset pair, each on every instance.
    want_checks = len(VARIANTS) * (1 + 3 + 2**7 + 2)
    assert tb.checks == want_checks, f"{tb.checks} checks ran, expected {want_checks}"
    tb.log.info("gpio_shim_sanity_test: %d checks passed", tb.checks)
