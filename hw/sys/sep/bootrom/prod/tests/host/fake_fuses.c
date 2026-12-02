/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_fuses.h"

#include <assert.h>
#include <string.h>

#define FUSES_BASE SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_BASE_ADDR
#define LOCKS_WORDS 2u

fake_fuses_t g_fuses;

void fake_fuses_reset(void) {
    memset(&g_fuses, 0, sizeof(g_fuses));
}

int fake_fuses_owns(uint32_t addr) {
    return addr >= FUSES_BASE && addr < FUSES_BASE + SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIZE;
}

static uint32_t word_index(uint32_t addr) {
    assert(fake_fuses_owns(addr) && (addr & 3u) == 0u);
    return (addr - FUSES_BASE) / 4u;
}

void fake_fuses_set_word(uint32_t addr, uint32_t value) {
    g_fuses.words[word_index(addr)] = value;
}

void fake_fuses_set_bytes(uint32_t addr, const uint8_t *bytes, uint32_t len) {
    assert(len % 4u == 0u);
    for (uint32_t i = 0; i < len; i += 4u) {
        fake_fuses_set_word(addr + i, (uint32_t)bytes[i] | ((uint32_t)bytes[i + 1u] << 8) |
                                          ((uint32_t)bytes[i + 2u] << 16) |
                                          ((uint32_t)bytes[i + 3u] << 24));
    }
}

void fake_fuses_set_lock(unsigned bit) {
    assert(bit < 32u * LOCKS_WORDS);
    const uint32_t locks = word_index(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR);
    g_fuses.words[locks + bit / 32u] |= 1u << (bit % 32u);
}

uint32_t fake_fuses_read32(uint32_t addr) {
    ++g_fuses.reads;
    return (addr & 3u) == 0u ? g_fuses.words[(addr - FUSES_BASE) / 4u] : 0u;
}

void fake_fuses_write32(uint32_t addr, uint32_t value) {
    const uint32_t index = (addr - FUSES_BASE) / 4u;
    if ((addr & 3u) != 0u || index >= LOCKS_WORDS) {
        ++g_fuses.bad_writes;
        return;
    }
    ++g_fuses.lock_writes;
    g_fuses.words[index] |= value;
}
