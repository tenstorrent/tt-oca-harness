// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_jtag2axi_reset_test: a TAP reset leaves every bridge, its sticky status
// and an access it holds unchanged; the bridge reset in any phase of an
// access, during scans, in test mode and asserted again at any offset after
// a release, with either clock the faster, returns every bridge to its reset
// state, and its release reaches each clock after the synchronizer's depth of
// edges. Every bridge records its own evidence, so a bridge the pass skipped
// fails at finalization.

class dtp_jtag2axi_reset_test extends dtp_base_test;
  `uvm_component_utils(dtp_jtag2axi_reset_test)

  function new(string name = "dtp_jtag2axi_reset_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  virtual function void configure_test_cfg(dtp_test_cfg cfg);
    string names[3] = '{"smc_otp", "sep_otp", "smc_axi"};
    super.configure_test_cfg(cfg);
    foreach (names[i]) begin
      cfg.require_axi_ids(names[i],
                          '{
                              "CHK-AXI-RESP",
                              "CHK-AXI-RDATA",
                              "CHK-AXI-STRB",
                              "CHK-AXI-WADDR",
                              "CHK-AXI-WDATA",
                              "CHK-AXI-RADDR",
                              "CHK-AXI-WMEM",
                              "CHK-AXI-COMPLETION",
                              "CHK-AXI-NONVAC",
                              "CHK-J2A-BUS-REQ",
                              "CHK-J2A-AXI-ATTR",
                              "CHK-J2A-FAULT-STATUS",
                              "CHK-J2A-GEOMETRY",
                              "CHK-J2A-DTM-CAPTURE",
                              "CHK-J2A-TAP-RESET",
                              "CHK-J2A-BRIDGE-RESET",
                              "CHK-J2A-RESET-RELEASE",
                              "CHK-J2A-SBA-BUSY"
                          });
    end
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    return dtp_jtag2axi_reset_test_seq::type_id::create("seq");
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_JTAG2AXI_RESET_TEST_LOOPS";
  endfunction

  virtual function string group_loops_knob();
    return "DTP_JTAG2AXI_TEST_LOOPS";
  endfunction

endclass : dtp_jtag2axi_reset_test
