// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_sram_ecc_wb.sby: the SEP scratch SRAM memory_interface with the parameters
// and connections of u_sram_memory_interface in hw/sys/sep/rtl/sep.sv:740-757,
// :762 and :765 (ENABLE_ECC 1,
// READ_FLOP_STAGES 0, the sep.sv:26 default of SRAM_READ_FLOP_STAGES, INIT_WORDS SEP_SRAM_WORDS,
// the CSR port tied to '0). The AXI memory request and the macro read data are free inputs.
// sep_sram_ecc_wb.sby cuts u_mi.init_active_q, so the reset zeroing of SEP_SRAM_WORDS words can end
// at any step; the claims do not read it.
// rst_ni is free in every cycle. No assumption. rst_seen is set at the first clock edge that
// samples rst_ni low: after that edge every flop with a reset has its reset value. Each check runs
// from then on.

module sep_sram_ecc_wb_sby_top (
  input  logic                               clk_i,
  input  logic                               rst_ni,
  input  sep_pkg::sep_32_64_6_12_axi_req_t   mem_axi_req_i,
  output sep_pkg::sep_32_64_6_12_axi_resp_t  mem_axi_resp_o,
  output sep_pkg::sep_sram_req_t             mem_req_o,
  input  sep_pkg::sep_sram_rsp_t             mem_rsp_i
);

  logic rst_seen = 1'b0;
  always @(posedge clk_i) if (!rst_ni) rst_seen <= 1'b1;

  memory_interface #(
    .MEM_ADDR_WIDTH   (sep_pkg::SEP_MEM_ADDR_WIDTH),
    .MEM_DATA_WIDTH   (sep_pkg::SEP_MEM_DATA_WIDTH),
    .MEM_ID_WIDTH     (sep_pkg::SEP_32_64_6_12_ID_WIDTH),
    .mem_req_t        (sep_pkg::sep_sram_req_t),
    .mem_rsp_t        (sep_pkg::sep_sram_rsp_t),
    .READ_FLOP_STAGES (0),
    .ENABLE_ECC       (1'b1),
    .INIT_WORDS       (sep_pkg::SEP_SRAM_WORDS),
    .mem_axi_req_t    (sep_pkg::sep_32_64_6_12_axi_req_t),
    .mem_axi_resp_t   (sep_pkg::sep_32_64_6_12_axi_resp_t),
    .CSR_ADDR_WIDTH   (sep_pkg::SEP_32_64_6_12_ADDR_WIDTH),
    .CSR_DATA_WIDTH   (sep_pkg::SEP_32_64_6_12_DATA_WIDTH),
    .csr_axil_req_t   (sep_pkg::sep_axilite_xbar_req_t),
    .csr_axil_resp_t  (sep_pkg::sep_axilite_xbar_resp_t),
    .CSR_BASE_ADDR    (32'h0),
    .MEM_BASE_ADDR    (32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR))
  ) u_mi (
    .clk_i                     (clk_i),
    .rst_ni                    (rst_ni),
    .mem_axi_req_i             (mem_axi_req_i),
    .mem_axi_resp_o            (mem_axi_resp_o),
    .csr_in_axil_req_i         ('0),
    .csr_in_axil_resp_o        (),
    .csr_out_axil_req_o        (),
    .csr_out_axil_resp_i       ('0),
    .mem_req_o                 (mem_req_o),
    .mem_rsp_i                 (mem_rsp_i),
    .busy_o                    (),
    .rdata_correctable_err_o   (),
    .rdata_uncorrectable_err_o (),
    .init_done_o               ()
  );

  sep_sram_ecc_wb_props u_props (
    .seen_i         (rst_seen),
    .owes_rsp_i     (u_mi.macro_access_returned.owes_axi_rsp),
    .checks_rdata_i (u_mi.macro_access_returned.checks_rdata),
    .is_rmw_i       (u_mi.macro_access_returned.is_rmw),
    .correctable_i  (u_mi.macro_rdata_correctable),
    .uncorrect_i    (u_mi.macro_rdata_uncorrectable),
    .later_write_i  (u_mi.later_write_to_returned_word)
  );

endmodule : sep_sram_ecc_wb_sby_top
