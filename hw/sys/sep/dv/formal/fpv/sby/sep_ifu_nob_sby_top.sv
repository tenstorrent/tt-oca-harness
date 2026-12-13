// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_ifu_nob.sby (SEP-IFU-NOWRITE-NOB): the IFU AXI path from the VeeR EL2 IFU
// master to both memories, with the parameters and connections of the RTL:
//   IFU master request   vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/ifu/
//                        el2_ifu_mem_ctl.sv:1215 "assign ifu_axi_awvalid = '0 ;" and :1227
//                        "assign ifu_axi_wvalid = '0;", passed through el2_ifu.sv:55,67
//                        (mem_ctl .* at :314), el2_veer.sv:215,228 (ifu .* at :1085),
//                        el2_veer_wrapper.sv:131,144 (veer .* at :905) to
//                        hw/sys/sep/rtl/sep_cpu.sv:330,342 (ifu_axi_req_raw). aw.user, w.user,
//                        ar.user and aw.atop are the sep_cpu.sv:515-517,528 literals. Every other
//                        IFU request field (AW/W payload, b_ready, the whole AR channel, r_ready)
//                        is free, a superset of what the IFU drives.
//   u_ifu_local_alias_remap  sep_cpu.sv:556-568 (local_alias_base_i free: SEP_LOCAL_BASE_ADDR).
//   ifu_aw/ar_select         sep_cpu.sv:593-610, the same expressions.
//   u_ifu_axi_demux          sep_cpu.sv:611-641.   u_ifu_axi_err_slv  sep_cpu.sv:651-663.
//   ROM port (0)             sep_cpu.sv:644-645 -> hw/sys/sep/rtl/sep.sv:773-774,
//                            u_boot_rom_axi_mux sep.sv:778-808 (input 1, the LSU ROM request,
//                            free), u_boot_rom_memory_interface sep.sv:810-844 (macro rsp free).
//   SRAM port (1)            sep_cpu.sv:647-648 -> sep.sv:436-437, u_sep_local_axi_xbar_wrapper
//                            sep.sv:429-477 (lsu, dbg, dma, ext requests free; every master
//                            response except sram free), sram_req/sram_rsp -> u_sram_burst_demux
//                            sep.sv:676-719, u_sram_burst_err_slv :721-732,
//                            u_sram_memory_interface :735-767 (macro rsp free).
// Resets: rst_ni drives the CPU-side and crossbar logic, sep_rst_ni (sep.sv sep_reset_n) the ROM
// mux and both memory interfaces, as in sep.sv. Both are low in the first cycle and free after.
// IFU_AW_FREE replaces the aw_valid and w_valid literals by free inputs (twin build only).

`include "ocah_fv_macros.svh"

module sep_ifu_nob_sby_top (
  input  logic                                clk_i,
  input  logic                                rst_ni,
  input  logic                                sep_rst_ni,
  input  sep_pkg::sep_32_64_3_12_axi_req_t    ifu_req_free_i,
`ifdef IFU_AW_FREE
  input  logic                                ifu_aw_valid_free_i,
  input  logic                                ifu_w_valid_free_i,
`endif
  input  logic [31:0]                         sep_local_base_addr_i,
  input  sep_pkg::sep_32_64_3_12_axi_req_t    lsu_rom_axi_req_i,
  input  sep_pkg::sep_boot_rom_rsp_t          sep_boot_rom_rsp_i,
  input  sep_pkg::sep_sram_rsp_t              sep_sram_rsp_i,
  input  sep_pkg::sep_32_64_3_12_axi_req_t    lsu_xbar_axi_req_i,
  input  sep_pkg::sep_32_64_3_12_axi_req_t    dbg_axi_req_i,
  input  sep_pkg::sep_32_64_3_12_axi_req_t    dma_axi_req_i,
  input  sep_pkg::sep_32_64_3_12_axi_req_t    ext_axi_req_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   cpu_tcm_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   dma_csr_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   sep_crypto_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   sep_io_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   entropy_fifo_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   sep_system_peripherals_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   sep_wdt_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   sep_reset_ctrl_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   sep_external_axi_resp_i,
  input  sep_pkg::sep_32_64_6_12_axi_resp_t   efuse_shim_axi_resp_i
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)
  asm_initial_reset_sep : assume property (@(posedge clk_i) !ocah_fv_first_cycle_q || !sep_rst_ni);
`endif

  ////////////////////////
  // IFU master request //
  ////////////////////////

  sep_pkg::sep_32_64_3_12_axi_req_t  ifu_axi_req_raw;
  sep_pkg::sep_32_64_3_12_axi_resp_t ifu_axi_resp_raw;
  sep_pkg::sep_32_64_3_12_axi_req_t  ifu_axi_req;
  sep_pkg::sep_32_64_3_12_axi_resp_t ifu_axi_resp;

  always_comb begin
    ifu_axi_req_raw          = ifu_req_free_i;
`ifdef IFU_AW_FREE
    ifu_axi_req_raw.aw_valid = ifu_aw_valid_free_i;
    ifu_axi_req_raw.w_valid  = ifu_w_valid_free_i;
`else
    ifu_axi_req_raw.aw_valid = '0;  // el2_ifu_mem_ctl.sv:1215
    ifu_axi_req_raw.w_valid  = '0;  // el2_ifu_mem_ctl.sv:1227
`endif
    ifu_axi_req_raw.aw.user  = sep_pkg::SepSourceId;  // sep_cpu.sv:515
    ifu_axi_req_raw.w.user   = sep_pkg::SepSourceId;  // sep_cpu.sv:516
    ifu_axi_req_raw.ar.user  = sep_pkg::SepSourceId;  // sep_cpu.sv:517
    ifu_axi_req_raw.aw.atop  = '0;                    // sep_cpu.sv:528
  end

  axi_window_remap #(
    .axi_req_t      (sep_pkg::sep_32_64_3_12_axi_req_t),
    .axi_resp_t     (sep_pkg::sep_32_64_3_12_axi_resp_t),
    .AXI_ADDR_WIDTH (sep_pkg::SEP_32_64_3_12_ADDR_WIDTH)
  ) u_ifu_local_alias_remap (
    .slv_req_i          (ifu_axi_req_raw),
    .slv_resp_o         (ifu_axi_resp_raw),
    .mst_req_o          (ifu_axi_req),
    .mst_resp_i         (ifu_axi_resp),
    .local_alias_base_i (sep_local_base_addr_i),
    .region_size_i      (sep_pkg::SepLocalAliasRegionSize[31:0]),
    .target_base_i      (sep_pkg::SepLocalAliasRegionBase[31:0])
  );

  ///////////////////
  // IFU AXI Demux //
  ///////////////////

  sep_pkg::sep_32_64_3_12_axi_req_t  [sep_pkg::SEP_IFU_DEMUX_NUM_PORTS-1:0] ifu_demux_req;
  sep_pkg::sep_32_64_3_12_axi_resp_t [sep_pkg::SEP_IFU_DEMUX_NUM_PORTS-1:0] ifu_demux_resp;
  sep_pkg::sep_ifu_demux_port_e ifu_aw_select, ifu_ar_select;

  always_comb begin
    if ((ifu_axi_req.aw.addr >= sep_top_addrmap_pkg::SEP_TOP_SEP_BOOT_ROM_BASE_ADDR) &&
        (ifu_axi_req.aw.addr < sep_top_addrmap_pkg::SEP_TOP_SEP_BOOT_ROM_BASE_ADDR +
         sep_top_addrmap_pkg::SEP_TOP_SEP_BOOT_ROM_SIZE)) begin
      ifu_aw_select = sep_pkg::SEP_IFU_DEMUX_PORT_ROM;
    end else if ((ifu_axi_req.aw.addr >= sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR) &&
                 (ifu_axi_req.aw.addr < sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR +
                  sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_SIZE)) begin
      ifu_aw_select = sep_pkg::SEP_IFU_DEMUX_PORT_SRAM;
    end else begin
      ifu_aw_select = sep_pkg::SEP_IFU_DEMUX_PORT_ERR_SLV;
    end

    if ((ifu_axi_req.ar.addr >= sep_top_addrmap_pkg::SEP_TOP_SEP_BOOT_ROM_BASE_ADDR) &&

        (ifu_axi_req.ar.addr < sep_top_addrmap_pkg::SEP_TOP_SEP_BOOT_ROM_BASE_ADDR +

         sep_top_addrmap_pkg::SEP_TOP_SEP_BOOT_ROM_SIZE)) begin
      ifu_ar_select = sep_pkg::SEP_IFU_DEMUX_PORT_ROM;
    end else if ((ifu_axi_req.ar.addr >= sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR) &&
                 (ifu_axi_req.ar.addr < sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR +
                  sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_SIZE)) begin
      ifu_ar_select = sep_pkg::SEP_IFU_DEMUX_PORT_SRAM;
    end else begin
      ifu_ar_select = sep_pkg::SEP_IFU_DEMUX_PORT_ERR_SLV;
    end
  end

  axi_demux #(
    .AxiIdWidth  (sep_pkg::SEP_32_64_3_12_ID_WIDTH),
    .AtopSupport (1'b0),
    .aw_chan_t   (sep_pkg::sep_32_64_3_12_axi_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_32_64_3_12_axi_w_chan_t),
    .b_chan_t    (sep_pkg::sep_32_64_3_12_axi_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_32_64_3_12_axi_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_32_64_3_12_axi_r_chan_t),
    .axi_req_t   (sep_pkg::sep_32_64_3_12_axi_req_t),
    .axi_resp_t  (sep_pkg::sep_32_64_3_12_axi_resp_t),
    .NoMstPorts  (sep_pkg::SEP_IFU_DEMUX_NUM_PORTS),
    .MaxTrans    (4),
    .AxiLookBits (sep_pkg::SEP_32_64_3_12_ID_WIDTH),
    .UniqueIds   (1'b0),
    .SpillAw     (1'b0),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b0),
    .SpillR      (1'b0),
    .SelHashIds  (1'b0)
  ) u_ifu_axi_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .slv_req_i       (ifu_axi_req),
    .slv_aw_select_i (ifu_aw_select),
    .slv_ar_select_i (ifu_ar_select),
    .sel_hash_i      ('0),
    .slv_resp_o      (ifu_axi_resp),
    .mst_reqs_o      (ifu_demux_req),
    .mst_resps_i     (ifu_demux_resp)
  );

  // sep_cpu ports ifu_rom_axi_req_o / ifu_rom_axi_resp_i and ifu_sram_axi_req_o / _resp_i.
  sep_pkg::sep_32_64_3_12_axi_req_t  ifu_rom_axi_req_o, ifu_sram_axi_req_o;
  sep_pkg::sep_32_64_3_12_axi_resp_t ifu_rom_axi_resp_i, ifu_sram_axi_resp_i;

  assign ifu_rom_axi_req_o = ifu_demux_req[sep_pkg::SEP_IFU_DEMUX_PORT_ROM];
  assign ifu_demux_resp[sep_pkg::SEP_IFU_DEMUX_PORT_ROM] = ifu_rom_axi_resp_i;

  assign ifu_sram_axi_req_o = ifu_demux_req[sep_pkg::SEP_IFU_DEMUX_PORT_SRAM];
  assign ifu_demux_resp[sep_pkg::SEP_IFU_DEMUX_PORT_SRAM] = ifu_sram_axi_resp_i;

  axi_err_slv #(
    .AxiIdWidth (sep_pkg::SEP_32_64_3_12_ID_WIDTH),
    .axi_req_t  (sep_pkg::sep_32_64_3_12_axi_req_t),
    .axi_resp_t (sep_pkg::sep_32_64_3_12_axi_resp_t),
    .Resp       (axi_pkg::RESP_DECERR),
    .ATOPs      (1'b0),
    .MaxTrans   (4)
  ) u_ifu_axi_err_slv (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .slv_req_i  (ifu_demux_req[sep_pkg::SEP_IFU_DEMUX_PORT_ERR_SLV]),
    .slv_resp_o (ifu_demux_resp[sep_pkg::SEP_IFU_DEMUX_PORT_ERR_SLV])
  );

  ///////////////////////////////
  // ROM mux and ROM interface //
  ///////////////////////////////

  sep_pkg::sep_32_64_3_12_axi_req_t  [sep_pkg::SEP_ROM_MUX_NUM_PORTS-1:0] rom_mux_req;
  sep_pkg::sep_32_64_3_12_axi_resp_t [sep_pkg::SEP_ROM_MUX_NUM_PORTS-1:0] rom_mux_resp;
  sep_pkg::sep_32_64_4_12_axi_req_t  rom_axi_req;
  sep_pkg::sep_32_64_4_12_axi_resp_t rom_axi_resp;
  sep_pkg::sep_boot_rom_req_t        sep_boot_rom_req;

  assign rom_mux_req[sep_pkg::SEP_ROM_MUX_PORT_IFU] = ifu_rom_axi_req_o;
  assign ifu_rom_axi_resp_i                         = rom_mux_resp[sep_pkg::SEP_ROM_MUX_PORT_IFU];
  assign rom_mux_req[sep_pkg::SEP_ROM_MUX_PORT_LSU] = lsu_rom_axi_req_i;

  axi_mux #(
    .SlvAxiIDWidth (sep_pkg::SEP_32_64_3_12_ID_WIDTH),
    .slv_aw_chan_t (sep_pkg::sep_32_64_3_12_axi_aw_chan_t),
    .mst_aw_chan_t (sep_pkg::sep_32_64_4_12_axi_aw_chan_t),
    .w_chan_t      (sep_pkg::sep_32_64_3_12_axi_w_chan_t),
    .slv_b_chan_t  (sep_pkg::sep_32_64_3_12_axi_b_chan_t),
    .mst_b_chan_t  (sep_pkg::sep_32_64_4_12_axi_b_chan_t),
    .slv_ar_chan_t (sep_pkg::sep_32_64_3_12_axi_ar_chan_t),
    .mst_ar_chan_t (sep_pkg::sep_32_64_4_12_axi_ar_chan_t),
    .slv_r_chan_t  (sep_pkg::sep_32_64_3_12_axi_r_chan_t),
    .mst_r_chan_t  (sep_pkg::sep_32_64_4_12_axi_r_chan_t),
    .slv_req_t     (sep_pkg::sep_32_64_3_12_axi_req_t),
    .slv_resp_t    (sep_pkg::sep_32_64_3_12_axi_resp_t),
    .mst_req_t     (sep_pkg::sep_32_64_4_12_axi_req_t),
    .mst_resp_t    (sep_pkg::sep_32_64_4_12_axi_resp_t),
    .NoSlvPorts    (sep_pkg::SEP_ROM_MUX_NUM_PORTS),
    .MaxWTrans     (4),
    .FallThrough   (1'b0),
    .SpillAw       (1'b0),
    .SpillW        (1'b0),
    .SpillB        (1'b0),
    .SpillAr       (1'b0),
    .SpillR        (1'b0)
  ) u_boot_rom_axi_mux (
    .clk_i       (clk_i),
    .rst_ni      (sep_rst_ni),
    .slv_reqs_i  (rom_mux_req),
    .slv_resps_o (rom_mux_resp),
    .mst_req_o   (rom_axi_req),
    .mst_resp_i  (rom_axi_resp)
  );

  memory_interface #(
    .MEM_ADDR_WIDTH   (sep_pkg::SEP_MEM_ADDR_WIDTH),
    .MEM_DATA_WIDTH   (sep_pkg::SEP_MEM_DATA_WIDTH),
    .MEM_ID_WIDTH     (sep_pkg::SEP_32_64_4_12_ID_WIDTH),
    .mem_req_t        (sep_pkg::sep_boot_rom_req_t),
    .mem_rsp_t        (sep_pkg::sep_boot_rom_rsp_t),
    .READ_ONLY        (1'b1),
    .READ_FLOP_STAGES (0),
    .ENABLE_PARITY    (1'b1),
    .mem_axi_req_t    (sep_pkg::sep_32_64_4_12_axi_req_t),
    .mem_axi_resp_t   (sep_pkg::sep_32_64_4_12_axi_resp_t),
    .CSR_ADDR_WIDTH   (sep_pkg::SEP_32_64_4_12_ADDR_WIDTH),
    .CSR_DATA_WIDTH   (sep_pkg::SEP_32_64_4_12_DATA_WIDTH),
    .csr_axil_req_t   (sep_pkg::sep_axilite_xbar_req_t),
    .csr_axil_resp_t  (sep_pkg::sep_axilite_xbar_resp_t),
    .CSR_BASE_ADDR    (32'h0),
    .MEM_BASE_ADDR    (32'(sep_top_addrmap_pkg::SEP_TOP_SEP_BOOT_ROM_BASE_ADDR))
  ) u_boot_rom_memory_interface (
    .clk_i                     (clk_i),
    .rst_ni                    (sep_rst_ni),
    .mem_axi_req_i             (rom_axi_req),
    .mem_axi_resp_o            (rom_axi_resp),
    .csr_in_axil_req_i         ('0),
    .csr_in_axil_resp_o        (),
    .csr_out_axil_req_o        (),
    .csr_out_axil_resp_i       ('0),
    .mem_req_o                 (sep_boot_rom_req),
    .mem_rsp_i                 (sep_boot_rom_rsp_i),
    .busy_o                    (),
    .rdata_correctable_err_o   (),
    .rdata_uncorrectable_err_o (),
    .init_done_o               ()
  );

  /////////////////////////////////
  // Local crossbar and the SRAM //
  /////////////////////////////////

  sep_pkg::sep_32_64_3_12_axi_resp_t lsu_xbar_axi_resp, dbg_axi_resp, dma_axi_resp, ext_axi_resp;
  sep_pkg::sep_32_64_6_12_axi_req_t  cpu_tcm_axi_req, dma_csr_req, sram_req, sep_crypto_axi_req;
  sep_pkg::sep_32_64_6_12_axi_req_t  sep_io_axi_req, entropy_fifo_axi_req;
  sep_pkg::sep_32_64_6_12_axi_req_t  sep_system_peripherals_axi_req, sep_wdt_axi_req;
  sep_pkg::sep_32_64_6_12_axi_req_t  sep_reset_ctrl_axi_req, sep_external_axi_req;
  sep_pkg::sep_32_64_6_12_axi_req_t  efuse_shim_axi_req;
  sep_pkg::sep_32_64_6_12_axi_resp_t sram_rsp;

  sep_local_axi_xbar_wrapper #(
    .EFUSE_SHIM_SIZE('h4)
  ) u_sep_local_axi_xbar_wrapper (
    .clk_i                             (clk_i),
    .rst_ni                            (rst_ni),
    .ifu_sram_axi_req_i                (ifu_sram_axi_req_o),
    .ifu_sram_axi_resp_o               (ifu_sram_axi_resp_i),
    .lsu_axi_req_i                     (lsu_xbar_axi_req_i),
    .lsu_axi_resp_o                    (lsu_xbar_axi_resp),
    .dbg_axi_req_i                     (dbg_axi_req_i),
    .dbg_axi_resp_o                    (dbg_axi_resp),
    .dma_axi_req_i                     (dma_axi_req_i),
    .dma_axi_resp_o                    (dma_axi_resp),
    .ext_axi_req_i                     (ext_axi_req_i),
    .ext_axi_resp_o                    (ext_axi_resp),
    .cpu_tcm_axi_req_o                 (cpu_tcm_axi_req),
    .cpu_tcm_axi_resp_i                (cpu_tcm_axi_resp_i),
    .dma_csr_axi_req_o                 (dma_csr_req),
    .dma_csr_axi_resp_i                (dma_csr_axi_resp_i),
    .sram_axi_req_o                    (sram_req),
    .sram_axi_resp_i                   (sram_rsp),
    .sep_crypto_axi_req_o              (sep_crypto_axi_req),
    .sep_crypto_axi_resp_i             (sep_crypto_axi_resp_i),
    .sep_io_axi_req_o                  (sep_io_axi_req),
    .sep_io_axi_resp_i                 (sep_io_axi_resp_i),
    .entropy_fifo_axi_req_o            (entropy_fifo_axi_req),
    .entropy_fifo_axi_resp_i           (entropy_fifo_axi_resp_i),
    .sep_system_peripherals_axi_req_o  (sep_system_peripherals_axi_req),
    .sep_system_peripherals_axi_resp_i (sep_system_peripherals_axi_resp_i),
    .sep_wdt_axi_req_o                 (sep_wdt_axi_req),
    .sep_wdt_axi_resp_i                (sep_wdt_axi_resp_i),
    .sep_reset_ctrl_axi_req_o          (sep_reset_ctrl_axi_req),
    .sep_reset_ctrl_axi_resp_i         (sep_reset_ctrl_axi_resp_i),
    .sep_external_axi_req_o            (sep_external_axi_req),
    .sep_external_axi_resp_i           (sep_external_axi_resp_i),
    .efuse_shim_axi_req_o              (efuse_shim_axi_req),
    .efuse_shim_axi_resp_i             (efuse_shim_axi_resp_i)
  );

  localparam int unsigned NumSramDemuxPorts = 2;
  typedef enum logic [$clog2(NumSramDemuxPorts)-1:0] {
    SRAM_DEMUX_MEM     = 1'd0,
    SRAM_DEMUX_ERR_SLV = 1'd1
  } sram_demux_target_e;

  sep_pkg::sep_32_64_6_12_axi_req_t  [NumSramDemuxPorts-1:0] sram_demux_req;
  sep_pkg::sep_32_64_6_12_axi_resp_t [NumSramDemuxPorts-1:0] sram_demux_resp;
  sram_demux_target_e                                        sram_demux_aw_select;
  sram_demux_target_e                                        sram_demux_ar_select;
  sep_pkg::sep_sram_req_t                                    sep_sram_req;

  function automatic sram_demux_target_e sram_demux_decode(input axi_pkg::len_t len,
                                                           input axi_pkg::burst_t burst);
    if ((len != '0) && (burst != axi_pkg::BURST_INCR)) begin
      return SRAM_DEMUX_ERR_SLV;
    end else begin
      return SRAM_DEMUX_MEM;
    end
  endfunction

  always_comb begin
    sram_demux_aw_select = sram_demux_decode(sram_req.aw.len, sram_req.aw.burst);
    sram_demux_ar_select = sram_demux_decode(sram_req.ar.len, sram_req.ar.burst);
  end

  axi_demux #(
    .AxiIdWidth  (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .AtopSupport (1'b0),
    .aw_chan_t   (sep_pkg::sep_32_64_6_12_axi_aw_chan_t),
    .w_chan_t    (sep_pkg::sep_32_64_6_12_axi_w_chan_t),
    .b_chan_t    (sep_pkg::sep_32_64_6_12_axi_b_chan_t),
    .ar_chan_t   (sep_pkg::sep_32_64_6_12_axi_ar_chan_t),
    .r_chan_t    (sep_pkg::sep_32_64_6_12_axi_r_chan_t),
    .axi_req_t   (sep_pkg::sep_32_64_6_12_axi_req_t),
    .axi_resp_t  (sep_pkg::sep_32_64_6_12_axi_resp_t),
    .NoMstPorts  (NumSramDemuxPorts),
    .MaxTrans    (4),
    .AxiLookBits (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .UniqueIds   (1'b0),
    .SpillAw     (1'b0),
    .SpillW      (1'b0),
    .SpillB      (1'b0),
    .SpillAr     (1'b0),
    .SpillR      (1'b0)
  ) u_sram_burst_demux (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .slv_req_i       (sram_req),
    .slv_resp_o      (sram_rsp),
    .slv_aw_select_i (sram_demux_aw_select),
    .slv_ar_select_i (sram_demux_ar_select),
    .sel_hash_i      ('0),
    .mst_reqs_o      (sram_demux_req),
    .mst_resps_i     (sram_demux_resp)
  );

  axi_err_slv #(
    .AxiIdWidth (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .axi_req_t  (sep_pkg::sep_32_64_6_12_axi_req_t),
    .axi_resp_t (sep_pkg::sep_32_64_6_12_axi_resp_t),
    .Resp       (axi_pkg::RESP_SLVERR),
    .ATOPs      (1'b0),
    .MaxTrans   (4)
  ) u_sram_burst_err_slv (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .slv_req_i  (sram_demux_req[SRAM_DEMUX_ERR_SLV]),
    .slv_resp_o (sram_demux_resp[SRAM_DEMUX_ERR_SLV])
  );

  memory_interface #(
    .MEM_ADDR_WIDTH   (sep_pkg::SEP_MEM_ADDR_WIDTH),
    .MEM_DATA_WIDTH   (sep_pkg::SEP_MEM_DATA_WIDTH),
    .MEM_ID_WIDTH     (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .mem_req_t        (sep_pkg::sep_sram_req_t),
    .mem_rsp_t        (sep_pkg::sep_sram_rsp_t),
    .READ_FLOP_STAGES (0),
    .ENABLE_ECC       (1'b1),
    .INIT_WORDS       (sep_pkg::SEP_SRAM_WORDS),
    .mem_axi_req_t    (sep_pkg::sep_32_64_6_12_axi_req_t),
    .mem_axi_resp_t   (sep_pkg::sep_32_64_6_12_axi_resp_t),
    .CSR_ADDR_WIDTH   (sep_pkg::SEP_32_64_6_12_ADDR_WIDTH),
    .CSR_DATA_WIDTH   (sep_pkg::SEP_32_64_6_12_DATA_WIDTH),
    .csr_axil_req_t   (sep_pkg::sep_axilite_xbar_req_t),
    .csr_axil_resp_t  (sep_pkg::sep_axilite_xbar_resp_t),
    .CSR_BASE_ADDR    (32'h0),
    .MEM_BASE_ADDR    (32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR))
  ) u_sram_memory_interface (
    .clk_i                     (clk_i),
    .rst_ni                    (sep_rst_ni),
    .mem_axi_req_i             (sram_demux_req[SRAM_DEMUX_MEM]),
    .mem_axi_resp_o            (sram_demux_resp[SRAM_DEMUX_MEM]),
    .csr_in_axil_req_i         ('0),
    .csr_in_axil_resp_o        (),
    .csr_out_axil_req_o        (),
    .csr_out_axil_resp_i       ('0),
    .mem_req_o                 (sep_sram_req),
    .mem_rsp_i                 (sep_sram_rsp_i),
    .busy_o                    (),
    .rdata_correctable_err_o   (),
    .rdata_uncorrectable_err_o (),
    .init_done_o               ()
  );

  ////////////////
  // Properties //
  ////////////////

  sep_ifu_nob_props u_sep_ifu_nob_props (
    .clk_i                (clk_i),
    // u_sep_cpu nets
    .cpu_raw_i            (ifu_axi_resp_raw),
    .cpu_resp_i           (ifu_axi_resp),
    .cpu_rom_port_i       (ifu_rom_axi_resp_i),
    .cpu_demux0_i         (ifu_demux_resp[sep_pkg::SEP_IFU_DEMUX_PORT_ROM]),
    .cpu_sram_port_i      (ifu_sram_axi_resp_i),
    .cpu_demux1_i         (ifu_demux_resp[sep_pkg::SEP_IFU_DEMUX_PORT_SRAM]),
    // u_sep_cpu.u_ifu_local_alias_remap ports
    .remap_slv_i          (u_ifu_local_alias_remap.slv_resp_o),
    .remap_mst_i          (u_ifu_local_alias_remap.mst_resp_i),
    // u_sep_local_axi_xbar_wrapper
    .xbw_port_i           (u_sep_local_axi_xbar_wrapper.ifu_sram_axi_resp_o),
    .xbw_net_i            (u_sep_local_axi_xbar_wrapper.ifu_sram_resp),
    // u_sep_local_axi_xbar_wrapper.u_sep_local_axi_xbar
    .xbr_port_i           (u_sep_local_axi_xbar_wrapper.u_sep_local_axi_xbar.ifu_sram_resp_o),
    .xbr_slv0_i           (u_sep_local_axi_xbar_wrapper.u_sep_local_axi_xbar.xbar_slv_resp[0]),
    // liveness taps
    .ifu_ar_valid_i       (ifu_axi_req_raw.ar_valid),
    .lsu_rom_resp_i       (rom_mux_resp[sep_pkg::SEP_ROM_MUX_PORT_LSU]),
    .rom_mem_resp_i       (rom_axi_resp),
    .lsu_xbar_resp_i      (lsu_xbar_axi_resp),
    .sram_rsp_i           (sram_rsp)
  );

endmodule : sep_ifu_nob_sby_top
