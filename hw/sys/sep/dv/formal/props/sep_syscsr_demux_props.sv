// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Handshake rows at the s_axil port, and the held AW and W flags, of every PeakRDL regblock behind
// a MaxTrans=1 axi_lite_demux in sep_system_csr. Each input bit is one regblock; the checks cover
// every regblock at once.
// Immediate asserts, so every step is checked, the reset steps included. Each backs the coverage
// exclusion that names it with its formal top.
//   ast_syscsr_ar_row10  s_axil_arvalid 1 with s_axil_arready 0 never occurs: row 10 of the AR
//                        accept condition "s_axil_arvalid && s_axil_arready" of the regblock.
//   ast_syscsr_w_row10   s_axil_wvalid 1 with s_axil_wready 0 never occurs: row 10 of the W
//                        accept condition "s_axil_wvalid && s_axil_wready" of the regblock.
//   ast_syscsr_w_only    the regblock never holds an accepted W (axil_wvalid) without an accepted
//                        AW (axil_awvalid): row 01 of the dispatch condition
//                        "axil_awvalid && axil_wvalid" of the regblock.
// Each tw_ twin must fail: its counterexample shows that the term moves, so the ast_ labels are
// checked on live traffic.
//   tw_syscsr_ar_valid      an AR reaches a regblock.
//   tw_syscsr_ar_ready_low  s_axil_arready is 0 at some step (the regblock holds a read).
//   tw_syscsr_w_valid       a W reaches a regblock.
//   tw_syscsr_w_ready_low   s_axil_wready is 0 at some step (the regblock holds a write).
//   tw_syscsr_aw_row10      s_axil_awvalid 1 with s_axil_awready 0 occurs (row 10 of the AW
//                           condition, reachable when the demux slave request is free, with no
//                           AW throttle in front of the demux).
//   tw_syscsr_r_valid       a regblock drives an R response.
//   tw_syscsr_b_valid       a regblock drives a B response.
//   tw_syscsr_w_held        a regblock holds an accepted W (axil_wvalid 1).
//   tw_syscsr_aw_only       a regblock holds an accepted AW without its W (row 10 of the dispatch
//                           condition), so the two held flags move apart.

`include "ocah_fv_macros.svh"

module sep_syscsr_demux_props #(
  parameter int unsigned N = 1
) (
  input logic [N-1:0] arvalid_i,
  input logic [N-1:0] arready_i,
  input logic [N-1:0] awvalid_i,
  input logic [N-1:0] awready_i,
  input logic [N-1:0] wvalid_i,
  input logic [N-1:0] wready_i,
  input logic [N-1:0] rvalid_i,
  input logic [N-1:0] bvalid_i,
  input logic [N-1:0] awheld_i,
  input logic [N-1:0] wheld_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_syscsr_ar_row10, !(|(arvalid_i & ~arready_i)))
    `OCAH_FV_ASSERT_I(ast_syscsr_w_row10, !(|(wvalid_i & ~wready_i)))
    `OCAH_FV_ASSERT_I(ast_syscsr_w_only, !(|(wheld_i & ~awheld_i)))

    `OCAH_FV_ASSERT_I(tw_syscsr_ar_valid, !(|arvalid_i))
    `OCAH_FV_ASSERT_I(tw_syscsr_ar_ready_low, &arready_i)
    `OCAH_FV_ASSERT_I(tw_syscsr_w_valid, !(|wvalid_i))
    `OCAH_FV_ASSERT_I(tw_syscsr_w_ready_low, &wready_i)
    `OCAH_FV_ASSERT_I(tw_syscsr_aw_row10, !(|(awvalid_i & ~awready_i)))
    `OCAH_FV_ASSERT_I(tw_syscsr_r_valid, !(|rvalid_i))
    `OCAH_FV_ASSERT_I(tw_syscsr_b_valid, !(|bvalid_i))
    `OCAH_FV_ASSERT_I(tw_syscsr_w_held, !(|wheld_i))
    `OCAH_FV_ASSERT_I(tw_syscsr_aw_only, !(|(awheld_i & ~wheld_i)))
  end
  // verilog_format: on
`endif

endmodule : sep_syscsr_demux_props
