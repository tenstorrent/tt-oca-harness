// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_esrc_ht.sby: entropy_health_test with every input free except enable_i and
// entropy_valid_i, which take entropy_source's own equations from the free health_test_enable and
// the free HEALTH_TEST_CTRL.ENABLE (hw/ip/entropy_source/rtl/entropy_source.sv:388-389,398-426).
// clear_i takes the free health_test_clr. entropy_source has no parameters and instantiates
// entropy_health_test with DATA_WIDTH 32, as here. entropy_source clocks the block with
// health_test_clk, gated by health_test_enable | health_test_clr (:391-396); this top clocks it
// with clk_i. The label checked here is combinational in the enables and holds for every flop
// state, so the clock gate does not change it.

module sep_esrc_ht_sby_top (
  input  logic        clk_i,
  input  logic        rst_ni,
  input  logic [31:0] entropy_stream,
  input  logic        entropy_stream_valid,
  input  logic        health_test_enable,
  input  logic        health_test_clr,
  input  logic [2:0]  ht_ctrl_enable,
  input  logic [7:0]  repetition_limit,
  input  logic [15:0] proportion_limit_1bit,
  input  logic [15:0] proportion_limit_lo,
  input  logic [15:0] markov_prob_01_threshold,
  input  logic [15:0] markov_prob_10_threshold,
  input  logic        window_wrap_pulse,
  output logic [15:0] ctr_repetition,
  output logic [15:0] apt_pattern_count_1bit,
  output logic [15:0] apt_pattern_count_2bit,
  output logic [15:0] count_01,
  output logic [15:0] count_10,
  output logic        apt_hi_fail_pulse,
  output logic        apt_lo_fail_pulse,
  output logic        health_test_cntr_err
);

  logic [7:0] health_status;

  entropy_health_test #(
    .DATA_WIDTH(32)
  ) u_health_test (
    .clk_i                      (clk_i),
    .rst_ni                     (rst_ni),
    .entropy_i                  (entropy_stream),
    .entropy_valid_i            (entropy_stream_valid & health_test_enable),
    .enable_i                   (ht_ctrl_enable & {3{health_test_enable}}),
    .clear_i                    (health_test_clr),
    .repetition_limit_i         (repetition_limit),
    .proportion_limit_1bit_i    (proportion_limit_1bit),
    .proportion_limit_lo_i      (proportion_limit_lo),
    .markov_prob_01_threshold_i (markov_prob_01_threshold),
    .markov_prob_10_threshold_i (markov_prob_10_threshold),
    .window_wrap_pulse_i        (window_wrap_pulse),
    .ctr_repetition_o           (ctr_repetition),
    .apt_pattern_count_1bit_o   (apt_pattern_count_1bit),
    .apt_pattern_count_2bit_o   (apt_pattern_count_2bit),
    .count_01_o                 (count_01),
    .count_10_o                 (count_10),
    .apt_fail_hi_o              (apt_hi_fail_pulse),
    .apt_fail_lo_o              (apt_lo_fail_pulse),
    .status_o                   (health_status),
    .count_err_o                (health_test_cntr_err)
  );

  sep_esrc_ht_props u_sep_esrc_ht_props (
    .ht_enable_i (health_test_enable),
    .ht_status_i (health_status)
  );

endmodule : sep_esrc_ht_sby_top
