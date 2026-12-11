/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_dma.h"

#include <string.h>

#include "secure_dma.h"

#define DMA_BASE SEP_TOP_SECURE_DMA_BASE_ADDR
#define DMA_WORDS (SEP_TOP_SECURE_DMA_SIZE / 4u)
#define STATUS_W1C \
    (SECURE_DMA__STATUS__DONE_bm | SECURE_DMA__STATUS__ABORTED_bm | SECURE_DMA__STATUS__ERROR_bm)

fake_dma_t g_dma;

static uint32_t s_regs[DMA_WORDS];

void fake_dma_reset(void) {
    memset(&g_dma, 0, sizeof(g_dma));
    memset(s_regs, 0, sizeof(s_regs));
    g_dma.abort_drains = 1;
}

int fake_dma_owns(uint32_t addr) {
    return addr >= DMA_BASE && addr < DMA_BASE + SEP_TOP_SECURE_DMA_SIZE;
}

static uint32_t *status_reg(void) {
    return &s_regs[(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR - DMA_BASE) / 4u];
}

uint32_t fake_dma_read32(uint32_t addr) {
    return (addr & 3u) == 0u ? s_regs[(addr - DMA_BASE) / 4u] : 0u;
}

void fake_dma_write32(uint32_t addr, uint32_t value) {
    if ((addr & 3u) != 0u) {
        return;
    }
    uint32_t *status = status_reg();
    if (addr == SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR) {
        *status &= ~(value & STATUS_W1C);
        return;
    }
    if (addr == SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR) {
        if ((value & SECURE_DMA__CONTROL__ABORT_bm) != 0u) {
            ++g_dma.abort_writes;
            *status &= ~SECURE_DMA__STATUS__BUSY_bm;
            if (g_dma.abort_drains) {
                *status |= SECURE_DMA__STATUS__ABORTED_bm;
                s_regs[(addr - DMA_BASE) / 4u] &= ~SECURE_DMA__CONTROL__GO_bm;
            }
            return;
        }
        if ((value & SECURE_DMA__CONTROL__GO_bm) != 0u) {
            ++g_dma.go_writes;
            *status |= SECURE_DMA__STATUS__BUSY_bm;
        }
    }
    s_regs[(addr - DMA_BASE) / 4u] = value;
}
