// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Sanity check for the IC_RESET override gate PR; not a DV test.
//
// Solver-step helpers of the ic_reset_gate tasks in dtp_ic_reset_gate.sby. The task file reads
// this file with read_verilog -formal, because the slang frontend has no $initstate and no
// $global_clock. With multiclock on, a solver step is a time point, so these helpers give the
// property module the value of a signal in the previous step, with no clock edge.

// 1 in the first solver step only.
module dtp_ic_reset_gate_sby_initstate (
  output o
);
  assign o = $initstate;
endmodule

// The value of d in the previous solver step.
module dtp_ic_reset_gate_sby_past #(
  parameter W = 1
) (
  input      [W-1:0] d,
  output reg [W-1:0] q
);
  always @($global_clock) q <= d;
endmodule
