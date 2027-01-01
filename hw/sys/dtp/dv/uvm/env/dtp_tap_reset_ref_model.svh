// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// tap_reset reference model: the TAP resets under the test-mode reset
// bypass. With JTAG_TEST_RST_BYPASS_ENABLE at 1 and test_en_i at 1, TRST AND
// the power-on reset drives both rst_n and chrst_n, with no flop (DTP clock
// and reset section). The TAP state and the TMP persistence have no effect
// on them. Without the bypass both also depend on the TAP state, which the
// dtp_tap_reset_monitor samples do not carry, so the model publishes an item
// with no contract.
//
// `negative` (+DTP_TAP_RESET_REF_MODEL_NEGATIVE) inverts the predicted
// rst_n, so the run must fail. No comparison, no reporting; the cocotb twin
// is env/dtp_tap_reset_ref_model.py.

class dtp_tap_reset_ref_model extends ocah_ref_model #(dtp_tap_reset_item, dtp_expected_item);
  `uvm_component_utils(dtp_tap_reset_ref_model)

  // Bit positions of the two resets in the compared value.
  localparam int unsigned RstNBit = 0;
  localparam int unsigned ChrstNBit = 1;
  localparam bit [63:0] ResetMask = (64'd1 << RstNBit) | (64'd1 << ChrstNBit);

  bit negative;

  function new(string name = "dtp_tap_reset_ref_model", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (negative)
      `uvm_info(get_type_name(), {
                "NEGATIVE VALIDATION: every predicted rst_n is inverted ",
                "(DTP_TAP_RESET_REF_MODEL_NEGATIVE)"
                }, UVM_LOW)
  endfunction

  function void write(dtp_tap_reset_item t);
    dtp_expected_item exp = dtp_expected_item::type_id::create("exp");
    exp.timestamp = t.timestamp;
    exp.compare   = t.tlr_rst_bypassed;
    exp.mask      = ResetMask;
    if (t.trst_n && t.pwr_on_rst_n) exp.expected = ResetMask;
    if (negative) exp.expected ^= 64'd1 << RstNBit;
    exp.context_s = $sformatf("{chrst_n, rst_n} at %0t trst_n=%0b pwr_on_rst_n=%0b", t.timestamp,
                              t.trst_n, t.pwr_on_rst_n);
    expected_ap.write(exp);
  endfunction

endclass : dtp_tap_reset_ref_model
