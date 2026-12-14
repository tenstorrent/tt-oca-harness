// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Environment for the km_drbg_sampler formal top: the reset model only. Bound to km_drbg_sampler
// by the statement at the end of this file and read only by sep_km_drbg_sampler.sby.
//
// The top has one clock, so the default clock abstraction applies: one step is one clk_i cycle
// and the asynchronous cold reset is step-synchronous. The cold reset is asserted in the first
// cycle, so every reset flop starts from its reset value, and is free after that. The warm reset
// is free in every cycle, including the first, and may assert with or without the cold reset:
// in SEP they come from separate reset domains (rst_cold_aasd_n and rst_warm_sync_n of
// hw/ip/key_manager/rtl/key_manager.sv). The AXI-Lite slave port and the DRBG stream are free;
// in particular TVALID may drop without TREADY, which is the protocol violation the sampler
// detects.

`include "ocah_fv_macros.svh"

module sep_km_drbg_sampler_sby_env (
  input logic clk_i,
  input logic cold_rst_ni
);

`ifdef FORMAL
  logic released_q = 1'b0;
  always @(posedge clk_i) released_q <= 1'b1;

  // Initial cold reset: every reset flop starts from its reset value. Free afterwards.
  always_comb begin
    asm_env_cold_reset_asserted_first_cycle : assume (released_q || !cold_rst_ni);
  end
`endif

endmodule : sep_km_drbg_sampler_sby_env

bind km_drbg_sampler sep_km_drbg_sampler_sby_env u_sep_km_drbg_sampler_sby_env (
  .clk_i       (clk_i),
  .cold_rst_ni (cold_rst_ni)
);
