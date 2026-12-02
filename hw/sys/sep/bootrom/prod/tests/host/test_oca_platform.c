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

int main(void) {
    RUN_TEST(sha256_returns_the_engine_digest);
    RUN_TEST(sha256_engine_fault_halts);
    RUN_TEST(signed_region_hash_fault_halts);
    RUN_TEST(rom_key_digest_matches_authorizes);
    RUN_TEST(rom_key_digest_mismatch_is_unauthorized);
    RUN_TEST(rom_key_digest_fault_halts);
    RUN_TEST(otp_key_digest_fault_halts);
    return unit_report();
}
