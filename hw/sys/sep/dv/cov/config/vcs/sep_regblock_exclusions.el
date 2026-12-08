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
// A2 NO-ERROR applies to a register space whose error response cannot occur
// in SEP, for one of two reasons stated in each entry:
//   - The decode has no error condition: is_valid_addr='1 and is_valid_rw='1
//     ("No valid address check" / "No valid RW check"), so decoded_err='0
//     (e.g. alias_remap_reg.sv, filter_ctrl_reg.sv; sep_scratch_reg.sv sets
//     is_valid_addr='1 without the comment).
//   - The decode flags an address at or above the block end, but every SEP
//     instance receives only offsets below it: the upstream decode, a tied
//     address bit, or a burst refusal bounds the offset. Each entry cites
//     that bound (sep_cpu_ctrl_reg, sep_lifecycle_ctrl_reg, output_remap_reg,
//     efuse_interface_ctrl_reg, efuse_mmr_reg).
// With the response buffer never loading a 1, s_axil_bresp/s_axil_rresp hold
// 2'b00 OKAY. A block that can see an offset at or above its end returns
// SLVERR: sep_reset_ctrl_reg through a split burst, efuse_shim_ctrl_reg
// through an unfiltered port or a split 64-bit access, and entropy_source_reg
// through the 64-to-32 width converter. For sep_reset_ctrl_reg and
// efuse_shim_ctrl_reg only resp bit 0 is listed, because the generator drives
// the response to 2'b00 or 2'b10; entropy_source_reg has no A2 entry.
//
// The same A2 reasoning holds for an APB cpuif: s_apb_pslverr is
// cpuif_rd_err | cpuif_wr_err (efuse_interface_ctrl_reg.sv).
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
//
// Two non-regblock entries carry an A2 response one level up:
//   - efuse_token_processing apb_resp_o.pslverr, which is efuse_mmr_reg
//     s_apb_pslverr.
//   - Bit 0 of the fuse_bank_ctrl_resp_o B/R resp outputs of the
//     efuse_interface_shim instance, which come from efuse_shim_ctrl_reg. Only
//     the shim outputs are listed. The copies of this response inside u_sep
//     come in through an integrator input port, so they stay graded.
//
// SEP returns SLVERR from the fabric -- the AXI-Lite demux default slave
// (the sep_pkg::ERR_SLV leg, u_err_slv in sep_system_csr.sv), the axi_filter
// datapath and the xbar decode error slave -- and sep_axi_map_refuse_test
// grades those. This file does not waive them.
//==================================================


CHECKSUM: "3714861442 325599202"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. SEP-REGBLOCK-A2-NOERROR: this register space decodes no error condition (is_valid_addr and is_valid_rw are constant 1, decoded_err is zero), so cpuif_rd_err/cpuif_wr_err/readback_err stay low and the AXI-Lite response holds 2-bit-zero OKAY."
MODULE: sep_scratch_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "602191063 2073096279"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:221-222 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-A2-NOERROR: :347-348 set decoded_err only for cpuif_addr >= 13'h1008, and cpuif_wr_err (:1565), readback_err (:1688) and cpuif_rd_err (:1693) copy it. The only SEP instance (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:711) gets AXI-Lite requests only for [0x10A30000, 0x10A31008) (:194, :240; hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:246-247) as addr[12:0] of a 0x2000-aligned base (:716, :727), so decoded_err stays 0 and the AXI-Lite response holds 2'b00. NOT waived: the OKAY response and the response handshake."
MODULE: sep_cpu_ctrl_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "3746075860 3442232018"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/sys/sep/regs/gen/sv/blocks/sep_reset_ctrl_reg.sv:220-221 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-RESP-BIT0: :208-214 drive s_axil_bresp and s_axil_rresp only to 2'b10 or 2'b00, so resp bit 0 holds 0. NOT waived: resp bit 1 and cpuif_rd_err, cpuif_wr_err, decoded_err and readback_err, which an access at offset 8 sets (:247-248)."
MODULE: sep_reset_ctrl_reg
Toggle s_axil_bresp [0] "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp [0] "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "1089600213 3277739977"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. SEP-REGBLOCK-A2-NOERROR: this register space decodes no error condition (is_valid_addr and is_valid_rw are constant 1, decoded_err is zero), so cpuif_rd_err/cpuif_wr_err/readback_err stay low and the AXI-Lite response holds 2-bit-zero OKAY."
MODULE: alias_remap_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "1931972926 336826070"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:220-221 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-A2-NOERROR: :249-250 set decoded_err only for cpuif_addr >= 4'h8, and cpuif_wr_err (:345), readback_err (:366) and cpuif_rd_err (:371) copy it. cpuif_addr is {axil_araddr[3], 3'b0} or {axil_awaddr[3], 3'b0} (:137, :142, :147), and every SEP instance ties address bit 3 to 0 (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:391, :402, :459, :470), so decoded_err stays 0 and the AXI-Lite response holds 2'b00. NOT waived: the OKAY response and the response handshake."
MODULE: output_remap_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "2526737544 534567824"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. SEP-REGBLOCK-A2-NOERROR: this register space decodes no error condition (is_valid_addr and is_valid_rw are constant 1, decoded_err is zero), so cpuif_rd_err/cpuif_wr_err/readback_err stay low and the AXI-Lite response holds 2-bit-zero OKAY."
MODULE: filter_ctrl_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "1174471060 2756314957"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/sys/sep/regs/gen/sv/blocks/sep_lifecycle_ctrl_reg.sv:221-222 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-A2-NOERROR: :254-255 set decoded_err only for cpuif_addr >= 5'h18, and cpuif_wr_err (:470), readback_err (:500) and cpuif_rd_err (:505) copy it. The only SEP instance (hw/sys/sep/rtl/sep_lifecycle_ctrl.sv:215) takes addr[4:0] (:220, :231) of single-beat requests: hw/sys/sep/rtl/sep_crypto_axi_interconnect.sv:206-207 and :237-238 send every AxLEN != 0 to the error slave, and :221-222 and :252-253 select this leg only for [0x10918000, 0x10918018) (hw/sys/sep/rtl/sep_crypto_pkg.sv:58-65; hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:74-75), so decoded_err stays 0 and the AXI-Lite response holds 2'b00. NOT waived: the OKAY response and the response handshake."
MODULE: sep_lifecycle_ctrl_reg
Toggle s_axil_bresp "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"

CHECKSUM: "2125860950 1425039785"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: aes_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "536375817 2110593416"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: otbn_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "2468595266 1425039785"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: hmac_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "2634068924 1425039785"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: kmac_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "1094917889 2179785762"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: abr_wrapper_key_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "937729671 786261837"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:83-84 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-A2-NOERROR: :134-135 set decoded_err only for cpuif_addr >= 6'h24, and cpuif_wr_err (:625), readback_err (:683), cpuif_rd_err (:688) and s_apb_pslverr (:78) follow it; cpuif_addr is {s_apb_paddr[5:2], 2'b0} (:60). The only SEP instance (hw/ip/efuse/rtl/efuse_interface_controller.sv:523, paddr at :534) is selected only when the full 32-bit paddr is in [0x10930400, 0x10930423] (:415-422 with HAS_LC_STATE=1 from hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:374; window from :366-367 and hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:83-84), so cpuif_addr stays below 6'h24 and pslverr holds 0. NOT waived: the ERR_DECODE pslverr at hw/ip/efuse/rtl/efuse_interface_controller.sv:462-464, which takes every other address."
MODULE: efuse_interface_ctrl_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"
Toggle s_apb_pslverr "logic s_apb_pslverr"

CHECKSUM: "775763348 3636628729"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: hw/ip/efuse/dv/models/regs/gen/sv/efuse_shim_ctrl_reg.sv:220-221 assign cpuif_req_stall_rd and cpuif_req_stall_wr the constant '0. SEP-REGBLOCK-RESP-BIT0: :208-214 drive s_axil_bresp and s_axil_rresp only to 2'b10 or 2'b00, so resp bit 0 holds 0. NOT waived: resp bit 1 and cpuif_rd_err, cpuif_wr_err, decoded_err and readback_err, which an access at offset 4 sets (:247-248)."
MODULE: efuse_shim_ctrl_reg
Toggle s_axil_bresp [0] "logic s_axil_bresp[1:0]"
Toggle s_axil_rresp [0] "logic s_axil_rresp[1:0]"
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "3827308321 220422702"
ANNOTATION: "A1 is NOT claimed: this block has external registers and drives stall from external_pending. SEP-REGBLOCK-A2-NOERROR: hw/ip/efuse/regs/gen/sv/efuse_mmr_reg.sv:146-147 set decoded_err only for cpuif_addr >= 7'h74, and cpuif_wr_err (:329), readback_err (:403), cpuif_rd_err (:409) and s_apb_pslverr (:78) follow it; cpuif_addr is {s_apb_paddr[6:2], 2'b0} (:60). The only SEP instance (hw/ip/efuse/rtl/efuse_token_processing.sv:123, paddr[6:0] at :131) is selected only when the full 32-bit paddr is in [0x10930500, 0x10930573] (hw/ip/efuse/rtl/efuse_interface_controller.sv:419, :486; hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:363-364; hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:86-87), so cpuif_addr stays below 7'h74 and pslverr holds 0. NOT waived: the ERR_DECODE pslverr at hw/ip/efuse/rtl/efuse_interface_controller.sv:462-464, which takes every other address."
MODULE: efuse_mmr_reg
Toggle cpuif_rd_err "logic cpuif_rd_err"
Toggle cpuif_wr_err "logic cpuif_wr_err"
Toggle decoded_err "logic decoded_err"
Toggle readback_err "logic readback_err"
Toggle s_apb_pslverr "logic s_apb_pslverr"

CHECKSUM: "3447392668 4110010268"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_csr_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "1463142815 47713360"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_drbg_sampler_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "661860948 937785337"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_mailbox_km_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

CHECKSUM: "2772866781 740540854"
ANNOTATION: "SEP-REGBLOCK-A1-NOSTALL: the PeakRDL cpuif hardwires cpuif_req_stall_rd and cpuif_req_stall_wr to zero, so neither net presents a second value for any access this slave can see. A2 is NOT claimed here: this block decodes real errors and its SLVERR path is reachable."
MODULE: km_mailbox_sep_reg
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"


CHECKSUM: "1620533576 2326277839"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:596,630 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:210-211 cannot execute. NOT waived: the OKAY arm and the rest of the response path."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "1620533576 363877172"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:596,630 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:210-211 cannot execute. NOT waived: the OKAY arm (axil_resp_buffer_err = 0)."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "2368045406 3094551340"
MODULE: output_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:249-250 set decoded_err only for cpuif_addr >= 4'h8, and cpuif_wr_err (:345) and cpuif_rd_err (:366, :371) copy it. cpuif_addr is {axil_araddr[3], 3'b0} or {axil_awaddr[3], 3'b0} (:137, :142, :147), and every SEP instance ties address bit 3 to 0 (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:391, :402, :459, :470). These are the only loads of axil_resp_buffer_err (:166, :176, :181), so the SLVERR statements at :209-210 never execute. NOT waived: the OKAY arm and the rest of the response path."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "2368045406 1795492639"
MODULE: output_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:249-250 set decoded_err only for cpuif_addr >= 4'h8, and cpuif_wr_err (:345) and cpuif_rd_err (:366, :371) copy it. cpuif_addr is {axil_araddr[3], 3'b0} or {axil_awaddr[3], 3'b0} (:137, :142, :147), and every SEP instance ties address bit 3 to 0 (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:391, :402, :459, :470). These are the only loads of axil_resp_buffer_err (:166, :176, :181), so the true arm of the branch at :208 never executes. NOT waived: the false (OKAY) arm of that branch."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "765096654 3811330331"
MODULE: alias_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:445,473 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:209-210 cannot execute. NOT waived: the OKAY arm and the rest of the response path."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "765096654 1297930971"
MODULE: alias_remap_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR: hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:445,473 assign cpuif_wr_err and readback_err the literal '0, so axil_resp_buffer_err stores only 0 and the SLVERR arm at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:209-210 cannot execute. NOT waived: the OKAY arm (axil_resp_buffer_err = 0)."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "2905179362 2073096279"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-LOADNEXT-CONST: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:1063/1066, :1366/1369, :1392/1395, :1418/1421, :1444/1447, :1470/1473, :1496/1499, :1522/1525 and :1548/1551 assign load_next_c = '1 in both arms, so these load_next nets hold 1. NOT waived: the next and value nets of these fields, and load_next of every field whose arms differ."
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.wdt.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.wdt.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.edn.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.edn.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.csrng.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.csrng.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.otbn.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.otbn.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.kmac.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.kmac.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.hmac.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.hmac.load_next"
Toggle field_combo.PERIPH_BUS_ERR_CLEAR.aes.load_next "logic field_combo.PERIPH_BUS_ERR_CLEAR.aes.load_next"
Toggle field_combo.DMA_BUS_ERR_CLEAR.clr.load_next "logic field_combo.DMA_BUS_ERR_CLEAR.clr.load_next"
Toggle field_combo.TIMEOUT_CLEAR.reserved.load_next "logic field_combo.TIMEOUT_CLEAR.reserved.load_next"

CHECKSUM: "2905179362 2073096279"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-NMIVEC-RSVD: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:1242 assigns hwif_out.SEP_NMI_VEC.rsvd.value = 1'h0. NOT waived: hwif_out.SEP_NMI_VEC.nmi_vec.value and the SEP_NMI_VEC field storage."
Toggle hwif_out.SEP_NMI_VEC.rsvd.value "logic hwif_out.SEP_NMI_VEC.rsvd.value"

CHECKSUM: "2905179362 2073096279"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-LOADNEXT-CONST: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:749 and :752 assign load_next_c = '1 in both arms, so REFERENCE_COUNTER load_next holds 1. NOT waived: REFERENCE_COUNTER next and value, which the hardware counter moves."
Toggle field_combo.REFERENCE_COUNTER.rc.load_next "logic field_combo.REFERENCE_COUNTER.rc.load_next"

CHECKSUM: "2905179362 847969879"
MODULE: sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR-RESP: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:347-348 set decoded_err only for cpuif_addr >= 13'h1008, and cpuif_wr_err (:1565) and readback_err (:1688) copy it. The only SEP instance (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:711) gets AXI-Lite beats only for [0x10A30000, 0x10A31008) (:194, :240; hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:246-247) as addr[12:0] of a 0x2000-aligned base (:716, :727), so decoded_err stays 0. These are the only loads of axil_resp_buffer_err (:167, :177, :182), so the 'if(axil_resp_buffer_err[...])' arm at :209 that drives SLVERR is unreachable. NOT waived: the OKAY arm and the response handshake."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "2905179362 3747101343"
MODULE: sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR-RESP: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:347-348 set decoded_err only for cpuif_addr >= 13'h1008, and cpuif_wr_err (:1565) and readback_err (:1688) copy it. The only SEP instance (hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:711) gets AXI-Lite beats only for [0x10A30000, 0x10A31008) (:194, :240; hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:246-247) as addr[12:0] of a 0x2000-aligned base (:716, :727), so decoded_err stays 0. These are the only loads of axil_resp_buffer_err (:167, :177, :182), so the 'if(axil_resp_buffer_err[...])' arm at :209 that drives SLVERR is unreachable. NOT waived: the OKAY arm and the response handshake."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "2477850130 3748922694"
MODULE: sep_scratch_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR-RESP: hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:249 sets is_valid_addr to '1, so decoded_err (:250) is constant 0 in every instance, and cpuif_wr_err (:313), readback_err (:335) and cpuif_rd_err (:340) copy it. These are the only loads of axil_resp_buffer_err (:166, :176, :181), so the 'if(axil_resp_buffer_err[...])' arm at :208 that drives SLVERR is unreachable. NOT waived: the OKAY arm and the response handshake."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "2477850130 3516621464"
MODULE: sep_scratch_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR-RESP: hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:249 sets is_valid_addr to '1, so decoded_err (:250) is constant 0 in every instance, and cpuif_wr_err (:313), readback_err (:335) and cpuif_rd_err (:340) copy it. These are the only loads of axil_resp_buffer_err (:166, :176, :181), so the 'if(axil_resp_buffer_err[...])' arm at :208 that drives SLVERR is unreachable. NOT waived: the OKAY arm and the response handshake."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "2477850130 325599202"
MODULE: sep_scratch_reg
ANNOTATION: "SEP-REGBLOCK-SCRATCH-WIDTH: hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:137,142,147 build cpuif_addr as {axil_*addr[5:3],3'b0}, so cpuif_addr, decoded_addr and rd_mux_addr bits [2:0] hold 0; :325-328 load only readback_data[31:0], :337 copies it to cpuif_rd_data, and the response buffer (load at :177, reset '0 at :167) is the only source of s_axil_rdata (:207), so bits [63:32] hold 0. NOT waived: cpuif_addr[5:3] and data bits [31:0]."
Toggle s_axil_rdata [63:32] "logic s_axil_rdata[63:0]"
Toggle cpuif_addr [2:0] "logic cpuif_addr[5:0]"
Toggle cpuif_rd_data [63:32] "logic cpuif_rd_data[63:0]"
Toggle decoded_addr [2:0] "logic decoded_addr[5:0]"
Toggle rd_mux_addr [2:0] "logic rd_mux_addr[5:0]"
Toggle readback_data [63:32] "logic readback_data[63:0]"

CHECKSUM: "760587158 1635514154"
MODULE: sep_lifecycle_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR-RESP: hw/sys/sep/regs/gen/sv/blocks/sep_lifecycle_ctrl_reg.sv:254-255 set decoded_err only for cpuif_addr >= 5'h18, and cpuif_wr_err (:470), readback_err (:500) and cpuif_rd_err (:505) copy it. The only SEP instance (hw/sys/sep/rtl/sep_lifecycle_ctrl.sv:215) takes addr[4:0] (:220, :231) of single-beat requests: hw/sys/sep/rtl/sep_crypto_axi_interconnect.sv:142-143, :206-207 and :237-238 send every AxLEN != 0 to the DECERR slave, and :221-222 and :252-253 select this leg only for [0x10918000, 0x10918018) (hw/sys/sep/rtl/sep_crypto_pkg.sv:58-65), so cpuif_addr stays below 5'h18. axil_resp_buffer_err loads only these terms (:167, :177, :182), so the error-response statements at :210-211 never execute. NOT waived: the OKAY response statements at :213-214."
Block 66 "3040295231" "s_axil_bresp = 2'b10;"

CHECKSUM: "760587158 718520331"
MODULE: sep_lifecycle_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A2-NOERROR-RESP: hw/sys/sep/regs/gen/sv/blocks/sep_lifecycle_ctrl_reg.sv:254-255 set decoded_err only for cpuif_addr >= 5'h18, and cpuif_wr_err (:470), readback_err (:500) and cpuif_rd_err (:505) copy it. The only SEP instance (hw/sys/sep/rtl/sep_lifecycle_ctrl.sv:215) takes addr[4:0] (:220, :231) of single-beat requests: hw/sys/sep/rtl/sep_crypto_axi_interconnect.sv:142-143, :206-207 and :237-238 send every AxLEN != 0 to the DECERR slave, and :221-222 and :252-253 select this leg only for [0x10918000, 0x10918018) (hw/sys/sep/rtl/sep_crypto_pkg.sv:58-65), so cpuif_addr stays below 5'h18. axil_resp_buffer_err loads only these terms (:167, :177, :182), so the true arm of the branch at :209 never executes. NOT waived: the false (OKAY) arm of that branch."
Branch 4 "2022485169" "axil_resp_buffer_err[axil_resp_rptr[0]]" (0) "axil_resp_buffer_err[axil_resp_rptr[0]] 1"

CHECKSUM: "1800326492 1617644716"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
ANNOTATION: "SEP-REGBLOCK-A2-APB-NOERR: hw/ip/efuse/rtl/efuse_token_processing.sv:136 drives apb_resp_o.pslverr from efuse_mmr_reg s_apb_pslverr = cpuif_rd_err | cpuif_wr_err (hw/ip/efuse/regs/gen/sv/efuse_mmr_reg.sv:78). Both are decoded_err (:329, :403, :409), set only for cpuif_addr >= 7'h74 (:146-147). This instance receives paddr[6:0] (hw/ip/efuse/rtl/efuse_token_processing.sv:131) only for the EFUSE_MMR window selected at hw/ip/efuse/rtl/efuse_interface_controller.sv:419, base 0x10930500 and size 0x74 (hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:86-87), so cpuif_addr is at most 7'h70. NOT waived: apb_resp_o.pready and apb_resp_o.prdata."
Toggle apb_resp_o.pslverr "logic apb_resp_o.pslverr"

CHECKSUM: "1712882665 601168459"
INSTANCE: sep_uvm_top.u_dut.u_sep_ip_integration.u_efuse_interface_shim
ANNOTATION: "SEP-EFUSE-SHIM-RESP-OKAY: hw/ip/efuse/rtl/efuse_interface_shim.sv:91, :99 take the B/R resp from efuse_shim_ctrl_reg s_axil_bresp/s_axil_rresp, which hw/ip/efuse/dv/models/regs/gen/sv/efuse_shim_ctrl_reg.sv:208-214 drive only to 2'b00 or 2'b10, so resp bit 0 holds 0. NOT waived: resp bit 1 (SLVERR), the B/R valid, id and R data of fuse_bank_ctrl_resp_o, and the copies of this response inside u_sep."
Toggle fuse_bank_ctrl_resp_o.b.resp [0] "logic fuse_bank_ctrl_resp_o.b.resp[1:0]"
Toggle fuse_bank_ctrl_resp_o.r.resp [0] "logic fuse_bank_ctrl_resp_o.r.resp[1:0]"
