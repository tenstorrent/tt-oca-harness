// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal properties for one internal cross-trigger lane in toggle mode: the accept and the hold
// on the transmit side, the toggle register and the level the lane drives, and the edge detect
// and first-level mask on the receive side. Attached to cross_trigger_network by
// dtp_ctn_toggle_bind.sv, once per toggle lane of the ctn_toggle tasks, which elaborate the
// network with those lanes in toggle mode. Every property body is a boolean over current and
// one-cycle-past values and the helper flops below (hw/common/dv/docs/formal-property-style.adoc).
//
// A ct_src pulse is accepted only while no hold is active; an accepted pulse flips the toggle
// register and starts a hold that counts down from stretch_mult, and a pulse during the hold
// changes nothing. The lane drives the toggle register's level one clock later, through the
// registered pad output. On receive, ct_dst pulses one clock after each change of the
// synchronized input level once the input is valid, two clocks after the input enable rises,
// so the level the input holds through reset gives none.

`include "ocah_fv_macros.svh"

module dtp_ctn_toggle_props
  import cross_trigger_port_pkg::*;
(
  input logic        clk_i,
  input logic        rst_ni,
  input ctp_mode_e   mode_i,          // u_int_ctp_core.mode_i
  input logic [15:0] stretch_mult_i,  // u_int_ctp_core.stretch_mult_i
  // Transmit
  input logic        ct_src_i,        // u_int_ctp_core.ct_src_i
  input logic        hold_i,          // u_int_ctp_core.stretched_pulse
  input logic [15:0] hold_count_i,    // u_int_ctp_core.u_pulse_stretcher.counter_q
  input logic        toggle_i,        // u_int_ctp_core.toggle_q
  input logic        src_req_i,       // ctm_src_req_o of the lane
  // Receive
  input logic        dst_req_i,       // ctm_dst_req_i of the lane
  input logic        req_in_din_i,    // u_int_ctp_core.ct_req_in_din_i
  input logic        req_in_sync_i,   // u_int_ctp_core.ct_req_in_din_sync_inv
  input logic        edge_level_i,    // u_int_ctp_core.u_edge_detector.u_edge_detector.q_sync_q
  input logic [1:0]  din_valid_q_i,   // u_int_ctp_core.din_valid_q
  input logic        ct_dst_i,        // u_int_ctp_core.ct_dst_q
  input logic        dst_ack_i        // ctm_dst_ack_o of the lane
);

  wire accept = ct_src_i && !hold_i;

  // The lane's input level in the last reset cycle, and whether the input has left that level
  // since the reset released.
  logic reset_level_q, left_reset_level_q;
  always @(posedge clk_i) begin
    if (!rst_ni) begin
      reset_level_q      <= dst_req_i;
      left_reset_level_q <= 1'b0;
    end else if (dst_req_i != reset_level_q) begin
      left_reset_level_q <= 1'b1;
    end
  end

  // verilog_format: off
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // ---- Transmit ------------------------------------------------------------------------------
  `OCAH_FV_ASSERT(ast_toggle_lane_mode, mode_i == MODE_TOGGLE, clk_i, rst_ni)
  // The toggle register flips on an accepted pulse alone; a pulse during the hold is discarded.
  `OCAH_FV_ASSERT(ast_toggle_accept_outside_hold,
                  `OCAH_FV_IMPLIES($past(rst_ni),
                                   toggle_i == ($past(toggle_i) ^ $past(accept))),
                  clk_i, rst_ni)
  // An accepted pulse starts the hold at stretch_mult; the hold counts down to zero whatever
  // ct_src does, so it stays active for stretch_mult + 1 clocks after the accept.
  `OCAH_FV_ASSERT(ast_toggle_hold,
                  `OCAH_FV_IMPLIES($past(rst_ni) && $past(accept),
                                   hold_i && hold_count_i == $past(stretch_mult_i)) &&
                  `OCAH_FV_IMPLIES($past(rst_ni) && $past(hold_i) && $past(hold_count_i) != '0,
                                   hold_i && hold_count_i == $past(hold_count_i) - 16'd1) &&
                  `OCAH_FV_IMPLIES($past(rst_ni) && $past(hold_i) && $past(hold_count_i) == '0,
                                   !hold_i) &&
                  `OCAH_FV_IMPLIES($past(rst_ni) && !$past(hold_i) && !$past(ct_src_i),
                                   !hold_i),
                  clk_i, rst_ni)
  // The lane carries the toggle level, one level change per accepted pulse, and the network
  // passes its input straight to the port core and leaves the acknowledge low.
  `OCAH_FV_ASSERT(ast_toggle_lane_wiring,
                  `OCAH_FV_IMPLIES($past(rst_ni), src_req_i == $past(toggle_i)) &&
                  req_in_din_i == dst_req_i && !dst_ack_i,
                  clk_i, rst_ni)

  // ---- Receive -------------------------------------------------------------------------------
  // The edge detector holds the last synchronized level, and ct_dst pulses once for each change
  // of it in either direction while the input is valid.
  `OCAH_FV_ASSERT(ast_toggle_rx_one_dst_per_edge,
                  `OCAH_FV_IMPLIES($past(rst_ni),
                                   edge_level_i == $past(req_in_sync_i) &&
                                   ct_dst_i == ($past(din_valid_q_i[1]) &&
                                                $past(req_in_sync_i) != $past(edge_level_i))),
                  clk_i, rst_ni)
  // The level the input holds through reset is the reference: until the input leaves it, the lane
  // delivers no trigger.
  `OCAH_FV_ASSERT(ast_toggle_first_level_masked,
                  `OCAH_FV_IMPLIES(!left_reset_level_q, !ct_dst_i),
                  clk_i, rst_ni)

  // ---- Covers --------------------------------------------------------------------------------
  `OCAH_FV_COVER(cov_toggle_discard_last_hold_cycle,
                 ct_src_i && hold_i && hold_count_i == '0, clk_i, rst_ni)
  `OCAH_FV_COVER(cov_toggle_accept_after_hold,
                 accept && $past(rst_ni) && $past(hold_i), clk_i, rst_ni)
  `OCAH_FV_COVER(cov_toggle_level_falls,
                 $past(rst_ni) && src_req_i == 1'b0 && $past(src_req_i), clk_i, rst_ni)
  `OCAH_FV_COVER(cov_toggle_rx_rise, ct_dst_i && edge_level_i, clk_i, rst_ni)
  `OCAH_FV_COVER(cov_toggle_rx_fall, ct_dst_i && !edge_level_i, clk_i, rst_ni)
  `OCAH_FV_COVER(cov_toggle_reset_level_high_held,
                 reset_level_q && !left_reset_level_q && din_valid_q_i[1], clk_i, rst_ni)
  // verilog_format: on

endmodule : dtp_ctn_toggle_props
