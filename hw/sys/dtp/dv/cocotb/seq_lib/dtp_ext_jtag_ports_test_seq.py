# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for dtp_ext_jtag_ports_test."""

from __future__ import annotations

import random
from collections.abc import Mapping

from env.dtp_dbg_disable import full_dbg_disable
from env.dtp_dv_cfg import DTP_NUM_CLK_STOP_REQ
from env.dtp_jtag_agent import JTAG_SAMPLE_NAMES
from env.dtp_tb_if import EXT_JTAG_INPUT_TIE_OFFS
from env.dtp_types import TAP_CTRL_TCK_BIT, TAP_CTRL_TMS_BIT, TAP_CTRL_TRST_N_BIT, DtpJtagInstr
from ocah_jtag_vip import OcahJtagState

from .dtp_debug_tdr_base_test_seq import (
    DBG_PIN_CHECK_ID,
    IC_RESET_PORTS,
    dtp_debug_tdr_base_test_seq,
)

EXT_JTAG_CHECK_ID = "CHK-EXT-JTAG-PORTS"

# The outputs of the DUT for an external JTAG block, and sep_dmi_core_enable_o,
# with their constant values in the default build (DTP port table).
DEFAULT_BUILD_CONSTANTS: dict[str, int] = {
    "ext_jtag_smc_dmi_tdr_rsp": 0,
    "ext_jtag_smc_otp_dmi_tdr_rsp": 0,
    "ext_jtag_sep_otp_dmi_tdr_rsp": 0,
    "ext_jtag_smc_cpu_client_tdo": 0,
    "ext_jtag_sep_cpu_client_tdo": 0,
    "sep_dmi_core_enable": 1,
}

# The request-VALID counters of the three JTAG2AXI bridge ports.
BRIDGE_REQUEST_COUNTERS: tuple[str, ...] = (
    "smc_axi_awvalid_count",
    "smc_axi_wvalid_count",
    "smc_axi_arvalid_count",
    "smc_otp_axil_awvalid_count",
    "smc_otp_axil_wvalid_count",
    "smc_otp_axil_arvalid_count",
    "sep_otp_axil_awvalid_count",
    "sep_otp_axil_wvalid_count",
    "sep_otp_axil_arvalid_count",
)

DEBUG_CONTROL_FIELDS = ("boot_stall", "boot_stall_ovrd", "cla_clock_stop_en", "jtag_clock_stop")

# The inputs for the SMC and SEP CPU debug TAPs, and the STAP host pins that
# they drive in the JTAG_ENABLE 0 build (DTP port table).
CPU_CLIENT_INPUTS: tuple[str, ...] = (
    "ext_jtag_smc_cpu_client_tap_ctrl",
    "ext_jtag_smc_cpu_client_tdi",
    "ext_jtag_sep_cpu_client_tap_ctrl",
    "ext_jtag_sep_cpu_client_tdi",
)
STAP_HOST_PINS: tuple[str, ...] = (
    "jtag_stap_smc_tms",
    "jtag_stap_smc_tck",
    "jtag_stap_smc_trst_n",
    "jtag_stap_smc_tdo",
    "jtag_stap_sep_tms",
    "jtag_stap_sep_tck",
    "jtag_stap_sep_trst_n",
    "jtag_stap_sep_tdo",
)

# The TDI of the SMC and SEP STAP host ports at the start of the scenario.
STAP_HOST_TDI_TIE_OFFS: dict[str, int] = {"smc": 0, "sep": 0}

# The inputs that start a JTAG2AXI bridge request in the JTAG_ENABLE 0 build.
DMI_REQUEST_INPUTS: tuple[str, ...] = (
    "ext_jtag_smc_dmi_tdr_req",
    "ext_jtag_smc_otp_dmi_tdr_req",
    "ext_jtag_sep_otp_dmi_tdr_req",
)

# The JTAG pin, STAP and scan outputs that the JTAG_ENABLE 0 build holds at 0
# (DTP port table): those among the sampled observables, then those that the
# sequence reads through the TB interface.
NO_TAP_ZERO_OUTPUTS: tuple[str, ...] = tuple(
    name
    for name in JTAG_SAMPLE_NAMES
    if name.startswith(
        (
            "jtag_bsr_",
            "jtag_dft_",
            "jtag_dfd_",
            "jtag_stap_host_",
            "jtag_stap_io_",
            "jtag_stap_extra0_",
        )
    )
)
NO_TAP_ZERO_TB_IF_OUTPUTS: tuple[str, ...] = (
    "jtag_stap_extra0_tdo",
    "jtag_stap_io_tdo",
    "jtag_tdo",
    "jtag_tdo_oen",
    "jtag_bsr_host_scan_out",
    "jtag_dft_secure_host_scan_out",
    "jtag_dft_host_scan_out",
    "jtag_dfd_host_scan_out",
    "jtag_stap_host_scan_out",
)

# Idle TCK cycles that let a value pass a two-stage synchronizer and an output
# flop on TCK.
SETTLE_TCK_CYCLES = 4


class dtp_ext_jtag_ports_test_seq(dtp_debug_tdr_base_test_seq):
    """Check the ports of the DUT for an external JTAG block in the build under test.

    With ``JTAG_ENABLE`` at 1 the DTP reads none of these inputs: the
    DEBUG_CONTROL, boot-stall, IC_RESET and ``stop_clks`` outputs follow the
    TDRs of the DTP TAP, the bridges start no AXI request, the SMC and SEP
    STAP host pins do not follow the CPU client inputs, and the outputs
    for the external block keep their constant values.

    With ``JTAG_ENABLE`` at 0 the inputs drive those outputs instead. The SMC
    and SEP STAP host pins follow the CPU client inputs with no flop, and
    each CPU client TDO follows the STAP host TDI that the sequence drives.
    In the directed steps that TDI is the inverse of the CPU client TDI. The
    other JTAG pin, STAP and scan outputs keep their constant values. The DMI
    TDR requests stay at their tie-off values, so the bridges start no AXI
    request.

    ``cla_clock_stop_o``, an output of both builds, is the OR of the
    clock-stop request lanes. The lifecycle levels stay open;
    ``dtp_jtag_ic_reset_gate_test`` covers them.
    """

    def random_ext_inputs(self, rng: random.Random) -> dict[str, int]:
        """A seeded random value of every input for an external JTAG block."""
        widths = self.cfg.tb_if.ext_jtag_input_widths()
        return {name: rng.getrandbits(width) for name, width in widths.items()}

    def all_ones_ext_inputs(self) -> dict[str, int]:
        """Every input for an external JTAG block at all ones."""
        widths = self.cfg.tb_if.ext_jtag_input_widths()
        return {name: (1 << width) - 1 for name, width in widths.items()}

    async def apply_and_check(
        self,
        *,
        ext_inputs: Mapping[str, int],
        debug_control: Mapping[str, int],
        reset_enable: dict[str, int],
        reset_control: dict[str, int],
        clk_stop_req: int,
        context: str,
    ) -> None:
        """Drive the inputs and the TDR images, then record every output they set."""
        self.log.info(
            "%s ext_inputs=%s debug_control=%s ic_reset enable=%s control=%s req=0x%03x",
            context,
            {name: hex(value) for name, value in ext_inputs.items()},
            debug_control,
            reset_enable,
            reset_control,
            clk_stop_req,
        )
        self.cfg.tb_if.set_ext_jtag_inputs(ext_inputs)
        await self.write_debug_control(self.pack_debug_control(**debug_control))
        await self.write_ic_reset(
            reset_hold=1, reset_enable=reset_enable, reset_control=reset_control
        )
        await self.set_clk_stop_requests(clk_stop_req)
        expected_stop = debug_control["jtag_clock_stop"] | int(clk_stop_req != 0)
        await self.wait_for_signal_value(
            "stop_clks", expected_stop, context=context, check_id=EXT_JTAG_CHECK_ID
        )

        item = await self.sample_observables()
        expected = {
            "cla_clock_stop_en": debug_control["cla_clock_stop_en"],
            "jtag_boot_stall_ovrd": debug_control["boot_stall_ovrd"],
            "jtag_boot_stall": debug_control["boot_stall"],
            **self.expected_ic_reset_outputs(reset_enable, reset_control, full_dbg_disable({})),
            **DEFAULT_BUILD_CONSTANTS,
        }
        for name, value in expected.items():
            self.family_check(EXT_JTAG_CHECK_ID, name, item.signals[name], value, context=context)
        self.family_check(
            DBG_PIN_CHECK_ID,
            "cla_clock_stop",
            item.signals["cla_clock_stop"],
            int(clk_stop_req != 0),
            context=context,
        )
        await self.check_stap_host_pins_hold(ext_inputs, item.signals, context=context)

    async def apply_and_check_without_tap(
        self,
        *,
        ext_inputs: Mapping[str, int],
        host_tdi: Mapping[str, int],
        clk_stop_req: int,
        context: str,
    ) -> None:
        """Drive the inputs, the STAP host TDI and the request lines, then record every
        output they set."""
        self.log.info(
            "%s ext_inputs=%s stap_host_tdi=%s req=0x%03x",
            context,
            {name: hex(value) for name, value in ext_inputs.items()},
            host_tdi,
            clk_stop_req,
        )
        self.cfg.tb_if.set_ext_jtag_inputs(ext_inputs)
        self.cfg.tb_if.set_stap_host_tdi(host_tdi)
        await self.set_clk_stop_requests(clk_stop_req)
        expected_stop = ext_inputs["ext_jtag_clock_stop"] | int(clk_stop_req != 0)
        await self.wait_for_signal_value(
            "stop_clks", expected_stop, context=context, check_id=EXT_JTAG_CHECK_ID
        )

        item = await self.sample_observables()
        observed = {**item.signals, **self.read_tb_if_zero_outputs()}
        levels = full_dbg_disable({})
        reset_enable, reset_control = self.ic_reset_image_of_inputs(ext_inputs)
        expected = {
            "cla_clock_stop_en": ext_inputs["ext_jtag_cla_clock_stop_en"],
            "jtag_boot_stall_ovrd": ext_inputs["ext_jtag_boot_stall_ovrd"],
            "jtag_boot_stall": ext_inputs["ext_jtag_boot_stall"],
            **self.expected_ic_reset_outputs(reset_enable, reset_control, levels),
            **self.expected_cpu_debug_tap_pins(ext_inputs, host_tdi),
            **self.no_tap_constants(),
            "sep_dmi_core_enable": self.expected_sep_dmi_core_enable(levels),
        }
        for name, value in expected.items():
            self.family_check(EXT_JTAG_CHECK_ID, name, observed[name], value, context=context)
        self.family_check(
            DBG_PIN_CHECK_ID,
            "cla_clock_stop",
            item.signals["cla_clock_stop"],
            int(clk_stop_req != 0),
            context=context,
        )
        await self.check_stap_host_pins_follow(ext_inputs, host_tdi, context=context)

    @staticmethod
    def expected_cpu_debug_tap_pins(
        ext_inputs: Mapping[str, int], host_tdi: Mapping[str, int]
    ) -> dict[str, int]:
        """The SMC and SEP STAP host pins and CPU client TDOs that the inputs and the
        STAP host TDI set without the TAP."""
        expected = {}
        for cpu in ("smc", "sep"):
            tap_ctrl = ext_inputs[f"ext_jtag_{cpu}_cpu_client_tap_ctrl"]
            expected[f"jtag_stap_{cpu}_tms"] = (tap_ctrl >> TAP_CTRL_TMS_BIT) & 1
            expected[f"jtag_stap_{cpu}_tck"] = (tap_ctrl >> TAP_CTRL_TCK_BIT) & 1
            expected[f"jtag_stap_{cpu}_trst_n"] = (tap_ctrl >> TAP_CTRL_TRST_N_BIT) & 1
            expected[f"jtag_stap_{cpu}_tdo"] = ext_inputs[f"ext_jtag_{cpu}_cpu_client_tdi"]
            expected[f"jtag_stap_{cpu}_tdo_oen"] = 0
            expected[f"ext_jtag_{cpu}_cpu_client_tdo"] = host_tdi[cpu]
        return expected

    @staticmethod
    def host_tdi_inverse_of_cpu_client_tdi(ext_inputs: Mapping[str, int]) -> dict[str, int]:
        """The STAP host TDI of each CPU at the inverse of its CPU client TDI."""
        return {cpu: 1 - ext_inputs[f"ext_jtag_{cpu}_cpu_client_tdi"] for cpu in ("smc", "sep")}

    def no_tap_constants(self) -> dict[str, int]:
        """The JTAG pin, STAP and scan outputs that the build without the TAP holds."""
        constants = dict.fromkeys(NO_TAP_ZERO_OUTPUTS + NO_TAP_ZERO_TB_IF_OUTPUTS, 0)
        constants["jtag_ptap_state"] = int(OcahJtagState.TEST_LOGIC_RESET)
        constants["jtag_ptap_inst_decoded"] = self.decoded_mask(DtpJtagInstr.IDCODE)
        return constants

    def read_tb_if_zero_outputs(self) -> dict[str, int]:
        """The constant outputs of the build without the TAP that the JTAG driver does
        not sample."""
        return {name: self.cfg.tb_if.sample(name) for name in NO_TAP_ZERO_TB_IF_OUTPUTS}

    def inverted_cpu_client_inputs(self, ext_inputs: Mapping[str, int]) -> dict[str, int]:
        """The CPU client inputs of ``ext_inputs`` with every bit inverted."""
        widths = self.cfg.tb_if.ext_jtag_input_widths()
        return {name: ext_inputs[name] ^ ((1 << widths[name]) - 1) for name in CPU_CLIENT_INPUTS}

    async def settle_on_both_clocks(self) -> None:
        """Run idle TCK cycles in Run-Test/Idle, then system clock cycles, so that a path
        through a flop on either clock reaches the outputs. Without the TAP, the
        TCK of the JTAG pins clocks no logic of the DUT."""
        if self.cfg.tb_if.has_tap():
            for _ in range(SETTLE_TCK_CYCLES):
                await self.tms_step(0)
        await self.wait_sys_cycles()

    async def check_stap_host_pins_hold(
        self, ext_inputs: Mapping[str, int], held: Mapping[str, int], *, context: str
    ) -> None:
        """Invert the CPU client inputs and record that no STAP host pin follows them.

        ``held`` holds the STAP host pins sampled with ``ext_inputs``. A pin
        can change only through a path from these inputs, or through TCK
        cycles. The inputs change at a falling edge of the system clock. The
        pins are judged in that time step, and again after idle TCK and system
        clock cycles for a path through a flop.
        """
        expected = {name: held[name] for name in STAP_HOST_PINS}
        await self.check_after_cpu_client_inversion(ext_inputs, expected, context=context)

    async def check_stap_host_pins_follow(
        self, ext_inputs: Mapping[str, int], host_tdi: Mapping[str, int], *, context: str
    ) -> None:
        """Invert the CPU client inputs and record that the pins they drive follow them.

        The inputs change at a falling edge of the system clock. The STAP host
        pins and the CPU client TDOs are judged in that time step, because the
        path has no flop, and again after idle TCK and system clock cycles.
        The STAP host TDI holds, so each CPU client TDO holds too.
        """
        inverted = {**ext_inputs, **self.inverted_cpu_client_inputs(ext_inputs)}
        expected = self.expected_cpu_debug_tap_pins(inverted, host_tdi)
        await self.check_after_cpu_client_inversion(ext_inputs, expected, context=context)

    async def check_after_cpu_client_inversion(
        self, ext_inputs: Mapping[str, int], expected: Mapping[str, int], *, context: str
    ) -> None:
        """Invert the CPU client inputs, record ``expected`` in the drive time step and
        after settling, then restore the inputs."""
        await self.wait_sys_falling_edge()
        self.cfg.tb_if.set_ext_jtag_inputs(self.inverted_cpu_client_inputs(ext_inputs))
        item = await self.sample_observables()
        self.record_cpu_client_inversion(
            item.signals, expected, context=f"{context} in the drive time step"
        )
        await self.settle_on_both_clocks()
        item = await self.sample_observables()
        self.record_cpu_client_inversion(
            item.signals, expected, context=f"{context} after settling"
        )
        self.cfg.tb_if.set_ext_jtag_inputs({name: ext_inputs[name] for name in CPU_CLIENT_INPUTS})

    def record_cpu_client_inversion(
        self, signals: Mapping[str, int], expected: Mapping[str, int], *, context: str
    ) -> None:
        """Record each output in ``expected`` with the CPU client inputs inverted."""
        for name, value in expected.items():
            self.family_check(
                EXT_JTAG_CHECK_ID,
                f"{name} with the CPU client inputs inverted",
                signals[name],
                value,
                context=context,
            )

    async def run_random_iterations(self, rng: random.Random, request_mask: int) -> None:
        """Drive seeded random inputs, TDR images and request vectors, and check each."""
        for idx in range(1, self.random_count + 1):
            self.log_iteration(idx, self.random_count, "random inputs and images")
            await self.apply_and_check(
                ext_inputs=self.random_ext_inputs(rng),
                debug_control={name: rng.randint(0, 1) for name in DEBUG_CONTROL_FIELDS},
                reset_enable={name: rng.randint(0, 1) for name in IC_RESET_PORTS},
                reset_control={name: rng.randint(0, 1) for name in IC_RESET_PORTS},
                clk_stop_req=rng.randint(0, request_mask),
                context=f"random#{idx}",
            )

    async def run_random_iterations_without_tap(
        self, rng: random.Random, request_mask: int
    ) -> None:
        """Drive seeded random inputs, with the DMI requests tied off, and request vectors."""
        for idx in range(1, self.random_count + 1):
            self.log_iteration(idx, self.random_count, "random inputs")
            await self.apply_and_check_without_tap(
                ext_inputs=self.with_dmi_requests_tied_off(self.random_ext_inputs(rng)),
                host_tdi={cpu: rng.getrandbits(1) for cpu in ("smc", "sep")},
                clk_stop_req=rng.randint(0, request_mask),
                context=f"random#{idx}",
            )

    @staticmethod
    def with_dmi_requests_tied_off(ext_inputs: Mapping[str, int]) -> dict[str, int]:
        """``ext_inputs`` with each DMI TDR request at its tie-off value."""
        tie_offs = {name: EXT_JTAG_INPUT_TIE_OFFS[name] for name in DMI_REQUEST_INPUTS}
        return {**ext_inputs, **tie_offs}

    def check_no_bridge_request(self, counts_before: Mapping[str, int]) -> None:
        """Record that no request-VALID count of a bridge port changed."""
        for name in BRIDGE_REQUEST_COUNTERS:
            count_after = self.cfg.tb_if.sample(name)
            self.family_check(
                EXT_JTAG_CHECK_ID,
                f"{name} change",
                count_after - counts_before[name],
                0,
                context=f"before={counts_before[name]} after={count_after}",
            )

    async def body(self) -> None:
        has_tap = self.cfg.tb_if.has_tap()
        # Without the TAP no IR or DR scan exists, so the scan cross-check stays off.
        await self.attach_family_checker({EXT_JTAG_CHECK_ID, DBG_PIN_CHECK_ID}, use_monitor=has_tap)
        if has_tap:
            await self.check_build_with_tap()
        else:
            await self.check_build_without_tap()
        await self.finalize_family_checker()

    async def check_build_with_tap(self) -> None:
        """The default build: the TDRs drive the outputs and the inputs are ignored."""
        self.log_banner("External JTAG Block Ports, Default Build")
        rng = self.rng("ext_jtag_ports")
        request_mask = (1 << DTP_NUM_CLK_STOP_REQ) - 1
        debug_control_cleared = dict.fromkeys(DEBUG_CONTROL_FIELDS, 0)
        debug_control_set = dict.fromkeys(DEBUG_CONTROL_FIELDS, 1)
        slices_default = dict.fromkeys(IC_RESET_PORTS, 1)
        slices_override = dict.fromkeys(IC_RESET_PORTS, 0)

        self.log_step(1, "Reset the TAP, open every level, and take the bridge request counts")
        await self.reset_to_tlr()
        await self.enable_all_debug()
        counts_before = {name: self.cfg.tb_if.sample(name) for name in BRIDGE_REQUEST_COUNTERS}

        self.log_step(2, "Drive every input at all ones with the TDRs at their reset values")
        await self.apply_and_check(
            ext_inputs=self.all_ones_ext_inputs(),
            debug_control=debug_control_cleared,
            reset_enable=slices_default,
            reset_control=slices_default,
            clk_stop_req=0,
            context="inputs all ones, TDRs at reset",
        )

        self.log_step(3, "Tie every input off with the TDRs set and every request line high")
        await self.apply_and_check(
            ext_inputs=EXT_JTAG_INPUT_TIE_OFFS,
            debug_control=debug_control_set,
            reset_enable=slices_override,
            reset_control=slices_override,
            clk_stop_req=request_mask,
            context="inputs tied off, TDRs set",
        )

        self.log_step(4, "Run seeded random inputs, TDR images and request vectors")
        await self.run_random_iterations(rng, request_mask)

        self.log_step(5, "Tie the inputs off and restore the TDRs and the requests")
        await self.apply_and_check(
            ext_inputs=EXT_JTAG_INPUT_TIE_OFFS,
            debug_control=debug_control_cleared,
            reset_enable=slices_default,
            reset_control=slices_default,
            clk_stop_req=0,
            context="restored",
        )

        self.log_step(6, "Check that the bridges started no AXI request")
        self.check_no_bridge_request(counts_before)
        self.log_summary(
            "External JTAG block ports, default build",
            directed_vectors=3,
            random_iterations=self.random_count,
        )

    async def check_build_without_tap(self) -> None:
        """The build without the TAP: the inputs drive the outputs."""
        self.log_banner("External JTAG Block Ports, Build Without the TAP")
        rng = self.rng("ext_jtag_ports")
        request_mask = (1 << DTP_NUM_CLK_STOP_REQ) - 1

        self.log_step(1, "Open every level and take the bridge request counts")
        await self.enable_all_debug()
        counts_before = {name: self.cfg.tb_if.sample(name) for name in BRIDGE_REQUEST_COUNTERS}

        self.log_step(2, "Drive every input at all ones, except the DMI requests")
        all_ones = self.with_dmi_requests_tied_off(self.all_ones_ext_inputs())
        await self.apply_and_check_without_tap(
            ext_inputs=all_ones,
            host_tdi=self.host_tdi_inverse_of_cpu_client_tdi(all_ones),
            clk_stop_req=0,
            context="inputs all ones",
        )

        self.log_step(3, "Tie every input off with every request line high")
        await self.apply_and_check_without_tap(
            ext_inputs=EXT_JTAG_INPUT_TIE_OFFS,
            host_tdi=self.host_tdi_inverse_of_cpu_client_tdi(EXT_JTAG_INPUT_TIE_OFFS),
            clk_stop_req=request_mask,
            context="inputs tied off",
        )

        self.log_step(4, "Run seeded random inputs and request vectors")
        await self.run_random_iterations_without_tap(rng, request_mask)

        self.log_step(5, "Tie the inputs off and clear the requests")
        await self.apply_and_check_without_tap(
            ext_inputs=EXT_JTAG_INPUT_TIE_OFFS,
            host_tdi=STAP_HOST_TDI_TIE_OFFS,
            clk_stop_req=0,
            context="restored",
        )

        self.log_step(6, "Check that the bridges started no AXI request")
        self.check_no_bridge_request(counts_before)
        self.log_summary(
            "External JTAG block ports, build without the TAP",
            directed_vectors=3,
            random_iterations=self.random_count,
        )
