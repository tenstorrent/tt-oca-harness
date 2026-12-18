/* SPDX-License-Identifier: Apache-2.0 */
/* SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. */

// SEP platform binding for the OCA boot-manifest validation library.
//
// Each callback is a thin adapter over a driver the ROM already had, so the
// format change does not bring new hardware access with it: hashing is the
// OpenTitan HMAC core, signature verification is the OTBN RSA-3072 app, and the
// rest are eFuse shadow-register reads.
//
// Two conventions from INTEGRATION.md that are easy to get wrong and are the
// reason this file is deliberately literal:
//
//   * The boolean reporters return oca_secure_bool_t, not a C bool. `return 1`
//     reads as "secure boot enforced" because 1 is neither of the two sentinels
//     and the library treats anything that is not OCA_SECURE_FALSE as not-false.
//   * OCA_HW_UNAVAILABLE is a hard failure, not "this constraint does not apply".
//     The library only calls a fuse read when the manifest's selector bits
//     actually constrain that field, so there is no such thing as a read it did
//     not want the answer to.

#include "oca_platform.h"

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "bl0_state.h"
#include "abr_driver.h"
#include "aes_driver.h"
#include "hmac_sha256.h"
#include "kdf.h"
#include "lifecycle.h"
#include "oca_boot.h"
#include "rom_mmio.h"
#include "errors.h"
#include "harden.h"
#include "sep_helpers.h"
#include "status_values.h"
#include "key_digests.h"
#include "oca_layout_pqc.h"
#include "rom_virt_console.h"
#include "rsa_verify.h"
#include "sep_addr.h"

// Entropy chain bring-up is behind SEP_ENTROPY_BRINGUP for diagnostic builds.
// With the flag off, this ROM does not provide entropy to crypto blocks and
// entropy-dependent secure boot cannot complete. Wrapped in a macro so the two
// crypto gates below read the same either way and the conditional lives in
// exactly one place.
#if SEP_ENTROPY_BRINGUP
#include "sep_entropy.h"
#define ENTROPY_PREREQ() sep_entropy_init()
#else
#define ENTROPY_PREREQ() ((void)0)
#endif

// RAW RSA-3072 public key: 384-byte big-endian modulus followed by a 4-byte
// big-endian exponent (openssl_crypto.c rsa_key_from_raw is the reference).
#define OCA_RSA3072_MODULUS_BYTES 384u
#define OCA_RSA3072_EXPONENT_BYTES 4u
#define OCA_RSA3072_PUBKEY_BYTES (OCA_RSA3072_MODULUS_BYTES + OCA_RSA3072_EXPONENT_BYTES)
#define OCA_RSA3072_SIGNATURE_BYTES 384u

// The only exponent the OTBN app implements: it is built as
// MODE_RSA_3072_MODEXP_F4, so e is wired to F4 and never read from the key.
// A key carrying any other exponent would otherwise be verified against 65537
// regardless of what it says, which is a silent wrong-key accept.
#define OCA_RSA_EXPONENT_F4 0x00010001u

// Identity banks are 32 bytes each (base-address deltas in sep_addr.h), which is
// exactly the width get_identity_bytes must fill.
#define OCA_IDENTITY_BYTES 32u

// The ROOT cohort bits this ROM implements: classical (bit 0) and PQC (bit 1).
#define OCA_COHORT_KNOWN_BITS 0x3u

// Read a little-endian byte image out of a 32-bit-word eFuse shadow bank:
// word[0] holds bits[31:0], and byte 0 is that word's LSB.
static void fuse_read_bytes(uint32_t base, uint8_t *out, uint32_t len) {
    for (uint32_t i = 0; i < len; i += 4u) {
        uint32_t val = mmio_read32(base + i);
        out[i] = (uint8_t)(val);
        out[i + 1u] = (uint8_t)(val >> 8);
        out[i + 2u] = (uint8_t)(val >> 16);
        out[i + 3u] = (uint8_t)(val >> 24);
    }
}

// LOCKS is 64 bits over two words; bit is a SEP_EFUSE_MAP__LOCKS__*_bp position.
// A read-locked field reads as a sentinel, not its value.
static bool fuse_read_locked(uint32_t bit) {
    const uint32_t word =
        mmio_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_BASE_ADDR + 4u * (bit / 32u));
    return ((word >> (bit % 32u)) & 1u) != 0u;
}

static uint32_t be32_load(const uint8_t *p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) | ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

// -- hashing ----------------------------------------------------------------

static oca_result_t plat_sha256(const uint8_t *msg, size_t msg_len, uint8_t out_digest[32]) {
    if (msg == NULL || out_digest == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }

    // plat_sha256() deliberately does NOT confirm entropy: the HMAC core needs
    // no EDN reseed (the KDF runs on it with the chain absent), and this
    // callback runs on every boot including unsigned ones, so requiring entropy
    // there would make a boot that needs no crypto depend on the entropy source.

    // The HMAC core takes a uint32_t length. A manifest body is 4 KiB and a
    // payload is bounded by SEP SRAM (256 KiB), so this cannot legitimately
    // overflow -- but the cast is where it would, so check rather than assume.
    if (msg_len > (size_t)UINT32_MAX) {
        return OCA_FAIL_INVALID_ARG;
    }
    // A wedged or timed-out HMAC core is not a hash mismatch, and no other
    // manifest slot can get past it, so it halts rather than failing the slot.
    const int rc = sha256(msg, (uint32_t)msg_len, out_digest);
    const uint32_t rc2 = harden_u32((uint32_t)rc);
    if (rc != 0) {
        rom_crypto_fault_halt(ROM_ENGINE_HMAC, (uint32_t)rc);
    }
    return rc2 == 0u ? OCA_OK : OCA_FAIL_CALLBACK_UNAVAILABLE;
}

// -- signature verification -------------------------------------------------

// s in {0, 1} or s >= n - 1 makes s^e mod n one of 0, 1 and n - 1, values a
// forger reaches without the private key. Both operands are big-endian
// RSA-3072 integers and public, so the comparison need not be constant time.
static bool rsa_signature_in_range(const uint8_t *s, const uint8_t *n) {
    uint32_t high = 0u;
    for (uint32_t i = 0; i + 1u < OCA_RSA3072_SIGNATURE_BYTES; ++i) {
        high |= s[i];
    }
    if (high == 0u && s[OCA_RSA3072_SIGNATURE_BYTES - 1u] <= 1u) {
        return false;
    }
    // The sign of s + 1 - n, carried from the least significant byte.
    int32_t carry = 1;
    for (int32_t i = (int32_t)OCA_RSA3072_SIGNATURE_BYTES - 1; i >= 0; --i) {
        const int32_t acc = (int32_t)s[i] - (int32_t)n[i] + carry;
        carry = acc < 0 ? -1 : (acc > 0xFF ? 1 : 0);
    }
    return carry < 0;
}

#if defined(DEBUG) && defined(__riscv)
static inline uint32_t read_mcycle(void) {
    uint32_t cycles;
    __asm__ volatile("csrr %0, mcycle" : "=r"(cycles));
    return cycles;
}
#endif

// The verdict the ROM asks the ML-DSA driver to return for a valid signature. Fixed,
// so it needs no entropy, and none of the values the driver refuses as a token.
#define OCA_PQC_PASS_TOKEN 0x2E7B91D4u
_Static_assert(OCA_PQC_PASS_TOKEN != 0u && OCA_PQC_PASS_TOKEN != 0xFFFFFFFFu &&
                   OCA_PQC_PASS_TOKEN != ABR_DRV_VERDICT_KEY,
               "the driver refuses this pass token");

// The stages at which the driver reports an invalid signature: the challenge it
// refuses before loading anything, a verdict before the message was requested, and
// the verdict itself.
static bool invalid_signature_stage(uint32_t stage) {
    return stage == ABR_DRV_STAGE_ARGS || stage == ABR_DRV_STAGE_STREAM_WAIT ||
           stage == ABR_DRV_STAGE_VERDICT;
}

// ML-DSA-87 (FIPS 204, pure, empty context) on the Adams Bridge accelerator, over
// the signed region in SEP SRAM. A signature the accelerator refuses fails the
// slot; any other driver outcome is a device fault and halts.
static oca_result_t verify_pqc(const oca_crypto_blob_t *signature,
                               const oca_crypto_blob_t *public_key, const uint8_t *signed_region,
                               size_t signed_region_len) {
    if (signature->primitive_type != OCA_PRIMITIVE_ML_DSA_87 ||
        public_key->primitive_type != OCA_PRIMITIVE_ML_DSA_87 ||
        signature->encoding != OCA_ENCODING_RAW || public_key->encoding != OCA_ENCODING_RAW ||
        signature->length != OCA_PQC_ML_DSA_87_SIGNATURE_BYTES ||
        signature->field_length < OCA_PQC_ML_DSA_87_SIGNATURE_BYTES ||
        public_key->length != OCA_PQC_ML_DSA_87_PUBLIC_KEY_BYTES ||
        public_key->field_length < OCA_PQC_ML_DSA_87_PUBLIC_KEY_BYTES) {
        return OCA_FAIL_SIGNATURE;
    }
    // The layout fixes the signed region, and the driver needs a length that no
    // unauthenticated field chose.
    const uint32_t len2 = harden_u32((uint32_t)signed_region_len);
    if (signed_region_len != OCA_PQC_SIGNED_REGION_END) {
        rom_crypto_fault_halt(ROM_ENGINE_ABR, (uint32_t)ABR_DRV_ERR_PARAM);
    }
    if (len2 != OCA_PQC_SIGNED_REGION_END) {
        return OCA_FAIL_SIGNATURE;
    }

    const int rel = abr_drv_release_reset();
    const uint32_t rel2 = harden_u32((uint32_t)rel);
    if (rel != ABR_DRV_OK) {
        rom_crypto_fault_halt(ROM_ENGINE_ABR, (uint32_t)rel);
    }
    if (rel2 != (uint32_t)ABR_DRV_OK) {
        return OCA_FAIL_SIGNATURE;
    }

    const int id = abr_drv_check_identity();
    const uint32_t id2 = harden_u32((uint32_t)id);
    if (id != ABR_DRV_OK) {
        rom_crypto_fault_halt(ROM_ENGINE_ABR, (uint32_t)id);
    }
    if (id2 != (uint32_t)ABR_DRV_OK) {
        return OCA_FAIL_SIGNATURE;
    }

    uint32_t verdict = ~OCA_PQC_PASS_TOKEN;
    abr_drv_diag_t diag;
    diag.stage = ABR_DRV_STAGE_ARGS;
#if defined(DEBUG) && defined(__riscv)
    const uint32_t verify_start = read_mcycle();
#endif
    const int rc =
        abr_mldsa87_verify(public_key->bytes, signature->bytes, signed_region,
                           (uint32_t)signed_region_len, OCA_PQC_PASS_TOKEN, &verdict, &diag);
#if defined(DEBUG) && defined(__riscv)
    simputshex32("MLDSA_CYCLES=", read_mcycle() - verify_start);
#endif

    // Laundered before any test, so the second evaluation reads the values rather
    // than constants the first one proved; the token too, or the compiler compares
    // verdict2 with verdict, which the first test has already equated to it.
    const uint32_t rc2 = harden_u32((uint32_t)rc);
    const uint32_t verdict2 = harden_u32(verdict);
    const uint32_t token2 = harden_u32(OCA_PQC_PASS_TOKEN);
    if (rc == ABR_DRV_OK && verdict == OCA_PQC_PASS_TOKEN && rc2 == (uint32_t)ABR_DRV_OK &&
        verdict2 == token2) {
        vrec_set_pqc();
        simputs("MLDSA_VERIFY_OK\n");
        return OCA_OK;
    }
    if (rc == ABR_DRV_ERR_SIG_INVALID && rc2 == (uint32_t)ABR_DRV_ERR_SIG_INVALID &&
        verdict != OCA_PQC_PASS_TOKEN && verdict2 != OCA_PQC_PASS_TOKEN &&
        invalid_signature_stage(diag.stage)) {
        return OCA_FAIL_SIGNATURE;
    }
    // A pass without its verdict, or an invalid signature reported where the
    // driver cannot find one, means a check disagreed: report where it ended.
    const bool coded = rc != ABR_DRV_OK && rc != ABR_DRV_ERR_SIG_INVALID;
    rom_crypto_fault_halt(ROM_ENGINE_ABR, coded ? (uint32_t)rc : diag.stage);
    return OCA_FAIL_SIGNATURE;
}

static oca_result_t plat_verify_signature(const oca_crypto_blob_t *signature,
                                          const oca_crypto_blob_t *public_key,
                                          const uint8_t *signed_region, size_t signed_region_len) {
    uint8_t digest[32];

    if (signature == NULL || public_key == NULL || signed_region == NULL ||
        signature->bytes == NULL || public_key->bytes == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }

    // Entropy is confirmed on entry to each callback that drives an
    // entropy-dependent engine. It is a prerequisite of the OTBN engine,
    // not an initialization step inside it, so it is established early in the
    // signature verification call rather than rediscovered by the driver.
    // Does not return on failure, but does fail the secure boot process.
    ENTROPY_PREREQ();

    // The class comes from key_algorithm, never from primitive_type, as in
    // plat_is_key_authorized.
    if (public_key->key_algorithm == OCA_KEY_ALGO_PQC) {
        return verify_pqc(signature, public_key, signed_region, signed_region_len);
    }
    if (public_key->key_algorithm != OCA_KEY_ALGO_CLASSIC) {
        return OCA_FAIL_SIGNATURE;
    }

    // RSA-3072 PKCS#1 v1.5 / SHA-256 only. ECDSA P-256 (0x05) is a valid OCA
    // primitive the ROM has no verifier for. Refusing here is the clean
    // "unsupported" the format expects -- never a pass.
    if (signature->primitive_type != OCA_PRIMITIVE_RSA_3072_PKCS1V15_SHA256 ||
        public_key->primitive_type != OCA_PRIMITIVE_RSA_3072_PKCS1V15_SHA256) {
        return OCA_FAIL_SIGNATURE;
    }

    // RAW only: DER would mean an ASN.1 parser inside a 64 KiB ROM, and the
    // producer configs pin raw encoding for exactly that reason.
    if (signature->encoding != OCA_ENCODING_RAW || public_key->encoding != OCA_ENCODING_RAW) {
        return OCA_FAIL_SIGNATURE;
    }

    // field_length is the manifest field width and length the encoded size; a raw
    // RSA-3072 key and signature have exactly one size each.
    if (signature->field_length < OCA_RSA3072_SIGNATURE_BYTES ||
        public_key->field_length < OCA_RSA3072_PUBKEY_BYTES ||
        signature->length != OCA_RSA3072_SIGNATURE_BYTES ||
        public_key->length != OCA_RSA3072_PUBKEY_BYTES) {
        return OCA_FAIL_SIGNATURE;
    }

    if (be32_load(public_key->bytes + OCA_RSA3072_MODULUS_BYTES) != OCA_RSA_EXPONENT_F4) {
        return OCA_FAIL_SIGNATURE;
    }

    if (plat_sha256(signed_region, signed_region_len, digest) != OCA_OK) {
        return OCA_FAIL_CALLBACK_UNAVAILABLE;
    }

    if (!rsa_signature_in_range(signature->bytes, public_key->bytes)) {
        simputs("RSA_SIG_RANGE\n");
        return OCA_FAIL_SIGNATURE;
    }

    const int rc = rsa_3072_verify(digest, signature->bytes, public_key->bytes);
    const uint32_t rc2 = harden_u32((uint32_t)rc);
    if (rc == RSA_VERIFY_OK && rc2 == (uint32_t)RSA_VERIFY_OK) {
        vrec_set_classic();
        return OCA_OK;
    }
    if (rc == RSA_VERIFY_MISMATCH && rc2 == (uint32_t)RSA_VERIFY_MISMATCH) {
        return OCA_FAIL_SIGNATURE;
    }
    // The backup slot is verified by the same OTBN, so a fault halts.
    rom_crypto_fault_halt(ROM_ENGINE_OTBN, (uint32_t)rc);
    return OCA_FAIL_SIGNATURE;
}

// -- payload decryption -----------------------------------------------------
//
// The library supplies no cipher and no key material. It has already verified
// payload_hash over the CIPHERTEXT before calling this, and will verify
// payload_hash_chain and every TOC entry hash over the plaintext afterwards, so
// this callback owns exactly three things: resolve the secret, derive the key,
// and run the cipher.
//
// Decrypting IN PLACE is deliberate and explicitly supported: `iv` and
// `kdf_input` point into the manifest body rather than the payload, so
// overwriting the payload cannot disturb the derivation inputs. On a part whose
// staging area is a 256 KiB SRAM, a second payload-sized buffer is not free.
//
// The ciphertext hash being checked first is also what keeps aes_pkcs7_strip()
// off the end of a padding oracle: an attacker cannot submit chosen ciphertexts
// here, because anything they alter fails payload_hash before this runs.

// The provisioned class secret lives in the CLASS_KEY fuse bank (32 bytes).
// encryption_shared_secret_select is a 1-based INDEX naming which provisioned
// secret to use, never key material itself; this part provisions exactly one.
#define OCA_CLASS_KEY_BYTES 32u
#define OCA_SECRET_SLOT_CLASS_KEY 1u

static oca_result_t plat_decrypt_payload(const oca_decrypt_input_t *in,
                                         const uint8_t **out_plaintext, size_t *out_plaintext_len) {
    if (in == NULL || out_plaintext == NULL || out_plaintext_len == NULL ||
        in->ciphertext == NULL || in->iv == NULL || in->kdf_input == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }

    // Confirmed entropy source is functional on entry, as in every crypto callback.
    // The cipher on AES, whose masking PRNG reseeds off EDN before the core will
    // report STATUS.IDLE otherwise
    ENTROPY_PREREQ();

    uint32_t key_bits;
    switch (in->cipher) {
    case OCA_ENCRYPTION_TYPE_AES_128_CBC:
        key_bits = 128u;
        break;
    case OCA_ENCRYPTION_TYPE_AES_256_CBC:
        key_bits = 256u;
        break;
    default:
        // The library already rejects anything else, so this is belt-and-braces
        // rather than the primary gate.
        return OCA_FAIL_DECRYPT;
    }

    if (in->secret_select != OCA_SECRET_SLOT_CLASS_KEY) {
        // A slot this part does not provision. Distinct from a decrypt failure:
        // the image may be perfectly good and simply built for another device.
        simputs("DECRYPT_NO_SECRET\n");
        return OCA_FAIL_NO_PROVISIONED_SECRET;
    }
    if (in->ciphertext_len > (size_t)UINT32_MAX) {
        return OCA_FAIL_INVALID_ARG;
    }

    // A read-locked bank reads as a non-zero sentinel, which would pass the
    // empty-bank check below and derive a key from it.
    if (fuse_read_locked(SEP_EFUSE_MAP__LOCKS__CLASS_KEY_READ_LOCK_bp)) {
        simputs("DECRYPT_CLASS_KEY_LOCKED\n");
        return OCA_FAIL_NO_PROVISIONED_SECRET;
    }

    uint8_t secret[OCA_CLASS_KEY_BYTES];
    fuse_read_bytes(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CLASS_KEY_BASE_ADDR, secret,
                    OCA_CLASS_KEY_BYTES);

    // An erased CLASS_KEY bank is all zeroes. Deriving from it would produce a
    // deterministic key and "successfully" decrypt to garbage, which then fails
    // the plaintext hash with a misleading verdict. Refusing here names the real
    // problem: this part was never provisioned with the secret.
    uint32_t any = 0u;
    for (uint32_t i = 0; i < OCA_CLASS_KEY_BYTES; ++i) {
        any |= secret[i];
    }
    if (any == 0u) {
        simputs("DECRYPT_CLASS_KEY_EMPTY\n");
        explicit_memzero(secret, sizeof secret);
        return OCA_FAIL_NO_PROVISIONED_SECRET;
    }

    report_status(STATUS_TYPE_INFO, SEP_MSG_DECRYPTION_START);

    // An engine fault halts, as the backup slot would be decrypted by the same
    // engines; the key material is cleared before the halt reports anything.
    // aes_init() takes nothing from the manifest, so any failure is a fault.
    int rc = aes_init();
    const uint32_t init2 = harden_u32((uint32_t)rc);
    if (rc != AES_OK) {
        explicit_memzero(secret, sizeof secret);
        rom_crypto_fault_halt(ROM_ENGINE_AES, (uint32_t)rc);
    }
    if (init2 != (uint32_t)AES_OK) {
        explicit_memzero(secret, sizeof secret);
        return OCA_FAIL_DECRYPT;
    }

    uint8_t key[32];
    rc = oca_derive_payload_key(secret, OCA_CLASS_KEY_BYTES, in->kdf_input, key_bits, key);
    explicit_memzero(secret, sizeof secret);
    if (rc != KDF_OK) {
        simputs("KDF_FAIL\n");
        explicit_memzero(key, sizeof key);
        if (rc != KDF_ERR_INPUT) {
            rom_crypto_fault_halt(ROM_ENGINE_KDF, (uint32_t)rc);
        }
        return OCA_FAIL_DECRYPT;
    }

    // Cast away const to decrypt in place. The library documents this aliasing
    // as supported and hands us a buffer the ROM itself staged, so the const is
    // about the library's own discipline rather than the memory being read-only.
    uint8_t *buf = (uint8_t *)(uintptr_t)in->ciphertext;
    rc = aes_cbc_decrypt(buf, (uint32_t)in->ciphertext_len, key, key_bits / 8u, in->iv);
    explicit_memzero(key, sizeof key);
    if (rc != AES_OK) {
        simputs("AES_DEC_FAIL\n");
        if (rc != AES_ERR_INPUT) {
            rom_crypto_fault_halt(ROM_ENGINE_AES, (uint32_t)rc);
        }
        return OCA_FAIL_DECRYPT;
    }

    uint32_t plain_len = 0u;
    if (aes_pkcs7_strip(buf, (uint32_t)in->ciphertext_len, &plain_len) != 0) {
        return OCA_FAIL_DECRYPT;
    }

    report_status(STATUS_TYPE_INFO, SEP_MSG_DECRYPTION_END);
    simputs("DECRYPT_OK\n");

    *out_plaintext = buf;
    *out_plaintext_len = (size_t)plain_len;
    return OCA_OK;
}

// -- root-key authorization (the trust anchor) ------------------------------
//
// The library authenticates a manifest against the key the manifest carries, so
// it can only establish that SOME private key signed it. This is the callback
// that says whose, and it is the reason secure boot decides anything at all.
//
// Slot numbering is NOT this file's invention. public_key_select_classic and the
// CHIPLET_PUBK_REVOKE bitmap index the same key entries -- the RDL says "each key
// entry maps to one bit here" -- so the two must agree bit for bit. If they did
// not, revoking slot N and authorizing slot N would name different keys and
// revocation would be decorative. The map, from CHIPLET_PUBK_REVOKE's own
// description in sep_efuse_map.rdl:
//
//   [5:0]   ROM chiplet-creator classical keys (0,1 are the development keys)
//   [7:6]   reserved
//   [13:8]  ROM chiplet-creator PQC keys
//   [15:14] reserved
//   [17:16] CHIPLET_PUBK_HASH0 / 1
//   [19:18] CHIPLET_PUBK_PQC_HASH0 / 1
//   [21:20] SIP_PUBK_HASH0 / SIP_PUBK_PQC_HASH0
//   [23:22] SYS_PUBK_HASH  / SYS_PUBK_PQC_HASH
//   [25:24] SIP_PUBK_HASH1 / SIP_PUBK_PQC_HASH1
//   [31:26] reserved
//
// Every slot belongs to one signature class, and a key is only looked up in its
// own class's band: a classical key never resolves to a PQC anchor or the other
// way round.
//
// The fuse-bank addresses are the generated SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_* symbols.
// The RDL's description text spans the full octets, [7:0] and [15:8]. This ROM
// narrows each: the top two slots of both ROM octets are reserved, so the
// classical band is [5:0] and the PQC band is [13:8]. The narrowing lives here
// because the key model is defined by this file -- the fuse gives 32 bits and
// the manifest gives a bitmap, and nothing but this code assigns them meaning.
// A reserved slot is refused as reserved rather than as unprovisioned: the two
// are different statements, one about the format and one about this part.
#define OCA_KEY_SLOT_ROM_CLASSICAL_LAST 5u          // [5:0]
#define OCA_KEY_SLOT_ROM_CLASSICAL_RESERVED_LAST 7u // [7:6]  reserved
#define OCA_KEY_SLOT_ROM_PQC_FIRST 8u               // [13:8]
#define OCA_KEY_SLOT_ROM_PQC_LAST 13u
#define OCA_KEY_SLOT_ROM_PQC_RESERVED_LAST 15u // [15:14] reserved
#define OCA_KEY_SLOT_MAX 25u                   // [31:26] reserved

_Static_assert(NUM_PUBLIC_KEY_DIGESTS == OCA_KEY_SLOT_ROM_CLASSICAL_LAST + 1u,
               "the classical ROM band and public_key_digests must be the same size");
_Static_assert(NUM_PQC_PUBLIC_KEY_DIGESTS ==
                   OCA_KEY_SLOT_ROM_PQC_LAST - OCA_KEY_SLOT_ROM_PQC_FIRST + 1u,
               "the PQC ROM band and pqc_public_key_digests must be the same size");

// Low 32 flags of a 16-byte OCA flag field, for the console echoes below.
static uint32_t oca_flags_low32(const uint8_t *f) {
    return (uint32_t)f[0] | ((uint32_t)f[1] << 8) | ((uint32_t)f[2] << 16) | ((uint32_t)f[3] << 24);
}

// Each OTP key slot: its digest bank, that bank's LOCKS read lock and its
// signature class.
#define OTP_SLOT(n, bank, pqc) \
    { \
        (n), (pqc), SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_##bank##_BASE_ADDR, \
            SEP_EFUSE_MAP__LOCKS__##bank##_READ_LOCK_bp \
    }
static const struct {
    uint8_t slot;
    bool pqc;
    uint32_t addr;
    uint32_t lock;
} k_otp_slots[] = {
    OTP_SLOT(16u, CHIPLET_PUBK_HASH0, false),    OTP_SLOT(17u, CHIPLET_PUBK_HASH1, false),
    OTP_SLOT(18u, CHIPLET_PUBK_PQC_HASH0, true), OTP_SLOT(19u, CHIPLET_PUBK_PQC_HASH1, true),
    OTP_SLOT(20u, SIP_PUBK_HASH0, false),        OTP_SLOT(21u, SIP_PUBK_PQC_HASH0, true),
    OTP_SLOT(22u, SYS_PUBK_HASH, false),         OTP_SLOT(23u, SYS_PUBK_PQC_HASH, true),
    OTP_SLOT(24u, SIP_PUBK_HASH1, false),        OTP_SLOT(25u, SIP_PUBK_PQC_HASH1, true),
};
#undef OTP_SLOT

// Resolve an OTP key slot to its bank, lock and class. Returns false for a slot
// that names no OTP bank.
static bool otp_key_digest_addr(uint32_t slot, uint32_t *out_addr, uint32_t *out_lock,
                                oca_key_algorithm_t *out_class) {
    for (uint32_t i = 0u; i < sizeof(k_otp_slots) / sizeof(k_otp_slots[0]); ++i) {
        if (k_otp_slots[i].slot == slot) {
            *out_addr = k_otp_slots[i].addr;
            *out_lock = k_otp_slots[i].lock;
            *out_class = k_otp_slots[i].pqc ? OCA_KEY_ALGO_PQC : OCA_KEY_ALGO_CLASSIC;
            return true;
        }
    }
    return false;
}

// The number of public key bytes the class's anchor digest covers, or 0 when the
// key is not one this ROM can anchor. The class comes from key_algorithm alone,
// never from primitive_type, so a key labelled with the other class fails that
// class's shape rule.
//
// The library gives this callback one failure code, so each refusal surfaces as
// ROOT_KEY_UNAUTHORIZED. They are very different problems -- an unsigned image
// on a part that demands signing, an algorithm this ROM does not implement, an
// encoding it does not parse, a key of the wrong size -- so each gets its own
// console marker. Without them a triage starts from "invalid key hash", which is
// the one thing none of them is.
static uint32_t anchored_key_bytes(const oca_crypto_blob_t *key) {
    const bool pqc = key->key_algorithm == OCA_KEY_ALGO_PQC;
    if (!pqc && key->key_algorithm != OCA_KEY_ALGO_CLASSIC) {
        simputs("PUBK_ALGO_UNSUPPORTED\n");
        return 0u;
    }
    if (key->primitive_type == OCA_PRIMITIVE_NONE) {
        simputs("PUBK_NO_SIGNATURE\n");
        return 0u;
    }
    const oca_primitive_type_t want =
        pqc ? OCA_PRIMITIVE_ML_DSA_87 : OCA_PRIMITIVE_RSA_3072_PKCS1V15_SHA256;
    if (key->primitive_type != want) {
        simputs("PUBK_ALGO_UNSUPPORTED\n");
        return 0u;
    }
    if (key->encoding != OCA_ENCODING_RAW) {
        simputs("PUBK_ENCODING_UNSUPPORTED\n");
        return 0u;
    }
    const uint32_t key_bytes = pqc ? OCA_PQC_ML_DSA_87_PUBLIC_KEY_BYTES : OCA_RSA3072_PUBKEY_BYTES;
    if (key->field_length < key_bytes) {
        simputs("PUBK_FIELD_TOO_SMALL\n");
        return 0u;
    }
    if (key->length != key_bytes) {
        simputs("PUBK_LENGTH_INVALID\n");
        return 0u;
    }
    return pqc ? OCA_PQC_ML_DSA_87_PUBLIC_KEY_BYTES : OCA_RSA3072_MODULUS_BYTES;
}

static oca_result_t plat_is_key_authorized(const oca_crypto_blob_t *public_key,
                                           const uint8_t select[16]) {
    if (public_key == NULL || select == NULL || public_key->bytes == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }
    const uint32_t hashed_bytes = anchored_key_bytes(public_key);
    if (hashed_bytes == 0u) {
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }
    const bool pqc = public_key->key_algorithm == OCA_KEY_ALGO_PQC;

    // public_key_select is a 128-bit bitmap. Resolve it to the one slot it
    // names; more than one set bit is ambiguous about which anchor applies, so
    // refuse rather than pick.
    int slot = -1;
    for (uint32_t bit = 0; bit < 128u; ++bit) {
        if ((select[bit / 8u] >> (bit % 8u)) & 1u) {
            if (slot >= 0) {
                simputs("PUBK_SEL_AMBIGUOUS\n");
                return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
            }
            slot = (int)bit;
        }
    }
    if (slot < 0) {
        simputs("PUBK_SEL_EMPTY\n");
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }

    // The slot number, not just the verdict: every refusal below names a
    // reason but not which anchor was asked for, and DV attributes a key
    // decision to a slot.
    simputshex32("PUBK_SEL=", (uint32_t)slot);

    const uint32_t s = (uint32_t)slot;
    if (s > OCA_KEY_SLOT_MAX ||
        (s > OCA_KEY_SLOT_ROM_CLASSICAL_LAST && s <= OCA_KEY_SLOT_ROM_CLASSICAL_RESERVED_LAST) ||
        (s > OCA_KEY_SLOT_ROM_PQC_LAST && s <= OCA_KEY_SLOT_ROM_PQC_RESERVED_LAST)) {
        // Reserved, not merely unheld: no part of this generation may assign
        // [7:6], [15:14] or [31:26], so the refusal names the format rather than
        // this device.
        simputs("PUBK_SLOT_RESERVED\n");
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }

    const uint8_t *rom_digest = NULL;
    uint32_t addr = 0u;
    uint32_t lock = 0u;
    oca_key_algorithm_t slot_class;
    if (s <= OCA_KEY_SLOT_ROM_CLASSICAL_LAST) {
        slot_class = OCA_KEY_ALGO_CLASSIC;
        rom_digest = public_key_digests[s].digest;
    } else if (s <= OCA_KEY_SLOT_ROM_PQC_LAST) {
        slot_class = OCA_KEY_ALGO_PQC;
        rom_digest = pqc_public_key_digests[s - OCA_KEY_SLOT_ROM_PQC_FIRST].digest;
    } else if (!otp_key_digest_addr(s, &addr, &lock, &slot_class)) {
        simputs("PUBK_SLOT_RESERVED\n");
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }
    if ((slot_class == OCA_KEY_ALGO_PQC) != pqc) {
        // A key may only name a slot of its own class.
        simputs(pqc ? "PUBK_SLOT_CLASSICAL\n" : "PUBK_SLOT_PQC_UNSUPPORTED\n");
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }

    uint8_t anchor[32];
    if (s <= OCA_KEY_SLOT_ROM_PQC_LAST) {
        // A NULL entry is an empty ROM slot, not a licence to skip the hash
        // check, which would accept any key naming it.
        if (rom_digest == NULL) {
            simputs("PUBK_SLOT_UNPROVISIONED\n");
            return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
        }
        for (uint32_t i = 0; i < 32u; ++i) {
            anchor[i] = rom_digest[i];
        }
    } else {
        // A read-locked bank reads as a sentinel, not the anchor: the device
        // cannot say whether it trusts this key.
        if (fuse_read_locked(lock)) {
            simputs("PUBK_OTP_LOCKED\n");
            return OCA_FAIL_CALLBACK_UNAVAILABLE;
        }
        fuse_read_bytes(addr, anchor, 32u);
    }
    // An all-zero digest is never an anchor, whether a ROM entry or an erased
    // bank: a key whose SHA-256 is zero is not a realistic forgery, but an
    // unburned part accepting a zero digest would be.
    uint32_t any = 0u;
    for (uint32_t i = 0; i < 32u; ++i) {
        any |= anchor[i];
    }
    if (any == 0u) {
        simputs(s <= OCA_KEY_SLOT_ROM_PQC_LAST ? "PUBK_SLOT_UNPROVISIONED\n" : "PUBK_OTP_EMPTY\n");
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }

    uint8_t digest[32];
    const int rc = sha256(public_key->bytes, hashed_bytes, digest);
    const uint32_t rc2 = harden_u32((uint32_t)rc);
    if (rc != 0) {
        simputs("PUBK_HASH_TIMEOUT\n");
        rom_crypto_fault_halt(ROM_ENGINE_HMAC, (uint32_t)rc);
    }
    if (rc2 != 0u) {
        return OCA_FAIL_CALLBACK_UNAVAILABLE;
    }

    // Constant time: the anchor is not secret, but the comparison is
    // attacker-driven and an early exit leaks how much of a forged key matched.
    // The manifest carries its own key, so this is the only check that binds it
    // to the device. It runs twice: the second pass goes in reverse over
    // laundered bytes, with a laundered bound, and must count all 32 bytes.
    uint32_t diff = 0u;
    for (uint32_t i = 0; i < 32u; ++i) {
        diff |= (uint32_t)(digest[i] ^ anchor[i]);
    }
    uint32_t diff2 = 0u;
    uint32_t n2 = 0u;
    for (uint32_t i = harden_u32(32u); i-- > 0u;) {
        diff2 |= harden_u32(digest[i]) ^ harden_u32(anchor[i]);
        ++n2;
    }
    const uint32_t diff_h = harden_u32(diff);
    if (diff != 0u) {
        simputs("PUBK_UNAUTHORIZED\n");
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }
    if (diff2 != 0u || n2 != 32u || diff_h != 0u) {
        simputs("PUBK_UNAUTHORIZED\n");
        return OCA_FAIL_ROOT_KEY_UNAUTHORIZED;
    }
    simputs("PUBK_AUTHORIZED\n");
    return OCA_OK;
}

// -- OTP identity / lifecycle / version -------------------------------------

static oca_hw_result_t plat_get_identity_bytes(oca_id_kind_t field, uint8_t out[32]) {
    uint32_t base;
    uint32_t lock;

    if (out == NULL) {
        return OCA_HW_ERROR;
    }
    switch (field) {
    case OCA_ID_CHIPLET:
        base = SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SEP_CHIPLET_ID_BASE_ADDR;
        lock = SEP_EFUSE_MAP__LOCKS__SEP_CHIPLET_ID_READ_LOCK_bp;
        break;
    case OCA_ID_PACKAGE:
        base = SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SEP_SIP_ID_BASE_ADDR;
        lock = SEP_EFUSE_MAP__LOCKS__SEP_SIP_ID_READ_LOCK_bp;
        break;
    case OCA_ID_SYSTEM:
        base = SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_SEP_SYS_ID_BASE_ADDR;
        lock = SEP_EFUSE_MAP__LOCKS__SEP_SYS_ID_READ_LOCK_bp;
        break;
    default:
        return OCA_HW_ERROR;
    }
    if (fuse_read_locked(lock)) {
        simputs("IDENTITY_LOCKED\n");
        return OCA_HW_UNAVAILABLE;
    }
    fuse_read_bytes(base, out, OCA_IDENTITY_BYTES);
    return OCA_HW_OK;
}

static oca_hw_result_t plat_get_lifecycle_state(oca_lifecycle_level_t level,
                                                oca_lifecycle_token_t *out_state) {
    if (out_state == NULL) {
        return OCA_HW_ERROR;
    }
    // Write the output before any early return: the contract asks for
    // OCA_LIFECYCLE_UNKNOWN rather than an untouched buffer.
    *out_state = OCA_LIFECYCLE_UNKNOWN;

    // SEP fuses carry a chiplet lifecycle only. Package and system levels are
    // not provisioned on this part, and OCA_HW_UNAVAILABLE is the honest answer
    // -- it fails the manifest, which is correct: a manifest constraining a
    // level this device cannot report must not boot on it.
    if (level != OCA_LIFECYCLE_LEVEL_CHIPLET) {
        return OCA_HW_UNAVAILABLE;
    }

    uint32_t lc = lc_read_state();
    if (!lc_state_is_valid(lc)) {
        return OCA_HW_ERROR;
    }

    // Decoded SEP encoding -> the manifest's own token values. Deliberately a
    // switch rather than arithmetic: the two encodings agree on nothing, and the
    // SEP RMA states are ranges (lifecycle.h LC_STATE_RMA_*_LO/HI).
    switch (lc) {
    case LC_STATE_TEST_DEV:
        *out_state = OCA_LIFECYCLE_TEST_DEV;
        break;
    case LC_STATE_PROD:
        *out_state = OCA_LIFECYCLE_PROD;
        break;
    case LC_STATE_PROD_END:
        *out_state = OCA_LIFECYCLE_PROD_END;
        break;
    case LC_STATE_RMA_SIP_LO:
    case LC_STATE_RMA_SIP_HI:
        *out_state = OCA_LIFECYCLE_RMA_SIP;
        break;
    case LC_STATE_RMA_CHIPLET_LO:
    case LC_STATE_RMA_CHIPLET_HI:
        *out_state = OCA_LIFECYCLE_RMA_CHIPLET;
        break;
    default:
        return OCA_HW_ERROR;
    }
    return OCA_HW_OK;
}

static oca_hw_result_t plat_get_version(oca_version_level_t level, uint16_t *out_major,
                                        uint16_t *out_minor) {
    (void)level;
    if (out_major == NULL || out_minor == NULL) {
        return OCA_HW_ERROR;
    }
    // No version-range fuses are provisioned on SEP. Reporting UNAVAILABLE makes
    // a manifest that constrains a version range fail closed; the test configs
    // do not set one, so this is never reached by the current images.
    *out_major = 0;
    *out_minor = 0;
    return OCA_HW_UNAVAILABLE;
}

// -- secure-boot posture ----------------------------------------------------
//
// Both reporters must be stable for a whole validation: the library re-derives
// the determination at every gated check and compares it against the recorded
// one, so a value that changes mid-validation is OCA_FAIL_SECURE_BOOT_STATE_
// CHANGED. Both read fuse shadows that are frozen well before this point.

static oca_secure_bool_t plat_is_secure_boot_active(void) {
    uint32_t lc = lc_read_state();
    if (lc_state_enforces_secure_boot(lc)) {
        return OCA_SECURE_TRUE;
    }
    // A TEST_DEV or RMA_SiP part with chiplet debug disabled enforces secure
    // boot, so a locked debug posture cannot be bypassed by loading unsigned code.
    //
    // Latched at [S18] so the answer cannot move under the validator's re-checks.
    if (lc_state_follows_debug_lock(lc) && chiplet_debug_disabled()) {
        return OCA_SECURE_TRUE;
    }
    return OCA_SECURE_FALSE;
}

static oca_secure_bool_t plat_is_secure_boot_disabled(void) {
    // The value [S18] latched, not a fresh read of the shadow. rsvd[31:1] is
    // driven from the fuse array, so a whole-word test here would let any of 31
    // bits disable enforcement while bl0_state and the boot measurement -- which
    // mask -- recorded that it had not been disabled.
    //
    // Latched rather than re-read so this answer cannot move mid-validation:
    // the library rejects a determination that changes under it, and the [S18]
    // sample is the one taken before any untrusted input was staged.
    return sboot_dis_disabled() ? OCA_SECURE_TRUE : OCA_SECURE_FALSE;
}

// -- device-stored secure-boot state (reads only) ---------------------------

static oca_result_t plat_get_root_key_revocation(oca_key_algorithm_t algo, uint8_t out[16]) {
    if (out == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }
    (void)algo;
    for (uint32_t i = 0; i < 16u; ++i) {
        out[i] = 0u;
    }
    // A read-locked word reads as a sentinel; the validator refuses the manifest
    // rather than checking revocation against it.
    if (fuse_read_locked(SEP_EFUSE_MAP__LOCKS__CHIPLET_PUBK_REVOKE_READ_LOCK_bp)) {
        simputs("PUBK_REVOKE_LOCKED\n");
        return OCA_FAIL_CALLBACK_UNAVAILABLE;
    }
    // CHIPLET_PUBK_REVOKE is a single 32-bit bank (next base is 4 bytes on), so
    // only the low 32 of the 128 revocation bits are backed by fuses here. The
    // rest stay zero. Its bits are key slots, and the slot ranges of the two
    // families do not overlap, so both read the whole word.
    fuse_read_bytes(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_CHIPLET_PUBK_REVOKE_BASE_ADDR, out, 4u);
    simputshex32("PUBK_REVOKE=", oca_flags_low32(out));
    return OCA_OK;
}

// -- signature posture ------------------------------------------------------
//
// Called only when secure boot is in force, where the validator refuses every
// manifest without them.

// One nibble per signed entity, ROOT key in b[3:0]: bit 0 classical, bit 1 PQC.
// Only the ROOT nibble comes from the device, as REQUIRED_ALGS.chiplet_algs[1:0];
// the other entities' fields and REQUIRED_SIGNERS describe signers this ROM does
// not verify. A fuse it cannot read or does not understand leaves the device's
// required cohort unknown, which no other slot can resolve, so it halts.
static oca_result_t plat_get_signature_cohort_enforce(uint8_t out[8]) {
    if (out == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }
    const bool locked = fuse_read_locked(SEP_EFUSE_MAP__LOCKS__REQUIRED_ALGS_READ_LOCK_bp);
    const uint32_t locked2 = harden_u32((uint32_t)locked);
    if (locked) {
        rom_posture_halt(SEP_EFUSE_MAP__LOCKS__REQUIRED_ALGS_READ_LOCK_bp);
    }
    if (locked2 != 0u) {
        return OCA_FAIL_CALLBACK_UNAVAILABLE;
    }

    const uint32_t required =
        mmio_read32(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REQUIRED_ALGS_BASE_ADDR);
    const uint32_t algs = (required & SEP_EFUSE_MAP__REQUIRED_ALGS__CHIPLET_ALGS_bm) >>
                          SEP_EFUSE_MAP__REQUIRED_ALGS__CHIPLET_ALGS_bp;
    const uint32_t algs2 = harden_u32(algs);
    if ((algs & ~OCA_COHORT_KNOWN_BITS) != 0u) {
        rom_posture_halt(algs);
    }
    if ((algs2 & ~OCA_COHORT_KNOWN_BITS) != 0u) {
        return OCA_FAIL_CALLBACK_UNAVAILABLE;
    }

    out[0] = (uint8_t)algs;
    for (uint32_t i = 1u; i < 8u; ++i) {
        out[i] = 0u;
    }
    simputshex32("REQUIRED_ALGS_ROOT=", algs);
    return OCA_OK;
}

// No fuse records revoked signature classes, so nothing is revoked.
static oca_result_t plat_get_signature_class_revoke(uint8_t out[8]) {
    if (out == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }
    for (uint32_t i = 0u; i < 8u; ++i) {
        out[i] = 0u;
    }
    return OCA_OK;
}

static oca_result_t plat_get_security_version(uint8_t out[16]) {
    if (out == NULL) {
        return OCA_FAIL_INVALID_ARG;
    }
    // The library's test is `manifest & device == device` -- the manifest must
    // be a bit-superset of what the device has accumulated. eFuse bits only ever
    // go 0 -> 1, so the raw fuse image is already exactly that monotone bit set;
    // no thermometer-to-count conversion belongs here.
    //
    // BL1_VERSION is a 32-byte bank; only its low 16 bytes map onto OCA's
    // 128-bit field. Anything set above bit 127 cannot be expressed and is not
    // read.
    if (fuse_read_locked(SEP_EFUSE_MAP__LOCKS__BL1_VERSION_READ_LOCK_bp)) {
        simputs("BL1_VERSION_LOCKED\n");
        return OCA_FAIL_CALLBACK_UNAVAILABLE;
    }
    fuse_read_bytes(SEP_TOP_SEP_EFUSE_WRAP_SEP_EFUSE_MAP_BL1_VERSION_BASE_ADDR, out, 16u);

    // The device's side of the rollback comparison. The verdict is a single
    // result code, so which flags the device holds is not recoverable from it.
    // Low 32 flags only -- that is the width the fuse bank backs. The manifest's
    // side is echoed by oca_boot.c before validation, where the staged body is
    // in hand.
    simputshex32("FUSE_VER=", oca_flags_low32(out));
    return OCA_OK;
}

// -- the table --------------------------------------------------------------
//
// Designated initialisers, so the unwired entries are explicit by absence and a
// callback added upstream defaults to NULL (fail-closed) rather than to whatever
// the next field happened to be.
//
// set_root_key_revocation / set_security_version / set_signature_cohort_enforce
// / set_signature_class_revoke are deliberately absent: the ROM has no OTP
// programming path, and oca_commit_security_state() is not called. Anti-rollback
// and revocation are therefore *enforced* against the fuses but never *advanced*
// by a successful boot. Wiring these means adding an irreversible-write driver.
//
// describe_field is diagnostics-only and costs ROM for string tables, so it is
// left out as well.
static const oca_callbacks_t sep_callbacks = {
    .sha256 = plat_sha256,
    .verify_signature = plat_verify_signature,
    .decrypt_payload = plat_decrypt_payload,
    .get_identity_bytes = plat_get_identity_bytes,
    .get_lifecycle_state = plat_get_lifecycle_state,
    .get_version = plat_get_version,
    .is_secure_boot_active = plat_is_secure_boot_active,
    .is_secure_boot_disabled = plat_is_secure_boot_disabled,
    .is_key_authorized = plat_is_key_authorized,
    .get_root_key_revocation = plat_get_root_key_revocation,
    .get_security_version = plat_get_security_version,
    .get_signature_cohort_enforce = plat_get_signature_cohort_enforce,
    .get_signature_class_revoke = plat_get_signature_class_revoke,
};

const oca_callbacks_t *sep_oca_callbacks(void) {
    return &sep_callbacks;
}
