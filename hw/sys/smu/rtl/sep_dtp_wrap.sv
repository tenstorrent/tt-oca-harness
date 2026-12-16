// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Hold the SMU units outside the SMC: the DTP, the optional SEP, the SMU AXI crossbar, the
// inbound boundary cut and the ID-width converters.
//
// smu instantiates this module beside smc and joins the two with wires only, so an integrator
// can place smc and sep_dtp_wrap in separate physical partitions by instantiating both directly
// with the same connections as smu. Every smc_* port connects to the smc port of the same
// function; the remaining ports are smu ports. When CFG.SEP is 0 there is no SEP or crossbar:
// the SMC reaches the external AXI ports through ID-width converters, and the SEP-side outputs
// are tied off. When CFG.JTAG_ENABLE is 0 the SMC and SEP JTAG controls come from an external
// JTAG block instead of the DTP.

`include "ocah_assert.svh"

module sep_dtp_wrap #(
  parameter smu_pkg::smu_cfg_t CFG = smu_pkg::SmuConfigs[0],  // SMU configuration, as the smu
                                                              // CFG.
  parameter type  ic_reset_ext_t = jtag_tap_pkg::jtag_ic_reset_default_t,  // External IC_RESET
                                                                           // TDR slice type, as
                                                                           // the smu
                                                                           // ic_reset_ext_t.

  localparam int unsigned  XtrigNumCtp          = CFG.XTRIG_NUM_CTP,  // External cross-trigger
                                                                      // port count.
  localparam int unsigned  XtrigNumIntCt        = CFG.XTRIG_NUM_INT_CT,  // SMU-exposed internal
                                                                         // CT lane count.
  localparam int unsigned  XtrigNumClkStopReq   = CFG.XTRIG_NUM_CLK_STOP_REQ,  // SMU-exposed
                                                                               // clock-stop
                                                                               // request count.
  localparam int unsigned  DtpXtrigNumIntCt     = smu_pkg::dtp_xtrig_num_int_ct(CFG),  // Internal
                                                                                       // CT count
                                                                                       // including
                                                                                       // the SMC
                                                                                       // lanes.
  localparam int unsigned  DtpXtrigNumClkStopReq = smu_pkg::dtp_xtrig_num_clk_stop_req(CFG),  // Clock-stop count including the SMC lane.
  localparam int unsigned  JtagNumExtraStapPorts = smu_pkg::jtag_num_extra_stap_ports(CFG),  // Extra STAP port count; at least one for tie-off.
  localparam smu_pkg::dtp_ct_mode_t  DtpXtrigIntCtMode = smu_pkg::dtp_xtrig_int_ct_mode(CFG)  // Per-lane CTM mode vector with the SMC lanes in the default wire-OR configuration.
) (
  input  logic  clk_smu_i,                      // SMU clock; clocks the DTP, the SEP and the
                                                // crossbar.
  input  logic  clk_ref_i,                      // Reference clock, forwarded to the SEP.
  input  logic  clk_sep_wdt_i,                  // SEP watchdog timer clock.
  input  logic  entropy_rosc_sample_clk_i,      // Ring-oscillator sample clock for the SEP
                                                // entropy source.

  input  logic  rst_primary_smc_clk_ni,         // SMC primary reset on clk_smu_i, active-low.
  input  logic  rst_primary_ref_clk_ni,         // SMC primary reset on clk_ref_i, active-low.
  input  logic  rst_wdt_ni,                     // SMC watchdog reset on clk_smu_i, active-low.
  input  logic  powergood_stable_i,             // Stretched power good from the SMC; the DTP and
                                                // SEP debug power-on reset.

  input  logic  test_en_i,                      // Scan test mode enable, active-high.
  input  logic  scan_rst_ni,                    // DFT scan reset, active-low.

  input  prim_jtag_pkg::jtag_tap_ctrl_t  jtag_ptap_client_tap_ctrl_i,  // Primary TAP control.
  input  logic            jtag_ptap_client_tdi_i,  // Primary TAP TDI.
  output logic            jtag_ptap_client_tdo_o,  // Primary TAP TDO.
  output logic            jtag_ptap_client_tdo_oen_o,  // Primary TAP TDO output enable.

  output prim_jtag_pkg::jtag_scan_ctrl_t  jtag_bsr_host_scan_ctrl_o,  // Boundary-scan host scan control.
  input  logic             jtag_bsr_host_scan_in_i,  // Boundary-scan chain input.
  output logic             jtag_bsr_host_scan_out_o,  // Boundary-scan chain output.

  output prim_jtag_pkg::jtag_tap_ctrl_t  jtag_stap_io_host_tap_ctrl_o,  // I/O STAP host TAP control.
  input  logic            jtag_stap_io_host_tdi_i,  // I/O STAP TDI.
  output logic            jtag_stap_io_host_tdo_o,  // I/O STAP TDO.
  output logic            jtag_stap_io_host_tdo_oen_o,  // I/O STAP TDO output enable.

  output prim_jtag_pkg::jtag_tap_ctrl_t  jtag_stap_extra_host_tap_ctrl_o [JtagNumExtraStapPorts-1:0],  // Extra STAP host TAP controls.
  input  logic            jtag_stap_extra_host_tdi_i      [JtagNumExtraStapPorts-1:0],  // Extra STAP TDI bits.
  output logic            jtag_stap_extra_host_tdo_o      [JtagNumExtraStapPorts-1:0],  // Extra STAP TDO bits.
  output logic            jtag_stap_extra_host_tdo_oen_o  [JtagNumExtraStapPorts-1:0],  // Extra STAP TDO output enables.

  output prim_jtag_pkg::jtag_scan_ctrl_t  jtag_stap_host_scan_ctrl_o,  // Extended STAP scan control.
  input  logic             jtag_stap_host_scan_in_i,  // Extended STAP scan input.
  output logic             jtag_stap_host_scan_out_o,  // Extended STAP scan output.

  output prim_jtag_pkg::jtag_scan_ctrl_t  jtag_dfd_host_scan_ctrl_o,  // DFD iJTAG scan control.
  input  logic             jtag_dfd_host_scan_in_i,  // DFD iJTAG scan input.
  output logic             jtag_dfd_host_scan_out_o,  // DFD iJTAG scan output.

  output prim_jtag_pkg::jtag_scan_ctrl_t  jtag_dft_secure_host_scan_ctrl_o,  // Secure DFT iJTAG scan control.
  input  logic             jtag_dft_secure_host_scan_in_i,  // Secure DFT iJTAG scan input.
  output logic             jtag_dft_secure_host_scan_out_o,  // Secure DFT iJTAG scan output.

  output prim_jtag_pkg::jtag_scan_ctrl_t  jtag_dft_host_scan_ctrl_o,  // Non-secure DFT iJTAG scan control.
  input  logic             jtag_dft_host_scan_in_i,  // Non-secure DFT iJTAG scan input.
  output logic             jtag_dft_host_scan_out_o,  // Non-secure DFT iJTAG scan output.

  output logic  dtp_stop_clks_o,                // Registered OR of the DTP DEBUG_CONTROL clock
                                                // stop and the DTP clock-stop request lanes.

  output jtag_tap_pkg::tap_state_e                      jtag_ptap_state_o,  // Primary TAP FSM state.
  output jtag_inst_reg_pkg::jtag_instruction_decoded_e  jtag_ptap_inst_decoded_o,  // Decoded primary TAP instruction.

  output ic_reset_ext_t  jtag_ic_reset_ext_o,   // External IC_RESET TDR slice. Each .ovrd bit
                                                // is 0 while a level of
                                                // CFG.JTAG_IC_RESET_EXT_GATE is closed.

  input  logic  jtag_clock_stop_i,              // DEBUG_CONTROL clock stop, TCK domain.
  input  logic  jtag_cla_clock_stop_en_i,         // DEBUG_CONTROL CLA clock-stop enable, TCK
                                                  // domain.
  input  logic  jtag_boot_stall_ovrd_i,         // DEBUG_CONTROL boot-stall override, TCK domain.
  input  logic  jtag_boot_stall_i,              // DEBUG_CONTROL boot stall, TCK domain.
  output logic  dtp_cla_clock_stop_o,           // OR of the DTP clock-stop request lanes,
                                                // combinational.
  input  smc_pkg::jtag_smc_reset_ctrl_t  jtag_ic_reset_smc_i,       // SMC IC_RESET slice, TCK
                                                                    // domain, gated as the DTP
                                                                    // SMC slice.
  input  sep_pkg::jtag_sep_reset_ctrl_t  jtag_ic_reset_sep_i,       // SEP IC_RESET slice, TCK
                                                                    // domain, gated as the DTP
                                                                    // SEP slice.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_smc_dmi_tdr_i,       // SMC fabric JTAG2AXI DMI TDR.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_smc_dmi_tdr_o,       // SMC fabric JTAG2AXI DMI
                                                                // capture value.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_smc_otp_dmi_tdr_i,       // SMC OTP JTAG2AXI DMI TDR.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_smc_otp_dmi_tdr_o,       // SMC OTP JTAG2AXI DMI
                                                                    // capture value.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_sep_otp_dmi_tdr_i,       // SEP OTP JTAG2AXI DMI TDR.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_sep_otp_dmi_tdr_o,       // SEP OTP JTAG2AXI DMI
                                                                    // capture value.
  input  prim_jtag_pkg::jtag_tap_ctrl_t  jtag_smc_cpu_client_tap_ctrl_i,       // SMC CPU debug
                                                                               // TAP control.
  input  logic  jtag_smc_cpu_client_tdi_i,         // SMC CPU debug TAP TDI.
  output logic  jtag_smc_cpu_client_tdo_o,         // SMC CPU debug TAP TDO; 0 when
                                                   // CFG.JTAG_ENABLE is 1.
  input  prim_jtag_pkg::jtag_tap_ctrl_t  jtag_sep_cpu_client_tap_ctrl_i,       // SEP CPU debug
                                                                               // TAP control.
  input  logic  jtag_sep_cpu_client_tdi_i,         // SEP CPU debug TAP TDI.
  output logic  jtag_sep_cpu_client_tdo_o,         // SEP CPU debug TAP TDO; 0 when
                                                   // CFG.JTAG_ENABLE is 1 or CFG.SEP is 0.
  output sep_lifecycle_ctrl_pkg::dbg_disable_t  sep_dbg_disable_o,  // Per-path debug/test
                                                                    // disables, from the
                                                                    // off-scan flops of the SEP
                                                                    // lifecycle controller in
                                                                    // clk_smu_i; all 0 with
                                                                    // CFG.SEP at 0.

  output logic [XtrigNumIntCt-1:0]  xtrig_ctm_src_req_o,  // CTM source requests toward sinks.
  input  logic [XtrigNumIntCt-1:0]  xtrig_ctm_src_ack_i,  // CTM source acknowledges from sinks.
  input  logic [XtrigNumIntCt-1:0]  xtrig_ctm_dst_req_i,  // CTM destination requests from
                                                          // sources.
  output logic [XtrigNumIntCt-1:0]  xtrig_ctm_dst_ack_o,  // CTM destination acknowledges toward
                                                          // sources.

  input  logic [XtrigNumClkStopReq-1:0]  xtrig_clk_stop_req_i,  // Per-lane clock-stop requests.

  output logic [XtrigNumCtp-1:0]  xtrig_ctp_req_out_dout_o,  // CTP req-out pad data.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_req_out_dout_en_o,  // CTP req-out pad output enable.
  input  logic [XtrigNumCtp-1:0]  xtrig_ctp_req_out_din_i,  // CTP req-out pad input.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_req_out_din_en_o,  // CTP req-out pad input enable.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_req_in_dout_o,  // CTP req-in pad data.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_req_in_dout_en_o,  // CTP req-in pad output enable.
  input  logic [XtrigNumCtp-1:0]  xtrig_ctp_req_in_din_i,  // CTP req-in pad input.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_req_in_din_en_o,  // CTP req-in pad input enable.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_in_dout_o,  // CTP ack-in pad data.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_in_dout_en_o,  // CTP ack-in pad output enable.
  input  logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_in_din_i,  // CTP ack-in pad input.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_in_din_en_o,  // CTP ack-in pad input enable.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_out_dout_o,  // CTP ack-out pad data.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_out_dout_en_o,  // CTP ack-out pad output enable.
  input  logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_out_din_i,  // CTP ack-out pad input.
  output logic [XtrigNumCtp-1:0]  xtrig_ctp_ack_out_din_en_o,  // CTP ack-out pad input enable.

  input  smu_axi_xbar_pkg::axi_56_64_req_t   smu_axi_in_req_i,  // External AXI request into the
                                                                // SMU.
  output smu_axi_xbar_pkg::axi_56_64_resp_t  smu_axi_in_resp_o,  // External AXI response.
  output smu_axi_xbar_pkg::axi_out_req_t     smu_axi_out_req_o,  // Outbound AXI request toward
                                                                 // the external system.
  input  smu_axi_xbar_pkg::axi_out_resp_t    smu_axi_out_resp_i,  // External system response.

  output smc_pkg::smc_jtag_56_64_2_12_axi_req_t   smc_jtag_axi_req_o,  // DTP JTAG2AXI request to
                                                                       // the SMC jtag_axi_in.
  input  smc_pkg::smc_jtag_56_64_2_12_axi_resp_t  smc_jtag_axi_resp_i,  // SMC jtag_axi_in
                                                                        // response.
  output smc_pkg::smc_axil_32_32_req_t   smc_otp_jtag_axil_req_o,  // DTP SMC OTP JTAG AXI-Lite
                                                                   // request.
  input  smc_pkg::smc_axil_32_32_resp_t  smc_otp_jtag_axil_resp_i,  // SMC OTP JTAG AXI-Lite
                                                                    // response.
  input  smc_pkg::smc_axil_32_32_req_t   smc_dtp_csr_axil_req_i,  // SMC request to the DTP
                                                                  // cross-trigger CSRs.
  output smc_pkg::smc_axil_32_32_resp_t  smc_dtp_csr_axil_resp_o,  // DTP cross-trigger CSR
                                                                   // response.
  input  smc_pkg::smc_sys_out_56_64_8_12_axi_req_t   smc_output_axi_req_i,  // SMC outbound AXI
                                                                            // request.
  output smc_pkg::smc_sys_out_56_64_8_12_axi_resp_t  smc_output_axi_resp_o,  // SMC outbound AXI
                                                                             // response.
  output smc_pkg::smc_sys_in_56_64_6_12_axi_req_t    smc_sys_axi_in_req_o,  // System AXI request
                                                                            // to the SMC.
  input  smc_pkg::smc_sys_in_56_64_6_12_axi_resp_t   smc_sys_axi_in_resp_i,  // SMC system AXI
                                                                             // response.
  output smc_pkg::smc_sep_in_56_64_6_12_axi_req_t    smc_sep_axi_in_req_o,  // SEP-to-SMC AXI
                                                                            // request; 0 when
                                                                            // CFG.SEP is 0.
  input  smc_pkg::smc_sep_in_56_64_6_12_axi_resp_t   smc_sep_axi_in_resp_i,  // SEP-to-SMC AXI
                                                                             // response.

  output logic  smc_cpu_jtag_tck_o,             // SMC CPU debug TAP TCK.
  output logic  smc_cpu_jtag_tms_o,             // SMC CPU debug TAP TMS.
  output logic  smc_cpu_jtag_tdi_o,             // SMC CPU debug TAP TDI, from the DTP SMC STAP or
                                                // the external JTAG block.
  output logic  smc_cpu_jtag_reset_o,           // SMC CPU debug TAP reset, active-high.
  input  logic  smc_cpu_jtag_tdo_i,             // SMC CPU debug TAP TDO.

  output smc_pkg::jtag_smc_reset_ctrl_t  smc_jtag_reset_ctrl_o,  // SMC IC_RESET overrides.
  output logic  smc_boot_stall_jtag_ovrd_o,     // Boot-stall JTAG override.
  output logic  smc_boot_stall_jtag_val_o,      // Boot-stall JTAG value.
  output logic  smc_cla_clock_stop_en_o,        // DEBUG_CONTROL CLA clock-stop enable.
  input  logic  smc_clocks_stopped_by_cla_i,    // SMC CLA clock-stop status, the SMC lane of the
                                                // DTP clock-stop requests.
  input  smc_pkg::xtrigger_t  smc_xtrigger_i,   // SMC cross-trigger outputs, the SMC CTM
                                                // destination lanes.
  output smc_pkg::xtrigger_t  smc_xtrigger_o,   // SMC CTM source lanes to the SMC
                                                // cross-trigger inputs.
  input  logic [cla_pkg::CLA_NUMBER_OF_CUSTOM_ACTIONS-1:0]  smc_cla_ext_action_custom_i,  // SMC
                                                                                          // CLA
                                                                                          // custom
                                                                                          // actions:
                                                                                          // SEP
                                                                                          // CPU
                                                                                          // halt
                                                                                          // and
                                                                                          // run.
  input  logic  smc_fuse_sense_done_i,          // SMC fuse sense complete.
  input  smc_pkg::smc_axi_addr_t  smc_global_base_i,  // SMC aperture base.
  input  logic [31:0]             smc_region_size_i,  // SMC aperture size in bytes.
  input  logic  smc_lc_sigint_err_i,            // SMC eFuse lifecycle signal-integrity error.
  input  logic  ext_boot_seq_done_qual_i,       // Qualified external boot-sequence done from
                                                // the SMC.
  output logic [sep_pkg::NumMailboxes-1:0]  sep_mailbox_interrupts_o,  // SEP mailbox interrupts
                                                                       // to the SMC.
  output logic  sep_wdt_reset_no,               // SEP watchdog reset request to the SMC,
                                                // active-low.
  output logic  sep_security_disable_o,         // SEP security disable to the SMC.
  output logic [383:0]  sep_ext_debug_bus_o,    // SEP debug bus, the low 384 bits of the SMC
                                                // ext_debug_bus_i; 0 when CFG.SEP is 0.

  output logic        sep_spi_enable_o,         // SEP SPI pad-mux enable.
  output logic        sep_spi_clk_o,            // SEP SPI clock.
  output logic [7:0]  sep_spi_txd_o,            // SEP SPI transmit data.
  output logic        sep_spi_cs_n_o,           // SEP SPI chip select, active-low.
  output logic        sep_spi_cs_oe_n_o,        // SEP SPI chip-select output enable, active-low.
  output logic        sep_spi_cs_ie_n_o,        // SEP SPI chip-select input enable, active-low.
  output logic        sep_spi_clk_ie_n_o,       // SEP SPI clock input enable, active-low.
  output logic        sep_spi_clk_oe_n_o,       // SEP SPI clock output enable, active-low.
  output logic        sep_spi_dqs_ie_n_o,       // SEP SPI DQS input enable, active-low.
  output logic        sep_spi_dqs_oe_n_o,       // SEP SPI DQS output enable, active-low.
  output logic [7:0]  sep_spi_dq_ie_n_o,        // SEP SPI DQ input enables, active-low.
  output logic [7:0]  sep_spi_dq_oe_n_o,        // SEP SPI DQ output enables, active-low.
  output logic        sep_spi_mem_rebar_oepad_o,  // SEP SPI reset-pad output enable.
  output logic        sep_spi_mem_rebar_opad_o,   // SEP SPI reset-pad output.
  output logic        sep_spi_mem_rebar_iepad_o,  // SEP SPI reset-pad input enable.
  input  logic [7:0]  sep_spi_rxd_i,            // SEP SPI receive data from the SMC pad mux.

  output sep_pkg::sep_ras_t  sep_ras_o,        // SEP error, watchdog and hang indications; zero
                                               // when CFG.SEP is 0.
  output logic [sep_pkg::SEP_SYSTEM_PERIPHERALS_56_ADDR_WIDTH-1:0] sep_global_base_o,  // SEP
                                                                                       // aperture
                                                                                       // base; 0
                                                                                       // when
                                                                                       // CFG.SEP
                                                                                       // is 0.
  output logic [sep_pkg::SEP_SYSTEM_PERIPHERALS_56_ADDR_WIDTH-1:0] sep_region_size_o,  // SEP
                                                                                       // aperture
                                                                                       // size; 0
                                                                                       // when
                                                                                       // CFG.SEP
                                                                                       // is 0.

  output logic [2*smc_pkg::LcStateWidth-1:0]  lc_state_o,  // Lifecycle state, to the SMC and the
                                                           // smu port; 8'hF0 when CFG.SEP is 0.
  output logic  lc_sigint_err_o,                // OR of the SEP and SMC lifecycle
                                                // signal-integrity errors.

  output sep_pkg::sep_sram_req_t     sep_sram_req_o,  // SEP SRAM request.
  input  sep_pkg::sep_sram_rsp_t     sep_sram_rsp_i,  // SEP SRAM response.
  output sep_pkg::sep_boot_rom_req_t sep_boot_rom_req_o,  // SEP boot-ROM request.
  input  sep_pkg::sep_boot_rom_rsp_t sep_boot_rom_rsp_i,  // SEP boot-ROM read data.
  output sep_pkg::sep_cpu_tcm_req_t  sep_cpu_tcm_req_o,  // SEP CPU TCM request.
  input  sep_pkg::sep_cpu_tcm_rsp_t  sep_cpu_tcm_rsp_i,  // SEP CPU TCM response.

  output sep_efuse_pkg::efuse_axil_req_t    sep_efuse_bank_ctrl_req_o,  // SEP eFuse bank-control AXI-Lite request.
  input  sep_efuse_pkg::efuse_axil_resp_t   sep_efuse_bank_ctrl_resp_i,  // SEP eFuse bank-control AXI-Lite response.
  output sep_efuse_pkg::fuse_command_req_t  sep_efuse_shim_command_req_o,  // SEP eFuse shim command request.
  input  sep_efuse_pkg::fuse_command_resp_t sep_efuse_shim_command_resp_i,  // SEP eFuse shim command response.

  output sep_crypto_pkg::sep_crypto_pka_imem_sram_req_t  sep_crypto_pka_imem_sram_req_o,  // SEP PKA instruction-memory SRAM request.
  input  sep_crypto_pkg::sep_crypto_pka_imem_sram_rsp_t  sep_crypto_pka_imem_sram_rsp_i,  // SEP PKA instruction-memory SRAM response.
  output sep_crypto_pkg::sep_crypto_pka_dmem_sram_req_t  sep_crypto_pka_dmem_sram_req_o,  // SEP PKA data-memory SRAM request.
  input  sep_crypto_pkg::sep_crypto_pka_dmem_sram_rsp_t  sep_crypto_pka_dmem_sram_rsp_i,  // SEP PKA data-memory SRAM response.

  output sep_crypto_pkg::abr_mem_req_t  abr_mem_req_o,  // Adams Bridge external SRAM request.
  input  sep_crypto_pkg::abr_mem_rsp_t  abr_mem_rsp_i,  // Adams Bridge SRAM read data.

  output sep_pkg::sep_32_32_axil_req_t       ext_trng_axil_req_o,  // External TRNG AXI-Lite request.
  input  sep_pkg::sep_32_32_axil_resp_t      ext_trng_axil_resp_i,  // External TRNG AXI-Lite response.
  input  sep_crypto_pkg::ext_trng_axis_req_t ext_trng_axis_req_i [CFG.EXT_TRNG_NUM_AXIS-1:0],  // External TRNG AXI-stream requests.
  output sep_crypto_pkg::ext_trng_axis_rsp_t ext_trng_axis_rsp_o [CFG.EXT_TRNG_NUM_AXIS-1:0],  // External TRNG AXI-stream responses.
  input  logic                               ext_trng_irq_i,  // External TRNG interrupt.

  output km_intf_pkg::km_rom_mem_req_t   sep_km_rom_mem_req_o,  // SEP Key Manager ROM request.
  input  km_intf_pkg::km_rom_mem_rsp_t   sep_km_rom_mem_rsp_i,  // SEP Key Manager ROM response.
  output km_intf_pkg::km_sram_mem_req_t  sep_km_sram_mem_req_o,  // SEP Key Manager SRAM request.
  input  km_intf_pkg::km_sram_mem_rsp_t  sep_km_sram_mem_rsp_i,  // SEP Key Manager SRAM response.

  output sep_pkg::sep_32_64_6_12_axi_req_t   sep_external_req_o,  // SEP external AXI request.
  input  sep_pkg::sep_32_64_6_12_axi_resp_t  sep_external_resp_i,  // SEP external AXI response.

  output sep_pkg::sep_cpu_trace_t        sep_cpu_trace_o,  // SEP CPU trace bundle.
  input  sep_pkg::sep_lockstep_ctrl_t    sep_lockstep_ctrl_i,  // SEP lockstep control.
  output sep_pkg::sep_lockstep_status_t  sep_lockstep_status_o,  // SEP CPU lockstep status.

  input  wire logic [sep_pkg::NUM_EXTERNAL_IRQS-1:0]  sep_ext_interrupts_i,  // External interrupts into the SEP.

  output sep_efuse_pkg::sep_efuse_map_lc_disable_reg_t feat_ctrl_o,  // SEP lifecycle
                                                                     // feature-control vector;
                                                                     // all ones when CFG.SEP is
                                                                     // 0.
  output logic [1:0]  lcc_demote_state_1_o,     // Lifecycle demote state 1.
  output logic [1:0]  lcc_demote_state_2_o,     // Lifecycle demote state 2.
  output logic  secure_tm_o,                    // Secure test-mode indication; low when CFG.SEP
                                                // is 0.
  output logic  sep_fuse_dft_disable_o,         // Gate for DFT-inserted SEP OTP access paths;
                                                // high when CFG.SEP is 0.
  output logic  smc_fuse_dft_disable_o,         // Gate for DFT-inserted SMC OTP access paths;
                                                // high when CFG.SEP is 0.
  output logic  sep_fuse_sense_done_o,          // SEP fuse sense complete.
  input  logic  secure_tm_req_i                 // SEP secure test-mode request strap.
);

  `include "axi/assign.svh"

  //--------------------------------------------------------------------------
  // Internal Signals
  //--------------------------------------------------------------------------

  smc_pkg::smc_axil_32_32_req_t  dtp_axil_sep_otp_jtag_req;
  smc_pkg::smc_axil_32_32_resp_t dtp_axil_sep_otp_jtag_resp;

  // DTP outputs, used when CFG.JTAG_ENABLE is 1
  prim_jtag_pkg::jtag_tap_ctrl_t  jiu_smc_stap_tap_ctrl;
  logic                           jiu_smc_stap_tdo;
  prim_jtag_pkg::jtag_tap_ctrl_t  jiu_sep_stap_tap_ctrl;
  logic                           jiu_sep_stap_tdo;
  smc_pkg::jtag_smc_reset_ctrl_t  jiu_ic_reset_smc;
  sep_pkg::jtag_sep_reset_ctrl_t  jiu_ic_reset_sep;
  ic_reset_ext_t                  jiu_ic_reset_ext;
  logic                           jiu_boot_stall_ovrd;
  logic                           jiu_boot_stall;
  logic                           jiu_cla_clock_stop_en;
  /* verilator lint_off UNUSEDSIGNAL */
  logic                           dtp_smc_stap_tdo_oen;
  logic                           dtp_sep_stap_tdo_oen;
  /* verilator lint_on UNUSEDSIGNAL */

  // SMC and SEP JTAG controls, from the DTP or the external JTAG block
  prim_jtag_pkg::jtag_tap_ctrl_t  smc_stap_tap_ctrl;
  prim_jtag_pkg::jtag_tap_ctrl_t  sep_stap_tap_ctrl;
  logic                           sep_stap_tdi;
  logic                           sep_stap_tdo;
  sep_pkg::jtag_sep_reset_ctrl_t  sep_jtag_reset_ctrl;

  // IC_RESET slices before the IC_RESET override gate
  smc_pkg::jtag_smc_reset_ctrl_t  smc_jtag_reset_ctrl_ungated;
  sep_pkg::jtag_sep_reset_ctrl_t  sep_jtag_reset_ctrl_ungated;

  // DTP cross-trigger lanes, the low lanes reserved for the SMC
  logic [DtpXtrigNumIntCt-1:0]       dtp_xtrig_ctm_src_req;
  logic [DtpXtrigNumIntCt-1:0]       dtp_xtrig_ctm_src_ack;
  logic [DtpXtrigNumIntCt-1:0]       dtp_xtrig_ctm_dst_req;
  logic [DtpXtrigNumIntCt-1:0]       dtp_xtrig_ctm_dst_ack;
  logic [DtpXtrigNumClkStopReq-1:0]  dtp_xtrig_clk_stop_req;

  sep_lifecycle_ctrl_pkg::dbg_disable_t  sep_dbg_disable;
  logic                                  sep_dmi_core_enable;

  logic  sep_wdt_timer_rst_req;

  sep_io_pkg::sep_io_spi_req_t  sep_io_spi_req;
  sep_io_pkg::sep_io_spi_rsp_t  sep_io_spi_rsp;

  smu_axi_xbar_pkg::axi_56_64_req_t   smu_axi_in_cut_req;
  smu_axi_xbar_pkg::axi_56_64_resp_t  smu_axi_in_cut_resp;

  //--------------------------------------------------------------------------
  // DTP Instantiation
  //--------------------------------------------------------------------------

  dtp #(
    .JTAG_ENABLE              (32'(CFG.JTAG_ENABLE)),
    .JTAG_BSR_ENABLE          (CFG.JTAG_BSR_ENABLE),
    .JTAG_EXTEST_TRAIN_ENABLE (CFG.JTAG_EXTEST_TRAIN_ENABLE),
    .JTAG_EXTEST_PULSE_ENABLE (CFG.JTAG_EXTEST_PULSE_ENABLE),
    .JTAG_INTEST_ENABLE       (CFG.JTAG_INTEST_ENABLE),
    .JTAG_CLAMP_ENABLE        (CFG.JTAG_CLAMP_ENABLE),
    .JTAG_HIGHZ_ENABLE        (CFG.JTAG_HIGHZ_ENABLE),
    .JTAG_RUNBIST_ENABLE      (CFG.JTAG_RUNBIST_ENABLE),
    .JTAG_TMP_ENABLE          (CFG.JTAG_TMP_ENABLE),
    .JTAG_TEST_RST_BYPASS_ENABLE (CFG.JTAG_TEST_RST_BYPASS_ENABLE),
    // The SMC / SEP IC_RESET slices are always enabled; the external slice follows the SMU
    // `JTAG_IC_RESET_ENABLE` CFG bit.
    .JTAG_IC_RESET_SMC_ENABLE (1'b1),
    .JTAG_IC_RESET_SEP_ENABLE (CFG.SEP),
    .JTAG_IC_RESET_EXT_ENABLE (CFG.JTAG_IC_RESET_ENABLE),
    .JTAG_SMC_DBG_ENABLE      (CFG.JTAG_SMC_DBG_ENABLE),
    .JTAG_SEP_DBG_ENABLE      (CFG.SEP),
    .JTAG_STAP_IO_ENABLE      (CFG.JTAG_STAP_IO_ENABLE),
    .JTAG_NUM_EXTRA_STAPS      (CFG.JTAG_NUM_EXTRA_STAPS),
    .JTAG_IDCODE_MFR_ID        (CFG.JTAG_IDCODE_MFR_ID),
    .JTAG_IDCODE_PART_NUM      (CFG.JTAG_IDCODE_PART_NUM),
    .JTAG_IDCODE_SI_REV        (CFG.JTAG_IDCODE_SI_REV),
    .JTAG_OCH_VER              (CFG.JTAG_OCH_VER),
    .XTRIG_NUM_CTP             (CFG.XTRIG_NUM_CTP),
    .XTRIG_NUM_INT_CT          (DtpXtrigNumIntCt),
    .XTRIG_NUM_CLK_STOP_REQ    (DtpXtrigNumClkStopReq),
    .XTRIG_INT_CT_MODE         (DtpXtrigIntCtMode[DtpXtrigNumIntCt-1:0]),
    .jtag_tap_ctrl_t           (prim_jtag_pkg::jtag_tap_ctrl_t),
    .jtag_scan_ctrl_t          (prim_jtag_pkg::jtag_scan_ctrl_t),
    .ic_reset_smc_t            (smc_pkg::jtag_smc_reset_ctrl_t),
    .ic_reset_sep_t            (sep_pkg::jtag_sep_reset_ctrl_t),
    .ic_reset_ext_t            (ic_reset_ext_t),
    .smc_jtag_axi_req_t        (smc_pkg::smc_jtag_56_64_2_12_axi_req_t),
    .smc_jtag_axi_resp_t       (smc_pkg::smc_jtag_56_64_2_12_axi_resp_t),
    .smc_otp_axil_req_t        (smc_pkg::smc_axil_32_32_req_t),
    .smc_otp_axil_resp_t       (smc_pkg::smc_axil_32_32_resp_t),
    .sep_otp_axil_req_t        (smc_pkg::smc_axil_32_32_req_t),
    .sep_otp_axil_resp_t       (smc_pkg::smc_axil_32_32_resp_t),
    .xtrig_axil_req_t          (smc_pkg::smc_axil_32_32_req_t),
    .xtrig_axil_resp_t         (smc_pkg::smc_axil_32_32_resp_t)
  ) u_dtp (
    .clk_i                           (clk_smu_i),
    .rst_n_i                         (rst_primary_smc_clk_ni),
    .pwr_on_rst_ni                   (powergood_stable_i),
    .dbg_disable_i                   (sep_dbg_disable),
    .jtag_ptap_client_tap_ctrl_i     (jtag_ptap_client_tap_ctrl_i),
    .jtag_ptap_client_tdi_i          (jtag_ptap_client_tdi_i),
    .jtag_ptap_client_tdo_o          (jtag_ptap_client_tdo_o),
    .jtag_ptap_client_tdo_oen_o      (jtag_ptap_client_tdo_oen_o),
    .jtag_bsr_host_scan_ctrl_o       (jtag_bsr_host_scan_ctrl_o),
    .jtag_bsr_host_scan_in_i         (jtag_bsr_host_scan_in_i),
    .jtag_bsr_host_scan_out_o        (jtag_bsr_host_scan_out_o),
    .jtag_stap_io_host_tap_ctrl_o    (jtag_stap_io_host_tap_ctrl_o),
    .jtag_stap_io_host_tdi_i         (jtag_stap_io_host_tdi_i),
    .jtag_stap_io_host_tdo_o         (jtag_stap_io_host_tdo_o),
    .jtag_stap_io_host_tdo_oen_o     (jtag_stap_io_host_tdo_oen_o),
    .jtag_stap_smc_host_tap_ctrl_o   (jiu_smc_stap_tap_ctrl),
    .jtag_stap_smc_host_tdi_i        (smc_cpu_jtag_tdo_i),
    .jtag_stap_smc_host_tdo_o        (jiu_smc_stap_tdo),
    .jtag_stap_smc_host_tdo_oen_o    (dtp_smc_stap_tdo_oen),
    .jtag_stap_sep_host_tap_ctrl_o   (jiu_sep_stap_tap_ctrl),
    .jtag_stap_sep_host_tdi_i        (sep_stap_tdo),
    .jtag_stap_sep_host_tdo_o        (jiu_sep_stap_tdo),
    .jtag_stap_sep_host_tdo_oen_o    (dtp_sep_stap_tdo_oen),
    .jtag_stap_extra_host_tap_ctrl_o (jtag_stap_extra_host_tap_ctrl_o),
    .jtag_stap_extra_host_tdi_i      (jtag_stap_extra_host_tdi_i),
    .jtag_stap_extra_host_tdo_o      (jtag_stap_extra_host_tdo_o),
    .jtag_stap_extra_host_tdo_oen_o  (jtag_stap_extra_host_tdo_oen_o),
    .jtag_stap_host_scan_ctrl_o      (jtag_stap_host_scan_ctrl_o),
    .jtag_stap_host_scan_in_i        (jtag_stap_host_scan_in_i),
    .jtag_stap_host_scan_out_o       (jtag_stap_host_scan_out_o),
    .jtag_dfd_host_scan_ctrl_o       (jtag_dfd_host_scan_ctrl_o),
    .jtag_dfd_host_scan_in_i         (jtag_dfd_host_scan_in_i),
    .jtag_dfd_host_scan_out_o        (jtag_dfd_host_scan_out_o),
    .jtag_dft_secure_host_scan_ctrl_o (jtag_dft_secure_host_scan_ctrl_o),
    .jtag_dft_secure_host_scan_in_i   (jtag_dft_secure_host_scan_in_i),
    .jtag_dft_secure_host_scan_out_o  (jtag_dft_secure_host_scan_out_o),
    .jtag_dft_host_scan_ctrl_o       (jtag_dft_host_scan_ctrl_o),
    .jtag_dft_host_scan_in_i         (jtag_dft_host_scan_in_i),
    .jtag_dft_host_scan_out_o        (jtag_dft_host_scan_out_o),
    .axi_smc_dbg_req_o              (smc_jtag_axi_req_o),
    .axi_smc_dbg_resp_i             (smc_jtag_axi_resp_i),
    .axil_smc_otp_jtag_req_o        (smc_otp_jtag_axil_req_o),
    .axil_smc_otp_jtag_resp_i       (smc_otp_jtag_axil_resp_i),
    .axil_sep_otp_jtag_req_o        (dtp_axil_sep_otp_jtag_req),
    .axil_sep_otp_jtag_resp_i       (dtp_axil_sep_otp_jtag_resp),
    .stop_clks_o                    (dtp_stop_clks_o),
    .cla_clock_stop_en_o            (jiu_cla_clock_stop_en),
    .jtag_boot_stall_ovrd_o         (jiu_boot_stall_ovrd),
    .jtag_boot_stall_o              (jiu_boot_stall),

    // IC_RESET TDR typed struct slices
    .jtag_ic_reset_smc_o            (jiu_ic_reset_smc),
    .jtag_ic_reset_sep_o            (jiu_ic_reset_sep),
    .jtag_ic_reset_ext_o            (jiu_ic_reset_ext),

    .jtag_ptap_state_o              (jtag_ptap_state_o),
    .jtag_ptap_inst_decoded_o       (jtag_ptap_inst_decoded_o),
    .axil_xtrig_req_i               (smc_dtp_csr_axil_req_i),
    .axil_xtrig_resp_o              (smc_dtp_csr_axil_resp_o),
    .xtrig_ctm_src_req_o            (dtp_xtrig_ctm_src_req),
    .xtrig_ctm_src_ack_i            (dtp_xtrig_ctm_src_ack),
    .xtrig_ctm_dst_req_i            (dtp_xtrig_ctm_dst_req),
    .xtrig_ctm_dst_ack_o            (dtp_xtrig_ctm_dst_ack),
    .xtrig_clk_stop_req_i           (dtp_xtrig_clk_stop_req),
    .xtrig_ctp_req_out_dout_o       (xtrig_ctp_req_out_dout_o),
    .xtrig_ctp_req_out_dout_en_o    (xtrig_ctp_req_out_dout_en_o),
    .xtrig_ctp_req_out_din_i        (xtrig_ctp_req_out_din_i),
    .xtrig_ctp_req_out_din_en_o     (xtrig_ctp_req_out_din_en_o),
    .xtrig_ctp_req_in_dout_o        (xtrig_ctp_req_in_dout_o),
    .xtrig_ctp_req_in_dout_en_o     (xtrig_ctp_req_in_dout_en_o),
    .xtrig_ctp_req_in_din_i         (xtrig_ctp_req_in_din_i),
    .xtrig_ctp_req_in_din_en_o      (xtrig_ctp_req_in_din_en_o),
    .xtrig_ctp_ack_in_dout_o        (xtrig_ctp_ack_in_dout_o),
    .xtrig_ctp_ack_in_dout_en_o     (xtrig_ctp_ack_in_dout_en_o),
    .xtrig_ctp_ack_in_din_i         (xtrig_ctp_ack_in_din_i),
    .xtrig_ctp_ack_in_din_en_o      (xtrig_ctp_ack_in_din_en_o),
    .xtrig_ctp_ack_out_dout_o       (xtrig_ctp_ack_out_dout_o),
    .xtrig_ctp_ack_out_dout_en_o    (xtrig_ctp_ack_out_dout_en_o),
    .xtrig_ctp_ack_out_din_i        (xtrig_ctp_ack_out_din_i),
    .xtrig_ctp_ack_out_din_en_o     (xtrig_ctp_ack_out_din_en_o),

    // External JTAG block
    .jtag_clock_stop_i              (jtag_clock_stop_i),
    .cla_clock_stop_o               (dtp_cla_clock_stop_o),
    .jtag_smc_dmi_tdr_i             (jtag_smc_dmi_tdr_i),
    .jtag_smc_dmi_tdr_o             (jtag_smc_dmi_tdr_o),
    .jtag_smc_otp_dmi_tdr_i         (jtag_smc_otp_dmi_tdr_i),
    .jtag_smc_otp_dmi_tdr_o         (jtag_smc_otp_dmi_tdr_o),
    .jtag_sep_otp_dmi_tdr_i         (jtag_sep_otp_dmi_tdr_i),
    .jtag_sep_otp_dmi_tdr_o         (jtag_sep_otp_dmi_tdr_o),

    // DFT
    .test_en_i                      (test_en_i),
    .scan_rst_ni                    (scan_rst_ni)
  );

  // The SMC and SEP take their JTAG controls from the DTP, or from an external JTAG block.
  if (CFG.JTAG_ENABLE) begin : gen_jtag
    assign smc_stap_tap_ctrl          = jiu_smc_stap_tap_ctrl;
    assign smc_cpu_jtag_tdi_o         = jiu_smc_stap_tdo;
    assign sep_stap_tap_ctrl          = jiu_sep_stap_tap_ctrl;
    assign sep_stap_tdi               = jiu_sep_stap_tdo;
    assign smc_jtag_reset_ctrl_ungated = jiu_ic_reset_smc;
    assign sep_jtag_reset_ctrl_ungated = jiu_ic_reset_sep;
    assign smc_boot_stall_jtag_ovrd_o = jiu_boot_stall_ovrd;
    assign smc_boot_stall_jtag_val_o  = jiu_boot_stall;
    assign smc_cla_clock_stop_en_o    = jiu_cla_clock_stop_en;
    assign jtag_smc_cpu_client_tdo_o  = 1'b0;
    assign jtag_sep_cpu_client_tdo_o  = 1'b0;

    logic unused_ext_jtag;
    assign unused_ext_jtag = ^{jtag_cla_clock_stop_en_i, jtag_boot_stall_ovrd_i,
                               jtag_boot_stall_i, jtag_ic_reset_smc_i, jtag_ic_reset_sep_i,
                               jtag_smc_cpu_client_tap_ctrl_i, jtag_smc_cpu_client_tdi_i,
                               jtag_sep_cpu_client_tap_ctrl_i, jtag_sep_cpu_client_tdi_i};
  end else begin : gen_no_jtag
    assign smc_stap_tap_ctrl          = jtag_smc_cpu_client_tap_ctrl_i;
    assign smc_cpu_jtag_tdi_o         = jtag_smc_cpu_client_tdi_i;
    assign sep_stap_tap_ctrl          = jtag_sep_cpu_client_tap_ctrl_i;
    assign sep_stap_tdi               = jtag_sep_cpu_client_tdi_i;
    assign smc_jtag_reset_ctrl_ungated = jtag_ic_reset_smc_i;
    assign sep_jtag_reset_ctrl_ungated = jtag_ic_reset_sep_i;
    assign smc_boot_stall_jtag_ovrd_o = jtag_boot_stall_ovrd_i;
    assign smc_boot_stall_jtag_val_o  = jtag_boot_stall_i;
    assign smc_cla_clock_stop_en_o    = jtag_cla_clock_stop_en_i;
    assign jtag_smc_cpu_client_tdo_o  = smc_cpu_jtag_tdo_i;
    assign jtag_sep_cpu_client_tdo_o  = sep_stap_tdo;

    logic unused_jiu;
    assign unused_jiu = ^{jiu_smc_stap_tap_ctrl, jiu_smc_stap_tdo, jiu_sep_stap_tap_ctrl,
                          jiu_sep_stap_tdo, jiu_ic_reset_smc, jiu_ic_reset_sep,
                          jiu_boot_stall_ovrd, jiu_boot_stall, jiu_cla_clock_stop_en};
  end

  assign smc_cpu_jtag_tck_o   = smc_stap_tap_ctrl.tck;
  assign smc_cpu_jtag_tms_o   = smc_stap_tap_ctrl.tms;
  assign smc_cpu_jtag_reset_o = ~smc_stap_tap_ctrl.trst_n;

  // sep_lifecycle_ctrl drives each level from an off-scan flop in clk_smu_i that
  // rst_primary_smc_clk_ni resets to disabled, so the levels need no second register here.
  assign sep_dbg_disable_o = sep_dbg_disable;

  // IC_RESET override gate, the same in both builds. While its level is 1 (closed), the gate
  // holds a gated .ovrd bit at 0, so the reset multiplexer selects the functional reset. It
  // does not change .val, the TDR or its capture: a pair in the TDR acts again when the level
  // opens. The SMC fuse, warm and subsystem overrides take stap_smc, each SEP override takes
  // stap_sep, and the external slice takes the levels of CFG.JTAG_IC_RESET_EXT_GATE. The cold
  // and cool overrides have no gate: they assert the primary reset, which closes each level, so
  // a gate would release and apply them again in a loop.
  //
  // Each level comes from an off-scan flop of sep_lifecycle_ctrl on clk_smu_i, which
  // rst_primary_smc_clk_ni sets to closed with no clock edge. The gate adds no flop and no
  // synchronizer: the SMC overrides must act while a debug clock stop holds the PLL clocks.
  // Each gated bit is the AND of one TCK bit and one inverted level, so a change of one input
  // changes it once. A level change at the time of a TDR update, or a primary reset while .val
  // moves, can change the select while .val moves: a runt pulse is then possible on that reset,
  // only while its override is in effect. With CFG.SEP at 0, each level is 0 and the gate is
  // open.
  localparam smc_pkg::jtag_smc_reset_ctrl_ovrd_t IcResetSmcGateMask = '{
      ss_warm_reset_n_ovrd: '1,
      ss_cold_reset_n_ovrd: '1,
      cold_reset_n_ovrd: 1'b0,
      cool_reset_n_ovrd: 1'b0,
      warm_reset_n_ovrd: 1'b1,
      fuse_reset_n_ovrd: 1'b1
  };

  logic                                ic_reset_smc_closed;
  logic                                ic_reset_sep_closed;
  logic                                ic_reset_ext_closed;
  smc_pkg::jtag_smc_reset_ctrl_ovrd_t  ic_reset_smc_off;

  assign ic_reset_smc_closed = sep_dbg_disable.stap_smc;
  assign ic_reset_sep_closed = sep_dbg_disable.stap_sep;
  assign ic_reset_ext_closed = |(sep_dbg_disable & CFG.JTAG_IC_RESET_EXT_GATE);
  assign ic_reset_smc_off    = IcResetSmcGateMask &
                               {$bits(IcResetSmcGateMask){ic_reset_smc_closed}};

  always_comb begin
    smc_jtag_reset_ctrl_o      = smc_jtag_reset_ctrl_ungated;
    smc_jtag_reset_ctrl_o.ovrd = smc_jtag_reset_ctrl_ungated.ovrd & ~ic_reset_smc_off;
    sep_jtag_reset_ctrl        = sep_jtag_reset_ctrl_ungated;
    sep_jtag_reset_ctrl.ovrd   = sep_jtag_reset_ctrl_ungated.ovrd &
                                 ~{$bits(sep_jtag_reset_ctrl.ovrd){ic_reset_sep_closed}};
    jtag_ic_reset_ext_o        = jiu_ic_reset_ext;
    jtag_ic_reset_ext_o.ovrd   = jiu_ic_reset_ext.ovrd &
                                 ~{$bits(jtag_ic_reset_ext_o.ovrd){ic_reset_ext_closed}};
  end

  // Without the DTP TAP, the SEP DMI reaches the SEP core only while stap_sep is open. This
  // adds to the stap_sep gate of the external JTAG block and does not replace it.
  // With CFG.SEP and CFG.JTAG_ENABLE both 0, each level is 0: no lifecycle level gates the
  // external JTAG block.
  assign sep_dmi_core_enable = CFG.JTAG_ENABLE || !sep_dbg_disable.stap_sep;

  // Build warnings for that configuration and for an external IC_RESET slice gate that selects
  // no level that can close (the two OTP bridge levels are always 0), from Verilator and from
  // tools that do not define SYNTHESIS. yosys-slang defines SYNTHESIS and cannot elaborate
  // $warning.
`ifndef SYNTHESIS
  `define SEP_DTP_WRAP_EXT_JTAG_NO_SEP_WARN
`elsif VERILATOR
  `define SEP_DTP_WRAP_EXT_JTAG_NO_SEP_WARN
`endif
`ifdef SEP_DTP_WRAP_EXT_JTAG_NO_SEP_WARN
  if (!CFG.SEP && !CFG.JTAG_ENABLE) begin : gen_ext_jtag_no_sep_warn
    $warning(
        "smu: CFG.SEP and CFG.JTAG_ENABLE are 0; no lifecycle level gates the external JTAG block"
    );
  end
  localparam sep_lifecycle_ctrl_pkg::dbg_disable_t IcResetExtClosableLevels = '{
      smc_otp_jtag2axi: 1'b0,
      sep_otp_jtag2axi: 1'b0,
      default: 1'b1
  };
  if (CFG.JTAG_ENABLE && CFG.JTAG_IC_RESET_ENABLE &&
      ((CFG.JTAG_IC_RESET_EXT_GATE & IcResetExtClosableLevels) == '0))
  begin : gen_ic_reset_ext_no_gate_warn
    $warning(
        "smu: CFG.JTAG_IC_RESET_EXT_GATE selects no level that closes jtag_ic_reset_ext_o.ovrd"
    );
  end
  `undef SEP_DTP_WRAP_EXT_JTAG_NO_SEP_WARN
`endif

  assign sep_wdt_reset_no = ~sep_wdt_timer_rst_req;

  //--------------------------------------------------------------------------
  // External inbound AXI boundary cut
  //--------------------------------------------------------------------------

  axi_cut #(
    .Bypass     (1'b0),
    .aw_chan_t  (smu_axi_xbar_pkg::axi_56_64_aw_chan_t),
    .w_chan_t   (smu_axi_xbar_pkg::axi_56_64_w_chan_t),
    .b_chan_t   (smu_axi_xbar_pkg::axi_56_64_b_chan_t),
    .ar_chan_t  (smu_axi_xbar_pkg::axi_56_64_ar_chan_t),
    .r_chan_t   (smu_axi_xbar_pkg::axi_56_64_r_chan_t),
    .axi_req_t  (smu_axi_xbar_pkg::axi_56_64_req_t),
    .axi_resp_t (smu_axi_xbar_pkg::axi_56_64_resp_t)
  ) u_smu_axi_in_cut (
    .clk_i      (clk_smu_i),
    .rst_ni     (rst_primary_smc_clk_ni),
    .slv_req_i  (smu_axi_in_req_i),
    .slv_resp_o (smu_axi_in_resp_o),
    .mst_req_o  (smu_axi_in_cut_req),
    .mst_resp_i (smu_axi_in_cut_resp)
  );

  //--------------------------------------------------------------------------
  // SEP-dependent logic (if/else based on CFG.SEP)
  //--------------------------------------------------------------------------

  if (CFG.SEP) begin : gen_sep

    // SEP outbound and inbound AXI, and the SEP-to-SMC port
    sep_pkg::sep_system_peripherals_outbound_axi_req_t   sep_smn_outbound_axi_req;
    sep_pkg::sep_system_peripherals_outbound_axi_resp_t  sep_smn_outbound_axi_resp;
    sep_pkg::sep_system_peripherals_internal_axi_req_t   sep_smn_inbound_axi_req;
    sep_pkg::sep_system_peripherals_internal_axi_resp_t  sep_smn_inbound_axi_resp;
    sep_pkg::sep_system_peripherals_internal_axi_req_t   sep_ext_to_smc_axi_req;
    sep_pkg::sep_system_peripherals_internal_axi_resp_t  sep_ext_to_smc_axi_resp;

    // Crossbar target ports (10-bit ID, before ID-width conversion)
    smu_axi_xbar_pkg::axi_out_req_t   xbar_to_sep_req;
    smu_axi_xbar_pkg::axi_out_resp_t  xbar_to_sep_resp;
    smu_axi_xbar_pkg::axi_out_req_t   xbar_to_smc_req;
    smu_axi_xbar_pkg::axi_out_resp_t  xbar_to_smc_resp;

    logic [2*smc_pkg::LcStateWidth-1:0]  sep_lc_state;

    // ==================================================================
    // SEP Instantiation
    // ==================================================================

    sep #(
      .KM_LATCHED_MEM_RDATA  (CFG.SEP_KM_LATCHED_MEM_RDATA),
      .ABR_MASKING_EN         (CFG.SEP_ABR_MASKING_EN),
      .ABR_SRAM_LATENCY       (CFG.SEP_ABR_SRAM_LATENCY),
      .SRAM_READ_FLOP_STAGES     (CFG.SEP_SRAM_READ_FLOP_STAGES),
      .BOOT_ROM_READ_FLOP_STAGES (CFG.SEP_BOOT_ROM_READ_FLOP_STAGES),
      .SEP_SEC_DISABLE_TOKEN  (CFG.SEP_SEC_DISABLE_TOKEN),
      .SEP_SEC_DISABLE_TOKEN_INSECURE_OK (CFG.SEP_SEC_DISABLE_TOKEN_INSECURE_OK),
      .EXT_TRNG_NUM_AXIS      (CFG.EXT_TRNG_NUM_AXIS),
      .EFUSE_SHIM_SIZE        (CFG.SEP_EFUSE_SHIM_SIZE)
    ) u_sep (
      .clk_i                         (clk_smu_i),
      .clk_ref_i                     (clk_ref_i),
      .clk_wdt_i                     (clk_sep_wdt_i),
      .rst_ni                        (rst_primary_smc_clk_ni),
      .dbg_rstb_i                    (powergood_stable_i),
      .wdt_rst_ni                    (rst_wdt_ni),

      .wdt_timer_rst_req_o           (sep_wdt_timer_rst_req),

      .jtag_tck_i                    (sep_stap_tap_ctrl.tck),
      .jtag_tms_i                    (sep_stap_tap_ctrl.tms),
      .jtag_tdi_i                    (sep_stap_tdi),
      .jtag_trst_ni                  (sep_stap_tap_ctrl.trst_n),
      .jtag_tdo_o                    (sep_stap_tdo),
      .jtag_tdoEn_o                  (/* unused */),

      // JTAG SEP Reset Control Overrides
      .jtag_sep_reset_ctrl_i         (sep_jtag_reset_ctrl),

      .axil_sep_otp_jtag_req_i       (dtp_axil_sep_otp_jtag_req),
      .axil_sep_otp_jtag_resp_o      (dtp_axil_sep_otp_jtag_resp),

      // SMC CLA custom actions: [0] MPC debug halt, [1] MPC debug run, [2] MPC reset-run
      // (inverted: default 0 = Normal Mode; CLA action = Debug Mode), [3] CPU halt, [4] CPU run.
      .mpc_debug_halt_req_i          (smc_cla_ext_action_custom_i[0]),
      .mpc_debug_run_req_i           (smc_cla_ext_action_custom_i[1]),
      .mpc_reset_run_req_i           (~smc_cla_ext_action_custom_i[2]),

      .cpu_halt_req_i                (smc_cla_ext_action_custom_i[3]),
      .cpu_run_req_i                 (smc_cla_ext_action_custom_i[4]),

      .test_en_i                     (test_en_i),
      .scan_rst_ni                   (scan_rst_ni),

      .ext_boot_seq_done_i           (ext_boot_seq_done_qual_i),

      // The core DM AXI master reaches the SEP fabric, so the DMI uncore aperture is unused.
      .dmi_core_enable_i             (sep_dmi_core_enable),
      .dmi_uncore_enable_i           (1'b0),
      .dmi_uncore_en_o               (/* unused */),
      .dmi_uncore_wr_en_o            (/* unused */),
      .dmi_uncore_addr_o             (/* unused */),
      .dmi_uncore_wdata_o            (/* unused */),
      .dmi_uncore_rdata_i            (32'h0),
      .dmi_active_o                  (/* unused */),

      .sep_cpu_trace_o               (sep_cpu_trace_o),
      .lockstep_ctrl_i               (sep_lockstep_ctrl_i),
      .lockstep_status_o             (sep_lockstep_status_o),

      .jtag_id_i                     ({CFG.JTAG_IDCODE_SI_REV, CFG.JTAG_IDCODE_PART_NUM, CFG.JTAG_IDCODE_MFR_ID}),

      // No external CLINT; EL2 internal timers drive mip.MTIP / mip.MSIP
      .timer_int_i                   (1'b0),
      .soft_int_i                    (1'b0),
      .extintsrc_req_i               (sep_ext_interrupts_i),

      .sep_cpu_tcm_req_o             (sep_cpu_tcm_req_o),
      .sep_cpu_tcm_rsp_i             (sep_cpu_tcm_rsp_i),

      .sep_sram_req_o                (sep_sram_req_o),
      .sep_sram_rsp_i                (sep_sram_rsp_i),

      .sep_boot_rom_req_o            (sep_boot_rom_req_o),
      .sep_boot_rom_rsp_i            (sep_boot_rom_rsp_i),

      .smn_outbound_axi_req_o        (sep_smn_outbound_axi_req),
      .smn_outbound_axi_resp_i       (sep_smn_outbound_axi_resp),

      .smn_inbound_axi_req_i         (sep_smn_inbound_axi_req),
      .smn_inbound_axi_resp_o        (sep_smn_inbound_axi_resp),

      .sep_ext_to_smc_axi_req_o      (sep_ext_to_smc_axi_req),
      .sep_ext_to_smc_axi_resp_i     (sep_ext_to_smc_axi_resp),

      .sep_crypto_pka_imem_sram_req_o(sep_crypto_pka_imem_sram_req_o),
      .sep_crypto_pka_imem_sram_rsp_i(sep_crypto_pka_imem_sram_rsp_i),

      .sep_crypto_pka_dmem_sram_req_o(sep_crypto_pka_dmem_sram_req_o),
      .sep_crypto_pka_dmem_sram_rsp_i(sep_crypto_pka_dmem_sram_rsp_i),

      .abr_mem_req_o                 (abr_mem_req_o),
      .abr_mem_rsp_i                 (abr_mem_rsp_i),

      // External TRNG loopback + entropy sample clock (closed in smu_wrapper)
      .entropy_rosc_sample_clk_i     (entropy_rosc_sample_clk_i),
      .ext_trng_axil_req_o           (ext_trng_axil_req_o),
      .ext_trng_axil_resp_i          (ext_trng_axil_resp_i),
      .ext_trng_axis_req_i           (ext_trng_axis_req_i),
      .ext_trng_axis_rsp_o           (ext_trng_axis_rsp_o),
      .ext_trng_irq_i                (ext_trng_irq_i),

      .lcc_demote_state_1_o          (lcc_demote_state_1_o),
      .lcc_demote_state_2_o          (lcc_demote_state_2_o),

      .km_rom_mem_req_o              (sep_km_rom_mem_req_o),
      .km_rom_mem_rsp_i              (sep_km_rom_mem_rsp_i),
      .km_sram_mem_req_o             (sep_km_sram_mem_req_o),
      .km_sram_mem_rsp_i             (sep_km_sram_mem_rsp_i),

      .efuse_bank_ctrl_req_o         (sep_efuse_bank_ctrl_req_o),
      .efuse_bank_ctrl_resp_i        (sep_efuse_bank_ctrl_resp_i),

      .efuse_shim_command_req_o      (sep_efuse_shim_command_req_o),
      .efuse_shim_command_resp_i     (sep_efuse_shim_command_resp_i),

      .sep_io_spi_req_o              (sep_io_spi_req),
      .sep_io_spi_rsp_i              (sep_io_spi_rsp),

      .lc_state_o                    (sep_lc_state),
      .feat_ctrl_o                   (feat_ctrl_o),
      .dbg_disable_o                 (sep_dbg_disable),
      .sep_fuse_dft_disable_o        (sep_fuse_dft_disable_o),
      .smc_fuse_dft_disable_o        (smc_fuse_dft_disable_o),
      .security_disable_o            (sep_security_disable_o),
      .secure_tm_o                   (secure_tm_o),

      .smc_mailbox_interrupt_o       (sep_mailbox_interrupts_o),

      .smc_fuse_sense_done_i         (smc_fuse_sense_done_i),
      .sep_fuse_sense_done_o         (sep_fuse_sense_done_o),

      .secure_tm_req_i               (secure_tm_req_i),

      .sep_external_axi_req_o       (sep_external_req_o),
      .sep_external_axi_resp_i      (sep_external_resp_i),

      .smc_global_base_addr_i        (smc_global_base_i),
      .smc_region_size_i             ({24'h0, smc_region_size_i}),

      .sep_global_base_addr_o        (sep_global_base_o),
      .sep_region_size_o             (sep_region_size_o),

      .sep_ras_o                     (sep_ras_o),

      .ext_debug_bus_o               (sep_ext_debug_bus_o)
    );

    // ==================================================================
    // SMU AXI Crossbar
    // ==================================================================

    smu_axi_xbar_pkg::axi_56_64_req_t   sep_out_xbar_req;
    smu_axi_xbar_pkg::axi_56_64_resp_t  sep_out_xbar_resp;
    `AXI_ASSIGN_REQ_STRUCT(sep_out_xbar_req, sep_smn_outbound_axi_req)
    `AXI_ASSIGN_RESP_STRUCT(sep_smn_outbound_axi_resp, sep_out_xbar_resp)

    smu_axi_xbar_pkg::axi_56_64_req_t   smc_out_xbar_req;
    smu_axi_xbar_pkg::axi_56_64_resp_t  smc_out_xbar_resp;
    `AXI_ASSIGN_REQ_STRUCT(smc_out_xbar_req, smc_output_axi_req_i)
    `AXI_ASSIGN_RESP_STRUCT(smc_output_axi_resp_o, smc_out_xbar_resp)

    smu_axi_xbar u_smu_axi_xbar (
      .clk_i                  (clk_smu_i),
      .rst_ni                 (rst_primary_smc_clk_ni),
      // Programmable apertures (CSR-driven; all on clk_smu_i).
      .sep_global_base_addr_i (sep_global_base_o),
      .sep_region_size_i      (sep_region_size_o[31:0]),
      .smc_global_base_addr_i (smc_global_base_i),
      .smc_region_size_i      (smc_region_size_i),
      // Initiator ports
      .sep_out_req_i          (sep_out_xbar_req),
      .sep_out_resp_o         (sep_out_xbar_resp),
      .smc_out_req_i          (smc_out_xbar_req),
      .smc_out_resp_o         (smc_out_xbar_resp),
      .ext_in_req_i           (smu_axi_in_cut_req),
      .ext_in_resp_o          (smu_axi_in_cut_resp),
      // Target ports
      .sep_in_req_o           (xbar_to_sep_req),
      .sep_in_resp_i          (xbar_to_sep_resp),
      .smc_in_req_o           (xbar_to_smc_req),
      .smc_in_resp_i          (xbar_to_smc_resp),
      .ext_out_req_o          (smu_axi_out_req_o),
      .ext_out_resp_i         (smu_axi_out_resp_i)
    );

    // ==================================================================
    // AXI ID Width Converters (xbar 10-bit ID -> 6-bit for SEP/SMC)
    // ==================================================================

    axi_iw_converter #(
      .AxiSlvPortIdWidth      (smu_axi_xbar_pkg::XbarOutputIdW),
      .AxiMstPortIdWidth      (sep_pkg::SEP_56_64_6_12_ID_WIDTH),
      .AxiSlvPortMaxUniqIds   (16),
      .AxiSlvPortMaxTxnsPerId (8),
      .AxiSlvPortMaxTxns      (0),
      .AxiMstPortMaxUniqIds   (0),
      .AxiMstPortMaxTxnsPerId (0),
      .AxiAddrWidth           (56),
      .AxiDataWidth           (64),
      .AxiUserWidth           (12),
      .slv_req_t              (smu_axi_xbar_pkg::axi_out_req_t),
      .slv_resp_t             (smu_axi_xbar_pkg::axi_out_resp_t),
      .mst_req_t              (sep_pkg::sep_56_64_6_12_axi_req_t),
      .mst_resp_t             (sep_pkg::sep_56_64_6_12_axi_resp_t)
    ) u_iw_conv_sep (
      .clk_i      (clk_smu_i),
      .rst_ni     (rst_primary_smc_clk_ni),
      .slv_req_i  (xbar_to_sep_req),
      .slv_resp_o (xbar_to_sep_resp),
      .mst_req_o  (sep_smn_inbound_axi_req),
      .mst_resp_i (sep_smn_inbound_axi_resp)
    );

    axi_iw_converter #(
      .AxiSlvPortIdWidth      (smu_axi_xbar_pkg::XbarOutputIdW),
      .AxiMstPortIdWidth      (smc_pkg::SysInIdWidth),
      .AxiSlvPortMaxUniqIds   (16),
      .AxiSlvPortMaxTxnsPerId (8),
      .AxiSlvPortMaxTxns      (0),
      .AxiMstPortMaxUniqIds   (0),
      .AxiMstPortMaxTxnsPerId (0),
      .AxiAddrWidth           (56),
      .AxiDataWidth           (64),
      .AxiUserWidth           (12),
      .slv_req_t              (smu_axi_xbar_pkg::axi_out_req_t),
      .slv_resp_t             (smu_axi_xbar_pkg::axi_out_resp_t),
      .mst_req_t              (smc_pkg::smc_sys_in_56_64_6_12_axi_req_t),
      .mst_resp_t             (smc_pkg::smc_sys_in_56_64_6_12_axi_resp_t)
    ) u_iw_conv_smc (
      .clk_i      (clk_smu_i),
      .rst_ni     (rst_primary_smc_clk_ni),
      .slv_req_i  (xbar_to_smc_req),
      .slv_resp_o (xbar_to_smc_resp),
      .mst_req_o  (smc_sys_axi_in_req_o),
      .mst_resp_i (smc_sys_axi_in_resp_i)
    );

    // ==================================================================
    // SEP-to-SMC Dedicated Port (cross-package AXI assignment)
    // ==================================================================
    `AXI_ASSIGN_REQ_STRUCT(smc_sep_axi_in_req_o, sep_ext_to_smc_axi_req)
    `AXI_ASSIGN_RESP_STRUCT(sep_ext_to_smc_axi_resp, smc_sep_axi_in_resp_i)

    // ==================================================================
    // Lifecycle driven by SEP
    // ==================================================================
    assign lc_state_o      = sep_lc_state;

    // differential encoding error reported by either the SEP or SMC efuse interface
    assign lc_sigint_err_o = sep_ras_o.lc_sigint_err | smc_lc_sigint_err_i;

    // ==================================================================
    // SEP SPI pads, through the SMC xSPI pad mux
    // ==================================================================
    sep_io_pkg::sep_io_spi_pads_t sep_spi_pads;
    assign sep_spi_pads = sep_io_pkg::ot_spi_pad_map(sep_io_spi_req);

    assign sep_spi_enable_o          = sep_spi_pads.enable;
    assign sep_spi_clk_o             = sep_spi_pads.clk;
    assign sep_spi_txd_o             = sep_spi_pads.txd;
    assign sep_spi_cs_n_o            = sep_spi_pads.cs_n;
    assign sep_spi_cs_oe_n_o         = sep_spi_pads.cs_oe_n;
    assign sep_spi_cs_ie_n_o         = sep_spi_pads.cs_ie_n;
    assign sep_spi_clk_ie_n_o        = sep_spi_pads.clk_ie_n;
    assign sep_spi_clk_oe_n_o        = sep_spi_pads.clk_oe_n;
    assign sep_spi_dqs_ie_n_o        = sep_spi_pads.dqs_ie_n;
    assign sep_spi_dqs_oe_n_o        = sep_spi_pads.dqs_oe_n;
    assign sep_spi_dq_ie_n_o         = sep_spi_pads.dq_ie_n;
    assign sep_spi_dq_oe_n_o         = sep_spi_pads.dq_oe_n;
    assign sep_spi_mem_rebar_oepad_o = sep_spi_pads.mem_rebar_oepad;
    assign sep_spi_mem_rebar_opad_o  = sep_spi_pads.mem_rebar_opad;
    assign sep_spi_mem_rebar_iepad_o = sep_spi_pads.mem_rebar_iepad;

    // SEP SPI response (RX data from SMC to SEP)
    assign sep_io_spi_rsp.sd = sep_spi_rxd_i[3:0];

    logic unused_spi_rxd;
    assign unused_spi_rxd = ^sep_spi_rxd_i[7:4];

  end else begin : gen_no_sep

    // ==================================================================
    // DTP SEP OTP -- AXI-Lite error slave (no SEP to respond)
    // ==================================================================
    prim_axi_lite_err_slv #(
      .AXI_ADDR_WIDTH (32),
      .AXI_DATA_WIDTH (32),
      .axil_req_t     (smc_pkg::smc_axil_32_32_req_t),
      .axil_resp_t    (smc_pkg::smc_axil_32_32_resp_t),
      .RESP           (axi_pkg::RESP_DECERR),
      .RESP_WIDTH     (32),
      .RESP_DATA      (32'hBADCAB1E)
    ) u_sep_otp_axil_err_slv (
      .clk_i       (clk_ref_i),
      .rst_ni      (rst_primary_ref_clk_ni),
      .axil_req_i  (dtp_axil_sep_otp_jtag_req),
      .axil_resp_o (dtp_axil_sep_otp_jtag_resp)
    );

    // DTP SEP STAP: the DTP drives tap_ctrl/tdo but nobody reads; tie the TDI back to 0.
    assign sep_stap_tdo = 1'b0;

    assign sep_security_disable_o = 1'b0;
    assign secure_tm_o            = 1'b0;

    // No lifecycle controller in this configuration, so nothing can authorise the
    // inserted fuse paths; hold them disabled.
    assign sep_fuse_dft_disable_o = 1'b1;
    assign smc_fuse_dft_disable_o = 1'b1;

    // Lifecycle state -- original standalone behavior
    assign lc_state_o        = 8'hf0;
    assign sep_dbg_disable   = '0;
    assign feat_ctrl_o       = '1;

    // differential encoding error reported by either the SEP or SMC efuse interface
    assign lc_sigint_err_o   = sep_ras_o.lc_sigint_err | smc_lc_sigint_err_i;

    assign sep_mailbox_interrupts_o = '0;
    assign sep_wdt_timer_rst_req    = 1'b0;

    // SMC dedicated SEP port tie-off (no incoming transactions from SEP)
    assign smc_sep_axi_in_req_o = '0;

    // ==================================================================
    // Direct SMC-to-external AXI with ID-width adapters
    // (no xbar; external port types must remain stable)
    // ==================================================================

    // Output path: SMC output (8-bit ID) -> external output (10-bit ID)
    axi_iw_converter #(
      .AxiSlvPortIdWidth      (smc_pkg::SysOutIdWidth),          // 8
      .AxiMstPortIdWidth      (smu_axi_xbar_pkg::XbarOutputIdW), // 10
      .AxiSlvPortMaxUniqIds   (16),
      .AxiSlvPortMaxTxnsPerId (8),
      .AxiSlvPortMaxTxns      (0),
      .AxiMstPortMaxUniqIds   (0),
      .AxiMstPortMaxTxnsPerId (0),
      .AxiAddrWidth           (56),
      .AxiDataWidth           (64),
      .AxiUserWidth           (12),
      .slv_req_t              (smc_pkg::smc_sys_out_56_64_8_12_axi_req_t),
      .slv_resp_t             (smc_pkg::smc_sys_out_56_64_8_12_axi_resp_t),
      .mst_req_t              (smu_axi_xbar_pkg::axi_out_req_t),
      .mst_resp_t             (smu_axi_xbar_pkg::axi_out_resp_t)
    ) u_iw_conv_smc_out (
      .clk_i      (clk_smu_i),
      .rst_ni     (rst_primary_smc_clk_ni),
      .slv_req_i  (smc_output_axi_req_i),
      .slv_resp_o (smc_output_axi_resp_o),
      .mst_req_o  (smu_axi_out_req_o),
      .mst_resp_i (smu_axi_out_resp_i)
    );

    // Input path: external input (8-bit ID) -> SMC input (6-bit ID)
    axi_iw_converter #(
      .AxiSlvPortIdWidth      (smu_axi_xbar_pkg::MaxInputIdW),   // 8
      .AxiMstPortIdWidth      (smc_pkg::SysInIdWidth),           // 6
      .AxiSlvPortMaxUniqIds   (16),
      .AxiSlvPortMaxTxnsPerId (8),
      .AxiSlvPortMaxTxns      (0),
      .AxiMstPortMaxUniqIds   (0),
      .AxiMstPortMaxTxnsPerId (0),
      .AxiAddrWidth           (56),
      .AxiDataWidth           (64),
      .AxiUserWidth           (12),
      .slv_req_t              (smu_axi_xbar_pkg::axi_56_64_req_t),
      .slv_resp_t             (smu_axi_xbar_pkg::axi_56_64_resp_t),
      .mst_req_t              (smc_pkg::smc_sys_in_56_64_6_12_axi_req_t),
      .mst_resp_t             (smc_pkg::smc_sys_in_56_64_6_12_axi_resp_t)
    ) u_iw_conv_smc_in (
      .clk_i      (clk_smu_i),
      .rst_ni     (rst_primary_smc_clk_ni),
      .slv_req_i  (smu_axi_in_cut_req),
      .slv_resp_o (smu_axi_in_cut_resp),
      .mst_req_o  (smc_sys_axi_in_req_o),
      .mst_resp_i (smc_sys_axi_in_resp_i)
    );

    // SEP aperture tie-offs (no SEP CSR when CFG.SEP=0)
    assign sep_global_base_o              = '0;
    assign sep_region_size_o              = '0;

    // SEP passthrough port tie-offs
    assign sep_sram_req_o                 = '0;
    assign sep_boot_rom_req_o             = '0;
    assign sep_cpu_tcm_req_o              = '0;
    assign sep_efuse_bank_ctrl_req_o      = '0;
    assign sep_efuse_shim_command_req_o   = '0;
    assign sep_crypto_pka_imem_sram_req_o = '0;
    assign sep_crypto_pka_dmem_sram_req_o = '0;
    assign abr_mem_req_o                  = '0;
    assign ext_trng_axil_req_o            = '0;
    assign ext_trng_axis_rsp_o            = '{default: '0};
    assign sep_km_rom_mem_req_o           = '0;
    assign sep_km_sram_mem_req_o          = '0;
    assign sep_io_spi_req                 = '0;
    assign sep_external_req_o             = '0;
    assign sep_cpu_trace_o                = '0;
    assign sep_lockstep_status_o          = '0;
    assign sep_ras_o                      = '0;
    assign lcc_demote_state_1_o           = '0;
    assign lcc_demote_state_2_o           = '0;
    assign sep_fuse_sense_done_o          = 1'b0;

    // SEP SPI tie-offs (no SEP to drive them)
    assign sep_spi_enable_o          = 1'b0;
    assign sep_spi_clk_o             = 1'b0;
    assign sep_spi_txd_o             = 8'b0;
    assign sep_spi_cs_n_o            = 1'b1;
    assign sep_spi_cs_oe_n_o         = 1'b1;
    assign sep_spi_cs_ie_n_o         = 1'b1;
    assign sep_spi_clk_ie_n_o        = 1'b1;
    assign sep_spi_clk_oe_n_o        = 1'b1;
    assign sep_spi_dqs_ie_n_o        = 1'b1;
    assign sep_spi_dqs_oe_n_o        = 1'b1;
    assign sep_spi_dq_ie_n_o         = 8'hFF;
    assign sep_spi_dq_oe_n_o         = 8'hFF;
    assign sep_spi_mem_rebar_oepad_o = 1'b0;
    assign sep_spi_mem_rebar_opad_o  = 1'b0;
    assign sep_spi_mem_rebar_iepad_o = 1'b0;
    assign sep_io_spi_rsp            = '0;

    assign sep_ext_debug_bus_o = '0;

    logic unused_no_sep;
    assign unused_no_sep = ^{sep_spi_rxd_i, sep_io_spi_req, sep_io_spi_rsp,
                             sep_jtag_reset_ctrl, sep_stap_tap_ctrl, sep_stap_tdi,
                             sep_dmi_core_enable, smc_fuse_sense_done_i, smc_global_base_i,
                             smc_region_size_i, smc_cla_ext_action_custom_i,
                             ext_boot_seq_done_qual_i, rst_wdt_ni};
  end

  //--------------------------------------------------------------------------
  // DTP cross-trigger lanes: the low lanes to the SMC, the rest to the smu ports
  //--------------------------------------------------------------------------

  assign dtp_xtrig_ctm_dst_req[smu_pkg::XtrigSmcIntCtLanes-1:0] = smc_xtrigger_i;

  assign smc_xtrigger_o = dtp_xtrig_ctm_src_req[smu_pkg::XtrigSmcIntCtLanes-1:0];
  assign dtp_xtrig_ctm_src_ack[smu_pkg::XtrigSmcIntCtLanes-1:0] = '0;

  assign dtp_xtrig_clk_stop_req[smu_pkg::XtrigSmcClkStopLanes-1:0] = smc_clocks_stopped_by_cla_i;

  assign xtrig_ctm_src_req_o =
      dtp_xtrig_ctm_src_req[DtpXtrigNumIntCt-1:smu_pkg::XtrigSmcIntCtLanes];

  assign dtp_xtrig_ctm_src_ack[DtpXtrigNumIntCt-1:smu_pkg::XtrigSmcIntCtLanes] =
      xtrig_ctm_src_ack_i;

  assign dtp_xtrig_ctm_dst_req[DtpXtrigNumIntCt-1:smu_pkg::XtrigSmcIntCtLanes] =
      xtrig_ctm_dst_req_i;

  assign xtrig_ctm_dst_ack_o =
      dtp_xtrig_ctm_dst_ack[DtpXtrigNumIntCt-1:smu_pkg::XtrigSmcIntCtLanes];

  assign dtp_xtrig_clk_stop_req[DtpXtrigNumClkStopReq-1:smu_pkg::XtrigSmcClkStopLanes] =
      xtrig_clk_stop_req_i;

  //--------------------------------------------------------------------------
  // Configuration Checks
  //--------------------------------------------------------------------------

  // verilog_format: off
  `OCAH_ASSERT_STATIC(
      XtrigNumIntCt_A,
      CFG.XTRIG_NUM_INT_CT >= 1 && CFG.XTRIG_NUM_INT_CT <= smu_pkg::XtrigIntCtModeWidth,
      "CFG.XTRIG_NUM_INT_CT must be 1 to XtrigIntCtModeWidth")

  `OCAH_ASSERT_STATIC(JtagNumExtraStaps_A, CFG.JTAG_NUM_EXTRA_STAPS <= 15,
                      "CFG.JTAG_NUM_EXTRA_STAPS must be at most 15")

  `OCAH_ASSERT_STATIC(
      JtagBsr_A,
      CFG.JTAG_BSR_ENABLE ||
      !(CFG.JTAG_EXTEST_TRAIN_ENABLE || CFG.JTAG_EXTEST_PULSE_ENABLE || CFG.JTAG_INTEST_ENABLE),
      "CFG.JTAG_EXTEST_TRAIN/EXTEST_PULSE/INTEST_ENABLE need CFG.JTAG_BSR_ENABLE")

  `OCAH_ASSERT_STATIC(ExtTrngNumAxis_A,
                      CFG.EXT_TRNG_NUM_AXIS == sep_crypto_pkg::SepCryptoEdnEndpointCount,
                      "CFG.EXT_TRNG_NUM_AXIS must equal SepCryptoEdnEndpointCount")

  `OCAH_ASSERT_STATIC(
      SepEfuseShimSize_A,
      !CFG.SEP || (CFG.SEP_EFUSE_SHIM_SIZE != 0 &&
                   CFG.SEP_EFUSE_SHIM_SIZE <=
                       sep_top_addrmap_pkg::SEP_TOP_SEP_EXTERNAL_XIP_REGION_BASE_ADDR -
                       sep_top_addrmap_pkg::SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_BASE_ADDR),
      "CFG.SEP_EFUSE_SHIM_SIZE must be non-zero and end below the XIP window")

  `OCAH_ASSERT_STATIC(SepAbrSramLatency_A, !CFG.SEP || CFG.SEP_ABR_SRAM_LATENCY >= 1,
                      "CFG.SEP_ABR_SRAM_LATENCY must be at least 1")
  // verilog_format: on

endmodule
