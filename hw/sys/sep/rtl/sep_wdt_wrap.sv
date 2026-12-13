// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Wrap the OpenTitan aon_timer watchdog with an AXI register interface.
//
// The 64-bit AXI4 slave is downsized to 32 bits, rebased by subtracting the WDT base
// address, converted to AXI-Lite, and bridged to the aon_timer TL-UL port. Between the two
// bridges a demux passes the 2^aon_timer_reg_pkg::BlockAw bytes the timer decodes and answers
// the rest of the page with SLVERR and read data 0xBADCAB1E. Inside that window the timer
// answers an access past its registers with SLVERR and read data 0xFFFFFFFF.
// clk_wdt_i times the bark and bite counters. rst_ni resets the register path; the SEP watchdog
// reset rst_wdt_ni resets the timer and its alert receivers, and rst_wdt_aon_clk_n is its copy
// synchronized into the clk_wdt_i domain.
// wdt_timer_rst_req_o is the watchdog request (bite); it holds until rst_wdt_ni asserts.
// wdt_alert_o aggregates the fatal alert pulse with integ_fail of all channels.
// wdt_debug_sleep_mode_i pauses the watchdog in debug sleep.
// RACL is compiled out, lifecycle escalation is tied off, and the wakeup timer outputs are
// unused.

`include "ocah_assert.svh"

module sep_wdt_wrap (
  input  logic                         clk_i,  // System clock.
  input  logic                         clk_wdt_i,  // Watchdog counter clock, asynchronous to clk_i;
                                                   // 200 kHz in sep.
  input  logic                         rst_ni,  // Active-low reset of the AXI to TL-UL register path.
  input  logic                         rst_wdt_ni,  // SEP watchdog reset, active-low: resets the
                                                    // timer and the alert receivers, and is
                                                    // synchronized into the clk_wdt_i domain.

  input  logic                         test_en_i,  // DFT test-enable (scan-enable).
  input  logic                         scan_rst_ni,  // DFT scan reset, active-low; bypasses the
                                                     // reset synchronizer.

  input  sep_pkg::sep_32_64_6_12_axi_req_t    sep_wdt_axi_req_i,  // 64-bit AXI4 slave for the
                                                                  // watchdog registers, at system
                                                                  // addresses.
  output sep_pkg::sep_32_64_6_12_axi_resp_t   sep_wdt_axi_resp_o,  // Response on the watchdog
                                                                   // register slave.

  output logic                         intr_wdog_timer_bark_o,  // Watchdog bark interrupt; in sep,
                                                                // drives the SEP CPU non-maskable
                                                                // interrupt.
  output logic                         wdt_timer_rst_req_o,  // Watchdog bite reset request,
                                                             // active-high, from the clk_wdt_i
                                                             // domain.
  output logic                         wdt_alert_o,  // Aggregated fatal alert (alert pulse |
                                                     // integ_fail of all channels).
  input  logic                         wdt_debug_sleep_mode_i,  // Sleep indication to the watchdog,
                                                                // which pauses while it is high if
                                                                // configured to pause in sleep.

  output logic                         bus_err_o,  // Set by a TL-UL error response on the register
                                                   // bridge, such as an access past the timer's
                                                   // registers; an access the demux answers
                                                   // does not set it. Sticky until bus_err_clr_i.
  input  logic                         bus_err_clr_i  // Single-cycle clear for bus_err_o, pulsed by
                                                      // PERIPH_BUS_ERR_CLEAR.wdt in sep; a fault in
                                                      // the same cycle still latches.
);

  localparam int unsigned NumAlerts = aon_timer_reg_pkg::NumAlerts;

  logic rst_wdt_aon_clk_n;

  prim_alert_pkg::alert_tx_t [NumAlerts-1:0] wdt_alert_tx;
  prim_alert_pkg::alert_rx_t [NumAlerts-1:0] wdt_alert_rx;
  logic [NumAlerts-1:0]                      wdt_alert_pulse;
  logic [NumAlerts-1:0]                      wdt_alert_integ_fail;

  prim_sync_reset u_rst_wdt_sync (
    .clk_i       (clk_wdt_i),
    .rst_ni      (rst_wdt_ni),
    .test_mode_i (test_en_i),
    .scan_rst_ni (scan_rst_ni),
    .sync_rst_no (rst_wdt_aon_clk_n)
  );

  sep_pkg::sep_32_32_6_12_axi_req_t  sep_wdt_tlul_axi_req;
  sep_pkg::sep_32_32_6_12_axi_resp_t sep_wdt_tlul_axi_resp;

  // AXI request with offset-adjusted address for register interface
  sep_pkg::sep_32_32_6_12_axi_req_t  sep_wdt_tlul_axi_req_offset;

  axi_dw_converter #(
    .AxiMaxReads         (16),
    .AxiSlvPortDataWidth (sep_pkg::SEP_32_64_6_12_DATA_WIDTH),
    .AxiMstPortDataWidth (sep_pkg::SEP_32_32_6_12_DATA_WIDTH),
    .AxiAddrWidth        (sep_pkg::SEP_32_64_6_12_ADDR_WIDTH),
    .AxiIdWidth          (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .aw_chan_t           (sep_pkg::sep_32_64_6_12_axi_aw_chan_t),
    .slv_w_chan_t        (sep_pkg::sep_32_64_6_12_axi_w_chan_t),
    .mst_w_chan_t        (sep_pkg::sep_32_32_6_12_axi_w_chan_t),
    .b_chan_t            (sep_pkg::sep_32_64_6_12_axi_b_chan_t),
    .ar_chan_t           (sep_pkg::sep_32_64_6_12_axi_ar_chan_t),
    .slv_r_chan_t        (sep_pkg::sep_32_64_6_12_axi_r_chan_t),
    .mst_r_chan_t        (sep_pkg::sep_32_32_6_12_axi_r_chan_t),
    .axi_slv_req_t       (sep_pkg::sep_32_64_6_12_axi_req_t),
    .axi_slv_resp_t      (sep_pkg::sep_32_64_6_12_axi_resp_t),
    .axi_mst_req_t       (sep_pkg::sep_32_32_6_12_axi_req_t),
    .axi_mst_resp_t      (sep_pkg::sep_32_32_6_12_axi_resp_t)
  ) u_wdt_axi_dw_converter (
    .clk_i               (clk_i),
    .rst_ni              (rst_ni),
    .slv_req_i           (sep_wdt_axi_req_i),
    .slv_resp_o          (sep_wdt_axi_resp_o),
    .mst_req_o           (sep_wdt_tlul_axi_req),
    .mst_resp_i          (sep_wdt_tlul_axi_resp)
  );

  // Convert absolute address to offset by subtracting base address, and mark
  // the access modifiable: axi_to_axi_lite splits a 64-bit beat only then.
  always_comb begin
    sep_wdt_tlul_axi_req_offset          = sep_wdt_tlul_axi_req;
    sep_wdt_tlul_axi_req_offset.ar.addr  = sep_wdt_tlul_axi_req.ar.addr - sep_top_addrmap_pkg::SEP_TOP_WDT_TIMER_BASE_ADDR;
    sep_wdt_tlul_axi_req_offset.aw.addr  = sep_wdt_tlul_axi_req.aw.addr - sep_top_addrmap_pkg::SEP_TOP_WDT_TIMER_BASE_ADDR;
    sep_wdt_tlul_axi_req_offset.ar.cache = sep_wdt_tlul_axi_req.ar.cache | axi_pkg::CACHE_MODIFIABLE;
    sep_wdt_tlul_axi_req_offset.aw.cache = sep_wdt_tlul_axi_req.aw.cache | axi_pkg::CACHE_MODIFIABLE;
  end

  tlul_pkg::tl_h2d_t tl_d_i;
  tlul_pkg::tl_d2h_t tl_d_o;

  // AXI-Lite intermediate signals
  sep_pkg::sep_32_32_axil_req_t  axi_lite_req;
  sep_pkg::sep_32_32_axil_resp_t axi_lite_resp;
  sep_pkg::sep_32_32_axil_req_t  wdt_axi_lite_req;
  sep_pkg::sep_32_32_axil_resp_t wdt_axi_lite_resp;

  // Stage 1: AXI to AXI-Lite conversion
  axi_to_axi_lite #(
    .AxiAddrWidth    (sep_pkg::SEP_32_32_6_12_ADDR_WIDTH),
    .AxiDataWidth    (sep_pkg::SEP_32_32_6_12_DATA_WIDTH),
    .AxiIdWidth      (sep_pkg::SEP_32_32_6_12_ID_WIDTH),
    .AxiUserWidth    (sep_pkg::SEP_32_32_6_12_USER_WIDTH),
    .AxiMaxWriteTxns (2),
    .AxiMaxReadTxns  (2),
    .full_req_t      (sep_pkg::sep_32_32_6_12_axi_req_t),
    .full_resp_t     (sep_pkg::sep_32_32_6_12_axi_resp_t),
    .lite_req_t      (sep_pkg::sep_32_32_axil_req_t),
    .lite_resp_t     (sep_pkg::sep_32_32_axil_resp_t)
  ) u_wdt_axi_to_axi_lite (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .slv_req_i   (sep_wdt_tlul_axi_req_offset),
    .slv_resp_o  (sep_wdt_tlul_axi_resp),
    .mst_req_o   (axi_lite_req),
    .mst_resp_i  (axi_lite_resp)
  );

  // Stage 2: the timer's window
  localparam logic [31:0] WdtWindowBase[1] = '{32'h0};
  localparam logic [31:0] WdtWindowSize[1] = '{32'(1) << aon_timer_reg_pkg::BlockAw};

  prim_axil_addr_demux #(
    .AXI_ADDR_WIDTH (sep_pkg::SEP_32_32_6_12_ADDR_WIDTH),
    .AXI_DATA_WIDTH (sep_pkg::SEP_32_32_6_12_DATA_WIDTH),
    .NUM_RANGES     (1),
    .RANGE_BASE     (WdtWindowBase),
    .RANGE_SIZE     (WdtWindowSize),
    .MISS_RESP      (axi_pkg::RESP_SLVERR),
    .MAX_TRANS      (2),
    .aw_chan_t      (sep_pkg::sep_32_32_axil_aw_chan_t),
    .w_chan_t       (sep_pkg::sep_32_32_axil_w_chan_t),
    .b_chan_t       (sep_pkg::sep_32_32_axil_b_chan_t),
    .ar_chan_t      (sep_pkg::sep_32_32_axil_ar_chan_t),
    .r_chan_t       (sep_pkg::sep_32_32_axil_r_chan_t),
    .axil_req_t     (sep_pkg::sep_32_32_axil_req_t),
    .axil_resp_t    (sep_pkg::sep_32_32_axil_resp_t)
  ) u_wdt_addr_demux (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .slv_req_i   (axi_lite_req),
    .slv_resp_o  (axi_lite_resp),
    .mst_reqs_o  (wdt_axi_lite_req),
    .mst_resps_i (wdt_axi_lite_resp)
  );

  // Stage 3: AXI-Lite to TL-UL conversion
  axi_lite_to_tlul #(
    .AXI_ADDR_WIDTH   (sep_pkg::SEP_32_32_6_12_ADDR_WIDTH),
    .AXI_DATA_WIDTH   (sep_pkg::SEP_32_32_6_12_DATA_WIDTH),
    .AXI_ID_WIDTH     (sep_pkg::SEP_32_32_6_12_ID_WIDTH),
    .AXI_USER_WIDTH   (sep_pkg::SEP_32_32_6_12_USER_WIDTH),
    .axi_lite_req_t   (sep_pkg::sep_32_32_axil_req_t),
    .axi_lite_rsp_t   (sep_pkg::sep_32_32_axil_resp_t)
  ) u_wdt_axi_lite_to_tlul (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .axi_lite_req_i  (wdt_axi_lite_req),
    .axi_lite_rsp_o  (wdt_axi_lite_resp),
    .tl_o            (tl_d_i),
    .tl_i            (tl_d_o),
    .err_o           (bus_err_o),
    .err_clr_i       (bus_err_clr_i)
  );

  aon_timer #(
    .AlertAsyncOn     (1'b0),
    .AlertSkewCycles  (1),
    .EnableRacl       (1'b0),
    .RaclErrorRsp     (1'b0),
    .RaclPolicySelVec ('{aon_timer_reg_pkg::NumRegs{0}})
  ) u_wdt_aon_timer (
    .clk_i                     (clk_i),
    .rst_ni                    (rst_wdt_ni),
    .clk_aon_i                 (clk_wdt_i),
    .rst_aon_ni                (rst_wdt_aon_clk_n),
    .tl_i                      (tl_d_i),
    .tl_o                      (tl_d_o),

    .alert_rx_i                (wdt_alert_rx),
    .alert_tx_o                (wdt_alert_tx),
    .racl_policies_i           ('0),
    .racl_error_o              (/* UNUSED */),

    .lc_escalate_en_i          (lc_ctrl_pkg::Off),
    .intr_wkup_timer_expired_o (/* UNUSED */),
    .intr_wdog_timer_bark_o    (intr_wdog_timer_bark_o),
    .nmi_wdog_timer_bark_o     (/* UNUSED */),

    .wkup_req_o                (/* UNUSED */),
    .aon_timer_rst_req_o       (wdt_timer_rst_req_o),

    .sleep_mode_i              (wdt_debug_sleep_mode_i)
  );

  for (genvar i = 0; i < NumAlerts; i++) begin : gen_alert_receivers
    prim_alert_receiver #(
      .AsyncOn   (1'b0),
      .SkewCycles(1)
    ) u_alert_receiver (
      .clk_i,
      .rst_ni       (rst_wdt_ni),
      .init_trig_i  (prim_mubi_pkg::MuBi4False),
      .ping_req_i   (1'b0),
      .ping_ok_o    (),
      .integ_fail_o (wdt_alert_integ_fail[i]),
      .alert_o      (wdt_alert_pulse[i]),
      .alert_rx_o   (wdt_alert_rx[i]),
      .alert_tx_i   (wdt_alert_tx[i])
    );
  end

  assign wdt_alert_o = (|wdt_alert_pulse) | (|wdt_alert_integ_fail);

  `OCAH_ASSERT_STATIC(
      WdtRegMapFitsWindow_A,
      sep_top_addrmap_pkg::SEP_TOP_WDT_TIMER_SIZE <= (64'd1 << aon_timer_reg_pkg::BlockAw),
      "The watchdog register map is larger than the window its register top decodes")

endmodule
