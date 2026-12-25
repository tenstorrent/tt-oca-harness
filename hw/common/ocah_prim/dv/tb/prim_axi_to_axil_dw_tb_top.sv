// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// prim_axi_to_axil_dw IP-level testbench top for the cocotb flow.
//
// One 64-bit AXI to 32-bit AXI-Lite converter with room for eight writes. The write channels of
// the AXI port (s_*) and of the AXI-Lite port (m_*) are driven from cocotb, which so decides when
// each narrow write is accepted and answered and when a response is taken. Every AW is an INCR
// burst marked modifiable, and the read channels are idle.

`timescale 1ns / 1ps

`include "axi/typedef.svh"

module prim_axi_to_axil_dw_tb_top (
  input  wire        clk,
  input  wire        rst_n,

  input  wire        s_awvalid,
  input  wire [3:0]  s_awid,
  input  wire [31:0] s_awaddr,
  input  wire [7:0]  s_awlen,
  input  wire [2:0]  s_awsize,
  output wire        s_awready,

  input  wire        s_wvalid,
  input  wire        s_wlast,
  output wire        s_wready,

  output wire        s_bvalid,
  output wire [3:0]  s_bid,
  output wire [1:0]  s_bresp,
  input  wire        s_bready,

  output wire        m_awvalid,
  output wire [31:0] m_awaddr,
  input  wire        m_awready,

  output wire        m_wvalid,
  input  wire        m_wready,

  input  wire        m_bvalid,
  input  wire [1:0]  m_bresp,
  output wire        m_bready
);

  typedef logic [31:0] addr_t;
  typedef logic [3:0] id_t;
  typedef logic user_t;

  `AXI_TYPEDEF_ALL(wide, addr_t, id_t, logic [63:0], logic [7:0], user_t)
  `AXI_TYPEDEF_ALL(narrow, addr_t, id_t, logic [31:0], logic [3:0], user_t)
  `AXI_LITE_TYPEDEF_ALL(lite, addr_t, logic [31:0], logic [3:0])

  wide_req_t  slv_req;
  wide_resp_t slv_resp;
  lite_req_t  mst_req;
  lite_resp_t mst_resp;

  always_comb begin
    slv_req          = '0;
    slv_req.aw.id    = s_awid;
    slv_req.aw.addr  = s_awaddr;
    slv_req.aw.len   = s_awlen;
    slv_req.aw.size  = s_awsize;
    slv_req.aw.burst = axi_pkg::BURST_INCR;
    slv_req.aw.cache = axi_pkg::CACHE_MODIFIABLE;
    slv_req.aw_valid = s_awvalid;
    slv_req.w.strb   = '1;
    slv_req.w.last   = s_wlast;
    slv_req.w_valid  = s_wvalid;
    slv_req.b_ready  = s_bready;

    mst_resp          = '0;
    mst_resp.aw_ready = m_awready;
    mst_resp.w_ready  = m_wready;
    mst_resp.b_valid  = m_bvalid;
    mst_resp.b.resp   = m_bresp;
  end

  assign s_awready = slv_resp.aw_ready;
  assign s_wready  = slv_resp.w_ready;
  assign s_bvalid  = slv_resp.b_valid;
  assign s_bid     = slv_resp.b.id;
  assign s_bresp   = slv_resp.b.resp;
  assign m_awvalid = mst_req.aw_valid;
  assign m_awaddr  = mst_req.aw.addr;
  assign m_wvalid  = mst_req.w_valid;
  assign m_bready  = mst_req.b_ready;

  prim_axi_to_axil_dw #(
    .AXI_DATA_WIDTH  (64),
    .AXIL_DATA_WIDTH (32),
    .ADDR_WIDTH      (32),
    .ID_WIDTH        (4),
    .USER_WIDTH      (1),
    .MAX_READS       (8),
    .MAX_WRITE_TXNS  (8),
    .MAX_READ_TXNS   (8),
    .FALL_THROUGH    (1'b0),
    .aw_chan_t       (wide_aw_chan_t),
    .ar_chan_t       (wide_ar_chan_t),
    .b_chan_t        (wide_b_chan_t),
    .axi_w_chan_t    (wide_w_chan_t),
    .axi_r_chan_t    (wide_r_chan_t),
    .narrow_w_chan_t (narrow_w_chan_t),
    .narrow_r_chan_t (narrow_r_chan_t),
    .axi_req_t       (wide_req_t),
    .axi_resp_t      (wide_resp_t),
    .narrow_req_t    (narrow_req_t),
    .narrow_resp_t   (narrow_resp_t),
    .axil_req_t      (lite_req_t),
    .axil_resp_t     (lite_resp_t)
  ) u_dut (
    .clk_i      (clk),
    .rst_ni     (rst_n),
    .slv_req_i  (slv_req),
    .slv_resp_o (slv_resp),
    .mst_req_o  (mst_req),
    .mst_resp_i (mst_resp)
  );

endmodule
