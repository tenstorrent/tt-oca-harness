# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""PROD refuses a signed manifest whose secure-boot enable flag is cleared.

Only the enforced bit of ``secure_boot_control`` is cleared; the signature, public key and key
select stay in place and the manifest hash is recomputed, but the slot is not re-signed. The
validator ignores signing material on a manifest that does not enforce secure boot, so the
cleared flag is not refused by itself. Under PROD the device enforces secure boot regardless, the
classical class bit names the signature to verify, and the enable flag sits in the signed region:
the key is authorized and RSA runs, and the signature no longer matches, so both slots fail with
``OCA_FAIL_SIGNATURE``.

The question is whether a production image can shed its enable flag and still boot: it cannot,
because a PROD part verifies it anyway. ``sep_firmware_cntl_secure_boot_flow_test`` is the
sibling case, where the signing material is removed as well.
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from env.sep_secure_boot_cases import CASES
from rom_fw.sep_firmware_cntl_secure_boot_flow_test import (
    _SBOOT_DIS_SET,
    sep_firmware_cntl_secure_boot_flow_test,
)

_CASE = CASES["flag_cleared_signed"]


@pyuvm.test()
class sep_firmware_sboot_flag_cleared_signed_refuse_test(sep_firmware_cntl_secure_boot_flow_test):
    """PROD + enforced bit cleared on a signed manifest -> both slots refused."""

    backup_defect_marker = "RSA_PKCS1_FAIL"
    expected_error = _CASE.boot_error
    primary_expected_error = _CASE.boot_error
    extra_forbidden = (
        "RSA_VERIFY_OK",
        "MANIFEST_OK",
        _SBOOT_DIS_SET,
    )

    def mutate_slot(self, buf: bytearray, slot: str) -> None:
        before = mm.secure_boot_control(buf, slot)
        _CASE.mutate(buf, slot)
        after = mm.secure_boot_control(buf, slot)
        assert not after & mm.SECURE_BOOT_ENFORCED_BIT, (
            f"{slot} secure_boot_control is still enforced (0x{after:02x})"
        )
        assert mm.signature_type(buf, slot) != mm.SIG_TYPE_NO_SIGNATURE, (
            f"{slot} lost its signature, so there is nothing left for the verifier to refuse"
        )
        mm.verify_layout(buf, slot)
        self.logger.info(
            "CHK-MUTATION: %s secure_boot_control 0x%02x -> 0x%02x, signing fields kept, %s",
            slot,
            before,
            after,
            mm.describe(buf, slot),
        )
