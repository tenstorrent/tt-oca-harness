// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_jtag2axi_dm_csr_sweep_test: on every bridge the data and progbuf words
// read back what was written, each abstract command ends with cmderr 2,
// abstractauto runs the command again on an access, dmstatus reports the one
// unavailable hart, and the words and bits the Debug Module does not
// implement read 0. Every bridge records its own evidence, so a bridge the
// pass skipped fails at finalization. With +DTP_J2A_DM_SWEEP_CASE naming a
// reproducer, the fields fixed at 0 read 0 on the bridges the reproducer
// visits, and only those bridges record evidence.

class dtp_jtag2axi_dm_csr_sweep_test extends dtp_base_test;
  `uvm_component_utils(dtp_jtag2axi_dm_csr_sweep_test)

  function new(string name = "dtp_jtag2axi_dm_csr_sweep_test", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  virtual function void configure_test_cfg(dtp_test_cfg cfg);
    string names[$];
    string ids[$] = '{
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
        "CHK-J2A-FAULT-STATUS",
        "CHK-J2A-DM-RO"
    };
    super.configure_test_cfg(cfg);
    case (cfg.j2a_dm_sweep_case)
      "registers": begin
        names = '{"smc_otp", "sep_otp", "smc_axi"};
        ids.push_back("CHK-J2A-DM-RW");
        ids.push_back("CHK-J2A-DM-CMD");
      end
      "sbcs_zero_field", "sbdata1_absent":
      dtp_jtag2axi_dm_csr_sweep_test_seq::zero_field_targets(cfg.j2a_dm_sweep_case, names);
      default:
      `uvm_fatal(get_type_name(), {
                 "+DTP_J2A_DM_SWEEP_CASE=",
                 cfg.j2a_dm_sweep_case,
                 ": expected registers, sbcs_zero_field or sbdata1_absent"
                 })
    endcase
    foreach (names[i]) cfg.require_axi_ids(names[i], ids);
  endfunction

  virtual function ocah_sequence create_scenario_seq();
    return dtp_jtag2axi_dm_csr_sweep_test_seq::type_id::create("seq");
  endfunction

  virtual function string specific_loops_knob();
    return "DTP_JTAG2AXI_DM_CSR_SWEEP_TEST_LOOPS";
  endfunction

  virtual function string group_loops_knob();
    return "DTP_JTAG2AXI_TEST_LOOPS";
  endfunction

endclass : dtp_jtag2axi_dm_csr_sweep_test
