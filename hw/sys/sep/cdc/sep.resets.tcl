# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# tclint-disable line-length
##########
# RESETS
##########
# Hierarchy-reusable: anchored paths go through cdc_inst. Port resets go through
# cdc_create_port_reset -- at the SMU top they are skipped, because ::cdc_reset_alias maps
# them onto SMU's reset tree (RST_NI -> PRIMARY_RESET_N_SMC_CLK, DBG_RSTB_I ->
# POWERGOOD_STABLE_N, ...), and assertion-sequence name lists map through cdc_rst.

if { [info procs cdc_create_port_reset] eq "" } {
    source $::env(GIT_ROOT)/flows/synth/constraints/hier_reuse_procs.tcl
}

# Top-level reset ports
cdc_create_port_reset RST_NI "rst_ni" -async -type reset -value low -disable_assertions_db
cdc_create_port_reset WDT_RST_NI "wdt_rst_ni" -async -type reset -value low -disable_assertions_db
cdc_create_port_reset DBG_RSTB_I "dbg_rstb_i" -async -type reset -value low -disable_assertions_db
cdc_create_port_reset JTAG_TRST_N "jtag_trst_ni" -async -type reset -value low -disable_assertions_db

# Efuse-sense-done reset from sep_crypto
create_reset -name SEP_INTERMEDIATE_RESET_N [cdc_inst "u_sep_crypto/sep_intermediate_reset_no"] -both -type reset -value low -disable_assertions_db

# Main functional reset (post efuse-sense, post JTAG override)
create_reset -name SEP_RESET_N [cdc_inst "u_sep_reset_ctrl/sep_reset_no"] -both -type reset -value low -disable_assertions_db

# CPU reset = sep_reset_n & wdt_rst_ni
create_reset -name SEP_CPU_RESET_N [cdc_inst "u_sep_reset_ctrl/sep_cpu_reset_no"] -both -type reset -value low -disable_assertions_db

# VeeR debug-module ndmreset core reset (active high): set after a debugger write of
# dmcontrol[1] once the core is halted and no abstract memory command is on the
# system bus; it resets the core, including its LSU and IFU AXI masters into the
# SEP fabric (core_rst_l in el2_veer).
create_reset -name SEP_DM_NDMRESET [cdc_inst "u_sep_cpu/u_el2_veer_wrapper/veer/dbg/ndmreset_core_rst_ff/genblock.dffs/dout/Q\[0\]"] -async -type reset -value high -disable_assertions_db

# SEP core debug hold (dbg_disable stap_sep flop, clk_i, active high): resets the SEP CPU debug TAP
# through the TCK reset synchronizer u_sep_core_tap_dbg_rst_sync in sep.sv, and the VeeR debug
# module on clk_i through u_sep_cpu/u_dbg_rst_and, the AND with DBG_RSTB_I.
create_reset -name SEP_CORE_TAP_DBG_HOLD [cdc_inst "u_sep_crypto/u_sep_lifecycle_ctrl/dbg_disable_q_n0_scan.stap_sep/Q"] -async -type reset -value high -disable_assertions_db

# SEP's watchdog timer reset = wdt_rst_ni after a 2-flop sync on clk_i (flops reset by rst_ni)
create_reset -name SEP_WDT_RESET_N [cdc_inst "u_sep_reset_ctrl/sep_wdt_reset_no"] -both -type reset -value low -disable_assertions_db

# WDT-clock reset sync of the watchdog timer reset
create_reset -name RST_WDT_AON_CLK_N [cdc_inst "u_sep_wdt_wrap/u_rst_wdt_sync/sync_rst_no"] -both -type reset -value low -disable_assertions_db

# Per-accelerator software resets
# Isolation-sequenced outputs from the reset controller
create_reset -name SEP_SW_RST_KM [cdc_inst "u_sep_reset_ctrl/sep_crypto_gated_rst_no.km"] -async -type reset -value low -disable_assertions_db
create_reset -name SEP_SW_RST_OTBN [cdc_inst "u_sep_reset_ctrl/sep_crypto_gated_rst_no.otbn"] -async -type reset -value low -disable_assertions_db
create_reset -name SEP_SW_RST_AES [cdc_inst "u_sep_reset_ctrl/sep_crypto_gated_rst_no.aes"] -async -type reset -value low -disable_assertions_db
create_reset -name SEP_SW_RST_HMAC [cdc_inst "u_sep_reset_ctrl/sep_crypto_gated_rst_no.hmac"] -async -type reset -value low -disable_assertions_db
create_reset -name SEP_SW_RST_KMAC [cdc_inst "u_sep_reset_ctrl/sep_crypto_gated_rst_no.kmac"] -async -type reset -value low -disable_assertions_db
create_reset -name SEP_SW_RST_TRNG [cdc_inst "u_sep_reset_ctrl/sep_crypto_gated_rst_no.trng"] -async -type reset -value low -disable_assertions_db
create_reset -name SEP_SW_RST_ABR [cdc_inst "u_sep_reset_ctrl/sep_crypto_gated_rst_no.abr"] -async -type reset -value low -disable_assertions_db

# Key Manager reset conditioner outputs
create_reset -name KM_COLD_RESET_N [cdc_inst "u_sep_crypto/u_key_manager_s3c_scan/u_reset_conditioner/rst_cold_aasd_no"] -async -type reset -value low -disable_assertions_db
create_reset -name KM_WARM_RESET_N [cdc_inst "u_sep_crypto/u_key_manager_s3c_scan/u_reset_conditioner/rst_warm_sync_no"] -both -type reset -value low -disable_assertions_db

# Reference-counter reset syncs into SEPCLK and REFCLK domains
create_reset -name SEP_RESET_N_REFCNT_SEP_CLK [cdc_inst "u_sep_system_peripherals/u_sep_system_csr/u_reference_counter_counter/u_prst_wr_clk_domain_sync/gen_rst_sync_stage\[15\].u_sync_dffr/q_o"] -both -type reset -value low -disable_assertions_db
create_reset -name SEP_RESET_N_REFCNT_REF_CLK [cdc_inst "u_sep_system_peripherals/u_sep_system_csr/u_reference_counter_counter/u_prst_rd_clk_domain_sync/gen_rst_sync_stage\[15\].u_sync_dffr/q_o"] -both -type reset -value low -disable_assertions_db
# The load-settled pulse synchronizer's reset sync of the REFCLK tail back into SEPCLK
create_reset -name SEP_RESET_N_REFCNT_SETTLED_SEP_CLK [cdc_inst "u_sep_system_peripherals/u_sep_system_csr/u_reference_counter_counter/u_sync_load_settled/u_dest/u_src_reset_n_sync/gen_sync.u_sync/q_o"] -both -type reset -value low -disable_assertions_db

##############################
# RESET ASSERTION SEQUENCES
##############################

# DBG_RSTB_I is powergood_stable at SMU; primary reset (rst_ni) asserts with it.
# Port-reset names map through cdc_rst so these sequences survive at the SMU top with the
# parent's names; SEP-internal reset names are level-independent.
set_rdc_define_assertion_sequence -from_reset [cdc_rst {DBG_RSTB_I}] -to_reset [cdc_rst {RST_NI}]
set_rdc_define_assertion_sequence -from_reset [cdc_rst {RST_NI}] -to_reset {SEP_INTERMEDIATE_RESET_N}
set_rdc_define_assertion_sequence -from_reset {SEP_INTERMEDIATE_RESET_N} -to_reset {SEP_RESET_N}
set_rdc_define_assertion_sequence -from_reset [cdc_rst {SEP_RESET_N WDT_RST_NI}] -to_reset {SEP_CPU_RESET_N}
set_rdc_define_assertion_sequence -from_reset {SEP_RESET_N} -to_reset {SEP_SW_RST_KM SEP_SW_RST_OTBN SEP_SW_RST_AES SEP_SW_RST_HMAC SEP_SW_RST_KMAC SEP_SW_RST_TRNG SEP_SW_RST_ABR}
# WDT_RST_NI reaches SEP_WDT_RESET_N through a two-flop synchroniser, two cycles late.
set_rdc_define_assertion_sequence -from_reset [cdc_rst {RST_NI}] -to_reset {SEP_WDT_RESET_N}
set_rdc_define_assertion_sequence -from_reset {SEP_WDT_RESET_N} -to_reset {RST_WDT_AON_CLK_N}
# SEP_WDT_RESET_N asserts only from RST_NI or WDT_RST_NI, and each also asserts SEP_CPU_RESET_N.
set_rdc_define_assertion_sequence -from_reset {SEP_WDT_RESET_N} -to_reset {SEP_CPU_RESET_N}
set_rdc_define_assertion_sequence -from_reset {SEP_RESET_N} -to_reset {KM_COLD_RESET_N}
set_rdc_define_assertion_sequence -from_reset {KM_COLD_RESET_N} -to_reset {KM_WARM_RESET_N}
set_rdc_define_assertion_sequence -from_reset {SEP_RESET_N} -to_reset {SEP_RESET_N_REFCNT_SEP_CLK SEP_RESET_N_REFCNT_REF_CLK SEP_RESET_N_REFCNT_SETTLED_SEP_CLK}
set_rdc_define_assertion_sequence -from_reset {SEP_RESET_N_REFCNT_REF_CLK} -to_reset {SEP_RESET_N_REFCNT_SETTLED_SEP_CLK}

# asyncrst_assert_sequence needs this app var (default off); set before first use.
set_app_var rdc_new_asyncrst_commands true

# The reference-counter tails are prim_sync_reset chains of sep_reset_no, and the
# load-settled tail is a chain of the REFCLK tail, so the REFCLK and load-settled tails
# assert only when the SEPCLK tail does.
asyncrst_assert_sequence -from_reset {SEP_RESET_N_REFCNT_REF_CLK SEP_RESET_N_REFCNT_SETTLED_SEP_CLK} -to_reset {SEP_RESET_N_REFCNT_SEP_CLK}

# SEP_INTERMEDIATE_RESET_N is the SEP eFuse controller's reset output, which asserts only
# through its rst_ni; fuse sense and ext_boot_seq_done_i only delay its release, because
# ext_boot_seq_done_i stays high until the next cold reset: SMU drives it from the SMC's
# sticky qualifier, and a standalone SEP integration must hold it (smu-smc.adoc,
# Integration Requirements). SEP_RESET_N adds the JTAG override, which this scenario pins
# off. Both therefore assert only with RST_NI, so a destination on RST_NI is already in
# reset. Under a parent VC matches no crossing to it; SEP_RDC_CORRUPT_SEP_RESET_CONDITIONED
# disposes of them there.
if { [cdc_is_block_top] } {
    asyncrst_assert_sequence -from_reset {SEP_INTERMEDIATE_RESET_N SEP_RESET_N} -to_reset {RST_NI}
}

# SEP_CORE_TAP_DBG_HOLD into the VeeR clock gates is a clock-synchronous reset on SEPCLK.
# The level flop (dbg_disable stap_sep, clk_i) asserts asynchronously only on RST_NI, the SEP
# cold reset of the Life Cycle Controller, which also asserts SEP_CPU_RESET_N (sequences
# above): the logic behind these gates is then in reset, as for RST_NI itself. Every other
# assert is a change of the flop on a rising clk_i edge that reaches the debug-module flops
# only through u_sep_cpu/u_dm_rst_hold_inv and u_dbg_rst_and, so a gate enable latch
# (closed while clk_i is high) sees the change as a path from a clk_i flop, timed in SEPCLK.
# The SEP SDC (hw/sys/sep/synth) has no false path or disabled arc on the level flop or on
# this reset path; timing constraints outside it are not checked here. VC RDC still reports
# these paths, because the debug-module flops also have DBG_RSTB_I and RST_NI as sources:
# SEP_RDC_CLOCK_CORRUPT_DM_RST_HOLD_INTO_{CORE,DM}_GATES (sep.vcrdc.waiver.tcl) take them.
