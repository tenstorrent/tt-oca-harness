// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_syscsr_scratchwarm.sby: the warm scratch register bank of sep_system_csr with
// its access path and the SEP reset logic that drives both of its resets.
//   u_rst_warm_sync, u_scratch_warm_axil_demux, u_scratch_warm_err_slv, u_bank
//       wired as hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:853-929 wires
//       u_rst_warm_sync, u_scratch_warm_axil_demux, u_scratch_warm_err_slv and
//       u_sep_scratch_reg_warm: the demux (MaxTrans 1) and the SLVERR slave reset on rst_ni, the
//       bank resets on rst_warm_ni (sep_system_csr.sv:906). The demux slave request is a free
//       input; in sep_system_csr it comes from the system CSR demux, which a free input
//       over-approximates.
//   u_sep_reset_sync, u_sep_cpu_rst_and, u_sep_cpu_rst_scan_bypass
//       the cells of hw/sys/sep/rtl/sep_reset_ctrl.sv:89-102 and :476-484 that drive the two
//       resets: hw/sys/sep/rtl/sep.sv:1040-1041 connects rst_ni to sep_reset_n and rst_warm_ni
//       to sep_cpu_reset_n. rst_warm_ni is sep_reset_n AND wdt_rst_ni, or scan_rst_ni in test mode.
//       sep_reset_mux_ni (the reset before the synchronizer), wdt_rst_ni, scan_rst_ni and
//       test_en_i are free in every cycle, so the warm reset asserts and releases at any step
//       while rst_ni stays released, and asserts whenever rst_ni asserts.
// With SCRW_FREE_WARM defined, rst_warm_ni is a free input instead, independent of rst_ni, and
// rst_ni comes from the same free synchronizer. That build has the free-warm twins only.
// No assumption. rst_seen is set at the first clock edge that samples rst_ni and rst_warm_ni both
// low: after that edge every flop with a reset has its reset value. Each check runs from then on.

module sep_syscsr_scratchwarm_sby_top (
  input  logic                                                      clk_i,
  input  logic                                                      sep_reset_mux_ni,
  input  logic                                                      wdt_rst_ni,
  input  logic                                                      scan_rst_ni,
  input  logic                                                      test_en_i,
`ifdef SCRW_FREE_WARM
  input  logic                                                      free_warm_ni,
`endif
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  slv_req_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t slv_resp_o
);

  //=========================================================================
  // Resets (sep_reset_ctrl.sv)
  //=========================================================================
  logic rst_n, rst_warm_n, cpu_func_rst_n;

  prim_sync_reset #(
    .WIDTH(2)
  ) u_sep_reset_sync (
    .clk_i       (clk_i),
    .rst_ni      (sep_reset_mux_ni),
    .test_mode_i (test_en_i),
    .scan_rst_ni (scan_rst_ni),
    .sync_rst_no (rst_n)
  );

`ifdef SCRW_FREE_WARM
  assign cpu_func_rst_n = 1'b1;
  assign rst_warm_n = free_warm_ni;
`else
  prim_and2 #(
    .Width(1)
  ) u_sep_cpu_rst_and (
    .in0_i (rst_n),
    .in1_i (wdt_rst_ni),
    .out_o (cpu_func_rst_n)
  );

  prim_rst_mux2_hf_n u_sep_cpu_rst_scan_bypass (
    .rst0_ni(cpu_func_rst_n),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (rst_warm_n)
  );
`endif

  logic rst_seen = 1'b0;
  always @(posedge clk_i) if (!rst_n && !rst_warm_n) rst_seen <= 1'b1;

  //=========================================================================
  // Warm scratch access path (sep_system_csr.sv)
  //=========================================================================
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t bank_req, err_req;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t bank_resp, err_resp;
  sep_scratch_reg_pkg::sep_scratch__out_t                     hwif_out_warm;
  logic                                                       rst_warm_sync_n;

  prim_flop_2sync #(
    .Width(1)
  ) u_rst_warm_sync (
    .clk_i  (clk_i),
    .rst_ni (rst_n),
    .d_i    (rst_warm_n),
    .q_o    (rst_warm_sync_n)
  );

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
  ) u_scratch_warm_axil_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_n),
    .slv_req_i       (slv_req_i),
    .slv_resp_o      (slv_resp_o),
    .slv_aw_select_i (!rst_warm_sync_n),
    .slv_ar_select_i (!rst_warm_sync_n),
    .mst_reqs_o      ({err_req, bank_req}),
    .mst_resps_i     ({err_resp, bank_resp})
  );

  prim_axi_lite_err_slv #(
    .AXI_ADDR_WIDTH (sep_pkg::SEP_SYSTEM_PERIPHERALS_SYSTEM_CSR_AXI_LITE_ADDR_WIDTH),
    .AXI_DATA_WIDTH (sep_pkg::SEP_SYSTEM_PERIPHERALS_SYSTEM_CSR_AXI_LITE_DATA_WIDTH),
    .axil_req_t     (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axil_resp_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .RESP           (axi_pkg::RESP_SLVERR),
    .RESP_WIDTH     (64),
    .RESP_DATA      ('0)
  ) u_scratch_warm_err_slv (
    .clk_i       (clk_i),
    .rst_ni      (rst_n),
    .axil_req_i  (err_req),
    .axil_resp_o (err_resp)
  );

  sep_scratch_reg u_bank (
    .clk            (clk_i),
    .arst_n         (rst_warm_n),
    .s_axil_awready (bank_resp.aw_ready),
    .s_axil_awvalid (bank_req.aw_valid),
    .s_axil_awaddr  (bank_req.aw.addr[sep_scratch_reg_pkg::SEP_SCRATCH_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_awprot  (bank_req.aw.prot),
    .s_axil_wready  (bank_resp.w_ready),
    .s_axil_wvalid  (bank_req.w_valid),
    .s_axil_wdata   (bank_req.w.data),
    .s_axil_wstrb   (bank_req.w.strb),
    .s_axil_bready  (bank_req.b_ready),
    .s_axil_bvalid  (bank_resp.b_valid),
    .s_axil_bresp   (bank_resp.b.resp),
    .s_axil_arready (bank_resp.ar_ready),
    .s_axil_arvalid (bank_req.ar_valid),
    .s_axil_araddr  (bank_req.ar.addr[sep_scratch_reg_pkg::SEP_SCRATCH_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_arprot  (bank_req.ar.prot),
    .s_axil_rready  (bank_req.r_ready),
    .s_axil_rvalid  (bank_resp.r_valid),
    .s_axil_rdata   (bank_resp.r.data),
    .s_axil_rresp   (bank_resp.r.resp),
    .hwif_out       (hwif_out_warm)
  );

  sep_syscsr_scratchwarm_props u_props (
    .clk_i       (clk_i),
    .seen_i      (rst_seen),
    .rst_ni      (rst_n),
    .rst_warm_ni (rst_warm_n),
    .arvalid_i   (bank_req.ar_valid),
    .arready_i   (bank_resp.ar_ready),
    .wvalid_i    (bank_req.w_valid),
    .wready_i    (bank_resp.w_ready),
    .busy_i      (u_bank.axil_arvalid || u_bank.axil_awvalid || u_bank.axil_wvalid ||
                  (u_bank.axil_n_in_flight != '0))
  );

endmodule : sep_syscsr_scratchwarm_sby_top
