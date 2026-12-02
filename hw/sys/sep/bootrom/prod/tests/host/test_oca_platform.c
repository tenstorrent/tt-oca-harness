/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host tests for the OCA validator platform callbacks in oca_platform.c, against
// the MMIO, fuse, crypto-driver, halt and status fakes.

#include <stdint.h>
#include <string.h>

#include "fake_abr.h"
#include "fake_abr_drv.h"
#include "fake_fuses.h"
#include "fake_halt.h"
#include "fake_hmac.h"
#include "fake_otbn.h"
#include "fake_rom_deps.h"
#include "oca_platform.h"
#include "unit_helpers.h"

int g_unit_total;
int g_unit_failed;
int g_unit_case_failed;

static const oca_callbacks_t *s_cb;

void test_fixture_reset(void) {
    fake_abr_reset();
    fake_abr_drv_reset();
    fake_fuses_reset();
    fake_halt_reset();
    fake_status_reset();
    fake_hmac_reset();
    fake_otbn_reset();
    fake_rom_deps_reset();
    s_cb = sep_oca_callbacks();
}

TEST(sha256_returns_the_engine_digest) {
    static const uint8_t msg[] = {0x61, 0x62, 0x63};
    uint8_t want[32];
    uint8_t got[32];
    memset(want, 0x5A, sizeof(want));
    fake_hmac_digest(0, want);

    ASSERT_EQ_INT(s_cb->sha256(msg, sizeof(msg), got), OCA_OK);
    ASSERT_MEM_EQ(got, want, sizeof(want));
    ASSERT_EQ_INT(g_hmac.sha_calls, 1);
    ASSERT_TRUE(g_hmac.last_data == msg);
    ASSERT_EQ_INT(g_hmac.last_len, sizeof(msg));
    ASSERT_EQ_INT(g_halt.count, 0);
}

int main(void) {
    RUN_TEST(sha256_returns_the_engine_digest);
    return unit_report();
}
