// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// IC_RESET override gate scenario in the default build. Each level vector is
// judged twice: in the time step that drives it, before any TCK or clk_i
// edge, because the gate has no flop and no synchronizer; and again after the
// vector settles through the synchronizers of the other paths. A closed gate
// leaves .val, the TDR and its capture alone, so an override acts again when
// its level opens, with no new TDR write. sep_dmi_core_enable_o is 1 at every
// level vector in this build. Mirrors the cocotb
// dtp_jtag_ic_reset_gate_test_seq.

class dtp_jtag_ic_reset_gate_test_seq extends dtp_debug_tdr_base_test_seq;
  `uvm_object_utils(dtp_jtag_ic_reset_gate_test_seq)

  function new(string name = "dtp_jtag_ic_reset_gate_test_seq");
    super.new(name);
  endfunction

  // The levels that gate an IC_RESET override in the bench configuration.
  static function sep_lifecycle_ctrl_pkg::dbg_disable_t gating_levels();
    sep_lifecycle_ctrl_pkg::dbg_disable_t levels = dtp_dv_cfg_pkg::IcResetExtGate;
    levels.stap_sep = 1'b1;
    if (dtp_dv_cfg_pkg::IcResetSmcGate.ovrd[0]) levels.stap_smc = 1'b1;
    return levels;
  endfunction

  // Each gating level alone, every gating level, every other level, and every
  // level.
  static function void directed_level_vectors(
      output sep_lifecycle_ctrl_pkg::dbg_disable_t vectors[$]);
    sep_lifecycle_ctrl_pkg::dbg_disable_t gating = gating_levels();
    vectors.delete();
    for (int unsigned i = 0; i < $bits(gating); i++) begin
      if (gating[i]) vectors.push_back(sep_lifecycle_ctrl_pkg::dbg_disable_t'(1) << i);
    end
    vectors.push_back(gating);
    vectors.push_back(~gating);
    vectors.push_back('1);
  endfunction

  // Sample the slice outputs and sep_dmi_core_enable and record them.
  protected function void check_gate_outputs(
      bit [IcResetPorts-1:0] reset_enable, bit [IcResetPorts-1:0] reset_control,
      sep_lifecycle_ctrl_pkg::dbg_disable_t levels, string context_s);
    bit [63:0] expected[string];
    expected_ic_reset_outputs(reset_enable, reset_control, levels, expected);
    foreach (expected[name]) begin
      family_check("CHK-IC-RESET-GATE", name, sample_dbg_signal(name), expected[name], context_s);
    end
    family_check("CHK-DBG-PIN", "sep_dmi_core_enable", sample_dbg_signal("sep_dmi_core_enable"),
                 64'd1, context_s);
  endfunction

  // Drive a level vector at a falling edge of the system clock and judge the
  // outputs before and after it settles. uvm_wait_for_nba_region lets the
  // combinational path from tb_vif settle in the time step that drives it.
  protected task apply_levels(sep_lifecycle_ctrl_pkg::dbg_disable_t levels,
                              bit [IcResetPorts-1:0] reset_enable,
                              bit [IcResetPorts-1:0] reset_control, string context_s);
    `uvm_info(get_type_name(), $sformatf("drive dbg_disable=0x%03h", levels), UVM_LOW)
    wait_sys_falling_edge();
    tb_vif.drive_dbg_disable(levels);
    uvm_wait_for_nba_region();
    check_gate_outputs(reset_enable, reset_control, levels, {context_s, " in the drive time step"});
    set_dbg_disable(levels);
    check_gate_outputs(reset_enable, reset_control, levels, {context_s, " after settling"});
  endtask

  // Read IC_RESET back, writing the same image, and record it against
  // `written`.
  protected task check_tdr_unchanged(bit [63:0] written, string context_s);
    bit [63:0] observed;
    read_ic_reset(observed, written);
    family_check("CHK-DBG-TDR", "IC_RESET under the levels", observed, written, context_s);
  endtask

  // Close each vector over the written image, read IC_RESET back, and reopen.
  protected task check_directed_vectors(sep_lifecycle_ctrl_pkg::dbg_disable_t vectors[$],
                                        bit [IcResetPorts-1:0] reset_enable,
                                        bit [IcResetPorts-1:0] reset_control, bit [63:0] written);
    foreach (vectors[idx]) begin
      string context_s = $sformatf("directed#%0d dbg_disable=0x%03h", idx + 1, vectors[idx]);
      log_iteration(idx + 1, vectors.size(), context_s);
      apply_levels(vectors[idx], reset_enable, reset_control, context_s);
      check_tdr_unchanged(written, context_s);
      apply_levels('0, reset_enable, reset_control, {context_s, " reopened"});
    end
  endtask

  // Write seeded random images and drive random level vectors in random order.
  // reset_enable and reset_control are the image IC_RESET holds at the start; a
  // vector driven before the write is judged with the image it replaces.
  protected task run_random_iterations(bit [IcResetPorts-1:0] reset_enable,
                                       bit [IcResetPorts-1:0] reset_control);
    for (int unsigned idx = 1; idx <= random_count; idx++) begin
      bit [IcResetPorts-1:0] next_enable;
      bit [IcResetPorts-1:0] next_control;
      sep_lifecycle_ctrl_pkg::dbg_disable_t levels;
      bit levels_first;
      bit [63:0] written;
      string context_s;
      next_enable  = IcResetPorts'($urandom);
      next_control = IcResetPorts'($urandom);
      levels       = sep_lifecycle_ctrl_pkg::dbg_disable_t'($urandom);
      levels_first = 1'($urandom);
      context_s    = $sformatf(
          "random#%0d enable=0b%03b control=0b%03b levels_first=%0d dbg_disable=0x%03h", idx,
          next_enable, next_control, levels_first, levels);
      log_iteration(idx, random_count, context_s);
      if (levels_first) apply_levels(levels, reset_enable, reset_control, context_s);
      reset_enable  = next_enable;
      reset_control = next_control;
      write_ic_reset(1'b1, reset_enable, reset_control, written);
      wait_sys_cycles();
      if (!levels_first) apply_levels(levels, reset_enable, reset_control, context_s);
      check_gate_outputs(reset_enable, reset_control, levels, {context_s, " after the write"});
      check_tdr_unchanged(written, context_s);
    end
  endtask

  task body();
    string required[$] = {"CHK-IC-RESET-GATE", "CHK-DBG-TDR", "CHK-DBG-PIN"};
    sep_lifecycle_ctrl_pkg::dbg_disable_t vectors[$];
    bit [IcResetPorts-1:0] reset_enable = '0;
    bit [IcResetPorts-1:0] reset_control = '0;
    bit [63:0] written;
    seed_scenario_rng();
    attach_family_checker(required);

    log_step("1", "Reset the TAP, open every level, and override every slice");
    reset_to_tlr();
    apply_levels('0, '1, '1, "after reset");
    write_ic_reset(1'b1, reset_enable, reset_control, written);
    wait_sys_cycles();
    check_gate_outputs(reset_enable, reset_control, '0, "overrides written");

    log_step("2", "Close the directed level vectors, each followed by every level open");
    directed_level_vectors(vectors);
    check_directed_vectors(vectors, reset_enable, reset_control, written);

    log_step("3", "Run seeded random images and level vectors in random order");
    run_random_iterations(reset_enable, reset_control);

    log_step("4", "Open every level and restore the IC_RESET default");
    write_ic_reset(1'b1, '1, '1, written);
    apply_levels('0, '1, '1, "restored");

    finalize_family_checker();
  endtask

endclass : dtp_jtag_ic_reset_gate_test_seq
