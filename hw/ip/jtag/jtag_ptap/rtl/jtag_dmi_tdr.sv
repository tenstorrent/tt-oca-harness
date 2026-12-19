// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Hold the DTMCS TDR and the DMI TDR of one JTAG2AXI bridge, and give their TDR I/O to a
// jtag_dmi2axi core.
//
// The DMI TDR is the 41-bit RISC-V debug dmi register with abits = 7. The DTMCS TDR is the
// 32-bit dtmcs register a RISC-V debugger reads before it uses dmi:
//
//   [31:18] zero   [17] dmihardreset (ignored)   [16] dmireset (write 1)   [15] zero
//   [14:12] idle   [11:10] dmistat   [9:4] abits   [3:0] version
//
// A DTMCS update with dmireset set gives the core one update with op 3, its clear of the
// sticky DMI status. That update carries the address and data the core currently holds,
// because the core loads both fields on every update it accepts while idle.
//
// Both TDR cells reset from the scan control.

module jtag_dmi_tdr
  import prim_jtag_pkg::jtag_scan_ctrl_t;
  import jtag_tap_pkg::dmi_tdr_req_t;
  import jtag_tap_pkg::dmi_tdr_rsp_t;
(
  input  jtag_scan_ctrl_t dtmcs_scan_ctrl_i,  // DR scan control with select for the DTMCS TDR.
  input  jtag_scan_ctrl_t dmi_scan_ctrl_i,  // DR scan control with select for the DMI TDR.
  input  logic            scan_in_i,  // Scan data in (TDI) of both TDRs.
  output logic            dtmcs_scan_out_o,  // Scan data out of the DTMCS TDR.
  output logic            dmi_scan_out_o,  // Scan data out of the DMI TDR.

  output dmi_tdr_req_t    dmi_tdr_o,  // TCK, strobes and update value toward the core.
  input  dmi_tdr_rsp_t    dmi_tdr_i  // Capture value from the core.
);

  localparam int unsigned DmiWidth = jtag_tap_pkg::DmiTdrWidth;
  localparam int unsigned DtmcsWidth = 32;
  localparam int unsigned DtmcsDmiresetBit = 16;

  localparam logic [3:0] DtmcsVersion = 4'd1;  // Debug specification 0.13 and 1.0.
  localparam logic [5:0] DtmcsAbits = 6'd7;
  // A DMI operation crosses two clock domains in each direction and needs more Run-Test/Idle
  // cycles than the field can state, so the hint is the largest value.
  localparam logic [2:0] DtmcsIdle = 3'd7;
  localparam logic [1:0] DmiOpClear = 2'd3;

  logic [DmiWidth-1:0] dmi_capture, dmi_update, dmi_bridge_tdr;
  logic [DtmcsWidth-1:0] dtmcs_capture, dtmcs_update;
  logic dmi_update_en, dmi_capture_en, dtmcs_dmireset;

  assign dmi_capture = dmi_tdr_i;

  assign dtmcs_capture = {
    14'h0, 1'b0, 1'b0, 1'b0, DtmcsIdle, dmi_capture[1:0], DtmcsAbits, DtmcsVersion
  };

  prim_jtag_scan_reg #(
    .WIDTH(DtmcsWidth)
  ) u_dtmcs_scan_reg (
    .scan_ctrl_i(dtmcs_scan_ctrl_i),
    .scan_in_i  (scan_in_i),
    .scan_out_o (dtmcs_scan_out_o),
    .data_in_i  (dtmcs_capture),
    .data_out_o (dtmcs_update)
  );

  prim_jtag_scan_reg #(
    .WIDTH(DmiWidth)
  ) u_dmi_scan_reg (
    .scan_ctrl_i(dmi_scan_ctrl_i),
    .scan_in_i  (scan_in_i),
    .scan_out_o (dmi_scan_out_o),
    .data_in_i  (dmi_capture),
    .data_out_o (dmi_update)
  );

  // The update registers load on the falling TCK edge inside Update-DR, so each strobe below
  // is high with stable data for the one rising TCK edge that leaves Update-DR.
  assign dmi_capture_en = dmi_scan_ctrl_i.select && dmi_scan_ctrl_i.capture_en;
  assign dmi_update_en = dmi_scan_ctrl_i.select && dmi_scan_ctrl_i.update_en;
  assign dtmcs_dmireset = dtmcs_scan_ctrl_i.select && dtmcs_scan_ctrl_i.update_en &&
                          dtmcs_update[DtmcsDmiresetBit];

  assign dmi_bridge_tdr = dtmcs_dmireset ? {dmi_capture[DmiWidth-1:2], DmiOpClear} : dmi_update;

  assign dmi_tdr_o = '{
      tck: dmi_scan_ctrl_i.tck,
      capture: dmi_capture_en,
      update: dmi_update_en || dtmcs_dmireset,
      tdr: dmi_bridge_tdr
  };

  logic unused_dtmcs_update;
  assign unused_dtmcs_update = ^{
    dtmcs_update[DtmcsWidth-1:DtmcsDmiresetBit+1], dtmcs_update[DtmcsDmiresetBit-1:0]
  };

endmodule : jtag_dmi_tdr
