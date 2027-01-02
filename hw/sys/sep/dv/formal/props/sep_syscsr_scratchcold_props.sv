// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Request order and handshake rows at the cold scratch register bank of sep_system_csr
// (sep_syscsr_scratchcold.sby, top sep_syscsr_scratchcold_sby_top). The bank
// (hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv) sets axil_awvalid on an AW handshake and
// axil_wvalid on a W handshake (:95-103), clears both on a write dispatch (:90-94), and is ready
// for an AR, an AW or a W only when it holds none or dispatches in that cycle (:114-118).
// The axi_lite_demux in front of it (MaxTrans 1,
// vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv) pushes the AW select into its W FIFO
// when it first offers the AW, holds the offer until the handshake (:245-273), and offers a W only
// to the port at the head of the W FIFO (:314-318). It presents a new AR only when its read FIFO
// is empty, which is after the R of the previous AR (:393-399), and a new W only when its B FIFO
// is empty, which is after the B of the previous W (:312-318). The bank answers an AR or a W only
// after it has dispatched it, and the demux and the bank reset together on rst_ni.
// Immediate asserts, checked in every cycle after the first edge that samples rst_ni low (seen_i).
//   ast_scrc_w_alone      axil_wvalid 1 with axil_awvalid 0 never occurs. The row
//                         sep_scratch_reg.sv:139 "axil_awvalid && axil_wvalid" [0 1] is this
//                         state in the dispatch branch, so the assert covers it.
//   ast_scrc_ar_row10     s_axil_arvalid 1 with s_axil_arready 0 never occurs
//                         (sep_scratch_reg.sv:84, "s_axil_arvalid && s_axil_arready" [1 0]).
//   ast_scrc_w_row10      s_axil_wvalid 1 with s_axil_wready 0 never occurs
//                         (sep_scratch_reg.sv:99, "s_axil_wvalid && s_axil_wready" [1 0]).
// Each tw_ twin must fail: its counterexample shows that the term moves.
//   tw_scrc_w_valid       axil_wvalid rises: a W reaches the bank.
//   tw_scrc_aw_accept     a write dispatch clears both flags.
//   tw_scrc_w_late        a W handshake happens in a cycle with no AW handshake.
//   tw_scrc_ar_valid      an AR reaches the bank.
//   tw_scrc_ar_ready_low  s_axil_arready is 0 at some step.
//   tw_scrc_w_ready_low   s_axil_wready is 0 at some step.
// Twins of the free-bank build (SCRC_FREE_BANK), where the bank request is free. They state the
// ast_ claims and must fail: without the demux each row is reached.
//   tw_scrc_free_w_alone   same expression as ast_scrc_w_alone.
//   tw_scrc_free_ar_row10  same expression as ast_scrc_ar_row10.
//   tw_scrc_free_w_row10   same expression as ast_scrc_w_row10.

`include "ocah_fv_macros.svh"

module sep_syscsr_scratchcold_props (
  input logic seen_i,
  input logic arvalid_i,
  input logic arready_i,
  input logic wvalid_i,
  input logic wready_i,
  input logic awvalid_q_i,
  input logic wvalid_q_i,
  input logic aw_accept_i,
  input logic aw_hs_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_scrc_w_alone, !seen_i || !(!awvalid_q_i && wvalid_q_i))
    `OCAH_FV_ASSERT_I(ast_scrc_ar_row10, !seen_i || !(arvalid_i && !arready_i))
    `OCAH_FV_ASSERT_I(ast_scrc_w_row10, !seen_i || !(wvalid_i && !wready_i))

    `OCAH_FV_ASSERT_I(tw_scrc_w_valid, !seen_i || !wvalid_q_i)
    `OCAH_FV_ASSERT_I(tw_scrc_aw_accept, !seen_i || !aw_accept_i)
    `OCAH_FV_ASSERT_I(tw_scrc_w_late, !seen_i || !(wvalid_i && wready_i && !aw_hs_i))
    `OCAH_FV_ASSERT_I(tw_scrc_ar_valid, !seen_i || !arvalid_i)
    `OCAH_FV_ASSERT_I(tw_scrc_ar_ready_low, !seen_i || arready_i)
    `OCAH_FV_ASSERT_I(tw_scrc_w_ready_low, !seen_i || wready_i)

    `OCAH_FV_ASSERT_I(tw_scrc_free_w_alone, !seen_i || !(!awvalid_q_i && wvalid_q_i))
    `OCAH_FV_ASSERT_I(tw_scrc_free_ar_row10, !seen_i || !(arvalid_i && !arready_i))
    `OCAH_FV_ASSERT_I(tw_scrc_free_w_row10, !seen_i || !(wvalid_i && !wready_i))
  end
  // verilog_format: on
`endif

endmodule : sep_syscsr_scratchcold_props
