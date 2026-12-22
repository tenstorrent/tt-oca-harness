// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Register d_i on clk_i, with an asynchronous active-low reset to ResetValue.
//
// Replaces the upstream caliptra-rtl module of the same name and ports. Upstream
// picks a technology implementation through caliptra_prim_pkg; this one always
// instantiates caliptra_prim_generic_flop.

module caliptra_prim_flop #(
  parameter int               Width      = 1,  // Register width in bits.
  parameter logic [Width-1:0] ResetValue = 0   // Value q_o holds while rst_ni is low.
) (
  input                    clk_i,   // Register clock.
  input                    rst_ni,  // Asynchronous active-low reset.
  input        [Width-1:0] d_i,     // Value loaded on each clk_i rising edge.
  output logic [Width-1:0] q_o      // Registered d_i.
);

  caliptra_prim_generic_flop #(
    .Width     (Width),
    .ResetValue(ResetValue)
  ) u_impl_generic (
    .clk_i (clk_i),
    .rst_ni(rst_ni),
    .d_i   (d_i),
    .q_o   (q_o)
  );

endmodule
