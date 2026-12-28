// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// prim_refclk_count_w_cdc IP-level testbench top for the cocotb flow.
//
// One 64-bit counter, as the SMC and SEP instantiate it: counting always enabled, test mode
// off. Both clocks, the reset and the count-update port are driven from cocotb, and count
// is the counter's out_clk-domain readback.

`timescale 1ns / 1ps

module prim_refclk_count_w_cdc_tb_top (
  input  wire        refclk,
  input  wire        out_clk,
  input  wire        rst_n,
  input  wire        cnt_update,
  input  wire [63:0] cnt_update_value,
  output wire [63:0] count
);

  prim_refclk_count_w_cdc #(
    .REF_COUNT_WIDTH(64)
  ) u_dut (
    .refclk_i          (refclk),
    .prst_ni           (rst_n),
    .out_clk_i         (out_clk),
    .test_en_i         (1'b0),
    .scan_rst_ni       (1'b1),
    .cnt_en_i          (1'b1),
    .cnt_update_i      (cnt_update),
    .cnt_update_value_i(cnt_update_value),
    .count_o           (count)
  );

endmodule
