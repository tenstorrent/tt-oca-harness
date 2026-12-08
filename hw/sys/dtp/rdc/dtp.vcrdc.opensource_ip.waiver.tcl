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
# All waivers in this file target the PULP common_cells / axi_cdc primitives used by jtag2axi to bridge
# JTAG_TCK <-> DTPCLK:
#
#   axi_cdc_clearable           - top-level AXI clock-domain bridge wrapper
#   cc_cdc_fifo_gray_clearable  - per-channel asynchronous FIFO with gray-coded pointers
#   cc_cdc_reset_ctrlr_half     - one side of the 4-phase clearable-reset coordination handshake
#
# The pair of cc_cdc_reset_ctrlr_half instances implements a 4-phase clearable-reset handshake:
#   1. Asserting domain signals reset-request to the far side via a synchronizer
#   2. Far side drains in-flight data and acknowledges
#   3. Both sides enter reset-idle; no new data enters the FIFO
#   4. Only after full acknowledgment is traffic allowed to resume
#
# The RDC tool cannot model this protocol and flags paths where a reset-domain state change is theoretically
# visible at a register that has no matching reset, even though the 4-phase handshake guarantees those
# registers are quiescent. Same justification pattern as the cc_cdc_fifo_gray_clearable / axi_cdc_clearable
# module-scoped CDC waivers in
# hw/sys/dtp/cdc/dtp.vccdc.opensource_ip.waiver.tcl, and the W146 / PragmaComments
# lint waivers in hw/sys/dtp/lint/dtp.vclint.opensource_ip.waiver.tcl.
#
# Filter naming convention:
#   `cdc_gray_data_q_<field>` waivers use `*data_q*<field>*` and intentionally catch BOTH the source-FIFO
#   register (i_src/i_src/i_src_data/data_q[N].<field>) AND the destination-side spill-register entry
#   (i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.<field>), because the spill-reg wrapper preserves the
#   `data_q` substring in its hierarchical name. Both ends share the same clearable-protocol justification.
#
# Violations inside Tenstorrent-owned jtag2axi RTL that involve these primitives at the boundary are waived
# separately in general_waiver.tcl (jtag2axi command-processor state, series_*_fifo storage, etc.).
#=======================================================================================================================

#-----------------------------------------------------------------------------------------------------------------------
# cc_cdc_fifo_gray_clearable: source-FIFO and destination spill-register payload fields
#-----------------------------------------------------------------------------------------------------------------------

# AXI AxADDR (address) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_addr} \
    -comment {cc_cdc_fifo_gray_clearable AW/AR channels: AXI AxADDR field in i_src/i_src/i_src_data/data_q[N].addr (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.addr (destination spill register). Managed by the 4-phase clearable-reset protocol; when reset asserts the FIFO is drained and both domains are idle before any address value can be consumed by active logic. Each end has an independent reset on its native domain (TCK side: trst_n_combined/tlr_reset; DTPCLK side: rst_n_i).} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*addr*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI AxCACHE (cache attributes) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_cache} \
    -comment {cc_cdc_fifo_gray_clearable AW/AR channels: AXI AxCACHE attribute in i_src/i_src/i_src_data/data_q[N].cache (source FIFO, TCK) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.cache (destination spill register, DTPCLK). Managed by the 4-phase clearable-reset protocol; both source and destination ends are quiescent when any reset asserts, so no active AXI transaction can observe a stale AxCACHE value.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*cache*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI WDATA / RDATA payload field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_data} \
    -comment {cc_cdc_fifo_gray_clearable W/R channels: AXI WDATA/RDATA payload in i_src/i_src/i_src_data/data_q[N].data (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.data (destination spill register). Managed by the 4-phase clearable-reset protocol; on reset the FIFO is drained and the spill register content is irrelevant until a new transfer arrives.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*data*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI ID field (all channels)
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_id} \
    -comment {cc_cdc_fifo_gray_clearable all channels: AXI AxID/RID/BID field in i_src/i_src/i_src_data/data_q[N].id (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.id (destination spill register). Managed by the 4-phase clearable-reset protocol; on reset both ends are idle, so no outstanding transaction can misuse a stale ID.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*id*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI WLAST / RLAST (last beat marker) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_last} \
    -comment {cc_cdc_fifo_gray_clearable W/R channels: AXI WLAST/RLAST beat marker in i_src/i_src/i_src_data/data_q[N].last (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.last (destination spill register). Managed by the 4-phase clearable-reset protocol; on reset both ends are idle, so no active transaction can latch a stale last-beat indication.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*last*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI RRESP / BRESP (response code) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_resp} \
    -comment {cc_cdc_fifo_gray_clearable R/B channels: AXI RRESP/BRESP code in i_src/i_src/i_src_data/data_q[N].resp (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.resp (destination spill register). Managed by the 4-phase clearable-reset protocol; on reset both ends are idle so the response code cannot be forwarded to active logic.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*resp*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI AxSIZE (transfer size) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_size} \
    -comment {cc_cdc_fifo_gray_clearable AW/AR channels: AXI AxSIZE attribute in i_src/i_src/i_src_data/data_q[N].size (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.size (destination spill register). Managed by the 4-phase clearable-reset protocol; on reset both ends are idle so no transaction can use a stale size value.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*size*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI WSTRB (write strobe / byte enables) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_strb} \
    -comment {cc_cdc_fifo_gray_clearable W channel: AXI WSTRB write-strobe byte enables in i_src/i_src/i_src_data/data_q[N].strb (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.strb (destination spill register). Managed by the 4-phase clearable-reset protocol; on reset both ends are idle so no pending write can be applied with a stale strobe.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*strb*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI USER (sideband) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_user} \
    -comment {cc_cdc_fifo_gray_clearable all channels: AXI USER sideband bits in i_src/i_src/i_src_data/data_q[N].user (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.user (destination spill register). Managed by the 4-phase clearable-reset protocol; both ends are idle on reset before this field can be consumed.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*user*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# AXI AxBURST (burst type) field
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_data_q_burst} \
    -comment {cc_cdc_fifo_gray_clearable AW/AR channels: AXI AxBURST type in i_src/i_src/i_src_data/data_q[N].burst (source FIFO) and i_dst/i_dst/i_dst_data/i_spill_register/gen_spill_reg.[ab]_data_q.burst (destination spill register). Managed by the 4-phase clearable-reset protocol; both ends are idle on reset before this field can be consumed.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*data_q*burst*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# Safety net: any data_q payload field not enumerated above
#   Today this matches zero violations; kept as a documented tripwire so that any
#   future PULP AXI struct field addition (len, lock, prot, qos, atop, region, ...)
#   is absorbed under the same clearable-protocol justification rather than
#   surfacing as a surprise unwaived violation.

#-----------------------------------------------------------------------------------------------------------------------
# cc_cdc_fifo_gray_clearable: gray-coded FIFO pointer synchronizer
#-----------------------------------------------------------------------------------------------------------------------

# prim_sync3r gray-pointer synchronizer (3-flop CDC chain)
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_gray_fifo_sync3r_grayptr} \
    -comment {cc_cdc_fifo_gray_clearable: reset-induced write/read-pointer change passes through the prim_sync3r gray-pointer synchronizer (i_dst/gen_sync[N].i_sync) into the destination domain. This is the intended CDC mechanism for the gray-coded pointer; 3-flop synchronization resolves metastability. The 4-phase clearable protocol ensures the FIFO is drained before any reset-induced pointer change can affect active logic.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*sync3r*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

#-----------------------------------------------------------------------------------------------------------------------
# cc_cdc_reset_ctrlr_half: internal 4-phase handshake fabric (one half on each side of the FIFO)
#-----------------------------------------------------------------------------------------------------------------------

# far-side half data_src_q -> receiver_phase_q (handshake phase tracker)
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_reset_ctrlr_receiver_phase_q} \
    -comment {cc_cdc_reset_ctrlr_half: the far-side half's state-transition data_src_q (reset by its own domain: trst_n_combined/tlr_reset on TCK, rst_n_i on DTPCLK) reaches this half's receiver_phase_q. receiver_phase_q tracks the 4-phase handshake phase of the receiving half; cross-domain reset visibility is its intended input, and it is reset by its own domain's reset independently.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*i_cdc_reset_ctrlr_half/*receiver_phase_q*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }

# far-side half ack_dst_q -> sync2r (ack return synchronizer first stage)
waive_violation -add {ocah_dtp_RDC_CORRUPT_OBSERVED_cdc_reset_ctrlr_ack_sync} \
    -comment {cc_cdc_reset_ctrlr_half internal: the far-side half's ack_dst_q (dst-side acknowledgment) drives this half's sync2r synchronizer first stage returning the ack to the source domain. This is the internal 4-phase handshake fabric of cc_cdc_reset_ctrlr_half; the path is correct-by-construction within the clearable-reset protocol. No external data is corrupted; this is the ack return path of the protocol itself.} \
    -filter [apply_modprefix {(Tag == "RDC_CORRUPT_OBSERVED") AND (Module == "${MODPREFIX}cc_cdc_fifo_gray_clearable") AND (DestObject =~ "*i_cdc_reset_ctrlr_half/*sync2r*")}] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 17-05-2026 21:00:00 }
