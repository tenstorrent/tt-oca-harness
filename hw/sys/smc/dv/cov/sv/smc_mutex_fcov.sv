// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// CPU_CTRL.MUTEX read spacing: the gap between two reads of the same MUTEX[i] at the cpu_ctrl
// register block, crossed with how the two reads were issued.
//
// Gap: idle clk_smc_i cycles between the two decodes of MUTEX[i] (the lock's rd_swacc strobe),
// binned 0 (back to back), 1, 2, 3 to 7 and 8 or more. The lock and the register block's copy
// of it are two flops in series, so gaps 0 and 1 are the read-after-read spacings at which the
// copy can lag the lock. A write between the two reads is not told apart here; the grant rules of
// smc_cpu_ctrl_mutex_sva grade every read.
//
// Relation of the two reads: the same AXI ID; a different ID through the same crossbar input; two
// crossbar inputs. The local crossbar puts its input port index (system, SEP_IN, local) in the two
// top bits of the 8-bit ID it hands the cpu_ctrl converter. Two managers behind one input share
// that index, so "two_mgr" means two crossbar inputs.
//
// Attribution: the ID of each decode comes from a per-mutex queue filled at the AR handshake of
// the converter's AXI side. A single-beat read always reaches the register block (the burst
// splitter passes every transaction it does not need to split), and a read of one MUTEX[i] is
// decoded in the order its AR was accepted, so the n-th decode of MUTEX[i] is the n-th
// single-beat AR to MUTEX[i]. A burst AR that covers a MUTEX word, or a decode with nothing
// queued, marks attribution lost for the rest of the run: a burst over any MUTEX word for every
// mutex, a decode with nothing queued for that mutex; a lost mutex samples no point.
//
// CONVENTION (see dtp_fcov.sv): every cover-property body and disable-iff argument is a single
// continuous-assign wire; no declaration initializers on always_ff-driven variables.

`include "ocah_fcov_macros.svh"

module smc_mutex_fcov #(
  parameter int unsigned NUM_MUTEX  = 4,
  parameter logic [11:0] MUTEX_BASE = 12'h240,
  parameter int unsigned ID_WIDTH   = 8,
  parameter int unsigned MGR_BITS   = 2,
  parameter int unsigned QDEPTH     = 4
) (
  input wire                 clk_smc_i,
  input wire                 rst_primary_ni,
  // Lock decode strobes of the cpu_ctrl wrapper.
  input wire [NUM_MUTEX-1:0] rd_swacc_i,
  // AXI side of the cpu_ctrl converter (local crossbar master port).
  input wire                 ar_valid_i,
  input wire                 ar_ready_i,
  input wire [ID_WIDTH-1:0]  ar_id_i,
  input wire [11:0]          ar_addr_i,
  input wire [7:0]           ar_len_i
);

  localparam int unsigned PtrW = $clog2(QDEPTH);
  localparam logic [8:0] FirstWord = MUTEX_BASE[11:3];
  localparam logic [8:0] LastWord = MUTEX_BASE[11:3] + 9'(NUM_MUTEX - 1);

  wire in_reset = !rst_primary_ni;
  wire ar_hs    = ar_valid_i && ar_ready_i;
  wire [8:0] ar_word = ar_addr_i[11:3];
  wire [9:0] ar_last = {1'b0, ar_word} + {2'b0, ar_len_i};
  wire burst_on_mutex = ar_hs && (ar_len_i != '0)
                        && ({1'b0, ar_word} <= {1'b0, LastWord})
                        && (ar_last >= {1'b0, FirstWord});

  logic [ID_WIDTH-1:0] id_q[NUM_MUTEX][QDEPTH];
  logic [PtrW:0]         wp[NUM_MUTEX];
  logic [PtrW:0]         rp[NUM_MUTEX];
  logic [NUM_MUTEX-1:0] lost, seen;
  logic [ID_WIDTH-1:0] prev_id[NUM_MUTEX];
  logic [3:0]          since[NUM_MUTEX];

  // One decode per clock at most: the register block dispatches one request per cycle.
  logic                ev;
  logic [3:0]          ev_gap;
  logic ev_same_id, ev_same_mgr;

  always_comb begin
    ev = 1'b0;
    ev_gap = '0;
    ev_same_id = 1'b0;
    ev_same_mgr = 1'b0;
    for (int i = 0; i < NUM_MUTEX; i++) begin
      if (rd_swacc_i[i] && seen[i] && !lost[i] && (wp[i] != rp[i])) begin
        ev = 1'b1;
        ev_gap = since[i];
        ev_same_id = (id_q[i][rp[i][PtrW-1:0]] == prev_id[i]);
        ev_same_mgr = (id_q[i][rp[i][PtrW-1:0]][ID_WIDTH-1 -: MGR_BITS]
                       == prev_id[i][ID_WIDTH-1 -: MGR_BITS]);
      end
    end
  end

  always_ff @(posedge clk_smc_i or negedge rst_primary_ni) begin
    if (!rst_primary_ni) begin
      lost <= '0;
      seen <= '0;
      for (int i = 0; i < NUM_MUTEX; i++) begin
        wp[i] <= '0;
        rp[i] <= '0;
        since[i] <= '1;
      end
    end else begin
      for (int i = 0; i < NUM_MUTEX; i++) begin
        if (ar_hs && ar_len_i == '0 && ar_word == FirstWord + 9'(i)) begin
          if ((wp[i] - rp[i]) == (PtrW + 1)'(QDEPTH)) begin
            lost[i] <= 1'b1;
          end else begin
            id_q[i][wp[i][PtrW-1:0]] <= ar_id_i;
            wp[i] <= wp[i] + 1'b1;
          end
        end
        if (burst_on_mutex) lost[i] <= 1'b1;
        if (rd_swacc_i[i]) begin
          since[i] <= '0;
          if (wp[i] == rp[i]) begin
            lost[i] <= 1'b1;
          end else begin
            prev_id[i] <= id_q[i][rp[i][PtrW-1:0]];
            rp[i] <= rp[i] + 1'b1;
            seen[i] <= 1'b1;
          end
        end else if (since[i] != '1) begin
          since[i] <= since[i] + 1'b1;
        end
      end
    end
  end

  // Gap bins: 0, 1, 2, 3 to 7, 8 or more idle cycles.
  wire g0  = ev && ev_gap == 4'd0;
  wire g1  = ev && ev_gap == 4'd1;
  wire g2  = ev && ev_gap == 4'd2;
  wire g3  = ev && ev_gap >= 4'd3 && ev_gap <= 4'd7;
  wire g8  = ev && ev_gap >= 4'd8;
  wire rsame = ev_same_id;
  wire rmgr  = !ev_same_id && ev_same_mgr;
  wire rtwo  = !ev_same_mgr;

  wire gap0_same_id  = g0 && rsame;
  wire gap0_diff_id  = g0 && rmgr;
  wire gap0_two_mgr  = g0 && rtwo;
  wire gap1_same_id  = g1 && rsame;
  wire gap1_diff_id  = g1 && rmgr;
  wire gap1_two_mgr  = g1 && rtwo;
  wire gap2_same_id  = g2 && rsame;
  wire gap2_diff_id  = g2 && rmgr;
  wire gap2_two_mgr  = g2 && rtwo;
  wire gap3_same_id  = g3 && rsame;
  wire gap3_diff_id  = g3 && rmgr;
  wire gap3_two_mgr  = g3 && rtwo;
  wire gap8_same_id  = g8 && rsame;
  wire gap8_diff_id  = g8 && rmgr;
  wire gap8_two_mgr  = g8 && rtwo;

  `OCAH_FCOV_COVER(c_mutex_gap0_same_id, gap0_same_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap0_diff_id, gap0_diff_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap0_two_mgr, gap0_two_mgr, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap1_same_id, gap1_same_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap1_diff_id, gap1_diff_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap1_two_mgr, gap1_two_mgr, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap2_same_id, gap2_same_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap2_diff_id, gap2_diff_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap2_two_mgr, gap2_two_mgr, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap3to7_same_id, gap3_same_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap3to7_diff_id, gap3_diff_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap3to7_two_mgr, gap3_two_mgr, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap8_same_id, gap8_same_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap8_diff_id, gap8_diff_id, clk_smc_i, in_reset)
  `OCAH_FCOV_COVER(c_mutex_gap8_two_mgr, gap8_two_mgr, clk_smc_i, in_reset)

endmodule : smc_mutex_fcov
