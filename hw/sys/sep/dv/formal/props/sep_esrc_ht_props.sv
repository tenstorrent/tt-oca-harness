// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Health-test status gating of entropy_source (hw/ip/entropy_source/rtl/entropy_source.sv).
// Immediate asserts, so each identity holds in every cycle, the reset cycles included. Each backs
// a coverage exclusion that names it.
//   ast_esrc_ht_status_needs_enable  health_status is 0 while health_test_enable is 0.
//                                    entropy_source gives each tester enable_i =
//                                    HEALTH_TEST_CTRL.ENABLE & {3{health_test_enable}}
//                                    (hw/ip/entropy_source/rtl/entropy_source.sv:387,406-407);
//                                    entropy_health_test passes enable_i[k] to active_i of each
//                                    tester and builds status_o from the tester fail outputs and
//                                    literal 0s (hw/ip/entropy_source/rtl/entropy_health_test.sv:
//                                    119-128,157,176,200); every fail output is ANDed with active_i
//                                    (vendor/lowRISC/opentitan/upstream/hw/ip/entropy_src/rtl/
//                                    entropy_src_repcnt_ht.sv:137,
//                                    entropy_src_adaptp_ht.sv:134-135,
//                                    entropy_src_markov_ht.sv:164-165). The gate is
//                                    combinational, so it holds for every flop state.
// Each tw_ twin asserts that one term of the ast_ label never moves. A twin must fail: its
// counterexample shows the term is free, so the ast_ label holds because of the design and not
// because the term is stuck.
//   tw_esrc_ht_status                health_status becomes nonzero.
//   tw_esrc_ht_disabled              health_test_enable is 0.
`include "ocah_fv_macros.svh"

module sep_esrc_ht_props (
  input logic       ht_enable_i,
  input logic [7:0] ht_status_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_esrc_ht_status_needs_enable, ht_enable_i || (ht_status_i == 8'h00))

    `OCAH_FV_ASSERT_I(tw_esrc_ht_status, ht_status_i == 8'h00)
    `OCAH_FV_ASSERT_I(tw_esrc_ht_disabled, ht_enable_i)
  end
  // verilog_format: on
`endif

endmodule : sep_esrc_ht_props
