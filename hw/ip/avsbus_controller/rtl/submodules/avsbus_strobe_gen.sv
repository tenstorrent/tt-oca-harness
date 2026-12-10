// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

// Generate the AVS bit-rate strobes from clk_i.
//
// A counter runs from 0 to the period minus one. rise_strobe_o is high in the cycle where it is
// 0 and fall_strobe_o in the cycle where it equals the high time, so the two alternate once per
// AVS period. A flop set by the rise strobe and cleared by the fall strobe is high for exactly
// the high time.
// New divider_i and duty_cycle_i values are taken at the start of the next period. During reset
// they are taken every cycle, so the first period uses the register reset values.

module avsbus_strobe_gen (
  input logic clk_i,                                        // Source clock.
  input logic rst_ni,                                       // Active-low, synchronous to clk_i.
  input logic [7:0] divider_i,                              // AVS period in clk_i cycles; values
                                                            // below 2 act as 2.
  input logic [7:0] duty_cycle_i,                           // High time in 1/256 of the period,
                                                            // rounded down to at least 1 clk_i
                                                            // cycle; 0 acts as 1.
  output logic rise_strobe_o,                               // One cycle at the start of each AVS
                                                            // period.
  output logic fall_strobe_o                                // One cycle at the end of the high
                                                            // time of each AVS period.
);

  logic [7:0] capped_divider;
  logic [7:0] capped_duty_cycle;
  logic [15:0] divider_times_duty_cycle;
  logic [7:0] high_cycles;

  logic [7:0] period_q;
  logic [7:0] high_cycles_q;
  logic [7:0] count_q;
  logic period_last;

  assign capped_divider = divider_i < 8'd2 ? 8'd2 : divider_i;
  assign capped_duty_cycle = duty_cycle_i == 8'd0 ? 8'd1 : duty_cycle_i;
  assign divider_times_duty_cycle = capped_divider * capped_duty_cycle;
  assign high_cycles = divider_times_duty_cycle[15:8] == 8'd0 ? 8'd1 :
                                                                 divider_times_duty_cycle[15:8];

  assign period_last = count_q == (period_q - 8'd1);

  always_ff @(posedge clk_i) begin
    if (~rst_ni) begin
      period_q <= capped_divider;
      high_cycles_q <= high_cycles;
      count_q <= '0;
      rise_strobe_o <= 1'b1;
      fall_strobe_o <= 1'b0;
    end else begin
      rise_strobe_o <= period_last;
      fall_strobe_o <= count_q == high_cycles_q - 8'd1;
      if (period_last) begin
        period_q <= capped_divider;
        high_cycles_q <= high_cycles;
        count_q <= '0;
      end else begin
        count_q <= count_q + 8'd1;
      end
    end
  end

endmodule
