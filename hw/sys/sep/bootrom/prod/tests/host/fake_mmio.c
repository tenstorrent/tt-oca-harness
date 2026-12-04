/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Routes mock/rom_mmio.h's 32-bit accesses to the fake that owns the address.
// Everything outside the eFuse map and the secure DMA goes to the Adams Bridge
// fake, which records any address outside its own aperture as out of window.

#include "fake_abr.h"
#include "fake_dma.h"
#include "fake_fuses.h"

uint32_t fake_mmio_read32(uint32_t addr) {
    if (fake_fuses_owns(addr)) {
        return fake_fuses_read32(addr);
    }
    if (fake_dma_owns(addr)) {
        return fake_dma_read32(addr);
    }
    return fake_abr_read32(addr);
}

void fake_mmio_write32(uint32_t addr, uint32_t value) {
    if (fake_fuses_owns(addr)) {
        fake_fuses_write32(addr, value);
    } else if (fake_dma_owns(addr)) {
        fake_dma_write32(addr, value);
    } else {
        fake_abr_write32(addr, value);
    }
}
