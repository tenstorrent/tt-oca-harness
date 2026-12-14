// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_efuse_sense_fsm_props to the main shadow register file of the SEP eFuse
// controller, the instance the coverage exclusion covers.

bind sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs
    sep_efuse_sense_fsm_props u_sep_efuse_sense_fsm_props (
  .clk_i   (clk_i),
  .rst_ni  (rst_ni),
  .legal_i (efuse_sense_state_q inside {ST_IDLE, ST_READ, ST_WAIT, ST_FINISHED}),
  .reach_i (efuse_sense_state_q == ST_WAIT)
);
