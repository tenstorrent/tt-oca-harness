// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_syscsr_scratchcold.sby: the cold scratch register bank of sep_system_csr
// with the address demux in front of it.
//   u_system_csr_addr_demux
//       prim_axil_addr_demux with the parameters and window table of
//       hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:152-221 (MAX_TRANS 16). It
//       holds the axi_lite_demux (FallThrough 0, SpillAw 1) whose write path keeps a W behind
//       its AW (vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv:245-266, 314-317).
//       Its slave request is a free input: in sep_system_csr it is the system CSR port, which a
//       free input over-approximates. The responses of the seven other windows are free inputs.
//   u_bank
//       sep_scratch_reg on window SEP_SCRATCH_COLD, wired as sep_system_csr.sv:823-848 wires
//       u_sep_scratch_reg_cold. The demux and the bank both reset on rst_ni
//       (sep_system_csr.sv:216, :825).
// With SCRC_FREE_BANK defined, the bank request is a free input instead of the demux output.
// That build has the free-bank twin only.
// rst_ni is free in every cycle. No assumption. rst_seen is set at the first clock edge that
// samples rst_ni low; each check runs from then on.
// The props read the W FIFO state of the demux (read and write pointer, count, memory, and the
// push and pop it accepts, gated as cc_fifo gates them), its AW lock and the AW spill register
// output by hierarchical reference. They only observe: no net of the design is driven or cut.
// The props module has no output port; its slot-valid register is clocked by clk_i and reset by
// rst_ni, the same clock and reset as the demux.

module sep_syscsr_scratchcold_sby_top (
  input  logic                                                          clk_i,
  input  logic                                                          rst_ni,
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t      slv_req_i,
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t     slv_resp_o,
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t
             [sep_pkg::SystemCsrDemuxPorts-1:0]                         win_resp_i,
`ifdef SCRC_FREE_BANK
  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t      free_bank_req_i,
`endif
  output sep_scratch_reg_pkg::sep_scratch__out_t                        hwif_out_o
);

  localparam int unsigned Cold = sep_pkg::SEP_SCRATCH_COLD;
  localparam int unsigned MaxTrans = 16;
  localparam int unsigned PtrW = cc_pkg::idx_width(MaxTrans);
  localparam int unsigned CntW = cc_pkg::cnt_width(MaxTrans);
  localparam int unsigned SelW = $clog2(sep_pkg::SystemCsrDemuxPorts + 1);

  //=========================================================================
  // Address demux (sep_system_csr.sv:152-221)
  //=========================================================================
  localparam longint unsigned AliasRemapWindowSize =
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_NUM
      * sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_STRIDE;
  localparam longint unsigned ApOutputRemapWindowSize =
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_NUM
      * sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_STRIDE;
  localparam longint unsigned SteeOutputRemapWindowSize =
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_NUM
      * sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_STRIDE;
  localparam longint unsigned OutboundFilterWindowSize =
      sep_top_addrmap_pkg::SEP_TOP_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_NUM
      * sep_top_addrmap_pkg::SEP_TOP_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_STRIDE;
  localparam longint unsigned InboundFilterWindowSize =
      sep_top_addrmap_pkg::SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_NUM
      * sep_top_addrmap_pkg::SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_STRIDE;
  localparam longint unsigned CpuCtrlWindowSize =
      64'd1 << sep_cpu_ctrl_reg_pkg::SEP_CPU_CTRL_REG_MIN_ADDR_WIDTH;
  localparam longint unsigned ScratchWindowSize =
      64'd1 << sep_scratch_reg_pkg::SEP_SCRATCH_REG_MIN_ADDR_WIDTH;

  localparam int unsigned AddrW = sep_pkg::SEP_SYSTEM_PERIPHERALS_SYSTEM_CSR_AXI_LITE_ADDR_WIDTH;

  localparam logic [AddrW-1:0] SystemCsrWindowBase[sep_pkg::SystemCsrDemuxPorts] = '{
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_BASE_ADDR),
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_AP_OUTPUT_REMAP_BASE_ADDR),
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_BASE_ADDR),
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_OUTBOUND_FILTER_CTRL_WRAP_BASE_ADDR),
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_INBOUND_FILTER_CTRL_WRAP_BASE_ADDR),
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_SEP_CPU_CTRL_BASE_ADDR),
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_BASE_ADDR),
      AddrW'(sep_top_addrmap_pkg::SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_WARM_BASE_ADDR)
  };
  localparam logic [AddrW-1:0] SystemCsrWindowSize[sep_pkg::SystemCsrDemuxPorts] = '{
      AddrW'(AliasRemapWindowSize),
      AddrW'(ApOutputRemapWindowSize),
      AddrW'(SteeOutputRemapWindowSize),
      AddrW'(OutboundFilterWindowSize),
      AddrW'(InboundFilterWindowSize),
      AddrW'(CpuCtrlWindowSize),
      AddrW'(ScratchWindowSize),
      AddrW'(ScratchWindowSize)
  };

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [sep_pkg::SystemCsrDemuxPorts-1:0]
      win_req;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [sep_pkg::SystemCsrDemuxPorts-1:0]
      win_resp;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  bank_req;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t bank_resp;

  prim_axil_addr_demux #(
    .AXI_ADDR_WIDTH (AddrW),
    .AXI_DATA_WIDTH (sep_pkg::SEP_SYSTEM_PERIPHERALS_SYSTEM_CSR_AXI_LITE_DATA_WIDTH),
    .NUM_RANGES     (sep_pkg::SystemCsrDemuxPorts),
    .RANGE_BASE     (SystemCsrWindowBase),
    .RANGE_SIZE     (SystemCsrWindowSize),
    .MAX_TRANS      (MaxTrans),
    .aw_chan_t      (sep_pkg::sep_system_peripherals_system_csr_axi_lite_aw_chan_t),
    .w_chan_t       (sep_pkg::sep_system_peripherals_system_csr_axi_lite_w_chan_t),
    .b_chan_t       (sep_pkg::sep_system_peripherals_system_csr_axi_lite_b_chan_t),
    .ar_chan_t      (sep_pkg::sep_system_peripherals_system_csr_axi_lite_ar_chan_t),
    .r_chan_t       (sep_pkg::sep_system_peripherals_system_csr_axi_lite_r_chan_t),
    .axil_req_t     (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axil_resp_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t)
  ) u_system_csr_addr_demux (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .slv_req_i   (slv_req_i),
    .slv_resp_o  (slv_resp_o),
    .mst_reqs_o  (win_req),
    .mst_resps_i (win_resp)
  );

  always_comb begin
    win_resp       = win_resp_i;
    win_resp[Cold] = bank_resp;
  end

`ifdef SCRC_FREE_BANK
  assign bank_req = free_bank_req_i;
`else
  assign bank_req = win_req[Cold];
`endif

  //=========================================================================
  // Cold scratch bank (sep_system_csr.sv:823-848)
  //=========================================================================
  sep_scratch_reg u_bank (
    .clk            (clk_i),
    .arst_n         (rst_ni),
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
    .hwif_out       (hwif_out_o)
  );

  logic rst_seen;
  initial rst_seen = 1'b0;
  always_ff @(posedge clk_i) if (!rst_ni) rst_seen <= 1'b1;

  sep_syscsr_scratchcold_props #(
    .DEPTH (MaxTrans),
    .PTR_W (PtrW),
    .CNT_W (CntW),
    .SEL_W (SelW),
    .COLD  (Cold)
  ) u_props (
    .clk_i            (clk_i),
    .rst_ni           (rst_ni),
    .seen_i           (rst_seen),
    .awvalid_q_i      (u_bank.axil_awvalid),
    .wvalid_q_i       (u_bank.axil_wvalid),
    .aw_accept_i      (u_bank.axil_aw_accept),
    .aw_hs_i          (bank_req.aw_valid && bank_resp.aw_ready),
    .w_hs_i           (bank_req.w_valid && bank_resp.w_ready),
    .w_push_i         (u_system_csr_addr_demux.u_demux.gen_demux.w_fifo_push &&
                       !u_system_csr_addr_demux.u_demux.gen_demux.w_fifo_full),
    .w_pop_i          (u_system_csr_addr_demux.u_demux.gen_demux.w_fifo_pop &&
                       !u_system_csr_addr_demux.u_demux.gen_demux.w_fifo_empty),
    .w_rptr_i         (u_system_csr_addr_demux.u_demux.gen_demux.i_w_fifo.read_pointer_q),
    .w_wptr_i         (u_system_csr_addr_demux.u_demux.gen_demux.i_w_fifo.write_pointer_q),
    .w_cnt_i          (u_system_csr_addr_demux.u_demux.gen_demux.i_w_fifo.status_cnt_q),
    .w_mem_i          (u_system_csr_addr_demux.u_demux.gen_demux.i_w_fifo.mem_q),
    .aw_lock_i        (u_system_csr_addr_demux.u_demux.gen_demux.lock_aw_valid_q),
    .aw_spill_valid_i (u_system_csr_addr_demux.u_demux.gen_demux.slv_aw_valid),
    .aw_sel_i         (u_system_csr_addr_demux.u_demux.gen_demux.slv_aw_chan.select)
  );

endmodule : sep_syscsr_scratchcold_sby_top
