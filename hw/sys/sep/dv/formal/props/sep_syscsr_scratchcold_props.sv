// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Write request order at the cold scratch register bank of sep_system_csr, with the helper
// invariants that make the claim inductive (sep_syscsr_scratchcold.sby, top
// sep_syscsr_scratchcold_sby_top). The bank
// (hw/sys/sep/regs/gen/sv/blocks/sep_scratch_reg.sv) sets axil_awvalid on an AW handshake and
// axil_wvalid on a W handshake (:95-103), clears both on a write dispatch (:90-94), and is ready
// for an AW or a W only when it holds none or dispatches in that cycle (:116-117).
// The axi_lite_demux in front of it (vendor/pulp-platform/axi/upstream/src/axi_lite_demux.sv)
// pushes the AW select into its W FIFO when it first offers the AW, then holds the offer in
// lock_aw_valid_q until the handshake (:245-273); it offers a W to the port at the head of the W
// FIFO only (:314-318). The W FIFO is common_cells cc_fifo (Depth MAX_TRANS = 16, no fall-through).
//
// slot_vld_q is an observer register of this module: bit s is 1 when W FIFO slot s holds an
// entry. It is set on an accepted push at the write pointer and cleared on an accepted pop at the
// read pointer (vendor/pulp-platform/common_cells/upstream/src/cc_fifo.sv:61-62, 77-99), and it
// resets with the FIFO on rst_ni. It reads design nets only; this module has no output, so
// nothing in the design depends on it.
//
// Every check runs in every cycle after the first edge that samples rst_ni low (seen_i).
// The ast task proves the eight labels below together. Let N be the number of valid slots that
// hold a cold-window select, P = [bank holds an AW without its W], L = [demux holds a locked AW
// to the cold window]. The three cold helpers together state N <= P + L.
//   ast_scrc_w_alone      axil_wvalid 1 with axil_awvalid 0 never occurs. The row
//                         sep_scratch_reg.sv:139 "axil_awvalid && axil_wvalid" [0 1] is this
//                         state in the dispatch branch, so the assert covers it.
//   hlp_scrc_fifo_ptr     W FIFO pointers agree with its count: count <= depth and
//                         write pointer = read pointer + count (mod depth) (cc_fifo.sv:77-106).
//   hlp_scrc_lock_cold    a locked AW to the cold window implies the bank holds an AW.
//   hlp_scrc_lock_valid   a locked AW implies the AW spill register still offers it.
//   hlp_scrc_slot_vld     slot s is valid exactly when it lies in [read pointer, read pointer +
//                         count) (mod depth).
//   hlp_scrc_cold_le0     P + L = 0 implies N = 0.
//   hlp_scrc_cold_le1     P + L <= 1 implies N <= 1.
//   hlp_scrc_cold_le2     N <= 2.
// Each tw_ twin must fail: its counterexample shows that a term of the labels above moves.
//   tw_scrc_w_valid       axil_wvalid rises: a W reaches the bank.
//   tw_scrc_aw_accept     a write dispatch clears both flags.
//   tw_scrc_w_late        a W handshake happens in a cycle with no AW handshake.
//   tw_scrc_cold_two      the W FIFO holds two cold-window selects at once.
//   tw_scrc_fifo_wrap     the W FIFO holds two or more entries with a nonzero read pointer.
//   tw_scrc_slot_cold     a valid slot other than slot 0 holds a cold-window select.
// Twin of the free-bank build (SCRC_FREE_BANK), where the bank request is free. It states the
// ast_ claim and must fail: without the demux a W reaches the bank with no AW.
//   tw_scrc_free_w_alone  same expression as ast_scrc_w_alone.

`include "ocah_fv_macros.svh"

module sep_syscsr_scratchcold_props #(
  parameter int unsigned DEPTH = 16,
  parameter int unsigned PTR_W = 4,
  parameter int unsigned CNT_W = 5,
  parameter int unsigned SEL_W = 4,
  parameter int unsigned COLD  = 6
) (
  input logic                             clk_i,
  input logic                             rst_ni,
  input logic                             seen_i,
  input logic                             awvalid_q_i,
  input logic                             wvalid_q_i,
  input logic                             aw_accept_i,
  input logic                             aw_hs_i,
  input logic                             w_hs_i,
  input logic                             w_push_i,
  input logic                             w_pop_i,
  input logic [PTR_W-1:0]                 w_rptr_i,
  input logic [PTR_W-1:0]                 w_wptr_i,
  input logic [CNT_W-1:0]                 w_cnt_i,
  input logic [DEPTH-1:0][SEL_W-1:0]      w_mem_i,
  input logic                             aw_lock_i,
  input logic                             aw_spill_valid_i,
  input logic [SEL_W-1:0]                 aw_sel_i
);

`ifdef FORMAL
  logic             w_alone_vec;
  logic             lock_cold;
  logic [PTR_W-1:0] slot;
  logic [CNT_W-1:0] cold_cnt;
  logic [1:0]       cold_pending;
  logic [DEPTH-1:0] slot_vld_q;
  logic [DEPTH-1:0] slot_in_win;
  logic [DEPTH-1:0] slot_cold;
  logic [DEPTH-1:0] cold_ge2;
  logic [DEPTH-1:0] cold_ge3;

  assign w_alone_vec  = seen_i && !awvalid_q_i && wvalid_q_i;
  assign lock_cold    = aw_lock_i && (aw_sel_i == SEL_W'(COLD));
  assign cold_pending = 2'(awvalid_q_i && !wvalid_q_i) + 2'(lock_cold);

  // Push and pop never address the same slot: a push needs count < depth and a pop needs
  // count > 0, so write pointer = read pointer would need count 0 and count depth at once.
  always_ff @(posedge clk_i or negedge rst_ni) begin
    if (!rst_ni) begin
      slot_vld_q <= '0;
    end else begin
      if (w_pop_i) slot_vld_q[w_rptr_i] <= 1'b0;
      if (w_push_i) slot_vld_q[w_wptr_i] <= 1'b1;
    end
  end

  always_comb begin
    for (int unsigned s = 0; s < DEPTH; s++) begin
      slot_in_win[s] = CNT_W'(PTR_W'(PTR_W'(s) - w_rptr_i)) < w_cnt_i;
      slot_cold[s]   = slot_vld_q[s] && (w_mem_i[s] == SEL_W'(COLD));
    end
  end
  // Nonzero when at least two, and at least three, bits of slot_cold are set.
  assign cold_ge2 = slot_cold & (slot_cold - 1'b1);
  assign cold_ge3 = cold_ge2 & (cold_ge2 - 1'b1);

  // Cold selects in the occupied slots, by the FIFO count: read by tw_scrc_cold_two only.
  always_comb begin
    cold_cnt = '0;
    slot     = '0;
    for (int unsigned k = 0; k < DEPTH; k++) begin
      slot = w_rptr_i + PTR_W'(k);
      if ((CNT_W'(k) < w_cnt_i) && (w_mem_i[slot] == SEL_W'(COLD))) begin
        cold_cnt = cold_cnt + 1'b1;
      end
    end
  end

  // verilog_format: off
  always_comb begin
    `OCAH_FV_ASSERT_I(ast_scrc_w_alone, !w_alone_vec)
    `OCAH_FV_ASSERT_I(hlp_scrc_fifo_ptr,
                      !seen_i || ((w_cnt_i <= CNT_W'(DEPTH)) &&
                                  (w_wptr_i == PTR_W'(w_rptr_i + w_cnt_i))))
    `OCAH_FV_ASSERT_I(hlp_scrc_lock_cold, !(seen_i && lock_cold && !awvalid_q_i))
    `OCAH_FV_ASSERT_I(hlp_scrc_lock_valid, !(seen_i && aw_lock_i && !aw_spill_valid_i))
    `OCAH_FV_ASSERT_I(hlp_scrc_slot_vld, !seen_i || (slot_vld_q == slot_in_win))
    `OCAH_FV_ASSERT_I(hlp_scrc_cold_le0, !(seen_i && (cold_pending == 2'd0) && |slot_cold))
    `OCAH_FV_ASSERT_I(hlp_scrc_cold_le1, !(seen_i && (cold_pending <= 2'd1) && |cold_ge2))
    `OCAH_FV_ASSERT_I(hlp_scrc_cold_le2, !(seen_i && |cold_ge3))

    `OCAH_FV_ASSERT_I(tw_scrc_w_valid, !(seen_i && wvalid_q_i))
    `OCAH_FV_ASSERT_I(tw_scrc_aw_accept, !(seen_i && aw_accept_i))
    `OCAH_FV_ASSERT_I(tw_scrc_w_late, !(seen_i && w_hs_i && !aw_hs_i))
    `OCAH_FV_ASSERT_I(tw_scrc_cold_two, !(seen_i && (cold_cnt == CNT_W'(2))))
    `OCAH_FV_ASSERT_I(tw_scrc_fifo_wrap,
                      !(seen_i && (w_cnt_i >= CNT_W'(2)) && (w_rptr_i != '0)))
    `OCAH_FV_ASSERT_I(tw_scrc_slot_cold, !(seen_i && |slot_cold[DEPTH-1:1]))

    `OCAH_FV_ASSERT_I(tw_scrc_free_w_alone, !w_alone_vec)
  end
  // verilog_format: on
`endif

endmodule : sep_syscsr_scratchcold_props
