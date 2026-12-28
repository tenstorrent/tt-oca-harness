// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_jtag2axi_clock_stop_test: on every bridge, a DMI operation with clk_i
// stopped stays in progress and completes when clk_i runs again, the sticky
// status clears and the port is reached; the bridge reset released with
// clk_i stopped releases the TCK sides first and the clk_i sides when clk_i
// runs. Every bridge records its own evidence, so a bridge the pass skipped
// fails at finalization. The cocotb twin is
// tests/dtp_jtag2axi_clock_stop_test.py.

class dtp_jtag2axi_clock_stop_test extends dtp_base_test;
  `uvm_component_utils(dtp_jtag2axi_clock_stop_test)

  function new(string name = "dtp_jtag2axi_clock_stop_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  virtual function void configure_test_cfg(dtp_test_cfg cfg);
    string names[3] = '{"smc_otp", "sep_otp", "smc_axi"};
    super.configure_test_cfg(cfg);
    cfg.require_jtag_ids('{"CHK-RESET-COUNT"});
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
                              "CHK-J2A-FAULT-STATUS",
                              "CHK-J2A-DTM-CAPTURE",
                              "CHK-J2A-CLK-STOP"
                          });
    end
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    return dtp_jtag2axi_clock_stop_test_seq::type_id::create("seq");
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_JTAG2AXI_CLOCK_STOP_TEST_LOOPS";
  endfunction

  virtual function string group_loops_knob();
    return "DTP_JTAG2AXI_TEST_LOOPS";
  endfunction

endclass : dtp_jtag2axi_clock_stop_test
