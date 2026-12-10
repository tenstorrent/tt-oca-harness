// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// xtrig_csr reference model: every OKAY read of a cross-trigger CSR with a
// readback contract (CTM selects, CTP CONFIG and STRETCH_MULT) returns the
// value rebuilt from the writes the passive monitor observed on the XTRIG
// AXI-Lite port, under the register's byte strobes and implemented-bit
// mask, cleared on every system or power-on reset (dtp_tb_if reset
// counters). Consumes the XTRIG monitor stream (write) through a
// dtp_xtrig_csr_model and publishes one dtp_expected_item per observed
// transaction so the scoreboard pairs the two streams in lockstep. An OKAY
// read of a hole, and every read of the matrix aperture past its registers,
// reads 0 across the full word; writes, STATUS reads, other unmapped
// accesses, and other non-OKAY completions carry no contract, and a write
// to a hole leaves the shadow unchanged. `negative`
// (+DTP_XTRIG_CSR_REF_MODEL_NEGATIVE) flips the lowest implemented bit of
// every predicted readback, so the run must fail. No comparison, no
// reporting. The cocotb twin is env/dtp_xtrig_csr_ref_model.py.

class dtp_xtrig_csr_ref_model extends ocah_ref_model #(ocah_axi_item, dtp_expected_item);
  `uvm_component_utils(dtp_xtrig_csr_ref_model)

  virtual dtp_tb_if tb_vif;
  bit               negative;

  protected dtp_xtrig_csr_model m_model;
  protected bit [31:0]          m_sys_rst_seen;
  protected bit [31:0]          m_por_seen;

  function new(string name = "dtp_xtrig_csr_ref_model", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (tb_vif == null) `uvm_fatal(get_type_name(), "virtual dtp_tb_if `tb_vif` not set by the env")
    m_model = new();
    if (negative)
      `uvm_info(get_type_name(), {
                "NEGATIVE VALIDATION: every predicted CSR readback is corrupted ",
                "(DTP_XTRIG_CSR_REF_MODEL_NEGATIVE)"
                }, UVM_LOW)
  endfunction

  function void write(ocah_axi_item t);
    dtp_xtrig_csr_kind_e kind;
    bit [31:0]           mask;
    bit                  ok;
    dtp_expected_item    exp = dtp_expected_item::type_id::create("exp");
    exp.timestamp = t.end_time;
    exp.compare   = 1'b0;
    sync_reset();
    kind = dtp_xtrig_csr_decode(t.address, mask);
    ok = t.is_ok() && (t.data_words.size() != 0);
    if ((t.direction != OCAH_AXI_DIR_WRITE) &&
            ((kind == DTP_XTRIG_CSR_CTM_UNMAPPED) || ((kind == DTP_XTRIG_CSR_HOLE) && ok))) begin
      exp.compare   = 1'b1;
      exp.mask      = 64'hFFFF_FFFF;
      exp.expected  = corrupt(64'd0, exp.mask);
      exp.context_s = $sformatf("%s addr=0x%03h", kind.name(), t.address);
      expected_ap.write(exp);
      return;
    end
    if ((kind == DTP_XTRIG_CSR_CTM_UNMAPPED) || (kind == DTP_XTRIG_CSR_UNMAPPED) ||
            (kind == DTP_XTRIG_CSR_CTP_STATUS) || (kind == DTP_XTRIG_CSR_HOLE) || !ok) begin
      expected_ap.write(exp);
      return;
    end
    if (t.direction == OCAH_AXI_DIR_WRITE) begin
      bit [7:0] strb = (t.strobes.size() != 0) ? t.strobes[0] : 8'hFF;
      m_model.write(t.address, t.data_words[0][31:0], strb[3:0], mask, dtp_xtrig_csr_default(kind));
      expected_ap.write(exp);
      return;
    end
    exp.compare   = 1'b1;
    exp.mask      = 64'(mask);
    exp.expected  = corrupt(64'(m_model.read(t.address, mask, dtp_xtrig_csr_default(kind))),
                            exp.mask);
    exp.context_s = $sformatf("%s addr=0x%03h", kind.name(), t.address);
    expected_ap.write(exp);
  endfunction

  // `value`, with the lowest bit of `mask` flipped under `negative`.
  protected function bit [63:0] corrupt(bit [63:0] value, bit [63:0] mask);
    return negative ? value ^ (mask & (~mask + 64'd1)) : value;
  endfunction

  // Every system or power-on reset clears the CSR block.
  protected function void sync_reset();
    if ((tb_vif.sys_rst_assert_count === m_sys_rst_seen) &&
            (tb_vif.por_assert_count === m_por_seen))
      return;
    m_sys_rst_seen = tb_vif.sys_rst_assert_count;
    m_por_seen     = tb_vif.por_assert_count;
    m_model.clear();
  endfunction

endclass : dtp_xtrig_csr_ref_model
