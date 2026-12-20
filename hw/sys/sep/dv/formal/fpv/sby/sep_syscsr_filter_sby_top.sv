// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_syscsr_filter.sby: two copies of one per-filter lock demux with its
// filter_ctrl_reg and its SLVERR error slave (sep_syscsr_filter_sby_chain), with the demux
// parameters (MaxTrans 1) and the demux, filter_ctrl_reg and error-slave connections of
// gen_outbound_filter_reg in hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv.
// gen_inbound_filter_reg is the same text with inbound_* names, and genvar f only indexes the
// arrays, so one copy stands for all 32 outbound and 16 inbound filters.
//   u_chain      the demux slave request is a free input and drives the demux directly, so an AW
//                can reach the demux while an earlier write of the entry waits for its B.
//                sep_syscsr_demux_props checks this copy.
//   u_thr_chain  the per-entry cc_stream_throttle (MaxNumPending 1) sits in front of the demux,
//                with the connections of u_outbound_filter_aw_throttle in sep_system_csr; the
//                throttle request is a free input. sep_syscsr_aw_throttle_props checks this copy.
// In sep_system_csr the request comes from the outbound (MaxTrans 16) or inbound (MaxTrans 1)
// filter demux, which a free input over-approximates. hwif_in (the filter status) is a free input,
// as the filter's status port is. Only assumption: rst_ni low in the first cycle.

`include "ocah_fv_macros.svh"

module sep_syscsr_filter_sby_chain (
  input  logic                                                      clk_i,
  input  logic                                                      rst_ni,
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  slv_req_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t slv_resp_o,
  input  filter_ctrl_reg_pkg::filter_ctrl__in_t                     filter_status_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  filter_reg_req_o,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t filter_reg_resp_o,
  output logic                                                      awheld_o,
  output logic                                                      wheld_o
);

  filter_ctrl_reg_pkg::filter_ctrl__out_t filter_ctrl_o;

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t filter_reg_req, locked_reg_req;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t filter_reg_resp, locked_reg_resp;

  wire filter_reg_aw_select = filter_ctrl_o.FILTER_CONFIG.locked.value &&
                             (slv_req_i.aw_valid || slv_req_i.w_valid);

  axi_lite_demux #(
    .aw_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_w_chan_t),
    .b_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_r_chan_t),
    .axi_req_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axi_resp_t  (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .NoMstPorts  (2),
    .MaxTrans    (1),
    .FallThrough (1'b0),
    .SpillAw     (1'b1),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b1),
    .SpillR      (1'b0)
  ) u_outbound_filter_axil_demux (
    .clk_i            (clk_i),
    .rst_ni           (rst_ni),
    .slv_req_i        (slv_req_i),
    .slv_resp_o       (slv_resp_o),
    .slv_aw_select_i  (filter_reg_aw_select),
    .slv_ar_select_i  (1'b0),
    .mst_reqs_o       ({locked_reg_req, filter_reg_req}),
    .mst_resps_i      ({locked_reg_resp, filter_reg_resp})
  );

  filter_ctrl_reg u_outbound_filter_reg (
    .clk            (clk_i),
    .arst_n         (rst_ni),
    .s_axil_awready (filter_reg_resp.aw_ready),
    .s_axil_awvalid (filter_reg_req.aw_valid),
    .s_axil_awaddr  (
        filter_reg_req.aw.addr[filter_ctrl_reg_pkg::FILTER_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_awprot  (filter_reg_req.aw.prot),
    .s_axil_wready  (filter_reg_resp.w_ready),
    .s_axil_wvalid  (filter_reg_req.w_valid),
    .s_axil_wdata   (filter_reg_req.w.data),
    .s_axil_wstrb   (filter_reg_req.w.strb),
    .s_axil_bready  (filter_reg_req.b_ready),
    .s_axil_bvalid  (filter_reg_resp.b_valid),
    .s_axil_bresp   (filter_reg_resp.b.resp),
    .s_axil_arready (filter_reg_resp.ar_ready),
    .s_axil_arvalid (filter_reg_req.ar_valid),
    .s_axil_araddr  (
        filter_reg_req.ar.addr[filter_ctrl_reg_pkg::FILTER_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_arprot  (filter_reg_req.ar.prot),
    .s_axil_rready  (filter_reg_req.r_ready),
    .s_axil_rvalid  (filter_reg_resp.r_valid),
    .s_axil_rdata   (filter_reg_resp.r.data),
    .s_axil_rresp   (filter_reg_resp.r.resp),
    .hwif_in        (filter_status_i),
    .hwif_out       (filter_ctrl_o)
  );

  prim_axi_lite_err_slv #(
    .AXI_ADDR_WIDTH (sep_pkg::SEP_SYSTEM_PERIPHERALS_SYSTEM_CSR_AXI_LITE_ADDR_WIDTH),
    .AXI_DATA_WIDTH (sep_pkg::SEP_SYSTEM_PERIPHERALS_SYSTEM_CSR_AXI_LITE_DATA_WIDTH),
    .axil_req_t     (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axil_resp_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .RESP           (axi_pkg::RESP_SLVERR),
    .RESP_WIDTH     (64),
    .RESP_DATA      ('0)
  ) u_err_slv (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .axil_req_i  (locked_reg_req),
    .axil_resp_o (locked_reg_resp)
  );

  assign filter_reg_req_o  = filter_reg_req;
  assign filter_reg_resp_o = filter_reg_resp;
  assign awheld_o          = u_outbound_filter_reg.axil_awvalid;
  assign wheld_o           = u_outbound_filter_reg.axil_wvalid;

endmodule : sep_syscsr_filter_sby_chain

module sep_syscsr_filter_sby_top (
  input  logic                                                      clk_i,
  input  logic                                                      rst_ni,
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  slv_req_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t slv_resp_o,
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  thr_req_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t thr_resp_o,
  input  filter_ctrl_reg_pkg::filter_ctrl__in_t                     filter_status_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)
`endif

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  filter_reg_req, thr_filter_reg_req;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t filter_reg_resp, thr_filter_reg_resp;
  logic awheld, wheld, thr_awheld, thr_wheld;

  sep_syscsr_filter_sby_chain u_chain (
    .clk_i             (clk_i),
    .rst_ni            (rst_ni),
    .slv_req_i         (slv_req_i),
    .slv_resp_o        (slv_resp_o),
    .filter_status_i   (filter_status_i),
    .filter_reg_req_o  (filter_reg_req),
    .filter_reg_resp_o (filter_reg_resp),
    .awheld_o          (awheld),
    .wheld_o           (wheld)
  );

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  thr_axil_req;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t thr_axil_resp;
  logic thr_aw_valid, thr_aw_ready;

  cc_stream_throttle #(
    .MaxNumPending(1)
  ) u_outbound_filter_aw_throttle (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .clr_i       (1'b0),
    .req_valid_i (thr_req_i.aw_valid),
    .req_valid_o (thr_aw_valid),
    .req_ready_i (thr_axil_resp.aw_ready),
    .req_ready_o (thr_aw_ready),
    .rsp_valid_i (thr_axil_resp.b_valid),
    .rsp_ready_i (thr_req_i.b_ready),
    .credit_i    (1'b1)
  );

  always_comb begin
    thr_axil_req          = thr_req_i;
    thr_axil_req.aw_valid = thr_aw_valid;
    thr_resp_o            = thr_axil_resp;
    thr_resp_o.aw_ready   = thr_aw_ready;
  end

  sep_syscsr_filter_sby_chain u_thr_chain (
    .clk_i             (clk_i),
    .rst_ni            (rst_ni),
    .slv_req_i         (thr_axil_req),
    .slv_resp_o        (thr_axil_resp),
    .filter_status_i   (filter_status_i),
    .filter_reg_req_o  (thr_filter_reg_req),
    .filter_reg_resp_o (thr_filter_reg_resp),
    .awheld_o          (thr_awheld),
    .wheld_o           (thr_wheld)
  );

  sep_syscsr_demux_props #(
    .N(1)
  ) u_sep_syscsr_demux_props (
    .arvalid_i (filter_reg_req.ar_valid),
    .arready_i (filter_reg_resp.ar_ready),
    .awvalid_i (filter_reg_req.aw_valid),
    .awready_i (filter_reg_resp.aw_ready),
    .wvalid_i  (filter_reg_req.w_valid),
    .wready_i  (filter_reg_resp.w_ready),
    .rvalid_i  (filter_reg_resp.r_valid),
    .bvalid_i  (filter_reg_resp.b_valid),
    .awheld_i  (awheld),
    .wheld_i   (wheld)
  );

  sep_syscsr_aw_throttle_props u_sep_syscsr_aw_throttle_props (
    .awvalid_i  (thr_filter_reg_req.aw_valid),
    .awready_i  (thr_filter_reg_resp.aw_ready),
    .thr_wait_i (thr_req_i.aw_valid && !thr_aw_valid)
  );

endmodule : sep_syscsr_filter_sby_top
