/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host stand-ins for the ROM's terminal halts (errors.h) and the status ring.
//
// A halt records what it was called with and longjmps out of the code under test
// to the FAKE_HALT_RUN that started it. A halt outside FAKE_HALT_RUN aborts the
// test. The halts emit no status words of their own: the status record holds only
// what the code under test reported.
//
// Locals the statement under FAKE_HALT_RUN modifies and the test reads afterwards
// must be volatile, as for any setjmp.

#ifndef FAKE_HALT_H
#define FAKE_HALT_H

#include <setjmp.h>
#include <stdint.h>

#define FAKE_STATUS_MAX_WORDS 64u

typedef enum {
    FAKE_HALT_NONE,
    FAKE_HALT_CRYPTO_FAULT, // rom_crypto_fault_halt
    FAKE_HALT_POSTURE,      // rom_posture_halt
    FAKE_HALT_VERDICT,      // rom_verdict_incoherent_halt
    FAKE_HALT_DMA_STUCK,    // rom_dma_stuck_halt
    FAKE_HALT_ERR_FAIL      // rom_err_fail_ext
} fake_halt_kind_e;

typedef struct {
    jmp_buf jmp;
    int armed;
    // --- record --------------------------------------------------------------
    uint32_t count;
    fake_halt_kind_e kind;
    uint32_t engine; // rom_crypto_fault_halt only
    uint32_t raw;    // all but rom_err_fail_ext
    uint32_t code;   // the fatal code the ROM halt ends with
    // Called at the halt, before it unwinds, while the halting caller's frame is live.
    void (*on_halt)(void);
} fake_halt_t;

typedef struct {
    uint32_t words[FAKE_STATUS_MAX_WORDS]; // as inserted into the ring
    uint32_t count;
    uint32_t dropped; // inserts past FAKE_STATUS_MAX_WORDS
    uint32_t inits;
} fake_status_t;

extern fake_halt_t g_halt;
extern fake_status_t g_status;

void fake_halt_reset(void);
void fake_status_reset(void);

// Run `stmt`; a halt during it returns here with g_halt.kind set.
#define FAKE_HALT_RUN(stmt) \
    do { \
        g_halt.armed = 1; \
        if (setjmp(g_halt.jmp) == 0) { \
            stmt; \
        } \
        g_halt.armed = 0; \
    } while (0)

// Index of the first recorded status word with this type and value, or -1.
int fake_status_find(uint8_t type, uint16_t value);

#endif // FAKE_HALT_H
