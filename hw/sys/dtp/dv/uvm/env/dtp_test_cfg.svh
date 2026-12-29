// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// DTP test configuration: the highest configuration level and the only
// object the seed touches. Randomizes the system-clock and TCK periods from
// the runner seed (cocotb DtpEnvCfg.randomize_timing parity: 10..100 ns
// for the system clock, and for TCK 20..98 ns in one draw of four and
// 100..1000 ns in the others, even so both half periods are whole
// nanoseconds),
// carries the knob-derived controls (the cocotb environment knobs of the
// same names), the negative-validation switches, the downstream STAP attach
// mask and host segment attach, the scoreboard features a test requires, and
// the shared-VIP evidence policy per recorder. The base test fills the knobs
// (read_knobs), seeds and randomizes it once, then derives dtp_env_cfg from
// it. In the cocotb realization, DtpEnvCfg.randomize_timing
// (env/dtp_env_cfg.py) owns the timing draw and each test reads its knobs
// through OcahKnobs.

class dtp_test_cfg extends ocah_test_cfg;
  `uvm_object_utils(dtp_test_cfg)

  // --- randomized timing --------------------------------------------------
  rand int unsigned sys_clk_period_ns;
  // post_randomize sets tck_period_ns from the half period of the TCK band
  // drawn: band 0, one draw in four, is the fast band. Each draw is a plain
  // `inside` range, because the Verilator solver keeps the weights of
  // neither a `dist` nor a period that an implication ties to the band.
  int unsigned tck_period_ns;
  rand int unsigned tck_band;
  rand int unsigned tck_fast_half_ns;
  rand int unsigned tck_slow_half_ns;
  constraint sys_clk_c {
    sys_clk_period_ns inside {[10 : 100]};
    sys_clk_period_ns % 2 == 0;
  }
  constraint tck_c {
    tck_band inside {[0 : 3]};
    tck_fast_half_ns inside {[10 : 49]};
    tck_slow_half_ns inside {[50 : 500]};
  }

  // --- knob-derived controls (cocotb env knob names) ---------------------
  // +DTP_IDCODE_READS_PER_LOOP: IDCODE reads per pass (minimum 1).
  int unsigned idcode_reads_per_loop = 4;
  // +DTP_RAND_WALKS: random TMS walks per sanity pass.
  int unsigned rand_walks = 16;
  // +DTP_DBG_DISABLE_MULTI_HOT_ROWS: multi-hot rows of the scan dbg_disable
  // matrix.
  int unsigned scan_matrix_multi_hot_rows = 6;
  // +DTP_JTAG_TEST_RST_BYPASS_TEST_LOOPS: instruction rounds of
  // dtp_jtag_test_rst_bypass_test.
  int unsigned test_rst_bypass_rounds = 2;

  // +DTP_J2A_DM_SWEEP_CASE=<case>: the reproducer of a Debug Module field
  // fixed at 0 that dtp_jtag2axi_dm_csr_sweep_test runs in place of its
  // register sweep (sbcs_zero_field or sbdata1_absent).
  string j2a_dm_sweep_case = "registers";

  // --- negative-validation switches (must FAIL the run when set) ----------
  bit family_checker_negative;   // +DTP_JTAG_FAMILY_CHECKER_NEGATIVE
  bit overlap_negative;          // +DTP_OVERLAP_NEGATIVE
  bit tap_checker_negative;      // +DTP_JTAG_TAP_CHECKER_NEGATIVE
  bit xtrig_checker_negative;    // +DTP_XTRIG_CHECKER_NEGATIVE
  // +DTP_XTRIG_NEGATIVE_CHECK=<n>: index of the cross-trigger evidence ID
  // whose observed values are corrupted (dtp_xtrig_base_test_seq table);
  // 0 = off.
  int unsigned xtrig_negative_check;
  bit j2a_geometry_negative;     // +DTP_J2A_GEOMETRY_NEGATIVE
  bit j2a_bus_req_negative;      // +DTP_J2A_BUS_REQ_NEGATIVE
  bit j2a_fault_status_negative;  // +DTP_J2A_FAULT_STATUS_NEGATIVE
  bit j2a_dtm_capture_negative;  // +DTP_J2A_DTM_CAPTURE_NEGATIVE
  bit j2a_dm_active_negative;  // +DTP_J2A_DM_ACTIVE_NEGATIVE
  bit j2a_dm_rw_negative;  // +DTP_J2A_DM_RW_NEGATIVE
  bit j2a_dm_cmd_negative;  // +DTP_J2A_DM_CMD_NEGATIVE
  bit j2a_dm_ro_negative;  // +DTP_J2A_DM_RO_NEGATIVE
  bit j2a_autoinc_negative;  // +DTP_J2A_AUTOINC_NEGATIVE
  bit j2a_sba_error_negative;  // +DTP_J2A_SBA_ERROR_NEGATIVE
  bit j2a_axi_attr_negative;  // +DTP_J2A_AXI_ATTR_NEGATIVE
  bit j2a_one_xfer_negative;  // +DTP_J2A_ONE_XFER_NEGATIVE
  bit j2a_sba_busy_negative;  // +DTP_J2A_SBA_BUSY_NEGATIVE
  bit j2a_decode_negative;  // +DTP_J2A_DECODE_NEGATIVE
  bit j2a_isolation_negative;  // +DTP_J2A_ISOLATION_NEGATIVE
  // +DTP_J2A_IDLE_NEGATIVE[=<part>] and +DTP_J2A_CLK_STOP_NEGATIVE[=<part>]:
  // the part of the check whose expectation is corrupted (the scenario
  // sequence's table); a bare knob is part 1, and 0 = off.
  int unsigned j2a_idle_negative;
  int unsigned j2a_clk_stop_negative;
  bit j2a_dbg_disable_negative;  // +DTP_J2A_DBG_DISABLE_NEGATIVE
  bit j2a_dbg_switch_negative;  // +DTP_J2A_DBG_SWITCH_NEGATIVE
  bit j2a_tap_reset_negative;  // +DTP_J2A_TAP_RESET_NEGATIVE
  bit j2a_bridge_reset_negative;  // +DTP_J2A_BRIDGE_RESET_NEGATIVE
  bit j2a_reset_release_negative;  // +DTP_J2A_RESET_RELEASE_NEGATIVE
  bit jtag2axi_ref_model_negative;  // +DTP_J2A_REF_MODEL_NEGATIVE
  bit jtag2axi_status_model_negative;  // +DTP_J2A_STATUS_MODEL_NEGATIVE
  bit xtrig_csr_ref_model_negative;  // +DTP_XTRIG_CSR_REF_MODEL_NEGATIVE
  bit xtrig_decode_ref_model_negative;  // +DTP_XTRIG_DECODE_REF_MODEL_NEGATIVE
  bit ext_jtag_ports_ref_model_negative;  // +DTP_EXT_JTAG_PORTS_REF_MODEL_NEGATIVE
  bit tap_reset_ref_model_negative;  // +DTP_TAP_RESET_REF_MODEL_NEGATIVE

  // --- bench topology -------------------------------------------------------
  // Bit i splices the shared JTAG slave device behind STAP host port i
  // (dtp_stap_ds_name order: io, smc, sep, extra0); 0 keeps the loopback.
  bit [DtpStapCount-1:0] stap_ds_attach_mask = '0;
  // 1 places the tb_top host segment behind the extended STAP host scan
  // interface; 0 keeps the host scan loopback.
  bit stap_host_segment_attach = 1'b0;

  // --- evidence policy -----------------------------------------------------
  // JTAG scenarios must show TCK activity on the TAP. The cross-trigger
  // group drives no JTAG and clears this, and a build without the TAP has no
  // TAP to clock.
  bit jtag_activity_required = dtp_dv_cfg_pkg::JtagEnable;
  // Aggregate JTAG recorder (env-owned ocah_jtag_checker) and the passive
  // AXI recorders keyed by bridge name (smc_axi, smc_otp, sep_otp).
  dtp_evidence_policy_t jtag_policy;
  dtp_evidence_policy_t axi_policy[string];

  function new(string name = "dtp_test_cfg");
    super.new(name);
    // A build without the TAP has no instruction register to decode.
    if (dtp_dv_cfg_pkg::JtagEnable) require_feature(DtpFeatureIrDecode);
  endfunction

  function void post_randomize();
    if (tck_band == 0) tck_period_ns = 2 * tck_fast_half_ns;
    else tck_period_ns = 2 * tck_slow_half_ns;
  endfunction

  // Fill the knob-derived controls through the one knob accessor; the sweep
  // case is a string, which that accessor does not read.
  function void read_knobs();
    void'($value$plusargs("DTP_J2A_DM_SWEEP_CASE=%s", j2a_dm_sweep_case));
    idcode_reads_per_loop = ocah_knobs::get_int_min("DTP_IDCODE_READS_PER_LOOP", 4, 1);
    rand_walks            = ocah_knobs::get_int_min("DTP_RAND_WALKS", 16, 1);
    scan_matrix_multi_hot_rows =
            ocah_knobs::get_int_min("DTP_DBG_DISABLE_MULTI_HOT_ROWS", 6, 1);
    test_rst_bypass_rounds = ocah_knobs::get_int_min("DTP_JTAG_TEST_RST_BYPASS_TEST_LOOPS", 2, 1);
    family_checker_negative = ocah_knobs::is_set("DTP_JTAG_FAMILY_CHECKER_NEGATIVE");
    overlap_negative        = ocah_knobs::is_set("DTP_OVERLAP_NEGATIVE");
    tap_checker_negative    = ocah_knobs::is_set("DTP_JTAG_TAP_CHECKER_NEGATIVE");
    xtrig_checker_negative  = ocah_knobs::is_set("DTP_XTRIG_CHECKER_NEGATIVE");
    xtrig_negative_check    = ocah_knobs::get_int("DTP_XTRIG_NEGATIVE_CHECK", 0);
    j2a_geometry_negative   = ocah_knobs::is_set("DTP_J2A_GEOMETRY_NEGATIVE");
    j2a_bus_req_negative    = ocah_knobs::is_set("DTP_J2A_BUS_REQ_NEGATIVE");
    j2a_fault_status_negative = ocah_knobs::is_set("DTP_J2A_FAULT_STATUS_NEGATIVE");
    j2a_dtm_capture_negative = ocah_knobs::is_set("DTP_J2A_DTM_CAPTURE_NEGATIVE");
    j2a_dm_active_negative = ocah_knobs::is_set("DTP_J2A_DM_ACTIVE_NEGATIVE");
    j2a_dm_rw_negative = ocah_knobs::is_set("DTP_J2A_DM_RW_NEGATIVE");
    j2a_dm_cmd_negative = ocah_knobs::is_set("DTP_J2A_DM_CMD_NEGATIVE");
    j2a_dm_ro_negative = ocah_knobs::is_set("DTP_J2A_DM_RO_NEGATIVE");
    j2a_autoinc_negative = ocah_knobs::is_set("DTP_J2A_AUTOINC_NEGATIVE");
    j2a_sba_error_negative = ocah_knobs::is_set("DTP_J2A_SBA_ERROR_NEGATIVE");
    j2a_axi_attr_negative = ocah_knobs::is_set("DTP_J2A_AXI_ATTR_NEGATIVE");
    j2a_one_xfer_negative = ocah_knobs::is_set("DTP_J2A_ONE_XFER_NEGATIVE");
    j2a_sba_busy_negative = ocah_knobs::is_set("DTP_J2A_SBA_BUSY_NEGATIVE");
    j2a_decode_negative = ocah_knobs::is_set("DTP_J2A_DECODE_NEGATIVE");
    j2a_isolation_negative = ocah_knobs::is_set("DTP_J2A_ISOLATION_NEGATIVE");
    j2a_idle_negative = negative_part("DTP_J2A_IDLE_NEGATIVE");
    j2a_clk_stop_negative = negative_part("DTP_J2A_CLK_STOP_NEGATIVE");
    j2a_dbg_disable_negative = ocah_knobs::is_set("DTP_J2A_DBG_DISABLE_NEGATIVE");
    j2a_dbg_switch_negative = ocah_knobs::is_set("DTP_J2A_DBG_SWITCH_NEGATIVE");
    j2a_tap_reset_negative = ocah_knobs::is_set("DTP_J2A_TAP_RESET_NEGATIVE");
    j2a_bridge_reset_negative = ocah_knobs::is_set("DTP_J2A_BRIDGE_RESET_NEGATIVE");
    j2a_reset_release_negative = ocah_knobs::is_set("DTP_J2A_RESET_RELEASE_NEGATIVE");
    jtag2axi_ref_model_negative = ocah_knobs::is_set("DTP_J2A_REF_MODEL_NEGATIVE");
    jtag2axi_status_model_negative = ocah_knobs::is_set("DTP_J2A_STATUS_MODEL_NEGATIVE");
    xtrig_csr_ref_model_negative = ocah_knobs::is_set("DTP_XTRIG_CSR_REF_MODEL_NEGATIVE");
    xtrig_decode_ref_model_negative = ocah_knobs::is_set("DTP_XTRIG_DECODE_REF_MODEL_NEGATIVE");
    ext_jtag_ports_ref_model_negative =
        ocah_knobs::is_set("DTP_EXT_JTAG_PORTS_REF_MODEL_NEGATIVE");
    tap_reset_ref_model_negative = ocah_knobs::is_set("DTP_TAP_RESET_REF_MODEL_NEGATIVE");
  endfunction

  // A part-selecting negative knob: 0 when absent, 1 when bare, else its value.
  static function int unsigned negative_part(string name);
    if (!ocah_knobs::is_set(name)) return 0;
    return ocah_knobs::get_int(name, 1);
  endfunction

  // Arm the aggregate JTAG recorder: zero checks or a missing ID fails.
  function void require_jtag_ids(string ids[$]);
    jtag_policy.require_checks = 1'b1;
    foreach (ids[i]) jtag_policy.required_ids.push_back(ids[i]);
  endfunction

  // Arm one passive AXI recorder by bridge name. A scenario that drives a
  // bridge must also land the scoreboard's bridge features: every launched
  // transaction paired with its JTAG request, and every status capture
  // paired with the completions behind it.
  function void require_axi_ids(string target, string ids[$]);
    if (!axi_policy.exists(target)) begin
      dtp_evidence_policy_t p;
      p.require_checks = 1'b0;
      axi_policy[target] = p;
    end
    axi_policy[target].require_checks = 1'b1;
    foreach (ids[i]) axi_policy[target].required_ids.push_back(ids[i]);
    require_feature(DtpFeatureJtag2axiReq);
    require_feature(DtpFeatureJtag2axiStatus);
  endfunction

  // Whether the passive AXI recorder of `target` requires evidence ID `id`.
  function bit requires_axi_id(string target, string id);
    if (!axi_policy.exists(target)) return 1'b0;
    foreach (axi_policy[target].required_ids[i])
    if (axi_policy[target].required_ids[i] == id) return 1'b1;
    return 1'b0;
  endfunction

  // Replace the default required scoreboard features (the cross-trigger
  // group drives no JTAG, so ir_decode cannot be required there).
  function void set_required_features(string features[$]);
    required_features.delete();
    foreach (features[i]) require_feature(features[i]);
  endfunction

  virtual function string convert2string();
    return $sformatf(
        "%s sys_clk_period_ns=%0d tck_period_ns=%0d stap_ds_attach=0b%04b jtag_activity=%0d",
        super.convert2string(),
        sys_clk_period_ns,
        tck_period_ns,
        stap_ds_attach_mask,
        jtag_activity_required
    );
  endfunction

endclass : dtp_test_cfg
