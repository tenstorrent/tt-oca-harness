// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Write order of the secure_dma host bridge u_tlul_to_axi_lite_dma inside sep_dma_wrap
// (sep_dma_host.sby). In AXI_AW_W_REQ the bridge drives AW and W together and marks each done at
// its handshake (hw/common/axi/tlul_to_axi_lite.sv:201-223). Downstream, axi_lite_to_axi passes
// the handshakes through (vendor/pulp-platform/axi/upstream/src/axi_lite_to_axi.sv:71-72) to
// axi_dw_upsizer, which raises the slave aw_ready only in a cycle whose w_state_d is W_IDLE and
// the slave w_ready only after it holds that AW and has sent it on (axi_dw_upsizer.sv:621-625,
// 671-694). Each write the bridge sends is one beat, and the upsizer leaves W_IDLE until that beat
// has gone downstream, with w_ready held 0 in the cycle it returns to W_IDLE (:671-675). So the
// bridge never completes W before AW.
//   ast_t2a_w_done_alone  in AXI_AW_W_REQ, w_done_d 1 with aw_done_d 0 never occurs
//                         (tlul_to_axi_lite.sv:221, row "aw_done_d && w_done_d" [0 1]).
//   ast_t2a_w_done_held   in AXI_AW_W_REQ, w_done_q is 0, so w_valid is 1 whenever w_ready is
//                         (tlul_to_axi_lite.sv:216, row "w_valid && w_ready" [0 1]).
// Each tw_ twin must fail: its counterexample shows that the term moves.
//   tw_t2a_aw_first       in AXI_AW_W_REQ, AW completes while W does not.
//   tw_t2a_w_hs           in AXI_AW_W_REQ, a W handshake occurs.
//   tw_t2a_aw_stall       aw_valid 1 with aw_ready 0 occurs: the row of tlul_to_axi_lite.sv:211
//                         [1 0] is reached in this model, where dma_resp_i can return a B before
//                         the W of its write.

`include "ocah_fv_macros.svh"

module sep_dma_host_props (
  input logic clk_i,
  input logic rst_ni,
  input logic in_aw_w_req_i,
  input logic aw_done_q_i,
  input logic aw_done_d_i,
  input logic w_done_q_i,
  input logic w_done_d_i,
  input logic aw_valid_i,
  input logic aw_ready_i,
  input logic w_valid_i,
  input logic w_ready_i
);

`ifdef FORMAL
  // verilog_format: off
  `OCAH_FV_ASSERT(ast_t2a_w_done_alone, !(in_aw_w_req_i && w_done_d_i && !aw_done_d_i),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_t2a_w_done_held, !(in_aw_w_req_i && w_done_q_i), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_t2a_aw_first, !(in_aw_w_req_i && aw_done_d_i && !w_done_d_i),
                  clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_t2a_w_hs, !(in_aw_w_req_i && w_valid_i && w_ready_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_t2a_aw_stall, !(aw_valid_i && !aw_ready_i), clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_dma_host_props
