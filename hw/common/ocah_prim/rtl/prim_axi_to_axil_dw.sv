// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Convert a full-AXI port to an AXI-Lite port of narrower data width.
//
// The width converter comes before the AXI-Lite bridge. AXI-Lite carries no AxSIZE, so an
// access narrower than the wide beat would reach every lane of it if the bridge came first;
// converted first, each access keeps its size and reaches only the AXIL_DATA_WIDTH words it
// covers.
//
// The width converter turns a single beat wider than AXIL_DATA_WIDTH into a burst whatever its
// AxCACHE, and the burst splitter in axi_to_axi_lite answers SLVERR to a burst that is not
// modifiable, unless it is an INCR burst of more than 17 beats. An AW or AR request with AxLEN 0
// is therefore marked modifiable on the way in. A burst from the manager keeps its AxCACHE, and
// the splitter answers it by that rule.

module prim_axi_to_axil_dw #(
  parameter int unsigned AXI_DATA_WIDTH  = 64,  // Data width of the full-AXI subordinate port.
  parameter int unsigned AXIL_DATA_WIDTH = 32,  // Data width of the AXI-Lite manager port; at
                                                // most AXI_DATA_WIDTH.
  parameter int unsigned ADDR_WIDTH      = 32,  // Address width, identical on both ports.
  parameter int unsigned ID_WIDTH        = 1,  // ID width of the full-AXI subordinate port.
  parameter int unsigned USER_WIDTH      = 1,  // User width of the full-AXI subordinate port.
  parameter int unsigned MAX_READS       = 8,  // Outstanding reads held by the width converter.
  parameter int unsigned MAX_WRITE_TXNS  = 4,  // Outstanding writes through the AXI-Lite bridge.
  parameter int unsigned MAX_READ_TXNS   = 4,  // Outstanding reads through the AXI-Lite bridge.
  parameter bit          FALL_THROUGH    = 1'b1,  // Run the bridge's ID-reflect FIFOs in
                                                  // fall-through mode.

  parameter type aw_chan_t       = logic,  // AW channel of both full-AXI stages.
  parameter type ar_chan_t       = logic,  // AR channel of both full-AXI stages.
  parameter type b_chan_t        = logic,  // B channel of both full-AXI stages.
  parameter type axi_w_chan_t    = logic,  // W channel at AXI_DATA_WIDTH.
  parameter type axi_r_chan_t    = logic,  // R channel at AXI_DATA_WIDTH.
  parameter type narrow_w_chan_t = logic,  // W channel at AXIL_DATA_WIDTH.
  parameter type narrow_r_chan_t = logic,  // R channel at AXIL_DATA_WIDTH.
  parameter type axi_req_t       = logic,  // Request struct of the full-AXI subordinate port.
  parameter type axi_resp_t      = logic,  // Response struct of the full-AXI subordinate port.
  parameter type narrow_req_t    = logic,  // Full-AXI request struct at AXIL_DATA_WIDTH,
                                           // between converter and bridge.
  parameter type narrow_resp_t   = logic,  // Full-AXI response struct at AXIL_DATA_WIDTH,
                                           // between converter and bridge.
  parameter type axil_req_t      = logic,  // AXI-Lite request struct of the manager port.
  parameter type axil_resp_t     = logic  // AXI-Lite response struct of the manager port.
) (
  input  logic       clk_i,  // Clock of both ports.
  input  logic       rst_ni,  // Asynchronous reset, active low.

  input  axi_req_t   slv_req_i,  // Full-AXI request from the manager.
  output axi_resp_t  slv_resp_o,  // Full-AXI response toward the manager.

  output axil_req_t  mst_req_o,  // AXI-Lite request toward the register block.
  input  axil_resp_t mst_resp_i  // AXI-Lite response from the register block.
);

  axi_req_t     axi_req;
  narrow_req_t  narrow_req;
  narrow_resp_t narrow_resp;

  always_comb begin
    axi_req = slv_req_i;
    if (slv_req_i.aw.len == '0) begin
      axi_req.aw.cache = slv_req_i.aw.cache | axi_pkg::CACHE_MODIFIABLE;
    end
    if (slv_req_i.ar.len == '0) begin
      axi_req.ar.cache = slv_req_i.ar.cache | axi_pkg::CACHE_MODIFIABLE;
    end
  end

  axi_dw_converter #(
    .AxiMaxReads         (MAX_READS),
    .AxiSlvPortDataWidth (AXI_DATA_WIDTH),
    .AxiMstPortDataWidth (AXIL_DATA_WIDTH),
    .AxiAddrWidth        (ADDR_WIDTH),
    .AxiIdWidth          (ID_WIDTH),
    .aw_chan_t           (aw_chan_t),
    .mst_w_chan_t        (narrow_w_chan_t),
    .slv_w_chan_t        (axi_w_chan_t),
    .b_chan_t            (b_chan_t),
    .ar_chan_t           (ar_chan_t),
    .mst_r_chan_t        (narrow_r_chan_t),
    .slv_r_chan_t        (axi_r_chan_t),
    .axi_mst_req_t       (narrow_req_t),
    .axi_mst_resp_t      (narrow_resp_t),
    .axi_slv_req_t       (axi_req_t),
    .axi_slv_resp_t      (axi_resp_t)
  ) u_axi_dw_converter (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .slv_req_i  (axi_req),
    .slv_resp_o (slv_resp_o),
    .mst_req_o  (narrow_req),
    .mst_resp_i (narrow_resp)
  );

  axi_to_axi_lite #(
    .AxiAddrWidth    (ADDR_WIDTH),
    .AxiDataWidth    (AXIL_DATA_WIDTH),
    .AxiIdWidth      (ID_WIDTH),
    .AxiUserWidth    (USER_WIDTH),
    .AxiMaxWriteTxns (MAX_WRITE_TXNS),
    .AxiMaxReadTxns  (MAX_READ_TXNS),
    .FallThrough     (FALL_THROUGH),
    .full_req_t      (narrow_req_t),
    .full_resp_t     (narrow_resp_t),
    .lite_req_t      (axil_req_t),
    .lite_resp_t     (axil_resp_t)
  ) u_axi_to_axi_lite (
    .clk_i      (clk_i),
    .rst_ni     (rst_ni),
    .slv_req_i  (narrow_req),
    .slv_resp_o (narrow_resp),
    .mst_req_o  (mst_req_o),
    .mst_resp_i (mst_resp_i)
  );

endmodule
