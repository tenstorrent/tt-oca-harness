// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// AW handshake row at the s_axil port of a filter_ctrl_reg behind the per-entry cc_stream_throttle
// (MaxNumPending 1) and the MaxTrans=1 lock demux of sep_system_csr. Immediate asserts, so every
// step is checked, the reset steps included. Backs the coverage exclusion that names it with its
// formal top.
//   ast_syscsr_aw_row10  s_axil_awvalid 1 with s_axil_awready 0 never occurs: row 10 of the AW
//                        accept condition "s_axil_awvalid && s_axil_awready" of the regblock.
// Each tw_ twin must fail: its counterexample shows that the term moves, so the ast_ label is
// checked on live traffic.
//   tw_syscsr_thr_aw_ready_low  s_axil_awready is 0 at some step (the regblock holds an AW).
//   tw_syscsr_thr_aw_wait       the throttle holds an offered AW back while an earlier write
//                               waits for its B.

`include "ocah_fv_macros.svh"

module sep_syscsr_aw_throttle_props (
  input logic awvalid_i,
  input logic awready_i,
  input logic thr_wait_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_syscsr_aw_row10, !(awvalid_i && !awready_i))

    `OCAH_FV_ASSERT_I(tw_syscsr_thr_aw_ready_low, awready_i)
    `OCAH_FV_ASSERT_I(tw_syscsr_thr_aw_wait, !thr_wait_i)
  end
  // verilog_format: on
`endif

endmodule : sep_syscsr_aw_throttle_props
