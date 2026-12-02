/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_otbn.h"

#include <assert.h>
#include <string.h>

#include "rsa_verify.h"

fake_otbn_t g_otbn;

void fake_otbn_reset(void) {
    memset(&g_otbn, 0, sizeof(g_otbn));
}

void fake_otbn_result(uint32_t call, int rc) {
    assert(call < FAKE_OTBN_MAX_STEPS);
    g_otbn.scripted[call] = 1;
    g_otbn.steps[call] = rc;
}

int rsa_3072_verify(const uint8_t *digest, const uint8_t *signature, const uint8_t *modulus) {
    const uint32_t call = g_otbn.calls++;
    memcpy(g_otbn.last_digest, digest, sizeof(g_otbn.last_digest));
    memcpy(g_otbn.last_signature, signature, sizeof(g_otbn.last_signature));
    memcpy(g_otbn.last_modulus, modulus, sizeof(g_otbn.last_modulus));
    if (call < FAKE_OTBN_MAX_STEPS && g_otbn.scripted[call]) {
        return g_otbn.steps[call];
    }
    return g_otbn.default_rc;
}
