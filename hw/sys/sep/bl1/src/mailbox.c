/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_mailbox.h"

#include "axil_mailbox.h"
#include "bl1_detail.h"
#include "bl1_message.h"
#include "bl1_mmio.h"
#include "bl1_time.h"
#include "filter_ctrl.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"
#include "smu_bl1_contract.h"

#define MBOX_WRITE_DATA SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_WRITE_DATA_BASE_ADDR
#define MBOX_READ_DATA SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_READ_DATA_BASE_ADDR
#define MBOX_STATUS SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_STATUS_BASE_ADDR
#define MBOX_CTRL SEP_TOP_AXIL_MAILBOX_OUTBOUND_MAILBOX_0_CTRL_BASE_ADDR
// The mailbox's FIFO depth bounds how many stale entries a drain can meet.
#define MBOX_DRAIN_LIMIT 64u

#define ENTRY_CONFIG SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_FILTER_CONFIG_BASE_ADDR(15)
#define ENTRY_START SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_START_ADDR_BASE_ADDR(15)
#define ENTRY_END SEP_TOP_INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_END_ADDR_BASE_ADDR(15)
_Static_assert(SMU_BL1_FILTER_ENTRY == 15u, "the entry registers above are entry 15's");

// FILTER_CONFIG.locked, in the upper word.
#define CONFIG_HI_LOCKED ((uint32_t)(FILTER_CTRL__FILTER_CONFIG__LOCKED_bm >> 32))
// Read and write, single beats, from the SMC's source ID. The SMC's direct path marks an access
// non-secure unless its address has bit 55 set, and the aperture's does not, so the entry
// admits non-secure beats; it matches one security state only. data_bus_width is read-only and
// reads its reset value.
#define CONFIG_LO_DISABLED \
    (FILTER_CTRL__FILTER_CONFIG__READ_ALLOWED_bm | FILTER_CTRL__FILTER_CONFIG__WRITE_ALLOWED_bm | \
     FILTER_CTRL__FILTER_CONFIG__ALLOW_NS_bm | \
     (SMU_BL1_FILTER_SMC_SRC_ID << FILTER_CTRL__FILTER_CONFIG__SRC_ID_bp) | \
     (FILTER_CTRL__FILTER_CONFIG__DATA_BUS_WIDTH_reset \
      << FILTER_CTRL__FILTER_CONFIG__DATA_BUS_WIDTH_bp))
#define CONFIG_LO (CONFIG_LO_DISABLED | FILTER_CTRL__FILTER_CONFIG__ENTRY_ENABLED_bm)

void bl1_mbox_drain(void) {
    bl1_write32(MBOX_CTRL, AXIL_MAILBOX__CTRL__WFLUSH_bm);
    for (uint32_t i = 0; i < MBOX_DRAIN_LIMIT; i++) {
        if (bl1_read32(MBOX_STATUS) & AXIL_MAILBOX__STATUS__EMPTY_bm) break;
        (void)bl1_read32(MBOX_READ_DATA);
    }
}

// The inbound filter sits before the global-to-local remap, so it matches the global address
// the SMC uses: the mailbox inbound port's offset from the aperture's local base, in the
// aperture.
#define WINDOW_START \
    (SMU_BL1_SEP_APERTURE + (SMU_BL1_MBOX_INBOUND - SMU_BL1_SEP_APERTURE_LOCAL_BASE))
#define WINDOW_END \
    (SMU_BL1_SEP_APERTURE + (SMU_BL1_MBOX_INBOUND_END - SMU_BL1_SEP_APERTURE_LOCAL_BASE) - 1u)
#define GLOBAL_BASE SEP_TOP_SEP_CPU_CTRL_SEP_GLOBAL_BASE_ADDR_BASE_ADDR

static int entry_is(uint32_t config_hi) {
    return bl1_read32(ENTRY_START) == WINDOW_START && bl1_read32(ENTRY_START + 4u) == 0u &&
           bl1_read32(ENTRY_END) == WINDOW_END && bl1_read32(ENTRY_END + 4u) == 0u &&
           bl1_read32(ENTRY_CONFIG) == CONFIG_LO && bl1_read32(ENTRY_CONFIG + 4u) == config_hi;
}

static bl1_result_t filter_failed(uint32_t *detail, uint32_t which) {
    *detail = which;
    return SEP_BL1_ERR_FILTER;
}

static int aperture_is(uint32_t lo) {
    return bl1_read32(GLOBAL_BASE) == lo && bl1_read32(GLOBAL_BASE + 4u) == 0u;
}

bl1_result_t bl1_open_smc_path(uint32_t *detail) {
    // SMC BL1 reaches the mailbox at the aperture it was built with. The base resets to 0 and
    // the SMU crossbar routes by it, so BL1 programs it; a base some earlier stage set to a
    // different aperture is a failure.
    if (aperture_is(0u)) {
        bl1_write32(GLOBAL_BASE + 4u, 0u);
        bl1_write32(GLOBAL_BASE, SMU_BL1_SEP_APERTURE);
    }
    if (!aperture_is(SMU_BL1_SEP_APERTURE)) {
        return filter_failed(detail, BL1_DETAIL_FILTER_APERTURE);
    }

    if (bl1_read32(ENTRY_CONFIG + 4u) & CONFIG_HI_LOCKED) {
        return entry_is(CONFIG_HI_LOCKED) ? BL1_OK
                                          : filter_failed(detail, BL1_DETAIL_FILTER_LOCKED);
    }
    bl1_write32(ENTRY_CONFIG, CONFIG_LO_DISABLED);
    bl1_write32(ENTRY_START + 4u, 0u);
    bl1_write32(ENTRY_START, WINDOW_START);
    bl1_write32(ENTRY_END + 4u, 0u);
    bl1_write32(ENTRY_END, WINDOW_END);
    bl1_write32(ENTRY_CONFIG, CONFIG_LO);
    bl1_write32(ENTRY_CONFIG + 4u, CONFIG_HI_LOCKED);
    return entry_is(CONFIG_HI_LOCKED) ? BL1_OK : filter_failed(detail, BL1_DETAIL_FILTER_READBACK);
}

void bl1_mbox_send_challenge(uint64_t challenge) {
    uint32_t msg[BL1_MSG_WORDS];
    bl1_challenge_message(challenge, msg);
    for (uint32_t i = 0; i < BL1_MSG_WORDS; i++) bl1_write32(MBOX_WRITE_DATA, msg[i]);
    for (uint32_t i = 0; i < BL1_MSG_WORDS; i++) ((volatile uint32_t *)msg)[i] = 0;
}

bl1_result_t bl1_mbox_await_confirmation(uint64_t challenge) {
    uint32_t words[BL1_MSG_WORDS];
    uint32_t count = 0;
    struct bl1_deadline d = bl1_deadline_us(SMU_BL1_CONFIRM_TIMEOUT_US);
    bl1_result_t r = SEP_BL1_ERR_CONFIRM_TIMEOUT;
    while (count < BL1_MSG_WORDS) {
        if ((bl1_read32(MBOX_STATUS) & AXIL_MAILBOX__STATUS__EMPTY_bm) == 0u) {
            words[count++] = bl1_read32(MBOX_READ_DATA);
        } else if (bl1_expired(&d)) {
            break;
        }
    }
    // A fourth entry means the message was not exactly the confirmation.
    if (count == BL1_MSG_WORDS) {
        r = (bl1_read32(MBOX_STATUS) & AXIL_MAILBOX__STATUS__EMPTY_bm)
                ? bl1_check_confirmation(words, count, challenge)
                : SEP_BL1_ERR_CONFIRM_BAD;
    }
    for (uint32_t i = 0; i < BL1_MSG_WORDS; i++) ((volatile uint32_t *)words)[i] = 0;
    return r;
}
