/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SEP BL1 skeleton: reports that it started, validates the SEP Boot ROM handoff, and stops
// with the fail verdict. It lets the boot scenarios run, and fail, before the decisions exist.

#include "bl1_handoff.h"
#include "bl1_state.h"
#include "bl1_status.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"

static void bl1_state_init(struct bl1_state *st, const struct bl0_state *s0) {
    uint8_t *p = (uint8_t *)st;
    for (uint32_t i = 0; i < sizeof(*st); ++i) p[i] = 0;
    for (uint32_t slot = 0; slot < MEAS_NUM_SLOTS; ++slot)
        for (uint32_t i = 0; i < BL1_DIGEST_BYTES; ++i)
            st->soft_pcr[slot][i] = s0->soft_pcr[slot][i];
    st->start_magic = BL1_STATE_MAGIC;
    st->size = (uint32_t)sizeof(*st);
    st->end_magic = BL1_STATE_MAGIC;
}

static void stop(void) {
    __asm__ volatile("csrc mstatus, 8");
    for (;;) __asm__ volatile("wfi");
}

int main(void) {
    const struct bl0_state *s0 = get_bl0_state();
    struct bl1_state *st = get_bl1_state();
    bl1_state_init(st, s0);
    bl1_post(BL1_STATUS_INFO, SEP_BL1_STARTED);
    bl1_puts("SEP BL1\n");

    struct bl1_handoff handoff;
    uint32_t detail = 0;
    const uint32_t sram_end = SEP_TOP_SEP_SRAM_BASE_ADDR + SEP_TOP_SEP_SRAM_SIZE;
    const uint32_t mfst = s0->sep_sram_manifest_addr;
    const uint32_t sram_bytes =
        (mfst >= SEP_TOP_SEP_SRAM_BASE_ADDR && mfst < sram_end) ? sram_end - mfst : 0u;
    if (bl1_check_handoff(s0, (const uint8_t *)(uintptr_t)mfst, sram_bytes, &handoff, &detail) !=
        BL1_OK) {
        st->error = SEP_BL1_ERR_HANDOFF;
        st->detail = detail;
        bl1_post_detail(detail);
        bl1_post(BL1_STATUS_ERROR, SEP_BL1_ERR_HANDOFF);
    } else {
        bl1_post(BL1_STATUS_INFO, SEP_BL1_HANDOFF_OK);
    }

    bl1_verdict(SEP_BL1_TEST_FAIL_CODE);
    stop();
    return 0;
}
