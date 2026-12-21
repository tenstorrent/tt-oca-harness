// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// IC_RESET override gate scenario in the build under test. Each level vector
// is judged twice: in the time step that drives it, before any TCK or clk_i
// edge, because the gate has no flop and no synchronizer; and again after the
// vector settles through the synchronizers of the other paths. A closed gate
// leaves .val alone, so an override acts again when its level opens.
//
// With JTAG_ENABLE at 1 the IC_RESET TDR sets the overrides. A closed gate
// also leaves the TDR and its capture alone, and sep_dmi_core_enable_o is 1
// at every level vector.
//
// With JTAG_ENABLE at 0 the slice inputs for an external JTAG block set the
// SMC and SEP overrides, and a change of those inputs is judged in its drive
// time step too. The external slice keeps .ovrd at 0, and
// sep_dmi_core_enable_o is 1 only while stap_sep is open. Mirrors the cocotb
// dtp_jtag_ic_reset_gate_test_seq.

class dtp_jtag_ic_reset_gate_test_seq extends dtp_debug_tdr_base_test_seq;
  `uvm_object_utils(dtp_jtag_ic_reset_gate_test_seq)


  // Their tie-off values (DTP port table): .ovrd at 0 and .val at all ones.
  localparam ic_reset_slice_inputs_t SliceTieOffs = '{
      smc_ovrd: 1'b0,
      smc_val: 1'b1,
      sep_ovrd: 1'b0,
      sep_val: 1'b1
  };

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
                 64'(expected_sep_dmi_core_enable(levels)), context_s);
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
    wait_dbg_disable_sync();
    check_gate_outputs(reset_enable, reset_control, levels, {context_s, " after settling"});
  endtask

  // Drive the IC_RESET slice inputs at a falling edge of the system clock and
  // judge the outputs before and after they settle.
  protected task apply_slice_inputs(ic_reset_slice_inputs_t inputs,
                                    sep_lifecycle_ctrl_pkg::dbg_disable_t levels, string context_s);
    bit [IcResetPorts-1:0] reset_enable;
    bit [IcResetPorts-1:0] reset_control;
    `uvm_info(get_type_name(), $sformatf("drive IC_RESET slice inputs %p", inputs), UVM_LOW)
    ic_reset_image_of_inputs(inputs, reset_enable, reset_control);
    wait_sys_falling_edge();
    tb_vif.ext_jtag_ic_reset_smc_ovrd = inputs.smc_ovrd;
    tb_vif.ext_jtag_ic_reset_smc_val  = inputs.smc_val;
    tb_vif.ext_jtag_ic_reset_sep_ovrd = inputs.sep_ovrd;
    tb_vif.ext_jtag_ic_reset_sep_val  = inputs.sep_val;
    uvm_wait_for_nba_region();
    check_gate_outputs(reset_enable, reset_control, levels, {context_s, " in the drive time step"});
    wait_dbg_disable_sync();
    check_gate_outputs(reset_enable, reset_control, levels, {context_s, " after settling"});
  endtask

  // Drive a level vector over the image that the slice inputs stand for.
  protected task apply_levels_over_inputs(sep_lifecycle_ctrl_pkg::dbg_disable_t levels,
                                          ic_reset_slice_inputs_t inputs, string context_s);
    bit [IcResetPorts-1:0] reset_enable;
    bit [IcResetPorts-1:0] reset_control;
    ic_reset_image_of_inputs(inputs, reset_enable, reset_control);
    apply_levels(levels, reset_enable, reset_control, context_s);
  endtask

  // Drive seeded random slice inputs and level vectors in random order.
  // `inputs` are the slice inputs driven at the start, with every level open.
  protected task run_random_iterations_without_tap(ic_reset_slice_inputs_t inputs);
    sep_lifecycle_ctrl_pkg::dbg_disable_t levels = '0;
    for (int unsigned idx = 1; idx <= random_count; idx++) begin
      ic_reset_slice_inputs_t next_inputs = ic_reset_slice_inputs_t'($urandom);
      sep_lifecycle_ctrl_pkg::dbg_disable_t next_levels = sep_lifecycle_ctrl_pkg::dbg_disable_t'(
          $urandom);
      bit levels_first = 1'($urandom);
      string context_s = $sformatf("random#%0d inputs=%p levels_first=%0d dbg_disable=0x%03h", idx,
                                   next_inputs, levels_first, next_levels);
      log_iteration(idx, random_count, context_s);
      if (levels_first) begin
        levels = next_levels;
        apply_levels_over_inputs(levels, inputs, context_s);
      end
      inputs = next_inputs;
      apply_slice_inputs(inputs, levels, context_s);
      if (!levels_first) begin
        levels = next_levels;
        apply_levels_over_inputs(levels, inputs, context_s);
      end
    end
    apply_levels_over_inputs('0, inputs, "levels opened");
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
    string required_with_tap[$] = {"CHK-IC-RESET-GATE", "CHK-DBG-TDR", "CHK-DBG-PIN"};
    string required_without_tap[$] = {"CHK-IC-RESET-GATE", "CHK-DBG-PIN"};
    seed_scenario_rng();
    if (dtp_dv_cfg_pkg::JtagEnable) begin
      attach_family_checker(required_with_tap);
      check_build_with_tap();
    end else begin
      // Without the TAP no IR or DR scan exists, so the scan cross-check stays
      // off.
      attach_family_checker(required_without_tap, .use_scan_crosscheck(1'b0));
      check_build_without_tap();
    end
    finalize_family_checker();
  endtask

  // The default build: the IC_RESET TDR sets the overrides.
  protected task check_build_with_tap();
    sep_lifecycle_ctrl_pkg::dbg_disable_t vectors[$];
    bit [IcResetPorts-1:0] reset_enable = '0;
    bit [IcResetPorts-1:0] reset_control = '0;
    bit [63:0] written;
    `uvm_info(get_type_name(), "=== IC_RESET override gate, default build ===", UVM_LOW)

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
    `uvm_info(
        get_type_name(),
        $sformatf(
            "Summary: IC_RESET gate, default build: gating_levels=0x%03h directed_vectors=%0d random_iterations=%0d",
            gating_levels(), vectors.size(), random_count), UVM_LOW)
  endtask

  // The build without the TAP: the slice inputs set the SMC and SEP overrides.
  protected task check_build_without_tap();
    sep_lifecycle_ctrl_pkg::dbg_disable_t vectors[$];
    ic_reset_slice_inputs_t overriding = '{
        smc_ovrd: 1'b1,
        smc_val: 1'b0,
        sep_ovrd: 1'b1,
        sep_val: 1'b0
    };
    `uvm_info(get_type_name(), "=== IC_RESET override gate, build without the TAP ===", UVM_LOW)

    log_step("1", "Open every level and override the SMC and SEP slices");
    apply_levels_over_inputs('0, SliceTieOffs, "after reset");
    apply_slice_inputs(overriding, '0, "overrides driven");

    log_step("2", "Close the directed level vectors, each followed by every level open");
    directed_level_vectors(vectors);
    foreach (vectors[idx]) begin
      string context_s = $sformatf("directed#%0d dbg_disable=0x%03h", idx + 1, vectors[idx]);
      log_iteration(idx + 1, vectors.size(), context_s);
      apply_levels_over_inputs(vectors[idx], overriding, context_s);
      apply_levels_over_inputs('0, overriding, {context_s, " reopened"});
    end

    log_step("3", "Run seeded random slice inputs and level vectors in random order");
    run_random_iterations_without_tap(overriding);

    log_step("4", "Tie the slice inputs off with every level open");
    apply_slice_inputs(SliceTieOffs, '0, "restored");
    `uvm_info(
        get_type_name(),
        $sformatf(
            "Summary: IC_RESET gate, build without the TAP: gating_levels=0x%03h directed_vectors=%0d random_iterations=%0d",
            gating_levels(), vectors.size(), random_count), UVM_LOW)
  endtask

endclass : dtp_jtag_ic_reset_gate_test_seq
