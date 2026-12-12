// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Sanity check for the IC_RESET override gate PR; not a DV test.
//
// Parameter top of the ic_reset_gate tasks in dtp_ic_reset_gate.sby. The gate parameters of dtp
// default to no gate, and a bind cannot set a parameter, so this module instantiates dtp with
// each IC_RESET slice on and each gate parameter on:
//
// * JTAG_IC_RESET_SMC_GATE_MASK = SmcGateMask: the subsystem and fuse overrides are gated, the
//   cold, cool and warm overrides are not.
// * JTAG_IC_RESET_SEP_GATE = 1 and JTAG_IC_RESET_EXT_GATE = 1.
// * ic_reset_smc_t, ic_reset_sep_t and ic_reset_ext_t are the multi-bit slice types of
//   dtp_ic_reset_gate_sby_pkg. The SMC slice has the field order of the SMU slice with two
//   subsystem bits in place of 32.
//
// The property module reads the expected mask and the slice types from the package, not from the
// RTL parameters. Thus a parameter value that the tool does not apply makes a property or a cover
// fail. The task file also asserts that each gate flop is in the netlist.
//
// This module connects no port of dtp. The task file makes each unconnected input a free input in
// each solver step (setundef -undriven -anyseq), with no assumption.

package dtp_ic_reset_gate_sby_pkg;

  typedef struct packed {
    logic [1:0] ss_warm;
    logic [1:0] ss_cold;
    logic       cold;
    logic       cool;
    logic       warm;
    logic       fuse;
  } smc_bits_t;

  typedef struct packed {
    smc_bits_t ovrd;
    smc_bits_t val;
  } smc_t;

  typedef struct packed {
    logic [2:0] ovrd;
    logic [2:0] val;
  } sep_t;

  typedef struct packed {
    logic [1:0] ovrd;
    logic [1:0] val;
  } ext_t;

  localparam smc_bits_t SmcGateMask = '{
      ss_warm: '1,
      ss_cold: '1,
      cold: 1'b0,
      cool: 1'b0,
      warm: 1'b0,
      fuse: 1'b1
  };

endpackage : dtp_ic_reset_gate_sby_pkg

module dtp_ic_reset_gate_sby_top;

  import dtp_ic_reset_gate_sby_pkg::*;

  dtp #(
    .JTAG_IC_RESET_SMC_ENABLE    (1'b1),
    .JTAG_IC_RESET_SEP_ENABLE    (1),
    .JTAG_IC_RESET_EXT_ENABLE    (1'b1),
    .JTAG_IC_RESET_SMC_GATE_MASK (SmcGateMask),
    .JTAG_IC_RESET_SEP_GATE      (1'b1),
    .JTAG_IC_RESET_EXT_GATE      (1'b1),
    .ic_reset_smc_t              (smc_t),
    .ic_reset_sep_t              (sep_t),
    .ic_reset_ext_t              (ext_t)
  ) u_dtp ();

endmodule : dtp_ic_reset_gate_sby_top
