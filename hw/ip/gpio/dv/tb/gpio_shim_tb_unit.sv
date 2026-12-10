// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// One gpio_shim instance with every struct port flattened to pins.
//
// gpio_shim carries its AXI4-Lite port as the pulp-platform req/resp structs
// and its pad-model controls as an unpacked struct. Neither is reachable
// from a pin-level cocotb bench, so this unit repacks the flattened axil_*
// pins into the request struct, unpacks the response, and spreads
// gpio_ctrl_o over one output per member. It adds no behaviour: every other
// port is a straight connection. The three parameters pass through so the
// bench top can instantiate each default the shim supports.

`timescale 1ns / 1ps

module gpio_shim_tb_unit #(
  parameter bit INPUT_BY_DEFAULT = 1'b1,
  parameter bit ENABLE_PULL      = 1'b0,
  parameter bit USE_PULL_UP      = 1'b0
) (
  input  wire        clk_i,
  input  wire        rst_primary_ni,
  input  wire        rst_cold_ni,

  // Primary plane
  input  wire        core2pad_i,
  input  wire        core2pad_en_i,
  output wire        pad2core_o,
  input  wire        pad2core_en_i,

  // 2nd-HW plane
  input  wire        core2pad_ovrd_i,
  input  wire        core2pad_en_ovrd_i,
  output wire        pad2core_ovrd_o,
  input  wire        pad2core_en_ovrd_i,
  input  wire        force_primary_i,

  // LSIO selects and the external electrical controls
  input  wire        ext_intf_sel_i,
  input  wire        reg_lsio_sel_i,
  input  wire        reg_lsio_disable_i,
  input  wire [2:0]  ext_drive_strength_i,
  input  wire        ext_pull_en_i,
  input  wire        ext_pull_sel_i,
  input  wire        ext_gf_disable_i,

  output wire        captured_strap_o,

  // Pad side
  input  wire        gpio_in_i,
  output wire        gpio_out_o,
  output wire        gpio_in_en_o,
  output wire        gpio_out_en_o,

  // gpio_ctrl_o, one pin per member
  output wire [2:0]  drive_strength_o,
  output wire        pull_en_o,
  output wire        pull_sel_o,
  output wire        sps_o,
  output wire        glitch_filter_enable_o,

  // AXI4-Lite register port (flattened, VIP master side)
  input  wire        axil_awvalid,
  input  wire [31:0] axil_awaddr,
  input  wire [2:0]  axil_awprot,
  output wire        axil_awready,

  input  wire        axil_wvalid,
  input  wire [31:0] axil_wdata,
  input  wire [3:0]  axil_wstrb,
  output wire        axil_wready,

  input  wire        axil_bready,
  output wire        axil_bvalid,
  output wire [1:0]  axil_bresp,

  input  wire        axil_arvalid,
  input  wire [31:0] axil_araddr,
  input  wire [2:0]  axil_arprot,
  output wire        axil_arready,

  input  wire        axil_rready,
  output wire        axil_rvalid,
  output wire [31:0] axil_rdata,
  output wire [1:0]  axil_rresp
);

  gpio_pkg::gpio_axil_req_t            axil_req;
  gpio_pkg::gpio_axil_resp_t           axil_resp;
  gpio_shim_pkg::gpio_model_ctrl_t     gpio_ctrl;
  gpio_shim_pkg::gpio_model_status_t   gpio_status;

  assign axil_req.aw_valid = axil_awvalid;
  assign axil_req.aw.addr  = axil_awaddr;
  assign axil_req.aw.prot  = axil_awprot;
  assign axil_awready      = axil_resp.aw_ready;

  assign axil_req.w_valid  = axil_wvalid;
  assign axil_req.w.data   = axil_wdata;
  assign axil_req.w.strb   = axil_wstrb;
  assign axil_wready       = axil_resp.w_ready;

  assign axil_req.b_ready  = axil_bready;
  assign axil_bvalid       = axil_resp.b_valid;
  assign axil_bresp        = axil_resp.b.resp;

  assign axil_req.ar_valid = axil_arvalid;
  assign axil_req.ar.addr  = axil_araddr;
  assign axil_req.ar.prot  = axil_arprot;
  assign axil_arready      = axil_resp.ar_ready;

  assign axil_req.r_ready  = axil_rready;
  assign axil_rvalid       = axil_resp.r_valid;
  assign axil_rdata        = axil_resp.r.data;
  assign axil_rresp        = axil_resp.r.resp;

  assign drive_strength_o       = gpio_ctrl.gpio_drive_strength;
  assign pull_en_o              = gpio_ctrl.gpio_pull_en;
  assign pull_sel_o             = gpio_ctrl.gpio_pull_sel;
  assign sps_o                  = gpio_ctrl.gpio_sps;
  assign glitch_filter_enable_o = gpio_ctrl.gpio_glitch_filter_enable;

  // gpio_shim accepts the model status and does not use it.
  assign gpio_status.state = 1'b0;

  gpio_shim #(
    .INPUT_BY_DEFAULT(INPUT_BY_DEFAULT),
    .ENABLE_PULL     (ENABLE_PULL),
    .USE_PULL_UP     (USE_PULL_UP)
  ) u_dut (
    .clk_i,
    .rst_primary_ni,
    .rst_cold_ni,

    .core2pad_i,
    .core2pad_en_i,
    .pad2core_o,
    .pad2core_en_i,

    .core2pad_ovrd_i,
    .core2pad_en_ovrd_i,
    .pad2core_ovrd_o,
    .pad2core_en_ovrd_i,
    .force_primary_i,

    .ext_intf_sel_i,
    .reg_lsio_sel_i,
    .reg_lsio_disable_i,
    .ext_drive_strength_i,
    .ext_pull_en_i,
    .ext_pull_sel_i,
    .ext_gf_disable_i,

    .captured_strap_o,

    .gpio_in_i,
    .gpio_out_o,
    .gpio_in_en_o,
    .gpio_out_en_o,
    .gpio_ctrl_o  (gpio_ctrl),
    .gpio_status_i(gpio_status),

    .axil_req_i (axil_req),
    .axil_resp_o(axil_resp)
  );

endmodule : gpio_shim_tb_unit
