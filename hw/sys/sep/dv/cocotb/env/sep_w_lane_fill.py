# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Inactive-lane fill on the W channel of one SEP AXI agent.

The VIP backend builds each W beat with 0 on the lanes whose WSTRB bit is 0. While
a fill is armed, a wrapper on the W-channel ``send`` replaces those bytes on the
beat object just before it is queued, and keeps WSTRB and the active lanes as they
are. The wrapper changes no channel timing: AW and W leave as the plain access
issues them.
"""

from __future__ import annotations


class SepWLaneFill:
    """Arm, disarm and remove the inactive-lane fill of ``agent``'s W channel."""

    def __init__(self, agent) -> None:
        self._w_channel = agent.driver.axi.driver.channels["w_delay"]
        self._fill: int | None = None

    def arm(self, fill: int) -> None:
        """Drive ``fill`` on every inactive lane of the next W beats."""
        self._fill = fill
        if "send" in vars(self._w_channel):
            return
        original = self._w_channel.send

        async def send(beat, _orig=original):
            if self._fill is not None:
                strb = int(beat.wstrb)
                active = 0
                for lane in range(8):
                    if strb >> lane & 1:
                        active |= 0xFF << (8 * lane)
                beat.wdata = (int(beat.wdata) & active) | (self._fill & ~active)
            await _orig(beat)

        self._w_channel.send = send

    def disarm(self) -> None:
        self._fill = None

    def restore(self) -> None:
        """Disarm and remove the wrapper from the W channel."""
        self._fill = None
        if "send" in vars(self._w_channel):
            del self._w_channel.send
