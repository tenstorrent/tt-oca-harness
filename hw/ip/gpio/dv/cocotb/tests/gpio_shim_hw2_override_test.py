# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO pad shim secondary hardware function mux and ``force_primary_i``.

Contract (doc/architecture.adoc, "Operation" and "Pad Settings and
Secondary Function"): the secondary function replaces the primary data and
direction path when ``CONTROL.hw2_ovrd = 1`` and ``force_primary_i = 0``;
``force_primary_i`` restores the primary path regardless of the register
setting. While the secondary function is selected the pad input also
returns on ``pad2core_ovrd_o``, which is low otherwise; ``pad2core_o``
carries the pad input in either case. ``CONTROL.hw2_ovrd`` resets to zero on
the primary reset (doc/memmap.adoc, "Reset Values").

Scenarios, on all three instances:

1. All four combinations of ``hw2_ovrd`` and ``force_primary_i``, each over
   every combination of the two planes' data and enables and the pad input.
2. The primary reset, taken while the secondary function is selected,
   returns the pad to the primary plane.
"""

from __future__ import annotations

import itertools
import random
from collections import Counter

import cocotb
from gpio_shim_base_test import (
    VARIANTS,
    GpioShimTb,
    Planes,
    control_word,
    expected_datapath,
    random_seed,
)


@cocotb.test()
async def gpio_shim_hw2_override_test(dut) -> None:
    tb = GpioShimTb(dut, name="gpio_shim_hw2_override_test")
    seed = random_seed()
    rng = random.Random(seed)
    tb.log.info("seed=%d", seed)

    await tb.start()
    selected: Counter[str] = Counter()
    all_planes = [Planes(*bits) for bits in itertools.product((0, 1), repeat=7)]

    for hw2_ovrd in (0, 1, 0, 1):
        await tb.write_control_all(control_word(hw2_ovrd=hw2_ovrd))
        for force_primary in (0, 1):
            dut.force_primary.value = force_primary
            rng.shuffle(all_planes)
            for planes in all_planes:
                tb.drive_planes(planes)
                await tb.settle()
                want = expected_datapath(planes, hw2_ovrd=hw2_ovrd, force_primary=force_primary)
                for variant in VARIANTS:
                    tb.check(
                        tb.datapath(variant),
                        want,
                        f"{variant.name}: hw2_ovrd={hw2_ovrd} force_primary={force_primary} "
                        f"{planes}",
                    )
            plane = "secondary" if hw2_ovrd and not force_primary else "primary"
            selected[plane] += 1
            tb.log.info(
                "hw2_ovrd=%d force_primary=%d: %s plane on the pad, %d combinations",
                hw2_ovrd,
                force_primary,
                plane,
                len(all_planes),
            )
    # Two passes over hw2_ovrd = 0, 1, each with both values of force_primary:
    # the secondary plane is selected in one combination of four.
    assert dict(selected) == {"primary": 6, "secondary": 2}, f"plane selection {dict(selected)}"

    tb.log.info("primary reset while the secondary function is selected")
    dut.force_primary.value = 0
    # Planes that differ on every muxed signal, so the selected plane is visible.
    planes = Planes(
        core2pad=0,
        core2pad_en=1,
        pad2core_en=0,
        core2pad_ovrd=1,
        core2pad_en_ovrd=0,
        pad2core_en_ovrd=1,
        gpio_in=1,
    )
    tb.drive_planes(planes)
    await tb.settle()
    for variant in VARIANTS:
        tb.check(
            tb.datapath(variant),
            expected_datapath(planes, hw2_ovrd=1, force_primary=0),
            f"{variant.name}: secondary plane before the primary reset",
        )
    await tb.pulse_primary_reset()
    for variant in VARIANTS:
        tb.check(
            tb.datapath(variant),
            expected_datapath(planes, hw2_ovrd=0, force_primary=0),
            f"{variant.name}: primary plane after the primary reset",
        )
        reg = await tb.read_control_fields(variant)
        tb.check(reg.f.hw2_ovrd, 0, f"{variant.name}: CONTROL.hw2_ovrd after the primary reset")

    tb.log.info("gpio_shim_hw2_override_test: %d checks passed", tb.checks)
