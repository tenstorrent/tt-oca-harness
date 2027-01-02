// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Integrate JTAG, debug STAPs, and the cross-trigger network.
//
// Instantiate jtag_intf_unit, which holds the primary TAP, optional boundary-scan and
// STAP paths, JTAG2AXI debug ports and IC_RESET TDR slices, and cross_trigger_network,
// which holds the cross-trigger matrix with CTP pad connections and the AXI-Lite CSRs.
// dbg_disable_i applies per-TAP debug/test disables from the SEP lifecycle controller.
// Unused STAP or scan ports must be tied off or looped back as noted on each port.
//
// With JTAG_ENABLE at 0, gen_no_jtag replaces jtag_intf_unit: an external JTAG block holds the
// TAP and the TDRs and drives the jtag_* inputs of the DTP. The DTP keeps the three JTAG2AXI
// bridge cores, each gated by its dbg_disable_i field through a clk_i synchronizer. It passes
// the SMC and SEP CPU debug TAP ports, the IC_RESET slices, the boot stall and the CLA
// clock-stop enable of the external JTAG block to the outputs of these functions, and gives
// constant values on the JTAG pin, I/O and extra STAP, and scan outputs.
//
// In both builds, the IC_RESET override gate is after this select: a dbg_disable_i level that is
// 1 (closed) holds the .ovrd bits that it gates at 0.

module dtp
  import jtag_tap_pkg::tap_state_e;
  import jtag_inst_reg_pkg::jtag_instruction_decoded_e;
  import dtp_pkg::jtag_dbg_56_64_2_12_axi_req_t;
  import dtp_pkg::jtag_dbg_56_64_2_12_axi_resp_t;
  import dtp_pkg::dtp_axil_32_32_req_t;
  import dtp_pkg::dtp_axil_32_32_resp_t;
#(
  parameter int unsigned JTAG_ENABLE = 1,  // Bit 0: 1 keeps the JTAG logic (jtag_intf_unit) in
                                           // the DTP; 0 removes it for an external JTAG block. int
                                           // unsigned so SpyGlass elaborate -param can override
                                           // it; in smu it follows CFG.JTAG_ENABLE.

  parameter bit  JTAG_BSR_ENABLE          = 1,  // Enable all mandatory JTAG boundary-scan
                                                // instructions.
  parameter bit  JTAG_EXTEST_TRAIN_ENABLE = 1,  // Enable optional JTAG EXTEST_TRAIN instruction.
  parameter bit  JTAG_EXTEST_PULSE_ENABLE = 1,  // Enable optional JTAG EXTEST_PULSE instruction.
  parameter bit  JTAG_INTEST_ENABLE       = 1,  // Enable optional JTAG INTEST instruction.
  parameter bit  JTAG_CLAMP_ENABLE        = 1,  // Enable optional JTAG CLAMP instruction.
  parameter bit  JTAG_HIGHZ_ENABLE        = 1,  // Enable optional JTAG HIGHZ instruction.
  parameter bit  JTAG_RUNBIST_ENABLE      = 1,  // Enable optional JTAG RUNBIST instruction.
  parameter bit  JTAG_TMP_ENABLE          = 1,  // Enable TMP controller functionality and
                                                // instructions.
  parameter bit  JTAG_TEST_RST_BYPASS_ENABLE = 0,  // Let test_en_i select the combined TRST
                                                   // for the PTAP scan-control resets rst_n
                                                   // and chrst_n.
  parameter bit  JTAG_IC_RESET_SMC_ENABLE = 1,  // Enable the SMC slice of the IC_RESET TDR.
  parameter bit  JTAG_IC_RESET_EXT_ENABLE = 1,  // Enable the external slice of the IC_RESET TDR.
  parameter bit  JTAG_SMC_DBG_ENABLE      = 1,  // Enable optional JTAG2AXI ports for the SMC debug
                                                // interface.
  parameter bit  JTAG_STAP_IO_ENABLE      = 1,  // Enable the STAP for chiplet-to-chiplet
                                                // connectivity.

  parameter int unsigned JTAG_IC_RESET_SEP_ENABLE = 1,  // Bit 0 enables the SEP slice of the
                                                        // IC_RESET TDR. int unsigned so SpyGlass
                                                        // elaborate -param can override it; in smu
                                                        // it follows CFG.SEP.
  parameter int unsigned JTAG_SEP_DBG_ENABLE      = 1,  // Bit 0 enables the SEP debug STAP and the
                                                        // JTAG2AXI bridge to the SEP OTP. int
                                                        // unsigned so SpyGlass elaborate -param can
                                                        // override it; in smu it follows CFG.SEP.

  parameter int unsigned  JTAG_NUM_EXTRA_STAPS = 1,  // Number of additional STAPs for local
                                                     // connectivity.

  parameter logic [10:0]  JTAG_IDCODE_MFR_ID   = 11'h000,  // JTAG IDCODE manufacturer ID.
  parameter logic [15:0]  JTAG_IDCODE_PART_NUM = 16'h0000,  // JTAG IDCODE part number.
  parameter logic [3:0]   JTAG_IDCODE_SI_REV   = 4'h0,  // JTAG IDCODE silicon revision.
  parameter logic [7:0]   JTAG_OCH_VER         = 8'h01,  // DTP IP major version number reported in
                                                         // JTAG_CAPS.

  localparam int unsigned  JtagNumExtraStapPorts = (JTAG_NUM_EXTRA_STAPS > 0) ? JTAG_NUM_EXTRA_STAPS : 1,  // Extra STAP port count; at least one for tie-off.

  parameter int unsigned  XTRIG_NUM_CTP          = dtp_pkg::DefaultNumCtp,  // Number of external cross-trigger ports.
  parameter int unsigned  XTRIG_NUM_INT_CT       = dtp_pkg::DefaultNumIntCt,  // Number of internal cross-trigger interfaces.
  parameter int unsigned  XTRIG_NUM_CLK_STOP_REQ = dtp_pkg::DefaultNumClkStopReq,  // Number of clock-stop request inputs.

  parameter cross_trigger_port_pkg::ctp_int_cfg_t [XTRIG_NUM_INT_CT-1:0]  XTRIG_INT_CT_MODE = {XTRIG_NUM_INT_CT{cross_trigger_port_pkg::CtpIntCfgDefault}},  // Per-lane CTM protocol and stretch: wire-OR pulse, point-to-point handshake, or toggle.

  parameter type  jtag_tap_ctrl_t = prim_jtag_pkg::jtag_tap_ctrl_t,  // JTAG TAP control type.
  parameter type  jtag_scan_ctrl_t = prim_jtag_pkg::jtag_scan_ctrl_t,  // JTAG scan control type.

  parameter type  ic_reset_smc_t = jtag_tap_pkg::jtag_ic_reset_default_t,  // SMC IC_RESET TDR slice type (.ovrd/.val)
                                                                           // Stub default is for standalone elaboration; integrators override per slice.
  parameter type  ic_reset_sep_t = jtag_tap_pkg::jtag_ic_reset_default_t,  // SEP IC_RESET TDR slice type (.ovrd/.val)
                                                                           // Stub default is for standalone elaboration; integrators override per slice.
  parameter type  ic_reset_ext_t = jtag_tap_pkg::jtag_ic_reset_default_t,  // External IC_RESET TDR slice type (.ovrd/.val)
                                                                           // Stub default is for standalone elaboration; integrators override per slice.

  parameter ic_reset_smc_t  JTAG_IC_RESET_SMC_GATE = '0,  // A 1 in .ovrd selects an
                                                          // override bit of
                                                          // jtag_ic_reset_smc_o that
                                                          // dbg_disable_i.stap_smc gates;
                                                          // .val is not used. Keep 0 for
                                                          // an override that asserts the
                                                          // reset of the level flops: a
                                                          // gate on it releases it and
                                                          // applies it again in a loop.
                                                          // In smu: smu_pkg::IcResetSmcGate.
  parameter sep_lifecycle_ctrl_pkg::dbg_disable_t  JTAG_IC_RESET_EXT_GATE = '{stap_smc: 1'b1, default: 1'b0},  // Lifecycle levels that gate the .ovrd bits of jtag_ic_reset_ext_o; the two OTP bridge levels are always 0, and with no other level the DTP gives a build warning.

  parameter type  smc_jtag_axi_req_t = jtag_dbg_56_64_2_12_axi_req_t,  // SMC fabric debug AXI request type.
  parameter type  smc_jtag_axi_resp_t = jtag_dbg_56_64_2_12_axi_resp_t,  // SMC fabric debug AXI response type.

  parameter type  smc_otp_axil_req_t = dtp_axil_32_32_req_t,  // SMC OTP debug AXI-Lite request
                                                              // type.
  parameter type  smc_otp_axil_resp_t = dtp_axil_32_32_resp_t,  // SMC OTP debug AXI-Lite response
                                                                // type.

  parameter type  sep_otp_axil_req_t = dtp_axil_32_32_req_t,  // SEP OTP debug AXI-Lite request
                                                              // type.
  parameter type  sep_otp_axil_resp_t = dtp_axil_32_32_resp_t,  // SEP OTP debug AXI-Lite response
                                                                // type.

  parameter type  xtrig_axil_req_t = dtp_pkg::dtp_axil_32_32_req_t,  // Cross-trigger CSR AXI-Lite request type.
  parameter type  xtrig_axil_resp_t = dtp_pkg::dtp_axil_32_32_resp_t  // Cross-trigger CSR AXI-Lite response type.
) (
  input  logic clk_i,                           // System clock for non-JTAG logic, the cross-trigger
                                                // CSRs included.
  input  logic clk_xtrig_i,                     // Cross-trigger clock for the cross-trigger ports,
                                                // the matrix and the clock-stop control. It must
                                                // come from the same source as clk_i; only clk_i can
                                                // stop. Connect it to clk_i when no separate clock
                                                // exists.
  input  logic rst_n_i,                         // Active-low reset for non-JTAG logic.

  input  logic pwr_on_rst_ni,                   // Power-on reset for JTAG logic, active-low.

  input  sep_lifecycle_ctrl_pkg::dbg_disable_t  dbg_disable_i,  // Per-TAP debug/test disables from
                                                                // SEP lifecycle; active-high. The
                                                                // JTAG2AXI fields are synchronized
                                                                // to clk_i inside, the others to
                                                                // TCK. The IC_RESET override gate
                                                                // and sep_dmi_core_enable_o use
                                                                // the levels with no synchronizer,
                                                                // so connect them from flops. With
                                                                // JTAG_ENABLE at 0 only the
                                                                // JTAG2AXI fields go to a
                                                                // synchronizer.

  input  jtag_tap_ctrl_t  jtag_ptap_client_tap_ctrl_i,  // Primary JTAG TAP control.
  input  logic            jtag_ptap_client_tdi_i,  // Primary JTAG TAP TDI.
  output logic            jtag_ptap_client_tdo_o,  // Primary JTAG TAP TDO.
  output logic            jtag_ptap_client_tdo_oen_o,  // Primary JTAG TAP TDO output enable.

  output jtag_scan_ctrl_t  jtag_bsr_host_scan_ctrl_o,  // Boundary-scan host scan control Tie scan
                                                       // in to scan out if JTAG_BSR_ENABLE is
                                                       // clear.
  input  logic             jtag_bsr_host_scan_in_i,  // Boundary-scan chain input.
  output logic             jtag_bsr_host_scan_out_o,  // Boundary-scan chain output.

  output jtag_tap_ctrl_t  jtag_stap_io_host_tap_ctrl_o,  // I/O STAP host TAP control
                                                         // (chiplet-to-chiplet) Tie off with 0 if
                                                         // JTAG_STAP_IO_ENABLE is not enabled.
  input  logic            jtag_stap_io_host_tdi_i,  // I/O STAP TDI.
  output logic            jtag_stap_io_host_tdo_o,  // I/O STAP TDO.
  output logic            jtag_stap_io_host_tdo_oen_o,  // I/O STAP TDO output enable.

  output jtag_tap_ctrl_t  jtag_stap_smc_host_tap_ctrl_o,  // SMC debug STAP host TAP control Tie off
                                                          // with 0 if JTAG_SMC_DBG_ENABLE is not
                                                          // enabled. With JTAG_ENABLE at 0,
                                                          // jtag_smc_cpu_client_tap_ctrl_i.
  input  logic            jtag_stap_smc_host_tdi_i,  // SMC debug STAP TDI.
  output logic            jtag_stap_smc_host_tdo_o,  // SMC debug STAP TDO; with JTAG_ENABLE at
                                                     // 0, jtag_smc_cpu_client_tdi_i.
  output logic            jtag_stap_smc_host_tdo_oen_o,  // SMC debug STAP TDO output enable.

  output jtag_tap_ctrl_t  jtag_stap_sep_host_tap_ctrl_o,  // SEP debug STAP host TAP control Tie off
                                                          // with 0 if JTAG_SEP_DBG_ENABLE is not
                                                          // enabled. With JTAG_ENABLE at 0,
                                                          // jtag_sep_cpu_client_tap_ctrl_i.
  input  logic            jtag_stap_sep_host_tdi_i,  // SEP debug STAP TDI.
  output logic            jtag_stap_sep_host_tdo_o,  // SEP debug STAP TDO; with JTAG_ENABLE at
                                                     // 0, jtag_sep_cpu_client_tdi_i.
  output logic            jtag_stap_sep_host_tdo_oen_o,  // SEP debug STAP TDO output enable.

  output jtag_tap_ctrl_t  jtag_stap_extra_host_tap_ctrl_o [JtagNumExtraStapPorts-1:0],      // Extra STAP host TAP controls
                                                                                            // Tie off with 0 if JTAG_NUM_EXTRA_STAPS == 0.
  input  logic            jtag_stap_extra_host_tdi_i      [JtagNumExtraStapPorts-1:0],      // Extra STAP TDI bits.
  output logic            jtag_stap_extra_host_tdo_o      [JtagNumExtraStapPorts-1:0],      // Extra STAP TDO bits.
  output logic            jtag_stap_extra_host_tdo_oen_o  [JtagNumExtraStapPorts-1:0],      // Extra STAP TDO output enables.

  output jtag_scan_ctrl_t  jtag_stap_host_scan_ctrl_o,  // Extended STAP scan control
                                                        // Tie scan in to scan out if unused.
  input  logic             jtag_stap_host_scan_in_i,  // Extended STAP scan input.
  output logic             jtag_stap_host_scan_out_o,  // Extended STAP scan output.

  output jtag_scan_ctrl_t  jtag_dfd_host_scan_ctrl_o,  // External DFD iJTAG scan control
                                                       // Tie scan in to scan out if unused.
  input  logic             jtag_dfd_host_scan_in_i,  // DFD iJTAG scan input.
  output logic             jtag_dfd_host_scan_out_o,  // DFD iJTAG scan output.

  output jtag_scan_ctrl_t  jtag_dft_secure_host_scan_ctrl_o,  // Secure DFT iJTAG scan control
                                                              // Tie scan in to scan out if unused.
  input  logic             jtag_dft_secure_host_scan_in_i,  // Secure DFT iJTAG scan input.
  output logic             jtag_dft_secure_host_scan_out_o,  // Secure DFT iJTAG scan output.

  output jtag_scan_ctrl_t  jtag_dft_host_scan_ctrl_o,  // Non-secure DFT iJTAG scan control
                                                       // Tie scan in to scan out if unused.
  input  logic             jtag_dft_host_scan_in_i,  // Non-secure DFT iJTAG scan input.
  output logic             jtag_dft_host_scan_out_o,  // Non-secure DFT iJTAG scan output.

  output smc_jtag_axi_req_t   axi_smc_dbg_req_o,  // SMC fabric debug AXI manager request Tie off
                                                  // with 0 if JTAG_SMC_DBG_ENABLE is not enabled.
  input  smc_jtag_axi_resp_t  axi_smc_dbg_resp_i,  // SMC fabric debug AXI manager response.

  output smc_otp_axil_req_t   axil_smc_otp_jtag_req_o,  // SMC OTP debug AXI-Lite manager request
                                                        // Tie off with 0 if JTAG_SMC_DBG_ENABLE is
                                                        // not enabled.
  input  smc_otp_axil_resp_t  axil_smc_otp_jtag_resp_i,  // SMC OTP debug AXI-Lite manager response.

  output sep_otp_axil_req_t   axil_sep_otp_jtag_req_o,  // SEP OTP debug AXI-Lite manager request
                                                        // Tie off with 0 if JTAG_SEP_DBG_ENABLE is
                                                        // not enabled.
  input  sep_otp_axil_resp_t  axil_sep_otp_jtag_resp_i,  // SEP OTP debug AXI-Lite manager response.

  output logic  stop_clks_o,                    // Registered OR of the DEBUG_CONTROL clock stop and
                                                // xtrig_clk_stop_req_i.
  output logic  cla_clock_stop_en_o,            // CLA clock-stop enable from DEBUG_CONTROL, or
                                                // jtag_cla_clock_stop_en_i with JTAG_ENABLE at 0.

  output logic  jtag_boot_stall_ovrd_o,         // Give the JTAG interface control over boot stall.
                                                // jtag_boot_stall_ovrd_i with JTAG_ENABLE at 0.
  output logic  jtag_boot_stall_o,              // Cause a boot stall when jtag_boot_stall_ovrd_o is
                                                // asserted. jtag_boot_stall_i with JTAG_ENABLE at
                                                // 0.

  output ic_reset_smc_t  jtag_ic_reset_smc_o,   // SMC IC_RESET TDR slice (closest to TDI).
                                                // Each .ovrd bit that JTAG_IC_RESET_SMC_GATE
                                                // selects is 0 while dbg_disable_i.stap_smc
                                                // is 1.
  output ic_reset_sep_t  jtag_ic_reset_sep_o,   // SEP IC_RESET TDR slice (middle of the TDR).
                                                // Each .ovrd bit is 0 while
                                                // dbg_disable_i.stap_sep is 1.
  output ic_reset_ext_t  jtag_ic_reset_ext_o,   // External IC_RESET TDR slice (closest to TDO).
                                                // Each .ovrd bit is 0 while a level of
                                                // JTAG_IC_RESET_EXT_GATE is 1.

  output tap_state_e                 jtag_ptap_state_o,  // Current primary TAP FSM state.
  output jtag_instruction_decoded_e  jtag_ptap_inst_decoded_o,  // Current primary TAP instruction
                                                                // (decoded).

  input  xtrig_axil_req_t   axil_xtrig_req_i,   // Cross-trigger CSR AXI-Lite subordinate request.
  output xtrig_axil_resp_t  axil_xtrig_resp_o,  // Cross-trigger CSR AXI-Lite subordinate response.

  output logic [XTRIG_NUM_INT_CT-1:0]  xtrig_ctm_src_req_o,  // CTM source requests toward sinks
                                                             // (e.g. CLA), in the protocol that
                                                             // XTRIG_INT_CT_MODE selects per lane.
  input  logic [XTRIG_NUM_INT_CT-1:0]  xtrig_ctm_src_ack_i,  // Acks for CTM-sourced requests; used
                                                             // only by point-to-point lanes.
  input  logic [XTRIG_NUM_INT_CT-1:0]  xtrig_ctm_dst_req_i,  // CTM destination requests from
                                                             // sources (e.g. CLA).
  output logic [XTRIG_NUM_INT_CT-1:0]  xtrig_ctm_dst_ack_o,  // Acks for CTM-destined requests;
                                                             // low outside point-to-point mode.

  input  logic [XTRIG_NUM_CLK_STOP_REQ-1:0]  xtrig_clk_stop_req_i,  // CLA or other device requests to stop the clocks.

  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_out_dout_o,  // CTP req-out pad data; connect to
                                                               // the GPIO pad ring.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_out_dout_en_o,  // CTP req-out pad output enable.
  input  logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_out_din_i,  // CTP req-out pad input.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_out_din_en_o,  // CTP req-out pad input enable.

  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_in_dout_o,  // CTP req-in pad data.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_in_dout_en_o,  // CTP req-in pad output enable.
  input  logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_in_din_i,  // CTP req-in pad input.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_req_in_din_en_o,  // CTP req-in pad input enable.

  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_in_dout_o,  // CTP ack-in pad data.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_in_dout_en_o,  // CTP ack-in pad output enable.
  input  logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_in_din_i,  // CTP ack-in pad input.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_in_din_en_o,  // CTP ack-in pad input enable.

  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_out_dout_o,  // CTP ack-out pad data.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_out_dout_en_o,  // CTP ack-out pad output enable.
  input  logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_out_din_i,  // CTP ack-out pad input.
  output logic [XTRIG_NUM_CTP-1:0]  xtrig_ctp_ack_out_din_en_o,  // CTP ack-out pad input enable.

  input  logic  jtag_clock_stop_i,              // DEBUG_CONTROL clock stop from an external JTAG
                                                // block, TCK domain; read only when JTAG_ENABLE
                                                // is 0.
  output logic  cla_clock_stop_o,               // OR of the clock-stop request lanes,
                                                // combinational; synchronize it to TCK.

  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_smc_dmi_tdr_i,       // SMC fabric JTAG2AXI DMI TDR
                                                                // from an external JTAG block; read
                                                                // only when JTAG_ENABLE is 0.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_smc_dmi_tdr_o,  // SMC fabric JTAG2AXI DMI capture
                                                           // value; 0 when JTAG_ENABLE is 1.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_smc_otp_dmi_tdr_i,       // SMC OTP JTAG2AXI DMI TDR, as
                                                                    // jtag_smc_dmi_tdr_i.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_smc_otp_dmi_tdr_o,  // SMC OTP JTAG2AXI DMI capture
                                                               // value, as jtag_smc_dmi_tdr_o.
  input  jtag_tap_pkg::dmi_tdr_req_t  jtag_sep_otp_dmi_tdr_i,       // SEP OTP JTAG2AXI DMI TDR, as
                                                                    // jtag_smc_dmi_tdr_i.
  output jtag_tap_pkg::dmi_tdr_rsp_t  jtag_sep_otp_dmi_tdr_o,  // SEP OTP JTAG2AXI DMI capture
                                                               // value, as jtag_smc_dmi_tdr_o.
  input  logic  jtag_cla_clock_stop_en_i,       // DEBUG_CONTROL CLA clock-stop enable from an
                                                // external JTAG block, TCK domain; read only
                                                // when JTAG_ENABLE is 0.
  input  logic  jtag_boot_stall_ovrd_i,         // DEBUG_CONTROL boot-stall override, as
                                                // jtag_cla_clock_stop_en_i.
  input  logic  jtag_boot_stall_i,              // DEBUG_CONTROL boot stall, applied while
                                                // jtag_boot_stall_ovrd_i is high; as
                                                // jtag_cla_clock_stop_en_i.
  input  ic_reset_smc_t  jtag_ic_reset_smc_i,   // SMC IC_RESET slice from an external JTAG
                                                // block, TCK domain; read only when
                                                // JTAG_ENABLE is 0. Gated as the TDR slice.
  input  ic_reset_sep_t  jtag_ic_reset_sep_i,   // SEP IC_RESET slice, as jtag_ic_reset_smc_i.
  input  jtag_tap_ctrl_t  jtag_smc_cpu_client_tap_ctrl_i,  // SMC CPU debug TAP control from an
                                                           // external JTAG block; its tck is a
                                                           // clock root. Read only when
                                                           // JTAG_ENABLE is 0.
  input  logic            jtag_smc_cpu_client_tdi_i,  // SMC CPU debug TAP TDI.
  output logic            jtag_smc_cpu_client_tdo_o,  // SMC CPU debug TAP TDO, from
                                                      // jtag_stap_smc_host_tdi_i; 0 when
                                                      // JTAG_ENABLE is 1.
  input  jtag_tap_ctrl_t  jtag_sep_cpu_client_tap_ctrl_i,  // SEP CPU debug TAP control, as
                                                           // jtag_smc_cpu_client_tap_ctrl_i.
  input  logic            jtag_sep_cpu_client_tdi_i,  // SEP CPU debug TAP TDI.
  output logic            jtag_sep_cpu_client_tdo_o,  // SEP CPU debug TAP TDO, from
                                                      // jtag_stap_sep_host_tdi_i; 0 when
                                                      // JTAG_ENABLE is 1.
  output logic  sep_dmi_core_enable_o,          // 1 lets the SEP DMI reach the SEP core debug
                                                // module: always with JTAG_ENABLE at 1, else
                                                // only while dbg_disable_i.stap_sep is 0.

  input  logic  test_en_i,                      // DFT test-mode enable, active-high, for the
                                                // JTAG2AXI bridges; with
                                                // JTAG_TEST_RST_BYPASS_ENABLE, also selects the
                                                // combined TRST for the PTAP scan-control resets.
  input  logic  scan_rst_ni                     // DFT scan reset, active-low; resets the JTAG2AXI
                                                // bridges while test_en_i is high. No other DTP
                                                // logic has a reset synchronizer, so rst_n_i
                                                // must arrive scan-controlled.
);

  //--------------------------------------------------------------------------
  // Internal Signals
  //--------------------------------------------------------------------------

  logic cla_clock_stop;         // OR of incoming CLA clock stop requests for DEBUG_CONTROL readback
  logic jtag_clock_stop;      // JTAG DEBUG_CONTROL clock stop (feeds CTN halt path)

  // IC_RESET slices of jtag_intf_unit or of the external JTAG block, before the override gate.
  ic_reset_smc_t  ic_reset_smc_ungated;
  ic_reset_sep_t  ic_reset_sep_ungated;
  ic_reset_ext_t  ic_reset_ext_ungated;

  //--------------------------------------------------------------------------
  // JTAG Interface Unit, or the JTAG2AXI bridge cores of an external JTAG block
  //--------------------------------------------------------------------------

  localparam bit JtagEnable = JTAG_ENABLE[0];

  if (JtagEnable) begin : gen_jtag
    jtag_intf_unit #(
      .BSR_ENABLE          (JTAG_BSR_ENABLE),
      .EXTEST_TRAIN_ENABLE (JTAG_EXTEST_TRAIN_ENABLE),
      .EXTEST_PULSE_ENABLE (JTAG_EXTEST_PULSE_ENABLE),
      .INTEST_ENABLE       (JTAG_INTEST_ENABLE),
      .CLAMP_ENABLE        (JTAG_CLAMP_ENABLE),
      .HIGHZ_ENABLE        (JTAG_HIGHZ_ENABLE),
      .RUNBIST_ENABLE      (JTAG_RUNBIST_ENABLE),
      .TMP_ENABLE          (JTAG_TMP_ENABLE),
      .TEST_RST_BYPASS_ENABLE (JTAG_TEST_RST_BYPASS_ENABLE),
      .IC_RESET_SMC_ENABLE (JTAG_IC_RESET_SMC_ENABLE),
      .IC_RESET_SEP_ENABLE (JTAG_IC_RESET_SEP_ENABLE),
      .IC_RESET_EXT_ENABLE (JTAG_IC_RESET_EXT_ENABLE),
      .SMC_DBG_ENABLE      (JTAG_SMC_DBG_ENABLE),
      .SEP_DBG_ENABLE      (JTAG_SEP_DBG_ENABLE),
      .STAP_IO_ENABLE      (JTAG_STAP_IO_ENABLE),
      .NUM_EXTRA_STAPS     (JTAG_NUM_EXTRA_STAPS),
      .IDCODE_MFR_ID       (JTAG_IDCODE_MFR_ID),
      .IDCODE_PART_NUM     (JTAG_IDCODE_PART_NUM),
      .IDCODE_SI_REV       (JTAG_IDCODE_SI_REV),
      .NUM_XTRIG_CTP       (XTRIG_NUM_CTP),
      .NUM_XTRIG_INT_CT    (XTRIG_NUM_INT_CT),
      .OCH_VER             (JTAG_OCH_VER),
      .jtag_tap_ctrl_t     (jtag_tap_ctrl_t),
      .jtag_scan_ctrl_t    (jtag_scan_ctrl_t),
      .ic_reset_smc_t      (ic_reset_smc_t),
      .ic_reset_sep_t      (ic_reset_sep_t),
      .ic_reset_ext_t      (ic_reset_ext_t),
      .smc_jtag_axi_req_t  (smc_jtag_axi_req_t),
      .smc_jtag_axi_resp_t (smc_jtag_axi_resp_t),
      .smc_otp_axil_req_t  (smc_otp_axil_req_t),
      .smc_otp_axil_resp_t (smc_otp_axil_resp_t),
      .sep_otp_axil_req_t  (sep_otp_axil_req_t),
      .sep_otp_axil_resp_t (sep_otp_axil_resp_t)
    ) u_jtag_intf_unit (
      .clk_i                       (clk_i),
      .rst_n_i                     (rst_n_i),
      .test_en_i                   (test_en_i),
      .scan_rst_ni                 (scan_rst_ni),
      .pwr_on_rst_ni               (pwr_on_rst_ni),
      .dbg_disable_i               (dbg_disable_i),
      .ptap_client_tap_ctrl_i      (jtag_ptap_client_tap_ctrl_i),
      .ptap_client_tdi_i           (jtag_ptap_client_tdi_i),
      .ptap_client_tdo_o           (jtag_ptap_client_tdo_o),
      .ptap_client_tdo_oen_o       (jtag_ptap_client_tdo_oen_o),
      .bsr_host_scan_ctrl_o        (jtag_bsr_host_scan_ctrl_o),
      .bsr_host_scan_in_i          (jtag_bsr_host_scan_in_i),
      .bsr_host_scan_out_o         (jtag_bsr_host_scan_out_o),
      .stap_io_host_tap_ctrl_o     (jtag_stap_io_host_tap_ctrl_o),
      .stap_io_host_tdi_i          (jtag_stap_io_host_tdi_i),
      .stap_io_host_tdo_o          (jtag_stap_io_host_tdo_o),
      .stap_io_host_tdo_oen_o      (jtag_stap_io_host_tdo_oen_o),
      .stap_smc_host_tap_ctrl_o    (jtag_stap_smc_host_tap_ctrl_o),
      .stap_smc_host_tdi_i         (jtag_stap_smc_host_tdi_i),
      .stap_smc_host_tdo_o         (jtag_stap_smc_host_tdo_o),
      .stap_smc_host_tdo_oen_o     (jtag_stap_smc_host_tdo_oen_o),
      .stap_sep_host_tap_ctrl_o    (jtag_stap_sep_host_tap_ctrl_o),
      .stap_sep_host_tdi_i         (jtag_stap_sep_host_tdi_i),
      .stap_sep_host_tdo_o         (jtag_stap_sep_host_tdo_o),
      .stap_sep_host_tdo_oen_o     (jtag_stap_sep_host_tdo_oen_o),
      .stap_extra_host_tap_ctrl_o  (jtag_stap_extra_host_tap_ctrl_o),
      .stap_extra_host_tdi_i       (jtag_stap_extra_host_tdi_i),
      .stap_extra_host_tdo_o       (jtag_stap_extra_host_tdo_o),
      .stap_extra_host_tdo_oen_o   (jtag_stap_extra_host_tdo_oen_o),
      .stap_host_scan_ctrl_o       (jtag_stap_host_scan_ctrl_o),
      .stap_host_scan_in_i         (jtag_stap_host_scan_in_i),
      .stap_host_scan_out_o        (jtag_stap_host_scan_out_o),
      .dfd_host_scan_ctrl_o        (jtag_dfd_host_scan_ctrl_o),
      .dfd_host_scan_in_i          (jtag_dfd_host_scan_in_i),
      .dfd_host_scan_out_o         (jtag_dfd_host_scan_out_o),
      .dft_secure_host_scan_ctrl_o (jtag_dft_secure_host_scan_ctrl_o),
      .dft_secure_host_scan_in_i   (jtag_dft_secure_host_scan_in_i),
      .dft_secure_host_scan_out_o  (jtag_dft_secure_host_scan_out_o),
      .dft_host_scan_ctrl_o        (jtag_dft_host_scan_ctrl_o),
      .dft_host_scan_in_i          (jtag_dft_host_scan_in_i),
      .dft_host_scan_out_o         (jtag_dft_host_scan_out_o),
      .axi_smc_dbg_req_o           (axi_smc_dbg_req_o),
      .axi_smc_dbg_resp_i          (axi_smc_dbg_resp_i),
      .axil_smc_otp_jtag_req_o     (axil_smc_otp_jtag_req_o),
      .axil_smc_otp_jtag_resp_i    (axil_smc_otp_jtag_resp_i),
      .axil_sep_otp_jtag_req_o     (axil_sep_otp_jtag_req_o),
      .axil_sep_otp_jtag_resp_i    (axil_sep_otp_jtag_resp_i),
      .jtag_clock_stop_o           (jtag_clock_stop),
      .cla_clock_stop_i            (cla_clock_stop),
      .cla_clock_stop_en_o         (cla_clock_stop_en_o),
      .boot_stall_ovrd_o           (jtag_boot_stall_ovrd_o),
      .boot_stall_o                (jtag_boot_stall_o),
      .ic_reset_smc_o              (ic_reset_smc_ungated),
      .ic_reset_sep_o              (ic_reset_sep_ungated),
      .ic_reset_ext_o              (ic_reset_ext_ungated),
      .ptap_state_o                (jtag_ptap_state_o),
      .ptap_inst_decoded_o         (jtag_ptap_inst_decoded_o)
    );

    assign jtag_smc_dmi_tdr_o        = '0;
    assign jtag_smc_otp_dmi_tdr_o    = '0;
    assign jtag_sep_otp_dmi_tdr_o    = '0;
    assign jtag_smc_cpu_client_tdo_o = 1'b0;
    assign jtag_sep_cpu_client_tdo_o = 1'b0;

    logic unused_ext_jtag;
    assign unused_ext_jtag = ^{jtag_clock_stop_i, jtag_smc_dmi_tdr_i, jtag_smc_otp_dmi_tdr_i,
                               jtag_sep_otp_dmi_tdr_i, jtag_cla_clock_stop_en_i,
                               jtag_boot_stall_ovrd_i, jtag_boot_stall_i, jtag_ic_reset_smc_i,
                               jtag_ic_reset_sep_i, jtag_smc_cpu_client_tap_ctrl_i,
                               jtag_smc_cpu_client_tdi_i, jtag_sep_cpu_client_tap_ctrl_i,
                               jtag_sep_cpu_client_tdi_i};
  end else begin : gen_no_jtag
    // The pin, I/O and extra STAP, and scan outputs keep downstream TAPs and chains in reset.
    // The SMC and SEP CPU debug TAPs, the IC_RESET slices, the boot stall and the CLA clock-stop
    // enable come from the external JTAG block.
    assign jtag_ptap_client_tdo_o           = 1'b0;
    assign jtag_ptap_client_tdo_oen_o       = 1'b0;
    assign jtag_bsr_host_scan_ctrl_o        = '0;
    assign jtag_bsr_host_scan_out_o         = 1'b0;
    assign jtag_stap_io_host_tap_ctrl_o     = '0;
    assign jtag_stap_io_host_tdo_o          = 1'b0;
    assign jtag_stap_io_host_tdo_oen_o      = 1'b0;
    assign jtag_stap_smc_host_tap_ctrl_o    = jtag_smc_cpu_client_tap_ctrl_i;
    assign jtag_stap_smc_host_tdo_o         = jtag_smc_cpu_client_tdi_i;
    assign jtag_stap_smc_host_tdo_oen_o     = 1'b0;
    assign jtag_stap_sep_host_tap_ctrl_o    = jtag_sep_cpu_client_tap_ctrl_i;
    assign jtag_stap_sep_host_tdo_o         = jtag_sep_cpu_client_tdi_i;
    assign jtag_stap_sep_host_tdo_oen_o     = 1'b0;
    assign jtag_smc_cpu_client_tdo_o        = jtag_stap_smc_host_tdi_i;
    assign jtag_sep_cpu_client_tdo_o        = jtag_stap_sep_host_tdi_i;
    assign jtag_stap_extra_host_tap_ctrl_o  = '{default: '0};
    assign jtag_stap_extra_host_tdo_o       = '{default: 1'b0};
    assign jtag_stap_extra_host_tdo_oen_o   = '{default: 1'b0};
    assign jtag_stap_host_scan_ctrl_o       = '0;
    assign jtag_stap_host_scan_out_o        = 1'b0;
    assign jtag_dfd_host_scan_ctrl_o        = '0;
    assign jtag_dfd_host_scan_out_o         = 1'b0;
    assign jtag_dft_secure_host_scan_ctrl_o = '0;
    assign jtag_dft_secure_host_scan_out_o  = 1'b0;
    assign jtag_dft_host_scan_ctrl_o        = '0;
    assign jtag_dft_host_scan_out_o         = 1'b0;
    assign cla_clock_stop_en_o              = jtag_cla_clock_stop_en_i;
    assign jtag_boot_stall_ovrd_o           = jtag_boot_stall_ovrd_i;
    assign jtag_boot_stall_o                = jtag_boot_stall_i;
    assign jtag_ptap_state_o                = jtag_tap_pkg::TEST_LOGIC_RESET;
    assign jtag_ptap_inst_decoded_o         = jtag_inst_reg_pkg::DefaultInstruction;

    assign ic_reset_smc_ungated = jtag_ic_reset_smc_i;
    assign ic_reset_sep_ungated = jtag_ic_reset_sep_i;

    always_comb begin
      ic_reset_ext_ungated     = '0;
      ic_reset_ext_ungated.val = '1;
    end

    assign jtag_clock_stop = jtag_clock_stop_i;

    // Bridge disables: the same synchronizers as in jtag_intf_unit. Both stages stay outside
    // scan, and the reset value 1 keeps each bridge disabled until its field arrives.
    localparam int unsigned NumBridges = 3;
    localparam int unsigned SmcBridge = 0;
    localparam int unsigned SmcOtpBridge = 1;
    localparam int unsigned SepOtpBridge = 2;

    logic [NumBridges-1:0] bridge_dis, bridge_dis_q_n0_scan;
    assign bridge_dis = {
      dbg_disable_i.sep_otp_jtag2axi, dbg_disable_i.smc_otp_jtag2axi, dbg_disable_i.smc_jtag2axi
    };

    for (genvar i = 0; i < NumBridges; i++) begin : gen_bridge_dbg_disable_sync_n0_scan
      prim_flop_2sync #(
        .Width(1),
        .ResetValue(1'b1)
      ) u_dbg_disable_sync_n0_scan (
        .clk_i  (clk_i),
        .rst_ni (pwr_on_rst_ni),
        .d_i    (bridge_dis[i]),
        .q_o    (bridge_dis_q_n0_scan[i])
      );
    end

    // Same generate and instance names as in jtag_ptap.
    if (JTAG_SMC_DBG_ENABLE) begin : gen_smc_otp_jtag2axi
      jtag_dmi2axi #(
        .IS_AXI4_LITE (1'b1),
        .axi_req_t    (smc_otp_axil_req_t),
        .axi_resp_t   (smc_otp_axil_resp_t)
      ) u_smc_otp_jtag2axi (
        .dmi_tdr_i          (jtag_smc_otp_dmi_tdr_i),
        .dmi_tdr_o          (jtag_smc_otp_dmi_tdr_o),
        .clk_i              (clk_i),
        .rst_ni             (rst_n_i),
        .test_en_i          (test_en_i),
        .scan_rst_ni        (scan_rst_ni),
        .security_disable_i (bridge_dis_q_n0_scan[SmcOtpBridge]),
        .axi_req_o          (axil_smc_otp_jtag_req_o),
        .axi_resp_i         (axil_smc_otp_jtag_resp_i)
      );
    end else begin : gen_no_smc_otp_jtag2axi
      assign jtag_smc_otp_dmi_tdr_o  = '0;
      assign axil_smc_otp_jtag_req_o = '0;
    end

    if (JTAG_SEP_DBG_ENABLE[0]) begin : gen_sep_otp_jtag2axi
      jtag_dmi2axi #(
        .IS_AXI4_LITE (1'b1),
        .axi_req_t    (sep_otp_axil_req_t),
        .axi_resp_t   (sep_otp_axil_resp_t)
      ) u_sep_otp_jtag2axi (
        .dmi_tdr_i          (jtag_sep_otp_dmi_tdr_i),
        .dmi_tdr_o          (jtag_sep_otp_dmi_tdr_o),
        .clk_i              (clk_i),
        .rst_ni             (rst_n_i),
        .test_en_i          (test_en_i),
        .scan_rst_ni        (scan_rst_ni),
        .security_disable_i (bridge_dis_q_n0_scan[SepOtpBridge]),
        .axi_req_o          (axil_sep_otp_jtag_req_o),
        .axi_resp_i         (axil_sep_otp_jtag_resp_i)
      );
    end else begin : gen_no_sep_otp_jtag2axi
      assign jtag_sep_otp_dmi_tdr_o  = '0;
      assign axil_sep_otp_jtag_req_o = '0;
    end

    if (JTAG_SMC_DBG_ENABLE) begin : gen_smc_jtag2axi
      jtag_dmi2axi #(
        .IS_AXI4_LITE   (1'b0),
        .AXI_ID_WIDTH   ($bits(axi_smc_dbg_req_o.aw.id)),
        .AXI_USER_WIDTH ($bits(axi_smc_dbg_req_o.aw.user)),
        .axi_req_t      (smc_jtag_axi_req_t),
        .axi_resp_t     (smc_jtag_axi_resp_t)
      ) u_smc_jtag2axi (
        .dmi_tdr_i          (jtag_smc_dmi_tdr_i),
        .dmi_tdr_o          (jtag_smc_dmi_tdr_o),
        .clk_i              (clk_i),
        .rst_ni             (rst_n_i),
        .test_en_i          (test_en_i),
        .scan_rst_ni        (scan_rst_ni),
        .security_disable_i (bridge_dis_q_n0_scan[SmcBridge]),
        .axi_req_o          (axi_smc_dbg_req_o),
        .axi_resp_i         (axi_smc_dbg_resp_i)
      );
    end else begin : gen_no_smc_jtag2axi
      assign jtag_smc_dmi_tdr_o = '0;
      assign axi_smc_dbg_req_o  = '0;
    end

    logic [JtagNumExtraStapPorts-1:0] unused_stap_extra_tdi;
    for (genvar i = 0; i < JtagNumExtraStapPorts; i++) begin : gen_unused_stap_extra_tdi
      assign unused_stap_extra_tdi[i] = jtag_stap_extra_host_tdi_i[i];
    end

    logic unused_jtag_pins;
    assign unused_jtag_pins = ^{jtag_ptap_client_tap_ctrl_i, jtag_ptap_client_tdi_i,
                                jtag_bsr_host_scan_in_i, jtag_stap_io_host_tdi_i,
                                unused_stap_extra_tdi, jtag_stap_host_scan_in_i,
                                jtag_dfd_host_scan_in_i, jtag_dft_secure_host_scan_in_i,
                                jtag_dft_host_scan_in_i, dbg_disable_i};
  end

  assign cla_clock_stop_o = cla_clock_stop;

  //--------------------------------------------------------------------------
  // IC_RESET override gate
  //--------------------------------------------------------------------------

  // The gate is the same in both builds. While its level is 1 (closed), the gate holds a gated
  // .ovrd bit at 0, so the reset multiplexer selects the functional reset. It does not change
  // .val, the TDR or its capture: a pair in the TDR acts again when the level opens. The SMC
  // overrides that JTAG_IC_RESET_SMC_GATE selects take stap_smc, each SEP override takes
  // stap_sep, and the external slice takes the levels of JTAG_IC_RESET_EXT_GATE.
  //
  // Connect each level from an off-scan flop that a primary reset sets to closed with no clock
  // edge. The gate adds no flop and no synchronizer: an override must act while a debug clock
  // stop holds the PLL clocks. Each gated bit is the AND of one TCK bit and one inverted level,
  // so a change of one input changes it once. A level change at the time of a TDR update, or a
  // primary reset while .val moves, can change the select while .val moves: a runt pulse is then
  // possible on that reset, only while its override is in effect. A level input that is constant
  // 0 (in smu, each level with CFG.SEP at 0) keeps its gate open.
  logic                                     ic_reset_smc_closed;
  logic                                     ic_reset_sep_closed;
  logic                                     ic_reset_ext_closed;
  logic [$bits(jtag_ic_reset_smc_o.ovrd)-1:0]  ic_reset_smc_off;

  assign ic_reset_smc_closed = dbg_disable_i.stap_smc;
  assign ic_reset_sep_closed = dbg_disable_i.stap_sep;
  assign ic_reset_ext_closed = |(dbg_disable_i & JTAG_IC_RESET_EXT_GATE);
  assign ic_reset_smc_off    = JTAG_IC_RESET_SMC_GATE.ovrd &
                               {$bits(ic_reset_smc_off){ic_reset_smc_closed}};

  always_comb begin
    jtag_ic_reset_smc_o      = ic_reset_smc_ungated;
    jtag_ic_reset_smc_o.ovrd = ic_reset_smc_ungated.ovrd & ~ic_reset_smc_off;
    jtag_ic_reset_sep_o      = ic_reset_sep_ungated;
    jtag_ic_reset_sep_o.ovrd = ic_reset_sep_ungated.ovrd &
                               ~{$bits(jtag_ic_reset_sep_o.ovrd){ic_reset_sep_closed}};
    jtag_ic_reset_ext_o      = ic_reset_ext_ungated;
    jtag_ic_reset_ext_o.ovrd = ic_reset_ext_ungated.ovrd &
                               ~{$bits(jtag_ic_reset_ext_o.ovrd){ic_reset_ext_closed}};
  end

  // Without the TAP of the DTP, the SEP DMI reaches the SEP core only while stap_sep is open.
  // This adds to the stap_sep gate of the external JTAG block and does not replace it.
  assign sep_dmi_core_enable_o = JtagEnable || !dbg_disable_i.stap_sep;

  // Build warnings for an external JTAG block with no SEP, for an external IC_RESET slice gate
  // that selects no level that can close (the two OTP bridge levels are always 0), and for an
  // SMC slice type with fields but no gated override, from each tool that does not define
  // SYNTHESIS and from Verilator. yosys-slang defines SYNTHESIS and cannot elaborate $warning.
`ifndef SYNTHESIS
  `define DTP_IC_RESET_GATE_WARN
`elsif VERILATOR
  `define DTP_IC_RESET_GATE_WARN
`endif
`ifdef DTP_IC_RESET_GATE_WARN
  if (!JtagEnable && !JTAG_SEP_DBG_ENABLE[0]) begin : gen_ext_jtag_no_sep_warn
    $warning(
        "dtp: JTAG_ENABLE and JTAG_SEP_DBG_ENABLE are 0; with no SEP, no lifecycle level gates the external JTAG block"
    );
  end
  localparam sep_lifecycle_ctrl_pkg::dbg_disable_t IcResetExtClosableLevels = '{
      smc_otp_jtag2axi: 1'b0,
      sep_otp_jtag2axi: 1'b0,
      default: 1'b1
  };
  if (JtagEnable && JTAG_IC_RESET_EXT_ENABLE &&
      ((JTAG_IC_RESET_EXT_GATE & IcResetExtClosableLevels) == '0))
  begin : gen_ic_reset_ext_no_gate_warn
    $warning("dtp: JTAG_IC_RESET_EXT_GATE selects no level that closes jtag_ic_reset_ext_o.ovrd");
  end
  if (JTAG_SEP_DBG_ENABLE[0] &&
      (type(ic_reset_smc_t) != type(jtag_tap_pkg::jtag_ic_reset_default_t)) &&
      (JTAG_IC_RESET_SMC_GATE.ovrd == '0))
  begin : gen_ic_reset_smc_no_gate_warn
    $warning("dtp: JTAG_IC_RESET_SMC_GATE is all zero; no level closes the SMC IC_RESET overrides");
  end
  `undef DTP_IC_RESET_GATE_WARN
`endif

  //--------------------------------------------------------------------------
  // Cross Trigger Network Instantiation
  //--------------------------------------------------------------------------

  cross_trigger_network #(
    .NUM_CTP          (XTRIG_NUM_CTP),
    .NUM_INT_CT       (XTRIG_NUM_INT_CT),
    .NUM_CLK_STOP_REQ (XTRIG_NUM_CLK_STOP_REQ),
    .INT_CT_MODE      (XTRIG_INT_CT_MODE),
    .axil_req_t       (xtrig_axil_req_t),
    .axil_resp_t      (xtrig_axil_resp_t)
  ) u_cross_trigger_network (
    .clk_i               (clk_i),
    .clk_xtrig_i         (clk_xtrig_i),
    .rst_ni              (rst_n_i),

    // AXI-Lite CSR interface
    .axil_req_i          (axil_xtrig_req_i),
    .axil_resp_o         (axil_xtrig_resp_o),

    // Clock stop control
    .clk_stop_req_i      (xtrig_clk_stop_req_i),
    .jtag_clock_stop_i   (jtag_clock_stop),
    .stop_clks_o         (stop_clks_o),
    .cla_clock_stop_o    (cla_clock_stop),

    // Internal cross trigger interface
    .ctm_src_req_o       (xtrig_ctm_src_req_o),
    .ctm_src_ack_i       (xtrig_ctm_src_ack_i),
    .ctm_dst_req_i       (xtrig_ctm_dst_req_i),
    .ctm_dst_ack_o       (xtrig_ctm_dst_ack_o),

    // External CTP GPIO interface - CT_Req_out
    .ctp_req_out_dout_o    (xtrig_ctp_req_out_dout_o),
    .ctp_req_out_dout_en_o (xtrig_ctp_req_out_dout_en_o),
    .ctp_req_out_din_i     (xtrig_ctp_req_out_din_i),
    .ctp_req_out_din_en_o  (xtrig_ctp_req_out_din_en_o),

    // External CTP GPIO interface - CT_Req_in
    .ctp_req_in_dout_o     (xtrig_ctp_req_in_dout_o),
    .ctp_req_in_dout_en_o  (xtrig_ctp_req_in_dout_en_o),
    .ctp_req_in_din_i      (xtrig_ctp_req_in_din_i),
    .ctp_req_in_din_en_o   (xtrig_ctp_req_in_din_en_o),

    // External CTP GPIO interface - CT_Ack_in
    .ctp_ack_in_dout_o     (xtrig_ctp_ack_in_dout_o),
    .ctp_ack_in_dout_en_o  (xtrig_ctp_ack_in_dout_en_o),
    .ctp_ack_in_din_i      (xtrig_ctp_ack_in_din_i),
    .ctp_ack_in_din_en_o   (xtrig_ctp_ack_in_din_en_o),

    // External CTP GPIO interface - CT_Ack_out
    .ctp_ack_out_dout_o    (xtrig_ctp_ack_out_dout_o),
    .ctp_ack_out_dout_en_o (xtrig_ctp_ack_out_dout_en_o),
    .ctp_ack_out_din_i     (xtrig_ctp_ack_out_din_i),
    .ctp_ack_out_din_en_o  (xtrig_ctp_ack_out_din_en_o)
  );

endmodule
