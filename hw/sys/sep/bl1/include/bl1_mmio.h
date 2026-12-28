/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// 32-bit register and SMC SRAM access for the SEP BL1 drivers. Host tests build with
// BL1_HOST_TEST and supply both functions, so the drivers run against fake register maps.

#pragma once

#include <stdint.h>

#ifdef BL1_HOST_TEST
uint32_t bl1_read32(uint32_t addr);
void bl1_write32(uint32_t addr, uint32_t value);
#else
static inline uint32_t bl1_read32(uint32_t addr) {
    return *(volatile uint32_t *)(uintptr_t)addr;
}

static inline void bl1_write32(uint32_t addr, uint32_t value) {
    *(volatile uint32_t *)(uintptr_t)addr = value;
}
#endif
