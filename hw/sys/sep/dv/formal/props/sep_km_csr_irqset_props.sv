// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// km_csr IRQ_SET claim on the Key Manager CPU path (sep_km_csr_irqset.sby, top
// sep_km_csr_irqset_sby_top). The IRQ_SET fields are singlepulse: a field is 1 only in the cycle
// after a software write that sets it, and its next value is 0 otherwise
// (hw/ip/key_manager/regs/gen/sv/km_csr_reg.sv:2270-2581, "singlepulse clears back to 0"). A field
// is therefore 1 during an IRQ_SET write only if two writes are dispatched in consecutive cycles,
// which the KM CPU cannot issue: it holds one access until its response
// (vendor/tenstorrent/tt-picorv32/upstream/picorv32_axi_adapter.sv:52-86, picorv32.sv:631-704),
// and the register block buffers the response for at least one cycle after the dispatch
// (km_csr_reg.sv:163-216).
// Immediate asserts, checked in every cycle after the first full reset edge (seen_i).
//   ast_km_cpu_csr_irqset_held  no IRQ_SET field is 1 while IRQ_SET is written
//                               (decoded_reg_strb.IRQ_SET && decoded_req_is_wr). Rows: each of
//                               the 12 fields at km_csr_reg.sv:2277, 2303, 2329, 2355, 2381, 2407,
//                               2433, 2459, 2485, 2511, 2537, 2563, the full term [1 0] and the
//                               "value & ~biten" term [1 0] and [1 1].
// Each tw_ twin states that one signal never moves and must fail.
//   tw_km_cpu_csr_irqset_wr     IRQ_SET is written.
//   tw_km_cpu_csr_irqset_val    an IRQ_SET field is 1.
//   tw_kmcp_seen                the reset guard rst_seen opens.
//   tw_kmcp_irq_line            PicoRV32 irq[1] is 1 (the input is free in this model).
//   tw_kmcp_irq_pend            the core's irq_pending[1] rises while irq_mask[1] was 1 in the
//                               cycle before. The core sets this bit itself only when the mask
//                               bit is 0 (picorv32.sv:1696, 1707, 1865, 2005, 2012, 2020); only
//                               next_irq_pending | irq (:1996) sets it under a mask, so this
//                               fails only when the core logic reads the freed irq net.

module sep_km_csr_irqset_props (
  input logic        clk_i,
  input logic        seen_i,
  input logic        irq_set_wr_i,
  input logic [11:0] irq_set_i,
  input logic        irq1_i,
  input logic        irq_pend1_i,
  input logic        irq_mask1_i
);

  logic vld_q = 1'b0;
  logic pend_q = 1'b0;
  logic mask_q = 1'b0;
  always @(posedge clk_i) begin
    vld_q  <= seen_i;
    pend_q <= irq_pend1_i;
    mask_q <= irq_mask1_i;
  end

  always_comb begin
    ast_km_cpu_csr_irqset_held : assert (!seen_i || !(irq_set_wr_i && |irq_set_i));

    tw_km_cpu_csr_irqset_wr : assert (!seen_i || !irq_set_wr_i);
    tw_km_cpu_csr_irqset_val : assert (!seen_i || !(|irq_set_i));
    tw_kmcp_seen : assert (!seen_i);
    tw_kmcp_irq_line : assert (!seen_i || !irq1_i);
    tw_kmcp_irq_pend : assert (!vld_q || !(irq_pend1_i && !pend_q && mask_q));
  end

endmodule : sep_km_csr_irqset_props
