/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host stand-in for the SEP eFuse shadow map, reached through the MMIO router in
// fake_mmio.c. Each word holds the 32-bit shadow value the ROM reads. LOCKS (64
// bits over the first two words) is write-one-to-set; every other word is
// read-only, so a write to it is recorded as a violation.
//
// Reads return the stored value whatever LOCKS says. A read-lock test therefore
// shows that the ROM consulted LOCKS, not what the hardware would have returned.

#ifndef FAKE_FUSES_H
#define FAKE_FUSES_H

#include <stdint.h>

#include "sep_addr.h"

#define FAKE_FUSES_WORDS (SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIZE / 4u)

typedef struct {
    uint32_t words[FAKE_FUSES_WORDS];
    // --- record --------------------------------------------------------------
    uint32_t reads;
    uint32_t lock_writes;
    uint32_t bad_writes; // writes anywhere but LOCKS, or unaligned
} fake_fuses_t;

extern fake_fuses_t g_fuses;

void fake_fuses_reset(void);

// Setters take the generated SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_*_BASE_ADDR addresses.
void fake_fuses_set_word(uint32_t addr, uint32_t value);
// Little-endian image, as the ROM's fuse_read_bytes() reads it back; len is a
// multiple of 4.
void fake_fuses_set_bytes(uint32_t addr, const uint8_t *bytes, uint32_t len);
// bit is a LOCKS bit position (SEP_EFUSE_MAP__LOCKS__*_bp), 0..63.
void fake_fuses_set_lock(unsigned bit);

int fake_fuses_owns(uint32_t addr);
uint32_t fake_fuses_read32(uint32_t addr);
void fake_fuses_write32(uint32_t addr, uint32_t value);

#endif // FAKE_FUSES_H
