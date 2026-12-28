// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_dma_bound_props to sep_dma_wrap (hw/sys/sep/rtl/sep_dma_wrap.sv), the formal top.
// The operands are the nets the out-of-bound checks of u_secure_dma read.

bind sep_dma_wrap sep_dma_bound_props u_sep_dma_bound_props (
  .clk_i         (clk_i),
  .rst_ni        (rst_ni),
  .dst_addr_i    (u_secure_dma.reg2hw.dst_addr_lo.q),
  .src_addr_i    (u_secure_dma.reg2hw.src_addr_lo.q),
  .chunk_size_i  (u_secure_dma.reg2hw.chunk_data_size.q),
  .range_base_i  (u_secure_dma.control_q.enabled_memory_range_base),
  .range_limit_i (u_secure_dma.control_q.enabled_memory_range_limit)
);
