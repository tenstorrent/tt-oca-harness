// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Write pointer of the main entropy_source FIFO at LEVEL 64 (sep_esrc_fifo_level64.sby, top
// sep_esrc_fifo_pop_sby_top). entropy_fifo steps its write pointer only on push_valid, which is 0
// while the FIFO is full (hw/ip/entropy_source/rtl/entropy_fifo.sv:104-119, 137), and LEVEL is the
// prim_fifo_sync_cnt depth, 64 exactly when the FIFO is full
// (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/prim_fifo_sync_cnt.sv:61-72).
// FIFO_STATUS.LEVEL and WPTR are level_o and wptr_o (entropy_source.sv:951-952).
// Concurrent asserts, disabled while rst_ni is low. This module adds no assumption: the reset
// assumption of the top is the one in sep_esrc_fifo_pop_props.
//   ast_esrc_fifo_no_push_at_64  a cycle whose WPTR differs from the WPTR of the cycle before has
//                                a LEVEL other than 64 in the cycle before. Backs the ignore_bins
//                                level_64 of x_churn_level, whose cell is a WPTR change between
//                                two clocks with the LEVEL class of the first clock.
// Each tw_ twin states that one term of the ast_ label never moves and must fail.
//   tw_esrc_fifo_wptr_step       WPTR changes.
//   tw_esrc_fifo_reach_64        LEVEL reaches 64.
//   tw_esrc_fifo_push_at_full    push_i is 1 while the FIFO is full.
//   tw_esrc_fifo_push_from_63    WPTR changes with LEVEL 63 in the cycle before.

`include "ocah_fv_macros.svh"

module sep_esrc_fifo_level64_props (
  input logic       clk_i,
  input logic       rst_ni,
  input logic [6:0] level_i,
  input logic [5:0] wptr_i,
  input logic       push_i,
  input logic       full_i
);

`ifdef FORMAL
  // verilog_format: off
  `OCAH_FV_ASSERT(ast_esrc_fifo_no_push_at_64,
                  `OCAH_FV_IMPLIES($past(rst_ni) && (wptr_i != $past(wptr_i)),
                                   $past(level_i) != 7'd64), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_esrc_fifo_wptr_step, !($past(rst_ni) && (wptr_i != $past(wptr_i))), clk_i,
                  rst_ni)
  `OCAH_FV_ASSERT(tw_esrc_fifo_reach_64, level_i != 7'd64, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_esrc_fifo_push_at_full, !(push_i && full_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_esrc_fifo_push_from_63,
                  !($past(rst_ni) && (wptr_i != $past(wptr_i)) && ($past(level_i) == 7'd63)),
                  clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_esrc_fifo_level64_props
