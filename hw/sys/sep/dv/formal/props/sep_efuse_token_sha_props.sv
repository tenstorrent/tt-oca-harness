// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Feeder start condition of efuse_token_digest_sha256 (sep_efuse_token_sha.sby, top
// efuse_token_digest_sha256 with every input free). The feeder returns to ST_IDLE only on
// hash_done (hw/ip/efuse/rtl/efuse_token_digest_sha256.sv:103-108) and drives hash_start and
// hash_process 0 there (:73-74, 78-83). prim_sha2 raises hash_done_o on the edge its FIFO FSM
// enters FifoIdle (vendor/lowRISC/opentitan/upstream/hw/ip/prim/rtl/prim_sha2.sv:323-324,
// 365-370), its compression FSM leaves ShaUpdateDigest for ShaIdle when the FIFO FSM is not in
// FifoWait (:448-456), and idle_o is FifoIdle && ShaIdle && !hash_go (:517). So the engine is
// idle in every cycle the feeder is in ST_IDLE.
// Immediate asserts, checked in every cycle after the first edge with rst_ni low (seen).
//   ast_tok_sha_idle_in_feeder_idle  state_q ST_IDLE with idle 0 never occurs
//                                    (efuse_token_digest_sha256.sv:80, row "start_i && idle"
//                                    [1 0]; start_i is a free input).
// Each tw_ twin must fail: its counterexample shows that the term moves.
//   tw_tok_sha_busy                  the engine is not idle at some step.
//   tw_tok_sha_done                  the engine finishes a hash.

`include "ocah_fv_macros.svh"

module sep_efuse_token_sha_props (
  input logic clk_i,
  input logic rst_ni,
  input logic feeder_idle_i,
  input logic idle_i,
  input logic hash_done_i
);

`ifdef FORMAL
  logic seen = 1'b0;
  always @(posedge clk_i) if (!rst_ni) seen <= 1'b1;

  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_tok_sha_idle_in_feeder_idle, !seen || !(feeder_idle_i && !idle_i))

    `OCAH_FV_ASSERT_I(tw_tok_sha_busy, !seen || idle_i)
    `OCAH_FV_ASSERT_I(tw_tok_sha_done, !seen || !hash_done_i)
  end
  // verilog_format: on
`endif

endmodule : sep_efuse_token_sha_props
