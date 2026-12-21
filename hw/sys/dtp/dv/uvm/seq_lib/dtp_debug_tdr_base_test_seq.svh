// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Debug-TDR helper base sequence for the DTP SV-UVM flow — the SV analogue
// of the cocotb dtp_debug_tdr_base_test_seq. Layers TMP_STATUS, IC_RESET,
// DEBUG_CONTROL, and CAPS TDR access/pack/decode helpers plus the
// debug-observable sampling surface on top of the basic-JTAG family layer
// (dtp_jtag_base_test_seq); the TDR accesses are dtp_jtag_read_tdr_seq /
// dtp_jtag_write_tdr_seq operations started through the base virtual
// sequence:
//
//   * DEBUG_CONTROL[4:0]: writable boot_stall/boot_stall_ovrd/
//     cla_clock_stop_en/jtag_clock_stop bits plus the read-only
//     cla_clock_stop status bit;
//   * IC_RESET[6:0]: reset_hold plus one {enable, control} pair per
//     default slice in EXT, SEP, SMC order;
//   * JTAG_CAPS[59:0]: read-only capability TDR compared against the
//     bench's DTP configuration (dtp_dv_cfg_pkg);
//   * pin observables through dtp_tb_if (stop_clks, cla_clock_stop_en,
//     boot-stall pair, flattened IC_RESET slices) with a bounded poll
//     (stop_clks is a clk_i register, so clock-stop checks poll until it
//     settles), the CLA clock-stop request vector drive, and the tb_top
//     stop_clks change counters.
//
// All comparisons land named family evidence (CHK-DBG-TDR / CHK-DBG-PIN /
// CHK-DBG-STOP-EDGE / CHK-CAPS / CHK-CAPS-RO / CHK-IC-RESET-GATE plus the
// shared TMP ids and CHK-TMP-CHRST), so the group honors the
// +DTP_JTAG_FAMILY_CHECKER_NEGATIVE falsifiability hook.

class dtp_debug_tdr_base_test_seq extends dtp_jtag_base_test_seq;
  `uvm_object_utils(dtp_debug_tdr_base_test_seq)

  // Register sizes: DEBUG_CONTROL from the interface-unit instruction table;
  // IC_RESET is reset_hold plus one {enable, control} pair per port
  // ("IC_RESET Support" table), one SMC, one SEP, and one external port in
  // the bench's DTP configuration; JTAG_CAPS[59:0] from the "JTAG
  // Capabilities" table.
  localparam int unsigned DebugControlLen = 5;
  localparam int unsigned IcResetPorts = DtpNumSmcIcReset + DtpNumSepIcReset + DtpNumExtIcReset;
  localparam int unsigned IcResetLen = 2 * IcResetPorts + 1;
  localparam int unsigned JtagCapsLen = 60;
  localparam int unsigned NumClkStopReq = DtpNumClkStopReq;

  // DEBUG_CONTROL bit positions.
  localparam int unsigned DbgBootStallBit = 0;
  localparam int unsigned DbgBootStallOvrdBit = 1;
  localparam int unsigned DbgClaClockStopEnBit = 2;
  localparam int unsigned DbgJtagClockStopBit = 3;
  localparam int unsigned DbgClaClockStopBit = 4;

  // IC_RESET slice order (bit 0 = reset_hold; then {enable, control}
  // pairs): EXT=0, SEP=1, SMC=2.
  typedef enum int unsigned {
    ICR_EXT = 0,
    ICR_SEP = 1,
    ICR_SMC = 2
  } icr_port_e;

  // The IC_RESET slice inputs for an external JTAG block, one bit each in the
  // bench configuration.
  typedef struct packed {
    bit smc_ovrd;
    bit smc_val;
    bit sep_ovrd;
    bit sep_val;
  } ic_reset_slice_inputs_t;

  // Observables already reported X in this pass (one error per name).
  protected bit m_x_reported[string];

  function new(string name = "dtp_debug_tdr_base_test_seq");
    super.new(name);
  endfunction

  // --- TMP_STATUS (read_tmp_status is in dtp_jtag_base_test_seq) ----------
  task write_tmp_status(bit [1:0] value);
    write_tdr(6'(TMP_STATUS_INSTR), TmpStatusLen, 64'(value));
  endtask

  // Read TMP_STATUS once and record both bits (CHK-TMP-PERSIST,
  // CHK-TMP-ESCAPE).
  task check_tmp_status(input bit persistence, input bit bypass_escape,
                        input bit [1:0] shift_value = 2'b00, input string context_s = "");
    bit observed_persistence, observed_escape;
    read_tmp_status(observed_persistence, observed_escape, shift_value);
    family_check("CHK-TMP-PERSIST", "TMP_STATUS.persistence", 64'(observed_persistence),
                 64'(persistence), context_s);
    family_check("CHK-TMP-ESCAPE", "TMP_STATUS.bypass_escape", 64'(observed_escape),
                 64'(bypass_escape), context_s);
  endtask

  // CHK-DBG-TDR: an IDCODE read returns the configured identification in
  // all 32 bits.
  task check_idcode_value(output bit [63:0] idcode, input string context_s = "");
    read_idcode(idcode);
    family_check("CHK-DBG-TDR", "IDCODE", idcode & 64'hFFFF_FFFF, 64'(DtpDefaultIdcode), context_s);
  endtask

  // --- DEBUG_CONTROL --------------------------------------------------------
  static function bit [63:0] pack_debug_control(bit boot_stall = 1'b0, bit boot_stall_ovrd = 1'b0,
                                                bit cla_clock_stop_en = 1'b0,
                                                bit jtag_clock_stop = 1'b0);
    return (64'(boot_stall)        << DbgBootStallBit)
             | (64'(boot_stall_ovrd)   << DbgBootStallOvrdBit)
             | (64'(cla_clock_stop_en) << DbgClaClockStopEnBit)
             | (64'(jtag_clock_stop)   << DbgJtagClockStopBit);
  endfunction

  task read_debug_control(output bit [63:0] observed, input bit [63:0] shift_value = '0);
    read_tdr(6'(DEBUG_CONTROL_INSTR), DebugControlLen, observed, shift_value);
    `uvm_info(
        get_type_name(),
        $sformatf(
            "DEBUG_CONTROL raw=0x%02h cla_stop=%0d jtag_stop=%0d cla_stop_en=%0d boot_ovrd=%0d boot_stall=%0d",
            observed, observed[DbgClaClockStopBit], observed[DbgJtagClockStopBit],
            observed[DbgClaClockStopEnBit], observed[DbgBootStallOvrdBit],
            observed[DbgBootStallBit]), UVM_MEDIUM)
  endtask

  task write_debug_control(bit [63:0] value);
    write_tdr(6'(DEBUG_CONTROL_INSTR), DebugControlLen, value);
  endtask

  // Compare one decoded DEBUG_CONTROL bit through the family recorder.
  function void check_debug_control_bit(bit [63:0] value, int unsigned bit_pos, bit expected,
                                        string name, string context_s = "");
    family_check("CHK-DBG-TDR", name, 64'(value[bit_pos]), 64'(expected), context_s);
  endfunction

  // --- IC_RESET --------------------------------------------------------------
  // Pack the IC_RESET TDR: enable/control arrays indexed by icr_port_e
  // (the DTP write-1-inactive convention lives at the call sites).
  static function bit [63:0] pack_ic_reset(bit reset_hold, bit [IcResetPorts-1:0] reset_enable,
                                           bit [IcResetPorts-1:0] reset_control);
    bit [63:0] value = 64'(reset_hold);
    for (int unsigned p = 0; p < IcResetPorts; p++) begin
      value |= 64'(reset_enable[p]) << (1 + 2 * p);
      value |= 64'(reset_control[p]) << (2 + 2 * p);
    end
    return value;
  endfunction

  task read_ic_reset(output bit [63:0] observed, input bit [63:0] shift_value = '0);
    read_tdr(6'(IC_RESET_INSTR), IcResetLen, observed, shift_value);
    `uvm_info(get_type_name(), $sformatf("IC_RESET raw=0b%07b reset_hold=%0d", observed,
                                         observed[0]), UVM_MEDIUM)
  endtask

  task write_ic_reset(input bit reset_hold, input bit [IcResetPorts-1:0] reset_enable,
                      input bit [IcResetPorts-1:0] reset_control, output bit [63:0] packed_value);
    packed_value = pack_ic_reset(reset_hold, reset_enable, reset_control);
    write_tdr(6'(IC_RESET_INSTR), IcResetLen, packed_value);
  endtask

  // --- CAPS TDRs ---------------------------------------------------------------
  // Expected JTAG_CAPS of the DTP configuration the bench instantiates (the
  // dtp_dv_cfg_pkg enables, counts and version tb_top elaborates the DUT
  // with), packed per the "JTAG Capabilities" table of the PTAP document.
  // IC_RST_INST_EN is set when any port has an IC_RESET slice.
  static function bit [63:0] expected_jtag_caps();
    bit ic_reset_en = (DtpNumSmcIcReset + DtpNumSepIcReset + DtpNumExtIcReset) > 0;
    return (64'(DtpXtrigNumIntCt) << 54)  // num_xtrig_int_ct
    | (64'(DtpXtrigNumCtp) << 48)  // num_xtrig_ctp
    | (64'(DtpNumExtraStaps) << 44)  // num_xtra_stap
    | (64'(dtp_dv_cfg_pkg::StapIoEnable) << 43)  // stap_io_en
    | (64'(dtp_dv_cfg_pkg::SepDbgEnable != 0) << 42)  // sep_dbg_en
    | (64'(dtp_dv_cfg_pkg::SmcDbgEnable) << 41)  // smc_dbg_en
    | (64'(DtpNumSmcIcReset) << 33)  // num_smc_ic_rst
    | (64'(DtpNumSepIcReset) << 25)  // num_sep_ic_rst
    | (64'(DtpNumExtIcReset) << 17)  // num_ext_ic_rst
    | (64'(ic_reset_en) << 16)  // IC_RST_INST_EN
    | (64'(dtp_dv_cfg_pkg::TmpEnable) << 15)  // TMP_INST_EN
    | (64'(dtp_dv_cfg_pkg::RunbistEnable) << 14)  // RUNBIST_INST_EN
    | (64'(dtp_dv_cfg_pkg::HighzEnable) << 13)  // HIGHZ_INST_EN
    | (64'(dtp_dv_cfg_pkg::ClampEnable) << 12)  // CLAMP_INST_EN
    | (64'(dtp_dv_cfg_pkg::IntestEnable) << 11)  // INTEST_INST_EN
    | (64'(dtp_dv_cfg_pkg::ExtestPulseEnable) << 10)  // EXTEST_PULSE_EN
    | (64'(dtp_dv_cfg_pkg::ExtestTrainEnable) << 9)  // EXTEST_TRAIN_EN
    | (64'(dtp_dv_cfg_pkg::BsrEnable) << 8)  // BSR_INST_EN
    | 64'(DtpOchVer);  // och_ver
  endfunction

  task read_caps_tdr(input bit [IrWidth-1:0] instr, input int unsigned width,
                     output bit [63:0] observed);
    read_tdr(instr, width, observed);
  endtask

  // Repeated CAPS reads must return one stable value.
  task check_caps_multi_read(input bit [IrWidth-1:0] instr, input int unsigned width,
                             input bit [63:0] expected, input string label,
                             input int unsigned count = 5);
    bit [63:0] observed;
    for (int unsigned idx = 1; idx <= count; idx++) begin
      read_caps_tdr(instr, width, observed);
      family_check("CHK-CAPS", {label, " multi-read"}, observed, expected, $sformatf(
                   "read=%0d/%0d", idx, count));
    end
  endtask

  // Directed plus seeded random write attempts into a read-only CAPS TDR
  // must never change the readback.
  task check_caps_read_only_patterns(input bit [IrWidth-1:0] instr, input int unsigned width,
                                     input bit [63:0] expected, input string label);
    bit [63:0] patterns[$];
    bit [63:0] observed;
    patterns = {
      64'h0,
      bit_mask(width),
      64'h5555_5555_5555_5555 & bit_mask(width),
      64'hAAAA_AAAA_AAAA_AAAA & bit_mask(width),
      64'h1234_5678_9ABC_DEF0 & bit_mask(width)
    };
    for (int unsigned r = 0; r < random_count; r++)
      patterns.push_back({$urandom, $urandom} & bit_mask(width));
    foreach (patterns[idx]) begin
      log_iteration(idx + 1, patterns.size(), $sformatf(
                    "%s write-attempt pattern=0x%0h", label, patterns[idx]));
      write_tdr(instr, width, patterns[idx]);
      read_caps_tdr(instr, width, observed);
      family_check("CHK-CAPS-RO", {label, " read-only"}, observed, expected, $sformatf(
                   "pattern=0x%0h", patterns[idx]));
    end
  endtask

  // --- pin observables through dtp_tb_if and dtp_scan_if --------------------
  // An X on a debug observable is an error once per name per pass: a zero
  // expectation would otherwise absorb it.
  function bit [63:0] sample_dbg_signal(string name);
    logic [63:0] sampled;
    case (name)
      "stop_clks":                sampled = 64'(tb_vif.stop_clks);
      "cla_clock_stop_en":        sampled = 64'(tb_vif.cla_clock_stop_en);
      "jtag_boot_stall":          sampled = 64'(tb_vif.jtag_boot_stall);
      "jtag_boot_stall_ovrd":     sampled = 64'(tb_vif.jtag_boot_stall_ovrd);
      "jtag_ic_reset_smc_ovrd":   sampled = 64'(tb_vif.jtag_ic_reset_smc_ovrd);
      "jtag_ic_reset_smc_ctrl_n": sampled = 64'(tb_vif.jtag_ic_reset_smc_ctrl_n);
      "jtag_ic_reset_sep_ovrd":   sampled = 64'(tb_vif.jtag_ic_reset_sep_ovrd);
      "jtag_ic_reset_sep_ctrl_n": sampled = 64'(tb_vif.jtag_ic_reset_sep_ctrl_n);
      "jtag_ic_reset_ext_ovrd":   sampled = 64'(tb_vif.jtag_ic_reset_ext_ovrd);
      "jtag_ic_reset_ext_ctrl_n": sampled = 64'(tb_vif.jtag_ic_reset_ext_ctrl_n);
      "cla_clock_stop":           sampled = 64'(tb_vif.cla_clock_stop);
      "sep_dmi_core_enable":      sampled = 64'(tb_vif.sep_dmi_core_enable);
      "ext_jtag_smc_dmi_tdr_rsp": sampled = 64'(tb_vif.ext_jtag_smc_dmi_tdr_rsp);
      "ext_jtag_smc_otp_dmi_tdr_rsp": sampled = 64'(tb_vif.ext_jtag_smc_otp_dmi_tdr_rsp);
      "ext_jtag_sep_otp_dmi_tdr_rsp": sampled = 64'(tb_vif.ext_jtag_sep_otp_dmi_tdr_rsp);
      "ext_jtag_smc_cpu_client_tdo": sampled = 64'(tb_vif.ext_jtag_smc_cpu_client_tdo);
      "ext_jtag_sep_cpu_client_tdo": sampled = 64'(tb_vif.ext_jtag_sep_cpu_client_tdo);
      "jtag_stap_smc_tms": sampled = 64'(scan_vif.jtag_stap_smc_tms);
      "jtag_stap_smc_tck": sampled = 64'(scan_vif.jtag_stap_smc_tck);
      "jtag_stap_smc_trst_n": sampled = 64'(scan_vif.jtag_stap_smc_trst_n);
      "jtag_stap_smc_tdo": sampled = 64'(scan_vif.jtag_stap_smc_tdo);
      "jtag_stap_sep_tms": sampled = 64'(scan_vif.jtag_stap_sep_tms);
      "jtag_stap_sep_tck": sampled = 64'(scan_vif.jtag_stap_sep_tck);
      "jtag_stap_sep_trst_n": sampled = 64'(scan_vif.jtag_stap_sep_trst_n);
      "jtag_stap_sep_tdo": sampled = 64'(scan_vif.jtag_stap_sep_tdo);
      "jtag_ptap_state": sampled = 64'(tb_vif.tap_state);
      "jtag_ptap_inst_decoded": sampled = 64'(tb_vif.inst_decoded);
      default: begin
        if (scan_window == null)
          `uvm_fatal(get_type_name(), $sformatf("unknown debug observable '%s'", name))
        sampled = 64'(scan_window.sample_scan_signal(name));
      end
    endcase
    if ($isunknown(sampled) && !m_x_reported.exists(name)) begin
      m_x_reported[name] = 1'b1;
      `uvm_error(get_type_name(), $sformatf("debug observable %s sampled X", name))
    end
    return sampled;
  endfunction

  // The DTP IC_RESET override gate (DTP clock and reset section): per slice,
  // in icr_port_e order, 1 while a lifecycle level closes the gate of its
  // override. stap_smc gates the SMC override that the bench's
  // JTAG_IC_RESET_SMC_GATE selects, stap_sep the SEP slice, and the levels of
  // JTAG_IC_RESET_EXT_GATE the external slice.
  static function bit [IcResetPorts-1:0] ic_reset_gate_closed(
      sep_lifecycle_ctrl_pkg::dbg_disable_t levels);
    bit [IcResetPorts-1:0] closed;
    closed[ICR_SMC] = levels.stap_smc && dtp_dv_cfg_pkg::IcResetSmcGate.ovrd[0];
    closed[ICR_SEP] = levels.stap_sep;
    closed[ICR_EXT] = |(levels & dtp_dv_cfg_pkg::IcResetExtGate);
    return closed;
  endfunction

  // The flattened slice outputs of an IC_RESET image under the lifecycle
  // levels: a slice's .ovrd is the inverted reset_enable while its gate is
  // open and 0 while it is closed; its .val is reset_control either way.
  static function void expected_ic_reset_outputs(
      bit [IcResetPorts-1:0] reset_enable, bit [IcResetPorts-1:0] reset_control,
      sep_lifecycle_ctrl_pkg::dbg_disable_t levels, output bit [63:0] expected[string]);
    string       port_names[3]   = '{"smc", "sep", "ext"};
    int unsigned port_indices[3] = '{int'(ICR_SMC), int'(ICR_SEP), int'(ICR_EXT)};
    bit [IcResetPorts-1:0] closed = ic_reset_gate_closed(levels);
    foreach (port_names[p]) begin
      int unsigned idx = port_indices[p];
      string prefix = {"jtag_ic_reset_", port_names[p]};
      expected[{prefix, "_ovrd"}] = 64'(!reset_enable[idx] && !closed[idx]);
      expected[{prefix, "_ctrl_n"}] = 64'(reset_control[idx]);
    end
  endfunction

  // The IC_RESET image, in icr_port_e order, that the slice inputs for an
  // external JTAG block stand for. Without the TAP, a slice enable is the
  // inverted .ovrd input and a slice control is the .val input. The external
  // slice keeps .ovrd at 0 and .val at all ones (DTP port table).
  static function void ic_reset_image_of_inputs(ic_reset_slice_inputs_t inputs,
                                                output bit [IcResetPorts-1:0] reset_enable,
                                                output bit [IcResetPorts-1:0] reset_control);
    reset_enable[ICR_SMC]  = !inputs.smc_ovrd;
    reset_control[ICR_SMC] = inputs.smc_val;
    reset_enable[ICR_SEP]  = !inputs.sep_ovrd;
    reset_control[ICR_SEP] = inputs.sep_val;
    reset_enable[ICR_EXT]  = 1'b1;
    reset_control[ICR_EXT] = 1'b1;
  endfunction

  // sep_dmi_core_enable_o: always 1 with the TAP, else 1 while stap_sep is
  // open.
  static function bit expected_sep_dmi_core_enable(sep_lifecycle_ctrl_pkg::dbg_disable_t levels);
    if (dtp_dv_cfg_pkg::JtagEnable) return 1'b1;
    return !levels.stap_sep;
  endfunction

  // Single-sample observable compare through the family recorder.
  function void expect_dbg_signal(string name, bit expected, string context_s = "");
    family_check("CHK-DBG-PIN", name, sample_dbg_signal(name), 64'(expected), context_s);
  endfunction

  // The debug-TDR pin observables sample_dbg_signal resolves.
  static function void debug_output_names(output string names[$]);
    names = {
      "stop_clks",
      "cla_clock_stop_en",
      "jtag_boot_stall",
      "jtag_boot_stall_ovrd",
      "jtag_ic_reset_smc_ovrd",
      "jtag_ic_reset_smc_ctrl_n",
      "jtag_ic_reset_sep_ovrd",
      "jtag_ic_reset_sep_ctrl_n",
      "jtag_ic_reset_ext_ovrd",
      "jtag_ic_reset_ext_ctrl_n"
    };
  endfunction

  // Their values with DEBUG_CONTROL at 0x00 and IC_RESET at its all-ones
  // default (every slice enable inactive drives ovrd=0, ctrl_n=1).
  static function void debug_output_defaults(output bit [63:0] defaults[string]);
    string names[$];
    debug_output_names(names);
    foreach (names[i]) defaults[names[i]] = 64'd0;
    defaults["jtag_ic_reset_smc_ctrl_n"] = 64'd1;
    defaults["jtag_ic_reset_sep_ctrl_n"] = 64'd1;
    defaults["jtag_ic_reset_ext_ctrl_n"] = 64'd1;
  endfunction

  // Sample every debug-TDR pin observable by name.
  function void snapshot_debug_outputs(output bit [63:0] snapshot[string]);
    string names[$];
    debug_output_names(names);
    foreach (names[i]) snapshot[names[i]] = sample_dbg_signal(names[i]);
  endfunction

  // One comparison per debug-TDR pin observable.
  function void check_debug_outputs(string check_id, bit [63:0] observed[string],
                                    bit [63:0] expected[string], string context_s);
    foreach (expected[name])
    family_check(check_id, name, observed[name], expected[name], context_s);
  endfunction

  // Bounded observable poll: stop_clks is a clk_i register, so clock-stop
  // checks poll across system cycles until it settles instead of assuming a
  // fixed latency. The final sample lands the evidence either way (a
  // mismatch after the budget records a FAIL).
  task wait_for_signal_value(string name, bit expected, input int unsigned cycles = 6,
                             input string context_s = "", input string check_id = "CHK-DBG-PIN");
    bit [63:0] last;
    for (int unsigned cycle = 0; cycle <= cycles; cycle++) begin
      last = sample_dbg_signal(name);
      if (last == 64'(expected)) break;
      if (cycle < cycles) wait_sys_cycles(1);
    end
    family_check(check_id, name, last, 64'(expected), context_s);
  endtask

  // Drive the CLA clock-stop request vector exposed through dtp_tb_if.
  task set_clk_stop_requests(bit [NumClkStopReq-1:0] value, int unsigned cycles = 4);
    tb_vif.xtrig_clk_stop_req <= value;
    wait_sys_cycles(cycles);
    `uvm_info(get_type_name(), $sformatf("xtrig_clk_stop_req=0x%03h", value), UVM_MEDIUM)
  endtask

  // The tb_top counts of stop_clks changes and of those off a clk_i rising
  // edge.
  function int unsigned stop_clks_change_count();
    return int'(tb_vif.stop_clks_change_count);
  endfunction

  function int unsigned stop_clks_off_edge_count();
    return int'(tb_vif.stop_clks_off_edge_count);
  endfunction

  // CHK-DBG-STOP-EDGE: no stop_clks change off a clk_i rising edge since
  // the off-edge count was `off_edge_start`.
  function void check_stop_clks_off_edge(int unsigned off_edge_start, string context_s);
    family_check("CHK-DBG-STOP-EDGE", "stop_clks changes off a clk_i rising edge",
                 64'(stop_clks_off_edge_count() - off_edge_start), 64'd0, context_s);
  endfunction

  // CHK-DBG-STOP-EDGE: from no request and jtag_clock_stop = 0, a seeded walk
  // of request vectors (a nonzero mask, zero, one line, zero, two different
  // nonzero masks, zero) holds each vector until stop_clks settles. The
  // tb_top change count across the walk equals the number of changes of the
  // request OR, so the step between the two nonzero masks adds none.
  task check_stop_clks_walk();
    bit [NumClkStopReq-1:0] walk[7];
    bit prev_level = 1'b0;
    int unsigned expected = 0;
    int unsigned changes_start;
    string walk_s = "walk=";
    walk[0] = NumClkStopReq'($urandom_range((1 << NumClkStopReq) - 1, 1));
    walk[1] = '0;
    walk[2] = NumClkStopReq'(1) << $urandom_range(NumClkStopReq - 1);
    walk[3] = '0;
    walk[4] = NumClkStopReq'($urandom_range((1 << NumClkStopReq) - 1, 1));
    do
      walk[5] = NumClkStopReq'($urandom_range((1 << NumClkStopReq) - 1, 1));
    while (walk[5] == walk[4]);
    walk[6] = '0;
    foreach (walk[i]) begin
      if ((|walk[i]) != prev_level) expected++;
      prev_level = |walk[i];
      if (i > 0) walk_s = {walk_s, ","};
      walk_s = {walk_s, $sformatf("0x%03h", walk[i])};
    end
    set_clk_stop_requests('0);
    wait_for_signal_value("stop_clks", 1'b0, .context_s("walk baseline"));
    changes_start = stop_clks_change_count();
    foreach (walk[i]) begin
      set_clk_stop_requests(walk[i]);
      wait_for_signal_value("stop_clks", |walk[i],
                            .context_s($sformatf("walk#%0d req=0x%03h", i + 1, walk[i])));
    end
    family_check("CHK-DBG-STOP-EDGE", "stop_clks changes across the request walk",
                 64'(stop_clks_change_count() - changes_start), 64'(expected), walk_s);
  endtask

endclass : dtp_debug_tdr_base_test_seq
