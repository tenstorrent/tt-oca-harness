// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Wrap efuse_interface_controller with SEP datapath conversion, JTAG policy, and secure
// test mode.
//
// Downsizes the functional 64-bit AXI4 slaves to 32-bit and converts them to AXI4-Lite. The
// register slave is muxed with the Key Manager AXI-Lite path into the eFuse controller; the
// shim slave is muxed with JTAG shim accesses onto efuse_bank_ctrl_req_o through an axi_cut.
// JTAG accesses go to the eFuse controller inside the eFuse register page and to the shim
// inside the EFUSE_SHIM_SIZE bytes at the base of the sep_external window; every other JTAG
// access receives SLVERR with read data 0xBADCAB1E. In a restricted state (PROD / RMA_SiP, or
// an LC-state differential-decode integrity error), so does every JTAG access outside the
// MMR / token register space, which stays accessible for RMA_SiP token programming.
// secure_tm_req_i is latched into secure_tm_o on the second clock edge after rst_ni
// release when security is disabled, and otherwise on the rising edge of fuse sense done.

`include "axi/assign.svh"
`include "axi/typedef.svh"
`include "ocah_assert.svh"
`include "ocah_registers.svh"
`include "ocah_assert.svh"

module sep_efuse_wrapper #(
  parameter int unsigned EFUSE_SHIM_SIZE = 'h4,  // Size in bytes of the eFuse shim CSR window
                                                 // at the base of the sep_external window.
  parameter bit [255:0] SEP_SEC_DISABLE_TOKEN = 256'b0  // Netlist-embedded secure-disable token
                                                        // digest; replace at synthesis.
) (
  input logic                                clk_i,  // System clock.
  input logic                                rst_ni,  // Active-low reset.

  input  logic                               test_en_i,  // DFT test-enable (scan-enable).
  input  logic                               scan_rst_ni,  // DFT scan reset, active-low; bypasses
                                                           // the reset synchronizer.

  input  logic                               secure_tm_req_i,  // Secure test mode request strap,
                                                               // latched into secure_tm_o.
  input  logic                               ext_boot_seq_done_i,  // Integration boot-sequence
                                                                   // completion (memory repair and
                                                                   // SMC straps); gates release of
                                                                   // sep_intermediate_reset_no.

  output logic                               security_disable_o,  // Security-disable status from
                                                                  // eFuse token processing,
                                                                  // active-high.
  output logic [2*sep_pkg::LcStateBitWidth-1:0] lc_state_o,     // Differentially encoded lifecycle
                                                                // state from the eFuse shadow
                                                                // registers.
  output sep_efuse_pkg::efuse_map_t          shadow_regs_o,  // eFuse shadow register contents;
                                                             // secret fields read as zero in secure
                                                             // test mode.
  output logic                               fuse_sense_done_o,  // High once the shadow registers
                                                                 // have been loaded from the fuses.
  output logic                               secure_tm_o,  // Latched secure test mode, active-high;
                                                           // captured on the second clock edge
                                                           // after rst_ni release when security is
                                                           // disabled, otherwise on the rising edge
                                                           // of fuse sense done.

  input  sep_efuse_pkg::efuse_axil_req_t     axil_sep_otp_jtag_req_i,  // OTP debug AXI-Lite manager interface, filtered by the lifecycle JTAG policy.
  output sep_efuse_pkg::efuse_axil_resp_t    axil_sep_otp_jtag_resp_o,  // Response to the OTP debug manager; SLVERR for accesses the JTAG policy blocks.

  input  sep_efuse_pkg::efuse_axil_req_t     km_efuse_axil_req_i,  // Key Manager AXI-Lite manager
                                                                   // interface, muxed with the
                                                                   // functional path.
  output sep_efuse_pkg::efuse_axil_resp_t    km_efuse_axil_resp_o,  // Response from the eFuse controller to the Key Manager.

  input  sep_pkg::sep_crypto_axi_req_t       sep_efuse_axi_req_i,  // Functional 64-bit AXI4 slave
                                                                   // for the eFuse register page.
  output sep_pkg::sep_crypto_axi_resp_t      sep_efuse_axi_resp_o,  // Response on the functional AXI4 slave.

  input  sep_pkg::sep_crypto_axi_req_t       sep_efuse_shim_axi_req_i,  // Functional 64-bit AXI4
                                                                        // slave for the eFuse shim
                                                                        // CSR window.
  output sep_pkg::sep_crypto_axi_resp_t      sep_efuse_shim_axi_resp_o,  // Response on the
                                                                         // functional shim slave.

  output sep_efuse_pkg::efuse_axil_req_t     efuse_bank_ctrl_req_o,  // eFuse controller AXI-Lite requests to the eFuse shim CSRs.
  input  sep_efuse_pkg::efuse_axil_resp_t    efuse_bank_ctrl_resp_i,  // Response from the eFuse shim CSRs.

  output sep_efuse_pkg::fuse_command_req_t   efuse_shim_command_req_o,  // eFuse read and program commands on the custom shim command interface.
  input  sep_efuse_pkg::fuse_command_resp_t  efuse_shim_command_resp_i,  // Shim response to the eFuse commands.

  output logic                               sep_intermediate_reset_no,  // Active-low SEP reset, synchronized to clk_i and released once fuse sense and
                                                                         // the external boot sequence are done; to sep_reset_ctrl before the JTAG override.

  output logic [15:0]                        sep_efuse_debug_o,  // eFuse controller debug flags:
                                                                 // [0] shadow write locked, [1]
                                                                 // shadow read locked, [2] program
                                                                 // locked, [3] read locked, [4]
                                                                 // write set-only, [5] LC-state
                                                                 // access, [6] read timeout, [7]
                                                                 // program timeout, [8] request
                                                                 // error, [9] secure TM blocked;
                                                                 // FSM states [11:10] read, [13:12]
                                                                 // program, [15:14] sense.

  output logic                               locked_field_access_interrupt_o,  // Interrupt raised when an access targets a locked eFuse field.

  output logic                               token_match_fault_o  // Token Comparator Redundancy
                                                                  // Fault Interrupt.
);

  // Intermediate 32-bit AXI (after data-width conversion)
  localparam int unsigned SepEfuseAxi32DataWidth = 32;
  localparam int unsigned SepEfuseAxi32StrbWidth = SepEfuseAxi32DataWidth / 8;
  typedef logic [SepEfuseAxi32DataWidth-1:0] sep_efuse_axi32_data_t;
  typedef logic [SepEfuseAxi32StrbWidth-1:0] sep_efuse_axi32_strb_t;
  `AXI_TYPEDEF_ALL(sep_efuse_axi32, sep_pkg::sep_crypto_axi_addr_t, sep_pkg::sep_crypto_axi_id_t,
                   sep_efuse_axi32_data_t, sep_efuse_axi32_strb_t, sep_pkg::sep_crypto_axi_user_t)

  sep_efuse_axi32_req_t  sep_efuse_axi32_req;
  sep_efuse_axi32_resp_t sep_efuse_axi32_resp;
  sep_efuse_axi32_req_t  sep_efuse_shim_axi32_req;
  sep_efuse_axi32_resp_t sep_efuse_shim_axi32_resp;

  // Intermediate AXI4-Lite (after data-width conversion)
  sep_efuse_pkg::efuse_axil_req_t efuse_axil_req_i;
  sep_efuse_pkg::efuse_axil_resp_t efuse_axil_resp_o;
  sep_efuse_pkg::efuse_axil_req_t  efuse_shim_axil_req;
  sep_efuse_pkg::efuse_axil_resp_t efuse_shim_axil_resp;

  typedef enum logic [1:0] {
    JTAG_TARGET_REGS  = 2'd0,
    JTAG_TARGET_ERROR = 2'd1,
    JTAG_TARGET_SHIM  = 2'd2
  } jtag_target_e;

  // JTAG AXI4-Lite Post-access-control demux
  sep_efuse_pkg::efuse_axil_req_t  [2:0] axil_sep_otp_jtag_req_filtered;
  sep_efuse_pkg::efuse_axil_resp_t [2:0] axil_sep_otp_jtag_resp_filtered;

  // AXI4-Lite after muxing the crossbar path with the Key Manager path
  sep_efuse_pkg::efuse_axil_req_t  efuse_axil_mux_req;
  sep_efuse_pkg::efuse_axil_resp_t efuse_axil_mux_resp;

  sep_efuse_pkg::efuse_axil_req_t  efuse_bank_ctrl_precut_req;
  sep_efuse_pkg::efuse_axil_resp_t efuse_bank_ctrl_precut_resp;

  // JTAG access control policy signals
  logic is_wr_access_token;
  logic is_rd_access_token;
  logic [sep_pkg::LcStateBitWidth-1:0] lc_state_local_raw;
  logic lc_sigint_err;
  logic lc_restricted_state;
  localparam sep_efuse_pkg::addr_t EfuseMmrBase =
      sep_efuse_pkg::addr_t'(sep_top_addrmap_pkg::SEP_TOP_SEP_EFUSE_WRAP_EFUSE_MMR_BASE_ADDR);
  localparam sep_efuse_pkg::addr_t EfuseMmrLast =
      sep_efuse_pkg::addr_t'(EfuseMmrBase + sep_top_addrmap_pkg::SEP_TOP_SEP_EFUSE_WRAP_EFUSE_MMR_SIZE - 1);
  localparam sep_efuse_pkg::addr_t EfusePageBase =
      sep_efuse_pkg::addr_t'(sep_top_addrmap_pkg::SEP_TOP_SEP_EFUSE_WRAP_BASE_ADDR);
  localparam sep_efuse_pkg::addr_t EfusePageLast =
      EfusePageBase + sep_efuse_pkg::addr_t'(sep_top_window_pkg::SEP_TOP_SEP_EFUSE_WRAP_WINDOW_SIZE - 1);
  localparam sep_efuse_pkg::addr_t EfuseShimBase =
      sep_efuse_pkg::addr_t'(sep_top_addrmap_pkg::SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_BASE_ADDR);
  localparam sep_efuse_pkg::addr_t EfuseShimLast =
      sep_efuse_pkg::addr_t'(EfuseShimBase + EFUSE_SHIM_SIZE - 1);

  jtag_target_e jtag_aw_target;
  jtag_target_e jtag_ar_target;

  // Efuse signals
  logic fuse_sense_done;
  logic security_disable;

  // Secure Test Mode Control signals
  logic [1:0] reset_cycle_cnt;
  logic fuse_sense_done_1dly;
  logic fuse_sense_done_posedge;
  logic secure_tm_n0_scan;

  // First downsize AXI data width 64 -> 32, then convert to AXI-Lite
  axi_dw_converter #(
    .AxiMaxReads         (8),
    .AxiSlvPortDataWidth (sep_pkg::SEP_CRYPTO_AXI_DATA_WIDTH),
    .AxiMstPortDataWidth (SepEfuseAxi32DataWidth),
    .AxiAddrWidth        (sep_pkg::SEP_CRYPTO_AXI_ADDR_WIDTH),
    .AxiIdWidth          (sep_pkg::SEP_CRYPTO_AXI_ID_WIDTH),
    .aw_chan_t           (sep_pkg::sep_crypto_axi_aw_chan_t),
    .mst_w_chan_t        (sep_efuse_axi32_w_chan_t),
    .slv_w_chan_t        (sep_pkg::sep_crypto_axi_w_chan_t),
    .b_chan_t            (sep_pkg::sep_crypto_axi_b_chan_t),
    .ar_chan_t           (sep_pkg::sep_crypto_axi_ar_chan_t),
    .mst_r_chan_t        (sep_efuse_axi32_r_chan_t),
    .slv_r_chan_t        (sep_pkg::sep_crypto_axi_r_chan_t),
    .axi_mst_req_t       (sep_efuse_axi32_req_t),
    .axi_mst_resp_t      (sep_efuse_axi32_resp_t),
    .axi_slv_req_t       (sep_pkg::sep_crypto_axi_req_t),
    .axi_slv_resp_t      (sep_pkg::sep_crypto_axi_resp_t)
  ) u_sep_efuse_axi_dw_conv (
    .clk_i     (clk_i),
    .rst_ni    (rst_ni),
    .slv_req_i (sep_efuse_axi_req_i),
    .slv_resp_o(sep_efuse_axi_resp_o),
    .mst_req_o (sep_efuse_axi32_req),
    .mst_resp_i(sep_efuse_axi32_resp)
  );

  // Convert downsized AXI4 to AXI4-Lite
  axi_to_axi_lite #(
    .AxiAddrWidth   (sep_pkg::SEP_CRYPTO_AXI_ADDR_WIDTH),
    .AxiDataWidth   (SepEfuseAxi32DataWidth),
    .AxiIdWidth     (sep_pkg::SEP_CRYPTO_AXI_ID_WIDTH),
    .AxiUserWidth   (sep_pkg::SEP_CRYPTO_AXI_USER_WIDTH),
    .AxiMaxWriteTxns(16),
    .AxiMaxReadTxns (16),
    .FullBW         (1'b0), // ID Queue in Full BW mode in axi_burst_splitter
    .FallThrough    (1'b0), // FIFOs in Fall through mode in ID reflect
    .SpillAw        (1'b0), // Spill register control
    .SpillW         (1'b0),
    .SpillB         (1'b0),
    .SpillAr        (1'b0),
    .SpillR         (1'b0),
    .full_req_t     (sep_efuse_axi32_req_t),
    .full_resp_t    (sep_efuse_axi32_resp_t),
    .lite_req_t     (sep_efuse_pkg::efuse_axil_req_t),
    .lite_resp_t    (sep_efuse_pkg::efuse_axil_resp_t)
  ) u_sep_efuse_axi_to_axi_lite (
    .clk_i(clk_i),
    .rst_ni(rst_ni),
    // from AXI (32-bit after DW conversion)
    .slv_req_i (sep_efuse_axi32_req),
    .slv_resp_o(sep_efuse_axi32_resp),
    // to AXIL (32-bit)
    .mst_req_o (efuse_axil_req_i),
    .mst_resp_i(efuse_axil_resp_o)
  );

  axi_dw_converter #(
    .AxiMaxReads         (8),
    .AxiSlvPortDataWidth (sep_pkg::SEP_CRYPTO_AXI_DATA_WIDTH),
    .AxiMstPortDataWidth (SepEfuseAxi32DataWidth),
    .AxiAddrWidth        (sep_pkg::SEP_CRYPTO_AXI_ADDR_WIDTH),
    .AxiIdWidth          (sep_pkg::SEP_CRYPTO_AXI_ID_WIDTH),
    .aw_chan_t           (sep_pkg::sep_crypto_axi_aw_chan_t),
    .mst_w_chan_t        (sep_efuse_axi32_w_chan_t),
    .slv_w_chan_t        (sep_pkg::sep_crypto_axi_w_chan_t),
    .b_chan_t            (sep_pkg::sep_crypto_axi_b_chan_t),
    .ar_chan_t           (sep_pkg::sep_crypto_axi_ar_chan_t),
    .mst_r_chan_t        (sep_efuse_axi32_r_chan_t),
    .slv_r_chan_t        (sep_pkg::sep_crypto_axi_r_chan_t),
    .axi_mst_req_t       (sep_efuse_axi32_req_t),
    .axi_mst_resp_t      (sep_efuse_axi32_resp_t),
    .axi_slv_req_t       (sep_pkg::sep_crypto_axi_req_t),
    .axi_slv_resp_t      (sep_pkg::sep_crypto_axi_resp_t)
  ) u_sep_efuse_shim_axi_dw_conv (
    .clk_i     (clk_i),
    .rst_ni    (rst_ni),
    .slv_req_i (sep_efuse_shim_axi_req_i),
    .slv_resp_o(sep_efuse_shim_axi_resp_o),
    .mst_req_o (sep_efuse_shim_axi32_req),
    .mst_resp_i(sep_efuse_shim_axi32_resp)
  );

  axi_to_axi_lite #(
    .AxiAddrWidth   (sep_pkg::SEP_CRYPTO_AXI_ADDR_WIDTH),
    .AxiDataWidth   (SepEfuseAxi32DataWidth),
    .AxiIdWidth     (sep_pkg::SEP_CRYPTO_AXI_ID_WIDTH),
    .AxiUserWidth   (sep_pkg::SEP_CRYPTO_AXI_USER_WIDTH),
    .AxiMaxWriteTxns(16),
    .AxiMaxReadTxns (16),
    .FullBW         (1'b0),
    .FallThrough    (1'b0),
    .SpillAw        (1'b0),
    .SpillW         (1'b0),
    .SpillB         (1'b0),
    .SpillAr        (1'b0),
    .SpillR         (1'b0),
    .full_req_t     (sep_efuse_axi32_req_t),
    .full_resp_t    (sep_efuse_axi32_resp_t),
    .lite_req_t     (sep_efuse_pkg::efuse_axil_req_t),
    .lite_resp_t    (sep_efuse_pkg::efuse_axil_resp_t)
  ) u_sep_efuse_shim_axi_to_axi_lite (
    .clk_i     (clk_i),
    .rst_ni    (rst_ni),
    .slv_req_i (sep_efuse_shim_axi32_req),
    .slv_resp_o(sep_efuse_shim_axi32_resp),
    .mst_req_o (efuse_shim_axil_req),
    .mst_resp_i(efuse_shim_axil_resp)
  );

  /////////////////////////////////////////////////////////////
  // Secure Test Mode Control
  /////////////////////////////////////////////////////////////

  // Positive edge detection of fuse_sense_done
  `OCAH_FFSRN(fuse_sense_done_1dly, fuse_sense_done, 1'b0, clk_i, rst_ni)
  assign fuse_sense_done_posedge = fuse_sense_done && !fuse_sense_done_1dly;

  // Reset cycle counter, measured from cold-reset (rst_ni) release. Saturates at 2.
  always_ff @(posedge clk_i) begin
    if (!rst_ni) reset_cycle_cnt <= 2'd0;
    else if (reset_cycle_cnt == 2'd2) reset_cycle_cnt <= reset_cycle_cnt;
    else reset_cycle_cnt <= reset_cycle_cnt + 2'd1;
  end

  // Secure Test Mode Flop
  //   - If security_disable is asserted, the test_en strap is latched on chiplet cold reset release.
  //   - If security_disable is NOT asserted, the test_en strap is latched when SEP fuse sense is done.
  always_ff @(posedge clk_i) begin
    if (!rst_ni) secure_tm_n0_scan <= 1'b0;
    else if (security_disable && (reset_cycle_cnt == 2'd1)) secure_tm_n0_scan <= secure_tm_req_i;
    else if (fuse_sense_done_posedge) secure_tm_n0_scan <= secure_tm_req_i;
  end

  /////////////////////////////////////////////////////////////
  // JTAG Access Control Policy
  ///////////////////////////////////////////////////////////////

  prim_diff_decode_multi #(
    .WIDTH(sep_pkg::LcStateBitWidth)
  ) u_lc_state_jtag_dec (
    .clk_i,
    .rst_ni,
    .data_i  (shadow_regs_o.fields.lc_state.lc_state[2*sep_pkg::LcStateBitWidth-1:0]),
    .data_o  (lc_state_local_raw),
    .sigint_o(lc_sigint_err)
  );

  // Additional control shall be applied to the JTAG port, such that, in PROD and RMA_SIP states, it can only access the MMR registers.
  assign is_wr_access_token = (axil_sep_otp_jtag_req_i.aw.addr >= EfuseMmrBase) &&
                              (axil_sep_otp_jtag_req_i.aw.addr <= EfuseMmrLast);
  assign is_rd_access_token = (axil_sep_otp_jtag_req_i.ar.addr >= EfuseMmrBase) &&
                              (axil_sep_otp_jtag_req_i.ar.addr <= EfuseMmrLast);

  // A differential-decode integrity error (lc_sigint_err) is treated as a restricted state, exactly like PROD / RMA_SiP.
  assign lc_restricted_state = lc_sigint_err ||
                                 (lc_state_local_raw == 4'b0001) ||                               // PROD STATE
                                 (lc_state_local_raw[sep_pkg::LcStateBitWidth-1:1] == 3'b001);    // RMA_SIP STATE

  always_comb begin
    jtag_aw_target = JTAG_TARGET_ERROR;
    if (!lc_restricted_state || is_wr_access_token) begin
      if ((axil_sep_otp_jtag_req_i.aw.addr >= EfusePageBase) &&
          (axil_sep_otp_jtag_req_i.aw.addr <= EfusePageLast)) begin
        jtag_aw_target = JTAG_TARGET_REGS;
      end else if ((axil_sep_otp_jtag_req_i.aw.addr >= EfuseShimBase) &&
                   (axil_sep_otp_jtag_req_i.aw.addr <= EfuseShimLast)) begin
        jtag_aw_target = JTAG_TARGET_SHIM;
      end
    end

    jtag_ar_target = JTAG_TARGET_ERROR;
    if (!lc_restricted_state || is_rd_access_token) begin
      if ((axil_sep_otp_jtag_req_i.ar.addr >= EfusePageBase) &&
          (axil_sep_otp_jtag_req_i.ar.addr <= EfusePageLast)) begin
        jtag_ar_target = JTAG_TARGET_REGS;
      end else if ((axil_sep_otp_jtag_req_i.ar.addr >= EfuseShimBase) &&
                   (axil_sep_otp_jtag_req_i.ar.addr <= EfuseShimLast)) begin
        jtag_ar_target = JTAG_TARGET_SHIM;
      end
    end
  end

  axi_lite_demux #(
    .aw_chan_t(sep_efuse_pkg::efuse_axil_aw_chan_t),
    .w_chan_t(sep_efuse_pkg::efuse_axil_w_chan_t),
    .b_chan_t(sep_efuse_pkg::efuse_axil_b_chan_t),
    .ar_chan_t(sep_efuse_pkg::efuse_axil_ar_chan_t),
    .r_chan_t(sep_efuse_pkg::efuse_axil_r_chan_t),
    .axi_req_t(sep_efuse_pkg::efuse_axil_req_t),
    .axi_resp_t(sep_efuse_pkg::efuse_axil_resp_t),
    .NoMstPorts(3),
    .MaxTrans(2),
    .FallThrough(1'b1),
    .SpillAw(1'b1),
    .SpillW(1'b1),
    .SpillB(1'b1),
    .SpillAr(1'b1),
    .SpillR(1'b1)
  ) u_axi_lite_demux_jtag_access_ctrl (
    .clk_i(clk_i),
    .rst_ni(rst_ni),
    .slv_req_i(axil_sep_otp_jtag_req_i),
    .slv_aw_select_i(jtag_aw_target),
    .slv_ar_select_i(jtag_ar_target),
    .slv_resp_o(axil_sep_otp_jtag_resp_o),
    .mst_reqs_o(axil_sep_otp_jtag_req_filtered),
    .mst_resps_i(axil_sep_otp_jtag_resp_filtered)
  );

  prim_axi_lite_err_slv #(
    .AXI_ADDR_WIDTH(sep_efuse_pkg::AddrWidth),
    .AXI_DATA_WIDTH(sep_efuse_pkg::DataWidth),
    .axil_req_t    (sep_efuse_pkg::efuse_axil_req_t),
    .axil_resp_t   (sep_efuse_pkg::efuse_axil_resp_t),
    .RESP          (axi_pkg::RESP_SLVERR),
    .RESP_WIDTH    (sep_efuse_pkg::DataWidth),
    .RESP_DATA     (32'hbadcab1e),
    .MAX_TRANS     (2)
  ) u_prim_axi_lite_err_slv_jtag_access_ctrl (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .axil_req_i (axil_sep_otp_jtag_req_filtered[JTAG_TARGET_ERROR]),
    .axil_resp_o(axil_sep_otp_jtag_resp_filtered[JTAG_TARGET_ERROR])
  );

  // Slave port 0 = functional shim slave, slave port 1 = JTAG.
  axi_lite_mux #(
    .aw_chan_t   (sep_efuse_pkg::efuse_axil_aw_chan_t),
    .w_chan_t    (sep_efuse_pkg::efuse_axil_w_chan_t),
    .b_chan_t    (sep_efuse_pkg::efuse_axil_b_chan_t),
    .ar_chan_t   (sep_efuse_pkg::efuse_axil_ar_chan_t),
    .r_chan_t    (sep_efuse_pkg::efuse_axil_r_chan_t),
    .axi_req_t   (sep_efuse_pkg::efuse_axil_req_t),
    .axi_resp_t  (sep_efuse_pkg::efuse_axil_resp_t),
    .NoSlvPorts  (2),
    .MaxTrans    (2),
    .FallThrough (1'b0),
    .SpillAw     (1'b1),
    .SpillW      (1'b1),
    .SpillB      (1'b1),
    .SpillAr     (1'b1),
    .SpillR      (1'b1)
  ) u_efuse_shim_axi_lite_mux (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .slv_reqs_i  ({axil_sep_otp_jtag_req_filtered[JTAG_TARGET_SHIM],  efuse_shim_axil_req}),
    .slv_resps_o ({axil_sep_otp_jtag_resp_filtered[JTAG_TARGET_SHIM], efuse_shim_axil_resp}),
    .mst_req_o   (efuse_bank_ctrl_precut_req),
    .mst_resp_i  (efuse_bank_ctrl_precut_resp)
  );

  // Merge the crossbar-sourced AXI-Lite path with the Key Manager AXI-Lite
  // path. Slave port 0 = crossbar path, slave port 1 = Key Manager.
  axi_lite_mux #(
    .aw_chan_t   (sep_efuse_pkg::efuse_axil_aw_chan_t),
    .w_chan_t    (sep_efuse_pkg::efuse_axil_w_chan_t),
    .b_chan_t    (sep_efuse_pkg::efuse_axil_b_chan_t),
    .ar_chan_t   (sep_efuse_pkg::efuse_axil_ar_chan_t),
    .r_chan_t    (sep_efuse_pkg::efuse_axil_r_chan_t),
    .axi_req_t   (sep_efuse_pkg::efuse_axil_req_t),
    .axi_resp_t  (sep_efuse_pkg::efuse_axil_resp_t),
    .NoSlvPorts  (2),
    .MaxTrans    (2),
    .FallThrough (1'b0),
    .SpillAw     (1'b1),
    .SpillW      (1'b1),
    .SpillB      (1'b1),
    .SpillAr     (1'b1),
    .SpillR      (1'b1)
  ) u_km_efuse_axi_lite_mux (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .slv_reqs_i  ({km_efuse_axil_req_i,  efuse_axil_req_i}),
    .slv_resps_o ({km_efuse_axil_resp_o, efuse_axil_resp_o}),
    .mst_req_o   (efuse_axil_mux_req),
    .mst_resp_i  (efuse_axil_mux_resp)
  );

  /////////////////////////////////////////////////////////////
  // eFuse Interface Controller
  /////////////////////////////////////////////////////////////

  // Every field-map idx other than '1 must have a lock pair in the 2 * (NumEfuseFields - 1) lock
  // bits the controller gives the map. The lock lookups read an idx outside the vector as locked,
  // so this check finds the malformed map.
  for (genvar i = 0; i < sep_efuse_pkg::NumEfuseFields; i++) begin : gen_field_lock_idx
    `OCAH_ASSERT_STATIC(FieldMapIdxHasLockPair_A,
                        (sep_efuse_pkg::EfuseFieldMap[i].idx == '1) ||
        (int'(sep_efuse_pkg::EfuseFieldMap[i].idx) < int'(sep_efuse_pkg::NumEfuseFields - 1)))
  end

  // A policy slot outside the lock vector would leave its fuse lock pair sensed.
  function automatic bit lock_slot_mapped(int unsigned slot);
    if (slot >= sep_efuse_pkg::NumEfuseFields - 1) return 1'b0;
    for (int i = 0; i < sep_efuse_pkg::NumEfuseFields; i++) begin
      if ((sep_efuse_pkg::EfuseFieldMap[i].idx != '1) &&
          (int'(sep_efuse_pkg::EfuseFieldMap[i].idx) == int'(slot))) begin
        return 1'b1;
      end
    end
    return 1'b0;
  endfunction

  for (genvar i = 0; i < $size(sep_efuse_pkg::PolicyLockSlots); i++) begin : gen_policy_lock_slot
    `OCAH_ASSERT_STATIC(PolicyLockSlotMapped_A, lock_slot_mapped(sep_efuse_pkg::PolicyLockSlots[i]))
  end

  // A shadow-writable slot is also a policy slot, so its write lock senses as 0.
  `OCAH_ASSERT_STATIC(
      ShadowWritableLockSlotsArePolicy_A,
      (sep_efuse_pkg::SenseZeroLocks & sep_efuse_pkg::ShadowWriteExemptLocks) == sep_efuse_pkg::ShadowWriteExemptLocks)

  efuse_interface_controller #(
    .ADDR_WIDTH                 (sep_efuse_pkg::AddrWidth),
    .DATA_WIDTH                 (sep_efuse_pkg::DataWidth),

    .addr_t                     (sep_efuse_pkg::addr_t),
    .data_t                     (sep_efuse_pkg::data_t),
    .strb_t                     (sep_efuse_pkg::strb_t),
    .efuse_axil_req_t           (sep_efuse_pkg::efuse_axil_req_t),
    .efuse_axil_resp_t          (sep_efuse_pkg::efuse_axil_resp_t),

    .efuse_axil_aw_chan_t       (sep_efuse_pkg::efuse_axil_aw_chan_t),
    .efuse_axil_w_chan_t        (sep_efuse_pkg::efuse_axil_w_chan_t),
    .efuse_axil_b_chan_t        (sep_efuse_pkg::efuse_axil_b_chan_t),
    .efuse_axil_ar_chan_t       (sep_efuse_pkg::efuse_axil_ar_chan_t),
    .efuse_axil_r_chan_t        (sep_efuse_pkg::efuse_axil_r_chan_t),
    .efuse_apb_req_t            (sep_efuse_pkg::efuse_apb_req_t),
    .efuse_apb_resp_t           (sep_efuse_pkg::efuse_apb_resp_t),

    .efuse_addr_t               (sep_efuse_pkg::efuse_addr_bit_t),
    .efuse_data_t               (sep_efuse_pkg::efuse_data_t),
    .efuse_word_counter_t       (sep_efuse_pkg::efuse_word_counter_t),
    .fuse_command_req_t         (sep_efuse_pkg::fuse_command_req_t),
    .fuse_command_resp_t        (sep_efuse_pkg::fuse_command_resp_t),

    .SEP_SEC_DISABLE_TOKEN      (SEP_SEC_DISABLE_TOKEN),

    .EFUSE_MAP_REG_MAP_BASE_ADDR(32'(sep_top_addrmap_pkg::SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_BASE_ADDR)),
    .EFUSE_MAP_REG_MAP_SIZE     (32'(sep_top_addrmap_pkg::SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIZE)),

    .EFUSE_MMR_REG_MAP_BASE_ADDR(32'(sep_top_addrmap_pkg::SEP_TOP_SEP_EFUSE_WRAP_EFUSE_MMR_BASE_ADDR)),

    .EFUSE_CTRL_REG_MAP_BASE_ADDR(32'(sep_top_addrmap_pkg::SEP_TOP_SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_BASE_ADDR)),

    .SHADOW_REG_BITS            (sep_efuse_pkg::ShadowRegBits),
    .EFUSE_MACRO_WORD_WIDTH     (sep_efuse_pkg::NumFuseWordWidth),

    .EFUSE_FIELDS               (sep_efuse_pkg::NumEfuseFields),

    .HAS_LC_STATE               (1'b1), // SEP has LC state
    .CLASS1_SHADOW_RANGES       (sep_efuse_pkg::Class1ShadowRanges),
    .SECRET_SHADOW_RANGES       (sep_efuse_pkg::SecretShadowRanges),
    .LC_STATE_BIT_POSITION      (sep_pkg::LcStateBitPosition),
    .TIED_ZERO_LOCKS            (sep_efuse_pkg::TiedZeroLocks),
    .SENSE_ZERO_LOCKS           (sep_efuse_pkg::SenseZeroLocks),
    .SHADOW_WRITE_EXEMPT_LOCKS  (sep_efuse_pkg::ShadowWriteExemptLocks),

    .efuse_map_t                (sep_efuse_pkg::efuse_map_t)

  ) u_efuse_interface_controller (
    // Global Interface
    .clk_i                      (clk_i),
    .rst_ni                     (rst_ni),

    .test_en_i                  (test_en_i),
    .scan_rst_ni                (scan_rst_ni),

    // AXI4-Lite Register Interface (muxed crossbar + Key Manager)
    .axil_req_i                 (efuse_axil_mux_req),
    .axil_resp_o                (efuse_axil_mux_resp),

    .axil_jtag_req_i            (axil_sep_otp_jtag_req_filtered[JTAG_TARGET_REGS]),
    .axil_jtag_resp_o           (axil_sep_otp_jtag_resp_filtered[JTAG_TARGET_REGS]),

    // eFuse Command Interface - custom interface for SHIM state machine
    .fuse_command_req_o         (efuse_shim_command_req_o),
    .fuse_command_resp_i        (efuse_shim_command_resp_i),

    .secure_tm_i                (secure_tm_n0_scan),
    .security_disable_i         (security_disable), // Driven by this controller's own security_disable_o
    .efuse_field_map_i          (sep_efuse_pkg::EfuseFieldMap),
    .supplementary_field_map_i        ('0),

    .reset_n_o                  (sep_intermediate_reset_no),
    .fuse_sense_done_o          (fuse_sense_done),
    .security_disable_o         (security_disable),
    .shadow_regs_o              (shadow_regs_o),
    .supplementary_shadow_regs_o      (),

    .ext_boot_seq_done_i        (ext_boot_seq_done_i), // Integration-defined boot-sequence-done indication

    // Debug signals
    .is_write_locked_shadow_regs_o      (sep_efuse_debug_o[0]),
    .is_read_locked_shadow_regs_o       (sep_efuse_debug_o[1]),
    .is_program_locked_o                (sep_efuse_debug_o[2]),
    .is_read_locked_o                   (sep_efuse_debug_o[3]),
    .is_write_setup_only_o              (sep_efuse_debug_o[4]),
    .is_lc_state_access_o               (sep_efuse_debug_o[5]),
    .is_read_timeout_debug_o            (sep_efuse_debug_o[6]),
    .is_program_timeout_debug_o         (sep_efuse_debug_o[7]),
    .is_efuse_req_err_o                 (sep_efuse_debug_o[8]),
    .is_secure_tm_blocked_o             (sep_efuse_debug_o[9]),
    .is_rma_sip_token_match_debug_o     (),
    .is_rma_chiplet_token_match_debug_o (),

    .locked_field_access_interrupt_o    (locked_field_access_interrupt_o),

    .token_match_fault_o                (token_match_fault_o),
    .fsm_state_debug_o                  (sep_efuse_debug_o[15:10])
  );

  axi_cut #(
    .aw_chan_t  (sep_efuse_pkg::efuse_axil_aw_chan_t),
    .w_chan_t   (sep_efuse_pkg::efuse_axil_w_chan_t),
    .b_chan_t   (sep_efuse_pkg::efuse_axil_b_chan_t),
    .ar_chan_t  (sep_efuse_pkg::efuse_axil_ar_chan_t),
    .r_chan_t   (sep_efuse_pkg::efuse_axil_r_chan_t),
    .axi_req_t  (sep_efuse_pkg::efuse_axil_req_t),
    .axi_resp_t (sep_efuse_pkg::efuse_axil_resp_t)
  ) u_efuse_bank_ctrl_cut (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .slv_req_i  (efuse_bank_ctrl_precut_req),
    .slv_resp_o (efuse_bank_ctrl_precut_resp),
    .mst_req_o  (efuse_bank_ctrl_req_o),
    .mst_resp_i (efuse_bank_ctrl_resp_i)
  );



  // SEP LC state output
  assign lc_state_o = shadow_regs_o.fields.lc_state.lc_state;

  assign secure_tm_o = secure_tm_n0_scan;
  assign security_disable_o = security_disable;
  assign fuse_sense_done_o = fuse_sense_done;

endmodule
