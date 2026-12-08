/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// The live inputs of the secure-state check. The two reporters follow the SEP ROM's
// (oca_platform.c) semantics, but read the fuse shadows now rather than the values the ROM
// latched, which is the point of the re-check.

#include "bl1_mmio.h"
#include "bl1_secure_state.h"
#include "lifecycle.h"
#include "sep_addr.h"
#include "sep_efuse_map.h"
#include "smu_bl1_contract.h"

static uint32_t live_lc_state(void) {
    return bl1_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LC_STATE_BASE_ADDR) &
           SEP_EFUSE_MAP__LC_STATE__LC_STATE_bm & 0xFu;
}

// A read-locked vector counts as debug disabled: a locked read returns a sentinel instead.
static int debug_lock_closed(void) {
    if (bl1_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR) &
        (SEP_EFUSE_MAP__LOCKS__SIP_DIS_READ_LOCK_bm | SEP_EFUSE_MAP__LOCKS__SYS_DIS_READ_LOCK_bm)) {
        return 1;
    }
    return ((bl1_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIP_DIS_BASE_ADDR) |
             bl1_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SYS_DIS_BASE_ADDR)) &
            SEP_EFUSE_MAP__LC_DISABLE__CHIPLET_DBG_bm) != 0u;
}

static oca_secure_bool_t is_secure_boot_active(void) {
    const uint32_t lc = live_lc_state();
    if (lc == LC_STATE_PROD || lc == LC_STATE_PROD_END) return OCA_SECURE_TRUE;
    const int follows_debug_lock =
        lc == LC_STATE_TEST_DEV || lc == LC_STATE_RMA_SIP_LO || lc == LC_STATE_RMA_SIP_HI;
    return follows_debug_lock && debug_lock_closed() ? OCA_SECURE_TRUE : OCA_SECURE_FALSE;
}

// Bit 0 only: bl1_check_secure_state() fails a set reserved bit before the verdict is asked.
static oca_secure_bool_t is_secure_boot_disabled(void) {
    return (bl1_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SBOOT_DIS_BASE_ADDR) &
            SEP_EFUSE_MAP__SBOOT_DIS__DISABLE_SECURE_BOOT_bm)
               ? OCA_SECURE_TRUE
               : OCA_SECURE_FALSE;
}

static const oca_callbacks_t reporters = {
    .is_secure_boot_active = is_secure_boot_active,
    .is_secure_boot_disabled = is_secure_boot_disabled,
};

bl1_result_t bl1_recheck_secure_state(const struct bl0_state *s0, const uint8_t *manifest_body,
                                      uint32_t *detail, uint32_t *warnings) {
    const struct bl1_secure_record rec = {
        .secure_boot = s0->secure_boot,
        .sboot_dis = s0->sboot_dis,
        .lc_state = s0->lc_state,
    };
    const struct bl1_secure_live live = {
        .manifest_body = manifest_body,
        .cb = &reporters,
        .sboot_dis_word = bl1_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SBOOT_DIS_BASE_ADDR),
        .lc_state = live_lc_state(),
        .smc_lc_raw = bl1_read32(SMU_BL1_SEP_VIEW(SMU_BL1_SMC_LC_STATE)),
        .feat_ctrl_lo = bl1_read32(SEP_TOP_SEP_LIFECYCLE_CTRL_FEAT_CTRL_BASE_ADDR),
    };
    return bl1_check_secure_state(&rec, &live, detail, warnings);
}
