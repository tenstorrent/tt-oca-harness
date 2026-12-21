// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_dma_host_props to the secure_dma host bridge of sep_dma_wrap
// (hw/sys/sep/rtl/sep_dma_wrap.sv), the formal top.

bind sep_dma_wrap.u_tlul_to_axi_lite_dma sep_dma_host_props u_sep_dma_host_props (
  .clk_i         (clk_i),
  .rst_ni        (rst_ni),
  .in_aw_w_req_i (state_q == AXI_AW_W_REQ),
  .aw_done_q_i   (aw_done_q),
  .aw_done_d_i   (aw_done_d),
  .w_done_q_i    (w_done_q),
  .w_done_d_i    (w_done_d),
  .aw_valid_i    (axi_lite_req_o.aw_valid),
  .aw_ready_i    (axi_lite_rsp_i.aw_ready),
  .w_valid_i     (axi_lite_req_o.w_valid),
  .w_ready_i     (axi_lite_rsp_i.w_ready)
);
