# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# tclint-disable line-length
#
# Case analysis for the DTP block
#
# Hierarchy-reusable: port references go through cdc_port_or_pin (get_ports at the DTP
# top, u_dtp/<port> instance pins at the SMU top), guarded so a non-matching pin warns
# instead of silently no-oping.

if { [info procs cdc_is_block_top] eq "" } {
    source $::env(GIT_ROOT)/flows/synth/constraints/hier_reuse_procs.tcl
}

proc _dtp_case { value pattern } {
    if { ![cdc_ports_pinned] } { return }
    set obj [cdc_port_or_pin $pattern]
    if { [sizeof_collection $obj] > 0 } {
        set_case_analysis $value $obj
    } else {
        puts "WARNING: dtp_case_analysis: no object matches '$pattern' (prefix '$::cdc_hier_prefix') - skipped"
    }
}

# The functional scenario analyses the bridge resets from rst_n_i. test_en_i selects
# scan_rst_ni in the reset synchronizers of the JTAG2AXI bridges.
_dtp_case 0 {test_en_i}
_dtp_case 0 {scan_rst_ni}

rename _dtp_case {}
