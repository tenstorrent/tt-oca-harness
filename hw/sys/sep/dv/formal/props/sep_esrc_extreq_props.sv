// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Request and acknowledge identities of the generated entropy_source register block
// (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv). Immediate asserts, so each identity
// holds in every cycle, the reset cycles included. Each backs a coverage exclusion that names it.
//   ast_esrc_extreq_fifo_rd_only   FIFO_RDATA: req && req_is_wr is never 1.
//   ast_esrc_extreq_biw_rd_only    BIW_OBS_RDATA: req && req_is_wr is never 1.
//   ast_esrc_extreq_noise_rd_only  NOISE_OBS_RDATA: req && req_is_wr is never 1.
//   ast_esrc_extpend_zero          external_pending is 0 from the first reset on: every external
//                                  request is acked in its own cycle.
//   ast_esrc_stall_rd_zero         cpuif_req_stall_rd is 0 from the first reset on.
//   ast_esrc_stall_wr_zero         cpuif_req_stall_wr is 0 from the first reset on.
//   ast_esrc_ext_never_wr          a decoded request is never external and a write at once.
//   ast_esrc_rst_no_fifo_req       FIFO_RDATA req is 0 while arst_n is low.
//   ast_esrc_rst_no_biw_req        BIW_OBS_RDATA req is 0 while arst_n is low.
//   ast_esrc_rst_no_noise_req      NOISE_OBS_RDATA req is 0 while arst_n is low.
//                                  Each req is decoded only from cpuif_req, which the AR/AW
//                                  acceptance flops drive; those flops reset to 0 on arst_n and
//                                  no AXI-Lite input reaches req combinationally
//                                  (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:68-78,
//                                  122-152,225,338,451,458,2091,3209,3285). entropy_source drives
//                                  arst_n from rst_ni
//                                  (hw/ip/entropy_source/rtl/entropy_source.sv:752) and ANDs the
//                                  same req with rst_ni (:520,650,743).
// Each tw_ twin asserts that one term of an ast_ label never moves. A twin must fail: its
// counterexample shows the term is free, so the ast_ label holds because of the design and not
// because the term is stuck.
//   tw_esrc_extreq_fifo_req        FIFO_RDATA req rises.
//   tw_esrc_extreq_biw_req         BIW_OBS_RDATA req rises.
//   tw_esrc_extreq_noise_req       NOISE_OBS_RDATA req rises.
//   tw_esrc_extreq_is_wr           some req_is_wr rises.
//   tw_esrc_extpend_rst_seen       the first reset happens.
//   tw_esrc_extpend_ext_req        an external request is decoded after reset.
//   tw_esrc_extpend_rd_ack         an external read ack comes after reset.
//   tw_esrc_ext_dec_wr             a decoded write happens.
//   tw_esrc_rst_asserted           arst_n is low.
//   tw_esrc_rst_after_req          arst_n goes low after an external request was out of reset:
//                                  the reset is free during the run, not only in the first cycle.
`include "ocah_fv_macros.svh"

module sep_esrc_extreq_props (
  input logic fifo_req_i,
  input logic fifo_is_wr_i,
  input logic biw_req_i,
  input logic biw_is_wr_i,
  input logic noise_req_i,
  input logic noise_is_wr_i,
  input logic rst_seen_i,
  input logic ext_pend_i,
  input logic stall_rd_i,
  input logic stall_wr_i,
  input logic ext_rd_ack_i,
  input logic dec_req_i,
  input logic dec_is_wr_i,
  input logic dec_is_ext_i,
  input logic rst_n_i,
  input logic req_seen_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_esrc_extreq_fifo_rd_only, !(fifo_req_i && fifo_is_wr_i))
    `OCAH_FV_ASSERT_I(ast_esrc_extreq_biw_rd_only, !(biw_req_i && biw_is_wr_i))
    `OCAH_FV_ASSERT_I(ast_esrc_extreq_noise_rd_only, !(noise_req_i && noise_is_wr_i))

    `OCAH_FV_ASSERT_I(ast_esrc_extpend_zero, !rst_seen_i || !ext_pend_i)
    `OCAH_FV_ASSERT_I(ast_esrc_stall_rd_zero, !rst_seen_i || !stall_rd_i)
    `OCAH_FV_ASSERT_I(ast_esrc_stall_wr_zero, !rst_seen_i || !stall_wr_i)
    `OCAH_FV_ASSERT_I(ast_esrc_ext_never_wr, !(dec_req_i && dec_is_wr_i && dec_is_ext_i))
    `OCAH_FV_ASSERT_I(ast_esrc_rst_no_fifo_req, rst_n_i || !fifo_req_i)
    `OCAH_FV_ASSERT_I(ast_esrc_rst_no_biw_req, rst_n_i || !biw_req_i)
    `OCAH_FV_ASSERT_I(ast_esrc_rst_no_noise_req, rst_n_i || !noise_req_i)

    `OCAH_FV_ASSERT_I(tw_esrc_extreq_fifo_req, !fifo_req_i)
    `OCAH_FV_ASSERT_I(tw_esrc_extreq_biw_req, !biw_req_i)
    `OCAH_FV_ASSERT_I(tw_esrc_extreq_noise_req, !noise_req_i)
    `OCAH_FV_ASSERT_I(tw_esrc_extreq_is_wr, !(fifo_is_wr_i || biw_is_wr_i || noise_is_wr_i))
    `OCAH_FV_ASSERT_I(tw_esrc_extpend_rst_seen, !rst_seen_i)
    `OCAH_FV_ASSERT_I(tw_esrc_extpend_ext_req, !(rst_seen_i && dec_req_i && dec_is_ext_i))
    `OCAH_FV_ASSERT_I(tw_esrc_extpend_rd_ack, !(rst_seen_i && ext_rd_ack_i))
    `OCAH_FV_ASSERT_I(tw_esrc_ext_dec_wr, !(dec_req_i && dec_is_wr_i))
    `OCAH_FV_ASSERT_I(tw_esrc_rst_asserted, rst_n_i)
    `OCAH_FV_ASSERT_I(tw_esrc_rst_after_req, rst_n_i || !req_seen_i)
  end
  // verilog_format: on
`endif

endmodule : sep_esrc_extreq_props
