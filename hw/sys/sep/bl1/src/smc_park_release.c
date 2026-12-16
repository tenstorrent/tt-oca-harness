/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "bl1_detail.h"
#include "bl1_mmio.h"
#include "bl1_smc.h"
#include "bl1_status.h"
#include "bl1_time.h"
#include "cpu_ctrl.h"
#include "bl1_measure.h"
#include "sep_bl1_status.h"
#include "smc_addr.h"
#include "smu_bl1_contract.h"

#define RESET_CTRL SMU_BL1_SEP_VIEW(SMU_BL1_SMC_RESET_CTRL)
#define PULSE_COUNT SMU_BL1_SEP_VIEW(SMU_BL1_SMC_CORE_PULSE_COUNT)
#define VECTOR0 SMU_BL1_SEP_VIEW(SMU_BL1_SMC_RESET_VECTOR0)
#define SCRATCH(idx) SMU_BL1_SEP_VIEW(SMU_BL1_SMC_SCRATCH(idx))

// The reset-pulse timing the hardware resets to, programmed rather than assumed.
#define PULSE_COUNT_VALUE \
    ((CPU_CTRL__CORE_RESET_PULSE_COUNT__PRE_RESET_COUNT_reset \
      << CPU_CTRL__CORE_RESET_PULSE_COUNT__PRE_RESET_COUNT_bp) | \
     (CPU_CTRL__CORE_RESET_PULSE_COUNT__POST_RESET_COUNT_reset \
      << CPU_CTRL__CORE_RESET_PULSE_COUNT__POST_RESET_COUNT_bp))
// core_resets_done[0], in the register's upper word.
#define CORE0_RESET_DONE (1u << (CPU_CTRL__CORE_RESET_PULSE_COUNT__CORE_RESETS_DONE_bp - 32u))

#define SMC_DMA_CHANNELS 16u
#define SMC_DMA_STATUS(n) SMU_BL1_SEP_VIEW(SMC_TOP_DMA_CTRL_STATUS_0_BASE_ADDR + 4u * (n))
// STATUS bit 8: a submitted command is still queued or being expanded into rows. Bits [7:0]
// read 1 while the stream can accept a command, so an idle stream does not read zero.
#define SMC_DMA_STATUS_QUEUED (1u << 8)

static uint32_t g_reset_ctrl;

// How far the release has gone. It lives in .bss, which a SEP warm reset keeps. Any value but
// RELEASE_NONE and RELEASE_VECTOR_SET reads as issued, so a corrupted word errs towards
// containment.
#define RELEASE_NONE 0u
#define RELEASE_VECTOR_SET 0x5A3Cu
#define RELEASE_ISSUED 0xA5C3F00Fu
static volatile uint32_t g_release;

// Set once hart 0 is quiesced, parked by the SMC Boot ROM or held by a forced park. Also in
// .bss, so the warm-reset handler sees it.
#define PARKED 0x9A6Du
static volatile uint32_t g_parked;

static uint32_t cpu_ctrl_read(uint32_t reg) {
    bl1_post_cpu_ctrl(reg);
    return bl1_read32(reg);
}

static void cpu_ctrl_write(uint32_t reg, uint32_t value) {
    bl1_post_cpu_ctrl(reg);
    bl1_write32(reg, value);
}

static int reset_ctrl_idle(void) {
    g_reset_ctrl = cpu_ctrl_read(RESET_CTRL);
    return g_reset_ctrl == SMU_BL1_RESET_CTRL_IDLE;
}

uint32_t bl1_smc_reset_ctrl(void) {
    return g_reset_ctrl;
}

static int set_vector0(uint32_t addr) {
    cpu_ctrl_write(VECTOR0 + 4u, 0u);
    cpu_ctrl_write(VECTOR0, addr);
    for (unsigned i = 0; i < 2u; i++) {
        if (cpu_ctrl_read(VECTOR0 + 4u) != 0u || cpu_ctrl_read(VECTOR0) != addr) return 0;
    }
    return 1;
}

// Pulses hart 0 and waits, bounded, for the pulse to complete: the pulse-start bit self-clears
// and core_resets_done[0] reads 1 again.
static int pulse_core0(void) {
    cpu_ctrl_write(PULSE_COUNT, PULSE_COUNT_VALUE);
    cpu_ctrl_write(RESET_CTRL, SMU_BL1_RESET_CTRL_PULSE_CORE0);
    g_reset_ctrl = SMU_BL1_RESET_CTRL_PULSE_CORE0;
    struct bl1_deadline d = bl1_deadline_us(SMU_BL1_PULSE_TIMEOUT_US);
    bl1_post_cpu_ctrl(RESET_CTRL);
    do {
        g_reset_ctrl = bl1_read32(RESET_CTRL);
        if (g_reset_ctrl == SMU_BL1_RESET_CTRL_IDLE &&
            (bl1_read32(PULSE_COUNT + 4u) & CORE0_RESET_DONE) != 0u) {
            return 1;
        }
    } while (!bl1_expired(&d));
    return 0;
}

static int wait_scratch_bit(uint32_t idx, uint32_t bit, uint32_t us) {
    struct bl1_deadline d = bl1_deadline_us(us);
    bl1_post_cpu_ctrl(SCRATCH(idx));
    do {
        if (bl1_read32(SCRATCH(idx)) & bit) return 1;
    } while (!bl1_expired(&d));
    return 0;
}

static int dma_idle(void) {
    struct bl1_deadline d = bl1_deadline_us(SMU_BL1_DMA_IDLE_TIMEOUT_US);
    do {
        uint32_t busy = 0;
        for (uint32_t n = 0; n < SMC_DMA_CHANNELS; n++) {
            busy |= bl1_read32(SMC_DMA_STATUS(n)) & SMC_DMA_STATUS_QUEUED;
        }
        if (busy == 0u) return 1;
    } while (!bl1_expired(&d));
    return 0;
}

static bl1_result_t park_failed(uint32_t *detail, uint32_t which) {
    *detail = which;
    return SEP_BL1_ERR_PARK;
}

bl1_result_t bl1_smc_park(uint32_t *detail, uint32_t *warnings) {
    if (!reset_ctrl_idle()) return park_failed(detail, BL1_DETAIL_PARK_RESET_CTRL);

    if (cpu_ctrl_read(SCRATCH(SMU_BL1_SCRATCH_STATUS_TO_SEP)) & SMU_BL1_STATUS_HART0_PARKED) {
        bl1_post(BL1_STATUS_INFO, SEP_BL1_SMC_ALREADY_PARKED);
    } else {
        cpu_ctrl_write(SCRATCH(SMU_BL1_SCRATCH_PARK_REQ), SMU_BL1_PARK_REQ_VALUE);
        bl1_post(BL1_STATUS_INFO, SEP_BL1_SMC_PARK_REQUESTED);
        if (!wait_scratch_bit(SMU_BL1_SCRATCH_STATUS_TO_SEP, SMU_BL1_STATUS_HART0_PARKED,
                              SMU_BL1_PARK_TIMEOUT_US)) {
            // Hart 0 did not park itself: hold it in reset until the release. A core reset does
            // not drain, but a held tile accepts and drops the responses to requests it issued
            // before the reset; a pulse can release hart 0 before they return.
            if (!reset_ctrl_idle() || !bl1_smc_hold()) {
                return park_failed(detail, BL1_DETAIL_PARK_FORCE);
            }
            *warnings |= BL1_WARN_PARK_FORCED;
        }
    }
    g_parked = PARKED;

    if (!dma_idle()) return park_failed(detail, BL1_DETAIL_PARK_DMA_BUSY);
    if (!bl1_smc_uncore_up()) return park_failed(detail, BL1_DETAIL_PARK_RESET_CTRL);
    return BL1_OK;
}

static bl1_result_t release_failed(uint32_t *detail, uint32_t which) {
    *detail = which;
    return SEP_BL1_ERR_RELEASE;
}

bl1_result_t bl1_smc_release(uint32_t entry, const uint8_t *staged, const uint8_t *expected,
                             uint32_t *detail) {
    // Hart 0 is either parked in the ROM (RESET_CTRL idle) or held by a forced park.
    int held = !reset_ctrl_idle() && g_reset_ctrl == SMU_BL1_RESET_CTRL_HOLD_CORE0;
    if (!held && g_reset_ctrl != SMU_BL1_RESET_CTRL_IDLE) {
        return release_failed(detail, BL1_DETAIL_RELEASE_RESET_CTRL);
    }
    cpu_ctrl_write(SCRATCH(SMU_BL1_SCRATCH_PARK_REQ), 0u);
    if (cpu_ctrl_read(SCRATCH(SMU_BL1_SCRATCH_PARK_REQ)) != 0u) {
        return release_failed(detail, BL1_DETAIL_RELEASE_PARK_REQ);
    }
    if (!bl1_digest_equal(staged, expected))
        return release_failed(detail, BL1_DETAIL_RELEASE_DIGEST);
    g_release = RELEASE_VECTOR_SET;
    if (!set_vector0(entry)) return release_failed(detail, BL1_DETAIL_RELEASE_VECTOR);
    if (!bl1_digest_equal(staged, expected))
        return release_failed(detail, BL1_DETAIL_RELEASE_DIGEST);
    // A held hart 0 starts at entry when its reset bit is set. A pulse would first release it
    // for the pulse's pre-wait and then reset it again.
    g_release = RELEASE_ISSUED;
    if (held) {
        cpu_ctrl_write(RESET_CTRL, SMU_BL1_RESET_CTRL_IDLE);
        if (!reset_ctrl_idle()) return release_failed(detail, BL1_DETAIL_RELEASE_PULSE);
    } else if (!pulse_core0()) {
        return release_failed(detail, BL1_DETAIL_RELEASE_PULSE);
    }
    return BL1_OK;
}

int bl1_smc_hold(void) {
    // Bits [7:4] start pulses and read 0, so only the reset bits are written back.
    const uint32_t keep = cpu_ctrl_read(RESET_CTRL) & SMU_BL1_RESET_CTRL_IDLE;
    cpu_ctrl_write(RESET_CTRL, keep & ~SMU_BL1_RESET_CTRL_CORE0_BIT);
    g_reset_ctrl = cpu_ctrl_read(RESET_CTRL);
    return (g_reset_ctrl & SMU_BL1_RESET_CTRL_CORE0_BIT) == 0u;
}

int bl1_smc_parked(void) {
    return g_parked == PARKED;
}

int bl1_smc_restore_vector(void) {
    return set_vector0(SMU_BL1_SMC_ROM_RESET_VECTOR);
}

int bl1_smc_vector_set(void) {
    return g_release != RELEASE_NONE;
}

int bl1_smc_release_issued(void) {
    return g_release != RELEASE_NONE && g_release != RELEASE_VECTOR_SET;
}

int bl1_smc_uncore_up(void) {
    g_reset_ctrl = cpu_ctrl_read(RESET_CTRL);
    return (g_reset_ctrl & SMU_BL1_RESET_CTRL_UNCORE_BIT) != 0u;
}
