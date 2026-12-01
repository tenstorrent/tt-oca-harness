// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
// Copyright 2026 Tenstorrent Inc.

// Sequence software resets for Key Manager and crypto accelerators through isolation.
//
// Each bit in the SW_RESET_N register drives a sep_isolate_rst_seq FSM that requests
// isolation of that domain's AXI paths, waits for them to drain, and then asserts the
// domain's sequenced reset. An engine domain isolates its host path and its KM path; the KM
// domain isolates the KM paths to every engine and to eFuse; the TRNG domain isolates the
// entropy-source, CSRNG and EDN paths.
// Each sequenced reset is ANDed with the SEP reset, then the synchronized JTAG IC_RESET
// override for KM, OTBN, AES, HMAC, KMAC, ABR, or the internal TRNG complex selects its
// value, and in test mode scan_rst_ni replaces the result.
// SW_RESET_N bits: 0 km_sw_rst_n, 1 otbn_sw_rst_n, 2 aes_sw_rst_n, 3 hmac_sw_rst_n,
// 4 kmac_sw_rst_n, 5 trng_sw_rst_n, 6 abr_sw_rst_n; write 1 to release from reset, 0 to hold.
// KM resets to 0 (held in reset) and the others to 1. The register block and the AXI
// converter are reset by the SEP reset; the FSMs and synchronizers by rst_ni. Register map:
// hw/sys/sep/regs/blocks/sep_reset_ctrl/sep_reset_ctrl.rdl.
// The watchdog reset wdt_rst_ni resets the CPU directly and the watchdog timer through a
// 2-flop capture on clk_i, which clears the SEP watchdog request. The CPU also stays in reset
// until the scratch SRAM has been zeroed after the SEP reset.

`include "prim_assert.sv"

module sep_reset_ctrl (
  input  logic   clk_i,                       // System clock.
  input logic    rst_ni,                      // Active-low reset of the isolation FSMs, the JTAG
                                              // override synchronizers and the watchdog timer
                                              // reset.

  input  logic   sram_init_done_i,            // Scratch SRAM zeroing after the SEP reset is done;
                                              // holds the CPU in reset while low.
  input  logic   wdt_rst_ni,                  // Watchdog reset, active-low: the SEP and SMC
                                              // watchdog requests combined. Resets the CPU and
                                              // the watchdog timer.

  input sep_pkg::jtag_sep_reset_ctrl_t jtag_sep_reset_ctrl_i,  // JTAG IC_RESET override and value
                                                               // bits in the TCK domain. The per-IP
                                                               // bits pass through 2-flop
                                                               // synchronizers into clk_i; the SEP
                                                               // reset override acts asynchronously
                                                               // ahead of the SEP reset
                                                               // synchronizer.

  input  logic   sep_intermediate_reset_ni,   // Active-low SEP reset before the JTAG override,
                                              // released by sep_efuse_wrapper once fuse sensing is
                                              // done.
  output logic        sep_reset_no,           // Active-low SEP reset after the JTAG override,
                                              // asserted asynchronously and released synchronously
                                              // to clk_i through a 2-flop synchronizer; scan_rst_ni
                                              // in test mode.

  input  sep_pkg::sep_32_64_6_12_axi_req_t sep_reset_ctrl_axi_req_i,  // AXI4 slave (full AXI from top-level SEP local xbar). An internal
                                                                      // axi_to_axi_lite converter feeds the AXI-Lite reg block.
  output sep_pkg::sep_32_64_6_12_axi_resp_t  sep_reset_ctrl_axi_resp_o,  // Full AXI response to the SEP local xbar.

  input  logic   test_en_i,                   // DFT test-enable (scan-enable).
  input  logic   scan_rst_ni,                 // DFT scan reset, active-low; replaces the SEP reset
                                              // synchronizer output and every reset output while
                                              // test_en_i is high.

  output logic   sep_cpu_reset_no,            // Active-low CPU reset: the SEP reset ANDed with
                                              // wdt_rst_ni and sram_init_done_i, or scan_rst_ni
                                              // in test mode.
  output logic   sep_wdt_reset_no,            // Active-low watchdog timer reset: rst_ni, or
                                              // wdt_rst_ni captured on clk_i (two cycles);
                                              // scan_rst_ni in test mode.

  output sep_pkg::sep_crypto_isolate_t sep_crypto_isolate_req_o,  // Per-path isolation request to
                                                                  // sep_crypto's AXI interconnect,
                                                                  // active-high. A KM path is
                                                                  // requested when either its
                                                                  // engine or the KM domain is
                                                                  // being reset.
  input  sep_pkg::sep_crypto_isolate_t sep_crypto_isolated_i,  // Per-path isolation acknowledge
                                                               // from sep_crypto's AXI
                                                               // interconnect, same layout as
                                                               // sep_crypto_isolate_req_o.

  output sep_pkg::sep_sw_rst_t sep_crypto_gated_rst_no,  // Isolation-sequenced resets to sep_crypto,
                                                         // active-low, one per SW_RESET_N domain;
                                                         // also asserted by the SEP reset and
                                                         // forced by the JTAG overrides.
  output logic [13:0] isolate_state_debug_o  // Isolation FSM states, 2 bits per domain in
                                             // SW_RESET_N bit order (km at [1:0], abr at [13:12]):
                                             // 0 reset, 1 drain, 2 run.
);
  // Internal reset signal (after JTAG override) for efuse sensing being done
  logic sep_reset_n;
  logic sep_cpu_func_reset_n;
  logic sep_cpu_wdt_reset_n;
  // CPU reset = sep_reset_n gated with the Aggregated WDT Resets from SMC and SEP
  prim_and2 #(
    .Width(1)
  ) u_sep_cpu_rst_and (
    .in0_i (sep_reset_n),
    .in1_i (wdt_rst_ni),
    .out_o (sep_cpu_wdt_reset_n)
  );

  prim_and2 #(
    .Width(1)
  ) u_sep_cpu_rst_sram_init_and (
    .in0_i (sep_cpu_wdt_reset_n),
    .in1_i (sram_init_done_i),
    .out_o (sep_cpu_func_reset_n)
  );

  prim_rst_mux2_hf_n u_sep_cpu_rst_scan_bypass (
    .rst0_ni(sep_cpu_func_reset_n),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_cpu_reset_no)
  );

  // This reset clears the SEP watchdog request; capturing wdt_rst_ni on clk_i keeps the
  // request high for at least one full cycle.
  logic sep_wdt_func_reset_n;
  prim_flop_2sync #(
    .Width(1)
  ) u_wdt_rst_sync (
    .clk_i (clk_i),
    .rst_ni(rst_ni),
    .d_i   (wdt_rst_ni),
    .q_o   (sep_wdt_func_reset_n)
  );

  prim_rst_mux2_hf_n u_sep_wdt_rst_scan_bypass (
    .rst0_ni(sep_wdt_func_reset_n),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_wdt_reset_no)
  );

  // =========================================================================
  // AXI4 -> AXI-Lite conversion for the generated reg block
  // =========================================================================
  sep_pkg::sep_32_64_axil_req_t  axil_req;
  sep_pkg::sep_32_64_axil_resp_t axil_resp;

  axi_to_axi_lite #(
    .AxiAddrWidth    (sep_pkg::SEP_32_64_6_12_ADDR_WIDTH),
    .AxiDataWidth    (sep_pkg::SEP_32_64_6_12_DATA_WIDTH),
    .AxiIdWidth      (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .AxiUserWidth    (sep_pkg::SEP_32_64_6_12_USER_WIDTH),
    .AxiMaxWriteTxns (2),
    .AxiMaxReadTxns  (2),
    .FallThrough     (1'b1),
    .full_req_t      (sep_pkg::sep_32_64_6_12_axi_req_t),
    .full_resp_t     (sep_pkg::sep_32_64_6_12_axi_resp_t),
    .lite_req_t      (sep_pkg::sep_32_64_axil_req_t),
    .lite_resp_t     (sep_pkg::sep_32_64_axil_resp_t)
  ) u_axi_to_axi_lite (
    .clk_i      (clk_i),
    .rst_ni     (sep_reset_n),
    .test_i     (test_en_i),
    .slv_req_i  (sep_reset_ctrl_axi_req_i),
    .slv_resp_o (sep_reset_ctrl_axi_resp_o),
    .mst_req_o  (axil_req),
    .mst_resp_i (axil_resp)
  );

  // =========================================================================
  // Generated register block
  // =========================================================================
  sep_reset_ctrl_reg_pkg::sep_reset_ctrl__out_t hwif_out;

  sep_reset_ctrl_reg u_reg (
    .clk            (clk_i),
    .arst_n         (sep_reset_n),
    .s_axil_awready (axil_resp.aw_ready),
    .s_axil_awvalid (axil_req.aw_valid),
    .s_axil_awaddr  (axil_req.aw.addr[sep_reset_ctrl_reg_pkg::SEP_RESET_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_awprot  (axil_req.aw.prot),
    .s_axil_wready  (axil_resp.w_ready),
    .s_axil_wvalid  (axil_req.w_valid),
    .s_axil_wdata   (axil_req.w.data),
    .s_axil_wstrb   (axil_req.w.strb),
    .s_axil_bready  (axil_req.b_ready),
    .s_axil_bvalid  (axil_resp.b_valid),
    .s_axil_bresp   (axil_resp.b.resp),
    .s_axil_arready (axil_resp.ar_ready),
    .s_axil_arvalid (axil_req.ar_valid),
    .s_axil_araddr  (axil_req.ar.addr[sep_reset_ctrl_reg_pkg::SEP_RESET_CTRL_REG_MIN_ADDR_WIDTH-1:0]),
    .s_axil_arprot  (axil_req.ar.prot),
    .s_axil_rready  (axil_req.r_ready),
    .s_axil_rvalid  (axil_resp.r_valid),
    .s_axil_rdata   (axil_resp.r.data),
    .s_axil_rresp   (axil_resp.r.resp),
    .hwif_out       (hwif_out)
  );

  // =========================================================================
  // Extract per-IP reset bits from the generated register hwif
  // =========================================================================
  sep_pkg::sep_sw_rst_t sw_reset_bits;

  assign sw_reset_bits.abr    = hwif_out.SW_RESET_N.abr_sw_rst_n.value;
  assign sw_reset_bits.trng   = hwif_out.SW_RESET_N.trng_sw_rst_n.value;
  assign sw_reset_bits.kmac   = hwif_out.SW_RESET_N.kmac_sw_rst_n.value;
  assign sw_reset_bits.hmac   = hwif_out.SW_RESET_N.hmac_sw_rst_n.value;
  assign sw_reset_bits.aes    = hwif_out.SW_RESET_N.aes_sw_rst_n.value;
  assign sw_reset_bits.otbn   = hwif_out.SW_RESET_N.otbn_sw_rst_n.value;
  assign sw_reset_bits.km     = hwif_out.SW_RESET_N.km_sw_rst_n.value;

  // =========================================================================
  // Isolate/reset sequencing, one FSM per SW_RESET_N domain
  // =========================================================================
  // Each engine domain owns its host-path isolate and shares its KM-path
  // isolate with the KM domain: the KM path must be drained before either
  // side's reset may assert.

  logic abr_isolate_req, otbn_isolate_req, aes_isolate_req, hmac_isolate_req, kmac_isolate_req;
  logic km_isolate_req, trng_isolate_req;
  sep_pkg::sep_sw_rst_t isolated_rst_n;

  sep_isolate_rst_seq u_abr_isolate_seq (
    .clk_i        (clk_i),
    .rst_ni       (rst_ni),
    .sw_rst_req_ni(sw_reset_bits.abr),
    .isolated_i   (sep_crypto_isolated_i.host_abr & sep_crypto_isolated_i.km_abr),
    .isolate_req_o(abr_isolate_req),
    .gated_rst_no (isolated_rst_n.abr),
    .state_debug_o(isolate_state_debug_o[13:12])
  );

  sep_isolate_rst_seq u_otbn_isolate_seq (
    .clk_i        (clk_i),
    .rst_ni       (rst_ni),
    .sw_rst_req_ni(sw_reset_bits.otbn),
    .isolated_i   (sep_crypto_isolated_i.host_otbn & sep_crypto_isolated_i.km_otbn),
    .isolate_req_o(otbn_isolate_req),
    .gated_rst_no (isolated_rst_n.otbn),
    .state_debug_o(isolate_state_debug_o[3:2])
  );

  sep_isolate_rst_seq u_aes_isolate_seq (
    .clk_i        (clk_i),
    .rst_ni       (rst_ni),
    .sw_rst_req_ni(sw_reset_bits.aes),
    .isolated_i   (sep_crypto_isolated_i.host_aes & sep_crypto_isolated_i.km_aes),
    .isolate_req_o(aes_isolate_req),
    .gated_rst_no (isolated_rst_n.aes),
    .state_debug_o(isolate_state_debug_o[5:4])
  );

  sep_isolate_rst_seq u_hmac_isolate_seq (
    .clk_i        (clk_i),
    .rst_ni       (rst_ni),
    .sw_rst_req_ni(sw_reset_bits.hmac),
    .isolated_i   (sep_crypto_isolated_i.host_hmac & sep_crypto_isolated_i.km_hmac),
    .isolate_req_o(hmac_isolate_req),
    .gated_rst_no (isolated_rst_n.hmac),
    .state_debug_o(isolate_state_debug_o[7:6])
  );

  sep_isolate_rst_seq u_kmac_isolate_seq (
    .clk_i        (clk_i),
    .rst_ni       (rst_ni),
    .sw_rst_req_ni(sw_reset_bits.kmac),
    .isolated_i   (sep_crypto_isolated_i.host_kmac & sep_crypto_isolated_i.km_kmac),
    .isolate_req_o(kmac_isolate_req),
    .gated_rst_no (isolated_rst_n.kmac),
    .state_debug_o(isolate_state_debug_o[9:8])
  );

  // KM reset waits for all of the KM's master paths to drain.
  sep_isolate_rst_seq u_km_isolate_seq (
    .clk_i          (clk_i),
    .rst_ni         (rst_ni),
    .sw_rst_req_ni  (sw_reset_bits.km),
    .isolated_i     (sep_crypto_isolated_i.km_otbn & sep_crypto_isolated_i.km_aes &
                         sep_crypto_isolated_i.km_hmac & sep_crypto_isolated_i.km_kmac &
                         sep_crypto_isolated_i.km_abr  & sep_crypto_isolated_i.km_efuse),
    .isolate_req_o  (km_isolate_req),
    .gated_rst_no   (isolated_rst_n.km),
    .state_debug_o  (isolate_state_debug_o[1:0])
  );

  // The TRNG reset is shared by the entropy source, CSRNG, and EDN.
  sep_isolate_rst_seq u_trng_isolate_seq (
    .clk_i          (clk_i),
    .rst_ni         (rst_ni),
    .sw_rst_req_ni  (sw_reset_bits.trng),
    .isolated_i     (sep_crypto_isolated_i.trng_entropy_source &
                         sep_crypto_isolated_i.trng_csrng &
                         sep_crypto_isolated_i.trng_edn),
    .isolate_req_o  (trng_isolate_req),
    .gated_rst_no   (isolated_rst_n.trng),
    .state_debug_o  (isolate_state_debug_o[11:10])
  );

  // Host-path isolates belong to their engine; KM-path isolates isolate when
  // either the engine or the KM is being reset.
  assign sep_crypto_isolate_req_o.trng_entropy_source = trng_isolate_req;
  assign sep_crypto_isolate_req_o.trng_csrng          = trng_isolate_req;
  assign sep_crypto_isolate_req_o.trng_edn            = trng_isolate_req;
  assign sep_crypto_isolate_req_o.host_otbn = otbn_isolate_req;
  assign sep_crypto_isolate_req_o.host_aes  = aes_isolate_req;
  assign sep_crypto_isolate_req_o.host_hmac = hmac_isolate_req;
  assign sep_crypto_isolate_req_o.host_kmac = kmac_isolate_req;
  assign sep_crypto_isolate_req_o.host_abr  = abr_isolate_req;
  assign sep_crypto_isolate_req_o.km_otbn   = otbn_isolate_req | km_isolate_req;
  assign sep_crypto_isolate_req_o.km_aes    = aes_isolate_req  | km_isolate_req;
  assign sep_crypto_isolate_req_o.km_hmac   = hmac_isolate_req | km_isolate_req;
  assign sep_crypto_isolate_req_o.km_kmac   = kmac_isolate_req | km_isolate_req;
  assign sep_crypto_isolate_req_o.km_abr    = abr_isolate_req  | km_isolate_req;
  assign sep_crypto_isolate_req_o.km_efuse  = km_isolate_req;

  // =========================================================================
  // Apply JTAG overrides to the sequenced resets
  // =========================================================================
  // sep_reset_n is a boot-level subsystem reset, so it forces the sequenced
  // resets unconditionally, bypassing the isolation sequencing. JTAG
  // overrides act last so debug can force a reset regardless of isolation.

  // Per-IP override bits cross from TCK into clk_i. rst_ni clears both
  // synchronizers asynchronously, so a hard reset drops a held override and
  // the mux follows the functional reset with no clock. The packing order
  // matches sep_sw_rst_t (abr, trng, kmac, hmac, aes, otbn, km).
  localparam int unsigned NumJtagIpRst = $bits(sep_pkg::sep_sw_rst_t);

  logic [NumJtagIpRst-1:0] jtag_ip_ovrd_tck;
  logic [NumJtagIpRst-1:0] jtag_ip_val_tck;
  logic [NumJtagIpRst-1:0] jtag_ip_ovrd_sync;
  logic [NumJtagIpRst-1:0] jtag_ip_val_sync;

  assign jtag_ip_ovrd_tck = {
    jtag_sep_reset_ctrl_i.ovrd.abr_jtag_rst_n_ovrd,
    jtag_sep_reset_ctrl_i.ovrd.trng_jtag_rst_n_ovrd,
    jtag_sep_reset_ctrl_i.ovrd.kmac_jtag_rst_n_ovrd,
    jtag_sep_reset_ctrl_i.ovrd.hmac_jtag_rst_n_ovrd,
    jtag_sep_reset_ctrl_i.ovrd.aes_jtag_rst_n_ovrd,
    jtag_sep_reset_ctrl_i.ovrd.otbn_jtag_rst_n_ovrd,
    jtag_sep_reset_ctrl_i.ovrd.km_jtag_rst_n_ovrd
  };

  assign jtag_ip_val_tck = {
    jtag_sep_reset_ctrl_i.val.abr_jtag_rst_n_val,
    jtag_sep_reset_ctrl_i.val.trng_jtag_rst_n_val,
    jtag_sep_reset_ctrl_i.val.kmac_jtag_rst_n_val,
    jtag_sep_reset_ctrl_i.val.hmac_jtag_rst_n_val,
    jtag_sep_reset_ctrl_i.val.aes_jtag_rst_n_val,
    jtag_sep_reset_ctrl_i.val.otbn_jtag_rst_n_val,
    jtag_sep_reset_ctrl_i.val.km_jtag_rst_n_val
  };

  prim_flop_2sync #(
    .Width(NumJtagIpRst)
  ) u_jtag_ip_ovrd_sync (
    .clk_i (clk_i),
    .d_i   (jtag_ip_ovrd_tck),
    .rst_ni(rst_ni),
    .q_o   (jtag_ip_ovrd_sync)
  );

  prim_flop_2sync #(
    .Width(NumJtagIpRst)
  ) u_jtag_ip_val_sync (
    .clk_i (clk_i),
    .d_i   (jtag_ip_val_tck),
    .rst_ni(rst_ni),
    .q_o   (jtag_ip_val_sync)
  );

  sep_pkg::sep_sw_rst_t jtag_ip_ovrd;
  sep_pkg::sep_sw_rst_t jtag_ip_val;
  assign jtag_ip_ovrd = sep_pkg::sep_sw_rst_t'(jtag_ip_ovrd_sync);
  assign jtag_ip_val  = sep_pkg::sep_sw_rst_t'(jtag_ip_val_sync);

  sep_pkg::sep_sw_rst_t pre_jtag_rst_n;
  sep_pkg::sep_sw_rst_t jtag_ovrd_rst_n;

  prim_and2 #(
    .Width(1)
  ) u_abr_rst_and (
    .in0_i (isolated_rst_n.abr),
    .in1_i (sep_reset_n),
    .out_o (pre_jtag_rst_n.abr)
  );

  prim_and2 #(
    .Width(1)
  ) u_kmac_rst_and (
    .in0_i (isolated_rst_n.kmac),
    .in1_i (sep_reset_n),
    .out_o (pre_jtag_rst_n.kmac)
  );

  prim_and2 #(
    .Width(1)
  ) u_hmac_rst_and (
    .in0_i (isolated_rst_n.hmac),
    .in1_i (sep_reset_n),
    .out_o (pre_jtag_rst_n.hmac)
  );

  prim_and2 #(
    .Width(1)
  ) u_aes_rst_and (
    .in0_i (isolated_rst_n.aes),
    .in1_i (sep_reset_n),
    .out_o (pre_jtag_rst_n.aes)
  );

  prim_and2 #(
    .Width(1)
  ) u_otbn_rst_and (
    .in0_i (isolated_rst_n.otbn),
    .in1_i (sep_reset_n),
    .out_o (pre_jtag_rst_n.otbn)
  );

  prim_and2 #(
    .Width(1)
  ) u_km_rst_and (
    .in0_i (isolated_rst_n.km),
    .in1_i (sep_reset_n),
    .out_o (pre_jtag_rst_n.km)
  );

  prim_and2 #(
    .Width(1)
  ) u_trng_rst_and (
    .in0_i (isolated_rst_n.trng),
    .in1_i (sep_reset_n),
    .out_o (pre_jtag_rst_n.trng)
  );

  prim_rst_mux2_hf_n u_abr_rst_ovrd_mux (
    .rst0_ni (pre_jtag_rst_n.abr),
    .rst1_ni (jtag_ip_val.abr),
    .sel_i   (jtag_ip_ovrd.abr),
    .rst_no  (jtag_ovrd_rst_n.abr)
  );

  prim_rst_mux2_hf_n u_kmac_rst_ovrd_mux (
    .rst0_ni (pre_jtag_rst_n.kmac),
    .rst1_ni (jtag_ip_val.kmac),
    .sel_i   (jtag_ip_ovrd.kmac),
    .rst_no  (jtag_ovrd_rst_n.kmac)
  );

  prim_rst_mux2_hf_n u_hmac_rst_ovrd_mux (
    .rst0_ni (pre_jtag_rst_n.hmac),
    .rst1_ni (jtag_ip_val.hmac),
    .sel_i   (jtag_ip_ovrd.hmac),
    .rst_no  (jtag_ovrd_rst_n.hmac)
  );

  prim_rst_mux2_hf_n u_aes_rst_ovrd_mux (
    .rst0_ni (pre_jtag_rst_n.aes),
    .rst1_ni (jtag_ip_val.aes),
    .sel_i   (jtag_ip_ovrd.aes),
    .rst_no  (jtag_ovrd_rst_n.aes)
  );

  prim_rst_mux2_hf_n u_otbn_rst_ovrd_mux (
    .rst0_ni (pre_jtag_rst_n.otbn),
    .rst1_ni (jtag_ip_val.otbn),
    .sel_i   (jtag_ip_ovrd.otbn),
    .rst_no  (jtag_ovrd_rst_n.otbn)
  );

  prim_rst_mux2_hf_n u_km_rst_ovrd_mux (
    .rst0_ni (pre_jtag_rst_n.km),
    .rst1_ni (jtag_ip_val.km),
    .sel_i   (jtag_ip_ovrd.km),
    .rst_no  (jtag_ovrd_rst_n.km)
  );

  prim_rst_mux2_hf_n u_trng_rst_ovrd_mux (
    .rst0_ni (pre_jtag_rst_n.trng),
    .rst1_ni (jtag_ip_val.trng),
    .sel_i   (jtag_ip_ovrd.trng),
    .rst_no  (jtag_ovrd_rst_n.trng)
  );

  // Assert is asynchronous, so the override still forces reset while a debug
  // clock stop has gated clk_i. Deassert is synchronous to clk_i.
  logic sep_reset_mux_n;
  prim_rst_mux2_hf_n u_sep_reset_ovrd_mux (
    .rst0_ni (sep_intermediate_reset_ni),
    .rst1_ni (jtag_sep_reset_ctrl_i.val.sep_reset_n_val),
    .sel_i   (jtag_sep_reset_ctrl_i.ovrd.sep_reset_n_ovrd),
    .rst_no  (sep_reset_mux_n)
  );

  prim_sync_reset #(
    .WIDTH(2)
  ) u_sep_reset_sync (
    .clk_i       (clk_i),
    .rst_ni      (sep_reset_mux_n),
    .test_mode_i (test_en_i),
    .scan_rst_ni (scan_rst_ni),
    .sync_rst_no (sep_reset_n)
  );

  // Test mode substitutes scan_rst_ni after each override mux, so scan reset
  // reaches the flops these outputs reset.
  prim_rst_mux2_hf_n u_abr_rst_scan_bypass (
    .rst0_ni(jtag_ovrd_rst_n.abr),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_crypto_gated_rst_no.abr)
  );

  prim_rst_mux2_hf_n u_kmac_rst_scan_bypass (
    .rst0_ni(jtag_ovrd_rst_n.kmac),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_crypto_gated_rst_no.kmac)
  );

  prim_rst_mux2_hf_n u_hmac_rst_scan_bypass (
    .rst0_ni(jtag_ovrd_rst_n.hmac),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_crypto_gated_rst_no.hmac)
  );

  prim_rst_mux2_hf_n u_aes_rst_scan_bypass (
    .rst0_ni(jtag_ovrd_rst_n.aes),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_crypto_gated_rst_no.aes)
  );

  prim_rst_mux2_hf_n u_otbn_rst_scan_bypass (
    .rst0_ni(jtag_ovrd_rst_n.otbn),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_crypto_gated_rst_no.otbn)
  );

  prim_rst_mux2_hf_n u_km_rst_scan_bypass (
    .rst0_ni(jtag_ovrd_rst_n.km),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_crypto_gated_rst_no.km)
  );

  prim_rst_mux2_hf_n u_trng_rst_scan_bypass (
    .rst0_ni(jtag_ovrd_rst_n.trng),
    .rst1_ni(scan_rst_ni),
    .sel_i  (test_en_i),
    .rst_no (sep_crypto_gated_rst_no.trng)
  );

  assign sep_reset_no = sep_reset_n;

endmodule : sep_reset_ctrl
