// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 VNCHIP LABS
//
// Payload and status for one UART log cell, paired by its immutable cell key.
class smc_uart_log_sample extends uvm_object;
  `uvm_object_utils(smc_uart_log_sample)
  string key;
  bit [7:0] bytes[$];
  bit response_error;
  int unsigned line_errors;
  function new(string name = "smc_uart_log_sample");
    super.new(name);
  endfunction
  virtual function string convert2string();
    return $sformatf(
        "%s bytes=%0d response_error=%b line_errors=%0d",
        key,
        bytes.size(),
        response_error,
        line_errors
    );
  endfunction
endclass : smc_uart_log_sample
