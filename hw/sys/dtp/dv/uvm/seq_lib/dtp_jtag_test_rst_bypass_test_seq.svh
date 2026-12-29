// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// dtp_jtag_test_rst_bypass_test scenario sequence. The build sets
// JTAG_TEST_RST_BYPASS_ENABLE. While test_en_i is 1, TRST AND the power-on
// reset drives the TAP resets rst_n and chrst_n, and Test-Logic-Reset by TMS
// resets no TAP register. The sequence checks:
//
//   1. In functional mode, a TMS reset pulls both resets low and loads
//      IDCODE.
//   2. In test mode, a TMS reset leaves both resets high and keeps the
//      instruction, and the next DR scan runs under that instruction. A TRST
//      pulse, a power-on reset pulse, or both overlapped, load IDCODE.
//   3. In test mode, each scan-side debug disable keeps its STAP and its SIB
//      closed: for a new request to open it, and for a TMS reset that keeps
//      the stored select.
//   4. Back in functional mode, step 1 passes again.
//
// test_en_i changes only while TRST is 0.
//
// Overlap: in step 2, TRST and the power-on reset overlap with drawn offsets
// and holds; trst_por_overlap_count in tb_top counts them. The other steps
// are serial: one TAP takes one TMS bit per TCK, and each step starts from
// the TAP state that the step before it left.
// Random: the instruction order, the persistence, the start state of each
// reset, the reset kind, its offsets and holds, the DR scan data and width,
// the multi-hot disable masks, the instrument values and the markers.
// Traffic: each scan waits for the scan before it, because the TAP has one
// serial port.
//
// The cocotb twin is seq_lib/dtp_jtag_test_rst_bypass_test_seq.py.

class dtp_jtag_test_rst_bypass_test_seq extends dtp_scan_dbg_disable_matrix_test_seq;
  `uvm_object_utils(dtp_jtag_test_rst_bypass_test_seq)

  localparam string InstructionCheckId = "CHK-TEST-RST-IR";
  localparam string ResetPinCheckId = "CHK-TEST-RST-PINS";
  localparam string OverlapCheckId = "CHK-OVERLAP-TRST-POR";

  // The two TAP resets, on the boundary-scan host scan control output.
  localparam int unsigned TapResetCount = 2;
  localparam string TapResets[TapResetCount] = '{"jtag_bsr_rst_n", "jtag_bsr_chrst_n"};

  // The instructions a TMS reset must keep.
  localparam int unsigned KeptInstructionCount = 6;
  localparam bit [IrWidth-1:0] KeptInstructions[KeptInstructionCount] = '{
      BYPASS_ALT_INSTR,
      BYPASS_INSTR,
      SAMPLE_PRELOAD_INSTR,
      EXTEST_INSTR,
      CLAMP_INSTR,
      HIGHZ_INSTR
  };

  // The states a TMS reset starts from. The TMS=1 path from an IR-column
  // state passes Update-IR, which loads another instruction.
  localparam int unsigned StartStateCount = 10;
  localparam ocah_jtag_tap_state_e StartStates[StartStateCount] = '{
      OCAH_JTAG_TEST_LOGIC_RESET,
      OCAH_JTAG_RUN_TEST_IDLE,
      OCAH_JTAG_SELECT_DR_SCAN,
      OCAH_JTAG_CAPTURE_DR,
      OCAH_JTAG_SHIFT_DR,
      OCAH_JTAG_EXIT1_DR,
      OCAH_JTAG_PAUSE_DR,
      OCAH_JTAG_EXIT2_DR,
      OCAH_JTAG_UPDATE_DR,
      OCAH_JTAG_SELECT_IR_SCAN
  };

  typedef enum int unsigned {
    HARD_RESET_TRST,
    HARD_RESET_POWER_ON,
    HARD_RESET_BOTH
  } hard_reset_e;
  localparam int unsigned HardResetCount = 3;

  // Offsets and holds of the two overlapped resets, in TCK periods. Every
  // offset is smaller than every hold, so the two low phases always overlap.
  localparam int unsigned ResetOffsetMaxTck = 3;
  localparam int unsigned ResetHoldMinTck = 4;
  localparam int unsigned ResetHoldMaxTck = 8;
  // An offset that starts the power-on reset after the longest TRST pulse.
  localparam int unsigned ResetSerialOffsetTck = 2 * (ResetOffsetMaxTck + ResetHoldMaxTck);
  // Bound of the join of the two reset pulses.
  localparam int unsigned ResetJoinTck = 4 * (ResetOffsetMaxTck + ResetHoldMaxTck);

  int unsigned instruction_rounds = 2;

  function new(string name = "dtp_jtag_test_rst_bypass_test_seq");
    super.new(name);
  endfunction

  // --- test mode --------------------------------------------------------------
  // Change test_en_i in the middle of a TRST pulse. The reset multiplexers
  // need both inputs at the same level when their select changes, and TRST
  // holds both at 0. TCK runs before and after the change, so neither TRST
  // edge is in the time step of the change.
  protected task set_test_mode(bit enable);
    set_trst(1'b0, 2);
    tb_vif.test_en <= enable;
    step(1'b1);
    set_trst(1'b1, 1);
    check_tap_state("CHK-TAP-STATE", tb_vif.tap_state, TEST_LOGIC_RESET, "after a test_en change");
    stap_model.trst();
    ijtag_model.reset();
  endtask

  // TMS reset, then 1 to 3 more TCK cycles in Test-Logic-Reset, under a
  // window over both TAP resets.
  protected task tms_reset_with_window(output int unsigned edges,
                                       output int unsigned counts[string]);
    string watch[$];
    foreach (TapResets[i]) watch.push_back(TapResets[i]);
    start_scan_window(watch);
    repeat (5) step(1'b1);
    void'(m_family.check_tms_ones_to_tlr(5, tb_vif.tap_state, "TMS reset"));
    repeat ($urandom_range(3, 1)) tms_expect(1'b1, TEST_LOGIC_RESET);
    stop_scan_window(edges, counts);
  endtask

  // Functional mode: Test-Logic-Reset holds both TAP resets low and loads
  // IDCODE.
  protected task check_functional_tms_reset(string context_s);
    ocah_jtag_tap_state_e start_state = StartStates[$urandom_range(StartStateCount-1, 1)];
    int unsigned edges;
    int unsigned counts[string];
    load_ir(random_non_idcode_preload());
    goto_state(start_state);
    tms_reset_with_window(edges, counts);
    foreach (TapResets[i])
      family_check(ResetPinCheckId, {TapResets[i], " in Test-Logic-Reset"},
                   64'(scan_window.last_final_high(TapResets[i])), 64'd0, $sformatf(
                   "%s start_state=%s edges=%0d", context_s, start_state.name(), edges));
    expect_decoded_instruction(IDCODE_INSTR);
    tms_expect(1'b0, RUN_TEST_IDLE);
  endtask

  // Test mode: both TAP resets stay high through a TMS reset, and the loaded
  // instruction stays. Ends in Run-Test/Idle with no IR scan.
  protected task check_tms_reset_keeps_instruction(bit [IrWidth-1:0] instruction, string context_s);
    int unsigned edges;
    int unsigned counts[string];
    tms_reset_with_window(edges, counts);
    foreach (TapResets[i])
      family_check(ResetPinCheckId, {TapResets[i], " high at every TCK edge"},
                   64'(counts[TapResets[i]]), 64'(edges), context_s);
    check_instruction(instruction, {"after a TMS reset, ", context_s});
    tms_expect(1'b0, RUN_TEST_IDLE);
  endtask

  // Record the decoded instruction that a TAP reset left.
  protected function void check_instruction(bit [IrWidth-1:0] instruction, string context_s);
    family_check(InstructionCheckId, "decoded instruction", 64'(tb_vif.inst_decoded),
                 64'h1 << instruction, $sformatf("expected_ir=0x%02h %s", instruction, context_s));
  endfunction

  // --- hard resets --------------------------------------------------------------
  // Test mode: TRST, the power-on reset, or both load IDCODE, which the next
  // DR scan reads with no IR scan before it.
  protected task hard_reset(hard_reset_e kind, string context_s);
    int unsigned hold = $urandom_range(ResetHoldMaxTck, ResetHoldMinTck);
    bit [15:0] state_under_por;
    bit trst_n_under_por;
    bit [63:0] unused;
    case (kind)
      HARD_RESET_TRST: begin
        set_trst(1'b0, hold);
        set_trst(1'b1, 1);
      end
      HARD_RESET_POWER_ON: pulse_por(hold, state_under_por, trst_n_under_por);
      default: overlap_trst_and_power_on_reset(context_s);
    endcase
    check_tap_state("CHK-TAP-STATE", tb_vif.tap_state, TEST_LOGIC_RESET, context_s);
    stap_model.trst();
    ijtag_model.reset();
    check_instruction(IDCODE_INSTR, context_s);
    tms_expect(1'b0, RUN_TEST_IDLE);
    shift_dr(random_pattern(32), 32, unused);
  endtask

  // Start both resets from one point, each after a drawn offset and with a
  // drawn hold. test_cfg.overlap_negative (+DTP_OVERLAP_NEGATIVE) starts the
  // power-on reset only after the TRST pulse ends, so the overlap check must
  // fail.
  protected task overlap_trst_and_power_on_reset(string context_s);
    int unsigned trst_offset = $urandom_range(ResetOffsetMaxTck);
    int unsigned trst_hold = $urandom_range(ResetHoldMaxTck, ResetHoldMinTck);
    int unsigned por_offset = $urandom_range(ResetOffsetMaxTck);
    int unsigned por_hold = $urandom_range(ResetHoldMaxTck, ResetHoldMinTck);
    logic [31:0] overlaps_before = tb_vif.trst_por_overlap_count;
    logic [31:0] resets_before = tb_vif.por_assert_count;
    string drawn = $sformatf("trst_offset=%0d trst_hold=%0d por_offset=%0d por_hold=%0d %s",
                             trst_offset, trst_hold, por_offset, por_hold, context_s);
    if (test_cfg.overlap_negative) begin
      `uvm_info(get_type_name(), "NEGATIVE VALIDATION: the two resets run one after the other",
                UVM_LOW)
      por_offset = ResetSerialOffsetTck;
    end
    join_reset_pulses(trst_offset, trst_hold, por_offset, por_hold, drawn);
    check_reset_counted("por_assert_count", resets_before, tb_vif.por_assert_count, drawn);
    void'(m_family.expect_equal(
        OverlapCheckId,
        64'(tb_vif.trst_por_overlap_count - overlaps_before),
        64'd1,
        {
          "TRST and power-on reset at 0 together ", drawn
        }
    ));
  endtask

  // Run both pulses in parallel. A join later than ResetJoinTck is fatal.
  protected task join_reset_pulses(int unsigned trst_offset, int unsigned trst_hold,
                                   int unsigned por_offset, int unsigned por_hold,
                                   string context_s);
    bit is_joined = 1'b0;
    fork
      begin
        fork
          begin
            fork
              pulse_trst_after(trst_offset, trst_hold);
              pulse_power_on_reset_after(por_offset, por_hold);
            join
            is_joined = 1'b1;
          end
          wait_tck_periods(ResetJoinTck);
        join_any
        disable fork;
      end
    join
    if (!is_joined)
      `uvm_fatal(get_type_name(), $sformatf(
                 "TIMEOUT: the two reset pulses did not end in %0d TCK periods, %s",
                 ResetJoinTck,
                 context_s
                 ))
  endtask

  // Hold TRST at 0 for `hold_tck` TCK cycles after `offset_tck` periods.
  protected task pulse_trst_after(int unsigned offset_tck, int unsigned hold_tck);
    wait_tck_periods(offset_tck);
    set_trst(1'b0, hold_tck);
    set_trst(1'b1, 1);
  endtask

  // Hold the power-on reset at 0 for `hold_tck` periods after `offset_tck`
  // periods.
  protected task pulse_power_on_reset_after(int unsigned offset_tck, int unsigned hold_tck);
    wait_tck_periods(offset_tck);
    tb_vif.por_rst_n <= 1'b0;
    wait_tck_periods(hold_tck);
    tb_vif.por_rst_n <= 1'b1;
    wait_tck_periods(1);
  endtask

  // --- instruction rounds ---------------------------------------------------------
  // Every kept instruction once, in a drawn order, each with a TMS reset and
  // then a hard reset. Each kind of hard reset runs in every round.
  protected task run_instruction_round(int unsigned round);
    int unsigned order[$];
    hard_reset_e kinds[$];
    for (int unsigned i = 0; i < KeptInstructionCount; i++) begin
      order.push_back(i);
      kinds.push_back(hard_reset_e'(i % HardResetCount));
    end
    order.shuffle();
    kinds.shuffle();
    foreach (order[i]) begin
      bit [IrWidth-1:0] instruction = KeptInstructions[order[i]];
      ocah_jtag_tap_state_e start_state = StartStates[$urandom_range(StartStateCount-1)];
      bit persistence = 1'($urandom_range(1));
      string step_s = $sformatf(
          "round=%0d ir=0x%02h persistence=%0b start_state=%s hard_reset=%s",
          round,
          instruction,
          persistence,
          start_state.name(),
          kinds[i].name()
      );
      `uvm_info(get_type_name(), step_s, UVM_LOW)
      if (persistence) load_ir(CLAMP_HOLD_INSTR);
      load_ir(instruction);
      goto_state(start_state);
      check_tms_reset_keeps_instruction(instruction, step_s);
      check_scan_under_kept_instruction(instruction, step_s);
      hard_reset(kinds[i], step_s);
    end
  endtask

  // A DR scan with no IR scan before it selects the register of
  // `instruction`: the boundary-scan chain for SAMPLE/PRELOAD and EXTEST, the
  // bypass register for the others.
  protected task check_scan_under_kept_instruction(bit [IrWidth-1:0] instruction, string context_s);
    int unsigned width = $urandom_range(32, 8);
    dtp_scan_ctrl_expect_e mode = DTP_SCAN_CTRL_UNSELECTED;
    string watch[$];
    bit [63:0] unused;
    int unsigned edges;
    int unsigned counts[string];
    if (instruction inside {SAMPLE_PRELOAD_INSTR, EXTEST_INSTR}) mode = DTP_SCAN_CTRL_SELECTED;
    scan_ctrl_signals(BsrScanCtrl, watch);
    shift_dr_windowed(random_pattern(width), width, watch, unused, edges, counts);
    check_scan_ctrl_counts(BsrScanCtrl, counts, width, mode, context_s);
  endtask

  // --- debug disables ---------------------------------------------------------------
  // Select all four STAPs with every gate clear, assert the mask, and reset
  // by TMS. The 3DCRs and the SIB bits stay, so the disable alone keeps a
  // disabled STAP from forwarding. A TRST flush then deselects the chain,
  // because the iJTAG scans need TDO from the PTAP registers.
  protected task check_stap_row_after_tms_reset(sep_lifecycle_ctrl_pkg::dbg_disable_t d,
                                                string context_s);
    int all_sib[int], no_sib[int];
    dtp_stap_3dcr_state_t selected[int], no_payloads[int];
    string watch[$], host[$], none[$];
    bit gates[DtpStapCount];
    bit [63:0] captured, unused;
    int unsigned edges;
    int unsigned counts[string];
    dtp_stap_3dcr_model::gates(d, gates);
    for (int unsigned s = 0; s < DtpStapCount; s++) begin
      all_sib[s]  = 1;
      selected[s] = '{config_hold: 1'b0, stap_sel: 1'b1, tms_hold: 1'b1};
      stap_forwarding_watch(s, watch);
    end
    stap_host_scan_controls(host);
    watch = {watch, host};

    enable_all_debug();
    stap_chain_flush({context_s, ".flush"});
    stap_chain_write('0, 1, 0, all_sib, no_payloads, {context_s, ".open_sibs"}, unused);
    stap_chain_write('0, -1, -1, no_sib, selected, {context_s, ".select_staps"}, unused);
    set_dbg_disable_full(d);
    check_tms_reset_keeps_instruction(TAP_3DCR_INSTR, context_s);

    start_scan_window(watch);
    stap_chain_maintain(d, {context_s, ".observe"}, captured);
    stop_scan_window(edges, counts);
    if (dtp_dbg_path_disabled(d, DTP_DBG_PATH_STAP_HOST))
      check_window_counts(edges, counts, host, none, {context_s, ".window"});
    else check_window_counts(edges, counts, none, host, {context_s, ".window"});
    for (int unsigned s = 0; s < DtpStapCount; s++)
      check_stap_forwarding(edges, counts, s, ~gates[s], context_s);
    check_stap_chain_readback(captured, d, {context_s, ".readback"});
    enable_all_debug();
    stap_chain_flush({context_s, ".cleanup"});
  endtask

  // Open all three SIBs with every gate clear, assert the mask, and reset by
  // TMS. The SIB bits stay, so the disable alone keeps a disabled SIB closed.
  protected task check_ijtag_row_after_tms_reset(sep_lifecycle_ctrl_pkg::dbg_disable_t d,
                                                 string context_s);
    dtp_ijtag_sib_model::sib_state_t s = dtp_ijtag_sib_model::state(3'b111, d);
    string quiet[$], active[$];
    bit [63:0] no_inst[int];
    bit [63:0] marker = random_pattern(DtpScanMarkerWidth) | (64'h1 << (DtpScanMarkerWidth - 1));
    bit [63:0] observed;
    check_ijtag_pattern(3'b111, '0, {context_s, ".open"});
    set_dbg_disable_full(d);
    check_tms_reset_keeps_instruction(SELECT_IJTAG_INSTR, context_s);

    ijtag_window_signals(s, quiet, active);
    start_scan_window({quiet, active});
    ijtag_scan(d, -1, no_inst, DtpIjtagObserveScanWidth, marker, {context_s, ".observe"}, observed,
               .load_instruction(1'b0));
    check_scan_window(quiet, active, {context_s, ".window"});
    check_ijtag_chain_latency(observed, marker, s.chain_len, {context_s, ".latency"});
  endtask

  // Every debug-disable row in test mode, before and after a TMS reset.
  protected task run_debug_disable_rows();
    bit [ScanFieldCount-1:0] row_bits[$];
    string row_labels[$];
    build_rows(row_bits, row_labels);
    foreach (row_bits[r]) begin
      sep_lifecycle_ctrl_pkg::dbg_disable_t d = scan_mask_from_bits(row_bits[r]);
      log_iteration(r + 1, row_bits.size(), $sformatf(
                    "row=%s mask=0b%08b", row_labels[r], row_bits[r]));
      check_ijtag_row(d, row_labels[r]);
      check_stap_row(d, row_labels[r]);
      check_ijtag_row_after_tms_reset(d, {row_labels[r], ".ijtag_tms_reset"});
      check_stap_row_after_tms_reset(d, {row_labels[r], ".stap_tms_reset"});
    end
    enable_all_debug();
  endtask

  task body();
    string required[$] = {
      "CHK-TAP-RESET-TLR",
      "CHK-TAP-TLR-TMS5",
      "CHK-TAP-STATE",
      "CHK-IR-DECODE",
      InstructionCheckId,
      ResetPinCheckId,
      OverlapCheckId,
      "CHK-BSR-SELECT",
      "CHK-BSR-SCAN-CTRL",
      "CHK-SCAN-WIN",
      "CHK-SCAN-LEN",
      "CHK-SCAN-CHAIN"
    };
    seed_scenario_rng();
    // The raw TMS walks enter Shift-DR outside a scan, so the per-operation
    // evidence judges the scan lengths.
    attach_family_checker(required, 1'b0);
    enable_all_debug();
    reset_to_tlr();

    log_step("1", "Functional mode: a TMS reset loads IDCODE");
    check_functional_tms_reset("before test mode");

    log_step("2", "Test mode: a TMS reset keeps the instruction, a hard reset loads IDCODE");
    set_test_mode(1'b1);
    step(1'b0);
    for (int unsigned round = 0; round < instruction_rounds; round++) run_instruction_round(round);

    log_step("3", "Test mode: every debug disable keeps its STAP and SIB closed");
    run_debug_disable_rows();

    log_step("4", "Functional mode again: a TMS reset loads IDCODE");
    set_test_mode(1'b0);
    step(1'b0);
    check_functional_tms_reset("after test mode");

    finalize_family_checker();
  endtask

endclass : dtp_jtag_test_rst_bypass_test_seq
