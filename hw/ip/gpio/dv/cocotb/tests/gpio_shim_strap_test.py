# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO pad shim strap latch: captured in cold reset, held through the rest.

Contract (doc/architecture.adoc, "Reset and Strap Capture"): with
``INPUT_BY_DEFAULT = 1`` the strap latch follows the pad while cold reset is
asserted and holds the level when cold reset is released; it is a
level-sensitive latch, not a sample on a clock edge. With the parameter
clear the captured value is zero. ``CONTROL.strap_value`` and
``captured_strap_o`` report the captured level, ``CONTROL.strap_valid``
reflects ``INPUT_BY_DEFAULT``, and a primary reset alone does not recapture.

One round, for a strap level ``v``:

1. In cold reset the pad moves twice between two rising clock edges and the
   capture output follows each move (transparent, and not clocked).
2. Cold reset is released with the pad at ``v``; the pad then moves away and
   the capture holds ``v`` on the pin and in CONTROL, while ``pad2core_o``
   shows the pad did move.
3. A primary reset alone, with the pad at the opposite level, leaves the
   capture at ``v`` on the pin and in CONTROL.
4. A new cold reset recaptures the opposite level.

Rounds run for ``v = 1``, ``v = 0`` and seeded random levels. The instance
built with ``INPUT_BY_DEFAULT = 0`` must report zero throughout.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, Timer
from gpio_shim_base_test import VARIANTS, GpioShimTb, random_seed

RANDOM_ROUNDS = 6


def captured(variant, level: int) -> int:
    """What an instance reports for a strap level, given its parameter."""
    return level if variant.input_by_default else 0


async def check_strap(tb: GpioShimTb, level: int, what: str, *, registers: bool) -> None:
    for variant in VARIANTS:
        want = captured(variant, level)
        tb.check(tb.captured_strap(variant), want, f"{variant.name}: captured_strap_o {what}")
        if registers:
            reg = await tb.read_control_fields(variant)
            tb.check(reg.f.strap_value, want, f"{variant.name}: CONTROL.strap_value {what}")
            tb.check(
                reg.f.strap_valid,
                variant.input_by_default,
                f"{variant.name}: CONTROL.strap_valid {what}",
            )


async def strap_round(tb: GpioShimTb, level: int, tag: str) -> None:
    dut = tb.dut
    other = 1 - level

    # 1. Transparent in cold reset, between two rising clock edges.
    await tb.assert_cold_reset()
    await RisingEdge(dut.clk)
    for pad in (other, level, other):
        await Timer(1, "ns")
        dut.gpio_in.value = pad
        await Timer(1, "ns")
        await check_strap(tb, pad, f"following the pad at {pad} in cold reset", registers=False)

    # 2. Release with the pad at `level`, then move the pad away.
    dut.gpio_in.value = level
    await Timer(1, "ns")
    await tb.release_cold_reset()
    dut.gpio_in.value = other
    await ClockCycles(dut.clk, 3)
    for variant in VARIANTS:
        tb.check(tb.datapath(variant).pad2core, other, f"{variant.name}: pad2core_o after release")
    await check_strap(tb, level, f"held at {level} after cold reset release", registers=True)
    for _ in range(4):
        dut.gpio_in.value = 1 - int(dut.gpio_in.value)
        await ClockCycles(dut.clk, 1)
        await check_strap(tb, level, f"held at {level} while the pad toggles", registers=False)

    # 3. Primary reset alone does not recapture.
    dut.gpio_in.value = other
    await tb.pulse_primary_reset()
    await check_strap(tb, level, f"held at {level} through a primary reset", registers=True)

    # 4. A new cold reset recaptures.
    await tb.assert_cold_reset()
    await check_strap(tb, other, f"recaptured at {other} by a new cold reset", registers=False)
    await tb.release_cold_reset()
    dut.gpio_in.value = level
    await ClockCycles(dut.clk, 3)
    await check_strap(tb, other, f"held at {other} after the second release", registers=True)
    tb.log.info("%s: strap level %d captured, held, kept through primary reset", tag, level)


@cocotb.test()
async def gpio_shim_strap_test(dut) -> None:
    tb = GpioShimTb(dut, name="gpio_shim_strap_test")
    seed = random_seed()
    rng = random.Random(seed)
    tb.log.info("seed=%d", seed)

    await tb.start()

    levels = [1, 0] + [rng.randint(0, 1) for _ in range(RANDOM_ROUNDS)]
    for index, level in enumerate(levels):
        await strap_round(tb, level, f"round {index}")

    capturing = sum(v.input_by_default for v in VARIANTS)
    assert 0 < capturing < len(VARIANTS), "bench must hold both INPUT_BY_DEFAULT settings"
    # Per round and instance: the pin at 3 pad moves in cold reset, pad2core_o
    # after release, the pin at 4 pad toggles, the pin after the new cold
    # reset (9 pin-only checks), and pin + strap_value + strap_valid at the
    # three points where CONTROL is read (9 checks).
    want_checks = len(levels) * len(VARIANTS) * (9 + 9)
    assert tb.checks == want_checks, f"{tb.checks} checks ran, expected {want_checks}"
    tb.log.info(
        "gpio_shim_strap_test: %d checks passed over %d rounds, %d capturing instance(s)",
        tb.checks,
        len(levels),
        capturing,
    )
