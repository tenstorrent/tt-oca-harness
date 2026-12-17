// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_dma_fsm_props to sep_dma_wrap (hw/sys/sep/rtl/sep_dma_wrap.sv), the formal top.

bind sep_dma_wrap sep_dma_fsm_props u_sep_dma_fsm_props (
  .clk_i          (clk_i),
  .rst_ni         (rst_ni),
  .ctrl_state_q_i (u_secure_dma.ctrl_state_q),
  .ctrl_state_d_i (u_secure_dma.ctrl_state_d)
);
