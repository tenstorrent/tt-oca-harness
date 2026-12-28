# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
################################################################################
# sep_cdc_max_delay.tcl - SEP CDC max_delay constraints
#
# The per-instance calls live in sep_cdc_max_delay_generated.tcl, enumerated
# offline from the elaborated design. This file holds only what a human decides:
# overrides, exclusions, and notes.
#
# Sourced from constraints.sdc in this directory, after the clock stampings and
# set_async_clock_groups. See "CDC Timing Constraints" in the Integrator Guide.
################################################################################

# SEPCLK, REFCLK and WDTCLK are all create_clock, so their periods read back off
# the clock objects - no ::cdc_clock_period entries needed here. The memory
# clocks SEPCLK_PKA_*, SEPCLK_CPU_TCM, SEPCLK_SRAM, SEPCLK_BOOT_ROM,
# SEPCLK_ABR_MEM and SEPCLK_KM_* are generated, but no CDC element is clocked by them.

source [file join $ocah_sdc_dir sep_cdc_max_delay_generated.tcl]

################################################################################
# REFERENCE COUNTER
################################################################################
# The CDC elements of the reference counter's load-settled pulse, which the
# generated file does not list: the REFCLK to SEPCLK pulse synchronizer and the
# reset synchronizer of its destination side.
set _inst u_sep_system_peripherals/u_sep_system_csr/u_reference_counter_counter
set_cdc_max_delay_prim_sync3_pulse $_inst/u_sync_load_settled SEPCLK
set_cdc_max_delay_prim_sync_reset $_inst/u_sync_load_settled/u_dest/u_src_reset_n_sync SEPCLK
unset -nocomplain _inst

################################################################################
# OVERRIDES
################################################################################
# Every proc takes an optional trailing delay in ps that replaces the computed
# value, for the cases where 0.5 * T_dst or 1.0 * T_dst will not close:
#
#   set_cdc_max_delay_prim_reg_cdc <path> SEPCLK WDTCLK 2000
#
# Re-stating a call here after the source above wins, since the later exception
# is the one the tool keeps for identical object specifications. Empty is the
# expected steady state; each entry needs a reason.

################################################################################
cdc_max_delay_summary
