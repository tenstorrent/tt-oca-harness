// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_syscsr_outremap.sby: the AP output-remap demux and its 16
// output_remap_reg instances, with the parameters and connections of gen_ap_output_remap_reg in
// hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv. The STEE copy is the same text
// with NUM_STEE_OUTPUT_REMAP_REGIONS (16) and STEE_REMAP_SEL_W (4) in place of
// NUM_AP_OUTPUT_REMAP_REGIONS (16) and AP_REMAP_SEL_W (4) (sep_pkg) and OUTPUT_REMAP_SIZE 0x8 for
// both (hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv), so this top stands for both. The demux slave
// request is a free input; in sep_system_csr it comes from prim_axil_addr_demux, which a free
// input over-approximates. hwif_out goes nowhere else in this block. Only assumption: rst_ni low
// in the first cycle.

`include "ocah_fv_macros.svh"

module sep_syscsr_outremap_sby_top (
  input  logic                                                     clk_i,
  input  logic                                                     rst_ni,
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  slv_req_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t slv_resp_o
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)
`endif

  localparam int unsigned ApRemapSelStartIdx = $clog2(
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_SIZE
  );
  localparam int unsigned ApRemapSelEndIdx = ApRemapSelStartIdx + sep_pkg::AP_REMAP_SEL_W - 1;
  localparam int unsigned N = sep_pkg::NUM_AP_OUTPUT_REMAP_REGIONS;

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [N-1:0] ap_output_remap_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [N-1:0] ap_output_remap_resps;
  output_remap_reg_pkg::output_remap__out_t ap_output_remap_reg_ctrl_o [N-1:0];

  axi_lite_demux #(
    .aw_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_w_chan_t),
    .b_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_r_chan_t),
    .axi_req_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axi_resp_t  (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .NoMstPorts  (sep_pkg::NUM_AP_OUTPUT_REMAP_REGIONS),
    .MaxTrans    (1),
    .FallThrough (1'b0),
    .SpillAw     (1'b1),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b1),
    .SpillR      (1'b0)
  ) u_ap_output_remap_axil_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .slv_req_i       (slv_req_i),
    .slv_aw_select_i (slv_req_i.aw.addr[ApRemapSelEndIdx:ApRemapSelStartIdx]),
    .slv_ar_select_i (slv_req_i.ar.addr[ApRemapSelEndIdx:ApRemapSelStartIdx]),
    .slv_resp_o      (slv_resp_o),
    .mst_reqs_o      (ap_output_remap_reqs),
    .mst_resps_i     (ap_output_remap_resps)
  );

  for (genvar i = 0; i < N; i++) begin : gen_ap_output_remap_reg
    output_remap_reg u_ap_output_remap_reg (
      .clk            (clk_i),
      .arst_n         (rst_ni),
      .s_axil_awready (ap_output_remap_resps[i].aw_ready),
      .s_axil_awvalid (ap_output_remap_reqs[i].aw_valid),
      .s_axil_awaddr  ({1'b0, ap_output_remap_reqs[i].aw.addr[2:0]}),
      .s_axil_awprot  (ap_output_remap_reqs[i].aw.prot),
      .s_axil_wready  (ap_output_remap_resps[i].w_ready),
      .s_axil_wvalid  (ap_output_remap_reqs[i].w_valid),
      .s_axil_wdata   (ap_output_remap_reqs[i].w.data),
      .s_axil_wstrb   (ap_output_remap_reqs[i].w.strb),
      .s_axil_bready  (ap_output_remap_reqs[i].b_ready),
      .s_axil_bvalid  (ap_output_remap_resps[i].b_valid),
      .s_axil_bresp   (ap_output_remap_resps[i].b.resp),
      .s_axil_arready (ap_output_remap_resps[i].ar_ready),
      .s_axil_arvalid (ap_output_remap_reqs[i].ar_valid),
      .s_axil_araddr  ({1'b0, ap_output_remap_reqs[i].ar.addr[2:0]}),
      .s_axil_arprot  (ap_output_remap_reqs[i].ar.prot),
      .s_axil_rready  (ap_output_remap_reqs[i].r_ready),
      .s_axil_rvalid  (ap_output_remap_resps[i].r_valid),
      .s_axil_rdata   (ap_output_remap_resps[i].r.data),
      .s_axil_rresp   (ap_output_remap_resps[i].r.resp),
      .hwif_out       (ap_output_remap_reg_ctrl_o[i])
    );
  end

  logic [N-1:0] arvalid, arready, awvalid, awready, wvalid, wready, rvalid, bvalid;
  logic [N-1:0] awheld, wheld;
  for (genvar i = 0; i < N; i++) begin : gen_taps
    assign arvalid[i] = ap_output_remap_reqs[i].ar_valid;
    assign arready[i] = ap_output_remap_resps[i].ar_ready;
    assign awvalid[i] = ap_output_remap_reqs[i].aw_valid;
    assign awready[i] = ap_output_remap_resps[i].aw_ready;
    assign wvalid[i]  = ap_output_remap_reqs[i].w_valid;
    assign wready[i]  = ap_output_remap_resps[i].w_ready;
    assign rvalid[i]  = ap_output_remap_resps[i].r_valid;
    assign bvalid[i]  = ap_output_remap_resps[i].b_valid;
    assign awheld[i]  = gen_ap_output_remap_reg[i].u_ap_output_remap_reg.axil_awvalid;
    assign wheld[i]   = gen_ap_output_remap_reg[i].u_ap_output_remap_reg.axil_wvalid;
  end

  sep_syscsr_demux_props #(
    .N(N)
  ) u_sep_syscsr_demux_props (
    .arvalid_i (arvalid),
    .arready_i (arready),
    .awvalid_i (awvalid),
    .awready_i (awready),
    .wvalid_i  (wvalid),
    .wready_i  (wready),
    .rvalid_i  (rvalid),
    .bvalid_i  (bvalid),
    .awheld_i  (awheld),
    .wheld_i   (wheld)
  );

endmodule : sep_syscsr_outremap_sby_top
