# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.hazmat.primitives import serialization

PROD = Path(__file__).resolve().parents[1]
GENERATE = PROD / "tools/generate_key_digests.py"
CHECK = PROD / "tools/check_release_image.py"
TEST_KEYS = PROD / "tests/signing_keys"
MLDSA87_TEST_KEY = TEST_KEYS / "mldsa87_test_private_key.pem"
RSA_ROM_KEY0 = TEST_KEYS / "rsa_private_key.rom_key0.pem"

PQC_ROM_SLOTS = 6
MLDSA87_PUBLIC_KEY_BYTES = 2592
RSA_MODULUS_BYTES = 384


def load_private(path: Path):
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def mldsa87_public_key(path: Path) -> bytes:
    raw = (
        load_private(path)
        .public_key()
        .public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    )
    assert len(raw) == MLDSA87_PUBLIC_KEY_BYTES
    return raw


def rsa_modulus(path: Path) -> bytes:
    n = load_private(path).public_key().public_numbers().n
    return n.to_bytes(RSA_MODULUS_BYTES, "big")


def run(*args: str | Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *map(str, args)], capture_output=True, text=True, check=False
    )


def parse_table(source: str, table: str) -> list[bytes | None]:
    """The digests ``table`` holds, in order: the 32 bytes, or None for a NULL entry."""
    arrays = {
        name: bytes(int(b, 16) for b in re.findall(r"0x([0-9a-fA-F]{2})", body))
        for name, body in re.findall(
            r"static const uint8_t (\w+)\[[^\]]*\]\s*=\s*\{(.*?)\};", source, re.S
        )
    }
    match = re.search(rf"\b{table}\[[^\]]*\]\s*=\s*\{{(.*?)\n\}};", source, re.S)
    assert match, f"the generated source defines no {table} table"
    entries = []
    for ref in re.findall(r"\.digest\s*=\s*([^}]+?)\s*\}", match.group(1)):
        if re.fullmatch(r"(\(void \*\)0|NULL|0)", ref):
            entries.append(None)
        else:
            assert ref in arrays, f"{table} names {ref}, which the source does not define"
            entries.append(arrays[ref])
    return entries


def is_empty(entry: bytes | None) -> bool:
    return entry is None or not any(entry)


class KeyDigestTablesTest(unittest.TestCase):
    def generate(self, keys_dir: Path, key_form: str) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "key_digests.c"
            result = run(GENERATE, "--keys-dir", keys_dir, "--key-form", key_form, "-o", out)
            self.assertEqual(result.returncode, 0, result.stderr)
            return out.read_text()

    def test_debug_build_anchors_the_rsa_test_keys_in_rom_slots_0_to_5(self):
        table = parse_table(self.generate(TEST_KEYS, "private"), "public_key_digests")
        want = [
            hashlib.sha256(rsa_modulus(TEST_KEYS / f"rsa_private_key.rom_key{n}.pem")).digest()
            for n in range(6)
        ]
        self.assertEqual(table, want)

    def test_debug_build_anchors_the_test_key_in_pqc_slot_8_only(self):
        table = parse_table(self.generate(TEST_KEYS, "private"), "pqc_public_key_digests")
        self.assertEqual(len(table), PQC_ROM_SLOTS)
        want = hashlib.sha256(mldsa87_public_key(MLDSA87_TEST_KEY)).digest()
        self.assertEqual(table[0], want)
        for slot, entry in enumerate(table[1:], start=9):
            self.assertTrue(is_empty(entry), f"PQC ROM slot {slot} is not empty")

    def test_release_build_has_no_pqc_anchor(self):
        with tempfile.TemporaryDirectory() as tmp:
            keys_dir = Path(tmp)
            for n in range(6):
                public = load_private(TEST_KEYS / f"rsa_private_key.rom_key{n}.pem").public_key()
                (keys_dir / f"rsa_public_key.rom_key{n}.pem").write_bytes(
                    public.public_bytes(
                        serialization.Encoding.PEM,
                        serialization.PublicFormat.SubjectPublicKeyInfo,
                    )
                )
            table = parse_table(self.generate(keys_dir, "public"), "pqc_public_key_digests")
        self.assertEqual(len(table), PQC_ROM_SLOTS)
        for slot, entry in enumerate(table, start=8):
            self.assertTrue(is_empty(entry), f"release PQC ROM slot {slot} is not empty")


class ReleaseImageCheckTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pk = mldsa87_public_key(MLDSA87_TEST_KEY)
        modulus = rsa_modulus(RSA_ROM_KEY0)
        cls.material = {
            "ML-DSA-87 public key": pk,
            "ML-DSA-87 public key SHA-256": hashlib.sha256(pk).digest(),
            "RSA modulus": modulus,
            "RSA modulus SHA-256": hashlib.sha256(modulus).digest(),
        }

    def check(self, image: bytes) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "image.bin"
            path.write_bytes(image)
            return run(CHECK, "--key", MLDSA87_TEST_KEY, "--key", RSA_ROM_KEY0, path)

    def test_a_clean_image_passes(self):
        result = self.check(os.urandom(64 * 1024))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_any_test_key_material_fails_the_image(self):
        for name, needle in self.material.items():
            with self.subTest(name):
                image = os.urandom(16 * 1024) + needle + os.urandom(16 * 1024)
                result = self.check(image)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr, "the check crashed instead")
                self.assertIn("image.bin", result.stderr)


if __name__ == "__main__":
    unittest.main()
