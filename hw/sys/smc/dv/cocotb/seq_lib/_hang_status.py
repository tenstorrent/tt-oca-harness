# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Compare every HANG_DET_*_CTRL.irq bit against the detectors expected to be firing."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from .smc_addr_map import (
    HANG_DET_DATA_ACCEL_CTRL,
    HANG_DET_FIRE,
    HANG_DET_IRQ,
    HANG_DET_SEP_AXI_CTRL,
    HANG_DET_SYS_AXI_CTRL,
)

_CTRL_REGS = (
    ("SYS", HANG_DET_SYS_AXI_CTRL),
    ("SEP", HANG_DET_SEP_AXI_CTRL),
    ("DATA", HANG_DET_DATA_ACCEL_CTRL),
)


async def check_hang_status(
    read: Callable[[str, int], Awaitable[int]],
    label: str,
    firing: set[str],
    control: dict[str, int] | None = None,
) -> None:
    """Read all three CTRL registers through ``read``; only ``firing`` may have ``irq`` set.

    Reading all three on every call is what catches an ``irq`` bit wired to the
    wrong detector: the fired detector's bit alone would not.

    ``control`` maps a detector to the enable, irq_en and irq_test bits its CTRL
    must hold in the same read (the three are ``sw = rw`` in smc_base_config.rdl),
    so a caller that grades a quiet interrupt also shows its write is in the register.
    """
    got = {}
    for name, addr in _CTRL_REGS:
        rdata = await read(f"{label}_{name}_CTRL_IRQ", addr)
        got[name] = int(bool(rdata & HANG_DET_IRQ))
        if control is not None and name in control:
            assert rdata & HANG_DET_FIRE == control[name], (
                f"{label}: HANG_DET_{name}_CTRL reads 0x{rdata:x}, its enable, irq_en and "
                f"irq_test bits should be 0x{control[name]:x}"
            )
    want = {name: int(name in firing) for name, _addr in _CTRL_REGS}
    assert got == want, f"{label}: HANG_DET_*_CTRL.irq read {got}, want {want}"
