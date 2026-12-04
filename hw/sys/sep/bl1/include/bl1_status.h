/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SEP BL1 reporting on the SEP cold scratch registers: status words under firmware ID 0x02,
// the error detail word, the final verdict, and, in debug builds only, the virtual console.

#pragma once

#include <stdint.h>

#define BL1_STATUS_INFO 0x01u
#define BL1_STATUS_WARN 0x08u
#define BL1_STATUS_ERROR 0x0Fu
#define BL1_FW_ID 0x02u

void bl1_post(uint32_t type, uint32_t value);
void bl1_post_detail(uint32_t detail);
void bl1_verdict(uint32_t code);

#ifdef DEBUG
void bl1_puts(const char *s);
void bl1_puthex32(uint32_t value);
#else
static inline void bl1_puts(const char *s) {
    (void)s;
}
static inline void bl1_puthex32(uint32_t value) {
    (void)value;
}
#endif
