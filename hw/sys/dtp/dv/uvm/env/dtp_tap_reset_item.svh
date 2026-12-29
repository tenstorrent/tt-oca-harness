// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// One sample of the TAP reset inputs and of the two TAP resets the DTP
// drives. dtp_tap_reset_monitor publishes one item per time step in which
// any of them changes. rst_n and chrst_n are the reset members of the
// boundary-scan host scan control output. The cocotb twin is
// env/dtp_tap_reset_item.py.

class dtp_tap_reset_item extends ocah_sequence_item;
  `uvm_object_utils(dtp_tap_reset_item)

  bit   trst_n;
  bit   pwr_on_rst_n;
  bit   tlr_rst_bypassed;
  logic rst_n;
  logic chrst_n;

  function new(string name = "dtp_tap_reset_item");
    super.new(name);
  endfunction

  function void do_copy(uvm_object rhs);
    dtp_tap_reset_item rhs_item;
    super.do_copy(rhs);
    if (!$cast(rhs_item, rhs)) `uvm_fatal(get_type_name(), "do_copy type mismatch")
    trst_n           = rhs_item.trst_n;
    pwr_on_rst_n     = rhs_item.pwr_on_rst_n;
    tlr_rst_bypassed = rhs_item.tlr_rst_bypassed;
    rst_n            = rhs_item.rst_n;
    chrst_n          = rhs_item.chrst_n;
  endfunction

  virtual function string convert2string();
    return $sformatf(
        "trst_n=%0b pwr_on_rst_n=%0b tlr_rst_bypassed=%0b rst_n=%0b chrst_n=%0b @%0t",
        trst_n,
        pwr_on_rst_n,
        tlr_rst_bypassed,
        rst_n,
        chrst_n,
        timestamp
    );
  endfunction

endclass : dtp_tap_reset_item
