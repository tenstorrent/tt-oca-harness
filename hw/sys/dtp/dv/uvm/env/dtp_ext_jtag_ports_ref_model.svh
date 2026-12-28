// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// ext_jtag_ports reference model: the outputs that an external JTAG block
// sets without the TAP. With JTAG_ENABLE at 0, the DTP passes the inputs for
// an external JTAG block to these outputs, with no flop (DTP port table):
//
// - The CLA clock-stop enable, the boot stall and the boot-stall override
//   follow their inputs.
// - The TMS, TCK and TRST_N of the SMC and SEP STAP host ports follow the CPU
//   client TAP control input. Each host TDO follows the CPU client TDI, and
//   each host TDO enable is 0.
// - Each CPU client TDO follows the TDI that its STAP host port receives.
// - The SMC and SEP IC_RESET slices follow their slice inputs. The external
//   slice holds .ovrd at 0 and .val at all ones.
// - A closed lifecycle level holds the .ovrd bits that it gates at 0 (DTP
//   clock and reset section): stap_smc the SMC bits of the bench's
//   JTAG_IC_RESET_SMC_GATE, and stap_sep every SEP bit.
// - sep_dmi_core_enable_o is 1 only when stap_sep is 0.
// - The primary TAP state is Test-Logic-Reset, the decoded instruction is
//   IDCODE, and the other JTAG pin, STAP and scan outputs are 0.
//
// Consumes the dtp_ext_jtag_ports_monitor stream (write), which carries
// samples of the build without the TAP only, and publishes one prediction per
// sample. `negative` (+DTP_EXT_JTAG_PORTS_REF_MODEL_NEGATIVE) inverts bit 0
// of every predicted output, so the run must fail. No comparison, no
// reporting; the cocotb twin is env/dtp_ext_jtag_ports_ref_model.py.

class dtp_ext_jtag_ports_ref_model extends ocah_ref_model #(dtp_ext_jtag_ports_item,
    dtp_ext_jtag_ports_item);
  `uvm_component_utils(dtp_ext_jtag_ports_ref_model)

  bit negative;

  function new(string name = "dtp_ext_jtag_ports_ref_model", uvm_component parent = null);
    super.new(name, parent);
  endfunction

  function void build_phase(uvm_phase phase);
    super.build_phase(phase);
    if (negative)
      `uvm_info(get_type_name(), {
                "NEGATIVE VALIDATION: every predicted external JTAG block output is corrupted ",
                "(DTP_EXT_JTAG_PORTS_REF_MODEL_NEGATIVE)"
                }, UVM_LOW)
  endfunction

  function void write(dtp_ext_jtag_ports_item t);
    dtp_ext_jtag_ports_item exp = dtp_ext_jtag_ports_item::type_id::create("exp");
    exp.timestamp = t.timestamp;
    exp.inputs    = t.inputs;
    predict(t, exp);
    if (negative) foreach (exp.outputs[name]) exp.outputs[name] ^= 64'd1;
    expected_ap.write(exp);
  endfunction

  // The outputs of the build without the TAP, from one sample of the inputs.
  protected function void predict(dtp_ext_jtag_ports_item t, dtp_ext_jtag_ports_item exp);
    foreach (dtp_ext_jtag_ports_item::ZeroOutputs[i])
    exp.outputs[dtp_ext_jtag_ports_item::ZeroOutputs[i]] = '0;
    exp.outputs["jtag_ptap_state"]        = 64'(TEST_LOGIC_RESET);
    exp.outputs["jtag_ptap_inst_decoded"] = 64'h1 << int'(IDCODE_INSTR);
    exp.outputs["cla_clock_stop_en"]      = input_of(t, "ext_jtag_cla_clock_stop_en");
    exp.outputs["jtag_boot_stall_ovrd"]   = input_of(t, "ext_jtag_boot_stall_ovrd");
    exp.outputs["jtag_boot_stall"]        = input_of(t, "ext_jtag_boot_stall");
    exp.outputs["sep_dmi_core_enable"]    = 64'd1 ^ input_of(t, "dbg_disable_stap_sep");
    predict_ic_reset_slices(t, exp);
    predict_cpu_debug_tap_pins("smc", t, exp);
    predict_cpu_debug_tap_pins("sep", t, exp);
  endfunction

  // The three IC_RESET slices under the lifecycle gate.
  protected function void predict_ic_reset_slices(dtp_ext_jtag_ports_item t,
                                                  dtp_ext_jtag_ports_item exp);
    logic [63:0] smc_closed_bits = '0;
    logic [63:0] sep_closed_bits = '0;
    if (input_of(t, "dbg_disable_stap_smc") != 0)
      smc_closed_bits = 64'(dtp_dv_cfg_pkg::IcResetSmcGate.ovrd);
    if (input_of(t, "dbg_disable_stap_sep") != 0) sep_closed_bits = '1;
    exp.outputs["jtag_ic_reset_smc_ovrd"] = input_of(t, "ext_jtag_ic_reset_smc_ovrd") &
        ~smc_closed_bits;
    exp.outputs["jtag_ic_reset_smc_ctrl_n"] = input_of(t, "ext_jtag_ic_reset_smc_val");
    exp.outputs["jtag_ic_reset_sep_ovrd"] = input_of(t, "ext_jtag_ic_reset_sep_ovrd") &
        ~sep_closed_bits;
    exp.outputs["jtag_ic_reset_sep_ctrl_n"] = input_of(t, "ext_jtag_ic_reset_sep_val");
    exp.outputs["jtag_ic_reset_ext_ovrd"] = '0;
    exp.outputs["jtag_ic_reset_ext_ctrl_n"] = (64'd1 << dtp_dv_cfg_pkg::NumExtIcReset) - 64'd1;
  endfunction

  // The STAP host pins and the CPU client TDO of the "smc" or "sep" CPU
  // debug TAP.
  protected function void predict_cpu_debug_tap_pins(string cpu, dtp_ext_jtag_ports_item t,
                                                     dtp_ext_jtag_ports_item exp);
    prim_jtag_pkg::jtag_tap_ctrl_t tap_ctrl;
    tap_ctrl = prim_jtag_pkg::jtag_tap_ctrl_t'(input_of(t, {"ext_jtag_", cpu,
                                                            "_cpu_client_tap_ctrl"}));
    exp.outputs[{"jtag_stap_", cpu, "_tms"}] = 64'(tap_ctrl.tms);
    exp.outputs[{"jtag_stap_", cpu, "_tck"}] = 64'(tap_ctrl.tck);
    exp.outputs[{"jtag_stap_", cpu, "_trst_n"}] = 64'(tap_ctrl.trst_n);
    exp.outputs[{"jtag_stap_", cpu, "_tdo"}] = input_of(t, {"ext_jtag_", cpu, "_cpu_client_tdi"});
    exp.outputs[{"jtag_stap_", cpu, "_tdo_oen"}] = '0;
    exp.outputs[{"ext_jtag_", cpu, "_cpu_client_tdo"}] =
        input_of(t, {"jtag_stap_", cpu, "_host_tdi"});
  endfunction

  protected function logic [63:0] input_of(dtp_ext_jtag_ports_item t, string name);
    if (!t.inputs.exists(name)) `uvm_fatal(get_type_name(), {"the sample has no input ", name})
    return t.inputs[name];
  endfunction

endclass : dtp_ext_jtag_ports_ref_model
