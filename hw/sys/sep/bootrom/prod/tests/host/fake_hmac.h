/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Function-level stand-in for hmac_sha256.h, linked in place of hmac_sha256.c.
//
// Calls to sha256() and hmac_sha256() share one call counter. A call with a scripted
// step takes that step's fault or digest; any other call succeeds with
// default_digest. Nothing is hashed: a test that needs a digest to match an anchor
// scripts that digest. The fake reports no status, including the WARN the driver
// emits on a FIFO timeout.

#ifndef FAKE_HMAC_H
#define FAKE_HMAC_H

#include <stdint.h>

#define FAKE_HMAC_MAX_STEPS 8u
#define FAKE_HMAC_MAX_KEY 32u

typedef enum {
    FAKE_HMAC_OK,
    FAKE_HMAC_TIMEOUT,     // the engine never signals completion
    FAKE_HMAC_ERR,         // INTR_STATE.hmac_err after start or process
    FAKE_HMAC_FIFO_TIMEOUT // the message FIFO never drains
} fake_hmac_fault_e;

typedef struct {
    int scripted;
    fake_hmac_fault_e fault;
    uint8_t digest[32];
} fake_hmac_step_t;

typedef struct {
    // --- script --------------------------------------------------------------
    fake_hmac_step_t steps[FAKE_HMAC_MAX_STEPS]; // indexed by call number
    uint8_t default_digest[32];

    // --- record --------------------------------------------------------------
    uint32_t calls;
    uint32_t sha_calls;
    uint32_t hmac_calls;
    const uint8_t *last_data;
    uint32_t last_len;
    uint8_t last_key[FAKE_HMAC_MAX_KEY];
    uint32_t last_key_len;
} fake_hmac_t;

extern fake_hmac_t g_hmac;

void fake_hmac_reset(void);

// Script call number `call` (0-based) to fail with `fault`.
void fake_hmac_fail(uint32_t call, fake_hmac_fault_e fault);
// Script call number `call` to succeed with `digest`.
void fake_hmac_digest(uint32_t call, const uint8_t digest[32]);

// The value the driver returns for `fault`; 0 for FAKE_HMAC_OK.
int fake_hmac_fault_rc(fake_hmac_fault_e fault);

#endif // FAKE_HMAC_H
