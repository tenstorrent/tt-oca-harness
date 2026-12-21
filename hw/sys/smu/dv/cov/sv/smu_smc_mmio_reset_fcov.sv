// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SMC cluster MMIO accesses in flight at a cluster-only reset that an
// IC_RESET override applies, and how they end. The events come from
// smc_cpu_mmio_epoch_sva, which tb_wrapper_top.sv binds into the SMC's
// smc_4core_cpu; the reset kind comes from the SMU's IC_RESET override word
// jtag_smc_reset_ctrl.
//
// A record opens when the uncore reset falls with the primary reset high,
// the warm or the fuse IC_RESET override held asserted (ovrd 1, val 0), and
// a CPU MMIO read or write outstanding. It closes at the outcome:
//   no stale response  the stale transactions end with no R or B beat of
//                      theirs reaching the cluster after the uncore reset
//                      rose (the primary reset clears them, the isolate flush
//                      discards them until isolation is released, or their
//                      beats all return before the release);
//   answered           the first stale beat reaches the cluster after the
//                      release, the event smc_cpu_mmio_epoch_sva fails on.
// A reset with both ops in flight opens a record for each op. A reset with
// neither, or one no IC_RESET override of the two kinds applies, opens
// none. A record keeps the earliest reset that left its op stale; a later
// cluster-only reset before the outcome does not replace it.
//
// smu_smc_mmio_reset_cg: {kind, op, outcome}, sampled at a no-stale-response
// outcome, two goal cells: fuse_rd_no_stale_response and
// warm_rd_no_stale_response. The answered outcome is
// not sampled: the check fails on it, so it is no goal. Every outcome, the
// answered one included, prints INFO-SMU-SMC-MMIO-RESET-CG with the kind, the
// op, the outcome and, for no stale response, the mechanism.
//
// Cells no stimulus reaches are not bins. The owner asserts the cool override
// before it releases the fuse or the warm override (dtp-programming.adoc,
// "IC_RESET Overrides"), so the cool leg's primary reset clears the reads each
// of the two legs leaves stale, and the harts fetch again before the next leg:
// both read cells are reached. A write cell needs a CPU MMIO store from the
// cluster, which the all-zero SMC ROM does not issue.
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
  input wire       cluster_rst_e_i,
  input wire       rd_inflight_i,
  input wire       wr_inflight_i,
  input wire       rd_answered_e_i,
  input wire       wr_answered_e_i,
  input wire       rd_cleared_e_i,
  input wire       wr_cleared_e_i,
  // 0 primary reset, 1 isolate flush, 2 before release; valid with a cleared
  // pulse.
  input wire [1:0] cleared_by_i
);

  localparam logic KindWarm = 1'b0;
  localparam logic KindFuse = 1'b1;
  localparam logic OpRd = 1'b0;
  localparam logic OpWr = 1'b1;
  localparam logic OutNoStaleResponse = 1'b1;

  wire not_powered = (powergood_i !== 1'b1);

  wire warm_held = (warm_reset_n_ovrd_i === 1'b1) && (warm_reset_n_val_i === 1'b0);
  wire fuse_held = (fuse_reset_n_ovrd_i === 1'b1) && (fuse_reset_n_val_i === 1'b0);
  // The IC_RESET register drives one domain at a time; both held is no kind.
  wire kind_known = warm_held ^ fuse_held;
  wire kind_now = fuse_held ? KindFuse : KindWarm;

  wire rst_e = (cluster_rst_e_i === 1'b1) && kind_known;
  wire rd_ans_e = (rd_answered_e_i === 1'b1);
  wire wr_ans_e = (wr_answered_e_i === 1'b1);
  wire rd_clr_e = (rd_cleared_e_i === 1'b1);
  wire wr_clr_e = (wr_cleared_e_i === 1'b1);
  wire rd_out_e = rd_ans_e || rd_clr_e;
  wire wr_out_e = wr_ans_e || wr_clr_e;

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

  covergroup smu_smc_mmio_reset_cg with function sample (logic kind, logic op, logic outcome);
    option.per_instance = 1;
    cp_kind_op_outcome: coverpoint {
      kind, op, outcome
    } {
      // {kind fuse, op rd, outcome no stale response}.
      bins fuse_rd_no_stale_response = {3'b101};
      // {kind warm, op rd, outcome no stale response}.
      bins warm_rd_no_stale_response = {3'b001};
    }
  endgroup

  smu_smc_mmio_reset_cg u_cg_smc_mmio_reset = new();

  function automatic string mech_name(input logic [1:0] code);
    case (code)
      2'd0: return "primary_reset";
      2'd1: return "isolate_flush";
      default: return "before_release";
    endcase
  endfunction

  always_ff @(posedge clk_smc_i) begin
    if (!not_powered) begin
      if (rd_out_e && (rd_rec_q === 1'b1)) begin
        if (rd_clr_e) begin
          u_cg_smc_mmio_reset.sample(rd_kind_q, OpRd, OutNoStaleResponse);
          // A format string is one literal: $write the head, $display the rest.
          $write("%0t: [%m] INFO-SMU-SMC-MMIO-RESET-CG: kind=%0s op=rd", $time,
                 (rd_kind_q == KindFuse) ? "fuse" : "warm");
          $display(" outcome=no_stale_response by=%0s", mech_name(cleared_by_i));
        end else begin
          $display("%0t: [%m] INFO-SMU-SMC-MMIO-RESET-CG: kind=%0s op=rd outcome=answered", $time,
                   (rd_kind_q == KindFuse) ? "fuse" : "warm");
        end
      end
      if (wr_out_e && (wr_rec_q === 1'b1)) begin
        if (wr_clr_e) begin
          u_cg_smc_mmio_reset.sample(wr_kind_q, OpWr, OutNoStaleResponse);
          // A format string is one literal: $write the head, $display the rest.
          $write("%0t: [%m] INFO-SMU-SMC-MMIO-RESET-CG: kind=%0s op=wr", $time,
                 (wr_kind_q == KindFuse) ? "fuse" : "warm");
          $display(" outcome=no_stale_response by=%0s", mech_name(cleared_by_i));
        end else begin
          $display("%0t: [%m] INFO-SMU-SMC-MMIO-RESET-CG: kind=%0s op=wr outcome=answered", $time,
                   (wr_kind_q == KindFuse) ? "fuse" : "warm");
        end
      end
    end
  end

endmodule : smu_smc_mmio_reset_fcov
