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
`include "ocah_registers.svh"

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
                                                // is asserted.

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
                                                                     // features. All ones when
                                                                     // CFG.SEP is 0.
  output logic [1:0]  lcc_demote_state_1_o,     // Lifecycle demote state 1.
  output logic [1:0]  lcc_demote_state_2_o,     // Lifecycle demote state 2.
  output logic secure_tm_o,                     // Secure test-mode indication from the SEP; low
                                                // when CFG.SEP is 0.

  output logic sep_fuse_dft_disable_o,          // Gate for DFT-inserted SEP OTP access paths,
                                                // active-high and held high when CFG.SEP is 0.
                                                // Unconnected in the functional design; DFT
                                                // insertion connects it.
  output logic smc_fuse_dft_disable_o,          // Gate for DFT-inserted SMC OTP access paths,
                                                // active-high and held high when CFG.SEP is 0.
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

  `include "axi/assign.svh"

  //--------------------------------------------------------------------------
  // Internal Signals
  //--------------------------------------------------------------------------

  // Zero-pad smc_ext_interrupts_i to full NumExtInterrupts width for SMC
  logic [NumExtInterrupts-1:0] smc_ext_interrupts_padded;
  assign smc_ext_interrupts_padded = NumExtInterrupts'(smc_ext_interrupts_i);

  logic powergood_stable;

  // DTP-SMC AXI connections
  smc_pkg::smc_jtag_56_64_2_12_axi_req_t  dtp_axi_smc_dbg_req;
  smc_pkg::smc_jtag_56_64_2_12_axi_resp_t dtp_axi_smc_dbg_resp;
  smc_pkg::smc_axil_32_32_req_t  dtp_axil_smc_otp_jtag_req;
  smc_pkg::smc_axil_32_32_resp_t dtp_axil_smc_otp_jtag_resp;
  smc_pkg::smc_axil_32_32_req_t  dtp_axil_sep_otp_jtag_req;
  smc_pkg::smc_axil_32_32_resp_t dtp_axil_sep_otp_jtag_resp;
  smc_pkg::smc_axil_32_32_req_t  smc_axil_dtp_csr_req;
  smc_pkg::smc_axil_32_32_resp_t smc_axil_dtp_csr_resp;

  // DTP-SMC boot stall connections
  logic boot_stall_jtag_ovrd;
  logic boot_stall_jtag_val;
  logic boot_stall_combined; // currently unused but exposed in case DTP or SEP needs visibility of boot stall

  logic ext_boot_seq_done_qual;

  // DTP DEBUG_CONTROL CLA clock-stop enable to SMC TDR path
  logic dtp_cla_clock_stop_en;

  // DTP internal CT: [XtrigSmcIntCtLanes-1:0] for SMC, remainder exposed
  logic [DtpXtrigNumIntCt-1:0]  dtp_xtrig_ctm_src_req;
  logic [DtpXtrigNumIntCt-1:0]  dtp_xtrig_ctm_src_ack;
  logic [DtpXtrigNumIntCt-1:0]  dtp_xtrig_ctm_dst_req;
  logic [DtpXtrigNumIntCt-1:0]  dtp_xtrig_ctm_dst_ack;

  // DTP clock stop: [XtrigSmcClkStopLanes-1:0] for SMC, remainder exposed
  logic [DtpXtrigNumClkStopReq-1:0]  dtp_xtrig_clk_stop_req;

  // SMC cross trigger output
  smc_pkg::xtrigger_t  smc_xtrigger_ss_o;

  // SMC cross trigger input
  smc_pkg::xtrigger_t  smc_xtrigger_ss_i;

  // CLA TDR debug status (SMC -> SMU)
  logic tdr_dbg_ctrl_clocks_stopped_by_cla;

  // DTP-to-SMC JTAG STAP signals (SMC CPU / system JTAG)
  prim_jtag_pkg::jtag_tap_ctrl_t  dtp_smc_stap_tap_ctrl;
  logic  dtp_smc_stap_tdo;
  /* verilator lint_off UNUSEDSIGNAL */
  logic  dtp_smc_stap_tdo_oen;
  /* verilator lint_on UNUSEDSIGNAL */
  logic  smc_stap_tdo_to_dtp;

  // DTP-to-SEP JTAG STAP signals
  prim_jtag_pkg::jtag_tap_ctrl_t  dtp_sep_stap_tap_ctrl;
  logic  dtp_sep_stap_tdo;
  logic  dtp_sep_stap_tdo_oen;
  logic  sep_stap_tdo_to_dtp;

  // JTAG SEP Reset Control Overrides (driven by DTP's SEP slice of the IC_RESET TDR, after the
  // IC_RESET override gate of the DTP).
  sep_pkg::jtag_sep_reset_ctrl_t jtag_sep_reset_ctrl;

  // CLA custom actions map to SEP CPU debug controls
  // cla_ext_action_custom[0] - mpc_debug_halt_req_i
  // cla_ext_action_custom[1] - mpc_debug_run_req_i
  // cla_ext_action_custom[2] - mpc_reset_run_req_i (inverted: action asserted = Debug Mode)
  // cla_ext_action_custom[3] - cpu_halt_req_i
  // cla_ext_action_custom[4] - cpu_run_req_i
  logic [cla_pkg::CLA_NUMBER_OF_CUSTOM_ACTIONS-1:0] cla_ext_action_custom;

  // SEP lifecycle and mailbox signals
  logic [2*smc_pkg::LcStateWidth-1:0]    sep_lc_state;
  sep_lifecycle_ctrl_pkg::dbg_disable_t  sep_dbg_disable;
  logic [sep_pkg::NumMailboxes-1:0]  sep_mailbox_interrupts;

  // SEP DMI core enable
  logic                                  sep_dmi_core_enable;

  // SEP security disable
  logic  sep_security_disable;

  // SEP WDT reset request
  logic  sep_wdt_timer_rst_req;
  logic  rst_wdt_n;

  // SEP SPI (sourced from SEP when CFG.SEP, else tied off)
  sep_io_pkg::sep_io_spi_req_t  sep_io_spi_req;
  sep_io_pkg::sep_io_spi_rsp_t  sep_io_spi_rsp;

  logic                        sep_spi_enable;
  logic                        sep_spi_clk;
  logic [7:0]                  sep_spi_txd;
  logic                        sep_spi_cs_n;
  logic                        sep_spi_cs_oe_n;
  logic                        sep_spi_cs_ie_n;
  logic                        sep_spi_clk_ie_n;
  logic                        sep_spi_clk_oe_n;
  logic                        sep_spi_dqs_ie_n;
  logic                        sep_spi_dqs_oe_n;
  logic [7:0]                  sep_spi_dq_ie_n;
  logic [7:0]                  sep_spi_dq_oe_n;
  logic [7:0]                  sep_spi_rxd;
  logic                        sep_spi_rxds;
  logic                        sep_spi_mem_rebar_oepad;
  logic                        sep_spi_mem_rebar_opad;
  logic                        sep_spi_mem_rebar_iepad;
  logic                        sep_spi_mem_rebar_ipad;

  // =========================================================================
  // SMU AXI Crossbar signals
  // =========================================================================
  // External inbound AXI, after the SMU boundary cut
  smu_axi_xbar_pkg::axi_56_64_req_t   smu_axi_in_cut_req;
  smu_axi_xbar_pkg::axi_56_64_resp_t  smu_axi_in_cut_resp;

  // Boundary isolates: the side of each port isolate that faces the SMU
  smu_axi_xbar_pkg::axi_56_64_req_t   smu_axi_in_isolated_req;
  smu_axi_xbar_pkg::axi_56_64_resp_t  smu_axi_in_isolated_resp;
  smu_axi_xbar_pkg::axi_out_req_t     smu_axi_out_pre_req;
  smu_axi_xbar_pkg::axi_out_resp_t    smu_axi_out_pre_resp;
  smc_pkg::smc_axil_32_32_req_t       smc_external_pre_req;
  smc_pkg::smc_axil_32_32_resp_t      smc_external_pre_resp;
  smc_pkg::smc_axil_32_32_req_t       smc_efuse_bank_ctrl_pre_req;
  smc_pkg::smc_axil_32_32_resp_t      smc_efuse_bank_ctrl_pre_resp;
  sep_efuse_pkg::efuse_axil_req_t     sep_efuse_bank_ctrl_pre_req;
  sep_efuse_pkg::efuse_axil_resp_t    sep_efuse_bank_ctrl_pre_resp;
  sep_pkg::sep_32_32_axil_req_t       ext_trng_axil_pre_req;
  sep_pkg::sep_32_32_axil_resp_t      ext_trng_axil_pre_resp;
  sep_pkg::sep_32_64_6_12_axi_req_t   sep_external_pre_req;
  sep_pkg::sep_32_64_6_12_axi_resp_t  sep_external_pre_resp;
  logic                               smc_isolate_seq_active;
  logic                               smu_ports_isolated_q;

  // SEP outbound AXI (manager into xbar)
  sep_pkg::sep_system_peripherals_outbound_axi_req_t   sep_smn_outbound_axi_req;
  sep_pkg::sep_system_peripherals_outbound_axi_resp_t  sep_smn_outbound_axi_resp;

  // SEP inbound AXI (subordinate from xbar, after IW conversion)
  sep_pkg::sep_system_peripherals_internal_axi_req_t   sep_smn_inbound_axi_req;
  sep_pkg::sep_system_peripherals_internal_axi_resp_t  sep_smn_inbound_axi_resp;

  // SMC output AXI (manager into xbar)
  smc_pkg::smc_sys_out_56_64_8_12_axi_req_t   smc_output_axi_req;
  smc_pkg::smc_sys_out_56_64_8_12_axi_resp_t  smc_output_axi_resp;

  // SMC system input AXI (subordinate from xbar, after IW conversion)
  smc_pkg::smc_sys_in_56_64_6_12_axi_req_t    smc_sys_axi_in_req;
  smc_pkg::smc_sys_in_56_64_6_12_axi_resp_t   smc_sys_axi_in_resp;

  // Xbar master port outputs (10-bit ID, before IW conversion)
  smu_axi_xbar_pkg::axi_out_req_t   xbar_to_sep_req;
  smu_axi_xbar_pkg::axi_out_resp_t  xbar_to_sep_resp;
  smu_axi_xbar_pkg::axi_out_req_t   xbar_to_smc_req;
  smu_axi_xbar_pkg::axi_out_resp_t  xbar_to_smc_resp;

  // SEP-to-SMC dedicated port
  sep_pkg::sep_system_peripherals_internal_axi_req_t   sep_ext_to_smc_axi_req;
  sep_pkg::sep_system_peripherals_internal_axi_resp_t  sep_ext_to_smc_axi_resp;

  // SMC sep_axi_in port (after cross-package assignment)
  smc_pkg::smc_sep_in_56_64_6_12_axi_req_t   smc_sep_axi_in_req;
  smc_pkg::smc_sep_in_56_64_6_12_axi_resp_t  smc_sep_axi_in_resp;

  // External debug bus from SEP to SMC
  logic [383:0] sep_ext_debug_bus;

  // combined debug bus to SMC
  logic [511:0] ext_debug_bus;

  // JTAG SMC Reset Control Overrides (driven by DTP's SMC slice of the IC_RESET TDR, after the
  // IC_RESET override gate of the DTP).
  smc_pkg::jtag_smc_reset_ctrl_t jtag_smc_reset_ctrl;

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
    .JTAG_IC_RESET_SMC_GATE   (smu_pkg::IcResetSmcGate),
    .JTAG_IC_RESET_EXT_GATE   (CFG.JTAG_IC_RESET_EXT_GATE),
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
    .rst_n_i                         (rst_primary_smc_clk_no),
    .pwr_on_rst_ni                   (powergood_stable),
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
    .jtag_stap_smc_host_tap_ctrl_o   (dtp_smc_stap_tap_ctrl),
    .jtag_stap_smc_host_tdi_i        (smc_stap_tdo_to_dtp),
    .jtag_stap_smc_host_tdo_o        (dtp_smc_stap_tdo),
    .jtag_stap_smc_host_tdo_oen_o    (dtp_smc_stap_tdo_oen),
    .jtag_stap_sep_host_tap_ctrl_o   (dtp_sep_stap_tap_ctrl),
    .jtag_stap_sep_host_tdi_i        (sep_stap_tdo_to_dtp),
    .jtag_stap_sep_host_tdo_o        (dtp_sep_stap_tdo),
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
    .axi_smc_dbg_req_o              (dtp_axi_smc_dbg_req),
    .axi_smc_dbg_resp_i             (dtp_axi_smc_dbg_resp),
    .axil_smc_otp_jtag_req_o        (dtp_axil_smc_otp_jtag_req),
    .axil_smc_otp_jtag_resp_i       (dtp_axil_smc_otp_jtag_resp),
    .axil_sep_otp_jtag_req_o        (dtp_axil_sep_otp_jtag_req),
    .axil_sep_otp_jtag_resp_i       (dtp_axil_sep_otp_jtag_resp),
    .stop_clks_o                    (dtp_stop_clks_o),
    .cla_clock_stop_en_o            (dtp_cla_clock_stop_en),
    .jtag_boot_stall_ovrd_o         (boot_stall_jtag_ovrd),
    .jtag_boot_stall_o              (boot_stall_jtag_val),

    // IC_RESET TDR typed struct slices, after the IC_RESET override gate
    .jtag_ic_reset_smc_o            (jtag_smc_reset_ctrl),
    .jtag_ic_reset_sep_o            (jtag_sep_reset_ctrl),
    .jtag_ic_reset_ext_o            (jtag_ic_reset_ext_o),

    .jtag_ptap_state_o              (jtag_ptap_state_o),
    .jtag_ptap_inst_decoded_o       (jtag_ptap_inst_decoded_o),
    .axil_xtrig_req_i               (smc_axil_dtp_csr_req),
    .axil_xtrig_resp_o              (smc_axil_dtp_csr_resp),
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
    .jtag_cla_clock_stop_en_i       (jtag_cla_clock_stop_en_i),
    .jtag_boot_stall_ovrd_i         (jtag_boot_stall_ovrd_i),
    .jtag_boot_stall_i              (jtag_boot_stall_i),
    .jtag_ic_reset_smc_i            (jtag_ic_reset_smc_i),
    .jtag_ic_reset_sep_i            (jtag_ic_reset_sep_i),
    .jtag_smc_cpu_client_tap_ctrl_i (jtag_smc_cpu_client_tap_ctrl_i),
    .jtag_smc_cpu_client_tdi_i      (jtag_smc_cpu_client_tdi_i),
    .jtag_smc_cpu_client_tdo_o      (jtag_smc_cpu_client_tdo_o),
    .jtag_sep_cpu_client_tap_ctrl_i (jtag_sep_cpu_client_tap_ctrl_i),
    .jtag_sep_cpu_client_tdi_i      (jtag_sep_cpu_client_tdi_i),
    .jtag_sep_cpu_client_tdo_o      (jtag_sep_cpu_client_tdo_o),
    .sep_dmi_core_enable_o          (sep_dmi_core_enable),

    // DFT
    .test_en_i                      (test_en_i),
    .scan_rst_ni                    (scan_rst_ni)
  );

  // sep_lifecycle_ctrl drives each level from an off-scan flop in clk_smu_i that
  // rst_primary_smc_clk_no resets to disabled, so the levels need no second register here.
  assign sep_dbg_disable_o  = sep_dbg_disable;
  assign powergood_stable_o = powergood_stable;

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
    .smc_external_req_o                  (smc_external_pre_req),
    .smc_external_resp_i                 (smc_external_pre_resp),
    .efuse_bank_ctrl_req_o               (smc_efuse_bank_ctrl_pre_req),
    .efuse_bank_ctrl_resp_i              (smc_efuse_bank_ctrl_pre_resp),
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
    .sep_wdt_reset_n_i                   (~sep_wdt_timer_rst_req),
    .smc_fuse_sense_done_o               (smc_fuse_sense_done_o),
    .smc_fuse_reset_n_delayed_o          (smc_fuse_reset_n_delayed_o),
    .boot_stall_jtag_ovrd_i              (boot_stall_jtag_ovrd),
    .boot_stall_jtag_val_i               (boot_stall_jtag_val),
    .boot_stall_combined_o               (boot_stall_combined),
    .skip_mem_repair_o                   (skip_mem_repair_o),
    .isolate_seq_active_o                (smc_isolate_seq_active),
    .ext_boot_seq_done_i                 (ext_boot_seq_done_i),
    .ext_boot_seq_done_qual_o            (ext_boot_seq_done_qual),
    .sep_security_disable_i              (sep_security_disable),
    .lc_state_i                          (sep_lc_state),
    .smc_ndmreset_request_i              (smc_ndmreset_request_i),
    .smc_ndmreset_process_o              (smc_ndmreset_process_o),
    .smc_ext_mailbox_interrupts_o        (smc_ext_mailbox_interrupts_o),
    .isolate_sequence_trigger_i                 (isolate_sequence_trigger_i),
    .isolate_req_ack_i                   (isolate_req_ack_i & {32{smu_ports_isolated_q}}),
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

    // CPU Debug interfaces (JTAG) — from DTP SMC debug STAP (same ID fields as DTP IDCODE)
    .smc_cpu_jtag_TCK_i              (dtp_smc_stap_tap_ctrl.tck),
    .smc_cpu_jtag_TMS_i              (dtp_smc_stap_tap_ctrl.tms),
    .smc_cpu_jtag_TDI_i              (dtp_smc_stap_tdo),
    .smc_cpu_jtag_TDO_data_o         (smc_stap_tdo_to_dtp),
    .smc_cpu_jtag_reset_i            (~dtp_smc_stap_tap_ctrl.trst_n),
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
  // Boundary isolates
  //--------------------------------------------------------------------------
  // Each port to adopter logic passes an isolate on the primary reset, outside its first
  // stage. An isolation sequence closes them before its cool reset, smu_axi_in first, because
  // an inbound request can need an outbound port to complete. The sequence's acknowledges are
  // held low until every isolate reports isolated. A reset without the sequence finds them
  // open and drops what is in flight; while the primary reset is held they stay isolated.
  logic       smu_axi_in_isolated;
  logic       smu_axi_in_isolated_q;
  logic       smu_out_isolate;
  logic [5:0] smu_out_isolated;

  `OCAH_FF(smu_axi_in_isolated_q, smu_axi_in_isolated, 1'b1, clk_smu_i, rst_primary_smc_clk_no)

  assign smu_out_isolate = smc_isolate_seq_active && smu_axi_in_isolated_q;

  // Registered: isolated_o is decoded from state flops and can glitch on a state change.
  `OCAH_FF(smu_ports_isolated_q, smu_axi_in_isolated_q && (&smu_out_isolated), 1'b1, clk_smu_i,
           rst_primary_smc_clk_no)

  // ext_in reaches both sep_in and smc_in, each with at least 16 IDs outstanding per
  // channel (SMU TRM, Ordering and Outstanding Requests).
  axi_isolate #(
    .NumPending          (32),
    .TerminateTransaction(1'b0),
    .AtopSupport         (1'b0),
    .AxiAddrWidth        ($bits(smu_axi_xbar_pkg::axi_56_64_addr_t)),
    .AxiDataWidth        ($bits(smu_axi_xbar_pkg::axi_56_64_data_t)),
    .AxiIdWidth          ($bits(smu_axi_xbar_pkg::axi_56_64_id_t)),
    .AxiUserWidth        ($bits(smu_axi_xbar_pkg::axi_56_64_user_t)),
    .axi_req_t           (smu_axi_xbar_pkg::axi_56_64_req_t),
    .axi_resp_t          (smu_axi_xbar_pkg::axi_56_64_resp_t)
  ) u_smu_axi_in_isolate (
    .clk_i     (clk_smu_i),
    .rst_ni    (rst_primary_smc_clk_no),
    .slv_req_i (smu_axi_in_req_i),
    .slv_resp_o(smu_axi_in_resp_o),
    .mst_req_o (smu_axi_in_isolated_req),
    .mst_resp_i(smu_axi_in_isolated_resp),
    .isolate_i (smc_isolate_seq_active),
    .flush_i   (1'b0),
    .isolated_o(smu_axi_in_isolated)
  );

  axi_isolate #(
    .TerminateTransaction(1'b0),
    .AtopSupport         (1'b0),
    .AxiAddrWidth        (smu_axi_xbar_pkg::XbarAddrWidth),
    .AxiDataWidth        (smu_axi_xbar_pkg::XbarDataWidth),
    .AxiIdWidth          (smu_axi_xbar_pkg::XbarOutputIdW),
    .AxiUserWidth        (smu_axi_xbar_pkg::XbarUserWidth),
    .axi_req_t           (smu_axi_xbar_pkg::axi_out_req_t),
    .axi_resp_t          (smu_axi_xbar_pkg::axi_out_resp_t)
  ) u_smu_axi_out_isolate (
    .clk_i     (clk_smu_i),
    .rst_ni    (rst_primary_smc_clk_no),
    .slv_req_i (smu_axi_out_pre_req),
    .slv_resp_o(smu_axi_out_pre_resp),
    .mst_req_o (smu_axi_out_req_o),
    .mst_resp_i(smu_axi_out_resp_i),
    .isolate_i (smu_out_isolate),
    .flush_i   (1'b0),
    .isolated_o(smu_out_isolated[0])
  );

  axi_lite_isolate #(
    .TerminateTransaction(1'b0),
    .AxiAddrWidth        (smc_pkg::SmcLocalAddrWidth),
    .AxiDataWidth        (smc_pkg::AxiLite32DataWidth),
    .axi_lite_req_t      (smc_pkg::smc_axil_32_32_req_t),
    .axi_lite_resp_t     (smc_pkg::smc_axil_32_32_resp_t)
  ) u_smc_external_isolate (
    .clk_i     (clk_smu_i),
    .rst_ni    (rst_primary_smc_clk_no),
    .slv_req_i (smc_external_pre_req),
    .slv_resp_o(smc_external_pre_resp),
    .mst_req_o (smc_external_req_o),
    .mst_resp_i(smc_external_resp_i),
    .isolate_i (smu_out_isolate),
    .isolated_o(smu_out_isolated[1])
  );

  axi_lite_isolate #(
    .TerminateTransaction(1'b0),
    .AxiAddrWidth        (smc_pkg::SmcLocalAddrWidth),
    .AxiDataWidth        (smc_pkg::AxiLite32DataWidth),
    .axi_lite_req_t      (smc_pkg::smc_axil_32_32_req_t),
    .axi_lite_resp_t     (smc_pkg::smc_axil_32_32_resp_t)
  ) u_smc_efuse_bank_ctrl_isolate (
    .clk_i     (clk_smu_i),
    .rst_ni    (rst_primary_smc_clk_no),
    .slv_req_i (smc_efuse_bank_ctrl_pre_req),
    .slv_resp_o(smc_efuse_bank_ctrl_pre_resp),
    .mst_req_o (smc_efuse_bank_ctrl_req_o),
    .mst_resp_i(smc_efuse_bank_ctrl_resp_i),
    .isolate_i (smu_out_isolate),
    .isolated_o(smu_out_isolated[2])
  );

  axi_lite_isolate #(
    .TerminateTransaction(1'b0),
    .AxiAddrWidth        (sep_efuse_pkg::AddrWidth),
    .AxiDataWidth        (sep_efuse_pkg::DataWidth),
    .axi_lite_req_t      (sep_efuse_pkg::efuse_axil_req_t),
    .axi_lite_resp_t     (sep_efuse_pkg::efuse_axil_resp_t)
  ) u_sep_efuse_bank_ctrl_isolate (
    .clk_i     (clk_smu_i),
    .rst_ni    (rst_primary_smc_clk_no),
    .slv_req_i (sep_efuse_bank_ctrl_pre_req),
    .slv_resp_o(sep_efuse_bank_ctrl_pre_resp),
    .mst_req_o (sep_efuse_bank_ctrl_req_o),
    .mst_resp_i(sep_efuse_bank_ctrl_resp_i),
    .isolate_i (smu_out_isolate),
    .isolated_o(smu_out_isolated[3])
  );

  axi_lite_isolate #(
    .TerminateTransaction(1'b0),
    .AxiAddrWidth        ($bits(sep_pkg::sep_32_32_axil_addr_t)),
    .AxiDataWidth        ($bits(sep_pkg::sep_32_32_axil_data_t)),
    .axi_lite_req_t      (sep_pkg::sep_32_32_axil_req_t),
    .axi_lite_resp_t     (sep_pkg::sep_32_32_axil_resp_t)
  ) u_ext_trng_axil_isolate (
    .clk_i     (clk_smu_i),
    .rst_ni    (rst_primary_smc_clk_no),
    .slv_req_i (ext_trng_axil_pre_req),
    .slv_resp_o(ext_trng_axil_pre_resp),
    .mst_req_o (ext_trng_axil_req_o),
    .mst_resp_i(ext_trng_axil_resp_i),
    .isolate_i (smu_out_isolate),
    .isolated_o(smu_out_isolated[4])
  );

  axi_isolate #(
    .TerminateTransaction(1'b0),
    .AtopSupport         (1'b0),
    .AxiAddrWidth        (sep_pkg::SEP_32_64_6_12_ADDR_WIDTH),
    .AxiDataWidth        (sep_pkg::SEP_32_64_6_12_DATA_WIDTH),
    .AxiIdWidth          (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .AxiUserWidth        (sep_pkg::SEP_32_64_6_12_USER_WIDTH),
    .axi_req_t           (sep_pkg::sep_32_64_6_12_axi_req_t),
    .axi_resp_t          (sep_pkg::sep_32_64_6_12_axi_resp_t)
  ) u_sep_external_isolate (
    .clk_i     (clk_smu_i),
    .rst_ni    (rst_primary_smc_clk_no),
    .slv_req_i (sep_external_pre_req),
    .slv_resp_o(sep_external_pre_resp),
    .mst_req_o (sep_external_req_o),
    .mst_resp_i(sep_external_resp_i),
    .isolate_i (smu_out_isolate),
    .flush_i   (1'b0),
    .isolated_o(smu_out_isolated[5])
  );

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
    .rst_ni     (rst_primary_smc_clk_no),
    .slv_req_i  (smu_axi_in_isolated_req),
    .slv_resp_o (smu_axi_in_isolated_resp),
    .mst_req_o  (smu_axi_in_cut_req),
    .mst_resp_i (smu_axi_in_cut_resp)
  );

  //--------------------------------------------------------------------------
  // SEP-dependent logic (if/else based on CFG.SEP)
  //--------------------------------------------------------------------------

  if (CFG.SEP) begin : gen_sep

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
      .rst_ni                        (rst_primary_smc_clk_no),
      .dbg_rstb_i                    (powergood_stable),
      .wdt_rst_ni                    (rst_wdt_n),

      .wdt_timer_rst_req_o           (sep_wdt_timer_rst_req),

      .jtag_tck_i                    (dtp_sep_stap_tap_ctrl.tck),
      .jtag_tms_i                    (dtp_sep_stap_tap_ctrl.tms),
      .jtag_tdi_i                    (dtp_sep_stap_tdo),
      .jtag_trst_ni                  (dtp_sep_stap_tap_ctrl.trst_n),
      .jtag_tdo_o                    (sep_stap_tdo_to_dtp),
      .jtag_tdoEn_o                  (/* unused at smu level */),

      // JTAG SEP Reset Control Overrides
      .jtag_sep_reset_ctrl_i         (jtag_sep_reset_ctrl),

      .axil_sep_otp_jtag_req_i       (dtp_axil_sep_otp_jtag_req),
      .axil_sep_otp_jtag_resp_o      (dtp_axil_sep_otp_jtag_resp),

      .mpc_debug_halt_req_i          (cla_ext_action_custom[0]),
      .mpc_debug_run_req_i           (cla_ext_action_custom[1]),
      .mpc_reset_run_req_i           (~cla_ext_action_custom[2]), // inverted: default 0 = Normal Mode; CLA action = Debug Mode

      .cpu_halt_req_i                (cla_ext_action_custom[3]),
      .cpu_run_req_i                 (cla_ext_action_custom[4]),

      .test_en_i                     (test_en_i),
      .scan_rst_ni                   (scan_rst_ni),

      .ext_boot_seq_done_i           (ext_boot_seq_done_qual),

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
      .ext_trng_axil_req_o           (ext_trng_axil_pre_req),
      .ext_trng_axil_resp_i          (ext_trng_axil_pre_resp),
      .ext_trng_axis_req_i           (ext_trng_axis_req_i),
      .ext_trng_axis_rsp_o           (ext_trng_axis_rsp_o),
      .ext_trng_irq_i                (ext_trng_irq_i),

      .lcc_demote_state_1_o          (lcc_demote_state_1_o),
      .lcc_demote_state_2_o          (lcc_demote_state_2_o),

      .km_rom_mem_req_o              (sep_km_rom_mem_req_o),
      .km_rom_mem_rsp_i              (sep_km_rom_mem_rsp_i),
      .km_sram_mem_req_o             (sep_km_sram_mem_req_o),
      .km_sram_mem_rsp_i             (sep_km_sram_mem_rsp_i),

      .efuse_bank_ctrl_req_o         (sep_efuse_bank_ctrl_pre_req),
      .efuse_bank_ctrl_resp_i        (sep_efuse_bank_ctrl_pre_resp),

      .efuse_shim_command_req_o      (sep_efuse_shim_command_req_o),
      .efuse_shim_command_resp_i     (sep_efuse_shim_command_resp_i),

      .sep_io_spi_req_o              (sep_io_spi_req),
      .sep_io_spi_rsp_i              (sep_io_spi_rsp),

      .lc_state_o                    (sep_lc_state),
      .feat_ctrl_o                   (feat_ctrl_o),
      .dbg_disable_o                 (sep_dbg_disable),
      .sep_fuse_dft_disable_o        (sep_fuse_dft_disable_o),
      .smc_fuse_dft_disable_o        (smc_fuse_dft_disable_o),
      .security_disable_o            (sep_security_disable),
      .secure_tm_o                   (secure_tm_o),

      .smc_mailbox_interrupt_o       (sep_mailbox_interrupts),

      .smc_fuse_sense_done_i         (smc_fuse_sense_done_o),
      .sep_fuse_sense_done_o         (sep_fuse_sense_done_o),

      .secure_tm_req_i               (secure_tm_req_i),

      .sep_external_axi_req_o       (sep_external_pre_req),
      .sep_external_axi_resp_i      (sep_external_pre_resp),

      .smc_global_base_addr_i        (smc_global_base_o),
      .smc_region_size_i             ({24'h0, smc_region_size_o}),

      .sep_global_base_addr_o        (sep_global_base_o),
      .sep_region_size_o             (sep_region_size_o),

      .sep_ras_o                     (sep_ras_o),

      .ext_debug_bus_o               (sep_ext_debug_bus)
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
    `AXI_ASSIGN_REQ_STRUCT(smc_out_xbar_req, smc_output_axi_req)
    `AXI_ASSIGN_RESP_STRUCT(smc_output_axi_resp, smc_out_xbar_resp)

    smu_axi_xbar u_smu_axi_xbar (
      .clk_i                  (clk_smu_i),
      .rst_ni                 (rst_primary_smc_clk_no),
      // Programmable apertures (CSR-driven; all on clk_smu_i).
      .sep_global_base_addr_i (sep_global_base_o),
      .sep_region_size_i      (sep_region_size_o[31:0]),
      .smc_global_base_addr_i (smc_global_base_o),
      .smc_region_size_i      (smc_region_size_o),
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
      .ext_out_req_o          (smu_axi_out_pre_req),
      .ext_out_resp_i         (smu_axi_out_pre_resp)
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
      .rst_ni     (rst_primary_smc_clk_no),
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
      .rst_ni     (rst_primary_smc_clk_no),
      .slv_req_i  (xbar_to_smc_req),
      .slv_resp_o (xbar_to_smc_resp),
      .mst_req_o  (smc_sys_axi_in_req),
      .mst_resp_i (smc_sys_axi_in_resp)
    );

    // ==================================================================
    // SEP-to-SMC Dedicated Port (cross-package AXI assignment)
    // ==================================================================
    `AXI_ASSIGN_REQ_STRUCT(smc_sep_axi_in_req, sep_ext_to_smc_axi_req)
    `AXI_ASSIGN_RESP_STRUCT(sep_ext_to_smc_axi_resp, smc_sep_axi_in_resp)

    // ==================================================================
    // Lifecycle & mailbox driven by SEP
    // ==================================================================
    assign lc_state_o      = sep_lc_state;

    // differential encoding error reported by either the SEP or SMC efuse interface
    assign lc_sigint_err_o = sep_ras_o.lc_sigint_err | smc_ras_o.lc_sigint_err;

    // ==================================================================
    // SEP SPI signal assignments (connect struct to intermediate signals)
    // ==================================================================
    sep_io_pkg::sep_io_spi_pads_t sep_spi_pads;
    assign sep_spi_pads = sep_io_pkg::ot_spi_pad_map(sep_io_spi_req);

    assign sep_spi_enable       = sep_spi_pads.enable;
    assign sep_spi_clk          = sep_spi_pads.clk;
    assign sep_spi_txd          = sep_spi_pads.txd;
    assign sep_spi_cs_n         = sep_spi_pads.cs_n;
    assign sep_spi_cs_oe_n      = sep_spi_pads.cs_oe_n;
    assign sep_spi_cs_ie_n      = sep_spi_pads.cs_ie_n;
    assign sep_spi_clk_ie_n     = sep_spi_pads.clk_ie_n;
    assign sep_spi_clk_oe_n     = sep_spi_pads.clk_oe_n;
    assign sep_spi_dqs_ie_n     = sep_spi_pads.dqs_ie_n;
    assign sep_spi_dqs_oe_n     = sep_spi_pads.dqs_oe_n;
    assign sep_spi_dq_ie_n      = sep_spi_pads.dq_ie_n;
    assign sep_spi_dq_oe_n      = sep_spi_pads.dq_oe_n;
    assign sep_spi_mem_rebar_oepad = sep_spi_pads.mem_rebar_oepad;
    assign sep_spi_mem_rebar_opad  = sep_spi_pads.mem_rebar_opad;
    assign sep_spi_mem_rebar_iepad = sep_spi_pads.mem_rebar_iepad;

    // SEP SPI response (RX data from SMC to SEP)
    assign sep_io_spi_rsp.sd = sep_spi_rxd[3:0];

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
      .rst_ni      (rst_primary_ref_clk_no),
      .axil_req_i  (dtp_axil_sep_otp_jtag_req),
      .axil_resp_o (dtp_axil_sep_otp_jtag_resp)
    );

    // ==================================================================
    // DTP SEP STAP tie-off (DTP drives tap_ctrl/tdo but nobody reads;
    // tie the TDI input back to DTP to 0)
    // ==================================================================
    assign sep_stap_tdo_to_dtp = 1'b0;

    // ==================================================================
    // SEP Security Disable & Secure TM
    // ==================================================================
    assign sep_security_disable = 1'b0;
    assign secure_tm_o = 1'b0;

    // No lifecycle controller in this configuration, so nothing can authorise the
    // inserted fuse paths; hold them disabled.
    assign sep_fuse_dft_disable_o = 1'b1;
    assign smc_fuse_dft_disable_o = 1'b1;

    // ==================================================================
    // Lifecycle state -- original standalone behavior
    // ==================================================================
    assign sep_lc_state      = 8'hf0;
    assign sep_dbg_disable   = '0;
    assign feat_ctrl_o       = '1;
    assign lc_state_o        = sep_lc_state;

    // differential encoding error reported by either the SEP or SMC efuse interface
    assign lc_sigint_err_o   = sep_ras_o.lc_sigint_err | smc_ras_o.lc_sigint_err;

    // ==================================================================
    // SEP mailbox and WDT tie-offs
    // ==================================================================
    assign sep_mailbox_interrupts = '0;
    assign sep_wdt_timer_rst_req  = 1'b0;

    // ==================================================================
    // SMC dedicated SEP port tie-off (no incoming transactions from SEP)
    // ==================================================================
    assign smc_sep_axi_in_req = '0;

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
      .rst_ni     (rst_primary_smc_clk_no),
      .slv_req_i  (smc_output_axi_req),
      .slv_resp_o (smc_output_axi_resp),
      .mst_req_o  (smu_axi_out_pre_req),
      .mst_resp_i (smu_axi_out_pre_resp)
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
      .rst_ni     (rst_primary_smc_clk_no),
      .slv_req_i  (smu_axi_in_cut_req),
      .slv_resp_o (smu_axi_in_cut_resp),
      .mst_req_o  (smc_sys_axi_in_req),
      .mst_resp_i (smc_sys_axi_in_resp)
    );

    // ==================================================================
    // SEP aperture tie-offs (no SEP CSR when CFG.SEP=0)
    // ==================================================================
    assign sep_global_base_o                = '0;
    assign sep_region_size_o                = '0;

    // ==================================================================
    // SEP passthrough port tie-offs
    // ==================================================================
    assign sep_sram_req_o                   = '0;
    assign sep_boot_rom_req_o               = '0;
    assign sep_cpu_tcm_req_o                = '0;
    assign sep_efuse_bank_ctrl_pre_req      = '0;
    assign sep_efuse_shim_command_req_o     = '0;
    assign sep_crypto_pka_imem_sram_req_o   = '0;
    assign sep_crypto_pka_dmem_sram_req_o   = '0;
    assign abr_mem_req_o                    = '0;
    assign ext_trng_axil_pre_req            = '0;
    assign ext_trng_axis_rsp_o              = '{default: '0};
    assign sep_km_rom_mem_req_o             = '0;
    assign sep_km_sram_mem_req_o            = '0;
    assign sep_io_spi_req                   = '0;
    assign sep_external_pre_req             = '0;
    assign sep_cpu_trace_o                  = '0;
    assign sep_lockstep_status_o            = '0;
    assign sep_ras_o                        = '0;
    assign lcc_demote_state_1_o             = '0;
    assign lcc_demote_state_2_o             = '0;
    assign sep_fuse_sense_done_o            = 1'b0;

    // SEP SPI intermediate signal tie-offs (no SEP to drive them)
    assign sep_spi_enable       = 1'b0;
    assign sep_spi_clk          = 1'b0;
    assign sep_spi_txd          = 8'b0;
    assign sep_spi_cs_n         = 1'b1;
    assign sep_spi_cs_oe_n      = 1'b1;
    assign sep_spi_cs_ie_n      = 1'b1;
    assign sep_spi_clk_ie_n     = 1'b1;
    assign sep_spi_clk_oe_n     = 1'b1;
    assign sep_spi_dqs_ie_n     = 1'b1;
    assign sep_spi_dqs_oe_n     = 1'b1;
    assign sep_spi_dq_ie_n      = 8'hFF;
    assign sep_spi_dq_oe_n      = 8'hFF;
    assign sep_spi_mem_rebar_oepad = 1'b0;
    assign sep_spi_mem_rebar_opad  = 1'b0;
    assign sep_spi_mem_rebar_iepad = 1'b0;
    assign sep_io_spi_rsp       = '0;

    // External debug bus tie-off
    assign sep_ext_debug_bus = '0;

  end

  // --------------------------
  // Debug Signal Concatenation
  // --------------------------

  assign ext_debug_bus = {
        ext_debug_bus_i,
        sep_ext_debug_bus
    };

  //--------------------------------------------------------------------------
  // DTP-SMC Internal Connections
  //--------------------------------------------------------------------------

  assign dtp_xtrig_ctm_dst_req[smu_pkg::XtrigSmcIntCtLanes-1:0] = smc_xtrigger_ss_o;

  assign smc_xtrigger_ss_i = dtp_xtrig_ctm_src_req[smu_pkg::XtrigSmcIntCtLanes-1:0];
  assign dtp_xtrig_ctm_src_ack[smu_pkg::XtrigSmcIntCtLanes-1:0] = '0;

  assign dtp_xtrig_clk_stop_req[smu_pkg::XtrigSmcClkStopLanes-1:0] =
      tdr_dbg_ctrl_clocks_stopped_by_cla;

  //--------------------------------------------------------------------------
  // Cross Trigger Port Remapping
  //--------------------------------------------------------------------------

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
  `OCAH_ASSERT_STATIC(CfgIdx_A, CFG_IDX < smu_pkg::NumSmuConfigs,
                      "CFG_IDX must be less than smu_pkg::NumSmuConfigs")

  `OCAH_ASSERT_STATIC(NumIntToSmc_A,
                      CFG.NUM_INT_TO_SMC >= 1 && CFG.NUM_INT_TO_SMC <= NumExtInterrupts,
                      "CFG.NUM_INT_TO_SMC must be 1 to NumExtInterrupts")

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
      SmcEfuseShimSize_A,
      CFG.SMC_EFUSE_SHIM_SIZE != 0 &&
      CFG.SMC_EFUSE_SHIM_SIZE < 32'(smc_top_window_pkg::SMC_TOP_SMC_EXTERNAL_WINDOW_SIZE),
      "CFG.SMC_EFUSE_SHIM_SIZE must be non-zero and smaller than the smc_external window")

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
