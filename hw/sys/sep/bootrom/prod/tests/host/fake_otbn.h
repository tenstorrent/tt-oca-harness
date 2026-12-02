/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Function-level stand-in for rsa_verify.h, linked in place of rsa_verify.c and the
// OTBN driver beneath it. Call n returns steps[n] when scripted, otherwise
// default_rc. The record keeps copies of the last call's inputs.

#ifndef FAKE_OTBN_H
#define FAKE_OTBN_H

#include <stdint.h>

#define FAKE_OTBN_MAX_STEPS 8u

typedef struct {
    // --- script --------------------------------------------------------------
    int scripted[FAKE_OTBN_MAX_STEPS];
    int steps[FAKE_OTBN_MAX_STEPS]; // rsa_3072_verify return value, by call number
    int default_rc;                 // 0 (signature valid) after reset

    // --- record --------------------------------------------------------------
    uint32_t calls;
    uint8_t last_digest[32];
    uint8_t last_signature[384];
    uint8_t last_modulus[384];
} fake_otbn_t;

extern fake_otbn_t g_otbn;

void fake_otbn_reset(void);

// Script call number `call` (0-based) to return `rc`.
void fake_otbn_result(uint32_t call, int rc);

#endif // FAKE_OTBN_H
