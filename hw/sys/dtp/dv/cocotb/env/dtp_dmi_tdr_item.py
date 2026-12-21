# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""One rising edge of the external TCK on the DMI TDR ports of the three bridges.

In the build without the TAP, an external JTAG block drives each JTAG2AXI
bridge through its DMI TDR port: a ``jtag_tap_pkg::dmi_tdr_req_t`` request
(TCK, the capture and update strobes, and the update value) and a
``dmi_tdr_rsp_t`` capture value. ``DtpDmiTdrMonitor`` publishes one item per
rising edge of that TCK, with one ``DtpDmiTdrPort`` per bridge, keyed by the
bridge name of ``JTAG2AXI_TARGETS``. The SV-UVM twin is ``dtp_dmi_tdr_item``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .dtp_types import (
    DMI_LEN,
    DMI_TDR_REQ_CAPTURE_BIT,
    DMI_TDR_REQ_TCK_BIT,
    DMI_TDR_REQ_UPDATE_BIT,
)

__all__ = ["DtpDmiTdrItem", "DtpDmiTdrPort"]

_DMI_MASK = (1 << DMI_LEN) - 1


@dataclass(frozen=True)
class DtpDmiTdrPort:
    """One bridge's DMI TDR port on one rising edge of the external TCK.

    ``capture`` and ``update`` are the strobes, and ``tdr`` the update value,
    that the edge samples. ``rsp`` is the capture value that the port presents
    just before the edge, or ``None`` when it holds an X or Z bit.
    """

    capture: bool
    update: bool
    tdr: int
    rsp: int | None

    @classmethod
    def from_request(cls, request: int, rsp: int | None) -> DtpDmiTdrPort:
        """The port from its ``dmi_tdr_req_t`` request word and its capture value."""
        return cls(
            capture=bool((request >> DMI_TDR_REQ_CAPTURE_BIT) & 0x1),
            update=bool((request >> DMI_TDR_REQ_UPDATE_BIT) & 0x1),
            tdr=request & _DMI_MASK,
            rsp=rsp,
        )

    @staticmethod
    def tck(request: int) -> int:
        """The TCK level of a ``dmi_tdr_req_t`` request word."""
        return (request >> DMI_TDR_REQ_TCK_BIT) & 0x1


@dataclass(frozen=True)
class DtpDmiTdrItem:
    """The three DMI TDR ports on one rising edge of the external TCK, at ``time_ns``."""

    ports: Mapping[str, DtpDmiTdrPort]
    time_ns: float

    def describe(self) -> str:
        """The strobes of the edge, for a log line."""
        strobes = []
        for name, port in self.ports.items():
            if port.capture:
                strobes.append(f"{name}:capture")
            if port.update:
                strobes.append(f"{name}:update tdr=0x{port.tdr:x}")
        return " ".join(strobes) or "idle"
