# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# One OpenOCD session on one JTAG2AXI bridge: init examines the target, DTMCS
# is read with irscan and drscan, and each access of J2A_PLAN runs through the
# System Bus Access procedures. Every result is a log line that starts with
# J2A_OCD, for the bench to judge. The caller sets J2A_PLAN, J2A_DTMCS_IR and
# J2A_TIMEOUT_S, a wall-clock bound on each Debug Module poll.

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

set index 0
foreach access $J2A_PLAN {
    lassign $access kind addr_hi addr_lo size data_hi data_lo
    if { $kind eq "write" } {
        lassign [j2a_sba_write $addr_hi $addr_lo $size $data_hi $data_lo] sbcs polls
        j2a_report WRITE $index $sbcs $polls
    } else {
        lassign [j2a_sba_read $addr_hi $addr_lo $size] sbcs polls data_lo data_hi
        j2a_report READ $index $sbcs $polls $data_hi $data_lo
    }
    incr index
}
j2a_report DONE $index

shutdown
