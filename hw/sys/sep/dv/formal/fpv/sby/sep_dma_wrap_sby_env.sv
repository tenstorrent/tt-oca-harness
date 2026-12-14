// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Environment for the sep_dma_wrap formal top: the reset model only. Bound to sep_dma_wrap by
// the statement at the end of this file and read only by sep_dma_wrap.sby.
//
// sep_dma_wrap.sby models the clock explicitly (multiclock on), because secure_dma clocks its
// FSM, counters and host adapters from a latch-based gate (prim_clock_gating); the default
// one-clock abstraction would tick those flops on every step and drop the gate. rst_ni is
// asserted up to the first clk_i posedge, so every flop with a reset starts from its reset value,
// and is a free input after that: it may assert or release at any step, which covers every reset
// timing sep_reset_n can have (asynchronous assertion, hw/sys/sep/doc/reset_controller.adoc) and
// more. Every other input of the top is free. The task file also cuts the register TL-UL port,
// the host bridge's AXI-Lite response side and the SHA-2 ready, done and digest nets, so those are
// free at every step as well. No assumption restricts them.

`include "ocah_fv_macros.svh"

module sep_dma_wrap_sby_env (
  input logic clk_i,
  input logic rst_ni
);

`ifdef FORMAL
  logic released_q = 1'b0;
  always @(posedge clk_i) released_q <= 1'b1;

  // Initial reset: every reset flop starts from its reset value. Free afterwards.
  always_comb begin
    asm_env_reset_asserted_until_first_edge : assume (released_q || !rst_ni);
  end
`endif

endmodule : sep_dma_wrap_sby_env

bind sep_dma_wrap sep_dma_wrap_sby_env u_sep_dma_wrap_sby_env (
  .clk_i  (clk_i),
  .rst_ni (rst_ni)
);
