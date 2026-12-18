// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Ports of the DUT for an external JTAG block in the default build. With
// JTAG_ENABLE at 1 the DTP reads none of these inputs: the DEBUG_CONTROL,
// boot-stall, IC_RESET and stop_clks outputs follow the TDRs of the DTP TAP,
// the bridges start no AXI request, the SMC and SEP STAP host pins do not
// follow the CPU client inputs, and the outputs for the external block keep
// their constant values. cla_clock_stop_o, an output of both builds, is the
// OR of the clock-stop request lanes. The lifecycle levels stay open;
// dtp_jtag_ic_reset_gate_test covers them. Mirrors the cocotb
// dtp_ext_jtag_ports_test_seq.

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
  // them. TCK is idle, so a pin can change only through a path from these
  // inputs. The inputs change at a falling edge of the system clock. The
  // pins are judged in that time step, after uvm_wait_for_nba_region lets a
  // combinational path settle, and again after system clock cycles for a
  // path through a flop.
  protected task check_stap_host_pins_hold(ext_jtag_inputs_t inputs, string context_s);
    ext_jtag_inputs_t inverted = inputs;
    bit [63:0] held[NumStapHostPins];
    foreach (StapHostPins[pin]) begin
      held[pin] = sample_dbg_signal(StapHostPins[pin]);
    end
    inverted.smc_cpu_client_tap_ctrl = ~inputs.smc_cpu_client_tap_ctrl;
    inverted.smc_cpu_client_tdi      = ~inputs.smc_cpu_client_tdi;
    inverted.sep_cpu_client_tap_ctrl = ~inputs.sep_cpu_client_tap_ctrl;
    inverted.sep_cpu_client_tdi      = ~inputs.sep_cpu_client_tdi;
    wait_sys_falling_edge();
    drive_ext_inputs(inverted);
    uvm_wait_for_nba_region();
    record_stap_host_pins(held, {context_s, " in the drive time step"});
    wait_sys_cycles();
    record_stap_host_pins(held, {context_s, " after settling"});
    drive_ext_inputs(inputs);
  endtask

  // Record each STAP host pin against its value before the inputs were
  // inverted.
  protected function void record_stap_host_pins(bit [63:0] held[NumStapHostPins], string context_s);
    foreach (StapHostPins[pin]) begin
      string check_name = {StapHostPins[pin], " with the CPU client inputs inverted"};
      family_check("CHK-EXT-JTAG-PORTS", check_name, sample_dbg_signal(StapHostPins[pin]),
                   held[pin], context_s);
    end
  endfunction

  // Drive seeded random inputs, TDR images and request lines, and check each.
  protected task run_random_iterations();
    for (int unsigned idx = 1; idx <= random_count; idx++) begin
      log_iteration(idx, random_count, "random inputs and images");
      apply_and_check(random_stimulus(), $sformatf("random#%0d", idx));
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
    bit [31:0] counts_before[string];
    seed_scenario_rng();
    attach_family_checker(required);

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

    log_step("5", "Check that the bridges started no AXI request");
    check_no_bridge_request(counts_before);

    log_step("6", "Tie the inputs off and restore the TDRs and the requests");
    apply_and_check(
        '{
            inputs: ExtJtagTieOffs,
            debug_control: '0,
            reset_enable: '1,
            reset_control: '1,
            clk_stop_req: '0
        },
        "restored");
    finalize_family_checker();
  endtask

endclass : dtp_ext_jtag_ports_test_seq
