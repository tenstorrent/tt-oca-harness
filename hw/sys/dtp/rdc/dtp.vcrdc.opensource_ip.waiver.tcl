# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# tclint-disable line-length
#
# DTP VC SpyGlass RDC waivers for third-party IP (PULP common_cells and axi).

# For waiving RDC violations on open-source 3rd party IP

# --- hierarchy-reuse tokens -------------------------------------------------------
# ${PREFIX} re-anchors hierarchical filter fields at the parent instance path. A parent
# run that replays this block predefines PREFIX and apply_prefix before sourcing this
# file; in the block's own run PREFIX is "". ${BLOCKINST} is the containing instance of a
# block-top violation (the design name here, the instance path at the parent).
if { ![info exists PREFIX] } { set PREFIX "" }
if { [info procs apply_prefix] eq "" } {
    proc apply_prefix { filter } {
        set out [string map [list {${PREFIX}} $::PREFIX] $filter]
        if { $::PREFIX eq "" } {
            set bi $::env(DESIGN_NAME)
        } else {
            set bi [string trimright $::PREFIX "/."]
        }
        set out [string map [list {${BLOCKINST}} $bi] $out]
        return $out
    }
}
# ${MODPREFIX} is the module-name prefix of a design whose modules are renamed
# <prefix>_<name> ("" otherwise); apply_modprefix substitutes it in Module filters and
# is independent of apply_prefix, which a parent run may replace.
if { ![info exists ::MODPREFIX] } { set ::MODPREFIX "" }
if { [info procs apply_modprefix] eq "" } {
    proc apply_modprefix { filter } {
        return [string map [list {${MODPREFIX}} $::MODPREFIX] $filter]
    }
}
# ----------------------------------------------------------------------------------

#=======================================================================================================================
# RULE INFO:
#=======================================================================================================================
# RDC_CORRUPT_OBSERVED : Asynchronous reset assertion at one flop observed at a destination flop with no
#                       matching reset (the tool cannot prove a blocking scheme protects the destination).
#=======================================================================================================================

# common_cells cc_cdc_2phase_clearable in the tdr2axi TDR bridge
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cc_cdc_2phase_clearable_data_regs} \
    -comment {common_cells cc_cdc_2phase_clearable (handshake of the tdr2axi TDR bridge): the source and destination data registers (data_src_q, data_dst_q) have no reset by design. They load only with a handshake request, and the internal reset controller clears both sides together, so after a reset the request and acknowledge state is idle and no data register value is consumed until the next load. The CDC setup configures this module as a verified CDC IP block.} \
    -filter [apply_prefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (DestObject =~ "${PREFIX}gen_jtag.u_jtag_intf_unit/u_jtag_ptap/*u_tdr2axi/u_dmi_tdr_bridge/u_cdc_*/i_cc_cdc_2phase_clearable/*") AND ((DestObject =~ "*/data_src_q*") OR (DestObject =~ "*/data_dst_q*"))}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 08-12-2026 20:00:00 }
