// SPDX-License-Identifier: Apache-2.0
// SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
//
// SEP OSS DV testbench top, shared by the native cocotb / PyUVM flow and
// the SystemVerilog UVM flow. ONE module, two shapes:
//   * default (cocotb, `--dut sep`): the pin-level ANSI port list cocotb
//     drives and samples;
//   * `UVM` (SV-UVM, `--dut sep --framework uvm`): the port list is replaced
//     by internal TB signals and the harness block at the end of the module
//     adds the clocks, the shared-VIP interfaces on the CPU-LSU splice,
//     quiescent tie-offs, uvm_config_db publication, and run_test(). Test
//     classes are compiled via `include "sep_tests.sv".
// Every TB signal is declared once, in tb/sep_tb_signal_list.svh, and
// expanded into the selected shape by the SEP_TB_* macros below.
//
// Wraps the `sep_wrapper` DUT (hw/top/sep_wrapper.sv, which instantiates the bare
// `sep` core from hw/sys/sep/rtl/sep.sv). Clocks, reset and boot controls are
// top-level ports. Every unused DUT port is tied to a benign idle value so
// nothing X-props.
//
// The primary stimulus path is the SEP CPU's own LSU AXI master bus
// `SEP_CORE.u_sep_cpu.lsu_axi_req` / `lsu_axi_resp`, sep_32_64_3_12
// (addr32/data64/id3/user12). A cocotbext-axi AxiMaster drives it through the
// flat `s_axi_*` ports. This path reaches the SEP-local fabric through the
// same ROM/xbar routing point as the core, so the external SMN inbound filter
// is NOT in the path. `smn_inbound` is brought out as the flat `m_axi_*`
// master: the DUT's real external inbound port, which traverses the inbound
// filter. It idles unless a test drives it. The inbound-filter-gating test
// uses it to prove that feat_ctrl.sep_debug blocks or allows external AXI.
//
// Two run modes, selected by the `+cpu_boot` plusarg:
//   * no-CPU (default): the core (VeeR EL2) is held off
//     (mpc_reset_run_req=0) and cocotb drives the SEP fabric over s_axi. The
//     stub build (`SEP_CPU_STUB`) is the sole driver of lsu_axi_req and
//     assigns it from the tb's assembled request (`assign`, no `force`; see
//     shims/cpu/sep_cpu_stub.sv). The full-CPU VCS build force-splices the
//     same post-remap `lsu_axi_req` and holds `lsu_axi_resp_raw` idle.
//     The Verilator no_cpu build stays on the stub. The tb reads lsu_axi_resp
//     back by name.
//   * CPU firmware boot (+cpu_boot): runs on the full-CPU build, the core owns all of
//     its master buses, fetches firmware out of the wrapper's real TCM macros, and
//     runs. The boot test backdoor-loads the TCM (tb_backdoor_mem, on tcm_load_i),
//     passes the desired reset vector to this top, which drives the wrapper's
//     direct reset-vector input before reset releases, asserts mpc_reset_run_req,
//     and observes PC advance (sep_cpu_trace) plus the firmware console/PASS
//     magic on the outbound mailbox responder (sep_outbound_mbx).
//
// Boot/reset invariants:
//   * ext_boot_seq_done_i = 1   (DUT port, driven by cocotb)
//   * +skip_fuse_sense          (RTL plusarg, set by tests that bypass real sense)
//   * smc_fuse_sense_done_i     (TB-modelled; +sep_smc_fuse_sense_hold holds it low)
//   * mpc_reset_run_req         (0 = hold the CPU off [no_cpu]; 1 = run [cpu])
//
// The CPU LSU req/resp struct (vendor/pulp-platform/axi AXI_TYPEDEF_ALL) is
// bridged to flat `s_axi_*` ports so cocotb binds via
// AxiBus.from_prefix(dut, "s_axi").

`timescale 1ps/1fs

// KMCSR field positions: the KM tap and inject port widths of
// sep_tb_signal_list.svh read them, so the header precedes the module.
`include "km_csr_reg.svh"

// Shape selection for sep_tb_signal_list.svh: the same list expands as the
// ANSI port list (cocotb) or as internal TB signals (`UVM`). The macros live
// only from here to the `undef block after the module header.
`ifndef UVM
    // cocotb shape: every entry is a pin-level ANSI port, published to cocotb
    // through the Verilator metacomment (sep_public_scope.vlt publishes the
    // whole module as well).
    `define SEP_TB_IN_FIRST(dtype, name) input  wire dtype name /*verilator public_flat_rw*/
    `define SEP_TB_IN(dtype, name)     , input  wire dtype name /*verilator public_flat_rw*/
    `define SEP_TB_OUT(dtype, name)    , output dtype name /*verilator public_flat_rw*/
`else
    // SV-UVM shape: every entry is an internal TB signal for the harness
    // block at the end of this module.
    `define SEP_TB_IN_FIRST(dtype, name) dtype name;
    `define SEP_TB_IN(dtype, name) dtype name;
    `define SEP_TB_OUT(dtype, name) dtype name;
`endif

// The signal list qualifies every package-scoped type explicitly, so the DUT
// package imports follow the header (a module header that carries imports and
// no port list is rejected by some frontends).
module sep_uvm_top
`ifndef UVM
(
    `include "sep_tb_signal_list.svh"
);
`else
;
    `include "sep_tb_signal_list.svh"
`endif

`undef SEP_TB_IN_FIRST
`undef SEP_TB_IN
`undef SEP_TB_OUT

    import sep_pkg::*;
    import sep_crypto_pkg::*;
    import sep_io_pkg::*;

    // A TB input bit other than 1 reads 0, so an undriven responder-control pin
    // (X or Z on a 4-state simulator) keeps the responder at its default.
    function automatic logic [63:0] tb_pin_ones(input logic [63:0] v);
        for (int i = 0; i < 64; i++) tb_pin_ones[i] = (v[i] === 1'b1);
    endfunction

    // ------------------------------------------------------------------
    // DUT-flavor XMR roots. The DUT is `sep_wrapper`, so sep-internal state lives
    // under u_dut.u_sep and the OSS IP integration (memory macros, generic efuse
    // model) under u_dut.u_sep_ip_integration. The OpenTitan SPI host is inside
    // the `sep` core. Every sep-internal XMR read routes through `SEP_CORE /
    // `SEP_IPI so one probe text is used throughout.
    // ------------------------------------------------------------------
    `define SEP_CORE u_dut.u_sep
    `define SEP_IPI  u_dut.u_sep_ip_integration
    // The entropy complex sits below sep_crypto inside sep_trng, which owns the
    // shared TRNG reset. Naming that level once means a hierarchy change is made
    // here rather than at every entropy probe and assertion scope below.
    `define SEP_ESRC `SEP_CORE.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan
    `define SEP_DRBG `SEP_CORE.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan

    // ------------------------------------------------------------------
    // Idle / benign tie-off nets for the unused external ports.
    // ('0 default-init on structs keeps every input req/rsp port at idle.)
    // ------------------------------------------------------------------
    // SMN inbound external AXI: assembled (combinationally, below) from the flat
    // m_axi_* master inputs and read back to the flat m_axi_* outputs. Always wired
    // to the DUT's smn_inbound_axi_req_i port (idles unless a test drives m_axi_*).
    sep_pkg::sep_system_peripherals_internal_axi_req_t  smn_inbound_req_drive;
    sep_pkg::sep_system_peripherals_internal_axi_resp_t smn_inbound_resp_w;
    // SEP->SMC external AXI. With SEP_SMC_MEM_MODEL the shared AXI slave agent
    // responds (real R/W to SMC scratch + SRAM) so the Boot ROM can run its SMC
    // scratch round-trip + non-SPI manifest fetch. Every other build answers
    // through the BH-SMC responder, which is idle unless the hook is enabled.
    sep_pkg::sep_system_peripherals_internal_axi_req_t  ext_to_smc_req_w;
    sep_pkg::sep_system_peripherals_internal_axi_resp_t ext_to_smc_resp_w;
    // BH-SMC (docs/SEP_TB_ARCH.adoc, HDL Top port table): the SMC aperture
    // inputs and the SMC responder for builds without SEP_SMC_MEM_MODEL. A leaf
    // sets bh_smc_en_i, bh_smc_base_i and bh_smc_size_i before it releases
    // reset, or a run passes +sep_smc_aperture_base=<hex> and
    // +sep_smc_aperture_size=<hex>. The port drive wins over the plusargs. With
    // neither, both aperture inputs are 0 and the responder stays idle, as in
    // a build with no SMC.
    logic        bh_smc_en;
    logic [55:0] bh_smc_base;
    logic [55:0] bh_smc_size;
    logic        bh_smc_pa_en = 1'b0;
    logic [55:0] bh_smc_pa_base = '0;
    logic [55:0] bh_smc_pa_size = '0;
    initial begin
        if ($value$plusargs("sep_smc_aperture_base=%h", bh_smc_pa_base) &&
            $value$plusargs("sep_smc_aperture_size=%h", bh_smc_pa_size)) begin
            bh_smc_pa_en = 1'b1;
            $display("[tb] BH-SMC aperture from plusargs: base=0x%0h size=0x%0h",
                     bh_smc_pa_base, bh_smc_pa_size);
        end
    end
    always_comb begin
        if (bh_smc_en_i === 1'b1) begin
            bh_smc_en   = 1'b1;
            bh_smc_base = bh_smc_base_i;
            bh_smc_size = bh_smc_size_i;
        end else if (bh_smc_pa_en) begin
            bh_smc_en   = 1'b1;
            bh_smc_base = bh_smc_pa_base;
            bh_smc_size = bh_smc_pa_size;
        end else begin
            bh_smc_en   = 1'b0;
            bh_smc_base = '0;
            bh_smc_size = '0;
        end
    end
    assign smc_base_probe_o = u_dut.smc_global_base_addr_i;
    assign smc_size_probe_o = u_dut.smc_region_size_i;
    // SEP-OTP JTAG AXI-Lite: assembled from the flat j_axi_* master inputs (below).
    sep_efuse_pkg::efuse_axil_req_t   j_axil_req_drive;
    sep_efuse_pkg::efuse_axil_resp_t  j_axil_resp_w;
    sep_pkg::jtag_sep_reset_ctrl_t   jtag_sep_reset_ctrl_drive;
    // IC_RESET TDR storage for the SEP slice. Width is the integrator SEP-slice
    // table: 8 ports when SEP=1 (doc/integrator/src/smu-composition.adoc). The TAP
    // instruction that selects the TDR is outside this DUT. tdr_en selects
    // the register; otherwise the per-port pins drive the same struct.
    localparam int unsigned SepIcResetPorts = 8;
    prim_jtag_pkg::jtag_scan_ctrl_t ic_reset_scan_ctrl;
    prim_jtag_pkg::jtag_tap_ctrl_t  ic_reset_tap_ctrl;
    logic [SepIcResetPorts-1:0]     ic_reset_ovrd_w;
    logic [SepIcResetPorts-1:0]     ic_reset_ctrl_n_w;
    sep_pkg::jtag_sep_reset_ctrl_t  ic_reset_sep_packed;
    always_comb begin
        ic_reset_scan_ctrl         = '0;
        ic_reset_scan_ctrl.tck     = jtag_ic_reset_tck_i;
        ic_reset_scan_ctrl.select  = jtag_ic_reset_select_i;
        ic_reset_scan_ctrl.capture_en = jtag_ic_reset_capture_en_i;
        ic_reset_scan_ctrl.shift_en   = jtag_ic_reset_shift_en_i;
        ic_reset_scan_ctrl.update_en  = jtag_ic_reset_update_en_i;
        ic_reset_scan_ctrl.rst_n  = jtag_ic_reset_rst_n_i;
        ic_reset_scan_ctrl.chrst_n = 1'b1;
        ic_reset_tap_ctrl          = '0;
        ic_reset_tap_ctrl.trst_n   = jtag_ic_reset_trst_n_i;
        ic_reset_tap_ctrl.tck      = jtag_ic_reset_tck_i;
    end
    jtag_ic_reset_reg #(
        .NUM_IC_RESET_PORTS(SepIcResetPorts)
    ) u_ic_reset_sep (
        .scan_ctrl_i      (ic_reset_scan_ctrl),
        .scan_in_i        (jtag_ic_reset_tdi_i),
        .scan_out_o       (jtag_ic_reset_tdo_o),
        .tap_ctrl_i       (ic_reset_tap_ctrl),
        .ic_reset_ovrd_o  (ic_reset_ovrd_w),
        .ic_reset_ctrl_n_o(ic_reset_ctrl_n_w)
    );
    assign ic_reset_sep_packed.ovrd = ic_reset_ovrd_w;
    assign ic_reset_sep_packed.val  = ic_reset_ctrl_n_w;
    always_comb begin
        if (jtag_ic_reset_tdr_en_i === 1'b1) begin
            jtag_sep_reset_ctrl_drive = ic_reset_sep_packed;
        end else begin
        jtag_sep_reset_ctrl_drive = '0;
        // Ports are Z until cocotb drive_idle_defaults. Treat only 1 as hold.
        jtag_sep_reset_ctrl_drive.ovrd.otbn_jtag_rst_n_ovrd =
            (jtag_otbn_rst_hold_i === 1'b1);
        jtag_sep_reset_ctrl_drive.ovrd.aes_jtag_rst_n_ovrd =
            (jtag_aes_rst_hold_i === 1'b1);
        jtag_sep_reset_ctrl_drive.ovrd.hmac_jtag_rst_n_ovrd =
            (jtag_hmac_rst_hold_i === 1'b1);
        jtag_sep_reset_ctrl_drive.ovrd.kmac_jtag_rst_n_ovrd =
            (jtag_kmac_rst_hold_i === 1'b1);
        jtag_sep_reset_ctrl_drive.ovrd.trng_jtag_rst_n_ovrd =
            (jtag_trng_rst_hold_i === 1'b1);
        jtag_sep_reset_ctrl_drive.ovrd.abr_jtag_rst_n_ovrd =
            (jtag_abr_rst_hold_i === 1'b1);
        jtag_sep_reset_ctrl_drive.ovrd.sep_reset_n_ovrd =
            (jtag_sep_reset_n_ovrd_i === 1'b1);
        jtag_sep_reset_ctrl_drive.val.sep_reset_n_val =
            (jtag_sep_reset_n_val_i === 1'b1);
        end
    end

    // Outbound mailbox responder buses and CPU trace -- the DUT struct nets the
    // wrapper flow needs.
    sep_pkg::sep_system_peripherals_outbound_axi_req_t  smn_outbound_req_w;
    sep_pkg::sep_system_peripherals_outbound_axi_resp_t smn_outbound_resp_w;
    sep_cpu_trace_t    cpu_trace_w;

    // Cocotb drives rst_ni after time 0. Until then the input wire is Z, and
    // PeakRDL immediate asserts in an always_ff else treat `if (~arst_n)` as
    // false when arst_n is X/Z. Hold 0 until the port is a known 0/1, then
    // follow. The bring-up presents rst_ni high before asserting it, so the
    // assertion is a real falling edge and every async-reset flop loads its
    // reset value (sep_base_test.assert_cold_reset).
    // An X/Z on the port AFTER cocotb has driven it is a testbench defect, not
    // the bring-up window: latching the last good level would hide it for the
    // rest of the run, so it fails here instead. rst_n_driven marks the window
    // closed on the first known level.
    logic rst_n_int = 1'b0;
    logic rst_n_driven = 1'b0;
    always @(*) begin
        if ((rst_ni === 1'b0) || (rst_ni === 1'b1)) begin
            rst_n_int = rst_ni;
            rst_n_driven = 1'b1;
        end else if (rst_n_driven) begin
            $error("%0t: rst_ni went %b after being driven; the DUT is running on the last known level",
                   $time, rst_ni);
        end
    end

`ifndef VERILATOR
    initial begin
        // A JTAG reset override skips isolation, so an engine can drop an
        // ungranted EDN request with no cancel; no word is lost or misrouted.
        if ($test$plusargs("sep_edn_jtag_reset_waive")) begin
            $display("[tb] crypto EDN request-hold checks off (+sep_edn_jtag_reset_waive)");
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .u_arbiter.ReqStaysHighUntilGranted0_M);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .u_arbiter.LockArbDecision_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[0].AxisEdnReqStableUnlessEndpointCancelled_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[1].AxisEdnReqStableUnlessEndpointCancelled_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[2].AxisEdnReqStableUnlessEndpointCancelled_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[3].AxisEdnReqStableUnlessEndpointCancelled_A);
        end
        // SHA-256-only prim_sha2_32 (MultimodeEn=0) ties inner digest_mode_i to
        // SHA2_None. ValidDigestModeFlag_A requires {SHA2_256, SHA2_384, SHA2_512}
        // on every hash beat, so it is not a contract on those instances. HMAC
        // and DMA use MultimodeEn=1 and keep the check. $assertoff scopes are
        // resolved from this module, so these are downward XMRs (a module-name
        // scope does not resolve).
        $assertoff(0, `SEP_ESRC
            .u_sha256_whitener.u_sha2.gen_sha256_logic.u_prim_sha2_256
            .ValidDigestModeFlag_A);
        $assertoff(0, `SEP_ESRC
            .u_sha256_whitener.u_sha2.gen_sha256_logic.u_prim_sha2_256.u_pad
            .ValidDigestModeFlag_A);
        $assertoff(0, `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper
            .u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
            .u_sha256_rma_sip_token.u_prim_sha2_32.gen_sha256_logic
            .u_prim_sha2_256.ValidDigestModeFlag_A);
        $assertoff(0, `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper
            .u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
            .u_sha256_rma_sip_token.u_prim_sha2_32.gen_sha256_logic
            .u_prim_sha2_256.u_pad.ValidDigestModeFlag_A);
        $assertoff(0, `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper
            .u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
            .u_sha256_rma_chiplet_token.u_prim_sha2_32.gen_sha256_logic
            .u_prim_sha2_256.ValidDigestModeFlag_A);
        $assertoff(0, `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper
            .u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
            .u_sha256_rma_chiplet_token.u_prim_sha2_32.gen_sha256_logic
            .u_prim_sha2_256.u_pad.ValidDigestModeFlag_A);
        $assertoff(0, `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper
            .u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
            .u_sha256_sec_disable_token.u_prim_sha2_32.gen_sha256_logic
            .u_prim_sha2_256.ValidDigestModeFlag_A);
        $assertoff(0, `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper
            .u_efuse_interface_controller.gen_mmr_reg.u_efuse_token_processing
            .u_sha256_sec_disable_token.u_prim_sha2_32.gen_sha256_logic
            .u_prim_sha2_256.u_pad.ValidDigestModeFlag_A);

    end

    // The watchdog reset resets the CPU but not the interconnect, and does not
    // drain its transactions; the cold reset that follows every watchdog timeout
    // clears that state (doc/trm/src/reset.adoc, Watchdog timeout). A B
    // outstanding at a wdt_rst_ni_i pulse can reach the CPU LSU demux after the
    // CPU reset has cleared its per-ID counters, and the counter assertions then
    // fire on a state the contract leaves open until the cold reset. With
    // +sep_lsu_demux_underflow_waive the LSU demux assertions are off from each
    // wdt_rst_ni_i fall to the next rst_ni fall.
    bit lsu_demux_waive_plusarg;
    initial lsu_demux_waive_plusarg = $test$plusargs("sep_lsu_demux_underflow_waive");
    always @(negedge wdt_rst_ni_i) begin
        if (lsu_demux_waive_plusarg) begin
            $display("%0t: [tb] LSU demux assertions off to rst_ni (+sep_lsu_demux_underflow_waive)",
                     $time);
            $assertoff(0, `SEP_CORE.u_sep_cpu.u_lsu_axi_demux);
        end
    end
    always @(negedge rst_ni) begin
        if (lsu_demux_waive_plusarg) begin
            $display("%0t: [tb] LSU demux assertions on at rst_ni (+sep_lsu_demux_underflow_waive)",
                     $time);
            $asserton(0, `SEP_CORE.u_sep_cpu.u_lsu_axi_demux);
        end
    end

    // The secure DMA alias remap moves AW.addr by the SEP_LOCAL_BASE_ADDR offset
    // and passes W unchanged, so with a base that is not a multiple of 8 a
    // remapped write keeps its strobes on the lanes of the alias address while
    // the address names other lanes. With +sep_dma_alias_strb_waive the DMA
    // master W_STRB_IN_LANES assertion is off while SEP_LOCAL_BASE_ADDR[2:0]
    // is not 0 and on while it is 0; every other u_dma_axi_sva rule stays on.
    bit dma_alias_strb_waive_plusarg;
    initial dma_alias_strb_waive_plusarg = $test$plusargs("sep_dma_alias_strb_waive");
    always @(`SEP_CORE.sep_local_base_addr[2:0]) begin
        if (dma_alias_strb_waive_plusarg) begin
            if (`SEP_CORE.sep_local_base_addr[2:0] != 3'b0) begin
                $display("%0t: [tb] DMA W_STRB_IN_LANES off (+sep_dma_alias_strb_waive, base[2:0]=%0d)",
                         $time, `SEP_CORE.sep_local_base_addr[2:0]);
                $assertoff(0, u_dma_axi_sva.gen_axi4_rules.OCAH_AXI_W_STRB_IN_LANES);
            end else begin
                $display("%0t: [tb] DMA W_STRB_IN_LANES on (+sep_dma_alias_strb_waive)", $time);
                $asserton(0, u_dma_axi_sva.gen_axi4_rules.OCAH_AXI_W_STRB_IN_LANES);
            end
        end
    end
`endif

    // TB-owned CPU lockstep stimulus/observation. Initialised: an undriven
    // lockstep_ctrl_i would reach the core as X under RV_LOCKSTEP_ENABLE.
    sep_pkg::sep_lockstep_ctrl_t   lockstep_ctrl_i = '0;
    sep_pkg::sep_lockstep_status_t lockstep_status_o;
    sep_lifecycle_ctrl_pkg::dbg_disable_t dbg_disable_w;
    assign dbg_disable_stap_io_o            = dbg_disable_w.stap_io;
    assign dbg_disable_stap_smc_o           = dbg_disable_w.stap_smc;
    assign dbg_disable_stap_sep_o           = dbg_disable_w.stap_sep;
    assign dbg_disable_stap_extra_o         = dbg_disable_w.stap_extra;
    assign dbg_disable_stap_host_o          = dbg_disable_w.stap_host;
    assign dbg_disable_dft_secure_o         = dbg_disable_w.dft_secure;
    assign dbg_disable_dft_nonsecure_o      = dbg_disable_w.dft_nonsecure;
    assign dbg_disable_dfd_o                = dbg_disable_w.dfd;
    assign dbg_disable_smc_jtag2axi_o       = dbg_disable_w.smc_jtag2axi;
    assign dbg_disable_smc_otp_jtag2axi_o   = dbg_disable_w.smc_otp_jtag2axi;
    assign dbg_disable_sep_otp_jtag2axi_o   = dbg_disable_w.sep_otp_jtag2axi;
    assign dbg_disable_all_o                = dbg_disable_w;

    // TB-owned JTAG pins. In +cpu_boot mode the TB shifts a reset-vector TDR
    // sequence (see init_reset_vector_tdr). They remain at the idle TAP-reset
    // values for no-CPU tests. TRST starts high and falls at 1 ps, so the TAP
    // and its reset-vector TDR see a reset edge on a four-state simulator;
    // otherwise the TDR, and the core reset PC it drives, stay X.
    logic jtag_tck   = 1'b0;
    logic jtag_tms   = 1'b0;
    logic jtag_tdi   = 1'b0;
    logic jtag_trst_n = 1'b1;
    initial begin : init_tap_trst
        #1ps;
        jtag_trst_n = 1'b0;
    end

    localparam logic [4:0] ResetVectorTdrIr = 5'h18;

    // Core TAP pin select (top-port drive, docs/SEP_TB_ARCH.adoc). With
    // jtag_bench_own_i = 1 the cocotb pins drive the TAP; otherwise the
    // registers above do, and every leaf that leaves the select at 0 sees the
    // TAP exactly as before.
    logic jtag_core_tck, jtag_core_tms, jtag_core_tdi, jtag_core_trst_n;
    assign jtag_core_tck    = (jtag_bench_own_i === 1'b1) ? jtag_tck_i    : jtag_tck;
    assign jtag_core_tms    = (jtag_bench_own_i === 1'b1) ? jtag_tms_i    : jtag_tms;
    assign jtag_core_tdi    = (jtag_bench_own_i === 1'b1) ? jtag_tdi_i    : jtag_tdi;
    assign jtag_core_trst_n = (jtag_bench_own_i === 1'b1) ? jtag_trst_n_i : jtag_trst_n;

    task automatic jtag_tb_clock(input logic tms, input logic tdi);
        jtag_tms = tms;
        jtag_tdi = tdi;
        #1ps;
        jtag_tck = 1'b1;
        #1ps;
        jtag_tck = 1'b0;
        #1ps;
    endtask

    task automatic program_reset_vector_tdr(input logic [31:0] vector);
        int bit_idx;

        if (vector[0] !== 1'b0) begin
            $fatal(1,
                   "[SEP OSS DV] Reset-vector TDR requires a halfword-aligned address: 0x%08x",
                   vector);
        end

        // Assert and release TRST, then explicitly enter Run-Test/Idle.
        jtag_trst_n = 1'b0;
        jtag_tck = 1'b0;
        #1ps;
        jtag_trst_n = 1'b1;
        repeat (5) jtag_tb_clock(1'b1, 1'b0);
        jtag_tb_clock(1'b0, 1'b0);

        // Select-IR-Scan and load RSTVEC (0x18), LSB first.
        jtag_tb_clock(1'b1, 1'b0); // Select-DR-Scan
        jtag_tb_clock(1'b1, 1'b0); // Select-IR-Scan
        jtag_tb_clock(1'b0, 1'b0); // Capture-IR
        jtag_tb_clock(1'b0, 1'b0); // Shift-IR
        for (bit_idx = 0; bit_idx < 5; bit_idx++) begin
            jtag_tb_clock(bit_idx == 4, ResetVectorTdrIr[bit_idx]);
        end
        jtag_tb_clock(1'b1, 1'b0); // Update-IR
        jtag_tb_clock(1'b0, 1'b0); // Run-Test/Idle

        // Select-DR-Scan and shift the reset vector, LSB first. RSTVEC stores
        // PC[31:1], so bit 0 is reserved and always shifts as zero.
        jtag_tb_clock(1'b1, 1'b0); // Select-DR-Scan
        jtag_tb_clock(1'b0, 1'b0); // Capture-DR
        jtag_tb_clock(1'b0, 1'b0); // Shift-DR
        for (bit_idx = 0; bit_idx < 32; bit_idx++) begin
            jtag_tb_clock(bit_idx == 31, bit_idx == 0 ? 1'b0 : vector[bit_idx]);
        end
        jtag_tb_clock(1'b1, 1'b0); // Update-DR
        jtag_tb_clock(1'b0, 1'b0); // Run-Test/Idle

        jtag_tms = 1'b0;
        jtag_tdi = 1'b0;
        $display("[SEP OSS DV] Reset-vector TDR programmed to 0x%08x", vector);
    endtask

    // The core takes its reset vector from the reset-vector TDR (IR 0x18), and only
    // while SEP core debug is permitted. While dbg_disable_o.stap_sep is 1 the TAP is
    // held in reset and the core starts at the Boot ROM base, and a SEP cold reset
    // clears the TDR (hw/sys/sep/doc/cpu.adoc, Reset Vector). After each rst_ni
    // assertion this block shifts rst_vec_i into the TDR on the first clock where
    // stap_sep reads 0 and sep_cpu_reset_n still reads 0: SEP core debug opens one
    // clk_i edge after fuse sensing completes, the CPU reset releases at least four
    // edges after it, and the shift takes 163 ps (54 TCK cycles of 3 ps after a 1 ps
    // TRST pulse), less than one clk_i period. A life-cycle state that keeps SEP core
    // debug disabled leaves the TDR at its reset value; the block then logs that it
    // did not shift. With jtag_bench_own_i = 1 the leaf owns the TAP pins, so the
    // block shifts nothing and logs that. It polls on the clock edge rather than a
    // bare level `wait`: a cocotb (VPI)-driven rst_vec_i update does not reliably
    // re-trigger a `wait` under Verilator.
    initial begin : init_reset_vector_tdr
        if ($test$plusargs("cpu_boot")) begin
            forever begin
                @(posedge clk_i);
                if (rst_ni !== 1'b0) continue;
                forever begin
                    @(posedge clk_i);
                    if (sep_cpu_reset_n_o === 1'b1) begin
                        if (!$isunknown(rst_vec_i) && (rst_vec_i !== '0))
                            $display("[SEP OSS DV] Reset-vector TDR not programmed: %s=%b %s",
                                     "stap_sep", dbg_disable_stap_sep_o,
                                     "at the CPU reset release");
                        break;
                    end
                    if ($isunknown(rst_vec_i) || (rst_vec_i === '0)) continue;
                    if ((rst_ni === 1'b1) && (dbg_disable_stap_sep_o === 1'b0)) begin
                        if (jtag_bench_own_i === 1'b1)
                            $display("[SEP OSS DV] Reset-vector TDR not programmed: %s",
                                     "jtag_bench_own_i=1, the leaf owns the core TAP pins");
                        else
                            program_reset_vector_tdr({rst_vec_i, 1'b0});
                        break;
                    end
                end
            end
        end
    end

    // ------------------------------------------------------------------
    // SEP DUT = sep_wrapper (smn_inbound driven by the flat m_axi_* external
    // master). Real memory macros + generic efuse model are internal (no
    // mem/efuse responder buses). SPI leaves the wrapper as the sep_io_pkg
    // struct pair (sep_io_spi_req_o / sep_io_spi_rsp_i); the TB bridges it to
    // the scalar pad ports below.
    // ------------------------------------------------------------------
    sep_io_pkg::sep_io_spi_req_t sep_io_spi_req_w;
    bit         spi_four_lane_q;
    logic [3:0] spi_rsp_sd_w;
    // The irq field of the SPI request, selected by name, so a leaf that
    // samples it does not depend on the struct layout.
    logic sep_io_spi_irq_w;
    assign sep_io_spi_irq_w = sep_io_spi_req_w.irq;
    // EXT_TRNG_NUM_AXIS must equal sep_crypto_pkg::SepCryptoEdnEndpointCount (3):
    // sep_crypto.u_sep_trng binds u_drbg_s3c_scan.edn_axis_o/i to drbg_int_axis_req/rsp as a
    // DIRECT packed-array connection, one mux leg per DRBG EDN endpoint
    // ([0]=Key Manager, [1]=crypto adapter, [2]=entropy pool). Width 2 truncates
    // that bind; sep_crypto.sv's g_drbg_endpoint_mux_width_check catches it under
    // simulators that evaluate elaboration-time $error (VCS). Verilator skips
    // that check, so the width must stay correct here.
    //
    // The third leg is NOT free. sep_entropy_fifo drives edn_req from the first
    // post-reset cycle, so once endpoint [2] is connected the DRBG grants it real
    // genbits blocks and a single seed serves several Generate commands. That is
    // why the CHK4 golden is demand-driven (sep_entropy_golden.genbits_block() /
    // genbits_gen_last()): a fixed glen-blocks-per-seed model desynchronises at
    // the first extra Generate. Truncating to 2 endpoints leaves the third leg's
    // inputs X-driven.
    //
    // SEP_SEC_DISABLE_TOKEN is the metal expected digest, not an AXI register.
    // Product RTL defaults it to 0, which no SHA-256 output matches. Bind the
    // SHA-256 of the all-zero 32-byte token so a frontdoor write of zeros can
    // take the match. This is the TB stand-in for the metal ECO; it does not
    // force security_disable.
    localparam bit [255:0] SecDisTbDigest =
        256'h66687aad_f862bd77_6c8fc18b_8e9f8e20_08971485_6ee233b3_902a591d_0d5f2925;
    // Read-only copy of the bound digest: a localparam has no simulator handle on
    // every tool, a net does. CTRL-BIND reads it.
    wire [255:0] sec_dis_digest_probe_o;
    assign sec_dis_digest_probe_o = SecDisTbDigest;
    // SMC fuse-sense completion. No SMC RTL is instantiated in this top, so the TB
    // stands in for what the SoC provides: the SMC finishes sensing its eFuse array
    // after reset and holds the indication high afterwards. Cold reset re-senses;
    // wdt_rst_ni does not, which is why this tracks rst_n_int and not the warm reset.
    //
    // The ROM polls this to completion in [S08] before reading any fuse shadow, so a
    // top that never asserts it hangs every boot. The same invariant is checked from
    // the firmware side as CHK-SEP-HOLD-RELEASE
    // (dv/fw/tests/common/smc_sep_xbar_protocol.h). +sep_smc_fuse_sense_hold keeps it
    // low, which is the stimulus for proving the ROM refuses to advance without it.
    // No declaration initializers: VCS rejects a variable that has both an
    // initializer and a procedural driver (ICPD_INIT). Each of these has exactly
    // one driver, the block that follows it.
    localparam int SmcFuseSenseCycles = 64;
    logic smc_fuse_sense_hold;
    logic smc_fuse_sense_done_model;
    int   smc_fuse_sense_count;
    initial begin
        smc_fuse_sense_hold = $test$plusargs("sep_smc_fuse_sense_hold");
        if (smc_fuse_sense_hold) begin
            $display("[tb] smc_fuse_sense_done held low (+sep_smc_fuse_sense_hold)");
        end
    end
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            smc_fuse_sense_count      <= 0;
            smc_fuse_sense_done_model <= 1'b0;
        end else if (smc_fuse_sense_hold) begin
            smc_fuse_sense_done_model <= 1'b0;
        end else if (smc_fuse_sense_count < SmcFuseSenseCycles) begin
            smc_fuse_sense_count <= smc_fuse_sense_count + 1;
        end else begin
            smc_fuse_sense_done_model <= 1'b1;
        end
    end

    // JTAG ID (docs/SEP_TB_ARCH.adoc, HDL Top port table): the TB input
    // jtag_id_i drives the sep_wrapper input jtag_id. An undriven (Verilator 0,
    // VCS z) or unknown value drives 0, so a leaf that does not drive it keeps
    // the ID at 0.
    logic [31:1] jtag_id_drive;
    assign jtag_id_drive = $isunknown(jtag_id_i) ? 31'h0 : jtag_id_i;

    sep_pkg::sep_ras_t sep_ras_w;
    assign lcc_sigint_err_probe_o = sep_ras_w.lc_sigint_err;
    assign km_unrecoverable_err_o = sep_ras_w.km_uncorrectable;
    assign km_recoverable_err_o   = sep_ras_w.km_correctable;
    assign sep_ras_probe_o        = sep_ras_w;

`ifndef UVM
    // The pre-sim hook (cocotb/dv_sim_prestage.py) writes the image a test selects to this
    // name in the sim directory; u_sep_boot_rom loads it at time 0.
    localparam string BootRomInitFile = "sep_boot_rom_init.hex";
`else
    // No SV-UVM test fetches or reads the boot ROM, so it loads no image.
    localparam string BootRomInitFile = "";
`endif

    sep_wrapper #(
        .EXT_TRNG_NUM_AXIS     (3),
        .SEP_SEC_DISABLE_TOKEN (SecDisTbDigest),
        .BOOT_ROM_INIT_FILE    (BootRomInitFile)
    ) u_dut (
        // Clocks / resets
        .clk_i                        (clk_i),
        .clk_wdt_i                    (clk_wdt_i),
        .rst_ni                       (rst_n_int),
        .dbg_rstb_i                   (dbg_rstb_i),
        .wdt_rst_ni                   (wdt_rst_ni_i),
        .entropy_rosc_sample_clk_i    (entropy_rosc_sample_clk_i),
        .clk_ref_i                    (clk_ref_i),
        .wdt_timer_rst_req_o          (wdt_timer_rst_req_o),

        // JTAG: the tb_top registers (driven only by the +cpu_boot reset-vector
        // TDR setup) unless a leaf takes the pins with jtag_bench_own_i.
        .jtag_tck_i                   (jtag_core_tck),
        .jtag_tms_i                   (jtag_core_tms),
        .jtag_tdi_i                   (jtag_core_tdi),
        .jtag_trst_ni                 (jtag_core_trst_n),
        .jtag_tdo_o                   (jtag_tdo_o),
        .jtag_tdoEn_o                 (jtag_tdoEn_o),
        .jtag_sep_reset_ctrl_i        (jtag_sep_reset_ctrl_drive),

`ifdef SEP_JTAG_AXIL_LIVE
        .axil_sep_otp_jtag_req_i      (j_axil_req_drive),
`else
        .axil_sep_otp_jtag_req_i      ('0),
`endif
        .axil_sep_otp_jtag_resp_o     (j_axil_resp_w),

        // MPC halt/run + CPU halt/run. A halt/run request pin other than 1
        // drives 0.
        .mpc_debug_halt_req_i         (tb_mpc_debug_halt_req === 1'b1),
        .mpc_debug_run_req_i          (tb_mpc_debug_run_req === 1'b1),
        .mpc_reset_run_req_i          (mpc_reset_run_req),
        .cpu_halt_req_i               (tb_cpu_halt_req === 1'b1),
        .cpu_run_req_i                (i_cpu_run_req_i),

        // DFT pins: functional mode (0 and 1) unless a leaf drives them.
        .test_en_i                    (test_en_i === 1'b1),
        .scan_rst_ni                  (scan_rst_ni_i !== 1'b0),
        .ext_boot_seq_done_i          (ext_boot_seq_done_i),

        // DMI enables: 0 unless a leaf drives them. A bit of the uncore read
        // data other than 1 drives 0.
        .dmi_core_enable              (dmi_core_enable_i === 1'b1),
        .dmi_uncore_enable            (dmi_uncore_enable_i === 1'b1),
        .dmi_uncore_en                (dmi_uncore_en_o),
        .dmi_uncore_wr_en             (dmi_uncore_wr_en_o),
        .dmi_uncore_addr              (),
        .dmi_uncore_wdata             (),
        .dmi_uncore_rdata             (32'(tb_pin_ones(64'(tb_dmi_uncore_rdata)))),
        .dmi_active                   (dmi_active_probe_o),

        .sep_cpu_trace                (cpu_trace_w),
        // Direct reset-vector input.
        .rst_vec                      (rst_vec_i),
        .jtag_id                      (jtag_id_drive),

        // Interrupts. timer_int and soft_int are the top-port drives
        // timer_int_i and soft_int_i, and the boundary PIC input is the
        // top-port drive sep_ext_interrupts_i (0 unless a leaf drives them).
        .timer_int                    (timer_int_i === 1'b1),
        .soft_int                     (soft_int_i === 1'b1),
        .sep_ext_interrupts_i         (sep_ext_interrupts_i),

        // SMN external AXI (outbound captured by the mailbox responder; inbound
        // driven by the flat m_axi_* master when live).
        .smn_outbound_axi_req_o       (smn_outbound_req_w),
        .smn_outbound_axi_resp_i      (smn_outbound_resp_w),
`ifdef SEP_SMN_INBOUND_AXI_LIVE
        .smn_inbound_axi_req_i        (smn_inbound_req_drive),
`else
        .smn_inbound_axi_req_i        ('0),
`endif
        .smn_inbound_axi_resp_o       (smn_inbound_resp_w),
        .sep_ext_to_smc_axi_req_o     (ext_to_smc_req_w),
        .sep_ext_to_smc_axi_resp_i    (ext_to_smc_resp_w),

        // LC demote. Real DUT outputs, brought out so a ROM boot test can observe
        // what BL0 actually wrote rather than what it said it wrote.
        .lcc_demote_state_1_o         (lcc_demote_state_1_probe_o),
        .lcc_demote_state_2_o         (lcc_demote_state_2_probe_o),

        // SPI: quad-lane struct boundary, bridged below to the pad ports
        // (sck/cs_n from req; MOSI = sd[0] out; MISO returns on rsp.sd[1];
        // spi_sd_o/spi_sd_oe_o and spi_sd_i carry all four lanes).
        .sep_io_spi_req_o             (sep_io_spi_req_w),
        .sep_io_spi_rsp_i             ('{sd: spi_rsp_sd_w}),

        // Wrapper status/debug outputs. Unconnected ports have no consumer
        // in this TB; the rest are real DUT outputs brought to tb ports.
        .lc_state_o                   (lc_state_probe_o),
        .feat_ctrl_o                  (feat_ctrl_o),
        .dbg_disable_o                (dbg_disable_w),
        .sep_fuse_dft_disable_o       (sep_fuse_dft_disable_o),
        .smc_fuse_dft_disable_o       (smc_fuse_dft_disable_o),
        .security_disable_o           (lcc_security_disable_probe_o),
        .secure_tm_o                  (secure_tm_o),
        .sep_ras_o                    (sep_ras_w),
        .efuse_debug_bus_o            (efuse_debug_bus_o),

        // Mailbox interrupts
        .smc_mailbox_interrupt_o      (smc_mailbox_interrupt_o),

        // eFuse status
        .smc_fuse_sense_done_i        (smc_fuse_sense_done_model),
        .sep_fuse_sense_done_o        (sep_fuse_sense_done_o),

        .secure_tm_req_i              (test_en_strap_i),

        // SMC address configuration tied to 0 (identity remap).
`ifdef SEP_SMC_MEM_MODEL
        // Route the SMC region (scratch 0x4003_9080+, straps 0x4040_3000, SMC SRAM
        // 0x4006_0000+ manifest) out the sep_ext_to_smc AXI to the TB's SMC
        // responder. The ROM boots secondary (non-SPI) and DMAs the manifest+BL1
        // from SMC SRAM.
        .smc_global_base_addr_i       (56'h4000_0000),
        .smc_region_size_i            (56'h0100_0000),
`else
        .smc_global_base_addr_i       (bh_smc_base),
        .smc_region_size_i            (bh_smc_size),
`endif
        .sep_global_base_addr_o       (sep_global_base_addr_probe_o),
        .sep_region_size_o            (sep_region_size_probe_o),

        // External debug bus
        .ext_debug_bus_o              (ext_debug_bus_o),

        // CPU lockstep control/status
        .lockstep_ctrl_i              (lockstep_ctrl_i),
        .lockstep_status_o            (lockstep_status_o)
    );
    // Scalar SPI pad bridge from the wrapper struct port.
    assign spi_sck_o  = sep_io_spi_req_w.sck;
    assign spi_cs_n_o = sep_io_spi_req_w.cs_n;
    assign spi_mosi_o = sep_io_spi_req_w.sd[0];
    assign spi_sd_o     = sep_io_spi_req_w.sd;
    assign spi_sd_oe_o  = sep_io_spi_req_w.sd_oe;
    assign spi_cs_oe_o  = sep_io_spi_req_w.cs_oe;
    assign spi_sck_oe_o = sep_io_spi_req_w.sck_oe;
    // Response lanes: in a run with +sep_spi_four_lane all four lanes follow
    // spi_sd_i; otherwise lane 1 is spi_miso_i and lanes 0, 2 and 3 read 0.
    // spi_sd_rsp_o is a monitor-only copy of the lanes the DUT receives.
    initial spi_four_lane_q = $test$plusargs("sep_spi_four_lane");
    assign spi_rsp_sd_w = spi_four_lane_q ? spi_sd_i : {2'b00, spi_miso_i, 1'b0};
    assign spi_sd_rsp_o = spi_rsp_sd_w;

    // ------------------------------------------------------------------
    // SEP->SMC external AXI responder (real-ROM boot only).
    // The Boot ROM accesses the SMC scratch registers (0x4003_9080+) and SMC
    // SRAM (0x4006_0000, manifest+BL1) over sep_ext_to_smc_axi. The shared AXI
    // slave agent answers on u_smc_axi_if; the bridge places the wrapper's
    // struct port on it. The agent's memory gives those addresses real R/W, so
    // the ROM's scratch round-trip passes and its non-SPI manifest fetch
    // works. Preload (scratch, status, straps, the +sep_smc_mem_hex image) and
    // fault programming go through the agent's slave sequence
    // (cocotb/env/sep_smc_mem.py).
    // ------------------------------------------------------------------
`ifdef SEP_SMC_MEM_MODEL
    ocah_axi_if u_smc_axi_if (
        .aclk    (clk_i),
        .aresetn (rst_n_int)
    );

    ocah_axi_struct_bridge #(
        .axi_req_t  (sep_pkg::sep_system_peripherals_internal_axi_req_t),
        .axi_resp_t (sep_pkg::sep_system_peripherals_internal_axi_resp_t)
    ) u_smc_bridge (
        .axi_req_i  (ext_to_smc_req_w),
        .axi_resp_o (ext_to_smc_resp_w),
        .axi_if     (u_smc_axi_if)
    );

    // ------------------------------------------------------------------
    // SMC address decode check.
    //
    // The SMC responder is a flat memory: it answers at whatever address the
    // ROM presents, so a wrong SEP<->SMC offset is invisible to the boot flow
    // -- the testbench seeds the wrong address too and every test stays
    // green. This checker supplies the one property a flat memory lacks: an
    // access outside a register window that exists is an ERROR. Block bases
    // and sizes come from the generated SMC address map (smc_top_addrmap_pkg,
    // hw/sys/smc/regs/gen/sv/smc_addrmap_pkg.sv). The package gives SMC-local
    // addresses (0xC000_XXXX); SEP sees them at 0x4000_XXXX, the identity
    // mapping this tb configures via smc_global_base_addr_i. When the ROM needs
    // a new block, add its generated base/size here rather than widening an
    // existing window.
    localparam logic [63:0] SmcLocalBase = 64'hC000_0000;
    localparam logic [63:0] SmcSepViewBase = 64'h4000_0000;
    localparam logic [55:0] SmcStrapsLoAddr = 56'(
        smc_top_addrmap_pkg::SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_BASE_ADDR - SmcLocalBase +
        SmcSepViewBase);
    localparam logic [55:0] SmcStrapsHiAddr = SmcStrapsLoAddr + 4;
    localparam int unsigned SmcNumWindows = 7;
    // {base, size} pairs, SEP-side addresses.
    localparam logic [55:0] SmcWinBase [SmcNumWindows] = '{
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_RESET_UNIT_BASE_ADDR - SmcLocalBase + SmcSepViewBase),
        // SMC_MISC_WRAP_CHIP_CONFIG: CHIPLET_TYPE, LC_STATE
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_MISC_WRAP_CHIP_CONFIG_BASE_ADDR - SmcLocalBase +
            SmcSepViewBase),
        // SMC_EFUSE_MAP: chiplet/package ID
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_BASE_ADDR - SmcLocalBase + SmcSepViewBase),
        // DFX_CTRL: STATUS_SMU
        56'(smc_top_addrmap_pkg::SMC_TOP_DFX_CTRL_BASE_ADDR - SmcLocalBase + SmcSepViewBase),
        // SMC_CPU_CTRL: scratch[0..15] at +0x80
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_CPU_CTRL_BASE_ADDR - SmcLocalBase + SmcSepViewBase),
        // SPM_MEMORY: manifest + BL1
        56'(smc_top_addrmap_pkg::SMC_TOP_SPM_MEMORY_BASE_ADDR - SmcLocalBase + SmcSepViewBase),
        SmcStrapsLoAddr  // SMC_EXTERNAL straps (STRAPS_LO/HI)
    };
    localparam logic [55:0] SmcWinSize [SmcNumWindows] = '{
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_RESET_UNIT_SIZE),
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_MISC_WRAP_CHIP_CONFIG_SIZE),
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_EFUSE_WRAP_SMC_EFUSE_MAP_SIZE),
        56'(smc_top_addrmap_pkg::SMC_TOP_DFX_CTRL_SIZE),
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_CPU_CTRL_SIZE),
        56'(smc_top_addrmap_pkg::SMC_TOP_SPM_MEMORY_SIZE),
        56'(smc_top_addrmap_pkg::SMC_TOP_SMC_EXTERNAL_MANDATORY_STRAPS_SIZE)
    };

    // Counted as well as reported: a cocotb test can require this to be 0, so the
    // check cannot be silently lost if $error severity is ever downgraded.
    int unsigned smc_addr_violations;
    assign smc_addr_violations_o = smc_addr_violations;

    function automatic bit smc_addr_mapped(input logic [55:0] a);
        smc_addr_mapped = 1'b0;
        for (int unsigned w = 0; w < SmcNumWindows; w++) begin
            if (a >= SmcWinBase[w] && a < (SmcWinBase[w] + SmcWinSize[w])) begin
                smc_addr_mapped = 1'b1;
            end
        end
    endfunction

    logic smc_aw_violation;
    logic smc_ar_violation;
    assign smc_aw_violation =
        ext_to_smc_req_w.aw_valid && ext_to_smc_resp_w.aw_ready &&
        !smc_addr_mapped(ext_to_smc_req_w.aw.addr);
    assign smc_ar_violation =
        ext_to_smc_req_w.ar_valid && ext_to_smc_resp_w.ar_ready &&
        !smc_addr_mapped(ext_to_smc_req_w.ar.addr);

    always @(posedge clk_i) begin
        if (!rst_ni) begin
            smc_addr_violations <= 0;
        end else begin
            smc_addr_violations <=
                smc_addr_violations + smc_aw_violation + smc_ar_violation;
            if (smc_aw_violation) begin
                $error("[tb] SMC ADDRESS DECODE: write to 0x%0h is outside every SMC register window tb_top maps from smc_top_addrmap_pkg -- the ROM is using an offset this design does not implement",
                       ext_to_smc_req_w.aw.addr);
            end
            if (smc_ar_violation) begin
                $error("[tb] SMC ADDRESS DECODE: read from 0x%0h is outside every SMC register window tb_top maps from smc_top_addrmap_pkg -- the ROM is using an offset this design does not implement",
                       ext_to_smc_req_w.ar.addr);
            end
        end
    end

`else
    // BH-SMC responder. Idle while the hook is off, so the port reads as the
    // tied-off SMC of the default bench. The SMC decode check above belongs to
    // the real-ROM boot target and is not compiled here, so the BH-SMC
    // aperture needs no window of its own.
    sep_smc_route_mem #(
        .axi_req_t  (sep_pkg::sep_system_peripherals_internal_axi_req_t),
        .axi_resp_t (sep_pkg::sep_system_peripherals_internal_axi_resp_t)
    ) u_smc_route_mem (
        .clk_i      (clk_i),
        .rst_ni     (rst_n_int),
        .en_i       (bh_smc_en),
        .bresp_i    (2'(tb_pin_ones(64'(bh_smc_bresp_i)))),
        .rresp_i    (2'(tb_pin_ones(64'(bh_smc_rresp_i)))),
        .rsp_user_i (12'(tb_pin_ones(64'(bh_smc_rsp_user_i)))),
        .req_i      (ext_to_smc_req_w),
        .resp_o     (ext_to_smc_resp_w)
    );
    // No SMC model, so no SEP->SMC traffic to decode. 0 rather than X: a test
    // asserting "no address violations" must not pass on an undriven port, and
    // must not fail on a build that never had an SMC to address.
    assign smc_addr_violations_o = '0;
`endif

    // ------------------------------------------------------------------
    // tb_backdoor_mem: default-fill + image load for the real memory macros.
    //
    // The wrapper's macros have no runtime init (MemInitFile("")) and power up X
    // on VCS / 0 on Verilator -- both wrong for KM (parity) and OTBN (SECDED),
    // whose valid power-up word is non-zero. Fill patterns include ECC/parity.
    // Array paths are hw/top/sep_ip_integration.sv and sep_tcm_wrapper
    // (TCM per-depth generate arms: gen_ram).
    // Backdoor writes into these DUT arrays need them public under Verilator
    // (sep_public_scope.vlt: prim_ram_1p.mem, prim_rom.mem, ram_16384x39.ram_core).
    // ------------------------------------------------------------------
    // RISC-V SECDED (Hsiao) ECC over a 32-bit word (EL2 TCM encoding).
    function automatic logic [6:0] bd_riscv_ecc32(input logic [31:0] data);
        logic [6:0] synd;
        synd[0] = ^(data & 32'h56aa_ad5b);
        synd[1] = ^(data & 32'h9b33_366d);
        synd[2] = ^(data & 32'he3c3_c78e);
        synd[3] = ^(data & 32'h03fc_07f0);
        synd[4] = ^(data & 32'h03ff_f800);
        synd[5] = ^(data & 32'hfc00_0000);
        synd[6] = ^{data, synd[5:0]};
        return synd;
    endfunction
    // KM per-word odd parity nibble (one bit per byte, inverted XOR reduction).
    function automatic logic [3:0] bd_km_word_parity(input logic [31:0] w);
        for (int unsigned i = 0; i < 4; i++) bd_km_word_parity[i] = ~^w[8*i +: 8];
    endfunction

    localparam logic [38:0] BdOtbnZero = prim_secded_pkg::SecdedInv3932ZeroWord;

`define BD_ICCM(b) `SEP_IPI.u_sep_tcm_wrapper.gen_iccm.gen_bank[b].gen_iccm_ram.u_ram.ram_core
`define BD_DCCM(b) `SEP_IPI.u_sep_tcm_wrapper.gen_dccm.gen_bank[b].gen_dccm_ram.u_ram.ram_core

    // Non-zero valid power-up patterns (both tools: Verilator 0-init and VCS X are
    // both invalid here -> spurious KM SRAM_PARITY / OTBN SECDED faults otherwise).
    initial begin : backdoor_default_fill_nonzero
        for (int i = 0; i < 4096; i++)
            `SEP_IPI.u_km_rom.mem[i] = {bd_km_word_parity(32'h0000_0013), 32'h0000_0013};
        for (int i = 0; i < 8192; i++)
            `SEP_IPI.u_km_sram.gen_ram_inst[0].u_mem.mem[i] = {4'hF, 32'h0};
        for (int i = 0; i < 4096; i++)
            `SEP_IPI.u_otbn_imem_sram.mem[i] = BdOtbnZero;
        for (int i = 0; i < 1024; i++)
            `SEP_IPI.u_otbn_dmem_sram.mem[i] = {8{BdOtbnZero}};
    end

`ifndef VERILATOR
    // Zero-default macros power up X on VCS; zero them. Verilator 0-inits these, so
    // the sweep is compiled only for VCS (a constant-bound Verilator `initial`
    // sweep over ~100k rows unrolls into an uncompilable C++ function).
    initial begin : backdoor_default_fill_zero
        for (int i = 0; i < 32768; i++)
            `SEP_IPI.u_sep_sram.gen_ram_inst[0].u_mem.mem[i] = '0;
        for (int r = 0; r < 16384; r++) begin
            `BD_ICCM(0)[r] = 39'h0; `BD_ICCM(1)[r] = 39'h0;
            `BD_ICCM(2)[r] = 39'h0; `BD_ICCM(3)[r] = 39'h0;
            `BD_DCCM(0)[r] = 39'h0; `BD_DCCM(1)[r] = 39'h0;
        end
    end
`endif

    // Every file-path plusarg this bench and its models consume; a present one
    // whose file cannot be opened ends the run at time 0.
    `include "ocah_path_plusargs.svh"
    initial begin : path_plusarg_guard
        static string names[] = '{
            "sep_sram_hex", "km_rom_hex", "sep_efuse_hex",
            "sep_efuse_shadow_hex", "sep_shadow_reg_preload", "sep_smc_mem_hex"
        };
        ocah_require_file_plusargs(names);
    end

    // The boot ROM takes its contents only from its init file, so a run that names the
    // retired image plusarg, or whose init file is absent, ends at time 0.
    initial begin : boot_rom_init_guard
        int fd;
        if ($test$plusargs("sep_boot_rom_hex"))
            $fatal(1, "[tb_backdoor_mem] +sep_boot_rom_hex is retired: select the boot ROM image with +sep_boot_rom_image, which cocotb/dv_sim_prestage.py stages");
        if (BootRomInitFile != "") begin
            fd = $fopen(BootRomInitFile, "r");
            if (fd == 0)
                $fatal(1, "[tb_backdoor_mem] boot ROM init file %0s is absent from the sim directory: run the test through tools/dv/run_dv.py, whose pre-sim hook stages it", BootRomInitFile);
            $fclose(fd);
        end
    end

    // Image loads into the KM ROM macro at t=0. Honor the plusarg first, else the
    // CWD default filename. A missing default file leaves the default fill intact.
    // A named `+km_rom_hex` file must exist: $readmemh of an absent path leaves
    // the KM ROM empty and the firmware never posts ready.
    task automatic sram_add_ecc();
        for (int i = 0; i < $size(`SEP_IPI.u_sep_sram.gen_ram_inst[0].u_mem.mem); i++) begin
            `SEP_IPI.u_sep_sram.gen_ram_inst[0].u_mem.mem[i] = prim_secded_pkg::prim_secded_72_64_enc(
                `SEP_IPI.u_sep_sram.gen_ram_inst[0].u_mem.mem[i][63:0]);
        end
    endtask

    initial begin : backdoor_image_loads
        string img;
        int    fd;
        #0;  // let the default-fill initials settle first
        if ($value$plusargs("km_rom_hex=%s", img)) begin
            fd = $fopen(img, "r");
            if (fd == 0) begin
                $fatal(1, "[tb_backdoor_mem] +km_rom_hex=%s is not readable", img);
            end
            $fclose(fd);
            $readmemh(img, `SEP_IPI.u_km_rom.mem);
            $display("[tb_backdoor_mem] KM ROM image loaded (%0s)", img);
        end else begin
            fd = $fopen("km_rom.parhex", "r");
            if (fd != 0) begin
                $fclose(fd);
                $readmemh("km_rom.parhex", `SEP_IPI.u_km_rom.mem);
            end
        end
    end

    // The SRAM memory interface zeroes every word after each SEP reset, so the image
    // loads after that zeroing ends, and again after every later SEP reset. The load
    // waits for the falling clk_i edge after init done: the last zeroing write
    // commits on the rising edge that raises it, and an access that waited for the
    // zeroing reaches the macro on the next rising edge.
    initial begin : backdoor_sram_image_load
        string sram_img;
        int    sram_img_fd;
        if (!$value$plusargs("sep_sram_hex=%s", sram_img)) begin
            sram_img = "sep_sram.hex";
            sram_img_fd = $fopen(sram_img, "r");
            if (sram_img_fd == 0) sram_img = "";
            else $fclose(sram_img_fd);
        end
        if (sram_img != "") begin
            forever begin
                @(posedge `SEP_CORE.u_sram_memory_interface.init_done_o);
                @(negedge clk_i);
                // SRAM images hold 64-bit data words; sram_add_ecc() adds each word's check bits.
                $readmemh(sram_img, `SEP_IPI.u_sep_sram.gen_ram_inst[0].u_mem.mem);
                sram_add_ecc();
                $display("[tb_backdoor_mem] SEP SRAM image loaded after SRAM init (%0s)", sram_img);
            end
        end
    end

    // TCM bit-flip (error inject, docs/SEP_TB_ARCH.adoc): XOR `mask` into the
    // stored 39-bit word (bits 31:0 data, 38:32 ECC) that holds byte address
    // `addr`, with the bank and row map of the image load below (ICCM at
    // 0xC000_0000, bank off[3:2], row off[17:4]; DCCM at 0xC004_0000, bank
    // off[2], row off[16:3]). An address outside both ends the run.
    localparam logic [31:0] BdIccmBase = 32'hC000_0000;
    localparam logic [31:0] BdDccmBase = 32'hC004_0000;
    task automatic bd_tcm_flip(input logic [31:0] addr, input logic [38:0] mask);
        logic [31:0] off;
        if (addr >= BdIccmBase && addr < BdIccmBase + 32'h0004_0000) begin
            off = addr - BdIccmBase;
            case (off[3:2])
                2'd0: `BD_ICCM(0)[off[17:4]] = `BD_ICCM(0)[off[17:4]] ^ mask;
                2'd1: `BD_ICCM(1)[off[17:4]] = `BD_ICCM(1)[off[17:4]] ^ mask;
                2'd2: `BD_ICCM(2)[off[17:4]] = `BD_ICCM(2)[off[17:4]] ^ mask;
                2'd3: `BD_ICCM(3)[off[17:4]] = `BD_ICCM(3)[off[17:4]] ^ mask;
            endcase
        end else if (addr >= BdDccmBase && addr < BdDccmBase + 32'h0002_0000) begin
            off = addr - BdDccmBase;
            if (off[2]) `BD_DCCM(1)[off[16:3]] = `BD_DCCM(1)[off[16:3]] ^ mask;
            else        `BD_DCCM(0)[off[16:3]] = `BD_DCCM(0)[off[16:3]] ^ mask;
        end else begin
            $fatal(1, "[tb] TCM bit-flip address 0x%08x is outside ICCM and DCCM", addr);
        end
        $display("[tb] TCM bit-flip addr=0x%08x mask=0x%010x", addr, mask);
    endtask

    // Runtime TCM bit-flip on a rising edge of tcm_flip_i.
    always @(posedge tcm_flip_i) begin : tcm_flip_hook
        bd_tcm_flip(tcm_flip_addr_i, tcm_flip_mask_i);
    end

    // Runtime boot ROM bit-flip on a rising edge of rom_flip_i: XOR
    // rom_flip_mask_i into the stored 72-bit word (data and parity) rom_flip_index_i.
    always @(posedge rom_flip_i) begin : rom_flip_hook
        `SEP_IPI.u_sep_boot_rom.mem[rom_flip_index_i] =
            `SEP_IPI.u_sep_boot_rom.mem[rom_flip_index_i] ^ rom_flip_mask_i;
        $display("[tb] ROM bit-flip word=%0d mask=0x%018x", rom_flip_index_i, rom_flip_mask_i);
    end

    // TCM (ICCM/DCCM) firmware backdoor-load on tcm_load_i, de-interleaved into the
    // EL2 bank/row layout with per-word Hsiao ECC (ICCM bank=off[3:2] row=off[17:4],
    // DCCM bank=off[2] row=off[16:3]); byte buffers pre-zeroed so every row is
    // written (imaged or ECC-valid 0). Constant bank indices keep the XMR legal.
    logic [7:0] bd_itcm_buf [262144];
    logic [7:0] bd_dtcm_buf [131072];
    string        iccm_poke_arg;
    logic [31:0]  iccm_poke_addr, iccm_poke_data;
    logic [38:0]  iccm_poke_word;
    int           iccm_poke_off;
    string        tcm_flip_list;
    int           tcm_flip_fd;
    logic [31:0]  tcm_flip_list_addr;
    logic [38:0]  tcm_flip_list_mask;
    always @(posedge tcm_load_i) begin : backdoor_tcm_load
        int off;
        logic [31:0] w;
        logic [38:0] fw;
        for (int i = 0; i < 262144; i++) bd_itcm_buf[i] = 8'h00;
        $readmemh("sep_itcm.hex", bd_itcm_buf);
        for (off = 0; off + 3 < 262144; off += 4) begin
            w  = {bd_itcm_buf[off+3], bd_itcm_buf[off+2], bd_itcm_buf[off+1], bd_itcm_buf[off]};
            fw = (w == 32'h0) ? '0 : {bd_riscv_ecc32(w), w};
            case (off[3:2])
                2'd0: `BD_ICCM(0)[off[17:4]] = fw;
                2'd1: `BD_ICCM(1)[off[17:4]] = fw;
                2'd2: `BD_ICCM(2)[off[17:4]] = fw;
                2'd3: `BD_ICCM(3)[off[17:4]] = fw;
            endcase
        end
        for (int i = 0; i < 131072; i++) bd_dtcm_buf[i] = 8'h00;
        $readmemh("sep_dtcm.hex", bd_dtcm_buf);
        for (off = 0; off + 3 < 131072; off += 4) begin
            w  = {bd_dtcm_buf[off+3], bd_dtcm_buf[off+2], bd_dtcm_buf[off+1], bd_dtcm_buf[off]};
            fw = (w == 32'h0) ? '0 : {bd_riscv_ecc32(w), w};
            if (off[2]) `BD_DCCM(1)[off[16:3]] = fw;
            else        `BD_DCCM(0)[off[16:3]] = fw;
        end
        $display("[tb_backdoor_mem] TCM image loaded (sep_itcm.hex / sep_dtcm.hex)");

        // ICCM single-word poke: +sep_iccm_word=<hexaddr>:<hexdata>
        // The poke follows the bulk load in this block because that load rewrites
        // the entire ICCM. The warm-handler test places an instruction at the
        // seeded address and observes the PC there. The poke uses the TCM's Hsiao
        // SECDED encoding and bank interleave so the core fetches a valid word.
        if ($value$plusargs("sep_iccm_word=%s", iccm_poke_arg)) begin
            if ($sscanf(iccm_poke_arg, "%h:%h", iccm_poke_addr, iccm_poke_data) != 2) begin
                $fatal(1, "[tb] +sep_iccm_word must be <hexaddr>:<hexdata>, got '%s'",
                       iccm_poke_arg);
            end
            iccm_poke_off = int'(iccm_poke_addr - 32'hC000_0000);
            if (iccm_poke_off < 0 || iccm_poke_off + 3 >= 262144) begin
                $fatal(1, "[tb] +sep_iccm_word address 0x%08x is outside ICCM [0xC0000000,0xC0040000)",
                       iccm_poke_addr);
            end
            iccm_poke_word = {bd_riscv_ecc32(iccm_poke_data), iccm_poke_data};
            case (iccm_poke_off[3:2])
                2'd0: `BD_ICCM(0)[iccm_poke_off[17:4]] = iccm_poke_word;
                2'd1: `BD_ICCM(1)[iccm_poke_off[17:4]] = iccm_poke_word;
                2'd2: `BD_ICCM(2)[iccm_poke_off[17:4]] = iccm_poke_word;
                2'd3: `BD_ICCM(3)[iccm_poke_off[17:4]] = iccm_poke_word;
            endcase
            $display("[tb] ICCM[0x%08x] = 0x%08x with ECC, AFTER the bulk load (+sep_iccm_word)",
                     iccm_poke_addr, iccm_poke_data);
        end

        // Time-0 TCM flip list: +sep_tcm_flip_list=<file>, one flip per line as
        // "<hex byte address> <hex 39-bit mask>". Applied after the load and the
        // poke above, so the flips land on the loaded words. The leaf writes the
        // file before it raises tcm_load_i, so the file is checked here and not
        // at time 0.
        if ($value$plusargs("sep_tcm_flip_list=%s", tcm_flip_list)) begin
            tcm_flip_fd = $fopen(tcm_flip_list, "r");
            if (tcm_flip_fd == 0) begin
                $fatal(1, "[tb] +sep_tcm_flip_list=%s is not readable", tcm_flip_list);
            end
            while ($fscanf(tcm_flip_fd, "%h %h\n", tcm_flip_list_addr,
                           tcm_flip_list_mask) == 2) begin
                bd_tcm_flip(tcm_flip_list_addr, tcm_flip_list_mask);
            end
            $fclose(tcm_flip_fd);
        end
    end
`undef BD_ICCM
`undef BD_DCCM

    // ------------------------------------------------------------------
    // CPU-LSU AXI splice.
    //
    // Inject: assemble the LSU req struct from the flat cocotb master inputs into
    // `lsu_req_drive` (always_comb). The sep_cpu stub reads this by upward
    // reference and drives its lsu_axi_req from it (single driver, plain assign,
    // no force -- see shims/cpu/sep_cpu_stub.sv). Whole-signal only; no per-field
    // drive. The no_cpu build replaces the core with a stub, so the bus is
    // single-driven and driven rather than forced.
    // ------------------------------------------------------------------
    sep_32_64_3_12_axi_req_t lsu_req_drive;

    always_comb begin
        lsu_req_drive            = '{default: '0};  // zeros atop and any unused fields
        lsu_req_drive.aw.id      = s_axi_awid;
        lsu_req_drive.aw.addr    = s_axi_awaddr;
        lsu_req_drive.aw.len     = s_axi_awlen;
        lsu_req_drive.aw.size    = s_axi_awsize;
        lsu_req_drive.aw.burst   = s_axi_awburst;
        lsu_req_drive.aw.lock    = s_axi_awlock;
        lsu_req_drive.aw.cache   = s_axi_awcache;
        lsu_req_drive.aw.prot    = s_axi_awprot;
        lsu_req_drive.aw.qos     = s_axi_awqos;
        lsu_req_drive.aw.region  = s_axi_awregion;
        lsu_req_drive.aw.user    = s_axi_awuser;
        // X-harden the handshakes: the drive is active from time 0, before cocotb
        // drives s_axi_*. Assert valid/ready only on a clean 1 so a 4-state sim
        // sees an idle (not X) LSU bus during bring-up instead of an unknown txn.
        lsu_req_drive.aw_valid   = (s_axi_awvalid === 1'b1);
        lsu_req_drive.w.data     = s_axi_wdata;
        lsu_req_drive.w.strb     = s_axi_wstrb;
        lsu_req_drive.w.last     = s_axi_wlast;
        lsu_req_drive.w.user     = s_axi_wuser;
        lsu_req_drive.w_valid    = (s_axi_wvalid === 1'b1);
        lsu_req_drive.b_ready    = (s_axi_bready === 1'b1);
        lsu_req_drive.ar.id      = s_axi_arid;
        lsu_req_drive.ar.addr    = s_axi_araddr;
        lsu_req_drive.ar.len     = s_axi_arlen;
        lsu_req_drive.ar.size    = s_axi_arsize;
        lsu_req_drive.ar.burst   = s_axi_arburst;
        lsu_req_drive.ar.lock    = s_axi_arlock;
        lsu_req_drive.ar.cache   = s_axi_arcache;
        lsu_req_drive.ar.prot    = s_axi_arprot;
        lsu_req_drive.ar.qos     = s_axi_arqos;
        lsu_req_drive.ar.region  = s_axi_arregion;
        lsu_req_drive.ar.user    = s_axi_aruser;
        lsu_req_drive.ar_valid   = (s_axi_arvalid === 1'b1);
        lsu_req_drive.r_ready    = (s_axi_rready === 1'b1);
    end

    // LSU stimulus injection:
    //  * Stub build: the stub is the sole driver of the LSU master and drives
    //    lsu_axi_req from `lsu_req_drive` (upward reference; no force).
    //  * CPU firmware-boot (+cpu_boot): the real VeeR owns LSU/IFU/DBG.
    //  * no_cpu on the full-CPU VCS build: VeeR is held off
    //    (mpc_reset_run_req=0), so the VIP owns the post-remap LSU request.
    //    Same node the stub drives, so VIP addresses do not pass through
    //    u_lsu_local_alias_remap. The raw response is held idle so the halted
    //    core sees no beats it did not issue. Verilator cannot force the whole
    //    request struct; that path stays on the stub.
`ifndef SEP_CPU_STUB
    `ifdef VERILATOR
    initial if (!$test$plusargs("cpu_boot"))
        $fatal(1, "no_cpu test on the full-CPU Verilator build: select target=lsu_stub_all_live or pass +cpu_boot");
    `else
    initial if (!$test$plusargs("cpu_boot")) begin
        force `SEP_CORE.u_sep_cpu.lsu_axi_req      = lsu_req_drive;
        force `SEP_CORE.u_sep_cpu.lsu_axi_resp_raw = '0;
        $display("[tb] no_cpu on full-CPU build: LSU VIP force-splice active");
    end
    `endif
`endif

    // ------------------------------------------------------------------
    // SMN-inbound external AXI master (prefix m_axi).
    //
    // The inbound req struct is assembled combinationally from the flat cocotb
    // master inputs. The DUT's smn_inbound_axi_req_i port uses this live struct
    // only when SEP_SMN_INBOUND_AXI_LIVE is defined; otherwise it ties to
    // compile-time constant idle and the external-master cone can fold.
    // X-harden the handshakes (clean-1 only) so a 4-state sim sees idle, not X,
    // before cocotb drives m_axi_*.
    // ------------------------------------------------------------------
    always_comb begin
        smn_inbound_req_drive           = '{default: '0};  // zeros atop/unused
        smn_inbound_req_drive.aw.id     = m_axi_awid;
        smn_inbound_req_drive.aw.addr   = m_axi_awaddr;
        smn_inbound_req_drive.aw.len    = m_axi_awlen;
        smn_inbound_req_drive.aw.size   = m_axi_awsize;
        smn_inbound_req_drive.aw.burst  = m_axi_awburst;
        smn_inbound_req_drive.aw.lock   = m_axi_awlock;
        smn_inbound_req_drive.aw.cache  = m_axi_awcache;
        smn_inbound_req_drive.aw.prot   = m_axi_awprot;
        smn_inbound_req_drive.aw.qos    = m_axi_awqos;
        smn_inbound_req_drive.aw.region = m_axi_awregion;
        smn_inbound_req_drive.aw.user   = m_axi_awuser;
        smn_inbound_req_drive.aw_valid  = (m_axi_awvalid === 1'b1);
        smn_inbound_req_drive.w.data    = m_axi_wdata;
        smn_inbound_req_drive.w.strb    = m_axi_wstrb;
        smn_inbound_req_drive.w.last    = m_axi_wlast;
        smn_inbound_req_drive.w.user    = m_axi_wuser;
        smn_inbound_req_drive.w_valid   = (m_axi_wvalid === 1'b1);
        smn_inbound_req_drive.b_ready   = (m_axi_bready === 1'b1);
        smn_inbound_req_drive.ar.id     = m_axi_arid;
        smn_inbound_req_drive.ar.addr   = m_axi_araddr;
        smn_inbound_req_drive.ar.len    = m_axi_arlen;
        smn_inbound_req_drive.ar.size   = m_axi_arsize;
        smn_inbound_req_drive.ar.burst  = m_axi_arburst;
        smn_inbound_req_drive.ar.lock   = m_axi_arlock;
        smn_inbound_req_drive.ar.cache  = m_axi_arcache;
        smn_inbound_req_drive.ar.prot   = m_axi_arprot;
        smn_inbound_req_drive.ar.qos    = m_axi_arqos;
        smn_inbound_req_drive.ar.region = m_axi_arregion;
        smn_inbound_req_drive.ar.user   = m_axi_aruser;
        smn_inbound_req_drive.ar_valid  = (m_axi_arvalid === 1'b1);
        smn_inbound_req_drive.r_ready   = (m_axi_rready === 1'b1);
    end

    assign m_axi_awready = smn_inbound_resp_w.aw_ready;
    assign m_axi_wready  = smn_inbound_resp_w.w_ready;
    assign m_axi_bid     = smn_inbound_resp_w.b.id;
    assign m_axi_bresp   = smn_inbound_resp_w.b.resp;
    assign m_axi_buser   = smn_inbound_resp_w.b.user;
    assign m_axi_bvalid  = smn_inbound_resp_w.b_valid;
    assign m_axi_arready = smn_inbound_resp_w.ar_ready;
    assign m_axi_rid     = smn_inbound_resp_w.r.id;
    assign m_axi_rdata   = smn_inbound_resp_w.r.data;
    assign m_axi_rresp   = smn_inbound_resp_w.r.resp;
    assign m_axi_rlast   = smn_inbound_resp_w.r.last;
    assign m_axi_ruser   = smn_inbound_resp_w.r.user;
    assign m_axi_rvalid  = smn_inbound_resp_w.r_valid;

    // ------------------------------------------------------------------
    // SEP-OTP JTAG AXI-Lite master (prefix j_axi). Same scheme as the m_axi master
    // above: the DUT's axil_sep_otp_jtag_req_i port uses this live struct only
    // when SEP_JTAG_AXIL_LIVE is defined; otherwise it ties to compile-time idle.
    // Assemble the efuse_axil req struct from the flat cocotb inputs; plain
    // DUT-port connection.
    // X-harden the handshakes (clean-1 only) so the port idles, not X, before drive.
    // ------------------------------------------------------------------
    always_comb begin
        j_axil_req_drive          = '{default: '0};
        j_axil_req_drive.aw.addr  = j_axi_awaddr;
        j_axil_req_drive.aw.prot  = j_axi_awprot;
        j_axil_req_drive.aw_valid = (j_axi_awvalid === 1'b1);
        j_axil_req_drive.w.data   = j_axi_wdata;
        j_axil_req_drive.w.strb   = j_axi_wstrb;
        j_axil_req_drive.w_valid  = (j_axi_wvalid === 1'b1);
        j_axil_req_drive.b_ready  = (j_axi_bready === 1'b1);
        j_axil_req_drive.ar.addr  = j_axi_araddr;
        j_axil_req_drive.ar.prot  = j_axi_arprot;
        j_axil_req_drive.ar_valid = (j_axi_arvalid === 1'b1);
        j_axil_req_drive.r_ready  = (j_axi_rready === 1'b1);
    end

    assign j_axi_awready = j_axil_resp_w.aw_ready;
    assign j_axi_wready  = j_axil_resp_w.w_ready;
    assign j_axi_bresp   = j_axil_resp_w.b.resp;
    assign j_axi_bvalid  = j_axil_resp_w.b_valid;
    assign j_axi_arready = j_axil_resp_w.ar_ready;
    assign j_axi_rdata   = j_axil_resp_w.r.data;
    assign j_axi_rresp   = j_axil_resp_w.r.resp;
    assign j_axi_rvalid  = j_axil_resp_w.r_valid;

    // ------------------------------------------------------------------
    // CPU firmware-boot responders + observables.
    // ------------------------------------------------------------------
    // PC advance: surface the EL2 retired-instruction trace. cpu_run_ack_o is not
    // a port on bare `sep` (and ext_debug_bus_o is only [383:0]), so tap it by XMR
    // from the CPU wrapper -- the same hierarchical-read style as the LSU
    // response read below.
    assign cpu_trace_valid_o = cpu_trace_w.trace_rv_i_valid_ip;
    assign cpu_trace_addr_o  = cpu_trace_w.trace_rv_i_address_ip;
    // Full retirement record for the cocotb CPU-trace monitor: the instruction
    // encoding drives call/return decode (shadow call stack); ecause/interrupt/
    // tval qualify the exception flag below into a diagnosable trap record.
    assign cpu_trace_insn_o      = cpu_trace_w.trace_rv_i_insn_ip;
    assign cpu_trace_ecause_o    = cpu_trace_w.trace_rv_i_ecause_ip;
    assign cpu_trace_interrupt_o = cpu_trace_w.trace_rv_i_interrupt_ip;
    assign cpu_trace_tval_o      = cpu_trace_w.trace_rv_i_tval_ip;
    assign o_cpu_run_ack_o   = `SEP_CORE.u_sep_cpu.cpu_run_ack_o;

    // SEP resets (internal nets): the reset-independence and wdt-reset-path
    // tests read them. Same XMR-probe style as above.
    assign dbg_sep_reset_n_o = `SEP_CORE.sep_reset_n;
    assign sep_cpu_reset_n_o = `SEP_CORE.sep_cpu_reset_n;
    assign pr_sram_memif_rst_n_o = `SEP_CORE.u_sram_memory_interface.rst_ni;
    assign pr_rom_memif_rst_n_o  = `SEP_CORE.u_boot_rom_memory_interface.rst_ni;
    assign pr_sram_init_done_o   = `SEP_CORE.u_sram_memory_interface.init_done_o;

    // IP-interrupt aggregate vector feeding the PIC (sep.sv sep_internal_interrupts):
    // observation-only mirror for the IP->aggregator test. CSRNG INTR sources
    // map to bits [26:23], EDN to [28:27] (the sep_internal_interrupts
    // assignment in sep.sv).
    assign sep_internal_interrupts_probe_o = `SEP_CORE.sep_internal_interrupts;

    // CPU/DMA SRAM contention. BUSY is a job-level status and does not prove
    // that both masters requested the SRAM together; no CSR mirrors per-cycle
    // crossbar arbitration. Count cycles where both local-crossbar inputs
    // present the same SRAM address channel.
    // This monitor observes requests only and drives no DUT signal.
    logic cpu_lsu_sram_aw_pending;
    logic cpu_lsu_sram_ar_pending;
    logic dma_sram_aw_pending;
    logic dma_sram_ar_pending;
    logic dma_cpu_sram_overlap;
    assign cpu_lsu_sram_aw_pending =
        `SEP_CORE.lsu_xbar_axi_req.aw_valid &&
        (`SEP_CORE.lsu_xbar_axi_req.aw.addr >=
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR)) &&
        (`SEP_CORE.lsu_xbar_axi_req.aw.addr <
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR +
                sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_SIZE));
    assign cpu_lsu_sram_ar_pending =
        `SEP_CORE.lsu_xbar_axi_req.ar_valid &&
        (`SEP_CORE.lsu_xbar_axi_req.ar.addr >=
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR)) &&
        (`SEP_CORE.lsu_xbar_axi_req.ar.addr <
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR +
                sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_SIZE));
    assign dma_sram_aw_pending =
        `SEP_CORE.dma_axi_req.aw_valid &&
        (`SEP_CORE.dma_axi_req.aw.addr >=
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR)) &&
        (`SEP_CORE.dma_axi_req.aw.addr <
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR +
                sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_SIZE));
    assign dma_sram_ar_pending =
        `SEP_CORE.dma_axi_req.ar_valid &&
        (`SEP_CORE.dma_axi_req.ar.addr >=
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR)) &&
        (`SEP_CORE.dma_axi_req.ar.addr <
            32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR +
                sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_SIZE));
    assign dma_cpu_sram_overlap =
        (cpu_lsu_sram_aw_pending && dma_sram_aw_pending) ||
        (cpu_lsu_sram_ar_pending && dma_sram_ar_pending);

    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            dma_cpu_sram_overlap_count_o <= '0;
        end else if (dma_cpu_sram_overlap && !(&dma_cpu_sram_overlap_count_o)) begin
            dma_cpu_sram_overlap_count_o <= dma_cpu_sram_overlap_count_o + 1'b1;
        end
    end

    // CPU/DMA DCCM write contention: count clocks where the LSU sees a DMA DCCM
    // write request and a store-buffer DCCM write request together. Observes
    // requests only and drives no DUT signal.
`ifndef SEP_CPU_STUB
    logic dma_cpu_dccm_overlap;
    assign dma_cpu_dccm_overlap =
        `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.lsu.dma_dccm_wen &&
        `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.lsu.stbuf_reqvld_any;
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            dma_cpu_dccm_overlap_count_o <= '0;
        end else if (dma_cpu_dccm_overlap && !(&dma_cpu_dccm_overlap_count_o)) begin
            dma_cpu_dccm_overlap_count_o <= dma_cpu_dccm_overlap_count_o + 1'b1;
        end
    end
`else
    assign dma_cpu_dccm_overlap_count_o = '0;
`endif

    // SPI-to-DMA transmit pacing probes (read-only XMR, no force).
    assign spi_tx_qd_probe_o =
        `SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.tx_qd;
    assign spi_lsio_trigger_probe_o = `SEP_CORE.lsio_trigger[0];
    assign dma_busy_probe_o =
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.reg2hw.status.busy.q;
    // SPI host fatal_fault alert sender output (read-only XMR, no force).
    assign spi_alert_tx_probe_o =
        `SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.alert_tx_o[0];
    // SPI host register read-mux data on each software read (read-only XMR, no force).
`define SPI_HOST_REG `SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.u_reg
    assign spi_host_reg_rd_probe_o = `SPI_HOST_REG.reg_re ?
        {`SPI_HOST_REG.reg_rdata, `SPI_HOST_REG.reg_addr, 1'b1} : '0;
`undef SPI_HOST_REG
    // SEP_TEST_CTRL read strobe (read-only XMR, no force).
    assign sep_test_ctrl_rd_probe_o =
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_cpu_ctrl_reg.decoded_reg_strb.SEP_TEST_CTRL;

    // Secure DMA master taps (read-only XMR, no force). dma_axi_req is the
    // request after u_dma_local_alias_remap; the layout is in the signal list.
    assign dma_axi_req_probe_o = {
        `SEP_CORE.dma_axi_resp.b.resp,
        `SEP_CORE.dma_axi_req.b_ready,
        `SEP_CORE.dma_axi_resp.b_valid,
        `SEP_CORE.dma_axi_req.w.last,
        `SEP_CORE.dma_axi_req.w.strb,
        `SEP_CORE.dma_axi_resp.w_ready,
        `SEP_CORE.dma_axi_req.w_valid,
        `SEP_CORE.dma_axi_req.aw.size,
        `SEP_CORE.dma_axi_req.aw.len,
        `SEP_CORE.dma_axi_req.aw.addr[31:0],
        `SEP_CORE.dma_axi_resp.aw_ready,
        `SEP_CORE.dma_axi_req.aw_valid,
        `SEP_CORE.dma_axi_req.ar.size,
        `SEP_CORE.dma_axi_req.ar.len,
        `SEP_CORE.dma_axi_req.ar.addr[31:0],
        `SEP_CORE.dma_axi_resp.ar_ready,
        `SEP_CORE.dma_axi_req.ar_valid
    };
    assign dma_axi_wdata_probe_o = `SEP_CORE.dma_axi_req.w.data;
    assign dma_resp_buser_o = `SEP_CORE.dma_axi_resp.b.user;
    assign dma_resp_ruser_o = `SEP_CORE.dma_axi_resp.r.user;
    assign dma_resp_r_hs_o  = {
        `SEP_CORE.dma_axi_resp.r.last,
        `SEP_CORE.dma_axi_req.r_ready,
        `SEP_CORE.dma_axi_resp.r_valid
    };
    assign dma_status_probe_o = {
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.status_chunk_done_qs,
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.status_sha2_digest_valid_qs,
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.status_error_qs,
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.status_aborted_qs,
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.status_done_qs,
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.status_busy_qs
    };

    // Zero-fill fault inject (dma_fill_fault_sel_i). The DMA host path's
    // TL-UL-to-AXI-Lite adapter holds each response's error in resp_error_q; it
    // is forced on only while the selected fill is busy, so the fill's write
    // responses carry d_error and every other transfer of the run is untouched.
    // A zero fill issues no reads. The condition is sampled on each falling
    // edge, and the flop is released only after a force.
    logic        dma_fill_fault_hit;
    logic        dma_fill_fault_forced;
    logic [31:0] dma_fill_dst;
    assign dma_fill_dst = `SEP_CORE.u_sep_dma_wrap.u_secure_dma.reg2hw.dst_addr_lo.q;
    assign dma_fill_fault_hit =
        `SEP_CORE.u_sep_dma_wrap.u_secure_dma.reg2hw.status.busy.q &&
        (`SEP_CORE.u_sep_dma_wrap.u_secure_dma.reg2hw.control.opcode.q == 4'h4) &&
        (((dma_fill_fault_sel_i == 2'd1) &&
          (dma_fill_dst >= 32'(sep_top_addrmap_pkg::SEP_TOP_SEP_ICCM_BASE_ADDR)) &&
          (dma_fill_dst < 32'(sep_top_addrmap_pkg::SEP_TOP_SEP_ICCM_BASE_ADDR +
                              sep_top_addrmap_pkg::SEP_TOP_SEP_ICCM_SIZE))) ||
         ((dma_fill_fault_sel_i == 2'd2) &&
          (dma_fill_dst == 32'(sep_top_addrmap_pkg::SEP_TOP_SEP_SRAM_BASE_ADDR))));

    always @(negedge clk_i) begin
        if (dma_fill_fault_hit === 1'b1) begin
            force `SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.resp_error_q = 1'b1;
            dma_fill_fault_forced = 1'b1;
        end else if (dma_fill_fault_forced === 1'b1) begin
            release `SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.resp_error_q;
            dma_fill_fault_forced = 1'b0;
        end
    end

    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            dma_fill_fault_count_o <= '0;
        end else if (dma_fill_fault_hit === 1'b1 && !(&dma_fill_fault_count_o)) begin
            dma_fill_fault_count_o <= dma_fill_fault_count_o + 1'b1;
        end
    end

    // Mailbox, IRQ and PIC observation taps (docs/SEP_TB_ARCH.adoc). Read-only
    // copies of DUT nets; no force.
    assign crypto_alert_pulse_probe_o = `SEP_CORE.u_sep_crypto.crypto_alert_pulse;
`ifndef SEP_CPU_STUB
`define SEP_PIC_CTRL `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.pic_ctrl_inst
    assign pic_rd_data_probe_o = {
        `SEP_PIC_CTRL.picm_rden_ff,
        `SEP_PIC_CTRL.picm_raddr_ff[14:0],
        `SEP_PIC_CTRL.picm_rd_data
    };
    assign pic_wr_probe_o = {`SEP_PIC_CTRL.picm_wren_ff, `SEP_PIC_CTRL.picm_waddr_ff[14:0]};
`undef SEP_PIC_CTRL
`else
    assign pic_rd_data_probe_o = '0;
    assign pic_wr_probe_o = '0;
`endif
    // Set term and clear pulse of each bridge-fault latch. The register bridges
    // (axi_lite_to_tlul) set on a TL-UL error response; the DMA master bridge
    // (tlul_to_axi_lite) sets on a non-OKAY AXI response or an integrity error.
`define SEP_BRIDGE_ERR_SET(b) (b.tl_i.d_valid & b.tl_i.d_error)
`define SEP_CRYPTO `SEP_CORE.u_sep_crypto
    assign sep_cpu_ctrl_err_pulse_probe_o = {
        `SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.err_clr_i,
        `SEP_CORE.u_sep_dma_wrap.u_axi_lite_to_tlul_reg.err_clr_i,
        `SEP_CORE.u_sep_wdt_wrap.u_wdt_axi_lite_to_tlul.err_clr_i,
        `SEP_DRBG.u_edn_axi_lite_to_tlul.err_clr_i,
        `SEP_DRBG.u_csrng_axi_lite_to_tlul.err_clr_i,
        `SEP_CRYPTO.u_sep_crypto_otbn_wrapper_s3c_scan.u_axi_lite_to_tlul.err_clr_i,
        `SEP_CRYPTO.u_kmac_wrapper_s3c_scan.u_kmac_axi_lite_to_tlul.err_clr_i,
        `SEP_CRYPTO.u_hmac_wrapper_s3c_scan.u_hmac_axi_lite_to_tlul.err_clr_i,
        `SEP_CRYPTO.u_aes_wrapper_s3c_scan.u_aes_axi_lite_to_tlul.err_clr_i,
        (`SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.axi_lite_rsp_i.b_valid &
         (`SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.axi_lite_rsp_i.b.resp != 2'b00)) |
        (`SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.axi_lite_rsp_i.r_valid &
         (`SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.axi_lite_rsp_i.r.resp != 2'b00)) |
        `SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma.intg_err,
        `SEP_BRIDGE_ERR_SET(`SEP_CORE.u_sep_dma_wrap.u_axi_lite_to_tlul_reg),
        `SEP_BRIDGE_ERR_SET(`SEP_CORE.u_sep_wdt_wrap.u_wdt_axi_lite_to_tlul),
        `SEP_BRIDGE_ERR_SET(`SEP_DRBG.u_edn_axi_lite_to_tlul),
        `SEP_BRIDGE_ERR_SET(`SEP_DRBG.u_csrng_axi_lite_to_tlul),
        `SEP_BRIDGE_ERR_SET(`SEP_CRYPTO.u_sep_crypto_otbn_wrapper_s3c_scan.u_axi_lite_to_tlul),
        `SEP_BRIDGE_ERR_SET(`SEP_CRYPTO.u_kmac_wrapper_s3c_scan.u_kmac_axi_lite_to_tlul),
        `SEP_BRIDGE_ERR_SET(`SEP_CRYPTO.u_hmac_wrapper_s3c_scan.u_hmac_axi_lite_to_tlul),
        `SEP_BRIDGE_ERR_SET(`SEP_CRYPTO.u_aes_wrapper_s3c_scan.u_aes_axi_lite_to_tlul)
    };
`undef SEP_CRYPTO
`undef SEP_BRIDGE_ERR_SET

    // Fabric-slot W channel, sampled at the AXI-Lite port of each of the 96
    // remap/filter slot register blocks in sep_system_csr (the block that
    // applies WSTRB). A beat counts as fill when a byte lane whose WSTRB bit is
    // 0 carries non-zero data. Slot order as in the signal list. Explicit
    // per-index assigns avoid a genvar-indexed XMR. Observation-only: reads
    // the regblock ports and drives no DUT signal. The same ports also give,
    // per slot, the clocks in which ARREADY or WREADY is low: the regblock
    // holds an accepted AR, or W, that it has not yet issued.
    localparam int unsigned FabricSlots = $bits(fabric_slot_w_fill_seen_o);
    logic [FabricSlots-1:0] fabric_slot_w_hs;
    logic [FabricSlots-1:0] fabric_slot_w_fill;
    logic [FabricSlots-1:0] fabric_slot_ar_stall;
    logic [FabricSlots-1:0] fabric_slot_w_stall;

    function automatic logic fabric_w_inactive_data(input logic [63:0] data,
                                                    input logic [7:0] strb);
        logic [63:0] inactive;
        for (int lane = 0; lane < 8; lane++) begin
            inactive[8*lane +: 8] = {8{~strb[lane]}};
        end
        return |(data & inactive);
    endfunction

`define FABRIC_SLOT_W(k, blk) \
    assign fabric_slot_w_hs[k] = \
        (`SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.blk.s_axil_wvalid === 1'b1) && \
        (`SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.blk.s_axil_wready === 1'b1); \
    assign fabric_slot_w_fill[k] = fabric_slot_w_hs[k] && fabric_w_inactive_data( \
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.blk.s_axil_wdata, \
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.blk.s_axil_wstrb); \
    assign fabric_slot_ar_stall[k] = \
        (`SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.blk.s_axil_arready === 1'b0); \
    assign fabric_slot_w_stall[k] = \
        (`SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.blk.s_axil_wready === 1'b0)
    `FABRIC_SLOT_W(0, gen_local_master_alias_remap_reg[0].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(1, gen_local_master_alias_remap_reg[1].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(2, gen_local_master_alias_remap_reg[2].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(3, gen_local_master_alias_remap_reg[3].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(4, gen_local_master_alias_remap_reg[4].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(5, gen_local_master_alias_remap_reg[5].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(6, gen_local_master_alias_remap_reg[6].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(7, gen_local_master_alias_remap_reg[7].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(8, gen_local_master_alias_remap_reg[8].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(9, gen_local_master_alias_remap_reg[9].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(10, gen_local_master_alias_remap_reg[10].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(11, gen_local_master_alias_remap_reg[11].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(12, gen_local_master_alias_remap_reg[12].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(13, gen_local_master_alias_remap_reg[13].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(14, gen_local_master_alias_remap_reg[14].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(15, gen_local_master_alias_remap_reg[15].u_local_masters_alias_remap_reg);
    `FABRIC_SLOT_W(16, gen_ap_output_remap_reg[0].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(17, gen_ap_output_remap_reg[1].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(18, gen_ap_output_remap_reg[2].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(19, gen_ap_output_remap_reg[3].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(20, gen_ap_output_remap_reg[4].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(21, gen_ap_output_remap_reg[5].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(22, gen_ap_output_remap_reg[6].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(23, gen_ap_output_remap_reg[7].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(24, gen_ap_output_remap_reg[8].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(25, gen_ap_output_remap_reg[9].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(26, gen_ap_output_remap_reg[10].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(27, gen_ap_output_remap_reg[11].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(28, gen_ap_output_remap_reg[12].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(29, gen_ap_output_remap_reg[13].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(30, gen_ap_output_remap_reg[14].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(31, gen_ap_output_remap_reg[15].u_ap_output_remap_reg);
    `FABRIC_SLOT_W(32, gen_stee_output_remap_reg[0].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(33, gen_stee_output_remap_reg[1].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(34, gen_stee_output_remap_reg[2].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(35, gen_stee_output_remap_reg[3].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(36, gen_stee_output_remap_reg[4].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(37, gen_stee_output_remap_reg[5].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(38, gen_stee_output_remap_reg[6].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(39, gen_stee_output_remap_reg[7].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(40, gen_stee_output_remap_reg[8].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(41, gen_stee_output_remap_reg[9].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(42, gen_stee_output_remap_reg[10].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(43, gen_stee_output_remap_reg[11].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(44, gen_stee_output_remap_reg[12].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(45, gen_stee_output_remap_reg[13].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(46, gen_stee_output_remap_reg[14].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(47, gen_stee_output_remap_reg[15].u_stee_output_remap_reg);
    `FABRIC_SLOT_W(48, gen_outbound_filter_reg[0].u_outbound_filter_reg);
    `FABRIC_SLOT_W(49, gen_outbound_filter_reg[1].u_outbound_filter_reg);
    `FABRIC_SLOT_W(50, gen_outbound_filter_reg[2].u_outbound_filter_reg);
    `FABRIC_SLOT_W(51, gen_outbound_filter_reg[3].u_outbound_filter_reg);
    `FABRIC_SLOT_W(52, gen_outbound_filter_reg[4].u_outbound_filter_reg);
    `FABRIC_SLOT_W(53, gen_outbound_filter_reg[5].u_outbound_filter_reg);
    `FABRIC_SLOT_W(54, gen_outbound_filter_reg[6].u_outbound_filter_reg);
    `FABRIC_SLOT_W(55, gen_outbound_filter_reg[7].u_outbound_filter_reg);
    `FABRIC_SLOT_W(56, gen_outbound_filter_reg[8].u_outbound_filter_reg);
    `FABRIC_SLOT_W(57, gen_outbound_filter_reg[9].u_outbound_filter_reg);
    `FABRIC_SLOT_W(58, gen_outbound_filter_reg[10].u_outbound_filter_reg);
    `FABRIC_SLOT_W(59, gen_outbound_filter_reg[11].u_outbound_filter_reg);
    `FABRIC_SLOT_W(60, gen_outbound_filter_reg[12].u_outbound_filter_reg);
    `FABRIC_SLOT_W(61, gen_outbound_filter_reg[13].u_outbound_filter_reg);
    `FABRIC_SLOT_W(62, gen_outbound_filter_reg[14].u_outbound_filter_reg);
    `FABRIC_SLOT_W(63, gen_outbound_filter_reg[15].u_outbound_filter_reg);
    `FABRIC_SLOT_W(64, gen_outbound_filter_reg[16].u_outbound_filter_reg);
    `FABRIC_SLOT_W(65, gen_outbound_filter_reg[17].u_outbound_filter_reg);
    `FABRIC_SLOT_W(66, gen_outbound_filter_reg[18].u_outbound_filter_reg);
    `FABRIC_SLOT_W(67, gen_outbound_filter_reg[19].u_outbound_filter_reg);
    `FABRIC_SLOT_W(68, gen_outbound_filter_reg[20].u_outbound_filter_reg);
    `FABRIC_SLOT_W(69, gen_outbound_filter_reg[21].u_outbound_filter_reg);
    `FABRIC_SLOT_W(70, gen_outbound_filter_reg[22].u_outbound_filter_reg);
    `FABRIC_SLOT_W(71, gen_outbound_filter_reg[23].u_outbound_filter_reg);
    `FABRIC_SLOT_W(72, gen_outbound_filter_reg[24].u_outbound_filter_reg);
    `FABRIC_SLOT_W(73, gen_outbound_filter_reg[25].u_outbound_filter_reg);
    `FABRIC_SLOT_W(74, gen_outbound_filter_reg[26].u_outbound_filter_reg);
    `FABRIC_SLOT_W(75, gen_outbound_filter_reg[27].u_outbound_filter_reg);
    `FABRIC_SLOT_W(76, gen_outbound_filter_reg[28].u_outbound_filter_reg);
    `FABRIC_SLOT_W(77, gen_outbound_filter_reg[29].u_outbound_filter_reg);
    `FABRIC_SLOT_W(78, gen_outbound_filter_reg[30].u_outbound_filter_reg);
    `FABRIC_SLOT_W(79, gen_outbound_filter_reg[31].u_outbound_filter_reg);
    `FABRIC_SLOT_W(80, gen_inbound_filter_reg[0].u_inbound_filter_reg);
    `FABRIC_SLOT_W(81, gen_inbound_filter_reg[1].u_inbound_filter_reg);
    `FABRIC_SLOT_W(82, gen_inbound_filter_reg[2].u_inbound_filter_reg);
    `FABRIC_SLOT_W(83, gen_inbound_filter_reg[3].u_inbound_filter_reg);
    `FABRIC_SLOT_W(84, gen_inbound_filter_reg[4].u_inbound_filter_reg);
    `FABRIC_SLOT_W(85, gen_inbound_filter_reg[5].u_inbound_filter_reg);
    `FABRIC_SLOT_W(86, gen_inbound_filter_reg[6].u_inbound_filter_reg);
    `FABRIC_SLOT_W(87, gen_inbound_filter_reg[7].u_inbound_filter_reg);
    `FABRIC_SLOT_W(88, gen_inbound_filter_reg[8].u_inbound_filter_reg);
    `FABRIC_SLOT_W(89, gen_inbound_filter_reg[9].u_inbound_filter_reg);
    `FABRIC_SLOT_W(90, gen_inbound_filter_reg[10].u_inbound_filter_reg);
    `FABRIC_SLOT_W(91, gen_inbound_filter_reg[11].u_inbound_filter_reg);
    `FABRIC_SLOT_W(92, gen_inbound_filter_reg[12].u_inbound_filter_reg);
    `FABRIC_SLOT_W(93, gen_inbound_filter_reg[13].u_inbound_filter_reg);
    `FABRIC_SLOT_W(94, gen_inbound_filter_reg[14].u_inbound_filter_reg);
    `FABRIC_SLOT_W(95, gen_inbound_filter_reg[15].u_inbound_filter_reg);
`undef FABRIC_SLOT_W

    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            fabric_slot_w_beats_o      <= '0;
            fabric_slot_w_fill_beats_o <= '0;
            fabric_slot_w_fill_seen_o  <= '0;
            fabric_slot_ar_stall_seen_o <= '0;
            fabric_slot_w_stall_seen_o  <= '0;
        end else begin
            if (|fabric_slot_w_hs && !(&fabric_slot_w_beats_o)) begin
                fabric_slot_w_beats_o <= fabric_slot_w_beats_o + 1'b1;
            end
            if (|fabric_slot_w_fill && !(&fabric_slot_w_fill_beats_o)) begin
                fabric_slot_w_fill_beats_o <= fabric_slot_w_fill_beats_o + 1'b1;
            end
            fabric_slot_w_fill_seen_o <= fabric_slot_w_fill_seen_o | fabric_slot_w_fill;
            fabric_slot_ar_stall_seen_o <= fabric_slot_ar_stall_seen_o | fabric_slot_ar_stall;
            fabric_slot_w_stall_seen_o  <= fabric_slot_w_stall_seen_o | fabric_slot_w_stall;
        end
    end

    assign entropy_pool_packer_depth_o = `SEP_CORE.u_entropy_fifo.packer_depth;
    assign entropy_pool_axi_hs_o = {
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_req_i.r_ready,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_resp_o.r_valid,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_resp_o.ar_ready,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_req_i.ar_valid,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_req_i.b_ready,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_resp_o.b_valid,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_resp_o.w_ready,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_req_i.w_valid,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_resp_o.aw_ready,
        `SEP_CORE.u_entropy_fifo.entropy_fifo_axi_req_i.aw_valid
    };
    assign trng_gated_rst_n_probe_o =
        `SEP_CORE.u_sep_reset_ctrl.sep_crypto_gated_rst_no.trng;
    assign trng_reset_active_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_trng.trng_reset_active_o;
    assign trng_axi_isolated_probe_o = {
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.trng_edn,
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.trng_csrng,
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.trng_entropy_source
    };

    // HMAC per-IP gated reset and the two isolate-completion bits that domain
    // depends on. The reset sequencer holds the domain until every AXI-Lite
    // path it depends on reports isolated, so the drain-before-reset checks
    // read the reset and both paths.
    assign hmac_gated_rst_n_probe_o =
        `SEP_CORE.u_sep_reset_ctrl.sep_crypto_gated_rst_no.hmac;
    assign hmac_host_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.host_hmac;
    assign hmac_km_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.km_hmac;
    assign hmac_host_isolate_req_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolate_req_i.host_hmac;

    // KMAC per-IP gated reset and its two isolate-completion bits.
    assign kmac_gated_rst_n_probe_o =
        `SEP_CORE.u_sep_reset_ctrl.sep_crypto_gated_rst_no.kmac;
    assign kmac_host_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.host_kmac;
    assign kmac_km_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.km_kmac;
    assign kmac_host_isolate_req_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolate_req_i.host_kmac;

    // Adams Bridge per-IP gated reset and the two isolate-completion bits its
    // domain waits on. host_abr is a full-AXI isolate; km_abr is shared with
    // the Key Manager domain and an ABR reset request alone must raise it.
    assign abr_gated_rst_n_probe_o =
        `SEP_CORE.u_sep_reset_ctrl.sep_crypto_gated_rst_no.abr;
    assign abr_host_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.host_abr;
    assign abr_km_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.km_abr;
    assign abr_host_isolate_req_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolate_req_i.host_abr;

    // AES and OTBN per-IP gated resets. A software reset of either cancels its
    // crypto EDN endpoints before this reset asserts; the isolation test times
    // that cancel against these. Read-only XMR, same class as the KMAC probe.
    assign aes_gated_rst_n_probe_o =
        `SEP_CORE.u_sep_reset_ctrl.sep_crypto_gated_rst_no.aes;
    assign otbn_gated_rst_n_probe_o =
        `SEP_CORE.u_sep_reset_ctrl.sep_crypto_gated_rst_no.otbn;
    // Key Manager path isolate-completion bits of the AES and OTBN domains.
    // Read-only XMR, same class as the HMAC and KMAC bits above.
    assign aes_km_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.km_aes;
    assign otbn_km_isolated_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect.isolated_o.km_otbn;
    // Key Manager warm reset and the full isolate request and isolate-complete
    // vectors. Read-only XMRs, same class as the probes above. Bit x of each
    // vector is VPLAN bench isolate stage x, assigned from the isolate struct
    // field of that path by name, so the tap carries the bench layout.
    assign km_gated_rst_n_probe_o =
        `SEP_CORE.u_sep_reset_ctrl.sep_crypto_gated_rst_no.km;
`define SEP_TB_ISO_BIT(x, f) \
    assign crypto_isolate_req_probe_o[x] = `SEP_CORE.sep_crypto_isolate_req.f; \
    assign crypto_isolated_probe_o[x]    = `SEP_CORE.sep_crypto_isolated.f;
    `SEP_TB_ISO_BIT(0, host_otbn)
    `SEP_TB_ISO_BIT(1, host_aes)
    `SEP_TB_ISO_BIT(2, host_hmac)
    `SEP_TB_ISO_BIT(3, host_kmac)
    `SEP_TB_ISO_BIT(4, host_abr)
    `SEP_TB_ISO_BIT(5, trng_entropy_source)
    `SEP_TB_ISO_BIT(6, trng_csrng)
    `SEP_TB_ISO_BIT(7, trng_edn)
    `SEP_TB_ISO_BIT(8, km_otbn)
    `SEP_TB_ISO_BIT(9, km_aes)
    `SEP_TB_ISO_BIT(10, km_hmac)
    `SEP_TB_ISO_BIT(11, km_kmac)
    `SEP_TB_ISO_BIT(12, km_abr)
    `SEP_TB_ISO_BIT(13, km_efuse)
`undef SEP_TB_ISO_BIT
    // Slave side of each isolate stage (sep_crypto_axi_interconnect.sv), bit x the
    // VPLAN bench isolate stage x, as in the vectors above. Read-only XMRs of the
    // stage ports.
`define SEP_TB_ISO_SLV(i, inst) \
    assign iso_slv_aw_hs_probe_o[i] = `SEP_ISO_IC.inst.slv_req_i.aw_valid & \
                                      `SEP_ISO_IC.inst.slv_resp_o.aw_ready; \
    assign iso_slv_ar_hs_probe_o[i] = `SEP_ISO_IC.inst.slv_req_i.ar_valid & \
                                      `SEP_ISO_IC.inst.slv_resp_o.ar_ready; \
    assign iso_slv_ar_valid_probe_o[i] = `SEP_ISO_IC.inst.slv_req_i.ar_valid; \
    assign iso_slv_aw_valid_probe_o[i] = `SEP_ISO_IC.inst.slv_req_i.aw_valid; \
    assign iso_slv_b_hs_probe_o[i]  = `SEP_ISO_IC.inst.slv_resp_o.b_valid & \
                                      `SEP_ISO_IC.inst.slv_req_i.b_ready; \
    assign iso_slv_r_hs_probe_o[i]  = `SEP_ISO_IC.inst.slv_resp_o.r_valid & \
                                      `SEP_ISO_IC.inst.slv_req_i.r_ready; \
    assign iso_slv_bresp_probe_o[2*(i)+:2] = `SEP_ISO_IC.inst.slv_resp_o.b.resp; \
    assign iso_slv_rresp_probe_o[2*(i)+:2] = `SEP_ISO_IC.inst.slv_resp_o.r.resp;
`define SEP_ISO_IC `SEP_CORE.u_sep_crypto.u_sep_crypto_axi_interconnect
    `SEP_TB_ISO_SLV(0, u_otbn_host_isolate)
    `SEP_TB_ISO_SLV(1, u_aes_host_isolate)
    `SEP_TB_ISO_SLV(2, u_hmac_host_isolate)
    `SEP_TB_ISO_SLV(3, u_kmac_host_isolate)
    `SEP_TB_ISO_SLV(4, u_abr_host_isolate)
    `SEP_TB_ISO_SLV(5, u_esrc_host_isolate)
    `SEP_TB_ISO_SLV(6, u_csrng_host_isolate)
    `SEP_TB_ISO_SLV(7, u_edn_host_isolate)
    `SEP_TB_ISO_SLV(8, u_otbn_key_isolate)
    `SEP_TB_ISO_SLV(9, u_aes_key_isolate)
    `SEP_TB_ISO_SLV(10, u_hmac_key_isolate)
    `SEP_TB_ISO_SLV(11, u_kmac_key_isolate)
    `SEP_TB_ISO_SLV(12, u_abr_key_isolate)
    `SEP_TB_ISO_SLV(13, u_km_efuse_isolate)
`undef SEP_TB_ISO_SLV
    // AW, AR, B and R ID of the host_abr stage. Read-only XMR of the same ports.
    assign iso_abr_host_id_probe_o = {
        `SEP_ISO_IC.u_abr_host_isolate.slv_resp_o.r.id,
        `SEP_ISO_IC.u_abr_host_isolate.slv_resp_o.b.id,
        `SEP_ISO_IC.u_abr_host_isolate.slv_req_i.ar.id,
        `SEP_ISO_IC.u_abr_host_isolate.slv_req_i.aw.id
    };
`undef SEP_ISO_IC
    // Watchdog timer-domain reset and the two Key Manager reset conditioner
    // outputs. Read-only XMRs.
    assign aon_rst_n_probe_o = `SEP_CORE.u_sep_wdt_wrap.rst_wdt_aon_clk_n;
    // Watchdog reset sep_wdt_reset_n at the output of the reset controller scan
    // bypass. Read-only XMR.
    assign sep_wdt_reset_n_probe_o = `SEP_CORE.sep_wdt_reset_n;
    // Watchdog alert and bark interrupt at the watchdog wrapper outputs. Read-only XMRs.
    assign wdt_alert_probe_o = `SEP_CORE.wdt_alert;
    assign wdt_bark_probe_o = `SEP_CORE.intr_wdog_timer_bark;
    // Watchdog count register WDOG_COUNT of the AON timer (clk_wdt_i domain).
    // Read-only XMR.
    assign wdt_wdog_count_o =
        `SEP_CORE.u_sep_wdt_wrap.u_wdt_aon_timer.u_reg.u_wdog_count.q;
    // Wakeup interrupt request of the AON timer core and the low word of the
    // wakeup count it compares (clk_wdt_i domain). Read-only XMR.
    assign aon_wkup_probe_o = {
        `SEP_CORE.u_sep_wdt_wrap.u_wdt_aon_timer.u_core.wkup_intr_o,
        `SEP_CORE.u_sep_wdt_wrap.u_wdt_aon_timer.u_core.wkup_count[31:0]
    };
    // sep_reset_n override select on the SEP input port. Read-only XMR.
    assign jtag_sep_reset_n_ovrd_probe_o =
        `SEP_CORE.jtag_sep_reset_ctrl_i.ovrd.sep_reset_n_ovrd;
    assign km_cond_rst_probe_o = {
        `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.rst_cold_aasd_n,
        `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.rst_warm_sync_n
    };
    // ML-KEM shared-key interrupt input of the Key Manager, in every build.
    // Read-only XMR.
    assign km_abr_sk_irq_in_probe_o =
        `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.abr_mlkem_sharedkey_irq_i;
    // The two synchronized resets of the reference counter: bit 1 the clk_ref_i
    // side, bit 0 the clk_i side. Read-only XMRs.
    assign refcnt_rst_n_probe_o = {
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_reference_counter_counter.prstb_synced_rd,
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_reference_counter_counter.prstb_synced_write
    };
    // Reset of the load-settled pulse synchronizer of the reference counter, on
    // clk_i. Read-only XMR.
    assign refcnt_settle_rst_n_probe_o =
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_reference_counter_counter.u_sync_load_settled.u_dest.src_reset_n_reg_dst_clk;
    // Output of the eFuse interface reset synchronizer, the source of
    // sep_intermediate_reset_n. Read-only XMR.
    assign efuse_rst_sync_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_reset_n_sync.sync_rst_no;
    // Output of the CPU run-request synchronizer; the CPU stub has none.
`ifndef SEP_CPU_STUB
    assign mpc_run_sync_probe_o = `SEP_CORE.u_sep_cpu.mpc_reset_run_req_sync;
`else
    assign mpc_run_sync_probe_o = 1'b0;
`endif
    // Debug reset input of the core wrapper; the CPU stub has none.
`ifndef SEP_CPU_STUB
    assign dbg_rst_l_probe_o = `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dbg_rst_l;
`else
    assign dbg_rst_l_probe_o = 1'b1;
`endif
    // DMI request of the core debug transport module, before the core and
    // uncore mux: {dmi_en, dmi_wr_en, dmi_addr}; the CPU stub has none.
`ifndef SEP_CPU_STUB
    assign dmi_req_probe_o = {
        `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_en,
        `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_wr_en,
        `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_addr
    };
`else
    assign dmi_req_probe_o = '0;
`endif
    // Core reset, debug halt state, debug-module halt request and the LSU and IFU
    // channels of the core; the CPU stub has none.
`ifndef SEP_CPU_STUB
`define SEP_NDM_VEER `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer
`define SEP_NDM_CPU `SEP_CORE.u_sep_cpu
    assign cpu_ndmreset_probe_o = {
        `SEP_NDM_CPU.ifu_axi_resp_raw.r.id,
        `SEP_NDM_CPU.ifu_axi_req_raw.ar.id,
        `SEP_NDM_CPU.lsu_axi_resp_raw.r.id,
        `SEP_NDM_CPU.lsu_axi_req_raw.ar.id,
        `SEP_NDM_CPU.lsu_axi_resp_raw.b.id,
        `SEP_NDM_CPU.lsu_axi_req_raw.aw.id,
        `SEP_NDM_CPU.ifu_axi_resp_raw.r.last,
        `SEP_NDM_CPU.ifu_axi_resp_raw.r_valid,
        `SEP_NDM_CPU.ifu_axi_resp_raw.ar_ready,
        `SEP_NDM_CPU.ifu_axi_req_raw.ar_valid,
        `SEP_NDM_CPU.lsu_axi_resp_raw.r.last,
        `SEP_NDM_CPU.lsu_axi_resp_raw.r_valid,
        `SEP_NDM_CPU.lsu_axi_resp_raw.ar_ready,
        `SEP_NDM_CPU.lsu_axi_req_raw.ar_valid,
        `SEP_NDM_VEER.dbg_halt_req,
        `SEP_NDM_VEER.core_rst_l,
        `SEP_NDM_VEER.dec_tlu_dbg_halted,
        `SEP_NDM_CPU.lsu_axi_req_raw.aw_valid,
        `SEP_NDM_CPU.lsu_axi_resp_raw.aw_ready,
        `SEP_NDM_CPU.lsu_axi_req_raw.w_valid,
        `SEP_NDM_CPU.lsu_axi_resp_raw.w_ready,
        `SEP_NDM_CPU.lsu_axi_resp_raw.b_valid
    };
`undef SEP_NDM_CPU
`undef SEP_NDM_VEER
`else
    assign cpu_ndmreset_probe_o = 34'h40;
`endif
    // Read source of TIMEOUT_INTERRUPT.reserved, the value a register read returns.
`define SEP_SYS_CSR `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr
    assign timeout_interrupt_probe_o =
        `SEP_SYS_CSR.sep_cpu_ctrl_hwif_in.TIMEOUT_INTERRUPT.reserved.next;
`undef SEP_SYS_CSR

    // Read-only XMRs observe the write-one-to-set demotion lock storage. The lock
    // bits have no DUT output, and firmware owns the AXI frontdoor while they are
    // programmed. These leaf fields sit outside the AXI ready/valid combinational
    // cones and retain whether firmware wrote each lock.
    assign lcc_demote_lock_1_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_lifecycle_ctrl.demote_reg_1.lock;
    assign lcc_demote_lock_2_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_lifecycle_ctrl.demote_reg_2.lock;
    // XMR, not AXI: the AXI read is inbound-filtered at PROD_END once sep_debug is 0.
    // The decode that FEAT_CTRL reads; feat_ctrl_o and the gated ports follow it one
    // clk_i later.
    assign lcc_feat_ctrl_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_lifecycle_ctrl.feat_ctrl_sec_dis_ovrd;

    // Boot bring-up debug taps: did the core start fetching from the TCM? The TCM
    // req is a wrapper-internal net (u_sep -> ip_integration).
    assign dbg_iccm_active_o   = |u_dut.sep_cpu_tcm_req.iccm_clken;
    assign dbg_iccm_addr_o     = u_dut.sep_cpu_tcm_req.iccm_addr_bank[0];
    assign dbg_dccm_active_o   = |u_dut.sep_cpu_tcm_req.dccm_clken;
    assign dbg_cpu_trace_exc_o = cpu_trace_w.trace_rv_i_exception_ip;

    // Flatten the sensed shadow array (efuse_map_t, NumEfuseBits wide) to the
    // top-level probe port; word i occupies bits [32*i +: 32], matching values[i].
    assign efuse_shadow_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller.u_efuse_shadow_regs.shadow_efuse_o;

    assign km_otp_sep_chiplet_id_o =
        `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.otp_data_i.sep_chiplet_id;
    assign km_otp_sep_sip_id_o =
        `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.otp_data_i.sep_sip_id;
    assign km_otp_sep_sys_id_o =
        `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.otp_data_i.sep_sys_id;

    // SEP scratch-cold CSR words [0..7], each `data.value` [31:0]. Explicit
    // per-index assigns avoid a cross-hierarchy indexed XMR (same style as the
    // ESRC decorrelator-SR probe below). The EL2 coexist firmware mirrors its
    // measured summary into these; the cocotb test reads them back as the observer.
`define SCRATCH_COLD(i) \
    assign scratch_cold_probe_o[32*(i) +: 32] = \
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_cold.field_storage.SCRATCH[i].data.value
    `SCRATCH_COLD(0); `SCRATCH_COLD(1); `SCRATCH_COLD(2); `SCRATCH_COLD(3);
    `SCRATCH_COLD(4); `SCRATCH_COLD(5); `SCRATCH_COLD(6); `SCRATCH_COLD(7);
`undef SCRATCH_COLD

    // System-CSR AXI-Lite after u_system_csr_a2l_1. See port comment.
    assign sys_csr_axil_arvalid_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_req.ar_valid;
    assign sys_csr_axil_arready_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_resp.ar_ready;
    assign sys_csr_axil_araddr_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_req.ar.addr[31:0];
    assign sys_csr_axil_awvalid_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_req.aw_valid;
    assign sys_csr_axil_awready_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_resp.aw_ready;
    assign sys_csr_axil_awaddr_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_req.aw.addr[31:0];
    assign sys_csr_axil_rvalid_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_resp.r_valid;
    assign sys_csr_axil_rready_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_req.r_ready;
    assign sys_csr_axil_bvalid_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_resp.b_valid;
    assign sys_csr_axil_bready_o =
        `SEP_CORE.u_sep_system_peripherals.system_csr_axil_req.b_ready;

    // Warm scratch bank AXI-Lite port and reset. See port comment.
    assign scratch_warm_arst_n_o        = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.arst_n;
    assign scratch_warm_axil_arvalid_o  = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_arvalid;
    assign scratch_warm_axil_arready_o  = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_arready;
    assign scratch_warm_axil_rvalid_o   = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_rvalid;
    assign scratch_warm_axil_awvalid_o  = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_awvalid;
    assign scratch_warm_axil_awready_o  = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_awready;
    assign scratch_warm_axil_wvalid_o   = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_wvalid;
    assign scratch_warm_axil_wready_o   = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_wready;
    assign scratch_warm_axil_bvalid_o   = `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.s_axil_bvalid;
    assign scratch_warm0_probe_o        =
        `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr.u_sep_scratch_reg_warm.field_storage.SCRATCH[0].data.value;

    // Local crossbar `ext` initiator (sep.sv smn_inbound_to_sep_axi_*). See port comment.
    assign xbar_ext_in_arvalid_o = `SEP_CORE.smn_inbound_to_sep_axi_req.ar_valid;
    assign xbar_ext_in_arready_o = `SEP_CORE.smn_inbound_to_sep_axi_resp.ar_ready;
    assign xbar_ext_in_araddr_o  = `SEP_CORE.smn_inbound_to_sep_axi_req.ar.addr[31:0];
    assign xbar_ext_in_awvalid_o = `SEP_CORE.smn_inbound_to_sep_axi_req.aw_valid;
    assign xbar_ext_in_awready_o = `SEP_CORE.smn_inbound_to_sep_axi_resp.aw_ready;
    assign xbar_ext_in_awaddr_o  = `SEP_CORE.smn_inbound_to_sep_axi_req.aw.addr[31:0];

    // Local crossbar `sep_external` target port (sep.sv sep_external_axi_*).
    assign xbar_sepext_awvalid_o = `SEP_CORE.sep_external_axi_req.aw_valid;
    assign xbar_sepext_awready_o = `SEP_CORE.sep_external_axi_resp.aw_ready;
    assign xbar_sepext_wvalid_o  = `SEP_CORE.sep_external_axi_req.w_valid;
    assign xbar_sepext_wready_o  = `SEP_CORE.sep_external_axi_resp.w_ready;
    assign xbar_sepext_arvalid_o = `SEP_CORE.sep_external_axi_req.ar_valid;
    assign xbar_sepext_arready_o = `SEP_CORE.sep_external_axi_resp.ar_ready;
    assign xbar_sepext_rvalid_o  = `SEP_CORE.sep_external_axi_resp.r_valid;
    assign xbar_sepext_rready_o  = `SEP_CORE.sep_external_axi_req.r_ready;
    assign xbar_sepext_bvalid_o  = `SEP_CORE.sep_external_axi_resp.b_valid;
    assign xbar_sepext_bready_o  = `SEP_CORE.sep_external_axi_req.b_ready;

    // Fabric observation taps. See the port comments in sep_tb_signal_list.svh.
    // PR-OUT: smn_outbound_axi_req_o (the net smn_outbound_req_w).
    assign pr_out_awvalid_o = smn_outbound_req_w.aw_valid;
    assign pr_out_awready_o = smn_outbound_resp_w.aw_ready;
    assign pr_out_awaddr_o  = smn_outbound_req_w.aw.addr[55:0];
    assign pr_out_awid_o = smn_outbound_req_w.aw.id;
    assign pr_out_awuser_o = smn_outbound_req_w.aw.user;
    assign pr_out_awcache_o = smn_outbound_req_w.aw.cache;
    assign pr_out_awprot_o = smn_outbound_req_w.aw.prot;
    assign pr_out_awlen_o = smn_outbound_req_w.aw.len;
    assign pr_out_awsize_o = smn_outbound_req_w.aw.size;
    assign pr_out_awburst_o = smn_outbound_req_w.aw.burst;
    assign pr_out_arvalid_o = smn_outbound_req_w.ar_valid;
    assign pr_out_arready_o = smn_outbound_resp_w.ar_ready;
    assign pr_out_araddr_o  = smn_outbound_req_w.ar.addr[55:0];
    assign pr_out_arid_o = smn_outbound_req_w.ar.id;
    assign pr_out_aruser_o = smn_outbound_req_w.ar.user;
    assign pr_out_arcache_o = smn_outbound_req_w.ar.cache;
    assign pr_out_arprot_o = smn_outbound_req_w.ar.prot;
    assign pr_out_arlen_o = smn_outbound_req_w.ar.len;
    assign pr_out_arsize_o = smn_outbound_req_w.ar.size;
    assign pr_out_arburst_o = smn_outbound_req_w.ar.burst;
    assign pr_out_wvalid_o = smn_outbound_req_w.w_valid;
    assign pr_out_wready_o = smn_outbound_resp_w.w_ready;
    assign pr_out_wdata_o  = smn_outbound_req_w.w.data;
    assign pr_out_wstrb_o  = smn_outbound_req_w.w.strb;
    assign pr_out_wlast_o  = smn_outbound_req_w.w.last;
    assign pr_out_wuser_o  = smn_outbound_req_w.w.user;
    // PR-OUT-RSP: the responses on smn_outbound_axi_resp_i.
    assign pr_out_bvalid_o = smn_outbound_resp_w.b_valid;
    assign pr_out_bready_o = smn_outbound_req_w.b_ready;
    assign pr_out_bresp_o  = smn_outbound_resp_w.b.resp;
    assign pr_out_bid_o    = smn_outbound_resp_w.b.id;
    assign pr_out_rvalid_o = smn_outbound_resp_w.r_valid;
    assign pr_out_rready_o = smn_outbound_req_w.r_ready;
    assign pr_out_rresp_o  = smn_outbound_resp_w.r.resp;
    assign pr_out_rid_o    = smn_outbound_resp_w.r.id;
    assign pr_out_rdata_o  = smn_outbound_resp_w.r.data;
    assign pr_out_rlast_o  = smn_outbound_resp_w.r.last;
    // PR-SMC: sep_ext_to_smc_axi_req_o (the net ext_to_smc_req_w).
    assign pr_smc_awvalid_o = ext_to_smc_req_w.aw_valid;
    assign pr_smc_awready_o = ext_to_smc_resp_w.aw_ready;
    assign pr_smc_awaddr_o  = ext_to_smc_req_w.aw.addr[55:0];
    assign pr_smc_awid_o = ext_to_smc_req_w.aw.id;
    assign pr_smc_awuser_o = ext_to_smc_req_w.aw.user;
    assign pr_smc_awcache_o = ext_to_smc_req_w.aw.cache;
    assign pr_smc_awprot_o = ext_to_smc_req_w.aw.prot;
    assign pr_smc_awlen_o = ext_to_smc_req_w.aw.len;
    assign pr_smc_awsize_o = ext_to_smc_req_w.aw.size;
    assign pr_smc_awburst_o = ext_to_smc_req_w.aw.burst;
    assign pr_smc_arvalid_o = ext_to_smc_req_w.ar_valid;
    assign pr_smc_arready_o = ext_to_smc_resp_w.ar_ready;
    assign pr_smc_araddr_o  = ext_to_smc_req_w.ar.addr[55:0];
    assign pr_smc_arid_o = ext_to_smc_req_w.ar.id;
    assign pr_smc_aruser_o = ext_to_smc_req_w.ar.user;
    assign pr_smc_arcache_o = ext_to_smc_req_w.ar.cache;
    assign pr_smc_arprot_o = ext_to_smc_req_w.ar.prot;
    assign pr_smc_arlen_o = ext_to_smc_req_w.ar.len;
    assign pr_smc_arsize_o = ext_to_smc_req_w.ar.size;
    assign pr_smc_arburst_o = ext_to_smc_req_w.ar.burst;
    assign pr_smc_wvalid_o = ext_to_smc_req_w.w_valid;
    assign pr_smc_wready_o = ext_to_smc_resp_w.w_ready;
    assign pr_smc_wdata_o  = ext_to_smc_req_w.w.data;
    assign pr_smc_wstrb_o  = ext_to_smc_req_w.w.strb;
    assign pr_smc_wlast_o  = ext_to_smc_req_w.w.last;
    // PR-EXT: the AXI Extension port, wrapper net u_dut.axi_extension_axi_req.
    assign pr_ext_awvalid_o = u_dut.axi_extension_axi_req.aw_valid;
    assign pr_ext_awready_o = u_dut.axi_extension_axi_resp.aw_ready;
    assign pr_ext_awaddr_o  = u_dut.axi_extension_axi_req.aw.addr[31:0];
    assign pr_ext_awid_o = u_dut.axi_extension_axi_req.aw.id;
    assign pr_ext_awuser_o = u_dut.axi_extension_axi_req.aw.user;
    assign pr_ext_awcache_o = u_dut.axi_extension_axi_req.aw.cache;
    assign pr_ext_awprot_o = u_dut.axi_extension_axi_req.aw.prot;
    assign pr_ext_awlen_o = u_dut.axi_extension_axi_req.aw.len;
    assign pr_ext_awsize_o = u_dut.axi_extension_axi_req.aw.size;
    assign pr_ext_awburst_o = u_dut.axi_extension_axi_req.aw.burst;
    assign pr_ext_arvalid_o = u_dut.axi_extension_axi_req.ar_valid;
    assign pr_ext_arready_o = u_dut.axi_extension_axi_resp.ar_ready;
    assign pr_ext_araddr_o  = u_dut.axi_extension_axi_req.ar.addr[31:0];
    assign pr_ext_arid_o = u_dut.axi_extension_axi_req.ar.id;
    assign pr_ext_aruser_o = u_dut.axi_extension_axi_req.ar.user;
    assign pr_ext_arcache_o = u_dut.axi_extension_axi_req.ar.cache;
    assign pr_ext_arprot_o = u_dut.axi_extension_axi_req.ar.prot;
    assign pr_ext_arlen_o = u_dut.axi_extension_axi_req.ar.len;
    assign pr_ext_arsize_o = u_dut.axi_extension_axi_req.ar.size;
    assign pr_ext_arburst_o = u_dut.axi_extension_axi_req.ar.burst;
    assign pr_ext_wvalid_o = u_dut.axi_extension_axi_req.w_valid;
    assign pr_ext_wready_o = u_dut.axi_extension_axi_resp.w_ready;
    assign pr_ext_wdata_o  = u_dut.axi_extension_axi_req.w.data;
    assign pr_ext_wstrb_o  = u_dut.axi_extension_axi_req.w.strb;
    assign pr_ext_wlast_o  = u_dut.axi_extension_axi_req.w.last;
    // PR-EXT reply: the B and R channels of the AXI Extension port.
    assign pr_ext_bvalid_o = u_dut.axi_extension_axi_resp.b_valid;
    assign pr_ext_bready_o = u_dut.axi_extension_axi_req.b_ready;
    assign pr_ext_bresp_o  = u_dut.axi_extension_axi_resp.b.resp;
    assign pr_ext_bid_o    = u_dut.axi_extension_axi_resp.b.id;
    assign pr_ext_rvalid_o = u_dut.axi_extension_axi_resp.r_valid;
    assign pr_ext_rready_o = u_dut.axi_extension_axi_req.r_ready;
    assign pr_ext_rresp_o  = u_dut.axi_extension_axi_resp.r.resp;
    assign pr_ext_rid_o    = u_dut.axi_extension_axi_resp.r.id;
    assign pr_ext_rlast_o  = u_dut.axi_extension_axi_resp.r.last;
    assign pr_ext_rdata_o  = u_dut.axi_extension_axi_resp.r.data;

    // ------------------------------------------------------------------
    // AXI Extension port responder (top-port drive).
    // ------------------------------------------------------------------
    // The integration wrapper answers the sep extension port from an error
    // slave (DECERR, read data 0xBADCAB1E, hw/top/sep_ip_integration.sv). In a
    // run with +sep_ext_port_responder the responder below answers instead:
    // tb_top forces the wrapper net u_dut.axi_extension_axi_resp (the sep
    // input sep_external_axi_resp_i) from it, re-issued on every falling edge
    // (Verilator snapshots a force RHS), so the port sees registered outputs.
    // Without the plusarg the responder stays in reset and the net is never
    // forced.
    //   * One write burst and one read burst in flight. AW, W and AR are
    //     accepted one burst at a time, and B and R carry the request ID.
    //   * The B response is ext_port_rsp_bresp_i, sampled at the AW handshake.
    //   * R beat k answers RRESP ext_port_rsp_rresp_i[2k +: 2] and RDATA
    //     ext_port_rsp_rdata_i[64k +: 64], sampled at the AR handshake; beat 8 of a
    //     longer burst wraps to entry 0.
    // The leaf sets the three inputs before it issues each access.
    logic ext_port_rsp_on;
    initial ext_port_rsp_on = $test$plusargs("sep_ext_port_responder");
    assign ext_port_rsp_on_o = ext_port_rsp_on;

    sep_pkg::sep_32_64_6_12_axi_req_t  ext_port_req;
    sep_pkg::sep_32_64_6_12_axi_resp_t ext_port_resp_drive;
    assign ext_port_req = u_dut.axi_extension_axi_req;

    logic                                 ext_w_data_q;
    logic                                 ext_b_valid_q;
    logic [1:0]                           ext_b_resp_q;
    logic [$bits(ext_port_req.aw.id)-1:0] ext_b_id_q;
    logic                                 ext_r_valid_q;
    logic [$bits(ext_port_req.ar.id)-1:0] ext_r_id_q;
    logic [7:0]                           ext_r_left_q;
    logic [2:0]                           ext_r_beat_q;
    logic [15:0]                          ext_r_resp_q;
    logic [511:0]                         ext_r_data_q;

    always_comb begin
        ext_port_resp_drive          = '0;
        ext_port_resp_drive.aw_ready = !ext_w_data_q && !ext_b_valid_q;
        ext_port_resp_drive.w_ready  = ext_w_data_q;
        ext_port_resp_drive.b_valid  = ext_b_valid_q;
        ext_port_resp_drive.b.id     = ext_b_id_q;
        ext_port_resp_drive.b.resp   = ext_b_resp_q;
        ext_port_resp_drive.ar_ready = !ext_r_valid_q;
        ext_port_resp_drive.r_valid  = ext_r_valid_q;
        ext_port_resp_drive.r.id     = ext_r_id_q;
        ext_port_resp_drive.r.resp   = ext_r_resp_q[2*ext_r_beat_q+:2];
        ext_port_resp_drive.r.data   = ext_r_data_q[64*ext_r_beat_q+:64];
        ext_port_resp_drive.r.last   = (ext_r_left_q == 8'd0);
    end

    always @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            ext_w_data_q  <= 1'b0;
            ext_b_valid_q <= 1'b0;
            ext_b_resp_q  <= '0;
            ext_b_id_q    <= '0;
            ext_r_valid_q <= 1'b0;
            ext_r_id_q    <= '0;
            ext_r_left_q  <= '0;
            ext_r_beat_q  <= '0;
            ext_r_resp_q  <= '0;
            ext_r_data_q  <= '0;
        end else if (ext_port_rsp_on) begin
            if (!ext_w_data_q && !ext_b_valid_q && (ext_port_req.aw_valid === 1'b1)) begin
                ext_w_data_q <= 1'b1;
                ext_b_id_q   <= ext_port_req.aw.id;
                ext_b_resp_q <= ext_port_rsp_bresp_i;
            end
            if (ext_w_data_q && (ext_port_req.w_valid === 1'b1) &&
                (ext_port_req.w.last === 1'b1)) begin
                ext_w_data_q  <= 1'b0;
                ext_b_valid_q <= 1'b1;
            end
            if (ext_b_valid_q && (ext_port_req.b_ready === 1'b1)) ext_b_valid_q <= 1'b0;
            if (!ext_r_valid_q && (ext_port_req.ar_valid === 1'b1)) begin
                ext_r_valid_q <= 1'b1;
                ext_r_id_q    <= ext_port_req.ar.id;
                ext_r_left_q  <= ext_port_req.ar.len;
                ext_r_beat_q  <= '0;
                ext_r_resp_q  <= ext_port_rsp_rresp_i;
                ext_r_data_q  <= ext_port_rsp_rdata_i;
            end else if (ext_r_valid_q && (ext_port_req.r_ready === 1'b1)) begin
                if (ext_r_left_q == 8'd0) begin
                    ext_r_valid_q <= 1'b0;
                end else begin
                    ext_r_left_q <= ext_r_left_q - 8'd1;
                    ext_r_beat_q <= ext_r_beat_q + 3'd1;
                end
            end
        end
    end

    always @(negedge clk_i) begin
        if (ext_port_rsp_on) force u_dut.axi_extension_axi_resp = ext_port_resp_drive;
    end

    // PR-TRNG: the TRNG AXI-Lite passthrough port, wrapper net
    // u_dut.ext_trng_axil_req (the sep output ext_trng_axil_req_o).
    assign pr_trng_awvalid_o = u_dut.ext_trng_axil_req.aw_valid;
    assign pr_trng_awready_o = u_dut.ext_trng_axil_resp.aw_ready;
    assign pr_trng_awaddr_o  = u_dut.ext_trng_axil_req.aw.addr;
    assign pr_trng_awprot_o  = u_dut.ext_trng_axil_req.aw.prot;
    assign pr_trng_wvalid_o  = u_dut.ext_trng_axil_req.w_valid;
    assign pr_trng_wready_o  = u_dut.ext_trng_axil_resp.w_ready;
    assign pr_trng_wdata_o   = u_dut.ext_trng_axil_req.w.data;
    assign pr_trng_wstrb_o   = u_dut.ext_trng_axil_req.w.strb;
    assign pr_trng_arvalid_o = u_dut.ext_trng_axil_req.ar_valid;
    assign pr_trng_arready_o = u_dut.ext_trng_axil_resp.ar_ready;
    assign pr_trng_araddr_o  = u_dut.ext_trng_axil_req.ar.addr;
    assign pr_trng_arprot_o  = u_dut.ext_trng_axil_req.ar.prot;
    // PR-TRNG reply: the B and R channels of the same port, wrapper net
    // u_dut.ext_trng_axil_resp. The read sees the responder force below, so it
    // shows the code that the port carries at each handshake.
    assign pr_trng_bvalid_o  = u_dut.ext_trng_axil_resp.b_valid;
    assign pr_trng_bready_o  = u_dut.ext_trng_axil_req.b_ready;
    assign pr_trng_bresp_o   = u_dut.ext_trng_axil_resp.b.resp;
    assign pr_trng_rvalid_o  = u_dut.ext_trng_axil_resp.r_valid;
    assign pr_trng_rready_o  = u_dut.ext_trng_axil_req.r_ready;
    assign pr_trng_rresp_o   = u_dut.ext_trng_axil_resp.r.resp;
    assign pr_trng_rdata_o   = u_dut.ext_trng_axil_resp.r.data;

    // ------------------------------------------------------------------
    // TRNG AXI-Lite passthrough responder (top-port drive).
    // ------------------------------------------------------------------
    // The integration wrapper answers the sep TRNG AXI-Lite port
    // (ext_trng_axil_resp_i) from an error slave (DECERR,
    // hw/top/sep_ip_integration.sv). In a run with
    // +sep_ext_trng_axil_responder, the responder below answers instead from
    // the first clock with ext_trng_axil_rsp_en_i at 1: tb_top forces the
    // wrapper net u_dut.ext_trng_axil_resp from it, re-issued on every falling
    // edge (Verilator snapshots a force RHS), so the port sees registered
    // outputs. Once on, the responder stays on for the rest of the run and the
    // net is never released. Without the plusarg the net is never forced.
    //   * One write and one read in flight. AW and W are each accepted once;
    //     B is valid in the clock after both are in.
    //   * trng_rsp_bcnt_q and trng_rsp_rcnt_q count the B and R handshakes
    //     since the last rise of ext_trng_axil_rsp_en_i or the bench reset.
    //   * B handshake k answers BRESP ext_trng_axil_rsp_bresp_i[2j +: 2],
    //     sampled when B becomes valid. R handshake k answers RRESP
    //     ext_trng_axil_rsp_rresp_i[2j +: 2] and RDATA
    //     ext_trng_axil_rsp_rdata_i[32j +: 32], sampled at the AR handshake.
    //     j is k modulo 8.
    // The leaf sets the three code inputs and raises the enable with the port
    // idle, so the count restarts at entry 0.
    logic trng_rsp_plusarg;
    logic trng_rsp_on = 1'b0;
    initial trng_rsp_plusarg = $test$plusargs("sep_ext_trng_axil_responder");
    always @(posedge clk_i) begin
        if (trng_rsp_plusarg && (ext_trng_axil_rsp_en_i === 1'b1)) trng_rsp_on <= 1'b1;
    end
    assign ext_trng_axil_rsp_on_o = trng_rsp_on;

    sep_pkg::sep_32_32_axil_req_t  trng_axil_req;
    sep_pkg::sep_32_32_axil_resp_t trng_axil_resp_drive;
    assign trng_axil_req = u_dut.ext_trng_axil_req;

    logic        trng_rsp_en_q;
    logic        trng_aw_q;
    logic        trng_w_q;
    logic        trng_b_valid_q;
    logic [1:0]  trng_b_resp_q;
    logic        trng_r_valid_q;
    logic [1:0]  trng_r_resp_q;
    logic [31:0] trng_r_data_q;
    logic [31:0] trng_rsp_bcnt_q;
    logic [31:0] trng_rsp_rcnt_q;

    always_comb begin
        trng_axil_resp_drive          = '0;
        trng_axil_resp_drive.aw_ready = !trng_aw_q && !trng_b_valid_q;
        trng_axil_resp_drive.w_ready  = !trng_w_q && !trng_b_valid_q;
        trng_axil_resp_drive.b_valid  = trng_b_valid_q;
        trng_axil_resp_drive.b.resp   = trng_b_resp_q;
        trng_axil_resp_drive.ar_ready = !trng_r_valid_q;
        trng_axil_resp_drive.r_valid  = trng_r_valid_q;
        trng_axil_resp_drive.r.resp   = trng_r_resp_q;
        trng_axil_resp_drive.r.data   = trng_r_data_q;
    end

    always @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            trng_rsp_en_q   <= 1'b0;
            trng_aw_q       <= 1'b0;
            trng_w_q        <= 1'b0;
            trng_b_valid_q  <= 1'b0;
            trng_b_resp_q   <= '0;
            trng_r_valid_q  <= 1'b0;
            trng_r_resp_q   <= '0;
            trng_r_data_q   <= '0;
            trng_rsp_bcnt_q <= '0;
            trng_rsp_rcnt_q <= '0;
        end else if (trng_rsp_on) begin
            logic aw_in, w_in;
            trng_rsp_en_q <= (ext_trng_axil_rsp_en_i === 1'b1);
            aw_in = trng_aw_q ||
                    (trng_axil_resp_drive.aw_ready && (trng_axil_req.aw_valid === 1'b1));
            w_in  = trng_w_q ||
                    (trng_axil_resp_drive.w_ready && (trng_axil_req.w_valid === 1'b1));
            if (aw_in && w_in) begin
                trng_aw_q      <= 1'b0;
                trng_w_q       <= 1'b0;
                trng_b_valid_q <= 1'b1;
                trng_b_resp_q  <= ext_trng_axil_rsp_bresp_i[2*trng_rsp_bcnt_q[2:0]+:2];
            end else begin
                trng_aw_q <= aw_in;
                trng_w_q  <= w_in;
            end
            if (trng_b_valid_q && (trng_axil_req.b_ready === 1'b1)) begin
                trng_b_valid_q  <= 1'b0;
                trng_rsp_bcnt_q <= trng_rsp_bcnt_q + 32'd1;
            end
            if (!trng_r_valid_q && (trng_axil_req.ar_valid === 1'b1)) begin
                trng_r_valid_q <= 1'b1;
                trng_r_resp_q  <= ext_trng_axil_rsp_rresp_i[2*trng_rsp_rcnt_q[2:0]+:2];
                trng_r_data_q  <= ext_trng_axil_rsp_rdata_i[32*trng_rsp_rcnt_q[2:0]+:32];
            end else if (trng_r_valid_q && (trng_axil_req.r_ready === 1'b1)) begin
                trng_r_valid_q  <= 1'b0;
                trng_rsp_rcnt_q <= trng_rsp_rcnt_q + 32'd1;
            end
            // A rise of the enable restarts both counts at entry 0.
            if ((ext_trng_axil_rsp_en_i === 1'b1) && !trng_rsp_en_q) begin
                trng_rsp_bcnt_q <= '0;
                trng_rsp_rcnt_q <= '0;
            end
        end
    end
    assign ext_trng_axil_rsp_bcnt_o = trng_rsp_bcnt_q;
    assign ext_trng_axil_rsp_rcnt_o = trng_rsp_rcnt_q;

    always @(negedge clk_i) begin
        if (trng_rsp_on) force u_dut.ext_trng_axil_resp = trng_axil_resp_drive;
    end
    // While the responder answers the port, the wrapper error slave still sees
    // every request but its reply does not reach the port, so its AXI-Lite
    // valid-stable assertions (AwValidStable_A, WValidStable_A,
    // ArValidStable_A) grade a handshake that does not occur. With
    // +sep_trng_errslv_assert_waive, every assertion in that instance is off
    // from the clock where the responder turns on. Before that clock the
    // error slave answers the port and its assertions stay on. This is VCS
    // only, because a Verilator build compiles these assertions out.
`ifndef VERILATOR
    logic trng_errslv_waive_plusarg;
    initial trng_errslv_waive_plusarg = $test$plusargs("sep_trng_errslv_assert_waive");
    always @(posedge clk_i) begin
        if (trng_errslv_waive_plusarg && trng_rsp_plusarg && !trng_rsp_on &&
            (ext_trng_axil_rsp_en_i === 1'b1)) begin
            $display("[tb] TRNG error-slave assertions off (+sep_trng_errslv_assert_waive)");
            $assertoff(0, `SEP_IPI.u_ext_trng_axil_err_slv);
        end
    end
`endif
    // PR-DMACSR: the request at the DMA CSR target port (sep.sv dma_csr_req).
    assign pr_dmacsr_awvalid_o = `SEP_CORE.dma_csr_req.aw_valid;
    assign pr_dmacsr_awready_o = `SEP_CORE.dma_csr_rsp.aw_ready;
    assign pr_dmacsr_awaddr_o  = `SEP_CORE.dma_csr_req.aw.addr[31:0];
    assign pr_dmacsr_arvalid_o = `SEP_CORE.dma_csr_req.ar_valid;
    assign pr_dmacsr_arready_o = `SEP_CORE.dma_csr_rsp.ar_ready;
    assign pr_dmacsr_araddr_o  = `SEP_CORE.dma_csr_req.ar.addr[31:0];
    // PR-INFLT: the request out of u_inbound_filter, before the global-to-local remap.
    assign pr_inflt_awvalid_o = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_req.aw_valid;
    assign pr_inflt_awready_o = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_resp.aw_ready;
    assign pr_inflt_awaddr_o  = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_req.aw.addr[55:0];
    assign pr_inflt_awuser_o  = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_req.aw.user;
    assign pr_inflt_arvalid_o = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_req.ar_valid;
    assign pr_inflt_arready_o = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_resp.ar_ready;
    assign pr_inflt_araddr_o  = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_req.ar.addr[55:0];
    assign pr_inflt_aruser_o  = `SEP_CORE.u_sep_system_peripherals.smn_inbound_filtered_axi_req.ar.user;
    // PR-CPU: AxPROT of the raw CPU LSU and IFU requests, before any remap.
    // PR-CPU-LSU-ATTR: address and side-band fields of the same raw LSU AW and AR,
    // and the raw LSU AR ID, AxLEN and AxSIZE.
`ifndef SEP_CPU_STUB
    assign pr_cpu_lsu_awvalid_o = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw_valid;
    assign pr_cpu_lsu_awready_o = `SEP_CORE.u_sep_cpu.lsu_axi_resp_raw.aw_ready;
    assign pr_cpu_lsu_awprot_o  = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw.prot;
    assign pr_cpu_lsu_arvalid_o = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar_valid;
    assign pr_cpu_lsu_arready_o = `SEP_CORE.u_sep_cpu.lsu_axi_resp_raw.ar_ready;
    assign pr_cpu_lsu_arprot_o  = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.prot;
    assign pr_cpu_ifu_arvalid_o = `SEP_CORE.u_sep_cpu.ifu_axi_req_raw.ar_valid;
    assign pr_cpu_ifu_arready_o = `SEP_CORE.u_sep_cpu.ifu_axi_resp_raw.ar_ready;
    assign pr_cpu_ifu_arprot_o  = `SEP_CORE.u_sep_cpu.ifu_axi_req_raw.ar.prot;
    assign pr_cpu_lsu_awaddr_o   = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw.addr;
    assign pr_cpu_lsu_awburst_o  = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw.burst;
    assign pr_cpu_lsu_awlock_o   = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw.lock;
    assign pr_cpu_lsu_awcache_o  = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw.cache;
    assign pr_cpu_lsu_awqos_o    = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw.qos;
    assign pr_cpu_lsu_awregion_o = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.aw.region;
    assign pr_cpu_lsu_araddr_o   = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.addr;
    assign pr_cpu_lsu_arburst_o  = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.burst;
    assign pr_cpu_lsu_arlock_o   = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.lock;
    assign pr_cpu_lsu_arcache_o  = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.cache;
    assign pr_cpu_lsu_arqos_o    = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.qos;
    assign pr_cpu_lsu_arregion_o = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.region;
    assign pr_cpu_lsu_arid_o     = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.id;
    assign pr_cpu_lsu_arlen_o    = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.len;
    assign pr_cpu_lsu_arsize_o   = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw.ar.size;
`else
    assign pr_cpu_lsu_awvalid_o = 1'b0;
    assign pr_cpu_lsu_awready_o = 1'b0;
    assign pr_cpu_lsu_awprot_o  = '0;
    assign pr_cpu_lsu_arvalid_o = 1'b0;
    assign pr_cpu_lsu_arready_o = 1'b0;
    assign pr_cpu_lsu_arprot_o  = '0;
    assign pr_cpu_ifu_arvalid_o = 1'b0;
    assign pr_cpu_ifu_arready_o = 1'b0;
    assign pr_cpu_ifu_arprot_o  = '0;
    assign pr_cpu_lsu_awaddr_o   = '0;
    assign pr_cpu_lsu_awburst_o  = '0;
    assign pr_cpu_lsu_awlock_o   = 1'b0;
    assign pr_cpu_lsu_awcache_o  = '0;
    assign pr_cpu_lsu_awqos_o    = '0;
    assign pr_cpu_lsu_awregion_o = '0;
    assign pr_cpu_lsu_araddr_o   = '0;
    assign pr_cpu_lsu_arburst_o  = '0;
    assign pr_cpu_lsu_arlock_o   = 1'b0;
    assign pr_cpu_lsu_arcache_o  = '0;
    assign pr_cpu_lsu_arqos_o    = '0;
    assign pr_cpu_lsu_arregion_o = '0;
    assign pr_cpu_lsu_arid_o     = '0;
    assign pr_cpu_lsu_arlen_o    = '0;
    assign pr_cpu_lsu_arsize_o   = '0;
`endif
    // PR-DMA-RAW: address and AxPROT of the raw secure DMA master request.
    assign pr_dma_raw_awvalid_o = `SEP_CORE.u_sep_dma_wrap.dma_axi_req_raw.aw_valid;
    assign pr_dma_raw_awready_o = `SEP_CORE.u_sep_dma_wrap.dma_axi_resp_raw.aw_ready;
    assign pr_dma_raw_awaddr_o  = `SEP_CORE.u_sep_dma_wrap.dma_axi_req_raw.aw.addr;
    assign pr_dma_raw_awprot_o  = `SEP_CORE.u_sep_dma_wrap.dma_axi_req_raw.aw.prot;
    assign pr_dma_raw_arvalid_o = `SEP_CORE.u_sep_dma_wrap.dma_axi_req_raw.ar_valid;
    assign pr_dma_raw_arready_o = `SEP_CORE.u_sep_dma_wrap.dma_axi_resp_raw.ar_ready;
    assign pr_dma_raw_araddr_o  = `SEP_CORE.u_sep_dma_wrap.dma_axi_req_raw.ar.addr;
    assign pr_dma_raw_arprot_o  = `SEP_CORE.u_sep_dma_wrap.dma_axi_req_raw.ar.prot;
    // PR-ALIAS input: the request into u_local_master_remap_wrap.
    assign pr_alias_in_awvalid_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.aw_valid;
    assign pr_alias_in_awready_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_resp.aw_ready;
    assign pr_alias_in_awaddr_o  = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.aw.addr[55:0];
    assign pr_alias_in_awcache_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.aw.cache;
    assign pr_alias_in_awprot_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.aw.prot;
    assign pr_alias_in_arvalid_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.ar_valid;
    assign pr_alias_in_arready_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_resp.ar_ready;
    assign pr_alias_in_araddr_o  = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.ar.addr[55:0];
    assign pr_alias_in_arcache_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.ar.cache;
    assign pr_alias_in_arprot_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req.ar.prot;
    // PR-ALIAS output: the request out of u_local_master_remap_wrap.
    assign pr_alias_out_awvalid_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.aw_valid;
    assign pr_alias_out_awready_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_resp.aw_ready;
    assign pr_alias_out_awaddr_o  = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.aw.addr[55:0];
    assign pr_alias_out_awcache_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.aw.cache;
    assign pr_alias_out_awprot_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.aw.prot;
    assign pr_alias_out_arvalid_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.ar_valid;
    assign pr_alias_out_arready_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_resp.ar_ready;
    assign pr_alias_out_araddr_o  = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.ar.addr[55:0];
    assign pr_alias_out_arcache_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.ar.cache;
    assign pr_alias_out_arprot_o = `SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req.ar.prot;
    // PR-SRAM and PR-ROM: the byte-addressed request stream inside each
    // memory_interface, ahead of the macro port, and its response; SRAM read data
    // is after ECC correction.
    assign pr_sram_req_o = `SEP_CORE.u_sram_memory_interface.axi_to_mem_accept;
    assign pr_sram_addr_o = `SEP_CORE.u_sram_memory_interface.axi_to_mem_addr;
    assign pr_sram_we_o = `SEP_CORE.u_sram_memory_interface.axi_to_mem_we;
    assign pr_sram_wdata_o = `SEP_CORE.u_sram_memory_interface.axi_to_mem_wdata;
    assign pr_sram_strb_o = `SEP_CORE.u_sram_memory_interface.axi_to_mem_strb;
    assign pr_sram_rvalid_o = `SEP_CORE.u_sram_memory_interface.axi_to_mem_rvalid;
    assign pr_sram_rdata_o = `SEP_CORE.u_sram_memory_interface.axi_to_mem_rdata;
    assign pr_rom_req_o = `SEP_CORE.u_boot_rom_memory_interface.axi_to_mem_accept;
    assign pr_rom_addr_o = `SEP_CORE.u_boot_rom_memory_interface.axi_to_mem_addr;
    assign pr_rom_we_o = `SEP_CORE.u_boot_rom_memory_interface.axi_to_mem_we;
    assign pr_rom_wdata_o = `SEP_CORE.u_boot_rom_memory_interface.axi_to_mem_wdata;
    assign pr_rom_strb_o = `SEP_CORE.u_boot_rom_memory_interface.axi_to_mem_strb;
    assign pr_rom_rvalid_o = `SEP_CORE.u_boot_rom_memory_interface.axi_to_mem_rvalid;
    assign pr_rom_rdata_o = u_dut.sep_boot_rom_rsp.rdata[sep_pkg::SEP_MEM_DATA_WIDTH-1:0];
    // PR-ROM macro side: the boot ROM macro request (wrapper net
    // u_dut.sep_boot_rom_req, out of the memory_interface) and the read data.
    assign pr_rom_macro_req_o   = u_dut.sep_boot_rom_req.req;
    assign pr_rom_macro_addr_o  = u_dut.sep_boot_rom_req.addr;
    assign pr_rom_macro_rdata_o = u_dut.sep_boot_rom_rsp.rdata[sep_pkg::SEP_MEM_DATA_WIDTH-1:0];
    // PR-SRAM macro side: the SRAM macro request (wrapper net u_dut.sep_sram_req,
    // out of the memory_interface); addr is the 64-bit word index and wmask the
    // bit write mask.
    assign pr_sram_macro_req_o   = u_dut.sep_sram_req.req;
    assign pr_sram_macro_we_o    = u_dut.sep_sram_req.we;
    assign pr_sram_macro_addr_o  = u_dut.sep_sram_req.addr;
    assign pr_sram_macro_wmask_o = u_dut.sep_sram_req.wmask[sep_pkg::SEP_MEM_DATA_WIDTH-1:0];
    // PR-TCM: the ICCM and DCCM macro request and response (wrapper nets
    // u_dut.sep_cpu_tcm_req and u_dut.sep_cpu_tcm_rsp), bank 0 in the low bits.
    assign pr_tcm_iccm_clken_o = u_dut.sep_cpu_tcm_req.iccm_clken;
    assign pr_tcm_iccm_wren_o  = u_dut.sep_cpu_tcm_req.iccm_wren_bank;
    assign pr_tcm_iccm_addr_o  = u_dut.sep_cpu_tcm_req.iccm_addr_bank;
    assign pr_tcm_iccm_wdata_o = u_dut.sep_cpu_tcm_req.iccm_bank_wr_data;
    assign pr_tcm_iccm_wecc_o  = u_dut.sep_cpu_tcm_req.iccm_bank_wr_ecc;
    assign pr_tcm_iccm_rdata_o = u_dut.sep_cpu_tcm_rsp.iccm_bank_dout;
    assign pr_tcm_iccm_recc_o  = u_dut.sep_cpu_tcm_rsp.iccm_bank_ecc;
    assign pr_tcm_dccm_clken_o = u_dut.sep_cpu_tcm_req.dccm_clken;
    assign pr_tcm_dccm_wren_o  = u_dut.sep_cpu_tcm_req.dccm_wren_bank;
    assign pr_tcm_dccm_addr_o  = u_dut.sep_cpu_tcm_req.dccm_addr_bank;
    assign pr_tcm_dccm_wdata_o = u_dut.sep_cpu_tcm_req.dccm_wr_data_bank;
    assign pr_tcm_dccm_wecc_o  = u_dut.sep_cpu_tcm_req.dccm_wr_ecc_bank;
    assign pr_tcm_dccm_rdata_o = u_dut.sep_cpu_tcm_rsp.dccm_bank_dout;
    assign pr_tcm_dccm_recc_o  = u_dut.sep_cpu_tcm_rsp.dccm_bank_ecc;
    // PR-IFU: the IFU request before the IFU demux and its response; the CPU
    // stub has no IFU.
`ifndef SEP_CPU_STUB
    assign pr_ifu_arvalid_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar_valid;
    assign pr_ifu_arready_o = `SEP_CORE.u_sep_cpu.ifu_axi_resp.ar_ready;
    assign pr_ifu_araddr_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.addr;
    assign pr_ifu_arid_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.id;
    assign pr_ifu_arlen_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.len;
    assign pr_ifu_arsize_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.size;
    assign pr_ifu_arburst_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.burst;
    assign pr_ifu_arlock_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.lock;
    assign pr_ifu_arcache_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.cache;
    assign pr_ifu_arqos_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.qos;
    assign pr_ifu_arregion_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.ar.region;
    assign pr_ifu_rvalid_o = `SEP_CORE.u_sep_cpu.ifu_axi_resp.r_valid;
    assign pr_ifu_rready_o = `SEP_CORE.u_sep_cpu.ifu_axi_req.r_ready;
    assign pr_ifu_rresp_o = `SEP_CORE.u_sep_cpu.ifu_axi_resp.r.resp;
    assign pr_ifu_rid_o = `SEP_CORE.u_sep_cpu.ifu_axi_resp.r.id;
    assign pr_ifu_rlast_o = `SEP_CORE.u_sep_cpu.ifu_axi_resp.r.last;
`else
    assign pr_ifu_arvalid_o = 1'b0;
    assign pr_ifu_arready_o = 1'b0;
    assign pr_ifu_araddr_o = '0;
    assign pr_ifu_arid_o = '0;
    assign pr_ifu_arlen_o = '0;
    assign pr_ifu_arsize_o = '0;
    assign pr_ifu_arburst_o = '0;
    assign pr_ifu_arlock_o = 1'b0;
    assign pr_ifu_arcache_o = '0;
    assign pr_ifu_arqos_o = '0;
    assign pr_ifu_arregion_o = '0;
    assign pr_ifu_rvalid_o = 1'b0;
    assign pr_ifu_rready_o = 1'b0;
    assign pr_ifu_rresp_o = '0;
    assign pr_ifu_rid_o = '0;
    assign pr_ifu_rlast_o = '0;
`endif
    // PR-IFU-XBAR: the IFU demux port to the local crossbar and its response;
    // the CPU stub has no IFU.
`ifndef SEP_CPU_STUB
    assign pr_ifu_xbar_arvalid_o = `SEP_CORE.ifu_sram_axi_req.ar_valid;
    assign pr_ifu_xbar_arready_o = `SEP_CORE.ifu_sram_axi_resp.ar_ready;
    assign pr_ifu_xbar_araddr_o = `SEP_CORE.ifu_sram_axi_req.ar.addr;
    assign pr_ifu_xbar_arid_o = `SEP_CORE.ifu_sram_axi_req.ar.id;
    assign pr_ifu_xbar_arlen_o = `SEP_CORE.ifu_sram_axi_req.ar.len;
    assign pr_ifu_xbar_arsize_o = `SEP_CORE.ifu_sram_axi_req.ar.size;
    assign pr_ifu_xbar_rvalid_o = `SEP_CORE.ifu_sram_axi_resp.r_valid;
    assign pr_ifu_xbar_rready_o = `SEP_CORE.ifu_sram_axi_req.r_ready;
    assign pr_ifu_xbar_rresp_o = `SEP_CORE.ifu_sram_axi_resp.r.resp;
    assign pr_ifu_xbar_rid_o = `SEP_CORE.ifu_sram_axi_resp.r.id;
    assign pr_ifu_xbar_rlast_o = `SEP_CORE.ifu_sram_axi_resp.r.last;
`else
    assign pr_ifu_xbar_arvalid_o = 1'b0;
    assign pr_ifu_xbar_arready_o = 1'b0;
    assign pr_ifu_xbar_araddr_o = '0;
    assign pr_ifu_xbar_arid_o = '0;
    assign pr_ifu_xbar_arlen_o = '0;
    assign pr_ifu_xbar_arsize_o = '0;
    assign pr_ifu_xbar_rvalid_o = 1'b0;
    assign pr_ifu_xbar_rready_o = 1'b0;
    assign pr_ifu_xbar_rresp_o = '0;
    assign pr_ifu_xbar_rid_o = '0;
    assign pr_ifu_xbar_rlast_o = '0;
`endif
    // PR-LSU-ROM: the LSU demux port to the ROM mux.
    assign pr_lsu_rom_awvalid_o = `SEP_CORE.lsu_rom_axi_req.aw_valid;
    assign pr_lsu_rom_awready_o = `SEP_CORE.lsu_rom_axi_resp.aw_ready;
    assign pr_lsu_rom_awaddr_o = `SEP_CORE.lsu_rom_axi_req.aw.addr;
    assign pr_lsu_rom_awid_o = `SEP_CORE.lsu_rom_axi_req.aw.id;
    assign pr_lsu_rom_awlen_o = `SEP_CORE.lsu_rom_axi_req.aw.len;
    assign pr_lsu_rom_awsize_o = `SEP_CORE.lsu_rom_axi_req.aw.size;
    assign pr_lsu_rom_arvalid_o = `SEP_CORE.lsu_rom_axi_req.ar_valid;
    assign pr_lsu_rom_arready_o = `SEP_CORE.lsu_rom_axi_resp.ar_ready;
    assign pr_lsu_rom_araddr_o = `SEP_CORE.lsu_rom_axi_req.ar.addr;
    assign pr_lsu_rom_arid_o = `SEP_CORE.lsu_rom_axi_req.ar.id;
    assign pr_lsu_rom_arlen_o = `SEP_CORE.lsu_rom_axi_req.ar.len;
    assign pr_lsu_rom_arsize_o = `SEP_CORE.lsu_rom_axi_req.ar.size;
    assign pr_lsu_rom_wvalid_o = `SEP_CORE.lsu_rom_axi_req.w_valid;
    assign pr_lsu_rom_wready_o = `SEP_CORE.lsu_rom_axi_resp.w_ready;
    assign pr_lsu_rom_wstrb_o = `SEP_CORE.lsu_rom_axi_req.w.strb;
    assign pr_lsu_rom_wlast_o = `SEP_CORE.lsu_rom_axi_req.w.last;
    assign pr_lsu_rom_bvalid_o = `SEP_CORE.lsu_rom_axi_resp.b_valid;
    assign pr_lsu_rom_bready_o = `SEP_CORE.lsu_rom_axi_req.b_ready;
    assign pr_lsu_rom_bresp_o = `SEP_CORE.lsu_rom_axi_resp.b.resp;
    assign pr_lsu_rom_bid_o = `SEP_CORE.lsu_rom_axi_resp.b.id;
    assign pr_lsu_rom_rvalid_o = `SEP_CORE.lsu_rom_axi_resp.r_valid;
    assign pr_lsu_rom_rready_o = `SEP_CORE.lsu_rom_axi_req.r_ready;
    assign pr_lsu_rom_rresp_o = `SEP_CORE.lsu_rom_axi_resp.r.resp;
    assign pr_lsu_rom_rid_o = `SEP_CORE.lsu_rom_axi_resp.r.id;
    assign pr_lsu_rom_rlast_o = `SEP_CORE.lsu_rom_axi_resp.r.last;
    // PR-LSU-XBAR: the LSU demux port to the local crossbar.
    assign pr_lsu_xbar_awvalid_o = `SEP_CORE.lsu_xbar_axi_req.aw_valid;
    assign pr_lsu_xbar_awready_o = `SEP_CORE.lsu_xbar_axi_resp.aw_ready;
    assign pr_lsu_xbar_awaddr_o = `SEP_CORE.lsu_xbar_axi_req.aw.addr;
    assign pr_lsu_xbar_awid_o = `SEP_CORE.lsu_xbar_axi_req.aw.id;
    assign pr_lsu_xbar_awlen_o = `SEP_CORE.lsu_xbar_axi_req.aw.len;
    assign pr_lsu_xbar_awsize_o = `SEP_CORE.lsu_xbar_axi_req.aw.size;
    assign pr_lsu_xbar_arvalid_o = `SEP_CORE.lsu_xbar_axi_req.ar_valid;
    assign pr_lsu_xbar_arready_o = `SEP_CORE.lsu_xbar_axi_resp.ar_ready;
    assign pr_lsu_xbar_araddr_o = `SEP_CORE.lsu_xbar_axi_req.ar.addr;
    assign pr_lsu_xbar_arid_o = `SEP_CORE.lsu_xbar_axi_req.ar.id;
    assign pr_lsu_xbar_arlen_o = `SEP_CORE.lsu_xbar_axi_req.ar.len;
    assign pr_lsu_xbar_arsize_o = `SEP_CORE.lsu_xbar_axi_req.ar.size;
    assign pr_lsu_xbar_wvalid_o = `SEP_CORE.lsu_xbar_axi_req.w_valid;
    assign pr_lsu_xbar_wready_o = `SEP_CORE.lsu_xbar_axi_resp.w_ready;
    assign pr_lsu_xbar_wstrb_o = `SEP_CORE.lsu_xbar_axi_req.w.strb;
    assign pr_lsu_xbar_wlast_o = `SEP_CORE.lsu_xbar_axi_req.w.last;
    assign pr_lsu_xbar_bvalid_o = `SEP_CORE.lsu_xbar_axi_resp.b_valid;
    assign pr_lsu_xbar_bready_o = `SEP_CORE.lsu_xbar_axi_req.b_ready;
    assign pr_lsu_xbar_bresp_o = `SEP_CORE.lsu_xbar_axi_resp.b.resp;
    assign pr_lsu_xbar_bid_o = `SEP_CORE.lsu_xbar_axi_resp.b.id;
    assign pr_lsu_xbar_rvalid_o = `SEP_CORE.lsu_xbar_axi_resp.r_valid;
    assign pr_lsu_xbar_rready_o = `SEP_CORE.lsu_xbar_axi_req.r_ready;
    assign pr_lsu_xbar_rresp_o = `SEP_CORE.lsu_xbar_axi_resp.r.resp;
    assign pr_lsu_xbar_rid_o = `SEP_CORE.lsu_xbar_axi_resp.r.id;
    assign pr_lsu_xbar_rlast_o = `SEP_CORE.lsu_xbar_axi_resp.r.last;
    // PR-XBAR-TCM: the crossbar cpu_tcm target (contract name xbar_tcm_req).
    assign pr_xbar_tcm_awvalid_o = `SEP_CORE.cpu_tcm_axi_req.aw_valid;
    assign pr_xbar_tcm_awready_o = `SEP_CORE.cpu_tcm_axi_resp.aw_ready;
    assign pr_xbar_tcm_awaddr_o = `SEP_CORE.cpu_tcm_axi_req.aw.addr;
    assign pr_xbar_tcm_awid_o = `SEP_CORE.cpu_tcm_axi_req.aw.id;
    assign pr_xbar_tcm_awlen_o = `SEP_CORE.cpu_tcm_axi_req.aw.len;
    assign pr_xbar_tcm_awsize_o = `SEP_CORE.cpu_tcm_axi_req.aw.size;
    assign pr_xbar_tcm_arvalid_o = `SEP_CORE.cpu_tcm_axi_req.ar_valid;
    assign pr_xbar_tcm_arready_o = `SEP_CORE.cpu_tcm_axi_resp.ar_ready;
    assign pr_xbar_tcm_araddr_o = `SEP_CORE.cpu_tcm_axi_req.ar.addr;
    assign pr_xbar_tcm_arid_o = `SEP_CORE.cpu_tcm_axi_req.ar.id;
    assign pr_xbar_tcm_arlen_o = `SEP_CORE.cpu_tcm_axi_req.ar.len;
    assign pr_xbar_tcm_arsize_o = `SEP_CORE.cpu_tcm_axi_req.ar.size;
    assign pr_xbar_tcm_wvalid_o = `SEP_CORE.cpu_tcm_axi_req.w_valid;
    assign pr_xbar_tcm_wready_o = `SEP_CORE.cpu_tcm_axi_resp.w_ready;
    assign pr_xbar_tcm_wstrb_o = `SEP_CORE.cpu_tcm_axi_req.w.strb;
    assign pr_xbar_tcm_wlast_o = `SEP_CORE.cpu_tcm_axi_req.w.last;
    assign pr_xbar_tcm_bvalid_o = `SEP_CORE.cpu_tcm_axi_resp.b_valid;
    assign pr_xbar_tcm_bready_o = `SEP_CORE.cpu_tcm_axi_req.b_ready;
    assign pr_xbar_tcm_bresp_o = `SEP_CORE.cpu_tcm_axi_resp.b.resp;
    assign pr_xbar_tcm_bid_o = `SEP_CORE.cpu_tcm_axi_resp.b.id;
    assign pr_xbar_tcm_rvalid_o = `SEP_CORE.cpu_tcm_axi_resp.r_valid;
    assign pr_xbar_tcm_rready_o = `SEP_CORE.cpu_tcm_axi_req.r_ready;
    assign pr_xbar_tcm_rresp_o = `SEP_CORE.cpu_tcm_axi_resp.r.resp;
    assign pr_xbar_tcm_rid_o = `SEP_CORE.cpu_tcm_axi_resp.r.id;
    assign pr_xbar_tcm_rlast_o = `SEP_CORE.cpu_tcm_axi_resp.r.last;
    // PR-DBG-SB: the debug-module system-bus master after its alias remap.
    assign pr_dbg_sb_awvalid_o = `SEP_CORE.dbg_axi_req.aw_valid;
    assign pr_dbg_sb_awready_o = `SEP_CORE.dbg_axi_resp.aw_ready;
    assign pr_dbg_sb_awaddr_o = `SEP_CORE.dbg_axi_req.aw.addr;
    assign pr_dbg_sb_awid_o = `SEP_CORE.dbg_axi_req.aw.id;
    assign pr_dbg_sb_awlen_o = `SEP_CORE.dbg_axi_req.aw.len;
    assign pr_dbg_sb_awsize_o = `SEP_CORE.dbg_axi_req.aw.size;
    assign pr_dbg_sb_awprot_o = `SEP_CORE.dbg_axi_req.aw.prot;
    assign pr_dbg_sb_arvalid_o = `SEP_CORE.dbg_axi_req.ar_valid;
    assign pr_dbg_sb_arready_o = `SEP_CORE.dbg_axi_resp.ar_ready;
    assign pr_dbg_sb_araddr_o = `SEP_CORE.dbg_axi_req.ar.addr;
    assign pr_dbg_sb_arid_o = `SEP_CORE.dbg_axi_req.ar.id;
    assign pr_dbg_sb_arlen_o = `SEP_CORE.dbg_axi_req.ar.len;
    assign pr_dbg_sb_arsize_o = `SEP_CORE.dbg_axi_req.ar.size;
    assign pr_dbg_sb_arprot_o = `SEP_CORE.dbg_axi_req.ar.prot;
    assign pr_dbg_sb_wvalid_o = `SEP_CORE.dbg_axi_req.w_valid;
    assign pr_dbg_sb_wready_o = `SEP_CORE.dbg_axi_resp.w_ready;
    assign pr_dbg_sb_wdata_o = `SEP_CORE.dbg_axi_req.w.data;
    assign pr_dbg_sb_wstrb_o = `SEP_CORE.dbg_axi_req.w.strb;
    assign pr_dbg_sb_wlast_o = `SEP_CORE.dbg_axi_req.w.last;
    assign pr_dbg_sb_bvalid_o = `SEP_CORE.dbg_axi_resp.b_valid;
    assign pr_dbg_sb_bready_o = `SEP_CORE.dbg_axi_req.b_ready;
    assign pr_dbg_sb_bresp_o = `SEP_CORE.dbg_axi_resp.b.resp;
    assign pr_dbg_sb_bid_o = `SEP_CORE.dbg_axi_resp.b.id;
    assign pr_dbg_sb_rvalid_o = `SEP_CORE.dbg_axi_resp.r_valid;
    assign pr_dbg_sb_rready_o = `SEP_CORE.dbg_axi_req.r_ready;
    assign pr_dbg_sb_rdata_o = `SEP_CORE.dbg_axi_resp.r.data;
    assign pr_dbg_sb_rresp_o = `SEP_CORE.dbg_axi_resp.r.resp;
    assign pr_dbg_sb_rid_o = `SEP_CORE.dbg_axi_resp.r.id;
    assign pr_dbg_sb_rlast_o = `SEP_CORE.dbg_axi_resp.r.last;
    // PR-DBG-IN / PR-DBG-OUT: the debug-module system-bus request at the input
    // and output of u_dbg_local_alias_remap. The CPU stub has no debug module.
    // PR-DBG-IN-ATTR: AxBURST, AxLOCK, AxCACHE and AxQOS of the same input request.
`ifndef SEP_CPU_STUB
    assign pr_dbg_in_awvalid_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.aw_valid;
    assign pr_dbg_in_awready_o = `SEP_CORE.u_sep_cpu.dbg_axi_resp_raw.aw_ready;
    assign pr_dbg_in_awaddr_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.aw.addr;
    assign pr_dbg_in_arvalid_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.ar_valid;
    assign pr_dbg_in_arready_o = `SEP_CORE.u_sep_cpu.dbg_axi_resp_raw.ar_ready;
    assign pr_dbg_in_araddr_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.ar.addr;
    assign pr_dbg_out_awvalid_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_o.aw_valid;
    assign pr_dbg_out_awready_o = `SEP_CORE.u_sep_cpu.dbg_axi_resp_i.aw_ready;
    assign pr_dbg_out_awaddr_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_o.aw.addr;
    assign pr_dbg_out_arvalid_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_o.ar_valid;
    assign pr_dbg_out_arready_o = `SEP_CORE.u_sep_cpu.dbg_axi_resp_i.ar_ready;
    assign pr_dbg_out_araddr_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_o.ar.addr;
    assign pr_dbg_in_awburst_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.aw.burst;
    assign pr_dbg_in_awlock_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.aw.lock;
    assign pr_dbg_in_awcache_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.aw.cache;
    assign pr_dbg_in_awqos_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.aw.qos;
    assign pr_dbg_in_arburst_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.ar.burst;
    assign pr_dbg_in_arlock_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.ar.lock;
    assign pr_dbg_in_arcache_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.ar.cache;
    assign pr_dbg_in_arqos_o = `SEP_CORE.u_sep_cpu.dbg_axi_req_raw.ar.qos;
`else
    assign pr_dbg_in_awvalid_o = 1'b0;
    assign pr_dbg_in_awready_o = 1'b0;
    assign pr_dbg_in_awaddr_o = '0;
    assign pr_dbg_in_arvalid_o = 1'b0;
    assign pr_dbg_in_arready_o = 1'b0;
    assign pr_dbg_in_araddr_o = '0;
    assign pr_dbg_out_awvalid_o = 1'b0;
    assign pr_dbg_out_awready_o = 1'b0;
    assign pr_dbg_out_awaddr_o = '0;
    assign pr_dbg_out_arvalid_o = 1'b0;
    assign pr_dbg_out_arready_o = 1'b0;
    assign pr_dbg_out_araddr_o = '0;
    assign pr_dbg_in_awburst_o = '0;
    assign pr_dbg_in_awlock_o = 1'b0;
    assign pr_dbg_in_awcache_o = '0;
    assign pr_dbg_in_awqos_o = '0;
    assign pr_dbg_in_arburst_o = '0;
    assign pr_dbg_in_arlock_o = 1'b0;
    assign pr_dbg_in_arcache_o = '0;
    assign pr_dbg_in_arqos_o = '0;
`endif

    // Read-only XMRs observe the manifest at SRAM word 0 and the decrypted
    // payload at byte offset 0x1000. Firmware owns the SRAM AXI frontdoor during
    // boot, and these memory-array reads sit outside the ready/valid cones.
    assign sram_word0_probe_o = `SEP_IPI.u_sep_sram.gen_ram_inst[0].u_mem.mem['h000][63:0];
`define SRAM_PL(i) \
    assign sram_payload_probe_o[64*(i) +: 64] = \
        `SEP_IPI.u_sep_sram.gen_ram_inst[0].u_mem.mem['h200 + (i)][63:0]
    `SRAM_PL(0); `SRAM_PL(1); `SRAM_PL(2);
    `SRAM_PL(3); `SRAM_PL(4); `SRAM_PL(5);
`undef SRAM_PL

    // Read-only XMRs of Adams Bridge engine state. See the port comments in
    // sep_tb_signal_list.svh.
`ifdef SEP_ABR_EN
    assign abr_mlkem_seed_z_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_top.abr_ctrl_inst.abr_scratch_reg.mlkem_enc.seed_z;
    assign abr_zeroize_ready_probe_o = {
        `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_top.abr_ctrl_inst.abr_ready,
        `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_top.abr_ctrl_inst.zeroize
    };
    assign abr_mldsa_mu_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_top.abr_ctrl_inst.external_mu_reg;
    assign abr_mldsa_ctx_size_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_top.abr_ctrl_inst.ctx_size;
    assign abr_mldsa_ctx_probe_o =
        `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_top.abr_ctrl_inst.ctx_reg;
`else
    assign abr_mlkem_seed_z_probe_o = '0;
    assign abr_zeroize_ready_probe_o = '0;
    assign abr_mldsa_mu_probe_o = '0;
    assign abr_mldsa_ctx_size_probe_o = '0;
    assign abr_mldsa_ctx_probe_o = '0;
`endif

    // Adams Bridge AHB-lite counters on the wrapper bus into abr_top
    // (sep_crypto_abr_wrapper.sv, single slave: hready is hreadyout).
    // abr_ahb_xfer_cnt_q counts the accepted address phases (HTRANS NONSEQ or
    // SEQ with HREADYOUT high), abr_ahb_wait_cnt_q the clocks with HREADYOUT
    // low, abr_ahb_err_cnt_q the clocks with HRESP not 0 (high, X or Z).
    // Monitor-only; 0 in a build without Adams Bridge.
`ifdef SEP_ABR_EN
`define ABR_AHB `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan
    logic [31:0] abr_ahb_xfer_cnt_q, abr_ahb_wait_cnt_q, abr_ahb_err_cnt_q;
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            abr_ahb_xfer_cnt_q <= '0;
            abr_ahb_wait_cnt_q <= '0;
            abr_ahb_err_cnt_q  <= '0;
        end else begin
            if (`ABR_AHB.ab_htrans[1] && `ABR_AHB.ab_hreadyout)
                abr_ahb_xfer_cnt_q <= abr_ahb_xfer_cnt_q + 32'd1;
            if (!`ABR_AHB.ab_hreadyout) abr_ahb_wait_cnt_q <= abr_ahb_wait_cnt_q + 32'd1;
            if (`ABR_AHB.ab_hresp !== 1'b0) abr_ahb_err_cnt_q <= abr_ahb_err_cnt_q + 32'd1;
        end
    end
`undef ABR_AHB
    assign abr_ahb_xfer_count_o = abr_ahb_xfer_cnt_q;
    assign abr_ahb_wait_count_o = abr_ahb_wait_cnt_q;
    assign abr_ahb_err_count_o  = abr_ahb_err_cnt_q;
`else
    assign abr_ahb_xfer_count_o = '0;
    assign abr_ahb_wait_count_o = '0;
    assign abr_ahb_err_count_o  = '0;
`endif

    // AES masking parameters of the OpenTitan AES core in aes_wrapper.sv:
    // {SecAllowForcingMasks, SecMasking}, read as hierarchical parameters. The
    // VCS build drives the port; the Verilator build ties it to 0, so a reader
    // runs on VCS.
`ifndef VERILATOR
    assign aes_sec_params_o = {
        1'(`SEP_CORE.u_sep_crypto.u_aes_wrapper_s3c_scan.u_tt_aes.SecAllowForcingMasks),
        1'(`SEP_CORE.u_sep_crypto.u_aes_wrapper_s3c_scan.u_tt_aes.SecMasking)
    };
`else
    assign aes_sec_params_o = '0;
`endif

    // CSRNG gate inputs at the DRBG instance in sep_trng.sv: the OTP enable of
    // the software application read (MuBi8) and the lifecycle hardware-debug
    // enable (lc_tx_t). Monitor-only.
    assign csrng_sw_app_read_en_o =
        8'(`SEP_CORE.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.otp_en_csrng_sw_app_read_i);
    assign csrng_lc_hw_debug_en_o =
        4'(`SEP_CORE.u_sep_crypto.u_sep_trng.u_drbg_s3c_scan.lc_hw_debug_en_i);

    // ------------------------------------------------------------------
    // Warm-reset handler seed: +sep_cold_scratch7=<hex32>
    // ------------------------------------------------------------------
    // A one-shot deposit seeds COLD Scratch 7 after both resets release and
    // before the CPU fetches. The CPU owns the system-CSR AXI frontdoor during
    // firmware boot, so the testbench cannot perform this timed write through an
    // independent master. The leaf storage sits outside the AXI ready/valid
    // combinational cones. A deposit allows later ROM writes to remain visible.
    //
    // The two simulators need different deposit mechanics on this leaf, and
    // neither mechanism compiles on the other tool:
    //
    //  * VCS rejects a procedural assignment here (Error-[ICPD]): the field
    //    storage is written by an always_ff in sep_scratch_reg.sv, and the LRM
    //    allows such a variable only one procedural driver. A force is not a
    //    procedural driver, so VCS takes the force. That always_ff writes the
    //    field only on reset or a decoded software write, so the value stands
    //    after release until ROM writes it.
    //  * Verilator cannot force an element of an unpacked array member
    //    (V3Force "opaque force path selector ARRAYSEL"), and the failure lands
    //    on the SCRATCH_COLD probe assigns above, not on the force itself. It
    //    does not implement the single-driver rule, so the assignment stands.
    logic [31:0] cold_scratch7_seed;
    initial begin : cold_scratch7_seed_deposit
        if ($value$plusargs("sep_cold_scratch7=%h", cold_scratch7_seed)) begin
            wait (rst_ni === 1'b1);
            wait (sep_cpu_reset_n_o === 1'b1);
            repeat (4) @(posedge clk_i);
`ifdef VERILATOR
            `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr
                .u_sep_scratch_reg_cold.field_storage.SCRATCH[7].data.value = cold_scratch7_seed;
`else
            force `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr
                .u_sep_scratch_reg_cold.field_storage.SCRATCH[7].data.value = cold_scratch7_seed;
            @(posedge clk_i);
            release `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr
                .u_sep_scratch_reg_cold.field_storage.SCRATCH[7].data.value;
`endif
            $display("[tb] cold_scratch[7] seeded 0x%08x (+sep_cold_scratch7)",
                     cold_scratch7_seed);
        end
    end

    // Runtime warm-handler deposit: the same leaf and per-tool mechanics as
    // cold_scratch7_seed_deposit, so a leaf can arm the slot after the ROM has
    // started and then raise a second CPU reset. Handshake order:
    //   1. cocotb drives runtime_cold_scratch7_wdata_i, then raises _we_i.
    //   2. tb writes the value into COLD Scratch 7.
    //   3. tb raises _ack_o; the slot already holds the value.
    //   4. cocotb drops _we_i; tb drops _ack_o.
    logic [31:0] runtime_cold_scratch7_q;
    initial begin : runtime_cold_scratch7_deposit
        runtime_cold_scratch7_ack_o = 1'b0;
        forever begin
            @(posedge runtime_cold_scratch7_we_i);
            if (runtime_cold_scratch7_we_i === 1'b1) begin
                runtime_cold_scratch7_q = runtime_cold_scratch7_wdata_i;
`ifdef VERILATOR
                `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr
                    .u_sep_scratch_reg_cold.field_storage.SCRATCH[7].data.value =
                    runtime_cold_scratch7_q;
`else
                force `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr
                    .u_sep_scratch_reg_cold.field_storage.SCRATCH[7].data.value =
                    runtime_cold_scratch7_q;
                @(posedge clk_i);
                release `SEP_CORE.u_sep_system_peripherals.u_sep_system_csr
                    .u_sep_scratch_reg_cold.field_storage.SCRATCH[7].data.value;
`endif
                $display("%0t: [tb] cold_scratch[7] = 0x%08x (runtime_cold_scratch7_we_i)",
                         $time, runtime_cold_scratch7_q);
                runtime_cold_scratch7_ack_o = 1'b1;
                wait (runtime_cold_scratch7_we_i !== 1'b1);
                runtime_cold_scratch7_ack_o = 1'b0;
            end
        end
    end

    // ------------------------------------------------------------------
    // KM VUART_STATUS.PRINT_ENABLE drive.
    // ------------------------------------------------------------------
    // km_csr.rdl gives PRINT_ENABLE as "Set by testbench" (sw = r, hw = w, no
    // storage), and km_csr.sv leaves its hwif_in input without an RTL driver.
    // The bench drives it for the whole run: 1 with +VUART_PRINT, else 0.
`define KM_PRINT_ENABLE \
    `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_kmcsr.hwif_in.VUART_STATUS.print_enable.next
    logic vuart_print_q;
    initial begin : vuart_print_enable_drive
        vuart_print_q = $test$plusargs("VUART_PRINT") != 0;
`ifdef VERILATOR
        `KM_PRINT_ENABLE = vuart_print_q;
`else
        force `KM_PRINT_ENABLE = vuart_print_q;
`endif
    end
`undef KM_PRINT_ENABLE

    // ------------------------------------------------------------------
    // LC differential-integrity error inject.
    // ------------------------------------------------------------------
    // No legal OTP image can present a broken {~raw, raw} LC_STATE pair: the
    // sense FSM regenerates the pair from the raw nibble. The specification's
    // fail-closed feat_ctrl=0 path therefore has no frontdoor stimulus.
    // While lc_sigint_inject_i=1, force the LCC decoder input to its source
    // value with each pair that lc_sigint_pair_mask_i selects broken: both
    // rails at lc_sigint_bad_value_i, so prim_diff_decode_multi asserts sigint
    // (XNOR of equal rails). Pair i is {data_i[LcStateBitWidth+i], data_i[i]}.
    // A mask of 0, or one with an X or Z bit, selects every pair, and a bad
    // value other than 1 is 0, so with both inputs at 0 or undriven every rail
    // is 0. The software-visible LC_STATE shadow is not touched -- only the
    // decoder input -- so the stitch test can still value-check the legal
    // pair. Re-issue every clock (Verilator snapshots a force RHS). Release
    // when the port drops so the legal pair returns. Default 0; outside AXI
    // cones.
`define LCC_INST `SEP_CORE.u_sep_crypto.u_sep_lifecycle_ctrl
    localparam int unsigned LcPairs = sep_pkg::LcStateBitWidth;
    wire [LcPairs-1:0] lc_sigint_pairs =
        ($isunknown(lc_sigint_pair_mask_i) || (lc_sigint_pair_mask_i == '0)) ?
        '1 : lc_sigint_pair_mask_i;
    wire [2*LcPairs-1:0] lc_sigint_rails = {2{lc_sigint_pairs}};
    wire [2*LcPairs-1:0] lc_sigint_bad = {(2*LcPairs){lc_sigint_bad_value_i === 1'b1}};
    wire [2*LcPairs-1:0] lc_sigint_src =
        `LCC_INST.shadow_regs_i.fields.lc_state.lc_state[2*LcPairs-1:0];
    always @(posedge clk_i) begin
        if (lc_sigint_inject_i === 1'b1) begin
            force `LCC_INST.u_lc_state_dec.data_i =
                (lc_sigint_src & ~lc_sigint_rails) | (lc_sigint_bad & lc_sigint_rails);
        end else begin
            release `LCC_INST.u_lc_state_dec.data_i;
        end
    end
    assign lc_dec_data_probe_o = `LCC_INST.u_lc_state_dec.data_i;

    // ------------------------------------------------------------------
    // Lifecycle controller register write tap.
    // ------------------------------------------------------------------
    // FEAT_CTRL is read-only (sep_lifecycle_ctrl.rdl, sw = r), so no readback
    // shows that a write to it reached the register block. These taps count
    // the write-address handshakes at the AXI-Lite port of the register block
    // and keep the register offset of the last one and the data of the last
    // write-data handshake. They read the request and ready nets and drive
    // nothing.
    logic [15:0] lcc_wr_count_q = '0;
    logic [4:0]  lcc_wr_addr_q = '0;
    logic [63:0] lcc_wr_data_q = '0;
    always @(posedge `LCC_INST.clk_i) begin
        if ((`LCC_INST.lifecycle_axil_req.aw_valid === 1'b1) &&
            (`LCC_INST.lifecycle_axil_resp.aw_ready === 1'b1)) begin
            lcc_wr_count_q <= lcc_wr_count_q + 16'd1;
            lcc_wr_addr_q  <= `LCC_INST.lifecycle_axil_req.aw.addr[4:0];
        end
        if ((`LCC_INST.lifecycle_axil_req.w_valid === 1'b1) &&
            (`LCC_INST.lifecycle_axil_resp.w_ready === 1'b1)) begin
            lcc_wr_data_q <= `LCC_INST.lifecycle_axil_req.w.data;
        end
    end
    assign lcc_wr_count_probe_o = lcc_wr_count_q;
    assign lcc_wr_addr_probe_o  = lcc_wr_addr_q;
    assign lcc_wr_data_probe_o  = lcc_wr_data_q;
`undef LCC_INST

    // ------------------------------------------------------------------
    // Token-comparator redundancy fault inject.
    // ------------------------------------------------------------------
    // The three digest comparators see the same inputs. A legal token write
    // can only produce a unanimous legal pair (match or mismatch). Collapse
    // and two-instance disagreement have no frontdoor. Common-mode invert
    // of every instance is the documented coverage hole: the detector does
    // not fire when all three flip the same way. Force the gated instance
    // rails of the selected token wrapper; TOKEN_MATCH_FAULT and the
    // match-status CSR stay frontdoor-read. Default 0; released after the
    // check; outside the AXI ready/valid cones. Re-issue every clock
    // (Verilator snapshots a force RHS).
`define TOKEN_PROC \
    `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller \
        .gen_mmr_reg.u_efuse_token_processing
`define CMP_SIP  `TOKEN_PROC.u_triple_redundant_comparator_rma_sip_token
`define CMP_CHIP `TOKEN_PROC.u_triple_redundant_comparator_rma_chiplet_token
`define CMP_SEC  `TOKEN_PROC.u_triple_redundant_comparator_sec_disable_token
`define DIGEST_SIP `TOKEN_PROC.u_sha256_rma_sip_token
    // token_cmp_fault_copy_i picks the copy k of a collapse or disagree
    // pattern as a one-hot bit: copy 0 when the select is 0, undriven or
    // unknown, copy 1 for 2'b01, copy 2 for 2'b10. 2'b11 forces nothing. At
    // copy 0 the two patterns force 110/000 and 110/001. The common-mode and
    // all-copies collapse patterns ignore the select. An all-copies collapse
    // (3'b101 both rails 0, 3'b110 both rails 1) leaves the three copies in
    // agreement, so only the collapsed-pair detector can raise the fault.
    logic [2:0] token_cmp_copy_bit;
    logic       token_cmp_copy_ok;
    always_comb begin
        token_cmp_copy_bit = 3'b001;
        token_cmp_copy_ok = 1'b1;
        if (token_cmp_fault_copy_i === 2'b01) begin
            token_cmp_copy_bit = 3'b010;
        end else if (token_cmp_fault_copy_i === 2'b10) begin
            token_cmp_copy_bit = 3'b100;
        end else if (token_cmp_fault_copy_i === 2'b11) begin
            token_cmp_copy_ok = 1'b0;
        end
    end
    logic [2:0] token_cmp_force_p, token_cmp_force_n;
    logic       token_cmp_do_force;
    always_comb begin
        token_cmp_force_p = 3'b000;
        token_cmp_force_n = 3'b000;
        token_cmp_do_force = 1'b0;
        if (token_cmp_fault_inject_i === 3'b001) begin
            token_cmp_force_p = 3'b111 & ~token_cmp_copy_bit;
            token_cmp_force_n = 3'b000;
            token_cmp_do_force = token_cmp_copy_ok;
        end else if (token_cmp_fault_inject_i === 3'b010) begin
            token_cmp_force_p = 3'b111 & ~token_cmp_copy_bit;
            token_cmp_force_n = token_cmp_copy_bit;
            token_cmp_do_force = token_cmp_copy_ok;
        end else if (token_cmp_fault_inject_i === 3'b011) begin
            token_cmp_force_p = 3'b000;
            token_cmp_force_n = 3'b111;
            token_cmp_do_force = 1'b1;
        end else if (token_cmp_fault_inject_i === 3'b100) begin
            token_cmp_force_p = 3'b111;
            token_cmp_force_n = 3'b000;
            token_cmp_do_force = 1'b1;
        end else if (token_cmp_fault_inject_i === 3'b101) begin
            token_cmp_force_p = 3'b000;
            token_cmp_force_n = 3'b000;
            token_cmp_do_force = 1'b1;
        end else if (token_cmp_fault_inject_i === 3'b110) begin
            token_cmp_force_p = 3'b111;
            token_cmp_force_n = 3'b111;
            token_cmp_do_force = 1'b1;
        end
    end
    // The forces and releases run on the falling edge of clk_i. Every DUT flop
    // samples on the rising edge, and match_p and match_n are separate forced
    // variables, so a change of both rails at one edge passes through a mixed
    // state. On the rising edge the sticky TOKEN_MATCH_FAULT flop can sample
    // that collapsed pair. Half a clock later both rails have their final
    // value at the next rising edge, so only the injected pattern itself
    // reaches a DUT flop.
    // Drain clock: on the first falling edge after the inject drops, the rails
    // of the comparator that was forced are forced to the value of their own
    // driver ({3{compute_comparison_vld_i}} & match_*_raw), and released on
    // the next falling edge. A Verilator release of a variable keeps the forced
    // value until the driver changes, and match_p and match_n change on
    // different driver inputs, so a release straight from an injected pattern
    // can leave one rail at the injected value. With the drain the value kept
    // at the release is the driver value. A cell releases the inject (select
    // 0, pattern off) before it selects another comparator. No declaration
    // initializers (see the SMC fuse-sense note): the first falling edge sets
    // both variables, and until then the X drain flag selects the release arm.
    logic       token_cmp_drain_q;
    logic [1:0] token_cmp_drain_sel_q;
    always @(negedge clk_i) begin
        if (token_cmp_do_force && token_cmp_fault_sel_i === 2'b00) begin
            force `CMP_SIP.match_p = token_cmp_force_p;
            force `CMP_SIP.match_n = token_cmp_force_n;
            release `CMP_CHIP.match_p;
            release `CMP_CHIP.match_n;
            release `CMP_SEC.match_p;
            release `CMP_SEC.match_n;
        end else if (token_cmp_do_force && token_cmp_fault_sel_i === 2'b01) begin
            release `CMP_SIP.match_p;
            release `CMP_SIP.match_n;
            force `CMP_CHIP.match_p = token_cmp_force_p;
            force `CMP_CHIP.match_n = token_cmp_force_n;
            release `CMP_SEC.match_p;
            release `CMP_SEC.match_n;
        end else if (token_cmp_do_force && token_cmp_fault_sel_i === 2'b10) begin
            release `CMP_SIP.match_p;
            release `CMP_SIP.match_n;
            release `CMP_CHIP.match_p;
            release `CMP_CHIP.match_n;
            force `CMP_SEC.match_p = token_cmp_force_p;
            force `CMP_SEC.match_n = token_cmp_force_n;
        end else if (token_cmp_drain_q && token_cmp_drain_sel_q == 2'b00) begin
            force `CMP_SIP.match_p = {3{`CMP_SIP.compute_comparison_vld_i}} & `CMP_SIP.match_p_raw;
            force `CMP_SIP.match_n = {3{`CMP_SIP.compute_comparison_vld_i}} & `CMP_SIP.match_n_raw;
        end else if (token_cmp_drain_q && token_cmp_drain_sel_q == 2'b01) begin
            force `CMP_CHIP.match_p =
                {3{`CMP_CHIP.compute_comparison_vld_i}} & `CMP_CHIP.match_p_raw;
            force `CMP_CHIP.match_n =
                {3{`CMP_CHIP.compute_comparison_vld_i}} & `CMP_CHIP.match_n_raw;
        end else if (token_cmp_drain_q && token_cmp_drain_sel_q == 2'b10) begin
            force `CMP_SEC.match_p = {3{`CMP_SEC.compute_comparison_vld_i}} & `CMP_SEC.match_p_raw;
            force `CMP_SEC.match_n = {3{`CMP_SEC.compute_comparison_vld_i}} & `CMP_SEC.match_n_raw;
        end else begin
            release `CMP_SIP.match_p;
            release `CMP_SIP.match_n;
            release `CMP_CHIP.match_p;
            release `CMP_CHIP.match_n;
            release `CMP_SEC.match_p;
            release `CMP_SEC.match_n;
        end
        token_cmp_drain_q <= token_cmp_do_force && (token_cmp_fault_sel_i !== 2'b11);
        token_cmp_drain_sel_q <= token_cmp_fault_sel_i;
    end
    // The production DFT input is tied low at this TB boundary. Use the same
    // clock-reissued force/release convention as the comparator hook above to
    // reach the digest latch's scan-freeze gate. Token commands and
    // digest capture remain frontdoor; only this otherwise unreachable input
    // is forced.
    assign token_digest_sticky_o = `DIGEST_SIP.sha_digest_sticky_n0_scan;
    assign token_digest_valid_o = `DIGEST_SIP.digest_vld_sticky_n0_scan;
    assign token_digest_test_en_o = `DIGEST_SIP.test_en_i;
    assign token_digest_latch_en_pre_o = `DIGEST_SIP.digest_latch_en_pre;
    assign token_digest_valid_en_pre_o = `DIGEST_SIP.vld_latch_en_pre;
    assign token_digest_latch_en_o = `DIGEST_SIP.digest_latch_en;
    assign token_digest_valid_en_o = `DIGEST_SIP.vld_latch_en;
    always @(posedge clk_i) begin
        if (token_digest_test_en_inject_i === 1'b1) begin
            force `DIGEST_SIP.test_en_i = 1'b1;
        end else begin
            release `DIGEST_SIP.test_en_i;
        end
    end
    // Gated comparator rails after the force point above (read-only): bit
    // 3c+k is copy k of channel c, 0 RMA_SIP, 1 RMA_CHIPLET, 2 SEC_DIS.
    assign token_cmp_match_p_o = {`CMP_SEC.match_p, `CMP_CHIP.match_p, `CMP_SIP.match_p};
    assign token_cmp_match_n_o = {`CMP_SEC.match_n, `CMP_CHIP.match_n, `CMP_SIP.match_n};
    // The 24 token word registers (read-only). They have no reset.
    assign token_sip_words_o = `TOKEN_PROC.sip_rma_token_raw_n0_scan;
    assign token_chiplet_words_o = `TOKEN_PROC.chiplet_rma_token_raw_n0_scan;
    assign token_sdis_words_o = `TOKEN_PROC.sec_disable_token_raw_n0_scan;
    // Retained digest latches of RMA_CHIPLET and SEC_DIS: read-only probes and
    // the test-enable inject of each latch. Same clock-reissued force/release
    // convention as the RMA_SIP inject above; the production DFT input is tied
    // low, so the freeze has no frontdoor. Token commands, digest capture and
    // the match registers stay frontdoor. Default 0.
`define DIGEST_CHIP `TOKEN_PROC.u_sha256_rma_chiplet_token
`define DIGEST_SEC  `TOKEN_PROC.u_sha256_sec_disable_token
    assign token_digest_chiplet_sticky_o = `DIGEST_CHIP.sha_digest_sticky_n0_scan;
    assign token_digest_chiplet_valid_o = `DIGEST_CHIP.digest_vld_sticky_n0_scan;
    assign token_digest_chiplet_test_en_o = `DIGEST_CHIP.test_en_i;
    assign token_digest_sdis_sticky_o = `DIGEST_SEC.sha_digest_sticky_n0_scan;
    assign token_digest_sdis_valid_o = `DIGEST_SEC.digest_vld_sticky_n0_scan;
    assign token_digest_sdis_test_en_o = `DIGEST_SEC.test_en_i;
    always @(posedge clk_i) begin
        if (token_digest_chiplet_test_en_inject_i === 1'b1) begin
            force `DIGEST_CHIP.test_en_i = 1'b1;
        end else begin
            release `DIGEST_CHIP.test_en_i;
        end
        if (token_digest_sdis_test_en_inject_i === 1'b1) begin
            force `DIGEST_SEC.test_en_i = 1'b1;
        end else begin
            release `DIGEST_SEC.test_en_i;
        end
    end
`undef DIGEST_CHIP
`undef DIGEST_SEC
    // ------------------------------------------------------------------
    // eFuse read/program FSM fail-closed probes and one-cycle illegal-state
    // inject. Same clock-reissued force/release convention as the digest hook
    // above.
    // ------------------------------------------------------------------
`define EFUSE_CTRL `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller
`define EFUSE_RD `EFUSE_CTRL.u_efuse_read_interface
`define EFUSE_PG `EFUSE_CTRL.u_efuse_program_interface
    assign efuse_read_state_o = `EFUSE_RD.read_state_q;
    assign efuse_program_state_o = `EFUSE_PG.program_state_q;
    assign efuse_read_error_o = `EFUSE_RD.read_error_o;
    assign efuse_read_done_o = `EFUSE_RD.read_done_o;
    assign efuse_read_busy_o = `EFUSE_RD.read_busy_o;
    assign efuse_read_back_data_o = `EFUSE_RD.read_back_data_o;
    assign efuse_read_cmd_req_valid_o = `EFUSE_RD.fuse_command_req_o.valid;
    assign efuse_program_cmd_req_valid_o = `EFUSE_PG.fuse_command_req_o.valid;
    assign efuse_program_error_o = `EFUSE_PG.program_error_o;
    assign efuse_program_done_o = `EFUSE_PG.program_done_o;
    assign efuse_program_busy_o = `EFUSE_PG.program_busy_o;
    assign efuse_program_read_back_data_o = `EFUSE_PG.program_read_back_data_o;
    // ------------------------------------------------------------------
    // The sense and frontdoor paths present only the idle and waiting encodings
    // of these two FSMs, so the recovery from the two other codes has no
    // frontdoor stimulus. Scope: the two state registers named below, for one cycle at
    // a time. Seeing the injected encoding on *_state_o confirms the force
    // landed; it is not fail-closed evidence. The owner grades the error
    // output, the status and done fields, the read-back data register and the
    // bank request after each release; the recovered encoding, the in-flight
    // command withdraw and the busy output on the release edge are logged,
    // not graded. The test injects the two codes that *_state_o does not show
    // during its frontdoor controls; no encoding is fixed here. Owner:
    // sep_efuse_illegal_state_fail_closed_test.
    //
    // The registers are enum-typed and the injected encodings are not members
    // of those enums, which is the property under test; ENUMVALUE is waived
    // for these two forces only.
    /* verilator lint_off ENUMVALUE */
    always @(posedge clk_i) begin
        if (efuse_read_state_inject_en_i === 1'b1) begin
            force `EFUSE_RD.read_state_q = efuse_read_state_inject_i;
        end else begin
            release `EFUSE_RD.read_state_q;
        end
        if (efuse_program_state_inject_en_i === 1'b1) begin
            force `EFUSE_PG.program_state_q = efuse_program_state_inject_i;
        end else begin
            release `EFUSE_PG.program_state_q;
        end
    end
    /* verilator lint_on ENUMVALUE */

    // ------------------------------------------------------------------
    // eFuse guard sensed RMA SiP pair inject.
    // ------------------------------------------------------------------
    // The shadow logic always loads sensed_rma_sip_diff as an encoder output
    // pair, so the guard never sees a broken pair from a frontdoor. While
    // efuse_rma_sip_inject_i is 1, the guard input sensed_rma_sip_diff_i is forced to
    // efuse_rma_sip_inject_val_i. The LC_STATE shadow and the LCC decoder read
    // their own copy and are not forced. Re-issued every clock for Verilator,
    // released when the input drops. No force unless the input is 1 (=== 1'b1);
    // an undriven or X input forces nothing.
`define EFUSE_GUARD `EFUSE_CTRL.u_efuse_guard
    always @(negedge clk_i) begin
        if (efuse_rma_sip_inject_i === 1'b1)
            force `EFUSE_GUARD.sensed_rma_sip_diff_i = efuse_rma_sip_inject_val_i;
        else
            release `EFUSE_GUARD.sensed_rma_sip_diff_i;
    end
    assign efuse_rma_sip_dec_o = {`EFUSE_GUARD.sensed_rma_sip_diff_i,
                                  `EFUSE_GUARD.sensed_rma_sip_level,
                                  `EFUSE_GUARD.sensed_rma_sip_sigint};
`undef EFUSE_GUARD

    // ------------------------------------------------------------------
    // eFuse and lifecycle observation taps (read-only, no force).
    // ------------------------------------------------------------------
    // The post-guard fuse command at the sep output efuse_shim_command_req_o.
    // The request valids of the read and program interfaces above sit before
    // the guard and cannot show a refusal.
    assign efuse_shim_cmd_valid_o = `SEP_CORE.efuse_shim_command_req_o.valid;
    assign efuse_shim_cmd_command_o = `SEP_CORE.efuse_shim_command_req_o.command;
    assign efuse_shim_cmd_address_o = `SEP_CORE.efuse_shim_command_req_o.address;
    assign efuse_shim_cmd_len_o = `SEP_CORE.efuse_shim_command_req_o.read_word_count;
    // The shim response at the sep input efuse_shim_command_resp_i: valid, status
    // and data, after the sense-status inject.
    assign efuse_shim_resp_valid_o = `SEP_CORE.efuse_shim_command_resp_i.valid;
    assign efuse_shim_resp_status_o = `SEP_CORE.efuse_shim_command_resp_i.status;
    assign efuse_shim_resp_data_o = `SEP_CORE.efuse_shim_command_resp_i.data;
    // The response valid at the sensing FSM input and fuse_sense_done_o at its
    // output, the two ports of efuse_shadow_regs that the sensing timing of
    // doc/otp_fuse_controller.adoc names.
    assign efuse_shadow_resp_valid_o = `EFUSE_CTRL.u_efuse_shadow_regs.fuse_command_resp_i.valid;
    assign efuse_shadow_sense_done_o = `EFUSE_CTRL.u_efuse_shadow_regs.fuse_sense_done_o;
    // The registered APB response of the shadow map (efuse_shadow_regs apb_resp_q):
    // pready and pslverr. rst_ni clears the register asynchronously.
    assign efuse_shadow_apb_pready_o = `EFUSE_CTRL.u_efuse_shadow_regs.apb_resp_q.pready;
    assign efuse_shadow_apb_pslverr_o = `EFUSE_CTRL.u_efuse_shadow_regs.apb_resp_q.pslverr;
    // The program-fail drop of the bank model: prog_fail_act is high for the
    // one APB setup clock of a bank write whose data the model zeroes, with
    // the paddr of that write. prog_fail_act has no reset of its own; the
    // drop count re-arms on every rst_ni.
    assign efuse_bank_prog_drop_o = `SEP_IPI.u_efuse_bank_model.prog_fail_act;
    assign efuse_bank_prog_drop_paddr_o = `SEP_IPI.u_efuse_bank_model.apb_req_i.paddr;
    // The APB select of the shim request to the bank model (efuse_model_otp_req in
    // sep_ip_integration): a request that the guard blocks starts no bank access.
    assign efuse_bank_psel_o = `SEP_IPI.efuse_model_otp_req.psel;
    // The 256 bank words that SEP reaches: the bank model decodes paddr[9:0],
    // so words 256..1023 of its register block are unreachable. One assign per
    // word.
    for (genvar g = 0; g < sep_efuse_pkg::NumFuseWords; g++) begin : gen_otp_bank_probe
        assign otp_bank_probe_o[g] =
            `SEP_IPI.u_efuse_bank_model.u_efuse_bank_reg.field_storage.EFUSE_BANK_REG[g].dout.value;
    end
    // Integrity-error flag of the JTAG lifecycle filter decoder.
`define JTAG_LC_DEC `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper.u_lc_state_jtag_dec
    assign jtag_filter_lc_sigint_err_probe_o = `JTAG_LC_DEC.sigint_o;
    // The sep input jtag_id_i as the DUT receives it.
    assign jtag_id_probe_o = `SEP_CORE.jtag_id_i;
    // The sep input jtag_trst_ni as the DUT receives it.
    assign jtag_trst_probe_o = `SEP_CORE.jtag_trst_ni;

    // ------------------------------------------------------------------
    // JTAG lifecycle filter integrity inject.
    // ------------------------------------------------------------------
    // No legal OTP image presents a broken {~raw, raw} LC_STATE pair to the
    // JTAG lifecycle filter, so its fail-closed path has no frontdoor. When
    // jtag_filter_lc_sigint_inject_i=1, force both rails of the byte at the
    // filter decoder input to 0. The input is connected to an expression of
    // the shadow, so the LC_STATE shadow and the lifecycle controller decoder
    // (lc_sigint_inject_i) are not forced. Re-issue every clock (Verilator
    // snapshots a force RHS); release when the input drops. Default 0.
    always @(posedge clk_i) begin
        if (jtag_filter_lc_sigint_inject_i === 1'b1) begin
            force `JTAG_LC_DEC.data_i = '0;
        end else begin
            release `JTAG_LC_DEC.data_i;
        end
    end
`undef JTAG_LC_DEC

    // ------------------------------------------------------------------
    // eFuse sense status inject.
    // ------------------------------------------------------------------
    // A healthy bank never returns an APB error, so the sense status path has
    // no frontdoor. While efuse_sense_status_inject_i=1, during fuse sense only
    // (fuse_sense_done low), with a READ command at the post-guard port, the
    // bank model APB response to the word efuse_sense_status_word_i carries
    // pslverr=1 at the shim, and the shim copies it to the status bit of that
    // sense response.
    // The force target is the shim's read-path copy of the bank response
    // (u_efuse_interface_shim.apb_fuse_bank_resp_r, the efuse_model_otp_resp_i
    // input routed by the READ command). It is a variable of an always_comb
    // block that also drives the APB request, so the block runs again on the
    // next request change and the released pslverr takes the bank value again
    // at that change; the shim reads that copy only in ST_READ_WAIT, after a new
    // request. The bank pslverr itself has a constant driver, so a
    // released force there would keep the value 1 (Verilator release of a
    // variable) and fail every later sense word, also after rst_ni.
    // The sense streams words 0..255 from bit address 0 and the shim reads
    // byte address (bit address >> 3), so word w has paddr[9:2] == w. Program
    // read-back uses another command and frontdoor reads run after sense done,
    // so neither matches. prdata and pready are not forced. The gate is
    // evaluated at the clock edge that starts the APB access phase (psel high,
    // penable not yet high), so the force covers the whole access phase.
    // Re-issued every clock and released when the gate drops. Default 0.
    //
    // Three post-sense modes use the same word select and the same gate
    // timing, each only after sense done (fuse_sense_done high):
    // - efuse_status_inject_read_i=1: a frontdoor READ of the word; force
    //   target apb_fuse_bank_resp_r.pslverr, as above.
    // - efuse_status_inject_write_i=1: the bank write (pwrite=1) of a PROGRAM
    //   command to the word; force target apb_fuse_bank_resp_w.pslverr, the
    //   write-phase copy that the shim keeps for the program response.
    // - efuse_status_inject_readback_i=1: the bank read-back (pwrite=0) of a
    //   PROGRAM command to the word; force target
    //   apb_fuse_bank_resp_w_readback.pslverr.
    // apb_fuse_bank_resp_w and apb_fuse_bank_resp_w_readback are variables of
    // the same always_comb block as apb_fuse_bank_resp_r, so the release
    // argument above holds for them. The sense-time term is independent of
    // these inputs. Each mode input defaults to 0.
`define EFUSE_OTP_REQ  `SEP_IPI.efuse_model_otp_req
`define EFUSE_SHIM     `SEP_IPI.u_efuse_interface_shim
`define EFUSE_SHIM_CMD `SEP_CORE.efuse_shim_command_req_o
    wire efuse_status_word_sel =
        (`EFUSE_SHIM_CMD.valid === 1'b1) &&
        (`EFUSE_OTP_REQ.psel === 1'b1) &&
        (`EFUSE_OTP_REQ.paddr[9:2] === efuse_sense_status_word_i);
    wire efuse_sense_status_hit =
        (efuse_sense_status_inject_i === 1'b1) &&
        (`EFUSE_CTRL.fuse_sense_done === 1'b0) &&
        (`EFUSE_SHIM_CMD.command === efuse_pkg::FUSE_COMMAND_READ) &&
        efuse_status_word_sel;
    wire efuse_status_read_hit =
        (efuse_status_inject_read_i === 1'b1) &&
        (`EFUSE_CTRL.fuse_sense_done === 1'b1) &&
        (`EFUSE_SHIM_CMD.command === efuse_pkg::FUSE_COMMAND_READ) &&
        efuse_status_word_sel;
    wire efuse_status_write_hit =
        (efuse_status_inject_write_i === 1'b1) &&
        (`EFUSE_CTRL.fuse_sense_done === 1'b1) &&
        (`EFUSE_SHIM_CMD.command === efuse_pkg::FUSE_COMMAND_PROGRAM) &&
        (`EFUSE_OTP_REQ.pwrite === 1'b1) &&
        efuse_status_word_sel;
    wire efuse_status_readback_hit =
        (efuse_status_inject_readback_i === 1'b1) &&
        (`EFUSE_CTRL.fuse_sense_done === 1'b1) &&
        (`EFUSE_SHIM_CMD.command === efuse_pkg::FUSE_COMMAND_PROGRAM) &&
        (`EFUSE_OTP_REQ.pwrite === 1'b0) &&
        efuse_status_word_sel;
    always @(posedge clk_i) begin
        if (efuse_sense_status_hit || efuse_status_read_hit) begin
            force `EFUSE_SHIM.apb_fuse_bank_resp_r.pslverr = 1'b1;
        end else begin
            release `EFUSE_SHIM.apb_fuse_bank_resp_r.pslverr;
        end
    end
    always @(posedge clk_i) begin
        if (efuse_status_write_hit) begin
            force `EFUSE_SHIM.apb_fuse_bank_resp_w.pslverr = 1'b1;
        end else begin
            release `EFUSE_SHIM.apb_fuse_bank_resp_w.pslverr;
        end
    end
    always @(posedge clk_i) begin
        if (efuse_status_readback_hit) begin
            force `EFUSE_SHIM.apb_fuse_bank_resp_w_readback.pslverr = 1'b1;
        end else begin
            release `EFUSE_SHIM.apb_fuse_bank_resp_w_readback.pslverr;
        end
    end
`undef EFUSE_OTP_REQ
`undef EFUSE_SHIM
`undef EFUSE_SHIM_CMD

    // ------------------------------------------------------------------
    // eFuse shim response hold.
    // ------------------------------------------------------------------
    // A healthy shim always answers, so a late program response has no
    // frontdoor. While efuse_shim_resp_hold_i=1 and a PROGRAM command is at
    // the post-guard port, the valid of the shim response at the sep input efuse_shim_command_resp_i (the
    // sep_wrapper net efuse_shim_command_resp) is forced to 0. A READ command
    // never matches, so sense and read responses are not held. While held
    // the shim repeats the program of the same bit. With the program timeout
    // disabled the request stays valid, and the first response after the
    // release completes it. At a program timeout the program interface
    // withdraws its request, so the gate drops. Re-issued every clock and
    // released when the gate drops. Default 0.
    wire efuse_shim_resp_hold_hit =
        (efuse_shim_resp_hold_i === 1'b1) &&
        (`SEP_CORE.efuse_shim_command_req_o.valid === 1'b1) &&
        (`SEP_CORE.efuse_shim_command_req_o.command !== efuse_pkg::FUSE_COMMAND_READ);
    always @(posedge clk_i) begin
        if (efuse_shim_resp_hold_hit) begin
            force u_dut.efuse_shim_command_resp.valid = 1'b0;
        end else begin
            release u_dut.efuse_shim_command_resp.valid;
        end
    end
`undef EFUSE_RD
`undef EFUSE_PG
`undef EFUSE_CTRL

`undef DIGEST_SIP
`undef CMP_SIP
`undef CMP_CHIP
`undef CMP_SEC
`undef TOKEN_PROC

    // ------------------------------------------------------------------
    // DMA host-path command-integrity inject.
    // ------------------------------------------------------------------
    // host_path_err is the OR of a fabric non-OKAY on a DMA transfer and a
    // TL-UL command-integrity fail on a DMA-issued command. A legal
    // descriptor can produce the fabric term; it cannot produce a broken
    // command user code -- the engine always emits a matching pair. When
    // dma_host_intg_inject_i=1, force the host-adapter checker input
    // (tlul_cmd_intg_chk.u_chk.data_i) to 0 so the real decoder computes
    // err_o. err_o stays gated on a_valid. STATUS / PIC source 42 (vector
    // bit [41]) / CLEAR stay frontdoor or the aggregate interrupt probe.
    // Re-issue every clock (Verilator snapshots a force RHS). Release when the
    // port drops.
    // Default 0; outside the AXI ready/valid cones.
`define DMA_HOST_CMD_INTG_DI \
    `SEP_CORE.u_sep_dma_wrap.u_tlul_to_axi_lite_dma \
        .gen_cmd_intg_check.u_cmd_intg_chk.u_chk.data_i
    always @(posedge clk_i) begin
        if (dma_host_intg_inject_i === 1'b1) begin
            force `DMA_HOST_CMD_INTG_DI = '0;
        end else begin
            release `DMA_HOST_CMD_INTG_DI;
        end
    end
`undef DMA_HOST_CMD_INTG_DI

    // ------------------------------------------------------------------
    // SPI host register-bus command-integrity inject.
    // ------------------------------------------------------------------
    // The AXI4-Lite to TL-UL bridge of sep_ot_spi_wrap always emits a matching
    // command user code, so no access raises the TL-UL integrity error of the
    // SPI host register block. When spi_host_intg_inject_i=1, force the checker
    // input (u_reg.u_chk.u_chk.data_i) to 0 so the real decoder raises the
    // error on the next register access. The core latches it and repeats its
    // fatal_fault alert until reset. PERIPH_BUS_ERR_STATUS, sep_ras_o and the
    // interrupt aggregate stay frontdoor or probes. Re-issue every clock
    // (Verilator snapshots a force RHS). Release when the port drops.
    // Default 0; outside the AXI ready/valid cones.
`define SPI_HOST_CMD_INTG_DI \
    `SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.u_reg.u_chk.u_chk.data_i
    always @(posedge clk_i) begin
        if (spi_host_intg_inject_i === 1'b1) begin
            force `SPI_HOST_CMD_INTG_DI = '0;
        end else begin
            release `SPI_HOST_CMD_INTG_DI;
        end
    end
`undef SPI_HOST_CMD_INTG_DI

    // Default 0. While high, software reads of SPI host STATUS return READY 0; the READY state,
    // other STATUS bits and other reads are unchanged. Owner: sep_rom_spi_init_fail_skip_test.
`define SPI_HOST_STATUS_READY_QS \
    `SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.u_reg.status_ready_qs
    logic spi_host_ready_hold_forced;
    always @(posedge clk_i) begin
        if (spi_host_ready_hold_i === 1'b1) begin
            force `SPI_HOST_STATUS_READY_QS = 1'b0;
            spi_host_ready_hold_forced <= 1'b1;
        end else if (spi_host_ready_hold_forced === 1'b1) begin
            release `SPI_HOST_STATUS_READY_QS;
            spi_host_ready_hold_forced <= 1'b0;
        end
    end
`undef SPI_HOST_STATUS_READY_QS

    // While the input is high, every secure-DMA host response after the first pass_beats of a
    // transfer returns SLVERR, except during a zero fill, so a ROM memory clear still completes.
`define DMA_HOST_AXIL_RSP `SEP_CORE.u_sep_dma_wrap.axi_lite_mst_resp
`define DMA_HOST_AXIL_REQ `SEP_CORE.u_sep_dma_wrap.axi_lite_mst_req
    logic dma_host_rsp_err_forced;
    logic [$bits(dma_host_rsp_err_pass_beats_i)-1:0] dma_host_rsp_beats_q, dma_host_rsp_beats_d;
    // Saturating count of host response beats since the engine left idle for a new transfer.
    always_comb begin
        dma_host_rsp_beats_d = `SEP_CORE.u_sep_dma_wrap.u_secure_dma.clear_status ?
                               '0 : dma_host_rsp_beats_q;
        if (`DMA_HOST_AXIL_RSP.r_valid && `DMA_HOST_AXIL_REQ.r_ready &&
            (dma_host_rsp_beats_d != '1)) begin
            dma_host_rsp_beats_d = dma_host_rsp_beats_d + 1'b1;
        end
        if (`DMA_HOST_AXIL_RSP.b_valid && `DMA_HOST_AXIL_REQ.b_ready &&
            (dma_host_rsp_beats_d != '1)) begin
            dma_host_rsp_beats_d = dma_host_rsp_beats_d + 1'b1;
        end
    end
    always @(posedge clk_i) begin
        dma_host_rsp_beats_q <= dma_host_rsp_beats_d;
        if ((dma_host_rsp_err_inject_i === 1'b1) &&
            (`SEP_CORE.u_sep_dma_wrap.u_secure_dma.reg2hw.control.opcode.q != 4'h4) &&
            (dma_host_rsp_beats_d >= dma_host_rsp_err_pass_beats_i)) begin
            force `DMA_HOST_AXIL_RSP.r.resp = axi_pkg::RESP_SLVERR;
            force `DMA_HOST_AXIL_RSP.b.resp = axi_pkg::RESP_SLVERR;
            dma_host_rsp_err_forced <= 1'b1;
        end else if (dma_host_rsp_err_forced === 1'b1) begin
            release `DMA_HOST_AXIL_RSP.r.resp;
            release `DMA_HOST_AXIL_RSP.b.resp;
            dma_host_rsp_err_forced <= 1'b0;
        end
    end
`undef DMA_HOST_AXIL_REQ
`undef DMA_HOST_AXIL_RSP

    // While the input is high, SW_RESET_N reads back its AES bit as 0; the AES stays out of reset.
`define RST_CTRL_REG `SEP_CORE.u_sep_reset_ctrl.u_reg
    logic aes_sw_rst_readback_forced;
    always @(posedge clk_i) begin
        if (aes_sw_rst_readback_inject_i === 1'b1) begin
            force `RST_CTRL_REG.cpuif_rd_data = (`RST_CTRL_REG.rd_mux_addr == 4'h0) ?
                                                (`RST_CTRL_REG.readback_data & ~64'h4) :
                                                `RST_CTRL_REG.readback_data;
            aes_sw_rst_readback_forced <= 1'b1;
        end else if (aes_sw_rst_readback_forced === 1'b1) begin
            release `RST_CTRL_REG.cpuif_rd_data;
            aes_sw_rst_readback_forced <= 1'b0;
        end
    end
`undef RST_CTRL_REG

    // While the input is high, the AES core flags a CTRL update error as a recoverable alert.
`define AES_SHADOWED_UPD_ERR \
    `SEP_CORE.u_sep_crypto.u_aes_wrapper_s3c_scan.u_tt_aes.u_aes_core.shadowed_update_err_i
    logic aes_ctrl_update_err_forced;
    always @(posedge clk_i) begin
        if (aes_ctrl_update_err_inject_i === 1'b1) begin
            force `AES_SHADOWED_UPD_ERR = 1'b1;
            aes_ctrl_update_err_forced <= 1'b1;
        end else if (aes_ctrl_update_err_forced === 1'b1) begin
            release `AES_SHADOWED_UPD_ERR;
            aes_ctrl_update_err_forced <= 1'b0;
        end
    end
`undef AES_SHADOWED_UPD_ERR

    // ------------------------------------------------------------------
    // Mailbox WRITE_DATA unstrobed-lane inject.
    // ------------------------------------------------------------------
    // A 32-bit store of the SEP CPU reaches the mailbox unit as one 64-bit
    // AXI-Lite W beat with WSTRB 0x0F or 0xF0, and the CPU drives 0 on the
    // unstrobed lanes, so firmware cannot show that the mailbox pushes the
    // unstrobed lanes of WRITE_DATA as 0. Non-zero data on unstrobed lanes is
    // legal AXI. While mbox_lane_inject_arm_i is 1, a W beat at the mailbox unit
    // port (u_sep_system_peripherals.mailbox_axil_req) whose write address is
    // the WRITE_DATA register of the outbound port of a mailbox selected in
    // mbox_lane_inject_mbx_i, and whose WSTRB is 0x0F or 0xF0, carries
    // mbox_lane_inject_data_i on its unstrobed byte lanes. The strobed lanes,
    // WSTRB and the other channels keep their values. The write address of the
    // beat is the one address the port accepted without its W beat, or the
    // address on the AW channel when none waits (AXI keeps W in AW order); with
    // more than one address waiting the beat keeps its value.
    // The value is set on every falling edge (Verilator snapshots a force RHS).
    // A released net keeps its forced value until its driver changes, so the
    // bench ends a force by forcing the live W data (the input of the address
    // fixer that drives the port) and releases the net only in a clock in which
    // the live value equals the value forced last; one falling edge after the
    // release the net must equal the live value, else the bench reports an
    // error. Default 0: no force.
    // Taps (read-only): mbox_axil_aw_hs_o / mbox_axil_aw_addr_o and
    // mbox_axil_w_hs_o / mbox_axil_w_strb_o / mbox_axil_w_data_o show the AW
    // and W handshakes of the same port, with the W data the mailbox unit takes.
`define MBX_LANE_PORT `SEP_CORE.u_sep_system_peripherals.mailbox_axil_req
`define MBX_LANE_RSP  `SEP_CORE.u_sep_system_peripherals.mailbox_axil_resp
`define MBX_LANE_LIVE `SEP_CORE.u_sep_system_peripherals.mailbox_from_csr_axil_req
    localparam logic [31:0] MbxLaneBase =
        32'(sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_BASE_ADDR);
    localparam logic [31:0] MbxLaneWdata =
        32'(sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_WRITE_DATA_BASE_ADDR -
            sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_BASE_ADDR);
    // Mailbox stride and the end of the mailbox aperture, both from the
    // generated address map.
    localparam logic [31:0] MbxLaneStride =
        32'(sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_1_BASE_ADDR -
            sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_BASE_ADDR);
    localparam logic [31:0] MbxLaneEnd =
        32'(sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_BASE_ADDR +
            sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_SIZE -
            sep_top_addrmap_pkg::SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_BASE_ADDR);
    wire mbx_lane_aw_hs = (`MBX_LANE_PORT.aw_valid === 1'b1) && (`MBX_LANE_RSP.aw_ready === 1'b1);
    wire mbx_lane_w_hs  = (`MBX_LANE_PORT.w_valid === 1'b1) && (`MBX_LANE_RSP.w_ready === 1'b1);
    assign mbox_axil_aw_hs_o   = mbx_lane_aw_hs;
    assign mbox_axil_aw_addr_o = 32'(`MBX_LANE_PORT.aw.addr);
    assign mbox_axil_w_hs_o    = mbx_lane_w_hs;
    assign mbox_axil_w_strb_o  = `MBX_LANE_PORT.w.strb;
    assign mbox_axil_w_data_o  = `MBX_LANE_PORT.w.data;
    // Write addresses the port accepted without their W beat, and the address
    // of the one waiting (valid while exactly one waits and it was recorded).
    logic [3:0]  mbx_lane_awn_q;
    logic [31:0] mbx_lane_awa_q;
    logic        mbx_lane_awa_ok_q;
    wire  [3:0]  mbx_lane_awn_d = mbx_lane_awn_q + 4'(mbx_lane_aw_hs) -
        4'(mbx_lane_w_hs && ((mbx_lane_awn_q != 4'd0) || mbx_lane_aw_hs));
    always @(posedge clk_i) begin
        if (rst_ni !== 1'b1) begin
            mbx_lane_awn_q    <= 4'd0;
            mbx_lane_awa_ok_q <= 1'b0;
        end else begin
            mbx_lane_awn_q <= mbx_lane_awn_d;
            if (mbx_lane_awn_d != 4'd1) begin
                mbx_lane_awa_ok_q <= 1'b0;
            end else if (mbx_lane_aw_hs) begin
                mbx_lane_awa_q    <= 32'(`MBX_LANE_PORT.aw.addr);
                mbx_lane_awa_ok_q <= 1'b1;
            end else if (mbx_lane_awn_q != 4'd1) begin
                mbx_lane_awa_ok_q <= 1'b0;
            end
        end
    end
    wire        mbx_lane_addr_v = (mbx_lane_awn_q == 4'd0) ? (`MBX_LANE_PORT.aw_valid === 1'b1) :
                                  ((mbx_lane_awn_q == 4'd1) && mbx_lane_awa_ok_q);
    wire [31:0] mbx_lane_off = ((mbx_lane_awn_q == 4'd0) ? 32'(`MBX_LANE_PORT.aw.addr) :
                                                            mbx_lane_awa_q) - MbxLaneBase;
    wire [31:0] mbx_lane_m = mbx_lane_off / MbxLaneStride;
    wire        mbx_lane_tgt = mbx_lane_addr_v && (mbx_lane_off < MbxLaneEnd) &&
        (((mbx_lane_off % MbxLaneStride) >> 3) == (MbxLaneWdata >> 3)) &&
        (mbox_lane_inject_mbx_i[mbx_lane_m[$clog2($bits(mbox_lane_inject_mbx_i))-1:0]] === 1'b1);
    function automatic logic [63:0] mbx_lane_mix(input logic [63:0] live, input logic [7:0] strb,
                                                 input logic [63:0] inj);
        logic [63:0] v;
        for (int i = 0; i < 8; i++) v[i*8 +: 8] = strb[i] ? live[i*8 +: 8] : inj[i*8 +: 8];
        return v;
    endfunction
    logic [63:0] mbx_lane_fv;
    logic        mbx_lane_forced, mbx_lane_rel_chk;
    initial begin
        mbx_lane_fv      = '0;
        mbx_lane_forced  = 1'b0;
        mbx_lane_rel_chk = 1'b0;
    end
    always @(negedge clk_i) begin
        if (mbx_lane_rel_chk && (`MBX_LANE_PORT.w.data !== `MBX_LANE_LIVE.w.data))
            $error("[tb] mailbox lane inject: W data differs from the live value after the release");
        mbx_lane_rel_chk = 1'b0;
        if ((mbox_lane_inject_arm_i === 1'b1) && (`MBX_LANE_PORT.w_valid === 1'b1) &&
            mbx_lane_tgt &&
            ((`MBX_LANE_PORT.w.strb === 8'h0F) || (`MBX_LANE_PORT.w.strb === 8'hF0))) begin
            mbx_lane_fv     = mbx_lane_mix(`MBX_LANE_LIVE.w.data, `MBX_LANE_PORT.w.strb,
                                           mbox_lane_inject_data_i);
            mbx_lane_forced = 1'b1;
            force `MBX_LANE_PORT.w.data = mbx_lane_fv;
        end else if (mbx_lane_forced && (mbx_lane_fv !== `MBX_LANE_LIVE.w.data)) begin
            mbx_lane_fv = `MBX_LANE_LIVE.w.data;
            force `MBX_LANE_PORT.w.data = mbx_lane_fv;
        end else if (mbx_lane_forced) begin
            release `MBX_LANE_PORT.w.data;
            mbx_lane_forced  = 1'b0;
            mbx_lane_rel_chk = 1'b1;
        end
    end
`undef MBX_LANE_PORT
`undef MBX_LANE_RSP
`undef MBX_LANE_LIVE

    // ------------------------------------------------------------------
    // HMAC message-FIFO drain stall.
    // ------------------------------------------------------------------
    // hmac_fifo_drain_stall_i=1 holds the read side of the message FIFO idle,
    // so the hash engine takes no word and the FIFO fills: the wedge the ROM's
    // bounded FIFO waits must turn into a hash failure. Two hmac-local nets are
    // forced to 0:
    //   * fifo_rready, the read-ready of the FIFO (no word leaves the FIFO);
    //   * u_hmac.sha_rvalid_o, the word valid that hmac_core gives the SHA-2
    //     engine. In SHA-2 mode, and in the message state of HMAC mode, the
    //     core passes the FIFO valid (fifo_rvalid_i) straight to this output,
    //     and its own word count uses it, so it is the core's view of
    //     fifo_rvalid. Without it the engine reads the head word on every
    //     clock while the FIFO does not pop. The force stays off the FIFO's
    //     own rvalid net (hmac fifo_rvalid), so STATUS.fifo_empty, the
    //     fifo_empty interrupt and the idle term keep their real values.
    // While the input is 1 the engine also takes no key-pad word. Re-issued
    // every clock for Verilator, released when the port drops.
`define HMAC_STALL_TT `SEP_CORE.u_sep_crypto.u_hmac_wrapper_s3c_scan.u_tt_hmac
    always @(posedge clk_i) begin
        if (hmac_fifo_drain_stall_i === 1'b1) begin
            force `HMAC_STALL_TT.fifo_rready = 1'b0;
            force `HMAC_STALL_TT.u_hmac.sha_rvalid_o = 1'b0;
        end else begin
            release `HMAC_STALL_TT.fifo_rready;
            release `HMAC_STALL_TT.u_hmac.sha_rvalid_o;
        end
    end
`undef HMAC_STALL_TT

    // ------------------------------------------------------------------
    // KMAC message-FIFO drain stall.
    // ------------------------------------------------------------------
    // kmac_fifo_drain_stall_i=1 holds the read side of the message FIFO idle:
    // the FIFO read-ready and the FIFO valid toward the KMAC core are both 0, so
    // the engine takes no word and the FIFO fills until STATUS.fifo_full reads 1.
    // msgfifo_ready and msgfifo_valid are the kmac-local nets between u_msgfifo
    // and u_kmac_core. After the release the FIFO drains and the message can
    // complete. Re-issued every clock for Verilator, released when the port
    // drops.
`define KMAC_FIFO_RD `SEP_CORE.u_sep_crypto.u_kmac_wrapper_s3c_scan.u_tt_kmac
    always @(posedge clk_i) begin
        if (kmac_fifo_drain_stall_i === 1'b1) begin
            force `KMAC_FIFO_RD.msgfifo_ready = 1'b0;
            force `KMAC_FIFO_RD.msgfifo_valid = 1'b0;
        end else begin
            release `KMAC_FIFO_RD.msgfifo_ready;
            release `KMAC_FIFO_RD.msgfifo_valid;
        end
    end
`undef KMAC_FIFO_RD

    // ------------------------------------------------------------------
    // DMA host-port stall.
    // ------------------------------------------------------------------
    // +sep_dma_host_stall holds the host TL-UL response idle -- a_ready and
    // d_valid both 0 -- so the secure DMA can neither issue a request nor see a
    // response: it stays busy and reports neither DONE nor ERROR, which is the
    // wedge the ROM's bounded completion poll must turn into an error. The whole
    // struct is forced, since d_valid=0 keeps its integrity fields unchecked.
    // The force targets the wrapper-local net the adapter drives, not the
    // engine's input port. Re-issued every clock for Verilator, as above.
    logic dma_host_stall_on;
    initial begin
        dma_host_stall_on = $test$plusargs("sep_dma_host_stall");
        if (dma_host_stall_on) begin
            $display("[tb] +sep_dma_host_stall: secure DMA host port held idle");
        end
    end
`define DMA_HOST_RSP `SEP_CORE.u_sep_dma_wrap.host_tl_h_i
    always @(posedge clk_i) begin
        if (dma_host_stall_on) force `DMA_HOST_RSP = '0;
    end
`undef DMA_HOST_RSP

    // ------------------------------------------------------------------
    // ESRC raw-noise force + entropy datapath probes.
    // ------------------------------------------------------------------
    // The ESRC ring oscillators' `#delay` feedback is ignored under Verilator, so
    // the 12 noise lanes never toggle. Under +esrc_noise_force, drive them from the
    // cocotb-controlled raw-noise port so the real decorrelator/compressor/SHA/
    // CSRNG/EDN math runs on a sequence the Python golden predicts bit-exactly.
    // The downstream drbg_axis/edn nets below are read-only observation taps,
    // never forced.
    logic [11:0] esrc_noise_d;

    assign esrc_noise_d = esrc_noise_ext_i;
    assign esrc_noise_o = esrc_noise_d;
    // Read back lane 0's ACTUAL dcor.noise_i: when the force is active this tracks
    // the driven bit; without the force it is the RTL's (static/X) noise bit. The
    // smoke asserts this matches esrc_noise_o[0] -> proves the force took (not
    // vacuous).
    assign esrc_noise_active_o =
        `SEP_ESRC.u_generator_complex.gen_ecmplx[0].u_generator.u_decorrelator.noise_i;

    // Force the per-lane DECORRELATOR INPUT PORT (dcor.noise_i) directly -- the
    // exact node the SR flop samples. Forcing the upstream
    // `noise_bit` wire instead lets the SR flop sample a different scheduling point
    // under Verilator, so the decorrelator golden cannot reproduce the RTL output.
    // RE-ISSUE the force every clock: a `force` in an `initial` block snapshots the
    // RHS once at t=0 (Verilator), so it would hold the stale value. Update on the
    // falling edge so noise_i is stable before the decorrelator samples it on the
    // rising edge; forcing on that same rising edge creates an ordering race.
    // Explicit per-lane indices avoid a cross-hierarchy genvar-indexed force.
    //
    // A lane whose noise-source stuck-at inject is on (esrc_noise_stuck_en_i[i],
    // block below) is released instead: its decorrelator then takes the real
    // synchronized noise bit, which carries the stuck value. So the two hooks
    // never drive one lane at the same time, and the force on noise_i cannot
    // stand in for the stuck-at value at the noise observe FIFO, even where a
    // simulator merges the noise_i port with its noise_bit net.
`define ESRC_NOISE_FORCE(i) \
    if (esrc_noise_stuck_en_i[i] === 1'b1) \
        release `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.u_decorrelator.noise_i; \
    else \
        force `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.u_decorrelator.noise_i = \
            esrc_noise_d[i]
    // `force` is a procedural continuous override, so a plain `always` carries it.
    // The force is gated by `+esrc_noise_force` and each test is its own
    // elaboration, so it ends with the sim; only the stuck-at inject releases it.
    always @(negedge clk_i) begin
        if ($test$plusargs("esrc_noise_force")) begin
            `ESRC_NOISE_FORCE(0);  `ESRC_NOISE_FORCE(1);  `ESRC_NOISE_FORCE(2);
            `ESRC_NOISE_FORCE(3);  `ESRC_NOISE_FORCE(4);  `ESRC_NOISE_FORCE(5);
            `ESRC_NOISE_FORCE(6);  `ESRC_NOISE_FORCE(7);  `ESRC_NOISE_FORCE(8);
            `ESRC_NOISE_FORCE(9);  `ESRC_NOISE_FORCE(10); `ESRC_NOISE_FORCE(11);
        end
    end
`undef ESRC_NOISE_FORCE

    // ------------------------------------------------------------------
    // ESRC noise-source stuck-at inject.
    // ------------------------------------------------------------------
    // While bit i of esrc_noise_stuck_en_i is 1, the output of the noise ring
    // oscillator of lane i (u_noise_sampler.noise_async_i, the input of the
    // sampling flop u_smpl) is forced to bit i of
    // esrc_noise_stuck_val_i: a stuck noise source. The value passes the
    // sampling flop and the two-flop synchronizer like a real ring output, so it
    // reaches noise_bit, the noise observe FIFO samples and the decorrelator of
    // the lane. The sampling flop runs on the lane's selected sample clock, so a
    // leaf that needs the value on Verilator selects the external sample clock
    // (the ring oscillators do not toggle there). The force is re-issued every
    // clock and released when the bit drops. Default 0: no force.
`define ESRC_NOISE_STUCK(i) \
    if (esrc_noise_stuck_en_i[i] === 1'b1) \
        force `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.u_noise_sampler.noise_async_i = \
            esrc_noise_stuck_val_i[i]; \
    else \
        release `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.u_noise_sampler.noise_async_i
    always @(negedge clk_i) begin
        `ESRC_NOISE_STUCK(0);  `ESRC_NOISE_STUCK(1);  `ESRC_NOISE_STUCK(2);
        `ESRC_NOISE_STUCK(3);  `ESRC_NOISE_STUCK(4);  `ESRC_NOISE_STUCK(5);
        `ESRC_NOISE_STUCK(6);  `ESRC_NOISE_STUCK(7);  `ESRC_NOISE_STUCK(8);
        `ESRC_NOISE_STUCK(9);  `ESRC_NOISE_STUCK(10); `ESRC_NOISE_STUCK(11);
    end
`undef ESRC_NOISE_STUCK

    // ------------------------------------------------------------------
    // ESRC ring-output inject and ring control tap.
    // ------------------------------------------------------------------
    // While esrc_ring_noise_en_i is 1, the noise output port of the ring
    // oscillator array is forced to esrc_ring_noise_val_i, bit i for ring i. The
    // value passes the port connections from the array to the sampling flops,
    // which the stuck-at inject above does not cover. The port is a variable, so
    // the force covers all rings at once. The force is re-issued every clock and
    // released once, when the enable drops. Default 0: no force and no release.
`define ESRC_ROSC `SEP_CORE.u_sep_crypto.u_sep_trng.u_entropy_rosc_array
    logic esrc_ring_noise_on = 1'b0;
    always @(negedge clk_i) begin
        if (esrc_ring_noise_en_i === 1'b1) begin
            force `ESRC_ROSC.noise_o = esrc_ring_noise_val_i;
            esrc_ring_noise_on = 1'b1;
        end else if (esrc_ring_noise_on) begin
            release `ESRC_ROSC.noise_o;
            esrc_ring_noise_on = 1'b0;
        end
    end
    // Enables and detunes at the input ports of the ring oscillator array,
    // read-only.
    assign esrc_ring_ctrl_probe_o = {
        `ESRC_ROSC.shared_detune_i,
        `ESRC_ROSC.shared_enable_i,
        `ESRC_ROSC.noise_detune_i,
        `ESRC_ROSC.noise_enable_i
    };
`undef ESRC_ROSC

    // Readback of the stuck-at inject and of the real noise path: the
    // synchronized noise bit of each lane, read-only.
`define ESRC_NOISE_BIT_TAP(i) \
    assign esrc_noise_bit_o[i] = `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.noise_bit
    `ESRC_NOISE_BIT_TAP(0);  `ESRC_NOISE_BIT_TAP(1);  `ESRC_NOISE_BIT_TAP(2);
    `ESRC_NOISE_BIT_TAP(3);  `ESRC_NOISE_BIT_TAP(4);  `ESRC_NOISE_BIT_TAP(5);
    `ESRC_NOISE_BIT_TAP(6);  `ESRC_NOISE_BIT_TAP(7);  `ESRC_NOISE_BIT_TAP(8);
    `ESRC_NOISE_BIT_TAP(9);  `ESRC_NOISE_BIT_TAP(10); `ESRC_NOISE_BIT_TAP(11);
`undef ESRC_NOISE_BIT_TAP

    // ------------------------------------------------------------------
    // ESRC FIFO integrity inject.
    // ------------------------------------------------------------------
    // Software cannot store a word with a wrong parity nor move one copy of a
    // hardened pointer, so the FIFO integrity check has no frontdoor stimulus.
    // The bench variable esrc_fifo_inj_fifo selects the FIFO that both injects
    // target: 0 the main FIFO (u_entropy_fifo), 1 the BIW observe FIFO
    // (u_biw_obs_fifo), 2 the raw-noise observe FIFO (u_noise_obs_fifo); any
    // other value forces nothing. cocotb writes it before the rise of an
    // inject. INTR_STATUS and the stream taps the checkers read are not forced.
    //
    // Parity: while esrc_fifo_parity_inject_i is 1, stored_parity (the parity
    // nibble of the entry at the read pointer, as the read check sees it) is
    // the stored nibble with bit esrc_fifo_parity_bit_i inverted. The stored
    // array is not written, so the error ends at the release.
    //
    // Pointer: at the rise of esrc_fifo_ptr_inject_i the bench captures the
    // selected counter copy of prim_count (cnt_unforced_q of gen_cnts[c] in
    // u_wptr or u_rptr) with bit esrc_fifo_ptr_bit_i inverted, and holds that
    // copy at the captured value while the input stays 1. The other copy moves
    // on, so the two copies disagree. esrc_fifo_ptr_sel_i and
    // esrc_fifo_ptr_bit_i are sampled at the rise.
    //
    // Re-issued on every falling edge for Verilator (the counters and the read
    // pointer change on the rising edge), released when the input drops or
    // esrc_fifo_inj_fifo names another FIFO. Default 0: no force.
    int unsigned esrc_fifo_inj_fifo = 0;
`define ESRC_FIFO_PTR(FIFO, P, C) FIFO.u_fifo_cnt.gen_secure_ptrs.u_``P``ptr.gen_cnts[C].cnt_unforced_q
`define ESRC_FIFO_INJ(F, KIND, FIFO) \
    if (1) begin : g_esrc_fifo_inj_``KIND \
        logic       ptr_on  = 1'b0; \
        logic [1:0] ptr_sel = '0; \
        logic [6:0] ptr_val = '0; \
        wire par_sel = (esrc_fifo_parity_inject_i === 1'b1) && (esrc_fifo_inj_fifo == F); \
        wire ptr_sel_on = (esrc_fifo_ptr_inject_i === 1'b1) && (esrc_fifo_inj_fifo == F); \
        always @(negedge clk_i) begin \
            if (par_sel) begin \
                force FIFO.stored_parity = \
                    FIFO.read_entry[35:32] ^ (4'b0001 << esrc_fifo_parity_bit_i); \
            end else begin \
                release FIFO.stored_parity; \
            end \
            if (ptr_sel_on) begin \
                if (!ptr_on) begin \
                    ptr_on  = 1'b1; \
                    ptr_sel = esrc_fifo_ptr_sel_i; \
                    unique case (esrc_fifo_ptr_sel_i) \
                        2'b00:   ptr_val = `ESRC_FIFO_PTR(FIFO, w, 0); \
                        2'b01:   ptr_val = `ESRC_FIFO_PTR(FIFO, w, 1); \
                        2'b10:   ptr_val = `ESRC_FIFO_PTR(FIFO, r, 0); \
                        default: ptr_val = `ESRC_FIFO_PTR(FIFO, r, 1); \
                    endcase \
                    ptr_val = ptr_val ^ (7'b000_0001 << esrc_fifo_ptr_bit_i); \
                    $display("[tb] ESRC FIFO pointer inject: fifo=%0d sel=%0d bit=%0d value=0x%02x", \
                             F, esrc_fifo_ptr_sel_i, esrc_fifo_ptr_bit_i, ptr_val); \
                end \
                unique case (ptr_sel) \
                    2'b00:   force `ESRC_FIFO_PTR(FIFO, w, 0) = ptr_val; \
                    2'b01:   force `ESRC_FIFO_PTR(FIFO, w, 1) = ptr_val; \
                    2'b10:   force `ESRC_FIFO_PTR(FIFO, r, 0) = ptr_val; \
                    default: force `ESRC_FIFO_PTR(FIFO, r, 1) = ptr_val; \
                endcase \
            end else begin \
                ptr_on = 1'b0; \
                release `ESRC_FIFO_PTR(FIFO, w, 0); \
                release `ESRC_FIFO_PTR(FIFO, w, 1); \
                release `ESRC_FIFO_PTR(FIFO, r, 0); \
                release `ESRC_FIFO_PTR(FIFO, r, 1); \
            end \
        end \
    end
    `ESRC_FIFO_INJ(0, main, `SEP_ESRC.u_entropy_fifo)
    `ESRC_FIFO_INJ(1, biw_obs, `SEP_ESRC.u_biw_obs_fifo)
    `ESRC_FIFO_INJ(2, noise_obs, `SEP_ESRC.u_noise_obs_fifo)
`undef ESRC_FIFO_INJ
`undef ESRC_FIFO_PTR

    // ------------------------------------------------------------------
    // ESRC health-test counter-copy inject.
    // ------------------------------------------------------------------
    // Each health-test counter is a prim_count with a primary and a secondary
    // copy whose sum is the counter maximum. At the rise of esrc_cntr_inject_i
    // the bench captures the secondary copy of the selected counter with bit
    // esrc_cntr_inject_bit_i[4:0] inverted, and holds that copy at that value
    // while the input stays 1 and the selection does not change. The two
    // copies then disagree, which is the counter integrity error that sets
    // MAIN_SM_STATUS.ERR. Software cannot move one copy of a counter, so this
    // error has no frontdoor. The counter flop reloads from its own next-state
    // logic after the release, so the copies stay apart until the next ESRC
    // reset. Re-issued on every falling edge for Verilator, released when the
    // input drops. Default 0: no force.
    //
    // esrc_cntr_inject_bit_i[7:5] selects the target (EsrcCc* below). For the
    // lane targets esrc_cntr_inj_lane is the lane (0 to 11) and
    // esrc_cntr_inj_slot the counter of that lane's test (gen_cntrs, 0 to 7,
    // one per bit of the 8-bit lane stream). For the total target
    // esrc_cntr_inj_slot selects 0 APT high, 1 APT low, 2 Markov high,
    // 3 Markov low, 4 any-alert fails; for the alert target 0 repetition count,
    // 1 APT high, 2 APT low, 3 Markov high, 4 Markov low. For the top target
    // esrc_cntr_inj_lane is the test of the 32-bit health test u_health_test
    // (0 repetition count, 1 APT, 2 Markov) and esrc_cntr_inj_slot the counter
    // of bit streams 0 to 7 of that test (gen_cntrs). The other targets
    // ignore both variables. cocotb writes them before the rise of
    // esrc_cntr_inject_i. A selection that names no counter forces nothing,
    // and a bit index at or above the counter width flips no bit.
    localparam logic [2:0] EsrcCcRepcnt     = 3'd0;  // REPCNT_TOTAL_FAILS
    localparam logic [2:0] EsrcCcWindow     = 3'd1;  // u_generator_complex.u_window_cntr
    localparam logic [2:0] EsrcCcLaneRep    = 3'd2;  // lane repetition-count test
    localparam logic [2:0] EsrcCcLaneApt    = 3'd3;  // lane adaptive-proportion test
    localparam logic [2:0] EsrcCcLaneMarkov = 3'd4;  // lane Markov test
    localparam logic [2:0] EsrcCcTotal      = 3'd5;  // total-fails counters
    localparam logic [2:0] EsrcCcAlert      = 3'd6;  // alert-fails counters
    localparam logic [2:0] EsrcCcTop        = 3'd7;  // u_health_test (32-bit stream) tests
    int unsigned esrc_cntr_inj_lane = 0;
    int unsigned esrc_cntr_inj_slot = 0;
    wire [2:0] esrc_cc_tgt = esrc_cntr_inject_bit_i[7:5];
    wire esrc_cc_lane_tgt = esrc_cc_tgt inside {EsrcCcLaneRep, EsrcCcLaneApt, EsrcCcLaneMarkov};
    wire esrc_cc_top_tgt = esrc_cc_tgt == EsrcCcTop;
    wire esrc_cc_slot_tgt = esrc_cc_lane_tgt || esrc_cc_top_tgt ||
                            (esrc_cc_tgt inside {EsrcCcTotal, EsrcCcAlert});
    wire [31:0] esrc_cc_lane = (esrc_cc_lane_tgt || esrc_cc_top_tgt) ? esrc_cntr_inj_lane : 32'd0;
    wire [31:0] esrc_cc_slot = esrc_cc_slot_tgt ? esrc_cntr_inj_slot : 32'd0;
    wire esrc_cc_named =
        (esrc_cc_tgt inside {EsrcCcRepcnt, EsrcCcWindow}) ||
        (esrc_cc_lane_tgt && (esrc_cc_lane < 32'(entropy_source_pkg::NRings)) && (esrc_cc_slot < 32'd8)) ||
        ((esrc_cc_tgt inside {EsrcCcTotal, EsrcCcAlert}) && (esrc_cc_slot < 32'd5)) ||
        (esrc_cc_top_tgt && (esrc_cc_lane < 32'd3) && (esrc_cc_slot < 32'd8));
    wire [31:0] esrc_cc_pri [8][entropy_source_pkg::NRings][8];
    wire [31:0] esrc_cc_sec [8][entropy_source_pkg::NRings][8];
    wire        esrc_cc_err [8][entropy_source_pkg::NRings][8];
    // IncrDnCnt_A of prim_count takes the copy that the bench holds as a
    // counter step whenever the held value and the primary still sum to the
    // maximum, which the copy-mismatch error does not disable. With
    // +sep_esrc_cc_assert_waive that assertion of the injected prim_count is
    // killed, attempts in flight included, on the falling edge where the force
    // starts, and comes back on where it is released; the copies then
    // disagree, which disables it. The other assertions of the counter,
    // CntErrReported_A among them, and the error-to-alert assertion of
    // entropy_source.sv stay on. Verilator compiles these assertions out.
`ifndef VERILATOR
    bit esrc_cc_waive_plusarg;
    initial esrc_cc_waive_plusarg = $test$plusargs("sep_esrc_cc_assert_waive");
`define ESRC_CC_ASSERT_KILL(NODE) if (esrc_cc_waive_plusarg) $assertkill(0, NODE.g_check_incr.IncrDnCnt_A);
`define ESRC_CC_ASSERT_ON(NODE) if (esrc_cc_waive_plusarg) $asserton(0, NODE.g_check_incr.IncrDnCnt_A);
`else
`define ESRC_CC_ASSERT_KILL(NODE)
`define ESRC_CC_ASSERT_ON(NODE)
`endif
`define ESRC_CC_HOOK(KIND, TGT, L, S, W, NODE) \
    if (1) begin : g_esrc_cc_``KIND``_``L``_``S \
        logic         on  = 1'b0; \
        logic [W-1:0] val = '0; \
        wire sel = (esrc_cntr_inject_i === 1'b1) && (esrc_cc_tgt == TGT) && \
                   (esrc_cc_lane == L) && (esrc_cc_slot == S); \
        always @(negedge clk_i) begin \
            if (sel) begin \
                if (!on) begin \
                    on  = 1'b1; \
                    `ESRC_CC_ASSERT_KILL(NODE) \
                    val = NODE.gen_cnts[1].cnt_unforced_q ^ W'(64'h1 << esrc_cntr_inject_bit_i[4:0]); \
                    $display("[tb] ESRC counter-copy inject: target=%0d lane=%0d slot=%0d bit=%0d value=0x%08x", \
                             TGT, L, S, esrc_cntr_inject_bit_i[4:0], 32'(val)); \
                end \
                force NODE.gen_cnts[1].cnt_unforced_q = val; \
            end else if (on) begin \
                on = 1'b0; \
                release NODE.gen_cnts[1].cnt_unforced_q; \
                `ESRC_CC_ASSERT_ON(NODE) \
            end \
        end \
        assign esrc_cc_pri[TGT][L][S] = 32'(NODE.gen_cnts[0].cnt_unforced_q); \
        assign esrc_cc_sec[TGT][L][S] = 32'(NODE.gen_cnts[1].cnt_unforced_q); \
        assign esrc_cc_err[TGT][L][S] = NODE.err_o; \
    end
`define ESRC_CC_LANE_SLOT(L, S) \
    `ESRC_CC_HOOK(rep, EsrcCcLaneRep, L, S, 16, \
        `SEP_ESRC.u_generator_complex.gen_ecmplx[L].u_generator.u_health_test.u_repcnt_ht.gen_cntrs[S].u_prim_count_rep_cntr) \
    `ESRC_CC_HOOK(apt, EsrcCcLaneApt, L, S, 16, \
        `SEP_ESRC.u_generator_complex.gen_ecmplx[L].u_generator.u_health_test.u_adaptp_ht.gen_cntrs[S].u_prim_count_test_cnt) \
    `ESRC_CC_HOOK(markov, EsrcCcLaneMarkov, L, S, 16, \
        `SEP_ESRC.u_generator_complex.gen_ecmplx[L].u_generator.u_health_test.u_markov_ht.gen_cntrs[S].u_prim_count_pair_cntr)
`define ESRC_CC_LANE(L) \
    `ESRC_CC_LANE_SLOT(L, 0) `ESRC_CC_LANE_SLOT(L, 1) `ESRC_CC_LANE_SLOT(L, 2) `ESRC_CC_LANE_SLOT(L, 3) \
    `ESRC_CC_LANE_SLOT(L, 4) `ESRC_CC_LANE_SLOT(L, 5) `ESRC_CC_LANE_SLOT(L, 6) `ESRC_CC_LANE_SLOT(L, 7)
`define ESRC_CC_TOP_SLOT(S) \
    `ESRC_CC_HOOK(top_rep, EsrcCcTop, 0, S, 16, \
        `SEP_ESRC.u_health_test.u_repcnt_ht.gen_cntrs[S].u_prim_count_rep_cntr) \
    `ESRC_CC_HOOK(top_apt, EsrcCcTop, 1, S, 16, \
        `SEP_ESRC.u_health_test.u_adaptp_ht.gen_cntrs[S].u_prim_count_test_cnt) \
    `ESRC_CC_HOOK(top_markov, EsrcCcTop, 2, S, 16, \
        `SEP_ESRC.u_health_test.u_markov_ht.gen_cntrs[S].u_prim_count_pair_cntr)
`define ESRC_CC_REG(KIND, TGT, S, W, REG) \
    `ESRC_CC_HOOK(KIND, TGT, 0, S, W, `SEP_ESRC.u_entropy_src_cntr_reg_``REG.u_prim_count_cntr_reg)
    `ESRC_CC_REG(repcnt, EsrcCcRepcnt, 0, 32, repcnt)
    `ESRC_CC_HOOK(window, EsrcCcWindow, 0, 0, 16, `SEP_ESRC.u_generator_complex.u_window_cntr)
    `ESRC_CC_LANE(0)
    `ESRC_CC_LANE(1)
    `ESRC_CC_LANE(2)
    `ESRC_CC_LANE(3)
    `ESRC_CC_LANE(4)
    `ESRC_CC_LANE(5)
    `ESRC_CC_LANE(6)
    `ESRC_CC_LANE(7)
    `ESRC_CC_LANE(8)
    `ESRC_CC_LANE(9)
    `ESRC_CC_LANE(10)
    `ESRC_CC_LANE(11)
    `ESRC_CC_REG(total, EsrcCcTotal, 0, 32, apt_hi)
    `ESRC_CC_REG(total, EsrcCcTotal, 1, 32, apt_lo)
    `ESRC_CC_REG(total, EsrcCcTotal, 2, 32, markov_hi)
    `ESRC_CC_REG(total, EsrcCcTotal, 3, 32, markov_lo)
    `ESRC_CC_REG(total, EsrcCcTotal, 4, 16, any_alert_fails)
    `ESRC_CC_REG(alert, EsrcCcAlert, 0, 4, repcnt_alert)
    `ESRC_CC_REG(alert, EsrcCcAlert, 1, 4, apt_hi_alert)
    `ESRC_CC_REG(alert, EsrcCcAlert, 2, 4, apt_lo_alert)
    `ESRC_CC_REG(alert, EsrcCcAlert, 3, 4, markov_hi_alert)
    `ESRC_CC_REG(alert, EsrcCcAlert, 4, 4, markov_lo_alert)
    `ESRC_CC_TOP_SLOT(0) `ESRC_CC_TOP_SLOT(1) `ESRC_CC_TOP_SLOT(2) `ESRC_CC_TOP_SLOT(3)
    `ESRC_CC_TOP_SLOT(4) `ESRC_CC_TOP_SLOT(5) `ESRC_CC_TOP_SLOT(6) `ESRC_CC_TOP_SLOT(7)
`undef ESRC_CC_TOP_SLOT
`undef ESRC_CC_REG
`undef ESRC_CC_LANE
`undef ESRC_CC_LANE_SLOT
`undef ESRC_CC_HOOK
`undef ESRC_CC_ASSERT_KILL
`undef ESRC_CC_ASSERT_ON
    assign esrc_cntr_copy_pri_o = esrc_cc_named ? esrc_cc_pri[esrc_cc_tgt][esrc_cc_lane][esrc_cc_slot] : 32'd0;
    assign esrc_cntr_copy_sec_o = esrc_cc_named ? esrc_cc_sec[esrc_cc_tgt][esrc_cc_lane][esrc_cc_slot] : 32'd0;
    assign esrc_cntr_copy_err_o = esrc_cc_named ? esrc_cc_err[esrc_cc_tgt][esrc_cc_lane][esrc_cc_slot] : 1'b0;

    // ESRC main state machine error-output inject. While
    // esrc_main_sm_err_inject_i is 1 the bench forces main_sm_err (the
    // state machine error output as entropy_source reads it) to 1. The state
    // machine is not forced, so no cause remains after the input drops.
    // After the drop the bench forces the live value (computed from the
    // unforced state) until it equals the value forced last, then releases;
    // one falling edge later the net must equal the live value. Default 0.
    function automatic logic esrc_sm_err_live_f(
        logic [entropy_src_main_sm_pkg::StateWidth-1:0] st);
        entropy_src_main_sm_pkg::state_e e;
        return ($cast(e, st) == 0) || (st == entropy_src_main_sm_pkg::Error);
    endfunction
    logic esrc_sm_err_held, esrc_sm_err_fv, esrc_sm_err_chk;
    initial begin
        esrc_sm_err_held = 1'b0;
        esrc_sm_err_fv   = 1'b0;
        esrc_sm_err_chk  = 1'b0;
    end
    always @(negedge clk_i) begin
        if (esrc_sm_err_chk &&
            (`SEP_ESRC.main_sm_err !== esrc_sm_err_live_f(`SEP_ESRC.main_sm_state)))
            $error("[tb] ESRC main_sm_err inject: net differs from the live value after the release");
        esrc_sm_err_chk = 1'b0;
        if (esrc_main_sm_err_inject_i === 1'b1) begin
            esrc_sm_err_held = 1'b1;
            esrc_sm_err_fv   = 1'b1;
            force `SEP_ESRC.main_sm_err = 1'b1;
        end else if (esrc_sm_err_held) begin
            if (esrc_sm_err_live_f(`SEP_ESRC.main_sm_state) === esrc_sm_err_fv) begin
                release `SEP_ESRC.main_sm_err;
                esrc_sm_err_held = 1'b0;
                esrc_sm_err_chk  = 1'b1;
            end else begin
                esrc_sm_err_fv = esrc_sm_err_live_f(`SEP_ESRC.main_sm_state);
                force `SEP_ESRC.main_sm_err = esrc_sm_err_fv;
            end
        end
    end

    // ------------------------------------------------------------------
    // Crypto alert sender inject.
    // ------------------------------------------------------------------
    // While crypto_alert_inject_i is 1, the alert pair (alert_p, alert_n) at
    // the input of crypto alert receiver crypto_alert_inject_idx_i
    // (u_sep_crypto.gen_alert_receivers[i].u_alert_receiver.alert_tx_i) is
    // forced to {v, v}, v = crypto_alert_inject_val_i. Both wires at one value
    // is not a differential code, so the receiver signals an integrity fail
    // into the Crypto alert source. No block can send a malformed pair, so this
    // has no frontdoor. The interrupt vector the checker reads is not forced.
    // An index above 10 forces nothing. Re-issued every clock for Verilator,
    // released when the input drops. Default 0: no force.
`define CRYPTO_ALERT_RX(i) `SEP_CORE.u_sep_crypto.gen_alert_receivers[i].u_alert_receiver.alert_tx_i
`define CRYPTO_ALERT_INJ(i) \
    if (crypto_alert_inject_i === 1'b1 && crypto_alert_inject_idx_i === 4'(i)) \
        force `CRYPTO_ALERT_RX(i) = {crypto_alert_inject_val_i, crypto_alert_inject_val_i}; \
    else \
        release `CRYPTO_ALERT_RX(i)
    always @(negedge clk_i) begin
        `CRYPTO_ALERT_INJ(0);  `CRYPTO_ALERT_INJ(1);  `CRYPTO_ALERT_INJ(2);
        `CRYPTO_ALERT_INJ(3);  `CRYPTO_ALERT_INJ(4);  `CRYPTO_ALERT_INJ(5);
        `CRYPTO_ALERT_INJ(6);  `CRYPTO_ALERT_INJ(7);  `CRYPTO_ALERT_INJ(8);
        `CRYPTO_ALERT_INJ(9);  `CRYPTO_ALERT_INJ(10);
    end
`undef CRYPTO_ALERT_INJ
`undef CRYPTO_ALERT_RX

    // ------------------------------------------------------------------
    // DMA alert sender inject.
    // ------------------------------------------------------------------
    // While dma_alert_inject_i is 1, the alert pair (alert_p, alert_n) at the
    // input of the one secure DMA alert receiver
    // (u_sep_dma_wrap.gen_alert_receivers[0].u_alert_receiver.alert_tx_i) is
    // forced to {v, v}, v = dma_alert_inject_val_i. Both wires at one value is
    // not a differential code, so the receiver signals an integrity fail into
    // dma_alert. The DMA cannot send a malformed pair, so this has no
    // frontdoor. Re-issued every clock for Verilator, released when the input
    // drops. Default 0: no force.
`define DMA_ALERT_RX `SEP_CORE.u_sep_dma_wrap.gen_alert_receivers[0].u_alert_receiver.alert_tx_i
    always @(negedge clk_i) begin
        if (dma_alert_inject_i === 1'b1)
            force `DMA_ALERT_RX = {dma_alert_inject_val_i, dma_alert_inject_val_i};
        else
            release `DMA_ALERT_RX;
    end
    assign dma_alert_rx_probe_o = `DMA_ALERT_RX;
`undef DMA_ALERT_RX

    // ------------------------------------------------------------------
    // WDT and SPI host alert sender inject.
    // ------------------------------------------------------------------
    // While wdt_alert_integ_inject_i (spi_alert_integ_inject_i) is 1, the pair
    // {alert_p, alert_n} at the input of the watchdog (SPI host) alert receiver
    // is forced to the two-bit value input. 2'b00 or 2'b11 is not a differential
    // code, so the receiver signals an integrity fail with no alert pulse. Each
    // sender always drives a differential pair, so this has no frontdoor.
    // Re-issued every clock for Verilator, released when the input drops.
    // No force unless the input is 1 (=== 1'b1); an undriven or X input forces
    // nothing.
`define WDT_ALERT_RX `SEP_CORE.u_sep_wdt_wrap.gen_alert_receivers[0].u_alert_receiver
`define SPI_ALERT_RX \
    `SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.gen_alert_receivers[0].u_alert_receiver
    always @(negedge clk_i) begin
        if (wdt_alert_integ_inject_i === 1'b1)
            force `WDT_ALERT_RX.alert_tx_i = wdt_alert_integ_inject_val_i;
        else
            release `WDT_ALERT_RX.alert_tx_i;
        if (spi_alert_integ_inject_i === 1'b1)
            force `SPI_ALERT_RX.alert_tx_i = spi_alert_integ_inject_val_i;
        else
            release `SPI_ALERT_RX.alert_tx_i;
    end
    assign wdt_alert_rx_probe_o = `WDT_ALERT_RX.alert_tx_i;
    assign wdt_alert_rx_terms_o = {`WDT_ALERT_RX.alert_o, `WDT_ALERT_RX.integ_fail_o};
    assign spi_alert_rx_probe_o = `SPI_ALERT_RX.alert_tx_i;
    assign spi_alert_rx_terms_o = {`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.alert_err_q,
                                   `SPI_ALERT_RX.alert_o, `SPI_ALERT_RX.integ_fail_o};
`undef WDT_ALERT_RX
`undef SPI_ALERT_RX

    // +sep_otbn_cmd_drop -- fault injection, off by default. Makes OTBN ignore
    // every command write, leaving the block powered, idle and error-free while
    // no program ever runs.
    //
    // This is the "the CMD store never landed" case: what an instruction-skip
    // glitch on the store produces deliberately, and what clock or reset
    // mis-sequencing produces by accident. It is worth injecting because the
    // block is indistinguishable from a completed run on STATUS (reads IDLE,
    // the state it was already in) and ERR_BITS (reads 0, nothing ran to
    // fail). INTR_STATE.done is the only signal that separates them, and
    // otbn_execute() requires it.
    logic otbn_cmd_drop_on;
    initial begin
        otbn_cmd_drop_on = $test$plusargs("sep_otbn_cmd_drop");
        if (otbn_cmd_drop_on) begin
            $display("[tb] *** FAULT INJECTION: +sep_otbn_cmd_drop -- OTBN command writes");
            $display("[tb] *** are dropped; no OTBN program will execute.");
        end
    end

// reg2hw.cmd.qe is the write-enable otbn.sv decodes CmdExecute from
// (the CmdExecute case in otbn.sv), so holding it low drops commands without disturbing
// anything else the block reports.
`define OTBN_CMD_QE \
    `SEP_CORE.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_otbn.reg2hw.cmd.qe
    always @(posedge clk_i) begin
        if (otbn_cmd_drop_on) force `OTBN_CMD_QE = 1'b0;
    end
`undef OTBN_CMD_QE

`ifdef SEP_ABR_EN
    // +sep_abr_cmd_drop -- fault injection, off by default. Makes Adams Bridge
    // ignore every ML-DSA command while ZEROIZE and every register write still
    // land, the same "command store never landed" case as +sep_otbn_cmd_drop.
    // The accelerator then never preloads MLDSA_VERIFY_RES with ~c~ and never
    // raises its command-done event, which are the evidence the ML-DSA verify
    // driver requires before it trusts a result.
    logic abr_cmd_drop_on;
    initial begin
        abr_cmd_drop_on = $test$plusargs("sep_abr_cmd_drop");
        if (abr_cmd_drop_on) begin
            $display("[tb] *** FAULT INJECTION: +sep_abr_cmd_drop -- Adams Bridge ML-DSA");
            $display("[tb] *** commands are dropped; no ML-DSA operation will start.");
        end
    end

// mldsa_cmd_reg is the command abr_ctrl decodes from MLDSA_CTRL.CTRL in its RESET
// state; ZEROIZE is a separate field, so holding the command at NONE drops commands
// while ZEROIZE and every register write still land. MLDSA_CTRL.CTRL.hwclr is
// |mldsa_cmd_reg, so the hardware clear of MLDSA_CTRL.CTRL is also held at 0.
`define ABR_MLDSA_CMD \
    `SEP_CORE.u_sep_crypto.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_top.abr_ctrl_inst.mldsa_cmd_reg
    always @(posedge clk_i) begin
        if (abr_cmd_drop_on) force `ABR_MLDSA_CMD = abr_params_pkg::MLDSA_NONE;
    end
`undef ABR_MLDSA_CMD
`endif

    // +sep_otbn_intg_flip -- error injection, off by default
    // (docs/SEP_TB_ARCH.adoc, inject exceptions). In a run with the plusarg,
    // while otbn_intg_flip_en_i is 1, every read response that the OTBN core
    // takes from the memory otbn_intg_flip_mem_i selects reaches the integrity
    // check with bit otbn_intg_flip_bit_i of the read word inverted. The force
    // points are the read data after the descrambler and ahead of the check:
    //   * 0 IMEM: imem_rdata_core, the 39-bit fetch word of the core
    //     (bit 0 to 38). A response is a core response while imem_access_core
    //     is 1.
    //   * 1 DMEM: dmem_rdata, the 312-bit word (eight 39-bit words, word w in
    //     bits 39w to 39w+38) that feeds the DMEM integrity decoders (bit 0 to
    //     311). A response is a core response while dmem_access_core is 1. The
    //     decoders check only the 39-bit words that the load reads, so the bit
    //     must be in one of them.
    // A bit index past the word flips nothing. Bus reads and the stored word
    // are not touched. The live value is rebuilt from the descrambled read
    // data, the write-collision forward and rvalid of the memory, so the
    // forced net is never its own source. Set on every falling edge
    // (Verilator snapshots a force RHS). otbn_intg_flip_count_o counts the
    // corrupted responses since the enable rose. A released net keeps its
    // forced value until its driver changes, so after a corrupted response the
    // bench forces the live value and releases the net only in a clock in
    // which the live value equals the value forced last; one falling edge after
    // the release the net must equal the live value, else the bench reports an
    // error.
`define OTBN_U `SEP_CORE.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_otbn
    localparam int unsigned OtbnDmemW = otbn_pkg::ExtWLEN;
    localparam logic [OtbnDmemW-1:0] OtbnDmemOne = {{(OtbnDmemW - 1) {1'b0}}, 1'b1};
    logic otbn_intg_flip_on;
    initial begin
        otbn_intg_flip_on = $test$plusargs("sep_otbn_intg_flip");
        if (otbn_intg_flip_on) begin
            $display("[tb] *** FAULT INJECTION: +sep_otbn_intg_flip -- OTBN memory read words");
            $display("[tb] *** flip one bit while otbn_intg_flip_en_i is 1.");
        end
    end
    logic [38:0]          otbn_imem_live, otbn_imem_val;
    logic [OtbnDmemW-1:0] otbn_dmem_live, otbn_dmem_val;
    logic                 otbn_imem_forced, otbn_dmem_forced;
    logic                 otbn_imem_rel_chk, otbn_dmem_rel_chk;
    logic [31:0]          otbn_intg_flip_cnt_q;
    initial begin
        otbn_imem_val        = '0;
        otbn_dmem_val        = '0;
        otbn_imem_forced     = 1'b0;
        otbn_dmem_forced     = 1'b0;
        otbn_imem_rel_chk    = 1'b0;
        otbn_dmem_rel_chk    = 1'b0;
        otbn_intg_flip_cnt_q = '0;
    end
    assign otbn_imem_live =
        (`OTBN_U.u_imem.rvalid_o !== 1'b1) ? '0 :
        (`OTBN_U.u_imem.wr_collision_o === 1'b1) ?
            ((`OTBN_U.u_imem.wdata_q & `OTBN_U.u_imem.wmask_q) |
             (`OTBN_U.u_imem.rdata & ~`OTBN_U.u_imem.wmask_q)) :
            `OTBN_U.u_imem.rdata;
    assign otbn_dmem_live =
        (`OTBN_U.u_dmem.rvalid_o !== 1'b1) ? '0 :
        (`OTBN_U.u_dmem.wr_collision_o === 1'b1) ?
            ((`OTBN_U.u_dmem.wdata_q & `OTBN_U.u_dmem.wmask_q) |
             (`OTBN_U.u_dmem.rdata & ~`OTBN_U.u_dmem.wmask_q)) :
            `OTBN_U.u_dmem.rdata;
    wire otbn_intg_flip_arm =
        otbn_intg_flip_on && (otbn_intg_flip_en_i === 1'b1) &&
        !$isunknown({otbn_intg_flip_mem_i, otbn_intg_flip_bit_i});
    wire otbn_imem_flip_hit =
        otbn_intg_flip_arm && (otbn_intg_flip_mem_i == 1'b0) &&
        (32'(otbn_intg_flip_bit_i) < 32'd39) && (`OTBN_U.imem_access_core === 1'b1) &&
        (`OTBN_U.u_imem.rvalid_o === 1'b1);
    wire otbn_dmem_flip_hit =
        otbn_intg_flip_arm && (otbn_intg_flip_mem_i == 1'b1) &&
        (32'(otbn_intg_flip_bit_i) < OtbnDmemW) && (`OTBN_U.dmem_access_core === 1'b1) &&
        (`OTBN_U.u_dmem.rvalid_o === 1'b1);
    always @(negedge clk_i) begin
        if (otbn_imem_rel_chk && (`OTBN_U.imem_rdata_core !== otbn_imem_live))
            $fatal(1, "[tb] +sep_otbn_intg_flip: IMEM read data differs from the live value %s",
                   "after the release");
        if (otbn_dmem_rel_chk && (`OTBN_U.dmem_rdata !== otbn_dmem_live))
            $fatal(1, "[tb] +sep_otbn_intg_flip: DMEM read data differs from the live value %s",
                   "after the release");
        otbn_imem_rel_chk = 1'b0;
        otbn_dmem_rel_chk = 1'b0;
        if (otbn_intg_flip_en_i !== 1'b1) otbn_intg_flip_cnt_q = '0;
        if (otbn_imem_flip_hit) begin
            otbn_imem_val = otbn_imem_live ^ (39'd1 << otbn_intg_flip_bit_i);
            otbn_intg_flip_cnt_q = otbn_intg_flip_cnt_q + 32'd1;
            otbn_imem_forced = 1'b1;
            force `OTBN_U.imem_rdata_core = otbn_imem_val;
        end else if (otbn_imem_forced && (otbn_imem_val !== otbn_imem_live)) begin
            otbn_imem_val = otbn_imem_live;
            force `OTBN_U.imem_rdata_core = otbn_imem_val;
        end else if (otbn_imem_forced) begin
            release `OTBN_U.imem_rdata_core;
            otbn_imem_forced  = 1'b0;
            otbn_imem_rel_chk = 1'b1;
        end
        if (otbn_dmem_flip_hit) begin
            otbn_dmem_val = otbn_dmem_live ^ (OtbnDmemOne << otbn_intg_flip_bit_i);
            otbn_intg_flip_cnt_q = otbn_intg_flip_cnt_q + 32'd1;
            otbn_dmem_forced = 1'b1;
            force `OTBN_U.dmem_rdata = otbn_dmem_val;
        end else if (otbn_dmem_forced && (otbn_dmem_val !== otbn_dmem_live)) begin
            otbn_dmem_val = otbn_dmem_live;
            force `OTBN_U.dmem_rdata = otbn_dmem_val;
        end else if (otbn_dmem_forced) begin
            release `OTBN_U.dmem_rdata;
            otbn_dmem_forced  = 1'b0;
            otbn_dmem_rel_chk = 1'b1;
        end
    end
    assign otbn_intg_flip_count_o = otbn_intg_flip_cnt_q;
`undef OTBN_U

    // Entropy datapath probe taps (compiled-in XMR reads; no --public-flat-rw).
    assign esrc_ro_enable_o     = `SEP_ESRC.u_generator_complex.jitter_ro_enable_i;
    assign esrc_decor_bytes_o   = `SEP_ESRC.u_generator_complex.entropy_stream_uncompressed_o;
    // Raw 29-bit decorrelator shift register per lane. ff_stage and the sampled
    // byte share the full entropy-source rst_ni. decor_bytes_o lags the
    // true SR reset by a full divider period, so the golden cannot derive
    // the SR phase from decor_bytes_o alone. The scoreboard seeds its golden SR from
    // this exact state once shifting is live, then free-runs the CHK1..CHK5 chain.
    // Explicit per-lane indices avoid a cross-hierarchy genvar-indexed XMR.
`define ESRC_DECOR_SR(i) \
    assign esrc_decor_sr_o[29*(i) +: 29] = \
        `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.u_decorrelator.ff_stage
    `ESRC_DECOR_SR(0);  `ESRC_DECOR_SR(1);  `ESRC_DECOR_SR(2);
    `ESRC_DECOR_SR(3);  `ESRC_DECOR_SR(4);  `ESRC_DECOR_SR(5);
    `ESRC_DECOR_SR(6);  `ESRC_DECOR_SR(7);  `ESRC_DECOR_SR(8);
    `ESRC_DECOR_SR(9);  `ESRC_DECOR_SR(10); `ESRC_DECOR_SR(11);
`undef ESRC_DECOR_SR
    assign esrc_decor_valid_o   = `SEP_ESRC.entropy_stream_valid;
    // SHA-whitener input handshake: a BIW word is hashed only when the whitener is
    // in its input phase (sha_fifo_valid && sha_fifo_ready). During its SHA compute
    // + 8-word output phase it accepts nothing and the unconnected entropy_ready_o
    // means upstream decor samples are DROPPED -- so the chain golden must be fed a
    // sample ONLY on this strobe, else its SHA 16:1 blocks misframe after block 0.
    assign esrc_whiten_push_o   = `SEP_ESRC.u_sha256_whitener.sha_fifo_valid
                                & `SEP_ESRC.u_sha256_whitener.sha_fifo_ready;
    // The word the whitener hashes on that strobe (monitor only).
    assign esrc_whiten_data_o   = `SEP_ESRC.u_sha256_whitener.sha_fifo_data.data;
    assign esrc_compress_vld_o  = `SEP_ESRC.entropy_stream_vld_o;
    assign esrc_compress_data_o = `SEP_ESRC.entropy_stream_data_o;
    assign drbg_seed_valid_o    = `SEP_DRBG.u_csrng_seed_adapter.seed_queue_valid_o;
    assign drbg_seed_word_ready_o = `SEP_DRBG.u_csrng_seed_adapter.csrng_word_ready_o;
    assign drbg_es_ack_o        = `SEP_DRBG.u_csrng.entropy_src_hw_if_i.es_ack;
    assign drbg_es_bits_o       = `SEP_DRBG.u_csrng.entropy_src_hw_if_i.es_bits;
    assign drbg_genbits_vld_o   = `SEP_DRBG.u_csrng.u_csrng_core.u_csrng_ctr_drbg.bits_vld_o;
    assign drbg_genbits_data_o  = `SEP_DRBG.u_csrng.u_csrng_core.u_csrng_ctr_drbg.bits_data_o;
    assign drbg_genbits_fips_o  = `SEP_DRBG.u_csrng.u_csrng_core.u_csrng_ctr_drbg.bits_fips_o;
    assign drbg_gen_last_o      = `SEP_DRBG.u_csrng.u_csrng_core.gen_last_q;
    // EDN hardware command port into CSRNG and the genbits that CSRNG returns on
    // it, the EDN endpoint acknowledges that push into the DRBG stream-adapter
    // FIFOs, the levels of the EDN command FIFOs, and the divided sample clock of
    // ESRC lane 0. Read-only XMR taps.
    assign edn_csrng_cmd_valid_o = `SEP_DRBG.edn_csrng_req.csrng_req_valid;
    assign edn_csrng_cmd_ready_o = `SEP_DRBG.edn_csrng_rsp.csrng_req_ready;
    assign edn_csrng_cmd_bus_o   = `SEP_DRBG.edn_csrng_req.csrng_req_bus;
    assign edn_csrng_genbits_valid_o = `SEP_DRBG.edn_csrng_rsp.genbits_valid;
    assign edn_csrng_genbits_ready_o = `SEP_DRBG.edn_csrng_req.genbits_ready;
    assign edn_csrng_genbits_bus_o   = `SEP_DRBG.edn_csrng_rsp.genbits_bus;
    assign drbg_adapter_push_o   = {`SEP_DRBG.edn_axis_endpoint_rsp[2].edn_ack,
                                    `SEP_DRBG.edn_axis_endpoint_rsp[1].edn_ack,
                                    `SEP_DRBG.edn_axis_endpoint_rsp[0].edn_ack};
    assign edn_cmd_fifo_depth_o  = {`SEP_DRBG.u_edn.u_edn_core.sfifo_gencmd_depth,
                                    `SEP_DRBG.u_edn.u_edn_core.sfifo_rescmd_depth};
    assign esrc_sample_clk_lane0_o = `SEP_ESRC.u_generator_complex.u_sampler_clocks.sample_clk_o[0];
    // ESRC FIFO downsample count, the decorrelator stream strobe after the boot
    // gate, and the divider count of lane 0. Read-only XMR taps.
    assign esrc_downsample_count_o   = `SEP_ESRC.downsample_count;
    assign esrc_stream_valid_gated_o = `SEP_ESRC.entropy_stream_valid_gated;
    assign esrc_decor_div_lane0_o    =
        `SEP_ESRC.u_generator_complex.gen_ecmplx[0].u_generator.u_decorrelator.clk_divider;
    // drbg_axil64_lane_adapter arbitration, sampled at each DUT adapter's
    // own AXI-Lite-64 port:
    // {ar_ready, w_ready, aw_ready, ar_valid, w_valid, aw_valid}.
    // Observation-only. No CSR mirrors the three-ready interlock, and a
    // frontdoor timeout names only that the access did not retire. Outside
    // the tb s_axi / m_axi ready/valid cones.
    assign drbg_csrng_axil_chan_o = {
        `SEP_DRBG.u_csrng_axil_adapter.axil64_rsp_o.ar_ready,
        `SEP_DRBG.u_csrng_axil_adapter.axil64_rsp_o.w_ready,
        `SEP_DRBG.u_csrng_axil_adapter.axil64_rsp_o.aw_ready,
        `SEP_DRBG.u_csrng_axil_adapter.axil64_req_i.ar_valid,
        `SEP_DRBG.u_csrng_axil_adapter.axil64_req_i.w_valid,
        `SEP_DRBG.u_csrng_axil_adapter.axil64_req_i.aw_valid
    };
    assign drbg_edn_axil_chan_o = {
        `SEP_DRBG.u_edn_axil_adapter.axil64_rsp_o.ar_ready,
        `SEP_DRBG.u_edn_axil_adapter.axil64_rsp_o.w_ready,
        `SEP_DRBG.u_edn_axil_adapter.axil64_rsp_o.aw_ready,
        `SEP_DRBG.u_edn_axil_adapter.axil64_req_i.ar_valid,
        `SEP_DRBG.u_edn_axil_adapter.axil64_req_i.w_valid,
        `SEP_DRBG.u_edn_axil_adapter.axil64_req_i.aw_valid
    };
    // Each DUT lane adapter's downstream request into its AXI-Lite-32 to
    // TL-UL bridge: {ar_valid, aw_valid | w_valid}. Observation-only. An
    // access the adapter refuses must leave both bits low on every cycle; no
    // CSR shows a request that the bridge then answered without error.
    assign drbg_csrng_fwd_o = {
        `SEP_DRBG.u_csrng_axil_adapter.axil32_req_o.ar_valid,
        `SEP_DRBG.u_csrng_axil_adapter.axil32_req_o.aw_valid
            | `SEP_DRBG.u_csrng_axil_adapter.axil32_req_o.w_valid
    };
    assign drbg_edn_fwd_o = {
        `SEP_DRBG.u_edn_axil_adapter.axil32_req_o.ar_valid,
        `SEP_DRBG.u_edn_axil_adapter.axil32_req_o.aw_valid
            | `SEP_DRBG.u_edn_axil_adapter.axil32_req_o.w_valid
    };

    // ---------------------------------------------------------------------
    // Port-level arbitration vehicle: a TB-owned second instance of
    // drbg_axil64_lane_adapter, driven straight from cocotb.
    //
    // The DUT's own lane adapters sit behind the crossbar, which delivers W a
    // cycle after AW and re-serializes to that order whatever a master
    // presents, so the same-cycle and W-first orderings cannot be presented
    // at a DUT adapter port from the fabric. This instance has its own reset
    // and no fabric in front of it, so every legal ordering is reachable and
    // a wedged cell is cleared by resetting the vehicle alone.
    //
    // Its axil32 side is an always-ready responder: the contract under test
    // is the 64-bit port's channel arbitration, so the downstream leg only
    // has to retire what the adapter forwards. It must not be the thing that
    // stalls, or a stall would be ambiguous.
    // ---------------------------------------------------------------------
    drbg_pkg::drbg_axil64_req_t  tbadp_req;
    drbg_pkg::drbg_axil64_resp_t tbadp_rsp;
    drbg_pkg::drbg_axil32_req_t  tbadp_req32;
    drbg_pkg::drbg_axil32_resp_t tbadp_rsp32;

    always_comb begin
        tbadp_req          = '0;
        tbadp_req.aw_valid = tbadp_aw_valid_i;
        tbadp_req.aw.addr  = tbadp_aw_addr_i;
        tbadp_req.aw.prot  = 3'(tb_pin_ones(64'(tbadp_aw_prot_i)));
        tbadp_req.w_valid  = tbadp_w_valid_i;
        tbadp_req.w.data   = tbadp_w_data_i;
        tbadp_req.w.strb   = tbadp_w_strb_i;
        tbadp_req.b_ready  = tbadp_b_ready_i;
        tbadp_req.ar_valid = tbadp_ar_valid_i;
        tbadp_req.ar.addr  = tbadp_ar_addr_i;
        tbadp_req.ar.prot  = 3'(tb_pin_ones(64'(tbadp_ar_prot_i)));
        tbadp_req.r_ready  = tbadp_r_ready_i;
    end

    assign tbadp_chan_o = {
        tbadp_rsp.ar_ready,
        tbadp_rsp.w_ready,
        tbadp_rsp.aw_ready,
        tbadp_req.ar_valid,
        tbadp_req.w_valid,
        tbadp_req.aw_valid
    };
    assign tbadp_b_valid_o = tbadp_rsp.b_valid;
    assign tbadp_r_valid_o = tbadp_rsp.r_valid;
    assign tbadp_r_data_o  = tbadp_rsp.r.data;
    // The response CODES, not just the valids. An access the adapter rejects
    // as unsupported answers SLVERR from ST_IDLE without forwarding anything,
    // and retires just as promptly as a real one -- so a control that only
    // watched the valid could not tell a live forwarding path from a rejected
    // access.
    assign tbadp_b_resp_o  = tbadp_rsp.b.resp;
    assign tbadp_r_resp_o  = tbadp_rsp.r.resp;
    // The adapter's downstream request, as the AXI-Lite-32 responder sees it.
    // A refused access must not drive it; a forwarded one must.
    assign tbadp_fwd_o     = {tbadp_req32.ar_valid,
                              tbadp_req32.aw_valid | tbadp_req32.w_valid};
    assign tbadp_fwd_prot_o = {tbadp_req32.ar.prot, tbadp_req32.aw.prot};

    // Axil32 responder. With its control pins at 0 every ready is 1: a ready
    // is not gated on the peer channel's valid, because cross-gating the
    // readys is the exact shape this vehicle exists to catch, and putting it
    // one hop downstream would make a stall ambiguous about which side
    // produced it. tbadp32_ready_stall_i holds a ready low only while a leaf
    // drives it. A write is taken when AW and W handshake in the same cycle,
    // as the adapter presents them; a read when AR handshakes.
    logic [2:0]  tbadp32_stall;
    logic [1:0]  tbadp32_bresp, tbadp32_rresp;
    logic        tbadp32_rdata_en;
    logic [31:0] tbadp32_rdata;
    assign tbadp32_stall    = 3'(tb_pin_ones(64'(tbadp32_ready_stall_i)));
    assign tbadp32_bresp    = 2'(tb_pin_ones(64'(tbadp32_bresp_i)));
    assign tbadp32_rresp    = 2'(tb_pin_ones(64'(tbadp32_rresp_i)));
    assign tbadp32_rdata_en = (tbadp32_rdata_en_i === 1'b1);
    assign tbadp32_rdata    = 32'(tb_pin_ones(64'(tbadp32_rdata_i)));
    logic tbadp32_b_pending_q, tbadp32_r_pending_q;
    always_ff @(posedge clk_i or negedge tbadp_rst_ni_i) begin
        if (!tbadp_rst_ni_i) begin
            tbadp32_b_pending_q <= 1'b0;
            tbadp32_r_pending_q <= 1'b0;
        end else begin
            tbadp32_b_pending_q <= (tbadp_req32.aw_valid && tbadp_rsp32.aw_ready
                                    && tbadp_req32.w_valid && tbadp_rsp32.w_ready)
                                   || (tbadp32_b_pending_q && !tbadp_req32.b_ready);
            tbadp32_r_pending_q <= (tbadp_req32.ar_valid && tbadp_rsp32.ar_ready)
                                   || (tbadp32_r_pending_q && !tbadp_req32.r_ready);
        end
    end
    always_comb begin
        tbadp_rsp32           = '0;
        tbadp_rsp32.aw_ready  = !tbadp32_stall[0];
        tbadp_rsp32.w_ready   = !tbadp32_stall[1];
        tbadp_rsp32.ar_ready  = !tbadp32_stall[2];
        tbadp_rsp32.b_valid   = tbadp32_b_pending_q;
        tbadp_rsp32.b.resp    = tbadp32_bresp;
        tbadp_rsp32.r_valid   = tbadp32_r_pending_q;
        tbadp_rsp32.r.data    = tbadp32_rdata_en ? tbadp32_rdata : 32'hA5A5_1234;
        tbadp_rsp32.r.resp    = tbadp32_rresp;
    end

    drbg_axil64_lane_adapter #(
        .axil64_req_t(drbg_pkg::drbg_axil64_req_t),
        .axil64_rsp_t(drbg_pkg::drbg_axil64_resp_t),
        .axil32_req_t(drbg_pkg::drbg_axil32_req_t),
        .axil32_rsp_t(drbg_pkg::drbg_axil32_resp_t)
    ) u_tbadp_vehicle (
        .clk_i                     (clk_i),
        .rst_ni                    (tbadp_rst_ni_i),
        .axil64_req_i              (tbadp_req),
        .axil64_rsp_o              (tbadp_rsp),
        .axil32_req_o              (tbadp_req32),
        .axil32_rsp_i              (tbadp_rsp32),
        .unsupported_access_pulse_o(),
        .forwarded_read_pulse_o    (),
        .forwarded_write_pulse_o   ()
    );
    // Post-EXT_TRNG_SRC_SEL-mux: the entropy actually presented to the KM (proves
    // the internal-DRBG leg was selected, not ext_trng). tvalid && tready = the KM
    // consumed a genbits word.
    assign km_entropy_tvalid_o  = `SEP_CORE.u_sep_crypto.entropy_muxed_req[0].tvalid;
    assign km_entropy_tdata_o   = `SEP_CORE.u_sep_crypto.entropy_muxed_req[0].tdata;
    // CHK5 per-sink routing golden: the crypto-leg (mux endpoint [1]) AXIS word
    // stream feeding drbg_axis_edn_adapter. tvalid && tready = one word handed to a
    // crypto endpoint (in `sep_drbg_real_sink_multi_km_aes_test` only AES
    // requests, so this equals AES's post-adapter beats in order). Each word is
    // also a CHK4 genbits-golden word (chained).
    assign axis1_tvalid_o       = `SEP_CORE.u_sep_crypto.entropy_muxed_req[1].tvalid;
    assign axis1_tready_o       = `SEP_CORE.u_sep_crypto.entropy_muxed_rsp[1].tready;
    assign axis1_tdata_o        = `SEP_CORE.u_sep_crypto.entropy_muxed_req[1].tdata;
    assign km_entropy_tready_o  = `SEP_CORE.u_sep_crypto.entropy_muxed_rsp[0].tready;
    assign km_entropy_tuser_o   = `SEP_CORE.u_sep_crypto.entropy_muxed_req[0].tuser;
    // CHK5 pool (mux endpoint [2]): pre-adapter AXIS2 + post-adapter native EDN.
    assign axis2_tvalid_o       = `SEP_CORE.u_sep_crypto.entropy_muxed_req[2].tvalid;
    assign axis2_tready_o       = `SEP_CORE.u_sep_crypto.entropy_muxed_rsp[2].tready;
    assign axis2_tdata_o        = `SEP_CORE.u_sep_crypto.entropy_muxed_req[2].tdata;
    assign pool_edn_req_o       = `SEP_CORE.u_sep_crypto.entropy_pool_edn_req_i.edn_req;
    assign pool_edn_ack_o       = `SEP_CORE.u_sep_crypto.entropy_pool_edn_rsp_o.edn_ack;
    assign pool_edn_bus_o       = `SEP_CORE.u_sep_crypto.entropy_pool_edn_rsp_o.edn_bus;
    assign pool_edn_fips_o      = `SEP_CORE.u_sep_crypto.entropy_pool_edn_rsp_o.edn_fips;

    // Per-client crypto EDN taps (post drbg_axis_edn_adapter). edn_req is the
    // client's request, edn_ack the adapter's grant pulse, edn_bus the delivered
    // 32b entropy word. Explicit per-index assigns avoid a cross-hierarchy
    // genvar-indexed XMR (same style as the ESRC decorrelator-SR probe above).
`define CRYPTO_EDN_TAP(i) \
    assign crypto_edn_req_o[i]              = `SEP_CORE.u_sep_crypto.crypto_edn_req[i].edn_req;  \
    assign crypto_edn_ack_o[i]              = `SEP_CORE.u_sep_crypto.crypto_edn_rsp[i].edn_ack;  \
    assign crypto_edn_bus_o[32*(i) +: 32]   = `SEP_CORE.u_sep_crypto.crypto_edn_rsp[i].edn_bus;  \
    assign crypto_edn_fips_o[i]             = `SEP_CORE.u_sep_crypto.crypto_edn_rsp[i].edn_fips
    `CRYPTO_EDN_TAP(0); `CRYPTO_EDN_TAP(1); `CRYPTO_EDN_TAP(2); `CRYPTO_EDN_TAP(3);
`undef CRYPTO_EDN_TAP
    assign edn_crypto_arb_req_o = `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan.arb_req;
    assign edn_crypto_arb_gnt_o = `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan.arb_gnt;

    // ------------------------------------------------------------------
    // EDN adapter ack state machine inject (+sep_edn_ack_sm_inject).
    // ------------------------------------------------------------------
    // While the plusarg is present and edn_ack_sm_inj_sel is non-zero, the
    // bench forces the state register of one edn_ack_sm to edn_ack_sm_inj_val,
    // which is not an encoding of edn_ack_sm state_e: sel 1 to 4 endpoint 0 to
    // 3 of the crypto adapter (u_axis_edn_crypto_s3c_scan), sel 5 endpoint 0 of
    // the pool adapter (u_axis_edn_pool_s3c_scan). Under SIMULATION the state
    // machine reads the behavioral state_q flop and prim_sparse_fsm_flop keeps
    // its own copy (u_state_regs.u_state_flop.q_o); both take the one value so
    // that their equivalence assertion holds. The state machine then reports
    // the illegal state on ack_sm_err_o and moves to Error, which only rst_ni
    // leaves. Software cannot place an illegal encoding in that register, so
    // the fault has no frontdoor. cocotb writes edn_ack_sm_inj_sel to start the
    // force and writes 0 to release it; the force is re-issued on every falling
    // edge for Verilator. Without the plusarg the variable has no effect.
    // Readback: edn_ack_sm_state_o and edn_adapter_err_o.
    logic        edn_ack_sm_inj_armed;
    int unsigned edn_ack_sm_inj_sel = 0;
    logic [8:0]  edn_ack_sm_inj_val = 9'h000;
    initial edn_ack_sm_inj_armed = $test$plusargs("sep_edn_ack_sm_inject");
    // The illegal state moves the state machine to Error, which
    // AxisEdnAllAckSmHealthy_A and FpvSecCmErrorStEscalate_A forbid. With
    // +sep_edn_ack_sm_assert_waive they are off for the injected adapter only,
    // from the time edn_ack_sm_inj_sel selects one of its endpoints to the next
    // rise of rst_ni: Error holds until rst_ni. The force starts on the next
    // falling edge of clk_i, after they are off. The other adapter keeps them,
    // and AckSmErrTriggersErr_A, which checks that the fault reaches err_o,
    // stays on. Verilator compiles these assertions out.
`ifndef VERILATOR
    bit edn_ack_sm_waive_plusarg;
    initial edn_ack_sm_waive_plusarg = $test$plusargs("sep_edn_ack_sm_assert_waive");
    always @(edn_ack_sm_inj_sel) begin
        if (edn_ack_sm_waive_plusarg && edn_ack_sm_inj_sel inside {[1:4]}) begin
            $display("%0t: [tb] EDN crypto adapter health checks off to rst_ni %s", $time,
                     "(+sep_edn_ack_sm_assert_waive)");
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .AxisEdnAllAckSmHealthy_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[0].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[1].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[2].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[3].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
        end
        if (edn_ack_sm_waive_plusarg && edn_ack_sm_inj_sel == 5) begin
            $display("%0t: [tb] EDN pool adapter health checks off to rst_ni %s", $time,
                     "(+sep_edn_ack_sm_assert_waive)");
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_pool_s3c_scan
                .AxisEdnAllAckSmHealthy_A);
            $assertoff(0, `SEP_CORE.u_sep_crypto.u_axis_edn_pool_s3c_scan
                .gen_ep[0].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
        end
    end
    always @(posedge rst_ni) begin
        if (edn_ack_sm_waive_plusarg) begin
            $asserton(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .AxisEdnAllAckSmHealthy_A);
            $asserton(0, `SEP_CORE.u_sep_crypto.u_axis_edn_pool_s3c_scan
                .AxisEdnAllAckSmHealthy_A);
            $asserton(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[0].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
            $asserton(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[1].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
            $asserton(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[2].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
            $asserton(0, `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan
                .gen_ep[3].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
            $asserton(0, `SEP_CORE.u_sep_crypto.u_axis_edn_pool_s3c_scan
                .gen_ep[0].u_edn_ack_sm.FpvSecCmErrorStEscalate_A);
        end
    end
`endif
`define EDN_ACK_SM_INJ(SEL, ADAPTER, EP) \
    always @(negedge clk_i) begin \
        if (edn_ack_sm_inj_armed && (edn_ack_sm_inj_sel == SEL)) begin \
            force `SEP_CORE.u_sep_crypto.ADAPTER.gen_ep[EP].u_edn_ack_sm.u_state_regs.u_state_flop.q_o = \
                edn_ack_sm_inj_val; \
            force `SEP_CORE.u_sep_crypto.ADAPTER.gen_ep[EP].u_edn_ack_sm.state_q = edn_ack_sm_inj_val; \
        end else if (edn_ack_sm_inj_armed) begin \
            release `SEP_CORE.u_sep_crypto.ADAPTER.gen_ep[EP].u_edn_ack_sm.u_state_regs.u_state_flop.q_o; \
            release `SEP_CORE.u_sep_crypto.ADAPTER.gen_ep[EP].u_edn_ack_sm.state_q; \
        end \
    end \
    assign edn_ack_sm_state_o[9*((SEL)-1) +: 9] = \
        `SEP_CORE.u_sep_crypto.ADAPTER.gen_ep[EP].u_edn_ack_sm.state_q
    // The injected encoding is not a member of state_e, which is the property
    // under test; ENUMVALUE is waived for these forces only.
    /* verilator lint_off ENUMVALUE */
    `EDN_ACK_SM_INJ(1, u_axis_edn_crypto_s3c_scan, 0);
    `EDN_ACK_SM_INJ(2, u_axis_edn_crypto_s3c_scan, 1);
    `EDN_ACK_SM_INJ(3, u_axis_edn_crypto_s3c_scan, 2);
    `EDN_ACK_SM_INJ(4, u_axis_edn_crypto_s3c_scan, 3);
    `EDN_ACK_SM_INJ(5, u_axis_edn_pool_s3c_scan, 0);
    /* verilator lint_on ENUMVALUE */
`undef EDN_ACK_SM_INJ
    assign edn_adapter_err_o = {
        `SEP_CORE.u_sep_crypto.u_axis_edn_pool_s3c_scan.err_o,
        `SEP_CORE.u_sep_crypto.u_axis_edn_crypto_s3c_scan.err_o
    };

    // Client-side EDN synchronizer taps: the prim_sync_reqack_data instance of
    // each native client (AES, KMAC, OTBN RND inside prim_edn_req, OTBN URND).
    // The client takes data_o on the clock with src_req_i && src_ack_o.
    // data_o[31:0] is edn_bus; the OTBN instances carry edn_fips in data_o[32],
    // which is not tapped.
`define EDN_SYNC_AES  `SEP_CORE.u_sep_crypto.u_aes_wrapper_s3c_scan.u_tt_aes
`define EDN_SYNC_KMAC `SEP_CORE.u_sep_crypto.u_kmac_wrapper_s3c_scan.u_tt_kmac.gen_entropy
`define EDN_SYNC_OTBN `SEP_CORE.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_otbn
    assign crypto_edn_sync_req_o[0]       = `EDN_SYNC_AES.u_prim_sync_reqack_data.src_req_i;
    assign crypto_edn_sync_ack_o[0]       = `EDN_SYNC_AES.u_prim_sync_reqack_data.src_ack_o;
    assign crypto_edn_sync_data_o[31:0]   = `EDN_SYNC_AES.u_prim_sync_reqack_data.data_o[31:0];
    assign crypto_edn_sync_req_o[1]       = `EDN_SYNC_KMAC.u_prim_sync_reqack_data.src_req_i;
    assign crypto_edn_sync_ack_o[1]       = `EDN_SYNC_KMAC.u_prim_sync_reqack_data.src_ack_o;
    assign crypto_edn_sync_data_o[63:32]  = `EDN_SYNC_KMAC.u_prim_sync_reqack_data.data_o[31:0];
    assign crypto_edn_sync_req_o[2]       =
        `EDN_SYNC_OTBN.u_prim_edn_rnd_req.u_prim_sync_reqack_data.src_req_i;
    assign crypto_edn_sync_ack_o[2]       =
        `EDN_SYNC_OTBN.u_prim_edn_rnd_req.u_prim_sync_reqack_data.src_ack_o;
    assign crypto_edn_sync_data_o[95:64]  =
        `EDN_SYNC_OTBN.u_prim_edn_rnd_req.u_prim_sync_reqack_data.data_o[31:0];
    assign crypto_edn_sync_req_o[3]       = `EDN_SYNC_OTBN.u_prim_sync_reqack_data_urnd.src_req_i;
    assign crypto_edn_sync_ack_o[3]       = `EDN_SYNC_OTBN.u_prim_sync_reqack_data_urnd.src_ack_o;
    assign crypto_edn_sync_data_o[127:96] =
        `EDN_SYNC_OTBN.u_prim_sync_reqack_data_urnd.data_o[31:0];
`undef EDN_SYNC_AES
`undef EDN_SYNC_KMAC
`undef EDN_SYNC_OTBN

    // ------------------------------------------------------------------
    // External TRNG stream driver and interrupt (top-port drives).
    // ------------------------------------------------------------------
    // The integration wrapper ties the sep inputs ext_trng_axis_req_i[2:0] and
    // ext_trng_irq_i to 0 (hw/top/sep_ip_integration.sv). The bench forces the
    // wrapper nets that carry them into sep (u_dut.ext_trng_axis_req[i],
    // u_dut.ext_trng_irq), one constant index per stream.
    //   * Stream i: while ext_trng_drive_en_i[i] is 1, tvalid, tdata and tstrb
    //     come from ext_trng_tvalid_i[i], ext_trng_tdata_i[32*i +: 32] and
    //     ext_trng_tstrb_i[4*i +: 4]. With the bit 0 the force is released and
    //     the stream keeps the wrapper tie-off.
    //   * Interrupt: while ext_trng_irq_drive_i is 1 the net is forced to 1;
    //     otherwise it is released to the wrapper tie-off 0.
    // The value is re-issued on every falling edge (Verilator snapshots a force
    // RHS), so a pin that cocotb writes after a rising edge reaches sep before
    // the next rising edge, as from a registered source. The response
    // ext_trng_axis_rsp_o is not forced. cocotb/env/sep_ext_trng_stream.py
    // drives the pins and records the beats.
    sep_crypto_pkg::ext_trng_axis_req_t ext_trng_req_drive [3];
    always_comb begin
        for (int i = 0; i < 3; i++) begin
            ext_trng_req_drive[i].tvalid = (ext_trng_tvalid_i[i] === 1'b1);
            ext_trng_req_drive[i].tdata  = ext_trng_tdata_i[32*i +: 32];
            ext_trng_req_drive[i].tstrb  = ext_trng_tstrb_i[4*i +: 4];
        end
    end
`define EXT_TRNG_DRIVE(i) \
    if (ext_trng_drive_en_i[i] === 1'b1) \
        force u_dut.ext_trng_axis_req[i] = ext_trng_req_drive[i]; \
    else \
        release u_dut.ext_trng_axis_req[i]
    always @(negedge clk_i) begin
        `EXT_TRNG_DRIVE(0); `EXT_TRNG_DRIVE(1); `EXT_TRNG_DRIVE(2);
        if (ext_trng_irq_drive_i === 1'b1) begin
            force u_dut.ext_trng_irq = 1'b1;
        end else begin
            release u_dut.ext_trng_irq;
        end
    end
`undef EXT_TRNG_DRIVE

    // External stream response monitor and the internal DRBG endpoint probe
    // (read-only). ext_trng_* is stream i at the sep port, after the drive
    // above; drbg_int_* is the internal DRBG endpoint of stream i before the
    // source mux of sep_crypto.
`define EXT_TRNG_TAP(i) \
    assign ext_trng_tvalid_o[i]          = `SEP_CORE.ext_trng_axis_req_i[i].tvalid; \
    assign ext_trng_tdata_o[32*(i) +: 32] = `SEP_CORE.ext_trng_axis_req_i[i].tdata; \
    assign ext_trng_tstrb_o[4*(i) +: 4]   = `SEP_CORE.ext_trng_axis_req_i[i].tstrb; \
    assign ext_trng_tready_o[i]          = `SEP_CORE.ext_trng_axis_rsp_o[i].tready; \
    assign drbg_int_tvalid_o[i]          = `SEP_CORE.u_sep_crypto.drbg_int_axis_req[i].tvalid; \
    assign drbg_int_tdata_o[32*(i) +: 32] = `SEP_CORE.u_sep_crypto.drbg_int_axis_req[i].tdata; \
    assign drbg_int_tuser_o[i]           = `SEP_CORE.u_sep_crypto.drbg_int_axis_req[i].tuser; \
    assign drbg_int_tready_o[i]          = `SEP_CORE.u_sep_crypto.drbg_int_axis_rsp[i].tready
    `EXT_TRNG_TAP(0); `EXT_TRNG_TAP(1); `EXT_TRNG_TAP(2);
`undef EXT_TRNG_TAP

    // ESRC and OTBN observation probes (read-only).
    //   * esrc_detune_o[i]: the effective ring-oscillator detune select of lane
    //     i (u_generator.detune: the tune FSM state with auto-tune on, else the
    //     manual detune input detune_ro_i).
    //   * esrc_sha256_status_o: the next value of SHA256_STATUS on every clock,
    //     {OUTPUT_COUNT, INPUT_COUNT, BUSY}; a register read samples it once.
    //   * otbn_status_probe_o: OTBN status_q on every clock; a STATUS read
    //     samples it once.
`define ESRC_DETUNE_TAP(i) \
    assign esrc_detune_o[i] = `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.detune
    `ESRC_DETUNE_TAP(0);  `ESRC_DETUNE_TAP(1);  `ESRC_DETUNE_TAP(2);
    `ESRC_DETUNE_TAP(3);  `ESRC_DETUNE_TAP(4);  `ESRC_DETUNE_TAP(5);
    `ESRC_DETUNE_TAP(6);  `ESRC_DETUNE_TAP(7);  `ESRC_DETUNE_TAP(8);
    `ESRC_DETUNE_TAP(9);  `ESRC_DETUNE_TAP(10); `ESRC_DETUNE_TAP(11);
`undef ESRC_DETUNE_TAP
    //   * esrc_decor_noise_o[i]: the decorrelator input bit of lane i
    //     (u_decorrelator.noise_i), the net the bench noise force drives. The
    //     FCOV lane-pattern and byte-mask points sample it.
`define ESRC_DECOR_NOISE_TAP(i) \
    assign esrc_decor_noise_o[i] = \
        `SEP_ESRC.u_generator_complex.gen_ecmplx[i].u_generator.u_decorrelator.noise_i
    `ESRC_DECOR_NOISE_TAP(0);  `ESRC_DECOR_NOISE_TAP(1);  `ESRC_DECOR_NOISE_TAP(2);
    `ESRC_DECOR_NOISE_TAP(3);  `ESRC_DECOR_NOISE_TAP(4);  `ESRC_DECOR_NOISE_TAP(5);
    `ESRC_DECOR_NOISE_TAP(6);  `ESRC_DECOR_NOISE_TAP(7);  `ESRC_DECOR_NOISE_TAP(8);
    `ESRC_DECOR_NOISE_TAP(9);  `ESRC_DECOR_NOISE_TAP(10); `ESRC_DECOR_NOISE_TAP(11);
`undef ESRC_DECOR_NOISE_TAP
    //   * esrc_window_wrap_o: the entropy_source health-test window-wrap strobe
    //     (window_wrap_pulse), 1 for the clk_i cycle that ends a window.
    assign esrc_window_wrap_o = `SEP_ESRC.window_wrap_pulse;
    assign esrc_sha256_status_o = {`SEP_ESRC.reg_in.SHA256_STATUS.OUTPUT_COUNT.next,
                                   `SEP_ESRC.reg_in.SHA256_STATUS.INPUT_COUNT.next,
                                   `SEP_ESRC.reg_in.SHA256_STATUS.BUSY.next};
    assign otbn_status_probe_o =
        8'(`SEP_CORE.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan.u_otbn.status_q);

    // KM/OTBN memory activity counters from the wrapper-internal req nets.
    // Every KM request is accepted and OTBN req=enable, so a count of the request strobe is
    // a count of accepted accesses (km uses .req/.we; otbn uses .enable/.write).
    logic [31:0] km_rom_req_cnt_q, km_sram_req_cnt_q, km_sram_wr_cnt_q, km_cpu_fetch_cnt_q;
    logic [31:0] km_rom_req_x_cnt_q;
    logic [31:0] km_kmcsr_irq_entry_cnt_q;
    logic        km_kmcsr_eoi_q;
    logic [31:0] otbn_imem_req_cnt_q, otbn_imem_wr_cnt_q;
    logic [31:0] otbn_dmem_req_cnt_q, otbn_dmem_wr_cnt_q;
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_rom_req_cnt_q    <= '0;
            km_rom_req_x_cnt_q  <= '0;
            km_sram_req_cnt_q   <= '0;
            km_sram_wr_cnt_q    <= '0;
            km_cpu_fetch_cnt_q  <= '0;
            km_kmcsr_irq_entry_cnt_q <= '0;
            km_kmcsr_eoi_q      <= 1'b0;
            otbn_imem_req_cnt_q <= '0;
            otbn_imem_wr_cnt_q  <= '0;
            otbn_dmem_req_cnt_q <= '0;
            otbn_dmem_wr_cnt_q  <= '0;
        end else begin
            if (u_dut.km_rom_mem_req.req)  km_rom_req_cnt_q  <= km_rom_req_cnt_q + 32'd1;
            // Clocks on which the KM ROM request strobe is X or Z. A 2-state simulator
            // always counts 0.
            if ($isunknown(u_dut.km_rom_mem_req.req))
                km_rom_req_x_cnt_q <= km_rom_req_x_cnt_q + 32'd1;
            // A KM CPU instruction fetch that completes, whatever its target. A ROM
            // fetch that the lockout blocks reaches no ROM request but counts here.
            if (`SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_cpu.mem_valid &&
                `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_cpu.mem_ready &&
                `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_cpu.mem_instr)
                km_cpu_fetch_cnt_q <= km_cpu_fetch_cnt_q + 32'd1;
            // A KM CPU entry into the KMCSR interrupt: the core sets eoi to the
            // interrupts it serves at handler entry, and the KMCSR line is core
            // interrupt 3 (picorv32_wrapper.sv, Picorv32KmcsrIrqBit).
            km_kmcsr_eoi_q <= `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_cpu.u_picorv32.eoi[3];
            if (`SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_cpu.u_picorv32.eoi[3] &&
                !km_kmcsr_eoi_q)
                km_kmcsr_irq_entry_cnt_q <= km_kmcsr_irq_entry_cnt_q + 32'd1;
            if (u_dut.km_sram_mem_req.req) begin
                km_sram_req_cnt_q <= km_sram_req_cnt_q + 32'd1;
                if (u_dut.km_sram_mem_req.we) km_sram_wr_cnt_q <= km_sram_wr_cnt_q + 32'd1;
            end
            if (u_dut.sep_crypto_pka_imem_sram_req.enable) begin
                otbn_imem_req_cnt_q <= otbn_imem_req_cnt_q + 32'd1;
                if (u_dut.sep_crypto_pka_imem_sram_req.write)
                    otbn_imem_wr_cnt_q <= otbn_imem_wr_cnt_q + 32'd1;
            end
            if (u_dut.sep_crypto_pka_dmem_sram_req.enable) begin
                otbn_dmem_req_cnt_q <= otbn_dmem_req_cnt_q + 32'd1;
                if (u_dut.sep_crypto_pka_dmem_sram_req.write)
                    otbn_dmem_wr_cnt_q <= otbn_dmem_wr_cnt_q + 32'd1;
            end
        end
    end
    assign km_rom_req_count_o      = km_rom_req_cnt_q;
    assign km_rom_req_x_count_o    = km_rom_req_x_cnt_q;
    assign km_sram_req_count_o     = km_sram_req_cnt_q;
    assign km_sram_write_count_o   = km_sram_wr_cnt_q;
    assign km_cpu_fetch_count_o    = km_cpu_fetch_cnt_q;
    assign km_kmcsr_irq_entry_count_o = km_kmcsr_irq_entry_cnt_q;
    assign otbn_imem_req_count_o   = otbn_imem_req_cnt_q;
    assign otbn_imem_write_count_o = otbn_imem_wr_cnt_q;
    assign otbn_dmem_req_count_o   = otbn_dmem_req_cnt_q;
    assign otbn_dmem_write_count_o = otbn_dmem_wr_cnt_q;

    // OTBN TL-UL port (sep_crypto_otbn_wrapper.sv, tl_i of u_otbn): the count of
    // accepted A-channel writes into the IMEM window whose byte mask is not
    // 4'hf. Monitor-only.
`define OTBN_TL `SEP_CORE.u_sep_crypto.u_sep_crypto_otbn_wrapper_s3c_scan
    logic [31:0] otbn_imem_tl_partial_wr_cnt_q;
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            otbn_imem_tl_partial_wr_cnt_q <= '0;
        end else if (`OTBN_TL.tl_req.a_valid && `OTBN_TL.tl_resp.a_ready &&
                     `OTBN_TL.tl_req.a_opcode != tlul_pkg::GET &&
                     `OTBN_TL.tl_req.a_mask != 4'hf &&
                     `OTBN_TL.tl_req.a_address[otbn_reg_pkg::BlockAw-1:0] >=
                         otbn_reg_pkg::OTBN_IMEM_OFFSET &&
                     `OTBN_TL.tl_req.a_address[otbn_reg_pkg::BlockAw-1:0] <
                         otbn_reg_pkg::OTBN_IMEM_OFFSET + otbn_reg_pkg::OTBN_IMEM_SIZE) begin
            otbn_imem_tl_partial_wr_cnt_q <= otbn_imem_tl_partial_wr_cnt_q + 32'd1;
        end
    end
`undef OTBN_TL
    assign otbn_imem_tl_partial_wr_count_o = otbn_imem_tl_partial_wr_cnt_q;

    // KM CPU ready-mux taps (picorv32_wrapper.sv). Per source (0 ROM, 1 SRAM,
    // 2 AXI adapter): km_ready_on_q counts the clocks with the source ready
    // high while the CPU request is valid for that source, km_ready_off_q the
    // clocks with the source ready high while it is not. The AXI-adapter write
    // capture holds the address, strobes and AXI W data of the last write
    // handshake of the adapter; km_axi_subword_wr_cnt_q counts the handshakes
    // whose strobes are not 4'hf. Monitor-only.
`define KM_RDY_CPU `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_cpu
    logic [2:0]       km_src_sel, km_src_rdy;
    logic [2:0][31:0] km_ready_on_q, km_ready_off_q;
    logic [31:0]      km_axi_wr_addr_q, km_axi_subword_wr_cnt_q;
    logic [3:0]       km_axi_wr_strb_q;
    logic [31:0]      km_axi_wr_data_q;
    assign km_src_sel = {`KM_RDY_CPU.is_periph_addr, `KM_RDY_CPU.is_sram_addr,
                         `KM_RDY_CPU.is_rom_addr} & {3{`KM_RDY_CPU.mem_valid}};
    assign km_src_rdy = {`KM_RDY_CPU.axi_adapter_mem_ready, `KM_RDY_CPU.sram_mem_ready,
                         `KM_RDY_CPU.rom_mem_ready};
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_ready_on_q           <= '0;
            km_ready_off_q          <= '0;
            km_axi_wr_addr_q        <= '0;
            km_axi_wr_strb_q        <= '0;
            km_axi_wr_data_q        <= '0;
            km_axi_subword_wr_cnt_q <= '0;
        end else begin
            for (int s = 0; s < 3; s++) begin
                if (km_src_rdy[s] && km_src_sel[s])
                    km_ready_on_q[s] <= km_ready_on_q[s] + 32'd1;
                if (km_src_rdy[s] && !km_src_sel[s])
                    km_ready_off_q[s] <= km_ready_off_q[s] + 32'd1;
            end
            if (`KM_RDY_CPU.axi_adapter_mem_valid && `KM_RDY_CPU.axi_adapter_mem_ready &&
                (|`KM_RDY_CPU.axi_adapter_mem_wstrb)) begin
                km_axi_wr_addr_q <= `KM_RDY_CPU.axi_adapter_mem_addr;
                km_axi_wr_strb_q <= `KM_RDY_CPU.axi_adapter_mem_wstrb;
                km_axi_wr_data_q <= `KM_RDY_CPU.mem_axi_wdata;
                if (`KM_RDY_CPU.axi_adapter_mem_wstrb != 4'hf)
                    km_axi_subword_wr_cnt_q <= km_axi_subword_wr_cnt_q + 32'd1;
            end
        end
    end
`undef KM_RDY_CPU
    assign km_rom_ready_on_target_count_o   = km_ready_on_q[0];
    assign km_sram_ready_on_target_count_o  = km_ready_on_q[1];
    assign km_axi_ready_on_target_count_o   = km_ready_on_q[2];
    assign km_rom_ready_off_target_count_o  = km_ready_off_q[0];
    assign km_sram_ready_off_target_count_o = km_ready_off_q[1];
    assign km_axi_ready_off_target_count_o  = km_ready_off_q[2];
    assign km_axi_wr_addr_o                 = km_axi_wr_addr_q;
    assign km_axi_wr_strb_o                 = km_axi_wr_strb_q;
    assign km_axi_wr_data_o                 = km_axi_wr_data_q;
    assign km_axi_subword_wr_count_o        = km_axi_subword_wr_cnt_q;

    // KM SRAM word 0: peek the real macro array. The KM SRAM is one unscrambled
    // prim_ram_1p_adv (sep_ip_integration.u_km_sram) addressed by word index
    // within the 32 KB SRAM window the Key Manager specification places at
    // 0x0000_8000, so base + 0 is mem[0]. Both KM ROM images store their word
    // there. The index is a hierarchical path and does not depend on that base:
    // a firmware store to the wrong window leaves mem[0] untouched and the
    // word0 compare in sep_km_mem_smoke_test fails.
    assign km_sram_word0_o =
        u_dut.u_sep_ip_integration.u_km_sram.gen_ram_inst[0].u_mem.mem[0][31:0];

    localparam int unsigned KmSramProbeWords = $bits(km_sram_probe_o) / 32;
    for (genvar i = 0; i < KmSramProbeWords; i++) begin : g_km_sram_probe
        assign km_sram_probe_o[32*i +: 32] =
            u_dut.u_sep_ip_integration.u_km_sram.gen_ram_inst[0].u_mem.mem[i][31:0];
    end

    // KM SRAM reads at the wrapper port (km_sram_mem_req, after the KM
    // scrambler). The macro answers a read on the next clock. Counts:
    //   rd_accept   reads (req && !we)
    //   rd_b2b_diff a read in the clock after a read of a different physical
    //               address (pipelined back-to-back reads)
    //   scr_rd      accepted reads while the KMCSR SRAM scrambler is enabled
    // Observation-only: continuous reads of the wrapper nets and of the KM
    // scrambler enable; drives nothing; outside the tb s_axi / m_axi
    // ready/valid cones. Reset to 0 by rst_n_int, so every leaf sees 0 or a
    // count, never X.
    logic km_sram_rd_acc, km_sram_rd_acc_q;
    logic [km_intf_pkg::KM_SRAM_MEM_ADDR_WIDTH-1:0] km_sram_rd_addr_q;
    logic [31:0] km_sram_rd_acc_cnt_q;
    logic [31:0] km_sram_rd_b2b_diff_cnt_q, km_sram_scr_rd_cnt_q;
    assign km_sram_rd_acc = (u_dut.km_sram_mem_req.req === 1'b1) &&
                            (u_dut.km_sram_mem_req.we === 1'b0);
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_sram_rd_acc_q          <= 1'b0;
            km_sram_rd_addr_q         <= '0;
            km_sram_rd_acc_cnt_q      <= '0;
            km_sram_rd_b2b_diff_cnt_q <= '0;
            km_sram_scr_rd_cnt_q      <= '0;
        end else begin
            km_sram_rd_acc_q <= km_sram_rd_acc;
            if (km_sram_rd_acc) begin
                km_sram_rd_addr_q    <= u_dut.km_sram_mem_req.addr;
                km_sram_rd_acc_cnt_q <= km_sram_rd_acc_cnt_q + 32'd1;
                if (`SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.scrambler_enable === 1'b1)
                    km_sram_scr_rd_cnt_q <= km_sram_scr_rd_cnt_q + 32'd1;
            end
            if (km_sram_rd_acc_q && km_sram_rd_acc &&
                (u_dut.km_sram_mem_req.addr != km_sram_rd_addr_q))
                km_sram_rd_b2b_diff_cnt_q <= km_sram_rd_b2b_diff_cnt_q + 32'd1;
        end
    end
    assign km_sram_rd_accept_count_o   = km_sram_rd_acc_cnt_q;
    assign km_sram_rd_b2b_diff_count_o = km_sram_rd_b2b_diff_cnt_q;
    assign km_sram_scr_rd_count_o      = km_sram_scr_rd_cnt_q;

    // KM SRAM writes accepted while the KM scrambler is enabled, at the same
    // wrapper port. The scrambler moves the address as well as the data, so a
    // scrambled store lands on a physical row the firmware cannot name. This
    // keeps the physical word address and the wrapper write data of the first
    // KmSramScrWrSlots such writes, and reads the macro array word at each kept
    // address. Observation-only: continuous reads of the wrapper nets, the KM
    // scrambler enable and the macro array; drives nothing; outside the tb
    // s_axi / m_axi ready/valid cones. Reset to 0 by rst_n_int.
    localparam int unsigned KmSramScrWrSlots = 4;
    localparam int unsigned KmSramAw = km_intf_pkg::KM_SRAM_MEM_ADDR_WIDTH;
    logic km_sram_scr_wr;
    logic [31:0] km_sram_scr_wr_cnt_q;
    logic [KmSramAw-1:0] km_sram_scr_wr_addr_q [KmSramScrWrSlots];
    logic [31:0] km_sram_scr_wr_data_q [KmSramScrWrSlots];
    assign km_sram_scr_wr = (u_dut.km_sram_mem_req.req === 1'b1) &&
                            (u_dut.km_sram_mem_req.we === 1'b1) &&
                            (`SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.scrambler_enable === 1'b1);
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_sram_scr_wr_cnt_q <= '0;
            for (int i = 0; i < KmSramScrWrSlots; i++) begin
                km_sram_scr_wr_addr_q[i] <= '0;
                km_sram_scr_wr_data_q[i] <= '0;
            end
        end else if (km_sram_scr_wr) begin
            km_sram_scr_wr_cnt_q <= km_sram_scr_wr_cnt_q + 32'd1;
            for (int i = 0; i < KmSramScrWrSlots; i++) begin
                if (km_sram_scr_wr_cnt_q == 32'(i)) begin
                    km_sram_scr_wr_addr_q[i] <= u_dut.km_sram_mem_req.addr;
                    km_sram_scr_wr_data_q[i] <= u_dut.km_sram_mem_req.wdata;
                end
            end
        end
    end
    assign km_sram_scr_wr_count_o = km_sram_scr_wr_cnt_q;
    for (genvar i = 0; i < KmSramScrWrSlots; i++) begin : g_km_sram_scr_wr
        assign km_sram_scr_wr_addr_o[KmSramAw*i +: KmSramAw] = km_sram_scr_wr_addr_q[i];
        assign km_sram_scr_wr_data_o[32*i +: 32] = km_sram_scr_wr_data_q[i];
        assign km_sram_scr_wr_cell_o[32*i +: 32] =
            u_dut.u_sep_ip_integration.u_km_sram.gen_ram_inst[0].u_mem.mem[km_sram_scr_wr_addr_q[i]][31:0];
    end

    // SEP-side KM mailbox register block (km_mailbox_sep_reg, PeakRDL
    // --err-if-bad-addr): count the write requests its own address decode
    // refuses, and keep the 5-bit block offset of the last one. The single
    // BRESP of a split 64-bit beat cannot say which half, or which block,
    // refused it; this names the block and the offset. Observation-only
    // continuous read of the regblock decode; drives nothing; outside the tb
    // s_axi / m_axi ready/valid cones. Reset to 0 by rst_n_int.
    `define KM_MBOX_SEP_REGS `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan.u_mailbox.u_sep_regs
    logic [31:0] km_mbox_sep_wr_err_cnt_q;
    logic [4:0]  km_mbox_sep_wr_err_addr_q;
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_mbox_sep_wr_err_cnt_q  <= '0;
            km_mbox_sep_wr_err_addr_q <= '0;
        end else if ((`KM_MBOX_SEP_REGS.decoded_err === 1'b1) &&
                     (`KM_MBOX_SEP_REGS.decoded_req_is_wr === 1'b1)) begin
            km_mbox_sep_wr_err_cnt_q  <= km_mbox_sep_wr_err_cnt_q + 32'd1;
            km_mbox_sep_wr_err_addr_q <= `KM_MBOX_SEP_REGS.decoded_addr;
        end
    end
    `undef KM_MBOX_SEP_REGS
    assign km_mbox_sep_wr_err_count_o = km_mbox_sep_wr_err_cnt_q;
    assign km_mbox_sep_wr_err_addr_o  = km_mbox_sep_wr_err_addr_q;

    // ------------------------------------------------------------------
    // Key Manager observation taps KM-VALID, KM-KPV, KM-CSR, KM-SRAM and
    // KM-BUS (docs/SEP_TB_ARCH.adoc, observation probes). Read-only
    // continuous reads; they drive nothing and sit outside the tb s_axi /
    // m_axi ready/valid cones.
    // ------------------------------------------------------------------
`define KM_TAP `SEP_CORE.u_sep_crypto.u_key_manager_s3c_scan
`define KM_CRY `SEP_CORE.u_sep_crypto
    // KM-VALID: engine KEY_CTRL.key_valid in DEST_VALID bit order.
    assign km_engine_key_valid_o[0] = `KM_CRY.u_hmac_wrapper_s3c_scan.hmac_keymgr_key.valid;
    assign km_engine_key_valid_o[1] = `KM_CRY.u_kmac_wrapper_s3c_scan.kmac_keymgr_key.valid;
    assign km_engine_key_valid_o[2] = `KM_CRY.u_aes_wrapper_s3c_scan.aes_keymgr_key.valid;
    assign km_engine_key_valid_o[3] =
        `KM_CRY.u_sep_crypto_otbn_wrapper_s3c_scan.otbn_keymgr_key.valid;
    // KM-SHARE: |word of each stored key-share word (layout in
    // sep_tb_signal_list.svh). The bus reads a share word as 0 whatever it holds.
    for (genvar s = 0; s < 2; s++) begin : g_km_share
        for (genvar i = 0; i < 8; i++) begin : g_word
            assign km_share_nonzero_o[8*s + i] =
                |`KM_CRY.u_hmac_wrapper_s3c_scan.hmac_keymgr_key.key[s][32*i +: 32];
            assign km_share_nonzero_o[16 + 8*s + i] =
                |`KM_CRY.u_kmac_wrapper_s3c_scan.kmac_keymgr_key.key[s][32*i +: 32];
            assign km_share_nonzero_o[32 + 8*s + i] =
                |`KM_CRY.u_aes_wrapper_s3c_scan.aes_keymgr_key.key[s][32*i +: 32];
        end
        for (genvar i = 0; i < 12; i++) begin : g_otbn_word
            assign km_share_nonzero_o[48 + 12*s + i] =
                |`KM_CRY.u_sep_crypto_otbn_wrapper_s3c_scan.otbn_keymgr_key.key[s][32*i +: 32];
        end
    end
`ifdef SEP_ABR_EN
`define KM_ABR_KEY `KM_CRY.u_sep_crypto_abr_wrapper_s3c_scan.abr_key_hwif_out
    assign km_engine_key_valid_o[4] = `KM_ABR_KEY.MLDSA_SEED.KEY_CTRL.key_valid.value;
    assign km_engine_key_valid_o[5] = `KM_ABR_KEY.MLKEM_SEED_D.KEY_CTRL.key_valid.value;
    assign km_engine_key_valid_o[6] = `KM_ABR_KEY.MLKEM_SEED_Z.KEY_CTRL.key_valid.value;
    assign km_engine_key_valid_o[7] = `KM_ABR_KEY.MLKEM_MSG.KEY_CTRL.key_valid.value;
    assign km_abr_sk_valid_o = `KM_ABR_KEY.MLKEM_SHARED_KEY.KEY_CTRL.key_valid.value;
    assign km_abr_sk_irq_status_o = `KM_ABR_KEY.MLKEM_SHARED_KEY.IRQ_STATUS.key_valid.value;
    assign km_abr_sk_irq_enable_o = `KM_ABR_KEY.MLKEM_SHARED_KEY.IRQ_ENABLE.key_valid_en.value;
    for (genvar i = 0; i < 8; i++) begin : g_km_abr_sk_key
        assign km_abr_sk_key_o[32*i +: 32] = `KM_ABR_KEY.MLKEM_SHARED_KEY.KEY[i].data.value;
    end
    for (genvar i = 0; i < 8; i++) begin : g_km_abr_share
        assign km_share_nonzero_o[72 + i] = |`KM_ABR_KEY.MLDSA_SEED.KEY_SHARE0[i].data.value;
        assign km_share_nonzero_o[80 + i] = |`KM_ABR_KEY.MLDSA_SEED.KEY_SHARE1[i].data.value;
        assign km_share_nonzero_o[88 + i] = |`KM_ABR_KEY.MLKEM_SEED_D.KEY_SHARE0[i].data.value;
        assign km_share_nonzero_o[96 + i] = |`KM_ABR_KEY.MLKEM_SEED_D.KEY_SHARE1[i].data.value;
        assign km_share_nonzero_o[104 + i] = |`KM_ABR_KEY.MLKEM_SEED_Z.KEY_SHARE0[i].data.value;
        assign km_share_nonzero_o[112 + i] = |`KM_ABR_KEY.MLKEM_SEED_Z.KEY_SHARE1[i].data.value;
        assign km_share_nonzero_o[120 + i] = |`KM_ABR_KEY.MLKEM_MSG.KEY_SHARE0[i].data.value;
        assign km_share_nonzero_o[128 + i] = |`KM_ABR_KEY.MLKEM_MSG.KEY_SHARE1[i].data.value;
    end
`undef KM_ABR_KEY
`else
    assign km_engine_key_valid_o[7:4] = '0;
    assign km_share_nonzero_o[135:72] = '0;
    assign km_abr_sk_valid_o = 1'b0;
    assign km_abr_sk_irq_status_o = 1'b0;
    assign km_abr_sk_irq_enable_o = 1'b0;
    assign km_abr_sk_key_o = '0;
`endif
    // KM-KPV: CTRL[s] {seal, erase, lock_use, lock_write} and the stored
    // KPV words.
    localparam int unsigned KmKpvSlots = int'(key_manager_addrmap_pkg::KEY_MANAGER_KPV_CTRL_NUM);
    localparam int unsigned KmKpvWords =
        KmKpvSlots * int'(key_manager_addrmap_pkg::KEY_MANAGER_KPV_KEY_ENTRY_WORD_NUM);
    for (genvar s = 0; s < KmKpvSlots; s++) begin : g_km_kpv_ctrl
        assign km_kpv_ctrl_o[4*s +: 4] = {
            `KM_TAP.u_kpv.kpv_hwif_out.CTRL[s].seal.value,
            `KM_TAP.u_kpv.kpv_hwif_out.CTRL[s].erase.value,
            `KM_TAP.u_kpv.kpv_hwif_out.CTRL[s].lock_use.value,
            `KM_TAP.u_kpv.kpv_hwif_out.CTRL[s].lock_write.value
        };
    end
    for (genvar i = 0; i < KmKpvWords; i++) begin : g_km_kpv_words
        assign km_kpv_words_o[32*i +: 32] = `KM_TAP.u_kpv.u_key_regfile.mem[i];
    end
    // KM-CSR.
`define KM_CSR_OUT `KM_TAP.u_kmcsr.hwif_out
    assign km_csr_irq_status_o = `KM_TAP.u_kmcsr.irq_status;
    assign km_csr_irq_enable_o = `KM_TAP.u_kmcsr.irq_enable;
    assign km_csr_irq_o = `KM_TAP.km_irq;
    assign km_csr_recov_err_o = `KM_CSR_OUT.RECOVERABLE_ERR.recoverable_err.value;
    assign km_csr_cold_boot_done_o = `KM_CSR_OUT.BOOT_STATUS.cold_boot_done.value;
    assign km_csr_sram_exec_mode_o = `KM_TAP.sram_exec_mode;
`define KM_OTP_FIELDS(reg_, out_) \
    assign out_ = { \
        `KM_CSR_OUT.reg_.sep_sys_id.value, `KM_CSR_OUT.reg_.sep_sip_id.value, \
        `KM_CSR_OUT.reg_.sep_chiplet_id.value, `KM_CSR_OUT.reg_.class_key.value, \
        `KM_CSR_OUT.reg_.sys_uid.value, `KM_CSR_OUT.reg_.sip_uid.value, \
        `KM_CSR_OUT.reg_.chiplet_uid.value, `KM_CSR_OUT.reg_.demotion.value, \
        `KM_CSR_OUT.reg_.life_cycle.value}
    `KM_OTP_FIELDS(OTP_READ_LOCK, km_csr_otp_read_lock_o);
    `KM_OTP_FIELDS(OTP_READ_LOCK_COLD, km_csr_otp_read_lock_cold_o);
    `KM_OTP_FIELDS(OTP_CHANGE_STATUS, km_csr_otp_change_status_o);
`undef KM_OTP_FIELDS
    assign km_csr_scrambler_key_o = `KM_CSR_OUT.SCRAMBLER_KEY.key.value;
    assign km_csr_scrambler_ctrl_o = {
        `KM_CSR_OUT.SCRAMBLER_CTRL.lock.value, `KM_CSR_OUT.SCRAMBLER_CTRL.enable.value
    };
`undef KM_CSR_OUT
    // Writes to SCRAMBLER_KEY: AW handshakes at the KMCSR port of the KM
    // crossbar with the SCRAMBLER_KEY offset. Reset to 0 by rst_n_int.
    localparam logic [31:0] KmScrKeyOff = 32'(
        key_manager_addrmap_pkg::KEY_MANAGER_KMCSR_SCRAMBLER_KEY_BASE_ADDR -
        key_manager_addrmap_pkg::KEY_MANAGER_KMCSR_BASE_ADDR);
    logic [31:0] km_scr_key_wr_cnt_q;
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_scr_key_wr_cnt_q <= '0;
        end else if ((`KM_TAP.kmcsr_req.aw_valid === 1'b1) &&
                     (`KM_TAP.kmcsr_resp.aw_ready === 1'b1) &&
                     (32'(`KM_TAP.kmcsr_req.aw.addr) % 32'h800 == KmScrKeyOff)) begin
            km_scr_key_wr_cnt_q <= km_scr_key_wr_cnt_q + 32'd1;
        end
    end
    assign km_csr_scrambler_key_wr_count_o = km_scr_key_wr_cnt_q;
    // KM-SRAM: one array word in stored form; an unknown address reads word 0.
    assign km_sram_peek_o = u_dut.u_sep_ip_integration.u_km_sram.gen_ram_inst[0].u_mem.mem[
        $isunknown(km_sram_peek_addr_i) ? 13'h0 : km_sram_peek_addr_i];
    // KM-BUS (eFuse part): efuse_req_o after the remap.
    assign km_efuse_ar_valid_o = `KM_TAP.efuse_req_o.ar_valid;
    assign km_efuse_ar_ready_o = `KM_TAP.efuse_resp_i.ar_ready;
    assign km_efuse_ar_addr_o = `KM_TAP.efuse_req_o.ar.addr;
    assign km_efuse_aw_valid_o = `KM_TAP.efuse_req_o.aw_valid;
    assign km_efuse_aw_ready_o = `KM_TAP.efuse_resp_i.aw_ready;
    assign km_efuse_aw_addr_o = `KM_TAP.efuse_req_o.aw.addr;
    // KM-BUS (key-path part): the requests on the five Key Manager key-path
    // ports of the crypto interconnect, ahead of the isolation stages: AR and
    // AW valid, ready and address, and W valid, ready, data and strobe. Index
    // i is bench isolate stage 8 + i: 0 OTBN, 1 AES, 2 HMAC, 3 KMAC, 4 ABR.
`define KM_IC `KM_CRY.u_sep_crypto_axi_interconnect
`define KM_KEY_BUS(i, req_, rsp_) \
    assign km_key_ar_valid_o[i] = `KM_IC.req_.ar_valid; \
    assign km_key_ar_ready_o[i] = `KM_IC.rsp_.ar_ready; \
    assign km_key_ar_addr_o[32*i +: 32] = 32'(`KM_IC.req_.ar.addr); \
    assign km_key_aw_valid_o[i] = `KM_IC.req_.aw_valid; \
    assign km_key_aw_ready_o[i] = `KM_IC.rsp_.aw_ready; \
    assign km_key_aw_addr_o[32*i +: 32] = 32'(`KM_IC.req_.aw.addr); \
    assign km_key_w_valid_o[i] = `KM_IC.req_.w_valid; \
    assign km_key_w_ready_o[i] = `KM_IC.rsp_.w_ready; \
    assign km_key_w_data_o[32*i +: 32] = 32'(`KM_IC.req_.w.data); \
    assign km_key_w_strb_o[4*i +: 4] = 4'(`KM_IC.req_.w.strb);
    `KM_KEY_BUS(0, otbn_key_axil_req_i, otbn_key_axil_resp_o)
    `KM_KEY_BUS(1, aes_key_axil_req_i, aes_key_axil_resp_o)
    `KM_KEY_BUS(2, hmac_key_axil_req_i, hmac_key_axil_resp_o)
    `KM_KEY_BUS(3, kmac_key_axil_req_i, kmac_key_axil_resp_o)
    `KM_KEY_BUS(4, abr_key_axil_req_i, abr_key_axil_resp_o)
`undef KM_KEY_BUS
`undef KM_IC
    // KM-OUTFIFO: fill level of the outbound FIFO of the KM mailbox, every
    // clock.
    assign km_outfifo_depth_o = 9'(`KM_TAP.u_mailbox.outbound_depth);
    // KM-INFIFO: the head word of the inbound FIFO of the KM mailbox
    // ({separator, data}; 0 while the FIFO is empty), every clock.
    assign km_infifo_head_o = 33'(`KM_TAP.u_mailbox.inbound_rdata);
    // KM-KEYREG: CPU-interface terms of the five key CSR blocks, every clock.
    // Bit i is one block: 0 OTBN, 1 AES, 2 HMAC, 3 KMAC, 4 ABR. Monitor-only.
`define KM_KEYREG(I, R) \
    assign km_keyreg_arvalid_o[I]    = R.s_axil_arvalid; \
    assign km_keyreg_arready_o[I]    = R.s_axil_arready; \
    assign km_keyreg_awvalid_o[I]    = R.s_axil_awvalid; \
    assign km_keyreg_awready_o[I]    = R.s_axil_awready; \
    assign km_keyreg_wvalid_o[I]     = R.s_axil_wvalid; \
    assign km_keyreg_wready_o[I]     = R.s_axil_wready; \
    assign km_keyreg_rvalid_o[I]     = R.s_axil_rvalid; \
    assign km_keyreg_rready_o[I]     = R.s_axil_rready; \
    assign km_keyreg_bvalid_o[I]     = R.s_axil_bvalid; \
    assign km_keyreg_bready_o[I]     = R.s_axil_bready; \
    assign km_keyreg_arbuf_o[I]      = R.axil_arvalid; \
    assign km_keyreg_awbuf_o[I]      = R.axil_awvalid; \
    assign km_keyreg_wbuf_o[I]       = R.axil_wvalid; \
    assign km_keyreg_prev_rd_o[I]    = R.axil_prev_was_rd; \
    assign km_keyreg_ar_accept_o[I]  = R.axil_ar_accept; \
    assign km_keyreg_aw_accept_o[I]  = R.axil_aw_accept; \
    assign km_keyreg_resp_acked_o[I] = R.axil_resp_acked; \
    assign km_keyreg_inflight_o[2*I +: 2] = R.axil_n_in_flight; \
    assign km_keyreg_live_o[I]       = 1'b1;
    `KM_KEYREG(0, `KM_CRY.u_sep_crypto_otbn_wrapper_s3c_scan.u_otbn_wrapper_key_reg)
    `KM_KEYREG(1, `KM_CRY.u_aes_wrapper_s3c_scan.u_aes_wrapper_key_reg)
    `KM_KEYREG(2, `KM_CRY.u_hmac_wrapper_s3c_scan.u_hmac_wrapper_key_reg)
    `KM_KEYREG(3, `KM_CRY.u_kmac_wrapper_s3c_scan.u_kmac_wrapper_key_reg)
`ifdef SEP_ABR_EN
    `KM_KEYREG(4, `KM_CRY.u_sep_crypto_abr_wrapper_s3c_scan.u_abr_key_csr)
`else
    // Without Adams Bridge the key path ends at an error slave: no CSR block to tap.
    assign {km_keyreg_arvalid_o[4], km_keyreg_arready_o[4], km_keyreg_awvalid_o[4],
            km_keyreg_awready_o[4], km_keyreg_wvalid_o[4], km_keyreg_wready_o[4],
            km_keyreg_rvalid_o[4], km_keyreg_rready_o[4], km_keyreg_bvalid_o[4],
            km_keyreg_bready_o[4], km_keyreg_arbuf_o[4], km_keyreg_awbuf_o[4],
            km_keyreg_wbuf_o[4], km_keyreg_prev_rd_o[4], km_keyreg_ar_accept_o[4],
            km_keyreg_aw_accept_o[4], km_keyreg_resp_acked_o[4]} = '0;
    assign km_keyreg_inflight_o[9:8] = '0;
    assign km_keyreg_live_o[4] = 1'b0;
`endif
`undef KM_KEYREG
    // KM-FETCH: the native memory request of the KM CPU wrapper, every clock.
    assign km_mem_valid_o = `KM_TAP.u_cpu.mem_valid;
    assign km_mem_ready_o = `KM_TAP.u_cpu.mem_ready;
    assign km_mem_instr_o = `KM_TAP.u_cpu.mem_instr;
    assign km_mem_addr_o  = `KM_TAP.u_cpu.mem_addr;
    assign km_mem_wstrb_o = `KM_TAP.u_cpu.mem_wstrb;
    // KM-WMAP: per SRAM write-lock region (KmSramRegionWords words each,
    // region r holding the logical word addresses from KmSramRegionWords*r),
    // the count of distinct words written since the bench reset or the last
    // clock with km_sram_wmap_clr_i at 1. A write counts when it leaves the
    // sep output km_sram_mem_req_o with we at 1, so a write to a locked region
    // (dropped, we at 0) does not count. The word is the logical address of
    // the KM CPU store (u_sram_if.word_addr), before the scrambler.
    // km_sram_wmap_clr_i clears bench state only. Region r is at [9*r +: 9].
    localparam int unsigned KmSramRegions = $countones(KM_CSR_SRAM_LOCK_REG_LOCK_BITS_MASK);
    localparam int unsigned KmSramRegionBits = $clog2(KmSramRegions);
    localparam int unsigned KmSramRegionWords =
        int'(key_manager_addrmap_pkg::KEY_MANAGER_SRAM_SIZE) / 4 / KmSramRegions;
    logic [8191:0]                  km_wmap_q;
    logic [KmSramRegions-1:0][8:0]  km_wmap_cnt_q;
    logic                           km_wmap_wr;
    logic [12:0]                    km_wmap_addr;
    logic [KmSramRegionBits-1:0]    km_wmap_region;
    assign km_wmap_wr   = (u_dut.km_sram_mem_req.req === 1'b1) &&
                          (u_dut.km_sram_mem_req.we === 1'b1) &&
                          !$isunknown(`KM_TAP.u_cpu.u_sram_if.word_addr);
    assign km_wmap_addr = 13'(`KM_TAP.u_cpu.u_sram_if.word_addr);
    assign km_wmap_region = KmSramRegionBits'(km_wmap_addr / KmSramRegionWords);
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_wmap_q     <= '0;
            km_wmap_cnt_q <= '0;
        end else if (km_sram_wmap_clr_i === 1'b1) begin
            km_wmap_q     <= '0;
            km_wmap_cnt_q <= '0;
        end else if (km_wmap_wr && !km_wmap_q[km_wmap_addr]) begin
            km_wmap_q[km_wmap_addr]           <= 1'b1;
            km_wmap_cnt_q[km_wmap_region] <= km_wmap_cnt_q[km_wmap_region] + 9'd1;
        end
    end
    assign km_sram_wmap_region_o = km_wmap_cnt_q;

    // KM-WMAP-JUMP: the KM-WMAP counts in the clock of the first completed KM
    // CPU instruction fetch at 0x8000 (the SRAM image entry) since the bench
    // reset or the last clock with km_sram_wmap_clr_i at 1, the KM-SRAMWR count
    // in the same clock, and a flag set by that capture. Stores of the image
    // after the jump are not in the capture.
    logic [KmSramRegions-1:0][8:0]  km_wmap_jump_q;
    logic [31:0]       km_wmap_jump_wr_q;
    logic              km_wmap_jump_seen_q;
    logic              km_wmap_jump_fetch;
    assign km_wmap_jump_fetch = (`KM_TAP.u_cpu.mem_valid === 1'b1) &&
                                (`KM_TAP.u_cpu.mem_ready === 1'b1) &&
                                (`KM_TAP.u_cpu.mem_instr === 1'b1) &&
                                (`KM_TAP.u_cpu.mem_addr === 32'h0000_8000);
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_wmap_jump_q      <= '0;
            km_wmap_jump_wr_q   <= '0;
            km_wmap_jump_seen_q <= 1'b0;
        end else if (km_sram_wmap_clr_i === 1'b1) begin
            km_wmap_jump_q      <= '0;
            km_wmap_jump_wr_q   <= '0;
            km_wmap_jump_seen_q <= 1'b0;
        end else if (km_wmap_jump_fetch && !km_wmap_jump_seen_q) begin
            km_wmap_jump_q      <= km_wmap_cnt_q;
            km_wmap_jump_wr_q   <= km_sram_wr_cnt_q;
            km_wmap_jump_seen_q <= 1'b1;
        end
    end
    assign km_sram_wmap_jump_o      = km_wmap_jump_q;
    assign km_sram_wmap_jump_seen_o = km_wmap_jump_seen_q;
    assign km_sram_wmap_jump_wr_o   = km_wmap_jump_wr_q;

    // KM-AXIV: the request valids of the KM CPU AXI4-Lite master (the port the
    // KM AXI SVA binds to), {ar_valid, aw_valid, w_valid}, the readies of the
    // same channels, and the warm reset of the KM CPU core (rst_warm_sync_n,
    // the SVA aresetn), on every clock.
    assign km_cpu_axi_valid_o = {`KM_TAP.cpu_axil_req.ar_valid,
                                 `KM_TAP.cpu_axil_req.aw_valid,
                                 `KM_TAP.cpu_axil_req.w_valid};
    assign km_cpu_axi_ready_o = {`KM_TAP.cpu_axil_resp.ar_ready,
                                 `KM_TAP.cpu_axil_resp.aw_ready,
                                 `KM_TAP.cpu_axil_resp.w_ready};
    assign km_cpu_rst_n_o     = `KM_TAP.rst_warm_sync_n;

    // KM-AXIV, slave side: bit i of each port output is master port i of the
    // KM crossbar u_xbar, the AddrMap index of km_axi_lite_xbar (0 KPV, 1 KMCSR,
    // 2 DRBG sampler, 3 mailbox, 4 OTBN, 5 AES, 6 KMAC, 7 HMAC, 8 OTP,
    // 9 Adams Bridge): the AR, AW and W handshakes (valid and ready both 1),
    // the R and B valids and the R and B handshakes, on every clock. Explicit
    // per-index assigns avoid a genvar-indexed XMR.
`define KM_AXI_PORT_TAP(i) \
    assign km_cpu_axi_port_ar_hs_o[i]  = `KM_TAP.u_xbar.xbar_mst_req[i].ar_valid & \
                                         `KM_TAP.u_xbar.xbar_mst_resp[i].ar_ready; \
    assign km_cpu_axi_port_aw_hs_o[i]  = `KM_TAP.u_xbar.xbar_mst_req[i].aw_valid & \
                                         `KM_TAP.u_xbar.xbar_mst_resp[i].aw_ready; \
    assign km_cpu_axi_port_w_hs_o[i]   = `KM_TAP.u_xbar.xbar_mst_req[i].w_valid & \
                                         `KM_TAP.u_xbar.xbar_mst_resp[i].w_ready; \
    assign km_cpu_axi_port_r_valid_o[i] = `KM_TAP.u_xbar.xbar_mst_resp[i].r_valid; \
    assign km_cpu_axi_port_b_valid_o[i] = `KM_TAP.u_xbar.xbar_mst_resp[i].b_valid; \
    assign km_cpu_axi_port_r_hs_o[i]   = `KM_TAP.u_xbar.xbar_mst_resp[i].r_valid & \
                                         `KM_TAP.u_xbar.xbar_mst_req[i].r_ready; \
    assign km_cpu_axi_port_b_hs_o[i]   = `KM_TAP.u_xbar.xbar_mst_resp[i].b_valid & \
                                         `KM_TAP.u_xbar.xbar_mst_req[i].b_ready
    `KM_AXI_PORT_TAP(0); `KM_AXI_PORT_TAP(1); `KM_AXI_PORT_TAP(2); `KM_AXI_PORT_TAP(3);
    `KM_AXI_PORT_TAP(4); `KM_AXI_PORT_TAP(5); `KM_AXI_PORT_TAP(6); `KM_AXI_PORT_TAP(7);
    `KM_AXI_PORT_TAP(8); `KM_AXI_PORT_TAP(9);
`undef KM_AXI_PORT_TAP

    // ------------------------------------------------------------------
    // HK-OTP: KM OTP input rail flip (docs/SEP_TB_ARCH.adoc, inject
    // exceptions). No legal fuse image presents a broken dual-rail word: the
    // SEP drives each field to the KM as {~value, value}. At the rise of
    // km_otp_flip_en_i the bench captures the KM input otp_data_i, XORs
    // km_otp_flip_mask_i into it and holds the KM input at that value while
    // the input stays 1. The live value is the OTP word of sep_crypto ahead of
    // the KM port. The force value is a bench variable, captured once, so the
    // forced net is never its own source. Re-issued on every falling edge
    // (Verilator snapshots a force RHS). A released net keeps its forced value
    // until its driver changes, so after the drop the bench forces the live
    // value and releases the input only in a clock in which the live value
    // equals the value forced last; one falling edge after the release the
    // input must equal the live value, else the bench reports an error.
    // km_otp_input_live_o is 1 while the KM input equals the live value.
    // Default 0: no force.
    // ------------------------------------------------------------------
    km_intf_pkg::km_otp_data_t km_otp_flip_val, km_otp_live;
    logic km_otp_flip_on, km_otp_forced, km_otp_rel_chk;
    assign km_otp_live = `SEP_CORE.u_sep_crypto.km_otp_data;
    initial begin
        km_otp_flip_on  = 1'b0;
        km_otp_forced   = 1'b0;
        km_otp_rel_chk  = 1'b0;
        km_otp_flip_val = '0;
    end
    always @(negedge clk_i) begin
        if (km_otp_rel_chk && (`KM_TAP.otp_data_i !== km_otp_live))
            $error("[tb] HK-OTP: KM OTP input differs from the live value after the release");
        km_otp_rel_chk = 1'b0;
        if (km_otp_flip_en_i === 1'b1) begin
            if (!km_otp_flip_on) begin
                km_otp_flip_on  = 1'b1;
                km_otp_flip_val = km_otp_live ^
                    ($isunknown(km_otp_flip_mask_i) ? '0 : km_otp_flip_mask_i);
                $display("[tb] KM OTP rail flip: %0d mask bits", $countones(
                         $isunknown(km_otp_flip_mask_i) ? '0 : km_otp_flip_mask_i));
            end
            force `KM_TAP.otp_data_i = km_otp_flip_val;
            km_otp_forced = 1'b1;
        end else begin
            km_otp_flip_on = 1'b0;
            if (km_otp_forced && (km_otp_flip_val !== km_otp_live)) begin
                km_otp_flip_val = km_otp_live;
                force `KM_TAP.otp_data_i = km_otp_flip_val;
            end else if (km_otp_forced) begin
                release `KM_TAP.otp_data_i;
                km_otp_forced  = 1'b0;
                km_otp_rel_chk = 1'b1;
            end
        end
    end
    assign km_otp_flip_active_o = km_otp_flip_on;
    assign km_otp_input_live_o  = (`KM_TAP.otp_data_i === km_otp_live);

    // ------------------------------------------------------------------
    // HK-STRM: DRBG sampler TVALID withdrawal (docs/SEP_TB_ARCH.adoc, inject
    // exceptions). The force point is the sampler sink TVALID (the tvalid
    // net of u_drbg_sampler); TDATA and TSTRB are not driven. While
    // km_strm_wd_arm_i is 1 the bench drives one withdrawal:
    //   * mode 0: TVALID high in the first clock with the sink TREADY low,
    //     then low for one clock, then released;
    //   * mode 1: TVALID high in the clock in which a DATA read starts (the
    //     sampler state is idle and leaves it on the next edge), then low
    //     until the state is idle again, then released.
    // The sink TREADY of the pulse clock is kept on km_strm_wd_tready_o. The
    // value is set on every falling edge (Verilator snapshots a force RHS).
    // A drop of the arm ends the force. A released net keeps its forced value
    // until its driver changes, so the bench ends a force by forcing the live
    // TVALID (the KM stream TVALID of sep_crypto, ahead of the KM port) and
    // releases the net only in a clock in which the live value equals the
    // value forced last; one falling edge after the release the net must
    // equal the live value, else the bench reports an error. Default 0: no
    // force.
    // ------------------------------------------------------------------
`define KM_SMP `KM_TAP.u_drbg_sampler
    logic [1:0] km_strm_ph;
    logic km_strm_fired_q, km_strm_tready_q;
    logic km_strm_live, km_strm_fv, km_strm_forced, km_strm_rel_chk;
    assign km_strm_live = `SEP_CORE.u_sep_crypto.entropy_muxed_req[0].tvalid;
    initial begin
        km_strm_ph       = 2'd0;
        km_strm_fired_q  = 1'b0;
        km_strm_tready_q = 1'b0;
        km_strm_fv       = 1'b0;
        km_strm_forced   = 1'b0;
        km_strm_rel_chk  = 1'b0;
    end
`define KM_STRM_FORCE(v) \
    begin km_strm_fv = (v); km_strm_forced = 1'b1; force `KM_SMP.tvalid = km_strm_fv; end
`define KM_STRM_END \
    if (km_strm_forced && (km_strm_fv !== km_strm_live)) begin \
        km_strm_fv = km_strm_live; \
        force `KM_SMP.tvalid = km_strm_fv; \
    end else if (km_strm_forced) begin \
        release `KM_SMP.tvalid; \
        km_strm_forced  = 1'b0; \
        km_strm_rel_chk = 1'b1; \
    end
    always @(negedge clk_i) begin
        if (km_strm_rel_chk && (`KM_SMP.tvalid !== km_strm_live))
            $error("[tb] HK-STRM: sampler TVALID differs from the live value after the release");
        km_strm_rel_chk = 1'b0;
        if (km_strm_wd_arm_i !== 1'b1) begin
            km_strm_ph      = 2'd0;
            km_strm_fired_q = 1'b0;
            `KM_STRM_END
        end else begin
            unique case (km_strm_ph)
                2'd0: begin
                    if (((km_strm_wd_mode_i !== 1'b1) &&
                         (`KM_SMP.drbg_axis_resp_o.tready === 1'b0)) ||
                        ((km_strm_wd_mode_i === 1'b1) && (3'(`KM_SMP.state_q) == 3'd0) &&
                         (3'(`KM_SMP.state_d) == 3'd1))) begin
                        km_strm_tready_q = (`KM_SMP.drbg_axis_resp_o.tready === 1'b1);
                        km_strm_fired_q  = 1'b1;
                        km_strm_ph       = 2'd1;
                        `KM_STRM_FORCE(1'b1)
                    end
                end
                2'd1: begin
                    km_strm_ph = 2'd2;
                    `KM_STRM_FORCE(1'b0)
                end
                2'd2: begin
                    if ((km_strm_wd_mode_i === 1'b1) && (3'(`KM_SMP.state_q) != 3'd0)) begin
                        `KM_STRM_FORCE(1'b0)
                    end else begin
                        km_strm_ph = 2'd3;
                        `KM_STRM_END
                    end
                end
                default: begin
                    `KM_STRM_END
                end
            endcase
        end
    end
    // A withdrawal breaks the AXI-Stream rule that the sampler assertion
    // KmDrbgTvalidStability_A states, so that assertion is off while the arm of
    // HK-STRM or of HK-STRM-PAT is 1 or km_drbg_wd_waive_i is 1, and on
    // otherwise. km_drbg_wd_waive_i covers a withdrawal by the external TRNG
    // stream source. Every other assertion stays on. Verilator applies
    // $assertoff to the whole design, so its builds keep the assertion on.
`ifndef VERILATOR
    bit km_drbg_wd_waive_q;
    always @(km_strm_wd_arm_i or km_strm_pat_arm_i or km_drbg_wd_waive_i) begin
        if ((km_strm_wd_arm_i === 1'b1) || (km_strm_pat_arm_i === 1'b1) ||
            (km_drbg_wd_waive_i === 1'b1))
            $assertoff(0, `KM_SMP.KmDrbgTvalidStability_A);
        else $asserton(0, `KM_SMP.KmDrbgTvalidStability_A);
        if ((km_drbg_wd_waive_i === 1'b1) != km_drbg_wd_waive_q) begin
            km_drbg_wd_waive_q = (km_drbg_wd_waive_i === 1'b1);
            $display("[tb] KmDrbgTvalidStability_A %s (km_drbg_wd_waive_i)",
                     km_drbg_wd_waive_q ? "off" : "on");
        end
    end
`endif
    assign km_strm_wd_fired_o    = km_strm_fired_q;
    assign km_strm_wd_tready_o   = km_strm_tready_q;
    assign km_strm_sink_tvalid_o = `KM_SMP.tvalid;
`undef KM_STRM_FORCE
`undef KM_STRM_END

    // ------------------------------------------------------------------
    // HK-STRM-PAT: DRBG sampler partial beat and withdrawal
    // (docs/SEP_TB_ARCH.adoc, inject exceptions). The force points are the
    // sampler sink TVALID, TDATA and TSTRB (the tvalid, tdata and tstrb nets
    // of u_drbg_sampler). While km_strm_pat_arm_i is 1 and km_strm_wd_arm_i is
    // not 1, the bench drives one sequence:
    //   1. in the first clock with the sink TREADY high: TVALID high, TDATA
    //      km_strm_pat_data_i and TSTRB 0x1, a partial beat that the sink takes;
    //   2. TVALID low until a clock with the sink TREADY low, and in that clock
    //      TVALID high with the TDATA and TSTRB of step 1;
    //   3. TVALID low for one clock: a withdrawal (TVALID high with TREADY low,
    //      then TVALID low);
    //   4. the drive ends.
    // km_strm_pat_beat_o reads 1 from the clock after step 1, and
    // km_strm_pat_fired_o from the clock after step 3, until the arm drops.
    // The value is set on every falling edge (Verilator snapshots a force RHS).
    // A drop of the arm ends the force. A released net keeps its forced value
    // until its driver changes, so the bench ends a force by forcing the live
    // values (the KM stream of sep_crypto, ahead of the KM port) and releases
    // the three nets only in a clock in which each live value equals the value
    // forced last; one falling edge after the release each net must equal its
    // live value, else the bench reports an error. Both arms at 1 is a bench
    // error, and HK-STRM-PAT then drives nothing. Default 0: no force.
    // ------------------------------------------------------------------
    logic [1:0] km_pat_ph;
    logic km_pat_beat_q, km_pat_fired_q, km_pat_forced, km_pat_rel_chk;
    logic km_pat_fv;
    logic [31:0] km_pat_fd;
    logic [3:0] km_pat_fs;
    logic km_pat_lv;
    logic [31:0] km_pat_ld;
    logic [3:0] km_pat_ls;
    assign km_pat_lv = `SEP_CORE.u_sep_crypto.entropy_muxed_req[0].tvalid;
    assign km_pat_ld = `SEP_CORE.u_sep_crypto.entropy_muxed_req[0].tdata;
    assign km_pat_ls = `SEP_CORE.u_sep_crypto.entropy_muxed_req[0].tstrb;
    initial begin
        km_pat_ph      = 2'd0;
        km_pat_beat_q  = 1'b0;
        km_pat_fired_q = 1'b0;
        km_pat_forced  = 1'b0;
        km_pat_rel_chk = 1'b0;
        km_pat_fv      = 1'b0;
        km_pat_fd      = '0;
        km_pat_fs      = '0;
    end
`define KM_PAT_FORCE(v) \
    begin \
        km_pat_fv = (v); \
        km_pat_fd = km_strm_pat_data_i; \
        km_pat_fs = 4'h1; \
        km_pat_forced = 1'b1; \
        force `KM_SMP.tvalid = km_pat_fv; \
        force `KM_SMP.tdata = km_pat_fd; \
        force `KM_SMP.tstrb = km_pat_fs; \
    end
`define KM_PAT_END \
    if (km_pat_forced && ((km_pat_fv !== km_pat_lv) || (km_pat_fd !== km_pat_ld) || \
                          (km_pat_fs !== km_pat_ls))) begin \
        km_pat_fv = km_pat_lv; \
        km_pat_fd = km_pat_ld; \
        km_pat_fs = km_pat_ls; \
        force `KM_SMP.tvalid = km_pat_fv; \
        force `KM_SMP.tdata = km_pat_fd; \
        force `KM_SMP.tstrb = km_pat_fs; \
    end else if (km_pat_forced) begin \
        release `KM_SMP.tvalid; \
        release `KM_SMP.tdata; \
        release `KM_SMP.tstrb; \
        km_pat_forced  = 1'b0; \
        km_pat_rel_chk = 1'b1; \
    end
    always @(negedge clk_i) begin
        if (km_pat_rel_chk && ((`KM_SMP.tvalid !== km_pat_lv) || (`KM_SMP.tdata !== km_pat_ld) ||
                               (`KM_SMP.tstrb !== km_pat_ls)))
            $error("[tb] HK-STRM-PAT: sampler stream differs from the live value after the release");
        km_pat_rel_chk = 1'b0;
        if ((km_strm_pat_arm_i === 1'b1) && (km_strm_wd_arm_i === 1'b1))
            $error("[tb] HK-STRM-PAT: km_strm_pat_arm_i and km_strm_wd_arm_i are both 1");
        if ((km_strm_pat_arm_i !== 1'b1) || (km_strm_wd_arm_i === 1'b1)) begin
            km_pat_ph      = 2'd0;
            km_pat_beat_q  = 1'b0;
            km_pat_fired_q = 1'b0;
            `KM_PAT_END
        end else begin
            unique case (km_pat_ph)
                2'd0: begin
                    if (`KM_SMP.drbg_axis_resp_o.tready === 1'b1) begin
                        km_pat_ph = 2'd1;
                        `KM_PAT_FORCE(1'b1)
                    end
                end
                2'd1: begin
                    km_pat_beat_q = 1'b1;
                    if (`KM_SMP.drbg_axis_resp_o.tready === 1'b0) begin
                        km_pat_ph = 2'd2;
                        `KM_PAT_FORCE(1'b1)
                    end else begin
                        `KM_PAT_FORCE(1'b0)
                    end
                end
                2'd2: begin
                    km_pat_ph = 2'd3;
                    `KM_PAT_FORCE(1'b0)
                end
                default: begin
                    km_pat_fired_q = 1'b1;
                    `KM_PAT_END
                end
            endcase
        end
    end
    assign km_strm_pat_beat_o  = km_pat_beat_q;
    assign km_strm_pat_fired_o = km_pat_fired_q;
`undef KM_PAT_FORCE
`undef KM_PAT_END
`undef KM_SMP

    // ------------------------------------------------------------------
    // HK-IRQSET: KMCSR IRQ_SET pulse (docs/SEP_TB_ARCH.adoc, inject
    // exceptions). The force point is the single-pulse IRQ_SET field outputs
    // of the KMCSR register block (hwif_out.IRQ_SET.<source>_set.value), the
    // path that a software write to IRQ_SET drives into the IRQ_STATUS hwset.
    // At the first falling edge with km_irqset_arm_i at 1 and a non-zero
    // km_irqset_mask_i, the bench drives the IRQ_SET field of each set mask
    // bit high for one clock (mask bit i is IRQ_STATUS bit i, km_csr.adoc),
    // so all sources of the mask set in one clock. One pulse per arm: a drop
    // of the arm re-arms. km_irqset_fired_o shows the pulse since the arm.
    // A released field output keeps its forced value until its driver (the
    // IRQ_SET field storage of the register block) changes, so after the
    // pulse the bench forces the live field value and releases the output
    // only in a clock in which the live value equals the value forced last;
    // one falling edge after the release the output must equal the live
    // value, else the bench reports an error. Default 0: no force.
    // ------------------------------------------------------------------
    logic [KM_CSR_IRQ_SET_REG_RSVD_SHIFT-1:0] km_irqset_drv, km_irqset_fv, km_irqset_forced,
                                              km_irqset_chk;
    logic km_irqset_fired_q;
    initial begin
        km_irqset_drv     = '0;
        km_irqset_fv      = '0;
        km_irqset_forced  = '0;
        km_irqset_chk     = '0;
        km_irqset_fired_q = 1'b0;
    end
`define KM_IRQSET_FS `KM_TAP.u_kmcsr.u_km_csr_reg.field_storage.IRQ_SET
`define KM_IRQSET(b, f) \
    if (km_irqset_chk[b] && \
        (`KM_TAP.u_kmcsr.hwif_out.IRQ_SET.f.value !== `KM_IRQSET_FS.f.value)) \
        $error("[tb] HK-IRQSET: IRQ_SET bit %0d differs from the live value after the release", b); \
    km_irqset_chk[b] = 1'b0; \
    if (km_irqset_drv[b]) begin \
        km_irqset_fv[b] = 1'b1; \
        km_irqset_forced[b] = 1'b1; \
        force `KM_TAP.u_kmcsr.hwif_out.IRQ_SET.f.value = 1'b1; \
    end else if (km_irqset_forced[b] && (km_irqset_fv[b] !== `KM_IRQSET_FS.f.value)) begin \
        km_irqset_fv[b] = `KM_IRQSET_FS.f.value; \
        if (`KM_IRQSET_FS.f.value === 1'b1) force `KM_TAP.u_kmcsr.hwif_out.IRQ_SET.f.value = 1'b1; \
        else force `KM_TAP.u_kmcsr.hwif_out.IRQ_SET.f.value = 1'b0; \
    end else if (km_irqset_forced[b]) begin \
        release `KM_TAP.u_kmcsr.hwif_out.IRQ_SET.f.value; \
        km_irqset_forced[b] = 1'b0; \
        km_irqset_chk[b] = 1'b1; \
    end
    always @(negedge clk_i) begin
        km_irqset_drv = '0;
        if (km_irqset_arm_i !== 1'b1) begin
            km_irqset_fired_q = 1'b0;
        end else if (!km_irqset_fired_q && !$isunknown(km_irqset_mask_i) &&
                     (km_irqset_mask_i != '0)) begin
            km_irqset_drv     = km_irqset_mask_i;
            km_irqset_fired_q = 1'b1;
            $display("[tb] KM IRQ_SET pulse: mask 0x%03h", km_irqset_mask_i);
        end
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_ROM_PARITY_ERR_SET_SHIFT, rom_parity_err_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_SRAM_PARITY_ERR_SET_SHIFT, sram_parity_err_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_ROM_WRITE_ERR_SET_SHIFT, rom_write_err_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_SRAM_WRITE_LOCK_ERR_SET_SHIFT, sram_write_lock_err_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_AXI_SLVERR_SET_SHIFT, axi_slverr_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_AXI_DECERR_SET_SHIFT, axi_decerr_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_DRBG_ERR_SET_SHIFT, drbg_err_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_WIPE_STATE_SET_SHIFT, wipe_state_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_OTP_CHANGE_SET_SHIFT, otp_change_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_OTP_SIGINT_SET_SHIFT, otp_sigint_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_EXEC_VIOLATION_SET_SHIFT, exec_violation_set)
        `KM_IRQSET(KM_CSR_IRQ_SET_REG_ROM_ACCESS_VIOLATION_SET_SHIFT, rom_access_violation_set)
    end
`undef KM_IRQSET
`undef KM_IRQSET_FS
    assign km_irqset_fired_o = km_irqset_fired_q;

    // KM mailbox flow-error inject. At the first falling edge with an input at
    // 1 the bench forces its detect net to 1 for one clock (bit 0
    // km_outbound_overflow_detected, bit 1 km_inbound_underflow_detected).
    // The nets drive only the hwset of the sticky STATUS and IRQ_STATUS
    // fields; the FIFOs are not forced. After the pulse the bench forces the
    // live value until it equals the value forced last, then releases; one
    // falling edge later the net must equal the live value. One pulse per
    // rise; a drop re-arms. Default 0.
`define KM_MBOX `KM_TAP.u_mailbox
    logic [1:0] km_mbox_in, km_mbox_live, km_mbox_seen, km_mbox_held, km_mbox_fv, km_mbox_chk;
    assign km_mbox_in   = {km_mbox_udf_inject_i === 1'b1, km_mbox_ovf_inject_i === 1'b1};
    assign km_mbox_live = {`KM_MBOX.km_fifo_ar_handshake && `KM_MBOX.inbound_empty,
                           `KM_MBOX.km_fifo_w_handshake && `KM_MBOX.outbound_full};
    initial begin
        km_mbox_seen = '0; km_mbox_held = '0; km_mbox_fv = '0; km_mbox_chk = '0;
    end
`define KM_MBOX_FLOW(b, net_) \
    if (km_mbox_chk[b] && (`KM_MBOX.net_ !== km_mbox_live[b])) \
        $error("[tb] KM mailbox flow inject: bit %0d differs from the live value after the release", b); \
    km_mbox_chk[b] = 1'b0; \
    if (!km_mbox_in[b]) km_mbox_seen[b] = 1'b0; \
    if (km_mbox_in[b] && !km_mbox_seen[b]) begin \
        km_mbox_seen[b] = 1'b1; km_mbox_held[b] = 1'b1; km_mbox_fv[b] = 1'b1; \
        force `KM_MBOX.net_ = 1'b1; \
    end else if (km_mbox_held[b]) begin \
        if (km_mbox_live[b] === km_mbox_fv[b]) begin \
            release `KM_MBOX.net_; km_mbox_held[b] = 1'b0; km_mbox_chk[b] = 1'b1; \
        end else begin \
            km_mbox_fv[b] = km_mbox_live[b]; force `KM_MBOX.net_ = km_mbox_fv[b]; \
        end \
    end
    always @(negedge clk_i) begin
        `KM_MBOX_FLOW(0, km_outbound_overflow_detected)
        `KM_MBOX_FLOW(1, km_inbound_underflow_detected)
    end
`undef KM_MBOX_FLOW
`undef KM_MBOX

    // ------------------------------------------------------------------
    // HK-CPUIRQ: KM CPU internal IRQ lines (docs/SEP_TB_ARCH.adoc, inject
    // exceptions). The force point is bits 1 and 2 of the irq input of the
    // PicoRV32 core in the KM CPU wrapper: the lines of the internal causes
    // (1 EBREAK or illegal instruction, 2 bus error). The wrapper drives them
    // 0 and the core sets their pending bits itself; the core latches both
    // lines, so a one-clock high level raises the interrupt. At the first
    // falling edge with km_cpuirq_arm_i at 1 and a non-zero
    // km_cpuirq_lines_i, the bench drives line 1 (mask bit 0) and line 2
    // (mask bit 1) high for one clock. Bits 3 to 5 keep their live value. One
    // pulse per arm: a drop of the arm re-arms. km_cpuirq_fired_o shows the
    // pulse since the arm, and km_cpuirq_pending_o the core pending bits 2:1,
    // so a test can show that the core took the line. A released line keeps
    // its forced value until its driver (the irq vector of the wrapper)
    // changes, so after the pulse the bench forces the live line and releases
    // it only in a clock in which the live value equals the value forced
    // last; one falling edge after the release the line must equal the live
    // value, else the bench reports an error. Default 0: no force.
    // ------------------------------------------------------------------
`define KM_CPU `KM_TAP.u_cpu
    logic [1:0] km_cpuirq_drv, km_cpuirq_live, km_cpuirq_fv, km_cpuirq_forced, km_cpuirq_chk;
    logic km_cpuirq_fired_q;
    assign km_cpuirq_live = `KM_CPU.irq_vector[2:1];
    initial begin
        km_cpuirq_drv     = '0;
        km_cpuirq_fv      = '0;
        km_cpuirq_forced  = '0;
        km_cpuirq_chk     = '0;
        km_cpuirq_fired_q = 1'b0;
    end
`define KM_CPUIRQ(b) \
    if (km_cpuirq_chk[b-1] && (`KM_CPU.u_picorv32.irq[b] !== km_cpuirq_live[b-1])) \
        $error("[tb] HK-CPUIRQ: CPU IRQ line %0d differs from the live value after the release", b); \
    km_cpuirq_chk[b-1] = 1'b0; \
    if (km_cpuirq_drv[b-1]) begin \
        km_cpuirq_fv[b-1] = 1'b1; \
        km_cpuirq_forced[b-1] = 1'b1; \
        force `KM_CPU.u_picorv32.irq[b] = 1'b1; \
    end else if (km_cpuirq_forced[b-1] && (km_cpuirq_fv[b-1] !== km_cpuirq_live[b-1])) begin \
        km_cpuirq_fv[b-1] = km_cpuirq_live[b-1]; \
        if (km_cpuirq_live[b-1] === 1'b1) force `KM_CPU.u_picorv32.irq[b] = 1'b1; \
        else force `KM_CPU.u_picorv32.irq[b] = 1'b0; \
    end else if (km_cpuirq_forced[b-1]) begin \
        release `KM_CPU.u_picorv32.irq[b]; \
        km_cpuirq_forced[b-1] = 1'b0; \
        km_cpuirq_chk[b-1] = 1'b1; \
    end
    always @(negedge clk_i) begin
        km_cpuirq_drv = '0;
        if (km_cpuirq_arm_i !== 1'b1) begin
            km_cpuirq_fired_q = 1'b0;
        end else if (!km_cpuirq_fired_q && !$isunknown(km_cpuirq_lines_i) &&
                     (km_cpuirq_lines_i != '0)) begin
            km_cpuirq_drv     = km_cpuirq_lines_i;
            km_cpuirq_fired_q = 1'b1;
            $display("[tb] KM CPU IRQ line pulse: lines 0x%0h", {km_cpuirq_lines_i, 1'b0});
        end
        // The core irq port is an input net; Verilator flags a force on it as
        // an assignment to an input (ASSIGNIN) and simulates it as written.
        /* verilator lint_off ASSIGNIN */
        `KM_CPUIRQ(1)
        `KM_CPUIRQ(2)
        /* verilator lint_on ASSIGNIN */
    end
`undef KM_CPUIRQ
    assign km_cpuirq_fired_o   = km_cpuirq_fired_q;
    assign km_cpuirq_pending_o = `KM_CPU.u_picorv32.irq_pending[2:1];

    // ------------------------------------------------------------------
    // HK-KPV: KPV KM-port read-data bit flip (docs/SEP_TB_ARCH.adoc, inject
    // exceptions). The force point is the KM-port read data of the KPV after
    // the descrambler (km_ext_rd_data of u_kpv). While km_kpv_flip_en_i is 1,
    // every KM-port read of the logical word index km_kpv_flip_index_i (slot
    // x 16 + word, the address ahead of the scrambler) returns the live read
    // data with bit km_kpv_flip_bit_i inverted. A read of a slot with
    // lock_use set and the eraser words are not touched, and the stored word
    // does not change. The live value is rebuilt from the descrambler output,
    // the register-file data and the scrambler enable, so the forced net is
    // never its own source. Set on every falling edge (Verilator snapshots a
    // force RHS). km_kpv_flip_count_o counts the corrupted reads since the
    // enable rose. A released net keeps its forced value until its driver
    // changes, so after a corrupted read the bench forces the live read data
    // and releases the net only in a clock in which the live value equals the
    // value forced last; one falling edge after the release the net must
    // equal the live value, else the bench reports an error. Default 0: no
    // force.
    // ------------------------------------------------------------------
`define KM_KPV `KM_TAP.u_kpv
    logic [31:0] km_kpv_flip_val, km_kpv_flip_cnt_q, km_kpv_live;
    logic km_kpv_flip_hit, km_kpv_forced, km_kpv_rel_chk;
    assign km_kpv_live = (`KM_KPV.km_ext_lock_use === 1'b1) ? '0 :
                         (`KM_KPV.kpv_scrambler_enable === 1'b1) ? `KM_KPV.km_scrambler_read_out :
                                                                   `KM_KPV.rf_rd_data;
    initial begin
        km_kpv_flip_val   = '0;
        km_kpv_flip_cnt_q = '0;
        km_kpv_forced     = 1'b0;
        km_kpv_rel_chk    = 1'b0;
    end
    assign km_kpv_flip_hit =
        (km_kpv_flip_en_i === 1'b1) && !$isunknown(km_kpv_flip_index_i) &&
        !$isunknown(km_kpv_flip_bit_i) && (`KM_KPV.km_ext_active === 1'b1) &&
        (`KM_KPV.km_ext_is_wr === 1'b0) && (`KM_KPV.erase_busy === 1'b0) &&
        (`KM_KPV.km_ext_lock_use === 1'b0) &&
        ({`KM_KPV.km_ext_slot, `KM_KPV.km_ext_word} == km_kpv_flip_index_i);
    always @(negedge clk_i) begin
        if (km_kpv_rel_chk && (`KM_KPV.km_ext_rd_data !== km_kpv_live))
            $error("[tb] HK-KPV: KPV read data differs from the live value after the release");
        km_kpv_rel_chk = 1'b0;
        if (km_kpv_flip_en_i !== 1'b1) km_kpv_flip_cnt_q = '0;
        if (km_kpv_flip_hit) begin
            km_kpv_flip_val = km_kpv_live ^ (32'd1 << km_kpv_flip_bit_i);
            km_kpv_flip_cnt_q = km_kpv_flip_cnt_q + 32'd1;
            km_kpv_forced = 1'b1;
            force `KM_KPV.km_ext_rd_data = km_kpv_flip_val;
        end else if (km_kpv_forced && (km_kpv_flip_val !== km_kpv_live)) begin
            km_kpv_flip_val = km_kpv_live;
            force `KM_KPV.km_ext_rd_data = km_kpv_flip_val;
        end else if (km_kpv_forced) begin
            release `KM_KPV.km_ext_rd_data;
            km_kpv_forced  = 1'b0;
            km_kpv_rel_chk = 1'b1;
        end
    end
    assign km_kpv_flip_count_o = km_kpv_flip_cnt_q;
`undef KM_KPV

    // ------------------------------------------------------------------
    // HK-PAR (error inject) on the KM ROM and SRAM macro responses at the sep
    // inputs km_rom_mem_rsp_i and km_sram_mem_rsp_i (docs/SEP_TB_ARCH.adoc,
    // inject exceptions and HDL Top ports). The live response comes from
    // inside the integration wrapper, ahead of the forced inputs: the ROM and
    // SRAM read data of sep_ip_integration. Each macro answers a read on the
    // next clock, so a response is valid in the clock after a ROM request or
    // an SRAM read.
    // A force is set on every falling edge (Verilator snapshots a force RHS).
    // A released input keeps its forced value until its driver next
    // evaluates, after the next rising edge has sampled it, so an input is
    // released only in a clock in which the live response equals the value
    // forced last; until then the bench forces the live response.
    //
    // HK-PAR. While km_par_arm_i is 1, the bench counts the read responses
    // (the clock after a ROM request or an SRAM read) of the memory
    // km_par_mem_i (0 ROM, 1 SRAM) from the rise of the arm, and on the N-th
    // response, N = km_par_n_i from 1, inverts parity bit km_par_lane_i of
    // that response for one clock. The data bits are not touched. One flip
    // per arm: a drop of the arm re-arms. km_par_fired_o shows the flip since
    // the arm, km_par_resp_count_o the responses counted since the arm, and
    // km_par_rstrb_o the byte lanes that the KM interface parity-checks on
    // the flipped response (the CPU read strobe), so a test can show that the
    // flipped lane was checked. N of 0 or an unknown control leaves the hook
    // idle.
    // ------------------------------------------------------------------
    km_intf_pkg::km_sram_mem_rsp_t km_sram_rsp_drv, km_sram_rsp_forced;
    km_intf_pkg::km_rom_mem_rsp_t km_rom_rsp_drv, km_rom_rsp_forced;
    logic km_sram_rsp_valid_q, km_rom_rsp_valid_q, km_sram_drive, km_rom_drive, km_mem_rst_ok, km_par_ok;
    logic km_sram_forced, km_rom_forced;
    logic [7:0] km_par_cnt;
    logic km_par_fired;
    logic [3:0] km_par_rstrb;
    initial begin
        km_sram_rsp_drv    = '0;
        km_rom_rsp_drv     = '0;
        km_sram_drive      = 1'b0;
        km_rom_drive       = 1'b0;
        km_sram_rsp_forced = '0;
        km_rom_rsp_forced  = '0;
        km_sram_forced     = 1'b0;
        km_rom_forced      = 1'b0;
        km_par_cnt         = '0;
        km_par_fired       = 1'b0;
        km_par_rstrb       = '0;
    end
    always_ff @(posedge clk_i or negedge rst_n_int) begin
        if (!rst_n_int) begin
            km_sram_rsp_valid_q  <= 1'b0;
            km_rom_rsp_valid_q   <= 1'b0;
        end else begin
            km_sram_rsp_valid_q  <= (u_dut.km_sram_mem_req.req === 1'b1) &&
                                    (u_dut.km_sram_mem_req.we === 1'b0);
            km_rom_rsp_valid_q   <= (u_dut.km_rom_mem_req.req === 1'b1);
        end
    end
    always @(negedge clk_i) begin
        km_mem_rst_ok = (rst_n_int === 1'b1) && (`KM_TAP.rst_cold_aasd_n === 1'b1);
        km_sram_drive = 1'b0;
        km_rom_drive = 1'b0;
        km_sram_rsp_drv.rdata = `SEP_IPI.km_sram_rdata[31:0];
        km_sram_rsp_drv.rparity = `SEP_IPI.km_sram_rdata[35:32];
        km_rom_rsp_drv.rdata = `SEP_IPI.km_rom_rdata[31:0];
        km_rom_rsp_drv.parity = `SEP_IPI.km_rom_rdata[35:32];
        // HK-PAR.
        km_par_ok = km_mem_rst_ok && !$isunknown(km_par_mem_i) && !$isunknown(km_par_lane_i) &&
                    !$isunknown(km_par_n_i) && (km_par_n_i != '0);
        if (km_par_arm_i !== 1'b1) begin
            km_par_cnt   = '0;
            km_par_fired = 1'b0;
        end else if (km_par_ok && !km_par_fired) begin
            if ((km_par_mem_i === 1'b1) && km_sram_rsp_valid_q) begin
                km_par_cnt = km_par_cnt + 8'd1;
                if (km_par_cnt == km_par_n_i) begin
                    km_sram_rsp_drv.rparity = km_sram_rsp_drv.rparity ^ (4'd1 << km_par_lane_i);
                    km_sram_drive = 1'b1;
                    km_par_fired = 1'b1;
                    km_par_rstrb = `KM_CPU.u_sram_if.rdata_rstrb_q;
                end
            end else if ((km_par_mem_i === 1'b0) && km_rom_rsp_valid_q) begin
                km_par_cnt = km_par_cnt + 8'd1;
                if (km_par_cnt == km_par_n_i) begin
                    km_rom_rsp_drv.parity = km_rom_rsp_drv.parity ^ (4'd1 << km_par_lane_i);
                    km_rom_drive = 1'b1;
                    km_par_fired = 1'b1;
                    km_par_rstrb = `KM_CPU.u_rom_if.rdata_rstrb_q;
                end
            end
            if (km_par_fired) begin
                $display("[tb] KM %s parity flip: response %0d lane %0d",
                         (km_par_mem_i === 1'b1) ? "SRAM" : "ROM", km_par_cnt, km_par_lane_i);
            end
        end
        // With no hook drive, km_sram_rsp_drv and km_rom_rsp_drv hold the live
        // response.
        if (km_sram_forced && (km_sram_rsp_drv !== km_sram_rsp_forced)) km_sram_drive = 1'b1;
        if (km_rom_forced && (km_rom_rsp_drv !== km_rom_rsp_forced)) km_rom_drive = 1'b1;
        if (km_sram_drive) begin
            force `SEP_CORE.km_sram_mem_rsp_i = km_sram_rsp_drv;
            km_sram_rsp_forced = km_sram_rsp_drv;
        end else begin
            release `SEP_CORE.km_sram_mem_rsp_i;
        end
        km_sram_forced = km_sram_drive;
        if (km_rom_drive) begin
            force `SEP_CORE.km_rom_mem_rsp_i = km_rom_rsp_drv;
            km_rom_rsp_forced = km_rom_rsp_drv;
        end else begin
            release `SEP_CORE.km_rom_mem_rsp_i;
        end
        km_rom_forced = km_rom_drive;
    end
    assign km_par_fired_o              = km_par_fired;
    assign km_par_resp_count_o         = km_par_cnt;
    assign km_par_rstrb_o              = km_par_rstrb;
`undef KM_CPU
`undef KM_CRY
`undef KM_TAP

    // Outbound mailbox responder + firmware-console/PASS-magic monitor. The
    // response control (hold, read SLVERR) is an error inject on
    // smn_outbound_axi_resp_i; both inputs are 0 unless a leaf drives them.
    sep_outbound_mbx u_mbx (
        .clk_i           (clk_i),
        .rst_ni          (rst_n_int),
        .req_i           (smn_outbound_req_w),
        .resp_o          (smn_outbound_resp_w),
        .resp_hold_i     (smn_outbound_resp_hold_i),
        .rd_slverr_i     (smn_outbound_rd_slverr_i),
        .ready_stall_i   (smn_outbound_ready_stall_i),
        .rd_addr_data_i  (smn_outbound_rd_addr_data_i),
        .bresp_i         (2'(tb_pin_ones(64'(smn_outbound_bresp_i)))),
        .rresp_i         (2'(tb_pin_ones(64'(smn_outbound_rresp_i)))),
        .rsp_user_i      (12'(tb_pin_ones(64'(smn_outbound_rsp_user_i)))),
        .rdata_xor_i     (tb_pin_ones(smn_outbound_rdata_xor_i)),
        .fw_done_o       (fw_done_o),
        .fw_pass_o       (fw_pass_o),
        .fw_char_o       (fw_char_o),
        .fw_char_valid_o (fw_char_valid_o)
    );

    // Response: present the CPU LSU demux slave response back to the cocotb master.
    assign s_axi_awready = `SEP_CORE.u_sep_cpu.lsu_axi_resp.aw_ready;
    assign s_axi_wready  = `SEP_CORE.u_sep_cpu.lsu_axi_resp.w_ready;
    assign s_axi_bid     = `SEP_CORE.u_sep_cpu.lsu_axi_resp.b.id;
    assign s_axi_bresp   = `SEP_CORE.u_sep_cpu.lsu_axi_resp.b.resp;
    assign s_axi_buser   = `SEP_CORE.u_sep_cpu.lsu_axi_resp.b.user;
    assign s_axi_bvalid  = `SEP_CORE.u_sep_cpu.lsu_axi_resp.b_valid;
    assign s_axi_arready = `SEP_CORE.u_sep_cpu.lsu_axi_resp.ar_ready;
    assign s_axi_rid     = `SEP_CORE.u_sep_cpu.lsu_axi_resp.r.id;
    assign s_axi_rdata   = `SEP_CORE.u_sep_cpu.lsu_axi_resp.r.data;
    assign s_axi_rresp   = `SEP_CORE.u_sep_cpu.lsu_axi_resp.r.resp;
    assign s_axi_rlast   = `SEP_CORE.u_sep_cpu.lsu_axi_resp.r.last;
    assign s_axi_ruser   = `SEP_CORE.u_sep_cpu.lsu_axi_resp.r.user;
    assign s_axi_rvalid  = `SEP_CORE.u_sep_cpu.lsu_axi_resp.r_valid;

    // ------------------------------------------------------------------
    // AXI protocol checkers (hw/common/dv/vip/ocah_axi_vip/sva).
    //
    // Passive readers on the two TB-driven AXI4 buses. They assert the AMBA
    // IHI 0022 rules the VIP implements: handshake stability, VALID held
    // until READY, X/Z hygiene, burst and size legality, WRAP alignment, the
    // 4KB boundary, WLAST position, WSTRB lane legality, response-before-
    // request ordering, and ID outstanding tracking. They drive nothing.
    //
    // Both buses carry TB-sourced stimulus, so a failure here is a stimulus
    // bug in the VIP or a sequence rather than a DUT bug.
    //
    // The two-state rules use `OCAH_SVA_RULE (ocah_sva_macros.svh), which is
    // live on every SIMULATION compile, so they run on both simulators; a
    // build under Verilator evaluates assertions unless it passes
    // --no-assert, and the SEP targets pass none. The X-hygiene rules are
    // gated by OCAH_INC_ASSERT (hw/common/assert), which Verilator does not
    // define, so they run under VCS only.
    //
    // m_axi ties en_i high: it is TB-driven in both run modes. s_axi is gated
    // by the run mode, for the reason stated at its instance. A test that needs
    // a further suppression window drives a TB signal here, never drops the
    // instance.
    // ------------------------------------------------------------------
    // Single-beat WRAP inject (+sep_axi_wrap_len1_inject; error inject,
    // docs/SEP_TB_ARCH.adoc). A WRAP burst with AxLEN = 0 is not a legal AXI4
    // length, so the WRAP-length rule of the checker fires on it. With the
    // plusarg, the checker of a master sees AxBURST = INCR on an AW or AR with
    // AxBURST = WRAP and AxLEN = 0, so it tracks that request as a single-beat
    // burst and checks every other rule on it; the DUT gets the WRAP burst. The
    // owner leaf drives that burst as error injection.
    bit axi_wrap_len1_inject = $test$plusargs("sep_axi_wrap_len1_inject");
    function automatic logic [1:0] sva_burst(input logic [1:0] burst, input logic [7:0] len);
        return (axi_wrap_len1_inject && burst == 2'b10 && len == 8'd0) ? 2'b01 : burst;
    endfunction

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (56),
        .DATA_WIDTH (64),
        .ID_WIDTH   (6),
        // Room for every write the inbound chain holds while BREADY is low.
        .MAX_OUTSTANDING (32)
    ) u_m_axi_sva (                       // external SMN inbound master
        .aclk    (clk_i),
        .aresetn (rst_ni),
        .en_i    (1'b1),
        .awid    (m_axi_awid),
        .awaddr  (m_axi_awaddr),
        .awlen   (m_axi_awlen),
        .awsize  (m_axi_awsize),
        .awburst (sva_burst(m_axi_awburst, m_axi_awlen)),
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
        .arburst (sva_burst(m_axi_arburst, m_axi_arlen)),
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

    // The s_axi checker watches the CPU-LSU splice, which the TB drives only on
    // the stub build. Under +cpu_boot the EL2 owns that bus, so the checker
    // would be judging the core's own traffic rather than TB stimulus. Static
    // initialisation resolves before any initial block, so the value is settled
    // before the first assertion samples. m_axi stays armed in both modes: it is
    // TB-driven throughout. The SV-UVM shape ANDs in the sep_tb_if runtime
    // enable, so a scenario holds the checker off through the interface.
    bit s_axi_sva_en = !$test$plusargs("cpu_boot");

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (3),
        // Room for every request the outbound chain holds under a held target.
        .MAX_OUTSTANDING (32)
    ) u_s_axi_sva (                       // CPU LSU master (TB-driven when !cpu_boot)
        .aclk    (clk_i),
        .aresetn (rst_ni),
`ifdef UVM
        .en_i    (s_axi_sva_en && u_tb_if.axi_sva_en),
`else
        .en_i    (s_axi_sva_en),
`endif
        .awid    (s_axi_awid),
        .awaddr  (s_axi_awaddr),
        .awlen   (s_axi_awlen),
        .awsize  (s_axi_awsize),
        .awburst (sva_burst(s_axi_awburst, s_axi_awlen)),
        .awlock  (s_axi_awlock),
        .awprot  (s_axi_awprot),
        .awvalid (s_axi_awvalid),
        .awready (s_axi_awready),
        .wdata   (s_axi_wdata),
        .wstrb   (s_axi_wstrb),
        .wlast   (s_axi_wlast),
        .wvalid  (s_axi_wvalid),
        .wready  (s_axi_wready),
        .bid     (s_axi_bid),
        .bresp   (s_axi_bresp),
        .bvalid  (s_axi_bvalid),
        .bready  (s_axi_bready),
        .arid    (s_axi_arid),
        .araddr  (s_axi_araddr),
        .arlen   (s_axi_arlen),
        .arsize  (s_axi_arsize),
        .arburst (sva_burst(s_axi_arburst, s_axi_arlen)),
        .arlock  (s_axi_arlock),
        .arprot  (s_axi_arprot),
        .arvalid (s_axi_arvalid),
        .arready (s_axi_arready),
        .rid     (s_axi_rid),
        .rdata   (s_axi_rdata),
        .rresp   (s_axi_rresp),
        .rlast   (s_axi_rlast),
        .rvalid  (s_axi_rvalid),
        .rready  (s_axi_rready)
    );

    // ------------------------------------------------------------------
    // Key Manager internal AXI-Lite, CPU side. Every access KM firmware makes
    // to KPV, KMCSR, the DRBG sampler and the mailbox crosses this one port:
    // the KM crossbar has a single slave port wired to the internal picorv32,
    // so no testbench master can reach it.
    //
    // Bound rather than instantiated, so the port names resolve in the Key
    // Manager's own scope. Passive: it needs no stimulus and adds none.
    // IS_LITE=1 drops the burst, ID and exclusive rules an AXI-Lite port does
    // not carry.
    //
    // Enabled only once the warm reset is a known 0 or 1. That reset is
    // conditioned and synchronised, so it reads X until the first clock edge,
    // and comparing VALID against a low reset has no meaning while the reset
    // itself is unknown.
    //
    // This checks PROTOCOL, not data. A register that accepts a write, answers
    // OKAY and stores nothing breaks no rule here, so a green run is not
    // evidence that a KM register write landed.
    //
    // MASTER_SYNC_RESET=1: the AXI reset rule (IHI 0022, A3.1.2) requires
    // ARVALID, AWVALID and WVALID low during reset and gives no timing for
    // reset entry. The KM CPU master is graded with a one-edge entry window:
    // the valids may be high on the first edge that samples the KM CPU reset
    // low and must be low from the next edge on. The cold reset asserts
    // asynchronously and the warm reset on a clock edge
    // (hw/ip/key_manager/doc/architecture.adoc:182-188, Reset Conditioning).
    bind key_manager ocah_axi_sva #(
        .MASTER_SYNC_RESET (1'b1),
        .IS_LITE    (1'b1),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (32),
        .ID_WIDTH   (1)
    ) u_km_axil_sva (
        .aclk    (clk_i),
        .aresetn (rst_warm_sync_n),
        // Names resolve in key_manager. The warm reset is conditioned and
        // synchronised and the CPU's valids follow it, so both read X before
        // the first edge; comparing VALID against a low reset says nothing
        // while either is undefined.
        .en_i    (!$isunknown(rst_warm_sync_n)
                  && !$isunknown(cpu_axil_req.aw_valid)
                  && !$isunknown(cpu_axil_req.ar_valid)),
        .awid    (1'b0),
        .awaddr  (cpu_axil_req.aw.addr),
        .awlen   (8'd0),
        .awsize  (3'd2),
        .awburst (2'b01),
        .awlock  (1'b0),
        .awprot  (cpu_axil_req.aw.prot),
        .awvalid (cpu_axil_req.aw_valid),
        .awready (cpu_axil_resp.aw_ready),
        .wdata   (cpu_axil_req.w.data),
        .wstrb   (cpu_axil_req.w.strb),
        .wlast   (1'b1),
        .wvalid  (cpu_axil_req.w_valid),
        .wready  (cpu_axil_resp.w_ready),
        .bid     (1'b0),
        .bresp   (cpu_axil_resp.b.resp),
        .bvalid  (cpu_axil_resp.b_valid),
        .bready  (cpu_axil_req.b_ready),
        .arid    (1'b0),
        .araddr  (cpu_axil_req.ar.addr),
        .arlen   (8'd0),
        .arsize  (3'd2),
        .arburst (2'b01),
        .arlock  (1'b0),
        .arprot  (cpu_axil_req.ar.prot),
        .arvalid (cpu_axil_req.ar_valid),
        .arready (cpu_axil_resp.ar_ready),
        .rid     (1'b0),
        .rdata   (cpu_axil_resp.r.data),
        .rresp   (cpu_axil_resp.r.resp),
        .rlast   (1'b1),
        .rvalid  (cpu_axil_resp.r_valid),
        .rready  (cpu_axil_req.r_ready)
    );

    // Pin map of an ocah_axi_sva instance onto one AXI request/response struct
    // pair, and one AW or AR handshake on that pair. Shared by the AXI
    // checkers below.
`define SEP_AXI_SVA_PORTS(REQ, RSP)                                         \
        .aclk    (clk_i),                                                   \
        .aresetn (rst_ni),                                                  \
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

`define SEP_AXI_HS(REQ, RSP) \
        (((REQ.aw_valid && RSP.aw_ready) || (REQ.ar_valid && RSP.ar_ready)) === 1'b1)

`ifndef SEP_CPU_STUB
    // ------------------------------------------------------------------
    // VeeR EL2 AXI ports, at the core side of sep_cpu (before the local alias
    // remap and the demuxes). hw/sys/sep/doc/cpu.adoc names the IFU, LSU and
    // debug system-bus masters AXI4 and the DMA slave port the crossbar's
    // cpu_tcm target into the ICCM and DCCM. Each instance grades both sides
    // of its port: on the three masters the core drives AW, W, AR and the B
    // and R readies; on the DMA port the core answers B and R and the SEP
    // fabric is the master.
    //
    // aresetn is the SEP system reset rst_ni on every port. The checker is the
    // normal (asynchronous-reset) version: VALID is low on every edge that
    // samples rst_ni low (IHI 0022 A3.1.2). The core side of the LSU, IFU and
    // DMA ports, and the sep_cpu demuxes and IFU error slave that answer B and
    // R on the LSU and IFU ports, reset on sep_cpu_reset_n, which a CPU-only
    // reset (watchdog) drives low with rst_ni high. The VeeR IFU and LSU bus
    // logic also resets on a debug-module core reset (ndmreset) with rst_ni
    // high. Those resets are outside aresetn: no reset rule grades them, and
    // a transaction open at one of them stays in the checker's outstanding
    // tracking until the next rst_ni.
    //
    // On only under +cpu_boot, where the core runs firmware. Runs without it
    // on this target are not graded here, including those that drive the
    // debug system-bus or DMA slave port from the testbench. Held off while
    // rst_ni is X, before the first reset drive.
    //
    // This checks PROTOCOL, not data: a read that returns wrong data breaks no
    // rule here.
    bit cpu_axi_sva_en = $test$plusargs("cpu_boot");

`ifdef UVM
`define SEP_CPU_AXI_SVA_EN (cpu_axi_sva_en && !$isunknown(rst_ni) && u_tb_if.axi_sva_en)
`else
`define SEP_CPU_AXI_SVA_EN (cpu_axi_sva_en && !$isunknown(rst_ni))
`endif

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (3)
    ) u_cpu_lsu_axi_sva (                 // VeeR LSU master
        .en_i (`SEP_CPU_AXI_SVA_EN),
        `SEP_AXI_SVA_PORTS(`SEP_CORE.u_sep_cpu.lsu_axi_req_raw,
                               `SEP_CORE.u_sep_cpu.lsu_axi_resp_raw)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (3)
    ) u_cpu_ifu_axi_sva (                 // VeeR IFU master
        .en_i (`SEP_CPU_AXI_SVA_EN),
        `SEP_AXI_SVA_PORTS(`SEP_CORE.u_sep_cpu.ifu_axi_req_raw,
                               `SEP_CORE.u_sep_cpu.ifu_axi_resp_raw)
    );

    // The system-bus master logic resets on the debug reset (dbg_rstb_i), not
    // rst_ni, so a request open across a SEP system reset fires the reset rule
    // here. Before its own reset first acts, its request valids are X. The
    // checker arms on the edge after the first edge that samples dbg_rstb_i
    // low, and then stays armed.
    bit cpu_sb_axi_sva_armed;
    always_ff @(posedge clk_i)
        if (dbg_rstb_i === 1'b0)
            cpu_sb_axi_sva_armed <= 1'b1;

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (3)
    ) u_cpu_sb_axi_sva (                  // VeeR debug system-bus master
        .en_i (`SEP_CPU_AXI_SVA_EN && cpu_sb_axi_sva_armed),
        `SEP_AXI_SVA_PORTS(`SEP_CORE.u_sep_cpu.dbg_axi_req_raw,
                               `SEP_CORE.u_sep_cpu.dbg_axi_resp_raw)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (6)
    ) u_cpu_tcm_axi_sva (                 // VeeR DMA slave port (ICCM, DCCM)
        .en_i (`SEP_CPU_AXI_SVA_EN),
        `SEP_AXI_SVA_PORTS(`SEP_CORE.u_sep_cpu.cpu_tcm_axi_req_i,
                               `SEP_CORE.u_sep_cpu.cpu_tcm_axi_resp_o)
    );

    // AW and AR handshakes each checker graded. A test that names a port with
    // +axi_sva_need_<lsu|ifu|sb|tcm> fails when that count is zero. With
    // +cpu_boot, a run that never arms the system-bus checker fails. Both
    // checks are in the final block below, which Verilator does not compile.
    // The checkers' two-state rules run on both simulators; their X-hygiene
    // rules need a four-state simulator (ocah_axi_sva.sv header).
    int unsigned cpu_axi_hs_lsu, cpu_axi_hs_ifu, cpu_axi_hs_sb, cpu_axi_hs_tcm;
    always_ff @(posedge clk_i) begin
        if (`SEP_CPU_AXI_SVA_EN && `SEP_AXI_HS(`SEP_CORE.u_sep_cpu.lsu_axi_req_raw,
                                                   `SEP_CORE.u_sep_cpu.lsu_axi_resp_raw))
            cpu_axi_hs_lsu <= cpu_axi_hs_lsu + 1;
        if (`SEP_CPU_AXI_SVA_EN && `SEP_AXI_HS(`SEP_CORE.u_sep_cpu.ifu_axi_req_raw,
                                                   `SEP_CORE.u_sep_cpu.ifu_axi_resp_raw))
            cpu_axi_hs_ifu <= cpu_axi_hs_ifu + 1;
        if (`SEP_CPU_AXI_SVA_EN && cpu_sb_axi_sva_armed &&
            `SEP_AXI_HS(`SEP_CORE.u_sep_cpu.dbg_axi_req_raw,
                            `SEP_CORE.u_sep_cpu.dbg_axi_resp_raw))
            cpu_axi_hs_sb <= cpu_axi_hs_sb + 1;
        if (`SEP_CPU_AXI_SVA_EN && `SEP_AXI_HS(`SEP_CORE.u_sep_cpu.cpu_tcm_axi_req_i,
                                                   `SEP_CORE.u_sep_cpu.cpu_tcm_axi_resp_o))
            cpu_axi_hs_tcm <= cpu_axi_hs_tcm + 1;
    end
`ifndef VERILATOR
    final begin
        if (cpu_axi_sva_en && !cpu_sb_axi_sva_armed)
            $error("u_cpu_sb_axi_sva: never armed (no edge sampled dbg_rstb_i low)");
        if ($test$plusargs("axi_sva_need_lsu") && cpu_axi_hs_lsu == 0)
            $error("u_cpu_lsu_axi_sva: +axi_sva_need_lsu, but no AW or AR handshake was graded");
        if ($test$plusargs("axi_sva_need_ifu") && cpu_axi_hs_ifu == 0)
            $error("u_cpu_ifu_axi_sva: +axi_sva_need_ifu, but no AW or AR handshake was graded");
        if ($test$plusargs("axi_sva_need_sb") && cpu_axi_hs_sb == 0)
            $error("u_cpu_sb_axi_sva: +axi_sva_need_sb, but no AW or AR handshake was graded");
        if ($test$plusargs("axi_sva_need_tcm") && cpu_axi_hs_tcm == 0)
            $error("u_cpu_tcm_axi_sva: +axi_sva_need_tcm, but no AW or AR handshake was graded");
    end
`endif

`undef SEP_CPU_AXI_SVA_EN
`endif  // SEP_CPU_STUB

    // ------------------------------------------------------------------
    // SEP AXI masters outside the CPU: the secure DMA engine into the local
    // crossbar, and the three outbound ports (SMN outbound after the outbound
    // filter, the SMC aperture after the alias remap, and the external
    // aperture after its axi_cut into u_sep_ip_integration). They exist in
    // every build and run mode, so these checkers are on in every run once
    // rst_ni is known. On the SMN and SMC ports the TB models answer B and R,
    // so those checkers also grade the models. On the external port the TB
    // responder answers under +sep_ext_port_responder; without it the DECERR
    // error slave in u_sep_ip_integration answers.
    //
    // aresetn is rst_ni. The DMA engine and the SMN and SMC request logic
    // reset on sep_reset_n, which a SEP reset from software or JTAG drives low
    // with rst_ni high. That reset is outside aresetn: no reset rule grades
    // it, and a transaction open at that reset stays in the checker's
    // outstanding tracking until the next rst_ni.
    //
    // This checks PROTOCOL, not data.
`ifdef UVM
`define SEP_AXI_SVA_ON (!$isunknown(rst_ni) && u_tb_if.axi_sva_en)
`else
`define SEP_AXI_SVA_ON (!$isunknown(rst_ni))
`endif

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (3)
    ) u_dma_axi_sva (                     // secure DMA master into the crossbar
        .en_i (`SEP_AXI_SVA_ON),
        `SEP_AXI_SVA_PORTS(`SEP_CORE.dma_axi_req, `SEP_CORE.dma_axi_resp)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (56),
        .DATA_WIDTH (64),
        .ID_WIDTH   (8),
        // Room for every request the outbound chain holds under a held target.
        .MAX_OUTSTANDING (32)
    ) u_smn_out_axi_sva (                 // SMN outbound port
        .en_i (`SEP_AXI_SVA_ON),
        `SEP_AXI_SVA_PORTS(smn_outbound_req_w, smn_outbound_resp_w)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (56),
        .DATA_WIDTH (64),
        .ID_WIDTH   (6)
    ) u_smc_out_axi_sva (                 // SMC aperture port
        .en_i (`SEP_AXI_SVA_ON),
        `SEP_AXI_SVA_PORTS(ext_to_smc_req_w, ext_to_smc_resp_w)
    );

    ocah_axi_sva #(
        .IS_LITE    (1'b0),
        .ADDR_WIDTH (32),
        .DATA_WIDTH (64),
        .ID_WIDTH   (6)
    ) u_ext_out_axi_sva (                 // external aperture into u_sep_ip_integration
        .en_i (`SEP_AXI_SVA_ON),
        `SEP_AXI_SVA_PORTS(u_dut.axi_extension_axi_req, u_dut.axi_extension_axi_resp)
    );

    // AW and AR handshakes each checker graded. A test that names a port with
    // +axi_sva_need_<dma|smn|smc|ext> fails when that count is zero (VCS only:
    // the final block below is not compiled on Verilator).
    int unsigned axi_hs_dma, axi_hs_smn, axi_hs_smc, axi_hs_ext;
    always_ff @(posedge clk_i) begin
        if (`SEP_AXI_SVA_ON && `SEP_AXI_HS(`SEP_CORE.dma_axi_req, `SEP_CORE.dma_axi_resp))
            axi_hs_dma <= axi_hs_dma + 1;
        if (`SEP_AXI_SVA_ON && `SEP_AXI_HS(smn_outbound_req_w, smn_outbound_resp_w))
            axi_hs_smn <= axi_hs_smn + 1;
        if (`SEP_AXI_SVA_ON && `SEP_AXI_HS(ext_to_smc_req_w, ext_to_smc_resp_w))
            axi_hs_smc <= axi_hs_smc + 1;
        if (`SEP_AXI_SVA_ON && `SEP_AXI_HS(u_dut.axi_extension_axi_req,
                                           u_dut.axi_extension_axi_resp))
            axi_hs_ext <= axi_hs_ext + 1;
    end
`ifndef VERILATOR
    final begin
        if ($test$plusargs("axi_sva_need_dma") && axi_hs_dma == 0)
            $error("u_dma_axi_sva: +axi_sva_need_dma, but no AW or AR handshake was graded");
        if ($test$plusargs("axi_sva_need_smn") && axi_hs_smn == 0)
            $error("u_smn_out_axi_sva: +axi_sva_need_smn, but no AW or AR handshake was graded");
        if ($test$plusargs("axi_sva_need_smc") && axi_hs_smc == 0)
            $error("u_smc_out_axi_sva: +axi_sva_need_smc, but no AW or AR handshake was graded");
        if ($test$plusargs("axi_sva_need_ext") && axi_hs_ext == 0)
            $error("u_ext_out_axi_sva: +axi_sva_need_ext, but no AW or AR handshake was graded");
    end
`endif

`undef SEP_AXI_SVA_ON
`undef SEP_AXI_HS
`undef SEP_AXI_SVA_PORTS


`ifdef UVM
    // ------------------------------------------------------------------
    // SV-UVM harness (`--dut sep --framework uvm`): the four clocks, the
    // shared-VIP interface instances on the CPU-LSU splice, quiescent
    // tie-offs for every other cocotb-driven stimulus pin, uvm_config_db
    // publication, and run_test(). Compiled only when the native uvm flow
    // defines UVM; the cocotb flow sees only the ported module above.
    // ------------------------------------------------------------------
    import uvm_pkg::*;

    sep_tb_if u_tb_if ();

    // Four free-running clocks with the periods the env publishes on
    // sep_tb_if (cocotb SepEnvCfg parity: sys 1.25 ns, WDT 5000 ns,
    // entropy sample 3 ns, reference 10 ns).
    initial begin
        clk_i                     = 1'b0;
        clk_wdt_i                 = 1'b0;
        entropy_rosc_sample_clk_i = 1'b0;
        clk_ref_i                 = 1'b0;
    end
    always #(u_tb_if.sys_clk_period_ns * 0.5ns) clk_i = ~clk_i;
    always #(u_tb_if.wdt_clk_period_ns * 0.5ns) clk_wdt_i = ~clk_wdt_i;
    always #(u_tb_if.entropy_clk_period_ns * 0.5ns)
        entropy_rosc_sample_clk_i = ~entropy_rosc_sample_clk_i;
    always #(u_tb_if.ref_clk_period_ns * 0.5ns) clk_ref_i = ~clk_ref_i;

    // The primary reset and the boot/run controls are test-sequenced through
    // sep_tb_if; the fabric-release and reset observables are mirrored back
    // for the sequences and the scoreboard.
    assign rst_ni              = u_tb_if.rst_n;
    assign ext_boot_seq_done_i = u_tb_if.ext_boot_seq_done;
    assign mpc_reset_run_req   = u_tb_if.mpc_reset_run_req;
    assign wdt_rst_ni_i        = u_tb_if.wdt_rst_n;
    assign dbg_rstb_i          = u_tb_if.dbg_rstb;
    assign test_en_strap_i     = u_tb_if.test_en_strap;
    assign u_tb_if.fuse_sense_done              = sep_fuse_sense_done_o;
    assign u_tb_if.sep_reset_n                  = dbg_sep_reset_n_o;
    assign u_tb_if.sep_cpu_reset_n              = sep_cpu_reset_n_o;
    assign u_tb_if.sram_init_done               = pr_sram_init_done_o;
    assign u_tb_if.secure_tm                    = secure_tm_o;
    assign u_tb_if.dbg_disable_smc_otp_jtag2axi = dbg_disable_smc_otp_jtag2axi_o;
    assign u_tb_if.dbg_disable_sep_otp_jtag2axi = dbg_disable_sep_otp_jtag2axi_o;

    // Reset assertion counter: the scoreboard predictors re-baseline their
    // CSR shadows on it.
    logic [31:0] rst_assert_count = '0;
    always @(negedge rst_ni) rst_assert_count <= rst_assert_count + 32'd1;
    assign u_tb_if.rst_assert_count = rst_assert_count;

    // Observation probes the sequences read through sep_tb_if.
    assign u_tb_if.sep_internal_interrupts   = sep_internal_interrupts_probe_o;
    assign u_tb_if.efuse_shadow              = efuse_shadow_probe_o;
    assign u_tb_if.otbn_imem_req_count       = otbn_imem_req_count_o;
    assign u_tb_if.otbn_imem_write_count     = otbn_imem_write_count_o;
    assign u_tb_if.otbn_dmem_req_count       = otbn_dmem_req_count_o;
    assign u_tb_if.otbn_dmem_write_count     = otbn_dmem_write_count_o;
    assign u_tb_if.km_rom_req_count          = km_rom_req_count_o;
    assign u_tb_if.km_sram_probe             = km_sram_probe_o;
    assign u_tb_if.km_sram_rd_accept_count   = km_sram_rd_accept_count_o;
    assign u_tb_if.km_sram_rd_b2b_diff_count = km_sram_rd_b2b_diff_count_o;
    assign u_tb_if.km_sram_req_count         = km_sram_req_count_o;
    assign u_tb_if.km_sram_scr_rd_count      = km_sram_scr_rd_count_o;
    assign u_tb_if.km_sram_scr_wr_addr       = km_sram_scr_wr_addr_o;
    assign u_tb_if.km_sram_scr_wr_cell       = km_sram_scr_wr_cell_o;
    assign u_tb_if.km_sram_scr_wr_count      = km_sram_scr_wr_count_o;
    assign u_tb_if.km_sram_scr_wr_data       = km_sram_scr_wr_data_o;
    assign u_tb_if.km_sram_word0             = km_sram_word0_o;
    assign u_tb_if.km_sram_write_count       = km_sram_write_count_o;

    // CPU-LSU initiator: the shared ocah_axi_vip UVM master agent drives the
    // s_axi_* request side (the agent's driver procedurally drives the
    // request payloads and valids plus bready/rready on the master
    // interface, routed into lsu_req_drive above) and the TB wires only the
    // DUT-driven response signals back in. Geometry (32/64/3) lives in the
    // master cfg; the interface uses the default maximum widths.
    ocah_axi_if u_lsu_master_if (.aclk(clk_i), .aresetn(rst_ni));
    assign s_axi_awid     = u_lsu_master_if.awid[2:0];
    assign s_axi_awaddr   = u_lsu_master_if.awaddr[31:0];
    assign s_axi_awlen    = u_lsu_master_if.awlen;
    assign s_axi_awsize   = u_lsu_master_if.awsize;
    assign s_axi_awburst  = u_lsu_master_if.awburst;
    assign s_axi_awlock   = u_lsu_master_if.awlock;
    assign s_axi_awcache  = u_lsu_master_if.awcache;
    assign s_axi_awprot   = u_lsu_master_if.awprot;
    assign s_axi_awqos    = u_lsu_master_if.awqos;
    assign s_axi_awregion = u_lsu_master_if.awregion;
    assign s_axi_awuser   = u_lsu_master_if.awuser[11:0];
    assign s_axi_awvalid  = u_lsu_master_if.awvalid;
    assign s_axi_wdata    = u_lsu_master_if.wdata;
    assign s_axi_wstrb    = u_lsu_master_if.wstrb;
    assign s_axi_wlast    = u_lsu_master_if.wlast;
    assign s_axi_wuser    = u_lsu_master_if.wuser[11:0];
    assign s_axi_wvalid   = u_lsu_master_if.wvalid;
    assign s_axi_bready   = u_lsu_master_if.bready;
    assign s_axi_arid     = u_lsu_master_if.arid[2:0];
    assign s_axi_araddr   = u_lsu_master_if.araddr[31:0];
    assign s_axi_arlen    = u_lsu_master_if.arlen;
    assign s_axi_arsize   = u_lsu_master_if.arsize;
    assign s_axi_arburst  = u_lsu_master_if.arburst;
    assign s_axi_arlock   = u_lsu_master_if.arlock;
    assign s_axi_arcache  = u_lsu_master_if.arcache;
    assign s_axi_arprot   = u_lsu_master_if.arprot;
    assign s_axi_arqos    = u_lsu_master_if.arqos;
    assign s_axi_arregion = u_lsu_master_if.arregion;
    assign s_axi_aruser   = u_lsu_master_if.aruser[11:0];
    assign s_axi_arvalid  = u_lsu_master_if.arvalid;
    assign s_axi_rready   = u_lsu_master_if.rready;

    // Response side: DUT subordinate -> agent driver/monitor.
    assign u_lsu_master_if.awready = s_axi_awready;
    assign u_lsu_master_if.wready  = s_axi_wready;
    assign u_lsu_master_if.bid     = 16'(s_axi_bid);
    assign u_lsu_master_if.bresp   = s_axi_bresp;
    assign u_lsu_master_if.buser   = 16'(s_axi_buser);
    assign u_lsu_master_if.bvalid  = s_axi_bvalid;
    assign u_lsu_master_if.arready = s_axi_arready;
    assign u_lsu_master_if.rid     = 16'(s_axi_rid);
    assign u_lsu_master_if.rdata   = s_axi_rdata;
    assign u_lsu_master_if.rresp   = s_axi_rresp;
    assign u_lsu_master_if.rlast   = s_axi_rlast;
    assign u_lsu_master_if.ruser   = 16'(s_axi_ruser);
    assign u_lsu_master_if.rvalid  = s_axi_rvalid;

    // Passive mirror of the CPU-LSU bus for the shared-VIP monitor (the
    // sep_scoreboard predictors consume its item stream), wired from the
    // DUT-facing flat nets only. The protocol SVA on this bus is the
    // u_s_axi_sva instance of the shared body, enabled through
    // u_tb_if.axi_sva_en in this shape.
    ocah_axi_if u_lsu_axi_if (.aclk(clk_i), .aresetn(rst_ni));
    assign u_lsu_axi_if.awid     = 16'(s_axi_awid);
    assign u_lsu_axi_if.awaddr   = 64'(s_axi_awaddr);
    assign u_lsu_axi_if.awlen    = s_axi_awlen;
    assign u_lsu_axi_if.awsize   = s_axi_awsize;
    assign u_lsu_axi_if.awburst  = s_axi_awburst;
    assign u_lsu_axi_if.awlock   = s_axi_awlock;
    assign u_lsu_axi_if.awcache  = s_axi_awcache;
    assign u_lsu_axi_if.awprot   = s_axi_awprot;
    assign u_lsu_axi_if.awqos    = s_axi_awqos;
    assign u_lsu_axi_if.awregion = s_axi_awregion;
    assign u_lsu_axi_if.awuser   = 16'(s_axi_awuser);
    assign u_lsu_axi_if.awvalid  = s_axi_awvalid;
    assign u_lsu_axi_if.awready  = s_axi_awready;
    assign u_lsu_axi_if.wdata    = s_axi_wdata;
    assign u_lsu_axi_if.wstrb    = s_axi_wstrb;
    assign u_lsu_axi_if.wlast    = s_axi_wlast;
    assign u_lsu_axi_if.wuser    = 16'(s_axi_wuser);
    assign u_lsu_axi_if.wvalid   = s_axi_wvalid;
    assign u_lsu_axi_if.wready   = s_axi_wready;
    assign u_lsu_axi_if.bid      = 16'(s_axi_bid);
    assign u_lsu_axi_if.bresp    = s_axi_bresp;
    assign u_lsu_axi_if.buser    = 16'(s_axi_buser);
    assign u_lsu_axi_if.bvalid   = s_axi_bvalid;
    assign u_lsu_axi_if.bready   = s_axi_bready;
    assign u_lsu_axi_if.arid     = 16'(s_axi_arid);
    assign u_lsu_axi_if.araddr   = 64'(s_axi_araddr);
    assign u_lsu_axi_if.arlen    = s_axi_arlen;
    assign u_lsu_axi_if.arsize   = s_axi_arsize;
    assign u_lsu_axi_if.arburst  = s_axi_arburst;
    assign u_lsu_axi_if.arlock   = s_axi_arlock;
    assign u_lsu_axi_if.arcache  = s_axi_arcache;
    assign u_lsu_axi_if.arprot   = s_axi_arprot;
    assign u_lsu_axi_if.arqos    = s_axi_arqos;
    assign u_lsu_axi_if.arregion = s_axi_arregion;
    assign u_lsu_axi_if.aruser   = 16'(s_axi_aruser);
    assign u_lsu_axi_if.arvalid  = s_axi_arvalid;
    assign u_lsu_axi_if.arready  = s_axi_arready;
    assign u_lsu_axi_if.rid      = 16'(s_axi_rid);
    assign u_lsu_axi_if.rdata    = s_axi_rdata;
    assign u_lsu_axi_if.rresp    = s_axi_rresp;
    assign u_lsu_axi_if.rlast    = s_axi_rlast;
    assign u_lsu_axi_if.ruser    = 16'(s_axi_ruser);
    assign u_lsu_axi_if.rvalid   = s_axi_rvalid;
    assign u_lsu_axi_if.rready   = s_axi_rready;

    // ------------------------------------------------------------------
    // Quiescent tie-offs: every other cocotb-driven stimulus pin at the idle
    // value the cocotb sep_base_test.drive_idle_defaults sets. A scenario
    // that needs one of these pins promotes it into sep_tb_if; nothing here
    // is driven from class code.
    // ------------------------------------------------------------------

    // SMN-inbound external AXI4 master and the SEP-OTP JTAG AXI-Lite master:
    // no initiator attached, request side idle, response acceptors ready.
    assign m_axi_awid     = '0;
    assign m_axi_awaddr   = '0;
    assign m_axi_awlen    = '0;
    assign m_axi_awsize   = '0;
    assign m_axi_awburst  = '0;
    assign m_axi_awlock   = 1'b0;
    assign m_axi_awcache  = '0;
    assign m_axi_awprot   = '0;
    assign m_axi_awqos    = '0;
    assign m_axi_awregion = '0;
    assign m_axi_awuser   = '0;
    assign m_axi_awvalid  = 1'b0;
    assign m_axi_wdata    = '0;
    assign m_axi_wstrb    = '0;
    assign m_axi_wlast    = 1'b0;
    assign m_axi_wuser    = '0;
    assign m_axi_wvalid   = 1'b0;
    assign m_axi_bready   = 1'b1;
    assign m_axi_arid     = '0;
    assign m_axi_araddr   = '0;
    assign m_axi_arlen    = '0;
    assign m_axi_arsize   = '0;
    assign m_axi_arburst  = '0;
    assign m_axi_arlock   = 1'b0;
    assign m_axi_arcache  = '0;
    assign m_axi_arprot   = '0;
    assign m_axi_arqos    = '0;
    assign m_axi_arregion = '0;
    assign m_axi_aruser   = '0;
    assign m_axi_arvalid  = 1'b0;
    assign m_axi_rready   = 1'b1;

    assign j_axi_awaddr  = '0;
    assign j_axi_awprot  = '0;
    assign j_axi_awvalid = 1'b0;
    assign j_axi_wdata   = '0;
    assign j_axi_wstrb   = '0;
    assign j_axi_wvalid  = 1'b0;
    assign j_axi_bready  = 1'b1;
    assign j_axi_araddr  = '0;
    assign j_axi_arprot  = '0;
    assign j_axi_arvalid = 1'b0;
    assign j_axi_rready  = 1'b1;

    // JTAG SW-reset holds released; LC, token-comparator, and DMA integrity
    // injects off; CPU-boot controls idle; raw noise quiet; SPI MISO
    // idle-high.
    assign jtag_otbn_rst_hold_i     = 1'b0;
    assign jtag_aes_rst_hold_i      = 1'b0;
    assign jtag_hmac_rst_hold_i     = 1'b0;
    assign jtag_kmac_rst_hold_i     = 1'b0;
    assign jtag_trng_rst_hold_i     = 1'b0;
    assign jtag_sep_reset_n_ovrd_i  = 1'b0;
    assign jtag_sep_reset_n_val_i   = 1'b0;
    assign jtag_ic_reset_tdr_en_i   = 1'b0;
    assign jtag_ic_reset_tck_i      = 1'b0;
    assign jtag_ic_reset_select_i   = 1'b0;
    assign jtag_ic_reset_capture_en_i = 1'b0;
    assign jtag_ic_reset_shift_en_i = 1'b0;
    assign jtag_ic_reset_update_en_i = 1'b0;
    assign jtag_ic_reset_rst_n_i    = 1'b1;
    assign jtag_ic_reset_trst_n_i   = 1'b1;
    assign jtag_ic_reset_tdi_i      = 1'b0;
    assign lc_sigint_inject_i       = 1'b0;
    assign lc_sigint_pair_mask_i    = '0;
    assign lc_sigint_bad_value_i    = 1'b0;
    assign token_cmp_fault_inject_i = '0;
    assign token_cmp_fault_sel_i    = '0;
    assign dma_fill_fault_sel_i     = '0;
    assign token_cmp_fault_copy_i   = '0;
    assign token_digest_test_en_inject_i = 1'b0;
    assign token_digest_chiplet_test_en_inject_i = 1'b0;
    assign token_digest_sdis_test_en_inject_i = 1'b0;
    assign jtag_filter_lc_sigint_inject_i = 1'b0;
    assign efuse_sense_status_inject_i = 1'b0;
    assign efuse_sense_status_word_i = '0;
    assign efuse_status_inject_read_i = 1'b0;
    assign efuse_status_inject_write_i = 1'b0;
    assign efuse_status_inject_readback_i = 1'b0;
    assign efuse_shim_resp_hold_i   = 1'b0;
    assign dma_host_intg_inject_i   = 1'b0;
    assign spi_host_intg_inject_i   = 1'b0;
    assign spi_host_ready_hold_i    = 1'b0;
    assign mbox_lane_inject_arm_i   = 1'b0;
    assign mbox_lane_inject_mbx_i   = '0;
    assign mbox_lane_inject_data_i  = '0;
    assign dma_host_rsp_err_inject_i = 1'b0;
    assign dma_host_rsp_err_pass_beats_i = '0;
    assign aes_sw_rst_readback_inject_i = 1'b0;
    assign aes_ctrl_update_err_inject_i = 1'b0;
    assign hmac_fifo_drain_stall_i  = 1'b0;
    assign kmac_fifo_drain_stall_i  = 1'b0;
    assign crypto_alert_inject_i    = 1'b0;
    assign crypto_alert_inject_idx_i = '0;
    assign crypto_alert_inject_val_i = 1'b0;
    assign dma_alert_inject_i       = 1'b0;
    assign dma_alert_inject_val_i   = 1'b0;
    assign wdt_alert_integ_inject_i     = 1'b0;
    assign wdt_alert_integ_inject_val_i = 2'b01;
    assign spi_alert_integ_inject_i     = 1'b0;
    assign spi_alert_integ_inject_val_i = 2'b01;
    assign efuse_rma_sip_inject_i       = 1'b0;
    assign efuse_rma_sip_inject_val_i   = 2'b01;
    assign esrc_fifo_parity_inject_i = 1'b0;
    assign esrc_fifo_parity_bit_i   = '0;
    assign esrc_fifo_ptr_inject_i   = 1'b0;
    assign esrc_fifo_ptr_sel_i      = '0;
    assign esrc_fifo_ptr_bit_i      = '0;
    assign esrc_cntr_inject_i       = 1'b0;
    assign esrc_cntr_inject_bit_i   = '0;
    assign esrc_noise_stuck_en_i    = '0;
    assign esrc_noise_stuck_val_i   = '0;
    assign esrc_ring_noise_en_i     = 1'b0;
    assign esrc_ring_noise_val_i    = '0;
    assign esrc_main_sm_err_inject_i = 1'b0;
    assign km_otp_flip_en_i         = 1'b0;
    assign km_otp_flip_mask_i       = '0;
    assign km_strm_wd_arm_i         = 1'b0;
    assign km_strm_wd_mode_i        = 1'b0;
    assign km_strm_pat_arm_i        = 1'b0;
    assign km_strm_pat_data_i       = '0;
    assign km_drbg_wd_waive_i       = 1'b0;
    assign km_sram_peek_addr_i      = '0;
    assign km_irqset_arm_i          = 1'b0;
    assign km_irqset_mask_i         = '0;
    assign km_mbox_ovf_inject_i     = 1'b0;
    assign km_mbox_udf_inject_i     = 1'b0;
    assign km_cpuirq_arm_i          = 1'b0;
    assign km_cpuirq_lines_i        = '0;
    assign km_kpv_flip_en_i         = 1'b0;
    assign km_kpv_flip_index_i      = '0;
    assign km_kpv_flip_bit_i        = '0;
    assign km_par_arm_i             = 1'b0;
    assign km_par_mem_i             = 1'b0;
    assign km_par_lane_i            = '0;
    assign km_par_n_i               = '0;
    assign km_sram_wmap_clr_i       = 1'b0;
    assign ext_trng_drive_en_i      = '0;
    assign ext_trng_tvalid_i        = '0;
    assign ext_trng_tdata_i         = '0;
    assign ext_trng_tstrb_i         = '0;
    assign ext_trng_irq_drive_i     = 1'b0;
    assign ext_port_rsp_bresp_i     = '0;
    assign ext_port_rsp_rresp_i     = '0;
    assign ext_port_rsp_rdata_i     = '0;
    assign ext_trng_axil_rsp_en_i    = 1'b0;
    assign ext_trng_axil_rsp_bresp_i = '0;
    assign ext_trng_axil_rsp_rresp_i = '0;
    assign ext_trng_axil_rsp_rdata_i = '0;
    assign otbn_intg_flip_en_i       = 1'b0;
    assign otbn_intg_flip_mem_i      = 1'b0;
    assign otbn_intg_flip_bit_i      = '0;
    assign sep_ext_interrupts_i     = '0;
    assign timer_int_i              = 1'b0;
    assign soft_int_i               = 1'b0;
    assign smn_outbound_resp_hold_i = 1'b0;
    assign smn_outbound_rd_slverr_i = 1'b0;
    assign smn_outbound_ready_stall_i = '0;
    assign smn_outbound_rd_addr_data_i = 1'b0;
    assign smn_outbound_bresp_i     = '0;
    assign smn_outbound_rresp_i     = '0;
    assign smn_outbound_rsp_user_i  = '0;
    assign smn_outbound_rdata_xor_i = '0;
    assign bh_smc_bresp_i           = '0;
    assign bh_smc_rresp_i           = '0;
    assign bh_smc_rsp_user_i        = '0;
    assign tbadp_aw_prot_i          = '0;
    assign tbadp_ar_prot_i          = '0;
    assign tbadp32_ready_stall_i    = '0;
    assign tbadp32_bresp_i          = '0;
    assign tbadp32_rresp_i          = '0;
    assign tbadp32_rdata_en_i       = 1'b0;
    assign tbadp32_rdata_i          = '0;
    assign tb_mpc_debug_halt_req    = 1'b0;
    assign tb_mpc_debug_run_req     = 1'b0;
    assign tb_cpu_halt_req          = 1'b0;
    assign tb_dmi_uncore_rdata      = '0;
    assign rst_vec_i                = '0;
    assign jtag_id_i                = '0;
    assign i_cpu_run_req_i          = 1'b0;
    assign tcm_load_i               = 1'b0;
    assign esrc_noise_ext_i         = '0;
    assign spi_miso_i               = 1'b1;
    assign spi_sd_i                 = 4'h0;
    assign test_en_i                = 1'b0;
    assign scan_rst_ni_i            = 1'b1;
    assign dmi_core_enable_i        = 1'b0;
    assign dmi_uncore_enable_i      = 1'b0;
    assign jtag_bench_own_i         = 1'b0;
    assign jtag_tck_i               = 1'b0;
    assign jtag_tms_i               = 1'b0;
    assign jtag_tdi_i               = 1'b0;
    assign jtag_trst_n_i            = 1'b0;
    assign tcm_flip_i               = 1'b0;
    assign tcm_flip_addr_i          = '0;
    assign tcm_flip_mask_i          = '0;
    assign rom_flip_i               = 1'b0;
    assign rom_flip_index_i         = '0;
    assign rom_flip_mask_i          = '0;
    assign runtime_cold_scratch7_we_i    = 1'b0;
    assign runtime_cold_scratch7_wdata_i = '0;

    // Test classes compile as part of this top (module scope).
    `include "sep_tests.sv"

    initial begin
        uvm_config_db#(virtual sep_tb_if)::set(null, "*", "tb_vif", u_tb_if);
        uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "lsu_master_vif", u_lsu_master_if);
        uvm_config_db#(virtual ocah_axi_if)::set(null, "*", "lsu_axi_vif", u_lsu_axi_if);
        run_test();
    end
`endif

    // ------------------------------------------------------------------
    // Functional-coverage sampler (docs/SEP_FCOV.adoc).
    //
    // Passive: it drives nothing and has no output.
    //
    // The response side (`lsu_axi_resp`) is mirrored to the flat s_axi_* outputs
    // above; the REQUEST side (`lsu_axi_req` AW/W/AR and B/R ready) is read only
    // here and is not one of the named probe ports in sep_tb_signal_list.svh.
    //
    // The flat s_axi_* inputs carry TB stimulus only: under +cpu_boot the EL2 owns
    // this bus and the input ports sit idle, so a port-side sampler scores nothing
    // on any firmware test -- no DMA, SPI-DMA, boot-ROM LSU, mailbox or NMI cell
    // could ever fill. The request bus is the same node the no-CPU builds
    // force-splice (see the CPU-LSU AXI splice above), read-only, with no force
    // and no new hierarchy depth.
    // ------------------------------------------------------------------
    // Fabric sampler taps (docs/SEP_FCOV.adoc, fabric and remap groups, Sampler
    // taps): read-only copies of the filter, alias and output remap register
    // fields, one explicit assign per index.
    logic [15:0]       fcov_in_f_en, fcov_in_f_rd, fcov_in_f_wr, fcov_in_f_ns, fcov_in_f_burst;
    logic [15:0][3:0]  fcov_in_f_src;
    logic [15:0][55:0] fcov_in_f_start, fcov_in_f_end;
    logic [31:0]       fcov_out_f_en, fcov_out_f_rd, fcov_out_f_wr, fcov_out_f_ns, fcov_out_f_burst;
    logic [31:0][3:0]  fcov_out_f_src;
    logic [31:0][55:0] fcov_out_f_start, fcov_out_f_end;
    logic [15:0]       fcov_al_valid, fcov_ap_valid, fcov_stee_valid;
    logic [15:0][3:0]  fcov_al_cache;
    logic [15:0][43:0] fcov_al_start, fcov_al_end, fcov_al_offset;
    assign fcov_in_f_en[0]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[0]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[0]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[0]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[0] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[0]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[0] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].START_ADDR.start_addr.value;
    assign fcov_in_f_end[0]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[0].END_ADDR.end_addr.value;
    assign fcov_in_f_en[1]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[1]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[1]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[1]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[1] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[1]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[1] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].START_ADDR.start_addr.value;
    assign fcov_in_f_end[1]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[1].END_ADDR.end_addr.value;
    assign fcov_in_f_en[2]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[2]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[2]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[2]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[2] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[2]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[2] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].START_ADDR.start_addr.value;
    assign fcov_in_f_end[2]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[2].END_ADDR.end_addr.value;
    assign fcov_in_f_en[3]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[3]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[3]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[3]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[3] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[3]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[3] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].START_ADDR.start_addr.value;
    assign fcov_in_f_end[3]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[3].END_ADDR.end_addr.value;
    assign fcov_in_f_en[4]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[4]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[4]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[4]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[4] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[4]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[4] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].START_ADDR.start_addr.value;
    assign fcov_in_f_end[4]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[4].END_ADDR.end_addr.value;
    assign fcov_in_f_en[5]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[5]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[5]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[5]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[5] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[5]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[5] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].START_ADDR.start_addr.value;
    assign fcov_in_f_end[5]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[5].END_ADDR.end_addr.value;
    assign fcov_in_f_en[6]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[6]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[6]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[6]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[6] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[6]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[6] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].START_ADDR.start_addr.value;
    assign fcov_in_f_end[6]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[6].END_ADDR.end_addr.value;
    assign fcov_in_f_en[7]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[7]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[7]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[7]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[7] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[7]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[7] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].START_ADDR.start_addr.value;
    assign fcov_in_f_end[7]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[7].END_ADDR.end_addr.value;
    assign fcov_in_f_en[8]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[8]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[8]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[8]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[8] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[8]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[8] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].START_ADDR.start_addr.value;
    assign fcov_in_f_end[8]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[8].END_ADDR.end_addr.value;
    assign fcov_in_f_en[9]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[9]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[9]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[9]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[9] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[9]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[9] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].START_ADDR.start_addr.value;
    assign fcov_in_f_end[9]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[9].END_ADDR.end_addr.value;
    assign fcov_in_f_en[10]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[10]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[10]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[10]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[10] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[10]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[10] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].START_ADDR.start_addr.value;
    assign fcov_in_f_end[10]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[10].END_ADDR.end_addr.value;
    assign fcov_in_f_en[11]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[11]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[11]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[11]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[11] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[11]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[11] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].START_ADDR.start_addr.value;
    assign fcov_in_f_end[11]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[11].END_ADDR.end_addr.value;
    assign fcov_in_f_en[12]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[12]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[12]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[12]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[12] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[12]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[12] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].START_ADDR.start_addr.value;
    assign fcov_in_f_end[12]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[12].END_ADDR.end_addr.value;
    assign fcov_in_f_en[13]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[13]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[13]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[13]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[13] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[13]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[13] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].START_ADDR.start_addr.value;
    assign fcov_in_f_end[13]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[13].END_ADDR.end_addr.value;
    assign fcov_in_f_en[14]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[14]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[14]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[14]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[14] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[14]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[14] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].START_ADDR.start_addr.value;
    assign fcov_in_f_end[14]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[14].END_ADDR.end_addr.value;
    assign fcov_in_f_en[15]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].FILTER_CONFIG.entry_enabled.value;
    assign fcov_in_f_rd[15]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].FILTER_CONFIG.read_allowed.value;
    assign fcov_in_f_wr[15]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].FILTER_CONFIG.write_allowed.value;
    assign fcov_in_f_ns[15]    = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].FILTER_CONFIG.allow_ns.value;
    assign fcov_in_f_burst[15] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].FILTER_CONFIG.allow_burst.value;
    assign fcov_in_f_src[15]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].FILTER_CONFIG.src_id.value;
    assign fcov_in_f_start[15] = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].START_ADDR.start_addr.value;
    assign fcov_in_f_end[15]   = `SEP_CORE.u_sep_system_peripherals.inbound_filter_ctrl[15].END_ADDR.end_addr.value;
    assign fcov_out_f_en[0]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[0]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[0]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[0]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[0] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[0]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[0] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].START_ADDR.start_addr.value;
    assign fcov_out_f_end[0]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[0].END_ADDR.end_addr.value;
    assign fcov_out_f_en[1]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[1]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[1]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[1]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[1] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[1]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[1] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].START_ADDR.start_addr.value;
    assign fcov_out_f_end[1]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[1].END_ADDR.end_addr.value;
    assign fcov_out_f_en[2]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[2]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[2]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[2]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[2] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[2]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[2] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].START_ADDR.start_addr.value;
    assign fcov_out_f_end[2]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[2].END_ADDR.end_addr.value;
    assign fcov_out_f_en[3]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[3]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[3]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[3]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[3] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[3]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[3] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].START_ADDR.start_addr.value;
    assign fcov_out_f_end[3]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[3].END_ADDR.end_addr.value;
    assign fcov_out_f_en[4]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[4]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[4]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[4]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[4] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[4]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[4] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].START_ADDR.start_addr.value;
    assign fcov_out_f_end[4]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[4].END_ADDR.end_addr.value;
    assign fcov_out_f_en[5]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[5]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[5]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[5]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[5] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[5]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[5] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].START_ADDR.start_addr.value;
    assign fcov_out_f_end[5]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[5].END_ADDR.end_addr.value;
    assign fcov_out_f_en[6]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[6]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[6]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[6]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[6] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[6]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[6] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].START_ADDR.start_addr.value;
    assign fcov_out_f_end[6]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[6].END_ADDR.end_addr.value;
    assign fcov_out_f_en[7]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[7]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[7]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[7]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[7] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[7]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[7] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].START_ADDR.start_addr.value;
    assign fcov_out_f_end[7]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[7].END_ADDR.end_addr.value;
    assign fcov_out_f_en[8]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[8]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[8]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[8]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[8] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[8]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[8] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].START_ADDR.start_addr.value;
    assign fcov_out_f_end[8]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[8].END_ADDR.end_addr.value;
    assign fcov_out_f_en[9]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[9]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[9]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[9]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[9] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[9]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[9] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].START_ADDR.start_addr.value;
    assign fcov_out_f_end[9]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[9].END_ADDR.end_addr.value;
    assign fcov_out_f_en[10]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[10]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[10]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[10]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[10] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[10]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[10] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].START_ADDR.start_addr.value;
    assign fcov_out_f_end[10]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[10].END_ADDR.end_addr.value;
    assign fcov_out_f_en[11]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[11]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[11]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[11]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[11] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[11]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[11] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].START_ADDR.start_addr.value;
    assign fcov_out_f_end[11]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[11].END_ADDR.end_addr.value;
    assign fcov_out_f_en[12]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[12]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[12]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[12]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[12] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[12]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[12] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].START_ADDR.start_addr.value;
    assign fcov_out_f_end[12]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[12].END_ADDR.end_addr.value;
    assign fcov_out_f_en[13]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[13]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[13]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[13]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[13] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[13]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[13] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].START_ADDR.start_addr.value;
    assign fcov_out_f_end[13]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[13].END_ADDR.end_addr.value;
    assign fcov_out_f_en[14]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[14]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[14]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[14]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[14] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[14]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[14] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].START_ADDR.start_addr.value;
    assign fcov_out_f_end[14]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[14].END_ADDR.end_addr.value;
    assign fcov_out_f_en[15]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[15]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[15]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[15]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[15] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[15]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[15] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].START_ADDR.start_addr.value;
    assign fcov_out_f_end[15]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[15].END_ADDR.end_addr.value;
    assign fcov_out_f_en[16]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[16]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[16]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[16]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[16] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[16]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[16] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].START_ADDR.start_addr.value;
    assign fcov_out_f_end[16]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[16].END_ADDR.end_addr.value;
    assign fcov_out_f_en[17]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[17]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[17]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[17]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[17] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[17]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[17] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].START_ADDR.start_addr.value;
    assign fcov_out_f_end[17]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[17].END_ADDR.end_addr.value;
    assign fcov_out_f_en[18]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[18]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[18]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[18]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[18] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[18]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[18] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].START_ADDR.start_addr.value;
    assign fcov_out_f_end[18]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[18].END_ADDR.end_addr.value;
    assign fcov_out_f_en[19]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[19]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[19]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[19]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[19] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[19]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[19] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].START_ADDR.start_addr.value;
    assign fcov_out_f_end[19]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[19].END_ADDR.end_addr.value;
    assign fcov_out_f_en[20]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[20]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[20]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[20]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[20] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[20]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[20] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].START_ADDR.start_addr.value;
    assign fcov_out_f_end[20]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[20].END_ADDR.end_addr.value;
    assign fcov_out_f_en[21]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[21]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[21]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[21]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[21] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[21]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[21] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].START_ADDR.start_addr.value;
    assign fcov_out_f_end[21]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[21].END_ADDR.end_addr.value;
    assign fcov_out_f_en[22]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[22]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[22]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[22]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[22] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[22]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[22] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].START_ADDR.start_addr.value;
    assign fcov_out_f_end[22]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[22].END_ADDR.end_addr.value;
    assign fcov_out_f_en[23]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[23]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[23]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[23]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[23] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[23]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[23] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].START_ADDR.start_addr.value;
    assign fcov_out_f_end[23]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[23].END_ADDR.end_addr.value;
    assign fcov_out_f_en[24]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[24]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[24]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[24]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[24] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[24]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[24] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].START_ADDR.start_addr.value;
    assign fcov_out_f_end[24]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[24].END_ADDR.end_addr.value;
    assign fcov_out_f_en[25]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[25]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[25]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[25]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[25] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[25]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[25] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].START_ADDR.start_addr.value;
    assign fcov_out_f_end[25]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[25].END_ADDR.end_addr.value;
    assign fcov_out_f_en[26]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[26]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[26]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[26]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[26] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[26]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[26] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].START_ADDR.start_addr.value;
    assign fcov_out_f_end[26]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[26].END_ADDR.end_addr.value;
    assign fcov_out_f_en[27]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[27]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[27]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[27]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[27] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[27]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[27] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].START_ADDR.start_addr.value;
    assign fcov_out_f_end[27]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[27].END_ADDR.end_addr.value;
    assign fcov_out_f_en[28]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[28]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[28]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[28]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[28] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[28]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[28] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].START_ADDR.start_addr.value;
    assign fcov_out_f_end[28]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[28].END_ADDR.end_addr.value;
    assign fcov_out_f_en[29]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[29]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[29]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[29]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[29] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[29]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[29] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].START_ADDR.start_addr.value;
    assign fcov_out_f_end[29]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[29].END_ADDR.end_addr.value;
    assign fcov_out_f_en[30]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[30]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[30]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[30]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[30] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[30]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[30] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].START_ADDR.start_addr.value;
    assign fcov_out_f_end[30]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[30].END_ADDR.end_addr.value;
    assign fcov_out_f_en[31]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].FILTER_CONFIG.entry_enabled.value;
    assign fcov_out_f_rd[31]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].FILTER_CONFIG.read_allowed.value;
    assign fcov_out_f_wr[31]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].FILTER_CONFIG.write_allowed.value;
    assign fcov_out_f_ns[31]    = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].FILTER_CONFIG.allow_ns.value;
    assign fcov_out_f_burst[31] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].FILTER_CONFIG.allow_burst.value;
    assign fcov_out_f_src[31]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].FILTER_CONFIG.src_id.value;
    assign fcov_out_f_start[31] = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].START_ADDR.start_addr.value;
    assign fcov_out_f_end[31]   = `SEP_CORE.u_sep_system_peripherals.outbound_filter_ctrl[31].END_ADDR.end_addr.value;
    assign fcov_al_valid[0]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[0].REGION.region_attrs.valid.value;
    assign fcov_al_cache[0]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[0].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[0]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[0].REGION.region_start.start_addr.value;
    assign fcov_al_end[0]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[0].REGION.region_end.end_addr.value;
    assign fcov_al_offset[0] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[0].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[0]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[0].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[0] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[0].REGION.region_attrs.valid.value;
    assign fcov_al_valid[1]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[1].REGION.region_attrs.valid.value;
    assign fcov_al_cache[1]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[1].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[1]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[1].REGION.region_start.start_addr.value;
    assign fcov_al_end[1]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[1].REGION.region_end.end_addr.value;
    assign fcov_al_offset[1] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[1].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[1]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[1].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[1] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[1].REGION.region_attrs.valid.value;
    assign fcov_al_valid[2]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[2].REGION.region_attrs.valid.value;
    assign fcov_al_cache[2]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[2].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[2]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[2].REGION.region_start.start_addr.value;
    assign fcov_al_end[2]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[2].REGION.region_end.end_addr.value;
    assign fcov_al_offset[2] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[2].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[2]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[2].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[2] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[2].REGION.region_attrs.valid.value;
    assign fcov_al_valid[3]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[3].REGION.region_attrs.valid.value;
    assign fcov_al_cache[3]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[3].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[3]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[3].REGION.region_start.start_addr.value;
    assign fcov_al_end[3]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[3].REGION.region_end.end_addr.value;
    assign fcov_al_offset[3] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[3].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[3]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[3].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[3] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[3].REGION.region_attrs.valid.value;
    assign fcov_al_valid[4]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[4].REGION.region_attrs.valid.value;
    assign fcov_al_cache[4]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[4].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[4]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[4].REGION.region_start.start_addr.value;
    assign fcov_al_end[4]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[4].REGION.region_end.end_addr.value;
    assign fcov_al_offset[4] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[4].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[4]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[4].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[4] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[4].REGION.region_attrs.valid.value;
    assign fcov_al_valid[5]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[5].REGION.region_attrs.valid.value;
    assign fcov_al_cache[5]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[5].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[5]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[5].REGION.region_start.start_addr.value;
    assign fcov_al_end[5]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[5].REGION.region_end.end_addr.value;
    assign fcov_al_offset[5] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[5].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[5]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[5].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[5] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[5].REGION.region_attrs.valid.value;
    assign fcov_al_valid[6]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[6].REGION.region_attrs.valid.value;
    assign fcov_al_cache[6]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[6].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[6]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[6].REGION.region_start.start_addr.value;
    assign fcov_al_end[6]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[6].REGION.region_end.end_addr.value;
    assign fcov_al_offset[6] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[6].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[6]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[6].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[6] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[6].REGION.region_attrs.valid.value;
    assign fcov_al_valid[7]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[7].REGION.region_attrs.valid.value;
    assign fcov_al_cache[7]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[7].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[7]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[7].REGION.region_start.start_addr.value;
    assign fcov_al_end[7]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[7].REGION.region_end.end_addr.value;
    assign fcov_al_offset[7] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[7].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[7]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[7].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[7] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[7].REGION.region_attrs.valid.value;
    assign fcov_al_valid[8]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[8].REGION.region_attrs.valid.value;
    assign fcov_al_cache[8]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[8].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[8]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[8].REGION.region_start.start_addr.value;
    assign fcov_al_end[8]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[8].REGION.region_end.end_addr.value;
    assign fcov_al_offset[8] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[8].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[8]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[8].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[8] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[8].REGION.region_attrs.valid.value;
    assign fcov_al_valid[9]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[9].REGION.region_attrs.valid.value;
    assign fcov_al_cache[9]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[9].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[9]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[9].REGION.region_start.start_addr.value;
    assign fcov_al_end[9]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[9].REGION.region_end.end_addr.value;
    assign fcov_al_offset[9] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[9].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[9]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[9].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[9] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[9].REGION.region_attrs.valid.value;
    assign fcov_al_valid[10]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[10].REGION.region_attrs.valid.value;
    assign fcov_al_cache[10]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[10].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[10]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[10].REGION.region_start.start_addr.value;
    assign fcov_al_end[10]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[10].REGION.region_end.end_addr.value;
    assign fcov_al_offset[10] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[10].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[10]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[10].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[10] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[10].REGION.region_attrs.valid.value;
    assign fcov_al_valid[11]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[11].REGION.region_attrs.valid.value;
    assign fcov_al_cache[11]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[11].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[11]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[11].REGION.region_start.start_addr.value;
    assign fcov_al_end[11]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[11].REGION.region_end.end_addr.value;
    assign fcov_al_offset[11] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[11].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[11]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[11].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[11] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[11].REGION.region_attrs.valid.value;
    assign fcov_al_valid[12]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[12].REGION.region_attrs.valid.value;
    assign fcov_al_cache[12]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[12].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[12]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[12].REGION.region_start.start_addr.value;
    assign fcov_al_end[12]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[12].REGION.region_end.end_addr.value;
    assign fcov_al_offset[12] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[12].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[12]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[12].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[12] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[12].REGION.region_attrs.valid.value;
    assign fcov_al_valid[13]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[13].REGION.region_attrs.valid.value;
    assign fcov_al_cache[13]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[13].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[13]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[13].REGION.region_start.start_addr.value;
    assign fcov_al_end[13]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[13].REGION.region_end.end_addr.value;
    assign fcov_al_offset[13] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[13].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[13]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[13].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[13] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[13].REGION.region_attrs.valid.value;
    assign fcov_al_valid[14]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[14].REGION.region_attrs.valid.value;
    assign fcov_al_cache[14]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[14].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[14]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[14].REGION.region_start.start_addr.value;
    assign fcov_al_end[14]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[14].REGION.region_end.end_addr.value;
    assign fcov_al_offset[14] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[14].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[14]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[14].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[14] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[14].REGION.region_attrs.valid.value;
    assign fcov_al_valid[15]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[15].REGION.region_attrs.valid.value;
    assign fcov_al_cache[15]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[15].REGION.region_attrs.cacheable.value;
    assign fcov_al_start[15]  = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[15].REGION.region_start.start_addr.value;
    assign fcov_al_end[15]    = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[15].REGION.region_end.end_addr.value;
    assign fcov_al_offset[15] = `SEP_CORE.u_sep_system_peripherals.local_masters_alias_remap_reg_ctrl[15].REGION.region_attrs.offset.value;
    assign fcov_ap_valid[15]   = `SEP_CORE.u_sep_system_peripherals.ap_output_remap_reg_ctrl[15].REGION.region_attrs.valid.value;
    assign fcov_stee_valid[15] = `SEP_CORE.u_sep_system_peripherals.stee_output_remap_reg_ctrl[15].REGION.region_attrs.valid.value;
`ifdef SEP_CPU_STUB
    // The stub has no pre-alias LSU net; the twin cells need the real CPU.
    sep_pkg::sep_32_64_3_12_axi_req_t fcov_lsu_raw_req = '0;
    wire                              fcov_lsu_raw_live = 1'b0;
`else
    sep_pkg::sep_32_64_3_12_axi_req_t fcov_lsu_raw_req;
    wire                              fcov_lsu_raw_live = 1'b1;
    assign fcov_lsu_raw_req = `SEP_CORE.u_sep_cpu.lsu_axi_req_raw;
`endif

    // Mailbox, IRQ and PIC sampler taps (docs/SEP_FCOV.adoc, mailbox, IRQ and
    // PIC groups, Signal aliases): read-only hierarchical references into the
    // CPU (PIC, CLAIM, TLU), the mailbox unit (MB[m]) and the inbound filter
    // (FILT). No force. The PIC, CLAIM and TLU exist only with the full core;
    // the stub build ties them to 0.
`ifndef SEP_CPU_STUB
`define SEP_FCOV_PIC `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.pic_ctrl_inst
`define SEP_FCOV_TLU `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.dec.tlu
`define SEP_FCOV_LSU `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.lsu
    wire [255:0][3:0] fcov_pic_prio     = `SEP_FCOV_PIC.intpriority_reg;
    wire [255:0]      fcov_pic_en       = `SEP_FCOV_PIC.intenable_reg;
    wire [255:0][1:0] fcov_pic_gw_cfg   = `SEP_FCOV_PIC.gw_config_reg;
    wire              fcov_pic_cfg      = `SEP_FCOV_PIC.config_reg;
    wire [255:0]      fcov_pic_gw_clr   = `SEP_FCOV_PIC.gw_clear_reg_we;
    wire [255:0]      fcov_pic_req      = `SEP_FCOV_PIC.extintsrc_req;
    wire [255:0]      fcov_pic_req_gw   = `SEP_FCOV_PIC.extintsrc_req_gw;
    wire              fcov_pic_wren     = `SEP_FCOV_PIC.picm_wren_ff;
    wire [14:0]       fcov_pic_waddr    = `SEP_FCOV_PIC.picm_waddr_ff[14:0];
    // Data of a PIC write as the instruction stores it. The LSU ANDs a CPU
    // store to the PIC with the field mask of the target register (the
    // picm_mken read), so picm_wr_data is 0 for a hole, for entry 0 and for
    // meigwclr. The copy takes the M-stage store data before that mask, moves
    // it to the R stage, and to the picm_wren_ff clock on picm_wren, as the
    // core moves picm_wr_data. A DMA write to the PIC has no mask and uses
    // picm_wr_data.
    wire [31:0] fcov_pic_st_m = `SEP_FCOV_LSU.lsu_lsc_ctl.lsu_pkt_m.store_data_bypass_m ?
        `SEP_FCOV_LSU.lsu_lsc_ctl.lsu_result_m : `SEP_FCOV_LSU.lsu_lsc_ctl.store_data_pre_m;
    logic [31:0] fcov_pic_st_r, fcov_pic_st_ff;
    always_ff @(posedge clk_i) begin
        if ((`SEP_FCOV_LSU.lsu_lsc_ctl.lsu_pkt_m.valid === 1'b1) &&
            (`SEP_FCOV_LSU.lsu_lsc_ctl.lsu_pkt_m.store === 1'b1) &&
            (`SEP_FCOV_LSU.lsu_lsc_ctl.addr_in_pic_m === 1'b1))
            fcov_pic_st_r <= fcov_pic_st_m;
        if (`SEP_FCOV_PIC.picm_wren === 1'b1)
            fcov_pic_st_ff <= (`SEP_FCOV_LSU.dma_pic_wen === 1'b1) ? `SEP_FCOV_PIC.picm_wr_data :
                fcov_pic_st_r;
    end
    wire [31:0]       fcov_pic_wdata    = fcov_pic_st_ff;
    wire [7:0]        fcov_pic_claim    = `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.pic_claimid;
    wire              fcov_tlu_mstatus  = `SEP_FCOV_TLU.mstatus[0];
    wire [5:0]        fcov_tlu_mie      = `SEP_FCOV_TLU.mie;
    wire [5:0]        fcov_tlu_mip      = `SEP_FCOV_TLU.mip;
    wire              fcov_tlu_take_ext = `SEP_FCOV_TLU.take_ext_int;
    wire              fcov_tlu_take_nmi = `SEP_FCOV_TLU.take_nmi;
    wire              fcov_tlu_take_tmr = `SEP_FCOV_TLU.take_timer_int;
    wire              fcov_tlu_take_sw  = `SEP_FCOV_TLU.take_soft_int;
    wire              fcov_tlu_soft_int = `SEP_FCOV_TLU.soft_int;
    wire [3:0]        fcov_pic_meipt    = `SEP_FCOV_TLU.meipt;
    wire [3:0]        fcov_pic_meicurpl = `SEP_FCOV_TLU.meicurpl;
    wire [1:0]        fcov_tlu_take_itmr = {`SEP_FCOV_TLU.take_int_timer1_int,
                                            `SEP_FCOV_TLU.take_int_timer0_int};
    wire [31:0]       fcov_tlu_micect   = `SEP_FCOV_TLU.micect;
`undef SEP_FCOV_PIC
`undef SEP_FCOV_TLU
`undef SEP_FCOV_LSU
`else
    wire [255:0][3:0] fcov_pic_prio     = '0;
    wire [255:0]      fcov_pic_en       = '0;
    wire [255:0][1:0] fcov_pic_gw_cfg   = '0;
    wire              fcov_pic_cfg      = 1'b0;
    wire [255:0]      fcov_pic_gw_clr   = '0;
    wire [255:0]      fcov_pic_req      = '0;
    wire [255:0]      fcov_pic_req_gw   = '0;
    wire              fcov_pic_wren     = 1'b0;
    wire [14:0]       fcov_pic_waddr    = '0;
    wire [31:0]       fcov_pic_wdata    = '0;
    wire [7:0]        fcov_pic_claim    = '0;
    wire              fcov_tlu_mstatus  = 1'b0;
    wire [5:0]        fcov_tlu_mie      = '0;
    wire [5:0]        fcov_tlu_mip      = '0;
    wire              fcov_tlu_take_ext = 1'b0;
    wire              fcov_tlu_take_nmi = 1'b0;
    wire              fcov_tlu_take_tmr = 1'b0;
    wire              fcov_tlu_take_sw  = 1'b0;
    wire              fcov_tlu_soft_int = 1'b0;
    wire [3:0]        fcov_pic_meipt    = '0;
    wire [3:0]        fcov_pic_meicurpl = '0;
    wire [1:0]        fcov_tlu_take_itmr = '0;
    wire [31:0]       fcov_tlu_micect   = '0;
`endif
    // One explicit set of assigns per mailbox index.
    logic [7:0][1:0][3:0] fcov_mb_status;
    logic [7:0][1:0][2:0] fcov_mb_irqs;
    logic [7:0][1:0][2:0] fcov_mb_irqen;
    logic [7:0][1:0][1:0] fcov_mb_error;
    logic [7:0][1:0][7:0] fcov_mb_wirqt;
    logic [7:0][1:0][7:0] fcov_mb_rirqt;
    logic [7:0][1:0]      fcov_mb_irq;
    logic [7:0][1:0][2:0] fcov_mf_usage;
    logic [7:0][1:0]      fcov_mf_full;
    logic [7:0][1:0]      fcov_mf_push;
    logic [7:0][1:0]      fcov_mf_pop;
    logic [7:0][1:0]      fcov_mf_flush;
`define SEP_FCOV_MB(m) `SEP_CORE.u_sep_system_peripherals.u_sep_axil_mailbox.gen_mailbox[m].u_axi_lite_mailbox
`define SEP_FCOV_MB_PORT(m, p) \
    assign fcov_mb_status[m][p] = `SEP_FCOV_MB(m).i_slv_port_``p.status_q; \
    assign fcov_mb_irqs[m][p]   = `SEP_FCOV_MB(m).i_slv_port_``p.irqs_q; \
    assign fcov_mb_irqen[m][p]  = `SEP_FCOV_MB(m).i_slv_port_``p.irqen_q; \
    assign fcov_mb_error[m][p]  = `SEP_FCOV_MB(m).i_slv_port_``p.error_q; \
    assign fcov_mb_wirqt[m][p]  = `SEP_FCOV_MB(m).i_slv_port_``p.wirqt_q[7:0]; \
    assign fcov_mb_rirqt[m][p]  = `SEP_FCOV_MB(m).i_slv_port_``p.rirqt_q[7:0]; \
    assign fcov_mb_irq[m][p]    = `SEP_FCOV_MB(m).i_slv_port_``p.irq_o;
`define SEP_FCOV_MB_FIFO(m, f, inst) \
    assign fcov_mf_usage[m][f] = `SEP_FCOV_MB(m).inst.usage_o; \
    assign fcov_mf_full[m][f]  = `SEP_FCOV_MB(m).inst.full_o; \
    assign fcov_mf_push[m][f]  = `SEP_FCOV_MB(m).inst.push_i; \
    assign fcov_mf_pop[m][f]   = `SEP_FCOV_MB(m).inst.pop_i; \
    assign fcov_mf_flush[m][f] = `SEP_FCOV_MB(m).inst.flush_i;
    `SEP_FCOV_MB_PORT(0, 0)
    `SEP_FCOV_MB_PORT(0, 1)
    `SEP_FCOV_MB_FIFO(0, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(0, 1, i_mbox_1_to_0)
    `SEP_FCOV_MB_PORT(1, 0)
    `SEP_FCOV_MB_PORT(1, 1)
    `SEP_FCOV_MB_FIFO(1, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(1, 1, i_mbox_1_to_0)
    `SEP_FCOV_MB_PORT(2, 0)
    `SEP_FCOV_MB_PORT(2, 1)
    `SEP_FCOV_MB_FIFO(2, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(2, 1, i_mbox_1_to_0)
    `SEP_FCOV_MB_PORT(3, 0)
    `SEP_FCOV_MB_PORT(3, 1)
    `SEP_FCOV_MB_FIFO(3, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(3, 1, i_mbox_1_to_0)
    `SEP_FCOV_MB_PORT(4, 0)
    `SEP_FCOV_MB_PORT(4, 1)
    `SEP_FCOV_MB_FIFO(4, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(4, 1, i_mbox_1_to_0)
    `SEP_FCOV_MB_PORT(5, 0)
    `SEP_FCOV_MB_PORT(5, 1)
    `SEP_FCOV_MB_FIFO(5, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(5, 1, i_mbox_1_to_0)
    `SEP_FCOV_MB_PORT(6, 0)
    `SEP_FCOV_MB_PORT(6, 1)
    `SEP_FCOV_MB_FIFO(6, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(6, 1, i_mbox_1_to_0)
    `SEP_FCOV_MB_PORT(7, 0)
    `SEP_FCOV_MB_PORT(7, 1)
    `SEP_FCOV_MB_FIFO(7, 0, i_mbox_0_to_1)
    `SEP_FCOV_MB_FIFO(7, 1, i_mbox_1_to_0)
`undef SEP_FCOV_MB_FIFO
`undef SEP_FCOV_MB_PORT
`undef SEP_FCOV_MB
    logic [15:0] fcov_filt_locked;
    assign fcov_filt_locked[0] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[0].locked;
    assign fcov_filt_locked[1] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[1].locked;
    assign fcov_filt_locked[2] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[2].locked;
    assign fcov_filt_locked[3] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[3].locked;
    assign fcov_filt_locked[4] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[4].locked;
    assign fcov_filt_locked[5] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[5].locked;
    assign fcov_filt_locked[6] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[6].locked;
    assign fcov_filt_locked[7] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[7].locked;
    assign fcov_filt_locked[8] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[8].locked;
    assign fcov_filt_locked[9] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[9].locked;
    assign fcov_filt_locked[10] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[10].locked;
    assign fcov_filt_locked[11] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[11].locked;
    assign fcov_filt_locked[12] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[12].locked;
    assign fcov_filt_locked[13] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[13].locked;
    assign fcov_filt_locked[14] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[14].locked;
    assign fcov_filt_locked[15] = `SEP_CORE.u_sep_system_peripherals.u_inbound_filter.filters[15].locked;

    // Memory, boot, reset, WDT and clock sampler taps (docs/SEP_FCOV.adoc,
    // memory, boot, reset groups, Sampled signal paths): read-only, no force.
    // The reset-vector TDR exists only with the full core; the stub build ties
    // it to 0.
`ifndef SEP_CPU_STUB
    wire [30:0] fcov_dmi_rst_vec = `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_rst_vec;
`else
    wire [30:0] fcov_dmi_rst_vec = '0;
`endif
    // Memory, boot, reset sampler taps of the CPU path (docs/SEP_FCOV.adoc,
    // memory, boot, reset groups, Sampled signal paths): the trap unit
    // (veer.dec.tlu: trap cause, ECC counters, their requests and write
    // strobes, the threshold field of the CSR write data), the LSU M-stage
    // packet and address (veer.lsu) and the DTM output before the core and
    // uncore mux (dmi_en, dmi_addr, dmi_wr_en). Read-only, no force. They
    // exist only with the full core; the stub build ties them to 0.
`ifndef SEP_CPU_STUB
`define SEP_FCOV_TLU `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.dec.tlu
`define SEP_FCOV_LSU `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.veer.lsu
    wire [31:0] fcov_tlu_mcause    = `SEP_FCOV_TLU.mcause;
    wire [3:0]  fcov_tlu_mscause   = `SEP_FCOV_TLU.mscause;
    wire [31:0] fcov_tlu_mdccmect  = `SEP_FCOV_TLU.mdccmect;
    wire [31:0] fcov_tlu_miccmect  = `SEP_FCOV_TLU.miccmect;
    wire        fcov_tlu_dccm_ce   = `SEP_FCOV_TLU.mdccme_ce_req;
    wire        fcov_tlu_iccm_ce   = `SEP_FCOV_TLU.miccme_ce_req;
    wire        fcov_tlu_ce_int    = `SEP_FCOV_TLU.ce_int;
    wire        fcov_tlu_wr_dccmect = `SEP_FCOV_TLU.wr_mdccmect_r;
    wire        fcov_tlu_wr_iccmect = `SEP_FCOV_TLU.wr_miccmect_r;
    wire [4:0]  fcov_tlu_csr_wt    = `SEP_FCOV_TLU.dec_csr_wrdata_r[31:27];
    wire        fcov_lsu_m_valid   = `SEP_FCOV_LSU.lsu_pkt_m.valid;
    wire        fcov_lsu_m_load    = `SEP_FCOV_LSU.lsu_pkt_m.load;
    wire        fcov_lsu_m_store   = `SEP_FCOV_LSU.lsu_pkt_m.store;
    wire        fcov_lsu_m_dma     = `SEP_FCOV_LSU.lsu_pkt_m.dma;
    wire [31:0] fcov_lsu_m_addr    = `SEP_FCOV_LSU.lsu_addr_m;
    wire        fcov_dmi_en        = `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_en;
    wire [6:0]  fcov_dmi_addr      = `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_addr;
    wire        fcov_dmi_wr_en     = `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_wr_en;
    wire [31:0] fcov_dmi_rdata     = `SEP_CORE.u_sep_cpu.u_el2_veer_wrapper.dmi_reg_rdata;
`undef SEP_FCOV_TLU
`undef SEP_FCOV_LSU
`else
    wire [31:0] fcov_tlu_mcause    = '0;
    wire [3:0]  fcov_tlu_mscause   = '0;
    wire [31:0] fcov_tlu_mdccmect  = '0;
    wire [31:0] fcov_tlu_miccmect  = '0;
    wire        fcov_tlu_dccm_ce   = 1'b0;
    wire        fcov_tlu_iccm_ce   = 1'b0;
    wire        fcov_tlu_ce_int    = 1'b0;
    wire        fcov_tlu_wr_dccmect = 1'b0;
    wire        fcov_tlu_wr_iccmect = 1'b0;
    wire [4:0]  fcov_tlu_csr_wt    = '0;
    wire        fcov_lsu_m_valid   = 1'b0;
    wire        fcov_lsu_m_load    = 1'b0;
    wire        fcov_lsu_m_store   = 1'b0;
    wire        fcov_lsu_m_dma     = 1'b0;
    wire [31:0] fcov_lsu_m_addr    = '0;
    wire        fcov_dmi_en        = 1'b0;
    wire [6:0]  fcov_dmi_addr      = '0;
    wire        fcov_dmi_wr_en     = 1'b0;
    wire [31:0] fcov_dmi_rdata     = '0;
`endif

    // Crypto and entropy sampler taps (docs/SEP_FCOV.adoc, crypto and entropy
    // groups, Sampled signals): read-only references, no force.
`define FC_CRY  `SEP_CORE.u_sep_crypto
`define FC_HMAC `FC_CRY.u_hmac_wrapper_s3c_scan.u_tt_hmac
`define FC_AES  `FC_CRY.u_aes_wrapper_s3c_scan.u_tt_aes
`define FC_KMAC `FC_CRY.u_kmac_wrapper_s3c_scan.u_tt_kmac
`define FC_OTBN `FC_CRY.u_sep_crypto_otbn_wrapper_s3c_scan.u_otbn
`define FC_KM   `FC_CRY.u_key_manager_s3c_scan
`define FC_KMBX `FC_KM.u_mailbox
`define FC_KSMP `FC_KM.u_drbg_sampler
    // The engine idle outputs are unconnected at the sep_crypto level; the tap
    // reads each port. OTBN reports idle as a multi-bit boolean.
    wire [3:0] fcov_eng_idle = {
        prim_mubi_pkg::mubi4_test_true_strict(`FC_OTBN.idle_o),
        `FC_CRY.u_kmac_wrapper_s3c_scan.idle_o,
        `FC_CRY.u_aes_wrapper_s3c_scan.idle_o,
        `FC_CRY.u_hmac_wrapper_s3c_scan.idle_o
    };
    // The sep port ext_trng_axis_req_i is an unpacked array; one assign per
    // stream packs it for the sampler.
    sep_crypto_pkg::ext_trng_axis_req_t [2:0] fcov_ext_trng_req;
    assign fcov_ext_trng_req[0] = `SEP_CORE.ext_trng_axis_req_i[0];
    assign fcov_ext_trng_req[1] = `SEP_CORE.ext_trng_axis_req_i[1];
    assign fcov_ext_trng_req[2] = `SEP_CORE.ext_trng_axis_req_i[2];
    // The alert pair at the input of each crypto alert receiver. The crypto
    // alert sender inject forces this input, so the sender-side vector
    // u_sep_crypto.crypto_alert_tx does not carry a malformed pair.
    prim_alert_pkg::alert_tx_t [10:0] fcov_alert_rx;
    for (genvar g = 0; g < 11; g++) begin : gen_fcov_alert_rx
        assign fcov_alert_rx[g] = `FC_CRY.gen_alert_receivers[g].u_alert_receiver.alert_tx_i;
    end

    // eFuse and lifecycle sampler taps (docs/SEP_FCOV.adoc, eFuse,
    // lifecycle groups, Sampled signals): read-only, no force.
`define FC_EFCTRL `SEP_CORE.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller
`define FC_TOKEN `FC_EFCTRL.gen_mmr_reg.u_efuse_token_processing
    wire [2:0][7:0][31:0] fcov_tok_words = {
        token_sdis_words_o, token_chiplet_words_o, token_sip_words_o
    };
    wire [2:0][255:0] fcov_latch_sticky = {
        token_digest_sdis_sticky_o, token_digest_chiplet_sticky_o, token_digest_sticky_o
    };

    sep_fcov u_sep_fcov (
        .clk_i                 (clk_i),
        .rst_ni                (rst_n_int),

        .lsu_aw_addr_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req.aw.addr),
        .lsu_aw_valid_i        (`SEP_CORE.u_sep_cpu.lsu_axi_req.aw_valid),
        .lsu_aw_ready_i        (`SEP_CORE.u_sep_cpu.lsu_axi_resp.aw_ready),
        .lsu_w_data_i          (`SEP_CORE.u_sep_cpu.lsu_axi_req.w.data),
        .lsu_w_strb_i          (`SEP_CORE.u_sep_cpu.lsu_axi_req.w.strb),
        .lsu_w_valid_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req.w_valid),
        .lsu_w_ready_i         (`SEP_CORE.u_sep_cpu.lsu_axi_resp.w_ready),
        .lsu_b_resp_i          (`SEP_CORE.u_sep_cpu.lsu_axi_resp.b.resp),
        .lsu_b_valid_i         (`SEP_CORE.u_sep_cpu.lsu_axi_resp.b_valid),
        .lsu_b_ready_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req.b_ready),
        .lsu_aw_size_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req.aw.size),
        .lsu_ar_addr_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req.ar.addr),
        .lsu_ar_valid_i        (`SEP_CORE.u_sep_cpu.lsu_axi_req.ar_valid),
        .lsu_ar_ready_i        (`SEP_CORE.u_sep_cpu.lsu_axi_resp.ar_ready),
        .lsu_ar_size_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req.ar.size),
        .lsu_r_data_i          (`SEP_CORE.u_sep_cpu.lsu_axi_resp.r.data),
        .lsu_r_resp_i          (`SEP_CORE.u_sep_cpu.lsu_axi_resp.r.resp),
        .lsu_r_last_i          (`SEP_CORE.u_sep_cpu.lsu_axi_resp.r.last),
        .lsu_r_valid_i         (`SEP_CORE.u_sep_cpu.lsu_axi_resp.r_valid),
        .lsu_r_ready_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req.r_ready),

        .m_axi_awaddr_i        (m_axi_awaddr),
        .m_axi_awvalid_i       (m_axi_awvalid),
        .m_axi_awready_i       (m_axi_awready),
        .m_axi_bresp_i         (m_axi_bresp),
        .m_axi_bvalid_i        (m_axi_bvalid),
        .m_axi_bready_i        (m_axi_bready),
        .m_axi_araddr_i        (m_axi_araddr),
        .m_axi_arvalid_i       (m_axi_arvalid),
        .m_axi_arready_i       (m_axi_arready),
        .m_axi_rresp_i         (m_axi_rresp),
        .m_axi_rlast_i         (m_axi_rlast),
        .m_axi_rvalid_i        (m_axi_rvalid),
        .m_axi_rready_i        (m_axi_rready),

        .hmac_gated_rst_n_i    (hmac_gated_rst_n_probe_o),
        .hmac_host_isolated_i  (hmac_host_isolated_probe_o),
        .hmac_km_isolated_i    (hmac_km_isolated_probe_o),
        .hmac_host_isolate_req_i (hmac_host_isolate_req_probe_o),
        .abr_gated_rst_n_i     (abr_gated_rst_n_probe_o),
        .abr_host_isolated_i   (abr_host_isolated_probe_o),
        .abr_km_isolated_i     (abr_km_isolated_probe_o),
        .abr_host_isolate_req_i  (abr_host_isolate_req_probe_o),
        // sep.sv wires the WDT bark to the CPU NMI input; read-only, like the
        // LSU request bus above.
        .wdt_bark_irq_i        (`SEP_CORE.intr_wdog_timer_bark),

        .cpu_trace_valid_i     (cpu_trace_valid_o),
        .cpu_trace_addr_i      (cpu_trace_addr_o),
        .cpu_trace_interrupt_i (cpu_trace_interrupt_o),
        .cpu_trace_exc_i       (dbg_cpu_trace_exc_o),
        .fw_done_i             (fw_done_o),
        .fw_pass_i             (fw_pass_o),
        .fw_char_valid_i       (fw_char_valid_o),
        .fuse_sense_done_i     (sep_fuse_sense_done_o),
        .drbg_seed_valid_i     (drbg_seed_valid_o),
        .drbg_genbits_vld_i    (drbg_genbits_vld_o),
        .axis1_tvalid_i        (axis1_tvalid_o),
        .axis1_tready_i        (axis1_tready_o),
        .crypto_edn_ack_i      (crypto_edn_ack_o),
        .km_entropy_tvalid_i   (km_entropy_tvalid_o),
        .km_entropy_tready_i   (km_entropy_tready_o),
        // sep.sv assembles the SEP AXI mailbox onto
        // sep_internal_interrupts[7:0] and km_mbox_irq onto [14]. They are
        // different sources with different owning tests, so both are wired.
        .irq_mailbox_i         (sep_internal_interrupts_probe_o[7:0]),
        .irq_km_mbox_i         (sep_internal_interrupts_probe_o[14]),
        // sep.sv intr_dma_done. sep_dma_hash_test completes through the ISR,
        // which clears STATUS.done before software reads it.
        .irq_dma_done_i        (sep_internal_interrupts_probe_o[8]),
        // Sensed LC nibble out of the shadow probe. The W1S leaves verify
        // their start state through this probe and never read LC_STATE
        // frontdoor first, so the frontdoor path cannot observe RMA_SIP_0 /
        // RMA_CHIP_0 at all.
        .efuse_lc_raw_i        (efuse_shadow_probe_o[
            32 * efuse_pkg::ShadowIdxLcState +: 4]),
        .efuse_read_state_i    (efuse_read_state_o),
        .efuse_program_state_i  (efuse_program_state_o),
        .secure_tm_i           (secure_tm_o),
        .sec_dis_i             (lcc_security_disable_probe_o),
        .demote_1_i            (lcc_demote_state_1_probe_o),
        .demote_2_i            (lcc_demote_state_2_probe_o),
        .cpu_reset_n_i         (sep_cpu_reset_n_o),
        .sep_reset_n_i         (dbg_sep_reset_n_o),
        .spi_cs_n_i            (spi_cs_n_o),
        .spi_sck_i             (spi_sck_o),
        .spi_mosi_i            (spi_mosi_o),
        // Values SEP receives, after the pin-or-TDR mux.
        .jtag_sep_reset_n_ovrd_i (jtag_sep_reset_ctrl_drive.ovrd.sep_reset_n_ovrd),
        .jtag_sep_reset_n_val_i  (jtag_sep_reset_ctrl_drive.val.sep_reset_n_val),

        .in_req_i          (smn_inbound_req_drive),
        .in_resp_i         (smn_inbound_resp_w),
        .xbar_req_i        (`SEP_CORE.smn_inbound_to_sep_axi_req),
        .xbar_resp_i       (`SEP_CORE.smn_inbound_to_sep_axi_resp),
        .sys_csr_arvalid_i (sys_csr_axil_arvalid_o),
        .sys_csr_arready_i (sys_csr_axil_arready_o),
        .sys_csr_awvalid_i (sys_csr_axil_awvalid_o),
        .sys_csr_awready_i (sys_csr_axil_awready_o),
        .lsu_req_i         (`SEP_CORE.u_sep_cpu.lsu_axi_req),
        .lsu_resp_i        (`SEP_CORE.u_sep_cpu.lsu_axi_resp),
        .lsu_raw_req_i     (fcov_lsu_raw_req),
        .lsu_raw_live_i    (fcov_lsu_raw_live),
        .alias_in_req_i    (`SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_req),
        .alias_in_resp_i   (`SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_axi_resp),
        .alias_out_req_i   (`SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_precut_axi_req),
        .route_req_i       (`SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_axi_req),
        .route_resp_i      (`SEP_CORE.u_sep_system_peripherals.sep_system_peripheral_56_remapped_axi_resp),
        .route_sel_aw_i    (3'(`SEP_CORE.u_sep_system_peripherals.address_remap_demux_select_aw)),
        .route_sel_ar_i    (3'(`SEP_CORE.u_sep_system_peripherals.address_remap_demux_select_ar)),
        .pre_out_req_i     (`SEP_CORE.u_sep_system_peripherals.pre_outbound_filter_axi_req),
        .pre_out_resp_i    (`SEP_CORE.u_sep_system_peripherals.pre_outbound_filter_axi_resp),
        .out_req_i         (smn_outbound_req_w),
        .out_resp_i        (smn_outbound_resp_w),
        .smc_req_i         (ext_to_smc_req_w),
        .smc_resp_i        (ext_to_smc_resp_w),
        .ext_req_i         (u_dut.axi_extension_axi_req),
        .ext_resp_i        (u_dut.axi_extension_axi_resp),
        .trng_req_i        (u_dut.ext_trng_axil_req),
        .trng_resp_i       (u_dut.ext_trng_axil_resp),
        .trng_rsp_on_i     (trng_rsp_on),
        .dma_req_i         (`SEP_CORE.dma_axi_req),
        .dma_resp_i        (`SEP_CORE.dma_axi_resp),
        .dma_raw_req_i     (`SEP_CORE.u_sep_dma_wrap.dma_axi_req_raw),
        .dma_csr_req_i     (`SEP_CORE.dma_csr_req),
        .dma_csr_resp_i    (`SEP_CORE.dma_csr_rsp),
        .irq_dma_error_i   (sep_internal_interrupts_probe_o[10]),
        .rom_req_i         (pr_rom_req_o),
        .rom_we_i          (pr_rom_we_o),
        .rom_addr_i        (pr_rom_addr_o),
        .rom_rvalid_i      (pr_rom_rvalid_o),
        .rom_rdata_i       (pr_rom_rdata_o),
        .iccm_clken_i      (|u_dut.sep_cpu_tcm_req.iccm_clken),
        .iccm_wren_i       (|u_dut.sep_cpu_tcm_req.iccm_wren_bank),
        .dccm_clken_i      (|u_dut.sep_cpu_tcm_req.dccm_clken),
        .dccm_wren_i       (|u_dut.sep_cpu_tcm_req.dccm_wren_bank),
        .in_f_en_i         (fcov_in_f_en),
        .in_f_rd_i         (fcov_in_f_rd),
        .in_f_wr_i         (fcov_in_f_wr),
        .in_f_ns_i         (fcov_in_f_ns),
        .in_f_burst_i      (fcov_in_f_burst),
        .in_f_src_i        (fcov_in_f_src),
        .in_f_start_i      (fcov_in_f_start),
        .in_f_end_i        (fcov_in_f_end),
        .out_f_en_i        (fcov_out_f_en),
        .out_f_rd_i        (fcov_out_f_rd),
        .out_f_wr_i        (fcov_out_f_wr),
        .out_f_ns_i        (fcov_out_f_ns),
        .out_f_burst_i     (fcov_out_f_burst),
        .out_f_src_i       (fcov_out_f_src),
        .out_f_start_i     (fcov_out_f_start),
        .out_f_end_i       (fcov_out_f_end),
        .al_valid_i        (fcov_al_valid),
        .al_cache_i        (fcov_al_cache),
        .al_start_i        (fcov_al_start),
        .al_end_i          (fcov_al_end),
        .al_offset_i       (fcov_al_offset),
        .ap_valid_i        (fcov_ap_valid),
        .stee_valid_i      (fcov_stee_valid),
        .sep_base_i        (`SEP_CORE.u_sep_system_peripherals.sep_global_base_addr),
        .sep_size_i        (`SEP_CORE.u_sep_system_peripherals.sep_region_size),
        .smu_base_i        (`SEP_CORE.u_sep_system_peripherals.smu_global_base_addr),
        .smu_size_i        (`SEP_CORE.u_sep_system_peripherals.smu_region_size),
        .local_base_i      (`SEP_CORE.sep_local_base_addr),
        .smc_base_i        (u_dut.smc_global_base_addr_i),
        .smc_size_i        (u_dut.smc_region_size_i),
        .smc_fuse_done_i   (u_dut.smc_fuse_sense_done_i),
        .sep_debug_i       (`SEP_CORE.feat_ctrl.sep_debug),

        // Phase 2 SPI and DMA taps (docs/SEP_FCOV.adoc, SPI and DMA groups,
        // Sampled signals): read-only, no force.
        .spi_active_i      (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.active),
        .spi_tx_stall_i    (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.tx_stall),
        .spi_rx_stall_i    (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.rx_stall),
        .spi_tx_qd_i       (spi_tx_qd_probe_o),
        .spi_rx_qd_i       (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.rx_qd),
        .spi_cmd_qd_i      (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.cmd_qd),
        .spi_tx_wm_i       (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.tx_wm),
        .spi_tx_empty_i    (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.tx_empty),
        .spi_tx_full_i     (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.tx_full),
        .spi_rx_wm_i       (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.rx_wm),
        .spi_rx_empty_i    (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.rx_empty),
        .spi_rx_full_i     (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.rx_full),
        .spi_cmd_busy_i    (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.command_busy),
        .spi_reg2hw_i      (`SEP_CORE.u_sep_io.u_sep_ot_spi_wrap.u_spi_host.reg2hw),
        .dma_reg2hw_i      (`SEP_CORE.u_sep_dma_wrap.u_secure_dma.reg2hw),
        .dma_aborted_i     (`SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.status_aborted_qs),
        .dma_err_code_i    ({
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_asid_error_qs,
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_range_valid_error_qs,
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_base_limit_error_qs,
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_bus_error_qs,
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_size_error_qs,
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_opcode_error_qs,
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_dst_addr_error_qs,
            `SEP_CORE.u_sep_dma_wrap.u_secure_dma.u_secure_dma_reg.error_code_src_addr_error_qs}),
        .dma_busy_i        (dma_busy_probe_o),
        .irq_dma_chunk_i   (sep_internal_interrupts_probe_o[9]),
        .irq_spi_i         (sep_internal_interrupts_probe_o[13]),

        // Mailbox, IRQ and PIC taps (docs/SEP_FCOV.adoc, mailbox, IRQ and
        // PIC groups, Signal aliases): read-only, no force.
        .vec_i             (sep_internal_interrupts_probe_o),
        .smc_irq_i         (smc_mailbox_interrupt_o),
        .pic_prio_i        (fcov_pic_prio),
        .pic_en_i          (fcov_pic_en),
        .pic_gw_cfg_i      (fcov_pic_gw_cfg),
        .pic_cfg_i         (fcov_pic_cfg),
        .pic_gw_clr_i      (fcov_pic_gw_clr),
        .pic_req_i         (fcov_pic_req),
        .pic_req_gw_i      (fcov_pic_req_gw),
        .pic_wren_i        (fcov_pic_wren),
        .pic_waddr_i       (fcov_pic_waddr),
        .pic_wdata_i       (fcov_pic_wdata),
        .pic_rd_i          (pic_rd_data_probe_o),
        .pic_claim_i       (fcov_pic_claim),
        .tlu_mstatus_mie_i (fcov_tlu_mstatus),
        .tlu_mie_i         (fcov_tlu_mie),
        .tlu_mip_i         (fcov_tlu_mip),
        .tlu_take_ext_i    (fcov_tlu_take_ext),
        .tlu_take_nmi_i    (fcov_tlu_take_nmi),
        .tlu_take_timer_i  (fcov_tlu_take_tmr),
        .tlu_take_soft_i   (fcov_tlu_take_sw),
        .tlu_soft_int_i    (fcov_tlu_soft_int),
        .mb_status_i       (fcov_mb_status),
        .mb_irqs_i         (fcov_mb_irqs),
        .mb_irqen_i        (fcov_mb_irqen),
        .mb_error_i        (fcov_mb_error),
        .mb_wirqt_i        (fcov_mb_wirqt),
        .mb_rirqt_i        (fcov_mb_rirqt),
        .mb_irq_i          (fcov_mb_irq),
        .mf_usage_i        (fcov_mf_usage),
        .mf_full_i         (fcov_mf_full),
        .mf_push_i         (fcov_mf_push),
        .mf_pop_i          (fcov_mf_pop),
        .mf_flush_i        (fcov_mf_flush),
        .mbx_req_i         (`SEP_CORE.u_sep_system_peripherals.mailbox_axil_req),
        .mbx_resp_i        (`SEP_CORE.u_sep_system_peripherals.mailbox_axil_resp),
        .filt_iso_w_i      (`SEP_CORE.u_sep_system_peripherals.u_inbound_filter.isolate_write),
        .filt_iso_r_i      (`SEP_CORE.u_sep_system_peripherals.u_inbound_filter.isolate_read),
        .filt_nwm_i        (`SEP_CORE.u_sep_system_peripherals.u_inbound_filter.no_write_filter_matches),
        .filt_nrm_i        (`SEP_CORE.u_sep_system_peripherals.u_inbound_filter.no_read_filter_matches),
        .filt_hit_i        (`SEP_CORE.u_sep_system_peripherals.u_inbound_filter.write_filter_hit_idx),
        .filt_awvalid_i    (`SEP_CORE.u_sep_system_peripherals.u_inbound_filter.axi_in_req_i.aw_valid),
        .filt_arvalid_i    (`SEP_CORE.u_sep_system_peripherals.u_inbound_filter.axi_in_req_i.ar_valid),
        .filt_locked_i     (fcov_filt_locked),
        .alert_pulse_i     (crypto_alert_pulse_probe_o),
        .err_pulse_i       (sep_cpu_ctrl_err_pulse_probe_o),
        .ext_irq_i         (sep_ext_interrupts_i),
        .out_resp_hold_i   (smn_outbound_resp_hold_i),
        .out_rd_slverr_i   (smn_outbound_rd_slverr_i),
        .spi_irq_field_i   (sep_io_spi_req_w.irq),

        // Memory, boot, reset, WDT and clock taps.
        .clk_wdt_i         (clk_wdt_i),
        .clk_ref_i         (clk_ref_i),
        .wdt_rst_n_i       (wdt_rst_ni_i),
        .dbg_rstb_i        (dbg_rstb_i),
        .scan_rst_n_i      (scan_rst_ni_i !== 1'b0),
        .test_en_i         (test_en_i === 1'b1),
        .jtag_tck_i        (jtag_core_tck),
        .jtag_tms_i        (jtag_core_tms),
        .jtag_tdi_i        (jtag_core_tdi),
        .jtag_trst_n_i     (jtag_core_trst_n),
        .jtag_tdo_i        (jtag_tdo_o),
        .ext_boot_done_i   (ext_boot_seq_done_i),
        .mpc_run_req_i     (mpc_reset_run_req),
        .mpc_run_sync_i    (mpc_run_sync_probe_o),
        .strap_i           (test_en_strap_i),
        .wdt_rst_req_i     (wdt_timer_rst_req_o),
        .ip_rst_n_i        (`SEP_CORE.sep_crypto_gated_rst_n),
        .iso_req_i         (crypto_isolate_req_probe_o),
        .iso_ack_i         (crypto_isolated_probe_o),
        .aon_rst_n_i       (aon_rst_n_probe_o),
        .sep_wdt_reset_n_i (sep_wdt_reset_n_probe_o),
        .km_cond_rst_n_i   (km_cond_rst_probe_o),
        .refcnt_rst_n_i    (refcnt_rst_n_probe_o),
        .efuse_rst_n_i     (efuse_rst_sync_probe_o),
        .jtag_rst_ctrl_i   (jtag_sep_reset_ctrl_drive),
        .dmi_rst_vec_i     (fcov_dmi_rst_vec),
        .wdt_axi_req_i     (`SEP_CORE.u_sep_wdt_wrap.u_wdt_axi_to_axi_lite.narrow_req),
        .wdt_axi_resp_i    (`SEP_CORE.u_sep_wdt_wrap.u_wdt_axi_to_axi_lite.narrow_resp),
        .wdt_axi_off_req_i (`SEP_CORE.u_sep_wdt_wrap.sep_wdt_axi_req_offset),
        .wdt_axi_off_resp_i(`SEP_CORE.u_sep_wdt_wrap.sep_wdt_axi_resp_o),
        .wdt_axil_req_i    (`SEP_CORE.u_sep_wdt_wrap.axi_lite_req),
        .wdt_axil_resp_i   (`SEP_CORE.u_sep_wdt_wrap.axi_lite_resp),
        .wdt_tl_h2d_i      (`SEP_CORE.u_sep_wdt_wrap.tl_d_i),
        .wdt_tl_d2h_i      (`SEP_CORE.u_sep_wdt_wrap.tl_d_o),

        // Memory, boot, reset taps of the CPU path, the memory macros and
        // the debug interface.
        .cpu_trace_insn_i   (cpu_trace_insn_o),
        .cpu_trace_ecause_i (cpu_trace_ecause_o),
        .cpu_trace_tval_i   (cpu_trace_tval_o),
        .ecc_dbg_i          (ext_debug_bus_o[367:364]),
        .sram_req_i         (pr_sram_req_o),
        .sram_rvalid_i      (pr_sram_rvalid_o),
        .tcm_axi_req_i      (`SEP_CORE.cpu_tcm_axi_req),
        .tcm_axi_resp_i     (`SEP_CORE.cpu_tcm_axi_resp),
        .tcm_i_clken_i      (pr_tcm_iccm_clken_o),
        .tcm_i_wren_i       (pr_tcm_iccm_wren_o),
        .tcm_i_addr_i       (pr_tcm_iccm_addr_o),
        .tcm_i_wdata_i      (pr_tcm_iccm_wdata_o),
        .tcm_i_wecc_i       (pr_tcm_iccm_wecc_o),
        .tcm_i_rdata_i      (pr_tcm_iccm_rdata_o),
        .tcm_i_recc_i       (pr_tcm_iccm_recc_o),
        .tcm_d_clken_i      (pr_tcm_dccm_clken_o),
        .tcm_d_wren_i       (pr_tcm_dccm_wren_o),
        .tcm_d_addr_i       (pr_tcm_dccm_addr_o),
        .tcm_d_wdata_i      (pr_tcm_dccm_wdata_o),
        .tcm_d_wecc_i       (pr_tcm_dccm_wecc_o),
        .tcm_d_rdata_i      (pr_tcm_dccm_rdata_o),
        .tcm_d_recc_i       (pr_tcm_dccm_recc_o),
        .ifu_arvalid_i      (pr_ifu_arvalid_o),
        .ifu_arready_i      (pr_ifu_arready_o),
        .ifu_araddr_i       (pr_ifu_araddr_o),
        .ifu_arid_i         (pr_ifu_arid_o),
        .ifu_rvalid_i       (pr_ifu_rvalid_o),
        .ifu_rready_i       (pr_ifu_rready_o),
        .ifu_rresp_i        (pr_ifu_rresp_o),
        .ifu_rid_i          (pr_ifu_rid_o),
        .ifu_rlast_i        (pr_ifu_rlast_o),
        .ifu_rom_req_i      (`SEP_CORE.ifu_rom_axi_req),
        .ifu_sram_req_i     (`SEP_CORE.ifu_sram_axi_req),
        .lsu_rom_req_i      (`SEP_CORE.lsu_rom_axi_req),
        .lsu_rom_resp_i     (`SEP_CORE.lsu_rom_axi_resp),
        .lsu_xbar_req_i     (`SEP_CORE.lsu_xbar_axi_req),
        .lsu_xbar_resp_i    (`SEP_CORE.lsu_xbar_axi_resp),
        .rom_macro_req_i    (pr_rom_macro_req_o),
        .rom_macro_addr_i   (pr_rom_macro_addr_o),
        .tlu_mcause_i       (fcov_tlu_mcause),
        .tlu_mscause_i      (fcov_tlu_mscause),
        .tlu_mdccmect_i     (fcov_tlu_mdccmect),
        .tlu_miccmect_i     (fcov_tlu_miccmect),
        .tlu_dccm_ce_req_i  (fcov_tlu_dccm_ce),
        .tlu_iccm_ce_req_i  (fcov_tlu_iccm_ce),
        .tlu_ce_int_i       (fcov_tlu_ce_int),
        .tlu_wr_dccmect_i   (fcov_tlu_wr_dccmect),
        .tlu_wr_iccmect_i   (fcov_tlu_wr_iccmect),
        .tlu_csr_wt_i       (fcov_tlu_csr_wt),
        .lsu_m_valid_i      (fcov_lsu_m_valid),
        .lsu_m_load_i       (fcov_lsu_m_load),
        .lsu_m_store_i      (fcov_lsu_m_store),
        .lsu_m_dma_i        (fcov_lsu_m_dma),
        .lsu_m_addr_i       (fcov_lsu_m_addr),
        .nmi_vec_i          (`SEP_CORE.nmi_vec),
        .dmi_en_i           (fcov_dmi_en),
        .dmi_addr_i         (fcov_dmi_addr),
        .dmi_wr_en_i        (fcov_dmi_wr_en),
        .dmi_core_en_i      (dmi_core_enable_i === 1'b1),
        .dmi_uncore_cfg_i   (dmi_uncore_enable_i === 1'b1),
        .dmi_uncore_en_i    (dmi_uncore_en_o),
        .dmi_uncore_wr_en_i (dmi_uncore_wr_en_o),

        // Crypto and entropy taps.
        .eng_idle_i            (fcov_eng_idle),
        .alert_tx_i            (fcov_alert_rx),
        .drbg_int_req_i        (`FC_CRY.drbg_int_axis_req),
        .drbg_int_rsp_i        (`FC_CRY.drbg_int_axis_rsp),
        .ext_trng_req_i        (fcov_ext_trng_req),
        .ext_trng_tready_i     (ext_trng_tready_o),
        .ext_trng_irq_i        (`SEP_CORE.ext_trng_irq_i),
        .ext_trng_sel_i        (`SEP_CORE.ext_trng_src_sel),
        .pool_level_i          (`SEP_CORE.u_entropy_fifo.fifo_level_o),
        .pool_low_i            (`SEP_CORE.u_entropy_fifo.pool_low_o),
        .pool_fill_stall_i     (`SEP_CORE.u_entropy_fifo.fill_stall_o),
        .pool_clear_i          (`SEP_CORE.u_entropy_fifo.entropy_clear_i),
        .hmac_reg2hw_i         (`FC_HMAC.reg2hw),
        .hmac_hw2reg_i         (`FC_HMAC.hw2reg),
        .hmac_intr_i           ({`FC_CRY.intr_hmac_err_o,
                                 `FC_CRY.intr_hmac_fifo_empty_o,
                                 `FC_CRY.intr_hmac_done_o}),
        .hmac_key_valid_i      (`FC_CRY.u_hmac_wrapper_s3c_scan.hmac_keymgr_key.valid),
        .aes_reg2hw_i          (`FC_AES.reg2hw),
        .aes_hw2reg_i          (`FC_AES.hw2reg),
        .aes_op_i              (`FC_AES.u_aes_core.aes_op_q),
        .aes_mode_i            (`FC_AES.u_aes_core.aes_mode_q),
        .aes_key_len_i         (`FC_AES.u_aes_core.key_len_q),
        .aes_prs_rate_i        (`FC_AES.u_aes_core.prng_reseed_rate_q),
        .aes_sideload_i        (`FC_AES.u_aes_core.sideload_q),
        .aes_manual_op_i       (`FC_AES.u_aes_core.manual_operation_q),
        .aes_ctrl_qe_i         (`FC_AES.u_aes_core.ctrl_qe),
        .aes_ctrl_we_i         (`FC_AES.u_aes_core.ctrl_we),
        .aes_ctrl_err_update_i (`FC_AES.u_aes_core.ctrl_err_update),
        .aes_aux_regwen_i      (`FC_AES.u_reg.ctrl_aux_regwen_qs),
        .aes_key_valid_i       (`FC_CRY.u_aes_wrapper_s3c_scan.aes_keymgr_key.valid),
        .kmac_reg2hw_i         (`FC_KMAC.reg2hw),
        .kmac_hw2reg_i         (`FC_KMAC.hw2reg),
        .kmac_mode_q_i         (`FC_KMAC.gen_entropy.u_entropy.mode_q),
        .kmac_timer_expired_i  (`FC_KMAC.gen_entropy.u_entropy.timer_expired),
        .kmac_hash_cnt_i       (`FC_KMAC.entropy_hash_cnt),
        .kmac_intr_i           ({`FC_CRY.intr_kmac_err_o,
                                 `FC_CRY.intr_kmac_fifo_empty_o,
                                 `FC_CRY.intr_kmac_done_o}),
        .otbn_status_i         (`FC_OTBN.status_q),
        .otbn_errs_fatal_i     (`FC_OTBN.software_errs_fatal_q),
        .otbn_reg2hw_i         (`FC_OTBN.reg2hw),
        .otbn_hw2reg_i         (`FC_OTBN.hw2reg),
        .otbn_done_i           (`FC_OTBN.done),
        .otbn_insn_cnt_i       (`FC_OTBN.insn_cnt),
        .otbn_intr_i           (`FC_CRY.intr_otbn_done_o),
        .csrng_reg2hw_i        (`SEP_DRBG.u_csrng.reg2hw),
        .csrng_hw2reg_i        (`SEP_DRBG.u_csrng.hw2reg),
        .csrng_app0_req_i      (`SEP_DRBG.u_csrng.u_csrng_core.csrng_cmd_i[0]),
        .csrng_app0_ack_i      (`SEP_DRBG.u_csrng.u_csrng_core.csrng_cmd_o[0].csrng_rsp_ack),
        .csrng_intr_i          ({`FC_CRY.intr_cs_fatal_err_o,
                                 `FC_CRY.intr_cs_hw_inst_exc_o,
                                 `FC_CRY.intr_cs_entropy_req_o,
                                 `FC_CRY.intr_cs_cmd_req_done_o}),
        .csrng_regwen_i        (`SEP_DRBG.u_csrng.u_reg.regwen_qs),
        .edn_reg2hw_i          (`SEP_DRBG.u_edn.reg2hw),
        .edn_hw2reg_i          (`SEP_DRBG.u_edn.hw2reg),
        .edn_intr_i            ({`FC_CRY.intr_edn_fatal_err_o,
                                 `FC_CRY.intr_edn_cmd_req_done_o}),
        .edn_regwen_i          (`SEP_DRBG.u_edn.u_reg.regwen_qs),
        .esrc_reg_in_i         (`SEP_ESRC.reg_in),
        .esrc_reg_out_i        (`SEP_ESRC.reg_out),
        .esrc_boot_done_i      (`SEP_ESRC.boot_phase_done),
        .esrc_sm_alert_i       (`SEP_ESRC.main_sm_alert),
        .esrc_sm_idle_i        (`SEP_ESRC.main_sm_idle),
        .esrc_sm_err_i         (`SEP_ESRC.main_sm_err),
        .esrc_ht_fail_i        (`SEP_ESRC.ht_fail_pulse),
        .esrc_pers_fail_i      (`SEP_ESRC.persistent_failure),
        .esrc_autotune_fail_i  (`SEP_ESRC.autotune_fail),
        .esrc_biw_obs_push_i   (`SEP_ESRC.biw_obs_push),
        .esrc_biw_obs_level_i  (`SEP_ESRC.biw_obs_level),
        .esrc_biw_obs_ovf_i    (`SEP_ESRC.biw_obs_overflow),
        .esrc_noise_obs_push_i (`SEP_ESRC.noise_obs_push),
        .esrc_noise_obs_level_i (`SEP_ESRC.noise_obs_level),
        .esrc_noise_obs_ovf_i  (`SEP_ESRC.noise_obs_overflow),
        .esrc_noise_obs_lane_i (`SEP_ESRC.noise_obs_lane_sel_eff),
        .esrc_noise_obs_flush_i (`SEP_ESRC.noise_obs_flush),
        .esrc_fifo_level_i     (`SEP_ESRC.fifo_level),
        .esrc_fifo_ovf_i       (`SEP_ESRC.fifo_overflow),
        .esrc_fifo_unf_i       (`SEP_ESRC.fifo_underflow),
        .esrc_fifo_err_i       (`SEP_ESRC.fifo_error),
        .esrc_fifo_wptr_i      (`SEP_ESRC.fifo_wptr),
        .esrc_fifo_rptr_i      (`SEP_ESRC.fifo_rptr),
        .esrc_detune_i         (esrc_detune_o),
        // ESRC, DRBG and external TRNG taps.
        .trng_rst_i            (trng_reset_active_probe_o),
        .edn_req_i             (crypto_edn_req_o),
        .edn_fips_i            (crypto_edn_fips_o),
        .edn_bus_i             (crypto_edn_bus_o),
        .pool_edn_req_i        (pool_edn_req_o),
        .pool_edn_ack_i        (pool_edn_ack_o),
        .pool_edn_bus_i        (pool_edn_bus_o),
        .pool_edn_fips_i       (pool_edn_fips_o),
        .mux_req_i             (`FC_CRY.entropy_muxed_req),
        .mux_rsp_i             (`FC_CRY.entropy_muxed_rsp),
        .esrc_decor_bytes_i    (esrc_decor_bytes_o),
        .esrc_decor_valid_i    (esrc_decor_valid_o),
        .esrc_compress_vld_i   (esrc_compress_vld_o),
        .esrc_whiten_push_i    (esrc_whiten_push_o),
        .esrc_decor_noise_i    (esrc_decor_noise_o),
        .esrc_par_inj_i        (esrc_fifo_parity_inject_i === 1'b1),
        .esrc_ptr_inj_i        (esrc_fifo_ptr_inject_i === 1'b1),
        // eFuse, lifecycle and SEC_DIS taps.
        .shim_cmd_i            (`SEP_CORE.efuse_shim_command_req_o),
        .shim_resp_i           (`SEP_CORE.efuse_shim_command_resp_i),
        .sense_fsm_resp_v_i    (efuse_shadow_resp_valid_o),
        .sense_fsm_done_i      (efuse_shadow_sense_done_o),
        .efuse_shadow_i        (efuse_shadow_probe_o),
        .stored_shadow_i       (`FC_EFCTRL.u_efuse_shadow_regs.shadow_efuse),
        .feat_ctrl_i           (lcc_feat_ctrl_probe_o),
        .lc_sigint_i           (lcc_sigint_err_probe_o),
        .demote_lock_1_i       (lcc_demote_lock_1_probe_o),
        .demote_lock_2_i       (lcc_demote_lock_2_probe_o),
        .sep_fuse_dft_disable_i (sep_fuse_dft_disable_o),
        .smc_fuse_dft_disable_i (smc_fuse_dft_disable_o),
        .jtag_req_i            (j_axil_req_drive),
        .jtag_resp_i           (j_axil_resp_w),
        .irq_token_fault_i     (sep_internal_interrupts_probe_o[39]),
        .tok_sip_i             (`FC_TOKEN.rma_sip_token_match_q_n0_scan),
        .tok_chp_i             (`FC_TOKEN.rma_chiplet_token_match_q_n0_scan),
        .tok_sdis_i            (`FC_TOKEN.sec_disable_token_match_q),
        .tok_fault_i           (`FC_TOKEN.token_match_fault_sticky_q),
        .token_go_i            ({`FC_TOKEN.secure_disable_token_go,
                                 `FC_TOKEN.rma_chiplet_token_go,
                                 `FC_TOKEN.rma_sip_token_go}),
        .tok_words_i           (fcov_tok_words),
        .sec_disable_expected_i (`FC_TOKEN.sec_disable_token_rev),
        .rd_addr_err_i         (`FC_EFCTRL.read_addr_error),
        .pg_addr_err_i         (`FC_EFCTRL.program_addr_error),
        .req_err_i             (`FC_EFCTRL.efuse_req_err),
        .cmp_match_p_i         (token_cmp_match_p_o),
        .cmp_match_n_i         (token_cmp_match_n_o),
        .latch_sticky_i        (fcov_latch_sticky),
        .latch_valid_i         ({token_digest_sdis_valid_o, token_digest_chiplet_valid_o,
                                 token_digest_valid_o}),
        .latch_test_en_i       ({token_digest_sdis_test_en_o, token_digest_chiplet_test_en_o,
                                 token_digest_test_en_o}),
        .jtag_filt_sigint_i    (jtag_filter_lc_sigint_err_probe_o),
        .lc_state_i            (lc_state_probe_o),
        .lc_dec_data_i         (lc_dec_data_probe_o),
        .jtag_id_i             (jtag_id_probe_o),
        .efuse_read_error_i    (efuse_read_error_o),
        .efuse_read_done_i     (efuse_read_done_o),
        .efuse_read_busy_i     (efuse_read_busy_o),
        .efuse_program_error_i (efuse_program_error_o),
        .efuse_program_done_i  (efuse_program_done_o),
        .efuse_program_busy_i  (efuse_program_busy_o),
        // Key Manager taps (docs/SEP_FCOV.adoc, Key Manager groups, Sampled
        // signals): read-only, no force.
        .km_axi_req_i          (`FC_KM.cpu_axil_req),
        .km_axi_resp_i         (`FC_KM.cpu_axil_resp),
        .km_axi_err_i          ({`FC_KM.cpu_axi_decerr, `FC_KM.cpu_axi_slverr}),
        .km_mem_valid_i        (`FC_KM.u_cpu.mem_valid),
        .km_mem_ready_i        (`FC_KM.u_cpu.mem_ready),
        .km_mem_instr_i        (`FC_KM.u_cpu.mem_instr),
        .km_mem_addr_i         (`FC_KM.u_cpu.mem_addr),
        .km_mem_wstrb_i        (`FC_KM.u_cpu.mem_wstrb),
        .km_mem_rdata_i        (`FC_KM.u_cpu.mem_rdata),
        .km_err_flags_i        ({`FC_KM.rom_access_violation, `FC_KM.exec_violation,
                                 `FC_KM.cpu_rom_write_err, `FC_KM.cpu_sram_parity_err,
                                 `FC_KM.cpu_rom_parity_err}),
        .km_trap_i             (`FC_KM.cpu_trap),
        .km_irq_active_i       (`FC_KM.u_cpu.u_picorv32.irq_active),
        .km_insn_opcode_i      (`FC_KM.u_cpu.u_picorv32.dbg_insn_opcode),
        .km_cpu_irq_i          (`FC_KM.cpu_irq),
        .km_cpu_mbox_irq_i     (`FC_KM.cpu_mbox_irq),
        .km_cpu_sk_irq_i       (`FC_KM.abr_mlkem_sharedkey_irq_i),
        .km_irq_status_i       (km_csr_irq_status_o),
        .km_irq_enable_i       (km_csr_irq_enable_o),
        .km_cold_boot_done_i   (km_csr_cold_boot_done_o),
        .km_sram_exec_mode_i   (km_csr_sram_exec_mode_o),
        .km_sram_lock_i        (`FC_KM.sram_lock_bits),
        .km_sram_viol_i        (`FC_KM.u_kmcsr.hwif_out.SRAM_WRITE_LOCK_VIOLATION.violation_bits.value),
        .km_sram_viol_pulse_i  (`FC_KM.sram_write_lock_violation_region),
        .km_scr_key_i          (km_csr_scrambler_key_o),
        .km_scr_ctrl_i         (km_csr_scrambler_ctrl_o),
        .km_scr_en_i           (`FC_KM.scrambler_enable),
        .km_scr_lock_i         (`FC_KM.scrambler_lock),
        .km_otp_rlock_i        (km_csr_otp_read_lock_o),
        .km_otp_rlock_cold_i   (km_csr_otp_read_lock_cold_o),
        .km_otp_chg_i          (km_csr_otp_change_status_o),
        .km_irq_entry_addr_i   (`FC_KM.irq_entry_addr),
        .km_irq_entry_lock_i   (`FC_KM.u_kmcsr.hwif_out.IRQ_ENTRY_LOCK.lock.value),
        .km_kpv_ctrl_i         (km_kpv_ctrl_o),
        .km_kpv_words_i        (km_kpv_words_o),
        .km_kpv_scr_key_i      (`FC_KM.u_kpv.kpv_hwif_out.KPV_SCRAMBLER_KEY.key.value),
        .km_kpv_scr_ctrl_i     ({`FC_KM.u_kpv.kpv_hwif_out.KPV_SCRAMBLER_CTRL.lock.value,
                                 `FC_KM.u_kpv.kpv_hwif_out.KPV_SCRAMBLER_CTRL.enable.value}),
        .km_mbx_in_depth_i     (`FC_KMBX.inbound_depth),
        .km_mbx_out_depth_i    (`FC_KMBX.outbound_depth),
        .km_mbx_flags_i        ({`FC_KMBX.outbound_full, `FC_KMBX.outbound_empty,
                                 `FC_KMBX.inbound_full, `FC_KMBX.inbound_empty}),
        .km_mbx_hs_i           ({`FC_KMBX.outbound_rvalid & `FC_KMBX.outbound_rready,
                                 `FC_KMBX.outbound_wvalid & `FC_KMBX.outbound_wready,
                                 `FC_KMBX.inbound_rvalid & `FC_KMBX.inbound_rready,
                                 `FC_KMBX.inbound_wvalid & `FC_KMBX.inbound_wready}),
        .km_mbx_sep_i          ({`FC_KMBX.outbound_rdata[32], `FC_KMBX.outbound_wdata[32],
                                 `FC_KMBX.inbound_rdata[32], `FC_KMBX.inbound_wdata[32]}),
        .km_mbx_err_i          ({`FC_KMBX.sep_outbound_underflow_detected,
                                 `FC_KMBX.sep_inbound_overflow_detected,
                                 `FC_KMBX.km_inbound_underflow_detected,
                                 `FC_KMBX.km_outbound_overflow_detected}),
        .km_mbx_km_irq_i       ({`FC_KMBX.km_hwif_out.KM_IRQ_STATUS.flushed_by_sep.value,
                                 `FC_KMBX.km_hwif_out.KM_IRQ_STATUS.inbound_underflow.value,
                                 `FC_KMBX.km_hwif_out.KM_IRQ_STATUS.outbound_overflow.value}),
        .km_mbx_km_en_i        ({`FC_KMBX.km_hwif_out.KM_IRQ_ENABLE.flushed_by_sep_en.value,
                                 `FC_KMBX.km_hwif_out.KM_IRQ_ENABLE.inbound_underflow_en.value,
                                 `FC_KMBX.km_hwif_out.KM_IRQ_ENABLE.outbound_overflow_en.value,
                                 `FC_KMBX.km_hwif_out.KM_IRQ_ENABLE.outbound_write_space_avail_en.value,
                                 `FC_KMBX.km_hwif_out.KM_IRQ_ENABLE.inbound_read_data_avail_en.value}),
        .km_mbx_km_ctrl_i      ({`FC_KMBX.km_hwif_out.KM_CTRL.flush.value,
                                 `FC_KMBX.km_hwif_out.KM_CTRL.inbound_underflow_resp.value,
                                 `FC_KMBX.km_hwif_out.KM_CTRL.outbound_overflow_resp.value}),
        .km_mbx_km_sepset_i    (`FC_KMBX.km_hwif_out.KM_WRITE_SEPARATOR.set.value),
        .km_mbx_sep_irq_i      ({`FC_KMBX.sep_hwif_out.SEP_IRQ_STATUS.flushed_by_km.value,
                                 `FC_KMBX.sep_hwif_out.SEP_IRQ_STATUS.outbound_underflow.value,
                                 `FC_KMBX.sep_hwif_out.SEP_IRQ_STATUS.inbound_overflow.value}),
        .km_mbx_sep_sepset_i   (`FC_KMBX.sep_hwif_out.SEP_WRITE_SEPARATOR.set.value),
        .km_mbx_flush_i        ({`FC_KMBX.sep_flush_active, `FC_KMBX.km_flush_active}),
        .km_smp_cfg_i          ({`FC_KSMP.hwif_out.CFG.timeout.value, `FC_KSMP.hwif_out.CFG.prefetch.value}),
        .km_smp_sticky_i       ({`FC_KSMP.hwif_out.STATUS.stream_err.value,
                                 `FC_KSMP.hwif_out.STATUS.timeout_err.value}),
        .km_smp_count_good_i   (`FC_KSMP.count_good),
        .km_smp_count_bad_i    (`FC_KSMP.count_bad),
        .km_smp_prefetched_i   (`FC_KSMP.prefetched_valid),
        .km_smp_prefetch_data_i (`FC_KSMP.prefetch_data_reg),
        .km_smp_state_i        (3'(`FC_KSMP.state_q)),
        .km_smp_tvalid_i       (`FC_KSMP.tvalid),
        .km_smp_tready_i       (`FC_KSMP.drbg_axis_resp_o.tready),
        .km_smp_tstrb_i        (`FC_KSMP.tstrb),
        .km_smp_req_i          (`FC_KM.drbg_req),
        .km_smp_resp_i         (`FC_KM.drbg_resp),
        .km_wipe_i             ({`FC_KM.wipe_pulse, `FC_KM.wipe_state_i}),
        .km_otp_data_i         (`FC_KM.otp_data_i),
        .km_rom_req_i          (u_dut.km_rom_mem_req.req),
        .km_sram_if_i          ({u_dut.km_sram_mem_req.we, u_dut.km_sram_mem_req.req}),
        .km_sram_addr_i        (u_dut.km_sram_mem_req.addr),
        .km_efuse_req_i        (`FC_KM.efuse_req_o),
        .km_efuse_resp_i       (`FC_KM.efuse_resp_i),
        .km_efuse_pg_busy_i    (efuse_program_busy_o),
        .km_secure_tm_i        (secure_tm_o),
        .km_strap_i            (test_en_strap_i === 1'b1),
        .km_rst_i              ({`FC_KM.rst_warm_sync_n, `FC_KM.rst_cold_aasd_n, `FC_KM.soft_rst_n,
                                 `FC_KM.warm_rst_ni}),
        .km_iso_i              ({abr_km_isolated_probe_o, kmac_km_isolated_probe_o,
                                 hmac_km_isolated_probe_o}),
        .km_unrec_err_i        (sep_internal_interrupts_probe_o[30]),
        .km_key_valid_i        (km_engine_key_valid_o),
        .km_sk_valid_i         (km_abr_sk_valid_o),
        .km_sk_key_i           (km_abr_sk_key_o),
        .km_sk_irq_status_i    (km_abr_sk_irq_status_o),
        .km_sk_irq_enable_i    (km_abr_sk_irq_enable_o),
        .km_sram_probe_i       (km_sram_probe_o),
        // Key Manager taps of the 7.22 to 7.28 points: KM-CSR, PIC bit 31,
        // KM-OUTFIFO, the KM-BUS key-path AW channel and the HK-KPV
        // and HK-PAR stimulus readbacks.
        .km_recov_err_i        (km_csr_recov_err_o),
        .km_rec_pic_i          (sep_internal_interrupts_probe_o[31]),
        .km_outfifo_depth_i    (km_outfifo_depth_o),
        .km_key_aw_valid_i     (km_key_aw_valid_o),
        .km_key_aw_ready_i     (km_key_aw_ready_o),
        .km_key_aw_addr_i      (km_key_aw_addr_o),
        .km_kpv_flip_en_i      (km_kpv_flip_en_i),
        .km_kpv_flip_idx_i     (km_kpv_flip_index_i),
        .km_par_fired_i        (km_par_fired_o),
        .km_par_mem_i          (km_par_mem_i),
        .km_par_lane_i         (km_par_lane_i),
        .km_par_rstrb_i        (km_par_rstrb_o),
        .pic_meipt_i           (fcov_pic_meipt),
        .pic_meicurpl_i        (fcov_pic_meicurpl),
        .tlu_take_itmr_i       (fcov_tlu_take_itmr),
        .tlu_micect_i          (fcov_tlu_micect),
        .m_axi_arsize_i        (m_axi_arsize),
        // SPI and DMA.
        .spi_lsio_trig_i       (spi_lsio_trigger_probe_o),
        // Crypto bus taps of the DRBG lane, ABR extent and Key Manager
        // isolate points.
        .drbg_csrng_chan_i     (drbg_csrng_axil_chan_o),
        .drbg_edn_chan_i       (drbg_edn_axil_chan_o),
        .drbg_csrng_fwd_i      (drbg_csrng_fwd_o),
        .drbg_edn_fwd_i        (drbg_edn_fwd_o),
        .iso_slv_b_hs_i        (iso_slv_b_hs_probe_o),
        .iso_slv_r_hs_i        (iso_slv_r_hs_probe_o),
        .iso_slv_bresp_i       (iso_slv_bresp_probe_o),
        .iso_slv_rresp_i       (iso_slv_rresp_probe_o),
        // Entropy taps of the EDN auto-mode sequence, the stream-adapter FIFO,
        // the lane 0 sample-clock divider, the ESRC downsample and decorrelator
        // counts, the counter-copy inject, the conditioner output, the seed
        // packer and the CSRNG seed handshake.
        .edn_csrng_cmd_valid_i (edn_csrng_cmd_valid_o),
        .edn_csrng_cmd_ready_i (edn_csrng_cmd_ready_o),
        .edn_csrng_cmd_bus_i   (edn_csrng_cmd_bus_o),
        .drbg_adapter_push_i   (drbg_adapter_push_o),
        .esrc_rosc_clk_i       (entropy_rosc_sample_clk_i),
        .esrc_sample_clk0_i    (esrc_sample_clk_lane0_o),
        .esrc_ds_count_i       (esrc_downsample_count_o),
        .esrc_stream_gated_i   (esrc_stream_valid_gated_o),
        .esrc_div0_i           (esrc_decor_div_lane0_o),
        .esrc_cntr_inj_i       (esrc_cntr_inject_i === 1'b1),
        .esrc_cntr_tgt_i       (esrc_cntr_inject_bit_i[7:5]),
        .esrc_compress_data_i  (esrc_compress_data_o),
        .seed_word_ready_i     (`SEP_DRBG.u_csrng_seed_adapter.csrng_word_ready_o),
        .drbg_es_ack_i         (drbg_es_ack_o),
        .drbg_es_bits_i        (drbg_es_bits_o),
        .drbg_genbits_fips_i   (drbg_genbits_fips_o),
        // The eleven dbg_disable outputs, bit order of x_path_case.
        .dbg_dis_i             ({dbg_disable_sep_otp_jtag2axi_o, dbg_disable_smc_otp_jtag2axi_o,
                                 dbg_disable_smc_jtag2axi_o, dbg_disable_dfd_o,
                                 dbg_disable_dft_nonsecure_o, dbg_disable_dft_secure_o,
                                 dbg_disable_stap_host_o, dbg_disable_stap_extra_o,
                                 dbg_disable_stap_sep_o, dbg_disable_stap_smc_o,
                                 dbg_disable_stap_io_o}),

        // Fabric and CPU master taps of the fabric feature points.
        .dbg_req_i             (`SEP_CORE.dbg_axi_req),
        .dbg_resp_i            (`SEP_CORE.dbg_axi_resp),
        .cpu_ifu_arvalid_i     (pr_cpu_ifu_arvalid_o),
        .cpu_ifu_arready_i     (pr_cpu_ifu_arready_o),
        .cpu_ifu_arprot_i      (pr_cpu_ifu_arprot_o),
        .cpu_lsu_awvalid_i     (pr_cpu_lsu_awvalid_o),
        .cpu_lsu_awready_i     (pr_cpu_lsu_awready_o),
        .cpu_lsu_awprot_i      (pr_cpu_lsu_awprot_o),
        .cpu_lsu_arvalid_i     (pr_cpu_lsu_arvalid_o),
        .cpu_lsu_arready_i     (pr_cpu_lsu_arready_o),
        .cpu_lsu_arprot_i      (pr_cpu_lsu_arprot_o),
        .dma_raw_awready_i     (pr_dma_raw_awready_o),
        .dma_raw_arready_i     (pr_dma_raw_arready_o),
        .ifu_arlen_i           (pr_ifu_arlen_o),
        .dmi_rdata_i           (fcov_dmi_rdata),
        .lockstep_ctrl_i       (lockstep_ctrl_i),
        .lockstep_status_i     (lockstep_status_o.corruption_detected),
        .dbg_in_araddr_i       (pr_dbg_in_araddr_o),
        .sep_ras_i             (sep_ras_probe_o),
        // Key Manager taps of the feature points (docs/SEP_FCOV.adoc, Key
        // Manager groups, Sampled signals): read-only, no force.
        .km_unrec_port_i       (km_unrecoverable_err_o),
        .km_smp_pf_bytes_i     (`FC_KSMP.prefetch_bytes_collected),
        .km_smp_tdata_i        (`FC_KSMP.tdata),
        .km_pcpi_valid_i       (`FC_KM.u_cpu.pcpi_valid),
        .km_pcpi_insn_i        (`FC_KM.u_cpu.pcpi_insn),
        .km_pcpi_rs1_i         (`FC_KM.u_cpu.pcpi_rs1),
        .km_pcpi_rs2_i         (`FC_KM.u_cpu.pcpi_rs2),
        .km_pcpi_ready_i       (`FC_KM.u_cpu.pcpi_ready),
        .km_pcpi_rd_i          (`FC_KM.u_cpu.pcpi_rd),
        .km_aes_key0_i         (`FC_CRY.u_aes_wrapper_s3c_scan.aes_keymgr_key.key[0]),
        .km_aes_key1_i         (`FC_CRY.u_aes_wrapper_s3c_scan.aes_keymgr_key.key[1])
    );
`undef FC_EFCTRL
`undef FC_TOKEN
`undef FC_KM
`undef FC_KMBX
`undef FC_KSMP
`undef FC_CRY
`undef FC_HMAC
`undef FC_AES
`undef FC_KMAC
`undef FC_OTBN

    // DMI core enable as the CPU receives it, after the SEP gates the pin with
    // dbg_disable_o.stap_sep. The debug-module reset hold stops every DMI request
    // while that level is 1, so no frontdoor access shows the gate.
    assign dmi_core_en_probe_o = `SEP_CORE.u_sep_cpu.dmi_core_enable_i;

`undef SEP_ESRC
`undef SEP_DRBG
`undef SEP_CORE
`undef SEP_IPI

endmodule : sep_uvm_top
