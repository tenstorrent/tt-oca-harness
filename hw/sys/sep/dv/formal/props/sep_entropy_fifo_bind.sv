// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_entropy_fifo_props to sep_entropy_fifo, the formal top.

bind sep_entropy_fifo sep_entropy_fifo_props u_sep_entropy_fifo_props (
  .clk_i          (clk_i),
  .rst_ni         (rst_ni),
  .aw_recv_q_i    (aw_recv_q),
  .b_valid_q_i    (b_valid_q),
  .rd_pending_q_i (rd_pending_q),
  .lite_b_ready_i (s_axil_req.b_ready),
  .lite_r_ready_i (s_axil_req.r_ready)
);
