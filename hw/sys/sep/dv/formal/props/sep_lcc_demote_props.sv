// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// DEMOTE output pairs and CSRNG debug enable of sep_lifecycle_ctrl (sep_lcc_demote.sby, top
// sep_lifecycle_ctrl).
// DEMOTE_n.demote is sw = rw, onwrite = woset, hw = r, reset 0
// (hw/sys/sep/regs/blocks/sep_lifecycle_ctrl/sep_lifecycle_ctrl.rdl:22-30), and
// lcc_demote_state_n_o is its combinational differential encoding {~demote, demote}
// (hw/sys/sep/rtl/sep_lifecycle_ctrl.sv:74-92; hw/common/ocah_prim/rtl/prim_diff_encode_multi.sv,
// OUTPUT_FLOP 0), so the pair is 2'b10 from reset until the register is set.
// Concurrent asserts, disabled while rst_ni is low; the only assumption is rst_ni low in the
// first cycle.
//   ast_lcc_demote_1_sticky         once lcc_demote_state_1_o differs from 2'b10 it holds its
//                                   value until rst_ni is low.
//   ast_lcc_demote_2_sticky         the same for lcc_demote_state_2_o.
//   ast_lcc_demote_1_release_clear  lcc_demote_state_1_o is 2'b10 in the first cycle after reset.
//   ast_lcc_demote_2_release_clear  the same for lcc_demote_state_2_o.
//   ast_lcc_csrng_dbg_en_case3      lc_hw_debug_en_o is On when sip_debug, chiplet_dbg and
//                                   sep_debug of feat_ctrl_o are all 1 (Case 3 of 'Debug and Test
//                                   Port Path Gating', hw/sys/sep/doc/lifecycle_controller.adoc)
//                                   and Off otherwise. Both outputs leave from flops on clk_i.
//   ast_lcc_csrng_dbg_en_release    lc_hw_debug_en_o is Off in the first cycle after reset.
// The demote labels together back the ignore_bins to_undemoted of x_otp_invariant: a cell there
// needs both pairs equal to the pairs held in the last reset after one of them differed, with no
// reset in between.
// Each tw_ twin states that one term of the ast_ labels never moves and must fail.
//   tw_lcc_demote_1_set             lcc_demote_state_1_o leaves 2'b10.
//   tw_lcc_demote_2_set             lcc_demote_state_2_o leaves 2'b10.
//   tw_lcc_demote_1_clear_wr        DEMOTE_1 is written with demote 0 while its pair differs from
//                                   2'b10.
//   tw_lcc_demote_2_clear_wr        the same for DEMOTE_2.
//   tw_lcc_csrng_dbg_en_on          lc_hw_debug_en_o leaves Off.
//   tw_lcc_csrng_dbg_en_case2       Case 2 (sip_debug and chiplet_dbg) is open while Case 3 is
//                                   closed.

`include "ocah_fv_macros.svh"

module sep_lcc_demote_props (
  input logic       clk_i,
  input logic       rst_ni,
  input logic [1:0] pair_1_i,
  input logic [1:0] pair_2_i,
  input logic       wr_1_clear_i,
  input logic       wr_2_clear_i,
  input logic [3:0] csrng_dbg_en_i,
  input logic       sip_debug_i,
  input logic       chiplet_dbg_i,
  input logic       sep_debug_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  localparam logic [1:0] PairClear = 2'b10;
  localparam logic [3:0] DbgEnOn = 4'(lc_ctrl_pkg::On);
  localparam logic [3:0] DbgEnOff = 4'(lc_ctrl_pkg::Off);

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_lcc_demote_1_sticky,
                  `OCAH_FV_IMPLIES($past(rst_ni) && ($past(pair_1_i) != PairClear),
                                   `OCAH_FV_STABLE(pair_1_i)), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_lcc_demote_2_sticky,
                  `OCAH_FV_IMPLIES($past(rst_ni) && ($past(pair_2_i) != PairClear),
                                   `OCAH_FV_STABLE(pair_2_i)), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_lcc_demote_1_release_clear,
                  `OCAH_FV_IMPLIES(!$past(rst_ni), pair_1_i == PairClear), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_lcc_demote_2_release_clear,
                  `OCAH_FV_IMPLIES(!$past(rst_ni), pair_2_i == PairClear), clk_i, rst_ni)

  `OCAH_FV_ASSERT(ast_lcc_csrng_dbg_en_case3,
                  csrng_dbg_en_i == ((sip_debug_i && chiplet_dbg_i && sep_debug_i) ? DbgEnOn
                                                                                   : DbgEnOff),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_lcc_csrng_dbg_en_release,
                  `OCAH_FV_IMPLIES(!$past(rst_ni), csrng_dbg_en_i == DbgEnOff), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_lcc_demote_1_set, pair_1_i == PairClear, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_lcc_demote_2_set, pair_2_i == PairClear, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_lcc_demote_1_clear_wr, !(wr_1_clear_i && (pair_1_i != PairClear)), clk_i,
                  rst_ni)
  `OCAH_FV_ASSERT(tw_lcc_demote_2_clear_wr, !(wr_2_clear_i && (pair_2_i != PairClear)), clk_i,
                  rst_ni)
  `OCAH_FV_ASSERT(tw_lcc_csrng_dbg_en_on, csrng_dbg_en_i == DbgEnOff, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_lcc_csrng_dbg_en_case2, !(sip_debug_i && chiplet_dbg_i && !sep_debug_i),
                  clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_lcc_demote_props
