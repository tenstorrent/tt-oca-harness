// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//==================================================
// SEP VCS coverage exclusions -- condition, branch and block terms that an RTL
// literal, a SEP elaboration parameter or a logic argument over the RTL fixes for
// every legal input; an entry that rests on more than one clock cycle names a
// formal proof under hw/sys/sep/dv/formal/.
// Format Version: 2
// ExclMode: default
//
// Scope: the cocotb VCS elaboration of sep_uvm_top, target `default`: TT-owned
// modules and instances, the eFuse interface shim of the reference integration,
// and the vendored secure_dma instance u_sep_dma_wrap.u_secure_dma. Other
// third-party modules are a scope (.hier) decision and are not here.
//
// What this file waives, and nothing else:
//   - PeakRDL regblocks whose cpuif hardwires cpuif_req_stall_rd/wr to '0: the
//     condition vectors that need a stall, and the stall-else arms of the
//     AXI4-Lite request dispatch. Blocks whose stall follows external_pending
//     (efuse_mmr_reg, entropy_source_reg, km_kpv_reg) are NOT listed.
//   - Regblock load_next nets that the generator assigns '1 in both arms: the
//     implicit else of the load_next branch (sep_cpu_ctrl_reg,
//     filter_ctrl_reg).
//   - KM CPU virtual-ROM decode, tied off without the simulation-only define,
//     and the KM ROM base compare against RomBase = 0.
//   - The else arms of integrity-generation, ACK_ZERO_STROBE_WRITE and
//     HAS_LC_STATE parameters that SEP fixes.
//   - The efuse_guard supplementary-fuse paths, which SUPPLEMENTARY_FUSE_WORDS
//     at its default 0 removes from the SEP eFuse controller.
//   - Literal input ties inside SEP: entropy_source observe and entropy FIFO
//     clr/churn inputs, the SHA-256 whitener ready, the pool EDN endpoint
//     cancel, the outbound filter skip, the SPI axi_lite_to_tlul err_clr,
//     output_remap address bit 3, and the VeeR IFU write address.
//   - The ABR key regblock IRQ_STATUS.key_valid stickybit arm, whose .next
//     input the KV shim ties to 0.
//   - Constant efuse values: the sw_lock bits [1:0] from the constant field
//     map, and the security-disable rev cell high source.
//   - The constant eFuse field map: no entry uses the write-lock or read-lock
//     code, no entry index reaches LOCK_VECTOR_BITS/2, and the LC_STATE entry
//     is set-only, in efuse_shadow_reg_access_control, efuse_guard and
//     efuse_shadow_regs.
//   - The eFuse APB bridge: a read carries pstrb '0, penable comes only with
//     psel, and the word-aligned 10-bit shadow address never exceeds 0x3FC.
//   - The eFuse sense state machine: the state register holds only its four
//     enum literals, and ISSUE_SENSE stays at its default 1 in the SEP
//     shadow register file.
//   - The KM DRBG sampler: tready and data_read_rresp take a literal in each
//     state arm, state_d takes ST_STREAM_ERR only under stream_err_pulse, and
//     stream_err_pulse and prefetch_tready are assigns whose terms contradict
//     the excluded rows in the same cycle.
//   - The SEP system CSR remap and filter regblocks: each sits behind an
//     AXI4-Lite demux with MaxTrans=1, so a second read or write data beat
//     never meets a held first one.
//   - Formal-backed terms that a SymbiYosys proof under hw/sys/sep/dv/formal/
//     rules out: the secure_dma abort and STATUS.busy terms, the secure_dma
//     out-of-bound term with an address above the limit and the end address
//     not above it, the W-before-AW done terms of the DMA host bridge, the
//     SRAM ECC write-back load with read-data checking off, the eFuse
//     shadow-register LC_STATE load with the load index out of range, the
//     eFuse token-digest start condition with the SHA-256 core busy, the KM
//     DRBG sampler read-slot and prefetch rows, the W-without-AW row of the
//     system CSR remap and filter regblock write dispatch, and the eFuse
//     control regblock rows: a request with no acknowledge, one error flag
//     without the other, and a single-pulse field at 1 in a software-write
//     cycle.
//
// Honesty rules:
//   1. Every entry is forced by RTL, by a SEP elaboration parameter or by a
//      logic argument cited in its ANNOTATION; an entry whose argument spans
//      clock cycles names its SymbiYosys proof and tasks. A term that
//      stimulus, a CSR value, an error response, a fault or a plusarg can
//      reach stays in the denominator as a test gap.
//   2. Entries are copied from `urg -dump full_exclusions` on the merged VDB,
//      never typed by hand, and the file is checked with -excl_strict so it
//      cannot waive an object that any leaf covered.
//==================================================

CHECKSUM: "2822392761 1233793020"
MODULE: abr_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/abr_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 160 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 160 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 161 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 162 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 162 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 163 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 164 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 164 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "2822392761 691896667"
MODULE: abr_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/abr_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "1241756094 3994493934"
MODULE: aes_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/aes_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 48 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 50 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "1241756094 181542071"
MODULE: aes_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/aes_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "2873109842 3808596618"
MODULE: alias_remap_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:220-221 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 34 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 34 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 35 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 36 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 36 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 37 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 38 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 38 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "2873109842 1297930971"
MODULE: alias_remap_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:220-221 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "3840202528 2905984892"
MODULE: efuse_interface_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:83-84 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 95 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 95 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 96 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 97 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 97 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 98 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 99 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 99 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "3584043847 1460959970"
MODULE: efuse_shim_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/efuse/dv/models/regs/gen/sv/efuse_shim_ctrl_reg.sv:220-221 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 24 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 24 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 25 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 26 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 26 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 27 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 28 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 28 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "3584043847 2181345026"
MODULE: efuse_shim_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/efuse/dv/models/regs/gen/sv/efuse_shim_ctrl_reg.sv:220-221 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "3158703615 2271730998"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 53 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 53 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 54 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 55 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 55 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 56 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 57 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 57 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "3158703615 363877172"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "2546837223 3994493934"
MODULE: hmac_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/hmac_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 48 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 50 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "2546837223 181542071"
MODULE: hmac_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/hmac_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "2446986024 3994493934"
MODULE: kmac_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/kmac_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 48 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 50 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "2446986024 181542071"
MODULE: kmac_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/kmac_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "264175330 3746136994"
MODULE: km_csr_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 1301 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 1301 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 1302 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 1303 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 1303 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 1304 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 1305 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 1305 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "264175330 4254605598"
MODULE: km_csr_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "2208677133 1508870659"
MODULE: km_drbg_sampler_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/km_drbg_sampler_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 64 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 64 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 65 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 66 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 66 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 67 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 68 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 68 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "2208677133 2291590634"
MODULE: km_drbg_sampler_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/km_drbg_sampler_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "3303118841 1654758731"
MODULE: km_mailbox_km_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 133 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 133 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 134 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 135 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 135 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 136 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 137 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 137 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "3303118841 148191721"
MODULE: km_mailbox_km_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/km_mailbox_km_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "273440594 945047656"
MODULE: km_mailbox_sep_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 133 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 133 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 134 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 135 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 135 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 136 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 137 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 137 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "273440594 1103564498"
MODULE: km_mailbox_sep_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/km_mailbox_sep_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "4070679992 1863524742"
MODULE: otbn_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/key_manager/regs/gen/sv/otbn_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 55 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 55 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 56 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 57 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 57 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 58 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 59 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 59 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "4070679992 3865181858"
MODULE: otbn_wrapper_key_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/key_manager/regs/gen/sv/otbn_wrapper_key_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "1978547017 15924970"
MODULE: output_remap_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:220-221 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 28 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 28 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 29 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 30 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 30 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 31 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 32 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 32 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "1978547017 1795492639"
MODULE: output_remap_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:220-221 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "2943195174 501866225"
MODULE: sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 298 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 298 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 299 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 300 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 300 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 301 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 302 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 302 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "2943195174 3341721594"
MODULE: sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "1927541955 3278397645"
MODULE: sep_lifecycle_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/sys/sep/regs/gen/sv/blocks/sep_lifecycle_ctrl_reg.sv:221-222 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 47 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 48 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 49 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 50 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 51 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "1927541955 2827433628"
MODULE: sep_lifecycle_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/sys/sep/regs/gen/sv/blocks/sep_lifecycle_ctrl_reg.sv:221-222 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "2270520901 2974810960"
MODULE: sep_reset_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/sys/sep/regs/gen/sv/blocks/sep_reset_ctrl_reg.sv:220-221 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 51 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 51 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 52 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 53 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 53 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 54 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 55 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 55 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "2270520901 2475273694"
MODULE: sep_reset_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/sys/sep/regs/gen/sv/blocks/sep_reset_ctrl_reg.sv:220-221 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "3705807899 1936621949"
MODULE: sep_scratch_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-COND: hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:220-221 assigns cpuif_req_stall_rd and cpuif_req_stall_wr to constant '0 (generator comment: read and write latencies are balanced, stalls not required). A term that needs a stall to be 1, or a !(..stall..) term to be 0, cannot occur in any elaboration of this block. NOT waived: the cpuif_req, cpuif_req_is_wr and response-path terms, which move with bus traffic."
Condition 26 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 26 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 27 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 28 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 28 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 29 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 30 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 30 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

CHECKSUM: "3705807899 3516621464"
MODULE: sep_scratch_reg
ANNOTATION: "SEP-REGBLOCK-A1-STALL-BRANCH: hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv:220-221 assigns cpuif_req_stall_rd/wr to constant '0, so the implicit else of each 'if(!cpuif_req_stall_*) axil_*_accept' in the AXI4-Lite request dispatch is unreachable. NOT waived: the axil_n_in_flight>=2 arm (response back-pressure) and the read/write arbitration arms, which a test can reach."
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 1 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

CHECKSUM: "2839634802 4240846735"
MODULE: picorv32_wrapper
ANNOTATION: "KM-VROM-NOT-DECODED: without the simulation-only OCAH_KM_VROM define (not set by SEP DV, and rejected with $error under SYNTHESIS/EMULATION, hw/ip/key_manager/rtl/picorv32_wrapper.sv:327-344) hw/ip/key_manager/rtl/picorv32_wrapper.sv:348-349 tie is_vrom_addr and is_la_vrom_addr to 1'b0 and hw/ip/key_manager/rtl/picorv32_wrapper.sv:601 ties vrom_mem_ready to 1'b0. A term that needs one of these to be 1 (or !is_vrom_addr to be 0) cannot occur. NOT waived: the ROM, SRAM and peripheral decode terms."
Condition 8 "1556179153" "(((!is_rom_addr)) && ((!is_sram_addr)) && ((!is_vrom_addr))) 1 -1" (3 "110")
Condition 13 "2944619600" "((is_rom_addr && ((!rom_lockout_q))) || is_vrom_addr || sram_exec_allowed) 1 -1" (3 "010")
Condition 19 "2818024303" "(mem_valid && is_vrom_addr) 1 -1" (1 "01")
Condition 19 "2818024303" "(mem_valid && is_vrom_addr) 1 -1" (3 "11")
Condition 20 "908866964" "(mem_la_read && is_la_vrom_addr) 1 -1" (1 "01")
Condition 20 "908866964" "(mem_la_read && is_la_vrom_addr) 1 -1" (3 "11")
Condition 21 "1507716808" "((is_rom_addr && (rom_mem_ready || rom_read_blocked)) || (is_sram_addr && sram_mem_ready) || (is_vrom_addr && vrom_mem_ready) || (is_periph_addr && axi_adapter_mem_ready)) 1 -1" (3 "0010")
Condition 25 "4290863148" "(is_vrom_addr && vrom_mem_ready) 1 -1" (1 "01")
Condition 25 "4290863148" "(is_vrom_addr && vrom_mem_ready) 1 -1" (2 "10")
Condition 25 "4290863148" "(is_vrom_addr && vrom_mem_ready) 1 -1" (3 "11")

CHECKSUM: "2839634802 801391891"
MODULE: picorv32_wrapper
ANNOTATION: "KM-VROM-NOT-DECODED: hw/ip/key_manager/rtl/picorv32_wrapper.sv:348-349 tie is_vrom_addr to 1'b0 without OCAH_KM_VROM, so the is_vrom_addr arm of the read-data select register (hw/ip/key_manager/rtl/picorv32_wrapper.sv:498), of the combinational select (hw/ip/key_manager/rtl/picorv32_wrapper.sv:512) and the MEM_RDATA_SEL_VROM arm of the read mux (hw/ip/key_manager/rtl/picorv32_wrapper.sv:531) cannot be taken."
Branch 2 "545521854" "(!rst_ni)" (3) "(!rst_ni) 0,1,0,0,1"
Branch 3 "952348547" "current_read_complete" (2) "current_read_complete 1,0,0,1"
Branch 4 "2625712567" "mem_rdata_sel" (2) "mem_rdata_sel MEM_RDATA_SEL_VROM "

CHECKSUM: "1041974501 3047409790"
MODULE: axi_lite_to_tlul
ANNOTATION: "AXI2TLUL-INTG-GEN-PARAM: ENABLE_CMD_INTG_GEN and ENABLE_DATA_INTG_GEN default to 1 (hw/common/axi/axi_lite_to_tlul.sv:29-30); every SEP instance keeps the default or passes 1 (hw/sys/sep/rtl/sep_dma_wrap.sv:254-255 from ENABLE_DATA_INTG_GEN = 1 at hw/sys/sep/rtl/sep.sv:1202), so the else arms at hw/common/axi/axi_lite_to_tlul.sv:256/:266 are elaboration-dead. NOT waived: the generate-on arms at :245/:261."
Branch 9 "1189517418" "ENABLE_CMD_INTG_GEN" (1) "ENABLE_CMD_INTG_GEN 0"
Branch 10 "2160096988" "ENABLE_DATA_INTG_GEN" (1) "ENABLE_DATA_INTG_GEN 0"

CHECKSUM: "19608585 1288181950"
MODULE: tlul_to_axi_lite
ANNOTATION: "TLUL2AXI-INTG-GEN-PARAM: the only SEP instance (hw/sys/sep/rtl/sep_dma_wrap.sv:279-280) passes ENABLE_DATA_INTG_GEN, set to 1 at hw/sys/sep/rtl/sep.sv:1202, to ENABLE_RSP_INTG_GEN and ENABLE_DATA_INTG_GEN, so the else arms at hw/common/axi/tlul_to_axi_lite.sv:275/:285 are elaboration-dead. NOT waived: the generate-on arms at :265/:280."
Branch 15 "3993283767" "ENABLE_RSP_INTG_GEN" (1) "ENABLE_RSP_INTG_GEN 0"
Branch 16 "2160096988" "ENABLE_DATA_INTG_GEN" (1) "ENABLE_DATA_INTG_GEN 0"

CHECKSUM: "1138465006 4088580422"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_guard
ANNOTATION: "SEP-HAS-LC-STATE: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1 on efuse_interface_controller, which passes it to efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:702) and efuse_guard (:913). The HAS_LC_STATE=0 arm of the token-lock branch at hw/ip/efuse/rtl/efuse_guard.sv:150 belongs to the SMC elaboration and is dead here. NOT waived: the HAS_LC_STATE=1 arms, and both arms of the index-0 exemptions at :165 and :168."
Branch 2 "2899559061" "HAS_LC_STATE" (3) "HAS_LC_STATE 0,-,-"

CHECKSUM: "3595503431 811069603"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller
ANNOTATION: "SEP-HAS-LC-STATE: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1 on efuse_interface_controller, which passes it to efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:702) and efuse_guard (:913). The HAS_LC_STATE=0 arms of the APB decode branch at hw/ip/efuse/rtl/efuse_interface_controller.sv:367 (the HasSupplementaryFuses arm at :380-389 and the plain arm at :390-399) belong to the SMC elaboration and are dead here. NOT waived: the four HAS_LC_STATE=1 arms at :368-379."
Branch 0 "3780862264" "HAS_LC_STATE" (4) "HAS_LC_STATE 0,-,-,-,1,1,-,-,-,-"
Branch 0 "3780862264" "HAS_LC_STATE" (5) "HAS_LC_STATE 0,-,-,-,1,0,1,-,-,-"
Branch 0 "3780862264" "HAS_LC_STATE" (6) "HAS_LC_STATE 0,-,-,-,1,0,0,1,-,-"
Branch 0 "3780862264" "HAS_LC_STATE" (7) "HAS_LC_STATE 0,-,-,-,1,0,0,0,-,-"
Branch 0 "3780862264" "HAS_LC_STATE" (8) "HAS_LC_STATE 0,-,-,-,0,-,-,-,1,-"
Branch 0 "3780862264" "HAS_LC_STATE" (9) "HAS_LC_STATE 0,-,-,-,0,-,-,-,0,1"
Branch 0 "3780862264" "HAS_LC_STATE" (10) "HAS_LC_STATE 0,-,-,-,0,-,-,-,0,0"

CHECKSUM: "1519253471 526631190"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-HAS-LC-STATE: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1 on efuse_interface_controller, which passes it to efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:702) and efuse_guard (:913). The HAS_LC_STATE=0 arm of the lifecycle-state branch at hw/ip/efuse/rtl/efuse_shadow_regs.sv:468 belongs to the SMC elaboration and is dead here. NOT waived: the HAS_LC_STATE=1 arms."
Branch 6 "4218812127" "HAS_LC_STATE" (13) "HAS_LC_STATE 0,-,-,-,-,-,-,-,-,-,-,-"

CHECKSUM: "3595503431 3053611169"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller
ANNOTATION: "SEP-HAS-LC-STATE: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1 on efuse_interface_controller, which passes it to efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:702) and efuse_guard (:913). The address-range conditions at hw/ip/efuse/rtl/efuse_interface_controller.sv:391 and :394 belong to the HAS_LC_STATE=0 plain arm of the APB decode (:390-399), which is the SMC elaboration and is not evaluated here. NOT waived: the conditions of the HAS_LC_STATE=1 address decode at :368, :371 and :374."
Condition 4 "849366760" "((apb_mux_req.paddr >= EFUSE_MAP_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseMapRegMapEndAddr)) 1 -1" (1 "01")
Condition 4 "849366760" "((apb_mux_req.paddr >= EFUSE_MAP_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseMapRegMapEndAddr)) 1 -1" (2 "10")
Condition 4 "849366760" "((apb_mux_req.paddr >= EFUSE_MAP_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseMapRegMapEndAddr)) 1 -1" (3 "11")
Condition 5 "3932698243" "((apb_mux_req.paddr >= EFUSE_CTRL_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseCtrlRegMapEndAddr)) 1 -1" (1 "01")
Condition 5 "3932698243" "((apb_mux_req.paddr >= EFUSE_CTRL_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseCtrlRegMapEndAddr)) 1 -1" (2 "10")
Condition 5 "3932698243" "((apb_mux_req.paddr >= EFUSE_CTRL_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseCtrlRegMapEndAddr)) 1 -1" (3 "11")

CHECKSUM: "1519253471 2185227973"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-HAS-LC-STATE: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1 on efuse_interface_controller, which passes it to efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:702) and efuse_guard (:913). The statements at hw/ip/efuse/rtl/efuse_shadow_regs.sv:709-710 are in the HAS_LC_STATE=0 arm (:707) of the if at :693, which belongs to the SMC elaboration and does not execute here. NOT waived: the HAS_LC_STATE=1 RMA state-change statements at :694-704."
Block 141 "2746234658" "chiplet_state_change_completed_n0_scan <= 1'b1;"

CHECKSUM: "1138465006 4129655185"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_guard
ANNOTATION: "SEP-NO-SUPPLEMENTARY-FUSES: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:427-474 does not set SUPPLEMENTARY_FUSE_WORDS, so it keeps its default 0 (hw/ip/efuse/rtl/efuse_interface_controller.sv:107), HasSupplementaryFuses is 0 (:115) and the controller passes SUPPLEMENTARY_FIELDS=0 to efuse_guard (:917); supplementary_field_map_i is tied to '0 (hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:497). rd_is_supplementary and wr_is_supplementary are then the literal 0 (hw/ip/efuse/rtl/efuse_guard.sv:139-140), so the supplementary loop of field_map_idx_in_range (:104-109) has no iteration, and find_supplementary_field_index (:218-229) and the supplementary arm of entry_locked (:237-239) never run. Waived: the statements at :105, :107, :221-228 and :238-239. NOT waived here: the efuse field-map statements of field_map_idx_in_range (:97-103, :110), find_efuse_field_index (:197-205), and the index '1 and locks_i statements of entry_locked (:236, :242); the statement at :241 is waived under SEP-EFUSE-FIELD-MAP-IDX-RANGE."
Block 6 "1299002436" "if (((supplementary_field_map_i[i].idx != '1) && (int'(supplementary_field_map_i[i].idx) >= int'((efuse_pkg::SupplementaryLockBits / 2)))))"
Block 7 "3215704015" "in_range = 1'b0;"
Block 32 "674014595" "offset = efuse_addr_t'(((address - efuse_addr_t'(SUPPLEMENTARY_BIT_BASE)) >> 3));"
Block 33 "2506436405" "if (((offset >= efuse_addr_t'(supplementary_field_map_i[i].start_addr)) && (offset <= efuse_addr_t'(supplementary_field_map_i[i].end_addr))))"
Block 34 "2507426163" "return supplementary_field_map_i[i].idx;"
Block 36 "3614313334" "return '1;"
Block 41 "3737176218" "if ((int'(index) >= int'((efuse_pkg::SupplementaryLockBits / 2))))"
Block 42 "1193699870" "return 1'b1;"
Block 44 "3369980781" "return supplementary_locks_i[((index * 2) + int'(read))];"

CHECKSUM: "1138465006 1192922866"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_guard
ANNOTATION: "SEP-NO-SUPPLEMENTARY-FUSES: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:427-474 does not set SUPPLEMENTARY_FUSE_WORDS, so it keeps its default 0 (hw/ip/efuse/rtl/efuse_interface_controller.sv:107), HasSupplementaryFuses is 0 (:115) and the controller passes SUPPLEMENTARY_FIELDS=0 to efuse_guard (:917); supplementary_field_map_i is tied to '0 (hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:497). rd_is_supplementary and wr_is_supplementary are then the literal 0 (hw/ip/efuse/rtl/efuse_guard.sv:139-140), so the supplementary loop of field_map_idx_in_range (:104-109) has no iteration, and find_supplementary_field_index (:218-229) and the supplementary arm of entry_locked (:237-239) never run. Waived: the rd_is_supplementary=1 and wr_is_supplementary=1 vectors of the ternaries at :142 and :144, and the vectors with !wr_is_supplementary=0 or !rd_is_supplementary=0 at :164 and :167. NOT waived: the vectors where wr_index and rd_index move with the target address, and every other condition of efuse_guard."
Condition 2 "3437978711" "(rd_is_supplementary ? efuse_guard.find_supplementary_field_index(read_target_addr_i) : efuse_guard.find_efuse_field_index(efuse_byte_addr_t'((read_target_addr_i >> 3)))) 1 -1" (2 "1")
Condition 3 "1540287427" "(wr_is_supplementary ? efuse_guard.find_supplementary_field_index(program_target_addr_i) : efuse_guard.find_efuse_field_index(efuse_byte_addr_t'((program_target_addr_i >> 3)))) 1 -1" (2 "1")
Condition 12 "2599647753" "(HAS_LC_STATE && ((!wr_is_supplementary)) && (wr_index == '0)) 1 -1" (1 "-01")
Condition 15 "732406146" "(HAS_LC_STATE && ((!rd_is_supplementary)) && (rd_index == '0)) 1 -1" (1 "-01")

CHECKSUM: "1138465006 4088580422"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_guard
ANNOTATION: "SEP-NO-SUPPLEMENTARY-FUSES: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:427-474 does not set SUPPLEMENTARY_FUSE_WORDS, so it keeps its default 0 (hw/ip/efuse/rtl/efuse_interface_controller.sv:107), HasSupplementaryFuses is 0 (:115) and the controller passes SUPPLEMENTARY_FIELDS=0 to efuse_guard (:917); supplementary_field_map_i is tied to '0 (hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:497). rd_is_supplementary and wr_is_supplementary are then the literal 0 (hw/ip/efuse/rtl/efuse_guard.sv:139-140), so the supplementary loop of field_map_idx_in_range (:104-109) has no iteration, and find_supplementary_field_index (:218-229) and the supplementary arm of entry_locked (:237-239) never run. Waived: the rd_is_supplementary and wr_is_supplementary true arms of the ternaries at :142 and :144, and both supplementary=1 arms of the if at :237. NOT waived: the false arms at :142 and :144, the supplementary=0 arm at :237, the index-0 exemption branches at :164 and :167, the false arm of the locks_i branch at :241 (its true arm is waived under SEP-EFUSE-FIELD-MAP-IDX-RANGE) and the HAS_LC_STATE=1 arms of the token-lock branch at :150."
Branch 0 "1519087844" "rd_is_supplementary" (0) "rd_is_supplementary 1"
Branch 1 "1328413623" "wr_is_supplementary" (0) "wr_is_supplementary 1"
Branch 7 "1114098922" "supplementary" (0) "supplementary 1,1"
Branch 7 "1114098922" "supplementary" (1) "supplementary 1,0"

CHECKSUM: "2790234936 663507285"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs.u_efuse_shadow_reg_access_control
ANNOTATION: "SEP-EFUSE-FIELD-MAP-LOCK-CONST: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:496 ties efuse_field_map_i to the localparam sep_efuse_pkg::EfuseFieldMap (hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:557-1162), which reaches this instance through hw/ip/efuse/rtl/efuse_interface_controller.sv:732 and hw/ip/efuse/rtl/efuse_shadow_regs.sv:331. The always_comb at hw/ip/efuse/rtl/efuse_shadow_reg_access_control.sv:96-99 sets sw_lock_bits from find_efuse_sw_lock (:132-140), which returns the lock field of the first matching entry, or '0. Each of the 44 entries has lock {SecureTmUnlock, WriteUnlock, ReadUnlock}, {SecureTmUnlock, WriteSetOnly, ReadUnlock} or {SecureTmLock, WriteSetOnly, ReadUnlock}; no entry uses WriteLock = 2'b11 or ReadLock = 1 (localparams at hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:355-360). So sw_lock_bits[2:1] == 2'b11 and sw_lock_bits[0] are always 0 at access_control :108 and :110. Waived: the vectors that need sw_lock_bits[2:1] == 2'b11 or sw_lock_bits[0] = 1. NOT waived: the hw_write_locked, hw_read_locked and secure-test-lock vectors, and the set-only term at :111."
Condition 4 "2677434243" "(hw_write_locked || (sw_lock_bits[2:1] == 2'b11) || (secure_tm_i && sw_lock_bits[3])) 1 -1" (3 "010")
Condition 5 "2559691269" "(sw_lock_bits[2:1] == 2'b11) 1 -1" (2 "1")
Condition 7 "2536010137" "(hw_read_locked || sw_lock_bits[0]) 1 -1" (2 "01")

CHECKSUM: "2790234936 2466718422"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs.u_efuse_shadow_reg_access_control
ANNOTATION: "SEP-EFUSE-FIELD-MAP-IDX-RANGE: field_locked (hw/ip/efuse/rtl/efuse_shadow_reg_access_control.sv:145-151) gets field_index from the always_comb at :96-99, which calls find_efuse_field_index (:120-129). That function returns the idx of a constant map entry or '1. The map (hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:496; hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:557-1162) holds idx 6'd00 to 6'd42 and LocksMetaIdx = '1 = 6'h3F (sep_efuse_pkg.sv:354). LOCK_VECTOR_BITS is FIELD_LOCK_BITS (hw/ip/efuse/rtl/efuse_shadow_regs.sv:327) = HarnessLockBits (hw/ip/efuse/rtl/efuse_interface_controller.sv:707) = 2*(EFUSE_FIELDS-1) = 86 (:229; EFUSE_FIELDS = NumEfuseFields = 44 at hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:353). Index '1 returns at :148, and every other index is at most 42, which is less than 43, so the return at :149 never executes. NOT waived: the '1 return at :148 and the locks return at :150; hw_write_locked passes locks_i & ~SHADOW_WRITE_EXEMPT_LOCKS as locks (:103-104) and hw_read_locked passes locks_i (:105)."
Block 23 "348188044" "return 1'b1;"

CHECKSUM: "2790234936 2086034561"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs.u_efuse_shadow_reg_access_control
ANNOTATION: "SEP-EFUSE-FIELD-MAP-IDX-RANGE: field_locked (hw/ip/efuse/rtl/efuse_shadow_reg_access_control.sv:145-151) gets field_index from the always_comb at :96-99, which calls find_efuse_field_index (:120-129). That function returns the idx of a constant map entry or '1. The map (hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:496; hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:557-1162) holds idx 6'd00 to 6'd42 and LocksMetaIdx = '1 = 6'h3F (sep_efuse_pkg.sv:354). LOCK_VECTOR_BITS is FIELD_LOCK_BITS (hw/ip/efuse/rtl/efuse_shadow_regs.sv:327) = HarnessLockBits (hw/ip/efuse/rtl/efuse_interface_controller.sv:707) = 2*(EFUSE_FIELDS-1) = 86 (:229; EFUSE_FIELDS = NumEfuseFields = 44 at hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:353). Index '1 returns at :148, and every other index is at most 42, which is less than 43, so the true arm of the if at :149 is unreachable. NOT waived: the false arm at :149 and the index '1 branch at :148."
Branch 1 "1252466263" "(int'(index) >= int'((LOCK_VECTOR_BITS / 2)))" (0) "(int'(index) >= int'((LOCK_VECTOR_BITS / 2))) 1"

CHECKSUM: "1138465006 4129655185"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_guard
ANNOTATION: "SEP-EFUSE-FIELD-MAP-IDX-RANGE: entry_locked (hw/ip/efuse/rtl/efuse_guard.sv:234-243) gets the index from find_efuse_field_index (:197-205), which returns the idx of an entry of the constant map, or '1. The controller passes sep_efuse_pkg::EfuseFieldMap (hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:496; hw/ip/efuse/rtl/efuse_interface_controller.sv:929), which holds idx 6'd00 to 6'd42 and LocksMetaIdx = '1 = 6'h3F (hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:557-1162, :354), and sets LOCK_VECTOR_BITS to HarnessLockBits = 2*(EFUSE_FIELDS-1) = 86 (hw/ip/efuse/rtl/efuse_interface_controller.sv:229, :916; NumEfuseFields = 44 at sep_efuse_pkg.sv:353). Index '1 returns at :236, the supplementary arm (:237-239) never runs (SEP-NO-SUPPLEMENTARY-FUSES), and every other index is at most 42 < 43, so the statement at :241 never executes. NOT waived: the '1 return at :236 and the locks_i return at :242."
Block 47 "348188044" "return 1'b1;"

CHECKSUM: "1138465006 4088580422"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_guard
ANNOTATION: "SEP-EFUSE-FIELD-MAP-IDX-RANGE: entry_locked (hw/ip/efuse/rtl/efuse_guard.sv:234-243) gets the index from find_efuse_field_index (:197-205), which returns the idx of an entry of the constant map, or '1. The controller passes sep_efuse_pkg::EfuseFieldMap (hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:496; hw/ip/efuse/rtl/efuse_interface_controller.sv:929), which holds idx 6'd00 to 6'd42 and LocksMetaIdx = '1 = 6'h3F (hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:557-1162, :354), and sets LOCK_VECTOR_BITS to HarnessLockBits = 2*(EFUSE_FIELDS-1) = 86 (hw/ip/efuse/rtl/efuse_interface_controller.sv:229, :916; NumEfuseFields = 44 at sep_efuse_pkg.sv:353). Index '1 returns at :236 and every other index is at most 42 < 43, so the true arm of the if at :241 is unreachable. NOT waived: the false arm at :241."
Branch 8 "1252466263" "(int'(index) >= int'((LOCK_VECTOR_BITS / 2)))" (0) "(int'(index) >= int'((LOCK_VECTOR_BITS / 2))) 1"

CHECKSUM: "1519253471 1254827862"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-LC-STATE-SET-ONLY: is_lc_state_access is lc_state_access_o of the access control (hw/ip/efuse/rtl/efuse_shadow_regs.sv:337; hw/ip/efuse/rtl/efuse_shadow_reg_access_control.sv:102), 1 only when find_efuse_field_index returns idx 0. find_efuse_field_index (:120-129) and find_efuse_sw_lock (:132-140) scan the same constant map in the same order with the same range test, so both return the same entry. The only entry with idx 6'd00 is LC_STATE (hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:1132-1145), with lock {SecureTmLock, WriteSetOnly, ReadUnlock} (:1134; WriteSetOnly = 2'b10 at :357). With lc_state_access_o = 1, hw_write_locked is 0 (access_control :103) and sw_lock_bits[2:1] = 2'b10, so write_setup_only (access_control :111; efuse_shadow_regs.sv:336) is 1 whenever is_lc_state_access is 1. Waived: the vector write_setup_only=0, is_lc_state_access=1 at efuse_shadow_regs.sv:407. NOT waived: the other vectors at :407."
Condition 42 "2459622571" "(write_setup_only && is_lc_state_access) 1 -1" (1 "01")

CHECKSUM: "1519253471 1254827862"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-APB-BRIDGE-STRB-PENABLE: the APB request reaches this endpoint from vendor/pulp-platform/axi/upstream/src/axi_lite_to_apb.sv through hw/common/ocah_prim/rtl/prim_axi_lite_to_apb_single.sv:124-130 and vendor/pulp-platform/apb/upstream/apb_demux.sv:36-43 (hw/ip/efuse/rtl/efuse_interface_controller.sv:337-355, :408-418, :736-740). The bridge builds a read request with strb '0 (axi_lite_to_apb.sv:112-118) and drives pstrb from that request (:302-311), so apb_req_pstrb_i[0] is 0 whenever apb_req_pwrite_i is 0. The bridge drives penable = 1 only in the access phase, where psel is also 1 (:330-339; '0 default at :286), and apb_demux gates psel and penable of an endpoint by the same select (apb_demux.sv:39-40). So penable=1 with psel=0 never reaches this endpoint. Waived: the vector pwrite=0, lc_state_write=1, pstrb[0]=1 at hw/ip/efuse/rtl/efuse_shadow_regs.sv:492 and the vector psel=0, penable=1 at :352. NOT waived: the other vectors at :352 and :492."
Condition 6 "2450010757" "(apb_req_pwrite_i && lc_state_write && apb_req_pstrb_i[0]) 1 -1" (1 "011")
Condition 32 "2369594287" "(apb_req_psel_i && apb_req_penable_i) 1 -1" (1 "01")

CHECKSUM: "1519253471 1254827862"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-APB-PADDR-ALIGNED: hw/ip/efuse/rtl/efuse_interface_controller.sv:735 passes paddr[EfuseMapRegMapWidth-1:0] to efuse_shadow_regs, with EfuseMapRegMapWidth = $clog2 of the 0x400 map window = 10 (:62-64; hw/sys/sep/regs/gen/sv/sep_addrmap_pkg.sv:93). The bridge drives paddr as axi_pkg::aligned_addr for the 32-bit data width (vendor/pulp-platform/axi/upstream/src/axi_lite_to_apb.sv:305, :333; vendor/pulp-platform/axi/upstream/src/axi_pkg.sv:126-127; hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:344) and '0 when idle (axi_lite_to_apb.sv:286). The largest such address is 0x3FC, and SHADOW_REG_BYTES = ShadowRegBytes = SHADOW_REG_BITS/8 = 8192/8 = 1024 (hw/ip/efuse/rtl/efuse_interface_controller.sv:82, :697; sep_efuse_pkg.sv:318, :330), so addr_out_of_range (efuse_shadow_regs.sv:388, paddr > 0x3FC) is always 0. Waived: the vectors with addr_out_of_range = 1 at :431 and :396. NOT waived: the shadow_ready vectors at :431, and the other vectors at :396."
Condition 2 "2967620591" "(((!shadow_ready)) || addr_out_of_range) 1 -1" (2 "01")
Condition 40 "4061622140" "(shadow_ready && shadow_reg_access && apb_req_pwrite_i && ((!addr_out_of_range)) && ((!apb_resp_q.pready))) 1 -1" (4 "11101")

CHECKSUM: "1519253471 2185227973"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-SENSE-FSM-LITERAL: efuse_sense_state_e is a plain int enum with the four values ST_IDLE, ST_READ, ST_WAIT and ST_FINISHED (hw/ip/efuse/rtl/efuse_shadow_regs.sv:529-531). efuse_sense_state_q takes only efuse_sense_state_d or the reset literal ST_IDLE (:587). efuse_sense_state_d takes only efuse_sense_state_q (:538) or the enum literals at :545, :560, :568, :577 and :582. So the state register always holds one of the four named values, and the default arm of the case at :542 never runs. NOT waived: the four named arms at :543-578. Formal proof (SymbiYosys, abc pdr, unbounded), sep_efuse_wrapper with every input free, the shadow register file rst_ni low in the first cycle only: ast_efuse_sense_state_legal (efuse_sense_state_q is one of the four named values at every clock edge after reset) must PASS. The twin tw_efuse_sense_state_wait (efuse_sense_state_q never reaches ST_WAIT) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_sense_fsm.sby, tasks ast_efuse_sense_state_legal, tw_efuse_sense_state_wait."
Block 86 "3511546701" "efuse_sense_state_d = (fuse_sense_done ? ST_FINISHED : ST_IDLE);"

CHECKSUM: "1519253471 1254827862"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-SENSE-FSM-LITERAL: efuse_sense_state_e is a plain int enum with the four values ST_IDLE, ST_READ, ST_WAIT and ST_FINISHED (hw/ip/efuse/rtl/efuse_shadow_regs.sv:529-531). efuse_sense_state_q takes only efuse_sense_state_d or the reset literal ST_IDLE (:587). efuse_sense_state_d takes only efuse_sense_state_q (:538) or the enum literals at :545, :560, :568, :577 and :582. So the default arm of the case at :542 never runs, and the expression at :582 is never evaluated. NOT waived: every other condition of this instance. Formal proof (SymbiYosys, abc pdr, unbounded), sep_efuse_wrapper with every input free, the shadow register file rst_ni low in the first cycle only: ast_efuse_sense_state_legal (efuse_sense_state_q is one of the four named values at every clock edge after reset) must PASS. The twin tw_efuse_sense_state_wait (efuse_sense_state_q never reaches ST_WAIT) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_sense_fsm.sby, tasks ast_efuse_sense_state_legal, tw_efuse_sense_state_wait."
Condition 22 "2300353501" "(fuse_sense_done ? ST_FINISHED : ST_IDLE) 1 -1" (1 "0")
Condition 22 "2300353501" "(fuse_sense_done ? ST_FINISHED : ST_IDLE) 1 -1" (2 "1")

CHECKSUM: "1519253471 526631190"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-SENSE-FSM-LITERAL: efuse_sense_state_e is a plain int enum with the four values ST_IDLE, ST_READ, ST_WAIT and ST_FINISHED (hw/ip/efuse/rtl/efuse_shadow_regs.sv:529-531). efuse_sense_state_q takes only efuse_sense_state_d or the reset literal ST_IDLE (:587). efuse_sense_state_d takes only efuse_sense_state_q (:538) or the enum literals at :545, :560, :568, :577 and :582. So the default arm of the case at :542 never runs. NOT waived: the ST_IDLE, ST_READ, ST_WAIT and ST_FINISHED arms at :542. Formal proof (SymbiYosys, abc pdr, unbounded), sep_efuse_wrapper with every input free, the shadow register file rst_ni low in the first cycle only: ast_efuse_sense_state_legal (efuse_sense_state_q is one of the four named values at every clock edge after reset) must PASS. The twin tw_efuse_sense_state_wait (efuse_sense_state_q never reaches ST_WAIT) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_sense_fsm.sby, tasks ast_efuse_sense_state_legal, tw_efuse_sense_state_wait."
Branch 7 "2766790990" "efuse_sense_state_q" (8) "efuse_sense_state_q default,-,-,-,-,1"
Branch 7 "2766790990" "efuse_sense_state_q" (9) "efuse_sense_state_q default,-,-,-,-,0"

CHECKSUM: "1519253471 526631190"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-ISSUE-SENSE: ISSUE_SENSE defaults to 1'b1 (hw/ip/efuse/rtl/efuse_shadow_regs.sv:48). The SEP shadow register file u_efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:693-724) does not override it. Only the supplementary file sets 1'b0 (:802), and that file is generated only when HasSupplementaryFuses is set (:779), which SEP does not set (SEP-NO-SUPPLEMENTARY-FUSES). So the ISSUE_SENSE=0 arm of the ST_READ branch at efuse_shadow_regs.sv:551 is dead by parameter. NOT waived: the ISSUE_SENSE=1 arm at :551."
Branch 7 "2766790990" "efuse_sense_state_q" (3) "efuse_sense_state_q ST_READ ,-,0,-,-,-"

CHECKSUM: "1519253471 526631190"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-HAS-LC-STATE: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1 on efuse_interface_controller, which passes it to efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:702). The HAS_LC_STATE=0 arm of the transient RMA branch (hw/ip/efuse/rtl/efuse_shadow_regs.sv:693, else at :707-711) is dead by parameter. NOT waived: every other arm of the branch at :605."
Branch 12 "3496769065" "(!rst_ni)" (13) "(!rst_ni) 0,0,0,-,-,-,-,0,-,1,0,-,-,-"

CHECKSUM: "1519253471 1254827862"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
ANNOTATION: "SEP-EFUSE-SHADOW-LC-FORMAL: load_word_in_range is load_word_idx < NumShadowWords over one int unsigned index (hw/ip/efuse/rtl/efuse_shadow_regs.sv:167, :456-457). The SEP shadow file has NumShadowWords = SHADOW_REG_BITS / 32 = 256 (efuse_shadow_regs.sv:87; SHADOW_REG_BITS = sep_efuse_pkg::ShadowRegBits = 8192 at hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:460 and hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:318, :330), and ShadowIdxLcState is 3 (hw/ip/efuse/rtl/efuse_pkg.sv:82). So load_word_idx == ShadowIdxLcState implies load_word_in_range, and the LC_STATE sense condition at efuse_shadow_regs.sv:475-476 never sees load_word_in_range 0 with the index term 1 ([1 1 0 1]). Formal proof (SymbiYosys, abc pdr, unbounded), sep_efuse_wrapper with every input free and no assumption: ast_shadow_lc_idx_in_range PASS; the twin tw_shadow_lc_idx FAIL, and its trace replays the failure, so the sense reaches the LC_STATE word in the model. The assert states a settled-state fact of the RTL, and this row stands on the proof; a coverage hit produced in a zero-width combinational settle is not a state the assert describes. NOT waived: the other vectors of :475. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_shadow_lc.sby, tasks ast_shadow_lc_idx_in_range, tw_shadow_lc_idx."
Condition 4 "1926437782" "(fuse_command_resp_i.valid && ((!fuse_command_resp_i.status)) && load_word_in_range && (load_word_idx == efuse_pkg::ShadowIdxLcState)) 1 -1" (3 "1101")

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_aes_wrapper_s3c_scan.u_aes_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/aes_wrapper.sv:95-102), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Block 30 "2970101142" "req_error_d = 1'b0;"

CHECKSUM: "1041974501 3047409790"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_aes_wrapper_s3c_scan.u_aes_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/aes_wrapper.sv:95-102), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Branch 8 "3464338896" "state_q" (1) "state_q IDLE ,0,1,1,-,-,-,-,-,-,-,-,-"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_hmac_wrapper_s3c_scan.u_hmac_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/hmac_wrapper.sv:86-93), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Block 30 "2970101142" "req_error_d = 1'b0;"

CHECKSUM: "1041974501 3047409790"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_hmac_wrapper_s3c_scan.u_hmac_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/hmac_wrapper.sv:86-93), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Branch 8 "3464338896" "state_q" (1) "state_q IDLE ,0,1,1,-,-,-,-,-,-,-,-,-"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_kmac_wrapper_s3c_scan.u_kmac_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/kmac_wrapper.sv:96-103), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Block 30 "2970101142" "req_error_d = 1'b0;"

CHECKSUM: "1041974501 3047409790"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_kmac_wrapper_s3c_scan.u_kmac_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/kmac_wrapper.sv:96-103), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Branch 8 "3464338896" "state_q" (1) "state_q IDLE ,0,1,1,-,-,-,-,-,-,-,-,-"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/sep_crypto_otbn_wrapper.sv:77-84), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Block 30 "2970101142" "req_error_d = 1'b0;"

CHECKSUM: "1041974501 3047409790"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/sys/sep/rtl/sep_crypto_otbn_wrapper.sv:77-84), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Branch 8 "3464338896" "state_q" (1) "state_q IDLE ,0,1,1,-,-,-,-,-,-,-,-,-"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_csrng_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/ip/drbg/rtl/drbg.sv:246-251), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Block 30 "2970101142" "req_error_d = 1'b0;"

CHECKSUM: "1041974501 3047409790"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_csrng_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/ip/drbg/rtl/drbg.sv:246-251), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Branch 8 "3464338896" "state_q" (1) "state_q IDLE ,0,1,1,-,-,-,-,-,-,-,-,-"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_edn_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/ip/drbg/rtl/drbg.sv:279-284), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Block 30 "2970101142" "req_error_d = 1'b0;"

CHECKSUM: "1041974501 3047409790"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_edn_axi_lite_to_tlul
ANNOTATION: "SEP-A2T-ACKZERO-OFF: this instance keeps ACK_ZERO_STROBE_WRITE at its default 0 (hw/common/axi/axi_lite_to_tlul.sv:31; hw/ip/drbg/rtl/drbg.sv:279-284), so the zero-strobe early-OKAY path at hw/common/axi/axi_lite_to_tlul.sv:152-155 is dead by parameter: its statements and its IDLE branch arm cannot occur. NOT waived: the TL_PUT_REQ write path, the PUT_PARTIAL_DATA path and every other IDLE arm."
Branch 8 "3464338896" "state_q" (1) "state_q IDLE ,0,1,1,-,-,-,-,-,-,-,-,-"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_aes_wrapper_s3c_scan.u_aes_axi_lite_to_tlul
ANNOTATION: "SEP-INTG-GEN-ON: ENABLE_CMD_INTG_GEN and ENABLE_DATA_INTG_GEN keep their default 1 for this instance (hw/common/axi/axi_lite_to_tlul.sv:29-30; hw/sys/sep/rtl/aes_wrapper.sv:95-102), so the else-arm assignments at hw/common/axi/axi_lite_to_tlul.sv:257/:267 that drive the all-ones integrity placeholder are dead by parameter. NOT waived: the generate-on arms at :245/:261."
Block 57 "915842203" "cmd_intg = {tlul_pkg::H2D_CMD_INTG_WIDTH {1'b1}};"
Block 60 "2397383519" "data_intg = {tlul_pkg::DATA_INTG_WIDTH {1'b1}};"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_hmac_wrapper_s3c_scan.u_hmac_axi_lite_to_tlul
ANNOTATION: "SEP-INTG-GEN-ON: ENABLE_CMD_INTG_GEN and ENABLE_DATA_INTG_GEN keep their default 1 for this instance (hw/common/axi/axi_lite_to_tlul.sv:29-30; hw/sys/sep/rtl/hmac_wrapper.sv:86-93), so the else-arm assignments at hw/common/axi/axi_lite_to_tlul.sv:257/:267 that drive the all-ones integrity placeholder are dead by parameter. NOT waived: the generate-on arms at :245/:261."
Block 57 "915842203" "cmd_intg = {tlul_pkg::H2D_CMD_INTG_WIDTH {1'b1}};"
Block 60 "2397383519" "data_intg = {tlul_pkg::DATA_INTG_WIDTH {1'b1}};"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_kmac_wrapper_s3c_scan.u_kmac_axi_lite_to_tlul
ANNOTATION: "SEP-INTG-GEN-ON: ENABLE_CMD_INTG_GEN and ENABLE_DATA_INTG_GEN keep their default 1 for this instance (hw/common/axi/axi_lite_to_tlul.sv:29-30; hw/sys/sep/rtl/kmac_wrapper.sv:96-103), so the else-arm assignments at hw/common/axi/axi_lite_to_tlul.sv:257/:267 that drive the all-ones integrity placeholder are dead by parameter. NOT waived: the generate-on arms at :245/:261."
Block 57 "915842203" "cmd_intg = {tlul_pkg::H2D_CMD_INTG_WIDTH {1'b1}};"
Block 60 "2397383519" "data_intg = {tlul_pkg::DATA_INTG_WIDTH {1'b1}};"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_axi_lite_to_tlul
ANNOTATION: "SEP-INTG-GEN-ON: ENABLE_CMD_INTG_GEN and ENABLE_DATA_INTG_GEN keep their default 1 for this instance (hw/common/axi/axi_lite_to_tlul.sv:29-30; hw/sys/sep/rtl/sep_crypto_otbn_wrapper.sv:77-84), so the else-arm assignments at hw/common/axi/axi_lite_to_tlul.sv:257/:267 that drive the all-ones integrity placeholder are dead by parameter. NOT waived: the generate-on arms at :245/:261."
Block 57 "915842203" "cmd_intg = {tlul_pkg::H2D_CMD_INTG_WIDTH {1'b1}};"
Block 60 "2397383519" "data_intg = {tlul_pkg::DATA_INTG_WIDTH {1'b1}};"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_csrng_axi_lite_to_tlul
ANNOTATION: "SEP-INTG-GEN-ON: ENABLE_CMD_INTG_GEN and ENABLE_DATA_INTG_GEN keep their default 1 for this instance (hw/common/axi/axi_lite_to_tlul.sv:29-30; hw/ip/drbg/rtl/drbg.sv:246-251), so the else-arm assignments at hw/common/axi/axi_lite_to_tlul.sv:257/:267 that drive the all-ones integrity placeholder are dead by parameter. NOT waived: the generate-on arms at :245/:261."
Block 57 "915842203" "cmd_intg = {tlul_pkg::H2D_CMD_INTG_WIDTH {1'b1}};"
Block 60 "2397383519" "data_intg = {tlul_pkg::DATA_INTG_WIDTH {1'b1}};"

CHECKSUM: "1041974501 3774724742"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_edn_axi_lite_to_tlul
ANNOTATION: "SEP-INTG-GEN-ON: ENABLE_CMD_INTG_GEN and ENABLE_DATA_INTG_GEN keep their default 1 for this instance (hw/common/axi/axi_lite_to_tlul.sv:29-30; hw/ip/drbg/rtl/drbg.sv:279-284), so the else-arm assignments at hw/common/axi/axi_lite_to_tlul.sv:257/:267 that drive the all-ones integrity placeholder are dead by parameter. NOT waived: the generate-on arms at :245/:261."
Block 57 "915842203" "cmd_intg = {tlul_pkg::H2D_CMD_INTG_WIDTH {1'b1}};"
Block 60 "2397383519" "data_intg = {tlul_pkg::DATA_INTG_WIDTH {1'b1}};"

CHECKSUM: "3661006289 3087401473"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_biw_obs_fifo
ANNOTATION: "SEP-ESRC-FIFO-INPUT-TIE: entropy_source ties clr_i to 1'b0 (hw/ip/entropy_source/rtl/entropy_source.sv:499) and entropy_churn_enable_i to 1'b0 (hw/ip/entropy_source/rtl/entropy_source.sv:501) on this entropy_fifo instance, so the condition rows that need a 1 on a tied input and the churn true arm cannot occur. NOT waived: the push, pop, full, empty and counter-error terms, and churn_addr/churn_entry/churn_data."
Condition 1 "3834167469" "(push_i & ((~full_prim)) & ((~counter_err)) & ((~clr_i))) 1 -1" (4 "1110")
Condition 2 "750180934" "(pop_i & ((~empty_prim)) & ((~counter_err)) & ((~clr_i))) 1 -1" (4 "1110")
Condition 3 "3059300984" "(push_i & full_prim & ((~clr_i))) 1 -1" (3 "110")
Condition 4 "1666963403" "(pop_i & empty_prim & ((~clr_i))) 1 -1" (3 "110")
Condition 5 "3888848529" "(entropy_churn_enable_i ? ((wdata_i ^ churn_data)) : wdata_i) 1 -1" (2 "1")

CHECKSUM: "3661006289 3240782908"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_biw_obs_fifo
ANNOTATION: "SEP-ESRC-FIFO-INPUT-TIE: entropy_source ties clr_i to 1'b0 (hw/ip/entropy_source/rtl/entropy_source.sv:499) and entropy_churn_enable_i to 1'b0 (hw/ip/entropy_source/rtl/entropy_source.sv:501) on this entropy_fifo instance, so the condition rows that need a 1 on a tied input and the churn true arm cannot occur. NOT waived: the push, pop, full, empty and counter-error terms, and churn_addr/churn_entry/churn_data."
Branch 0 "651385209" "entropy_churn_enable_i" (0) "entropy_churn_enable_i 1"

CHECKSUM: "3661006289 3087401473"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_noise_obs_fifo
ANNOTATION: "SEP-ESRC-FIFO-INPUT-TIE: entropy_source ties entropy_churn_enable_i to 1'b0 (hw/ip/entropy_source/rtl/entropy_source.sv:631) on this entropy_fifo instance, so the condition rows that need a 1 on a tied input and the churn true arm cannot occur. NOT waived: clr_i and its flush condition rows, which follow noise_obs_flush; the push, pop, full, empty and counter-error terms, and churn_addr/churn_entry/churn_data."
Condition 5 "3888848529" "(entropy_churn_enable_i ? ((wdata_i ^ churn_data)) : wdata_i) 1 -1" (2 "1")

CHECKSUM: "3661006289 3240782908"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_noise_obs_fifo
ANNOTATION: "SEP-ESRC-FIFO-INPUT-TIE: entropy_source ties entropy_churn_enable_i to 1'b0 (hw/ip/entropy_source/rtl/entropy_source.sv:631) on this entropy_fifo instance, so the condition rows that need a 1 on a tied input and the churn true arm cannot occur. NOT waived: clr_i and its flush condition rows, which follow noise_obs_flush; the push, pop, full, empty and counter-error terms, and churn_addr/churn_entry/churn_data."
Branch 0 "651385209" "entropy_churn_enable_i" (0) "entropy_churn_enable_i 1"

CHECKSUM: "3661006289 3087401473"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_fifo
ANNOTATION: "SEP-ESRC-FIFO-INPUT-TIE: entropy_source ties clr_i to 1'b0 (hw/ip/entropy_source/rtl/entropy_source.sv:451) on this entropy_fifo instance, so the condition rows that need a 1 on a tied input and the churn true arm cannot occur. NOT waived: entropy_churn_enable_i and the churn arm, which follow the FIFO_CTRL CSR; the push, pop, full, empty and counter-error terms, and churn_addr/churn_entry/churn_data."
Condition 1 "3834167469" "(push_i & ((~full_prim)) & ((~counter_err)) & ((~clr_i))) 1 -1" (4 "1110")
Condition 2 "750180934" "(pop_i & ((~empty_prim)) & ((~counter_err)) & ((~clr_i))) 1 -1" (4 "1110")
Condition 3 "3059300984" "(push_i & full_prim & ((~clr_i))) 1 -1" (3 "110")
Condition 4 "1666963403" "(pop_i & empty_prim & ((~clr_i))) 1 -1" (3 "110")

CHECKSUM: "502612092 1061221744"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_sha256_whitener
ANNOTATION: "SEP-ESRC-WHITENER-READY-TIE: entropy_source ties whitened_ready_i of the SHA-256 whitener to 1'b1 (hw/ip/entropy_source/rtl/entropy_source.sv:436), so in the output phase the implicit else of if (whitened_ready_i) (hw/ip/entropy_source/rtl/entropy_sha256_whitener.sv:138) cannot run: arm 0,1,0 of the branch at :121. NOT waived: the other nine arms, which the bypass, output-ready, input and hashing phases reach."
Branch 1 "3906817518" "bypass_mode" (2) "bypass_mode 0,1,0,-,-,-,-,-"

CHECKSUM: "1752373445 1464796812"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_axis_edn_pool_s3c_scan
ANNOTATION: "SEP-EDN-POOL-CANCEL-TIE: sep_crypto ties endpoint_cancel_i of the pool EDN adapter to '0, so the cancel input and the flush row with clear_i=0, endpoint_cancel_i=1 cannot occur. hw/sys/sep/rtl/sep_crypto.sv:954; hw/ip/drbg/rtl/drbg_axis_edn_adapter.sv:178. NOT waived: clear_i and its flush row, and the crypto EDN adapter cancel input, which is live (hw/sys/sep/rtl/sep_crypto.sv:929)."
Condition 6 "4163802455" "(clear_i || endpoint_cancel_i[0]) 1 -1" (2 "01")

CHECKSUM: "1617802381 1319700504"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_outbound_filter
ANNOTATION: "SEP-OUTFILTER-SKIP-TIED: hw/sys/sep/rtl/sep.sv:1088 ties outbound_filter_skip_i to 1'b0 and hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_peripherals.sv:452 connects it to filter_skip_i, the only driver of that net. So filter_skip_i is 0 and the skip arm of the isolate_write/isolate_read ternaries (hw/ip/axi_filter/rtl/axi_filter_wrap.sv:223,233) cannot occur. NOT waived: the filter_skip_i = 0 vectors and the nested no-match/allow conditions, which filter traffic moves."
Condition 65 "1848364127" "(filter_skip_i ? 1'b0 : (no_write_filter_matches ? BLOCK_BY_DEFAULT : ((!allow_write[write_filter_hit_idx])))) 1 -1" (2 "1")
Condition 67 "2709885922" "(filter_skip_i ? 1'b0 : (no_read_filter_matches ? BLOCK_BY_DEFAULT : ((!allow_read[read_filter_hit_idx])))) 1 -1" (2 "1")

CHECKSUM: "1617802381 4093739576"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_outbound_filter
ANNOTATION: "SEP-OUTFILTER-SKIP-TIED: hw/sys/sep/rtl/sep.sv:1088 ties outbound_filter_skip_i to 1'b0 and hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_peripherals.sv:452 connects it to filter_skip_i, the only driver of that net. So the filter_skip_i = 1 arm of hw/ip/axi_filter/rtl/axi_filter_wrap.sv:223 and :233 is unreachable. NOT waived: the two filter_skip_i = 0 arms (no-match and hit), which filter traffic reaches."
Branch 0 "572651959" "filter_skip_i" (0) "filter_skip_i 1,-"
Branch 1 "2652501629" "filter_skip_i" (0) "filter_skip_i 1,-"

CHECKSUM: "3158703615 363877172"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-FILTERREG-LOADNEXT-CONST: hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:544-550 and :570-576 assign load_next_c = '1 in both the SW-write arm and the HW-write else arm, so START_ADDR and END_ADDR load_next is always 1. The load_next = 0 arm of the storage flop (:555-558, :581-584) is unreachable. NOT waived: the reset arm and the load arm, and the SW/HW write select at :544 and :570."
Branch 22 "1813063680" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 24 "3372078797" "(~arst_n)" (2) "(~arst_n) 0,0"

CHECKSUM: "1978547017 15924970"
MODULE: output_remap_reg
ANNOTATION: "SEP-OUTREMAP-ADDR3-TIED: hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:336,347,404,415 drive s_axil_awaddr/araddr of every output_remap_reg instance as {1'b0, addr[2:0]}, so address bit 3 is 0; hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:137,142,147 build cpuif_addr as {addr[3], 3'b0}, so cpuif_addr, decoded_addr and rd_mux_addr are 0 on every access. The (cpuif_addr == 0) terms at hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:247 and :248 and the (rd_mux_addr == 0) term at :360 are never 0. is_valid_addr = (cpuif_addr < 8) at :249 is always 1, so the ~is_valid_addr term of decoded_err at :250 is never 1. NOT waived: the cpuif_req_masked = 0 vectors and the (1 1) vectors at :247-248, the (0 1) vector at :250, and the (rd_mux_addr == 0) = 1 vector at :360, which every access moves."
Condition 16 "4082264844" "(cpuif_req_masked & (cpuif_addr == 4'b0)) 1 -1" (2 "10")
Condition 17 "610652891" "(cpuif_addr == 4'b0) 1 -1" (1 "0")
Condition 18 "838402075" "(cpuif_req_masked & (cpuif_addr == 4'b0)) 1 -1" (2 "10")
Condition 19 "4285913093" "(cpuif_addr == 4'b0) 1 -1" (1 "0")
Condition 20 "3861521638" "(((~is_valid_addr)) & decoded_req) 1 -1" (2 "10")
Condition 20 "3861521638" "(((~is_valid_addr)) & decoded_req) 1 -1" (3 "11")
Condition 26 "3847193581" "(rd_mux_addr == 4'b0) 1 -1" (1 "0")

CHECKSUM: "1978547017 1795492639"
MODULE: output_remap_reg
ANNOTATION: "SEP-OUTREMAP-ADDR3-TIED: hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:336,347,404,415 drive s_axil_awaddr/araddr of every output_remap_reg instance as {1'b0, addr[2:0]}, so address bit 3 is 0; hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:137,142,147 build cpuif_addr as {addr[3], 3'b0}, so cpuif_addr, decoded_addr and rd_mux_addr are 0 on every access. The rd_mux_addr != 0 arm at hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:360 is unreachable. NOT waived: the rd_mux_addr == 0 arm."
Branch 9 "598101187" "(rd_mux_addr == 4'b0)" (1) "(rd_mux_addr == 4'b0) 0"

CHECKSUM: "2196427632 1402944094"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_cpu.u_ifu_local_alias_remap
ANNOTATION: "SEP-CPU-IFU-AW-ZERO: the VeeR IFU drives awaddr = '0 (vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/ifu/el2_ifu_mem_ctl.sv:1217), and region_size_i is the literal 0x3000_0000 (hw/sys/sep/rtl/sep_cpu.sv:597, hw/sys/sep/rtl/sep_pkg.sv:532). With addr 0, addr >= base holds only for base 0, and then 0 < base + size holds (hw/ip/axi_window_remap/rtl/axi_window_remap.sv:37,42-43), so the (1 0) vector cannot occur. NOT waived: the (0 1) and (1 1) vectors, which SEP_LOCAL_BASE_ADDR moves."
Condition 1 "1033715818" "((slv_req_i.aw.addr >= local_alias_base_i) && ({1'b0, slv_req_i.aw.addr} < local_alias_end)) 1 -1" (2 "10")

CHECKSUM: "1406069112 3030289238"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_cpu
ANNOTATION: "SEP-CPU-DCCM-WR-READBACK-OFF: this build does not define RV_DCCM_WR_READBACK, so vendor/chipsalliance/Cores-VeeR-EL2/upstream/design/lsu/el2_lsu_dccm_ctl.sv:544 assigns dccm_wr_readback_error to 0 and el2_veer_wrapper_dccm_write_readback_error is 0 (hw/sys/sep/rtl/sep_cpu.sv:302). The (0 1) vector of the OR at hw/sys/sep/rtl/sep_cpu.sv:476-477 cannot occur. NOT waived: the (0 0) and (1 0) vectors."
Condition 7 "3728746853" "(el2_veer_wrapper_dccm_ecc_double_error | el2_veer_wrapper_dccm_write_readback_error) 1 -1" (2 "01")

CHECKSUM: "2943195174 3341721594"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-LOADNEXT-CONST-BRANCH: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:1052/1055, :1359/1362, :1385/1388, :1411/1414, :1437/1440, :1463/1466, :1489/1492, :1515/1518 and :1541/1544 assign load_next_c = '1 in both arms of the SW-write test, so load_next is constant 1 for TIMEOUT_CLEAR and the eight PERIPH_BUS_ERR_CLEAR fields, and the implicit else of 'if(load_next)' at :1064, :1371, :1397, :1423, :1449, :1475, :1501, :1527 and :1553 never executes. NOT waived: the reset arm, the load arm, and both arms of the SW-write test."
Branch 34 "4266396544" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 60 "884099970" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 62 "3291265552" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 64 "278621705" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 66 "54238030" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 68 "2224839643" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 70 "553878654" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 72 "2747625622" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 74 "430094635" "(~arst_n)" (2) "(~arst_n) 0,0"

CHECKSUM: "2943195174 3341721594"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-LOADNEXT-CONST-BRANCH: hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:749 and :752 assign load_next_c = '1 in both arms, so REFERENCE_COUNTER load_next is constant 1 and the implicit else of 'if(load_next)' at :761 never executes. NOT waived: the reset arm, the load arm, and both arms of the SW-write test at :747."
Branch 8 "2691458842" "(~arst_n)" (2) "(~arst_n) 0,0"

CHECKSUM: "2943195174 3341721594"
MODULE: sep_cpu_ctrl_reg
ANNOTATION: "SEP-REGBLOCK-LOADNEXT-BRANCH: in each of these field combos every path sets load_next_c to '1 (for example hw/sys/sep/regs/gen/sv/blocks/sep_cpu_ctrl_reg.sv:749,752 and :1052,1055 and :1359,1362), so the implicit else of 'if(field_combo.*.load_next)' in the storage flop at lines 761, 1064, 1371, 1397, 1423, 1449, 1475, 1501, 1527 and 1553 is unreachable. NOT waived: the reset arm and the load arm of each flop, and the load_next branches of fields that software alone loads."
Branch 8 "2691458842" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 34 "4266396544" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 60 "884099970" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 62 "3291265552" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 64 "278621705" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 66 "54238030" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 68 "2224839643" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 70 "553878654" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 72 "2747625622" "(~arst_n)" (2) "(~arst_n) 0,0"
Branch 74 "430094635" "(~arst_n)" (2) "(~arst_n) 0,0"

CHECKSUM: "3595503431 1438720203"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller
ANNOTATION: "SEP-HAS-LC-STATE: hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1 on efuse_interface_controller, which passes it to efuse_shadow_regs (hw/ip/efuse/rtl/efuse_interface_controller.sv:702) and efuse_guard (:913). The statements in the HAS_LC_STATE=0 arms of the APB decode at hw/ip/efuse/rtl/efuse_interface_controller.sv:380-399 belong to the SMC elaboration and do not execute here. NOT waived: the HAS_LC_STATE=1 address-decode statements at :368-379."
Block 9 "784689045" "if (HasSupplementaryFuses)"
Block 10 "2389562709" "if ((apb_mux_req.paddr inside {[EFUSE_MAP_REG_MAP_BASE_ADDR:EfuseMapRegMapEndAddr]}))"
Block 11 "34845944" "efuse_reg_select = SHADOW_REG_MAP;"
Block 12 "1851970861" "if ((apb_mux_req.paddr inside {[EFUSE_CTRL_REG_MAP_BASE_ADDR:EfuseCtrlRegMapEndAddr]}))"
Block 13 "899169261" "efuse_reg_select = EFUSE_CSR_REG_MAP;"
Block 14 "2307960249" "if ((apb_mux_req.paddr inside {[SUPPLEMENTARY_REG_MAP_BASE_ADDR:SupplementaryRegMapEndAddr]}))"
Block 15 "847984905" "efuse_reg_select = SUPPLEMENTARY_SHADOW_REG_MAP;"
Block 16 "1361747537" "efuse_reg_select = ERR_DECODE;"
Block 17 "2689611509" "if (((apb_mux_req.paddr >= EFUSE_MAP_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseMapRegMapEndAddr)))"
Block 18 "1265735017" "efuse_reg_select = SHADOW_REG_MAP;"
Block 19 "4201260865" "if (((apb_mux_req.paddr >= EFUSE_CTRL_REG_MAP_BASE_ADDR) && (apb_mux_req.paddr <= EfuseCtrlRegMapEndAddr)))"
Block 20 "906343543" "efuse_reg_select = EFUSE_CSR_REG_MAP;"
Block 21 "2080360702" "efuse_reg_select = ERR_DECODE;"

CHECKSUM: "246104590 906278174"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
ANNOTATION: "SEP-SEC-DIS-REV-CELL-HIGH: hw/ip/efuse/rtl/efuse_token_processing.sv:323-330 feed in_i[0] from high[0] with src_high_i tied to 1'b1. prim_rev_cell drives hi_o from src_high_i and out_o from in_i (hw/common/ocah_prim/rtl/prim_rev_cell.sv), so tt_rev_d_out[0] is always 1 and the vector with tt_rev_d_out[0]=0 at :332 cannot occur. NOT waived: the vectors where sec_disable_token_match moves."
Condition 28 "3040491567" "(tt_rev_d_out[0] && (sec_disable_token_match == TOKEN_MATCH_CODE)) 1 -1" (1 "01")

CHECKSUM: "2839634802 1037641077"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_cpu
ANNOTATION: "SEP-KM-VROM-NOT-DECODED: without the simulation-only OCAH_KM_VROM define (hw/ip/key_manager/rtl/picorv32_wrapper.sv:327) the wrapper ties is_vrom_addr and is_la_vrom_addr to 1'b0 (hw/ip/key_manager/rtl/picorv32_wrapper.sv:348-349) and vrom_mem_ready and vrom_mem_rdata to 0 (:601-602); vrom_mem_valid and vrom_mem_la_read are gated by those decodes (:458,463). So the MEM_RDATA_SEL_VROM assignments at :499 and :513 and the vrom_mem_rdata read arm at :531 never execute. NOT waived: the ROM, SRAM and peripheral decode and their read-data arms."
Block 15 "2468130845" "mem_rdata_sel_q <= MEM_RDATA_SEL_VROM;"
Block 24 "1467059761" "mem_rdata_sel = MEM_RDATA_SEL_VROM;"
Block 30 "2685447353" "mem_rdata = vrom_mem_rdata;"

CHECKSUM: "2839634802 4240846735"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_cpu
ANNOTATION: "SEP-KM-ROMBASE-ZERO: RomBase is km_intf_pkg::RomBaseAddr = 32'h0 (hw/ip/key_manager/rtl/picorv32_wrapper.sv:149; hw/ip/key_manager/rtl/km_intf_pkg.sv:135), so the unsigned compares mem_addr >= RomBase (hw/ip/key_manager/rtl/picorv32_wrapper.sv:316) and mem_la_addr >= RomBase (:322) are always true and row 01 cannot occur. NOT waived: the <= RomEnd term."
Condition 6 "2153538183" "((mem_addr >= RomBase) && (mem_addr <= RomEnd)) 1 -1" (1 "01")
Condition 9 "2824659452" "((mem_la_addr >= RomBase) && (mem_la_addr <= RomEnd)) 1 -1" (1 "01")

CHECKSUM: "2822392761 1427400330"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_key_csr
ANNOTATION: "SEP-KVSHIM-IRQ-NEXT-UNASSIGNED: hwif_in is abr_key_hwif_in (hw/sys/sep/rtl/sep_crypto_abr_wrapper.sv:246), driven only by u_sep_abr_kv_shim hwif_o (:271), which sets it to '{default: '0} (hw/sys/sep/rtl/sep_abr_kv_shim.sv:165) and drives MLKEM_SHARED_KEY.IRQ_STATUS.key_valid only through hwset (:192), so IRQ_STATUS.key_valid.next holds 0 and the stickybit arm (hw/ip/key_manager/regs/gen/sv/abr_wrapper_key_reg.sv:916-918) cannot run. NOT waived: the software write-1-clear arm (:913-915) and the hwset arm (:919-921), which a key transfer and a CSR write reach."
Block 811 "813441282" "next_c = '1;"

CHECKSUM: "2822392761 691896667"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_key_csr
ANNOTATION: "SEP-KVSHIM-IRQ-NEXT-UNASSIGNED: hwif_in is abr_key_hwif_in (hw/sys/sep/rtl/sep_crypto_abr_wrapper.sv:246), driven only by u_sep_abr_kv_shim hwif_o (:271), which sets it to '{default: '0} (hw/sys/sep/rtl/sep_abr_kv_shim.sv:165) and drives MLKEM_SHARED_KEY.IRQ_STATUS.key_valid only through hwset (:192), so IRQ_STATUS.key_valid.next holds 0 and the stickybit arm (hw/ip/key_manager/regs/gen/sv/abr_wrapper_key_reg.sv:916-918) cannot run. NOT waived: the software write-1-clear arm (:913-915) and the hwset arm (:919-921), which a key transfer and a CSR write reach."
Branch 15 "2938047971" "(decoded_reg_strb.MLKEM_SHARED_KEY.IRQ_STATUS && decoded_req_is_wr)" (1) "(decoded_reg_strb.MLKEM_SHARED_KEY.IRQ_STATUS && decoded_req_is_wr) 0,1,-"

CHECKSUM: "211929858 3675429162"
ANNOTATION: "SEP-ISOLATE-SEQ-FSM-LITERAL: isolate_state_e is a 2-bit enum with the three values ST_RESET, ST_DRAIN and ST_RUN (hw/sys/sep/rtl/sep_isolate_rst_seq.sv:30-34). state_q takes only state_d or the reset literal ST_RESET (:65). state_d takes only state_q (:40) or the enum literals ST_DRAIN (:45), ST_RESET (:50, :58) and ST_RUN (:55). So state_q is never 2'b11 and the default arm of the case at :42 never runs. NOT waived: the ST_RUN, ST_DRAIN and ST_RESET arms at :42 and the reset branches at :65 and :69. Formal proof (SymbiYosys, abc pdr, unbounded), sep_isolate_rst_seq with every input free, rst_ni low in the first cycle only: ast_isolate_state_legal (state_q is ST_RESET, ST_DRAIN or ST_RUN at every clock edge after reset) must PASS. The twin tw_isolate_state_drain (state_q never reaches ST_DRAIN) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_isolate_fsm.sby, tasks ast_isolate_state_legal, tw_isolate_state_drain."
MODULE: sep_isolate_rst_seq
Branch 0 "2997770946" "state_q" (6) "state_q default,-,-,-"

CHECKSUM: "211929858 1909527886"
ANNOTATION: "SEP-ISOLATE-SEQ-FSM-LITERAL: isolate_state_e is a 2-bit enum with the three values ST_RESET, ST_DRAIN and ST_RUN (hw/sys/sep/rtl/sep_isolate_rst_seq.sv:30-34). state_q takes only state_d or the reset literal ST_RESET (:65). state_d takes only state_q (:40) or the enum literals ST_DRAIN (:45), ST_RESET (:50, :58) and ST_RUN (:55). So state_q is never 2'b11 and the default arm of the case at :42 never runs. NOT waived: the ST_RUN, ST_DRAIN and ST_RESET arms at :42 and the reset branches at :65 and :69. Formal proof (SymbiYosys, abc pdr, unbounded), sep_isolate_rst_seq with every input free, rst_ni low in the first cycle only: ast_isolate_state_legal (state_q is ST_RESET, ST_DRAIN or ST_RUN at every clock edge after reset) must PASS. The twin tw_isolate_state_drain (state_q never reaches ST_DRAIN) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_isolate_fsm.sby, tasks ast_isolate_state_legal, tw_isolate_state_drain."
MODULE: sep_isolate_rst_seq
Block 11 "361841972" "state_d = ST_RESET;"

// ---- SEP-KM-DRBG-LIT-01: 302 tvalid&&tready [1 0] ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-01: line hw/ip/key_manager/rtl/km_drbg_sampler.sv:302 sits under if (state_q == ST_REQUEST || state_q == ST_BYTE_ASSEMBLY) (:297); tready is assigned only at hw/ip/key_manager/rtl/km_drbg_sampler.sv:340 (default 1'b0), :360 (ST_REQUEST arm, 1'b1) and :371 (ST_BYTE_ASSEMBLY arm, 1'b1) of the always_comb case on state_q (:348), so tready is 1 wherever :302 is evaluated. NOT waived: the other rows 01 and 11 of this condition."
Condition 8 "693035218" "(tvalid && tready) 1 -1" (2 "10")
// ---- SEP-KM-DRBG-LIT-02: 322 RESPOND with rresp != 0 ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-02: data_read_rresp defaults to 2'b00 (hw/ip/key_manager/rtl/km_drbg_sampler.sv:343) and the ST_RESPOND arm assigns 2'b00 (:380); 2'b10 is assigned only in the ST_TIMEOUT and ST_STREAM_ERR arms (:386, :393), so state_q == ST_RESPOND gives data_read_rresp == 2'b00 at :322. NOT waived: rows 0111 and 1111 of this condition (rows 1011 and 1101: SEP-KM-DRBG-SLOT-FORMAL)."
Condition 16 "2668457724" "((state_q == ST_RESPOND) && slot_valid && slot_is_data && (data_read_rresp == 2'b0)) 1 -1" (4 "1110")
// ---- SEP-KM-DRBG-LIT-03: 333 tready 1 outside REQUEST/BYTE_ASSEMBLY ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-03: tready is assigned only at hw/ip/key_manager/rtl/km_drbg_sampler.sv:340 (default 1'b0), :360 (ST_REQUEST arm, 1'b1) and :371 (ST_BYTE_ASSEMBLY arm, 1'b1) of the always_comb case on state_q (:348), so tready 1 at hw/ip/key_manager/rtl/km_drbg_sampler.sv:335 (OCAH_FFLNR enable, macro at :333) implies state_q is ST_REQUEST or ST_BYTE_ASSEMBLY. NOT waived: the other rows 0111, 1101, 1110 (separate block) and 1111 of this condition."
Condition 23 "959413222" "(warm_rst_ni && ((state_q == ST_REQUEST) || (state_q == ST_BYTE_ASSEMBLY)) && tvalid && tready) 1 -1" (2 "1011")
// ---- SEP-KM-DRBG-LIT-04: 333 tready 0 in REQUEST/BYTE_ASSEMBLY ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-04: tready is assigned only at hw/ip/key_manager/rtl/km_drbg_sampler.sv:340 (default 1'b0), :360 (ST_REQUEST arm, 1'b1) and :371 (ST_BYTE_ASSEMBLY arm, 1'b1) of the always_comb case on state_q (:348), so state_q in ST_REQUEST or ST_BYTE_ASSEMBLY gives tready 1 at hw/ip/key_manager/rtl/km_drbg_sampler.sv:335 (OCAH_FFLNR enable, macro at :333). NOT waived: the other rows 0111, 1011 (separate block), 1101 and 1111 of this condition."
Condition 23 "959413222" "(warm_rst_ni && ((state_q == ST_REQUEST) || (state_q == ST_BYTE_ASSEMBLY)) && tvalid && tready) 1 -1" (4 "1110")
// ---- SEP-KM-DRBG-LIT-05: 365 tvalid&&tready [1 0] ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-05: hw/ip/key_manager/rtl/km_drbg_sampler.sv:365 sits in the ST_REQUEST arm after tready = 1'b1 (:360); tready has no later assignment in that arm (other assignments only :340, :371). NOT waived: the other rows 01 and 11 of this condition."
Condition 28 "1280820825" "(tvalid && tready) 1 -1" (2 "10")
// ---- SEP-KM-DRBG-LIT-06: 376 tvalid&&tready&&bytes==4 [1 0 1] ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-06: hw/ip/key_manager/rtl/km_drbg_sampler.sv:376 sits in the ST_BYTE_ASSEMBLY arm after tready = 1'b1 (:371); tready has no later assignment in that arm (other assignments only :340, :360). NOT waived: the other rows 011, 110 and 111 of this condition."
Condition 30 "1898081027" "(tvalid && tready && (data_bytes_next == 3'd4)) 1 -1" (2 "101")
// ---- SEP-KM-DRBG-LIT-07: 435 prefetch_tready 1 outside REQUEST/BYTE_ASSEMBLY ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-07: prefetch_tready = (prefetch_state_q == ST_REQUEST || prefetch_state_q == ST_BYTE_ASSEMBLY) && !(slot_valid && slot_is_data) (hw/ip/key_manager/rtl/km_drbg_sampler.sv:485-487), so prefetch_tready 1 forces the first term of hw/ip/key_manager/rtl/km_drbg_sampler.sv:435-436 to 1. NOT waived: the other rows 101, 110 and 111 of this condition."
Condition 34 "1870143519" "(((prefetch_state_q == ST_REQUEST) || (prefetch_state_q == ST_BYTE_ASSEMBLY)) && tvalid && prefetch_tready) 1 -1" (1 "011")
// ---- SEP-KM-DRBG-LIT-08: 457 stream_err_pulse with tvalid 1 ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-08: the first term of hw/ip/key_manager/rtl/km_drbg_sampler.sv:457-459 is 0 only with stream_err_pulse 1; stream_err_pulse = tvalid_q && !drbg_tready_q && !tvalid (:274) needs tvalid 0, which contradicts the third term tvalid 1 in the same cycle. NOT waived: the other rows 1011 (separate block), 1101, 1110 and 1111 of this condition."
Condition 41 "3823877458" "(( ! (stream_err_pulse && (prefetch_state_q != ST_IDLE)) ) && ((prefetch_state_q == ST_REQUEST) || (prefetch_state_q == ST_BYTE_ASSEMBLY)) && tvalid && prefetch_tready) 1 -1" (1 "0111")
// ---- SEP-KM-DRBG-LIT-09: 457 prefetch_tready 1 outside REQUEST/BYTE_ASSEMBLY ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-09: prefetch_tready = (prefetch_state_q == ST_REQUEST || prefetch_state_q == ST_BYTE_ASSEMBLY) && !(slot_valid && slot_is_data) (hw/ip/key_manager/rtl/km_drbg_sampler.sv:485-487), so prefetch_tready 1 forces the second term of hw/ip/key_manager/rtl/km_drbg_sampler.sv:457-459 to 1. NOT waived: the other rows 0111 (separate block), 1101, 1110 and 1111 of this condition."
Condition 41 "3823877458" "(( ! (stream_err_pulse && (prefetch_state_q != ST_IDLE)) ) && ((prefetch_state_q == ST_REQUEST) || (prefetch_state_q == ST_BYTE_ASSEMBLY)) && tvalid && prefetch_tready) 1 -1" (2 "1011")
// ---- SEP-KM-DRBG-LIT-10: 492 state_d STREAM_ERR without stream_err_pulse ----
CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-LIT-10: state_d is assigned ST_STREAM_ERR only at hw/ip/key_manager/rtl/km_drbg_sampler.sv:362 and :373, both under if (stream_err_pulse); the default state_d = state_q (:339) never holds it there because the ST_STREAM_ERR arm assigns ST_IDLE (:395), so state_d == ST_STREAM_ERR at :492 implies stream_err_pulse 1. NOT waived: the other rows 000, 001 and 100 of this condition."
Condition 78 "2492250508" "((state_d == ST_TIMEOUT) || (state_d == ST_STREAM_ERR) || stream_err_pulse) 1 -1" (3 "010")

CHECKSUM: "1014998832 1028263670"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-KM-DRBG-SLOT-FORMAL: in hw/ip/key_manager/rtl/km_drbg_sampler.sv data_read_done is 1 only in the ST_IDLE arm that returns a prefetched word for a DATA read in the slot (:350-354), ST_RESPOND (:381), ST_TIMEOUT (:387) and ST_STREAM_ERR (:394); the DATA-read FSM leaves ST_IDLE only for a DATA read in the slot that is not done and only with prefetched_valid 0 (:349-357); the slot keeps that read until data_read_done sets slot_done (:91,115-118,125-152); a prefetch beat cannot complete while a DATA read holds the slot (:485-487); prefetch_state_q leaves ST_IDLE only with prefetch_pending 1 and every branch that clears prefetch_pending returns it to ST_IDLE (:406-449,472-481). So data_read_done never occurs without a DATA read in the slot (:147 rows 011 and 101, :155 rows 1011 and 1101, :322 rows 1011 and 1101), prefetched_valid never occurs outside state_q and state_d ST_IDLE (:403 rows 11101 and 11110), and the prefetch FSM is never out of ST_IDLE without prefetch_pending (:443 row 011). Formal proof (SymbiYosys, abc pdr, unbounded), km_drbg_sampler with its register block, AXI-Lite port, DRBG stream and warm reset free, cold reset low in the first cycle only: ast_km_drbg_done_in_slot, ast_km_drbg_prefetch_idle_fsm and ast_km_drbg_prefetch_run_pending PASS; the twins tw_km_drbg_done_seen, tw_km_drbg_reg_slot, tw_km_drbg_prefetched_seen, tw_km_drbg_prefetch_used, tw_km_drbg_prefetch_running and tw_km_drbg_pending_seen FAIL, and each trace replays the failure. NOT waived: :147 rows 110 and 111; :155 rows 0111, 1110 and 1111; :322 rows 0111 and 1111 (row 1110 is SEP-KM-DRBG-LIT-02); :403 rows 01111, 10111, 11011 and 11111; :443 rows 101, 110 and 111. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_km_drbg_sampler.sby, tasks ast_km_drbg_done_in_slot, ast_km_drbg_prefetch_idle_fsm, ast_km_drbg_prefetch_run_pending, tw_km_drbg_done_seen, tw_km_drbg_reg_slot, tw_km_drbg_prefetched_seen, tw_km_drbg_prefetch_used, tw_km_drbg_prefetch_running, tw_km_drbg_pending_seen."
Condition 1 "1022953173" "(slot_valid && slot_is_data && data_read_done) 1 -1" (1 "011")
Condition 1 "1022953173" "(slot_valid && slot_is_data && data_read_done) 1 -1" (2 "101")
Condition 2 "2076564592" "(warm_rst_ni && slot_valid && slot_is_data && data_read_done) 1 -1" (2 "1011")
Condition 2 "2076564592" "(warm_rst_ni && slot_valid && slot_is_data && data_read_done) 1 -1" (3 "1101")
Condition 16 "2668457724" "((state_q == ST_RESPOND) && slot_valid && slot_is_data && (data_read_rresp == 2'b0)) 1 -1" (2 "1011")
Condition 16 "2668457724" "((state_q == ST_RESPOND) && slot_valid && slot_is_data && (data_read_rresp == 2'b0)) 1 -1" (3 "1101")
Condition 69 "3644610539" "(slot_valid && slot_is_data && prefetched_valid && (state_q == ST_IDLE) && (state_d == ST_IDLE)) 1 -1" (4 "11101")
Condition 69 "3644610539" "(slot_valid && slot_is_data && prefetched_valid && (state_q == ST_IDLE) && (state_d == ST_IDLE)) 1 -1" (5 "11110")
Condition 39 "810416008" "((prefetch_state_q == ST_IDLE) && ((!prefetched_valid)) && ((!prefetch_pending))) 1 -1" (1 "011")

CHECKSUM: "4188337468 4097361296"
ANNOTATION: "SEP-KM-MBOX-SEP-DECODE-SPLIT: the SEP-side mailbox decode defines sep_aw_is_reg_block = !sep_aw_is_write_data and sep_ar_is_reg_block = !sep_ar_is_read_data (hw/ip/key_manager/rtl/km_mailbox.sv:156-159), so for any address exactly one of each pair is 1. The last arm of the aw_ready ternary (:346-347) and of the ar_ready ternary (:358-359), taken when both terms are 0, is never taken. NOT waived: the register-block and FIFO arms of both ternaries."
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox
Branch 0 "3503555535" "sep_aw_is_reg_block" (2) "sep_aw_is_reg_block 0,0"
Branch 3 "2028075800" "sep_ar_is_reg_block" (2) "sep_ar_is_reg_block 0,0"

// ---- SEP-ESRC-FIFO-PARITY-EMPTY: entropy FIFO parity_error_o empty gate ----
CHECKSUM: "3661006289 3087401473"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_fifo
ANNOTATION: "SEP-ESRC-FIFO-PARITY-EMPTY: hw/ip/entropy_source/rtl/entropy_fifo.sv:154 assigns parity_error_detected = (expected_parity != stored_parity) & ~empty_prim, so parity_error_detected 1 implies ~empty_prim 1 in the same cycle, and row 10 of the :160 parity_error_o condition (parity_error_detected 1, ~empty_prim 0) cannot occur. NOT waived: row 01 (FIFO not empty, parity good) and row 11 (a parity fault on a buffered word)."
Condition 8 "1435483706" "(parity_error_detected & ((~empty_prim))) 1 -1" (2 "10")
CHECKSUM: "3661006289 3087401473"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_biw_obs_fifo
ANNOTATION: "SEP-ESRC-FIFO-PARITY-EMPTY: hw/ip/entropy_source/rtl/entropy_fifo.sv:154 assigns parity_error_detected = (expected_parity != stored_parity) & ~empty_prim, so parity_error_detected 1 implies ~empty_prim 1 in the same cycle, and row 10 of the :160 parity_error_o condition (parity_error_detected 1, ~empty_prim 0) cannot occur. NOT waived: row 01 (FIFO not empty, parity good) and row 11 (a parity fault on a buffered word)."
Condition 8 "1435483706" "(parity_error_detected & ((~empty_prim))) 1 -1" (2 "10")
CHECKSUM: "3661006289 3087401473"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_noise_obs_fifo
ANNOTATION: "SEP-ESRC-FIFO-PARITY-EMPTY: hw/ip/entropy_source/rtl/entropy_fifo.sv:154 assigns parity_error_detected = (expected_parity != stored_parity) & ~empty_prim, so parity_error_detected 1 implies ~empty_prim 1 in the same cycle, and row 10 of the :160 parity_error_o condition (parity_error_detected 1, ~empty_prim 0) cannot occur. NOT waived: row 01 (FIFO not empty, parity good) and row 11 (a parity fault on a buffered word)."
Condition 8 "1435483706" "(parity_error_detected & ((~empty_prim))) 1 -1" (2 "10")

CHECKSUM: "1978547017 15924970"
MODULE: output_remap_reg
ANNOTATION: "SEP-SYSCSR-DEMUX-SERIAL: Every SEP instance of output_remap_reg (gen_ap_output_remap_reg[0:15].u_ap_output_remap_reg at hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:331 and gen_stee_output_remap_reg[0:15].u_stee_output_remap_reg at :399) has its s_axil port fed by one master port of an axi_lite_demux with MaxTrans=1 and FallThrough=0 (sep_system_csr.sv:303-318 and :369-384, MaxTrans at :312 and :378), and by nothing else. The demux and the regblock both reset on rst_ni. In vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv the R and B select FIFOs are Depth=MaxTrans (:403, :322). AR: mst ar_valid needs ~r_fifo_full (:395); r_fifo pushes on the AR handshake (:399) and pops only on the R handshake (:450). W: mst w_valid needs ~b_fifo_full (:314); b_fifo pushes on the W handshake (:318, :333) and pops only on the B handshake (:362). So a second AR (W) reaches the regblock only after the first R (B) handshake. The regblock returns R (B) only after ar_accept (aw_accept): cpuif_req_stall_rd and cpuif_req_stall_wr are tied 0 (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:220-221), so cpuif_rd_ack and cpuif_wr_ack fire only in the accept cycle, and R and B come only from the response buffer that the ack fills. ar_accept (aw_accept) clears axil_arvalid (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:82) and axil_wvalid (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:93). Then s_axil_arready = !axil_arvalid || axil_ar_accept (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:115) and s_axil_wready = !axil_wvalid || axil_aw_accept (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:117) are 1 whenever s_axil_arvalid or s_axil_wvalid is 1. Row 10 (valid 1, ready 0) of the W condition at hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:99 cannot occur. Formal proof (SymbiYosys, abc pdr, unbounded), the demux, the regblock and the SLVERR slave with the demux slave request free, rst_ni low in the first cycle only: ast_syscsr_w_row10 PASS; the twins tw_syscsr_ar_valid, tw_syscsr_ar_ready_low, tw_syscsr_w_valid, tw_syscsr_w_ready_low, tw_syscsr_aw_row10, tw_syscsr_r_valid and tw_syscsr_b_valid FAIL, and each trace replays the failure. NOT waived: row 10 of the AR condition at hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:84, which has no proof; the AW condition at hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:95. The AW select FIFO pops on the W handshake (:318), not on B, so a second AW can meet a held first AW while a read wins the dispatch. W without its AW: the demux pushes the W select FIFO in the cycle it offers the AW to a master port (vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv:255-258), and mst w_valid needs ~w_fifo_empty (:314), so a W reaches a regblock only behind its own AW. The regblock sets axil_awvalid on the AW handshake (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:96), sets axil_wvalid on the W handshake (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:100), and clears both together on aw_accept (hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:92-93). Row 01 (axil_awvalid 0, axil_wvalid 1) of the write-dispatch condition at hw/ip/output_remap/regs/gen/sv/output_remap_reg.sv:139 cannot occur. Same formal setup: ast_syscsr_w_only (no regblock holds W without its AW) PASS; the twins tw_syscsr_w_held and tw_syscsr_aw_only FAIL, and each trace replays the failure. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_syscsr_outremap.sby, tasks ast_syscsr_w_row10, tw_syscsr_ar_valid, tw_syscsr_ar_ready_low, tw_syscsr_w_valid, tw_syscsr_w_ready_low, tw_syscsr_aw_row10, tw_syscsr_r_valid, tw_syscsr_b_valid, ast_syscsr_w_only, tw_syscsr_w_held, tw_syscsr_aw_only."
Condition 3 "2335059135" "(s_axil_wvalid && s_axil_wready) 1 -1" (2 "10")
Condition 13 "2222823787" "(axil_awvalid && axil_wvalid) 1 -1" (1 "01")

CHECKSUM: "2873109842 3808596618"
MODULE: alias_remap_reg
ANNOTATION: "SEP-SYSCSR-DEMUX-SERIAL: Every SEP instance of alias_remap_reg (gen_local_master_alias_remap_reg[0:15].u_local_masters_alias_remap_reg at hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:265) has its s_axil port fed by one master port of an axi_lite_demux with MaxTrans=1 and FallThrough=0 (sep_system_csr.sv:235-250, MaxTrans at :244), and by nothing else. The demux and the regblock both reset on rst_ni. In vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv the R and B select FIFOs are Depth=MaxTrans (:403, :322). AR: mst ar_valid needs ~r_fifo_full (:395); r_fifo pushes on the AR handshake (:399) and pops only on the R handshake (:450). W: mst w_valid needs ~b_fifo_full (:314); b_fifo pushes on the W handshake (:318, :333) and pops only on the B handshake (:362). So a second AR (W) reaches the regblock only after the first R (B) handshake. The regblock returns R (B) only after ar_accept (aw_accept): cpuif_req_stall_rd and cpuif_req_stall_wr are tied 0 (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:220-221), so cpuif_rd_ack and cpuif_wr_ack fire only in the accept cycle, and R and B come only from the response buffer that the ack fills. ar_accept (aw_accept) clears axil_arvalid (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:82) and axil_wvalid (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:93). Then s_axil_arready = !axil_arvalid || axil_ar_accept (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:115) and s_axil_wready = !axil_wvalid || axil_aw_accept (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:117) are 1 whenever s_axil_arvalid or s_axil_wvalid is 1. Row 10 (valid 1, ready 0) of the W condition at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:99 cannot occur. Formal proof (SymbiYosys, abc pdr, unbounded), the demux, the regblock and the SLVERR slave with the demux slave request free, rst_ni low in the first cycle only: ast_syscsr_w_row10 PASS; the twins tw_syscsr_ar_valid, tw_syscsr_ar_ready_low, tw_syscsr_w_valid, tw_syscsr_w_ready_low, tw_syscsr_aw_row10, tw_syscsr_r_valid and tw_syscsr_b_valid FAIL, and each trace replays the failure. NOT waived: row 10 of the AR condition at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:84, which has no proof; the AW condition at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:95. The AW select FIFO pops on the W handshake (:318), not on B, so a second AW can meet a held first AW while a read wins the dispatch. W without its AW: the demux pushes the W select FIFO in the cycle it offers the AW to a master port (vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv:255-258), and mst w_valid needs ~w_fifo_empty (:314), so a W reaches a regblock only behind its own AW. The regblock sets axil_awvalid on the AW handshake (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:96), sets axil_wvalid on the W handshake (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:100), and clears both together on aw_accept (hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:92-93). Row 01 (axil_awvalid 0, axil_wvalid 1) of the write-dispatch condition at hw/ip/axi_alias_remap/regs/gen/sv/alias_remap_reg.sv:139 cannot occur. Same formal setup: ast_syscsr_w_only (no regblock holds W without its AW) PASS; the twins tw_syscsr_w_held and tw_syscsr_aw_only FAIL, and each trace replays the failure. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_syscsr_aliasremap.sby, tasks ast_syscsr_w_row10, tw_syscsr_ar_valid, tw_syscsr_ar_ready_low, tw_syscsr_w_valid, tw_syscsr_w_ready_low, tw_syscsr_aw_row10, tw_syscsr_r_valid, tw_syscsr_b_valid, ast_syscsr_w_only, tw_syscsr_w_held, tw_syscsr_aw_only."
Condition 3 "2335059135" "(s_axil_wvalid && s_axil_wready) 1 -1" (2 "10")
Condition 13 "2222823787" "(axil_awvalid && axil_wvalid) 1 -1" (1 "01")

CHECKSUM: "3158703615 2271730998"
MODULE: filter_ctrl_reg
ANNOTATION: "SEP-SYSCSR-DEMUX-SERIAL: Every SEP instance of filter_ctrl_reg (gen_outbound_filter_reg[0:31].u_outbound_filter_reg at hw/sys/sep/rtl/sep_system_peripherals/rtl/sep_system_csr.sv:525 and gen_inbound_filter_reg[0:15].u_inbound_filter_reg at :669) has its s_axil port fed by one master port of an axi_lite_demux with MaxTrans=1 and FallThrough=0 (the per-filter demuxes at sep_system_csr.sv:498-513 and :642-657, MaxTrans at :507 and :651), and by nothing else. The demux and the regblock both reset on rst_ni. In vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv the R and B select FIFOs are Depth=MaxTrans (:403, :322). AR: mst ar_valid needs ~r_fifo_full (:395); r_fifo pushes on the AR handshake (:399) and pops only on the R handshake (:450). W: mst w_valid needs ~b_fifo_full (:314); b_fifo pushes on the W handshake (:318, :333) and pops only on the B handshake (:362). So a second AR (W) reaches the regblock only after the first R (B) handshake. The regblock returns R (B) only after ar_accept (aw_accept): cpuif_req_stall_rd and cpuif_req_stall_wr are tied 0 (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:221-222), so cpuif_rd_ack and cpuif_wr_ack fire only in the accept cycle, and R and B come only from the response buffer that the ack fills. ar_accept (aw_accept) clears axil_arvalid (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:83) and axil_wvalid (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:94). Then s_axil_arready = !axil_arvalid || axil_ar_accept (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:116) and s_axil_wready = !axil_wvalid || axil_aw_accept (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:118) are 1 whenever s_axil_arvalid or s_axil_wvalid is 1. Row 10 (valid 1, ready 0) of the AR condition at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:85 and the W condition at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:100 cannot occur. Formal proof (SymbiYosys, abc pdr, unbounded), the demux, the regblock and the SLVERR slave with the demux slave request free, rst_ni low in the first cycle only: ast_syscsr_ar_row10 and ast_syscsr_w_row10 PASS; the twins tw_syscsr_ar_valid, tw_syscsr_ar_ready_low, tw_syscsr_w_valid, tw_syscsr_w_ready_low, tw_syscsr_aw_row10, tw_syscsr_r_valid and tw_syscsr_b_valid FAIL, and each trace replays the failure. AW: the per-filter cc_stream_throttle in front of each lock demux (sep_system_csr.sv:474-487 and :618-631, MaxNumPending 1, credit_i 1) offers an AW to the demux only while no earlier write of the entry waits for its B: req_valid_o = req_valid_i & credit_available (vendor/pulp-platform/common_cells/upstream/src/cc_stream_throttle.sv:73, :76), the count rises on the AW handshake (:62-63) and falls only on the B handshake (:67-68). The regblock returns B only after aw_accept, which clears axil_awvalid (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:93). So when the next AW reaches the regblock, axil_awvalid is 0 and s_axil_awready = !axil_awvalid || axil_aw_accept (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:117) is 1. Row 10 (valid 1, ready 0) of the AW condition at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:96 cannot occur. A write to a locked filter does not change this: the lock demux sends its AW and W to the locked master port (mst_reqs_o {locked_reg_req, filter_reg_req}, sep_system_csr.sv:521 and :665, select at :496 and :640), which feeds only the SLVERR slave u_err_slv (sep_system_csr.sv:553-565 and :697-709; axi_err_slv at hw/common/ocah_prim/rtl/prim_axi_lite_err_slv.sv:90-104). The error slave's B returns through the demux and releases the throttle credit, but the regblock does not see that AW, and it sets axil_awvalid only on its own s_axil AW handshake (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:96-97), so axil_awvalid keeps its value. Formal proof, the same model with the throttle in front of the demux and the throttle request free: ast_syscsr_aw_row10 PASS; the twins tw_syscsr_thr_aw_ready_low (the regblock holds an AW) and tw_syscsr_thr_aw_wait (the throttle holds a second AW back) FAIL, and tw_syscsr_aw_row10 FAILs on the model without the throttle, and each trace replays the failure. W without its AW: the demux pushes the W select FIFO in the cycle it offers the AW to a master port (vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv:255-258), and mst w_valid needs ~w_fifo_empty (:314), so a W reaches a regblock only behind its own AW. The regblock sets axil_awvalid on the AW handshake (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:97), sets axil_wvalid on the W handshake (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:101), and clears both together on aw_accept (hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:93-94). Row 01 (axil_awvalid 0, axil_wvalid 1) of the write-dispatch condition at hw/ip/axi_filter/regs/gen/sv/filter_ctrl_reg.sv:140 cannot occur. Same formal setup: ast_syscsr_w_only (no regblock holds W without its AW) PASS; the twins tw_syscsr_w_held and tw_syscsr_aw_only FAIL, and each trace replays the failure. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_syscsr_filter.sby, tasks ast_syscsr_ar_row10, ast_syscsr_w_row10, ast_syscsr_aw_row10, tw_syscsr_ar_valid, tw_syscsr_ar_ready_low, tw_syscsr_w_valid, tw_syscsr_w_ready_low, tw_syscsr_aw_row10, tw_syscsr_r_valid, tw_syscsr_b_valid, ast_syscsr_w_only, tw_syscsr_w_held, tw_syscsr_aw_only, tw_syscsr_thr_aw_ready_low, tw_syscsr_thr_aw_wait."
Condition 1 "719113132" "(s_axil_arvalid && s_axil_arready) 1 -1" (2 "10")
Condition 2 "1034964844" "(s_axil_awvalid && s_axil_awready) 1 -1" (2 "10")
Condition 3 "2335059135" "(s_axil_wvalid && s_axil_wready) 1 -1" (2 "10")
Condition 13 "2222823787" "(axil_awvalid && axil_wvalid) 1 -1" (1 "01")

// ---- SEP-EFUSE-SHIM-FSM-LITERAL: efuse shim read/write FSM default arms ----
CHECKSUM: "1932133072 221523669"
INSTANCE: sep_uvm_top.u_dut.u_sep_ip_integration.u_efuse_interface_shim
ANNOTATION: "SEP-EFUSE-SHIM-FSM-LITERAL: efuse_read_state_e is a plain int enum with the six values ST_READ_IDLE, ST_READ_INIT, ST_READ_SETUP, ST_READ_ACCESS, ST_READ_WAIT and ST_READ_FINISH (hw/ip/efuse/rtl/efuse_interface_shim.sv:160-167). efuse_read_state_q takes only efuse_read_state_d or the reset literal ST_READ_IDLE (:266). efuse_read_state_d takes only efuse_read_state_q (:172) or the enum literals at :192, :201, :217, :228, :243, :246, :259 and :261. So the state register always holds one of the six named values, and the default arm of the case at :183 never runs. NOT waived: the six named arms at :184-260. Formal proof (SymbiYosys, abc pdr, unbounded), efuse_interface_shim with every input free, rst_ni low in the first cycle only: ast_efuse_shim_read_state_legal (efuse_read_state_q is one of the six named values at every clock edge after reset) must PASS. The twin tw_efuse_shim_read_state_init (efuse_read_state_q never reaches ST_READ_INIT) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_shim_fsm.sby, tasks ast_efuse_shim_read_state_legal, tw_efuse_shim_read_state_init."
Block 16 "797960070" "efuse_read_state_d = ST_READ_IDLE;"

CHECKSUM: "1932133072 221523669"
INSTANCE: sep_uvm_top.u_dut.u_sep_ip_integration.u_efuse_interface_shim
ANNOTATION: "SEP-EFUSE-SHIM-FSM-LITERAL: efuse_write_state_e is a plain int enum with the nine values ST_WRITE_IDLE, ST_WRITE_INIT, ST_WRITE_SETUP, ST_WRITE_ACCESS, ST_WRITE_WAIT, ST_WRITE_READ_BACK_SETUP, ST_WRITE_READ_BACK_ACCESS, ST_WRITE_READ_BACK_WAIT and ST_WRITE_FINISH (hw/ip/efuse/rtl/efuse_interface_shim.sv:336-346). efuse_write_state_q takes only efuse_write_state_d or the reset literal ST_WRITE_IDLE (:497). efuse_write_state_d takes only efuse_write_state_q (:351) or the enum literals at :372, :380, :396, :406, :420, :441, :451, :473, :489 and :492. So the state register always holds one of the nine named values, and the default arm of the case at :363 never runs. NOT waived: the nine named arms at :365-490. Formal proof (SymbiYosys, abc pdr, unbounded), efuse_interface_shim with every input free, rst_ni low in the first cycle only: ast_efuse_shim_write_state_legal (efuse_write_state_q is one of the nine named values at every clock edge after reset) must PASS. The twin tw_efuse_shim_write_state_init (efuse_write_state_q never reaches ST_WRITE_INIT) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_shim_fsm.sby, tasks ast_efuse_shim_write_state_legal, tw_efuse_shim_write_state_init."
Block 50 "740864126" "efuse_write_state_d = ST_WRITE_IDLE;"

CHECKSUM: "1932133072 2833372061"
INSTANCE: sep_uvm_top.u_dut.u_sep_ip_integration.u_efuse_interface_shim
ANNOTATION: "SEP-EFUSE-SHIM-FSM-LITERAL: efuse_read_state_e is a plain int enum with the six values ST_READ_IDLE, ST_READ_INIT, ST_READ_SETUP, ST_READ_ACCESS, ST_READ_WAIT and ST_READ_FINISH (hw/ip/efuse/rtl/efuse_interface_shim.sv:160-167). efuse_read_state_q takes only efuse_read_state_d or the reset literal ST_READ_IDLE (:266). efuse_read_state_d takes only efuse_read_state_q (:172) or the enum literals at :192, :201, :217, :228, :243, :246, :259 and :261. So the state register always holds one of the six named values, and the default arm of the case at :183 never runs. NOT waived: the ST_READ_IDLE, ST_READ_INIT, ST_READ_SETUP, ST_READ_ACCESS, ST_READ_WAIT and ST_READ_FINISH arms at :183. Formal proof (SymbiYosys, abc pdr, unbounded), efuse_interface_shim with every input free, rst_ni low in the first cycle only: ast_efuse_shim_read_state_legal (efuse_read_state_q is one of the six named values at every clock edge after reset) must PASS. The twin tw_efuse_shim_read_state_init (efuse_read_state_q never reaches ST_READ_INIT) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_shim_fsm.sby, tasks ast_efuse_shim_read_state_legal, tw_efuse_shim_read_state_init."
Branch 0 "715668509" "efuse_read_state_q" (10) "efuse_read_state_q default,-,-,-,-"

CHECKSUM: "1932133072 2833372061"
INSTANCE: sep_uvm_top.u_dut.u_sep_ip_integration.u_efuse_interface_shim
ANNOTATION: "SEP-EFUSE-SHIM-FSM-LITERAL: efuse_write_state_e is a plain int enum with the nine values ST_WRITE_IDLE, ST_WRITE_INIT, ST_WRITE_SETUP, ST_WRITE_ACCESS, ST_WRITE_WAIT, ST_WRITE_READ_BACK_SETUP, ST_WRITE_READ_BACK_ACCESS, ST_WRITE_READ_BACK_WAIT and ST_WRITE_FINISH (hw/ip/efuse/rtl/efuse_interface_shim.sv:336-346). efuse_write_state_q takes only efuse_write_state_d or the reset literal ST_WRITE_IDLE (:497). efuse_write_state_d takes only efuse_write_state_q (:351) or the enum literals at :372, :380, :396, :406, :420, :441, :451, :473, :489 and :492. So the state register always holds one of the nine named values, and the default arm of the case at :363 never runs. NOT waived: the ST_WRITE_IDLE, ST_WRITE_INIT, ST_WRITE_SETUP, ST_WRITE_ACCESS, ST_WRITE_WAIT, ST_WRITE_READ_BACK_SETUP, ST_WRITE_READ_BACK_ACCESS, ST_WRITE_READ_BACK_WAIT and ST_WRITE_FINISH arms at :363. Formal proof (SymbiYosys, abc pdr, unbounded), efuse_interface_shim with every input free, rst_ni low in the first cycle only: ast_efuse_shim_write_state_legal (efuse_write_state_q is one of the nine named values at every clock edge after reset) must PASS. The twin tw_efuse_shim_write_state_init (efuse_write_state_q never reaches ST_WRITE_INIT) must FAIL, so the FSM moves and the assert is not vacuous. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_shim_fsm.sby, tasks ast_efuse_shim_write_state_legal, tw_efuse_shim_write_state_init."
Branch 5 "1814021850" "efuse_write_state_q" (14) "efuse_write_state_q default,-,-,-,-,-"

// ---- SEP-DMA-CTN-INTG-COND: CTN response integrity error term of the DMA alert ----
CHECKSUM: "2074064173 3353008322"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap.u_secure_dma
ANNOTATION: "SEP-DMA-CTN-INTG-COND: vendor/lowRISC/opentitan/upstream/hw/ip/dma/rtl/secure_dma.sv:225-228 ORs dma_ctn_tlul_rsp_intg_err into alerts[0]. That term is intg_err_o of u_dma_ctn_tlul_host (secure_dma.sv:279, :296), whose tl_i is ctn_tl_d2h_i (secure_dma.sv:298). hw/sys/sep/rtl/sep_dma_wrap.sv:169 connects ctn_tl_d2h_i to ctn_tl_d2h, and sep_dma_wrap.sv:368 assigns ctn_tl_d2h.d_valid = 1'b0. hw/common/tlul/rtl/tlul_adapter_host.sv:155 drives intg_err_o = intg_err_q | intg_err; intg_err is err_o of tlul_rsp_intg_chk (tlul_adapter_host.sv:135), which hw/common/tlul/rtl/tlul_rsp_intg_chk.sv:47 gates with tl_i.d_valid (0), and intg_err_q resets to 0 and sets only on intg_err (tlul_adapter_host.sv:141-146). So dma_ctn_tlul_rsp_intg_err is 0 from reset. The same tie-off is SEP-DMA-CTN-TIED in sep_unreachable_exclusions.el. Excluded: only the vector in which the CTN term alone is 1. NOT waived: the reg_intg_error, dma_host_tlul_rsp_intg_err and dma_state_error vectors and the all-zero vector."
Condition 167 "3374595260" "(reg_intg_error || dma_host_tlul_rsp_intg_err || dma_ctn_tlul_rsp_intg_err || dma_state_error) 1 -1" (3 "0010")

// ---- SEP-DMA-SYS-WRSP-COND: SYS write response terms ----
CHECKSUM: "2074064173 3353008322"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap.u_secure_dma
ANNOTATION: "SEP-DMA-SYS-WRSP-COND: vendor/lowRISC/opentitan/upstream/hw/ip/dma/rtl/secure_dma.sv:601 forms write_rsp_valid from sys_resp_q.grant_vec[SysCmdWrite] and sys_resp_q.error_vld. Those are q_o of prim_flop u_sys_gnt_vec (secure_dma.sv:1557-1564) and u_sys_read_error_valid (secure_dma.sv:1593-1600), with d_i = sys_i.grant_vec and sys_i.error_vld and no ResetValue override, so ResetValue is the default 0 (vendor/lowRISC/opentitan/upstream/hw/ip/prim_generic/rtl/prim_flop.sv:9, :27-33). hw/sys/sep/rtl/sep_dma_wrap.sv:173 ties sys_i to '0, so both flops hold 0 from reset. Excluded: the two vectors in which one term is 1. NOT waived: the all-zero vector."
Condition 45 "2865537381" "(sys_resp_q.grant_vec[SysCmdWrite] | sys_resp_q.error_vld) 1 -1" (2 "01")
Condition 45 "2865537381" "(sys_resp_q.grant_vec[SysCmdWrite] | sys_resp_q.error_vld) 1 -1" (3 "10")

// ---- SEP-DMA-WRAP-FORMAL: abort and busy terms of the DMA register updates ----
CHECKSUM: "2074064173 3353008322"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap.u_secure_dma
ANNOTATION: "SEP-DMA-WRAP-FORMAL: in the FSM always_comb of vendor/lowRISC/opentitan/upstream/hw/ip/dma/rtl/secure_dma.sv (:640-1126), cfg_abort_en sets clear_go and ctrl_state_d = DmaIdle ahead of the state case (:700-702), and chunk_done is 0 by default (:670) and set only inside the case arms (:1069, :1095). STATUS.busy is read-only to software (vendor/lowRISC/opentitan/upstream/hw/ip/dma/data/dma.hjson:612-615); the FSM sets it when it leaves DmaIdle and clears it only with clear_go or abort (secure_dma.sv:1306-1310), and every clear_go goes with ctrl_state_d = DmaIdle (:702, :1059-1060, :1068-1070, :1094-1096, :1107-1108, :1115-1116). So cfg_abort_en 1 with clear_go 0 (:1252 [0 1], :1306 [0 0 1]), cfg_abort_en 1 with chunk_done 1 (:1334 sub-expression [0 1]) and ctrl_state_q not DmaIdle with STATUS.busy 0 (:1313 [0 1 1]) never occur. Formal proof (SymbiYosys, abc pdr, unbounded), sep_dma_wrap with the parameters hw/sys/sep/rtl/sep.sv gives it, the clock modelled explicitly, every input free, the register TL-UL request, the host bridge AXI-Lite response and the SHA-2 ready, done and digest nets cut to free values, and only reset assumptions: ast_dma_abort_clears_go, ast_dma_abort_no_chunk and ast_dma_busy_when_active PASS; the twins tw_dma_abort_seen, tw_dma_chunk_done_seen, tw_dma_busy_set and tw_dma_busy_cleared FAIL, and each trace replays the failure. The asserts state settled-state facts of the RTL, and these rows stand on the proof; a coverage hit produced in a zero-width combinational settle is not a state the asserts describe. NOT waived: the other vectors of :1252, :1306, :1313 and :1334, and the done, error and aborted status terms. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_dma_wrap.sby, tasks ast_dma_abort_clears_go, ast_dma_abort_no_chunk, ast_dma_busy_when_active, tw_dma_abort_seen, tw_dma_chunk_done_seen, tw_dma_busy_set, tw_dma_busy_cleared."
Condition 98 "4191788987" "(clear_go || cfg_abort_en) 1 -1" (2 "01")
Condition 110 "3581531380" "(((ctrl_state_q == DmaIdle) && (ctrl_state_d != DmaIdle)) || clear_go || cfg_abort_en) 1 -1" (2 "001")
Condition 118 "2867995726" "((ctrl_state_q == DmaIdle) && (ctrl_state_d != DmaIdle) && ((!reg2hw.status.busy.q))) 1 -1" (1 "011")
Condition 135 "4232266654" "(((!cfg_abort_en)) && chunk_done) 1 -1" (1 "01")

// ---- SEP-DMA-BOUND-FORMAL: out-of-bound terms of the DMA memory range checks ----
CHECKSUM: "2074064173 3353008322"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap.u_secure_dma
ANNOTATION: "SEP-DMA-BOUND-FORMAL: the out-of-bound checks of vendor/lowRISC/opentitan/upstream/hw/ip/dma/rtl/secure_dma.sv (:936-940 for the destination, :949-953 for the source) OR three terms: the address above the captured limit, the address below the captured base, and the 64-bit sum of the address and CHUNK_DATA_SIZE above the limit. The address, CHUNK_DATA_SIZE and the captured base and limit are 32 bits wide (secure_dma_reg_pkg.sv; secure_dma_pkg.sv:63-65) and SYS_ADDR_WIDTH is 64 (secure_dma_pkg.sv:112), so the sum does not wrap and an address above the limit gives an end address above the limit. So the vector with the first term 1 and the other two 0 (:934 [1 0 0], :947 [1 0 0]) is impossible for any operand values. Formal proof (SymbiYosys, abc pdr, unbounded), sep_dma_wrap with the parameters hw/sys/sep/rtl/sep.sv gives it, the clock modelled explicitly, every input free, the register TL-UL request, the host bridge AXI-Lite response and the SHA-2 ready, done and digest nets cut to free values, and only reset assumptions: ast_dma_bound_dst_934 and ast_dma_bound_src_947, the two terms written as the RTL writes them, PASS at every clock edge with reset released; the twins tw_dma_bound_dst_above_limit, tw_dma_bound_dst_below_base, tw_dma_bound_dst_end_past_limit, tw_dma_bound_dst_in_range and the four tw_dma_bound_src_ twins FAIL, and each trace replays the failure. NOT waived: the other vectors of the two out-of-bound sub-expressions, the outer conditions of :934 and :947, and the ASID sub-expressions. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_dma_bound.sby, tasks ast_dma_bound_dst_934, ast_dma_bound_src_947, tw_dma_bound_dst_above_limit, tw_dma_bound_dst_below_base, tw_dma_bound_dst_end_past_limit, tw_dma_bound_dst_in_range, tw_dma_bound_src_above_limit, tw_dma_bound_src_below_base, tw_dma_bound_src_end_past_limit, tw_dma_bound_src_in_range."
Condition 81 "3514129590" "((reg2hw.dst_addr_lo.q > control_q.enabled_memory_range_limit) || (reg2hw.dst_addr_lo.q < control_q.enabled_memory_range_base) || ((64'(reg2hw.dst_addr_lo.q) + 64'(reg2hw.chunk_data_size.q)) > 64'(control_q.enabled_memory_range_limit))) 1 -1" (4 "100")
Condition 84 "1396103359" "((reg2hw.src_addr_lo.q > control_q.enabled_memory_range_limit) || (reg2hw.src_addr_lo.q < control_q.enabled_memory_range_base) || ((64'(reg2hw.src_addr_lo.q) + 64'(reg2hw.chunk_data_size.q)) > 64'(control_q.enabled_memory_range_limit))) 1 -1" (4 "100")

// ---- SEP-DMA-HOST-FORMAL: W done ahead of AW done in the DMA host bridge ----
CHECKSUM: "19608585 3535661065"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap.u_tlul_to_axi_lite_dma
ANNOTATION: "SEP-DMA-HOST-FORMAL: in AXI_AW_W_REQ the host bridge drives AW and W together and marks each done at its handshake (hw/common/axi/tlul_to_axi_lite.sv:201-223). Downstream, axi_lite_to_axi passes the handshakes through (vendor/pulp-platform/axi/upstream/src/axi_lite_to_axi.sv:71-72) to axi_dw_upsizer, which raises the slave aw_ready only in a cycle whose w_state_d is W_IDLE and the slave w_ready only after it holds that AW (vendor/pulp-platform/axi/upstream/src/axi_dw_upsizer.sv:621-625, :671-694). So in AXI_AW_W_REQ w_done_d 1 never occurs with aw_done_d 0 (:221 [0 1]), and w_done_q is 0, so w_valid is 1 whenever w_ready is 1 (:216 [0 1]). Formal proof (SymbiYosys, abc pdr, unbounded), sep_dma_wrap with the parameters hw/sys/sep/rtl/sep.sv gives it, the clock modelled explicitly, the whole host path down to dma_req_o real, dma_resp_i free with no protocol rule, the register TL-UL request and the SHA-2 ready, done and digest nets cut to free values, and only the reset assumption: ast_t2a_w_done_alone and ast_t2a_w_done_held PASS; the twins tw_t2a_aw_first, tw_t2a_w_hs and tw_t2a_aw_stall FAIL, and each trace replays the failure. The asserts state settled-state facts of the RTL, and these rows stand on the proof; a coverage hit produced in a zero-width combinational settle is not a state the asserts describe. NOT waived: the other vectors of :216 and :221, and the AW handshake row at :211. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_dma_host.sby, tasks ast_t2a_w_done_alone, ast_t2a_w_done_held, tw_t2a_aw_first, tw_t2a_w_hs, tw_t2a_aw_stall."
Condition 10 "2475011928" "(axi_lite_req_o.w_valid && axi_lite_rsp_i.w_ready) 1 -1" (1 "01")
Condition 11 "1201174569" "(aw_done_d && w_done_d) 1 -1" (1 "01")

// ---- SEP-SRAM-ECC-WB-FORMAL: SRAM ECC write-back load with read-data checking off ----
CHECKSUM: "380814764 2444872739"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sram_memory_interface
ANNOTATION: "SEP-SRAM-ECC-WB-FORMAL: memory_interface sets checks_rdata of an access only when ENABLE_ECC or ENABLE_PARITY is set (ENABLE_PARITY is 0 in SEP) and the access is a read or the read half of a read-modify-write, and sets is_rmw only on an accepted partial-strobe write (hw/ip/memory_interface/rtl/memory_interface.sv:299, :302-311). The access pipe moves each entry unchanged and resets to all zero (:313-325), and macro_rdata_correctable is checks_rdata AND the decoder single-bit error (:413). So a returned entry with checks_rdata 0 has is_rmw 0 and macro_rdata_correctable 0, and ecc_writeback_load (:429-432) never sees checks_rdata 0 with !macro_rdata_uncorrectable 1 and its last term 1 (row [- 0 1 1]; the first term !READ_ONLY is the elaborated constant 1). Formal proof (SymbiYosys, abc pdr, unbounded), memory_interface with the u_sram_memory_interface parameters (hw/sys/sep/rtl/sep.sv:782-799), the CSR ports tied to '0 as at sep.sv:804 and :807, every other input free, no assumption, and init_active_q cut to a free value: ast_sram_ecc_wb_checked PASS; the twins tw_sram_ecc_rmw_ret, tw_sram_ecc_corr_ret and tw_sram_ecc_unchecked_ret FAIL, and each trace replays the failure. The assert states a settled-state fact of the RTL, and this row stands on the proof; a coverage hit produced in a zero-width combinational settle is not a state the assert describes. NOT waived: the other vectors of :429, the write-back and read-modify-write handshake conditions, and every toggle of the ECC path. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_sram_ecc_wb.sby, tasks ast_sram_ecc_wb_checked, tw_sram_ecc_rmw_ret, tw_sram_ecc_corr_ret, tw_sram_ecc_unchecked_ret."
Condition 13 "3529325140" "(((!READ_ONLY)) && macro_access_returned.checks_rdata && ((!macro_rdata_uncorrectable)) && (macro_access_returned.is_rmw || (macro_rdata_correctable && ((!later_write_to_returned_word))))) 1 -1" (1 "-011")

// ---- SEP-EFUSE-TOKEN-SHA-FORMAL: token hash start condition with the SHA-256 core busy ----
CHECKSUM: "4005266413 966323375"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing.u_sha256_rma_sip_token
ANNOTATION: "SEP-EFUSE-TOKEN-SHA-FORMAL: the feeder of efuse_token_digest_sha256 returns to ST_IDLE only on hash_done (hw/ip/efuse/rtl/efuse_token_digest_sha256.sv:103-108) and drives hash_start and hash_process 0 in ST_IDLE (:73-74, :78-83). prim_sha2 raises hash_done_o as its FIFO FSM enters FifoIdle (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/prim_sha2.sv:323-324, :365-370), its compression FSM goes to ShaIdle when the FIFO FSM is not in FifoWait (:448-456), and idle_o is FifoIdle && ShaIdle && !hash_go (:517). So idle is 1 in every cycle the feeder is in ST_IDLE, and the start condition at efuse_token_digest_sha256.sv:80 never sees start_i 1 with idle 0 ([1 0]). Formal proof (SymbiYosys, abc pdr, unbounded), efuse_token_digest_sha256 with every input free and no assumption, so it holds for each of the three token instances (hw/ip/efuse/rtl/efuse_token_processing.sv:214-243): ast_tok_sha_idle_in_feeder_idle PASS; the twins tw_tok_sha_busy and tw_tok_sha_done FAIL, and each trace replays the failure. The assert states a settled-state fact of the RTL, and this row stands on the proof; a coverage hit produced in a zero-width combinational settle is not a state the assert describes. NOT waived: the other vectors of :80, and the FIFO handshake and hash_done conditions of the feeder. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_token_sha.sby, tasks ast_tok_sha_idle_in_feeder_idle, tw_tok_sha_busy, tw_tok_sha_done."
Condition 1 "2988966355" "(start_i && idle) 1 -1" (2 "10")

// ---- SEP-EFUSE-TOKEN-SHA-FORMAL: token hash start condition with the SHA-256 core busy ----
CHECKSUM: "4005266413 966323375"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing.u_sha256_rma_chiplet_token
ANNOTATION: "SEP-EFUSE-TOKEN-SHA-FORMAL: the feeder of efuse_token_digest_sha256 returns to ST_IDLE only on hash_done (hw/ip/efuse/rtl/efuse_token_digest_sha256.sv:103-108) and drives hash_start and hash_process 0 in ST_IDLE (:73-74, :78-83). prim_sha2 raises hash_done_o as its FIFO FSM enters FifoIdle (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/prim_sha2.sv:323-324, :365-370), its compression FSM goes to ShaIdle when the FIFO FSM is not in FifoWait (:448-456), and idle_o is FifoIdle && ShaIdle && !hash_go (:517). So idle is 1 in every cycle the feeder is in ST_IDLE, and the start condition at efuse_token_digest_sha256.sv:80 never sees start_i 1 with idle 0 ([1 0]). Formal proof (SymbiYosys, abc pdr, unbounded), efuse_token_digest_sha256 with every input free and no assumption, so it holds for each of the three token instances (hw/ip/efuse/rtl/efuse_token_processing.sv:214-243): ast_tok_sha_idle_in_feeder_idle PASS; the twins tw_tok_sha_busy and tw_tok_sha_done FAIL, and each trace replays the failure. The assert states a settled-state fact of the RTL, and this row stands on the proof; a coverage hit produced in a zero-width combinational settle is not a state the assert describes. NOT waived: the other vectors of :80, and the FIFO handshake and hash_done conditions of the feeder. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_token_sha.sby, tasks ast_tok_sha_idle_in_feeder_idle, tw_tok_sha_busy, tw_tok_sha_done."
Condition 1 "2988966355" "(start_i && idle) 1 -1" (2 "10")

// ---- SEP-EFUSE-TOKEN-SHA-FORMAL: token hash start condition with the SHA-256 core busy ----
CHECKSUM: "4005266413 966323375"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing.u_sha256_sec_disable_token
ANNOTATION: "SEP-EFUSE-TOKEN-SHA-FORMAL: the feeder of efuse_token_digest_sha256 returns to ST_IDLE only on hash_done (hw/ip/efuse/rtl/efuse_token_digest_sha256.sv:103-108) and drives hash_start and hash_process 0 in ST_IDLE (:73-74, :78-83). prim_sha2 raises hash_done_o as its FIFO FSM enters FifoIdle (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/prim_sha2.sv:323-324, :365-370), its compression FSM goes to ShaIdle when the FIFO FSM is not in FifoWait (:448-456), and idle_o is FifoIdle && ShaIdle && !hash_go (:517). So idle is 1 in every cycle the feeder is in ST_IDLE, and the start condition at efuse_token_digest_sha256.sv:80 never sees start_i 1 with idle 0 ([1 0]). Formal proof (SymbiYosys, abc pdr, unbounded), efuse_token_digest_sha256 with every input free and no assumption, so it holds for each of the three token instances (hw/ip/efuse/rtl/efuse_token_processing.sv:214-243): ast_tok_sha_idle_in_feeder_idle PASS; the twins tw_tok_sha_busy and tw_tok_sha_done FAIL, and each trace replays the failure. The assert states a settled-state fact of the RTL, and this row stands on the proof; a coverage hit produced in a zero-width combinational settle is not a state the assert describes. NOT waived: the other vectors of :80, and the FIFO handshake and hash_done conditions of the feeder. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_token_sha.sby, tasks ast_tok_sha_idle_in_feeder_idle, tw_tok_sha_busy, tw_tok_sha_done."
Condition 1 "2988966355" "(start_i && idle) 1 -1" (2 "10")

// ---- SEP-EFUSE-CTRL-REG-CROSS-CYCLE: efuse_interface_ctrl_reg ack, error and singlepulse rows ----
CHECKSUM: "3840202528 2905984892"
MODULE: efuse_interface_ctrl_reg
ANNOTATION: "SEP-EFUSE-CTRL-REG-CROSS-CYCLE: efuse_interface_ctrl_reg (one SEP instance, u_efuse_interface_ctrl_reg at hw/ip/efuse/rtl/efuse_interface_controller.sv:481). APB request: is_active is set on psel (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:57) and cleared only when cpuif_rd_ack or cpuif_wr_ack is 1 (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:68-69); cpuif_req_stall_rd and cpuif_req_stall_wr are tied 0 (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:83-84), so every request is acked in the cycle after it is taken. Row 00 of the condition at hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:68 (is_active 1 with no ack) cannot occur. Error: cpuif_wr_err is assigned decoded_err (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:625) and cpuif_rd_err is assigned readback_err, which is decoded_err (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:683, :688), so the two are always equal. Rows 01 and 10 of the condition at hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:78 cannot occur. Singlepulse fields (efuse_req_error_clear, efuse_program_addr_error_clear, efuse_read_addr_error_clear, efuse_program_go, efuse_read_go): the field is cleared to 0 in every cycle without a SW write to its register (the else arm, e.g. hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:291-292) and is loaded only by that SW write, so it is 0 in a SW-write cycle unless two SW writes to that register come in consecutive cycles, which the is_active handshake forbids. A simulator can show the field at 1 inside the SW-write arm only at the clock edge after its own write, with that bit's decoded_wr_biten still 1, so rows with decoded_wr_biten 0 stay out of reach. In the SW-write arm (:289, :315, :341, :390, :439), row 10 of the next_c expression and row 11 of its value & ~decoded_wr_biten term need the field at 1, and cannot occur. Formal proof (SymbiYosys, abc pdr, unbounded), the regblock alone with the APB inputs and hwif_in free, rst_ni low in the first cycle only: ast_efuse_ctrl_ack_active, ast_efuse_ctrl_err_same, ast_efuse_ctrl_sp_req_err_clr, ast_efuse_ctrl_sp_prog_addr_err_clr, ast_efuse_ctrl_sp_read_addr_err_clr, ast_efuse_ctrl_sp_program_go and ast_efuse_ctrl_sp_read_go PASS; the twins tw_efuse_ctrl_active, tw_efuse_ctrl_rd_ack, tw_efuse_ctrl_wr_ack, tw_efuse_ctrl_rd_err, tw_efuse_ctrl_wr_err, tw_efuse_ctrl_req_err_clr_set, tw_efuse_ctrl_prog_addr_err_clr_set, tw_efuse_ctrl_read_addr_err_clr_set, tw_efuse_ctrl_program_go_set, tw_efuse_ctrl_read_go_set, tw_efuse_ctrl_status_wr, tw_efuse_ctrl_program_wr and tw_efuse_ctrl_read_wr FAIL, and each trace replays the failure. NOT waived: the other rows of these expressions, which move with narrow writes (decoded_wr_data 1 with decoded_wr_biten 0, value 0 with biten 0), and every non-singlepulse field. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_efuse_ctrl_reg.sby, tasks ast_efuse_ctrl_ack_active, ast_efuse_ctrl_err_same, ast_efuse_ctrl_sp_req_err_clr, ast_efuse_ctrl_sp_prog_addr_err_clr, ast_efuse_ctrl_sp_read_addr_err_clr, ast_efuse_ctrl_sp_program_go, ast_efuse_ctrl_sp_read_go, tw_efuse_ctrl_active, tw_efuse_ctrl_rd_ack, tw_efuse_ctrl_wr_ack, tw_efuse_ctrl_rd_err, tw_efuse_ctrl_wr_err, tw_efuse_ctrl_req_err_clr_set, tw_efuse_ctrl_prog_addr_err_clr_set, tw_efuse_ctrl_read_addr_err_clr_set, tw_efuse_ctrl_program_go_set, tw_efuse_ctrl_read_go_set, tw_efuse_ctrl_status_wr, tw_efuse_ctrl_program_wr, tw_efuse_ctrl_read_wr."
Condition 1 "612230268" "(cpuif_rd_ack || cpuif_wr_ack) 1 -1" (1 "00")
Condition 40 "4208065857" "((field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_req_error_clear.value & ((~decoded_wr_biten[8]))) | (decoded_wr_data[8] & decoded_wr_biten[8])) 1 -1" (3 "10")
Condition 41 "3682985624" "(field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_req_error_clear.value & ((~decoded_wr_biten[8]))) 1 -1" (3 "11")
Condition 44 "2625133550" "((field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_program_addr_error_clear.value & ((~decoded_wr_biten[9]))) | (decoded_wr_data[9] & decoded_wr_biten[9])) 1 -1" (3 "10")
Condition 45 "3156793088" "(field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_program_addr_error_clear.value & ((~decoded_wr_biten[9]))) 1 -1" (3 "11")
Condition 48 "976473490" "((field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_read_addr_error_clear.value & ((~decoded_wr_biten[10]))) | (decoded_wr_data[10] & decoded_wr_biten[10])) 1 -1" (3 "10")
Condition 49 "1339574214" "(field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_read_addr_error_clear.value & ((~decoded_wr_biten[10]))) 1 -1" (3 "11")
Condition 56 "3341492462" "((field_storage.EFUSE_PROGRAM_CTRL.efuse_program_go.value & ((~decoded_wr_biten[17]))) | (decoded_wr_data[17] & decoded_wr_biten[17])) 1 -1" (3 "10")
Condition 57 "900473020" "(field_storage.EFUSE_PROGRAM_CTRL.efuse_program_go.value & ((~decoded_wr_biten[17]))) 1 -1" (3 "11")
Condition 64 "1725121280" "((field_storage.EFUSE_READ_CTRL.efuse_read_go.value & ((~decoded_wr_biten[16]))) | (decoded_wr_data[16] & decoded_wr_biten[16])) 1 -1" (3 "10")
Condition 65 "1789705183" "(field_storage.EFUSE_READ_CTRL.efuse_read_go.value & ((~decoded_wr_biten[16]))) 1 -1" (3 "11")
Condition 94 "2060249598" "(cpuif_rd_err | cpuif_wr_err) 1 -1" (2 "01")
Condition 94 "2060249598" "(cpuif_rd_err | cpuif_wr_err) 1 -1" (3 "10")
