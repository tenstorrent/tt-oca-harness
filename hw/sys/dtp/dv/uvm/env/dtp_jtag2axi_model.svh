// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// JTAG2AXI bridge model: the JTAG-visible state of the three tdr2axi bridges.
//
// Each bridge is a DTMCS TDR and a DMI TDR in front of a RISC-V Debug Module
// whose System Bus Access drives the bridge port
// (hw/ip/jtag/jtag_ptap/doc/architecture.adoc, "PTAP JTAG2AXI Support"). The
// model rebuilds every bridge from the decoded DR scans on the primary TAP, or
// from the DMI TDR ports in the build without the TAP, and from the
// transactions the passive monitors observe on its port:
//
//   DMI update   Without a sticky error, an update loads the scanned address
//                and data; op 1 reads and op 2 writes that Debug Module
//                register. Op 3 clears the sticky error; while the error is
//                set the bridge ignores every other update.
//   DMI capture  {address, data, status}: the last loaded address, the last
//                loaded data or the read response, and the sticky status. A
//                busy response from the Debug Module sets the status to BUSY
//                and, for a read, the data to 0xB051B051.
//   operation    A read or write is in progress from its Update-DR until the
//                Debug Module's response returns. A DMI capture during a read
//                sets the status to BUSY and returns the operation's own
//                address and data; an update during either sets the status to
//                BUSY, or to 0 for op 3, and loads nothing.
//   DTMCS        Capture: version 1, abits 7, idle 7, and the DMI sticky
//                status in dmistat. An update with dmireset gives the DMI an
//                op-3 update carrying its own address and data.
//   dmcontrol    While dmactive is 0 the Debug Module holds sbcs at its reset
//                value (sbaccess 2, sbversion and sbasize 0) and sbaddress and
//                sbdata at 0, and no System Bus Access starts.
//   hartinfo     Bits 31:24 and 19:17 read 0. The other fields are
//                implementation-specific and carry no contract.
//   sbcs         A write sets sbreadonaddr, sbaccess, sbautoincrement and
//                sbreadondata and clears sbbusyerror and sberror where it
//                writes 1. sbversion, sbasize and the sbaccess* bits publish
//                the bridge's geometry. A write while a bus access is
//                outstanding is a busy response that sets sbbusyerror and
//                writes nothing.
//   sbaddress    An sbaddress0 write with sbreadonaddr starts a read. The
//                address holds sbasize bits; the bits above it read 0.
//   sbdata       An sbdata0 write starts a write; an sbdata0 read returns the
//                data and, with sbreadondata, then starts a read. An sbaddress
//                or sbdata access while a bus access is outstanding or
//                sbbusyerror is set is a busy response that sets sbbusyerror
//                and leaves the register unchanged.
//   bus access   Starts only while sberror is 0. An sbaccess above the beat
//                width sets sberror 4 and an address not aligned to it sets 3,
//                without a transaction. Otherwise one beat of 2**sbaccess
//                bytes on the lanes the address selects; SLVERR or DECERR set
//                sberror 2. A completed read loads sbdata with the beat
//                shifted down to the address; a completed write loads it with
//                the read-data lanes, which carry no contract.
//                sbautoincrement advances the address by the size after every
//                completion without an error response. With the bridge's
//                lifecycle disable asserted the access completes as DECERR
//                without reaching the port, and a read returns 0xBADCAB1E per
//                word. An access launched while the bridge's bit of
//                dtp_tb_if.j2a_dis_race is set, whose disable changes after
//                its update, takes either path: the port's, when the port
//                reports a transaction within the settle bound of the update,
//                and the disabled path's otherwise; no scan of that bridge
//                falls within those cycles.
//
// The bridge reset, j2a_rst_n of dtp_tb_if, returns every bridge to its
// reset state and drops the accesses in flight, whose ports reset with it; a
// TAP reset leaves the bridges unchanged. Outside test mode the TCK side of
// every bridge stays in reset for DtpJ2aResetSyncTck TCK edges after the
// release, and in test mode it follows the reset. A capture on a TCK edge in
// reset returns 0, and an update or a dmireset on one does nothing. Captures
// and updates come from the TCK steps, so a DR scan of any length counts: its update loads the captured value shifted by the
// bits the scan shifted, and only those bits of its capture are compared. In
// the build without the TAP, an external JTAG block clocks the bridges
// through their DMI TDR ports instead, and the primary TAP clocks none: each
// rising edge of the external TCK is a TCK cycle, a capture strobe on it a
// capture compared on every bit, and an update strobe an update of the whole
// value. At most one port captures on one edge. A
// DMI operation is applied on the TCK cycle that leaves its Update-DR, and a
// bus completion at the first update at least one TCK cycle after the port
// handshake. A read or write update takes a settle bound: DtpDmiSettleTck TCK
// cycles, times dtp_dmi_clock_scale of tck_period_ns and clk_period_ns of
// dtp_tb_if on its update cycle. A capture or update within DtpDmiBusyTck TCK
// cycles of the last read or write update finds that operation in progress,
// and one the settle bound or more after it finds it complete. Between the
// two the clock ratio decides, and the model keeps both outcomes: a capture
// there expects either, and the bits its scan shifts out must show which the
// bridge took. An update there is op 0, op 3 or a dmireset, and leaves both
// outcomes open until the bridge's next capture, which comes the settle bound
// or more after the operation's update and must show which. The system clock
// stops while clk_stop of dtp_tb_if is set. An operation whose update finds
// it stopped stays in progress until a TCK cycle finds it running, and every
// TCK cycle that finds it stopped moves the operation's completion to the
// settle bound after that cycle. No bus access is outstanding while it is
// stopped. While a bus access is outstanding only sbcs is read, unless the
// bridge's response hold for that access is set, which keeps the access
// outstanding until the hold releases. Such an sbcs read returns sbbusy 1
// with sberror unchanged; when the port completes the access within the
// settle bound of the read's Update-DR, the Debug Module may have answered
// after the completion,
// so the capture may instead return sbbusy 0 with the sberror of that
// response, and no scan of the bridge falls between the busy and settle
// bounds of that read. A scan outside that scope is a UVM error and carries no
// prediction. dtp_jtag2axi_tracker applies the scan, event and port streams
// to one model for each JTAG2AXI reference model. The cocotb twin is
// env/dtp_jtag2axi_model.py.

class dtp_jtag2axi_model;

  typedef struct {
    bit          is_read;
    int unsigned size;
    int unsigned offset;
  } access_t;

  // A bridge's response holds: `b` keeps write responses from it, `r` read
  // responses.
  typedef struct {
    bit b;
    bit r;
  } holds_t;

  typedef struct {
    bit [31:0] data;
    bit [31:0] data_mask;
    bit        busy;
    // An sbcs read with an access outstanding that no response hold keeps.
    bit        racing;
  } dm_response_t;

  // The DMI register fields a capture shows.
  typedef struct packed {
    bit [6:0]  address;
    bit [31:0] data;
    bit [31:0] data_mask;
    bit [1:0]  error;
  } dmi_fields_t;

  // Where the read or write of the last update stands at a capture or update;
  // OP_EITHER between the busy and settle bounds.
  typedef enum {
    OP_IDLE,
    OP_IN_PROGRESS,
    OP_EITHER,
    OP_UNKNOWN
  } op_state_e;

  typedef struct {
    // DMI TDR bridge.
    bit [6:0]     address;
    bit [31:0]    data;
    bit [31:0]    data_mask;
    // The other data a raced sbcs read may have returned.
    bit           data_alt_valid;
    bit [31:0]    data_alt;
    bit [1:0]     error;
    int unsigned  last_op_tck;
    bit           op_read;
    // The settle bound of the read or write in progress, the TCK cycle from
    // which it is complete, and whether a TCK cycle since its update found
    // the system clock running.
    int unsigned  settle_tck;
    int unsigned  settle_by;
    bit           clk_ran;
    // The Debug Module's response to the read or write in progress, applied
    // when it returns.
    bit           pending_valid;
    dm_response_t pending;
    // The DMI fields if the operation completed before an update between the
    // busy and settle bounds; the bridge's own fields hold the other outcome.
    bit           done_valid;
    dmi_fields_t  done;
    // A capture that may show either outcome: its value with the operation in
    // progress and complete, and the fields of the complete outcome.
    bit           split_valid;
    bit [63:0]    split_in_progress;
    bit [63:0]    split_complete;
    dmi_fields_t  split_done;
    // Debug Module. `ctrl` holds the sbcs fields a write or an access sets.
    bit          dmactive;
    bit          ndmreset;
    dtp_sbcs_t   ctrl;
    bit [63:0]   sbaddr;
    bit [63:0]   sbdata;
    bit [63:0]   sbdata_mask;
    bit          inflight_valid;
    access_t     inflight;
  } bridge_t;

  localparam bit [31:0] DataBusy = 32'hB051_B051;
  localparam bit [31:0] ErrSlaveWord = 32'hBADC_AB1E;
  localparam bit [2:0] SberrorBus = 3'd2;
  localparam bit [2:0] SberrorAlign = 3'd3;
  localparam bit [2:0] SberrorSize = 3'd4;
  localparam bit [2:0] SbcsResetSbaccess = 3'd2;
  // Debug specification 0.13.2: hartinfo bits 31:24 and 19:17 read 0.
  localparam bit [31:0] HartinfoZeroFields = 32'hFF0E_0000;

  // Leaves the status at 0 where a capture or update finds an operation in
  // progress, so the captures that follow must disagree with the bridge.
  bit negative;

  protected bridge_t      m_bridge       [string];
  protected ocah_axi_item m_completed_q  [string] [$];
  // The TCK cycle each m_completed_q entry was reported on.
  protected int unsigned  m_completed_tck[string] [$];
  // For an in-flight access that may take either path: the last TCK cycle a
  // port completion of it may be reported on, and its port transaction, held
  // back until the port reports one (null once published).
  protected bit           m_either_valid [string];
  protected int unsigned  m_either_deadline[string];
  protected ocah_axi_item m_either_item  [string];

  function new(bit negative = 1'b0);
    this.negative = negative;
    reset();
  endfunction

  // Bridge reset: every bridge back to its reset state; accesses in flight
  // are dropped.
  function void reset();
    string names[3] = '{"smc_otp", "sep_otp", "smc_axi"};
    foreach (names[i]) begin
      string n = names[i];
      m_bridge[n] = new_bridge();
      m_completed_q[n] = {};
      m_completed_tck[n] = {};
      m_either_valid[n] = 1'b0;
      m_either_deadline[n] = 0;
      m_either_item[n] = null;
    end
  endfunction

  // The value a Capture-DR on TCK cycle `tck` loads, the mask of its known
  // bits, and with `alt_valid` the other value it may load: the value with
  // the operation complete when it may be either, or the value after a raced
  // sbcs read; 0 when the capture is outside the model's scope.
  function bit capture(dtp_j2a_target_t t, dtp_j2a_scan_kind_e kind, int unsigned tck,
                       output bit [63:0] value, output bit [63:0] known, output bit alt_valid,
                       output bit [63:0] alternate);
    string       n = t.name;
    bit          done_valid = m_bridge[n].done_valid;
    dmi_fields_t done = m_bridge[n].done;
    dmi_fields_t now;
    op_state_e   state;
    value     = '0;
    known     = '0;
    alt_valid = 1'b0;
    alternate = '0;
    if (m_bridge[n].split_valid) begin
      m_bridge[n].split_valid = 1'b0;
      scope_error(t, "capture before the last capture showed whether the DMI operation completed");
      return 1'b0;
    end
    m_bridge[n].done_valid = 1'b0;
    state = op_state(t, tck, "capture");
    if (state == OP_UNKNOWN) return 1'b0;
    if (done_valid && state != OP_IDLE) begin
      scope_error(t, $sformatf(
                  "capture %0d TCK after a DMI read or write update, within its %0d-TCK settle bound, after an update that leaves its outcome open",
                  tck - m_bridge[n].last_op_tck,
                  m_bridge[n].settle_tck
                  ));
      return 1'b0;
    end
    if (state == OP_EITHER) begin
      done_valid = 1'b1;
      done       = either(n);
    end
    if (state != OP_IDLE && kind == DTP_J2A_SCAN_DMI && m_bridge[n].op_read && !negative)
      set_busy(n);
    now   = dmi_of(n);
    value = captured_value(now, kind);
    known = captured_known(now, kind);
    if (done_valid && done != now) begin
      alt_valid                     = 1'b1;
      alternate                     = captured_value(done, kind);
      known &= captured_known(done, kind);
      m_bridge[n].split_valid       = 1'b1;
      m_bridge[n].split_in_progress = value;
      m_bridge[n].split_complete    = alternate;
      m_bridge[n].split_done        = done;
      return 1'b1;
    end
    if (kind == DTP_J2A_SCAN_DTMCS || !m_bridge[n].data_alt_valid) return 1'b1;
    alt_valid = 1'b1;
    alternate = dtp_j2a_pack_dmi(m_bridge[n].address, m_bridge[n].data_alt, m_bridge[n].error);
    return 1'b1;
  endfunction

  // The outcome a capture that may show either shows on the bits of `mask`:
  // the bridge takes it, and 1 with `taken` its captured value. 0 after any
  // other capture.
  function bit settle(dtp_j2a_target_t t, bit [63:0] observed, bit [63:0] mask,
                      output bit [63:0] taken);
    string n = t.name;
    taken = '0;
    if (!m_bridge[n].split_valid) return 1'b0;
    m_bridge[n].split_valid = 1'b0;
    if (((m_bridge[n].split_in_progress ^ m_bridge[n].split_complete) & mask) == '0) begin
      scope_error(
          t, $sformatf(
          "capture whose shifted bits 0x%0h cannot show whether the DMI operation completed", mask
          ));
      return 1'b0;
    end
    if ((observed & mask) != (m_bridge[n].split_complete & mask)) begin
      taken = m_bridge[n].split_in_progress;
      return 1'b1;
    end
    load_dmi(n, m_bridge[n].split_done);
    m_bridge[n].pending_valid = 1'b0;
    taken = m_bridge[n].split_complete;
    return 1'b1;
  endfunction

  // Update-DR of a DTMCS or DMI register on TCK cycle `tck`; 1 with
  // `launched` the bus transaction it starts. `value` is the update stage's
  // content and `known` the mask of its bits the model knows. Completions at
  // or before `visible` have reached the Debug Module; `gated` is the
  // bridge's lifecycle disable and `held` its response holds. `settle_tck` is
  // the settle bound of a read or write this update starts, and
  // `clk_running` whether the system clock runs on this cycle. With `race`,
  // an access this update launches may take either path.
  function bit update(dtp_j2a_target_t t, dtp_j2a_scan_kind_e kind, bit [63:0] value,
                      bit [63:0] known, int unsigned tck, time visible, bit gated, holds_t held,
                      int unsigned settle_tck, bit clk_running, output ocah_axi_item launched,
                      input bit race = 1'b0);
    string        n = t.name;
    dtp_dmi_t     dmi;
    bit    [31:0] data_mask;
    op_state_e    state;
    launched = null;
    if (m_bridge[n].split_valid || m_bridge[n].done_valid) begin
      m_bridge[n].split_valid = 1'b0;
      m_bridge[n].done_valid  = 1'b0;
      scope_error(t, "update before a capture showed whether the DMI operation completed");
      return 1'b0;
    end
    if (kind == DTP_J2A_SCAN_DTMCS) begin
      if (!require_known(t, known, 64'(1) << DtpDtmcsDmiresetBit, "dmireset")) return 1'b0;
      if (!value[DtpDtmcsDmiresetBit]) return 1'b0;
      dmi       = '{address: m_bridge[n].address, data: m_bridge[n].data, op: DTP_DMI_OP_CLEAR};
      data_mask = m_bridge[n].data_mask;
    end else begin
      if (!require_known(t, known, 64'h3, "op")) return 1'b0;
      dmi       = dtp_j2a_unpack_dmi(value);
      data_mask = dtp_j2a_unpack_dmi(known).data;
    end
    state = op_state(t, tck, "update");
    if (state == OP_UNKNOWN) return 1'b0;
    if (state == OP_EITHER) begin
      if (!either_update(t, dmi, data_mask, kind == DTP_J2A_SCAN_DTMCS)) return 1'b0;
    end
    if (state != OP_IDLE) begin
      if (dmi.op == DTP_DMI_OP_CLEAR) m_bridge[n].error = DTP_DMI_SUCCESS;
      else if (!negative) set_busy(n);
      return 1'b0;
    end
    apply_completions(t, visible, tck);
    if (m_either_valid[n]) begin
      scope_error(t, $sformatf(
                  "update %0d TCK after an access that may take either path, within its %0d-TCK settle bound",
                  tck - m_bridge[n].last_op_tck,
                  m_bridge[n].settle_tck
                  ));
      return 1'b0;
    end
    if (m_bridge[n].error != DTP_DMI_SUCCESS) begin
      if (dmi.op == DTP_DMI_OP_CLEAR) m_bridge[n].error = DTP_DMI_SUCCESS;
      return 1'b0;
    end
    m_bridge[n].address        = dmi.address;
    m_bridge[n].data           = dmi.data;
    m_bridge[n].data_mask      = data_mask;
    m_bridge[n].data_alt_valid = 1'b0;
    if (dmi.op != DTP_DMI_OP_READ && dmi.op != DTP_DMI_OP_WRITE) return 1'b0;
    if (dmi.op == DTP_DMI_OP_WRITE) begin
      if (!require_known(t, 64'(data_mask), 64'hFFFF_FFFF, "write data")) return 1'b0;
    end
    m_bridge[n].last_op_tck   = tck;
    m_bridge[n].settle_tck    = settle_tck;
    m_bridge[n].settle_by     = tck + settle_tck;
    m_bridge[n].clk_ran       = clk_running;
    m_bridge[n].op_read       = (dmi.op == DTP_DMI_OP_READ);
    m_bridge[n].pending_valid = 1'b1;
    if (m_bridge[n].op_read)
      m_bridge[n].pending = dm_read(t, dmi.address, gated, race, held, launched);
    else m_bridge[n].pending = dm_write(t, dmi.address, dmi.data, gated, race, held, launched);
    return launched != null;
  endfunction

  // A transaction observed on a bridge port on TCK cycle `tck`, applied at a
  // later update; 1 with `predicted` the held-back transaction of an access
  // that may take either path, when this completes it in time.
  function bit complete(string target, ocah_axi_item observed, int unsigned tck,
                        output ocah_axi_item predicted);
    predicted = null;
    m_completed_q[target].push_back(observed);
    m_completed_tck[target].push_back(tck);
    if (m_either_item[target] == null || tck > m_either_deadline[target]) return 1'b0;
    predicted = m_either_item[target];
    m_either_item[target] = null;
    return 1'b1;
  endfunction

  // TCK cycle `tck` finds the system clock `running` or stopped. A stopped
  // cycle completes a read or write that reached its settle bound with the
  // clock running, and moves the completion of every other read or write in
  // progress to its settle bound after `tck`.
  function void clock_step(int unsigned tck, bit running);
    foreach (m_bridge[n]) begin
      if (!running && m_bridge[n].inflight_valid)
        `uvm_error("dtp_jtag2axi_model", {n, ": system clock stopped with a bus access outstanding"
                   })
      if (!m_bridge[n].pending_valid) continue;
      if (running) m_bridge[n].clk_ran = 1'b1;
      else if (m_bridge[n].clk_ran && tck >= m_bridge[n].settle_by) complete_op(n);
      else if (m_bridge[n].settle_by < tck + m_bridge[n].settle_tck)
        m_bridge[n].settle_by = tck + m_bridge[n].settle_tck;
    end
  endfunction

  // ------------------------------------------------------------------
  // Debug Module.
  // ------------------------------------------------------------------

  protected static function dtp_sbcs_t sbcs_reset();
    dtp_sbcs_t s = '0;
    s.sbaccess = SbcsResetSbaccess;
    return s;
  endfunction

  protected static function bridge_t new_bridge();
    bridge_t b;
    b.address        = '0;
    b.data           = '0;
    b.data_mask      = '1;
    b.data_alt_valid = 1'b0;
    b.data_alt       = '0;
    b.error          = DTP_DMI_SUCCESS;
    b.last_op_tck    = 0;
    b.op_read        = 1'b0;
    b.settle_tck     = DtpDmiSettleTck;
    b.settle_by      = 0;
    b.clk_ran        = 1'b1;
    b.pending_valid  = 1'b0;
    b.pending        = '{data: '0, data_mask: '0, busy: 1'b0, racing: 1'b0};
    b.done_valid     = 1'b0;
    b.done           = '0;
    b.split_valid    = 1'b0;
    b.split_in_progress = '0;
    b.split_complete = '0;
    b.split_done     = '0;
    b.dmactive       = 1'b0;
    b.ndmreset       = 1'b0;
    b.ctrl           = sbcs_reset();
    b.sbaddr         = '0;
    b.sbdata         = '0;
    b.sbdata_mask    = '1;
    b.inflight_valid = 1'b0;
    b.inflight       = '{is_read: 1'b0, size: 0, offset: 0};
    return b;
  endfunction

  // The Debug Module's synchronous reset while dmactive is 0.
  protected function void reset_dm(string n);
    m_bridge[n].ndmreset    = 1'b0;
    m_bridge[n].ctrl        = sbcs_reset();
    m_bridge[n].sbaddr      = '0;
    m_bridge[n].sbdata      = '0;
    m_bridge[n].sbdata_mask = '1;
  endfunction

  protected function void scope_error(dtp_j2a_target_t t, string msg);
    `uvm_error("dtp_jtag2axi_model", {t.name, ": ", msg})
  endfunction

  // Where the read or write of the last update stands on TCK cycle `tck`;
  // OP_UNKNOWN with a scope error between the busy and settle bounds of an
  // operation whose response may race a bus access. An operation found
  // complete has its response applied first.
  protected function op_state_e op_state(dtp_j2a_target_t t, int unsigned tck, string what);
    string       n = t.name;
    int unsigned elapsed = tck - m_bridge[n].last_op_tck;
    if (!m_bridge[n].pending_valid) return OP_IDLE;
    if (elapsed <= DtpDmiBusyTck || !m_bridge[n].clk_ran) return OP_IN_PROGRESS;
    if (tck < m_bridge[n].settle_by) begin
      if (!m_bridge[n].pending.racing && !m_either_valid[n]) return OP_EITHER;
      scope_error(t, $sformatf(
                  "%s %0d TCK after a DMI read or write update whose response may race a bus access, between the %0d-TCK busy and %0d-TCK settle bounds",
                  what,
                  elapsed,
                  DtpDmiBusyTck,
                  m_bridge[n].settle_tck
                  ));
      return OP_UNKNOWN;
    end
    complete_op(n);
    return OP_IDLE;
  endfunction

  // Apply the response of the operation in progress.
  protected function void complete_op(string n);
    dm_response_t rsp = m_bridge[n].pending;
    m_bridge[n].pending_valid = 1'b0;
    if (m_bridge[n].op_read) begin
      m_bridge[n].data           = rsp.busy ? DataBusy : rsp.data;
      m_bridge[n].data_mask      = rsp.busy ? '1 : rsp.data_mask;
      m_bridge[n].data_alt_valid = raced_sbcs(n, rsp, m_bridge[n].data_alt);
    end
    if (rsp.busy) set_busy(n);
  endfunction

  // The DMI fields with the operation in progress complete; the bridge is
  // unchanged.
  protected function dmi_fields_t either(string n);
    dmi_fields_t in_progress = dmi_of(n);
    dmi_fields_t done;
    complete_op(n);
    done = dmi_of(n);
    load_dmi(n, in_progress);
    m_bridge[n].pending_valid = 1'b1;
    return done;
  endfunction

  // The complete outcome of an update between the busy and settle bounds,
  // kept for the next capture. A read or write starts an operation only
  // while the sticky status is 0, so it is 0 with a scope error then; with
  // a non-zero status the bridge ignores it. With `own`, a dmireset, the
  // update loads the bridge's own address and data.
  protected function bit either_update(dtp_j2a_target_t t, dtp_dmi_t dmi, bit [31:0] data_mask,
                                       bit own);
    string       n = t.name;
    dmi_fields_t done;
    if ((dmi.op == DTP_DMI_OP_READ || dmi.op == DTP_DMI_OP_WRITE) &&
        m_bridge[n].error == DTP_DMI_SUCCESS) begin
      scope_error(t, $sformatf(
                  "DMI read or write update between the %0d-TCK busy and %0d-TCK settle bounds of the last",
                  DtpDmiBusyTck,
                  m_bridge[n].settle_tck
                  ));
      return 1'b0;
    end
    done = either(n);
    if (done.error != DTP_DMI_SUCCESS || own) begin
      if (dmi.op == DTP_DMI_OP_CLEAR) done.error = DTP_DMI_SUCCESS;
    end else begin
      done.address   = dmi.address;
      done.data      = dmi.data;
      done.data_mask = data_mask;
    end
    m_bridge[n].done_valid = 1'b1;
    m_bridge[n].done       = done;
    return 1'b1;
  endfunction

  protected function dmi_fields_t dmi_of(string n);
    dmi_fields_t f;
    f.address   = m_bridge[n].address;
    f.data      = m_bridge[n].data;
    f.data_mask = m_bridge[n].data_mask;
    f.error     = m_bridge[n].error;
    return f;
  endfunction

  protected function void load_dmi(string n, dmi_fields_t f);
    m_bridge[n].address   = f.address;
    m_bridge[n].data      = f.data;
    m_bridge[n].data_mask = f.data_mask;
    m_bridge[n].error     = f.error;
  endfunction

  protected static function bit [63:0] captured_value(dmi_fields_t f, dtp_j2a_scan_kind_e kind);
    if (kind == DTP_J2A_SCAN_DTMCS)
      return 64'(DtpExpectedDtmcs | (32'(f.error) << DtpDtmcsDmistatLsb));
    return dtp_j2a_pack_dmi(f.address, f.data, f.error);
  endfunction

  protected static function bit [63:0] captured_known(dmi_fields_t f, dtp_j2a_scan_kind_e kind);
    if (kind == DTP_J2A_SCAN_DTMCS) return 64'hFFFF_FFFF;
    return dtp_j2a_pack_dmi('1, f.data_mask, '1);
  endfunction

  // With 1, `sbcs` is what a raced read returns when the Debug Module answers
  // after the completion the port reported within the read's settle bound of
  // its Update-DR; 0 without such a completion.
  protected function bit raced_sbcs(string n, dm_response_t rsp, output bit [31:0] sbcs);
    dtp_sbcs_t raced = dtp_sbcs_t'(rsp.data);
    sbcs = '0;
    if (!rsp.racing || m_completed_q[n].size() == 0) return 1'b0;
    if (m_completed_tck[n][0] > m_bridge[n].last_op_tck + m_bridge[n].settle_tck) return 1'b0;
    raced.sbbusy = 1'b0;
    if (m_completed_q[n][0].worst_resp() inside {OCAH_AXI_RESP_SLVERR, OCAH_AXI_RESP_DECERR})
      raced.sberror = SberrorBus;
    sbcs = 32'(raced);
    return 1'b1;
  endfunction

  protected function void set_busy(string n);
    if (m_bridge[n].error == DTP_DMI_SUCCESS) m_bridge[n].error = DTP_DMI_BUSY;
  endfunction

  protected function bit require_known(dtp_j2a_target_t t, bit [63:0] known, bit [63:0] bits,
                                       string field);
    if ((known & bits) == bits) return 1'b1;
    scope_error(t, {"Update-DR ", field, " comes from captured bits without a contract"});
    return 1'b0;
  endfunction

  // Whether the hold of the outstanding access's direction keeps it
  // outstanding.
  protected function bit keeps(dtp_j2a_target_t t, holds_t held);
    return m_bridge[t.name].inflight_valid && (m_bridge[t.name].inflight.is_read ? held.r : held.b);
  endfunction

  // An outstanding access may complete before a DMI access reaches the Debug
  // Module unless a response hold keeps it outstanding; 0 with a scope error
  // then.
  protected function bit require_held(dtp_j2a_target_t t, holds_t held, string what);
    if (!m_bridge[t.name].inflight_valid || keeps(t, held)) return 1'b1;
    scope_error(t, {what, " while a bus access is outstanding"});
    return 1'b0;
  endfunction

  protected function bit [31:0] sbcs_value(dtp_j2a_target_t t);
    dtp_sbcs_t s = m_bridge[t.name].ctrl;
    if (!m_bridge[t.name].dmactive) return 32'(sbcs_reset());
    s.sbversion  = 3'd1;
    s.sbbusy     = m_bridge[t.name].inflight_valid;
    s.sbasize    = 7'(t.addr_width);
    s.sbaccess64 = (t.data_width >= 64);
    s.sbaccess32 = 1'b1;
    s.sbaccess16 = 1'b1;
    s.sbaccess8  = 1'b1;
    return 32'(s);
  endfunction

  // 1 when an sbaddress or sbdata access does not proceed: while a bus
  // access is outstanding or sbbusyerror is set it is a busy response, which
  // `rsp` returns, and it sets sbbusyerror.
  protected function bit sba_blocked(dtp_j2a_target_t t, bit [6:0] address, holds_t held,
                                     inout dm_response_t rsp);
    string n = t.name;
    if (!require_held(t, held, $sformatf("Debug Module register 0x%02h accessed", address)))
      return 1'b1;
    if (!m_bridge[n].inflight_valid && !m_bridge[n].ctrl.sbbusyerror) return 1'b0;
    m_bridge[n].ctrl.sbbusyerror = 1'b1;
    rsp.busy                     = 1'b1;
    return 1'b1;
  endfunction

  protected function dm_response_t dm_read(dtp_j2a_target_t t, bit [6:0] address, bit gated,
                                           bit race, holds_t held, output ocah_axi_item launched);
    string        n = t.name;
    dm_response_t rsp = '{data: '0, data_mask: '0, busy: 1'b0, racing: 1'b0};
    launched = null;
    case (address)
      DTP_DM_DMCONTROL: begin
        rsp.data      = {30'd0, m_bridge[n].ndmreset, m_bridge[n].dmactive};
        rsp.data_mask = 32'h3;
      end
      DTP_DM_HARTINFO: rsp.data_mask = HartinfoZeroFields;
      DTP_DM_SBCS: begin
        rsp.data      = sbcs_value(t);
        rsp.data_mask = '1;
        rsp.racing    = m_bridge[n].dmactive && m_bridge[n].inflight_valid && !keeps(t, held);
      end
      DTP_DM_SBADDRESS0, DTP_DM_SBADDRESS1: begin
        if (!require_held(t, held, "sbaddress read")) return rsp;
        rsp.data      = 32'(m_bridge[n].sbaddr >> ((address == DTP_DM_SBADDRESS0) ? 0 : 32));
        rsp.data_mask = '1;
      end
      DTP_DM_SBDATA0, DTP_DM_SBDATA1: begin
        int unsigned shift = (address == DTP_DM_SBDATA0) ? 0 : 32;
        if (sba_blocked(t, address, held, rsp)) return rsp;
        // sbdata1 exists only with 64-bit data, and an absent register reads 0.
        if (address == DTP_DM_SBDATA1 && t.data_width < 64) begin
          rsp.data_mask = '1;
          return rsp;
        end
        rsp.data      = 32'(m_bridge[n].sbdata >> shift);
        rsp.data_mask = 32'(m_bridge[n].sbdata_mask >> shift);
        if (address == DTP_DM_SBDATA0 && m_bridge[n].ctrl.sbreadondata &&
            m_bridge[n].ctrl.sberror == 0)
          launched = launch(t, 1'b1, gated, race);
      end
      default: ;
    endcase
    return rsp;
  endfunction

  protected function dm_response_t dm_write(dtp_j2a_target_t t, bit [6:0] address, bit [31:0] data,
                                            bit gated, bit race, holds_t held,
                                            output ocah_axi_item launched);
    string        n = t.name;
    dm_response_t rsp = '{data: '0, data_mask: '0, busy: 1'b0, racing: 1'b0};
    int unsigned  shift;
    launched = null;
    case (address)
      DTP_DM_DMCONTROL: begin
        m_bridge[n].ndmreset = m_bridge[n].dmactive && data[1];
        m_bridge[n].dmactive = data[0];
        if (!data[0]) reset_dm(n);
      end
      DTP_DM_SBCS: begin
        dtp_sbcs_t w = dtp_sbcs_t'(data);
        if (!require_held(t, held, "sbcs written")) return rsp;
        if (m_bridge[n].inflight_valid) begin
          m_bridge[n].ctrl.sbbusyerror = 1'b1;
          rsp.busy                     = 1'b1;
          return rsp;
        end
        if (m_bridge[n].dmactive) begin
          m_bridge[n].ctrl.sbreadonaddr    = w.sbreadonaddr;
          m_bridge[n].ctrl.sbaccess        = w.sbaccess;
          m_bridge[n].ctrl.sbautoincrement = w.sbautoincrement;
          m_bridge[n].ctrl.sbreadondata    = w.sbreadondata;
          if (w.sbbusyerror) m_bridge[n].ctrl.sbbusyerror = 1'b0;
          if (w.sberror != 0) m_bridge[n].ctrl.sberror = '0;
        end
      end
      DTP_DM_SBADDRESS0, DTP_DM_SBADDRESS1: begin
        if (sba_blocked(t, address, held, rsp) || !m_bridge[n].dmactive) return rsp;
        shift = (address == DTP_DM_SBADDRESS0) ? 0 : 32;
        m_bridge[n].sbaddr =
            ((m_bridge[n].sbaddr & ~(64'hFFFF_FFFF << shift)) | (64'(data) << shift)) &
            ocah_rng::bit_mask(t.addr_width);
        if (address == DTP_DM_SBADDRESS0 && m_bridge[n].ctrl.sbreadonaddr &&
            m_bridge[n].ctrl.sberror == 0)
          launched = launch(t, 1'b1, gated, race);
      end
      DTP_DM_SBDATA0, DTP_DM_SBDATA1: begin
        if (sba_blocked(t, address, held, rsp)) return rsp;
        shift = (address == DTP_DM_SBDATA0) ? 0 : 32;
        if (m_bridge[n].dmactive) begin
          m_bridge[n].sbdata =
              ((m_bridge[n].sbdata & ~(64'hFFFF_FFFF << shift)) | (64'(data) << shift)) &
              ocah_rng::bit_mask((t.data_width > 32) ? t.data_width : 32);
          m_bridge[n].sbdata_mask |= 64'hFFFF_FFFF << shift;
          if (address == DTP_DM_SBDATA0 && m_bridge[n].ctrl.sberror == 0)
            launched = launch(t, 1'b0, gated, race);
        end
      end
      default: ;
    endcase
    return rsp;
  endfunction

  // ------------------------------------------------------------------
  // System bus access.
  // ------------------------------------------------------------------

  protected function ocah_axi_item launch(dtp_j2a_target_t t, bit is_read, bit gated, bit race);
    string        n = t.name;
    int unsigned  size = m_bridge[n].ctrl.sbaccess;
    access_t      access;
    bit    [63:0] written;
    bit    [63:0] wdata;
    ocah_axi_item item;

    bit [7:0] lanes;
    // The alignment error takes precedence over the size error.
    if ((m_bridge[n].sbaddr & ocah_rng::bit_mask(size)) != 0) begin
      m_bridge[n].ctrl.sberror = SberrorAlign;
      return null;
    end
    if (size > t.default_size) begin
      m_bridge[n].ctrl.sberror = SberrorSize;
      return null;
    end
    access = '{is_read: is_read, size: size, offset: int'(m_bridge[n].sbaddr % t.beat_bytes)};
    if (gated && !race) begin
      finish_gated(t, access);
      return null;
    end
    lanes   = 8'(dtp_j2a_full_wstrb(size) << access.offset);
    written = dtp_j2a_strobe_lanes(lanes);
    if (!is_read && ((m_bridge[n].sbdata_mask << (8 * access.offset)) & written) != written) begin
      scope_error(t, "bus write of sbdata bits without a contract");
      return null;
    end
    m_bridge[n].inflight_valid = 1'b1;
    m_bridge[n].inflight       = access;
    item                       = ocah_axi_item::type_id::create("item");
    item.protocol              = t.protocol;
    item.direction             = is_read ? OCAH_AXI_DIR_READ : OCAH_AXI_DIR_WRITE;
    item.address               = m_bridge[n].sbaddr;
    item.size                  = size;
    item.expected_beats        = 1;
    if (!is_read) begin
      wdata = (m_bridge[n].sbdata << (8 * access.offset)) & ocah_rng::bit_mask(t.data_width);
      item.data_words.push_back(wdata);
      item.strobes.push_back(lanes);
    end
    if (!race) return item;
    m_either_valid[n]    = 1'b1;
    m_either_deadline[n] = m_bridge[n].last_op_tck + m_bridge[n].settle_tck;
    m_either_item[n]     = item;
    return null;
  endfunction

  protected static function bit [63:0] err_slave_beat(dtp_j2a_target_t t);
    return {2{ErrSlaveWord}} & ocah_rng::bit_mask(t.data_width);
  endfunction

  // Complete `access` on the disabled path: DECERR with the error slave's
  // beat.
  protected function void finish_gated(dtp_j2a_target_t t, access_t access);
    finish(t, access, 1'b1, err_slave_beat(t));
  endfunction

  protected function void finish(dtp_j2a_target_t t, access_t access, bit resp_error,
                                 bit [63:0] rdata);
    string n = t.name;
    m_bridge[n].inflight_valid = 1'b0;
    if (!m_bridge[n].dmactive) return;
    if (resp_error) m_bridge[n].ctrl.sberror = SberrorBus;
    m_bridge[n].sbdata = (rdata >> (8 * access.offset)) & ocah_rng::bit_mask(t.data_width);
    m_bridge[n].sbdata_mask = access.is_read ? ocah_rng::bit_mask(t.data_width) : '0;
    if (m_bridge[n].ctrl.sbautoincrement && !resp_error) begin
      m_bridge[n].sbaddr += dtp_j2a_size_bytes(access.size);
      m_bridge[n].sbaddr &= ocah_rng::bit_mask(t.addr_width);
    end
  endfunction

  protected function void apply_completions(dtp_j2a_target_t t, time visible, int unsigned tck);
    string n = t.name;
    if (m_either_valid[n] && tck >= m_either_deadline[n]) begin
      // The port reported no transaction in time, so the access took the
      // disabled path.
      if (m_either_item[n] != null && m_bridge[n].inflight_valid)
        finish_gated(t, m_bridge[n].inflight);
      m_either_valid[n] = 1'b0;
      m_either_item[n]  = null;
    end
    while (m_completed_q[n].size() > 0 && m_completed_q[n][0].end_time <= visible) begin
      ocah_axi_item observed = m_completed_q[n].pop_front();
      void'(m_completed_tck[n].pop_front());
      // A transaction nothing launched: the scoreboard reports it as
      // unpredicted.
      if (m_bridge[n].inflight_valid)
        finish(t, m_bridge[n].inflight,
               observed.worst_resp() inside {OCAH_AXI_RESP_SLVERR, OCAH_AXI_RESP_DECERR},
               (observed.direction == OCAH_AXI_DIR_READ) ? observed.first_data() : '0);
    end
  endfunction

endclass : dtp_jtag2axi_model

// The scan, TCK-event and port streams applied to one dtp_jtag2axi_model,
// shared by the two JTAG2AXI reference models. A bridge register captures on
// the TCK cycle that leaves Capture-DR and updates on the one that leaves
// Update-DR, whatever the scan shifted in between, and the transaction an
// update launches is returned from on_event with the bridge's name. Each
// reconstructed scan of a bridge register yields its expected capture on the
// bits it shifted out when the PTAP 3DCR select is clear, and a capture that
// may show the operation in progress or complete takes the outcome those bits
// show. The debug disable, the response holds, the j2a_dis_race bit of the
// bridge and the two clock periods the settle bound scales with are read
// from dtp_tb_if on the update cycle, and clk_stop on every TCK cycle. A port
// transaction that
// completes an access which may take either path is returned from on_axi with
// the bridge's name. The bridge reset and its release come from j2a_rst_n, its
// assertion counter and test_en, read on every TCK edge, TRST asserted or not.
// In the build without the TAP, on_port_edge takes the edges of the external
// TCK on the DMI TDR ports instead, and on_event clocks no bridge.
class dtp_jtag2axi_tracker;

  virtual dtp_tb_if             tb_vif;
  dtp_jtag_ir_model             ir;
  dtp_jtag2axi_model            bridges;
  protected string              m_target_by_source[string];
  protected bit          [31:0] m_j2a_rst_seen;
  // TCK edges the bridges' TCK side has left in reset after its release.
  protected int unsigned        m_tck_reset_edges;
  protected int unsigned        m_tck;
  protected time                m_prev_step;
  // The bridge register captured in the DR scan in progress: its value, known
  // bits, and the other value it may load: the complete outcome, or the value
  // after a raced sbcs read.
  protected bit                 m_captured;
  protected dtp_j2a_target_t    m_target;
  protected dtp_j2a_scan_kind_e m_kind;
  protected bit          [63:0] m_value;
  protected bit          [63:0] m_known;
  protected bit                 m_alt_valid;
  protected bit          [63:0] m_alternate;
  // Bits the scan in progress has shifted, and the TDI bits that end in the
  // register, LSB first.
  protected int unsigned        m_shift_bits;
  protected bit          [63:0] m_shift_tdi;

  function new(virtual dtp_tb_if tb_vif, bit negative = 1'b0);
    this.tb_vif = tb_vif;
    ir          = new();
    bridges     = new(negative);
  endfunction

  // Name the monitor whose items carry a bridge's transactions.
  function void bind_port(string target, string source);
    m_target_by_source[source] = target;
  endfunction

  // One reconstructed scan; its expected capture, or no contract.
  function dtp_jtag2axi_status_item on_scan(ocah_jtag_scan_item t);
    dtp_jtag2axi_status_item exp = dtp_jtag2axi_status_item::type_id::create("exp");
    int unsigned             width;
    int unsigned             kept;
    bit                      [63:0] taken;
    exp.compare   = 1'b0;
    exp.timestamp = t.end_time;
    sync_reset();
    if (t.is_ir) begin
      ir.on_ir_scan(t);
      return exp;
    end
    ir.on_dr_scan(t);
    if (!m_captured) return exp;
    width        = dtp_j2a_scan_len(m_kind);
    kept         = (t.bit_count < width) ? t.bit_count : width;
    m_shift_bits = t.bit_count;
    m_shift_tdi  = '0;
    for (int unsigned i = 0; i < kept; i++) m_shift_tdi[i] = t.tdi_bits[t.bit_count-kept+i];
    if (!ir.ptap_select_clear()) return exp;
    exp.compare   = 1'b1;
    exp.target    = m_target.name;
    exp.kind      = m_kind;
    exp.expected  = m_value;
    exp.alt_valid = m_alt_valid;
    exp.alternate = m_alternate;
    exp.mask      = m_known & ocah_rng::bit_mask(kept);
    exp.context_s = $sformatf("%s %s bits=%0d tdi=0x%0h", m_target.name, m_kind.name(),
                              t.bit_count, t.tdi_value());
    if (bridges.settle(m_target, t.tdo_value(), exp.mask, taken)) begin
      m_value     = taken;
      m_alt_valid = 1'b0;
    end
    return exp;
  endfunction

  // One TCK event; 1 with the bridge and transaction an update on it
  // launches.
  function bit on_event(ocah_jtag_event t, output string target, output ocah_axi_item launched);
    bit started = 1'b0;
    bit in_reset;
    launched = null;
    if (!dtp_dv_cfg_pkg::JtagEnable) return 1'b0;
    sync_reset();
    in_reset = t.kind == OCAH_JTAG_EV_STEP && tck_side_in_reset();
    if (t.kind == OCAH_JTAG_EV_STEP && t.trst_n) begin
      m_tck++;
      bridges.clock_step(m_tck, clk_running());
      if (ir.tap_state() == OCAH_JTAG_CAPTURE_DR) capture();
      else if (ir.tap_state() == OCAH_JTAG_UPDATE_DR && m_captured) begin
        if (in_reset) begin
          m_captured = 1'b0;
        end else begin
          target  = m_target.name;
          started = update(launched);
        end
      end
      m_prev_step = t.timestamp;
    end
    void'(ir.on_event(t, tb_vif.tlr_rst_bypassed));
    if (ir.take_tap_reset()) m_captured = 1'b0;
    return started;
  endfunction

  // One transaction a bridge port completed; 1 with the bridge and the
  // transaction it was predicted as, when it completes an access that may
  // take either path.
  function bit on_axi(ocah_axi_item t, output string target, output ocah_axi_item predicted);
    if (!m_target_by_source.exists(t.source))
      `uvm_fatal("dtp_jtag2axi_tracker", $sformatf("AXI item from unbound port `%s`", t.source))
    target = m_target_by_source[t.source];
    return bridges.complete(target, t, m_tck, predicted);
  endfunction

  // One rising edge of the external TCK on the DMI TDR ports: its expected
  // capture, or no contract. Each update on it that launches a transaction
  // appends the bridge's name to targets and the transaction to launched.
  function dtp_jtag2axi_status_item on_port_edge(dtp_dmi_tdr_item t, output string targets[$],
                                                 output ocah_axi_item launched[$]);
    dtp_jtag2axi_status_item exp = dtp_jtag2axi_status_item::type_id::create("exp");
    int unsigned             captures = 0;
    bit                      in_reset;
    exp.compare   = 1'b0;
    exp.timestamp = t.timestamp;
    foreach (t.capture[name]) captures += t.capture[name];
    if (captures > 1)
      `uvm_fatal("dtp_jtag2axi_tracker", $sformatf(
                 "%0d capture strobes on one TCK edge: %s", captures, t.convert2string()))
    sync_reset();
    in_reset = tck_side_in_reset();
    m_tck++;
    bridges.clock_step(m_tck, clk_running());
    foreach (t.capture[name]) begin
      dtp_j2a_target_t target = dtp_j2a_target_by_name(name);
      ocah_axi_item    access;
      if (t.capture[name]) exp = port_capture(target, t.rsp[name], t.timestamp);
      if (t.update[name] && !in_reset && apply_update(
              target, DTP_J2A_SCAN_DMI, t.tdr[name], ocah_rng::bit_mask(DtpDmiLen), access
          )) begin
        targets.push_back(name);
        launched.push_back(access);
      end
    end
    m_prev_step = t.timestamp;
    return exp;
  endfunction

  // A DMI capture on the port: its expected value. An observed value with no
  // X or Z bit shows the outcome when the capture can show either.
  protected function dtp_jtag2axi_status_item port_capture(
      dtp_j2a_target_t target, logic [DtpDmiLen-1:0] observed, time when);
    dtp_jtag2axi_status_item exp = dtp_jtag2axi_status_item::type_id::create("exp");
    bit [63:0] value;
    bit [63:0] known;
    bit [63:0] taken;
    exp.compare   = 1'b1;
    exp.timestamp = when;
    exp.target    = target.name;
    exp.kind      = DTP_J2A_SCAN_DMI;
    exp.context_s = $sformatf("%s DMI port capture", target.name);
    void'(bridges.capture(
        target, DTP_J2A_SCAN_DMI, m_tck, value, known, exp.alt_valid, exp.alternate
    ));
    exp.expected = value;
    exp.mask     = known & ocah_rng::bit_mask(DtpDmiLen);
    if (!$isunknown(observed)) void'(bridges.settle(target, 64'(observed), exp.mask, taken));
    return exp;
  endfunction

  protected function void capture();
    m_captured   = 1'b0;
    m_shift_bits = 0;
    m_shift_tdi  = '0;
    if (!ir.ir_known()) return;
    m_kind = dtp_j2a_classify_instr(ir.ir(), m_target);
    if (m_kind == DTP_J2A_SCAN_NONE) return;
    m_captured =
        bridges.capture(m_target, m_kind, m_tck, m_value, m_known, m_alt_valid, m_alternate);
  endfunction

  // The update stage loads the shift register: the captured value moved down
  // by the bits shifted, with the shifted TDI above it.
  protected function bit update(output ocah_axi_item launched);
    int unsigned                width = dtp_j2a_scan_len(m_kind);
    bit                  [63:0] mask = ocah_rng::bit_mask(width);
    bit                  [63:0] value;
    bit                  [63:0] known;
    bit                  [63:0] captured_known = m_known;
    m_captured = 1'b0;
    if (m_alt_valid) captured_known &= ~(m_value ^ m_alternate);
    if (m_shift_bits >= width) begin
      value = m_shift_tdi;
      known = mask;
    end else begin
      value = ((m_value >> m_shift_bits) | (m_shift_tdi << (width - m_shift_bits))) & mask;
      known = ((captured_known >> m_shift_bits) |
               (ocah_rng::bit_mask(m_shift_bits) << (width - m_shift_bits))) & mask;
    end
    return apply_update(m_target, m_kind, value, known, launched);
  endfunction

  // An update of `value` on this TCK cycle, with the debug disable, the
  // response holds and the disable race of the bridge that dtp_tb_if holds
  // now.
  protected function bit apply_update(dtp_j2a_target_t target, dtp_j2a_scan_kind_e kind,
                                      bit [63:0] value, bit [63:0] known,
                                      output ocah_axi_item launched);
    dtp_jtag2axi_model::holds_t held;
    bit                         gated;
    held.b = tb_vif.j2a_b_hold[target.reset_arm_bit];
    held.r = tb_vif.j2a_r_hold[target.reset_arm_bit];
    gated  = dtp_dbg_path_disabled(tb_vif.dbg_disable, target.dbg_path);
    return bridges.update(
        target,
        kind,
        value,
        known,
        m_tck,
        m_prev_step,
        gated,
        held,
        settle_tck(),
        clk_running(),
        launched,
        tb_vif.j2a_dis_race[target.reset_arm_bit]
    );
  endfunction

  // The settle bound of a DMI read or write at the two clock periods
  // dtp_tb_if holds.
  protected function int unsigned settle_tck();
    if (tb_vif.tck_period_ns == 0)
      `uvm_fatal("dtp_jtag2axi_tracker", "dtp_tb_if.tck_period_ns is 0: the env publishes it")
    return DtpDmiSettleTck * dtp_dmi_clock_scale(tb_vif.tck_period_ns, tb_vif.clk_period_ns);
  endfunction

  protected function bit clk_running();
    return tb_vif.clk_stop !== 1'b1;
  endfunction

  // Power-on reset resets the TAP; the bridge reset resets every bridge.
  protected function void sync_reset();
    void'(ir.sync_power_on_reset(tb_vif.por_assert_count));
    if (ir.take_tap_reset()) m_captured = 1'b0;
    if (tb_vif.j2a_rst_assert_count !== m_j2a_rst_seen) begin
      m_j2a_rst_seen = tb_vif.j2a_rst_assert_count;
      bridges.reset();
    end
  endfunction

  // Whether the bridges' TCK side is in reset on this TCK edge.
  protected function bit tck_side_in_reset();
    if (tb_vif.j2a_rst_n !== 1'b1) begin
      m_tck_reset_edges = tb_vif.test_en ? 0 : DtpJ2aResetSyncTck;
      return 1'b1;
    end
    if (m_tck_reset_edges != 0) begin
      m_tck_reset_edges--;
      return 1'b1;
    end
    return 1'b0;
  endfunction

endclass : dtp_jtag2axi_tracker
