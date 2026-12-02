/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_hmac.h"

#include <assert.h>
#include <string.h>

#include "hmac_sha256.h"

fake_hmac_t g_hmac;

void fake_hmac_reset(void) {
    memset(&g_hmac, 0, sizeof(g_hmac));
}

void fake_hmac_fail(uint32_t call, fake_hmac_fault_e fault) {
    assert(call < FAKE_HMAC_MAX_STEPS && fault != FAKE_HMAC_OK);
    g_hmac.steps[call].scripted = 1;
    g_hmac.steps[call].fault = fault;
}

void fake_hmac_digest(uint32_t call, const uint8_t digest[32]) {
    assert(call < FAKE_HMAC_MAX_STEPS);
    g_hmac.steps[call].scripted = 1;
    g_hmac.steps[call].fault = FAKE_HMAC_OK;
    memcpy(g_hmac.steps[call].digest, digest, 32u);
}

int fake_hmac_fault_rc(fake_hmac_fault_e fault) {
    switch (fault) {
    case FAKE_HMAC_TIMEOUT:
        return HMAC_ERR_TIMEOUT;
    case FAKE_HMAC_ERR:
        return HMAC_ERR_REJECTED;
    case FAKE_HMAC_FIFO_TIMEOUT:
        return HMAC_ERR_FIFO_TIMEOUT;
    case FAKE_HMAC_OK:
        break;
    }
    return 0;
}

static int run_step(const uint8_t *data, uint32_t len, uint8_t *digest) {
    const uint32_t call = g_hmac.calls++;
    g_hmac.last_data = data;
    g_hmac.last_len = len;

    const fake_hmac_step_t *step =
        call < FAKE_HMAC_MAX_STEPS && g_hmac.steps[call].scripted ? &g_hmac.steps[call] : NULL;
    if (step != NULL && step->fault != FAKE_HMAC_OK) {
        return fake_hmac_fault_rc(step->fault);
    }
    memcpy(digest, step != NULL ? step->digest : g_hmac.default_digest, 32u);
    return 0;
}

int sha256(const uint8_t *data, uint32_t len, uint8_t *digest) {
    ++g_hmac.sha_calls;
    g_hmac.last_key_len = 0u;
    return run_step(data, len, digest);
}

int hmac_sha256(const uint8_t *key, uint32_t key_len, const uint8_t *data, uint32_t data_len,
                uint8_t *digest) {
    ++g_hmac.hmac_calls;
    if (key_len > FAKE_HMAC_MAX_KEY) {
        ++g_hmac.calls;
        return HMAC_ERR_KEY_LENGTH;
    }
    memcpy(g_hmac.last_key, key, key_len);
    g_hmac.last_key_len = key_len;
    return run_step(data, data_len, digest);
}
