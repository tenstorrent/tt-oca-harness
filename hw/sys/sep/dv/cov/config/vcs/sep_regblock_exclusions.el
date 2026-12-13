// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//==================================================
// SEP VCS coverage exclusions -- PeakRDL regblock literal ties and the
// response ports that carry them.
// Format Version: 2
// ExclMode: default
//
// Scope: the cocotb VCS elaboration of sep_uvm_top, target `default`.
// Do not merge a `rom_boot` target run against this file.
//
// A1 NO-STALL applies only to a regblock whose generated cpuif hardwires
// cpuif_req_stall_rd/cpuif_req_stall_wr to '0 ("Read & write latencies are
// balanced. Stalls not required", e.g. sep_scratch_reg.sv). A1 IS NOT APPLIED
// to a block with external registers, where the generator drives stall from
// external_pending (efuse_mmr_reg.sv, entropy_source_reg.sv, km_kpv_reg.sv):
// there the stall moves.
//
// A2 NO-ERROR applies ONLY to the register spaces that decode no error. Their
// decode always_comb sets is_valid_addr='1 and is_valid_rw='1 with the
// generator's own comments "No valid address check" / "No valid RW check",
// then decoded_err='0, cpuif_wr_err='0, readback_err='0 and
// cpuif_rd_err=readback_err (e.g. filter_ctrl_reg.sv). With the response
// buffer never loading a 1, s_axil_bresp/s_axil_rresp hold 2'b00 OKAY.
//
// A2 does not hold for the *_wrapper_key_reg blocks or the KM
// km_csr/km_drbg_sampler/km_mailbox_* blocks. Those blocks decode errors:
//   decoded_err = (~is_valid_addr | (is_valid_addr & ~is_valid_rw)) & decoded_req
//   and cpuif_wr_err / readback_err follow decoded_err
//   (e.g. aes_wrapper_key_reg.sv, abr_wrapper_key_reg.sv)
// Their SLVERR is reachable by an out-of-window or wrong-direction access on
// the KM private key bus, so they are not listed.
//
// Other literal ties in generated regblocks:
//   - sep_cpu_ctrl_reg load_next nets that the generator assigns '1 in both
//     arms.
//   - A reserved field that the generator assigns 1'h0 (sep_cpu_ctrl_reg
//     SEP_NMI_VEC.rsvd).
//   - sep_scratch_reg address bits [2:0] and data bits [63:32], which its
//     cpuif builds from literal zeros.
//   - The *_wrapper_key_reg decoded_addr and rd_mux_addr bits [1:0], which
//     the cpuif builds from literal zeros.
//
// efuse_shim_ctrl_reg sets is_valid_addr only below its end, and the OTP JTAG
// AXI-Lite port reaches it unfiltered, so its SLVERR response can occur. Only
// resp bit 0 is listed, because the generator drives the response to 2'b00 or
// 2'b10. The same holds one level up for bit 0 of the fuse_bank_ctrl_resp_o
// B/R resp outputs of the efuse_interface_shim instance. Only the shim outputs
// are listed. The copies of this response inside u_sep come in through an
// integrator input port, so they stay graded.
//
// SEP returns SLVERR from the fabric -- the prim_axil_addr_demux miss
// responders, the locked-filter error slaves (u_err_slv in sep_system_csr.sv),
// the axi_filter datapath and the xbar decode error slave -- and
// sep_axi_map_refuse_test grades those. The sep_scratch_reg, sep_reset_ctrl_reg,
// sep_cpu_ctrl_reg, sep_lifecycle_ctrl_reg, efuse_interface_ctrl_reg,
// efuse_mmr_reg and entropy_source_reg blocks check the address and answer
// SLVERR past their registers, so their error nets are not listed. This file
// does not waive them.
//==================================================


CHECKSUM: "445616473 69584208"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:220-221), so neither net presents a second value for any access this slave can see."
MODULE: sep_scratch_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "1043053348 505591455"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:221-222), so neither net presents a second value for any access this slave can see."
MODULE: sep_cpu_ctrl_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "3739571501 4239033388"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/sys/sep/regs/gen/sv/blocks/sep_reset_ctrl_reg.sv:220-221), so neither net presents a second value for any access this slave can see."
MODULE: sep_reset_ctrl_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "2808571631 3930243755"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:220-221; hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:221-222), so neither net presents a second value for any access this slave can see. SEP-REGBLOCK-A2-NOERROR: this register space decodes no error condition (is_valid_addr and is_valid_rw are constant 1, decoded_err is zero: alias_remap_reg.sv:247-252, filter_ctrl_reg.sv:246-251), so cpuif_rd_err/cpuif_wr_err/readback_err stay low (cpuif_wr_err and readback_err are '0 at alias_remap_reg.sv:445, :473 and filter_ctrl_reg.sv:596, :630) and the AXI-Lite response holds 2-bit-zero OKAY."
MODULE: alias_remap_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "476930421 3790533153"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:220-221 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-A2-NOERROR: :249-250 set decoded_err only for cpuif_addr >= 4'h8, and cpuif_wr_err (:345), readback_err (:366) and cpuif_rd_err (:371) copy it. cpuif_addr is {axil_araddr[3], 3'b0} or {axil_awaddr[3], 3'b0} (:137, :142, :147), and every SEP instance ties address bit 3 to 0 (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:336, :347, :404, :415), so decoded_err stays 0 and the AXI-Lite response holds 2'b00. NOT waived: the OKAY response and the response handshake."
MODULE: output_remap_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "1640343803 534567824"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:220-221; hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:221-222), so neither net presents a second value for any access this slave can see. SEP-REGBLOCK-A2-NOERROR: this register space decodes no error condition (is_valid_addr and is_valid_rw are constant 1, decoded_err is zero: alias_remap_reg.sv:247-252, filter_ctrl_reg.sv:246-251), so cpuif_rd_err/cpuif_wr_err/readback_err stay low (cpuif_wr_err and readback_err are '0 at alias_remap_reg.sv:445, :473 and filter_ctrl_reg.sv:596, :630) and the AXI-Lite response holds 2-bit-zero OKAY."
MODULE: filter_ctrl_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "2056029382 4040771444"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/sys/sep/regs/gen/sv/blocks/sep_lifecycle_ctrl_reg.sv:221-222), so neither net presents a second value for any access this slave can see."
MODULE: sep_lifecycle_ctrl_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "4184193733 1634858809"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/aes_wrapper_key_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: aes_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "186011035 1480113493"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/otbn_wrapper_key_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: otbn_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "2576973593 1634858809"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/hmac_wrapper_key_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: hmac_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "374592714 1634858809"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/kmac_wrapper_key_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: kmac_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "2439617002 4006410092"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/abr_wrapper_key_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: abr_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "2500306553 756221434"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:83-84), so neither net presents a second value for any access this slave can see."
MODULE: efuse_interface_ctrl_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "4139518191 3636628729"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/ip/efuse/dv/models/regs/gen/sv/efuse_shim_ctrl_reg.sv:220-221 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-RESP-BIT0: :208-214 drive s_axil_bresp and s_axil_rresp only to 2'b10 or 2'b00, so resp bit 0 holds 0. NOT waived: resp bit 1 and cpuif_rd_err, cpuif_wr_err, decoded_err and readback_err, which an access at offset 4 sets (:247-248)."
MODULE: efuse_shim_ctrl_reg
Toggle s_axil_bresp [0] "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp [0] "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "3179974736 4110010268"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_csr_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "1136460664 47713360"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/km_drbg_sampler_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_drbg_sampler_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "351320961 937785337"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_mailbox_km_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "1039206089 2341391165"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero (hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:221-222), so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_mailbox_sep_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"


CHECKSUM: "1640343803 2326277839"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:596,630 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:210-211 cannot execute. NOT waived: the OKAY arm and the rest of the response path."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "1640343803 363877172"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:596,630 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:210-211 cannot execute. NOT waived: the OKAY arm (axil_resp_buffer_err = 0)."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "476930421 2979237983"
MODULE: output_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:249-250 set decoded_err only for cpuif_addr >= 4'h8, and cpuif_wr_err (:345) and cpuif_rd_err (:366, :371) copy it. cpuif_addr is {axil_araddr[3], 3'b0} or {axil_awaddr[3], 3'b0} (:137, :142, :147), and every SEP instance ties address bit 3 to 0 (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:336, :347, :404, :415). These are the only loads of axil_resp_buffer_err (:166, :176, :181), so the SLVERR statements at :209-210 never execute. NOT waived: the OKAY arm and the rest of the response path."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "476930421 1795492639"
MODULE: output_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:249-250 set decoded_err only for cpuif_addr >= 4'h8, and cpuif_wr_err (:345) and cpuif_rd_err (:366, :371) copy it. cpuif_addr is {axil_araddr[3], 3'b0} or {axil_awaddr[3], 3'b0} (:137, :142, :147), and every SEP instance ties address bit 3 to 0 (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:336, :347, :404, :415). These are the only loads of axil_resp_buffer_err (:166, :176, :181), so the true arm of the branch at :208 never executes. NOT waived: the false (OKAY) arm of that branch."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "2808571631 3811330331"
MODULE: alias_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:445,473 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:209-210 cannot execute. NOT waived: the OKAY arm and the rest of the response path."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "2808571631 1297930971"
MODULE: alias_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:445,473 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:209-210 cannot execute. NOT waived: the OKAY arm (axil_resp_buffer_err = 0)."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "1043053348 505591455"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-LOADNEXT-CONST: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:1052/1055, :1333/1336, :1359/1362, :1385/1388, :1411/1414, :1437/1440, :1463/1466, :1489/1492 and :1515/1518 assign load_next_c = '1 in both arms, so these load_next nets hold 1. NOT waived: the next and value nets of these fields, and load_next of every field whose arms differ."
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.wdt.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.wdt.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.edn.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.edn.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.csrng.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.csrng.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.otbn.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.otbn.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.kmac.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.kmac.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.hmac.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.hmac.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.aes.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.aes.load_next"
Toggle field_combo.DMA_BUS_ERR_CLEAR.clr.load_next "logic field_combo.DMA_BUS_ERR_CLEAR.clr.load_next"
Toggle field_combo.TIMEOUT_CLEAR.reserved.load_next "logic field_combo.TIMEOUT_CLEAR.reserved.load_next"

CHECKSUM: "1043053348 505591455"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-NMIVEC-RSVD: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:1209 assigns hwif_out.SEP_NMI_VEC.rsvd.value = 1'h0. NOT waived: hwif_out.SEP_NMI_VEC.nmi_vec.value and the SEP_NMI_VEC field storage."
Toggle hwif_out.SEP_NMI_VEC.rsvd.value "logic hwif_out.SEP_NMI_VEC.rsvd.value"

CHECKSUM: "1043053348 505591455"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-LOADNEXT-CONST: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:749 and :752 assign load_next_c = '1 in both arms, so REFERENCE_COUNTER load_next holds 1. NOT waived: REFERENCE_COUNTER next and value, which the hardware counter moves."
Toggle field_combo.REFERENCE_COUNTER.rc.load_next "logic field_combo.REFERENCE_COUNTER.rc.load_next"

CHECKSUM: "445616473 69584208"
MODULE: sep_scratch_reg
ANNOTATION: "SEP-REGBLOCK-SCRATCH-WIDTH: hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:137,142,147 build cpuif_addr as {axil_*addr[6:3],3'b0}, and :254 and :320 copy it, so cpuif_addr, decoded_addr and rd_mux_addr bits [2:0] hold 0; :327-333 start readback_data at 0 and load only bits [31:0] (:330), :339 copies it to cpuif_rd_data, and the response buffer (load at :177, reset '0 at :167) is the only source of s_axil_rdata (:207), so bits [63:32] hold 0. NOT waived: cpuif_addr[6:3] and data bits [31:0]."
Toggle s_axil_rdata [63:32] "logic s_axil_rdata[63:0]"
Toggle cpuif_addr [2:0] "logic cpuif_addr[6:0]"
Toggle cpuif_rd_data [63:32] "logic cpuif_rd_data[63:0]"
Toggle decoded_addr [2:0] "logic decoded_addr[6:0]"
Toggle rd_mux_addr [2:0] "logic rd_mux_addr[6:0]"
Toggle readback_data [63:32] "logic readback_data[63:0]"

CHECKSUM: "3716421305 1669649961"
INSTANCE: sep_uvm_top.u_dut.u_sep_ip_integration.u_efuse_interface_shim
ANNOTATION: "SEP-EFUSE-SHIM-RESP-OKAY: hw/ip/efuse/rtl/efuse_interface_shim.sv:91, :99 take the B/R resp from efuse_shim_ctrl_reg s_axil_bresp/s_axil_rresp, which hw/ip/efuse/dv/models/regs/gen/sv/efuse_shim_ctrl_reg.sv:208-214 drive only to 2'b00 or 2'b10, so resp bit 0 holds 0. NOT waived: resp bit 1 (SLVERR), the B/R valid, id and R data of fuse_bank_ctrl_resp_o, and the copies of this response inside u_sep."
Toggle fuse_bank_ctrl_resp_o.b.resp [0] "logic fuse_bank_ctrl_resp_o.b.resp[1:0]"
Toggle fuse_bank_ctrl_resp_o.r.resp [0] "logic fuse_bank_ctrl_resp_o.r.resp[1:0]"

CHECKSUM: "2439617002 4006410092"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_key_csr
ANNOTATION: "SEP-REGBLOCK-ALIGNED-ADDR: hw/ip/key_manager/regs/gen/sv/abr_wrapper_key_reg.sv:129,138,143,148 build cpuif_addr as '0 or {axil_*addr[10:2], 2'b0}, and :341 and :972 copy it to decoded_addr and rd_mux_addr, so bits [1:0] hold 0. NOT waived: decoded_addr and rd_mux_addr bits [10:2], which select the register."
Toggle decoded_addr [1:0] "logic decoded_addr[10:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[10:0]"

CHECKSUM: "4184193733 1634858809"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_aes_wrapper_s3c_scan.u_aes_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-ALIGNED-ADDR: hw/ip/key_manager/regs/gen/sv/aes_wrapper_key_reg.sv:129,138,143,148 build cpuif_addr as '0 or {axil_*addr[6:2], 2'b0}, and :265 and :402 copy it to decoded_addr and rd_mux_addr, so bits [1:0] hold 0. NOT waived: decoded_addr and rd_mux_addr bits [6:2], which select the register."
Toggle decoded_addr [1:0] "logic decoded_addr[6:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[6:0]"

CHECKSUM: "2576973593 1634858809"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_hmac_wrapper_s3c_scan.u_hmac_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-ALIGNED-ADDR: hw/ip/key_manager/regs/gen/sv/hmac_wrapper_key_reg.sv:129,138,143,148 build cpuif_addr as '0 or {axil_*addr[6:2], 2'b0}, and :265 and :402 copy it to decoded_addr and rd_mux_addr, so bits [1:0] hold 0. NOT waived: decoded_addr and rd_mux_addr bits [6:2], which select the register."
Toggle decoded_addr [1:0] "logic decoded_addr[6:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[6:0]"

CHECKSUM: "374592714 1634858809"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_kmac_wrapper_s3c_scan.u_kmac_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-ALIGNED-ADDR: hw/ip/key_manager/regs/gen/sv/kmac_wrapper_key_reg.sv:129,138,143,148 build cpuif_addr as '0 or {axil_*addr[6:2], 2'b0}, and :265 and :402 copy it to decoded_addr and rd_mux_addr, so bits [1:0] hold 0. NOT waived: decoded_addr and rd_mux_addr bits [6:2], which select the register."
Toggle decoded_addr [1:0] "logic decoded_addr[6:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[6:0]"

CHECKSUM: "351320961 937785337"
ANNOTATION: "SEP-KM-REG-ADDR-LSB: hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv:138,143,148 build cpuif_addr as {axil_*addr[N:2], 2'b0}; decoded_addr (:277) and rd_mux_addr (:890) copy it, so bits [1:0] hold 0. NOT waived: every upper address bit."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_km_regs
Toggle decoded_addr [1:0] "logic decoded_addr[4:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[4:0]"

CHECKSUM: "1039206089 2341391165"
ANNOTATION: "SEP-KM-REG-ADDR-LSB: hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:138,143,148 build cpuif_addr as {axil_*addr[N:2], 2'b0}; decoded_addr (:277) and rd_mux_addr (:890) copy it, so bits [1:0] hold 0. NOT waived: every upper address bit."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_sep_regs
Toggle cpuif_addr [1:0] "logic cpuif_addr[11:0]"
Toggle decoded_addr [1:0] "logic decoded_addr[11:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[11:0]"

CHECKSUM: "1452920855 423229379"
ANNOTATION: "SEP-KM-REG-ADDR-LSB: hw/ip/key_manager/regs/gen/sv/km_kpv_reg.sv:138,143,148 build cpuif_addr as {axil_*addr[N:2], 2'b0}; decoded_addr (:293) and rd_mux_addr (:606-611, through pending_rd_addr, which resets to '0 and loads decoded_addr) copy it, so bits [1:0] hold 0; hw/ip/key_manager/regs/gen/sv/km_kpv_reg.sv:374 drives KEY_ENTRY[i].addr from decoded_addr[5:0], so its bits [1:0] hold 0 too. NOT waived: every upper address bit."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kpv.u_km_kpv_reg
Toggle hwif_out.KEY_ENTRY[0].addr [1:0] "logic hwif_out.KEY_ENTRY[0].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[1].addr [1:0] "logic hwif_out.KEY_ENTRY[1].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[2].addr [1:0] "logic hwif_out.KEY_ENTRY[2].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[3].addr [1:0] "logic hwif_out.KEY_ENTRY[3].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[4].addr [1:0] "logic hwif_out.KEY_ENTRY[4].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[5].addr [1:0] "logic hwif_out.KEY_ENTRY[5].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[6].addr [1:0] "logic hwif_out.KEY_ENTRY[6].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[7].addr [1:0] "logic hwif_out.KEY_ENTRY[7].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[8].addr [1:0] "logic hwif_out.KEY_ENTRY[8].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[9].addr [1:0] "logic hwif_out.KEY_ENTRY[9].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[10].addr [1:0] "logic hwif_out.KEY_ENTRY[10].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[11].addr [1:0] "logic hwif_out.KEY_ENTRY[11].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[12].addr [1:0] "logic hwif_out.KEY_ENTRY[12].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[13].addr [1:0] "logic hwif_out.KEY_ENTRY[13].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[14].addr [1:0] "logic hwif_out.KEY_ENTRY[14].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[15].addr [1:0] "logic hwif_out.KEY_ENTRY[15].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[16].addr [1:0] "logic hwif_out.KEY_ENTRY[16].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[17].addr [1:0] "logic hwif_out.KEY_ENTRY[17].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[18].addr [1:0] "logic hwif_out.KEY_ENTRY[18].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[19].addr [1:0] "logic hwif_out.KEY_ENTRY[19].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[20].addr [1:0] "logic hwif_out.KEY_ENTRY[20].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[21].addr [1:0] "logic hwif_out.KEY_ENTRY[21].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[22].addr [1:0] "logic hwif_out.KEY_ENTRY[22].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[23].addr [1:0] "logic hwif_out.KEY_ENTRY[23].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[24].addr [1:0] "logic hwif_out.KEY_ENTRY[24].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[25].addr [1:0] "logic hwif_out.KEY_ENTRY[25].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[26].addr [1:0] "logic hwif_out.KEY_ENTRY[26].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[27].addr [1:0] "logic hwif_out.KEY_ENTRY[27].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[28].addr [1:0] "logic hwif_out.KEY_ENTRY[28].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[29].addr [1:0] "logic hwif_out.KEY_ENTRY[29].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[30].addr [1:0] "logic hwif_out.KEY_ENTRY[30].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[31].addr [1:0] "logic hwif_out.KEY_ENTRY[31].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[32].addr [1:0] "logic hwif_out.KEY_ENTRY[32].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[33].addr [1:0] "logic hwif_out.KEY_ENTRY[33].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[34].addr [1:0] "logic hwif_out.KEY_ENTRY[34].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[35].addr [1:0] "logic hwif_out.KEY_ENTRY[35].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[36].addr [1:0] "logic hwif_out.KEY_ENTRY[36].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[37].addr [1:0] "logic hwif_out.KEY_ENTRY[37].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[38].addr [1:0] "logic hwif_out.KEY_ENTRY[38].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[39].addr [1:0] "logic hwif_out.KEY_ENTRY[39].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[40].addr [1:0] "logic hwif_out.KEY_ENTRY[40].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[41].addr [1:0] "logic hwif_out.KEY_ENTRY[41].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[42].addr [1:0] "logic hwif_out.KEY_ENTRY[42].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[43].addr [1:0] "logic hwif_out.KEY_ENTRY[43].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[44].addr [1:0] "logic hwif_out.KEY_ENTRY[44].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[45].addr [1:0] "logic hwif_out.KEY_ENTRY[45].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[46].addr [1:0] "logic hwif_out.KEY_ENTRY[46].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[47].addr [1:0] "logic hwif_out.KEY_ENTRY[47].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[48].addr [1:0] "logic hwif_out.KEY_ENTRY[48].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[49].addr [1:0] "logic hwif_out.KEY_ENTRY[49].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[50].addr [1:0] "logic hwif_out.KEY_ENTRY[50].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[51].addr [1:0] "logic hwif_out.KEY_ENTRY[51].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[52].addr [1:0] "logic hwif_out.KEY_ENTRY[52].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[53].addr [1:0] "logic hwif_out.KEY_ENTRY[53].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[54].addr [1:0] "logic hwif_out.KEY_ENTRY[54].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[55].addr [1:0] "logic hwif_out.KEY_ENTRY[55].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[56].addr [1:0] "logic hwif_out.KEY_ENTRY[56].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[57].addr [1:0] "logic hwif_out.KEY_ENTRY[57].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[58].addr [1:0] "logic hwif_out.KEY_ENTRY[58].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[59].addr [1:0] "logic hwif_out.KEY_ENTRY[59].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[60].addr [1:0] "logic hwif_out.KEY_ENTRY[60].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[61].addr [1:0] "logic hwif_out.KEY_ENTRY[61].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[62].addr [1:0] "logic hwif_out.KEY_ENTRY[62].addr[5:0]"
Toggle hwif_out.KEY_ENTRY[63].addr [1:0] "logic hwif_out.KEY_ENTRY[63].addr[5:0]"
Toggle decoded_addr [1:0] "logic decoded_addr[12:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[12:0]"

CHECKSUM: "3179974736 4110010268"
ANNOTATION: "SEP-KM-REG-ADDR-LSB: hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:138,143,148 build cpuif_addr as {axil_*addr[N:2], 2'b0}; decoded_addr (:825) and rd_mux_addr (:3651) copy it, so bits [1:0] hold 0. NOT waived: every upper address bit."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kmcsr.u_km_csr_reg
Toggle decoded_addr [1:0] "logic decoded_addr[10:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[10:0]"

CHECKSUM: "1136460664 47713360"
ANNOTATION: "SEP-KM-REG-ADDR-LSB: hw/ip/key_manager/regs/gen/sv/km_drbg_sampler_reg.sv:138,143,148 build cpuif_addr as {axil_*addr[N:2], 2'b0}; decoded_addr (:265) and rd_mux_addr (:532) copy it, so bits [1:0] hold 0. NOT waived: every upper address bit."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler.u_reg
Toggle decoded_addr [1:0] "logic decoded_addr[3:0]"
Toggle rd_mux_addr [1:0] "logic rd_mux_addr[3:0]"

CHECKSUM: "351320961 148191721"
ANNOTATION: "SEP-KM-REG-CONST-LOAD: the generated field logic assigns load_next_c='1 in both arms (the SW-write arm and the '// HW Write' or '// singlepulse' else arm, e.g. hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2179-2184,2277-2281), so load_next holds 1 and the branch arm that leaves it 0 never takes. NOT waived: the field value nets, which stay graded."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_km_regs
Branch 8 "3091252989" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 38 "1642970732" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Toggle field_combo.KM_CTRL.flush.load_next "logic field_combo.KM_CTRL.flush.load_next"
Toggle field_combo.KM_WRITE_SEPARATOR.set.load_next "logic field_combo.KM_WRITE_SEPARATOR.set.load_next"

CHECKSUM: "1039206089 1103564498"
ANNOTATION: "SEP-KM-REG-CONST-LOAD: the generated field logic assigns load_next_c='1 in both arms (the SW-write arm and the '// HW Write' or '// singlepulse' else arm, e.g. hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2179-2184,2277-2281), so load_next holds 1 and the branch arm that leaves it 0 never takes. NOT waived: the field value nets, which stay graded."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_sep_regs
Branch 8 "2968365024" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 38 "709884506" "(~arst_n)" (2) "(~arst_n) 0,0"
Toggle field_combo.SEP_CTRL.flush.load_next "logic field_combo.SEP_CTRL.flush.load_next"
Toggle field_combo.SEP_WRITE_SEPARATOR.set.load_next "logic field_combo.SEP_WRITE_SEPARATOR.set.load_next"

CHECKSUM: "1452920855 3166492003"
ANNOTATION: "SEP-KM-REG-CONST-LOAD: the generated field logic assigns load_next_c='1 in both arms (the SW-write arm and the '// HW Write' or '// singlepulse' else arm, e.g. hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2179-2184,2277-2281), so load_next holds 1 and the branch arm that leaves it 0 never takes. NOT waived: the field value nets, which stay graded."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kpv.u_km_kpv_reg
Branch 8 "3896868124" "field_combo.KPV_SCRAMBLER_KEY.key.load_next" (1) "field_combo.KPV_SCRAMBLER_KEY.key.load_next 0"
Toggle field_combo.KPV_SCRAMBLER_KEY.key.load_next "logic field_combo.KPV_SCRAMBLER_KEY.key.load_next"

CHECKSUM: "3179974736 4254605598"
ANNOTATION: "SEP-KM-REG-CONST-LOAD: the generated field logic assigns load_next_c='1 in both arms (the SW-write arm and the '// HW Write' or '// singlepulse' else arm, e.g. hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2179-2184,2277-2281), so load_next holds 1 and the branch arm that leaves it 0 never takes. NOT waived: the field value nets, which stay graded."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kmcsr.u_km_csr_reg
Branch 56 "2122971659" "field_combo.SCRAMBLER_KEY.key.load_next" (1) "field_combo.SCRAMBLER_KEY.key.load_next 0"
Branch 58 "374453303" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 60 "4261550549" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 64 "2459090813" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 66 "1750393136" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 68 "1993321831" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 70 "2863487944" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 72 "477522053" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 74 "1947140422" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 76 "126305205" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 78 "135333616" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 80 "3910736688" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 82 "3445238439" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 84 "970421955" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 86 "2301968198" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 104 "3488173998" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 114 "3440797310" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 118 "215146481" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Toggle field_combo.TB_CMD_STATUS.status.load_next "logic field_combo.TB_CMD_STATUS.status.load_next"
Toggle field_combo.TB_CMD.cmd.load_next "logic field_combo.TB_CMD.cmd.load_next"
Toggle field_combo.VUART_TX.data_valid.load_next "logic field_combo.VUART_TX.data_valid.load_next"
Toggle field_combo.IRQ_SET.rom_access_violation_set.load_next "logic field_combo.IRQ_SET.rom_access_violation_set.load_next"
Toggle field_combo.IRQ_SET.exec_violation_set.load_next "logic field_combo.IRQ_SET.exec_violation_set.load_next"
Toggle field_combo.IRQ_SET.otp_sigint_set.load_next "logic field_combo.IRQ_SET.otp_sigint_set.load_next"
Toggle field_combo.IRQ_SET.otp_change_set.load_next "logic field_combo.IRQ_SET.otp_change_set.load_next"
Toggle field_combo.IRQ_SET.wipe_state_set.load_next "logic field_combo.IRQ_SET.wipe_state_set.load_next"
Toggle field_combo.IRQ_SET.drbg_err_set.load_next "logic field_combo.IRQ_SET.drbg_err_set.load_next"
Toggle field_combo.IRQ_SET.axi_decerr_set.load_next "logic field_combo.IRQ_SET.axi_decerr_set.load_next"
Toggle field_combo.IRQ_SET.axi_slverr_set.load_next "logic field_combo.IRQ_SET.axi_slverr_set.load_next"
Toggle field_combo.IRQ_SET.sram_write_lock_err_set.load_next "logic field_combo.IRQ_SET.sram_write_lock_err_set.load_next"
Toggle field_combo.IRQ_SET.rom_write_err_set.load_next "logic field_combo.IRQ_SET.rom_write_err_set.load_next"
Toggle field_combo.IRQ_SET.sram_parity_err_set.load_next "logic field_combo.IRQ_SET.sram_parity_err_set.load_next"
Toggle field_combo.IRQ_SET.rom_parity_err_set.load_next "logic field_combo.IRQ_SET.rom_parity_err_set.load_next"
Toggle field_combo.SCRAMBLER_CTRL.lock.load_next "logic field_combo.SCRAMBLER_CTRL.lock.load_next"
Toggle field_combo.SCRAMBLER_CTRL.enable.load_next "logic field_combo.SCRAMBLER_CTRL.enable.load_next"
Toggle field_combo.SCRAMBLER_KEY.key.load_next "logic field_combo.SCRAMBLER_KEY.key.load_next"

CHECKSUM: "1136460664 2291590634"
ANNOTATION: "SEP-KM-REG-CONST-LOAD: the generated field logic assigns load_next_c='1 in both arms (the SW-write arm and the '// HW Write' or '// singlepulse' else arm, e.g. hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2179-2184,2277-2281), so load_next holds 1 and the branch arm that leaves it 0 never takes. NOT waived: the field value nets, which stay graded."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler.u_reg
Branch 16 "2149819379" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Branch 18 "2057119175" "(~hwif_in.WARM_RST_N)" (2) "(~hwif_in.WARM_RST_N) 0,0"
Toggle field_combo.STATUS.count_good.load_next "logic field_combo.STATUS.count_good.load_next"
Toggle field_combo.STATUS.count_bad.load_next "logic field_combo.STATUS.count_bad.load_next"

CHECKSUM: "351320961 937785337"
ANNOTATION: "SEP-KM-MBOX-READ-DATA-ZERO: hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv:486 and hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:486 assign hwif_out.*_READ_DATA.data.value to literal 32'h0; hw/ip/key_manager/rtl/km_mailbox.sv carries it to km_hwif_out/sep_hwif_out unchanged. NOT waived: the FIFO read data path."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_km_regs
Toggle hwif_out.KM_READ_DATA.data.value [31:0] "logic hwif_out.KM_READ_DATA.data.value[31:0]"

CHECKSUM: "1039206089 2341391165"
ANNOTATION: "SEP-KM-MBOX-READ-DATA-ZERO: hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv:486 and hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:486 assign hwif_out.*_READ_DATA.data.value to literal 32'h0; hw/ip/key_manager/rtl/km_mailbox.sv carries it to km_hwif_out/sep_hwif_out unchanged. NOT waived: the FIFO read data path."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_sep_regs
Toggle hwif_out.SEP_READ_DATA.data.value [31:0] "logic hwif_out.SEP_READ_DATA.data.value[31:0]"

CHECKSUM: "1159941501 3447009668"
ANNOTATION: "SEP-KM-MBOX-READ-DATA-ZERO: hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv:486 and hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:486 assign hwif_out.*_READ_DATA.data.value to literal 32'h0; hw/ip/key_manager/rtl/km_mailbox.sv carries it to km_hwif_out/sep_hwif_out unchanged. NOT waived: the FIFO read data path."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox
Toggle sep_hwif_out.SEP_READ_DATA.data.value [31:0] "logic sep_hwif_out.SEP_READ_DATA.data.value[31:0]"
Toggle km_hwif_out.KM_READ_DATA.data.value [31:0] "logic km_hwif_out.KM_READ_DATA.data.value[31:0]"

CHECKSUM: "1452920855 3394669402"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kpv.u_km_kpv_reg
ANNOTATION: "SEP-KM-KPV-VALID-RW: in the generated decoder hw/ip/key_manager/regs/gen/sv/km_kpv_reg.sv:253-271 is_valid_addr and is_valid_rw are cleared together, and every term ORed into is_valid_addr (:258, :263, :267, :270) is ORed into is_valid_rw with the same expression (:259, :264, :268, :271). The two are equal, so (is_valid_addr & ~is_valid_rw) at :272 is 0. NOT waived: the ~is_valid_addr row, which carries the unmapped-address error."
Condition 29 "1868657471" "(((~is_valid_addr)) | (is_valid_addr & ((~is_valid_rw)))) 1 -1" (2 "01")
Condition 30 "2997617868" "(is_valid_addr & ((~is_valid_rw))) 1 -1" (3 "11")


CHECKSUM: "1136460664 2291590634"
ANNOTATION: "SEP-KM-REGBLK-ACK-ELSE: in the generated regblocks the response branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) (hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:174-180; lines 163-192 are the same in km_drbg_sampler_reg.sv, km_kpv_reg.sv and km_mailbox_km_reg.sv). The missed arm has both acks 0 inside a branch that needs one of them 1. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: branch 198 and every handshake condition and toggle of these regblocks. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler.u_reg
Branch 2 "2976454397" "(~hwif_in.WARM_RST_N)" (3) "(~hwif_in.WARM_RST_N) 0,1,0,0,-"

CHECKSUM: "3179974736 4254605598"
ANNOTATION: "SEP-KM-REGBLK-ACK-ELSE: in the generated regblocks the response branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) (hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:174-180; lines 163-192 are the same in km_drbg_sampler_reg.sv, km_kpv_reg.sv and km_mailbox_km_reg.sv). The missed arm has both acks 0 inside a branch that needs one of them 1. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: branch 198 and every handshake condition and toggle of these regblocks. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kmcsr.u_km_csr_reg
Branch 2 "2976454397" "(~hwif_in.WARM_RST_N)" (3) "(~hwif_in.WARM_RST_N) 0,1,0,0,-"

CHECKSUM: "1452920855 3166492003"
ANNOTATION: "SEP-KM-REGBLK-ACK-ELSE: in the generated regblocks the response branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) (hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:174-180; lines 163-192 are the same in km_drbg_sampler_reg.sv, km_kpv_reg.sv and km_mailbox_km_reg.sv). The missed arm has both acks 0 inside a branch that needs one of them 1. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: branch 198 and every handshake condition and toggle of these regblocks. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kpv.u_km_kpv_reg
Branch 3 "2976454397" "(~hwif_in.WARM_RST_N)" (3) "(~hwif_in.WARM_RST_N) 0,1,0,0,-"

CHECKSUM: "351320961 148191721"
ANNOTATION: "SEP-KM-REGBLK-ACK-ELSE: in the generated regblocks the response branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) (hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:174-180; lines 163-192 are the same in km_drbg_sampler_reg.sv, km_kpv_reg.sv and km_mailbox_km_reg.sv). The missed arm has both acks 0 inside a branch that needs one of them 1. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: branch 198 and every handshake condition and toggle of these regblocks. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_km_regs
Branch 2 "2976454397" "(~hwif_in.WARM_RST_N)" (3) "(~hwif_in.WARM_RST_N) 0,1,0,0,-"

CHECKSUM: "1452920855 3166492003"
ANNOTATION: "SEP-KM-KPV-EXT-ACK: the KPV regblock forms decoded_req_is_external as the OR of the KEY_ENTRY[i] strobes (hw/ip/key_manager/regs/gen/sv/km_kpv_reg.sv:256-257,273) and exports each strobe as KEY_ENTRY[i].req (:373,375). km_kpv returns rd_ack = req & ~req_is_wr and wr_ack = req & req_is_wr for every one of its 64 slots in the same cycle (hw/ip/key_manager/rtl/km_kpv.sv:64,141-142,333-343), and the regblock ORs them into external_wr_ack and external_rd_ack (km_kpv_reg.sv:573-578,589-594,599,646). So decoded_req_is_external & ~external_wr_ack & ~external_rd_ack (:281) is 0, external_pending stays at its reset 0 (:279), the stalls that copy it stay 0 (:223-227), and the stalled arms of branch :133 (:139,144,149) are never taken. Formal proof (SymbiYosys, abc pdr, unbounded), km_kpv with every input free and no assumption: ast_kpv_ext_acked, ast_kpv_extpend_zero, ast_kpv_stall_rd_zero and ast_kpv_stall_wr_zero PASS; the twins tw_kpv_warm_seen, tw_kpv_ext_req, tw_kpv_ext_rdack, tw_kpv_ext_wrack, tw_kpv_rd_arm1, tw_kpv_wr_arm and tw_kpv_rd_arm3 FAIL, and each trace replays the failure. NOT waived: the handshake conditions, toggles and branch 198 of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_km_kpv.sby, tasks ast_kpv_ext_acked, ast_kpv_extpend_zero, ast_kpv_stall_rd_zero, ast_kpv_stall_wr_zero, tw_kpv_warm_seen, tw_kpv_ext_req, tw_kpv_ext_rdack, tw_kpv_ext_wrack, tw_kpv_rd_arm1, tw_kpv_wr_arm, tw_kpv_rd_arm3."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kpv.u_km_kpv_reg
Branch 2 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 2 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 2 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"
Branch 6 "2820293129" "(~hwif_in.WARM_RST_N)" (1) "(~hwif_in.WARM_RST_N) 0,1,-"
Condition 812 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 812 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 813 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 814 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 814 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 815 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 816 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 816 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")
Condition 31 "1551733042" "(decoded_req_is_external & ((~external_wr_ack)) & ((~external_rd_ack))) 1 -1" (4 "111")
Block 76 "3464005221" "external_pending <= '1;"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle external_pending "logic external_pending"

CHECKSUM: "3179974736 4254605598"
ANNOTATION: "SEP-KM-CSR-SWLV-HWSET: km_csr drives SRAM_WRITE_LOCK_VIOLATION next = sram_write_lock_violation_region_i and hwset = |sram_write_lock_violation_region_i (hw/ip/key_manager/rtl/km_csr.sv:381-382). Every cycle with hwset 1 has next != 0, so the else if(next != '0) arm (hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2613) takes it and the else if(hwset) arm (:2616-2618) is never reached. NOT waived: the other arms of the branch at :2610."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_kmcsr.u_km_csr_reg
Branch 89 "3190549693" "(decoded_reg_strb.SRAM_WRITE_LOCK_VIOLATION && decoded_req_is_wr)" (2) "(decoded_reg_strb.SRAM_WRITE_LOCK_VIOLATION && decoded_req_is_wr) 0,0,1"
Block 498 "705384465" "next_c = '1;"

CHECKSUM: "1159941501 3447009668"
ANNOTATION: "SEP-KM-MBOX-FLUSH-NEXT: km_mailbox drives KM_CTRL.flush.next = km_flush_active ? 1'b0 : flush.value with km_flush_active = flush.value (hw/ip/key_manager/rtl/km_mailbox.sv:396-397,650), and SEP_CTRL.flush.next the same way (:413-414,651), so both next values are 0 for every flush value. They reach the regblocks unchanged (:315,640). NOT waived: the flush field value and its software write."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox
Toggle sep_hwif_in.SEP_CTRL.flush.next "logic sep_hwif_in.SEP_CTRL.flush.next"
Toggle km_hwif_in.KM_CTRL.flush.next "logic km_hwif_in.KM_CTRL.flush.next"

CHECKSUM: "351320961 937785337"
ANNOTATION: "SEP-KM-MBOX-FLUSH-NEXT: km_mailbox drives KM_CTRL.flush.next = km_flush_active ? 1'b0 : flush.value with km_flush_active = flush.value (hw/ip/key_manager/rtl/km_mailbox.sv:396-397,650), and SEP_CTRL.flush.next the same way (:413-414,651), so both next values are 0 for every flush value. They reach the regblocks unchanged (:315,640). NOT waived: the flush field value and its software write."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_km_regs
Toggle hwif_in.KM_CTRL.flush.next "logic hwif_in.KM_CTRL.flush.next"

CHECKSUM: "1039206089 2341391165"
ANNOTATION: "SEP-KM-MBOX-FLUSH-NEXT: km_mailbox drives KM_CTRL.flush.next = km_flush_active ? 1'b0 : flush.value with km_flush_active = flush.value (hw/ip/key_manager/rtl/km_mailbox.sv:396-397,650), and SEP_CTRL.flush.next the same way (:413-414,651), so both next values are 0 for every flush value. They reach the regblocks unchanged (:315,640). NOT waived: the flush field value and its software write."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_sep_regs
Toggle hwif_in.SEP_CTRL.flush.next "logic hwif_in.SEP_CTRL.flush.next"

CHECKSUM: "3739571501 2475273694"
ANNOTATION: "SEP-RSTCTRL-REGBLK-ACK-ELSE: in the generated SEP reset controller regblock the response branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) (hw/sys/sep/regs/gen/sv/blocks/sep_reset_ctrl_reg.sv:173-182). The missed arm has both acks 0 inside a branch that needs one of them 1. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the other arms of the branch at :163 and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_reset_ctrl.u_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "1039206089 1103564498"
ANNOTATION: "SEP-KM-REGBLK-ACK-ELSE: in the generated SEP-side mailbox regblock the response branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) (hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:164, :174-182). The missed arm has both acks 0 inside a branch that needs one of them 1, for any input and any initiator. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the other arms of the branch at :164 and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_sep_regs
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

// SEP-REGBLK-ACK-ELSE: PeakRDL AXI4-Lite response-buffer implicit else (MODULE blocks; every instance of each module is under the SEP scope).

CHECKSUM: "2439617002 691896667"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/key_manager/regs/gen/sv/abr_wrapper_key_reg.sv:174-183, in the always_ff at :163, branch at :164). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: abr_wrapper_key_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "4184193733 181542071"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/key_manager/regs/gen/sv/aes_wrapper_key_reg.sv:174-183, in the always_ff at :163, branch at :164). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: aes_wrapper_key_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "2808571631 1297930971"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:173-182, in the always_ff at :162, branch at :163). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: alias_remap_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "1640343803 363877172"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:174-183, in the always_ff at :163, branch at :164). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: filter_ctrl_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "2576973593 181542071"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/key_manager/regs/gen/sv/hmac_wrapper_key_reg.sv:174-183, in the always_ff at :163, branch at :164). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: hmac_wrapper_key_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "374592714 181542071"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/key_manager/regs/gen/sv/kmac_wrapper_key_reg.sv:174-183, in the always_ff at :163, branch at :164). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: kmac_wrapper_key_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "186011035 3865181858"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/key_manager/regs/gen/sv/otbn_wrapper_key_reg.sv:174-183, in the always_ff at :163, branch at :164). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: otbn_wrapper_key_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "476930421 1795492639"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:173-182, in the always_ff at :162, branch at :163). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: output_remap_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "1043053348 3341721594"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:174-183, in the always_ff at :163, branch at :164). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: sep_cpu_ctrl_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"

CHECKSUM: "445616473 3516621464"
ANNOTATION: "SEP-REGBLK-ACK-ELSE: in the generated regblock the response-buffer branch is if(cpuif_rd_ack || cpuif_wr_ack) with the inner if(cpuif_rd_ack) / else if(cpuif_wr_ack) and no else (hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:173-182, in the always_ff at :162, branch at :163). Inside the outer branch one of the two acks is 1, so the arm with both acks 0 inside it never runs. This is a same-cycle structural tie: the outer and inner conditions read the same two signals in the same block, and no input can make them differ. The same generated response branch is proven in the entropy_source regblock: SBY assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). NOT waived: the read-ack and write-ack arms, the reset arm, the read-pointer branch, and every handshake condition and toggle of this regblock. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
MODULE: sep_scratch_reg
Branch 2 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"
