// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal property for the SINGLE_OP capture of the JTAG-to-AXI bridge: the size, wstrb and address
// fields a SINGLE_OP capture presents are those of the bridge's own last SINGLE_OP Update-DR,
// whatever Update-DRs of its other registers or of the rest of the TAP followed (PTAP document,
// single-operation fields table). Attached to jtag2axi by dtp_jtag2axi_capture_bind.sv and checked
// with jtag2axi as the formal top; every property body is a boolean over current values and
// helper flops (hw/common/dv/docs/formal-property-style.adoc).
//
// The helper flops load on the tck negedge, as the bridge's update latches do, and the capture is
// sampled at the posedge that follows. The disable and the update enable reach the negedge as the
// values present at the preceding posedge (dtp_jtag2axi_sby_env.sv).

`include "ocah_fv_macros.svh"

module dtp_jtag2axi_capture_props #(
  parameter int FIELDS_W = 1
) (
  input logic                tck_i,
  input logic                trst_ni,
  input logic                update_en_i,
  input logic                select_single_op_i,  // select_AXISingleOp_i
  input logic                security_disable_i,
  input logic [FIELDS_W-1:0] shift_fields_i,      // {address, wstrb, size} of the shift register
  input logic [FIELDS_W-1:0] capture_fields_i     // {address, wstrb, size} of the capture data
);

  // The fields of the bridge's last SINGLE_OP Update-DR, and whether an Update-DR of another
  // register has followed it.
  logic [FIELDS_W-1:0] single_fields_q;
  logic                other_update_q;
  always_ff @(negedge tck_i or negedge trst_ni) begin
    if (!trst_ni) begin
      single_fields_q <= '0;
      other_update_q  <= 1'b0;
    end else if (update_en_i && !security_disable_i) begin
      if (select_single_op_i) single_fields_q <= shift_fields_i;
      other_update_q <= !select_single_op_i;
    end
  end

  // verilog_format: off
  `OCAH_FV_INITIAL_RESET(tck_i, trst_ni)

  `OCAH_FV_ASSERT(ast_j2a_single_capture_own_fields,
                  `OCAH_FV_IMPLIES(select_single_op_i, capture_fields_i == single_fields_q),
                  tck_i, trst_ni)

  `OCAH_FV_COVER(cov_j2a_single_capture_after_other_update,
                 select_single_op_i && other_update_q && single_fields_q != '0,
                 tck_i, trst_ni)
  // verilog_format: on

endmodule : dtp_jtag2axi_capture_props
