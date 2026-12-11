<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc. -->
# Test signing keys

Every key in this directory is a **test key**. The private halves are committed so
that debug ROM images, packed test manifests and firmware tests can be built and signed
without a key store. Treat them as public: anyone with a clone can sign with them.

None of them may anchor a release ROM. A `BUILD_TYPE=release` ROM build reads public keys
only, from `release_signing_keys/`, and refuses a directory holding any private key.

| File | Algorithm | Used by |
|---|---|---|
| `rsa_private_key.rom_key0.pem` … `rom_key5.pem` | RSA-3072 | Debug ROM trust anchors (`key_digests.c` is generated from these) and the packed OCA test manifests under `configs/` |
| `ec_private_key.pem` | ECDSA P-256 | The ECDSA boot test manifest (`configs/oca_ecdsa_boot_test.yaml`) |
| `mldsa87_test_private_key.pem` | ML-DSA-87 (seed-only PKCS#8) | Debug ROM PQC trust anchor: ROM key slot 8 in `key_digests.c` is SHA-256 over its raw 2592-byte public key. Also the SEP Adams Bridge ML-DSA-87 firmware test (`hw/sys/sep/dv/fw/tests/abr_mldsa87_verify_test/`), which signs a dummy blob with it at build time. A release ROM anchors no PQC key. |
| `mldsa87_untrusted_private_key.pem` | ML-DSA-87 (seed-only PKCS#8) | A key no ROM or fuse anchor names. The SEP ROM tests sign manifests with it that still select ROM PQC slot 8, so key authorization must refuse them before any ML-DSA-87 verify runs. |

The two ML-DSA-87 keys must stay distinct: the untrusted key is a negative stimulus only
because its public key is not the test key's, whose digest the debug ROM anchors. The
SHA-256 of each raw public key is:

| Key | SHA-256 of the raw 2592-byte public key |
|---|---|
| `mldsa87_test_private_key.pem` | `ee5e14032a8472629fcb875396a9a82b1f86380f088b8cadfcef8405816defff` |
| `mldsa87_untrusted_private_key.pem` | `cd11a0c15a0e92030d0f61b9ba53a5f12427b0861f2f7e78b2c6ef7b120433a7` |

The ML-DSA-87 firmware test's vector generator pins the SHA-256 of the test key's raw public
key and refuses any other key, so replacing that file means updating that pin too, and
regenerating the debug ROM's `key_digests.c`.
