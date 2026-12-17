/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// How SEP BL1 stops, shared by the boot sequence and the warm-reset handler.

#pragma once

#include <stdint.h>

// Records and reports error with its detail, then stops with the fail verdict. Once
// RESET_VECTOR[0] may hold the SMC BL1 entry, hart 0 is first held in reset and the vector
// restored, adding BL1_DETAIL_CONTAIN_FAILED to the detail if either does not read back. Once
// the release write has been issued, a failure record is also extended into slot 2 after the
// staged one.
__attribute__((noreturn)) void bl1_stop_failed(uint32_t error, uint32_t detail);

// Writes cold_scratch[7] so that a SEP warm reset enters bl1_warm_entry.
void bl1_warm_arm(void);

// start.S's warm entry: a stack, a trap vector, then bl1_warm_main().
void bl1_warm_entry(void);
__attribute__((noreturn)) void bl1_warm_main(void);

// Reached from start.S's trap vector: stops with SEP_BL1_ERR_TRAP and mcause as the detail.
__attribute__((noreturn)) void bl1_trap_main(uint32_t mcause);
