// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Passive monitor of the TAP reset inputs and of the two TAP resets the DTP
// drives. Waits for a change of TRST, the power-on reset, the test-mode
// reset bypass, rst_n or chrst_n. After the nonblocking assignments of that
// time step, it samples all five and publishes one item on item_ap. Changes
// in one time step give one item. The first time step gives no item: an
// output can hold X there until the design's first evaluation. An input that
// holds an X or Z bit is a fatal error. The monitor samples only in the build
// with the test-mode reset bypass, the one build whose resets the reference
// model predicts, and only publishes. The cocotb twin is
// env/dtp_tap_reset_monitor.py.

class dtp_tap_reset_monitor extends ocah_monitor;
  `uvm_component_utils(dtp_tap_reset_monitor)

  uvm_analysis_port #(dtp_tap_reset_item) item_ap;

  // Handed by dtp_env: the control, scan and primary TAP interfaces.
  virtual dtp_tb_if    tb_vif;
  virtual dtp_scan_if  scan_vif;
  virtual ocah_jtag_if jtag_vif;

  function new(string name = "dtp_tap_reset_monitor", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (tb_vif == null) `uvm_fatal(get_type_name(), "virtual dtp_tb_if `tb_vif` not set by the env")
    if (scan_vif == null)
      `uvm_fatal(get_type_name(), "virtual dtp_scan_if `scan_vif` not set by the env")
    if (jtag_vif == null)
      `uvm_fatal(get_type_name(), "virtual ocah_jtag_if `jtag_vif` not set by the env")
    item_ap = new("item_ap", this);
  endfunction

  task run_phase(uvm_phase phase);
    if (!dtp_dv_cfg_pkg::TestRstBypassEnable) return;
    forever begin
      @(jtag_vif.trst_n or tb_vif.por_rst_n or tb_vif.tlr_rst_bypassed
        or scan_vif.jtag_bsr_rst_n or scan_vif.jtag_bsr_chrst_n);
      if ($realtime == 0) continue;
      uvm_wait_for_nba_region();
      item_ap.write(sample ());
    end
  endtask

  protected function dtp_tap_reset_item sample ();
    dtp_tap_reset_item item = dtp_tap_reset_item::type_id::create("item");
    if ($isunknown({jtag_vif.trst_n, tb_vif.por_rst_n, tb_vif.tlr_rst_bypassed}))
      `uvm_fatal(get_type_name(), $sformatf(
                 "a reset input holds X or Z: trst_n=%0b pwr_on_rst_n=%0b tlr_rst_bypassed=%0b",
                 jtag_vif.trst_n,
                 tb_vif.por_rst_n,
                 tb_vif.tlr_rst_bypassed
                 ))
    item.timestamp        = $time;
    item.trst_n           = jtag_vif.trst_n;
    item.pwr_on_rst_n     = tb_vif.por_rst_n;
    item.tlr_rst_bypassed = tb_vif.tlr_rst_bypassed;
    item.rst_n            = scan_vif.jtag_bsr_rst_n;
    item.chrst_n          = scan_vif.jtag_bsr_chrst_n;
    return item;
  endfunction

endclass : dtp_tap_reset_monitor
