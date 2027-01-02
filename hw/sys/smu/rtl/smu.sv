// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Integrate SMC, optional SEP, DTP, and SMU fabric services.
//
// Bring up clocks and cold reset, host the primary JTAG/DTP path, route the SMU AXI
// crossbar toward SMN, and expose SMC and SEP memory, eFuse, GPIO, telemetry, reset-unit,
// and debug interfaces to the integrator. When CFG.SEP is 0, SEP apertures and SEP-gated
// ports are tied off, and the SMC connects to the external AXI ports through ID-width
// converters instead of the crossbar. When CFG.JTAG_ENABLE is 0, the DTP holds no TAP: an
// external JTAG block drives the TAP-side jtag_* inputs, smu ignores the JTAG pin inputs, and the
// JTAG pin outputs carry constant values. With CFG.JTAG_ENABLE at 1, smu ignores the TAP-side
// inputs.

`include "ocah_assert.svh"

module smu #(
  parameter int unsigned CFG_IDX = 0,  // Selects the smu_pkg::SmuConfigs preset that CFG
                                       // defaults to, 0 for DefaultCfg, 1 for NoSepCfg, 2 for
                                       // ExtJtagCfg and 3 for ExtJtagNoSepCfg; a CFG set
                                       // directly takes precedence.
                                       // The type is int
                                       // unsigned so that SpyGlass elaborate -param can
                                       // override it; -param cannot set a struct.
  parameter smu_pkg::smu_cfg_t CFG = smu_pkg::SmuConfigs[CFG_IDX],  // SMU configuration; set
                                                                    // directly, it takes
                                                                    // precedence over CFG_IDX.
                                                                    // The smu_cfg_t field
                                                                    // clauses give each
                                                                    // field's meaning and
                                                                    // limits.
  localparam int unsigned SmcSupplementaryPortWords =  // Supplementary shadow port width in words.
      efuse_pkg::supplementary_port_words(CFG.SMC_SUPPLEMENTARY_FUSE.WORDS),

  parameter  type         smc_rom_req_t             = chipyard_4core_mem_pkg::rom_req_t,  // SMC ROM request type (cannot live in a packed struct).
  parameter  type         smc_rom_rsp_t             = chipyard_4core_mem_pkg::rom_rsp_t,  // SMC ROM response type.
  parameter  type         smc_scratch_ram_req_t     = chipyard_4core_mem_pkg::scratch_ram_req_t,  // SMC scratch-RAM request type.
  parameter  type         smc_scratch_ram_rsp_t     = chipyard_4core_mem_pkg::scratch_ram_rsp_t,  // SMC scratch-RAM response type.
  parameter  type         smc_l1_icache_tag_req_t   = chipyard_4core_mem_pkg::l1_icache_tag_req_t,  // SMC L1 I-cache tag request type.
  parameter  type         smc_l1_icache_tag_rsp_t   = chipyard_4core_mem_pkg::l1_icache_tag_rsp_t,  // SMC L1 I-cache tag response type.
  parameter  type         smc_l1_icache_data_req_t  = chipyard_4core_mem_pkg::l1_icache_data_req_t,  // SMC L1 I-cache data request type.
  parameter  type         smc_l1_icache_data_rsp_t  = chipyard_4core_mem_pkg::l1_icache_data_rsp_t,  // SMC L1 I-cache data response type.
  parameter  type         smc_l1_dcache_tag_req_t   = chipyard_4core_mem_pkg::l1_dcache_tag_req_t,  // SMC L1 D-cache tag request type.
  parameter  type         smc_l1_dcache_tag_rsp_t   = chipyard_4core_mem_pkg::l1_dcache_tag_rsp_t,  // SMC L1 D-cache tag response type.
  parameter  type         smc_l1_dcache_data_req_t  = chipyard_4core_mem_pkg::l1_dcache_data_req_t,  // SMC L1 D-cache data request type.
  parameter  type         smc_l1_dcache_data_rsp_t  = chipyard_4core_mem_pkg::l1_dcache_data_rsp_t,  // SMC L1 D-cache data response type.

  localparam int unsigned NumCpuCores         = smc_4core_cpu_pkg::NumCpuCores,  // SMC CPU core count.
  localparam int unsigned NumCpuInterrupts    = smc_4core_cpu_pkg::NumCpuInterrupts,  // Per-core CPU interrupt count.
  localparam int unsigned NumExtInterrupts    = smc_4core_cpu_pkg::NumExtInterrupts,  // External interrupt count into the SMC.

  localparam int unsigned NumSramBanks        = chipyard_4core_mem_pkg::NumSramBanks,  // SMC scratch-RAM bank count.
  localparam int unsigned NumIcacheTagBanks   = chipyard_4core_mem_pkg::NumIcacheTagBanks,  // SMC L1 I-cache tag bank count.
  localparam int unsigned NumIcacheDataBanks  = chipyard_4core_mem_pkg::NumIcacheDataBanks,  // SMC L1 I-cache data bank count.
  localparam int unsigned NumDcacheTagBanks   = chipyard_4core_mem_pkg::NumDcacheTagBanks,  // SMC L1 D-cache tag bank count.
  localparam int unsigned NumDcacheDataBanks  = chipyard_4core_mem_pkg::NumDcacheDataBanks,  // SMC L1 D-cache data bank count.

  parameter type  ic_reset_ext_t = jtag_tap_pkg::jtag_ic_reset_default_t,  // External IC_RESET TDR slice type,
                                                                           // forwarded to the DTP ic_reset_ext_t; a
                                                                           // packed struct with .ovrd and .val halves
                                                                           // of equal width.

  localparam int unsigned  XtrigNumCtp          = CFG.XTRIG_NUM_CTP,    // External cross-trigger port count from CFG,
                                                                        // forwarded to the DTP XTRIG_NUM_CTP.
  localparam int unsigned  XtrigNumIntCt       = CFG.XTRIG_NUM_INT_CT,  // SMU-exposed internal CT lane count from CFG.
  localparam int unsigned  XtrigNumClkStopReq  = CFG.XTRIG_NUM_CLK_STOP_REQ,  // SMU-exposed clock-stop request count from CFG.
  localparam int unsigned  DtpXtrigNumIntCt = smu_pkg::dtp_xtrig_num_int_ct(CFG),  // Internal CT count including SMC-reserved lanes, forwarded to the DTP XTRIG_NUM_INT_CT.
  localparam int unsigned  DtpXtrigNumClkStopReq = smu_pkg::dtp_xtrig_num_clk_stop_req(CFG),  // Clock-stop count including SMC-reserved lanes, forwarded to the DTP XTRIG_NUM_CLK_STOP_REQ.
  localparam int unsigned  JtagNumExtraStapPorts = smu_pkg::jtag_num_extra_stap_ports(CFG),  // Extra STAP port count; at least one for tie-off.
  localparam smu_pkg::dtp_ct_mode_t  DtpXtrigIntCtMode = smu_pkg::dtp_xtrig_int_ct_mode(CFG) // Per-lane CTM mode vector with SMC lanes forced to the default wire-OR configuration; its low DtpXtrigNumIntCt lanes are forwarded to the DTP XTRIG_INT_CT_MODE.
) (
  input  logic  clk_smu_i,                      // SMU clock; clocks the SMC core, the SEP, the DTP
                                                // and the SMU AXI crossbar.
  input  logic  clk_xtrig_i,                    // Cross-trigger clock, forwarded to the DTP. It must
                                                // come from the same source as clk_smu_i; only
                                                // clk_smu_i can stop. Connect it to clk_smu_i when no
                                                // separate clock exists.
  input  logic  clk_ref_i,                      // Reference clock for cold-reset and always-on
                                                // logic; forwarded to the SMC and the SEP.
  input  logic  clk_periph_i,                   // Peripheral clock, forwarded to the SMC.
  input  logic  rst_cold_ni,                    // Cold reset, active-low; the SMC de-glitches and
                                                // extends it.

  output logic  rst_cold_stable_ref_clk_no,     // De-glitched and extended cold reset, active-low,
                                                // synchronized to clk_ref_i.

  input  logic  powergood_i,                    // Chip power-good from the pad, active-high. While
                                                // low it asynchronously resets the SMC powergood
                                                // stretcher and cold-reset de-glitcher; the
                                                // stretched copy is the DTP and SEP debug power-on
                                                // reset.

  input  prim_jtag_pkg::jtag_tap_ctrl_t  jtag_ptap_client_tap_ctrl_i,  // Primary TAP control from the pad.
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

  output logic  dtp_stop_clks_o,                // Registered OR of the DTP DEBUG_CONTROL clock stop
                                                // and the DTP clock-stop request lanes, including
                                                // the SMC CLA lane.

  output jtag_tap_pkg::tap_state_e                      jtag_ptap_state_o,  // Primary TAP FSM state.
  output jtag_inst_reg_pkg::jtag_instruction_decoded_e  jtag_ptap_inst_decoded_o,  // Decoded primary TAP instruction.

  output ic_reset_ext_t  jtag_ic_reset_ext_o,   // External IC_RESET TDR slice toward the
                                                // integrator, a typed packed struct with .ovrd and
                                                // .val halves. Each .ovrd bit is 0 while a level
                                                // of CFG.JTAG_IC_RESET_EXT_GATE is closed.

  input  logic  jtag_clock_stop_i,              // DEBUG_CONTROL clock stop from an external
                                                // JTAG block, TCK domain. Each jtag_* input of
                                                // the external JTAG block is read only when
                                                // CFG.JTAG_ENABLE is 0. Its closed value is 0,
                                                // except the .val half of the two IC_RESET
                                                // slices, which is all ones.
  input  logic  jtag_cla_clock_stop_en_i,         // DEBUG_CONTROL CLA clock-stop enable, TCK
                                                  // domain.
  input  logic  jtag_boot_stall_ovrd_i,         // DEBUG_CONTROL boot-stall override, TCK
                                                // domain.
  input  logic  jtag_boot_stall_i,              // DEBUG_CONTROL boot stall, applied while
                                                // jtag_boot_stall_ovrd_i is high; TCK domain.
  output logic  dtp_cla_clock_stop_o,           // OR of the DTP clock-stop request lanes,
                                                // combinational; synchronize it to TCK. Driven
                                                // for each CFG.JTAG_ENABLE.
  input  smc_pkg::jtag_smc_reset_ctrl_t  jtag_ic_reset_smc_i,       // SMC IC_RESET slice
                                                                    // (.ovrd/.val), TCK
                                                                    // domain. The DTP gates it
                                                                    // as its SMC slice.
  input  sep_pkg::jtag_sep_reset_ctrl_t  jtag_ic_reset_sep_i,       // SEP IC_RESET slice
                                                                    // (.ovrd/.val), TCK
                                                                    // domain; ignored when
                                                                    // CFG.SEP is 0. The DTP
                                                                    // gates it as its SEP slice.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_smc_dmi_tdr_i,       // SMC fabric JTAG2AXI DMI TDR;
                                                                // its tck is a clock root.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_smc_dmi_tdr_o,  // SMC fabric JTAG2AXI DMI capture
                                                           // value; 0 when CFG.JTAG_ENABLE
                                                           // is 1.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_smc_otp_dmi_tdr_i,       // SMC OTP JTAG2AXI DMI TDR;
                                                                    // its tck is a clock root.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_smc_otp_dmi_tdr_o,  // SMC OTP JTAG2AXI DMI capture
                                                               // value, as jtag_smc_dmi_tdr_o.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_sep_otp_dmi_tdr_i,       // SEP OTP JTAG2AXI DMI TDR;
                                                                    // its tck is a clock root.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_sep_otp_dmi_tdr_o,  // SEP OTP JTAG2AXI DMI capture
                                                               // value, as jtag_smc_dmi_tdr_o.
  input  prim_jtag_pkg::jtag_tap_ctrl_t  jtag_smc_cpu_client_tap_ctrl_i,       // SMC CPU debug
                                                                               // TAP control;
                                                                               // its tck is a
                                                                               // clock root.
  input  logic  jtag_smc_cpu_client_tdi_i,         // SMC CPU debug TAP TDI.
  output logic  jtag_smc_cpu_client_tdo_o,         // SMC CPU debug TAP TDO; 0 when
                                                   // CFG.JTAG_ENABLE is 1.
  input  prim_jtag_pkg::jtag_tap_ctrl_t  jtag_sep_cpu_client_tap_ctrl_i,       // SEP CPU debug
                                                                               // TAP control;
                                                                               // its tck is a
                                                                               // clock root.
                                                                               // Ignored when
                                                                               // CFG.SEP is 0.
  input  logic  jtag_sep_cpu_client_tdi_i,         // SEP CPU debug TAP TDI.
  output logic  jtag_sep_cpu_client_tdo_o,         // SEP CPU debug TAP TDO; 0 when
                                                   // CFG.JTAG_ENABLE is 1 or CFG.SEP is 0.
  output sep_lifecycle_ctrl_pkg::dbg_disable_t  sep_dbg_disable_o,  // Per-path debug/test
                                                                    // disables from the SEP
                                                                    // lifecycle controller,
                                                                    // active-high, from its
                                                                    // off-scan flops in
                                                                    // clk_smu_i that reset to
                                                                    // disabled (the two OTP
                                                                    // bridge fields are 0);
                                                                    // all 0 with CFG.SEP at 0.
                                                                    // Driven for each
                                                                    // CFG.JTAG_ENABLE.
  output logic  powergood_stable_o,             // Stretched power good, the power-on reset of
                                                // the JTAG logic. Driven for each
                                                // CFG.JTAG_ENABLE.

  output logic [XtrigNumIntCt-1:0]  xtrig_ctm_src_req_o,     // CTM source requests toward sinks;
                                                             // the SMC-reserved lanes stay inside
                                                             // the SMU.
  input  logic [XtrigNumIntCt-1:0]  xtrig_ctm_src_ack_i,     // CTM source acknowledges from sinks.
  input  logic [XtrigNumIntCt-1:0]  xtrig_ctm_dst_req_i,     // CTM destination requests from
                                                             // sources.
  output logic [XtrigNumIntCt-1:0]  xtrig_ctm_dst_ack_o,     // CTM destination acknowledges toward
                                                             // sources.

  input  logic [XtrigNumClkStopReq-1:0]  xtrig_clk_stop_req_i,      // Per-lane clock-stop requests into the CTN; the
                                                                    // SMC-reserved lane stays inside the SMU.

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

  output logic  rst_primary_ref_clk_no,         // Primary reset, active-low, synchronized to
                                                // clk_ref_i.
  output logic  rst_primary_smc_clk_no,         // Primary reset, active-low, synchronized to
                                                // clk_smu_i; it also resets the DTP, the SEP and
                                                // the SMU AXI crossbar.
  output logic  rst_primary_periph_clk_no,      // Primary reset, active-low, synchronized to
                                                // clk_periph_i.

  input  smu_axi_xbar_pkg::axi_56_64_req_t   smu_axi_in_req_i,  // External AXI request into the
                                                                // SMU. The crossbar routes it to
                                                                // the SEP or SMC aperture and
                                                                // returns a decode error for any
                                                                // other address; when CFG.SEP is 0
                                                                // it goes to the SMC through an
                                                                // ID-width converter.
  output smu_axi_xbar_pkg::axi_56_64_resp_t  smu_axi_in_resp_o,  // External AXI response from the
                                                                 // SMU.
  output smu_axi_xbar_pkg::axi_out_req_t      smu_axi_out_req_o,  // Outbound AXI request toward the
                                                                  // external system, carrying SEP
                                                                  // and SMC requests that match
                                                                  // neither aperture; when CFG.SEP
                                                                  // is 0 it carries every SMC
                                                                  // outbound request.
  input  smu_axi_xbar_pkg::axi_out_resp_t     smu_axi_out_resp_i,  // External system response to
                                                                   // smu_axi_out_req_o.

  output smc_pkg::smc_axil_32_32_req_t  smc_external_req_o,  // SMC AXI-Lite request toward adopter
                                                             // peripherals.
  input  smc_pkg::smc_axil_32_32_resp_t smc_external_resp_i,  // Adopter peripheral AXI-Lite
                                                              // response.

  output smc_pkg::smc_axil_32_32_req_t      smc_efuse_bank_ctrl_req_o,  // SMC eFuse bank-control AXI-Lite request.
  input  smc_pkg::smc_axil_32_32_resp_t     smc_efuse_bank_ctrl_resp_i,  // SMC eFuse bank-control AXI-Lite response.
  output smc_efuse_pkg::fuse_command_req_t    smc_efuse_shim_command_req_o,  // SMC eFuse shim command request.
  input  smc_efuse_pkg::fuse_command_resp_t   smc_efuse_shim_command_resp_i,  // SMC eFuse shim command response.
  output smc_efuse_pkg::efuse_map_t           smc_shadow_regs_o,  // SMC eFuse shadow-register map.
  output logic [SmcSupplementaryPortWords-1:0][smc_efuse_pkg::NumFuseWordWidth-1:0]  // SMC supplementary fuse shadow
                                                                                                                                                                          // registers; one word tied to
                                                                                                                                                                          // zero without a region.
                                              smc_supplementary_shadow_regs_o,

  output logic [smc_pkg::NumGpioWraps-1:0]  lsio_interface_select_o,  // Per-GPIO-wrap LSIO interface select.
  input  logic [smc_pkg::NumGpioWraps-1:0]  pad2core_i,  // GPIO pad-to-core data.
  output logic [smc_pkg::NumGpioWraps-1:0]  core2pad_o,  // GPIO core-to-pad data.
  output logic [smc_pkg::NumGpioWraps-1:0]  pad2core_en_o,  // GPIO pad-to-core input enables.
  output logic [smc_pkg::NumGpioWraps-1:0]  core2pad_en_o,  // GPIO core-to-pad output enables.

  input  logic  rst_cool_n_from_pin_i,          // Cool reset from the package pin, active-low.

  input  logic  clk_telemetry_i,                // ATB telemetry clock.
  input  logic  rst_telemetry_ni,               // ATB telemetry reset, active-low.
  input  telemetry_receiver_pkg::telemetry_data_t [smc_config_pkg::NumTelemetryReceivers-1:0]  telemetry_atdata_i,  // ATB telemetry data from receivers.
  input  telemetry_receiver_pkg::atb_id_t [smc_config_pkg::NumTelemetryReceivers-1:0]  telemetry_atid_i,  // ATB telemetry IDs from receivers.
  output logic [smc_config_pkg::NumTelemetryReceivers-1:0]  telemetry_atready_o,  // ATB ready toward telemetry sources.
  input  logic [smc_config_pkg::NumTelemetryReceivers-1:0]  telemetry_atvalid_i,  // ATB valid from telemetry sources.
  output logic [smc_config_pkg::NumTelemetryReceivers-1:0]  telemetry_afvalid_o,  // ATB flush valid toward telemetry sources.
  input  logic [smc_config_pkg::NumTelemetryReceivers-1:0]  telemetry_afready_i,  // ATB flush ready from telemetry sources.

  output smc_pkg::smc_ras_t  smc_ras_o,        // SMC error, watchdog, AXI hang and lifecycle
                                               // integrity indications for chip-level RAS
                                               // aggregation.
  output sep_pkg::sep_ras_t  sep_ras_o,        // SEP error, watchdog and hang indications for
                                               // chip-level RAS aggregation; zero when CFG.SEP
                                               // is 0.

  output smc_pkg::smc_axi_addr_t                                   smc_global_base_o,  // SMC aperture base from the SMC
                                                                                       // GLOBAL_BASE register for external
                                                                                       // decoders and NoC routing; it also sets
                                                                                       // the SMC aperture of the SMU crossbar.
  output logic [31:0]                                              smc_region_size_o,  // SMC aperture size in bytes from the SMC
                                                                                       // REGION_SIZE register; it also sets the
                                                                                       // SMC aperture of the SMU crossbar.
  output logic [sep_pkg::SEP_SYSTEM_PERIPHERALS_56_ADDR_WIDTH-1:0] sep_global_base_o,  // SEP aperture base from the
                                                                                       // SEP_GLOBAL_BASE_ADDR register for
                                                                                       // external decoders; it also sets the SEP
                                                                                       // aperture of the SMU crossbar. Tied to 0
                                                                                       // when CFG.SEP is 0.
  output logic [sep_pkg::SEP_SYSTEM_PERIPHERALS_56_ADDR_WIDTH-1:0] sep_region_size_o,  // SEP aperture size in bytes from the
                                                                                       // zero-extended SEP_REGION_SIZE register;
                                                                                       // the SMU crossbar uses its low 32 bits.
                                                                                       // Tied to 0 when CFG.SEP is 0.

  input  logic [CFG.NUM_INT_TO_SMC-1:0]  smc_ext_interrupts_i,  // External interrupts into the SMC,
                                                                // zero-extended to the SMC's
                                                                // NumExtInterrupts inputs.

  output logic  smc_fuse_sense_done_o,          // SMC fuse sense complete.
  output logic  smc_fuse_reset_n_delayed_o,     // Fuse-released SMC reset, active-low, delayed by
                                                // 16 SMC clock stages and held low while boot stall
                                                // is asserted. Follows the JTAG fuse-reset
                                                // override, and is scan_rst_ni while test_en_i is
                                                // high.

  output logic  skip_mem_repair_o,              // Skip memory repair during boot.
  input  logic  ext_boot_seq_done_i,            // External boot sequence complete.

  output logic [2*smc_pkg::LcStateWidth-1:0]  lc_state_o,  // Lifecycle state driven by the SEP;
                                                           // fixed at 8'hF0 when CFG.SEP is 0.
  output logic                                  lc_sigint_err_o,  // Lifecycle signal-integrity
                                                                  // error, the OR of the SEP and
                                                                  // SMC eFuse differential-encoding
                                                                  // errors, sep_ras_o.lc_sigint_err
                                                                  // and smc_ras_o.lc_sigint_err.

  input  logic [smc_config_pkg::CpuClusterCount - 1:0]  smc_ndmreset_request_i,  // Per-cluster NDM reset requests.
  output logic [smc_config_pkg::CpuClusterCount - 1:0]  smc_ndmreset_process_o,  // Per-cluster NDM reset in-progress.

  output logic [smc_pkg::NumMailboxes-1:0]  smc_ext_mailbox_interrupts_o,  // Mailbox interrupts toward the SMC.

  input  logic  isolate_sequence_trigger_i,    // Starts the SMC isolation and reset sequence on its rising edge.
  input  logic [31:0]  isolate_req_ack_i,       // Per-subsystem isolate acknowledges.
  output logic [31:0]  isolate_req_o,           // Per-subsystem isolate requests.
  input  logic [31:0]  ss_reset_complete_i,     // Per-subsystem reset-complete status.
  output logic [31:0]  ss_config_o,             // Per-subsystem reset-unit configuration.
  output smc_reset_unit_pkg::reset_ctrl_t ss_reset_ctrl_o[31:0],  // Per-subsystem reset control
                                                                  // structs.
  output logic  sync_irq_o,                     // Synchronized reset-unit interrupt.

  output smc_rom_req_t             smc_rom_intf_req_o,  // SMC ROM hard-macro request.
  input  smc_rom_rsp_t             smc_rom_intf_rsp_i,  // SMC ROM hard-macro response.
  output smc_scratch_ram_req_t     smc_scratch_ram_intf_req_o [NumSramBanks-1:0],  // SMC scratch-RAM bank requests.
  input  smc_scratch_ram_rsp_t     smc_scratch_ram_intf_rsp_i [NumSramBanks-1:0],  // SMC scratch-RAM bank responses.
  output smc_l1_icache_tag_req_t   smc_l1_icache_tag_intf_req_o [NumIcacheTagBanks-1:0],  // SMC L1 I-cache tag bank requests.
  input  smc_l1_icache_tag_rsp_t   smc_l1_icache_tag_intf_rsp_i [NumIcacheTagBanks-1:0],  // SMC L1 I-cache tag bank responses.
  output smc_l1_icache_data_req_t  smc_l1_icache_data_intf_req_o [NumIcacheDataBanks-1:0],  // SMC L1 I-cache data bank requests.
  input  smc_l1_icache_data_rsp_t  smc_l1_icache_data_intf_rsp_i [NumIcacheDataBanks-1:0],  // SMC L1 I-cache data bank responses.
  output smc_l1_dcache_tag_req_t   smc_l1_dcache_tag_intf_req_o [NumDcacheTagBanks-1:0],  // SMC L1 D-cache tag bank requests.
  input  smc_l1_dcache_tag_rsp_t   smc_l1_dcache_tag_intf_rsp_i [NumDcacheTagBanks-1:0],  // SMC L1 D-cache tag bank responses.
  output smc_l1_dcache_data_req_t  smc_l1_dcache_data_intf_req_o [NumDcacheDataBanks-1:0],  // SMC L1 D-cache data bank requests.
  input  smc_l1_dcache_data_rsp_t  smc_l1_dcache_data_intf_rsp_i [NumDcacheDataBanks-1:0],  // SMC L1 D-cache data bank responses.

  input  logic  smc_disable_sram_auto_init_i,   // Disable SMC SRAM automatic initialization.
  output logic  smc_init_mem_done_o,            // SMC memory initialization complete.

  input  logic  chiplet_is_primary_i,           // Chiplet is the OCTS primary for the system timer.
  output logic [63:0]  timer_count_o,           // System timer count toward OCTS consumers.

  input  logic  smc_core_reset_vector_strap_valid_i,  // SMC core boot address select: high takes smc_core_reset_vector_strap_i, low takes 0xC0040000; settles before primary reset releases and holds until it next asserts.
  input  logic [55:0]  smc_core_reset_vector_strap_i,  // SMC core boot address while smc_core_reset_vector_strap_valid_i is high; bit 0 is ignored; held like the valid.

  output trace_mem_pkg::SinkMemPktIn_s [tn_pkg::TRC_RAM_INSTANCES-1:0]  trace_mem_req_o,  // Trace-memory sink requests.
  input  trace_mem_pkg::SinkMemPktOut_s [tn_pkg::TRC_RAM_INSTANCES-1:0]  trace_mem_resp_i,  // Trace-memory sink responses.

  input  logic  test_en_i,                      // Scan test mode enable, active-high; forwarded to
                                                // the DTP, the SMC and the SEP.
  input  logic  scan_rst_ni,                    // DFT scan reset, active-low; the SMC, the SEP and
                                                // the DTP's JTAG2AXI bridges use it in place of
                                                // functional resets while test_en_i is high.

  input  logic mem_repair_done_i,               // Memory repair sequence done.
  input  logic mem_repair_success_i,            // Memory repair sequence succeeded.
  input  logic mem_repair_abort_i,              // Memory repair sequence aborted.
  input  logic mbist_done_i,                    // MBIST sequence done.
  input  logic mbist_pass_i,                    // MBIST sequence passed.
  input  logic mbist_abort_i,                   // MBIST sequence aborted.

  output sep_pkg::sep_sram_req_t     sep_sram_req_o,  // SEP SRAM request toward sep_ip_integration.
  input  sep_pkg::sep_sram_rsp_t     sep_sram_rsp_i,  // SEP SRAM response from sep_ip_integration.
  output sep_pkg::sep_boot_rom_req_t sep_boot_rom_req_o,  // SEP boot-ROM request, with the macro
                                                          // clock, toward sep_ip_integration.
  input  sep_pkg::sep_boot_rom_rsp_t sep_boot_rom_rsp_i,  // SEP boot-ROM read data from
                                                          // sep_ip_integration.
  output sep_pkg::sep_cpu_tcm_req_t  sep_cpu_tcm_req_o,  // SEP CPU TCM request toward
                                                         // sep_ip_integration.
  input  sep_pkg::sep_cpu_tcm_rsp_t  sep_cpu_tcm_rsp_i,  // SEP CPU TCM response from
                                                         // sep_ip_integration.

  output sep_efuse_pkg::efuse_axil_req_t    sep_efuse_bank_ctrl_req_o,  // SEP eFuse bank-control AXI-Lite request.
  input  sep_efuse_pkg::efuse_axil_resp_t   sep_efuse_bank_ctrl_resp_i,  // SEP eFuse bank-control AXI-Lite response.
  output sep_efuse_pkg::fuse_command_req_t  sep_efuse_shim_command_req_o,  // SEP eFuse shim command request.
  input  sep_efuse_pkg::fuse_command_resp_t sep_efuse_shim_command_resp_i,  // SEP eFuse shim command response.

  output sep_crypto_pkg::sep_crypto_pka_imem_sram_req_t  sep_crypto_pka_imem_sram_req_o,  // SEP crypto PKA instruction-memory SRAM request.
  input  sep_crypto_pkg::sep_crypto_pka_imem_sram_rsp_t  sep_crypto_pka_imem_sram_rsp_i,  // SEP crypto PKA instruction-memory SRAM response.
  output sep_crypto_pkg::sep_crypto_pka_dmem_sram_req_t  sep_crypto_pka_dmem_sram_req_o,  // SEP crypto PKA data-memory SRAM request.
  input  sep_crypto_pkg::sep_crypto_pka_dmem_sram_rsp_t  sep_crypto_pka_dmem_sram_rsp_i,  // SEP crypto PKA data-memory SRAM response.

  output sep_crypto_pkg::abr_mem_req_t                   abr_mem_req_o,  // Adams Bridge external SRAM request; the
                                                                         // technology macros live in
                                                                         // sep_ip_integration.
  input  sep_crypto_pkg::abr_mem_rsp_t                   abr_mem_rsp_i,  // Adams Bridge SRAM read data, CFG.SEP_ABR_SRAM_LATENCY clocks after each re.

  output sep_pkg::sep_32_32_axil_req_t       ext_trng_axil_req_o,  // External TRNG AXI-Lite
                                                                   // request.
  input  sep_pkg::sep_32_32_axil_resp_t      ext_trng_axil_resp_i,  // External TRNG AXI-Lite response.
  input  sep_crypto_pkg::ext_trng_axis_req_t ext_trng_axis_req_i [CFG.EXT_TRNG_NUM_AXIS-1:0],  // External TRNG AXI-stream requests.
  output sep_crypto_pkg::ext_trng_axis_rsp_t ext_trng_axis_rsp_o [CFG.EXT_TRNG_NUM_AXIS-1:0],  // External TRNG AXI-stream responses.
  input  logic                               ext_trng_irq_i,  // External TRNG interrupt.

  input  logic                               entropy_rosc_sample_clk_i,  // Ring-oscillator sample clock for the SEP
                                                                         // entropy source, asynchronous to clk_smu_i.

  output km_intf_pkg::km_rom_mem_req_t   sep_km_rom_mem_req_o,  // SEP Key Manager ROM memory
                                                                // request.
  input  km_intf_pkg::km_rom_mem_rsp_t   sep_km_rom_mem_rsp_i,  // SEP Key Manager ROM memory
                                                                // response.
  output km_intf_pkg::km_sram_mem_req_t  sep_km_sram_mem_req_o,  // SEP Key Manager SRAM memory
                                                                 // request.
  input  km_intf_pkg::km_sram_mem_rsp_t  sep_km_sram_mem_rsp_i,  // SEP Key Manager SRAM memory
                                                                 // response.

  output sep_pkg::sep_32_64_6_12_axi_req_t   sep_external_req_o,  // SEP external AXI request.
  input  sep_pkg::sep_32_64_6_12_axi_resp_t  sep_external_resp_i,  // SEP external AXI response.

  output sep_pkg::sep_cpu_trace_t  sep_cpu_trace_o,  // SEP CPU trace bundle.
  input  sep_pkg::sep_lockstep_ctrl_t   sep_lockstep_ctrl_i,  // SEP lockstep control.
  output sep_pkg::sep_lockstep_status_t sep_lockstep_status_o,  // SEP CPU lockstep
                                                                // corruption-detected status; zero
                                                                // when CFG.SEP is 0 or the core is
                                                                // built without lockstep.

  input  wire logic [sep_pkg::NUM_EXTERNAL_IRQS-1:0]   sep_ext_interrupts_i,  // External interrupts into the SEP.

  output sep_efuse_pkg::sep_efuse_map_lc_disable_reg_t feat_ctrl_o,  // SEP lifecycle feature-control
                                                                     // vector, 1 = enabled; its
                                                                     // reserved bits gate adopter
                                                                     // features. From a flop on
                                                                     // the SEP clock that resets
                                                                     // to all zeros. All ones when
                                                                     // CFG.SEP is 0.
  output logic [1:0]  lcc_demote_state_1_o,     // Lifecycle demote state 1.
  output logic [1:0]  lcc_demote_state_2_o,     // Lifecycle demote state 2.
  output logic secure_tm_o,                     // Secure test-mode indication from the SEP; low
                                                // when CFG.SEP is 0.

  output logic sep_fuse_dft_disable_o,          // Gate for DFT-inserted SEP OTP access paths,
                                                // active-high, from a flop on the SEP clock that
                                                // resets to 1, and held high when CFG.SEP is 0.
                                                // Unconnected in the functional design; DFT
                                                // insertion connects it.
  output logic smc_fuse_dft_disable_o,          // Gate for DFT-inserted SMC OTP access paths,
                                                // active-high, from a flop on the SEP clock that
                                                // resets to 1, and held high when CFG.SEP is 0.
                                                // Unconnected in the functional design; DFT
                                                // insertion connects it.

  output logic  sep_fuse_sense_done_o,          // SEP fuse sense complete.

  input  logic  clk_sep_wdt_i,                  // SEP watchdog timer clock.

  input  logic                  secure_tm_req_i,  // SEP secure test-mode request strap.

  input  i3c_pkg::dat_mem_src_t  [smc_config_pkg::NumI3c-1:0]   i3c_dat_mem_src_i,  // I3C DAT memory source interfaces.
  output i3c_pkg::dat_mem_sink_t [smc_config_pkg::NumI3c-1:0]   i3c_dat_mem_sink_o,  // I3C DAT memory sink interfaces.
  input  i3c_pkg::dct_mem_src_t  [smc_config_pkg::NumI3c-1:0]   i3c_dct_mem_src_i,  // I3C DCT memory source interfaces.
  output i3c_pkg::dct_mem_sink_t [smc_config_pkg::NumI3c-1:0]   i3c_dct_mem_sink_o,  // I3C DCT memory sink interfaces.
  input  i3c_pkg::rlt_mem_src_t  [smc_config_pkg::NumI3c-1:0]   i3c_rlt_mem_src_i,  // I3C RLT memory source interfaces.
  output i3c_pkg::rlt_mem_sink_t [smc_config_pkg::NumI3c-1:0]   i3c_rlt_mem_sink_o,  // I3C RLT memory sink interfaces.
  output logic                                                  gated_clk_periph_i3c_o,  // Gated peripheral clock for I3C.

  input  logic [127:0]  ext_debug_bus_i,        // External debug bus; the SMC receives it above the
                                                // 384-bit SEP debug bus, which is zero when CFG.SEP
                                                // is 0. Signals must be 16-bit aligned within it.

  output logic [smc_pkg::NumGpioWraps-1:0]   gpio_interrupt_o,  // GPIO wrap interrupt outputs.
  output logic [smc_config_pkg::NumUart-1:0] uart_interrupt_o,  // UART interrupt outputs.
  output logic [smc_config_pkg::NumI2c-1:0]  i2c_interrupt_o,   // I2C interrupt outputs.
  output logic [smc_config_pkg::NumI3c-1:0]  i3c_interrupt_o    // I3C interrupt outputs.
);

  //--------------------------------------------------------------------------
  // Connections between the SMC and sep_dtp_wrap
  //--------------------------------------------------------------------------

  // Zero-pad smc_ext_interrupts_i to full NumExtInterrupts width for SMC
  logic [NumExtInterrupts-1:0] smc_ext_interrupts_padded;
  assign smc_ext_interrupts_padded = NumExtInterrupts'(smc_ext_interrupts_i);

  logic powergood_stable;
  logic rst_wdt_n;

  smc_pkg::smc_jtag_56_64_2_12_axi_req_t     dtp_axi_smc_dbg_req;
  smc_pkg::smc_jtag_56_64_2_12_axi_resp_t    dtp_axi_smc_dbg_resp;
  smc_pkg::smc_axil_32_32_req_t              dtp_axil_smc_otp_jtag_req;
  smc_pkg::smc_axil_32_32_resp_t             dtp_axil_smc_otp_jtag_resp;
  smc_pkg::smc_axil_32_32_req_t              smc_axil_dtp_csr_req;
  smc_pkg::smc_axil_32_32_resp_t             smc_axil_dtp_csr_resp;
  smc_pkg::smc_sys_out_56_64_8_12_axi_req_t  smc_output_axi_req;
  smc_pkg::smc_sys_out_56_64_8_12_axi_resp_t smc_output_axi_resp;
  smc_pkg::smc_sys_in_56_64_6_12_axi_req_t   smc_sys_axi_in_req;
  smc_pkg::smc_sys_in_56_64_6_12_axi_resp_t  smc_sys_axi_in_resp;
  smc_pkg::smc_sep_in_56_64_6_12_axi_req_t   smc_sep_axi_in_req;
  smc_pkg::smc_sep_in_56_64_6_12_axi_resp_t  smc_sep_axi_in_resp;

  prim_jtag_pkg::jtag_tap_ctrl_t  dtp_smc_stap_tap_ctrl;
  logic  dtp_smc_stap_tdo;
  logic  smc_stap_tdo_to_dtp;
  logic  smc_cpu_jtag_reset;

  smc_pkg::jtag_smc_reset_ctrl_t  jtag_smc_reset_ctrl;
  logic  boot_stall_jtag_ovrd;
  logic  boot_stall_jtag_val;
  /* verilator lint_off UNUSEDSIGNAL */
  logic  boot_stall_combined;
  /* verilator lint_on UNUSEDSIGNAL */
  logic  dtp_cla_clock_stop_en;
  logic  tdr_dbg_ctrl_clocks_stopped_by_cla;
  smc_pkg::xtrigger_t  smc_xtrigger_ss_o;
  smc_pkg::xtrigger_t  smc_xtrigger_ss_i;
  logic [cla_pkg::CLA_NUMBER_OF_CUSTOM_ACTIONS-1:0]  cla_ext_action_custom;
  logic  ext_boot_seq_done_qual;

  logic [sep_pkg::NumMailboxes-1:0]  sep_mailbox_interrupts;
  logic  sep_wdt_reset_n;
  logic  sep_security_disable;
  logic [383:0]  sep_ext_debug_bus;
  logic [511:0]  ext_debug_bus;

  logic        sep_spi_enable;
  logic        sep_spi_clk;
  logic [7:0]  sep_spi_txd;
  logic        sep_spi_cs_n;
  logic        sep_spi_cs_oe_n;
  logic        sep_spi_cs_ie_n;
  logic        sep_spi_clk_ie_n;
  logic        sep_spi_clk_oe_n;
  logic        sep_spi_dqs_ie_n;
  logic        sep_spi_dqs_oe_n;
  logic [7:0]  sep_spi_dq_ie_n;
  logic [7:0]  sep_spi_dq_oe_n;
  logic [7:0]  sep_spi_rxd;
  logic        sep_spi_mem_rebar_oepad;
  logic        sep_spi_mem_rebar_opad;
  logic        sep_spi_mem_rebar_iepad;
  /* verilator lint_off UNUSEDSIGNAL */
  logic        sep_spi_rxds;
  logic        sep_spi_mem_rebar_ipad;
  /* verilator lint_on UNUSEDSIGNAL */

  assign powergood_stable_o = powergood_stable;

  assign ext_debug_bus = {
        ext_debug_bus_i,
        sep_ext_debug_bus
    };

  //--------------------------------------------------------------------------
  // SMC Instantiation
  //--------------------------------------------------------------------------

  smc #(
    .MAX_TRANS(CFG.MAX_TRANS),
    .rom_req_t(smc_rom_req_t),
    .rom_rsp_t(smc_rom_rsp_t),
    .scratch_ram_req_t(smc_scratch_ram_req_t),
    .scratch_ram_rsp_t(smc_scratch_ram_rsp_t),
    .l1_icache_tag_req_t(smc_l1_icache_tag_req_t),
    .l1_icache_tag_rsp_t(smc_l1_icache_tag_rsp_t),
    .l1_icache_data_req_t(smc_l1_icache_data_req_t),
    .l1_icache_data_rsp_t(smc_l1_icache_data_rsp_t),
    .l1_dcache_tag_req_t(smc_l1_dcache_tag_req_t),
    .l1_dcache_tag_rsp_t(smc_l1_dcache_tag_rsp_t),
    .l1_dcache_data_req_t(smc_l1_dcache_data_req_t),
    .l1_dcache_data_rsp_t(smc_l1_dcache_data_rsp_t),
    .EFUSE_SHIM_SIZE(CFG.SMC_EFUSE_SHIM_SIZE),
    .CHIPLET_TYPE(CFG.SMC_CHIPLET_TYPE),
    .SUPPLEMENTARY_FUSE(CFG.SMC_SUPPLEMENTARY_FUSE),
    .DM_TEST_RST_BYPASS_ENABLE(CFG.SMC_DM_TEST_RST_BYPASS_ENABLE)
  ) u_smc (
    .clk_smc_i                           (clk_smu_i),
    .clk_ref_i                           (clk_ref_i),
    .clk_periph_i                        (clk_periph_i),
    .powergood_i                         (powergood_i),
    .powergood_stable_o                  (powergood_stable),
    .rst_cold_ni                         (rst_cold_ni),
    .rst_cold_stable_ref_clk_no          (rst_cold_stable_ref_clk_no),
    .rst_primary_ref_clk_no              (rst_primary_ref_clk_no),
    .rst_primary_smc_clk_no              (rst_primary_smc_clk_no),
    .rst_primary_periph_clk_no           (rst_primary_periph_clk_no),
    .rst_wdt_smc_clk_no                  (rst_wdt_n),
    .sys_axi_in_req_i                    (smc_sys_axi_in_req),
    .sys_axi_in_resp_o                   (smc_sys_axi_in_resp),
    .jtag_axi_in_req_i                   (dtp_axi_smc_dbg_req),
    .jtag_axi_in_resp_o                  (dtp_axi_smc_dbg_resp),
    .axil_smc_otp_jtag_req_i             (dtp_axil_smc_otp_jtag_req),
    .axil_smc_otp_jtag_resp_o            (dtp_axil_smc_otp_jtag_resp),
    .sep_axi_in_req_i                    (smc_sep_axi_in_req),
    .sep_axi_in_resp_o                   (smc_sep_axi_in_resp),
    .output_axi_req_o                    (smc_output_axi_req),
    .output_axi_resp_i                   (smc_output_axi_resp),
    .axil_dtp_csr_req_o                  (smc_axil_dtp_csr_req),
    .axil_dtp_csr_resp_i                 (smc_axil_dtp_csr_resp),
    .smc_external_req_o                  (smc_external_req_o),
    .smc_external_resp_i                 (smc_external_resp_i),
    .efuse_bank_ctrl_req_o               (smc_efuse_bank_ctrl_req_o),
    .efuse_bank_ctrl_resp_i              (smc_efuse_bank_ctrl_resp_i),
    .efuse_shim_command_req_o            (smc_efuse_shim_command_req_o),
    .efuse_shim_command_resp_i           (smc_efuse_shim_command_resp_i),
    .shadow_regs_o                       (smc_shadow_regs_o),
    .supplementary_shadow_regs_o               (smc_supplementary_shadow_regs_o),
    .lsio_interface_select_o             (lsio_interface_select_o),
    .pad2core_i                          (pad2core_i),
    .core2pad_o                          (core2pad_o),
    .pad2core_en_o                       (pad2core_en_o),
    .core2pad_en_o                       (core2pad_en_o),
    .rst_cool_n_from_pin_i               (rst_cool_n_from_pin_i),
    .spi_enable_i                        (sep_spi_enable),
    .spi_clk_i                           (sep_spi_clk),
    .spi_txd_i                           (sep_spi_txd),
    .spi_cs_n_i                          (sep_spi_cs_n),
    .spi_cs_oe_n_i                       (sep_spi_cs_oe_n),
    .spi_cs_ie_n_i                       (sep_spi_cs_ie_n),
    .spi_clk_ie_n_i                      (sep_spi_clk_ie_n),
    .spi_clk_oe_n_i                      (sep_spi_clk_oe_n),
    .spi_dqs_ie_n_i                      (sep_spi_dqs_ie_n),
    .spi_dqs_oe_n_i                      (sep_spi_dqs_oe_n),
    .spi_dq_ie_n_i                       (sep_spi_dq_ie_n),
    .spi_dq_oe_n_i                       (sep_spi_dq_oe_n),
    .spi_rxd_o                           (sep_spi_rxd),
    .spi_rxds_o                          (sep_spi_rxds),
    .spi_mem_rebar_oepad_i               (sep_spi_mem_rebar_oepad),
    .spi_mem_rebar_opad_i                (sep_spi_mem_rebar_opad),
    .spi_mem_rebar_iepad_i               (sep_spi_mem_rebar_iepad),
    .spi_mem_rebar_ipad_o                (sep_spi_mem_rebar_ipad),
    .clk_telemetry_i                     (clk_telemetry_i),
    .rst_telemetry_ni                    (rst_telemetry_ni),
    .telemetry_atdata_i                  (telemetry_atdata_i),
    .telemetry_atid_i                    (telemetry_atid_i),
    .telemetry_atready_o                 (telemetry_atready_o),
    .telemetry_atvalid_i                 (telemetry_atvalid_i),
    .telemetry_afvalid_o                 (telemetry_afvalid_o),
    .telemetry_afready_i                 (telemetry_afready_i),
    .smc_ras_o                           (smc_ras_o),
    .smc_global_base_o                   (smc_global_base_o),
    .smc_region_size_o                   (smc_region_size_o),
    .smc_ext_interrupts_i                (smc_ext_interrupts_padded),
    .sep_mailbox_interrupts_i            (sep_mailbox_interrupts),
    .sep_wdt_reset_n_i                   (sep_wdt_reset_n),
    .smc_fuse_sense_done_o               (smc_fuse_sense_done_o),
    .smc_fuse_reset_n_delayed_o          (smc_fuse_reset_n_delayed_o),
    .boot_stall_jtag_ovrd_i              (boot_stall_jtag_ovrd),
    .boot_stall_jtag_val_i               (boot_stall_jtag_val),
    .boot_stall_combined_o               (boot_stall_combined),
    .skip_mem_repair_o                   (skip_mem_repair_o),
    .ext_boot_seq_done_i                 (ext_boot_seq_done_i),
    .ext_boot_seq_done_qual_o            (ext_boot_seq_done_qual),
    .sep_security_disable_i              (sep_security_disable),
    .lc_state_i                          (lc_state_o),
    .smc_ndmreset_request_i              (smc_ndmreset_request_i),
    .smc_ndmreset_process_o              (smc_ndmreset_process_o),
    .smc_ext_mailbox_interrupts_o        (smc_ext_mailbox_interrupts_o),
    .isolate_sequence_trigger_i                 (isolate_sequence_trigger_i),
    .isolate_req_ack_i                   (isolate_req_ack_i),
    .isolate_req_o                       (isolate_req_o),
    .ss_reset_complete_i                 (ss_reset_complete_i),
    .ss_config_o                         (ss_config_o),
    .ss_reset_ctrl_o                     (ss_reset_ctrl_o),
    .sync_irq_o                          (sync_irq_o),
    .smc_rom_intf_req_o                  (smc_rom_intf_req_o),
    .smc_rom_intf_rsp_i                  (smc_rom_intf_rsp_i),
    .smc_scratch_ram_intf_req_o          (smc_scratch_ram_intf_req_o),
    .smc_scratch_ram_intf_rsp_i          (smc_scratch_ram_intf_rsp_i),
    .smc_l1_icache_tag_intf_req_o        (smc_l1_icache_tag_intf_req_o),
    .smc_l1_icache_tag_intf_rsp_i        (smc_l1_icache_tag_intf_rsp_i),
    .smc_l1_icache_data_intf_req_o       (smc_l1_icache_data_intf_req_o),
    .smc_l1_icache_data_intf_rsp_i       (smc_l1_icache_data_intf_rsp_i),
    .smc_l1_dcache_tag_intf_req_o        (smc_l1_dcache_tag_intf_req_o),
    .smc_l1_dcache_tag_intf_rsp_i        (smc_l1_dcache_tag_intf_rsp_i),
    .smc_l1_dcache_data_intf_req_o       (smc_l1_dcache_data_intf_req_o),
    .smc_l1_dcache_data_intf_rsp_i       (smc_l1_dcache_data_intf_rsp_i),
    .smc_disable_sram_auto_init_i        (smc_disable_sram_auto_init_i),
    .smc_init_mem_done_o                 (smc_init_mem_done_o),
    .chiplet_is_primary_i                (chiplet_is_primary_i),
    .timer_count_o                       (timer_count_o),
    .smc_core_reset_vector_strap_valid_i (smc_core_reset_vector_strap_valid_i),
    .smc_core_reset_vector_strap_i       (smc_core_reset_vector_strap_i),

    .jtag_reset_ctrl_i                   (jtag_smc_reset_ctrl),

    .cla_ext_action_custom_o             (cla_ext_action_custom),
    .xtrigger_ss_o                       (smc_xtrigger_ss_o),
    .xtrigger_ss_i                       (smc_xtrigger_ss_i),
    .tdr_dbg_ctrl_clock_stop_en_i        (dtp_cla_clock_stop_en),
    .tdr_dbg_ctrl_clocks_stopped_by_cla_o (tdr_dbg_ctrl_clocks_stopped_by_cla),
    .trace_mem_req_o                     (trace_mem_req_o),
    .trace_mem_resp_i                    (trace_mem_resp_i),
    .ext_debug_bus_i                     (ext_debug_bus),
    .test_en_i                           (test_en_i),
    .scan_rst_ni                         (scan_rst_ni),
    .mem_repair_done_i                   (mem_repair_done_i),
    .mem_repair_success_i                (mem_repair_success_i),
    .mem_repair_abort_i                  (mem_repair_abort_i),
    .mbist_done_i                        (mbist_done_i),
    .mbist_pass_i                        (mbist_pass_i),
    .mbist_abort_i                       (mbist_abort_i),

    // CPU debug TAP, from sep_dtp_wrap; same ID fields as the DTP IDCODE
    .smc_cpu_jtag_TCK_i              (dtp_smc_stap_tap_ctrl.tck),
    .smc_cpu_jtag_TMS_i              (dtp_smc_stap_tap_ctrl.tms),
    .smc_cpu_jtag_TDI_i              (dtp_smc_stap_tdo),
    .smc_cpu_jtag_TDO_data_o         (smc_stap_tdo_to_dtp),
    .smc_cpu_jtag_reset_i            (smc_cpu_jtag_reset),
    .smc_cpu_jtag_mfr_id_i           (CFG.JTAG_IDCODE_MFR_ID),
    .smc_cpu_jtag_part_number_i      (CFG.JTAG_IDCODE_PART_NUM),
    .smc_cpu_jtag_version_i          (CFG.JTAG_IDCODE_SI_REV),

    // I3C DAT/DCT memory interfaces
    .i3c_dat_mem_src_i               (i3c_dat_mem_src_i),
    .i3c_dat_mem_sink_o              (i3c_dat_mem_sink_o),
    .i3c_dct_mem_src_i               (i3c_dct_mem_src_i),
    .i3c_dct_mem_sink_o              (i3c_dct_mem_sink_o),
    .gated_clk_periph_i3c_o          (gated_clk_periph_i3c_o),
    .i3c_rlt_mem_src_i               (i3c_rlt_mem_src_i),
    .i3c_rlt_mem_sink_o              (i3c_rlt_mem_sink_o),

    .gpio_interrupt_o                (gpio_interrupt_o),
    .uart_interrupt_o                (uart_interrupt_o),
    .i2c_interrupt_o                 (i2c_interrupt_o),
    .i3c_interrupt_o                 (i3c_interrupt_o)
  );

  //--------------------------------------------------------------------------
  // DTP, SEP, crossbar and AXI adapters
  //--------------------------------------------------------------------------

  sep_dtp_wrap #(
    .CFG            (CFG),
    .ic_reset_ext_t (ic_reset_ext_t)
  ) u_sep_dtp_wrap (
    .clk_smu_i                        (clk_smu_i),
    .clk_xtrig_i                      (clk_xtrig_i),
    .clk_ref_i                        (clk_ref_i),
    .clk_sep_wdt_i                    (clk_sep_wdt_i),
    .entropy_rosc_sample_clk_i        (entropy_rosc_sample_clk_i),
    .rst_primary_smc_clk_ni           (rst_primary_smc_clk_no),
    .rst_primary_ref_clk_ni           (rst_primary_ref_clk_no),
    .rst_wdt_ni                       (rst_wdt_n),
    .powergood_stable_i               (powergood_stable),
    .test_en_i                        (test_en_i),
    .scan_rst_ni                      (scan_rst_ni),
    .jtag_ptap_client_tap_ctrl_i      (jtag_ptap_client_tap_ctrl_i),
    .jtag_ptap_client_tdi_i           (jtag_ptap_client_tdi_i),
    .jtag_ptap_client_tdo_o           (jtag_ptap_client_tdo_o),
    .jtag_ptap_client_tdo_oen_o       (jtag_ptap_client_tdo_oen_o),
    .jtag_bsr_host_scan_ctrl_o        (jtag_bsr_host_scan_ctrl_o),
    .jtag_bsr_host_scan_in_i          (jtag_bsr_host_scan_in_i),
    .jtag_bsr_host_scan_out_o         (jtag_bsr_host_scan_out_o),
    .jtag_stap_io_host_tap_ctrl_o     (jtag_stap_io_host_tap_ctrl_o),
    .jtag_stap_io_host_tdi_i          (jtag_stap_io_host_tdi_i),
    .jtag_stap_io_host_tdo_o          (jtag_stap_io_host_tdo_o),
    .jtag_stap_io_host_tdo_oen_o      (jtag_stap_io_host_tdo_oen_o),
    .jtag_stap_extra_host_tap_ctrl_o  (jtag_stap_extra_host_tap_ctrl_o),
    .jtag_stap_extra_host_tdi_i       (jtag_stap_extra_host_tdi_i),
    .jtag_stap_extra_host_tdo_o       (jtag_stap_extra_host_tdo_o),
    .jtag_stap_extra_host_tdo_oen_o   (jtag_stap_extra_host_tdo_oen_o),
    .jtag_stap_host_scan_ctrl_o       (jtag_stap_host_scan_ctrl_o),
    .jtag_stap_host_scan_in_i         (jtag_stap_host_scan_in_i),
    .jtag_stap_host_scan_out_o        (jtag_stap_host_scan_out_o),
    .jtag_dfd_host_scan_ctrl_o        (jtag_dfd_host_scan_ctrl_o),
    .jtag_dfd_host_scan_in_i          (jtag_dfd_host_scan_in_i),
    .jtag_dfd_host_scan_out_o         (jtag_dfd_host_scan_out_o),
    .jtag_dft_secure_host_scan_ctrl_o (jtag_dft_secure_host_scan_ctrl_o),
    .jtag_dft_secure_host_scan_in_i   (jtag_dft_secure_host_scan_in_i),
    .jtag_dft_secure_host_scan_out_o  (jtag_dft_secure_host_scan_out_o),
    .jtag_dft_host_scan_ctrl_o        (jtag_dft_host_scan_ctrl_o),
    .jtag_dft_host_scan_in_i          (jtag_dft_host_scan_in_i),
    .jtag_dft_host_scan_out_o         (jtag_dft_host_scan_out_o),
    .dtp_stop_clks_o                  (dtp_stop_clks_o),
    .jtag_ptap_state_o                (jtag_ptap_state_o),
    .jtag_ptap_inst_decoded_o         (jtag_ptap_inst_decoded_o),
    .jtag_ic_reset_ext_o              (jtag_ic_reset_ext_o),
    .jtag_clock_stop_i                (jtag_clock_stop_i),
    .jtag_cla_clock_stop_en_i         (jtag_cla_clock_stop_en_i),
    .jtag_boot_stall_ovrd_i           (jtag_boot_stall_ovrd_i),
    .jtag_boot_stall_i                (jtag_boot_stall_i),
    .dtp_cla_clock_stop_o             (dtp_cla_clock_stop_o),
    .jtag_ic_reset_smc_i              (jtag_ic_reset_smc_i),
    .jtag_ic_reset_sep_i              (jtag_ic_reset_sep_i),
    .jtag_smc_dmi_tdr_i               (jtag_smc_dmi_tdr_i),
    .jtag_smc_dmi_tdr_o               (jtag_smc_dmi_tdr_o),
    .jtag_smc_otp_dmi_tdr_i           (jtag_smc_otp_dmi_tdr_i),
    .jtag_smc_otp_dmi_tdr_o           (jtag_smc_otp_dmi_tdr_o),
    .jtag_sep_otp_dmi_tdr_i           (jtag_sep_otp_dmi_tdr_i),
    .jtag_sep_otp_dmi_tdr_o           (jtag_sep_otp_dmi_tdr_o),
    .jtag_smc_cpu_client_tap_ctrl_i   (jtag_smc_cpu_client_tap_ctrl_i),
    .jtag_smc_cpu_client_tdi_i        (jtag_smc_cpu_client_tdi_i),
    .jtag_smc_cpu_client_tdo_o        (jtag_smc_cpu_client_tdo_o),
    .jtag_sep_cpu_client_tap_ctrl_i   (jtag_sep_cpu_client_tap_ctrl_i),
    .jtag_sep_cpu_client_tdi_i        (jtag_sep_cpu_client_tdi_i),
    .jtag_sep_cpu_client_tdo_o        (jtag_sep_cpu_client_tdo_o),
    .sep_dbg_disable_o                (sep_dbg_disable_o),
    .xtrig_ctm_src_req_o              (xtrig_ctm_src_req_o),
    .xtrig_ctm_src_ack_i              (xtrig_ctm_src_ack_i),
    .xtrig_ctm_dst_req_i              (xtrig_ctm_dst_req_i),
    .xtrig_ctm_dst_ack_o              (xtrig_ctm_dst_ack_o),
    .xtrig_clk_stop_req_i             (xtrig_clk_stop_req_i),
    .xtrig_ctp_req_out_dout_o         (xtrig_ctp_req_out_dout_o),
    .xtrig_ctp_req_out_dout_en_o      (xtrig_ctp_req_out_dout_en_o),
    .xtrig_ctp_req_out_din_i          (xtrig_ctp_req_out_din_i),
    .xtrig_ctp_req_out_din_en_o       (xtrig_ctp_req_out_din_en_o),
    .xtrig_ctp_req_in_dout_o          (xtrig_ctp_req_in_dout_o),
    .xtrig_ctp_req_in_dout_en_o       (xtrig_ctp_req_in_dout_en_o),
    .xtrig_ctp_req_in_din_i           (xtrig_ctp_req_in_din_i),
    .xtrig_ctp_req_in_din_en_o        (xtrig_ctp_req_in_din_en_o),
    .xtrig_ctp_ack_in_dout_o          (xtrig_ctp_ack_in_dout_o),
    .xtrig_ctp_ack_in_dout_en_o       (xtrig_ctp_ack_in_dout_en_o),
    .xtrig_ctp_ack_in_din_i           (xtrig_ctp_ack_in_din_i),
    .xtrig_ctp_ack_in_din_en_o        (xtrig_ctp_ack_in_din_en_o),
    .xtrig_ctp_ack_out_dout_o         (xtrig_ctp_ack_out_dout_o),
    .xtrig_ctp_ack_out_dout_en_o      (xtrig_ctp_ack_out_dout_en_o),
    .xtrig_ctp_ack_out_din_i          (xtrig_ctp_ack_out_din_i),
    .xtrig_ctp_ack_out_din_en_o       (xtrig_ctp_ack_out_din_en_o),
    .smu_axi_in_req_i                 (smu_axi_in_req_i),
    .smu_axi_in_resp_o                (smu_axi_in_resp_o),
    .smu_axi_out_req_o                (smu_axi_out_req_o),
    .smu_axi_out_resp_i               (smu_axi_out_resp_i),
    .smc_jtag_axi_req_o               (dtp_axi_smc_dbg_req),
    .smc_jtag_axi_resp_i              (dtp_axi_smc_dbg_resp),
    .smc_otp_jtag_axil_req_o          (dtp_axil_smc_otp_jtag_req),
    .smc_otp_jtag_axil_resp_i         (dtp_axil_smc_otp_jtag_resp),
    .smc_dtp_csr_axil_req_i           (smc_axil_dtp_csr_req),
    .smc_dtp_csr_axil_resp_o          (smc_axil_dtp_csr_resp),
    .smc_output_axi_req_i             (smc_output_axi_req),
    .smc_output_axi_resp_o            (smc_output_axi_resp),
    .smc_sys_axi_in_req_o             (smc_sys_axi_in_req),
    .smc_sys_axi_in_resp_i            (smc_sys_axi_in_resp),
    .smc_sep_axi_in_req_o             (smc_sep_axi_in_req),
    .smc_sep_axi_in_resp_i            (smc_sep_axi_in_resp),
    .smc_stap_tap_ctrl_o              (dtp_smc_stap_tap_ctrl),
    .smc_stap_tdi_o                   (dtp_smc_stap_tdo),
    .smc_stap_tdo_i                   (smc_stap_tdo_to_dtp),
    .smc_cpu_jtag_reset_o             (smc_cpu_jtag_reset),
    .smc_jtag_reset_ctrl_o            (jtag_smc_reset_ctrl),
    .smc_boot_stall_jtag_ovrd_o       (boot_stall_jtag_ovrd),
    .smc_boot_stall_jtag_val_o        (boot_stall_jtag_val),
    .smc_cla_clock_stop_en_o          (dtp_cla_clock_stop_en),
    .smc_clocks_stopped_by_cla_i      (tdr_dbg_ctrl_clocks_stopped_by_cla),
    .smc_xtrigger_i                   (smc_xtrigger_ss_o),
    .smc_xtrigger_o                   (smc_xtrigger_ss_i),
    .smc_cla_ext_action_custom_i      (cla_ext_action_custom),
    .smc_fuse_sense_done_i            (smc_fuse_sense_done_o),
    .smc_global_base_i                (smc_global_base_o),
    .smc_region_size_i                (smc_region_size_o),
    .smc_lc_sigint_err_i              (smc_ras_o.lc_sigint_err),
    .ext_boot_seq_done_qual_i         (ext_boot_seq_done_qual),
    .sep_mailbox_interrupts_o         (sep_mailbox_interrupts),
    .sep_wdt_reset_no                 (sep_wdt_reset_n),
    .sep_security_disable_o           (sep_security_disable),
    .sep_ext_debug_bus_o              (sep_ext_debug_bus),
    .sep_spi_enable_o                 (sep_spi_enable),
    .sep_spi_clk_o                    (sep_spi_clk),
    .sep_spi_txd_o                    (sep_spi_txd),
    .sep_spi_cs_n_o                   (sep_spi_cs_n),
    .sep_spi_cs_oe_n_o                (sep_spi_cs_oe_n),
    .sep_spi_cs_ie_n_o                (sep_spi_cs_ie_n),
    .sep_spi_clk_ie_n_o               (sep_spi_clk_ie_n),
    .sep_spi_clk_oe_n_o               (sep_spi_clk_oe_n),
    .sep_spi_dqs_ie_n_o               (sep_spi_dqs_ie_n),
    .sep_spi_dqs_oe_n_o               (sep_spi_dqs_oe_n),
    .sep_spi_dq_ie_n_o                (sep_spi_dq_ie_n),
    .sep_spi_dq_oe_n_o                (sep_spi_dq_oe_n),
    .sep_spi_mem_rebar_oepad_o        (sep_spi_mem_rebar_oepad),
    .sep_spi_mem_rebar_opad_o         (sep_spi_mem_rebar_opad),
    .sep_spi_mem_rebar_iepad_o        (sep_spi_mem_rebar_iepad),
    .sep_spi_rxd_i                    (sep_spi_rxd),
    .sep_ras_o                        (sep_ras_o),
    .sep_global_base_o                (sep_global_base_o),
    .sep_region_size_o                (sep_region_size_o),
    .lc_state_o                       (lc_state_o),
    .lc_sigint_err_o                  (lc_sigint_err_o),
    .sep_sram_req_o                   (sep_sram_req_o),
    .sep_sram_rsp_i                   (sep_sram_rsp_i),
    .sep_boot_rom_req_o               (sep_boot_rom_req_o),
    .sep_boot_rom_rsp_i               (sep_boot_rom_rsp_i),
    .sep_cpu_tcm_req_o                (sep_cpu_tcm_req_o),
    .sep_cpu_tcm_rsp_i                (sep_cpu_tcm_rsp_i),
    .sep_efuse_bank_ctrl_req_o        (sep_efuse_bank_ctrl_req_o),
    .sep_efuse_bank_ctrl_resp_i       (sep_efuse_bank_ctrl_resp_i),
    .sep_efuse_shim_command_req_o     (sep_efuse_shim_command_req_o),
    .sep_efuse_shim_command_resp_i    (sep_efuse_shim_command_resp_i),
    .sep_crypto_pka_imem_sram_req_o   (sep_crypto_pka_imem_sram_req_o),
    .sep_crypto_pka_imem_sram_rsp_i   (sep_crypto_pka_imem_sram_rsp_i),
    .sep_crypto_pka_dmem_sram_req_o   (sep_crypto_pka_dmem_sram_req_o),
    .sep_crypto_pka_dmem_sram_rsp_i   (sep_crypto_pka_dmem_sram_rsp_i),
    .abr_mem_req_o                    (abr_mem_req_o),
    .abr_mem_rsp_i                    (abr_mem_rsp_i),
    .ext_trng_axil_req_o              (ext_trng_axil_req_o),
    .ext_trng_axil_resp_i             (ext_trng_axil_resp_i),
    .ext_trng_axis_req_i              (ext_trng_axis_req_i),
    .ext_trng_axis_rsp_o              (ext_trng_axis_rsp_o),
    .ext_trng_irq_i                   (ext_trng_irq_i),
    .sep_km_rom_mem_req_o             (sep_km_rom_mem_req_o),
    .sep_km_rom_mem_rsp_i             (sep_km_rom_mem_rsp_i),
    .sep_km_sram_mem_req_o            (sep_km_sram_mem_req_o),
    .sep_km_sram_mem_rsp_i            (sep_km_sram_mem_rsp_i),
    .sep_external_req_o               (sep_external_req_o),
    .sep_external_resp_i              (sep_external_resp_i),
    .sep_cpu_trace_o                  (sep_cpu_trace_o),
    .sep_lockstep_ctrl_i              (sep_lockstep_ctrl_i),
    .sep_lockstep_status_o            (sep_lockstep_status_o),
    .sep_ext_interrupts_i             (sep_ext_interrupts_i),
    .feat_ctrl_o                      (feat_ctrl_o),
    .lcc_demote_state_1_o             (lcc_demote_state_1_o),
    .lcc_demote_state_2_o             (lcc_demote_state_2_o),
    .secure_tm_o                      (secure_tm_o),
    .sep_fuse_dft_disable_o           (sep_fuse_dft_disable_o),
    .smc_fuse_dft_disable_o           (smc_fuse_dft_disable_o),
    .sep_fuse_sense_done_o            (sep_fuse_sense_done_o),
    .secure_tm_req_i                  (secure_tm_req_i)
  );

  //--------------------------------------------------------------------------
  // Configuration Checks
  //--------------------------------------------------------------------------

  // verilog_format: off
  `OCAH_ASSERT_STATIC(CfgIdx_A, CFG_IDX < smu_pkg::NumSmuConfigs,
                      "CFG_IDX must be less than smu_pkg::NumSmuConfigs")

  `OCAH_ASSERT_STATIC(NumIntToSmc_A,
                      CFG.NUM_INT_TO_SMC >= 1 && CFG.NUM_INT_TO_SMC <= NumExtInterrupts,
                      "CFG.NUM_INT_TO_SMC must be 1 to NumExtInterrupts")

  `OCAH_ASSERT_STATIC(
      SmcEfuseShimSize_A,
      CFG.SMC_EFUSE_SHIM_SIZE != 0 &&
      CFG.SMC_EFUSE_SHIM_SIZE < 32'(smc_top_window_pkg::SMC_TOP_SMC_EXTERNAL_WINDOW_SIZE),
      "CFG.SMC_EFUSE_SHIM_SIZE must be non-zero and smaller than the smc_external window")
  // verilog_format: on

endmodule
