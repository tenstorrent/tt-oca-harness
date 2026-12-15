// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_xtrig_toggle_reset_test — the first level after a system reset and the reset of
// one end of a toggle lane.

class dtp_xtrig_toggle_reset_test extends dtp_xtrig_base_test;
  `uvm_component_utils(dtp_xtrig_toggle_reset_test)

  function new(string name = "dtp_xtrig_toggle_reset_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    dtp_xtrig_toggle_test_seq seq = dtp_xtrig_toggle_test_seq::type_id::create("seq");
    seq.scenario = "toggle_reset";
    return seq;
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_XTRIG_TOGGLE_RESET_TEST_LOOPS";
  endfunction

endclass : dtp_xtrig_toggle_reset_test
