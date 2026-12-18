// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// KM PicoRV32 fetch write-strobe row. picorv32_wrapper.sv:382 forms
// committed_fetch = mem_valid && mem_instr && !(|mem_wstrb) from the core outputs. In the core,
// mem_wstrb is loaded only at picorv32.sv:644 and :655, and mem_instr only at :654 and :660.
// Immediate asserts, checked in every cycle after the first reset edge (rst_seen_i): before it
// the core flops hold their free initial values.
//   ast_km_cpu_fetch_wstrb    mem_valid && mem_instr && |mem_wstrb is never 1: the excluded
//                             row "110" of the condition at picorv32_wrapper.sv:382.
// Each tw_ twin keeps one term alone and must fail: its counterexample shows that term is free
// to move, so the ast_ label is not vacuous.
//   tw_km_cpu_valid           mem_valid is never 1.
//   tw_km_cpu_fetch           mem_valid && mem_instr is never 1 (no instruction fetch).
//   tw_km_cpu_store           mem_valid && |mem_wstrb is never 1 (no store).
//   tw_km_cpu_instr_wstrb     mem_instr && |mem_wstrb is never 1 without mem_valid: this fails,
//                             because neither flop has a reset value, so the row needs the
//                             mem_valid term.
// Written as plain immediate asserts (the OCAH_FV_ASSERT_I expansion): this top is read without
// FORMAL (see sep_km_fetch_sby_top.sv).

module sep_km_fetch_props (
  input logic       rst_seen_i,
  input logic       mem_valid_i,
  input logic       mem_instr_i,
  input logic [3:0] mem_wstrb_i
);

  always_comb begin
    ast_km_cpu_fetch_wstrb : assert (!rst_seen_i || !(mem_valid_i && mem_instr_i && |mem_wstrb_i));

    tw_km_cpu_valid : assert (!rst_seen_i || !mem_valid_i);
    tw_km_cpu_fetch : assert (!rst_seen_i || !(mem_valid_i && mem_instr_i));
    tw_km_cpu_store : assert (!rst_seen_i || !(mem_valid_i && |mem_wstrb_i));
    tw_km_cpu_instr_wstrb : assert (!rst_seen_i || !(mem_instr_i && |mem_wstrb_i));
  end

endmodule : sep_km_fetch_props
