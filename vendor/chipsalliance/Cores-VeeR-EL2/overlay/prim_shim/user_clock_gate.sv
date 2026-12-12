// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// OCAH technology clock gate for VeeR EL2, routed to prim_clock_gating so there is
// one ICG in the design and it inherits the prim_generic `not(synth)` tech swap.
//
// common_defines.vh already names this module via `USER_EC_RV_ICG; the
// TECH_SPECIFIC_EC_RV_ICG define set in this package's Bender.yml is what makes
// beh_lib.sv skip its own behavioural `TEC_RV_ICG gate and instantiate this
// instead. Replaces upstream/testbench/user_cells.sv, whose example cell used an
// initial block and was simulation-only.
//
// Port set must match what rvclkhdr/rvoclkhdr expect: they bind EN/CK/Q by name
// and pick up SE and scan_mode through `.*`. rvclkhdr/rvoclkhdr tie SE to 0, so
// the core's scan_mode is what opens the ICG in test mode.
module user_clock_gate (
  input  logic SE,         // ICG test enable from rvclkhdr/rvoclkhdr; tied 0 upstream.
  input  logic scan_mode,  // Core DFT test mode; forces the clock through.
  input  logic EN,
  input  logic CK,
  output logic Q
);

  prim_clock_gating u_clkgater (
    .clk_i(CK),
    .en_i (EN),
    .test_en_i (SE | scan_mode),
    .clk_o(Q)
  );

endmodule
