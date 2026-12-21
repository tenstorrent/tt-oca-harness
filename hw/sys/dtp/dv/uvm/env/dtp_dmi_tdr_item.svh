// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// One rising edge of the external TCK on the DMI TDR ports of the three
// JTAG2AXI bridges. In the build without the TAP, an external JTAG block
// drives each bridge through its DMI TDR port: a jtag_tap_pkg::dmi_tdr_req_t
// request (TCK, the capture and update strobes, and the update value) and a
// dmi_tdr_rsp_t capture value. dtp_dmi_tdr_monitor publishes one item per
// rising edge of that TCK, with one entry per bridge in each array, keyed by
// the bridge name of dtp_j2a_target_t: the strobes and the update value that
// the edge samples, and the capture value that the port presents just before
// the edge. The cocotb twin is env/dtp_dmi_tdr_item.py.

class dtp_dmi_tdr_item extends ocah_sequence_item;
  `uvm_object_utils(dtp_dmi_tdr_item)

  bit                   capture[string];
  bit                   update [string];
  bit   [DtpDmiLen-1:0] tdr    [string];
  logic [DtpDmiLen-1:0] rsp    [string];

  function new(string name = "dtp_dmi_tdr_item");
    super.new(name);
  endfunction

  function void do_copy(uvm_object rhs);
    dtp_dmi_tdr_item rhs_item;
    super.do_copy(rhs);
    if (!$cast(rhs_item, rhs)) `uvm_fatal(get_type_name(), "do_copy type mismatch")
    capture = rhs_item.capture;
    update  = rhs_item.update;
    tdr     = rhs_item.tdr;
    rsp     = rhs_item.rsp;
  endfunction

  // The strobes of the edge.
  virtual function string convert2string();
    string strobes = "";
    foreach (capture[name]) begin
      if (capture[name]) strobes = {strobes, $sformatf(" %s:capture", name)};
      if (update[name]) strobes = {strobes, $sformatf(" %s:update tdr=0x%0h", name, tdr[name])};
    end
    if (strobes == "") strobes = " idle";
    return $sformatf("DMI TDR edge%s @%0t", strobes, timestamp);
  endfunction

endclass : dtp_dmi_tdr_item
