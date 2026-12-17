/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// AES-128-CBC decryption driver for OROM.
//
// Drives the OpenTitan AES IP for payload decryption.
// Register interface ported from fw/sep/tests/sep_aes_basic_smoke_test.
// Matches the ROM AES-128-CBC decryption helper semantics.

#pragma once

#include <stdint.h>

// aes_init and aes_cbc_decrypt results. AES_ERR_INPUT is an argument the engine
// cannot take, a length or a key length, which a manifest can cause. Every
// negative value is an engine fault, which it cannot.
enum {
    AES_OK = 0,
    AES_ERR_INPUT = 1,
    // SW_RESET_N did not read back with the AES released.
    AES_ERR_RESET = -1,
    // IDLE, INPUT_READY or OUTPUT_VALID never rose.
    AES_ERR_TIMEOUT = -2,
    // STATUS raised ALERT_RECOV_CTRL_UPDATE_ERR or ALERT_FATAL_FAULT.
    AES_ERR_ALERT = -3,
};

// Initialize AES: release from SW reset.
// Returns AES_OK or an engine fault.
int aes_init(void);

// Decrypt data[0..len) in place with AES-CBC. key_bytes selects the key length:
// 16 (AES-128) or 32 (AES-256); anything else is rejected rather than defaulted.
// len must be non-zero and a multiple of 16. Returns one of the results above.
int aes_cbc_decrypt(uint8_t *data, uint32_t len, const uint8_t *key, uint32_t key_bytes,
                    const uint8_t *iv);

// Validate and strip PKCS#7 padding, writing the recovered length to out_len.
// Returns 0 when the padding is well formed, non-zero otherwise.
int aes_pkcs7_strip(const uint8_t *data, uint32_t len, uint32_t *out_len);
