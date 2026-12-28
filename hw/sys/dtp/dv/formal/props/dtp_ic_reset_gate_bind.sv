// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches dtp_ic_reset_gate_props to every dtp instance. The ungated value of a slice is the
// IC_RESET TDR slice that jtag_intf_unit drives when the JTAG logic is in the DTP (JTAG_ENABLE at
// 1). Without it, the ungated value of the SMC and SEP slices is the jtag_ic_reset_*_i input, and
// the external slice requests no override, with each .val bit at 1. Internal signals reach the
// property module through this port list only; the RTL carries no properties.

bind dtp dtp_ic_reset_gate_props #(
  .JTAG_ENABLE (JtagEnable),
  .NUM_SMC     ($bits(jtag_ic_reset_smc_o.ovrd)),
  .NUM_SEP     ($bits(jtag_ic_reset_sep_o.ovrd)),
  .NUM_EXT     ($bits(jtag_ic_reset_ext_o.ovrd)),
  .SMC_GATE    (JTAG_IC_RESET_SMC_GATE.ovrd),
  .EXT_GATE    (JTAG_IC_RESET_EXT_GATE)
) u_dtp_ic_reset_gate_props (
  .tck_i              (jtag_ptap_client_tap_ctrl_i.tck),
  .dbg_disable_i      (dbg_disable_i),
  .smc_ungated_ovrd_i (JtagEnable ? ic_reset_smc_ungated.ovrd : jtag_ic_reset_smc_i.ovrd),
  .smc_ungated_val_i  (JtagEnable ? ic_reset_smc_ungated.val : jtag_ic_reset_smc_i.val),
  .smc_ovrd_i         (jtag_ic_reset_smc_o.ovrd),
  .smc_val_i          (jtag_ic_reset_smc_o.val),
  .sep_ungated_ovrd_i (JtagEnable ? ic_reset_sep_ungated.ovrd : jtag_ic_reset_sep_i.ovrd),
  .sep_ungated_val_i  (JtagEnable ? ic_reset_sep_ungated.val : jtag_ic_reset_sep_i.val),
  .sep_ovrd_i         (jtag_ic_reset_sep_o.ovrd),
  .sep_val_i          (jtag_ic_reset_sep_o.val),
  .ext_ungated_ovrd_i (JtagEnable ? ic_reset_ext_ungated.ovrd : '0),
  .ext_ungated_val_i  (JtagEnable ? ic_reset_ext_ungated.val : '1),
  .ext_ovrd_i         (jtag_ic_reset_ext_o.ovrd),
  .ext_val_i          (jtag_ic_reset_ext_o.val)
);
