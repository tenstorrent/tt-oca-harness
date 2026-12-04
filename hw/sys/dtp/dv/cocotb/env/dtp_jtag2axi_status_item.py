# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Expected capture of a JTAG2AXI SINGLE_OP or SERIES_CTRL scan.

Published by ``DtpJtag2AxiStatusRefModel`` for the scoreboard to pair with
the reconstructed scan: the status field the bridge must present and, for a
completed read, the read data; with SINGLE_OP field grading on, also the
size, wstrb and address fields and, after a write, the data field.
``compare=False`` pairs and drops without a record (a scan that is not a
status capture, one inside the CDC settle window after a completion, or one
``DtpJtag2AxiModel`` exempts). The SV-UVM twin is
``dtp_jtag2axi_status_item``.
"""

from __future__ import annotations

from dataclasses import dataclass

from .dtp_types import DtpJtag2AxiStatus

__all__ = ["DtpJtag2AxiStatusItem"]


@dataclass(frozen=True)
class DtpJtag2AxiStatusItem:
    """Expected status, read data and SINGLE_OP fields of one bridge capture, or no contract."""

    compare: bool = True
    target: str = ""
    kind: str = ""
    status: DtpJtag2AxiStatus = DtpJtag2AxiStatus.SUCCESS
    # Read data is part of the contract only after a completed OKAY read.
    compare_rdata: bool = False
    rdata: int = 0
    rdata_mask: int = 0
    # The size, wstrb and address of the bridge's last SINGLE_OP Update-DR, and
    # the data field while that operation's data is the write data.
    compare_fields: bool = False
    size: int = 0
    wstrb: int = 0
    addr: int = 0
    compare_wdata: bool = False
    wdata: int = 0
    context: str = ""
    time_ns: float | None = None

    def describe(self) -> str:
        if not self.compare:
            return f"no-contract {self.target} {self.kind}"
        rdata = f" rdata=0x{self.rdata & self.rdata_mask:x}" if self.compare_rdata else ""
        fields = (
            f" size={self.size} wstrb=0x{self.wstrb:x} addr=0x{self.addr:x}"
            if self.compare_fields
            else ""
        )
        wdata = f" wdata=0x{self.wdata:x}" if self.compare_wdata else ""
        return f"{self.target} {self.kind} status={self.status.name}{rdata}{fields}{wdata}"
