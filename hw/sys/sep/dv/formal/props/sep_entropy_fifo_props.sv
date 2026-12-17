// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// AXI-Lite handshake invariants of sep_entropy_fifo (hw/sys/sep/rtl/sep_entropy_fifo.sv) behind
// its axi_to_axi_lite converter, with the full AXI4 input free. Each backs a coverage exclusion
// that names it.
//   ast_efifo_no_aw_during_b     b_valid_q and aw_recv_q are never both 1.
//   ast_efifo_b_ready_needs_b    the lite B ready is 1 only with b_valid_q.
//   ast_efifo_r_ready_needs_r    the lite R ready is 1 only with rd_pending_q.
// Each tw_ twin drops the term its ast_ label rests on and must fail: its counterexample shows
// the signals of the ast_ label move in this model, so the label is not vacuous.
//   tw_efifo_aw_recv             aw_recv_q rises.
//   tw_efifo_b_valid             b_valid_q rises.
//   tw_efifo_b_handshake         the lite B handshake happens.
//   tw_efifo_r_handshake         the lite R handshake happens.

`include "ocah_fv_macros.svh"

module sep_entropy_fifo_props (
  input logic clk_i,
  input logic rst_ni,
  input logic aw_recv_q_i,
  input logic b_valid_q_i,
  input logic rd_pending_q_i,
  input logic lite_b_ready_i,
  input logic lite_r_ready_i
);

`ifdef FORMAL
  // verilog_format: off
  `OCAH_FV_ASSERT(ast_efifo_no_aw_during_b, !(b_valid_q_i && aw_recv_q_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_efifo_b_ready_needs_b, !(lite_b_ready_i && !b_valid_q_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_efifo_r_ready_needs_r, !(lite_r_ready_i && !rd_pending_q_i), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_efifo_aw_recv, !aw_recv_q_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_efifo_b_valid, !b_valid_q_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_efifo_b_handshake, !(lite_b_ready_i && b_valid_q_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_efifo_r_handshake, !(lite_r_ready_i && rd_pending_q_i), clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_entropy_fifo_props
