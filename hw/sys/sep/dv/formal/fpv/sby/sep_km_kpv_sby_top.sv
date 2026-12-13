// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_km_kpv.sby: km_kpv (hw/ip/key_manager/rtl/km_kpv.sv) at its default
// parameters, which instantiates km_kpv_reg (hw/ip/key_manager/regs/gen/sv/km_kpv_reg.sv). Every
// km_kpv input is a free input of this top: clk, cold_rst_ni, warm_rst_ni, the whole KM AXI-Lite
// request and wipe_pulse_i. No input is tied and no input is assumed.
//
// Two reset guards, one per reset domain of the checked state:
//   warm_seen_q  km_kpv_reg resets external_pending and its CPUIF flops only synchronously on
//                hwif_in.WARM_RST_N (km_kpv_reg.sv:68-69, 277-279; km_kpv.sv:117), and cold reset
//                does not reach them. warm_seen_q is set at the first clock edge that samples
//                warm_rst_ni low, which is the edge that clears external_pending.
//   kpv_seen_q   km_fifo resets asynchronously on cold_rst_ni and synchronously on warm_rst_ni
//                (km_kpv.sv:441-449). kpv_seen_q follows the same two resets: an async set on
//                cold_rst_ni, a sync set on warm_rst_ni, else hold.

module sep_km_kpv_sby_top (
  input  logic                      clk,
  input  logic                      cold_rst_ni,
  input  logic                      warm_rst_ni,
  input  km_intf_pkg::km_axil_req_t km_axil_req_i,
  output km_intf_pkg::km_axil_resp_t km_axil_resp_o,
  input  logic                      wipe_pulse_i
);

  logic warm_seen_q;
  initial warm_seen_q = 1'b0;
  always_ff @(posedge clk) begin
    if (!warm_rst_ni) warm_seen_q <= 1'b1;
    else              warm_seen_q <= warm_seen_q;
  end

  logic kpv_seen_q;
  initial kpv_seen_q = 1'b0;
  always_ff @(posedge clk or negedge cold_rst_ni) begin
    if (!cold_rst_ni)      kpv_seen_q <= 1'b1;
    else if (!warm_rst_ni) kpv_seen_q <= 1'b1;
    else                   kpv_seen_q <= kpv_seen_q;
  end

  km_kpv u_dut (
    .clk_i          (clk),
    .cold_rst_ni    (cold_rst_ni),
    .warm_rst_ni    (warm_rst_ni),
    .km_axil_req_i  (km_axil_req_i),
    .km_axil_resp_o (km_axil_resp_o),
    .wipe_pulse_i   (wipe_pulse_i)
  );

  sep_km_kpv_props u_sep_km_kpv_props (
    .warm_seen_i     (warm_seen_q),
    .ext_pend_i      (u_dut.u_km_kpv_reg.external_pending),
    .stall_rd_i      (u_dut.u_km_kpv_reg.cpuif_req_stall_rd),
    .stall_wr_i      (u_dut.u_km_kpv_reg.cpuif_req_stall_wr),
    .dec_is_ext_i    (u_dut.u_km_kpv_reg.decoded_req_is_external),
    .ext_wr_ack_i    (u_dut.u_km_kpv_reg.external_wr_ack),
    .ext_rd_ack_i    (u_dut.u_km_kpv_reg.external_rd_ack),
    .n_in_flight_i   (u_dut.u_km_kpv_reg.axil_n_in_flight),
    .axil_arvalid_i  (u_dut.u_km_kpv_reg.axil_arvalid),
    .axil_prev_rd_i  (u_dut.u_km_kpv_reg.axil_prev_was_rd),
    .axil_awvalid_i  (u_dut.u_km_kpv_reg.axil_awvalid),
    .axil_wvalid_i   (u_dut.u_km_kpv_reg.axil_wvalid),
    .kpv_seen_i      (kpv_seen_q),
    .fifo0_is_wr_i   (u_dut.km_fifo[0].is_wr),
    .fifo0_wr_viol_i (u_dut.km_fifo[0].wr_violation),
    .fifo0_rd_viol_i (u_dut.km_fifo[0].rd_violation),
    .fifo1_is_wr_i   (u_dut.km_fifo[1].is_wr),
    .fifo1_wr_viol_i (u_dut.km_fifo[1].wr_violation),
    .fifo1_rd_viol_i (u_dut.km_fifo[1].rd_violation),
    .ovr_is_wr_i     (u_dut.km_override.is_wr),
    .ovr_wr_viol_i   (u_dut.km_override.wr_violation),
    .ovr_rd_viol_i   (u_dut.km_override.rd_violation),
    .fifo_push_i     (u_dut.km_fifo_push),
    .fifo_wptr_i     (u_dut.km_fifo_wptr),
    .fifo_rptr_i     (u_dut.km_fifo_rptr)
  );

endmodule : sep_km_kpv_sby_top
