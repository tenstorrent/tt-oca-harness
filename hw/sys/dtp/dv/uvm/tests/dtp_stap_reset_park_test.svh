// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_stap_reset_park_test — Test-Logic-Reset, TRST, and power-on reset each return every STAP
// 3DCR to its reset value: every STAP host TMS is high, the downstream TAPs are in Test-Logic-Reset
// after the reset and after the next PTAP scan, and the 3DCRs read back as reset (looped runner with
// per-pass family evidence).

class dtp_stap_reset_park_test extends dtp_base_test;
  `uvm_component_utils(dtp_stap_reset_park_test)

  function new(string name = "dtp_stap_reset_park_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  // The parked state is read from a downstream TAP behind every port.
  virtual function bit [DtpStapCount-1:0] stap_ds_attach_mask();
    return '1;
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    dtp_stap_scan_test_seq seq = dtp_stap_scan_test_seq::type_id::create("seq");
    seq.scenario = "reset_park";
    return seq;
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_STAP_RESET_PARK_TEST_LOOPS";
  endfunction

  virtual function string group_loops_knob();
    return "DTP_SCAN_TEST_LOOPS";
  endfunction

endclass : dtp_stap_reset_park_test
