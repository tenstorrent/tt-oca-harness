// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_lcc_demote_props to sep_lifecycle_ctrl, the formal top. wr_n_clear_i is a write of
// DEMOTE_n with data bit 0 equal to 0, as the register block decodes it
// (hw/sys/sep/regs/gen/sv/blocks/sep_lifecycle_ctrl_reg.sv:326-348).

bind sep_lifecycle_ctrl sep_lcc_demote_props u_sep_lcc_demote_props (
  .clk_i        (clk_i),
  .rst_ni       (rst_ni),
  .pair_1_i     (lcc_demote_state_1_o),
  .pair_2_i     (lcc_demote_state_2_o),
  .wr_1_clear_i (u_sep_lifecycle_ctrl_reg.decoded_reg_strb.DEMOTE_1 &&
                 u_sep_lifecycle_ctrl_reg.decoded_req_is_wr &&
                 !u_sep_lifecycle_ctrl_reg.decoded_wr_data[0]),
  .wr_2_clear_i (u_sep_lifecycle_ctrl_reg.decoded_reg_strb.DEMOTE_2 &&
                 u_sep_lifecycle_ctrl_reg.decoded_req_is_wr &&
                 !u_sep_lifecycle_ctrl_reg.decoded_wr_data[0]),
  .csrng_dbg_en_i (lc_hw_debug_en_o),
  .sip_debug_i    (feat_ctrl_o.sip_debug),
  .chiplet_dbg_i  (feat_ctrl_o.chiplet_dbg),
  .sep_debug_i    (feat_ctrl_o.sep_debug)
);
