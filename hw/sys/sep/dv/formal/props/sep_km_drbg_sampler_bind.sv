// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_km_drbg_sampler_props to km_drbg_sampler, the formal top.

bind km_drbg_sampler sep_km_drbg_sampler_props u_sep_km_drbg_sampler_props (
  .clk_i       (clk_i),
  .cold_rst_ni (cold_rst_ni),
  .state_q_i   (state_q),
  .state_d_i   (state_d)
);
