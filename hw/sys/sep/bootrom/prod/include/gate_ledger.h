/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Pre-hand-off gate ledger and self-check (rom.adoc, SEP-ROM-HOFF-040/-050).

#pragma once

#include <stdint.h>

#include "harden.h"

#define BOOT_GATE_MANIFEST 0x1u
#define BOOT_GATE_CRYPTO 0x2u
#define BOOT_GATE_HASH 0x4u
#define BOOT_GATE_FUSELOCK 0x8u
#define BOOT_GATE_EXPECT \
    (BOOT_GATE_MANIFEST | BOOT_GATE_CRYPTO | BOOT_GATE_HASH | BOOT_GATE_FUSELOCK)

// Each self-check evaluation returns its own constant when its invariant holds, and 0 otherwise.
#define SELFCHECK_PASS_LEDGER_FIRST 0xEAEA88EBu
#define SELFCHECK_PASS_LEDGER_SECOND 0xF391F271u
#define SELFCHECK_PASS_LOCUS_FIRST 0xBC5D02EAu
#define SELFCHECK_PASS_LOCUS_SECOND 0xC7E23804u
#define SELFCHECK_PASS_LOCKS_FIRST 0x004DAC3Du
#define SELFCHECK_PASS_LOCKS_SECOND 0x19F5BA56u
#define SELFCHECK_PASS_ENTRY_FIRST 0xA9DBA40Au
#define SELFCHECK_PASS_ENTRY_SECOND 0xC7B9BE08u

// The token a completed self-check returns: the sum, modulo 2^32, of the eight pass constants.
#define HANDOFF_TOKEN_EXPECT \
    (SELFCHECK_PASS_LEDGER_FIRST + SELFCHECK_PASS_LEDGER_SECOND + SELFCHECK_PASS_LOCUS_FIRST + \
     SELFCHECK_PASS_LOCUS_SECOND + SELFCHECK_PASS_LOCKS_FIRST + SELFCHECK_PASS_LOCKS_SECOND + \
     SELFCHECK_PASS_ENTRY_FIRST + SELFCHECK_PASS_ENTRY_SECOND)

// Starts a manifest slot attempt with no gate passed and no manifest length recorded.
void gate_ledger_reset(void);

// One function per gate, so each stamp has its own call site and its own stores.
void gate_stamp_manifest(void);
void gate_stamp_crypto(void);
void gate_stamp_hash(void);
void gate_stamp_fuselock(void);

// Validated manifest body length, for the manifest-locus bound of the self-check.
void gate_ledger_record_manifest_len(uint32_t len);

// Records the BL1 entry of the hand-off's located TOC entry, and the complement of the entry a
// second, independent TOC parse derives. Both are written only here, before the BL1 copy.
void gate_ledger_record_bl1_entry(uint32_t entry, uint32_t entry_again);

// The entry record and its complement word. The jump reads the record once and takes the release
// region and mepc from that one value.
uint32_t gate_ledger_bl1_entry(void);
uint32_t gate_ledger_bl1_entry_inv(void);

// Returns the accumulated token only when every check passes; any failure halts with
// ROM_ERR_HANDOFF_SELFCHECK_FAILED.
uint32_t rom_handoff_selfcheck(void);

// Halts with ROM_ERR_HANDOFF_SELFCHECK_FAILED. Call it only through SELFCHECK_HALT().
void rom_handoff_selfcheck_fail(void);

// rom_handoff_selfcheck_fail() is not declared noreturn, so the compiler keeps the illegal
// instruction after each call: a skipped call traps instead of falling into the pass path.
// The illegal instruction is the all-zero word because the SEP core retires unimp as a no-op.
#define SELFCHECK_HALT() \
    do { \
        rom_handoff_selfcheck_fail(); \
        __asm__ volatile(".4byte 0"); \
        __builtin_unreachable(); \
    } while (0)

// Stamps a gate when a status is zero. The two evaluations launder the status separately and
// each is its own branch, so the compiler can neither fold one into an earlier test of the
// status nor merge the two into one compare.
#define GATE_STAMP_IF_ZERO(status, stamp) \
    do { \
        if (harden_u32(status) == 0u) { \
            if (harden_u32(status) == 0u) { \
                stamp(); \
            } \
        } \
    } while (0)
