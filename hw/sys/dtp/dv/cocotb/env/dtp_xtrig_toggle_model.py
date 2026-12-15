# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Toggle-lane model from the toggle-mode rules of the cross-trigger port.

Each prediction is a tuple of window cycles, judged against a trace the bench
sampled once per ``clk_i`` cycle. The SV-UVM twin is
``uvm/env/dtp_xtrig_toggle_model.svh``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .dtp_xtrig_types import XTRIG_CT_DST_LATENCY

__all__ = [
    "XTRIG_TOGGLE_TX_LATENCY",
    "DtpXtrigToggleModel",
    "DtpXtrigToggleTransmit",
    "high_cycles",
    "level_changes",
    "rise_cycles",
]

# Cycles from an accepted ct_src pulse to the ctm_src_req level change it
# causes: the toggle register, then the registered pad output.
XTRIG_TOGGLE_TX_LATENCY = 2


@dataclass(frozen=True)
class DtpXtrigToggleTransmit:
    """The ``ct_src`` pulses a lane accepts and discards, and the level changes it transmits."""

    accepted: tuple[int, ...]
    discarded: tuple[int, ...]
    changes: tuple[int, ...]


class DtpXtrigToggleModel:
    """One internal lane in toggle mode with its ``stretch_mult``.

    Transmit: a ``ct_src`` pulse while no hold is active is accepted. It
    changes the lane's ``ctm_src_req`` level ``XTRIG_TOGGLE_TX_LATENCY``
    cycles later and starts a hold that is active for ``stretch_mult + 1``
    cycles after the accepting cycle. A pulse while the hold is active is
    discarded and does not restart it, so each level lasts at least
    ``hold_cycles``.

    Receive: each level change of ``ctm_dst_req`` gives one ``ct_dst`` pulse
    ``XTRIG_CT_DST_LATENCY`` cycles later. The level a trace starts on is the
    reference and gives none, as the level a lane holds when it leaves reset.
    """

    def __init__(self, stretch_mult: int) -> None:
        self.stretch_mult = stretch_mult

    @property
    def hold_cycles(self) -> int:
        """The shortest time a transmitted level lasts."""
        return self.stretch_mult + 2

    def transmit(self, ct_src: Sequence[int]) -> DtpXtrigToggleTransmit:
        """Judge each ``ct_src`` pulse of a trace that starts with no hold active."""
        accepted: list[int] = []
        discarded: list[int] = []
        free_at = 0
        for cycle, pulse in enumerate(ct_src):
            if not pulse:
                continue
            if cycle >= free_at:
                accepted.append(cycle)
                free_at = cycle + self.hold_cycles
            else:
                discarded.append(cycle)
        return DtpXtrigToggleTransmit(
            accepted=tuple(accepted),
            discarded=tuple(discarded),
            changes=tuple(cycle + XTRIG_TOGGLE_TX_LATENCY for cycle in accepted),
        )

    @staticmethod
    def receive(levels: Sequence[int]) -> tuple[int, ...]:
        """``ct_dst`` cycles that the ``ctm_dst_req`` levels of a trace give."""
        return tuple(cycle + XTRIG_CT_DST_LATENCY for cycle in level_changes(levels))


def high_cycles(levels: Sequence[int]) -> tuple[int, ...]:
    """Cycles at which a trace is high."""
    return tuple(cycle for cycle, level in enumerate(levels) if level)


def level_changes(levels: Sequence[int]) -> tuple[int, ...]:
    """Cycles at which a trace differs from the sample before."""
    return tuple(cycle for cycle in range(1, len(levels)) if levels[cycle] != levels[cycle - 1])


def rise_cycles(levels: Sequence[int]) -> tuple[int, ...]:
    """Cycles at which a trace rises from the sample before."""
    return tuple(
        cycle for cycle in range(1, len(levels)) if levels[cycle] and not levels[cycle - 1]
    )
