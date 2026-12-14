// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_efuse_shim_fsm_props to efuse_interface_shim.

bind efuse_interface_shim sep_efuse_shim_fsm_props u_sep_efuse_shim_fsm_props (
  .clk_i         (clk_i),
  .rst_ni        (rst_ni),
  .read_legal_i  (efuse_read_state_q inside {ST_READ_IDLE, ST_READ_INIT, ST_READ_SETUP,
                                             ST_READ_ACCESS, ST_READ_WAIT, ST_READ_FINISH}),
  .read_reach_i  (efuse_read_state_q == ST_READ_INIT),
  .write_legal_i (efuse_write_state_q inside {ST_WRITE_IDLE, ST_WRITE_INIT, ST_WRITE_SETUP,
                                              ST_WRITE_ACCESS, ST_WRITE_WAIT,
                                              ST_WRITE_READ_BACK_SETUP, ST_WRITE_READ_BACK_ACCESS,
                                              ST_WRITE_READ_BACK_WAIT, ST_WRITE_FINISH}),
  .write_reach_i (efuse_write_state_q == ST_WRITE_INIT)
);
