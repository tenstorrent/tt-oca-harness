// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// One sample of the DTP ports for an external JTAG block, observed or
// predicted. dtp_ext_jtag_ports_monitor publishes one item for each time step
// in which an input that it watches changes: `inputs` holds the inputs for an
// external JTAG block, the lifecycle levels and the TDI of the SMC and SEP
// STAP host ports, and `outputs` the outputs that the build without the TAP
// sets in the same time step or holds constant (DTP port table), both
// sampled after the time step settles. dtp_ext_jtag_ports_ref_model publishes
// the same type, with the outputs that it predicts from those inputs. The
// cocotb twin is env/dtp_ext_jtag_ports_item.py.

class dtp_ext_jtag_ports_item extends ocah_sequence_item;
  `uvm_object_utils(dtp_ext_jtag_ports_item)

  // The JTAG pin, STAP and scan outputs that the build without the TAP holds
  // at 0 (DTP port table).
  localparam int unsigned NumZeroOutputs = 44;
  localparam string ZeroOutputs[NumZeroOutputs] = '{
      "jtag_tdo",
      "jtag_tdo_oen",
      "jtag_bsr_select",
      "jtag_bsr_shift_en",
      "jtag_bsr_capture_en",
      "jtag_bsr_update_en",
      "jtag_bsr_run_test_idle",
      "jtag_bsr_test_logic_reset",
      "jtag_bsr_runbist",
      "jtag_bsr_chrst_n",
      "jtag_bsr_host_scan_out",
      "jtag_dft_secure_select",
      "jtag_dft_secure_shift_en",
      "jtag_dft_secure_capture_en",
      "jtag_dft_secure_update_en",
      "jtag_dft_secure_host_scan_out",
      "jtag_dft_select",
      "jtag_dft_shift_en",
      "jtag_dft_capture_en",
      "jtag_dft_update_en",
      "jtag_dft_run_test_idle",
      "jtag_dft_test_logic_reset",
      "jtag_dft_runbist",
      "jtag_dft_host_scan_out",
      "jtag_dfd_select",
      "jtag_dfd_shift_en",
      "jtag_dfd_capture_en",
      "jtag_dfd_update_en",
      "jtag_dfd_host_scan_out",
      "jtag_stap_host_select",
      "jtag_stap_host_shift_en",
      "jtag_stap_host_capture_en",
      "jtag_stap_host_update_en",
      "jtag_stap_host_scan_out",
      "jtag_stap_io_tms",
      "jtag_stap_io_tck",
      "jtag_stap_io_trst_n",
      "jtag_stap_io_tdo",
      "jtag_stap_io_tdo_oen",
      "jtag_stap_extra0_tms",
      "jtag_stap_extra0_tck",
      "jtag_stap_extra0_trst_n",
      "jtag_stap_extra0_tdo",
      "jtag_stap_extra0_tdo_oen"
  };

  logic [63:0] inputs [string];
  logic [63:0] outputs[string];

  function new(string name = "dtp_ext_jtag_ports_item");
    super.new(name);
  endfunction

  function void do_copy(uvm_object rhs);
    dtp_ext_jtag_ports_item rhs_item;
    super.do_copy(rhs);
    if (!$cast(rhs_item, rhs)) `uvm_fatal(get_type_name(), "do_copy type mismatch")
    inputs  = rhs_item.inputs;
    outputs = rhs_item.outputs;
  endfunction

  virtual function string convert2string();
    return $sformatf("%0d inputs, %0d outputs @%0t", inputs.num(), outputs.num(), timestamp);
  endfunction

endclass : dtp_ext_jtag_ports_item
