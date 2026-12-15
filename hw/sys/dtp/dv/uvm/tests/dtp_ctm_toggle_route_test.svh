// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_ctm_toggle_route_test — routes between a toggle lane and a wire-OR lane, a
// toggle lane, and an external CTP in each mode.

class dtp_ctm_toggle_route_test extends dtp_xtrig_base_test;
  `uvm_component_utils(dtp_ctm_toggle_route_test)

  function new(string name = "dtp_ctm_toggle_route_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    dtp_xtrig_toggle_test_seq seq = dtp_xtrig_toggle_test_seq::type_id::create("seq");
    seq.scenario = "ctm_toggle_routes";
    return seq;
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_CTM_TOGGLE_ROUTE_TEST_LOOPS";
  endfunction

endclass : dtp_ctm_toggle_route_test
