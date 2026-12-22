// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_esrc_extreq.sby: entropy_source_reg with its flat AXI-Lite ports brought out
// and hwif_in as a free input, so every input of the register block is free. The wiring is that
// of entropy_source (hw/ip/entropy_source/rtl/entropy_source.sv), which connects hwif_out to
// reg_out and nothing else drives reg_out, so the hwif_out nets checked here are the nets of the
// coverage rows. hwif_in is free except the three external read acks, which take entropy_source's
// own equations, so the external-pending labels are checked against the acks the block returns.
// Those acks do not depend on fifo_access_en_i; that gate acts only on read data, push and pop.

module sep_esrc_extreq_sby_top (
  input  logic                                       clk,
  input  logic                                       arst_n,
  input  logic                                       awvalid,
  output logic                                       awready,
  input  entropy_source_pkg::reg_addr_t              awaddr,
  input  logic [2:0]                                 awprot,
  input  logic                                       wvalid,
  output logic                                       wready,
  input  logic [31:0]                                wdata,
  input  logic [3:0]                                 wstrb,
  output logic                                       bvalid,
  input  logic                                       bready,
  output logic [1:0]                                 bresp,
  input  logic                                       arvalid,
  output logic                                       arready,
  input  entropy_source_pkg::reg_addr_t              araddr,
  input  logic [2:0]                                 arprot,
  output logic                                       rvalid,
  input  logic                                       rready,
  output logic [31:0]                                rdata,
  output logic [1:0]                                 rresp,
  input  entropy_source_reg_pkg::entropy_source__in_t hwif_in
);

  entropy_source_reg_pkg::entropy_source__out_t reg_out;
  entropy_source_reg_pkg::entropy_source__in_t  reg_in;

  always_comb begin
    reg_in                        = hwif_in;
    reg_in.FIFO_RDATA.rd_ack      = arst_n && reg_out.FIFO_RDATA.req
                                    && !reg_out.FIFO_RDATA.req_is_wr;
    reg_in.BIW_OBS_RDATA.rd_ack   = arst_n && reg_out.BIW_OBS_RDATA.req
                                    && !reg_out.BIW_OBS_RDATA.req_is_wr;
    reg_in.NOISE_OBS_RDATA.rd_ack = arst_n && reg_out.NOISE_OBS_RDATA.req
                                    && !reg_out.NOISE_OBS_RDATA.req_is_wr;
  end

  // rst_seen is 1 from the first reset on; the pending checks start there, as coverage does.
  logic rst_seen;
  initial rst_seen = 1'b0;
  always_ff @(posedge clk or negedge arst_n) begin
    if (!arst_n) rst_seen <= 1'b1;
    else rst_seen <= rst_seen;
  end

  // req_seen is 1 from the first cycle with an external request out of reset on. It is never
  // cleared, so arst_n low with req_seen high is a reset that lands after the block has run.
  logic req_seen;
  initial req_seen = 1'b0;
  always_ff @(posedge clk) begin
    if (arst_n && (reg_out.FIFO_RDATA.req || reg_out.BIW_OBS_RDATA.req
                   || reg_out.NOISE_OBS_RDATA.req))
      req_seen <= 1'b1;
  end

  entropy_source_reg u_entropy_source_reg (
    .clk            (clk),
    .arst_n         (arst_n),
    .s_axil_awready (awready),
    .s_axil_awvalid (awvalid),
    .s_axil_awaddr  (awaddr),
    .s_axil_awprot  (awprot),
    .s_axil_wready  (wready),
    .s_axil_wvalid  (wvalid),
    .s_axil_wdata   (wdata),
    .s_axil_wstrb   (wstrb),
    .s_axil_bready  (bready),
    .s_axil_bvalid  (bvalid),
    .s_axil_bresp   (bresp),
    .s_axil_arready (arready),
    .s_axil_arvalid (arvalid),
    .s_axil_araddr  (araddr),
    .s_axil_arprot  (arprot),
    .s_axil_rready  (rready),
    .s_axil_rvalid  (rvalid),
    .s_axil_rdata   (rdata),
    .s_axil_rresp   (rresp),
    .hwif_in        (reg_in),
    .hwif_out       (reg_out)
  );

  sep_esrc_extreq_props u_sep_esrc_extreq_props (
    .fifo_req_i    (reg_out.FIFO_RDATA.req),
    .fifo_is_wr_i  (reg_out.FIFO_RDATA.req_is_wr),
    .biw_req_i     (reg_out.BIW_OBS_RDATA.req),
    .biw_is_wr_i   (reg_out.BIW_OBS_RDATA.req_is_wr),
    .noise_req_i   (reg_out.NOISE_OBS_RDATA.req),
    .noise_is_wr_i (reg_out.NOISE_OBS_RDATA.req_is_wr),
    .rst_seen_i    (rst_seen),
    .ext_pend_i    (u_entropy_source_reg.external_pending),
    .stall_rd_i    (u_entropy_source_reg.cpuif_req_stall_rd),
    .stall_wr_i    (u_entropy_source_reg.cpuif_req_stall_wr),
    .ext_rd_ack_i  (u_entropy_source_reg.external_rd_ack),
    .dec_req_i     (u_entropy_source_reg.decoded_req),
    .dec_is_wr_i   (u_entropy_source_reg.decoded_req_is_wr),
    .dec_is_ext_i  (u_entropy_source_reg.decoded_req_is_external),
    .rst_n_i       (arst_n),
    .req_seen_i    (req_seen)
  );

endmodule : sep_esrc_extreq_sby_top
