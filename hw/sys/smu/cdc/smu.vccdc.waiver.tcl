# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
# tclint-disable line-length
#
# SMU VC SpyGlass CDC waivers for the flat SMU run (SMC, DTP and SEP elaborated).
# Child-block waivers are replayed from hw/sys/{smc,dtp,sep}/cdc under their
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
# SMU CDC waivers (flat run)
# =====================================================================================================================

waive_violation -add {SMU_CDC_GLITCH_UNSYNC_smc_gpio_core2pad} \
    -comment {core2pad_o primary-output reconvergence in which every source (-exact_match) is a pad-function select: GPIO DATA_CTRL.interface_enable / lsio_disable, DATA_CTRL_ENABLE.use_reg_core2pad, the synchronized UART enable, or the chiplet_is_primary_i strap. The selects change only while software moves a pad to another function, when that pad output is changing owner anyway, and the strap is held for as long as the SMC is out of cold reset; no on-chip logic receives these outputs.} \
    -filter [apply_modprefix [apply_prefix {(GlitchDestInfo:DestObject =~ "${PREFIX}core2pad_o*") AND (GlitchDestInfo:DestObjectType == "primary output") AND (ReasonInfoList:ReasonInfo:ReasonCode == "GLITCH_SOURCE_RECONVERGES") AND ((GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.interface_enable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.lsio_disable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL_ENABLE.use_reg_core2pad.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_peripherals_cdc/gen_sync3.u_uart_enable_sync/*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}chiplet_is_primary_i")) AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {GlitchSrcInfoList:GlitchSrcInfo:SrcObject} -app { cdc } -tag { CDC_GLITCH_UNSYNC } -user { nbetik } -timestamp { 27-08-2026 17:22:38 }

# The FLR reset is not in the source list, so a pad-enable group that includes it stays reported.
waive_violation -add {SMU_CDC_GLITCH_UNSYNC_pad_enables} \
    -comment {core2pad_en_o / pad2core_en_o reconvergence in which every source (-exact_match) is either a pad-owner select (GPIO DATA_CTRL.interface_enable / lsio_select / lsio_disable, DATA_CTRL_ENABLE.use_reg_rx / use_reg_tx, the synchronized UART and I2C enables, I2C_CONTROLLER_MODE_EN, the I2C OVRD fields, PWM CTRL.PAD_EN, AVS_GPIO_ENABLE, TIMER_GPIO_ENABLE) or the output enable of the function that owns the pad (GPIO DATA_CTRL.enable_rx_tx, the I2C SCL and SDA output FSMs, the SEP SPI host output enables and chip selects). With the selects fixed, each pad enable follows one owner flop and cannot glitch. Software changes a pad's selects only while that pad has no activity (programmer guide, pad ownership), so the owner's enable is idle whenever a select moves and the two never change in the same window. No on-chip logic receives these outputs.} \
    -filter [apply_modprefix [apply_prefix {((GlitchDestInfo:DestObject =~ "${PREFIX}core2pad_en_o*") OR (GlitchDestInfo:DestObject =~ "${PREFIX}pad2core_en_o*")) AND (GlitchDestInfo:DestObjectType == "primary output") AND ((GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.interface_enable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.lsio_select.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.lsio_disable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.enable_rx_tx.value*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL_ENABLE.use_reg_rx.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL_ENABLE.use_reg_tx.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_peripherals_cdc/gen_sync3.u_uart_enable_sync/*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_peripherals_cdc/gen_sync3.u_i2c_enable_sync/*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_i2c_wrap/u_i2c_ctrl_reg/field_storage.I2C_CTRL[*].I2C_CONTROLLER_MODE_EN.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_i2c_wrap/gen_i2cs[*].u_i2c/u_i2c_reg/field_storage.OVRD.*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_i2c_wrap/gen_i2cs[*].u_i2c/u_i2c_core/scl_out_fsm/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_i2c_wrap/gen_i2cs[*].u_i2c/u_i2c_core/sda_out_fsm/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_pwm_wrap/u_pwm_ctrl_reg/field_storage.CTRL.PAD_EN.value*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}u_smc/u_smc_peripherals/u_avsbus_controller/u_avsbus_controller_reg_inst/field_storage.AVS_CONFIG.AVS_GPIO_ENABLE.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}u_smc/u_smc_peripherals/u_system_timer_octs/u_reg/field_storage.TIMER_GPIO_ENABLE.GPIO_ENABLE.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/u_spi_host/u_reg/u_control_output_en/q/Q*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/u_spi_host/u_spi_core/fsm/cmd_speed_q/Q*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/u_spi_host/u_spi_core/fsm/cmd_wr_en_last_bit/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/u_spi_host/u_spi_core/fsm/cmd_wr_en_q/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/u_spi_host/u_spi_core/fsm/csb_q/Q*")) AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {GlitchSrcInfoList:GlitchSrcInfo:SrcObject} -app { cdc } -tag { CDC_GLITCH_UNSYNC } -user { nboettcher } -timestamp { 17-12-2026 17:00:00 }

waive_violation -add {SMU_CDC_GLITCH_UNSYNC_pad_enables_cool_reset} \
    -comment {The pad-enable group of SMU_CDC_GLITCH_UNSYNC_pad_enables that also has the isolation-sequence cool reset (flr_reset_n, rst_cool_no) among its sources. That reset asserts the primary reset, which resets the pad-owner selects and every owning function, so any transient it causes on a pad enable comes at reset entry, after the isolation sequence has quiesced the subsystems, and ends activity the reset ends anyway. No on-chip logic receives these outputs.} \
    -filter [apply_modprefix [apply_prefix {(GlitchDestInfo:DestObject =~ "${PREFIX}core2pad_en_o*") AND (GlitchDestInfo:DestObjectType == "primary output") AND (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_cool_reset_wrap/flr_reset_n_n0_scan/Q") AND ((GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.interface_enable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.lsio_select.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.lsio_disable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.enable_rx_tx.value*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL_ENABLE.use_reg_tx.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}u_smc/u_smc_peripherals/u_avsbus_controller/u_avsbus_controller_reg_inst/field_storage.AVS_CONFIG.AVS_GPIO_ENABLE.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_cool_reset_wrap/flr_reset_n_n0_scan/Q")) AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {GlitchSrcInfoList:GlitchSrcInfo:SrcObject} -app { cdc } -tag { CDC_GLITCH_UNSYNC } -user { nboettcher } -timestamp { 17-12-2026 19:00:00 }

waive_violation -add {SMU_CDC_GLITCH_UNSYNC_spi_pad_data} \
    -comment {SEP SPI host cmd_speed_q (SMUCLK) combines with the SMC pad-owner selects into the pad data outputs. The selects change only while the pad carries no traffic (pad-owner rule, smc-programming.adoc), and cmd_speed_q loads only when a new SPI command starts, so the two never change together while the pad is driven. No on-chip logic receives these outputs.} \
    -filter [apply_modprefix [apply_prefix {(GlitchDestInfo:DestObject =~ "${PREFIX}core2pad_o*") AND (GlitchDestInfo:DestObjectType == "primary output") AND (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/u_spi_host/u_spi_core/fsm/cmd_speed_q/Q*") AND ((GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.interface_enable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL.lsio_disable.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_padring/gen_gpio_intf[*].u_gpio_interface/u_gpio_intf_reg/field_storage.DATA_CTRL_ENABLE.use_reg_core2pad.value/Q") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/u_spi_host/u_spi_core/fsm/cmd_speed_q/Q*")) AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {GlitchSrcInfoList:GlitchSrcInfo:SrcObject} -app { cdc } -tag { CDC_GLITCH_UNSYNC } -user { nboettcher } -timestamp { 18-12-2026 10:00:00 }

# DTP STAP trst_n outputs. jtag_stap_*_host_tap_ctrl_o.trst_n is driven from
# the SMC power-on reset out to external-STAP TAP reset outputs. Primary output +
# power-on reset; same IEEE 1149.1 family as the DTP block pwr_on_rst->STAP trst signoff.
waive_violation -add {SMU_CDC_UNSYNC_NOSCHEME_stap_trst_out} \
    -comment {DTP STAP trst_n primary output (jtag_stap_*_host_tap_ctrl_o.trst_n) from the power-on reset; output + IEEE 1149.1 reset, mirrors DTP block pwr_on_rst->STAP trst signoff.} \
    -filter [apply_modprefix [apply_prefix {(DestObject =~ "${PREFIX}jtag_stap_*trst_n") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -app { cdc } -tag { CDC_UNSYNC_NOSCHEME } -user { nbetik } -timestamp { 27-08-2026 17:22:38 }

# The lifecycle gate of the external IC_RESET slice in the DTP. The SMC and SEP slices go to
# consumers inside the SMU, whose .ovrd pins the functional scenario sets to 0, so only the
# SMU port is reported.
waive_violation -add {SMU_CDC_UNSYNC_NOSCHEME_ic_reset_ext_gate} \
    -comment {jtag_ic_reset_ext_o.ovrd is the IC_RESET TDR .ovrd bit (TCK) AND NOT the stap_smc level, which each smu_pkg preset selects in CFG.JTAG_IC_RESET_EXT_GATE. The level is an off-scan flop of sep_lifecycle_ctrl on SMUCLK that the primary reset sets to 1 (closed) with no clock. A level change moves the output only to 0 (close) or back to the TDR value (open). A level change at the time of a TDR update, or a primary reset while .val moves, can change the select while .val moves, so a runt pulse is possible on that adopter reset, only while its override is in effect. The gate adds no flop, so the override still acts with TCK only while a debug clock stop holds the PLL clocks. The consumer must use the output as a quasi-static asynchronous select in front of a reset synchronizer, or synchronize it. The output constraint of the port stays on TCK. A CFG that selects another level gets no waiver here and needs its own review.} \
    -filter [apply_modprefix [apply_prefix {(SrcObject == "${PREFIX}gen_sep.u_sep/u_sep_crypto/u_sep_lifecycle_ctrl/dbg_disable_q_n0_scan.stap_smc") AND (DestObject =~ "${PREFIX}jtag_ic_reset_ext_o.ovrd*") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -app { cdc } -tag { CDC_UNSYNC_NOSCHEME } -user { bmelton } -timestamp { 15-12-2026 22:00:00 }

# The SMC powergood/primary reset (REFCLK, powergood_stretcher) async-deasserts
# into DTP JTAG-TAP flops (JTAG_TCK domain) inside u_jtag_intf_unit. This is the
# same pattern as ocah_dtp_CDC_UNSYNC_ASYNCRESET_pwr_on_rst_to_jtag_flops.
waive_violation -add {SMU_CDC_UNSYNC_ASYNCRESET_smc_porst_to_dtp_jtag} \
    -comment {SMC power-on reset async deassertion into DTP JTAG-TCK flops (u_jtag_intf_unit). The TAP leaves Test-Logic-Reset only when TMS sequences it out (IEEE 1149.1 requires a TMS pull-up), and the other TCK-domain registers update only in TAP data-register states or on DMI requests issued from them, so on the edges around reset removal every destination's next state equals its reset value and the race cannot change state. tdo_retimed is the exception, and TDO is not driven in Test-Logic-Reset.} \
    -filter [apply_modprefix [apply_prefix {(DestObject =~ "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/*") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -app { cdc } -tag { CDC_UNSYNC_ASYNCRESET } -user { nbetik } -timestamp { 27-08-2026 17:22:38 }

# The DTP dbg_disable synchronizers reconverging at the STAP and SIB scan muxes, reported at
# the SMU top because their source is the SEP dbg_disable flop. The DTP-level waivers
# ocah_dtp_CDC_COHERENCY_RECONV_*_dbg_disable_scan_mux cover the same convergence but match
# only when DTP is the container.
waive_violation -add {SMU_CDC_COHERENCY_RECONV_SEQ_dtp_dbg_disable_scan_mux} \
    -comment {Each sep_lifecycle_ctrl dbg_disable_q_n0_scan bit has its own two-flop TCK synchronizer in the DTP, so bits that change on one SMU clock edge can reach the STAP/SIB scan muxes a TCK cycle apart. The vector is built from three nested terms (case_1_dis implies case_2_dis implies case_3_dis), so a mix of old and new values enables nothing the larger of the two does not; the skew can only corrupt a scan shifting across the change. Same disposition as ocah_dtp_CDC_COHERENCY_RECONV_SEQ_dbg_disable_scan_mux.} \
    -filter [apply_modprefix [apply_prefix {(((ConvergencePoint == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/gen_stap_io.u_stap_io/sib_client_scan_in") OR (ConvergencePoint == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/gen_stap_smc_dbg.u_stap_smc_dbg/sib_client_scan_in") OR (ConvergencePoint == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/gen_stap_sep_dbg.u_stap_sep_dbg/sib_client_scan_in") OR (ConvergencePoint =~ "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/gen_extra_staps.gen_extra_stap[*].u_stap_extra/sib_client_scan_in") OR (ConvergencePoint == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/ptap_stap_host_scan_in") OR (ConvergencePoint == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/u_dft_nonsecure_sib/client_scan_out_o"))) AND (ReasonInfoList:ReasonInfo:ReasonCode == "SYNC_SRC_CONV") AND (ConvControlPathList:ConvergingControlPath:SyncOutput =~ "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/gen_dbg_disable_sync_n0_scan[*].u_dbg_disable_sync_n0_scan/u_sync_1/q_o/Q*") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {ConvControlPathList:ConvergingControlPath:SyncOutput} -app { cdc } -tag { CDC_COHERENCY_RECONV_SEQ } -user { nboettcher } -timestamp { 01-12-2026 12:00:00 }

waive_violation -add {SMU_CDC_COHERENCY_RECONV_COMB_dtp_dbg_disable_scan_mux} \
    -comment {Same mechanism as SMU_CDC_COHERENCY_RECONV_SEQ_dtp_dbg_disable_scan_mux, reported combinationally at the I/O STAP scan-in mux.} \
    -filter [apply_modprefix [apply_prefix {(ConvergencePoint == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/gen_stap_io.u_stap_io/sib_client_scan_in") AND (ReasonInfoList:ReasonInfo:ReasonCode == "SYNC_SRC_CONV") AND (ConvControlPathList:ConvergingControlPath:SyncOutput =~ "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/gen_dbg_disable_sync_n0_scan[*].u_dbg_disable_sync_n0_scan/u_sync_1/q_o/Q*") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {ConvControlPathList:ConvergingControlPath:SyncOutput} -app { cdc } -tag { CDC_COHERENCY_RECONV_COMB } -user { nboettcher } -timestamp { 01-12-2026 12:00:00 }

# External cross-trigger inputs (xtrig_ctp_*_din_i, ck_feedthru) are synchronized into
# SMUCLK and reconverge at each port's four-phase handshake busy flag (busy_d) and at the
# matrix source selectors (ct_src_comb).
waive_violation -add {SMU_CDC_COHERENCY_RECONV_SEQ_dtp_xtrig} \
    -comment {busy_d is the OR of a port's sender and receiver handshake FSM states, each advanced by its own synchronized req/ack input; a cycle of skew between the two only shifts when busy reads high. ct_src_comb is the OR of the selected, separately synchronized trigger pulses from independent ports, which ct_src_o registers; the pulses carry no coherency requirement.} \
    -filter [apply_modprefix [apply_prefix {((ConvergencePoint =~ "${PREFIX}u_dtp/u_cross_trigger_network/gen_ext_ctp[*].u_ctp/u_core/u_handshake_ctrl/busy_d") OR (ConvergencePoint =~ "${PREFIX}u_dtp/u_cross_trigger_network/u_ctm/gen_src_selectors[*].u_src_selector/ct_src_comb")) AND (ContainerInstance == "${BLOCKINST}")}]] \
    -app { cdc } -tag { CDC_COHERENCY_RECONV_SEQ } -user { nbetik } -timestamp { 27-08-2026 17:22:38 }

waive_violation -add {SMU_CDC_GLITCH_CTRL_smc_cpu_dm} \
    -comment {SMC CPU tlDM flops whose every glitch source (-exact_match) is a debug-domain reset input (the powergood stretcher, the RESET_CTRL debug_reset_n CSR, the PTAP TRST pad input jtag_ptap_client_tap_ctrl_i.trst_n) or the far side's synchronized AsyncQueue valid bit. Rocket's AsyncQueue resets each side's valid synchronizers with its own reset OR'd with the far side's reset, and the JTAG-side registers take powergood through the TRST AND, so these inputs reach the crossing as asynchronous resets by design; a glitch on one can only reset the crossing or the debug domain, never raise a valid. Reported only in the flat SMU run.} \
    -filter [apply_modprefix [apply_prefix {(GlitchDestInfo:DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/*") AND ((GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_reset_ctrl/u_powergood_stretcher_n0_scan/*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu_ctrl_wrap/reset_ctrl_reg_value_n0_scan.debug_reset_n*") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject == "${PREFIX}jtag_ptap_client_tap_ctrl_i.trst_n") OR (GlitchSrcInfoList:GlitchSrcInfo:SrcObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/*/io_out_source_valid_0/output_chain/u_prim_flop_3sync_r/q_ddd/Q"))}]] \
    -exact_match {GlitchSrcInfoList:GlitchSrcInfo:SrcObject} -app { cdc } -tag { CDC_GLITCH_CTRL } -user { nbetik } -timestamp { 27-08-2026 17:22:38 }

waive_violation -add {SMU_CDC_GLITCH_CTRL_dtp} \
    -comment {DTP JTAG status capture of the cross-trigger clock-stop OR (u_cla_clock_stop_sync): its only consumer is the read-only DEBUG_CONTROL status bit, so a glitch can at worst return one wrong status read. Same disposition as ocah_dtp_CDC_GLITCH_CTRL_cla_clock_stop_sync.} \
    -filter [apply_modprefix [apply_prefix {(GlitchDestInfo:DestObject =~ "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/u_jtag_ptap/u_jtag_debug_ctrl_reg/u_cla_clock_stop_sync/*") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -app { cdc } -tag { CDC_GLITCH_CTRL } -user { nbetik } -timestamp { 27-08-2026 17:22:38 }

waive_violation -add {SMU_CDC_UNSYNC_NOSCHEME_dtp_cla_clock_stop_out} \
    -comment {dtp_cla_clock_stop_o carries the SMC clocks-stopped level (an SMUCLK flop) out to an external JTAG block; the port contract makes the receiver synchronize it to TCK, as u_cla_clock_stop_sync does in the internal DTP build. It is a level held until primary reset.} \
    -filter [apply_modprefix [apply_prefix {(DestObject == "${PREFIX}dtp_cla_clock_stop_o") AND (DestObjectType == "primary output") AND (SrcObject == "${PREFIX}u_smc/u_smc_base/u_internal_regs/u_smc_dfd_wrap/tdr_dbg_ctrl_clocks_stopped_by_cla_o/Q") AND (ReasonInfoList:ReasonInfo:ReasonCode == "NO_SYNC_METHOD") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {SrcObject} -app { cdc } -tag { CDC_UNSYNC_NOSCHEME } -user { nboettcher } -timestamp { 18-12-2026 14:00:00 }

# DTP CLA-clock-stop status sync: xtrig_clk_stop_req / SMC clocks-stopped flop ->
# u_cla_clock_stop_sync (JTAG_TCK). Sync present; signed off in DTP block.
waive_violation -add {SMU_CDC_UNSYNC_CTRL_dtp_clock_stop} \
    -comment {The DTP CLA-clock-stop synchronizer (u_cla_clock_stop_sync) takes levels from the external cross-trigger clock-stop requests and the SMC clocks-stopped flop. Each is a level that only gates when the clock-stop request is honoured, and the synchronizer resolves it; SMU_CDC_GLITCH_CTRL_dtp covers the OR in front of it. -exact_match on the sources keeps any other source reported.} \
    -filter [apply_modprefix [apply_prefix {(DestObject == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/u_jtag_ptap/u_jtag_debug_ctrl_reg/u_cla_clock_stop_sync/u_sync_1/q_o/Q[0]") AND ((SrcObject =~ "${PREFIX}xtrig_clk_stop_req_i*") OR (SrcObject =~ "${PREFIX}u_smc/u_smc_base/u_internal_regs/u_smc_dfd_wrap/tdr_dbg_ctrl_clocks_stopped_by_cla_o*")) AND (ContainerInstance == "${BLOCKINST}")}]] \
    -exact_match {SrcObject} -app { cdc } -tag { CDC_UNSYNC_CTRL } -user { nbetik } -timestamp { 27-08-2026 17:22:38 }

# u_clk_stop_sync at SMU: lane 0 is an SMUCLK flop, the synchronizer's own
# clock, so the xtrig and jtag_clock_stop crossings converge with it.
waive_violation -add {SMU_CDC_UNSYNC_NOSCHEME_dtp_clk_stop_sync} \
    -comment {u_clk_stop_sync is a 2-flop synchronizer on the OR of quasi-static clock-stop levels (the xtrig requests, DEBUG_CONTROL jtag_clock_stop and the SMUCLK lane-0 flop); an OR of clean levels cannot pulse high, so the synchronizer only resolves when a real request arrives.} \
    -filter [apply_modprefix [apply_prefix {(DestObject == "${PREFIX}u_dtp/u_cross_trigger_network/u_clock_stop_ctrl/u_clk_stop_sync/u_sync_1/q_o/Q[0]") AND (ReasonInfoList:ReasonInfo:ReasonCode == "SRC_CONVERGES_ASYNC_SRC") AND ((SrcObject =~ "${PREFIX}xtrig_clk_stop_req_i*") OR (SrcObject == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/u_jtag_ptap/u_jtag_debug_ctrl_reg/u_debug_ctrl_scan_reg/u_update_flop/q_o/Q[3]"))}]] \
    -exact_match {SrcObject} -app { cdc } -tag { CDC_UNSYNC_NOSCHEME } -user { aottaviano } -timestamp { 13-12-2026 09:00:00 }

waive_violation -add {SMU_CDC_UNSYNC_CTRL_boot_stall_hf_mux} \
    -comment {SMU counterpart of SMC_CDC_UNSYNC_CTRL_boot_stall_hf_mux, where the boot-stall override select and value come from the DTP DEBUG_CONTROL update flops. They reach the SMC boot-stall synchronizer through prim_rst_mux2_hf_n, which is declared glitch-free, so CDC_GLITCH_CTRL still checks the cone and reports nothing; the DTP programming guide requires the select and the value to change in separate Update-DRs.} \
    -filter [apply_modprefix [apply_prefix {(DestObject == "${PREFIX}u_smc/u_smc_peripherals/u_boot_stall_combined_sync/u_sync3[0]/q_d/Q") AND (ReasonInfoList:ReasonInfo:ReasonCode == "NONSTATIC_COMBO_IN_CROSSING") AND (SrcObject == "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/u_jtag_ptap/u_jtag_debug_ctrl_reg/u_debug_ctrl_scan_reg/u_update_flop/q_o/Q[1:0]")}]] \
    -exact_match {SrcObject} -app { cdc } -tag { CDC_UNSYNC_CTRL } -user { nboettcher } -timestamp { 08-12-2026 09:39:48 }

waive_violation -add {SMU_CDC_UNSYNC_ASYNCRESET_smc_porst_to_cpu_sep_jtag} \
    -comment {SMC power-on reset (REFCLK powergood stretcher) async assertion/deassertion into SMC CPU tlDM/dtm and SEP EL2 DMI JTAG-TCK flops via the DTP PTAP trst AND-gate. These TAPs take TMS from their DTP STAPs, which the same reset holds deselected at tms_hold=1 (IEEE 1838-2019 3DCR rule h), so each TAP stays in Test-Logic-Reset across the release, and the other TCK-domain registers update only in TAP data-register states or on DMI requests issued from them, so on the edges around reset removal every destination's next state equals its reset value and the race cannot change state. Extends SMU_CDC_UNSYNC_ASYNCRESET_smc_porst_to_dtp_jtag to the CPU/SEP TCK domains that only connect flat.} \
    -filter [apply_modprefix [apply_prefix {(SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_reset_ctrl/u_powergood_stretcher_n0_scan/*") AND (DestClockInfoList:DestClockInfo:ClockName =~ "JTAG*") AND ((DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/*") OR (DestObject =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_el2_veer_wrapper/*"))}]] \
    -app { cdc } -tag { CDC_UNSYNC_ASYNCRESET } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_CDC_UNSYNC_NOSCHEME_smc_porst_to_jtag_tck} \
    -comment {SMC power-on reset (REFCLK powergood stretcher) used-as-data into JTAG-TCK-domain debug logic through the DTP PTAP trst AND-gate / Chipyard dmiReset reset-bypass network (trace-verified: no functional datapath). The PTAP leaves Test-Logic-Reset only when TMS sequences it out (IEEE 1149.1 requires a TMS pull-up); the SMC CPU and SEP debug TAPs take TMS from their DTP STAPs, which the same reset holds deselected at tms_hold=1 (IEEE 1838-2019 3DCR rule h), so they stay in Test-Logic-Reset as well; and the other TCK-domain registers update only in TAP data-register states or on DMI requests issued from them, so on the edges around reset removal every destination's next state equals its reset value and the race cannot change state.} \
    -filter [apply_modprefix [apply_prefix {(SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_reset_ctrl/u_powergood_stretcher_n0_scan/*") AND (DestClockInfoList:DestClockInfo:ClockName =~ "JTAG*") AND ((DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/dtm/*") OR (DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/dmOuter/*") OR (DestObject =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_el2_veer_wrapper/dmi_wrapper/*") OR (DestObject =~ "${PREFIX}u_dtp/gen_jtag.u_jtag_intf_unit/*"))}]] \
    -app { cdc } -tag { CDC_UNSYNC_NOSCHEME } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_CDC_UNSYNC_CTRL_smc_cpu_dm} \
    -comment {SMC CPU tlDM AsyncQueue safe-reset handshake. Each source is either a debug-domain reset input (powergood stretcher, RESET_CTRL debug_reset_n CSR, PTAP TRST pad input jtag_ptap_client_tap_ctrl_i.trst_n), which Rocket's AsyncQueue ORs with the local reset to reset each side's valid synchronizers, or one side's synchronized valid bit captured by the far side's 3-flop extend chain. A reset input can only reset the crossing, never raise a valid. Reported only in the flat SMU run.} \
    -filter [apply_modprefix [apply_prefix {(DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/*") AND ((SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_reset_ctrl/u_powergood_stretcher_n0_scan/*") OR (SrcObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu_ctrl_wrap/reset_ctrl_reg_value_n0_scan.debug_reset_n*") OR (SrcObject == "${PREFIX}jtag_ptap_client_tap_ctrl_i.trst_n") OR ((SrcObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/*/io_out_source_valid_0/output_chain/u_prim_flop_3sync_r/q_ddd/Q") AND (DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/*_extend/io_out_source_valid_0/output_chain/u_prim_flop_3sync_r/*")))}]] \
    -app { cdc } -tag { CDC_UNSYNC_CTRL } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_CDC_UNSYNC_NOSCHEME_smc_cpu_dm} \
    -comment {SMC CPU tlDM DMI response AsyncQueue payload (dmiXing nodeIn_d_source mem_0_*) into the dmOuter sink's deq register: the sink reads the payload only after the write-index gray pointer has crossed its 3-flop synchronizer, so the payload is stable when captured. Reported only in the flat SMU run, where the reset fan-in of the pointer chains hides that qualification from the tool.} \
    -filter [apply_modprefix [apply_prefix {(SrcObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/dmInner/dmiXing/nodeIn_d_source/mem_0_*") AND (DestObject =~ "${PREFIX}u_smc/u_smc_cpu_wrapper/u_smc_cpu/u_digital_top/tlDM/dmOuter/asource/nodeIn_d_sink/io_deq_bits_deq_bits_reg/cdc_reg/*")}]] \
    -app { cdc } -tag { CDC_UNSYNC_NOSCHEME } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_CDC_UNSYNC_ASYNCRESET_smc_porst_to_sep_dbg} \
    -comment {SMC power-on reset (REFCLK powergood stretcher = DBG_RSTB_I at SMU) async deassertion into the SEP VeeR debug-reset-domain registers and the DMI jtag-to-core synchronizers; when it releases, PRIMARY (RST_NI) still holds every functional source in reset and the debug transport is idle, so each destination's next state equals its reset value on the edges around release and the race cannot change state.} \
    -filter [apply_modprefix [apply_prefix {(SrcObject =~ "${PREFIX}u_smc/u_smc_peripherals/u_smc_reset_unit/u_smc_reset_ctrl/u_powergood_stretcher_n0_scan/*") AND ((DestObject =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_el2_veer_wrapper/veer/dbg/*") OR (DestObject =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_mpc_reset_run_req_sync/*") OR (DestObject =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_el2_veer_wrapper/dmi_wrapper/i_dmi_jtag_to_core_sync/*"))}]] \
    -app { cdc } -tag { CDC_UNSYNC_ASYNCRESET } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_CDC_UNSYNC_NOSCHEME_sep_spi_miso} \
    -comment {SEP SPI-host MISO readback: external slave launches pad2core_i data from the SEP-generated SCK (SPICLK/SPICLK_OUT_GPIO derive from the controller's own SMUCLK bit timing); the SMUCLK shift-register capture is source-synchronous to the controller's own clock, not an async crossing. Its round-trip timing is an IO-timing requirement the SMU constraints do not apply (SPI stays untimed at SMU and the pads fall back to ck_feedthru). Flat-only (SEP block sees the SEPCLK-timed rsp port).} \
    -filter [apply_modprefix [apply_prefix {(SrcObject =~ "${PREFIX}pad2core_i*") AND (DestObject =~ "${PREFIX}gen_sep.u_sep/u_sep_io/u_sep_ot_spi_wrap/*") AND ((SrcClockInfoList:SrcClockInfo:ClockName =~ "SPICLK*") OR (SrcClockInfoList:SrcClockInfo:ClockName == "ck_feedthru"))}]] \
    -app { cdc } -tag { CDC_UNSYNC_NOSCHEME } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

waive_violation -add {SMU_CDC_COHERENCY_MULTI_SYNC_debug_observation} \
    -comment {The SEP watchdog bite is synchronised on its two functional paths (gen_sep.u_sep/u_wdt_bite_sync and u_smc/u_smc_peripherals/u_rst_ext_wdt_irq_sync) and again by the SMC external debug-bus observation sync (u_ext_debug_bus_sync3, DFD capture-only); the debug-bus copy is only captured by the DFD, so its skew against the functional copies reaches no logic that compares them.} \
    -filter [apply_modprefix [apply_prefix {(NoConvNoSrcControlPathList:NoConvControlPathInfo:SyncOutput =~ "${PREFIX}u_smc/u_smc_base/u_ext_debug_bus_sync3/*") AND (ContainerInstance == "${BLOCKINST}")}]] \
    -app { cdc } -tag { CDC_COHERENCY_MULTI_SYNC } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

# Same source set as SEP_CDC_COHERENCY_ASYNCSRCS_RECONV_SEQ_5975; the flat run reports the convergence at the
# VeeR LSU address adder (lsu_lsc_ctl/lsadder rs1 operand) instead of the tlu mstatus enable. DMI rden/wren syncs
# (JTAG_TCK -> SMUCLK) and PIC gateway syncs (ck_feedthru -> SMUCLK) are independent single-bit events that reach the
# operand only through architectural state; arrival order is functionally arbitrary.
waive_violation -add {SMU_CDC_COHERENCY_ASYNCSRCS_RECONV_SEQ_sep_dmi_pic} \
    -comment {Independent DMI op-bit and PIC gateway synchronizer outputs converge at the VeeR LSU address adder rs1 operand through architectural state; independent events, arrival order arbitrary (same disposition as SEP_CDC_COHERENCY_ASYNCSRCS_RECONV_SEQ_5975).} \
    -filter [apply_modprefix [apply_prefix {(ConvergencePoint =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_el2_veer_wrapper/veer/*") AND (ReasonInfoList:ReasonInfo:ReasonCode == "ASYNC_SRC_CONV") AND (ConvControlPathList:ConvergingControlPath:SyncOutput =~ "${PREFIX}gen_sep.u_sep/u_sep_cpu/u_el2_veer_wrapper/dmi_wrapper/i_dmi_jtag_to_core_sync/*")}]] \
    -app { cdc } -tag { CDC_COHERENCY_ASYNCSRCS_RECONV_SEQ } -user { nbetik } -timestamp { 17-09-2026 11:44:06 }

# =============================================================================
# Warning-class dispositions
# =============================================================================

waive_violation -add {SMU_SETUP_CLOCK_UNUSED_BOUNDARY_CLKS} \
    -comment {Output-port memory-interface clocks (SMUCLK_ROM / SMUCLK_RAM* / SMUCLK_{I,D}CACHE_* / PERIPHERALCLK_I3C_* and the SEP memory clocks SEPCLK_* for the PKA, CPU TCM, SRAM, boot ROM, ABR and KM ROM/SRAM) and the SPICLK base of the GPIO SPI clocks clock no internal sequentials by construction. SEP_WDT_CLK clocks only the SEP watchdog, which the no-SEP configuration does not elaborate.} \
    -filter [apply_modprefix [apply_prefix {(Clock:ClkName =~ "SMUCLK_*") OR (Clock:ClkName =~ "SEPCLK_*") OR (Clock:ClkName =~ "PERIPHERALCLK_I3C_*") OR (Clock:ClkName == "SPICLK") OR (Clock:ClkName == "SEP_WDT_CLK")}]] \
    -app { cdc } -tag { SETUP_CLOCK_UNUSED } -user { nbetik } -timestamp { 16-09-2026 12:50:22 }

# SMU's JTAG output-port clocks are combinational TCK copies for the hosts outside SMU.
waive_violation -add {SMU_SETUP_CLOCK_UNUSED_JTAG_OUTPUT_TCK} \
    -comment {The JTAG output-port clocks (JTAG_BSR_TCK, JTAG_STAP_IO_TCK, JTAG_STAP_EXTRA_TCK, JTAG_STAP_SCAN_TCK, JTAG_DFD_TCK, JTAG_DFT_SECURE_TCK, JTAG_DFT_TCK) are combinational TCK copies on SMU output ports for hosts outside SMU, so they clock no SMU sequential.} \
    -filter [apply_prefix {(Clock:ClkName == "JTAG_BSR_TCK") OR (Clock:ClkName == "JTAG_STAP_IO_TCK") OR (Clock:ClkName == "JTAG_STAP_EXTRA_TCK") OR (Clock:ClkName == "JTAG_STAP_SCAN_TCK") OR (Clock:ClkName == "JTAG_DFD_TCK") OR (Clock:ClkName == "JTAG_DFT_SECURE_TCK") OR (Clock:ClkName == "JTAG_DFT_TCK")}] \
    -app { cdc } -tag { SETUP_CLOCK_UNUSED } -user { nboettcher } -timestamp { 23-11-2026 21:00:00 }

# Reset-tree edges that cross a block boundary, so neither block's RESET_OVERLAP class waiver owns them.
waive_violation -add {SMU_SETUP_RESET_OVERLAP_CROSS_BLOCK_TREE} \
    -comment {DTP trst_n_combined is passed through the PTAP TAP controller and the SMC STAP to smc_cpu_jtag_reset_i, where smu.sv inverts it into the active-high JTAG_RESET. One declared reset reaching the root of another is the reset tree by construction.} \
    -filter [apply_modprefix [apply_prefix {(SrcRstInfo:ResetName == "trst_n_combined") AND (DesRstInfo:ResetName == "JTAG_RESET")}]] \
    -app { cdc } -tag { SETUP_RESET_OVERLAP } -user { nbetik } -timestamp { 17-09-2026 00:00:00 }
