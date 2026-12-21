// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Base virtual sequence of every DTP scenario: runs on dtp_virtual_sequencer
// and starts reusable operation sequences on the handle each step needs
// (JTAG operations on p_sequencer.m_jtag_seqr, CSR AXI-Lite operations on
// p_sequencer.m_xtrig_seqr in the XTRIG family, responder backdoor through
// the slave sequences). It never touches a driver or a VIP virtual
// interface; the pins it drives and samples are on the DTP-local TB
// interfaces tb_vif (reset sequencing, dbg_disable stimulus, control-domain
// observables), scan_vif (scan-network observables and downstream-TAP
// attach), and xtrig_vif (cross-trigger pins), all plumbed by the base test.
//
// The scenario layer tracks the TAP state itself (m_tap_state) and hands it
// to every JTAG operation, since the VIP sequence's model lives inside the
// operation sequence. On top of the operations it keeps the DTP-local
// checks: TAP-state checks against the one-hot observable, scan-length
// evidence through the env scan builder, the BYPASS latency check, the
// lifecycle dbg_disable settle rule, and system-domain waits derived from
// the env clock period. Every draw in a pass follows seed_scenario_rng()
// (first statement of body()). The cocotb twin is
// seq_lib/dtp_base_test_seq.py; feature families extend this class
// (dtp_jtag_base_test_seq, dtp_jtag2axi_base_test_seq,
// dtp_debug_tdr_base_test_seq, dtp_scan_base_test_seq,
// dtp_xtrig_base_test_seq).

class dtp_base_test_seq extends ocah_sequence;
  `uvm_object_utils(dtp_base_test_seq)
  `uvm_declare_p_sequencer(dtp_virtual_sequencer)

  localparam int unsigned IrWidth = DtpIrWidth;
  // Cycles the reset ladder holds each reset (parity with the cocotb
  // dtp_base_test.bring_up).
  localparam int unsigned PorHoldCycles = 5;
  localparam int unsigned SysResetHoldCycles = 5;
  localparam int unsigned PostResetCycles = 10;
  // dbg_disable settle: the DUT synchronizes dbg_disable through 2-stage
  // flops, the JTAG2AXI bridge fields on clk_i and, with the TAP, the other
  // fields on TCK; four toggling idle TCK cycles plus four system cycles are
  // the TB margin.
  localparam int unsigned DbgDisableTckCycles = 4;
  localparam int unsigned DbgDisableSysCycles = 4;

  // Plumbed by the test before start(): the DTP-local TB interface (reset
  // ladder, dbg_disable stimulus, observables) and the test configuration.
  virtual dtp_tb_if    tb_vif;
  virtual dtp_scan_if  scan_vif;
  virtual dtp_xtrig_if xtrig_vif;
  dtp_test_cfg         test_cfg;
  // Env-owned evidence and observation handles: the aggregate JTAG
  // recorder, the pin-level scan reconstruction with the DUT's Shift-x
  // episodes (a scenario clears the handle to skip scan-length evidence),
  // the scan-window monitor, and the TAP FSM checker, which holds the
  // observed TRST_N level.
  ocah_jtag_checker       evidence;
  dtp_jtag_scan_builder   scan_builder;
  dtp_scan_window_monitor scan_window;
  dtp_tap_fsm_checker     fsm_checker;

  // TAP state tracked across operations (each operation re-syncs the VIP
  // model from it and hands the landing state back).
  protected ocah_jtag_tap_state_e m_tap_state = OCAH_JTAG_TEST_LOGIC_RESET;
  // TAP state sampled by set_trst with TRST_N low and no TCK edge since.
  protected bit [15:0] m_trst_async_state;
  // The scan builder's closed Shift-IR / Shift-DR episode counts when the
  // current JTAG operation started.
  protected int unsigned m_ir_episodes_at_op;
  protected int unsigned m_dr_episodes_at_op;

  function new(string name = "dtp_base_test_seq");
    super.new(name);
  endfunction

  // ------------------------------------------------------------------
  // JTAG operations: one reusable sequence per operation on the primary
  // TAP sequencer.
  // ------------------------------------------------------------------

  function ocah_jtag_tap_state_e current_state();
    return m_tap_state;
  endfunction

  // Re-align tracking after externally driven TAP movement (POR, TRST).
  function void sync_model(ocah_jtag_tap_state_e state);
    m_tap_state = state;
  endfunction

  task tap_reset_op();
    dtp_jtag_tap_reset_seq op = dtp_jtag_tap_reset_seq::type_id::create("tap_reset");
    run_jtag_op(op);
  endtask

  // One TRST level change, then `tck_cycles` TCK cycles with TMS at `tms`.
  task trst_op(bit asserted, int unsigned tck_cycles = 0, bit tms = 1'b1);
    dtp_jtag_trst_seq op = dtp_jtag_trst_seq::type_id::create("trst");
    op.asserted   = asserted;
    op.tck_cycles = tck_cycles;
    op.tms        = tms;
    run_jtag_op(op);
  endtask

  // One raw TCK step from any state.
  task step(bit tms, bit tdi = 1'b0);
    bit tms_bits[] = new[1];
    bit tdi_bits[] = new[1];
    tms_bits[0] = tms;
    tdi_bits[0] = tdi;
    raw_walk(tms_bits, tdi_bits);
  endtask

  task raw_walk(bit tms_bits[], bit tdi_bits[]);
    bit tdo_bits[];
    raw_walk_tdo(tms_bits, tdi_bits, tdo_bits);
  endtask

  // Raw walk returning the TDO sampled in each cycle.
  task raw_walk_tdo(input bit tms_bits[], input bit tdi_bits[], output bit tdo_bits[]);
    dtp_jtag_tms_walk_seq op = dtp_jtag_tms_walk_seq::type_id::create("tms_walk");
    op.tms_bits = tms_bits;
    op.tdi_bits = tdi_bits;
    run_jtag_op(op);
    tdo_bits = op.tdo_bits;
  endtask

  task goto_state(ocah_jtag_tap_state_e target);
    dtp_jtag_goto_state_seq op = dtp_jtag_goto_state_seq::type_id::create("goto_state");
    op.target_state = target;
    run_jtag_op(op);
  endtask

  // Seeded random TMS walk (TDI = 0); read the landing state with
  // current_state().
  task random_tms_walk(int unsigned cycles);
    bit tms_bits[] = new[cycles];
    bit tdi_bits[] = new[cycles];
    if (cycles == 0) return;
    foreach (tms_bits[i]) begin
      tms_bits[i] = $urandom_range(1);
      tdi_bits[i] = 1'b0;
    end
    raw_walk(tms_bits, tdi_bits);
  endtask

  task ir_scan(input bit [63:0] value, input int unsigned width, output bit [63:0] captured);
    dtp_jtag_ir_scan_seq op = dtp_jtag_ir_scan_seq::type_id::create("ir_scan");
    op.value = value;
    op.width = width;
    run_jtag_op(op);
    captured = op.captured;
  endtask

  task dr_scan(input bit [63:0] pattern, input int unsigned width, output bit [63:0] observed);
    dtp_jtag_dr_scan_seq op = dtp_jtag_dr_scan_seq::type_id::create("dr_scan");
    op.pattern = pattern;
    op.width   = width;
    run_jtag_op(op);
    observed = op.observed;
  endtask

  task dr_scan_wide(input bit pattern[], output bit observed[]);
    dtp_jtag_dr_scan_seq op = dtp_jtag_dr_scan_seq::type_id::create("dr_scan_wide");
    op.pattern_bits = pattern;
    run_jtag_op(op);
    observed = op.observed_bits;
  endtask

  // Hand the tracked state to an operation, start it on the JTAG agent
  // sequencer, and take the landing state back. The episode counts taken
  // here bound the scans check_last_scan_length judges: every scan starts in
  // Run-Test/Idle, so the previous operation's last STEP, which publishes
  // after this point, closes no Shift episode.
  protected task run_jtag_op(dtp_jtag_op_seq op);
    if (p_sequencer.m_jtag_seqr == null)
      `uvm_fatal(get_type_name(), "dtp_virtual_sequencer.m_jtag_seqr is null")
    if (scan_builder != null) begin
      m_ir_episodes_at_op = scan_builder.dut_ir_episodes;
      m_dr_episodes_at_op = scan_builder.dut_dr_episodes;
    end
    op.entry_state = m_tap_state;
    op.start(p_sequencer.m_jtag_seqr, this);
    m_tap_state = op.current_state();
  endtask

  // ------------------------------------------------------------------
  // DTP-local TAP helpers and checks.
  // ------------------------------------------------------------------

  // The exported TAP state is `expected` after an operation. A mismatch
  // records a CHK-TAP-STATE FAIL through the env recorder, beside the
  // per-cycle records of dtp_tap_fsm_checker. `checker_tag` names the VPLAN
  // checker (bare `checker` is an IEEE 1800 reserved word).
  function void check_state(dtp_tap_state_e expected, string checker_tag, string what);
    string ctx;
    if (tb_vif.tap_state === expected) begin
      `uvm_info(checker_tag, $sformatf("%s: TAP state %s as expected", what, expected.name()),
                UVM_MEDIUM)
      return;
    end
    ctx = $sformatf(
        "%s %s expected_state=%s observed_onehot=%04h",
        checker_tag,
        what,
        expected.name(),
        tb_vif.tap_state
    );
    if (evidence == null) `uvm_fatal(get_type_name(), "evidence recorder not plumbed by the test")
    void'(evidence.expect_true("CHK-TAP-STATE", tb_vif.tap_state === expected, ctx));
  endfunction

  // CHK-RESET-COUNT: the tb_top assertion counter of a reset this sequence
  // drove advanced by exactly one across the pulse.
  function void check_reset_counted(string which, logic [31:0] before_count,
                                    logic [31:0] after_count, string context_s);
    string ctx = $sformatf(
        "%s before=%0d after=%0d %s", which, before_count, after_count, context_s
    );
    if (evidence == null) `uvm_fatal(get_type_name(), "evidence recorder not plumbed by the test")
    void'(evidence.expect_equal("CHK-RESET-COUNT", 64'(after_count - before_count), 64'd1, ctx));
  endfunction

  // Power-on/system reset sequencing (DTP-local, via dtp_tb_if), the same
  // ladder the base test walks at bring-up. The JTAG pins idle under the
  // VIP driver (tck=0, tms=1, trst_n=1); tap_reset() follows.
  task sys_reset();
    logic [31:0] por_before = tb_vif.por_assert_count;
    logic [31:0] sys_before = tb_vif.sys_rst_assert_count;
    `uvm_info(get_type_name(), "sequencing power-on and system resets", UVM_MEDIUM)
    tb_vif.por_rst_n <= 1'b0;
    tb_vif.sys_rst_n <= 1'b0;
    wait_sys_cycles(PorHoldCycles);
    tb_vif.por_rst_n <= 1'b1;
    wait_sys_cycles(SysResetHoldCycles);
    tb_vif.sys_rst_n <= 1'b1;
    wait_sys_cycles(PostResetCycles);
    check_reset_counted("por_assert_count", por_before, tb_vif.por_assert_count, "sys_reset");
    check_reset_counted("sys_rst_assert_count", sys_before, tb_vif.sys_rst_assert_count,
                        "sys_reset");
  endtask

  // TAP reset: TRST pulse via the driver -> Test-Logic-Reset.
  task tap_reset();
    `uvm_info(get_type_name(), "asserting TRST for TAP reset", UVM_MEDIUM)
    tap_reset_op();
    if (evidence != null)
      void'(evidence.check_reset_to_tlr(tb_vif.tap_state, "after TRST release"));
    check_state(TEST_LOGIC_RESET, "sanity_fsm_visit_chk", "after TRST release");
  endtask

  // Return to Test-Logic-Reset from any state via five TMS=1 cycles.
  task goto_tlr_via_tms();
    bit tms[] = '{1'b1, 1'b1, 1'b1, 1'b1, 1'b1};
    bit tdi[] = '{1'b0, 1'b0, 1'b0, 1'b0, 1'b0};
    raw_walk(tms, tdi);
    if (evidence != null)
      void'(evidence.check_tms_ones_to_tlr(5, tb_vif.tap_state, "after 5x TMS=1"));
    check_state(TEST_LOGIC_RESET, "sanity_scan_path_chk", "after 5x TMS=1");
  endtask

  // Hold or release TRST (active-low value). Asserting is hold_trst() after
  // the level change. Releasing clocks TCK with TMS high, the
  // Test-Logic-Reset self-loop.
  task set_trst(bit value, int unsigned cycles = 1);
    if (value == 1'b0) begin
      trst_op(1'b1);
      hold_trst(cycles);
    end else begin
      trst_op(1'b0, (cycles > 0) ? cycles : 1);
    end
  endtask

  // With TRST asserted and no TCK edge since (the driver idles TCK between
  // items): sample the TAP state once the reset has settled, then clock TCK
  // with TMS low, which leaves Test-Logic-Reset unless the reset holds the
  // controller there.
  task hold_trst(int unsigned cycles);
    wait_sys_cycles(1);
    m_trst_async_state = tb_vif.tap_state;
    repeat ((cycles > 0) ? cycles : 1) step(1'b0);
    sync_model(OCAH_JTAG_TEST_LOGIC_RESET);
    if (evidence != null) evidence.reset_model();
  endtask

  // The TAP state set_trst sampled under TRST_N before any TCK edge.
  function bit [15:0] trst_async_state();
    return m_trst_async_state;
  endfunction

  // Hold power-on reset for `cycles` TCK periods with TRST_N untouched and
  // TCK idle, sample the TAP state and the observed TRST_N under the reset,
  // then release it and idle as long again. The reset moves the TAP to
  // Test-Logic-Reset without a TCK edge, so the tracked state follows it
  // here.
  task pulse_por(input int unsigned cycles, output bit [15:0] state_under_por,
                 output bit trst_n_under_por);
    logic [31:0] before_count = tb_vif.por_assert_count;
    int unsigned hold = (cycles > 0) ? cycles : 1;
    if (fsm_checker == null)
      `uvm_fatal(get_type_name(), "pulse_por() needs fsm_checker plumbed by the test")
    tb_vif.por_rst_n <= 1'b0;
    wait_tck_periods(hold);
    state_under_por  = tb_vif.tap_state;
    trst_n_under_por = fsm_checker.trst_n();
    tb_vif.por_rst_n <= 1'b1;
    wait_tck_periods(hold);
    check_reset_counted("por_assert_count", before_count, tb_vif.por_assert_count, $sformatf(
                        "pulse_por cycles=%0d", cycles));
    sync_model(OCAH_JTAG_TEST_LOGIC_RESET);
  endtask

  // IR scan from Run-Test/Idle (LSB-first), back to Run-Test/Idle.
  virtual task load_ir(bit [IrWidth-1:0] instr);
    bit [63:0] captured;
    `uvm_info(get_type_name(), $sformatf("IR scan: loading 0x%02h (%0d bits)", instr, IrWidth),
              UVM_MEDIUM)
    ir_scan(64'(instr), IrWidth, captured);
    check_state(RUN_TEST_IDLE, "sanity_scan_path_chk", "after IR scan");
    check_last_scan_length(1'b1, IrWidth, $sformatf("ir=0x%02h", instr));
    note_scan(1'b1, IrWidth);
  endtask

  // IR scan of any width from Run-Test/Idle (LSB-first), returning the
  // captured TDO. The PTAP forwards its scan controls to the STAP chain on
  // IR scans too, so a network-wide instruction scan (PTAP IR followed by
  // the STAP chain and any spliced downstream TAP IRs) is longer than the
  // PTAP's own IR; load_ir() stays the plain 6-bit load.
  virtual task ir_scan_raw(input bit [63:0] value, input int unsigned width,
                           output bit [63:0] captured);
    ir_scan(value, width, captured);
    check_state(RUN_TEST_IDLE, "sanity_scan_path_chk", "after raw IR scan");
    check_last_scan_length(1'b1, width, $sformatf("raw ir width=%0d", width));
    note_scan(1'b1, width);
  endtask

  // DR scan from Run-Test/Idle (LSB-first), returning observed TDO.
  virtual task shift_dr(input bit [63:0] pattern, input int unsigned width,
                        output bit [63:0] observed);
    dr_scan(pattern, width, observed);
    check_state(RUN_TEST_IDLE, "sanity_scan_path_chk", "after DR scan");
    check_last_scan_length(1'b0, width, $sformatf("pattern=0x%0h", pattern));
    note_scan(1'b0, width);
  endtask

  // DR scan from Run-Test/Idle as one raw walk (LSB-first), returning
  // observed TDO. TDI holds capture_tdi from the step into Select-DR-Scan
  // through the step into Shift-DR, so a register selected for the scan
  // presents its captured value as the first TDO bit, while a path that
  // returns TDI through no register presents capture_tdi.
  virtual task raw_shift_dr(input bit [63:0] pattern, input int unsigned width,
                            input bit capture_tdi, output bit [63:0] observed);
    // Run-Test/Idle -> Select-DR-Scan -> Capture-DR -> Shift-DR, the shift
    // (its last bit to Exit1-DR), then Update-DR -> Run-Test/Idle.
    int unsigned shift_start = 3;
    bit tms_bits[];
    bit tdi_bits[];
    bit tdo_bits[];
    tms_bits = new[shift_start + width + 2];
    tdi_bits = new[shift_start + width + 2];
    tms_bits[0] = 1'b1;
    for (int unsigned i = 0; i < shift_start; i++) tdi_bits[i] = capture_tdi;
    for (int unsigned i = 0; i < width; i++) begin
      tms_bits[shift_start+i] = (i == width - 1);
      tdi_bits[shift_start+i] = pattern[i];
    end
    tms_bits[shift_start+width] = 1'b1;
    raw_walk_tdo(tms_bits, tdi_bits, tdo_bits);
    observed = '0;
    for (int unsigned i = 0; i < width; i++) observed[i] = tdo_bits[shift_start+i];
    check_state(RUN_TEST_IDLE, "sanity_scan_path_chk", "after raw DR scan");
    check_last_scan_length(1'b0, width, $sformatf("raw pattern=0x%0h", pattern));
    note_scan(1'b0, width);
  endtask

  // Wide DR scan (>64 bits) through the VIP wide-scan path.
  virtual task shift_dr_wide(input bit pattern[], output bit observed[]);
    dr_scan_wide(pattern, observed);
    check_state(RUN_TEST_IDLE, "sanity_scan_path_chk", "after wide DR scan");
    check_last_scan_length(1'b0, pattern.size(), $sformatf("wide width=%0d", pattern.size()));
    note_scan(1'b0, pattern.size());
  endtask

  // Read a test data register by instruction (6-bit IR load + DR scan).
  task read_tdr(input bit [IrWidth-1:0] instr, input int unsigned width, output bit [63:0] value,
                input bit [63:0] shift_value = '0);
    dtp_jtag_read_tdr_seq op = dtp_jtag_read_tdr_seq::type_id::create("read_tdr");
    op.instr       = instr;
    op.width       = width;
    op.shift_value = shift_value;
    run_jtag_op(op);
    value = op.value;
    check_state(RUN_TEST_IDLE, "sanity_scan_path_chk", "after TDR read");
    note_tdr_access(width, $sformatf("read ir=0x%02h", instr));
  endtask

  // Write a test data register by instruction (6-bit IR load + DR scan).
  task write_tdr(input bit [IrWidth-1:0] instr, input int unsigned width, input bit [63:0] value);
    dtp_jtag_write_tdr_seq op = dtp_jtag_write_tdr_seq::type_id::create("write_tdr");
    op.instr = instr;
    op.width = width;
    op.value = value;
    run_jtag_op(op);
    check_state(RUN_TEST_IDLE, "sanity_scan_path_chk", "after TDR write");
    note_tdr_access(width, $sformatf("write ir=0x%02h", instr));
  endtask

  // Scan-length evidence and intent for the two scans of a TDR access.
  protected function void note_tdr_access(int unsigned width, string context_s);
    check_last_scan_length(1'b1, IrWidth, context_s);
    check_last_scan_length(1'b0, width, context_s);
    note_scan(1'b1, IrWidth);
    note_scan(1'b0, width);
  endfunction

  // Scan-intent hook: the family layer records every issued scan for its
  // pin-level cross-check.
  virtual function void note_scan(bit is_ir, int unsigned width);
  endfunction

  // CHK-SCAN-IR-LEN / CHK-SCAN-DR-LEN: the JTAG operation that just returned
  // made exactly one new Shift-x visit of the DUT's exported TAP state
  // (jtag_ptap_state_o) of this kind, and that visit lasted the width the
  // sequence drove. The episode closes on the Shift->Exit1 edge, cycles
  // before the driver's back-to-RTI leg completes.
  function void check_last_scan_length(bit is_ir, int unsigned width, string context_s);
    string check_id = is_ir ? "CHK-SCAN-IR-LEN" : "CHK-SCAN-DR-LEN";
    string kind = is_ir ? "IR" : "DR";
    int unsigned new_episodes;
    if (evidence == null || scan_builder == null) return;
    new_episodes = is_ir ? scan_builder.dut_ir_episodes - m_ir_episodes_at_op :
        scan_builder.dut_dr_episodes - m_dr_episodes_at_op;
    void'(evidence.expect_equal(
        check_id,
        64'(new_episodes),
        64'd1,
        $sformatf(
            "new DUT Shift-%s episodes %s", kind, context_s)
    ));
    if (new_episodes == 1)
      void'(evidence.expect_equal(
          check_id,
          64'(is_ir ? scan_builder.dut_last_ir_len : scan_builder.dut_last_dr_len),
          64'(width),
          $sformatf(
              "kind=%s source=jtag_ptap_state_o %s", kind, context_s)
      ));
  endfunction

  // Read the 32-bit device-identification register via IDCODE.
  task read_idcode(output bit [63:0] observed);
    load_ir(IDCODE_INSTR);
    shift_dr(64'h0, 32, observed);
  endtask

  // sanity_bypass_latency_chk: BYPASS (IR 0x00) => exactly 1-TCK
  // TDI-to-TDO delay: observed = {pattern[width-2:0], 1'b0} LSB-first.
  task check_bypass_latency(input bit [63:0] pattern, input int unsigned width,
                            output bit [63:0] observed);
    shift_dr(pattern, width, observed);
    if (evidence == null) `uvm_fatal(get_type_name(), "evidence recorder not plumbed by the test")
    void'(evidence.check_bypass_latency(observed, pattern, width));
  endtask

  // ------------------------------------------------------------------
  // System domain and lifecycle debug disables (through dtp_tb_if).
  // ------------------------------------------------------------------

  // System-clock cycles: the sequence layer holds no clock handle, so the
  // wait is derived from the period the env published on tb_if.
  task wait_sys_cycles(int unsigned cycles = 4);
    if (tb_vif.clk_period_ns == 0)
      `uvm_fatal(get_type_name(), "tb_if.clk_period_ns is 0; the env did not publish it")
    #(cycles * tb_vif.clk_period_ns * 1ns);
  endtask

  // A falling edge of the system clock. A level driven in that time step
  // reaches the outputs through combinational paths only, before any flop on
  // the system clock can capture it.
  task wait_sys_falling_edge();
    tb_vif.wait_clk_falling_edge();
  endtask

  // Idle for whole TCK periods with no TCK edge (the driver holds TCK
  // low between items): the POR-independence scenario holds power-on
  // reset across TCK periods without clocking the TAP.
  task wait_tck_periods(int unsigned periods);
    if (test_cfg == null || test_cfg.tck_period_ns == 0)
      `uvm_fatal(get_type_name(), "test_cfg.tck_period_ns not available")
    #(periods * test_cfg.tck_period_ns * 1ns);
  endtask

  // System-clock cycles per TCK period, rounded up (bounds for waits that
  // span a TCK-domain operation in system-domain cycles).
  function int unsigned tck_sys_ratio();
    if (test_cfg == null || tb_vif.clk_period_ns == 0)
      `uvm_fatal(get_type_name(), "timing not available for tck_sys_ratio()")
    return (test_cfg.tck_period_ns + tb_vif.clk_period_ns - 1) / tb_vif.clk_period_ns;
  endfunction

  // Pulse rst_n_i without POR/TRST, preserving TAP accessibility.
  task pulse_system_reset(int unsigned cycles = 5);
    logic [31:0] before_count = tb_vif.sys_rst_assert_count;
    tb_vif.sys_rst_n <= 1'b0;
    wait_sys_cycles(cycles);
    tb_vif.sys_rst_n <= 1'b1;
    wait_sys_cycles(cycles);
    check_reset_counted("sys_rst_assert_count", before_count, tb_vif.sys_rst_assert_count,
                        $sformatf("pulse_system_reset cycles=%0d", cycles));
  endtask

  // Settle a dbg_disable change through the DUT's synchronizers.
  task wait_dbg_disable_sync();
    if (dtp_dv_cfg_pkg::JtagEnable) begin
      for (int unsigned i = 0; i < DbgDisableTckCycles; i++) step(1'b0);
    end
    wait_sys_cycles(DbgDisableSysCycles);
  endtask

  // Drive the lifecycle disable vector, then settle through the DUT's
  // synchronizers.
  task set_dbg_disable(sep_lifecycle_ctrl_pkg::dbg_disable_t d);
    tb_vif.drive_dbg_disable(d);
    wait_dbg_disable_sync();
    `uvm_info(get_type_name(), $sformatf("dbg_disable=0x%03h", d), UVM_MEDIUM)
  endtask

  task enable_all_debug();
    set_dbg_disable('0);
  endtask

endclass : dtp_base_test_seq
