// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SEP-IFU-NOWRITE-NOB: the response-side rows of the IFU write channel never toggle. Immediate
// asserts, so every step is checked, the reset steps included.
// ast_ifu_nob_cpu_rom_b states that b_valid at the IFU ROM port and ifu_demux_resp[0] is 0 at
// every step, which is its reset value (no toggle). The _rdy asserts state that aw_ready and
// w_ready keep the value of the previous step at every step after the first (no toggle, whatever
// the held value is). Each backs the coverage exclusion that names it.
//   ast_ifu_nob_cpu_raw_rdy  u_sep_cpu ifu_axi_resp_raw  aw_ready, w_ready stable
//   ast_ifu_nob_cpu_resp_rdy u_sep_cpu ifu_axi_resp      aw_ready, w_ready stable
//   ast_ifu_nob_cpu_rom_b    u_sep_cpu ifu_rom_axi_resp_i, ifu_demux_resp[0]  b_valid == 0
//   ast_ifu_nob_cpu_rom_rdy  u_sep_cpu ifu_rom_axi_resp_i, ifu_demux_resp[0]  aw_ready, w_ready
//                            stable
//   ast_ifu_nob_cpu_sram_rdy u_sep_cpu ifu_sram_axi_resp_i, ifu_demux_resp[1]  aw_ready, w_ready
//                            stable
//   ast_ifu_nob_remap_rdy    u_ifu_local_alias_remap slv_resp_o, mst_resp_i  aw_ready, w_ready
//                            stable
//   ast_ifu_nob_xbw_rdy      u_sep_local_axi_xbar_wrapper ifu_sram_axi_resp_o, ifu_sram_resp
//                            aw_ready, w_ready stable
//   ast_ifu_nob_xbr_rdy      u_sep_local_axi_xbar ifu_sram_resp_o, xbar_slv_resp[0]  aw_ready,
//                            w_ready stable
// Each tw_ twin asserts that one term of the ast_ labels never moves and must fail: its
// counterexample shows the IFU read path, the shared B paths and the LSU-side handshakes are live
// in this model, so the ast_ labels hold because the IFU issues no write and not because the model
// is stuck.
// Real build (aw_valid and w_valid are the RTL literal 0):
//   tw_ifu_nob_ar_hs         the IFU AR handshake completes at the IFU master.
//   tw_ifu_nob_raw_r         an R reaches the IFU master (ifu_axi_resp_raw.r_valid).
//   tw_ifu_nob_rom_r         an R reaches the IFU ROM port (ifu_rom_axi_resp_i.r_valid).
//   tw_ifu_nob_sram_r        an R reaches xbar slave port 0 (xbar_slv_resp[0].r_valid).
//   tw_ifu_nob_rom_mem_b     the ROM memory interface returns a B (shared ROM B path is live).
//   tw_ifu_nob_lsu_rom_b     the ROM mux delivers a B on its LSU input.
//   tw_ifu_nob_sram_mem_b    the SRAM side behind xbar target 1 returns a B (shared path live).
//   tw_ifu_nob_lsu_xbar_b    the crossbar delivers a B on its LSU slave port.
//   tw_ifu_nob_lsu_rom_rdy   the ROM mux LSU input aw_ready or w_ready changes.
//   tw_ifu_nob_lsu_xbar_rdy  the crossbar LSU slave port aw_ready or w_ready changes.
// Twin build (IFU_AW_FREE: aw_valid and w_valid free):
//   tw_ifu_b_valid_free      a B reaches the IFU master (ifu_axi_resp_raw.b_valid).
//   tw_ifu_nob_rom_bfree     a B reaches the IFU ROM port (ifu_rom_axi_resp_i.b_valid).
//   tw_ifu_nob_xbr_bfree     a B reaches xbar slave port 0 (xbar_slv_resp[0].b_valid).

`include "ocah_fv_macros.svh"

module sep_ifu_nob_props (
  input logic                                     clk_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        cpu_raw_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        cpu_resp_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        cpu_rom_port_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        cpu_demux0_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        cpu_sram_port_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        cpu_demux1_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        remap_slv_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        remap_mst_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        xbw_port_i,
  input sep_local_axi_xbar_pkg::axi64_resp_t      xbw_net_i,
  input sep_local_axi_xbar_pkg::axi64_resp_t      xbr_port_i,
  input sep_local_axi_xbar_pkg::xbar_slv_resp_t   xbr_slv0_i,
  input logic                                     ifu_ar_valid_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        lsu_rom_resp_i,
  input sep_pkg::sep_32_64_4_12_axi_resp_t        rom_mem_resp_i,
  input sep_pkg::sep_32_64_3_12_axi_resp_t        lsu_xbar_resp_i,
  input sep_pkg::sep_32_64_6_12_axi_resp_t        sram_rsp_i
);

`ifdef FORMAL
  // started_q is 0 in the first step only, so each *_q holds a value of the trace whenever it is
  // read.
  logic started_q = 1'b0;
  always @(posedge clk_i) started_q <= 1'b1;

  // aw_ready and w_ready of every point, in a fixed order.
  logic [1:0] raw_rdy, resp_rdy, rom_rdy, demux0_rdy, sram_rdy, demux1_rdy;
  logic [1:0] rslv_rdy, rmst_rdy, xbwp_rdy, xbwn_rdy, xbrp_rdy, xbrs_rdy, lrom_rdy, lxb_rdy;
  assign raw_rdy    = {cpu_raw_i.aw_ready,       cpu_raw_i.w_ready};
  assign resp_rdy   = {cpu_resp_i.aw_ready,      cpu_resp_i.w_ready};
  assign rom_rdy    = {cpu_rom_port_i.aw_ready,  cpu_rom_port_i.w_ready};
  assign demux0_rdy = {cpu_demux0_i.aw_ready,    cpu_demux0_i.w_ready};
  assign sram_rdy   = {cpu_sram_port_i.aw_ready, cpu_sram_port_i.w_ready};
  assign demux1_rdy = {cpu_demux1_i.aw_ready,    cpu_demux1_i.w_ready};
  assign rslv_rdy   = {remap_slv_i.aw_ready,     remap_slv_i.w_ready};
  assign rmst_rdy   = {remap_mst_i.aw_ready,     remap_mst_i.w_ready};
  assign xbwp_rdy   = {xbw_port_i.aw_ready,      xbw_port_i.w_ready};
  assign xbwn_rdy   = {xbw_net_i.aw_ready,       xbw_net_i.w_ready};
  assign xbrp_rdy   = {xbr_port_i.aw_ready,      xbr_port_i.w_ready};
  assign xbrs_rdy   = {xbr_slv0_i.aw_ready,      xbr_slv0_i.w_ready};
  assign lrom_rdy   = {lsu_rom_resp_i.aw_ready,  lsu_rom_resp_i.w_ready};
  assign lxb_rdy    = {lsu_xbar_resp_i.aw_ready, lsu_xbar_resp_i.w_ready};

  logic [1:0] raw_rdy_q, resp_rdy_q, rom_rdy_q, demux0_rdy_q, sram_rdy_q, demux1_rdy_q;
  logic [1:0] rslv_rdy_q, rmst_rdy_q, xbwp_rdy_q, xbwn_rdy_q, xbrp_rdy_q, xbrs_rdy_q;
  logic [1:0] lrom_rdy_q, lxb_rdy_q;
  always @(posedge clk_i) begin
    raw_rdy_q    <= raw_rdy;
    resp_rdy_q   <= resp_rdy;
    rom_rdy_q    <= rom_rdy;
    demux0_rdy_q <= demux0_rdy;
    sram_rdy_q   <= sram_rdy;
    demux1_rdy_q <= demux1_rdy;
    rslv_rdy_q   <= rslv_rdy;
    rmst_rdy_q   <= rmst_rdy;
    xbwp_rdy_q   <= xbwp_rdy;
    xbwn_rdy_q   <= xbwn_rdy;
    xbrp_rdy_q   <= xbrp_rdy;
    xbrs_rdy_q   <= xbrs_rdy;
    lrom_rdy_q   <= lrom_rdy;
    lxb_rdy_q    <= lxb_rdy;
  end

  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_ifu_nob_cpu_raw_rdy, !started_q || (raw_rdy == raw_rdy_q))
    `OCAH_FV_ASSERT_I(ast_ifu_nob_cpu_resp_rdy, !started_q || (resp_rdy == resp_rdy_q))
    `OCAH_FV_ASSERT_I(ast_ifu_nob_cpu_rom_b, !cpu_rom_port_i.b_valid && !cpu_demux0_i.b_valid)
    `OCAH_FV_ASSERT_I(ast_ifu_nob_cpu_rom_rdy,
        !started_q || ((rom_rdy == rom_rdy_q) && (demux0_rdy == demux0_rdy_q)))
    `OCAH_FV_ASSERT_I(ast_ifu_nob_cpu_sram_rdy,
        !started_q || ((sram_rdy == sram_rdy_q) && (demux1_rdy == demux1_rdy_q)))
    `OCAH_FV_ASSERT_I(ast_ifu_nob_remap_rdy,
        !started_q || ((rslv_rdy == rslv_rdy_q) && (rmst_rdy == rmst_rdy_q)))
    `OCAH_FV_ASSERT_I(ast_ifu_nob_xbw_rdy,
        !started_q || ((xbwp_rdy == xbwp_rdy_q) && (xbwn_rdy == xbwn_rdy_q)))
    `OCAH_FV_ASSERT_I(ast_ifu_nob_xbr_rdy,
        !started_q || ((xbrp_rdy == xbrp_rdy_q) && (xbrs_rdy == xbrs_rdy_q)))

    `OCAH_FV_ASSERT_I(tw_ifu_nob_ar_hs, !(ifu_ar_valid_i && cpu_raw_i.ar_ready))
    `OCAH_FV_ASSERT_I(tw_ifu_nob_raw_r, !cpu_raw_i.r_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_rom_r, !cpu_rom_port_i.r_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_sram_r, !xbr_slv0_i.r_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_rom_mem_b, !rom_mem_resp_i.b_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_lsu_rom_b, !lsu_rom_resp_i.b_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_sram_mem_b, !sram_rsp_i.b_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_lsu_xbar_b, !lsu_xbar_resp_i.b_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_lsu_rom_rdy, !started_q || (lrom_rdy == lrom_rdy_q))
    `OCAH_FV_ASSERT_I(tw_ifu_nob_lsu_xbar_rdy, !started_q || (lxb_rdy == lxb_rdy_q))

    `OCAH_FV_ASSERT_I(tw_ifu_b_valid_free, !cpu_raw_i.b_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_rom_bfree, !cpu_rom_port_i.b_valid)
    `OCAH_FV_ASSERT_I(tw_ifu_nob_xbr_bfree, !xbr_slv0_i.b_valid)
  end
  // verilog_format: on
`endif

endmodule : sep_ifu_nob_props
