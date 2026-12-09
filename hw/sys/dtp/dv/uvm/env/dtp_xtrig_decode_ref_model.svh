// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// xtrig_decode reference model: every access to the cross-trigger CSR port
// completes with the response the network memory map gives its word
// (dtp_xtrig_csr_resp): SLVERR for a word of the matrix aperture past its
// registers, DECERR for an unmapped word, OKAY for a register or a hole.
// Consumes the XTRIG AXI-Lite monitor stream (write) and publishes one
// dtp_expected_item per observed transaction so the scoreboard pairs the
// two streams in lockstep. `negative`
// (+DTP_XTRIG_DECODE_REF_MODEL_NEGATIVE) flips bit 0 of every predicted
// response, so the run must fail. No comparison, no reporting; the cocotb
// twin is env/dtp_xtrig_decode_ref_model.py.

class dtp_xtrig_decode_ref_model extends ocah_ref_model #(ocah_axi_item, dtp_expected_item);
  `uvm_component_utils(dtp_xtrig_decode_ref_model)

  bit negative;

  function new(string name = "dtp_xtrig_decode_ref_model", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (negative)
      `uvm_info(get_type_name(), {
                "NEGATIVE VALIDATION: every predicted response is corrupted ",
                "(DTP_XTRIG_DECODE_REF_MODEL_NEGATIVE)"
                }, UVM_LOW)
  endfunction

  function void write(ocah_axi_item t);
    bit [31:0]           mask;
    dtp_xtrig_csr_kind_e kind;
    dtp_expected_item    exp = dtp_expected_item::type_id::create("exp");
    kind          = dtp_xtrig_csr_decode(t.address, mask);
    exp.timestamp = t.end_time;
    exp.compare   = 1'b1;
    exp.mask      = 64'h3;
    exp.expected  = 64'(dtp_xtrig_csr_resp(kind)) ^ 64'(negative);
    exp.context_s = $sformatf("%s %s addr=0x%03h", t.direction.name(), kind.name(), t.address);
    expected_ap.write(exp);
  endfunction

endclass : dtp_xtrig_decode_ref_model
