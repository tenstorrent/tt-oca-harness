/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host tests for the OCA validator platform callbacks in oca_platform.c, against
// the MMIO, fuse, crypto-driver, halt and status fakes.

#include <stdint.h>
#include <string.h>

#include "errors.h"
#include "fake_abr.h"
#include "fake_abr_drv.h"
#include "fake_fuses.h"
#include "fake_halt.h"
#include "fake_hmac.h"
#include "fake_otbn.h"
#include "fake_rom_deps.h"
#include "key_digests.h"
#include "oca_platform.h"
#include "sep_efuse_map.h"
#include "unit_helpers.h"

int g_unit_total;
int g_unit_failed;
int g_unit_case_failed;

#define RSA_PUBKEY_BYTES 388u
#define ROM_KEY_SLOT 0u
#define OTP_KEY_SLOT 16u // CHIPLET_PUBK_HASH0

static const fake_hmac_fault_e k_hmac_faults[] = {FAKE_HMAC_TIMEOUT, FAKE_HMAC_ERR,
                                                  FAKE_HMAC_FIFO_TIMEOUT};
#define NUM_HMAC_FAULTS (sizeof(k_hmac_faults) / sizeof(k_hmac_faults[0]))

static const oca_callbacks_t *s_cb;
static uint8_t s_pubkey[RSA_PUBKEY_BYTES];
static uint8_t s_signature[384];
static uint8_t s_signed_region[64];
static uint8_t s_anchor[32];
static uint8_t s_select[16];
static oca_crypto_blob_t s_key;
static oca_crypto_blob_t s_sig;

// A RAW RSA-3072 key with the F4 exponent, and the slot that names it.
static void key_setup(uint32_t slot) {
    for (uint32_t i = 0; i < 384u; ++i) s_pubkey[i] = (uint8_t)(i * 7u + 1u);
    s_pubkey[384] = 0x00u;
    s_pubkey[385] = 0x01u;
    s_pubkey[386] = 0x00u;
    s_pubkey[387] = 0x01u;
    s_key = (oca_crypto_blob_t){
        .bytes = s_pubkey,
        .field_length = RSA_PUBKEY_BYTES,
        .kind = OCA_BLOB_PUBLIC_KEY,
        .encoding = OCA_ENCODING_RAW,
        .primitive_type = OCA_PRIMITIVE_RSA_3072_PKCS1V15_SHA256,
        .key_algorithm = OCA_KEY_ALGO_CLASSIC,
    };
    s_sig = s_key;
    s_sig.bytes = s_signature;
    s_sig.field_length = sizeof(s_signature);
    s_sig.kind = OCA_BLOB_SIGNATURE;
    memset(s_select, 0, sizeof(s_select));
    s_select[slot / 8u] = (uint8_t)(1u << (slot % 8u));
}

// Each fault iteration starts from clean engine and halt records.
static void fault_reset(fake_hmac_fault_e fault) {
    fake_hmac_reset();
    fake_halt_reset();
    fake_hmac_fail(0, fault);
}

// 1 if `call` returned, 0 if a halt ended it.
static int run_until_halt(void (*call)(void)) {
    volatile int returned = 0;
    FAKE_HALT_RUN(call(); returned = 1);
    return returned;
}

// Run `call` once under each HMAC fault. Each run must end in the HMAC fault
// halt carrying the driver's error, never in a result a caller could treat as a
// slot failure.
static void expect_hmac_halt_on_each_fault(void (*call)(void)) {
    for (uint32_t f = 0; f < NUM_HMAC_FAULTS; ++f) {
        fault_reset(k_hmac_faults[f]);
        if (run_until_halt(call)) {
            UNIT_FAIL("returned under fault %u", (unsigned)k_hmac_faults[f]);
        }
        ASSERT_EQ_INT(g_halt.count, 1);
        ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_CRYPTO_FAULT);
        ASSERT_EQ_INT(g_halt.engine, ROM_ENGINE_HMAC);
        ASSERT_EQ_INT(g_halt.raw, (uint32_t)fake_hmac_fault_rc(k_hmac_faults[f]));
        ASSERT_EQ_INT(g_halt.code, ROM_ERR_CRYPTO_HW_FAULT_HMAC);
    }
}

void test_fixture_reset(void) {
    fake_abr_reset();
    fake_abr_drv_reset();
    fake_fuses_reset();
    fake_halt_reset();
    fake_status_reset();
    fake_hmac_reset();
    fake_otbn_reset();
    fake_rom_deps_reset();
    s_cb = sep_oca_callbacks();
}

TEST(sha256_returns_the_engine_digest) {
    static const uint8_t msg[] = {0x61, 0x62, 0x63};
    uint8_t want[32];
    uint8_t got[32];
    memset(want, 0x5A, sizeof(want));
    fake_hmac_digest(0, want);

    ASSERT_EQ_INT(s_cb->sha256(msg, sizeof(msg), got), OCA_OK);
    ASSERT_MEM_EQ(got, want, sizeof(want));
    ASSERT_EQ_INT(g_hmac.sha_calls, 1);
    ASSERT_TRUE(g_hmac.last_data == msg);
    ASSERT_EQ_INT(g_hmac.last_len, sizeof(msg));
    ASSERT_EQ_INT(g_halt.count, 0);
}

static void call_sha256(void) {
    static const uint8_t msg[] = {0x61, 0x62, 0x63};
    uint8_t digest[32];
    (void)s_cb->sha256(msg, sizeof(msg), digest);
}

static void call_verify_signature(void) {
    (void)s_cb->verify_signature(&s_sig, &s_key, s_signed_region, sizeof(s_signed_region));
}

static void call_is_key_authorized(void) {
    (void)s_cb->is_key_authorized(&s_key, s_select);
}

TEST(sha256_engine_fault_halts) {
    expect_hmac_halt_on_each_fault(call_sha256);
}

TEST(signed_region_hash_fault_halts) {
    key_setup(ROM_KEY_SLOT);
    expect_hmac_halt_on_each_fault(call_verify_signature);
    ASSERT_EQ_INT(g_otbn.calls, 0);
}

TEST(rom_key_digest_matches_authorizes) {
    key_setup(ROM_KEY_SLOT);
    memset(s_anchor, 0xC3, sizeof(s_anchor));
    public_key_digests[ROM_KEY_SLOT].digest = s_anchor;
    fake_hmac_digest(0, s_anchor);
    ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_OK);
    ASSERT_TRUE(g_hmac.last_data == s_pubkey);
    ASSERT_EQ_INT(g_hmac.last_len, 384u);
}

TEST(rom_key_digest_mismatch_is_unauthorized) {
    key_setup(ROM_KEY_SLOT);
    memset(s_anchor, 0xC3, sizeof(s_anchor));
    public_key_digests[ROM_KEY_SLOT].digest = s_anchor;
    ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    ASSERT_EQ_INT(g_halt.count, 0);
}

TEST(rom_key_digest_fault_halts) {
    key_setup(ROM_KEY_SLOT);
    memset(s_anchor, 0xC3, sizeof(s_anchor));
    public_key_digests[ROM_KEY_SLOT].digest = s_anchor;
    expect_hmac_halt_on_each_fault(call_is_key_authorized);
}

TEST(otp_key_digest_fault_halts) {
    key_setup(OTP_KEY_SLOT);
    memset(s_anchor, 0x3C, sizeof(s_anchor));
    fake_fuses_set_bytes(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CHIPLET_PUBK_HASH0_BASE_ADDR,
                         s_anchor, sizeof(s_anchor));
    expect_hmac_halt_on_each_fault(call_is_key_authorized);
}

#define REQUIRED_ALGS SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REQUIRED_ALGS_BASE_ADDR
#define REQUIRED_SIGNERS SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REQUIRED_SIGNERS_BASE_ADDR
#define POSTURE_WORD_BYTES 8u

static uint8_t s_posture[POSTURE_WORD_BYTES];
static volatile oca_result_t s_posture_rc;

// The posture readers pre-fill their output with every bit set, as the validator
// does, so a callback that reports success without writing all of it is caught.
static void call_cohort_enforce(void) {
    memset(s_posture, 0xFF, sizeof(s_posture));
    s_posture_rc = s_cb->get_signature_cohort_enforce(s_posture);
}

static void call_class_revoke(void) {
    memset(s_posture, 0xFF, sizeof(s_posture));
    s_posture_rc = s_cb->get_signature_class_revoke(s_posture);
}

// The callbacks under test are optional members of the table; a missing one is
// reported rather than called.
static int cohort_wired(void) {
    if (s_cb->get_signature_cohort_enforce == NULL) {
        UNIT_FAIL("%s", "get_signature_cohort_enforce is not wired");
        return 0;
    }
    return 1;
}

static int class_revoke_wired(void) {
    if (s_cb->get_signature_class_revoke == NULL) {
        UNIT_FAIL("%s", "get_signature_class_revoke is not wired");
        return 0;
    }
    return 1;
}

static void expect_cohort_nibble(uint8_t nibble) {
    static const uint8_t zero[POSTURE_WORD_BYTES - 1u] = {0};
    ASSERT_EQ_INT(run_until_halt(call_cohort_enforce), 1);
    ASSERT_EQ_INT(s_posture_rc, OCA_OK);
    ASSERT_EQ_INT(s_posture[0], nibble);
    ASSERT_MEM_EQ(&s_posture[1], zero, sizeof(zero));
    ASSERT_EQ_INT(g_halt.count, 0);
}

static void expect_posture_halt(uint32_t raw) {
    ASSERT_EQ_INT(run_until_halt(call_cohort_enforce), 0);
    ASSERT_EQ_INT(g_halt.count, 1);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_POSTURE);
    ASSERT_EQ_INT(g_halt.raw, raw);
    ASSERT_EQ_INT(g_halt.code, ROM_ERR_SIGNATURE_POSTURE);
}

TEST(cohort_reports_chiplet_algs_as_the_root_nibble) {
    if (!cohort_wired()) return;
    for (uint32_t algs = 0u; algs <= 3u; ++algs) {
        fake_halt_reset();
        fake_fuses_set_word(REQUIRED_ALGS, algs);
        expect_cohort_nibble((uint8_t)algs);
    }
}

TEST(cohort_ignores_every_field_but_chiplet_algs) {
    if (!cohort_wired()) return;
    fake_fuses_set_word(REQUIRED_ALGS, SEP_EFUSE_MAP__REQUIRED_ALGS__SIP_ALGS_bm |
                                           SEP_EFUSE_MAP__REQUIRED_ALGS__SYS_ALGS_bm |
                                           SEP_EFUSE_MAP__REQUIRED_ALGS__RESERVED_bm | 0x2u);
    fake_fuses_set_word(REQUIRED_SIGNERS, SEP_EFUSE_MAP__REQUIRED_SIGNERS__REQUIRED_SIGNERS_bm);
    fake_fuses_set_lock(SEP_EFUSE_MAP__LOCKS__REQUIRED_SIGNERS_READ_LOCK_bp);
    expect_cohort_nibble(0x2u);
}

TEST(cohort_read_locked_halts) {
    if (!cohort_wired()) return;
    fake_fuses_set_word(REQUIRED_ALGS, 0x1u);
    fake_fuses_set_lock(SEP_EFUSE_MAP__LOCKS__REQUIRED_ALGS_READ_LOCK_bp);
    ASSERT_EQ_INT(run_until_halt(call_cohort_enforce), 0);
    ASSERT_EQ_INT(g_halt.count, 1);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_POSTURE);
    ASSERT_EQ_INT(g_halt.code, ROM_ERR_SIGNATURE_POSTURE);
}

TEST(cohort_reserved_chiplet_bits_halt) {
    if (!cohort_wired()) return;
    for (uint32_t algs = 4u; algs <= 0xFu; ++algs) {
        fake_halt_reset();
        fake_fuses_set_word(REQUIRED_ALGS, algs);
        expect_posture_halt(algs);
    }
}

TEST(class_revoke_reports_nothing_revoked) {
    if (!class_revoke_wired()) return;
    static const uint8_t zero[POSTURE_WORD_BYTES] = {0};
    fake_fuses_set_word(REQUIRED_ALGS, 0xFFFFFFFFu);
    fake_fuses_set_lock(SEP_EFUSE_MAP__LOCKS__REQUIRED_ALGS_READ_LOCK_bp);
    ASSERT_EQ_INT(run_until_halt(call_class_revoke), 1);
    ASSERT_EQ_INT(s_posture_rc, OCA_OK);
    ASSERT_MEM_EQ(s_posture, zero, sizeof(zero));
    ASSERT_EQ_INT(g_halt.count, 0);
}

#define PUBK_REVOKE SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CHIPLET_PUBK_REVOKE_BASE_ADDR
#define PUBK_REVOKE_WORD 0xA5C3F00Fu

static uint8_t s_revoke[16];
static volatile oca_result_t s_revoke_rc;
static oca_key_algorithm_t s_revoke_algo;

static void call_root_key_revocation(void) {
    memset(s_revoke, 0xFF, sizeof(s_revoke));
    s_revoke_rc = s_cb->get_root_key_revocation(s_revoke_algo, s_revoke);
}

static void expect_full_revoke_word(oca_key_algorithm_t algo) {
    static const uint8_t want[16] = {0x0F, 0xF0, 0xC3, 0xA5};
    s_revoke_algo = algo;
    ASSERT_EQ_INT(run_until_halt(call_root_key_revocation), 1);
    ASSERT_EQ_INT(s_revoke_rc, OCA_OK);
    ASSERT_MEM_EQ(s_revoke, want, sizeof(want));
}

TEST(classic_revocation_is_the_full_fuse_word) {
    fake_fuses_set_word(PUBK_REVOKE, PUBK_REVOKE_WORD);
    expect_full_revoke_word(OCA_KEY_ALGO_CLASSIC);
}

TEST(pqc_revocation_is_the_same_full_fuse_word) {
    fake_fuses_set_word(PUBK_REVOKE, PUBK_REVOKE_WORD);
    expect_full_revoke_word(OCA_KEY_ALGO_PQC);
}

TEST(read_locked_revocation_is_refused) {
    fake_fuses_set_word(PUBK_REVOKE, PUBK_REVOKE_WORD);
    fake_fuses_set_lock(SEP_EFUSE_MAP__LOCKS__CHIPLET_PUBK_REVOKE_READ_LOCK_bp);
    for (int a = 0; a < 2; ++a) {
        s_revoke_algo = a == 0 ? OCA_KEY_ALGO_CLASSIC : OCA_KEY_ALGO_PQC;
        ASSERT_EQ_INT(run_until_halt(call_root_key_revocation), 1);
        ASSERT_TRUE(s_revoke_rc != OCA_OK);
    }
    ASSERT_EQ_INT(g_halt.count, 0);
}

static const struct {
    uint32_t slot;
    uint32_t bank;
    uint32_t lock;
} k_otp_banks[] = {
    {16u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CHIPLET_PUBK_HASH0_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__CHIPLET_PUBK_HASH0_READ_LOCK_bp},
    {17u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CHIPLET_PUBK_HASH1_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__CHIPLET_PUBK_HASH1_READ_LOCK_bp},
    {20u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIP_PUBK_HASH0_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__SIP_PUBK_HASH0_READ_LOCK_bp},
    {22u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SYS_PUBK_HASH_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__SYS_PUBK_HASH_READ_LOCK_bp},
    {24u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIP_PUBK_HASH1_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__SIP_PUBK_HASH1_READ_LOCK_bp},
};
#define NUM_OTP_BANKS (sizeof(k_otp_banks) / sizeof(k_otp_banks[0]))

// Each bank holds an anchor the key's digest matches, so only the lock decides.
static void otp_bank_setup(uint32_t b) {
    test_fixture_reset();
    key_setup(k_otp_banks[b].slot);
    memset(s_anchor, 0x3C, sizeof(s_anchor));
    fake_fuses_set_bytes(k_otp_banks[b].bank, s_anchor, sizeof(s_anchor));
    fake_hmac_digest(0, s_anchor);
}

TEST(unlocked_otp_anchor_authorizes) {
    for (uint32_t b = 0; b < NUM_OTP_BANKS; ++b) {
        otp_bank_setup(b);
        ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_OK);
    }
}

TEST(read_locked_otp_anchor_is_unavailable) {
    for (uint32_t b = 0; b < NUM_OTP_BANKS; ++b) {
        otp_bank_setup(b);
        fake_fuses_set_lock(k_otp_banks[b].lock);
        ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_FAIL_CALLBACK_UNAVAILABLE);
        ASSERT_EQ_INT(g_hmac.calls, 0);
        ASSERT_EQ_INT(g_halt.count, 0);
    }
}

int main(void) {
    RUN_TEST(sha256_returns_the_engine_digest);
    RUN_TEST(sha256_engine_fault_halts);
    RUN_TEST(signed_region_hash_fault_halts);
    RUN_TEST(rom_key_digest_matches_authorizes);
    RUN_TEST(rom_key_digest_mismatch_is_unauthorized);
    RUN_TEST(rom_key_digest_fault_halts);
    RUN_TEST(otp_key_digest_fault_halts);
    RUN_TEST(cohort_reports_chiplet_algs_as_the_root_nibble);
    RUN_TEST(cohort_ignores_every_field_but_chiplet_algs);
    RUN_TEST(cohort_read_locked_halts);
    RUN_TEST(cohort_reserved_chiplet_bits_halt);
    RUN_TEST(class_revoke_reports_nothing_revoked);
    RUN_TEST(classic_revocation_is_the_full_fuse_word);
    RUN_TEST(pqc_revocation_is_the_same_full_fuse_word);
    RUN_TEST(read_locked_revocation_is_refused);
    RUN_TEST(unlocked_otp_anchor_authorizes);
    RUN_TEST(read_locked_otp_anchor_is_unavailable);
    return unit_report();
}
