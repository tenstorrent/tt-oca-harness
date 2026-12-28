// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Hash a fixed 256-bit token through OpenTitan prim_sha2_32 into a sticky digest.
//
// Feeder FSM pulses hash_start, streams eight 32-bit words MSW-first (token_i[7] →
// message schedule w[0]), asserts hash_process, and waits for hash_done.
// The 256-bit message always fits in one 512-bit block; MultimodeEn is 0 (SHA-256 only).
// Digest is standard SHA-256 of the token byte stream with no endianness swap; H0 sits in
// the MSBs of the sticky digest.
// test_en_i freezes the retained digest for DFT; digest_vld_sticky_o marks validity.

`include "prim_assert.sv"
`include "ocah_registers.svh"

module efuse_token_digest_sha256 (
  input logic clk_i,                    // System clock.
  input logic rst_ni,                   // Active-low asynchronous reset of the feeder and the SHA
                                        // engine; the sticky digest and valid retention flops are not reset.

  input logic test_en_i,                // DFT test-enable: freeze the retained digest.

  input logic             start_i,      // Starts a hash of token_i when the feeder and engine are
                                        // idle; while high it also clears digest_vld_sticky_o.
  input logic [7:0][31:0] token_i,      // 256-bit token, MSW = token_i[7].

  output logic         digest_vld_sticky_o,  // High when the retained digest is valid; cleared on
                                             // the clock edge after start_i, set one cycle after
                                             // hash_done_q, and held across reset.
  output logic [255:0] sha_digest_sticky_o  // SHA-256 digest of the last hashed token, H0 in the
                                            // MSBs; retained across reset and frozen while
                                            // test_en_i is high.
);

  typedef enum logic [2:0] {
    ST_IDLE,
    ST_START,
    ST_STREAM,
    ST_WAIT
  } feeder_st_e;

  feeder_st_e state_q, state_d;
  logic [2:0] word_idx_q, word_idx_d;

  // engine control / status
  logic                hash_start;
  logic                hash_process;
  logic                fifo_rvalid;
  logic                fifo_rready;
  logic                hash_done;
  logic                hash_done_q;
  logic                idle;
  prim_sha2_pkg::sha_fifo32_t         fifo_rdata;

  prim_sha2_pkg::sha_word64_t [7:0] sha_digest;
  logic        [255:0] sha_digest_formatted;
  logic                digest_vld_sticky_n0_scan;
  logic        [255:0] sha_digest_sticky_n0_scan;
  logic                digest_latch_en_pre;
  logic                digest_latch_en;
  logic                vld_latch_en_pre;
  logic                vld_latch_en;
  logic                vld_latch_d;

  // Feed the token most-significant word first so that token_i[7] lands in
  // message-schedule word w[0], which is the most-significant word of the token.
  assign fifo_rdata.data = token_i[3'd7-word_idx_q];
  assign fifo_rdata.mask = 4'hF;  // word-aligned: all bytes valid

  always_comb begin
    state_d      = state_q;
    word_idx_d   = word_idx_q;
    hash_start   = 1'b0;
    hash_process = 1'b0;
    fifo_rvalid  = 1'b0;

    unique case (state_q)
      ST_IDLE: begin
        word_idx_d = 3'd0;
        if (start_i && idle) begin
          state_d = ST_START;
        end
      end

      ST_START: begin
        hash_start = 1'b1;
        word_idx_d = 3'd0;
        state_d    = ST_STREAM;
      end

      ST_STREAM: begin
        fifo_rvalid = 1'b1;
        if (fifo_rready) begin
          if (word_idx_q == 3'd7) begin
            // 8th / last word consumed this cycle
            state_d = ST_WAIT;
          end else begin
            word_idx_d = word_idx_q + 3'd1;
          end
        end
      end

      ST_WAIT: begin
        // Start the hash process to pad and hash the block. Wait for the hash to complete.
        hash_process = 1'b1;
        if (hash_done) begin
          state_d = ST_IDLE;
        end
      end

      default: state_d = ST_IDLE;
    endcase
  end

  `OCAH_FF(state_q, state_d, ST_IDLE, clk_i, rst_ni)
  `OCAH_FF(word_idx_q, word_idx_d, 3'd0, clk_i, rst_ni)

  prim_sha2_32 #(
    .MultimodeEn(0)
  ) u_prim_sha2_32 (
    .clk_i           (clk_i),
    .rst_ni          (rst_ni),
    .wipe_secret_i   (1'b0),
    .wipe_v_i        (32'b0),
    .fifo_rvalid_i   (fifo_rvalid),
    .fifo_rdata_i    (fifo_rdata),
    .fifo_rready_o   (fifo_rready),
    .sha_en_i        (1'b1),
    .hash_start_i    (hash_start),
    .hash_stop_i     (1'b0),
    .hash_continue_i (1'b0),
    .digest_mode_i   (prim_sha2_pkg::SHA2_None),     // unused in MultimodeEn = 0
    .hash_process_i  (hash_process),
    .hash_done_o     (hash_done),
    .message_length_i(64'd256),       // single 256-bit block
    .digest_i        ('0),
    .digest_we_i     ('0),
    .digest_o        (sha_digest),
    .digest_on_blk_o (),              // unused
    .hash_running_o  (),              // unused
    .idle_o          (idle)
  );

  // Map the engine digest (H0..H7 in digest words 0..7, lower 32 bits each)
  // into a 256-bit vector with H0 in the most-significant bits.
  for (genvar i = 0; i < 8; i++) begin : gen_digest_map
    assign sha_digest_formatted[255-32*i-:32] = sha_digest[i][31:0];
  end

  // The prim_sha2 engine pulses hash_done_o one cycle before it writes the
  // final digest_o, so the updated digest_o is only visible the following cycle.
  `OCAH_FF(hash_done_q, hash_done, 1'b0, clk_i, rst_ni)

  // Ungated retention controls. The digest captures on the clock edge after hash_done_q marks
  // digest_o valid. The sticky valid updates on start_i or that capture; start_i clears the valid
  // bit on the next edge so a new hash does not leave match enabled while the engine is still busy.
  // vld_latch_d is 1 only with hash_done_q, so a reset that clears start_i (a PRIMARY-reset CSR)
  // and hash_done_q together can only clear or hold the retained valid bit, never set it.
  always_comb begin
    digest_latch_en_pre = hash_done_q;
    vld_latch_en_pre    = start_i || hash_done_q;
    vld_latch_d         = ~start_i && hash_done_q;
  end

  // test_en_i forces both retention enables low for scan test. The _n0_scan flops stay off the
  // scan chain, but their enables and the SHA engine feeding them are scannable, so without
  // this gate a shifted pattern could still update the sticky digest or valid bit.
  //
  // The gate is an instantiated AND cell rather than inferred logic so synthesis cannot
  // restructure test_en_i out of the final enable path. test_en_i is then a controlling
  // input and the enable stays zero throughout test.
  prim_and2 #(
    .Width(1)
  ) u_digest_latch_en_d0nt_touch (
    .in0_i(digest_latch_en_pre),
    .in1_i(~test_en_i),
    .out_o(digest_latch_en)
  );

  prim_and2 #(
    .Width(1)
  ) u_vld_latch_en_d0nt_touch (
    .in0_i(vld_latch_en_pre),
    .in1_i(~test_en_i),
    .out_o(vld_latch_en)
  );

  // No reset: retain the digest across cold reset.
  always_ff @(posedge clk_i) begin
    if (digest_latch_en) begin
      sha_digest_sticky_n0_scan <= sha_digest_formatted;
    end else begin
      sha_digest_sticky_n0_scan <= sha_digest_sticky_n0_scan;
    end
  end

  // No reset: sticky valid for the retained digest.
  always_ff @(posedge clk_i) begin
    if (vld_latch_en) begin
      digest_vld_sticky_n0_scan <= vld_latch_d;
    end else begin
      digest_vld_sticky_n0_scan <= digest_vld_sticky_n0_scan;
    end
  end

  assign sha_digest_sticky_o = sha_digest_sticky_n0_scan;
  assign digest_vld_sticky_o = digest_vld_sticky_n0_scan;

  `OCAH_OT_ASSERT(StickyDigestHold_A, (!digest_latch_en && $past(!digest_latch_en)) |-> $stable
                                      (sha_digest_sticky_n0_scan), clk_i, 1'b0)
  `OCAH_OT_ASSERT(StickyDigestValidHold_A, (!vld_latch_en && $past(!vld_latch_en)) |-> $stable
                                           (digest_vld_sticky_n0_scan), clk_i, 1'b0)
  `OCAH_OT_ASSERT(StickyDigestCapture_A, digest_latch_en |=> sha_digest_sticky_n0_scan == $past
                                         (sha_digest_formatted), clk_i, !rst_ni)
  `OCAH_OT_ASSERT(StickyDigestValidCapture_A, vld_latch_en |=> digest_vld_sticky_n0_scan == $past
                                              (vld_latch_d), clk_i, !rst_ni)
  `OCAH_OT_ASSERT(StickyDigestFrozenInTest_A, test_en_i |=> $stable(sha_digest_sticky_n0_scan)
                                              && $stable(digest_vld_sticky_n0_scan), clk_i, !rst_ni)

endmodule : efuse_token_digest_sha256
