// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Single source of truth for the sep_uvm_top TB signals, shared by the
// cocotb and SV-UVM shapes of tb_top.sv. Each signal is declared exactly
// once here and expanded by tb_top.sv into the shape the compile selects:
//
//   * cocotb (default): the ANSI port list -- `SEP_TB_IN*` become
//     `input wire <type>` ports, `SEP_TB_OUT` becomes `output <type>`, each
//     carrying the Verilator public metacomment.
//   * SV-UVM (`UVM` defined): internal TB signals -- every entry becomes a
//     plain `<type> <name>;` declaration, driven/observed by the harness
//     block at the end of tb_top.sv.
//
// Macro grammar (defined and undefined by tb_top.sv, nowhere else):
//   `SEP_TB_IN_FIRST(type, name) -- first list entry only (no leading
//                                   comma in the port-list expansion)
//   `SEP_TB_IN(type, name)       -- TB -> DUT stimulus
//   `SEP_TB_OUT(type, name)      -- DUT -> TB observable
//
// The comments name the cocotb driver of each pin; in the SV-UVM shape the
// harness drives the same pin from sep_tb_if or a quiescent tie-off.
//
// This file is NOT standalone-compilable; it exists only for inclusion
// inside the sep_uvm_top module header.

// Clocks (driven by cocotb)
`SEP_TB_IN_FIRST(logic, clk_i)
`SEP_TB_IN(logic, clk_wdt_i)
`SEP_TB_IN(logic, entropy_rosc_sample_clk_i)
// Free-running reference clock for the SEP_CPU_CTRL REFERENCE_COUNTER. It is a
// genuinely separate clock: prim_refclk_count_w_cdc counts on this edge and
// resynchronises the value onto clk_i, so leaving it undriven freezes the
// counter and its CDC.
`SEP_TB_IN(logic, clk_ref_i)

// Reset (driven by cocotb, active-low)
`SEP_TB_IN(logic, rst_ni)

// Boot/run controls (driven by cocotb)
`SEP_TB_IN(logic, ext_boot_seq_done_i)
`SEP_TB_IN(logic, mpc_reset_run_req)
// TEST_EN strap (frontdoor DUT input). Latched into secure_tm on fuse-sense-done
// (or on cold-reset release when security_disable is set). Default 0 = functional
// mode; drive 1 before sense to latch secure_tm. SECURE_TM does not qualify
// feature control.
`SEP_TB_IN(logic, test_en_strap_i)
// JTAG SW-reset hold (frontdoor DUT input jtag_sep_reset_ctrl_i). When 1,
// that engine is held in SW reset regardless of SW_RESET_N, so it never
// asserts crypto edn_req across rst_ni. Default 0 = CSR owns the bit.
`SEP_TB_IN(logic, jtag_otbn_rst_hold_i)
`SEP_TB_IN(logic, jtag_aes_rst_hold_i)
`SEP_TB_IN(logic, jtag_hmac_rst_hold_i)
`SEP_TB_IN(logic, jtag_kmac_rst_hold_i)
`SEP_TB_IN(logic, jtag_trng_rst_hold_i)
`SEP_TB_IN(logic, jtag_abr_rst_hold_i)
// JTAG sep_reset_n override (frontdoor jtag_sep_reset_ctrl_i). ovrd=0 selects
// sep_intermediate_reset_n, which stays low until fuse sense completes. ovrd=1
// selects val. Default 0 on both, so every other leaf keeps the sense-gated reset.
`SEP_TB_IN(logic, jtag_sep_reset_n_ovrd_i)
`SEP_TB_IN(logic, jtag_sep_reset_n_val_i)
// IC_RESET TDR for the SEP slice. tdr_en=0 keeps the per-port pins above.
// tdr_en=1 selects jtag_ic_reset_reg, sized to jtag_sep_reset_ctrl_t and
// packed the way jtag_ptap packs the SEP slice. Scan controls idle, and
// rst_n/trst_n stay released, so the register holds override-off.
`SEP_TB_IN(logic, jtag_ic_reset_tdr_en_i)
`SEP_TB_IN(logic, jtag_ic_reset_tck_i)
`SEP_TB_IN(logic, jtag_ic_reset_select_i)
`SEP_TB_IN(logic, jtag_ic_reset_capture_en_i)
`SEP_TB_IN(logic, jtag_ic_reset_shift_en_i)
`SEP_TB_IN(logic, jtag_ic_reset_update_en_i)
`SEP_TB_IN(logic, jtag_ic_reset_rst_n_i)
`SEP_TB_IN(logic, jtag_ic_reset_trst_n_i)
`SEP_TB_IN(logic, jtag_ic_reset_tdi_i)
`SEP_TB_OUT(logic, jtag_ic_reset_tdo_o)
// LC differential-integrity error inject. Default 0. When 1, tb forces a broken
// pair onto the selected pairs of the LCC decoder input (no legal OTP image can
// present one). See the force block in tb_top.sv.
`SEP_TB_IN(logic, lc_sigint_inject_i)
// Pairs the inject breaks: bit i is pair i, {data_i[4+i], data_i[i]} of the
// decoder input. 0, or a value with an X or Z bit, selects all four pairs.
`SEP_TB_IN(logic [sep_pkg::LcStateBitWidth-1:0], lc_sigint_pair_mask_i)
// Rail value of a broken pair: 1 drives both rails to 1; 0, X or Z drives both
// rails to 0.
`SEP_TB_IN(logic, lc_sigint_bad_value_i)
// Token-comparator redundancy fault inject. Default 0. Encoding:
//   3'b000 off
//   3'b001 collapse instance 0 of the selected comparator (both rails 0).
//          This also makes instance 0 disagree with 1 and 2, and the fault
//          output is the OR of the collapse and disagree terms, so this
//          mode does not prove the collapse detector exists. Isolating it
//          needs all three pairs alike and compute_comparison_vld_i=1.
//          SEC_DISABLE's valid is the sticky digest valid, not the RMA
//          digest_vld && fuse_sense_done term, so an all-alike force with
//          that valid still 0 is expected not to raise the SEC rail.
//   3'b010 disagree: instance 0 drives a legal mismatch pair while 1/2 match.
//          Every pair stays legal, so this isolates the disagree term.
//   3'b011 unanimous legal mismatch pair on all three instances
//   3'b100 unanimous legal match pair on all three instances
//          The two unanimous modes overwrite the gated comparator outputs,
//          so the presented token does not reach the result: they show that
//          a unanimous legal pair raises no fault, not that any particular
//          token compares a particular way.
// No legal token/OTP image can break the three identical compare cones. See
// the force block in tb_top.sv.
`SEP_TB_IN(logic [2:0], token_cmp_fault_inject_i)
// Which token comparator the inject hits. Default 0.
//   2'b00 RMA_SIP  2'b01 RMA_CHIPLET  2'b10 SEC_DISABLE
`SEP_TB_IN(logic [1:0], token_cmp_fault_sel_i)
// Which comparator copy a collapse (3'b001) or disagree (3'b010) pattern
// hits: 2'b00 copy 0, 2'b01 copy 1, 2'b10 copy 2. Default 0; an undriven or
// unknown value is copy 0, and 2'b11 forces nothing. The common-mode patterns
// force all three copies and ignore this select.
`SEP_TB_IN(logic [1:0], token_cmp_fault_copy_i)
// RMA_SIP digest test-enable inject. The production test input is tied
// low in this testbench, so the latch-freeze path has no frontdoor.
`SEP_TB_IN(logic, token_digest_test_en_inject_i)
// RMA_CHIPLET and SEC_DIS digest test-enable injects, one per retained digest
// latch. Default 0; the force is released when the input drops.
`SEP_TB_IN(logic, token_digest_chiplet_test_en_inject_i)
`SEP_TB_IN(logic, token_digest_sdis_test_en_inject_i)
// JTAG lifecycle filter integrity inject. Default 0. When 1, tb forces both
// rails of the byte at the decoder input of the JTAG lifecycle filter to 0.
// The LC_STATE shadow and the lifecycle controller decoder are not forced.
`SEP_TB_IN(logic, jtag_filter_lc_sigint_inject_i)
// eFuse sense status inject. Default 0. While 1, during fuse sense only, the
// shim's read-path copy of the bank model APB response to the READ of word
// efuse_sense_status_word_i carries pslverr = 1. Data and ready are not forced.
`SEP_TB_IN(logic, efuse_sense_status_inject_i)
`SEP_TB_IN(logic [7:0], efuse_sense_status_word_i)
// eFuse status inject, post-sense modes. Default 0. Each acts only after
// fuse sense done, on the bank access to word efuse_sense_status_word_i, and
// forces pslverr = 1 on one shim copy of the bank response:
// _read_i on a frontdoor READ (apb_fuse_bank_resp_r), _write_i on the bank
// write of a PROGRAM (apb_fuse_bank_resp_w), _readback_i on the bank
// read-back of a PROGRAM (apb_fuse_bank_resp_w_readback).
`SEP_TB_IN(logic, efuse_status_inject_read_i)
`SEP_TB_IN(logic, efuse_status_inject_write_i)
`SEP_TB_IN(logic, efuse_status_inject_readback_i)
// eFuse shim response hold. Default 0. While 1 and a PROGRAM command is at
// the post-guard port, the valid of the shim response at the sep input efuse_shim_command_resp_i is forced to 0.
`SEP_TB_IN(logic, efuse_shim_resp_hold_i)
// DMA host-path command-integrity inject. Default 0. When 1, tb forces a
// broken codeword onto the host-adapter command-integrity decoder input
// (software cannot emit a bad TL-UL user code). The checker
// still gates on a_valid, so a DMA-issued command is required. See the
// force block in tb_top.sv.
`SEP_TB_IN(logic, dma_host_intg_inject_i)
// SPI host register-bus command-integrity inject. Default 0. When 1, tb forces
// a broken codeword onto the command-integrity decoder input of the SPI host
// register block (software cannot emit a bad TL-UL user code). The checker
// gates on a_valid, so an SPI register access is required. See the force
// block in tb_top.sv.
`SEP_TB_IN(logic, spi_host_intg_inject_i)
// SPI host STATUS READY hold. Default 0. While 1, every software read of the
// SPI host STATUS register returns READY as 0; the READY state, the other
// STATUS bits and the reads of other registers stay unchanged. Nothing is
// forced until the input first reads 1, and READY reads its hardware value
// again from the next read after the input drops (owner
// `sep_rom_spi_init_fail_skip_test`). See the force block in tb_top.sv.
`SEP_TB_IN(logic, spi_host_ready_hold_i)
// Mailbox WRITE_DATA unstrobed-lane inject. Default 0. While the arm is 1, a
// W beat with WSTRB 0x0F or 0xF0 to the outbound WRITE_DATA of a mailbox
// selected in mbox_lane_inject_mbx_i carries mbox_lane_inject_data_i on its
// unstrobed lanes at the mailbox unit port. See the force block in tb_top.sv.
`SEP_TB_IN(logic, mbox_lane_inject_arm_i)
`SEP_TB_IN(logic [sep_pkg::NumMailboxes-1:0], mbox_lane_inject_mbx_i)
`SEP_TB_IN(logic [63:0], mbox_lane_inject_data_i)
// DMA host-path response error inject. Default 0. While 1 and CONTROL.OPCODE is not the zero
// fill, the host adapter's AXI-lite read and write resp is forced to SLVERR. A release can keep
// SLVERR until the response driver changes, so a DMA transfer after the drop can still fail.
// See tb_top.sv.
`SEP_TB_IN(logic, dma_host_rsp_err_inject_i)
// Response beats of each secure-DMA host transfer that complete normally before the inject above
// forces SLVERR. Default 0: SLVERR from the first beat. See tb_top.sv.
`SEP_TB_IN(logic [7:0], dma_host_rsp_err_pass_beats_i)
// AES software-reset readback inject. Default 0. While 1, reads of sep_reset_ctrl return bit 2
// (SW_RESET_N.aes_sw_rst_n) as 0; the register and the AES reset are not forced. See tb_top.sv.
`SEP_TB_IN(logic, aes_sw_rst_readback_inject_i)
// AES CTRL update error inject. Default 0. While 1, the AES core's shadowed-register update error
// input is 1, so STATUS.ALERT_RECOV_CTRL_UPDATE_ERR sets and a recoverable alert is sent.
`SEP_TB_IN(logic, aes_ctrl_update_err_inject_i)
// HMAC message-FIFO drain stall. Default 0. When 1, tb holds the FIFO's read
// side idle and the core's message valid toward the SHA-2 engine low, so the
// hash engine takes no word and the FIFO fills. A port rather
// than a plusarg so a test can raise it after the ROM's short self-test hash.
// See the force block in tb_top.sv.
`SEP_TB_IN(logic, hmac_fifo_drain_stall_i)
// KMAC message-FIFO drain stall. Default 0. When 1, tb holds the FIFO's read
// side idle (no FIFO read, no word to the KMAC core), so the FIFO fills. See the
// force block in tb_top.sv.
`SEP_TB_IN(logic, kmac_fifo_drain_stall_i)
// Crypto alert sender inject. Default 0. While crypto_alert_inject_i is 1, tb
// forces alert_p and alert_n of crypto alert receiver crypto_alert_inject_idx_i
// (0 to 10, the receiver order of crypto_alert_pulse_probe_o) both to
// crypto_alert_inject_val_i, which is not a differential code. Error inject,
// docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, crypto_alert_inject_i)
`SEP_TB_IN(logic [3:0], crypto_alert_inject_idx_i)
`SEP_TB_IN(logic, crypto_alert_inject_val_i)
// DMA alert sender inject. Default 0. While dma_alert_inject_i is 1, tb forces
// alert_p and alert_n of the secure DMA alert receiver both to
// dma_alert_inject_val_i, which is not a differential code. Error inject,
// docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, dma_alert_inject_i)
`SEP_TB_IN(logic, dma_alert_inject_val_i)
// The secure DMA alert receiver pair {alert_p, alert_n}, as the receiver sees
// it (after the dma_alert_inject_i force). Observation-only.
`SEP_TB_OUT(logic [1:0], dma_alert_rx_probe_o)
// WDT alert sender inject. No force unless the input is 1 (=== 1'b1); an
// undriven or X input forces nothing. While wdt_alert_integ_inject_i is 1, tb
// forces the pair {alert_p, alert_n} at the input of the watchdog alert receiver
// to wdt_alert_integ_inject_val_i.
// 2'b00 and 2'b11 are not a differential code. Error inject, docs/SEP_TB_ARCH.adoc.
// See the force block in tb_top.sv.
`SEP_TB_IN(logic, wdt_alert_integ_inject_i)
`SEP_TB_IN(logic [1:0], wdt_alert_integ_inject_val_i)
// The watchdog alert receiver pair {alert_p, alert_n}, as the receiver sees it
// (after the inject force). Observation-only.
`SEP_TB_OUT(logic [1:0], wdt_alert_rx_probe_o)
// Watchdog alert receiver outputs {alert_o, integ_fail_o}, the two terms of
// wdt_alert_o. Observation-only.
`SEP_TB_OUT(logic [1:0], wdt_alert_rx_terms_o)
// SPI host alert sender inject. No force unless the input is 1 (=== 1'b1); an
// undriven or X input forces nothing. While spi_alert_integ_inject_i is 1, tb
// forces the pair {alert_p, alert_n} at the input of the SPI host alert receiver to
// spi_alert_integ_inject_val_i. Error inject, docs/SEP_TB_ARCH.adoc. See the
// force block in tb_top.sv.
`SEP_TB_IN(logic, spi_alert_integ_inject_i)
`SEP_TB_IN(logic [1:0], spi_alert_integ_inject_val_i)
// The SPI host alert receiver pair {alert_p, alert_n}, as the receiver sees it
// (after the inject force). Observation-only.
`SEP_TB_OUT(logic [1:0], spi_alert_rx_probe_o)
// The three terms of the alert latch of sep_ot_spi_wrap: [2] alert_err_q,
// [1] alert_o, [0] integ_fail_o of the receiver. Observation-only.
`SEP_TB_OUT(logic [2:0], spi_alert_rx_terms_o)
// OTBN memory integrity flip. Live only in a run with +sep_otbn_intg_flip.
// While otbn_intg_flip_en_i is 1, every read response that the OTBN core takes
// from the memory otbn_intg_flip_mem_i selects (0 IMEM, 1 DMEM) reaches the
// integrity check with bit otbn_intg_flip_bit_i of the read word inverted: bit
// 0 to 38 of the 39-bit IMEM word, bit 0 to 311 of the 312-bit DMEM word
// (eight 39-bit words, word w in bits 39w to 39w+38). A bit index past the
// word flips nothing. The stored word does not change. otbn_intg_flip_count_o
// counts the corrupted responses since the enable rose. Error inject,
// docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, otbn_intg_flip_en_i)
`SEP_TB_IN(logic, otbn_intg_flip_mem_i)
`SEP_TB_IN(logic [8:0], otbn_intg_flip_bit_i)
`SEP_TB_OUT(logic [31:0], otbn_intg_flip_count_o)
// ESRC FIFO integrity inject, on the FIFO that the bench variable
// esrc_fifo_inj_fifo selects (tb_top.sv: 0 main, 1 BIW observe, 2 raw-noise
// observe). Default 0. While esrc_fifo_parity_inject_i
// is 1, the parity nibble that the FIFO reads with its head entry has bit
// esrc_fifo_parity_bit_i inverted. While esrc_fifo_ptr_inject_i is 1, one copy
// of one pointer pair holds its value at the rise of the input with bit
// esrc_fifo_ptr_bit_i (0 to 6) inverted; esrc_fifo_ptr_sel_i[1] selects the
// pointer (0 write, 1 read) and esrc_fifo_ptr_sel_i[0] the copy (0 primary,
// 1 secondary). Error inject, docs/SEP_TB_ARCH.adoc. See the force block in
// tb_top.sv.
`SEP_TB_IN(logic, esrc_fifo_parity_inject_i)
`SEP_TB_IN(logic [1:0], esrc_fifo_parity_bit_i)
`SEP_TB_IN(logic, esrc_fifo_ptr_inject_i)
`SEP_TB_IN(logic [1:0], esrc_fifo_ptr_sel_i)
`SEP_TB_IN(logic [2:0], esrc_fifo_ptr_bit_i)
// ESRC health-test counter-copy inject. Default 0. At the rise of
// esrc_cntr_inject_i the bench takes the secondary copy of one prim_count
// counter with bit esrc_cntr_inject_bit_i[4:0] inverted, and holds that copy at
// that value while the input stays 1, so the two copies disagree.
// esrc_cntr_inject_bit_i[7:5] selects the counter: 0 REPCNT_TOTAL_FAILS,
// 1 the window counter, 2/3/4 the repetition-count/adaptive-proportion/Markov
// counter of one lane, 5 a total-fails counter, 6 an alert-fails counter, 7 a
// counter of the 32-bit health test (the lane variable selects the test).
// The lane and the counter within a target come from the bench variables
// esrc_cntr_inj_lane and esrc_cntr_inj_slot (tb_top.sv). A bit index at or above
// the counter width flips no bit. Error inject, docs/SEP_TB_ARCH.adoc. See the
// force block in tb_top.sv.
`SEP_TB_IN(logic, esrc_cntr_inject_i)
`SEP_TB_IN(logic [7:0], esrc_cntr_inject_bit_i)
// Readback of the counter that esrc_cntr_inject_bit_i[7:5], esrc_cntr_inj_lane
// and esrc_cntr_inj_slot select, zero-extended to 32 bits: the primary copy, the
// secondary copy and the counter's registered copy-mismatch flag (prim_count
// err_o). All 0 when the selection names no counter. Read-only.
`SEP_TB_OUT(logic [31:0], esrc_cntr_copy_pri_o)
`SEP_TB_OUT(logic [31:0], esrc_cntr_copy_sec_o)
`SEP_TB_OUT(logic, esrc_cntr_copy_err_o)
// ESRC noise-source stuck-at inject. Default 0. While bit i of
// esrc_noise_stuck_en_i is 1, the ring-oscillator output of lane i is forced to
// bit i of esrc_noise_stuck_val_i, upstream of the sampling flop, and the
// +esrc_noise_force drive of that lane is released. Error inject,
// docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic [11:0], esrc_noise_stuck_en_i)
`SEP_TB_IN(logic [11:0], esrc_noise_stuck_val_i)
// ESRC ring-output inject. Default 0. While esrc_ring_noise_en_i is 1, the noise
// output port of the ring oscillator array is forced to esrc_ring_noise_val_i,
// bit i for ring i. Error inject, docs/SEP_TB_ARCH.adoc.
`SEP_TB_IN(logic, esrc_ring_noise_en_i)
`SEP_TB_IN(logic [11:0], esrc_ring_noise_val_i)
// ESRC main state machine error-output inject. Default 0. While
// esrc_main_sm_err_inject_i is 1, the error output of the entropy-source main
// state machine, as entropy_source reads it (main_sm_err), is forced to 1. The
// state machine is not forced. Error inject, docs/SEP_TB_ARCH.adoc. See the force
// block in tb_top.sv.
`SEP_TB_IN(logic, esrc_main_sm_err_inject_i)
// Key Manager OTP input rail flip (HK-OTP). Default 0. While
// km_otp_flip_en_i is 1, the KM OTP input otp_data_i of the Key Manager is
// held at the value it had at the rise of the input XOR km_otp_flip_mask_i.
// The mask has the km_otp_data_t layout and width (3596 bits, life_cycle
// and the two demotion_state fields at the top): each dual-rail field is
// {complement rail, value rail}, so a mask bit on one rail is a single-rail
// flip and the same bit on both rails is a legal value change. Error inject,
// docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, km_otp_flip_en_i)
`SEP_TB_IN(logic [$bits(km_intf_pkg::km_otp_data_t)-1:0], km_otp_flip_mask_i)
// Key Manager DRBG sampler TVALID withdrawal (HK-STRM). Default 0. While
// km_strm_wd_arm_i is 1 the bench drives the sampler sink TVALID once: with
// km_strm_wd_mode_i 0, high for one clock in a clock with the sink TREADY low,
// then low for one clock; with km_strm_wd_mode_i 1, high in the clock in which
// a DATA read starts (the sampler leaves its idle state on the next edge),
// then low until the read ends. TDATA and TSTRB are not driven. Error inject,
// docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, km_strm_wd_arm_i)
`SEP_TB_IN(logic, km_strm_wd_mode_i)
// Key Manager DRBG sampler partial beat and withdrawal (HK-STRM-PAT). Default
// 0. While km_strm_pat_arm_i is 1 (and km_strm_wd_arm_i is 0) the bench drives
// the sampler sink TVALID, TDATA and TSTRB once: one beat with TDATA
// km_strm_pat_data_i and TSTRB 0x1 in the first clock with the sink TREADY
// high, then TVALID low until a clock with the sink TREADY low, TVALID high in
// that clock and low in the next. Error inject, docs/SEP_TB_ARCH.adoc. See the
// force block in tb_top.sv.
`SEP_TB_IN(logic, km_strm_pat_arm_i)
`SEP_TB_IN(logic [31:0], km_strm_pat_data_i)
// Key Manager DRBG sampler assertion control. Default 0. While it is 1 the
// sampler assertion KmDrbgTvalidStability_A is off (VCS), for a leg in which
// the external TRNG stream source withdraws a held beat. It drives nothing in
// the DUT. See the assertion control in tb_top.sv.
`SEP_TB_IN(logic, km_drbg_wd_waive_i)
// KM-SRAM read address: word index of the KM SRAM array word that
// km_sram_peek_o shows. A select of the read-only tap; it drives nothing in
// the DUT. Default 0.
`SEP_TB_IN(logic [12:0], km_sram_peek_addr_i)
// Key Manager KMCSR IRQ_SET pulse (HK-IRQSET). Default 0. At the first falling
// edge with km_irqset_arm_i at 1 and a non-zero km_irqset_mask_i, the IRQ_SET
// field of each set mask bit (bit i is IRQ_STATUS bit i) is high for one clock.
// One pulse per arm. Error inject, docs/SEP_TB_ARCH.adoc. See the force block
// in tb_top.sv.
`SEP_TB_IN(logic, km_irqset_arm_i)
`SEP_TB_IN(logic [KM_CSR_IRQ_SET_REG_RSVD_SHIFT-1:0], km_irqset_mask_i)
// Key Manager mailbox flow-error inject. Default 0. At the first falling edge
// with km_mbox_ovf_inject_i at 1 the KM outbound-overflow detect net of the KM
// mailbox is forced to 1 for one clock; km_mbox_udf_inject_i does the same for
// the KM inbound-underflow detect net. One pulse per rise of the input. The
// FIFOs are not forced. Error inject, docs/SEP_TB_ARCH.adoc.
`SEP_TB_IN(logic, km_mbox_ovf_inject_i)
`SEP_TB_IN(logic, km_mbox_udf_inject_i)
// Key Manager CPU internal IRQ lines (HK-CPUIRQ). Default 0. At the first
// falling edge with km_cpuirq_arm_i at 1 and a non-zero km_cpuirq_lines_i, bit
// 0 drives PicoRV32 irq line 1 (EBREAK or illegal instruction) and bit 1 drives
// line 2 (bus error) high for one clock. One pulse per arm. Error inject,
// docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, km_cpuirq_arm_i)
`SEP_TB_IN(logic [1:0], km_cpuirq_lines_i)
// Key Manager KPV read-data bit flip (HK-KPV). Default 0. While
// km_kpv_flip_en_i is 1, every KM-port read of the logical word index
// km_kpv_flip_index_i (slot x words per slot + word) returns the read data
// after the descrambler with bit km_kpv_flip_bit_i inverted. The stored word
// does not change. Error inject, docs/SEP_TB_ARCH.adoc. See the force block in
// tb_top.sv.
`SEP_TB_IN(logic, km_kpv_flip_en_i)
`SEP_TB_IN(logic [$clog2(key_manager_addrmap_pkg::KEY_MANAGER_KPV_KEY_ENTRY_NUM *
                         key_manager_addrmap_pkg::KEY_MANAGER_KPV_KEY_ENTRY_WORD_NUM)-1:0],
           km_kpv_flip_index_i)
`SEP_TB_IN(logic [$clog2(8 * key_manager_addrmap_pkg::KEY_MANAGER_KPV_KEY_ENTRY_SIZE /
                         key_manager_addrmap_pkg::KEY_MANAGER_KPV_KEY_ENTRY_WORD_NUM)-1:0],
           km_kpv_flip_bit_i)
// Key Manager macro response parity flip (HK-PAR). Default 0. While
// km_par_arm_i is 1, the N-th read response (N = km_par_n_i, from 1) since the
// arm of the ROM (km_par_mem_i 0) or the SRAM (km_par_mem_i 1) reaches the KM
// with parity bit km_par_lane_i inverted, for one clock. One flip per arm; N of
// 0 leaves the hook idle. Error inject on the sep inputs km_rom_mem_rsp_i and
// km_sram_mem_rsp_i, docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, km_par_arm_i)
`SEP_TB_IN(logic, km_par_mem_i)
`SEP_TB_IN(logic [1:0], km_par_lane_i)
`SEP_TB_IN(logic [7:0], km_par_n_i)
// External TRNG stream driver (top-port drive of the sep input
// ext_trng_axis_req_i[2:0], docs/SEP_TB_ARCH.adoc). Default 0. While bit i of
// ext_trng_drive_en_i is 1, stream i carries tvalid ext_trng_tvalid_i[i], tdata
// ext_trng_tdata_i[32*i +: 32] and tstrb ext_trng_tstrb_i[4*i +: 4]; with the
// bit 0 the stream keeps the tie-off of the integration wrapper (all zero).
// cocotb/env/sep_ext_trng_stream.py drives these pins.
`SEP_TB_IN(logic [2:0], ext_trng_drive_en_i)
`SEP_TB_IN(logic [2:0], ext_trng_tvalid_i)
`SEP_TB_IN(logic [95:0], ext_trng_tdata_i)
`SEP_TB_IN(logic [11:0], ext_trng_tstrb_i)
// External TRNG interrupt (top-port drive of the sep input ext_trng_irq_i, PIC
// source 17). Default 0, the tie-off of the integration wrapper.
`SEP_TB_IN(logic, ext_trng_irq_drive_i)
// AXI Extension port responder (top-port drive of the sep input
// sep_external_axi_resp_i, docs/SEP_TB_ARCH.adoc). Live only in a run with
// +sep_ext_port_responder, where ext_port_rsp_on_o reads 1. The B response of
// a write is ext_port_rsp_bresp_i at its AW handshake. R beat k of a read
// answers RRESP ext_port_rsp_rresp_i[2k +: 2] and RDATA
// ext_port_rsp_rdata_i[64k +: 64], sampled at its AR handshake.
`SEP_TB_IN(logic [1:0], ext_port_rsp_bresp_i)
`SEP_TB_IN(logic [15:0], ext_port_rsp_rresp_i)
`SEP_TB_IN(logic [511:0], ext_port_rsp_rdata_i)
`SEP_TB_OUT(logic, ext_port_rsp_on_o)
// TRNG AXI-Lite passthrough responder (top-port drive of the sep input
// ext_trng_axil_resp_i, docs/SEP_TB_ARCH.adoc). Live only in a run with
// +sep_ext_trng_axil_responder, from the first clock with
// ext_trng_axil_rsp_en_i at 1; then it stays on for the rest of the run and
// ext_trng_axil_rsp_on_o reads 1. ext_trng_axil_rsp_bcnt_o and _rcnt_o count
// the B and R handshakes at the port since the last rise of the enable. B
// handshake k answers BRESP ext_trng_axil_rsp_bresp_i[2j +: 2] and R handshake k
// answers RRESP ext_trng_axil_rsp_rresp_i[2j +: 2] and RDATA
// ext_trng_axil_rsp_rdata_i[32j +: 32], with j = k modulo 8.
`SEP_TB_IN(logic, ext_trng_axil_rsp_en_i)
`SEP_TB_IN(logic [15:0], ext_trng_axil_rsp_bresp_i)
`SEP_TB_IN(logic [15:0], ext_trng_axil_rsp_rresp_i)
`SEP_TB_IN(logic [255:0], ext_trng_axil_rsp_rdata_i)
`SEP_TB_OUT(logic, ext_trng_axil_rsp_on_o)
`SEP_TB_OUT(logic [31:0], ext_trng_axil_rsp_bcnt_o)
`SEP_TB_OUT(logic [31:0], ext_trng_axil_rsp_rcnt_o)
// Boundary interrupt input of the PIC (sep_wrapper sep_ext_interrupts_i,
// extintsrc_req_i of sep). Default 0. A leaf drives one or two bits to raise a
// pending source above PIC source 43 (top-port drive, docs/SEP_TB_ARCH.adoc).
`SEP_TB_IN(logic [sep_pkg::NUM_EXTERNAL_IRQS-1:0], sep_ext_interrupts_i)
// Machine timer interrupt pin of sep (sep_wrapper timer_int, mip.MTIP). A value
// other than 1 drives 0. Default 0 (top-port drive, docs/SEP_TB_ARCH.adoc).
`SEP_TB_IN(logic, timer_int_i)
// Machine software interrupt pin of sep (sep_wrapper soft_int, mip.MSIP). A
// value other than 1 drives 0. Default 0 (top-port drive, docs/SEP_TB_ARCH.adoc).
`SEP_TB_IN(logic, soft_int_i)
// Outbound responder response control (tb/sep_outbound_mbx.sv), default 0.
// smn_outbound_resp_hold_i=1 keeps the responder from raising a B or R
// response; one already on offer completes, and the requests are still
// accepted. smn_outbound_rd_slverr_i=1 at the AR handshake makes every R beat
// of that read answer SLVERR. Error inject, docs/SEP_TB_ARCH.adoc.
`SEP_TB_IN(logic, smn_outbound_resp_hold_i)
`SEP_TB_IN(logic, smn_outbound_rd_slverr_i)
// Outbound responder request-side control (tb/sep_outbound_mbx.sv), default 0.
// Bit 0, 1 and 2 of smn_outbound_ready_stall_i hold AW READY, W READY and AR
// READY of the responder low while the bit is high. smn_outbound_rd_addr_data_i=1
// returns {~a, a} on every R beat, a being the low 32 bits of the 8-byte-aligned
// beat address. docs/SEP_TB_ARCH.adoc.
`SEP_TB_IN(logic [2:0], smn_outbound_ready_stall_i)
`SEP_TB_IN(logic, smn_outbound_rd_addr_data_i)
// Outbound responder response fields (tb/sep_outbound_mbx.sv), default 0. A
// bit other than 1 reads 0. smn_outbound_bresp_i is the BRESP of a write burst,
// sampled at its last W beat. smn_outbound_rresp_i is the RRESP of every beat
// of a read, sampled at its AR handshake; smn_outbound_rd_slverr_i=1 overrides
// it with SLVERR. EXOKAY is not a legal code here: no master issues an
// exclusive access. smn_outbound_rsp_user_i is the BUSER and RUSER of every
// response while it is VALID. smn_outbound_rdata_xor_i is XORed into the RDATA
// of every beat.
`SEP_TB_IN(logic [1:0], smn_outbound_bresp_i)
`SEP_TB_IN(logic [1:0], smn_outbound_rresp_i)
`SEP_TB_IN(logic [11:0], smn_outbound_rsp_user_i)
`SEP_TB_IN(logic [63:0], smn_outbound_rdata_xor_i)
// DFT pins of sep (top-port drive, docs/SEP_TB_ARCH.adoc). test_en_i other
// than 1 drives 0 and scan_rst_ni_i other than 0 drives 1, which is the
// functional mode.
`SEP_TB_IN(logic, test_en_i)
`SEP_TB_IN(logic, scan_rst_ni_i)
// DMI enables of sep (top-port drive). A value other than 1 drives 0, so the
// debug module ignores the DMI core aperture and the dmi_uncore_* outputs stay
// idle. tb_dmi_uncore_rdata drives the wrapper input dmi_uncore_rdata; a bit
// other than 1 drives 0.
`SEP_TB_IN(logic, dmi_core_enable_i)
`SEP_TB_IN(logic, dmi_uncore_enable_i)
`SEP_TB_IN(logic [31:0], tb_dmi_uncore_rdata)
// Core JTAG TAP pins (top-port drive). jtag_bench_own_i other than 1 keeps the
// pins on the tb_top registers that program_reset_vector_tdr drives (TRST low
// outside that task). With jtag_bench_own_i = 1 cocotb drives the four pins.
`SEP_TB_IN(logic, jtag_bench_own_i)
`SEP_TB_IN(logic, jtag_tck_i)
`SEP_TB_IN(logic, jtag_tms_i)
`SEP_TB_IN(logic, jtag_tdi_i)
`SEP_TB_IN(logic, jtag_trst_n_i)
// TCM bit-flip (error inject, docs/SEP_TB_ARCH.adoc). A rising edge of
// tcm_flip_i XORs tcm_flip_mask_i into the stored 39-bit word of the ICCM or
// DCCM macro that holds byte address tcm_flip_addr_i (bits 31:0 data, 38:32
// ECC). +sep_tcm_flip_list=<file> applies a list of flips after each
// tcm_load_i image load. See tb_backdoor_mem in tb_top.sv.
`SEP_TB_IN(logic, tcm_flip_i)
`SEP_TB_IN(logic [31:0], tcm_flip_addr_i)
`SEP_TB_IN(logic [38:0], tcm_flip_mask_i)
// Boot ROM bit-flip (error inject). A rising edge of rom_flip_i XORs
// rom_flip_mask_i into the stored 72-bit boot ROM word (data and parity) rom_flip_index_i.
`SEP_TB_IN(logic, rom_flip_i)
`SEP_TB_IN(logic [12:0], rom_flip_index_i)
`SEP_TB_IN(logic [sep_pkg::SEP_BOOT_ROM_WORD_WIDTH-1:0], rom_flip_mask_i)
// Runtime warm-handler deposit (docs/SEP_TB_ARCH.adoc). A rising edge of
// runtime_cold_scratch7_we_i writes runtime_cold_scratch7_wdata_i into COLD
// Scratch 7; runtime_cold_scratch7_ack_o rises after the write and falls when
// the request drops. Default 0: the slot is not written.
`SEP_TB_IN(logic, runtime_cold_scratch7_we_i)
`SEP_TB_IN(logic [31:0], runtime_cold_scratch7_wdata_i)
`SEP_TB_OUT(logic, runtime_cold_scratch7_ack_o)

// ------------------------------------------------------------------
// Flat CPU-LSU AXI manager (cocotbext-axi AxiMaster, prefix s_axi)
// sep_cpu.lsu_axi_* = sep_32_64_3_12 (addr32/data64/id3/user12)
// ------------------------------------------------------------------
// Write address channel
`SEP_TB_IN(logic [2:0], s_axi_awid)
`SEP_TB_IN(logic [31:0], s_axi_awaddr)
`SEP_TB_IN(logic [7:0], s_axi_awlen)
`SEP_TB_IN(logic [2:0], s_axi_awsize)
`SEP_TB_IN(logic [1:0], s_axi_awburst)
`SEP_TB_IN(logic, s_axi_awlock)
`SEP_TB_IN(logic [3:0], s_axi_awcache)
`SEP_TB_IN(logic [2:0], s_axi_awprot)
`SEP_TB_IN(logic [3:0], s_axi_awqos)
`SEP_TB_IN(logic [3:0], s_axi_awregion)
`SEP_TB_IN(logic [11:0], s_axi_awuser)
`SEP_TB_IN(logic, s_axi_awvalid)
`SEP_TB_OUT(logic, s_axi_awready)
// Write data channel
`SEP_TB_IN(logic [63:0], s_axi_wdata)
`SEP_TB_IN(logic [7:0], s_axi_wstrb)
`SEP_TB_IN(logic, s_axi_wlast)
`SEP_TB_IN(logic [11:0], s_axi_wuser)
`SEP_TB_IN(logic, s_axi_wvalid)
`SEP_TB_OUT(logic, s_axi_wready)
// Write response channel
`SEP_TB_OUT(logic [2:0], s_axi_bid)
`SEP_TB_OUT(logic [1:0], s_axi_bresp)
`SEP_TB_OUT(logic [11:0], s_axi_buser)
`SEP_TB_OUT(logic, s_axi_bvalid)
`SEP_TB_IN(logic, s_axi_bready)
// Read address channel
`SEP_TB_IN(logic [2:0], s_axi_arid)
`SEP_TB_IN(logic [31:0], s_axi_araddr)
`SEP_TB_IN(logic [7:0], s_axi_arlen)
`SEP_TB_IN(logic [2:0], s_axi_arsize)
`SEP_TB_IN(logic [1:0], s_axi_arburst)
`SEP_TB_IN(logic, s_axi_arlock)
`SEP_TB_IN(logic [3:0], s_axi_arcache)
`SEP_TB_IN(logic [2:0], s_axi_arprot)
`SEP_TB_IN(logic [3:0], s_axi_arqos)
`SEP_TB_IN(logic [3:0], s_axi_arregion)
`SEP_TB_IN(logic [11:0], s_axi_aruser)
`SEP_TB_IN(logic, s_axi_arvalid)
`SEP_TB_OUT(logic, s_axi_arready)
// Read data channel
`SEP_TB_OUT(logic [2:0], s_axi_rid)
`SEP_TB_OUT(logic [63:0], s_axi_rdata)
`SEP_TB_OUT(logic [1:0], s_axi_rresp)
`SEP_TB_OUT(logic, s_axi_rlast)
`SEP_TB_OUT(logic [11:0], s_axi_ruser)
`SEP_TB_OUT(logic, s_axi_rvalid)
`SEP_TB_IN(logic, s_axi_rready)

// ------------------------------------------------------------------
// Flat SMN-inbound external AXI manager (cocotbext-axi AxiMaster, prefix
// m_axi). This is the DUT's REAL external inbound port (smn_inbound_axi_*,
// sep_56_64_6_12: addr56/data64/id6/user12) -- a true frontdoor master on a
// real DUT port. Unlike the CPU-LSU splice (s_axi), which attaches to the
// internal LSU bus, this path traverses the SEP inbound filter
// (u_inbound_filter), which is block-by-default and is skipped
// only when feat_ctrl.sep_debug=1. `sep_lcc_uvm_inbound_filter_gating_test` drives
// it to prove external AXI is blocked (PROD) / allowed (PROD_DBG_1). Idle
// unless a test drives it (the agent drives these to a clean idle from t=0).
// ------------------------------------------------------------------
// Write address channel
`SEP_TB_IN(logic [5:0], m_axi_awid)
`SEP_TB_IN(logic [55:0], m_axi_awaddr)
`SEP_TB_IN(logic [7:0], m_axi_awlen)
`SEP_TB_IN(logic [2:0], m_axi_awsize)
`SEP_TB_IN(logic [1:0], m_axi_awburst)
`SEP_TB_IN(logic, m_axi_awlock)
`SEP_TB_IN(logic [3:0], m_axi_awcache)
`SEP_TB_IN(logic [2:0], m_axi_awprot)
`SEP_TB_IN(logic [3:0], m_axi_awqos)
`SEP_TB_IN(logic [3:0], m_axi_awregion)
`SEP_TB_IN(logic [11:0], m_axi_awuser)
`SEP_TB_IN(logic, m_axi_awvalid)
`SEP_TB_OUT(logic, m_axi_awready)
// Write data channel
`SEP_TB_IN(logic [63:0], m_axi_wdata)
`SEP_TB_IN(logic [7:0], m_axi_wstrb)
`SEP_TB_IN(logic, m_axi_wlast)
`SEP_TB_IN(logic [11:0], m_axi_wuser)
`SEP_TB_IN(logic, m_axi_wvalid)
`SEP_TB_OUT(logic, m_axi_wready)
// Write response channel
`SEP_TB_OUT(logic [5:0], m_axi_bid)
`SEP_TB_OUT(logic [1:0], m_axi_bresp)
`SEP_TB_OUT(logic [11:0], m_axi_buser)
`SEP_TB_OUT(logic, m_axi_bvalid)
`SEP_TB_IN(logic, m_axi_bready)
// Read address channel
`SEP_TB_IN(logic [5:0], m_axi_arid)
`SEP_TB_IN(logic [55:0], m_axi_araddr)
`SEP_TB_IN(logic [7:0], m_axi_arlen)
`SEP_TB_IN(logic [2:0], m_axi_arsize)
`SEP_TB_IN(logic [1:0], m_axi_arburst)
`SEP_TB_IN(logic, m_axi_arlock)
`SEP_TB_IN(logic [3:0], m_axi_arcache)
`SEP_TB_IN(logic [2:0], m_axi_arprot)
`SEP_TB_IN(logic [3:0], m_axi_arqos)
`SEP_TB_IN(logic [3:0], m_axi_arregion)
`SEP_TB_IN(logic [11:0], m_axi_aruser)
`SEP_TB_IN(logic, m_axi_arvalid)
`SEP_TB_OUT(logic, m_axi_arready)
// Read data channel
`SEP_TB_OUT(logic [5:0], m_axi_rid)
`SEP_TB_OUT(logic [63:0], m_axi_rdata)
`SEP_TB_OUT(logic [1:0], m_axi_rresp)
`SEP_TB_OUT(logic, m_axi_rlast)
`SEP_TB_OUT(logic [11:0], m_axi_ruser)
`SEP_TB_OUT(logic, m_axi_rvalid)
`SEP_TB_IN(logic, m_axi_rready)

// ------------------------------------------------------------------
// Flat SEP-OTP JTAG AXI-Lite manager (cocotbext-axi AxiLiteMaster, prefix
// j_axi). This is the DUT's real `axil_sep_otp_jtag_*` port (efuse_axil:
// addr32/data32) -- the debug/JTAG path into the eFuse interface controller,
// which arbitrates with the CPU's eFuse-MMR path at the eFuse AXI-Lite mux and
// is LC-state-gated (outside TEST_DEV and RMA_CHIPLET, and on an LC_STATE
// integrity error, the JTAG path may read/write only the MMR token region; a
// shadow/CSR access is routed to an error slave -> SLVERR, 0xbadcab1e).
// Idle unless a test drives it.
// ------------------------------------------------------------------
`SEP_TB_IN(logic [31:0], j_axi_awaddr)
`SEP_TB_IN(logic [2:0], j_axi_awprot)
`SEP_TB_IN(logic, j_axi_awvalid)
`SEP_TB_OUT(logic, j_axi_awready)
`SEP_TB_IN(logic [31:0], j_axi_wdata)
`SEP_TB_IN(logic [3:0], j_axi_wstrb)
`SEP_TB_IN(logic, j_axi_wvalid)
`SEP_TB_OUT(logic, j_axi_wready)
`SEP_TB_OUT(logic [1:0], j_axi_bresp)
`SEP_TB_OUT(logic, j_axi_bvalid)
`SEP_TB_IN(logic, j_axi_bready)
`SEP_TB_IN(logic [31:0], j_axi_araddr)
`SEP_TB_IN(logic [2:0], j_axi_arprot)
`SEP_TB_IN(logic, j_axi_arvalid)
`SEP_TB_OUT(logic, j_axi_arready)
`SEP_TB_OUT(logic [31:0], j_axi_rdata)
`SEP_TB_OUT(logic [1:0], j_axi_rresp)
`SEP_TB_OUT(logic, j_axi_rvalid)
`SEP_TB_IN(logic, j_axi_rready)

// ------------------------------------------------------------------
// CPU firmware-boot controls/observables (driven/read by cocotb in the
// `+cpu_boot` run mode; left at 0 by the no-CPU smoke tests).
// ------------------------------------------------------------------
// Desired reset PC[31:1], driven to the wrapper's rst_vec input.
`SEP_TB_IN(logic [31:1], rst_vec_i)
// JTAG IDCODE bits [31:1], driven to the sep_wrapper input jtag_id (sep
// jtag_id_i). Default 0; an undriven or unknown value drives 0.
`SEP_TB_IN(logic [31:1], jtag_id_i)
`SEP_TB_IN(logic, i_cpu_run_req_i)  // async run request to the core
// MPC debug halt/run requests and the CPU halt request of sep_wrapper
// (mpc_debug_halt_req_i, mpc_debug_run_req_i, cpu_halt_req_i). A value other
// than 1 drives 0.
`SEP_TB_IN(logic, tb_mpc_debug_halt_req)
`SEP_TB_IN(logic, tb_mpc_debug_run_req)
`SEP_TB_IN(logic, tb_cpu_halt_req)
`SEP_TB_IN(logic, tcm_load_i)  // strobe: backdoor-load TCM image
// WDT reset INPUT to the DUT (a real sep primary input). Default-driven 1
// (deasserted) by sep_base_test for every test; the wdt-reset-path test
// pulses it to 0 to exercise wdt_rst_ni -> sep_cpu_reset_n.
`SEP_TB_IN(logic, wdt_rst_ni_i)
// EL2 debugger reset INPUT to the DUT (sep.sv dbg_rstb_i, a real sep primary
// input). sep_base_test pulses it low during the cold reset and then holds it
// at 1. sep_debug_master_target_matrix_test (CHK-DBG-RST) pulses it to 0 and
// grades that the CPU and SEP resets stay released.
`SEP_TB_IN(logic, dbg_rstb_i)
`SEP_TB_OUT(logic, o_cpu_run_ack_o)  // core run acknowledge (XMR-tapped)
`SEP_TB_OUT(logic, cpu_trace_valid_o)  // retired-instruction valid
`SEP_TB_OUT(logic [31:0], cpu_trace_addr_o)  // retired-instruction PC
`SEP_TB_OUT(logic [31:0], cpu_trace_insn_o)  // retired instruction encoding
`SEP_TB_OUT(logic [4:0], cpu_trace_ecause_o)  // exception cause (with dbg_cpu_trace_exc_o)
`SEP_TB_OUT(logic, cpu_trace_interrupt_o)  // exception was an interrupt
`SEP_TB_OUT(logic [31:0], cpu_trace_tval_o)  // trap value (faulting addr/insn)
`SEP_TB_OUT(logic, fw_done_o)  // firmware signaled completion
`SEP_TB_OUT(logic, fw_pass_o)  // completion was PASS
`SEP_TB_OUT(logic [7:0], fw_char_o)  // firmware console byte
`SEP_TB_OUT(logic, fw_char_valid_o)  // console byte strobe
// Boot bring-up debug observables (cheap XMR/struct taps).
`SEP_TB_OUT(logic, dbg_iccm_active_o)  // core asserting any ICCM bank clken (fetching)
`SEP_TB_OUT(logic [13:0], dbg_iccm_addr_o)  // ICCM bank-0 row address being fetched
`SEP_TB_OUT(logic, dbg_dccm_active_o)  // core asserting any DCCM bank clken
`SEP_TB_OUT(logic, dbg_sep_reset_n_o)  // SEP internal reset released
// CPU warm reset (sep_cpu_reset_n = sep_reset_n & wdt_rst_ni).
`SEP_TB_OUT(logic, sep_cpu_reset_n_o)
// Reset inputs (rst_ni) of the SEP SRAM and boot ROM memory interfaces
// (u_sram_memory_interface, u_boot_rom_memory_interface). Monitor only.
`SEP_TB_OUT(logic, pr_sram_memif_rst_n_o)
`SEP_TB_OUT(logic, pr_rom_memif_rst_n_o)
// SEP SRAM reset zeroing done (u_sram_memory_interface init_done_o): low from the
// SEP reset until every SRAM word holds the zero codeword. Monitor only.
`SEP_TB_OUT(logic, pr_sram_init_done_o)
`SEP_TB_OUT(logic, dbg_cpu_trace_exc_o)  // retired-instruction exception flag
`SEP_TB_OUT(logic, sep_fuse_sense_done_o)  // SEP fuse sense completed
// Sensed eFuse shadow-register array, flattened to a top-level OUTPUT PORT
// (not an internal signal) so cocotb reads it reliably -- same access
// pattern as every other observable above. Default backdoor data-compare
// path; one eFuse test uses the AXI front door instead.
`SEP_TB_OUT(logic [sep_efuse_pkg::NumEfuseBits-1:0], efuse_shadow_probe_o)
// The three public-ID fields of the Key Manager's OTP input, taken at the KM
// instance's otp_data_i port. Each is the 512-bit dual-rail word {~id, id}.
`SEP_TB_OUT(logic [511:0], km_otp_sep_chiplet_id_o)
`SEP_TB_OUT(logic [511:0], km_otp_sep_sip_id_o)
`SEP_TB_OUT(logic [511:0], km_otp_sep_sys_id_o)
// SEP scratch-cold CSR array (8 words x 32b), surfaced as a top-level probe so
// the dual-CPU eFuse-mux coexistence test can read the EL2 firmware's measured
// summary (host loop count + KM-contention error counters) with no AXI master
// -- the EL2 owns the LSU bus under +cpu_boot. The cold block survives the KM
// warm reset.
`SEP_TB_OUT(logic [255:0], scratch_cold_probe_o)
// Read-only XMRs observe the loaded manifest header and three decrypted AES
// payload blocks. The CPU owns the SRAM frontdoor during firmware boot, so
// the testbench has no independent read path. The memory arrays sit outside
// the AXI ready/valid combinational cones.
`SEP_TB_OUT(logic [63:0], sram_word0_probe_o)
`SEP_TB_OUT(logic [383:0], sram_payload_probe_o)
// The ML-KEM seed Z words inside the Adams Bridge engine (the scratch copy the
// ML-KEM KEYGEN reads). Software cannot read Z back, and after a KV seed read
// the decapsulation key reads as zero, so this read-only XMR is the only view of
// the Z a KV read delivered. Word i occupies bits [32*i +: 32]. Zero in a build
// without Adams Bridge. Owners: sep_km_sideload_share_walk_test,
// sep_km_abr_mlkem_sideload_test.
`SEP_TB_OUT(logic [255:0], abr_mlkem_seed_z_probe_o)
// Adams Bridge zeroize timing. Bit 0 is the engine's zeroize request (either
// ZEROIZE field, or a debug-unlock or scan-mode switch); bit 1 is abr_ready, the
// value STATUS.READY reports. Zero in a build without
// Adams Bridge. Owner: sep_abr_zeroize_latency_test.
`SEP_TB_OUT(logic [1:0], abr_zeroize_ready_probe_o)
// Adams Bridge ML-DSA VERIFY inputs that software cannot read back
// (MLDSA_EXTERNAL_MU, MLDSA_CTX_CONFIG and MLDSA_CTX are sw = w): the stored
// external mu (word i at bits [32*i +: 32]), the context size in bytes, and the
// context words (word i at bits [32*i +: 32]). Read-only XMRs of the register
// storage the engine reads. Zero in a build without Adams Bridge. Owner:
// sep_abr_mldsa_hint_reject_kat_test.
`SEP_TB_OUT(logic [511:0], abr_mldsa_mu_probe_o)
`SEP_TB_OUT(logic [7:0], abr_mldsa_ctx_size_probe_o)
`SEP_TB_OUT(logic [2047:0], abr_mldsa_ctx_probe_o)
// Adams Bridge AHB-lite counters on the wrapper bus into abr_top, reset with
// the bench reset: abr_ahb_xfer_count_o the accepted address phases (HTRANS
// bit 1 with HREADYOUT high), abr_ahb_wait_count_o the clocks with HREADYOUT
// low, abr_ahb_err_count_o the clocks with HRESP not 0 (high, X or Z). Zero in
// a build without Adams Bridge. Observation-only. User: sep_abr_access_size_test.
`SEP_TB_OUT(logic [31:0], abr_ahb_xfer_count_o)
`SEP_TB_OUT(logic [31:0], abr_ahb_wait_count_o)
`SEP_TB_OUT(logic [31:0], abr_ahb_err_count_o)
// AES masking parameters of the OpenTitan AES core: bit 0 SecMasking, bit 1
// SecAllowForcingMasks. VCS only; the Verilator build ties it to 0.
// Observation-only. User: sep_crypto_shadow_update_err_rand_test.
`SEP_TB_OUT(logic [1:0], aes_sec_params_o)
// CSRNG gate inputs at the DRBG instance: the OTP enable of the software
// application read (MuBi8) and the lifecycle hardware-debug enable (lc_tx_t).
// Observation-only. Users: sep_drbg_cmd_sequence_rand_test; the hardware-debug enable also
// sep_lcc_demote_feat_ctrl_matrix_test and sep_sec_dis_override_test.
`SEP_TB_OUT(logic [7:0], csrng_sw_app_read_en_o)
`SEP_TB_OUT(logic [3:0], csrng_lc_hw_debug_en_o)
// Count of SEP->SMC accesses that landed outside every register window the
// generated SMC map declares. Non-zero means the ROM used an offset this
// design does not implement -- see the SMC address decode check in tb_top.
// Any test may assert this is 0; the SMC responder is a flat memory that
// answers every address, so nothing else catches it. The words the ROM
// publishes into that memory (SMC scratch[10], DFX_CTRL_STATUS_SMU) are read
// through the responder's backdoor, not through a probe port.
`SEP_TB_OUT(logic [31:0], smc_addr_violations_o)
`SEP_TB_OUT(logic [31:0], km_rom_req_count_o)
`SEP_TB_OUT(logic [31:0], km_rom_req_x_count_o)
`SEP_TB_OUT(logic [31:0], km_sram_req_count_o)
`SEP_TB_OUT(logic [31:0], km_sram_write_count_o)
`SEP_TB_OUT(logic [31:0], km_cpu_fetch_count_o)
`SEP_TB_OUT(logic [31:0], km_kmcsr_irq_entry_count_o)
// KM CPU ready-mux counters, reset with the bench reset. Per source (ROM, SRAM,
// AXI adapter): *_ready_on_target_count_o counts the clocks with the source
// ready high while the KM CPU request is valid for that source,
// *_ready_off_target_count_o the clocks with the source ready high while it
// is not. Observation-only. User: sep_km_mailbox_km_side_rand_test.
`SEP_TB_OUT(logic [31:0], km_rom_ready_on_target_count_o)
`SEP_TB_OUT(logic [31:0], km_sram_ready_on_target_count_o)
`SEP_TB_OUT(logic [31:0], km_axi_ready_on_target_count_o)
`SEP_TB_OUT(logic [31:0], km_rom_ready_off_target_count_o)
`SEP_TB_OUT(logic [31:0], km_sram_ready_off_target_count_o)
`SEP_TB_OUT(logic [31:0], km_axi_ready_off_target_count_o)
// KM CPU AXI-adapter write capture, reset with the bench reset: the address,
// strobes and AXI W data of the last adapter write handshake (valid, ready and
// a non-zero strobe in one clock), and the count of those handshakes whose
// strobes are not 4'hf. Observation-only. Users: docs/SEP_TB_ARCH.adoc.
`SEP_TB_OUT(logic [31:0], km_axi_wr_addr_o)
`SEP_TB_OUT(logic [3:0], km_axi_wr_strb_o)
`SEP_TB_OUT(logic [31:0], km_axi_wr_data_o)
`SEP_TB_OUT(logic [31:0], km_axi_subword_wr_count_o)
`SEP_TB_OUT(logic [31:0], km_sram_word0_o)
// KM SRAM words 0..97 from the real macro array, word i at [32*i +: 32]. Sized
// for km_rom_otp_id.S, which writes its results to those words.
`SEP_TB_OUT(logic [98*32-1:0], km_sram_probe_o)
// KM SRAM read counters at the wrapper port; see the monitor in tb_top.
// Observation-only.
`SEP_TB_OUT(logic [31:0], km_sram_rd_accept_count_o)
`SEP_TB_OUT(logic [31:0], km_sram_rd_b2b_diff_count_o)
`SEP_TB_OUT(logic [31:0], km_sram_scr_rd_count_o)
// KM SRAM writes accepted while the KM scrambler is enabled, at the wrapper
// port: count, and the physical word address and data of the first four, with
// the macro array word at each of those addresses. Observation-only.
`SEP_TB_OUT(logic [31:0], km_sram_scr_wr_count_o)
`SEP_TB_OUT(logic [4*13-1:0], km_sram_scr_wr_addr_o)
`SEP_TB_OUT(logic [4*32-1:0], km_sram_scr_wr_data_o)
`SEP_TB_OUT(logic [4*32-1:0], km_sram_scr_wr_cell_o)
// SEP-side KM mailbox regblock address-decode write refusals: count and the
// block offset of the last one. Observation-only.
`SEP_TB_OUT(logic [31:0], km_mbox_sep_wr_err_count_o)
`SEP_TB_OUT(logic [4:0], km_mbox_sep_wr_err_addr_o)
// Key Manager observation taps (docs/SEP_TB_ARCH.adoc, observation probes),
// read-only. KM-VALID: KEY_CTRL.key_valid of the eight engine key banks in
// DEST_VALID bit order (0 HMAC, 1 KMAC, 2 AES, 3 OTBN, 4 MLDSA_SEED, 5
// MLKEM_SEED_D, 6 MLKEM_SEED_Z, 7 MLKEM_MSG), and the ABR shared key:
// KEY_CTRL.key_valid, KEY[0..7] (word i at [32*i +: 32]),
// IRQ_STATUS.key_valid and IRQ_ENABLE.key_valid_en. The ABR bits read 0 in
// the build without Adams Bridge.
`SEP_TB_OUT(logic [7:0], km_engine_key_valid_o)
// The Key Manager error outputs of the DUT (frontdoor, sep_wrapper
// sep_ras_o.km_uncorrectable and sep_ras_o.km_correctable).
// Monitor only; PIC vector bits 30 and 31 carry the same faults.
`SEP_TB_OUT(logic, km_unrecoverable_err_o)
`SEP_TB_OUT(logic, km_recoverable_err_o)
// The whole sep_ras_o struct of the DUT (frontdoor), monitor only. Bit
// positions follow sep_pkg::sep_ras_t declaration order, first field at the
// MSB; cocotb/env/sep_ras_map.py names them.
`SEP_TB_OUT(logic [$bits(sep_pkg::sep_ras_t)-1:0], sep_ras_probe_o)
`SEP_TB_OUT(logic, km_abr_sk_valid_o)
`SEP_TB_OUT(logic [255:0], km_abr_sk_key_o)
`SEP_TB_OUT(logic, km_abr_sk_irq_status_o)
`SEP_TB_OUT(logic, km_abr_sk_irq_enable_o)
// KM-SHARE: one bit for each stored key-share word of the eight engine key
// banks, the reduction OR of the word (1 = not zero, X = unknown). Banks in
// DEST_VALID bit order from bit 0, in each bank share 0 then share 1, word 0
// first: HMAC [0+:16], KMAC [16+:16], AES [32+:16], OTBN [48+:24],
// MLDSA_SEED [72+:16], MLKEM_SEED_D [88+:16], MLKEM_SEED_Z [104+:16],
// MLKEM_MSG [120+:16]. The ABR bits read 0 in the build without Adams Bridge.
`SEP_TB_OUT(logic [135:0], km_share_nonzero_o)
// KM-KPV: CTRL[s] at [4*s +: 4] in register bit order {seal, erase, lock_use,
// lock_write}, and the stored KPV words in stored (physical) order,
// word i at [32*i +: 32]. The stored words have no reset.
`SEP_TB_OUT(logic [4*key_manager_addrmap_pkg::KEY_MANAGER_KPV_CTRL_NUM-1:0], km_kpv_ctrl_o)
`SEP_TB_OUT(logic [8*key_manager_addrmap_pkg::KEY_MANAGER_KPV_KEY_ENTRY_TOTAL_SIZE-1:0],
            km_kpv_words_o)
// KM-CSR, every clock: IRQ_STATUS, IRQ_ENABLE, the interrupt aggregate (OR
// of status AND enable), RECOVERABLE_ERR, BOOT_STATUS.COLD_BOOT_DONE,
// SRAM_EXEC_MODE, OTP_READ_LOCK, OTP_READ_LOCK_COLD, OTP_CHANGE_STATUS (field
// bit order of km_csr.adoc), the SCRAMBLER_KEY register value, the count of
// KM writes to SCRAMBLER_KEY since the bench reset, and SCRAMBLER_CTRL
// {lock, enable}.
`SEP_TB_OUT(logic [KM_CSR_IRQ_STATUS_REG_RSVD_SHIFT-1:0], km_csr_irq_status_o)
`SEP_TB_OUT(logic [KM_CSR_IRQ_ENABLE_REG_RSVD_SHIFT-1:0], km_csr_irq_enable_o)
`SEP_TB_OUT(logic, km_csr_irq_o)
`SEP_TB_OUT(logic, km_csr_recov_err_o)
`SEP_TB_OUT(logic, km_csr_cold_boot_done_o)
`SEP_TB_OUT(logic, km_csr_sram_exec_mode_o)
`SEP_TB_OUT(logic [KM_CSR_OTP_READ_LOCK_REG_RSVD_SHIFT-1:0], km_csr_otp_read_lock_o)
`SEP_TB_OUT(logic [KM_CSR_OTP_READ_LOCK_COLD_REG_RSVD_SHIFT-1:0], km_csr_otp_read_lock_cold_o)
`SEP_TB_OUT(logic [KM_CSR_OTP_CHANGE_STATUS_REG_RSVD_SHIFT-1:0], km_csr_otp_change_status_o)
`SEP_TB_OUT(logic [31:0], km_csr_scrambler_key_o)
`SEP_TB_OUT(logic [31:0], km_csr_scrambler_key_wr_count_o)
`SEP_TB_OUT(logic [1:0], km_csr_scrambler_ctrl_o)
// KM-SRAM: the KM SRAM array word at km_sram_peek_addr_i in stored form,
// {parity[3:0], data[31:0]}.
`SEP_TB_OUT(logic [35:0], km_sram_peek_o)
// KM-BUS (eFuse part): the KM eFuse master efuse_req_o after the address
// remap: AR and AW valid, ready and address.
`SEP_TB_OUT(logic, km_efuse_ar_valid_o)
`SEP_TB_OUT(logic, km_efuse_ar_ready_o)
`SEP_TB_OUT(logic [31:0], km_efuse_ar_addr_o)
`SEP_TB_OUT(logic, km_efuse_aw_valid_o)
`SEP_TB_OUT(logic, km_efuse_aw_ready_o)
`SEP_TB_OUT(logic [31:0], km_efuse_aw_addr_o)
// KM-BUS (key-path part): the requests on the five KM key-path ports of the
// crypto interconnect, ahead of the isolation stages: AR and AW valid, ready
// and address. Index i (address at [32*i +: 32]) is bench isolate stage 8 + i:
// 0 OTBN, 1 AES, 2 HMAC, 3 KMAC, 4 ABR. W valid, ready, data ([32*i +: 32])
// and strobe ([4*i +: 4]).
`SEP_TB_OUT(logic [4:0], km_key_ar_valid_o)
`SEP_TB_OUT(logic [4:0], km_key_ar_ready_o)
`SEP_TB_OUT(logic [5*32-1:0], km_key_ar_addr_o)
`SEP_TB_OUT(logic [4:0], km_key_aw_valid_o)
`SEP_TB_OUT(logic [4:0], km_key_aw_ready_o)
`SEP_TB_OUT(logic [5*32-1:0], km_key_aw_addr_o)
`SEP_TB_OUT(logic [4:0], km_key_w_valid_o)
`SEP_TB_OUT(logic [4:0], km_key_w_ready_o)
`SEP_TB_OUT(logic [5*32-1:0], km_key_w_data_o)
`SEP_TB_OUT(logic [5*4-1:0], km_key_w_strb_o)
// KM-OUTFIFO: fill level of the outbound FIFO of the KM mailbox, every clock.
`SEP_TB_OUT(logic [8:0], km_outfifo_depth_o)
// KM-INFIFO: head word of the inbound FIFO of the KM mailbox, {separator, data}.
`SEP_TB_OUT(logic [32:0], km_infifo_head_o)
// KM-KEYREG: AXI-Lite CPU-interface terms of the five key CSR blocks, every clock.
// Bit i of each vector is one block: 0 OTBN, 1 AES, 2 HMAC, 3 KMAC, 4 Adams Bridge
// (the order of the km_* isolate stages). Port handshakes (s_axil_*), the request
// buffers (axil_arvalid, axil_awvalid, axil_wvalid), the last-request direction,
// the dispatch terms and the response-acknowledge term. Monitor-only.
`SEP_TB_OUT(logic [4:0], km_keyreg_arvalid_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_arready_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_awvalid_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_awready_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_wvalid_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_wready_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_rvalid_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_rready_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_bvalid_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_bready_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_arbuf_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_awbuf_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_wbuf_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_prev_rd_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_ar_accept_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_aw_accept_o)
`SEP_TB_OUT(logic [4:0], km_keyreg_resp_acked_o)
// KM-KEYREG: axil_n_in_flight of each block, 2 bits per block in the same order.
`SEP_TB_OUT(logic [9:0], km_keyreg_inflight_o)
// KM-KEYREG: 1 for each block that is built (bit 4 is 0 without SEP_ABR_EN).
`SEP_TB_OUT(logic [4:0], km_keyreg_live_o)
// KM-FETCH: the native memory request of the KM CPU wrapper (u_cpu), every
// clock. A transfer completes on a clock with valid and ready high; instr marks
// an instruction fetch; wstrb is 0 for a read.
`SEP_TB_OUT(logic, km_mem_valid_o)
`SEP_TB_OUT(logic, km_mem_ready_o)
`SEP_TB_OUT(logic, km_mem_instr_o)
`SEP_TB_OUT(logic [31:0], km_mem_addr_o)
`SEP_TB_OUT(logic [3:0], km_mem_wstrb_o)
// KM-WMAP: per SRAM write-lock region r at [9*r +: 9], the count of distinct
// logical words written with we at 1 on the sep output km_sram_mem_req_o since
// the bench reset or the last clock with km_sram_wmap_clr_i at 1 (bench state
// only; default 0).
`SEP_TB_IN(logic, km_sram_wmap_clr_i)
`SEP_TB_OUT(logic [$countones(KM_CSR_SRAM_LOCK_REG_LOCK_BITS_MASK)*9-1:0], km_sram_wmap_region_o)
// KM-WMAP-JUMP: the KM-WMAP counts captured in the clock of the first
// completed KM CPU instruction fetch at 0x8000 since the bench reset or the
// last clear, km_sram_write_count_o in the same clock, and the flag that the
// capture took place.
`SEP_TB_OUT(logic [$countones(KM_CSR_SRAM_LOCK_REG_LOCK_BITS_MASK)*9-1:0], km_sram_wmap_jump_o)
`SEP_TB_OUT(logic [31:0], km_sram_wmap_jump_wr_o)
`SEP_TB_OUT(logic, km_sram_wmap_jump_seen_o)
// KM-AXIV: the KM CPU AXI4-Lite master valids {ar_valid, aw_valid, w_valid},
// the readies of the same channels {ar_ready, aw_ready, w_ready} and the KM
// CPU warm reset rst_warm_sync_n. Slave side, bit i = KM crossbar master port
// i (km_axi_lite_xbar AddrMap index, 10 ports): the AR, AW and W handshakes, the
// R and B valids and the R and B handshakes.
`SEP_TB_OUT(logic [2:0], km_cpu_axi_valid_o)
`SEP_TB_OUT(logic [2:0], km_cpu_axi_ready_o)
`SEP_TB_OUT(logic, km_cpu_rst_n_o)
`SEP_TB_OUT(logic [9:0], km_cpu_axi_port_ar_hs_o)
`SEP_TB_OUT(logic [9:0], km_cpu_axi_port_aw_hs_o)
`SEP_TB_OUT(logic [9:0], km_cpu_axi_port_w_hs_o)
`SEP_TB_OUT(logic [9:0], km_cpu_axi_port_r_valid_o)
`SEP_TB_OUT(logic [9:0], km_cpu_axi_port_b_valid_o)
`SEP_TB_OUT(logic [9:0], km_cpu_axi_port_r_hs_o)
`SEP_TB_OUT(logic [9:0], km_cpu_axi_port_b_hs_o)
// HK-OTP and HK-STRM state: the OTP input is held by the inject; the KM OTP
// input equals the live OTP word; the withdrawal pulse has been driven since
// the arm, and the sink TREADY in the pulse clock; the sampler sink TVALID
// after the inject.
`SEP_TB_OUT(logic, km_otp_flip_active_o)
`SEP_TB_OUT(logic, km_otp_input_live_o)
`SEP_TB_OUT(logic, km_strm_wd_fired_o)
`SEP_TB_OUT(logic, km_strm_wd_tready_o)
`SEP_TB_OUT(logic, km_strm_sink_tvalid_o)
// HK-STRM-PAT state: the partial beat has been driven since the arm; the
// withdrawal has been driven since the arm.
`SEP_TB_OUT(logic, km_strm_pat_beat_o)
`SEP_TB_OUT(logic, km_strm_pat_fired_o)
// HK-IRQSET, HK-CPUIRQ, HK-KPV and HK-PAR state: the IRQ_SET pulse has been
// driven since the arm; the CPU IRQ line pulse has been driven since the arm,
// and the PicoRV32 pending bits 2:1; the count of corrupted KPV reads since the
// enable rose; the parity flip has been driven since the arm, the read
// responses counted since the arm, and the byte lanes that the KM interface
// parity-checks on the flipped response.
`SEP_TB_OUT(logic, km_irqset_fired_o)
`SEP_TB_OUT(logic, km_cpuirq_fired_o)
`SEP_TB_OUT(logic [1:0], km_cpuirq_pending_o)
`SEP_TB_OUT(logic [31:0], km_kpv_flip_count_o)
`SEP_TB_OUT(logic, km_par_fired_o)
`SEP_TB_OUT(logic [7:0], km_par_resp_count_o)
`SEP_TB_OUT(logic [3:0], km_par_rstrb_o)
`SEP_TB_OUT(logic [31:0], otbn_imem_req_count_o)
`SEP_TB_OUT(logic [31:0], otbn_imem_write_count_o)
`SEP_TB_OUT(logic [31:0], otbn_dmem_req_count_o)
`SEP_TB_OUT(logic [31:0], otbn_dmem_write_count_o)
// Count of accepted OTBN TL-UL A-channel writes into the IMEM window whose
// byte mask is not 4'hf, reset with the bench reset. Observation-only. User:
// sep_fabric_row_response_matrix_test.
`SEP_TB_OUT(logic [31:0], otbn_imem_tl_partial_wr_count_o)
// ESRC -> DRBG -> CSRNG -> EDN -> KM entropy datapath probes. The driven noise
// (esrc_noise_o) is the deterministic stimulus; the rest are DUT observation
// points for the alive smoke and CHK1-CHK5 golden-vs-probe scoreboard.
// Cocotb-driven 12-lane raw noise: lets a Python noise generator feed the DUT
// and a golden the SAME deterministic sequence, so the decorrelator golden
// aligns by construction.
`SEP_TB_IN(logic [11:0], esrc_noise_ext_i)
`SEP_TB_OUT(logic [11:0], esrc_noise_o)  // driven 12-lane raw noise (golden input)
`SEP_TB_OUT(logic, esrc_noise_active_o)  // lane-0 actual DUT dcor.noise_i (force-took proof)
`SEP_TB_OUT(logic [11:0], esrc_ro_enable_o)  // CHK1/CHK2 per-lane generator enable (sync)
`SEP_TB_OUT(logic [95:0], esrc_decor_bytes_o)  // CHK1: 12x8 decorrelator sampled output
`SEP_TB_OUT(logic [347:0], esrc_decor_sr_o)  // CHK1 sync: 12x29 raw decorrelator ff_stage
`SEP_TB_OUT(logic, esrc_decor_valid_o)  // CHK2 chain: per-sample BIW/decor valid strobe
`SEP_TB_OUT(logic, esrc_whiten_push_o)  // CHK2 chain: SHA-whitener accepted-word strobe
`SEP_TB_OUT(logic [31:0], esrc_whiten_data_o)  // CHK2_sha: SHA-whitener input word
`SEP_TB_OUT(logic, esrc_compress_vld_o)  // CHK2: compressor output valid
`SEP_TB_OUT(logic [31:0], esrc_compress_data_o)  // CHK2: compressor output word
`SEP_TB_OUT(logic, drbg_seed_valid_o)  // seed accumulated/presented to CSRNG
`SEP_TB_OUT(logic, drbg_seed_word_ready_o)  // seed packer ready for an entropy word
`SEP_TB_OUT(logic, drbg_es_ack_o)  // CSRNG seed-handshake ack
`SEP_TB_OUT(logic [383:0], drbg_es_bits_o)  // CHK4: 384-bit hardware seed
`SEP_TB_OUT(logic, drbg_genbits_vld_o)  // CHK4: CTR_DRBG genbits valid
`SEP_TB_OUT(logic [127:0], drbg_genbits_data_o)  // CHK4: CTR_DRBG genbits block
`SEP_TB_OUT(logic, drbg_genbits_fips_o)  // CHK4: genbits fips flag
`SEP_TB_OUT(logic, drbg_gen_last_o)  // CHK4: last genbits of a Generate
// Crypto and entropy observation taps (docs/SEP_TB_ARCH.adoc, observation-probe
// list). Read-only copies of DUT nets, sampled on clk_i; no force.
// Lane i: u_generator.noise_bit, the synchronized noise-source bit that the
// noise observe FIFO samples (readback of the stuck-at inject).
`SEP_TB_OUT(logic [11:0], esrc_noise_bit_o)
// Lane i: u_generator.detune, the effective ring-oscillator detune select.
`SEP_TB_OUT(logic [11:0], esrc_detune_o)
// Input ports of the ring oscillator array (u_entropy_rosc_array): bit 25
// shared_detune_i, bit 24 shared_enable_i, bits 23:12 noise_detune_i, bits 11:0
// noise_enable_i.
`SEP_TB_OUT(logic [25:0], esrc_ring_ctrl_probe_o)
// Lane i: u_decorrelator.noise_i, the decorrelator input bit of the lane.
`SEP_TB_OUT(logic [11:0], esrc_decor_noise_o)
// entropy_source window_wrap_pulse: 1 for the clk_i cycle that ends a
// health-test window.
`SEP_TB_OUT(logic, esrc_window_wrap_o)
// Next value of the SHA256_STATUS fields: [0] BUSY, [4:1] INPUT_COUNT,
// [8:5] OUTPUT_COUNT.
`SEP_TB_OUT(logic [8:0], esrc_sha256_status_o)
// OTBN status_q, the operational state code (otbn_pkg::status_e).
`SEP_TB_OUT(logic [7:0], otbn_status_probe_o)
// Internal DRBG stream endpoint of stream i before the source mux
// (u_sep_crypto.drbg_int_axis_req[i] / drbg_int_axis_rsp[i]).
`SEP_TB_OUT(logic [2:0], drbg_int_tvalid_o)
`SEP_TB_OUT(logic [2:0], drbg_int_tready_o)
`SEP_TB_OUT(logic [95:0], drbg_int_tdata_o)  // word i at [32*i +: 32]
`SEP_TB_OUT(logic [2:0], drbg_int_tuser_o)
// External TRNG stream i as the sep port sees it (ext_trng_axis_req_i[i]) and
// its response (ext_trng_axis_rsp_o[i].tready). A beat transfers on a clk_i
// rising edge with tvalid and tready both high.
`SEP_TB_OUT(logic [2:0], ext_trng_tvalid_o)
`SEP_TB_OUT(logic [95:0], ext_trng_tdata_o)  // word i at [32*i +: 32]
`SEP_TB_OUT(logic [11:0], ext_trng_tstrb_o)  // strobe i at [4*i +: 4]
`SEP_TB_OUT(logic [2:0], ext_trng_tready_o)
// EDN command request to CSRNG, the hardware application port that EDN drives
// (u_drbg edn_csrng_req / edn_csrng_rsp): valid, ready and the command word. A
// command transfers on a clk_i rising edge with valid and ready both high; bits
// [2:0] of the word are the acmd. Read-only; no force.
`SEP_TB_OUT(logic, edn_csrng_cmd_valid_o)
`SEP_TB_OUT(logic, edn_csrng_cmd_ready_o)
`SEP_TB_OUT(logic [31:0], edn_csrng_cmd_bus_o)
// Genbits block that CSRNG returns to EDN on the same port (u_drbg edn_csrng_rsp,
// ready in edn_csrng_req): a block transfers on a clk_i rising edge with valid and
// ready both high. Read-only; no force.
`SEP_TB_OUT(logic, edn_csrng_genbits_valid_o)
`SEP_TB_OUT(logic, edn_csrng_genbits_ready_o)
`SEP_TB_OUT(logic [127:0], edn_csrng_genbits_bus_o)
// Write strobe of the endpoint FIFO of internal DRBG stream i: the EDN endpoint
// acknowledge into drbg_edn_axis_adapter (u_drbg edn_axis_endpoint_rsp[i].edn_ack)
// that pushes one word. Read-only; no force.
`SEP_TB_OUT(logic [2:0], drbg_adapter_push_o)
// Level of the two EDN command FIFOs (u_edn.u_edn_core): [3:0] the RESEED_CMD
// FIFO (sfifo_rescmd_depth), [7:4] the GENERATE_CMD FIFO (sfifo_gencmd_depth).
// Read-only; no force.
`SEP_TB_OUT(logic [7:0], edn_cmd_fifo_depth_o)
// Sample clock of ESRC lane 0 after the source mux and the ripple divider
// (u_generator_complex.u_sampler_clocks.sample_clk_o[0]). Read-only; no force.
`SEP_TB_OUT(logic, esrc_sample_clk_lane0_o)
// ESRC FIFO downsample count (downsample_count), the decorrelator stream strobe
// after the boot gate (entropy_stream_valid_gated) and the divider count of
// lane 0 (gen_ecmplx[0].u_generator.u_decorrelator.clk_divider). Read-only; no
// force.
`SEP_TB_OUT(logic [9:0], esrc_downsample_count_o)
`SEP_TB_OUT(logic, esrc_stream_valid_gated_o)
`SEP_TB_OUT(logic [19:0], esrc_decor_div_lane0_o)

// drbg_axil64_lane_adapter channel-arbitration probes, one 6-bit vector per
// lane, at the adapter's own AXI-Lite-64 port. The crossbar and
// axi_to_axi_lite sit between the TB master and this port, so a same-cycle
// AW/W/AR presentation at s_axi/m_axi is not evidence of a same-cycle
// presentation HERE, which is where the arbitration decision is made. Bit
// order: {ar_ready, w_ready, aw_ready, ar_valid, w_valid, aw_valid}.
// All three ready bits low while their valid bits are held is the stall
// signature: the adapter has accepted nothing and no channel can retire.
`SEP_TB_OUT(logic [5:0], drbg_csrng_axil_chan_o)  // CSRNG lane adapter port
`SEP_TB_OUT(logic [5:0], drbg_edn_axil_chan_o)  // EDN lane adapter port
// {ar_valid, aw_valid | w_valid} on each DUT lane adapter's AXI-Lite-32 side:
// the adapter presents a request to its TL-UL bridge.
`SEP_TB_OUT(logic [1:0], drbg_csrng_fwd_o)
`SEP_TB_OUT(logic [1:0], drbg_edn_fwd_o)

// Port-level arbitration vehicle for drbg_axil64_lane_adapter.
//
// The crossbar between a SEP master and the DUT's own lane adapters delivers
// W one cycle after AW and re-serializes to that order whatever the master
// presents (CHK-CONCURRENT-CAL logs the two gaps), so a same-cycle AW/W/AR
// presentation and a W-before-AW presentation cannot be produced at the DUT
// adapter port from the fabric side. This is a SECOND, TB-OWNED instance of
// the same module with its own reset, driven straight from cocotb, so every
// legal channel ordering is presentable and a wedged cell can be cleared
// without resetting the DUT.
//
// It proves the MODULE's arbitration contract, not the SEP integration. The
// fabric-driven leaves keep that half: `drbg_{csrng,edn}_axil_chan_o` above
// observe the real DUT adapters.
`SEP_TB_IN(logic, tbadp_rst_ni_i)  // vehicle reset, independent of rst_ni
`SEP_TB_IN(logic, tbadp_aw_valid_i)
`SEP_TB_IN(logic [31:0], tbadp_aw_addr_i)
`SEP_TB_IN(logic, tbadp_w_valid_i)
`SEP_TB_IN(logic [63:0], tbadp_w_data_i)
`SEP_TB_IN(logic [7:0], tbadp_w_strb_i)
`SEP_TB_IN(logic, tbadp_b_ready_i)
`SEP_TB_IN(logic, tbadp_ar_valid_i)
`SEP_TB_IN(logic [31:0], tbadp_ar_addr_i)
`SEP_TB_IN(logic, tbadp_r_ready_i)
// {ar_ready, w_ready, aw_ready, ar_valid, w_valid, aw_valid} at the vehicle
// port, the same bit order as the DUT-side probes.
`SEP_TB_OUT(logic [5:0], tbadp_chan_o)
`SEP_TB_OUT(logic, tbadp_b_valid_o)
`SEP_TB_OUT(logic, tbadp_r_valid_o)
`SEP_TB_OUT(logic [63:0], tbadp_r_data_o)
`SEP_TB_OUT(logic [1:0], tbadp_b_resp_o)  // BRESP: OKAY vs the unsupported-access SLVERR
`SEP_TB_OUT(logic [1:0], tbadp_r_resp_o)  // RRESP: same, for the read leg
// {ar_valid, aw_valid | w_valid} on the vehicle's AXI-Lite-32 side: the
// adapter presents a downstream request. An unsupported access must leave both
// bits low, because the adapter answers it itself and forwards nothing.
`SEP_TB_OUT(logic [1:0], tbadp_fwd_o)
// AxPROT of the vehicle's 64-bit AW and AR requests. A bit other than 1 reads
// 0, so an undriven pin presents AxPROT 0.
`SEP_TB_IN(logic [2:0], tbadp_aw_prot_i)
`SEP_TB_IN(logic [2:0], tbadp_ar_prot_i)
// Control of the AXI-Lite-32 responder behind the vehicle. A bit other than 1
// reads 0, which is the always-ready responder answering OKAY with read data
// 0xA5A5_1234. Bit 0, 1 and 2 of tbadp32_ready_stall_i hold AW READY, W READY
// and AR READY low while the bit is high. tbadp32_bresp_i and tbadp32_rresp_i
// are the BRESP and RRESP the responder answers (EXOKAY is not a legal code
// here). tbadp32_rdata_en_i=1 returns tbadp32_rdata_i as the read data.
`SEP_TB_IN(logic [2:0], tbadp32_ready_stall_i)
`SEP_TB_IN(logic [1:0], tbadp32_bresp_i)
`SEP_TB_IN(logic [1:0], tbadp32_rresp_i)
`SEP_TB_IN(logic, tbadp32_rdata_en_i)
`SEP_TB_IN(logic [31:0], tbadp32_rdata_i)
// {ar.prot, aw.prot} of the vehicle's forwarded AXI-Lite-32 request.
`SEP_TB_OUT(logic [5:0], tbadp_fwd_prot_o)
`SEP_TB_OUT(logic, km_entropy_tvalid_o)  // CHK5: post-mux EDN->KM tvalid (entropy_muxed_req[0])
`SEP_TB_OUT(logic [31:0], km_entropy_tdata_o)  // CHK5: post-mux EDN->KM tdata word
`SEP_TB_OUT(logic, km_entropy_tready_o)  // CHK5: KM tready (entropy_muxed_rsp[0]) -> real handshake
`SEP_TB_OUT(
    logic, km_entropy_tuser_o)  // post-mux EDN->KM tuser (entropy_muxed_req[0].tuser, the FIPS bit)
// CHK5 crypto EDN sinks: the SEP EDN's crypto leg (entropy_muxed_req[1]) fans
// out through drbg_axis_edn_adapter to native EDN clients crypto_edn[0]=AES,
// [1]=KMAC, [2]=OTBN-RND, [3]=OTBN-URND. A delivered word to sink i is the cycle
// crypto_edn_req[i].edn_req && crypto_edn_rsp[i].edn_ack. Packed per-client so a
// multi-sink CHK5 can score each endpoint off these vectors.
`SEP_TB_OUT(logic [3:0], crypto_edn_req_o)  // bit i = crypto_edn_req[i].edn_req
`SEP_TB_OUT(logic [3:0], crypto_edn_ack_o)  // bit i = crypto_edn_rsp[i].edn_ack
`SEP_TB_OUT(logic [127:0], crypto_edn_bus_o)  // word i = crypto_edn_rsp[i].edn_bus ([32*i +: 32])
`SEP_TB_OUT(logic [3:0], crypto_edn_fips_o)  // bit i = crypto_edn_rsp[i].edn_fips
// Round-robin arbiter of the crypto EDN adapter (u_axis_edn_crypto_s3c_scan
// .u_arbiter): bit i is the request / grant of client i (0 AES, 1 KMAC,
// 2 OTBN-RND, 3 OTBN-URND). A grant is high only in the clock the arbiter
// output is accepted.
`SEP_TB_OUT(logic [sep_crypto_pkg::SepCryptoAxisEdnClientCount-1:0], edn_crypto_arb_req_o)
`SEP_TB_OUT(logic [sep_crypto_pkg::SepCryptoAxisEdnClientCount-1:0], edn_crypto_arb_gnt_o)
// EDN adapter ack state machines (gen_ep[i].u_edn_ack_sm.state_q), 9 bits per
// endpoint: [9*i +: 9] endpoint i of the crypto adapter (u_axis_edn_crypto_s3c_scan,
// i 0 to 3), [44:36] endpoint 0 of the pool adapter (u_axis_edn_pool_s3c_scan);
// and err_o of the two adapters, [0] crypto, [1] pool. Readback of the
// +sep_edn_ack_sm_inject hook in tb_top.sv. Read-only.
`SEP_TB_OUT(logic [44:0], edn_ack_sm_state_o)
`SEP_TB_OUT(logic [1:0], edn_adapter_err_o)
// Client side of the EDN synchronizer (prim_sync_reqack_data, data from DST to
// SRC) inside each native crypto client, same client index as crypto_edn_*_o.
// The client takes data_o on the clock with src_req_i && src_ack_o.
// Read-only XMR, no force.
`SEP_TB_OUT(logic [3:0], crypto_edn_sync_req_o)  // bit i = src_req_i of client i
`SEP_TB_OUT(logic [3:0], crypto_edn_sync_ack_o)  // bit i = src_ack_o of client i
`SEP_TB_OUT(logic [127:0], crypto_edn_sync_data_o)  // word i = data_o[31:0] (edn_bus)
// CHK5 per-sink ROUTING golden tap (AXIS1): the crypto-leg EDN word stream
// POST the KM/crypto mux but PRE the drbg_axis_edn_adapter fan-out
// (sep_crypto.entropy_muxed_req[1]). This is the authoritative ordered word
// sequence the adapter hands to the crypto endpoints; with a single active
// crypto sink the adapter is in-order so AES's post-adapter beats equal this
// stream 1:1, and each word is also chained to the CHK4 genbits golden.
// Read-only XMR, no force.
`SEP_TB_OUT(logic, axis1_tvalid_o)  // entropy_muxed_req[1].tvalid
`SEP_TB_OUT(logic, axis1_tready_o)  // entropy_muxed_rsp[1].tready
`SEP_TB_OUT(logic [31:0], axis1_tdata_o)  // entropy_muxed_req[1].tdata (32b word)
// CHK5 entropy-pool sink (EDN endpoint [2]): AXIS2 is the pre-adapter mux-leg
// stream (entropy_muxed_req[2]); pool_edn_* is the post-adapter native EDN
// handshake into sep_entropy_fifo (one client, so AXIS2==pool beats in order).
// Observation-only XMR, no force. No frontdoor equivalent of the 32-bit EDN
// beat -- the 0x1095 aperture is a packed 64-bit FIFO drain.
`SEP_TB_OUT(logic, axis2_tvalid_o)  // entropy_muxed_req[2].tvalid
`SEP_TB_OUT(logic, axis2_tready_o)  // entropy_muxed_rsp[2].tready
`SEP_TB_OUT(logic [31:0], axis2_tdata_o)  // entropy_muxed_req[2].tdata (32b word)
`SEP_TB_OUT(logic, pool_edn_req_o)  // entropy_pool_edn_req_i.edn_req
`SEP_TB_OUT(logic, pool_edn_ack_o)  // entropy_pool_edn_rsp_o.edn_ack
`SEP_TB_OUT(logic [31:0], pool_edn_bus_o)  // entropy_pool_edn_rsp_o.edn_bus
`SEP_TB_OUT(logic, pool_edn_fips_o)  // entropy_pool_edn_rsp_o.edn_fips
// Observation-only depth of the fabric pool's 32->64 packer. Used to
// trigger a TRNG reset with exactly one pre-reset 32-bit half-word cached.
`SEP_TB_OUT(logic [1:0], entropy_pool_packer_depth_o)
// Entropy-pool AXI slave handshake: the valid and ready nets of
// u_entropy_fifo.entropy_fifo_axi_req_i/_resp_o, sampled on clk_i. Read-only.
// [0] aw_valid [1] aw_ready [2] w_valid [3] w_ready [4] b_valid [5] b_ready
// [6] ar_valid [7] ar_ready [8] r_valid [9] r_ready.
`SEP_TB_OUT(logic [9:0], entropy_pool_axi_hs_o)
// Coordinated-reset observation: shared reset plus ESRC/CSRNG/EDN isolate
// completion bits, used to prove reset cannot precede the slowest drain.
`SEP_TB_OUT(logic, trng_gated_rst_n_probe_o)
`SEP_TB_OUT(logic, trng_reset_active_probe_o)
`SEP_TB_OUT(logic [2:0], trng_axi_isolated_probe_o)
// Same observation for the HMAC accelerator domain. An accelerator reset
// depends on BOTH its host path and its Key Manager path, so both isolate
// completion bits are exposed. Each bit is named here rather than exposing the
// packed sep_crypto_isolate_t vector, so no test has to hand-derive a field
// position from the struct declaration.
`SEP_TB_OUT(logic, hmac_gated_rst_n_probe_o)
`SEP_TB_OUT(logic, hmac_host_isolated_probe_o)
`SEP_TB_OUT(logic, hmac_km_isolated_probe_o)
// Host-path isolate request, high from the software reset request until
// release. See "Crypto reset-sequencer probes" in
// hw/sys/sep/dv/docs/SEP_TB_ARCH.adoc.
`SEP_TB_OUT(logic, hmac_host_isolate_req_probe_o)
`SEP_TB_OUT(logic, kmac_gated_rst_n_probe_o)
`SEP_TB_OUT(logic, kmac_host_isolated_probe_o)
`SEP_TB_OUT(logic, kmac_km_isolated_probe_o)
`SEP_TB_OUT(logic, kmac_host_isolate_req_probe_o)
`SEP_TB_OUT(logic, abr_gated_rst_n_probe_o)
`SEP_TB_OUT(logic, abr_host_isolated_probe_o)
`SEP_TB_OUT(logic, abr_km_isolated_probe_o)
`SEP_TB_OUT(logic, abr_host_isolate_req_probe_o)
// AES and OTBN gated resets, for timing the crypto EDN endpoint cancel against
// the reset it precedes.
`SEP_TB_OUT(logic, aes_gated_rst_n_probe_o)
`SEP_TB_OUT(logic, otbn_gated_rst_n_probe_o)
// Key Manager path isolate-completion bits of the AES and OTBN domains
// (isolated_o.km_aes, isolated_o.km_otbn): a Key Manager store into that
// destination is terminated while the bit is 1.
`SEP_TB_OUT(logic, aes_km_isolated_probe_o)
`SEP_TB_OUT(logic, otbn_km_isolated_probe_o)
// Key Manager warm reset (KM-RST, ip_rst_n[0] of the VPLAN bench index): bit km
// of sep_crypto_gated_rst_no.
`SEP_TB_OUT(logic, km_gated_rst_n_probe_o)
// The 14-bit isolate request and isolate-complete vectors at the crypto AXI
// interconnect (sep.sv sep_crypto_isolate_req and sep_crypto_isolated). Bit x
// is VPLAN bench isolate stage x: 0 host_otbn, 1 host_aes, 2 host_hmac,
// 3 host_kmac, 4 host_abr, 5 trng_entropy_source, 6 trng_csrng, 7 trng_edn,
// 8 km_otbn, 9 km_aes, 10 km_hmac, 11 km_kmac, 12 km_abr, 13 km_efuse. tb_top
// assigns each bit from the isolate struct field of that name.
`SEP_TB_OUT(logic [13:0], crypto_isolate_req_probe_o)
`SEP_TB_OUT(logic [13:0], crypto_isolated_probe_o)
// Slave side of the 14 isolate stages of the crypto AXI interconnect, one bit per
// stage in the same order as crypto_isolated_probe_o: the AW, AR, B and R handshakes
// (valid and ready on the same clock) and the B and R response codes (two bits per
// stage, stage i at [2i+1:2i]). Read-only taps of the isolate units' slv_req_i and
// slv_resp_o ports. iso_slv_ar_valid_probe_o and iso_slv_aw_valid_probe_o are the AR
// and AW valid alone, so a read or write can be seen pending at a stage before its
// handshake.
`SEP_TB_OUT(logic [13:0], iso_slv_aw_hs_probe_o)
`SEP_TB_OUT(logic [13:0], iso_slv_ar_hs_probe_o)
`SEP_TB_OUT(logic [13:0], iso_slv_ar_valid_probe_o)
`SEP_TB_OUT(logic [13:0], iso_slv_aw_valid_probe_o)
`SEP_TB_OUT(logic [13:0], iso_slv_b_hs_probe_o)
`SEP_TB_OUT(logic [13:0], iso_slv_r_hs_probe_o)
`SEP_TB_OUT(logic [27:0], iso_slv_bresp_probe_o)
`SEP_TB_OUT(logic [27:0], iso_slv_rresp_probe_o)
// AXI IDs at the slave side of the host_abr isolate stage (stage 4), the one full
// AXI4 stage: AW, AR, B and R ID in that order. The stage may return responses of
// different IDs out of request order, so a response is matched to its request by ID.
`SEP_TB_OUT(logic [23:0], iso_abr_host_id_probe_o)
// Watchdog timer-domain reset (u_sep_wdt_wrap.rst_wdt_aon_clk_n, rst_aon_ni of the AON
// timer).
`SEP_TB_OUT(logic, aon_rst_n_probe_o)
// Watchdog reset at the output of the reset controller scan bypass
// (sep_wdt_reset_n, u_sep_reset_ctrl.sep_wdt_reset_no): scan_rst_ni when test_en_i is
// high, else the two-flop capture of wdt_rst_ni. Read-only.
`SEP_TB_OUT(logic, sep_wdt_reset_n_probe_o)
// Watchdog alert (wdt_alert, u_sep_wdt_wrap.wdt_alert_o) and bark interrupt
// (intr_wdog_timer_bark, u_sep_wdt_wrap.intr_wdog_timer_bark_o). Read-only.
`SEP_TB_OUT(logic, wdt_alert_probe_o)
`SEP_TB_OUT(logic, wdt_bark_probe_o)
// Watchdog count register WDOG_COUNT of the AON timer
// (u_sep_wdt_wrap.u_wdt_aon_timer.u_reg.u_wdog_count.q, clocked by clk_wdt_i).
// Read-only.
`SEP_TB_OUT(logic [31:0], wdt_wdog_count_o)
// AON timer wakeup core (u_wdt_aon_timer.u_core): bit 32 wkup_intr_o, bits 31:0
// the low word of the wakeup count it compares. clk_wdt_i domain. Read-only XMR.
`SEP_TB_OUT(logic [32:0], aon_wkup_probe_o)
// sep_reset_n override select at the SEP boundary
// (u_sep.jtag_sep_reset_ctrl_i.ovrd.sep_reset_n_ovrd): the value SEP receives
// after the pin-or-TDR mux.
`SEP_TB_OUT(logic, jtag_sep_reset_n_ovrd_probe_o)
// Output of the CPU run-request synchronizer (u_sep_cpu.mpc_reset_run_req_sync).
// Tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic, mpc_run_sync_probe_o)
// Debug reset input of the VeeR EL2 wrapper (u_sep_cpu.u_el2_veer_wrapper.dbg_rst_l).
// Tied to 1 on the CPU stub build.
`SEP_TB_OUT(logic, dbg_rst_l_probe_o)
// DMI request of the core debug transport module before the core and uncore
// mux (u_sep_cpu.u_el2_veer_wrapper): bit 8 dmi_en, bit 7 dmi_wr_en, bits 6:0
// dmi_addr. Read-only. Tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic [8:0], dmi_req_probe_o)
// Core side of a dmcontrol.ndmreset: bit 6 core_rst_l and bit 5 dec_tlu_dbg_halted of
// u_el2_veer_wrapper.veer, bits 4:0 the LSU master AW VALID, AW READY, W VALID, W READY
// and B VALID at the core (u_sep_cpu.lsu_axi_req_raw / lsu_axi_resp_raw; the core holds
// B READY and R READY at 1). Bit 7 the debug-module halt request to the core
// (veer.dbg_halt_req). Bits 11:8 the LSU AR VALID, AR READY, R VALID and R LAST; bits
// 15:12 the same for the IFU master (u_sep_cpu.ifu_axi_req_raw / ifu_axi_resp_raw).
// Bits 33:16, three bits each from the low end: LSU AW ID, LSU B ID, LSU AR ID, LSU R
// ID, IFU AR ID, IFU R ID. Read-only. Bit 6 is 1 and the others 0 on the CPU stub build.
`SEP_TB_OUT(logic [33:0], cpu_ndmreset_probe_o)
// dmi_active output of sep (frontdoor DUT output).
`SEP_TB_OUT(logic, dmi_active_probe_o)
// Read source of SEP_CPU_CTRL.TIMEOUT_INTERRUPT.reserved (sw=r, hw=w, no storage):
// the hwif_in value that the register block returns on a read, on each clock.
`SEP_TB_OUT(logic, timeout_interrupt_probe_o)
// The two Key Manager reset conditioner outputs: bit 1 rst_cold_aasd_n, bit 0
// rst_warm_sync_n (u_key_manager_s3c_scan).
`SEP_TB_OUT(logic [1:0], km_cond_rst_probe_o)
// ML-KEM shared-key interrupt input of the Key Manager
// (u_key_manager_s3c_scan.abr_mlkem_sharedkey_irq_i), in every build. Read-only.
`SEP_TB_OUT(logic, km_abr_sk_irq_in_probe_o)
// The two synchronized resets of the reference counter: bit 1 the clk_ref_i
// side, bit 0 the clk_i side
// (u_sep_system_csr.u_reference_counter_counter.prstb_synced_rd/_write).
`SEP_TB_OUT(logic [1:0], refcnt_rst_n_probe_o)
// Reset of the load-settled pulse synchronizer of the reference counter, on clk_i
// (u_reference_counter_counter.u_sync_load_settled.u_dest.src_reset_n_reg_dst_clk).
`SEP_TB_OUT(logic, refcnt_settle_rst_n_probe_o)
// Output of the eFuse interface reset synchronizer
// (u_efuse_interface_controller.u_reset_n_sync.sync_rst_no), the source of
// sep_intermediate_reset_n. Read-only.
`SEP_TB_OUT(logic, efuse_rst_sync_probe_o)
// IP-interrupt aggregator: observation-only mirror of the NUM_INTERNAL_IRQS-bit
// sep_internal_interrupts vector that sep.sv assembles and feeds to the VeeR
// PIC. The IP->aggregator test injects each CSRNG/EDN INTR_TEST and watches the
// mapped bit here. Read-only XMR, no force (same class as the probes above).
`SEP_TB_OUT(logic [sep_pkg::NUM_INTERNAL_IRQS-1:0], sep_internal_interrupts_probe_o)
// Saturating count of cycles where CPU-LSU and DMA simultaneously present an
// SRAM request on the same local-crossbar address channel.
`SEP_TB_OUT(logic [31:0], dma_cpu_sram_overlap_count_o)
// Saturating count of cycles where the VeeR LSU sees a DMA DCCM write request
// and a store-buffer DCCM write request in the same clock. 0 on the CPU-stub
// build.
`SEP_TB_OUT(logic [31:0], dma_cpu_dccm_overlap_count_o)
// SPI-to-DMA transmit pacing, observation-only: the OpenTitan SPI host
// transmit-FIFO depth, the SPI trigger bit at the secure DMA input, and the
// DMA STATUS.busy flop. No CSR shows the trigger or the FIFO depth while the
// DMA moves data, so the DMA-TX test reads them here to grade the refill
// pacing (owner `sep_spi_ot_dma_tx_test`).
`SEP_TB_OUT(logic [7:0], spi_tx_qd_probe_o)
`SEP_TB_OUT(logic, spi_lsio_trigger_probe_o)
`SEP_TB_OUT(logic, dma_busy_probe_o)
// OpenTitan SPI host fatal_fault alert sender output, observation-only:
// [1] alert_p, [0] alert_n of u_spi_host.alert_tx_o[0]. The leaf reads the
// handshake here and grades its effect at PERIPH_BUS_ERR_STATUS.spi
// (owner `sep_spi_ot_host_csr_irq_rand_test`).
`SEP_TB_OUT(logic [1:0], spi_alert_tx_probe_o)
// OpenTitan SPI host register read tap, observation-only: on a clock where the
// register block takes a software read (u_spi_host.u_reg.reg_re), [0] is 1, [6:1] the register
// byte offset and [38:7] the read-mux data (an errored read returns all ones to software instead);
// 0 on every other clock. No CSR records what an earlier read returned
// (owner `sep_rom_spi_init_fail_skip_test`).
`SEP_TB_OUT(logic [38:0], spi_host_reg_rd_probe_o)
// SEP_TEST_CTRL read strobe of the CPU control register block,
// observation-only: 1 while a read at the SEP_TEST_CTRL offset is presented to
// the register (owner `sep_address_map_test`).
`SEP_TB_OUT(logic, sep_test_ctrl_rd_probe_o)
// Secure DMA master request after the DMA local-alias remap (net
// u_sep.dma_axi_req, response u_sep.dma_axi_resp), observation-only. Bit
// layout, LSB first: [0] ar_valid, [1] ar_ready, [33:2] ar.addr, [41:34]
// ar.len, [44:42] ar.size, [45] aw_valid, [46] aw_ready, [78:47] aw.addr,
// [86:79] aw.len, [89:87] aw.size, [90] w_valid, [91] w_ready, [99:92] w.strb,
// [100] w.last, [101] b_valid, [102] b_ready, [104:103] b.resp.
// cocotb/env/sep_dma_tap.py decodes it. A handshake is VALID and READY high on
// one clk_i edge. Outside every tb ready/valid cone.
`SEP_TB_OUT(logic [104:0], dma_axi_req_probe_o)
// Secure DMA master W data (net u_sep.dma_axi_req.w.data), observation-only,
// valid on a W handshake of dma_axi_req_probe_o (bits 90 and 91 high). With
// the WSTRB field of that probe it shows the byte-lane placement. Outside
// every tb ready/valid cone.
`SEP_TB_OUT(logic [sep_pkg::SEP_32_64_3_12_DATA_WIDTH-1:0], dma_axi_wdata_probe_o)
// Secure DMA master response USER, observation-only (net u_sep.dma_axi_resp):
// dma_resp_buser_o is b.user, valid on a B handshake of dma_axi_req_probe_o;
// dma_resp_ruser_o is r.user, valid on a clock with bits 0 and 1 of
// dma_resp_r_hs_o high. dma_resp_r_hs_o layout: [0] r_valid, [1] r_ready,
// [2] r.last. Outside every tb ready/valid cone.
`SEP_TB_OUT(logic [11:0], dma_resp_buser_o)
`SEP_TB_OUT(logic [11:0], dma_resp_ruser_o)
`SEP_TB_OUT(logic [2:0], dma_resp_r_hs_o)
// Secure DMA STATUS levels, observation-only: bit i is the stored value of
// STATUS bit i (0 BUSY, 1 DONE, 2 ABORTED, 3 ERROR, 4 SHA2_DIGEST_VALID,
// 5 CHUNK_DONE), read from the register flops on each clock.
`SEP_TB_OUT(logic [5:0], dma_status_probe_o)
// Secure DMA zero-fill fault inject. While a zero fill (CONTROL.OPCODE 4) runs
// with its destination in the region dma_fill_fault_sel_i names (1 ICCM,
// 2 the base of SEP SRAM), tb_top forces the engine's host-port response error,
// so the fill ends in BUS_ERROR. 0 injects nothing.
`SEP_TB_IN(logic [1:0], dma_fill_fault_sel_i)
// Rising clock edges, since reset, on which the zero-fill fault condition held.
`SEP_TB_OUT(logic [31:0], dma_fill_fault_count_o)
// Crypto alert receiver pulses, observation-only: bit i is
// u_sep_crypto.crypto_alert_pulse[i], the alert of receiver index i (HMAC [0],
// OTBN [2:1], AES [4:3], KMAC [6:5], CSRNG [8:7], EDN [10:9]).
`SEP_TB_OUT(logic [10:0], crypto_alert_pulse_probe_o)
// PIC register read data, observation-only (VeeR EL2 el2_pic_ctrl): [31:0]
// picm_rd_data, [46:32] picm_raddr_ff[14:0], [47] picm_rden_ff. The data is
// the read data of a PIC register read on a clock with bit 47 high. 4-state on
// VCS. Tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic [47:0], pic_rd_data_probe_o)
// PIC register write strobe, observation-only (VeeR EL2 el2_pic_ctrl): [14:0]
// picm_waddr_ff[14:0], [15] picm_wren_ff. A clock with bit 15 high is one PIC
// register write at that offset. Tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic [15:0], pic_wr_probe_o)
// Fault and clear pulses of the bridge-fault latches, observation-only. Bit
// order of each half: [0] aes, [1] hmac, [2] kmac, [3] otbn, [4] csrng,
// [5] edn, [6] wdt (sep_pkg::periph_bus_err_e), [7] DMA reg_path_err,
// [8] DMA host_path_err. [8:0] is the set term of each latch (a TL-UL error
// response at the register bridge; a non-OKAY AXI response or an integrity
// error at the DMA master bridge). [17:9] is the err_clr_i pulse of the same
// latch.
`SEP_TB_OUT(logic [17:0], sep_cpu_ctrl_err_pulse_probe_o)
// W handshakes at the AXI-Lite port of each fabric remap/filter slot register
// block in sep_system_csr: saturating count of all beats, saturating count of
// beats with non-zero data on a byte lane whose WSTRB bit is 0, and one sticky
// bit per slot for the second kind. Slot order: alias [15:0], AP [31:16],
// STEE [47:32], outbound filter [79:48], inbound filter [95:80].
`SEP_TB_OUT(logic [31:0], fabric_slot_w_beats_o)
`SEP_TB_OUT(logic [31:0], fabric_slot_w_fill_beats_o)
`SEP_TB_OUT(logic [95:0], fabric_slot_w_fill_seen_o)
// One sticky bit per slot, same order: set in any clock where the slot
// register block's s_axil_arready (resp. s_axil_wready) is 0. Cleared by reset.
`SEP_TB_OUT(logic [95:0], fabric_slot_ar_stall_seen_o)
`SEP_TB_OUT(logic [95:0], fabric_slot_w_stall_seen_o)
// The production SEP debug-bus output, exposed read-only for lane-packing checks.
`SEP_TB_OUT(logic [383:0], ext_debug_bus_o)
`SEP_TB_OUT(logic [15:0], efuse_debug_bus_o)
// System-CSR AXI4-Lite AR/AW, R and B handshakes after axi_to_axi_lite
// (sep_system_peripherals_xbar u_system_csr_a2l_1). Observation-only.
// fabric.adoc "convert burst to single" is this bridge. The external master
// sees AxLEN=1; Lite has no AxLEN, so the split is not a frontdoor CSR. Addr
// is the local 32 bits (scratch is in the 32-bit map). Outside the tb s_axi /
// m_axi ready/valid cones.
`SEP_TB_OUT(logic, sys_csr_axil_arvalid_o)
`SEP_TB_OUT(logic, sys_csr_axil_arready_o)
`SEP_TB_OUT(logic [31:0], sys_csr_axil_araddr_o)
`SEP_TB_OUT(logic, sys_csr_axil_awvalid_o)
`SEP_TB_OUT(logic, sys_csr_axil_awready_o)
`SEP_TB_OUT(logic [31:0], sys_csr_axil_awaddr_o)
`SEP_TB_OUT(logic, sys_csr_axil_rvalid_o)
`SEP_TB_OUT(logic, sys_csr_axil_rready_o)
`SEP_TB_OUT(logic, sys_csr_axil_bvalid_o)
`SEP_TB_OUT(logic, sys_csr_axil_bready_o)
// Warm scratch bank AXI4-Lite port valids and readies, and the bank's
// reset (arst_n of u_sep_scratch_reg_warm). Observation-only, outside the tb
// s_axi / m_axi ready/valid cones.
`SEP_TB_OUT(logic, scratch_warm_arst_n_o)
`SEP_TB_OUT(logic, scratch_warm_axil_arvalid_o)
`SEP_TB_OUT(logic, scratch_warm_axil_arready_o)
`SEP_TB_OUT(logic, scratch_warm_axil_rvalid_o)
`SEP_TB_OUT(logic, scratch_warm_axil_awvalid_o)
`SEP_TB_OUT(logic, scratch_warm_axil_awready_o)
`SEP_TB_OUT(logic, scratch_warm_axil_wvalid_o)
`SEP_TB_OUT(logic, scratch_warm_axil_wready_o)
`SEP_TB_OUT(logic, scratch_warm_axil_bvalid_o)
// SCRATCH_WARM[0] storage of the warm scratch bank. Observation-only.
`SEP_TB_OUT(logic [31:0], scratch_warm0_probe_o)
// AR/AW handshakes at the local crossbar's `ext` initiator: the requests
// sep_system_peripherals forwards into the local crossbar (SMN inbound traffic,
// and local-master traffic that the peripheral crossbar does not decode).
// Observation-only, outside the tb s_axi / m_axi ready/valid cones.
`SEP_TB_OUT(logic, xbar_ext_in_arvalid_o)
`SEP_TB_OUT(logic, xbar_ext_in_arready_o)
`SEP_TB_OUT(logic [31:0], xbar_ext_in_araddr_o)
`SEP_TB_OUT(logic, xbar_ext_in_awvalid_o)
`SEP_TB_OUT(logic, xbar_ext_in_awready_o)
`SEP_TB_OUT(logic [31:0], xbar_ext_in_awaddr_o)
// Valids and readies of the five channels at the local crossbar's
// `sep_external` target port, the slave side of the extension port cut (sep.sv
// sep_external_axi_*). Observation-only.
`SEP_TB_OUT(logic, xbar_sepext_awvalid_o)
`SEP_TB_OUT(logic, xbar_sepext_awready_o)
`SEP_TB_OUT(logic, xbar_sepext_wvalid_o)
`SEP_TB_OUT(logic, xbar_sepext_wready_o)
`SEP_TB_OUT(logic, xbar_sepext_arvalid_o)
`SEP_TB_OUT(logic, xbar_sepext_arready_o)
`SEP_TB_OUT(logic, xbar_sepext_rvalid_o)
`SEP_TB_OUT(logic, xbar_sepext_rready_o)
`SEP_TB_OUT(logic, xbar_sepext_bvalid_o)
`SEP_TB_OUT(logic, xbar_sepext_bready_o)
// Fabric observation taps (docs/SEP_TB_ARCH.adoc, observation-probe list).
// Read-only copies of DUT nets: each AXI tap carries the AW and AR VALID,
// READY and request fields, and the W beat where named. A handshake is
// VALID and READY high on one clk_i edge. Outside every tb ready/valid cone.
// PR-OUT: smn_outbound_axi_req_o (the net smn_outbound_req_w).
`SEP_TB_OUT(logic, pr_out_awvalid_o)
`SEP_TB_OUT(logic, pr_out_awready_o)
`SEP_TB_OUT(logic [55:0], pr_out_awaddr_o)
`SEP_TB_OUT(logic [7:0], pr_out_awid_o)
`SEP_TB_OUT(logic [11:0], pr_out_awuser_o)
`SEP_TB_OUT(logic [3:0], pr_out_awcache_o)
`SEP_TB_OUT(logic [2:0], pr_out_awprot_o)
`SEP_TB_OUT(logic [7:0], pr_out_awlen_o)
`SEP_TB_OUT(logic [2:0], pr_out_awsize_o)
`SEP_TB_OUT(logic [1:0], pr_out_awburst_o)
`SEP_TB_OUT(logic, pr_out_arvalid_o)
`SEP_TB_OUT(logic, pr_out_arready_o)
`SEP_TB_OUT(logic [55:0], pr_out_araddr_o)
`SEP_TB_OUT(logic [7:0], pr_out_arid_o)
`SEP_TB_OUT(logic [11:0], pr_out_aruser_o)
`SEP_TB_OUT(logic [3:0], pr_out_arcache_o)
`SEP_TB_OUT(logic [2:0], pr_out_arprot_o)
`SEP_TB_OUT(logic [7:0], pr_out_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_out_arsize_o)
`SEP_TB_OUT(logic [1:0], pr_out_arburst_o)
`SEP_TB_OUT(logic, pr_out_wvalid_o)
`SEP_TB_OUT(logic, pr_out_wready_o)
`SEP_TB_OUT(logic [63:0], pr_out_wdata_o)
`SEP_TB_OUT(logic [7:0], pr_out_wstrb_o)
`SEP_TB_OUT(logic, pr_out_wlast_o)
`SEP_TB_OUT(logic [11:0], pr_out_wuser_o)
// PR-OUT-RSP: the responses on smn_outbound_axi_resp_i (net
// smn_outbound_resp_w), READY from the request net.
`SEP_TB_OUT(logic, pr_out_bvalid_o)
`SEP_TB_OUT(logic, pr_out_bready_o)
`SEP_TB_OUT(logic [1:0], pr_out_bresp_o)
`SEP_TB_OUT(logic [7:0], pr_out_bid_o)
`SEP_TB_OUT(logic, pr_out_rvalid_o)
`SEP_TB_OUT(logic, pr_out_rready_o)
`SEP_TB_OUT(logic [1:0], pr_out_rresp_o)
`SEP_TB_OUT(logic [7:0], pr_out_rid_o)
`SEP_TB_OUT(logic [63:0], pr_out_rdata_o)
`SEP_TB_OUT(logic, pr_out_rlast_o)
// PR-SMC: sep_ext_to_smc_axi_req_o (the net ext_to_smc_req_w).
`SEP_TB_OUT(logic, pr_smc_awvalid_o)
`SEP_TB_OUT(logic, pr_smc_awready_o)
`SEP_TB_OUT(logic [55:0], pr_smc_awaddr_o)
`SEP_TB_OUT(logic [5:0], pr_smc_awid_o)
`SEP_TB_OUT(logic [11:0], pr_smc_awuser_o)
`SEP_TB_OUT(logic [3:0], pr_smc_awcache_o)
`SEP_TB_OUT(logic [2:0], pr_smc_awprot_o)
`SEP_TB_OUT(logic [7:0], pr_smc_awlen_o)
`SEP_TB_OUT(logic [2:0], pr_smc_awsize_o)
`SEP_TB_OUT(logic [1:0], pr_smc_awburst_o)
`SEP_TB_OUT(logic, pr_smc_arvalid_o)
`SEP_TB_OUT(logic, pr_smc_arready_o)
`SEP_TB_OUT(logic [55:0], pr_smc_araddr_o)
`SEP_TB_OUT(logic [5:0], pr_smc_arid_o)
`SEP_TB_OUT(logic [11:0], pr_smc_aruser_o)
`SEP_TB_OUT(logic [3:0], pr_smc_arcache_o)
`SEP_TB_OUT(logic [2:0], pr_smc_arprot_o)
`SEP_TB_OUT(logic [7:0], pr_smc_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_smc_arsize_o)
`SEP_TB_OUT(logic [1:0], pr_smc_arburst_o)
`SEP_TB_OUT(logic, pr_smc_wvalid_o)
`SEP_TB_OUT(logic, pr_smc_wready_o)
`SEP_TB_OUT(logic [63:0], pr_smc_wdata_o)
`SEP_TB_OUT(logic [7:0], pr_smc_wstrb_o)
`SEP_TB_OUT(logic, pr_smc_wlast_o)
// PR-EXT: the AXI Extension port, wrapper net u_dut.axi_extension_axi_req.
`SEP_TB_OUT(logic, pr_ext_awvalid_o)
`SEP_TB_OUT(logic, pr_ext_awready_o)
`SEP_TB_OUT(logic [31:0], pr_ext_awaddr_o)
`SEP_TB_OUT(logic [5:0], pr_ext_awid_o)
`SEP_TB_OUT(logic [11:0], pr_ext_awuser_o)
`SEP_TB_OUT(logic [3:0], pr_ext_awcache_o)
`SEP_TB_OUT(logic [2:0], pr_ext_awprot_o)
`SEP_TB_OUT(logic [7:0], pr_ext_awlen_o)
`SEP_TB_OUT(logic [2:0], pr_ext_awsize_o)
`SEP_TB_OUT(logic [1:0], pr_ext_awburst_o)
`SEP_TB_OUT(logic, pr_ext_arvalid_o)
`SEP_TB_OUT(logic, pr_ext_arready_o)
`SEP_TB_OUT(logic [31:0], pr_ext_araddr_o)
`SEP_TB_OUT(logic [5:0], pr_ext_arid_o)
`SEP_TB_OUT(logic [11:0], pr_ext_aruser_o)
`SEP_TB_OUT(logic [3:0], pr_ext_arcache_o)
`SEP_TB_OUT(logic [2:0], pr_ext_arprot_o)
`SEP_TB_OUT(logic [7:0], pr_ext_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_ext_arsize_o)
`SEP_TB_OUT(logic [1:0], pr_ext_arburst_o)
`SEP_TB_OUT(logic, pr_ext_wvalid_o)
`SEP_TB_OUT(logic, pr_ext_wready_o)
`SEP_TB_OUT(logic [63:0], pr_ext_wdata_o)
`SEP_TB_OUT(logic [7:0], pr_ext_wstrb_o)
`SEP_TB_OUT(logic, pr_ext_wlast_o)
// PR-EXT reply: the B and R channels of the AXI Extension port, wrapper net
// u_dut.axi_extension_axi_resp (READY from u_dut.axi_extension_axi_req).
`SEP_TB_OUT(logic, pr_ext_bvalid_o)
`SEP_TB_OUT(logic, pr_ext_bready_o)
`SEP_TB_OUT(logic [1:0], pr_ext_bresp_o)
`SEP_TB_OUT(logic [5:0], pr_ext_bid_o)
`SEP_TB_OUT(logic, pr_ext_rvalid_o)
`SEP_TB_OUT(logic, pr_ext_rready_o)
`SEP_TB_OUT(logic [1:0], pr_ext_rresp_o)
`SEP_TB_OUT(logic [5:0], pr_ext_rid_o)
`SEP_TB_OUT(logic, pr_ext_rlast_o)
`SEP_TB_OUT(logic [63:0], pr_ext_rdata_o)
// PR-TRNG: the TRNG AXI-Lite passthrough port, wrapper net
// u_dut.ext_trng_axil_req (sep output ext_trng_axil_req_o).
`SEP_TB_OUT(logic, pr_trng_awvalid_o)
`SEP_TB_OUT(logic, pr_trng_awready_o)
`SEP_TB_OUT(logic [31:0], pr_trng_awaddr_o)
`SEP_TB_OUT(logic [2:0], pr_trng_awprot_o)
`SEP_TB_OUT(logic, pr_trng_wvalid_o)
`SEP_TB_OUT(logic, pr_trng_wready_o)
`SEP_TB_OUT(logic [31:0], pr_trng_wdata_o)
`SEP_TB_OUT(logic [3:0], pr_trng_wstrb_o)
`SEP_TB_OUT(logic, pr_trng_arvalid_o)
`SEP_TB_OUT(logic, pr_trng_arready_o)
`SEP_TB_OUT(logic [31:0], pr_trng_araddr_o)
`SEP_TB_OUT(logic [2:0], pr_trng_arprot_o)
// PR-TRNG reply: the B and R channels of the same port, wrapper net
// u_dut.ext_trng_axil_resp (sep input ext_trng_axil_resp_i, READY from
// u_dut.ext_trng_axil_req), read after the responder force.
`SEP_TB_OUT(logic, pr_trng_bvalid_o)
`SEP_TB_OUT(logic, pr_trng_bready_o)
`SEP_TB_OUT(logic [1:0], pr_trng_bresp_o)
`SEP_TB_OUT(logic, pr_trng_rvalid_o)
`SEP_TB_OUT(logic, pr_trng_rready_o)
`SEP_TB_OUT(logic [1:0], pr_trng_rresp_o)
`SEP_TB_OUT(logic [31:0], pr_trng_rdata_o)
// PR-DMACSR: the request at the DMA CSR target port (sep.sv dma_csr_req).
`SEP_TB_OUT(logic, pr_dmacsr_awvalid_o)
`SEP_TB_OUT(logic, pr_dmacsr_awready_o)
`SEP_TB_OUT(logic [31:0], pr_dmacsr_awaddr_o)
`SEP_TB_OUT(logic, pr_dmacsr_arvalid_o)
`SEP_TB_OUT(logic, pr_dmacsr_arready_o)
`SEP_TB_OUT(logic [31:0], pr_dmacsr_araddr_o)
// PR-INFLT: the request out of the inbound filter (u_inbound_filter), before
// the global-to-local remap; it carries the global address and AxUSER.
`SEP_TB_OUT(logic, pr_inflt_awvalid_o)
`SEP_TB_OUT(logic, pr_inflt_awready_o)
`SEP_TB_OUT(logic [55:0], pr_inflt_awaddr_o)
`SEP_TB_OUT(logic [11:0], pr_inflt_awuser_o)
`SEP_TB_OUT(logic, pr_inflt_arvalid_o)
`SEP_TB_OUT(logic, pr_inflt_arready_o)
`SEP_TB_OUT(logic [55:0], pr_inflt_araddr_o)
`SEP_TB_OUT(logic [11:0], pr_inflt_aruser_o)
// PR-CPU: AxPROT of the raw CPU LSU (AR, AW) and IFU (AR) requests, before any
// remap (u_sep_cpu lsu_axi_req_raw, ifu_axi_req_raw); tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic, pr_cpu_lsu_awvalid_o)
`SEP_TB_OUT(logic, pr_cpu_lsu_awready_o)
`SEP_TB_OUT(logic [2:0], pr_cpu_lsu_awprot_o)
`SEP_TB_OUT(logic, pr_cpu_lsu_arvalid_o)
`SEP_TB_OUT(logic, pr_cpu_lsu_arready_o)
`SEP_TB_OUT(logic [2:0], pr_cpu_lsu_arprot_o)
`SEP_TB_OUT(logic, pr_cpu_ifu_arvalid_o)
`SEP_TB_OUT(logic, pr_cpu_ifu_arready_o)
`SEP_TB_OUT(logic [2:0], pr_cpu_ifu_arprot_o)
// PR-CPU-LSU-ATTR: address, AxBURST, AxLOCK, AxCACHE, AxQOS and AxREGION of the
// same raw LSU AW and AR, and ID, AxLEN and AxSIZE of the raw LSU AR
// (lsu_axi_req_raw); tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic [31:0], pr_cpu_lsu_awaddr_o)
`SEP_TB_OUT(logic [1:0], pr_cpu_lsu_awburst_o)
`SEP_TB_OUT(logic, pr_cpu_lsu_awlock_o)
`SEP_TB_OUT(logic [3:0], pr_cpu_lsu_awcache_o)
`SEP_TB_OUT(logic [3:0], pr_cpu_lsu_awqos_o)
`SEP_TB_OUT(logic [3:0], pr_cpu_lsu_awregion_o)
`SEP_TB_OUT(logic [31:0], pr_cpu_lsu_araddr_o)
`SEP_TB_OUT(logic [1:0], pr_cpu_lsu_arburst_o)
`SEP_TB_OUT(logic, pr_cpu_lsu_arlock_o)
`SEP_TB_OUT(logic [3:0], pr_cpu_lsu_arcache_o)
`SEP_TB_OUT(logic [3:0], pr_cpu_lsu_arqos_o)
`SEP_TB_OUT(logic [3:0], pr_cpu_lsu_arregion_o)
`SEP_TB_OUT(logic [2:0], pr_cpu_lsu_arid_o)
`SEP_TB_OUT(logic [7:0], pr_cpu_lsu_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_cpu_lsu_arsize_o)
// PR-DMA-RAW: address and AxPROT of the raw secure DMA master request, before
// its local alias remap (u_sep_dma_wrap dma_axi_req_raw).
`SEP_TB_OUT(logic, pr_dma_raw_awvalid_o)
`SEP_TB_OUT(logic, pr_dma_raw_awready_o)
`SEP_TB_OUT(logic [31:0], pr_dma_raw_awaddr_o)
`SEP_TB_OUT(logic [2:0], pr_dma_raw_awprot_o)
`SEP_TB_OUT(logic, pr_dma_raw_arvalid_o)
`SEP_TB_OUT(logic, pr_dma_raw_arready_o)
`SEP_TB_OUT(logic [31:0], pr_dma_raw_araddr_o)
`SEP_TB_OUT(logic [2:0], pr_dma_raw_arprot_o)
// PR-ALIAS input: the request into u_local_master_remap_wrap.
`SEP_TB_OUT(logic, pr_alias_in_awvalid_o)
`SEP_TB_OUT(logic, pr_alias_in_awready_o)
`SEP_TB_OUT(logic [55:0], pr_alias_in_awaddr_o)
`SEP_TB_OUT(logic [3:0], pr_alias_in_awcache_o)
`SEP_TB_OUT(logic [2:0], pr_alias_in_awprot_o)
`SEP_TB_OUT(logic, pr_alias_in_arvalid_o)
`SEP_TB_OUT(logic, pr_alias_in_arready_o)
`SEP_TB_OUT(logic [55:0], pr_alias_in_araddr_o)
`SEP_TB_OUT(logic [3:0], pr_alias_in_arcache_o)
`SEP_TB_OUT(logic [2:0], pr_alias_in_arprot_o)
// PR-ALIAS output: the request out of u_local_master_remap_wrap.
`SEP_TB_OUT(logic, pr_alias_out_awvalid_o)
`SEP_TB_OUT(logic, pr_alias_out_awready_o)
`SEP_TB_OUT(logic [55:0], pr_alias_out_awaddr_o)
`SEP_TB_OUT(logic [3:0], pr_alias_out_awcache_o)
`SEP_TB_OUT(logic [2:0], pr_alias_out_awprot_o)
`SEP_TB_OUT(logic, pr_alias_out_arvalid_o)
`SEP_TB_OUT(logic, pr_alias_out_arready_o)
`SEP_TB_OUT(logic [55:0], pr_alias_out_araddr_o)
`SEP_TB_OUT(logic [3:0], pr_alias_out_arcache_o)
`SEP_TB_OUT(logic [2:0], pr_alias_out_arprot_o)
// PR-SRAM and PR-ROM: the byte-addressed request stream inside each
// memory_interface, ahead of the macro port, and its response.
`SEP_TB_OUT(logic, pr_sram_req_o)
`SEP_TB_OUT(logic [31:0], pr_sram_addr_o)
`SEP_TB_OUT(logic, pr_sram_we_o)
`SEP_TB_OUT(logic [63:0], pr_sram_wdata_o)
`SEP_TB_OUT(logic [7:0], pr_sram_strb_o)
`SEP_TB_OUT(logic, pr_sram_rvalid_o)
`SEP_TB_OUT(logic [63:0], pr_sram_rdata_o)
`SEP_TB_OUT(logic, pr_rom_req_o)
`SEP_TB_OUT(logic [31:0], pr_rom_addr_o)
`SEP_TB_OUT(logic, pr_rom_we_o)
`SEP_TB_OUT(logic [63:0], pr_rom_wdata_o)
`SEP_TB_OUT(logic [7:0], pr_rom_strb_o)
`SEP_TB_OUT(logic, pr_rom_rvalid_o)
`SEP_TB_OUT(logic [63:0], pr_rom_rdata_o)
// PR-ROM macro side: the boot ROM macro request out of the memory_interface
// (wrapper net u_dut.sep_boot_rom_req; addr is the 64-bit word index) and the
// macro read data.
`SEP_TB_OUT(logic, pr_rom_macro_req_o)
`SEP_TB_OUT(logic [12:0], pr_rom_macro_addr_o)
`SEP_TB_OUT(logic [63:0], pr_rom_macro_rdata_o)
// PR-SRAM macro side: the SRAM macro request out of the memory_interface
// (wrapper net u_dut.sep_sram_req; addr is the 64-bit word index, wmask the bit
// write mask with each byte strobe widened to eight bits).
`SEP_TB_OUT(logic, pr_sram_macro_req_o)
`SEP_TB_OUT(logic, pr_sram_macro_we_o)
`SEP_TB_OUT(logic [sep_pkg::SEP_SRAM_ADDR_WIDTH-1:0], pr_sram_macro_addr_o)
`SEP_TB_OUT(logic [sep_pkg::SEP_MEM_DATA_WIDTH-1:0], pr_sram_macro_wmask_o)
// PR-TCM: the ICCM and DCCM macro request (wrapper net u_dut.sep_cpu_tcm_req)
// and response (u_dut.sep_cpu_tcm_rsp). Per-bank fields are packed with bank 0
// in the low bits: ICCM 4 banks of row address [17:4], DCCM 2 banks of row
// address [16:3]; 32-bit data and 7-bit ECC per bank.
`SEP_TB_OUT(logic [3:0], pr_tcm_iccm_clken_o)
`SEP_TB_OUT(logic [3:0], pr_tcm_iccm_wren_o)
`SEP_TB_OUT(logic [55:0], pr_tcm_iccm_addr_o)
`SEP_TB_OUT(logic [127:0], pr_tcm_iccm_wdata_o)
`SEP_TB_OUT(logic [27:0], pr_tcm_iccm_wecc_o)
`SEP_TB_OUT(logic [127:0], pr_tcm_iccm_rdata_o)
`SEP_TB_OUT(logic [27:0], pr_tcm_iccm_recc_o)
`SEP_TB_OUT(logic [1:0], pr_tcm_dccm_clken_o)
`SEP_TB_OUT(logic [1:0], pr_tcm_dccm_wren_o)
`SEP_TB_OUT(logic [27:0], pr_tcm_dccm_addr_o)
`SEP_TB_OUT(logic [63:0], pr_tcm_dccm_wdata_o)
`SEP_TB_OUT(logic [13:0], pr_tcm_dccm_wecc_o)
`SEP_TB_OUT(logic [63:0], pr_tcm_dccm_rdata_o)
`SEP_TB_OUT(logic [13:0], pr_tcm_dccm_recc_o)
// PR-IFU: the IFU request after the local alias remap and before the IFU
// demux (u_sep_cpu.ifu_axi_req: AR address, ID, AxLEN, AxSIZE, AxBURST, AxLOCK,
// AxCACHE, AxQOS, AxREGION), and the response the demux returns to it,
// DECERR of the error responder included. Tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic, pr_ifu_arvalid_o)
`SEP_TB_OUT(logic, pr_ifu_arready_o)
`SEP_TB_OUT(logic [31:0], pr_ifu_araddr_o)
`SEP_TB_OUT(logic [2:0], pr_ifu_arid_o)
`SEP_TB_OUT(logic [7:0], pr_ifu_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_ifu_arsize_o)
`SEP_TB_OUT(logic [1:0], pr_ifu_arburst_o)
`SEP_TB_OUT(logic, pr_ifu_arlock_o)
`SEP_TB_OUT(logic [3:0], pr_ifu_arcache_o)
`SEP_TB_OUT(logic [3:0], pr_ifu_arqos_o)
`SEP_TB_OUT(logic [3:0], pr_ifu_arregion_o)
`SEP_TB_OUT(logic, pr_ifu_rvalid_o)
`SEP_TB_OUT(logic, pr_ifu_rready_o)
`SEP_TB_OUT(logic [1:0], pr_ifu_rresp_o)
`SEP_TB_OUT(logic [2:0], pr_ifu_rid_o)
`SEP_TB_OUT(logic, pr_ifu_rlast_o)
// PR-IFU-XBAR: the IFU demux port to the local crossbar (sep.sv
// ifu_sram_axi_req) and its response. Tied to 0 on the CPU stub build.
`SEP_TB_OUT(logic, pr_ifu_xbar_arvalid_o)
`SEP_TB_OUT(logic, pr_ifu_xbar_arready_o)
`SEP_TB_OUT(logic [31:0], pr_ifu_xbar_araddr_o)
`SEP_TB_OUT(logic [2:0], pr_ifu_xbar_arid_o)
`SEP_TB_OUT(logic [7:0], pr_ifu_xbar_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_ifu_xbar_arsize_o)
`SEP_TB_OUT(logic, pr_ifu_xbar_rvalid_o)
`SEP_TB_OUT(logic, pr_ifu_xbar_rready_o)
`SEP_TB_OUT(logic [1:0], pr_ifu_xbar_rresp_o)
`SEP_TB_OUT(logic [2:0], pr_ifu_xbar_rid_o)
`SEP_TB_OUT(logic, pr_ifu_xbar_rlast_o)
// PR-LSU-ROM: the LSU demux port to the ROM mux (sep.sv lsu_rom_axi_req) and
// its response.
`SEP_TB_OUT(logic, pr_lsu_rom_awvalid_o)
`SEP_TB_OUT(logic, pr_lsu_rom_awready_o)
`SEP_TB_OUT(logic [31:0], pr_lsu_rom_awaddr_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_rom_awid_o)
`SEP_TB_OUT(logic [7:0], pr_lsu_rom_awlen_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_rom_awsize_o)
`SEP_TB_OUT(logic, pr_lsu_rom_arvalid_o)
`SEP_TB_OUT(logic, pr_lsu_rom_arready_o)
`SEP_TB_OUT(logic [31:0], pr_lsu_rom_araddr_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_rom_arid_o)
`SEP_TB_OUT(logic [7:0], pr_lsu_rom_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_rom_arsize_o)
`SEP_TB_OUT(logic, pr_lsu_rom_wvalid_o)
`SEP_TB_OUT(logic, pr_lsu_rom_wready_o)
`SEP_TB_OUT(logic [7:0], pr_lsu_rom_wstrb_o)
`SEP_TB_OUT(logic, pr_lsu_rom_wlast_o)
`SEP_TB_OUT(logic, pr_lsu_rom_bvalid_o)
`SEP_TB_OUT(logic, pr_lsu_rom_bready_o)
`SEP_TB_OUT(logic [1:0], pr_lsu_rom_bresp_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_rom_bid_o)
`SEP_TB_OUT(logic, pr_lsu_rom_rvalid_o)
`SEP_TB_OUT(logic, pr_lsu_rom_rready_o)
`SEP_TB_OUT(logic [1:0], pr_lsu_rom_rresp_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_rom_rid_o)
`SEP_TB_OUT(logic, pr_lsu_rom_rlast_o)
// PR-LSU-XBAR: the LSU demux port to the local crossbar (sep.sv
// lsu_xbar_axi_req) and its response.
`SEP_TB_OUT(logic, pr_lsu_xbar_awvalid_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_awready_o)
`SEP_TB_OUT(logic [31:0], pr_lsu_xbar_awaddr_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_xbar_awid_o)
`SEP_TB_OUT(logic [7:0], pr_lsu_xbar_awlen_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_xbar_awsize_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_arvalid_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_arready_o)
`SEP_TB_OUT(logic [31:0], pr_lsu_xbar_araddr_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_xbar_arid_o)
`SEP_TB_OUT(logic [7:0], pr_lsu_xbar_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_xbar_arsize_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_wvalid_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_wready_o)
`SEP_TB_OUT(logic [7:0], pr_lsu_xbar_wstrb_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_wlast_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_bvalid_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_bready_o)
`SEP_TB_OUT(logic [1:0], pr_lsu_xbar_bresp_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_xbar_bid_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_rvalid_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_rready_o)
`SEP_TB_OUT(logic [1:0], pr_lsu_xbar_rresp_o)
`SEP_TB_OUT(logic [2:0], pr_lsu_xbar_rid_o)
`SEP_TB_OUT(logic, pr_lsu_xbar_rlast_o)
// PR-XBAR-TCM: the local crossbar cpu_tcm target, the DMA path into the core
// DMA slave port (sep.sv cpu_tcm_axi_req and cpu_tcm_axi_resp). The contract
// names this tap xbar_tcm_req; the RTL net is cpu_tcm_axi_req.
`SEP_TB_OUT(logic, pr_xbar_tcm_awvalid_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_awready_o)
`SEP_TB_OUT(logic [31:0], pr_xbar_tcm_awaddr_o)
`SEP_TB_OUT(logic [5:0], pr_xbar_tcm_awid_o)
`SEP_TB_OUT(logic [7:0], pr_xbar_tcm_awlen_o)
`SEP_TB_OUT(logic [2:0], pr_xbar_tcm_awsize_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_arvalid_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_arready_o)
`SEP_TB_OUT(logic [31:0], pr_xbar_tcm_araddr_o)
`SEP_TB_OUT(logic [5:0], pr_xbar_tcm_arid_o)
`SEP_TB_OUT(logic [7:0], pr_xbar_tcm_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_xbar_tcm_arsize_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_wvalid_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_wready_o)
`SEP_TB_OUT(logic [7:0], pr_xbar_tcm_wstrb_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_wlast_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_bvalid_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_bready_o)
`SEP_TB_OUT(logic [1:0], pr_xbar_tcm_bresp_o)
`SEP_TB_OUT(logic [5:0], pr_xbar_tcm_bid_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_rvalid_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_rready_o)
`SEP_TB_OUT(logic [1:0], pr_xbar_tcm_rresp_o)
`SEP_TB_OUT(logic [5:0], pr_xbar_tcm_rid_o)
`SEP_TB_OUT(logic, pr_xbar_tcm_rlast_o)
// PR-DBG-SB: the debug-module system-bus master after its local alias remap
// (sep.sv dbg_axi_req) and its response. The 1-bit core ID is zero-extended to
// the 3-bit ID of this port.
`SEP_TB_OUT(logic, pr_dbg_sb_awvalid_o)
`SEP_TB_OUT(logic, pr_dbg_sb_awready_o)
`SEP_TB_OUT(logic [31:0], pr_dbg_sb_awaddr_o)
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_awid_o)
`SEP_TB_OUT(logic [7:0], pr_dbg_sb_awlen_o)
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_awsize_o)
// AxPROT of the debug-module system-bus master on PR-DBG-SB. Monitor-only.
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_awprot_o)
`SEP_TB_OUT(logic, pr_dbg_sb_arvalid_o)
`SEP_TB_OUT(logic, pr_dbg_sb_arready_o)
`SEP_TB_OUT(logic [31:0], pr_dbg_sb_araddr_o)
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_arid_o)
`SEP_TB_OUT(logic [7:0], pr_dbg_sb_arlen_o)
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_arsize_o)
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_arprot_o)
`SEP_TB_OUT(logic, pr_dbg_sb_wvalid_o)
`SEP_TB_OUT(logic, pr_dbg_sb_wready_o)
`SEP_TB_OUT(logic [63:0], pr_dbg_sb_wdata_o)
`SEP_TB_OUT(logic [7:0], pr_dbg_sb_wstrb_o)
`SEP_TB_OUT(logic, pr_dbg_sb_wlast_o)
`SEP_TB_OUT(logic, pr_dbg_sb_bvalid_o)
`SEP_TB_OUT(logic, pr_dbg_sb_bready_o)
`SEP_TB_OUT(logic [1:0], pr_dbg_sb_bresp_o)
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_bid_o)
`SEP_TB_OUT(logic, pr_dbg_sb_rvalid_o)
`SEP_TB_OUT(logic, pr_dbg_sb_rready_o)
`SEP_TB_OUT(logic [63:0], pr_dbg_sb_rdata_o)
`SEP_TB_OUT(logic [1:0], pr_dbg_sb_rresp_o)
`SEP_TB_OUT(logic [2:0], pr_dbg_sb_rid_o)
`SEP_TB_OUT(logic, pr_dbg_sb_rlast_o)
// PR-DBG-IN / PR-DBG-OUT: the debug-module system-bus request at the input
// (sep_cpu dbg_axi_req_raw) and at the output (dbg_axi_req_o) of the debug
// local alias remap u_dbg_local_alias_remap: AW and AR valid, ready and
// address. Tied to 0 on the CPU stub build, which has no debug module.
`SEP_TB_OUT(logic, pr_dbg_in_awvalid_o)
`SEP_TB_OUT(logic, pr_dbg_in_awready_o)
`SEP_TB_OUT(logic [31:0], pr_dbg_in_awaddr_o)
`SEP_TB_OUT(logic, pr_dbg_in_arvalid_o)
`SEP_TB_OUT(logic, pr_dbg_in_arready_o)
`SEP_TB_OUT(logic [31:0], pr_dbg_in_araddr_o)
`SEP_TB_OUT(logic, pr_dbg_out_awvalid_o)
`SEP_TB_OUT(logic, pr_dbg_out_awready_o)
`SEP_TB_OUT(logic [31:0], pr_dbg_out_awaddr_o)
`SEP_TB_OUT(logic, pr_dbg_out_arvalid_o)
`SEP_TB_OUT(logic, pr_dbg_out_arready_o)
`SEP_TB_OUT(logic [31:0], pr_dbg_out_araddr_o)
// PR-DBG-IN-ATTR: AxBURST, AxLOCK, AxCACHE and AxQOS of the debug-module
// system-bus request at the remap input (dbg_axi_req_raw), AW and AR. Tied to 0
// on the CPU stub build.
`SEP_TB_OUT(logic [1:0], pr_dbg_in_awburst_o)
`SEP_TB_OUT(logic, pr_dbg_in_awlock_o)
`SEP_TB_OUT(logic [3:0], pr_dbg_in_awcache_o)
`SEP_TB_OUT(logic [3:0], pr_dbg_in_awqos_o)
`SEP_TB_OUT(logic [1:0], pr_dbg_in_arburst_o)
`SEP_TB_OUT(logic, pr_dbg_in_arlock_o)
`SEP_TB_OUT(logic [3:0], pr_dbg_in_arcache_o)
`SEP_TB_OUT(logic [3:0], pr_dbg_in_arqos_o)
// Core JTAG and DMI outputs of sep that the DUT instance leaves open
// otherwise: the TAP TDO and its output enable, and the uncore DMI enable and
// write enable.
`SEP_TB_OUT(logic, jtag_tdo_o)
`SEP_TB_OUT(logic, jtag_tdoEn_o)
`SEP_TB_OUT(logic, dmi_uncore_en_o)
`SEP_TB_OUT(logic, dmi_uncore_wr_en_o)
// BH-SMC (docs/SEP_TB_ARCH.adoc, HDL Top port table). A leaf drives these
// before it releases reset; bh_smc_en_i other than 1 leaves the hook off.
`SEP_TB_IN(logic, bh_smc_en_i)
`SEP_TB_IN(logic [55:0], bh_smc_base_i)
`SEP_TB_IN(logic [55:0], bh_smc_size_i)
// BH-SMC responder response fields (tb/sep_smc_route_mem.sv), default 0. A bit
// other than 1 reads 0. bh_smc_bresp_i is sampled at the AW handshake and
// bh_smc_rresp_i at the AR handshake; every beat of the burst carries it.
// EXOKAY is not a legal code here. bh_smc_rsp_user_i is the BUSER and RUSER of
// every response while it is VALID.
`SEP_TB_IN(logic [1:0], bh_smc_bresp_i)
`SEP_TB_IN(logic [1:0], bh_smc_rresp_i)
`SEP_TB_IN(logic [11:0], bh_smc_rsp_user_i)
// SMC aperture inputs of the DUT (smc_global_base_addr_i, smc_region_size_i),
// observation-only. Outside every tb ready/valid cone.
`SEP_TB_OUT(logic [55:0], smc_base_probe_o)
`SEP_TB_OUT(logic [55:0], smc_size_probe_o)
// SEP aperture outputs of the DUT (sep_global_base_addr_o, sep_region_size_o),
// observation-only.
`SEP_TB_OUT(logic [55:0], sep_global_base_addr_probe_o)
`SEP_TB_OUT(logic [55:0], sep_region_size_probe_o)
// Lifecycle status observability. security_disable and lc_sigint_err are DUT
// outputs (frontdoor). secure_tm_o is also a real DUT output -- the latched
// TEST_EN strap -- so a strap test can observe the latch rather than assume it.
`SEP_TB_OUT(logic, lcc_security_disable_probe_o)
`SEP_TB_OUT(logic, lcc_sigint_err_probe_o)
`SEP_TB_OUT(logic, secure_tm_o)
// RMA_SIP digest-latch scan-freeze observability: the retained-digest sticky
// latch and its enable/valid chain, tapped so a fault-injection test can
// watch capture, hold, and DFT-freeze behavior without a force.
`SEP_TB_OUT(logic [255:0], token_digest_sticky_o)
`SEP_TB_OUT(logic, token_digest_valid_o)
`SEP_TB_OUT(logic, token_digest_test_en_o)
`SEP_TB_OUT(logic, token_digest_latch_en_pre_o)
`SEP_TB_OUT(logic, token_digest_valid_en_pre_o)
`SEP_TB_OUT(logic, token_digest_latch_en_o)
`SEP_TB_OUT(logic, token_digest_valid_en_o)
// RMA_CHIPLET and SEC_DIS retained digest latches: sticky digest, valid bit
// and test enable. Read-only taps.
`SEP_TB_OUT(logic [255:0], token_digest_chiplet_sticky_o)
`SEP_TB_OUT(logic, token_digest_chiplet_valid_o)
`SEP_TB_OUT(logic, token_digest_chiplet_test_en_o)
`SEP_TB_OUT(logic [255:0], token_digest_sdis_sticky_o)
`SEP_TB_OUT(logic, token_digest_sdis_valid_o)
`SEP_TB_OUT(logic, token_digest_sdis_test_en_o)
// The 24 token word registers (8 words per channel). The arrays have no
// reset, so they read X until the first write on VCS. Read-only taps.
`SEP_TB_OUT(logic [7:0][31:0], token_sip_words_o)
`SEP_TB_OUT(logic [7:0][31:0], token_chiplet_words_o)
`SEP_TB_OUT(logic [7:0][31:0], token_sdis_words_o)
// Gated comparator rails after the comparator fault inject: bit 3c+k is
// copy k of channel c (0 RMA_SIP, 1 RMA_CHIPLET, 2 SEC_DIS). Read-only taps.
`SEP_TB_OUT(logic [8:0], token_cmp_match_p_o)
`SEP_TB_OUT(logic [8:0], token_cmp_match_n_o)
// Integrity-error flag at the decoder output of the JTAG lifecycle filter.
// Read-only tap.
`SEP_TB_OUT(logic, jtag_filter_lc_sigint_err_probe_o)
// The sep input jtag_id_i as the DUT receives it. Read-only tap.
`SEP_TB_OUT(logic [31:1], jtag_id_probe_o)
// The sep input jtag_trst_ni as the DUT receives it. Read-only tap.
`SEP_TB_OUT(logic, jtag_trst_probe_o)
// Post-guard fuse command at the sep output efuse_shim_command_req_o: valid,
// command, bit address, program data and word count. Read-only taps.
`SEP_TB_OUT(logic, efuse_shim_cmd_valid_o)
`SEP_TB_OUT(efuse_pkg::fuse_command_e, efuse_shim_cmd_command_o)
`SEP_TB_OUT(sep_efuse_pkg::efuse_addr_bit_t, efuse_shim_cmd_address_o)
`SEP_TB_OUT(sep_efuse_pkg::efuse_word_counter_t, efuse_shim_cmd_len_o)
// Shim response at the sep input efuse_shim_command_resp_i: valid, status and
// data. Read-only taps.
`SEP_TB_OUT(logic, efuse_shim_resp_valid_o)
`SEP_TB_OUT(logic, efuse_shim_resp_status_o)
`SEP_TB_OUT(sep_efuse_pkg::efuse_data_t, efuse_shim_resp_data_o)
// Response valid at the input and fuse_sense_done_o at the output of the
// sensing FSM (efuse_shadow_regs). Read-only taps.
`SEP_TB_OUT(logic, efuse_shadow_resp_valid_o)
`SEP_TB_OUT(logic, efuse_shadow_sense_done_o)
// Registered APB response of the shadow map (efuse_shadow_regs apb_resp_q):
// pready and pslverr. Read-only taps.
`SEP_TB_OUT(logic, efuse_shadow_apb_pready_o)
`SEP_TB_OUT(logic, efuse_shadow_apb_pslverr_o)
// Program-fail drop of the OTP bank model (prog_fail_act, one clock per
// dropped bank write) and the APB paddr of that write. Read-only taps.
`SEP_TB_OUT(logic, efuse_bank_prog_drop_o)
`SEP_TB_OUT(sep_efuse_pkg::addr_t, efuse_bank_prog_drop_paddr_o)
// APB select of the shim request to the OTP bank model. Read-only tap.
`SEP_TB_OUT(logic, efuse_bank_psel_o)
// The 256 OTP bank words that SEP reaches (words 0..255 of the bank model).
// Read-only tap; the bench has no bank write hook.
`SEP_TB_OUT(logic [255:0][31:0], otp_bank_probe_o)

// eFuse read/program FSM fail-closed observability and fault injection.
// `efuse_read_interface` and `efuse_program_interface` each hold a two-bit
// state whose only legal encodings are 2'b01 and 2'b10; 2'b00 and 2'b11 are
// unreachable by any frontdoor stimulus, so the fail-closed behaviour the
// design asserts on them has no other way to be provoked. The inject inputs
// drive one illegal encoding for one cycle; the probes are read-only taps on
// the state and on the error/data outputs the contract names.
`SEP_TB_IN(logic [1:0], efuse_read_state_inject_i)
`SEP_TB_IN(logic, efuse_read_state_inject_en_i)
`SEP_TB_IN(logic [1:0], efuse_program_state_inject_i)
`SEP_TB_IN(logic, efuse_program_state_inject_en_i)
`SEP_TB_OUT(logic [1:0], efuse_read_state_o)
`SEP_TB_OUT(logic [1:0], efuse_program_state_o)
// eFuse guard sensed RMA SiP pair inject. No force unless the input is 1
// (=== 1'b1); an undriven or X input forces nothing. While efuse_rma_sip_inject_i
// is 1, tb forces the guard input sensed_rma_sip_diff_i ({diff_n, diff_p}) to
// efuse_rma_sip_inject_val_i. 2'b11 is a broken pair that reads level 1.
// Error inject, docs/SEP_TB_ARCH.adoc. See the force block in tb_top.sv.
`SEP_TB_IN(logic, efuse_rma_sip_inject_i)
`SEP_TB_IN(logic [1:0], efuse_rma_sip_inject_val_i)
// Guard decode of the sensed RMA SiP pair: [3:2] sensed_rma_sip_diff_i as the
// guard sees it, [1] sensed_rma_sip_level, [0] sensed_rma_sip_sigint.
// Observation-only.
`SEP_TB_OUT(logic [3:0], efuse_rma_sip_dec_o)
`SEP_TB_OUT(logic, efuse_read_error_o)
`SEP_TB_OUT(logic, efuse_read_done_o)
`SEP_TB_OUT(logic, efuse_read_busy_o)
`SEP_TB_OUT(logic [31:0], efuse_read_back_data_o)
// One per interface: each drives its own command request, and checking the
// program machine against the read machine's request would hold on any RTL.
`SEP_TB_OUT(logic, efuse_read_cmd_req_valid_o)
`SEP_TB_OUT(logic, efuse_program_cmd_req_valid_o)
// The program interface's retirement outputs, so its fail-closed leg grades the
// same contract the read leg does rather than only the absence of a command.
`SEP_TB_OUT(logic, efuse_program_error_o)
`SEP_TB_OUT(logic, efuse_program_done_o)
`SEP_TB_OUT(logic, efuse_program_busy_o)
`SEP_TB_OUT(logic [31:0], efuse_program_read_back_data_o)
// Demotion state outputs expose the differential {~demote, demote} encoding;
// 2'b10 is clear, 2'b01 is set, and other values are invalid. The lock bits
// have no DUT output, and the CPU owns their AXI frontdoor during firmware
// boot, so read-only XMRs observe the register storage. The leaf register
// storage sits outside the AXI ready/valid combinational cones.
`SEP_TB_OUT(logic [1:0], lcc_demote_state_1_probe_o)
`SEP_TB_OUT(logic [1:0], lcc_demote_state_2_probe_o)
`SEP_TB_OUT(logic, lcc_demote_lock_1_probe_o)
`SEP_TB_OUT(logic, lcc_demote_lock_2_probe_o)
// The packed 64-bit sep_efuse_map_lc_disable_reg_t feature-control decode,
// read-only XMR.
`SEP_TB_OUT(logic [63:0], lcc_feat_ctrl_probe_o)
// feat_ctrl_o of sep: the registered feature-control vector (frontdoor DUT
// output), one clk_i after the decode above, 0 in reset.
`SEP_TB_OUT(logic [63:0], feat_ctrl_o)
// lc_state_o of sep: the differentially encoded lifecycle state (frontdoor DUT
// output).
`SEP_TB_OUT(logic [2*sep_pkg::LcStateBitWidth-1:0], lc_state_probe_o)
// Input of the lifecycle-state decoder (read-only XMR): pair i is
// {data_i[LcStateBitWidth+i], data_i[i]}, after any sigint inject force.
`SEP_TB_OUT(logic [2*sep_pkg::LcStateBitWidth-1:0], lc_dec_data_probe_o)
// AXI-Lite write port of the lifecycle controller register block. Read-only
// taps: the number of write-address handshakes since time 0 (wraps), the
// register offset of the last one, and the data of the last write-data
// handshake.
`SEP_TB_OUT(logic [15:0], lcc_wr_count_probe_o)
`SEP_TB_OUT(logic [4:0], lcc_wr_addr_probe_o)
`SEP_TB_OUT(logic [63:0], lcc_wr_data_probe_o)
// Each dbg_disable_o bit as its own DUT-output port (frontdoor). Checkers
// read these by name so a packed-struct reorder cannot swap two same-case
// bits past the golden. The flattened vector stays for a width self-test.
`SEP_TB_OUT(logic, dbg_disable_stap_io_o)
`SEP_TB_OUT(logic, dbg_disable_stap_smc_o)
`SEP_TB_OUT(logic, dbg_disable_stap_sep_o)
`SEP_TB_OUT(logic, dbg_disable_stap_extra_o)
`SEP_TB_OUT(logic, dbg_disable_stap_host_o)
`SEP_TB_OUT(logic, dbg_disable_dft_secure_o)
`SEP_TB_OUT(logic, dbg_disable_dft_nonsecure_o)
`SEP_TB_OUT(logic, dbg_disable_dfd_o)
`SEP_TB_OUT(logic, dbg_disable_smc_jtag2axi_o)
`SEP_TB_OUT(logic, dbg_disable_smc_otp_jtag2axi_o)
`SEP_TB_OUT(logic, dbg_disable_sep_otp_jtag2axi_o)
`SEP_TB_OUT(logic [$bits(sep_lifecycle_ctrl_pkg::dbg_disable_t)-1:0], dbg_disable_all_o)
// DMI core enable at the sep_cpu input (read-only XMR): dmi_core_enable_i gated
// with dbg_disable_o.stap_sep.
`SEP_TB_OUT(logic, dmi_core_en_probe_o)
// DFT-inserted fuse-path disables. Real DUT outputs (sep_wrapper), not
// internal probes: no functional consumer and no CSR mirror. Disable
// polarity: SEP is Case 3 AND sep_fuse_dbg (bit 2), inverted; SMC is
// Case 2 AND smc_fuse_dbg (bit 3), inverted.
`SEP_TB_OUT(logic, sep_fuse_dft_disable_o)
`SEP_TB_OUT(logic, smc_fuse_dft_disable_o)
// WDT bite reset request: a REAL `sep` output port (sep.sv wdt_timer_rst_req_o,
// asserted when the WDT count reaches BITE_THOLD). Brought out so the
// reset/WDT sanity test (`sep_reset_wdt_sanity_test`) can observe the bite ->
// reset-request edge. This is a DUT output (frontdoor), not an
// internal-signal probe.
`SEP_TB_OUT(logic, wdt_timer_rst_req_o)
// SMC-facing mailbox interrupt: a REAL `sep` output port
// (sep.sv smc_mailbox_interrupt_o, fed by the mailbox block's
// outbound_interrupt_o). It leaves the block instead of reaching the SEP CPU
// PIC, so nothing inside sep observes it. Brought out so the mailbox delivery
// test can prove the direction: a push at the inbound aperture raises the CPU
// PIC source and leaves this line low; a push at the outbound aperture raises
// this line and no PIC source. One bit per mailbox channel.
`SEP_TB_OUT(logic [sep_pkg::NumMailboxes-1:0], smc_mailbox_interrupt_o)
// Mailbox unit port tap (u_sep_system_peripherals.mailbox_axil_req/resp),
// read-only: the AW and W handshakes, the AW address, and the W strobe and
// data the mailbox unit takes (after the mailbox lane inject).
`SEP_TB_OUT(logic, mbox_axil_aw_hs_o)
`SEP_TB_OUT(logic [31:0], mbox_axil_aw_addr_o)
`SEP_TB_OUT(logic, mbox_axil_w_hs_o)
`SEP_TB_OUT(logic [7:0], mbox_axil_w_strb_o)
`SEP_TB_OUT(logic [63:0], mbox_axil_w_data_o)
`SEP_TB_OUT(logic, spi_cs_n_o)
`SEP_TB_OUT(logic, spi_sck_o)
`SEP_TB_OUT(logic, spi_mosi_o)
`SEP_TB_IN(logic, spi_miso_i)
// All four SPI data lanes and every output enable of sep_io_spi_req_o
// (doc/integrator/src/smu-sep.adoc, "SEP SPI Host Pin Assignment": lane n
// drives sd[n] with output enable sd_oe[n]; cs_oe and sck_oe). Monitor-only
// taps of the DUT output struct.
`SEP_TB_OUT(logic [3:0], spi_sd_o)
`SEP_TB_OUT(logic [3:0], spi_sd_oe_o)
`SEP_TB_OUT(logic, spi_cs_oe_o)
`SEP_TB_OUT(logic, spi_sck_oe_o)
// Pad inputs of all four data lanes (sep_io_spi_rsp_i.sd). They reach the DUT
// only with +sep_spi_four_lane; otherwise lane 1 is spi_miso_i and lanes 0, 2
// and 3 read 0.
`SEP_TB_IN(logic [3:0], spi_sd_i)
// The four data lanes the DUT receives (sep_io_spi_rsp_i.sd). Monitor-only.
`SEP_TB_OUT(logic [3:0], spi_sd_rsp_o)
