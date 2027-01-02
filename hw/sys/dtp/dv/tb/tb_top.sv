// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// DTP (Debug & Test Ports) testbench top, shared by the cocotb (PyUVM) and
// SystemVerilog UVM flows as ONE framework-neutral core: the module has no
// ports. It instantiates the TB interfaces, the DUT, the struct <-> flat-signal
// adapters, the request-activity, READY-stall, reset, and stop_clks change
// counters, the functional-coverage modules, and the protocol SVA checkers;
// both frameworks consume the same interface instances.
//
//   * dtp_tb_if     control domain: system clock and resets, lifecycle
//                   dbg_disable, TAP-state and debug-TDR observables,
//                   request-activity and READY-stall counters, SVA enables.
//   * dtp_scan_if   scan domain: boundary-scan, iJTAG SIB, and STAP host
//                   scan controls, forwarded STAP TAP pins, downstream-TAP
//                   attach enables.
//   * dtp_xtrig_if  cross-trigger domain: CTM req/ack pairs and CTP pad
//                   quartets.
//   * ocah_jtag_if  the primary TAP and one downstream TAP per STAP port.
//   * ocah_axi_if   one active and one passive instance per DTP bus at the
//                   interface's default geometry (the SV-UVM layer sees one
//                   virtual type; cocotb binds them through OcahAxiConfig at
//                   the real bus geometry).
//
// The clock generator ahead of the harness block toggles the system clock
// once a framework sets its period on dtp_tb_if; cocotb on Verilator drives
// the clock itself and leaves the period 0. cocotb (`--dut dtp`) drives the
// resets and stimulus members by hierarchical handle and attaches its BFMs to
// the interface scopes. The `UVM` define
// (`--framework uvm`) adds the harness block at the end of the module: the
// test classes, the uvm_config_db publication of every instance, and
// run_test().
//
// The shared JTAG master drives the DUT's primary TAP at pin level through
// u_jtag_if. The TAP controller is inside `dtp` (jtag_tap_ctrlr in
// jtag_ptap), so the client port is the raw {tms, trst_n, tck} struct plus
// tdi and tdo.
//
// The BSR scan chain is looped back (scan_in = scan_out). Each iJTAG SIB
// drives an instrument stub: a scan register of a distinct width (4, 5, 6
// bits) that captures its own update register, so open-SIB subsets have
// unique chain lengths and a value written through an open SIB reads back
// on the next scan. The extended STAP host scan loops scan_out back onto
// scan_in by default; dtp_scan_if.stap_host_seg_en instead inserts a 7-bit
// scan register of the same kind, the host segment, so a scan shows which
// return path the PTAP takes. Each STAP host port loops its TDO back onto
// its TDI by default; the per-port dtp_scan_if.stap_<x>_ds_en instead
// splices the downstream ocah_jtag_if TAP behind the port, so the
// STAP-selection scenarios prove forwarding against a real IEEE 1149.1
// device. The JTAG2AXI and SMC/SEP OTP AXI-Lite managers are answered by the
// shared AXI responders on their slave interfaces, the XTRIG CSR AXI-Lite
// port is driven by the shared AXI-Lite master, and the cross-trigger
// CTM/CTP pins and clock-stop requests ride dtp_xtrig_if and dtp_tb_if.

`include "ocah_sva_macros.svh"

`timescale 1ps / 1fs

module tb_top
  import prim_jtag_pkg::*;
  import jtag_tap_pkg::*;
  import jtag_inst_reg_pkg::*;
  import dtp_pkg::*;
();

  // ------------------------------------------------------------------
  // TB nets between the interface members and the DUT pins
  // ------------------------------------------------------------------
  // System clock and resets, from dtp_tb_if.
  logic clk_i;
  logic rst_n_i;
  logic pwr_on_rst_ni;

  // Primary JTAG TAP pins, from ocah_jtag_if.
  logic jtag_tck;
  logic jtag_tms;
  logic jtag_trst;  // active-low TAP reset
  logic jtag_tdi;
  logic jtag_tdo;
  logic jtag_tdo_oen;

  // TAP state observation for IEEE 1149.1 FSM checks, mirrored to dtp_tb_if.
  tap_state_e jtag_ptap_state;
  jtag_instruction_decoded_e jtag_ptap_inst_decoded;

  // Flattened scan-control observables for DTP-local scan models/checkers.
  logic jtag_bsr_select;
  logic jtag_bsr_shift_en;
  logic jtag_bsr_capture_en;
  logic jtag_bsr_update_en;
  logic jtag_bsr_run_test_idle;
  logic jtag_bsr_test_logic_reset;
  logic jtag_bsr_runbist;
  logic jtag_bsr_chrst_n;
  logic jtag_bsr_rst_n;
  logic jtag_dft_secure_select;
  logic jtag_dft_secure_shift_en;
  logic jtag_dft_secure_capture_en;
  logic jtag_dft_secure_update_en;
  logic jtag_dft_select;
  logic jtag_dft_shift_en;
  logic jtag_dft_capture_en;
  logic jtag_dft_update_en;
  logic jtag_dft_run_test_idle;
  logic jtag_dft_test_logic_reset;
  logic jtag_dft_runbist;
  logic jtag_dfd_select;
  logic jtag_dfd_shift_en;
  logic jtag_dfd_capture_en;
  logic jtag_dfd_update_en;
  logic jtag_stap_host_select;
  logic jtag_stap_host_shift_en;
  logic jtag_stap_host_capture_en;
  logic jtag_stap_host_update_en;
  logic jtag_stap_io_tms;
  logic jtag_stap_io_tck;
  logic jtag_stap_io_trst_n;
  logic jtag_stap_io_tdo_oen;
  logic jtag_stap_smc_tms;
  logic jtag_stap_smc_tck;
  logic jtag_stap_smc_trst_n;
  logic jtag_stap_smc_tdo_oen;
  logic jtag_stap_sep_tms;
  logic jtag_stap_sep_tck;
  logic jtag_stap_sep_trst_n;
  logic jtag_stap_sep_tdo_oen;
  logic jtag_stap_extra0_tms;
  logic jtag_stap_extra0_tck;
  logic jtag_stap_extra0_trst_n;
  logic jtag_stap_extra0_tdo_oen;

  // Downstream STAP TAP attachment per host port: the host TDO (the
  // downstream TAP's TDI), the downstream TAP's TDO back into the host TDI,
  // and the attach enable from dtp_scan_if. With ds_en=0 the host TDI is
  // the port's own TDO (wire loopback); with ds_en=1 the downstream
  // ocah_jtag_if device answers behind the port.
  logic jtag_stap_io_tdo;
  logic jtag_stap_io_tdi;
  logic jtag_stap_io_ds_en;
  logic jtag_stap_smc_tdo;
  logic jtag_stap_smc_tdi;
  logic jtag_stap_smc_ds_en;
  logic jtag_stap_sep_tdo;
  logic jtag_stap_sep_tdi;
  logic jtag_stap_sep_ds_en;
  logic jtag_stap_extra0_tdo;
  logic jtag_stap_extra0_tdi;
  logic jtag_stap_extra0_ds_en;

  // DEBUG_CONTROL / IC_RESET observables and CLA clock-stop stimulus.
  logic [dtp_dv_cfg_pkg::NumClkStopReq-1:0] xtrig_clk_stop_req = '0;
  logic stop_clks;
  logic cla_clock_stop_en;
  logic jtag_boot_stall_ovrd;
  logic jtag_boot_stall;
  logic jtag_ic_reset_smc_ovrd;
  logic jtag_ic_reset_smc_ctrl_n;
  logic jtag_ic_reset_sep_ovrd;
  logic jtag_ic_reset_sep_ctrl_n;
  logic jtag_ic_reset_ext_ovrd;
  logic jtag_ic_reset_ext_ctrl_n;
  logic cla_clock_stop;
  logic sep_dmi_core_enable;

  // Outputs of the DUT for an external JTAG block.
  jtag_tap_pkg::dmi_tdr_rsp_t ext_jtag_smc_dmi_tdr_rsp;
  jtag_tap_pkg::dmi_tdr_rsp_t ext_jtag_smc_otp_dmi_tdr_rsp;
  jtag_tap_pkg::dmi_tdr_rsp_t ext_jtag_sep_otp_dmi_tdr_rsp;
  logic                       ext_jtag_smc_cpu_client_tdo;
  logic                       ext_jtag_sep_cpu_client_tdo;

  // SMC AXI request-VALID-high cycle counters for no-activity security checks.
  logic [31:0] smc_axi_awvalid_count;
  logic [31:0] smc_axi_wvalid_count;
  logic [31:0] smc_axi_arvalid_count;

  // OTP AXI-Lite request-VALID-high cycle counters for no-activity checks.
  logic [31:0] smc_otp_axil_awvalid_count;
  logic [31:0] smc_otp_axil_wvalid_count;
  logic [31:0] smc_otp_axil_arvalid_count;
  logic [31:0] sep_otp_axil_awvalid_count;
  logic [31:0] sep_otp_axil_wvalid_count;
  logic [31:0] sep_otp_axil_arvalid_count;

  // JTAG2AXI bridge-port response-VALID-high cycle counters since rst_n_i
  // last released.
  logic [31:0] smc_axi_bvalid_count;
  logic [31:0] smc_axi_rvalid_count;
  logic [31:0] smc_otp_axil_bvalid_count;
  logic [31:0] smc_otp_axil_rvalid_count;
  logic [31:0] sep_otp_axil_bvalid_count;
  logic [31:0] sep_otp_axil_rvalid_count;

  // JTAG2AXI bridge-port READY-stall counters: cycles a request VALID waits
  // on a low READY while dtp_tb_if.axi_sva_en is set, the antecedent of the
  // port's ocah_axi_sva VALID_HELD and PAYLOAD_STABLE rules.
  logic [31:0] smc_axi_aw_stall_count;
  logic [31:0] smc_axi_w_stall_count;
  logic [31:0] smc_axi_ar_stall_count;
  logic [31:0] smc_otp_axil_aw_stall_count;
  logic [31:0] smc_otp_axil_w_stall_count;
  logic [31:0] smc_otp_axil_ar_stall_count;
  logic [31:0] sep_otp_axil_aw_stall_count;
  logic [31:0] sep_otp_axil_w_stall_count;
  logic [31:0] sep_otp_axil_ar_stall_count;

  // JTAG2AXI bridge-port open-request counters: cycles in which AWVALID or
  // ARVALID is high while an earlier accepted AW or AR on the port awaits its
  // B or last R. The cycle of the handshake that closes it does not count.
  logic        smc_axi_xfer_open;
  logic        smc_otp_axil_xfer_open;
  logic        sep_otp_axil_xfer_open;
  logic [31:0] smc_axi_open_request_count;
  logic [31:0] smc_otp_axil_open_request_count;
  logic [31:0] sep_otp_axil_open_request_count;
  logic        smc_axi_xfer_start;
  logic        smc_axi_xfer_end;
  logic        smc_otp_axil_xfer_start;
  logic        smc_otp_axil_xfer_end;
  logic        sep_otp_axil_xfer_start;
  logic        sep_otp_axil_xfer_end;

  // SMC OTP AXI-Lite manager flattened for the shared ocah_axi_vip responder.
  logic [dtp_dv_cfg_pkg::OtpAxilAddrWidth-1:0] smc_otp_axil_awaddr;
  logic [2:0] smc_otp_axil_awprot;
  logic smc_otp_axil_awvalid;
  logic smc_otp_axil_awready;
  logic [dtp_dv_cfg_pkg::OtpAxilDataWidth-1:0] smc_otp_axil_wdata;
  logic [dtp_dv_cfg_pkg::OtpAxilDataWidth/8-1:0] smc_otp_axil_wstrb;
  logic smc_otp_axil_wvalid;
  logic smc_otp_axil_wready;
  logic [1:0] smc_otp_axil_bresp;
  logic smc_otp_axil_bvalid;
  logic smc_otp_axil_bready;
  logic [dtp_dv_cfg_pkg::OtpAxilAddrWidth-1:0] smc_otp_axil_araddr;
  logic [2:0] smc_otp_axil_arprot;
  logic smc_otp_axil_arvalid;
  logic smc_otp_axil_arready;
  logic [dtp_dv_cfg_pkg::OtpAxilDataWidth-1:0] smc_otp_axil_rdata;
  logic [1:0] smc_otp_axil_rresp;
  logic smc_otp_axil_rvalid;
  logic smc_otp_axil_rready;

  // SEP OTP AXI-Lite manager flattened for the TB responder.
  logic [dtp_dv_cfg_pkg::OtpAxilAddrWidth-1:0] sep_otp_axil_awaddr;
  logic [2:0] sep_otp_axil_awprot;
  logic sep_otp_axil_awvalid;
  logic sep_otp_axil_awready;
  logic [dtp_dv_cfg_pkg::OtpAxilDataWidth-1:0] sep_otp_axil_wdata;
  logic [dtp_dv_cfg_pkg::OtpAxilDataWidth/8-1:0] sep_otp_axil_wstrb;
  logic sep_otp_axil_wvalid;
  logic sep_otp_axil_wready;
  logic [1:0] sep_otp_axil_bresp;
  logic sep_otp_axil_bvalid;
  logic sep_otp_axil_bready;
  logic [dtp_dv_cfg_pkg::OtpAxilAddrWidth-1:0] sep_otp_axil_araddr;
  logic [2:0] sep_otp_axil_arprot;
  logic sep_otp_axil_arvalid;
  logic sep_otp_axil_arready;
  logic [dtp_dv_cfg_pkg::OtpAxilDataWidth-1:0] sep_otp_axil_rdata;
  logic [1:0] sep_otp_axil_rresp;
  logic sep_otp_axil_rvalid;
  logic sep_otp_axil_rready;

  // XTRIG AXI-Lite subordinate flattened for the shared ocah_axi_vip master.
  logic [31:0] xtrig_axil_awaddr;
  logic [2:0] xtrig_axil_awprot;
  logic xtrig_axil_awvalid;
  logic xtrig_axil_awready;
  logic [31:0] xtrig_axil_wdata;
  logic [3:0] xtrig_axil_wstrb;
  logic xtrig_axil_wvalid;
  logic xtrig_axil_wready;
  logic [1:0] xtrig_axil_bresp;
  logic xtrig_axil_bvalid;
  logic xtrig_axil_bready;
  logic [31:0] xtrig_axil_araddr;
  logic [2:0] xtrig_axil_arprot;
  logic xtrig_axil_arvalid;
  logic xtrig_axil_arready;
  logic [31:0] xtrig_axil_rdata;
  logic [1:0] xtrig_axil_rresp;
  logic xtrig_axil_rvalid;
  logic xtrig_axil_rready;
  logic [31:0] xtrig_axil_awvalid_count;
  logic [31:0] xtrig_axil_wvalid_count;
  logic [31:0] xtrig_axil_arvalid_count;
  logic [31:0] xtrig_axil_aw_stall_count;
  logic [31:0] xtrig_axil_ar_stall_count;
  logic [31:0] xtrig_axil_w_stall_count;
  // Accepted AWs awaiting their W beat and accepted ARs awaiting their R beat
  // at the XTRIG CSR port. AXI4-Lite pairs the n-th W with the n-th AW, so a
  // W accepted ahead of its AW counts negative.
  int xtrig_axil_aw_open;
  int xtrig_axil_ar_open;
  logic [31:0] xtrig_axil_aw_open_stall_count;
  logic [31:0] xtrig_axil_aw_open_accept_count;
  logic [31:0] xtrig_axil_ar_open_stall_count;
  logic [31:0] xtrig_axil_ar_open_accept_count;
  // Handshakes of the crossbar demux behind the XTRIG CSR port's spill
  // registers: AW, W and AR leave their spill registers there, and B and R
  // enter theirs.
  wire xtrig_dmx_aw_valid = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_aw_valid;
  wire xtrig_dmx_aw_ready = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_aw_ready;
  wire xtrig_dmx_w_valid  = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_w_valid;
  wire xtrig_dmx_w_ready  = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_w_ready;
  wire xtrig_dmx_b_valid  = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_b_valid;
  wire xtrig_dmx_b_ready  = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_b_ready;
  wire xtrig_dmx_ar_valid = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_ar_valid;
  wire xtrig_dmx_ar_ready = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_ar_ready;
  wire xtrig_dmx_r_valid  = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_r_valid;
  wire xtrig_dmx_r_ready  = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.slv_r_ready;
  wire xtrig_dmx_aw_lock  = u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.lock_aw_valid_q;
  wire xtrig_dmx_aw_hs = xtrig_dmx_aw_valid & xtrig_dmx_aw_ready;
  wire xtrig_dmx_w_hs  = xtrig_dmx_w_valid & xtrig_dmx_w_ready;
  wire xtrig_dmx_b_hs  = xtrig_dmx_b_valid & xtrig_dmx_b_ready;
  wire xtrig_dmx_ar_hs = xtrig_dmx_ar_valid & xtrig_dmx_ar_ready;
  wire xtrig_dmx_r_hs  = xtrig_dmx_r_valid & xtrig_dmx_r_ready;
  wire xtrig_port_aw_hs = xtrig_axil_awvalid & xtrig_axil_awready;
  wire xtrig_port_w_hs  = xtrig_axil_wvalid & xtrig_axil_wready;
  wire xtrig_port_b_hs  = xtrig_axil_bvalid & xtrig_axil_bready;
  wire xtrig_port_ar_hs = xtrig_axil_arvalid & xtrig_axil_arready;
  wire xtrig_port_r_hs  = xtrig_axil_rvalid & xtrig_axil_rready;
  // Beats each CSR port spill register holds: those that entered it minus
  // those that left it.
  int xtrig_spill_aw_occ;
  int xtrig_spill_w_occ;
  int xtrig_spill_b_occ;
  int xtrig_spill_ar_occ;
  int xtrig_spill_r_occ;
  // A spill register whose input READY differs from holding fewer than two
  // beats, or whose output VALID differs from holding a beat.
  wire xtrig_spill_err =
      (xtrig_axil_awready != (xtrig_spill_aw_occ < 2))
      || (xtrig_dmx_aw_valid != (xtrig_spill_aw_occ > 0))
      || (xtrig_axil_wready != (xtrig_spill_w_occ < 2))
      || (xtrig_dmx_w_valid != (xtrig_spill_w_occ > 0))
      || (xtrig_dmx_b_ready != (xtrig_spill_b_occ < 2))
      || (xtrig_axil_bvalid != (xtrig_spill_b_occ > 0))
      || (xtrig_axil_arready != (xtrig_spill_ar_occ < 2))
      || (xtrig_dmx_ar_valid != (xtrig_spill_ar_occ > 0))
      || (xtrig_dmx_r_ready != (xtrig_spill_r_occ < 2))
      || (xtrig_axil_rvalid != (xtrig_spill_r_occ > 0));
  // Accepted AWs awaiting their W beat and accepted ARs awaiting their R beat
  // at the demux handshake. The demux queues a locked AW's port selection
  // before its handshake, so a W that passes ahead of its AW counts negative.
  int xtrig_demux_aw_open;
  int xtrig_demux_ar_open;
  logic [31:0] xtrig_axil_spill_err_count;
  logic [31:0] xtrig_axil_w_spill_full_count;
  logic [31:0] xtrig_axil_r_spill_full_count;
  logic [31:0] xtrig_demux_aw_stall_count;
  logic [31:0] xtrig_demux_w_stall_count;
  logic [31:0] xtrig_demux_ar_stall_count;
  logic [31:0] xtrig_demux_aw_open_stall_count;
  logic [31:0] xtrig_demux_aw_open_accept_count;
  logic [31:0] xtrig_demux_ar_open_stall_count;
  logic [31:0] xtrig_demux_ar_open_accept_count;

  // XTRIG CTM and CTP GPIO stimulus and observables, from dtp_xtrig_if.
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0] xtrig_ctm_src_req;
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0] xtrig_ctm_src_ack;
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0] xtrig_ctm_dst_req;
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0] xtrig_ctm_dst_ack;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_out_dout;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_out_dout_en;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_out_din;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_out_din_en;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_in_dout;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_in_dout_en;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_in_din;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_req_in_din_en;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_in_dout;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_in_dout_en;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_in_din;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_in_din_en;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_out_dout;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_out_dout_en;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_out_din;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ack_out_din_en;
  // CT_Req_out shared wires (ocah_open_drain_bus): a private wire per pad
  // with one chiplet driver, or the group wire the pads in
  // xtrig_ctp_wire_group share; the receive pulse of every port.
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_wire_private;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_wire_private_mismatch;
  logic                              xtrig_ctp_wire_group_wire;
  logic                              xtrig_ctp_wire_group_mismatch;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_ct_dst;
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0] xtrig_int_ct_dst;
  // The mode and stretch_mult each internal lane's port core runs with.
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0]       xtrig_int_toggle;
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0][15:0] xtrig_int_stretch;
  // CONFIG.INVERT of every external CTP, from its register field.
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_invert;

  // ------------------------------------------------------------------
  // TB interfaces: both frameworks bind to these instances (SV-UVM through
  // uvm_config_db, cocotb through hierarchical handles).
  // ------------------------------------------------------------------
  dtp_tb_if u_tb_if ();
  dtp_scan_if u_scan_if ();
  dtp_xtrig_if u_xtrig_if ();
  ocah_jtag_if u_jtag_if ();
  ocah_jtag_if u_stap_io_ds_if ();
  ocah_jtag_if u_stap_smc_ds_if ();
  ocah_jtag_if u_stap_sep_ds_if ();
  ocah_jtag_if u_stap_extra0_ds_if ();
  // Active (responder- or initiator-driven) and passive (monitor) AXI
  // instances per bus.
  ocah_axi_if u_smc_otp_slave_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );
  ocah_axi_if u_smc_otp_axil_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );
  ocah_axi_if u_sep_otp_slave_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );
  ocah_axi_if u_sep_otp_axil_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );
  ocah_axi_if u_smc_axi_slave_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );
  ocah_axi_if u_m_axi_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );
  ocah_axi_if u_xtrig_master_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );
  ocah_axi_if u_xtrig_axil_if (
    .aclk(clk_i),
    .aresetn(rst_n_i)
  );

  // ------------------------------------------------------------------
  // Primary JTAG client: pack the raw pins into the TAP-pin struct
  // ------------------------------------------------------------------
  jtag_tap_ctrl_t jtag_ptap_client_tap_ctrl;

  assign jtag_ptap_client_tap_ctrl = '{
        tms:    jtag_tms,
        trst_n: jtag_trst,
        tck:    jtag_tck
    };

  // ------------------------------------------------------------------
  // Scan-chain nets: boundary scan loops scan_in <- scan_out (zero-length
  // passthrough); the extended STAP scan loops the same way or runs
  // through the host segment; each iJTAG host scan chain runs through an
  // instrument stub.
  // ------------------------------------------------------------------
  jtag_scan_ctrl_t jtag_bsr_host_scan_ctrl;
  jtag_scan_ctrl_t jtag_stap_host_scan_ctrl;
  jtag_scan_ctrl_t jtag_dfd_host_scan_ctrl;
  jtag_scan_ctrl_t jtag_dft_secure_host_scan_ctrl;
  jtag_scan_ctrl_t jtag_dft_host_scan_ctrl;
  logic bsr_scan_out;
  logic stap_host_scan_out;
  logic dfd_scan_out;
  logic dfd_scan_in;
  logic dft_secure_scan_out;
  logic dft_secure_scan_in;
  logic dft_scan_out;
  logic dft_scan_in;

  // iJTAG instrument stubs, one per SIB host chain. Distinct widths give
  // every open-SIB subset a unique chain length; each stub captures its own
  // update register, so the value shifted through an open SIB on one scan
  // is the capture of the next. The widths are mirrored in the scan models
  // (env/dtp_ijtag_sib_model.py, dtp_types.svh).
  localparam int unsigned IjtagDftSecureInstrumentWidth = 4;
  localparam int unsigned IjtagDftInstrumentWidth = 5;
  localparam int unsigned IjtagDfdInstrumentWidth = 6;
  logic [IjtagDftSecureInstrumentWidth-1:0] dft_secure_instrument_q;
  logic [IjtagDftInstrumentWidth-1:0] dft_instrument_q;
  logic [IjtagDfdInstrumentWidth-1:0] dfd_instrument_q;

  prim_jtag_scan_reg #(
    .WIDTH    (IjtagDftSecureInstrumentWidth),
    .RESET_VAL('0)
  ) u_dft_secure_instrument (
    .scan_ctrl_i(jtag_dft_secure_host_scan_ctrl),
    .scan_in_i  (dft_secure_scan_out),
    .scan_out_o (dft_secure_scan_in),
    .data_in_i  (dft_secure_instrument_q),
    .data_out_o (dft_secure_instrument_q)
  );

  prim_jtag_scan_reg #(
    .WIDTH    (IjtagDftInstrumentWidth),
    .RESET_VAL('0)
  ) u_dft_instrument (
    .scan_ctrl_i(jtag_dft_host_scan_ctrl),
    .scan_in_i  (dft_scan_out),
    .scan_out_o (dft_scan_in),
    .data_in_i  (dft_instrument_q),
    .data_out_o (dft_instrument_q)
  );

  prim_jtag_scan_reg #(
    .WIDTH    (IjtagDfdInstrumentWidth),
    .RESET_VAL('0)
  ) u_dfd_instrument (
    .scan_ctrl_i(jtag_dfd_host_scan_ctrl),
    .scan_in_i  (dfd_scan_out),
    .scan_out_o (dfd_scan_in),
    .data_in_i  (dfd_instrument_q),
    .data_out_o (dfd_instrument_q)
  );

  // Extended STAP host segment on the gated host scan control, the TDO end
  // of the TAP_3DCR chain while the PTAP 3DCR select is set: it captures
  // its own update register, which resets in Test-Logic-Reset. The width
  // is mirrored in the STAP chain models (env/dtp_stap_3dcr_model.py,
  // dtp_types.svh).
  localparam int unsigned StapHostSegmentWidth = 7;
  logic [StapHostSegmentWidth-1:0] stap_host_segment_q;
  logic stap_host_segment_out;
  logic stap_host_scan_in;

  prim_jtag_scan_reg #(
    .WIDTH    (StapHostSegmentWidth),
    .RESET_VAL('0)
  ) u_stap_host_segment (
    .scan_ctrl_i(jtag_stap_host_scan_ctrl),
    .scan_in_i  (stap_host_scan_out),
    .scan_out_o (stap_host_segment_out),
    .data_in_i  (stap_host_segment_q),
    .data_out_o (stap_host_segment_q)
  );

  assign stap_host_scan_in = u_scan_if.stap_host_seg_en ? stap_host_segment_out
                                                        : stap_host_scan_out;

  // STAP TAP host ports: tdi <- tdo loopback, or the attached downstream
  // TAP's TDO when the port's ds_en is set. Without the TAP, the SMC and SEP
  // host TDI come from dtp_tb_if, so that no expected CPU client TDO is a
  // value the DUT drives.
  jtag_tap_ctrl_t stap_io_tap_ctrl;
  jtag_tap_ctrl_t stap_smc_tap_ctrl;
  jtag_tap_ctrl_t stap_sep_tap_ctrl;
  jtag_tap_ctrl_t stap_extra_tap_ctrl [0:0];
  logic stap_extra_tdo  [0:0];
  logic stap_extra_tdo_oen [0:0];
  logic stap_io_host_tdi;
  logic stap_smc_host_tdi;
  logic stap_sep_host_tdi;
  logic stap_extra_host_tdi [0:0];

  assign jtag_stap_extra0_tdo = stap_extra_tdo[0];
  assign stap_io_host_tdi      = jtag_stap_io_ds_en     ? jtag_stap_io_tdi     : jtag_stap_io_tdo;
  assign stap_extra_host_tdi[0] = jtag_stap_extra0_ds_en ? jtag_stap_extra0_tdi : stap_extra_tdo[0];
  if (dtp_dv_cfg_pkg::JtagEnable) begin : gen_stap_cpu_host_tdi_loopback
    assign stap_smc_host_tdi = jtag_stap_smc_ds_en ? jtag_stap_smc_tdi : jtag_stap_smc_tdo;
    assign stap_sep_host_tdi = jtag_stap_sep_ds_en ? jtag_stap_sep_tdi : jtag_stap_sep_tdo;
  end else begin : gen_stap_cpu_host_tdi_from_tb_if
    assign stap_smc_host_tdi = u_tb_if.stap_smc_host_tdi;
    assign stap_sep_host_tdi = u_tb_if.stap_sep_host_tdi;
  end

  // IC_RESET slice structs: the bench's one `{ovrd, val}` pair per slice
  // (dtp_dv_cfg_pkg), flattened for sampling.
  dtp_dv_cfg_pkg::ic_reset_smc_t jtag_ic_reset_smc;
  dtp_dv_cfg_pkg::ic_reset_sep_t jtag_ic_reset_sep;
  dtp_dv_cfg_pkg::ic_reset_ext_t jtag_ic_reset_ext;
  sep_lifecycle_ctrl_pkg::dbg_disable_t dbg_disable;

  // The IC_RESET slices of the external JTAG block, from dtp_tb_if.
  dtp_dv_cfg_pkg::ic_reset_smc_t ext_jtag_ic_reset_smc;
  dtp_dv_cfg_pkg::ic_reset_sep_t ext_jtag_ic_reset_sep;

  // The extra0 STAP nets, the one-bit IC_RESET nets and the 2-bit slices that
  // drive m_axi_bid and m_axi_rid fix these values.
  if (dtp_dv_cfg_pkg::NumExtraStaps != 1 || dtp_dv_cfg_pkg::NumSmcIcReset != 1
      || dtp_dv_cfg_pkg::NumSepIcReset != 1 || dtp_dv_cfg_pkg::NumExtIcReset != 1
      || dtp_dv_cfg_pkg::SmcAxiIdWidth != 2)
  begin : gen_fixed_cfg_check
    $fatal(1, "tb_top wires one extra STAP, one-bit IC_RESET slices and a 2-bit SMC fabric ID");
  end

  assign jtag_bsr_select     = jtag_bsr_host_scan_ctrl.select;
  assign jtag_bsr_shift_en   = jtag_bsr_host_scan_ctrl.shift_en;
  assign jtag_bsr_capture_en = jtag_bsr_host_scan_ctrl.capture_en;
  assign jtag_bsr_update_en  = jtag_bsr_host_scan_ctrl.update_en;
  assign jtag_bsr_run_test_idle    = jtag_bsr_host_scan_ctrl.run_test_idle;
  assign jtag_bsr_test_logic_reset = jtag_bsr_host_scan_ctrl.test_logic_reset;
  assign jtag_bsr_runbist          = jtag_bsr_host_scan_ctrl.runbist;
  assign jtag_bsr_chrst_n          = jtag_bsr_host_scan_ctrl.chrst_n;
  assign jtag_bsr_rst_n            = jtag_bsr_host_scan_ctrl.rst_n;
  assign jtag_dft_secure_select     = jtag_dft_secure_host_scan_ctrl.select;
  assign jtag_dft_secure_shift_en   = jtag_dft_secure_host_scan_ctrl.shift_en;
  assign jtag_dft_secure_capture_en = jtag_dft_secure_host_scan_ctrl.capture_en;
  assign jtag_dft_secure_update_en  = jtag_dft_secure_host_scan_ctrl.update_en;
  assign jtag_dft_select     = jtag_dft_host_scan_ctrl.select;
  assign jtag_dft_shift_en   = jtag_dft_host_scan_ctrl.shift_en;
  assign jtag_dft_capture_en = jtag_dft_host_scan_ctrl.capture_en;
  assign jtag_dft_update_en  = jtag_dft_host_scan_ctrl.update_en;
  assign jtag_dft_run_test_idle    = jtag_dft_host_scan_ctrl.run_test_idle;
  assign jtag_dft_test_logic_reset = jtag_dft_host_scan_ctrl.test_logic_reset;
  assign jtag_dft_runbist          = jtag_dft_host_scan_ctrl.runbist;
  assign jtag_dfd_select     = jtag_dfd_host_scan_ctrl.select;
  assign jtag_dfd_shift_en   = jtag_dfd_host_scan_ctrl.shift_en;
  assign jtag_dfd_capture_en = jtag_dfd_host_scan_ctrl.capture_en;
  assign jtag_dfd_update_en  = jtag_dfd_host_scan_ctrl.update_en;
  assign jtag_stap_host_select     = jtag_stap_host_scan_ctrl.select;
  assign jtag_stap_host_shift_en   = jtag_stap_host_scan_ctrl.shift_en;
  assign jtag_stap_host_capture_en = jtag_stap_host_scan_ctrl.capture_en;
  assign jtag_stap_host_update_en  = jtag_stap_host_scan_ctrl.update_en;
  assign jtag_stap_io_tms     = stap_io_tap_ctrl.tms;
  assign jtag_stap_io_tck     = stap_io_tap_ctrl.tck;
  assign jtag_stap_io_trst_n  = stap_io_tap_ctrl.trst_n;
  assign jtag_stap_smc_tms    = stap_smc_tap_ctrl.tms;
  assign jtag_stap_smc_tck    = stap_smc_tap_ctrl.tck;
  assign jtag_stap_smc_trst_n = stap_smc_tap_ctrl.trst_n;
  assign jtag_stap_sep_tms    = stap_sep_tap_ctrl.tms;
  assign jtag_stap_sep_tck    = stap_sep_tap_ctrl.tck;
  assign jtag_stap_sep_trst_n = stap_sep_tap_ctrl.trst_n;
  assign jtag_stap_extra0_tms    = stap_extra_tap_ctrl[0].tms;
  assign jtag_stap_extra0_tck    = stap_extra_tap_ctrl[0].tck;
  assign jtag_stap_extra0_trst_n = stap_extra_tap_ctrl[0].trst_n;
  assign jtag_stap_extra0_tdo_oen = stap_extra_tdo_oen[0];
  assign jtag_ic_reset_smc_ovrd   = jtag_ic_reset_smc.ovrd;
  assign jtag_ic_reset_smc_ctrl_n = jtag_ic_reset_smc.val;
  assign jtag_ic_reset_sep_ovrd   = jtag_ic_reset_sep.ovrd;
  assign jtag_ic_reset_sep_ctrl_n = jtag_ic_reset_sep.val;
  assign jtag_ic_reset_ext_ovrd   = jtag_ic_reset_ext.ovrd;
  assign jtag_ic_reset_ext_ctrl_n = jtag_ic_reset_ext.val;

  // ------------------------------------------------------------------
  // SMC fabric debug AXI4 manager: struct <-> flat-signal adapter so the
  // JTAG2AXI bridge talks to the shared AXI responder on u_smc_axi_slave_if.
  // The bridge types and widths are the bench configuration's.
  // ------------------------------------------------------------------
  dtp_dv_cfg_pkg::smc_axi_req_t   axi_smc_dbg_req;
  dtp_dv_cfg_pkg::smc_axi_resp_t  axi_smc_dbg_resp;
  dtp_dv_cfg_pkg::otp_axil_req_t  axil_smc_otp_jtag_req;
  dtp_dv_cfg_pkg::otp_axil_resp_t axil_smc_otp_jtag_resp;
  dtp_dv_cfg_pkg::otp_axil_req_t  axil_sep_otp_jtag_req;
  dtp_dv_cfg_pkg::otp_axil_resp_t axil_sep_otp_jtag_resp;
  // AxSIZE of every OTP AXI-Lite beat: the full data width.
  localparam logic [2:0] OtpAxilBeatSize = 3'($clog2(dtp_dv_cfg_pkg::OtpAxilDataWidth / 8));
  dtp_axil_32_32_req_t            axil_xtrig_req;
  dtp_axil_32_32_resp_t           axil_xtrig_resp;

  // Write address channel
  logic [dtp_dv_cfg_pkg::SmcAxiIdWidth-1:0] m_axi_awid;
  logic [dtp_dv_cfg_pkg::SmcAxiAddrWidth-1:0] m_axi_awaddr;
  logic [7:0]   m_axi_awlen;
  logic [2:0]   m_axi_awsize;
  logic [1:0]   m_axi_awburst;
  logic         m_axi_awlock;
  logic [3:0]   m_axi_awcache;
  logic [2:0]   m_axi_awprot;
  logic [3:0]   m_axi_awqos;
  logic [3:0]   m_axi_awregion;
  logic [dtp_dv_cfg_pkg::SmcAxiUserWidth-1:0] m_axi_awuser;
  logic         m_axi_awvalid;
  logic         m_axi_awready;
  // Write data channel
  logic [dtp_dv_cfg_pkg::SmcAxiDataWidth-1:0] m_axi_wdata;
  logic [dtp_dv_cfg_pkg::SmcAxiDataWidth/8-1:0] m_axi_wstrb;
  logic         m_axi_wlast;
  logic [dtp_dv_cfg_pkg::SmcAxiUserWidth-1:0] m_axi_wuser;
  logic         m_axi_wvalid;
  logic         m_axi_wready;
  // Write response channel
  logic [dtp_dv_cfg_pkg::SmcAxiIdWidth-1:0] m_axi_bid;
  logic [1:0]   m_axi_bresp;
  logic [dtp_dv_cfg_pkg::SmcAxiUserWidth-1:0] m_axi_buser;
  logic         m_axi_bvalid;
  logic         m_axi_bready;
  // Read address channel
  logic [dtp_dv_cfg_pkg::SmcAxiIdWidth-1:0] m_axi_arid;
  logic [dtp_dv_cfg_pkg::SmcAxiAddrWidth-1:0] m_axi_araddr;
  logic [7:0]   m_axi_arlen;
  logic [2:0]   m_axi_arsize;
  logic [1:0]   m_axi_arburst;
  logic         m_axi_arlock;
  logic [3:0]   m_axi_arcache;
  logic [2:0]   m_axi_arprot;
  logic [3:0]   m_axi_arqos;
  logic [3:0]   m_axi_arregion;
  logic [dtp_dv_cfg_pkg::SmcAxiUserWidth-1:0] m_axi_aruser;
  logic         m_axi_arvalid;
  logic         m_axi_arready;
  // Read data channel
  logic [dtp_dv_cfg_pkg::SmcAxiIdWidth-1:0] m_axi_rid;
  logic [dtp_dv_cfg_pkg::SmcAxiDataWidth-1:0] m_axi_rdata;
  logic [1:0]   m_axi_rresp;
  logic         m_axi_rlast;
  logic [dtp_dv_cfg_pkg::SmcAxiUserWidth-1:0] m_axi_ruser;
  logic         m_axi_rvalid;
  logic         m_axi_rready;

  // DUT req struct -> flat master outputs
  assign m_axi_awid     = axi_smc_dbg_req.aw.id;
  assign m_axi_awaddr   = axi_smc_dbg_req.aw.addr;
  assign m_axi_awlen    = axi_smc_dbg_req.aw.len;
  assign m_axi_awsize   = axi_smc_dbg_req.aw.size;
  assign m_axi_awburst  = axi_smc_dbg_req.aw.burst;
  assign m_axi_awlock   = axi_smc_dbg_req.aw.lock;
  assign m_axi_awcache  = axi_smc_dbg_req.aw.cache;
  assign m_axi_awprot   = axi_smc_dbg_req.aw.prot;
  assign m_axi_awqos    = axi_smc_dbg_req.aw.qos;
  assign m_axi_awregion = axi_smc_dbg_req.aw.region;
  assign m_axi_awuser   = axi_smc_dbg_req.aw.user;
  assign m_axi_awvalid  = axi_smc_dbg_req.aw_valid;
  assign m_axi_wdata    = axi_smc_dbg_req.w.data;
  assign m_axi_wstrb    = axi_smc_dbg_req.w.strb;
  assign m_axi_wlast    = axi_smc_dbg_req.w.last;
  assign m_axi_wuser    = axi_smc_dbg_req.w.user;
  assign m_axi_wvalid   = axi_smc_dbg_req.w_valid;
  assign m_axi_bready   = axi_smc_dbg_req.b_ready;
  assign m_axi_arid     = axi_smc_dbg_req.ar.id;
  assign m_axi_araddr   = axi_smc_dbg_req.ar.addr;
  assign m_axi_arlen    = axi_smc_dbg_req.ar.len;
  assign m_axi_arsize   = axi_smc_dbg_req.ar.size;
  assign m_axi_arburst  = axi_smc_dbg_req.ar.burst;
  assign m_axi_arlock   = axi_smc_dbg_req.ar.lock;
  assign m_axi_arcache  = axi_smc_dbg_req.ar.cache;
  assign m_axi_arprot   = axi_smc_dbg_req.ar.prot;
  assign m_axi_arqos    = axi_smc_dbg_req.ar.qos;
  assign m_axi_arregion = axi_smc_dbg_req.ar.region;
  assign m_axi_aruser   = axi_smc_dbg_req.ar.user;
  assign m_axi_arvalid  = axi_smc_dbg_req.ar_valid;
  assign m_axi_rready   = axi_smc_dbg_req.r_ready;

  always_ff @(posedge clk_i or negedge rst_n_i) begin
    if (!rst_n_i) begin
      smc_axi_awvalid_count <= '0;
      smc_axi_wvalid_count  <= '0;
      smc_axi_arvalid_count <= '0;
      smc_axi_aw_stall_count <= '0;
      smc_axi_w_stall_count  <= '0;
      smc_axi_ar_stall_count <= '0;
    end else begin
      smc_axi_awvalid_count <= smc_axi_awvalid_count + {31'b0, m_axi_awvalid};
      smc_axi_wvalid_count  <= smc_axi_wvalid_count + {31'b0, m_axi_wvalid};
      smc_axi_arvalid_count <= smc_axi_arvalid_count + {31'b0, m_axi_arvalid};
      smc_axi_aw_stall_count <= smc_axi_aw_stall_count +
                {31'b0, u_tb_if.axi_sva_en & m_axi_awvalid & ~m_axi_awready};
      smc_axi_w_stall_count <= smc_axi_w_stall_count +
                {31'b0, u_tb_if.axi_sva_en & m_axi_wvalid & ~m_axi_wready};
      smc_axi_ar_stall_count <= smc_axi_ar_stall_count +
                {31'b0, u_tb_if.axi_sva_en & m_axi_arvalid & ~m_axi_arready};
    end
  end

  assign smc_axi_xfer_start = (m_axi_awvalid & m_axi_awready) | (m_axi_arvalid & m_axi_arready);
  assign smc_axi_xfer_end = (m_axi_bvalid & m_axi_bready) |
      (m_axi_rvalid & m_axi_rready & m_axi_rlast);
  assign smc_otp_axil_xfer_start = (smc_otp_axil_awvalid & smc_otp_axil_awready) |
      (smc_otp_axil_arvalid & smc_otp_axil_arready);
  assign smc_otp_axil_xfer_end = (smc_otp_axil_bvalid & smc_otp_axil_bready) |
      (smc_otp_axil_rvalid & smc_otp_axil_rready);
  assign sep_otp_axil_xfer_start = (sep_otp_axil_awvalid & sep_otp_axil_awready) |
      (sep_otp_axil_arvalid & sep_otp_axil_arready);
  assign sep_otp_axil_xfer_end = (sep_otp_axil_bvalid & sep_otp_axil_bready) |
      (sep_otp_axil_rvalid & sep_otp_axil_rready);

  always_ff @(posedge clk_i or negedge rst_n_i) begin
    if (!rst_n_i) begin
      smc_axi_xfer_open               <= 1'b0;
      smc_otp_axil_xfer_open          <= 1'b0;
      sep_otp_axil_xfer_open          <= 1'b0;
      smc_axi_open_request_count      <= '0;
      smc_otp_axil_open_request_count <= '0;
      sep_otp_axil_open_request_count <= '0;
    end else begin
      if (smc_axi_xfer_start) smc_axi_xfer_open <= 1'b1;
      else if (smc_axi_xfer_end) smc_axi_xfer_open <= 1'b0;
      if (smc_otp_axil_xfer_start) smc_otp_axil_xfer_open <= 1'b1;
      else if (smc_otp_axil_xfer_end) smc_otp_axil_xfer_open <= 1'b0;
      if (sep_otp_axil_xfer_start) sep_otp_axil_xfer_open <= 1'b1;
      else if (sep_otp_axil_xfer_end) sep_otp_axil_xfer_open <= 1'b0;
      smc_axi_open_request_count <= smc_axi_open_request_count +
          {31'b0, smc_axi_xfer_open & ~smc_axi_xfer_end & (m_axi_awvalid | m_axi_arvalid)};
      smc_otp_axil_open_request_count <= smc_otp_axil_open_request_count +
          {31'b0, smc_otp_axil_xfer_open & ~smc_otp_axil_xfer_end &
           (smc_otp_axil_awvalid | smc_otp_axil_arvalid)};
      sep_otp_axil_open_request_count <= sep_otp_axil_open_request_count +
          {31'b0, sep_otp_axil_xfer_open & ~sep_otp_axil_xfer_end &
           (sep_otp_axil_awvalid | sep_otp_axil_arvalid)};
    end
  end

  always_ff @(posedge clk_i or negedge rst_n_i) begin
    if (!rst_n_i) begin
      smc_axi_bvalid_count      <= '0;
      smc_axi_rvalid_count      <= '0;
      smc_otp_axil_bvalid_count <= '0;
      smc_otp_axil_rvalid_count <= '0;
      sep_otp_axil_bvalid_count <= '0;
      sep_otp_axil_rvalid_count <= '0;
    end else begin
      smc_axi_bvalid_count      <= smc_axi_bvalid_count + {31'b0, m_axi_bvalid};
      smc_axi_rvalid_count      <= smc_axi_rvalid_count + {31'b0, m_axi_rvalid};
      smc_otp_axil_bvalid_count <= smc_otp_axil_bvalid_count + {31'b0, smc_otp_axil_bvalid};
      smc_otp_axil_rvalid_count <= smc_otp_axil_rvalid_count + {31'b0, smc_otp_axil_rvalid};
      sep_otp_axil_bvalid_count <= sep_otp_axil_bvalid_count + {31'b0, sep_otp_axil_bvalid};
      sep_otp_axil_rvalid_count <= sep_otp_axil_rvalid_count + {31'b0, sep_otp_axil_rvalid};
    end
  end

  // Reset-assertion counters: observables the scoreboard predictors
  // re-baseline on (CSR shadow, TAP instruction) without an edge wait in
  // class code, assigned into dtp_tb_if in this core for both realizations.
  logic [31:0] sys_rst_assert_count = '0;
  logic [31:0] por_assert_count     = '0;
  always @(negedge rst_n_i) sys_rst_assert_count <= sys_rst_assert_count + 32'd1;
  always @(negedge pwr_on_rst_ni) por_assert_count <= por_assert_count + 32'd1;

  // Times that TRST and the power-on reset became 0 together.
  logic        trst_por_both_low;
  logic [31:0] trst_por_overlap_count = '0;
  assign trst_por_both_low = (jtag_trst === 1'b0) && (pwr_on_rst_ni === 1'b0);
  always @(posedge trst_por_both_low) trst_por_overlap_count <= trst_por_overlap_count + 32'd1;

  // stop_clks change counters while rst_n_i is high: every change, and the
  // changes at a time other than the latest clk_i rising edge. The rise time
  // takes a blocking assignment when the edge triggers, so a change that
  // edge's nonblocking update applies compares equal.
  realtime clk_i_rise_time = 0.0;
  logic [31:0] stop_clks_change_count   = '0;
  logic [31:0] stop_clks_off_edge_count = '0;
  always @(posedge clk_i) clk_i_rise_time = $realtime;
  always @(posedge stop_clks or negedge stop_clks) begin
    if (rst_n_i === 1'b1) begin
      stop_clks_change_count <= stop_clks_change_count + 32'd1;
      if ($realtime != clk_i_rise_time)
        stop_clks_off_edge_count <= stop_clks_off_edge_count + 32'd1;
    end
  end

  // JTAG2AXI bridge reset: every bridge synchronizes scan_rst_ni while
  // test_en_i is 1 and rst_n_i otherwise, into clk_i and into TCK. Per bridge
  // (bit order as dtp_tb_if.j2a_b_hold), from its tdr2axi: the two
  // synchronized resets, the rising edges of each one's clock with j2a_rst_n
  // high and that reset low, counted from the last fall of j2a_rst_n to that
  // reset's rise, and the changes no reset rule allows. The edge counters
  // take blocking assignments when the edge triggers, so they count the edge
  // whose nonblocking update releases a synchronizer. The rule checks read
  // the DUT's reset inputs, which change before anything derived from them.
  logic        j2a_rst_n;
  logic [31:0] j2a_rst_assert_count = '0;
  logic [2:0]  j2a_arst_clk_n;
  logic [2:0]  j2a_arst_tck_n;
  logic [2:0]  j2a_tck;
  assign j2a_rst_n = u_tb_if.test_en ? u_tb_if.scan_rst_n : rst_n_i;
  always @(negedge j2a_rst_n) j2a_rst_assert_count <= j2a_rst_assert_count + 32'd1;
  // The bridges sit in the PTAP, or in the DTP when the build has no TAP. Both
  // scopes use the same generate and instance names below them.
`ifdef DTP_JTAG_DISABLED
`define DTP_TB_BRIDGE_SCOPE u_dut.gen_no_jtag
`else
`define DTP_TB_BRIDGE_SCOPE u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap
`endif
  assign j2a_arst_clk_n = {
    `DTP_TB_BRIDGE_SCOPE.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.arst_clk_n,
    `DTP_TB_BRIDGE_SCOPE.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.arst_clk_n,
    `DTP_TB_BRIDGE_SCOPE.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.arst_clk_n
  };
  assign j2a_arst_tck_n = {
    `DTP_TB_BRIDGE_SCOPE.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.arst_tck_n,
    `DTP_TB_BRIDGE_SCOPE.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.arst_tck_n,
    `DTP_TB_BRIDGE_SCOPE.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.arst_tck_n
  };
  assign j2a_tck = {
    `DTP_TB_BRIDGE_SCOPE.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.i_tck,
    `DTP_TB_BRIDGE_SCOPE.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.i_tck,
    `DTP_TB_BRIDGE_SCOPE.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.i_tck
  };
`undef DTP_TB_BRIDGE_SCOPE
  logic [31:0] j2a_tck_rise_count = '0;
  always @(posedge j2a_tck[0]) j2a_tck_rise_count <= j2a_tck_rise_count + 32'd1;
  for (genvar b = 0; b < 3; b++) begin : g_j2a_release
    logic [31:0] clk_edges     = '0;
    logic [31:0] tck_edges     = '0;
    logic [31:0] clk_fall_edge = '0;
    logic [31:0] tck_fall_edge = '0;
    logic [31:0] clk_fall_errs = '0;
    logic [31:0] tck_fall_errs = '0;
    logic [31:0] clk_rise_errs = '0;
    logic [31:0] tck_rise_errs = '0;
    logic [7:0]  clk_release_edges = '0;
    logic [7:0]  tck_release_edges = '0;
    realtime     tck_rise_time     = 0.0;
    always @(posedge clk_i) begin
      if (j2a_rst_n === 1'b1 && j2a_arst_clk_n[b] === 1'b0) clk_edges = clk_edges + 32'd1;
    end
    always @(posedge j2a_tck[b]) begin
      tck_rise_time = $realtime;
      if (j2a_rst_n === 1'b1 && j2a_arst_tck_n[b] === 1'b0) tck_edges = tck_edges + 32'd1;
    end
    // A reset that returns before a synchronizer releases restarts its count.
    always @(negedge j2a_rst_n) begin
      clk_fall_edge = clk_edges;
      tck_fall_edge = tck_edges;
    end
    always @(negedge j2a_arst_clk_n[b]) begin
      clk_fall_edge = clk_edges;
      if ((u_tb_if.test_en ? u_tb_if.scan_rst_n : rst_n_i) === 1'b1)
        clk_fall_errs = clk_fall_errs + 32'd1;
    end
    always @(negedge j2a_arst_tck_n[b]) begin
      tck_fall_edge = tck_edges;
      if ((u_tb_if.test_en ? u_tb_if.scan_rst_n : rst_n_i) === 1'b1)
        tck_fall_errs = tck_fall_errs + 32'd1;
    end
    always @(posedge j2a_arst_clk_n[b]) begin
      clk_release_edges = 8'(clk_edges - clk_fall_edge);
      if (!u_tb_if.test_en && (rst_n_i !== 1'b1 || $realtime != clk_i_rise_time))
        clk_rise_errs = clk_rise_errs + 32'd1;
    end
    always @(posedge j2a_arst_tck_n[b]) begin
      tck_release_edges = 8'(tck_edges - tck_fall_edge);
      if (!u_tb_if.test_en && (rst_n_i !== 1'b1 || $realtime != tck_rise_time))
        tck_rise_errs = tck_rise_errs + 32'd1;
    end
  end

  // Flat responder outputs -> DUT resp struct
  always_comb begin
    axi_smc_dbg_resp          = '{default: '0};
    axi_smc_dbg_resp.aw_ready = m_axi_awready;
    axi_smc_dbg_resp.w_ready  = m_axi_wready;
    axi_smc_dbg_resp.b_valid  = m_axi_bvalid;
    axi_smc_dbg_resp.b.id     = m_axi_bid;
    axi_smc_dbg_resp.b.resp   = m_axi_bresp;
    axi_smc_dbg_resp.b.user   = m_axi_buser;
    axi_smc_dbg_resp.ar_ready = m_axi_arready;
    axi_smc_dbg_resp.r_valid  = m_axi_rvalid;
    axi_smc_dbg_resp.r.id     = m_axi_rid;
    axi_smc_dbg_resp.r.data   = m_axi_rdata;
    axi_smc_dbg_resp.r.resp   = m_axi_rresp;
    axi_smc_dbg_resp.r.last   = m_axi_rlast;
    axi_smc_dbg_resp.r.user   = m_axi_ruser;
  end

  // ------------------------------------------------------------------
  // OTP debug AXI-Lite managers: struct <-> flat-signal adapters.
  // Both bridges use 32-bit address/data AXI-Lite channels.
  // ------------------------------------------------------------------
  assign smc_otp_axil_awaddr  = axil_smc_otp_jtag_req.aw.addr;
  assign smc_otp_axil_awprot  = axil_smc_otp_jtag_req.aw.prot;
  assign smc_otp_axil_awvalid = axil_smc_otp_jtag_req.aw_valid;
  assign smc_otp_axil_wdata   = axil_smc_otp_jtag_req.w.data;
  assign smc_otp_axil_wstrb   = axil_smc_otp_jtag_req.w.strb;
  assign smc_otp_axil_wvalid  = axil_smc_otp_jtag_req.w_valid;
  assign smc_otp_axil_bready  = axil_smc_otp_jtag_req.b_ready;
  assign smc_otp_axil_araddr  = axil_smc_otp_jtag_req.ar.addr;
  assign smc_otp_axil_arprot  = axil_smc_otp_jtag_req.ar.prot;
  assign smc_otp_axil_arvalid = axil_smc_otp_jtag_req.ar_valid;
  assign smc_otp_axil_rready  = axil_smc_otp_jtag_req.r_ready;

  assign sep_otp_axil_awaddr  = axil_sep_otp_jtag_req.aw.addr;
  assign sep_otp_axil_awprot  = axil_sep_otp_jtag_req.aw.prot;
  assign sep_otp_axil_awvalid = axil_sep_otp_jtag_req.aw_valid;
  assign sep_otp_axil_wdata   = axil_sep_otp_jtag_req.w.data;
  assign sep_otp_axil_wstrb   = axil_sep_otp_jtag_req.w.strb;
  assign sep_otp_axil_wvalid  = axil_sep_otp_jtag_req.w_valid;
  assign sep_otp_axil_bready  = axil_sep_otp_jtag_req.b_ready;
  assign sep_otp_axil_araddr  = axil_sep_otp_jtag_req.ar.addr;
  assign sep_otp_axil_arprot  = axil_sep_otp_jtag_req.ar.prot;
  assign sep_otp_axil_arvalid = axil_sep_otp_jtag_req.ar_valid;
  assign sep_otp_axil_rready  = axil_sep_otp_jtag_req.r_ready;

  always_comb begin
    axil_smc_otp_jtag_resp          = '{default: '0};
    axil_smc_otp_jtag_resp.aw_ready = smc_otp_axil_awready;
    axil_smc_otp_jtag_resp.w_ready  = smc_otp_axil_wready;
    axil_smc_otp_jtag_resp.b_valid  = smc_otp_axil_bvalid;
    axil_smc_otp_jtag_resp.b.resp   = smc_otp_axil_bresp;
    axil_smc_otp_jtag_resp.ar_ready = smc_otp_axil_arready;
    axil_smc_otp_jtag_resp.r_valid  = smc_otp_axil_rvalid;
    axil_smc_otp_jtag_resp.r.data   = smc_otp_axil_rdata;
    axil_smc_otp_jtag_resp.r.resp   = smc_otp_axil_rresp;

    axil_sep_otp_jtag_resp          = '{default: '0};
    axil_sep_otp_jtag_resp.aw_ready = sep_otp_axil_awready;
    axil_sep_otp_jtag_resp.w_ready  = sep_otp_axil_wready;
    axil_sep_otp_jtag_resp.b_valid  = sep_otp_axil_bvalid;
    axil_sep_otp_jtag_resp.b.resp   = sep_otp_axil_bresp;
    axil_sep_otp_jtag_resp.ar_ready = sep_otp_axil_arready;
    axil_sep_otp_jtag_resp.r_valid  = sep_otp_axil_rvalid;
    axil_sep_otp_jtag_resp.r.data   = sep_otp_axil_rdata;
    axil_sep_otp_jtag_resp.r.resp   = sep_otp_axil_rresp;
  end

  // XTRIG CSR AXI-Lite subordinate: the request signals the shared AXI-Lite
  // master drives on u_xtrig_master_if -> DUT req struct; the response struct
  // is flattened below.
  always_comb begin
    axil_xtrig_req          = '{default: '0};
    axil_xtrig_req.aw.addr  = xtrig_axil_awaddr;
    axil_xtrig_req.aw.prot  = xtrig_axil_awprot;
    axil_xtrig_req.aw_valid = xtrig_axil_awvalid;
    axil_xtrig_req.w.data   = xtrig_axil_wdata;
    axil_xtrig_req.w.strb   = xtrig_axil_wstrb;
    axil_xtrig_req.w_valid  = xtrig_axil_wvalid;
    axil_xtrig_req.b_ready  = xtrig_axil_bready;
    axil_xtrig_req.ar.addr  = xtrig_axil_araddr;
    axil_xtrig_req.ar.prot  = xtrig_axil_arprot;
    axil_xtrig_req.ar_valid = xtrig_axil_arvalid;
    axil_xtrig_req.r_ready  = xtrig_axil_rready;
  end

  assign xtrig_axil_awready = axil_xtrig_resp.aw_ready;
  assign xtrig_axil_wready  = axil_xtrig_resp.w_ready;
  assign xtrig_axil_bvalid  = axil_xtrig_resp.b_valid;
  assign xtrig_axil_bresp   = axil_xtrig_resp.b.resp;
  assign xtrig_axil_arready = axil_xtrig_resp.ar_ready;
  assign xtrig_axil_rvalid  = axil_xtrig_resp.r_valid;
  assign xtrig_axil_rdata   = axil_xtrig_resp.r.data;
  assign xtrig_axil_rresp   = axil_xtrig_resp.r.resp;

  always_ff @(posedge clk_i or negedge rst_n_i) begin
    if (!rst_n_i) begin
      smc_otp_axil_awvalid_count <= '0;
      smc_otp_axil_wvalid_count  <= '0;
      smc_otp_axil_arvalid_count <= '0;
      sep_otp_axil_awvalid_count <= '0;
      sep_otp_axil_wvalid_count  <= '0;
      sep_otp_axil_arvalid_count <= '0;
      smc_otp_axil_aw_stall_count <= '0;
      smc_otp_axil_w_stall_count  <= '0;
      smc_otp_axil_ar_stall_count <= '0;
      sep_otp_axil_aw_stall_count <= '0;
      sep_otp_axil_w_stall_count  <= '0;
      sep_otp_axil_ar_stall_count <= '0;
      xtrig_axil_awvalid_count   <= '0;
      xtrig_axil_wvalid_count    <= '0;
      xtrig_axil_arvalid_count   <= '0;
      xtrig_axil_aw_stall_count  <= '0;
      xtrig_axil_ar_stall_count  <= '0;
      xtrig_axil_w_stall_count   <= '0;
      xtrig_axil_aw_open         <= 0;
      xtrig_axil_ar_open         <= 0;
      xtrig_axil_aw_open_stall_count  <= '0;
      xtrig_axil_aw_open_accept_count <= '0;
      xtrig_axil_ar_open_stall_count  <= '0;
      xtrig_axil_ar_open_accept_count <= '0;
      xtrig_spill_aw_occ <= 0;
      xtrig_spill_w_occ  <= 0;
      xtrig_spill_b_occ  <= 0;
      xtrig_spill_ar_occ <= 0;
      xtrig_spill_r_occ  <= 0;
      xtrig_demux_aw_open <= 0;
      xtrig_demux_ar_open <= 0;
      xtrig_axil_spill_err_count <= '0;
      xtrig_axil_w_spill_full_count <= '0;
      xtrig_axil_r_spill_full_count <= '0;
      xtrig_demux_aw_stall_count <= '0;
      xtrig_demux_w_stall_count  <= '0;
      xtrig_demux_ar_stall_count <= '0;
      xtrig_demux_aw_open_stall_count  <= '0;
      xtrig_demux_aw_open_accept_count <= '0;
      xtrig_demux_ar_open_stall_count  <= '0;
      xtrig_demux_ar_open_accept_count <= '0;
    end else begin
      smc_otp_axil_awvalid_count <=
                smc_otp_axil_awvalid_count + {31'b0, smc_otp_axil_awvalid};
      smc_otp_axil_wvalid_count <=
                smc_otp_axil_wvalid_count + {31'b0, smc_otp_axil_wvalid};
      smc_otp_axil_arvalid_count <=
                smc_otp_axil_arvalid_count + {31'b0, smc_otp_axil_arvalid};
      sep_otp_axil_awvalid_count <=
                sep_otp_axil_awvalid_count + {31'b0, sep_otp_axil_awvalid};
      sep_otp_axil_wvalid_count <=
                sep_otp_axil_wvalid_count + {31'b0, sep_otp_axil_wvalid};
      sep_otp_axil_arvalid_count <=
                sep_otp_axil_arvalid_count + {31'b0, sep_otp_axil_arvalid};
      smc_otp_axil_aw_stall_count <= smc_otp_axil_aw_stall_count +
                {31'b0, u_tb_if.axi_sva_en & smc_otp_axil_awvalid & ~smc_otp_axil_awready};
      smc_otp_axil_w_stall_count <= smc_otp_axil_w_stall_count +
                {31'b0, u_tb_if.axi_sva_en & smc_otp_axil_wvalid & ~smc_otp_axil_wready};
      smc_otp_axil_ar_stall_count <= smc_otp_axil_ar_stall_count +
                {31'b0, u_tb_if.axi_sva_en & smc_otp_axil_arvalid & ~smc_otp_axil_arready};
      sep_otp_axil_aw_stall_count <= sep_otp_axil_aw_stall_count +
                {31'b0, u_tb_if.axi_sva_en & sep_otp_axil_awvalid & ~sep_otp_axil_awready};
      sep_otp_axil_w_stall_count <= sep_otp_axil_w_stall_count +
                {31'b0, u_tb_if.axi_sva_en & sep_otp_axil_wvalid & ~sep_otp_axil_wready};
      sep_otp_axil_ar_stall_count <= sep_otp_axil_ar_stall_count +
                {31'b0, u_tb_if.axi_sva_en & sep_otp_axil_arvalid & ~sep_otp_axil_arready};
      xtrig_axil_awvalid_count <=
                xtrig_axil_awvalid_count + {31'b0, xtrig_axil_awvalid};
      xtrig_axil_wvalid_count <=
                xtrig_axil_wvalid_count + {31'b0, xtrig_axil_wvalid};
      xtrig_axil_arvalid_count <=
                xtrig_axil_arvalid_count + {31'b0, xtrig_axil_arvalid};
      xtrig_axil_aw_stall_count <=
                xtrig_axil_aw_stall_count + {31'b0, xtrig_axil_awvalid & ~xtrig_axil_awready};
      xtrig_axil_ar_stall_count <=
                xtrig_axil_ar_stall_count + {31'b0, xtrig_axil_arvalid & ~xtrig_axil_arready};
      xtrig_axil_w_stall_count <=
                xtrig_axil_w_stall_count + {31'b0, xtrig_axil_wvalid & ~xtrig_axil_wready};
      xtrig_axil_aw_open <= xtrig_axil_aw_open + int'(xtrig_axil_awvalid & xtrig_axil_awready)
                - int'(xtrig_axil_wvalid & xtrig_axil_wready);
      xtrig_axil_ar_open <= xtrig_axil_ar_open + int'(xtrig_axil_arvalid & xtrig_axil_arready)
                - int'(xtrig_axil_rvalid & xtrig_axil_rready);
      xtrig_axil_aw_open_stall_count <= xtrig_axil_aw_open_stall_count
                + {31'b0, xtrig_axil_awvalid & ~xtrig_axil_awready & (xtrig_axil_aw_open > 0)};
      xtrig_axil_aw_open_accept_count <= xtrig_axil_aw_open_accept_count
                + {31'b0, xtrig_axil_awvalid & xtrig_axil_awready
                   & (xtrig_axil_aw_open - int'(xtrig_axil_wvalid & xtrig_axil_wready) > 0)};
      xtrig_axil_ar_open_stall_count <= xtrig_axil_ar_open_stall_count
                + {31'b0, xtrig_axil_arvalid & ~xtrig_axil_arready & (xtrig_axil_ar_open > 0)};
      xtrig_axil_ar_open_accept_count <= xtrig_axil_ar_open_accept_count
                + {31'b0, xtrig_axil_arvalid & xtrig_axil_arready
                   & (xtrig_axil_ar_open - int'(xtrig_axil_rvalid & xtrig_axil_rready) > 0)};
      xtrig_spill_aw_occ <= xtrig_spill_aw_occ + int'(xtrig_port_aw_hs) - int'(xtrig_dmx_aw_hs);
      xtrig_spill_w_occ  <= xtrig_spill_w_occ + int'(xtrig_port_w_hs) - int'(xtrig_dmx_w_hs);
      xtrig_spill_b_occ  <= xtrig_spill_b_occ + int'(xtrig_dmx_b_hs) - int'(xtrig_port_b_hs);
      xtrig_spill_ar_occ <= xtrig_spill_ar_occ + int'(xtrig_port_ar_hs) - int'(xtrig_dmx_ar_hs);
      xtrig_spill_r_occ  <= xtrig_spill_r_occ + int'(xtrig_dmx_r_hs) - int'(xtrig_port_r_hs);
      xtrig_axil_spill_err_count <= xtrig_axil_spill_err_count + {31'b0, xtrig_spill_err};
      xtrig_axil_w_spill_full_count <=
                xtrig_axil_w_spill_full_count + {31'b0, xtrig_spill_w_occ == 2};
      xtrig_axil_r_spill_full_count <=
                xtrig_axil_r_spill_full_count + {31'b0, xtrig_spill_r_occ == 2};
      xtrig_demux_aw_stall_count <=
                xtrig_demux_aw_stall_count + {31'b0, xtrig_dmx_aw_valid & ~xtrig_dmx_aw_ready};
      xtrig_demux_w_stall_count <=
                xtrig_demux_w_stall_count + {31'b0, xtrig_dmx_w_valid & ~xtrig_dmx_w_ready};
      xtrig_demux_ar_stall_count <=
                xtrig_demux_ar_stall_count + {31'b0, xtrig_dmx_ar_valid & ~xtrig_dmx_ar_ready};
      xtrig_demux_aw_open <= xtrig_demux_aw_open + int'(xtrig_dmx_aw_hs) - int'(xtrig_dmx_w_hs);
      xtrig_demux_ar_open <= xtrig_demux_ar_open + int'(xtrig_dmx_ar_hs) - int'(xtrig_dmx_r_hs);
      xtrig_demux_aw_open_stall_count <= xtrig_demux_aw_open_stall_count
                + {31'b0, xtrig_dmx_aw_valid & ~xtrig_dmx_aw_ready & (xtrig_demux_aw_open > 0)};
      xtrig_demux_aw_open_accept_count <= xtrig_demux_aw_open_accept_count
                + {31'b0, xtrig_dmx_aw_hs & (xtrig_demux_aw_open - int'(xtrig_dmx_w_hs) > 0)};
      xtrig_demux_ar_open_stall_count <= xtrig_demux_ar_open_stall_count
                + {31'b0, xtrig_dmx_ar_valid & ~xtrig_dmx_ar_ready & (xtrig_demux_ar_open > 0)};
      xtrig_demux_ar_open_accept_count <= xtrig_demux_ar_open_accept_count
                + {31'b0, xtrig_dmx_ar_hs & (xtrig_demux_ar_open - int'(xtrig_dmx_r_hs) > 0)};
    end
  end

  // ------------------------------------------------------------------
  // DTP DUT, elaborated from the bench configuration (dtp_dv_cfg_pkg); the
  // TAP-control and AXI struct types are the design packages'.
  // ------------------------------------------------------------------
  dtp #(
    .JTAG_ENABLE              (dtp_dv_cfg_pkg::JtagEnable),
    .JTAG_BSR_ENABLE          (dtp_dv_cfg_pkg::BsrEnable),
    .JTAG_EXTEST_TRAIN_ENABLE (dtp_dv_cfg_pkg::ExtestTrainEnable),
    .JTAG_EXTEST_PULSE_ENABLE (dtp_dv_cfg_pkg::ExtestPulseEnable),
    .JTAG_INTEST_ENABLE       (dtp_dv_cfg_pkg::IntestEnable),
    .JTAG_CLAMP_ENABLE        (dtp_dv_cfg_pkg::ClampEnable),
    .JTAG_HIGHZ_ENABLE        (dtp_dv_cfg_pkg::HighzEnable),
    .JTAG_RUNBIST_ENABLE      (dtp_dv_cfg_pkg::RunbistEnable),
    .JTAG_TMP_ENABLE          (dtp_dv_cfg_pkg::TmpEnable),
    .JTAG_IC_RESET_SMC_ENABLE (dtp_dv_cfg_pkg::IcResetSmcEnable),
    .JTAG_IC_RESET_EXT_ENABLE (dtp_dv_cfg_pkg::IcResetExtEnable),
    .JTAG_SMC_DBG_ENABLE      (dtp_dv_cfg_pkg::SmcDbgEnable),
    .JTAG_STAP_IO_ENABLE      (dtp_dv_cfg_pkg::StapIoEnable),
    .JTAG_IC_RESET_SEP_ENABLE (dtp_dv_cfg_pkg::IcResetSepEnable),
    .JTAG_SEP_DBG_ENABLE      (dtp_dv_cfg_pkg::SepDbgEnable),
    .JTAG_TEST_RST_BYPASS_ENABLE (dtp_dv_cfg_pkg::TestRstBypassEnable),
    .JTAG_NUM_EXTRA_STAPS     (dtp_dv_cfg_pkg::NumExtraStaps),
    .JTAG_IDCODE_MFR_ID       (dtp_dv_cfg_pkg::IdcodeMfrId),
    .JTAG_IDCODE_PART_NUM     (dtp_dv_cfg_pkg::IdcodePartNum),
    .JTAG_IDCODE_SI_REV       (dtp_dv_cfg_pkg::IdcodeSiRev),
    .JTAG_OCH_VER             (dtp_dv_cfg_pkg::OchVer),
    .XTRIG_NUM_CTP            (dtp_dv_cfg_pkg::NumCtp),
    .XTRIG_NUM_INT_CT         (dtp_dv_cfg_pkg::NumIntCt),
    .XTRIG_NUM_CLK_STOP_REQ   (dtp_dv_cfg_pkg::NumClkStopReq),
    .XTRIG_INT_CT_MODE        (dtp_dv_cfg_pkg::IntCtMode),
    .ic_reset_smc_t           (dtp_dv_cfg_pkg::ic_reset_smc_t),
    .ic_reset_sep_t           (dtp_dv_cfg_pkg::ic_reset_sep_t),
    .ic_reset_ext_t           (dtp_dv_cfg_pkg::ic_reset_ext_t),
    .JTAG_IC_RESET_SMC_GATE   (dtp_dv_cfg_pkg::IcResetSmcGate),
    .JTAG_IC_RESET_EXT_GATE   (dtp_dv_cfg_pkg::IcResetExtGate),
    .smc_jtag_axi_req_t       (dtp_dv_cfg_pkg::smc_axi_req_t),
    .smc_jtag_axi_resp_t      (dtp_dv_cfg_pkg::smc_axi_resp_t),
    .smc_otp_axil_req_t       (dtp_dv_cfg_pkg::otp_axil_req_t),
    .smc_otp_axil_resp_t      (dtp_dv_cfg_pkg::otp_axil_resp_t),
    .sep_otp_axil_req_t       (dtp_dv_cfg_pkg::otp_axil_req_t),
    .sep_otp_axil_resp_t      (dtp_dv_cfg_pkg::otp_axil_resp_t)
  ) u_dut (
    .clk_i                            (clk_i),
    .clk_xtrig_i                      (clk_i),
    .rst_n_i                          (rst_n_i),
    .pwr_on_rst_ni                    (pwr_on_rst_ni),

    // DFT controls, driven by the sequences through dtp_tb_if
    .test_en_i                       (u_tb_if.test_en),
    .scan_rst_ni                      (u_tb_if.scan_rst_n),

    // Lifecycle debug gating: active-high disables pre-resolved per
    // interface; '0 == nothing disabled (full debug access).
    .dbg_disable_i                    (dbg_disable),

    // Primary JTAG TAP client
    .jtag_ptap_client_tap_ctrl_i      (jtag_ptap_client_tap_ctrl),
    .jtag_ptap_client_tdi_i           (jtag_tdi),
    .jtag_ptap_client_tdo_o           (jtag_tdo),
    .jtag_ptap_client_tdo_oen_o       (jtag_tdo_oen),

    // Boundary scan host (loopback)
    .jtag_bsr_host_scan_ctrl_o        (jtag_bsr_host_scan_ctrl),
    .jtag_bsr_host_scan_in_i          (bsr_scan_out),
    .jtag_bsr_host_scan_out_o         (bsr_scan_out),

    // I/O STAP host (loopback, or the downstream TAP when ds_en)
    .jtag_stap_io_host_tap_ctrl_o     (stap_io_tap_ctrl),
    .jtag_stap_io_host_tdi_i          (stap_io_host_tdi),
    .jtag_stap_io_host_tdo_o          (jtag_stap_io_tdo),
    .jtag_stap_io_host_tdo_oen_o      (jtag_stap_io_tdo_oen),

    // SMC debug STAP host (loopback, or the downstream TAP when ds_en)
    .jtag_stap_smc_host_tap_ctrl_o    (stap_smc_tap_ctrl),
    .jtag_stap_smc_host_tdi_i         (stap_smc_host_tdi),
    .jtag_stap_smc_host_tdo_o         (jtag_stap_smc_tdo),
    .jtag_stap_smc_host_tdo_oen_o     (jtag_stap_smc_tdo_oen),

    // SEP debug STAP host (loopback, or the downstream TAP when ds_en)
    .jtag_stap_sep_host_tap_ctrl_o    (stap_sep_tap_ctrl),
    .jtag_stap_sep_host_tdi_i         (stap_sep_host_tdi),
    .jtag_stap_sep_host_tdo_o         (jtag_stap_sep_tdo),
    .jtag_stap_sep_host_tdo_oen_o     (jtag_stap_sep_tdo_oen),

    // Extra STAP hosts (1 port by default; loopback or downstream TAP)
    .jtag_stap_extra_host_tap_ctrl_o  (stap_extra_tap_ctrl),
    .jtag_stap_extra_host_tdi_i       (stap_extra_host_tdi),
    .jtag_stap_extra_host_tdo_o       (stap_extra_tdo),
    .jtag_stap_extra_host_tdo_oen_o   (stap_extra_tdo_oen),

    // Extended STAP scan (loopback, or the host segment when stap_host_seg_en)
    .jtag_stap_host_scan_ctrl_o       (jtag_stap_host_scan_ctrl),
    .jtag_stap_host_scan_in_i         (stap_host_scan_in),
    .jtag_stap_host_scan_out_o        (stap_host_scan_out),

    // External DFD iJTAG scan (instrument stub)
    .jtag_dfd_host_scan_ctrl_o        (jtag_dfd_host_scan_ctrl),
    .jtag_dfd_host_scan_in_i          (dfd_scan_in),
    .jtag_dfd_host_scan_out_o         (dfd_scan_out),

    // External secure DFT iJTAG scan (instrument stub)
    .jtag_dft_secure_host_scan_ctrl_o (jtag_dft_secure_host_scan_ctrl),
    .jtag_dft_secure_host_scan_in_i   (dft_secure_scan_in),
    .jtag_dft_secure_host_scan_out_o  (dft_secure_scan_out),

    // External non-secure DFT iJTAG scan (instrument stub)
    .jtag_dft_host_scan_ctrl_o        (jtag_dft_host_scan_ctrl),
    .jtag_dft_host_scan_in_i          (dft_scan_in),
    .jtag_dft_host_scan_out_o         (dft_scan_out),

    // SMC fabric debug AXI manager -> shared AXI responder (flattened above)
    .axi_smc_dbg_req_o                (axi_smc_dbg_req),
    .axi_smc_dbg_resp_i               (axi_smc_dbg_resp),

    // SMC OTP debug AXI-Lite manager -> shared AXI-Lite responder
    .axil_smc_otp_jtag_req_o          (axil_smc_otp_jtag_req),
    .axil_smc_otp_jtag_resp_i         (axil_smc_otp_jtag_resp),

    // SEP OTP debug AXI-Lite manager -> shared AXI-Lite responder
    .axil_sep_otp_jtag_req_o          (axil_sep_otp_jtag_req),
    .axil_sep_otp_jtag_resp_i         (axil_sep_otp_jtag_resp),

    // Clock / boot-stall / reset control outputs (observed only)
    .stop_clks_o                      (stop_clks),
    .cla_clock_stop_en_o              (cla_clock_stop_en),
    .jtag_boot_stall_ovrd_o           (jtag_boot_stall_ovrd),
    .jtag_boot_stall_o                (jtag_boot_stall),
    .jtag_ic_reset_smc_o              (jtag_ic_reset_smc),
    .jtag_ic_reset_sep_o              (jtag_ic_reset_sep),
    .jtag_ic_reset_ext_o              (jtag_ic_reset_ext),
    .jtag_ptap_state_o                (jtag_ptap_state),
    .jtag_ptap_inst_decoded_o         (jtag_ptap_inst_decoded),

    // Ports for an external JTAG block, driven and observed through dtp_tb_if
    .jtag_clock_stop_i                (u_tb_if.ext_jtag_clock_stop),
    .jtag_cla_clock_stop_en_i         (u_tb_if.ext_jtag_cla_clock_stop_en),
    .jtag_boot_stall_ovrd_i           (u_tb_if.ext_jtag_boot_stall_ovrd),
    .jtag_boot_stall_i                (u_tb_if.ext_jtag_boot_stall),
    .jtag_ic_reset_smc_i              (ext_jtag_ic_reset_smc),
    .jtag_ic_reset_sep_i              (ext_jtag_ic_reset_sep),
    .jtag_smc_dmi_tdr_i               (u_tb_if.ext_jtag_smc_dmi_tdr_req),
    .jtag_smc_dmi_tdr_o               (ext_jtag_smc_dmi_tdr_rsp),
    .jtag_smc_otp_dmi_tdr_i           (u_tb_if.ext_jtag_smc_otp_dmi_tdr_req),
    .jtag_smc_otp_dmi_tdr_o           (ext_jtag_smc_otp_dmi_tdr_rsp),
    .jtag_sep_otp_dmi_tdr_i           (u_tb_if.ext_jtag_sep_otp_dmi_tdr_req),
    .jtag_sep_otp_dmi_tdr_o           (ext_jtag_sep_otp_dmi_tdr_rsp),
    .jtag_smc_cpu_client_tap_ctrl_i   (u_tb_if.ext_jtag_smc_cpu_client_tap_ctrl),
    .jtag_smc_cpu_client_tdi_i        (u_tb_if.ext_jtag_smc_cpu_client_tdi),
    .jtag_smc_cpu_client_tdo_o        (ext_jtag_smc_cpu_client_tdo),
    .jtag_sep_cpu_client_tap_ctrl_i   (u_tb_if.ext_jtag_sep_cpu_client_tap_ctrl),
    .jtag_sep_cpu_client_tdi_i        (u_tb_if.ext_jtag_sep_cpu_client_tdi),
    .jtag_sep_cpu_client_tdo_o        (ext_jtag_sep_cpu_client_tdo),

    // Outputs in both JTAG_ENABLE builds
    .cla_clock_stop_o                 (cla_clock_stop),
    .sep_dmi_core_enable_o            (sep_dmi_core_enable),

    // Cross-trigger CSR AXI-Lite subordinate <- shared AXI-Lite master
    .axil_xtrig_req_i                 (axil_xtrig_req),
    .axil_xtrig_resp_o                (axil_xtrig_resp),

    // Cross-trigger matrix
    .xtrig_ctm_src_req_o              (xtrig_ctm_src_req),
    .xtrig_ctm_src_ack_i              (xtrig_ctm_src_ack),
    .xtrig_ctm_dst_req_i              (xtrig_ctm_dst_req),
    .xtrig_ctm_dst_ack_o              (xtrig_ctm_dst_ack),

    // CLA clock-stop requests (driven through dtp_tb_if for DEBUG_CONTROL tests)
    .xtrig_clk_stop_req_i             (xtrig_clk_stop_req),

    // Cross-trigger port GPIO
    .xtrig_ctp_req_out_dout_o         (xtrig_ctp_req_out_dout),
    .xtrig_ctp_req_out_dout_en_o      (xtrig_ctp_req_out_dout_en),
    .xtrig_ctp_req_out_din_i          (xtrig_ctp_req_out_din),
    .xtrig_ctp_req_out_din_en_o       (xtrig_ctp_req_out_din_en),

    .xtrig_ctp_req_in_dout_o          (xtrig_ctp_req_in_dout),
    .xtrig_ctp_req_in_dout_en_o       (xtrig_ctp_req_in_dout_en),
    .xtrig_ctp_req_in_din_i           (xtrig_ctp_req_in_din),
    .xtrig_ctp_req_in_din_en_o        (xtrig_ctp_req_in_din_en),

    .xtrig_ctp_ack_in_dout_o          (xtrig_ctp_ack_in_dout),
    .xtrig_ctp_ack_in_dout_en_o       (xtrig_ctp_ack_in_dout_en),
    .xtrig_ctp_ack_in_din_i           (xtrig_ctp_ack_in_din),
    .xtrig_ctp_ack_in_din_en_o        (xtrig_ctp_ack_in_din_en),

    .xtrig_ctp_ack_out_dout_o         (xtrig_ctp_ack_out_dout),
    .xtrig_ctp_ack_out_dout_en_o      (xtrig_ctp_ack_out_dout_en),
    .xtrig_ctp_ack_out_din_i          (xtrig_ctp_ack_out_din),
    .xtrig_ctp_ack_out_din_en_o       (xtrig_ctp_ack_out_din_en)
  );

  // ------------------------------------------------------------------
  // Functional coverage (DTP_FCOV.adoc), shared by both frameworks.
  // ------------------------------------------------------------------
  // The TAP reset: jtag_ptap resets its JTAG logic on TRST AND power-on reset
  // and forwards that reset to the STAPs.
  logic jtag_tap_rst_n;
  assign jtag_tap_rst_n = jtag_trst & pwr_on_rst_ni;

  // The TAP coverage reads signals inside the TAP, which a DTP_JTAG_DISABLED
  // build does not elaborate.
`ifndef DTP_JTAG_DISABLED
  dtp_fcov u_dtp_fcov (
    .tck_i          (jtag_tck),
    .tms_i          (jtag_tms),
    .tdo_i          (jtag_tdo),
    .trst_ni        (jtag_trst),
    .por_ni         (pwr_on_rst_ni),
    .tap_state_i    (jtag_ptap_state),
    .inst_decoded_i (jtag_ptap_inst_decoded),
    .stap_select_i  (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.stap_select),
    .tlr_rst_bypassed_i (u_tb_if.tlr_rst_bypassed),
    .dbg_disable_i  (dbg_disable)
  );

  // Debug-TDR coverage (TMP / IC_RESET / DEBUG_CONTROL / clock stop / CAPS):
  // flattened TDR outputs, the boundary-scan chrst_n and the clock-stop
  // pins, plus the TMP unit, the IC_RESET hold bit, the PTAP 3DCR select
  // and the JTAG clock stop through hierarchical references.
  dtp_debug_tdr_fcov u_dtp_debug_tdr_fcov (
    .tck_i                 (jtag_tck),
    .tdi_i                 (jtag_tdi),
    .tdo_i                 (jtag_tdo),
    .tap_rst_ni            (jtag_tap_rst_n),
    .clk_i                 (clk_i),
    .rst_ni                (rst_n_i),
    .tap_state_i           (jtag_ptap_state),
    .inst_decoded_i        (jtag_ptap_inst_decoded),
    .ptap_stap_select_i    (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.stap_select),
    .tlr_rst_bypassed_i    (u_tb_if.tlr_rst_bypassed),
    .ic_reset_smc_ovrd_i   (jtag_ic_reset_smc_ovrd),
    .ic_reset_smc_ctrl_n_i (jtag_ic_reset_smc_ctrl_n),
    .ic_reset_sep_ovrd_i   (jtag_ic_reset_sep_ovrd),
    .ic_reset_sep_ctrl_n_i (jtag_ic_reset_sep_ctrl_n),
    .ic_reset_ext_ovrd_i   (jtag_ic_reset_ext_ovrd),
    .ic_reset_ext_ctrl_n_i (jtag_ic_reset_ext_ctrl_n),
    .boot_stall_ovrd_i     (jtag_boot_stall_ovrd),
    .boot_stall_i          (jtag_boot_stall),
    .cla_clock_stop_en_i   (cla_clock_stop_en),
    .chrst_n_i             (jtag_bsr_chrst_n),
    .stop_clks_i           (stop_clks),
    .clk_stop_req_i        (xtrig_clk_stop_req),
    .tmp_state_i           (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_tmp_controller.u_jtag_tmp.tmp_state_q_bits),
    .tmp_escape_arm_i      (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.bypass_escape_bit),
    .tmp_escape_cond_i     (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_tmp_controller.u_jtag_tmp.bypass_escape_condition),
    .ic_reset_hold_i       (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_ic_reset_reg.u_jtag_ic_reset_reg.reset_hold),
    .jtag_clock_stop_i     (u_dut.jtag_clock_stop)
  );

  // JTAG2AXI coverage: each bridge's DMI strobes, captured status, update
  // value, dmireset, Debug Module dmactive, System Bus Access request and
  // errors, the DMI requests its Debug Module accepts, and its security
  // select, synchronized disable and the handshakes between the bridge and
  // its demultiplexer, its synchronized resets, and its DMI state machine
  // and sticky status, through hierarchical references into its
  // jtag_dmi_tdr and jtag_dmi2axi, and its port's handshake signals, in the
  // bit order of dtp_tb_if.j2a_b_hold; and the TAP, system, test-mode and
  // scan resets.
  dtp_j2a_fcov u_dtp_j2a_fcov (
    .tck_i           (jtag_tck),
    .tap_rst_ni      (jtag_tap_rst_n),
    .tlr_rst_bypassed_i (u_tb_if.tlr_rst_bypassed),
    .capture_en_i    ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dmi_capture_en,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dmi_capture_en,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dmi_capture_en
    }),
    .update_en_i     ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dmi_update_en,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dmi_update_en,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dmi_update_en
    }),
    .dmireset_i      ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dtmcs_dmireset,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dtmcs_dmireset,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dtmcs_dmireset
    }),
    .capture_status_i({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dmi_capture[1:0],
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dmi_capture[1:0],
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dmi_capture[1:0]
    }),
    .update_dmi_i    ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dmi_bridge_tdr,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dmi_bridge_tdr,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dmi_bridge_tdr
    }),
    .dmactive_i      ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmactive,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmactive,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.dmactive
    }),
    .clk_i           (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.clk_i),
    .rst_ni          (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.rst_n_i),
    .sba_grant_i     ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_req && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_gnt,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_req && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_gnt,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.mem_req && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.mem_gnt
    }),
    .sba_write_i     ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_we,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_we,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.mem_we
    }),
    .sba_size_i      ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sbaccess,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sbaccess,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.sbaccess
    }),
    .sba_offset_i    ({
      {1'b0, u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_addr[1:0]},
      {1'b0, u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.mem_addr[1:0]},
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.mem_addr[2:0]
    }),
    .sba_autoinc_i   ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sbautoincrement,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sbautoincrement,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.sbautoincrement
    }),
    .sba_carry_i     ({
      1'b0,
      1'b0,
      (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.sbaddress_sba >> 32) != (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.sbaddress_csr >> 32)
    }),
    .sba_error_valid_i ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sberror_valid,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sberror_valid,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.sberror_valid
    }),
    .sba_error_i     ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sberror,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sberror,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.sberror
    }),
    .sba_bresp_i     ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.i_axi_rsp.b.resp,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.i_axi_rsp.b.resp,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.i_axi_rsp.b.resp
    }),
    .sba_rresp_i     ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.i_axi_rsp.r.resp,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.i_axi_rsp.r.resp,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.i_axi_rsp.r.resp
    }),
    .dm_req_i        ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmi_req_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmi_req_ready,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmi_req_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmi_req_ready,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.dmi_req_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.dmi_req_ready
    }),
    .dm_req_dmi_i    ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmi_req,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.dmi_req,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.dmi_req
    }),
    .dm_sbcs_i       ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.u_dm_csrs.sbcs_q,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.u_dm_csrs.sbcs_q,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.u_dm_csrs.sbcs_q
    }),
    .dm_sbbusy_i     ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sbbusy,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.sbbusy,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.sbbusy
    }),
    .capture_sbbusy_i({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dmi_capture[23],
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dmi_capture[23],
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dmi_capture[23]
    }),
    .port_awvalid_i  ({sep_otp_axil_awvalid, smc_otp_axil_awvalid, m_axi_awvalid}),
    .port_awready_i  ({sep_otp_axil_awready, smc_otp_axil_awready, m_axi_awready}),
    .port_wvalid_i   ({sep_otp_axil_wvalid, smc_otp_axil_wvalid, m_axi_wvalid}),
    .port_wready_i   ({sep_otp_axil_wready, smc_otp_axil_wready, m_axi_wready}),
    .port_bvalid_i   ({sep_otp_axil_bvalid, smc_otp_axil_bvalid, m_axi_bvalid}),
    .port_bready_i   ({sep_otp_axil_bready, smc_otp_axil_bready, m_axi_bready}),
    .port_arvalid_i  ({sep_otp_axil_arvalid, smc_otp_axil_arvalid, m_axi_arvalid}),
    .port_arready_i  ({sep_otp_axil_arready, smc_otp_axil_arready, m_axi_arready}),
    .port_rvalid_i   ({sep_otp_axil_rvalid, smc_otp_axil_rvalid, m_axi_rvalid}),
    .port_rready_i   ({sep_otp_axil_rready, smc_otp_axil_rready, m_axi_rready}),
    .port_rlast_i    ({1'b1, 1'b1, m_axi_rlast}),
    .sec_select_i    ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.security_select_q_n0_scan,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.security_select_q_n0_scan,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.security_select_q_n0_scan
    }),
    .sec_disable_i   ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.security_disable_i,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.security_disable_i,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.security_disable_i
    }),
    .bridge_requesting_i ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.bridge_requesting,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.bridge_requesting,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.bridge_requesting
    }),
    .bridge_aw_hs_i  ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_req.aw_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_resp.aw_ready,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_req.aw_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_resp.aw_ready,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_req.aw_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_resp.aw_ready
    }),
    .bridge_ar_hs_i  ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_req.ar_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_resp.ar_ready,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_req.ar_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_resp.ar_ready,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_req.ar_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_resp.ar_ready
    }),
    .bridge_done_i   ({
      (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_resp.b_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_req.b_ready) || (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_resp.r_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.bridge_req.r_ready),
      (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_resp.b_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_req.b_ready) || (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_resp.r_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.bridge_req.r_ready),
      (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_resp.b_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_req.b_ready) || (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_resp.r_valid && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_req.r_ready && u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.bridge_resp.r.last)
    }),
    .por_ni          (pwr_on_rst_ni),
    .trst_ni         (jtag_trst),
    .tap_state_i     (jtag_ptap_state),
    .test_en_i       (u_tb_if.test_en),
    .scan_rst_ni     (u_tb_if.scan_rst_n),
    .arst_clk_ni     (j2a_arst_clk_n),
    .arst_tck_ni     (j2a_arst_tck_n),
    .clk_stop_i      (u_tb_if.clk_stop),
    .fsm_busy_i      ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.u_dmi_tdr_bridge.state_q != '0,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.u_dmi_tdr_bridge.state_q != '0,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.u_dmi_tdr_bridge.state_q != '0
    }),
    .sticky_i        ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi.gen_axi_lite.u_tdr2axi.u_dmi_tdr_bridge.error_q != '0,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi.gen_axi_lite.u_tdr2axi.u_dmi_tdr_bridge.error_q != '0,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi.gen_axi.u_tdr2axi.u_dmi_tdr_bridge.error_q != '0
    }),
    .dtmcs_select_i  ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dtmcs_scan_ctrl_i.select,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dtmcs_scan_ctrl_i.select,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dtmcs_scan_ctrl_i.select
    }),
    .dmi_select_i    ({
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi_tdr.dmi_scan_ctrl_i.select,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi_tdr.dmi_scan_ctrl_i.select,
      u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_smc_jtag2axi.u_smc_jtag2axi_tdr.dmi_scan_ctrl_i.select
    })
  );

  // Scan-network coverage (iJTAG SIBs / STAP 3DCR / scan-side debug
  // disable): flattened chain controls plus, through hierarchical
  // references, the SIB scan bits, each STAP's SIB and stored 3DCR (sel_int
  // is the stored select before the security gate), the PTAP 3DCR, and the
  // TCK-synchronized disable vector the gates apply.
  dtp_scan_fcov u_dtp_scan_fcov (
    .tck_i                    (jtag_tck),
    .tap_rst_ni               (jtag_tap_rst_n),
    .tap_state_i              (jtag_ptap_state),
    .inst_decoded_i           (jtag_ptap_inst_decoded),
    .dbg_disable_sync_i       (u_dut.gen_jtag.u_jtag_intf_unit.dbg_disable_q),
    .tlr_rst_bypassed_i       (u_tb_if.tlr_rst_bypassed),
    .dft_secure_select_i      (jtag_dft_secure_select),
    .dft_secure_shift_en_i    (jtag_dft_secure_shift_en),
    .dft_select_i             (jtag_dft_select),
    .dft_shift_en_i           (jtag_dft_shift_en),
    .dfd_select_i             (jtag_dfd_select),
    .dfd_shift_en_i           (jtag_dfd_shift_en),
    .dft_secure_sib_bit_i     (u_dut.gen_jtag.u_jtag_intf_unit.u_dft_secure_sib.scan_reg_scan_out),
    .dft_nonsecure_sib_bit_i  (u_dut.gen_jtag.u_jtag_intf_unit.u_dft_nonsecure_sib.scan_reg_scan_out),
    .dfd_sib_bit_i            (u_dut.gen_jtag.u_jtag_intf_unit.u_dfd_sib.scan_reg_scan_out),
    .stap_io_tdo_oen_i        (jtag_stap_io_tdo_oen),
    .stap_smc_tdo_oen_i       (jtag_stap_smc_tdo_oen),
    .stap_sep_tdo_oen_i       (jtag_stap_sep_tdo_oen),
    .stap_extra_tdo_oen_i     (jtag_stap_extra0_tdo_oen),
    .stap_host_shift_en_i     (jtag_stap_host_shift_en),
    .stap_io_sib_i            (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_io.u_stap_io.u_sib_mux_pre.sib_en),
    .stap_io_sel_int_i        (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_io.u_stap_io.stap_sel_int),
    .stap_io_tms_hold_i       (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_io.u_stap_io.tms_hold),
    .stap_io_config_hold_i    (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_io.u_stap_io.config_hold),
    .stap_smc_sib_i           (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_smc_dbg.u_stap_smc_dbg.u_sib_mux_pre.sib_en),
    .stap_smc_sel_int_i       (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_smc_dbg.u_stap_smc_dbg.stap_sel_int),
    .stap_smc_tms_hold_i      (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_smc_dbg.u_stap_smc_dbg.tms_hold),
    .stap_smc_config_hold_i   (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_smc_dbg.u_stap_smc_dbg.config_hold),
    .stap_sep_sib_i           (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_sep_dbg.u_stap_sep_dbg.u_sib_mux_pre.sib_en),
    .stap_sep_sel_int_i       (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_sep_dbg.u_stap_sep_dbg.stap_sel_int),
    .stap_sep_tms_hold_i      (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_sep_dbg.u_stap_sep_dbg.tms_hold),
    .stap_sep_config_hold_i   (u_dut.gen_jtag.u_jtag_intf_unit.gen_stap_sep_dbg.u_stap_sep_dbg.config_hold),
    .stap_extra_sib_i         (u_dut.gen_jtag.u_jtag_intf_unit.gen_extra_staps.gen_extra_stap[0].u_stap_extra.u_sib_mux_pre.sib_en),
    .stap_extra_sel_int_i     (u_dut.gen_jtag.u_jtag_intf_unit.gen_extra_staps.gen_extra_stap[0].u_stap_extra.stap_sel_int),
    .stap_extra_tms_hold_i    (u_dut.gen_jtag.u_jtag_intf_unit.gen_extra_staps.gen_extra_stap[0].u_stap_extra.tms_hold),
    .stap_extra_config_hold_i (u_dut.gen_jtag.u_jtag_intf_unit.gen_extra_staps.gen_extra_stap[0].u_stap_extra.config_hold),
    .ptap_stap_select_i       (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.stap_select),
    .ptap_config_hold_i       (u_dut.gen_jtag.u_jtag_intf_unit.u_jtag_ptap.gen_tap_3dcr_reg.u_jtag_3dcr_reg.config_hold)
  );
`endif  // DTP_JTAG_DISABLED

  // CONFIG.MODE, CONFIG.RESET, and STRETCH_MULT of every external CTP, from
  // its register fields.
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_mode_p2p;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_cfg_reset;
  logic [dtp_dv_cfg_pkg::NumCtp-1:0][15:0] xtrig_ctp_stretch;
  for (genvar ctp = 0; ctp < dtp_dv_cfg_pkg::NumCtp; ctp++) begin : gen_xtrig_ctp_cfg
    assign xtrig_ctp_mode_p2p[ctp] =
        ~u_dut.u_cross_trigger_network.gen_ext_ctp[ctp].u_ctp.u_core.mode_wire_or;
    assign xtrig_ctp_cfg_reset[ctp] =
        u_dut.u_cross_trigger_network.gen_ext_ctp[ctp].u_ctp.handshake_reset;
    assign xtrig_ctp_stretch[ctp] =
        u_dut.u_cross_trigger_network.gen_ext_ctp[ctp].u_ctp.u_core.stretch_mult_i;
  end

  // Cross-trigger coverage (CTP / internal lane / CTM / CSR port): the XTRIG
  // CSR port with the spill-register and crossbar-demux mirrors behind it, the
  // cross-trigger GPIO and matrix handshake pins with the CT_Req_out wire
  // grouping, each CTP's configuration fields, and each internal lane's ct_src,
  // ct_dst and configuration, all in the system-clock domain; the stimulus
  // rides dtp_xtrig_if in both frameworks.
  dtp_xtrig_fcov u_dtp_xtrig_fcov (
    .clk_i                 (clk_i),
    .rst_ni                (rst_n_i),
    .axil_awaddr_i         (xtrig_axil_awaddr),
    .axil_awvalid_i        (xtrig_axil_awvalid),
    .axil_awready_i        (xtrig_axil_awready),
    .axil_wdata_i          (xtrig_axil_wdata),
    .axil_wstrb_i          (xtrig_axil_wstrb),
    .axil_wvalid_i         (xtrig_axil_wvalid),
    .axil_wready_i         (xtrig_axil_wready),
    .axil_bresp_i          (xtrig_axil_bresp),
    .axil_bvalid_i         (xtrig_axil_bvalid),
    .axil_bready_i         (xtrig_axil_bready),
    .axil_araddr_i         (xtrig_axil_araddr),
    .axil_arvalid_i        (xtrig_axil_arvalid),
    .axil_arready_i        (xtrig_axil_arready),
    .axil_rdata_i          (xtrig_axil_rdata),
    .axil_rresp_i          (xtrig_axil_rresp),
    .axil_rvalid_i         (xtrig_axil_rvalid),
    .axil_rready_i         (xtrig_axil_rready),
    .axil_aw_spill_full_i  (xtrig_spill_aw_occ == 2),
    .axil_w_spill_full_i   (xtrig_spill_w_occ == 2),
    .axil_ar_spill_full_i  (xtrig_spill_ar_occ == 2),
    .axil_r_spill_full_i   (xtrig_spill_r_occ == 2),
    .demux_aw_held_i       (xtrig_dmx_aw_valid & ~xtrig_dmx_aw_ready & (xtrig_demux_aw_open > 0)),
    .demux_ar_held_i       (xtrig_dmx_ar_valid & ~xtrig_dmx_ar_ready & (xtrig_demux_ar_open > 0)),
    .demux_aw_lock_i       (xtrig_dmx_aw_lock),
    .ctm_src_req_i         (xtrig_ctm_src_req),
    .ctm_dst_req_i         (xtrig_ctm_dst_req),
    .ctp_req_out_dout_i    (xtrig_ctp_req_out_dout),
    .ctp_req_out_dout_en_i (xtrig_ctp_req_out_dout_en),
    .ctp_req_out_din_en_i  (xtrig_ctp_req_out_din_en),
    .ctp_ack_in_din_i      (xtrig_ctp_ack_in_din),
    .ctp_ack_out_dout_i    (xtrig_ctp_ack_out_dout),
    .ctp_ct_dst_i          (xtrig_ctp_ct_dst),
    .ctp_wire_group_i      (u_xtrig_if.xtrig_ctp_wire_group),
    .ctp_mode_p2p_i        (xtrig_ctp_mode_p2p),
    .ctp_invert_i          (xtrig_ctp_invert),
    .ctp_cfg_reset_i       (xtrig_ctp_cfg_reset),
    .ctp_stretch_i         (xtrig_ctp_stretch),
    .int_ct_src_i          (u_xtrig_if.xtrig_int_ct_src),
    .int_ct_dst_i          (xtrig_int_ct_dst),
    .int_toggle_i          (xtrig_int_toggle),
    .int_stretch_i         (xtrig_int_stretch)
  );

  // ------------------------------------------------------------------
  // Interface <-> TB net wiring
  // ------------------------------------------------------------------
  // Primary JTAG TAP: the shared JTAG master drives tck/tms/trst_n/tdi,
  // the DUT drives tdo/tdo_oen.
  assign jtag_tck  = u_jtag_if.tck;
  assign jtag_tms  = u_jtag_if.tms;
  assign jtag_trst = u_jtag_if.trst_n;
  assign jtag_tdi  = u_jtag_if.tdi;
  assign u_jtag_if.tdo     = jtag_tdo;
  assign u_jtag_if.tdo_oen = jtag_tdo_oen;

  // System reset pulse armed on a JTAG2AXI read (dtp_tb_if
  // sys_rst_on_ar_arm): it asserts on the clock edge that completes the
  // armed bridge's AR handshake, so the read response is outstanding when
  // the reset lands, and lasts sys_rst_on_ar_cycles clocks; one pulse per
  // arming.
  logic [3:0] ar_rst_count_q;
  logic       ar_rst_fired_q;
  wire  [2:0] j2a_ar_hs = {sep_otp_axil_arvalid & sep_otp_axil_arready,
                           smc_otp_axil_arvalid & smc_otp_axil_arready,
                           m_axi_arvalid & m_axi_arready};
  always_ff @(posedge clk_i or negedge pwr_on_rst_ni) begin
    if (!pwr_on_rst_ni) begin
      ar_rst_count_q <= '0;
      ar_rst_fired_q <= 1'b0;
    end else if (ar_rst_count_q != '0) begin
      ar_rst_count_q <= ar_rst_count_q - 4'd1;
    end else if (u_tb_if.sys_rst_on_ar_arm == '0) begin
      ar_rst_fired_q <= 1'b0;
    end else if (!ar_rst_fired_q && |(u_tb_if.sys_rst_on_ar_arm & j2a_ar_hs)) begin
      ar_rst_count_q <= u_tb_if.sys_rst_on_ar_cycles;
      ar_rst_fired_q <= 1'b1;
    end
  end

  // System clock, DTP-local resets (test-sequenced), reset and stop_clks
  // change counters, and TAP-state observable.
  assign clk_i                        = u_tb_if.clk;
  assign rst_n_i                      = u_tb_if.sys_rst_n && ((ar_rst_count_q == '0) !== 1'b0);
  assign pwr_on_rst_ni                = u_tb_if.por_rst_n;
  assign u_tb_if.sys_rst_assert_count = sys_rst_assert_count;
  assign u_tb_if.rst_n                = rst_n_i;
  assign u_tb_if.por_assert_count     = por_assert_count;
  assign u_tb_if.trst_por_overlap_count = trst_por_overlap_count;
  assign u_tb_if.stop_clks_change_count   = stop_clks_change_count;
  assign u_tb_if.stop_clks_off_edge_count = stop_clks_off_edge_count;
  assign u_tb_if.tap_state            = jtag_ptap_state;
  assign u_tb_if.j2a_rst_n            = j2a_rst_n;
  assign u_tb_if.j2a_rst_assert_count = j2a_rst_assert_count;
  assign u_tb_if.j2a_arst_clk_n       = j2a_arst_clk_n;
  assign u_tb_if.j2a_arst_tck_n       = j2a_arst_tck_n;
  assign u_tb_if.j2a_tck_rise_count   = j2a_tck_rise_count;
  assign u_tb_if.j2a_clk_release_edges = {g_j2a_release[2].clk_release_edges,
                                          g_j2a_release[1].clk_release_edges,
                                          g_j2a_release[0].clk_release_edges};
  assign u_tb_if.j2a_tck_release_edges = {g_j2a_release[2].tck_release_edges,
                                          g_j2a_release[1].tck_release_edges,
                                          g_j2a_release[0].tck_release_edges};
  assign u_tb_if.j2a_release_err_count =
      g_j2a_release[0].clk_fall_errs + g_j2a_release[0].tck_fall_errs +
      g_j2a_release[0].clk_rise_errs + g_j2a_release[0].tck_rise_errs +
      g_j2a_release[1].clk_fall_errs + g_j2a_release[1].tck_fall_errs +
      g_j2a_release[1].clk_rise_errs + g_j2a_release[1].tck_rise_errs +
      g_j2a_release[2].clk_fall_errs + g_j2a_release[2].tck_fall_errs +
      g_j2a_release[2].clk_rise_errs + g_j2a_release[2].tck_rise_errs;

  // Decoded-IR observable (dtp_tb_if) and boundary-scan control
  // observables (dtp_scan_if) for the basic-JTAG instruction checks.
  assign u_tb_if.inst_decoded        = jtag_ptap_inst_decoded;
  assign u_scan_if.jtag_bsr_select     = jtag_bsr_select;
  assign u_scan_if.jtag_bsr_shift_en   = jtag_bsr_shift_en;
  assign u_scan_if.jtag_bsr_capture_en = jtag_bsr_capture_en;
  assign u_scan_if.jtag_bsr_update_en  = jtag_bsr_update_en;
  assign u_scan_if.jtag_bsr_run_test_idle    = jtag_bsr_run_test_idle;
  assign u_scan_if.jtag_bsr_test_logic_reset = jtag_bsr_test_logic_reset;
  assign u_scan_if.jtag_bsr_runbist          = jtag_bsr_runbist;
  assign u_scan_if.jtag_bsr_chrst_n          = jtag_bsr_chrst_n;
  assign u_scan_if.jtag_bsr_rst_n            = jtag_bsr_rst_n;

  // Lifecycle debug disables and clock-stop requests: sequences drive the
  // named debug disables and the CLA clock-stop request vector through
  // dtp_tb_if, which binds the disables into the typed dbg_disable_t
  // (disables init 1 = fail-closed; clk_stop_req init '0 = quiescent; the
  // debug-TDR sequences drive the requests they need). The request vector
  // reaches xtrig_clk_stop_req_i at clk_i falling edges, so no request change
  // shares a time step with a clk_i rising edge.
  always @(negedge clk_i) xtrig_clk_stop_req <= u_tb_if.xtrig_clk_stop_req;
  assign dbg_disable        = u_tb_if.dbg_disable;

  // Debug-TDR observables: DEBUG_CONTROL clock-stop / boot-stall outputs
  // and the flattened IC_RESET slice outputs for the debug-TDR checks.
  assign u_tb_if.stop_clks                = stop_clks;
  assign u_tb_if.cla_clock_stop_en        = cla_clock_stop_en;
  assign u_tb_if.jtag_boot_stall          = jtag_boot_stall;
  assign u_tb_if.jtag_boot_stall_ovrd     = jtag_boot_stall_ovrd;
  assign u_tb_if.jtag_ic_reset_smc_ovrd   = jtag_ic_reset_smc_ovrd;
  assign u_tb_if.jtag_ic_reset_smc_ctrl_n = jtag_ic_reset_smc_ctrl_n;
  assign u_tb_if.jtag_ic_reset_sep_ovrd   = jtag_ic_reset_sep_ovrd;
  assign u_tb_if.jtag_ic_reset_sep_ctrl_n = jtag_ic_reset_sep_ctrl_n;
  assign u_tb_if.jtag_ic_reset_ext_ovrd   = jtag_ic_reset_ext_ovrd;
  assign u_tb_if.jtag_ic_reset_ext_ctrl_n = jtag_ic_reset_ext_ctrl_n;

  // External JTAG block ports and the outputs of both builds.
  assign ext_jtag_ic_reset_smc = '{
      ovrd: u_tb_if.ext_jtag_ic_reset_smc_ovrd,
      val: u_tb_if.ext_jtag_ic_reset_smc_val
  };
  assign ext_jtag_ic_reset_sep = '{
      ovrd: u_tb_if.ext_jtag_ic_reset_sep_ovrd,
      val: u_tb_if.ext_jtag_ic_reset_sep_val
  };
  assign u_tb_if.cla_clock_stop               = cla_clock_stop;
  assign u_tb_if.sep_dmi_core_enable          = sep_dmi_core_enable;
  assign u_tb_if.ext_jtag_smc_dmi_tdr_rsp     = ext_jtag_smc_dmi_tdr_rsp;
  assign u_tb_if.ext_jtag_smc_otp_dmi_tdr_rsp = ext_jtag_smc_otp_dmi_tdr_rsp;
  assign u_tb_if.ext_jtag_sep_otp_dmi_tdr_rsp = ext_jtag_sep_otp_dmi_tdr_rsp;
  assign u_tb_if.ext_jtag_smc_cpu_client_tdo  = ext_jtag_smc_cpu_client_tdo;
  assign u_tb_if.ext_jtag_sep_cpu_client_tdo  = ext_jtag_sep_cpu_client_tdo;

  // Scan-network observables: iJTAG SIB scan controls, STAP forwarding
  // pins, and the extended STAP host scan controls for the scan-scenario
  // temporal windows.
  assign u_scan_if.jtag_dft_secure_select     = jtag_dft_secure_select;
  assign u_scan_if.jtag_dft_secure_shift_en   = jtag_dft_secure_shift_en;
  assign u_scan_if.jtag_dft_secure_capture_en = jtag_dft_secure_capture_en;
  assign u_scan_if.jtag_dft_secure_update_en  = jtag_dft_secure_update_en;
  assign u_scan_if.jtag_dft_select            = jtag_dft_select;
  assign u_scan_if.jtag_dft_shift_en          = jtag_dft_shift_en;
  assign u_scan_if.jtag_dft_capture_en        = jtag_dft_capture_en;
  assign u_scan_if.jtag_dft_update_en         = jtag_dft_update_en;
  assign u_scan_if.jtag_dft_run_test_idle     = jtag_dft_run_test_idle;
  assign u_scan_if.jtag_dft_test_logic_reset  = jtag_dft_test_logic_reset;
  assign u_scan_if.jtag_dft_runbist           = jtag_dft_runbist;
  assign u_scan_if.jtag_dfd_select            = jtag_dfd_select;
  assign u_scan_if.jtag_dfd_shift_en          = jtag_dfd_shift_en;
  assign u_scan_if.jtag_dfd_capture_en        = jtag_dfd_capture_en;
  assign u_scan_if.jtag_dfd_update_en         = jtag_dfd_update_en;
  assign u_scan_if.jtag_stap_io_tms           = jtag_stap_io_tms;
  assign u_scan_if.jtag_stap_io_tdo_oen       = jtag_stap_io_tdo_oen;
  assign u_scan_if.jtag_stap_io_tdo           = jtag_stap_io_tdo;
  assign u_scan_if.jtag_stap_smc_tms          = jtag_stap_smc_tms;
  assign u_scan_if.jtag_stap_smc_tdo_oen      = jtag_stap_smc_tdo_oen;
  assign u_scan_if.jtag_stap_smc_tdo          = jtag_stap_smc_tdo;
  assign u_scan_if.jtag_stap_sep_tms          = jtag_stap_sep_tms;
  assign u_scan_if.jtag_stap_sep_tdo_oen      = jtag_stap_sep_tdo_oen;
  assign u_scan_if.jtag_stap_sep_tdo          = jtag_stap_sep_tdo;
  assign u_scan_if.jtag_stap_extra0_tms       = jtag_stap_extra0_tms;
  assign u_scan_if.jtag_stap_extra0_tdo_oen   = jtag_stap_extra0_tdo_oen;
  assign u_scan_if.jtag_stap_extra0_tdo       = jtag_stap_extra0_tdo;
  assign u_scan_if.jtag_stap_smc_host_tdi     = stap_smc_host_tdi;
  assign u_scan_if.jtag_stap_sep_host_tdi     = stap_sep_host_tdi;
  assign u_scan_if.jtag_stap_host_select      = jtag_stap_host_select;
  assign u_scan_if.jtag_stap_host_shift_en    = jtag_stap_host_shift_en;
  assign u_scan_if.jtag_stap_host_capture_en  = jtag_stap_host_capture_en;
  assign u_scan_if.jtag_stap_host_update_en   = jtag_stap_host_update_en;
  assign u_scan_if.jtag_bsr_host_scan_out        = bsr_scan_out;
  assign u_scan_if.jtag_dft_secure_host_scan_out = dft_secure_scan_out;
  assign u_scan_if.jtag_dft_host_scan_out        = dft_scan_out;
  assign u_scan_if.jtag_dfd_host_scan_out        = dfd_scan_out;
  assign u_scan_if.jtag_stap_host_scan_out       = stap_host_scan_out;
  assign u_scan_if.jtag_stap_io_tck         = jtag_stap_io_tck;
  assign u_scan_if.jtag_stap_io_trst_n      = jtag_stap_io_trst_n;
  assign u_scan_if.jtag_stap_smc_tck        = jtag_stap_smc_tck;
  assign u_scan_if.jtag_stap_smc_trst_n     = jtag_stap_smc_trst_n;
  assign u_scan_if.jtag_stap_sep_tck        = jtag_stap_sep_tck;
  assign u_scan_if.jtag_stap_sep_trst_n     = jtag_stap_sep_trst_n;
  assign u_scan_if.jtag_stap_extra0_tck     = jtag_stap_extra0_tck;
  assign u_scan_if.jtag_stap_extra0_trst_n  = jtag_stap_extra0_trst_n;

  // Per-port TMS forwarding flags: each compares the forwarded TMS with the
  // primary TMS as both stand at a rising TCK edge, the edge a downstream
  // TAP samples TMS on, and holds the result until the next rising edge.
  logic [3:0] stap_tms_mismatch_q = '0;
  always @(posedge jtag_tck)
    stap_tms_mismatch_q <= {
      jtag_stap_extra0_tms !== jtag_tms,
      jtag_stap_sep_tms !== jtag_tms,
      jtag_stap_smc_tms !== jtag_tms,
      jtag_stap_io_tms !== jtag_tms
    };
  assign u_scan_if.jtag_stap_io_tms_mismatch     = stap_tms_mismatch_q[0];
  assign u_scan_if.jtag_stap_smc_tms_mismatch    = stap_tms_mismatch_q[1];
  assign u_scan_if.jtag_stap_sep_tms_mismatch    = stap_tms_mismatch_q[2];
  assign u_scan_if.jtag_stap_extra0_tms_mismatch = stap_tms_mismatch_q[3];

  // Per-port host TRST assertion counters: one count per falling edge of the
  // port's forwarded TRST, whether or not TCK runs.
  logic [31:0] stap_io_trst_assert_count     = '0;
  logic [31:0] stap_smc_trst_assert_count    = '0;
  logic [31:0] stap_sep_trst_assert_count    = '0;
  logic [31:0] stap_extra0_trst_assert_count = '0;
  always @(negedge jtag_stap_io_trst_n)
    stap_io_trst_assert_count <= stap_io_trst_assert_count + 32'd1;
  always @(negedge jtag_stap_smc_trst_n)
    stap_smc_trst_assert_count <= stap_smc_trst_assert_count + 32'd1;
  always @(negedge jtag_stap_sep_trst_n)
    stap_sep_trst_assert_count <= stap_sep_trst_assert_count + 32'd1;
  always @(negedge jtag_stap_extra0_trst_n)
    stap_extra0_trst_assert_count <= stap_extra0_trst_assert_count + 32'd1;
  assign u_scan_if.jtag_stap_io_trst_assert_count     = stap_io_trst_assert_count;
  assign u_scan_if.jtag_stap_smc_trst_assert_count    = stap_smc_trst_assert_count;
  assign u_scan_if.jtag_stap_sep_trst_assert_count    = stap_sep_trst_assert_count;
  assign u_scan_if.jtag_stap_extra0_trst_assert_count = stap_extra0_trst_assert_count;

  // Downstream STAP TAPs: one ocah_jtag_if per STAP host port, wired from
  // the port's forwarded tck/tms/trst_n and its TDO; the shared
  // ocah_jtag_vip slave device answers on tdo, routed back into the host
  // TDI when the test sets dtp_scan_if.stap_<x>_ds_en (default 0 keeps
  // the wire loopback).

  assign u_stap_io_ds_if.tck        = jtag_stap_io_tck;
  assign u_stap_io_ds_if.tms        = jtag_stap_io_tms;
  assign u_stap_io_ds_if.trst_n     = jtag_stap_io_trst_n;
  assign u_stap_io_ds_if.tdi        = jtag_stap_io_tdo;
  assign jtag_stap_io_tdi           = u_stap_io_ds_if.tdo;
  assign jtag_stap_io_ds_en         = u_scan_if.stap_io_ds_en;

  assign u_stap_smc_ds_if.tck       = jtag_stap_smc_tck;
  assign u_stap_smc_ds_if.tms       = jtag_stap_smc_tms;
  assign u_stap_smc_ds_if.trst_n    = jtag_stap_smc_trst_n;
  assign u_stap_smc_ds_if.tdi       = jtag_stap_smc_tdo;
  assign jtag_stap_smc_tdi          = u_stap_smc_ds_if.tdo;
  assign jtag_stap_smc_ds_en        = u_scan_if.stap_smc_ds_en;

  assign u_stap_sep_ds_if.tck       = jtag_stap_sep_tck;
  assign u_stap_sep_ds_if.tms       = jtag_stap_sep_tms;
  assign u_stap_sep_ds_if.trst_n    = jtag_stap_sep_trst_n;
  assign u_stap_sep_ds_if.tdi       = jtag_stap_sep_tdo;
  assign jtag_stap_sep_tdi          = u_stap_sep_ds_if.tdo;
  assign jtag_stap_sep_ds_en        = u_scan_if.stap_sep_ds_en;

  assign u_stap_extra0_ds_if.tck    = jtag_stap_extra0_tck;
  assign u_stap_extra0_ds_if.tms    = jtag_stap_extra0_tms;
  assign u_stap_extra0_ds_if.trst_n = jtag_stap_extra0_trst_n;
  assign u_stap_extra0_ds_if.tdi    = jtag_stap_extra0_tdo;
  assign jtag_stap_extra0_tdi       = u_stap_extra0_ds_if.tdo;
  assign jtag_stap_extra0_ds_en     = u_scan_if.stap_extra0_ds_en;

  // JTAG2AXI response holds (dtp_tb_if j2a_b_hold, j2a_r_hold), registered
  // on the system clock so the VALID the bridge sees changes only on a
  // rising edge. Each bridge's B and R channel passes through a queue
  // between its responder and the bridge. While the queue is empty and its
  // hold bit clear, the channel is wired straight through. Otherwise the
  // queue takes the responder's responses while it has room, and shows the
  // bridge its oldest one only while the hold bit is clear. Channel 2t is
  // bridge t's B channel and 2t + 1 its R channel, in the bridge order of
  // sys_rst_on_ar_arm; the B payload is {id, resp, user} and the R payload
  // {id, data, resp, last, user} at the responder interface's widths.
  localparam int unsigned J2aHoldDepth = 4;
  localparam int unsigned J2aHoldChannels = 6;
  localparam int unsigned J2aHoldWidth = 99;
  logic [J2aHoldChannels-1:0] j2a_hold_en;
  logic [J2aHoldChannels-1:0] j2a_hold_d;
  logic [J2aHoldChannels-1:0] j2a_hold_rsp_valid;
  logic [J2aHoldChannels-1:0] j2a_hold_rsp_ready;
  logic [J2aHoldChannels-1:0] j2a_hold_dut_valid;
  logic [J2aHoldChannels-1:0] j2a_hold_dut_ready;
  logic [J2aHoldChannels-1:0][J2aHoldWidth-1:0] j2a_hold_rsp_data;
  logic [J2aHoldChannels-1:0][J2aHoldWidth-1:0] j2a_hold_dut_data;
  for (genvar c = 0; c < J2aHoldChannels; c++) begin : g_j2a_rsp_hold
    logic [J2aHoldDepth-1:0][J2aHoldWidth-1:0] queue;
    logic [$clog2(J2aHoldDepth+1)-1:0] count;
    logic [$clog2(J2aHoldDepth)-1:0] rd_ptr;
    logic [$clog2(J2aHoldDepth)-1:0] wr_ptr;
    logic through;
    logic push;
    logic pop;
    assign j2a_hold_d[c] = (c % 2 == 0) ? u_tb_if.j2a_b_hold[c/2] : u_tb_if.j2a_r_hold[c/2];
    assign through = (count == '0) && !j2a_hold_en[c];
    assign j2a_hold_dut_valid[c] =
        through ? j2a_hold_rsp_valid[c] : ((count != '0) && !j2a_hold_en[c]);
    assign j2a_hold_dut_data[c] = through ? j2a_hold_rsp_data[c] : queue[rd_ptr];
    assign j2a_hold_rsp_ready[c] =
        through ? j2a_hold_dut_ready[c] : (count < ($clog2(J2aHoldDepth+1))'(J2aHoldDepth));
    assign push = !through && j2a_hold_rsp_valid[c] && j2a_hold_rsp_ready[c];
    assign pop = !through && j2a_hold_dut_valid[c] && j2a_hold_dut_ready[c];
    always_ff @(posedge clk_i or negedge rst_n_i) begin
      if (!rst_n_i) begin
        count  <= '0;
        rd_ptr <= '0;
        wr_ptr <= '0;
      end else begin
        if (push) begin
          queue[wr_ptr] <= j2a_hold_rsp_data[c];
          wr_ptr <= wr_ptr + 1'b1;
        end
        if (pop) rd_ptr <= rd_ptr + 1'b1;
        count <= count + ($clog2(J2aHoldDepth+1))'(push) - ($clog2(J2aHoldDepth+1))'(pop);
      end
    end
    // The VALID the bridge sees falls only after its handshake, whatever the
    // hold bit does: a hold set while a response is shown fails here.
    `OCAH_SVA_ASSERT(DTP_J2A_HOLD_VALID_HELD,
                     (j2a_hold_dut_valid[c] && !j2a_hold_dut_ready[c]) |=> j2a_hold_dut_valid[c],
                     clk_i, !rst_n_i)
  end
  always_ff @(posedge clk_i or negedge pwr_on_rst_ni) begin
    if (!pwr_on_rst_ni) j2a_hold_en <= '0;
    else j2a_hold_en <= j2a_hold_d;
  end
  assign u_tb_if.smc_axi_b_held = g_j2a_rsp_hold[0].count;
  assign u_tb_if.smc_axi_r_held = g_j2a_rsp_hold[1].count;
  assign u_tb_if.smc_otp_b_held = g_j2a_rsp_hold[2].count;
  assign u_tb_if.smc_otp_r_held = g_j2a_rsp_hold[3].count;
  assign u_tb_if.sep_otp_b_held = g_j2a_rsp_hold[4].count;
  assign u_tb_if.sep_otp_r_held = g_j2a_rsp_hold[5].count;
  assign j2a_hold_rsp_valid = {u_sep_otp_slave_if.rvalid, u_sep_otp_slave_if.bvalid,
                               u_smc_otp_slave_if.rvalid, u_smc_otp_slave_if.bvalid,
                               u_smc_axi_slave_if.rvalid, u_smc_axi_slave_if.bvalid};
  assign j2a_hold_dut_ready = {sep_otp_axil_rready, sep_otp_axil_bready,
                               smc_otp_axil_rready, smc_otp_axil_bready,
                               m_axi_rready, m_axi_bready};
  assign j2a_hold_rsp_data[0] = J2aHoldWidth'({u_smc_axi_slave_if.bid, u_smc_axi_slave_if.bresp,
                                               u_smc_axi_slave_if.buser});
  assign j2a_hold_rsp_data[1] = {u_smc_axi_slave_if.rid, u_smc_axi_slave_if.rdata,
                                 u_smc_axi_slave_if.rresp, u_smc_axi_slave_if.rlast,
                                 u_smc_axi_slave_if.ruser};
  assign j2a_hold_rsp_data[2] = J2aHoldWidth'({u_smc_otp_slave_if.bid, u_smc_otp_slave_if.bresp,
                                               u_smc_otp_slave_if.buser});
  assign j2a_hold_rsp_data[3] = {u_smc_otp_slave_if.rid, u_smc_otp_slave_if.rdata,
                                 u_smc_otp_slave_if.rresp, u_smc_otp_slave_if.rlast,
                                 u_smc_otp_slave_if.ruser};
  assign j2a_hold_rsp_data[4] = J2aHoldWidth'({u_sep_otp_slave_if.bid, u_sep_otp_slave_if.bresp,
                                               u_sep_otp_slave_if.buser});
  assign j2a_hold_rsp_data[5] = {u_sep_otp_slave_if.rid, u_sep_otp_slave_if.rdata,
                                 u_sep_otp_slave_if.rresp, u_sep_otp_slave_if.rlast,
                                 u_sep_otp_slave_if.ruser};

  // SMC OTP AXI-Lite responder: the shared ocah_axi_vip responder (SV-UVM
  // slave agent or cocotb RAM) answers JTAG2AXI OTP traffic. The slave
  // interface carries the connection: the TB wires only the master-driven
  // signals in, and the responder drives the responder-side signals,
  // routed back to the DUT below. Error injection is programmed by
  // sequences via the responder's slave sequence.
  assign u_smc_otp_slave_if.awaddr   = 64'(smc_otp_axil_awaddr);
  assign u_smc_otp_slave_if.awprot   = smc_otp_axil_awprot;
  assign u_smc_otp_slave_if.awvalid  = smc_otp_axil_awvalid;
  assign u_smc_otp_slave_if.awid     = '0;
  assign u_smc_otp_slave_if.awlen    = '0;
  assign u_smc_otp_slave_if.awsize   = OtpAxilBeatSize;
  assign u_smc_otp_slave_if.awburst  = 2'b01;
  assign u_smc_otp_slave_if.awlock   = 1'b0;
  assign u_smc_otp_slave_if.awcache  = '0;
  assign u_smc_otp_slave_if.awqos    = '0;
  assign u_smc_otp_slave_if.awregion = '0;
  assign u_smc_otp_slave_if.awuser   = '0;
  assign u_smc_otp_slave_if.wdata    = 64'(smc_otp_axil_wdata);
  assign u_smc_otp_slave_if.wstrb    = 8'(smc_otp_axil_wstrb);
  assign u_smc_otp_slave_if.wlast    = 1'b1;
  assign u_smc_otp_slave_if.wuser    = '0;
  assign u_smc_otp_slave_if.wvalid   = smc_otp_axil_wvalid;
  assign u_smc_otp_slave_if.bready   = j2a_hold_rsp_ready[2];
  assign u_smc_otp_slave_if.araddr   = 64'(smc_otp_axil_araddr);
  assign u_smc_otp_slave_if.arprot   = smc_otp_axil_arprot;
  assign u_smc_otp_slave_if.arvalid  = smc_otp_axil_arvalid;
  assign u_smc_otp_slave_if.arid     = '0;
  assign u_smc_otp_slave_if.arlen    = '0;
  assign u_smc_otp_slave_if.arsize   = OtpAxilBeatSize;
  assign u_smc_otp_slave_if.arburst  = 2'b01;
  assign u_smc_otp_slave_if.arlock   = 1'b0;
  assign u_smc_otp_slave_if.arcache  = '0;
  assign u_smc_otp_slave_if.arqos    = '0;
  assign u_smc_otp_slave_if.arregion = '0;
  assign u_smc_otp_slave_if.aruser   = '0;
  assign u_smc_otp_slave_if.rready   = j2a_hold_rsp_ready[3];

  // Responder-side signals: agent driver -> DUT response inputs.
  assign smc_otp_axil_awready = u_smc_otp_slave_if.awready;
  assign smc_otp_axil_wready  = u_smc_otp_slave_if.wready;
  assign smc_otp_axil_bresp   = j2a_hold_dut_data[2][17:16];
  assign smc_otp_axil_bvalid  = j2a_hold_dut_valid[2];
  assign smc_otp_axil_arready = u_smc_otp_slave_if.arready;
  assign smc_otp_axil_rdata   = j2a_hold_dut_data[3][50:19];
  assign smc_otp_axil_rresp   = j2a_hold_dut_data[3][18:17];
  assign smc_otp_axil_rvalid  = j2a_hold_dut_valid[3];

  // SEP OTP AXI-Lite responder: the shared ocah_axi_vip responder
  // (same pattern as the SMC OTP port) answers JTAG2AXI SEP OTP traffic.
  assign u_sep_otp_slave_if.awaddr   = 64'(sep_otp_axil_awaddr);
  assign u_sep_otp_slave_if.awprot   = sep_otp_axil_awprot;
  assign u_sep_otp_slave_if.awvalid  = sep_otp_axil_awvalid;
  assign u_sep_otp_slave_if.awid     = '0;
  assign u_sep_otp_slave_if.awlen    = '0;
  assign u_sep_otp_slave_if.awsize   = OtpAxilBeatSize;
  assign u_sep_otp_slave_if.awburst  = 2'b01;
  assign u_sep_otp_slave_if.awlock   = 1'b0;
  assign u_sep_otp_slave_if.awcache  = '0;
  assign u_sep_otp_slave_if.awqos    = '0;
  assign u_sep_otp_slave_if.awregion = '0;
  assign u_sep_otp_slave_if.awuser   = '0;
  assign u_sep_otp_slave_if.wdata    = 64'(sep_otp_axil_wdata);
  assign u_sep_otp_slave_if.wstrb    = 8'(sep_otp_axil_wstrb);
  assign u_sep_otp_slave_if.wlast    = 1'b1;
  assign u_sep_otp_slave_if.wuser    = '0;
  assign u_sep_otp_slave_if.wvalid   = sep_otp_axil_wvalid;
  assign u_sep_otp_slave_if.bready   = j2a_hold_rsp_ready[4];
  assign u_sep_otp_slave_if.araddr   = 64'(sep_otp_axil_araddr);
  assign u_sep_otp_slave_if.arprot   = sep_otp_axil_arprot;
  assign u_sep_otp_slave_if.arvalid  = sep_otp_axil_arvalid;
  assign u_sep_otp_slave_if.arid     = '0;
  assign u_sep_otp_slave_if.arlen    = '0;
  assign u_sep_otp_slave_if.arsize   = OtpAxilBeatSize;
  assign u_sep_otp_slave_if.arburst  = 2'b01;
  assign u_sep_otp_slave_if.arlock   = 1'b0;
  assign u_sep_otp_slave_if.arcache  = '0;
  assign u_sep_otp_slave_if.arqos    = '0;
  assign u_sep_otp_slave_if.arregion = '0;
  assign u_sep_otp_slave_if.aruser   = '0;
  assign u_sep_otp_slave_if.rready   = j2a_hold_rsp_ready[5];

  // Responder-side signals: agent driver -> DUT response inputs.
  assign sep_otp_axil_awready = u_sep_otp_slave_if.awready;
  assign sep_otp_axil_wready  = u_sep_otp_slave_if.wready;
  assign sep_otp_axil_bresp   = j2a_hold_dut_data[4][17:16];
  assign sep_otp_axil_bvalid  = j2a_hold_dut_valid[4];
  assign sep_otp_axil_arready = u_sep_otp_slave_if.arready;
  assign sep_otp_axil_rdata   = j2a_hold_dut_data[5][50:19];
  assign sep_otp_axil_rresp   = j2a_hold_dut_data[5][18:17];
  assign sep_otp_axil_rvalid  = j2a_hold_dut_valid[5];

  // SMC fabric AXI4 responder: the shared ocah_axi_vip responder (same
  // pattern as the SMC OTP port) answers JTAG2AXI fabric traffic. The
  // slave interface carries the connection: the TB wires only the
  // master-driven signals in, and the responder drives the responder-side
  // signals, routed back to the DUT below. Error injection and backdoor
  // memory access are programmed by sequences via the responder's slave
  // sequence.
  assign u_smc_axi_slave_if.awid     = 16'(m_axi_awid);
  assign u_smc_axi_slave_if.awaddr   = 64'(m_axi_awaddr);
  assign u_smc_axi_slave_if.awlen    = m_axi_awlen;
  assign u_smc_axi_slave_if.awsize   = m_axi_awsize;
  assign u_smc_axi_slave_if.awburst  = m_axi_awburst;
  assign u_smc_axi_slave_if.awlock   = m_axi_awlock;
  assign u_smc_axi_slave_if.awcache  = m_axi_awcache;
  assign u_smc_axi_slave_if.awprot   = m_axi_awprot;
  assign u_smc_axi_slave_if.awqos    = m_axi_awqos;
  assign u_smc_axi_slave_if.awregion = m_axi_awregion;
  assign u_smc_axi_slave_if.awuser   = 16'(m_axi_awuser);
  assign u_smc_axi_slave_if.awvalid  = m_axi_awvalid;
  assign u_smc_axi_slave_if.wdata    = m_axi_wdata;
  assign u_smc_axi_slave_if.wstrb    = m_axi_wstrb;
  assign u_smc_axi_slave_if.wlast    = m_axi_wlast;
  assign u_smc_axi_slave_if.wuser    = 16'(m_axi_wuser);
  assign u_smc_axi_slave_if.wvalid   = m_axi_wvalid;
  assign u_smc_axi_slave_if.bready   = j2a_hold_rsp_ready[0];
  assign u_smc_axi_slave_if.arid     = 16'(m_axi_arid);
  assign u_smc_axi_slave_if.araddr   = 64'(m_axi_araddr);
  assign u_smc_axi_slave_if.arlen    = m_axi_arlen;
  assign u_smc_axi_slave_if.arsize   = m_axi_arsize;
  assign u_smc_axi_slave_if.arburst  = m_axi_arburst;
  assign u_smc_axi_slave_if.arlock   = m_axi_arlock;
  assign u_smc_axi_slave_if.arcache  = m_axi_arcache;
  assign u_smc_axi_slave_if.arprot   = m_axi_arprot;
  assign u_smc_axi_slave_if.arqos    = m_axi_arqos;
  assign u_smc_axi_slave_if.arregion = m_axi_arregion;
  assign u_smc_axi_slave_if.aruser   = 16'(m_axi_aruser);
  assign u_smc_axi_slave_if.arvalid  = m_axi_arvalid;
  assign u_smc_axi_slave_if.rready   = j2a_hold_rsp_ready[1];

  // Responder-side signals: agent driver -> DUT response inputs.
  assign m_axi_awready = u_smc_axi_slave_if.awready;
  assign m_axi_wready  = u_smc_axi_slave_if.wready;
  assign m_axi_bid     = j2a_hold_dut_data[0][19:18];
  assign m_axi_bresp   = j2a_hold_dut_data[0][17:16];
  assign m_axi_buser   = j2a_hold_dut_data[0][dtp_dv_cfg_pkg::SmcAxiUserWidth-1:0];
  assign m_axi_bvalid  = j2a_hold_dut_valid[0];
  assign m_axi_arready = u_smc_axi_slave_if.arready;
  assign m_axi_rid     = j2a_hold_dut_data[1][84:83];
  assign m_axi_rdata   = j2a_hold_dut_data[1][82:19];
  assign m_axi_rresp   = j2a_hold_dut_data[1][18:17];
  assign m_axi_rlast   = j2a_hold_dut_data[1][16] && m_axi_rvalid;
  assign m_axi_ruser   = j2a_hold_dut_data[1][dtp_dv_cfg_pkg::SmcAxiUserWidth-1:0];
  assign m_axi_rvalid  = j2a_hold_dut_valid[1];

  // Shared-VIP passive monitor interfaces at the default geometry (the
  // SV-UVM layer sees one `virtual ocah_axi_if` type and masks in its cfg;
  // cocotb binds them through OcahAxiConfig at the real geometry).
  assign u_smc_otp_axil_if.awaddr   = 64'(smc_otp_axil_awaddr);
  assign u_smc_otp_axil_if.awprot   = smc_otp_axil_awprot;
  assign u_smc_otp_axil_if.awvalid  = smc_otp_axil_awvalid;
  assign u_smc_otp_axil_if.awready  = smc_otp_axil_awready;
  assign u_smc_otp_axil_if.awid     = '0;
  assign u_smc_otp_axil_if.awlen    = '0;
  assign u_smc_otp_axil_if.awsize   = OtpAxilBeatSize;
  assign u_smc_otp_axil_if.awburst  = 2'b01;
  assign u_smc_otp_axil_if.awlock   = 1'b0;
  assign u_smc_otp_axil_if.awcache  = '0;
  assign u_smc_otp_axil_if.awqos    = '0;
  assign u_smc_otp_axil_if.awregion = '0;
  assign u_smc_otp_axil_if.awuser   = '0;
  assign u_smc_otp_axil_if.wdata    = 64'(smc_otp_axil_wdata);
  assign u_smc_otp_axil_if.wstrb    = 8'(smc_otp_axil_wstrb);
  assign u_smc_otp_axil_if.wlast    = 1'b1;
  assign u_smc_otp_axil_if.wuser    = '0;
  assign u_smc_otp_axil_if.wvalid   = smc_otp_axil_wvalid;
  assign u_smc_otp_axil_if.wready   = smc_otp_axil_wready;
  assign u_smc_otp_axil_if.bid      = '0;
  assign u_smc_otp_axil_if.bresp    = smc_otp_axil_bresp;
  assign u_smc_otp_axil_if.buser    = '0;
  assign u_smc_otp_axil_if.bvalid   = smc_otp_axil_bvalid;
  assign u_smc_otp_axil_if.bready   = smc_otp_axil_bready;
  assign u_smc_otp_axil_if.araddr   = 64'(smc_otp_axil_araddr);
  assign u_smc_otp_axil_if.arprot   = smc_otp_axil_arprot;
  assign u_smc_otp_axil_if.arvalid  = smc_otp_axil_arvalid;
  assign u_smc_otp_axil_if.arready  = smc_otp_axil_arready;
  assign u_smc_otp_axil_if.arid     = '0;
  assign u_smc_otp_axil_if.arlen    = '0;
  assign u_smc_otp_axil_if.arsize   = OtpAxilBeatSize;
  assign u_smc_otp_axil_if.arburst  = 2'b01;
  assign u_smc_otp_axil_if.arlock   = 1'b0;
  assign u_smc_otp_axil_if.arcache  = '0;
  assign u_smc_otp_axil_if.arqos    = '0;
  assign u_smc_otp_axil_if.arregion = '0;
  assign u_smc_otp_axil_if.aruser   = '0;
  assign u_smc_otp_axil_if.rid      = '0;
  assign u_smc_otp_axil_if.rdata    = 64'(smc_otp_axil_rdata);
  assign u_smc_otp_axil_if.rresp    = smc_otp_axil_rresp;
  assign u_smc_otp_axil_if.rlast    = 1'b1;
  assign u_smc_otp_axil_if.ruser    = '0;
  assign u_smc_otp_axil_if.rvalid   = smc_otp_axil_rvalid;
  assign u_smc_otp_axil_if.rready   = smc_otp_axil_rready;

  assign u_sep_otp_axil_if.awaddr   = 64'(sep_otp_axil_awaddr);
  assign u_sep_otp_axil_if.awprot   = sep_otp_axil_awprot;
  assign u_sep_otp_axil_if.awvalid  = sep_otp_axil_awvalid;
  assign u_sep_otp_axil_if.awready  = sep_otp_axil_awready;
  assign u_sep_otp_axil_if.awid     = '0;
  assign u_sep_otp_axil_if.awlen    = '0;
  assign u_sep_otp_axil_if.awsize   = OtpAxilBeatSize;
  assign u_sep_otp_axil_if.awburst  = 2'b01;
  assign u_sep_otp_axil_if.awlock   = 1'b0;
  assign u_sep_otp_axil_if.awcache  = '0;
  assign u_sep_otp_axil_if.awqos    = '0;
  assign u_sep_otp_axil_if.awregion = '0;
  assign u_sep_otp_axil_if.awuser   = '0;
  assign u_sep_otp_axil_if.wdata    = 64'(sep_otp_axil_wdata);
  assign u_sep_otp_axil_if.wstrb    = 8'(sep_otp_axil_wstrb);
  assign u_sep_otp_axil_if.wlast    = 1'b1;
  assign u_sep_otp_axil_if.wuser    = '0;
  assign u_sep_otp_axil_if.wvalid   = sep_otp_axil_wvalid;
  assign u_sep_otp_axil_if.wready   = sep_otp_axil_wready;
  assign u_sep_otp_axil_if.bid      = '0;
  assign u_sep_otp_axil_if.bresp    = sep_otp_axil_bresp;
  assign u_sep_otp_axil_if.buser    = '0;
  assign u_sep_otp_axil_if.bvalid   = sep_otp_axil_bvalid;
  assign u_sep_otp_axil_if.bready   = sep_otp_axil_bready;
  assign u_sep_otp_axil_if.araddr   = 64'(sep_otp_axil_araddr);
  assign u_sep_otp_axil_if.arprot   = sep_otp_axil_arprot;
  assign u_sep_otp_axil_if.arvalid  = sep_otp_axil_arvalid;
  assign u_sep_otp_axil_if.arready  = sep_otp_axil_arready;
  assign u_sep_otp_axil_if.arid     = '0;
  assign u_sep_otp_axil_if.arlen    = '0;
  assign u_sep_otp_axil_if.arsize   = OtpAxilBeatSize;
  assign u_sep_otp_axil_if.arburst  = 2'b01;
  assign u_sep_otp_axil_if.arlock   = 1'b0;
  assign u_sep_otp_axil_if.arcache  = '0;
  assign u_sep_otp_axil_if.arqos    = '0;
  assign u_sep_otp_axil_if.arregion = '0;
  assign u_sep_otp_axil_if.aruser   = '0;
  assign u_sep_otp_axil_if.rid      = '0;
  assign u_sep_otp_axil_if.rdata    = 64'(sep_otp_axil_rdata);
  assign u_sep_otp_axil_if.rresp    = sep_otp_axil_rresp;
  assign u_sep_otp_axil_if.rlast    = 1'b1;
  assign u_sep_otp_axil_if.ruser    = '0;
  assign u_sep_otp_axil_if.rvalid   = sep_otp_axil_rvalid;
  assign u_sep_otp_axil_if.rready   = sep_otp_axil_rready;

  assign u_m_axi_if.awid     = 16'(m_axi_awid);
  assign u_m_axi_if.awaddr   = 64'(m_axi_awaddr);
  assign u_m_axi_if.awlen    = m_axi_awlen;
  assign u_m_axi_if.awsize   = m_axi_awsize;
  assign u_m_axi_if.awburst  = m_axi_awburst;
  assign u_m_axi_if.awlock   = m_axi_awlock;
  assign u_m_axi_if.awcache  = m_axi_awcache;
  assign u_m_axi_if.awprot   = m_axi_awprot;
  assign u_m_axi_if.awqos    = m_axi_awqos;
  assign u_m_axi_if.awregion = m_axi_awregion;
  assign u_m_axi_if.awuser   = 16'(m_axi_awuser);
  assign u_m_axi_if.awvalid  = m_axi_awvalid;
  assign u_m_axi_if.awready  = m_axi_awready;
  assign u_m_axi_if.wdata    = m_axi_wdata;
  assign u_m_axi_if.wstrb    = m_axi_wstrb;
  assign u_m_axi_if.wlast    = m_axi_wlast;
  assign u_m_axi_if.wuser    = 16'(m_axi_wuser);
  assign u_m_axi_if.wvalid   = m_axi_wvalid;
  assign u_m_axi_if.wready   = m_axi_wready;
  assign u_m_axi_if.bid      = 16'(m_axi_bid);
  assign u_m_axi_if.bresp    = m_axi_bresp;
  assign u_m_axi_if.buser    = 16'(m_axi_buser);
  assign u_m_axi_if.bvalid   = m_axi_bvalid;
  assign u_m_axi_if.bready   = m_axi_bready;
  assign u_m_axi_if.arid     = 16'(m_axi_arid);
  assign u_m_axi_if.araddr   = 64'(m_axi_araddr);
  assign u_m_axi_if.arlen    = m_axi_arlen;
  assign u_m_axi_if.arsize   = m_axi_arsize;
  assign u_m_axi_if.arburst  = m_axi_arburst;
  assign u_m_axi_if.arlock   = m_axi_arlock;
  assign u_m_axi_if.arcache  = m_axi_arcache;
  assign u_m_axi_if.arprot   = m_axi_arprot;
  assign u_m_axi_if.arqos    = m_axi_arqos;
  assign u_m_axi_if.arregion = m_axi_arregion;
  assign u_m_axi_if.aruser   = 16'(m_axi_aruser);
  assign u_m_axi_if.arvalid  = m_axi_arvalid;
  assign u_m_axi_if.arready  = m_axi_arready;
  assign u_m_axi_if.rid      = 16'(m_axi_rid);
  assign u_m_axi_if.rdata    = m_axi_rdata;
  assign u_m_axi_if.rresp    = m_axi_rresp;
  assign u_m_axi_if.rlast    = m_axi_rlast;
  assign u_m_axi_if.ruser    = 16'(m_axi_ruser);
  assign u_m_axi_if.rvalid   = m_axi_rvalid;
  assign u_m_axi_if.rready   = m_axi_rready;

  // Request-VALID-high cycle counter mirrors for sequences (no-activity
  // security-gating evidence sampled from the bus pins).
  assign u_tb_if.smc_axi_awvalid_count      = smc_axi_awvalid_count;
  assign u_tb_if.smc_axi_wvalid_count       = smc_axi_wvalid_count;
  assign u_tb_if.smc_axi_arvalid_count      = smc_axi_arvalid_count;
  assign u_tb_if.smc_otp_axil_awvalid_count = smc_otp_axil_awvalid_count;
  assign u_tb_if.smc_otp_axil_wvalid_count  = smc_otp_axil_wvalid_count;
  assign u_tb_if.smc_otp_axil_arvalid_count = smc_otp_axil_arvalid_count;
  assign u_tb_if.sep_otp_axil_awvalid_count = sep_otp_axil_awvalid_count;
  assign u_tb_if.sep_otp_axil_wvalid_count  = sep_otp_axil_wvalid_count;
  assign u_tb_if.sep_otp_axil_arvalid_count = sep_otp_axil_arvalid_count;
  assign u_tb_if.smc_axi_bvalid_count       = smc_axi_bvalid_count;
  assign u_tb_if.smc_axi_rvalid_count       = smc_axi_rvalid_count;
  assign u_tb_if.smc_otp_axil_bvalid_count  = smc_otp_axil_bvalid_count;
  assign u_tb_if.smc_otp_axil_rvalid_count  = smc_otp_axil_rvalid_count;
  assign u_tb_if.sep_otp_axil_bvalid_count  = sep_otp_axil_bvalid_count;
  assign u_tb_if.sep_otp_axil_rvalid_count  = sep_otp_axil_rvalid_count;

  // Bridge-port READY-stall counter mirrors for sequences.
  assign u_tb_if.smc_axi_aw_stall_count      = smc_axi_aw_stall_count;
  assign u_tb_if.smc_axi_w_stall_count       = smc_axi_w_stall_count;
  assign u_tb_if.smc_axi_ar_stall_count      = smc_axi_ar_stall_count;
  assign u_tb_if.smc_otp_axil_aw_stall_count = smc_otp_axil_aw_stall_count;
  assign u_tb_if.smc_otp_axil_w_stall_count  = smc_otp_axil_w_stall_count;
  assign u_tb_if.smc_otp_axil_ar_stall_count = smc_otp_axil_ar_stall_count;
  assign u_tb_if.sep_otp_axil_aw_stall_count = sep_otp_axil_aw_stall_count;
  assign u_tb_if.sep_otp_axil_w_stall_count  = sep_otp_axil_w_stall_count;
  assign u_tb_if.sep_otp_axil_ar_stall_count = sep_otp_axil_ar_stall_count;
  assign u_tb_if.smc_axi_open_request_count      = smc_axi_open_request_count;
  assign u_tb_if.smc_otp_axil_open_request_count = smc_otp_axil_open_request_count;
  assign u_tb_if.sep_otp_axil_open_request_count = sep_otp_axil_open_request_count;

  // XTRIG CSR AXI-Lite initiator: the shared ocah_axi_vip master (SV-UVM
  // agent or cocotb BFM) drives the CSR port (the initiator mirror of the
  // slave-port pattern: the master drives the request-side signals on the
  // master interface, routed out to the DUT here, and the TB wires only
  // the DUT-driven response signals back in).
  assign xtrig_axil_awaddr  = u_xtrig_master_if.awaddr[31:0];
  assign xtrig_axil_awprot  = u_xtrig_master_if.awprot;
  assign xtrig_axil_awvalid = u_xtrig_master_if.awvalid;
  assign xtrig_axil_wdata   = u_xtrig_master_if.wdata[31:0];
  assign xtrig_axil_wstrb   = u_xtrig_master_if.wstrb[3:0];
  assign xtrig_axil_wvalid  = u_xtrig_master_if.wvalid;
  assign xtrig_axil_bready  = u_xtrig_master_if.bready;
  assign xtrig_axil_araddr  = u_xtrig_master_if.araddr[31:0];
  assign xtrig_axil_arprot  = u_xtrig_master_if.arprot;
  assign xtrig_axil_arvalid = u_xtrig_master_if.arvalid;
  assign xtrig_axil_rready  = u_xtrig_master_if.rready;

  // Response-side signals: DUT subordinate -> agent driver/monitor.
  assign u_xtrig_master_if.awready = xtrig_axil_awready;
  assign u_xtrig_master_if.wready  = xtrig_axil_wready;
  assign u_xtrig_master_if.bresp   = xtrig_axil_bresp;
  assign u_xtrig_master_if.bvalid  = xtrig_axil_bvalid;
  assign u_xtrig_master_if.bid     = '0;
  assign u_xtrig_master_if.buser   = '0;
  assign u_xtrig_master_if.arready = xtrig_axil_arready;
  assign u_xtrig_master_if.rdata   = 64'(xtrig_axil_rdata);
  assign u_xtrig_master_if.rresp   = xtrig_axil_rresp;
  assign u_xtrig_master_if.rvalid  = xtrig_axil_rvalid;
  assign u_xtrig_master_if.rid     = '0;
  assign u_xtrig_master_if.rlast   = 1'b1;
  assign u_xtrig_master_if.ruser   = '0;

  assign u_xtrig_axil_if.awaddr   = 64'(xtrig_axil_awaddr);
  assign u_xtrig_axil_if.awprot   = xtrig_axil_awprot;
  assign u_xtrig_axil_if.awvalid  = xtrig_axil_awvalid;
  assign u_xtrig_axil_if.awready  = xtrig_axil_awready;
  assign u_xtrig_axil_if.awid     = '0;
  assign u_xtrig_axil_if.awlen    = '0;
  assign u_xtrig_axil_if.awsize   = 3'd2;
  assign u_xtrig_axil_if.awburst  = 2'b01;
  assign u_xtrig_axil_if.awlock   = 1'b0;
  assign u_xtrig_axil_if.awcache  = '0;
  assign u_xtrig_axil_if.awqos    = '0;
  assign u_xtrig_axil_if.awregion = '0;
  assign u_xtrig_axil_if.awuser   = '0;
  assign u_xtrig_axil_if.wdata    = 64'(xtrig_axil_wdata);
  assign u_xtrig_axil_if.wstrb    = 8'(xtrig_axil_wstrb);
  assign u_xtrig_axil_if.wlast    = 1'b1;
  assign u_xtrig_axil_if.wuser    = '0;
  assign u_xtrig_axil_if.wvalid   = xtrig_axil_wvalid;
  assign u_xtrig_axil_if.wready   = xtrig_axil_wready;
  assign u_xtrig_axil_if.bid      = '0;
  assign u_xtrig_axil_if.bresp    = xtrig_axil_bresp;
  assign u_xtrig_axil_if.buser    = '0;
  assign u_xtrig_axil_if.bvalid   = xtrig_axil_bvalid;
  assign u_xtrig_axil_if.bready   = xtrig_axil_bready;
  assign u_xtrig_axil_if.araddr   = 64'(xtrig_axil_araddr);
  assign u_xtrig_axil_if.arprot   = xtrig_axil_arprot;
  assign u_xtrig_axil_if.arvalid  = xtrig_axil_arvalid;
  assign u_xtrig_axil_if.arready  = xtrig_axil_arready;
  assign u_xtrig_axil_if.arid     = '0;
  assign u_xtrig_axil_if.arlen    = '0;
  assign u_xtrig_axil_if.arsize   = 3'd2;
  assign u_xtrig_axil_if.arburst  = 2'b01;
  assign u_xtrig_axil_if.arlock   = 1'b0;
  assign u_xtrig_axil_if.arcache  = '0;
  assign u_xtrig_axil_if.arqos    = '0;
  assign u_xtrig_axil_if.arregion = '0;
  assign u_xtrig_axil_if.aruser   = '0;
  assign u_xtrig_axil_if.rid      = '0;
  assign u_xtrig_axil_if.rdata    = 64'(xtrig_axil_rdata);
  assign u_xtrig_axil_if.rresp    = xtrig_axil_rresp;
  assign u_xtrig_axil_if.rlast    = 1'b1;
  assign u_xtrig_axil_if.ruser    = '0;
  assign u_xtrig_axil_if.rvalid   = xtrig_axil_rvalid;
  assign u_xtrig_axil_if.rready   = xtrig_axil_rready;

  // XTRIG CSR request-VALID-high cycle counter, stall-counter, and
  // occupancy-counter mirrors for sequences.
  assign u_tb_if.xtrig_axil_awvalid_count  = xtrig_axil_awvalid_count;
  assign u_tb_if.xtrig_axil_wvalid_count   = xtrig_axil_wvalid_count;
  assign u_tb_if.xtrig_axil_arvalid_count  = xtrig_axil_arvalid_count;
  assign u_tb_if.xtrig_axil_aw_stall_count = xtrig_axil_aw_stall_count;
  assign u_tb_if.xtrig_axil_ar_stall_count = xtrig_axil_ar_stall_count;
  assign u_tb_if.xtrig_axil_w_stall_count  = xtrig_axil_w_stall_count;
  assign u_tb_if.xtrig_axil_aw_open_stall_count  = xtrig_axil_aw_open_stall_count;
  assign u_tb_if.xtrig_axil_aw_open_accept_count = xtrig_axil_aw_open_accept_count;
  assign u_tb_if.xtrig_axil_ar_open_stall_count  = xtrig_axil_ar_open_stall_count;
  assign u_tb_if.xtrig_axil_ar_open_accept_count = xtrig_axil_ar_open_accept_count;
  assign u_tb_if.xtrig_axil_spill_err_count = xtrig_axil_spill_err_count;
  assign u_tb_if.xtrig_axil_w_spill_full_count = xtrig_axil_w_spill_full_count;
  assign u_tb_if.xtrig_axil_r_spill_full_count = xtrig_axil_r_spill_full_count;
  assign u_tb_if.xtrig_demux_aw_stall_count = xtrig_demux_aw_stall_count;
  assign u_tb_if.xtrig_demux_w_stall_count  = xtrig_demux_w_stall_count;
  assign u_tb_if.xtrig_demux_ar_stall_count = xtrig_demux_ar_stall_count;
  assign u_tb_if.xtrig_demux_aw_open_stall_count  = xtrig_demux_aw_open_stall_count;
  assign u_tb_if.xtrig_demux_aw_open_accept_count = xtrig_demux_aw_open_accept_count;
  assign u_tb_if.xtrig_demux_ar_open_stall_count  = xtrig_demux_ar_open_stall_count;
  assign u_tb_if.xtrig_demux_ar_open_accept_count = xtrig_demux_ar_open_accept_count;

  // XTRIG crossbar demux state (the single subordinate port's AXI-Lite
  // demux) and the external CTP busy flops, sampled from the DUT.
  assign u_tb_if.xtrig_demux_aw_lock   = xtrig_dmx_aw_lock;
  assign u_tb_if.xtrig_demux_w_pending = ~u_dut.u_cross_trigger_network.u_axil_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux.w_fifo_empty;
  for (genvar ctp = 0; ctp < dtp_dv_cfg_pkg::NumCtp; ctp++) begin : gen_xtrig_ctp_busy
    assign u_tb_if.xtrig_ctp_busy[ctp] = u_dut.u_cross_trigger_network.gen_ext_ctp[ctp].u_ctp.busy_o;
  end

  // Cross-trigger CTM/CTP pin surface: sequences drive the request-side
  // vectors and observe the DUT-driven vectors through dtp_xtrig_if (init
  // '0 = quiescent).
  assign xtrig_ctm_src_ack     = u_xtrig_if.xtrig_ctm_src_ack;
  assign xtrig_ctm_dst_req     = u_xtrig_if.xtrig_ctm_dst_req;
  assign xtrig_ctp_req_in_din  = u_xtrig_if.xtrig_ctp_req_in_din;
  assign xtrig_ctp_ack_in_din  = u_xtrig_if.xtrig_ctp_ack_in_din;
  assign xtrig_ctp_ack_out_din = u_xtrig_if.xtrig_ctp_ack_out_din;

  // CT_Req_out shared wires. A chiplet driver pulls towards the level
  // opposite its wire's pull; a pad in the group leaves its private wire.
  for (genvar ctp = 0; ctp < dtp_dv_cfg_pkg::NumCtp; ctp++) begin : gen_xtrig_ctp_wire
    ocah_open_drain_bus #(
      .NUM_DRIVERS (2)
    ) u_wire (
      .pull_i     (u_xtrig_if.xtrig_ctp_wire_pull[ctp]),
      .dout_i     ({~u_xtrig_if.xtrig_ctp_wire_pull[ctp], xtrig_ctp_req_out_dout[ctp]}),
      .dout_en_i  ({u_xtrig_if.xtrig_ctp_wire_ext_assert[ctp], xtrig_ctp_req_out_dout_en[ctp]}
                   & {2{~u_xtrig_if.xtrig_ctp_wire_group[ctp]}}),
      .wire_o     (xtrig_ctp_wire_private[ctp]),
      .mismatch_o (xtrig_ctp_wire_private_mismatch[ctp])
    );
    assign xtrig_ctp_req_out_din[ctp] = u_xtrig_if.xtrig_ctp_wire_group[ctp]
        ? xtrig_ctp_wire_group_wire : xtrig_ctp_wire_private[ctp];
    assign u_xtrig_if.xtrig_ctp_wire_mismatch[ctp] = u_xtrig_if.xtrig_ctp_wire_group[ctp]
        ? xtrig_ctp_wire_group_mismatch : xtrig_ctp_wire_private_mismatch[ctp];
    assign xtrig_ctp_ct_dst[ctp] = u_dut.u_cross_trigger_network.gen_ext_ctp[ctp].u_ctp.ct_dst_o;
    assign xtrig_ctp_invert[ctp] = u_dut.u_cross_trigger_network.gen_ext_ctp[ctp].u_ctp.invert;
  end

  ocah_open_drain_bus #(
    .NUM_DRIVERS (2 * dtp_dv_cfg_pkg::NumCtp)
  ) u_xtrig_ctp_group_wire (
    .pull_i     (u_xtrig_if.xtrig_ctp_wire_group_pull),
    .dout_i     ({{dtp_dv_cfg_pkg::NumCtp{~u_xtrig_if.xtrig_ctp_wire_group_pull}},
                  xtrig_ctp_req_out_dout}),
    .dout_en_i  ({u_xtrig_if.xtrig_ctp_wire_ext_assert & u_xtrig_if.xtrig_ctp_wire_group,
                  xtrig_ctp_req_out_dout_en & u_xtrig_if.xtrig_ctp_wire_group}),
    .wire_o     (xtrig_ctp_wire_group_wire),
    .mismatch_o (xtrig_ctp_wire_group_mismatch)
  );

  for (genvar ict = 0; ict < dtp_dv_cfg_pkg::NumIntCt; ict++) begin : gen_xtrig_int_ct_dst
    assign xtrig_int_ct_dst[ict] =
        u_dut.u_cross_trigger_network.gen_int_ctp[ict].u_int_ctp_core.ct_dst_o;
    assign u_xtrig_if.xtrig_int_ct_src[ict] =
        u_dut.u_cross_trigger_network.gen_int_ctp[ict].u_int_ctp_core.ct_src_i;
    assign xtrig_int_toggle[ict] =
        (u_dut.u_cross_trigger_network.gen_int_ctp[ict].u_int_ctp_core.mode_i
         == cross_trigger_port_pkg::MODE_TOGGLE);
    assign xtrig_int_stretch[ict] =
        u_dut.u_cross_trigger_network.gen_int_ctp[ict].u_int_ctp_core.stretch_mult_i;
  end

  // The internal-lane levels at the previous clk_i edge, as the peer of each
  // lane sees them. The DUT reset does not reset them, so a lane level that
  // reset drops is a level change at the peer.
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0] xtrig_ctm_src_req_q;
  logic [dtp_dv_cfg_pkg::NumIntCt-1:0] xtrig_ctm_dst_req_q;
  always_ff @(posedge clk_i) begin
    xtrig_ctm_src_req_q <= xtrig_ctm_src_req;
    xtrig_ctm_dst_req_q <= xtrig_ctm_dst_req;
  end
  assign u_xtrig_if.xtrig_ctm_src_req_edge = xtrig_ctm_src_req ^ xtrig_ctm_src_req_q;
  assign u_xtrig_if.xtrig_ctm_dst_req_edge = xtrig_ctm_dst_req ^ xtrig_ctm_dst_req_q;
  assign u_xtrig_if.xtrig_ctm_src_trig =
      (xtrig_ctm_src_req & ~dtp_dv_cfg_pkg::IntCtToggleMask)
      | (u_xtrig_if.xtrig_ctm_src_req_edge & dtp_dv_cfg_pkg::IntCtToggleMask);
  assign u_xtrig_if.xtrig_ctm_dst_trig =
      (xtrig_ctm_dst_req & ~dtp_dv_cfg_pkg::IntCtToggleMask)
      | (u_xtrig_if.xtrig_ctm_dst_req_edge & dtp_dv_cfg_pkg::IntCtToggleMask);

  assign u_xtrig_if.xtrig_ctp_req_out_din     = xtrig_ctp_req_out_din;
  assign u_xtrig_if.xtrig_ctp_ct_dst          = xtrig_ctp_ct_dst;
  assign u_xtrig_if.xtrig_int_ct_dst          = xtrig_int_ct_dst;
  assign u_xtrig_if.xtrig_ctm_src_req         = xtrig_ctm_src_req;
  assign u_xtrig_if.xtrig_ctm_dst_ack         = xtrig_ctm_dst_ack;
  assign u_xtrig_if.xtrig_ctp_req_out_dout    = xtrig_ctp_req_out_dout;
  assign u_xtrig_if.xtrig_ctp_req_out_dout_en = xtrig_ctp_req_out_dout_en;
  assign u_xtrig_if.xtrig_ctp_req_out_din_en  = xtrig_ctp_req_out_din_en;
  assign u_xtrig_if.xtrig_ctp_req_in_dout     = xtrig_ctp_req_in_dout;
  assign u_xtrig_if.xtrig_ctp_req_in_dout_en  = xtrig_ctp_req_in_dout_en;
  assign u_xtrig_if.xtrig_ctp_req_in_din_en   = xtrig_ctp_req_in_din_en;
  assign u_xtrig_if.xtrig_ctp_ack_in_dout     = xtrig_ctp_ack_in_dout;
  assign u_xtrig_if.xtrig_ctp_ack_in_dout_en  = xtrig_ctp_ack_in_dout_en;
  assign u_xtrig_if.xtrig_ctp_ack_in_din_en   = xtrig_ctp_ack_in_din_en;
  assign u_xtrig_if.xtrig_ctp_ack_out_dout    = xtrig_ctp_ack_out_dout;
  assign u_xtrig_if.xtrig_ctp_ack_out_dout_en = xtrig_ctp_ack_out_dout_en;
  assign u_xtrig_if.xtrig_ctp_ack_out_din_en  = xtrig_ctp_ack_out_din_en;

  // ------------------------------------------------------------------
  // Protocol SVA checkers (ocah_jtag_vip/sva, ocah_axi_vip/sva, and the
  // STAP host-leg rules of tb/dtp_stap_host_sva.sv and the data rules of
  // tb/dtp_axi_data_known_sva.sv), shared by both frameworks. The
  // two-state rules run on every simulator (Verilator evaluates them under
  // --assert); the X-hygiene rules run only on a four-state simulator.
  // dtp_tb_if.jtag_sva_en / axi_sva_en are the runtime suppress knobs.
  // ------------------------------------------------------------------
  // Primary TAP pins plus the exported one-hot TAP state, reset with the TAP
  // controller on jtag_tap_rst_n. A build without the TAP holds the state at
  // Test-Logic-Reset, so the state rules apply only with the TAP.
  ocah_jtag_sva #(
    .EN_STATE_RULES(dtp_dv_cfg_pkg::JtagEnable)
  ) u_jtag_ptap_sva (
    .tck         (jtag_tck),
    .tms         (jtag_tms),
    .tdi         (jtag_tdi),
    .trst_n      (jtag_tap_rst_n),
    .tdo         (jtag_tdo),
    .tdo_oen     (jtag_tdo_oen),
    .en_i        (u_tb_if.jtag_sva_en),
    .tap_state_i (jtag_ptap_state)
  );

  // STAP host legs, each timed and reset by its own forwarded TCK and TRST.
  dtp_stap_host_sva u_stap_io_host_sva (
    .tck    (jtag_stap_io_tck),
    .trst_n (jtag_stap_io_trst_n),
    .tms    (jtag_stap_io_tms),
    .tdo    (jtag_stap_io_tdo),
    .tdo_oen(jtag_stap_io_tdo_oen),
    .en_i   (u_tb_if.jtag_sva_en)
  );

  dtp_stap_host_sva u_stap_smc_host_sva (
    .tck    (jtag_stap_smc_tck),
    .trst_n (jtag_stap_smc_trst_n),
    .tms    (jtag_stap_smc_tms),
    .tdo    (jtag_stap_smc_tdo),
    .tdo_oen(jtag_stap_smc_tdo_oen),
    .en_i   (u_tb_if.jtag_sva_en)
  );

  dtp_stap_host_sva u_stap_sep_host_sva (
    .tck    (jtag_stap_sep_tck),
    .trst_n (jtag_stap_sep_trst_n),
    .tms    (jtag_stap_sep_tms),
    .tdo    (jtag_stap_sep_tdo),
    .tdo_oen(jtag_stap_sep_tdo_oen),
    .en_i   (u_tb_if.jtag_sva_en)
  );

  dtp_stap_host_sva u_stap_extra0_host_sva (
    .tck    (jtag_stap_extra0_tck),
    .trst_n (jtag_stap_extra0_trst_n),
    .tms    (jtag_stap_extra0_tms),
    .tdo    (jtag_stap_extra0_tdo),
    .tdo_oen(jtag_stap_extra0_tdo_oen),
    .en_i   (u_tb_if.jtag_sva_en)
  );

  ocah_axi_sva #(
    .IS_LITE    (1'b1),
    .ADDR_WIDTH (dtp_dv_cfg_pkg::OtpAxilAddrWidth),
    .DATA_WIDTH (dtp_dv_cfg_pkg::OtpAxilDataWidth),
    .ID_WIDTH   (1)
  ) u_smc_otp_axil_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .awid    ('0),
    .awaddr  (smc_otp_axil_awaddr),
    .awlen   ('0),
    .awsize  (OtpAxilBeatSize),
    .awburst (2'b01),
    .awlock  (1'b0),
    .awprot  (smc_otp_axil_awprot),
    .awvalid (smc_otp_axil_awvalid),
    .awready (smc_otp_axil_awready),
    .wdata   (smc_otp_axil_wdata),
    .wstrb   (smc_otp_axil_wstrb),
    .wlast   (1'b1),
    .wvalid  (smc_otp_axil_wvalid),
    .wready  (smc_otp_axil_wready),
    .bid     ('0),
    .bresp   (smc_otp_axil_bresp),
    .bvalid  (smc_otp_axil_bvalid),
    .bready  (smc_otp_axil_bready),
    .arid    ('0),
    .araddr  (smc_otp_axil_araddr),
    .arlen   ('0),
    .arsize  (OtpAxilBeatSize),
    .arburst (2'b01),
    .arlock  (1'b0),
    .arprot  (smc_otp_axil_arprot),
    .arvalid (smc_otp_axil_arvalid),
    .arready (smc_otp_axil_arready),
    .rid     ('0),
    .rdata   (smc_otp_axil_rdata),
    .rresp   (smc_otp_axil_rresp),
    .rlast   (1'b1),
    .rvalid  (smc_otp_axil_rvalid),
    .rready  (smc_otp_axil_rready)
  );

  ocah_axi_sva #(
    .IS_LITE    (1'b1),
    .ADDR_WIDTH (dtp_dv_cfg_pkg::OtpAxilAddrWidth),
    .DATA_WIDTH (dtp_dv_cfg_pkg::OtpAxilDataWidth),
    .ID_WIDTH   (1)
  ) u_sep_otp_axil_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .awid    ('0),
    .awaddr  (sep_otp_axil_awaddr),
    .awlen   ('0),
    .awsize  (OtpAxilBeatSize),
    .awburst (2'b01),
    .awlock  (1'b0),
    .awprot  (sep_otp_axil_awprot),
    .awvalid (sep_otp_axil_awvalid),
    .awready (sep_otp_axil_awready),
    .wdata   (sep_otp_axil_wdata),
    .wstrb   (sep_otp_axil_wstrb),
    .wlast   (1'b1),
    .wvalid  (sep_otp_axil_wvalid),
    .wready  (sep_otp_axil_wready),
    .bid     ('0),
    .bresp   (sep_otp_axil_bresp),
    .bvalid  (sep_otp_axil_bvalid),
    .bready  (sep_otp_axil_bready),
    .arid    ('0),
    .araddr  (sep_otp_axil_araddr),
    .arlen   ('0),
    .arsize  (OtpAxilBeatSize),
    .arburst (2'b01),
    .arlock  (1'b0),
    .arprot  (sep_otp_axil_arprot),
    .arvalid (sep_otp_axil_arvalid),
    .arready (sep_otp_axil_arready),
    .rid     ('0),
    .rdata   (sep_otp_axil_rdata),
    .rresp   (sep_otp_axil_rresp),
    .rlast   (1'b1),
    .rvalid  (sep_otp_axil_rvalid),
    .rready  (sep_otp_axil_rready)
  );

  ocah_axi_sva #(
    .IS_LITE    (1'b0),
    .ADDR_WIDTH (dtp_dv_cfg_pkg::SmcAxiAddrWidth),
    .DATA_WIDTH (dtp_dv_cfg_pkg::SmcAxiDataWidth),
    .ID_WIDTH   (dtp_dv_cfg_pkg::SmcAxiIdWidth)
  ) u_m_axi_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .awid    (m_axi_awid),
    .awaddr  (m_axi_awaddr),
    .awlen   (m_axi_awlen),
    .awsize  (m_axi_awsize),
    .awburst (m_axi_awburst),
    .awlock  (m_axi_awlock),
    .awprot  (m_axi_awprot),
    .awvalid (m_axi_awvalid),
    .awready (m_axi_awready),
    .wdata   (m_axi_wdata),
    .wstrb   (m_axi_wstrb),
    .wlast   (m_axi_wlast),
    .wvalid  (m_axi_wvalid),
    .wready  (m_axi_wready),
    .bid     (m_axi_bid),
    .bresp   (m_axi_bresp),
    .bvalid  (m_axi_bvalid),
    .bready  (m_axi_bready),
    .arid    (m_axi_arid),
    .araddr  (m_axi_araddr),
    .arlen   (m_axi_arlen),
    .arsize  (m_axi_arsize),
    .arburst (m_axi_arburst),
    .arlock  (m_axi_arlock),
    .arprot  (m_axi_arprot),
    .arvalid (m_axi_arvalid),
    .arready (m_axi_arready),
    .rid     (m_axi_rid),
    .rdata   (m_axi_rdata),
    .rresp   (m_axi_rresp),
    .rlast   (m_axi_rlast),
    .rvalid  (m_axi_rvalid),
    .rready  (m_axi_rready)
  );

  // The flattened SMC fabric port has no AWATOP, so the rule reads the
  // request struct: the bridge issues no atomic transaction. The named block
  // is the scope dtp_cov_scope.hier admits to VCS assertion coverage.
  if (1) begin : gen_smc_axi_atop_sva
    `OCAH_SVA_ASSERT(DTP_SMC_AXI_AWATOP_ZERO,
                     (u_tb_if.axi_sva_en && axi_smc_dbg_req.aw_valid)
                     |-> (axi_smc_dbg_req.aw.atop == '0), clk_i, !rst_n_i)
  end

  ocah_axi_sva #(
    .IS_LITE    (1'b1),
    .ADDR_WIDTH (32),
    .DATA_WIDTH (32),
    .ID_WIDTH   (1)
  ) u_xtrig_axil_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .awid    ('0),
    .awaddr  (xtrig_axil_awaddr),
    .awlen   ('0),
    .awsize  (3'd2),
    .awburst (2'b01),
    .awlock  (1'b0),
    .awprot  (xtrig_axil_awprot),
    .awvalid (xtrig_axil_awvalid),
    .awready (xtrig_axil_awready),
    .wdata   (xtrig_axil_wdata),
    .wstrb   (xtrig_axil_wstrb),
    .wlast   (1'b1),
    .wvalid  (xtrig_axil_wvalid),
    .wready  (xtrig_axil_wready),
    .bid     ('0),
    .bresp   (xtrig_axil_bresp),
    .bvalid  (xtrig_axil_bvalid),
    .bready  (xtrig_axil_bready),
    .arid    ('0),
    .araddr  (xtrig_axil_araddr),
    .arlen   ('0),
    .arsize  (3'd2),
    .arburst (2'b01),
    .arlock  (1'b0),
    .arprot  (xtrig_axil_arprot),
    .arvalid (xtrig_axil_arvalid),
    .arready (xtrig_axil_arready),
    .rid     ('0),
    .rdata   (xtrig_axil_rdata),
    .rresp   (xtrig_axil_rresp),
    .rlast   (1'b1),
    .rvalid  (xtrig_axil_rvalid),
    .rready  (xtrig_axil_rready)
  );

  // Four-state data rules on the data each port's DUT side drives: the
  // strobed WDATA lanes of the three JTAG2AXI bridge ports and the RDATA of
  // the XTRIG CSR port.
  dtp_axi_data_known_sva #(
    .DATA_WIDTH     (dtp_dv_cfg_pkg::OtpAxilDataWidth),
    .EN_W_DATA_RULE (1'b1)
  ) u_smc_otp_axil_data_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .wdata   (smc_otp_axil_wdata),
    .wstrb   (smc_otp_axil_wstrb),
    .wvalid  (smc_otp_axil_wvalid),
    .rdata   ('0),
    .rvalid  (1'b0)
  );

  dtp_axi_data_known_sva #(
    .DATA_WIDTH     (dtp_dv_cfg_pkg::OtpAxilDataWidth),
    .EN_W_DATA_RULE (1'b1)
  ) u_sep_otp_axil_data_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .wdata   (sep_otp_axil_wdata),
    .wstrb   (sep_otp_axil_wstrb),
    .wvalid  (sep_otp_axil_wvalid),
    .rdata   ('0),
    .rvalid  (1'b0)
  );

  dtp_axi_data_known_sva #(
    .DATA_WIDTH     (dtp_dv_cfg_pkg::SmcAxiDataWidth),
    .EN_W_DATA_RULE (1'b1)
  ) u_m_axi_data_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .wdata   (m_axi_wdata),
    .wstrb   (m_axi_wstrb),
    .wvalid  (m_axi_wvalid),
    .rdata   ('0),
    .rvalid  (1'b0)
  );

  dtp_axi_data_known_sva #(
    .DATA_WIDTH     (32),
    .EN_R_DATA_RULE (1'b1)
  ) u_xtrig_axil_data_sva (
    .aclk    (clk_i),
    .aresetn (rst_n_i),
    .en_i    (u_tb_if.axi_sva_en),
    .wdata   ('0),
    .wstrb   ('0),
    .wvalid  (1'b0),
    .rdata   (xtrig_axil_rdata),
    .rvalid  (xtrig_axil_rvalid)
  );

  // System clock with the period on dtp_tb_if, from the time a framework sets
  // it: the cocotb base test from DtpEnvCfg on every simulator but Verilator,
  // the SV-UVM env from the seeded test cfg (dtp_test_cfg.sys_clk_c). A new
  // period takes effect from the half period after the current one. TCK is
  // bit-banged by the JTAG master. While clk_stop is set, clk stays low.
  initial begin
    wait (u_tb_if.clk_period_ns != 0);
    forever begin
      #(u_tb_if.clk_period_ns * 0.5ns);
      if (u_tb_if.clk || !u_tb_if.clk_stop) u_tb_if.clk = ~u_tb_if.clk;
    end
  end

`ifdef UVM
  // ------------------------------------------------------------------
  // SV-UVM harness (`--framework uvm`): the test classes, uvm_config_db
  // publication of every interface instance, and run_test().
  // ------------------------------------------------------------------
  import uvm_pkg::*;

  // Non-reusable test classes compile as part of this top (module scope).
  `include "dtp_tests.sv"

  initial begin
    uvm_config_db#(virtual ocah_jtag_if)::set(null, "*", "jtag_vif", u_jtag_if);
    uvm_config_db#(virtual dtp_tb_if)::set(null, "*", "tb_vif", u_tb_if);
    uvm_config_db#(virtual dtp_scan_if)::set(null, "*", "scan_vif", u_scan_if);
    uvm_config_db#(virtual dtp_xtrig_if)::set(null, "*", "xtrig_vif", u_xtrig_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "smc_otp_axil_vif", u_smc_otp_axil_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "smc_otp_slave_vif", u_smc_otp_slave_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "sep_otp_axil_vif", u_sep_otp_axil_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "sep_otp_slave_vif", u_sep_otp_slave_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "smc_axi_slave_vif", u_smc_axi_slave_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "m_axi_vif", u_m_axi_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "xtrig_master_vif", u_xtrig_master_if);
    uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "xtrig_axil_vif", u_xtrig_axil_if);
    uvm_config_db#(virtual ocah_jtag_if)::set(null, "*", "stap_io_ds_vif", u_stap_io_ds_if);
    uvm_config_db#(virtual ocah_jtag_if)::set(null, "*", "stap_smc_ds_vif", u_stap_smc_ds_if);
    uvm_config_db#(virtual ocah_jtag_if)::set(null, "*", "stap_sep_ds_vif", u_stap_sep_ds_if);
    uvm_config_db#(virtual ocah_jtag_if)::set(null, "*", "stap_extra0_ds_vif", u_stap_extra0_ds_if);
    run_test();
  end
`endif

endmodule : tb_top
