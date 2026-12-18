/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// Host tests for the OCA validator platform callbacks in oca_platform.c, against
// the MMIO, fuse, crypto-driver, halt and status fakes.

#include <stdint.h>
#include <string.h>

#include "abr_driver.h"
#include "aes_driver.h"
#include "errors.h"
#include "fake_abr.h"
#include "fake_abr_drv.h"
#include "fake_fuses.h"
#include "fake_halt.h"
#include "fake_hmac.h"
#include "fake_otbn.h"
#include "fake_rom_deps.h"
#include "kdf.h"
#include "key_digests.h"
#include "oca_platform.h"
#include "otbn_driver.h"
#include "rsa_verify.h"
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

// A RAW RSA-3072 key with the F4 exponent, the slot that names it, and a
// signature whose value lies between 1 and n-1.
static void key_setup(uint32_t slot) {
    for (uint32_t i = 0; i < 384u; ++i) s_pubkey[i] = (uint8_t)(i * 7u + 1u);
    for (uint32_t i = 0; i < 384u; ++i) s_signature[i] = (uint8_t)(i * 3u + 5u);
    s_signature[0] = 0x00u;
    s_pubkey[384] = 0x00u;
    s_pubkey[385] = 0x01u;
    s_pubkey[386] = 0x00u;
    s_pubkey[387] = 0x01u;
    s_key = (oca_crypto_blob_t){
        .bytes = s_pubkey,
        .field_length = RSA_PUBKEY_BYTES,
        .length = RSA_PUBKEY_BYTES,
        .kind = OCA_BLOB_PUBLIC_KEY,
        .encoding = OCA_ENCODING_RAW,
        .primitive_type = OCA_PRIMITIVE_RSA_3072_PKCS1V15_SHA256,
        .key_algorithm = OCA_KEY_ALGO_CLASSIC,
    };
    s_sig = s_key;
    s_sig.bytes = s_signature;
    s_sig.field_length = sizeof(s_signature);
    s_sig.length = sizeof(s_signature);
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

static oca_crypto_blob_t s_pqc_key;
static void call_pqc_is_key_authorized(void) {
    (void)s_cb->is_key_authorized(&s_pqc_key, s_select);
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
    memcpy(fake_rom_key_digests[ROM_KEY_SLOT], s_anchor, sizeof(s_anchor));
    fake_hmac_digest(0, s_anchor);
    ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_OK);
    ASSERT_TRUE(g_hmac.last_data == s_pubkey);
    ASSERT_EQ_INT(g_hmac.last_len, 384u);
}

TEST(rom_key_digest_mismatch_is_unauthorized) {
    key_setup(ROM_KEY_SLOT);
    memset(s_anchor, 0xC3, sizeof(s_anchor));
    memcpy(fake_rom_key_digests[ROM_KEY_SLOT], s_anchor, sizeof(s_anchor));
    ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    ASSERT_EQ_INT(g_halt.count, 0);
}

// Either pass of the compare refuses a key whose digest differs in one byte.
TEST(rom_key_digest_single_byte_mismatch_is_unauthorized) {
    static const uint32_t positions[] = {0u, 17u, 31u};
    for (uint32_t i = 0; i < sizeof(positions) / sizeof(positions[0]); ++i) {
        test_fixture_reset();
        key_setup(ROM_KEY_SLOT);
        memset(s_anchor, 0xC3, sizeof(s_anchor));
        memcpy(fake_rom_key_digests[ROM_KEY_SLOT], s_anchor, sizeof(s_anchor));
        s_anchor[positions[i]] ^= 0x01u;
        fake_hmac_digest(0, s_anchor);
        ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    }
}

TEST(identity_read_locked_is_unavailable) {
    static const struct {
        oca_id_kind_t kind;
        uint32_t lock;
    } fields[] = {
        {OCA_ID_CHIPLET, SEP_EFUSE_MAP__LOCKS__SEP_CHIPLET_ID_READ_LOCK_bp},
        {OCA_ID_PACKAGE, SEP_EFUSE_MAP__LOCKS__SEP_SIP_ID_READ_LOCK_bp},
        {OCA_ID_SYSTEM, SEP_EFUSE_MAP__LOCKS__SEP_SYS_ID_READ_LOCK_bp},
    };
    uint8_t id[32];
    for (uint32_t i = 0; i < sizeof(fields) / sizeof(fields[0]); ++i) {
        test_fixture_reset();
        ASSERT_EQ_INT(s_cb->get_identity_bytes(fields[i].kind, id), OCA_HW_OK);
        fake_fuses_set_lock(fields[i].lock);
        ASSERT_EQ_INT(s_cb->get_identity_bytes(fields[i].kind, id), OCA_HW_UNAVAILABLE);
    }
}

TEST(security_version_read_locked_is_unavailable) {
    uint8_t version[16];
    ASSERT_EQ_INT(s_cb->get_security_version(version), OCA_OK);
    fake_fuses_set_lock(SEP_EFUSE_MAP__LOCKS__BL1_VERSION_READ_LOCK_bp);
    ASSERT_EQ_INT(s_cb->get_security_version(version), OCA_FAIL_CALLBACK_UNAVAILABLE);
}

TEST(rom_key_digest_fault_halts) {
    key_setup(ROM_KEY_SLOT);
    memset(s_anchor, 0xC3, sizeof(s_anchor));
    memcpy(fake_rom_key_digests[ROM_KEY_SLOT], s_anchor, sizeof(s_anchor));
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

#define MLDSA87_PUBKEY_BYTES 2592u
#define PQC_ROM_SLOT_FIRST 8u

static uint8_t s_pqc_pubkey[MLDSA87_PUBKEY_BYTES];

static const struct {
    uint32_t slot;
    uint32_t bank;
    uint32_t lock;
} k_pqc_otp_banks[] = {
    {18u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CHIPLET_PUBK_PQC_HASH0_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__CHIPLET_PUBK_PQC_HASH0_READ_LOCK_bp},
    {19u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CHIPLET_PUBK_PQC_HASH1_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__CHIPLET_PUBK_PQC_HASH1_READ_LOCK_bp},
    {21u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIP_PUBK_PQC_HASH0_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__SIP_PUBK_PQC_HASH0_READ_LOCK_bp},
    {23u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SYS_PUBK_PQC_HASH_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__SYS_PUBK_PQC_HASH_READ_LOCK_bp},
    {25u, SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SIP_PUBK_PQC_HASH1_BASE_ADDR,
     SEP_EFUSE_MAP__LOCKS__SIP_PUBK_PQC_HASH1_READ_LOCK_bp},
};
#define NUM_PQC_OTP_BANKS (sizeof(k_pqc_otp_banks) / sizeof(k_pqc_otp_banks[0]))

static void select_slot(uint32_t slot) {
    memset(s_select, 0, sizeof(s_select));
    s_select[slot / 8u] = (uint8_t)(1u << (slot % 8u));
}

// A RAW ML-DSA-87 key and the slot that names it.
static void pqc_key_setup(uint32_t slot) {
    for (uint32_t i = 0; i < MLDSA87_PUBKEY_BYTES; ++i) s_pqc_pubkey[i] = (uint8_t)(i * 11u + 3u);
    s_pqc_key = (oca_crypto_blob_t){
        .bytes = s_pqc_pubkey,
        .field_length = MLDSA87_PUBKEY_BYTES,
        .length = MLDSA87_PUBKEY_BYTES,
        .kind = OCA_BLOB_PUBLIC_KEY,
        .encoding = OCA_ENCODING_RAW,
        .primitive_type = OCA_PRIMITIVE_ML_DSA_87,
        .key_algorithm = OCA_KEY_ALGO_PQC,
    };
    select_slot(slot);
}

// Every anchor the device holds equals the digest the HMAC fake returns, classical and
// PQC, ROM and OTP, so only the rule under test can refuse a key.
static void anchors_all_match(void) {
    memset(s_anchor, 0x5C, sizeof(s_anchor));
    for (uint32_t i = 0; i < NUM_PUBLIC_KEY_DIGESTS; ++i) {
        memcpy(fake_rom_key_digests[i], s_anchor, sizeof(s_anchor));
    }
    for (uint32_t i = 0; i < NUM_PQC_PUBLIC_KEY_DIGESTS; ++i) {
        memcpy(fake_pqc_rom_key_digests[i], s_anchor, sizeof(s_anchor));
    }
    for (uint32_t b = 0; b < NUM_OTP_BANKS; ++b) {
        fake_fuses_set_bytes(k_otp_banks[b].bank, s_anchor, sizeof(s_anchor));
    }
    for (uint32_t b = 0; b < NUM_PQC_OTP_BANKS; ++b) {
        fake_fuses_set_bytes(k_pqc_otp_banks[b].bank, s_anchor, sizeof(s_anchor));
    }
    memcpy(g_hmac.default_digest, s_anchor, sizeof(s_anchor));
}

static oca_result_t authorize_pqc(void) {
    return s_cb->is_key_authorized(&s_pqc_key, s_select);
}

TEST(pqc_rom_slots_authorize_on_matching_digest) {
    for (uint32_t slot = PQC_ROM_SLOT_FIRST; slot < PQC_ROM_SLOT_FIRST + NUM_PQC_PUBLIC_KEY_DIGESTS;
         ++slot) {
        test_fixture_reset();
        anchors_all_match();
        pqc_key_setup(slot);
        ASSERT_EQ_INT(authorize_pqc(), OCA_OK);
        ASSERT_EQ_INT(g_hmac.sha_calls, 1);
        ASSERT_TRUE(g_hmac.last_data == s_pqc_pubkey);
        ASSERT_EQ_INT(g_hmac.last_len, MLDSA87_PUBKEY_BYTES);
    }
}

TEST(pqc_otp_slots_authorize_on_matching_digest) {
    for (uint32_t b = 0; b < NUM_PQC_OTP_BANKS; ++b) {
        test_fixture_reset();
        anchors_all_match();
        pqc_key_setup(k_pqc_otp_banks[b].slot);
        ASSERT_EQ_INT(authorize_pqc(), OCA_OK);
        ASSERT_EQ_INT(g_hmac.last_len, MLDSA87_PUBKEY_BYTES);
    }
}

TEST(pqc_digest_mismatch_is_unauthorized) {
    anchors_all_match();
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    g_hmac.default_digest[31] ^= 0x01u;
    ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    ASSERT_EQ_INT(g_halt.count, 0);
}

TEST(pqc_empty_anchor_is_unauthorized) {
    static const uint8_t zero[32] = {0};
    anchors_all_match();
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    memset(fake_pqc_rom_key_digests[0], 0, sizeof(fake_pqc_rom_key_digests[0]));
    memset(g_hmac.default_digest, 0, sizeof(g_hmac.default_digest));
    ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    pqc_key_setup(k_pqc_otp_banks[0].slot);
    fake_fuses_set_bytes(k_pqc_otp_banks[0].bank, zero, sizeof(zero));
    memset(g_hmac.default_digest, 0, sizeof(g_hmac.default_digest));
    ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
}

TEST(pqc_key_shape_mismatch_is_unauthorized_before_hashing) {
    static const oca_primitive_type_t wrong_primitive[] = {
        OCA_PRIMITIVE_ML_DSA_65, OCA_PRIMITIVE_ML_DSA_44, OCA_PRIMITIVE_RSA_3072_PKCS1V15_SHA256,
        OCA_PRIMITIVE_NONE};
    static const size_t wrong_length[] = {0u, MLDSA87_PUBKEY_BYTES - 1u, MLDSA87_PUBKEY_BYTES + 1u};
    anchors_all_match();
    for (uint32_t i = 0; i < sizeof(wrong_primitive) / sizeof(wrong_primitive[0]); ++i) {
        pqc_key_setup(PQC_ROM_SLOT_FIRST);
        s_pqc_key.primitive_type = wrong_primitive[i];
        ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    }
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    s_pqc_key.encoding = OCA_ENCODING_DER;
    ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    for (uint32_t i = 0; i < sizeof(wrong_length) / sizeof(wrong_length[0]); ++i) {
        pqc_key_setup(PQC_ROM_SLOT_FIRST);
        s_pqc_key.length = wrong_length[i];
        ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    }
    ASSERT_EQ_INT(g_hmac.calls, 0);
}

TEST(pqc_select_outside_the_pqc_band_is_unauthorized) {
    static const uint32_t refused[] = {0u,  5u,  6u,  7u,  14u, 15u, 16u, 17u,
                                       20u, 22u, 24u, 26u, 27u, 31u, 64u, 127u};
    anchors_all_match();
    for (uint32_t i = 0; i < sizeof(refused) / sizeof(refused[0]); ++i) {
        pqc_key_setup(refused[i]);
        ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    }
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    memset(s_select, 0, sizeof(s_select));
    ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    s_select[(PQC_ROM_SLOT_FIRST + 1u) / 8u] |= (uint8_t)(1u << ((PQC_ROM_SLOT_FIRST + 1u) % 8u));
    ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    ASSERT_EQ_INT(g_hmac.calls, 0);
}

TEST(pqc_read_locked_otp_anchor_is_unavailable) {
    for (uint32_t b = 0; b < NUM_PQC_OTP_BANKS; ++b) {
        test_fixture_reset();
        anchors_all_match();
        pqc_key_setup(k_pqc_otp_banks[b].slot);
        fake_fuses_set_lock(k_pqc_otp_banks[b].lock);
        ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_CALLBACK_UNAVAILABLE);
        ASSERT_EQ_INT(g_hmac.calls, 0);
        ASSERT_EQ_INT(g_halt.count, 0);
    }
}

TEST(pqc_digest_fault_halts) {
    anchors_all_match();
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    fake_hmac_fail(0, FAKE_HMAC_FIFO_TIMEOUT);
    ASSERT_EQ_INT(run_until_halt(call_pqc_is_key_authorized), 0);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_CRYPTO_FAULT);
    ASSERT_EQ_INT(g_halt.engine, ROM_ENGINE_HMAC);
}

TEST(classical_key_length_must_be_exact) {
    static const size_t wrong_length[] = {0u, RSA_PUBKEY_BYTES - 1u, RSA_PUBKEY_BYTES + 1u};
    anchors_all_match();
    for (uint32_t i = 0; i < sizeof(wrong_length) / sizeof(wrong_length[0]); ++i) {
        key_setup(ROM_KEY_SLOT);
        s_key.length = wrong_length[i];
        ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    }
    key_setup(ROM_KEY_SLOT);
    ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_OK);
}

TEST(classical_select_in_the_pqc_band_is_unauthorized) {
    static const uint32_t refused[] = {8u, 13u, 18u, 19u, 21u, 23u, 25u};
    anchors_all_match();
    for (uint32_t i = 0; i < sizeof(refused) / sizeof(refused[0]); ++i) {
        key_setup(refused[i]);
        ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    }
}

TEST(class_comes_from_key_algorithm_not_primitive) {
    anchors_all_match();
    // An ML-DSA-87 key labelled classical is refused by the classical shape rule.
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    s_pqc_key.key_algorithm = OCA_KEY_ALGO_CLASSIC;
    ASSERT_EQ_INT(authorize_pqc(), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
    // An RSA key labelled PQC is refused by the PQC shape rule.
    key_setup(PQC_ROM_SLOT_FIRST);
    s_key.key_algorithm = OCA_KEY_ALGO_PQC;
    ASSERT_EQ_INT(s_cb->is_key_authorized(&s_key, s_select), OCA_FAIL_ROOT_KEY_UNAUTHORIZED);
}

#define MLDSA87_SIG_BYTES 4627u
#define PQC_SIGNED_REGION_BYTES 5903u

static uint8_t s_pqc_signature[MLDSA87_SIG_BYTES];
static uint8_t s_pqc_body[PQC_SIGNED_REGION_BYTES + 1u];
static oca_crypto_blob_t s_pqc_sig;
static size_t s_pqc_len;
static volatile oca_result_t s_verify_rc;

// An ML-DSA-87 signature, key and signed region with the sizes the PQC layout fixes.
static void pqc_verify_setup(void) {
    pqc_key_setup(PQC_ROM_SLOT_FIRST);
    for (uint32_t i = 0; i < MLDSA87_SIG_BYTES; ++i) s_pqc_signature[i] = (uint8_t)(i * 5u + 7u);
    s_pqc_sig = s_pqc_key;
    s_pqc_sig.bytes = s_pqc_signature;
    s_pqc_sig.field_length = MLDSA87_SIG_BYTES;
    s_pqc_sig.length = MLDSA87_SIG_BYTES;
    s_pqc_sig.kind = OCA_BLOB_SIGNATURE;
    s_pqc_len = PQC_SIGNED_REGION_BYTES;
    s_verify_rc = OCA_OK;
}

static void call_pqc_verify(void) {
    s_verify_rc = s_cb->verify_signature(&s_pqc_sig, &s_pqc_key, s_pqc_body, s_pqc_len);
}

static void call_classic_verify(void) {
    s_verify_rc = s_cb->verify_signature(&s_sig, &s_key, s_signed_region, sizeof(s_signed_region));
}

// The verify ended in the ABR fault halt, and recorded no class as verified.
static void expect_abr_halt(int raw_known, uint32_t raw) {
    ASSERT_EQ_INT(run_until_halt(call_pqc_verify), 0);
    ASSERT_EQ_INT(g_halt.count, 1);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_CRYPTO_FAULT);
    ASSERT_EQ_INT(g_halt.engine, ROM_ENGINE_ABR);
    ASSERT_EQ_INT(g_halt.code, ROM_ERR_CRYPTO_HW_FAULT_ABR);
    if (raw_known) ASSERT_EQ_INT(g_halt.raw, raw);
    ASSERT_EQ_INT(g_rom.vrec_pqc_sets, 0);
}

// The pass token the ROM hands the driver, learned from one accepted verify.
static uint32_t pqc_pass_token(void) {
    pqc_verify_setup();
    (void)run_until_halt(call_pqc_verify);
    const uint32_t token = g_abr_drv.last_pass_token;
    test_fixture_reset();
    pqc_verify_setup();
    return token;
}

TEST(pqc_verify_accepts_the_pass_verdict) {
    pqc_verify_setup();
    ASSERT_EQ_INT(run_until_halt(call_pqc_verify), 1);
    ASSERT_EQ_INT(s_verify_rc, OCA_OK);
    ASSERT_TRUE(g_abr_drv.identity_calls >= 1u);
    ASSERT_EQ_INT(g_abr_drv.verify_calls, 1);
    ASSERT_TRUE(g_abr_drv.last_message == s_pqc_body);
    ASSERT_EQ_INT(g_abr_drv.last_message_len, PQC_SIGNED_REGION_BYTES);
    ASSERT_TRUE(g_abr_drv.last_public_key == s_pqc_pubkey);
    ASSERT_TRUE(g_abr_drv.last_signature == s_pqc_signature);
    ASSERT_EQ_INT(g_rom.vrec_pqc_sets, 1);
    ASSERT_EQ_INT(g_rom.vrec_classic_sets, 0);
    ASSERT_EQ_INT(g_otbn.calls, 0);
    ASSERT_EQ_INT(g_halt.count, 0);
}

TEST(pqc_verify_invalid_signature_fails_the_slot) {
    static const uint32_t stages[] = {ABR_DRV_STAGE_ARGS, ABR_DRV_STAGE_STREAM_WAIT,
                                      ABR_DRV_STAGE_VERDICT};
    for (uint32_t i = 0; i < sizeof(stages) / sizeof(stages[0]); ++i) {
        test_fixture_reset();
        pqc_verify_setup();
        g_abr_drv.verify_rc = ABR_DRV_ERR_SIG_INVALID;
        g_abr_drv.verdict_pass = 0;
        g_abr_drv.diag.stage = stages[i];
        ASSERT_EQ_INT(run_until_halt(call_pqc_verify), 1);
        ASSERT_EQ_INT(s_verify_rc, OCA_FAIL_SIGNATURE);
        ASSERT_EQ_INT(g_rom.vrec_pqc_sets, 0);
        ASSERT_EQ_INT(g_halt.count, 0);
    }
}

TEST(pqc_verify_incoherent_invalid_signature_halts) {
    pqc_verify_setup();
    g_abr_drv.verify_rc = ABR_DRV_ERR_SIG_INVALID;
    g_abr_drv.verdict_pass = 0;
    g_abr_drv.diag.stage = ABR_DRV_STAGE_DONE;
    expect_abr_halt(0, 0u);

    test_fixture_reset();
    pqc_verify_setup();
    g_abr_drv.verify_rc = ABR_DRV_ERR_SIG_INVALID;
    g_abr_drv.diag.stage = ABR_DRV_STAGE_VERDICT;
    expect_abr_halt(0, 0u);
}

TEST(pqc_verify_ok_without_the_pass_verdict_halts) {
    const uint32_t token = pqc_pass_token();
    const uint32_t wrong[] = {0u, 0xFFFFFFFFu, ~token, token ^ 1u, ABR_DRV_VERDICT_KEY};
    for (uint32_t i = 0; i < sizeof(wrong) / sizeof(wrong[0]); ++i) {
        test_fixture_reset();
        pqc_verify_setup();
        g_abr_drv.verdict_pass = 0;
        g_abr_drv.verdict_value = wrong[i];
        expect_abr_halt(0, 0u);
    }
}

TEST(pqc_verify_driver_errors_halt_with_the_raw_code) {
    static const int errors[] = {ABR_DRV_ERR_TIMEOUT, ABR_DRV_ERR_HW,    ABR_DRV_ERR_IDENTITY,
                                 ABR_DRV_ERR_FAULT,   ABR_DRV_ERR_STATE, ABR_DRV_ERR_PARAM};
    for (uint32_t i = 0; i < sizeof(errors) / sizeof(errors[0]); ++i) {
        test_fixture_reset();
        pqc_verify_setup();
        g_abr_drv.verify_rc = errors[i];
        g_abr_drv.verdict_pass = 0;
        expect_abr_halt(1, (uint32_t)errors[i]);
    }
}

TEST(pqc_verify_reset_held_halts_before_the_identity_check) {
    pqc_verify_setup();
    g_abr_drv.release_rc = ABR_DRV_ERR_STATE;
    expect_abr_halt(1, (uint32_t)ABR_DRV_ERR_STATE);
    ASSERT_EQ_INT(g_abr_drv.identity_calls, 0);
    ASSERT_EQ_INT(g_abr_drv.verify_calls, 0);
}

TEST(pqc_verify_identity_failure_halts_before_verifying) {
    pqc_verify_setup();
    g_abr_drv.identity_rc = ABR_DRV_ERR_IDENTITY;
    expect_abr_halt(1, (uint32_t)ABR_DRV_ERR_IDENTITY);
    ASSERT_EQ_INT(g_abr_drv.verify_calls, 0);
}

TEST(pqc_verify_wrong_region_length_halts) {
    static const size_t wrong[] = {0u, PQC_SIGNED_REGION_BYTES - 1u, PQC_SIGNED_REGION_BYTES + 1u};
    for (uint32_t i = 0; i < sizeof(wrong) / sizeof(wrong[0]); ++i) {
        test_fixture_reset();
        pqc_verify_setup();
        s_pqc_len = wrong[i];
        expect_abr_halt(1, (uint32_t)ABR_DRV_ERR_PARAM);
        ASSERT_EQ_INT(g_abr_drv.verify_calls, 0);
    }
}

TEST(pqc_verify_shape_mismatch_fails_before_the_accelerator) {
    for (int c = 0; c < 7; ++c) {
        test_fixture_reset();
        pqc_verify_setup();
        switch (c) {
        case 0:
            s_pqc_key.primitive_type = OCA_PRIMITIVE_ML_DSA_65;
            break;
        case 1:
            s_pqc_key.encoding = OCA_ENCODING_DER;
            break;
        case 2:
            s_pqc_key.length = MLDSA87_PUBKEY_BYTES - 1u;
            break;
        case 3:
            s_pqc_sig.primitive_type = OCA_PRIMITIVE_ML_DSA_65;
            break;
        case 4:
            s_pqc_sig.encoding = OCA_ENCODING_DER;
            break;
        case 5:
            s_pqc_sig.length = MLDSA87_SIG_BYTES - 1u;
            break;
        default:
            s_pqc_sig.length = MLDSA87_SIG_BYTES + 1u;
            break;
        }
        ASSERT_EQ_INT(run_until_halt(call_pqc_verify), 1);
        ASSERT_EQ_INT(s_verify_rc, OCA_FAIL_SIGNATURE);
        ASSERT_EQ_INT(g_abr_drv.verify_calls, 0);
        ASSERT_EQ_INT(g_halt.count, 0);
    }
}

TEST(classical_verify_length_mismatch_fails_before_otbn) {
    for (int c = 0; c < 4; ++c) {
        test_fixture_reset();
        key_setup(ROM_KEY_SLOT);
        switch (c) {
        case 0:
            s_key.length = RSA_PUBKEY_BYTES - 1u;
            break;
        case 1:
            s_key.length = RSA_PUBKEY_BYTES + 1u;
            break;
        case 2:
            s_sig.length = sizeof(s_signature) - 1u;
            break;
        default:
            s_sig.length = sizeof(s_signature) + 1u;
            break;
        }
        ASSERT_EQ_INT(run_until_halt(call_classic_verify), 1);
        ASSERT_EQ_INT(s_verify_rc, OCA_FAIL_SIGNATURE);
        ASSERT_EQ_INT(g_otbn.calls, 0);
    }
}

TEST(classical_verify_records_the_class_only_on_a_pass) {
    key_setup(ROM_KEY_SLOT);
    ASSERT_EQ_INT(run_until_halt(call_classic_verify), 1);
    ASSERT_EQ_INT(s_verify_rc, OCA_OK);
    ASSERT_EQ_INT(g_rom.vrec_classic_sets, 1);
    ASSERT_EQ_INT(g_rom.vrec_pqc_sets, 0);

    test_fixture_reset();
    key_setup(ROM_KEY_SLOT);
    g_otbn.default_rc = RSA_VERIFY_MISMATCH;
    ASSERT_EQ_INT(run_until_halt(call_classic_verify), 1);
    ASSERT_EQ_INT(s_verify_rc, OCA_FAIL_SIGNATURE);
    ASSERT_EQ_INT(g_rom.vrec_classic_sets, 0);
}

// The signature as the big-endian integer n - sub, for sub in 0..2.
static void signature_from_modulus(uint8_t sub) {
    memcpy(s_signature, s_pubkey, sizeof(s_signature));
    uint32_t borrow = sub;
    for (int i = (int)sizeof(s_signature) - 1; i >= 0 && borrow != 0u; --i) {
        const uint32_t byte = s_signature[i];
        s_signature[i] = (uint8_t)(byte - borrow);
        borrow = byte < borrow ? 1u : 0u;
    }
}

// The slot fails as a bad signature with OTBN never started and no class recorded.
static void expect_refused_before_otbn(void) {
    ASSERT_EQ_INT(run_until_halt(call_classic_verify), 1);
    ASSERT_EQ_INT(s_verify_rc, OCA_FAIL_SIGNATURE);
    ASSERT_EQ_INT(g_otbn.calls, 0);
    ASSERT_EQ_INT(g_halt.count, 0);
    ASSERT_EQ_INT(g_rom.vrec_classic_sets, 0);
}

// s in {0, 1} or s >= n - 1 has s^e mod n in {0, 1, n - 1}, a fixed point a forger
// can predict without the private key; a manifest can carry any of them, so each
// is a bad signature and never a reason to start OTBN.
TEST(classical_verify_refuses_zero_and_one_before_otbn) {
    for (uint8_t value = 0; value <= 1u; ++value) {
        test_fixture_reset();
        key_setup(ROM_KEY_SLOT);
        memset(s_signature, 0, sizeof(s_signature));
        s_signature[sizeof(s_signature) - 1u] = value;
        expect_refused_before_otbn();
    }
}

TEST(classical_verify_refuses_n_minus_one_and_above_before_otbn) {
    for (int c = 0; c < 3; ++c) {
        test_fixture_reset();
        key_setup(ROM_KEY_SLOT);
        if (c == 0) {
            signature_from_modulus(1u);
        } else if (c == 1) {
            signature_from_modulus(0u);
        } else {
            memset(s_signature, 0xFF, sizeof(s_signature));
        }
        expect_refused_before_otbn();
    }
}

TEST(classical_verify_runs_otbn_for_n_minus_two) {
    key_setup(ROM_KEY_SLOT);
    signature_from_modulus(2u);
    ASSERT_EQ_INT(run_until_halt(call_classic_verify), 1);
    ASSERT_EQ_INT(s_verify_rc, OCA_OK);
    ASSERT_EQ_INT(g_otbn.calls, 1);
}

TEST(classical_verify_mismatch_fails_the_slot) {
    key_setup(ROM_KEY_SLOT);
    g_otbn.default_rc = RSA_VERIFY_MISMATCH;
    ASSERT_EQ_INT(run_until_halt(call_classic_verify), 1);
    ASSERT_EQ_INT(s_verify_rc, OCA_FAIL_SIGNATURE);
    ASSERT_EQ_INT(g_otbn.calls, 1);
    ASSERT_EQ_INT(g_halt.count, 0);
}

// Every result but a pass or a mismatch is an OTBN fault, including values the
// verifier does not define today.
TEST(classical_verify_faults_halt_with_the_raw_code) {
    static const int faults[] = {
        OTBN_ERR_TIMEOUT,
        OTBN_ERR_EXEC,
        OTBN_ERR_CRC,
        OTBN_ERR_NOT_IDLE,
        OTBN_ERR_NOT_STARTED,
        RSA_VERIFY_INOUT_UNCHANGED,
        RSA_VERIFY_SINGLE_TOKEN,
        RSA_VERIFY_BAD_TOKEN,
        RSA_VERIFY_BAD_TOKEN + 1,
        -100,
    };
    for (uint32_t f = 0; f < sizeof(faults) / sizeof(faults[0]); ++f) {
        test_fixture_reset();
        key_setup(ROM_KEY_SLOT);
        g_otbn.default_rc = faults[f];
        if (run_until_halt(call_classic_verify)) {
            UNIT_FAIL("returned for result %d", faults[f]);
        }
        ASSERT_EQ_INT(g_halt.count, 1);
        ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_CRYPTO_FAULT);
        ASSERT_EQ_INT(g_halt.engine, ROM_ENGINE_OTBN);
        ASSERT_EQ_INT(g_halt.raw, (uint32_t)faults[f]);
        ASSERT_EQ_INT(g_halt.code, ROM_ERR_CRYPTO_HW_FAULT_OTBN);
        ASSERT_EQ_INT(g_rom.vrec_classic_sets, 0);
    }
}

#define CLASS_KEY_BYTES 32u

static uint8_t s_ciphertext[32];
static uint8_t s_iv[16];
static uint8_t s_kdf_input[64];
static oca_decrypt_input_t s_decrypt;
static volatile oca_result_t s_decrypt_rc;

// An AES-256-CBC payload under the provisioned class secret, which the fuses hold
// and the KDF fake turns into a non-zero key.
static void decrypt_setup(void) {
    uint8_t secret[CLASS_KEY_BYTES];
    for (uint32_t i = 0; i < CLASS_KEY_BYTES; ++i) secret[i] = (uint8_t)(i + 1u);
    fake_fuses_set_bytes(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CLASS_KEY_BASE_ADDR, secret,
                         CLASS_KEY_BYTES);
    for (uint32_t i = 0; i < sizeof(g_rom.kdf_key); ++i) g_rom.kdf_key[i] = (uint8_t)(0xA0u + i);
    g_rom.aes_strip_len = 16u;
    s_decrypt = (oca_decrypt_input_t){
        .ciphertext = s_ciphertext,
        .ciphertext_len = sizeof(s_ciphertext),
        .iv = s_iv,
        .kdf_input = s_kdf_input,
        .cipher = OCA_ENCRYPTION_TYPE_AES_256_CBC,
        .secret_select = 1u,
    };
    s_decrypt_rc = OCA_OK;
}

static void call_decrypt(void) {
    const uint8_t *plaintext = NULL;
    size_t plaintext_len = 0u;
    s_decrypt_rc = s_cb->decrypt_payload(&s_decrypt, &plaintext, &plaintext_len);
}

// Non-zero bytes left in the class secret and the derived key when the halt was
// reached, read through the buffers the KDF fake was handed.
static uint32_t s_secret_left;
static uint32_t s_key_left;

static void note_key_material_at_halt(void) {
    s_secret_left = 0u;
    s_key_left = 0u;
    for (uint32_t i = 0; i < CLASS_KEY_BYTES; ++i) {
        if (g_rom.kdf_secret != NULL) s_secret_left += g_rom.kdf_secret[i] != 0u;
        if (g_rom.kdf_out_key != NULL) s_key_left += g_rom.kdf_out_key[i] != 0u;
    }
}

// The decrypt ended in the `engine` fault halt with `raw`, and no class secret or
// derived key was left in memory when the halt began.
static void expect_decrypt_halt(enum rom_crypto_engine engine, uint32_t code, int raw) {
    g_halt.on_halt = note_key_material_at_halt;
    if (run_until_halt(call_decrypt)) {
        UNIT_FAIL("returned for result %d", raw);
    }
    ASSERT_EQ_INT(g_halt.count, 1);
    ASSERT_EQ_INT(g_halt.kind, FAKE_HALT_CRYPTO_FAULT);
    ASSERT_EQ_INT(g_halt.engine, engine);
    ASSERT_EQ_INT(g_halt.raw, (uint32_t)raw);
    ASSERT_EQ_INT(g_halt.code, code);
    ASSERT_EQ_INT(s_secret_left, 0);
    ASSERT_EQ_INT(s_key_left, 0);
}

// A manifest picks the padding, the lengths and the cipher, so each of these is a
// bad image, never a reason to halt.
TEST(decrypt_bad_padding_fails_the_slot) {
    decrypt_setup();
    g_rom.aes_strip_rc = 1;
    ASSERT_EQ_INT(run_until_halt(call_decrypt), 1);
    ASSERT_EQ_INT(s_decrypt_rc, OCA_FAIL_DECRYPT);
    ASSERT_EQ_INT(g_halt.count, 0);
}

TEST(decrypt_input_errors_fail_the_slot) {
    for (int c = 0; c < 2; ++c) {
        test_fixture_reset();
        decrypt_setup();
        if (c == 0) {
            g_rom.aes_decrypt_rc = AES_ERR_INPUT;
        } else {
            g_rom.kdf_rc = KDF_ERR_INPUT;
        }
        ASSERT_EQ_INT(run_until_halt(call_decrypt), 1);
        ASSERT_EQ_INT(s_decrypt_rc, OCA_FAIL_DECRYPT);
        ASSERT_EQ_INT(g_halt.count, 0);
    }
}

// A read-locked CLASS_KEY reads as a sentinel, so it must never reach the KDF.
TEST(decrypt_read_locked_class_key_is_refused) {
    decrypt_setup();
    fake_fuses_set_lock(SEP_EFUSE_MAP__LOCKS__CLASS_KEY_READ_LOCK_bp);
    ASSERT_EQ_INT(run_until_halt(call_decrypt), 1);
    ASSERT_EQ_INT(s_decrypt_rc, OCA_FAIL_NO_PROVISIONED_SECRET);
    ASSERT_EQ_INT(g_rom.kdf_calls, 0);
    ASSERT_EQ_INT(g_halt.count, 0);
}

// aes_init takes no input from the manifest, so any failure is the engine's.
TEST(decrypt_aes_init_fault_halts_before_the_kdf) {
    static const int faults[] = {-1, -3, 1};
    for (uint32_t f = 0; f < sizeof(faults) / sizeof(faults[0]); ++f) {
        test_fixture_reset();
        decrypt_setup();
        g_rom.aes_init_rc = faults[f];
        expect_decrypt_halt(ROM_ENGINE_AES, ROM_ERR_CRYPTO_HW_FAULT_AES, faults[f]);
        ASSERT_EQ_INT(g_rom.kdf_calls, 0);
    }
}

TEST(decrypt_aes_fault_halts_with_the_key_cleared) {
    static const int faults[] = {-1, -2, -5};
    for (uint32_t f = 0; f < sizeof(faults) / sizeof(faults[0]); ++f) {
        test_fixture_reset();
        decrypt_setup();
        g_rom.aes_decrypt_rc = faults[f];
        expect_decrypt_halt(ROM_ENGINE_AES, ROM_ERR_CRYPTO_HW_FAULT_AES, faults[f]);
        ASSERT_EQ_INT(g_rom.aes_decrypt_calls, 1);
    }
}

TEST(decrypt_kdf_fault_halts_with_the_secret_cleared) {
    static const int faults[] = {-1, -4};
    for (uint32_t f = 0; f < sizeof(faults) / sizeof(faults[0]); ++f) {
        test_fixture_reset();
        decrypt_setup();
        g_rom.kdf_rc = faults[f];
        expect_decrypt_halt(ROM_ENGINE_KDF, ROM_ERR_CRYPTO_HW_FAULT_KDF, faults[f]);
        ASSERT_EQ_INT(g_rom.aes_decrypt_calls, 0);
    }
}

int main(void) {
    RUN_TEST(sha256_returns_the_engine_digest);
    RUN_TEST(sha256_engine_fault_halts);
    RUN_TEST(signed_region_hash_fault_halts);
    RUN_TEST(rom_key_digest_matches_authorizes);
    RUN_TEST(rom_key_digest_mismatch_is_unauthorized);
    RUN_TEST(rom_key_digest_single_byte_mismatch_is_unauthorized);
    RUN_TEST(identity_read_locked_is_unavailable);
    RUN_TEST(security_version_read_locked_is_unavailable);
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
    RUN_TEST(pqc_rom_slots_authorize_on_matching_digest);
    RUN_TEST(pqc_otp_slots_authorize_on_matching_digest);
    RUN_TEST(pqc_digest_mismatch_is_unauthorized);
    RUN_TEST(pqc_empty_anchor_is_unauthorized);
    RUN_TEST(pqc_key_shape_mismatch_is_unauthorized_before_hashing);
    RUN_TEST(pqc_select_outside_the_pqc_band_is_unauthorized);
    RUN_TEST(pqc_read_locked_otp_anchor_is_unavailable);
    RUN_TEST(pqc_digest_fault_halts);
    RUN_TEST(classical_key_length_must_be_exact);
    RUN_TEST(classical_select_in_the_pqc_band_is_unauthorized);
    RUN_TEST(class_comes_from_key_algorithm_not_primitive);
    RUN_TEST(pqc_verify_accepts_the_pass_verdict);
    RUN_TEST(pqc_verify_invalid_signature_fails_the_slot);
    RUN_TEST(pqc_verify_incoherent_invalid_signature_halts);
    RUN_TEST(pqc_verify_ok_without_the_pass_verdict_halts);
    RUN_TEST(pqc_verify_driver_errors_halt_with_the_raw_code);
    RUN_TEST(pqc_verify_reset_held_halts_before_the_identity_check);
    RUN_TEST(pqc_verify_identity_failure_halts_before_verifying);
    RUN_TEST(pqc_verify_wrong_region_length_halts);
    RUN_TEST(pqc_verify_shape_mismatch_fails_before_the_accelerator);
    RUN_TEST(classical_verify_length_mismatch_fails_before_otbn);
    RUN_TEST(classical_verify_records_the_class_only_on_a_pass);
    RUN_TEST(classical_verify_refuses_zero_and_one_before_otbn);
    RUN_TEST(classical_verify_refuses_n_minus_one_and_above_before_otbn);
    RUN_TEST(classical_verify_runs_otbn_for_n_minus_two);
    RUN_TEST(classical_verify_mismatch_fails_the_slot);
    RUN_TEST(classical_verify_faults_halt_with_the_raw_code);
    RUN_TEST(decrypt_bad_padding_fails_the_slot);
    RUN_TEST(decrypt_input_errors_fail_the_slot);
    RUN_TEST(decrypt_read_locked_class_key_is_refused);
    RUN_TEST(decrypt_aes_init_fault_halts_before_the_kdf);
    RUN_TEST(decrypt_aes_fault_halts_with_the_key_cleared);
    RUN_TEST(decrypt_kdf_fault_halts_with_the_secret_cleared);
    return unit_report();
}
