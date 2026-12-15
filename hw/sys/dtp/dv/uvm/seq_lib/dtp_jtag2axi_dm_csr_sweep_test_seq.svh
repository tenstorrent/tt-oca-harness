// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// JTAG2AXI Debug Module register sweep, on each bridge in a seeded order. The
// Debug Module of each bridge follows debug specification 0.13 and has one
// hart, which is always unavailable, so an abstract command has no function.
// On an active Debug Module:
//
//   data, progbuf  data0 to data[datacount-1] and progbuf0 to
//                  progbuf[progbufsize-1] read back each word written:
//                  walking one, walking zero and seeded random words, and a
//                  seeded word while cmderr is 2. The words above those
//                  counts read 0 after a write.
//   dmstatus       version reads 2 and authenticated 1. The one hart is
//                  unavailable: allunavail and anyunavail read 1, and the
//                  halted, running and nonexistent fields read 0. hartinfo
//                  gives a datasize of 12 or less. A write changes neither
//                  dmstatus nor hartinfo.
//   haltsum0 to    Read 0 after a write: no hart halts, and each bridge has
//   haltsum3,      one Debug Module.
//   nextdm
//   abstractcs     datacount is 1 to 12 and progbufsize 0 to 16. A command of
//                  any cmdtype and control ends with busy 0 and cmderr 2 (not
//                  supported). cmderr is write-1-to-clear, a command written
//                  while cmderr is not 0 leaves it at 2, and command reads 0.
//   abstractauto   A read returns no bit that the write cleared, and 0 in
//                  bits 15:12. An access of a data or progbuf word whose bit
//                  reads 1 runs the command again, which ends with cmderr 2;
//                  with the bit 0, cmderr stays 0.
//   sbaddress1     Holds the address bits above 31 that sbasize gives, and
//                  reads 0 on a bridge whose address has 32 bits.
//   sbdata1        Reads back the word written on a bridge with 64-bit data.
//
// None of these accesses reaches the bus; each bridge's pass ends with a
// judged bus write and read on the bridge. Every sbcs write of the sweep has
// bits 28:23 at 0, and the sweep does not access sbdata1 on a bridge with
// 32-bit data.
//
// +DTP_J2A_DM_SWEEP_CASE selects one reproducer in place of the sweep. Each
// writes 1s to one field that the specification fixes at 0, then reads it:
//
//   sbcs_zero_field  sbcs bits 28:23, on every bridge.
//   sbdata1_absent   sbdata1, on each bridge with 32-bit data.
//
// The field must read 0, and each bridge's pass ends with a judged bus write
// and read. The cocotb twin is seq_lib/dtp_jtag2axi_dm_csr_sweep_test_seq.py.

class dtp_jtag2axi_dm_csr_sweep_test_seq extends dtp_jtag2axi_base_test_seq;
  `uvm_object_utils(dtp_jtag2axi_dm_csr_sweep_test_seq)

  // Debug specification 0.13: the data and progbuf words a Debug Module can
  // have, and the valid datacount and progbufsize values.
  localparam int unsigned DataWordsMax = 12;
  localparam int unsigned ProgbufWordsMax = 16;
  localparam int unsigned DatacountMin = 1;
  localparam bit [2:0] CmderrNotSupported = 3'd2;
  localparam bit [2:0] CmderrClearAll = 3'h7;
  // cmdtype 0 access register, 1 quick access, 2 access memory.
  localparam int unsigned DefinedCmdtypes = 3;
  // abstractauto: autoexecdata in bits 11:0, autoexecprogbuf in bits 31:16,
  // and bits 15:12 read 0.
  localparam int unsigned AutoexecprogbufLsb = 16;
  localparam bit [31:0] AbstractautoZeroField = 32'h0000_F000;
  // dmstatus fields the bridge fixes: version 2 in bits 3:0, authbusy 0 in
  // bit 6, authenticated 1 in bit 7, the halted, running, unavailable and
  // nonexistent pairs in bits 15:8 with only the unavailable pair at 1, and
  // bits 21:20 and 31:23 at 0.
  localparam bit [31:0] DmstatusFixedMask = 32'hFFB0_FFCF;
  localparam bit [31:0] DmstatusFixed = 32'h0000_3082;
  // sbcs bits 28:23 read 0.
  localparam bit [31:0] SbcsZeroField = 32'h1F80_0000;
  // hartinfo datasize in bits 15:12, at most DataWordsMax.
  localparam int unsigned HartinfoDatasizeLsb = 12;
  localparam string RegistersCase = "registers";
  localparam string SbcsZeroFieldCase = "sbcs_zero_field";
  localparam string Sbdata1AbsentCase = "sbdata1_absent";
  localparam bit [31:0] SbcsReset = 32'h0004_0000;
  // Reads of abstractcs that wait for busy 0 after a command write.
  localparam int unsigned AbstractcsPolls = 8;
  // Pass k walks bit positions k, k + WalkPasses, ... of each data and
  // progbuf word, so WalkPasses passes walk every bit.
  localparam int unsigned WalkPasses = 16;
  localparam int unsigned WalkPositions = 32 / WalkPasses;

  protected string       m_ledger;
  protected int unsigned m_data_count;
  protected int unsigned m_progbuf_count;

  function new(string name = "dtp_jtag2axi_dm_csr_sweep_test_seq");
    super.new(name);
  endfunction

  virtual function string bus_ledger_target();
    return m_ledger;
  endfunction

  // The bridges a reproducer visits: every bridge for sbcs bits 28:23, and
  // each bridge with 32-bit data for sbdata1.
  static function void zero_field_targets(input string sweep_case, output string names[$]);
    string all_names[3] = '{"smc_otp", "sep_otp", "smc_axi"};
    names.delete();
    foreach (all_names[i]) begin
      dtp_j2a_target_t t = dtp_j2a_target_by_name(all_names[i]);
      if (sweep_case == SbcsZeroFieldCase || t.data_width <= 32) names.push_back(all_names[i]);
    end
  endfunction

  task body();
    string names[$] = '{"smc_otp", "sep_otp", "smc_axi"};
    string sweep_case = test_cfg.j2a_dm_sweep_case;
    seed_scenario_rng();
    if (sweep_case == RegistersCase)
      `uvm_info(get_type_name(), "=== Debug Module register sweep on every bridge ===", UVM_LOW)
    else
      `uvm_info(get_type_name(), {"=== Debug Module field fixed at 0: ", sweep_case, " ==="},
                UVM_LOW)
    enable_all_debug();
    tap_reset();
    step(1'b0);
    if (sweep_case == RegistersCase) begin
      names.shuffle();
      foreach (names[n]) sweep_bridge(dtp_j2a_target_by_name(names[n]));
      return;
    end
    zero_field_targets(sweep_case, names);
    names.shuffle();
    zero_field_pass(sweep_case, names);
  endtask

  // The register sweep of one bridge, then a judged bus write and read on it.
  task sweep_bridge(dtp_j2a_target_t t);
    bit [63:0] rdata;
    bit [63:0] wdata;
    m_ledger = t.name;
    open_bus_ledger();
    activate_dm(t);
    abstract_counts_case(t);
    abstract_words_case(t);
    read_only_case(t);
    status_case(t);
    command_case(t);
    autoexec_case(t);
    cmderr_words_case(t);
    sba_high_words_case(t);
    expect_no_bus_request(t, {t.name, ".registers"});
    write_neighbour_then_read(t, random_target_addr(t), {t.name, ".access"}, rdata, wdata);
    check_responder_activity(t, 1, {t.name, ".dm_csr_sweep"});
    close_bus_ledger();
    m_ledger = "";
    `uvm_info(get_type_name(),
              $sformatf("Summary: %s register sweep complete datacount=%0d progbufsize=%0d",
                        t.name, m_data_count, m_progbuf_count), UVM_LOW)
  endtask

  // `check_id` on one Debug Module value. +DTP_J2A_DM_RW_NEGATIVE,
  // +DTP_J2A_DM_CMD_NEGATIVE and +DTP_J2A_DM_RO_NEGATIVE each flip the
  // expected bit 0 of their check, so the run must fail.
  function void check_dm_value(string check_id, dtp_j2a_target_t t, bit [31:0] observed,
                               bit [31:0] expected, string context_s);
    ocah_axi_checker ev = evidence(t);
    if (negative_knob_set(check_id)) expected ^= 32'h1;
    void'(ev.expect_equal(
        check_id,
        64'(observed),
        64'(expected),
        $sformatf(
            "%s target=%s observed=0x%08h expected=0x%08h", context_s, t.name, observed, expected)
    ));
  endfunction

  // Whether the negative knob of `check_id` is set.
  function bit negative_knob_set(string check_id);
    if (test_cfg == null) return 1'b0;
    case (check_id)
      DtpJ2aDmRwCheckId:  return test_cfg.j2a_dm_rw_negative;
      DtpJ2aDmCmdCheckId: return test_cfg.j2a_dm_cmd_negative;
      DtpJ2aDmRoCheckId:  return test_cfg.j2a_dm_ro_negative;
      default:            `uvm_fatal(get_type_name(), {"no negative knob for ", check_id})
    endcase
    return 1'b0;
  endfunction

  // --- DMI access by address -------------------------------------------------

  // Write each of `words` to the Debug Module address at the same index.
  task write_words(dtp_j2a_target_t t, bit [6:0] addresses[$], bit [31:0] words[$],
                   string context_s);
    bit [31:0] unused;
    foreach (addresses[i]) begin
      string word_ctx = $sformatf("%s.0x%02h", context_s, addresses[i]);
      dmi_scan(t, addresses[i], words[i], DTP_DMI_OP_WRITE, word_ctx, unused);
    end
  endtask

  // Read each of `addresses` in order: each read scan captures the word of
  // the read before it, and a NOP scan captures the last.
  task read_words(input dtp_j2a_target_t t, input bit [6:0] addresses[$], input string context_s,
                  output bit [31:0] observed[$]);
    bit [31:0] captured;
    observed = {};
    foreach (addresses[i]) begin
      string word_ctx = $sformatf("%s.0x%02h", context_s, addresses[i]);
      dmi_scan(t, addresses[i], '0, DTP_DMI_OP_READ, word_ctx, captured);
      if (i > 0) observed.push_back(captured);
    end
    dmi_scan(t, '0, '0, DTP_DMI_OP_NOP, {context_s, ".fetch"}, captured);
    observed.push_back(captured);
  endtask

  // The data and progbuf words the Debug Module reports, data first.
  function void abstract_word_addresses(output bit [6:0] addresses[$]);
    addresses = {};
    for (int unsigned i = 0; i < m_data_count; i++) addresses.push_back(DTP_DM_DATA0 + 7'(i));
    for (int unsigned i = 0; i < m_progbuf_count; i++) addresses.push_back(DTP_DM_PROGBUF0 + 7'(i));
  endfunction

  // The abstractauto bit of the data or progbuf word at `address`.
  function bit [31:0] autoexec_bit(bit [6:0] address);
    if (address >= DTP_DM_PROGBUF0)
      return 32'h1 << (AutoexecprogbufLsb + address - DTP_DM_PROGBUF0);
    return 32'h1 << (address - DTP_DM_DATA0);
  endfunction

  // --- abstractcs --------------------------------------------------------------

  // abstractcs gives a datacount and a progbufsize in their valid ranges,
  // with busy 0 and cmderr 0.
  task abstract_counts_case(dtp_j2a_target_t t);
    string                  ctx = {t.name, ".abstractcs"};
    bit              [31:0] observed;
    dtp_abstractcs_t        fields;
    bit                     in_range;
    dmi_read(t, DTP_DM_ABSTRACTCS, ctx, observed);
    fields = dtp_abstractcs_t'(observed);
    m_data_count = fields.datacount;
    m_progbuf_count = fields.progbufsize;
    in_range = (m_data_count >= DatacountMin) && (m_data_count <= DataWordsMax) &&
        (m_progbuf_count <= ProgbufWordsMax);
    check_dm_value(DtpJ2aDmCmdCheckId, t, 32'(in_range), 32'h1, {ctx, ".counts"});
    expect_abstractcs(t, '0, ctx);
    `uvm_info(get_type_name(), $sformatf("%s: datacount=%0d progbufsize=%0d", t.name, m_data_count,
                                         m_progbuf_count), UVM_LOW)
  endtask

  // abstractcs with no command in progress and `cmderr`.
  function bit [31:0] expected_abstractcs(bit [2:0] cmderr);
    dtp_abstractcs_t fields = '0;
    fields.progbufsize = 5'(m_progbuf_count);
    fields.cmderr      = cmderr;
    fields.datacount   = 4'(m_data_count);
    return 32'(fields);
  endfunction

  // Read abstractcs until busy is 0, at most AbstractcsPolls times, and judge
  // it against `cmderr`.
  task expect_abstractcs(dtp_j2a_target_t t, bit [2:0] cmderr, string context_s);
    string     check_ctx = {context_s, ".abstractcs"};
    bit [31:0] observed;
    dmi_read(t, DTP_DM_ABSTRACTCS, context_s, observed);
    for (int unsigned poll = 1; poll < AbstractcsPolls; poll++) begin
      dtp_abstractcs_t fields = dtp_abstractcs_t'(observed);
      if (!fields.busy) break;
      dmi_read(t, DTP_DM_ABSTRACTCS, context_s, observed);
    end
    check_dm_value(DtpJ2aDmCmdCheckId, t, observed, expected_abstractcs(cmderr), check_ctx);
  endtask

  // Write `clear` to cmderr, with seeded bits in every other field, none of
  // which a write changes.
  task write_abstractcs(dtp_j2a_target_t t, bit [2:0] clear, string context_s);
    dtp_abstractcs_t value = dtp_abstractcs_t'($urandom());
    value.cmderr = clear;
    dmi_write(t, DTP_DM_ABSTRACTCS, 32'(value), {context_s, ".abstractcs"});
  endtask

  // Clear cmderr with a write of 1s and judge abstractcs.
  task clear_cmderr(dtp_j2a_target_t t, string context_s);
    write_abstractcs(t, CmderrClearAll, {context_s, ".clear"});
    expect_abstractcs(t, '0, {context_s, ".clear"});
  endtask

  // --- data and progbuf ----------------------------------------------------------

  // The words of word pass `pass_index` for `count` registers: walking one
  // and walking zero at this scenario pass's bit positions, then seeded
  // random words. At walking position p, register i gets bit (p + i) % 32.
  function void pass_words(input int unsigned pass_index, input int unsigned count,
                           output bit [31:0] words[$]);
    int unsigned position = loop_index % WalkPasses + (pass_index % WalkPositions) * WalkPasses;
    words = {};
    for (int unsigned i = 0; i < count; i++) begin
      bit [31:0] walking = 32'h1 << ((position + i) % 32);
      if (pass_index < WalkPositions) words.push_back(walking);
      else if (pass_index < 2 * WalkPositions) words.push_back(~walking);
      else words.push_back($urandom());
    end
  endfunction

  // Each data and progbuf word the Debug Module reports reads back every word
  // written to it.
  task abstract_words_case(dtp_j2a_target_t t);
    string                  ctx = {t.name, ".words"};
    int unsigned            passes = 2 * WalkPositions + random_count;
    bit               [6:0] addresses[$];
    bit              [31:0] words[$];
    bit              [31:0] observed[$];
    abstract_word_addresses(addresses);
    for (int unsigned pass_index = 0; pass_index < passes; pass_index++) begin
      log_iteration(pass_index + 1, passes, {t.name, " data and progbuf words"});
      pass_words(pass_index, addresses.size(), words);
      write_words(t, addresses, words, ctx);
      read_words(t, addresses, ctx, observed);
      foreach (addresses[i]) begin
        string word_ctx = $sformatf("%s.0x%02h", ctx, addresses[i]);
        check_dm_value(DtpJ2aDmRwCheckId, t, observed[i], words[i], word_ctx);
      end
    end
  endtask

  // The data and progbuf words above the reported counts, haltsum0 to
  // haltsum3, and nextdm read 0 after a write of a seeded word.
  task read_only_case(dtp_j2a_target_t t);
    string                  ctx = {t.name, ".read_only"};
    bit               [6:0] addresses[$];
    bit              [31:0] words[$];
    bit              [31:0] observed[$];
    for (int unsigned i = m_data_count; i < DataWordsMax; i++)
      addresses.push_back(DTP_DM_DATA0 + 7'(i));
    for (int unsigned i = m_progbuf_count; i < ProgbufWordsMax; i++)
      addresses.push_back(DTP_DM_PROGBUF0 + 7'(i));
    addresses.push_back(DTP_DM_HALTSUM0);
    addresses.push_back(DTP_DM_HALTSUM1);
    addresses.push_back(DTP_DM_HALTSUM2);
    addresses.push_back(DTP_DM_HALTSUM3);
    addresses.push_back(DTP_DM_NEXTDM);
    foreach (addresses[i]) words.push_back($urandom() | 32'h1);
    write_words(t, addresses, words, ctx);
    read_words(t, addresses, ctx, observed);
    foreach (addresses[i]) begin
      string word_ctx = $sformatf("%s.0x%02h", ctx, addresses[i]);
      check_dm_value(DtpJ2aDmRoCheckId, t, observed[i], '0, word_ctx);
    end
  endtask

  // dmstatus reads the fields the bridge fixes, hartinfo a datasize of 12 or
  // less, and a write of a seeded word changes neither dmstatus nor hartinfo.
  task status_case(dtp_j2a_target_t t);
    string                  ctx = {t.name, ".status"};
    string                  fixed_ctx = {ctx, ".dmstatus_fixed"};
    string                  datasize_ctx;
    bit               [6:0] addresses[$] = '{DTP_DM_DMSTATUS, DTP_DM_HARTINFO};
    bit              [31:0] words[$];
    bit              [31:0] reads_before[$];
    bit              [31:0] reads_after[$];
    bit              [31:0] dmstatus_fixed;
    bit               [3:0] datasize;
    read_words(t, addresses, ctx, reads_before);
    dmstatus_fixed = reads_before[0] & DmstatusFixedMask;
    check_dm_value(DtpJ2aDmRoCheckId, t, dmstatus_fixed, DmstatusFixed, fixed_ctx);
    datasize = reads_before[1][HartinfoDatasizeLsb+:4];
    datasize_ctx = $sformatf("%s.hartinfo_datasize datasize=%0d max=%0d", ctx, datasize,
                             DataWordsMax);
    check_dm_value(DtpJ2aDmRoCheckId, t, 32'(datasize <= DataWordsMax), 32'h1, datasize_ctx);
    foreach (addresses[i]) words.push_back($urandom());
    write_words(t, addresses, words, ctx);
    read_words(t, addresses, ctx, reads_after);
    foreach (addresses[i]) begin
      string word_ctx = $sformatf("%s.0x%02h", ctx, addresses[i]);
      check_dm_value(DtpJ2aDmRoCheckId, t, reads_after[i], reads_before[i], word_ctx);
    end
  endtask

  // --- command and autoexec ------------------------------------------------------

  // Each defined cmdtype, then seeded reserved ones, all with seeded control,
  // and the all-zero and all-one commands.
  function void seeded_commands(output bit [31:0] commands[$]);
    commands = {};
    for (int unsigned cmdtype = 0; cmdtype < DefinedCmdtypes; cmdtype++)
    commands.push_back({8'(cmdtype), 24'($urandom())});
    for (int unsigned i = 0; i < random_count; i++)
    commands.push_back({8'($urandom_range(8'hFF, DefinedCmdtypes)), 24'($urandom())});
    commands.push_back('0);
    commands.push_back('1);
  endfunction

  // Each command ends with cmderr 2. A command written while cmderr is 2
  // leaves it there; command reads 0. A write of 1s to some cmderr bits
  // clears those bits.
  task command_case(dtp_j2a_target_t t);
    bit [31:0] commands[$];
    bit [31:0] observed;
    seeded_commands(commands);
    foreach (commands[n]) begin
      string           ctx = $sformatf("%s.command%0d", t.name, n);
      bit        [2:0] clear = 3'($urandom());
      log_iteration(n + 1, commands.size(), $sformatf("%s command=0x%08h", t.name, commands[n]));
      dmi_write(t, DTP_DM_COMMAND, commands[n], {ctx, ".command"});
      expect_abstractcs(t, CmderrNotSupported, ctx);
      dmi_write(t, DTP_DM_COMMAND, $urandom(), {ctx, ".ignored"});
      expect_abstractcs(t, CmderrNotSupported, {ctx, ".ignored"});
      dmi_read(t, DTP_DM_COMMAND, {ctx, ".command"}, observed);
      check_dm_value(DtpJ2aDmRoCheckId, t, observed, '0, {ctx, ".command"});
      write_abstractcs(t, clear, {ctx, ".partial"});
      expect_abstractcs(t, CmderrNotSupported & ~clear, {ctx, ".partial"});
      clear_cmderr(t, ctx);
    end
  endtask

  // Write abstractauto; `observed` is its read, which holds no bit that the
  // write cleared and no bit of 15:12.
  task write_abstractauto(input dtp_j2a_target_t t, input bit [31:0] written,
                          input string context_s, output bit [31:0] observed);
    bit    [31:0] cleared = ~written | AbstractautoZeroField;
    string        check_ctx = $sformatf("%s.abstractauto written=0x%08h", context_s, written);
    dmi_write(t, DTP_DM_ABSTRACTAUTO, written, context_s);
    dmi_read(t, DTP_DM_ABSTRACTAUTO, context_s, observed);
    check_dm_value(DtpJ2aDmRwCheckId, t, observed & cleared, '0, check_ctx);
  endtask

  // An access of a word whose abstractauto bit reads 1 runs the command
  // again, which ends with cmderr 2; an access of a word whose bit reads 0
  // runs nothing.
  task autoexec_case(dtp_j2a_target_t t);
    string                  ctx = {t.name, ".autoexec"};
    bit              [31:0] patterns[2];
    bit              [31:0] enabled;
    bit               [6:0] addresses[$];
    patterns[0] = '1;
    patterns[1] = $urandom();
    dmi_write(t, DTP_DM_COMMAND, $urandom(), {ctx, ".command"});
    expect_abstractcs(t, CmderrNotSupported, ctx);
    clear_cmderr(t, ctx);
    abstract_word_addresses(addresses);
    foreach (patterns[p]) begin
      log_iteration(p + 1, 2, $sformatf("%s abstractauto=0x%08h", t.name, patterns[p]));
      write_abstractauto(t, patterns[p], ctx, enabled);
      addresses.shuffle();
      foreach (addresses[i]) begin
        string access_ctx = $sformatf("%s.0x%02h", ctx, addresses[i]);
        access_word(t, addresses[i], access_ctx);
        if (enabled & autoexec_bit(addresses[i])) begin
          expect_abstractcs(t, CmderrNotSupported, access_ctx);
          clear_cmderr(t, access_ctx);
        end else begin
          expect_abstractcs(t, '0, access_ctx);
        end
      end
    end
    write_abstractauto(t, '0, {ctx, ".off"}, enabled);
  endtask

  // With cmderr 2 and every abstractauto bit set, each data and progbuf word
  // reads back a seeded word written to it, and cmderr stays 2.
  task cmderr_words_case(dtp_j2a_target_t t);
    string                  ctx = {t.name, ".cmderr_words"};
    bit               [6:0] addresses[$];
    bit              [31:0] words[$];
    bit              [31:0] observed[$];
    bit              [31:0] enabled;
    write_abstractauto(t, '1, ctx, enabled);
    dmi_write(t, DTP_DM_COMMAND, $urandom(), {ctx, ".command"});
    expect_abstractcs(t, CmderrNotSupported, ctx);
    abstract_word_addresses(addresses);
    foreach (addresses[i]) words.push_back($urandom());
    write_words(t, addresses, words, ctx);
    read_words(t, addresses, ctx, observed);
    foreach (addresses[i]) begin
      string word_ctx = $sformatf("%s.0x%02h", ctx, addresses[i]);
      check_dm_value(DtpJ2aDmRwCheckId, t, observed[i], words[i], word_ctx);
    end
    expect_abstractcs(t, CmderrNotSupported, {ctx, ".after"});
    clear_cmderr(t, ctx);
    write_abstractauto(t, '0, {ctx, ".off"}, enabled);
  endtask

  // A seeded read or write of the word at `address`.
  task access_word(dtp_j2a_target_t t, bit [6:0] address, string context_s);
    bit [31:0] unused;
    if ($urandom_range(1)) begin
      dmi_scan(t, address, '0, DTP_DMI_OP_READ, {context_s, ".read"}, unused);
      return;
    end
    dmi_scan(t, address, $urandom(), DTP_DMI_OP_WRITE, {context_s, ".write"}, unused);
  endtask

  // --- System Bus Access registers -------------------------------------------------

  // sbaddress1 holds the address bits that sbasize gives above 31, and on a
  // bridge with 64-bit data sbdata1 holds data bits 63:32; neither write
  // starts an access.
  task sba_high_words_case(dtp_j2a_target_t t);
    string                  ctx = {t.name, ".high_words"};
    int unsigned            address_bits = (t.addr_width > 32) ? t.addr_width - 32 : 0;
    string                  address_check = DtpJ2aDmRoCheckId;
    bit              [31:0] words[2];
    bit              [31:0] observed;
    bit              [31:0] expected;
    if (address_bits > 0) address_check = DtpJ2aDmRwCheckId;
    words[0] = '1;
    words[1] = $urandom();
    foreach (words[i]) begin
      dmi_write(t, DTP_DM_SBADDRESS1, words[i], {ctx, ".sbaddress1"});
      dmi_read(t, DTP_DM_SBADDRESS1, {ctx, ".sbaddress1"}, observed);
      expected = words[i] & 32'(bit_mask(address_bits));
      check_dm_value(address_check, t, observed, expected, {ctx, ".sbaddress1"});
      if (t.data_width <= 32) continue;
      dmi_write(t, DTP_DM_SBDATA1, words[i], {ctx, ".sbdata1"});
      dmi_read(t, DTP_DM_SBDATA1, {ctx, ".sbdata1"}, observed);
      check_dm_value(DtpJ2aDmRwCheckId, t, observed, words[i], {ctx, ".sbdata1"});
    end
  endtask

  // --- fields fixed at 0 ---------------------------------------------------------

  // CHK-J2A-DM-RO on the field of `sweep_case` on each bridge of `names`: 1s
  // written to it read 0. The field is judged after the bridge's judged bus
  // write and read.
  task zero_field_pass(string sweep_case, string names[$]);
    bit [63:0] rdata;
    bit [63:0] wdata;
    foreach (names[n]) begin
      dtp_j2a_target_t        t = dtp_j2a_target_by_name(names[n]);
      string                  ctx = {t.name, ".zero_fields"};
      string                  field;
      bit              [31:0] observed;
      log_iteration(n + 1, names.size(), {t.name, " ", sweep_case});
      m_ledger = t.name;
      open_bus_ledger();
      activate_dm(t);
      if (sweep_case == SbcsZeroFieldCase) begin
        field = "sbcs_28_23";
        sbcs_zero_field(t, observed);
      end else begin
        field = "sbdata1";
        sbdata1_absent(t, observed);
      end
      expect_no_bus_request(t, ctx);
      write_neighbour_then_read(t, random_target_addr(t), {t.name, ".access"}, rdata, wdata);
      check_responder_activity(t, 1, ctx);
      close_bus_ledger();
      m_ledger = "";
      check_dm_value(DtpJ2aDmRoCheckId, t, observed, '0, {ctx, ".", field});
    end
  endtask

  // Write 1s to sbcs bits 28:23 with seeded writable fields and restore sbcs;
  // `observed` is bits 28:23 of the read.
  task sbcs_zero_field(input dtp_j2a_target_t t, output bit [31:0] observed);
    string     ctx = {t.name, ".zero_fields"};
    dtp_sbcs_t written = dtp_sbcs_t'(SbcsZeroField);
    written.sbreadonaddr    = 1'($urandom());
    written.sbaccess        = 3'($urandom());
    written.sbautoincrement = 1'($urandom());
    written.sbreadondata    = 1'($urandom());
    dmi_write(t, DTP_DM_SBCS, 32'(written), {ctx, ".sbcs"});
    dmi_read(t, DTP_DM_SBCS, {ctx, ".sbcs"}, observed);
    dmi_write(t, DTP_DM_SBCS, SbcsReset, {ctx, ".sbcs_restore"});
    observed &= SbcsZeroField;
  endtask

  // Write 1s to sbdata1; `observed` is its read.
  task sbdata1_absent(input dtp_j2a_target_t t, output bit [31:0] observed);
    string ctx = {t.name, ".zero_fields.sbdata1"};
    dmi_write(t, DTP_DM_SBDATA1, '1, ctx);
    dmi_read(t, DTP_DM_SBDATA1, ctx, observed);
  endtask

endclass : dtp_jtag2axi_dm_csr_sweep_test_seq
