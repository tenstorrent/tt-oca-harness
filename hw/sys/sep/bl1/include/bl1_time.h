/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Time limits on the SEP's REFERENCE_COUNTER, which counts the always-on reference clock
// whatever the system clock and PLL do. A wait compares a wrap-safe delta of the counter's low
// word with its limit. A counter that stops still ends the wait once mcycle has advanced by
// the limit at the fastest SEP clock, so never before the limit.

#pragma once

#include <stdint.h>

#include "bl1_mmio.h"
#include "sep_addr.h"
#include "smu_bl1_contract.h"

#define BL1_REF_TICKS_PER_US (SMU_BL1_REF_HZ / 1000000u)
#define BL1_REF_COUNTER SEP_TOP_SEP_CPU_CTRL_REFERENCE_COUNTER_BASE_ADDR

// A limit in SEP cycles at the fastest SEP clock, which must fit a 32-bit mcycle delta.
#define BL1_MAX_CYCLES(us) ((uint64_t)(us)*BL1_REF_TICKS_PER_US * SMU_BL1_SEP_CLK_PER_REF_MAX)
_Static_assert(BL1_MAX_CYCLES(SMU_BL1_CONFIRM_TIMEOUT_US) <= UINT32_MAX &&
                   BL1_MAX_CYCLES(SMU_BL1_PARK_TIMEOUT_US) <= UINT32_MAX &&
                   BL1_MAX_CYCLES(SMU_BL1_SRAM_INIT_TIMEOUT_US) <= UINT32_MAX &&
                   BL1_MAX_CYCLES(SMU_BL1_PULSE_TIMEOUT_US) <= UINT32_MAX &&
                   BL1_MAX_CYCLES(SMU_BL1_DMA_IDLE_TIMEOUT_US) <= UINT32_MAX &&
                   BL1_MAX_CYCLES(SMU_BL1_CSRNG_TIMEOUT_US) <= UINT32_MAX,
               "every limit fits a 32-bit mcycle delta at the fastest SEP clock");

struct bl1_deadline {
    uint32_t ref;
    uint32_t cycle;
    uint32_t ticks;
};

#ifdef BL1_HOST_TEST
uint32_t bl1_mcycle(void);
#else
static inline uint32_t bl1_mcycle(void) {
    uint32_t v;
    __asm__ volatile("csrr %0, mcycle" : "=r"(v));
    return v;
}
#endif

static inline struct bl1_deadline bl1_deadline_us(uint32_t us) {
    return (struct bl1_deadline){
        .ref = bl1_read32(BL1_REF_COUNTER),
        .cycle = bl1_mcycle(),
        .ticks = us * BL1_REF_TICKS_PER_US,
    };
}

static inline int bl1_expired(const struct bl1_deadline *d) {
    return bl1_read32(BL1_REF_COUNTER) - d->ref >= d->ticks ||
           bl1_mcycle() - d->cycle >= d->ticks * SMU_BL1_SEP_CLK_PER_REF_MAX;
}
