/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_dma_guard.h"

bl1_result_t bl1_dma_to_image_window(uint32_t dst, uint32_t src, uint32_t len) {
    (void)dst;
    (void)src;
    (void)len;
    return BL1_OK;
}
