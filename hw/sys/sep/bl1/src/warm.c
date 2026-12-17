/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// A SEP warm reset re-enters the SEP Boot ROM, which jumps to the address in cold_scratch[7].
// DCCM survives it, so bl1_state still names the step that was interrupted.

#include "bl1_flow.h"
#include "bl1_mmio.h"
#include "bl1_smc.h"
#include "bl1_status.h"
#include "sep_addr.h"
#include "sep_bl1_status.h"

#define WARM_HANDLER_SLOT SEP_TOP_SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_BASE_ADDR(7)

void bl1_warm_arm(void) {
    bl1_write32(WARM_HANDLER_SLOT, (uint32_t)(uintptr_t)bl1_warm_entry);
}

void bl1_trap_main(uint32_t mcause) {
    bl1_stop_failed(SEP_BL1_ERR_TRAP, mcause);
}

void bl1_warm_main(void) {
    // Before the park hart 0 may not be quiesced, and a reset would lose its traffic.
    if (bl1_smc_parked() && !bl1_smc_vector_set()) bl1_smc_hold();
    bl1_stop_failed(SEP_BL1_ERR_WARM_RESET, bl1_last_step());
}
