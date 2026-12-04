/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host stand-in for the secure DMA register file, reached through the MMIO router
// in fake_mmio.c. A GO never completes: STATUS reads BUSY until an ABORT. An ABORT
// clears BUSY, as the engine does, and sets ABORTED only when abort_drains is set,
// which stands for every granted host request having had its response. STATUS
// DONE, ABORTED and ERROR are write-one-to-clear; every other register stores what
// is written.

#ifndef FAKE_DMA_H
#define FAKE_DMA_H

#include <stdint.h>

#include "sep_addr.h"

typedef struct {
    // --- script --------------------------------------------------------------
    int abort_drains; // 1 after reset

    // --- record --------------------------------------------------------------
    uint32_t go_writes;
    uint32_t abort_writes;
} fake_dma_t;

extern fake_dma_t g_dma;

void fake_dma_reset(void);

int fake_dma_owns(uint32_t addr);
uint32_t fake_dma_read32(uint32_t addr);
void fake_dma_write32(uint32_t addr, uint32_t value);

#endif // FAKE_DMA_H
