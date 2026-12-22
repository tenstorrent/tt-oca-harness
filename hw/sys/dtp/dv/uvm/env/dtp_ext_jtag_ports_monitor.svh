// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Passive monitor of the DTP ports for an external JTAG block. Waits for a
// change of an input for an external JTAG block, a lifecycle level, or the
// TDI that the SMC or SEP STAP host port receives. After the nonblocking
// assignments of that time step, it samples those inputs and the outputs of
// dtp_ext_jtag_ports_item, and publishes one item on item_ap. Changes in one
// time step give one item. The first time step gives no item: an output
// can hold X there until the design's first evaluation. An input that holds
// an X or Z bit is a fatal error. The monitor samples only in the build
// without the TAP, the one build that passes these inputs to the outputs,
// and only publishes. The cocotb twin is env/dtp_ext_jtag_ports_monitor.py.

class dtp_ext_jtag_ports_monitor extends ocah_monitor;
  `uvm_component_utils(dtp_ext_jtag_ports_monitor)

  uvm_analysis_port #(dtp_ext_jtag_ports_item) item_ap;

  // Handed by dtp_env: the control and scan interfaces, and the sampler of
  // the scan observables.
  virtual dtp_tb_if       tb_vif;
  virtual dtp_scan_if     scan_vif;
  dtp_scan_window_monitor scan_window;

  function new(string name = "dtp_ext_jtag_ports_monitor", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (tb_vif == null) `uvm_fatal(get_type_name(), "virtual dtp_tb_if `tb_vif` not set by the env")
    if (scan_vif == null)
      `uvm_fatal(get_type_name(), "virtual dtp_scan_if `scan_vif` not set by the env")
    if (scan_window == null)
      `uvm_fatal(get_type_name(), "dtp_scan_window_monitor `scan_window` not set by the env")
    item_ap = new("item_ap", this);
  endfunction

  task run_phase(uvm_phase phase);
    if (dtp_dv_cfg_pkg::JtagEnable) return;
    forever begin
      @(tb_vif.ext_jtag_clock_stop or tb_vif.ext_jtag_cla_clock_stop_en
        or tb_vif.ext_jtag_boot_stall_ovrd or tb_vif.ext_jtag_boot_stall
        or tb_vif.ext_jtag_ic_reset_smc_ovrd or tb_vif.ext_jtag_ic_reset_smc_val
        or tb_vif.ext_jtag_ic_reset_sep_ovrd or tb_vif.ext_jtag_ic_reset_sep_val
        or tb_vif.ext_jtag_smc_dmi_tdr_req or tb_vif.ext_jtag_smc_otp_dmi_tdr_req
        or tb_vif.ext_jtag_sep_otp_dmi_tdr_req or tb_vif.ext_jtag_smc_cpu_client_tap_ctrl
        or tb_vif.ext_jtag_smc_cpu_client_tdi or tb_vif.ext_jtag_sep_cpu_client_tap_ctrl
        or tb_vif.ext_jtag_sep_cpu_client_tdi or tb_vif.dbg_disable
        or scan_vif.jtag_stap_smc_host_tdi or scan_vif.jtag_stap_sep_host_tdi);
      if ($realtime == 0) continue;
      uvm_wait_for_nba_region();
      item_ap.write(sample ());
    end
  endtask

  protected function dtp_ext_jtag_ports_item sample ();
    dtp_ext_jtag_ports_item item = dtp_ext_jtag_ports_item::type_id::create("item");
    item.timestamp = $time;
    sample_inputs(item);
    sample_outputs(item);
    return item;
  endfunction

  protected function void sample_inputs(dtp_ext_jtag_ports_item item);
    item.inputs["ext_jtag_clock_stop"]               = 64'(tb_vif.ext_jtag_clock_stop);
    item.inputs["ext_jtag_cla_clock_stop_en"]        = 64'(tb_vif.ext_jtag_cla_clock_stop_en);
    item.inputs["ext_jtag_boot_stall_ovrd"]          = 64'(tb_vif.ext_jtag_boot_stall_ovrd);
    item.inputs["ext_jtag_boot_stall"]               = 64'(tb_vif.ext_jtag_boot_stall);
    item.inputs["ext_jtag_ic_reset_smc_ovrd"]        = 64'(tb_vif.ext_jtag_ic_reset_smc_ovrd);
    item.inputs["ext_jtag_ic_reset_smc_val"]         = 64'(tb_vif.ext_jtag_ic_reset_smc_val);
    item.inputs["ext_jtag_ic_reset_sep_ovrd"]        = 64'(tb_vif.ext_jtag_ic_reset_sep_ovrd);
    item.inputs["ext_jtag_ic_reset_sep_val"]         = 64'(tb_vif.ext_jtag_ic_reset_sep_val);
    item.inputs["ext_jtag_smc_dmi_tdr_req"]          = 64'(tb_vif.ext_jtag_smc_dmi_tdr_req);
    item.inputs["ext_jtag_smc_otp_dmi_tdr_req"]      = 64'(tb_vif.ext_jtag_smc_otp_dmi_tdr_req);
    item.inputs["ext_jtag_sep_otp_dmi_tdr_req"]      = 64'(tb_vif.ext_jtag_sep_otp_dmi_tdr_req);
    item.inputs["ext_jtag_smc_cpu_client_tap_ctrl"]  = 64'(tb_vif.ext_jtag_smc_cpu_client_tap_ctrl);
    item.inputs["ext_jtag_smc_cpu_client_tdi"]       = 64'(tb_vif.ext_jtag_smc_cpu_client_tdi);
    item.inputs["ext_jtag_sep_cpu_client_tap_ctrl"]  = 64'(tb_vif.ext_jtag_sep_cpu_client_tap_ctrl);
    item.inputs["ext_jtag_sep_cpu_client_tdi"]       = 64'(tb_vif.ext_jtag_sep_cpu_client_tdi);
    item.inputs["dbg_disable_stap_io"]               = 64'(tb_vif.dbg_disable_stap_io);
    item.inputs["dbg_disable_stap_smc"]              = 64'(tb_vif.dbg_disable_stap_smc);
    item.inputs["dbg_disable_stap_sep"]              = 64'(tb_vif.dbg_disable_stap_sep);
    item.inputs["dbg_disable_stap_extra"]            = 64'(tb_vif.dbg_disable_stap_extra);
    item.inputs["dbg_disable_stap_host"]             = 64'(tb_vif.dbg_disable_stap_host);
    item.inputs["dbg_disable_dft_secure"]            = 64'(tb_vif.dbg_disable_dft_secure);
    item.inputs["dbg_disable_dft_nonsecure"]         = 64'(tb_vif.dbg_disable_dft_nonsecure);
    item.inputs["dbg_disable_dfd"]                   = 64'(tb_vif.dbg_disable_dfd);
    item.inputs["dbg_disable_smc_jtag2axi"]          = 64'(tb_vif.dbg_disable_smc_jtag2axi);
    item.inputs["dbg_disable_smc_otp_jtag2axi"]      = 64'(tb_vif.dbg_disable_smc_otp_jtag2axi);
    item.inputs["dbg_disable_sep_otp_jtag2axi"]      = 64'(tb_vif.dbg_disable_sep_otp_jtag2axi);
    item.inputs["jtag_stap_smc_host_tdi"]            = 64'(scan_vif.jtag_stap_smc_host_tdi);
    item.inputs["jtag_stap_sep_host_tdi"]            = 64'(scan_vif.jtag_stap_sep_host_tdi);
    foreach (item.inputs[name])
    if ($isunknown(item.inputs[name]))
      `uvm_fatal(get_type_name(), $sformatf(
                 "input %s holds 0x%0h, which has an X or Z bit", name, item.inputs[name]))
  endfunction

  protected function void sample_outputs(dtp_ext_jtag_ports_item item);
    item.outputs["cla_clock_stop_en"]           = 64'(tb_vif.cla_clock_stop_en);
    item.outputs["jtag_boot_stall_ovrd"]        = 64'(tb_vif.jtag_boot_stall_ovrd);
    item.outputs["jtag_boot_stall"]             = 64'(tb_vif.jtag_boot_stall);
    item.outputs["jtag_ic_reset_smc_ovrd"]      = 64'(tb_vif.jtag_ic_reset_smc_ovrd);
    item.outputs["jtag_ic_reset_smc_ctrl_n"]    = 64'(tb_vif.jtag_ic_reset_smc_ctrl_n);
    item.outputs["jtag_ic_reset_sep_ovrd"]      = 64'(tb_vif.jtag_ic_reset_sep_ovrd);
    item.outputs["jtag_ic_reset_sep_ctrl_n"]    = 64'(tb_vif.jtag_ic_reset_sep_ctrl_n);
    item.outputs["jtag_ic_reset_ext_ovrd"]      = 64'(tb_vif.jtag_ic_reset_ext_ovrd);
    item.outputs["jtag_ic_reset_ext_ctrl_n"]    = 64'(tb_vif.jtag_ic_reset_ext_ctrl_n);
    item.outputs["jtag_stap_smc_tms"]           = 64'(scan_vif.jtag_stap_smc_tms);
    item.outputs["jtag_stap_smc_tck"]           = 64'(scan_vif.jtag_stap_smc_tck);
    item.outputs["jtag_stap_smc_trst_n"]        = 64'(scan_vif.jtag_stap_smc_trst_n);
    item.outputs["jtag_stap_smc_tdo"]           = 64'(scan_vif.jtag_stap_smc_tdo);
    item.outputs["jtag_stap_smc_tdo_oen"]       = 64'(scan_vif.jtag_stap_smc_tdo_oen);
    item.outputs["jtag_stap_sep_tms"]           = 64'(scan_vif.jtag_stap_sep_tms);
    item.outputs["jtag_stap_sep_tck"]           = 64'(scan_vif.jtag_stap_sep_tck);
    item.outputs["jtag_stap_sep_trst_n"]        = 64'(scan_vif.jtag_stap_sep_trst_n);
    item.outputs["jtag_stap_sep_tdo"]           = 64'(scan_vif.jtag_stap_sep_tdo);
    item.outputs["jtag_stap_sep_tdo_oen"]       = 64'(scan_vif.jtag_stap_sep_tdo_oen);
    item.outputs["ext_jtag_smc_cpu_client_tdo"] = 64'(tb_vif.ext_jtag_smc_cpu_client_tdo);
    item.outputs["ext_jtag_sep_cpu_client_tdo"] = 64'(tb_vif.ext_jtag_sep_cpu_client_tdo);
    item.outputs["sep_dmi_core_enable"]         = 64'(tb_vif.sep_dmi_core_enable);
    item.outputs["jtag_ptap_state"]             = 64'(tb_vif.tap_state);
    item.outputs["jtag_ptap_inst_decoded"]      = 64'(tb_vif.inst_decoded);
    foreach (dtp_ext_jtag_ports_item::ZeroOutputs[i]) begin
      string name = dtp_ext_jtag_ports_item::ZeroOutputs[i];
      item.outputs[name] = 64'(scan_window.sample_scan_signal(name));
    end
  endfunction

endclass : dtp_ext_jtag_ports_monitor
