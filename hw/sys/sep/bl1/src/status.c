/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_status.h"

#include "sep_addr.h"
#include "sep_bl1_status.h"

#define COLD_SCRATCH(idx) \
    ((volatile uint32_t *)(uintptr_t)SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(idx))

void bl1_post(uint32_t type, uint32_t value) {
    *COLD_SCRATCH(SEP_BL1_SCRATCH_STATUS) = (type << 24) | (BL1_FW_ID << 16) | (value & 0xFFFFu);
}

void bl1_post_detail(uint32_t detail) {
    *COLD_SCRATCH(SEP_BL1_SCRATCH_DETAIL) = detail;
}

void bl1_verdict(uint32_t code) {
    *COLD_SCRATCH(SEP_BL1_SCRATCH_VERDICT) = code;
}

#ifdef DEBUG
// The virtual console protocol of rom_virt_console.h: ASCII opcode 0, up to three characters
// in bits [31:8]. A word equal to the last one is not a new write to the decoder, so bit 0,
// which the opcode field leaves free, is toggled.
static uint32_t g_console_last;

static void console_word(uint32_t word) {
    if (word == g_console_last) word ^= 1u;
    *COLD_SCRATCH(SEP_BL1_SCRATCH_CONSOLE) = word;
    g_console_last = word;
}

void bl1_puts(const char *s) {
    uint32_t word = 0;
    unsigned lane = 1;
    while (*s) {
        word |= (uint32_t)(uint8_t)*s++ << (8u * lane++);
        if (lane == 4u) {
            console_word(word);
            word = 0;
            lane = 1;
        }
    }
    if (lane != 1u) console_word(word);
}

void bl1_puthex32(uint32_t value) {
    char buf[11] = {'0', 'x'};
    for (unsigned i = 0; i < 8u; ++i) {
        const uint32_t nib = (value >> (28u - 4u * i)) & 0xFu;
        buf[2 + i] = (char)(nib < 10u ? '0' + nib : 'a' + nib - 10u);
    }
    buf[10] = '\0';
    bl1_puts(buf);
}
#endif
