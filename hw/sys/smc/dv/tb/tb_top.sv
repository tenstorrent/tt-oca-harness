// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SMC OSS TB top shared by the native cocotb / PyUVM flow and the
// SystemVerilog UVM flow. ONE module, two shapes:
//   * default (cocotb, `--dut smc`): the pin-level ANSI port list cocotb
//     drives and samples;
//   * `UVM` (SV-UVM, `--dut smc --framework uvm`): the port list is replaced
//     by internal TB signals and the harness block at the end of the module
//     adds the clocks, the shared-VIP interfaces, quiescent tie-offs,
//     uvm_config_db publication, and run_test(). Test classes are compiled
//     via `include "smc_tests.sv".
// Every TB signal is declared once, in tb/smc_tb_signal_list.svh, and
// expanded into the selected shape by the SMC_TB_* macros below.
//
// Instantiates hw/top/smc_wrapper.sv (smc + smc_ip_integration). File name is
// tb_top.sv / module smc_uvm_top so `--dut smc_wrapper` +
// smc_wrapper_sim_cfg.toml is the single launch entry.
//
// Cocotb port surface keeps the SmcEnv catalog pin names. Hierarchical XMRs
// into the core use u_dut.u_smc.*.
//
// PLL/PVT/adopter-extension/GPIO-ctrl AXI-Lite macros, eFuse, I3C DAT/DCT/RLT
// table memories and CPU ROM/scratch/L1$ macros live inside
// smc_ip_integration. DTP CSR is a smc_wrapper boundary port whose response is
// tied idle (no TB placeholder): SMU wires DTP internally, this DUT does not.
// smc_cpu_mem_dv.sv binds into the integration for the CPU-memory DV hooks.
//
// Additive elaboration-alias outputs (dut_present_o / powergood_o / ...) sit
// at the end of the port list for the thin elaboration smoke.

`timescale 1ps/1fs

// Shape selection for smc_tb_signal_list.svh: the same list expands as the
// ANSI port list (cocotb) or as internal TB signals (`UVM`). The macros live
// only from here to the `undef block after the module header.
`ifndef UVM
    // cocotb shape: every entry is a pin-level ANSI port, published to cocotb
    // through the Verilator metacomment (smc_public_scope.vlt publishes the
    // whole module as well).
    `define SMC_TB_IN_FIRST(dtype, name) input  wire dtype name /*verilator public_flat_rw*/
    `define SMC_TB_IN(dtype, name)     , input  wire dtype name /*verilator public_flat_rw*/
    `define SMC_TB_OUT(dtype, name)    , output dtype name /*verilator public_flat_rw*/
`else
    // SV-UVM shape: every entry is an internal TB signal for the harness
    // block at the end of this module.
    `define SMC_TB_IN_FIRST(dtype, name) dtype name;
    `define SMC_TB_IN(dtype, name) dtype name;
    `define SMC_TB_OUT(dtype, name) dtype name;
`endif

module smc_uvm_top
    import smc_pkg::*;
    import smc_efuse_pkg::*;
    import smc_4core_cpu_pkg::*;
`ifndef UVM
(
`ifndef SMC_DUAL
    `include "smc_tb_signal_list.svh"
`else  // SMC_DUAL
    // ==================================================================
    // Dual-instance port surface.
    //
    // Only the surface the OCCP boot flow needs is lifted: clocks/resets, one
    // inbound AXI manager per instance, the shared I3C pads, and
    // scratch/ROM-fetch observability. The clock inputs toggle both
    // instances' pll_wrap oscillators; clk_*_o export the target instance's
    // generated clocks.
    input wire logic clk_smc_i /*verilator public_flat_rw*/,
    input wire logic clk_ref_i /*verilator public_flat_rw*/,
    input wire logic clk_periph_i /*verilator public_flat_rw*/,
    output logic clk_smc_o /*verilator public_flat_rw*/,
    output logic clk_ref_o /*verilator public_flat_rw*/,
    output logic clk_periph_o /*verilator public_flat_rw*/,

    input wire logic powergood_i /*verilator public_flat_rw*/,
    input wire logic rst_cold_ni /*verilator public_flat_rw*/,
    input wire logic rst_cool_ni /*verilator public_flat_rw*/,

    // Per-instance bring-up observability.
    output logic dut_powergood_stable_o /*verilator public_flat_rw*/,
    output logic bfm_powergood_stable_o /*verilator public_flat_rw*/,
    output logic dut_rst_primary_smc_clk_no /*verilator public_flat_rw*/,
    output logic bfm_rst_primary_smc_clk_no /*verilator public_flat_rw*/,
    output logic dut_fuse_sense_done_o /*verilator public_flat_rw*/,
    output logic bfm_fuse_sense_done_o /*verilator public_flat_rw*/,
    output logic dut_init_mem_done_o /*verilator public_flat_rw*/,
    output logic bfm_init_mem_done_o /*verilator public_flat_rw*/,
    // Fault outputs, latched sticky per instance until cold reset.
    output logic dut_cluster_ded_seen_o /*verilator public_flat_rw*/,
    output logic bfm_cluster_ded_seen_o /*verilator public_flat_rw*/,
    output logic dut_wdt_first_timeout_seen_o /*verilator public_flat_rw*/,
    output logic bfm_wdt_first_timeout_seen_o /*verilator public_flat_rw*/,
    output logic dut_wdt_second_timeout_seen_o /*verilator public_flat_rw*/,
    output logic bfm_wdt_second_timeout_seen_o /*verilator public_flat_rw*/,

    // Shared I3C0 bus. *_ext_low lets a cocotb VIP join the same
    // wired-AND as a third driver; unused by the dual-firmware flow.
    input  wire logic tb_i3c0_scl_ext_low /*verilator public_flat_rw*/,
    input  wire logic tb_i3c0_sda_ext_low /*verilator public_flat_rw*/,
    output logic      tb_i3c0_scl /*verilator public_flat_rw*/,
    output logic      tb_i3c0_sda /*verilator public_flat_rw*/,
    output logic      tb_i3c0_scl_dut_low /*verilator public_flat_rw*/,
    output logic      tb_i3c0_sda_dut_low /*verilator public_flat_rw*/,
    output logic      tb_i3c0_scl_bfm_low /*verilator public_flat_rw*/,
    output logic      tb_i3c0_sda_bfm_low /*verilator public_flat_rw*/,
    // Bus activity counters: proof that the two instances actually talked,
    // independent of any firmware-reported result.
    // Per-channel view of the three cross-wired I3C channels {0, 1, 3}. Index
    // is the position in that list, not the I3C instance number.
    //
    // Per-channel I3C activity, one flat scalar per position. An unpacked-array
    // port (`logic [7:0] x [3]` assigned '{0,1,3}) reads back through cocotb as
    // [0,0,0], silently mis-attributing every per-channel count, so the counts
    // are flat scalars and tb_i3c_channel_id_N carries the instance each
    // position watches, asserted by smc_dual_elaboration_test rather than
    // assumed.
    output logic [7:0]      tb_i3c_channel_id_0 /*verilator public_flat_rw*/,
    output logic [7:0]      tb_bfm_i3c_wsel /*verilator public_flat_rw*/,
    output logic [7:0]      tb_i3c_channel_id_1 /*verilator public_flat_rw*/,
    output logic [7:0]      tb_i3c_channel_id_2 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i3c_scl_fall_count_0 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i3c_scl_fall_count_1 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i3c_scl_fall_count_2 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i3c_start_count_0 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i3c_start_count_1 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i3c_start_count_2 /*verilator public_flat_rw*/,

    // Strap-capture gate per instance. cocotb holds the strap pads until this
    // rises, which is when the padring latches them.
    output logic            dut_rst_cold_stable_ref_clk_no /*verilator public_flat_rw*/,
    output logic            bfm_rst_cold_stable_ref_clk_no /*verilator public_flat_rw*/,

    // One pair per I2C channel, since each channel is its own point-to-point bus.
    output logic [31:0]     tb_i2c_scl_fall_count_0 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i2c_scl_fall_count_1 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i2c_start_count_0 /*verilator public_flat_rw*/,
    output logic [31:0]     tb_i2c_start_count_1 /*verilator public_flat_rw*/,

    // Last AXI-Lite write seen by the controller's I3C CSR wrapper, and the
    // instance its decode selected. Direct evidence for "the firmware wrote
    // instance N's window; which core actually got it?".
    output logic [31:0]     tb_bfm_i3c_awaddr /*verilator public_flat_rw*/,

    // OCCP target-up pad (58), target -> controller.
    output logic tb_gpio58_from_dut /*verilator public_flat_rw*/,
    output logic tb_gpio58_bus /*verilator public_flat_rw*/,

    // Runtime primary/secondary strap per instance.
    input wire logic dut_chiplet_is_primary /*verilator public_flat_rw*/,
    input wire logic bfm_chiplet_is_primary /*verilator public_flat_rw*/,

    // Per-instance boot-stall hold, driven by cocotb during bring-up.
    input wire logic dut_boot_stall_hold /*verilator public_flat_rw*/,
    input wire logic bfm_boot_stall_hold /*verilator public_flat_rw*/,

    // Per-instance GPIO strap override (pads read by smc_padring straps).
    input wire logic [smc_pkg::NumGpioWraps-1:0] dut_gpio_ext_drive_en /*verilator public_flat_rw*/,
    input wire logic [smc_pkg::NumGpioWraps-1:0] dut_gpio_ext_drive_value /*verilator public_flat_rw*/,
    input wire logic [smc_pkg::NumGpioWraps-1:0] bfm_gpio_ext_drive_en /*verilator public_flat_rw*/,
    input wire logic [smc_pkg::NumGpioWraps-1:0] bfm_gpio_ext_drive_value /*verilator public_flat_rw*/,

    // Per-instance product lifecycle state, {diff_n, diff_p}. The ROM reads it
    // through CHIP_CONFIG.LC_STATE to decide whether the part is in a secure
    // lifecycle, so a test that needs the secure branch -- or an illegal
    // encoding -- has to change it before cold reset is released.
    input wire logic [2*smc_pkg::LcStateWidth-1:0] dut_lc_state /*verilator public_flat_rw*/,
    input wire logic [2*smc_pkg::LcStateWidth-1:0] bfm_lc_state /*verilator public_flat_rw*/,

    // Per-instance BISR/MBIST result reporting. The boot sequencer waits for
    // the two `done` lines and then branches on `success`/`pass`, so the DFT
    // tests drive failure here and a timeout is simply `done` never arriving.
    // Idle values are set by SmcDualHarness.idle_pins(): done/success/pass high
    // and abort low, which is the "no external BISR/MBIST agent" posture every
    // other test needs to boot at all.
    input wire logic dut_mem_repair_done /*verilator public_flat_rw*/,
    input wire logic dut_mem_repair_success /*verilator public_flat_rw*/,
    input wire logic dut_mem_repair_abort /*verilator public_flat_rw*/,
    input wire logic dut_mbist_done /*verilator public_flat_rw*/,
    input wire logic dut_mbist_pass /*verilator public_flat_rw*/,
    input wire logic dut_mbist_abort /*verilator public_flat_rw*/,
    input wire logic bfm_mem_repair_done /*verilator public_flat_rw*/,
    input wire logic bfm_mem_repair_success /*verilator public_flat_rw*/,
    input wire logic bfm_mem_repair_abort /*verilator public_flat_rw*/,
    input wire logic bfm_mbist_done /*verilator public_flat_rw*/,
    input wire logic bfm_mbist_pass /*verilator public_flat_rw*/,
    input wire logic bfm_mbist_abort /*verilator public_flat_rw*/,

    // ------------------------------------------------------------------
    // Inbound AXI manager into u_dut (SEP_IN). Same flat shape and prefix as
    // the single-instance half's s_axi so the existing SmcSysAxiAgent binds
    // unchanged.
    // ------------------------------------------------------------------
    input  wire logic [5:0]   s_axi_awid /*verilator public_flat_rw*/,
    input  wire logic [55:0]  s_axi_awaddr /*verilator public_flat_rw*/,
    input  wire logic [7:0]   s_axi_awlen /*verilator public_flat_rw*/,
    input  wire logic [2:0]   s_axi_awsize /*verilator public_flat_rw*/,
    input  wire logic [1:0]   s_axi_awburst /*verilator public_flat_rw*/,
    input  wire logic         s_axi_awlock /*verilator public_flat_rw*/,
    input  wire logic [3:0]   s_axi_awcache /*verilator public_flat_rw*/,
    input  wire logic [2:0]   s_axi_awprot /*verilator public_flat_rw*/,
    input  wire logic [3:0]   s_axi_awqos /*verilator public_flat_rw*/,
    input  wire logic [3:0]   s_axi_awregion /*verilator public_flat_rw*/,
    input  wire logic [11:0]  s_axi_awuser /*verilator public_flat_rw*/,
    input  wire logic         s_axi_awvalid /*verilator public_flat_rw*/,
    output logic              s_axi_awready /*verilator public_flat_rw*/,
    input  wire logic [63:0]  s_axi_wdata /*verilator public_flat_rw*/,
    input  wire logic [7:0]   s_axi_wstrb /*verilator public_flat_rw*/,
    input  wire logic         s_axi_wlast /*verilator public_flat_rw*/,
    input  wire logic [11:0]  s_axi_wuser /*verilator public_flat_rw*/,
    input  wire logic         s_axi_wvalid /*verilator public_flat_rw*/,
    output logic              s_axi_wready /*verilator public_flat_rw*/,
    output logic [5:0]        s_axi_bid /*verilator public_flat_rw*/,
    output logic [1:0]        s_axi_bresp /*verilator public_flat_rw*/,
    output logic [11:0]       s_axi_buser /*verilator public_flat_rw*/,
    output logic              s_axi_bvalid /*verilator public_flat_rw*/,
    input  wire logic         s_axi_bready /*verilator public_flat_rw*/,
    input  wire logic [5:0]   s_axi_arid /*verilator public_flat_rw*/,
    input  wire logic [55:0]  s_axi_araddr /*verilator public_flat_rw*/,
    input  wire logic [7:0]   s_axi_arlen /*verilator public_flat_rw*/,
    input  wire logic [2:0]   s_axi_arsize /*verilator public_flat_rw*/,
    input  wire logic [1:0]   s_axi_arburst /*verilator public_flat_rw*/,
    input  wire logic         s_axi_arlock /*verilator public_flat_rw*/,
    input  wire logic [3:0]   s_axi_arcache /*verilator public_flat_rw*/,
    input  wire logic [2:0]   s_axi_arprot /*verilator public_flat_rw*/,
    input  wire logic [3:0]   s_axi_arqos /*verilator public_flat_rw*/,
    input  wire logic [3:0]   s_axi_arregion /*verilator public_flat_rw*/,
    input  wire logic [11:0]  s_axi_aruser /*verilator public_flat_rw*/,
    input  wire logic         s_axi_arvalid /*verilator public_flat_rw*/,
    output logic              s_axi_arready /*verilator public_flat_rw*/,
    output logic [5:0]        s_axi_rid /*verilator public_flat_rw*/,
    output logic [63:0]       s_axi_rdata /*verilator public_flat_rw*/,
    output logic [1:0]        s_axi_rresp /*verilator public_flat_rw*/,
    output logic              s_axi_rlast /*verilator public_flat_rw*/,
    output logic [11:0]       s_axi_ruser /*verilator public_flat_rw*/,
    output logic              s_axi_rvalid /*verilator public_flat_rw*/,
    input  wire logic         s_axi_rready /*verilator public_flat_rw*/,

    // ------------------------------------------------------------------
    // Inbound AXI manager into u_bfm (SEP_IN). This is how cocotb seeds the
    // controller: payload into its SRAM and the scratch 5-8 boot protocol.
    // Prefix `bfm_axi` -> SmcSysAxiAgent(bus_prefix="bfm_axi").
    // ------------------------------------------------------------------
    input  wire logic [5:0]   bfm_axi_awid /*verilator public_flat_rw*/,
    input  wire logic [55:0]  bfm_axi_awaddr /*verilator public_flat_rw*/,
    input  wire logic [7:0]   bfm_axi_awlen /*verilator public_flat_rw*/,
    input  wire logic [2:0]   bfm_axi_awsize /*verilator public_flat_rw*/,
    input  wire logic [1:0]   bfm_axi_awburst /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_awlock /*verilator public_flat_rw*/,
    input  wire logic [3:0]   bfm_axi_awcache /*verilator public_flat_rw*/,
    input  wire logic [2:0]   bfm_axi_awprot /*verilator public_flat_rw*/,
    input  wire logic [3:0]   bfm_axi_awqos /*verilator public_flat_rw*/,
    input  wire logic [3:0]   bfm_axi_awregion /*verilator public_flat_rw*/,
    input  wire logic [11:0]  bfm_axi_awuser /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_awvalid /*verilator public_flat_rw*/,
    output logic              bfm_axi_awready /*verilator public_flat_rw*/,
    input  wire logic [63:0]  bfm_axi_wdata /*verilator public_flat_rw*/,
    input  wire logic [7:0]   bfm_axi_wstrb /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_wlast /*verilator public_flat_rw*/,
    input  wire logic [11:0]  bfm_axi_wuser /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_wvalid /*verilator public_flat_rw*/,
    output logic              bfm_axi_wready /*verilator public_flat_rw*/,
    output logic [5:0]        bfm_axi_bid /*verilator public_flat_rw*/,
    output logic [1:0]        bfm_axi_bresp /*verilator public_flat_rw*/,
    output logic [11:0]       bfm_axi_buser /*verilator public_flat_rw*/,
    output logic              bfm_axi_bvalid /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_bready /*verilator public_flat_rw*/,
    input  wire logic [5:0]   bfm_axi_arid /*verilator public_flat_rw*/,
    input  wire logic [55:0]  bfm_axi_araddr /*verilator public_flat_rw*/,
    input  wire logic [7:0]   bfm_axi_arlen /*verilator public_flat_rw*/,
    input  wire logic [2:0]   bfm_axi_arsize /*verilator public_flat_rw*/,
    input  wire logic [1:0]   bfm_axi_arburst /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_arlock /*verilator public_flat_rw*/,
    input  wire logic [3:0]   bfm_axi_arcache /*verilator public_flat_rw*/,
    input  wire logic [2:0]   bfm_axi_arprot /*verilator public_flat_rw*/,
    input  wire logic [3:0]   bfm_axi_arqos /*verilator public_flat_rw*/,
    input  wire logic [3:0]   bfm_axi_arregion /*verilator public_flat_rw*/,
    input  wire logic [11:0]  bfm_axi_aruser /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_arvalid /*verilator public_flat_rw*/,
    output logic              bfm_axi_arready /*verilator public_flat_rw*/,
    output logic [5:0]        bfm_axi_rid /*verilator public_flat_rw*/,
    output logic [63:0]       bfm_axi_rdata /*verilator public_flat_rw*/,
    output logic [1:0]        bfm_axi_rresp /*verilator public_flat_rw*/,
    output logic              bfm_axi_rlast /*verilator public_flat_rw*/,
    output logic [11:0]       bfm_axi_ruser /*verilator public_flat_rw*/,
    output logic              bfm_axi_rvalid /*verilator public_flat_rw*/,
    input  wire logic         bfm_axi_rready /*verilator public_flat_rw*/,

    // ------------------------------------------------------------------
    // Firmware observability, per instance.
    // ------------------------------------------------------------------
    // Scratch 2 is the firmware virtual console (smc_scratchpad.h
    // SMC_SCRATCH_SIM_VIRT_CONSOLE). The DV firmware's simputs() is
    // unconditional, so the controller's own OCCP trace streams out here; the
    // cocotb side decodes it. Lifted for both instances so the target's trace
    // is available too if its ROM is ever built with prints enabled.
    output logic [31:0] dut_scratch2 /*verilator public_flat_rw*/,
    output logic [31:0] bfm_scratch2 /*verilator public_flat_rw*/,
    output logic [31:0] dut_rom_read_count /*verilator public_flat_rw*/,
    output logic [31:0] bfm_rom_read_count /*verilator public_flat_rw*/,
    output logic [31:0] dut_scratch_write_count /*verilator public_flat_rw*/,
    output logic        dut_external_gpio_ctrl_access_seen /*verilator public_flat_rw*/,
    // Scratch RAM reads are the instruction-fetch signal for an SRAM-resident
    // image: it separates "the core never started" from "the core fetched and
    // then died", which the retired-PC value alone cannot.
    output logic [31:0] dut_scratch_read_count /*verilator public_flat_rw*/,
    output logic [57:0] dut_wb_pc0 /*verilator public_flat_rw*/,
    output logic [57:0] bfm_wb_pc0 /*verilator public_flat_rw*/,
    // Hart 0 retirement record per instance (Rocket CSR trace bundle) and the
    // core reset that masks it; the writeback registers behind the bundle have
    // no reset. Consumer: cocotb/env/smc_cpu_trace_monitor.py.
    output logic        dut_cpu_core_reset_n /*verilator public_flat_rw*/,
    output logic        dut_cpu_trace_valid /*verilator public_flat_rw*/,
    output logic [57:0] dut_cpu_trace_pc /*verilator public_flat_rw*/,
    output logic [31:0] dut_cpu_trace_insn /*verilator public_flat_rw*/,
    output logic        dut_cpu_trace_exc /*verilator public_flat_rw*/,
    output logic [63:0] dut_cpu_trace_cause /*verilator public_flat_rw*/,
    output logic [57:0] dut_cpu_trace_tval /*verilator public_flat_rw*/,
    output logic        bfm_cpu_core_reset_n /*verilator public_flat_rw*/,
    output logic        bfm_cpu_trace_valid /*verilator public_flat_rw*/,
    output logic [57:0] bfm_cpu_trace_pc /*verilator public_flat_rw*/,
    output logic [31:0] bfm_cpu_trace_insn /*verilator public_flat_rw*/,
    output logic        bfm_cpu_trace_exc /*verilator public_flat_rw*/,
    output logic [63:0] bfm_cpu_trace_cause /*verilator public_flat_rw*/,
    output logic [57:0] bfm_cpu_trace_tval /*verilator public_flat_rw*/,
    // Target harts 1-3 retirement records, each masked while its core is in
    // reset, so a test can see which harts execute which ROM code.
    output logic        dut_hart1_trace_valid /*verilator public_flat_rw*/,
    output logic        dut_hart1_trace_exc /*verilator public_flat_rw*/,
    output logic [57:0] dut_hart1_trace_pc /*verilator public_flat_rw*/,
    output logic        dut_hart2_trace_valid /*verilator public_flat_rw*/,
    output logic        dut_hart2_trace_exc /*verilator public_flat_rw*/,
    output logic [57:0] dut_hart2_trace_pc /*verilator public_flat_rw*/,
    output logic        dut_hart3_trace_valid /*verilator public_flat_rw*/,
    output logic        dut_hart3_trace_exc /*verilator public_flat_rw*/,
    output logic [57:0] dut_hart3_trace_pc /*verilator public_flat_rw*/,

    // ------------------------------------------------------------------
    // Read-only peek into the TARGET's scratch SRAM.
    //
    // Evidence only. The OCCP boot flow has two failure modes that look
    // identical from the outside -- "the bytes never arrived" and "the bytes
    // arrived but did not execute" -- and nothing else on this top can tell
    // them apart. The decode is smc_scratch_map_pkg's, which
    // smc_dual_axi_sram_probe_test cross-checks against the AXI path into this
    // window; this port is evidence for triage and never a gate.
    //
    // Strictly a read. It must never be used to deposit the payload, flush a
    // cache, or otherwise help the DUT reach a pass -- that would hide the very
    // defect this port exists to identify.
    input  wire logic [19:0] tb_dut_scratch_peek_offset /*verilator public_flat_rw*/,
    output logic [63:0]      tb_dut_scratch_peek_data /*verilator public_flat_rw*/,
    output logic [7:0]       tb_dut_scratch_peek_ecc /*verilator public_flat_rw*/,
    // Same, for the CONTROLLER. Needed to prove the payload is where scratch 5
    // says it is before blaming the transfer: the controller reads the image out
    // of its own SRAM with ordinary loads, and a preload that landed in the
    // wrong place would send zeros while every OCCP header still looked perfect.
    input  wire logic [19:0] tb_bfm_scratch_peek_offset /*verilator public_flat_rw*/,
    output logic [63:0]      tb_bfm_scratch_peek_data /*verilator public_flat_rw*/,
    output logic [7:0]       tb_bfm_scratch_peek_ecc /*verilator public_flat_rw*/,

    // ------------------------------------------------------------------
    // Controller I3C TX-port snoop (read-only).
    //
    // The one link in the OCCP chain that nothing else can observe: what the
    // controller actually pushes into the I3C core's PIO TX port. It separates
    // "the controller read zeros out of its own SRAM and streamed zeros" from
    // "the controller streamed the payload and it was lost on the bus or in the
    // target's receive path".
    //
    // Snoops the AXI-Lite write channel into u_bfm's I3C wrapper, filtered to
    // the TX_PORT offset (0x088). Captures the first words of each transfer;
    // for a 100-byte OCCP WRITE frame the first 8 DWORDs cover the 8-byte
    // request header, the 12 metadata bytes, and the first 12 payload bytes --
    // the header/payload boundary, so a payload lost between the controller's
    // SRAM read and the bus shows up here.
    output logic [31:0] tb_bfm_i3c_tx_count /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_0 /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_1 /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_2 /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_3 /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_4 /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_5 /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_6 /*verilator public_flat_rw*/,
    output logic [31:0] tb_bfm_i3c_tx_word_7 /*verilator public_flat_rw*/,

    // Elaboration alias.
    output logic dual_present_o /*verilator public_flat_rw*/
`endif  // SMC_DUAL
);
`else
;
    `include "smc_tb_signal_list.svh"
`endif

`undef SMC_TB_IN_FIRST
`undef SMC_TB_IN
`undef SMC_TB_OUT

    // The three domain clocks, taken from the pll_wrap inside the DUT (the
    // target instance under SMC_DUAL) and exported on clk_*_o.
    logic clk_smc, clk_ref, clk_periph;

    // Every file-path plusarg this bench and its models consume; a present one
    // whose file cannot be opened ends the run at time 0.
    // +smc_efuse_hex is not listed: the eFuse image leaves write that file
    // during the run, so efuse_bank_model checks it when it reads it.
    `include "ocah_path_plusargs.svh"
    initial begin : path_plusarg_guard
        static string names[] = '{
            "smc_scratch_ram_hex", "smc_shadow_reg_preload", "occp_payload_bin"
        };
        ocah_require_file_plusargs(names);
    end

`ifndef UVM
    // The pre-sim hook (cocotb/dv_sim_prestage.py) writes the image a test selects to these
    // names in the sim directory; each CPU ROM loads its file at time 0.
    localparam string RomInitFile    = "smc_rom_init.hex";
    localparam string BfmRomInitFile = "smc_bfm_rom_init.hex";
`else
    // The SV-UVM shape loads no CPU ROM image.
    localparam string RomInitFile    = "";
    localparam string BfmRomInitFile = "";
`endif

    // The CPU ROMs take their contents only from their init files, so a run that names a
    // retired ROM image plusarg, or whose init file is absent, ends at time 0.
    initial begin : rom_init_guard
        static string init_files[] = '{
            RomInitFile
`ifdef SMC_DUAL
            , BfmRomInitFile
`endif
        };
        int fd;
        if ($test$plusargs("rom_bin64")) rom_plusarg_retired("rom_bin64");
        if ($test$plusargs("rom_hex")) rom_plusarg_retired("rom_hex");
        if ($test$plusargs("smc_rom_hex")) rom_plusarg_retired("smc_rom_hex");
        if ($test$plusargs("bfm_rom_hex")) rom_plusarg_retired("bfm_rom_hex");
        if ($test$plusargs("bfm_rom_bin64")) rom_plusarg_retired("bfm_rom_bin64");
        foreach (init_files[i]) begin
            if (init_files[i] != "") begin
                fd = $fopen(init_files[i], "r");
                if (fd == 0)
                    $fatal(1, "[tb_top] CPU ROM init file %0s is absent from the sim directory: run the test through tools/dv/run_dv.py, whose pre-sim hook stages it", init_files[i]);
                $fclose(fd);
            end
        end
    end

    function automatic void rom_plusarg_retired(string name);
        $fatal(1, "[tb_top] +%0s is retired: the CPU ROMs load only their init files; select an image with +smc_rom_image or +smc_bfm_rom_image in the testlist entry, which cocotb/dv_sim_prestage.py stages", name);
    endfunction

`ifndef SMC_DUAL
    /* verilator public_module */

    // Cocotb drives rst_cold_ni / rst_cool_ni / powergood_i after time 0.
    // Until then each input wire is Z, and PeakRDL immediate asserts in an
    // always_ff else treat `if (~arst_n)` as false when arst_n is X/Z. Hold
    // the safe idle (resets asserted, powergood low) until the port is a
    // known 0/1, then follow. An X/Z after cocotb has driven the port is a
    // testbench defect: latching the last good level would hide it, so it
    // fails here instead.
    //
    // $fatal, not $error: $error only prints on Xcelium and VCS -- the run
    // would go green with the DUT on a stale reset level. It is also not a DUT
    // finding that a scoreboard should weigh; the stimulus is wrong and nothing
    // after it means anything.
    //
    // Each block is sensitive to its input alone rather than @(*). Under @(*)
    // the *_driven flag it writes is also in its own inferred sensitivity
    // list, which makes the block self-retriggering and draws UNOPTFLAT and
    // LATCH from Verilator; *_int holds the last known level between events.
    logic rst_cold_n_int = 1'b0;
    logic rst_cold_n_driven = 1'b0;
    always @(rst_cold_ni) begin
        if ((rst_cold_ni === 1'b0) || (rst_cold_ni === 1'b1)) begin
            rst_cold_n_int = rst_cold_ni;
            rst_cold_n_driven = 1'b1;
        end else if (rst_cold_n_driven) begin
            $fatal(1, "%0t: rst_cold_ni went %b after being driven; the DUT would run on the last known level",
                   $time, rst_cold_ni);
        end
    end

    // rst_telemetry_ni follows the cold reset, and a test holds it low on its
    // own with tb_rst_telemetry_hold. Only a known 1 holds it, so a test that
    // does not drive the knob sees the port exactly as the cold reset.
    wire rst_telemetry_n_tb = rst_cold_n_int && !(tb_rst_telemetry_hold === 1'b1);
    assign tb_rst_telemetry_n = rst_telemetry_n_tb;

    // ext_debug_bus_i idles at 0. Only a known 1 on a tb_ext_debug_bus bit
    // drives that bit of the port high, so an undriven knob leaves the bus 0.
    logic [511:0] ext_debug_bus_tb;
    always_comb begin
        for (int unsigned i = 0; i < 512; i++) begin
            ext_debug_bus_tb[i] = (tb_ext_debug_bus[i] === 1'b1);
        end
    end

    logic rst_cool_n_int = 1'b0;
    logic rst_cool_n_driven = 1'b0;
    always @(rst_cool_ni) begin
        if ((rst_cool_ni === 1'b0) || (rst_cool_ni === 1'b1)) begin
            rst_cool_n_int = rst_cool_ni;
            rst_cool_n_driven = 1'b1;
        end else if (rst_cool_n_driven) begin
            $fatal(1, "%0t: rst_cool_ni went %b after being driven; the DUT would run on the last known level",
                   $time, rst_cool_ni);
        end
    end

    logic powergood_int = 1'b0;
    logic powergood_driven = 1'b0;
    always @(powergood_i) begin
        if ((powergood_i === 1'b0) || (powergood_i === 1'b1)) begin
            powergood_int = powergood_i;
            powergood_driven = 1'b1;
        end else if (powergood_driven) begin
            $fatal(1, "%0t: powergood_i went %b after being driven; the DUT would run on the last known level",
                   $time, powergood_i);
        end
    end

    // Assertion classes held off, and why each is not a DUT contract here.
    //
    // noXOnCsI: prim_rom.sv:40 is `assert property (@(posedge clk_i)
    // disable iff (('0) !== '0) !$isunknown(req_i))`. The disable is never
    // true, so the reset hold above cannot gate it, and req_i is X until
    // the TileLink converter leaves reset. Hold this one assertion off
    // until cold reset has released and one SMC clock edge has sampled a
    // known req_i, then re-arm by the assertion's own hierarchical name
    // so a later X still fails. $assertcontrol is not used: the commercial
    // compile timescale is 1ns/1ps, and Xcelium rejects $assertcontrol(4, 31).
`ifndef VERILATOR
    initial begin
        $assertoff(0, u_dut.u_smc_ip_integration.u_mems.u_rom_mem.u_mem.noXOnCsI);
        wait (rst_cold_n_int === 1'b1);
        @(posedge clk_smc);
        $asserton(0, u_dut.u_smc_ip_integration.u_mems.u_rom_mem.u_mem.noXOnCsI);
    end
`endif

    // assert_bad_ext_{rd,wr}_ack: the PeakRDL blocks with external registers
    // (cpu_ctrl, reset_unit, system_timer_octs) check their ack strobes as
    // simple immediate asserts in the else arm of `if (~arst_n)`. The first
    // clk_sys edge is at time 0, before the reset tree has resolved, so
    // arst_n is X, the else arm runs, and each assert fails once on X
    // operands in every simulation. $assertoff does not reach simple
    // immediate asserts, so this uses $assertcontrol (control 4 = off,
    // 3 = on; assertion type 2 = simple immediate; directive 1 = assert)
    // on the three register-block instances until cold reset has released
    // and one SMC clock edge has passed. The off call and the first clock
    // edge are both active at time 0; VCS orders the initial first. VCS
    // only: the Xcelium build has no coverage configuration and keeps the
    // time-0 failures.
`ifdef VCS
    initial begin
        $assertcontrol(4, 2, 1, 0,
            u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.u_cpu_ctrl_reg,
            u_dut.u_smc.u_smc_peripherals.u_smc_reset_unit.u_reset_unit_reg,
            u_dut.u_smc.u_smc_peripherals.u_system_timer_octs.u_reg);
        wait (rst_cold_n_int === 1'b1);
        @(posedge clk_smc);
        $assertcontrol(3, 2, 1, 0,
            u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.u_cpu_ctrl_reg,
            u_dut.u_smc.u_smc_peripherals.u_smc_reset_unit.u_reset_unit_reg,
            u_dut.u_smc.u_smc_peripherals.u_system_timer_octs.u_reg);
    end
`endif

    localparam logic [31:0] SmcTestPass = 32'hACAF_ACA1;
    localparam logic [31:0] SmcTestFail = 32'hFFFF_FFFF;

    smc_sep_in_56_64_6_12_axi_req_t  sep_axi_in_req;
    smc_sep_in_56_64_6_12_axi_resp_t sep_axi_in_resp;
    smc_sys_in_56_64_6_12_axi_req_t  sys_axi_in_req;
    smc_sys_in_56_64_6_12_axi_resp_t sys_axi_in_resp;
    smc_jtag_56_64_2_12_axi_req_t    jtag_axi_in_req;
    smc_jtag_56_64_2_12_axi_resp_t   jtag_axi_in_resp;
    smc_sys_out_56_64_8_12_axi_req_t  output_axi_req;
    smc_sys_out_56_64_8_12_axi_resp_t output_axi_resp;

    // Physical GPIO pad bus between smc_wrapper's internal smc <->
    // smc_ip_integration prim_pad_shim instances and this TB. Driven by the
    // per-pin injection block below; see header risk note.
    wire [smc_pkg::NumGpioWraps-1:0] gpio_pad_io;
    logic [smc_pkg::NumGpioWraps-1:0] tb_pad_drive_en;
    logic [smc_pkg::NumGpioWraps-1:0] tb_pad_drive_val;

    // Telemetry ATB bundle. Every receiver's AT channel is lifted to the signal
    // list; the AF channel is lifted for receiver 0 only and every receiver
    // above index 2 keeps the constants the tie-off below presented.
    telemetry_receiver_pkg::telemetry_data_t
        [smc_config_pkg::NumTelemetryReceivers-1:0] tb_telemetry_atdata;
    telemetry_receiver_pkg::atb_id_t
        [smc_config_pkg::NumTelemetryReceivers-1:0] tb_telemetry_atid;
    logic [smc_config_pkg::NumTelemetryReceivers-1:0] tb_telemetry_atvalid;
    logic [smc_config_pkg::NumTelemetryReceivers-1:0] tb_telemetry_atready;
    logic [smc_config_pkg::NumTelemetryReceivers-1:0] tb_telemetry_afvalid;
    logic [smc_config_pkg::NumTelemetryReceivers-1:0] tb_telemetry_afready;

    assign tb_telemetry_atdata[0] = tb_telemetry0_atdata;
    assign tb_telemetry_atid[0] = tb_telemetry0_atid;
    assign tb_telemetry_atvalid[0] = tb_telemetry0_atvalid;
    assign tb_telemetry0_atready = tb_telemetry_atready[0];
    assign tb_telemetry0_afvalid = tb_telemetry_afvalid[0];
    assign tb_telemetry_afready[0] = tb_telemetry0_afready;
    if (smc_config_pkg::NumTelemetryReceivers > 1) begin : gen_tel1_lift
        assign tb_telemetry_atdata[1] = tb_telemetry1_atdata;
        assign tb_telemetry_atid[1] = tb_telemetry1_atid;
        assign tb_telemetry_atvalid[1] = tb_telemetry1_atvalid;
        assign tb_telemetry1_atready = tb_telemetry_atready[1];
    end else begin : gen_tel1_absent
        assign tb_telemetry1_atready = 1'b0;
    end
    if (smc_config_pkg::NumTelemetryReceivers > 2) begin : gen_tel2_lift
        assign tb_telemetry_atdata[2] = tb_telemetry2_atdata;
        assign tb_telemetry_atid[2] = tb_telemetry2_atid;
        assign tb_telemetry_atvalid[2] = tb_telemetry2_atvalid;
        assign tb_telemetry2_atready = tb_telemetry_atready[2];
    end else begin : gen_tel2_absent
        assign tb_telemetry2_atready = 1'b0;
    end
    // Receivers past index 2 are tied idle (atdata/atid 0, atvalid 0); the AF
    // channel of every receiver except 0 holds afready high.
    for (genvar tel_i = 3; tel_i < smc_config_pkg::NumTelemetryReceivers; tel_i++) begin : gen_tel_at_tie
        assign tb_telemetry_atdata[tel_i] = '0;
        assign tb_telemetry_atid[tel_i] = '0;
        assign tb_telemetry_atvalid[tel_i] = 1'b0;
    end
    for (genvar tel_i = 1; tel_i < smc_config_pkg::NumTelemetryReceivers; tel_i++) begin : gen_tel_af_tie
        assign tb_telemetry_afready[tel_i] = 1'b1;
    end

    // The adopter external window (PLL / PVT / GPIO ctrl) and the eFuse
    // bank/shim macro live inside hw/top/smc_ip_integration.sv (u_smc's
    // smc_external_req_o feeds u_smc_ip_integration directly inside
    // smc_wrapper), so they are not boundary ports of smc_wrapper and nothing
    // is declared or terminated for them at this TB level (see header comment).
    // DTP CSR (axil_dtp_csr_req_o) is a smc_wrapper boundary port.
    smc_axil_32_32_req_t  axil_dtp_csr_req;
    smc_axil_32_32_resp_t axil_dtp_csr_resp;

    // Direct smc_wrapper boundary ports (top-level outputs).
    logic sync_irq;
    logic [smc_pkg::NumGpioWraps-1:0]     gpio_interrupt;
    logic [smc_config_pkg::NumUart-1:0]   uart_interrupt;
    logic [smc_config_pkg::NumI2c-1:0]    i2c_interrupt;
    logic [smc_config_pkg::NumI3c-1:0]    i3c_interrupt;
    // Boundary ports observed only by the cov/sv functional-coverage modules.
    logic                                  rst_primary_periph_clk_n;
    smc_efuse_pkg::efuse_map_t             shadow_regs;
    logic [31:0]                           smc_region_size;
    logic [31:0]                           ss_config;
    logic [63:0]                           timer_count;
    logic                                  lc_sigint_err;
    smc_pkg::smc_ras_t                     smc_ras;
    logic [cla_pkg::CLA_NUMBER_OF_CUSTOM_ACTIONS-1:0] cla_ext_action_custom;
    logic                                  ext_boot_seq_done;

    localparam int unsigned I2c0SclPad = 37;
    localparam int unsigned I2c0SdaPad = 38;
    localparam int unsigned I2c0SmbAlertPad = 39;
    localparam int unsigned I2c0SmbSusPad = 40;
    // I2C1/I2C2 pads (padring: 37+4*i / 38+4*i). +smc_i2c_shared_bus joins
    // them to the I2C0 open-drain bus for controller-to-target loops.
    localparam int unsigned I2c1SclPad = 41;
    localparam int unsigned I2c1SdaPad = 42;
    localparam int unsigned I2c1SmbAlertPad = 43;
    localparam int unsigned I2c1SmbSusPad = 44;
    localparam int unsigned I2c2SclPad = 45;
    localparam int unsigned I2c2SdaPad = 46;
    localparam int unsigned I2c2SmbAlertPad = 47;
    localparam int unsigned I2c2SmbSusPad = 48;
    localparam int unsigned I3c0SclPad = 27;
    localparam int unsigned I3c0SdaPad = 28;
    // Per smc_padring.sv gen_uart_connections (base 11+4*u): RX is pad -> core,
    // TX is core -> pad.
    localparam int unsigned Uart0RxPad = 11;
    localparam int unsigned Uart0TxPad = 12;
    localparam int unsigned Uart1RxPad = 11 + (1 * 4); // pad 15
    localparam int unsigned Uart1TxPad = 12 + (1 * 4); // pad 16
    localparam int unsigned Uart2RxPad = 11 + (2 * 4); // pad 19
    localparam int unsigned Uart2TxPad = 12 + (2 * 4); // pad 20
    localparam int unsigned Uart3RxPad = 11 + (3 * 4); // pad 23
    localparam int unsigned Uart3TxPad = 12 + (3 * 4); // pad 24

    // Raw `cpu_interrupts_o` bit of the AXI hang detector OR: the bit 286 row
    // of hw/sys/smc/doc/interrupts.adoc.
    localparam int unsigned AxiHangIrqBit = 286;
    // smc_padring.sv: boot_stall is an lsio pad, active-high.
    // Default pullup/'1 would sticky-stall fuse_reset_n and hold the warm
    // reset domain (SCRATCH_COLD_WARM hang). Drive 0 unless +smc_hold_cpu_boot.
    localparam int unsigned BootStallPad = 57;
    bit tb_hold_cpu_boot /*verilator public_flat_rw*/;
    // +smc_hold_ext_boot: keep ext_boot_seq_done_i=0 from t=0 so
    // fuse_reset_n stays low after sense (efuse_interface_controller
    // reset_n = sense && rst_ni && ext_boot_seq_done).
    bit tb_hold_ext_boot /*verilator public_flat_rw*/;
    // ext_interrupts_i[16:2], PLIC sources 3-17; bits 1 and 0 keep their own pins.
    bit [16:2] tb_ext_interrupts_hi_i /*verilator public_flat_rw*/;
    // ext_interrupts_i[255:17], PLIC sources 18-256.
    bit [smc_4core_cpu_pkg::NumExtInterrupts-1:17]
        tb_ext_interrupts_ext_i /*verilator public_flat_rw*/;
    // +smc_uart_cross_3to0: cross-wire UART pairs 0↔3 and 1↔2
    // (TX of each into RX of the peer).
    bit tb_uart_cross_3to0;
    initial begin
        tb_hold_cpu_boot = 1'b0;
        if ($test$plusargs("smc_hold_cpu_boot")) begin
            tb_hold_cpu_boot = 1'b1;
            $display("[tb_top] +smc_hold_cpu_boot: pad57 boot_stall held until TB release");
        end
        tb_hold_ext_boot = 1'b0;
        if ($test$plusargs("smc_hold_ext_boot")) begin
            tb_hold_ext_boot = 1'b1;
            $display("[tb_top] +smc_hold_ext_boot: ext_boot_seq_done held 0 until TB release");
        end
        tb_uart_cross_3to0 = 1'b0;
        if ($test$plusargs("smc_uart_cross_3to0")) begin
            tb_uart_cross_3to0 = 1'b1;
            $display("[tb_top] +smc_uart_cross_3to0: UART0<->3 and UART1<->2 TX/RX short");
        end
    end

    // +smc_sep_security_disable: hold sep_security_disable_i at 1 from t=0 for
    // the whole run; without the plusarg it stays 0.
    initial begin
        tb_sep_security_disable = 1'b0;
        if ($test$plusargs("smc_sep_security_disable")) begin
            tb_sep_security_disable = 1'b1;
            $display("[tb_top] +smc_sep_security_disable: sep_security_disable_i held 1 from t=0");
        end
    end

    // Minimal LSIO open-drain resolver for I2C0. The SMC padring maps I2C0
    // SCL/SDA to the I2C0 GPIO pads. Released lines resolve high; either the DUT
    // or cocotb side may pull a line low.
    //
    // +smc_i2c_shared_bus: OR I2C1/I2C2 open-drain pulls into the same resolved
    // bus and drive those pads with that value. Default off, so I2C0↔VIP
    // tests see an isolated bus.
    logic tb_i2c_shared_bus;
    logic tb_i2c1_scl_dut_low;
    logic tb_i2c1_sda_dut_low;
    logic tb_i2c2_scl_dut_low;
    logic tb_i2c2_sda_dut_low;
    initial begin
        tb_i2c_shared_bus = 1'b0;
        if ($test$plusargs("smc_i2c_shared_bus")) begin
            tb_i2c_shared_bus = 1'b1;
            $display("[tb_top] +smc_i2c_shared_bus: I2C0/I2C1/I2C2 pads share OD bus (SCL/SDA + SMBus alert/suspend)");
        end
    end
    assign tb_i2c0_scl_dut_low = !u_dut.u_smc.u_smc_peripherals.i2c_scl_o[0];
    assign tb_i2c0_sda_dut_low = !u_dut.u_smc.u_smc_peripherals.i2c_sda_o[0];
    assign tb_i2c1_scl_dut_low = !u_dut.u_smc.u_smc_peripherals.i2c_scl_o[1];
    assign tb_i2c1_sda_dut_low = !u_dut.u_smc.u_smc_peripherals.i2c_sda_o[1];
    assign tb_i2c2_scl_dut_low = !u_dut.u_smc.u_smc_peripherals.i2c_scl_o[2];
    assign tb_i2c2_sda_dut_low = !u_dut.u_smc.u_smc_peripherals.i2c_sda_o[2];
    assign tb_i2c0_scl = !(tb_i2c0_scl_dut_low || tb_i2c0_scl_ext_low ||
                           (tb_i2c_shared_bus && (tb_i2c1_scl_dut_low ||
                                                  tb_i2c2_scl_dut_low)));
    assign tb_i2c0_sda = !(tb_i2c0_sda_dut_low || tb_i2c0_sda_ext_low ||
                           (tb_i2c_shared_bus && (tb_i2c1_sda_dut_low ||
                                                  tb_i2c2_sda_dut_low)));
    // Instance 1 resolves on its own pad pair from the padring outputs, i.e.
    // after the I2C_EN pad-function select: core2pad_en_o is active-high and
    // the data is 0 while the pad drives low. +smc_i2c1_pads drives the
    // resolved value onto pads 41/42; without it those pads stay un-driven.
    logic tb_i2c1_pads;
    logic tb_i2c1_scl_pad_low;
    logic tb_i2c1_sda_pad_low;
    initial begin
        tb_i2c1_pads = $test$plusargs("smc_i2c1_pads");
    end
    assign tb_i2c1_scl_pad_low = u_dut.u_smc.core2pad_en_o[I2c1SclPad] &&
                                 !u_dut.u_smc.core2pad_o[I2c1SclPad];
    assign tb_i2c1_sda_pad_low = u_dut.u_smc.core2pad_en_o[I2c1SdaPad] &&
                                 !u_dut.u_smc.core2pad_o[I2c1SdaPad];
    assign tb_i2c1_scl = !(tb_i2c1_scl_pad_low || tb_i2c1_scl_ext_low);
    assign tb_i2c1_sda = !(tb_i2c1_sda_pad_low || tb_i2c1_sda_ext_low);
    // SMBus sideband open-drain resolve. SMBALERT# only: wrap *_no is 0 while that
    // controller asserts the open-drain line. SMBSUS# is taken from the pads, below.
    logic tb_i2c0_smbalert_dut_low;
    logic tb_i2c1_smbalert_dut_low;
    logic tb_i2c2_smbalert_dut_low;
    logic tb_i2c0_smbsus_dut_low;
    logic tb_i2c1_smbsus_dut_low;
    logic tb_i2c2_smbsus_dut_low;
    logic tb_i2c_smbalert;
    logic tb_i2c_smbsus;
    assign tb_i2c0_smbalert_dut_low =
        !u_dut.u_smc.u_smc_peripherals.i2c_smbalert_no[0];
    assign tb_i2c1_smbalert_dut_low =
        !u_dut.u_smc.u_smc_peripherals.i2c_smbalert_no[1];
    assign tb_i2c2_smbalert_dut_low =
        !u_dut.u_smc.u_smc_peripherals.i2c_smbalert_no[2];
    // The DUT pulls a shared SMBSUS# line low only where its own pad drives 0: the
    // padring output enable and data of the instance's SMBSUS# pad (i2c index.adoc,
    // the controller "drives that pad low"), not the I2C core output ahead of it.
    assign tb_i2c0_smbsus_dut_low =
        u_dut.u_smc.core2pad_en_o[I2c0SmbSusPad] && !u_dut.u_smc.core2pad_o[I2c0SmbSusPad];
    assign tb_i2c1_smbsus_dut_low =
        u_dut.u_smc.core2pad_en_o[I2c1SmbSusPad] && !u_dut.u_smc.core2pad_o[I2c1SmbSusPad];
    assign tb_i2c2_smbsus_dut_low =
        u_dut.u_smc.core2pad_en_o[I2c2SmbSusPad] && !u_dut.u_smc.core2pad_o[I2c2SmbSusPad];
    assign tb_i2c_smbalert = !(tb_i2c0_smbalert_dut_low ||
                               (tb_i2c_shared_bus &&
                                (tb_i2c1_smbalert_dut_low ||
                                 tb_i2c2_smbalert_dut_low)));
    assign tb_i2c_smbsus = !(tb_i2c0_smbsus_dut_low ||
                             (tb_i2c_shared_bus &&
                              (tb_i2c1_smbsus_dut_low ||
                               tb_i2c2_smbsus_dut_low)));
    assign tb_i2c0_enable = u_dut.u_smc.u_smc_peripherals.i2c_enable_smc_clk[0];
    assign tb_i2c0_scl_i  = u_dut.u_smc.u_smc_peripherals.i2c_scl_i[0];
    assign tb_i2c0_sda_i  = u_dut.u_smc.u_smc_peripherals.i2c_sda_i[0];
    assign tb_i3c0_scl_dut_low = u_dut.u_smc.u_smc_peripherals.i3c_scl_oe_to_pad[0] &&
                                  !u_dut.u_smc.u_smc_peripherals.i3c_scl_to_pad[0];
    assign tb_i3c0_sda_dut_low = u_dut.u_smc.u_smc_peripherals.i3c_sda_oe_to_pad[0] &&
                                  !u_dut.u_smc.u_smc_peripherals.i3c_sda_to_pad[0];
    assign tb_i3c0_scl = !(tb_i3c0_scl_dut_low || tb_i3c0_scl_ext_low);
    assign tb_i3c0_sda = !(tb_i3c0_sda_dut_low || tb_i3c0_sda_ext_low);
    assign tb_i3c0_scl_drive_high = u_dut.u_smc.u_smc_peripherals.i3c_scl_oe_to_pad[0] &&
                                    u_dut.u_smc.u_smc_peripherals.i3c_scl_to_pad[0];
    assign tb_i3c0_sda_pp_sel = u_dut.u_smc.u_smc_peripherals.i3c_sel_od_pp_to_pad[0];
    assign tb_i3c0_sda_oe     = u_dut.u_smc.u_smc_peripherals.i3c_sda_oe_to_pad[0];
    assign tb_i3c0_sda_out    = u_dut.u_smc.u_smc_peripherals.i3c_sda_to_pad[0];

    assign tb_i3c_scl_dut_low_all = u_dut.u_smc.u_smc_peripherals.i3c_scl_oe_to_pad &
                                    ~u_dut.u_smc.u_smc_peripherals.i3c_scl_to_pad;
    assign tb_i3c_sda_dut_low_all = u_dut.u_smc.u_smc_peripherals.i3c_sda_oe_to_pad &
                                    ~u_dut.u_smc.u_smc_peripherals.i3c_sda_to_pad;

    for (genvar i = 0; i < smc_config_pkg::NumI3c; i++) begin : gen_i3c_csr_count
        logic [31:0] reads_q;
        logic [31:0] writes_q;
        always_ff @(posedge u_dut.u_smc.u_smc_peripherals.u_i3ccore_wrapper.clk_i or
                    negedge u_dut.u_smc.u_smc_peripherals.u_i3ccore_wrapper.rst_ni) begin
            if (!u_dut.u_smc.u_smc_peripherals.u_i3ccore_wrapper.rst_ni) begin
                reads_q  <= '0;
                writes_q <= '0;
            end else begin
                if (u_dut.u_smc.u_smc_peripherals.u_i3ccore_wrapper.gen_i3c_inst[i]
                        .u_i3c_wrapper.rvalid_o &&
                    u_dut.u_smc.u_smc_peripherals.u_i3ccore_wrapper.gen_i3c_inst[i]
                        .u_i3c_wrapper.rready_i) begin
                    reads_q <= reads_q + 32'd1;
                end
                if (u_dut.u_smc.u_smc_peripherals.u_i3ccore_wrapper.gen_i3c_inst[i]
                        .u_i3c_wrapper.bvalid_o &&
                    u_dut.u_smc.u_smc_peripherals.u_i3ccore_wrapper.gen_i3c_inst[i]
                        .u_i3c_wrapper.bready_i) begin
                    writes_q <= writes_q + 32'd1;
                end
            end
        end
        assign tb_i3c_csr_read_count[i*32 +: 32]  = reads_q;
        assign tb_i3c_csr_write_count[i*32 +: 32] = writes_q;
    end

    // ------------------------------------------------------------------
    // Pad injection (KNOWN RISK).
    //
    // pad2core/core2pad are internal smc_wrapper nets routed through one
    // prim_pad_shim.sv per pin (hw/top/smc_ip_integration.sv) onto the
    // physical `gpio_pad_io` inout bus. There is no legal way to XMR-assign
    // `u_dut.u_smc.pad2core_i` (it is already driven by u_smc_ip_integration's
    // pad2core_o), so external stimulus must be injected onto `gpio_pad_io`
    // itself:
    //   - A weak `pullup` per pin gives idle/unconnected pads a defined '1
    //     without ever contending with a real (strength-1) driver.
    //   - `tb_pad_drive_en/val` strongly drive only the specific pins this
    //     TB wants to inject (GPIO overrides, I2C0/I3C0 open-drain lines,
    //     UART0 RX, SPI DQ0 MISO, AVSBus sdata, OCTS secondary inject,
    //     boot-stall hold).
    //   - For I2C0/I3C0, the resolved value (DUT-low XMR probe OR ext-low)
    //     is *always* strongly driven back onto the pad so pad2core reads
    //     the correct bus state for ACK / clock-stretch. This assumes the
    //     digital I2C/I3C core only asserts its own pad OE while driving
    //     logic 0 (never asserts OE to push a logic 1); if that assumption is
    //     ever violated, the DUT's own strong '1 push and this block's strong
    //     '0 pull could momentarily contend (X) around edges.
    //   - All other DUT-owned output pads (UART0 TX, AVS clk/mdata, OCTS
    //     observe, general GPIO outputs) are left un-driven here (Z) and
    //     read back via XMR into u_dut.u_smc.core2pad_o/core2pad_en_o, so
    //     this injection block never contends with the DUT's own output drive
    //     on those pins.
    // ------------------------------------------------------------------
    always_comb begin
        tb_pad_drive_en  = '0;
        tb_pad_drive_val = '1;

        for (int unsigned gpio_idx = 0; gpio_idx < smc_pkg::NumGpioWraps; gpio_idx++) begin
            if (tb_gpio_ext_drive_en[gpio_idx]) begin
                tb_pad_drive_en[gpio_idx]  = 1'b1;
                tb_pad_drive_val[gpio_idx] = tb_gpio_ext_drive_value[gpio_idx];
            end
        end

        // I2C0 / I3C0 open-drain pads: Verilator ignores `pullup`, so always
        // strongly drive the resolved OD value (0 when DUT or VIP pulls low,
        // 1 when both released). Safe because the digital I2C/I3C core only
        // asserts OE while driving logic 0 (never pushes a strong 1).
        tb_pad_drive_en[I2c0SclPad]  = 1'b1;
        tb_pad_drive_val[I2c0SclPad] = tb_i2c0_scl;
        tb_pad_drive_en[I2c0SdaPad]  = 1'b1;
        tb_pad_drive_val[I2c0SdaPad] = tb_i2c0_sda;
        if (!tb_i2c_shared_bus && tb_i2c1_pads) begin
            tb_pad_drive_en[I2c1SclPad]  = 1'b1;
            tb_pad_drive_val[I2c1SclPad] = tb_i2c1_scl;
            tb_pad_drive_en[I2c1SdaPad]  = 1'b1;
            tb_pad_drive_val[I2c1SdaPad] = tb_i2c1_sda;
        end
        if (tb_i2c_shared_bus) begin
            tb_pad_drive_en[I2c1SclPad]  = 1'b1;
            tb_pad_drive_val[I2c1SclPad] = tb_i2c0_scl;
            tb_pad_drive_en[I2c1SdaPad]  = 1'b1;
            tb_pad_drive_val[I2c1SdaPad] = tb_i2c0_sda;
            tb_pad_drive_en[I2c2SclPad]  = 1'b1;
            tb_pad_drive_val[I2c2SclPad] = tb_i2c0_scl;
            tb_pad_drive_en[I2c2SdaPad]  = 1'b1;
            tb_pad_drive_val[I2c2SdaPad] = tb_i2c0_sda;
            // Shared SMBus alert / suspend lines.
            tb_pad_drive_en[I2c0SmbAlertPad]  = 1'b1;
            tb_pad_drive_val[I2c0SmbAlertPad] = tb_i2c_smbalert;
            tb_pad_drive_en[I2c1SmbAlertPad]  = 1'b1;
            tb_pad_drive_val[I2c1SmbAlertPad] = tb_i2c_smbalert;
            tb_pad_drive_en[I2c2SmbAlertPad]  = 1'b1;
            tb_pad_drive_val[I2c2SmbAlertPad] = tb_i2c_smbalert;
            tb_pad_drive_en[I2c0SmbSusPad]  = 1'b1;
            tb_pad_drive_val[I2c0SmbSusPad] = tb_i2c_smbsus;
            tb_pad_drive_en[I2c1SmbSusPad]  = 1'b1;
            tb_pad_drive_val[I2c1SmbSusPad] = tb_i2c_smbsus;
            tb_pad_drive_en[I2c2SmbSusPad]  = 1'b1;
            tb_pad_drive_val[I2c2SmbSusPad] = tb_i2c_smbsus;
        end
        tb_pad_drive_en[I3c0SclPad]  = 1'b1;
        tb_pad_drive_val[I3c0SclPad] = tb_i3c0_scl;
        tb_pad_drive_en[I3c0SdaPad]  = 1'b1;
        tb_pad_drive_val[I3c0SdaPad] = tb_i3c0_sda;

        // UART0 RX: external VIP, or UART3 TX when +smc_uart_cross_3to0.
        tb_pad_drive_en[Uart0RxPad]  = 1'b1;
        tb_pad_drive_val[Uart0RxPad] = tb_uart_cross_3to0
            ? u_dut.u_smc.core2pad_o[Uart3TxPad]
            : tb_uart0_rx_ext_drive;
        if (tb_uart_cross_3to0) begin
            // Pair 0↔3
            tb_pad_drive_en[Uart3RxPad]  = 1'b1;
            tb_pad_drive_val[Uart3RxPad] = u_dut.u_smc.core2pad_o[Uart0TxPad];
            // Pair 1↔2
            tb_pad_drive_en[Uart2RxPad]  = 1'b1;
            tb_pad_drive_val[Uart2RxPad] = u_dut.u_smc.core2pad_o[Uart1TxPad];
            tb_pad_drive_en[Uart1RxPad]  = 1'b1;
            tb_pad_drive_val[Uart1RxPad] = u_dut.u_smc.core2pad_o[Uart2TxPad];
        end

        // Boot stall: released by default; held when +smc_hold_cpu_boot is set
        // unless a test explicitly drives BootStallPad via GPIO override.
        if (!tb_gpio_ext_drive_en[BootStallPad]) begin
            tb_pad_drive_en[BootStallPad]  = 1'b1;
            tb_pad_drive_val[BootStallPad] = tb_hold_cpu_boot;
        end

        // SPI DQ0 MISO from flash BFM when SPI mux is enabled (pads 0-7).
        if (tb_spi_enable) begin
            tb_pad_drive_en[0]  = 1'b1;
            tb_pad_drive_val[0] = tb_spi_miso_ext;
        end

        // AVSBus sdata (pad 51): external slave ACK BFM into DUT.
        tb_pad_drive_en[51]  = 1'b1;
        tb_pad_drive_val[51] = tb_avs_sdata_ext;

        // OCTS dual-chiplet secondary inject (pads 55/56). Harmless when
        // primary (padring disables pad2core on these pads).
        tb_pad_drive_en[55]  = 1'b1;
        tb_pad_drive_val[55] = tb_octs_sync_load_ext;
        tb_pad_drive_en[56]  = 1'b1;
        tb_pad_drive_val[56] = tb_octs_cnt_credit_ext;
    end

    for (genvar gpio_idx = 0; gpio_idx < smc_pkg::NumGpioWraps; gpio_idx++) begin : gen_gpio_pad_drive
        // Weak pull-up default (never contends with any real driver) plus a
        // strong TB-owned drive only where tb_pad_drive_en requests one.
        pullup u_pad_pullup (gpio_pad_io[gpio_idx]);
        assign gpio_pad_io[gpio_idx] = tb_pad_drive_en[gpio_idx] ? tb_pad_drive_val[gpio_idx] : 1'bz;
    end

    // UART0 TX: the DUT drives one line out to the external world.
    assign tb_uart0_tx_from_dut = u_dut.u_smc.core2pad_o[Uart0TxPad];
    assign tb_uart0_tx_ready = u_dut.u_smc.u_smc_peripherals.u_uart_wrap
        .gen_uart_log_engine_wraps[0].u_uart_log_engine_wrap.uart_txrdy_o;
    // A fetched byte waits at the head of the engine's read-data FIFO while the
    // UART cannot accept it: the write FSM stays in its request state on these
    // cycles (log_engine.sv advances only on rdata valid AND uart_tx_ready).
    assign tb_uart0_log_write_stalled = u_dut.u_smc.u_smc_peripherals.u_uart_wrap
        .gen_uart_log_engine_wraps[0].u_uart_log_engine_wrap.gen_log_engine.u_log_engine.rdata_fifo_rd_valid
        & ~tb_uart0_tx_ready;
    // I2C0 SMBALERT#: OE-aware resolve (active-low when DUT drives).
    // core2pad_en_o is active-high (~lsio_core2pad_en_ni); data is 0 when OE.
    // Under +smc_i2c_shared_bus the pad is TB-driven with the shared OD net.
    assign tb_i2c0_smbalert = tb_i2c_shared_bus
                              ? tb_i2c_smbalert
                              : (u_dut.u_smc.core2pad_en_o[I2c0SmbAlertPad]
                                 ? u_dut.u_smc.core2pad_o[I2c0SmbAlertPad]
                                 : 1'b1);
    // AVSBus pads 49/50 (clk/mdata) and OCTS pads 55/56 (sync/credit) observe.
    assign tb_avs_clk_from_dut = u_dut.u_smc.core2pad_o[49];
    assign tb_avs_mdata_from_dut = u_dut.u_smc.core2pad_o[50];
    assign tb_octs_sync_load_from_dut = u_dut.u_smc.core2pad_o[55];
    assign tb_octs_cnt_credit_from_dut = u_dut.u_smc.core2pad_o[56];

    assign sep_axi_in_req.aw.id     = s_axi_awid;
    assign sep_axi_in_req.aw.addr   = s_axi_awaddr;
    assign sep_axi_in_req.aw.len    = s_axi_awlen;
    assign sep_axi_in_req.aw.size   = s_axi_awsize;
    assign sep_axi_in_req.aw.burst  = s_axi_awburst;
    assign sep_axi_in_req.aw.lock   = s_axi_awlock;
    assign sep_axi_in_req.aw.cache  = s_axi_awcache;
    assign sep_axi_in_req.aw.prot   = s_axi_awprot;
    assign sep_axi_in_req.aw.qos    = s_axi_awqos;
    assign sep_axi_in_req.aw.region = s_axi_awregion;
    assign sep_axi_in_req.aw.user   = s_axi_awuser;
    // Pack ATOP=0 on all AXI ingresses; the outbound filter's err_slv is
    // built with `.ATOPs(1'b0)` and its `assume` on `atop == '0 fires a
    // fatal on Xcelium when the field is left X-propagating.
    assign sep_axi_in_req.aw.atop   = '0;
    assign sep_axi_in_req.aw_valid  = s_axi_awvalid;
    assign s_axi_awready            = sep_axi_in_resp.aw_ready;

    assign sep_axi_in_req.w.data    = s_axi_wdata;
    assign sep_axi_in_req.w.strb    = s_axi_wstrb;
    assign sep_axi_in_req.w.last    = s_axi_wlast;
    assign sep_axi_in_req.w.user    = s_axi_wuser;
    assign sep_axi_in_req.w_valid   = s_axi_wvalid;
    assign s_axi_wready             = sep_axi_in_resp.w_ready;

    assign s_axi_bid                = sep_axi_in_resp.b.id;
    assign s_axi_bresp              = sep_axi_in_resp.b.resp;
    assign s_axi_buser              = sep_axi_in_resp.b.user;
    assign s_axi_bvalid             = sep_axi_in_resp.b_valid & ~tb_sep_axi_b_hold;
    assign sep_axi_in_req.b_ready   = s_axi_bready & ~tb_sep_axi_b_hold;

    assign sep_axi_in_req.ar.id     = s_axi_arid;
    assign sep_axi_in_req.ar.addr   = s_axi_araddr;
    assign sep_axi_in_req.ar.len    = s_axi_arlen;
    assign sep_axi_in_req.ar.size   = s_axi_arsize;
    assign sep_axi_in_req.ar.burst  = s_axi_arburst;
    assign sep_axi_in_req.ar.lock   = s_axi_arlock;
    assign sep_axi_in_req.ar.cache  = s_axi_arcache;
    assign sep_axi_in_req.ar.prot   = s_axi_arprot;
    assign sep_axi_in_req.ar.qos    = s_axi_arqos;
    assign sep_axi_in_req.ar.region = s_axi_arregion;
    assign sep_axi_in_req.ar.user   = s_axi_aruser;
    assign sep_axi_in_req.ar_valid  = s_axi_arvalid;
    assign s_axi_arready            = sep_axi_in_resp.ar_ready;

    assign s_axi_rid                = sep_axi_in_resp.r.id;
    assign s_axi_rdata              = sep_axi_in_resp.r.data;
    assign s_axi_rresp              = sep_axi_in_resp.r.resp;
    assign s_axi_rlast              = sep_axi_in_resp.r.last;
    assign s_axi_ruser              = sep_axi_in_resp.r.user;
    assign tb_sep_axi_r_raw_valid   = sep_axi_in_resp.r_valid;
    assign s_axi_rvalid = sep_axi_in_resp.r_valid &
                          ~(tb_sep_axi_r_hold | tb_sep_axi_r_drop);
    assign sep_axi_in_req.r_ready = tb_sep_axi_r_drop |
                                    (s_axi_rready & ~tb_sep_axi_r_hold);

    assign sys_axi_in_req.aw.id     = sys_axi_awid;
    assign sys_axi_in_req.aw.addr   = sys_axi_awaddr;
    assign sys_axi_in_req.aw.len    = sys_axi_awlen;
    assign sys_axi_in_req.aw.size   = sys_axi_awsize;
    assign sys_axi_in_req.aw.burst  = sys_axi_awburst;
    assign sys_axi_in_req.aw.lock   = sys_axi_awlock;
    assign sys_axi_in_req.aw.cache  = sys_axi_awcache;
    assign sys_axi_in_req.aw.prot   = sys_axi_awprot;
    assign sys_axi_in_req.aw.qos    = sys_axi_awqos;
    assign sys_axi_in_req.aw.region = sys_axi_awregion;
    assign sys_axi_in_req.aw.user   = sys_axi_awuser;
    assign sys_axi_in_req.aw.atop   = '0;
    assign sys_axi_in_req.aw_valid  = sys_axi_awvalid;
    assign sys_axi_awready          = sys_axi_in_resp.aw_ready;

    assign sys_axi_in_req.w.data    = sys_axi_wdata;
    assign sys_axi_in_req.w.strb    = sys_axi_wstrb;
    assign sys_axi_in_req.w.last    = sys_axi_wlast;
    assign sys_axi_in_req.w.user    = sys_axi_wuser;
    assign sys_axi_in_req.w_valid   = sys_axi_wvalid;
    assign sys_axi_wready           = sys_axi_in_resp.w_ready;

    assign sys_axi_bid              = sys_axi_in_resp.b.id;
    assign sys_axi_bresp            = sys_axi_in_resp.b.resp;
    assign sys_axi_buser            = sys_axi_in_resp.b.user;
    assign sys_axi_bvalid           = sys_axi_in_resp.b_valid;
    assign sys_axi_in_req.b_ready   = sys_axi_bready;

    assign sys_axi_in_req.ar.id     = sys_axi_arid;
    assign sys_axi_in_req.ar.addr   = sys_axi_araddr;
    assign sys_axi_in_req.ar.len    = sys_axi_arlen;
    assign sys_axi_in_req.ar.size   = sys_axi_arsize;
    assign sys_axi_in_req.ar.burst  = sys_axi_arburst;
    assign sys_axi_in_req.ar.lock   = sys_axi_arlock;
    assign sys_axi_in_req.ar.cache  = sys_axi_arcache;
    assign sys_axi_in_req.ar.prot   = sys_axi_arprot;
    assign sys_axi_in_req.ar.qos    = sys_axi_arqos;
    assign sys_axi_in_req.ar.region = sys_axi_arregion;
    assign sys_axi_in_req.ar.user   = sys_axi_aruser;
    assign sys_axi_in_req.ar_valid  = sys_axi_arvalid;
    assign sys_axi_arready          = sys_axi_in_resp.ar_ready;

    assign sys_axi_rid              = sys_axi_in_resp.r.id;
    assign sys_axi_rdata            = sys_axi_in_resp.r.data;
    assign sys_axi_rresp            = sys_axi_in_resp.r.resp;
    assign sys_axi_rlast            = sys_axi_in_resp.r.last;
    assign sys_axi_ruser            = sys_axi_in_resp.r.user;
    assign tb_sys_axi_r_raw_valid   = sys_axi_in_resp.r_valid;
    assign sys_axi_rvalid = sys_axi_in_resp.r_valid &
                            ~(tb_sys_axi_r_hold | tb_sys_axi_r_drop);
    assign sys_axi_in_req.r_ready = tb_sys_axi_r_drop |
                                    (sys_axi_rready & ~tb_sys_axi_r_hold);

    assign jtag_axi_in_req.aw.id     = jtag_axi_awid;
    assign jtag_axi_in_req.aw.addr   = jtag_axi_awaddr;
    assign jtag_axi_in_req.aw.len    = jtag_axi_awlen;
    assign jtag_axi_in_req.aw.size   = jtag_axi_awsize;
    assign jtag_axi_in_req.aw.burst  = jtag_axi_awburst;
    assign jtag_axi_in_req.aw.lock   = jtag_axi_awlock;
    assign jtag_axi_in_req.aw.cache  = jtag_axi_awcache;
    assign jtag_axi_in_req.aw.prot   = jtag_axi_awprot;
    assign jtag_axi_in_req.aw.qos    = jtag_axi_awqos;
    assign jtag_axi_in_req.aw.region = jtag_axi_awregion;
    assign jtag_axi_in_req.aw.user   = jtag_axi_awuser;
    assign jtag_axi_in_req.aw.atop   = '0;
    assign jtag_axi_in_req.aw_valid  = jtag_axi_awvalid;
    assign jtag_axi_awready          = jtag_axi_in_resp.aw_ready;

    assign jtag_axi_in_req.w.data    = jtag_axi_wdata;
    assign jtag_axi_in_req.w.strb    = jtag_axi_wstrb;
    assign jtag_axi_in_req.w.last    = jtag_axi_wlast;
    assign jtag_axi_in_req.w.user    = jtag_axi_wuser;
    assign jtag_axi_in_req.w_valid   = jtag_axi_wvalid;
    assign jtag_axi_wready           = jtag_axi_in_resp.w_ready;

    assign jtag_axi_bid              = jtag_axi_in_resp.b.id;
    assign jtag_axi_bresp            = jtag_axi_in_resp.b.resp;
    assign jtag_axi_buser            = jtag_axi_in_resp.b.user;
    assign jtag_axi_bvalid           = jtag_axi_in_resp.b_valid;
    assign jtag_axi_in_req.b_ready   = jtag_axi_bready;

    assign jtag_axi_in_req.ar.id     = jtag_axi_arid;
    assign jtag_axi_in_req.ar.addr   = jtag_axi_araddr;
    assign jtag_axi_in_req.ar.len    = jtag_axi_arlen;
    assign jtag_axi_in_req.ar.size   = jtag_axi_arsize;
    assign jtag_axi_in_req.ar.burst  = jtag_axi_arburst;
    assign jtag_axi_in_req.ar.lock   = jtag_axi_arlock;
    assign jtag_axi_in_req.ar.cache  = jtag_axi_arcache;
    assign jtag_axi_in_req.ar.prot   = jtag_axi_arprot;
    assign jtag_axi_in_req.ar.qos    = jtag_axi_arqos;
    assign jtag_axi_in_req.ar.region = jtag_axi_arregion;
    assign jtag_axi_in_req.ar.user   = jtag_axi_aruser;
    assign jtag_axi_in_req.ar_valid  = jtag_axi_arvalid;
    assign jtag_axi_arready          = jtag_axi_in_resp.ar_ready;

    assign jtag_axi_rid              = jtag_axi_in_resp.r.id;
    assign jtag_axi_rdata            = jtag_axi_in_resp.r.data;
    assign jtag_axi_rresp            = jtag_axi_in_resp.r.resp;
    assign jtag_axi_rlast            = jtag_axi_in_resp.r.last;
    assign jtag_axi_ruser            = jtag_axi_in_resp.r.user;
    assign jtag_axi_rvalid           = jtag_axi_in_resp.r_valid;
    assign jtag_axi_in_req.r_ready   = jtag_axi_rready;

    // ------------------------------------------------------------------
    // SYS_OUT AXI4 egress: the shared slave agent answers on u_output_axi_if
    // in both realizations (cocotb binds the instance, SV-UVM takes the vif
    // from uvm_config_db); the bridge places the wrapper's struct port on it.
    // Preload and fault programming go through the agent's slave sequence.
    // The TB-owned R/B hold sits between the struct and the bridge.
    //
    // The responder follows the SMC primary reset: a cool reset drops the
    // outstanding SYS_OUT responses instead of returning them into the reset
    // CPU cluster, whose AXI4 user-yanker asserts on a response with no
    // queued request.
    // ------------------------------------------------------------------
    smc_sys_out_56_64_8_12_axi_req_t  output_mem_req_n;
    smc_sys_out_56_64_8_12_axi_resp_t output_mem_resp;
    smc_sys_out_56_64_8_12_axi_resp_t output_axi_resp_n;

    always_comb begin
        output_mem_req_n         = output_axi_req;
        output_mem_req_n.r_ready = output_axi_req.r_ready & ~tb_output_axi_resp_hold;
        output_mem_req_n.b_ready = output_axi_req.b_ready & ~tb_output_axi_resp_hold;
    end
    always_comb begin
        output_axi_resp_n         = output_mem_resp;
        output_axi_resp_n.r_valid = output_mem_resp.r_valid & ~tb_output_axi_resp_hold;
        output_axi_resp_n.b_valid = output_mem_resp.b_valid & ~tb_output_axi_resp_hold;
    end
    assign output_axi_resp = output_axi_resp_n;

    ocah_axi_if u_output_axi_if (
        .aclk    (clk_smc),
        .aresetn (rst_primary_smc_clk_no)
    );

    ocah_axi_struct_bridge #(
        .axi_req_t  (smc_sys_out_56_64_8_12_axi_req_t),
        .axi_resp_t (smc_sys_out_56_64_8_12_axi_resp_t)
    ) u_output_bridge (
        .axi_req_i  (output_mem_req_n),
        .axi_resp_o (output_mem_resp),
        .axi_if     (u_output_axi_if)
    );

    // Observability: SEP KM-style beat counts on lifted SYS_OUT wires.
    logic [55:0] output_aw_addr_q;
    logic [63:0] output_w_data_q;
    logic [55:0] output_ar_addr_q;

    always_ff @(posedge clk_smc or negedge rst_cold_n_int) begin
        if (!rst_cold_n_int) begin
            output_aw_addr_q          <= '0;
            output_w_data_q           <= '0;
            output_ar_addr_q          <= '0;
            tb_output_axi_write_count <= '0;
            tb_output_axi_read_count  <= '0;
            tb_output_axi_last_addr   <= '0;
            tb_output_axi_last_wdata  <= '0;
        end else begin
            if (output_axi_req.aw_valid && output_axi_resp.aw_ready) begin
                output_aw_addr_q <= output_axi_req.aw.addr;
            end
            if (output_axi_req.w_valid && output_axi_resp.w_ready) begin
                output_w_data_q <= output_axi_req.w.data;
            end
            if (output_axi_req.ar_valid && output_axi_resp.ar_ready) begin
                output_ar_addr_q <= output_axi_req.ar.addr;
            end
            if (output_axi_resp.b_valid && output_axi_req.b_ready) begin
                tb_output_axi_write_count <= tb_output_axi_write_count + 32'd1;
                tb_output_axi_last_addr   <= output_aw_addr_q;
                tb_output_axi_last_wdata  <= output_w_data_q;
            end
            if (output_axi_resp.r_valid && output_axi_req.r_ready &&
                    output_axi_resp.r.last) begin
                tb_output_axi_read_count <= tb_output_axi_read_count + 32'd1;
                tb_output_axi_last_addr  <= output_ar_addr_q;
            end
        end
    end

    // U6-2: lift SYS_OUT AXI for SmcOutputAxiMonitor (SEP-style observe ports).
    assign tb_output_axi_bvalid  = output_axi_resp.b_valid;
    assign tb_output_axi_bready  = output_axi_req.b_ready;
    assign tb_output_axi_bresp   = output_axi_resp.b.resp;
    assign tb_output_axi_rvalid  = output_axi_resp.r_valid;
    assign tb_output_axi_rready  = output_axi_req.r_ready;
    assign tb_output_axi_rresp   = output_axi_resp.r.resp;
    assign tb_output_axi_awaddr  = output_axi_req.aw.addr;
    assign tb_output_axi_awvalid = output_axi_req.aw_valid;
    assign tb_output_axi_awready = output_axi_resp.aw_ready;
    assign tb_output_axi_araddr  = output_axi_req.ar.addr;
    assign tb_output_axi_arvalid = output_axi_req.ar_valid;
    assign tb_output_axi_arready = output_axi_resp.ar_ready;
    assign tb_output_axi_wdata   = output_axi_req.w.data;
    assign tb_output_axi_wvalid  = output_axi_req.w_valid;
    assign tb_output_axi_wready  = output_axi_resp.w_ready;

    // Product lc_state_i = {diff_n, diff_p}. Default idle is packed by
    // smc_base_test as complementary TEST_DEV ({~0, 0}).
    logic [2*smc_pkg::LcStateWidth-1:0] lc_state_drv;
    assign lc_state_drv = tb_lc_state;

    // P2-15 JTAG-side eFuse AXI-Lite master pack/unpack.
    smc_axil_32_32_req_t  ej_axi_req;
    smc_axil_32_32_resp_t ej_axi_resp;
    assign ej_axi_req.aw.addr  = ej_axi_awaddr;
    assign ej_axi_req.aw.prot  = ej_axi_awprot;
    assign ej_axi_req.aw_valid = ej_axi_awvalid;
    assign ej_axi_awready      = ej_axi_resp.aw_ready;
    assign ej_axi_req.w.data   = ej_axi_wdata;
    assign ej_axi_req.w.strb   = ej_axi_wstrb;
    assign ej_axi_req.w_valid  = ej_axi_wvalid;
    assign ej_axi_wready       = ej_axi_resp.w_ready;
    assign ej_axi_bresp        = ej_axi_resp.b.resp;
    assign ej_axi_bvalid       = ej_axi_resp.b_valid;
    assign ej_axi_req.b_ready  = ej_axi_bready;
    assign ej_axi_req.ar.addr  = ej_axi_araddr;
    assign ej_axi_req.ar.prot  = ej_axi_arprot;
    assign ej_axi_req.ar_valid = ej_axi_arvalid;
    assign ej_axi_arready      = ej_axi_resp.ar_ready;
    assign ej_axi_rdata        = ej_axi_resp.r.data;
    assign ej_axi_rresp        = ej_axi_resp.r.resp;
    assign ej_axi_rvalid       = ej_axi_resp.r_valid;
    assign ej_axi_req.r_ready  = ej_axi_rready;

    // ------------------------------------------------------------------
    // CPU ROM/scratch/L1$ macros live inside smc_ip_integration (so both this
    // DUT and smu_wrapper get them from one place). The TB adds no memory of
    // its own; the DV collateral -- counters, FW mailbox, the inject hook and
    // the scratch image backdoor -- binds into that module.
    // ------------------------------------------------------------------
    logic        cpu_scratch0_inject_fire;
    logic [31:0] ecc_inject_fire_count_q;

    // Port expressions here are elaborated in smc_ip_integration's scope, so
    // they name that module's own memory interfaces.
    bind smc_ip_integration smc_cpu_mem_dv u_smc_cpu_mem_dv (
        .clk_i                (clk_sys_o),
        .rst_ni               (rst_primary_smc_clk_ni),
        .rom_req_i            (rom_intf_req),
        .scratch_ram_req_i    (scratch_ram_intf_req),
        .l1_dcache_data_req_i (l1_dcache_data_intf_req),
        .ecc_inject_sbe_i     (smc_uvm_top.tb_cpu_ecc_inject_sbe),
        .ecc_inject_dbe_i     (smc_uvm_top.tb_cpu_ecc_inject_dbe),
        .ecc_poke_en_i        (smc_uvm_top.tb_cpu_ecc_poke_en),
        .ecc_poke_entry_i     (smc_uvm_top.tb_cpu_ecc_poke_entry),
        .ecc_poke_mask_i      (smc_uvm_top.tb_cpu_ecc_poke_mask),
        .ecc_poke_target_i    (smc_uvm_top.tb_cpu_ecc_poke_target),
        .ecc_poke_bank_i      (smc_uvm_top.tb_cpu_ecc_poke_bank),
        .ecc_poke_bit_i       (smc_uvm_top.tb_cpu_ecc_poke_bit)
    );

    // Cluster DED from the CPU (smc_4core_cpu.sv flops
    // |{io_errors_uncorrectable_valid, uncorrectable_2} into it). Sticky, so a
    // polling test cannot miss it.
    logic cpu_cluster_ded;
    logic cpu_cluster_ded_seen_q;
    always_ff @(posedge clk_smc or negedge rst_cold_n_int) begin
        if (!rst_cold_n_int) begin
            cpu_cluster_ded_seen_q <= 1'b0;
        end else if (cpu_cluster_ded) begin
            cpu_cluster_ded_seen_q <= 1'b1;
        end
    end
    assign tb_cluster_ded      = cpu_cluster_ded;
    assign tb_cluster_ded_seen = cpu_cluster_ded_seen_q;

    // Bound-instance observability -> the cocotb pins.
    `define CPU_MEM_DV u_dut.u_smc_ip_integration.u_smc_cpu_mem_dv
    assign tb_cpu_rom_read_count      = `CPU_MEM_DV.rom_read_count_q;
    assign tb_cpu_scratch_read_count  = `CPU_MEM_DV.scratch_ram_read_count_q;
    assign tb_cpu_scratch_bank_read_count = `CPU_MEM_DV.scratch_ram_bank_read_count_q;
    assign tb_cpu_scratch_write_count = `CPU_MEM_DV.scratch_ram_write_count_q;

    // Narrow-store lane counts: one per register block, taken at the block's internal write
    // request (after its AXI4-Lite port). A request counts when its bit enables cover exactly one
    // 32-bit half and the write data on the other half is all ones. A stalled request counts
    // once, in the cycle the block accepts it.
`define SMC_NARROW_ONES_COUNT(NAME, REG)                                                   \
    logic [31:0] NAME``_q;                                                                 \
    always_ff @(posedge REG.clk or negedge REG.arst_n) begin                               \
        if (!REG.arst_n) begin                                                             \
            NAME``_q <= '0;                                                                \
        end else if (REG.cpuif_req && REG.cpuif_req_is_wr && !REG.cpuif_req_stall_wr &&    \
                     ((REG.cpuif_wr_biten == 64'hFFFF_FFFF_0000_0000 &&                    \
                       REG.cpuif_wr_data[31:0] == 32'hFFFF_FFFF) ||                        \
                      (REG.cpuif_wr_biten == 64'h0000_0000_FFFF_FFFF &&                    \
                       REG.cpuif_wr_data[63:32] == 32'hFFFF_FFFF))) begin                  \
            NAME``_q <= NAME``_q + 32'd1;                                                  \
        end                                                                                \
    end                                                                                    \
    assign NAME = NAME``_q;
    `SMC_NARROW_ONES_COUNT(tb_narrow_ones_cpu_ctrl_count,
                           u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.u_cpu_ctrl_reg)
    `SMC_NARROW_ONES_COUNT(
        tb_narrow_ones_base_config_count,
        u_dut.u_smc.u_smc_base.u_internal_regs.u_smc_base_config_wrap.u_smc_base_config_reg)
    `SMC_NARROW_ONES_COUNT(
        tb_narrow_ones_dfx_ctrl_count,
        u_dut.u_smc.u_smc_base.u_internal_regs.u_smc_dfx_ctrl_status_wrap.u_dfx_ctrl_status_reg)
`undef SMC_NARROW_ONES_COUNT
    assign tb_cpu_dcache_write_count  = `CPU_MEM_DV.dcache_data_write_count_q;
    assign tb_cpu_fw_mailbox          = `CPU_MEM_DV.fw_mailbox_q;
    assign tb_cpu_fw_mailbox_valid    = `CPU_MEM_DV.fw_mailbox_valid_q;
    assign cpu_scratch0_inject_fire   = `CPU_MEM_DV.scratch0_inject_fire_q;
    assign tb_cpu_ecc_poke_codeword_bits = `CPU_MEM_DV.ecc_poke_codeword_bits;
    `undef CPU_MEM_DV

    // Scratch macro peek. The bank selector is a mux over constant generate
    // indices, because a hierarchical reference into a generate block needs a
    // constant index.
    logic [$clog2(chipyard_4core_mem_pkg::NumSramBanks)-1:0]       cpu_scratch_peek_bank;
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamAddrWidth-1:0] cpu_scratch_peek_entry;
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamDataWidth-1:0]
        cpu_scratch_peek_bank_data [chipyard_4core_mem_pkg::NumSramBanks];
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamDataWidth-1:0] cpu_scratch_peek_word;

    always_comb begin
        cpu_scratch_peek_bank  = smc_scratch_map_pkg::smc_scratch_bank(
                                     32'(tb_cpu_scratch_peek_offset));
        cpu_scratch_peek_entry = smc_scratch_map_pkg::smc_scratch_entry(
                                     32'(tb_cpu_scratch_peek_offset));
    end

    for (genvar b = 0; b < chipyard_4core_mem_pkg::NumSramBanks; b++) begin : gen_cpu_scratch_peek
        assign cpu_scratch_peek_bank_data[b] =
            u_dut.u_smc_ip_integration.u_mems.gen_scratch_rams[b].u_mem.u_mem
                .mem[cpu_scratch_peek_entry];
    end

    assign cpu_scratch_peek_word    = cpu_scratch_peek_bank_data[cpu_scratch_peek_bank];
    assign tb_cpu_scratch_peek_data = cpu_scratch_peek_word[63:0];

    // Probe pin on the cocotb init surface; do not OR into the score.
    logic unused_ecc_probe;
    assign unused_ecc_probe = tb_cpu_ecc_inject_probe;

    always_ff @(posedge clk_smc or negedge rst_cold_n_int) begin
        if (!rst_cold_n_int) begin
            ecc_inject_fire_count_q <= '0;
        end else if (cpu_scratch0_inject_fire) begin
            ecc_inject_fire_count_q <= ecc_inject_fire_count_q + 32'd1;
        end
    end
    assign tb_cpu_ecc_inject_fire_count = ecc_inject_fire_count_q;
    assign tb_cpu_scratch0_inject_fire = cpu_scratch0_inject_fire;

    // Watchdog timeout pins at the smc_wrapper boundary. The second timeout
    // warm-resets the cluster, which clears the WDT and drops both live pins
    // again, so each one is also latched sticky until cold reset.
    logic cpu_wdt_first_timeout;
    logic cpu_wdt_second_timeout;
    logic cpu_wdt_first_timeout_seen_q;
    logic cpu_wdt_second_timeout_seen_q;
    always_ff @(posedge clk_smc or negedge rst_cold_n_int) begin
        if (!rst_cold_n_int) begin
            cpu_wdt_first_timeout_seen_q  <= 1'b0;
            cpu_wdt_second_timeout_seen_q <= 1'b0;
        end else begin
            if (cpu_wdt_first_timeout)  cpu_wdt_first_timeout_seen_q  <= 1'b1;
            if (cpu_wdt_second_timeout) cpu_wdt_second_timeout_seen_q <= 1'b1;
        end
    end
    assign tb_wdt_first_timeout       = cpu_wdt_first_timeout;
    assign tb_wdt_first_timeout_seen  = cpu_wdt_first_timeout_seen_q;
    assign tb_wdt_second_timeout      = cpu_wdt_second_timeout;
    assign tb_wdt_second_timeout_seen = cpu_wdt_second_timeout_seen_q;

    assign cpu_cluster_ded        = smc_ras.cluster_ded;
    assign cpu_wdt_first_timeout  = smc_ras.wdt_first_timeout;
    assign cpu_wdt_second_timeout = smc_ras.wdt_second_timeout;
    assign lc_sigint_err          = smc_ras.lc_sigint_err;

    // ------------------------------------------------------------------
    // DTP CSR boundary (smc_wrapper only): NO TB err_slv (policy: no
    // placeholder); resp is idle. smu.sv connects SMC axil_dtp_csr to DTP.
    // ------------------------------------------------------------------
    assign axil_dtp_csr_resp = '0;

    // +smc_hold_ext_boot keeps the boot-sequence gate closed until released.
    assign ext_boot_seq_done = ~tb_hold_ext_boot;

    smc_reset_unit_pkg::reset_ctrl_t ss_reset_ctrl [31:0];

    // ------------------------------------------------------------------
    // DUT: smc_wrapper (smc + smc_ip_integration).
    //
    // Ports absorbed by smc_ip_integration and NOT present on this boundary:
    // smc_external_*, efuse_bank_ctrl_*, efuse_shim_command_*, pad2core_i, core2pad_o,
    // pad2core_en_o, core2pad_en_o (internal smc_wrapper nets → gpio_pad_io).
    // CPU ROM/scratch/L1$ macros and the trace sink RAMs are inside
    // smc_ip_integration.
    // ------------------------------------------------------------------
    smc_wrapper #(
        .ROM_INIT_FILE (RomInitFile)
    ) u_dut (
        .powergood_i                (powergood_int),
        .powergood_stable_o,
        .rst_cold_ni                (rst_cold_n_int),
        .rst_cold_stable_ref_clk_no,
        .rst_primary_ref_clk_no,
        .rst_primary_smc_clk_no,
        .rst_wdt_smc_clk_no,
        .rst_primary_periph_clk_no  (rst_primary_periph_clk_n),
        .sys_axi_in_req_i           (sys_axi_in_req),
        .sys_axi_in_resp_o          (sys_axi_in_resp),
        .jtag_axi_in_req_i          (jtag_axi_in_req),
        .jtag_axi_in_resp_o         (jtag_axi_in_resp),
        // P2-15 lifecycle-gated eFuse JTAG access-control path.
        .axil_smc_otp_jtag_req_i    (ej_axi_req),
        .axil_smc_otp_jtag_resp_o   (ej_axi_resp),
        .sep_axi_in_req_i           (sep_axi_in_req),
        .sep_axi_in_resp_o          (sep_axi_in_resp),
        .output_axi_req_o           (output_axi_req),
        .output_axi_resp_i          (output_axi_resp),
        .axil_dtp_csr_req_o         (axil_dtp_csr_req),
        .axil_dtp_csr_resp_i        (axil_dtp_csr_resp),
        .shadow_regs_o              (shadow_regs),
        .lsio_interface_select_o    (tb_lsio_interface_select),
        .gpio_pad_io                (gpio_pad_io),
        .rst_cool_n_from_pin_i      (rst_cool_n_int),
        // SPI octal-flash pads (U2-1). Cocotb drives tb_spi_*; idle default is
        // inactive CS/enable (tests that do not touch SPI leave them at 0).
        .spi_enable_i               (tb_spi_enable),
        .spi_clk_i                  (tb_spi_clk),
        .spi_txd_i                  (tb_spi_txd),
        .spi_cs_n_i                 (tb_spi_cs_n),
        .spi_cs_oe_n_i              (tb_spi_cs_oe_n),
        .spi_cs_ie_n_i              (tb_spi_cs_ie_n),
        .spi_clk_ie_n_i             (tb_spi_clk_ie_n),
        .spi_clk_oe_n_i             (tb_spi_clk_oe_n),
        .spi_dqs_ie_n_i             (tb_spi_dqs_ie_n),
        .spi_dqs_oe_n_i             (tb_spi_dqs_oe_n),
        .spi_dq_ie_n_i              (tb_spi_dq_ie_n),
        .spi_dq_oe_n_i              (tb_spi_dq_oe_n),
        .spi_rxd_o                  (tb_spi_rxd),
        .spi_rxds_o                 (tb_spi_rxds),
        .spi_mem_rebar_oepad_i      (1'b0),
        .spi_mem_rebar_opad_i       (1'b0),
        .spi_mem_rebar_iepad_i      (1'b0),
        .spi_mem_rebar_ipad_o       (tb_spi_mem_rebar_ipad),
        // Telemetry ATB: clock/reset async write domain; receiver 0 driven by
        // tb_telemetry0_* (U4-6); receivers 1/2 remain quiet.
        .clk_telemetry_i            (clk_smc),
        .rst_telemetry_ni           (rst_telemetry_n_tb),
        .telemetry_atdata_i         (tb_telemetry_atdata),
        .telemetry_atid_i           (tb_telemetry_atid),
        .telemetry_atready_o       (tb_telemetry_atready),
        .telemetry_atvalid_i        (tb_telemetry_atvalid),
        .telemetry_afvalid_o        (tb_telemetry_afvalid),
        .telemetry_afready_i        (tb_telemetry_afready),
        .smc_ras_o                  (smc_ras),
        .smc_global_base_o          (),
        .smc_region_size_o          (smc_region_size),
        .smc_ext_interrupts_i       ({tb_ext_interrupts_ext_i, tb_ext_interrupts_hi_i,
                                       tb_temp_interrupt_i, tb_ext_interrupt_0_i}),
        .sep_mailbox_interrupts_i   (tb_sep_mailbox_interrupts),
        .sep_wdt_reset_n_i          (tb_sep_wdt_reset_n),
        .smc_fuse_sense_done_o,
        .smc_fuse_reset_n_delayed_o (tb_fuse_reset_n),
        .skip_mem_repair_o          (tb_skip_mem_repair_o),
        .ext_boot_seq_done_i        (ext_boot_seq_done),
        // 0 unless +smc_sep_security_disable (eFuse sense bypass: sense FSM never
        // routed to the bank, shadow regs exposed unsensed, warm domain held in reset
        // unless the JTAG fuse-reset override releases it).
        .sep_security_disable_i     (tb_sep_security_disable),
        .lc_state_i                 (lc_state_drv),
        .smc_ndmreset_request_i     (tb_ndmreset_request),
        .smc_ndmreset_process_o     (tb_ndmreset_process),
        .smc_ext_mailbox_interrupts_o (),
        .isolate_sequence_trigger_i        (tb_isolate_sequence_trigger),
        .isolate_req_ack_i          (tb_isolate_req_ack),
        .isolate_req_o              (tb_isolate_req_o),
        .ss_reset_complete_i        (tb_ss_reset_complete),
        .ss_config_o                (ss_config),
        .ss_reset_ctrl_o            (ss_reset_ctrl),
        .sync_irq_o                 (sync_irq),
        .smc_disable_sram_auto_init_i (1'b1),
        .smc_init_mem_done_o,
        .chiplet_is_primary_i       (tb_chiplet_is_primary),
        .timer_count_o              (timer_count),
        .smc_core_reset_vector_strap_valid_i (tb_core_reset_vector_strap_valid),
        .smc_core_reset_vector_strap_i       (tb_core_reset_vector_strap),
        .boot_stall_jtag_ovrd_i     (tb_boot_stall_jtag_ovrd_i),
        .boot_stall_jtag_val_i      (tb_boot_stall_jtag_val_i),
        .boot_stall_combined_o      (tb_boot_stall_combined_o),
        .jtag_reset_ctrl_i          (jtag_smc_reset_ctrl_t'(tb_jtag_reset_ctrl)),
        .cla_ext_action_custom_o    (cla_ext_action_custom),
        .xtrigger_ss_o              (),
        .xtrigger_ss_i              ('0),
        .tdr_dbg_ctrl_clock_stop_en_i (tb_tdr_dbg_ctrl_clock_stop_en),
        .tdr_dbg_ctrl_clocks_stopped_by_cla_o (),
        .ext_debug_bus_i            (ext_debug_bus_tb),
        // DFT scan controls: cocotb drives tb_test_en_i (default 0 in bring-up) and
        // tb_scan_rst_ni (default 1, scan reset deasserted) -- matches smc.sv port
        // names (test_en_i / scan_rst_ni).
        .test_en_i                  (tb_test_en_i),
        .scan_rst_ni                (tb_scan_rst_ni),
        // Without an external BISR/MBIST agent the boot sequencer would wait
        // forever if these stayed low (CPU never fetches ROM) -- same fix as
        // hw/sys/smu/dv/tb/tb_wrapper_top.sv's smu_wrapper instance.
        .mem_repair_done_i          (1'b1),
        .mem_repair_success_i       (1'b1),
        .mem_repair_abort_i         (tb_mem_repair_abort),
        .mbist_done_i               (1'b1),
        .mbist_pass_i               (1'b1),
        .mbist_abort_i              (tb_mbist_abort),
        .smc_cpu_jtag_TCK_i         (tb_cpu_jtag_tck),
        .smc_cpu_jtag_TMS_i         (tb_cpu_jtag_tms),
        .smc_cpu_jtag_TDI_i         (tb_cpu_jtag_tdi),
        .smc_cpu_jtag_TDO_data_o    (tb_cpu_jtag_tdo),
        .smc_cpu_jtag_reset_i       (tb_cpu_jtag_reset),
        .smc_cpu_jtag_mfr_id_i      (11'h2AA),
        .smc_cpu_jtag_part_number_i (16'h0CA0),
        .smc_cpu_jtag_version_i     (4'h1),
        .gpio_interrupt_o           (gpio_interrupt),
        .uart_interrupt_o           (uart_interrupt),
        .i2c_interrupt_o            (i2c_interrupt),
        .i3c_interrupt_o            (i3c_interrupt),
        .efuse_debug_bus_o          ()
    );

    assign clk_smc    = u_dut.clk_sys;
    assign clk_ref    = u_dut.clk_ref;
    assign clk_periph = u_dut.clk_periph;

`ifndef UVM
    // cocotb toggles the model oscillators through the clock inputs, with
    // +pll_osc_bench selecting these nets over pll_wrap's own generators:
    // under Verilator, cocotb observes the pre-edge state only on a clock its
    // own write toggles.
    assign u_dut.u_smc_ip_integration.u_pll_wrap.osc_ref_bench    = clk_ref_i;
    assign u_dut.u_smc_ip_integration.u_pll_wrap.osc_sys_bench    = clk_smc_i;
    assign u_dut.u_smc_ip_integration.u_pll_wrap.osc_periph_bench = clk_periph_i;
`endif

    // Sense-done pin and the sensed eFuse shadow (XMR into the controller
    // shadow regs under u_dut.u_smc.u_smc_peripherals).
    assign tb_fuse_sense_done = smc_fuse_sense_done_o;
    // Warm domain leave-reset (post sync). Hierarchical observe for CSR waits.
    assign tb_rst_warm_smc_clk_n = u_dut.u_smc.rst_warm_smc_clk_n;
    assign efuse_shadow_probe_o =
        u_dut.u_smc.u_smc_peripherals.u_smc_efuse_wrapper.u_efuse_interface_controller
            .u_efuse_shadow_regs.shadow_efuse_o;
    // eFuse bank storage is smc_ip_integration's efuse_bank_model
    // (hw/ip/efuse/dv/models/efuse_bank_model.sv). Its "programmed" and "OTP"
    // storage collapse into the same register file, so programmed_word0
    // mirrors otp_word0.
    assign tb_efuse_otp_word0 =
        u_dut.u_smc_ip_integration.u_efuse_bank_model.u_efuse_bank_reg
            .field_storage.EFUSE_BANK_REG[0].dout.value;
    assign tb_efuse_programmed_word0 = tb_efuse_otp_word0;

    assign tb_i2c_debug_lo    = u_dut.u_smc.i2c_debug[0];
    assign tb_i2c_cg_en       = u_dut.u_smc.cg_ctrl_i2c_cg_en;
    // Shared DMA gated clock = prim_clk_gater_hysteresis in idma_wrapper
    // (request_manager + backend domain). Passive-only assign; no force/deposit.
    assign tb_dma_cg_en = u_dut.u_smc.u_smc_base.cg_ctrl_dma_cg_en;
    assign tb_dma_gated_clk =
        u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_dma_wrap
            .u_request_maneger_cg.gated_clk_o;
    assign tb_dma_busy = u_dut.u_smc.u_smc_base.dma_busy;
    assign tb_dma_frontend_busy =
        u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_dma_wrap
            .dma_frontend_busy;
    assign tb_dma_backend_busy =
        u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_dma_wrap
            .dma_backend_busy;
    assign tb_dma_gater_busy =
        u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_dma_wrap
            .dma_busy;
    // Zeroer gated clocks / busy / enable — read-only assign; no force/deposit.
    assign tb_zeroer_cg_en = u_dut.u_smc.u_smc_base.cg_ctrl_zeroer_cg_en;
    assign tb_zeroer_gated_axi_clk =
        u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_zeroer.axi_clk;
    assign tb_zeroer_gated_reg_clk =
        u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_zeroer.reg_clk;
    assign tb_zeroer_busy = u_dut.u_smc.u_smc_base.zeroer_busy;
    assign tb_zeroer_bus_active = u_dut.u_smc.u_smc_base.zeroer_bus_active;

    // State-corruption hooks force the state flops from the TB because no legal
    // transaction can create an unused FSM encoding or make the bank model
    // return an error. Requests and output checks stay on the real DUT paths;
    // forcing is limited to the state flops and read-error inputs, and every
    // force is released by its enable.
`define SMC_ZEROER u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_zeroer
    assign tb_zeroer_state = `SMC_ZEROER.cur_state;
    assign tb_zeroer_intp = `SMC_ZEROER.zeroer_intp_o;
    assign tb_zeroer_awvalid = `SMC_ZEROER.mst_awvalid;
    assign tb_zeroer_wvalid = `SMC_ZEROER.mst_wvalid;
    always @(posedge clk_smc) begin
        if (tb_zeroer_state_inject_en === 1'b1) begin
            force `SMC_ZEROER.cur_state[2:0] = tb_zeroer_state_inject;
        end else begin
            release `SMC_ZEROER.cur_state[2:0];
        end
    end
`undef SMC_ZEROER

`define SMC_EFUSE_IFC \
    u_dut.u_smc.u_smc_peripherals.u_smc_efuse_wrapper.u_efuse_interface_controller
`define SMC_EFUSE_PROGRAM `SMC_EFUSE_IFC.u_efuse_program_interface
`define SMC_EFUSE_READ    `SMC_EFUSE_IFC.u_efuse_read_interface
    assign tb_efuse_program_state = `SMC_EFUSE_PROGRAM.program_state_q;
    assign tb_efuse_program_req_valid = `SMC_EFUSE_PROGRAM.fuse_command_req_o.valid;
    assign tb_efuse_program_busy = `SMC_EFUSE_PROGRAM.program_busy_o;
    assign tb_efuse_program_done = `SMC_EFUSE_PROGRAM.program_done_o;
    assign tb_efuse_program_error = `SMC_EFUSE_PROGRAM.program_error_o;
    assign tb_efuse_program_readback = `SMC_EFUSE_PROGRAM.program_read_back_data_o;
    assign tb_efuse_read_state = `SMC_EFUSE_READ.read_state_q;
    assign tb_efuse_read_req_valid = `SMC_EFUSE_READ.fuse_command_req_o.valid;
    assign tb_efuse_read_busy = `SMC_EFUSE_READ.read_busy_o;
    assign tb_efuse_read_done = `SMC_EFUSE_READ.read_done_o;
    assign tb_efuse_read_error = `SMC_EFUSE_READ.read_error_o;
    assign tb_efuse_readback = `SMC_EFUSE_READ.read_back_data_o;
    assign tb_efuse_read_addr = 16'(`SMC_EFUSE_IFC.reg_interface_read_addr_csr);
    assign tb_efuse_program_addr = 16'(`SMC_EFUSE_IFC.reg_interface_program_addr_csr);
    // APB request the eFuse controller decodes into its shadow, control and supplementary windows.
    assign tb_efuse_apb_psel = `SMC_EFUSE_IFC.apb_mux_req.psel;
    assign tb_efuse_apb_penable = `SMC_EFUSE_IFC.apb_mux_req.penable;
    assign tb_efuse_apb_paddr = 32'(`SMC_EFUSE_IFC.apb_mux_req.paddr);
    // eFuse bank-model response stall knob: the counts of efuse_bank_reg are forced from the
    // hooks while the enable reads 1 and to the model default 0 otherwise, so a leaf that does not
    // drive the hooks sees the bank without a stall.
`define SMC_EFUSE_BANK_REG u_dut.u_smc_ip_integration.u_efuse_bank_model.u_efuse_bank_reg
    always @(posedge clk_smc) begin
        if (tb_efuse_bank_stall_en === 1'b1) begin
            force `SMC_EFUSE_BANK_REG.stall_rd_cycles = tb_efuse_bank_stall_rd;
            force `SMC_EFUSE_BANK_REG.stall_wr_cycles = tb_efuse_bank_stall_wr;
        end else begin
            force `SMC_EFUSE_BANK_REG.stall_rd_cycles = 16'd0;
            force `SMC_EFUSE_BANK_REG.stall_wr_cycles = 16'd0;
        end
    end
`undef SMC_EFUSE_BANK_REG
    always @(posedge clk_smc) begin
        if (tb_efuse_program_state_inject_en === 1'b1) begin
            force `SMC_EFUSE_PROGRAM.program_state_q[1:0] = tb_efuse_program_state_inject;
        end else begin
            release `SMC_EFUSE_PROGRAM.program_state_q[1:0];
        end
        if (tb_efuse_read_state_inject_en === 1'b1) begin
            force `SMC_EFUSE_READ.read_state_q[1:0] = tb_efuse_read_state_inject;
        end else begin
            release `SMC_EFUSE_READ.read_state_q[1:0];
        end
        if (tb_efuse_read_error_inject === 2'b01) begin
            force `SMC_EFUSE_IFC.fuse_command_resp_interface_ctrl_r.status = 1'b1;
        end else begin
            release `SMC_EFUSE_IFC.fuse_command_resp_interface_ctrl_r.status;
        end
        if (tb_efuse_read_error_inject === 2'b10) begin
            force `SMC_EFUSE_READ.efuse_req_err_i = 1'b1;
        end else begin
            release `SMC_EFUSE_READ.efuse_req_err_i;
        end
        if (tb_efuse_read_error_inject === 2'b11) begin
            force `SMC_EFUSE_READ.secure_tm_blocked_i = 1'b1;
        end else begin
            release `SMC_EFUSE_READ.secure_tm_blocked_i;
        end
    end
`undef SMC_EFUSE_READ
`undef SMC_EFUSE_PROGRAM
`undef SMC_EFUSE_IFC
    // eFuse SHIM write PSLVERR knob: while set, the reference SHIM sees PSLVERR on the bank
    // response of a program's write phase (apb_fuse_bank_resp_w carries only that phase). The
    // read-back phase and reads keep the bank's own response.
`define SMC_EFUSE_SHIM u_dut.u_smc_ip_integration.u_efuse_interface_shim
    always @(posedge clk_smc) begin
        if (tb_efuse_write_pslverr_inject === 1'b1) begin
            force `SMC_EFUSE_SHIM.apb_fuse_bank_resp_w.pslverr = 1'b1;
        end else begin
            release `SMC_EFUSE_SHIM.apb_fuse_bank_resp_w.pslverr;
        end
    end
`undef SMC_EFUSE_SHIM

    assign tb_sync_irq        = sync_irq;
    assign tb_gpio_irq_any    = |gpio_interrupt;
    assign tb_axi_hang_irq      = u_dut.u_smc.u_smc_base.axi_hang_irq_o;
    assign tb_axi_hang_irq_sys  = u_dut.u_smc.u_smc_base.hang_irq_sys_axi;
    assign tb_axi_hang_irq_sep  = u_dut.u_smc.u_smc_base.hang_irq_sep_axi;
    assign tb_axi_hang_irq_data = u_dut.u_smc.u_smc_base.hang_irq_data_accel;
    assign tb_axi_hang_irq_periph30 = u_dut.u_smc.peripheral_interrupts[30];
    assign tb_axi_hang_irq_plic_src = u_dut.u_smc.cpu_interrupts[AxiHangIrqBit];
    assign tb_gpio_pad57      = u_dut.u_smc.pad2core_i[BootStallPad];
    assign tb_uart_irq_any    = |uart_interrupt;
    assign tb_uart_irq_combined = u_dut.u_smc.peripheral_interrupts[21:18];
    assign tb_i2c_irq = u_dut.u_smc.peripheral_interrupts[25:23];
    assign tb_i3c_irq = u_dut.u_smc.peripheral_interrupts[12 +: smc_config_pkg::NumI3c];
    assign tb_i2c_interrupt = i2c_interrupt;
    assign tb_i3c_interrupt = i3c_interrupt;
    assign tb_mailbox_irq_any = |u_dut.u_smc.peripheral_interrupts[7:0];
    assign tb_avsbus_irq      = u_dut.u_smc.peripheral_interrupts[22];
    assign tb_telemetry_irq_any = |u_dut.u_smc.peripheral_interrupts[10:8];
    assign tb_efuse_locked_access_irq = u_dut.u_smc.peripheral_interrupts[27];
    assign tb_temp_interrupt_irq = u_dut.u_smc.u_smc_base.ext_interrupts_smc_clk[1];
    assign tb_ext_interrupt_0_sync = u_dut.u_smc.u_smc_base.ext_interrupts_smc_clk[0];
    assign tb_ss0_warm_reset_n = ss_reset_ctrl[0].warm_reset_n;
    for (genvar ss_i = 0; ss_i < 32; ss_i++) begin : gen_tb_ss_reset_n
        assign tb_ss_cold_reset_n[ss_i] = ss_reset_ctrl[ss_i].cold_reset_n;
        assign tb_ss_warm_reset_n[ss_i] = ss_reset_ctrl[ss_i].warm_reset_n;
    end
    assign tb_ndmreset_irq = u_dut.u_smc.peripheral_interrupts[11];
    assign tb_rst_cool_from_flr =
        u_dut.u_smc.u_smc_peripherals.u_smc_reset_unit.rst_cool_no;
    assign tb_avsbus_cur_state_debug = u_dut.u_smc.avsbus_cur_state_debug;
    // CPU scratch RAM zero-fill FSM state, the field dfd.adoc gives as debug-bus lane 9 [5:3].
    assign tb_cpu_mem_zero_state = u_dut.u_smc.cpu_mem_zero_state_debug;

    assign tb_gpio_core2pad_any    = |u_dut.u_smc.core2pad_o;
    assign tb_gpio_core2pad_en_any = |u_dut.u_smc.core2pad_en_o;
    assign tb_gpio_pad2core_en_any = |u_dut.u_smc.pad2core_en_o;
    assign tb_core2pad_o           = u_dut.u_smc.core2pad_o;
    assign tb_core2pad_en_o        = u_dut.u_smc.core2pad_en_o;
    assign tb_pad2core_en_o        = u_dut.u_smc.pad2core_en_o;

    // Per-interface idle observability -- drives the per-module sanity
    // tests. Sample all four external-macro masters from real smc ports so
    // the active pulse is visible even when a wrapper/TB wire does not track
    // the same cycle as the cocotb latch.
    assign tb_axil_dtp_csr_active    = u_dut.u_smc.axil_dtp_csr_req_o.aw_valid
                                     | u_dut.u_smc.axil_dtp_csr_req_o.w_valid
                                     | u_dut.u_smc.axil_dtp_csr_req_o.ar_valid;
    assign tb_axil_external_active   = u_dut.u_smc.smc_external_req_o.aw_valid
                                     | u_dut.u_smc.smc_external_req_o.w_valid
                                     | u_dut.u_smc.smc_external_req_o.ar_valid;
    assign tb_axil_external_arvalid  = u_dut.u_smc.smc_external_req_o.ar_valid;
    assign tb_axil_external_araddr   = u_dut.u_smc.smc_external_req_o.ar.addr;
    assign tb_axil_external_awvalid  = u_dut.u_smc.smc_external_req_o.aw_valid;
    assign tb_axil_external_awaddr   = u_dut.u_smc.smc_external_req_o.aw.addr;
    assign tb_axil_efuse_bank_active = u_dut.u_smc.efuse_bank_ctrl_req_o.aw_valid | u_dut.u_smc.efuse_bank_ctrl_req_o.w_valid |
                                       u_dut.u_smc.efuse_bank_ctrl_req_o.ar_valid;
    assign tb_axil_any_master_active = tb_axil_dtp_csr_active | tb_axil_external_active | tb_axil_efuse_bank_active;

    // Handshake observability of three fabric links: each vector carries the
    // five AXI channel valids (or readies) of one link, bit order [4:0] =
    // {r, ar, b, w, aw}. The periph link is AXI-Lite, the CPU front and CPU
    // MMIO links are full AXI; a valid or ready is taken from whichever of
    // the request or response struct drives it. The CPU front link also
    // exposes its AR ID, R ID and RLAST.
    assign tb_periph_axil_valid = {u_dut.u_smc.axil_peripherals_resp.r_valid,
                                   u_dut.u_smc.axil_peripherals_req.ar_valid,
                                   u_dut.u_smc.axil_peripherals_resp.b_valid,
                                   u_dut.u_smc.axil_peripherals_req.w_valid,
                                   u_dut.u_smc.axil_peripherals_req.aw_valid};
    assign tb_periph_axil_ready = {u_dut.u_smc.axil_peripherals_req.r_ready,
                                   u_dut.u_smc.axil_peripherals_resp.ar_ready,
                                   u_dut.u_smc.axil_peripherals_req.b_ready,
                                   u_dut.u_smc.axil_peripherals_resp.w_ready,
                                   u_dut.u_smc.axil_peripherals_resp.aw_ready};
    assign tb_cpu_front_valid = {u_dut.u_smc.cpu_axi_front_port_resp.r_valid,
                                 u_dut.u_smc.cpu_axi_front_port_req.ar_valid,
                                 u_dut.u_smc.cpu_axi_front_port_resp.b_valid,
                                 u_dut.u_smc.cpu_axi_front_port_req.w_valid,
                                 u_dut.u_smc.cpu_axi_front_port_req.aw_valid};
    assign tb_cpu_front_arid  = u_dut.u_smc.cpu_axi_front_port_req.ar.id;
    assign tb_cpu_front_rid   = u_dut.u_smc.cpu_axi_front_port_resp.r.id;
    assign tb_cpu_front_rlast = u_dut.u_smc.cpu_axi_front_port_resp.r.last;
    assign tb_cpu_front_ready = {u_dut.u_smc.cpu_axi_front_port_req.r_ready,
                                 u_dut.u_smc.cpu_axi_front_port_resp.ar_ready,
                                 u_dut.u_smc.cpu_axi_front_port_req.b_ready,
                                 u_dut.u_smc.cpu_axi_front_port_resp.w_ready,
                                 u_dut.u_smc.cpu_axi_front_port_resp.aw_ready};
    assign tb_cpu_mmio_valid = {u_dut.u_smc.cpu_axi_mmio_port_resp.r_valid,
                                u_dut.u_smc.cpu_axi_mmio_port_req.ar_valid,
                                u_dut.u_smc.cpu_axi_mmio_port_resp.b_valid,
                                u_dut.u_smc.cpu_axi_mmio_port_req.w_valid,
                                u_dut.u_smc.cpu_axi_mmio_port_req.aw_valid};
    assign tb_cpu_mmio_ready = {u_dut.u_smc.cpu_axi_mmio_port_req.r_ready,
                                u_dut.u_smc.cpu_axi_mmio_port_resp.ar_ready,
                                u_dut.u_smc.cpu_axi_mmio_port_req.b_ready,
                                u_dut.u_smc.cpu_axi_mmio_port_resp.w_ready,
                                u_dut.u_smc.cpu_axi_mmio_port_resp.aw_ready};
    // The cluster side of the two CPU isolation blocks, same bit order: the
    // L2 frontend isolate's master port and the MMIO isolate's slave port.
    assign tb_cpu_l2_iso_valid =
        {u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.l2_frontend_axi_isolated_resp.r_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.l2_frontend_axi_isolated_req.ar_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.l2_frontend_axi_isolated_resp.b_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.l2_frontend_axi_isolated_req.w_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.l2_frontend_axi_isolated_req.aw_valid};
    assign tb_cpu_mmio_cpu_valid =
        {u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.mmio_axi_cpu_resp.r_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.mmio_axi_cpu_req.ar_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.mmio_axi_cpu_resp.b_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.mmio_axi_cpu_req.w_valid,
         u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.mmio_axi_cpu_req.aw_valid};

    // Hierarchical CPU debug (pre-isolate-clamp PC + boundary isolate).
    assign tb_cpu_wb_pc0 =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.wb_reg_pc_raw[0];
    assign tb_cpu_wb_pc1 =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.wb_reg_pc_raw[1];
    assign tb_cpu_wb_pc2 =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.wb_reg_pc_raw[2];
    assign tb_cpu_wb_pc3 =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.wb_reg_pc_raw[3];
    assign tb_cpu_core_reset_vector =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.core_reset_vector_o;
    // Core 0's tile domain carries no suffix; 1-3 are _1.._3
    // (OCAH4CORECluster_DigitalTop.sv:3975-4218).
    assign tb_cpu_mcause0 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain.element_reset_domain_rockettile.core.csr.reg_mcause;
    assign tb_cpu_mcause1 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain_1.element_reset_domain_rockettile.core.csr.reg_mcause;
    assign tb_cpu_mcause2 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain_2.element_reset_domain_rockettile.core.csr.reg_mcause;
    assign tb_cpu_mcause3 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain_3.element_reset_domain_rockettile.core.csr.reg_mcause;
    assign tb_cpu_mepc0 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain.element_reset_domain_rockettile.core.csr.reg_mepc;
    assign tb_cpu_mepc1 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain_1.element_reset_domain_rockettile.core.csr.reg_mepc;
    assign tb_cpu_mepc2 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain_2.element_reset_domain_rockettile.core.csr.reg_mepc;
    assign tb_cpu_mepc3 = u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
        .u_digital_top.tile_prci_domain_3.element_reset_domain_rockettile.core.csr.reg_mepc;
    assign tb_cpu_cluster_isolate =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.cluster_boundary_isolate;
`define SMC_CPU_WRAP u_dut.u_smc.u_smc_cpu_wrapper
`define SMC_CPU      `SMC_CPU_WRAP.u_smc_cpu
`define SMC_CPU_CTRL `SMC_CPU_WRAP.u_smc_cpu_ctrl_wrap
`define SMC_L2_ISO   `SMC_CPU.u_l2_frontend_axi_isolate
`define SMC_MMIO_ISO `SMC_CPU.u_mmio_axi_isolate
    assign tb_cpu_isolate_req      = `SMC_CPU_WRAP.isolate_req;
    assign tb_cpu_drained          = `SMC_CPU_WRAP.drained;
    assign tb_cpu_reset_timeout    = `SMC_CPU_CTRL.reset_timeout;
    assign tb_cpu_reset_applied    = `SMC_CPU_CTRL.reset_applied;
    assign tb_cpu_ref_count        = `SMC_CPU_CTRL.u_refclk_counter.bin_count;
    assign tb_cpu_ref_count_update = `SMC_CPU_CTRL.u_refclk_counter.cnt_update_i;
    assign tb_cpu_uncore_reset_n   = `SMC_CPU_WRAP.cluster_uncore_reset_n;
    assign tb_cpu_core_resets_n    = `SMC_CPU_WRAP.core_reset_n;
    assign tb_cpu_tile_resets_n    = `SMC_CPU.int_rst_core_n;
    assign tb_cpu_l2_isolated      = `SMC_CPU.l2_frontend_isolated;
    assign tb_cpu_l2_pending_aw    = `SMC_L2_ISO.i_axi_isolate.pending_aw_q;
    assign tb_cpu_l2_pending_w     = `SMC_L2_ISO.i_axi_isolate.pending_w_q;
    assign tb_cpu_l2_pending_ar    = `SMC_L2_ISO.i_axi_isolate.pending_ar_q;
    assign tb_cpu_l2_slv_arvalid   = `SMC_L2_ISO.slv_req_i.ar_valid;
    assign tb_cpu_l2_slv_arready   = `SMC_L2_ISO.slv_resp_o.ar_ready;
    assign tb_cpu_l2_flush_active  = `SMC_L2_ISO.flush_active_q;
    assign tb_cpu_mmio_isolated    = `SMC_CPU.mmio_isolated;
    assign tb_cpu_mmio_pending_aw  = `SMC_MMIO_ISO.i_axi_isolate.pending_aw_q;
    assign tb_cpu_mmio_pending_w   = `SMC_MMIO_ISO.i_axi_isolate.pending_w_q;
    assign tb_cpu_mmio_pending_ar  = `SMC_MMIO_ISO.i_axi_isolate.pending_ar_q;
    assign tb_cpu_mmio_flush_active = `SMC_MMIO_ISO.flush_active_q;
`undef SMC_MMIO_ISO
`undef SMC_L2_ISO
`undef SMC_CPU_CTRL
`undef SMC_CPU
`undef SMC_CPU_WRAP
    assign tb_cpu_debug_dmactive =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.debug_dmactive;
    assign tb_cpu_debug_dmactive_ack =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.debug_dmactiveAck;

    // Hart 0 retirement record (Rocket CSR trace bundle), masked while the
    // core is in reset.
    `define SMC_HART0_CSR u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.tile_prci_domain.element_reset_domain_rockettile.core.csr
    assign tb_cpu_core_reset_n = u_dut.u_smc.u_smc_cpu_wrapper.core_reset_n[0];
    assign tb_cpu_trace_valid  = tb_cpu_core_reset_n ? `SMC_HART0_CSR.io_trace_0_valid : 1'b0;
    assign tb_cpu_trace_valid_unmasked = `SMC_HART0_CSR.io_trace_0_valid;
    assign tb_cpu_trace_pc_unmasked    = `SMC_HART0_CSR.io_trace_0_iaddr;
    assign tb_cpu_trace_pc     = tb_cpu_core_reset_n ? `SMC_HART0_CSR.io_trace_0_iaddr : '0;
    assign tb_cpu_trace_insn   = tb_cpu_core_reset_n ? `SMC_HART0_CSR.io_trace_0_insn : '0;
    assign tb_cpu_trace_exc    = tb_cpu_core_reset_n ? `SMC_HART0_CSR.io_trace_0_exception : 1'b0;
    assign tb_cpu_trace_cause  = tb_cpu_core_reset_n ? `SMC_HART0_CSR.io_cause : '0;
    assign tb_cpu_trace_tval   = tb_cpu_core_reset_n ? `SMC_HART0_CSR.io_tval : '0;
    `undef SMC_HART0_CSR
    assign tb_cpu_scratch2 =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.scratch_reg[2];

    // ------------------------------------------------------------------
    // P1 interrupt-vector observability. The per-source scalars above are
    // single slices picked by hand; the interrupt chapters are written in
    // terms of bit indices, so the whole vectors are published here.
    // ------------------------------------------------------------------
    assign tb_cpu_interrupts        = u_dut.u_smc.cpu_interrupts;
    assign tb_peripheral_interrupts = u_dut.u_smc.peripheral_interrupts;
    assign tb_mailbox_interrupts    = u_dut.u_smc.u_smc_base.mailbox_interrupts;
    assign tb_ext_mailbox_interrupts = u_dut.u_smc.smc_ext_mailbox_interrupts_o;
    assign tb_gpio_interrupt        = u_dut.u_smc.u_smc_peripherals.gpio_interrupt;
    assign tb_ndmreset_request_sync =
        u_dut.u_smc.u_smc_peripherals.ndmreset_request_smc_clk;
    assign tb_uart_irq_raw      = u_dut.u_smc.u_smc_peripherals.uart_irq_periph_clk;
    assign tb_uart_err_raw      = u_dut.u_smc.u_smc_peripherals.uart_err_periph_clk;
    assign tb_i2c_intg_err      = u_dut.u_smc.u_smc_peripherals.i2c_fifo_intg_err_periph_clk;
    assign tb_ras_i2c_intg_err  = smc_ras.i2c_intg_err;
    assign tb_ras_uart_intg_err = smc_ras.uart_intg_err;
    assign tb_logengine_irq_raw = u_dut.u_smc.u_smc_peripherals.log_engine_irq_periph_clk;
    assign tb_telemetry_irq     = u_dut.u_smc.u_smc_peripherals.telemetry_irq;
    assign tb_sep_wdt_irq_sync  = u_dut.u_smc.u_smc_peripherals.rst_ext_wdt_smc_clk;
    assign tb_cla_interrupt     = u_dut.u_smc.u_smc_base.cla_interrupt;
    assign tb_cla_clock_stop = u_dut.u_smc.u_smc_base.u_internal_regs.u_smc_dfd_wrap
        .tdr_dbg_ctrl_clocks_stopped_by_cla_o;
    assign tb_cla_halt_clock_global =
        u_dut.u_smc.u_smc_base.u_internal_regs.u_smc_dfd_wrap.halt_clock_global_or_o;
    assign tb_cla_xtrigger_ss =
        u_dut.u_smc.u_smc_base.u_internal_regs.u_smc_dfd_wrap.xtrigger_ss_o;
    assign tb_dma_intp = u_dut.u_smc.u_smc_base.dma_intp;

    // PLIC and CLINT live inside the generated cluster; the names below are
    // the generated ones (MTIMECMP is `pad`, contexts are numbered 0..7).
    `define SMC_PLIC u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.plic_domain.plic
    `define SMC_CLINT u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.clint_domain.clint
    assign tb_plic_meip = {`SMC_PLIC.auto_int_out_6_0, `SMC_PLIC.auto_int_out_4_0,
                           `SMC_PLIC.auto_int_out_2_0, `SMC_PLIC.auto_int_out_0_0};
    assign tb_plic_seip = {`SMC_PLIC.auto_int_out_7_0, `SMC_PLIC.auto_int_out_5_0,
                           `SMC_PLIC.auto_int_out_3_0, `SMC_PLIC.auto_int_out_1_0};
    assign tb_plic_threshold0   = `SMC_PLIC.threshold_0;
    assign tb_plic_maxdev0      = `SMC_PLIC.maxDevs_0;
    assign tb_plic_enables0_w0  = `SMC_PLIC.enables_0_0;
    assign tb_plic_claim0       = `SMC_PLIC.claimer_0;
    assign tb_plic_complete0    = `SMC_PLIC.completer_0;

    // Cluster front bus toward the system bus, for smc_map_fcov's Debug Module
    // system-bus points. The front-bus crossbar puts the Debug Module's
    // system-bus master on source id 5'h10.
    `define SMC_FBUS_XING u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.fbus
    assign tb_dm_sba_a_valid   = `SMC_FBUS_XING.auto_bus_xing_out_a_valid;
    assign tb_dm_sba_a_ready   = `SMC_FBUS_XING.auto_bus_xing_out_a_ready;
    assign tb_dm_sba_a_opcode  = `SMC_FBUS_XING.auto_bus_xing_out_a_bits_opcode;
    assign tb_dm_sba_a_source  = `SMC_FBUS_XING.auto_bus_xing_out_a_bits_source;
    assign tb_dm_sba_a_address = `SMC_FBUS_XING.auto_bus_xing_out_a_bits_address;
    assign tb_dm_sba_a_data    = `SMC_FBUS_XING.auto_bus_xing_out_a_bits_data;
    assign tb_dm_sba_a_mask    = `SMC_FBUS_XING.auto_bus_xing_out_a_bits_mask;
    assign tb_dm_sba_d_valid   = `SMC_FBUS_XING.auto_bus_xing_out_d_valid;
    assign tb_dm_sba_d_ready   = `SMC_FBUS_XING.auto_bus_xing_out_d_ready;
    assign tb_dm_sba_d_source  = `SMC_FBUS_XING.auto_bus_xing_out_d_bits_source;
    assign tb_dm_sba_d_denied  = `SMC_FBUS_XING.auto_bus_xing_out_d_bits_denied;
    assign tb_dm_sba_d_corrupt = `SMC_FBUS_XING.auto_bus_xing_out_d_bits_corrupt;
    assign tb_dm_sba_d_data    = `SMC_FBUS_XING.auto_bus_xing_out_d_bits_data;
    `undef SMC_FBUS_XING
    assign tb_plic_completer_dev = `SMC_PLIC.completerDev;
    // The PLIC's pending_N and priority_N registers hold source N + 1, since
    // source 0 is reserved.
    assign tb_plic_pending_low  = {`SMC_PLIC.pending_2, `SMC_PLIC.pending_1,
                                   `SMC_PLIC.pending_0};
    assign tb_plic_priority_low = {`SMC_PLIC.priority_2[0], `SMC_PLIC.priority_1[0],
                                   `SMC_PLIC.priority_0[0]};
    assign tb_plic_pending_331  = `SMC_PLIC.pending_330;
    assign tb_plic_pending_323  = `SMC_PLIC.pending_322;
    assign tb_plic_pending_324  = `SMC_PLIC.pending_323;
    assign tb_plic_pending_329  = `SMC_PLIC.pending_328;
    assign tb_plic_pending_330  = `SMC_PLIC.pending_329;
    assign tb_plic_pending_332  = `SMC_PLIC.pending_331;
    assign tb_plic_pending_321  = `SMC_PLIC.pending_320;
    assign tb_plic_pending_322  = `SMC_PLIC.pending_321;

    assign tb_clint_mtime      = `SMC_CLINT.time_0;
    assign tb_clint_mtimecmp0  = `SMC_CLINT.pad;
    assign tb_clint_mtimecmp1  = `SMC_CLINT.pad_1;
    assign tb_clint_msip = {`SMC_CLINT.ipi_3, `SMC_CLINT.ipi_2, `SMC_CLINT.ipi_1,
                            `SMC_CLINT.ipi_0};
    assign tb_clint_mtip = {`SMC_CLINT.auto_int_out_3_1, `SMC_CLINT.auto_int_out_2_1,
                            `SMC_CLINT.auto_int_out_1_1, `SMC_CLINT.auto_int_out_0_1};
    `undef SMC_PLIC
    `undef SMC_CLINT

    // Per-core direct interrupt pins. The generate loop is unrolled in the
    // generated cluster, so the four tiles are four named instances.
    `define SMC_CORE0 u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.tile_prci_domain.element_reset_domain_rockettile.core
    `define SMC_CORE1 u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.tile_prci_domain_1.element_reset_domain_rockettile.core
    `define SMC_CORE2 u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.tile_prci_domain_2.element_reset_domain_rockettile.core
    `define SMC_CORE3 u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.tile_prci_domain_3.element_reset_domain_rockettile.core
    assign tb_core_mtip = {`SMC_CORE3.io_interrupts_mtip, `SMC_CORE2.io_interrupts_mtip,
                           `SMC_CORE1.io_interrupts_mtip, `SMC_CORE0.io_interrupts_mtip};
    assign tb_core_msip = {`SMC_CORE3.io_interrupts_msip, `SMC_CORE2.io_interrupts_msip,
                           `SMC_CORE1.io_interrupts_msip, `SMC_CORE0.io_interrupts_msip};
    assign tb_core_meip = {`SMC_CORE3.io_interrupts_meip, `SMC_CORE2.io_interrupts_meip,
                           `SMC_CORE1.io_interrupts_meip, `SMC_CORE0.io_interrupts_meip};
    assign tb_core_buserror = {`SMC_CORE3.io_interrupts_buserror,
                               `SMC_CORE2.io_interrupts_buserror,
                               `SMC_CORE1.io_interrupts_buserror,
                               `SMC_CORE0.io_interrupts_buserror};
    `undef SMC_CORE0
    `undef SMC_CORE1
    `undef SMC_CORE2
    `undef SMC_CORE3

    // ------------------------------------------------------------------
    // P1 DMA: stream-0 command registers, the frontend handshake and the
    // AXI master port the transfer moves on.
    // ------------------------------------------------------------------
    `define SMC_DMA u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_dma_wrap
    `define SMC_DMA_FE `SMC_DMA.u_idma_frontend_wrapper
    `define SMC_DMA_REG `SMC_DMA_FE.gen_axi_to_iDMA_fe[0].u_iDMA_frontend.gen_core_regs[0].i_idma_reg64_2d_reg_top
    assign tb_dma_next_id_re = `SMC_DMA_REG.hwif_out.next_id[0].next_id.rd_swacc;
    assign tb_dma_next_id    = `SMC_DMA_REG.hwif_in.next_id[0].next_id.next;
    assign tb_dma_status0    = `SMC_DMA_REG.hwif_in.status[0].busy.next;
    assign tb_dma_done_id    = `SMC_DMA_REG.hwif_in.done_id[0].done_id.next;
    assign tb_dma_done_id_re = `SMC_DMA_REG.decoded_reg_strb.done_id[0];
    assign tb_dma_src_addr   = {`SMC_DMA_REG.hwif_out.src_addr[1].src_addr.value,
                                `SMC_DMA_REG.hwif_out.src_addr[0].src_addr.value};
    assign tb_dma_dst_addr   = {`SMC_DMA_REG.hwif_out.dst_addr[1].dst_addr.value,
                                `SMC_DMA_REG.hwif_out.dst_addr[0].dst_addr.value};
    assign tb_dma_length     = {`SMC_DMA_REG.hwif_out.length[1].length.value,
                                `SMC_DMA_REG.hwif_out.length[0].length.value};
    assign tb_dma_reps       = {`SMC_DMA_REG.hwif_out.dim[0].reps[1].reps.value,
                                `SMC_DMA_REG.hwif_out.dim[0].reps[0].reps.value};
    assign tb_dma_fe_req_valid   = `SMC_DMA_FE.fe_req_valid[0];
    assign tb_dma_fe_req_ready   = `SMC_DMA_FE.fe_req_ready[0];
    assign tb_dma_trans_complete = `SMC_DMA_FE.trans_complete[0];
    assign tb_dma_frontend_wakeup   = `SMC_DMA.dma_frontend_wakeup;
    assign tb_dma_frontend_gated_clk = `SMC_DMA.frontend_clock;
    assign tb_dma_mst_awvalid = `SMC_DMA.dma_mst_axi_req_o[0].aw_valid;
    assign tb_dma_mst_awready = `SMC_DMA.dma_mst_axi_resp_i[0].aw_ready;
    assign tb_dma_mst_awaddr  = `SMC_DMA.dma_mst_axi_req_o[0].aw.addr;
    assign tb_dma_mst_awlen   = `SMC_DMA.dma_mst_axi_req_o[0].aw.len;
    assign tb_dma_mst_wvalid  = `SMC_DMA.dma_mst_axi_req_o[0].w_valid;
    assign tb_dma_mst_wready  = `SMC_DMA.dma_mst_axi_resp_i[0].w_ready;
    assign tb_dma_mst_wlast   = `SMC_DMA.dma_mst_axi_req_o[0].w.last;
    assign tb_dma_mst_wstrb   = `SMC_DMA.dma_mst_axi_req_o[0].w.strb;
    assign tb_dma_mst_wdata   = `SMC_DMA.dma_mst_axi_req_o[0].w.data;
    assign tb_dma_mst_bvalid  = `SMC_DMA.dma_mst_axi_resp_i[0].b_valid;
    `undef SMC_DMA_REG
    `undef SMC_DMA_FE
    `undef SMC_DMA

    // Zeroer master port, outstanding counter and command registers.
    `define SMC_ZEROER u_dut.u_smc.u_smc_base.u_smc_data_accelerator_wrap.u_zeroer
    assign tb_zeroer_awready = `SMC_ZEROER.mst_axi_resp_i.aw_ready;
    assign tb_zeroer_awaddr  = `SMC_ZEROER.mst_axi_req_o.aw.addr;
    assign tb_zeroer_awlen   = `SMC_ZEROER.mst_axi_req_o.aw.len;
    assign tb_zeroer_wready  = `SMC_ZEROER.mst_axi_resp_i.w_ready;
    assign tb_zeroer_wlast   = `SMC_ZEROER.mst_axi_req_o.w.last;
    assign tb_zeroer_wstrb   = `SMC_ZEROER.mst_axi_req_o.w.strb;
    assign tb_zeroer_wdata   = `SMC_ZEROER.mst_axi_req_o.w.data;
    assign tb_zeroer_bvalid  = `SMC_ZEROER.mst_axi_resp_i.b_valid;
    assign tb_zeroer_bready  = `SMC_ZEROER.mst_axi_req_o.b_ready;
    assign tb_zeroer_outstanding = `SMC_ZEROER.outstanding_reqs;
    assign tb_zeroer_dest_addr   = `SMC_ZEROER.dest_addr;
    assign tb_zeroer_size        = `SMC_ZEROER.size;
    assign tb_zeroer_int_en      = `SMC_ZEROER.int_en;
    assign tb_zeroer_trigger     = `SMC_ZEROER.status_swacc[1];
    assign tb_zeroer_status_read = `SMC_ZEROER.status_swacc[0];
    assign tb_zeroer_strb_dest   = `SMC_ZEROER.u_zeroer_reg.decoded_reg_strb.DEST_ADDR;
    assign tb_zeroer_strb_size   = `SMC_ZEROER.u_zeroer_reg.decoded_reg_strb.SIZE;
    assign tb_zeroer_req_is_wr   = `SMC_ZEROER.u_zeroer_reg.decoded_req_is_wr;
    assign tb_zeroer_disable_cg  = `SMC_ZEROER.disable_cg;
    assign tb_zeroer_axi_clk_enable = `SMC_ZEROER.axi_clk_enable;
    `undef SMC_ZEROER

    // GPIO wrap 0 AXI-Lite protection filter.
    `define SMC_GPIO0 u_dut.u_smc.u_smc_peripherals.u_smc_padring.gen_gpio_intf[0].u_gpio_interface
    assign tb_gpio0_awvalid    = `SMC_GPIO0.axil_req_i.aw_valid;
    assign tb_gpio0_arvalid    = `SMC_GPIO0.axil_req_i.ar_valid;
    assign tb_gpio0_awprot     = `SMC_GPIO0.axil_req_i.aw.prot;
    assign tb_gpio0_arprot     = `SMC_GPIO0.axil_req_i.ar.prot;
    assign tb_gpio0_awprot_req = `SMC_GPIO0.filter__awprot_requirement;
    assign tb_gpio0_arprot_req = `SMC_GPIO0.filter__arprot_requirement;
    assign tb_gpio0_wr_filter_en = `SMC_GPIO0.filter__write_filter_enable;
    assign tb_gpio0_rd_filter_en = `SMC_GPIO0.filter__read_filter_enable;
    `undef SMC_GPIO0

    // Inbound fabric filter decisions, and the JTAG leg of the alias remap.
    `define SMC_INB u_dut.u_smc.u_smc_base.u_smc_fabric.u_smc_input_fabric
    assign tb_inb_write_hit     = `SMC_INB.u_smc_sys_inbound_filter.write_filter_hit;
    assign tb_inb_read_hit      = `SMC_INB.u_smc_sys_inbound_filter.read_filter_hit;
    assign tb_inb_isolate_write = `SMC_INB.u_smc_sys_inbound_filter.isolate_write;
    assign tb_inb_isolate_read  = `SMC_INB.u_smc_sys_inbound_filter.isolate_read;
    assign tb_remap_jtag_aw_hit =
        `SMC_INB.u_smc_alias_remap_wrap.remap_debug_jtag_o.aw_remap_hit_debug;
    assign tb_remap_jtag_ar_hit =
        `SMC_INB.u_smc_alias_remap_wrap.remap_debug_jtag_o.ar_remap_hit_debug;

    // Outstanding-read limit probes of the input fabric. The SEP region demux
    // has no spill registers, so its own slave port is the point its ID
    // counters push and pop at; the error subordinate's FIFO pushes and pops at
    // its port.
    assign tb_sep_demux_arvalid     = `SMC_INB.sep_axi_cut_req.ar_valid;
    assign tb_sep_demux_arready     = `SMC_INB.sep_axi_cut_resp.ar_ready;
    assign tb_sep_demux_arid        = `SMC_INB.sep_axi_cut_req.ar.id;
    assign tb_sep_demux_rvalid      = `SMC_INB.sep_axi_cut_resp.r_valid;
    assign tb_sep_demux_rready      = `SMC_INB.sep_axi_cut_req.r_ready;
    assign tb_sep_demux_rlast       = `SMC_INB.sep_axi_cut_resp.r.last;
    assign tb_sep_errslv_arvalid    = `SMC_INB.sep_err_slv_req.ar_valid;
    assign tb_sep_errslv_arready    = `SMC_INB.sep_err_slv_resp.ar_ready;
    assign tb_sep_errslv_rvalid     = `SMC_INB.sep_err_slv_resp.r_valid;
    assign tb_sep_errslv_rready     = `SMC_INB.sep_err_slv_req.r_ready;
    assign tb_sep_errslv_rlast      = `SMC_INB.sep_err_slv_resp.r.last;
    assign tb_sep_errslv_rfifo_full = `SMC_INB.u_sep_region_err_slv.r_fifo_full;
    `undef SMC_INB

    // Outstanding-read limit probes of the local fabric. The local crossbar
    // cuts every port, so the SEP_IN demux is probed inside its spill
    // registers, at the ports of the simple demux that owns the ID counters;
    // the internal CSR port is the crossbar's own master port. The internal CSR
    // crossbar's demux is probed at the handshakes that push and pop its read
    // FIFO; its SMC_BASE_CONFIG port is the crossbar's own master port.
    `define SMC_LFAB u_dut.u_smc.u_smc_base.u_smc_fabric.u_smc_local_fabric
    `define SMC_LXBAR `SMC_LFAB.u_smc_local_xbar
    `define SMC_LXBAR_SEP_DEMUX \
        `SMC_LXBAR.u_axi_xbar.i_xbar_unmuxed.gen_slv_port_demux[1].i_axi_demux.i_demux_simple
    `define SMC_LITE_XBAR `SMC_LFAB.u_smc_internal_axi_lite_xbar
    `define SMC_LITE_DEMUX \
        `SMC_LITE_XBAR.u_axi_lite_xbar.gen_slv_port_demux[0].i_axi_lite_demux.gen_demux
    assign tb_lxbar_sep_arvalid     = `SMC_LXBAR_SEP_DEMUX.slv_req_i.ar_valid;
    assign tb_lxbar_sep_arready     = `SMC_LXBAR_SEP_DEMUX.slv_resp_o.ar_ready;
    assign tb_lxbar_sep_rvalid      = `SMC_LXBAR_SEP_DEMUX.slv_resp_o.r_valid;
    assign tb_lxbar_sep_rready      = `SMC_LXBAR_SEP_DEMUX.slv_req_i.r_ready;
    assign tb_lxbar_sep_rlast       = `SMC_LXBAR_SEP_DEMUX.slv_resp_o.r.last;
    assign tb_lxbar_lreg_arvalid    = `SMC_LXBAR.xbar_mst_req[2].ar_valid;
    assign tb_lxbar_lreg_arready    = `SMC_LXBAR.xbar_mst_resp[2].ar_ready;
    assign tb_lxbar_lreg_rvalid     = `SMC_LXBAR.xbar_mst_resp[2].r_valid;
    assign tb_lxbar_lreg_rready     = `SMC_LXBAR.xbar_mst_req[2].r_ready;
    assign tb_lxbar_lreg_rlast      = `SMC_LXBAR.xbar_mst_resp[2].r.last;
    assign tb_lite_demux_arvalid    = `SMC_LITE_DEMUX.slv_ar_valid;
    assign tb_lite_demux_arready    = `SMC_LITE_DEMUX.slv_ar_ready;
    assign tb_lite_demux_rvalid     = `SMC_LITE_DEMUX.slv_r_valid;
    assign tb_lite_demux_rready     = `SMC_LITE_DEMUX.slv_r_ready;
    assign tb_lite_demux_rfifo_full = `SMC_LITE_DEMUX.r_fifo_full;
    assign tb_lite_cfg_arvalid      = `SMC_LITE_XBAR.xbar_mst_req[0].ar_valid;
    assign tb_lite_cfg_arready      = `SMC_LITE_XBAR.xbar_mst_resp[0].ar_ready;
    assign tb_lite_cfg_rvalid       = `SMC_LITE_XBAR.xbar_mst_resp[0].r_valid;
    assign tb_lite_cfg_rready       = `SMC_LITE_XBAR.xbar_mst_req[0].r_ready;
    `undef SMC_LITE_DEMUX
    `undef SMC_LITE_XBAR
    `undef SMC_LXBAR_SEP_DEMUX
    `undef SMC_LXBAR
    `undef SMC_LFAB

    // System inbound filter clock gate (axi_cg_snoop in the input fabric).
    assign tb_sys_in_filter_clk_active = u_dut.u_smc.u_smc_base.sys_in_filter_clk_active;
    assign tb_sys_in_filter_bus_active = u_dut.u_smc.u_smc_base.sys_in_filter_bus_active;
    `define SMC_INB u_dut.u_smc.u_smc_base.u_smc_fabric.u_smc_input_fabric
    assign tb_sys_in_filter_arvalid = `SMC_INB.sys_axi_cut_req.ar_valid;
    assign tb_sys_in_filter_arready = `SMC_INB.sys_axi_cut_resp.ar_ready;
    `undef SMC_INB

    // Isolation / FLR sequencing state. The two watchdog timeout pins are
    // already exported from the wrapper boundary above.
    `define SMC_COOL u_dut.u_smc.u_smc_peripherals.u_smc_reset_unit.u_smc_cool_reset_wrap
    assign tb_isolate_req_reg       = `SMC_COOL.isolate_req_reg;
    assign tb_isolate_req_smcen_reg = `SMC_COOL.isolate_req_smcen_reg;
    assign tb_isolate_req_smc_reg   = `SMC_COOL.isolate_req_smc_reg;
    assign tb_flr_sync_ref          = `SMC_COOL.isolate_sequence_trigger_sync_ref;
    assign tb_flr_posedge_ref       = `SMC_COOL.isolate_sequence_trigger_sync_ref_posedge;
    assign tb_flr_counter_state     = `SMC_COOL.flr_counter_state;
    assign tb_iso_ack_sync_ref      = `SMC_COOL.isolate_req_ack_sync_ref;
    assign tb_iso_smcen_ref         = `SMC_COOL.isolate_req_smcen_ref_clk;
    assign tb_flr_counter_expire    = `SMC_COOL.flr_counter_expire_nxt;
    assign tb_flr_hold_count_nonzero = (`SMC_COOL.flr_reset_set_cnt_ref_clk != '0);
    assign tb_cool_reset_cause      = `SMC_COOL.cool_reset_record_smc.cause;
    `undef SMC_COOL

    // Peripherals: ATB per receiver, I2C mode enables, mailbox 0 FIFO levels,
    // UART TX lines, and the I2C leg of the peripheral-domain AXI-Lite CDC.
    `define SMC_PERIPH u_dut.u_smc.u_smc_peripherals
    assign tb_telem_atvalid = `SMC_PERIPH.telemetry_atvalid_i;
    assign tb_telem_atready = `SMC_PERIPH.telemetry_atready_o;
    assign tb_telem_atid0   = `SMC_PERIPH.telemetry_atid_i[0];
    assign tb_telem_atid1   = `SMC_PERIPH.telemetry_atid_i[1];
    assign tb_telem_atid2   = `SMC_PERIPH.telemetry_atid_i[2];
    assign tb_i2c_host_enable[0] = `SMC_PERIPH.u_i2c_wrap.gen_i2cs[0].u_i2c.u_i2c_core.host_enable;
    assign tb_i2c_host_enable[1] = `SMC_PERIPH.u_i2c_wrap.gen_i2cs[1].u_i2c.u_i2c_core.host_enable;
    assign tb_i2c_host_enable[2] = `SMC_PERIPH.u_i2c_wrap.gen_i2cs[2].u_i2c.u_i2c_core.host_enable;
    assign tb_i2c_target_enable[0] = `SMC_PERIPH.u_i2c_wrap.gen_i2cs[0].u_i2c.u_i2c_core.target_enable;
    assign tb_i2c_target_enable[1] = `SMC_PERIPH.u_i2c_wrap.gen_i2cs[1].u_i2c.u_i2c_core.target_enable;
    assign tb_i2c_target_enable[2] = `SMC_PERIPH.u_i2c_wrap.gen_i2cs[2].u_i2c.u_i2c_core.target_enable;
    assign tb_uart_tx = `SMC_PERIPH.uart_tx;
    assign tb_periph_cdc_awvalid = `SMC_PERIPH.axil_i2c_req_periph_clk.aw_valid;
    assign tb_periph_cdc_awready = `SMC_PERIPH.axil_i2c_resp_periph_clk.aw_ready;
    assign tb_periph_cdc_wvalid  = `SMC_PERIPH.axil_i2c_req_periph_clk.w_valid;
    assign tb_periph_cdc_bvalid  = `SMC_PERIPH.axil_i2c_resp_periph_clk.b_valid;
    assign tb_periph_cdc_arvalid = `SMC_PERIPH.axil_i2c_req_periph_clk.ar_valid;
    assign tb_periph_cdc_arready = `SMC_PERIPH.axil_i2c_resp_periph_clk.ar_ready;
    assign tb_periph_cdc_rvalid  = `SMC_PERIPH.axil_i2c_resp_periph_clk.r_valid;
    assign tb_efuse_bank_awvalid = u_dut.u_smc.efuse_bank_ctrl_req_o.aw_valid;
    assign tb_efuse_bank_wvalid  = u_dut.u_smc.efuse_bank_ctrl_req_o.w_valid;
    assign tb_efuse_bank_arvalid = u_dut.u_smc.efuse_bank_ctrl_req_o.ar_valid;
    assign tb_efuse_bank_bvalid  = u_dut.u_smc.efuse_bank_ctrl_resp_i.b_valid;
    assign tb_efuse_bank_rvalid  = u_dut.u_smc.efuse_bank_ctrl_resp_i.r_valid;
    assign tb_efuse_shim_cmd_valid =
        `SMC_PERIPH.u_smc_efuse_wrapper.efuse_shim_command_req_o.valid;
    assign tb_efuse_shim_resp_valid =
        `SMC_PERIPH.u_smc_efuse_wrapper.efuse_shim_command_resp_i.valid;
    assign tb_efuse_shim_resp_status =
        `SMC_PERIPH.u_smc_efuse_wrapper.efuse_shim_command_resp_i.status;
    assign tb_efuse_locks = shadow_regs.locks.harness_locks;
    `define SMC_MBX0 u_dut.u_smc.u_smc_base.u_internal_regs.u_smc_axil_mailbox.gen_mailbox[0].u_axi_lite_mailbox
    assign tb_mbx0_full  = `SMC_MBX0.mbox_full;
    assign tb_mbx0_empty = `SMC_MBX0.mbox_empty;
    `undef SMC_MBX0
    // The live OCTS count and the timer's own pulse ports on either side of the padring.
    assign tb_octs_timer_count = `SMC_PERIPH.u_system_timer_octs.timer_count_o;
    assign tb_octs_core_sync_load_out = `SMC_PERIPH.timer_sync_load_primary;
    assign tb_octs_core_credit_out    = `SMC_PERIPH.timer_cnt_credit_primary;
    assign tb_octs_core_sync_load_in  = `SMC_PERIPH.timer_sync_load_secondary;
    assign tb_octs_core_credit_in     = `SMC_PERIPH.timer_cnt_credit_secondary;
    `undef SMC_PERIPH

    // TB glue: pulse tb_dfd_fault_inject to latch a deterministic token. This
    // is NOT smc_dfd_wrap / hw/ip/dfd coverage.
    // Hart0 PC can be X before CPU bring-up, so do not sample hierarchical PC
    // into the public capture port (cocotb cannot int() X).
    always_ff @(posedge clk_smc or negedge rst_cold_n_int) begin
        if (!rst_cold_n_int) begin
            tb_dbs_capture_valid <= 1'b0;
            tb_dbs_capture_data  <= '0;
        end else if (tb_dfd_fault_inject) begin
            tb_dbs_capture_valid <= 1'b1;
            tb_dbs_capture_data  <= 32'hDB5C_AFE1;  // TB token, not DUT DFD
        end
    end

    // ------------------------------------------------------------------
    // Elaboration aliases (additive; see header comment).
    // ------------------------------------------------------------------
    assign dut_present_o = 1'b1;
    assign powergood_o    = powergood_stable_o;
    assign rst_cold_n_o   = rst_cold_stable_ref_clk_no;
    assign smc_reset_n_o  = rst_primary_smc_clk_no;
    assign smc_scratch_0_o =
        u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.scratch_reg[0];
    assign smc_test_pass_o = (smc_scratch_0_o == SmcTestPass);
    assign smc_test_fail_o = (smc_scratch_0_o == SmcTestFail);
    assign output_axi_write_count_o = tb_output_axi_write_count;
    assign output_axi_read_count_o  = tb_output_axi_read_count;

    // ------------------------------------------------------------------
    // Functional coverage (SMC_FCOV.adoc): shared by both tb shapes. Each
    // module carries cover-property points -- which land in the `user`
    // metric family under --coverage-user -- and most also carry
    // covergroups. Every port below is a smc_tb_signal_list.svh signal, so no
    // hierarchical reference and no smc_public_scope.vlt change is needed.
    //
    // Single-instance body only: the SMC_DUAL port surface is narrower and
    // does not carry these observables.
    // ------------------------------------------------------------------
    smc_reset_fcov #(
        .CPU_CLUSTER_COUNT ($bits(tb_ndmreset_request))
    ) u_smc_reset_fcov (
        .clk_ref_i                   (clk_ref),
        .clk_smc_i                   (clk_smc),
        .powergood_i                 (powergood_i),
        .rst_cold_ni                 (rst_cold_ni),
        .rst_cool_ni                 (rst_cool_ni),
        .sep_wdt_reset_ni            (tb_sep_wdt_reset_n),
        .isolate_sequence_trigger_i         (tb_isolate_sequence_trigger),
        .ndmreset_request_i          (tb_ndmreset_request),
        .powergood_stable_i          (powergood_stable_o),
        .rst_cold_stable_ref_clk_ni  (rst_cold_stable_ref_clk_no),
        .rst_primary_ref_clk_ni      (rst_primary_ref_clk_no),
        .rst_primary_smc_clk_ni      (rst_primary_smc_clk_no),
        .rst_wdt_smc_clk_ni          (rst_wdt_smc_clk_no),
        .rst_warm_smc_clk_ni         (tb_rst_warm_smc_clk_n),
        .rst_cool_from_flr_ni        (tb_rst_cool_from_flr),
        .fuse_reset_ni               (tb_fuse_reset_n),
        .ss0_warm_reset_ni           (tb_ss0_warm_reset_n),
        .ndmreset_process_i          (tb_ndmreset_process),
        .ndmreset_irq_i              (tb_ndmreset_irq),
        .sync_irq_i                  (tb_sync_irq),
        .gpio_irq_any_i              (tb_gpio_irq_any),
        .uart_irq_any_i              (tb_uart_irq_any),
        .sep_awvalid_i               (s_axi_awvalid),
        .sep_awready_i               (s_axi_awready),
        .sep_awaddr_i                (s_axi_awaddr),
        .sep_wvalid_i                (s_axi_wvalid),
        .sep_wready_i                (s_axi_wready),
        .sep_wlast_i                 (s_axi_wlast),
        .sep_wdata_i                 (s_axi_wdata),
        .sep_bvalid_i                (s_axi_bvalid),
        .sep_bready_i                (s_axi_bready),
        .sep_bresp_i                 (s_axi_bresp),
        .sep_arvalid_i               (s_axi_arvalid),
        .sep_arready_i               (s_axi_arready),
        .sep_araddr_i                (s_axi_araddr),
        .sep_rvalid_i                (s_axi_rvalid),
        .sep_rready_i                (s_axi_rready),
        .sep_rlast_i                 (s_axi_rlast),
        .sep_rresp_i                 (s_axi_rresp),
        .sep_rdata_i                 (s_axi_rdata),
        .dma_busy_i                  (tb_dma_busy),
        .zeroer_busy_i               (tb_zeroer_busy),
        .out_awvalid_i               (u_output_axi_if.awvalid),
        .out_awready_i               (u_output_axi_if.awready),
        .out_wvalid_i                (u_output_axi_if.wvalid),
        .out_wready_i                (u_output_axi_if.wready),
        .out_wlast_i                 (u_output_axi_if.wlast),
        .out_bvalid_i                (u_output_axi_if.bvalid),
        .out_bready_i                (u_output_axi_if.bready),
        .out_arvalid_i               (u_output_axi_if.arvalid),
        .out_arready_i               (u_output_axi_if.arready),
        .out_rvalid_i                (u_output_axi_if.rvalid),
        .out_rready_i                (u_output_axi_if.rready),
        .out_rlast_i                 (u_output_axi_if.rlast),
        .fcov_gate_i                 (tb_fcov_gate)
    );

    smc_clk_fcov u_smc_clk_fcov (
        .clk_ref_i                (clk_ref),
        .clk_smc_i                (clk_smc),
        .clk_periph_i             (clk_periph),
        .rst_cold_ni              (rst_cold_n_int),
        .test_en_i                (tb_test_en_i),
        .i2c_cg_en_i              (tb_i2c_cg_en),
        .dma_cg_en_i              (tb_dma_cg_en),
        .dma_gated_clk_i          (tb_dma_gated_clk),
        .dma_busy_i               (tb_dma_busy),
        .dma_frontend_busy_i      (tb_dma_frontend_busy),
        .dma_backend_busy_i       (tb_dma_backend_busy),
        .dma_gater_busy_i         (tb_dma_gater_busy),
        .zeroer_cg_en_i           (tb_zeroer_cg_en),
        .zeroer_gated_axi_clk_i   (tb_zeroer_gated_axi_clk),
        .zeroer_gated_reg_clk_i   (tb_zeroer_gated_reg_clk),
        .zeroer_busy_i            (tb_zeroer_busy),
        .zeroer_bus_active_i      (tb_zeroer_bus_active),
        .telemetry_atvalid_i      (tb_telemetry0_atvalid),
        .telemetry_atready_i      (tb_telemetry0_atready),
        .telemetry_atdata_i       (tb_telemetry0_atdata)
    );

    smc_periph_fcov #(
        .GPIO_WIDTH (smc_pkg::NumGpioWraps)
    ) u_smc_periph_fcov (
        .clk_periph_i                (clk_periph),
        .clk_smc_i                   (clk_smc),
        .rst_cold_ni                 (rst_cold_n_int),
        .i2c0_scl_i                  (tb_i2c0_scl),
        .i2c0_sda_i                  (tb_i2c0_sda),
        .i2c0_scl_dut_low_i          (tb_i2c0_scl_dut_low),
        .i2c0_sda_dut_low_i          (tb_i2c0_sda_dut_low),
        .i2c0_scl_ext_low_i          (tb_i2c0_scl_ext_low),
        .i2c0_sda_ext_low_i          (tb_i2c0_sda_ext_low),
        .i2c0_scl_sense_i            (tb_i2c0_scl_i),
        .i2c0_sda_sense_i            (tb_i2c0_sda_i),
        .i2c0_enable_i               (tb_i2c0_enable),
        .i2c0_smbalert_i             (tb_i2c0_smbalert),
        .i3c0_scl_i                  (tb_i3c0_scl),
        .i3c0_sda_i                  (tb_i3c0_sda),
        .i3c0_scl_dut_low_i          (tb_i3c0_scl_dut_low),
        .i3c0_sda_dut_low_i          (tb_i3c0_sda_dut_low),
        .gpio_core2pad_any_i         (tb_gpio_core2pad_any),
        .gpio_core2pad_en_any_i      (tb_gpio_core2pad_en_any),
        .gpio_pad2core_en_any_i      (tb_gpio_pad2core_en_any),
        .core2pad_i                  (tb_core2pad_o),
        .core2pad_en_i               (tb_core2pad_en_o),
        .lsio_select_i               (tb_lsio_interface_select),
        .gpio_pad57_i                (tb_gpio_pad57),
        .sync_irq_i                  (tb_sync_irq),
        .gpio_irq_any_i              (tb_gpio_irq_any),
        .uart_irq_any_i              (tb_uart_irq_any),
        .mailbox_irq_any_i           (tb_mailbox_irq_any),
        .avsbus_irq_i                (tb_avsbus_irq),
        .telemetry_irq_any_i         (tb_telemetry_irq_any),
        .temp_interrupt_irq_i        (tb_temp_interrupt_irq),
        .efuse_locked_access_irq_i   (tb_efuse_locked_access_irq),
        .axi_hang_irq_i              (tb_axi_hang_irq),
        .axi_hang_irq_sys_i          (tb_axi_hang_irq_sys),
        .axi_hang_irq_sep_i          (tb_axi_hang_irq_sep),
        .axi_hang_irq_data_i         (tb_axi_hang_irq_data),
        .axi_hang_irq_periph30_i     (tb_axi_hang_irq_periph30),
        .axi_hang_irq_plic_src_i     (tb_axi_hang_irq_plic_src),
        .ext_interrupt_0_sync_i      (tb_ext_interrupt_0_sync),
        .cdc_awvalid_i               (tb_periph_cdc_awvalid),
        .cdc_awready_i               (tb_periph_cdc_awready),
        .cdc_wvalid_i                (tb_periph_cdc_wvalid),
        .cdc_bvalid_i                (tb_periph_cdc_bvalid),
        .cdc_arvalid_i               (tb_periph_cdc_arvalid),
        .cdc_arready_i               (tb_periph_cdc_arready),
        .cdc_rvalid_i                (tb_periph_cdc_rvalid),
        .mbx0_full_i                 (tb_mbx0_full),
        .mbx0_empty_i                (tb_mbx0_empty),
        .mailbox_interrupts_i        (tb_mailbox_interrupts),
        .telem_atvalid_i             (tb_telem_atvalid),
        .telem_atready_i             (tb_telem_atready),
        .telem_atid0_i               (tb_telem_atid0),
        .telem_atid1_i               (tb_telem_atid1),
        .telem_atid2_i               (tb_telem_atid2),
        .uart_tx_i                   (tb_uart_tx),
        .i2c_host_enable_i           (tb_i2c_host_enable),
        .i2c_target_enable_i         (tb_i2c_target_enable),
        .clk_ref_i                   (clk_ref),
        .timer_count_i               (timer_count)
    );

    smc_int_fcov #(
        .CPU_INTERRUPT_COUNT (smc_4core_cpu_pkg::NumCpuInterrupts),
        .EXT_INTERRUPT_COUNT (smc_4core_cpu_pkg::NumExtInterrupts),
        .CPU_CLUSTER_COUNT   ($bits(tb_ndmreset_request))
    ) u_smc_int_fcov (
        .clk_smc_i                 (clk_smc),
        .rst_cold_ni               (rst_cold_n_int),
        .cpu_interrupts_i          (tb_cpu_interrupts),
        .hang_sys_i                (tb_axi_hang_irq_sys),
        .hang_sep_i                (tb_axi_hang_irq_sep),
        .hang_data_i               (tb_axi_hang_irq_data),
        .plic_pending_low_i        (tb_plic_pending_low),
        .plic_pending_324_i        (tb_plic_pending_324),
        .plic_claim0_i             (tb_plic_claim0),
        .plic_maxdev0_i            (tb_plic_maxdev0),
        .plic_threshold0_i         (tb_plic_threshold0),
        .plic_enables0_i           (tb_plic_enables0_w0),
        .plic_meip_i               (tb_plic_meip),
        .ndmreset_request_i        (tb_ndmreset_request),
        .ndmreset_request_sync_i   (tb_ndmreset_request_sync),
        .sync_irq_i                (tb_sync_irq)
    );

    smc_dma_fcov u_smc_dma_fcov (
        .clk_smc_i             (clk_smc),
        .rst_cold_ni           (rst_cold_n_int),
        .next_id_re_i          (tb_dma_next_id_re),
        .next_id_i             (tb_dma_next_id),
        .status0_i             (tb_dma_status0),
        .done_id_i             (tb_dma_done_id),
        .done_id_re_i          (tb_dma_done_id_re),
        .src_addr_i            (tb_dma_src_addr),
        .dst_addr_i            (tb_dma_dst_addr),
        .length_i              (tb_dma_length),
        .reps_i                (tb_dma_reps),
        .sep_awvalid_i         (s_axi_awvalid),
        .sep_awready_i         (s_axi_awready),
        .sep_awaddr_i          (s_axi_awaddr),
        .sep_wvalid_i          (s_axi_wvalid),
        .sep_wready_i          (s_axi_wready),
        .sep_wlast_i           (s_axi_wlast),
        .sep_wdata_i           (s_axi_wdata),
        .sep_wstrb_i           (s_axi_wstrb),
        .sep_bvalid_i          (s_axi_bvalid),
        .sep_bready_i          (s_axi_bready),
        .sep_bresp_i           (s_axi_bresp),
        .fcov_gate_i           (tb_fcov_gate),
        .fe_req_valid_i        (tb_dma_fe_req_valid),
        .fe_req_ready_i        (tb_dma_fe_req_ready),
        .trans_complete_i      (tb_dma_trans_complete),
        .mst_awvalid_i         (tb_dma_mst_awvalid),
        .mst_awready_i         (tb_dma_mst_awready),
        .mst_awaddr_i          (tb_dma_mst_awaddr),
        .mst_awlen_i           (tb_dma_mst_awlen),
        .mst_wvalid_i          (tb_dma_mst_wvalid),
        .mst_wready_i          (tb_dma_mst_wready),
        .mst_wlast_i           (tb_dma_mst_wlast),
        .mst_wstrb_i           (tb_dma_mst_wstrb),
        .cg_en_i               (tb_dma_cg_en),
        .gated_clk_i           (tb_dma_gated_clk),
        .frontend_gated_clk_i  (tb_dma_frontend_gated_clk),
        .frontend_wakeup_i     (tb_dma_frontend_wakeup),
        .backend_busy_i        (tb_dma_backend_busy)
    );

    smc_zeroer_fcov u_smc_zeroer_fcov (
        .clk_smc_i               (clk_smc),
        .rst_cold_ni             (rst_cold_n_int),
        .rst_primary_smc_clk_ni  (rst_primary_smc_clk_no),
        .dest_addr_i             (tb_zeroer_dest_addr),
        .size_i                  (tb_zeroer_size),
        .strb_dest_i             (tb_zeroer_strb_dest),
        .strb_size_i             (tb_zeroer_strb_size),
        .req_is_wr_i             (tb_zeroer_req_is_wr),
        .trigger_i               (tb_zeroer_trigger),
        .status_read_i           (tb_zeroer_status_read),
        .state_i                 (tb_zeroer_state),
        .busy_i                  (tb_zeroer_busy),
        .intp_i                  (tb_zeroer_intp),
        .outstanding_i           (tb_zeroer_outstanding),
        .awvalid_i               (tb_zeroer_awvalid),
        .awready_i               (tb_zeroer_awready),
        .awaddr_i                (tb_zeroer_awaddr),
        .awlen_i                 (tb_zeroer_awlen),
        .wvalid_i                (tb_zeroer_wvalid),
        .wready_i                (tb_zeroer_wready),
        .wlast_i                 (tb_zeroer_wlast),
        .wstrb_i                 (tb_zeroer_wstrb),
        .wdata_i                 (tb_zeroer_wdata),
        .bvalid_i                (tb_zeroer_bvalid),
        .disable_cg_i            (tb_zeroer_disable_cg),
        .axi_clk_enable_i        (tb_zeroer_axi_clk_enable),
        .gated_axi_clk_i         (tb_zeroer_gated_axi_clk),
        .gated_reg_clk_i         (tb_zeroer_gated_reg_clk),
        .bus_active_i            (tb_zeroer_bus_active)
    );

    smc_iso_fcov u_smc_iso_fcov (
        .clk_smc_i                 (clk_smc),
        .clk_ref_i                 (clk_ref),
        .powergood_i               (powergood_i),
        .isolate_req_i             (tb_isolate_req_o),
        .isolate_req_reg_i         (tb_isolate_req_reg),
        .isolate_req_smcen_reg_i   (tb_isolate_req_smcen_reg),
        .isolate_req_smc_reg_i     (tb_isolate_req_smc_reg),
        .isolate_sequence_trigger_i       (tb_isolate_sequence_trigger),
        .flr_sync_ref_i            (tb_flr_sync_ref),
        .flr_posedge_ref_i         (tb_flr_posedge_ref),
        .flr_counter_state_i       (tb_flr_counter_state),
        .isolate_req_ack_sync_ref_i(tb_iso_ack_sync_ref),
        .isolate_req_smcen_ref_i   (tb_iso_smcen_ref),
        .flr_counter_expire_i      (tb_flr_counter_expire),
        .flr_hold_count_nonzero_i  (tb_flr_hold_count_nonzero),
        .rst_cool_from_flr_ni      (tb_rst_cool_from_flr),
        .cool_reset_cause_i        (tb_cool_reset_cause),
        .rst_cool_ni               (rst_cool_ni),
        .rst_primary_smc_clk_ni    (rst_primary_smc_clk_no),
        .rst_warm_smc_clk_ni       (tb_rst_warm_smc_clk_n),
        .sep_wdt_reset_ni          (tb_sep_wdt_reset_n),
        .wdt_first_timeout_i       (tb_wdt_first_timeout),
        .wdt_second_timeout_i      (tb_wdt_second_timeout)
    );

    smc_filt_fcov u_smc_filt_fcov (
        .clk_smc_i              (clk_smc),
        .rst_cold_ni            (rst_cold_n_int),
        .gpio_awvalid_i         (tb_gpio0_awvalid),
        .gpio_arvalid_i         (tb_gpio0_arvalid),
        .gpio_awprot_i          (tb_gpio0_awprot),
        .gpio_arprot_i          (tb_gpio0_arprot),
        .gpio_awprot_req_i      (tb_gpio0_awprot_req),
        .gpio_arprot_req_i      (tb_gpio0_arprot_req),
        .gpio_wr_filter_en_i    (tb_gpio0_wr_filter_en),
        .gpio_rd_filter_en_i    (tb_gpio0_rd_filter_en),
        .jtag_awvalid_i         (jtag_axi_awvalid),
        .jtag_arvalid_i         (jtag_axi_arvalid),
        .remap_jtag_aw_hit_i    (tb_remap_jtag_aw_hit),
        .remap_jtag_ar_hit_i    (tb_remap_jtag_ar_hit),
        .inb_write_hit_i        (tb_inb_write_hit),
        .inb_read_hit_i         (tb_inb_read_hit),
        .inb_isolate_write_i    (tb_inb_isolate_write),
        .inb_isolate_read_i     (tb_inb_isolate_read),
        .sep_awvalid_i          (s_axi_awvalid),
        .sep_awready_i          (s_axi_awready),
        .sep_awaddr_i           (s_axi_awaddr),
        .sep_wvalid_i           (s_axi_wvalid),
        .sep_wready_i           (s_axi_wready),
        .sep_wlast_i            (s_axi_wlast),
        .sep_wdata_i            (s_axi_wdata),
        .sep_wstrb_i            (s_axi_wstrb),
        .sep_bvalid_i           (s_axi_bvalid),
        .sep_bready_i           (s_axi_bready),
        .sep_bresp_i            (s_axi_bresp),
        .sys_awvalid_i          (sys_axi_awvalid),
        .sys_awready_i          (sys_axi_awready),
        .sys_awaddr_i           (sys_axi_awaddr),
        .sys_awlen_i            (sys_axi_awlen),
        .sys_awprot_i           (sys_axi_awprot),
        .sys_awuser_i           (sys_axi_awuser),
        .sys_arvalid_i          (sys_axi_arvalid),
        .sys_arready_i          (sys_axi_arready),
        .sys_araddr_i           (sys_axi_araddr),
        .sys_arlen_i            (sys_axi_arlen),
        .sys_arprot_i           (sys_axi_arprot),
        .sys_aruser_i           (sys_axi_aruser),
        .sys_bvalid_i           (sys_axi_bvalid),
        .sys_bready_i           (sys_axi_bready),
        .sys_bresp_i            (sys_axi_bresp),
        .sys_rvalid_i           (sys_axi_rvalid),
        .sys_rready_i           (sys_axi_rready),
        .sys_rlast_i            (sys_axi_rlast),
        .sys_rresp_i            (sys_axi_rresp),
        .jtag_awready_i         (jtag_axi_awready),
        .jtag_awaddr_i          (jtag_axi_awaddr),
        .jtag_awlen_i           (jtag_axi_awlen),
        .jtag_awprot_i          (jtag_axi_awprot),
        .jtag_awuser_i          (jtag_axi_awuser),
        .jtag_arready_i         (jtag_axi_arready),
        .jtag_araddr_i          (jtag_axi_araddr),
        .jtag_arlen_i           (jtag_axi_arlen),
        .jtag_arprot_i          (jtag_axi_arprot),
        .jtag_aruser_i          (jtag_axi_aruser),
        .jtag_bvalid_i          (jtag_axi_bvalid),
        .jtag_bready_i          (jtag_axi_bready),
        .jtag_bresp_i           (jtag_axi_bresp),
        .jtag_rvalid_i          (jtag_axi_rvalid),
        .jtag_rready_i          (jtag_axi_rready),
        .jtag_rlast_i           (jtag_axi_rlast),
        .jtag_rresp_i           (jtag_axi_rresp),
        .jtag_awcache_i         (jtag_axi_awcache),
        .jtag_arcache_i         (jtag_axi_arcache),
        .sep_arvalid_i          (s_axi_arvalid),
        .sep_arready_i          (s_axi_arready),
        .sep_araddr_i           (s_axi_araddr),
        .sep_rvalid_i           (s_axi_rvalid),
        .sep_rready_i           (s_axi_rready),
        .sep_rlast_i            (s_axi_rlast),
        .sep_rresp_i            (s_axi_rresp),
        .out_awvalid_i          (tb_output_axi_awvalid),
        .out_awready_i          (tb_output_axi_awready),
        .out_awaddr_i           (tb_output_axi_awaddr),
        .out_awlen_i            (u_output_axi_if.awlen),
        .out_awprot_i           (u_output_axi_if.awprot),
        .out_awcache_i          (u_output_axi_if.awcache),
        .out_arvalid_i          (tb_output_axi_arvalid),
        .out_arready_i          (tb_output_axi_arready),
        .out_araddr_i           (tb_output_axi_araddr),
        .out_arlen_i            (u_output_axi_if.arlen),
        .out_arprot_i           (u_output_axi_if.arprot),
        .out_arcache_i          (u_output_axi_if.arcache),
        .fcov_gate_i            (tb_fcov_gate)
    );

    smc_fabric_fcov u_smc_fabric_fcov (
        .clk_smc_i                  (clk_smc),
        .rst_cold_ni                (rst_cold_n_int),

        .axil_dtp_csr_active_i      (tb_axil_dtp_csr_active),
        .axil_external_active_i     (tb_axil_external_active),
        .axil_efuse_bank_active_i   (tb_axil_efuse_bank_active),
        .axil_any_master_active_i   (tb_axil_any_master_active),

        .sep_awvalid_i              (s_axi_awvalid),
        .sep_awready_i              (s_axi_awready),
        .sep_awlen_i                (s_axi_awlen),
        .sep_awsize_i               (s_axi_awsize),
        .sep_awburst_i              (s_axi_awburst),
        .sep_wvalid_i               (s_axi_wvalid),
        .sep_wready_i               (s_axi_wready),
        .sep_wlast_i                (s_axi_wlast),
        .sep_wstrb_i                (s_axi_wstrb),
        .sep_wdata_i                (s_axi_wdata),
        .sep_bvalid_i               (s_axi_bvalid),
        .sep_bready_i               (s_axi_bready),
        .sep_bresp_i                (s_axi_bresp),
        .sep_arvalid_i              (s_axi_arvalid),
        .sep_arready_i              (s_axi_arready),
        .sep_arlen_i                (s_axi_arlen),
        .sep_arsize_i               (s_axi_arsize),
        .sep_rvalid_i               (s_axi_rvalid),
        .sep_rready_i               (s_axi_rready),
        .sep_rlast_i                (s_axi_rlast),
        .sep_rresp_i                (s_axi_rresp),
        .sep_r_hold_i               (tb_sep_axi_r_hold),
        .sep_r_raw_valid_i          (tb_sep_axi_r_raw_valid),
        .sep_awaddr_i               (s_axi_awaddr),
        .sep_araddr_i               (s_axi_araddr),
        .sep_awid_i                 (s_axi_awid),
        .sep_arid_i                 (s_axi_arid),
        .sep_bid_i                  (s_axi_bid),
        .sep_rid_i                  (s_axi_rid),

        .sys_awvalid_i              (sys_axi_awvalid),
        .sys_awready_i              (sys_axi_awready),
        .sys_awlen_i                (sys_axi_awlen),
        .sys_wvalid_i               (sys_axi_wvalid),
        .sys_wready_i               (sys_axi_wready),
        .sys_wlast_i                (sys_axi_wlast),
        .sys_bvalid_i               (sys_axi_bvalid),
        .sys_bready_i               (sys_axi_bready),
        .sys_bresp_i                (sys_axi_bresp),
        .sys_arvalid_i              (sys_axi_arvalid),
        .sys_arready_i              (sys_axi_arready),
        .sys_arlen_i                (sys_axi_arlen),
        .sys_rvalid_i               (sys_axi_rvalid),
        .sys_rready_i               (sys_axi_rready),
        .sys_rlast_i                (sys_axi_rlast),
        .sys_rresp_i                (sys_axi_rresp),
        .sys_r_hold_i               (tb_sys_axi_r_hold),
        .sys_r_raw_valid_i          (tb_sys_axi_r_raw_valid),

        .jtag_awvalid_i             (jtag_axi_awvalid),
        .jtag_awready_i             (jtag_axi_awready),
        .jtag_awlen_i               (jtag_axi_awlen),
        .jtag_wvalid_i              (jtag_axi_wvalid),
        .jtag_wready_i              (jtag_axi_wready),
        .jtag_wlast_i               (jtag_axi_wlast),
        .jtag_bvalid_i              (jtag_axi_bvalid),
        .jtag_bready_i              (jtag_axi_bready),
        .jtag_bresp_i               (jtag_axi_bresp),
        .jtag_arvalid_i             (jtag_axi_arvalid),
        .jtag_arready_i             (jtag_axi_arready),
        .jtag_arlen_i               (jtag_axi_arlen),
        .jtag_rvalid_i              (jtag_axi_rvalid),
        .jtag_rready_i              (jtag_axi_rready),
        .jtag_rlast_i               (jtag_axi_rlast),
        .jtag_rresp_i               (jtag_axi_rresp),
        .jtag_awaddr_i              (jtag_axi_awaddr),
        .jtag_araddr_i              (jtag_axi_araddr),
        .jtag_awid_i                (jtag_axi_awid),
        .jtag_arid_i                (jtag_axi_arid),
        .jtag_bid_i                 (jtag_axi_bid),
        .jtag_rid_i                 (jtag_axi_rid),

        .ej_awvalid_i               (ej_axi_awvalid),
        .ej_awready_i               (ej_axi_awready),
        .ej_wvalid_i                (ej_axi_wvalid),
        .ej_wready_i                (ej_axi_wready),
        .ej_bvalid_i                (ej_axi_bvalid),
        .ej_bready_i                (ej_axi_bready),
        .ej_bresp_i                 (ej_axi_bresp),
        .ej_arvalid_i               (ej_axi_arvalid),
        .ej_arready_i               (ej_axi_arready),
        .ej_rvalid_i                (ej_axi_rvalid),
        .ej_rready_i                (ej_axi_rready),
        .ej_rresp_i                 (ej_axi_rresp),

        .out_awvalid_i              (tb_output_axi_awvalid),
        .out_awready_i              (tb_output_axi_awready),
        .out_wvalid_i               (tb_output_axi_wvalid),
        .out_wready_i               (tb_output_axi_wready),
        .out_bvalid_i               (tb_output_axi_bvalid),
        .out_bready_i               (tb_output_axi_bready),
        .out_bresp_i                (tb_output_axi_bresp),
        .out_arvalid_i              (tb_output_axi_arvalid),
        .out_arready_i              (tb_output_axi_arready),
        .out_rvalid_i               (tb_output_axi_rvalid),
        .out_rready_i               (tb_output_axi_rready),
        .out_rresp_i                (tb_output_axi_rresp),
        .out_resp_hold_i            (tb_output_axi_resp_hold),
        .out_write_count_i          (tb_output_axi_write_count),
        .out_read_count_i           (tb_output_axi_read_count),
        .out_awaddr_i               (tb_output_axi_awaddr),
        .out_araddr_i               (tb_output_axi_araddr),
        .out_awid_i                 (u_output_axi_if.awid),
        .out_arid_i                 (u_output_axi_if.arid),
        .out_bid_i                  (u_output_axi_if.bid),
        .out_rid_i                  (u_output_axi_if.rid),
        .out_awlen_i                (u_output_axi_if.awlen),
        .out_awsize_i               (u_output_axi_if.awsize),
        .out_arlen_i                (u_output_axi_if.arlen),
        .out_arsize_i               (u_output_axi_if.arsize),
        .out_rlast_i                (u_output_axi_if.rlast),
        .dma_busy_i                 (tb_dma_busy),
        .zeroer_busy_i              (tb_zeroer_busy),
        .rst_primary_ni             (rst_primary_smc_clk_no),
        .fcov_gate_i                (tb_fcov_gate)
    );

    // Spec-derived P0 coverage: address map over SEP_IN, reset sequencing,
    // clock domains, CPU/boot, GPIO pads and eFuse/lifecycle. Same port rule
    // as above: tb signals and smc_wrapper boundary ports only.
    smc_map_fcov u_smc_map_fcov (
        .clk_smc_i      (clk_smc),
        .rst_cold_ni    (rst_cold_n_int),
        .sep_awvalid_i  (s_axi_awvalid),
        .sep_awready_i  (s_axi_awready),
        .sep_awaddr_i   (s_axi_awaddr),
        .sep_wvalid_i   (s_axi_wvalid),
        .sep_wready_i   (s_axi_wready),
        .sep_wlast_i    (s_axi_wlast),
        .sep_wdata_i    (s_axi_wdata),
        .sep_bvalid_i   (s_axi_bvalid),
        .sep_bready_i   (s_axi_bready),
        .sep_bresp_i    (s_axi_bresp),
        .sep_arvalid_i  (s_axi_arvalid),
        .sep_arready_i  (s_axi_arready),
        .sep_araddr_i   (s_axi_araddr),
        .sep_rvalid_i   (s_axi_rvalid),
        .sep_rready_i   (s_axi_rready),
        .sep_rlast_i    (s_axi_rlast),
        .sep_rresp_i    (s_axi_rresp),
        .sep_rdata_i    (s_axi_rdata),
        .sys_bvalid_i   (sys_axi_bvalid),
        .sys_bready_i   (sys_axi_bready),
        .sys_rvalid_i   (sys_axi_rvalid),
        .sys_rready_i   (sys_axi_rready),
        .sys_rlast_i    (sys_axi_rlast),
        .jtag_awvalid_i (jtag_axi_awvalid),
        .jtag_awready_i (jtag_axi_awready),
        .jtag_awaddr_i  (jtag_axi_awaddr),
        .jtag_arvalid_i (jtag_axi_arvalid),
        .jtag_arready_i (jtag_axi_arready),
        .jtag_araddr_i  (jtag_axi_araddr),
        .jtag_bresp_i   (jtag_axi_bresp),
        .jtag_rresp_i   (jtag_axi_rresp),
        .jtag_bvalid_i  (jtag_axi_bvalid),
        .jtag_bready_i  (jtag_axi_bready),
        .jtag_rvalid_i  (jtag_axi_rvalid),
        .jtag_rready_i  (jtag_axi_rready),
        .jtag_rlast_i   (jtag_axi_rlast),
        .lc_state_i     (tb_lc_state),
        .dm_a_valid_i   (tb_dm_sba_a_valid),
        .dm_a_ready_i   (tb_dm_sba_a_ready),
        .dm_a_opcode_i  (tb_dm_sba_a_opcode),
        .dm_a_source_i  (tb_dm_sba_a_source),
        .dm_a_address_i (tb_dm_sba_a_address),
        .dm_a_data_i    (tb_dm_sba_a_data),
        .dm_a_mask_i    (tb_dm_sba_a_mask),
        .dm_d_valid_i   (tb_dm_sba_d_valid),
        .dm_d_ready_i   (tb_dm_sba_d_ready),
        .dm_d_source_i  (tb_dm_sba_d_source),
        .dm_d_denied_i  (tb_dm_sba_d_denied),
        .dm_d_corrupt_i (tb_dm_sba_d_corrupt),
        .dm_d_data_i    (tb_dm_sba_d_data),
        .ext_active_i   (tb_axil_external_active)
    );

    // The memory-map row-response covergroup: SEP_IN and SYS_IN completions
    // past a unit's decoded extent, between apertures or outside both inbound
    // apertures, inside the owning leaf's graded window. Same port rule.
    smc_map_row_fcov u_smc_map_row_fcov (
        .clk_smc_i      (clk_smc),
        .rst_cold_ni    (rst_cold_n_int),
        .sep_awvalid_i  (s_axi_awvalid),
        .sep_awready_i  (s_axi_awready),
        .sep_awaddr_i   (s_axi_awaddr),
        .sep_awsize_i   (s_axi_awsize),
        .sep_wvalid_i   (s_axi_wvalid),
        .sep_wready_i   (s_axi_wready),
        .sep_wlast_i    (s_axi_wlast),
        .sep_wdata_i    (s_axi_wdata),
        .sep_wstrb_i    (s_axi_wstrb),
        .sep_bvalid_i   (s_axi_bvalid),
        .sep_bready_i   (s_axi_bready),
        .sep_bresp_i    (s_axi_bresp),
        .sep_arvalid_i  (s_axi_arvalid),
        .sep_arready_i  (s_axi_arready),
        .sep_araddr_i   (s_axi_araddr),
        .sep_arsize_i   (s_axi_arsize),
        .sep_rvalid_i   (s_axi_rvalid),
        .sep_rready_i   (s_axi_rready),
        .sep_rlast_i    (s_axi_rlast),
        .sep_rresp_i    (s_axi_rresp),
        .sep_rdata_i    (s_axi_rdata),
        .sys_awvalid_i  (sys_axi_awvalid),
        .sys_awready_i  (sys_axi_awready),
        .sys_awaddr_i   (sys_axi_awaddr),
        .sys_awsize_i   (sys_axi_awsize),
        .sys_bvalid_i   (sys_axi_bvalid),
        .sys_bready_i   (sys_axi_bready),
        .sys_bresp_i    (sys_axi_bresp),
        .sys_arvalid_i  (sys_axi_arvalid),
        .sys_arready_i  (sys_axi_arready),
        .sys_araddr_i   (sys_axi_araddr),
        .sys_arsize_i   (sys_axi_arsize),
        .sys_rvalid_i   (sys_axi_rvalid),
        .sys_rready_i   (sys_axi_rready),
        .sys_rlast_i    (sys_axi_rlast),
        .sys_rresp_i    (sys_axi_rresp),
        .sys_rdata_i    (sys_axi_rdata),
        .region_size_i  (smc_region_size),
        .i2c_cg_en_i    (tb_i2c_cg_en),
        .fcov_gate_i    (tb_fcov_gate)
    );

    smc_rst_seq_fcov u_smc_rst_seq_fcov (
        .clk_ref_i                  (clk_ref),
        .clk_smc_i                  (clk_smc),
        .clk_periph_i               (clk_periph),
        .powergood_i                (powergood_i),
        .rst_cold_ni                (rst_cold_ni),
        .ext_boot_seq_done_i        (ext_boot_seq_done),
        .rst_telemetry_ni           (rst_telemetry_n_tb),
        .powergood_stable_i         (powergood_stable_o),
        .rst_cold_stable_ref_clk_ni (rst_cold_stable_ref_clk_no),
        .rst_primary_smc_clk_ni     (rst_primary_smc_clk_no),
        .rst_primary_periph_clk_ni  (rst_primary_periph_clk_n),
        .rst_warm_smc_clk_ni        (tb_rst_warm_smc_clk_n),
        .fuse_sense_done_i          (smc_fuse_sense_done_o),
        .fuse_reset_ni              (tb_fuse_reset_n),
        .cpu_core_reset_ni          (tb_cpu_core_reset_n),
        .sep_awready_i              (s_axi_awready),
        .sep_arready_i              (s_axi_arready),
        .region_size_i              (smc_region_size),
        .scratch_0_i                (smc_scratch_0_o),
        .ss_config_i                (ss_config)
    );

    smc_clk_domain_fcov u_smc_clk_domain_fcov (
        .clk_ref_i          (clk_ref),
        .clk_smc_i          (clk_smc),
        .clk_periph_i       (clk_periph),
        .rst_cold_ni        (rst_cold_n_int),
        .cpu_trace_valid_i  (tb_cpu_trace_valid),
        .timer_count_i      (timer_count),
        .avs_clk_i          (tb_avs_clk_from_dut),
        .uart0_tx_i         (tb_uart0_tx_from_dut)
    );

    smc_cpu_fcov #(
        .CUSTOM_ACTION_WIDTH (cla_pkg::CLA_NUMBER_OF_CUSTOM_ACTIONS)
    ) u_smc_cpu_fcov (
        .clk_smc_i               (clk_smc),
        .rst_cold_ni             (rst_cold_n_int),
        .rst_primary_smc_clk_ni  (rst_primary_smc_clk_no),
        .powergood_stable_i      (powergood_stable_o),
        .fuse_sense_done_i       (smc_fuse_sense_done_o),
        .core_reset_ni           (tb_cpu_core_reset_n),
        .init_mem_done_i         (smc_init_mem_done_o),
        .cluster_isolate_i       (tb_cpu_cluster_isolate),
        .cpu_trace_valid_i       (tb_cpu_trace_valid),
        .cpu_trace_pc_i          (tb_cpu_trace_pc),
        .wb_pc1_i                (tb_cpu_wb_pc1),
        .wb_pc2_i                (tb_cpu_wb_pc2),
        .wb_pc3_i                (tb_cpu_wb_pc3),
        .rom_read_count_i        (tb_cpu_rom_read_count),
        .scratch_read_count_i    (tb_cpu_scratch_read_count),
        .scratch_write_count_i   (tb_cpu_scratch_write_count),
        .scratch_0_i             (smc_scratch_0_o),
        .scratch_2_i             (tb_cpu_scratch2),
        .sep_awvalid_i           (s_axi_awvalid),
        .sep_awready_i           (s_axi_awready),
        .sep_bvalid_i            (s_axi_bvalid),
        .sep_bready_i            (s_axi_bready),
        .sys_awvalid_i           (sys_axi_awvalid),
        .sys_awready_i           (sys_axi_awready),
        .sys_bvalid_i            (sys_axi_bvalid),
        .sys_bready_i            (sys_axi_bready),
        .jtag_awvalid_i          (jtag_axi_awvalid),
        .jtag_awready_i          (jtag_axi_awready),
        .jtag_bvalid_i           (jtag_axi_bvalid),
        .jtag_bready_i           (jtag_axi_bready),
        .zeroer_intp_i           (tb_zeroer_intp),
        .cla_custom_action_i     (cla_ext_action_custom)
    );

    smc_gpio_fcov #(
        .GPIO_WIDTH        (smc_pkg::NumGpioWraps),
        .DEFAULT_INPUT_MAP (smc_padring_pkg::DefaultDirectionMap)
    ) u_smc_gpio_fcov (
        .clk_smc_i               (clk_smc),
        .rst_cold_ni             (rst_cold_n_int),
        .rst_primary_smc_clk_ni  (rst_primary_smc_clk_no),
        .core2pad_i              (tb_core2pad_o),
        .core2pad_en_i           (tb_core2pad_en_o),
        .pad2core_en_i           (tb_pad2core_en_o),
        .pad_i                   (gpio_pad_io),
        .lsio_select_i           (tb_lsio_interface_select)
    );

    smc_efuse_fcov #(
        .SHADOW_WIDTH   ($bits(smc_efuse_pkg::efuse_map_t)),
        .LC_STATE_WIDTH ($bits(tb_lc_state))
    ) u_smc_efuse_fcov (
        .clk_smc_i          (clk_smc),
        .rst_cold_ni        (rst_cold_n_int),
        .fuse_sense_done_i  (smc_fuse_sense_done_o),
        .fuse_reset_ni      (tb_fuse_reset_n),
        .skip_mem_repair_i  (tb_skip_mem_repair_o),
        .shadow_regs_i      (shadow_regs),
        .lc_state_i         (tb_lc_state),
        .lc_sigint_err_i    (lc_sigint_err),
        .bank_awvalid_i     (tb_efuse_bank_awvalid),
        .bank_wvalid_i      (tb_efuse_bank_wvalid),
        .bank_arvalid_i     (tb_efuse_bank_arvalid),
        .bank_bvalid_i      (tb_efuse_bank_bvalid),
        .bank_rvalid_i      (tb_efuse_bank_rvalid),
        .shim_cmd_valid_i   (tb_efuse_shim_cmd_valid),
        .shim_resp_valid_i  (tb_efuse_shim_resp_valid),
        .shim_resp_status_i (tb_efuse_shim_resp_status),
        .jtag_otp_awvalid_i (ej_axi_awvalid),
        .jtag_otp_awready_i (ej_axi_awready),
        .jtag_otp_bvalid_i  (ej_axi_bvalid),
        .jtag_otp_arvalid_i (ej_axi_arvalid),
        .jtag_otp_arready_i (ej_axi_arready),
        .jtag_otp_rvalid_i  (ej_axi_rvalid),
        .locks_i            (tb_efuse_locks),
        .locked_access_irq_i (tb_efuse_locked_access_irq),
        .read_done_i        (tb_efuse_read_done),
        .readback_i         (tb_efuse_readback),
        .program_done_i     (tb_efuse_program_done),
        .read_error_i       (tb_efuse_read_error),
        .program_error_i    (tb_efuse_program_error),
        .read_addr_i        (tb_efuse_read_addr),
        .program_addr_i     (tb_efuse_program_addr)
    );

    // eFuse-control covergroups (smc_efuse_ctrl_fcov): the state injections,
    // the eFuse-map lock walk, the lifecycle-gated JTAG eFuse accesses and
    // the request timeouts, inside the owning leaves' graded windows. Every
    // port is a tb signal, a smc_wrapper boundary port or the lifecycle
    // integrity flag u_smc_efuse_fcov takes.
    smc_efuse_ctrl_fcov #(
        .LC_STATE_WIDTH ($bits(tb_lc_state)),
        .SHADOW_BITS    (smc_efuse_pkg::NumEfuseBits)
    ) u_smc_efuse_ctrl_fcov (
        .clk_smc_i           (clk_smc),
        .rst_cold_ni         (rst_cold_n_int),
        .sep_awvalid_i       (s_axi_awvalid),
        .sep_awready_i       (s_axi_awready),
        .sep_awaddr_i        (s_axi_awaddr),
        .sep_awsize_i        (s_axi_awsize),
        .sep_wvalid_i        (s_axi_wvalid),
        .sep_wready_i        (s_axi_wready),
        .sep_wlast_i         (s_axi_wlast),
        .sep_wdata_i         (s_axi_wdata),
        .sep_wstrb_i         (s_axi_wstrb),
        .sep_bvalid_i        (s_axi_bvalid),
        .sep_bready_i        (s_axi_bready),
        .sep_bresp_i         (s_axi_bresp),
        .sep_arvalid_i       (s_axi_arvalid),
        .sep_arready_i       (s_axi_arready),
        .sep_araddr_i        (s_axi_araddr),
        .sep_arsize_i        (s_axi_arsize),
        .sep_rvalid_i        (s_axi_rvalid),
        .sep_rready_i        (s_axi_rready),
        .sep_rlast_i         (s_axi_rlast),
        .sep_rresp_i         (s_axi_rresp),
        .sep_rdata_i         (s_axi_rdata),
        .ej_awvalid_i        (ej_axi_awvalid),
        .ej_awready_i        (ej_axi_awready),
        .ej_awaddr_i         (ej_axi_awaddr),
        .ej_bvalid_i         (ej_axi_bvalid),
        .ej_bready_i         (ej_axi_bready),
        .ej_bresp_i          (ej_axi_bresp),
        .ej_arvalid_i        (ej_axi_arvalid),
        .ej_arready_i        (ej_axi_arready),
        .ej_araddr_i         (ej_axi_araddr),
        .ej_rvalid_i         (ej_axi_rvalid),
        .ej_rready_i         (ej_axi_rready),
        .ej_rresp_i          (ej_axi_rresp),
        .ej_rdata_i          (ej_axi_rdata),
        .lc_state_i          (tb_lc_state),
        .lc_sigint_err_i     (lc_sigint_err),
        .zeroer_inject_en_i  (tb_zeroer_state_inject_en),
        .zeroer_inject_i     (tb_zeroer_state_inject),
        .zeroer_state_i      (tb_zeroer_state),
        .zeroer_busy_i       (tb_zeroer_busy),
        .zeroer_intp_i       (tb_zeroer_intp),
        .program_inject_en_i (tb_efuse_program_state_inject_en),
        .program_inject_i    (tb_efuse_program_state_inject),
        .program_req_valid_i (tb_efuse_program_req_valid),
        .program_busy_i      (tb_efuse_program_busy),
        .program_done_i      (tb_efuse_program_done),
        .program_error_i     (tb_efuse_program_error),
        .read_inject_en_i    (tb_efuse_read_state_inject_en),
        .read_inject_i       (tb_efuse_read_state_inject),
        .read_req_valid_i    (tb_efuse_read_req_valid),
        .read_busy_i         (tb_efuse_read_busy),
        .read_done_i         (tb_efuse_read_done),
        .read_error_i        (tb_efuse_read_error),
        .shim_resp_valid_i   (tb_efuse_shim_resp_valid),
        .locks_i             (tb_efuse_locks),
        .shadow_probe_i      (efuse_shadow_probe_o),
        .fcov_gate_i         (tb_fcov_gate)
    );

    // AXI order and depth coverage (smc_axi_order_fcov) on the three inbound
    // ports, one instance per port, on the requests and responses the DUT
    // sees and on the reset of the port checkers.
    smc_axi_order_fcov #(
        .PORT      ("SEP_IN"),
        .ID_WIDTH  (6),
        .MAX_DEPTH (16)
    ) u_sep_in_order_fcov (                // SEP_IN
        .clk_i     (clk_smc),
        .rst_ni    (rst_primary_smc_clk_no),
        .awvalid_i (sep_axi_in_req.aw_valid),
        .awready_i (sep_axi_in_resp.aw_ready),
        .awid_i    (sep_axi_in_req.aw.id),
        .wvalid_i  (sep_axi_in_req.w_valid),
        .wready_i  (sep_axi_in_resp.w_ready),
        .wlast_i   (sep_axi_in_req.w.last),
        .bvalid_i  (sep_axi_in_resp.b_valid),
        .bready_i  (sep_axi_in_req.b_ready),
        .bid_i     (sep_axi_in_resp.b.id),
        .bresp_i   (sep_axi_in_resp.b.resp),
        .arvalid_i (sep_axi_in_req.ar_valid),
        .arready_i (sep_axi_in_resp.ar_ready),
        .arid_i    (sep_axi_in_req.ar.id),
        .rvalid_i  (sep_axi_in_resp.r_valid),
        .rready_i  (sep_axi_in_req.r_ready),
        .rid_i     (sep_axi_in_resp.r.id),
        .rresp_i   (sep_axi_in_resp.r.resp),
        .rlast_i   (sep_axi_in_resp.r.last)
    );

    smc_axi_order_fcov #(
        .PORT      ("SYS_IN"),
        .ID_WIDTH  (6),
        .MAX_DEPTH (16)
    ) u_sys_in_order_fcov (                // SYS_IN
        .clk_i     (clk_smc),
        .rst_ni    (rst_primary_smc_clk_no),
        .awvalid_i (sys_axi_in_req.aw_valid),
        .awready_i (sys_axi_in_resp.aw_ready),
        .awid_i    (sys_axi_in_req.aw.id),
        .wvalid_i  (sys_axi_in_req.w_valid),
        .wready_i  (sys_axi_in_resp.w_ready),
        .wlast_i   (sys_axi_in_req.w.last),
        .bvalid_i  (sys_axi_in_resp.b_valid),
        .bready_i  (sys_axi_in_req.b_ready),
        .bid_i     (sys_axi_in_resp.b.id),
        .bresp_i   (sys_axi_in_resp.b.resp),
        .arvalid_i (sys_axi_in_req.ar_valid),
        .arready_i (sys_axi_in_resp.ar_ready),
        .arid_i    (sys_axi_in_req.ar.id),
        .rvalid_i  (sys_axi_in_resp.r_valid),
        .rready_i  (sys_axi_in_req.r_ready),
        .rid_i     (sys_axi_in_resp.r.id),
        .rresp_i   (sys_axi_in_resp.r.resp),
        .rlast_i   (sys_axi_in_resp.r.last)
    );

    smc_axi_order_fcov #(
        .PORT      ("JTAG_IN"),
        .ID_WIDTH  (2),
        .MAX_DEPTH (16)
    ) u_jtag_in_order_fcov (                // JTAG_IN
        .clk_i     (clk_smc),
        .rst_ni    (rst_primary_smc_clk_no),
        .awvalid_i (jtag_axi_in_req.aw_valid),
        .awready_i (jtag_axi_in_resp.aw_ready),
        .awid_i    (jtag_axi_in_req.aw.id),
        .wvalid_i  (jtag_axi_in_req.w_valid),
        .wready_i  (jtag_axi_in_resp.w_ready),
        .wlast_i   (jtag_axi_in_req.w.last),
        .bvalid_i  (jtag_axi_in_resp.b_valid),
        .bready_i  (jtag_axi_in_req.b_ready),
        .bid_i     (jtag_axi_in_resp.b.id),
        .bresp_i   (jtag_axi_in_resp.b.resp),
        .arvalid_i (jtag_axi_in_req.ar_valid),
        .arready_i (jtag_axi_in_resp.ar_ready),
        .arid_i    (jtag_axi_in_req.ar.id),
        .rvalid_i  (jtag_axi_in_resp.r_valid),
        .rready_i  (jtag_axi_in_req.r_ready),
        .rid_i     (jtag_axi_in_resp.r.id),
        .rresp_i   (jtag_axi_in_resp.r.resp),
        .rlast_i   (jtag_axi_in_resp.r.last)
    );


    // ------------------------------------------------------------------
    // AXI4 and AXI4-Lite protocol checkers (ocah_axi_sva) on the SMC AXI
    // master links: the three inbound ports (SYS_IN, JTAG_IN, SEP_IN), the
    // SYS_OUT egress, the CPU front and MMIO ports, the JTAG-side OTP
    // AXI-Lite, the DTP CSR AXI-Lite, and the log-engine and peripheral
    // AXI-Lite links inside smc. Each instance grades both sides of its link.
    // On SYS_OUT the TB responder answers B and R, so that checker also grades
    // the responder. Nothing answers on the DTP CSR link (its response is tied
    // idle), so no AW or AR handshake occurs there.
    //
    // aresetn is the primary SMC reset rst_primary_smc_clk_no on each of these
    // ten links. A CPU-only reset or a warm reset is outside it: no reset rule
    // of these ten grades it, and a transaction open at that reset stays in
    // the checker's outstanding tracking until it completes or the next
    // primary reset, so a response that arrives after the partial reset is
    // still matched to its request. The checkers are on in every run once the
    // primary reset is known, ANDed with smc_tb_if.axi_sva_en under SV-UVM.
    //
    // Two more instances grade a link against the reset of its own domain:
    // u_cpu_mmio_uncore_rst_axi_sva watches the CPU MMIO link on the cluster
    // uncore reset (tb_cpu_uncore_reset_n), and u_misc_warm_axil_sva watches
    // the SCRATCH_COLD_WARM leg of the misc wrapper's AXI-Lite demux on the
    // wrapper's warm reset. The MMIO port is shared by the four cores
    // behind the uncore bridge: the uncore reset isolates it, and a core reset
    // or core reset pulse leaves it connected, carrying the other cores'
    // traffic, so no core reset is a reset of this link. The MMIO instance
    // sets MASTER_SYNC_RESET: AWVALID, WVALID and ARVALID may stay high on the
    // first edge that samples the uncore reset low and must be low from the
    // next edge on. Its slave, the primary-domain fabric, is outside the
    // uncore reset and answers the requests it accepted before it; the
    // force-mode flush discards those late responses while the reset is held
    // (cpu.adoc 245-249, 297-299, 304-306). The instance sets
    // SLAVE_IN_RESET_DOMAIN=0: its B and R reset rules are off and its
    // tracking keeps those requests open until the fabric answers them. The
    // misc instance's leg ends in the warm domain, so its reset rules grade
    // both sides and its tracking flushes on that reset. Each is on once its
    // reset is known; the MMIO instance also
    // follows the CPU-port hold-off below, and the misc instance is off on the
    // warm-reset cycles where its leg carries the AR the one leaf that presents
    // it on purpose issues (+smc_misc_warm_in_reset_assertoff beside it). The
    // CPU front port has no
    // core-reset instance: it carries L2 frontend traffic while a core is held,
    // so its AXI domain is the primary reset.
    //
    // Seventeen more instances grade, on the primary reset, the links inside
    // smc and the two AXI-Lite links smc drives into smc_ip_integration:
    // the data accelerator links (the iDMA master into the input fabric and
    // the local crossbar into the iDMA control port), the internal CSR
    // AXI-Lite links (DFX CSR, alias, M-mode and Xvisor remap control,
    // inbound and outbound filter control, AXI-Lite mailbox, base config),
    // the fabric-internal links (the input fabric's local and output-fabric
    // outputs, the filtered SYS path and the SEP ID remap path), and the
    // boundary AXI-Lite links to the adopter external window and the eFuse
    // shim CSRs. The AXI4 ones track 16 transactions, the AXI-Lite ones 8.
    //
    // On SYS_IN, JTAG_IN, SEP_IN and the OTP AXI-Lite the bench is the
    // master, and its request lines are top-level inputs that stay X or Z
    // until a cocotb agent drives them; a leaf that never attaches the agent
    // leaves them undriven for the whole run. Each of those four checkers arms
    // on the first edge where its master's AW, W and AR valids and B and R
    // readies are all known, and then stays armed, so a later X on any of
    // them still fails the X-hygiene rules.
    //
    // The SYS_IN, JTAG_IN and SEP_IN backpressure sequences hold BREADY low
    // with 24 writes open; MAX_OUTSTANDING on those three checkers sizes their
    // write tracking (twice MAX_OUTSTANDING entries) above that.
    //
    // The two-state rules, the handshake counts and the +axi_sva_need_<port>
    // check are live on both simulators (the Verilator targets pass
    // --assert); the X-hygiene rules are live under VCS only. A test that
    // names a port with +axi_sva_need_<port> fails when that checker graded
    // no AW or AR handshake.
    //
    // Beside each checker an smc_axi_data_known_sva instance, with the
    // checker's enable and reset, judges the data the link's DUT side drives:
    // every strobed WDATA byte known while WVALID where smc is the manager,
    // RDATA known on an OKAY or EXOKAY beat where smc is the subordinate. Those
    // rules are four-state and live under VCS only; the final block prints
    // CHK-AXI-DATA-KNOWN-W and -R with the summed judged-beat counts and one
    // INFO-AXI-DATA-KNOWN-<PORT> line per instance.
    //
    // Each checker also counts its READY stalls while enabled (AW, W and AR
    // VALID without the subordinate's READY, B and R VALID without the
    // manager's READY) and prints CHK-AXI-STALL-<PORT>; a test that names a
    // port with +axi_sva_need_stall_<port> fails when all five counts are 0.
    //
    // The nine SMC-internal AXI4 managers (CPU MMIO, CPU front, iDMA, iDMA
    // control, the four fabric-internal links and SYS_OUT) carry a two-state
    // SMC_AXI_AWATOP_ZERO_<PORT> rule in gen_<port>_atop_sva, live on both
    // simulators, and the final block prints CHK-AXI-ATOP-ZERO-<PORT> with
    // the AW samples each rule evaluated.
`define SMC_AXI_SVA_PORTS_RST(REQ, RSP, RST)                                \
        .aclk    (clk_smc),                                                 \
        .aresetn (RST),                                                     \
        .awid    (REQ.aw.id),                                               \
        .awaddr  (REQ.aw.addr),                                             \
        .awlen   (REQ.aw.len),                                              \
        .awsize  (REQ.aw.size),                                             \
        .awburst (REQ.aw.burst),                                            \
        .awlock  (REQ.aw.lock),                                             \
        .awprot  (REQ.aw.prot),                                             \
        .awvalid (REQ.aw_valid),                                            \
        .awready (RSP.aw_ready),                                            \
        .wdata   (REQ.w.data),                                              \
        .wstrb   (REQ.w.strb),                                              \
        .wlast   (REQ.w.last),                                              \
        .wvalid  (REQ.w_valid),                                             \
        .wready  (RSP.w_ready),                                             \
        .bid     (RSP.b.id),                                                \
        .bresp   (RSP.b.resp),                                              \
        .bvalid  (RSP.b_valid),                                             \
        .bready  (REQ.b_ready),                                             \
        .arid    (REQ.ar.id),                                               \
        .araddr  (REQ.ar.addr),                                             \
        .arlen   (REQ.ar.len),                                              \
        .arsize  (REQ.ar.size),                                             \
        .arburst (REQ.ar.burst),                                            \
        .arlock  (REQ.ar.lock),                                             \
        .arprot  (REQ.ar.prot),                                             \
        .arvalid (REQ.ar_valid),                                            \
        .arready (RSP.ar_ready),                                            \
        .rid     (RSP.r.id),                                                \
        .rdata   (RSP.r.data),                                              \
        .rresp   (RSP.r.resp),                                              \
        .rlast   (RSP.r.last),                                              \
        .rvalid  (RSP.r_valid),                                             \
        .rready  (REQ.r_ready)

`define SMC_AXI_SVA_PORTS(REQ, RSP) `SMC_AXI_SVA_PORTS_RST(REQ, RSP, rst_primary_smc_clk_no)

    // AXI-Lite carries no ID, length, burst, lock or last: each is tied to
    // its single-beat value, and SIZE is log2 of the data bytes.
`define SMC_AXIL_SVA_PORTS_RST(REQ, RSP, SIZE, RST)                         \
        .aclk    (clk_smc),                                                 \
        .aresetn (RST),                                                     \
        .awid    (1'b0),                                                    \
        .awaddr  (REQ.aw.addr),                                             \
        .awlen   (8'd0),                                                    \
        .awsize  (SIZE),                                                    \
        .awburst (2'b01),                                                   \
        .awlock  (1'b0),                                                    \
        .awprot  (REQ.aw.prot),                                             \
        .awvalid (REQ.aw_valid),                                            \
        .awready (RSP.aw_ready),                                            \
        .wdata   (REQ.w.data),                                              \
        .wstrb   (REQ.w.strb),                                              \
        .wlast   (1'b1),                                                    \
        .wvalid  (REQ.w_valid),                                             \
        .wready  (RSP.w_ready),                                             \
        .bid     (1'b0),                                                    \
        .bresp   (RSP.b.resp),                                              \
        .bvalid  (RSP.b_valid),                                             \
        .bready  (REQ.b_ready),                                             \
        .arid    (1'b0),                                                    \
        .araddr  (REQ.ar.addr),                                             \
        .arlen   (8'd0),                                                    \
        .arsize  (SIZE),                                                    \
        .arburst (2'b01),                                                   \
        .arlock  (1'b0),                                                    \
        .arprot  (REQ.ar.prot),                                             \
        .arvalid (REQ.ar_valid),                                            \
        .arready (RSP.ar_ready),                                            \
        .rid     (1'b0),                                                    \
        .rdata   (RSP.r.data),                                              \
        .rresp   (RSP.r.resp),                                              \
        .rlast   (1'b1),                                                    \
        .rvalid  (RSP.r_valid),                                             \
        .rready  (REQ.r_ready)

`define SMC_AXIL_SVA_PORTS(REQ, RSP, SIZE) \
        `SMC_AXIL_SVA_PORTS_RST(REQ, RSP, SIZE, rst_primary_smc_clk_no)

`define SMC_AXI_HS(REQ, RSP) \
        (((REQ.aw_valid && RSP.aw_ready) || (REQ.ar_valid && RSP.ar_ready)) === 1'b1)

`ifdef UVM
`define SMC_AXI_SVA_ON (!$isunknown(rst_primary_smc_clk_no) && u_tb_if.axi_sva_en)
`else
`define SMC_AXI_SVA_ON (!$isunknown(rst_primary_smc_clk_no))
`endif

    // The force-mode CPU reset of the read-wedge leaf withdraws the R beat the
    // CPU presents without ready; that leaf's +smc_cpu_port_axi_sva_off
    // holds the two CPU-port checkers off. The SYS_IN checker stays on and
    // grades that the isolate flush leaves no R beat on SYS_IN.
    bit cpu_reset_probe = $test$plusargs("smc_cpu_port_axi_sva_off");

`define SMC_AXI_MASTER_KNOWN(REQ) \
        (!$isunknown({REQ.aw_valid, REQ.w_valid, REQ.ar_valid, REQ.b_ready, REQ.r_ready}))

    bit sys_in_axi_sva_armed, jtag_in_axi_sva_armed, sep_in_axi_sva_armed;
    bit otp_jtag_axil_sva_armed;
    always_ff @(posedge clk_smc) begin
        if (`SMC_AXI_MASTER_KNOWN(sys_axi_in_req))  sys_in_axi_sva_armed    <= 1'b1;
        if (`SMC_AXI_MASTER_KNOWN(jtag_axi_in_req)) jtag_in_axi_sva_armed   <= 1'b1;
        if (`SMC_AXI_MASTER_KNOWN(sep_axi_in_req))  sep_in_axi_sva_armed    <= 1'b1;
        if (`SMC_AXI_MASTER_KNOWN(ej_axi_req))      otp_jtag_axil_sva_armed <= 1'b1;
    end

    // Illegal-encoding inject (+smc_axi_wrap_len1_inject; error inject,
    // docs/SMC_TB_ARCH.adoc). A WRAP burst with AxLEN = 0, the reserved AxBURST
    // 2'b11 and an INCR burst whose footprint crosses a 4 KiB boundary break the
    // WRAP-length, burst-legal and 4 KiB rules of the checker. With the plusarg,
    // four checkers see AxBURST = INCR on an AW or AR with the reserved
    // encoding or with AxBURST = WRAP and AxLEN = 0, and see an INCR that
    // crosses a 4 KiB boundary at its 4 KiB-aligned base, so they track each
    // such request with its real length and check every other rule on it:
    // u_sep_in_axi_sva and u_sys_in_axi_sva at the inbound ports, and
    // u_sep_remap_axi_sva and u_filtered_sys_axi_sva on the fabric links the
    // fabric forwards those requests to unchanged. Only those four checkers
    // take the mapped copies (sva_sep_in_req, sva_sys_in_req, sva_sep_remap_req,
    // sva_filtered_sys_req); the DUT, the handshake and stall counters, the
    // data-known and the coverage instances see the real requests. The owner
    // leaf drives those requests as error injection.
    bit axi_wrap_len1_inject = $test$plusargs("smc_axi_wrap_len1_inject");
    function automatic logic [1:0] sva_burst(input logic [1:0] burst, input logic [7:0] len);
        if (axi_wrap_len1_inject && (burst == 2'b11 || (burst == 2'b10 && len == 8'd0)))
            return 2'b01;
        return burst;
    endfunction
    function automatic logic [55:0] sva_addr(input logic [55:0] addr, input logic [7:0] len,
                                             input logic [2:0] size, input logic [1:0] burst);
        logic [12:0] span;
        span = ((13'(addr[11:0]) >> size) << size) + ((13'(len) + 13'd1) << size);
        if (axi_wrap_len1_inject && burst == 2'b01 && span > 13'h1000)
            return {addr[55:12], 12'h000};
        return addr;
    endfunction

    smc_sep_in_56_64_6_12_axi_req_t sva_sep_in_req;
    smc_sys_in_56_64_6_12_axi_req_t sva_sys_in_req;
    always_comb begin
        sva_sep_in_req          = sep_axi_in_req;
        sva_sep_in_req.aw.burst = sva_burst(sep_axi_in_req.aw.burst, sep_axi_in_req.aw.len);
        sva_sep_in_req.ar.burst = sva_burst(sep_axi_in_req.ar.burst, sep_axi_in_req.ar.len);
        sva_sep_in_req.aw.addr  = sva_addr(sep_axi_in_req.aw.addr, sep_axi_in_req.aw.len,
                                           sep_axi_in_req.aw.size, sva_sep_in_req.aw.burst);
        sva_sep_in_req.ar.addr  = sva_addr(sep_axi_in_req.ar.addr, sep_axi_in_req.ar.len,
                                           sep_axi_in_req.ar.size, sva_sep_in_req.ar.burst);
        sva_sys_in_req          = sys_axi_in_req;
        sva_sys_in_req.aw.burst = sva_burst(sys_axi_in_req.aw.burst, sys_axi_in_req.aw.len);
        sva_sys_in_req.ar.burst = sva_burst(sys_axi_in_req.ar.burst, sys_axi_in_req.ar.len);
        sva_sys_in_req.aw.addr  = sva_addr(sys_axi_in_req.aw.addr, sys_axi_in_req.aw.len,
                                           sys_axi_in_req.aw.size, sva_sys_in_req.aw.burst);
        sva_sys_in_req.ar.addr  = sva_addr(sys_axi_in_req.ar.addr, sys_axi_in_req.ar.len,
                                           sys_axi_in_req.ar.size, sva_sys_in_req.ar.burst);
    end

    // The AW/AR view u_sep_in_axi_sva and u_sys_in_axi_sva receive, for cocotb.
    logic        tb_g11_view_sep_in_awvalid, tb_g11_view_sep_in_arvalid;
    logic [1:0]  tb_g11_view_sep_in_awburst, tb_g11_view_sep_in_arburst;
    logic [2:0]  tb_g11_view_sep_in_awsize, tb_g11_view_sep_in_arsize;
    logic [7:0]  tb_g11_view_sep_in_awlen, tb_g11_view_sep_in_arlen;
    logic [55:0] tb_g11_view_sep_in_awaddr, tb_g11_view_sep_in_araddr;
    logic        tb_g11_view_sys_in_awvalid, tb_g11_view_sys_in_arvalid;
    logic [1:0]  tb_g11_view_sys_in_awburst, tb_g11_view_sys_in_arburst;
    logic [2:0]  tb_g11_view_sys_in_awsize, tb_g11_view_sys_in_arsize;
    logic [7:0]  tb_g11_view_sys_in_awlen, tb_g11_view_sys_in_arlen;
    logic [55:0] tb_g11_view_sys_in_awaddr, tb_g11_view_sys_in_araddr;
    assign tb_g11_view_sep_in_awvalid = sva_sep_in_req.aw_valid;
    assign tb_g11_view_sep_in_awburst = sva_sep_in_req.aw.burst;
    assign tb_g11_view_sep_in_awsize = sva_sep_in_req.aw.size;
    assign tb_g11_view_sep_in_awlen = sva_sep_in_req.aw.len;
    assign tb_g11_view_sep_in_awaddr = sva_sep_in_req.aw.addr;
    assign tb_g11_view_sep_in_arvalid = sva_sep_in_req.ar_valid;
    assign tb_g11_view_sep_in_arburst = sva_sep_in_req.ar.burst;
    assign tb_g11_view_sep_in_arsize = sva_sep_in_req.ar.size;
    assign tb_g11_view_sep_in_arlen = sva_sep_in_req.ar.len;
    assign tb_g11_view_sep_in_araddr = sva_sep_in_req.ar.addr;
    assign tb_g11_view_sys_in_awvalid = sva_sys_in_req.aw_valid;
    assign tb_g11_view_sys_in_awburst = sva_sys_in_req.aw.burst;
    assign tb_g11_view_sys_in_awsize = sva_sys_in_req.aw.size;
    assign tb_g11_view_sys_in_awlen = sva_sys_in_req.aw.len;
    assign tb_g11_view_sys_in_awaddr = sva_sys_in_req.aw.addr;
    assign tb_g11_view_sys_in_arvalid = sva_sys_in_req.ar_valid;
    assign tb_g11_view_sys_in_arburst = sva_sys_in_req.ar.burst;
    assign tb_g11_view_sys_in_arsize = sva_sys_in_req.ar.size;
    assign tb_g11_view_sys_in_arlen = sva_sys_in_req.ar.len;
    assign tb_g11_view_sys_in_araddr = sva_sys_in_req.ar.addr;

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (56),
        .DATA_WIDTH      (64),
        .ID_WIDTH        (6),
        .MAX_OUTSTANDING (16)
    ) u_sys_in_axi_sva (                  // SYS_IN, TB master into smc
        .en_i (`SMC_AXI_SVA_ON && sys_in_axi_sva_armed),
        `SMC_AXI_SVA_PORTS(sva_sys_in_req, sys_axi_in_resp)
    );

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (56),
        .DATA_WIDTH      (64),
        .ID_WIDTH        (2),
        .MAX_OUTSTANDING (16)
    ) u_jtag_in_axi_sva (                 // JTAG_IN, TB master into smc
        .en_i (`SMC_AXI_SVA_ON && jtag_in_axi_sva_armed),
        `SMC_AXI_SVA_PORTS(jtag_axi_in_req, jtag_axi_in_resp)
    );

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (56),
        .DATA_WIDTH      (64),
        .ID_WIDTH        (6),
        .MAX_OUTSTANDING (16)
    ) u_sep_in_axi_sva (                  // SEP_IN, TB master into smc
        .en_i (`SMC_AXI_SVA_ON && sep_in_axi_sva_armed),
        `SMC_AXI_SVA_PORTS(sva_sep_in_req, sep_axi_in_resp)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (56),
        .DATA_WIDTH (64),
        .ID_WIDTH   (8)
    ) u_sys_out_axi_sva (                 // SYS_OUT egress, smc master, TB responder
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXI_SVA_PORTS(output_axi_req, output_axi_resp)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (8)
    ) u_cpu_front_axi_sva (               // fabric master into the CPU front port
        .en_i (`SMC_AXI_SVA_ON && !cpu_reset_probe),
        `SMC_AXI_SVA_PORTS(u_dut.u_smc.cpu_axi_front_port_req,
                           u_dut.u_smc.cpu_axi_front_port_resp)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (56),
        .DATA_WIDTH (64),
        .ID_WIDTH   (3)
    ) u_cpu_mmio_axi_sva (                // CPU MMIO master into the fabric
        .en_i (`SMC_AXI_SVA_ON && !cpu_reset_probe),
        `SMC_AXI_SVA_PORTS(u_dut.u_smc.cpu_axi_mmio_port_req,
                           u_dut.u_smc.cpu_axi_mmio_port_resp)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (32),
        .ID_WIDTH   (1)
    ) u_otp_jtag_axil_sva (               // JTAG-side OTP AXI-Lite, TB master into smc
        .en_i (`SMC_AXI_SVA_ON && otp_jtag_axil_sva_armed),
        `SMC_AXIL_SVA_PORTS(ej_axi_req, ej_axi_resp, 3'd2)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (32),
        .ID_WIDTH   (1)
    ) u_dtp_csr_axil_sva (                // DTP CSR AXI-Lite, smc master, no responder
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(axil_dtp_csr_req, axil_dtp_csr_resp, 3'd2)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (56),
        .DATA_WIDTH (64),
        .ID_WIDTH   (1)
    ) u_log_engine_axil_sva (             // log-engine AXI-Lite master into the fabric
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(u_dut.u_smc.axil_log_engine_req,
                            u_dut.u_smc.axil_log_engine_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (32),
        .ID_WIDTH   (1)
    ) u_periph_axil_sva (                 // fabric AXI-Lite master into the peripherals
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(u_dut.u_smc.axil_peripherals_req,
                            u_dut.u_smc.axil_peripherals_resp, 3'd2)
    );

`define SMC_BASE u_dut.u_smc.u_smc_base
`define SMC_FAB  u_dut.u_smc.u_smc_base.u_smc_fabric

    // Address, data and ID widths of the SMC-internal and boundary checkers; the
    // final block prints them as OBS-G3-WIDTHS.
    localparam int unsigned SvaDmaAddrWidth         = 56;
    localparam int unsigned SvaDmaDataWidth         = 64;
    localparam int unsigned SvaDmaIdWidth           = 4;
    localparam int unsigned SvaDmaCtrlAddrWidth     = 32;
    localparam int unsigned SvaDmaCtrlDataWidth     = 64;
    localparam int unsigned SvaDmaCtrlIdWidth       = 8;
    localparam int unsigned SvaLocalOutAddrWidth    = 32;
    localparam int unsigned SvaLocalOutDataWidth    = 64;
    localparam int unsigned SvaLocalOutIdWidth      = 6;
    localparam int unsigned SvaToOutputAddrWidth    = 56;
    localparam int unsigned SvaToOutputDataWidth    = 64;
    localparam int unsigned SvaToOutputIdWidth      = 6;
    localparam int unsigned SvaFilteredSysAddrWidth = 32;
    localparam int unsigned SvaFilteredSysDataWidth = 64;
    localparam int unsigned SvaFilteredSysIdWidth   = 6;
    localparam int unsigned SvaSepRemapAddrWidth    = 32;
    localparam int unsigned SvaSepRemapDataWidth    = 64;
    localparam int unsigned SvaSepRemapIdWidth      = 6;
    localparam int unsigned SvaCsrLiteAddrWidth     = 32;
    localparam int unsigned SvaCsrLiteDataWidth     = 64;
    localparam int unsigned SvaBoundaryLiteAddrWidth = 32;
    localparam int unsigned SvaBoundaryLiteDataWidth = 32;

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (SvaDmaAddrWidth),
        .DATA_WIDTH      (SvaDmaDataWidth),
        .ID_WIDTH        (SvaDmaIdWidth),
        .MAX_OUTSTANDING (16)
    ) u_dma_axi_sva (                     // data accelerator master into the input fabric
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXI_SVA_PORTS(`SMC_BASE.axi_data_accel_req,
                           `SMC_BASE.axi_data_accel_resp)
    );

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (SvaDmaCtrlAddrWidth),
        .DATA_WIDTH      (SvaDmaCtrlDataWidth),
        .ID_WIDTH        (SvaDmaCtrlIdWidth),
        .MAX_OUTSTANDING (16)
    ) u_dma_ctrl_axi_sva (                // local crossbar into the data accelerator control
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXI_SVA_PORTS(`SMC_BASE.axi_data_accel_ctrl_req,
                           `SMC_BASE.axi_data_accel_ctrl_rsp)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_dfx_csr_axil_sva (                // CSR AXI-Lite into the DFX CSR block
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_dfx_csr_req,
                            `SMC_BASE.axil_dfx_csr_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_cpu_ctrl_axil_sva (               // local crossbar AXI-Lite into cpu_ctrl
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(u_dut.u_smc.cpu_axil_cpu_ctrl_req,
                            u_dut.u_smc.cpu_axil_cpu_ctrl_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_ar_ctrl_axil_sva (                // CSR AXI-Lite into the alias remap control
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_aR_ctrl_req,
                            `SMC_BASE.axil_aR_ctrl_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_mr_ctrl_axil_sva (                // CSR AXI-Lite into the M-mode remap control
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_mR_ctrl_req,
                            `SMC_BASE.axil_mR_ctrl_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_xr_ctrl_axil_sva (                // CSR AXI-Lite into the Xvisor remap control
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_xR_ctrl_req,
                            `SMC_BASE.axil_xR_ctrl_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_infilt_ctrl_axil_sva (            // CSR AXI-Lite into the inbound filter control
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_inbound_filter_ctrl_req,
                            `SMC_BASE.axil_inbound_filter_ctrl_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_outfilt_ctrl_axil_sva (           // CSR AXI-Lite into the outbound filter control
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_outbound_filter_ctrl_req,
                            `SMC_BASE.axil_outbound_filter_ctrl_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_mailbox_axil_sva (                // CSR AXI-Lite into the AXI-Lite mailbox
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_mailbox_req,
                            `SMC_BASE.axil_mailbox_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaCsrLiteAddrWidth),
        .DATA_WIDTH (SvaCsrLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_base_config_axil_sva (            // CSR AXI-Lite into the base config block
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(`SMC_BASE.axil_smc_base_config_req,
                            `SMC_BASE.axil_smc_base_config_resp, 3'd3)
    );

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (SvaLocalOutAddrWidth),
        .DATA_WIDTH      (SvaLocalOutDataWidth),
        .ID_WIDTH        (SvaLocalOutIdWidth),
        .MAX_OUTSTANDING (16)
    ) u_local_out_axi_sva (               // input fabric into the local crossbar
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXI_SVA_PORTS(`SMC_FAB.axi_local_out_req,
                           `SMC_FAB.axi_local_out_resp)
    );

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (SvaToOutputAddrWidth),
        .DATA_WIDTH      (SvaToOutputDataWidth),
        .ID_WIDTH        (SvaToOutputIdWidth),
        .MAX_OUTSTANDING (16)
    ) u_to_output_axi_sva (               // input fabric into the output fabric
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXI_SVA_PORTS(`SMC_FAB.axi_to_output_fabric_req,
                           `SMC_FAB.axi_to_output_fabric_resp)
    );

    // The fabric forwards the illegal encodings of the inject leaf unchanged,
    // so under +smc_axi_wrap_len1_inject u_filtered_sys_axi_sva and
    // u_sep_remap_axi_sva take the same mapped view as the inbound checkers.
    // The tb_g11_fwd_* probes carry the real forwarded encodings.
    smc_local_32_64_6_12_axi_req_t sva_filtered_sys_req;
    smc_local_32_64_6_12_axi_req_t sva_sep_remap_req;
    always_comb begin
        sva_filtered_sys_req          = `SMC_FAB.filtered_sys_axi_out_req;
        sva_filtered_sys_req.aw.burst = sva_burst(`SMC_FAB.filtered_sys_axi_out_req.aw.burst,
                                                  `SMC_FAB.filtered_sys_axi_out_req.aw.len);
        sva_filtered_sys_req.ar.burst = sva_burst(`SMC_FAB.filtered_sys_axi_out_req.ar.burst,
                                                  `SMC_FAB.filtered_sys_axi_out_req.ar.len);
        sva_filtered_sys_req.aw.addr  = 32'(sva_addr(
            56'(`SMC_FAB.filtered_sys_axi_out_req.aw.addr),
            `SMC_FAB.filtered_sys_axi_out_req.aw.len,
            `SMC_FAB.filtered_sys_axi_out_req.aw.size, sva_filtered_sys_req.aw.burst));
        sva_filtered_sys_req.ar.addr  = 32'(sva_addr(
            56'(`SMC_FAB.filtered_sys_axi_out_req.ar.addr),
            `SMC_FAB.filtered_sys_axi_out_req.ar.len,
            `SMC_FAB.filtered_sys_axi_out_req.ar.size, sva_filtered_sys_req.ar.burst));
        sva_sep_remap_req             = `SMC_FAB.sep_axi_id_remap_req;
        sva_sep_remap_req.aw.burst    = sva_burst(`SMC_FAB.sep_axi_id_remap_req.aw.burst,
                                                  `SMC_FAB.sep_axi_id_remap_req.aw.len);
        sva_sep_remap_req.ar.burst    = sva_burst(`SMC_FAB.sep_axi_id_remap_req.ar.burst,
                                                  `SMC_FAB.sep_axi_id_remap_req.ar.len);
        sva_sep_remap_req.aw.addr     = 32'(sva_addr(
            56'(`SMC_FAB.sep_axi_id_remap_req.aw.addr),
            `SMC_FAB.sep_axi_id_remap_req.aw.len,
            `SMC_FAB.sep_axi_id_remap_req.aw.size, sva_sep_remap_req.aw.burst));
        sva_sep_remap_req.ar.addr     = 32'(sva_addr(
            56'(`SMC_FAB.sep_axi_id_remap_req.ar.addr),
            `SMC_FAB.sep_axi_id_remap_req.ar.len,
            `SMC_FAB.sep_axi_id_remap_req.ar.size, sva_sep_remap_req.ar.burst));
    end

    // The AW/AR view u_sep_remap_axi_sva and u_filtered_sys_axi_sva receive, for cocotb.
    logic        tb_g11_view_sep_remap_awvalid, tb_g11_view_sep_remap_arvalid;
    logic [1:0]  tb_g11_view_sep_remap_awburst, tb_g11_view_sep_remap_arburst;
    logic [2:0]  tb_g11_view_sep_remap_awsize, tb_g11_view_sep_remap_arsize;
    logic [7:0]  tb_g11_view_sep_remap_awlen, tb_g11_view_sep_remap_arlen;
    logic [31:0] tb_g11_view_sep_remap_awaddr, tb_g11_view_sep_remap_araddr;
    logic        tb_g11_view_filtered_sys_awvalid, tb_g11_view_filtered_sys_arvalid;
    logic [1:0]  tb_g11_view_filtered_sys_awburst, tb_g11_view_filtered_sys_arburst;
    logic [2:0]  tb_g11_view_filtered_sys_awsize, tb_g11_view_filtered_sys_arsize;
    logic [7:0]  tb_g11_view_filtered_sys_awlen, tb_g11_view_filtered_sys_arlen;
    logic [31:0] tb_g11_view_filtered_sys_awaddr, tb_g11_view_filtered_sys_araddr;
    assign tb_g11_view_sep_remap_awvalid = sva_sep_remap_req.aw_valid;
    assign tb_g11_view_sep_remap_awburst = sva_sep_remap_req.aw.burst;
    assign tb_g11_view_sep_remap_awsize = sva_sep_remap_req.aw.size;
    assign tb_g11_view_sep_remap_awlen = sva_sep_remap_req.aw.len;
    assign tb_g11_view_sep_remap_awaddr = sva_sep_remap_req.aw.addr;
    assign tb_g11_view_sep_remap_arvalid = sva_sep_remap_req.ar_valid;
    assign tb_g11_view_sep_remap_arburst = sva_sep_remap_req.ar.burst;
    assign tb_g11_view_sep_remap_arsize = sva_sep_remap_req.ar.size;
    assign tb_g11_view_sep_remap_arlen = sva_sep_remap_req.ar.len;
    assign tb_g11_view_sep_remap_araddr = sva_sep_remap_req.ar.addr;
    assign tb_g11_view_filtered_sys_awvalid = sva_filtered_sys_req.aw_valid;
    assign tb_g11_view_filtered_sys_awburst = sva_filtered_sys_req.aw.burst;
    assign tb_g11_view_filtered_sys_awsize = sva_filtered_sys_req.aw.size;
    assign tb_g11_view_filtered_sys_awlen = sva_filtered_sys_req.aw.len;
    assign tb_g11_view_filtered_sys_awaddr = sva_filtered_sys_req.aw.addr;
    assign tb_g11_view_filtered_sys_arvalid = sva_filtered_sys_req.ar_valid;
    assign tb_g11_view_filtered_sys_arburst = sva_filtered_sys_req.ar.burst;
    assign tb_g11_view_filtered_sys_arsize = sva_filtered_sys_req.ar.size;
    assign tb_g11_view_filtered_sys_arlen = sva_filtered_sys_req.ar.len;
    assign tb_g11_view_filtered_sys_araddr = sva_filtered_sys_req.ar.addr;

    // AW/AR handshakes and encodings of the two fabric links, as the DUT drives them.
    logic        tb_g11_fwd_sep_aw_hs, tb_g11_fwd_sep_ar_hs;
    logic        tb_g11_fwd_sys_aw_hs, tb_g11_fwd_sys_ar_hs;
    logic [1:0]  tb_g11_fwd_sep_awburst, tb_g11_fwd_sep_arburst;
    logic [1:0]  tb_g11_fwd_sys_awburst, tb_g11_fwd_sys_arburst;
    logic [7:0]  tb_g11_fwd_sep_awlen, tb_g11_fwd_sep_arlen;
    logic [7:0]  tb_g11_fwd_sys_awlen, tb_g11_fwd_sys_arlen;
    logic [31:0] tb_g11_fwd_sep_awaddr, tb_g11_fwd_sep_araddr;
    logic [31:0] tb_g11_fwd_sys_awaddr, tb_g11_fwd_sys_araddr;
    assign tb_g11_fwd_sep_aw_hs   = `SMC_FAB.sep_axi_id_remap_req.aw_valid &&
                                    `SMC_FAB.sep_axi_id_remap_resp.aw_ready;
    assign tb_g11_fwd_sep_ar_hs   = `SMC_FAB.sep_axi_id_remap_req.ar_valid &&
                                    `SMC_FAB.sep_axi_id_remap_resp.ar_ready;
    assign tb_g11_fwd_sep_awburst = `SMC_FAB.sep_axi_id_remap_req.aw.burst;
    assign tb_g11_fwd_sep_arburst = `SMC_FAB.sep_axi_id_remap_req.ar.burst;
    assign tb_g11_fwd_sep_awlen   = `SMC_FAB.sep_axi_id_remap_req.aw.len;
    assign tb_g11_fwd_sep_arlen   = `SMC_FAB.sep_axi_id_remap_req.ar.len;
    assign tb_g11_fwd_sep_awaddr  = `SMC_FAB.sep_axi_id_remap_req.aw.addr;
    assign tb_g11_fwd_sep_araddr  = `SMC_FAB.sep_axi_id_remap_req.ar.addr;
    assign tb_g11_fwd_sys_aw_hs   = `SMC_FAB.filtered_sys_axi_out_req.aw_valid &&
                                    `SMC_FAB.filtered_sys_axi_out_resp.aw_ready;
    assign tb_g11_fwd_sys_ar_hs   = `SMC_FAB.filtered_sys_axi_out_req.ar_valid &&
                                    `SMC_FAB.filtered_sys_axi_out_resp.ar_ready;
    assign tb_g11_fwd_sys_awburst = `SMC_FAB.filtered_sys_axi_out_req.aw.burst;
    assign tb_g11_fwd_sys_arburst = `SMC_FAB.filtered_sys_axi_out_req.ar.burst;
    assign tb_g11_fwd_sys_awlen   = `SMC_FAB.filtered_sys_axi_out_req.aw.len;
    assign tb_g11_fwd_sys_arlen   = `SMC_FAB.filtered_sys_axi_out_req.ar.len;
    assign tb_g11_fwd_sys_awaddr  = `SMC_FAB.filtered_sys_axi_out_req.aw.addr;
    assign tb_g11_fwd_sys_araddr  = `SMC_FAB.filtered_sys_axi_out_req.ar.addr;

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (SvaFilteredSysAddrWidth),
        .DATA_WIDTH      (SvaFilteredSysDataWidth),
        .ID_WIDTH        (SvaFilteredSysIdWidth),
        .MAX_OUTSTANDING (16)
    ) u_filtered_sys_axi_sva (            // inbound filter output of the SYS path
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXI_SVA_PORTS(sva_filtered_sys_req, `SMC_FAB.filtered_sys_axi_out_resp)
    );

    ocah_axi_sva #(
        .IS_LITE         (1'b0),
        .ADDR_WIDTH      (SvaSepRemapAddrWidth),
        .DATA_WIDTH      (SvaSepRemapDataWidth),
        .ID_WIDTH        (SvaSepRemapIdWidth),
        .MAX_OUTSTANDING (16)
    ) u_sep_remap_axi_sva (               // SEP ID remap output
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXI_SVA_PORTS(sva_sep_remap_req, `SMC_FAB.sep_axi_id_remap_resp)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaBoundaryLiteAddrWidth),
        .DATA_WIDTH (SvaBoundaryLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_external_axil_sva (               // smc AXI-Lite into the adopter external window
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(u_dut.u_smc.smc_external_req_o,
                            u_dut.u_smc.smc_external_resp_i, 3'd2)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (SvaBoundaryLiteAddrWidth),
        .DATA_WIDTH (SvaBoundaryLiteDataWidth),
        .ID_WIDTH   (1)
    ) u_efuse_bank_axil_sva (             // smc AXI-Lite into the eFuse shim CSRs
        .en_i (`SMC_AXI_SVA_ON),
        `SMC_AXIL_SVA_PORTS(u_dut.u_smc.efuse_bank_ctrl_req_o,
                            u_dut.u_smc.efuse_bank_ctrl_resp_i, 3'd2)
    );

`define SMC_AXI_UNCORE_RST_ON \
        (!$isunknown(tb_cpu_uncore_reset_n) && `SMC_AXI_SVA_ON && !cpu_reset_probe)
`define SMC_AXI_MISC_WARM_ON (!$isunknown(misc_warm_rst_n) && `SMC_AXI_SVA_ON)

    smc_pkg::smc_axil_32_32_req_t  misc_warm_req;
    smc_pkg::smc_axil_32_32_resp_t misc_warm_resp;
    logic                          misc_warm_rst_n;
    assign misc_warm_req   = u_dut.u_smc.u_smc_peripherals.u_smc_misc_wrap
                                 .from_demux_reg_axi_lite_req[smc_misc_pkg::SCRATCH_COLD_WARM];
    assign misc_warm_resp  = u_dut.u_smc.u_smc_peripherals.u_smc_misc_wrap
                                 .from_demux_reg_axi_lite_resp[smc_misc_pkg::SCRATCH_COLD_WARM];
    assign misc_warm_rst_n = u_dut.u_smc.u_smc_peripherals.u_smc_misc_wrap.rst_warm_ni;

    ocah_axi_sva #(
        .IS_LITE               (1'b0),
        .ADDR_WIDTH            (56),
        .DATA_WIDTH            (64),
        .ID_WIDTH              (3),
        .MASTER_SYNC_RESET     (1'b1),
        .SLAVE_IN_RESET_DOMAIN (1'b0)
    ) u_cpu_mmio_uncore_rst_axi_sva (     // CPU MMIO port on the cluster uncore reset
        .en_i (`SMC_AXI_UNCORE_RST_ON),
        `SMC_AXI_SVA_PORTS_RST(u_dut.u_smc.cpu_axi_mmio_port_req,
                               u_dut.u_smc.cpu_axi_mmio_port_resp, tb_cpu_uncore_reset_n)
    );

    // The warm-domain reproducer (smc_warm_domain_access_during_reset_test)
    // reads SCRATCH_COLD_WARM while the warm reset is low on purpose, and the
    // primary-reset demux presents that AR on this leg in its reset. That leaf
    // alone asks this instance off on the cycles of that reset where the leg's
    // ARVALID is high. The reset rules are the only rules live in that reset
    // (every other rule is disabled by aresetn low and the tracking is in its
    // flush), so the hold-off reaches those rules on the cycles the leaf's AR
    // occupies and nothing else: they stay live on every other reset cycle,
    // the instance grades the leg in full once the reset releases, and the
    // shadow counters above and below keep counting through the window.
    bit misc_warm_in_reset_probe = $test$plusargs("smc_misc_warm_in_reset_assertoff");

    ocah_axi_sva #(
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (32),
        .ID_WIDTH   (1)
    ) u_misc_warm_axil_sva (              // misc demux SCRATCH_COLD_WARM leg on the warm reset
        .en_i (`SMC_AXI_MISC_WARM_ON &&
               !(misc_warm_in_reset_probe && misc_warm_rst_n === 1'b0 &&
                 misc_warm_req.ar_valid === 1'b1)),
        `SMC_AXIL_SVA_PORTS_RST(misc_warm_req, misc_warm_resp, 3'd2, misc_warm_rst_n)
    );

    // Reset-protocol rules of cpu.adoc and clk_rst.adoc (smc_reset_sva.sv):
    // the uncore reset handshake, the cluster boundary isolate, the reset
    // tree, the isolated ports, the force-mode flush, the FLR cool-reset pulse
    // and the registered isolation request, graded on every edge. Two-state,
    // live on both simulators.
`define SMC_RST_SVA_CPU  u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu
`define SMC_RST_SVA_CTRL u_dut.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap
`define SMC_RST_SVA_L2   `SMC_RST_SVA_CPU.u_l2_frontend_axi_isolate
`define SMC_RST_SVA_COOL u_dut.u_smc.u_smc_peripherals.u_smc_reset_unit.u_smc_cool_reset_wrap
    // The cool-reset-out pad (BP_COOL_RESET_N_O, "Cool Reset Out" in the
    // integrator pad table) is GPIO 64.
    localparam int unsigned CoolResetOutPad = 64;
`define SMC_RST_SVA_COOL_PAD \
    u_dut.u_smc.u_smc_peripherals.u_smc_padring.gen_gpio_intf[CoolResetOutPad].u_gpio_interface
    smc_reset_sva #(
        .NUM_CORES       ($bits(tb_cpu_core_resets_n))
    ) u_smc_reset_sva (
        .clk_smc_i                  (clk_smc),
        .clk_ref_i                  (clk_ref),
        .en_i                       (`SMC_AXI_SVA_ON),
        .powergood_stable_i         (powergood_stable_o),
        .rst_primary_smc_clk_ni     (rst_primary_smc_clk_no),
        .rst_wdt_smc_clk_ni         (rst_wdt_smc_clk_no),
        .rst_warm_smc_clk_ni        (tb_rst_warm_smc_clk_n),
        .rst_cold_stable_ref_clk_ni (rst_cold_stable_ref_clk_no),
        .rst_cold_stable_smc_clk_ni (`SMC_RST_SVA_COOL.rst_cold_smc_ni),
        .jtag_reset_ctrl_i          (jtag_smc_reset_ctrl_t'(tb_jtag_reset_ctrl)),
        .cpu_isolate_req_i          (tb_cpu_isolate_req),
        .cpu_drained_i              (tb_cpu_drained),
        .cpu_reset_timeout_i        (tb_cpu_reset_timeout),
        .cpu_reset_applied_i        (tb_cpu_reset_applied),
        .cpu_timeout_mode_i         (`SMC_RST_SVA_CTRL.timeout_mode),
        .cpu_isolate_flush_i        (`SMC_RST_SVA_CTRL.isolate_flush_o),
        .cpu_uncore_reset_ni        (tb_cpu_uncore_reset_n),
        .cpu_core_resets_ni         (tb_cpu_core_resets_n),
        .init_mem_done_i            (smc_init_mem_done_o),
        .cpu_cluster_isolate_i      (tb_cpu_cluster_isolate),
        .cpu_l2_isolated_i          (tb_cpu_l2_isolated),
        .cpu_mmio_isolated_i        (tb_cpu_mmio_isolated),
        .cpu_l2_flush_active_i      (tb_cpu_l2_flush_active),
        .cpu_mmio_flush_active_i    (tb_cpu_mmio_flush_active),
        .cpu_wb_pc_valid_i          (`SMC_RST_SVA_CPU.wb_pc_valid_o),
        .cpu_wb_reg_pc_i            (`SMC_RST_SVA_CPU.wb_reg_pc_o),
        .cpu_wdt_reset_i            (`SMC_RST_SVA_CPU.wdt_reset_o),
        .cpu_l2_pending_aw_i        (tb_cpu_l2_pending_aw),
        .cpu_l2_pending_ar_i        (tb_cpu_l2_pending_ar),
        .cpu_mmio_pending_aw_i      (tb_cpu_mmio_pending_aw),
        .cpu_mmio_pending_ar_i      (tb_cpu_mmio_pending_ar),
        .l2_slv_aw_valid_i          (`SMC_RST_SVA_L2.slv_req_i.aw_valid),
        .l2_slv_aw_ready_i          (`SMC_RST_SVA_L2.slv_resp_o.aw_ready),
        .l2_slv_ar_valid_i          (`SMC_RST_SVA_L2.slv_req_i.ar_valid),
        .l2_slv_ar_ready_i          (`SMC_RST_SVA_L2.slv_resp_o.ar_ready),
        .mmio_port_aw_valid_i       (u_dut.u_smc.cpu_axi_mmio_port_req.aw_valid),
        .mmio_port_aw_ready_i       (u_dut.u_smc.cpu_axi_mmio_port_resp.aw_ready),
        .mmio_port_w_valid_i        (u_dut.u_smc.cpu_axi_mmio_port_req.w_valid),
        .mmio_port_w_ready_i        (u_dut.u_smc.cpu_axi_mmio_port_resp.w_ready),
        .mmio_port_ar_valid_i       (u_dut.u_smc.cpu_axi_mmio_port_req.ar_valid),
        .mmio_port_ar_ready_i       (u_dut.u_smc.cpu_axi_mmio_port_resp.ar_ready),
        .mmio_cpu_b_valid_i         (`SMC_RST_SVA_CPU.mmio_axi_cpu_resp.b_valid),
        .mmio_cpu_b_resp_i          (`SMC_RST_SVA_CPU.mmio_axi_cpu_resp.b.resp),
        .mmio_cpu_r_valid_i         (`SMC_RST_SVA_CPU.mmio_axi_cpu_resp.r_valid),
        .mmio_cpu_r_resp_i          (`SMC_RST_SVA_CPU.mmio_axi_cpu_resp.r.resp),
        .flr_posedge_ref_i          (tb_flr_posedge_ref),
        .flr_counter_state_i        (tb_flr_counter_state),
        .flr_hold_state_i           (`SMC_RST_SVA_COOL.flr_reset_counter_state),
        .flr_cool_reset_ni          (`SMC_RST_SVA_COOL.rst_cool_no),
        .flr_hold_count_ref_i       (`SMC_RST_SVA_COOL.flr_reset_set_cnt_ref_clk),
        .cool_reset_ni              (tb_rst_cool_from_flr),
        .cool_pad_lsio_pin_i        (`SMC_RST_SVA_COOL_PAD.lsio_pin),
        .cool_pad_core2pad_i        (tb_core2pad_o[CoolResetOutPad]),
        .cool_pad_core2pad_en_i     (tb_core2pad_en_o[CoolResetOutPad]),
        .isolate_req_i              (tb_isolate_req_o),
        .skip_mem_repair_i          (tb_skip_mem_repair_o),
        .isolate_req_reg_i          (tb_isolate_req_reg),
        .isolate_req_pinen_reg_i    (`SMC_RST_SVA_COOL.isolate_req_pinen_reg),
        .isolate_req_smcen_reg_i    (tb_isolate_req_smcen_reg),
        .isolate_req_smc_reg_i      (tb_isolate_req_smc_reg),
        .isolate_req_pin_sync_i     (`SMC_RST_SVA_COOL.isolate_req_pin_sync_smc)
    );

    // CPU_CTRL.MUTEX grant rule (smc_cpu_ctrl_mutex_sva.sv), graded at the AXI-Lite port of the
    // cpu_ctrl register block, and the read spacing of each MUTEX[i] (smc_mutex_fcov.sv) with the
    // AXI ID of each read taken at the cpu_ctrl converter's crossbar port. A read of MUTEX[i] is
    // counted in the cycle the register block decodes it, the cycle in which a read of a free
    // MUTEX[i] takes it.
`define SMC_MUTEX_REG `SMC_RST_SVA_CTRL.u_cpu_ctrl_reg
    wire [3:0] tb_mutex_rd_dec;
    for (genvar i = 0; i < 4; i++) begin : gen_tb_mutex_rd_dec
        assign tb_mutex_rd_dec[i] = `SMC_MUTEX_REG.decoded_reg_strb.MUTEX[i]
                                    && !`SMC_MUTEX_REG.decoded_req_is_wr;
    end
`undef SMC_MUTEX_REG
`define SMC_MUTEX_LXBAR \
    u_dut.u_smc.u_smc_base.u_smc_fabric.u_smc_local_fabric.u_smc_local_xbar.xbar_mst_req[5]
`define SMC_MUTEX_LXBAR_RSP \
    u_dut.u_smc.u_smc_base.u_smc_fabric.u_smc_local_fabric.u_smc_local_xbar.xbar_mst_resp[5]
    smc_cpu_ctrl_mutex_sva u_smc_cpu_ctrl_mutex_sva (
        .clk_smc_i      (clk_smc),
        .rst_primary_ni (`SMC_RST_SVA_CTRL.rst_primary_ni),
        .en_i           (`SMC_AXI_SVA_ON),
        .ar_valid_i     (u_dut.u_smc.cpu_axil_cpu_ctrl_req.ar_valid),
        .ar_ready_i     (u_dut.u_smc.cpu_axil_cpu_ctrl_resp.ar_ready),
        .ar_addr_i      (u_dut.u_smc.cpu_axil_cpu_ctrl_req.ar.addr[11:0]),
        .aw_valid_i     (u_dut.u_smc.cpu_axil_cpu_ctrl_req.aw_valid),
        .aw_ready_i     (u_dut.u_smc.cpu_axil_cpu_ctrl_resp.aw_ready),
        .aw_addr_i      (u_dut.u_smc.cpu_axil_cpu_ctrl_req.aw.addr[11:0]),
        .r_valid_i      (u_dut.u_smc.cpu_axil_cpu_ctrl_resp.r_valid),
        .r_ready_i      (u_dut.u_smc.cpu_axil_cpu_ctrl_req.r_ready),
        .r_data0_i      (u_dut.u_smc.cpu_axil_cpu_ctrl_resp.r.data[0]),
        .b_valid_i      (u_dut.u_smc.cpu_axil_cpu_ctrl_resp.b_valid),
        .b_ready_i      (u_dut.u_smc.cpu_axil_cpu_ctrl_req.b_ready)
    );
    smc_mutex_fcov u_smc_mutex_fcov (
        .clk_smc_i      (clk_smc),
        .rst_primary_ni (`SMC_RST_SVA_CTRL.rst_primary_ni),
        .rd_dec_i       (tb_mutex_rd_dec),
        .ar_valid_i     (`SMC_MUTEX_LXBAR.ar_valid),
        .ar_ready_i     (`SMC_MUTEX_LXBAR_RSP.ar_ready),
        .ar_id_i        (`SMC_MUTEX_LXBAR.ar.id),
        .ar_addr_i      (`SMC_MUTEX_LXBAR.ar.addr[11:0]),
        .ar_len_i       (`SMC_MUTEX_LXBAR.ar.len)
    );
`undef SMC_MUTEX_LXBAR_RSP
`undef SMC_MUTEX_LXBAR
`undef SMC_RST_SVA_COOL_PAD
`undef SMC_RST_SVA_COOL
`undef SMC_RST_SVA_L2
`undef SMC_RST_SVA_CTRL
`undef SMC_RST_SVA_CPU

    // Four-state data rules beside every checker instance, on the data the
    // link's DUT side drives: the strobed WDATA lanes where smc is the
    // manager, the OKAY/EXOKAY RDATA where smc is the subordinate. Each has
    // the enable and reset of its checker; VCS only.
`define SMC_AXI_DK_W(REQ) .wdata(REQ.w.data), .wstrb(REQ.w.strb), .wvalid(REQ.w_valid)
`define SMC_AXI_DK_R(RSP) .rdata(RSP.r.data), .rresp(RSP.r.resp), .rvalid(RSP.r_valid)
`define SMC_AXI_DK_W_IDLE(DW) .wdata({DW{1'b0}}), .wstrb({DW/8{1'b0}}), .wvalid(1'b0)
`define SMC_AXI_DK_R_IDLE(DW) .rdata({DW{1'b0}}), .rresp(2'b00), .rvalid(1'b0)

    int unsigned axi_dk_w_sys_in, axi_dk_r_sys_in;
    int unsigned axi_dk_w_jtag_in, axi_dk_r_jtag_in;
    int unsigned axi_dk_w_sep_in, axi_dk_r_sep_in;
    int unsigned axi_dk_w_sys_out, axi_dk_r_sys_out;
    int unsigned axi_dk_w_cpu_front, axi_dk_r_cpu_front;
    int unsigned axi_dk_w_cpu_mmio, axi_dk_r_cpu_mmio;
    int unsigned axi_dk_w_otp_jtag, axi_dk_r_otp_jtag;
    int unsigned axi_dk_w_dtp_csr, axi_dk_r_dtp_csr;
    int unsigned axi_dk_w_log_engine, axi_dk_r_log_engine;
    int unsigned axi_dk_w_periph, axi_dk_r_periph;
    int unsigned axi_dk_w_cpu_mmio_uncore_rst, axi_dk_r_cpu_mmio_uncore_rst;
    int unsigned axi_dk_w_misc_warm, axi_dk_r_misc_warm;
    int unsigned axi_dk_w_dma, axi_dk_r_dma;
    int unsigned axi_dk_w_dma_ctrl, axi_dk_r_dma_ctrl;
    int unsigned axi_dk_w_dfx_csr, axi_dk_r_dfx_csr;
    int unsigned axi_dk_w_cpu_ctrl, axi_dk_r_cpu_ctrl;
    int unsigned axi_dk_w_ar_ctrl, axi_dk_r_ar_ctrl;
    int unsigned axi_dk_w_mr_ctrl, axi_dk_r_mr_ctrl;
    int unsigned axi_dk_w_xr_ctrl, axi_dk_r_xr_ctrl;
    int unsigned axi_dk_w_infilt_ctrl, axi_dk_r_infilt_ctrl;
    int unsigned axi_dk_w_outfilt_ctrl, axi_dk_r_outfilt_ctrl;
    int unsigned axi_dk_w_mailbox, axi_dk_r_mailbox;
    int unsigned axi_dk_w_base_config, axi_dk_r_base_config;
    int unsigned axi_dk_w_local_out, axi_dk_r_local_out;
    int unsigned axi_dk_w_to_output, axi_dk_r_to_output;
    int unsigned axi_dk_w_filtered_sys, axi_dk_r_filtered_sys;
    int unsigned axi_dk_w_sep_remap, axi_dk_r_sep_remap;
    int unsigned axi_dk_w_external, axi_dk_r_external;
    int unsigned axi_dk_w_efuse_bank, axi_dk_r_efuse_bank;

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_sys_in_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON && sys_in_axi_sva_armed),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(sys_axi_in_resp),
        .w_beats_o (axi_dk_w_sys_in),
        .r_beats_o (axi_dk_r_sys_in)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_jtag_in_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON && jtag_in_axi_sva_armed),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(jtag_axi_in_resp),
        .w_beats_o (axi_dk_w_jtag_in),
        .r_beats_o (axi_dk_r_jtag_in)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_sep_in_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        // tb_rdata_known_hold turns the whole instance off for the window of a
        // declared observed-only read (by time, not per read; see the signal list).
        .en_i      (`SMC_AXI_SVA_ON && sep_in_axi_sva_armed && (tb_rdata_known_hold !== 1'b1)),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(sep_axi_in_resp),
        .w_beats_o (axi_dk_w_sep_in),
        .r_beats_o (axi_dk_r_sep_in)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_sys_out_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(output_axi_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_sys_out),
        .r_beats_o (axi_dk_r_sys_out)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_cpu_front_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON && !cpu_reset_probe),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(u_dut.u_smc.cpu_axi_front_port_resp),
        .w_beats_o (axi_dk_w_cpu_front),
        .r_beats_o (axi_dk_r_cpu_front)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_cpu_mmio_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON && !cpu_reset_probe),
        `SMC_AXI_DK_W(u_dut.u_smc.cpu_axi_mmio_port_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_cpu_mmio),
        .r_beats_o (axi_dk_r_cpu_mmio)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (32),
        .EN_R_DATA_RULE (1'b1)
    ) u_otp_jtag_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON && otp_jtag_axil_sva_armed),
        `SMC_AXI_DK_W_IDLE(32),
        `SMC_AXI_DK_R(ej_axi_resp),
        .w_beats_o (axi_dk_w_otp_jtag),
        .r_beats_o (axi_dk_r_otp_jtag)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (32),
        .EN_W_DATA_RULE (1'b1)
    ) u_dtp_csr_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(axil_dtp_csr_req),
        `SMC_AXI_DK_R_IDLE(32),
        .w_beats_o (axi_dk_w_dtp_csr),
        .r_beats_o (axi_dk_r_dtp_csr)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_log_engine_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(u_dut.u_smc.axil_log_engine_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_log_engine),
        .r_beats_o (axi_dk_r_log_engine)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (32),
        .EN_R_DATA_RULE (1'b1)
    ) u_periph_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        // tb_rdata_known_hold turns the whole instance off for the window of a
        // declared observed-only read (by time, not per read; see the signal list).
        .en_i      (`SMC_AXI_SVA_ON && (tb_rdata_known_hold !== 1'b1)),
        `SMC_AXI_DK_W_IDLE(32),
        `SMC_AXI_DK_R(u_dut.u_smc.axil_peripherals_resp),
        .w_beats_o (axi_dk_w_periph),
        .r_beats_o (axi_dk_r_periph)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_cpu_mmio_uncore_rst_data_sva (
        .aclk      (clk_smc),
        .aresetn   (tb_cpu_uncore_reset_n),
        .en_i      (`SMC_AXI_UNCORE_RST_ON),
        `SMC_AXI_DK_W(u_dut.u_smc.cpu_axi_mmio_port_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_cpu_mmio_uncore_rst),
        .r_beats_o (axi_dk_r_cpu_mmio_uncore_rst)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (32),
        .EN_R_DATA_RULE (1'b1)
    ) u_misc_warm_data_sva (
        .aclk      (clk_smc),
        .aresetn   (misc_warm_rst_n),
        .en_i      (`SMC_AXI_MISC_WARM_ON),
        `SMC_AXI_DK_W_IDLE(32),
        `SMC_AXI_DK_R(misc_warm_resp),
        .w_beats_o (axi_dk_w_misc_warm),
        .r_beats_o (axi_dk_r_misc_warm)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_dma_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(`SMC_BASE.axi_data_accel_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_dma),
        .r_beats_o (axi_dk_r_dma)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_dma_ctrl_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(`SMC_BASE.axi_data_accel_ctrl_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_dma_ctrl),
        .r_beats_o (axi_dk_r_dma_ctrl)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_dfx_csr_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_dfx_csr_resp),
        .w_beats_o (axi_dk_w_dfx_csr),
        .r_beats_o (axi_dk_r_dfx_csr)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_cpu_ctrl_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(u_dut.u_smc.cpu_axil_cpu_ctrl_resp),
        .w_beats_o (axi_dk_w_cpu_ctrl),
        .r_beats_o (axi_dk_r_cpu_ctrl)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_ar_ctrl_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_aR_ctrl_resp),
        .w_beats_o (axi_dk_w_ar_ctrl),
        .r_beats_o (axi_dk_r_ar_ctrl)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_mr_ctrl_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_mR_ctrl_resp),
        .w_beats_o (axi_dk_w_mr_ctrl),
        .r_beats_o (axi_dk_r_mr_ctrl)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_xr_ctrl_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_xR_ctrl_resp),
        .w_beats_o (axi_dk_w_xr_ctrl),
        .r_beats_o (axi_dk_r_xr_ctrl)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_infilt_ctrl_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_inbound_filter_ctrl_resp),
        .w_beats_o (axi_dk_w_infilt_ctrl),
        .r_beats_o (axi_dk_r_infilt_ctrl)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_outfilt_ctrl_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_outbound_filter_ctrl_resp),
        .w_beats_o (axi_dk_w_outfilt_ctrl),
        .r_beats_o (axi_dk_r_outfilt_ctrl)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_mailbox_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_mailbox_resp),
        .w_beats_o (axi_dk_w_mailbox),
        .r_beats_o (axi_dk_r_mailbox)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_R_DATA_RULE (1'b1)
    ) u_base_config_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W_IDLE(64),
        `SMC_AXI_DK_R(`SMC_BASE.axil_smc_base_config_resp),
        .w_beats_o (axi_dk_w_base_config),
        .r_beats_o (axi_dk_r_base_config)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_local_out_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(`SMC_FAB.axi_local_out_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_local_out),
        .r_beats_o (axi_dk_r_local_out)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_to_output_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(`SMC_FAB.axi_to_output_fabric_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_to_output),
        .r_beats_o (axi_dk_r_to_output)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_filtered_sys_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(`SMC_FAB.filtered_sys_axi_out_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_filtered_sys),
        .r_beats_o (axi_dk_r_filtered_sys)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (64),
        .EN_W_DATA_RULE (1'b1)
    ) u_sep_remap_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(`SMC_FAB.sep_axi_id_remap_req),
        `SMC_AXI_DK_R_IDLE(64),
        .w_beats_o (axi_dk_w_sep_remap),
        .r_beats_o (axi_dk_r_sep_remap)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (32),
        .EN_W_DATA_RULE (1'b1)
    ) u_external_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(u_dut.u_smc.smc_external_req_o),
        `SMC_AXI_DK_R_IDLE(32),
        .w_beats_o (axi_dk_w_external),
        .r_beats_o (axi_dk_r_external)
    );

    smc_axi_data_known_sva #(
        .DATA_WIDTH     (32),
        .EN_W_DATA_RULE (1'b1)
    ) u_efuse_bank_data_sva (
        .aclk      (clk_smc),
        .aresetn   (rst_primary_smc_clk_no),
        .en_i      (`SMC_AXI_SVA_ON),
        `SMC_AXI_DK_W(u_dut.u_smc.efuse_bank_ctrl_req_o),
        `SMC_AXI_DK_R_IDLE(32),
        .w_beats_o (axi_dk_w_efuse_bank),
        .r_beats_o (axi_dk_r_efuse_bank)
    );

    // No SMC-internal AXI4 master issues an atomic transaction: AWATOP is 0
    // whenever AWVALID is high on each of them. The rules are two-state and
    // live on both simulators.
`include "ocah_sva_macros.svh"

    if (1) begin : gen_cpu_mmio_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && u_dut.u_smc.cpu_axi_mmio_port_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_CPU_MMIO,
                         u_dut.u_smc.cpu_axi_mmio_port_req.aw_valid
                         |-> u_dut.u_smc.cpu_axi_mmio_port_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_cpu_front_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && u_dut.u_smc.cpu_axi_front_port_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_CPU_FRONT,
                         u_dut.u_smc.cpu_axi_front_port_req.aw_valid
                         |-> u_dut.u_smc.cpu_axi_front_port_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_dma_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && `SMC_BASE.axi_data_accel_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_DMA,
                         `SMC_BASE.axi_data_accel_req.aw_valid
                         |-> `SMC_BASE.axi_data_accel_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_dma_ctrl_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && `SMC_BASE.axi_data_accel_ctrl_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_DMA_CTRL,
                         `SMC_BASE.axi_data_accel_ctrl_req.aw_valid
                         |-> `SMC_BASE.axi_data_accel_ctrl_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_local_out_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && `SMC_FAB.axi_local_out_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_LOCAL_OUT,
                         `SMC_FAB.axi_local_out_req.aw_valid
                         |-> `SMC_FAB.axi_local_out_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_to_output_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && `SMC_FAB.axi_to_output_fabric_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_TO_OUTPUT,
                         `SMC_FAB.axi_to_output_fabric_req.aw_valid
                         |-> `SMC_FAB.axi_to_output_fabric_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_filtered_sys_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && `SMC_FAB.filtered_sys_axi_out_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_FILTERED_SYS,
                         `SMC_FAB.filtered_sys_axi_out_req.aw_valid
                         |-> `SMC_FAB.filtered_sys_axi_out_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_sep_remap_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && `SMC_FAB.sep_axi_id_remap_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_SEP_REMAP,
                         `SMC_FAB.sep_axi_id_remap_req.aw_valid
                         |-> `SMC_FAB.sep_axi_id_remap_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end

    if (1) begin : gen_sys_out_atop_sva
        int unsigned aw_evaluated;
        always_ff @(posedge clk_smc) begin
            if ((rst_primary_smc_clk_no && output_axi_req.aw_valid) === 1'b1)
                aw_evaluated <= aw_evaluated + 1;
        end
        `OCAH_SVA_ASSERT(SMC_AXI_AWATOP_ZERO_SYS_OUT,
                         output_axi_req.aw_valid
                         |-> output_axi_req.aw.atop == '0,
                         clk_smc, !rst_primary_smc_clk_no)
    end
    // Own-reset observation for the partial-reset leaf: the edges each
    // own-domain checker spent with its reset low, the edges at which the
    // condition of one of their live <CH>_VALID_RESET_LOW rules held (the
    // MMIO instance's B and R rules are off), the AW/W/AR valids of the CPU
    // MMIO master on the first edge that sampled the uncore reset low, the
    // AW/AR handshakes the front-port checker graded while the core reset was
    // low, and the CPU MMIO responses (one per B and per R carrying RLAST)
    // split by OKAY.
`define SMC_AXI_ANY_VALID(REQ, RSP) \
        ((REQ.aw_valid || REQ.w_valid || REQ.ar_valid || RSP.b_valid || RSP.r_valid) === 1'b1)
`define SMC_AXI_REQ_VALID(REQ) ((REQ.aw_valid || REQ.w_valid || REQ.ar_valid) === 1'b1)
    logic        cpu_uncore_rst_q, misc_warm_rst_q;
    int unsigned axi_uncore_rst_edges, axi_misc_warm_rst_edges, axi_own_rst_valid_hits;
    int unsigned cpu_mmio_msr_first_edges, axi_cpu_front_core_held_hs;
    int unsigned cpu_mmio_rsp_okay, cpu_mmio_rsp_err;
    logic [2:0]  cpu_mmio_msr_first_edge_valid;  // {AWVALID, WVALID, ARVALID}
    always_ff @(posedge clk_smc) begin
        cpu_uncore_rst_q <= tb_cpu_uncore_reset_n;
        misc_warm_rst_q <= misc_warm_rst_n;
        if (`SMC_AXI_UNCORE_RST_ON && tb_cpu_uncore_reset_n === 1'b0) begin
            axi_uncore_rst_edges <= axi_uncore_rst_edges + 1;
            if (cpu_uncore_rst_q === 1'b1) begin
                cpu_mmio_msr_first_edges      <= cpu_mmio_msr_first_edges + 1;
                cpu_mmio_msr_first_edge_valid <= {u_dut.u_smc.cpu_axi_mmio_port_req.aw_valid,
                                                  u_dut.u_smc.cpu_axi_mmio_port_req.w_valid,
                                                  u_dut.u_smc.cpu_axi_mmio_port_req.ar_valid};
            end
            if (cpu_uncore_rst_q === 1'b0 &&
                `SMC_AXI_REQ_VALID(u_dut.u_smc.cpu_axi_mmio_port_req))
                axi_own_rst_valid_hits <= axi_own_rst_valid_hits + 1;
        end
        if (`SMC_AXI_SVA_ON && !cpu_reset_probe && tb_cpu_core_reset_n === 1'b0 &&
            `SMC_AXI_HS(u_dut.u_smc.cpu_axi_front_port_req,
                        u_dut.u_smc.cpu_axi_front_port_resp))
            axi_cpu_front_core_held_hs <= axi_cpu_front_core_held_hs + 1;
        if (`SMC_AXI_SVA_ON) begin
            if ((u_dut.u_smc.cpu_axi_mmio_port_resp.b_valid &&
                 u_dut.u_smc.cpu_axi_mmio_port_req.b_ready) === 1'b1) begin
                if (u_dut.u_smc.cpu_axi_mmio_port_resp.b.resp === 2'b00)
                    cpu_mmio_rsp_okay <= cpu_mmio_rsp_okay + 1;
                else cpu_mmio_rsp_err <= cpu_mmio_rsp_err + 1;
            end
            if ((u_dut.u_smc.cpu_axi_mmio_port_resp.r_valid &&
                 u_dut.u_smc.cpu_axi_mmio_port_req.r_ready &&
                 u_dut.u_smc.cpu_axi_mmio_port_resp.r.last) === 1'b1) begin
                if (u_dut.u_smc.cpu_axi_mmio_port_resp.r.resp === 2'b00)
                    cpu_mmio_rsp_okay <= cpu_mmio_rsp_okay + 1;
                else cpu_mmio_rsp_err <= cpu_mmio_rsp_err + 1;
            end
        end
        if (`SMC_AXI_MISC_WARM_ON && misc_warm_rst_n === 1'b0) begin
            axi_misc_warm_rst_edges <= axi_misc_warm_rst_edges + 1;
            if (`SMC_AXI_ANY_VALID(misc_warm_req, misc_warm_resp))
                axi_own_rst_valid_hits <= axi_own_rst_valid_hits + 1;
        end
    end

    // READY stalls each checker graded while enabled: AW, W and AR count
    // VALID && !READY with the subordinate's READY, B and R with the
    // manager's READY.
`define SMC_AXI_STALL(CNT, EN, REQ, RSP)                                           \
        if (EN) begin                                                                  \
            if ((REQ.aw_valid && !RSP.aw_ready) === 1'b1) CNT[0] <= CNT[0] + 1;  \
            if ((REQ.w_valid && !RSP.w_ready) === 1'b1) CNT[1] <= CNT[1] + 1;    \
            if ((RSP.b_valid && !REQ.b_ready) === 1'b1) CNT[2] <= CNT[2] + 1;    \
            if ((REQ.ar_valid && !RSP.ar_ready) === 1'b1) CNT[3] <= CNT[3] + 1;  \
            if ((RSP.r_valid && !REQ.r_ready) === 1'b1) CNT[4] <= CNT[4] + 1;    \
        end
`define SMC_AXI_STALL_SUM(CNT) (CNT[0] + CNT[1] + CNT[2] + CNT[3] + CNT[4])
`define SMC_AXI_STALL_ARGS(CNT) CNT[0], CNT[1], CNT[2], CNT[3], CNT[4]
`define SMC_AXI_STALL_UNPLACED(TOK, CNT, INST)                                    \
        if (`SMC_AXI_STALL_SUM(CNT) == 0)                                              \
            $display("OBS-AXI-STALL-UNPLACED: %s=aw/w/b/ar/r all 0 instance=%s", TOK, INST)

    int unsigned axi_stall_sys_in[5];  // {aw, w, b, ar, r}
    int unsigned axi_stall_jtag_in[5];
    int unsigned axi_stall_sep_in[5];
    int unsigned axi_stall_sys_out[5];
    int unsigned axi_stall_cpu_front[5];
    int unsigned axi_stall_cpu_mmio[5];
    int unsigned axi_stall_otp_jtag[5];
    int unsigned axi_stall_dtp_csr[5];
    int unsigned axi_stall_log_engine[5];
    int unsigned axi_stall_periph[5];
    int unsigned axi_stall_cpu_mmio_uncore_rst[5];
    int unsigned axi_stall_misc_warm[5];
    int unsigned axi_stall_dma[5];
    int unsigned axi_stall_dma_ctrl[5];
    int unsigned axi_stall_dfx_csr[5];
    int unsigned axi_stall_cpu_ctrl[5];
    int unsigned axi_stall_ar_ctrl[5];
    int unsigned axi_stall_mr_ctrl[5];
    int unsigned axi_stall_xr_ctrl[5];
    int unsigned axi_stall_infilt_ctrl[5];
    int unsigned axi_stall_outfilt_ctrl[5];
    int unsigned axi_stall_mailbox[5];
    int unsigned axi_stall_base_config[5];
    int unsigned axi_stall_local_out[5];
    int unsigned axi_stall_to_output[5];
    int unsigned axi_stall_filtered_sys[5];
    int unsigned axi_stall_sep_remap[5];
    int unsigned axi_stall_external[5];
    int unsigned axi_stall_efuse_bank[5];

    // AW and AR handshakes each checker graded.
    int unsigned axi_hs_sys_in, axi_hs_jtag_in, axi_hs_sep_in, axi_hs_sys_out;
    int unsigned axi_hs_cpu_front, axi_hs_cpu_mmio, axi_hs_otp_jtag, axi_hs_dtp_csr;
    int unsigned axi_hs_log_engine, axi_hs_periph;
    int unsigned axi_hs_cpu_mmio_uncore_rst, axi_hs_misc_warm;
    int unsigned axi_hs_dma, axi_hs_dma_ctrl, axi_hs_dfx_csr, axi_hs_ar_ctrl;
    int unsigned axi_hs_cpu_ctrl;
    int unsigned axi_hs_mr_ctrl, axi_hs_xr_ctrl, axi_hs_infilt_ctrl, axi_hs_outfilt_ctrl;
    int unsigned axi_hs_mailbox, axi_hs_base_config, axi_hs_local_out, axi_hs_to_output;
    int unsigned axi_hs_filtered_sys, axi_hs_sep_remap, axi_hs_external, axi_hs_efuse_bank;
    always_ff @(posedge clk_smc) begin
        if (`SMC_AXI_SVA_ON && sys_in_axi_sva_armed &&
            `SMC_AXI_HS(sys_axi_in_req, sys_axi_in_resp))
            axi_hs_sys_in <= axi_hs_sys_in + 1;
        if (`SMC_AXI_SVA_ON && jtag_in_axi_sva_armed &&
            `SMC_AXI_HS(jtag_axi_in_req, jtag_axi_in_resp))
            axi_hs_jtag_in <= axi_hs_jtag_in + 1;
        if (`SMC_AXI_SVA_ON && sep_in_axi_sva_armed &&
            `SMC_AXI_HS(sep_axi_in_req, sep_axi_in_resp))
            axi_hs_sep_in <= axi_hs_sep_in + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(output_axi_req, output_axi_resp))
            axi_hs_sys_out <= axi_hs_sys_out + 1;
        if (`SMC_AXI_SVA_ON && !cpu_reset_probe &&
            `SMC_AXI_HS(u_dut.u_smc.cpu_axi_front_port_req,
                        u_dut.u_smc.cpu_axi_front_port_resp))
            axi_hs_cpu_front <= axi_hs_cpu_front + 1;
        if (`SMC_AXI_SVA_ON && !cpu_reset_probe &&
            `SMC_AXI_HS(u_dut.u_smc.cpu_axi_mmio_port_req,
                        u_dut.u_smc.cpu_axi_mmio_port_resp))
            axi_hs_cpu_mmio <= axi_hs_cpu_mmio + 1;
        if (`SMC_AXI_SVA_ON && otp_jtag_axil_sva_armed &&
            `SMC_AXI_HS(ej_axi_req, ej_axi_resp))
            axi_hs_otp_jtag <= axi_hs_otp_jtag + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(axil_dtp_csr_req, axil_dtp_csr_resp))
            axi_hs_dtp_csr <= axi_hs_dtp_csr + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(u_dut.u_smc.axil_log_engine_req,
                                           u_dut.u_smc.axil_log_engine_resp))
            axi_hs_log_engine <= axi_hs_log_engine + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(u_dut.u_smc.axil_peripherals_req,
                                           u_dut.u_smc.axil_peripherals_resp))
            axi_hs_periph <= axi_hs_periph + 1;
        if (`SMC_AXI_UNCORE_RST_ON &&
            `SMC_AXI_HS(u_dut.u_smc.cpu_axi_mmio_port_req,
                        u_dut.u_smc.cpu_axi_mmio_port_resp))
            axi_hs_cpu_mmio_uncore_rst <= axi_hs_cpu_mmio_uncore_rst + 1;
        if (`SMC_AXI_MISC_WARM_ON && `SMC_AXI_HS(misc_warm_req, misc_warm_resp))
            axi_hs_misc_warm <= axi_hs_misc_warm + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axi_data_accel_req,
                                           `SMC_BASE.axi_data_accel_resp))
            axi_hs_dma <= axi_hs_dma + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axi_data_accel_ctrl_req,
                                           `SMC_BASE.axi_data_accel_ctrl_rsp))
            axi_hs_dma_ctrl <= axi_hs_dma_ctrl + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_dfx_csr_req, `SMC_BASE.axil_dfx_csr_resp))
            axi_hs_dfx_csr <= axi_hs_dfx_csr + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(u_dut.u_smc.cpu_axil_cpu_ctrl_req, u_dut.u_smc.cpu_axil_cpu_ctrl_resp))
            axi_hs_cpu_ctrl <= axi_hs_cpu_ctrl + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_aR_ctrl_req, `SMC_BASE.axil_aR_ctrl_resp))
            axi_hs_ar_ctrl <= axi_hs_ar_ctrl + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_mR_ctrl_req, `SMC_BASE.axil_mR_ctrl_resp))
            axi_hs_mr_ctrl <= axi_hs_mr_ctrl + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_xR_ctrl_req, `SMC_BASE.axil_xR_ctrl_resp))
            axi_hs_xr_ctrl <= axi_hs_xr_ctrl + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_inbound_filter_ctrl_req,
                                           `SMC_BASE.axil_inbound_filter_ctrl_resp))
            axi_hs_infilt_ctrl <= axi_hs_infilt_ctrl + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_outbound_filter_ctrl_req,
                                           `SMC_BASE.axil_outbound_filter_ctrl_resp))
            axi_hs_outfilt_ctrl <= axi_hs_outfilt_ctrl + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_mailbox_req, `SMC_BASE.axil_mailbox_resp))
            axi_hs_mailbox <= axi_hs_mailbox + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_BASE.axil_smc_base_config_req,
                                           `SMC_BASE.axil_smc_base_config_resp))
            axi_hs_base_config <= axi_hs_base_config + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_FAB.axi_local_out_req, `SMC_FAB.axi_local_out_resp))
            axi_hs_local_out <= axi_hs_local_out + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_FAB.axi_to_output_fabric_req,
                                           `SMC_FAB.axi_to_output_fabric_resp))
            axi_hs_to_output <= axi_hs_to_output + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_FAB.filtered_sys_axi_out_req,
                                           `SMC_FAB.filtered_sys_axi_out_resp))
            axi_hs_filtered_sys <= axi_hs_filtered_sys + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(`SMC_FAB.sep_axi_id_remap_req,
                                           `SMC_FAB.sep_axi_id_remap_resp))
            axi_hs_sep_remap <= axi_hs_sep_remap + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(u_dut.u_smc.smc_external_req_o,
                                           u_dut.u_smc.smc_external_resp_i))
            axi_hs_external <= axi_hs_external + 1;
        if (`SMC_AXI_SVA_ON && `SMC_AXI_HS(u_dut.u_smc.efuse_bank_ctrl_req_o,
                                           u_dut.u_smc.efuse_bank_ctrl_resp_i))
            axi_hs_efuse_bank <= axi_hs_efuse_bank + 1;
        `SMC_AXI_STALL(axi_stall_sys_in, `SMC_AXI_SVA_ON && sys_in_axi_sva_armed,
                       sys_axi_in_req,
                       sys_axi_in_resp)
        `SMC_AXI_STALL(axi_stall_jtag_in, `SMC_AXI_SVA_ON && jtag_in_axi_sva_armed,
                       jtag_axi_in_req,
                       jtag_axi_in_resp)
        `SMC_AXI_STALL(axi_stall_sep_in, `SMC_AXI_SVA_ON && sep_in_axi_sva_armed,
                       sep_axi_in_req,
                       sep_axi_in_resp)
        `SMC_AXI_STALL(axi_stall_sys_out, `SMC_AXI_SVA_ON,
                       output_axi_req,
                       output_axi_resp)
        `SMC_AXI_STALL(axi_stall_cpu_front, `SMC_AXI_SVA_ON && !cpu_reset_probe,
                       u_dut.u_smc.cpu_axi_front_port_req,
                       u_dut.u_smc.cpu_axi_front_port_resp)
        `SMC_AXI_STALL(axi_stall_cpu_mmio, `SMC_AXI_SVA_ON && !cpu_reset_probe,
                       u_dut.u_smc.cpu_axi_mmio_port_req,
                       u_dut.u_smc.cpu_axi_mmio_port_resp)
        `SMC_AXI_STALL(axi_stall_otp_jtag, `SMC_AXI_SVA_ON && otp_jtag_axil_sva_armed,
                       ej_axi_req,
                       ej_axi_resp)
        `SMC_AXI_STALL(axi_stall_dtp_csr, `SMC_AXI_SVA_ON,
                       axil_dtp_csr_req,
                       axil_dtp_csr_resp)
        `SMC_AXI_STALL(axi_stall_log_engine, `SMC_AXI_SVA_ON,
                       u_dut.u_smc.axil_log_engine_req,
                       u_dut.u_smc.axil_log_engine_resp)
        `SMC_AXI_STALL(axi_stall_periph, `SMC_AXI_SVA_ON,
                       u_dut.u_smc.axil_peripherals_req,
                       u_dut.u_smc.axil_peripherals_resp)
        `SMC_AXI_STALL(axi_stall_cpu_mmio_uncore_rst, `SMC_AXI_UNCORE_RST_ON,
                       u_dut.u_smc.cpu_axi_mmio_port_req,
                       u_dut.u_smc.cpu_axi_mmio_port_resp)
        `SMC_AXI_STALL(axi_stall_misc_warm, `SMC_AXI_MISC_WARM_ON,
                       misc_warm_req,
                       misc_warm_resp)
        `SMC_AXI_STALL(axi_stall_dma, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axi_data_accel_req,
                       `SMC_BASE.axi_data_accel_resp)
        `SMC_AXI_STALL(axi_stall_dma_ctrl, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axi_data_accel_ctrl_req,
                       `SMC_BASE.axi_data_accel_ctrl_rsp)
        `SMC_AXI_STALL(axi_stall_dfx_csr, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_dfx_csr_req,
                       `SMC_BASE.axil_dfx_csr_resp)
        `SMC_AXI_STALL(axi_stall_cpu_ctrl, `SMC_AXI_SVA_ON,
                       u_dut.u_smc.cpu_axil_cpu_ctrl_req,
                       u_dut.u_smc.cpu_axil_cpu_ctrl_resp)
        `SMC_AXI_STALL(axi_stall_ar_ctrl, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_aR_ctrl_req,
                       `SMC_BASE.axil_aR_ctrl_resp)
        `SMC_AXI_STALL(axi_stall_mr_ctrl, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_mR_ctrl_req,
                       `SMC_BASE.axil_mR_ctrl_resp)
        `SMC_AXI_STALL(axi_stall_xr_ctrl, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_xR_ctrl_req,
                       `SMC_BASE.axil_xR_ctrl_resp)
        `SMC_AXI_STALL(axi_stall_infilt_ctrl, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_inbound_filter_ctrl_req,
                       `SMC_BASE.axil_inbound_filter_ctrl_resp)
        `SMC_AXI_STALL(axi_stall_outfilt_ctrl, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_outbound_filter_ctrl_req,
                       `SMC_BASE.axil_outbound_filter_ctrl_resp)
        `SMC_AXI_STALL(axi_stall_mailbox, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_mailbox_req,
                       `SMC_BASE.axil_mailbox_resp)
        `SMC_AXI_STALL(axi_stall_base_config, `SMC_AXI_SVA_ON,
                       `SMC_BASE.axil_smc_base_config_req,
                       `SMC_BASE.axil_smc_base_config_resp)
        `SMC_AXI_STALL(axi_stall_local_out, `SMC_AXI_SVA_ON,
                       `SMC_FAB.axi_local_out_req,
                       `SMC_FAB.axi_local_out_resp)
        `SMC_AXI_STALL(axi_stall_to_output, `SMC_AXI_SVA_ON,
                       `SMC_FAB.axi_to_output_fabric_req,
                       `SMC_FAB.axi_to_output_fabric_resp)
        `SMC_AXI_STALL(axi_stall_filtered_sys, `SMC_AXI_SVA_ON,
                       `SMC_FAB.filtered_sys_axi_out_req,
                       `SMC_FAB.filtered_sys_axi_out_resp)
        `SMC_AXI_STALL(axi_stall_sep_remap, `SMC_AXI_SVA_ON,
                       `SMC_FAB.sep_axi_id_remap_req,
                       `SMC_FAB.sep_axi_id_remap_resp)
        `SMC_AXI_STALL(axi_stall_external, `SMC_AXI_SVA_ON,
                       u_dut.u_smc.smc_external_req_o,
                       u_dut.u_smc.smc_external_resp_i)
        `SMC_AXI_STALL(axi_stall_efuse_bank, `SMC_AXI_SVA_ON,
                       u_dut.u_smc.efuse_bank_ctrl_req_o,
                       u_dut.u_smc.efuse_bank_ctrl_resp_i)
    end
    final begin
        $display("CHK-AXI-SVA-SYS-IN: aw_ar_handshakes=%0d instance=u_sys_in_axi_sva",
                 axi_hs_sys_in);
        $display("CHK-AXI-SVA-JTAG-IN: aw_ar_handshakes=%0d instance=u_jtag_in_axi_sva",
                 axi_hs_jtag_in);
        $display("CHK-AXI-SVA-SEP-IN: aw_ar_handshakes=%0d instance=u_sep_in_axi_sva",
                 axi_hs_sep_in);
        $display("CHK-AXI-SVA-SYS-OUT: aw_ar_handshakes=%0d instance=u_sys_out_axi_sva",
                 axi_hs_sys_out);
        $display("CHK-AXI-SVA-CPU-FRONT: aw_ar_handshakes=%0d instance=u_cpu_front_axi_sva",
                 axi_hs_cpu_front);
        $display("CHK-AXI-SVA-CPU-MMIO: aw_ar_handshakes=%0d instance=u_cpu_mmio_axi_sva",
                 axi_hs_cpu_mmio);
        $display("CHK-AXI-SVA-OTP-JTAG: aw_ar_handshakes=%0d instance=u_otp_jtag_axil_sva",
                 axi_hs_otp_jtag);
        $display("CHK-AXI-SVA-DTP-CSR: aw_ar_handshakes=%0d instance=u_dtp_csr_axil_sva",
                 axi_hs_dtp_csr);
        $display("CHK-AXI-SVA-LOG-ENGINE: aw_ar_handshakes=%0d instance=u_log_engine_axil_sva",
                 axi_hs_log_engine);
        $display("CHK-AXI-SVA-PERIPH: aw_ar_handshakes=%0d instance=u_periph_axil_sva",
                 axi_hs_periph);
        $display("CHK-AXI-SVA-CPU-MMIO-UNCORE-RST: aw_ar_handshakes=%0d instance=%s",
                 axi_hs_cpu_mmio_uncore_rst, "u_cpu_mmio_uncore_rst_axi_sva");
        $display("CHK-AXI-SVA-MISC-WARM: aw_ar_handshakes=%0d instance=u_misc_warm_axil_sva",
                 axi_hs_misc_warm);
        $display("CHK-AXI-SVA-DMA: aw_ar_handshakes=%0d instance=u_dma_axi_sva",
                 axi_hs_dma);
        $display("CHK-AXI-SVA-DMA-CTRL: aw_ar_handshakes=%0d instance=u_dma_ctrl_axi_sva",
                 axi_hs_dma_ctrl);
        $display("CHK-AXI-SVA-DFX-CSR: aw_ar_handshakes=%0d instance=u_dfx_csr_axil_sva",
                 axi_hs_dfx_csr);
        $display("CHK-AXI-SVA-CPU-CTRL: aw_ar_handshakes=%0d instance=u_cpu_ctrl_axil_sva",
                 axi_hs_cpu_ctrl);
        $display("CHK-AXI-SVA-AR-CTRL: aw_ar_handshakes=%0d instance=u_ar_ctrl_axil_sva",
                 axi_hs_ar_ctrl);
        $display("CHK-AXI-SVA-MR-CTRL: aw_ar_handshakes=%0d instance=u_mr_ctrl_axil_sva",
                 axi_hs_mr_ctrl);
        $display("CHK-AXI-SVA-XR-CTRL: aw_ar_handshakes=%0d instance=u_xr_ctrl_axil_sva",
                 axi_hs_xr_ctrl);
        $display("CHK-AXI-SVA-INFILT-CTRL: aw_ar_handshakes=%0d instance=u_infilt_ctrl_axil_sva",
                 axi_hs_infilt_ctrl);
        $display("CHK-AXI-SVA-OUTFILT-CTRL: aw_ar_handshakes=%0d instance=u_outfilt_ctrl_axil_sva",
                 axi_hs_outfilt_ctrl);
        $display("CHK-AXI-SVA-MAILBOX: aw_ar_handshakes=%0d instance=u_mailbox_axil_sva",
                 axi_hs_mailbox);
        $display("CHK-AXI-SVA-BASE-CONFIG: aw_ar_handshakes=%0d instance=u_base_config_axil_sva",
                 axi_hs_base_config);
        $display("CHK-AXI-SVA-LOCAL-OUT: aw_ar_handshakes=%0d instance=u_local_out_axi_sva",
                 axi_hs_local_out);
        $display("CHK-AXI-SVA-TO-OUTPUT: aw_ar_handshakes=%0d instance=u_to_output_axi_sva",
                 axi_hs_to_output);
        $display("CHK-AXI-SVA-FILTERED-SYS: aw_ar_handshakes=%0d instance=u_filtered_sys_axi_sva",
                 axi_hs_filtered_sys);
        $display("CHK-AXI-SVA-SEP-REMAP: aw_ar_handshakes=%0d instance=u_sep_remap_axi_sva",
                 axi_hs_sep_remap);
        $display("CHK-AXI-SVA-EXTERNAL: aw_ar_handshakes=%0d instance=u_external_axil_sva",
                 axi_hs_external);
        $display("CHK-AXI-SVA-EFUSE-BANK: aw_ar_handshakes=%0d instance=u_efuse_bank_axil_sva",
                 axi_hs_efuse_bank);
        $display("OBS-G3-WIDTHS: dma=%0d/%0d/%0d dma_ctrl=%0d/%0d/%0d local_out=%0d/%0d/%0d %s",
                 SvaDmaAddrWidth, SvaDmaDataWidth, SvaDmaIdWidth, SvaDmaCtrlAddrWidth,
                 SvaDmaCtrlDataWidth, SvaDmaCtrlIdWidth, SvaLocalOutAddrWidth,
                 SvaLocalOutDataWidth, SvaLocalOutIdWidth,
                 $sformatf("to_output=%0d/%0d/%0d filtered_sys=%0d/%0d/%0d %s",
                           SvaToOutputAddrWidth, SvaToOutputDataWidth, SvaToOutputIdWidth,
                           SvaFilteredSysAddrWidth, SvaFilteredSysDataWidth,
                           SvaFilteredSysIdWidth,
                           $sformatf("sep_remap=%0d/%0d/%0d csr_lite=%0d/%0d boundary_lite=%0d/%0d",
                                     SvaSepRemapAddrWidth, SvaSepRemapDataWidth,
                                     SvaSepRemapIdWidth, SvaCsrLiteAddrWidth,
                                     SvaCsrLiteDataWidth, SvaBoundaryLiteAddrWidth,
                                     SvaBoundaryLiteDataWidth)));
        if ($test$plusargs("axi_sva_need_sys_in") && axi_hs_sys_in == 0)
            $error("%s", {"u_sys_in_axi_sva: +axi_sva_need_sys_in, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_jtag_in") && axi_hs_jtag_in == 0)
            $error("%s", {"u_jtag_in_axi_sva: +axi_sva_need_jtag_in, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_sep_in") && axi_hs_sep_in == 0)
            $error("%s", {"u_sep_in_axi_sva: +axi_sva_need_sep_in, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_sys_out") && axi_hs_sys_out == 0)
            $error("%s", {"u_sys_out_axi_sva: +axi_sva_need_sys_out, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_cpu_front") && axi_hs_cpu_front == 0)
            $error("%s", {"u_cpu_front_axi_sva: +axi_sva_need_cpu_front, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_cpu_mmio") && axi_hs_cpu_mmio == 0)
            $error("%s", {"u_cpu_mmio_axi_sva: +axi_sva_need_cpu_mmio, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_otp_jtag") && axi_hs_otp_jtag == 0)
            $error("%s", {"u_otp_jtag_axil_sva: +axi_sva_need_otp_jtag, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_dtp_csr") && axi_hs_dtp_csr == 0)
            $error("%s", {"u_dtp_csr_axil_sva: +axi_sva_need_dtp_csr, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_log_engine") && axi_hs_log_engine == 0)
            $error("%s", {"u_log_engine_axil_sva: +axi_sva_need_log_engine, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_periph") && axi_hs_periph == 0)
            $error("%s", {"u_periph_axil_sva: +axi_sva_need_periph, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_cpu_mmio_uncore_rst") && axi_hs_cpu_mmio_uncore_rst == 0)
            $error("%s", {"u_cpu_mmio_uncore_rst_axi_sva: ",
                          "+axi_sva_need_cpu_mmio_uncore_rst, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_misc_warm") && axi_hs_misc_warm == 0)
            $error("%s", {"u_misc_warm_axil_sva: +axi_sva_need_misc_warm, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_dma") && axi_hs_dma == 0)
            $error("%s", {"u_dma_axi_sva: +axi_sva_need_dma, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_dma_ctrl") && axi_hs_dma_ctrl == 0)
            $error("%s", {"u_dma_ctrl_axi_sva: +axi_sva_need_dma_ctrl, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_dfx_csr") && axi_hs_dfx_csr == 0)
            $error("%s", {"u_dfx_csr_axil_sva: +axi_sva_need_dfx_csr, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_cpu_ctrl") && axi_hs_cpu_ctrl == 0)
            $error("%s", {"u_cpu_ctrl_axil_sva: +axi_sva_need_cpu_ctrl, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_ar_ctrl") && axi_hs_ar_ctrl == 0)
            $error("%s", {"u_ar_ctrl_axil_sva: +axi_sva_need_ar_ctrl, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_mr_ctrl") && axi_hs_mr_ctrl == 0)
            $error("%s", {"u_mr_ctrl_axil_sva: +axi_sva_need_mr_ctrl, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_xr_ctrl") && axi_hs_xr_ctrl == 0)
            $error("%s", {"u_xr_ctrl_axil_sva: +axi_sva_need_xr_ctrl, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_infilt_ctrl") && axi_hs_infilt_ctrl == 0)
            $error("%s", {"u_infilt_ctrl_axil_sva: +axi_sva_need_infilt_ctrl, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_outfilt_ctrl") && axi_hs_outfilt_ctrl == 0)
            $error("%s", {"u_outfilt_ctrl_axil_sva: +axi_sva_need_outfilt_ctrl, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_mailbox") && axi_hs_mailbox == 0)
            $error("%s", {"u_mailbox_axil_sva: +axi_sva_need_mailbox, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_base_config") && axi_hs_base_config == 0)
            $error("%s", {"u_base_config_axil_sva: +axi_sva_need_base_config, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_local_out") && axi_hs_local_out == 0)
            $error("%s", {"u_local_out_axi_sva: +axi_sva_need_local_out, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_to_output") && axi_hs_to_output == 0)
            $error("%s", {"u_to_output_axi_sva: +axi_sva_need_to_output, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_filtered_sys") && axi_hs_filtered_sys == 0)
            $error("%s", {"u_filtered_sys_axi_sva: +axi_sva_need_filtered_sys, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_sep_remap") && axi_hs_sep_remap == 0)
            $error("%s", {"u_sep_remap_axi_sva: +axi_sva_need_sep_remap, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_external") && axi_hs_external == 0)
            $error("%s", {"u_external_axil_sva: +axi_sva_need_external, ",
                          "but no AW or AR handshake was graded"});
        if ($test$plusargs("axi_sva_need_efuse_bank") && axi_hs_efuse_bank == 0)
            $error("%s", {"u_efuse_bank_axil_sva: +axi_sva_need_efuse_bank, ",
                          "but no AW or AR handshake was graded"});
        $display("CHK-AXI-DATA-KNOWN-W: instances=%0d beats_checked=%0d", 13,
                 axi_dk_w_sys_out + axi_dk_w_cpu_mmio + axi_dk_w_dtp_csr + axi_dk_w_log_engine +
                 axi_dk_w_cpu_mmio_uncore_rst + axi_dk_w_dma + axi_dk_w_dma_ctrl +
                 axi_dk_w_local_out + axi_dk_w_to_output + axi_dk_w_filtered_sys +
                 axi_dk_w_sep_remap + axi_dk_w_external + axi_dk_w_efuse_bank);
        $display("CHK-AXI-DATA-KNOWN-R: instances=%0d beats_checked=%0d", 16,
                 axi_dk_r_sys_in + axi_dk_r_jtag_in + axi_dk_r_sep_in + axi_dk_r_cpu_front +
                 axi_dk_r_otp_jtag + axi_dk_r_periph + axi_dk_r_misc_warm + axi_dk_r_dfx_csr +
                 axi_dk_r_ar_ctrl + axi_dk_r_mr_ctrl + axi_dk_r_xr_ctrl + axi_dk_r_infilt_ctrl +
                 axi_dk_r_outfilt_ctrl + axi_dk_r_mailbox + axi_dk_r_base_config +
                 axi_dk_r_cpu_ctrl);
        $display("INFO-AXI-DATA-KNOWN-SYS-IN: w_beats=%0d r_beats=%0d",
                 axi_dk_w_sys_in, axi_dk_r_sys_in);
        $display("INFO-AXI-DATA-KNOWN-JTAG-IN: w_beats=%0d r_beats=%0d",
                 axi_dk_w_jtag_in, axi_dk_r_jtag_in);
        $display("INFO-AXI-DATA-KNOWN-SEP-IN: w_beats=%0d r_beats=%0d",
                 axi_dk_w_sep_in, axi_dk_r_sep_in);
        $display("INFO-AXI-DATA-KNOWN-SYS-OUT: w_beats=%0d r_beats=%0d",
                 axi_dk_w_sys_out, axi_dk_r_sys_out);
        $display("INFO-AXI-DATA-KNOWN-CPU-FRONT: w_beats=%0d r_beats=%0d",
                 axi_dk_w_cpu_front, axi_dk_r_cpu_front);
        $display("INFO-AXI-DATA-KNOWN-CPU-MMIO: w_beats=%0d r_beats=%0d",
                 axi_dk_w_cpu_mmio, axi_dk_r_cpu_mmio);
        $display("INFO-AXI-DATA-KNOWN-OTP-JTAG: w_beats=%0d r_beats=%0d",
                 axi_dk_w_otp_jtag, axi_dk_r_otp_jtag);
        $display("INFO-AXI-DATA-KNOWN-DTP-CSR: w_beats=%0d r_beats=%0d",
                 axi_dk_w_dtp_csr, axi_dk_r_dtp_csr);
        $display("INFO-AXI-DATA-KNOWN-LOG-ENGINE: w_beats=%0d r_beats=%0d",
                 axi_dk_w_log_engine, axi_dk_r_log_engine);
        $display("INFO-AXI-DATA-KNOWN-PERIPH: w_beats=%0d r_beats=%0d",
                 axi_dk_w_periph, axi_dk_r_periph);
        $display("INFO-AXI-DATA-KNOWN-CPU-MMIO-UNCORE-RST: w_beats=%0d r_beats=%0d",
                 axi_dk_w_cpu_mmio_uncore_rst, axi_dk_r_cpu_mmio_uncore_rst);
        $display("INFO-AXI-DATA-KNOWN-MISC-WARM: w_beats=%0d r_beats=%0d",
                 axi_dk_w_misc_warm, axi_dk_r_misc_warm);
        $display("INFO-AXI-DATA-KNOWN-DMA: w_beats=%0d r_beats=%0d",
                 axi_dk_w_dma, axi_dk_r_dma);
        $display("INFO-AXI-DATA-KNOWN-DMA-CTRL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_dma_ctrl, axi_dk_r_dma_ctrl);
        $display("INFO-AXI-DATA-KNOWN-DFX-CSR: w_beats=%0d r_beats=%0d",
                 axi_dk_w_dfx_csr, axi_dk_r_dfx_csr);
        $display("INFO-AXI-DATA-KNOWN-CPU-CTRL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_cpu_ctrl, axi_dk_r_cpu_ctrl);
        $display("INFO-AXI-DATA-KNOWN-AR-CTRL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_ar_ctrl, axi_dk_r_ar_ctrl);
        $display("INFO-AXI-DATA-KNOWN-MR-CTRL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_mr_ctrl, axi_dk_r_mr_ctrl);
        $display("INFO-AXI-DATA-KNOWN-XR-CTRL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_xr_ctrl, axi_dk_r_xr_ctrl);
        $display("INFO-AXI-DATA-KNOWN-INFILT-CTRL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_infilt_ctrl, axi_dk_r_infilt_ctrl);
        $display("INFO-AXI-DATA-KNOWN-OUTFILT-CTRL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_outfilt_ctrl, axi_dk_r_outfilt_ctrl);
        $display("INFO-AXI-DATA-KNOWN-MAILBOX: w_beats=%0d r_beats=%0d",
                 axi_dk_w_mailbox, axi_dk_r_mailbox);
        $display("INFO-AXI-DATA-KNOWN-BASE-CONFIG: w_beats=%0d r_beats=%0d",
                 axi_dk_w_base_config, axi_dk_r_base_config);
        $display("INFO-AXI-DATA-KNOWN-LOCAL-OUT: w_beats=%0d r_beats=%0d",
                 axi_dk_w_local_out, axi_dk_r_local_out);
        $display("INFO-AXI-DATA-KNOWN-TO-OUTPUT: w_beats=%0d r_beats=%0d",
                 axi_dk_w_to_output, axi_dk_r_to_output);
        $display("INFO-AXI-DATA-KNOWN-FILTERED-SYS: w_beats=%0d r_beats=%0d",
                 axi_dk_w_filtered_sys, axi_dk_r_filtered_sys);
        $display("INFO-AXI-DATA-KNOWN-SEP-REMAP: w_beats=%0d r_beats=%0d",
                 axi_dk_w_sep_remap, axi_dk_r_sep_remap);
        $display("INFO-AXI-DATA-KNOWN-EXTERNAL: w_beats=%0d r_beats=%0d",
                 axi_dk_w_external, axi_dk_r_external);
        $display("INFO-AXI-DATA-KNOWN-EFUSE-BANK: w_beats=%0d r_beats=%0d",
                 axi_dk_w_efuse_bank, axi_dk_r_efuse_bank);
        $display("CHK-AXI-STALL-SYS-IN: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_sys_in), "u_sys_in_axi_sva");
        $display("CHK-AXI-STALL-JTAG-IN: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_jtag_in), "u_jtag_in_axi_sva");
        $display("CHK-AXI-STALL-SEP-IN: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_sep_in), "u_sep_in_axi_sva");
        $display("CHK-AXI-STALL-SYS-OUT: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_sys_out), "u_sys_out_axi_sva");
        $display("CHK-AXI-STALL-CPU-FRONT: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_cpu_front), "u_cpu_front_axi_sva");
        $display("CHK-AXI-STALL-CPU-MMIO: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_cpu_mmio), "u_cpu_mmio_axi_sva");
        $display("CHK-AXI-STALL-OTP-JTAG: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_otp_jtag), "u_otp_jtag_axil_sva");
        $display("CHK-AXI-STALL-DTP-CSR: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_dtp_csr), "u_dtp_csr_axil_sva");
        $display("CHK-AXI-STALL-LOG-ENGINE: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_log_engine), "u_log_engine_axil_sva");
        $display("CHK-AXI-STALL-PERIPH: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_periph), "u_periph_axil_sva");
        $display("CHK-AXI-STALL-CPU-MMIO-UNCORE-RST: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_cpu_mmio_uncore_rst),
                 "u_cpu_mmio_uncore_rst_axi_sva");
        $display("CHK-AXI-STALL-MISC-WARM: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_misc_warm), "u_misc_warm_axil_sva");
        $display("CHK-AXI-STALL-DMA: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_dma), "u_dma_axi_sva");
        $display("CHK-AXI-STALL-DMA-CTRL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_dma_ctrl), "u_dma_ctrl_axi_sva");
        $display("CHK-AXI-STALL-DFX-CSR: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_dfx_csr), "u_dfx_csr_axil_sva");
        $display("CHK-AXI-STALL-CPU-CTRL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_cpu_ctrl), "u_cpu_ctrl_axil_sva");
        $display("CHK-AXI-STALL-AR-CTRL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_ar_ctrl), "u_ar_ctrl_axil_sva");
        $display("CHK-AXI-STALL-MR-CTRL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_mr_ctrl), "u_mr_ctrl_axil_sva");
        $display("CHK-AXI-STALL-XR-CTRL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_xr_ctrl), "u_xr_ctrl_axil_sva");
        $display("CHK-AXI-STALL-INFILT-CTRL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_infilt_ctrl), "u_infilt_ctrl_axil_sva");
        $display("CHK-AXI-STALL-OUTFILT-CTRL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_outfilt_ctrl), "u_outfilt_ctrl_axil_sva");
        $display("CHK-AXI-STALL-MAILBOX: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_mailbox), "u_mailbox_axil_sva");
        $display("CHK-AXI-STALL-BASE-CONFIG: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_base_config), "u_base_config_axil_sva");
        $display("CHK-AXI-STALL-LOCAL-OUT: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_local_out), "u_local_out_axi_sva");
        $display("CHK-AXI-STALL-TO-OUTPUT: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_to_output), "u_to_output_axi_sva");
        $display("CHK-AXI-STALL-FILTERED-SYS: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_filtered_sys), "u_filtered_sys_axi_sva");
        $display("CHK-AXI-STALL-SEP-REMAP: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_sep_remap), "u_sep_remap_axi_sva");
        $display("CHK-AXI-STALL-EXTERNAL: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_external), "u_external_axil_sva");
        $display("CHK-AXI-STALL-EFUSE-BANK: aw=%0d w=%0d b=%0d ar=%0d r=%0d instance=%s",
                 `SMC_AXI_STALL_ARGS(axi_stall_efuse_bank), "u_efuse_bank_axil_sva");
        $display("CHK-AXI-ATOP-ZERO-CPU-MMIO: aw_evaluated=%0d",
                 gen_cpu_mmio_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-CPU-FRONT: aw_evaluated=%0d",
                 gen_cpu_front_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-DMA: aw_evaluated=%0d",
                 gen_dma_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-DMA-CTRL: aw_evaluated=%0d",
                 gen_dma_ctrl_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-LOCAL-OUT: aw_evaluated=%0d",
                 gen_local_out_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-TO-OUTPUT: aw_evaluated=%0d",
                 gen_to_output_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-FILTERED-SYS: aw_evaluated=%0d",
                 gen_filtered_sys_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-SEP-REMAP: aw_evaluated=%0d",
                 gen_sep_remap_atop_sva.aw_evaluated);
        $display("CHK-AXI-ATOP-ZERO-SYS-OUT: aw_evaluated=%0d",
                 gen_sys_out_atop_sva.aw_evaluated);
        // A checker whose five READY-stall counters are all 0 graded no
        // back-pressure on its link in this run.
        `SMC_AXI_STALL_UNPLACED("SYS-IN", axi_stall_sys_in, "u_sys_in_axi_sva");
        `SMC_AXI_STALL_UNPLACED("JTAG-IN", axi_stall_jtag_in, "u_jtag_in_axi_sva");
        `SMC_AXI_STALL_UNPLACED("SEP-IN", axi_stall_sep_in, "u_sep_in_axi_sva");
        `SMC_AXI_STALL_UNPLACED("SYS-OUT", axi_stall_sys_out, "u_sys_out_axi_sva");
        `SMC_AXI_STALL_UNPLACED("CPU-FRONT", axi_stall_cpu_front, "u_cpu_front_axi_sva");
        `SMC_AXI_STALL_UNPLACED("CPU-MMIO", axi_stall_cpu_mmio, "u_cpu_mmio_axi_sva");
        `SMC_AXI_STALL_UNPLACED("OTP-JTAG", axi_stall_otp_jtag, "u_otp_jtag_axil_sva");
        `SMC_AXI_STALL_UNPLACED("DTP-CSR", axi_stall_dtp_csr, "u_dtp_csr_axil_sva");
        `SMC_AXI_STALL_UNPLACED("LOG-ENGINE", axi_stall_log_engine, "u_log_engine_axil_sva");
        `SMC_AXI_STALL_UNPLACED("PERIPH", axi_stall_periph, "u_periph_axil_sva");
        `SMC_AXI_STALL_UNPLACED("CPU-MMIO-UNCORE-RST", axi_stall_cpu_mmio_uncore_rst,
                                "u_cpu_mmio_uncore_rst_axi_sva");
        `SMC_AXI_STALL_UNPLACED("MISC-WARM", axi_stall_misc_warm, "u_misc_warm_axil_sva");
        `SMC_AXI_STALL_UNPLACED("DMA", axi_stall_dma, "u_dma_axi_sva");
        `SMC_AXI_STALL_UNPLACED("DMA-CTRL", axi_stall_dma_ctrl, "u_dma_ctrl_axi_sva");
        `SMC_AXI_STALL_UNPLACED("DFX-CSR", axi_stall_dfx_csr, "u_dfx_csr_axil_sva");
        `SMC_AXI_STALL_UNPLACED("CPU-CTRL", axi_stall_cpu_ctrl, "u_cpu_ctrl_axil_sva");
        `SMC_AXI_STALL_UNPLACED("AR-CTRL", axi_stall_ar_ctrl, "u_ar_ctrl_axil_sva");
        `SMC_AXI_STALL_UNPLACED("MR-CTRL", axi_stall_mr_ctrl, "u_mr_ctrl_axil_sva");
        `SMC_AXI_STALL_UNPLACED("XR-CTRL", axi_stall_xr_ctrl, "u_xr_ctrl_axil_sva");
        `SMC_AXI_STALL_UNPLACED("INFILT-CTRL", axi_stall_infilt_ctrl, "u_infilt_ctrl_axil_sva");
        `SMC_AXI_STALL_UNPLACED("OUTFILT-CTRL", axi_stall_outfilt_ctrl, "u_outfilt_ctrl_axil_sva");
        `SMC_AXI_STALL_UNPLACED("MAILBOX", axi_stall_mailbox, "u_mailbox_axil_sva");
        `SMC_AXI_STALL_UNPLACED("BASE-CONFIG", axi_stall_base_config, "u_base_config_axil_sva");
        `SMC_AXI_STALL_UNPLACED("LOCAL-OUT", axi_stall_local_out, "u_local_out_axi_sva");
        `SMC_AXI_STALL_UNPLACED("TO-OUTPUT", axi_stall_to_output, "u_to_output_axi_sva");
        `SMC_AXI_STALL_UNPLACED("FILTERED-SYS", axi_stall_filtered_sys, "u_filtered_sys_axi_sva");
        `SMC_AXI_STALL_UNPLACED("SEP-REMAP", axi_stall_sep_remap, "u_sep_remap_axi_sva");
        `SMC_AXI_STALL_UNPLACED("EXTERNAL", axi_stall_external, "u_external_axil_sva");
        `SMC_AXI_STALL_UNPLACED("EFUSE-BANK", axi_stall_efuse_bank, "u_efuse_bank_axil_sva");
        $write("OBS-G10-ATOP-SPEC:");
        $write(" CPU-MMIO=aw_evaluated=%0d", gen_cpu_mmio_atop_sva.aw_evaluated);
        $write(" CPU-FRONT=aw_evaluated=%0d", gen_cpu_front_atop_sva.aw_evaluated);
        $write(" DMA=aw_evaluated=%0d", gen_dma_atop_sva.aw_evaluated);
        $write(" DMA-CTRL=aw_evaluated=%0d", gen_dma_ctrl_atop_sva.aw_evaluated);
        $write(" LOCAL-OUT=aw_evaluated=%0d", gen_local_out_atop_sva.aw_evaluated);
        $write(" TO-OUTPUT=aw_evaluated=%0d", gen_to_output_atop_sva.aw_evaluated);
        $write(" FILTERED-SYS=aw_evaluated=%0d", gen_filtered_sys_atop_sva.aw_evaluated);
        $write(" SEP-REMAP=aw_evaluated=%0d", gen_sep_remap_atop_sva.aw_evaluated);
        $write(" SYS-OUT=aw_evaluated=%0d", gen_sys_out_atop_sva.aw_evaluated);
        $display(" (no pinned chapter states whether an SMC AXI4 master may issue a ",
                 "non-zero AWATOP; the SMC_AXI_AWATOP_ZERO assertions require AWATOP 0 on ",
                 "every AW, the value IHI 0022 gives a manager that issues no atomic ",
                 "transaction)");
        if ($test$plusargs("axi_sva_need_stall_sys_in") &&
            `SMC_AXI_STALL_SUM(axi_stall_sys_in) == 0)
            $error("%s", {"u_sys_in_axi_sva: ",
                          "+axi_sva_need_stall_sys_in, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_jtag_in") &&
            `SMC_AXI_STALL_SUM(axi_stall_jtag_in) == 0)
            $error("%s", {"u_jtag_in_axi_sva: ",
                          "+axi_sva_need_stall_jtag_in, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_sep_in") &&
            `SMC_AXI_STALL_SUM(axi_stall_sep_in) == 0)
            $error("%s", {"u_sep_in_axi_sva: ",
                          "+axi_sva_need_stall_sep_in, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_sys_out") &&
            `SMC_AXI_STALL_SUM(axi_stall_sys_out) == 0)
            $error("%s", {"u_sys_out_axi_sva: ",
                          "+axi_sva_need_stall_sys_out, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_cpu_front") &&
            `SMC_AXI_STALL_SUM(axi_stall_cpu_front) == 0)
            $error("%s", {"u_cpu_front_axi_sva: ",
                          "+axi_sva_need_stall_cpu_front, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_cpu_mmio") &&
            `SMC_AXI_STALL_SUM(axi_stall_cpu_mmio) == 0)
            $error("%s", {"u_cpu_mmio_axi_sva: ",
                          "+axi_sva_need_stall_cpu_mmio, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_otp_jtag") &&
            `SMC_AXI_STALL_SUM(axi_stall_otp_jtag) == 0)
            $error("%s", {"u_otp_jtag_axil_sva: ",
                          "+axi_sva_need_stall_otp_jtag, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_dtp_csr") &&
            `SMC_AXI_STALL_SUM(axi_stall_dtp_csr) == 0)
            $error("%s", {"u_dtp_csr_axil_sva: ",
                          "+axi_sva_need_stall_dtp_csr, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_log_engine") &&
            `SMC_AXI_STALL_SUM(axi_stall_log_engine) == 0)
            $error("%s", {"u_log_engine_axil_sva: ",
                          "+axi_sva_need_stall_log_engine, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_periph") &&
            `SMC_AXI_STALL_SUM(axi_stall_periph) == 0)
            $error("%s", {"u_periph_axil_sva: ",
                          "+axi_sva_need_stall_periph, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_cpu_mmio_uncore_rst") &&
            `SMC_AXI_STALL_SUM(axi_stall_cpu_mmio_uncore_rst) == 0)
            $error("%s", {"u_cpu_mmio_uncore_rst_axi_sva: ",
                          "+axi_sva_need_stall_cpu_mmio_uncore_rst, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_misc_warm") &&
            `SMC_AXI_STALL_SUM(axi_stall_misc_warm) == 0)
            $error("%s", {"u_misc_warm_axil_sva: ",
                          "+axi_sva_need_stall_misc_warm, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_dma") &&
            `SMC_AXI_STALL_SUM(axi_stall_dma) == 0)
            $error("%s", {"u_dma_axi_sva: ",
                          "+axi_sva_need_stall_dma, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_dma_ctrl") &&
            `SMC_AXI_STALL_SUM(axi_stall_dma_ctrl) == 0)
            $error("%s", {"u_dma_ctrl_axi_sva: ",
                          "+axi_sva_need_stall_dma_ctrl, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_dfx_csr") &&
            `SMC_AXI_STALL_SUM(axi_stall_dfx_csr) == 0)
            $error("%s", {"u_dfx_csr_axil_sva: ",
                          "+axi_sva_need_stall_dfx_csr, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_cpu_ctrl") &&
            `SMC_AXI_STALL_SUM(axi_stall_cpu_ctrl) == 0)
            $error("%s", {"u_cpu_ctrl_axil_sva: ",
                          "+axi_sva_need_stall_cpu_ctrl, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_ar_ctrl") &&
            `SMC_AXI_STALL_SUM(axi_stall_ar_ctrl) == 0)
            $error("%s", {"u_ar_ctrl_axil_sva: ",
                          "+axi_sva_need_stall_ar_ctrl, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_mr_ctrl") &&
            `SMC_AXI_STALL_SUM(axi_stall_mr_ctrl) == 0)
            $error("%s", {"u_mr_ctrl_axil_sva: ",
                          "+axi_sva_need_stall_mr_ctrl, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_xr_ctrl") &&
            `SMC_AXI_STALL_SUM(axi_stall_xr_ctrl) == 0)
            $error("%s", {"u_xr_ctrl_axil_sva: ",
                          "+axi_sva_need_stall_xr_ctrl, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_infilt_ctrl") &&
            `SMC_AXI_STALL_SUM(axi_stall_infilt_ctrl) == 0)
            $error("%s", {"u_infilt_ctrl_axil_sva: ",
                          "+axi_sva_need_stall_infilt_ctrl, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_outfilt_ctrl") &&
            `SMC_AXI_STALL_SUM(axi_stall_outfilt_ctrl) == 0)
            $error("%s", {"u_outfilt_ctrl_axil_sva: ",
                          "+axi_sva_need_stall_outfilt_ctrl, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_mailbox") &&
            `SMC_AXI_STALL_SUM(axi_stall_mailbox) == 0)
            $error("%s", {"u_mailbox_axil_sva: ",
                          "+axi_sva_need_stall_mailbox, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_base_config") &&
            `SMC_AXI_STALL_SUM(axi_stall_base_config) == 0)
            $error("%s", {"u_base_config_axil_sva: ",
                          "+axi_sva_need_stall_base_config, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_local_out") &&
            `SMC_AXI_STALL_SUM(axi_stall_local_out) == 0)
            $error("%s", {"u_local_out_axi_sva: ",
                          "+axi_sva_need_stall_local_out, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_to_output") &&
            `SMC_AXI_STALL_SUM(axi_stall_to_output) == 0)
            $error("%s", {"u_to_output_axi_sva: ",
                          "+axi_sva_need_stall_to_output, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_filtered_sys") &&
            `SMC_AXI_STALL_SUM(axi_stall_filtered_sys) == 0)
            $error("%s", {"u_filtered_sys_axi_sva: ",
                          "+axi_sva_need_stall_filtered_sys, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_sep_remap") &&
            `SMC_AXI_STALL_SUM(axi_stall_sep_remap) == 0)
            $error("%s", {"u_sep_remap_axi_sva: ",
                          "+axi_sva_need_stall_sep_remap, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_external") &&
            `SMC_AXI_STALL_SUM(axi_stall_external) == 0)
            $error("%s", {"u_external_axil_sva: ",
                          "+axi_sva_need_stall_external, ",
                          "but no READY stall was counted"});
        if ($test$plusargs("axi_sva_need_stall_efuse_bank") &&
            `SMC_AXI_STALL_SUM(axi_stall_efuse_bank) == 0)
            $error("%s", {"u_efuse_bank_axil_sva: ",
                          "+axi_sva_need_stall_efuse_bank, ",
                          "but no READY stall was counted"});
    end

`undef SMC_AXI_STALL_ARGS
`undef SMC_AXI_STALL_SUM
`undef SMC_AXI_STALL
`undef SMC_AXI_DK_R_IDLE
`undef SMC_AXI_DK_W_IDLE
`undef SMC_AXI_DK_R
`undef SMC_AXI_DK_W
`undef SMC_FAB
`undef SMC_BASE
`undef SMC_AXI_REQ_VALID
`undef SMC_AXI_ANY_VALID
`undef SMC_AXI_MISC_WARM_ON
`undef SMC_AXI_UNCORE_RST_ON
`undef SMC_AXI_MASTER_KNOWN
`undef SMC_AXI_SVA_ON
`undef SMC_AXI_HS
`undef SMC_AXIL_SVA_PORTS
`undef SMC_AXIL_SVA_PORTS_RST
`undef SMC_AXI_SVA_PORTS
`undef SMC_AXI_SVA_PORTS_RST

`else  // SMC_DUAL
    // ==================================================================
    // Dual-instance body: two smc_dual_inst on a shared I3C bus.
    //
    // ------------------------------------------------------------------
    // Shared-pad model (KNOWN RISK -- the most delicate logic in this file)
    // ------------------------------------------------------------------
    // The single-instance half above already reconstructs the I2C/I3C
    // open-drain bus by hand (because `pullup` is ignored under Verilator).
    // Here the same reconstruction has to resolve *two* real drivers instead
    // of one DUT plus an external VIP:
    //
    //     scl = !(dut_pulls_low || bfm_pulls_low || ext_low)
    //
    // where "<x>_pulls_low" is that instance's own pad OE asserted while its
    // pad data is 0. The resolved value is then driven strongly onto the pads
    // of BOTH instances, so each one's input buffer sees the true bus state.
    // This assumes the I3C core only asserts pad OE while driving a logic 0
    // and never pushes a strong 1 -- the same assumption the single-instance
    // half documents. If that is ever violated, the two strong drives can
    // contend. Confirm on waveforms.
    //
    // OccpTargetUpPad is the OCCP "target up" pad (smc_padring.sv: software
    // GPIO). The controller firmware polls it in
    // wait_for_target_up_gpio() (fw/common/occp/occp_interfaces.c), and the
    // target's production ROM drives it from set_gpio_status(OCCP_ERROR_NONE)
    // (bootrom/prod/lib/src/occp.c) on the success path of OCCP init.
    //
    // The undriven value is 0 (pulldown). It must NOT default high: a target
    // that never asserts readiness would then be indistinguishable from one
    // that does, and in silicon a real host would hang forever waiting for it.
    // ==================================================================

    /* verilator public_module */

    // I3C pad numbers live in SharedI3c*Pad below, next to the channel list.
    localparam int unsigned OccpTargetUpPad = 58;
    localparam int unsigned BootStallPad = 57;

    // ------------------------------------------------------------------
    // Per-instance AXI bundles
    // ------------------------------------------------------------------
    smc_sep_in_56_64_6_12_axi_req_t  dut_sep_axi_req, bfm_sep_axi_req;
    smc_sep_in_56_64_6_12_axi_resp_t dut_sep_axi_resp, bfm_sep_axi_resp;
    smc_sys_out_56_64_8_12_axi_req_t  dut_out_axi_req, bfm_out_axi_req;
    smc_sys_out_56_64_8_12_axi_resp_t dut_out_axi_resp, bfm_out_axi_resp;

    // ------------------------------------------------------------------
    // Flat -> struct packing. `atop` is forced to 0 on both ingresses for the
    // same reason the single-instance half does it: the outbound filter's
    // err_slv assumes atop == '0 and a fatal fires if the field X-propagates.
    // ------------------------------------------------------------------
    `define OCAH_DUAL_PACK_AXI(BUNDLE, RESP, PFX)                       \
        assign BUNDLE.aw.id     = PFX``_awid;                           \
        assign BUNDLE.aw.addr   = PFX``_awaddr;                         \
        assign BUNDLE.aw.len    = PFX``_awlen;                          \
        assign BUNDLE.aw.size   = PFX``_awsize;                         \
        assign BUNDLE.aw.burst  = PFX``_awburst;                        \
        assign BUNDLE.aw.lock   = PFX``_awlock;                         \
        assign BUNDLE.aw.cache  = PFX``_awcache;                        \
        assign BUNDLE.aw.prot   = PFX``_awprot;                         \
        assign BUNDLE.aw.qos    = PFX``_awqos;                          \
        assign BUNDLE.aw.region = PFX``_awregion;                       \
        assign BUNDLE.aw.user   = PFX``_awuser;                         \
        assign BUNDLE.aw.atop   = '0;                                   \
        assign BUNDLE.aw_valid  = PFX``_awvalid;                        \
        assign PFX``_awready    = RESP.aw_ready;                        \
        assign BUNDLE.w.data    = PFX``_wdata;                          \
        assign BUNDLE.w.strb    = PFX``_wstrb;                          \
        assign BUNDLE.w.last    = PFX``_wlast;                          \
        assign BUNDLE.w.user    = PFX``_wuser;                          \
        assign BUNDLE.w_valid   = PFX``_wvalid;                         \
        assign PFX``_wready     = RESP.w_ready;                         \
        assign PFX``_bid        = RESP.b.id;                            \
        assign PFX``_bresp      = RESP.b.resp;                          \
        assign PFX``_buser      = RESP.b.user;                          \
        assign PFX``_bvalid     = RESP.b_valid;                         \
        assign BUNDLE.b_ready   = PFX``_bready;                         \
        assign BUNDLE.ar.id     = PFX``_arid;                           \
        assign BUNDLE.ar.addr   = PFX``_araddr;                         \
        assign BUNDLE.ar.len    = PFX``_arlen;                          \
        assign BUNDLE.ar.size   = PFX``_arsize;                         \
        assign BUNDLE.ar.burst  = PFX``_arburst;                        \
        assign BUNDLE.ar.lock   = PFX``_arlock;                         \
        assign BUNDLE.ar.cache  = PFX``_arcache;                        \
        assign BUNDLE.ar.prot   = PFX``_arprot;                         \
        assign BUNDLE.ar.qos    = PFX``_arqos;                          \
        assign BUNDLE.ar.region = PFX``_arregion;                       \
        assign BUNDLE.ar.user   = PFX``_aruser;                         \
        assign BUNDLE.ar_valid  = PFX``_arvalid;                        \
        assign PFX``_arready    = RESP.ar_ready;                        \
        assign PFX``_rid        = RESP.r.id;                            \
        assign PFX``_rdata      = RESP.r.data;                          \
        assign PFX``_rresp      = RESP.r.resp;                          \
        assign PFX``_rlast      = RESP.r.last;                          \
        assign PFX``_ruser      = RESP.r.user;                          \
        assign PFX``_rvalid     = RESP.r_valid;                         \
        assign BUNDLE.r_ready   = PFX``_rready;

    `OCAH_DUAL_PACK_AXI(dut_sep_axi_req, dut_sep_axi_resp, s_axi)
    `OCAH_DUAL_PACK_AXI(bfm_sep_axi_req, bfm_sep_axi_resp, bfm_axi)

    `undef OCAH_DUAL_PACK_AXI

    // ------------------------------------------------------------------
    // SYS_OUT AXI4 egress, one responder per instance: the shared slave agent
    // answers on u_dut_output_axi_if / u_bfm_output_axi_if (cocotb binds both
    // instances); each bridge places its wrapper's struct port on the interface.
    // Each responder follows its instance's primary reset so a cool reset drops
    // the outstanding SYS_OUT responses (see the single-instance half).
    // ------------------------------------------------------------------
    ocah_axi_if u_dut_output_axi_if (
        .aclk    (clk_smc),
        .aresetn (dut_rst_primary_smc_clk_no)
    );

    ocah_axi_struct_bridge #(
        .axi_req_t  (smc_sys_out_56_64_8_12_axi_req_t),
        .axi_resp_t (smc_sys_out_56_64_8_12_axi_resp_t)
    ) u_dut_output_bridge (
        .axi_req_i  (dut_out_axi_req),
        .axi_resp_o (dut_out_axi_resp),
        .axi_if     (u_dut_output_axi_if)
    );

    ocah_axi_if u_bfm_output_axi_if (
        .aclk    (clk_smc),
        .aresetn (bfm_rst_primary_smc_clk_no)
    );

    ocah_axi_struct_bridge #(
        .axi_req_t  (smc_sys_out_56_64_8_12_axi_req_t),
        .axi_resp_t (smc_sys_out_56_64_8_12_axi_resp_t)
    ) u_bfm_output_bridge (
        .axi_req_i  (bfm_out_axi_req),
        .axi_resp_o (bfm_out_axi_resp),
        .axi_if     (u_bfm_output_axi_if)
    );

    // ------------------------------------------------------------------
    // Shared I3C open-drain resolve (see the risk note above).
    //
    // Three channels are cross-wired, not one, because both firmware halves
    // choose among exactly channels {0, 1, 3} and they do not coordinate:
    //   * the target ROM brings all three up as SUBORDINATE
    //     (smc_occp_init in hw/sys/smc/bootrom/prod/lib/src/occp.c calls
    //      smc_occp_init_i3c_channel for 0, 1 and 3)
    //   * the controller picks ONE of the three at random
    //     (initialize_i3c_controller in
    //      hw/sys/smc/dv/fw/common/occp/occp_interfaces.c: get_random_int() % 3
    //      -> I3C_RECOVERY_CONTROLLER_ID 0 / I3C_CONTROLLER_ID 1 /
    //      I3C_BACKUP_CONTROLLER_ID 3)
    // Wiring only channel 0 would make the test pass or hang depending on the
    // firmware's RNG, so all three selectable channels are wired.
    //
    // Channel-to-pad mapping is smc_padring.sv's, not smc_rom_defs.h's:
    //   I3C[0] -> 27/28, I3C[1] -> 65/66, I3C[2] -> 29/30, I3C[3] -> 31/32.
    // ------------------------------------------------------------------
    localparam int unsigned NumSharedI3c = 3;
    localparam int unsigned SharedI3cIdx    [NumSharedI3c] = '{0,  1,  3};
    localparam int unsigned SharedI3cSclPad [NumSharedI3c] = '{27, 65, 31};
    localparam int unsigned SharedI3cSdaPad [NumSharedI3c] = '{28, 66, 32};

    logic [NumSharedI3c-1:0] i3c_scl_dut_low, i3c_sda_dut_low;
    logic [NumSharedI3c-1:0] i3c_scl_bfm_low, i3c_sda_bfm_low;
    logic [NumSharedI3c-1:0] i3c_scl_bus, i3c_sda_bus;

    for (genvar ch = 0; ch < NumSharedI3c; ch++) begin : gen_i3c_resolve
        localparam int unsigned Idx = SharedI3cIdx[ch];

        assign i3c_scl_dut_low[ch] =
            u_dut.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_scl_oe_to_pad[Idx] &&
            !u_dut.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_scl_to_pad[Idx];
        assign i3c_sda_dut_low[ch] =
            u_dut.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_sda_oe_to_pad[Idx] &&
            !u_dut.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_sda_to_pad[Idx];
        assign i3c_scl_bfm_low[ch] =
            u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_scl_oe_to_pad[Idx] &&
            !u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_scl_to_pad[Idx];
        assign i3c_sda_bfm_low[ch] =
            u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_sda_oe_to_pad[Idx] &&
            !u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.i3c_sda_to_pad[Idx];

        // Channel 0 also takes the external *_ext_low vote so a cocotb VIP can
        // join the same wired-AND as a third driver.
        if (ch == 0) begin : gen_ch0_ext
            assign i3c_scl_bus[ch] = !(i3c_scl_dut_low[ch] || i3c_scl_bfm_low[ch] ||
                                       tb_i3c0_scl_ext_low);
            assign i3c_sda_bus[ch] = !(i3c_sda_dut_low[ch] || i3c_sda_bfm_low[ch] ||
                                       tb_i3c0_sda_ext_low);
        end else begin : gen_ch_n
            assign i3c_scl_bus[ch] = !(i3c_scl_dut_low[ch] || i3c_scl_bfm_low[ch]);
            assign i3c_sda_bus[ch] = !(i3c_sda_dut_low[ch] || i3c_sda_bfm_low[ch]);
        end
    end

    // Channel 0 is lifted under the tb_i3c0_* names of the single-instance TB
    // so cocotb code written against it reads the same signals.
    assign tb_i3c0_scl_dut_low = i3c_scl_dut_low[0];
    assign tb_i3c0_sda_dut_low = i3c_sda_dut_low[0];
    assign tb_i3c0_scl_bfm_low = i3c_scl_bfm_low[0];
    assign tb_i3c0_sda_bfm_low = i3c_sda_bfm_low[0];
    assign tb_i3c0_scl         = i3c_scl_bus[0];
    assign tb_i3c0_sda         = i3c_sda_bus[0];


    // ------------------------------------------------------------------
    // Cross-wired I2C buses
    // ------------------------------------------------------------------
    // One independent wired-AND per channel, like the I3C block above: each
    // channel is its own point-to-point bus between the two instances' I2C
    // controllers.
    //
    // The channels must stay separate. The target listens on all of them at
    // once while the controller drives one at a time, so an idle channel must
    // not be able to hold down an active one.
    //
    // The latch tests tell the two channels apart by target address, which is
    // not automatic: the ROM falls back to 0x55 for both when the eFuse slots
    // are unprogrammed, so those tests also pass +fuse_i2c_ids. See
    // randomize_efuse.py.
    //
    // "Pulls low" reads i2c_scl_o, which despite the name is the controller's
    // output ENABLE: smc_peripherals.sv wires it to the padring's i2c_scl_oen_i,
    // and the padring always drives data 0 because a board would have pullups.
    localparam int unsigned NumTargetI2c = 2;
    localparam int unsigned TargetI2cIdx    [NumTargetI2c] = '{0,  1};
    localparam int unsigned TargetI2cSclPad [NumTargetI2c] = '{37, 41};
    localparam int unsigned TargetI2cSdaPad [NumTargetI2c] = '{38, 42};

    logic [NumTargetI2c-1:0] i2c_scl_dut_low, i2c_sda_dut_low;
    logic [NumTargetI2c-1:0] i2c_scl_bfm_low, i2c_sda_bfm_low;
    logic [NumTargetI2c-1:0] i2c_scl_bus, i2c_sda_bus;

    for (genvar ch = 0; ch < NumTargetI2c; ch++) begin : gen_i2c_target_drivers
        localparam int unsigned Idx = TargetI2cIdx[ch];

        assign i2c_scl_dut_low[ch] =
            !u_dut.u_smc_wrapper.u_smc.u_smc_peripherals.i2c_scl_o[Idx];
        assign i2c_sda_dut_low[ch] =
            !u_dut.u_smc_wrapper.u_smc.u_smc_peripherals.i2c_sda_o[Idx];
        assign i2c_scl_bfm_low[ch] =
            !u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.i2c_scl_o[Idx];
        assign i2c_sda_bfm_low[ch] =
            !u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.i2c_sda_o[Idx];

        // No external vote: the tb_i2c0_*_ext_low signals belong to the
        // single-instance half and are not in scope here, and this configuration
        // has no I2C VIP to be a third driver. Add one the way I3C channel 0 does
        // if that changes.
        assign i2c_scl_bus[ch] = !(i2c_scl_dut_low[ch] || i2c_scl_bfm_low[ch]);
        assign i2c_sda_bus[ch] = !(i2c_sda_dut_low[ch] || i2c_sda_bfm_low[ch]);
    end

    // Per-channel bus-activity counters, one set per I3C and per I2C channel. A
    // firmware "pass" with a static SCL would mean the two halves never met on
    // the wire, so count SCL falls and START conditions (SDA falling while SCL
    // high) independently of anything the firmware reports. The per-channel
    // split also tells the test which channel the controller's RNG picked.
    logic [NumSharedI3c-1:0] scl_q, sda_q;
    logic [31:0] scl_fall_q [NumSharedI3c];
    logic [31:0] start_q    [NumSharedI3c];

    logic [NumTargetI2c-1:0] i2c_scl_q, i2c_sda_q;
    logic [31:0] i2c_scl_fall_q [NumTargetI2c];
    logic [31:0] i2c_start_q    [NumTargetI2c];

    always_ff @(posedge clk_periph or negedge rst_cold_ni) begin
        if (!rst_cold_ni) begin
            scl_q <= '1;
            sda_q <= '1;
            i2c_scl_q <= '1;
            i2c_sda_q <= '1;
            for (int unsigned ch = 0; ch < NumTargetI2c; ch++) begin
                i2c_scl_fall_q[ch] <= '0;
                i2c_start_q[ch]    <= '0;
            end
            for (int unsigned ch = 0; ch < NumSharedI3c; ch++) begin
                scl_fall_q[ch] <= '0;
                start_q[ch]    <= '0;
            end
        end else begin
            for (int unsigned ch = 0; ch < NumTargetI2c; ch++) begin
                if (i2c_scl_q[ch] && !i2c_scl_bus[ch]) begin
                    i2c_scl_fall_q[ch] <= i2c_scl_fall_q[ch] + 32'd1;
                end
                if (i2c_scl_bus[ch] && i2c_scl_q[ch] && i2c_sda_q[ch] && !i2c_sda_bus[ch]) begin
                    i2c_start_q[ch] <= i2c_start_q[ch] + 32'd1;
                end
            end
            i2c_scl_q <= i2c_scl_bus;
            i2c_sda_q <= i2c_sda_bus;
            for (int unsigned ch = 0; ch < NumSharedI3c; ch++) begin
                if (scl_q[ch] && !i3c_scl_bus[ch]) begin
                    scl_fall_q[ch] <= scl_fall_q[ch] + 32'd1;
                end
                if (i3c_scl_bus[ch] && scl_q[ch] && sda_q[ch] && !i3c_sda_bus[ch]) begin
                    start_q[ch] <= start_q[ch] + 32'd1;
                end
            end
            scl_q <= i3c_scl_bus;
            sda_q <= i3c_sda_bus;
        end
    end

    // Latch the address and the decoded instance select together, on the AW
    // handshake, so they cannot be sampled from different transactions.
    logic [31:0] bfm_i3c_awaddr_q;
    logic [7:0]  bfm_i3c_wsel_q;
    always_ff @(posedge clk_periph or negedge rst_cold_ni) begin
        if (!rst_cold_ni) begin
            bfm_i3c_awaddr_q <= '0;
            bfm_i3c_wsel_q   <= '0;
        end else if (u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.u_i3ccore_wrapper.awvalid_i &&
                     u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.u_i3ccore_wrapper.awready_o) begin
            bfm_i3c_awaddr_q <= 32'(u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.u_i3ccore_wrapper.awaddr_i);
            bfm_i3c_wsel_q   <= 8'(u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.u_i3ccore_wrapper.write_select);
        end
    end
    assign tb_bfm_i3c_awaddr = bfm_i3c_awaddr_q;
    assign tb_bfm_i3c_wsel   = bfm_i3c_wsel_q;

    assign tb_i3c_channel_id_0     = 8'(SharedI3cIdx[0]);
    assign tb_i3c_channel_id_1     = 8'(SharedI3cIdx[1]);
    assign tb_i3c_channel_id_2     = 8'(SharedI3cIdx[2]);
    assign tb_i3c_scl_fall_count_0 = scl_fall_q[0];
    assign tb_i3c_scl_fall_count_1 = scl_fall_q[1];
    assign tb_i3c_scl_fall_count_2 = scl_fall_q[2];
    assign tb_i3c_start_count_0    = start_q[0];
    assign tb_i3c_start_count_1    = start_q[1];
    assign tb_i3c_start_count_2    = start_q[2];
    assign tb_i2c_scl_fall_count_0 = i2c_scl_fall_q[0];
    assign tb_i2c_scl_fall_count_1 = i2c_scl_fall_q[1];
    assign tb_i2c_start_count_0    = i2c_start_q[0];
    assign tb_i2c_start_count_1    = i2c_start_q[1];

    // ------------------------------------------------------------------
    // OCCP target-up pad: the target drives, the controller senses.
    // Undriven resolves LOW (pulldown semantics) so the handshake reflects the
    // target rather than the testbench -- see the header note.
    // ------------------------------------------------------------------
    assign tb_gpio58_from_dut = u_dut.u_smc_wrapper.u_smc.core2pad_en_o[OccpTargetUpPad]
                                ? u_dut.u_smc_wrapper.u_smc.core2pad_o[OccpTargetUpPad]
                                : 1'b0;
    assign tb_gpio58_bus = tb_gpio58_from_dut;

    // ------------------------------------------------------------------
    // Per-instance pad buses. Only 27/28 (shared I3C0) and 58 (target-up) are
    // cross-driven; every other pad is that instance's own.
    // ------------------------------------------------------------------
    wire [smc_pkg::NumGpioWraps-1:0] dut_gpio_pad_io;
    wire [smc_pkg::NumGpioWraps-1:0] bfm_gpio_pad_io;

    logic [smc_pkg::NumGpioWraps-1:0] dut_pad_drive_en, dut_pad_drive_val;
    logic [smc_pkg::NumGpioWraps-1:0] bfm_pad_drive_en, bfm_pad_drive_val;

    always_comb begin
        dut_pad_drive_en  = '0;
        dut_pad_drive_val = '1;
        bfm_pad_drive_en  = '0;
        bfm_pad_drive_val = '1;

        for (int unsigned i = 0; i < smc_pkg::NumGpioWraps; i++) begin
            if (dut_gpio_ext_drive_en[i]) begin
                dut_pad_drive_en[i]  = 1'b1;
                dut_pad_drive_val[i] = dut_gpio_ext_drive_value[i];
            end
            if (bfm_gpio_ext_drive_en[i]) begin
                bfm_pad_drive_en[i]  = 1'b1;
                bfm_pad_drive_val[i] = bfm_gpio_ext_drive_value[i];
            end
        end

        // Shared I3C channels: always drive each channel's resolved wired-AND
        // value into both instances, so every input buffer sees the true bus
        // state for the channel the firmware happens to pick.
        for (int unsigned ch = 0; ch < NumSharedI3c; ch++) begin
            dut_pad_drive_en[SharedI3cSclPad[ch]]  = 1'b1;
            dut_pad_drive_val[SharedI3cSclPad[ch]] = i3c_scl_bus[ch];
            dut_pad_drive_en[SharedI3cSdaPad[ch]]  = 1'b1;
            dut_pad_drive_val[SharedI3cSdaPad[ch]] = i3c_sda_bus[ch];
            bfm_pad_drive_en[SharedI3cSclPad[ch]]  = 1'b1;
            bfm_pad_drive_val[SharedI3cSclPad[ch]] = i3c_scl_bus[ch];
            bfm_pad_drive_en[SharedI3cSdaPad[ch]]  = 1'b1;
            bfm_pad_drive_val[SharedI3cSdaPad[ch]] = i3c_sda_bus[ch];
        end

        // Shared I2C: one resolved value onto every participating pad of both
        // instances, so each controller's input buffer sees the same bus.
        for (int unsigned ch = 0; ch < NumTargetI2c; ch++) begin
            dut_pad_drive_en[TargetI2cSclPad[ch]]  = 1'b1;
            dut_pad_drive_val[TargetI2cSclPad[ch]] = i2c_scl_bus[ch];
            dut_pad_drive_en[TargetI2cSdaPad[ch]]  = 1'b1;
            dut_pad_drive_val[TargetI2cSdaPad[ch]] = i2c_sda_bus[ch];
            bfm_pad_drive_en[TargetI2cSclPad[ch]]  = 1'b1;
            bfm_pad_drive_val[TargetI2cSclPad[ch]] = i2c_scl_bus[ch];
            bfm_pad_drive_en[TargetI2cSdaPad[ch]]  = 1'b1;
            bfm_pad_drive_val[TargetI2cSdaPad[ch]] = i2c_sda_bus[ch];
        end

        // Target-up: the controller senses what the target drives, unless a
        // test is holding the pad itself. Guarded exactly like BOOT_STALL
        // below: unguarded, this assignment comes after the ext-override loop
        // above and silently wins, making set_gpio_override(..., 58, ...) dead
        // and turning the payload staging window into a race against the
        // controller firmware.
        if (!bfm_gpio_ext_drive_en[OccpTargetUpPad]) begin
            bfm_pad_drive_en[OccpTargetUpPad]  = 1'b1;
            bfm_pad_drive_val[OccpTargetUpPad] = tb_gpio58_bus;
        end

        // Boot stall, per instance, unless a test overrides the pad directly.
        if (!dut_gpio_ext_drive_en[BootStallPad]) begin
            dut_pad_drive_en[BootStallPad]  = 1'b1;
            dut_pad_drive_val[BootStallPad] = dut_boot_stall_hold;
        end
        if (!bfm_gpio_ext_drive_en[BootStallPad]) begin
            bfm_pad_drive_en[BootStallPad]  = 1'b1;
            bfm_pad_drive_val[BootStallPad] = bfm_boot_stall_hold;
        end
    end

    for (genvar i = 0; i < smc_pkg::NumGpioWraps; i++) begin : gen_pad_drive
        pullup u_dut_pu (dut_gpio_pad_io[i]);
        pullup u_bfm_pu (bfm_gpio_pad_io[i]);
        assign dut_gpio_pad_io[i] = dut_pad_drive_en[i] ? dut_pad_drive_val[i] : 1'bz;
        assign bfm_gpio_pad_io[i] = bfm_pad_drive_en[i] ? bfm_pad_drive_val[i] : 1'bz;
    end

    // ------------------------------------------------------------------
    // The two SMC instances.
    //
    // Every constant tie-off lives once, in smc_dual_inst at the bottom of
    // this file. Only the signals that differ between the controller and the
    // target are ports of that helper.
    // ------------------------------------------------------------------
    smc_dual_inst #(
        .ROM_INIT_FILE (RomInitFile)
    ) u_dut (
        .powergood_i          (powergood_i),
        .rst_cold_ni          (rst_cold_ni),
        .rst_cool_ni          (rst_cool_ni),
        .gpio_pad_io          (dut_gpio_pad_io),
        .sep_axi_in_req_i     (dut_sep_axi_req),
        .sep_axi_in_resp_o    (dut_sep_axi_resp),
        .output_axi_req_o     (dut_out_axi_req),
        .output_axi_resp_i    (dut_out_axi_resp),
        .chiplet_is_primary_i (dut_chiplet_is_primary),
        .lc_state_i           (dut_lc_state),
        .mem_repair_done_i    (dut_mem_repair_done),
        .mem_repair_success_i (dut_mem_repair_success),
        .mem_repair_abort_i   (dut_mem_repair_abort),
        .mbist_done_i         (dut_mbist_done),
        .mbist_pass_i         (dut_mbist_pass),
        .mbist_abort_i        (dut_mbist_abort),
        .powergood_stable_o   (dut_powergood_stable_o),
        .rst_primary_smc_clk_no (dut_rst_primary_smc_clk_no),
        .rst_cold_stable_ref_clk_no (dut_rst_cold_stable_ref_clk_no),
        .smc_fuse_sense_done_o (dut_fuse_sense_done_o),
        .smc_init_mem_done_o   (dut_init_mem_done_o),
        .smc_cluster_ded_seen_o        (dut_cluster_ded_seen_o),
        .smc_wdt_first_timeout_seen_o  (dut_wdt_first_timeout_seen_o),
        .smc_wdt_second_timeout_seen_o (dut_wdt_second_timeout_seen_o),
        .rom_read_count_o     (dut_rom_read_count),
        .scratch_write_count_o(dut_scratch_write_count),
        .scratch_read_count_o (dut_scratch_read_count),
        .external_gpio_ctrl_access_seen_o(dut_external_gpio_ctrl_access_seen)
    );

    smc_dual_inst #(
        .ROM_INIT_FILE (BfmRomInitFile)
    ) u_bfm (
        .powergood_i          (powergood_i),
        .rst_cold_ni          (rst_cold_ni),
        .rst_cool_ni          (rst_cool_ni),
        .gpio_pad_io          (bfm_gpio_pad_io),
        .sep_axi_in_req_i     (bfm_sep_axi_req),
        .sep_axi_in_resp_o    (bfm_sep_axi_resp),
        .output_axi_req_o     (bfm_out_axi_req),
        .output_axi_resp_i    (bfm_out_axi_resp),
        .chiplet_is_primary_i (bfm_chiplet_is_primary),
        .lc_state_i           (bfm_lc_state),
        .mem_repair_done_i    (bfm_mem_repair_done),
        .mem_repair_success_i (bfm_mem_repair_success),
        .mem_repair_abort_i   (bfm_mem_repair_abort),
        .mbist_done_i         (bfm_mbist_done),
        .mbist_pass_i         (bfm_mbist_pass),
        .mbist_abort_i        (bfm_mbist_abort),
        .powergood_stable_o   (bfm_powergood_stable_o),
        .rst_primary_smc_clk_no (bfm_rst_primary_smc_clk_no),
        .rst_cold_stable_ref_clk_no (bfm_rst_cold_stable_ref_clk_no),
        .smc_fuse_sense_done_o (bfm_fuse_sense_done_o),
        .smc_init_mem_done_o   (bfm_init_mem_done_o),
        .smc_cluster_ded_seen_o        (bfm_cluster_ded_seen_o),
        .smc_wdt_first_timeout_seen_o  (bfm_wdt_first_timeout_seen_o),
        .smc_wdt_second_timeout_seen_o (bfm_wdt_second_timeout_seen_o),
        .rom_read_count_o     (bfm_rom_read_count),
        .external_gpio_ctrl_access_seen_o()
    );

    assign clk_smc    = u_dut.u_smc_wrapper.clk_sys;
    assign clk_ref    = u_dut.u_smc_wrapper.clk_ref;
    assign clk_periph = u_dut.u_smc_wrapper.clk_periph;

    // Both instances' model oscillators follow the bench clock inputs (see the
    // single-instance half); the two run in lockstep, as one clock tree.
    assign u_dut.u_smc_wrapper.u_smc_ip_integration.u_pll_wrap.osc_ref_bench    = clk_ref_i;
    assign u_dut.u_smc_wrapper.u_smc_ip_integration.u_pll_wrap.osc_sys_bench    = clk_smc_i;
    assign u_dut.u_smc_wrapper.u_smc_ip_integration.u_pll_wrap.osc_periph_bench = clk_periph_i;
    assign u_bfm.u_smc_wrapper.u_smc_ip_integration.u_pll_wrap.osc_ref_bench    = clk_ref_i;
    assign u_bfm.u_smc_wrapper.u_smc_ip_integration.u_pll_wrap.osc_sys_bench    = clk_smc_i;
    assign u_bfm.u_smc_wrapper.u_smc_ip_integration.u_pll_wrap.osc_periph_bench = clk_periph_i;

    // ------------------------------------------------------------------
    // Firmware observability (scratch 0/1 and retired PC per instance).
    // ------------------------------------------------------------------
    assign dut_scratch2 = u_dut.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.scratch_reg[2];
    assign bfm_scratch2 = u_bfm.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.u_smc_cpu_ctrl_wrap.scratch_reg[2];
    assign dut_wb_pc0 =
        u_dut.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.u_smc_cpu.wb_reg_pc_raw[0];
    assign bfm_wb_pc0 =
        u_bfm.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.u_smc_cpu.wb_reg_pc_raw[0];

    // Hart 0 retirement record per instance, masked while that core is in reset.
    `define SMC_DUT_HART0_CSR u_dut.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.tile_prci_domain.element_reset_domain_rockettile.core.csr
    `define SMC_BFM_HART0_CSR u_bfm.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.u_smc_cpu.u_digital_top.tile_prci_domain.element_reset_domain_rockettile.core.csr
    assign dut_cpu_core_reset_n = u_dut.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.core_reset_n[0];
    assign dut_cpu_trace_valid  = dut_cpu_core_reset_n ? `SMC_DUT_HART0_CSR.io_trace_0_valid : 1'b0;
    assign dut_cpu_trace_pc     = dut_cpu_core_reset_n ? `SMC_DUT_HART0_CSR.io_trace_0_iaddr : '0;
    assign dut_cpu_trace_insn   = dut_cpu_core_reset_n ? `SMC_DUT_HART0_CSR.io_trace_0_insn : '0;
    assign dut_cpu_trace_exc    = dut_cpu_core_reset_n ? `SMC_DUT_HART0_CSR.io_trace_0_exception : 1'b0;
    assign dut_cpu_trace_cause  = dut_cpu_core_reset_n ? `SMC_DUT_HART0_CSR.io_cause : '0;
    assign dut_cpu_trace_tval   = dut_cpu_core_reset_n ? `SMC_DUT_HART0_CSR.io_tval : '0;
    assign bfm_cpu_core_reset_n = u_bfm.u_smc_wrapper.u_smc.u_smc_cpu_wrapper.core_reset_n[0];
    assign bfm_cpu_trace_valid  = bfm_cpu_core_reset_n ? `SMC_BFM_HART0_CSR.io_trace_0_valid : 1'b0;
    assign bfm_cpu_trace_pc     = bfm_cpu_core_reset_n ? `SMC_BFM_HART0_CSR.io_trace_0_iaddr : '0;
    assign bfm_cpu_trace_insn   = bfm_cpu_core_reset_n ? `SMC_BFM_HART0_CSR.io_trace_0_insn : '0;
    assign bfm_cpu_trace_exc    = bfm_cpu_core_reset_n ? `SMC_BFM_HART0_CSR.io_trace_0_exception : 1'b0;
    assign bfm_cpu_trace_cause  = bfm_cpu_core_reset_n ? `SMC_BFM_HART0_CSR.io_cause : '0;
    assign bfm_cpu_trace_tval   = bfm_cpu_core_reset_n ? `SMC_BFM_HART0_CSR.io_tval : '0;
    `undef SMC_DUT_HART0_CSR
    `undef SMC_BFM_HART0_CSR

    `define SMC_DUT_CPU u_dut.u_smc_wrapper.u_smc.u_smc_cpu_wrapper
    `define SMC_DUT_HART1_CSR `SMC_DUT_CPU.u_smc_cpu.u_digital_top.tile_prci_domain_1.element_reset_domain_rockettile.core.csr
    `define SMC_DUT_HART2_CSR `SMC_DUT_CPU.u_smc_cpu.u_digital_top.tile_prci_domain_2.element_reset_domain_rockettile.core.csr
    `define SMC_DUT_HART3_CSR `SMC_DUT_CPU.u_smc_cpu.u_digital_top.tile_prci_domain_3.element_reset_domain_rockettile.core.csr
    assign dut_hart1_trace_valid = `SMC_DUT_CPU.core_reset_n[1] ? `SMC_DUT_HART1_CSR.io_trace_0_valid : 1'b0;
    assign dut_hart1_trace_exc   = `SMC_DUT_CPU.core_reset_n[1] ? `SMC_DUT_HART1_CSR.io_trace_0_exception : 1'b0;
    assign dut_hart1_trace_pc    = `SMC_DUT_CPU.core_reset_n[1] ? `SMC_DUT_HART1_CSR.io_trace_0_iaddr : '0;
    assign dut_hart2_trace_valid = `SMC_DUT_CPU.core_reset_n[2] ? `SMC_DUT_HART2_CSR.io_trace_0_valid : 1'b0;
    assign dut_hart2_trace_exc   = `SMC_DUT_CPU.core_reset_n[2] ? `SMC_DUT_HART2_CSR.io_trace_0_exception : 1'b0;
    assign dut_hart2_trace_pc    = `SMC_DUT_CPU.core_reset_n[2] ? `SMC_DUT_HART2_CSR.io_trace_0_iaddr : '0;
    assign dut_hart3_trace_valid = `SMC_DUT_CPU.core_reset_n[3] ? `SMC_DUT_HART3_CSR.io_trace_0_valid : 1'b0;
    assign dut_hart3_trace_exc   = `SMC_DUT_CPU.core_reset_n[3] ? `SMC_DUT_HART3_CSR.io_trace_0_exception : 1'b0;
    assign dut_hart3_trace_pc    = `SMC_DUT_CPU.core_reset_n[3] ? `SMC_DUT_HART3_CSR.io_trace_0_iaddr : '0;
    `undef SMC_DUT_HART1_CSR
    `undef SMC_DUT_HART2_CSR
    `undef SMC_DUT_HART3_CSR
    `undef SMC_DUT_CPU

    // ------------------------------------------------------------------
    // Controller I3C TX-port snoop (see the port comment). Passive: it only
    // watches the AXI-Lite write handshake, and drives nothing into the DUT.
    // ------------------------------------------------------------------
    localparam logic [31:0] I3cTxPortOffset = 32'h0000_0088;

    logic [31:0] bfm_tx_count_q;
    logic [31:0] bfm_tx_words_q [8];
    logic        bfm_tx_hit;
    logic [31:0] bfm_aw_addr_q;

    // Count completed W-channel handshakes, not cycles where valid happens to
    // be high: AXI-Lite holds valid until ready, so counting cycles inflates
    // (or with a stalled channel, distorts) the total. The address comes from
    // the last accepted AW, since AW and W handshake independently.
    always_ff @(posedge clk_periph or negedge rst_cold_ni) begin
        if (!rst_cold_ni) begin
            bfm_aw_addr_q <= '0;
        end else if (u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals
                         .axil_i3c_req_periph_clk.aw_valid &&
                     u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals
                         .axil_i3c_resp_periph_clk.aw_ready) begin
            bfm_aw_addr_q <= u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals
                                 .axil_i3c_req_periph_clk.aw.addr;
        end
    end

    assign bfm_tx_hit =
        u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.axil_i3c_req_periph_clk.w_valid &&
        u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals.axil_i3c_resp_periph_clk.w_ready &&
        ((bfm_aw_addr_q & 32'h0000_0FFF) == I3cTxPortOffset);

    always_ff @(posedge clk_periph or negedge rst_cold_ni) begin
        if (!rst_cold_ni) begin
            bfm_tx_count_q <= '0;
            for (int unsigned i = 0; i < 8; i++) begin
                bfm_tx_words_q[i] <= '0;
            end
        end else if (bfm_tx_hit) begin
            if (bfm_tx_count_q < 8) begin
                bfm_tx_words_q[bfm_tx_count_q] <=
                    u_bfm.u_smc_wrapper.u_smc.u_smc_peripherals
                        .axil_i3c_req_periph_clk.w.data;
            end
            bfm_tx_count_q <= bfm_tx_count_q + 32'd1;
        end
    end

    assign tb_bfm_i3c_tx_count = bfm_tx_count_q;
    assign tb_bfm_i3c_tx_word_0 = bfm_tx_words_q[0];
    assign tb_bfm_i3c_tx_word_1 = bfm_tx_words_q[1];
    assign tb_bfm_i3c_tx_word_2 = bfm_tx_words_q[2];
    assign tb_bfm_i3c_tx_word_3 = bfm_tx_words_q[3];
    assign tb_bfm_i3c_tx_word_4 = bfm_tx_words_q[4];
    assign tb_bfm_i3c_tx_word_5 = bfm_tx_words_q[5];
    assign tb_bfm_i3c_tx_word_6 = bfm_tx_words_q[6];
    assign tb_bfm_i3c_tx_word_7 = bfm_tx_words_q[7];

    assign dual_present_o = 1'b1;

    // Scratch SRAM bank/entry decode. smc_scratch_map_pkg holds the one copy
    // of it and names its sources; see that file before changing anything here.
    localparam int unsigned ScratchNumBanks = chipyard_4core_mem_pkg::NumSramBanks;

    // ------------------------------------------------------------------
    // Target scratch peek (read-only; see the port comment).
    //
    // Same decode the image loader uses, then a per-bank mux. The bank
    // selector has to be a mux over constant generate indices, because a
    // hierarchical reference into a generate block needs a constant index.
    // ------------------------------------------------------------------
    logic [$clog2(ScratchNumBanks)-1:0] peek_bank;
    logic [$clog2(ScratchNumBanks)-1:0] bfm_peek_bank;
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamAddrWidth-1:0] bfm_peek_entry;
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamDataWidth-1:0]
        bfm_peek_bank_data [ScratchNumBanks];
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamDataWidth-1:0] bfm_peek_word;
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamAddrWidth-1:0] peek_entry;
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamDataWidth-1:0]
        peek_bank_data [ScratchNumBanks];
    logic [chipyard_4core_mem_pkg::Smc4coreScratchRamDataWidth-1:0] peek_word;

    always_comb begin
        peek_bank  = smc_scratch_map_pkg::smc_scratch_bank(
                         32'(tb_dut_scratch_peek_offset));
        peek_entry = smc_scratch_map_pkg::smc_scratch_entry(
                         32'(tb_dut_scratch_peek_offset));
    end

    // The CPU memory macros live inside smc_ip_integration, so the DV
    // collateral binds into it. One bind statement covers both instances. Dual
    // tests never inject ECC, so those inputs are tied off; the counters and
    // the scratch image backdoor are what this build needs. Port expressions are
    // elaborated in smc_ip_integration's scope.
    bind smc_ip_integration smc_cpu_mem_dv u_smc_cpu_mem_dv (
        .clk_i                (clk_sys_o),
        .rst_ni               (rst_primary_smc_clk_ni),
        .rom_req_i            (rom_intf_req),
        .scratch_ram_req_i    (scratch_ram_intf_req),
        .l1_dcache_data_req_i (l1_dcache_data_intf_req),
        .ecc_inject_sbe_i     (1'b0),
        .ecc_inject_dbe_i     (1'b0),
        .ecc_poke_en_i        (1'b0),
        .ecc_poke_entry_i     (32'd0),
        .ecc_poke_mask_i      (2'd0),
        .ecc_poke_target_i    (3'd0),
        .ecc_poke_bank_i      (6'd0),
        .ecc_poke_bit_i       (8'd0)
    );

    for (genvar b = 0; b < ScratchNumBanks; b++) begin : gen_peek_bank
        assign peek_bank_data[b] =
            u_dut.u_smc_wrapper.u_smc_ip_integration.u_mems
                .gen_scratch_rams[b].u_mem.u_mem.mem[peek_entry];
    end

    always_comb begin
        bfm_peek_bank  = smc_scratch_map_pkg::smc_scratch_bank(
                             32'(tb_bfm_scratch_peek_offset));
        bfm_peek_entry = smc_scratch_map_pkg::smc_scratch_entry(
                             32'(tb_bfm_scratch_peek_offset));
    end

    for (genvar b = 0; b < ScratchNumBanks; b++) begin : gen_bfm_peek_bank
        assign bfm_peek_bank_data[b] =
            u_bfm.u_smc_wrapper.u_smc_ip_integration.u_mems
                .gen_scratch_rams[b].u_mem.u_mem.mem[bfm_peek_entry];
    end

    assign bfm_peek_word            = bfm_peek_bank_data[bfm_peek_bank];
    assign tb_bfm_scratch_peek_data = bfm_peek_word[63:0];
    assign tb_bfm_scratch_peek_ecc  = bfm_peek_word[71:64];

    assign peek_word = peek_bank_data[peek_bank];
    // Data bits and the Rocket SECDED bits, split out so the test can tell a
    // wrong value from a value that was never written (all-zero ECC on nonzero
    // data means nothing ever stored it through the real write path).
    assign tb_dut_scratch_peek_data = peek_word[63:0];
    assign tb_dut_scratch_peek_ecc  = peek_word[71:64];

`endif  // SMC_DUAL

    // Reset-epoch rule of the cluster's MMIO port (smc_cpu_mmio_epoch_sva.sv),
    // in every smc_4core_cpu of either shape. Port expressions are elaborated
    // in smc_4core_cpu's scope: the cluster side of u_mmio_axi_isolate. A leaf
    // with no cluster MMIO traffic leaves the rule with nothing to judge.
    bind smc_4core_cpu smc_cpu_mmio_epoch_sva #(
        .ID_WIDTH(smc_pkg::SmcCpuMmioAxiIdWidth)
    ) u_smc_cpu_mmio_epoch_sva (
        .clk_i           (clk_i),
        .rst_isolate_ni  (rst_isolate_ni),
        .rst_uncore_ni   (rst_uncore_ni),
        .isolate_flush_i (isolate_flush_i),
        .ar_valid_i      (mmio_axi_cpu_req.ar_valid),
        .ar_ready_i      (mmio_axi_cpu_resp.ar_ready),
        .ar_id_i         (mmio_axi_cpu_req.ar.id),
        .r_valid_i       (mmio_axi_cpu_resp.r_valid),
        .r_ready_i       (mmio_axi_cpu_req.r_ready),
        .r_id_i          (mmio_axi_cpu_resp.r.id),
        .r_last_i        (mmio_axi_cpu_resp.r.last),
        .aw_valid_i      (mmio_axi_cpu_req.aw_valid),
        .aw_ready_i      (mmio_axi_cpu_resp.aw_ready),
        .aw_id_i         (mmio_axi_cpu_req.aw.id),
        .b_valid_i       (mmio_axi_cpu_resp.b_valid),
        .b_ready_i       (mmio_axi_cpu_req.b_ready),
        .b_id_i          (mmio_axi_cpu_resp.b.id),
        .cluster_rst_e_o (),
        .rd_inflight_o   (),
        .wr_inflight_o   (),
        .rd_answered_e_o (),
        .wr_answered_e_o (),
        .rd_cleared_e_o  (),
        .wr_cleared_e_o  (),
        .cleared_by_o    ()
    );

    assign clk_smc_o    = clk_smc;
    assign clk_ref_o    = clk_ref;
    assign clk_periph_o = clk_periph;

`ifdef UVM
    // ------------------------------------------------------------------
    // SV-UVM harness (`--dut smc --framework uvm`): clocks, the shared-VIP
    // interface instances on the SEP_IN AXI4 ingress, quiescent tie-offs
    // for every other cocotb-driven stimulus pin, uvm_config_db
    // publication (u_output_axi_if on the SYS_OUT egress lives above, in
    // both shapes), and run_test(). Compiled only when the native uvm flow
    // defines UVM; the cocotb flow sees only the ported module above.
    // ------------------------------------------------------------------
    import uvm_pkg::*;

    smc_tb_if u_tb_if ();

    // The model free-runs under SV-UVM; the bench-side clock nets mirror it.
    assign clk_ref_i    = clk_ref;
    assign clk_smc_i    = clk_smc;
    assign clk_periph_i = clk_periph;

    // Power-good and the cold/cool reset pins are test-sequenced through
    // smc_tb_if; the reset-unit outputs and the fuse-sense / warm-domain
    // release observables are mirrored back for the sequences and the
    // scoreboard.
    assign powergood_i = u_tb_if.powergood;
    assign rst_cold_ni = u_tb_if.rst_cold_n;
    assign rst_cool_ni = u_tb_if.rst_cool_n;
    assign u_tb_if.powergood_stable          = powergood_stable_o;
    assign u_tb_if.rst_cold_stable_ref_clk_n = rst_cold_stable_ref_clk_no;
    assign u_tb_if.rst_primary_ref_clk_n     = rst_primary_ref_clk_no;
    assign u_tb_if.rst_primary_smc_clk_n     = rst_primary_smc_clk_no;
    assign u_tb_if.rst_wdt_smc_clk_n         = rst_wdt_smc_clk_no;
    assign u_tb_if.cpu_cluster_isolate       = tb_cpu_cluster_isolate;
    assign u_tb_if.cpu_core_resets_n         = tb_cpu_core_resets_n;
    assign u_tb_if.cg_clk_active = {
        u_dut.u_smc.u_smc_base.fabric_clk_active,
        u_dut.u_smc.u_smc_base.alias_remap_clk_active,
        u_dut.u_smc.u_smc_base.xvisor_remap_clk_active,
        u_dut.u_smc.u_smc_base.mmode_remap_clk_active,
        u_dut.u_smc.u_smc_base.ib_filter_clk_active,
        u_dut.u_smc.u_smc_base.sys_in_filter_clk_active,
        u_dut.u_smc.u_smc_base.ob_filter_clk_active,
        u_dut.u_smc.u_smc_base.sys_out_filter_clk_active
    };
    assign u_tb_if.cg_bus_active = {
        u_dut.u_smc.u_smc_base.fabric_bus_active,
        u_dut.u_smc.u_smc_base.alias_remap_bus_active,
        u_dut.u_smc.u_smc_base.xvisor_remap_bus_active,
        u_dut.u_smc.u_smc_base.mmode_remap_bus_active,
        u_dut.u_smc.u_smc_base.ib_filter_bus_active,
        u_dut.u_smc.u_smc_base.sys_in_filter_bus_active,
        u_dut.u_smc.u_smc_base.ob_filter_bus_active,
        u_dut.u_smc.u_smc_base.sys_out_filter_bus_active
    };
    assign u_tb_if.zeroer_busy               = tb_zeroer_busy;
    assign u_tb_if.zeroer_state            = tb_zeroer_state;
    assign u_tb_if.zeroer_awvalid          = tb_zeroer_awvalid;
    assign u_tb_if.zeroer_awready          = tb_zeroer_awready;
    assign u_tb_if.zeroer_wvalid           = tb_zeroer_wvalid;
    assign u_tb_if.zeroer_wready           = tb_zeroer_wready;
    assign u_tb_if.zeroer_wlast            = tb_zeroer_wlast;
    assign u_tb_if.zeroer_wstrb            = tb_zeroer_wstrb;
    assign u_tb_if.zeroer_bvalid           = tb_zeroer_bvalid;
    assign u_tb_if.zeroer_bready           = tb_zeroer_bready;
    assign u_tb_if.zeroer_intp             = tb_zeroer_intp;
    assign u_tb_if.zeroer_outstanding      = tb_zeroer_outstanding;

    assign u_tb_if.clk_smc                   = clk_smc;
    assign u_tb_if.wdt_first_timeout         = tb_wdt_first_timeout;
    assign u_tb_if.wdt_second_timeout        = tb_wdt_second_timeout;
    assign u_tb_if.wdt_timeout_core          = u_dut.u_smc.cpu_wdt_timeout_cluster;
    assign u_tb_if.fuse_sense_done           = tb_fuse_sense_done;
    assign u_tb_if.fuse_reset_n              = tb_fuse_reset_n;
    assign u_tb_if.rst_warm_smc_clk_n        = tb_rst_warm_smc_clk_n;

    logic [31:0] zeroer_busy_sample_count = '0;
    always @(posedge clk_smc) begin
      if (u_tb_if.zeroer_busy !== 1'b0)
        zeroer_busy_sample_count <= zeroer_busy_sample_count + 32'd1;
    end
    assign u_tb_if.zeroer_busy_sample_count = zeroer_busy_sample_count;


    // Cold-reset assertion counter: the scoreboard predictors re-baseline
    // their CSR shadows on it.
    logic [31:0] cold_rst_assert_count = '0;
    always @(negedge rst_cold_ni) cold_rst_assert_count <= cold_rst_assert_count + 32'd1;
    assign u_tb_if.cold_rst_assert_count = cold_rst_assert_count;
    logic [31:0] cool_rst_assert_count = '0;
    always @(negedge rst_cool_ni) cool_rst_assert_count <= cool_rst_assert_count + 32'd1;
    assign u_tb_if.cool_rst_assert_count = cool_rst_assert_count;

    // SEP_IN AXI4 initiator: the shared ocah_axi_vip UVM master agent drives
    // the s_axi_* request side (the agent's driver procedurally drives the
    // request payloads and valids plus bready/rready on the master
    // interface, routed out to the DUT here) and the TB wires only the
    // DUT-driven response signals back in. Geometry (56/64/6) lives in the
    // master cfg; the interface uses the default maximum widths.
    ocah_axi_if u_sep_in_master_if (.aclk(clk_smc), .aresetn(rst_primary_smc_clk_no));
    assign s_axi_awid     = u_sep_in_master_if.awid[5:0];
    assign s_axi_awaddr   = u_sep_in_master_if.awaddr[55:0];
    assign s_axi_awlen    = u_sep_in_master_if.awlen;
    assign s_axi_awsize   = u_sep_in_master_if.awsize;
    assign s_axi_awburst  = u_sep_in_master_if.awburst;
    assign s_axi_awlock   = u_sep_in_master_if.awlock;
    assign s_axi_awcache  = u_sep_in_master_if.awcache;
    assign s_axi_awprot   = u_sep_in_master_if.awprot;
    assign s_axi_awqos    = u_sep_in_master_if.awqos;
    assign s_axi_awregion = u_sep_in_master_if.awregion;
    assign s_axi_awuser   = u_sep_in_master_if.awuser[11:0];
    assign s_axi_awvalid  = u_sep_in_master_if.awvalid;
    assign s_axi_wdata    = u_sep_in_master_if.wdata;
    assign s_axi_wstrb    = u_sep_in_master_if.wstrb;
    assign s_axi_wlast    = u_sep_in_master_if.wlast;
    assign s_axi_wuser    = u_sep_in_master_if.wuser[11:0];
    assign s_axi_wvalid   = u_sep_in_master_if.wvalid;
    assign s_axi_bready   = u_sep_in_master_if.bready;
    assign s_axi_arid     = u_sep_in_master_if.arid[5:0];
    assign s_axi_araddr   = u_sep_in_master_if.araddr[55:0];
    assign s_axi_arlen    = u_sep_in_master_if.arlen;
    assign s_axi_arsize   = u_sep_in_master_if.arsize;
    assign s_axi_arburst  = u_sep_in_master_if.arburst;
    assign s_axi_arlock   = u_sep_in_master_if.arlock;
    assign s_axi_arcache  = u_sep_in_master_if.arcache;
    assign s_axi_arprot   = u_sep_in_master_if.arprot;
    assign s_axi_arqos    = u_sep_in_master_if.arqos;
    assign s_axi_arregion = u_sep_in_master_if.arregion;
    assign s_axi_aruser   = u_sep_in_master_if.aruser[11:0];
    assign s_axi_arvalid  = u_sep_in_master_if.arvalid;
    assign s_axi_rready   = u_sep_in_master_if.rready;

    // Response side: DUT subordinate -> agent driver/monitor.
    assign u_sep_in_master_if.awready = s_axi_awready;
    assign u_sep_in_master_if.wready  = s_axi_wready;
    assign u_sep_in_master_if.bid     = 16'(s_axi_bid);
    assign u_sep_in_master_if.bresp   = s_axi_bresp;
    assign u_sep_in_master_if.buser   = 16'(s_axi_buser);
    assign u_sep_in_master_if.bvalid  = s_axi_bvalid;
    assign u_sep_in_master_if.arready = s_axi_arready;
    assign u_sep_in_master_if.rid     = 16'(s_axi_rid);
    assign u_sep_in_master_if.rdata   = s_axi_rdata;
    assign u_sep_in_master_if.rresp   = s_axi_rresp;
    assign u_sep_in_master_if.rlast   = s_axi_rlast;
    assign u_sep_in_master_if.ruser   = 16'(s_axi_ruser);
    assign u_sep_in_master_if.rvalid  = s_axi_rvalid;

    // The SEP_IN response holds are cocotb controls; the UVM shape keeps both
    // channels transparent.
    assign tb_sep_axi_b_hold = 1'b0;
    assign tb_sep_axi_r_hold = 1'b0;
    assign tb_sep_axi_r_drop = 1'b0;
    assign tb_sys_axi_r_drop = 1'b0;

    // Passive mirror of the SEP_IN bus for the shared-VIP monitor (the
    // smc_scoreboard predictors consume its item stream) and the protocol
    // SVA, wired from the DUT-facing flat nets only.
    ocah_axi_if u_sep_in_axi_if (.aclk(clk_smc), .aresetn(rst_primary_smc_clk_no));
    assign u_sep_in_axi_if.awid     = 16'(s_axi_awid);
    assign u_sep_in_axi_if.awaddr   = 64'(s_axi_awaddr);
    assign u_sep_in_axi_if.awlen    = s_axi_awlen;
    assign u_sep_in_axi_if.awsize   = s_axi_awsize;
    assign u_sep_in_axi_if.awburst  = s_axi_awburst;
    assign u_sep_in_axi_if.awlock   = s_axi_awlock;
    assign u_sep_in_axi_if.awcache  = s_axi_awcache;
    assign u_sep_in_axi_if.awprot   = s_axi_awprot;
    assign u_sep_in_axi_if.awqos    = s_axi_awqos;
    assign u_sep_in_axi_if.awregion = s_axi_awregion;
    assign u_sep_in_axi_if.awuser   = 16'(s_axi_awuser);
    assign u_sep_in_axi_if.awvalid  = s_axi_awvalid;
    assign u_sep_in_axi_if.awready  = s_axi_awready;
    assign u_sep_in_axi_if.wdata    = s_axi_wdata;
    assign u_sep_in_axi_if.wstrb    = s_axi_wstrb;
    assign u_sep_in_axi_if.wlast    = s_axi_wlast;
    assign u_sep_in_axi_if.wuser    = 16'(s_axi_wuser);
    assign u_sep_in_axi_if.wvalid   = s_axi_wvalid;
    assign u_sep_in_axi_if.wready   = s_axi_wready;
    assign u_sep_in_axi_if.bid      = 16'(s_axi_bid);
    assign u_sep_in_axi_if.bresp    = s_axi_bresp;
    assign u_sep_in_axi_if.buser    = 16'(s_axi_buser);
    assign u_sep_in_axi_if.bvalid   = s_axi_bvalid;
    assign u_sep_in_axi_if.bready   = s_axi_bready;
    assign u_sep_in_axi_if.arid     = 16'(s_axi_arid);
    assign u_sep_in_axi_if.araddr   = 64'(s_axi_araddr);
    assign u_sep_in_axi_if.arlen    = s_axi_arlen;
    assign u_sep_in_axi_if.arsize   = s_axi_arsize;
    assign u_sep_in_axi_if.arburst  = s_axi_arburst;
    assign u_sep_in_axi_if.arlock   = s_axi_arlock;
    assign u_sep_in_axi_if.arcache  = s_axi_arcache;
    assign u_sep_in_axi_if.arprot   = s_axi_arprot;
    assign u_sep_in_axi_if.arqos    = s_axi_arqos;
    assign u_sep_in_axi_if.arregion = s_axi_arregion;
    assign u_sep_in_axi_if.aruser   = 16'(s_axi_aruser);
    assign u_sep_in_axi_if.arvalid  = s_axi_arvalid;
    assign u_sep_in_axi_if.arready  = s_axi_arready;
    assign u_sep_in_axi_if.rid      = 16'(s_axi_rid);
    assign u_sep_in_axi_if.rdata    = s_axi_rdata;
    assign u_sep_in_axi_if.rresp    = s_axi_rresp;
    assign u_sep_in_axi_if.rlast    = s_axi_rlast;
    assign u_sep_in_axi_if.ruser    = 16'(s_axi_ruser);
    assign u_sep_in_axi_if.rvalid   = s_axi_rvalid;
    assign u_sep_in_axi_if.rready   = s_axi_rready;

    // Clean-room JTAG protocol SVA on the CPU TAP pins. The SMC exports no
    // one-hot TAP state, so the state rules are off; the TAP reset pin is
    // active-high, and the TAP drives TDO whenever it is selected, so the
    // reset is inverted and the output enable is tied high.
    ocah_jtag_sva #(
        .EN_STATE_RULES(1'b0)
    ) u_cpu_jtag_sva (
        .tck         (tb_cpu_jtag_tck),
        .tms         (tb_cpu_jtag_tms),
        .tdi         (tb_cpu_jtag_tdi),
        .trst_n      (~tb_cpu_jtag_reset),
        .tdo         (tb_cpu_jtag_tdo),
        .tdo_oen     (1'b1),
        .en_i        (u_tb_if.jtag_sva_en),
        .tap_state_i ('0)
    );

    // ------------------------------------------------------------------
    // Quiescent tie-offs: every other cocotb-driven stimulus pin at the idle
    // value the cocotb smc_base_test bring-up sets. A scenario that needs
    // one of these pins promotes it into smc_tb_if; nothing here is driven
    // from class code.
    // ------------------------------------------------------------------

    // SYS_IN and JTAG AXI4 ingresses and the JTAG-side eFuse AXI-Lite master:
    // no initiator attached, request side idle.
    assign sys_axi_awid     = '0;
    assign sys_axi_awaddr   = '0;
    assign sys_axi_awlen    = '0;
    assign sys_axi_awsize   = '0;
    assign sys_axi_awburst  = '0;
    assign sys_axi_awlock   = 1'b0;
    assign sys_axi_awcache  = '0;
    assign sys_axi_awprot   = '0;
    assign sys_axi_awqos    = '0;
    assign sys_axi_awregion = '0;
    assign sys_axi_awuser   = '0;
    assign sys_axi_awvalid  = 1'b0;
    assign sys_axi_wdata    = '0;
    assign sys_axi_wstrb    = '0;
    assign sys_axi_wlast    = 1'b0;
    assign sys_axi_wuser    = '0;
    assign sys_axi_wvalid   = 1'b0;
    assign sys_axi_bready   = 1'b0;
    assign sys_axi_arid     = '0;
    assign sys_axi_araddr   = '0;
    assign sys_axi_arlen    = '0;
    assign sys_axi_arsize   = '0;
    assign sys_axi_arburst  = '0;
    assign sys_axi_arlock   = 1'b0;
    assign sys_axi_arcache  = '0;
    assign sys_axi_arprot   = '0;
    assign sys_axi_arqos    = '0;
    assign sys_axi_arregion = '0;
    assign sys_axi_aruser   = '0;
    assign sys_axi_arvalid  = 1'b0;
    assign sys_axi_rready   = 1'b0;
    assign tb_sys_axi_r_hold = 1'b0;

    assign jtag_axi_awid     = '0;
    assign jtag_axi_awaddr   = '0;
    assign jtag_axi_awlen    = '0;
    assign jtag_axi_awsize   = '0;
    assign jtag_axi_awburst  = '0;
    assign jtag_axi_awlock   = 1'b0;
    assign jtag_axi_awcache  = '0;
    assign jtag_axi_awprot   = '0;
    assign jtag_axi_awqos    = '0;
    assign jtag_axi_awregion = '0;
    assign jtag_axi_awuser   = '0;
    assign jtag_axi_awvalid  = 1'b0;
    assign jtag_axi_wdata    = '0;
    assign jtag_axi_wstrb    = '0;
    assign jtag_axi_wlast    = 1'b0;
    assign jtag_axi_wuser    = '0;
    assign jtag_axi_wvalid   = 1'b0;
    assign jtag_axi_bready   = 1'b0;
    assign jtag_axi_arid     = '0;
    assign jtag_axi_araddr   = '0;
    assign jtag_axi_arlen    = '0;
    assign jtag_axi_arsize   = '0;
    assign jtag_axi_arburst  = '0;
    assign jtag_axi_arlock   = 1'b0;
    assign jtag_axi_arcache  = '0;
    assign jtag_axi_arprot   = '0;
    assign jtag_axi_arqos    = '0;
    assign jtag_axi_arregion = '0;
    assign jtag_axi_aruser   = '0;
    assign jtag_axi_arvalid  = 1'b0;
    assign jtag_axi_rready   = 1'b0;

    assign ej_axi_awaddr  = '0;
    assign ej_axi_awprot  = '0;
    assign ej_axi_awvalid = 1'b0;
    assign ej_axi_wdata   = '0;
    assign ej_axi_wstrb   = '0;
    assign ej_axi_wvalid  = 1'b0;
    assign ej_axi_bready  = 1'b0;
    assign ej_axi_araddr  = '0;
    assign ej_axi_arprot  = '0;
    assign ej_axi_arvalid = 1'b0;
    assign ej_axi_rready  = 1'b0;

    // SYS_OUT response hold is owned by the scenario.
    assign tb_output_axi_resp_hold = u_tb_if.output_axi_resp_hold;

    // FCOV graded-window gate: no covergroup that needs it is sampled here.
    assign tb_fcov_gate = 1'b0;

    // DFT functional mode; open-drain I2C0/I3C0 lines released; CPU JTAG TAP
    // parked (TMS high, reset asserted); UART0 RX idle-high.
    assign tb_test_en_i        = 1'b0;
    assign tb_scan_rst_ni      = 1'b1;
    assign tb_i2c0_scl_ext_low = 1'b0;
    assign tb_i2c0_sda_ext_low = 1'b0;
    assign tb_i2c1_scl_ext_low = 1'b0;
    assign tb_i2c1_sda_ext_low = 1'b0;
    assign tb_i3c0_scl_ext_low = 1'b0;
    assign tb_i3c0_sda_ext_low = 1'b0;
    assign tb_cpu_jtag_tck     = 1'b0;
    assign tb_cpu_jtag_tms     = 1'b1;
    assign tb_cpu_jtag_tdi     = 1'b0;
    assign tb_cpu_jtag_reset   = 1'b1;
    assign tb_uart0_rx_ext_drive = 1'b1;

    // Telemetry reset follows the cold reset; external debug bus idle at 0.
    assign tb_rst_telemetry_hold = 1'b0;
    assign tb_ext_debug_bus      = '0;
    assign tb_tdr_dbg_ctrl_clock_stop_en = 1'b0;

    // Telemetry ATB receivers quiet with AFREADY high.
    assign tb_telemetry0_atdata  = '0;
    assign tb_telemetry0_atid    = '0;
    assign tb_telemetry0_atvalid = 1'b0;
    assign tb_telemetry0_afready = 1'b1;
    assign tb_telemetry1_atdata  = '0;
    assign tb_telemetry1_atid    = '0;
    assign tb_telemetry1_atvalid = 1'b0;
    assign tb_telemetry2_atdata  = '0;
    assign tb_telemetry2_atid    = '0;
    assign tb_telemetry2_atvalid = 1'b0;

    // SPI octal pads idle-safe: mux off, CS deasserted, OE/IE negated high.
    assign tb_spi_enable   = 1'b0;
    assign tb_spi_clk      = 1'b0;
    assign tb_spi_txd      = '0;
    assign tb_spi_cs_n     = 1'b1;
    assign tb_spi_cs_oe_n  = 1'b1;
    assign tb_spi_cs_ie_n  = 1'b1;
    assign tb_spi_clk_ie_n = 1'b1;
    assign tb_spi_clk_oe_n = 1'b1;
    assign tb_spi_dqs_ie_n = 1'b1;
    assign tb_spi_dqs_oe_n = 1'b1;
    assign tb_spi_dq_ie_n  = '1;
    assign tb_spi_dq_oe_n  = '1;
    assign tb_spi_miso_ext = 1'b0;

    // Boot-stall JTAG override off; SEP WDT reset released; PCIe FLR idle;
    // NDM reset requests idle; interrupt pins idle; straps zero; every
    // subsystem reports reset complete; JTAG reset override off; DFX aborts
    // clear.
    assign tb_boot_stall_jtag_ovrd_i = 1'b0;
    assign tb_boot_stall_jtag_val_i  = 1'b0;
    assign tb_sep_wdt_reset_n        = 1'b1;
    assign tb_isolate_sequence_trigger      = 1'b0;
    assign tb_isolate_req_ack        = '0;
    assign tb_ndmreset_request       = '0;
    assign tb_temp_interrupt_i       = 1'b0;
    assign tb_ext_interrupt_0_i      = 1'b0;
    assign tb_ss_reset_complete      = '1;
    assign tb_jtag_reset_ctrl        = '0;
    assign tb_mem_repair_abort       = 1'b0;
    assign tb_mbist_abort            = 1'b0;

    // Sideband: AVSBus sdata pull-up high, primary chiplet, OCTS secondary
    // inject idle-low; SEP mailbox interrupts idle; GPIO drive owned by the sequence.
    assign tb_avs_sdata_ext          = 1'b1;
    assign tb_chiplet_is_primary     = 1'b1;
    assign tb_core_reset_vector_strap_valid = 1'b0;
    assign tb_core_reset_vector_strap       = '0;
    assign tb_octs_sync_load_ext     = 1'b0;
    assign tb_octs_cnt_credit_ext    = 1'b0;
    assign tb_sep_mailbox_interrupts = '0;
    assign tb_gpio_ext_drive_en      = u_tb_if.gpio_ext_drive_en;
    assign tb_gpio_ext_drive_value   = u_tb_if.gpio_ext_drive_value;
    assign u_tb_if.isolate_req       = tb_isolate_req_o;

    // CPU memory ECC injection and the DFD fault inject off.
    assign tb_cpu_ecc_inject_sbe   = 1'b0;
    assign tb_cpu_ecc_inject_dbe   = 1'b0;
    assign tb_cpu_ecc_inject_probe = 1'b0;
    assign tb_cpu_ecc_poke_en      = 1'b0;
    assign tb_cpu_ecc_poke_entry   = '0;
    assign tb_cpu_ecc_poke_mask    = '0;
    assign tb_cpu_ecc_poke_target  = '0;
    assign tb_cpu_ecc_poke_bank    = '0;
    assign tb_cpu_ecc_poke_bit     = '0;
    assign tb_cpu_scratch_peek_offset = '0;
    assign tb_dfd_fault_inject     = 1'b0;

    // Product lifecycle state idle: complementary TEST_DEV ({~0, 0}).
    assign tb_lc_state = {{smc_pkg::LcStateWidth{1'b1}}, {smc_pkg::LcStateWidth{1'b0}}};

    // Non-reusable test classes compile as part of this top (module scope).
    `include "smc_tests.sv"

    initial begin
        uvm_config_db#(virtual smc_tb_if)::set(null, "*", "tb_vif", u_tb_if);
        uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "sep_in_master_vif", u_sep_in_master_if);
        uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "sep_in_axi_vif", u_sep_in_axi_if);
        uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "sys_out_vif", u_output_axi_if);
        run_test();
    end
`endif

endmodule : smc_uvm_top

`ifdef SMC_DUAL
//-----------------------------------------------------------------------------
// One SMC instance with every constant tie-off applied.
//
// The dual configuration instantiates it twice. Each tie-off value matches the
// single-instance half of smc_uvm_top above, so a behavioural difference
// between the two configurations cannot come from a stray default. Only the
// ports below differ per instance.
//-----------------------------------------------------------------------------
module smc_dual_inst
    import smc_pkg::*;
#(
    parameter string ROM_INIT_FILE = ""  // $readmemh image this instance's CPU ROM holds from time 0.
) (
    input  logic powergood_i,
    input  logic rst_cold_ni,
    input  logic rst_cool_ni,

    inout  wire [smc_pkg::NumGpioWraps-1:0] gpio_pad_io,

    input  smc_sep_in_56_64_6_12_axi_req_t   sep_axi_in_req_i,
    output smc_sep_in_56_64_6_12_axi_resp_t  sep_axi_in_resp_o,
    output smc_sys_out_56_64_8_12_axi_req_t  output_axi_req_o,
    input  smc_sys_out_56_64_8_12_axi_resp_t output_axi_resp_i,

    input  logic chiplet_is_primary_i,

    input  logic [2*smc_pkg::LcStateWidth-1:0] lc_state_i,

    input  logic mem_repair_done_i,
    input  logic mem_repair_success_i,
    input  logic mem_repair_abort_i,
    input  logic mbist_done_i,
    input  logic mbist_pass_i,
    input  logic mbist_abort_i,

    output logic        powergood_stable_o,
    output logic        rst_primary_smc_clk_no,
    // Gates the padring's strap-capture latches, so it is what decides when a
    // strap driven onto a pad is actually sampled. Deasserts later than
    // rst_cold_ni: smc_reset_ctrl deglitches cold reset and then extends it.
    output logic        rst_cold_stable_ref_clk_no,
    output logic        smc_fuse_sense_done_o,
    output logic        smc_init_mem_done_o,
    output logic        smc_cluster_ded_seen_o,
    output logic        smc_wdt_first_timeout_seen_o,
    output logic        smc_wdt_second_timeout_seen_o,
    output logic [31:0] rom_read_count_o,
    output logic [31:0] scratch_write_count_o,
    output logic [31:0] scratch_read_count_o,
    output logic        external_gpio_ctrl_access_seen_o
);

    logic clk_smc;
    logic clk_ref;
    logic clk_periph;

    // Idle inbound buses.
    smc_sys_in_56_64_6_12_axi_req_t sys_axi_idle_req;
    smc_jtag_56_64_2_12_axi_req_t   jtag_axi_idle_req;
    smc_axil_32_32_req_t            axil_idle_req;
    smc_axil_32_32_resp_t           axil_idle_resp;

    assign sys_axi_idle_req  = '0;
    assign jtag_axi_idle_req = '0;
    assign axil_idle_req     = '0;
    // DTP CSR: no TB err_slv, matching the single-instance no-placeholder policy.
    assign axil_idle_resp    = '0;

    telemetry_receiver_pkg::telemetry_data_t
        [smc_config_pkg::NumTelemetryReceivers-1:0] telemetry_idle_data;
    telemetry_receiver_pkg::atb_id_t
        [smc_config_pkg::NumTelemetryReceivers-1:0] telemetry_idle_id;
    assign telemetry_idle_data = '0;
    assign telemetry_idle_id   = '0;

    // Fault outputs of this instance, latched sticky until cold reset. Read by
    // the dual leaves as dut_/bfm_*_seen_o on smc_uvm_top.
    smc_pkg::smc_ras_t smc_ras;
    logic cluster_ded;
    logic wdt_first_timeout;
    logic wdt_second_timeout;
    logic cluster_ded_seen_q;
    assign cluster_ded        = smc_ras.cluster_ded;
    assign wdt_first_timeout  = smc_ras.wdt_first_timeout;
    assign wdt_second_timeout = smc_ras.wdt_second_timeout;
    logic wdt_first_timeout_seen_q;
    logic wdt_second_timeout_seen_q;
    always_ff @(posedge clk_smc or negedge rst_cold_ni) begin
        if (!rst_cold_ni) begin
            cluster_ded_seen_q        <= 1'b0;
            wdt_first_timeout_seen_q  <= 1'b0;
            wdt_second_timeout_seen_q <= 1'b0;
        end else begin
            if (cluster_ded)        cluster_ded_seen_q        <= 1'b1;
            if (wdt_first_timeout)  wdt_first_timeout_seen_q  <= 1'b1;
            if (wdt_second_timeout) wdt_second_timeout_seen_q <= 1'b1;
        end
    end
    assign smc_cluster_ded_seen_o        = cluster_ded_seen_q;
    assign smc_wdt_first_timeout_seen_o  = wdt_first_timeout_seen_q;
    assign smc_wdt_second_timeout_seen_o = wdt_second_timeout_seen_q;

    // The I3C DAT/DCT/RLT table memories live inside smc_ip_integration, so
    // each of u_dut and u_bfm carries its own set. The OCCP flow depends on
    // that: the controller's ENTDAA or SETDASA writes its own DAT and the
    // target's core reads a different one.

    smc_wrapper #(
        .ROM_INIT_FILE (ROM_INIT_FILE)
    ) u_smc_wrapper (
        .powergood_i                (powergood_i),
        .powergood_stable_o         (powergood_stable_o),
        .rst_cold_ni                (rst_cold_ni),
        .rst_cold_stable_ref_clk_no (rst_cold_stable_ref_clk_no),
        .rst_primary_ref_clk_no     (),
        .rst_primary_smc_clk_no     (rst_primary_smc_clk_no),
        .rst_wdt_smc_clk_no         (),
        .rst_primary_periph_clk_no  (),
        .sys_axi_in_req_i           (sys_axi_idle_req),
        .sys_axi_in_resp_o          (),
        .jtag_axi_in_req_i          (jtag_axi_idle_req),
        .jtag_axi_in_resp_o         (),
        .axil_smc_otp_jtag_req_i    (axil_idle_req),
        .axil_smc_otp_jtag_resp_o   (),
        .sep_axi_in_req_i           (sep_axi_in_req_i),
        .sep_axi_in_resp_o          (sep_axi_in_resp_o),
        .output_axi_req_o           (output_axi_req_o),
        .output_axi_resp_i          (output_axi_resp_i),
        .axil_dtp_csr_req_o         (),
        .axil_dtp_csr_resp_i        (axil_idle_resp),
        .shadow_regs_o              (),
        .lsio_interface_select_o    (),
        .gpio_pad_io                (gpio_pad_io),
        .rst_cool_n_from_pin_i      (rst_cool_ni),
        .spi_enable_i               (1'b0),
        .spi_clk_i                  (1'b0),
        .spi_txd_i                  ('0),
        .spi_cs_n_i                 (1'b1),
        .spi_cs_oe_n_i              (1'b1),
        .spi_cs_ie_n_i              (1'b1),
        .spi_clk_ie_n_i             (1'b1),
        .spi_clk_oe_n_i             (1'b1),
        .spi_dqs_ie_n_i             (1'b1),
        .spi_dqs_oe_n_i             (1'b1),
        .spi_dq_ie_n_i              ('1),
        .spi_dq_oe_n_i              ('1),
        .spi_rxd_o                  (),
        .spi_rxds_o                 (),
        .spi_mem_rebar_oepad_i      (1'b0),
        .spi_mem_rebar_opad_i       (1'b0),
        .spi_mem_rebar_iepad_i      (1'b0),
        .spi_mem_rebar_ipad_o       (),
        .clk_telemetry_i            (clk_smc),
        .rst_telemetry_ni           (rst_cold_ni),
        .telemetry_atdata_i         (telemetry_idle_data),
        .telemetry_atid_i           (telemetry_idle_id),
        .telemetry_atready_o        (),
        .telemetry_atvalid_i        ('0),
        .telemetry_afvalid_o        (),
        .telemetry_afready_i        ('1),
        .smc_ras_o                  (smc_ras),
        .smc_global_base_o          (),
        .smc_region_size_o          (),
        .smc_ext_interrupts_i       ('0),
        .sep_mailbox_interrupts_i   ('0),
        .sep_wdt_reset_n_i          (1'b1),
        .smc_fuse_sense_done_o      (smc_fuse_sense_done_o),
        .smc_fuse_reset_n_delayed_o (),
        .skip_mem_repair_o          (),
        .ext_boot_seq_done_i        (1'b1),
        // Tied low: the eFuse sense bypass is unreachable here;
        // docs/SMC_VPLAN.adoc Known Limitations "Bench tie-offs" carries the row.
        .sep_security_disable_i     (1'b0),
        .lc_state_i                 (lc_state_i),
        .smc_ndmreset_request_i     ('0),
        .smc_ndmreset_process_o     (),
        .smc_ext_mailbox_interrupts_o (),
        .isolate_sequence_trigger_i        (1'b0),
        .isolate_req_ack_i          ('0),
        .isolate_req_o              (),
        .ss_reset_complete_i        ('1),
        .ss_config_o                (),
        .sync_irq_o                 (),
        .smc_disable_sram_auto_init_i (1'b1),
        .smc_init_mem_done_o        (smc_init_mem_done_o),
        .chiplet_is_primary_i       (chiplet_is_primary_i),
        .timer_count_o              (),
        .smc_core_reset_vector_strap_valid_i (1'b0),
        .smc_core_reset_vector_strap_i       (56'h0),
        .boot_stall_jtag_ovrd_i     (1'b0),
        .boot_stall_jtag_val_i      (1'b0),
        .boot_stall_combined_o      (),
        .jtag_reset_ctrl_i          ('0),
        .cla_ext_action_custom_o    (),
        .xtrigger_ss_o              (),
        .xtrigger_ss_i              ('0),
        .tdr_dbg_ctrl_clock_stop_en_i          (1'b0),
        .tdr_dbg_ctrl_clocks_stopped_by_cla_o  (),
        .ext_debug_bus_i            ('0),
        .test_en_i                  (1'b0),
        .scan_rst_ni                (1'b1),
        // Driven per instance from the top. Idle is done/success/pass high and
        // abort low, because without an external BISR/MBIST agent the boot
        // sequencer waits forever if `done` stays low.
        .mem_repair_done_i          (mem_repair_done_i),
        .mem_repair_success_i       (mem_repair_success_i),
        .mem_repair_abort_i         (mem_repair_abort_i),
        .mbist_done_i               (mbist_done_i),
        .mbist_pass_i               (mbist_pass_i),
        .mbist_abort_i              (mbist_abort_i),
        .smc_cpu_jtag_TCK_i         (1'b0),
        .smc_cpu_jtag_TMS_i         (1'b1),
        .smc_cpu_jtag_TDI_i         (1'b0),
        .smc_cpu_jtag_TDO_data_o    (),
        .smc_cpu_jtag_reset_i       (1'b1),
        .smc_cpu_jtag_mfr_id_i      (11'h2AA),
        .smc_cpu_jtag_part_number_i (16'h0CA0),
        .smc_cpu_jtag_version_i     (4'h1),
        .gated_clk_periph_i3c_o     (),
        .gpio_interrupt_o           (),
        .uart_interrupt_o           (),
        .i2c_interrupt_o            (),
        .i3c_interrupt_o            (),
        .efuse_debug_bus_o          ()
    );

    assign clk_smc    = u_smc_wrapper.clk_sys;
    assign clk_ref    = u_smc_wrapper.clk_ref;
    assign clk_periph = u_smc_wrapper.clk_periph;

    localparam logic [smc_pkg::SmcLocalAddrWidth-1:0] ExternalGpioCtrlBase =
        smc_top_addrmap_pkg::SMC_TOP_SMC_EXTERNAL_MANDATORY_GPIO_CTRL_BASE_ADDR(0);
    localparam logic [smc_pkg::SmcLocalAddrWidth-1:0] ExternalGpioCtrlEnd =
        ExternalGpioCtrlBase +
        smc_top_addrmap_pkg::SMC_TOP_SMC_EXTERNAL_MANDATORY_GPIO_CTRL_TOTAL_SIZE;

    always_ff @(posedge clk_smc or negedge rst_cold_ni) begin
        if (!rst_cold_ni) begin
            external_gpio_ctrl_access_seen_o <= 1'b0;
        end else if (
            (u_smc_wrapper.u_smc.smc_external_req_o.aw_valid &&
             u_smc_wrapper.u_smc.smc_external_req_o.aw.addr >= ExternalGpioCtrlBase &&
             u_smc_wrapper.u_smc.smc_external_req_o.aw.addr < ExternalGpioCtrlEnd) ||
            (u_smc_wrapper.u_smc.smc_external_req_o.ar_valid &&
             u_smc_wrapper.u_smc.smc_external_req_o.ar.addr >= ExternalGpioCtrlBase &&
             u_smc_wrapper.u_smc.smc_external_req_o.ar.addr < ExternalGpioCtrlEnd)
        ) begin
            external_gpio_ctrl_access_seen_o <= 1'b1;
        end
    end

    // The CPU memory macros sit inside smc_ip_integration, so the counters come
    // from the DV collateral bound into it rather than from wrapper ports.
    assign rom_read_count_o =
        u_smc_wrapper.u_smc_ip_integration.u_smc_cpu_mem_dv.rom_read_count_q;
    assign scratch_read_count_o =
        u_smc_wrapper.u_smc_ip_integration.u_smc_cpu_mem_dv.scratch_ram_read_count_q;
    assign scratch_write_count_o =
        u_smc_wrapper.u_smc_ip_integration.u_smc_cpu_mem_dv.scratch_ram_write_count_q;

endmodule : smc_dual_inst
`endif  // SMC_DUAL
