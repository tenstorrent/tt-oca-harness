/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SEP BL1's writer for the SEP status ring the SMC Boot ROM publishes in SMC SRAM. The ring
// is a convenience copy of the cold_scratch status channel: when it cannot be used, BL1 warns
// once and reports on cold_scratch only.

#pragma once

#include <stdint.h>

// Entries held between bl1_ring_suspend() and bl1_ring_flush(); later ones are dropped and
// counted.
#define BL1_RING_HOLD_MAX 32u

// Locates the ring from SMC scratch 11 and checks that its header and every entry lie inside
// SMU_BL1_RING_REGION. Snapshots num_entries and head: later SMC-side changes to either do not
// move where BL1 writes. Returns 0, or BL1_WARN_STATUS_RING when the ring is not usable, in
// which case nothing is ever written to it.
uint32_t bl1_ring_attach(void);

// Appends one status word, or holds it while the ring is suspended.
void bl1_ring_put(uint32_t word);

// Stops all writes to SMC SRAM until bl1_ring_flush().
void bl1_ring_suspend(void);

// Writes the held entries in order and resumes direct writes. Returns BL1_WARN_STATUS_RING
// when entries were dropped while suspended, otherwise 0.
uint32_t bl1_ring_flush(void);

// Nonzero while the ring is in use.
int bl1_ring_attached(void);

// Stops using the ring: nothing held or posted later is written to SMC SRAM.
void bl1_ring_detach(void);
