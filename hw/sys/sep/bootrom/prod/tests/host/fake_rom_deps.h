/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Function-level stand-ins for the remaining ROM services the platform callbacks
// call: lifecycle.h, sep_entropy.h, aes_driver.h, kdf.h and the key_digests.h
// table. The lifecycle predicates return the scripted answer whatever state they
// are given. After reset the part is in a valid lifecycle state that does not
// enforce secure boot, every driver call succeeds, and no ROM key digest is set.

#ifndef FAKE_ROM_DEPS_H
#define FAKE_ROM_DEPS_H

#include <stdbool.h>
#include <stdint.h>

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
} fake_rom_deps_t;

extern fake_rom_deps_t g_rom;

// Also clears public_key_digests.
void fake_rom_deps_reset(void);

#endif // FAKE_ROM_DEPS_H
