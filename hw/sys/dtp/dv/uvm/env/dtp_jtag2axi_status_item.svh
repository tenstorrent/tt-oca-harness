// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Expected capture of a JTAG2AXI SINGLE_OP or SERIES_CTRL scan, published
// by dtp_jtag2axi_status_ref_model for the scoreboard to pair with the
// reconstructed scan: the status field the bridge must present and, for a
// completed read, the read data; with SINGLE_OP field grading on, also the
// size, wstrb and address fields and, after a write, the data field.
// compare = 0 pairs and drops without a record (a scan that is not a status
// capture, one inside the CDC settle window after a completion, or one
// dtp_jtag2axi_model exempts). The cocotb twin is
// env/dtp_jtag2axi_status_item.py.

class dtp_jtag2axi_status_item extends ocah_sequence_item;
  `uvm_object_utils(dtp_jtag2axi_status_item)

  bit                 compare = 1'b1;
  string              target;
  dtp_j2a_scan_kind_e kind = DTP_J2A_SCAN_NONE;
  dtp_j2a_status_e    status = DTP_J2A_SUCCESS;
  // Read data is part of the contract only after a completed OKAY read.
  bit                 compare_rdata;
  bit [63:0]          rdata;
  bit [63:0]          rdata_mask;
  // The size, wstrb and address of the bridge's last SINGLE_OP Update-DR, and
  // the data field while that operation's data is the write data.
  bit                 compare_fields;
  bit [63:0]          size;
  bit [63:0]          wstrb;
  bit [63:0]          addr;
  bit                 compare_wdata;
  bit [63:0]          wdata;

  function new(string name = "dtp_jtag2axi_status_item");
    super.new(name);
  endfunction

  function void do_copy(uvm_object rhs);
    dtp_jtag2axi_status_item rhs_item;
    super.do_copy(rhs);
    if (!$cast(rhs_item, rhs)) `uvm_fatal(get_type_name(), "do_copy type mismatch")
    compare       = rhs_item.compare;
    target        = rhs_item.target;
    kind          = rhs_item.kind;
    status        = rhs_item.status;
    compare_rdata = rhs_item.compare_rdata;
    rdata         = rhs_item.rdata;
    rdata_mask    = rhs_item.rdata_mask;
    compare_fields = rhs_item.compare_fields;
    size          = rhs_item.size;
    wstrb         = rhs_item.wstrb;
    addr          = rhs_item.addr;
    compare_wdata = rhs_item.compare_wdata;
    wdata         = rhs_item.wdata;
  endfunction

  virtual function string convert2string();
    if (!compare)
      return $sformatf("no-contract %s %s @%0t %s", target, kind.name(), timestamp, context_s);
    return $sformatf(
        "%s %s status=%s%s%s%s @%0t %s",
        target,
        kind.name(),
        status.name(),
        compare_rdata ? $sformatf(
            " rdata=0x%0h", rdata & rdata_mask
        ) : "",
        compare_fields ? $sformatf(
            " size=%0d wstrb=0x%0h addr=0x%0h", size, wstrb, addr
        ) : "",
        compare_wdata ? $sformatf(
            " wdata=0x%0h", wdata
        ) : "",
        timestamp,
        context_s
    );
  endfunction

endclass : dtp_jtag2axi_status_item
