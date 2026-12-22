// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_syscsr_aliasremap.sby: the local-master alias-remap demux and
// its 16 alias_remap_reg instances, with the parameters and connections of
// hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv (MaxTrans 1). The demux slave
// request is a free input; in sep_system_csr it comes from prim_axil_addr_demux, which a free
// input over-approximates. hwif_out goes nowhere else in this block. Only assumption: rst_ni low
// in the first cycle.

`include "ocah_fv_macros.svh"

module sep_syscsr_aliasremap_sby_top (
  input  logic                                                     clk_i,
  input  logic                                                     rst_ni,
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  slv_req_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t slv_resp_o
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)
`endif

  localparam int unsigned AliasRemapSelStartIdx = $clog2(
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_SIZE
  );
  localparam int unsigned AliasRemapSelEndIdx =
      AliasRemapSelStartIdx + sep_pkg::ALIAS_REMAP_SEL_W - 1;
  localparam int unsigned N = sep_pkg::NUM_LOCAL_MASTER_ALIAS_REMAP_REGIONS;

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [N-1:0] local_master_aR_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [N-1:0] local_master_aR_resps;
  alias_remap_reg_pkg::alias_remap__out_t local_masters_alias_remap_reg_ctrl_o [N-1:0];

  axi_lite_demux #(
    .aw_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_w_chan_t),
    .b_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_r_chan_t),
    .axi_req_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axi_resp_t  (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .NoMstPorts  (sep_pkg::NUM_LOCAL_MASTER_ALIAS_REMAP_REGIONS),
    .MaxTrans    (1),
    .FallThrough (1'b0),
    .SpillAw     (1'b1),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b1),
    .SpillR      (1'b0)
  ) u_local_master_alias_remap_axil_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .slv_req_i       (slv_req_i),
    .slv_aw_select_i (slv_req_i.aw.addr[AliasRemapSelEndIdx:AliasRemapSelStartIdx]),
    .slv_ar_select_i (slv_req_i.ar.addr[AliasRemapSelEndIdx:AliasRemapSelStartIdx]),
    .slv_resp_o      (slv_resp_o),
    .mst_reqs_o      (local_master_aR_reqs),
    .mst_resps_i     (local_master_aR_resps)
  );

  for (genvar i = 0; i < N; i++) begin : gen_local_master_alias_remap_reg
    alias_remap_reg u_local_masters_alias_remap_reg (
      .clk            (clk_i),
      .arst_n         (rst_ni),
      .s_axil_awready (local_master_aR_resps[i].aw_ready),
      .s_axil_awvalid (local_master_aR_reqs[i].aw_valid),
      .s_axil_awaddr  (local_master_aR_reqs[i].aw.addr[4:0]),
      .s_axil_awprot  (local_master_aR_reqs[i].aw.prot),
      .s_axil_wready  (local_master_aR_resps[i].w_ready),
      .s_axil_wvalid  (local_master_aR_reqs[i].w_valid),
      .s_axil_wdata   (local_master_aR_reqs[i].w.data),
      .s_axil_wstrb   (local_master_aR_reqs[i].w.strb),
      .s_axil_bready  (local_master_aR_reqs[i].b_ready),
      .s_axil_bvalid  (local_master_aR_resps[i].b_valid),
      .s_axil_bresp   (local_master_aR_resps[i].b.resp),
      .s_axil_arready (local_master_aR_resps[i].ar_ready),
      .s_axil_arvalid (local_master_aR_reqs[i].ar_valid),
      .s_axil_araddr  (local_master_aR_reqs[i].ar.addr[4:0]),
      .s_axil_arprot  (local_master_aR_reqs[i].ar.prot),
      .s_axil_rready  (local_master_aR_reqs[i].r_ready),
      .s_axil_rvalid  (local_master_aR_resps[i].r_valid),
      .s_axil_rdata   (local_master_aR_resps[i].r.data),
      .s_axil_rresp   (local_master_aR_resps[i].r.resp),
      .hwif_out       (local_masters_alias_remap_reg_ctrl_o[i])
    );
  end

  logic [N-1:0] arvalid, arready, awvalid, awready, wvalid, wready, rvalid, bvalid;
  logic [N-1:0] awheld, wheld;
  for (genvar i = 0; i < N; i++) begin : gen_taps
    assign arvalid[i] = local_master_aR_reqs[i].ar_valid;
    assign arready[i] = local_master_aR_resps[i].ar_ready;
    assign awvalid[i] = local_master_aR_reqs[i].aw_valid;
    assign awready[i] = local_master_aR_resps[i].aw_ready;
    assign wvalid[i]  = local_master_aR_reqs[i].w_valid;
    assign wready[i]  = local_master_aR_resps[i].w_ready;
    assign rvalid[i]  = local_master_aR_resps[i].r_valid;
    assign bvalid[i]  = local_master_aR_resps[i].b_valid;
    assign awheld[i]  = gen_local_master_alias_remap_reg[i].u_local_masters_alias_remap_reg.axil_awvalid;
    assign wheld[i]   = gen_local_master_alias_remap_reg[i].u_local_masters_alias_remap_reg.axil_wvalid;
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

endmodule : sep_syscsr_aliasremap_sby_top
