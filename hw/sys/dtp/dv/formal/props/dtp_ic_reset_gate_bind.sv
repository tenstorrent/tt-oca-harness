// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Sanity check for the IC_RESET override gate PR; not a DV test.
//
// Attaches dtp_ic_reset_gate_props to every jtag_intf_unit instance under the formal top. Internal
// signals reach the property module through this port list only; the RTL carries no properties.

bind jtag_intf_unit dtp_ic_reset_gate_props u_dtp_ic_reset_gate_props (
  .clk_i         (clk_i),
  .pwr_on_rst_ni (pwr_on_rst_ni),
  .lvl_smc_i     (dbg_disable_i.stap_smc),
  .lvl_sep_i     (dbg_disable_i.stap_sep),
  .smc_gate_i    (ic_reset_smc_gate_q_n0_scan),
  .sep_gate_i    (ic_reset_sep_gate_q_n0_scan),
  .ptap_smc_i    (ptap_ic_reset_smc),
  .ptap_sep_i    (ptap_ic_reset_sep),
  .ptap_ext_i    (ptap_ic_reset_ext),
  .smc_i         (ic_reset_smc_o),
  .sep_i         (ic_reset_sep_o),
  .ext_i         (ic_reset_ext_o)
);
