// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_esrc_fifo_level64_props to sep_esrc_fifo_pop_sby_top
// (../fpv/sby/sep_esrc_fifo_pop_sby_top.sv), the formal top: entropy_fifo at DEPTH 64 with
// clr_i tied to 1'b0, as entropy_source instantiates it.

bind sep_esrc_fifo_pop_sby_top sep_esrc_fifo_level64_props u_sep_esrc_fifo_level64_props (
  .clk_i   (clk_i),
  .rst_ni  (rst_ni),
  .level_i (level),
  .wptr_i  (wptr),
  .push_i  (push_i),
  .full_i  (u_entropy_fifo.full_prim)
);
