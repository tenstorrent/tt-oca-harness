// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Generate SMC cold, warm, cool, and domain resets.
//
// Combines powergood, the external cold reset, the cool-reset pin, the sequence cool reset, the
// watchdogs and the fuse reset into primary, warm and watchdog resets synchronized to the
// SMC, reference and peripheral clocks. Exposes subsystem isolation, memory-repair skip, and the
// cool reset distributed to other chiplets.
// Drives the per-subsystem reset controls and the sync IRQ from the reset-unit registers.
// JTAG overrides the fuse, cold, cool, warm and per-subsystem resets; test_en_i
// substitutes scan_rst_ni for the synchronized resets.

module smc_reset_unit (

  input  logic                                   clk_ref_i,  // Reference clock for the powergood
                                                             // stretcher, reset de-glitchers and
                                                             // reset timeout counters.
  input  logic                                   clk_smc_i,  // SMC core clock for the reset-unit
                                                             // registers and isolation logic.
  input  logic                                   clk_periph_i,  // Peripheral clock; only the
                                                                // peripheral-clock primary reset
                                                                // synchronizer uses it.

  input  logic                                   powergood_i,  // Power-good from the pad,
                                                               // active-high; holds the cold,
                                                               // primary and warm resets asserted
                                                               // while low, and its release is
                                                               // stretched 32 reference clock
                                                               // cycles to form powergood_stable_o.
  output logic                                   powergood_stable_o,  // Powergood after the stretcher: falls
                                                                      // asynchronously with powergood_i and rises
                                                                      // 32 reference clock cycles after it.

  input  logic                                   rst_cold_ni,  // External cold reset, active-low,
                                                               // before the JTAG override;
                                                               // de-glitched over 32 reference
                                                               // clock cycles and its release
                                                               // extended by 255 cycles.

  input  logic                                   fuse_reset_ni,  // Active-low reset that the eFuse
                                                                 // controller releases once fuse
                                                                 // sensing completes; after the
                                                                 // JTAG override it holds the warm
                                                                 // reset and rst_fuse_smc_clk_no
                                                                 // asserted.

  output logic                                   rst_cold_stable_ref_clk_no,  // De-glitched and extended cold
                                                                              // reset, active-low, with
                                                                              // deassertion synchronized to the
                                                                              // reference clock; also resets the
                                                                              // reset timeout counters.
  output logic                                   rst_cold_stable_smc_clk_no,  // De-glitched and extended cold
                                                                              // reset, active-low, with
                                                                              // deassertion synchronized to the
                                                                              // SMC core clock; also resets the
                                                                              // isolation registers.

  input  smc_pkg::jtag_smc_reset_ctrl_t          jtag_reset_ctrl_i,  // JTAG reset overrides in the TCK domain: an
                                                                     // override select and value for the fuse,
                                                                     // cold, cool, and warm resets and for each
                                                                     // subsystem's cold and warm reset.

  input  smc_pkg::smc_axil_32_32_req_t           reg_axi_lite_req_i,  // AXI-Lite Register
                                                                      // Interface request.
  output smc_pkg::smc_axil_32_32_resp_t          reg_axi_lite_resp_o,  // AXI-Lite Register
                                                                       // Interface response.

  input  logic                                   rst_ext_wdt_ni,  // External watchdog reset,
                                                                  // active-low and asynchronous;
                                                                  // asserts the WDT reset and,
                                                                  // through it, the warm reset.
  input  logic                                   smc_wdt_first_timeout_i,  // SMC CPU watchdog first-timeout indication,
                                                                           // the OR of the per-core watchdog timeouts;
                                                                           // not used by the reset logic.
  input  logic                                   smc_wdt_second_timeout_i,  // SMC CPU watchdog second-timeout
                                                                            // indication, active-high; asserts the WDT
                                                                            // reset and, through it, the warm reset.

  input  logic                                   isolate_req_pin_i,  // Isolation request from the
                                                                     // external pin, active-high,
                                                                     // synchronized to the SMC core
                                                                     // clock; raises the isolate_req_o
                                                                     // bits enabled in
                                                                     // ISOLATE_REQ_PINEN_REG and
                                                                     // skip_mem_repair_o.
  input  logic                                   isolate_sequence_trigger_i,  // Isolation sequence
                                                                              // trigger, active-high; its
                                                                              // rising edge sets
                                                                              // ISOLATE_REQ_SMC and starts
                                                                              // the reset timeout counters.
  input  logic                                   rst_cool_ni,  // Cool reset from the pin,
                                                               // active-low; de-glitched over 32
                                                               // reference clock cycles into the
                                                               // primary reset, and recorded as the
                                                               // cool reset cause in
                                                               // ISOLATE_REQ_VIS.
  input  logic [31:0]                            isolate_req_ack_i,  // Isolation acknowledge, one bit
                                                                     // per isolate_req_o bit,
                                                                     // active-high, asynchronous; ends
                                                                     // the isolation wait early once
                                                                     // every ISOLATE_REQ_SMCEN-enabled
                                                                     // bit is high. Must fall before
                                                                     // isolate_req_o[i] does.
  output logic [31:0]                            isolate_req_o,  // Per-subsystem isolation requests
                                                                 // on the SMC core clock:
                                                                 // ISOLATE_REQ_REG, OR the
                                                                 // pin-enabled bits while the pin
                                                                 // is high, OR the SMCEN-enabled
                                                                 // bits while ISOLATE_REQ_SMC is
                                                                 // set.
  output logic                                   skip_mem_repair_o,  // High while the isolate pin
                                                                     // or ISOLATE_REQ_SMC is set,
                                                                     // to skip memory repair and
                                                                     // MBIST during isolation.
  output logic                                   rst_cool_no,  // Sequence cool reset after the JTAG
                                                               // override, active-low, on the
                                                               // reference clock; also asserts
                                                               // the primary reset and is sent
                                                               // to other chiplets.

  input  logic [31:0]                            ss_reset_complete_i,  // Reset-complete indication from each
                                                                       // subsystem, one bit per subsystem;
                                                                       // synchronized to the SMC core clock and
                                                                       // reported in the SS_RESET_COMPLETE
                                                                       // register.
  output logic [31:0]                            ss_config_o,  // Per-subsystem configuration bits
                                                               // from the SS_CONFIG register,
                                                               // lockable per bit through
                                                               // SS_CONFIG_LOCK; cleared by the
                                                               // primary reset.
  output smc_reset_unit_pkg::reset_ctrl_t        ss_reset_ctrl_o[31:0],  // Per-subsystem reset controls from the
                                                                         // reset-unit registers: cold and warm resets
                                                                         // after the JTAG override, the hold
                                                                         // qualifiers, and force-to-reference-clock.
                                                                         // The resets leave unsynchronized; each
                                                                         // subsystem synchronizes them.

  output logic                                   rst_primary_ref_clk_no,  // Primary reset, active-low, with
                                                                          // deassertion synchronized to the reference
                                                                          // clock.
  output logic                                   rst_primary_smc_clk_no,  // Primary reset, active-low, with
                                                                          // deassertion synchronized to the SMC core
                                                                          // clock.
  output logic                                   rst_warm_smc_clk_no,  // Warm reset, active-low, with deassertion
                                                                       // synchronized to the SMC core clock; also
                                                                       // asserted by the primary, watchdog, and
                                                                       // fuse resets.
  output logic                                   rst_fuse_smc_clk_no,  // Fuse reset after the JTAG override,
                                                                       // active-low, with deassertion
                                                                       // synchronized to the SMC core clock.
  output logic                                   rst_fuse_delayed_smc_clk_no,  // rst_fuse_smc_clk_no after 16 SMC
                                                                               // clock pipe stages reset by the
                                                                               // primary reset; scan_rst_ni while
                                                                               // test_en_i is high.
  output logic                                   rst_wdt_smc_clk_no,  // Watchdog reset, active-low, asserted by
                                                                      // the external watchdog reset or the SMC
                                                                      // watchdog second timeout; deassertion
                                                                      // synchronized to the SMC core clock.
  output logic                                   rst_primary_periph_clk_no,  // Primary reset, active-low, with
                                                                             // deassertion synchronized to the peripheral
                                                                             // clock.

  output logic                                   sync_irq_o,  // Global sync bit, driven directly by
                                                              // the SYNC_REG register.

  input  logic                                   test_en_i,  // Scan test mode enable, active-high;
                                                             // selects scan_rst_ni in place of the
                                                             // stretched powergood and the
                                                             // synchronized cold, primary, warm and
                                                             // WDT resets and in place of
                                                             // rst_fuse_delayed_smc_clk_no.
  input  logic                                   scan_rst_ni  // Scan reset, active-low, that
                                                              // replaces the stretched powergood
                                                              // and the synchronized resets while
                                                              // test_en_i is high.

);

  logic rst_primary_n;
  logic rst_warm_n;
  logic rst_cool_from_flr_n;
  logic rst_wdt_n;

  /////////////////////
  // Reset Overrides //
  /////////////////////

  logic rst_cold_int_n;
  logic rst_cool_from_flr_int_n;
  logic rst_warm_int_n;

  smc_reset_unit_pkg::reset_ctrl_t ss_reset_ctrl_intermediate[31:0];
  logic fuse_reset_n; // post jtag override

  //////////////////////////////////////////////////////////////////////////
  // Cold Reset Post De-glitcher Synchronized to Reference and SMC clocks //
  //////////////////////////////////////////////////////////////////////////

  logic rst_cold_stable_n;
  logic rst_cold_ref_n, rst_cold_smc_n;
  logic rst_cool_pin_stable_n;

  ///////////////////////////////////
  // Reset Unit Register Interface //
  ///////////////////////////////////

  reset_unit_reg_pkg::reset_unit__in_t    hwif_in;
  reset_unit_reg_pkg::reset_unit__in_t    hwif_in_subsys;
  reset_unit_reg_pkg::reset_unit__in_t    hwif_in_cool;
  reset_unit_reg_pkg::reset_unit__out_t   hwif_out;

  // Combine hwif_in signals from different modules
  // Each module drives different fields of the struct
  always_comb begin
    hwif_in = '{default: '0};  // Default all fields to zero

    // Fields driven by smc_subsystem_resets
    hwif_in.SS_RESET_COMPLETE = hwif_in_subsys.SS_RESET_COMPLETE;
    hwif_in.SS_CONFIG         = hwif_in_subsys.SS_CONFIG;
    hwif_in.SS_COLD_RESET_N   = hwif_in_subsys.SS_COLD_RESET_N;

    // Fields driven by smc_cool_reset_wrap
    hwif_in.ISOLATE_REQ_VIS                     = hwif_in_cool.ISOLATE_REQ_VIS;
    hwif_in.ISOLATE_REQ_REG                     = hwif_in_cool.ISOLATE_REQ_REG;
    hwif_in.ISOLATE_REQ_PINEN_REG               = hwif_in_cool.ISOLATE_REQ_PINEN_REG;
    hwif_in.ISOLATE_REQ_SMC_REG                 = hwif_in_cool.ISOLATE_REQ_SMC_REG;
    hwif_in.ISOLATE_REQ_SMCEN_REG               = hwif_in_cool.ISOLATE_REQ_SMCEN_REG;
    hwif_in.ISOLATE_REQ_FLR_COUNTER_VALUE       = hwif_in_cool.ISOLATE_REQ_FLR_COUNTER_VALUE;
    hwif_in.ISOLATE_REQ_FLR_RESET_COUNTER_VALUE = hwif_in_cool.ISOLATE_REQ_FLR_RESET_COUNTER_VALUE;
    hwif_in.ISOLATE_REQ_ACK_CAPTURE             = hwif_in_cool.ISOLATE_REQ_ACK_CAPTURE;

    // Fields driven by captured straps
  end

  reset_unit_reg u_reset_unit_reg (
    .clk            (clk_smc_i),
    .arst_n         (rst_primary_smc_clk_no),

    .s_axil_awvalid (reg_axi_lite_req_i.aw_valid),
    .s_axil_awaddr  (reg_axi_lite_req_i.aw.addr[reset_unit_reg_pkg::RESET_UNIT_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_awprot  (reg_axi_lite_req_i.aw.prot),
    .s_axil_wvalid  (reg_axi_lite_req_i.w_valid),
    .s_axil_wdata   (reg_axi_lite_req_i.w.data),
    .s_axil_wstrb   (reg_axi_lite_req_i.w.strb),
    .s_axil_bready  (reg_axi_lite_req_i.b_ready),
    .s_axil_arvalid (reg_axi_lite_req_i.ar_valid),
    .s_axil_araddr  (reg_axi_lite_req_i.ar.addr[reset_unit_reg_pkg::RESET_UNIT_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_arprot  (reg_axi_lite_req_i.ar.prot),
    .s_axil_rready  (reg_axi_lite_req_i.r_ready),

    .s_axil_awready (reg_axi_lite_resp_o.aw_ready),
    .s_axil_wready  (reg_axi_lite_resp_o.w_ready),
    .s_axil_bvalid  (reg_axi_lite_resp_o.b_valid),
    .s_axil_bresp   (reg_axi_lite_resp_o.b.resp),
    .s_axil_arready (reg_axi_lite_resp_o.ar_ready),
    .s_axil_rvalid  (reg_axi_lite_resp_o.r_valid),
    .s_axil_rdata   (reg_axi_lite_resp_o.r.data),
    .s_axil_rresp   (reg_axi_lite_resp_o.r.resp),

    .hwif_in        (hwif_in),
    .hwif_out       (hwif_out)
  );

  //////////////////////
  // Subsystem Resets //
  //////////////////////

  smc_subsystem_resets u_smc_subsystem_resets (
    .clk_i                           (clk_smc_i),
    .rst_primary_ni                  (rst_primary_smc_clk_no),

    .hwif_in_o                       (hwif_in_subsys),
    .hwif_out_i                      (hwif_out),

    .ss_reset_complete_i             (ss_reset_complete_i),
    .ss_config_o                     (ss_config_o),
    .ss_reset_ctrl_o                 (ss_reset_ctrl_intermediate)
  );

  ///////////////////////////////////////////
  // Cool Reset Wrap (Isolation Sequence) //
  ///////////////////////////////////////////

  smc_cool_reset_wrap u_smc_cool_reset_wrap (
    .clk_ref_i              (clk_ref_i),
    .rst_cold_ref_ni        (rst_cold_ref_n),
    .clk_smc_i              (clk_smc_i),
    .rst_cold_smc_ni        (rst_cold_smc_n),

    .hwif_in_o              (hwif_in_cool),
    .hwif_out_i             (hwif_out),

    .isolate_req_pin_i      (isolate_req_pin_i),
    .isolate_sequence_trigger_i    (isolate_sequence_trigger_i),
    .isolate_req_ack_i      (isolate_req_ack_i),
    .rst_cool_pin_stable_ni (rst_cool_pin_stable_n),

    .isolate_req_o          (isolate_req_o),
    .skip_mem_repair_o      (skip_mem_repair_o),

    .rst_cool_no            (rst_cool_from_flr_n)
  );

  ////////////////
  // Reset CTRL //
  ////////////////

  smc_reset_ctrl u_smc_reset_ctrl (
    .clk_ref_i                  (clk_ref_i),
    .powergood_i                (powergood_i),

    .rst_cold_ni                (rst_cold_int_n),

    .fuse_reset_ni              (fuse_reset_n),

    .rst_ext_wdt_ni             (rst_ext_wdt_ni),
    .smc_wdt_first_timeout_i    (smc_wdt_first_timeout_i),
    .smc_wdt_second_timeout_i   (smc_wdt_second_timeout_i),

    .rst_cool_from_pin_ni       (rst_cool_ni),                // Received by secondary chiplets
    .rst_cool_from_flr_ni       (rst_cool_from_flr_int_n),    // Generated by primary chiplets, potential jtag override and sent to secondary chiplets

    .powergood_stable_o         (powergood_stable_o),
    .stable_cold_rst_no         (rst_cold_stable_n),
    .stable_cool_rst_no         (rst_cool_pin_stable_n),
    .rst_primary_no             (rst_primary_n),
    .rst_warm_no                (rst_warm_n),
    .rst_wdt_no                 (rst_wdt_n),

    .test_en_i                  (test_en_i),
    .scan_rst_ni                (scan_rst_ni)
  );

  ////////////////
  // Reset Sync //
  ////////////////

  smc_reset_sync u_smc_reset_sync (
    .clk_smc_i                      (clk_smc_i),
    .clk_ref_i                      (clk_ref_i),
    .clk_periph_i                   (clk_periph_i),

    .rst_cold_stable_ni             (rst_cold_stable_n),
    .rst_primary_ni                 (rst_primary_n),
    .rst_warm_ni                    (rst_warm_int_n),
    .rst_fuse_ni                    (fuse_reset_n),
    .rst_wdt_ni                     (rst_wdt_n),

    .rst_cold_smc_no                (rst_cold_smc_n),
    .rst_primary_smc_clk_no         (rst_primary_smc_clk_no),
    .rst_warm_smc_clk_no            (rst_warm_smc_clk_no),
    .rst_fuse_smc_clk_no            (rst_fuse_smc_clk_no),
    .rst_wdt_smc_clk_no             (rst_wdt_smc_clk_no),
    .rst_primary_periph_clk_no      (rst_primary_periph_clk_no),

    .rst_cold_ref_clk_no            (rst_cold_ref_n),
    .rst_primary_ref_clk_no         (rst_primary_ref_clk_no),

    .test_en_i                      (test_en_i),
    .scan_rst_ni                    (scan_rst_ni)
  );

  logic rst_fuse_piped_smc_clk_n;

  prim_pipe_stages #(
    .WIDTH(1),
    .NUM_STAGES(16)
  ) u_fuse_reset_n_delay (
    .clk_i(clk_smc_i),
    .rst_ni(rst_primary_smc_clk_no),
    .en_i(1'b1),
    .d_i(rst_fuse_smc_clk_no),
    .q_o(rst_fuse_piped_smc_clk_n)
  );

  // The pipe flops are scan cells, so under test_en_i the output must not come from them.
  prim_rst_mux2_hf_n u_fuse_reset_n_delayed_scan_bypass (
    .rst0_ni(rst_fuse_piped_smc_clk_n),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (rst_fuse_delayed_smc_clk_no)
  );

  ////////////////////////
  // JTAG Reset Control //
  ////////////////////////

  // jtag_reset_ctrl_i is in the TCK domain and stays combinational into these
  // muxes. The overrides must assert while a debug clock stop has gated the
  // PLL clocks; clk_ref keeps running. Fuse, cold, cool, and warm then enter
  // smc_reset_ctrl / smc_reset_sync, whose prim_sync_reset stages retime the
  // deassert edge into each destination domain. The per-subsystem cold and
  // warm overrides leave on ss_reset_ctrl_o unsynchronized; the receiving
  // subsystem synchronizes them at its edge.

  prim_rst_mux2_hf_n u_fuse_reset_ovrd_mux (
    .rst0_ni (fuse_reset_ni),
    .rst1_ni (jtag_reset_ctrl_i.val.fuse_reset_n_val),
    .sel_i   (jtag_reset_ctrl_i.ovrd.fuse_reset_n_ovrd),
    .rst_no  (fuse_reset_n)
  );

  prim_rst_mux2_hf_n u_cold_reset_ovrd_mux (
    .rst0_ni (rst_cold_ni),
    .rst1_ni (jtag_reset_ctrl_i.val.cold_reset_n_val),
    .sel_i   (jtag_reset_ctrl_i.ovrd.cold_reset_n_ovrd),
    .rst_no  (rst_cold_int_n)
  );

  prim_rst_mux2_hf_n u_cool_reset_ovrd_mux (
    .rst0_ni (rst_cool_from_flr_n),
    .rst1_ni (jtag_reset_ctrl_i.val.cool_reset_n_val),
    .sel_i   (jtag_reset_ctrl_i.ovrd.cool_reset_n_ovrd),
    .rst_no  (rst_cool_from_flr_int_n)
  );

  prim_rst_mux2_hf_n u_warm_reset_ovrd_mux (
    .rst0_ni (rst_warm_n),
    .rst1_ni (jtag_reset_ctrl_i.val.warm_reset_n_val),
    .sel_i   (jtag_reset_ctrl_i.ovrd.warm_reset_n_ovrd),
    .rst_no  (rst_warm_int_n)
  );

  for (genvar i = 0; i < 32; i = i + 1) begin : gen_ss_jtag_ovrd
    logic ss_cold_reset_n;
    logic ss_warm_reset_n;

    prim_rst_mux2_hf_n u_ss_cold_reset_ovrd_mux (
      .rst0_ni (ss_reset_ctrl_intermediate[i].cold_reset_n),
      .rst1_ni (jtag_reset_ctrl_i.val.ss_cold_reset_n_val[i]),
      .sel_i   (jtag_reset_ctrl_i.ovrd.ss_cold_reset_n_ovrd[i]),
      .rst_no  (ss_cold_reset_n)
    );

    prim_rst_mux2_hf_n u_ss_warm_reset_ovrd_mux (
      .rst0_ni (ss_reset_ctrl_intermediate[i].warm_reset_n),
      .rst1_ni (jtag_reset_ctrl_i.val.ss_warm_reset_n_val[i]),
      .sel_i   (jtag_reset_ctrl_i.ovrd.ss_warm_reset_n_ovrd[i]),
      .rst_no  (ss_warm_reset_n)
    );

    assign ss_reset_ctrl_o[i].cold_reset_n         = ss_cold_reset_n;
    assign ss_reset_ctrl_o[i].warm_reset_n         = ss_warm_reset_n;
    assign ss_reset_ctrl_o[i].config_state_hold    = ss_reset_ctrl_intermediate[i].config_state_hold;
    assign ss_reset_ctrl_o[i].critical_signal_hold = ss_reset_ctrl_intermediate[i].critical_signal_hold;
    assign ss_reset_ctrl_o[i].sram_hold            = ss_reset_ctrl_intermediate[i].sram_hold;
    assign ss_reset_ctrl_o[i].debug_hold           = ss_reset_ctrl_intermediate[i].debug_hold;
    assign ss_reset_ctrl_o[i].force_to_ref_clk_n   = ss_reset_ctrl_intermediate[i].force_to_ref_clk_n;
  end


  //////////////
  // Sync IRQ //
  //////////////

  assign sync_irq_o = hwif_out.SYNC_REG.sync.value;

  assign rst_cold_stable_ref_clk_no = rst_cold_ref_n; // Stable cold reset synced to reference clock domain
  assign rst_cold_stable_smc_clk_no = rst_cold_smc_n; // Stable cold reset synced to SMC clock domain

  assign rst_cool_no = rst_cool_from_flr_int_n;

endmodule
