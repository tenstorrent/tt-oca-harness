// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_efuse_ctrl_reg.sby: efuse_interface_ctrl_reg alone, with the clock and
// reset connections of u_efuse_interface_ctrl_reg in hw/ip/efuse/rtl/efuse_interface_controller.sv
// (clk_i, rst_ni). The APB slave port and hwif_in are free inputs. In SEP the APB port comes from
// the eFuse APB endpoint mux behind prim_axi_lite_to_apb_single, and hwif_in from the eFuse
// controller; free inputs over-approximate both, so no APB protocol rule is assumed. Only
// assumption: rst_ni low in the first cycle.

`include "ocah_fv_macros.svh"

module sep_efuse_ctrl_reg_sby_top (
  input  logic                                              clk_i,
  input  logic                                              rst_ni,
  input  logic                                              psel_i,
  input  logic                                              penable_i,
  input  logic                                              pwrite_i,
  input  logic [2:0]                                        pprot_i,
  input  logic [9:0]                                        paddr_i,
  input  logic [31:0]                                       pwdata_i,
  input  logic [3:0]                                        pstrb_i,
  output logic                                              pready_o,
  output logic [31:0]                                       prdata_o,
  output logic                                              pslverr_o,
  input  efuse_interface_ctrl_reg_pkg::efuse_interface_ctrl__in_t hwif_in_i,
  output efuse_interface_ctrl_reg_pkg::efuse_interface_ctrl__out_t hwif_out_o
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)
`endif

  efuse_interface_ctrl_reg u_efuse_interface_ctrl_reg (
    .clk           (clk_i),
    .arst_n        (rst_ni),
    .s_apb_psel    (psel_i),
    .s_apb_penable (penable_i),
    .s_apb_pwrite  (pwrite_i),
    .s_apb_pprot   (pprot_i),
    .s_apb_paddr   (paddr_i),
    .s_apb_pwdata  (pwdata_i),
    .s_apb_pstrb   (pstrb_i),
    .s_apb_pready  (pready_o),
    .s_apb_prdata  (prdata_o),
    .s_apb_pslverr (pslverr_o),
    .hwif_in       (hwif_in_i),
    .hwif_out      (hwif_out_o)
  );

endmodule : sep_efuse_ctrl_reg_sby_top
