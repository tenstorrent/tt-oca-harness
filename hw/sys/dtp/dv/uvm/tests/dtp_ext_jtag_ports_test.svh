// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_ext_jtag_ports_test: the default build ignores the inputs for an
// external JTAG block and holds its outputs for that block constant. The build
// without the TAP passes these inputs to their outputs and holds the other
// JTAG outputs constant. In both, cla_clock_stop_o is the OR of the clock-stop
// request lanes (looped runner with per-pass family evidence).

class dtp_ext_jtag_ports_test extends dtp_base_test;
  `uvm_component_utils(dtp_ext_jtag_ports_test)

  function new(string name = "dtp_ext_jtag_ports_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  // Only the build without the TAP passes the inputs for an external JTAG
  // block to the outputs.
  virtual function void configure_test_cfg(dtp_test_cfg cfg);
    super.configure_test_cfg(cfg);
    if (!dtp_dv_cfg_pkg::JtagEnable) cfg.require_feature(DtpFeatureExtJtagPorts);
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    return dtp_ext_jtag_ports_test_seq::type_id::create("seq");
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_EXT_JTAG_PORTS_TEST_LOOPS";
  endfunction

  virtual function string group_loops_knob();
    return "DTP_DEBUG_TDR_TEST_LOOPS";
  endfunction

endclass : dtp_ext_jtag_ports_test
