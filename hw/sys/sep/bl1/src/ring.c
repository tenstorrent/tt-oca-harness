/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_ring.h"

#include "bl1_mmio.h"
#include "bl1_result.h"
#include "smu_bl1_contract.h"

// The SMC Boot ROM's ring layout: a header of head, tail and num_entries, then the entries.
#define RING_HEAD 0u
#define RING_NUM_ENTRIES 8u
#define RING_ENTRIES 12u

static struct {
    uint32_t base; // SEP view of the header; 0 when the ring is not in use
    uint32_t num_entries;
    uint32_t head;
    int suspended;
    uint32_t held[BL1_RING_HOLD_MAX];
    uint32_t num_held;
    uint32_t num_dropped;
} ring;

uint32_t bl1_ring_attach(void) {
    ring.base = 0;
    ring.num_held = 0;
    ring.num_dropped = 0;
    if ((bl1_read32(SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(SMU_BL1_SCRATCH_STATUS_TO_SEP))) &
         SMU_BL1_STATUS_BUFFER_READY) == 0u) {
        return BL1_WARN_STATUS_RING;
    }
    uint32_t local =
        SMU_BL1_SMC_SRAM_BASE +
        bl1_read32(SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(SMU_BL1_SCRATCH_STATUS_BUFFER)));
    if (local % 4u != 0u || local < SMU_BL1_RING_REGION_START ||
        local > SMU_BL1_RING_REGION_END - RING_ENTRIES) {
        return BL1_WARN_STATUS_RING;
    }
    uint32_t base = SMU_BL1_SEP_VIEW(local);
    uint32_t num_entries = bl1_read32(base + RING_NUM_ENTRIES);
    uint32_t head = bl1_read32(base + RING_HEAD);
    if (num_entries == 0u || num_entries > (SMU_BL1_RING_REGION_END - local - RING_ENTRIES) / 4u ||
        head >= num_entries) {
        return BL1_WARN_STATUS_RING;
    }
    ring.num_entries = num_entries;
    ring.head = head;
    ring.base = base;
    return 0;
}

static void write_entry(uint32_t word) {
    bl1_write32(ring.base + RING_ENTRIES + 4u * ring.head, word);
    ring.head = ring.head + 1u == ring.num_entries ? 0u : ring.head + 1u;
    bl1_write32(ring.base + RING_HEAD, ring.head);
}

void bl1_ring_put(uint32_t word) {
    if (ring.base == 0u) return;
    if (!ring.suspended) {
        write_entry(word);
    } else if (ring.num_held < BL1_RING_HOLD_MAX) {
        ring.held[ring.num_held++] = word;
    } else {
        ring.num_dropped++;
    }
}

int bl1_ring_attached(void) {
    return ring.base != 0u;
}

void bl1_ring_detach(void) {
    ring.base = 0;
    ring.num_held = 0;
}

void bl1_ring_suspend(void) {
    ring.suspended = 1;
}

uint32_t bl1_ring_flush(void) {
    ring.suspended = 0;
    if (ring.base != 0u) {
        for (uint32_t i = 0; i < ring.num_held; i++) write_entry(ring.held[i]);
    }
    ring.num_held = 0;
    const uint32_t dropped = ring.num_dropped;
    ring.num_dropped = 0;
    return dropped != 0u ? BL1_WARN_STATUS_RING : 0u;
}
