// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 VNCHIP LABS
//
// Publishes the source-image contract before the cell can produce an RBR byte.
class smc_uart_log_ref_model extends uvm_component;
  `uvm_component_utils(smc_uart_log_ref_model)
  uvm_analysis_port #(smc_uart_log_sample) expected_ap;
  bit negative, negative_used;
  function new(string name = "smc_uart_log_ref_model", uvm_component parent = null);
    super.new(name, parent);
    expected_ap = new("expected_ap", this);
  endfunction
  function void declare_payload(string key, bit [7:0] payload[$]);
    smc_uart_log_sample e = smc_uart_log_sample::type_id::create("expected");
    e.key = key;
    e.bytes = payload;
    if (negative && !negative_used && e.bytes.size() != 0) begin
      e.bytes[0] ^= 8'h1;
      negative_used = 1;
      `uvm_info(get_type_name(), {"NEGATIVE VALIDATION: UART log byte key=", key}, UVM_LOW)
    end
    expected_ap.write(e);
  endfunction
endclass : smc_uart_log_ref_model
