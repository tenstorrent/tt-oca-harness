# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""One sample of the TAP reset inputs and of the two TAP resets the DTP drives.

``DtpTapResetMonitor`` publishes one item per time step in which any of them
changes. ``rst_n`` and ``chrst_n`` are the reset members of the boundary-scan
host scan control output. The SV-UVM twin is ``dtp_tap_reset_item``.
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["DtpTapResetItem"]


@dataclass(frozen=True)
class DtpTapResetItem:
    """The reset inputs, the reset source in use, and the two outputs (``None`` for X or Z)."""

    trst_n: int
    pwr_on_rst_n: int
    tlr_rst_bypassed: bool
    rst_n: int | None
    chrst_n: int | None
    time_ns: float
