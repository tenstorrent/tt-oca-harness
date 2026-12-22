// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Instantiate the four-core SMC Rocket CPU cluster shell.
//
// Instantiates the Chipyard-generated OCAH4CORECluster_DigitalTop and the boundary logic around
// it: AXI isolation of the L2-frontend and MMIO ports with status clamping, a debug-module clock
// gate, core reset sequencing, scratch RAM zero-fill and a registered uncorrectable-error flag.
// Exposes TileLink/AXI cluster ports and interrupt inputs to smc_cpu_wrapper.

`include "ocah_registers.svh"

module smc_4core_cpu (
  input  logic                                            clk_i,  // Cluster clock for the core,
                                                                  // uncore and debug domains and
                                                                  // the boundary logic.
  input  logic                                            rst_isolate_ni,  // Active-low reset for the
                                                                           // L2-frontend and MMIO AXI isolate
                                                                           // modules.

  input  logic                                            mem_init_reset_ni,  // Active-low reset for the scratch
                                                                              // RAM zero-fill sequencer; its
                                                                              // release starts the zero-fill.

  input  logic                                            rst_uncore_ni,  // Active-low cluster uncore reset;
                                                                          // while low, the cluster boundary
                                                                          // stays isolated and cluster_ded_o
                                                                          // is cleared.
  input  logic  [smc_4core_cpu_pkg::NumCpuCores-1:0]    rst_core_ni,    // Active-low per-core reset; the
                                                                        // core also stays in reset until
                                                                        // the scratch RAM zero-fill
                                                                        // completes and while the cluster
                                                                        // requests a hart reset.
  input  logic                                            rst_debug_ni,  // Active-low reset for the debug
                                                                         // module and its clock-gate
                                                                         // enable.

  input  logic                                            isolate_req_i,  // Drain request for a software
                                                                          // reset; while high, the cluster
                                                                          // boundary is isolated and the
                                                                          // status outputs are clamped.
  output logic                                            drained_o,  // High once both the L2-frontend
                                                                      // and MMIO AXI isolate modules
                                                                      // report isolated.
  input  logic                                            isolate_flush_i,  // Flush request to both AXI
                                                                            // isolate modules, latched until
                                                                            // de-isolation; clears their
                                                                            // outstanding-transaction state
                                                                            // so isolation can complete.

  input  logic [smc_4core_cpu_pkg::NumCpuCores-1:0][55:0] reset_vector_i,    // Per-core boot address
                                                                             // into the cluster.

  input  logic [smc_4core_cpu_pkg::NumCpuInterrupts-1:0]      interrupts_i,    // Cluster interrupt lines,
                                                                               // passed unchanged to
                                                                               // DigitalTop.

  output smc_pkg::smc_cpu_mmio_axi_req_t                  mmio_axi_req_o,  // Cluster MMIO AXI master
                                                                           // request through the MMIO
                                                                           // isolate module, with AxCACHE
                                                                           // modifiable forced set; while
                                                                           // isolated, the module answers
                                                                           // the cluster with SLVERR.
  input  smc_pkg::smc_cpu_mmio_axi_resp_t                 mmio_axi_resp_i,  // Cluster MMIO AXI master
                                                                            // response from the
                                                                            // fabric.

  input  smc_pkg::smc_cpu_l2_frontend_axi_req_t           l2_frontend_axi_req_i,  // AXI request into the
                                                                                  // cluster L2 frontend bus
                                                                                  // through its isolate module,
                                                                                  // which blocks rather than
                                                                                  // terminates while isolated.
  output smc_pkg::smc_cpu_l2_frontend_axi_resp_t          l2_frontend_axi_resp_o,  // AXI response from the
                                                                                   // cluster L2 frontend bus.

  input  logic                                            smc_cpu_jtag_TCK_i,  // JTAG test clock for the cluster
                                                                               // debug transport module.
  input  logic                                            smc_cpu_jtag_TMS_i,  // JTAG test mode select for the
                                                                               // cluster debug transport module.
  input  logic                                            smc_cpu_jtag_TDI_i,  // JTAG test data into the cluster
                                                                               // debug transport module.
  output logic                                            smc_cpu_jtag_TDO_data_o,  // JTAG test data out of the
                                                                                    // cluster debug transport module.
  input  logic                                            smc_cpu_jtag_reset_i,  // Active-high asynchronous reset of
                                                                                 // the cluster JTAG debug transport
                                                                                 // module (TAP) and of the debug
                                                                                 // module's DMI interface.
  input  logic [10:0]                                     smc_cpu_jtag_mfr_id_i,  // Manufacturer ID reported in the
                                                                                  // cluster JTAG IDCODE.
  input  logic [15:0]                                     smc_cpu_jtag_part_number_i,  // Part number reported in the
                                                                                       // cluster JTAG IDCODE.
  input  logic [3:0]                                      smc_cpu_jtag_version_i,  // Version reported in the cluster
                                                                                   // JTAG IDCODE.

  output logic                                            cluster_ded_o,  // Registered OR of the cluster's
                                                                          // uncorrectable-error flags.
  output logic [smc_4core_cpu_pkg::NumCpuCores-1:0][1-1:0]    wb_pc_valid_o,    // Per-core qualifier for
                                                                                // wb_reg_pc_o, forced low while
                                                                                // the cluster boundary is
                                                                                // isolated.
  output logic [smc_4core_cpu_pkg::NumCpuCores-1:0][58-1:0]   wb_reg_pc_o,    // Per-core writeback program
                                                                              // counter, forced to zero while
                                                                              // the cluster boundary is
                                                                              // isolated.

  output logic  [smc_4core_cpu_pkg::NumCpuCores-1:0]    wdt_reset_o,    // Per-core watchdog timeout from
                                                                        // the cluster, forced low while
                                                                        // the cluster boundary is
                                                                        // isolated.

  output chipyard_4core_mem_pkg::rom_tilelink_req_t             rom_intf_req_o,  // TileLink A-channel request,
                                                                                 // D-channel ready, clock and reset
                                                                                 // from the cluster boot ROM port.
  input  chipyard_4core_mem_pkg::rom_tilelink_rsp_t             rom_intf_rsp_i,  // TileLink A-channel ready and
                                                                                 // D-channel response to the
                                                                                 // cluster boot ROM port.
  output chipyard_4core_mem_pkg::scratch_ram_req_t              scratch_ram_intf_req_o     [chipyard_4core_mem_pkg::NumSramBanks-1:0],    // Scratch RAM bank requests,
                                                                                                                                          // driven by the zero-fill
                                                                                                                                          // sequencer until the zero-fill
                                                                                                                                          // completes.
  input  chipyard_4core_mem_pkg::scratch_ram_rsp_t              scratch_ram_intf_rsp_i     [chipyard_4core_mem_pkg::NumSramBanks-1:0],    // Scratch RAM bank read data.
  output chipyard_4core_mem_pkg::l1_icache_tag_req_t            l1_icache_tag_intf_req_o   [chipyard_4core_mem_pkg::NumIcacheTagBanks-1:0],     // Instruction-cache tag bank
                                                                                                                                                // requests.
  input  chipyard_4core_mem_pkg::l1_icache_tag_rsp_t            l1_icache_tag_intf_rsp_i   [chipyard_4core_mem_pkg::NumIcacheTagBanks-1:0],     // Instruction-cache tag bank read
                                                                                                                                                // data.
  output chipyard_4core_mem_pkg::l1_icache_data_req_t           l1_icache_data_intf_req_o  [chipyard_4core_mem_pkg::NumIcacheDataBanks-1:0],     // Instruction-cache data bank
                                                                                                                                                 // requests.
  input  chipyard_4core_mem_pkg::l1_icache_data_rsp_t           l1_icache_data_intf_rsp_i  [chipyard_4core_mem_pkg::NumIcacheDataBanks-1:0],     // Instruction-cache data bank read
                                                                                                                                                 // data.
  output chipyard_4core_mem_pkg::l1_dcache_tag_req_t            l1_dcache_tag_intf_req_o   [chipyard_4core_mem_pkg::NumDcacheTagBanks-1:0],  // Data-cache tag bank requests.
  input  chipyard_4core_mem_pkg::l1_dcache_tag_rsp_t            l1_dcache_tag_intf_rsp_i   [chipyard_4core_mem_pkg::NumDcacheTagBanks-1:0],  // Data-cache tag bank read data.
  output chipyard_4core_mem_pkg::l1_dcache_data_req_t           l1_dcache_data_intf_req_o  [chipyard_4core_mem_pkg::NumDcacheDataBanks-1:0],  // Data-cache data bank requests.
  input  chipyard_4core_mem_pkg::l1_dcache_data_rsp_t           l1_dcache_data_intf_rsp_i  [chipyard_4core_mem_pkg::NumDcacheDataBanks-1:0],  // Data-cache data bank read data.

  input  logic                                            disable_sram_auto_init_i,  // High skips the scratch RAM
                                                                                     // zero-fill after
                                                                                     // mem_init_reset_ni releases.

  output logic                                            init_mem_done_o,  // High once the scratch RAM
                                                                            // zero-fill has completed or been
                                                                            // skipped.
  output logic [2:0]                                      mem_zero_state_debug_o,  // Scratch RAM zero-fill FSM
                                                                                   // state: 001 idle, 010 busy,
                                                                                   // 100 done.

  input  logic                                            test_en_i,  // Scan test mode enable for the
                                                                      // debug clock gate, the core reset
                                                                      // bypass and the cluster reset
                                                                      // synchronizer bypass.
  input  logic                                            scan_rst_ni  // Scan reset, active-low, that
                                                                       // replaces the core resets and
                                                                       // the outputs of the cluster reset
                                                                       // synchronizers while test_en_i
                                                                       // is high.
);
  // Mem Init signals
  chipyard_4core_mem_pkg::scratch_ram_req_t scratch_ram_intf_req_pre_init [chipyard_4core_mem_pkg::NumSramBanks-1:0];
  chipyard_4core_mem_pkg::scratch_ram_rsp_t scratch_ram_intf_rsp_pre_init [chipyard_4core_mem_pkg::NumSramBanks-1:0];

  typedef enum logic [2:0] {
    MEM_ZERO_IDLE = 3'b001,
    MEM_ZERO_BUSY = 3'b010,
    MEM_ZERO_DONE = 3'b100
  } zero_state_e;

  logic init_mem_enable;
  logic init_mem_complete, nxt_init_mem_complete;
  logic [chipyard_4core_mem_pkg::Smc4coreScratchRamAddrWidth-1:0] zero_addr, next_zero_addr;
  zero_state_e state, nxt_state;

  // ----------
  // Clock gate the debug module
  logic clock_en;
  logic debug_dmactive, debug_dmactiveAck;
  logic gated_debug_clock;

  prim_flop_3sync_r u_sync_debug_active (
    .clk_i(clk_i),
    .rst_ni(rst_debug_ni),
    .d_i(debug_dmactive),
    .q_o(debug_dmactiveAck)
  );

  `OCAH_FF(clock_en, debug_dmactiveAck, 1'b1, clk_i, rst_debug_ni)

  prim_clock_gating u_debug_clock_gate (
    .clk_i    (clk_i),
    .en_i     (clock_en),
    .test_en_i (test_en_i),
    .clk_o    (gated_debug_clock)
  );

  // cluster_ded has glitches because of uneven combo path, flop to mitigate CDC glitches
  logic [4-1:0][1-1:0] io_errors_uncorrectable_valid;
  logic [32-1:0][1-1:0] uncorrectable_2;

  `OCAH_FF(cluster_ded_o, |{io_errors_uncorrectable_valid, uncorrectable_2}, 1'b0, clk_i,
           rst_uncore_ni)

  // ----------
  // Cluster boundary isolation & clamping: isolate the L2-frontend AXI slave +
  // MMIO master and clamp wb_pc/wdt_reset so reset-domain glitches can't leak out.

  localparam int ClusterIsolateCycles = 4;

  logic cluster_boundary_isolate;
  logic cluster_boundary_ready;
  logic [ClusterIsolateCycles-1:0] cluster_boundary_isolate_shift;

  smc_pkg::smc_cpu_l2_frontend_axi_req_t  l2_frontend_axi_isolated_req;
  smc_pkg::smc_cpu_l2_frontend_axi_resp_t l2_frontend_axi_isolated_resp;
  logic l2_frontend_isolated;

  logic mmio_isolated;

  // MMIO AXI cache override - force modifiable bit for CPU transactions
  axi_pkg::cache_t mmio_aw_cache_raw;
  axi_pkg::cache_t mmio_ar_cache_raw;

  // CPU-side (pre-isolation) MMIO master signals fed into the isolate slave port
  smc_pkg::smc_cpu_mmio_axi_req_t  mmio_axi_cpu_req;
  smc_pkg::smc_cpu_mmio_axi_resp_t mmio_axi_cpu_resp;

  // Raw (pre-clamp) status crossings driven by DigitalTop
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0][1-1:0]  wb_pc_valid_raw;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0][58-1:0] wb_reg_pc_raw;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0]         wdt_reset_raw;

  // Ready to connect: mem init, uncore out of reset (HW/cold-boot backstop),
  // no isolate request -> immediate isolate, delayed de-isolate via shift below.
  // A core held in reset does not isolate: the cluster acks probes on its behalf.
  assign cluster_boundary_ready = init_mem_complete & rst_uncore_ni & ~isolate_req_i;

  // Delays de-isolation by ClusterIsolateCycles after the boundary is ready.
  `OCAH_FF(cluster_boundary_isolate_shift, {
           cluster_boundary_isolate_shift[ClusterIsolateCycles-2:0], cluster_boundary_ready}, '0,
           clk_i, rst_uncore_ni)

  // Isolate immediately when not ready; release only after ready holds for the full shift depth.
  assign cluster_boundary_isolate = ~cluster_boundary_ready
                                    | ~cluster_boundary_isolate_shift[ClusterIsolateCycles-1];

  axi_isolate #(
    .NumPending          (4),
    .TerminateTransaction(1'b0),  // Block transactions instead of terminating them
    .AtopSupport         (1'b0),
    .AxiAddrWidth        (smc_pkg::AxiAddrWidth),
    .AxiDataWidth        (smc_pkg::AxiDataWidth),
    .AxiIdWidth          (smc_pkg::SmcCpuL2FrontendAxiIdWidth),
    .AxiUserWidth        (smc_pkg::AxiUserWidth),
    .axi_req_t           (smc_pkg::smc_cpu_l2_frontend_axi_req_t),
    .axi_resp_t          (smc_pkg::smc_cpu_l2_frontend_axi_resp_t)
  ) u_l2_frontend_axi_isolate (
    .clk_i       (clk_i),
    .rst_ni      (rst_isolate_ni),
    .slv_req_i   (l2_frontend_axi_req_i),
    .slv_resp_o  (l2_frontend_axi_resp_o),
    .mst_req_o   (l2_frontend_axi_isolated_req),
    .mst_resp_i  (l2_frontend_axi_isolated_resp),
    .isolate_i   (cluster_boundary_isolate),
    .flush_i     (isolate_flush_i),
    .isolated_o  (l2_frontend_isolated)
  );

  // MMIO master AXI isolation (CPU = slave side, external fabric = master side)
  axi_isolate #(
    .NumPending          (4),
    .TerminateTransaction(1'b1),    // terminate MMIO in case of x prop issues during reset
    .AtopSupport         (1'b0),
    .AxiAddrWidth        (smc_pkg::AxiAddrWidth),
    .AxiDataWidth        (smc_pkg::AxiDataWidth),
    .AxiIdWidth          (smc_pkg::SmcCpuMmioAxiIdWidth),
    .AxiUserWidth        (smc_pkg::AxiUserWidth),
    .axi_req_t           (smc_pkg::smc_cpu_mmio_axi_req_t),
    .axi_resp_t          (smc_pkg::smc_cpu_mmio_axi_resp_t)
  ) u_mmio_axi_isolate (
    .clk_i       (clk_i),
    .rst_ni      (rst_isolate_ni),
    .slv_req_i   (mmio_axi_cpu_req),
    .slv_resp_o  (mmio_axi_cpu_resp),
    .mst_req_o   (mmio_axi_req_o),
    .mst_resp_i  (mmio_axi_resp_i),
    .isolate_i   (cluster_boundary_isolate),
    .flush_i     (isolate_flush_i),
    .isolated_o  (mmio_isolated)
  );

  // Clamp the non-AXI status crossings to safe constants while isolated.
  assign wb_pc_valid_o = cluster_boundary_isolate ? '0 : wb_pc_valid_raw;
  assign wb_reg_pc_o   = cluster_boundary_isolate ? '0 : wb_reg_pc_raw;
  assign wdt_reset_o   = cluster_boundary_isolate ? '0 : wdt_reset_raw;

  // Cluster boundary fully isolated when both AXI paths have drained & isolated.
  assign drained_o = l2_frontend_isolated & mmio_isolated;

  // Core Reset Logic (Wait until init_mem_complete is asserted)

  logic rst_uncore;
  logic rst_debug;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0] int_rst_core;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0] int_rst_core_n;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0] func_rst_core_n;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0] mem_init_core_reset_n;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0] hart_reset_n;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0] hart_reset_req_async;
  logic [smc_4core_cpu_pkg::NumCpuCores-1:0] hart_reset_req;

  prim_inv u_uncore_reset_inv (
    .in_i  (rst_uncore_ni),
    .out_o (rst_uncore)
  );

  prim_inv u_debug_reset_inv (
    .in_i  (rst_debug_ni),
    .out_o (rst_debug)
  );

  prim_and2 #(
    .Width(smc_4core_cpu_pkg::NumCpuCores)
  ) u_mem_init_core_reset_and (
    .in0_i ({smc_4core_cpu_pkg::NumCpuCores{init_mem_complete}}),
    .in1_i (rst_core_ni),
    .out_o (mem_init_core_reset_n)
  );

  // The debug module raises hart_reset_req_async on TCK. Launching the tile reset from clk_i keeps
  // its assertion off the clk_i edge that samples the tile's bus-error interrupt, so the PLIC
  // gateway never sees the interrupt fall between its two sampling flops.
  for (genvar core = 0; core < smc_4core_cpu_pkg::NumCpuCores; core++) begin : gen_hart_reset_inv
    prim_flop_3sync_r u_hart_reset_sync (
      .clk_i (clk_i),
      .d_i   (hart_reset_req_async[core]),
      .rst_ni(rst_debug_ni),
      .q_o   (hart_reset_req[core])
    );

    prim_inv u_hart_reset_inv (
      .in_i  (hart_reset_req[core]),
      .out_o (hart_reset_n[core])
    );
  end

  prim_and2 #(
    .Width(smc_4core_cpu_pkg::NumCpuCores)
  ) u_hart_core_reset_and (
    .in0_i (mem_init_core_reset_n),
    .in1_i (hart_reset_n),
    .out_o (func_rst_core_n)
  );

  for (genvar core = 0; core < smc_4core_cpu_pkg::NumCpuCores; core++) begin : gen_core_reset_inv
    prim_rst_mux2_hf_n u_core_reset_scan_bypass (
      .rst0_ni (func_rst_core_n[core]),
      .rst1_ni (scan_rst_ni),
      .sel_i   (test_en_i),
      .rst_no  (int_rst_core_n[core])
    );

    prim_inv u_core_reset_inv (
      .in_i  (int_rst_core_n[core]),
      .out_o (int_rst_core[core])
    );
  end

  // ----------
  // Instantiate DigitalTop
  OCAH4CORECluster_DigitalTop u_digital_top (
    .test_en_i   (test_en_i),
    .scan_rst_ni (scan_rst_ni),

    // Memory interfaces (outputs from DigitalTop)
    .rom_intf_req(rom_intf_req_o),
    .rom_intf_rsp(rom_intf_rsp_i),
    .scratch_ram_intf_req(scratch_ram_intf_req_pre_init),
    .scratch_ram_intf_rsp(scratch_ram_intf_rsp_pre_init),
    .l1_icache_tag_intf_req(l1_icache_tag_intf_req_o),
    .l1_icache_tag_intf_rsp(l1_icache_tag_intf_rsp_i),
    .l1_icache_data_intf_req(l1_icache_data_intf_req_o),
    .l1_icache_data_intf_rsp(l1_icache_data_intf_rsp_i),
    .l1_dcache_tag_intf_req(l1_dcache_tag_intf_req_o),
    .l1_dcache_tag_intf_rsp(l1_dcache_tag_intf_rsp_i),
    .l1_dcache_data_intf_req(l1_dcache_data_intf_req_o),
    .l1_dcache_data_intf_rsp(l1_dcache_data_intf_rsp_i),

    // Status outputs
    .o_io_errors_uncorrectable_valid(io_errors_uncorrectable_valid),
    .o_uncorrectable_2(uncorrectable_2),
    .o_wb_pc_valid(wb_pc_valid_raw),
    .o_wb_reg_pc(wb_reg_pc_raw),

    // Clock and reset domains
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_uncore_clock(clk_i),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_uncore_reset(rst_uncore),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_3_clock(clk_i),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_3_reset(int_rst_core[3]),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_2_clock(clk_i),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_2_reset(int_rst_core[2]),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_1_clock(clk_i),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_1_reset(int_rst_core[1]),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_0_clock(clk_i),
    .auto_chipyard_prcictrl_domain_resetSynchronizer_in_member_allClocks_core_0_reset(int_rst_core[0]),

    // Clock outputs
    .auto_cbus_fixedClockNode_anon_out_clock(), // unused
    .auto_cbus_fixedClockNode_anon_out_reset(), // unused
    .auto_fbus_fixedClockNode_anon_out_clock(), // unused
    .auto_sbus_fixedClockNode_anon_out_clock(), // unused

    // Reset control
    .resetctrl_hartResetReq_3 (hart_reset_req_async[3]),
    .resetctrl_hartResetReq_2 (hart_reset_req_async[2]),
    .resetctrl_hartResetReq_1 (hart_reset_req_async[1]),
    .resetctrl_hartResetReq_0 (hart_reset_req_async[0]),
    .resetctrl_hartIsInReset_3(int_rst_core[3]),
    .resetctrl_hartIsInReset_2(int_rst_core[2]),
    .resetctrl_hartIsInReset_1(int_rst_core[1]),
    .resetctrl_hartIsInReset_0(int_rst_core[0]),

    // WDT reset control
    .wdt_0_corerst(int_rst_core[0]),
    .wdt_0_rst    (wdt_reset_raw[0]),
    .wdt_1_corerst(int_rst_core[1]),
    .wdt_1_rst    (wdt_reset_raw[1]),
    .wdt_2_corerst(int_rst_core[2]),
    .wdt_2_rst    (wdt_reset_raw[2]),
    .wdt_3_corerst(int_rst_core[3]),
    .wdt_3_rst    (wdt_reset_raw[3]),

    // Debug interface
    .debug_clock(gated_debug_clock),
    .debug_reset(rst_debug),
    .debug_dmactive(debug_dmactive),
    .debug_dmactiveAck(debug_dmactiveAck),

    .debug_systemjtag_jtag_TCK(smc_cpu_jtag_TCK_i),
    .debug_systemjtag_jtag_TMS(smc_cpu_jtag_TMS_i),
    .debug_systemjtag_jtag_TDI(smc_cpu_jtag_TDI_i),
    .debug_systemjtag_jtag_TDO_data(smc_cpu_jtag_TDO_data_o),
    .debug_systemjtag_reset(smc_cpu_jtag_reset_i),
    .debug_systemjtag_mfr_id(smc_cpu_jtag_mfr_id_i),
    .debug_systemjtag_part_number(smc_cpu_jtag_part_number_i),
    .debug_systemjtag_version(smc_cpu_jtag_version_i),

    // MMIO AXI interface (outputs from DigitalTop)
    .mmio_axi4_0_aw_ready(mmio_axi_cpu_resp.aw_ready),
    .mmio_axi4_0_aw_valid(mmio_axi_cpu_req.aw_valid),
    .mmio_axi4_0_aw_bits_id(mmio_axi_cpu_req.aw.id),
    .mmio_axi4_0_aw_bits_addr(mmio_axi_cpu_req.aw.addr),
    .mmio_axi4_0_aw_bits_len(mmio_axi_cpu_req.aw.len),
    .mmio_axi4_0_aw_bits_size(mmio_axi_cpu_req.aw.size),
    .mmio_axi4_0_aw_bits_burst(mmio_axi_cpu_req.aw.burst),
    .mmio_axi4_0_aw_bits_lock(mmio_axi_cpu_req.aw.lock),
    .mmio_axi4_0_aw_bits_cache(mmio_aw_cache_raw),
    .mmio_axi4_0_aw_bits_prot(mmio_axi_cpu_req.aw.prot),
    .mmio_axi4_0_aw_bits_qos(mmio_axi_cpu_req.aw.qos),
    .mmio_axi4_0_w_ready(mmio_axi_cpu_resp.w_ready),
    .mmio_axi4_0_w_valid(mmio_axi_cpu_req.w_valid),
    .mmio_axi4_0_w_bits_data(mmio_axi_cpu_req.w.data),
    .mmio_axi4_0_w_bits_strb(mmio_axi_cpu_req.w.strb),
    .mmio_axi4_0_w_bits_last(mmio_axi_cpu_req.w.last),
    .mmio_axi4_0_b_ready(mmio_axi_cpu_req.b_ready),
    .mmio_axi4_0_b_valid(mmio_axi_cpu_resp.b_valid),
    .mmio_axi4_0_b_bits_id(mmio_axi_cpu_resp.b.id),
    .mmio_axi4_0_b_bits_resp(mmio_axi_cpu_resp.b.resp),
    .mmio_axi4_0_ar_ready(mmio_axi_cpu_resp.ar_ready),
    .mmio_axi4_0_ar_valid(mmio_axi_cpu_req.ar_valid),
    .mmio_axi4_0_ar_bits_id(mmio_axi_cpu_req.ar.id),
    .mmio_axi4_0_ar_bits_addr(mmio_axi_cpu_req.ar.addr),
    .mmio_axi4_0_ar_bits_len(mmio_axi_cpu_req.ar.len),
    .mmio_axi4_0_ar_bits_size(mmio_axi_cpu_req.ar.size),
    .mmio_axi4_0_ar_bits_burst(mmio_axi_cpu_req.ar.burst),
    .mmio_axi4_0_ar_bits_lock(mmio_axi_cpu_req.ar.lock),
    .mmio_axi4_0_ar_bits_cache(mmio_ar_cache_raw),
    .mmio_axi4_0_ar_bits_prot(mmio_axi_cpu_req.ar.prot),
    .mmio_axi4_0_ar_bits_qos(mmio_axi_cpu_req.ar.qos),
    .mmio_axi4_0_r_ready(mmio_axi_cpu_req.r_ready),
    .mmio_axi4_0_r_valid(mmio_axi_cpu_resp.r_valid),
    .mmio_axi4_0_r_bits_id(mmio_axi_cpu_resp.r.id),
    .mmio_axi4_0_r_bits_data(mmio_axi_cpu_resp.r.data),
    .mmio_axi4_0_r_bits_resp(mmio_axi_cpu_resp.r.resp),
    .mmio_axi4_0_r_bits_last(mmio_axi_cpu_resp.r.last),

    // L2 Frontend Bus AXI interface (inputs to DigitalTop) - using isolated signals
    .l2_frontend_bus_axi4_0_aw_ready(l2_frontend_axi_isolated_resp.aw_ready),
    .l2_frontend_bus_axi4_0_aw_valid(l2_frontend_axi_isolated_req.aw_valid),
    .l2_frontend_bus_axi4_0_aw_bits_id(l2_frontend_axi_isolated_req.aw.id),
    .l2_frontend_bus_axi4_0_aw_bits_addr({24'b0, l2_frontend_axi_isolated_req.aw.addr}),
    .l2_frontend_bus_axi4_0_aw_bits_len(l2_frontend_axi_isolated_req.aw.len),
    .l2_frontend_bus_axi4_0_aw_bits_size(l2_frontend_axi_isolated_req.aw.size),
    .l2_frontend_bus_axi4_0_aw_bits_burst(l2_frontend_axi_isolated_req.aw.burst),
    .l2_frontend_bus_axi4_0_aw_bits_lock(l2_frontend_axi_isolated_req.aw.lock),
    .l2_frontend_bus_axi4_0_aw_bits_cache(l2_frontend_axi_isolated_req.aw.cache),
    .l2_frontend_bus_axi4_0_aw_bits_prot(l2_frontend_axi_isolated_req.aw.prot),
    .l2_frontend_bus_axi4_0_aw_bits_qos(l2_frontend_axi_isolated_req.aw.qos),
    .l2_frontend_bus_axi4_0_w_ready(l2_frontend_axi_isolated_resp.w_ready),
    .l2_frontend_bus_axi4_0_w_valid(l2_frontend_axi_isolated_req.w_valid),
    .l2_frontend_bus_axi4_0_w_bits_data(l2_frontend_axi_isolated_req.w.data),
    .l2_frontend_bus_axi4_0_w_bits_strb(l2_frontend_axi_isolated_req.w.strb),
    .l2_frontend_bus_axi4_0_w_bits_last(l2_frontend_axi_isolated_req.w.last),
    .l2_frontend_bus_axi4_0_b_ready(l2_frontend_axi_isolated_req.b_ready),
    .l2_frontend_bus_axi4_0_b_valid(l2_frontend_axi_isolated_resp.b_valid),
    .l2_frontend_bus_axi4_0_b_bits_id(l2_frontend_axi_isolated_resp.b.id),
    .l2_frontend_bus_axi4_0_b_bits_resp(l2_frontend_axi_isolated_resp.b.resp),
    .l2_frontend_bus_axi4_0_ar_ready(l2_frontend_axi_isolated_resp.ar_ready),
    .l2_frontend_bus_axi4_0_ar_valid(l2_frontend_axi_isolated_req.ar_valid),
    .l2_frontend_bus_axi4_0_ar_bits_id(l2_frontend_axi_isolated_req.ar.id),
    .l2_frontend_bus_axi4_0_ar_bits_addr({24'b0, l2_frontend_axi_isolated_req.ar.addr}),
    .l2_frontend_bus_axi4_0_ar_bits_len(l2_frontend_axi_isolated_req.ar.len),
    .l2_frontend_bus_axi4_0_ar_bits_size(l2_frontend_axi_isolated_req.ar.size),
    .l2_frontend_bus_axi4_0_ar_bits_burst(l2_frontend_axi_isolated_req.ar.burst),
    .l2_frontend_bus_axi4_0_ar_bits_lock(l2_frontend_axi_isolated_req.ar.lock),
    .l2_frontend_bus_axi4_0_ar_bits_cache(l2_frontend_axi_isolated_req.ar.cache),
    .l2_frontend_bus_axi4_0_ar_bits_prot(l2_frontend_axi_isolated_req.ar.prot),
    .l2_frontend_bus_axi4_0_ar_bits_qos(l2_frontend_axi_isolated_req.ar.qos),
    .l2_frontend_bus_axi4_0_r_ready(l2_frontend_axi_isolated_req.r_ready),
    .l2_frontend_bus_axi4_0_r_valid(l2_frontend_axi_isolated_resp.r_valid),
    .l2_frontend_bus_axi4_0_r_bits_id(l2_frontend_axi_isolated_resp.r.id),
    .l2_frontend_bus_axi4_0_r_bits_data(l2_frontend_axi_isolated_resp.r.data),
    .l2_frontend_bus_axi4_0_r_bits_resp(l2_frontend_axi_isolated_resp.r.resp),
    .l2_frontend_bus_axi4_0_r_bits_last(l2_frontend_axi_isolated_resp.r.last),

    // Reset vectors
    .reset_vector_0(reset_vector_i[0]),
    .reset_vector_1(reset_vector_i[1]),
    .reset_vector_2(reset_vector_i[2]),
    .reset_vector_3(reset_vector_i[3]),

    // Interrupts
    .interrupts(interrupts_i)
  );

  // MMIO CPU-side struct completion (feeds the isolate slave port)
  assign mmio_axi_cpu_req.aw.region = axi_pkg::region_t'(0);
  assign mmio_axi_cpu_req.aw.atop   = axi_pkg::atop_t'(0);
  assign mmio_axi_cpu_req.aw.user   = smc_pkg::smc_cpu_mmio_axi_id_t'(0);
  assign mmio_axi_cpu_req.w.user    = smc_pkg::smc_cpu_mmio_axi_id_t'(0);
  assign mmio_axi_cpu_req.ar.region = axi_pkg::region_t'(0);
  assign mmio_axi_cpu_req.ar.user   = smc_pkg::smc_cpu_mmio_axi_id_t'(0);
  // Force modifiable bit (AXCACHE[1]) for CPU-originated MMIO transactions
  assign mmio_axi_cpu_req.aw.cache  = mmio_aw_cache_raw | axi_pkg::CACHE_MODIFIABLE;
  assign mmio_axi_cpu_req.ar.cache  = mmio_ar_cache_raw | axi_pkg::CACHE_MODIFIABLE;

  // Connect unconnected L2 Frontend AXI response signals to safe defaults
  // These are signals that should be driven by DigitalTop but aren't connected to ports
  assign l2_frontend_axi_isolated_resp.b.user = smc_pkg::smc_cpu_l2_frontend_axi_id_t'(0);  // No user data
  assign l2_frontend_axi_isolated_resp.r.user = smc_pkg::smc_cpu_l2_frontend_axi_id_t'(0);  // No user data

  // RAM initialization

  `OCAH_FF(state, nxt_state, MEM_ZERO_IDLE, clk_i, mem_init_reset_ni)
  `OCAH_FF(zero_addr, next_zero_addr, '0, clk_i, mem_init_reset_ni)
  `OCAH_FF(init_mem_complete, nxt_init_mem_complete, 1'b0, clk_i, mem_init_reset_ni)

  always_comb begin
    nxt_state = state;
    next_zero_addr = zero_addr;
    nxt_init_mem_complete = init_mem_complete;
    init_mem_enable = 1'b0;
    unique case (state)
      MEM_ZERO_IDLE: begin
        if (disable_sram_auto_init_i) begin
          nxt_state = MEM_ZERO_DONE;
        end else begin
          nxt_state = MEM_ZERO_BUSY;
          next_zero_addr = '0;
        end
      end
      MEM_ZERO_BUSY: begin
        if (disable_sram_auto_init_i) begin
          nxt_state = MEM_ZERO_DONE;
          init_mem_enable = 1'b0;
        end else begin
          init_mem_enable = 1'b1;
          if (&zero_addr) begin
            nxt_state = MEM_ZERO_DONE;
            nxt_init_mem_complete = 1'b1;
          end else begin
            next_zero_addr = zero_addr + chipyard_4core_mem_pkg::Smc4coreScratchRamAddrWidth'(1);
          end
        end
      end
      MEM_ZERO_DONE: begin
        // Terminal State
        nxt_init_mem_complete = 1'b1;
        nxt_state = MEM_ZERO_DONE;
      end
      default: begin
        nxt_state = MEM_ZERO_IDLE;
      end
    endcase
  end

  for (genvar i = 0; i < chipyard_4core_mem_pkg::NumSramBanks; i++) begin : gen_scratch_rams
    // When PRST is de-asserted, we initialize the SMC scratch with all zeroes
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamAddrWidth-1:0] muxed_addr;
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamDataWidth-1:0] muxed_wdata;
    logic muxed_en;
    logic muxed_wmode;

    assign muxed_addr = init_mem_complete ? scratch_ram_intf_req_pre_init[i].addr : zero_addr;
    assign muxed_wdata = init_mem_complete ? scratch_ram_intf_req_pre_init[i].wdata : '0;
    assign muxed_en = init_mem_complete ? scratch_ram_intf_req_pre_init[i].en : init_mem_enable;
    assign muxed_wmode = init_mem_complete ? scratch_ram_intf_req_pre_init[i].wmode : 1'b1;

    assign scratch_ram_intf_req_o[i].addr         = muxed_addr;
    assign scratch_ram_intf_req_o[i].clk          = scratch_ram_intf_req_pre_init[i].clk;
    assign scratch_ram_intf_req_o[i].wdata        = muxed_wdata;
    assign scratch_ram_intf_rsp_pre_init[i].rdata = scratch_ram_intf_rsp_i[i].rdata;
    assign scratch_ram_intf_req_o[i].en           = muxed_en;
    assign scratch_ram_intf_req_o[i].wmode        = muxed_wmode;
    assign scratch_ram_intf_req_o[i].wmask        = scratch_ram_intf_req_pre_init[i].wmask;
  end

  assign init_mem_done_o = init_mem_complete;
  assign mem_zero_state_debug_o = state;

`ifndef SYNTHESIS
`ifndef EMULATION
  initial begin
    wait (mem_init_reset_ni == 1'b0);
    $display("%m: Initializing SMC Scratch Ram Banks (write zeros)");
    wait (init_mem_complete);
    $display("%m: Initializing complete");
  end
`endif
`endif

endmodule
