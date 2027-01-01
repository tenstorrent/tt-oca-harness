# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

# System Bus Access of a JTAG2AXI bridge over riscv dmi_write and riscv
# dmi_read, for a target OpenOCD cannot examine. The caller sets
# J2A_ADDR_WIDTH and J2A_SBA_POLLS. Addresses and data are passed as 32-bit
# halves. Each access returns once sbbusy reads 0, so the next one never
# meets an access in progress, with the sbcs value and the number of sbcs
# reads that took.
#
# j2a_sba_write, j2a_sba_read, j2a_sba_load and j2a_sba_verify raise a Tcl error
# if sberror is not 0 or sbbusyerror is 1. A script that catches the error calls
# j2a_sba_clear_errors before the next access.

# sbbusyerror and the three sberror bits. Each clears when 1 is written to it.
set J2A_SBCS_ERRORS [expr { (1 << 22) | (7 << 12) }]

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

proc j2a_sba_has_error { sbcs } {
    return [expr { ($sbcs & $::J2A_SBCS_ERRORS) != 0 }]
}

# Returns result, whose first element is an sbcs value. If that value holds an
# error, raises a Tcl error with the error code J2A_SBA followed by result.
proc j2a_sba_require_no_error { result } {
    set sbcs [lindex $result 0]
    if { [j2a_sba_has_error $sbcs] } {
        set sberror [expr { ($sbcs >> 12) & 7 }]
        set sbbusyerror [expr { ($sbcs >> 22) & 1 }]
        return -code error -errorcode [list J2A_SBA {*}$result] \
            "System Bus Access failed: sberror $sberror, sbbusyerror $sbbusyerror, sbcs $sbcs"
    }
    return $result
}

# The bridge starts no access while sberror is not 0. Returns sbcs after the
# clear.
proc j2a_sba_clear_errors { } {
    riscv dmi_write 0x38 $::J2A_SBCS_ERRORS
    return [j2a_dmi_read 0x38]
}

# sbaddress1 before sbaddress0, whose write starts a read under sbreadonaddr.
proc j2a_sba_address { addr_hi addr_lo } {
    if { $::J2A_ADDR_WIDTH > 32 } {
        riscv dmi_write 0x3a $addr_hi
    }
    riscv dmi_write 0x39 $addr_lo
}

# sbdata1 before sbdata0, whose write starts the access.
proc j2a_sba_write_data { size data_hi data_lo } {
    if { $size == 3 } {
        riscv dmi_write 0x3d $data_hi
    }
    riscv dmi_write 0x3c $data_lo
}

# sbdata1 before sbdata0, whose read starts the next access under
# sbreadondata. Returns the high and low data words.
proc j2a_sba_read_data { size } {
    set data_hi 0x0
    if { $size == 3 } {
        set data_hi [j2a_dmi_read 0x3d]
    }
    set data_lo [j2a_dmi_read 0x3c]
    return [list $data_hi $data_lo]
}

proc j2a_sba_write { addr_hi addr_lo size data_hi data_lo } {
    riscv dmi_write 0x38 [expr { $size << 17 }]
    j2a_sba_address $addr_hi $addr_lo
    j2a_sba_write_data $size $data_hi $data_lo
    return [j2a_sba_require_no_error [j2a_sba_wait]]
}

# Returns sbcs after the read, the sbcs reads it took, and the high and low
# data words.
proc j2a_sba_read { addr_hi addr_lo size } {
    riscv dmi_write 0x38 [expr { (1 << 20) | ($size << 17) }]
    j2a_sba_address $addr_hi $addr_lo
    return [j2a_sba_require_no_error [concat [j2a_sba_wait] [j2a_sba_read_data $size]]]
}

# Block write under sbautoincrement. words holds a high and a low data word for
# each element. Stops at the first element that ends with an error, because the
# bridge starts no access after it. Returns the last sbcs value and the number
# of elements written.
proc j2a_sba_load { addr_hi addr_lo size words } {
    riscv dmi_write 0x38 [expr { ($size << 17) | (1 << 16) }]
    j2a_sba_address $addr_hi $addr_lo
    set written 0
    foreach { data_hi data_lo } $words {
        j2a_sba_write_data $size $data_hi $data_lo
        set sbcs [lindex [j2a_sba_wait] 0]
        if { [j2a_sba_has_error $sbcs] } {
            break
        }
        incr written
    }
    return [j2a_sba_require_no_error [list $sbcs $written]]
}

# Block read under sbreadonaddr, sbreadondata and sbautoincrement, compared with
# words. The compare takes all bits of sbdata0, so size is 2 or 3. Stops at the
# first element that ends with an error. Returns the last sbcs value, the number
# of elements that match, and sbaddress0 after the block.
proc j2a_sba_verify { addr_hi addr_lo size words } {
    set single_read [expr { (1 << 20) | ($size << 17) | (1 << 16) }]
    set block_read [expr { $single_read | (1 << 15) }]
    set remaining [expr { [llength $words] / 2 }]
    riscv dmi_write 0x38 [expr { $remaining > 1 ? $block_read : $single_read }]
    j2a_sba_address $addr_hi $addr_lo
    set matching 0
    foreach { expected_hi expected_lo } $words {
        set sbcs [lindex [j2a_sba_wait] 0]
        if { [j2a_sba_has_error $sbcs] } {
            break
        }
        incr remaining -1
        # The read of the last element must not start an access beyond the block.
        if { $remaining == 0 } {
            riscv dmi_write 0x38 $single_read
        }
        lassign [j2a_sba_read_data $size] data_hi data_lo
        if { $data_hi == $expected_hi && $data_lo == $expected_lo } {
            incr matching
        }
    }
    return [j2a_sba_require_no_error [list $sbcs $matching [j2a_dmi_read 0x39]]]
}
