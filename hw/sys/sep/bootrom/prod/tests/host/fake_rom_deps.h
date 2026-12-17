/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Function-level stand-ins for the remaining ROM services the platform callbacks
// call: lifecycle.h, sep_entropy.h, aes_driver.h, kdf.h, the key_digests.h tables
// and the verified-class record setters. The lifecycle predicates return the
// scripted answer whatever state they are given. After reset the part is in a valid
// lifecycle state that does not enforce secure boot, every driver call succeeds,
// no ROM key digest is set and no class is recorded as verified.

#ifndef FAKE_ROM_DEPS_H
#define FAKE_ROM_DEPS_H

#include <stdbool.h>
#include <stdint.h>

#include "key_digests.h"

typedef struct {
    // --- script --------------------------------------------------------------
    uint32_t lc_state;
    bool lc_valid;
    bool lc_enforces_secure_boot;
    bool lc_follows_debug_lock;
    bool debug_disabled; // chiplet_debug_disabled()
    bool sboot_dis;      // sboot_dis_disabled()
    int entropy_rc;
    int aes_init_rc;
    int aes_decrypt_rc;
    int aes_strip_rc;
    uint32_t aes_strip_len; // *out_len on success
    int kdf_rc;
    uint8_t kdf_key[32]; // derived key on success

    // --- record --------------------------------------------------------------
    uint32_t entropy_calls;
    uint32_t aes_init_calls;
    uint32_t aes_decrypt_calls;
    uint32_t aes_strip_calls;
    uint32_t kdf_calls;
    uint32_t kdf_key_bits;
    uint32_t aes_key_bytes;
    // Where the last calls kept their key material, for checks made while those
    // buffers are still live.
    const uint8_t *kdf_secret;
    const uint8_t *kdf_out_key;
    const uint8_t *aes_key;
    uint32_t vrec_classic_sets; // vrec_set_classic(): a classical signature verified
    uint32_t vrec_pqc_sets;     // vrec_set_pqc(): a PQC signature verified
} fake_rom_deps_t;

extern fake_rom_deps_t g_rom;

// The digests the ROM key tables point at, one 32-byte buffer per slot. All zero
// is an empty slot.
extern uint8_t fake_rom_key_digests[NUM_PUBLIC_KEY_DIGESTS][32];
extern uint8_t fake_pqc_rom_key_digests[NUM_PQC_PUBLIC_KEY_DIGESTS][32];

// Also zeroes every ROM key digest.
void fake_rom_deps_reset(void);

#endif // FAKE_ROM_DEPS_H
