# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DTP TB interface accessor: the one place cocotb touches the HDL top.

``tb_top.sv`` instantiates one control-domain ``dtp_tb_if``, one
``dtp_scan_if``, one ``dtp_xtrig_if``, the primary-TAP and four
downstream-TAP ``ocah_jtag_if`` instances, and one active plus one passive
``ocah_axi_if`` per DTP bus. ``DtpTbIf`` holds those hierarchical handles,
resolves DTP observables by their flat names across the three domain
interfaces, drives and samples the lifecycle debug disables by field name,
drives the inputs of the DUT for an external JTAG block, and binds the
shared AXI VIP at each bus's real geometry through ``OcahAxiConfig``. The
SV-UVM twin is the set of ``virtual`` interface handles ``dtp_env``
publishes; the member names are identical.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer
from ocah_axi_vip import OcahAxiBus, OcahAxiConfig, OcahAxiProtocol

from .dtp_dbg_disable import DBG_DISABLE_FIELDS, full_dbg_disable, validate_dbg_disable
from .dtp_dv_cfg import (
    DTP_NUM_CLK_STOP_REQ,
    DTP_NUM_SEP_IC_RESET,
    DTP_NUM_SMC_IC_RESET,
    DV_CFG_PARITY,
)
from .dtp_stap_3dcr_model import STAP_ORDER
from .dtp_types import (
    DMI_LEN,
    DMI_TDR_REQ_CAPTURE_BIT,
    DMI_TDR_REQ_TCK_BIT,
    DMI_TDR_REQ_UPDATE_BIT,
    DTP_OTP_AXIL_ADDR_WIDTH,
    DTP_OTP_AXIL_DATA_WIDTH,
    DTP_SMC_AXI_ADDR_WIDTH,
    DTP_SMC_AXI_DATA_WIDTH,
    DTP_SMC_AXI_ID_WIDTH,
    DTP_SMC_AXI_USER_WIDTH,
    JTAG2AXI_TARGETS,
)

__all__ = ["EXT_JTAG_INPUT_TIE_OFFS", "DtpTbIf"]

# ocah_jtag_if member names for the VIP's logical JTAG signal names; the
# other five members carry the logical names themselves.
JTAG_SIGNAL_MAP: dict[str, str] = {"trst": "trst_n"}

_DBG_DISABLE_PREFIX = "dbg_disable_"

# The dtp_tb_if members that drive the inputs of the DUT for an external JTAG
# block, and their tie-off values (DTP port table): 0, except each IC_RESET
# slice .val at all ones.
EXT_JTAG_INPUT_TIE_OFFS: dict[str, int] = {
    "ext_jtag_clock_stop": 0,
    "ext_jtag_cla_clock_stop_en": 0,
    "ext_jtag_boot_stall_ovrd": 0,
    "ext_jtag_boot_stall": 0,
    "ext_jtag_ic_reset_smc_ovrd": 0,
    "ext_jtag_ic_reset_smc_val": (1 << DTP_NUM_SMC_IC_RESET) - 1,
    "ext_jtag_ic_reset_sep_ovrd": 0,
    "ext_jtag_ic_reset_sep_val": (1 << DTP_NUM_SEP_IC_RESET) - 1,
    "ext_jtag_smc_dmi_tdr_req": 0,
    "ext_jtag_smc_otp_dmi_tdr_req": 0,
    "ext_jtag_sep_otp_dmi_tdr_req": 0,
    "ext_jtag_smc_cpu_client_tap_ctrl": 0,
    "ext_jtag_smc_cpu_client_tdi": 0,
    "ext_jtag_sep_cpu_client_tap_ctrl": 0,
    "ext_jtag_sep_cpu_client_tdi": 0,
}

# TCK cycles of a DR scan from Run-Test/Idle before the Capture-DR cycle
# (into and out of Select-DR-Scan), and between the Capture-DR and Update-DR
# cycles (the Shift-DR cycles of the DMI register, then Exit1-DR).
_DMI_SCAN_LEAD_TCK = 2
_DMI_SCAN_SHIFT_TCK = DMI_LEN + 1

# Flat observable names that map onto a member of a different name (or of the
# primary-TAP interface).
_ALIASES: dict[str, tuple[str, str]] = {
    "clk_i": ("ctrl", "clk"),
    "rst_n_i": ("ctrl", "rst_n"),
    "pwr_on_rst_ni": ("ctrl", "por_rst_n"),
    "jtag_ptap_state": ("ctrl", "tap_state"),
    "jtag_ptap_inst_decoded": ("ctrl", "inst_decoded"),
    "jtag_tck": ("jtag", "tck"),
    "jtag_tms": ("jtag", "tms"),
    "jtag_tdi": ("jtag", "tdi"),
    "jtag_tdo": ("jtag", "tdo"),
    "jtag_tdo_oen": ("jtag", "tdo_oen"),
    "jtag_trst": ("jtag", "trst_n"),
}


class DtpTbIf:
    """Hierarchical handles of the DTP TB interfaces plus name and geometry resolution."""

    JTAG_SIGNAL_MAP = JTAG_SIGNAL_MAP
    SMC_AXI_GEOMETRY = OcahAxiConfig(
        protocol=OcahAxiProtocol.AXI4,
        addr_width=DTP_SMC_AXI_ADDR_WIDTH,
        data_width=DTP_SMC_AXI_DATA_WIDTH,
        id_width=DTP_SMC_AXI_ID_WIDTH,
        user_width=DTP_SMC_AXI_USER_WIDTH,
    )
    OTP_AXIL_GEOMETRY = OcahAxiConfig(
        protocol=OcahAxiProtocol.AXI4_LITE,
        addr_width=DTP_OTP_AXIL_ADDR_WIDTH,
        data_width=DTP_OTP_AXIL_DATA_WIDTH,
    )
    XTRIG_AXIL_GEOMETRY = OcahAxiConfig(
        protocol=OcahAxiProtocol.AXI4_LITE, addr_width=32, data_width=32
    )

    def __init__(self, top: Any) -> None:
        self.top = top
        self.ctrl = top.u_tb_if
        self._clk_driver: Clock | None = None
        self._stopped_clk_ticks: cocotb.Task | None = None
        self._clk_period_ns = 0
        self.scan = top.u_scan_if
        self.xtrig = top.u_xtrig_if
        self.jtag = top.u_jtag_if
        self.stap_ds = {stap: getattr(top, f"u_stap_{stap}_ds_if") for stap in STAP_ORDER}
        self._axi_active = {
            name: getattr(top, cfg.slave_if) for name, cfg in JTAG2AXI_TARGETS.items()
        }
        self._axi_active["xtrig"] = top.u_xtrig_master_if
        self._axi_passive = {
            name: getattr(top, cfg.monitor_if) for name, cfg in JTAG2AXI_TARGETS.items()
        }
        self._axi_passive["xtrig"] = top.u_xtrig_axil_if
        self._axi_geometry = {
            name: self.OTP_AXIL_GEOMETRY if cfg.bus_type else self.SMC_AXI_GEOMETRY
            for name, cfg in JTAG2AXI_TARGETS.items()
        }
        self._axi_geometry["xtrig"] = self.XTRIG_AXIL_GEOMETRY

    # --- clock and resets -----------------------------------------------------
    @property
    def clk(self) -> Any:
        return self.ctrl.clk

    @property
    def clk_period_ns(self) -> int:
        """The period clk runs at, or runs at again after ``resume_clk``; 0 before
        ``start_clk``. On Verilator the ``clk_period_ns`` member stays 0."""
        return self._clk_period_ns

    def set_tck_period(self, period_ns: int) -> None:
        """Publish the TCK period the JTAG master drives to the reference models."""
        self.ctrl.tck_period_ns.value = period_ns

    def start_clk(self, period_ns: int) -> None:
        """Start clk with a period of ``period_ns``. ``tb_top`` generates clk once
        ``clk_period_ns`` is set: on VCS every clock edge cocotb drives through VPI leaks
        simulator memory. On Verilator cocotb drives clk instead, because cocotb's edge
        triggers see a clock the design toggles only after the design has evaluated that edge.
        """
        self._clk_period_ns = period_ns
        if "verilator" in cocotb.SIM_NAME.lower():
            self._clk_driver = Clock(self.clk, period_ns, unit="ns")
            self._clk_driver.start()
        else:
            self.ctrl.clk_period_ns.value = period_ns

    async def retime_clk(self, period_ns: int) -> None:
        """Give clk a period of ``period_ns`` from its next falling edge, so no phase is
        shorter than half the shorter of the two periods."""
        await FallingEdge(self.clk)
        self._clk_period_ns = period_ns
        if self._clk_driver is None:
            self.ctrl.clk_period_ns.value = period_ns
            return
        self._clk_driver.stop()
        self._clk_driver = Clock(self.clk, period_ns, unit="ns")
        self._clk_driver.start(start_high=False)

    async def wait_clk_falling_edge(self) -> None:
        """Return at a falling edge of clk, so a level driven in that time step meets no
        rising edge of clk before ReadOnly. clk must run."""
        if int(self.ctrl.clk_stop.value) == 1:
            raise RuntimeError("clk_stop is 1: clk is held low and no falling edge follows")
        await FallingEdge(self.clk)

    async def stop_clk(self) -> None:
        """Hold clk low from its next falling edge until ``resume_clk``; ``clk_stop`` is
        set on that edge.

        While clk is held on Verilator, a timer fires once per clk period, as ``tb_top``'s
        generator keeps running on other simulators: a trigger that waits for the next
        time step needs a pending event, and Verilator ends the run when none is left.
        """
        await FallingEdge(self.clk)
        self.ctrl.clk_stop.value = 1
        if self._clk_driver is not None:
            self._clk_driver.stop()
            self._stopped_clk_ticks = cocotb.start_soon(self._tick_stopped_clk())

    def resume_clk(self) -> None:
        """Run clk again at ``clk_period_ns``: its first rising edge comes within half a
        period."""
        self.ctrl.clk_stop.value = 0
        if self._stopped_clk_ticks is not None:
            self._stopped_clk_ticks.cancel()
            self._stopped_clk_ticks = None
        if self._clk_driver is not None:
            self._clk_driver = Clock(self.clk, self._clk_period_ns, unit="ns")
            self._clk_driver.start(start_high=False)

    async def _tick_stopped_clk(self) -> None:
        while True:
            await Timer(self._clk_period_ns, unit="ns")

    @property
    def sys_rst_n(self) -> Any:
        return self.ctrl.sys_rst_n

    @property
    def rst_n(self) -> Any:
        """The system reset the DUT and the AXI responders see: ``sys_rst_n`` with the read-armed pulse."""
        return self.ctrl.rst_n

    @property
    def por_rst_n(self) -> Any:
        return self.ctrl.por_rst_n

    # --- observables and stimulus by flat name -------------------------------
    def handle(self, name: str) -> Any:
        """Signal handle of a DTP observable or stimulus by its flat name."""
        alias = _ALIASES.get(name)
        if alias is not None:
            return getattr(getattr(self, alias[0]), alias[1])
        for scope in (self.ctrl, self.scan, self.xtrig):
            if hasattr(scope, name):
                return getattr(scope, name)
        raise AttributeError(f"{name} is not a member of the DTP TB interfaces")

    def has(self, name: str) -> bool:
        """True when ``name`` resolves to a member of the DTP TB interfaces."""
        try:
            self.handle(name)
        except AttributeError:
            return False
        return True

    def sample(self, name: str) -> int:
        """Integer value of a member by its flat name.

        A member holding an X or Z bit raises ``ValueError`` naming it.
        """
        return self._resolve(name, self.handle(name).value)

    def sample_known(self, name: str) -> int | None:
        """Integer value of a member by its flat name, or ``None`` when it holds an X or Z bit."""
        try:
            return self.sample(name)
        except ValueError:
            return None

    @staticmethod
    def _resolve(name: str, value: Any) -> int:
        try:
            return int(value)
        except ValueError as exc:
            raise ValueError(f"{name} holds {value}, which has an X or Z bit") from exc

    # --- lifecycle debug disables ---------------------------------------------
    def dbg_disable(self) -> dict[str, int]:
        """Current dbg_disable fields (1 = path disabled)."""
        return {name: self.dbg_field(name) for name in DBG_DISABLE_FIELDS}

    def dbg_field(self, name: str) -> int:
        """Driven value of one dbg_disable field by name; an X or Z bit raises ``ValueError``."""
        return self._resolve(name, self._dbg_handle(name).value)

    def set_dbg_disable(self, values: Mapping[str, int]) -> None:
        """Drive the named dbg_disable fields; the other fields keep their state."""
        for name, value in validate_dbg_disable(values).items():
            self._dbg_handle(name).value = value

    def set_dbg_disable_vector(self, values: Mapping[str, int] | None) -> None:
        """Drive all eleven dbg_disable fields; unnamed fields are enabled (0)."""
        self.set_dbg_disable(full_dbg_disable(values))

    def _dbg_handle(self, name: str) -> Any:
        if name not in DBG_DISABLE_FIELDS:
            raise ValueError(f"unknown dbg_disable field {name!r}")
        return getattr(self.ctrl, _DBG_DISABLE_PREFIX + name)

    # --- bench configuration -----------------------------------------------------
    def has_tap(self) -> bool:
        """True when the build elaborates the TAP of the DUT (``JTAG_ENABLE`` at 1)."""
        return self.sample("cfg_jtag_enable") == 1

    def has_test_rst_bypass(self) -> bool:
        """True when the build sets ``JTAG_TEST_RST_BYPASS_ENABLE`` of the DUT to 1."""
        return self.sample("cfg_test_rst_bypass_enable") == 1

    def tlr_rst_bypassed(self) -> bool:
        """True while test mode keeps the TAP resets off Test-Logic-Reset."""
        return self.sample("tlr_rst_bypassed") == 1

    def check_dv_cfg(self) -> None:
        """Compare the configuration ``tb_top`` elaborated with this realization's copy."""
        mismatches: dict[str, tuple[int, int]] = {}
        for name, expected in DV_CFG_PARITY.items():
            observed = self.sample(name)
            if observed != expected:
                mismatches[name] = (observed, expected)
        width = len(self.ctrl.xtrig_clk_stop_req)
        if width != DTP_NUM_CLK_STOP_REQ:
            mismatches["xtrig_clk_stop_req width"] = (width, DTP_NUM_CLK_STOP_REQ)
        if mismatches:
            raise RuntimeError(
                f"dtp_dv_cfg.py disagrees with dtp_dv_cfg_pkg.sv (observed, expected): {mismatches}"
            )

    # --- ports for an external JTAG block ---------------------------------------
    def ext_jtag_input_widths(self) -> dict[str, int]:
        """Bit width of each input of the DUT for an external JTAG block, by member name."""
        return {name: len(getattr(self.ctrl, name)) for name in EXT_JTAG_INPUT_TIE_OFFS}

    def set_ext_jtag_inputs(self, values: Mapping[str, int]) -> None:
        """Drive the named inputs of the DUT for an external JTAG block; the others keep
        their state."""
        unknown = set(values) - set(EXT_JTAG_INPUT_TIE_OFFS)
        if unknown:
            raise ValueError(f"unknown external JTAG block input(s): {sorted(unknown)}")
        for name, value in values.items():
            getattr(self.ctrl, name).value = value

    def set_stap_host_tdi(self, host_tdi: Mapping[str, int]) -> None:
        """Drive the TDI of the SMC and SEP STAP host ports, keyed ``smc`` and ``sep``.

        Only the build without the TAP passes these values to the DUT.
        """
        self.ctrl.stap_smc_host_tdi.value = host_tdi["smc"]
        self.ctrl.stap_sep_host_tdi.value = host_tdi["sep"]

    async def dmi_tdr_scan(self, target: str, tdr: int, *, idle_tck: int) -> int | None:
        """One DMI scan of ``tdr`` on ``target``'s DMI TDR port, the way an external JTAG
        block makes it; returns the capture value, or ``None`` when it holds an X or Z bit.

        One TCK clocks the DMI TDR ports of all three bridges. The scan takes
        the TCK cycles of a DR scan from Run-Test/Idle: two cycles into
        Capture-DR, the Capture-DR cycle with ``capture`` high, the Shift-DR
        and Exit1-DR cycles, the Update-DR cycle with ``update`` high, then
        ``idle_tck`` Run-Test/Idle cycles. Each cycle drives its strobes with
        TCK low and raises TCK half a period later. The capture value is the
        one that the port presents just before the rising edge that loads it.
        Only the build without the TAP passes these ports to the bridges.
        """
        tck_period_ns = self.sample("tck_period_ns")
        if tck_period_ns == 0:
            raise RuntimeError("dtp_tb_if.tck_period_ns is 0: the base test publishes it")
        low_ns = tck_period_ns // 2
        high_ns = tck_period_ns - low_ns
        cycles = [
            *([(0, 0)] * _DMI_SCAN_LEAD_TCK),
            (1, 0),
            *([(0, 0)] * _DMI_SCAN_SHIFT_TCK),
            (0, 1),
            *([(0, 0)] * idle_tck),
        ]
        captured = None
        for capture, update in cycles:
            self._drive_dmi_tdr(target, tck=0, capture=capture, update=update, tdr=tdr)
            await Timer(low_ns, unit="ns")
            if capture:
                captured = self.sample_known(JTAG2AXI_TARGETS[target].dmi_tdr_rsp_name)
            self._drive_dmi_tdr(target, tck=1, capture=capture, update=update, tdr=tdr)
            await Timer(high_ns, unit="ns")
        self._drive_dmi_tdr(target, tck=0, capture=0, update=0, tdr=tdr)
        return captured

    def _drive_dmi_tdr(self, target: str, *, tck: int, capture: int, update: int, tdr: int) -> None:
        """Drive TCK on every DMI TDR port, and the strobes and update value on ``target``'s.

        Every other port keeps its update value, with its strobes low.
        """
        for name, bridge in JTAG2AXI_TARGETS.items():
            handle = self.handle(bridge.dmi_tdr_req_name)
            request = tck << DMI_TDR_REQ_TCK_BIT
            if name == target:
                request |= capture << DMI_TDR_REQ_CAPTURE_BIT
                request |= update << DMI_TDR_REQ_UPDATE_BIT
                request |= tdr
            else:
                request |= int(handle.value) & ((1 << DMI_LEN) - 1)
            handle.value = request

    # --- JTAG2AXI bridge ports --------------------------------------------------
    def arm_reset_on_read(self, target: str, *, cycles: int = 1) -> None:
        """Arm one system-reset pulse of ``cycles`` clocks on ``target``'s next AR handshake."""
        self.ctrl.sys_rst_on_ar_cycles.value = cycles
        self.ctrl.sys_rst_on_ar_arm.value = 1 << JTAG2AXI_TARGETS[target].reset_arm_bit

    def disarm_reset_on_read(self) -> None:
        """Clear the read-armed system reset of every bridge."""
        self.ctrl.sys_rst_on_ar_arm.value = 0

    def set_dis_race(self, target: str, race: bool) -> None:
        """Set or clear ``target``'s bit of ``j2a_dis_race``; the other bridges keep theirs."""
        bit = 1 << JTAG2AXI_TARGETS[target].reset_arm_bit
        self.ctrl.j2a_dis_race.value = (self.sample("j2a_dis_race") & ~bit) | (bit if race else 0)

    def hold_responses(self, target: str, *, b: bool, r: bool) -> None:
        """Set ``target``'s write (``b``) and read (``r``) response holds; the other bridges
        keep theirs. Set a hold only while its channel shows the bridge no response."""
        bit = 1 << JTAG2AXI_TARGETS[target].reset_arm_bit
        for name, hold in (("j2a_b_hold", b), ("j2a_r_hold", r)):
            self.handle(name).value = (self.sample(name) & ~bit) | (bit if hold else 0)

    # --- shared AXI VIP binding -----------------------------------------------
    def axi_bus(self, target: str, *, passive: bool = False) -> OcahAxiBus:
        """Shared-VIP bus handle over one DTP AXI interface at the bus's real geometry.

        ``target`` is ``smc_axi``, ``smc_otp``, ``sep_otp``, or ``xtrig``; the
        active instance carries the responder or initiator connection, the
        passive one feeds the monitors.
        """
        scopes = self._axi_passive if passive else self._axi_active
        if target not in scopes:
            raise ValueError(f"unknown DTP AXI target {target!r}")
        return self._axi_geometry[target].bus(scopes[target])
