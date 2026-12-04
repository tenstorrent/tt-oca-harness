/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include <stddef.h>
#include <string.h>

#include "bl1_dma_guard.h"
#include "sep_bl1_status.h"
#include "smu_bl1_contract.h"
#include "unit.h"

#define WIN SMU_BL1_SEP_VIEW(SMU_BL1_IMAGE_WINDOW_START)
#define WIN_END SMU_BL1_SEP_VIEW(SMU_BL1_IMAGE_WINDOW_END)
#define SRC 0x10002000u

static struct {
    unsigned calls;
    uint32_t dest, src;
    size_t len;
    uint32_t result;
} dma;

uint32_t sep_dma_copy(uint32_t dest, uint32_t src, size_t len);

uint32_t sep_dma_copy(uint32_t dest, uint32_t src, size_t len) {
    dma.calls++;
    dma.dest = dest;
    dma.src = src;
    dma.len = len;
    return dma.result;
}

static bl1_result_t copy(uint32_t dst, uint32_t len) {
    memset(&dma, 0, sizeof dma);
    return bl1_dma_to_image_window(dst, SRC, len);
}

static void passed_through(uint32_t dst, uint32_t len) {
    CHECK_EQ(copy(dst, len), BL1_OK);
    CHECK_EQ(dma.calls, 1u);
    CHECK_EQ(dma.dest, dst);
    CHECK_EQ(dma.src, SRC);
    CHECK_EQ(dma.len, len);
}

static void refused(uint32_t dst, uint32_t len) {
    CHECK_EQ(copy(dst, len), SEP_BL1_ERR_STAGE_COPY);
    CHECK_EQ(dma.calls, 0u);
}

void test_dma_guard(void) {
    passed_through(WIN, 1024);
    passed_through(WIN_END - 8u, 8);
    passed_through(WIN, WIN_END - WIN);

    refused(WIN - 4u, 8);
    refused(WIN - 4u, 4);
    refused(WIN_END - 8u, 16);
    refused(WIN_END, 4);
    refused(WIN, 0);
    refused(0xFFFFFFF0u, 0x20u);
    refused(WIN, 0xFFFFFFFCu);
    refused(SMU_BL1_IMAGE_WINDOW_START, 1024);

    // A transfer the engine fails is a copy failure too.
    memset(&dma, 0, sizeof dma);
    dma.result = 0x00020002u;
    CHECK_EQ(bl1_dma_to_image_window(WIN, SRC, 1024), SEP_BL1_ERR_STAGE_COPY);
    CHECK_EQ(dma.calls, 1u);
}
