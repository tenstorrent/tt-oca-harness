# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# tclint-disable line-length
#
# SMU VC SpyGlass RDC waivers for the flat SMU run (SMC, DTP and SEP elaborated).
# Child-block waivers are replayed from hw/sys/{smc,dtp,sep}/rdc under their
# instance prefix and are not repeated here.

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

# =====================================================================================================================
# SMU RDC waivers (flat run)
# =====================================================================================================================

waive_violation -add {SMU_SETUP_RESET_ASSERT_MISSING_sep_wdt_loop} \
    -comment {PRIMARY and the SEP watchdog timer resets (SEP_WDT_RESET_N and its WDT-clock sync RST_WDT_AON_CLK_N) reset the SEP watchdog request flop, whose output smu.sv inverts into rst_ext_wdt_ni. Asserting them clears that request, so they reach the reset pin of the SMC watchdog stretcher and synchronizer (wdt_reset_n) with the deasserted value by design: a watchdog request is cleared by the reset it causes, and the stretcher is reset only by the requests.} \
    -filter [apply_modprefix [apply_prefix {((ReasonInfoList:ReasonInfo:ReasonCode == "WRONG_ASSERT_VALUE") OR (ReasonInfoList:ReasonInfo:ReasonCode == "BLOCKED_ASSERT_VALUE")) AND ((SeqObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_reset_sync/u_rst_wdt_smc_sync/*") OR (SeqObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_reset_ctrl/u_wdt_reset_stretcher_n0_scan/*")) AND ((ResetInfoList:ResetInfo:ResetName == "PRIMARY_RESET_N") OR (ResetInfoList:ResetInfo:ResetName == "PRIMARY_RESET_N_SMC_CLK") OR (ResetInfoList:ResetInfo:ResetName == "SEP_WDT_RESET_N") OR (ResetInfoList:ResetInfo:ResetName == "RST_WDT_AON_CLK_N"))}]] \
    -app { rdc } -tag { SETUP_RESET_ASSERT_MISSING } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_SETUP_RESET_ASSERT_MISSING_veer_ndmreset_leg} \
    -comment {The VeeR core reset is core_rst_l = rst_l & (dbg_core_rst_l | scan_mode), where dbg_core_rst_l is the inverted dmcontrol.ndmreset flop. POWERGOOD_STABLE_N resets that flop through dbg_rst_l, which drives the deasserted value down the ndmreset leg; it also asserts PRIMARY, which SMU drives into the SEP rst_ni and so into rst_l, so core_rst_l asserts. Only the ndmreset leg carries the wrong value.} \
    -filter [apply_modprefix [apply_prefix {(ReasonInfoList:ReasonInfo:ReasonCode == "WRONG_ASSERT_VALUE") AND (SeqObject =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_el2_veer_wrapper/veer/*") AND (ResetInfoList:ResetInfo:ResetName == "POWERGOOD_STABLE_N")}]] \
    -exact_match {ResetInfoList:ResetInfo:ResetName} -app { rdc } -tag { SETUP_RESET_ASSERT_MISSING } -user { nboettcher } -timestamp { 30-11-2026 15:20:00 }

# =====================================================================================
# RDC_CORRUPT WAIVERS
# These can only see the flop directly affected by an async-reset metastability event
# Downstream fanout may be affected and MUST BE AUDITED / RESOLVED
# =====================================================================================

waive_violation -add {SMU_RDC_CORRUPT_jtag_dtp_stap_to_smc_dtm} \
    -comment {DTP SMC-STAP flops (trst_n_combined / tlr_reset / stap_smc_dbg_rst) into the SMC cluster DTM TAP (IDCODE CaptureChain, TAP state machine) on JTAG_TCK: TRST is chain-wide and also async-resets the DTM (JTAG_RESET = ~host trst_n), the other sources are TCK-flopped resets; 1149.1 chain bits are reloaded at Capture-DR.} \
    -filter [apply_modprefix [apply_prefix {((RdcSourceResets:ResetName == "trst_n_combined") OR (RdcSourceResets:ResetName == "tlr_reset") OR (RdcSourceResets:ResetName == "stap_smc_dbg_rst")) AND (SrcObject =~ "${PREFIX}u_dtp/u_jtag_intf_unit/gen_stap_smc_dbg.u_stap_smc_dbg/*") AND (DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/dtm/*") AND (DestClockInfoList:DestClockInfo:ClockName == "JTAG_TCK")}]] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_RDC_CORRUPT_dtp_dbg_disable_sync_to_smc_dtm} \
    -comment {The DTP dbg_disable synchronizers are reset to disabled by pwr_on_rst_ni (POWERGOOD_STABLE_N), which the PTAP also ANDs into TRST; the STAPs pass TRST to their hosts and smu.sv inverts the SMC STAP host TRST into JTAG_RESET, so the SMC DTM TAP state machine is asynchronously reset at the same instant and held in Test-Logic-Reset. The other destinations are reset-less 1149.1 IR and DR chain bits, which shift only outside Test-Logic-Reset and are reloaded at Capture before any shift-out.} \
    -filter [apply_modprefix [apply_prefix {(RdcSourceResets:ResetName == "POWERGOOD_STABLE_N") AND (SrcObject =~ "${PREFIX}u_dtp/u_jtag_intf_unit/gen_dbg_disable_sync_n0_scan[*].u_dbg_disable_sync_n0_scan/*") AND (DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/dtm/*") AND ((RdcDestResets:DestResetInfo:ResetName == "'no-reset'") OR (RdcDestResets:DestResetInfo:ResetName == "JTAG_RESET")) AND (DestClockInfoList:DestClockInfo:ClockName == "JTAG_TCK")}]] \
    -exact_match {RdcSourceResets:ResetName} \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { nboettcher } -timestamp { 30-11-2026 15:20:00 }

waive_violation -add {SMU_RDC_CORRUPT_jtag_smc_dtm_to_dtp_stap} \
    -comment {SMC cluster DTM tdoReg (JTAG_RESET = the STAP host trst_n inverted in smu.sv) into the DTP SMC-STAP SIB scan_data (reset-less, JTAG_TCK): the same chain-wide TRST resets the STAP and its SIB at the same instant, and scan_data is reloaded at Capture-DR before any shift-out (same pattern as ocah_dtp_RDC_CORRUPT_OBSERVED_jtag_stap_scan_data).} \
    -filter [apply_modprefix [apply_prefix {(RdcSourceResets:ResetName == "JTAG_RESET") AND (SrcObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/dtm/*") AND (DestObject =~ "${PREFIX}u_dtp/u_jtag_intf_unit/gen_stap_smc_dbg.u_stap_smc_dbg/*") AND ((RdcDestResets:DestResetInfo:ResetName == "'no-reset'") OR (RdcDestResets:DestResetInfo:ResetName == "trst_n_combined") OR (RdcDestResets:DestResetInfo:ResetName == "stap_smc_dbg_rst")) AND (DestClockInfoList:DestClockInfo:ClockName == "JTAG_TCK")}]] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_RDC_CORRUPT_sep_reset_into_primary_reset_logic} \
    -comment {SEP sources reset by SEP_RESET_N or SEP_INTERMEDIATE_RESET_N, which assert only with the SEP rst_ni in this scenario, which pins the IC_RESET overrides off, and SMU drives that rst_ni from PRIMARY_RESET_N_SMC_CLK. Destinations asynchronously reset by PRIMARY (the SMU AXI crossbar, the ID-width converter, the SMC input fabric and its SEP hang detector) are reset at the same instant; the SMC debug-bus lane flops are synchronously reset by PRIMARY_RESET_N_SMC_CLK; the SMC PLIC gateways and pending bits are synchronously reset by the cluster uncore reset, which PRIMARY asserts asynchronously through the warm reset and the cluster_uncore_reset_n_n0_scan_o flop, so they are forced from the next edge.} \
    -filter [apply_modprefix [apply_prefix {((RdcSourceResets:ResetName == "SEP_RESET_N") OR (RdcSourceResets:ResetName == "SEP_INTERMEDIATE_RESET_N") OR (RdcSourceResets:ResetName == "COLD_RESET_N") OR (RdcSourceResets:ResetName == "COLD_RESET_N_SMC_CLK") OR (RdcSourceResets:ResetName == "PRIMARY_RESET_N") OR (RdcSourceResets:ResetName == "PRIMARY_RESET_N_SMC_CLK")) AND (SrcObject =~ "${PREFIX}gen_sep.u_sep/*") AND ((RdcDestResets:DestResetInfo:ResetName == "PRIMARY_RESET_N") OR (RdcDestResets:DestResetInfo:ResetName == "PRIMARY_RESET_N_SMC_CLK") OR (DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/plic_domain/plic/*") OR (DestObject =~ "${PREFIX}u_smc/u_smc_base/u_internal_regs/u_smc_dfd_wrap/gen_dbm_l*/*"))}]] \
    -exact_match {RdcSourceResets:ResetName} \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { nboettcher } -timestamp { 30-11-2026 15:20:00 }

# The lifecycle controller debug levels into the DTP IC_RESET override gate flops.
waive_violation -add {SMU_RDC_CORRUPT_lifecycle_level_to_dtp_ic_reset_gate} \
    -comment {Debug level flop of the lifecycle controller (dbg_disable_q_n0_scan.stap_smc or .stap_sep, reset to 1 = closed by the primary reset) into the DTP IC_RESET override gate flop of the same level (u_gate_n0_scan, reset by its own set net ic_reset_smc_gate_set_n or ic_reset_sep_gate_set_n). When the primary reset asserts, the level goes to 1 asynchronously. The same change reaches the D input of the gate flop and, through prim_inv and prim_and2, its asynchronous set. The set forces the flop to 1 (closed) whatever D captures, and holds it while the level is 1, so a capture at the reset edge can only end in the closed state, which is the state that the reset asks for. No gated IC_RESET override acts while the primary reset is asserted or at the first clock edge after it releases.} \
    -filter [apply_modprefix [apply_prefix {(ReasonInfoList:ReasonInfo:ReasonCode == "NO_BLOCKING_METHOD") AND (((SrcObject == "${PREFIX}gen_sep.u_sep/u_sep_crypto/u_sep_lifecycle_ctrl/dbg_disable_q_n0_scan.stap_smc") AND (DestObject == "${PREFIX}u_dtp/u_jtag_intf_unit/gen_ic_reset_smc_gate.u_gate_n0_scan/q_o/Q[0]")) OR ((SrcObject == "${PREFIX}gen_sep.u_sep/u_sep_crypto/u_sep_lifecycle_ctrl/dbg_disable_q_n0_scan.stap_sep") AND (DestObject == "${PREFIX}u_dtp/u_jtag_intf_unit/gen_ic_reset_sep_gate.u_gate_n0_scan/q_o/Q[0]"))) AND (ContainerInstance == "${BLOCKINST}")}]] \
    -app { rdc } -tag { RDC_CORRUPT_OBSERVED } -user { bmelton } -timestamp { 08-12-2026 22:00:00 }

# =============================================================================
# Warning-class dispositions
# =============================================================================

waive_violation -add {SMU_SETUP_CLOCK_UNUSED_BOUNDARY_CLKS} \
    -comment {Output-port memory-interface clocks (SMUCLK_ROM / SMUCLK_RAM* / SMUCLK_{I,D}CACHE_* / PERIPHERALCLK_I3C_* and the SEP memory clocks SEPCLK_* for the PKA, CPU TCM, SRAM, boot ROM, ABR and KM ROM/SRAM) and the SPICLK base of the GPIO SPI clocks clock no internal sequentials by construction. SEP_WDT_CLK clocks only the SEP watchdog, which the no-SEP configuration does not elaborate.} \
    -filter [apply_modprefix [apply_prefix {(Clock:ClkName =~ "SMUCLK_*") OR (Clock:ClkName =~ "SEPCLK_*") OR (Clock:ClkName =~ "PERIPHERALCLK_I3C_*") OR (Clock:ClkName == "SPICLK") OR (Clock:ClkName == "SEP_WDT_CLK")}]] \
    -app { rdc } -tag { SETUP_CLOCK_UNUSED } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

# SMU's JTAG output-port clocks are combinational TCK copies for the hosts outside SMU.
waive_violation -add {SMU_SETUP_CLOCK_UNUSED_JTAG_OUTPUT_TCK} \
    -comment {The JTAG output-port clocks (JTAG_BSR_TCK, JTAG_STAP_IO_TCK, JTAG_STAP_EXTRA_TCK, JTAG_STAP_SCAN_TCK, JTAG_DFD_TCK, JTAG_DFT_SECURE_TCK, JTAG_DFT_TCK) are combinational TCK copies on SMU output ports for hosts outside SMU, so they clock no SMU sequential.} \
    -filter [apply_prefix {(Clock:ClkName == "JTAG_BSR_TCK") OR (Clock:ClkName == "JTAG_STAP_IO_TCK") OR (Clock:ClkName == "JTAG_STAP_EXTRA_TCK") OR (Clock:ClkName == "JTAG_STAP_SCAN_TCK") OR (Clock:ClkName == "JTAG_DFD_TCK") OR (Clock:ClkName == "JTAG_DFT_SECURE_TCK") OR (Clock:ClkName == "JTAG_DFT_TCK")}] \
    -app { rdc } -tag { SETUP_CLOCK_UNUSED } -user { nboettcher } -timestamp { 23-11-2026 21:00:00 }

# Reset-tree edges that cross a block boundary, so neither block's RESET_OVERLAP class waiver owns them.
waive_violation -add {SMU_SETUP_RESET_OVERLAP_CROSS_BLOCK_TREE} \
    -comment {DTP trst_n_combined is passed through the PTAP TAP controller and the SMC STAP to smc_cpu_jtag_reset_i, where smu.sv inverts it into the active-high JTAG_RESET. One declared reset reaching the root of another is the reset tree by construction.} \
    -filter [apply_modprefix [apply_prefix {(SrcRstInfo:ResetName == "trst_n_combined") AND (DesRstInfo:ResetName == "JTAG_RESET")}]] \
    -app { rdc } -tag { SETUP_RESET_OVERLAP } -user { nbetik } -timestamp { 17-09-2026 00:00:00 }
