// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Attaches sep_efuse_ctrl_reg_props to efuse_interface_ctrl_reg, the one instance in
// sep_efuse_ctrl_reg_sby_top (../fpv/sby/sep_efuse_ctrl_reg_sby_top.sv). A register write is the
// condition of its SW-write arm (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv:288, :314,
// :340, :389, :438).

bind efuse_interface_ctrl_reg sep_efuse_ctrl_reg_props u_sep_efuse_ctrl_reg_props (
  .is_active_i         (is_active),
  .rd_ack_i            (cpuif_rd_ack),
  .wr_ack_i            (cpuif_wr_ack),
  .rd_err_i            (cpuif_rd_err),
  .wr_err_i            (cpuif_wr_err),
  .status_wr_i         (decoded_reg_strb.EFUSE_INTERFACE_CTRL_STATUS && decoded_req_is_wr),
  .program_wr_i        (decoded_reg_strb.EFUSE_PROGRAM_CTRL && decoded_req_is_wr),
  .read_wr_i           (decoded_reg_strb.EFUSE_READ_CTRL && decoded_req_is_wr),
  .req_err_clr_i       (field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_req_error_clear.value),
  .prog_addr_err_clr_i (
      field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_program_addr_error_clear.value),
  .read_addr_err_clr_i (
      field_storage.EFUSE_INTERFACE_CTRL_STATUS.efuse_read_addr_error_clear.value),
  .program_go_i        (field_storage.EFUSE_PROGRAM_CTRL.efuse_program_go.value),
  .read_go_i           (field_storage.EFUSE_READ_CTRL.efuse_read_go.value)
);
