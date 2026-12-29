# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Passive monitor of the TAP reset inputs and of the two TAP resets the DTP drives.

Waits for a change of TRST, the power-on reset, the test-mode reset bypass,
``rst_n`` or ``chrst_n``, then samples all five in the read-only phase of that
time step and publishes one ``DtpTapResetItem`` on ``item_ap``. Changes in one
time step give one item. An input that holds an X or Z bit raises
``ValueError``; an output that holds one is ``None``. The monitor samples only
in the build with the test-mode reset bypass, the one build whose resets the
reference model predicts, and only publishes. The bench reports its build
after the first evaluation, so the monitor reads it in the read-only phase of
the first time step. The SV-UVM twin is ``dtp_tap_reset_monitor``.
"""

from __future__ import annotations

from cocotb.triggers import First, ReadOnly
from cocotb.utils import get_sim_time
from ocah_lib import OcahMonitor
from pyuvm import ConfigDB, uvm_analysis_port

from .dtp_tap_reset_item import DtpTapResetItem

__all__ = ["DtpTapResetMonitor"]

TAP_RESET_SIGNALS: tuple[str, ...] = (
    "jtag_trst",
    "pwr_on_rst_ni",
    "tlr_rst_bypassed",
    "jtag_bsr_rst_n",
    "jtag_bsr_chrst_n",
)


class DtpTapResetMonitor(OcahMonitor):
    """Reset changes in, one sample of the reset inputs and outputs out."""

    def build_phase(self) -> None:
        self.tb_if = ConfigDB().get(self, "", "tb_if")
        self.item_ap = uvm_analysis_port("item_ap", self)

    async def run_phase(self) -> None:
        await ReadOnly()
        if not self.tb_if.has_test_rst_bypass():
            return
        changes = [self.tb_if.handle(name).value_change for name in TAP_RESET_SIGNALS]
        while True:
            await First(*changes)
            await ReadOnly()
            self.item_ap.write(self._sample())

    def _sample(self) -> DtpTapResetItem:
        return DtpTapResetItem(
            trst_n=self.tb_if.sample("jtag_trst"),
            pwr_on_rst_n=self.tb_if.sample("pwr_on_rst_ni"),
            tlr_rst_bypassed=self.tb_if.tlr_rst_bypassed(),
            rst_n=self.tb_if.sample_known("jtag_bsr_rst_n"),
            chrst_n=self.tb_if.sample_known("jtag_bsr_chrst_n"),
            time_ns=get_sim_time("ns"),
        )
