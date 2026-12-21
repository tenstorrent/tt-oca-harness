// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_efuse_shadow_lc_props to the main shadow register file of the SEP eFuse
// controller, the instance the coverage row is in.

bind sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
    sep_efuse_shadow_lc_props u_sep_efuse_shadow_lc_props (
  .clk_i      (clk_i),
  .rst_ni     (rst_ni),
  .lc_idx_i   (load_word_idx == efuse_pkg::ShadowIdxLcState),
  .in_range_i (load_word_in_range)
);
