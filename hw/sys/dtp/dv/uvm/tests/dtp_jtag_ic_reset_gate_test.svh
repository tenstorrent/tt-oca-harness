// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_jtag_ic_reset_gate_test: a closed lifecycle level holds the IC_RESET
// overrides it gates at 0 with no clock edge, .val and the TDR stay as written,
// and an override acts again when its level opens (looped runner with per-pass
// family evidence).

class dtp_jtag_ic_reset_gate_test extends dtp_base_test;
  `uvm_component_utils(dtp_jtag_ic_reset_gate_test)

  function new(string name = "dtp_jtag_ic_reset_gate_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    return dtp_jtag_ic_reset_gate_test_seq::type_id::create("seq");
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_JTAG_IC_RESET_GATE_TEST_LOOPS";
  endfunction

  virtual function string group_loops_knob();
    return "DTP_DEBUG_TDR_TEST_LOOPS";
  endfunction

endclass : dtp_jtag_ic_reset_gate_test
