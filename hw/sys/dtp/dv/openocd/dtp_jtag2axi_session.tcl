# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# One OpenOCD session on one JTAG2AXI bridge: init examines the target, DTMCS
# is read with irscan and drscan, and each access of J2A_PLAN runs through the
# System Bus Access procedures. Every result is a log line that starts with
# J2A_OCD, for the caller to judge. An access that ends with an error is
# reported and its error is cleared, so the next access starts. The caller sets
# J2A_PLAN, J2A_DTMCS_IR and J2A_TIMEOUT_S, a wall-clock bound on each Debug
# Module poll.

proc j2a_report { args } {
    echo "J2A_OCD [join $args]"
}

riscv set_command_timeout_sec $J2A_TIMEOUT_S
init
poll off

j2a_report EXAMINED [chiplet.bridge was_examined]

irscan chiplet.ptap $J2A_DTMCS_IR
j2a_report DTMCS 0x[drscan chiplet.ptap 32 0]

riscv dmi_write 0x10 1
j2a_report SBCS [j2a_dmi_read 0x38]

set index 0
foreach access $J2A_PLAN {
    lassign $access kind addr_hi addr_lo size
    set data [lrange $access 4 end]
    set has_failed [catch {
        switch $kind {
            write { j2a_sba_write $addr_hi $addr_lo $size {*}$data }
            read { j2a_sba_read $addr_hi $addr_lo $size }
            load { j2a_sba_load $addr_hi $addr_lo $size $data }
            verify { j2a_sba_verify $addr_hi $addr_lo $size $data }
            default { error "unknown access kind $kind" }
        }
    } result options]
    if { $has_failed } {
        set error_code [dict get $options -errorcode]
        if { [lindex $error_code 0] ne "J2A_SBA" } {
            error $result [dict get $options -errorinfo]
        }
        set result [lrange $error_code 1 end]
    }
    j2a_report [string toupper $kind] $index {*}$result
    if { $has_failed } {
        j2a_report CLEARED $index [j2a_sba_clear_errors]
    }
    incr index
}
j2a_report DONE $index

shutdown
