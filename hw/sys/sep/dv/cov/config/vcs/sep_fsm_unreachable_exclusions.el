// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//==================================================
// SEP VCS coverage exclusions -- FSM transitions unreachable by elaboration.
// Format Version: 2
// ExclMode: default
//
// Scope: the cocotb VCS elaboration of sep_uvm_top, target `default`.
//
// Waives only FSM transitions that no next-state assignment can reach with the
// parameters SEP elaborates. Reset-in-flight transitions, error/abort paths and
// illegal-input paths are reachable and stay in the denominator as test gaps.
// Honesty rules: (1) never waive an object any leaf covered (checked with
// urg -excl_strict); (2) every entry cites the RTL tie or parameter, file:line.
// Entries are copied from `urg -dump full_exclusions fsm` on the merged VDB.
//==================================================

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_csrng_axi_lite_to_tlul
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/ip/drbg/rtl/drbg.sv:251) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.u_edn_axi_lite_to_tlul
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/ip/drbg/rtl/drbg.sv:284) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_hmac_wrapper_s3c_scan.u_hmac_axi_lite_to_tlul
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/sys/sep/rtl/hmac_wrapper.sv:93) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_axi_lite_to_tlul
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/sys/sep/rtl/sep_crypto_otbn_wrapper.sv:84) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_aes_wrapper_s3c_scan.u_aes_axi_lite_to_tlul
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/sys/sep/rtl/aes_wrapper.sv:102) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_kmac_wrapper_s3c_scan.u_kmac_axi_lite_to_tlul
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/sys/sep/rtl/kmac_wrapper.sv:103) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_wdt_wrap.u_wdt_axi_lite_to_tlul
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/sys/sep/rtl/sep_wdt_wrap.sv:166) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "1041974501 3453034612"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap.u_axi_lite_to_tlul_reg
ANNOTATION: "FSM-PARAM-DEAD: IDLE->AXI_B_RESP is the zero-strobe write shortcut at hw/common/axi/axi_lite_to_tlul.sv:152-155, gated by parameter ACK_ZERO_STROBE_WRITE, default 1'b0 at :31. This instance (hw/sys/sep/rtl/sep_dma_wrap.sv:256) does not override it, so the branch elaborates to constant false and no next-state assignment reaches AXI_B_RESP from IDLE. AXI_B_RESP stays graded through TL_PUT_ACK->AXI_B_RESP. NOT waived: TL_PUT_ACK->AXI_B_RESP and u_spi_axi_lite_to_tlul, the only SEP instance that sets the parameter (hw/sys/sep/rtl/sep_ot_spi_wrap.sv:125)."
Fsm state_q "3453034612"
Transition IDLE->AXI_B_RESP "0->6"

CHECKSUM: "3595503431 1465707996"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller
ANNOTATION: "FSM-PARAM-DEAD: efuse_reg_select takes SUPPLEMENTARY_SHADOW_REG_MAP (3'd4, hw/ip/efuse/rtl/efuse_pkg.sv:43) only at hw/ip/efuse/rtl/efuse_interface_controller.sv:386, in the HasSupplementaryFuses arm at :380. hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:465 sets HAS_LC_STATE=1, which selects the arm at efuse_interface_controller.sv:366-378 that never assigns value 4, and SUPPLEMENTARY_FUSE_WORDS keeps its default 0 (efuse_interface_controller.sv:107; not set at hw/sys/sep/rtl/efuse/sep_efuse_wrapper.sv:427-475), so HasSupplementaryFuses (efuse_interface_controller.sv:115) is 0 as well. No next-state assignment enters or leaves SUPPLEMENTARY_SHADOW_REG_MAP. NOT waived: the transitions among SHADOW_REG_MAP, EFUSE_CSR_REG_MAP, EFUSE_MMR_REG_MAP and ERR_DECODE."
Fsm efuse_reg_select "1465707996"
Transition EFUSE_CSR_REG_MAP->SUPPLEMENTARY_SHADOW_REG_MAP "1->4"
Transition EFUSE_MMR_REG_MAP->SUPPLEMENTARY_SHADOW_REG_MAP "2->4"
Transition ERR_DECODE->SUPPLEMENTARY_SHADOW_REG_MAP "3->4"
Transition SHADOW_REG_MAP->SUPPLEMENTARY_SHADOW_REG_MAP "0->4"
Transition SUPPLEMENTARY_SHADOW_REG_MAP->EFUSE_CSR_REG_MAP "4->1"
Transition SUPPLEMENTARY_SHADOW_REG_MAP->EFUSE_MMR_REG_MAP "4->2"
Transition SUPPLEMENTARY_SHADOW_REG_MAP->ERR_DECODE "4->3"
Transition SUPPLEMENTARY_SHADOW_REG_MAP->SHADOW_REG_MAP "4->0"



CHECKSUM: "2074064173 639010794"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap.u_secure_dma
ANNOTATION: "SEP-FSM-FORMAL-UNREACH: each waived arc needs a bus response in the same cycle that the request is first presented. SendRead->Error (vendor/lowRISC/opentitan/upstream/hw/ip/dma/rtl/secure_dma.sv:1003) and SendRead->SendWrite (:1011) need read_rsp_valid in DmaSendRead. SendWrite->Error (:1030), SendWrite->ShaWait (:1041), SendWrite->ShaFinalize (:1046) and SendWrite->AddrSetup (:1061) need write_rsp_valid in DmaSendWrite. ClearIntrSrc->Error (:752) needs intr_clear_tlul_rsp_valid in DmaClearIntrSrc. The response mux (:577-627, :664-667) takes these from three ports. The system port is tied off: sys_i is '0 at hw/sys/sep/rtl/sep_dma_wrap.sv:173, so no system response is ever valid. The control port is tied off: ctn_tl_d2h.d_valid is 1'b0 at hw/sys/sep/rtl/sep_dma_wrap.sv:368. The host port goes through u_tlul_to_axi_lite_dma, which takes a request (a_ready) only in IDLE (hw/common/axi/tlul_to_axi_lite.sv:155) and gives a response (d_valid) only in TL_D_RESP (:239), so its response never comes in the cycle the request is presented. Proven unreachable (SymbiYosys, abc pdr, unbounded) on sep_dma_wrap with only reset assumptions and five nets cut to free values at every step: tl_d_i, axi_lite_mst_resp, u_secure_dma.sha2_ready, u_secure_dma.sha2_hash_done and u_secure_dma.sha2_digest. The cut nets are a superset of what the register TL-UL port, the host bridge AXI-Lite response and the SHA-2 engine can present, so the proof covers every value they can take. The twins state that the FSM never enters DmaSendRead, DmaSendWrite, DmaClearIntrSrc, DmaError, DmaAddrSetup, DmaShaWait or DmaShaFinalize, and never takes the arcs from the wait states to DmaSendWrite, DmaError and DmaShaWait; each must FAIL, so the source states and the target states of the waived arcs are reached and the asserts are checked on a live FSM. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_dma_wrap.sby, tasks ast_dma_send_read_to_error_1003, ast_dma_send_read_to_send_write_1011, ast_dma_send_write_to_addr_setup_1061, ast_dma_send_write_to_error_1030, ast_dma_send_write_to_sha_finalize_1046, ast_dma_send_write_to_sha_wait_1041, ast_dma_clear_intr_src_to_error_752, tw_dma_send_read, tw_dma_send_write, tw_dma_clear_intr_src, tw_dma_error, tw_dma_addr_setup, tw_dma_sha_wait, tw_dma_sha_finalize, tw_dma_wait_read_to_send_write, tw_dma_wait_read_to_error, tw_dma_wait_write_to_sha_wait, tw_dma_wait_intr_src_to_error."
Fsm ctrl_state_q "639010794"
Transition DmaClearIntrSrc->DmaError "172->86"
Transition DmaSendRead->DmaError "67->86"
Transition DmaSendRead->DmaSendWrite "67->148"
Transition DmaSendWrite->DmaAddrSetup "148->240"
Transition DmaSendWrite->DmaError "148->86"
Transition DmaSendWrite->DmaShaFinalize "148->49"
Transition DmaSendWrite->DmaShaWait "148->122"

CHECKSUM: "1014998832 3756206910"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_key_manager_s3c_scan.u_drbg_sampler
ANNOTATION: "SEP-FSM-FORMAL-UNREACH: ST_BYTE_ASSEMBLY->ST_STREAM_ERR (hw/ip/key_manager/rtl/km_drbg_sampler.sv:373) needs stream_err_pulse, which is tvalid_q && !drbg_tready_q && !tvalid (:274). ST_BYTE_ASSEMBLY is entered only from ST_REQUEST, which drives tready=1 (:360), and ST_BYTE_ASSEMBLY also drives tready=1 (:371). The stream TREADY includes tready (:218) and drbg_tready_q registers it (:266), so drbg_tready_q is 1 in every ST_BYTE_ASSEMBLY cycle and stream_err_pulse is 0 there. Proven unreachable (SymbiYosys, abc pdr, unbounded) with only reset assumptions. The twins state that ST_BYTE_ASSEMBLY and ST_STREAM_ERR are never reached and that ST_REQUEST->ST_STREAM_ERR and ST_BYTE_ASSEMBLY->ST_TIMEOUT are never taken; each must FAIL, so the assert is checked on a live FSM. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_km_drbg_sampler.sby, tasks ast_km_byte_assembly_to_stream_err_373, tw_km_byte_assembly_reached, tw_km_stream_err_reached, tw_km_request_to_stream_err, tw_km_byte_assembly_to_timeout."
Fsm state_q "3110847551"
Transition ST_BYTE_ASSEMBLY->ST_STREAM_ERR "2->5"
