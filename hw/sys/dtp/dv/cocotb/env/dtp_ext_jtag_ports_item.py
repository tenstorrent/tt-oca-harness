# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""One sample of the DTP ports for an external JTAG block, observed or predicted.

``DtpExtJtagPortsMonitor`` publishes one item for each time step in which a
member of ``EXT_JTAG_PORTS_INPUTS`` changes. ``inputs`` holds every member of
``EXT_JTAG_PORTS_INPUTS`` and ``outputs`` every member of
``EXT_JTAG_PORTS_OUTPUTS``, both sampled after the time step settles; an
output that holds an X or Z bit is ``None``. ``DtpExtJtagPortsRefModel``
publishes the same type, with the outputs that it predicts from those inputs.
The SV-UVM twin is ``dtp_ext_jtag_ports_item``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .dtp_dbg_disable import DBG_DISABLE_FIELDS
from .dtp_tb_if import EXT_JTAG_INPUT_TIE_OFFS

__all__ = [
    "EXT_JTAG_PORTS_INPUTS",
    "EXT_JTAG_PORTS_OUTPUTS",
    "EXT_JTAG_PORTS_ZERO_OUTPUTS",
    "DtpExtJtagPortsItem",
]

# The TB interface members that start a sample when they change: the inputs
# for an external JTAG block, the lifecycle levels, and the TDI that the SMC
# and SEP STAP host ports receive.
EXT_JTAG_PORTS_INPUTS: tuple[str, ...] = (
    *EXT_JTAG_INPUT_TIE_OFFS,
    *(f"dbg_disable_{field}" for field in DBG_DISABLE_FIELDS),
    "jtag_stap_smc_host_tdi",
    "jtag_stap_sep_host_tdi",
)

# The JTAG pin, STAP and scan outputs that the build without the TAP holds at
# 0 (DTP port table).
EXT_JTAG_PORTS_ZERO_OUTPUTS: tuple[str, ...] = (
    "jtag_tdo",
    "jtag_tdo_oen",
    "jtag_bsr_select",
    "jtag_bsr_shift_en",
    "jtag_bsr_capture_en",
    "jtag_bsr_update_en",
    "jtag_bsr_run_test_idle",
    "jtag_bsr_test_logic_reset",
    "jtag_bsr_runbist",
    "jtag_bsr_chrst_n",
    "jtag_bsr_host_scan_out",
    "jtag_dft_secure_select",
    "jtag_dft_secure_shift_en",
    "jtag_dft_secure_capture_en",
    "jtag_dft_secure_update_en",
    "jtag_dft_secure_host_scan_out",
    "jtag_dft_select",
    "jtag_dft_shift_en",
    "jtag_dft_capture_en",
    "jtag_dft_update_en",
    "jtag_dft_run_test_idle",
    "jtag_dft_test_logic_reset",
    "jtag_dft_runbist",
    "jtag_dft_host_scan_out",
    "jtag_dfd_select",
    "jtag_dfd_shift_en",
    "jtag_dfd_capture_en",
    "jtag_dfd_update_en",
    "jtag_dfd_host_scan_out",
    "jtag_stap_host_select",
    "jtag_stap_host_shift_en",
    "jtag_stap_host_capture_en",
    "jtag_stap_host_update_en",
    "jtag_stap_host_scan_out",
    "jtag_stap_io_tms",
    "jtag_stap_io_tck",
    "jtag_stap_io_trst_n",
    "jtag_stap_io_tdo",
    "jtag_stap_io_tdo_oen",
    "jtag_stap_extra0_tms",
    "jtag_stap_extra0_tck",
    "jtag_stap_extra0_trst_n",
    "jtag_stap_extra0_tdo",
    "jtag_stap_extra0_tdo_oen",
)

# The outputs that the build without the TAP sets in the same time step as
# those inputs, or holds constant (DTP port table).
EXT_JTAG_PORTS_OUTPUTS: tuple[str, ...] = (
    "cla_clock_stop_en",
    "jtag_boot_stall_ovrd",
    "jtag_boot_stall",
    "jtag_ic_reset_smc_ovrd",
    "jtag_ic_reset_smc_ctrl_n",
    "jtag_ic_reset_sep_ovrd",
    "jtag_ic_reset_sep_ctrl_n",
    "jtag_ic_reset_ext_ovrd",
    "jtag_ic_reset_ext_ctrl_n",
    "jtag_stap_smc_tms",
    "jtag_stap_smc_tck",
    "jtag_stap_smc_trst_n",
    "jtag_stap_smc_tdo",
    "jtag_stap_smc_tdo_oen",
    "jtag_stap_sep_tms",
    "jtag_stap_sep_tck",
    "jtag_stap_sep_trst_n",
    "jtag_stap_sep_tdo",
    "jtag_stap_sep_tdo_oen",
    "ext_jtag_smc_cpu_client_tdo",
    "ext_jtag_sep_cpu_client_tdo",
    "sep_dmi_core_enable",
    "jtag_ptap_state",
    "jtag_ptap_inst_decoded",
    *EXT_JTAG_PORTS_ZERO_OUTPUTS,
)


@dataclass(frozen=True)
class DtpExtJtagPortsItem:
    """The inputs and outputs of one sample."""

    inputs: Mapping[str, int]
    outputs: Mapping[str, int | None]
    time_ns: float
