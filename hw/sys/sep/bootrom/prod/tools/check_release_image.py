#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fail if a release ROM image carries any test key.

The keys in tests/signing_keys/ sign debug images and firmware-test vectors and must
never be a trust anchor. Each --key names one private-key PEM. Its public material is
the 384-byte big-endian modulus of an RSA-3072 key, or the raw 2592-byte public key of
an ML-DSA-87 key, the forms the ROM anchors digest. This scans each image for that
material, raw, byte-reversed and with every 32-bit word byte-swapped, and for its SHA-2
and SHA-3 digests, raw, word-swapped and as hex text: the forms a stored key or anchor
digest would take.

Usage: check_release_image.py --key PEM [--key PEM ...] IMAGE [IMAGE ...]
"""

import argparse
import hashlib
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import mldsa, rsa

RSA_MODULUS_BYTES = 384
MLDSA87_PUBLIC_KEY_BYTES = 2592
DIGESTS = ("sha256", "sha384", "sha512", "sha3_256", "sha3_384", "sha3_512")


def word_swapped(data):
    """data with the bytes of every 32-bit word reversed."""
    return b"".join(data[i : i + 4][::-1] for i in range(0, len(data), 4))


def public_material(path):
    """(kind, bytes) of the public material a ROM anchor would be made from."""
    try:
        key = serialization.load_pem_private_key(Path(path).read_bytes(), password=None)
    except (OSError, ValueError) as e:
        raise SystemExit(f"check_release_image: cannot read private key {path}: {e}") from None
    if isinstance(key, rsa.RSAPrivateKey):
        n = key.public_key().public_numbers().n
        if n.bit_length() != RSA_MODULUS_BYTES * 8:
            raise SystemExit(f"check_release_image: {path} is not an RSA-3072 key")
        return "RSA-3072 modulus", n.to_bytes(RSA_MODULUS_BYTES, "big")
    if isinstance(key, mldsa.MLDSA87PrivateKey):
        raw = key.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        if len(raw) != MLDSA87_PUBLIC_KEY_BYTES:
            raise SystemExit(f"check_release_image: {path} public key is {len(raw)} bytes")
        return "ML-DSA-87 public key", raw
    raise SystemExit(
        f"check_release_image: {path} is a {type(key).__name__}; only RSA-3072 and "
        f"ML-DSA-87 keys anchor this ROM"
    )


def needles(path):
    """Every form of one key's material and digests, keyed by a description."""
    kind, material = public_material(path)
    name = f"{Path(path).name} {kind}"
    out = {
        name: material,
        f"{name} (byte-reversed)": material[::-1],
        f"{name} (word-swapped)": word_swapped(material),
    }
    for alg in DIGESTS:
        digest = hashlib.new(alg, material).digest()
        label = f"{name} {alg.upper()}"
        out[label] = digest
        out[f"{label} (word-swapped)"] = word_swapped(digest)
        out[f"{label} (hex)"] = digest.hex().encode()
        out[f"{label} (HEX)"] = digest.hex().upper().encode()
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--key",
        action="append",
        required=True,
        help="test private key (PEM); repeat for every key",
    )
    ap.add_argument("images", nargs="+", help="release images to scan")
    args = ap.parse_args()

    forms = {}
    for path in args.key:
        forms.update(needles(path))

    found = []
    for image in args.images:
        data = Path(image).read_bytes()
        found += [f"{image}: {name}" for name, needle in forms.items() if needle in data]
    if found:
        print("check_release_image: test key material is in a release image:", file=sys.stderr)
        for line in found:
            print(f"  {line}", file=sys.stderr)
        return 1
    print(
        f"check_release_image: no material from {len(args.key)} test key(s) "
        f"in {len(args.images)} image(s)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
