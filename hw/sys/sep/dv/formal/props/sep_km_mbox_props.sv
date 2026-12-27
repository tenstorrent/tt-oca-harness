// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// km_mailbox coverage-exclusion claims (hw/ip/key_manager/rtl/km_mailbox.sv) and claims on its
// KM-side register block u_km_regs (hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv).
// Immediate asserts, checked in every cycle, the reset cycles included. Each ast_ label backs the
// coverage exclusion that names it.
//
// SEP response mux (km_mailbox.sv:346-347, :358-359). The inner select of each nested ternary is
// evaluated only when the outer select is 0, and the outer select is the complement of the inner
// one (km_mailbox.sv:158-159).
//   ast_mbox_sep_aw_route   sep_aw_is_reg_block || sep_aw_is_write_data is always 1.
//                           Row: km_mailbox.sv:346 inner select 0.
//   ast_mbox_sep_ar_route   sep_ar_is_reg_block || sep_ar_is_read_data is always 1.
//                           Row: km_mailbox.sv:358 inner select 0.
//
// KM register block request dispatch (km_mailbox_km_reg.sv:122-152). cpuif_req_is_wr and
// cpuif_addr default to 0 and take another value only in a branch that also sets cpuif_req, and
// cpuif_req_masked equals cpuif_req (:221-225).
//   ast_mbox_kmreg_wr_req    cpuif_req_is_wr 1 implies cpuif_req_masked 1. Rows: :252 and :254
//                            (req_masked 0, address 0, is_wr 1).
//   ast_mbox_kmreg_idle_addr cpuif_req_masked 0 implies cpuif_addr 0. Rows: :258 and :260
//                            (req_masked 0, address 0x08, !is_wr 1).
//   ast_mbox_kmreg_wd_strb   decoded_reg_strb.KM_WRITE_DATA 1 implies decoded_req_is_wr 1
//                            (:252, :279). Row: :443 (strobe 1, is_wr 0).
//
// Each tw_ twin states that one term never moves and must fail: its counterexample shows the term
// moves, so the ast_ label beside it holds because of the design and not because the term is
// stuck. The register-block twins are checked from the first warm reset on, because the CPUIF
// flops reset only synchronously on hwif_in.WARM_RST_N (km_mailbox_km_reg.sv:68-69;
// km_mailbox.sv:652).
//   tw_mbox_sep_aw_hs, tw_mbox_sep_aw_reg, tw_mbox_sep_aw_data    twins of ast_mbox_sep_aw_route.
//   tw_mbox_sep_ar_hs, tw_mbox_sep_ar_reg, tw_mbox_sep_ar_data    twins of ast_mbox_sep_ar_route.
//   tw_mbox_kmreg_req       cpuif_req_masked is 1 (all three register-block labels).
//   tw_mbox_kmreg_isw       cpuif_req_is_wr is 1 (ast_mbox_kmreg_wr_req; decoded_req_is_wr of
//                           ast_mbox_kmreg_wd_strb is the same net, :279).
//   tw_mbox_kmreg_addr8     a request at address 0x08 (ast_mbox_kmreg_idle_addr).
//   tw_mbox_kmreg_wdsel     decoded_reg_strb.KM_WRITE_DATA is 1 (ast_mbox_kmreg_wd_strb).

`include "ocah_fv_macros.svh"

module sep_km_mbox_props (
  input logic       warm_seen_i,
  input logic       sep_aw_is_reg_block_i,
  input logic       sep_aw_is_write_data_i,
  input logic       sep_fifo_aw_handshake_i,
  input logic       sep_ar_is_reg_block_i,
  input logic       sep_ar_is_read_data_i,
  input logic       sep_fifo_ar_handshake_i,
  input logic       kmreg_req_masked_i,
  input logic       kmreg_req_is_wr_i,
  input logic [4:0] kmreg_addr_i,
  input logic       kmreg_wd_strb_i,
  input logic       kmreg_dec_is_wr_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_mbox_sep_aw_route, sep_aw_is_reg_block_i || sep_aw_is_write_data_i)
    `OCAH_FV_ASSERT_I(ast_mbox_sep_ar_route, sep_ar_is_reg_block_i || sep_ar_is_read_data_i)

    `OCAH_FV_ASSERT_I(tw_mbox_sep_aw_hs, !sep_fifo_aw_handshake_i)
    `OCAH_FV_ASSERT_I(tw_mbox_sep_aw_reg, sep_aw_is_reg_block_i)
    `OCAH_FV_ASSERT_I(tw_mbox_sep_aw_data, sep_aw_is_write_data_i)
    `OCAH_FV_ASSERT_I(tw_mbox_sep_ar_hs, !sep_fifo_ar_handshake_i)
    `OCAH_FV_ASSERT_I(tw_mbox_sep_ar_reg, sep_ar_is_reg_block_i)
    `OCAH_FV_ASSERT_I(tw_mbox_sep_ar_data, sep_ar_is_read_data_i)

    `OCAH_FV_ASSERT_I(ast_mbox_kmreg_wr_req, !kmreg_req_is_wr_i || kmreg_req_masked_i)
    `OCAH_FV_ASSERT_I(ast_mbox_kmreg_idle_addr, kmreg_req_masked_i || (kmreg_addr_i == 5'h0))
    `OCAH_FV_ASSERT_I(ast_mbox_kmreg_wd_strb, !kmreg_wd_strb_i || kmreg_dec_is_wr_i)

    `OCAH_FV_ASSERT_I(tw_mbox_kmreg_req, !(warm_seen_i && kmreg_req_masked_i))
    `OCAH_FV_ASSERT_I(tw_mbox_kmreg_isw, !(warm_seen_i && kmreg_req_is_wr_i))
    `OCAH_FV_ASSERT_I(tw_mbox_kmreg_addr8, !(warm_seen_i && kmreg_req_masked_i &&
                                             (kmreg_addr_i == 5'h8)))
    `OCAH_FV_ASSERT_I(tw_mbox_kmreg_wdsel, !(warm_seen_i && kmreg_wd_strb_i))
  end
  // verilog_format: on
`endif

endmodule : sep_km_mbox_props
