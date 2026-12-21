// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// LC_STATE sense term of efuse_shadow_regs (sep_efuse_shadow_lc.sby, top sep_efuse_wrapper).
// load_word_in_range is load_word_idx < NumShadowWords over one 32-bit index
// (hw/ip/efuse/rtl/efuse_shadow_regs.sv:158, 430-434), and ShadowIdxLcState is 3
// (hw/ip/efuse/rtl/efuse_pkg.sv:82), below NumShadowWords at the SEP shadow size
// (hw/sys/sep/rtl/efuse/sep_efuse_pkg.sv:299). So an index equal to ShadowIdxLcState is always in
// range.
// Immediate asserts, checked in every cycle after the first edge with rst_ni low (seen).
//   ast_shadow_lc_idx_in_range  load_word_idx == ShadowIdxLcState with load_word_in_range 0 never
//                               occurs (efuse_shadow_regs.sv:452-453, row [1 1 0 1]).
// Each tw_ twin must fail: its counterexample shows that the term moves.
//   tw_shadow_lc_idx            the sense reaches the LC_STATE word.

`include "ocah_fv_macros.svh"

module sep_efuse_shadow_lc_props (
  input logic clk_i,
  input logic rst_ni,
  input logic lc_idx_i,
  input logic in_range_i
);

`ifdef FORMAL
  logic seen = 1'b0;
  always @(posedge clk_i) if (!rst_ni) seen <= 1'b1;

  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_shadow_lc_idx_in_range, !seen || !(lc_idx_i && !in_range_i))

    `OCAH_FV_ASSERT_I(tw_shadow_lc_idx, !seen || !lc_idx_i)
  end
  // verilog_format: on
`endif

endmodule : sep_efuse_shadow_lc_props
