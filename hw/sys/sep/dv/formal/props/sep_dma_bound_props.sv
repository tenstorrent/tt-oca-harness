// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// secure_dma out-of-bound checks inside sep_dma_wrap (vendor/lowRISC/opentitan/upstream/hw/ip/dma/
// rtl/secure_dma.sv:925-929 for the destination, :938-942 for the source). Each check is the OR of
//   term 1  addr > limit
//   term 2  addr < base
//   term 3  (SYS_ADDR_WIDTH'(addr) + SYS_ADDR_WIDTH'(chunk_data_size)) > SYS_ADDR_WIDTH'(limit)
// with addr = DST_ADDR_LO or SRC_ADDR_LO, and base and limit the captured enabled memory range
// (control_q). The register fields and the captured range are 32 bits wide
// (secure_dma_reg_pkg.sv, secure_dma_pkg.sv:63-65) and SYS_ADDR_WIDTH is 64
// (secure_dma_pkg.sv:112), so the sum in term 3 does not wrap and term 1 implies term 3.
//
// The ports have the 32-bit widths of the RTL operands, and the terms below are the RTL terms,
// casts included, in the order urg numbers them. The asserts are checked at every clk_i posedge
// with rst_ni high.
//   ast_dma_bound_dst_923           destination [1 0 0] never occurs.
//   ast_dma_bound_src_936           source [1 0 0] never occurs.
// Each tw_ twin asserts that a vector never occurs and must fail; together they show every term
// takes both values in this model.
//   tw_dma_bound_<side>_above_limit     term 1 with term 2 0 occurs ([1 0 1]).
//   tw_dma_bound_<side>_below_base      term 2 occurs.
//   tw_dma_bound_<side>_end_past_limit  [0 0 1] occurs: term 3 without term 1.
//   tw_dma_bound_<side>_in_range        [0 0 0] occurs.

`include "ocah_fv_macros.svh"

module sep_dma_bound_props
  import secure_dma_pkg::*;
(
  input logic        clk_i,
  input logic        rst_ni,
  input logic [31:0] dst_addr_i,
  input logic [31:0] src_addr_i,
  input logic [31:0] chunk_size_i,
  input logic [31:0] range_base_i,
  input logic [31:0] range_limit_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)

  logic dst_t1, dst_t2, dst_t3, src_t1, src_t2, src_t3;

  assign dst_t1 = dst_addr_i > range_limit_i;
  assign dst_t2 = dst_addr_i < range_base_i;
  assign dst_t3 = (SYS_ADDR_WIDTH'(dst_addr_i) +
                   SYS_ADDR_WIDTH'(chunk_size_i)) >
                   SYS_ADDR_WIDTH'(range_limit_i);
  assign src_t1 = src_addr_i > range_limit_i;
  assign src_t2 = src_addr_i < range_base_i;
  assign src_t3 = (SYS_ADDR_WIDTH'(src_addr_i) +
                   SYS_ADDR_WIDTH'(chunk_size_i)) >
                   SYS_ADDR_WIDTH'(range_limit_i);

  // verilog_format: off
  `OCAH_FV_ASSERT(ast_dma_bound_dst_923, !(dst_t1 && !dst_t2 && !dst_t3), clk_i, rst_ni)
  `OCAH_FV_ASSERT(ast_dma_bound_src_936, !(src_t1 && !src_t2 && !src_t3), clk_i, rst_ni)

  `OCAH_FV_ASSERT(tw_dma_bound_dst_above_limit,    !(dst_t1 && !dst_t2),            clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_bound_dst_below_base,     !dst_t2,                         clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_bound_dst_end_past_limit, !(!dst_t1 && !dst_t2 && dst_t3), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_bound_dst_in_range,       !(!dst_t1 && !dst_t2 && !dst_t3), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_bound_src_above_limit,    !(src_t1 && !src_t2),            clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_bound_src_below_base,     !src_t2,                         clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_bound_src_end_past_limit, !(!src_t1 && !src_t2 && src_t3), clk_i, rst_ni)
  `OCAH_FV_ASSERT(tw_dma_bound_src_in_range,       !(!src_t1 && !src_t2 && !src_t3), clk_i, rst_ni)
  // verilog_format: on
`endif

endmodule : sep_dma_bound_props
