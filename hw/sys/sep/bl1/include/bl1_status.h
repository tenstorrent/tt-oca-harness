/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SEP BL1 reporting on the SEP cold scratch registers: status words under firmware ID 0x02,
// the error detail word, the final verdict, and, in debug builds only, the virtual console.
// Every status word except CPU_CTRL_ACCESS also goes to the SEP status ring once
// bl1_ring_attach() has accepted it.

#pragma once

#include <stdint.h>

#define BL1_STATUS_INFO 0x01u
#define BL1_STATUS_WARN 0x08u
#define BL1_STATUS_ERROR 0x0Fu
#define BL1_FW_ID 0x02u

// bl1_state.step holds a step's status value and its complement, so neither a cleared nor a
// flipped word names a step.
#define BL1_STEP_TOKEN(value) ((((uint32_t)(value)) << 16) | (~(uint32_t)(value)&0xFFFFu))

void bl1_post(uint32_t type, uint32_t value);
void bl1_post_detail(uint32_t detail);
void bl1_verdict(uint32_t code);

// Records value as the last completed step, then posts it.
void bl1_step(uint32_t value);

// The status value bl1_state.step names, or 0 when the token is not well formed.
uint32_t bl1_last_step(void);

// Posted to cold scratch only, before an access to SMC CPU_CTRL, with the register's SEP-view
// address as detail, so an access that never completes can be attributed.
void bl1_post_cpu_ctrl(uint32_t reg);

#ifdef DEBUG
void bl1_puts(const char *s);
void bl1_puthex32(uint32_t value);
void bl1_puthex_bytes(const uint8_t *bytes, uint32_t len);
#else
static inline void bl1_puts(const char *s) {
    (void)s;
}
static inline void bl1_puthex32(uint32_t value) {
    (void)value;
}
static inline void bl1_puthex_bytes(const uint8_t *bytes, uint32_t len) {
    (void)bytes;
    (void)len;
}
#endif
