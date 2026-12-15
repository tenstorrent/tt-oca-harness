// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches dtp_ctn_toggle_props to internal lanes 0 and 1 of every cross_trigger_network instance
// under the formal top, the two lanes the ctn_toggle tasks elaborate in toggle mode. Internal
// signals reach the property module through these port lists only; the RTL carries no
// properties.

bind cross_trigger_network dtp_ctn_toggle_props u_dtp_ctn_toggle_props_lane0 (
  .clk_i          (clk_i),
  .rst_ni         (rst_ni),
  .mode_i         (gen_int_ctp[0].u_int_ctp_core.mode_i),
  .stretch_mult_i (gen_int_ctp[0].u_int_ctp_core.stretch_mult_i),
  .ct_src_i       (gen_int_ctp[0].u_int_ctp_core.ct_src_i),
  .hold_i         (gen_int_ctp[0].u_int_ctp_core.stretched_pulse),
  .hold_count_i   (gen_int_ctp[0].u_int_ctp_core.u_pulse_stretcher.counter_q),
  .toggle_i       (gen_int_ctp[0].u_int_ctp_core.toggle_q),
  .src_req_i      (ctm_src_req_o[0]),
  .dst_req_i      (ctm_dst_req_i[0]),
  .req_in_din_i   (gen_int_ctp[0].u_int_ctp_core.ct_req_in_din_i),
  .req_in_sync_i  (gen_int_ctp[0].u_int_ctp_core.ct_req_in_din_sync_inv),
  .edge_level_i   (gen_int_ctp[0].u_int_ctp_core.u_edge_detector.u_edge_detector.q_sync_q),
  .din_valid_q_i  (gen_int_ctp[0].u_int_ctp_core.din_valid_q),
  .ct_dst_i       (gen_int_ctp[0].u_int_ctp_core.ct_dst_q),
  .dst_ack_i      (ctm_dst_ack_o[0])
);

bind cross_trigger_network dtp_ctn_toggle_props u_dtp_ctn_toggle_props_lane1 (
  .clk_i          (clk_i),
  .rst_ni         (rst_ni),
  .mode_i         (gen_int_ctp[1].u_int_ctp_core.mode_i),
  .stretch_mult_i (gen_int_ctp[1].u_int_ctp_core.stretch_mult_i),
  .ct_src_i       (gen_int_ctp[1].u_int_ctp_core.ct_src_i),
  .hold_i         (gen_int_ctp[1].u_int_ctp_core.stretched_pulse),
  .hold_count_i   (gen_int_ctp[1].u_int_ctp_core.u_pulse_stretcher.counter_q),
  .toggle_i       (gen_int_ctp[1].u_int_ctp_core.toggle_q),
  .src_req_i      (ctm_src_req_o[1]),
  .dst_req_i      (ctm_dst_req_i[1]),
  .req_in_din_i   (gen_int_ctp[1].u_int_ctp_core.ct_req_in_din_i),
  .req_in_sync_i  (gen_int_ctp[1].u_int_ctp_core.ct_req_in_din_sync_inv),
  .edge_level_i   (gen_int_ctp[1].u_int_ctp_core.u_edge_detector.u_edge_detector.q_sync_q),
  .din_valid_q_i  (gen_int_ctp[1].u_int_ctp_core.din_valid_q),
  .ct_dst_i       (gen_int_ctp[1].u_int_ctp_core.ct_dst_q),
  .dst_ack_i      (ctm_dst_ack_o[1])
);
