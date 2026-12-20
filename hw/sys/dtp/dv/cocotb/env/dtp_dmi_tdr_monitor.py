# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Passive monitor of the DMI TDR ports of the three JTAG2AXI bridges.

In the build without the TAP, an external JTAG block clocks the three ports
with one TCK. The monitor waits for a change of any request word or capture
value, then samples every port in the read-only phase of that time step. While
TCK is low it keeps the last capture value of each port, which is the one that
the next rising edge loads. At each rising edge of TCK it publishes one
``DtpDmiTdrItem`` on ``item_ap``, with the strobes and update values of that
edge and the capture values kept from before the edge. Request words with
different TCK levels raise ``RuntimeError``, and a request word that holds an
X or Z bit raises ``ValueError``; a capture value that holds one is ``None``.
The monitor samples only in the build without the TAP, and only publishes.
The bench reports its build after the first evaluation, so the monitor reads
it in the read-only phase of the first time step. The SV-UVM twin is
``dtp_dmi_tdr_monitor``.
"""

from __future__ import annotations

from cocotb.triggers import First, ReadOnly
from cocotb.utils import get_sim_time
from ocah_lib import OcahMonitor
from pyuvm import ConfigDB, uvm_analysis_port

from .dtp_dmi_tdr_item import DtpDmiTdrItem, DtpDmiTdrPort
from .dtp_types import JTAG2AXI_TARGETS

__all__ = ["DtpDmiTdrMonitor"]


class DtpDmiTdrMonitor(OcahMonitor):
    """Request changes in, one item per rising edge of the external TCK out."""

    def build_phase(self) -> None:
        self.tb_if = ConfigDB().get(self, "", "tb_if")
        self.item_ap = uvm_analysis_port("item_ap", self)

    async def run_phase(self) -> None:
        await ReadOnly()
        if self.tb_if.has_tap():
            return
        changes = []
        for target in JTAG2AXI_TARGETS.values():
            changes.append(self.tb_if.handle(target.dmi_tdr_req_name).value_change)
            changes.append(self.tb_if.handle(target.dmi_tdr_rsp_name).value_change)
        tck = 0
        rsp_before_edge: dict[str, int | None] = dict.fromkeys(JTAG2AXI_TARGETS)
        while True:
            await First(*changes)
            await ReadOnly()
            requests = {
                name: self.tb_if.sample(target.dmi_tdr_req_name)
                for name, target in JTAG2AXI_TARGETS.items()
            }
            level = self._tck_level(requests)
            if level == 0:
                rsp_before_edge = {
                    name: self.tb_if.sample_known(target.dmi_tdr_rsp_name)
                    for name, target in JTAG2AXI_TARGETS.items()
                }
            elif tck == 0:
                ports = {
                    target: DtpDmiTdrPort.from_request(requests[target], rsp_before_edge[target])
                    for target in JTAG2AXI_TARGETS
                }
                self.item_ap.write(DtpDmiTdrItem(ports=ports, time_ns=get_sim_time("ns")))
            tck = level

    @staticmethod
    def _tck_level(requests: dict[str, int]) -> int:
        levels = {target: DtpDmiTdrPort.tck(request) for target, request in requests.items()}
        if len(set(levels.values())) != 1:
            raise RuntimeError(f"the DMI TDR ports carry different TCK levels: {levels}")
        return next(iter(levels.values()))
