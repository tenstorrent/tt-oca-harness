/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// The host side of bl1_mmio.h: 32-bit accesses dispatched to the regions a test maps. An
// access outside every mapped region is a test failure.

#pragma once

#include <stdint.h>

struct fake_region {
    uint32_t base;
    uint32_t size;
    uint32_t (*read)(void *ctx, uint32_t off);
    void (*write)(void *ctx, uint32_t off, uint32_t value);
    void *ctx;
    unsigned writes;
};

// Unmaps every region.
void fake_bus_reset(void);

struct fake_region *fake_bus_map(uint32_t base, uint32_t size,
                                 uint32_t (*read)(void *ctx, uint32_t off),
                                 void (*write)(void *ctx, uint32_t off, uint32_t value), void *ctx);

// Maps plain word memory.
struct fake_region *fake_bus_map_mem(uint32_t base, uint32_t *words, uint32_t size);
