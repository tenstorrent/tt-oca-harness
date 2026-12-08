// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Sanity check for the IC_RESET override gate PR; not a DV test.
//
// Formal properties of the IC_RESET override gate of jtag_intf_unit. Attached to jtag_intf_unit
// by dtp_ic_reset_gate_bind.sv and checked under dtp_ic_reset_gate_sby_top, which sets each gate
// parameter on. The expected SMC gate mask and the slice types come from
// dtp_ic_reset_gate_sby_pkg, not from the RTL parameters.
//
// The task file sets multiclock on, so each solver step is a time point. Each property is an
// immediate assertion in each step, so a property that holds in a step holds with no clk_i edge
// and no TCK edge. The task file reads no environment module: clk_i, TCK, TMS, TDI, TRST,
// pwr_on_rst_ni, the system reset and each dbg_disable_i bit are free in each step, and each
// design flop starts at any value. The step helpers of dtp_ic_reset_gate_sby_helpers.v give the
// values of the previous step.
//
// "Closed" means that the raw level of a gate is 1 or that pwr_on_rst_ni is 0. The gate of the
// SMC and external slices uses dbg_disable_i.stap_smc; the gate of the SEP slice uses
// dbg_disable_i.stap_sep.

`include "ocah_fv_macros.svh"

module dtp_ic_reset_gate_props
  import dtp_ic_reset_gate_sby_pkg::*;
(
  input logic clk_i,          // clk_i
  input logic pwr_on_rst_ni,  // pwr_on_rst_ni
  input logic lvl_smc_i,      // dbg_disable_i.stap_smc, the raw level
  input logic lvl_sep_i,      // dbg_disable_i.stap_sep, the raw level
  input logic smc_gate_i,     // ic_reset_smc_gate_q_n0_scan
  input logic sep_gate_i,     // ic_reset_sep_gate_q_n0_scan
  input smc_t ptap_smc_i,     // ptap_ic_reset_smc, the TDR value
  input sep_t ptap_sep_i,     // ptap_ic_reset_sep, the TDR value
  input ext_t ptap_ext_i,     // ptap_ic_reset_ext, the TDR value
  input smc_t smc_i,          // ic_reset_smc_o
  input sep_t sep_i,          // ic_reset_sep_o
  input ext_t ext_i           // ic_reset_ext_o
);

  // verilog_format: off
`ifdef FORMAL
  logic init;
  logic past_clk, past_smc_gate, past_sep_gate, past_lvl_smc, past_lvl_sep;

  dtp_ic_reset_gate_sby_initstate u_init (.o(init));
  dtp_ic_reset_gate_sby_past u_past_clk      (.d(clk_i),      .q(past_clk));
  dtp_ic_reset_gate_sby_past u_past_smc_gate (.d(smc_gate_i), .q(past_smc_gate));
  dtp_ic_reset_gate_sby_past u_past_sep_gate (.d(sep_gate_i), .q(past_sep_gate));
  dtp_ic_reset_gate_sby_past u_past_lvl_smc  (.d(lvl_smc_i),  .q(past_lvl_smc));
  dtp_ic_reset_gate_sby_past u_past_lvl_sep  (.d(lvl_sep_i),  .q(past_lvl_sep));

  logic smc_closed, sep_closed, smc_open_step, sep_open_step, clk_rise;
  assign smc_closed    = lvl_smc_i | ~pwr_on_rst_ni;
  assign sep_closed    = lvl_sep_i | ~pwr_on_rst_ni;
  assign smc_open_step = ~init & past_smc_gate & ~smc_gate_i;
  assign sep_open_step = ~init & past_sep_gate & ~sep_gate_i;
  assign clk_rise      = ~past_clk & clk_i;

  always_comb begin
    // The gate flops are present: a closed gate sets its flop in the same step.
    `OCAH_FV_ASSERT_I(ast_icrg_smc_gate_set, `OCAH_FV_IMPLIES(smc_closed, smc_gate_i))
    `OCAH_FV_ASSERT_I(ast_icrg_sep_gate_set, `OCAH_FV_IMPLIES(sep_closed, sep_gate_i))

    // F1: while the SMC gate flop is 1, the masked SMC .ovrd bits and the external .ovrd bits
    // are 0.
    `OCAH_FV_ASSERT_I(ast_icrg_f1_smc_masked,
                      `OCAH_FV_IMPLIES(smc_gate_i, (smc_i.ovrd & SmcGateMask) == '0))
    `OCAH_FV_ASSERT_I(ast_icrg_f1_ext_masked, `OCAH_FV_IMPLIES(smc_gate_i, ext_i.ovrd == '0))

    // F2: while the SEP gate flop is 1, each SEP .ovrd bit is 0.
    `OCAH_FV_ASSERT_I(ast_icrg_f2_sep_masked, `OCAH_FV_IMPLIES(sep_gate_i, sep_i.ovrd == '0))

    // F3: in each step in which a gate is closed, its gated .ovrd outputs are 0 in that step.
    `OCAH_FV_ASSERT_I(ast_icrg_f3_smc_closed,
                      `OCAH_FV_IMPLIES(smc_closed, (smc_i.ovrd & SmcGateMask) == '0))
    `OCAH_FV_ASSERT_I(ast_icrg_f3_ext_closed, `OCAH_FV_IMPLIES(smc_closed, ext_i.ovrd == '0))
    `OCAH_FV_ASSERT_I(ast_icrg_f3_sep_closed, `OCAH_FV_IMPLIES(sep_closed, sep_i.ovrd == '0))

    // F4: the SMC .ovrd bits outside the mask (cold, cool, warm) are the TDR value at all times.
    `OCAH_FV_ASSERT_I(ast_icrg_f4_smc_chip_open,
                      (smc_i.ovrd & ~SmcGateMask) == (ptap_smc_i.ovrd & ~SmcGateMask))

    // F5: the .val bits of each slice are the TDR value at all times.
    `OCAH_FV_ASSERT_I(ast_icrg_f5_smc_val, smc_i.val == ptap_smc_i.val)
    `OCAH_FV_ASSERT_I(ast_icrg_f5_sep_val, sep_i.val == ptap_sep_i.val)
    `OCAH_FV_ASSERT_I(ast_icrg_f5_ext_val, ext_i.val == ptap_ext_i.val)

    // F6: a gate opens (its flop goes from 1 to 0) only in a step with a clk_i rising edge, and
    // only when its raw level was 0 before that edge.
    `OCAH_FV_ASSERT_I(ast_icrg_f6_smc_open_edge, `OCAH_FV_IMPLIES(smc_open_step, clk_rise))
    `OCAH_FV_ASSERT_I(ast_icrg_f6_smc_open_lvl,  `OCAH_FV_IMPLIES(smc_open_step, !past_lvl_smc))
    `OCAH_FV_ASSERT_I(ast_icrg_f6_sep_open_edge, `OCAH_FV_IMPLIES(sep_open_step, clk_rise))
    `OCAH_FV_ASSERT_I(ast_icrg_f6_sep_open_lvl,  `OCAH_FV_IMPLIES(sep_open_step, !past_lvl_sep))

    // F9: while a gate flop is 0, its slices are the TDR value (an open gate is fully open).
    `OCAH_FV_ASSERT_I(ast_icrg_f9_smc_open, `OCAH_FV_IMPLIES(!smc_gate_i, smc_i == ptap_smc_i))
    `OCAH_FV_ASSERT_I(ast_icrg_f9_ext_open, `OCAH_FV_IMPLIES(!smc_gate_i, ext_i == ptap_ext_i))
    `OCAH_FV_ASSERT_I(ast_icrg_f9_sep_open, `OCAH_FV_IMPLIES(!sep_gate_i, sep_i == ptap_sep_i))

    // Reachability. If a gate flop or a multi-bit slice type is absent, one or more of these
    // covers is not reached.
    cov_icrg_smc_close_no_edge : cover (!init && !past_smc_gate && smc_gate_i && !clk_rise);
    cov_icrg_sep_open          : cover (sep_open_step);
    cov_icrg_smc_ss_masked     : cover (ptap_smc_i.ovrd.ss_warm[1] && !smc_i.ovrd.ss_warm[1]);
    cov_icrg_smc_chip_held     : cover (smc_gate_i && ptap_smc_i.ovrd.cold && smc_i.ovrd.cold);
    cov_icrg_ext_masked        : cover (ptap_ext_i.ovrd[1] && !ext_i.ovrd[1]);
    cov_icrg_sep_masked        : cover (ptap_sep_i.ovrd[2] && !sep_i.ovrd[2]);
    cov_icrg_sep_held          : cover (ptap_sep_i.ovrd[2] && sep_i.ovrd[2]);
  end
`endif
  // verilog_format: on

endmodule : dtp_ic_reset_gate_props
