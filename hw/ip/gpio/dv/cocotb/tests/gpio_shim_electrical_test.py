# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO pad shim electrical controls: defaults, ownership order, LSIO gate.

Contract (doc/architecture.adoc): the shim selects drive strength, pull
settings and input conditioning in the order hardware LSIO request,
``CONTROL.config_enable``, software-forced LSIO, then the parameter
defaults; both LSIO requests go through the disable gate; in register mode
CONTROL supplies ``drive_strength``, ``pull_enable_n0_scan``,
``pull_select`` and ``schmitt_select`` ("Pad Settings and Secondary
Function"). Cold reset forces the parameter defaults ("Reset and Strap
Capture").

Graded per owner: an LSIO owner, drive strength and both pull settings from
the external controls; ``CONTROL``, all four fields; the defaults and cold
reset, the two pull parameters. Observed and not graded, because no document
states them: the drive strength under the defaults and in cold reset, the
glitch-filter enable outside register mode, and ``gpio_sps``.

Each round picks external controls and CONTROL fields with different drive
strengths; the first two rounds also force the pull and conditioning bits of
the two sources to opposite values, both ways round, and the three instances
hold three different pull defaults, so every owner is told apart. Per round,
both values of ``config_enable`` are written and all sixteen combinations of
cold reset, ``ext_intf_sel_i``, ``reg_lsio_sel_i`` and ``reg_lsio_disable_i``
are graded on the pins. The number of steps each owner is selected for is
fixed by those loops and is checked exactly.
"""

from __future__ import annotations

import itertools
import random
from collections import Counter

import cocotb
from gpio_shim_base_test import (
    CONTROL_DRIVE_STRENGTH_RESET,
    VARIANTS,
    ExtControls,
    GpioShimTb,
    control_word,
    expected_electrical,
    random_seed,
)

RANDOM_ROUNDS = 8
ROUNDS = 2 + RANDOM_ROUNDS
# Select combinations per owner, out of the 32 of one round (16 selects times
# both values of config_enable): cold reset takes 16; hardware LSIO the 2
# combinations with ext_intf_sel set and the gate open, for either
# config_enable; CONTROL the other 6 with config_enable set; software LSIO
# the single remaining combination with reg_lsio_sel set and the gate open;
# the defaults the last 5.
OWNER_STEPS = {
    "cold-reset defaults": 16,
    "hardware LSIO": 4,
    "CONTROL": 6,
    "software LSIO": 1,
    "defaults": 5,
}


def pick_round(rng: random.Random, index: int):
    """External controls and CONTROL fields for one round."""
    drives = [d for d in range(8) if d != CONTROL_DRIVE_STRENGTH_RESET]
    ext_drive, reg_drive = rng.sample(drives, 2)
    if index < 2:
        # Opposite pull and conditioning settings on the two sources.
        bit = index
        ext = ExtControls(ext_drive, pull_en=bit, pull_sel=bit, gf_disable=bit)
        reg = {"pull_enable": 1 - bit, "pull_select": 1 - bit, "schmitt_select": bit}
    else:
        ext = ExtControls(ext_drive, rng.randint(0, 1), rng.randint(0, 1), rng.randint(0, 1))
        reg = {
            "pull_enable": rng.randint(0, 1),
            "pull_select": rng.randint(0, 1),
            "schmitt_select": rng.randint(0, 1),
        }
    return ext, reg_drive, reg


@cocotb.test()
async def gpio_shim_electrical_test(dut) -> None:
    tb = GpioShimTb(dut, name="gpio_shim_electrical_test")
    seed = random_seed()
    rng = random.Random(seed)
    tb.log.info("seed=%d", seed)

    await tb.start()
    owners: Counter[str] = Counter()

    for index in range(ROUNDS):
        ext, reg_drive, reg = pick_round(rng, index)
        tb.drive_ext(ext)
        for config_enable in (0, 1):
            control = control_word(drive_strength=reg_drive, config_enable=config_enable, **reg)
            await tb.write_control_all(control)
            for cold, ext_sel, sw_sel, disable in itertools.product((0, 1), repeat=4):
                dut.rst_cold_n.value = 1 - cold
                dut.ext_intf_sel.value = ext_sel
                dut.reg_lsio_sel.value = sw_sel
                dut.reg_lsio_disable.value = disable
                await tb.settle()
                for variant in VARIANTS:
                    owner, want = expected_electrical(
                        variant,
                        cold_reset=bool(cold),
                        ext_intf_sel=ext_sel,
                        reg_lsio_sel=sw_sel,
                        reg_lsio_disable=disable,
                        ext=ext,
                        control=control,
                    )
                    tb.check_electrical(
                        variant,
                        want,
                        f"{variant.name}: owner {owner} (cold={cold} ext_intf_sel={ext_sel} "
                        f"reg_lsio_sel={sw_sel} reg_lsio_disable={disable} "
                        f"config_enable={config_enable}, {ext}, CONTROL=0x{control:08x})",
                    )
                    owners[owner] += 1
            dut.rst_cold_n.value = 1
            await tb.settle()
        tb.log.info("round %d: %s, CONTROL fields drive=%d %s", index, ext, reg_drive, reg)

    want_owners = {owner: steps * ROUNDS * len(VARIANTS) for owner, steps in OWNER_STEPS.items()}
    assert dict(owners) == want_owners, f"owner steps {dict(owners)}, expected {want_owners}"
    tb.log_observations()
    tb.log.info(
        "gpio_shim_electrical_test: %d checks passed; per owner: %s",
        tb.checks,
        ", ".join(f"{owner}={owners[owner]}" for owner in OWNER_STEPS),
    )
