// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Publish SEP system CSRs for remap, filters, straps, and bridge-fault status.
//
// Exposes alias and output remap register hwifs, inbound and outbound filter ctrl/status,
// aperture address/size outputs, NMI vector, external TRNG source select, Key Manager
// wipe, and DMA/peripheral bus-error status/clear.
//
// An AXI-Lite demux routes each register group the aligned window it decodes: 0x200 bytes for
// the local-master alias remap, 0x80 each for the AP and STEE output remap, 0x400 for the
// outbound filter, 0x200 for the inbound filter, 0x2000 for sep_cpu_ctrl, and 0x80 each for the
// cold and warm scratch registers, and answers the rest of each 4 KiB page with DECERR and read
// data 0xBADCAB1E. A write to a filter whose FILTER_CONFIG.locked bit is set
// receives SLVERR; reads of a locked filter still complete. The cold scratch registers reset on
// rst_ni and the warm ones on rst_warm_ni; everything else resets on rst_ni. While rst_warm_ni,
// synchronized to clk_i, is asserted, an access to the warm scratch registers receives SLVERR.
// REFERENCE_COUNTER counts clk_ref_i and is read through a CDC into clk_i; a software write
// loads it.

`include "ocah_registers.svh"

module sep_system_csr (
  input  logic clk_i,                         // System clock.
  input  logic clk_ref_i,                     // Free-running reference clock for REFERENCE_COUNTER.
  input  logic rst_ni,                        // Active-low reset.
  input  logic rst_warm_ni,                   // Active-low warm reset of the warm scratch registers
                                              // only.
  input  logic test_en_i,                     // DFT test-enable (scan-enable) to the
                                              // reference-counter reset synchronizers.
  input  logic scan_rst_ni,                   // DFT scan reset, active-low, to the reference
                                              // counter.

  input  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  sep_system_csr_axil_req_i,  // AXI-Lite request from sep_system_peripherals_xbar, with absolute addresses.
  output sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t sep_system_csr_axil_resp_o,  // AXI-Lite response to sep_system_peripherals_xbar.

  output alias_remap_reg_pkg::alias_remap__out_t   local_masters_alias_remap_reg_ctrl_o [sep_pkg::NUM_LOCAL_MASTER_ALIAS_REMAP_REGIONS-1:0],  // Per-region alias-remap register outputs for local-master requests.
  output output_remap_reg_pkg::output_remap__out_t ap_output_remap_reg_ctrl_o [sep_pkg::NUM_AP_OUTPUT_REMAP_REGIONS-1:0],  // Per-region output-remap register outputs for the AP region window.
  output output_remap_reg_pkg::output_remap__out_t stee_output_remap_reg_ctrl_o [sep_pkg::NUM_STEE_OUTPUT_REMAP_REGIONS-1:0],  // Per-region output-remap register outputs for the STEE region window.

  output filter_ctrl_reg_pkg::filter_ctrl__out_t outbound_filter_ctrl_o [sep_pkg::OutboundFilterNumFilters-1:0],  // Per-filter control register outputs for the outbound (SEP to SMN) AXI filter.
  input  filter_ctrl_reg_pkg::filter_ctrl__in_t  outbound_filter_status_i [sep_pkg::OutboundFilterNumFilters-1:0],  // Per-filter status written back by the outbound AXI filter.

  output filter_ctrl_reg_pkg::filter_ctrl__out_t inbound_filter_ctrl_o [sep_pkg::InboundFilterNumFilters-1:0],  // Per-filter control register outputs for the inbound (SMN to SEP) AXI filter.
  input  filter_ctrl_reg_pkg::filter_ctrl__in_t  inbound_filter_status_i [sep_pkg::InboundFilterNumFilters-1:0],  // Per-filter status written back by the inbound AXI filter.

  output logic [55:0] sep_global_base_addr_o,  // SEP_GLOBAL_BASE_ADDR register value: base of the
                                               // SEP aperture in the global address map.
  output logic [55:0] sep_local_base_addr_o,  // SEP_LOCAL_BASE_ADDR register value: base of the SEP
                                              // local alias window.
  output logic [55:0] sep_region_size_o,      // SEP_REGION_SIZE register value, zero-extended: size
                                              // of the SEP aperture in bytes.

  output logic [55:0] smu_global_base_addr_o,  // SMU_GLOBAL_BASE_ADDR register value: base of the
                                               // SMU aperture in the global address map.
  output logic [55:0] smu_region_size_o,      // SMU_REGION_SIZE register value, zero-extended: size
                                              // of the SMU aperture in bytes.

  input  logic smc_fuse_sense_done_i,         // SMC fuse sense completion, reflected in
                                              // SMC_FUSE_SENSE_STATUS; requests to the SMC hang
                                              // while it is low.
  input  logic sep_fuse_sense_done_i,         // SEP fuse sense completion, reflected in
                                              // SEP_FUSE_SENSE_STATUS.

  output logic [31:1] nmi_vec_o,              // SEP_NMI_VEC register value: the address the CPU
                                              // jumps to on a non-maskable interrupt. Writable only
                                              // while SEP_NMI_VEC_LOCK.lock is 0.

  output logic [2:0] ext_trng_src_sel_o,      // EXT_TRNG_SRC_SEL register value: bit i selects
                                              // external TRNG (1) or internal DRBG (0) for stream
                                              // i. Writable only while EXT_TRNG_SRC_SEL_LOCK.lock
                                              // is 0.

  output logic km_wipe_state_o,               // KM_WIPE_CTRL.wipe_state register value; a rising
                                              // edge wipes the Key Manager.

  input  logic dma_reg_bus_err_i,             // Secure DMA register-path fault, reflected in
                                              // DMA_BUS_ERR_STATUS.reg_path_err.
  input  logic dma_host_intg_err_i,           // DMA-master-path fault, latched into
                                              // DMA_BUS_ERR_STATUS.host_path_err.
  output logic dma_err_clr_o,                 // Single-cycle clear pulse from DMA_BUS_ERR_CLEAR to
                                              // both DMA bridge-fault latches.

  input  logic [sep_pkg::NUM_PERIPH_BUS_ERRS-1:0] periph_bus_err_i,  // Per-block peripheral register-bridge faults, reflected in PERIPH_BUS_ERR_STATUS, in
                                                                     // sep_pkg::periph_bus_err_e bit order.
  output logic [sep_pkg::NUM_PERIPH_BUS_ERRS-1:0] periph_bus_err_clr_o  // Per-block single-cycle clear pulses from PERIPH_BUS_ERR_CLEAR, in
                                                                        // sep_pkg::periph_bus_err_e bit order.
);

  ////////////////////////////////////////////////////////////////////////////
  // Signal Declarations
  ////////////////////////////////////////////////////////////////////////////

  // AXI Demux signals
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [sep_pkg::SystemCsrDemuxPorts-1:0] sep_system_csr_axil_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [sep_pkg::SystemCsrDemuxPorts-1:0] sep_system_csr_axil_resps;

  // Outbound Filter signals
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [sep_pkg::OutboundFilterNumFilters-1:0] outbound_filter_axil_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [sep_pkg::OutboundFilterNumFilters-1:0] outbound_filter_axil_resps;

  sep_pkg::outbound_filter_select_t outbound_filter_aw_select;
  sep_pkg::outbound_filter_select_t outbound_filter_ar_select;

  // Inbound Filter signals
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [sep_pkg::InboundFilterNumFilters-1:0] inbound_filter_axil_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [sep_pkg::InboundFilterNumFilters-1:0] inbound_filter_axil_resps;

  sep_pkg::inbound_filter_select_t inbound_filter_aw_select;
  sep_pkg::inbound_filter_select_t inbound_filter_ar_select;

  // SEP CPU Control Register signals
  sep_cpu_ctrl_reg_pkg::sep_cpu_ctrl__in_t  sep_cpu_ctrl_hwif_in;
  sep_cpu_ctrl_reg_pkg::sep_cpu_ctrl__out_t sep_cpu_ctrl_hwif_out;

  // CLOCK_GATE_CTRL
  logic clock_gate_ctrl_rsvd;

  // TIMEOUT_INTERRUPT
  logic timeout_interrupt_rsvd;

  // TIMEOUT_ENABLE
  logic timeout_enable_rsvd;

  // TIMEOUT_COUNT
  logic timeout_count_rsvd [7:0];

  // TIMEOUT_CLEAR
  logic timeout_clear_rsvd;

  // TIMEOUT_MODE
  logic timeout_mode_rsvd;

  // SEP_SW_DEBUG output
  logic [31:0] sep_sw_debug;

  // REFERENCE_COUNTER
  logic [63:0] reference_counter;
  logic [63:0] ref_count_from_reg;
  logic        ref_count_wr_swacc;
  logic        ref_count_wr_swacc_q;

  // SEP_TEST_CTRL inputs
  logic sep_standalone;
  logic fast_pka_en;
  logic fast_sram_en;
  logic fast_dccm_en;
  logic fast_iccm_en;
  logic fast_spi_en;

  ////////////////////////////////////////////////////////////////////////////
  // AXI Demux
  ////////////////////////////////////////////////////////////////////////////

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

  // Entries follow sep_pkg::system_csr_demux_select_e.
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

  prim_axil_addr_demux #(
    .AXI_ADDR_WIDTH (AddrW),
    .AXI_DATA_WIDTH (sep_pkg::SEP_SYSTEM_PERIPHERALS_SYSTEM_CSR_AXI_LITE_DATA_WIDTH),
    .NUM_RANGES     (sep_pkg::SystemCsrDemuxPorts),
    .RANGE_BASE     (SystemCsrWindowBase),
    .RANGE_SIZE     (SystemCsrWindowSize),
    // One open read and one open write: axi_lite_demux orders B and R separately, and the target
    // register blocks share one queue for both, so deeper values can deadlock.
    .MAX_TRANS      (1),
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
    .slv_req_i   (sep_system_csr_axil_req_i),
    .slv_resp_o  (sep_system_csr_axil_resp_o),
    .mst_reqs_o  (sep_system_csr_axil_reqs),
    .mst_resps_i (sep_system_csr_axil_resps)
  );

  ////////////////////////////////////////////////////////////////////////////
  // Alias Remap Register Block - Local Masters
  ////////////////////////////////////////////////////////////////////////////

  localparam int unsigned AliasRemapSelStartIdx = $clog2(
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_LOCAL_MASTER_ALIAS_REMAP_ALIAS_REMAP_SIZE
  );
  localparam int unsigned AliasRemapSelEndIdx = AliasRemapSelStartIdx + sep_pkg::ALIAS_REMAP_SEL_W - 1;

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [sep_pkg::NUM_LOCAL_MASTER_ALIAS_REMAP_REGIONS-1:0] local_master_aR_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [sep_pkg::NUM_LOCAL_MASTER_ALIAS_REMAP_REGIONS-1:0] local_master_aR_resps;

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
    .slv_req_i       (sep_system_csr_axil_reqs[sep_pkg::LOCAL_MASTER_ALIAS_REMAP]),
    .slv_aw_select_i (sep_system_csr_axil_reqs[sep_pkg::LOCAL_MASTER_ALIAS_REMAP].aw.addr[AliasRemapSelEndIdx:AliasRemapSelStartIdx]),  // 0x20 spacing: bits [8:5] for 16 regions
    .slv_ar_select_i (sep_system_csr_axil_reqs[sep_pkg::LOCAL_MASTER_ALIAS_REMAP].ar.addr[AliasRemapSelEndIdx:AliasRemapSelStartIdx]),  // 0x20 spacing: bits [8:5] for 16 regions
    .slv_resp_o      (sep_system_csr_axil_resps[sep_pkg::LOCAL_MASTER_ALIAS_REMAP]),
    .mst_reqs_o      (local_master_aR_reqs),
    .mst_resps_i     (local_master_aR_resps)
  );

  for (
      genvar i = 0; i < sep_pkg::NUM_LOCAL_MASTER_ALIAS_REMAP_REGIONS; i++
  ) begin : gen_local_master_alias_remap_reg
    alias_remap_reg u_local_masters_alias_remap_reg (
      .clk            (clk_i),
      .arst_n         (rst_ni),
      .s_axil_awready (local_master_aR_resps[i].aw_ready),
      .s_axil_awvalid (local_master_aR_reqs[i].aw_valid),
      .s_axil_awaddr  (local_master_aR_reqs[i].aw.addr[4:0]),  // 0x20 spacing: bits [4:0] for register offset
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
      .s_axil_araddr  (local_master_aR_reqs[i].ar.addr[4:0]),  // 0x20 spacing: bits [4:0] for register offset
      .s_axil_arprot  (local_master_aR_reqs[i].ar.prot),
      .s_axil_rready  (local_master_aR_reqs[i].r_ready),
      .s_axil_rvalid  (local_master_aR_resps[i].r_valid),
      .s_axil_rdata   (local_master_aR_resps[i].r.data),
      .s_axil_rresp   (local_master_aR_resps[i].r.resp),
      .hwif_out       (local_masters_alias_remap_reg_ctrl_o[i])
    );
  end

  ////////////////////////////////////////////////////////////////////////////
  // Output Remap Register Block - AP
  ////////////////////////////////////////////////////////////////////////////

  localparam int unsigned ApRemapSelStartIdx = $clog2(
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_AP_OUTPUT_REMAP_OUTPUT_REMAP_SIZE
  );
  localparam int unsigned ApRemapSelEndIdx = ApRemapSelStartIdx + sep_pkg::AP_REMAP_SEL_W - 1;

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [sep_pkg::NUM_AP_OUTPUT_REMAP_REGIONS-1:0] ap_output_remap_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [sep_pkg::NUM_AP_OUTPUT_REMAP_REGIONS-1:0] ap_output_remap_resps;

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
    .slv_req_i       (sep_system_csr_axil_reqs[sep_pkg::AP_OUTPUT_REMAP]),
    .slv_aw_select_i (sep_system_csr_axil_reqs[sep_pkg::AP_OUTPUT_REMAP].aw.addr[ApRemapSelEndIdx:ApRemapSelStartIdx]),  // 0x8 spacing: bits [6:3] for 16 regions
    .slv_ar_select_i (sep_system_csr_axil_reqs[sep_pkg::AP_OUTPUT_REMAP].ar.addr[ApRemapSelEndIdx:ApRemapSelStartIdx]),  // 0x8 spacing: bits [6:3] for 16 regions
    .slv_resp_o      (sep_system_csr_axil_resps[sep_pkg::AP_OUTPUT_REMAP]),
    .mst_reqs_o      (ap_output_remap_reqs),
    .mst_resps_i     (ap_output_remap_resps)
  );

  for (genvar i = 0; i < sep_pkg::NUM_AP_OUTPUT_REMAP_REGIONS; i++) begin : gen_ap_output_remap_reg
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

  ////////////////////////////////////////////////////////////////////////////
  // Alias Remap Register Block - STEE
  ////////////////////////////////////////////////////////////////////////////

  localparam int unsigned SteeRemapSelStartIdx = $clog2(
      sep_top_addrmap_pkg::SEP_TOP_SEP_REMAP_WRAP_STEE_OUTPUT_REMAP_OUTPUT_REMAP_SIZE
  );
  localparam int unsigned SteeRemapSelEndIdx = SteeRemapSelStartIdx + sep_pkg::STEE_REMAP_SEL_W - 1;

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  [sep_pkg::NUM_STEE_OUTPUT_REMAP_REGIONS-1:0] stee_output_remap_reqs;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t [sep_pkg::NUM_STEE_OUTPUT_REMAP_REGIONS-1:0] stee_output_remap_resps;

  axi_lite_demux #(
    .aw_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_w_chan_t),
    .b_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_r_chan_t),
    .axi_req_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axi_resp_t  (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .NoMstPorts  (sep_pkg::NUM_STEE_OUTPUT_REMAP_REGIONS),
    .MaxTrans    (1),
    .FallThrough (1'b0),
    .SpillAw     (1'b1),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b1),
    .SpillR      (1'b0)
  ) u_stee_output_remap_axil_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .slv_req_i       (sep_system_csr_axil_reqs[sep_pkg::STEE_OUTPUT_REMAP]),
    .slv_aw_select_i (sep_system_csr_axil_reqs[sep_pkg::STEE_OUTPUT_REMAP].aw.addr[SteeRemapSelEndIdx:SteeRemapSelStartIdx]),  // 0x8 spacing: bits [6:3] for 16 regions
    .slv_ar_select_i (sep_system_csr_axil_reqs[sep_pkg::STEE_OUTPUT_REMAP].ar.addr[SteeRemapSelEndIdx:SteeRemapSelStartIdx]),  // 0x8 spacing: bits [6:3] for 16 regions
    .slv_resp_o      (sep_system_csr_axil_resps[sep_pkg::STEE_OUTPUT_REMAP]),
    .mst_reqs_o      (stee_output_remap_reqs),
    .mst_resps_i     (stee_output_remap_resps)
  );

  for (
      genvar i = 0; i < sep_pkg::NUM_STEE_OUTPUT_REMAP_REGIONS; i++
  ) begin : gen_stee_output_remap_reg
    output_remap_reg u_stee_output_remap_reg (
      .clk            (clk_i),
      .arst_n         (rst_ni),
      .s_axil_awready (stee_output_remap_resps[i].aw_ready),
      .s_axil_awvalid (stee_output_remap_reqs[i].aw_valid),
      .s_axil_awaddr  ({1'b0, stee_output_remap_reqs[i].aw.addr[2:0]}),
      .s_axil_awprot  (stee_output_remap_reqs[i].aw.prot),
      .s_axil_wready  (stee_output_remap_resps[i].w_ready),
      .s_axil_wvalid  (stee_output_remap_reqs[i].w_valid),
      .s_axil_wdata   (stee_output_remap_reqs[i].w.data),
      .s_axil_wstrb   (stee_output_remap_reqs[i].w.strb),
      .s_axil_bready  (stee_output_remap_reqs[i].b_ready),
      .s_axil_bvalid  (stee_output_remap_resps[i].b_valid),
      .s_axil_bresp   (stee_output_remap_resps[i].b.resp),
      .s_axil_arready (stee_output_remap_resps[i].ar_ready),
      .s_axil_arvalid (stee_output_remap_reqs[i].ar_valid),
      .s_axil_araddr  ({1'b0, stee_output_remap_reqs[i].ar.addr[2:0]}),
      .s_axil_arprot  (stee_output_remap_reqs[i].ar.prot),
      .s_axil_rready  (stee_output_remap_reqs[i].r_ready),
      .s_axil_rvalid  (stee_output_remap_resps[i].r_valid),
      .s_axil_rdata   (stee_output_remap_resps[i].r.data),
      .s_axil_rresp   (stee_output_remap_resps[i].r.resp),
      .hwif_out       (stee_output_remap_reg_ctrl_o[i])
    );
  end

  ////////////////////////////////////////////////////////////////////////////
  // Outbound Filter Register Block
  ////////////////////////////////////////////////////////////////////////////

  always_comb begin
    outbound_filter_aw_select = sep_system_csr_axil_reqs[sep_pkg::OUTBOUND_FILTER].aw.addr[5+:$clog2(sep_pkg::OutboundFilterNumFilters)];
    outbound_filter_ar_select = sep_system_csr_axil_reqs[sep_pkg::OUTBOUND_FILTER].ar.addr[5+:$clog2(sep_pkg::OutboundFilterNumFilters)];
  end

  axi_lite_demux #(
    .aw_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_w_chan_t),
    .b_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_r_chan_t),
    .axi_req_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axi_resp_t  (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .NoMstPorts  (sep_pkg::OutboundFilterNumFilters),
    .MaxTrans    (16),
    .SpillAw     (1'b1),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b1),
    .SpillR      (1'b0)
  ) u_outbound_filter_axil_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .slv_req_i       (sep_system_csr_axil_reqs[sep_pkg::OUTBOUND_FILTER]),
    .slv_aw_select_i (outbound_filter_aw_select),
    .slv_ar_select_i (outbound_filter_ar_select),
    .slv_resp_o      (sep_system_csr_axil_resps[sep_pkg::OUTBOUND_FILTER]),
    .mst_reqs_o      (outbound_filter_axil_reqs),
    .mst_resps_i     (outbound_filter_axil_resps)
  );

  for (
      genvar f = 0; f < sep_pkg::OutboundFilterNumFilters; f = f + 1
  ) begin : gen_outbound_filter_reg

    // Intermediate signals for conditional connection based on locked status
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t filter_reg_req, locked_reg_req;
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t filter_reg_resp, locked_reg_resp;
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  outbound_filter_aw_throttle_axil_req;
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t outbound_filter_aw_throttle_axil_resp;
    logic outbound_filter_aw_throttle_aw_valid, outbound_filter_aw_throttle_aw_ready;

    // The demux spill stores the port select with the AW. `locked` updates on the clock edge that
    // arms B, so the next AW waits until that B is accepted and the select is sampled with
    // `locked` already set. Reads are not held.
    cc_stream_throttle #(
      .MaxNumPending(1)
    ) u_outbound_filter_aw_throttle (
      .clk_i       (clk_i),
      .rst_ni      (rst_ni),
      .clr_i       (1'b0),
      .req_valid_i (outbound_filter_axil_reqs[f].aw_valid),
      .req_valid_o (outbound_filter_aw_throttle_aw_valid),
      .req_ready_i (outbound_filter_aw_throttle_axil_resp.aw_ready),
      .req_ready_o (outbound_filter_aw_throttle_aw_ready),
      .rsp_valid_i (outbound_filter_aw_throttle_axil_resp.b_valid),
      .rsp_ready_i (outbound_filter_axil_reqs[f].b_ready),
      .credit_i    (1'b1)
    );

    always_comb begin
      outbound_filter_aw_throttle_axil_req          = outbound_filter_axil_reqs[f];
      outbound_filter_aw_throttle_axil_req.aw_valid = outbound_filter_aw_throttle_aw_valid;
      outbound_filter_axil_resps[f]                 = outbound_filter_aw_throttle_axil_resp;
      outbound_filter_axil_resps[f].aw_ready        = outbound_filter_aw_throttle_aw_ready;
    end

    wire filter_reg_aw_select = outbound_filter_ctrl_o[f].FILTER_CONFIG.locked.value && (outbound_filter_aw_throttle_axil_req.aw_valid || outbound_filter_aw_throttle_axil_req.w_valid);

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
      .slv_req_i        (outbound_filter_aw_throttle_axil_req),
      .slv_resp_o       (outbound_filter_aw_throttle_axil_resp),
      .slv_aw_select_i  (filter_reg_aw_select),
      .slv_ar_select_i  (1'b0), // Always pass through reads
      .mst_reqs_o       ({locked_reg_req, filter_reg_req}),
      .mst_resps_i      ({locked_reg_resp, filter_reg_resp})
    );

    filter_ctrl_reg u_outbound_filter_reg (
      .clk            (clk_i),
      .arst_n         (rst_ni),
      .s_axil_awready (filter_reg_resp.aw_ready),
      .s_axil_awvalid (filter_reg_req.aw_valid),
      .s_axil_awaddr  (filter_reg_req.aw.addr[filter_ctrl_reg_pkg::FILTER_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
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
      .s_axil_araddr  (filter_reg_req.ar.addr[filter_ctrl_reg_pkg::FILTER_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
      .s_axil_arprot  (filter_reg_req.ar.prot),
      .s_axil_rready  (filter_reg_req.r_ready),
      .s_axil_rvalid  (filter_reg_resp.r_valid),
      .s_axil_rdata   (filter_reg_resp.r.data),
      .s_axil_rresp   (filter_reg_resp.r.resp),

      .hwif_in        (outbound_filter_status_i[f]),
      .hwif_out       (outbound_filter_ctrl_o[f])
    );

    // AXI-Lite error slave for locked filters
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

  end

  ////////////////////////////////////////////////////////////////////////////
  // Inbound Filter Register Block
  ////////////////////////////////////////////////////////////////////////////

  always_comb begin
    inbound_filter_aw_select = sep_system_csr_axil_reqs[sep_pkg::INBOUND_FILTER].aw.addr[5+:$clog2(sep_pkg::InboundFilterNumFilters)];
    inbound_filter_ar_select = sep_system_csr_axil_reqs[sep_pkg::INBOUND_FILTER].ar.addr[5+:$clog2(sep_pkg::InboundFilterNumFilters)];
  end

  axi_lite_demux #(
    .aw_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_w_chan_t),
    .b_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_system_peripherals_system_csr_axi_lite_r_chan_t),
    .axi_req_t   (sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t),
    .axi_resp_t  (sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t),
    .NoMstPorts  (sep_pkg::InboundFilterNumFilters),
    .MaxTrans    (1),
    .FallThrough (1'b0),
    .SpillAw     (1'b1),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b1),
    .SpillR      (1'b0)
  ) u_inbound_filter_axil_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .slv_req_i       (sep_system_csr_axil_reqs[sep_pkg::INBOUND_FILTER]),
    .slv_aw_select_i (inbound_filter_aw_select),
    .slv_ar_select_i (inbound_filter_ar_select),
    .slv_resp_o      (sep_system_csr_axil_resps[sep_pkg::INBOUND_FILTER]),
    .mst_reqs_o      (inbound_filter_axil_reqs),
    .mst_resps_i     (inbound_filter_axil_resps)
  );

  for (genvar f = 0; f < sep_pkg::InboundFilterNumFilters; f = f + 1) begin : gen_inbound_filter_reg

    // Intermediate signals for conditional connection based on locked status
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t filter_reg_req, locked_reg_req;
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t filter_reg_resp, locked_reg_resp;
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t  inbound_filter_aw_throttle_axil_req;
    sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t inbound_filter_aw_throttle_axil_resp;
    logic inbound_filter_aw_throttle_aw_valid, inbound_filter_aw_throttle_aw_ready;

    // The demux spill stores the port select with the AW. `locked` updates on the clock edge that
    // arms B, so the next AW waits until that B is accepted and the select is sampled with
    // `locked` already set. Reads are not held.
    cc_stream_throttle #(
      .MaxNumPending(1)
    ) u_inbound_filter_aw_throttle (
      .clk_i       (clk_i),
      .rst_ni      (rst_ni),
      .clr_i       (1'b0),
      .req_valid_i (inbound_filter_axil_reqs[f].aw_valid),
      .req_valid_o (inbound_filter_aw_throttle_aw_valid),
      .req_ready_i (inbound_filter_aw_throttle_axil_resp.aw_ready),
      .req_ready_o (inbound_filter_aw_throttle_aw_ready),
      .rsp_valid_i (inbound_filter_aw_throttle_axil_resp.b_valid),
      .rsp_ready_i (inbound_filter_axil_reqs[f].b_ready),
      .credit_i    (1'b1)
    );

    always_comb begin
      inbound_filter_aw_throttle_axil_req          = inbound_filter_axil_reqs[f];
      inbound_filter_aw_throttle_axil_req.aw_valid = inbound_filter_aw_throttle_aw_valid;
      inbound_filter_axil_resps[f]                 = inbound_filter_aw_throttle_axil_resp;
      inbound_filter_axil_resps[f].aw_ready        = inbound_filter_aw_throttle_aw_ready;
    end

    wire filter_reg_aw_select = inbound_filter_ctrl_o[f].FILTER_CONFIG.locked.value && (inbound_filter_aw_throttle_axil_req.aw_valid || inbound_filter_aw_throttle_axil_req.w_valid);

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
    ) u_inbound_filter_axil_demux (
      .clk_i            (clk_i),
      .rst_ni           (rst_ni),
      .slv_req_i        (inbound_filter_aw_throttle_axil_req),
      .slv_resp_o       (inbound_filter_aw_throttle_axil_resp),
      .slv_aw_select_i  (filter_reg_aw_select),
      .slv_ar_select_i  (1'b0), // Always pass through reads
      .mst_reqs_o       ({locked_reg_req, filter_reg_req}),
      .mst_resps_i      ({locked_reg_resp, filter_reg_resp})
    );

    filter_ctrl_reg u_inbound_filter_reg (
      .clk            (clk_i),
      .arst_n         (rst_ni),
      .s_axil_awready (filter_reg_resp.aw_ready),
      .s_axil_awvalid (filter_reg_req.aw_valid),
      .s_axil_awaddr  (filter_reg_req.aw.addr[filter_ctrl_reg_pkg::FILTER_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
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
      .s_axil_araddr  (filter_reg_req.ar.addr[filter_ctrl_reg_pkg::FILTER_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
      .s_axil_arprot  (filter_reg_req.ar.prot),
      .s_axil_rready  (filter_reg_req.r_ready),
      .s_axil_rvalid  (filter_reg_resp.r_valid),
      .s_axil_rdata   (filter_reg_resp.r.data),
      .s_axil_rresp   (filter_reg_resp.r.resp),

      .hwif_in        (inbound_filter_status_i[f]),
      .hwif_out       (inbound_filter_ctrl_o[f])
    );

    // AXI-Lite error slave for locked filters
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

  end

  ////////////////////////////////////////////////////////////////////////////
  // SEP CPU Control Register Block
  ////////////////////////////////////////////////////////////////////////////

  sep_cpu_ctrl_reg u_sep_cpu_ctrl_reg (
    .clk            (clk_i),
    .arst_n         (rst_ni),
    .s_axil_awready (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].aw_ready),
    .s_axil_awvalid (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].aw_valid),
    .s_axil_awaddr  (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].aw.addr[sep_cpu_ctrl_reg_pkg::SEP_CPU_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_awprot  (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].aw.prot),
    .s_axil_wready  (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].w_ready),
    .s_axil_wvalid  (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].w_valid),
    .s_axil_wdata   (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].w.data),
    .s_axil_wstrb   (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].w.strb),
    .s_axil_bready  (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].b_ready),
    .s_axil_bvalid  (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].b_valid),
    .s_axil_bresp   (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].b.resp),
    .s_axil_arready (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].ar_ready),
    .s_axil_arvalid (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].ar_valid),
    .s_axil_araddr  (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].ar.addr[sep_cpu_ctrl_reg_pkg::SEP_CPU_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_arprot  (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].ar.prot),
    .s_axil_rready  (sep_system_csr_axil_reqs[sep_pkg::SEP_CPU_CTRL].r_ready),
    .s_axil_rvalid  (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].r_valid),
    .s_axil_rdata   (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].r.data),
    .s_axil_rresp   (sep_system_csr_axil_resps[sep_pkg::SEP_CPU_CTRL].r.resp),

    .hwif_in        (sep_cpu_ctrl_hwif_in),
    .hwif_out       (sep_cpu_ctrl_hwif_out)
  );

  ////////////////////////////////////////////////////////////////////////////
  // hwif_out Signal Assignments
  ////////////////////////////////////////////////////////////////////////////

  // Reserved placeholder registers (clock-gate control / timeout monitors
  // unimplemented): outputs sunk into unused *_rsvd nets.
  assign clock_gate_ctrl_rsvd = sep_cpu_ctrl_hwif_out.CLOCK_GATE_CTRL.pka_cg_enable.value;

  assign timeout_count_rsvd[0] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_DMA.reserved.value;
  assign timeout_count_rsvd[1] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_SYS_IN.reserved.value;
  assign timeout_count_rsvd[2] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_MAILBOX_INBOUND.reserved.value;
  assign timeout_count_rsvd[3] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_MAILBOX_OUTBOUND.reserved.value;
  assign timeout_count_rsvd[4] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_ENTROPY_WRITE.reserved.value;
  assign timeout_count_rsvd[5] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_ENTROPY_READ.reserved.value;
  assign timeout_count_rsvd[6] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_FILTER_OUT.reserved.value;
  assign timeout_count_rsvd[7] = sep_cpu_ctrl_hwif_out.TIMEOUT_COUNT_ALIAS_REMAP.reserved.value;

  assign timeout_enable_rsvd = sep_cpu_ctrl_hwif_out.TIMEOUT_ENABLE.reserved.value;
  assign timeout_clear_rsvd  = sep_cpu_ctrl_hwif_out.TIMEOUT_CLEAR.reserved.value;
  assign timeout_mode_rsvd   = sep_cpu_ctrl_hwif_out.TIMEOUT_MODE.reserved.value;

  // Address/Size
  assign sep_global_base_addr_o   = {sep_cpu_ctrl_hwif_out.SEP_GLOBAL_BASE_ADDR.addr.value, 12'h0};
  assign sep_local_base_addr_o    = {sep_cpu_ctrl_hwif_out.SEP_LOCAL_BASE_ADDR.addr.value, 12'h0};
  assign sep_region_size_o        = 56'(sep_cpu_ctrl_hwif_out.SEP_REGION_SIZE.size.value);
  assign smu_global_base_addr_o   = sep_cpu_ctrl_hwif_out.SMU_GLOBAL_BASE_ADDR.addr.value;
  assign smu_region_size_o        = 56'(sep_cpu_ctrl_hwif_out.SMU_REGION_SIZE.size.value);

  // SEP_SW_DEBUG
  assign sep_sw_debug = sep_cpu_ctrl_hwif_out.SEP_SW_DEBUG.sep_sw_debug.value;

  ////////////////////////////////////////////////////////////////////////////
  // hwif_in Signal Assignments
  ////////////////////////////////////////////////////////////////////////////

  // Tie off all undriven signals to 0
  assign timeout_interrupt_rsvd = 0;

  assign sep_standalone = 0;
  assign fast_pka_en = 0;
  assign fast_sram_en = 0;
  assign fast_dccm_en = 0;
  assign fast_iccm_en = 0;
  assign fast_spi_en = 0;

  // REFERENCE_COUNTER
  // Delay wr_swacc one cycle so the update value is sampled after the CSR field
  // has captured the SW write data
  `OCAH_FF(ref_count_wr_swacc_q, ref_count_wr_swacc, 1'b0, clk_i, rst_ni)

  prim_refclk_count_w_cdc #(
    .REF_COUNT_WIDTH(64)
  ) u_reference_counter_counter (
    .refclk_i           (clk_ref_i),
    .prst_ni            (rst_ni),
    .cnt_en_i           (1'b1),
    .cnt_update_i       (ref_count_wr_swacc_q),
    .cnt_update_value_i (ref_count_from_reg),
    .out_clk_i          (clk_i),
    .test_en_i          (test_en_i),
    .scan_rst_ni        (scan_rst_ni),
    .count_o            (reference_counter)
  );

  assign ref_count_from_reg = sep_cpu_ctrl_hwif_out.REFERENCE_COUNTER.rc.value;
  assign ref_count_wr_swacc = sep_cpu_ctrl_hwif_out.REFERENCE_COUNTER.rc.wr_swacc;

  assign sep_cpu_ctrl_hwif_in.REFERENCE_COUNTER.rc.next = reference_counter;

  // TIMEOUT_INTERRUPT - RSVD (timeout monitors unimplemented)
  assign sep_cpu_ctrl_hwif_in.TIMEOUT_INTERRUPT.reserved.next = timeout_interrupt_rsvd;

  // SEP_TEST_CTRL
  assign sep_cpu_ctrl_hwif_in.SEP_TEST_CTRL.sep_standalone.next = sep_standalone;
  assign sep_cpu_ctrl_hwif_in.SEP_TEST_CTRL.fast_pka_en.next    = fast_pka_en;
  assign sep_cpu_ctrl_hwif_in.SEP_TEST_CTRL.fast_sram_en.next   = fast_sram_en;
  assign sep_cpu_ctrl_hwif_in.SEP_TEST_CTRL.fast_dccm_en.next   = fast_dccm_en;
  assign sep_cpu_ctrl_hwif_in.SEP_TEST_CTRL.fast_iccm_en.next   = fast_iccm_en;
  assign sep_cpu_ctrl_hwif_in.SEP_TEST_CTRL.fast_spi_en.next    = fast_spi_en;

  // SMC_FUSE_SENSE_STATUS
  assign sep_cpu_ctrl_hwif_in.SMC_FUSE_SENSE_STATUS.smc_fuse_sense_done.next = smc_fuse_sense_done_i;

  // SEP_FUSE_SENSE_STATUS
  assign sep_cpu_ctrl_hwif_in.SEP_FUSE_SENSE_STATUS.sep_fuse_sense_done.next = sep_fuse_sense_done_i;


  // SEP_NMI_VEC
  assign nmi_vec_o = sep_cpu_ctrl_hwif_out.SEP_NMI_VEC.nmi_vec.value;

  // EXT_TRNG_SRC_SEL
  assign ext_trng_src_sel_o = sep_cpu_ctrl_hwif_out.EXT_TRNG_SRC_SEL.sel.value;

  // KM_WIPE_CTRL
  assign km_wipe_state_o = sep_cpu_ctrl_hwif_out.KM_WIPE_CTRL.wipe_state.value;

  // DMA_BUS_ERR_STATUS / DMA_BUS_ERR_CLEAR
  assign sep_cpu_ctrl_hwif_in.DMA_BUS_ERR_STATUS.reg_path_err.next  = dma_reg_bus_err_i;
  assign sep_cpu_ctrl_hwif_in.DMA_BUS_ERR_STATUS.host_path_err.next = dma_host_intg_err_i;
  assign dma_err_clr_o = sep_cpu_ctrl_hwif_out.DMA_BUS_ERR_CLEAR.clr.value;

  // PERIPH_BUS_ERR_STATUS / PERIPH_BUS_ERR_CLEAR. Field order must match
  // sep_pkg::periph_bus_err_e.
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.aes.next  = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_AES];
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.hmac.next = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_HMAC];
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.kmac.next = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_KMAC];
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.otbn.next = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_OTBN];
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.csrng.next = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_CSRNG];
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.edn.next  = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_EDN];
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.wdt.next  = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_WDT];
  assign sep_cpu_ctrl_hwif_in.PERIPH_BUS_ERR_STATUS.spi.next  = periph_bus_err_i[sep_pkg::PERIPH_BUS_ERR_SPI];

  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_AES]  = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.aes.value;
  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_HMAC] = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.hmac.value;
  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_KMAC] = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.kmac.value;
  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_OTBN] = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.otbn.value;
  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_CSRNG] = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.csrng.value;
  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_EDN]  = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.edn.value;
  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_WDT]  = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.wdt.value;
  assign periph_bus_err_clr_o[sep_pkg::PERIPH_BUS_ERR_SPI]  = sep_cpu_ctrl_hwif_out.PERIPH_BUS_ERR_CLEAR.spi.value;

  ///////////////////////
  // Scratch Registers //
  ///////////////////////

  sep_scratch_reg_pkg::sep_scratch__out_t hwif_out_cold, hwif_out_warm;

  logic [31:0] scratch_cold_data[8], scratch_warm_data[8];

  sep_pkg::sep_system_peripherals_system_csr_axi_lite_req_t scratch_warm_req, scratch_warm_err_req;
  sep_pkg::sep_system_peripherals_system_csr_axi_lite_resp_t
      scratch_warm_resp, scratch_warm_err_resp;
  logic rst_warm_sync_n;

  sep_scratch_reg u_sep_scratch_reg_cold (
    .clk            (clk_i),
    .arst_n         (rst_ni),

    .s_axil_awready (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].aw_ready),
    .s_axil_awvalid (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].aw_valid),
    .s_axil_awaddr  (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].aw.addr[sep_scratch_reg_pkg::SEP_SCRATCH_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_awprot  (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].aw.prot),
    .s_axil_wready  (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].w_ready),
    .s_axil_wvalid  (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].w_valid),
    .s_axil_wdata   (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].w.data),
    .s_axil_wstrb   (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].w.strb),
    .s_axil_bready  (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].b_ready),
    .s_axil_bvalid  (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].b_valid),
    .s_axil_bresp   (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].b.resp),
    .s_axil_arready (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].ar_ready),
    .s_axil_arvalid (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].ar_valid),
    .s_axil_araddr  (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].ar.addr[sep_scratch_reg_pkg::SEP_SCRATCH_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_arprot  (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].ar.prot),
    .s_axil_rready  (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_COLD].r_ready),
    .s_axil_rvalid  (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].r_valid),
    .s_axil_rdata   (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].r.data),
    .s_axil_rresp   (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_COLD].r.resp),

    .hwif_out       (hwif_out_cold)
  );

  // The warm scratch bank completes AXI-Lite handshakes in reset and returns no response, so
  // its accesses go to a SLVERR slave until the warm reset release is seen on clk_i. A request
  // that reaches the bank in the two or three cycles after the asynchronous assertion is lost.
  prim_flop_2sync #(
    .Width(1)
  ) u_rst_warm_sync (
    .clk_i  (clk_i),
    .rst_ni (rst_ni),
    .d_i    (rst_warm_ni),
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
    .rst_ni          (rst_ni),
    .slv_req_i       (sep_system_csr_axil_reqs[sep_pkg::SEP_SCRATCH_WARM]),
    .slv_resp_o      (sep_system_csr_axil_resps[sep_pkg::SEP_SCRATCH_WARM]),
    .slv_aw_select_i (!rst_warm_sync_n),
    .slv_ar_select_i (!rst_warm_sync_n),
    .mst_reqs_o      ({scratch_warm_err_req, scratch_warm_req}),
    .mst_resps_i     ({scratch_warm_err_resp, scratch_warm_resp})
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
    .rst_ni      (rst_ni),
    .axil_req_i  (scratch_warm_err_req),
    .axil_resp_o (scratch_warm_err_resp)
  );

  sep_scratch_reg u_sep_scratch_reg_warm (
    .clk            (clk_i),
    .arst_n         (rst_warm_ni),

    .s_axil_awready (scratch_warm_resp.aw_ready),
    .s_axil_awvalid (scratch_warm_req.aw_valid),
    .s_axil_awaddr  (scratch_warm_req.aw.addr[sep_scratch_reg_pkg::SEP_SCRATCH_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_awprot  (scratch_warm_req.aw.prot),
    .s_axil_wready  (scratch_warm_resp.w_ready),
    .s_axil_wvalid  (scratch_warm_req.w_valid),
    .s_axil_wdata   (scratch_warm_req.w.data),
    .s_axil_wstrb   (scratch_warm_req.w.strb),
    .s_axil_bready  (scratch_warm_req.b_ready),
    .s_axil_bvalid  (scratch_warm_resp.b_valid),
    .s_axil_bresp   (scratch_warm_resp.b.resp),
    .s_axil_arready (scratch_warm_resp.ar_ready),
    .s_axil_arvalid (scratch_warm_req.ar_valid),
    .s_axil_araddr  (scratch_warm_req.ar.addr[sep_scratch_reg_pkg::SEP_SCRATCH_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_arprot  (scratch_warm_req.ar.prot),
    .s_axil_rready  (scratch_warm_req.r_ready),
    .s_axil_rvalid  (scratch_warm_resp.r_valid),
    .s_axil_rdata   (scratch_warm_resp.r.data),
    .s_axil_rresp   (scratch_warm_resp.r.resp),

    .hwif_out       (hwif_out_warm)
  );

  for (genvar i = 0; i < 8; i++) begin : gen_scratch_data
    assign scratch_cold_data[i] = hwif_out_cold.SCRATCH[i].data.value;
    assign scratch_warm_data[i] = hwif_out_warm.SCRATCH[i].data.value;
  end

endmodule
