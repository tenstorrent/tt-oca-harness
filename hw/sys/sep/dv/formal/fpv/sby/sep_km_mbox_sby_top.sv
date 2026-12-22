// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_km_mbox.sby: km_mailbox (hw/ip/key_manager/rtl/km_mailbox.sv) with the
// parameters key_manager gives it (hw/ip/key_manager/rtl/key_manager.sv:431-437): depth 16 and
// km_intf_pkg AXI-Lite types on both the KM side and the SEP side. Every km_mailbox input is a
// free input of this top: clk, cold_rst_ni, warm_rst_ni, test_en_i and both AXI-Lite requests.
// No input is tied and no input is assumed.
//
// Reset guard of the register-block twins: the KM register block resets its CPUIF flops only
// synchronously on hwif_in.WARM_RST_N (km_mailbox_km_reg.sv:68-69; km_mailbox.sv:652).
// warm_seen_q is set at the first clock edge that samples warm_rst_ni low. No ast_ label reads it.

module sep_km_mbox_sby_top (
  input  logic                       clk,
  input  logic                       cold_rst_ni,
  input  logic                       warm_rst_ni,
  input  logic                       test_en_i,
  input  km_intf_pkg::km_axil_req_t  km_axil_req_i,
  output km_intf_pkg::km_axil_resp_t km_axil_resp_o,
  input  km_intf_pkg::km_axil_req_t  sep_axil_req_i,
  output km_intf_pkg::km_axil_resp_t sep_axil_resp_o,
  output logic                       mbox_irq_to_km_o,
  output logic                       mbox_irq_to_sep_o
);

  logic warm_seen_q;
  initial warm_seen_q = 1'b0;
  always_ff @(posedge clk) begin
    if (!warm_rst_ni) warm_seen_q <= 1'b1;
    else warm_seen_q <= warm_seen_q;
  end

  km_mailbox #(
    .MAILBOX_DEPTH  (16),
    .km_axil_req_t  (km_intf_pkg::km_axil_req_t),
    .km_axil_resp_t (km_intf_pkg::km_axil_resp_t),
    .sep_axil_req_t (km_intf_pkg::km_axil_req_t),
    .sep_axil_resp_t(km_intf_pkg::km_axil_resp_t)
  ) u_dut (
    .clk_i            (clk),
    .cold_rst_ni      (cold_rst_ni),
    .warm_rst_ni      (warm_rst_ni),
    .test_en_i        (test_en_i),
    .km_axil_req_i    (km_axil_req_i),
    .km_axil_resp_o   (km_axil_resp_o),
    .sep_axil_req_i   (sep_axil_req_i),
    .sep_axil_resp_o  (sep_axil_resp_o),
    .mbox_irq_to_km_o (mbox_irq_to_km_o),
    .mbox_irq_to_sep_o(mbox_irq_to_sep_o)
  );

  sep_km_mbox_props u_sep_km_mbox_props (
    .warm_seen_i            (warm_seen_q),
    .sep_aw_is_reg_block_i  (u_dut.sep_aw_is_reg_block),
    .sep_aw_is_write_data_i (u_dut.sep_aw_is_write_data),
    .sep_fifo_aw_handshake_i(u_dut.sep_fifo_aw_handshake),
    .sep_ar_is_reg_block_i  (u_dut.sep_ar_is_reg_block),
    .sep_ar_is_read_data_i  (u_dut.sep_ar_is_read_data),
    .sep_fifo_ar_handshake_i(u_dut.sep_fifo_ar_handshake),
    .kmreg_req_masked_i     (u_dut.u_km_regs.cpuif_req_masked),
    .kmreg_req_is_wr_i      (u_dut.u_km_regs.cpuif_req_is_wr),
    .kmreg_addr_i           (u_dut.u_km_regs.cpuif_addr),
    .kmreg_wd_strb_i        (u_dut.u_km_regs.decoded_reg_strb.KM_WRITE_DATA),
    .kmreg_dec_is_wr_i      (u_dut.u_km_regs.decoded_req_is_wr)
  );

endmodule : sep_km_mbox_sby_top
