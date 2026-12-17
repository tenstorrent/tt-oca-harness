/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// RSA-3072 signature verification for OROM.
//
// Uses OTBN coprocessor for modular exponentiation and verifies
// PKCS#1 v1.5 padding with SHA-256 digest.

#pragma once

#include <stdint.h>

// rsa_3072_verify results. RSA_VERIFY_OK is the only pass and RSA_VERIFY_MISMATCH
// the only signature that is simply wrong: both PKCS#1 v1.5 comparisons rejected
// it. Every other value is a fault in OTBN or in the comparison, which a signature
// cannot cause: the OTBN driver's OTBN_ERR_* codes (negative) pass through, and
// the faults found here are the positive values below.
enum {
    RSA_VERIFY_OK = 0,
    RSA_VERIFY_MISMATCH = 1,
    // DMEM still held the signature after the modexp: no modexp ran.
    RSA_VERIFY_INOUT_UNCHANGED = 2,
    // Exactly one of the two comparisons returned its pass token.
    RSA_VERIFY_SINGLE_TOKEN = 3,
    // A comparison returned a value that is neither its pass token nor zero.
    RSA_VERIFY_BAD_TOKEN = 4,
};

// Verify an RSA-3072 signature over a SHA-256 digest.
//
// Parameters:
//   digest     - 32 bytes, SHA-256 digest of the TBS region (standard byte order)
//   signature  - 384 bytes, RSA-3072 signature (big-endian byte order)
//   modulus    - 384 bytes, RSA-3072 public key modulus (big-endian byte order)
//
// Returns one of the results above.
int rsa_3072_verify(const uint8_t *digest, const uint8_t *signature, const uint8_t *modulus);
