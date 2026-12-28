// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//==================================================
// smu_wrapper VCS toggle exclusions, applied with -elfile at report time.
// Format Version: 2
// ExclMode: default
//
// Generated from urg's `-dump full_exclusions tgl` template of the merged
// database; regenerate rather than edit. README.md beside this file states what each class
// drops and why; the ANNOTATION before each class repeats the reason.
//==================================================

CHECKSUM: "2930932474 3844207666"
MODULE: smu_wrapper

ANNOTATION: "SMU-WRAPPER-TGL-AXI-USER: AXI user sideband words on the crossbar's inbound and outbound ports. The SMU neither reads nor writes them; the crossbar carries them beside the channel unchanged, so their bits toggle only when a master or the bench varies a field nothing in the SMU consumes."
Toggle smu_axi_in_req_i.ar.user "logic smu_axi_in_req_i.ar.user[11:0]"
Toggle smu_axi_in_req_i.w.user "logic smu_axi_in_req_i.w.user[11:0]"
Toggle smu_axi_in_req_i.aw.user "logic smu_axi_in_req_i.aw.user[11:0]"
Toggle smu_axi_in_resp_o.r.user "logic smu_axi_in_resp_o.r.user[11:0]"
Toggle smu_axi_in_resp_o.b.user "logic smu_axi_in_resp_o.b.user[11:0]"
Toggle smu_axi_out_req_o.ar.user "logic smu_axi_out_req_o.ar.user[11:0]"
Toggle smu_axi_out_req_o.w.user "logic smu_axi_out_req_o.w.user[11:0]"
Toggle smu_axi_out_req_o.aw.user "logic smu_axi_out_req_o.aw.user[11:0]"
Toggle smu_axi_out_resp_i.r.user "logic smu_axi_out_resp_i.r.user[11:0]"
Toggle smu_axi_out_resp_i.b.user "logic smu_axi_out_resp_i.b.user[11:0]"

ANNOTATION: "SMU-WRAPPER-TGL-AXI-DATA: AXI write data, write strobe and read data words. The crossbar decodes addresses and converts ids but passes the data path through untouched, so per-bit toggle of these words measures the payload the SMC, SEP and bench masters chose, which their own benches grade. Address and id words stay graded: the SMU decodes the one and remaps the other."
Toggle smu_axi_in_req_i.w.strb "logic smu_axi_in_req_i.w.strb[7:0]"
Toggle smu_axi_in_req_i.w.data "logic smu_axi_in_req_i.w.data[63:0]"
Toggle smu_axi_in_resp_o.r.data "logic smu_axi_in_resp_o.r.data[63:0]"
Toggle smu_axi_out_req_o.w.strb "logic smu_axi_out_req_o.w.strb[7:0]"
Toggle smu_axi_out_req_o.w.data "logic smu_axi_out_req_o.w.data[63:0]"
Toggle smu_axi_out_resp_i.r.data "logic smu_axi_out_resp_i.r.data[63:0]"

ANNOTATION: "SMU-WRAPPER-TGL-ATB-PAYLOAD: ATB data and id words of the telemetry receivers. The receivers are SMC peripherals graded on the SMC bench; the wrapper passes the words through."
Toggle telemetry_atdata_i "logic [2:0][7:0]telemetry_atdata_i"
Toggle telemetry_atid_i "logic [2:0][6:0]telemetry_atid_i"

ANNOTATION: "SMU-WRAPPER-TGL-DFT: DFT pins. Functional simulation holds them at their functional value; scan insertion and scan-mode reset bypass are not exercised on this bench."
Toggle test_en_i "logic test_en_i"
Toggle scan_rst_ni "logic scan_rst_ni"

ANNOTATION: "SMU-WRAPPER-TGL-RTL-CONSTANT: an output the SMU drives from a constant in this composition: the LSIO interface select follows a fixed SPI enable. No stimulus can move it; -cm_noconst does not drop it because the constant is assigned inside the SMU rather than at the port."
Toggle lsio_interface_select_o "logic lsio_interface_select_o[64:0]"

ANNOTATION: "SMU-WRAPPER-TGL-UNION-ALIAS: the `locks` and `fields` views of the eFuse shadow map. `efuse_map_t` is a packed union, so urg lists the same 8192 flops three times; the `values` view stays graded and carries every bit once."
Toggle smc_shadow_regs_o.locks.reserved "logic smc_shadow_regs_o.locks.reserved[8127:0]"
Toggle smc_shadow_regs_o.fields.jtag_public_identity.value "logic smc_shadow_regs_o.fields.jtag_public_identity.value[255:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[0].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[0].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[1].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[1].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[2].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[2].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[3].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[3].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[4].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[4].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[5].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[5].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[6].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[6].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[7].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[7].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.i2c_i3c_id[8].interface_id "logic smc_shadow_regs_o.fields.i2c_i3c_id[8].interface_id[63:0]"
Toggle smc_shadow_regs_o.fields.smc_config.rom_flip_endianness "logic smc_shadow_regs_o.fields.smc_config.rom_flip_endianness[0:0]"
Toggle smc_shadow_regs_o.fields.smc_config.config_rsvd_low "logic smc_shadow_regs_o.fields.smc_config.config_rsvd_low[5:0]"
Toggle smc_shadow_regs_o.fields.smc_config.sram_auto_zero_disable "logic smc_shadow_regs_o.fields.smc_config.sram_auto_zero_disable[0:0]"
Toggle smc_shadow_regs_o.fields.smc_config.config_rsvd_mid "logic smc_shadow_regs_o.fields.smc_config.config_rsvd_mid[6:0]"
Toggle smc_shadow_regs_o.fields.smc_config.dft_ignore_error "logic smc_shadow_regs_o.fields.smc_config.dft_ignore_error[0:0]"
Toggle smc_shadow_regs_o.fields.smc_config.config_rsvd_high "logic smc_shadow_regs_o.fields.smc_config.config_rsvd_high[47:0]"
Toggle smc_shadow_regs_o.fields.occp_transport_timeout.timeout "logic smc_shadow_regs_o.fields.occp_transport_timeout.timeout[31:0]"
Toggle smc_shadow_regs_o.fields.occp_transport_timeout.timeout_rsvd "logic smc_shadow_regs_o.fields.occp_transport_timeout.timeout_rsvd[31:0]"
Toggle smc_shadow_regs_o.fields.spare[0].rsvd "logic smc_shadow_regs_o.fields.spare[0].rsvd[255:0]"
Toggle smc_shadow_regs_o.fields.spare[1].rsvd "logic smc_shadow_regs_o.fields.spare[1].rsvd[255:0]"
Toggle smc_shadow_regs_o.fields.spare[2].rsvd "logic smc_shadow_regs_o.fields.spare[2].rsvd[255:0]"

ANNOTATION: "SMU-WRAPPER-TGL-SEP-OWNED: SEP passthroughs with no wrapper-level observable on this bench: the SEP CPU trace needs SEP firmware, the lockstep pair is inert without RV_LOCKSTEP_ENABLE, the SEP external interrupts and entropy sample clock terminate inside the SEP, and the lifecycle signal-integrity error needs a fault injected inside it. The SEP bench grades each of them."
Toggle lc_sigint_err_o "logic lc_sigint_err_o"
Toggle entropy_rosc_sample_clk_i "logic entropy_rosc_sample_clk_i"
Toggle sep_cpu_trace_o.trace_rv_i_tval_ip "logic sep_cpu_trace_o.trace_rv_i_tval_ip[31:0]"
Toggle sep_cpu_trace_o.trace_rv_i_interrupt_ip "logic sep_cpu_trace_o.trace_rv_i_interrupt_ip"
Toggle sep_cpu_trace_o.trace_rv_i_ecause_ip "logic sep_cpu_trace_o.trace_rv_i_ecause_ip[4:0]"
Toggle sep_cpu_trace_o.trace_rv_i_exception_ip "logic sep_cpu_trace_o.trace_rv_i_exception_ip"
Toggle sep_cpu_trace_o.trace_rv_i_address_ip "logic sep_cpu_trace_o.trace_rv_i_address_ip[31:0]"
Toggle sep_cpu_trace_o.trace_rv_i_insn_ip "logic sep_cpu_trace_o.trace_rv_i_insn_ip[31:0]"
Toggle sep_cpu_trace_o.trace_rv_i_valid_ip "logic sep_cpu_trace_o.trace_rv_i_valid_ip"
Toggle sep_lockstep_ctrl_i.err_injection_en "logic sep_lockstep_ctrl_i.err_injection_en"
Toggle sep_lockstep_ctrl_i.disable_corruption_detection "logic sep_lockstep_ctrl_i.disable_corruption_detection"
Toggle sep_lockstep_status_o.corruption_detected "logic sep_lockstep_status_o.corruption_detected"
Toggle sep_ext_interrupts_i "net sep_ext_interrupts_i[211:0]"

ANNOTATION: "SMU-WRAPPER-TGL-REGISTER-WIDTH: sep_cpu_ctrl SEP_REGION_SIZE carries its size in bits [31:0] and reserves [63:32] (the generated register description), so the 56-bit port is that field zero-extended and bits [55:32] cannot move. Retired by SEP_REGION_SIZE.size widening past bit 31."
Toggle sep_region_size_o [55:32] "logic sep_region_size_o[55:0]"

ANNOTATION: "SMU-WRAPPER-TGL-REGISTER-FIXED: sep_cpu_ctrl SEP_REGION_SIZE.size is read-only (sw = r, hw = r) with reset value 0x0100_0000 (hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl; hw/sys/sep/doc/fabric.adoc, Address Remapping: read-only at 16 MiB), so bits [31:0] of the port are a constant and no stimulus moves them. Retired by SEP_REGION_SIZE.size becoming software-writable."
Toggle sep_region_size_o [31:0] "logic sep_region_size_o[55:0]"
