/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

#include "fake_abr_drv.h"

#include <string.h>

fake_abr_drv_t g_abr_drv;

void fake_abr_drv_reset(void) {
    memset(&g_abr_drv, 0, sizeof(g_abr_drv));
    g_abr_drv.identity_rc = ABR_DRV_OK;
    g_abr_drv.release_rc = ABR_DRV_OK;
    g_abr_drv.zeroize_rc = ABR_DRV_OK;
    g_abr_drv.verify_rc = ABR_DRV_OK;
    g_abr_drv.verdict_pass = 1;
    g_abr_drv.diag.stage = ABR_DRV_STAGE_DONE;
}

int abr_drv_release_reset(void) {
    ++g_abr_drv.release_calls;
    return g_abr_drv.release_rc;
}

int abr_drv_check_identity(void) {
    ++g_abr_drv.identity_calls;
    return g_abr_drv.identity_rc;
}

int abr_drv_zeroize(void) {
    ++g_abr_drv.zeroize_calls;
    return g_abr_drv.zeroize_rc;
}

int abr_mldsa87_verify(const uint8_t *public_key, const uint8_t *signature, const uint8_t *message,
                       uint32_t message_len, uint32_t pass_token, uint32_t *verdict,
                       abr_drv_diag_t *diag) {
    ++g_abr_drv.verify_calls;
    g_abr_drv.last_public_key = public_key;
    g_abr_drv.last_signature = signature;
    g_abr_drv.last_message = message;
    g_abr_drv.last_message_len = message_len;
    g_abr_drv.last_pass_token = pass_token;
    g_abr_drv.last_diag_null = diag == NULL;
    *verdict = g_abr_drv.verdict_pass ? pass_token : g_abr_drv.verdict_value;
    if (diag != NULL) {
        *diag = g_abr_drv.diag;
    }
    return g_abr_drv.verify_rc;
}
