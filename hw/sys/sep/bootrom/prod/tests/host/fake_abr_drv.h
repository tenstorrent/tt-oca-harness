/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Function-level stand-in for abr_driver.h, linked in place of abr_driver.c by tests
// of the driver's callers. fake_abr.h fakes the register file beneath the real
// driver instead, so it can only produce outcomes the driver itself produces; this
// fake scripts any return code, verdict and diagnostic stage, including combinations
// the driver never returns together.
//
// After reset, abr_mldsa87_verify returns ABR_DRV_OK with *verdict == pass_token and
// diag->stage == ABR_DRV_STAGE_DONE.

#ifndef FAKE_ABR_DRV_H
#define FAKE_ABR_DRV_H

#include <stdint.h>

#include "abr_driver.h"

typedef struct {
    // --- script --------------------------------------------------------------
    int identity_rc;
    int release_rc;
    int zeroize_rc;
    int verify_rc;
    int verdict_pass; // *verdict = pass_token if set, else verdict_value
    uint32_t verdict_value;
    abr_drv_diag_t diag; // copied to *diag when diag is not NULL

    // --- record --------------------------------------------------------------
    uint32_t identity_calls;
    uint32_t release_calls;
    uint32_t zeroize_calls;
    uint32_t verify_calls;
    const uint8_t *last_public_key;
    const uint8_t *last_signature;
    const uint8_t *last_message;
    uint32_t last_message_len;
    uint32_t last_pass_token;
    int last_diag_null;
} fake_abr_drv_t;

extern fake_abr_drv_t g_abr_drv;

void fake_abr_drv_reset(void);

#endif // FAKE_ABR_DRV_H
