/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SMC hart 0 park, release and containment through SMC CPU_CTRL. Every CPU_CTRL access is
// preceded by a CPU_CTRL_ACCESS status. RESET_CTRL is written as a whole constant except for a
// hold, which clears the core 0 bit alone. RESET_VECTOR[0] is written high half first with a
// double readback, and RESET_TIMEOUT is never written.

#pragma once

#include <stdint.h>

#include "bl1_result.h"

// Parks hart 0: confirms RESET_CTRL reads idle, then uses the SMC Boot ROM's own park if it
// has one, otherwise requests one and, past SMU_BL1_PARK_TIMEOUT_US, forces it by holding
// hart 0 in reset (adding BL1_WARN_PARK_FORCED to *warnings). Finally requires
// the SMC data accelerator to be idle. Returns BL1_OK or SEP_BL1_ERR_PARK with *detail.
bl1_result_t bl1_smc_park(uint32_t *detail, uint32_t *warnings);

// Starts hart 0 at entry: a pulse from the ROM's park, or the end of a forced park's hold.
// staged and expected are compared, laundered, immediately before the vector write and again
// before the reset. Returns BL1_OK or SEP_BL1_ERR_RELEASE with
// *detail.
bl1_result_t bl1_smc_release(uint32_t entry, const uint8_t *staged, const uint8_t *expected,
                             uint32_t *detail);

// Holds hart 0 in reset, leaving the uncore and harts 1 to 3 as they are. Returns nonzero once
// RESET_CTRL reads core 0 in reset.
int bl1_smc_hold(void);

// Nonzero once bl1_smc_park() has quiesced hart 0, so it may be held without losing traffic.
int bl1_smc_parked(void);

// Points RESET_VECTOR[0] back at the SMC Boot ROM. Returns nonzero once it reads back.
int bl1_smc_restore_vector(void);

// Nonzero once bl1_smc_release() has begun writing RESET_VECTOR[0] with the SMC BL1 entry.
int bl1_smc_vector_set(void);

// Nonzero once bl1_smc_release() has begun the write that starts hart 0 at the SMC BL1 entry,
// so SMC BL1 may have run. Set before that write, whether or not it completes.
int bl1_smc_release_issued(void);

// Reads RESET_CTRL and returns nonzero when the SMC uncore is out of reset, so SMC SRAM can be
// accessed.
int bl1_smc_uncore_up(void);

// The last value read from, or written to, RESET_CTRL.
uint32_t bl1_smc_reset_ctrl(void);
