# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Passive monitor of the DTP ports for an external JTAG block.

Waits for a change of any member of ``EXT_JTAG_PORTS_INPUTS``, then samples
every member of ``EXT_JTAG_PORTS_INPUTS`` and ``EXT_JTAG_PORTS_OUTPUTS`` in the
read-only phase of that time step, and publishes one ``DtpExtJtagPortsItem``
on ``item_ap``. Changes in one time step give one item. An input that holds
an X or Z bit raises ``ValueError``; an output that holds one is ``None``.
The monitor samples only in the build without the TAP, the one build that
passes these inputs to the outputs, and only publishes. The bench reports
its build after the first evaluation, so the monitor reads it in the
read-only phase of the first time step. The SV-UVM twin is
``dtp_ext_jtag_ports_monitor``.
"""

from __future__ import annotations

from cocotb.triggers import First, ReadOnly
from cocotb.utils import get_sim_time
from pyuvm import ConfigDB, uvm_analysis_port, uvm_component

from .dtp_ext_jtag_ports_item import (
    EXT_JTAG_PORTS_INPUTS,
    EXT_JTAG_PORTS_OUTPUTS,
    DtpExtJtagPortsItem,
)

__all__ = ["DtpExtJtagPortsMonitor"]


class DtpExtJtagPortsMonitor(uvm_component):
    """Input changes in, one sample of the inputs and the outputs out."""

    def build_phase(self) -> None:
        self.tb_if = ConfigDB().get(self, "", "tb_if")
        self.item_ap = uvm_analysis_port("item_ap", self)

    async def run_phase(self) -> None:
        await ReadOnly()
        if self.tb_if.has_tap():
            return
        changes = [self.tb_if.handle(name).value_change for name in EXT_JTAG_PORTS_INPUTS]
        while True:
            await First(*changes)
            await ReadOnly()
            self.item_ap.write(self._sample())

    def _sample(self) -> DtpExtJtagPortsItem:
        inputs = {name: self.tb_if.sample(name) for name in EXT_JTAG_PORTS_INPUTS}
        outputs = {name: self._sample_output(name) for name in EXT_JTAG_PORTS_OUTPUTS}
        return DtpExtJtagPortsItem(inputs=inputs, outputs=outputs, time_ns=get_sim_time("ns"))

    def _sample_output(self, name: str) -> int | None:
        try:
            return self.tb_if.sample(name)
        except ValueError:
            return None
