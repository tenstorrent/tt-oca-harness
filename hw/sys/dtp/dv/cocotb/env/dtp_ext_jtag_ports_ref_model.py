# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ext_jtag_ports reference model: the outputs that an external JTAG block sets without the TAP.

With ``JTAG_ENABLE`` at 0, the DTP passes the inputs for an external JTAG
block to these outputs, with no flop (DTP port table):

- The CLA clock-stop enable, the boot stall and the boot-stall override
  follow their inputs.
- The TMS, TCK and TRST_N of the SMC and SEP STAP host ports follow the CPU
  client TAP control input. Each host TDO follows the CPU client TDI, and
  each host TDO enable is 0.
- Each CPU client TDO follows the TDI that its STAP host port receives.
- The SMC and SEP IC_RESET slices follow their slice inputs. The external
  slice holds ``.ovrd`` at 0 and ``.val`` at all ones.
- A closed lifecycle level holds the ``.ovrd`` bits that it gates at 0
  (DTP clock and reset section): ``stap_smc`` the SMC bits of the bench's
  ``JTAG_IC_RESET_SMC_GATE``, and ``stap_sep`` every SEP bit.
- ``sep_dmi_core_enable_o`` is 1 only when ``stap_sep`` is 0.
- The primary TAP state is Test-Logic-Reset, the decoded instruction is
  IDCODE, and the other JTAG pin, STAP and scan outputs are 0.

Consumes the ``DtpExtJtagPortsMonitor`` stream (``write``), which carries
samples of the build without the TAP only, and publishes one prediction per
sample. ``DTP_EXT_JTAG_PORTS_REF_MODEL_NEGATIVE`` inverts bit 0 of every
predicted output, so the run must fail. No comparison, no reporting. The
SV-UVM twin is ``dtp_ext_jtag_ports_ref_model``.
"""

from __future__ import annotations

from collections.abc import Mapping

from ocah_jtag_vip import OcahJtagState
from ocah_lib import OcahKnobs, OcahRefModel

from .dtp_dv_cfg import DTP_IC_RESET_SMC_GATE, DTP_NUM_EXT_IC_RESET, DTP_NUM_SEP_IC_RESET
from .dtp_ext_jtag_ports_item import EXT_JTAG_PORTS_ZERO_OUTPUTS, DtpExtJtagPortsItem
from .dtp_types import TAP_CTRL_TCK_BIT, TAP_CTRL_TMS_BIT, TAP_CTRL_TRST_N_BIT, DtpJtagInstr

__all__ = ["DtpExtJtagPortsRefModel", "predict_ext_jtag_ports"]

NEGATIVE_KNOB = "DTP_EXT_JTAG_PORTS_REF_MODEL_NEGATIVE"


def predict_ext_jtag_ports(inputs: Mapping[str, int]) -> dict[str, int]:
    """The outputs of the build without the TAP, from one sample of the inputs."""
    predicted = dict.fromkeys(EXT_JTAG_PORTS_ZERO_OUTPUTS, 0)
    predicted["jtag_ptap_state"] = int(OcahJtagState.TEST_LOGIC_RESET)
    predicted["jtag_ptap_inst_decoded"] = 1 << int(DtpJtagInstr.IDCODE)
    predicted["cla_clock_stop_en"] = inputs["ext_jtag_cla_clock_stop_en"]
    predicted["jtag_boot_stall_ovrd"] = inputs["ext_jtag_boot_stall_ovrd"]
    predicted["jtag_boot_stall"] = inputs["ext_jtag_boot_stall"]
    predicted["sep_dmi_core_enable"] = 1 - inputs["dbg_disable_stap_sep"]
    predicted.update(_ic_reset_slices(inputs))
    for cpu in ("smc", "sep"):
        predicted.update(_cpu_debug_tap_pins(inputs, cpu))
    return predicted


def _ic_reset_slices(inputs: Mapping[str, int]) -> dict[str, int]:
    """The three IC_RESET slices under the lifecycle gate."""
    smc_closed_bits = DTP_IC_RESET_SMC_GATE if inputs["dbg_disable_stap_smc"] else 0
    sep_closed_bits = (1 << DTP_NUM_SEP_IC_RESET) - 1 if inputs["dbg_disable_stap_sep"] else 0
    return {
        "jtag_ic_reset_smc_ovrd": inputs["ext_jtag_ic_reset_smc_ovrd"] & ~smc_closed_bits,
        "jtag_ic_reset_smc_ctrl_n": inputs["ext_jtag_ic_reset_smc_val"],
        "jtag_ic_reset_sep_ovrd": inputs["ext_jtag_ic_reset_sep_ovrd"] & ~sep_closed_bits,
        "jtag_ic_reset_sep_ctrl_n": inputs["ext_jtag_ic_reset_sep_val"],
        "jtag_ic_reset_ext_ovrd": 0,
        "jtag_ic_reset_ext_ctrl_n": (1 << DTP_NUM_EXT_IC_RESET) - 1,
    }


def _cpu_debug_tap_pins(inputs: Mapping[str, int], cpu: str) -> dict[str, int]:
    """The STAP host pins and the CPU client TDO of the ``smc`` or ``sep`` CPU debug TAP."""
    tap_ctrl = inputs[f"ext_jtag_{cpu}_cpu_client_tap_ctrl"]
    return {
        f"jtag_stap_{cpu}_tms": (tap_ctrl >> TAP_CTRL_TMS_BIT) & 1,
        f"jtag_stap_{cpu}_tck": (tap_ctrl >> TAP_CTRL_TCK_BIT) & 1,
        f"jtag_stap_{cpu}_trst_n": (tap_ctrl >> TAP_CTRL_TRST_N_BIT) & 1,
        f"jtag_stap_{cpu}_tdo": inputs[f"ext_jtag_{cpu}_cpu_client_tdi"],
        f"jtag_stap_{cpu}_tdo_oen": 0,
        f"ext_jtag_{cpu}_cpu_client_tdo": inputs[f"jtag_stap_{cpu}_host_tdi"],
    }


class DtpExtJtagPortsRefModel(OcahRefModel):
    """Port samples in, one prediction of their outputs per sample out."""

    def build_phase(self) -> None:
        super().build_phase()
        self.negative = OcahKnobs.is_set(NEGATIVE_KNOB)
        if self.negative:
            self.logger.warning(
                "NEGATIVE VALIDATION: every predicted external JTAG block output is corrupted (%s)",
                NEGATIVE_KNOB,
            )

    def write(self, item: DtpExtJtagPortsItem) -> None:
        """Predict the outputs of the sample from its inputs."""
        predicted = predict_ext_jtag_ports(item.inputs)
        if self.negative:
            predicted = {name: value ^ 1 for name, value in predicted.items()}
        self.expected_ap.write(
            DtpExtJtagPortsItem(inputs=item.inputs, outputs=predicted, time_ns=item.time_ns)
        )
