/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Pre-hand-off gate ledger and self-check (rom.adoc, SEP-ROM-HOFF-040/-050).
//
// The ledger and the BL1 entry record are ROM-private DCCM state, never part of
// bl0_state. Every word is volatile so each stamp and each check is a real load
// or store that a fault has to defeat, rather than a value the compiler carried
// in a register.

#include "gate_ledger.h"

#include <stdbool.h>
#include <stdint.h>

#include "bl0_state.h"
#include "errors.h"
#include "fuse_lock.h"
#include "harden.h"
#include "rom_mmio.h"
#include "sep.h"

#define SRAM_BASE ((uint32_t)SEP_TOP_SEP_SRAM_BASE_ADDR)
#define SRAM_END (SRAM_BASE + (uint32_t)SEP_TOP_SEP_SRAM_SIZE)
#define LOCKS_ADDR ((uint32_t)SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR)

_Static_assert(HANDOFF_TOKEN_EXPECT != 0u, "the token must not be 0");
_Static_assert(HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_LEDGER_FIRST &&
                   HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_LEDGER_SECOND &&
                   HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_LOCUS_FIRST &&
                   HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_LOCUS_SECOND &&
                   HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_LOCKS_FIRST &&
                   HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_LOCKS_SECOND &&
                   HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_ENTRY_FIRST &&
                   HANDOFF_TOKEN_EXPECT != SELFCHECK_PASS_ENTRY_SECOND,
               "the token must differ from every pass constant");

static volatile uint32_t g_gate_ok;
static volatile uint32_t g_gate_inv;
static volatile uint32_t g_gate_manifest_len;
static volatile uint32_t g_selfcheck_seen;
// Zero-initialised, so an entry record that was never written disagrees with its complement.
static volatile uint32_t g_bl1_entry;
static volatile uint32_t g_bl1_entry_inv;

void gate_ledger_reset(void) {
    g_gate_ok = 0u;
    g_gate_inv = 0xFFFFFFFFu;
    g_gate_manifest_len = 0u;
}

__attribute__((always_inline)) static inline void gate_stamp(uint32_t gate) {
    g_gate_ok = g_gate_ok | gate;
    g_gate_inv = g_gate_inv & ~gate;
}

void gate_stamp_manifest(void) {
    gate_stamp(BOOT_GATE_MANIFEST);
}

void gate_stamp_crypto(void) {
    gate_stamp(BOOT_GATE_CRYPTO);
}

void gate_stamp_hash(void) {
    gate_stamp(BOOT_GATE_HASH);
}

void gate_stamp_fuselock(void) {
    gate_stamp(BOOT_GATE_FUSELOCK);
}

void gate_ledger_record_manifest_len(uint32_t len) {
    g_gate_manifest_len = len;
}

void gate_ledger_record_bl1_entry(uint32_t entry, uint32_t entry_again) {
    g_bl1_entry = entry;
    g_bl1_entry_inv = ~entry_again;
}

uint32_t gate_ledger_bl1_entry(void) {
    return g_bl1_entry;
}

uint32_t gate_ledger_bl1_entry_inv(void) {
    return g_bl1_entry_inv;
}

// Each check is its own function so the two evaluations of one invariant stay
// two separate pieces of code; the second launders every operand. A check
// computes its result without a branch and has one return.

static inline uint32_t pass_if(bool holds, uint32_t pass) {
    return (0u - (uint32_t)holds) & pass;
}

static inline bool ledger_holds(uint32_t ok, uint32_t inv, uint32_t expect) {
    return ((ok ^ expect) | (inv ^ ~expect)) == 0u;
}

static inline bool locus_holds(uint32_t addr, uint32_t len, uint32_t base, uint32_t end) {
    return (addr == base) & (len <= end - addr);
}

static inline bool locks_hold(uint32_t locks, uint32_t mask) {
    return (locks & mask) == mask;
}

static inline bool entry_holds(uint32_t entry, uint32_t inv) {
    return (entry ^ ~inv) == 0u;
}

__attribute__((noinline)) static uint32_t check_ledger_first(void) {
    const uint32_t ok = g_gate_ok;
    const uint32_t inv = g_gate_inv;
    return pass_if(ledger_holds(ok, inv, BOOT_GATE_EXPECT), SELFCHECK_PASS_LEDGER_FIRST);
}

__attribute__((noinline)) static uint32_t check_locus_first(void) {
    return pass_if(locus_holds(get_bl0_state()->sep_sram_manifest_addr, g_gate_manifest_len,
                               SRAM_BASE, SRAM_END),
                   SELFCHECK_PASS_LOCUS_FIRST);
}

__attribute__((noinline)) static uint32_t check_locks_first(void) {
    return pass_if(locks_hold(mmio_read32(LOCKS_ADDR), FUSE_SECRET_READ_LOCK_MASK),
                   SELFCHECK_PASS_LOCKS_FIRST);
}

__attribute__((noinline)) static uint32_t check_ledger_second(void) {
    const uint32_t ok = harden_u32(g_gate_ok);
    const uint32_t inv = harden_u32(g_gate_inv);
    return pass_if(ledger_holds(ok, inv, harden_u32(BOOT_GATE_EXPECT)),
                   SELFCHECK_PASS_LEDGER_SECOND);
}

__attribute__((noinline)) static uint32_t check_locus_second(void) {
    return pass_if(locus_holds(harden_u32(get_bl0_state()->sep_sram_manifest_addr),
                               harden_u32(g_gate_manifest_len), harden_u32(SRAM_BASE),
                               harden_u32(SRAM_END)),
                   SELFCHECK_PASS_LOCUS_SECOND);
}

__attribute__((noinline)) static uint32_t check_locks_second(void) {
    return pass_if(locks_hold(harden_u32(mmio_read32(harden_u32(LOCKS_ADDR))),
                              harden_u32(FUSE_SECRET_READ_LOCK_MASK)),
                   SELFCHECK_PASS_LOCKS_SECOND);
}

__attribute__((noinline)) static uint32_t check_entry_first(void) {
    const uint32_t entry = g_bl1_entry;
    const uint32_t inv = g_bl1_entry_inv;
    return pass_if(entry_holds(entry, inv), SELFCHECK_PASS_ENTRY_FIRST);
}

__attribute__((noinline)) static uint32_t check_entry_second(void) {
    const uint32_t entry = harden_u32(g_bl1_entry);
    const uint32_t inv = harden_u32(g_bl1_entry_inv);
    return pass_if(entry_holds(entry, inv), SELFCHECK_PASS_ENTRY_SECOND);
}

struct selfcheck {
    uint32_t (*eval)(void);
    uint32_t pass;
};

static const struct selfcheck k_selfchecks[] = {
    {check_ledger_first, SELFCHECK_PASS_LEDGER_FIRST},
    {check_ledger_second, SELFCHECK_PASS_LEDGER_SECOND},
    {check_locus_first, SELFCHECK_PASS_LOCUS_FIRST},
    {check_locus_second, SELFCHECK_PASS_LOCUS_SECOND},
    {check_locks_first, SELFCHECK_PASS_LOCKS_FIRST},
    {check_locks_second, SELFCHECK_PASS_LOCKS_SECOND},
    {check_entry_first, SELFCHECK_PASS_ENTRY_FIRST},
    {check_entry_second, SELFCHECK_PASS_ENTRY_SECOND},
};

#define SELFCHECK_COUNT ((uint32_t)(sizeof(k_selfchecks) / sizeof(k_selfchecks[0])))

// noipa keeps callers from learning that this never returns, which would drop the trap
// SELFCHECK_HALT() places after each call.
__attribute__((noinline, noipa)) void rom_handoff_selfcheck_fail(void) {
    rom_err_fail_ext(ROM_ERR_HANDOFF_SELFCHECK_FAILED);
}

uint32_t rom_handoff_selfcheck(void) {
    g_selfcheck_seen = 0u;
    uint32_t token = 0u;
    // i advances through a laundered copy, so the compiler can neither derive it from
    // g_selfcheck_seen nor replace it with the trip count after the loop.
    uint32_t i = 0u;
    while (i < SELFCHECK_COUNT) {
        const uint32_t got = k_selfchecks[i].eval();
        // The compare uses a laundered copy, so the token adds what the check returned.
        if (harden_u32(got) != k_selfchecks[i].pass) {
            SELFCHECK_HALT();
        }
        token = token + got;
        g_selfcheck_seen = g_selfcheck_seen + 1u;
        if (g_selfcheck_seen != harden_u32(i) + 1u) {
            SELFCHECK_HALT();
        }
        i = harden_u32(i) + 1u;
    }
    // The tally catches a loop left early, which every per-iteration compare missed.
    const uint32_t count = harden_u32(SELFCHECK_COUNT);
    if (i != count || g_selfcheck_seen != count) {
        SELFCHECK_HALT();
    }
    // A forced per-check compare leaves a wrong token, which this compare catches.
    if (harden_u32(token) != HANDOFF_TOKEN_EXPECT) {
        SELFCHECK_HALT();
    }
    return token;
}
