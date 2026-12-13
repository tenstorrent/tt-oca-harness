// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// km_drbg_sampler DATA-read FSM (hw/ip/key_manager/rtl/km_drbg_sampler.sv). The label carries the
// urg line of its arc and backs the FSM coverage exclusion that names it.
//   ast_km_byte_assembly_to_stream_err_373  ST_BYTE_ASSEMBLY -> ST_STREAM_ERR is never taken.
//     Its guard is stream_err_pulse, which needs drbg_tready_q 0. ST_BYTE_ASSEMBLY is entered
//     only from ST_REQUEST or itself, both of which drive tready 1, and drbg_tready_q registers
//     that tready on the same clock and the same cold and warm resets as state_q.
// Each tw_ twin asserts that a state or a reachable arc never happens and must fail: it shows the
// from-state and the to-state of the arc are reached, and that a stream error is detected from
// ST_REQUEST, so the arc proof is not vacuous.
//   tw_km_byte_assembly_reached      ST_BYTE_ASSEMBLY is reached.
//   tw_km_stream_err_reached         ST_STREAM_ERR is reached.
//   tw_km_request_to_stream_err      ST_REQUEST -> ST_STREAM_ERR is taken.
//   tw_km_byte_assembly_to_timeout   ST_BYTE_ASSEMBLY -> ST_TIMEOUT is taken.

`include "ocah_fv_macros.svh"

module sep_km_drbg_sampler_props (
  input logic       clk_i,
  input logic       cold_rst_ni,
  input logic [2:0] state_q_i,
  input logic [2:0] state_d_i
);

  // Members of the module-local state_e of km_drbg_sampler.
  localparam logic [2:0] StRequest      = 3'd1;
  localparam logic [2:0] StByteAssembly = 3'd2;
  localparam logic [2:0] StTimeout      = 3'd4;
  localparam logic [2:0] StStreamErr    = 3'd5;

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, cold_rst_ni)

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_km_byte_assembly_to_stream_err_373,
                  !(state_q_i == StByteAssembly && state_d_i == StStreamErr), clk_i, cold_rst_ni)

  `OCAH_FV_ASSERT(tw_km_byte_assembly_reached, state_q_i != StByteAssembly, clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_stream_err_reached,    state_q_i != StStreamErr,    clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_request_to_stream_err,
                  !(state_q_i == StRequest && state_d_i == StStreamErr), clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_byte_assembly_to_timeout,
                  !(state_q_i == StByteAssembly && state_d_i == StTimeout), clk_i, cold_rst_ni)
  // verilog_format: on
`endif

endmodule : sep_km_drbg_sampler_props
