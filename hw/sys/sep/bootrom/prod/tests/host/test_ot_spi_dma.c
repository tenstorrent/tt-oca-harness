/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host tests for the abort in the OpenTitan SPI driver's DMA-streamed flash read,
// against fake_dma.c. The DMA never completes a transfer, so every read attempt
// ends in the driver's teardown, which aborts the engine.

#include <stdint.h>

#include "errors.h"
#include "fake_abr.h"
#include "fake_dma.h"
#include "fake_fuses.h"
#include "fake_halt.h"
#include "secure_dma.h"
#include "sep_addr.h"
#include "sep_ot_spi.h"
#include "unit_helpers.h"

int g_unit_total;
int g_unit_failed;
int g_unit_case_failed;

#define READ_DST SEP_TOP_SEP_SRAM_BASE_ADDR
#define READ_LEN 256u

static volatile uint32_t s_rc;

void test_fixture_reset(void) {
    fake_abr_reset();
    fake_dma_reset();
    fake_fuses_reset();
    fake_halt_reset();
    fake_status_reset();
    s_rc = 0u;
}

// 1 if the read returned, 0 if a halt ended it.
static int read_until_halt(void) {
    volatile int returned = 0;
    FAKE_HALT_RUN(s_rc = ot_spi_flash_read_dma(0u, READ_DST, READ_LEN); returned = 1);
    return returned;
}

TEST(drained_abort_fails_the_read_and_retries) {
    ASSERT_EQ_INT(read_until_halt(), 1);
    ASSERT_TRUE(s_rc != OT_SPI_OK);
    ASSERT_EQ_INT(g_halt.count, 0);
    ASSERT_TRUE(g_dma.go_writes > 1u);
    ASSERT_EQ_INT(g_dma.abort_writes, g_dma.go_writes);
}

TEST(undrained_abort_halts_before_any_retry) {
    g_dma.abort_drains = 0;
    ASSERT_EQ_INT(read_until_halt(), 0);
    ASSERT_EQ_INT(g_halt.count, 1);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_DMA_STUCK);
    ASSERT_EQ_INT(g_halt.code, ROM_ERR_DMA_ABORT_STUCK);
    ASSERT_EQ_INT(g_halt.raw & SECURE_DMA__STATUS__ABORTED_bm, 0);
    ASSERT_EQ_INT(g_halt.raw & SECURE_DMA__STATUS__BUSY_bm, 0);
    ASSERT_EQ_INT(g_dma.go_writes, 1);
    ASSERT_EQ_INT(g_dma.abort_writes, 1);
}

TEST(stale_aborted_does_not_count_as_drained) {
    // ABORTED left set by an earlier abort in the same boot.
    fake_dma_write32(SEP_TOP_SECURE_DMA_CONTROL_BASE_ADDR, SECURE_DMA__CONTROL__ABORT_bm);
    g_dma.abort_drains = 0;
    g_dma.abort_writes = 0u;
    ASSERT_TRUE((fake_dma_read32(SEP_TOP_SECURE_DMA_STATUS_BASE_ADDR) &
                 SECURE_DMA__STATUS__ABORTED_bm) != 0u);
    ASSERT_EQ_INT(read_until_halt(), 0);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_DMA_STUCK);
    ASSERT_EQ_INT(g_halt.code, ROM_ERR_DMA_ABORT_STUCK);
    ASSERT_EQ_INT(g_dma.abort_writes, 1);
}

int main(void) {
    RUN_TEST(drained_abort_fails_the_read_and_retries);
    RUN_TEST(undrained_abort_halts_before_any_retry);
    RUN_TEST(stale_aborted_does_not_count_as_drained);
    return unit_report();
}
