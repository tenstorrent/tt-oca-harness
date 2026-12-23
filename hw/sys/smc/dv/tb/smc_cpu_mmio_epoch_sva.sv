// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Reset-epoch rule of the SMC CPU cluster's MMIO port, bound into every
// smc_4core_cpu instance of the SMC and SMU benches. It watches the cluster
// side of u_mmio_axi_isolate: the requests the cluster issues and the
// responses it takes.
//
// Rule (SMC_MMIO_STALE_RESPONSE_AFTER_CLUSTER_RESET): a cluster-only reset
// (the uncore reset falling while the primary reset is high) makes every
// MMIO read and write the cluster had accepted and not yet seen answered
// stale. Once the uncore reset is released, no R or B beat for a stale
// transaction reaches the cluster. hw/sys/smc/doc/cpu.adoc, "CPU AXI
// Isolation", states the basis: each AXI port's axi_isolate "drains the
// outstanding transactions and holds the boundary at safe values before the
// reset is allowed to take effect", and a forced reset's flush "discards
// late responses" until isolation is released. A response that reaches the
// cluster after the release belongs to a request of an earlier reset epoch;
// the cluster's AXI bridge matches it to a request of the current epoch or to
// none.
//
// The rule grades every uncore reset fall with the primary reset high,
// whatever drives it: the RESET_CTRL drain path, the watchdog warm reset and
// the JTAG IC_RESET fuse and warm overrides. cpu.adoc, "Reset-Domain
// Crossing", states that the asynchronous warm-reset path does not wait for
// the drain, so a late response can complete a later access of the restarted
// cluster. It closes that path for the watchdog with the cold reset the
// platform must follow it with, and for the IC_RESET overrides with the
// override procedure of the programmer guide (dtp-programming.adoc, "IC_RESET
// Overrides": stop the SMC CPU accesses first, or assert the cool or cold
// override before releasing the fuse or warm override). A stale beat after an
// IC_RESET release therefore means the stimulus broke that order; the rule
// fails it so that a leaf cannot leave the cluster on another epoch's data.
//
// Same-ID responses return in request order (IHI 0022, transaction ordering),
// so per ID the stale transactions are answered before any current one: a
// beat on an ID with a stale count is a stale beat. The isolate keeps that
// order for its own SLVERR terminations: its axi_demux routes no request
// to the error responder while the request's ID has one pending downstream.
// A stale beat the cluster takes while the uncore reset is still asserted is
// not graded; it only retires the record.
//
// What clears the stale records: the primary reset, which resets
// u_mmio_axi_isolate (rst_isolate_ni) and every responder behind it, and the
// isolate flush of a force-mode RESET_TIMEOUT, which discards late responses
// until isolation is released (cpu.adoc, "Timeout Recovery"). Neither fires
// the rule. After a flush no record is kept, so a late beat that reaches the
// cluster after the isolation is released is not graded: cpu.adoc promises the
// discard only until then.
//
// Outputs for functional coverage, one clk_i pulse each:
//   cluster_rst_e_o      a cluster-only reset, with rd_inflight_o and
//                        wr_inflight_o telling whether reads or writes were
//                        outstanding at it;
//   rd_answered_e_o,     the first stale R beat, or B beat, the cluster takes
//   wr_answered_e_o      after the release, once per reset epoch;
//   rd_cleared_e_o,      the stale reads, or writes, of an epoch ending
//   wr_cleared_e_o       with no stale beat after the release: the primary
//                        reset falls with them recorded, the isolate flush
//                        discards them, or their beats all come back while
//                        the uncore reset is still asserted;
//   cleared_by_o         which of the three, valid with a cleared pulse:
//                        0 primary reset, 1 isolate flush, 2 before release.
// Each cluster-only reset prints an INFO-SMC-MMIO-EPOCH line with what it
// found in flight, and the final block prints CHK-SMC-MMIO-EPOCH with the
// counts, so a run shows whether the rule had anything to judge.
//
// The rule is an `OCAH_SVA_ASSERT: two-state and live on both simulators.
// CONVENTION: no declaration initializers on always_ff-driven variables.

`include "ocah_sva_macros.svh"

module smc_cpu_mmio_epoch_sva #(
  parameter int unsigned ID_WIDTH = 3
) (
  input  wire logic                clk_i,
  input  wire logic                rst_isolate_ni,
  input  wire logic                rst_uncore_ni,
  input  wire logic                isolate_flush_i,
  // Cluster side of u_mmio_axi_isolate.
  input  wire logic                ar_valid_i,
  input  wire logic                ar_ready_i,
  input  wire logic [ID_WIDTH-1:0] ar_id_i,
  input  wire logic                r_valid_i,
  input  wire logic                r_ready_i,
  input  wire logic [ID_WIDTH-1:0] r_id_i,
  input  wire logic                r_last_i,
  input  wire logic                aw_valid_i,
  input  wire logic                aw_ready_i,
  input  wire logic [ID_WIDTH-1:0] aw_id_i,
  input  wire logic                b_valid_i,
  input  wire logic                b_ready_i,
  input  wire logic [ID_WIDTH-1:0] b_id_i,
  output logic                     cluster_rst_e_o,
  output logic                     rd_inflight_o,
  output logic                     wr_inflight_o,
  output logic                     rd_answered_e_o,
  output logic                     wr_answered_e_o,
  output logic                     rd_cleared_e_o,
  output logic                     wr_cleared_e_o,
  output logic [1:0]               cleared_by_o
);

  localparam int unsigned NumIds = 1 << ID_WIDTH;
  localparam int unsigned CntW = 4;
  // cleared_by_o codes.
  localparam logic [1:0] ClearedByPrimary = 2'd0;
  localparam logic [1:0] ClearedByFlush = 2'd1;
  localparam logic [1:0] ClearedBeforeRelease = 2'd2;

  // Handshakes, two-state.
  wire ar_hs = (ar_valid_i === 1'b1) && (ar_ready_i === 1'b1);
  wire r_hs = (r_valid_i === 1'b1) && (r_ready_i === 1'b1);
  wire r_end = r_hs && (r_last_i === 1'b1);
  wire aw_hs = (aw_valid_i === 1'b1) && (aw_ready_i === 1'b1);
  wire b_hs = (b_valid_i === 1'b1) && (b_ready_i === 1'b1);
  wire uncore_released = (rst_uncore_ni === 1'b1);
  wire flush = (isolate_flush_i === 1'b1);

  // The uncore reset as the previous clk_i edge saw it; a fall is a
  // cluster-only reset when the primary reset is high (this block is not in
  // reset then).
  logic uncore_q;
  always_ff @(posedge clk_i or negedge rst_isolate_ni) begin
    if (!rst_isolate_ni) uncore_q <= 1'b0;
    else uncore_q <= uncore_released;
  end
  wire cluster_rst = (uncore_q === 1'b1) && !uncore_released;

  logic [CntW-1:0] cur_rd_q [NumIds];
  logic [CntW-1:0] cur_wr_q [NumIds];
  logic [CntW-1:0] stale_rd_q [NumIds];
  logic [CntW-1:0] stale_wr_q [NumIds];
  // One answered pulse per epoch and direction.
  logic rd_told_q, wr_told_q;

  wire r_stale = r_hs && (stale_rd_q[r_id_i] != '0);
  wire b_stale = b_hs && (stale_wr_q[b_id_i] != '0);

  logic any_cur_rd, any_cur_wr, any_stale_rd, any_stale_wr;
  always_comb begin
    any_cur_rd = 1'b0;
    any_cur_wr = 1'b0;
    any_stale_rd = 1'b0;
    any_stale_wr = 1'b0;
    for (int i = 0; i < NumIds; i++) begin
      any_cur_rd |= (cur_rd_q[i] != '0);
      any_cur_wr |= (cur_wr_q[i] != '0);
      any_stale_rd |= (stale_rd_q[i] != '0);
      any_stale_wr |= (stale_wr_q[i] != '0);
    end
  end

  function automatic logic [CntW-1:0] inc(input logic [CntW-1:0] v);
    return (v == '1) ? v : v + 1'b1;
  endfunction
  function automatic logic [CntW-1:0] dec(input logic [CntW-1:0] v);
    return (v == '0) ? v : v - 1'b1;
  endfunction

  always_ff @(posedge clk_i or negedge rst_isolate_ni) begin
    if (!rst_isolate_ni) begin
      for (int i = 0; i < NumIds; i++) begin
        cur_rd_q[i] <= '0;
        cur_wr_q[i] <= '0;
        stale_rd_q[i] <= '0;
        stale_wr_q[i] <= '0;
      end
      rd_told_q <= 1'b0;
      wr_told_q <= 1'b0;
    end else begin
      // Retire: a stale record first, as same-ID responses return in order.
      if (r_end) begin
        if (stale_rd_q[r_id_i] != '0) stale_rd_q[r_id_i] <= dec(stale_rd_q[r_id_i]);
        else cur_rd_q[r_id_i] <= dec(cur_rd_q[r_id_i]);
      end
      if (b_hs) begin
        if (stale_wr_q[b_id_i] != '0) stale_wr_q[b_id_i] <= dec(stale_wr_q[b_id_i]);
        else cur_wr_q[b_id_i] <= dec(cur_wr_q[b_id_i]);
      end
      if (ar_hs) cur_rd_q[ar_id_i] <= inc(cur_rd_q[ar_id_i]);
      if (aw_hs) cur_wr_q[aw_id_i] <= inc(cur_wr_q[aw_id_i]);
      if (r_stale && uncore_released) rd_told_q <= 1'b1;
      if (b_stale && uncore_released) wr_told_q <= 1'b1;
      // A cluster-only reset moves every outstanding transaction, a retire
      // or an issue on this edge included, to the stale records.
      if (cluster_rst) begin
        for (int i = 0; i < NumIds; i++) begin
          logic [CntW-1:0] c_rd, c_wr, s_rd, s_wr;
          c_rd = cur_rd_q[i];
          c_wr = cur_wr_q[i];
          s_rd = stale_rd_q[i];
          s_wr = stale_wr_q[i];
          if (r_end && (r_id_i == ID_WIDTH'(i))) begin
            if (s_rd != '0) s_rd = dec(s_rd);
            else c_rd = dec(c_rd);
          end
          if (b_hs && (b_id_i == ID_WIDTH'(i))) begin
            if (s_wr != '0) s_wr = dec(s_wr);
            else c_wr = dec(c_wr);
          end
          if (ar_hs && (ar_id_i == ID_WIDTH'(i))) c_rd = inc(c_rd);
          if (aw_hs && (aw_id_i == ID_WIDTH'(i))) c_wr = inc(c_wr);
          stale_rd_q[i] <= ((CntW + 1)'(s_rd) + (CntW + 1)'(c_rd) > (CntW + 1)'({CntW{1'b1}}))
                           ? '1 : s_rd + c_rd;
          stale_wr_q[i] <= ((CntW + 1)'(s_wr) + (CntW + 1)'(c_wr) > (CntW + 1)'({CntW{1'b1}}))
                           ? '1 : s_wr + c_wr;
          cur_rd_q[i] <= '0;
          cur_wr_q[i] <= '0;
        end
        rd_told_q <= 1'b0;
        wr_told_q <= 1'b0;
      end
      // The force-mode flush discards late responses until isolation is
      // released, as far as cpu.adoc promises: no stale record stays, and a
      // beat after the release is not graded.
      if (flush) begin
        for (int i = 0; i < NumIds; i++) begin
          stale_rd_q[i] <= '0;
          stale_wr_q[i] <= '0;
        end
      end
    end
  end

  // The rule. Disabled while the primary reset is low, as the isolate is.
  // It judges the beat one clk_i edge after the beat: a fire stops a Verilator
  // run, and the edge between lets the INFO line below and the coverage
  // sample of the beat's own edge land first.
  wire stale_after_release = (r_stale || b_stale) && uncore_released;
  logic stale_after_release_q;
  always_ff @(posedge clk_i or negedge rst_isolate_ni) begin
    if (!rst_isolate_ni) stale_after_release_q <= 1'b0;
    else stale_after_release_q <= stale_after_release;
  end
  `OCAH_SVA_ASSERT(SMC_MMIO_STALE_RESPONSE_AFTER_CLUSTER_RESET, !stale_after_release_q, clk_i,
                   !rst_isolate_ni)

  // Coverage events. The primary fall resets the records asynchronously, so
  // the cleared events read shadows the last clk_i edge with the primary high
  // left; the shadows themselves take no reset.
  logic stale_rd_sh_q, stale_wr_sh_q, primary_sh_q;
  always_ff @(posedge clk_i) begin
    primary_sh_q <= (rst_isolate_ni === 1'b1);
    if (rst_isolate_ni === 1'b1) begin
      stale_rd_sh_q <= any_stale_rd;
      stale_wr_sh_q <= any_stale_wr;
    end
  end
  wire primary_fall = (primary_sh_q === 1'b1) && (rst_isolate_ni !== 1'b1);

  // A stale record that empties with the primary high and no stale beat taken
  // after the release in this epoch: the isolate flush discarded it, or its
  // beats all came back while the uncore reset was still asserted.
  logic stale_rd_was_q, stale_wr_was_q, flush_was_q;
  always_ff @(posedge clk_i or negedge rst_isolate_ni) begin
    if (!rst_isolate_ni) begin
      stale_rd_was_q <= 1'b0;
      stale_wr_was_q <= 1'b0;
      flush_was_q <= 1'b0;
    end else begin
      stale_rd_was_q <= any_stale_rd;
      stale_wr_was_q <= any_stale_wr;
      flush_was_q <= flush;
    end
  end
  wire rd_dropped = (rst_isolate_ni === 1'b1) && stale_rd_was_q && !any_stale_rd
      && (rd_told_q !== 1'b1);
  wire wr_dropped = (rst_isolate_ni === 1'b1) && stale_wr_was_q && !any_stale_wr
      && (wr_told_q !== 1'b1);

  assign cluster_rst_e_o = cluster_rst && (rst_isolate_ni === 1'b1);
  assign rd_inflight_o = any_cur_rd;
  assign wr_inflight_o = any_cur_wr;
  assign rd_answered_e_o = r_stale && uncore_released && (rd_told_q !== 1'b1)
      && (rst_isolate_ni === 1'b1);
  assign wr_answered_e_o = b_stale && uncore_released && (wr_told_q !== 1'b1)
      && (rst_isolate_ni === 1'b1);
  assign rd_cleared_e_o = (primary_fall && (stale_rd_sh_q === 1'b1)) || rd_dropped;
  assign wr_cleared_e_o = (primary_fall && (stale_wr_sh_q === 1'b1)) || wr_dropped;
  assign cleared_by_o = primary_fall ? ClearedByPrimary
                      : (flush_was_q ? ClearedByFlush : ClearedBeforeRelease);

  // Non-vacuity counts, kept across every reset: an initial block zeroes
  // them, so the process that counts is a plain always, not always_ff.
  int unsigned n_cluster_rst, n_cluster_rst_busy, n_stale_beats_released, n_cleared;
  initial begin
    n_cluster_rst = 0;
    n_cluster_rst_busy = 0;
    n_stale_beats_released = 0;
    n_cleared = 0;
  end
  always @(posedge clk_i) begin
    if (cluster_rst_e_o) begin
      n_cluster_rst <= n_cluster_rst + 1;
      if (any_cur_rd || any_cur_wr) n_cluster_rst_busy <= n_cluster_rst_busy + 1;
      // One line per cluster-only reset, for a bench whose log does not show
      // the final block's output.
      // A format string is one literal: $write the head, $display the rest.
      $write("%0t: [%m] INFO-SMC-MMIO-EPOCH: cluster-only reset,", $time);
      $display(" in flight rd=%0b wr=%0b, already stale rd=%0b wr=%0b", any_cur_rd, any_cur_wr,
               any_stale_rd, any_stale_wr);
    end
    if (stale_after_release && (rst_isolate_ni === 1'b1)) begin
      n_stale_beats_released <= n_stale_beats_released + 1;
      $display("%0t: [%m] INFO-SMC-MMIO-EPOCH: stale %0s beat after release, id=%0d", $time,
               r_stale ? "R" : "B", r_stale ? r_id_i : b_id_i);
    end
    if (rd_cleared_e_o || wr_cleared_e_o) n_cleared <= n_cleared + 1;
    if (rd_answered_e_o) begin
      $display("%0t: [%m] INFO-SMC-MMIO-EPOCH: stale R beat after release", $time);
    end
    if (wr_answered_e_o) begin
      $display("%0t: [%m] INFO-SMC-MMIO-EPOCH: stale B beat after release", $time);
    end
    if (rd_cleared_e_o || wr_cleared_e_o) begin
      $display(
          "%0t: [%m] INFO-SMC-MMIO-EPOCH: stale records cleared by %0s, rd=%0b wr=%0b", $time,
          (cleared_by_o == ClearedByPrimary) ? "the primary reset" : (cleared_by_o == ClearedByFlush) ? "the isolate flush" : "responses before the release",
          rd_cleared_e_o, wr_cleared_e_o);
    end
  end

  final begin
    $write("CHK-SMC-MMIO-EPOCH: cluster_resets=%0d with_traffic=%0d", n_cluster_rst,
           n_cluster_rst_busy);
    $display(" stale_beats_after_release=%0d cleared=%0d", n_stale_beats_released, n_cleared);
  end

endmodule : smc_cpu_mmio_epoch_sva
