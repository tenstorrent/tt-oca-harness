// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_pool_edn_adapter_props and the reset model to drbg_axis_edn_adapter, the formal
// top. Every input other than rst_ni is free, including endpoint_cancel_i, which SEP ties to 0
// for this instance: a free input is a superset of the tie.

bind drbg_axis_edn_adapter sep_pool_edn_adapter_props u_sep_pool_edn_adapter_props (
  .clk_i          (clk_i),
  .rst_ni         (rst_ni),
  .clear_i        (clear_i),
  .edn_ack_i      (edn_rsp_o[0].edn_ack),
  .arb_gnt_i      (arb_gnt[0]),
  .ep_live_i      (ep_live[0]),
  .stage_rready_i (stage_rready),
  .ep_push_i      (ep_push[0]),
  .ep_ack_i       (ep_ack[0]),
  .ep_flush_i     (ep_flush[0])
);

bind drbg_axis_edn_adapter sep_entropy_fifo_sby_env u_sep_pool_edn_adapter_sby_env (
  .clk_i  (clk_i),
  .rst_ni (rst_ni)
);
