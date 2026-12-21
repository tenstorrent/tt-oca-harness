// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Ports of the DUT for an external JTAG block in the build under test. With
// JTAG_ENABLE at 1 the DTP reads none of these inputs: the DEBUG_CONTROL,
// boot-stall, IC_RESET and stop_clks outputs follow the TDRs of the DTP TAP,
// the bridges start no AXI request, the SMC and SEP STAP host pins do not
// follow the CPU client inputs, and the outputs for the external block keep
// their constant values.
//
// With JTAG_ENABLE at 0 the inputs drive those outputs instead. The SMC and
// SEP STAP host pins follow the CPU client inputs with no flop, and each CPU
// client TDO follows the STAP host TDI that the sequence drives. In the
// directed steps that TDI is the inverse of the CPU client TDI. The other
// JTAG pin, STAP and scan outputs keep their constant values. The DMI TDR
// requests stay at their tie-off values, so the bridges start no AXI request.
//
// cla_clock_stop_o, an output of both builds, is the OR of the clock-stop
// request lanes. The lifecycle levels stay open; dtp_jtag_ic_reset_gate_test
// covers them. Mirrors the cocotb dtp_ext_jtag_ports_test_seq.

class dtp_ext_jtag_ports_test_seq extends dtp_debug_tdr_base_test_seq;
  `uvm_object_utils(dtp_ext_jtag_ports_test_seq)

  // The inputs for an external JTAG block, packed in dtp_tb_if member order.
  typedef struct packed {
    logic clock_stop;
    logic cla_clock_stop_en;
    logic boot_stall_ovrd;
    logic boot_stall;
    logic [DtpNumSmcIcReset-1:0] ic_reset_smc_ovrd;
    logic [DtpNumSmcIcReset-1:0] ic_reset_smc_val;
    logic [DtpNumSepIcReset-1:0] ic_reset_sep_ovrd;
    logic [DtpNumSepIcReset-1:0] ic_reset_sep_val;
    jtag_tap_pkg::dmi_tdr_req_t smc_dmi_tdr_req;
    jtag_tap_pkg::dmi_tdr_req_t smc_otp_dmi_tdr_req;
    jtag_tap_pkg::dmi_tdr_req_t sep_otp_dmi_tdr_req;
    prim_jtag_pkg::jtag_tap_ctrl_t smc_cpu_client_tap_ctrl;
    logic smc_cpu_client_tdi;
    prim_jtag_pkg::jtag_tap_ctrl_t sep_cpu_client_tap_ctrl;
    logic sep_cpu_client_tdi;
  } ext_jtag_inputs_t;

  // The DEBUG_CONTROL fields the scenario writes.
  typedef struct packed {
    bit jtag_clock_stop;
    bit cla_clock_stop_en;
    bit boot_stall_ovrd;
    bit boot_stall;
  } debug_control_t;

  // One step of the scenario: the inputs, the TDR images and the clock-stop
  // request lines.
  typedef struct packed {
    ext_jtag_inputs_t inputs;
    debug_control_t debug_control;
    bit [IcResetPorts-1:0] reset_enable;
    bit [IcResetPorts-1:0] reset_control;
    bit [NumClkStopReq-1:0] clk_stop_req;
  } ext_jtag_stimulus_t;

  // The TDI of the SMC and SEP STAP host ports, which the sequence drives in
  // the build without the TAP.
  typedef struct packed {
    logic smc;
    logic sep;
  } stap_host_tdi_t;

  // The STAP host TDI at the start of the scenario.
  localparam stap_host_tdi_t StapHostTdiTieOffs = '0;

  // Their tie-off values (DTP port table): 0, except each IC_RESET slice
  // .val at all ones.
  localparam ext_jtag_inputs_t ExtJtagTieOffs = '{
      ic_reset_smc_val: '1,
      ic_reset_sep_val: '1,
      default: '0
  };

  // The SMC and SEP STAP host pins, which the CPU client inputs drive in the
  // JTAG_ENABLE 0 build (DTP port table).
  localparam int unsigned NumStapHostPins = 8;
  localparam string StapHostPins[NumStapHostPins] = '{
      "jtag_stap_smc_tms",
      "jtag_stap_smc_tck",
      "jtag_stap_smc_trst_n",
      "jtag_stap_smc_tdo",
      "jtag_stap_sep_tms",
      "jtag_stap_sep_tck",
      "jtag_stap_sep_trst_n",
      "jtag_stap_sep_tdo"
  };

  // The JTAG pin, STAP and scan outputs that the JTAG_ENABLE 0 build holds at
  // 0 (DTP port table).
  localparam int unsigned NumNoTapZeroOutputs = 44;
  localparam string NoTapZeroOutputs[NumNoTapZeroOutputs] = '{
      "jtag_bsr_select",
      "jtag_bsr_shift_en",
      "jtag_bsr_capture_en",
      "jtag_bsr_update_en",
      "jtag_bsr_run_test_idle",
      "jtag_bsr_test_logic_reset",
      "jtag_bsr_runbist",
      "jtag_bsr_chrst_n",
      "jtag_dft_secure_select",
      "jtag_dft_secure_shift_en",
      "jtag_dft_secure_capture_en",
      "jtag_dft_secure_update_en",
      "jtag_dft_select",
      "jtag_dft_shift_en",
      "jtag_dft_capture_en",
      "jtag_dft_update_en",
      "jtag_dft_run_test_idle",
      "jtag_dft_test_logic_reset",
      "jtag_dft_runbist",
      "jtag_dfd_select",
      "jtag_dfd_shift_en",
      "jtag_dfd_capture_en",
      "jtag_dfd_update_en",
      "jtag_stap_host_select",
      "jtag_stap_host_shift_en",
      "jtag_stap_host_capture_en",
      "jtag_stap_host_update_en",
      "jtag_stap_io_tms",
      "jtag_stap_io_tck",
      "jtag_stap_io_trst_n",
      "jtag_stap_io_tdo_oen",
      "jtag_stap_extra0_tms",
      "jtag_stap_extra0_tck",
      "jtag_stap_extra0_trst_n",
      "jtag_stap_extra0_tdo_oen",
      "jtag_stap_extra0_tdo",
      "jtag_stap_io_tdo",
      "jtag_tdo",
      "jtag_tdo_oen",
      "jtag_bsr_host_scan_out",
      "jtag_dft_secure_host_scan_out",
      "jtag_dft_host_scan_out",
      "jtag_dfd_host_scan_out",
      "jtag_stap_host_scan_out"
  };

  // Idle TCK cycles that let a value pass a two-stage synchronizer and an
  // output flop on TCK.
  localparam int unsigned SettleTckCycles = 4;

  function new(string name = "dtp_ext_jtag_ports_test_seq");
    super.new(name);
  endfunction

  // Drive every input for an external JTAG block.
  protected function void drive_ext_inputs(ext_jtag_inputs_t inputs);
    tb_vif.ext_jtag_clock_stop              = inputs.clock_stop;
    tb_vif.ext_jtag_cla_clock_stop_en       = inputs.cla_clock_stop_en;
    tb_vif.ext_jtag_boot_stall_ovrd         = inputs.boot_stall_ovrd;
    tb_vif.ext_jtag_boot_stall              = inputs.boot_stall;
    tb_vif.ext_jtag_ic_reset_smc_ovrd       = inputs.ic_reset_smc_ovrd;
    tb_vif.ext_jtag_ic_reset_smc_val        = inputs.ic_reset_smc_val;
    tb_vif.ext_jtag_ic_reset_sep_ovrd       = inputs.ic_reset_sep_ovrd;
    tb_vif.ext_jtag_ic_reset_sep_val        = inputs.ic_reset_sep_val;
    tb_vif.ext_jtag_smc_dmi_tdr_req         = inputs.smc_dmi_tdr_req;
    tb_vif.ext_jtag_smc_otp_dmi_tdr_req     = inputs.smc_otp_dmi_tdr_req;
    tb_vif.ext_jtag_sep_otp_dmi_tdr_req     = inputs.sep_otp_dmi_tdr_req;
    tb_vif.ext_jtag_smc_cpu_client_tap_ctrl = inputs.smc_cpu_client_tap_ctrl;
    tb_vif.ext_jtag_smc_cpu_client_tdi      = inputs.smc_cpu_client_tdi;
    tb_vif.ext_jtag_sep_cpu_client_tap_ctrl = inputs.sep_cpu_client_tap_ctrl;
    tb_vif.ext_jtag_sep_cpu_client_tdi      = inputs.sep_cpu_client_tdi;
  endfunction

  // Drive the TDI of the SMC and SEP STAP host ports.
  protected function void drive_stap_host_tdi(stap_host_tdi_t host_tdi);
    tb_vif.stap_smc_host_tdi = host_tdi.smc;
    tb_vif.stap_sep_host_tdi = host_tdi.sep;
  endfunction

  // The STAP host TDI of each CPU at the inverse of its CPU client TDI.
  protected function stap_host_tdi_t host_tdi_inverse_of_cpu_client_tdi(ext_jtag_inputs_t inputs);
    return '{smc: ~inputs.smc_cpu_client_tdi, sep: ~inputs.sep_cpu_client_tdi};
  endfunction

  // The inputs for an external JTAG block, one hex value per field.
  protected function string format_ext_inputs(ext_jtag_inputs_t inputs);
    string text;
    text = $sformatf("clock_stop=%0h cla_clock_stop_en=%0h boot_stall_ovrd=%0h boot_stall=%0h",
                     inputs.clock_stop, inputs.cla_clock_stop_en, inputs.boot_stall_ovrd,
                     inputs.boot_stall);
    text = {text, $sformatf(" ic_reset_smc ovrd=0x%0h val=0x%0h ic_reset_sep ovrd=0x%0h val=0x%0h",
                            inputs.ic_reset_smc_ovrd, inputs.ic_reset_smc_val,
                            inputs.ic_reset_sep_ovrd, inputs.ic_reset_sep_val)};
    text = {text, $sformatf(" dmi_tdr_req smc=0x%0h smc_otp=0x%0h sep_otp=0x%0h",
                            inputs.smc_dmi_tdr_req, inputs.smc_otp_dmi_tdr_req,
                            inputs.sep_otp_dmi_tdr_req)};
    text = {text, $sformatf(" cpu_client smc tap_ctrl=0x%0h tdi=%0h sep tap_ctrl=0x%0h tdi=%0h",
                            inputs.smc_cpu_client_tap_ctrl, inputs.smc_cpu_client_tdi,
                            inputs.sep_cpu_client_tap_ctrl, inputs.sep_cpu_client_tdi)};
    return text;
  endfunction

  // A seeded random value of every input for an external JTAG block.
  protected function ext_jtag_inputs_t random_ext_inputs();
    ext_jtag_inputs_t inputs = '0;
    for (int unsigned lsb = 0; lsb < $bits(inputs); lsb += 32) begin
      inputs = inputs | ($bits(inputs)'($urandom) << lsb);
    end
    return inputs;
  endfunction

  // A seeded random step: inputs, TDR images and request lines.
  protected function ext_jtag_stimulus_t random_stimulus();
    ext_jtag_stimulus_t stimulus;
    stimulus.inputs        = random_ext_inputs();
    stimulus.debug_control = debug_control_t'($bits(debug_control_t)'($urandom));
    stimulus.reset_enable  = IcResetPorts'($urandom);
    stimulus.reset_control = IcResetPorts'($urandom);
    stimulus.clk_stop_req  = NumClkStopReq'($urandom);
    return stimulus;
  endfunction

  // The request-VALID counters of the three JTAG2AXI bridge ports.
  protected function void sample_bridge_request_counts(output bit [31:0] counts[string]);
    counts["smc_axi_awvalid_count"]      = tb_vif.smc_axi_awvalid_count;
    counts["smc_axi_wvalid_count"]       = tb_vif.smc_axi_wvalid_count;
    counts["smc_axi_arvalid_count"]      = tb_vif.smc_axi_arvalid_count;
    counts["smc_otp_axil_awvalid_count"] = tb_vif.smc_otp_axil_awvalid_count;
    counts["smc_otp_axil_wvalid_count"]  = tb_vif.smc_otp_axil_wvalid_count;
    counts["smc_otp_axil_arvalid_count"] = tb_vif.smc_otp_axil_arvalid_count;
    counts["sep_otp_axil_awvalid_count"] = tb_vif.sep_otp_axil_awvalid_count;
    counts["sep_otp_axil_wvalid_count"]  = tb_vif.sep_otp_axil_wvalid_count;
    counts["sep_otp_axil_arvalid_count"] = tb_vif.sep_otp_axil_arvalid_count;
  endfunction

  // Drive the inputs and the TDR images, then record every output they set.
  protected task apply_and_check(ext_jtag_stimulus_t stimulus, string context_s);
    debug_control_t debug_control = stimulus.debug_control;
    bit [63:0] expected[string];
    bit [63:0] written;
    bit expected_stop = debug_control.jtag_clock_stop || (stimulus.clk_stop_req != '0);
    `uvm_info(get_type_name(),
              $sformatf("%s %s debug_control=0b%04b enable=0b%03b control=0b%03b req=0x%03h",
                        context_s, format_ext_inputs(stimulus.inputs), debug_control,
                        stimulus.reset_enable, stimulus.reset_control, stimulus.clk_stop_req),
              UVM_LOW)
    drive_ext_inputs(stimulus.inputs);
    write_debug_control(pack_debug_control(
                        .boot_stall(debug_control.boot_stall),
                        .boot_stall_ovrd(debug_control.boot_stall_ovrd),
                        .cla_clock_stop_en(debug_control.cla_clock_stop_en),
                        .jtag_clock_stop(debug_control.jtag_clock_stop)
                        ));
    write_ic_reset(1'b1, stimulus.reset_enable, stimulus.reset_control, written);
    set_clk_stop_requests(stimulus.clk_stop_req);
    wait_for_signal_value("stop_clks", expected_stop, .context_s(context_s),
                          .check_id("CHK-EXT-JTAG-PORTS"));

    expected_ic_reset_outputs(stimulus.reset_enable, stimulus.reset_control, '0, expected);
    expected["cla_clock_stop_en"]            = 64'(debug_control.cla_clock_stop_en);
    expected["jtag_boot_stall_ovrd"]         = 64'(debug_control.boot_stall_ovrd);
    expected["jtag_boot_stall"]              = 64'(debug_control.boot_stall);
    expected["ext_jtag_smc_dmi_tdr_rsp"]     = 64'd0;
    expected["ext_jtag_smc_otp_dmi_tdr_rsp"] = 64'd0;
    expected["ext_jtag_sep_otp_dmi_tdr_rsp"] = 64'd0;
    expected["ext_jtag_smc_cpu_client_tdo"]  = 64'd0;
    expected["ext_jtag_sep_cpu_client_tdo"]  = 64'd0;
    expected["sep_dmi_core_enable"]          = 64'd1;
    foreach (expected[name]) begin
      family_check("CHK-EXT-JTAG-PORTS", name, sample_dbg_signal(name), expected[name], context_s);
    end
    family_check("CHK-DBG-PIN", "cla_clock_stop", sample_dbg_signal("cla_clock_stop"),
                 64'(stimulus.clk_stop_req != '0), context_s);
    check_stap_host_pins_hold(stimulus.inputs, context_s);
  endtask

  // Invert the CPU client inputs and record that no STAP host pin follows
  // them. A pin can change only through a path from these inputs, or through
  // TCK cycles.
  protected task check_stap_host_pins_hold(ext_jtag_inputs_t inputs, string context_s);
    bit [63:0] held[string];
    foreach (StapHostPins[pin]) begin
      held[StapHostPins[pin]] = sample_dbg_signal(StapHostPins[pin]);
    end
    check_after_cpu_client_inversion(inputs, held, context_s);
  endtask

  // Invert the CPU client inputs and record that the STAP host pins follow
  // them with no flop. The STAP host TDI holds, so each CPU client TDO holds
  // too.
  protected task check_stap_host_pins_follow(ext_jtag_inputs_t inputs, stap_host_tdi_t host_tdi,
                                             string context_s);
    bit [63:0] expected[string];
    expected_cpu_debug_tap_pins(inverted_cpu_client_inputs(inputs), host_tdi, expected);
    check_after_cpu_client_inversion(inputs, expected, context_s);
  endtask

  // Invert the CPU client inputs at a falling edge of the system clock and
  // record `expected` in that time step, after uvm_wait_for_nba_region lets a
  // combinational path settle, and again after idle TCK and system clock
  // cycles for a path through a flop. Then restore the inputs.
  protected task check_after_cpu_client_inversion(ext_jtag_inputs_t inputs,
                                                  bit [63:0] expected[string], string context_s);
    wait_sys_falling_edge();
    drive_ext_inputs(inverted_cpu_client_inputs(inputs));
    uvm_wait_for_nba_region();
    record_cpu_client_inversion(expected, {context_s, " in the drive time step"});
    settle_on_both_clocks();
    record_cpu_client_inversion(expected, {context_s, " after settling"});
    drive_ext_inputs(inputs);
  endtask

  // Record each output in `expected` with the CPU client inputs inverted.
  protected function void record_cpu_client_inversion(bit [63:0] expected[string],
                                                      string context_s);
    foreach (expected[name]) begin
      string check_name = {name, " with the CPU client inputs inverted"};
      family_check("CHK-EXT-JTAG-PORTS", check_name, sample_dbg_signal(name), expected[name],
                   context_s);
    end
  endfunction

  // `inputs` with every bit of the CPU client inputs inverted.
  protected function ext_jtag_inputs_t inverted_cpu_client_inputs(ext_jtag_inputs_t inputs);
    ext_jtag_inputs_t inverted = inputs;
    inverted.smc_cpu_client_tap_ctrl = ~inputs.smc_cpu_client_tap_ctrl;
    inverted.smc_cpu_client_tdi      = ~inputs.smc_cpu_client_tdi;
    inverted.sep_cpu_client_tap_ctrl = ~inputs.sep_cpu_client_tap_ctrl;
    inverted.sep_cpu_client_tdi      = ~inputs.sep_cpu_client_tdi;
    return inverted;
  endfunction

  // Idle TCK cycles in Run-Test/Idle, then system clock cycles, so that a
  // path through a flop on either clock reaches the outputs. Without the TAP,
  // the TCK of the JTAG pins clocks no logic of the DUT.
  protected task settle_on_both_clocks();
    if (dtp_dv_cfg_pkg::JtagEnable) begin
      for (int unsigned i = 0; i < SettleTckCycles; i++) step(1'b0);
    end
    wait_sys_cycles();
  endtask

  // The SMC and SEP STAP host pins and CPU client TDOs that the inputs and
  // the STAP host TDI set without the TAP.
  protected function void expected_cpu_debug_tap_pins(
      ext_jtag_inputs_t inputs, stap_host_tdi_t host_tdi, ref bit [63:0] expected[string]);
    expected["jtag_stap_smc_tms"]           = 64'(inputs.smc_cpu_client_tap_ctrl.tms);
    expected["jtag_stap_smc_tck"]           = 64'(inputs.smc_cpu_client_tap_ctrl.tck);
    expected["jtag_stap_smc_trst_n"]        = 64'(inputs.smc_cpu_client_tap_ctrl.trst_n);
    expected["jtag_stap_smc_tdo"]           = 64'(inputs.smc_cpu_client_tdi);
    expected["jtag_stap_smc_tdo_oen"]       = 64'd0;
    expected["ext_jtag_smc_cpu_client_tdo"] = 64'(host_tdi.smc);
    expected["jtag_stap_sep_tms"]           = 64'(inputs.sep_cpu_client_tap_ctrl.tms);
    expected["jtag_stap_sep_tck"]           = 64'(inputs.sep_cpu_client_tap_ctrl.tck);
    expected["jtag_stap_sep_trst_n"]        = 64'(inputs.sep_cpu_client_tap_ctrl.trst_n);
    expected["jtag_stap_sep_tdo"]           = 64'(inputs.sep_cpu_client_tdi);
    expected["jtag_stap_sep_tdo_oen"]       = 64'd0;
    expected["ext_jtag_sep_cpu_client_tdo"] = 64'(host_tdi.sep);
  endfunction

  // The JTAG pin, STAP and scan outputs that the build without the TAP holds.
  protected function void no_tap_constants(ref bit [63:0] expected[string]);
    foreach (NoTapZeroOutputs[i]) expected[NoTapZeroOutputs[i]] = 64'd0;
    expected["jtag_ptap_state"]        = 64'(TEST_LOGIC_RESET);
    expected["jtag_ptap_inst_decoded"] = 64'h1 << int'(IDCODE_INSTR);
  endfunction

  // `inputs` with each DMI TDR request at its tie-off value.
  protected function ext_jtag_inputs_t with_dmi_requests_tied_off(ext_jtag_inputs_t inputs);
    ext_jtag_inputs_t tied = inputs;
    tied.smc_dmi_tdr_req     = ExtJtagTieOffs.smc_dmi_tdr_req;
    tied.smc_otp_dmi_tdr_req = ExtJtagTieOffs.smc_otp_dmi_tdr_req;
    tied.sep_otp_dmi_tdr_req = ExtJtagTieOffs.sep_otp_dmi_tdr_req;
    return tied;
  endfunction

  // Drive the inputs, the STAP host TDI and the request lines, then record
  // every output they set.
  protected task apply_and_check_without_tap(ext_jtag_inputs_t inputs, stap_host_tdi_t host_tdi,
                                             bit [NumClkStopReq-1:0] clk_stop_req,
                                             string context_s);
    bit [63:0] expected[string];
    bit [IcResetPorts-1:0] reset_enable;
    bit [IcResetPorts-1:0] reset_control;
    bit expected_stop = inputs.clock_stop || (clk_stop_req != '0);
    ic_reset_slice_inputs_t slice_inputs = '{
        smc_ovrd: inputs.ic_reset_smc_ovrd[0],
        smc_val: inputs.ic_reset_smc_val[0],
        sep_ovrd: inputs.ic_reset_sep_ovrd[0],
        sep_val: inputs.ic_reset_sep_val[0]
    };
    `uvm_info(get_type_name(), $sformatf("%s %s stap_host_tdi smc=%0h sep=%0h req=0x%03h",
                                         context_s, format_ext_inputs(inputs), host_tdi.smc,
                                         host_tdi.sep, clk_stop_req), UVM_LOW)
    drive_ext_inputs(inputs);
    drive_stap_host_tdi(host_tdi);
    set_clk_stop_requests(clk_stop_req);
    wait_for_signal_value("stop_clks", expected_stop, .context_s(context_s),
                          .check_id("CHK-EXT-JTAG-PORTS"));

    ic_reset_image_of_inputs(slice_inputs, reset_enable, reset_control);
    expected_ic_reset_outputs(reset_enable, reset_control, '0, expected);
    expected["cla_clock_stop_en"]    = 64'(inputs.cla_clock_stop_en);
    expected["jtag_boot_stall_ovrd"] = 64'(inputs.boot_stall_ovrd);
    expected["jtag_boot_stall"]      = 64'(inputs.boot_stall);
    expected_cpu_debug_tap_pins(inputs, host_tdi, expected);
    no_tap_constants(expected);
    expected["sep_dmi_core_enable"] = 64'(expected_sep_dmi_core_enable('0));
    foreach (expected[name]) begin
      family_check("CHK-EXT-JTAG-PORTS", name, sample_dbg_signal(name), expected[name], context_s);
    end
    family_check("CHK-DBG-PIN", "cla_clock_stop", sample_dbg_signal("cla_clock_stop"),
                 64'(clk_stop_req != '0), context_s);
    check_stap_host_pins_follow(inputs, host_tdi, context_s);
  endtask

  // Drive seeded random inputs, TDR images and request lines, and check each.
  protected task run_random_iterations();
    for (int unsigned idx = 1; idx <= random_count; idx++) begin
      log_iteration(idx, random_count, "random inputs and images");
      apply_and_check(random_stimulus(), $sformatf("random#%0d", idx));
    end
  endtask

  // Drive seeded random inputs, with the DMI requests tied off, and request
  // lines, and check each.
  protected task run_random_iterations_without_tap();
    ext_jtag_inputs_t inputs;
    stap_host_tdi_t host_tdi;
    bit [NumClkStopReq-1:0] clk_stop_req;
    for (int unsigned idx = 1; idx <= random_count; idx++) begin
      log_iteration(idx, random_count, "random inputs");
      inputs = with_dmi_requests_tied_off(random_ext_inputs());
      host_tdi = stap_host_tdi_t'($urandom);
      clk_stop_req = NumClkStopReq'($urandom);
      apply_and_check_without_tap(inputs, host_tdi, clk_stop_req, $sformatf("random#%0d", idx));
    end
  endtask

  // Record that no request-VALID count of a bridge port changed.
  protected function void check_no_bridge_request(bit [31:0] counts_before[string]);
    bit [31:0] counts_after[string];
    sample_bridge_request_counts(counts_after);
    foreach (counts_before[name]) begin
      family_check("CHK-EXT-JTAG-PORTS", {name, " change"},
                   64'(counts_after[name] - counts_before[name]), 64'd0, $sformatf(
                   "before=%0d after=%0d", counts_before[name], counts_after[name]));
    end
  endfunction

  task body();
    string required[$] = {"CHK-EXT-JTAG-PORTS", "CHK-DBG-PIN"};
    seed_scenario_rng();
    // Without the TAP no IR or DR scan exists, so the scan cross-check stays
    // off.
    attach_family_checker(required, .use_scan_crosscheck(dtp_dv_cfg_pkg::JtagEnable));
    if (dtp_dv_cfg_pkg::JtagEnable) check_build_with_tap();
    else check_build_without_tap();
    finalize_family_checker();
  endtask

  // The default build: the TDRs drive the outputs and the inputs are ignored.
  protected task check_build_with_tap();
    bit [31:0] counts_before[string];
    `uvm_info(get_type_name(), "=== External JTAG block ports, default build ===", UVM_LOW)

    log_step("1", "Reset the TAP, open every level, and take the bridge request counts");
    reset_to_tlr();
    enable_all_debug();
    sample_bridge_request_counts(counts_before);

    log_step("2", "Drive every input at all ones with the TDRs at their reset values");
    apply_and_check(
        '{
            inputs: '1,
            debug_control: '0,
            reset_enable: '1,
            reset_control: '1,
            clk_stop_req: '0
        },
        "inputs all ones, TDRs at reset");

    log_step("3", "Tie every input off with the TDRs set and every request line high");
    apply_and_check(
        '{
            inputs: ExtJtagTieOffs,
            debug_control: '1,
            reset_enable: '0,
            reset_control: '0,
            clk_stop_req: '1
        },
        "inputs tied off, TDRs set");

    log_step("4", "Run seeded random inputs, TDR images and request vectors");
    run_random_iterations();

    log_step("5", "Tie the inputs off and restore the TDRs and the requests");
    apply_and_check(
        '{
            inputs: ExtJtagTieOffs,
            debug_control: '0,
            reset_enable: '1,
            reset_control: '1,
            clk_stop_req: '0
        },
        "restored");

    log_step("6", "Check that the bridges started no AXI request");
    check_no_bridge_request(counts_before);
    `uvm_info(
        get_type_name(),
        $sformatf(
            "Summary: external JTAG block ports, default build: directed_vectors=3 random_iterations=%0d",
            random_count), UVM_LOW)
  endtask

  // The build without the TAP: the inputs drive the outputs.
  protected task check_build_without_tap();
    bit [31:0] counts_before[string];
    ext_jtag_inputs_t all_ones = with_dmi_requests_tied_off('1);
    stap_host_tdi_t host_tdi;
    `uvm_info(get_type_name(), "=== External JTAG block ports, build without the TAP ===", UVM_LOW)

    log_step("1", "Open every level and take the bridge request counts");
    enable_all_debug();
    sample_bridge_request_counts(counts_before);

    log_step("2", "Drive every input at all ones, except the DMI requests");
    host_tdi = host_tdi_inverse_of_cpu_client_tdi(all_ones);
    apply_and_check_without_tap(all_ones, host_tdi, '0, "inputs all ones");

    log_step("3", "Tie every input off with every request line high");
    host_tdi = host_tdi_inverse_of_cpu_client_tdi(ExtJtagTieOffs);
    apply_and_check_without_tap(ExtJtagTieOffs, host_tdi, '1, "inputs tied off");

    log_step("4", "Run seeded random inputs and request vectors");
    run_random_iterations_without_tap();

    log_step("5", "Tie the inputs off and clear the requests");
    apply_and_check_without_tap(ExtJtagTieOffs, StapHostTdiTieOffs, '0, "restored");

    log_step("6", "Check that the bridges started no AXI request");
    check_no_bridge_request(counts_before);
    `uvm_info(
        get_type_name(),
        $sformatf(
            "Summary: external JTAG block ports, build without the TAP: directed_vectors=3 random_iterations=%0d",
            random_count), UVM_LOW)
  endtask

endclass : dtp_ext_jtag_ports_test_seq
