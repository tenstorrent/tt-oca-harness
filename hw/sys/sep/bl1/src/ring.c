/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_ring.h"

uint32_t bl1_ring_attach(void) {
    return 0;
}

void bl1_ring_put(uint32_t word) {
    (void)word;
}

void bl1_ring_suspend(void) {
}

void bl1_ring_flush(void) {
}
