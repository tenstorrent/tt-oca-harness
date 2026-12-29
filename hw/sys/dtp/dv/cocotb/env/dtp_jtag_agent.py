# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP primary-TAP JTAG agent.

The driver translates ``DtpJtagItem`` transactions into OCAH JTAG BFM calls
against the DUT primary TAP and fills in each item's results; the scoreboard
judges the scans ``DtpJtagScanBuilder`` reconstructs from the pins. The SV-UVM
realization drives the primary TAP through the shared ``ocah_jtag_master_env``.
"""

from __future__ import annotations

from cocotb.triggers import NextTimeStep, ReadOnly, Timer
from ocah_jtag_vip import OcahJtagMasterDriver, OcahJtagState
from ocah_lib import OcahAgent, OcahDriver
from pyuvm import ConfigDB, uvm_sequencer

from .dtp_jtag_item import DtpJtagItem, DtpJtagOp
from .dtp_tap_device import dtp_tap_device
from .dtp_types import DTP_IR_WIDTH

__all__ = [
    "DtpJtagAgent",
    "DtpJtagDriver",
    "JTAG_SAMPLE_NAMES",
]

# The DTP observables a SAMPLE item returns besides the TAP state and decode.
JTAG_SAMPLE_NAMES: tuple[str, ...] = (
    "jtag_trst",
    "jtag_bsr_select",
    "jtag_bsr_shift_en",
    "jtag_bsr_capture_en",
    "jtag_bsr_update_en",
    "jtag_bsr_run_test_idle",
    "jtag_bsr_test_logic_reset",
    "jtag_bsr_runbist",
    "jtag_bsr_chrst_n",
    "jtag_bsr_rst_n",
    "jtag_dft_secure_select",
    "jtag_dft_secure_shift_en",
    "jtag_dft_secure_capture_en",
    "jtag_dft_secure_update_en",
    "jtag_dft_select",
    "jtag_dft_shift_en",
    "jtag_dft_capture_en",
    "jtag_dft_update_en",
    "jtag_dft_run_test_idle",
    "jtag_dft_test_logic_reset",
    "jtag_dft_runbist",
    "jtag_dfd_select",
    "jtag_dfd_shift_en",
    "jtag_dfd_capture_en",
    "jtag_dfd_update_en",
    "jtag_stap_host_select",
    "jtag_stap_host_shift_en",
    "jtag_stap_host_capture_en",
    "jtag_stap_host_update_en",
    "jtag_stap_io_tms",
    "jtag_stap_io_tck",
    "jtag_stap_io_trst_n",
    "jtag_stap_io_tdo_oen",
    "jtag_stap_smc_tms",
    "jtag_stap_smc_tck",
    "jtag_stap_smc_trst_n",
    "jtag_stap_smc_tdo_oen",
    "jtag_stap_smc_tdo",
    "jtag_stap_sep_tms",
    "jtag_stap_sep_tck",
    "jtag_stap_sep_trst_n",
    "jtag_stap_sep_tdo_oen",
    "jtag_stap_sep_tdo",
    "jtag_stap_extra0_tms",
    "jtag_stap_extra0_tck",
    "jtag_stap_extra0_trst_n",
    "jtag_stap_extra0_tdo_oen",
    "stop_clks",
    "cla_clock_stop_en",
    "jtag_boot_stall_ovrd",
    "jtag_boot_stall",
    "jtag_ic_reset_smc_ovrd",
    "jtag_ic_reset_smc_ctrl_n",
    "jtag_ic_reset_sep_ovrd",
    "jtag_ic_reset_sep_ctrl_n",
    "jtag_ic_reset_ext_ovrd",
    "jtag_ic_reset_ext_ctrl_n",
    "cla_clock_stop",
    "sep_dmi_core_enable",
    "ext_jtag_smc_dmi_tdr_rsp",
    "ext_jtag_smc_otp_dmi_tdr_rsp",
    "ext_jtag_sep_otp_dmi_tdr_rsp",
    "ext_jtag_smc_cpu_client_tdo",
    "ext_jtag_sep_cpu_client_tdo",
    "xtrig_clk_stop_req",
    "dbg_disable_stap_io",
    "dbg_disable_stap_smc",
    "dbg_disable_stap_sep",
    "dbg_disable_stap_extra",
    "dbg_disable_stap_host",
    "dbg_disable_dft_secure",
    "dbg_disable_dft_nonsecure",
    "dbg_disable_dfd",
    "dbg_disable_smc_jtag2axi",
    "dbg_disable_smc_otp_jtag2axi",
    "dbg_disable_sep_otp_jtag2axi",
    "smc_axi_awvalid_count",
    "smc_axi_wvalid_count",
    "smc_axi_arvalid_count",
    "smc_otp_axil_awvalid_count",
    "smc_otp_axil_wvalid_count",
    "smc_otp_axil_arvalid_count",
    "sep_otp_axil_awvalid_count",
    "sep_otp_axil_wvalid_count",
    "sep_otp_axil_arvalid_count",
    "xtrig_axil_awvalid_count",
    "xtrig_axil_wvalid_count",
    "xtrig_axil_arvalid_count",
    "xtrig_ctm_src_req",
    "xtrig_ctm_src_ack",
    "xtrig_ctm_dst_req",
    "xtrig_ctm_dst_ack",
    "xtrig_ctp_req_out_dout",
    "xtrig_ctp_req_out_dout_en",
    "xtrig_ctp_req_out_din",
    "xtrig_ctp_req_out_din_en",
    "xtrig_ctp_req_in_din",
    "xtrig_ctp_req_in_din_en",
    "xtrig_ctp_ack_in_din",
    "xtrig_ctp_ack_in_din_en",
    "xtrig_ctp_ack_out_dout",
    "xtrig_ctp_ack_out_dout_en",
)


class DtpJtagDriver(OcahDriver):
    """Drives DtpJtagItem transactions through the unified OCAH JTAG BFM."""

    def build_phase(self) -> None:
        self.cfg = ConfigDB().get(self, "", "cfg")
        self.jtag: OcahJtagMasterDriver | None = None
        self.tap_device = dtp_tap_device(idle_delay=self.cfg.idle_tck)
        self.tb_if = ConfigDB().get(self, "", "tb_if")

    async def run_phase(self) -> None:
        self.jtag = OcahJtagMasterDriver(
            self.tb_if.jtag,
            name="dtp_ptap",
            tck_period_ns=self.cfg.jtag_period_ns,
            ir_width=DTP_IR_WIDTH,
            tap_type="ptap",
            signal_map=self.tb_if.JTAG_SIGNAL_MAP,
        )
        self.jtag.init_signals()
        self.jtag.add_device(self.tap_device)
        # Wait until the base test has clocks running and resets released.
        await self.cfg.reset_done.wait()
        await self.jtag.reset_tap()
        self.logger.info("OCAH JTAG BFM ready")

        while True:
            item = await self.seq_item_port.get_next_item()
            # A retimed system clock changes the idle cycles a register access needs.
            self.tap_device.idle_delay = self.cfg.idle_tck
            await self._drive(item)
            self.seq_item_port.item_done()

    async def _drive(self, item: DtpJtagItem) -> None:
        jtag = self.jtag
        if item.op is DtpJtagOp.RESET:
            await jtag.reset_tap()
        elif item.op is DtpJtagOp.RESET_FSM:
            await jtag.reset_tap()
            await ReadOnly()
            item.result = self.tb_if.sample("jtag_ptap_state")
            await NextTimeStep()
        elif item.op is DtpJtagOp.TMS_STEP:
            await self._drive_tms_step(item)
        elif item.op is DtpJtagOp.SHIFT_IR:
            item.result = await self._shift_ir(item)
        elif item.op is DtpJtagOp.SHIFT_DR:
            item.result = await self._shift_dr(item)
        elif item.op is DtpJtagOp.SET_TRST:
            await self._set_trst(item)
        elif item.op is DtpJtagOp.PULSE_POR:
            await self._pulse_por(item)
        elif item.op is DtpJtagOp.SAMPLE:
            await self._sample_observables(item)
        elif item.op is DtpJtagOp.READ:
            item.result = await self.jtag.read(item.reg, shift_value=item.value)
        elif item.op is DtpJtagOp.WRITE:
            await self.jtag.write(item.reg, item.value)
        else:
            raise ValueError(f"unknown JTAG op {item.op}")
        self.logger.debug("drove %s", item)

    async def _drive_tms_step(self, item: DtpJtagItem) -> None:
        """Drive one IEEE 1149.1 TMS cycle with the item's TDI, keep its TDO, and sample the DUT TAP state."""
        item.tdo = await self.jtag.step(item.tms, item.tdi)
        await ReadOnly()
        item.result = self.tb_if.sample("jtag_ptap_state")
        await NextTimeStep()

    async def _shift_ir(self, item: DtpJtagItem) -> int:
        """Shift a raw IR value and return captured previous-IR bits."""
        width = item.width or DTP_IR_WIDTH
        return await self.jtag.shift_ir(
            item.value,
            width=width,
            back_to_rti=item.back_to_rti,
        )

    async def _shift_dr(self, item: DtpJtagItem) -> int:
        """Shift raw DR data and return captured TDO bits."""
        if item.width <= 0:
            raise ValueError("SHIFT_DR requires item.width > 0")
        return await self.jtag.shift_dr(
            item.value,
            width=item.width,
            back_to_rti=item.back_to_rti,
        )

    async def _set_trst(self, item: DtpJtagItem) -> None:
        """Change the TRST_N level, hold it across TCK cycles, and sample the TAP state.

        Asserting samples the state once the level has settled and before any
        TCK edge, then clocks TCK with TMS low, which leaves Test-Logic-Reset
        unless the reset holds the controller there. Releasing clocks TCK
        with TMS high, the Test-Logic-Reset self-loop.
        """
        asserted = (item.value & 0x1) == 0
        if asserted:
            await self.jtag.assert_trst(tck_cycles=0)
        else:
            await self.jtag.release_trst(tck_cycles=0)
        await ReadOnly()
        item.reset_state = self.tb_if.sample("jtag_ptap_state")
        await NextTimeStep()
        for _ in range(max(item.cycles, 1)):
            await self.jtag.step_tms(0 if asserted else 1)
        await self._sample_observables(item)

    async def _pulse_por(self, item: DtpJtagItem) -> None:
        """Hold power-on reset for TCK periods with TCK idle and sample the TAP under it.

        The pulse carries no TCK edge, so the sampled Test-Logic-Reset comes
        from the reset alone; the BFM's tracked state is re-synchronized to
        the controller the reset moved without a clock on this bus.
        """
        hold_ns = max(item.cycles, 1) * self.cfg.jtag_period_ns
        self.tb_if.por_rst_n.value = 0
        await Timer(hold_ns, unit="ns")
        await self._sample_observables(item)
        self.tb_if.por_rst_n.value = 1
        await Timer(hold_ns, unit="ns")
        self.jtag.sync_model(OcahJtagState.TEST_LOGIC_RESET)

    async def _sample_observables(self, item: DtpJtagItem) -> None:
        """Sample the DTP observables of the domain interfaces by their flat names."""
        await ReadOnly()
        item.result = self.tb_if.sample("jtag_ptap_state")
        item.signals = {"jtag_ptap_state": item.result}
        item.decoded = self.tb_if.sample("jtag_ptap_inst_decoded")
        item.signals["jtag_ptap_inst_decoded"] = item.decoded
        for name in JTAG_SAMPLE_NAMES:
            item.signals[name] = self.tb_if.sample(name)
        await NextTimeStep()


class DtpJtagAgent(OcahAgent):
    """The primary-TAP sequencer every scenario runs on, and its driver."""

    def build_phase(self) -> None:
        self.sequencer = uvm_sequencer("sequencer", self)
        self.driver = DtpJtagDriver("driver", self)

    def connect_phase(self) -> None:
        self.driver.seq_item_port.connect(self.sequencer.seq_item_export)
