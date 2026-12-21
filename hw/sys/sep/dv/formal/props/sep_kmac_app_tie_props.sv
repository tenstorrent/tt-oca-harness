// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Application-interface tie of the SEP KMAC (sep_kmac_app_tie.sby, top kmac_wrapper).
// kmac_wrapper ties every hardware application interface of the OpenTitan KMAC to 0
// (hw/sys/sep/rtl/kmac_wrapper.sv:213). The kmac_app FSM enters its application states only from
// StIdle on a granted application request (vendor/lowRISC/opentitan/upstream/hw/ip/kmac/rtl/
// kmac_app.sv:541-543), so app_active_o (kmac_app.sv:1366) never rises. ERR_CODE code 0x03
// (ErrSwIssuedCmdInAppActive, kmac_pkg.sv:486) is raised only by a software command while
// app_active_o is 1 (kmac_app.sv:1046-1050); no other KMAC error source reports 0x03.
// Concurrent asserts, disabled while rst_ni is low; the only assumption is rst_ni low in the
// first cycle.
//   ast_kmac_err_code_no_app_cmd  ERR_CODE[31:24] is never 0x03. Backs the ignore_bins
//                                 sw_cmd_in_app_active of cp_kmac_err_code_class, which samples
//                                 ERR_CODE[31:24] of an OKAY ERR_CODE read.
//   ast_kmac_app_inactive         app_active is never 1.
// Each tw_ twin states that one term of the ast_ labels never moves and must fail.
//   tw_kmac_err_code_set          ERR_CODE[31:24] leaves 0x00: the register latches error codes.
//   tw_kmac_sw_cmd                the checked software command to kmac_app is not CmdNone.
//   tw_kmac_app_st_idle           the kmac_app FSM leaves StIdle.

`include "ocah_fv_macros.svh"

module sep_kmac_app_tie_props (
  input logic       clk_i,
  input logic       rst_ni,
  input logic [7:0] err_code_i,
  input logic       app_active_i,
  input logic       app_idle_i,
  input logic       sw_cmd_none_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_kmac_err_code_no_app_cmd, err_code_i != 8'h03, clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_kmac_app_inactive, !app_active_i, clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_kmac_err_code_set, err_code_i == 8'h00, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_kmac_sw_cmd, sw_cmd_none_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_kmac_app_st_idle, app_idle_i, clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_kmac_app_tie_props
