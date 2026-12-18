# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for dtp_ext_jtag_ports_test."""

from __future__ import annotations

import random
from collections.abc import Mapping

from env.dtp_dbg_disable import full_dbg_disable
from env.dtp_dv_cfg import DTP_NUM_CLK_STOP_REQ
from env.dtp_tb_if import EXT_JTAG_INPUT_TIE_OFFS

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


class dtp_ext_jtag_ports_test_seq(dtp_debug_tdr_base_test_seq):
    """Check the ports of the DUT for an external JTAG block in the default build.

    With ``JTAG_ENABLE`` at 1 the DTP reads none of these inputs: the
    DEBUG_CONTROL, boot-stall, IC_RESET and ``stop_clks`` outputs follow the
    TDRs of the DTP TAP, the bridges start no AXI request, the SMC and SEP
    STAP host pins do not follow the CPU client inputs, and the outputs
    for the external block keep their constant values. ``cla_clock_stop_o``,
    an output of both builds, is the OR of the clock-stop request lanes. The
    lifecycle levels stay open; ``dtp_jtag_ic_reset_gate_test`` covers them.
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

    async def check_stap_host_pins_hold(
        self, ext_inputs: Mapping[str, int], held: Mapping[str, int], *, context: str
    ) -> None:
        """Invert the CPU client inputs and record that no STAP host pin follows them.

        ``held`` holds the STAP host pins sampled with ``ext_inputs``. TCK is
        idle, so a pin can change only through a path from these inputs. The
        inputs change at a falling edge of the system clock. The pins are judged
        in that time step, and again after system clock cycles for a path
        through a flop.
        """
        widths = self.cfg.tb_if.ext_jtag_input_widths()
        inverted = {
            name: ext_inputs[name] ^ ((1 << widths[name]) - 1) for name in CPU_CLIENT_INPUTS
        }
        await self.wait_sys_falling_edge()
        self.cfg.tb_if.set_ext_jtag_inputs(inverted)
        item = await self.sample_observables()
        self.record_stap_host_pins(item.signals, held, context=f"{context} in the drive time step")
        await self.wait_sys_cycles()
        item = await self.sample_observables()
        self.record_stap_host_pins(item.signals, held, context=f"{context} after settling")
        self.cfg.tb_if.set_ext_jtag_inputs({name: ext_inputs[name] for name in CPU_CLIENT_INPUTS})

    def record_stap_host_pins(
        self, signals: Mapping[str, int], held: Mapping[str, int], *, context: str
    ) -> None:
        """Record each STAP host pin against its value before the inputs were inverted."""
        for name in STAP_HOST_PINS:
            self.family_check(
                EXT_JTAG_CHECK_ID,
                f"{name} with the CPU client inputs inverted",
                signals[name],
                held[name],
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
        self.log_banner("External JTAG Block Ports, Default Build")
        await self.attach_family_checker({EXT_JTAG_CHECK_ID, DBG_PIN_CHECK_ID})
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

        self.log_step(5, "Check that the bridges started no AXI request")
        self.check_no_bridge_request(counts_before)

        self.log_step(6, "Tie the inputs off and restore the TDRs and the requests")
        await self.apply_and_check(
            ext_inputs=EXT_JTAG_INPUT_TIE_OFFS,
            debug_control=debug_control_cleared,
            reset_enable=slices_default,
            reset_control=slices_default,
            clk_stop_req=0,
            context="restored",
        )
        await self.finalize_family_checker()
