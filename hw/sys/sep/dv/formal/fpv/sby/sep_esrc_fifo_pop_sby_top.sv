// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_esrc_fifo_pop.sby: the main entropy_source FIFO, entropy_fifo at DEPTH 64
// with clr_i tied to 1'b0, as entropy_source wires it
// (hw/ip/entropy_source/rtl/entropy_source.sv:441-460). push_i, pop_i, wdata_i and
// entropy_churn_enable_i are free in every cycle, a superset of the gated push and pop that
// entropy_source drives (:446-448). The clr_i tie is the RTL literal: a flush moves the read
// pointer without a word, so the claims hold only for the instance that is never flushed.
// The FIFO outputs feed only the props, so the storage array is outside the model.

module sep_esrc_fifo_pop_sby_top (
  input logic        clk_i,
  input logic        rst_ni,
  input logic        push_i,
  input logic        pop_i,
  input logic [31:0] wdata_i,
  input logic        entropy_churn_enable_i
);

  logic [6:0] level;
  logic [5:0] wptr, rptr;

  entropy_fifo #(
    .DEPTH(64)
  ) u_entropy_fifo (
    .clk_i                  (clk_i),
    .rst_ni                 (rst_ni),
    .push_i                 (push_i),
    .pop_i                  (pop_i),
    .clr_i                  (1'b0),
    .wdata_i                (wdata_i),
    .entropy_churn_enable_i (entropy_churn_enable_i),
    .rdata_o                (),
    .level_o                (level),
    .wptr_o                 (wptr),
    .rptr_o                 (rptr),
    .overflow_o             (),
    .underflow_o            (),
    .parity_error_o         (),
    .pointer_error_o        (),
    .security_alert_o       ()
  );

  sep_esrc_fifo_pop_props u_sep_esrc_fifo_pop_props (
    .clk_i   (clk_i),
    .rst_ni  (rst_ni),
    .level_i (level),
    .wptr_i  (wptr),
    .rptr_i  (rptr),
    .pop_i   (pop_i),
    .empty_i (u_entropy_fifo.empty_prim)
  );

endmodule : sep_esrc_fifo_pop_sby_top
