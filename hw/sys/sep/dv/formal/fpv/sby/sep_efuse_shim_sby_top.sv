// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_efuse_shim_fsm.sby: efuse_interface_shim with the type
// parameters of u_efuse_interface_shim in hw/top/sep_ip_integration.sv. Every input is free: the
// fuse bank control request, the fuse command and the fuse bank model response. The outputs are
// left open. Only assumption: rst_ni low in the first cycle (sep_efuse_shim_fsm_props).

module sep_efuse_shim_sby_top (
  input  logic                                clk_i,
  input  logic                                rst_ni,
  input  sep_efuse_pkg::efuse_axil_req_t      fuse_bank_ctrl_req_i,
  output sep_efuse_pkg::efuse_axil_resp_t     fuse_bank_ctrl_resp_o,
  input  sep_efuse_pkg::fuse_command_req_t    fuse_command_req_i,
  output sep_efuse_pkg::fuse_command_resp_t   fuse_command_resp_o,
  output sep_efuse_pkg::efuse_apb_req_t       efuse_model_otp_req_o,
  input  sep_efuse_pkg::efuse_apb_resp_t      efuse_model_otp_resp_i,
  output logic                         [15:0] debug_bus_o
);

  efuse_interface_shim #(
    .SHADOW_REG_BITS      (sep_efuse_pkg::ShadowRegBits),
    .addr_t               (sep_efuse_pkg::addr_t),
    .data_t               (sep_efuse_pkg::data_t),
    .efuse_axil_req_t     (sep_efuse_pkg::efuse_axil_req_t),
    .efuse_axil_resp_t    (sep_efuse_pkg::efuse_axil_resp_t),
    .efuse_apb_req_t      (sep_efuse_pkg::efuse_apb_req_t),
    .efuse_apb_resp_t     (sep_efuse_pkg::efuse_apb_resp_t),
    .efuse_addr_byte_t    (sep_efuse_pkg::efuse_addr_byte_t),
    .efuse_data_t         (sep_efuse_pkg::efuse_data_t),
    .efuse_word_counter_t (sep_efuse_pkg::efuse_word_counter_t),
    .fuse_command_req_t   (sep_efuse_pkg::fuse_command_req_t),
    .fuse_command_resp_t  (sep_efuse_pkg::fuse_command_resp_t)
  ) u_efuse_interface_shim (
    .clk_i                  (clk_i),
    .rst_ni                 (rst_ni),
    .fuse_bank_ctrl_req_i   (fuse_bank_ctrl_req_i),
    .fuse_bank_ctrl_resp_o  (fuse_bank_ctrl_resp_o),
    .fuse_command_req_i     (fuse_command_req_i),
    .fuse_command_resp_o    (fuse_command_resp_o),
    .efuse_model_otp_req_o  (efuse_model_otp_req_o),
    .efuse_model_otp_resp_i (efuse_model_otp_resp_i),
    .debug_bus_o            (debug_bus_o)
  );

endmodule : sep_efuse_shim_sby_top
