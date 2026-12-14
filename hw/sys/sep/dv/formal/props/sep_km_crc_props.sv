// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// KM CRC engine start/busy rows (picorv32_pcpi_crc.sv:100,105,114-130; km_crc_engine.sv:109-140).
// start_i of u_km_crc_engine is start_pulse = insn_recognized && !active_q && !pcpi_ready_o.
// Immediate asserts, so each is checked in every cycle, the reset cycles included.
//   ast_km_crc_busy_active   busy_o 1 implies active_q 1.
//   ast_km_crc_start_busy    start_i && busy_o is never 1: the excluded row "10" of
//                            (start_i && !busy_o) at km_crc_engine.sv:121.
// Each tw_ twin keeps one term alone and must fail: its counterexample shows that term is free
// to move, so the ast_ label is not vacuous.
//   tw_km_crc_busy           busy_o is never 1.
//   tw_km_crc_active         active_q is never 1.
//   tw_km_crc_start          start_i is never 1 with rst_ni released.

`include "ocah_fv_macros.svh"

module sep_km_crc_props (
  input logic rst_ni,
  input logic start_i,
  input logic busy_i,
  input logic active_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_km_crc_busy_active, !busy_i || active_i)
    `OCAH_FV_ASSERT_I(ast_km_crc_start_busy, !(start_i && busy_i))

    `OCAH_FV_ASSERT_I(tw_km_crc_busy, !busy_i)
    `OCAH_FV_ASSERT_I(tw_km_crc_active, !active_i)
    `OCAH_FV_ASSERT_I(tw_km_crc_start, !(rst_ni && start_i))
  end
  // verilog_format: on
`endif

endmodule : sep_km_crc_props
