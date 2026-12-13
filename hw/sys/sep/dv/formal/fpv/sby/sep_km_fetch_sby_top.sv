// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Formal top for sep_km_fetch.sby: picorv32 (vendor/tenstorrent/tt-picorv32/upstream/picorv32.sv)
// with the parameters of u_picorv32 in hw/ip/key_manager/rtl/picorv32_wrapper.sv.
// LATCHED_MEM_RDATA is 1: sep_wrapper and sep default KM_LATCHED_MEM_RDATA to 1, the DV top does
// not override it, and sep, sep_crypto and key_manager pass it down unchanged. MASKED_IRQ,
// LATCHED_IRQ, PROGADDR_RESET and STACKADDR are the wrapper localparams.
// Every core input is free: mem_ready, mem_rdata, the PCPI response, irq and irq_entry_addr_i.
// resetn is low in the first cycle and free afterwards (OCAH_FV_INITIAL_RESET); that is the only
// assumption. The core resets synchronously (picorv32.sv:632-636), so rst_seen marks the cycles
// after the first reset edge. mem_instr and mem_wstrb have no reset value.
// This top is read without FORMAL: picorv32.sv:2183-2250 holds a FORMAL block that uses
// $initstate, which the slang front end rejects. The reset assumption below is the expansion of
// OCAH_FV_INITIAL_RESET (hw/common/assert/ocah_fv_macros.svh), written out for that reason.

module sep_km_fetch_sby_top (
  input  logic        clk,
  input  logic        resetn,
  input  logic        mem_ready,
  input  logic [31:0] mem_rdata,
  input  logic        pcpi_wr,
  input  logic [31:0] pcpi_rd,
  input  logic        pcpi_wait,
  input  logic        pcpi_ready,
  input  logic [31:0] irq,
  input  logic [31:0] irq_entry_addr_i,
  output logic        trap,
  output logic        mem_valid,
  output logic        mem_instr,
  output logic [31:0] mem_addr,
  output logic [31:0] mem_wdata,
  output logic [3:0]  mem_wstrb,
  output logic [3:0]  mem_rstrb,
  output logic        mem_la_read,
  output logic        mem_la_write,
  output logic [31:0] mem_la_addr,
  output logic [31:0] mem_la_wdata,
  output logic [3:0]  mem_la_wstrb,
  output logic [3:0]  mem_la_rstrb,
  output logic        pcpi_valid,
  output logic [31:0] pcpi_insn,
  output logic [31:0] pcpi_rs1,
  output logic [31:0] pcpi_rs2,
  output logic [31:0] eoi,
  output logic        trace_valid,
  output logic [35:0] trace_data
);

  logic ocah_fv_first_cycle_q = 1'b1;
  always @(posedge clk) ocah_fv_first_cycle_q <= 1'b0;
  asm_initial_reset :
  assume property (@(posedge clk) !ocah_fv_first_cycle_q || !resetn);

  logic rst_seen = 1'b0;
  always @(posedge clk) if (!resetn) rst_seen <= 1'b1;

  picorv32 #(
    .ENABLE_COUNTERS     (1'b0),
    .ENABLE_COUNTERS64   (1'b0),
    .ENABLE_REGS_16_31   (1'b0),
    .ENABLE_REGS_DUALPORT(1'b0),
    .LATCHED_MEM_RDATA   (1'b1),
    .TWO_STAGE_SHIFT     (1'b1),
    .BARREL_SHIFTER      (1'b0),
    .TWO_CYCLE_COMPARE   (1'b0),
    .TWO_CYCLE_ALU       (1'b0),
    .COMPRESSED_ISA      (1'b1),
    .CATCH_MISALIGN      (1'b1),
    .CATCH_ILLINSN       (1'b1),
    .ENABLE_PCPI         (1'b1),
    .ENABLE_MUL          (1'b1),
    .ENABLE_FAST_MUL     (1'b0),
    .ENABLE_DIV          (1'b1),
    .ENABLE_IRQ          (1'b1),
    .ENABLE_IRQ_QREGS    (1'b1),
    .ENABLE_IRQ_TIMER    (1'b0),
    .ENABLE_TRACE        (1'b0),
    .REGS_INIT_ZERO      (1'b0),
    .MASKED_IRQ          (32'hFFFF_FFC0),
    .LATCHED_IRQ         (32'h0000_0007),
    .PROGADDR_RESET      (km_intf_pkg::RomBaseAddr),
    .STACKADDR           (km_intf_pkg::SramEndAddr - 3)
  ) u_picorv32 (
    .clk             (clk),
    .resetn          (resetn),
    .trap            (trap),
    .mem_valid       (mem_valid),
    .mem_instr       (mem_instr),
    .mem_ready       (mem_ready),
    .mem_addr        (mem_addr),
    .mem_wdata       (mem_wdata),
    .mem_wstrb       (mem_wstrb),
    .mem_rstrb       (mem_rstrb),
    .mem_rdata       (mem_rdata),
    .mem_la_read     (mem_la_read),
    .mem_la_write    (mem_la_write),
    .mem_la_addr     (mem_la_addr),
    .mem_la_wdata    (mem_la_wdata),
    .mem_la_wstrb    (mem_la_wstrb),
    .mem_la_rstrb    (mem_la_rstrb),
    .pcpi_valid      (pcpi_valid),
    .pcpi_insn       (pcpi_insn),
    .pcpi_rs1        (pcpi_rs1),
    .pcpi_rs2        (pcpi_rs2),
    .pcpi_wr         (pcpi_wr),
    .pcpi_rd         (pcpi_rd),
    .pcpi_wait       (pcpi_wait),
    .pcpi_ready      (pcpi_ready),
    .irq             (irq),
    .irq_entry_addr_i(irq_entry_addr_i),
    .eoi             (eoi),
    .trace_valid     (trace_valid),
    .trace_data      (trace_data)
  );

  sep_km_fetch_props u_sep_km_fetch_props (
    .rst_seen_i  (rst_seen),
    .mem_valid_i (mem_valid),
    .mem_instr_i (mem_instr),
    .mem_wstrb_i (mem_wstrb)
  );

endmodule : sep_km_fetch_sby_top
