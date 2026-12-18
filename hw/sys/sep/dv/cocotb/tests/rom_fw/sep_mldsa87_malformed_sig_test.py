# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A malformed ML-DSA-87 signature is a bad signature, never a hardware fault.

Each case corrupts one part of the primary's PQC signature, which lies outside the
signed region, so the manifest hash and key authorization still pass. The ROM must
refuse the slot with WARN INVALID_SIGNATURE and boot the backup. It must never report
CRYPTO_HW_FAULT: a manifest can carry any signature bytes, so treating one as a device
fault would let a planted primary halt the part and deny the backup slot.

The signature is c~ (64 bytes), then z (7 polynomials of 256 20-bit coefficients, each
stored as gamma1 - z), then h (omega index bytes, then one count byte per polynomial).
Each testlist entry selects one case with ``+sep_mldsa87_malformed_sig=<case>``:

* hint: the first count byte is set past omega, which Adams Bridge's hint decoder
  refuses (sigdecode_h_invalid);
* hint_order: two adjacent indices of one polynomial are swapped. The set of hint bits
  is unchanged, so only the decoder's strictly-increasing rule can refuse it;
* hint_padding: the last index byte, past the final count, is set non-zero. No hint bit
  changes, so only the decoder's zero-padding rule can refuse it;
* z: the first five z bytes are cleared, so two coefficients decode to gamma1, outside
  the norm bound the verify checks (normcheck_invalid);
* challenge zero and challenge ones: c~ is set to all-zero or all-ones bytes. The
  driver refuses both before it gives Adams Bridge a command: MLDSA_VERIFY_RES reads 0
  after a zeroize, so an all-zero c~ would match a verify that never ran, and an all-ones
  c~ has a ~c~ preload indistinguishable from a zeroize.

The hint, hint_order, hint_padding and z cases run the verify, one ML-DSA command per
slot. Both decoder
rejections clear the verify result rather than setting MLDSA_STATUS.ERROR, so the driver
reports ABR_DRV_ERR_SIG_INVALID. The challenge cases issue no command for the primary.
A malformed t1 is not a case: t1 is part of the public key, whose SHA-256 anchors it,
so key authorization refuses any change before Adams Bridge runs.
"""

from __future__ import annotations

import cocotb
import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_mldsa87_boot_base import (
    BACKUP_SRC,
    NEVER,
    PQC_ACCEPTED,
    SUCCESS_MARKERS,
    msg,
    sep_mldsa87_boot_base,
    status_word,
    warn_for,
)

_ERR = f"MANIFEST_ERR=0x{mm.boot_err('OCA_FAIL_SIGNATURE'):08x}"
# FIPS 204 ML-DSA-87: lambda/4 = 64 challenge bytes, l = 7, 20-bit z coefficients,
# omega = 75, k = 8.
_C_BYTES = 64
_Z_BYTES = 7 * 256 * 20 // 8
_OMEGA = 75
_K = 8
_HINT_INDEX = _C_BYTES + _Z_BYTES
_HINT_COUNTS = _HINT_INDEX + _OMEGA


def _hint(sig: memoryview) -> str:
    sig[_HINT_COUNTS] = 0xFF
    return f"hint count byte {_HINT_COUNTS} set to 0xff (omega {_OMEGA})"


def _hint_order(sig: memoryview) -> str:
    start = 0
    for poly in range(_K):
        end = sig[_HINT_COUNTS + poly]
        if end - start >= 2:
            a = _HINT_INDEX + start
            sig[a], sig[a + 1] = sig[a + 1], sig[a]
            return f"hint indices {start} and {start + 1} of polynomial {poly} swapped"
        start = end
    raise AssertionError("no polynomial in the signature has two hints to swap")


def _hint_padding(sig: memoryview) -> str:
    total = sig[_HINT_COUNTS + _K - 1]
    assert total < _OMEGA, f"the signature carries {total} hints, leaving no padding byte"
    sig[_HINT_INDEX + _OMEGA - 1] = 0x01
    return f"padding index byte {_OMEGA - 1} set to 0x01 ({total} hints)"


def _z(sig: memoryview) -> str:
    sig[_C_BYTES : _C_BYTES + 5] = bytes(5)
    return "z bytes 0-4 cleared (two coefficients decode to gamma1)"


def _challenge_zero(sig: memoryview) -> str:
    sig[:_C_BYTES] = bytes(_C_BYTES)
    return "c~ set to all-zero bytes"


def _challenge_ones(sig: memoryview) -> str:
    sig[:_C_BYTES] = b"\xff" * _C_BYTES
    return "c~ set to all-ones bytes"


# +sep_mldsa87_malformed_sig=<case> selects the corruption, and the ML-DSA commands the
# primary issues before it is refused.
CASES = {
    "hint": (_hint, 1),
    "hint_order": (_hint_order, 1),
    "hint_padding": (_hint_padding, 1),
    "z": (_z, 1),
    "challenge_zero": (_challenge_zero, 0),
    "challenge_ones": (_challenge_ones, 0),
}


@pyuvm.test()
class sep_mldsa87_malformed_sig_test(sep_mldsa87_boot_base):
    """Malformed primary ML-DSA-87 signature -> WARN INVALID_SIGNATURE -> backup boots."""

    required_markers = (
        "MANIFEST_SRC=0x00001000",
        _ERR,
        "MANIFEST_BACKUP",
        BACKUP_SRC,
        *SUCCESS_MARKERS,
    )
    forbidden_markers = NEVER
    marker_counts = {
        "MANIFEST_PRIMARY": 1,
        "MANIFEST_BACKUP": 1,
        _ERR: 1,
        "PUBK_AUTHORIZED": 2,
        "MLDSA_VERIFY_OK": 1,
        "MANIFEST_OK": 1,
    }
    expected_status = [PQC_ACCEPTED[0], warn_for("OCA_FAIL_SIGNATURE"), *PQC_ACCEPTED]
    forbidden_status = (
        status_word("ERROR", msg("CRYPTO_HW_FAULT")),
        status_word("ERROR", msg("MANIFEST_LOAD_FAILED")),
    )

    def mutate_flash_image(self, buf: bytearray) -> bytearray:
        case = cocotb.plusargs.get("sep_mldsa87_malformed_sig", "")
        assert case in CASES, (
            f"+sep_mldsa87_malformed_sig={case!r}; expected one of {sorted(CASES)}"
        )
        start, end = mm.field_span(buf, "primary", "signature_pqc")
        assert end - start >= _HINT_COUNTS + 1, (
            f"signature_pqc is {end - start} bytes; too short for an ML-DSA-87 signature"
        )
        corrupt, primary_cmds = CASES[case]
        self.abr_cmds_before_backup = primary_cmds
        self.abr_cmds_total = primary_cmds + 1
        before = bytes(buf[start:end])
        what = corrupt(memoryview(buf)[start:end])
        assert bytes(buf[start:end]) != before, f"{what} left the signature unchanged"
        mm.verify_layout(buf, "primary")
        self.logger.info("CHK-STIMULUS-SIG: %s: primary ML-DSA-87 signature, %s", case, what)
        return buf


sep_mldsa87_malformed_sig_test.check_contract()
