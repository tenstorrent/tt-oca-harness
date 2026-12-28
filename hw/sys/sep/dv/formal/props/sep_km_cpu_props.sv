// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// KM CPU peripheral-port claims (sep_km_cpu.sby, top sep_km_cpu_port_sby_top). The PicoRV32
// core holds mem_valid, mem_addr and mem_wstrb from the start of an access until mem_ready
// (vendor/tenstorrent/tt-picorv32/upstream/picorv32.sv:631-704). picorv32_axi_adapter drives
// bready = mem_valid && |mem_wstrb and rready = mem_valid && !mem_wstrb for the whole access and
// mem_ready = bvalid || rvalid (picorv32_axi_adapter.sv:52-66); picorv32_wrapper gives the
// adapter mem_valid only for a peripheral address (picorv32_wrapper.sv:318, 452). The crossbar
// forwards a B only after the W of its write has passed and an R only after its AR has passed
// (vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv:314-358, 398-444). So a response
// reaches the CPU only for the access in flight, while the core still holds it.
// Immediate asserts, checked in every cycle after the first full reset edge (seen_i).
//   ast_km_cpu_ready_periph  axi_adapter_mem_ready is never 1 without is_periph_addr
//                            (picorv32_wrapper.sv:470, row
//                            "is_periph_addr && axi_adapter_mem_ready" [0 1]).
//   ast_km_cpu_b_wait        b_valid is never 1 with b_ready 0 at the CPU master port
//                            (picorv32_wrapper.sv:711, row [1 0]).
//   ast_km_cpu_r_wait        r_valid is never 1 with r_ready 0 at the CPU master port
//                            (picorv32_wrapper.sv:730, row [1 0]).
// Each tw_ twin states that one term never moves and must fail.
//   tw_km_cpu_ready_seen     a peripheral response reaches the adapter.
//   tw_km_cpu_rom_access     the core accesses a non-peripheral address.
//   tw_km_cpu_b_hs           a B handshake occurs at the CPU master port.
//   tw_km_cpu_r_hs           an R handshake occurs at the CPU master port.
//   tw_km_cpu_irq_in         the core irq input bit 1 or 2 is 1; the wrapper ties both to 0, so
//                            this fails only when the script has freed the core irq input.
//   tw_km_cpu_irq_pend       irq_pending bit 1 or 2 rises while the same irq_mask bit was 1 in
//                            the cycle before. The core sets these bits itself only when the
//                            mask bit is 0 (picorv32.sv:1696, 1707, 1865, 2005, 2012, 2020); only
//                            next_irq_pending | irq (:1996) sets them under a mask, so this
//                            fails only when the core logic reads the freed irq net.

module sep_km_cpu_props (
  input logic       clk_i,
  input logic       seen_i,
  input logic       mem_valid_i,
  input logic       is_periph_i,
  input logic       adapter_ready_i,
  input logic       b_valid_i,
  input logic       b_ready_i,
  input logic       r_valid_i,
  input logic       r_ready_i,
  input logic [1:0] core_irq_i,
  input logic [1:0] irq_pending_i,
  input logic [1:0] irq_mask_i
);

  logic       vld_q = 1'b0;
  logic [1:0] pend_q = 2'b00;
  logic [1:0] mask_q = 2'b00;
  always @(posedge clk_i) begin
    vld_q  <= seen_i;
    pend_q <= irq_pending_i;
    mask_q <= irq_mask_i;
  end

  always_comb begin
    ast_km_cpu_ready_periph : assert (!seen_i || !(!is_periph_i && adapter_ready_i));
    ast_km_cpu_b_wait : assert (!seen_i || !(b_valid_i && !b_ready_i));
    ast_km_cpu_r_wait : assert (!seen_i || !(r_valid_i && !r_ready_i));

    tw_km_cpu_ready_seen : assert (!seen_i || !adapter_ready_i);
    tw_km_cpu_rom_access : assert (!seen_i || !(mem_valid_i && !is_periph_i));
    tw_km_cpu_b_hs : assert (!seen_i || !(b_valid_i && b_ready_i));
    tw_km_cpu_r_hs : assert (!seen_i || !(r_valid_i && r_ready_i));
    tw_km_cpu_irq_in : assert (!seen_i || core_irq_i == 2'b00);
    tw_km_cpu_irq_pend : assert (!vld_q || !(|(irq_pending_i & ~pend_q & mask_q)));
  end

endmodule : sep_km_cpu_props
