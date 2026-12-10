# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# System Bus Access of a JTAG2AXI bridge over riscv dmi_write and riscv
# dmi_read, for a target OpenOCD cannot examine. The caller sets
# J2A_ADDR_WIDTH and J2A_SBA_POLLS. Addresses and data are passed as 32-bit
# halves. Each access returns once sbbusy reads 0, so the next one never
# meets an access in progress, with the sbcs value and the number of sbcs
# reads that took.

# riscv dmi_read ends its value with a newline.
proc j2a_dmi_read { address } {
    return [string trim [riscv dmi_read $address]]
}

proc j2a_sba_wait { } {
    for { set poll 0 } { $poll < $::J2A_SBA_POLLS } { incr poll } {
        set sbcs [j2a_dmi_read 0x38]
        if { ($sbcs & (1 << 21)) == 0 } {
            return [list $sbcs [expr { $poll + 1 }]]
        }
    }
    error "sbbusy still 1 after $::J2A_SBA_POLLS sbcs reads"
}

# sbaddress1 before sbaddress0, whose write starts a read under sbreadonaddr.
proc j2a_sba_address { addr_hi addr_lo } {
    if { $::J2A_ADDR_WIDTH > 32 } {
        riscv dmi_write 0x3a $addr_hi
    }
    riscv dmi_write 0x39 $addr_lo
}

proc j2a_sba_write { addr_hi addr_lo size data_hi data_lo } {
    riscv dmi_write 0x38 [expr { $size << 17 }]
    j2a_sba_address $addr_hi $addr_lo
    if { $size == 3 } {
        riscv dmi_write 0x3d $data_hi
    }
    riscv dmi_write 0x3c $data_lo
    return [j2a_sba_wait]
}

# Returns sbcs after the read, the sbcs reads it took, and the low and high
# data words.
proc j2a_sba_read { addr_hi addr_lo size } {
    riscv dmi_write 0x38 [expr { (1 << 20) | ($size << 17) }]
    j2a_sba_address $addr_hi $addr_lo
    lassign [j2a_sba_wait] sbcs polls
    set data_lo [j2a_dmi_read 0x3c]
    set data_hi 0x0
    if { $size == 3 } {
        set data_hi [j2a_dmi_read 0x3d]
    }
    return [list $sbcs $polls $data_lo $data_hi]
}
