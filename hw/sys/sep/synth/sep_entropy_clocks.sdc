# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
#
#-----------------------------------------------------------------------------
# SEP entropy_source ring-oscillator loop breaks and ripple-divider clocks.
#
# Every lookup is by instance name, which differs per entropy_source
# implementation. A flow with a different entropy_source stamps its own tree
# instead of sourcing this file. The loop breaks match the hierarchical names
# and their flattened form; the clock lookups find nothing once the hierarchy is
# flattened, and that section is skipped.
#
# Sourced after the ENTROPY_ROSC_CLK port clock these reference is stamped:
# by sep_clocks.sdc at the SEP top, by the parent otherwise. A parent replays
# this file under the SEP instance prefix, and its sample-clock port carries the
# SEP port's name.
#-----------------------------------------------------------------------------

if {[info procs cdc_is_block_top] eq ""} {
    source [file normalize [file join [file dirname [info script]] \
        ../../../../flows/synth/constraints/hier_reuse_procs.tcl]]
}

# Number of distinct instances among the cells whose full name matches
# `pattern`. `instance_re` matches the part of a cell name that identifies the
# instance the cell belongs to.
proc entropy_instance_count {pattern instance_re} {
    set instances {}
    foreach cell [get_object_name [get_cells -quiet -hierarchical \
        -filter "full_name =~ $pattern"]] {
        if {[regexp $instance_re $cell instance]} {
            lappend instances $instance
        }
    }
    return [llength [lsort -unique $instances]]
}

# Each ring oscillator is a timing loop by design: the noise rings and the
# shared ring. Each is cut at its enable NAND, on the input the ring's feedback
# net drives; a timer left to break a loop picks an arc of its own. The pin is
# found through that net, so no library pin is named. Every ring instance found
# must have its feedback net. A stub or a hard macro in place of
# entropy_rosc_array has neither, and only then are the loop breaks skipped.
set entropy_ring_count [entropy_instance_count "*u_entropy_rosc_array*" \
    {u_entropy_rosc_array.(gen_noise_ro.[0-9]+|u_shared_ro)}]
set entropy_feedback_nets [get_nets -quiet -hierarchical \
    -filter "full_name =~ *u_entropy_rosc_array*feedback"]
set entropy_feedback_count [sizeof_collection $entropy_feedback_nets]
if {$entropy_ring_count == 0 && $entropy_feedback_count == 0} {
    puts "INFO: entropy ring oscillators are absent; loop breaks skipped"
} elseif {$entropy_feedback_count != $entropy_ring_count} {
    error "entropy ring oscillators: $entropy_ring_count found,\
        $entropy_feedback_count feedback nets"
} else {
    foreach_in_collection entropy_feedback_net $entropy_feedback_nets {
        set entropy_feedback_pin [get_pins -quiet -leaf \
            -of_objects $entropy_feedback_net \
            -filter "full_name =~ */u_en/* || full_name =~ *_u_en_*"]
        if {[sizeof_collection $entropy_feedback_pin] != 1} {
            error "no single enable NAND pin on\
                [get_object_name $entropy_feedback_net]"
        }
        set_disable_timing $entropy_feedback_pin
    }
    puts "INFO: entropy ring oscillators: $entropy_ring_count found, each cut at its enable NAND"
}

# Each sampler lane has a ripple divider, and the debug monitor has one more.
# Stage n is Q of gen_div_stage n and divides the selected source by 2^(n+1).
# The flop Q is not a clock cell, so each tap is declared here, and every stage
# instance found must yield one. Both sampler sources are stamped: the lane mux
# selects one of them. Each divider must yield at least one tap.
set entropy_shared_ro_pins [get_pins -quiet \
    [cdc_inst "u_sep_crypto/u_sep_trng/u_entropy_rosc_array/shared_clk_o"]]

if {[sizeof_collection $entropy_shared_ro_pins] == 0} {
    puts "INFO: entropy_source is absent; ripple-divider generated clocks skipped"
} else {
    set entropy_shared_ro_pin [lindex [get_object_name $entropy_shared_ro_pins] 0]
    create_clock -add -name ENTROPY_SHARED_RO \
        -period $clock_periods(ENTROPY_SHARED_RO_PERIOD) $entropy_shared_ro_pin

    set entropy_sampler_flops [lsort -dictionary [get_object_name \
        [get_cells -hierarchical -quiet -filter \
            "full_name =~ *u_sampler_clocks*u_sample_clk_divider*u_div_ff"]]]

    set entropy_tap_idx 0
    foreach entropy_tap_cell $entropy_sampler_flops {
        if {![regexp {gen_div_stage\[([0-9]+)\]|gen_div_stage_([0-9]+)} \
                $entropy_tap_cell -> entropy_stage_b entropy_stage_u]} {
            error "entropy divider flop has no stage index: $entropy_tap_cell"
        }
        set entropy_stage $entropy_stage_b
        if {$entropy_stage eq ""} {
            set entropy_stage $entropy_stage_u
        }
        set entropy_divide_by [expr {1 << ($entropy_stage + 1)}]
        set entropy_tap_pin [get_pins "${entropy_tap_cell}/q_o"]
        create_generated_clock -add -name ENTROPY_SCLK_FROM_ROSC_${entropy_tap_idx} \
            -master_clock ENTROPY_ROSC_CLK -divide_by $entropy_divide_by \
            -source [get_ports "entropy_rosc_sample_clk_i"] $entropy_tap_pin
        create_generated_clock -add -name ENTROPY_SCLK_FROM_SHARED_RO_${entropy_tap_idx} \
            -master_clock ENTROPY_SHARED_RO -divide_by $entropy_divide_by \
            -source $entropy_shared_ro_pin $entropy_tap_pin
        incr entropy_tap_idx
    }
    set entropy_sampler_stage_count [entropy_instance_count \
        "*u_sampler_clocks*u_sample_clk_divider*gen_div_stage*" \
        {gen_sampler_clk.[0-9]+.*gen_div_stage.[0-9]+}]
    if {$entropy_tap_idx != $entropy_sampler_stage_count} {
        error "entropy sampler divider taps: $entropy_sampler_stage_count stages,\
            $entropy_tap_idx flops"
    } elseif {$entropy_tap_idx == 0} {
        error "entropy sampler divider taps: none found"
    }

    # Debug-monitor divider: observability only. Its source is a debug mux, so
    # each tap is its own clock and the group below keeps it off the functional
    # clocks.
    set entropy_dbg_flops [lsort -dictionary [get_object_name \
        [get_cells -hierarchical -quiet -filter \
            "full_name =~ *u_debug_monitor*u_ripple_divider*u_div_ff"]]]
    set entropy_dbg_tap_idx 0
    foreach entropy_dbg_cell $entropy_dbg_flops {
        create_clock -add -name ENTROPY_DBG_MON_${entropy_dbg_tap_idx} \
            -period $clock_periods(ENTROPY_ROSC_PERIOD) \
            [get_pins "${entropy_dbg_cell}/q_o"]
        incr entropy_dbg_tap_idx
    }
    set entropy_dbg_stage_count [entropy_instance_count \
        "*u_debug_monitor*u_ripple_divider*gen_div_stage*" {gen_div_stage.[0-9]+}]
    if {$entropy_dbg_tap_idx != $entropy_dbg_stage_count} {
        error "entropy debug divider taps: $entropy_dbg_stage_count stages,\
            $entropy_dbg_tap_idx flops"
    } elseif {$entropy_dbg_tap_idx == 0} {
        error "entropy debug divider taps: none found"
    }
    puts "INFO: entropy divider clocks: $entropy_tap_idx sampler taps,\
        $entropy_dbg_tap_idx debug-monitor taps"

    # The source mux passes one of the two clocks into each divider. The two
    # families do not converge outside those muxes.
    set_clock_groups -logically_exclusive \
        -group [concat {ENTROPY_ROSC_CLK} \
            [get_object_name [get_clocks "ENTROPY_SCLK_FROM_ROSC_*"]]] \
        -group [concat {ENTROPY_SHARED_RO} \
            [get_object_name [get_clocks "ENTROPY_SCLK_FROM_SHARED_RO_*"]]]
}
