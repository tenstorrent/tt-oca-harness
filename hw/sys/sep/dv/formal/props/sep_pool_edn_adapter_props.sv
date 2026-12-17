// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// drbg_axis_edn_adapter (hw/ip/drbg/rtl/drbg_axis_edn_adapter.sv) as the SEP entropy-pool
// adapter u_axis_edn_pool_s3c_scan in sep_crypto, with one endpoint. clear_i is the TRNG reset
// net that also drives sep_entropy_fifo.entropy_clear_i, and edn_rsp_o[0] is
// sep_entropy_fifo.edn_rsp_i, so the label backs a sep_entropy_fifo coverage exclusion.
//   ast_pool_no_ack_during_clear  edn_ack and clear_i are never both 1.
// The twin must fail: its counterexample shows edn_ack rises in this model.
//   tw_pool_ack                   edn_ack rises.

`include "ocah_fv_macros.svh"

module sep_pool_edn_adapter_props (
  input logic clk_i,
  input logic rst_ni,
  input logic clear_i,
  input logic edn_ack_i
);

`ifdef FORMAL
  // verilog_format: off
  `OCAH_FV_ASSERT(ast_pool_no_ack_during_clear, !(edn_ack_i && clear_i), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_pool_ack, !edn_ack_i, clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_pool_edn_adapter_props
