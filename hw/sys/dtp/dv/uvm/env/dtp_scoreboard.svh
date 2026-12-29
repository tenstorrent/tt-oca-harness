// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// DTP scoreboard: always on, in every test, and comparing only. Every
// feature is judged on two streams the env wires in connect_phase: the
// observed VIP monitor stream (<feature>_observed_export) and the expected
// items its dtp_<feature>_ref_model publishes (<feature>_expected_export).
// The base pairs the two in order per lane and hands each pair to
// compare_pair(), which extracts the observed value from the monitor item
// and records the verdict; an expected item without a contract pairs and
// drops silently, so a reference model can publish one item per observed
// item. Expected values never originate here.
//
//   ir_decode        expected: dtp_ir_decode_ref_model on the JTAG event and
//                    IR-scan streams. Observed: dtp_tb_if.inst_decoded,
//                    sampled when the expected item arrives (the cycle the
//                    instruction becomes active).
//   idcode, bypass   expected: dtp_idcode_ref_model, dtp_bypass_ref_model.
//                    Observed: the reconstructed DR scan's TDO bits.
//   xtrig_csr        expected: dtp_xtrig_csr_ref_model. Observed: the read
//   xtrig_decode     data, or the response code, of the XTRIG AXI-Lite
//                    monitor's item.
//   jtag2axi_req     expected: dtp_jtag2axi_req_ref_model, one AXI item per
//                    launched bridge transaction on the lane of its port.
//                    Observed: the passive monitor items of the three bridge
//                    ports (direction, address, size on AXI4, strobes, and
//                    the strobed write data must match; every transaction
//                    must have been predicted and every prediction must
//                    land). A system or power-on reset cancels the
//                    pending predictions.
//   jtag2axi_status  expected: dtp_jtag2axi_status_ref_model. Observed: the
//                    DTMCS or DMI capture, on the bits the expected item
//                    masks: the scan's TDO, or in the build without the TAP
//                    the capture value on the DMI TDR port of each
//                    dtp_dmi_tdr_monitor edge
//                    (jtag2axi_status_port_observed_export).
//   ext_jtag_ports   expected: dtp_ext_jtag_ports_ref_model. Observed: the
//                    outputs of each dtp_ext_jtag_ports_monitor sample; one
//                    verdict per sample names every output that differs.
//   tap_reset        expected: dtp_tap_reset_ref_model. Observed: rst_n and
//                    chrst_n of each dtp_tap_reset_monitor sample.
//
// A required feature (dtp_test_cfg.required_features through the env cfg)
// that ends with zero comparisons fails the run. The cocotb twin is
// DtpScoreboard, which judges every feature the same way.

`uvm_analysis_imp_decl(_dtp_ir_decode_expected)
`uvm_analysis_imp_decl(_dtp_idcode_observed)
`uvm_analysis_imp_decl(_dtp_idcode_expected)
`uvm_analysis_imp_decl(_dtp_bypass_observed)
`uvm_analysis_imp_decl(_dtp_bypass_expected)
`uvm_analysis_imp_decl(_dtp_xtrig_csr_observed)
`uvm_analysis_imp_decl(_dtp_xtrig_csr_expected)
`uvm_analysis_imp_decl(_dtp_xtrig_decode_observed)
`uvm_analysis_imp_decl(_dtp_xtrig_decode_expected)
`uvm_analysis_imp_decl(_dtp_jtag2axi_req_observed)
`uvm_analysis_imp_decl(_dtp_jtag2axi_req_expected)
`uvm_analysis_imp_decl(_dtp_jtag2axi_status_observed)
`uvm_analysis_imp_decl(_dtp_jtag2axi_status_port_observed)
`uvm_analysis_imp_decl(_dtp_jtag2axi_status_expected)
`uvm_analysis_imp_decl(_dtp_ext_jtag_ports_observed)
`uvm_analysis_imp_decl(_dtp_ext_jtag_ports_expected)
`uvm_analysis_imp_decl(_dtp_tap_reset_observed)
`uvm_analysis_imp_decl(_dtp_tap_reset_expected)

class dtp_scoreboard extends ocah_scoreboard;
  `uvm_component_utils(dtp_scoreboard)

  dtp_env_cfg cfg;
  // Handed by dtp_env: the decoded-instruction observable and the reset
  // assertion counters.
  virtual dtp_tb_if tb_vif;

  uvm_analysis_imp_dtp_ir_decode_expected #(dtp_expected_item, dtp_scoreboard)
        ir_decode_expected_export;
  uvm_analysis_imp_dtp_idcode_observed #(ocah_jtag_scan_item, dtp_scoreboard)
        idcode_observed_export;
  uvm_analysis_imp_dtp_idcode_expected #(dtp_expected_item, dtp_scoreboard)
        idcode_expected_export;
  uvm_analysis_imp_dtp_bypass_observed #(ocah_jtag_scan_item, dtp_scoreboard)
        bypass_observed_export;
  uvm_analysis_imp_dtp_bypass_expected #(dtp_expected_item, dtp_scoreboard)
        bypass_expected_export;
  uvm_analysis_imp_dtp_xtrig_csr_observed #(ocah_axi_item, dtp_scoreboard)
        xtrig_csr_observed_export;
  uvm_analysis_imp_dtp_xtrig_csr_expected #(dtp_expected_item, dtp_scoreboard)
        xtrig_csr_expected_export;
  uvm_analysis_imp_dtp_xtrig_decode_observed #(ocah_axi_item, dtp_scoreboard)
        xtrig_decode_observed_export;
  uvm_analysis_imp_dtp_xtrig_decode_expected #(dtp_expected_item, dtp_scoreboard)
        xtrig_decode_expected_export;
  uvm_analysis_imp_dtp_jtag2axi_req_observed #(ocah_axi_item, dtp_scoreboard)
        jtag2axi_req_observed_export;
  uvm_analysis_imp_dtp_jtag2axi_req_expected #(ocah_axi_item, dtp_scoreboard)
        jtag2axi_req_expected_export;
  uvm_analysis_imp_dtp_jtag2axi_status_observed #(ocah_jtag_scan_item, dtp_scoreboard)
        jtag2axi_status_observed_export;
  uvm_analysis_imp_dtp_jtag2axi_status_port_observed #(dtp_dmi_tdr_item, dtp_scoreboard)
        jtag2axi_status_port_observed_export;
  uvm_analysis_imp_dtp_jtag2axi_status_expected #(dtp_jtag2axi_status_item, dtp_scoreboard)
        jtag2axi_status_expected_export;
  uvm_analysis_imp_dtp_ext_jtag_ports_observed #(dtp_ext_jtag_ports_item, dtp_scoreboard)
        ext_jtag_ports_observed_export;
  uvm_analysis_imp_dtp_ext_jtag_ports_expected #(dtp_ext_jtag_ports_item, dtp_scoreboard)
        ext_jtag_ports_expected_export;
  uvm_analysis_imp_dtp_tap_reset_observed #(dtp_tap_reset_item, dtp_scoreboard)
        tap_reset_observed_export;
  uvm_analysis_imp_dtp_tap_reset_expected #(dtp_expected_item, dtp_scoreboard)
        tap_reset_expected_export;

  protected bit [31:0] m_sys_rst_seen;

  function new(string name = "dtp_scoreboard", uvm_component parent = null);
    super.new(name, parent);
    name_tag = "dtp_scoreboard";
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (!uvm_config_db#(dtp_env_cfg)::get(this, "", "env_cfg", cfg) || cfg == null)
      `uvm_fatal(get_type_name(), "dtp_env_cfg `env_cfg` not found in uvm_config_db")
    if (tb_vif == null) `uvm_fatal(get_type_name(), "virtual dtp_tb_if `tb_vif` not set by the env")
    ir_decode_expected_export       = new("ir_decode_expected_export", this);
    idcode_observed_export          = new("idcode_observed_export", this);
    idcode_expected_export          = new("idcode_expected_export", this);
    bypass_observed_export          = new("bypass_observed_export", this);
    bypass_expected_export          = new("bypass_expected_export", this);
    xtrig_csr_observed_export       = new("xtrig_csr_observed_export", this);
    xtrig_csr_expected_export       = new("xtrig_csr_expected_export", this);
    xtrig_decode_observed_export    = new("xtrig_decode_observed_export", this);
    xtrig_decode_expected_export    = new("xtrig_decode_expected_export", this);
    jtag2axi_req_observed_export    = new("jtag2axi_req_observed_export", this);
    jtag2axi_req_expected_export    = new("jtag2axi_req_expected_export", this);
    jtag2axi_status_observed_export = new("jtag2axi_status_observed_export", this);
    jtag2axi_status_port_observed_export = new("jtag2axi_status_port_observed_export", this);
    jtag2axi_status_expected_export = new("jtag2axi_status_expected_export", this);
    ext_jtag_ports_observed_export  = new("ext_jtag_ports_observed_export", this);
    ext_jtag_ports_expected_export  = new("ext_jtag_ports_expected_export", this);
    tap_reset_observed_export       = new("tap_reset_observed_export", this);
    tap_reset_expected_export       = new("tap_reset_expected_export", this);
    add_feature(DtpFeatureIrDecode);
    add_feature(DtpFeatureIdcode);
    add_feature(DtpFeatureBypass);
    add_feature(DtpFeatureXtrigCsr);
    add_feature(DtpFeatureXtrigDecode);
    add_feature(DtpFeatureJtag2axiReq);
    add_feature(DtpFeatureJtag2axiStatus);
    add_feature(DtpFeatureExtJtagPorts);
    add_feature(DtpFeatureTapReset);
    foreach (cfg.required_features[i]) require_feature(cfg.required_features[i]);
  endfunction

  // Withdraw the predictions of a reset that no bridge traffic followed.
  function void check_phase(uvm_phase phase);
    sync_reset();
    super.check_phase(phase);
  endfunction

  // ------------------------------------------------------------------
  // ir_decode: the observation is a TB-interface observable, sampled in
  // the time step the instruction became active.
  // ------------------------------------------------------------------

  function void write_dtp_ir_decode_expected(dtp_expected_item t);
    if ($isunknown(tb_vif.inst_decoded)) begin
      record_compare(DtpFeatureIrDecode, 1'b0, $sformatf("0x%0h", t.expected & t.mask), "X",
                     t.context_s);
      return;
    end
    void'(compare_equal(
        DtpFeatureIrDecode, 64'(tb_vif.inst_decoded) & t.mask, t.expected & t.mask, t.context_s
    ));
  endfunction

  // ------------------------------------------------------------------
  // Stream features: enqueue on the feature's lane; the base pairs.
  // ------------------------------------------------------------------

  function void write_dtp_idcode_observed(ocah_jtag_scan_item t);
    push_observed(DtpFeatureIdcode, t);
  endfunction

  function void write_dtp_idcode_expected(dtp_expected_item t);
    push_expected(DtpFeatureIdcode, t);
  endfunction

  function void write_dtp_bypass_observed(ocah_jtag_scan_item t);
    push_observed(DtpFeatureBypass, t);
  endfunction

  function void write_dtp_bypass_expected(dtp_expected_item t);
    push_expected(DtpFeatureBypass, t);
  endfunction

  function void write_dtp_xtrig_csr_observed(ocah_axi_item t);
    push_observed(DtpFeatureXtrigCsr, t);
  endfunction

  function void write_dtp_xtrig_csr_expected(dtp_expected_item t);
    push_expected(DtpFeatureXtrigCsr, t);
  endfunction

  function void write_dtp_xtrig_decode_observed(ocah_axi_item t);
    push_observed(DtpFeatureXtrigDecode, t);
  endfunction

  function void write_dtp_xtrig_decode_expected(dtp_expected_item t);
    push_expected(DtpFeatureXtrigDecode, t);
  endfunction

  // Bridge transactions pair per port: the item's source names the
  // monitor that published it, and the reference model stamps the same
  // source on its predictions.
  function void write_dtp_jtag2axi_req_observed(ocah_axi_item t);
    sync_reset();
    push_observed(DtpFeatureJtag2axiReq, t, t.source);
  endfunction

  function void write_dtp_jtag2axi_req_expected(ocah_axi_item t);
    sync_reset();
    push_expected(DtpFeatureJtag2axiReq, t, t.source);
  endfunction

  function void write_dtp_jtag2axi_status_observed(ocah_jtag_scan_item t);
    push_observed(DtpFeatureJtag2axiStatus, t);
  endfunction

  function void write_dtp_jtag2axi_status_port_observed(dtp_dmi_tdr_item t);
    push_observed(DtpFeatureJtag2axiStatus, t);
  endfunction

  function void write_dtp_jtag2axi_status_expected(dtp_jtag2axi_status_item t);
    push_expected(DtpFeatureJtag2axiStatus, t);
  endfunction

  function void write_dtp_ext_jtag_ports_observed(dtp_ext_jtag_ports_item t);
    push_observed(DtpFeatureExtJtagPorts, t);
  endfunction

  function void write_dtp_ext_jtag_ports_expected(dtp_ext_jtag_ports_item t);
    push_expected(DtpFeatureExtJtagPorts, t);
  endfunction

  function void write_dtp_tap_reset_observed(dtp_tap_reset_item t);
    push_observed(DtpFeatureTapReset, t);
  endfunction

  function void write_dtp_tap_reset_expected(dtp_expected_item t);
    push_expected(DtpFeatureTapReset, t);
  endfunction

  // ------------------------------------------------------------------
  // Pair verdicts.
  // ------------------------------------------------------------------

  virtual function void compare_pair(string feature, uvm_object observed, uvm_object expected);
    if (feature == DtpFeatureIdcode || feature == DtpFeatureBypass)
      compare_scan_value(feature, expected, observed);
    else if (feature == DtpFeatureXtrigCsr) compare_axi_data(feature, expected, observed);
    else if (feature == DtpFeatureXtrigDecode) compare_axi_resp(feature, expected, observed);
    else if (feature == DtpFeatureJtag2axiReq) compare_jtag2axi_req(expected, observed);
    else if (feature == DtpFeatureJtag2axiStatus) compare_jtag2axi_status(expected, observed);
    else if (feature == DtpFeatureExtJtagPorts) compare_ext_jtag_ports(expected, observed);
    else if (feature == DtpFeatureTapReset) compare_tap_reset(expected, observed);
    else super.compare_pair(feature, observed, expected);
  endfunction

  // The scan's shifted-out bits under the expected mask.
  protected function void compare_scan_value(string feature, uvm_object expected,
                                             uvm_object observed);
    dtp_expected_item   exp = cast_expected(expected);
    ocah_jtag_scan_item obs;
    if (!$cast(obs, observed))
      `uvm_fatal(get_type_name(), {feature, ": observed item is not an ocah_jtag_scan_item"})
    if (!exp.compare) return;
    void'(compare_equal(
        feature, obs.tdo_value() & exp.mask, exp.expected & exp.mask, exp.context_s
    ));
  endfunction

  // The transaction's first data word under the expected mask.
  protected function void compare_axi_data(string feature, uvm_object expected,
                                           uvm_object observed);
    dtp_expected_item exp = cast_expected(expected);
    ocah_axi_item     obs = cast_axi(feature, observed);
    if (!exp.compare) return;
    void'(compare_equal(
        feature, obs.first_data() & exp.mask, exp.expected & exp.mask, exp.context_s
    ));
  endfunction

  // The transaction's worst response code.
  protected function void compare_axi_resp(string feature, uvm_object expected,
                                           uvm_object observed);
    dtp_expected_item exp = cast_expected(expected);
    ocah_axi_item     obs = cast_axi(feature, observed);
    if (!exp.compare) return;
    void'(compare_equal(
        feature, 64'(obs.worst_resp()) & exp.mask, exp.expected & exp.mask, exp.context_s
    ));
  endfunction

  // One verdict per bridge transaction: direction, address, size (AXI4
  // only; AXI-Lite carries none), one beat, and for writes the strobes
  // and the data on the strobed lanes.
  protected function void compare_jtag2axi_req(uvm_object expected, uvm_object observed);
    ocah_axi_item exp  = cast_axi(DtpFeatureJtag2axiReq, expected);
    ocah_axi_item obs  = cast_axi(DtpFeatureJtag2axiReq, observed);
    string        diff = "";
    if (exp.direction != obs.direction) diff = {diff, " direction"};
    if (exp.address !== obs.address) diff = {diff, " address"};
    if ((exp.protocol == OCAH_AXI_PROTO_AXI4) && (exp.size != obs.size)) diff = {diff, " size"};
    if (obs.beat_count() != 1) diff = {diff, " beats"};
    if (exp.direction == OCAH_AXI_DIR_WRITE) begin
      bit [7:0]  strb_e = (exp.strobes.size() != 0) ? exp.strobes[0] : 8'h00;
      bit [7:0]  strb_o = (obs.strobes.size() != 0) ? obs.strobes[0] : 8'h00;
      bit [63:0] lanes  = dtp_j2a_strobe_lanes(strb_e);
      if (strb_e !== strb_o) diff = {diff, " strobes"};
      if ((exp.first_data() & lanes) !== (obs.first_data() & lanes)) diff = {diff, " data"};
    end
    record_compare(DtpFeatureJtag2axiReq, diff == "", request_string(exp), request_string(obs), {
                   "port=", obs.source, (diff == "") ? "" : {" mismatch:", diff}});
  endfunction

  // The request-side fields this feature judges. The response code is the
  // AXI recorder's verdict (CHK-AXI-RESP, CHK-AXI-ERR-INJ) and stays out of
  // this record.
  protected function string request_string(ocah_axi_item item);
    string s = $sformatf("%s addr=0x%0h", item.direction.name(), item.address);
    if (item.protocol == OCAH_AXI_PROTO_AXI4) s = {s, $sformatf(" size=%0d", item.size)};
    s = {s, $sformatf(" beats=%0d", item.beat_count())};
    if (item.direction == OCAH_AXI_DIR_WRITE)
      s = {
        s,
        $sformatf(
            " strb=0x%02h data=0x%0h",
            (item.strobes.size() != 0) ? item.strobes[0] : 8'h00,
            item.first_data()
        )
      };
    return s;
  endfunction

  // One verdict per bridge capture, on the bits the expected item masks.
  protected function void compare_jtag2axi_status(uvm_object expected, uvm_object observed);
    dtp_jtag2axi_status_item exp;
    logic             [63:0] observed_value;
    bit               [63:0] captured;
    string                   observed_s;
    if (!$cast(exp, expected))
      `uvm_fatal(get_type_name(), "jtag2axi_status: expected item type mismatch")
    if (!exp.compare) return;
    observed_value = jtag2axi_status_capture(observed, exp.target);
    if ($isunknown(observed_value)) begin
      record_compare(DtpFeatureJtag2axiStatus, 1'b0, exp.convert2string(), "X", exp.context_s);
      return;
    end
    captured = observed_value & exp.mask;
    observed_s = $sformatf("0x%0h", captured);
    record_compare(DtpFeatureJtag2axiStatus, exp.accepts(captured), exp.convert2string(),
                   observed_s, exp.context_s);
  endfunction

  // The capture value that a jtag2axi_status observed item carries for
  // bridge `target`: a scan's TDO bits, or the capture value on the bridge's
  // DMI TDR port, which can hold an X or Z bit.
  protected function logic [63:0] jtag2axi_status_capture(uvm_object observed, string target);
    ocah_jtag_scan_item scan;
    dtp_dmi_tdr_item    port_edge;
    if ($cast(scan, observed)) return scan.tdo_value();
    if (!$cast(port_edge, observed))
      `uvm_fatal(get_type_name(), "jtag2axi_status: observed item type mismatch")
    if (!port_edge.rsp.exists(target))
      `uvm_fatal(get_type_name(), {"jtag2axi_status: the port edge has no bridge ", target})
    return 64'(port_edge.rsp[target]);
  endfunction

  // One verdict per port sample, over every output that the expected item
  // predicts.
  protected function void compare_ext_jtag_ports(uvm_object expected, uvm_object observed);
    dtp_ext_jtag_ports_item exp;
    dtp_ext_jtag_ports_item obs;
    string                  mismatched = "";
    string                  expected_s = "";
    string                  observed_s = "";
    string                  context_s;
    if (!$cast(exp, expected))
      `uvm_fatal(get_type_name(), "ext_jtag_ports: expected item type mismatch")
    if (!$cast(obs, observed))
      `uvm_fatal(get_type_name(), "ext_jtag_ports: observed item type mismatch")
    foreach (exp.outputs[name]) begin
      if (!obs.outputs.exists(name))
        `uvm_fatal(get_type_name(), {"ext_jtag_ports: the sample has no output ", name})
      if (obs.outputs[name] !== exp.outputs[name]) begin
        mismatched = {mismatched, " ", name};
        expected_s = {expected_s, $sformatf(" %s=0x%0h", name, exp.outputs[name])};
        observed_s = {observed_s, $sformatf(" %s=0x%0h", name, obs.outputs[name])};
      end
    end
    context_s = $sformatf("sample at %0t, %0d outputs compared", obs.timestamp, exp.outputs.num());
    if (mismatched != "") context_s = {context_s, ", mismatched:", mismatched};
    record_compare(DtpFeatureExtJtagPorts, mismatched == "", expected_s, observed_s, context_s);
  endfunction

  // One verdict per reset sample, over rst_n and chrst_n.
  protected function void compare_tap_reset(uvm_object expected, uvm_object observed);
    dtp_expected_item  exp = cast_expected(expected);
    dtp_tap_reset_item obs;
    logic [63:0]       resets = '0;
    if (!$cast(obs, observed)) `uvm_fatal(get_type_name(), "tap_reset: observed item type mismatch")
    if (!exp.compare) return;
    if ($isunknown({obs.rst_n, obs.chrst_n})) begin
      record_compare(DtpFeatureTapReset, 1'b0, $sformatf("0x%0h", exp.expected), $sformatf(
                     "rst_n=%0b chrst_n=%0b", obs.rst_n, obs.chrst_n), exp.context_s);
      return;
    end
    resets[dtp_tap_reset_ref_model::RstNBit]   = obs.rst_n;
    resets[dtp_tap_reset_ref_model::ChrstNBit] = obs.chrst_n;
    void'(compare_equal(DtpFeatureTapReset, resets, exp.expected & exp.mask, exp.context_s));
  endfunction

  // ------------------------------------------------------------------
  // Helpers.
  // ------------------------------------------------------------------

  // A system reset aborts the bridge transactions in flight, since the
  // bridge ports and their monitors reset with it, so the predictions
  // waiting for them are withdrawn. Power-on reset leaves them in flight.
  protected function void sync_reset();
    int unsigned dropped;
    if (tb_vif.sys_rst_assert_count === m_sys_rst_seen) return;
    m_sys_rst_seen = tb_vif.sys_rst_assert_count;
    dropped        = flush_expected(DtpFeatureJtag2axiReq);
    if (dropped != 0)
      `uvm_info(get_type_name(), $sformatf(
                "reset withdrew %0d predicted bridge transaction(s)", dropped), UVM_MEDIUM)
  endfunction

  protected function dtp_expected_item cast_expected(uvm_object expected);
    dtp_expected_item exp;
    if (!$cast(exp, expected))
      `uvm_fatal(get_type_name(), "expected item is not a dtp_expected_item")
    return exp;
  endfunction

  protected function ocah_axi_item cast_axi(string feature, uvm_object item);
    ocah_axi_item axi;
    if (!$cast(axi, item)) `uvm_fatal(get_type_name(), {feature, ": item is not an ocah_axi_item"})
    return axi;
  endfunction

endclass : dtp_scoreboard
