// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SMC cluster MMIO accesses in flight at a cluster-only reset that an
// IC_RESET override applies, and what becomes of them. The events come from
// smc_cpu_mmio_epoch_sva, which tb_wrapper_top.sv binds into the SMC's
// smc_4core_cpu; the reset kind comes from the SMU's IC_RESET override word
// jtag_smc_reset_ctrl.
//
// smu_smc_mmio_reset_cg: {kind, op, outcome}, 2 cells: fuse_rd_answered and
// fuse_rd_flushed.
//   kind    the warm or the fuse IC_RESET override held asserted (ovrd 1,
//           val 0) at the cluster-only reset, the uncore reset falling while
//           the primary reset is high;
//   op      a CPU MMIO read or write outstanding at that reset;
//   outcome answered after release (the first R or B beat for the stale
//           transaction reaching the cluster after the uncore reset rose,
//           which smc_cpu_mmio_epoch_sva also fails) or flushed by primary
//           (the primary reset asserting with the stale transaction still
//           unanswered).
// A reset with both ops in flight records each op apart. A reset with
// neither, or one no IC_RESET override of the two kinds applies, records
// nothing. The record of an op is the earliest reset that left it stale, and
// a later cluster-only reset before the outcome does not replace it.
//
// The cells no stimulus reaches are not bins. A warm-kind cell needs a CPU
// MMIO read outstanding at the warm leg's reset that no earlier fuse leg
// left stale: the owner runs the fuse leg first, and its stale boot fetches
// stay unanswered until the SEP scratch SRAM zeroing ends, after the warm
// leg at every JTAG period the bench draws. A write cell needs a CPU MMIO
// store from the cluster, which the all-zero SMC ROM does not issue. Every
// sample still prints INFO-SMU-SMC-MMIO-RESET-CG with its kind, op and
// outcome, a cell outside the two bins included.
//
// DISABLE CONVENTION, as in smu_rst_fcov: the gate is powergood, so the
// resets themselves stay observable. Every leaf samples; the owner is
// smu_ic_reset_smc_multi_domain_test.
//
// CONVENTION (see dtp_fcov.sv): no declaration initializers on
// always_ff-driven variables; declare wires before use. Every register
// carries a reset branch.

module smu_smc_mmio_reset_fcov (
  input wire clk_smc_i,
  input wire powergood_i,

  // IC_RESET override of the SMC fuse and warm resets (jtag_smc_reset_ctrl).
  input wire fuse_reset_n_ovrd_i,
  input wire fuse_reset_n_val_i,
  input wire warm_reset_n_ovrd_i,
  input wire warm_reset_n_val_i,

  // smc_cpu_mmio_epoch_sva events, one clk_smc_i pulse each.
  input wire cluster_rst_e_i,
  input wire rd_inflight_i,
  input wire wr_inflight_i,
  input wire rd_answered_e_i,
  input wire wr_answered_e_i,
  input wire rd_flushed_e_i,
  input wire wr_flushed_e_i
);

  localparam logic KindWarm = 1'b0;
  localparam logic KindFuse = 1'b1;
  localparam logic OpRd = 1'b0;
  localparam logic OpWr = 1'b1;
  localparam logic OutAnswered = 1'b0;
  localparam logic OutFlushed = 1'b1;

  wire not_powered = (powergood_i !== 1'b1);

  wire warm_held = (warm_reset_n_ovrd_i === 1'b1) && (warm_reset_n_val_i === 1'b0);
  wire fuse_held = (fuse_reset_n_ovrd_i === 1'b1) && (fuse_reset_n_val_i === 1'b0);
  // The IC_RESET register drives one domain at a time; both held is no kind.
  wire kind_known = warm_held ^ fuse_held;
  wire kind_now = fuse_held ? KindFuse : KindWarm;

  wire rst_e = (cluster_rst_e_i === 1'b1) && kind_known;
  wire rd_out_e = (rd_answered_e_i === 1'b1) || (rd_flushed_e_i === 1'b1);
  wire wr_out_e = (wr_answered_e_i === 1'b1) || (wr_flushed_e_i === 1'b1);
  wire rd_outcome = (rd_answered_e_i === 1'b1) ? OutAnswered : OutFlushed;
  wire wr_outcome = (wr_answered_e_i === 1'b1) ? OutAnswered : OutFlushed;

  logic rd_rec_q, wr_rec_q;
  logic rd_kind_q, wr_kind_q;
  always_ff @(posedge clk_smc_i) begin
    if (not_powered) begin
      rd_rec_q <= 1'b0;
      wr_rec_q <= 1'b0;
      rd_kind_q <= KindWarm;
      wr_kind_q <= KindWarm;
    end else begin
      if (rd_out_e) begin
        rd_rec_q <= 1'b0;
      end else if (rst_e && (rd_inflight_i === 1'b1) && (rd_rec_q !== 1'b1)) begin
        rd_rec_q <= 1'b1;
        rd_kind_q <= kind_now;
      end
      if (wr_out_e) begin
        wr_rec_q <= 1'b0;
      end else if (rst_e && (wr_inflight_i === 1'b1) && (wr_rec_q !== 1'b1)) begin
        wr_rec_q <= 1'b1;
        wr_kind_q <= kind_now;
      end
    end
  end

  covergroup smu_smc_mmio_reset_cg with function sample (
      logic kind, logic op, logic outcome
  );
    option.per_instance = 1;
    // The two cells today's stimulus reaches; see the header for the others.
    cp_kind_op_outcome: coverpoint {kind, op, outcome} {
      bins fuse_rd_answered = {3'b100};
      bins fuse_rd_flushed = {3'b101};
    }
  endgroup

  smu_smc_mmio_reset_cg u_cg_smc_mmio_reset = new();

  always_ff @(posedge clk_smc_i) begin
    if (!not_powered) begin
      if (rd_out_e && (rd_rec_q === 1'b1)) begin
        u_cg_smc_mmio_reset.sample(rd_kind_q, OpRd, rd_outcome);
        $display("%0t: [%m] INFO-SMU-SMC-MMIO-RESET-CG: kind=%0s op=rd outcome=%0s", $time,
                 (rd_kind_q == KindFuse) ? "fuse" : "warm",
                 (rd_outcome == OutFlushed) ? "flushed" : "answered");
      end
      if (wr_out_e && (wr_rec_q === 1'b1)) begin
        u_cg_smc_mmio_reset.sample(wr_kind_q, OpWr, wr_outcome);
        $display("%0t: [%m] INFO-SMU-SMC-MMIO-RESET-CG: kind=%0s op=wr outcome=%0s", $time,
                 (wr_kind_q == KindFuse) ? "fuse" : "warm",
                 (wr_outcome == OutFlushed) ? "flushed" : "answered");
      end
    end
  end

endmodule : smu_smc_mmio_reset_fcov
