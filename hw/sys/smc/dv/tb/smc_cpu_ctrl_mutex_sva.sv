// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// CPU_CTRL.MUTEX[i] grant rule, graded on every clk_smc_i edge of every single-instance run.
//
// cpu_ctrl.rdl, MUTEX: "Reads will attempt to acquire mutex, 1 on success. If the mutex is
// already acquired, the read will return 0. To release the mutex, write any value to the
// register." A read of any size acquires; only a read that includes byte 0 sees the 1 at its
// initiator. This module therefore grades at the AXI-Lite port of the cpu_ctrl register block,
// where every read returns the whole 64-bit word and bit 0 is the grant.
//
// Order: the register block answers reads and writes from one in-order response buffer, so the
// order of its R and B beats is the order in which it decoded the requests, which is the order in
// which the lock sees them. The AR and AW addresses are queued at their handshakes and taken off
// at the R and B handshakes of the same direction.
//
// The rules: an R beat of MUTEX[i] with bit 0 set is a grant; MUTEX[i] is held from a grant
// until the next B beat of a write to MUTEX[i], and free after reset.
//   SMC_MUTEX_ONE_GRANT_PER_RELEASE: no grant of a held MUTEX[i]. Two grants with no release
//   between them fail it, whatever their managers, IDs or spacing.
//   SMC_MUTEX_GRANT_WHEN_FREE: an R beat of a free MUTEX[i] is a grant. A read that answers 0
//   after a release, or from reset, with no grant since fails it (a lock left taken by nobody).
//
// Bookkeeping checks: an address queue that would overflow, and an R or B beat with nothing
// queued, fail the run (SMC_MUTEX_SVA_QUEUE); the grant rule would otherwise read the wrong
// address.
//
// Non-vacuity: the final block prints CHK-MUTEX-SVA with the grants, releases and refusals (reads
// of a held MUTEX[i], the case that arms SMC_MUTEX_ONE_GRANT_PER_RELEASE) graded per mutex.
// +smc_mutex_sva_need_grant_release fails a run that graded no grant, no release or no refusal; a
// run without it that touches no mutex passes.
//
// Clock and disable: clk_smc_i; disabled while rst_primary_ni (the reset of the register block,
// whose MUTEX fields are the locks, and of the crossbar in front of it) is low or en_i is low.
// en_i is the bench's checker enable; while it is low the held state still follows the port, but
// no beat is graded or counted.

`include "ocah_sva_macros.svh"

module smc_cpu_ctrl_mutex_sva #(
  parameter int unsigned NUM_MUTEX  = 4,
  parameter logic [11:0] MUTEX_BASE = 12'h240,
  parameter int unsigned QDEPTH     = 4
) (
  input wire logic        clk_smc_i,
  input wire logic        rst_primary_ni,
  input wire logic        en_i,
  // AXI-Lite port of the cpu_ctrl register block.
  input wire logic        ar_valid_i,
  input wire logic        ar_ready_i,
  input wire logic [11:0] ar_addr_i,
  input wire logic        aw_valid_i,
  input wire logic        aw_ready_i,
  input wire logic [11:0] aw_addr_i,
  input wire logic        r_valid_i,
  input wire logic        r_ready_i,
  input wire logic        r_data0_i,
  input wire logic        b_valid_i,
  input wire logic        b_ready_i
);

  localparam int unsigned PtrW = $clog2(QDEPTH);

  wire ar_hs = ar_valid_i && ar_ready_i;
  wire aw_hs = aw_valid_i && aw_ready_i;
  wire r_hs  = r_valid_i && r_ready_i;
  wire b_hs  = b_valid_i && b_ready_i;
  wire off   = !rst_primary_ni || !en_i;

  logic [11:0] ar_q[QDEPTH];
  logic [11:0] aw_q[QDEPTH];
  logic [PtrW:0] ar_wp, ar_rp, aw_wp, aw_rp;

  wire [PtrW:0]  ar_fill = ar_wp - ar_rp;
  wire [PtrW:0]  aw_fill = aw_wp - aw_rp;
  wire [11:0]  r_addr  = ar_q[ar_rp[PtrW-1:0]];
  wire [11:0]  b_addr  = aw_q[aw_rp[PtrW-1:0]];

  logic [NUM_MUTEX-1:0] held;
  wire  [NUM_MUTEX-1:0] r_is_mutex;
  wire  [NUM_MUTEX-1:0] b_is_mutex;
  wire  [NUM_MUTEX-1:0] grant;
  wire  [NUM_MUTEX-1:0] second_grant;
  wire  [NUM_MUTEX-1:0] free_refused;

  for (genvar i = 0; i < NUM_MUTEX; i++) begin : g_decode
    assign r_is_mutex[i] = r_hs && (ar_fill != '0)
                           && (r_addr[11:3] == (MUTEX_BASE[11:3] + 9'(i)));
    assign b_is_mutex[i] = b_hs && (aw_fill != '0)
                           && (b_addr[11:3] == (MUTEX_BASE[11:3] + 9'(i)));
    assign grant[i] = r_is_mutex[i] && r_data0_i;
    assign second_grant[i] = grant[i] && held[i];
    assign free_refused[i] = r_is_mutex[i] && !r_data0_i && !held[i];
  end

  int unsigned grants[NUM_MUTEX];
  int unsigned releases[NUM_MUTEX];
  int unsigned refusals[NUM_MUTEX];

  always_ff @(posedge clk_smc_i or negedge rst_primary_ni) begin
    if (!rst_primary_ni) begin
      ar_wp <= '0;
      ar_rp <= '0;
      aw_wp <= '0;
      aw_rp <= '0;
      held  <= '0;
    end else begin
      if (ar_hs) begin
        ar_q[ar_wp[PtrW-1:0]] <= ar_addr_i;
        ar_wp <= ar_wp + 1'b1;
      end
      if (aw_hs) begin
        aw_q[aw_wp[PtrW-1:0]] <= aw_addr_i;
        aw_wp <= aw_wp + 1'b1;
      end
      if (r_hs && ar_fill != '0) ar_rp <= ar_rp + 1'b1;
      if (b_hs && aw_fill != '0) aw_rp <= aw_rp + 1'b1;
      for (int i = 0; i < NUM_MUTEX; i++) begin
        if (b_is_mutex[i]) begin
          held[i] <= 1'b0;
          if (en_i) releases[i] <= releases[i] + 1;
        end else if (grant[i]) begin
          held[i] <= 1'b1;
          if (en_i) grants[i] <= grants[i] + 1;
        end else if (r_is_mutex[i] && held[i]) begin
          if (en_i) refusals[i] <= refusals[i] + 1;
        end
      end
    end
  end

  for (genvar i = 0; i < NUM_MUTEX; i++) begin : g_mutex
    `OCAH_SVA_ASSERT(SMC_MUTEX_ONE_GRANT_PER_RELEASE, !second_grant[i], clk_smc_i, off)
    `OCAH_SVA_ASSERT(SMC_MUTEX_GRANT_WHEN_FREE, !free_refused[i], clk_smc_i, off)
  end

  wire q_bad = (r_hs && ar_fill == '0) || (b_hs && aw_fill == '0)
               || (ar_hs && !r_hs && ar_fill == (PtrW+1)'(QDEPTH))
               || (aw_hs && !b_hs && aw_fill == (PtrW+1)'(QDEPTH));
  `OCAH_SVA_ASSERT(SMC_MUTEX_SVA_QUEUE, !q_bad, clk_smc_i, off)

  final begin
    int unsigned all_grants, all_releases, all_refusals;
    all_grants   = 0;
    all_releases = 0;
    all_refusals = 0;
    for (int i = 0; i < NUM_MUTEX; i++) begin
      $display("CHK-MUTEX-SVA: MUTEX[%0d] grants=%0d releases=%0d refusals=%0d", i, grants[i],
               releases[i], refusals[i]);
      all_grants += grants[i];
      all_releases += releases[i];
      all_refusals += refusals[i];
    end
    if ($test$plusargs(
            "smc_mutex_sva_need_grant_release"
        ) && (all_grants == 0 || all_releases == 0 || all_refusals == 0))
      $error(
          "smc_cpu_ctrl_mutex_sva: +smc_mutex_sva_need_grant_release, but %s",
          $sformatf(
              "grants=%0d releases=%0d refusals=%0d", all_grants, all_releases, all_refusals
          )
      );
  end

endmodule : smc_cpu_ctrl_mutex_sva
