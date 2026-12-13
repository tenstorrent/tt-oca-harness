// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//==================================================
// SEP VCS coverage exclusions -- structurally tied SEP DMA inputs.
// Format Version: 2
// ExclMode: default
//
// Scope: the cocotb VCS elaboration of sep_uvm_top, target `default`.
// Do not merge a `rom_boot` target run against this file.
//
// Every entry is forced by an RTL tie. Stimulus gaps stay in the denominator.
// Whole modules excluded by sep_cov_scope.hier do not appear here.
// Checksums come from `urg -dump full_exclusions tgl` on the merged VDB.
//==================================================

CHECKSUM: "1531614095 2039409196"

INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap
ANNOTATION: "SEP-DMA-LSIO-TIED: hw/sys/sep/rtl/sep.sv:1149 ties lsio_trigger[10:1] to zero; only bit 0 carries the SPI trigger (:1147). NOT waived: bit 0, which is a live peripheral request."
Toggle lsio_trigger_i [1] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [2] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [3] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [4] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [5] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [6] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [7] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [8] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [9] "logic lsio_trigger_i[10:0]"
Toggle lsio_trigger_i [10] "logic lsio_trigger_i[10:0]"
ANNOTATION: "SEP-DMA-CTN-TIED: the CTN TL-UL response is a constant in RTL. hw/sys/sep/rtl/sep_dma_wrap.sv:386-395 drives a_ready 1, d_valid 0, d_opcode ACCESS_ACK and every remaining field to zero, and the request side is unconnected at :173, so these bits cannot present a second value. NOT waived: the DMA's own host TL-UL port, which carries real traffic."
Toggle ctn_tl_d2h.a_ready "logic ctn_tl_d2h.a_ready"
Toggle ctn_tl_d2h.d_error "logic ctn_tl_d2h.d_error"
Toggle ctn_tl_d2h.d_user.data_intg "logic ctn_tl_d2h.d_user.data_intg[6:0]"
Toggle ctn_tl_d2h.d_user.rsp_intg "logic ctn_tl_d2h.d_user.rsp_intg[6:0]"
Toggle ctn_tl_d2h.d_data "logic ctn_tl_d2h.d_data[31:0]"
Toggle ctn_tl_d2h.d_sink "logic ctn_tl_d2h.d_sink[0:0]"
Toggle ctn_tl_d2h.d_source "logic ctn_tl_d2h.d_source[7:0]"
Toggle ctn_tl_d2h.d_size "logic ctn_tl_d2h.d_size[1:0]"
Toggle ctn_tl_d2h.d_param "logic ctn_tl_d2h.d_param[2:0]"
Toggle ctn_tl_d2h.d_opcode "logic ctn_tl_d2h.d_opcode[2:0]"
Toggle ctn_tl_d2h.d_valid "logic ctn_tl_d2h.d_valid"

CHECKSUM: "1531614095 2039409196"

INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_dma_wrap
ANNOTATION: "SEP-DMA-ALERT-PING-TIED: hw/sys/sep/rtl/sep_dma_wrap.sv:409 ties ping_req_i to 1'b0 on every alert receiver, so the ping wires of the receiver's rx struct cannot move. NOT waived: alert_p and ack_p, which move when the DMA actually raises an alert -- that is a fault-injection gap, not dead logic."
Toggle dma_alert_rx[0].ping_n "logic dma_alert_rx[0].ping_n"
Toggle dma_alert_rx[0].ping_p "logic dma_alert_rx[0].ping_p"

// ---- SEP-ESRC-ROSC-ELAB-FUNC (line) ----
CHECKSUM: "3126783132 1328081594"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_rosc_array
ANNOTATION: "SEP-ESRC-ROSC-ELAB-FUNC: hw/ip/entropy_source/rtl/entropy_rosc_array.sv:54-70 get_total_length and :72-88 get_tapped_length are automatic functions whose only call sites are the parameter overrides .TOTAL_LENGTH(get_total_length(i)) at :96 and .TAPPED_LENGTH(get_tapped_length(i)) at :97 of the gen_noise_ro generate loop (:94-103), with genvar i; the repository has no other caller (the only other entropy_rosc_array, hw/ip/entropy_source/rtl/stub/entropy_rosc_array.sv, has no functions), and u_shared_ro (:105-108) takes the localparams SharedTotalLength and SharedTappedLength. A function called only in a parameter expression is evaluated at elaboration, so no line or branch of either body executes during simulation. The default arms (:68 return 29, :86 return 19) are also dead at elaboration: the loop runs i < NRings (:94) and NRings = 12 (hw/ip/entropy_source/rtl/entropy_source_pkg.sv:22), so idx takes only 0-11, each matched by its own arm (:56-67, :74-85). NOT waived: the ring oscillator instances, whose toggles are covered."
Block 1 "2710796142" "case (idx)"
Block 2 "195841642" "return TotalLength0;"
Block 3 "2656002457" "return TotalLength1;"
Block 4 "11027621" "return TotalLength2;"
Block 5 "2504747862" "return TotalLength3;"
Block 6 "1953196368" "return TotalLength4;"
Block 7 "3783804579" "return TotalLength5;"
Block 8 "2138006431" "return TotalLength6;"
Block 9 "3935063148" "return TotalLength7;"
Block 10 "3170355988" "return TotalLength8;"
Block 11 "689235175" "return TotalLength9;"
Block 12 "2703422086" "return TotalLength10;"
Block 13 "885120373" "return TotalLength11;"
Block 14 "1203358040" "return 29;"
Block 15 "2710796142" "case (idx)"
Block 16 "2345854153" "return TappedLength0;"
Block 17 "506579770" "return TappedLength1;"
Block 18 "2161569286" "return TappedLength2;"
Block 19 "355844597" "return TappedLength3;"
Block 20 "4095067123" "return TappedLength4;"
Block 21 "1643572224" "return TappedLength5;"
Block 22 "4279355708" "return TappedLength6;"
Block 23 "1794303695" "return TappedLength7;"
Block 24 "1015636407" "return TappedLength8;"
Block 25 "2842316356" "return TappedLength9;"
Block 26 "2609245752" "return TappedLength10;"
Block 27 "241615307" "return TappedLength11;"
Block 28 "1320563001" "return 19;"

// ---- SEP-ESRC-ROSC-ELAB-FUNC (branch) ----
CHECKSUM: "3126783132 4188862500"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_rosc_array
ANNOTATION: "SEP-ESRC-ROSC-ELAB-FUNC: hw/ip/entropy_source/rtl/entropy_rosc_array.sv:54-70 get_total_length and :72-88 get_tapped_length are automatic functions whose only call sites are the parameter overrides .TOTAL_LENGTH(get_total_length(i)) at :96 and .TAPPED_LENGTH(get_tapped_length(i)) at :97 of the gen_noise_ro generate loop (:94-103), with genvar i; the repository has no other caller (the only other entropy_rosc_array, hw/ip/entropy_source/rtl/stub/entropy_rosc_array.sv, has no functions), and u_shared_ro (:105-108) takes the localparams SharedTotalLength and SharedTappedLength. A function called only in a parameter expression is evaluated at elaboration, so no line or branch of either body executes during simulation. The default arms (:68 return 29, :86 return 19) are also dead at elaboration: the loop runs i < NRings (:94) and NRings = 12 (hw/ip/entropy_source/rtl/entropy_source_pkg.sv:22), so idx takes only 0-11, each matched by its own arm (:56-67, :74-85). NOT waived: the ring oscillator instances, whose toggles are covered."
Branch 0 "844865755" "idx" (0) "idx 0 "
Branch 0 "844865755" "idx" (1) "idx 1 "
Branch 0 "844865755" "idx" (2) "idx 2 "
Branch 0 "844865755" "idx" (3) "idx 3 "
Branch 0 "844865755" "idx" (4) "idx 4 "
Branch 0 "844865755" "idx" (5) "idx 5 "
Branch 0 "844865755" "idx" (6) "idx 6 "
Branch 0 "844865755" "idx" (7) "idx 7 "
Branch 0 "844865755" "idx" (8) "idx 8 "
Branch 0 "844865755" "idx" (9) "idx 9 "
Branch 0 "844865755" "idx" (10) "idx 10 "
Branch 0 "844865755" "idx" (11) "idx 11 "
Branch 0 "844865755" "idx" (12) "idx default"
Branch 1 "844865755" "idx" (0) "idx 0 "
Branch 1 "844865755" "idx" (1) "idx 1 "
Branch 1 "844865755" "idx" (2) "idx 2 "
Branch 1 "844865755" "idx" (3) "idx 3 "
Branch 1 "844865755" "idx" (4) "idx 4 "
Branch 1 "844865755" "idx" (5) "idx 5 "
Branch 1 "844865755" "idx" (6) "idx 6 "
Branch 1 "844865755" "idx" (7) "idx 7 "
Branch 1 "844865755" "idx" (8) "idx 8 "
Branch 1 "844865755" "idx" (9) "idx 9 "
Branch 1 "844865755" "idx" (10) "idx 10 "
Branch 1 "844865755" "idx" (11) "idx 11 "
Branch 1 "844865755" "idx" (12) "idx default"


// ---- SEP-EFIFO-LITE-HANDSHAKE: entropy FIFO AXI-Lite B/R ready and B/AW ordering ----
CHECKSUM: "2556343916 3486608278"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_entropy_fifo
ANNOTATION: "SEP-EFIFO-LITE-HANDSHAKE: formal proof, sep_entropy_fifo top at its default parameters (sep.sv:1008-1026), full AXI4 input, entropy_clear_i and EDN response free, rst_ni assumed low in the first cycle only (plus one Yosys formalff model assume that constrains no input) (SymbiYosys, abc pdr, unbounded). ast_efifo_no_aw_during_b: b_valid_q and aw_recv_q are never both 1 (sep_entropy_fifo.sv:386,400-406); with b_valid_q at 1, aw_hs is 0 (:386,391), so the AW term of :403 is aw_recv_q. ast_efifo_b_ready_needs_b: the lite B ready is 1 only with b_valid_q (axi_burst_splitter_gran.sv:242-286, axi_to_axi_lite.sv:231). ast_efifo_r_ready_needs_r: the lite R ready is 1 only with rd_pending_q (axi_burst_splitter_gran.sv:336-386, axi_to_axi_lite.sv:237). The exclusion rests only on these three asserts, and each PASSes. Excluded: :357 (0,1), :403 (0,1,1), :407 (0,1). NOT waived: every row that needs W ahead of AW (w_recv_q, :387, :403 (1,0,1), :403 w_recv_q||w_hs), which the converter can present, the B and R handshakes, and every other vector. The twins tw_efifo_aw_recv, tw_efifo_b_valid, tw_efifo_b_handshake and tw_efifo_r_handshake state that aw_recv_q and b_valid_q never rise and that the lite B and R handshakes never happen; each must FAIL, so the three asserts are checked on live traffic. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_entropy_fifo.sby, tasks ast_efifo_no_aw_during_b, ast_efifo_b_ready_needs_b, ast_efifo_r_ready_needs_r, tw_efifo_aw_recv, tw_efifo_b_valid, tw_efifo_b_handshake, tw_efifo_r_handshake."
Condition 10 "2128902244" "(rd_pending_q && s_axil_req.r_ready) 1 -1" (1 "01")
Condition 11 "3186339405" "(((!b_valid_q)) && (aw_recv_q || aw_hs) && (w_recv_q || w_hs)) 1 -1" (1 "011")
Condition 14 "856677977" "(b_valid_q && s_axil_req.b_ready) 1 -1" (1 "01")

// ---- SEP-EFIFO-POOL-NO-ACK-IN-CLEAR: EDN acknowledge never meets the pool clear ----
CHECKSUM: "2556343916 3486608278"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_entropy_fifo
ANNOTATION: "SEP-EFIFO-POOL-NO-ACK-IN-CLEAR: edn_rsp_i comes from u_sep_crypto.u_axis_edn_pool_s3c_scan edn_rsp_o[0] (sep.sv:1015, sep_crypto.sv:946-947) and entropy_clear_i is trng_entropy_clear (sep.sv:1011), which is that adapter's clear_i, trng_reset_active (sep_crypto.sv:485,955). Formal proof, drbg_axis_edn_adapter top with NUM_ENDPOINTS=1 as in sep_crypto.sv:949-961, every input but rst_ni free (SymbiYosys, abc pdr, unbounded, PASS): ast_pool_no_ack_during_clear, edn_ack and clear_i are never both 1 (drbg_axis_edn_adapter.sv:178,229-230). Twin tw_pool_ack (edn_ack is never 1) FAILs, and its trace replays the failure. Excluded: sep_entropy_fifo.sv:157 (1,1,0). NOT waived: the other vectors, which an acknowledged fill without a clear reaches. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_pool_edn_adapter.sby, tasks ast_pool_no_ack_during_clear, tw_pool_ack."
Condition 15 "1855258538" "(edn_rsp_i.edn_ack & req_pending_q & ((~entropy_clear_i))) 1 -1" (3 "110")

// SEP ESRC external-register read-only request (formal proof).

// ---- SEP-ESRC-EXT-REQ-RD-ONLY (condition) ----
CHECKSUM: "3238778741 654348884"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan
ANNOTATION: "SEP-ESRC-EXT-REQ-RD-ONLY: formal proof, top sep_esrc_extreq_sby_top (entropy_source_reg with flat AXI-Lite ports and hwif_in free; entropy_source.sv:775 connects hwif_out to reg_out, which nothing else drives), every input free, no assumption (SymbiYosys, abc pdr, unbounded; immediate asserts ast_esrc_extreq_fifo_rd_only, ast_esrc_extreq_biw_rd_only and ast_esrc_extreq_noise_rd_only; twins tw_esrc_extreq_fifo_req, tw_esrc_extreq_biw_req, tw_esrc_extreq_noise_req and tw_esrc_extreq_is_wr fail). hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:2091,3209,3285 drive the req of the external registers FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA as !decoded_req_is_wr ? strobe : '0, and :2092,3210,3286 drive req_is_wr with decoded_req_is_wr, so req is 1 only with req_is_wr 0. Excluded: the vectors with fifo_access_en_i 1, req 1 and !req_is_wr 0 of the three pops at entropy_source.sv:447-448 (u_entropy_fifo), :487-488 (biw_obs_pop) and :607-608 (noise_obs_pop), and the vectors with rst_ni 1, req 1 and !req_is_wr 0 of the three rd_acks at :520-521, :650-651 and :743-744. NOT waived: the fifo_access_en_i 0 and rst_ni 0 vectors and every other vector. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_extreq_fifo_rd_only, ast_esrc_extreq_biw_rd_only, ast_esrc_extreq_noise_rd_only, tw_esrc_extreq_fifo_req, tw_esrc_extreq_biw_req, tw_esrc_extreq_noise_req, tw_esrc_extreq_is_wr."
Condition 10 "3179262187" "(fifo_access_en_i && reg_out.FIFO_RDATA.req && ((!reg_out.FIFO_RDATA.req_is_wr))) 1 -1" (3 "110")
Condition 14 "2688492953" "(fifo_access_en_i && reg_out.BIW_OBS_RDATA.req && ((!reg_out.BIW_OBS_RDATA.req_is_wr))) 1 -1" (3 "110")
Condition 16 "709326026" "(rst_ni && reg_out.BIW_OBS_RDATA.req && ((!reg_out.BIW_OBS_RDATA.req_is_wr))) 1 -1" (3 "110")
Condition 22 "2641483560" "(fifo_access_en_i && reg_out.NOISE_OBS_RDATA.req && ((!reg_out.NOISE_OBS_RDATA.req_is_wr))) 1 -1" (3 "110")
Condition 26 "4160683763" "(rst_ni && reg_out.NOISE_OBS_RDATA.req && ((!reg_out.NOISE_OBS_RDATA.req_is_wr))) 1 -1" (3 "110")
Condition 29 "551999651" "(rst_ni && reg_out.FIFO_RDATA.req && ((!reg_out.FIFO_RDATA.req_is_wr))) 1 -1" (3 "110")

// ---- SEP-ESRC-REG-EXT-PEND (condition) ----
CHECKSUM: "5682980 2119978618"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-PEND: entropy_source acks every external read in its own cycle: rd_ack = rst_ni && req && !req_is_wr for FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA (hw/ip/entropy_source/rtl/entropy_source.sv:520-521,650-651,743-744), and the regblock ORs them into external_rd_ack (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:3308-3311,3316,3593). external_wr_ack is the literal 0 (:3291-3295) and is_external is set only on reads (:339,452,459). So decoded_req_is_external & ~external_wr_ack & ~external_rd_ack (:471) is 0 and external_pending stays at its reset 0 (:469). SymbiYosys proof (yosys-slang front end, prove mode, regblock with the entropy_source rd_ack equations): assert ast_esrc_extpend_zero (external_pending is 0 after the first reset) PASS; twins tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req and tw_esrc_extpend_rd_ack FAIL, so the reset guard, external requests and external read acks all occur. NOT waived: the other vectors of :471. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_extpend_zero, tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req, tw_esrc_extpend_rd_ack."
Condition 299 "2030511965" "(decoded_req_is_external & ((~external_wr_ack)) & ((~external_rd_ack))) 1 -1" (4 "111")

// ---- SEP-ESRC-REG-EXT-PEND (branch) ----
CHECKSUM: "5682980 1592845875"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-PEND: entropy_source acks every external read in its own cycle: rd_ack = rst_ni && req && !req_is_wr for FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA (hw/ip/entropy_source/rtl/entropy_source.sv:520-521,650-651,743-744), and the regblock ORs them into external_rd_ack (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:3308-3311,3316,3593). external_wr_ack is the literal 0 (:3291-3295) and is_external is set only on reads (:339,452,459). So decoded_req_is_external & ~external_wr_ack & ~external_rd_ack (:471) is 0 and external_pending stays at its reset 0 (:469). SymbiYosys proof (yosys-slang front end, prove mode, regblock with the entropy_source rd_ack equations): assert ast_esrc_extpend_zero (external_pending is 0 after the first reset) PASS; twins tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req and tw_esrc_extpend_rd_ack FAIL, so the reset guard, external requests and external read acks all occur. NOT waived: the other vectors of :471. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_extpend_zero, tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req, tw_esrc_extpend_rd_ack."
Branch 9 "19460352" "(~arst_n)" (1) "(~arst_n) 0,1,-"

// ---- SEP-ESRC-REG-EXT-PEND (line) ----
CHECKSUM: "5682980 966959463"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-PEND: entropy_source acks every external read in its own cycle: rd_ack = rst_ni && req && !req_is_wr for FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA (hw/ip/entropy_source/rtl/entropy_source.sv:520-521,650-651,743-744), and the regblock ORs them into external_rd_ack (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:3308-3311,3316,3593). external_wr_ack is the literal 0 (:3291-3295) and is_external is set only on reads (:339,452,459). So decoded_req_is_external & ~external_wr_ack & ~external_rd_ack (:471) is 0 and external_pending stays at its reset 0 (:469). SymbiYosys proof (yosys-slang front end, prove mode, regblock with the entropy_source rd_ack equations): assert ast_esrc_extpend_zero (external_pending is 0 after the first reset) PASS; twins tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req and tw_esrc_extpend_rd_ack FAIL, so the reset guard, external requests and external read acks all occur. NOT waived: the other vectors of :471. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_extpend_zero, tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req, tw_esrc_extpend_rd_ack."
Block 72 "445375329" "external_pending <= '1;"

// ---- SEP-ESRC-REG-EXT-PEND (toggle) ----
CHECKSUM: "5682980 2539581268"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-PEND: entropy_source acks every external read in its own cycle: rd_ack = rst_ni && req && !req_is_wr for FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA (hw/ip/entropy_source/rtl/entropy_source.sv:520-521,650-651,743-744), and the regblock ORs them into external_rd_ack (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:3308-3311,3316,3593). external_wr_ack is the literal 0 (:3291-3295) and is_external is set only on reads (:339,452,459). So decoded_req_is_external & ~external_wr_ack & ~external_rd_ack (:471) is 0 and external_pending stays at its reset 0 (:469). SymbiYosys proof (yosys-slang front end, prove mode, regblock with the entropy_source rd_ack equations): assert ast_esrc_extpend_zero (external_pending is 0 after the first reset) PASS; twins tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req and tw_esrc_extpend_rd_ack FAIL, so the reset guard, external requests and external read acks all occur. NOT waived: the other vectors of :471. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_extpend_zero, tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req, tw_esrc_extpend_rd_ack."
Toggle external_pending "logic external_pending"

// ---- SEP-ESRC-REG-EXT-STALL (condition) ----
CHECKSUM: "5682980 2119978618"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-STALL: entropy_source acks every external read in its own cycle: rd_ack = rst_ni && req && !req_is_wr for FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA (hw/ip/entropy_source/rtl/entropy_source.sv:520-521,650-651,743-744), and the regblock ORs them into external_rd_ack (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:3308-3311,3316,3593). external_wr_ack is the literal 0 (:3291-3295) and is_external is set only on reads (:339,452,459). So external_pending stays 0 (:469,471), and cpuif_req_stall_rd and cpuif_req_stall_wr, plain wires of external_pending (:223-224), stay 0, and the stalled arms of branch :133 (:139,144,149) are never taken. SymbiYosys proof (yosys-slang front end, prove mode, regblock with the entropy_source rd_ack equations): asserts ast_esrc_stall_rd_zero (cpuif_req_stall_rd, rows 573 '101', 574, 575, branch :133 arms 1 and 3, its toggle) and ast_esrc_stall_wr_zero (cpuif_req_stall_wr, rows 573 '110', 576, 577, branch :133 arm 5, its toggle) PASS; twins tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req and tw_esrc_extpend_rd_ack FAIL, so the reset guard is reached and external requests and read acks occur after it: both asserts are checked on live traffic. NOT waived: the other vectors of these conditions, branch :133 arms 0, 2, 4, 6, 7, and every handshake toggle. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_stall_rd_zero, ast_esrc_stall_wr_zero, tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req, tw_esrc_extpend_rd_ack."
Condition 573 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (2 "101")
Condition 573 "1986659825" "(cpuif_req & ( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) & ( ! (cpuif_req_is_wr & cpuif_req_stall_wr) )) 1 -1" (3 "110")
Condition 574 "2444199068" "( ! (((!cpuif_req_is_wr)) & cpuif_req_stall_rd) ) 1 -1" (2 "1")
Condition 575 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (1 "01")
Condition 575 "1170080477" "(((!cpuif_req_is_wr)) & cpuif_req_stall_rd) 1 -1" (3 "11")
Condition 576 "333285110" "( ! (cpuif_req_is_wr & cpuif_req_stall_wr) ) 1 -1" (2 "1")
Condition 577 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (1 "01")
Condition 577 "3073733329" "(cpuif_req_is_wr & cpuif_req_stall_wr) 1 -1" (3 "11")

// ---- SEP-ESRC-REG-EXT-STALL (branch) ----
CHECKSUM: "5682980 1592845875"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-STALL: entropy_source acks every external read in its own cycle: rd_ack = rst_ni && req && !req_is_wr for FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA (hw/ip/entropy_source/rtl/entropy_source.sv:520-521,650-651,743-744), and the regblock ORs them into external_rd_ack (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:3308-3311,3316,3593). external_wr_ack is the literal 0 (:3291-3295) and is_external is set only on reads (:339,452,459). So external_pending stays 0 (:469,471), and cpuif_req_stall_rd and cpuif_req_stall_wr, plain wires of external_pending (:223-224), stay 0, and the stalled arms of branch :133 (:139,144,149) are never taken. SymbiYosys proof (yosys-slang front end, prove mode, regblock with the entropy_source rd_ack equations): asserts ast_esrc_stall_rd_zero (cpuif_req_stall_rd, rows 573 '101', 574, 575, branch :133 arms 1 and 3, its toggle) and ast_esrc_stall_wr_zero (cpuif_req_stall_wr, rows 573 '110', 576, 577, branch :133 arm 5, its toggle) PASS; twins tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req and tw_esrc_extpend_rd_ack FAIL, so the reset guard is reached and external requests and read acks occur after it: both asserts are checked on live traffic. NOT waived: the other vectors of these conditions, branch :133 arms 0, 2, 4, 6, 7, and every handshake toggle. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_stall_rd_zero, ast_esrc_stall_wr_zero, tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req, tw_esrc_extpend_rd_ack."
Branch 5 "1722014690" "(axil_n_in_flight < 2'd2)" (1) "(axil_n_in_flight < 2'd2) 1,1,0,-,-,-,-"
Branch 5 "1722014690" "(axil_n_in_flight < 2'd2)" (3) "(axil_n_in_flight < 2'd2) 1,0,-,1,0,-,-"
Branch 5 "1722014690" "(axil_n_in_flight < 2'd2)" (5) "(axil_n_in_flight < 2'd2) 1,0,-,0,-,1,0"

// ---- SEP-ESRC-REG-EXT-STALL (toggle) ----
CHECKSUM: "5682980 2539581268"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-STALL: entropy_source acks every external read in its own cycle: rd_ack = rst_ni && req && !req_is_wr for FIFO_RDATA, BIW_OBS_RDATA and NOISE_OBS_RDATA (hw/ip/entropy_source/rtl/entropy_source.sv:520-521,650-651,743-744), and the regblock ORs them into external_rd_ack (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:3308-3311,3316,3593). external_wr_ack is the literal 0 (:3291-3295) and is_external is set only on reads (:339,452,459). So external_pending stays 0 (:469,471), and cpuif_req_stall_rd and cpuif_req_stall_wr, plain wires of external_pending (:223-224), stay 0, and the stalled arms of branch :133 (:139,144,149) are never taken. SymbiYosys proof (yosys-slang front end, prove mode, regblock with the entropy_source rd_ack equations): asserts ast_esrc_stall_rd_zero (cpuif_req_stall_rd, rows 573 '101', 574, 575, branch :133 arms 1 and 3, its toggle) and ast_esrc_stall_wr_zero (cpuif_req_stall_wr, rows 573 '110', 576, 577, branch :133 arm 5, its toggle) PASS; twins tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req and tw_esrc_extpend_rd_ack FAIL, so the reset guard is reached and external requests and read acks occur after it: both asserts are checked on live traffic. NOT waived: the other vectors of these conditions, branch :133 arms 0, 2, 4, 6, 7, and every handshake toggle. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_stall_rd_zero, ast_esrc_stall_wr_zero, tw_esrc_extpend_rst_seen, tw_esrc_extpend_ext_req, tw_esrc_extpend_rd_ack."
Toggle cpuif_req_stall_wr "logic cpuif_req_stall_wr"
Toggle cpuif_req_stall_rd "logic cpuif_req_stall_rd"

// ---- SEP-ESRC-REG-EXT-WR (condition) ----
CHECKSUM: "5682980 2119978618"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-EXT-WR: decoded_req_is_wr is cpuif_req_is_wr (hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv:485), and every term that sets is_external carries !cpuif_req_is_wr (:339,452,459), so decoded_req_is_external and decoded_req_is_wr are never 1 together: decoded_req & decoded_req_is_wr & ~decoded_req_is_external (:3297) never sees req=1, wr=1, external=1. SymbiYosys proof (yosys-slang front end, prove mode): assert ast_esrc_ext_never_wr PASS; twins tw_esrc_ext_dec_wr (decoded writes occur) and tw_esrc_extpend_ext_req (decoded external requests occur) FAIL. NOT waived: the other vectors of :3297. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ext_never_wr, tw_esrc_ext_dec_wr, tw_esrc_extpend_ext_req."
Condition 583 "3163379521" "(decoded_req & decoded_req_is_wr & ((~decoded_req_is_external))) 1 -1" (3 "110")

// ---- SEP-ESRC-REG-ACK-ELSE (branch) ----
CHECKSUM: "5682980 1592845875"
INSTANCE: sep_uvm_top.u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_entropy_source_reg
ANNOTATION: "SEP-ESRC-REG-ACK-ELSE: same-cycle structural tie, proven by SBY: assert ast_esrc_ack_else PASS, twin tw_esrc_ack_wr FAIL (SymbiYosys, abc pdr, unbounded). In the response always_ff (branch :164, hw/ip/entropy_source/regs/gen/sv/entropy_source_reg.sv), the outer if(cpuif_rd_ack || cpuif_wr_ack) (:174) and the inner if(cpuif_rd_ack) (:175) / else if(cpuif_wr_ack) (:180) read the same two nets in one evaluation, so the implicit else with both acks 0 inside the outer if is not reachable for any input. NOT waived: arms 0, 1 and 2 of this branch. Proof: hw/sys/sep/dv/formal/fpv/sby/sep_esrc_extreq.sby, tasks ast_esrc_ack_else, tw_esrc_ack_wr."
Branch 6 "3078954377" "(~arst_n)" (3) "(~arst_n) 0,1,0,0,-"
