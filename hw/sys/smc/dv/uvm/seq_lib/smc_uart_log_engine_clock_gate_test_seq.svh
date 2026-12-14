// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 VNCHIP LABS
//
// Exercises UART log fetches across clock-gate requests with a held SYS_OUT read.
class smc_uart_log_engine_clock_gate_test_seq extends smc_base_test_seq;
  `uvm_object_utils(smc_uart_log_engine_clock_gate_test_seq)
  smc_uart_log_ref_model log_model;
  smc_uart_log_observer log_observer;
  localparam string ChkSetup = "CHK-ULOG-CG-SETUP";
  localparam string ChkPhase = "CHK-ULOG-CG-PHASE";
  localparam string ChkGate = "CHK-ULOG-CG-ACCESS";
  localparam string ChkDone = "CHK-ULOG-CG-DONE";
  localparam string ChkEnable = "CHK-ULOG-CG-ENABLE";
  localparam string ChkRestore = "CHK-ULOG-CG-RESTORE";
  localparam string ChkNonvac = "CHK-NONVAC";
  localparam int unsigned PhaseBound = 20000;
  // UART DLL divisor 1: one 8N1 frame takes 10 * 16 * (1 + 1) peripheral cycles.
  localparam int unsigned Divisor = 1;
  localparam int unsigned FrameBits = 10;
  localparam int unsigned SamplesPerBit = 16;
  localparam int unsigned IdleSamples = FrameBits * SamplesPerBit * (Divisor + 1);
  localparam int unsigned RegionSize = 1024;
  localparam int unsigned MaxBytes = RegionSize / 16;
  // uart_16550_main_wo.rdl: FCR bit 0 enables the FIFOs.
  localparam bit [31:0] FifoEnable = 32'h1;
  localparam int unsigned Ctrl = SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_CTRL_REG_OFFSET;
  localparam int unsigned Region =
      SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_LOG_REGION_SIZE_REG_OFFSET;
  localparam int unsigned RegionAddr =
      SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_LOG_REGION_ADDR_REG_OFFSET;
  localparam int unsigned WriteAddr =
      SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_LOG_WRITE_ADDR_REG_OFFSET;
  localparam int unsigned IntrStatus =
      SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_INTR_STATUS_REG_OFFSET;
  localparam int unsigned IntrEnable =
      SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_INTR_ENABLE_REG_OFFSET;
  localparam int unsigned LogCtrl =
      SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_0__LOG_ENGINE_LOG_CTRL_0__REG_OFFSET;
  protected int unsigned wrap_index, entry_index, byte_length, cell_index;
  protected bit negative;
  protected bit [63:0] cg_addr, saved_cg, source;
  protected bit [63:0] filter_start, filter_end, filter_cfg;
  protected bit [63:0] saved_filter_start, saved_filter_end, saved_filter_cfg;
  protected bit [31:0] saved_lcr, saved_mcr, saved_ier, saved_pad, saved_dll, saved_dlm;
  protected int unsigned read_before, write_before, compares_before, accesses_before;
  protected string cell_name;

  function new(string name = "smc_uart_log_engine_clock_gate_test_seq");
    super.new(name);
  endfunction

  protected function string detail(string label);
    return $sformatf(
        "cell=%s pass=%0d seed=%0d wrapper=%0d entry=%0d %s %s",
        cell_name,
        loop_index,
        scenario_seed,
        wrap_index,
        entry_index,
        label,
        log_observer == null ? "no observer" : log_observer.context_string()
    );
  endfunction

  protected function void require_value(string id, bit condition, string label);
    check_evidence(id, label, 64'(condition), 1, detail(label));
    if (!condition) `uvm_fatal(get_type_name(), detail(label))
  endfunction

  protected function void grade(string id, bit condition, string label);
    check_evidence(id, label, 64'(condition), 64'(!negative), detail(label));
    // A control failure cannot flow into the C4 expected-failure signature.
    if (!condition) `uvm_fatal(get_type_name(), detail(label))
  endfunction

  protected function bit [63:0] uart(int unsigned index);
    return smc_ulog_uart_addr(wrap_index, index);
  endfunction
  protected function bit [63:0] engine(int unsigned offset);
    return smc_ulog_engine_addr(wrap_index, offset);
  endfunction

  protected task write_check(bit [63:0] addr, bit [31:0] value, string label);
    bit [31:0] got;
    csr_write(addr, value, label);
    csr_read(addr, got, {label, " readback"});
    require_value(ChkSetup, got == value, $sformatf("%s expected=%h observed=%h", label, value, got
                  ));
  endtask

  protected task read_source(output bit [63:0] value, input string label);
    bit [31:0] lo, hi;
    // LOG_REGION_ADDR has a 64-bit value and 32-bit access width.
    csr_read(engine(RegionAddr), lo, {label, " low"});
    csr_read(engine(RegionAddr + SmcCsrBytes), hi, {label, " high"});
    value = {hi, lo};
  endtask

  protected task write_source(bit [63:0] value, string label);
    csr_write(engine(RegionAddr), value[31:0], {label, " low"});
    csr_write(engine(RegionAddr + SmcCsrBytes), value[63:32], {label, " high"});
  endtask

  protected task set_gate(bit enabled);
    bit [63:0] got, value;
    value = enabled ? saved_cg | SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_UART_CG_EN_MASK :
        saved_cg & ~64'(SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_UART_CG_EN_MASK);
    mem_write(cg_addr, value, "UART clock-gate request");
    mem_read(cg_addr, got, "UART clock-gate readback");
    require_value(ChkSetup, got == value, $sformatf("gate=%b readback=%h", enabled, got));
  endtask

  protected task idle_gate_control();
    smc_axi_csr_read_seq op;
    bit [31:0] got;
    cell_name = "C0";
    set_gate(1);
    op = smc_axi_csr_read_seq::type_id::create("op");
    op.addr = uart(3);
    op.check_response = 0;
    op.start(p_sequencer.m_sep_in_seqr);
    csr_accesses++;
    grade(ChkGate,
          !op.result.timed_out && op.result.worst_resp() == OCAH_AXI_RESP_SLVERR &&
          op.data == 32'hBADC_AB1E,
          "gated UART CSR answers SLVERR signature");
    set_gate(0);
    csr_read(uart(3), got, "ungated UART LCR");
    grade(ChkGate, got == UART_16550_MAIN_LCR_WLS_MASK, "ungated UART CSR recovers");
  endtask

  protected task prepare();
    bit [31:0] v;
    bit [63:0] pad;
    cg_addr = smc_top_addrmap_pkg::SMC_TOP_SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_BASE_ADDR;
    filter_start = smc_top_addrmap_pkg::
        SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_START_ADDR_BASE_ADDR(0);
    filter_end = smc_top_addrmap_pkg::
        SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_END_ADDR_BASE_ADDR(0);
    filter_cfg = smc_top_addrmap_pkg::
        SMC_TOP_SMC_OUTBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_BASE_ADDR(0);
    wrap_index = int'(random_pattern(16) % SmcUlogWrappers);
    entry_index = loop_index == 0 ? 0 : loop_index == 1 ? 15 : int'(random_pattern(8) % 16);
    byte_length = 8 * (1 + int'(random_pattern(8) % (MaxBytes / 8)));
    if (loop_index == 0) byte_length = 8;
    if (loop_index == 1) byte_length = MaxBytes;
    cell_name = "SETUP";
    mem_read(cg_addr, saved_cg, "saved clock-gate control");
    require_value(ChkSetup, (saved_cg & SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_UART_CG_EN_MASK) == 0,
                  "UART clock initially enabled");
    mem_read(filter_start, saved_filter_start, "saved filter start");
    mem_read(filter_end, saved_filter_end, "saved filter end");
    mem_read(filter_cfg, saved_filter_cfg, "saved filter config");
    for (int unsigned w = 0; w < SmcUlogWrappers; w++) begin
      csr_read(smc_ulog_engine_addr(w, Ctrl), v, "engine disabled baseline");
      require_value(ChkSetup, v == LOG_ENGINE_CTRL_REG_DEFAULT, "all engines initially disabled");
      for (int unsigned e = 0; e < 16; e++) begin
        csr_read(smc_ulog_engine_addr(w, LogCtrl + e * SmcCsrBytes), v, "empty log entry");
        require_value(ChkSetup, v == 0, "all entries initially empty");
      end
    end
    csr_read(uart(5), v, "UART idle baseline");
    begin
      bit idle = (v & UART_16550_MAIN_LSR_TEMT_MASK) != 0;
      bit clean = (v & (UART_16550_MAIN_LSR_DR_MASK | SmcUlogLsrErrors)) == 0;
      require_value(ChkSetup, idle && clean, $sformatf("UART initially idle LSR=%h", v));
    end
    csr_read(uart(2), v, "saved UART FIFO mode");
    require_value(ChkSetup, (v & UART_16550_MAIN_IIR_FIFOS_ENABLED_MASK) == 0,
                  "UART FIFOs initially disabled");
    csr_read(engine(Region), v, "log region baseline");
    require_value(ChkSetup, v == LOG_ENGINE_LOG_REGION_SIZE_REG_DEFAULT, "log region reset value");
    begin
      bit [63:0] base;
      read_source(base, "log source baseline");
      require_value(ChkSetup, base == LOG_ENGINE_LOG_REGION_ADDR_REG_DEFAULT,
                    "log source reset value");
    end
    csr_read(engine(WriteAddr), v, "log destination baseline");
    require_value(ChkSetup, v == LOG_ENGINE_LOG_WRITE_ADDR_REG_DEFAULT,
                  "log destination reset value");
    csr_read(engine(IntrEnable), v, "log interrupt baseline");
    require_value(ChkSetup, v == LOG_ENGINE_INTR_ENABLE_REG_DEFAULT,
                  "log interrupt enable reset value");
    csr_read(uart(3), saved_lcr, "saved UART LCR");
    require_value(ChkSetup, (saved_lcr & UART_16550_MAIN_LCR_DLAB_MASK) == 0, "DLAB baseline zero");
    csr_read(uart(4), saved_mcr, "saved UART MCR");
    csr_read(uart(1), saved_ier, "saved UART IER");
    pad = smc_top_addrmap_pkg::
        SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LOG_ENGINE_CTRL_CTRL_BASE_ADDR(wrap_index);
    csr_read(pad, saved_pad, "saved UART padmux");
    csr_write(uart(3), UART_16550_MAIN_LCR_DLAB_MASK, "select divisor");
    csr_read(uart(0), saved_dll, "saved divisor low");
    csr_read(uart(1), saved_dlm, "saved divisor high");
    write_check(uart(0), Divisor, "divisor low");
    write_check(uart(1), 0, "divisor high");
    write_check(uart(3), UART_16550_MAIN_LCR_WLS_MASK, "UART 8N1");
    write_check(uart(4), UART_16550_MAIN_MCR_LOOP_MASK, "UART internal loopback");
    write_check(uart(1), 0, "UART interrupts disabled");
    // FCR is write-only; IIR reports the FIFO-enable state.
    csr_write(uart(2), FifoEnable, "UART FIFOs enabled");
    csr_read(uart(2), v, "UART FIFO status");
    require_value(
        ChkSetup,
        (v & UART_16550_MAIN_IIR_FIFOS_ENABLED_MASK) == UART_16550_MAIN_IIR_FIFOS_ENABLED_MASK,
        "IIR reports enabled FIFOs");
    write_check(pad, UART_LOG_ENGINE_CTRL_CTRL_UART_EN_MASK, "UART padmux enabled");
    mem_write(filter_cfg, 0, "filter disabled");
    mem_write(filter_start, 0, "filter start");
    mem_write(filter_end, 64'h00FF_FFFF_FFFF_FFFF, "filter end");
    mem_write(filter_cfg,
              FILTER_CTRL_FILTER_CONFIG_READ_ALLOWED_MASK |
              FILTER_CTRL_FILTER_CONFIG_WRITE_ALLOWED_MASK |
              FILTER_CTRL_FILTER_CONFIG_ENTRY_ENABLED_MASK |
              FILTER_CTRL_FILTER_CONFIG_ALLOW_BURST_MASK,
              "filter enabled");
    begin
      bit [63:0] got;
      mem_read(filter_start, got, "programmed filter start");
      require_value(ChkSetup, got == 0, "filter start programming");
      mem_read(filter_end, got, "programmed filter end");
      require_value(ChkSetup, got == 64'h00FF_FFFF_FFFF_FFFF, "filter end programming");
      mem_read(filter_cfg, got, "programmed filter permissions");
      require_value(ChkSetup,
                    (got & FILTER_CTRL_FILTER_CONFIG_READ_ALLOWED_MASK) != 0 &&
                 (got & FILTER_CTRL_FILTER_CONFIG_WRITE_ALLOWED_MASK) != 0 &&
                 (got & FILTER_CTRL_FILTER_CONFIG_ENTRY_ENABLED_MASK) != 0 &&
                 (got & FILTER_CTRL_FILTER_CONFIG_ALLOW_BURST_MASK) != 0,
                    "filter permissions programming");
    end
    idle_gate_control();
    read_before = sep_in_history.read_count();
    write_before = sep_in_history.write_count();
    compares_before = scoreboard.compare_count(SmcFeatureUartLogStream);
    accesses_before = csr_accesses + mem_accesses;
  endtask

  protected task await_phase();
    bit reached = 0;
    bit [31:0] lsr;
    for (int unsigned i = 0; i < PhaseBound; i++) begin
      if (log_observer.source_ar > 0 && log_observer.outstanding() > 0) begin
        reached = 1;
        break;
      end
      wait_smc_cycles(1);
    end
    grade(ChkPhase, reached && log_observer.source_r == 0 && log_observer.background_ar == 0,
          "source AR accepted and R held without background");
    csr_read(uart(5), lsr, "UART before first response");
    grade(ChkPhase, (lsr & UART_16550_MAIN_LSR_DR_MASK) == 0 && (lsr & SmcUlogLsrErrors) == 0,
          "UART empty before response release");
  endtask

  protected task finish_cell(int unsigned expected_size);
    bit [31:0] lsr, value, left;
    bit finished = 0;
    int unsigned count = 0;
    int unsigned before_compare = scoreboard.compare_count(SmcFeatureUartLogStream);
    // Each poll includes a CSR round trip; budget also covers every serialized frame.
    int unsigned poll_bound = (expected_size + 2) * IdleSamples;
    for (int unsigned p = 0; p < poll_bound; p++) begin
      csr_read(uart(5), lsr, "UART drain status");
      grade("CHK-ULOG-CG-ERROR", (lsr & SmcUlogLsrErrors) == 0, $sformatf(
            "UART error status=%h", lsr));
      if ((lsr & UART_16550_MAIN_LSR_DR_MASK) != 0) begin
        csr_read(uart(0), value, "UART RBR byte");
        count++;
      end
      if (count >= expected_size && (lsr & UART_16550_MAIN_LSR_TEMT_MASK) != 0) begin
        csr_read(engine(LogCtrl + entry_index * SmcCsrBytes), left, "completed LOG_CTRL");
        if (left == 0) begin
          finished = 1;
          break;
        end
      end
    end
    if (!finished)
      csr_read(engine(LogCtrl + entry_index * SmcCsrBytes), left,
               "entry length at completion timeout");
    // Stop a control failure before it can produce a C4 expected-failure signature.
    grade(ChkDone, finished && count == expected_size, $sformatf(
          "completion bytes=%0d expected=%0d LSR=%h LOG_CTRL=%h", count, expected_size, lsr, left));
    wait_smc_cycles(int'($ceil(
                    IdleSamples * env_cfg.periph_clk_period_ns / env_cfg.smc_clk_period_ns)));
    csr_read(uart(5), lsr, "UART tail status");
    grade(ChkDone, (lsr & UART_16550_MAIN_LSR_DR_MASK) == 0, "no byte after completed transmitter");
    csr_read(engine(IntrStatus), value, "log error status");
    grade("CHK-ULOG-CG-ERROR", value == 0, "no log fetch/write errors");
    uvm_wait_for_nba_region();
    begin
      bit complete = log_observer.byte_count() == expected_size &&
          log_observer.source_ar > 0 && log_observer.outstanding() == 0;
      int unsigned paired;
      require_value(ChkNonvac, complete, "monitor sees bytes and completed source reads");
      log_observer.close();
      paired = scoreboard.compare_count(SmcFeatureUartLogStream) - before_compare;
      require_value(ChkNonvac, paired == 1, $sformatf("paired UART streams=%0d", paired));
    end
  endtask

  protected task run_cell(int unsigned kind, string label);
    bit [7:0] payload[$], stored[$];
    bit [31:0] value;
    int unsigned armed_samples;
    string key;
    cell_name = label;
    source = 64'h0200_0000 + 64'(loop_index) * 64'h10000 + 64'(++cell_index) * RegionSize;
    require_value(ChkSetup,
                  source >= 64'h0200_0000 && source + RegionSize <= env_cfg.sys_out_mem_bytes,
                  "source fits backing memory");
    for (int unsigned i = 0; i < byte_length; i++) payload.push_back(8'(random_pattern(8)));
    // Distinct cell/pass tags discriminate stale payloads without skipping RNG draws.
    payload[0] = 8'((wrap_index << 5) | cell_index);
    payload[1] = 8'(loop_index);
    p_sequencer.m_sys_out_slave_seq.write_bytes(source + entry_index * MaxBytes, payload);
    p_sequencer.m_sys_out_slave_seq.read_bytes(source + entry_index * MaxBytes, byte_length,
                                               stored);
    require_value(ChkSetup, stored == payload, "source backing image initialized");
    write_check(engine(Ctrl), 0, "log engine disabled");
    write_check(engine(Region), RegionSize, "log region size");
    write_source(source, "log source region");
    begin
      bit [63:0] got;
      read_source(got, "log source readback");
      require_value(ChkSetup, got == source, "log source programming");
    end
    write_check(engine(WriteAddr), 32'(uart(0)), "log UART destination");
    write_check(engine(IntrEnable), 0, "log interrupts disabled");
    csr_read(engine(IntrStatus), value, "log error baseline");
    require_value(ChkSetup, value == 0, "log error baseline clear");
    write_check(engine(Ctrl), LOG_ENGINE_CTRL_EN_MASK, "log engine enabled");
    key = $sformatf("pass=%0d cell=%s wrapper=%0d", loop_index, label, wrap_index);
    log_model.declare_payload(key, payload);
    armed_samples = log_observer.sample_count;
    log_observer.arm(key, wrap_index, source + entry_index * MaxBytes, byte_length);
    tb_vif.output_axi_resp_hold <= 1;
    for (int unsigned i = 0; i < PhaseBound; i++) begin
      if (log_observer.sample_count != armed_samples) break;
      wait_smc_cycles(1);
    end
    require_value(ChkSetup, log_observer.sample_count != armed_samples, "phase observer samples");
    csr_write(engine(LogCtrl + entry_index * SmcCsrBytes), byte_length, "submit log");
    await_phase();
    if (kind == 2 || kind == 4) set_gate(1);
    if (kind == 2) set_gate(0);
    if (kind == 3) begin
      write_check(engine(Ctrl), 0, "disable pending log");
      csr_read(engine(LogCtrl + entry_index * SmcCsrBytes), value, "pending length while off");
      grade(ChkEnable, value == byte_length, "disable preserves pending length");
    end
    wait_smc_cycles(int'($ceil(
                    test_cfg.uart_log_cg_hold_periph_cycles *
                             env_cfg.periph_clk_period_ns / env_cfg.smc_clk_period_ns
                    )));
    tb_vif.output_axi_resp_hold <= 0;
    if (kind == 3 || kind == 4) begin
      bit drained = 0;
      for (int unsigned i = 0; i < PhaseBound; i++) begin
        if (log_observer.source_r > 0 && log_observer.outstanding() == 0) begin
          drained = 1;
          break;
        end
        wait_smc_cycles(1);
      end
      grade(ChkPhase, drained && log_observer.background_ar == 0,
            "held SYS_OUT response accepted without background");
    end
    if (kind == 4) set_gate(0);
    if (kind == 3) write_check(engine(Ctrl), LOG_ENGINE_CTRL_EN_MASK, "restart pending log");
    finish_cell(byte_length);
    write_check(engine(Ctrl), 0, "idle engine disabled");
  endtask

  protected task restore();
    bit [63:0] got, pad;
    cell_name = "RESTORE";
    write_check(engine(Region), LOG_ENGINE_LOG_REGION_SIZE_REG_DEFAULT, "restore region size");
    write_source(LOG_ENGINE_LOG_REGION_ADDR_REG_DEFAULT, "restore source");
    read_source(got, "restored source");
    require_value(ChkRestore, got == LOG_ENGINE_LOG_REGION_ADDR_REG_DEFAULT, "source restored");
    write_check(engine(WriteAddr), LOG_ENGINE_LOG_WRITE_ADDR_REG_DEFAULT, "restore destination");
    write_check(uart(3), UART_16550_MAIN_LCR_DLAB_MASK, "select saved divisor");
    write_check(uart(0), saved_dll, "restore divisor low");
    write_check(uart(1), saved_dlm, "restore divisor high");
    write_check(uart(3), saved_lcr, "restore LCR");
    // FIFO mode is restored only after all bytes and entry lengths have retired.
    csr_write(uart(2), 0, "restore disabled FIFO mode");
    begin
      bit [31:0] iir;
      csr_read(uart(2), iir, "restored FIFO mode");
      require_value(ChkRestore, (iir & UART_16550_MAIN_IIR_FIFOS_ENABLED_MASK) == 0,
                    "FIFO mode restored");
    end
    write_check(uart(4), saved_mcr, "restore MCR");
    write_check(uart(1), saved_ier, "restore IER");
    pad = smc_top_addrmap_pkg::
        SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LOG_ENGINE_CTRL_CTRL_BASE_ADDR(wrap_index);
    write_check(pad, saved_pad, "restore padmux");
    mem_write(filter_cfg, 0, "filter disable restore");
    mem_write(filter_start, saved_filter_start, "restore filter start");
    mem_read(filter_start, got, "restored filter start");
    require_value(ChkRestore, got == saved_filter_start, "filter start restored");
    mem_write(filter_end, saved_filter_end, "restore filter end");
    mem_read(filter_end, got, "restored filter end");
    require_value(ChkRestore, got == saved_filter_end, "filter end restored");
    mem_write(filter_cfg, saved_filter_cfg, "restore filter config");
    mem_read(filter_cfg, got, "restored filter config");
    require_value(ChkRestore, got == saved_filter_cfg, "filter config restored");
    mem_write(cg_addr, saved_cg, "restore clock gate");
    mem_read(cg_addr, got, "restored clock gate");
    require_value(ChkRestore, got == saved_cg, "clock gate restored");
  endtask

  task body();
    string required_ids[$] = '{
        ChkFuseSense,
        ChkCsrResp,
        ChkMemResp,
        ChkSetup,
        ChkPhase,
        ChkGate,
        ChkDone,
        "CHK-ULOG-CG-ERROR",
        ChkNonvac,
        ChkRestore
    };
    seed_scenario_rng();
    if (test_cfg.uart_log_cg_last_cell == 3) required_ids.push_back(ChkEnable);
    attach_evidence(required_ids);
    negative = test_cfg.uart_log_cg_sequence_negative;
    require_value(ChkSetup, !(negative && test_cfg.uart_log_stream_scoreboard_negative),
                  "negative controls are mutually exclusive");
    require_value(ChkSetup, log_model != null && log_observer != null, "UART log handles plumbed");
    require_value(ChkSetup, test_cfg.uart_log_cg_last_cell inside {2, 3, 4}, "valid last cell");
    require_value(ChkSetup,
                  test_cfg.uart_log_cg_hold_periph_cycles > 0 &&
               test_cfg.uart_log_cg_hold_periph_cycles <= PhaseBound / 2,
                  $sformatf(
                  "bounded peripheral hold cycles=%0d max=%0d",
                  test_cfg.uart_log_cg_hold_periph_cycles,
                  PhaseBound / 2
                  ));
    log_model.negative = test_cfg.uart_log_stream_scoreboard_negative;
    wait_fuse_sense_done();
    prepare();
    run_cell(1, "C1");
    run_cell(2, "C2");
    if (test_cfg.uart_log_cg_last_cell == 3) run_cell(3, "C3");
    else if (test_cfg.uart_log_cg_last_cell == 4) begin
      require_value(ChkSetup, uvm_report_server::get_server().get_severity_count(UVM_ERROR) == 0,
                    "controls have no errors before C4");
      run_cell(4, "C4");
      run_cell(1, "FRESH");
    end
    require_value(ChkNonvac,
                  sep_in_history.read_count() - read_before +
               sep_in_history.write_count() - write_before == csr_accesses + mem_accesses -
               accesses_before,
                  "completed SEP_IN accesses match helper delta");
    restore();
    finalize_evidence();
  endtask
endclass : smc_uart_log_engine_clock_gate_test_seq
