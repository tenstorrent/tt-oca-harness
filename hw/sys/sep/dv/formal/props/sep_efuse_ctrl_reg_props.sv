// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// CPU-interface and singlepulse-field conditions of efuse_interface_ctrl_reg
// (hw/ip/efuse/regs/gen/sv/efuse_interface_ctrl_reg.sv), formal top sep_efuse_ctrl_reg_sby_top
// (sep_efuse_ctrl_reg.sby). Immediate asserts, so every step is checked, the reset steps
// included. This module adds no assumption. Each backs the coverage exclusion that names it.
//   ast_efuse_ctrl_ack_active  while is_active is 1, cpuif_rd_ack or cpuif_wr_ack is 1: row 00 of
//                              "cpuif_rd_ack || cpuif_wr_ack" (:68), which is evaluated only with
//                              is_active 1.
//   ast_efuse_ctrl_err_same    cpuif_rd_err equals cpuif_wr_err: rows 01 and 10 of
//                              "cpuif_rd_err | cpuif_wr_err" (:78).
//   ast_efuse_ctrl_sp_<field>  a singlepulse field never reads 1 in a cycle that writes its
//                              register: row 10 of the next_c expression of the SW-write arm and
//                              row 11 of its "value & ~decoded_wr_biten" term, both evaluated
//                              only in that arm (:289, :315, :341, :390, :439). Fields: req_err_clr
//                              (efuse_req_error_clear), prog_addr_err_clr
//                              (efuse_program_addr_error_clear), read_addr_err_clr
//                              (efuse_read_addr_error_clear), program_go (efuse_program_go),
//                              read_go (efuse_read_go).
// Each tw_ twin states that one term of an ast_ label never moves and must fail.
//   tw_efuse_ctrl_active       is_active is 1.
//   tw_efuse_ctrl_rd_ack       cpuif_rd_ack is 1.
//   tw_efuse_ctrl_wr_ack       cpuif_wr_ack is 1.
//   tw_efuse_ctrl_rd_err       cpuif_rd_err is 1.
//   tw_efuse_ctrl_wr_err       cpuif_wr_err is 1.
//   tw_efuse_ctrl_<field>_set  the singlepulse field reads 1.
//   tw_efuse_ctrl_status_wr    a write of EFUSE_INTERFACE_CTRL_STATUS.
//   tw_efuse_ctrl_program_wr   a write of EFUSE_PROGRAM_CTRL.
//   tw_efuse_ctrl_read_wr      a write of EFUSE_READ_CTRL.

`include "ocah_fv_macros.svh"

module sep_efuse_ctrl_reg_props (
  input logic is_active_i,
  input logic rd_ack_i,
  input logic wr_ack_i,
  input logic rd_err_i,
  input logic wr_err_i,
  input logic status_wr_i,
  input logic program_wr_i,
  input logic read_wr_i,
  input logic req_err_clr_i,
  input logic prog_addr_err_clr_i,
  input logic read_addr_err_clr_i,
  input logic program_go_i,
  input logic read_go_i
);

`ifdef FORMAL
  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_efuse_ctrl_ack_active, !is_active_i || rd_ack_i || wr_ack_i)
    `OCAH_FV_ASSERT_I(ast_efuse_ctrl_err_same, rd_err_i == wr_err_i)
    `OCAH_FV_ASSERT_I(ast_efuse_ctrl_sp_req_err_clr, !(req_err_clr_i && status_wr_i))
    `OCAH_FV_ASSERT_I(ast_efuse_ctrl_sp_prog_addr_err_clr, !(prog_addr_err_clr_i && status_wr_i))
    `OCAH_FV_ASSERT_I(ast_efuse_ctrl_sp_read_addr_err_clr, !(read_addr_err_clr_i && status_wr_i))
    `OCAH_FV_ASSERT_I(ast_efuse_ctrl_sp_program_go, !(program_go_i && program_wr_i))
    `OCAH_FV_ASSERT_I(ast_efuse_ctrl_sp_read_go, !(read_go_i && read_wr_i))

    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_active, !is_active_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_rd_ack, !rd_ack_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_wr_ack, !wr_ack_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_rd_err, !rd_err_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_wr_err, !wr_err_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_req_err_clr_set, !req_err_clr_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_prog_addr_err_clr_set, !prog_addr_err_clr_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_read_addr_err_clr_set, !read_addr_err_clr_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_program_go_set, !program_go_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_read_go_set, !read_go_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_status_wr, !status_wr_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_program_wr, !program_wr_i)
    `OCAH_FV_ASSERT_I(tw_efuse_ctrl_read_wr, !read_wr_i)
  end
  // verilog_format: on
`endif

endmodule : sep_efuse_ctrl_reg_props
