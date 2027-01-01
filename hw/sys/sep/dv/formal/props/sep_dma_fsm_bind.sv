// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_dma_fsm_props to sep_dma_wrap (hw/sys/sep/rtl/sep_dma_wrap.sv), the formal top.

bind sep_dma_wrap sep_dma_fsm_props u_sep_dma_fsm_props (
  .clk_i          (clk_i),
  .rst_ni         (rst_ni),
  .ctrl_state_q_i (u_secure_dma.ctrl_state_q),
  .ctrl_state_d_i (u_secure_dma.ctrl_state_d),
  .abort_en_i     (u_secure_dma.cfg_abort_en),
  .clear_go_i     (u_secure_dma.clear_go),
  .chunk_done_i   (u_secure_dma.chunk_done),
  .busy_i         (u_secure_dma.reg2hw.status.busy.q),
  .reg2hw_i       (u_secure_dma.reg2hw),
  .control_q_i    (u_secure_dma.control_q),
  .src_addr_d_i   (u_secure_dma.src_addr_d),
  .dst_addr_d_i   (u_secure_dma.dst_addr_d),
  .xfer_byte_q_i  (u_secure_dma.transfer_byte_q),
  .chunk_byte_q_i (u_secure_dma.chunk_byte_q),
  .next_error_i   (u_secure_dma.next_error)
);
