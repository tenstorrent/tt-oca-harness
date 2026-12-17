// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SMC isolation, FLR and reset-source functional coverage: which of the three
// ISOLATE_REQ terms raised a subsystem's isolation, that one FLR trigger
// starts one sequence, how the sequence's pre-reset wait ended and what it
// recorded, and which timeout source drove the warm reset.
//
// The isolation points compare the composed isolate_req_o against the term
// that should have produced it, so a bit that is simply stuck high cannot
// satisfy them.
//
// One instance in the shared tb_top serves both flows. Every port is a
// smc_tb_signal_list.svh signal or a smc_wrapper boundary port.
//
// DISABLE CONVENTION: powergood, not reset -- the cool/warm reset points
// observe reset assertion itself, which a reset-gated point cannot see.
//
// CONVENTION (see dtp_fcov.sv): every cover-property body and disable-iff
// argument is a single continuous-assign wire; no declaration initializers
// on always_ff-driven variables; declare wires before use.

`include "ocah_fcov_macros.svh"

module smc_iso_fcov (
  input wire clk_smc_i,
  input wire clk_ref_i,
  input wire powergood_i,

  // Isolation request composition.
  input wire [31:0] isolate_req_i,
  input wire [31:0] isolate_req_reg_i,
  input wire [31:0] isolate_req_smcen_reg_i,
  input wire isolate_req_smc_reg_i,

  // FLR edge detect and its pre-reset delay state machine.
  input wire isolate_sequence_trigger_i,
  input wire flr_sync_ref_i,
  input wire flr_posedge_ref_i,
  input wire [1:0] flr_counter_state_i,
  // The hold count on clk_ref_i is not 0; a hold count of 0 prevents the
  // sequence from starting (reset_unit.rdl, ISOLATE_REQ_FLR_RESET_COUNTER_VALUE).
  input wire flr_hold_count_nonzero_i,

  // The acknowledges and the enable mask in the reference domain, the cycle in
  // which the sequence asserts the cool reset, and the recorded cause.
  input wire [31:0] isolate_req_ack_sync_ref_i,
  input wire [31:0] isolate_req_smcen_ref_i,
  input wire flr_counter_expire_i,
  input wire rst_cool_from_flr_ni,
  input wire [1:0] cool_reset_cause_i,

  // Reset sources and the resets they drive.
  input wire rst_cool_ni,
  input wire rst_primary_smc_clk_ni,
  input wire rst_warm_smc_clk_ni,
  input wire sep_wdt_reset_ni,
  input wire wdt_first_timeout_i,
  input wire wdt_second_timeout_i
);

  wire not_powered = (powergood_i !== 1'b1);

  localparam logic [1:0] FlrIdle = 2'b00;
  localparam logic [1:0] FlrCountDown = 2'b01;

  // ------------------------------------------------------------------
  // Software isolation. The point is a bit that ISOLATE_REQ_REG raised and
  // isolate_req_o carries, with at least one other subsystem left alone --
  // that selectivity is what "per subsystem" means.
  // ------------------------------------------------------------------
  wire sw_bits_valid = (^isolate_req_reg_i !== 1'bx) && (^isolate_req_i !== 1'bx);
  wire sw_isolate_per_subsystem_e = sw_bits_valid && (isolate_req_reg_i !== 32'd0)
      && ((isolate_req_i & isolate_req_reg_i) === isolate_req_reg_i)
      && (isolate_req_i !== 32'hFFFF_FFFF);
  `OCAH_FCOV_COVER(c_sw_isolate_per_subsystem, sw_isolate_per_subsystem_e, clk_smc_i, not_powered)

  // ------------------------------------------------------------------
  // FLR-sourced isolation. The sticky FLR flag gates the SMCEN mask, so an
  // enabled bit must appear in isolate_req_o and a disabled one must not.
  // ------------------------------------------------------------------
  wire flr_sticky = (isolate_req_smc_reg_i === 1'b1);
  wire [31:0] flr_enabled_bits = isolate_req_smcen_reg_i;
  wire [31:0] flr_disabled_bits = ~isolate_req_smcen_reg_i & ~isolate_req_reg_i;
  wire flr_iso_enabled_e = flr_sticky && (flr_enabled_bits !== 32'd0)
      && ((isolate_req_i & flr_enabled_bits) === flr_enabled_bits);
  wire flr_iso_disabled_e = flr_sticky && (flr_disabled_bits !== 32'd0)
      && ((isolate_req_i & flr_disabled_bits) === 32'd0);
  `OCAH_FCOV_COVER(c_flr_isolate_enabled, flr_iso_enabled_e, clk_smc_i, not_powered)
  `OCAH_FCOV_COVER(c_flr_isolate_disabled, flr_iso_disabled_e, clk_smc_i, not_powered)

  // ------------------------------------------------------------------
  // One sequence per rising edge. The start point is the edge pulse taken
  // in the idle state; the hold point is the trigger still asserted with no
  // further pulse, which is the half that shows a level cannot re-trigger.
  // ------------------------------------------------------------------
  logic flr_started_q;
  always_ff @(posedge clk_ref_i) begin
    if (not_powered) flr_started_q <= 1'b0;
    else if (flr_posedge_ref_i === 1'b1) flr_started_q <= 1'b1;
    else if (flr_sync_ref_i === 1'b0) flr_started_q <= 1'b0;
  end

  wire single_sequence_e = (flr_posedge_ref_i === 1'b1) && (flr_counter_state_i === FlrIdle);
  wire no_sequence_on_hold_e = flr_started_q && (flr_sync_ref_i === 1'b1)
      && (flr_posedge_ref_i === 1'b0);
  `OCAH_FCOV_COVER(c_single_sequence_per_rising_edge, single_sequence_e, clk_ref_i, not_powered)
  `OCAH_FCOV_COVER(c_no_sequence_on_level_hold, no_sequence_on_hold_e, clk_ref_i, not_powered)

  // ------------------------------------------------------------------
  // How the pre-reset wait ended (clk_rst.adoc, Isolation Sequence and Cool
  // Reset): on the acknowledges of every enabled subsystem, or on the
  // timeout. The exit points are taken in the cycle the sequence asserts the
  // cool reset; the carried point is every enabled acknowledge already high
  // at a trigger edge that starts a sequence (the sequencer idle, its cool
  // reset released and the hold count not 0, so an edge inside the hold or
  // with a hold count of 0 does not count), and the
  // dropped point an enabled acknowledge that falls while the wait is
  // counting.
  // ------------------------------------------------------------------
  wire ack_bits_valid = (^isolate_req_ack_sync_ref_i !== 1'bx)
      && (^isolate_req_smcen_ref_i !== 1'bx);
  wire [31:0] seq_missing_lanes = isolate_req_smcen_ref_i & ~isolate_req_ack_sync_ref_i;
  wire seq_smcen_nonzero = (isolate_req_smcen_ref_i !== 32'd0);
  wire seq_acks_done = ack_bits_valid && seq_smcen_nonzero && (seq_missing_lanes === 32'd0);
  wire seq_assert = (flr_counter_expire_i === 1'b1) && ack_bits_valid;
  wire seq_exit_on_ack_e = seq_assert && seq_acks_done;
  wire seq_exit_on_timeout_e = seq_assert && !seq_acks_done;
  wire ack_high_at_trigger_e = (flr_posedge_ref_i === 1'b1)
      && (flr_counter_state_i === FlrIdle) && (rst_cool_from_flr_ni === 1'b1)
      && (flr_hold_count_nonzero_i === 1'b1) && seq_acks_done;
  `OCAH_FCOV_COVER(c_seq_exit_on_ack, seq_exit_on_ack_e, clk_ref_i, not_powered)
  `OCAH_FCOV_COVER(c_seq_exit_on_timeout, seq_exit_on_timeout_e, clk_ref_i, not_powered)
  `OCAH_FCOV_COVER(c_ack_high_at_trigger_edge, ack_high_at_trigger_e, clk_ref_i, not_powered)

  logic [31:0] ack_sync_q;
  logic ack_sync_q_valid;
  always_ff @(posedge clk_ref_i) begin
    if (not_powered) begin
      ack_sync_q <= 32'd0;
      ack_sync_q_valid <= 1'b0;
    end else begin
      ack_sync_q <= isolate_req_ack_sync_ref_i;
      ack_sync_q_valid <= ack_bits_valid;
    end
  end

  wire [31:0] ack_fell_lanes = ack_sync_q & ~isolate_req_ack_sync_ref_i
      & isolate_req_smcen_ref_i;
  wire ack_dropped_mid_wait_e = (flr_counter_state_i === FlrCountDown) && ack_bits_valid
      && ack_sync_q_valid && (ack_fell_lanes !== 32'd0);
  `OCAH_FCOV_COVER(c_ack_dropped_mid_wait, ack_dropped_mid_wait_e, clk_ref_i, not_powered)

  // ------------------------------------------------------------------
  // Warm reset by source. Each point is the warm reset asserted with one
  // timeout source up and the other down, so the two sources stay separable.
  // ------------------------------------------------------------------
  wire warm_asserted = (rst_warm_smc_clk_ni === 1'b0);
  wire internal_wdt = (wdt_first_timeout_i === 1'b1) || (wdt_second_timeout_i === 1'b1);
  wire external_wdt = (sep_wdt_reset_ni === 1'b0);
  wire warm_from_internal_e = warm_asserted && internal_wdt && !external_wdt;
  wire warm_from_external_e = warm_asserted && external_wdt && !internal_wdt;
  `OCAH_FCOV_COVER(c_warm_from_internal_wdt, warm_from_internal_e, clk_smc_i, not_powered)
  `OCAH_FCOV_COVER(c_warm_from_external_wdt, warm_from_external_e, clk_smc_i, not_powered)

  // ------------------------------------------------------------------
  // Pin-initiated cool reset. The FLR path drives the same cool reset, so
  // the point requires the FLR trigger to be down: what is left is the pin.
  // ------------------------------------------------------------------
  wire cool_from_pin_e = (rst_cool_ni === 1'b0) && (isolate_sequence_trigger_i === 1'b0)
      && (rst_primary_smc_clk_ni === 1'b0);
  `OCAH_FCOV_COVER(c_cool_reset_from_gpio_pin_61, cool_from_pin_e, clk_smc_i, not_powered)

  // ------------------------------------------------------------------
  // Covergroup: which isolation terms were live at once, which the flat
  // point list cannot cross.
  // ------------------------------------------------------------------
  covergroup cg_isolate_terms with function sample (
      logic sw_term, logic flr_term, logic any_isolated
  );
    option.per_instance = 1;
    cp_sw: coverpoint sw_term {bins clear = {1'b0}; bins set = {1'b1};}
    cp_flr: coverpoint flr_term {bins clear = {1'b0}; bins set = {1'b1};}
    cp_any: coverpoint any_isolated {bins none = {1'b0}; bins some = {1'b1};}
    // {sw_term, flr_term, any_isolated}: each subsystem's isolation is the OR
    // of the software, pin and FLR terms (clk_rst.adoc, Isolation Control
    // Architecture), so a software request with nothing isolated is not a
    // state the composition can hold.
    cp_terms: coverpoint {
      sw_term, flr_term, any_isolated
    } {
      bins clear_clear_none = {3'b000};
      bins clear_clear_some = {3'b001};
      bins clear_set_none = {3'b010};
      bins clear_set_some = {3'b011};
      bins set_clear_some = {3'b101};
      bins set_set_some = {3'b111};
    }
  endgroup

  cg_isolate_terms u_cg_isolate_terms = new();

  // ------------------------------------------------------------------
  // Covergroup: the exit of each sequence against the enable mask, and the
  // enabled lanes still missing when it asserted the cool reset.
  // ------------------------------------------------------------------
  covergroup cg_seq_exit with function sample (logic [1:0] exit_smcen, logic [1:0] missing);
    option.per_instance = 1;
    // The vector is {exit on the acknowledges, enable mask nonzero}. The wait
    // ends on the acknowledges only when a subsystem is enabled (clk_rst.adoc,
    // Isolation Sequence and Cool Reset: with no subsystem enabled the delay
    // is the full count), so an acknowledge exit with a zero mask is not a
    // state the sequence can reach.
    cp_exit_smcen: coverpoint exit_smcen {
      bins timeout_zero = {2'b00};
      bins timeout_nonzero = {2'b01};
      bins ack_nonzero = {2'b11};
      ignore_bins ack_needs_enable = {2'b10};
    }
    // Enabled lanes with no acknowledge at the assertion: none, exactly one,
    // more than one but not all of them, and every enabled lane (two or more).
    cp_missing: coverpoint missing {
      bins none = {2'd0}; bins one = {2'd1}; bins several = {2'd2}; bins all_enabled = {2'd3};
    }
  endgroup

  cg_seq_exit u_cg_seq_exit = new();

  wire [5:0] seq_missing_count = 6'($countones(seq_missing_lanes));
  wire [5:0] seq_enabled_count = 6'($countones(isolate_req_smcen_ref_i));
  wire [1:0] seq_missing_class = (seq_missing_count == 6'd0) ? 2'd0
      : (seq_missing_count == 6'd1) ? 2'd1
      : (seq_missing_count == seq_enabled_count) ? 2'd3 : 2'd2;

  always_ff @(posedge clk_ref_i) begin
    if (!not_powered && seq_assert) begin
      u_cg_seq_exit.sample({seq_acks_done, seq_smcen_nonzero}, seq_missing_class);
    end
  end

  // ------------------------------------------------------------------
  // Covergroup: each value ISOLATE_REQ_VIS.cool_reset_cause can report
  // (reset_unit.rdl): none, the pin, the sequence on its acknowledges and
  // the sequence on its timeout.
  // ------------------------------------------------------------------
  covergroup cg_cool_reset_cause with function sample (logic [1:0] cause);
    option.per_instance = 1;
    cp_cause: coverpoint cause {
      bins none = {2'd0}; bins pin = {2'd1}; bins seq_ack = {2'd2}; bins seq_timeout = {2'd3};
    }
  endgroup

  cg_cool_reset_cause u_cg_cool_reset_cause = new();

  always_ff @(posedge clk_smc_i) begin
    if (!not_powered && (^cool_reset_cause_i !== 1'bx)) begin
      u_cg_cool_reset_cause.sample(cool_reset_cause_i);
    end
  end

  always_ff @(posedge clk_smc_i) begin
    if (!not_powered) begin
      u_cg_isolate_terms.sample(isolate_req_reg_i != 32'd0, isolate_req_smc_reg_i,
                                isolate_req_i != 32'd0);
    end
  end

endmodule : smc_iso_fcov
