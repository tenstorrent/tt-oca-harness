// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// Passive monitor of the DMI TDR ports of the three JTAG2AXI bridges. In the
// build without the TAP, an external JTAG block clocks the three ports with
// one TCK. The monitor waits for a change of any request or capture value,
// then samples every port after the nonblocking assignments of that time
// step. While TCK is low it keeps the last capture value of each port, which
// is the one that the next rising edge loads. At each rising edge of TCK it
// publishes one dtp_dmi_tdr_item on item_ap, with the strobes and update
// values of that edge and the capture values kept from before the edge.
// Requests with different TCK levels, or a request that holds an X or
// Z bit, are a fatal error; a capture value can hold one. The monitor samples
// only in the build without the TAP, and only publishes. The cocotb twin is
// env/dtp_dmi_tdr_monitor.py.

class dtp_dmi_tdr_monitor extends ocah_monitor;
  `uvm_component_utils(dtp_dmi_tdr_monitor)

  uvm_analysis_port #(dtp_dmi_tdr_item) item_ap;

  // Handed by dtp_env.
  virtual dtp_tb_if tb_vif;

  localparam string BridgeNames[3] = '{"smc_otp", "sep_otp", "smc_axi"};

  function new(string name = "dtp_dmi_tdr_monitor", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (tb_vif == null) `uvm_fatal(get_type_name(), "virtual dtp_tb_if `tb_vif` not set by the env")
    item_ap = new("item_ap", this);
  endfunction

  task run_phase(uvm_phase phase);
    logic [DtpDmiLen-1:0] rsp_before_edge[string];
    bit                   tck = 1'b0;
    bit                   level;
    if (dtp_dv_cfg_pkg::JtagEnable) return;
    foreach (BridgeNames[i]) rsp_before_edge[BridgeNames[i]] = 'x;
    forever begin
      @(tb_vif.ext_jtag_smc_dmi_tdr_req or tb_vif.ext_jtag_smc_otp_dmi_tdr_req
        or tb_vif.ext_jtag_sep_otp_dmi_tdr_req or tb_vif.ext_jtag_smc_dmi_tdr_rsp
        or tb_vif.ext_jtag_smc_otp_dmi_tdr_rsp or tb_vif.ext_jtag_sep_otp_dmi_tdr_rsp);
      uvm_wait_for_nba_region();
      level = tck_level();
      if (!level) begin
        foreach (BridgeNames[i])
        rsp_before_edge[BridgeNames[i]] = tb_vif.dmi_tdr_rsp(bridge(BridgeNames[i]));
      end else if (!tck) begin
        item_ap.write(sample_edge(rsp_before_edge));
      end
      tck = level;
    end
  endtask

  // The common TCK level of the three requests.
  protected function bit tck_level();
    jtag_tap_pkg::dmi_tdr_req_t request;
    string                      levels = "";
    bit                         level = 1'b0;
    bit                         differ = 1'b0;
    foreach (BridgeNames[i]) begin
      request = tb_vif.dmi_tdr_req(bridge(BridgeNames[i]));
      if ($isunknown(request))
        `uvm_fatal(
            get_type_name(), $sformatf(
            "the %s DMI TDR request holds 0x%0h, which has an X or Z bit", BridgeNames[i], request))
      if (i == 0) level = request.tck;
      else if (request.tck != level) differ = 1'b1;
      levels = {levels, $sformatf(" %s=%0b", BridgeNames[i], request.tck)};
    end
    if (differ)
      `uvm_fatal(get_type_name(), {"the DMI TDR ports carry different TCK levels:", levels})
    return level;
  endfunction

  protected function dtp_dmi_tdr_item sample_edge(logic [DtpDmiLen-1:0] rsp_before_edge[string]);
    dtp_dmi_tdr_item item = dtp_dmi_tdr_item::type_id::create("item");
    item.timestamp = $time;
    foreach (BridgeNames[i]) begin
      string                      name = BridgeNames[i];
      jtag_tap_pkg::dmi_tdr_req_t request = tb_vif.dmi_tdr_req(bridge(name));
      item.capture[name] = request.capture;
      item.update[name]  = request.update;
      item.tdr[name]     = request.tdr;
      item.rsp[name]     = rsp_before_edge[name];
    end
    return item;
  endfunction

  // The bridge's DMI TDR port index in dtp_tb_if.
  protected function int unsigned bridge(string name);
    dtp_j2a_target_t target = dtp_j2a_target_by_name(name);
    return target.reset_arm_bit;
  endfunction

endclass : dtp_dmi_tdr_monitor
