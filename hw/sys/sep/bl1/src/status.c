/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_status.h"

#include "bl1_mmio.h"
#include "bl1_ring.h"
#include "bl1_state.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"
#include "status_ring.h"

#define COLD_SCRATCH(idx) SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(idx)

static uint32_t post_scratch(uint32_t type, uint32_t value) {
    const uint32_t word = (type << 24) | (BL1_FW_ID << 16) | (value & 0xFFFFu);
    bl1_write32(COLD_SCRATCH(SEP_BL1_SCRATCH_STATUS), word);
    return word;
}

void bl1_post(uint32_t type, uint32_t value) {
    bl1_ring_put(post_scratch(type, value));
}

// The reused SEP ROM drivers report through the ROM's ring writer; in BL1 that is BL1's ring.
void status_ring_buffer_insert(uint32_t value) {
    bl1_ring_put(value);
}

void bl1_post_detail(uint32_t detail) {
    bl1_write32(COLD_SCRATCH(SEP_BL1_SCRATCH_DETAIL), detail);
}

void bl1_verdict(uint32_t code) {
    bl1_write32(COLD_SCRATCH(SEP_BL1_SCRATCH_VERDICT), code);
}

void bl1_step(uint32_t value) {
    get_bl1_state()->step = BL1_STEP_TOKEN(value);
    bl1_post(BL1_STATUS_INFO, value);
}

uint32_t bl1_last_step(void) {
    const uint32_t token = get_bl1_state()->step;
    return token == BL1_STEP_TOKEN(token >> 16) ? token >> 16 : 0u;
}

// Not on the ring: CPU_CTRL is how SEP BL1 checks the SMC uncore, and a ring write to SMC SRAM
// with the uncore in reset can stall.
void bl1_post_cpu_ctrl(uint32_t reg) {
    bl1_post_detail(reg);
    (void)post_scratch(BL1_STATUS_INFO, SEP_BL1_CPU_CTRL_ACCESS);
}

#ifdef DEBUG
// The virtual console protocol of rom_virt_console.h: ASCII opcode 0, up to three characters
// in bits [31:8]. A word equal to the last one is not a new write to the decoder, so bit 0,
// which the opcode field leaves free, is toggled.
static uint32_t g_console_last;

static void console_word(uint32_t word) {
    if (word == g_console_last) word ^= 1u;
    bl1_write32(COLD_SCRATCH(SEP_BL1_SCRATCH_CONSOLE), word);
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

static char hex_digit(uint32_t nib) {
    return (char)(nib < 10u ? '0' + nib : 'a' + nib - 10u);
}

void bl1_puthex32(uint32_t value) {
    char buf[11] = {'0', 'x'};
    for (unsigned i = 0; i < 8u; ++i) buf[2 + i] = hex_digit((value >> (28u - 4u * i)) & 0xFu);
    buf[10] = '\0';
    bl1_puts(buf);
}

void bl1_puthex_bytes(const uint8_t *bytes, uint32_t len) {
    char buf[3] = {0};
    for (uint32_t i = 0; i < len; ++i) {
        buf[0] = hex_digit(bytes[i] >> 4);
        buf[1] = hex_digit(bytes[i] & 0xFu);
        bl1_puts(buf);
    }
}
#endif
