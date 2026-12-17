/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_rom_deps.h"

#include <string.h>

#include "aes_driver.h"
#include "kdf.h"
#include "key_digests.h"
#include "lifecycle.h"
#include "oca_boot.h"
#include "sep_entropy.h"

fake_rom_deps_t g_rom;
uint8_t fake_rom_key_digests[NUM_PUBLIC_KEY_DIGESTS][32];
uint8_t fake_pqc_rom_key_digests[NUM_PQC_PUBLIC_KEY_DIGESTS][32];

const public_key_info_t public_key_digests[NUM_PUBLIC_KEY_DIGESTS] = {
    {fake_rom_key_digests[0]}, {fake_rom_key_digests[1]}, {fake_rom_key_digests[2]},
    {fake_rom_key_digests[3]}, {fake_rom_key_digests[4]}, {fake_rom_key_digests[5]},
};
const public_key_info_t pqc_public_key_digests[NUM_PQC_PUBLIC_KEY_DIGESTS] = {
    {fake_pqc_rom_key_digests[0]}, {fake_pqc_rom_key_digests[1]}, {fake_pqc_rom_key_digests[2]},
    {fake_pqc_rom_key_digests[3]}, {fake_pqc_rom_key_digests[4]}, {fake_pqc_rom_key_digests[5]},
};

void fake_rom_deps_reset(void) {
    memset(&g_rom, 0, sizeof(g_rom));
    memset(fake_rom_key_digests, 0, sizeof(fake_rom_key_digests));
    memset(fake_pqc_rom_key_digests, 0, sizeof(fake_pqc_rom_key_digests));
    g_rom.lc_valid = true;
}

uint32_t lc_read_state(void) {
    return g_rom.lc_state;
}

bool lc_state_is_valid(uint32_t lc_state) {
    (void)lc_state;
    return g_rom.lc_valid;
}

bool lc_state_enforces_secure_boot(uint32_t lc_state) {
    (void)lc_state;
    return g_rom.lc_enforces_secure_boot;
}

bool lc_state_follows_debug_lock(uint32_t lc_state) {
    (void)lc_state;
    return g_rom.lc_follows_debug_lock;
}

bool chiplet_debug_disabled(void) {
    return g_rom.debug_disabled;
}

bool sboot_dis_disabled(void) {
    return g_rom.sboot_dis;
}

void vrec_set_classic(void) {
    ++g_rom.vrec_classic_sets;
}

void vrec_set_pqc(void) {
    ++g_rom.vrec_pqc_sets;
}

int sep_entropy_init(void) {
    ++g_rom.entropy_calls;
    return g_rom.entropy_rc;
}

int aes_init(void) {
    ++g_rom.aes_init_calls;
    return g_rom.aes_init_rc;
}

int aes_cbc_decrypt(uint8_t *data, uint32_t len, const uint8_t *key, uint32_t key_bytes,
                    const uint8_t *iv) {
    (void)data;
    (void)len;
    (void)iv;
    ++g_rom.aes_decrypt_calls;
    g_rom.aes_key = key;
    g_rom.aes_key_bytes = key_bytes;
    return g_rom.aes_decrypt_rc;
}

int aes_pkcs7_strip(const uint8_t *data, uint32_t len, uint32_t *out_len) {
    (void)data;
    (void)len;
    ++g_rom.aes_strip_calls;
    if (g_rom.aes_strip_rc == 0) {
        *out_len = g_rom.aes_strip_len;
    }
    return g_rom.aes_strip_rc;
}

int oca_derive_payload_key(const uint8_t *secret, uint32_t secret_len, const uint8_t *kdf_input,
                           uint32_t key_bits, uint8_t *out_key) {
    (void)secret_len;
    (void)kdf_input;
    ++g_rom.kdf_calls;
    g_rom.kdf_secret = secret;
    g_rom.kdf_out_key = out_key;
    g_rom.kdf_key_bits = key_bits;
    const uint32_t key_bytes = key_bits / 8u <= sizeof(g_rom.kdf_key) ? key_bits / 8u : 0u;
    if (g_rom.kdf_rc != 0) {
        memset(out_key, 0, key_bytes);
        return g_rom.kdf_rc;
    }
    memcpy(out_key, g_rom.kdf_key, key_bytes);
    return 0;
}
