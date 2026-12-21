// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// drbg_axis_edn_adapter (hw/ip/drbg/rtl/drbg_axis_edn_adapter.sv) as the SEP entropy-pool
// adapter u_axis_edn_pool_s3c_scan in sep_crypto, with one endpoint. clear_i is the TRNG reset
// net that also drives sep_entropy_fifo.entropy_clear_i, and edn_rsp_o[0] is
// sep_entropy_fifo.edn_rsp_i, so ast_pool_no_ack_during_clear backs a sep_entropy_fifo coverage
// exclusion; the other labels back exclusions of the adapter instance.
//   ast_pool_no_ack_during_clear     edn_ack and clear_i are never both 1.
//   ast_pool_gnt_eq_push_terms       arb_gnt[0] equals ep_live[0] && stage_rready in every cycle:
//                                    with one requester the arbiter grant is req_i[0] & ready_i
//                                    (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/
//                                    prim_arbiter_ppc.sv:60-64), arb_req[0] needs ep_live[0] and
//                                    stage_rready is arb_valid && stage_rvalid
//                                    (hw/ip/drbg/rtl/drbg_axis_edn_adapter.sv:158-159,191,194).
//   ast_pool_no_ep_ack_during_flush  ep_ack[0] and ep_flush[0] are never both 1: edn_ack_sm is
//                                    enabled by !ep_flush[0] and drives ack_o to 0 while disabled
//                                    (hw/ip/drbg/rtl/drbg_axis_edn_adapter.sv:178,219,229;
//                                    vendor/lowRISC/opentitan/upstream/hw/ip/edn/rtl/
//                                    edn_ack_sm.sv:86-95,107-115).
// Each twin must fail: its counterexample shows the term rises or falls in this model.
//   tw_pool_ack                      edn_ack rises.
//   tw_pool_push                     ep_push[0] rises.
//   tw_pool_live                     ep_live[0] falls.
//   tw_pool_ep_flush                 ep_flush[0] rises.

`include "ocah_fv_macros.svh"

module sep_pool_edn_adapter_props (
  input logic clk_i,
  input logic rst_ni,
  input logic clear_i,
  input logic edn_ack_i,
  input logic arb_gnt_i,
  input logic ep_live_i,
  input logic stage_rready_i,
  input logic ep_push_i,
  input logic ep_ack_i,
  input logic ep_flush_i
);

`ifdef FORMAL
  // verilog_format: off
  `OCAH_FV_ASSERT(ast_pool_no_ack_during_clear, !(edn_ack_i && clear_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_pool_gnt_eq_push_terms, arb_gnt_i == (ep_live_i && stage_rready_i), clk_i,
                  rst_ni)
  `OCAH_FV_ASSERT(ast_pool_no_ep_ack_during_flush, !(ep_ack_i && ep_flush_i), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_pool_ack, !edn_ack_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_pool_push, !ep_push_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_pool_live, ep_live_i, clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_pool_ep_flush, !ep_flush_i, clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_pool_edn_adapter_props
