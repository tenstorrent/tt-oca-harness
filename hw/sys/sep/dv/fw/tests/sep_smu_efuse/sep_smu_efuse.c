/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

/*
 * sep_smu_efuse - SMU-level SEP eFuse CSR sanity test.
 *
 * Writes eFuse control and shim registers with values that start no read or
 * program, and checks that each reads back. The shim register is written with
 * six patterns that differ from its reset value and then with the reset value.
 */

#include <stdint.h>

#include "och_sep_common.h"
#include "sep.h"
#include "sep_outbound_filter.h"

static int rw_check32(uint32_t addr, uint32_t value) {
    WRITE_REG(addr, value);
    return (READ_REG(addr) == value) ? 0 : -1;
}

#ifndef SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_EFUSE_TIMING_CTRL_7_BASE_ADDR
/*
 * integration/rdl/sep/efuse_shim_ctrl.rdl: EFUSE_BANK_INIT_TIME.init_time is
 * bits [31:0], sw = rw, reset 0x20. Each pattern differs from the reset value
 * and from the pattern before it, every bit is written at 0 and at 1, and no
 * two bit positions carry the same six values. The only compare is a read-back
 * of the value written. It fails on a write that does not land, a bit stuck at
 * 0 or 1, an AND or OR short between two bits, and an exchange of two bits or
 * a byte-lane swap on the write path alone or the read path alone. It does not
 * fail on an exchange or lane swap that is the same on both paths, a read that
 * returns the last bus write data, an alias of the address onto another 32-bit
 * read-write register, or a byte-strobe fault (the accesses are 32 bits wide),
 * and it says nothing about the value the shim hardware consumes. The reset
 * value is written back last and read back: the field is the wait before a
 * sense.
 */
#define SHIM_INIT_TIME_RESET 0x00000020u

static const uint32_t shim_init_time_patterns[] = {
    0x55555555u, 0xAAAAAAAAu, 0xCCCCCCCCu, 0xF0F0F0F0u, 0xFF00FF00u, 0xFFFF0000u,
};

static int shim_init_time_check(void) {
    const uint32_t addr = SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_EFUSE_BANK_INIT_TIME_BASE_ADDR;
    const unsigned count = sizeof(shim_init_time_patterns) / sizeof(shim_init_time_patterns[0]);

    for (unsigned i = 0; i < count; i++) {
        if (rw_check32(addr, shim_init_time_patterns[i]) != 0) return -1;
    }
    return rw_check32(addr, SHIM_INIT_TIME_RESET);
}
#endif

static int run_efuse_reg_sequence(void) {
    if (rw_check32(SEP_TOP_SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_READ_ADDR_BASE_ADDR,
                   0x00001234u) != 0)
        return -1;
    if (rw_check32(SEP_TOP_SEP_EFUSE_WRAP_EFUSE_INTERFACE_CTRL_EFUSE_PROGRAM_ADDR_BASE_ADDR,
                   0x00000001u) != 0)
        return -2;
#ifdef SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_EFUSE_TIMING_CTRL_7_BASE_ADDR
    /* This check proves only that the external eFuse shim CSR path is read/writable. */
    if (rw_check32(SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_EFUSE_TIMING_CTRL_7_BASE_ADDR,
                   0x0000ABCDu) != 0)
        return -3;
    if (rw_check32(SEP_TOP_SEP_EXTERNAL_EFUSE_SHIM_CTRL_EFUSE_TIMING_CTRL_8_BASE_ADDR,
                   0x00000020u) != 0)
        return -4;
#else
    if (shim_init_time_check() != 0) return -3;
#endif

    /* The token map read only has to complete; its value is not checked. */
    (void)READ_REG(SEP_TOP_SEP_EFUSE_WRAP_EFUSE_MMR_TOKEN_EOP_BASE_ADDR);
    return 0;
}

__attribute__((used, noinline, noreturn)) void smu_sep_efuse_pass_loop(void) {
    while (1) {
        __asm__ volatile("wfi");
    }
}

__attribute__((used, noinline, noreturn)) void smu_sep_efuse_fail_loop(void) {
    while (1) {
        __asm__ volatile("wfi");
    }
}

int main(void) {
    sep_outbound_filter_init();
    if (run_efuse_reg_sequence() == 0) {
        smu_sep_efuse_pass_loop();
    } else {
        smu_sep_efuse_fail_loop();
    }
}
