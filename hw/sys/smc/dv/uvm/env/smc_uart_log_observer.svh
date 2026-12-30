// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 VNCHIP LABS
//
// Observes RBR reads on SEP_IN and accepted source reads on the SYS_OUT interface.
class smc_uart_log_observer extends ocah_subscriber #(ocah_axi_item);
  `uvm_component_utils(smc_uart_log_observer)
  virtual ocah_axi_if sys_out_vif;
  uvm_analysis_port #(smc_uart_log_sample) observed_ap;
  protected smc_uart_log_sample current;
  protected bit dlab[SmcUlogWrappers];
  protected bit armed;
  protected int unsigned wrapper_index;
  protected bit [63:0] source, extent;
  int unsigned sample_count, source_ar, source_r, background_ar, shape_errors;
  protected int unsigned pending[bit [SmcSysOutIdWidth-1:0]];

  function new(string name = "smc_uart_log_observer", uvm_component parent = null);
    super.new(name, parent);
    observed_ap = new("observed_ap", this);
  endfunction

  function void arm(string key, int unsigned wrap_index, bit [63:0] base, int unsigned size);
    if (armed || wrap_index >= SmcUlogWrappers || size == 0)
      `uvm_fatal(get_type_name(), $sformatf(
                 {
                   "Invalid UART log observer arm armed=%b wrapper=%0d wrappers=%0d ",
                   "base=%h size=%0d key=%s"
                 },
                 armed,
                 wrap_index,
                 SmcUlogWrappers,
                 base,
                 size,
                 key
                 ))
    current = smc_uart_log_sample::type_id::create("current");
    current.key = key;
    wrapper_index = wrap_index;
    source = base;
    extent = size;
    source_ar = 0;
    source_r = 0;
    background_ar = 0;
    shape_errors = 0;
    pending.delete();
    armed = 1;
  endfunction

  function int unsigned byte_count();
    return current == null ? 0 : current.bytes.size();
  endfunction

  function int unsigned outstanding();
    int unsigned n = 0;
    foreach (pending[id]) n += pending[id];
    return n;
  endfunction

  function string context_string();
    return $sformatf(
        "key=%s source_ar=%0d source_r=%0d pending=%0d background=%0d bytes=%0d",
        current == null ? "idle" : current.key,
        source_ar,
        source_r,
        outstanding(),
        background_ar,
        byte_count()
    );
  endfunction

  function void close();
    if (!armed)
      `uvm_fatal(get_type_name(), {"UART log sample closed without arm: ", context_string()})
    armed = 0;
    current.response_error |= shape_errors != 0 || background_ar != 0;
    observed_ap.write(current);
    current = null;
  endfunction

  function void write(ocah_axi_item t);
    for (int unsigned w = 0; w < SmcUlogWrappers; w++) begin
      bit [63:0] lcr = smc_ulog_uart_addr(w, 3);
      bit [63:0] rbr = smc_ulog_uart_addr(w, 0);
      if (t.direction == OCAH_AXI_DIR_WRITE && t.address == lcr) begin
        if (t.worst_resp() == OCAH_AXI_RESP_OKAY)
          dlab[w] = (smc_csr_from_bus(lcr, t.first_data()) & UART_16550_MAIN_LCR_DLAB_MASK) != 0;
      end
      if (!armed || w != wrapper_index || t.direction != OCAH_AXI_DIR_READ) continue;
      if (t.address == rbr && !dlab[w]) begin
        current.response_error |= t.worst_resp() != OCAH_AXI_RESP_OKAY || t.any_resp_xz() ||
            t.data_words.size() != 1 || t.size != SmcCsrSize;
        current.bytes.push_back(8'(smc_csr_from_bus(rbr, t.first_data())));
      end
      if (t.address == smc_ulog_uart_addr(w, 5))
        current.line_errors |= smc_csr_from_bus(t.address, t.first_data()) & SmcUlogLsrErrors;
    end
  endfunction

  task run_phase(uvm_phase phase);
    if (sys_out_vif == null)
      `uvm_fatal(get_type_name(), {get_full_name(), ": SYS_OUT interface missing"})
    forever begin
      @(sys_out_vif.mon_cb);
      sample_count++;
      if (!armed) continue;
      if (sys_out_vif.aresetn !== 1'b1) begin
        shape_errors++;
        continue;
      end
      if (sys_out_vif.mon_cb.rvalid === 1'b1 && sys_out_vif.mon_cb.rready === 1'b1) begin
        bit [SmcSysOutIdWidth-1:0] id = sys_out_vif.mon_cb.rid;
        if (pending.exists(id) && pending[id] > 0) begin
          source_r++;
          if (sys_out_vif.mon_cb.rlast === 1'b1) pending[id]--;
          if (sys_out_vif.mon_cb.rresp != OCAH_AXI_RESP_OKAY) shape_errors++;
        end else shape_errors++;
      end
      if (sys_out_vif.mon_cb.arvalid === 1'b1 && sys_out_vif.mon_cb.arready === 1'b1) begin
        bit [63:0] addr = sys_out_vif.mon_cb.araddr;
        if (addr >= source && addr < source + extent) begin
          bit [SmcSysOutIdWidth-1:0] id = sys_out_vif.mon_cb.arid;
          if (!pending.exists(id)) pending[id] = 0;
          pending[id]++;
          source_ar++;
        end else background_ar++;
      end
    end
  endtask

  function void check_phase(uvm_phase phase);
    super.check_phase(phase);
    if (armed) `uvm_error("CHK-ULOG-CG-PENDING", context_string())
  endfunction
endclass : smc_uart_log_observer
