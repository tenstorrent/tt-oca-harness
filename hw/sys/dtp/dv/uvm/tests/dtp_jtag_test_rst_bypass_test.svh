// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_jtag_test_rst_bypass_test — in test mode the TAP resets follow TRST, and
// each debug disable keeps its path closed. The scenario runs once: the
// instruction rounds and the debug-disable rows are its seeded iterations.

class dtp_jtag_test_rst_bypass_test extends dtp_base_test;
  `uvm_component_utils(dtp_jtag_test_rst_bypass_test)

  function new(string name = "dtp_jtag_test_rst_bypass_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  virtual function void configure_test_cfg(dtp_test_cfg cfg);
    super.configure_test_cfg(cfg);
    cfg.require_jtag_ids('{"CHK-TAP-STATE", "CHK-TAP-RESET-TLR", "CHK-RESET-COUNT",
                         "CHK-SCAN-IR-LEN", "CHK-SCAN-DR-LEN"});
    cfg.require_feature(DtpFeatureIrDecode);
    cfg.require_feature(DtpFeatureIdcode);
    cfg.require_feature(DtpFeatureBypass);
    cfg.require_feature(DtpFeatureTapReset);
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    dtp_jtag_test_rst_bypass_test_seq seq = dtp_jtag_test_rst_bypass_test_seq::type_id::create(
        "jtag_test_rst_bypass"
    );
    seq.instruction_rounds = test_cfg.test_rst_bypass_rounds;
    seq.multi_hot_rows     = test_cfg.scan_matrix_multi_hot_rows;
    return seq;
  endfunction

  task run_phase(uvm_phase phase);
    phase.raise_objection(this, {get_type_name(), " running"});
    run_single_scenario();
    phase.drop_objection(this, {get_type_name(), " done"});
  endtask

endclass : dtp_jtag_test_rst_bypass_test
