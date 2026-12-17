// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_km_crc.sby: picorv32_pcpi_crc (hw/ip/key_manager/rtl/picorv32_pcpi_crc.sv),
// which holds the km_crc_engine instance of the coverage row (u_picorv32_pcpi_crc.u_km_crc_engine)
// and the active_q flop that gates its start_i (:100, :105). Neither module has a parameter;
// picorv32_wrapper.sv:297-308 connects the PCPI inputs to the PicoRV32 core, and here every
// input is free, a superset of what the core presents. rst_ni is low in the first cycle and free
// afterwards (OCAH_FV_INITIAL_RESET); that is the only assumption.

`include "ocah_fv_macros.svh"

module sep_km_crc_sby_top (
  input  logic        clk_i,
  input  logic        rst_ni,
  input  logic        pcpi_valid_i,
  input  logic [31:0] pcpi_insn_i,
  input  logic [31:0] pcpi_rs1_i,
  input  logic [31:0] pcpi_rs2_i,
  output logic        pcpi_wr_o,
  output logic [31:0] pcpi_rd_o,
  output logic        pcpi_wait_o,
  output logic        pcpi_ready_o
);

`ifdef FORMAL
  `OCAH_FV_INITIAL_RESET(clk_i, rst_ni)
`endif

  picorv32_pcpi_crc u_picorv32_pcpi_crc (
    .clk_i       (clk_i),
    .rst_ni      (rst_ni),
    .pcpi_valid_i(pcpi_valid_i),
    .pcpi_insn_i (pcpi_insn_i),
    .pcpi_rs1_i  (pcpi_rs1_i),
    .pcpi_rs2_i  (pcpi_rs2_i),
    .pcpi_wr_o   (pcpi_wr_o),
    .pcpi_rd_o   (pcpi_rd_o),
    .pcpi_wait_o (pcpi_wait_o),
    .pcpi_ready_o(pcpi_ready_o)
  );

  sep_km_crc_props u_sep_km_crc_props (
    .rst_ni   (rst_ni),
    .start_i  (u_picorv32_pcpi_crc.u_km_crc_engine.start_i),
    .busy_i   (u_picorv32_pcpi_crc.u_km_crc_engine.busy_o),
    .active_i (u_picorv32_pcpi_crc.active_q)
  );

endmodule : sep_km_crc_sby_top
