// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// drbg_axis_edn_adapter (hw/ip/drbg/rtl/drbg_axis_edn_adapter.sv) as the SEP crypto adapter
// u_axis_edn_crypto_s3c_scan in sep_crypto, with four endpoints
// (hw/sys/sep/rtl/sep_crypto.sv:928-940, hw/sys/sep/rtl/sep_crypto_pkg.sv:156). Each label backs
// a coverage exclusion of that instance.
//   ast_cryedn_gnt_needs_live_<k>  arb_gnt[k] is 1 only with ep_live[k], k = 0..3. The arbiter
//                                  grant is ready_i ? winner : 0 and the winner is the lowest set
//                                  bit of a subset of req_i
//                                  (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/
//                                  prim_arbiter_ppc.sv:74-85, prim_leading_one_ppc.sv:30), and
//                                  arb_req[k] needs ep_live[k]
//                                  (hw/ip/drbg/rtl/drbg_axis_edn_adapter.sv:191,194).
// Each twin must fail: its counterexample shows the term rises or falls in this model.
//   tw_cryedn_gnt_<k>              arb_gnt[k] rises.
//   tw_cryedn_live_<k>             ep_live[k] falls.

`include "ocah_fv_macros.svh"

module sep_crypto_edn_adapter_props (
  input logic       clk_i,
  input logic       rst_ni,
  input logic [3:0] arb_gnt_i,
  input logic [3:0] ep_live_i
);

`ifdef FORMAL
  // verilog_format: off
  `OCAH_FV_ASSERT(ast_cryedn_gnt_needs_live_0, !(arb_gnt_i[0] && !ep_live_i[0]), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_cryedn_gnt_needs_live_1, !(arb_gnt_i[1] && !ep_live_i[1]), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_cryedn_gnt_needs_live_2, !(arb_gnt_i[2] && !ep_live_i[2]), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_cryedn_gnt_needs_live_3, !(arb_gnt_i[3] && !ep_live_i[3]), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_cryedn_gnt_0, !arb_gnt_i[0], clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_cryedn_gnt_1, !arb_gnt_i[1], clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_cryedn_gnt_2, !arb_gnt_i[2], clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_cryedn_gnt_3, !arb_gnt_i[3], clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_cryedn_live_0, ep_live_i[0], clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_cryedn_live_1, ep_live_i[1], clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_cryedn_live_2, ep_live_i[2], clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_cryedn_live_3, ep_live_i[3], clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_crypto_edn_adapter_props
