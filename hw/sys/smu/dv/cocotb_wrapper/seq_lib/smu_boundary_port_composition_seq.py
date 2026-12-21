# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_boundary_port_composition_test.

Reads the elaborated SEP=1 `smu` boundary passively: port presence, the widths
the specifications state, the idle values the specifications state, and the
inertness of the cross-trigger CTP channels while their data inputs rest.
`smu_wrapper` passes the CTP data inputs through, and the bench, as the
integrator the port table's "Tie to '0 if unused" note addresses, holds the
req_in, ack_in and ack_out data inputs at zero (tb/tb_wrapper_top.sv ties
ack_out; req_in and ack_in follow bench nets smu_base_test drives to zero). The
req_out data input sits on the bench's wire-OR board, resting at the pull-up
the reset-default CONFIG.INVERT=0 implies with no chiplet pulling.
smu_xtrig_ctp_pad_test is the live control: there a request on req_in moves
ack_out at the pads.

Every width compared is a specification value: `hw/sys/smu/doc/port_table.adoc`
for the port rows, `doc/integrator/src/smu.adoc` for the parameter defaults,
`doc/integrator/src/smu-smc.adoc` and the SMC port table for the external
interrupt count and the system AXI input ID width,
`doc/integrator/src/smu-composition.adoc` ("SMU AXI Crossbar Address Map")
for the ID and user widths of `smu_axi_in` and `smu_axi_out` and for the 6-bit
ID the crossbar presents to the SEP and SMC inbound subordinates,
`doc/datasheets/src/smu.adoc` ("At a glance") for the 10-bit crossbar output
ID both ID-width converters take, and the generated `reset_unit` register
header for `SS_CONFIG`.

The two "idle value" compares read an output after bring-up and compare it
with the value the specification gives for that state: `ss_config_o` presents
the `SS_CONFIG` reset value, and `skip_mem_repair_o` is clear after a cold
reset with no isolation request pending. Write-through and the FLR path are
proven by smu_smc_boundary_io_test, not here.

``smc_shadow_regs_o`` is read at the `smu` port, the `smu_wrapper` port and the
bench net after the cold boot's fuse sense completes, and each is compared
with the image ``+smc_efuse_hex`` names, which the testlist sets to one that
programs every bit.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from seq_lib.smu_addr_map import reset_unit_u32
from seq_lib.smu_boundary_regs import cross_trigger_u32
from seq_lib.smu_compose_helpers import (
    LC_STATE_O_WIDTH,
    LCC_DEMOTE_WIDTH,
    NUM_INT_TO_SMC,
    NUM_SUBSYSTEMS,
    SEP_SYS_IN_ID_WIDTH,
    SMC_SYS_IN_ID_WIDTH,
    SMU_AXI_IN_ID_WIDTH,
    SMU_AXI_OUT_ID_WIDTH,
    SMU_AXI_USER_WIDTH,
    XBAR_OUTPUT_ID_WIDTH,
    XTRIG_NUM_CTP,
    XTRIG_NUM_INT_CT,
    bit_width,
    hier,
    sample,
)
from seq_lib.smu_fuse_gate_helpers import wait_fuse_sense_done
from seq_lib.smu_tb_pins import smu_scope, tb_pin

CTP_GROUPS = ("req_out", "req_in", "ack_in", "ack_out")
# The bench exports $bits of every ID and user field of the smu AXI boundary
# ports as one byte per channel, AW in the low byte, in these orders.
ID_CHANNELS = ("aw", "b", "r", "ar")
USER_CHANNELS = ("aw", "w", "b", "r", "ar")
CTP_LEGS = ("dout_o", "dout_en_o", "din_i", "din_en_o")
INERT_WINDOW_CYCLES = 64
# CT_Req_out is a wire-OR wire; the generated cross-trigger header's
# CONFIG.INVERT reset selects its sense, and INVERT=0 makes it active-low, so
# with no chiplet pulling every req_out lane rests high. The wrapper passes
# the other three groups through, and the bench holds them at zero.
CONFIG_INVERT_RESET = cross_trigger_u32("CROSS_TRIGGER_PORT__CONFIG__INVERT_reset")

# hw/sys/smc/regs/gen/c/blocks/reset_unit.h: the SS_CONFIG field the port
# presents, its width and its reset value.
SS_CONFIG_WIDTH = reset_unit_u32("RESET_UNIT__SS_CONFIG__SS_CONFIG_bw")
SS_CONFIG_RESET = reset_unit_u32("RESET_UNIT__SS_CONFIG__SS_CONFIG_reset")
# doc/integrator/src/smu.adoc, memory repair: skip_mem_repair_o follows the
# isolation request path, and a cold reset with no isolation request pending
# executes repair.
SKIP_MEM_REPAIR_IDLE = 0


def channel_widths(packed: int, channels: tuple[str, ...]) -> dict[str, int]:
    """The per-channel $bits values of one exported width vector."""
    return {ch: (packed >> (8 * idx)) & 0xFF for idx, ch in enumerate(channels)}


def smc_efuse_image(bits: int) -> int:
    """The SMC eFuse image ``+smc_efuse_hex`` names, as the shadow map it senses to.

    Fuse word ``i`` of the ``$readmemh`` image is shadow bits ``32i+31..32i``,
    and a word the image does not reach is zero (``hw/sys/smc/regs/gen/c/smc_addr.h``
    tiles the 1024-byte map with 4-byte words).
    """
    named = cocotb.plusargs.get("smc_efuse_hex")
    if named is None:
        raise AssertionError("+smc_efuse_hex is required: it is the image the sense reads")
    value = 0
    idx = 0
    for raw in Path(str(named)).read_text(encoding="ascii").splitlines():
        for tok in raw.split("//", 1)[0].split():
            if tok.startswith("@"):
                idx = int(tok[1:], 16)
                continue
            value |= (int(tok, 16) & 0xFFFF_FFFF) << (32 * idx)
            idx += 1
    return value & ((1 << bits) - 1)


class smu_boundary_port_composition_seq:
    """Boundary port widths, presence, idle values and tie-off inertness on the SEP=1 wrapper."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.sb = test.env.scoreboard

    def _width(self, scope, name: str, expected: int, evidence: str | None = None) -> None:
        handle = hier(scope, name)
        self.sb.expect_eq(
            f"{name} width",
            bit_width(handle, name),
            expected,
            evidence=evidence,
        )

    async def run(self) -> None:
        dut = self.dut
        sb = self.sb
        smu = smu_scope(dut)
        await self.test.cfg.reset_done.wait()
        await ClockCycles(dut.clk_smu_i, 8)

        sep = sample(dut.sep_enabled_o, "sep_enabled_o")
        sb.expect_eq("SEP=1 build profile", sep, 1)

        # SMU-LC-STATE.S1 / SMU-LC-DEMOTE.S1
        self._width(smu, "lc_state_o", LC_STATE_O_WIDTH, "CHK-SMU-LC-STATE-S1")
        lc = sample(hier(smu, "lc_state_o"), "lc_state_o")
        self._width(smu, "lcc_demote_state_1_o", LCC_DEMOTE_WIDTH, "CHK-SMU-LC-DEMOTE-S1")
        self._width(smu, "lcc_demote_state_2_o", LCC_DEMOTE_WIDTH, "CHK-SMU-LC-DEMOTE-S1")
        d1 = sample(hier(smu, "lcc_demote_state_1_o"), "lcc_demote_state_1_o")
        d2 = sample(hier(smu, "lcc_demote_state_2_o"), "lcc_demote_state_2_o")
        self.log.info("lifecycle boundary: lc_state_o=0x%02x demote1=%d demote2=%d", lc, d1, d2)

        # SMU-INT-AGG.S1
        self._width(smu, "smc_ext_interrupts_i", NUM_INT_TO_SMC, "CHK-SMU-INT-AGG-S1")

        # smu-composition.adoc "SMU AXI Crossbar Address Map": smu_axi_in
        # accepts 8-bit transaction IDs, smu_axi_out presents 10-bit ones, and
        # the SMU AXI ports carry 12-bit user fields on all five channels.
        widths = {
            "smu_axi_in id": (
                channel_widths(
                    sample(dut.obs_smu_axi_in_id_widths_o, "obs_smu_axi_in_id_widths_o"),
                    ID_CHANNELS,
                ),
                SMU_AXI_IN_ID_WIDTH,
            ),
            "smu_axi_out id": (
                channel_widths(
                    sample(dut.obs_smu_axi_out_id_widths_o, "obs_smu_axi_out_id_widths_o"),
                    ID_CHANNELS,
                ),
                SMU_AXI_OUT_ID_WIDTH,
            ),
            "smu_axi_in user": (
                channel_widths(
                    sample(dut.obs_smu_axi_in_user_widths_o, "obs_smu_axi_in_user_widths_o"),
                    USER_CHANNELS,
                ),
                SMU_AXI_USER_WIDTH,
            ),
            "smu_axi_out user": (
                channel_widths(
                    sample(dut.obs_smu_axi_out_user_widths_o, "obs_smu_axi_out_user_widths_o"),
                    USER_CHANNELS,
                ),
                SMU_AXI_USER_WIDTH,
            ),
        }
        self.log.info(
            "CHK-SMU-BOUNDARY-ID-USER-WIDTH $bits per channel: %s",
            {name: got for name, (got, _want) in widths.items()},
        )
        sb.expect_eq(
            "CHK-SMU-BOUNDARY-ID-USER-WIDTH $bits of every ID and user field of the smu AXI "
            "boundary ports: smu_axi_in IDs 8, smu_axi_out IDs 10, user 12 on all five channels",
            {name: got for name, (got, _want) in widths.items()},
            {name: dict.fromkeys(got, want) for name, (got, want) in widths.items()},
            evidence="CHK-SMU-BOUNDARY-ID-USER-WIDTH",
        )
        # SMU-EXT-SMN.S4: the SMC-side converter presents the 6-bit ID the
        # SMC system AXI input specifies; the SEP-side converter presents the
        # 6-bit ID smu-composition.adoc states the crossbar presents to the
        # SEP inbound subordinate; both take the 10-bit crossbar output ID the
        # SMU datasheet states.
        for conv, want, evidence in (
            ("u_iw_conv_smc", SMC_SYS_IN_ID_WIDTH, "CHK-SMU-EXT-SMN-S4"),
            ("u_iw_conv_sep", SEP_SYS_IN_ID_WIDTH, "CHK-SMU-SEP-IN-ID-WIDTH"),
        ):
            inst = hier(smu, f"u_sep_dtp_wrap.gen_sep.{conv}")
            sb.expect_eq(
                f"{conv} crossbar-side ID width",
                sample(inst.AxiSlvPortIdWidth, f"{conv}.AxiSlvPortIdWidth"),
                XBAR_OUTPUT_ID_WIDTH,
                evidence="CHK-SMU-XBAR-OUT-ID-WIDTH",
            )
            sb.expect_eq(
                f"{conv} subsystem-side ID width",
                sample(inst.AxiMstPortIdWidth, f"{conv}.AxiMstPortIdWidth"),
                want,
                evidence=evidence,
            )

        # SMU-XTRIG-CTP.S1
        for group in CTP_GROUPS:
            for leg in CTP_LEGS:
                self._width(smu, f"xtrig_ctp_{group}_{leg}", XTRIG_NUM_CTP, "CHK-SMU-XTRIG-CTP-S1")

        # SMU-XTRIG-CTP.S6: resting data inputs, observed at the SMU boundary and
        # at the DTP consumer, leave every CTP output and the CTM boundary static
        # at zero.
        assert CONFIG_INVERT_RESET == 0, (
            f"CONFIG.INVERT reset {CONFIG_INVERT_RESET} in the generated header: the req_out "
            f"resting level below assumes the active-low wire INVERT=0 selects"
        )
        rest = {g: 0 for g in CTP_GROUPS}
        rest["req_out"] = (1 << XTRIG_NUM_CTP) - 1
        for group in CTP_GROUPS:
            name = f"xtrig_ctp_{group}_din_i"
            label = "wire-OR rest" if group == "req_out" else "tie-off"
            sb.expect_eq(
                f"{name} {label} at the SMU boundary",
                sample(hier(smu, name), name),
                rest[group],
                evidence="CHK-SMU-XTRIG-CTP-S6",
            )
            sb.expect_eq(
                f"{name} {label} at the DTP consumer",
                sample(hier(smu, f"u_sep_dtp_wrap.u_dtp.{name}"), f"u_dtp.{name}"),
                rest[group],
                evidence="CHK-SMU-XTRIG-CTP-S6",
            )
        watched = {f"xtrig_ctp_{g}_dout_o": hier(smu, f"xtrig_ctp_{g}_dout_o") for g in CTP_GROUPS}
        watched["xtrig_ctm_src_req_o"] = hier(smu, "xtrig_ctm_src_req_o")
        watched["xtrig_ctm_dst_ack_o"] = hier(smu, "xtrig_ctm_dst_ack_o")
        sb.expect_eq(
            "xtrig_ctm_src_req_o width",
            bit_width(watched["xtrig_ctm_src_req_o"], "xtrig_ctm_src_req_o"),
            XTRIG_NUM_INT_CT,
        )
        first = {name: sample(sig, name) for name, sig in watched.items()}
        changes = {name: 0 for name in watched}
        for _ in range(INERT_WINDOW_CYCLES):
            await RisingEdge(dut.clk_smu_i)
            for name, sig in watched.items():
                if sample(sig, name) != first[name]:
                    changes[name] += 1
        self.log.info("CTP inert window: first=%s changes=%s", first, changes)
        sb.expect_eq(
            f"CTP outputs and CTM boundary static over {INERT_WINDOW_CYCLES} clk_smu cycles",
            sum(changes.values()),
            0,
            evidence="CHK-SMU-XTRIG-CTP-S6",
        )
        sb.expect_eq(
            "CTP outputs and CTM boundary idle at zero under resting inputs",
            sum(first.values()),
            0,
            evidence="CHK-SMU-XTRIG-CTP-S6",
        )

        # SMU-SSRESET.S2 / S4
        ss_ctrl = hier(smu, "ss_reset_ctrl_o")
        sb.expect_eq(
            "ss_reset_ctrl_o element count",
            bit_width(ss_ctrl, "ss_reset_ctrl_o"),
            NUM_SUBSYSTEMS,
            evidence="CHK-SMU-SSRESET-S2",
        )
        elem_widths = set()
        for idx in range(NUM_SUBSYSTEMS):
            elem = ss_ctrl[idx]
            elem_widths.add(bit_width(elem, f"ss_reset_ctrl_o[{idx}]"))
            sample(elem, f"ss_reset_ctrl_o[{idx}]")
        self.log.info("ss_reset_ctrl_o: %d elements of %s bits", NUM_SUBSYSTEMS, elem_widths)
        self._width(smu, "ss_config_o", SS_CONFIG_WIDTH, "CHK-SMU-SSRESET-S4")
        cfg_val = sample(hier(smu, "ss_config_o"), "ss_config_o")
        sb.expect_eq(
            "ss_config_o presents the SS_CONFIG reset value after bring-up",
            cfg_val,
            SS_CONFIG_RESET,
            evidence="CHK-SMU-SSRESET-S4",
        )
        self.log.info("ss_config_o=0x%08x", cfg_val)

        # SMU-FUSE-SENSE.S4 / SMU-EFUSE-SHIM-SMC.S3
        self._width(smu, "skip_mem_repair_o", 1, "CHK-SMU-FUSE-SENSE-S4")
        sb.expect_eq(
            "no FLR isolation request is pending at the wrapper pin",
            sample(dut.tb_isolate_sequence_trigger, "tb_isolate_sequence_trigger"),
            0,
        )
        skip = sample(hier(smu, "skip_mem_repair_o"), "skip_mem_repair_o")
        sb.expect_eq(
            "skip_mem_repair_o clear after cold reset with no isolation request",
            skip,
            SKIP_MEM_REPAIR_IDLE,
            evidence="CHK-SMU-FUSE-SENSE-S4",
        )
        # port_table.adoc types smc_shadow_regs_o as smc_efuse_pkg::efuse_map_t
        # and states no width. The wrapper port is compared with the `smu` port
        # and the bench net at width, and after this cold boot's sense with the
        # image the leaf names, all three carry that image.
        shadow = hier(smu, "smc_shadow_regs_o")
        wrapper_shadow = hier(tb_pin(dut, "u_dut"), "smc_shadow_regs_o")
        shadow_bits = bit_width(shadow, "smc_shadow_regs_o")
        sb.expect_eq(
            "smu_wrapper smc_shadow_regs_o and the boundary net are as wide as the smu port",
            (
                bit_width(wrapper_shadow, "u_dut.smc_shadow_regs_o"),
                bit_width(dut.smc_shadow_regs, "smc_shadow_regs"),
            ),
            (shadow_bits, shadow_bits),
            evidence="CHK-SMU-EFUSE-SHIM-SMC-S3",
        )
        image = smc_efuse_image(shadow_bits)
        sb.expect_true(
            "the leaf's SMC eFuse image programs at least one shadow bit",
            image != 0,
            evidence="CHK-SMU-EFUSE-SHIM-SMC-S3",
        )
        await wait_fuse_sense_done(dut, self.log, phase="cold boot")
        sensed = {
            "smu.smc_shadow_regs_o": sample(shadow, "smc_shadow_regs_o"),
            "u_dut.smc_shadow_regs_o": sample(wrapper_shadow, "u_dut.smc_shadow_regs_o"),
            "smc_shadow_regs": sample(dut.smc_shadow_regs, "smc_shadow_regs"),
        }
        self.log.info(
            "smc_shadow_regs after the sense: %s bit(s) set of %d; image %d bit(s) set",
            {name: bin(value).count("1") for name, value in sensed.items()},
            shadow_bits,
            bin(image).count("1"),
        )
        sb.expect_eq(
            "bits that differ from the sensed image at the smu port, the smu_wrapper port and "
            "the boundary net",
            {name: bin(value ^ image).count("1") for name, value in sensed.items()},
            dict.fromkeys(sensed, 0),
            evidence="CHK-SMU-EFUSE-SHIM-SMC-S3",
        )
        self.log.info("skip_mem_repair_o=%d smc_shadow_regs_o width=%d", skip, shadow_bits)
