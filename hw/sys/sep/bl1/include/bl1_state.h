/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SEP BL1 state: the measurements and progress later stages and both test platforms read.
// It sits at the top of DCCM, directly below bl0_state's reserve, and BL1 rewrites it on every
// entry: nothing in it is trusted across a reset.

#pragma once

#define BL1_STATE_MAGIC 0x53314C42u // "BL1S"
#define BL1_STATE_RESERVE_BYTES 256u
#define BL1_STATE_ADDR 0xC005FE00u
#define BL1_STATE_SLOTS 3u

// Address of bl0_state.bl1_image_src_addr, for start.S, which copies .data before C runs.
#define BL1_IMAGE_SRC_PTR_ADDR 0xC005FFF4u

#ifndef __ASSEMBLER__

#include <stdint.h>

#include "bl0_state.h"
#include "bl1_measure.h"

struct bl1_state {
    uint32_t start_magic;
    uint32_t size;
    uint8_t soft_pcr[BL1_STATE_SLOTS][BL1_DIGEST_BYTES]; // 0-1 copied from bl0_state; 2 = SMC BL1
    uint8_t smc_bl1_record[BL1_RECORD_BYTES];            // the record last extended into slot 2
    uint32_t step;                                       // last completed step, hardened token
    uint32_t error;                                      // last SEP_BL1_ERR_* value, or 0
    uint32_t detail;                                     // that error's detail word
    uint32_t warnings;                                   // BL1_WARN_* bits raised
    uint32_t end_magic;
};

_Static_assert(sizeof(struct bl1_state) <= BL1_STATE_RESERVE_BYTES,
               "struct bl1_state does not fit its DCCM reserve");
_Static_assert(BL1_STATE_ADDR == OROM_DCCM_BASE + OROM_DCCM_SIZE - BL0_STATE_RESERVE_BYTES -
                                     BL1_STATE_RESERVE_BYTES,
               "bl1_state's reserve sits directly below bl0_state's");
_Static_assert(BL1_IMAGE_SRC_PTR_ADDR ==
                   BL0_STATE_ADDR + __builtin_offsetof(struct bl0_state, bl1_image_src_addr),
               "start.S reads bl0_state.bl1_image_src_addr here");

static inline struct bl1_state *get_bl1_state(void) {
    return (struct bl1_state *)(uintptr_t)BL1_STATE_ADDR;
}

#endif
