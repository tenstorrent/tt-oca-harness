// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 VNCHIP LABS
//
// Runs log-fetch clock-gate cells through the shared SEP_IN and SYS_OUT agents.
class smc_uart_log_engine_clock_gate_test extends smc_base_test;
  `uvm_component_utils(smc_uart_log_engine_clock_gate_test)
  function new(string name = "smc_uart_log_engine_clock_gate_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction
  virtual function void configure_test_cfg(smc_test_cfg cfg);
    super.configure_test_cfg(cfg);
    cfg.require_feature(SmcFeatureUartLogStream);
  endfunction
  virtual function void plumb_scenario_seq(ocah_sequence seq);
    smc_uart_log_engine_clock_gate_test_seq uart_seq;
    super.plumb_scenario_seq(seq);
    if (!$cast(uart_seq, seq)) begin
      `uvm_fatal(get_type_name(), {"Invalid UART log sequence type=",
                                   seq == null ? "null" : seq.get_type_name()})
    end
    uart_seq.log_model = m_env.m_uart_log_ref_model;
    uart_seq.log_observer = m_env.m_uart_log_observer;
  endfunction
  virtual function ocah_sequence create_scenario_seq();
    return smc_uart_log_engine_clock_gate_test_seq::type_id::create("seq");
  endfunction
  virtual function string specific_loops_knob();
    return "SMC_UART_LOG_ENGINE_CLOCK_GATE_TEST_LOOPS";
  endfunction
  virtual function string group_loops_knob();
    return "SMC_UART_LOG_TEST_LOOPS";
  endfunction
endclass : smc_uart_log_engine_clock_gate_test
