// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// DTP control-domain TB interface, shared by the cocotb and SV-UVM flows:
// the system clock and its period, the test-sequenced resets and their
// assertion counters, the lifecycle debug disables, the TAP-state and
// debug-TDR observables the checkers read, the inputs and outputs of the
// ports for an external JTAG block, the stop_clks change counters, the
// request-VALID-high cycle counters and READY-stall counters tb_top derives
// from the bus pins, and the SVA enables.
// The scan-network observables live in dtp_scan_if and the cross-trigger
// pins in dtp_xtrig_if; the primary TAP pins are on the shared ocah_jtag_if.
//
// cocotb deposits the clock period, the resets, and the stimulus members
// through hierarchical handles (env/dtp_tb_if.py); SV-UVM sequences reach the
// same members through the virtual interface. tb_top generates the clock from
// clk_period_ns once it is set; cocotb on Verilator drives the clock instead.

interface dtp_tb_if;

  // System-clock period tb_top's clock generator reads, set by the cocotb base
  // test or the SV-UVM env from its cfg (randomized from the runner seed); 0,
  // with the generator idle, until it is set.
  int unsigned clk_period_ns = 0;

  // System clock: tb_top toggles it every half period of clk_period_ns, and
  // cocotb on Verilator drives it with Clock().
  logic clk = 1'b0;

  // While set, clk stays low: tb_top's generator skips every rising edge, and
  // cocotb on Verilator stops its clock driver on a falling edge first. A
  // framework sets it on a falling edge of clk, so no rising edge follows.
  logic clk_stop = 1'b0;

  // TCK period the JTAG master drives, set by the framework that sets
  // clk_period_ns; the JTAG2AXI reference models scale their DMI settle bound
  // by the ratio of the two periods.
  int unsigned tck_period_ns = 0;

  // Driven by the TB (reset sequencing owned by the test/sequence).
  logic por_rst_n;
  logic sys_rst_n;

  // System reset armed on a JTAG2AXI read (driven by the sequences): while
  // bit t is set (0 smc_axi, 1 smc_otp, 2 sep_otp), tb_top asserts the
  // system reset for sys_rst_on_ar_cycles clocks from the clock edge that
  // completes bridge t's next AR handshake, once per arming.
  logic [2:0] sys_rst_on_ar_arm    = '0;
  logic [3:0] sys_rst_on_ar_cycles = 4'd1;

  // JTAG2AXI response holds (driven by the sequences): while bit t of
  // j2a_b_hold or j2a_r_hold is set (bridge order as sys_rst_on_ar_arm),
  // tb_top takes bridge t's write or read responses from its responder into
  // a four-entry queue and shows the bridge none of them; once the bit
  // clears, the bridge takes them in order. The responder sees each
  // response accepted, so it takes the next request while earlier responses
  // wait. A hold is set only while its channel carries no response, so no
  // VALID the bridge sees falls before its handshake; tb_top asserts this
  // (DTP_J2A_HOLD_VALID_HELD).
  logic [2:0] j2a_b_hold = '0;
  logic [2:0] j2a_r_hold = '0;

  // JTAG2AXI disable races (driven by the sequences): while bit t is set
  // (bridge order as sys_rst_on_ar_arm), bridge t's dbg_disable member may
  // change after a DMI update, so the bridge models take an access that
  // update starts on either path.
  logic [2:0] j2a_dis_race = '0;
  // Responses each bridge's B and R queue holds (driven by tb_top).
  logic [2:0] smc_axi_b_held;
  logic [2:0] smc_axi_r_held;
  logic [2:0] smc_otp_b_held;
  logic [2:0] smc_otp_r_held;
  logic [2:0] sep_otp_b_held;
  logic [2:0] sep_otp_r_held;

  // The system reset the DUT and the AXI responders see (driven by tb_top):
  // sys_rst_n with the read-armed pulse.
  logic rst_n;

  // DFT controls of the DUT (driven by the sequences): test_en_i, the
  // test-mode enable of the JTAG2AXI bridges, and scan_rst_ni, which resets
  // the bridges while test_en_i is 1. test_en changes only while scan_rst_n
  // and rst_n are both 1, and in a DTP_TEST_RST_BYPASS build also only while
  // TRST is 0, because it selects the TAP resets there.
  logic test_en    = 1'b0;
  logic scan_rst_n = 1'b1;

  // The reset the JTAG2AXI bridges synchronize (driven by tb_top): scan_rst_n
  // while test_en is 1 and rst_n otherwise, and its assertion counter, on
  // which the bridge models reset every bridge.
  logic        j2a_rst_n;
  logic [31:0] j2a_rst_assert_count;
  // Each bridge's synchronized resets (driven by tb_top from its tdr2axi; bit
  // order as sys_rst_on_ar_arm): arst_clk_n on clk_i and arst_tck_n on TCK,
  // and the rising clk_i and TCK edges between the last rise of j2a_rst_n and
  // the last rise of each.
  logic [2:0]      j2a_arst_clk_n;
  logic [2:0]      j2a_arst_tck_n;
  logic [2:0][7:0] j2a_clk_release_edges;
  logic [2:0][7:0] j2a_tck_release_edges;
  // The rising edges of the TCK that the bridges receive, counted from time 0
  // (driven by tb_top).
  logic [31:0]     j2a_tck_rise_count;
  // Changes of those resets that no reset rule allows (driven by tb_top): a
  // fall while the reset they synchronize is 1, and in functional mode a rise
  // while rst_n is 0 or at a time other than a rising edge of its clock.
  logic [31:0]     j2a_release_err_count;

  // Reset-assertion counters (driven by tb_top): the scoreboard predictors
  // re-baseline the CSR shadow and the TAP instruction on them.
  logic [31:0] sys_rst_assert_count;
  logic [31:0] por_assert_count;
  // Times that TRST and the power-on reset became 0 together (driven by
  // tb_top).
  logic [31:0] trst_por_overlap_count;

  // Driven by the DUT top (jtag_tap_pkg::tap_state_e, one-hot).
  logic [15:0] tap_state;

  // Driven by the DUT top: decoded-IR one-hot observable for CHK-IR-DECODE,
  // 64 bits wide. cocotb reads an enum-typed interface member as a 32-bit
  // integer over VPI, so the member is a packed vector.
  logic [jtag_inst_reg_pkg::DecodedIrWidth-1:0] inst_decoded;

  // Lifecycle debug disables, one named member per dbg_disable_i path
  // (active-high: 1 = path disabled). Init 1 = fail-closed, matching the
  // DUT synchronizers' reset value; JTAG2AXI sequences must clear the
  // target's disable first. cocotb deposits the members by name; SV-UVM
  // writes them through drive_dbg_disable.
  logic dbg_disable_stap_io          = 1'b1;
  logic dbg_disable_stap_smc         = 1'b1;
  logic dbg_disable_stap_sep         = 1'b1;
  logic dbg_disable_stap_extra       = 1'b1;
  logic dbg_disable_stap_host        = 1'b1;
  logic dbg_disable_dft_secure       = 1'b1;
  logic dbg_disable_dft_nonsecure    = 1'b1;
  logic dbg_disable_dfd              = 1'b1;
  logic dbg_disable_smc_jtag2axi     = 1'b1;
  logic dbg_disable_smc_otp_jtag2axi = 1'b1;
  logic dbg_disable_sep_otp_jtag2axi = 1'b1;

  // The dbg_disable_i struct tb_top forwards to the DUT, bound to the
  // members above by field name.
  sep_lifecycle_ctrl_pkg::dbg_disable_t dbg_disable;

  always_comb begin
    dbg_disable = '{
        stap_io: dbg_disable_stap_io,
        stap_smc: dbg_disable_stap_smc,
        stap_sep: dbg_disable_stap_sep,
        stap_extra: dbg_disable_stap_extra,
        stap_host: dbg_disable_stap_host,
        dft_secure: dbg_disable_dft_secure,
        dft_nonsecure: dbg_disable_dft_nonsecure,
        dfd: dbg_disable_dfd,
        smc_jtag2axi: dbg_disable_smc_jtag2axi,
        smc_otp_jtag2axi: dbg_disable_smc_otp_jtag2axi,
        sep_otp_jtag2axi: dbg_disable_sep_otp_jtag2axi
    };
  end

  function automatic void drive_dbg_disable(sep_lifecycle_ctrl_pkg::dbg_disable_t d);
    dbg_disable_stap_io          = d.stap_io;
    dbg_disable_stap_smc         = d.stap_smc;
    dbg_disable_stap_sep         = d.stap_sep;
    dbg_disable_stap_extra       = d.stap_extra;
    dbg_disable_stap_host        = d.stap_host;
    dbg_disable_dft_secure       = d.dft_secure;
    dbg_disable_dft_nonsecure    = d.dft_nonsecure;
    dbg_disable_dfd              = d.dfd;
    dbg_disable_smc_jtag2axi     = d.smc_jtag2axi;
    dbg_disable_smc_otp_jtag2axi = d.smc_otp_jtag2axi;
    dbg_disable_sep_otp_jtag2axi = d.sep_otp_jtag2axi;
  endfunction

  // Return at a falling edge of clk, so a level driven in that time step
  // meets no rising edge of clk. clk must run.
  task automatic wait_clk_falling_edge();
    if (clk_stop) $fatal(1, "clk_stop is 1: clk is held low and no falling edge follows");
    @(negedge clk);
  endtask

  // Hold clk low from its next falling edge until resume_clk.
  task automatic stop_clk();
    @(negedge clk);
    clk_stop = 1'b1;
  endtask

  // Run clk again at clk_period_ns: its first rising edge comes within half a
  // period.
  task automatic resume_clk();
    clk_stop = 1'b0;
  endtask

  // Runtime enable for the shared AXI protocol SVA checkers.
  logic axi_sva_en = 1'b1;

  // Runtime enable for the shared JTAG protocol SVA checker.
  logic jtag_sva_en = 1'b1;

  // Request-VALID-high cycle counter mirrors (driven by tb_top): no-activity
  // security evidence sampled from the bus pins.
  logic [31:0] smc_axi_awvalid_count;
  logic [31:0] smc_axi_wvalid_count;
  logic [31:0] smc_axi_arvalid_count;
  logic [31:0] smc_otp_axil_awvalid_count;
  logic [31:0] smc_otp_axil_wvalid_count;
  logic [31:0] smc_otp_axil_arvalid_count;
  logic [31:0] sep_otp_axil_awvalid_count;
  logic [31:0] sep_otp_axil_wvalid_count;
  logic [31:0] sep_otp_axil_arvalid_count;
  logic [31:0] xtrig_axil_awvalid_count;
  logic [31:0] xtrig_axil_wvalid_count;
  logic [31:0] xtrig_axil_arvalid_count;
  // JTAG2AXI bridge-port response-VALID-high cycle counters (driven by
  // tb_top): cycles with BVALID or RVALID high at the bridge since rst_n
  // last released.
  logic [31:0] smc_axi_bvalid_count;
  logic [31:0] smc_axi_rvalid_count;
  logic [31:0] smc_otp_axil_bvalid_count;
  logic [31:0] smc_otp_axil_rvalid_count;
  logic [31:0] sep_otp_axil_bvalid_count;
  logic [31:0] sep_otp_axil_rvalid_count;
  // XTRIG CSR port stall counters (driven by tb_top): cycles with AWVALID,
  // ARVALID, and WVALID held while the CSR port keeps the matching READY low.
  logic [31:0] xtrig_axil_aw_stall_count;
  logic [31:0] xtrig_axil_ar_stall_count;
  logic [31:0] xtrig_axil_w_stall_count;
  // XTRIG CSR port occupancy counters (driven by tb_top): AW stall cycles and
  // AW acceptances while an earlier accepted AW awaits its W beat, and AR
  // stall cycles and AR acceptances while an earlier accepted AR awaits its R
  // beat. An acceptance in the cycle whose beat retires the last open request
  // does not count.
  logic [31:0] xtrig_axil_aw_open_stall_count;
  logic [31:0] xtrig_axil_aw_open_accept_count;
  logic [31:0] xtrig_axil_ar_open_stall_count;
  logic [31:0] xtrig_axil_ar_open_accept_count;
  // JTAG2AXI bridge-port stall counters (driven by tb_top): cycles with a
  // request VALID held while the responder keeps the matching READY low and
  // axi_sva_en is set.
  logic [31:0] smc_axi_aw_stall_count;
  logic [31:0] smc_axi_w_stall_count;
  logic [31:0] smc_axi_ar_stall_count;
  logic [31:0] smc_otp_axil_aw_stall_count;
  logic [31:0] smc_otp_axil_w_stall_count;
  logic [31:0] smc_otp_axil_ar_stall_count;
  logic [31:0] sep_otp_axil_aw_stall_count;
  logic [31:0] sep_otp_axil_w_stall_count;
  logic [31:0] sep_otp_axil_ar_stall_count;
  // JTAG2AXI bridge-port open-request counters (driven by tb_top): cycles
  // with AWVALID or ARVALID high while an earlier accepted AW or AR on the
  // port awaits its B or last R, the closing handshake's cycle excluded.
  logic [31:0] smc_axi_open_request_count;
  logic [31:0] smc_otp_axil_open_request_count;
  logic [31:0] sep_otp_axil_open_request_count;

  // XTRIG crossbar demux state behind the CSR port (driven by tb_top from
  // the AXI-Lite demux of the cross-trigger network): the AW lock flag,
  // which holds an AW presented to a master port whose AWREADY was low,
  // and the W-pending flag, high while the demux's W-select queue holds the
  // port of an AW whose W beat has not passed the demux.
  logic xtrig_demux_aw_lock;
  logic xtrig_demux_w_pending;

  // XTRIG CSR port spill registers (driven by tb_top): cycles in which a
  // spill register's input READY differs from holding fewer than two beats
  // or its output VALID differs from holding a beat, and cycles in which the
  // W and the R spill register hold two beats.
  logic [31:0] xtrig_axil_spill_err_count;
  logic [31:0] xtrig_axil_w_spill_full_count;
  logic [31:0] xtrig_axil_r_spill_full_count;
  // XTRIG crossbar demux counters (driven by tb_top): the port stall and
  // occupancy counters above, taken at the demux handshakes behind the CSR
  // port spill registers.
  logic [31:0] xtrig_demux_aw_stall_count;
  logic [31:0] xtrig_demux_w_stall_count;
  logic [31:0] xtrig_demux_ar_stall_count;
  logic [31:0] xtrig_demux_aw_open_stall_count;
  logic [31:0] xtrig_demux_aw_open_accept_count;
  logic [31:0] xtrig_demux_ar_open_stall_count;
  logic [31:0] xtrig_demux_ar_open_accept_count;

  // Registered BUSY of every external cross-trigger port (driven by tb_top
  // from the CTP busy outputs); STATUS.BUSY reads the same flop.
  logic [dtp_dv_cfg_pkg::NumCtp-1:0] xtrig_ctp_busy;

  // Debug-TDR observables (driven by tb_top): DEBUG_CONTROL clock-stop /
  // boot-stall outputs and the flattened IC_RESET slice outputs.
  logic stop_clks;
  logic cla_clock_stop_en;
  logic jtag_boot_stall;
  logic jtag_boot_stall_ovrd;
  logic jtag_ic_reset_smc_ovrd;
  logic jtag_ic_reset_smc_ctrl_n;
  logic jtag_ic_reset_sep_ovrd;
  logic jtag_ic_reset_sep_ctrl_n;
  logic jtag_ic_reset_ext_ovrd;
  logic jtag_ic_reset_ext_ctrl_n;

  // Outputs of the DUT in both builds (driven by tb_top): cla_clock_stop_o
  // and sep_dmi_core_enable_o.
  logic cla_clock_stop;
  logic sep_dmi_core_enable;

  // Ports of the DUT for an external JTAG block. The inputs (driven by the
  // sequences) start at their tie-off values: the DEBUG_CONTROL controls,
  // the SMC and SEP IC_RESET slices, the DMI TDR I/O of the three JTAG2AXI
  // bridges in jtag_tap_pkg::dmi_tdr_req_t layout, and the SMC and SEP CPU
  // debug TAPs in prim_jtag_pkg::jtag_tap_ctrl_t layout. The outputs are
  // driven by tb_top.
  logic ext_jtag_clock_stop = 1'b0;
  logic ext_jtag_cla_clock_stop_en = 1'b0;
  logic ext_jtag_boot_stall_ovrd = 1'b0;
  logic ext_jtag_boot_stall = 1'b0;
  logic [dtp_dv_cfg_pkg::NumSmcIcReset-1:0] ext_jtag_ic_reset_smc_ovrd = '0;
  logic [dtp_dv_cfg_pkg::NumSmcIcReset-1:0] ext_jtag_ic_reset_smc_val = '1;
  logic [dtp_dv_cfg_pkg::NumSepIcReset-1:0] ext_jtag_ic_reset_sep_ovrd = '0;
  logic [dtp_dv_cfg_pkg::NumSepIcReset-1:0] ext_jtag_ic_reset_sep_val = '1;
  logic [$bits(jtag_tap_pkg::dmi_tdr_req_t)-1:0] ext_jtag_smc_dmi_tdr_req = '0;
  logic [$bits(jtag_tap_pkg::dmi_tdr_req_t)-1:0] ext_jtag_smc_otp_dmi_tdr_req = '0;
  logic [$bits(jtag_tap_pkg::dmi_tdr_req_t)-1:0] ext_jtag_sep_otp_dmi_tdr_req = '0;
  logic [$bits(prim_jtag_pkg::jtag_tap_ctrl_t)-1:0] ext_jtag_smc_cpu_client_tap_ctrl = '0;
  logic ext_jtag_smc_cpu_client_tdi = 1'b0;
  logic [$bits(prim_jtag_pkg::jtag_tap_ctrl_t)-1:0] ext_jtag_sep_cpu_client_tap_ctrl = '0;
  logic ext_jtag_sep_cpu_client_tdi = 1'b0;
  logic [$bits(jtag_tap_pkg::dmi_tdr_rsp_t)-1:0] ext_jtag_smc_dmi_tdr_rsp;
  logic [$bits(jtag_tap_pkg::dmi_tdr_rsp_t)-1:0] ext_jtag_smc_otp_dmi_tdr_rsp;
  logic [$bits(jtag_tap_pkg::dmi_tdr_rsp_t)-1:0] ext_jtag_sep_otp_dmi_tdr_rsp;
  logic ext_jtag_smc_cpu_client_tdo;
  logic ext_jtag_sep_cpu_client_tdo;

  // The TDI of the SMC and SEP STAP host ports in the build without the TAP
  // (driven by the sequences), which stands for the TDO of the CPU debug TAP
  // behind each port. The builds with the TAP loop each host TDO back to its
  // TDI instead.
  logic stap_smc_host_tdi = 1'b0;
  logic stap_sep_host_tdi = 1'b0;

  // One DMI scan of `tdr` on the DMI TDR port of bridge `bridge` (0 the SMC
  // fabric, 1 the SMC OTP, 2 the SEP OTP bridge), the way an external JTAG
  // block makes it; `captured` returns the capture value. One TCK clocks the
  // DMI TDR ports of all three bridges. The scan takes the TCK cycles of a DR
  // scan from Run-Test/Idle: two cycles into Capture-DR, the Capture-DR cycle
  // with capture high, the Shift-DR and Exit1-DR cycles, the Update-DR cycle
  // with update high, then `idle_tck` Run-Test/Idle cycles. Each cycle drives
  // its strobes with TCK low and raises TCK half a period later. The capture
  // value is the one that the port presents just before the rising edge that
  // loads it. Only the build without the TAP passes these ports to the
  // bridges.
  task automatic dmi_tdr_scan(int unsigned bridge, logic [jtag_tap_pkg::DmiTdrWidth-1:0] tdr,
                              int unsigned idle_tck,
                              output logic [jtag_tap_pkg::DmiTdrWidth-1:0] captured);
    // TCK cycles before the Capture-DR cycle (into and out of
    // Select-DR-Scan), and between the Capture-DR and Update-DR cycles (the
    // Shift-DR cycles of the DMI register, then Exit1-DR).
    localparam int unsigned LeadTck = 2;
    localparam int unsigned ShiftTck = jtag_tap_pkg::DmiTdrWidth + 1;
    int unsigned capture_cycle = LeadTck;
    int unsigned update_cycle = LeadTck + 1 + ShiftTck;
    int unsigned low_ns = tck_period_ns / 2;
    int unsigned high_ns = tck_period_ns - low_ns;
    jtag_tap_pkg::dmi_tdr_req_t request = '{tck: 1'b0, capture: 1'b0, update: 1'b0, tdr: tdr};
    if (tck_period_ns == 0) $fatal(1, "tck_period_ns is 0: the base test publishes it");
    captured = 'x;
    for (int unsigned cycle = 0; cycle <= update_cycle + idle_tck; cycle++) begin
      request.capture = cycle == capture_cycle;
      request.update  = cycle == update_cycle;
      request.tck     = 1'b0;
      drive_dmi_tdr(bridge, request);
      #(low_ns * 1ns);
      if (request.capture) captured = dmi_tdr_rsp(bridge);
      request.tck = 1'b1;
      drive_dmi_tdr(bridge, request);
      #(high_ns * 1ns);
    end
    request = '{tck: 1'b0, capture: 1'b0, update: 1'b0, tdr: tdr};
    drive_dmi_tdr(bridge, request);
  endtask

  // Drive `bridge_request` on bridge `bridge`'s DMI TDR port, and its TCK on
  // the other ports, which keep their update values with their strobes low.
  function automatic void drive_dmi_tdr(int unsigned bridge,
                                        jtag_tap_pkg::dmi_tdr_req_t bridge_request);
    jtag_tap_pkg::dmi_tdr_req_t request[3];
    foreach (request[i]) begin
      request[i]         = dmi_tdr_req(i);
      request[i].tck     = bridge_request.tck;
      request[i].capture = 1'b0;
      request[i].update  = 1'b0;
      if (i == bridge) request[i] = bridge_request;
    end
    ext_jtag_smc_dmi_tdr_req     = request[0];
    ext_jtag_smc_otp_dmi_tdr_req = request[1];
    ext_jtag_sep_otp_dmi_tdr_req = request[2];
  endfunction

  // The request on bridge `bridge`'s DMI TDR port.
  function automatic jtag_tap_pkg::dmi_tdr_req_t dmi_tdr_req(int unsigned bridge);
    case (bridge)
      0: return ext_jtag_smc_dmi_tdr_req;
      1: return ext_jtag_smc_otp_dmi_tdr_req;
      2: return ext_jtag_sep_otp_dmi_tdr_req;
      default: $fatal(1, "no DMI TDR port for bridge %0d", bridge);
    endcase
    return '0;
  endfunction

  // The capture value on bridge `bridge`'s DMI TDR port.
  function automatic logic [jtag_tap_pkg::DmiTdrWidth-1:0] dmi_tdr_rsp(int unsigned bridge);
    case (bridge)
      0: return ext_jtag_smc_dmi_tdr_rsp;
      1: return ext_jtag_smc_otp_dmi_tdr_rsp;
      2: return ext_jtag_sep_otp_dmi_tdr_rsp;
      default: $fatal(1, "no DMI TDR port for bridge %0d", bridge);
    endcase
    return 'x;
  endfunction

  // stop_clks change counters (driven by tb_top) while rst_n_i is high:
  // every change, and the changes outside a clk_i rising edge.
  logic [31:0] stop_clks_change_count;
  logic [31:0] stop_clks_off_edge_count;

  // CLA clock-stop request vector (driven by debug-TDR sequences; init
  // quiescent so unrelated tests see no requests).
  logic [dtp_dv_cfg_pkg::NumClkStopReq-1:0] xtrig_clk_stop_req = '0;

  // The bench configuration (dtp_dv_cfg_pkg) the cocotb bring-up compares
  // with its own copy of the table.
  logic [7:0]  cfg_num_ctp          = 8'(dtp_dv_cfg_pkg::NumCtp);
  logic [7:0]  cfg_num_int_ct       = 8'(dtp_dv_cfg_pkg::NumIntCt);
  logic [7:0]  cfg_num_clk_stop_req = 8'(dtp_dv_cfg_pkg::NumClkStopReq);
  logic [7:0]  cfg_num_extra_staps  = 8'(dtp_dv_cfg_pkg::NumExtraStaps);
  logic [7:0]  cfg_num_smc_ic_reset = 8'(dtp_dv_cfg_pkg::NumSmcIcReset);
  logic [7:0]  cfg_num_sep_ic_reset = 8'(dtp_dv_cfg_pkg::NumSepIcReset);
  logic [7:0]  cfg_num_ext_ic_reset = 8'(dtp_dv_cfg_pkg::NumExtIcReset);
  logic [dtp_dv_cfg_pkg::NumSmcIcReset-1:0] cfg_ic_reset_smc_gate =
      dtp_dv_cfg_pkg::IcResetSmcGate.ovrd;
  logic [$bits(sep_lifecycle_ctrl_pkg::dbg_disable_t)-1:0] cfg_ic_reset_ext_gate =
      dtp_dv_cfg_pkg::IcResetExtGate;
  logic [7:0]  cfg_och_ver          = dtp_dv_cfg_pkg::OchVer;
  logic [31:0] cfg_idcode           = dtp_dv_cfg_pkg::Idcode;
  logic [7:0]  cfg_wire_or_pull     = 8'(dtp_dv_cfg_pkg::WireOrPull);
  logic [7:0]  cfg_wire_or_assert   = 8'(dtp_dv_cfg_pkg::WireOrAssert);
  logic [7:0]  cfg_ct_dst_latency   = 8'(dtp_dv_cfg_pkg::CtDstLatency);
  logic [7:0]  cfg_smc_axi_addr_width  = 8'(dtp_dv_cfg_pkg::SmcAxiAddrWidth);
  logic [7:0]  cfg_smc_axi_data_width  = 8'(dtp_dv_cfg_pkg::SmcAxiDataWidth);
  logic [7:0]  cfg_otp_axil_addr_width = 8'(dtp_dv_cfg_pkg::OtpAxilAddrWidth);
  logic [7:0]  cfg_otp_axil_data_width = 8'(dtp_dv_cfg_pkg::OtpAxilDataWidth);

  // The build target's TAP: 0 elaborates the DUT without it, for an external
  // JTAG block.
  logic cfg_jtag_enable = dtp_dv_cfg_pkg::JtagEnable;

  // The build target's TAP reset bypass: with 1, test_en selects TRST AND
  // power-on reset for the TAP resets. While tlr_rst_bypassed is 1,
  // Test-Logic-Reset by TMS therefore resets no TAP register.
  logic cfg_test_rst_bypass_enable = dtp_dv_cfg_pkg::TestRstBypassEnable;
  logic tlr_rst_bypassed;
  assign tlr_rst_bypassed = cfg_test_rst_bypass_enable & test_en;

  // The build target's boundary-scan enables, which the bypass reference
  // models read.
  logic cfg_bsr_enable          = dtp_dv_cfg_pkg::BsrEnable;
  logic cfg_extest_train_enable = dtp_dv_cfg_pkg::ExtestTrainEnable;
  logic cfg_extest_pulse_enable = dtp_dv_cfg_pkg::ExtestPulseEnable;
  logic cfg_intest_enable       = dtp_dv_cfg_pkg::IntestEnable;

  // The build target's internal cross-trigger lanes, which the cocotb
  // realization reads: element i is lane i, its mode in the two high bits and
  // its stretch_mult in the sixteen low bits.
  dtp_dv_cfg_pkg::int_ct_cfg_t cfg_int_ct_mode = dtp_dv_cfg_pkg::IntCtMode;

endinterface : dtp_tb_if
