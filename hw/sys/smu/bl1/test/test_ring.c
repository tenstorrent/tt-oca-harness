/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include <string.h>

#include "bl1_result.h"
#include "bl1_ring.h"
#include "bl1_status.h"
#include "fake_bus.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"
#include "smu_bl1_contract.h"
#include "unit.h"

// The SMC scratch bank and the ROM ring region, both as the SEP sees them.
#define SCRATCH_REGS 16u
#define SCRATCH_STRIDE (SMU_BL1_SMC_SCRATCH(1) - SMU_BL1_SMC_SCRATCH(0))
#define REGION_BYTES (SMU_BL1_RING_REGION_END - SMU_BL1_RING_REGION_START)

// The SEP ring as the SMC Boot ROM lays it out: the last ring in the region.
#define ROM_ENTRIES 512u
#define SEP_RING (SMU_BL1_RING_REGION_END - (12u + 4u * ROM_ENTRIES))

static uint32_t scratch[SCRATCH_REGS * SCRATCH_STRIDE / 4u];
static uint32_t region[REGION_BYTES / 4u];
static struct fake_region *ring_mem;

#define HEAD 0u
#define TAIL 1u
#define NUM_ENTRIES 2u
#define ENTRY(i) (3u + (i))

// A word of the ring whose header is at SMC-local address ring.
static uint32_t *ring_word(uint32_t ring, uint32_t idx) {
    return &region[(ring - SMU_BL1_RING_REGION_START) / 4u + idx];
}

static void set_scratch(uint32_t idx, uint32_t value) {
    scratch[idx * SCRATCH_STRIDE / 4u] = value;
}

// A ready ring at SMC-local address ring, published through scratch 11.
static void setup(uint32_t ring, uint32_t num_entries, uint32_t head, uint32_t tail) {
    memset(scratch, 0, sizeof scratch);
    memset(region, 0, sizeof region);
    set_scratch(SMU_BL1_SCRATCH_STATUS_TO_SEP,
                SMU_BL1_STATUS_SRAM_INIT | SMU_BL1_STATUS_BUFFER_READY);
    set_scratch(SMU_BL1_SCRATCH_STATUS_BUFFER, ring - SMU_BL1_SMC_SRAM_BASE);
    if (ring >= SMU_BL1_RING_REGION_START && ring + 12u <= SMU_BL1_RING_REGION_END &&
        ring % 4u == 0u) {
        *ring_word(ring, HEAD) = head;
        *ring_word(ring, TAIL) = tail;
        *ring_word(ring, NUM_ENTRIES) = num_entries;
    }
    fake_bus_reset();
    fake_bus_map_mem(SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(0)), scratch, sizeof scratch);
    ring_mem = fake_bus_map_mem(SMU_BL1_SEP_VIEW(SMU_BL1_RING_REGION_START), region, REGION_BYTES);
}

static void positive(void) {
    setup(SEP_RING, ROM_ENTRIES, 0, 0);
    CHECK_EQ(bl1_ring_attach(), 0u);
    bl1_ring_put(0x01020100u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(0)), 0x01020100u);
    CHECK_EQ(*ring_word(SEP_RING, HEAD), 1u);
}

// An unusable ring warns, and nothing is ever written to ring memory.
static void refused(uint32_t ring, uint32_t num_entries, uint32_t head, const char *what) {
    setup(ring, num_entries, head, 0);
    uint32_t warn = bl1_ring_attach();
    bl1_ring_put(0x01020100u);
    bl1_ring_suspend();
    bl1_ring_put(0x01020101u);
    bl1_ring_flush();
    if (warn != BL1_WARN_STATUS_RING || ring_mem->writes != 0u) {
        printf("FAIL ring %s: warning 0x%x, %u ring writes\n", what, warn, ring_mem->writes);
        unit_failures++;
    }
    unit_checks++;
}

static void bad_rings(void) {
    refused(SMU_BL1_IMAGE_WINDOW_START, 16, 0, "base in the image window");
    refused(SMU_BL1_RING_REGION_START - 4u, 16, 0, "base below the region");
    refused(SEP_RING + 2u, 16, 0, "unaligned base");
    refused(SMU_BL1_RING_REGION_END - 8u, 1, 0, "header past the region end");
    refused(SEP_RING, ROM_ENTRIES + 1u, 0, "entries past the region end");
    refused(SEP_RING, 0x40000000u, 0, "entry count that wraps the size");
    refused(SEP_RING, 0, 0, "no entries");
    refused(SEP_RING, 16, 16, "head outside the ring");

    setup(SEP_RING, ROM_ENTRIES, 0, 0);
    set_scratch(SMU_BL1_SCRATCH_STATUS_TO_SEP, SMU_BL1_STATUS_SRAM_INIT);
    CHECK_EQ(bl1_ring_attach(), BL1_WARN_STATUS_RING);
    bl1_ring_put(0x01020100u);
    CHECK_EQ(ring_mem->writes, 0u);
}

// num_entries is read once: growing it afterwards does not move the wrap point.
static void snapshot(void) {
    setup(SEP_RING, 16, 14, 5);
    CHECK_EQ(bl1_ring_attach(), 0u);
    *ring_word(SEP_RING, NUM_ENTRIES) = 400u;
    bl1_ring_put(0x01020101u);
    bl1_ring_put(0x01020102u);
    bl1_ring_put(0x01020103u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(14)), 0x01020101u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(15)), 0x01020102u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(16)), 0u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(0)), 0x01020103u);
    CHECK_EQ(*ring_word(SEP_RING, HEAD), 1u);
}

// head is kept by BL1: an SMC-side write to it does not change where the next entry goes.
static void local_head(void) {
    setup(SEP_RING, ROM_ENTRIES, 2, 0);
    CHECK_EQ(bl1_ring_attach(), 0u);
    bl1_ring_put(0x01020101u);
    *ring_word(SEP_RING, HEAD) = 9u;
    bl1_ring_put(0x01020102u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(2)), 0x01020101u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(3)), 0x01020102u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(9)), 0u);
    CHECK_EQ(*ring_word(SEP_RING, HEAD), 4u);
}

static void suspend_flush(void) {
    setup(SEP_RING, ROM_ENTRIES, 0, 0);
    CHECK_EQ(bl1_ring_attach(), 0u);
    bl1_ring_put(0x01020101u);
    unsigned before = ring_mem->writes;
    CHECK(before > 0u);

    bl1_ring_suspend();
    bl1_ring_put(0x01020102u);
    bl1_ring_put(0x01020103u);
    CHECK_EQ(ring_mem->writes, before);
    CHECK_EQ(*ring_word(SEP_RING, HEAD), 1u);

    CHECK_EQ(bl1_ring_flush(), 0u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(1)), 0x01020102u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(2)), 0x01020103u);
    CHECK_EQ(*ring_word(SEP_RING, HEAD), 3u);

    bl1_ring_put(0x01020104u);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(3)), 0x01020104u);
    CHECK_EQ(*ring_word(SEP_RING, HEAD), 4u);
}

// Entries past BL1_RING_HOLD_MAX are dropped, and the flush reports it once.
static void hold_overflow(void) {
    setup(SEP_RING, ROM_ENTRIES, 0, 0);
    CHECK_EQ(bl1_ring_attach(), 0u);
    bl1_ring_suspend();
    for (uint32_t i = 0; i < BL1_RING_HOLD_MAX + 3u; i++) bl1_ring_put(0x01020100u + i);
    CHECK_EQ(bl1_ring_flush(), BL1_WARN_STATUS_RING);
    CHECK_EQ(bl1_ring_flush(), 0u);
}

// A detached ring takes no more writes.
static void detach(void) {
    setup(SEP_RING, ROM_ENTRIES, 0, 0);
    CHECK_EQ(bl1_ring_attach(), 0u);
    CHECK(bl1_ring_attached());
    bl1_ring_suspend();
    bl1_ring_put(0x01020101u);
    unsigned before = ring_mem->writes;
    bl1_ring_detach();
    CHECK(!bl1_ring_attached());
    CHECK_EQ(bl1_ring_flush(), 0u);
    bl1_ring_put(0x01020102u);
    CHECK_EQ(ring_mem->writes, before);
}

// SEP BL1 reads RESET_CTRL to learn whether the SMC uncore is out of reset, so the status it
// posts before a CPU_CTRL access must not write the ring in SMC SRAM.
static void cpu_ctrl_post_off_ring(void) {
    static uint32_t cold[4 * 2];
    setup(SEP_RING, ROM_ENTRIES, 0, 0);
    memset(cold, 0, sizeof cold);
    fake_bus_map_mem(SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(0), cold, sizeof cold);
    CHECK_EQ(bl1_ring_attach(), 0u);
    bl1_post_cpu_ctrl(0x12345678u);
    CHECK_EQ(ring_mem->writes, 0u);
    CHECK_EQ(cold[2 * SEP_BL1_SCRATCH_DETAIL], 0x12345678u);
    CHECK_EQ(cold[2 * SEP_BL1_SCRATCH_STATUS],
             (BL1_STATUS_INFO << 24) | (BL1_FW_ID << 16) | SEP_BL1_CPU_CTRL_ACCESS);
    bl1_post(BL1_STATUS_INFO, SEP_BL1_CPU_CTRL_ACCESS);
    CHECK_EQ(*ring_word(SEP_RING, ENTRY(0)), cold[2 * SEP_BL1_SCRATCH_STATUS]);
}

void test_ring(void) {
    positive();
    bad_rings();
    snapshot();
    local_head();
    suspend_flush();
    hold_overflow();
    detach();
    cpu_ctrl_post_off_ring();
}
