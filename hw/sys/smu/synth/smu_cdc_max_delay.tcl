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
