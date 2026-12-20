// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_kmac_app_tie_props to the OpenTitan KMAC inside kmac_wrapper, the formal top.
// err_code_qs is the ERR_CODE register value that a frontdoor read returns
// (vendor/lowRISC/opentitan/upstream/hw/ip/kmac/rtl/kmac_reg_top.sv:3240).

bind kmac_wrapper.u_tt_kmac sep_kmac_app_tie_props u_sep_kmac_app_tie_props (
  .clk_i         (clk_i),
  .rst_ni        (rst_ni),
  .err_code_i    (u_reg.err_code_qs[31:24]),
  .app_active_i  (app_active),
  .app_idle_i    (u_app_intf.st == kmac_pkg::StIdle),
  .sw_cmd_none_i (checked_sw_cmd == kmac_pkg::CmdNone)
);
