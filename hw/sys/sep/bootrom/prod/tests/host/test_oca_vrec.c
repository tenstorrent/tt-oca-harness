/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host tests for the verified-class record and the coherence check that
// rom_oca_validate_manifest() runs after the validator accepts a manifest.
//
// oca_validate_manifest() is replaced by a script: each call sets the record
// words a run of plat_verify_signature would have set, fills the validation
// context, and returns the scripted result. Consecutive calls stand for
// consecutive slot attempts.

#include <stdint.h>
#include <string.h>

#include "errors.h"
#include "fake_halt.h"
#include "oca_boot.h"
#include "oca_layout.h"
#include "unit_helpers.h"

int g_unit_total;
int g_unit_failed;
int g_unit_case_failed;

typedef struct {
    int set_classic;
    int set_pqc;
    oca_result_t rc;
    oca_secure_bool_t enabled;
    oca_secure_bool_t enforce_classic;
    oca_secure_bool_t enforce_pqc;
    oca_secure_bool_t authenticated;
} validate_step_t;

static validate_step_t s_step;
static uint32_t s_validate_calls;

oca_result_t oca_validate_manifest(const uint8_t *body, size_t body_length,
                                   const oca_callbacks_t *cb, oca_validation_context_t *ctx) {
    (void)body;
    (void)body_length;
    (void)cb;
    ++s_validate_calls;
    if (s_step.set_classic) vrec_set_classic();
    if (s_step.set_pqc) vrec_set_pqc();
    ctx->secure_boot_determined = OCA_SECURE_TRUE;
    ctx->secure_boot_enabled = s_step.enabled;
    ctx->secure_boot_enforce_classic = s_step.enforce_classic;
    ctx->secure_boot_enforce_pqc = s_step.enforce_pqc;
    ctx->secure_boot_authenticated = s_step.authenticated;
    return s_step.rc;
}

// The device posture the ROM reads again after the validator accepts.
static oca_secure_bool_t s_active;
static oca_secure_bool_t s_disabled;

static oca_secure_bool_t posture_active(void) {
    return s_active;
}

static oca_secure_bool_t posture_disabled(void) {
    return s_disabled;
}

static const oca_callbacks_t s_cb = {
    .is_secure_boot_active = posture_active,
    .is_secure_boot_disabled = posture_disabled,
};

static uint8_t s_body[OCA_OFF_SECURE_BOOT_CONTROL + 1u];
static oca_validation_context_t s_vctx;
static volatile oca_result_t s_rc;
static volatile uint8_t s_sig_classes;

static oca_secure_bool_t sb(int b) {
    return b ? OCA_SECURE_TRUE : OCA_SECURE_FALSE;
}

// A coherent secure-boot step for secure_boot_control `control`: the validator
// accepts, and verify_signature recorded exactly the enforced classes.
static void secure_step(uint8_t control) {
    const int classic = (control & OCA_SECURE_BOOT_CLASSIC_BIT) != 0u;
    const int pqc = (control & OCA_SECURE_BOOT_PQC_BIT) != 0u;
    s_body[OCA_OFF_SECURE_BOOT_CONTROL] = control;
    s_step = (validate_step_t){
        .set_classic = classic,
        .set_pqc = pqc,
        .rc = OCA_OK,
        .enabled = OCA_SECURE_TRUE,
        .enforce_classic = sb(classic),
        .enforce_pqc = sb(pqc),
        .authenticated = OCA_SECURE_TRUE,
    };
}

// A boot without secure boot in force: no signature verified, nothing enforced.
static void unsigned_step(uint8_t control) {
    s_body[OCA_OFF_SECURE_BOOT_CONTROL] = control;
    s_step = (validate_step_t){
        .rc = OCA_OK,
        .enabled = OCA_SECURE_FALSE,
        .enforce_classic = OCA_SECURE_FALSE,
        .enforce_pqc = OCA_SECURE_FALSE,
        .authenticated = OCA_SECURE_FALSE,
    };
}

static void call_validate(void) {
    memset(&s_vctx, 0, sizeof(s_vctx));
    uint8_t classes = 0xEEu;
    s_rc = rom_oca_validate_manifest(s_body, sizeof(s_body), &s_cb, &s_vctx, &classes);
    s_sig_classes = classes;
}

void test_fixture_reset(void) {
    fake_halt_reset();
    memset(s_body, 0, sizeof(s_body));
    memset(&s_step, 0, sizeof(s_step));
    s_validate_calls = 0;
    s_active = OCA_SECURE_FALSE;
    s_disabled = OCA_SECURE_FALSE;
    s_rc = OCA_OK;
    s_sig_classes = 0xEEu;
}

// 1 if `call` returned, 0 if a halt ended it.
static int run_until_halt(void (*call)(void)) {
    volatile int returned = 0;
    FAKE_HALT_RUN(call(); returned = 1);
    return returned;
}

static void expect_accepted(uint8_t sig_classes) {
    ASSERT_EQ_INT(run_until_halt(call_validate), 1);
    ASSERT_EQ_INT(g_halt.count, 0);
    ASSERT_EQ_INT(s_rc, OCA_OK);
    ASSERT_EQ_INT(s_sig_classes, sig_classes);
}

static void expect_incoherent(void) {
    ASSERT_EQ_INT(run_until_halt(call_validate), 0);
    ASSERT_EQ_INT(g_halt.count, 1);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_VERDICT);
    ASSERT_EQ_INT(g_halt.code, ROM_ERR_VERDICT_INCOHERENT);
}

TEST(classical_secure_boot_reports_classical) {
    secure_step(0x03u);
    expect_accepted(OCA_SIG_CLASS_CLASSIC);
    ASSERT_EQ_INT(s_validate_calls, 1);
}

TEST(pqc_secure_boot_reports_pqc) {
    secure_step(0x05u);
    expect_accepted(OCA_SIG_CLASS_PQC);
}

TEST(hybrid_secure_boot_reports_both) {
    secure_step(0x07u);
    expect_accepted(OCA_SIG_CLASS_CLASSIC | OCA_SIG_CLASS_PQC);
}

TEST(unsigned_boot_reports_no_class) {
    static const uint8_t controls[] = {0x00u, 0x02u, 0x04u, 0x06u};
    for (uint32_t i = 0; i < sizeof(controls) / sizeof(controls[0]); ++i) {
        test_fixture_reset();
        unsigned_step(controls[i]);
        expect_accepted(0u);
    }
}

TEST(missing_record_word_halts) {
    secure_step(0x03u);
    s_step.set_classic = 0;
    expect_incoherent();

    test_fixture_reset();
    secure_step(0x05u);
    s_step.set_pqc = 0;
    expect_incoherent();
}

TEST(hybrid_with_one_record_word_halts) {
    secure_step(0x07u);
    s_step.set_classic = 0;
    expect_incoherent();

    test_fixture_reset();
    secure_step(0x07u);
    s_step.set_pqc = 0;
    expect_incoherent();
}

TEST(extra_record_word_halts) {
    secure_step(0x03u);
    s_step.set_pqc = 1;
    expect_incoherent();

    test_fixture_reset();
    secure_step(0x05u);
    s_step.set_classic = 1;
    expect_incoherent();
}

TEST(record_word_without_secure_boot_halts) {
    unsigned_step(0x02u);
    s_step.set_classic = 1;
    expect_incoherent();

    test_fixture_reset();
    unsigned_step(0x04u);
    s_step.set_pqc = 1;
    expect_incoherent();
}

TEST(context_enforcement_disagreement_halts) {
    static const oca_secure_bool_t corrupt = 0xA5A5A5A4u;
    for (int c = 0; c < 4; ++c) {
        test_fixture_reset();
        secure_step(0x03u);
        switch (c) {
        case 0:
            s_step.enforce_classic = OCA_SECURE_FALSE;
            break;
        case 1:
            s_step.enforce_pqc = OCA_SECURE_TRUE;
            break;
        case 2:
            s_step.enforce_classic = corrupt;
            break;
        default:
            s_step.enforce_pqc = corrupt;
            break;
        }
        expect_incoherent();
    }
}

TEST(control_byte_disagreement_halts) {
    // The validator's context and the record agree, but the staged
    // secure_boot_control names a different class set.
    secure_step(0x03u);
    s_body[OCA_OFF_SECURE_BOOT_CONTROL] = 0x07u;
    expect_incoherent();

    test_fixture_reset();
    secure_step(0x07u);
    s_body[OCA_OFF_SECURE_BOOT_CONTROL] = 0x05u;
    expect_incoherent();
}

TEST(unauthenticated_secure_boot_halts) {
    static const oca_secure_bool_t values[] = {OCA_SECURE_FALSE, 0u, 0xA5A5A5A4u};
    for (uint32_t i = 0; i < sizeof(values) / sizeof(values[0]); ++i) {
        test_fixture_reset();
        secure_step(0x03u);
        s_step.authenticated = values[i];
        expect_incoherent();
    }
}

TEST(corrupt_secure_boot_enabled_halts) {
    secure_step(0x03u);
    s_step.enabled = 0xA5A5A5A4u;
    expect_incoherent();
}

TEST(unsigned_boot_on_a_mandating_posture_halts) {
    s_active = OCA_SECURE_TRUE;
    unsigned_step(0x00u);
    expect_incoherent();
}

TEST(unsigned_boot_with_secure_boot_disabled_is_accepted) {
    s_active = OCA_SECURE_TRUE;
    s_disabled = OCA_SECURE_TRUE;
    unsigned_step(0x00u);
    expect_accepted(0u);
}

TEST(secure_boot_on_a_mandating_posture_is_accepted) {
    s_active = OCA_SECURE_TRUE;
    secure_step(0x03u);
    expect_accepted(OCA_SIG_CLASS_CLASSIC);
}

TEST(corrupt_posture_halts) {
    s_active = (oca_secure_bool_t)0xA5A5A5A4u;
    secure_step(0x03u);
    expect_incoherent();
}

TEST(validator_failure_passes_through_unchecked) {
    secure_step(0x07u);
    s_step.set_classic = 0;
    s_step.rc = OCA_FAIL_SIGNATURE;
    ASSERT_EQ_INT(run_until_halt(call_validate), 1);
    ASSERT_EQ_INT(g_halt.count, 0);
    ASSERT_EQ_INT(s_rc, OCA_FAIL_SIGNATURE);
    ASSERT_EQ_INT(s_sig_classes, 0xEEu);
}

TEST(word_set_before_validation_does_not_count) {
    secure_step(0x03u);
    s_step.set_classic = 0;
    vrec_set_classic();
    expect_incoherent();
}

TEST(word_from_a_failed_slot_does_not_survive) {
    secure_step(0x03u);
    s_step.rc = OCA_FAIL_SIGNATURE;
    ASSERT_EQ_INT(run_until_halt(call_validate), 1);
    ASSERT_EQ_INT(s_rc, OCA_FAIL_SIGNATURE);

    secure_step(0x03u);
    s_step.set_classic = 0;
    expect_incoherent();
    ASSERT_EQ_INT(s_validate_calls, 2);
}

TEST(pqc_word_from_a_failed_hybrid_slot_does_not_survive) {
    // PQC verified, then the classical verify failed in the same slot.
    secure_step(0x07u);
    s_step.set_classic = 0;
    s_step.rc = OCA_FAIL_SIGNATURE;
    ASSERT_EQ_INT(run_until_halt(call_validate), 1);
    ASSERT_EQ_INT(s_rc, OCA_FAIL_SIGNATURE);

    secure_step(0x03u);
    expect_accepted(OCA_SIG_CLASS_CLASSIC);
}

int main(void) {
    RUN_TEST(classical_secure_boot_reports_classical);
    RUN_TEST(pqc_secure_boot_reports_pqc);
    RUN_TEST(hybrid_secure_boot_reports_both);
    RUN_TEST(unsigned_boot_reports_no_class);
    RUN_TEST(missing_record_word_halts);
    RUN_TEST(hybrid_with_one_record_word_halts);
    RUN_TEST(extra_record_word_halts);
    RUN_TEST(record_word_without_secure_boot_halts);
    RUN_TEST(context_enforcement_disagreement_halts);
    RUN_TEST(control_byte_disagreement_halts);
    RUN_TEST(unauthenticated_secure_boot_halts);
    RUN_TEST(corrupt_secure_boot_enabled_halts);
    RUN_TEST(unsigned_boot_on_a_mandating_posture_halts);
    RUN_TEST(unsigned_boot_with_secure_boot_disabled_is_accepted);
    RUN_TEST(secure_boot_on_a_mandating_posture_is_accepted);
    RUN_TEST(corrupt_posture_halts);
    RUN_TEST(validator_failure_passes_through_unchecked);
    RUN_TEST(word_set_before_validation_does_not_count);
    RUN_TEST(word_from_a_failed_slot_does_not_survive);
    RUN_TEST(pqc_word_from_a_failed_hybrid_slot_does_not_survive);
    return unit_report();
}
