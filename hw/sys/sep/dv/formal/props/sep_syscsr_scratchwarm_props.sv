// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Handshake rows at the s_axil port of the warm scratch register bank of sep_system_csr
// (sep_syscsr_scratchwarm.sby, top sep_syscsr_scratchwarm_sby_top). The bank
// (hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv) holds an AR or a W in axil_arvalid or
// axil_wvalid until it dispatches it, and drops s_axil_arready or s_axil_wready only while it
// holds one (sep_scratch_reg.sv:114-118). The demux in front of it (MaxTrans 1) presents a new AR
// only when its read FIFO is empty, which is after the R of the previous AR, and a new W only when
// its B FIFO is empty, which is after the B of the previous W
// (vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv:312-318, 393-399); the bank answers an
// AR or a W only after it has dispatched it. rst_ni resets the demux and its asynchronous
// assertion also resets the bank, because rst_warm_ni is sep_reset_n AND wdt_rst_ni
// (hw/sys/sep/rtl/sep_reset_ctrl.sv:89-102); a warm reset alone resets only the bank, which can
// only take requests away from it. So the bank never holds an AR or a W when the demux presents
// the next one.
// Immediate asserts, checked in every cycle after the first edge with both resets low (seen_i).
//   ast_scrw_ar_row10  s_axil_arvalid 1 with s_axil_arready 0 never occurs (sep_scratch_reg.sv:84,
//                      row "s_axil_arvalid && s_axil_arready" [1 0]).
//   ast_scrw_w_row10   s_axil_wvalid 1 with s_axil_wready 0 never occurs (sep_scratch_reg.sv:99,
//                      row "s_axil_wvalid && s_axil_wready" [1 0]).
// Each tw_ twin must fail: its counterexample shows that the term moves.
//   tw_scrw_ar_valid       an AR reaches the bank.
//   tw_scrw_ar_ready_low   s_axil_arready is 0 at some step.
//   tw_scrw_w_valid        a W reaches the bank.
//   tw_scrw_w_ready_low    s_axil_wready is 0 at some step.
//   tw_scrw_warm_alone     the warm reset asserts while rst_ni is released.
//   tw_scrw_warm_inflight  the warm reset asserts in the cycle after the bank held a request or a
//                          response (the bank flops read their reset value while it is asserted).
// Twins of the free-warm build (SCRW_FREE_WARM), where rst_warm_ni is free and independent of
// rst_ni. They state the two ast_ claims and must fail: with a demux reset that leaves the bank
// running, the bank keeps responses the demux no longer waits for, and the rows are reached.
//   tw_scrw_free_warm_ar   the AR row is reached.
//   tw_scrw_free_warm_w    the W row is reached.

`include "ocah_fv_macros.svh"

module sep_syscsr_scratchwarm_props (
  input logic clk_i,
  input logic seen_i,
  input logic rst_ni,
  input logic rst_warm_ni,
  input logic arvalid_i,
  input logic arready_i,
  input logic wvalid_i,
  input logic wready_i,
  input logic busy_i
);

`ifdef FORMAL
  logic busy_q = 1'b0;
  always @(posedge clk_i) busy_q <= busy_i;

  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_scrw_ar_row10, !seen_i || !(arvalid_i && !arready_i))
    `OCAH_FV_ASSERT_I(ast_scrw_w_row10, !seen_i || !(wvalid_i && !wready_i))

    `OCAH_FV_ASSERT_I(tw_scrw_ar_valid, !seen_i || !arvalid_i)
    `OCAH_FV_ASSERT_I(tw_scrw_ar_ready_low, !seen_i || arready_i)
    `OCAH_FV_ASSERT_I(tw_scrw_w_valid, !seen_i || !wvalid_i)
    `OCAH_FV_ASSERT_I(tw_scrw_w_ready_low, !seen_i || wready_i)
    `OCAH_FV_ASSERT_I(tw_scrw_warm_alone, !seen_i || !(rst_ni && !rst_warm_ni))
    `OCAH_FV_ASSERT_I(tw_scrw_warm_inflight, !seen_i || !(rst_ni && !rst_warm_ni && busy_q))

    `OCAH_FV_ASSERT_I(tw_scrw_free_warm_ar, !seen_i || !(arvalid_i && !arready_i))
    `OCAH_FV_ASSERT_I(tw_scrw_free_warm_w, !seen_i || !(wvalid_i && !wready_i))
  end
  // verilog_format: on
`endif

endmodule : sep_syscsr_scratchwarm_props
