/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Verified-class record and the check run after the validator accepts a manifest.
//
// The validator reports one verdict for the whole manifest, and inside it a
// signature callback's success is a single comparison: one fault there would turn
// a refused signature into an accepted manifest. plat_verify_signature therefore
// also writes a record word for its class, and only after that class's own
// redundant verdict check. Once the validator accepts, the record has to name
// exactly the classes the manifest enforces, and the validator's context has to
// agree, so a skipped or faulted signature check shows as a disagreement and halts.
// The device posture is read again here, outside the validator, so a determination
// of "not in force" on a part whose posture mandates secure boot halts too.

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "errors.h"
#include "harden.h"
#include "oca_boot.h"
#include "oca_layout.h"

// Record word encodings: neither is 0 or all-ones, and each is the other's
// complement, so no single bit flip turns one into the other.
#define VREC_SET 0x5AC3963Cu
#define VREC_CLEAR (~VREC_SET)

static volatile uint32_t s_classic_word = VREC_CLEAR;
static volatile uint32_t s_pqc_word = VREC_CLEAR;

void vrec_set_classic(void) {
    s_classic_word = VREC_SET;
}

void vrec_set_pqc(void) {
    s_pqc_word = VREC_SET;
}

// 1 for exactly `yes`, 0 for exactly `no`, and 3 for anything else.
static uint32_t decode(uint32_t word, uint32_t yes, uint32_t no) {
    return word == yes ? 1u : (word == no ? 0u : 3u);
}

// The classes the record and the context agree were verified, or VREC_INCOHERENT
// with the disagreement in the bits above. The inputs are read by the caller, so
// a second call can be fed laundered copies.
#define VREC_INCOHERENT 0x80000000u

static uint32_t evaluate(uint8_t control, uint32_t classic_word, uint32_t pqc_word,
                         uint32_t enabled, uint32_t enforce_classic, uint32_t enforce_pqc,
                         uint32_t authenticated, uint32_t posture) {
    const uint32_t rec_classic = decode(classic_word, VREC_SET, VREC_CLEAR);
    const uint32_t rec_pqc = decode(pqc_word, VREC_SET, VREC_CLEAR);
    const uint32_t in_force = decode(enabled, OCA_SECURE_TRUE, OCA_SECURE_FALSE);
    const uint32_t mandated = decode(posture, OCA_SECURE_TRUE, OCA_SECURE_FALSE);
    // The diagnostic word: control byte, record decodes, the secure-boot state and
    // the device posture.
    const uint32_t raw = (uint32_t)control | (rec_classic << 8) | (rec_pqc << 10) |
                         (in_force << 12) | (mandated << 14);

    if (mandated == 3u || (mandated == 1u && in_force != 1u)) {
        return VREC_INCOHERENT | raw;
    }
    if (in_force == 0u) {
        // Without secure boot no signature was verified, so no class is recorded.
        if (rec_classic != 0u || rec_pqc != 0u) {
            return VREC_INCOHERENT | raw;
        }
        return 0u;
    }
    if (in_force != 1u) {
        return VREC_INCOHERENT | raw;
    }
    const uint32_t want_classic = (control & OCA_SECURE_BOOT_CLASSIC_BIT) != 0u ? 1u : 0u;
    const uint32_t want_pqc = (control & OCA_SECURE_BOOT_PQC_BIT) != 0u ? 1u : 0u;
    if (rec_classic != want_classic || rec_pqc != want_pqc ||
        decode(enforce_classic, OCA_SECURE_TRUE, OCA_SECURE_FALSE) != want_classic ||
        decode(enforce_pqc, OCA_SECURE_TRUE, OCA_SECURE_FALSE) != want_pqc ||
        authenticated != OCA_SECURE_TRUE) {
        return VREC_INCOHERENT | raw;
    }
    return (want_classic != 0u ? OCA_SIG_CLASS_CLASSIC : 0u) |
           (want_pqc != 0u ? OCA_SIG_CLASS_PQC : 0u);
}

// Whether the device alone puts secure boot in force: the validator's precedence
// without the manifest's bit, which can only add enforcement. An unwired reporter
// leaves it in force, as in the library.
static uint32_t device_posture(const oca_callbacks_t *cb) {
    if (cb != NULL && cb->is_secure_boot_disabled != NULL &&
        cb->is_secure_boot_disabled() == OCA_SECURE_TRUE) {
        return OCA_SECURE_FALSE;
    }
    if (cb != NULL && cb->is_secure_boot_active != NULL) {
        return (uint32_t)cb->is_secure_boot_active();
    }
    return OCA_SECURE_TRUE;
}

oca_result_t rom_oca_validate_manifest(const uint8_t *body, size_t body_size,
                                       const oca_callbacks_t *cb, oca_validation_context_t *vctx,
                                       uint8_t *sig_classes) {
    s_classic_word = VREC_CLEAR;
    s_pqc_word = VREC_CLEAR;
    const oca_result_t r = oca_validate_manifest(body, body_size, cb, vctx);
    if (r != OCA_OK) {
        return r;
    }

    const uint8_t control = body[OCA_OFF_SECURE_BOOT_CONTROL];
    const uint32_t first =
        evaluate(control, s_classic_word, s_pqc_word, vctx->secure_boot_enabled,
                 vctx->secure_boot_enforce_classic, vctx->secure_boot_enforce_pqc,
                 vctx->secure_boot_authenticated, device_posture(cb));
    const uint32_t second = evaluate(
        (uint8_t)harden_u32(control), harden_u32(s_classic_word), harden_u32(s_pqc_word),
        harden_u32(vctx->secure_boot_enabled), harden_u32(vctx->secure_boot_enforce_classic),
        harden_u32(vctx->secure_boot_enforce_pqc), harden_u32(vctx->secure_boot_authenticated),
        harden_u32(device_posture(cb)));
    const uint32_t first2 = harden_u32(first);
    const uint32_t second2 = harden_u32(second);
    if ((first & VREC_INCOHERENT) != 0u || first != second) {
        rom_verdict_incoherent_halt(first & ~VREC_INCOHERENT);
    }
    if ((first2 & VREC_INCOHERENT) != 0u || first2 != second2) {
        return OCA_FAIL_SIGNATURE;
    }
    *sig_classes = (uint8_t)first2;
    return OCA_OK;
}
