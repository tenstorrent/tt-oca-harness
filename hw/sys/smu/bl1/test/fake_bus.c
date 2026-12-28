/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_bus.h"

#include "bl1_mmio.h"
#include "bl1_time.h"
#include "unit.h"

#define FAKE_BUS_REGIONS 8u

static struct fake_region regions[FAKE_BUS_REGIONS];
static unsigned num_regions;

void fake_bus_reset(void) {
    num_regions = 0;
}

struct fake_region *fake_bus_map(uint32_t base, uint32_t size,
                                 uint32_t (*read)(void *ctx, uint32_t off),
                                 void (*write)(void *ctx, uint32_t off, uint32_t value),
                                 void *ctx) {
    if (num_regions == FAKE_BUS_REGIONS) {
        printf("FAIL fake bus: too many regions\n");
        unit_failures++;
        return &regions[0];
    }
    regions[num_regions] =
        (struct fake_region){.base = base, .size = size, .read = read, .write = write, .ctx = ctx};
    return &regions[num_regions++];
}

static uint32_t mem_read(void *ctx, uint32_t off) {
    return ((uint32_t *)ctx)[off / 4u];
}

static void mem_write(void *ctx, uint32_t off, uint32_t value) {
    ((uint32_t *)ctx)[off / 4u] = value;
}

struct fake_region *fake_bus_map_mem(uint32_t base, uint32_t *words, uint32_t size) {
    return fake_bus_map(base, size, mem_read, mem_write, words);
}

static struct fake_region *find(uint32_t addr, const char *op) {
    if (addr % 4u == 0u) {
        for (unsigned i = 0; i < num_regions; i++) {
            struct fake_region *r = &regions[i];
            if (addr >= r->base && addr - r->base <= r->size - 4u) return r;
        }
    }
    printf("FAIL fake bus: %s of unmapped or unaligned address 0x%08x\n", op, addr);
    unit_failures++;
    return NULL;
}

uint32_t bl1_read32(uint32_t addr) {
    struct fake_region *r = find(addr, "read");
    return r ? r->read(r->ctx, addr - r->base) : 0u;
}

void bl1_write32(uint32_t addr, uint32_t value) {
    struct fake_region *r = find(addr, "write");
    if (r) {
        r->writes++;
        r->write(r->ctx, addr - r->base, value);
    }
}

#define CLOCK_STEP_US 10u

static uint32_t clock_read(void *ctx, uint32_t off) {
    (void)off;
    uint32_t *now = ctx;
    *now += CLOCK_STEP_US * BL1_REF_TICKS_PER_US;
    return *now;
}

static void clock_write(void *ctx, uint32_t off, uint32_t value) {
    (void)ctx;
    (void)off;
    (void)value;
}

static uint32_t ref_now;

void fake_bus_map_clock(void) {
    fake_bus_map(BL1_REF_COUNTER, 4u, clock_read, clock_write, &ref_now);
}

uint32_t bl1_mcycle(void) {
    static uint32_t cycle;
    cycle += CLOCK_STEP_US * BL1_REF_TICKS_PER_US * SMU_BL1_SEP_CLK_PER_REF_MAX;
    return cycle;
}
