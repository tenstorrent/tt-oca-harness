// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Read-pointer and level invariants of the main entropy_source FIFO (sep_esrc_fifo_pop.sby, top
// sep_esrc_fifo_pop_sby_top). entropy_fifo steps its read pointer only on pop_valid, which is 0
// while the FIFO is empty (hw/ip/entropy_source/rtl/entropy_fifo.sv:104-119, 138), and LEVEL is
// the prim_fifo_sync_cnt depth, 0 exactly when the FIFO is empty
// (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/prim_fifo_sync_cnt.sv:61-70).
// FIFO_STATUS.LEVEL, WPTR and RPTR are level_o, wptr_o and rptr_o (entropy_source.sv:951-953).
// Concurrent asserts, disabled while rst_ni is low; the only assumption is rst_ni low in the
// first cycle.
//   ast_esrc_fifo_pop_needs_word         a cycle whose RPTR differs from the RPTR of the cycle
//                                        before has a LEVEL other than 0 in the cycle before.
//                                        Backs the ignore_bins pop_level_0 and push_pop_level_0
//                                        of x_fifo_op_level, whose cell is an RPTR change between
//                                        two clocks with the LEVEL class of the first clock.
//   ast_esrc_fifo_level_rise_needs_push  LEVEL rises only in a cycle whose WPTR differs from the
//                                        WPTR of the cycle before.
// Each tw_ twin states that one term of the ast_ labels never moves and must fail.
//   tw_esrc_fifo_rptr_step               RPTR changes.
//   tw_esrc_fifo_pop_from_one            RPTR changes with LEVEL 1 in the cycle before.
//   tw_esrc_fifo_pop_at_empty            pop_i is 1 while the FIFO is empty.
//   tw_esrc_fifo_level_rise              LEVEL rises.

`include "ocah_fv_macros.svh"

module sep_esrc_fifo_pop_props (
  input logic       clk_i,
  input logic       rst_ni,
  input logic [6:0] level_i,
  input logic [5:0] wptr_i,
  input logic [5:0] rptr_i,
  input logic       pop_i,
  input logic       empty_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_esrc_fifo_pop_needs_word,
                  `OCAH_FV_IMPLIES($past(rst_ni) && (rptr_i != $past(rptr_i)),
                                   $past(level_i) != 7'd0), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_esrc_fifo_level_rise_needs_push,
                  `OCAH_FV_IMPLIES($past(rst_ni) && (level_i > $past(level_i)),
                                   wptr_i != $past(wptr_i)), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_esrc_fifo_rptr_step, !($past(rst_ni) && (rptr_i != $past(rptr_i))), clk_i,
                  rst_ni)
  `OCAH_FV_ASSERT(tw_esrc_fifo_pop_from_one,
                  !($past(rst_ni) && (rptr_i != $past(rptr_i)) && ($past(level_i) == 7'd1)),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_esrc_fifo_pop_at_empty, !(pop_i && empty_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_esrc_fifo_level_rise, !($past(rst_ni) && (level_i > $past(level_i))), clk_i,
                  rst_ni)
  // verilog_format: on
`endif

endmodule : sep_esrc_fifo_pop_props
