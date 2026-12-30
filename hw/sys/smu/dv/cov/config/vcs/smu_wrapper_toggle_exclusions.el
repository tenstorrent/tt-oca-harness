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

ANNOTATION: "SMU-WRAPPER-TGL-AXI-USER: AXI user bits on the crossbar's inbound and outbound ports that nothing reads. AxUSER[3:0] is the source ID the SEP and SMC filters compare, so it stays graded. AxUSER[11:4] is reserved and the filters ignore it, and WUSER, BUSER and RUSER carry no defined attribute (doc/integrator/src/smu-composition.adoc 237-240). The crossbar carries the words beside the channel unchanged. Retired by a filter that compares the group ID, or a specification that gives one of these bits a meaning."
Toggle smu_axi_in_req_i.ar.user [11:4] "logic smu_axi_in_req_i.ar.user[11:0]"
Toggle smu_axi_in_req_i.w.user "logic smu_axi_in_req_i.w.user[11:0]"
Toggle smu_axi_in_req_i.aw.user [11:4] "logic smu_axi_in_req_i.aw.user[11:0]"
Toggle smu_axi_in_resp_o.r.user "logic smu_axi_in_resp_o.r.user[11:0]"
Toggle smu_axi_in_resp_o.b.user "logic smu_axi_in_resp_o.b.user[11:0]"
Toggle smu_axi_out_req_o.ar.user [11:4] "logic smu_axi_out_req_o.ar.user[11:0]"
Toggle smu_axi_out_req_o.w.user "logic smu_axi_out_req_o.w.user[11:0]"
Toggle smu_axi_out_req_o.aw.user [11:4] "logic smu_axi_out_req_o.aw.user[11:0]"
Toggle smu_axi_out_resp_i.r.user "logic smu_axi_out_resp_i.r.user[11:0]"
Toggle smu_axi_out_resp_i.b.user "logic smu_axi_out_resp_i.b.user[11:0]"

ANNOTATION: "SMU-WRAPPER-TGL-AXI-DATA: AXI write data, write strobe and read data words. The crossbar and the ID converters pass the data path through untouched, and no SMU logic reads or drives the words. That is the whole ground: this record names no test that grades them. Address and id words stay graded, because the SMU decodes the one and remaps the other. Retired by an SMU unit that inspects or rewrites data or strobe."
Toggle smu_axi_in_req_i.w.strb "logic smu_axi_in_req_i.w.strb[7:0]"
Toggle smu_axi_in_req_i.w.data "logic smu_axi_in_req_i.w.data[63:0]"
Toggle smu_axi_in_resp_o.r.data "logic smu_axi_in_resp_o.r.data[63:0]"
Toggle smu_axi_out_req_o.w.strb "logic smu_axi_out_req_o.w.strb[7:0]"
Toggle smu_axi_out_req_o.w.data "logic smu_axi_out_req_o.w.data[63:0]"
Toggle smu_axi_out_resp_i.r.data "logic smu_axi_out_resp_i.r.data[63:0]"

ANNOTATION: "SMU-WRAPPER-TGL-UNION-ALIAS: the `fields` view of the eFuse shadow map, except its lock and spare-tail fields, which stay graded. `efuse_map_t` is a packed union (smc_efuse_pkg.sv 151-155), so urg lists the same 2048 bits three times. The `values` view stays graded and carries every bit once. Retired by `efuse_map_t` ceasing to be a union."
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

ANNOTATION: "SMU-WRAPPER-TGL-SEP-OWNED: SEP passthroughs with no wrapper-level observable on this bench: trap cause bits [4:2] of the CPU trace move with traps that sep_tcm_ecc_cpu_trap_test compares on the SEP bench, address bit 0 of the trace is constant because the program counter is halfword aligned (el2_dec.sv 601), and the lockstep pair is inert without RV_LOCKSTEP_ENABLE. Retired by SMU logic consuming one of these nets, or a build with RV_LOCKSTEP_ENABLE."
Toggle sep_cpu_trace_o.trace_rv_i_ecause_ip [4:2] "logic sep_cpu_trace_o.trace_rv_i_ecause_ip[4:0]"
Toggle sep_cpu_trace_o.trace_rv_i_address_ip [0] "logic sep_cpu_trace_o.trace_rv_i_address_ip[31:0]"
Toggle sep_lockstep_ctrl_i.err_injection_en "logic sep_lockstep_ctrl_i.err_injection_en"
Toggle sep_lockstep_ctrl_i.disable_corruption_detection "logic sep_lockstep_ctrl_i.disable_corruption_detection"
Toggle sep_lockstep_status_o.corruption_detected "logic sep_lockstep_status_o.corruption_detected"

ANNOTATION: "SMU-WRAPPER-TGL-REGISTER-WIDTH: sep_cpu_ctrl SEP_REGION_SIZE carries its size in bits [31:0] and reserves [63:32] (the generated register description), so the 56-bit port is that field zero-extended and bits [55:32] cannot move. Retired by SEP_REGION_SIZE.size widening past bit 31."
Toggle sep_region_size_o [55:32] "logic sep_region_size_o[55:0]"

ANNOTATION: "SMU-WRAPPER-TGL-REGISTER-FIXED: sep_cpu_ctrl SEP_REGION_SIZE.size is read-only (sw = r, hw = r) with reset value 0x0100_0000 (hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl; hw/sys/sep/doc/fabric.adoc, Address Remapping: read-only at 16 MiB), so bits [31:0] of the port are a constant and no stimulus moves them. Retired by SEP_REGION_SIZE.size becoming software-writable."
Toggle sep_region_size_o [31:0] "logic sep_region_size_o[55:0]"
