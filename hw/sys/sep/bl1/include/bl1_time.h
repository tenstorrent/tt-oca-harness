/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Time limits on the SEP cycle counter. A wait compares a wrap-safe 32-bit mcycle delta with
// its limit; it also counts its own polls, each at least one cycle, so a counter that does not
// advance still ends the wait no earlier than the limit would.

#pragma once

#include <stdint.h>

#include "smu_bl1_contract.h"

#define BL1_TICKS_PER_US (SMU_BL1_SEP_CORE_HZ / 1000000u)

struct bl1_deadline {
    uint32_t start;
    uint32_t ticks;
    uint32_t polls;
};

static inline uint32_t bl1_mcycle(void) {
    uint32_t v;
    __asm__ volatile("csrr %0, mcycle" : "=r"(v));
    return v;
}

static inline struct bl1_deadline bl1_deadline_us(uint32_t us) {
    return (struct bl1_deadline){.start = bl1_mcycle(), .ticks = us * BL1_TICKS_PER_US};
}

static inline int bl1_expired(struct bl1_deadline *d) {
    return bl1_mcycle() - d->start >= d->ticks || ++d->polls >= d->ticks;
}
