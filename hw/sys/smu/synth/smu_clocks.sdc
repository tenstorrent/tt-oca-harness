# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
#-----------------------------------------------------------------------------
# SMU clock stampings.
#
# Shared with the closed block flow, which sources this file directly rather
# than keeping its own copy. Reads $clock_periods(...); the sourcing flow
# populates that array first.
#
# `smu_sam_flow` selects whether the SMC/DTP/SEP subcomponents are elaborated
# or replaced by signoff abstract models.
#-----------------------------------------------------------------------------

if {[info procs cdc_is_block_top] eq ""} {
    source [file normalize [file join [file dirname [info script]] \
        ../../../../flows/synth/constraints/hier_reuse_procs.tcl]]
}

if {[info procs packed_clk_ports] eq ""} {
    source [file normalize [file join [file dirname [info script]] \
        ../../../../flows/synth/constraints/packed_port_procs.tcl]]
}

# tn_pkg::TRC_RAM_INSTANCES and smc_config_pkg::NumI3c
set smu_num_trace_mem 8
set smu_num_i3c 6

if {![array exists ::clock_periods]} {
    error "smu_clocks.sdc: clock_periods() is empty; source the flow's clock-period definitions first"
}

# smu_sam_flow        -- SMC/DTP/SEP are blackboxed signoff abstract models, so
#                        their RTL is absent and ports they drive are undriven.
# smu_inherit_children -- the run is flat and replays each child's own files
#                        under an instance prefix. The RTL is present, but the
#                        children supply the constraints reaching into it.
if {![info exists smu_sam_flow]}         { set smu_sam_flow 0 }
if {![info exists smu_inherit_children]} { set smu_inherit_children 0 }
# smu_jtag_enable follows CFG.JTAG_ENABLE; 0 when an external JTAG block holds the TAP.
if {![info exists smu_jtag_enable]}      { set smu_jtag_enable 1 }
set smu_full_hier [expr {!$smu_sam_flow}]
set smu_owns_child_copies [expr {$smu_full_hier && !$smu_inherit_children}]

##################
# CLOCK STAMPINGS
##################

create_clock -add -name REFCLK            -period $clock_periods(REFCLK_PERIOD)                [get_ports "clk_ref_i"]
# The cross-trigger clock port has the same source as clk_smu_i, so it is the same clock: the paths
# between clk_smu_i and clk_xtrig_i flops are synchronous and must meet timing.
create_clock -add -name SMUCLK            -period $clock_periods(SYSCLK_PERIOD)                [get_ports {clk_smu_i clk_xtrig_i}]
create_clock -add -name PERIPHERALCLK     -period $clock_periods(PERIPHERALCLK_PERIOD)         [get_ports "clk_periph_i"]
create_clock -add -name TELEMETRYCLK      -period $clock_periods(TELEMETRYCLK_PERIOD)          [get_ports "clk_telemetry_i"]
# With smu_jtag_enable at 0, JTAG_TCK enters on the five TCK roots of the external JTAG block.
if {$smu_jtag_enable} {
    create_clock -add -name JTAG_TCK -period $clock_periods(JTAG_TCK_PERIOD) [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"]
} else {
    create_clock -add -name JTAG_TCK -period $clock_periods(JTAG_TCK_PERIOD) \
        [get_ports {jtag_*_dmi_tdr_i*tck* jtag_*_cpu_client_tap_ctrl_i*tck*}]
}

if {$smu_jtag_enable} {
    # JTAG STAP generated clocks (TCK outputs from DTP)
    create_generated_clock [get_ports {jtag_stap_io_host_tap_ctrl_o*tck*}] \
        -name JTAG_STAP_IO_TCK \
        -master_clock JTAG_TCK \
        -divide_by 1 \
        -source [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"] \
        -combinational

    # Extra STAP TCK outputs (parameterized array - will match 0 or more ports)
    create_generated_clock [get_ports {jtag_stap_extra_host_tap_ctrl_o*tck*}] \
        -name JTAG_STAP_EXTRA_TCK \
        -master_clock JTAG_TCK \
        -divide_by 1 \
        -source [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"] \
        -combinational \
        -add

    # JTAG Scan Control (jtag_scan_ctrl_t) generated clocks
    create_generated_clock [get_ports {jtag_bsr_host_scan_ctrl_o*tck*}] \
        -name JTAG_BSR_TCK \
        -master_clock JTAG_TCK \
        -divide_by 1 \
        -source [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"] \
        -combinational

    create_generated_clock [get_ports {jtag_stap_host_scan_ctrl_o*tck*}] \
        -name JTAG_STAP_SCAN_TCK \
        -master_clock JTAG_TCK \
        -divide_by 1 \
        -source [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"] \
        -combinational

    create_generated_clock [get_ports {jtag_dfd_host_scan_ctrl_o*tck*}] \
        -name JTAG_DFD_TCK \
        -master_clock JTAG_TCK \
        -divide_by 1 \
        -source [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"] \
        -combinational

    create_generated_clock [get_ports {jtag_dft_secure_host_scan_ctrl_o*tck*}] \
        -name JTAG_DFT_SECURE_TCK \
        -master_clock JTAG_TCK \
        -divide_by 1 \
        -source [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"] \
        -combinational

    create_generated_clock [get_ports {jtag_dft_host_scan_ctrl_o*tck*}] \
        -name JTAG_DFT_TCK \
        -master_clock JTAG_TCK \
        -divide_by 1 \
        -source [get_ports "jtag_ptap_client_tap_ctrl_i*tck*"] \
        -combinational
}

# memories
# The SMC SRAM/cache/ROM interface output clocks are defined and signed off
# INSIDE the SMC block; at the SMU boundary under a SAM (blackboxed) flow they
# would be unconstrained and undriven, so only stamp them when SMC/DTP/SEP RTL
# is fully present.
if {$smu_full_hier} {
create_generated_clock [get_ports smc_rom_intf_req_o*clk] -name SMUCLK_ROM -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational

create_generated_clock [get_ports smc_scratch_ram_intf_req_o?0*clk]  -name SMUCLK_RAM0  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?1*clk]  -name SMUCLK_RAM1  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?2*clk]  -name SMUCLK_RAM2  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?3*clk]  -name SMUCLK_RAM3  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?4*clk]  -name SMUCLK_RAM4  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?5*clk]  -name SMUCLK_RAM5  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?6*clk]  -name SMUCLK_RAM6  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?7*clk]  -name SMUCLK_RAM7  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?8*clk]  -name SMUCLK_RAM8  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?9*clk]  -name SMUCLK_RAM9  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?10*clk] -name SMUCLK_RAM10 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?11*clk] -name SMUCLK_RAM11 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?12*clk] -name SMUCLK_RAM12 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?13*clk] -name SMUCLK_RAM13 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?14*clk] -name SMUCLK_RAM14 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?15*clk] -name SMUCLK_RAM15 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?16*clk] -name SMUCLK_RAM16 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?17*clk] -name SMUCLK_RAM17 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?18*clk] -name SMUCLK_RAM18 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?19*clk] -name SMUCLK_RAM19 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?20*clk] -name SMUCLK_RAM20 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?21*clk] -name SMUCLK_RAM21 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?22*clk] -name SMUCLK_RAM22 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?23*clk] -name SMUCLK_RAM23 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?24*clk] -name SMUCLK_RAM24 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?25*clk] -name SMUCLK_RAM25 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?26*clk] -name SMUCLK_RAM26 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?27*clk] -name SMUCLK_RAM27 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?28*clk] -name SMUCLK_RAM28 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?29*clk] -name SMUCLK_RAM29 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?30*clk] -name SMUCLK_RAM30 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_scratch_ram_intf_req_o?31*clk] -name SMUCLK_RAM31 -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational

create_generated_clock [get_ports smc_l1_icache_tag_intf_req_o?0*clk]  -name SMUCLK_ICACHE_TAG0  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_tag_intf_req_o?1*clk]  -name SMUCLK_ICACHE_TAG1  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_tag_intf_req_o?2*clk]  -name SMUCLK_ICACHE_TAG2  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_tag_intf_req_o?3*clk]  -name SMUCLK_ICACHE_TAG3  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational

create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?0*clk]  -name SMUCLK_ICACHE_DATA0  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?1*clk]  -name SMUCLK_ICACHE_DATA1  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?2*clk]  -name SMUCLK_ICACHE_DATA2  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?3*clk]  -name SMUCLK_ICACHE_DATA3  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?4*clk]  -name SMUCLK_ICACHE_DATA4  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?5*clk]  -name SMUCLK_ICACHE_DATA5  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?6*clk]  -name SMUCLK_ICACHE_DATA6  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_icache_data_intf_req_o?7*clk]  -name SMUCLK_ICACHE_DATA7  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational

create_generated_clock [get_ports smc_l1_dcache_tag_intf_req_o?0*clk]  -name SMUCLK_DCACHE_TAG0  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_dcache_tag_intf_req_o?1*clk]  -name SMUCLK_DCACHE_TAG1  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_dcache_tag_intf_req_o?2*clk]  -name SMUCLK_DCACHE_TAG2  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_dcache_tag_intf_req_o?3*clk]  -name SMUCLK_DCACHE_TAG3  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational

create_generated_clock [get_ports smc_l1_dcache_data_intf_req_o?0*clk]  -name SMUCLK_DCACHE_DATA0  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_dcache_data_intf_req_o?1*clk]  -name SMUCLK_DCACHE_DATA1  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_dcache_data_intf_req_o?2*clk]  -name SMUCLK_DCACHE_DATA2  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
create_generated_clock [get_ports smc_l1_dcache_data_intf_req_o?3*clk]  -name SMUCLK_DCACHE_DATA3  -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational

set trace_mem_clk_ports [packed_clk_ports trace_mem_req_o $smu_num_trace_mem mem_clk]
set trace_mem_clk_idx 0
foreach trace_mem_clk_port $trace_mem_clk_ports {
    create_generated_clock [get_ports $trace_mem_clk_port] -name SMUCLK_TRACE_MEM${trace_mem_clk_idx} -master_clock SMUCLK -divide_by 1 -source [get_ports "clk_smu_i"] -combinational
    incr trace_mem_clk_idx
}

# I3C DAT/DCT/RLT table memory clocks (the gated I3C peripheral clock)
foreach mem {dat dct rlt} {
    set i3c_mem_clk_ports [packed_clk_ports i3c_${mem}_mem_sink_o $smu_num_i3c]
    set i3c_mem_clk_idx 0
    foreach i3c_mem_clk_port $i3c_mem_clk_ports {
        create_generated_clock [get_ports $i3c_mem_clk_port] -name PERIPHERALCLK_I3C_[string toupper $mem]${i3c_mem_clk_idx} -master_clock PERIPHERALCLK -divide_by 1 -source [get_ports "clk_periph_i"] -combinational
        incr i3c_mem_clk_idx
    }
}
}

# The AVS clock leaves on core2pad_o[49] from a flop that the SMC AVS controller toggles
# on PERIPHERALCLK every CLK_DIVIDER_VALUE cycles. It is stamped at /4, the 50 MHz limit
# of the GPIO; software keeps the divider at 4 or above.
if {$smu_owns_child_copies} {
    create_generated_clock -add -name AVS_CLK_FROM_PERIPHERALCLK_GPIO \
        -master_clock PERIPHERALCLK \
        -divide_by 4 \
        -source [get_ports "clk_periph_i"] \
        [get_ports {core2pad_o[49]}]
}

# SEP WDT clock
create_clock -add -name SEP_WDT_CLK -period $clock_periods(REFCLK_PERIOD) [get_ports "clk_sep_wdt_i"]

# SEP entropy sample clock. A flat replay stamps it with the rest of the pad
# boundary, after the children's files.
if {!$smu_inherit_children} {
    create_clock -add -name ENTROPY_ROSC_CLK -period $clock_periods(ENTROPY_ROSC_PERIOD) \
        [get_ports "entropy_rosc_sample_clk_i"]
}

# I2C
# controller uses PERIPHCLK + a counter to create output SCL, there is no logic based on SCL output
# input SCL is also not used as a clock

# UART
# no clock divider used to generate UART baud rate

# EFUSE
# no clock divider in efuse interface controller

# I3C
# Controller uses PERIPHCLK + a counter to create output SCL, there is no logic based on SCL output
# input SCL is also not used as a clock

# feedthrough clock for any async input/outputs
create_clock -add -name ck_feedthru -period $clock_periods(ck_feedthru_PERIOD)

