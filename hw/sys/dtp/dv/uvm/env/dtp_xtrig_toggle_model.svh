// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Toggle-lane model (the cocotb DtpXtrigToggleModel twin) from the toggle-mode
// rules of the cross-trigger port, for one internal lane with its
// stretch_mult. Each prediction is a queue of window cycles, judged against a
// trace the bench sampled once per clk_i cycle.
//
// Transmit: a ct_src pulse while no hold is active is accepted. It changes the
// lane's ctm_src_req level TxLatency cycles later, through the toggle register
// and the registered pad output, and starts a hold that is active for
// stretch_mult + 1 cycles after the accepting cycle. A pulse while the hold is
// active is discarded and does not restart it, so each level lasts at least
// hold_cycles().
//
// Receive: each level change of ctm_dst_req gives one ct_dst pulse
// DtpCtDstLatency cycles later. The level a trace starts on is the reference
// and gives none, as the level a lane holds when it leaves reset. Plain model
// class held by the scenario, built with new(); no reporting.

class dtp_xtrig_toggle_model;

  localparam int unsigned TxLatency = 2;

  int unsigned stretch_mult;

  function new(int unsigned stretch_mult);
    this.stretch_mult = stretch_mult;
  endfunction

  // The shortest time a transmitted level lasts.
  function int unsigned hold_cycles();
    return stretch_mult + 2;
  endfunction

  // Judge each ct_src pulse of a trace that starts with no hold active.
  function void transmit(input bit ct_src[$], output int unsigned accepted[$],
                         output int unsigned discarded[$], output int unsigned changes[$]);
    int unsigned free_at = 0;
    accepted.delete();
    discarded.delete();
    changes.delete();
    foreach (ct_src[cycle]) begin
      if (!ct_src[cycle]) continue;
      if (cycle >= free_at) begin
        accepted.push_back(cycle);
        changes.push_back(cycle + TxLatency);
        free_at = cycle + hold_cycles();
      end else begin
        discarded.push_back(cycle);
      end
    end
  endfunction

  // ct_dst cycles that the ctm_dst_req levels of a trace give.
  static function void receive(input bit levels[$], output int unsigned ct_dst[$]);
    int unsigned changed[$];
    level_changes(levels, changed);
    ct_dst.delete();
    foreach (changed[i]) ct_dst.push_back(changed[i] + DtpCtDstLatency);
  endfunction

  // Cycles at which a trace is high.
  static function void high_cycles(input bit levels[$], output int unsigned cycles[$]);
    cycles.delete();
    foreach (levels[c]) if (levels[c]) cycles.push_back(c);
  endfunction

  // Cycles at which a trace differs from the sample before.
  static function void level_changes(input bit levels[$], output int unsigned cycles[$]);
    cycles.delete();
    for (int unsigned c = 1; c < levels.size(); c++)
      if (levels[c] != levels[c-1]) cycles.push_back(c);
  endfunction

  // Cycles at which a trace rises from the sample before.
  static function void rise_cycles(input bit levels[$], output int unsigned cycles[$]);
    cycles.delete();
    for (int unsigned c = 1; c < levels.size(); c++)
      if (levels[c] && !levels[c-1]) cycles.push_back(c);
  endfunction

endclass : dtp_xtrig_toggle_model
