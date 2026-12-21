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
//
// Read slot and prefetch invariants. They back the condition coverage exclusions that cite
// hw/ip/key_manager/rtl/km_drbg_sampler.sv:147, :155-156, :322, :403-404 and :443.
//   ast_km_drbg_done_in_slot          data_read_done is 1 only while the slot holds a DATA read
//     (slot_valid and slot_is_data 1). The FSM leaves ST_IDLE only for a DATA read in the slot
//     that is not done (:349-357), and the slot cannot accept or retire a read until
//     data_read_done sets slot_done (:91, :115-118, :125-152). Rows :147 [0 1 1] [1 0 1],
//     :155 [1 0 1 1] [1 1 0 1], and :322 [1 0 1 1] [1 1 0 1] (ST_RESPOND drives data_read_done).
//   ast_km_drbg_prefetch_idle_fsm     prefetched_valid is 1 only with state_q and state_d both
//     ST_IDLE. The FSM leaves ST_IDLE only with prefetched_valid 0 (:349-357), and a prefetch
//     beat cannot complete while a DATA read holds the slot (prefetch_tready, :485-487). Rows
//     :403 [1 1 1 0 1] [1 1 1 1 0].
//   ast_km_drbg_prefetch_run_pending  prefetch_state_q leaves ST_IDLE only with prefetch_pending
//     1, and every branch that clears prefetch_pending also returns prefetch_state_q to ST_IDLE
//     (:406-449, :472-481). Row :443 [0 1 1].
// Twins for these labels:
//   tw_km_drbg_done_seen          data_read_done is 1.
//   tw_km_drbg_reg_slot           the slot holds a register (not DATA) read.
//   tw_km_drbg_prefetched_seen    prefetched_valid is 1.
//   tw_km_drbg_prefetch_used      prefetched_valid is 1 while a DATA read holds the slot.
//   tw_km_drbg_prefetch_running   prefetch_state_q leaves ST_IDLE.
//   tw_km_drbg_pending_seen       prefetch_pending is 1.

`include "ocah_fv_macros.svh"

module sep_km_drbg_sampler_props (
  input logic       clk_i,
  input logic       cold_rst_ni,
  input logic [2:0] state_q_i,
  input logic [2:0] state_d_i,
  input logic       slot_valid_i,
  input logic       slot_is_data_i,
  input logic       data_read_done_i,
  input logic       prefetched_valid_i,
  input logic       prefetch_pending_i,
  input logic [2:0] prefetch_state_q_i
);

  // Members of the module-local state_e of km_drbg_sampler.
  localparam logic [2:0] StIdle = 3'd0;
  localparam logic [2:0] StRequest = 3'd1;
  localparam logic [2:0] StByteAssembly = 3'd2;
  localparam logic [2:0] StTimeout = 3'd4;
  localparam logic [2:0] StStreamErr = 3'd5;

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

  `OCAH_FV_ASSERT(ast_km_drbg_done_in_slot,
                  !(data_read_done_i && !(slot_valid_i && slot_is_data_i)), clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(ast_km_drbg_prefetch_idle_fsm,
                  !(prefetched_valid_i && !(state_q_i == StIdle && state_d_i == StIdle)),
                  clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(ast_km_drbg_prefetch_run_pending,
                  !(prefetch_state_q_i != StIdle && !prefetch_pending_i), clk_i, cold_rst_ni)

  `OCAH_FV_ASSERT(tw_km_drbg_done_seen,        !data_read_done_i,   clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_drbg_reg_slot,         !(slot_valid_i && !slot_is_data_i), clk_i,
                  cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_drbg_prefetched_seen,  !prefetched_valid_i, clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_drbg_prefetch_used,
                  !(prefetched_valid_i && slot_valid_i && slot_is_data_i), clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_drbg_prefetch_running, prefetch_state_q_i == StIdle, clk_i, cold_rst_ni)
  `OCAH_FV_ASSERT(tw_km_drbg_pending_seen,     !prefetch_pending_i, clk_i, cold_rst_ni)
  // verilog_format: on
`endif

endmodule : sep_km_drbg_sampler_props
