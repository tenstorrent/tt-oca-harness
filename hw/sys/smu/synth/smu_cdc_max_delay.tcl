# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
################################################################################
# smu_cdc_max_delay.tcl - SMU CDC max_delay constraints
#
# The per-instance calls live in smu_cdc_max_delay_generated.tcl, enumerated
# offline from the elaborated design. This file holds only what a human decides:
# overrides, exclusions, and notes.
#
# Sourced from constraints.sdc in this directory, after the clock stampings and
# set_async_clock_groups. See "CDC Timing Constraints" in the Integrator Guide.
################################################################################

source [file join $ocah_sdc_dir smu_cdc_max_delay_generated.tcl]

################################################################################
# JTAG2AXI BRIDGES
################################################################################
# The CDC elements of the tdr2axi bridges, which the generated file does not list:
# the DMI request handshake (JTAG_TCK to SMUCLK), the DMI response handshake
# (SMUCLK to JTAG_TCK) and the reset synchronizer of each clock domain.
set _prefix [expr { $smu_jtag_enable ? "gen_jtag.u_jtag_intf_unit/u_jtag_ptap/" : "gen_no_jtag." }]
foreach _bridge {
    gen_smc_otp_jtag2axi.u_smc_otp_jtag2axi/gen_axi_lite.u_tdr2axi
    gen_sep_otp_jtag2axi.u_sep_otp_jtag2axi/gen_axi_lite.u_tdr2axi
    gen_smc_jtag2axi.u_smc_jtag2axi/gen_axi.u_tdr2axi
} {
    set _inst u_sep_dtp_wrap/u_dtp/$_prefix$_bridge
    set_cdc_max_delay_cdc_2phase_clearable $_inst/u_dmi_tdr_bridge/u_cdc_req JTAG_TCK SMUCLK
    set_cdc_max_delay_cdc_2phase_clearable $_inst/u_dmi_tdr_bridge/u_cdc_resp SMUCLK JTAG_TCK
    set_cdc_max_delay_prim_sync_reset $_inst/u_rst_clk_sync/u_sync_reset SMUCLK
    set_cdc_max_delay_prim_sync_reset $_inst/u_rst_tck_sync/u_sync_reset JTAG_TCK
}
unset -nocomplain _prefix _bridge _inst

################################################################################
# REFERENCE COUNTER
################################################################################
# The CDC elements of the reference counter's load-settled pulse, which the
# generated file does not list: the REFCLK to SMUCLK pulse synchronizer and the
# reset synchronizer of its destination side.
set _sep_csr u_sep_dtp_wrap/gen_sep.u_sep/u_sep_system_peripherals/u_sep_system_csr
foreach _inst [list \
    $_sep_csr/u_reference_counter_counter \
    u_smc/u_smc_cpu_wrapper/u_smc_cpu_ctrl_wrap/u_refclk_counter] {
    set_cdc_max_delay_prim_sync3_pulse $_inst/u_sync_load_settled SMUCLK
    set_cdc_max_delay_prim_sync_reset $_inst/u_sync_load_settled/u_dest/u_src_reset_n_sync SMUCLK
}
unset -nocomplain _inst _sep_csr

################################################################################
# OVERRIDES
################################################################################
# Every proc takes an optional trailing delay in ps that replaces the computed
# value, for the cases where 0.5 * T_dst or 1.0 * T_dst will not close:
#
#   set_cdc_max_delay_axi_cdc <path> PERIPHERALCLK SMUCLK 2000
#
# Re-stating a call here after the source above wins, since the later exception
# is the one the tool keeps for identical object specifications. Empty is the
# expected steady state; each entry needs a reason.

################################################################################
cdc_max_delay_summary
