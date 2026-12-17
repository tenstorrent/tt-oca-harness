// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// JTAG2AXI bridges with clk_i stopped while TCK runs. A pass runs two cases
// in a seeded order.
//
//   operation      On each bridge, in a seeded order, a seeded DMI read or
//                  write of sbaddress0, with clk_i stopped either before its
//                  Update-DR or within DtpDmiBusyTck TCK cycles after it,
//                  seeded. With TCK running, DMI scans probe the operation,
//                  each a seeded number of TCK cycles from the settle bound
//                  to the bench's idle cycles after the last scan. With clk_i
//                  stopped before the update, every probe finds the operation
//                  in progress: the capture of a read reads busy, and every
//                  update sets the sticky busy status, which the next capture
//                  shows. With clk_i stopped after the update, one probe finds
//                  the operation in progress or complete. clk_i then runs
//                  again, and after the bench's idle cycles a capture shows the
//                  operation's address and data, with the sticky status the
//                  probes left. A dmireset or an op-3 update, seeded, clears
//                  it, a read of sbaddress0 returns the value the operation
//                  left, and a bus write and a bus read reach the port.
//   reset_release  The bridge reset asserted with clk_i running or stopped,
//                  seeded, and released with clk_i stopped. With TCK running,
//                  every bridge's TCK side leaves reset after
//                  DtpJ2aResetSyncTck TCK edges and its clk_i side stays in
//                  reset. On a seeded bridge, a DMI write of dmactive then
//                  stays in progress through seeded probes as in the operation
//                  case. When clk_i runs again, every clk_i side leaves reset
//                  after DtpJ2aResetSyncTck clk_i edges, the write completes,
//                  and once the sticky status clears the bridge reads dmactive
//                  1. Every bridge then reaches its port.
//
// Every probe shifts the address and data the operation completes with, and
// op 0, so an update that finds the operation complete loads the same fields.
// No bus access is outstanding while clk_i is stopped. CHK-J2A-CLK-STOP
// judges the probes, the completion, the recovery and both releases, and
// CHK-RESET-COUNT the one bridge reset assertion the reset_release case
// drives. The cocotb twin is seq_lib/dtp_jtag2axi_clock_stop_test_seq.py.

class dtp_jtag2axi_clock_stop_test_seq extends dtp_jtag2axi_base_test_seq;
  `uvm_object_utils(dtp_jtag2axi_clock_stop_test_seq)

  // Most probes while clk_i is stopped before the update.
  localparam int unsigned StoppedProbesMax = 3;
  // Most clk_i cycles the bridge reset stays asserted before clk_i stops, and
  // TCK cycles it stays asserted with clk_i stopped.
  localparam int unsigned ResetHoldClkMax = 8;
  localparam int unsigned ResetHoldTckMax = 8;
  // Most TCK cycles past the synchronizer depth that TCK runs after the
  // release before the first scan.
  localparam int unsigned ReleaseTckMarginMax = 16;
  localparam bit [2:0] AllBridges = 3'b111;
  localparam bit [31:0] DmActive = 32'h1;
  // The parts of CHK-J2A-CLK-STOP that +DTP_J2A_CLK_STOP_NEGATIVE=<part>
  // corrupts: the status the capture after clk_i runs again shows, the status
  // of each probe with clk_i stopped, or the clk_i-side resets, expected
  // released before clk_i runs.
  localparam int unsigned ClkStopNegativeResume = 1;
  localparam int unsigned ClkStopNegativeProbe = 2;
  localparam int unsigned ClkStopNegativeRelease = 3;

  function new(string name = "dtp_jtag2axi_clock_stop_test_seq");
    super.new(name);
  endfunction

  task body();
    string  cases[$] = '{"operation", "reset_release"};
    string  order = "";
    names_t names = bridge_names();
    if (test_cfg.j2a_clk_stop_negative > ClkStopNegativeRelease)
      `uvm_fatal(get_type_name(), $sformatf(
                 "+DTP_J2A_CLK_STOP_NEGATIVE=%0d: the parts are 1 (resume), 2 (probe), and 3 (release)",
                 test_cfg.j2a_clk_stop_negative
                 ))
    seed_scenario_rng();
    `uvm_info(get_type_name(), "=== JTAG2AXI bridges with clk_i stopped ===", UVM_LOW)
    enable_all_debug();
    tap_reset();
    step(1'b0);
    cases.shuffle();
    foreach (cases[c]) begin
      if (cases[c] == "operation") operation_case();
      else reset_release_case();
      order = {order, (c == 0) ? "" : " ", cases[c]};
    end
    foreach (names[n]) begin
      check_responder_activity(dtp_j2a_target_by_name(names[n]), 1, {names[n], ".clock_stop"});
    end
    `uvm_info(
        get_type_name(),
        $sformatf(
            "Summary: clk_i stopped at TCK %0d ns, clk_i %0d ns: order=%s settle_tck=%0d idle_tck=%0d",
            test_cfg.tck_period_ns, tb_vif.clk_period_ns, order, settle_tck(), idle_tck()), UVM_LOW)
  endtask

  // On each bridge, a read or a write of sbaddress0 with clk_i stopped before
  // or after its update; it completes when clk_i runs again, and the bridge
  // recovers.
  task operation_case();
    names_t names = bridge_names();
    names.shuffle();
    foreach (names[n]) begin
      dtp_j2a_target_t        t = dtp_j2a_target_by_name(names[n]);
      bit                     is_read = 1'($urandom_range(1, 0));
      bit                     stop_first = 1'($urandom_range(1, 0));
      string                  access;
      string                  stop_point;
      string                  ctx;
      bit              [31:0] stored;
      bit              [31:0] data;
      bit              [31:0] result;
      bit              [31:0] value;
      bit              [1:0] status;
      int unsigned            update_tck;
      int unsigned            stopped_tck;
      access     = pick(is_read, "read", "write");
      stop_point = pick(stop_first, "stop_first", "update_first");
      ctx        = $sformatf("%s.operation.%s.%s", t.name, access, stop_point);
      set_sbaddress0(t, ctx, stored);
      select_dmi(t);
      if (is_read) begin
        data   = $urandom();
        result = stored;
      end else begin
        data   = random_sbaddress0(t);
        result = data;
      end
      if (stop_first) tb_vif.stop_clk();
      dmi_raw(t, DTP_DM_SBADDRESS0, data, is_read ? DTP_DMI_OP_READ : DTP_DMI_OP_WRITE,
              DTP_DMI_SUCCESS, ctx, 1'b0, 1'b1, DTP_DM_SBADDRESS0, stored);
      if (stop_first) begin
        stopped_probes(t, DTP_DM_SBADDRESS0, result, is_read, ctx);
      end else begin
        update_tck  = $urandom_range(DtpDmiBusyTck - 1, 0);
        stopped_tck = $urandom_range(idle_tck(), settle_tck());
        `uvm_info(get_type_name(), $sformatf(
                  "%s: clk_i stops %0d TCK after the update, probe %0d TCK after the stop",
                  ctx,
                  update_tck,
                  stopped_tck
                  ), UVM_LOW)
        run_test_idle(update_tck);
        tb_vif.stop_clk();
        run_test_idle(stopped_tck);
        probe(DTP_DM_SBADDRESS0, result, status);
      end
      resume(t, DTP_DM_SBADDRESS0, result, stop_first, ctx);
      dmi_read(t, DTP_DM_SBADDRESS0, {ctx, ".after"}, value);
      record_field(t, DtpJ2aClkStopCheckId, "sbaddress0", 64'(value), 64'(result), ctx);
      port_access(t, 1'b0, DtpJ2aClkStopCheckId, ctx);
      port_access(t, 1'b1, DtpJ2aClkStopCheckId, ctx);
    end
  endtask

  // The bridge reset released with clk_i stopped: the TCK sides leave reset
  // and the clk_i sides do not until clk_i runs; a dmactive write on a seeded
  // bridge waits for them, and every bridge then reaches its port.
  task reset_release_case();
    names_t                 names = bridge_names();
    bit                     stop_first = 1'($urandom_range(1, 0));
    bit              [31:0] errors = tb_vif.j2a_release_err_count;
    bit              [31:0] assertions = tb_vif.j2a_rst_assert_count;
    bit              [31:0] dmcontrol;
    dtp_j2a_target_t        judged;
    string                  ctx;
    names.shuffle();
    judged = dtp_j2a_target_by_name(names[0]);
    ctx = $sformatf("%s.reset_release.%s", judged.name,
                    pick(stop_first, "stop_first", "reset_first"));
    release_reset_with_clk_stopped(stop_first, ctx);
    check_reset_counted("j2a_rst_assert_count", assertions, tb_vif.j2a_rst_assert_count, {
                        ctx, ".bridge_reset"});
    check_release(judged, 1'b0, errors, {ctx, ".tck_released"});
    select_dmi(judged);
    dmi_raw(judged, DTP_DM_DMCONTROL, DmActive, DTP_DMI_OP_WRITE, DTP_DMI_SUCCESS, ctx, 1'b0, 1'b1,
            '0, '0);
    stopped_probes(judged, DTP_DM_DMCONTROL, DmActive, 1'b0, ctx);
    resume(judged, DTP_DM_DMCONTROL, DmActive, 1'b1, ctx);
    check_release(judged, 1'b1, errors, {ctx, ".clk_released"});
    dmi_read(judged, DTP_DM_DMCONTROL, {ctx, ".after"}, dmcontrol);
    record_field(judged, DtpJ2aClkStopCheckId, "dmactive", 64'(dmcontrol & DmActive), 64'd1, ctx);
    foreach (names[n]) begin
      dtp_j2a_target_t t = dtp_j2a_target_by_name(names[n]);
      if (n != 0) activate_dm(t);
      port_access(t, 1'($urandom_range(1, 0)), DtpJ2aClkStopCheckId, {t.name, ".reset_release"});
    end
  endtask

  // Assert the system reset and stop clk_i in the order `stop_first` names,
  // hold the reset for a seeded TCK count, then release it and run TCK past
  // the bridge reset synchronizer with clk_i stopped.
  task release_reset_with_clk_stopped(bit stop_first, string ctx);
    int unsigned hold_clk = 0;
    int unsigned hold_tck;
    int unsigned margin_tck;
    if (stop_first) begin
      tb_vif.stop_clk();
      tb_vif.sys_rst_n = 1'b0;
    end else begin
      tb_vif.sys_rst_n = 1'b0;
      hold_clk = $urandom_range(ResetHoldClkMax, 1);
      wait_sys_cycles(hold_clk);
      tb_vif.stop_clk();
    end
    hold_tck   = $urandom_range(ResetHoldTckMax, 1);
    margin_tck = $urandom_range(ReleaseTckMarginMax, 1);
    `uvm_info(
        get_type_name(),
        $sformatf(
            "%s: reset held %0d clk_i cycles before the stop and %0d TCK after it, then %0d TCK past the synchronizer",
            ctx, hold_clk, hold_tck, margin_tck), UVM_LOW)
    run_test_idle(hold_tck);
    tb_vif.sys_rst_n = 1'b1;
    run_test_idle(DtpJ2aResetSyncTck + margin_tck);
  endtask

  // Activate the Debug Module and write a seeded sbaddress0 after an sbcs
  // write that clears sbreadonaddr, so no read starts; `value` is the value
  // written.
  task set_sbaddress0(input dtp_j2a_target_t t, input string ctx, output bit [31:0] value);
    dtp_sbcs_t sbcs = '0;
    activate_dm(t);
    sbcs.sbaccess = 3'(t.default_size);
    dmi_write(t, DTP_DM_SBCS, 32'(sbcs), {ctx, ".sbcs"});
    value = random_sbaddress0(t);
    dmi_write(t, DTP_DM_SBADDRESS0, value, {ctx, ".setup"});
  endtask

  // Probe an operation started with clk_i stopped a seeded number of times,
  // each a seeded number of TCK cycles after the last scan: every capture
  // reads busy, except the first capture of a write, which reads 0. The
  // probes load `address` and `data`, the fields the operation completes
  // with.
  task stopped_probes(dtp_j2a_target_t t, bit [6:0] address, bit [31:0] data, bit is_read,
                      string ctx);
    int unsigned probes = $urandom_range(StoppedProbesMax, 1);
    for (int unsigned i = 0; i < probes; i++) begin
      bit          [1:0] status;
      bit          [1:0] expected = (is_read || i > 0) ? DTP_DMI_BUSY : DTP_DMI_SUCCESS;
      int unsigned       wait_tck = $urandom_range(idle_tck(), settle_tck());
      if (test_cfg.j2a_clk_stop_negative == ClkStopNegativeProbe)
        expected = (expected == DTP_DMI_BUSY) ? DTP_DMI_SUCCESS : DTP_DMI_BUSY;
      `uvm_info(get_type_name(), $sformatf(
                "%s.probe%0d: %0d TCK after the last scan, clk_i stopped", ctx, i, wait_tck),
                UVM_LOW)
      run_test_idle(wait_tck);
      probe(address, data, status);
      record_field(t, DtpJ2aClkStopCheckId, "status", 64'(status), 64'(expected), $sformatf(
                   "%s.probe%0d", ctx, i));
    end
  endtask

  // A DMI scan whose update is op 0 of `address` and `data`, the fields the
  // operation completes with; `status` is the status it captured. The
  // reference models judge the capture.
  task probe(input bit [6:0] address, input bit [31:0] data, output bit [1:0] status);
    bit       [63:0] captured;
    dtp_dmi_t        dmi;
    dmi_shift(address, data, DTP_DMI_OP_NOP, 1'b0, captured);
    dmi    = dtp_j2a_unpack_dmi(captured);
    status = dmi.op;
  endtask

  // Run clk_i again; after the bench's idle cycles a capture shows `address`
  // and `data` with the sticky busy status when `busy`, and a seeded dmireset
  // or op-3 update clears it. With `busy`, the DTMCS scan that writes
  // dmireset reads that status in dmistat.
  task resume(dtp_j2a_target_t t, bit [6:0] address, bit [31:0] data, bit busy, string ctx);
    bit                 dmireset = 1'($urandom_range(1, 0));
    bit          [63:0] captured;
    bit          [63:0] dtmcs;
    bit          [1:0] expected;
    dtp_dmi_t           dmi;
    string              completed_ctx = {ctx, ".completed"};
    `uvm_info(get_type_name(), $sformatf("%s: clk_i runs again; %s clears the status", ctx, pick(
                                         dmireset, "dmireset", "op 3")), UVM_LOW)
    tb_vif.resume_clk();
    run_test_idle(idle_tck());
    dmi_shift(address, data, dmireset ? DTP_DMI_OP_NOP : DTP_DMI_OP_CLEAR, 1'b0, captured);
    dmi = dtp_j2a_unpack_dmi(captured);
    expected = (test_cfg.j2a_clk_stop_negative == ClkStopNegativeResume) ? DTP_DMI_SUCCESS :
        DTP_DMI_BUSY;
    record_field(t, DtpJ2aClkStopCheckId, "address", 64'(dmi.address), 64'(address), completed_ctx);
    record_field(t, DtpJ2aClkStopCheckId, "data", 64'(dmi.data), 64'(data), completed_ctx);
    if (busy)
      record_field(t, DtpJ2aClkStopCheckId, "status", 64'(dmi.op), 64'(expected), completed_ctx);
    if (dmireset) begin
      read_tdr(IrWidth'(t.dtmcs_instr), DtpDtmcsLen, dtmcs, 64'(1) << DtpDtmcsDmiresetBit);
      if (busy)
        record_field(t, DtpJ2aClkStopCheckId, "dmistat", 64'(dtmcs[DtpDtmcsDmistatLsb+:2]),
                     64'(expected), {ctx, ".dmireset"});
    end
    dtmcs_scan(t, '0, DTP_DMI_SUCCESS, {ctx, ".recovered"});
  endtask

  // Every bridge's TCK side out of reset after the synchronizer's depth of
  // TCK edges, and its clk_i side out of reset after that depth of clk_i
  // edges with `clk_released` and in reset otherwise, with no change of
  // either that breaks a reset rule since the count `errors`.
  function void check_release(dtp_j2a_target_t t, bit clk_released, bit [31:0] errors, string ctx);
    names_t names = bridge_names();
    bit     expect_clk_released = clk_released;
    if (test_cfg.j2a_clk_stop_negative == ClkStopNegativeRelease) expect_clk_released = 1'b1;
    record_field(t, DtpJ2aClkStopCheckId, "arst_tck_n", 64'(tb_vif.j2a_arst_tck_n), 64'(AllBridges),
                 ctx);
    record_field(t, DtpJ2aClkStopCheckId, "arst_clk_n", 64'(tb_vif.j2a_arst_clk_n),
                 expect_clk_released ? 64'(AllBridges) : 64'd0, ctx);
    record_field(t, DtpJ2aClkStopCheckId, "errors", 64'(32'(tb_vif.j2a_release_err_count - errors)),
                 64'd0, ctx);
    foreach (names[n]) begin
      dtp_j2a_target_t b = dtp_j2a_target_by_name(names[n]);
      record_field(t, DtpJ2aClkStopCheckId, {b.name, ".tck_edges"},
                   64'(tb_vif.j2a_tck_release_edges[b.reset_arm_bit]), 64'(DtpJ2aResetSyncTck),
                   ctx);
      if (clk_released)
        record_field(t, DtpJ2aClkStopCheckId, {b.name, ".clk_edges"},
                     64'(tb_vif.j2a_clk_release_edges[b.reset_arm_bit]), 64'(DtpJ2aResetSyncTck),
                     ctx);
    end
  endfunction

endclass : dtp_jtag2axi_clock_stop_test_seq
