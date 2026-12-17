// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Legal-state invariants of FSMs whose state register is assigned only enum literals or its own
// value, so the default arm of the state case never runs. Each ast_ label states that the state
// register holds one of the named enum values at every clock edge after reset, unbounded; it backs
// the coverage exclusion of that default arm, which names it. The legal_i and reach_i inputs are
// computed by the bind statement in the scope of the bound module, against the module's own enum
// literals. Each tw_ twin asserts that the FSM never leaves its reset state toward a named state
// and must fail: its counterexample shows the FSM moves, so the ast_ label is not vacuous.

`include "ocah_fv_macros.svh"

// efuse_shadow_regs sense FSM (hw/ip/efuse/rtl/efuse_shadow_regs.sv).
//   ast_efuse_sense_state_legal  efuse_sense_state_q is ST_IDLE, ST_READ, ST_WAIT or ST_FINISHED.
//   tw_efuse_sense_state_wait    efuse_sense_state_q reaches ST_WAIT.
module sep_efuse_sense_fsm_props (
  input logic clk_i,
  input logic rst_ni,
  input logic legal_i,
  input logic reach_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_efuse_sense_state_legal, legal_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_efuse_sense_state_wait, !reach_i, clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_efuse_sense_fsm_props

// efuse_interface_shim read and write FSMs (hw/ip/efuse/rtl/efuse_interface_shim.sv).
//   ast_efuse_shim_read_state_legal   efuse_read_state_q is one of the six ST_READ_* values.
//   ast_efuse_shim_write_state_legal  efuse_write_state_q is one of the nine ST_WRITE_* values.
//   tw_efuse_shim_read_state_init     efuse_read_state_q reaches ST_READ_INIT.
//   tw_efuse_shim_write_state_init    efuse_write_state_q reaches ST_WRITE_INIT.
module sep_efuse_shim_fsm_props (
  input logic clk_i,
  input logic rst_ni,
  input logic read_legal_i,
  input logic read_reach_i,
  input logic write_legal_i,
  input logic write_reach_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_efuse_shim_read_state_legal, read_legal_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_efuse_shim_write_state_legal, write_legal_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_efuse_shim_read_state_init, !read_reach_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_efuse_shim_write_state_init, !write_reach_i, clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_efuse_shim_fsm_props

// sep_isolate_rst_seq FSM (hw/sys/sep/rtl/sep_isolate_rst_seq.sv).
//   ast_isolate_state_legal  state_q is ST_RESET, ST_DRAIN or ST_RUN, so never 2'b11.
//   tw_isolate_state_drain   state_q reaches ST_DRAIN.
module sep_isolate_fsm_props (
  input logic clk_i,
  input logic rst_ni,
  input logic legal_i,
  input logic reach_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_isolate_state_legal, legal_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_isolate_state_drain, !reach_i, clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_isolate_fsm_props
