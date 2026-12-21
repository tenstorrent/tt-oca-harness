// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_crypto_edn_adapter_props and the reset model to drbg_axis_edn_adapter, the formal
// top. Every input other than rst_ni is free, including endpoint_cancel_i and clear_i: a free
// input is a superset of what sep_crypto drives.

bind drbg_axis_edn_adapter sep_crypto_edn_adapter_props u_sep_crypto_edn_adapter_props (
  .clk_i     (clk_i),
  .rst_ni    (rst_ni),
  .arb_gnt_i (arb_gnt),
  .ep_live_i (ep_live)
);

bind drbg_axis_edn_adapter sep_entropy_fifo_sby_env u_sep_crypto_edn_adapter_sby_env (
  .clk_i  (clk_i),
  .rst_ni (rst_ni)
);
