/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_dma_guard.h"

#include "sep_bl1_status.h"
#include "sep_dma.h"
#include "smu_bl1_contract.h"

#define WINDOW_START SMU_BL1_SEP_VIEW(SMU_BL1_IMAGE_WINDOW_START)
#define WINDOW_END SMU_BL1_SEP_VIEW(SMU_BL1_IMAGE_WINDOW_END)

bl1_result_t bl1_dma_to_image_window(uint32_t dst, uint32_t src, uint32_t len) {
    if (len == 0u || dst < WINDOW_START || dst >= WINDOW_END || len > WINDOW_END - dst) {
        return SEP_BL1_ERR_STAGE_COPY;
    }
    return sep_dma_copy(dst, src, len) == 0u ? BL1_OK : SEP_BL1_ERR_STAGE_COPY;
}
