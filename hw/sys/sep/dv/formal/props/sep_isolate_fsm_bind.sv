// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_isolate_fsm_props to every sep_isolate_rst_seq instance.

bind sep_isolate_rst_seq sep_isolate_fsm_props u_sep_isolate_fsm_props (
  .clk_i   (clk_i),
  .rst_ni  (rst_ni),
  .legal_i (state_q inside {ST_RESET, ST_DRAIN, ST_RUN}),
  .reach_i (state_q == ST_DRAIN)
);
