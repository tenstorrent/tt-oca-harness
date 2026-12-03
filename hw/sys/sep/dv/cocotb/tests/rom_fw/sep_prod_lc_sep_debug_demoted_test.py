# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""PROD, secure boot enforced, BL1 demotion requested: sep_debug rises only at [S25].

A verified manifest may demote a PROD part to PROD_DBG_1, which sets
``feat_ctrl.sep_debug`` and bypasses the SEP inbound filter. ``rom_main.c`` applies the
demotion with the [S25] DEMOTE_1 write, after ``MANIFEST_OK`` and the fuse-secret lock,
and prints ``DEMOTE_LOCKED`` after it. So sep_debug must read 0 while the manifest is
staged and verified, and rise once, between ``MANIFEST_OK`` and ``DEMOTE_LOCKED``.

Both slots carry BL1_DEMOTION_VALID and ENABLE and are re-signed, so the boot takes the
signed RSA-3072 path with secure boot enforced by the PROD lifecycle; the existing
demotion row for these inputs (``..._auth_flag_0_prod_sel_bit_set_test``) runs with
secure boot disabled. The decision row is O2a of ``outcome_for``: DEMOTE_1 ends (1, 1).
"""

from __future__ import annotations

import pyuvm
from env import sep_manifest_mutate as mm
from rom_fw.sep_debug_watch_base import _sep_debug_watch_mixin
from rom_fw.sep_demotion_decision_base import narrow_life_cycle_states, sep_demotion_decision_base
from rom_fw.sep_demotion_prod_base import LC_RAW_PROD, LC_STATES_PROD_ONLY, _demotion_prod_mixin
from rom_fw.sep_firmware_demotion_decision_no_flag_prod_test import (
    PROD_PRELOAD,
    sep_firmware_demotion_decision_no_flag_prod_test,
)

_no_flag = sep_firmware_demotion_decision_no_flag_prod_test


@pyuvm.test()
class sep_prod_lc_sep_debug_demoted_test(
    _sep_debug_watch_mixin, _demotion_prod_mixin, sep_demotion_decision_base
):
    """PROD, signed BL1 demotion: sep_debug=0 through verify, then one rise at [S25]."""

    sep_debug_rises = True

    _SEL = 1
    _AUTH = 1
    _BL2 = 0

    efuse_preload = PROD_PRELOAD
    expected_lc_raw = LC_RAW_PROD
    expected_sboot_dis = 0

    demotion_required = ("BL1_DEMOTE=", "BL2_DEMOTE_DEC=", "DEMOTE_LOCKED")
    demotion_values = ("BL1_DEMOTE=1", "BL2_DEMOTE_DEC=0")
    expect_demote_1 = (1, 1)
    expect_demote_2 = (0, 0)

    required_markers = _no_flag.required_markers
    forbidden_markers = _no_flag.forbidden_markers + ("BL1_DEMOTE=0", "BL2_DEMOTE_DEC=1")

    def mutate_manifest(self, buf: bytearray) -> None:
        for slot in ("primary", "backup"):
            mm.set_demotion(
                buf, slot, bl1_valid=True, bl1_enable=True, bl2_valid=False, bl2_enable=False
            )
        # Re-seal both: the demotion bits are in the signed region.
        narrow_life_cycle_states(self, buf, LC_STATES_PROD_ONLY, reseal_slots=("primary", "backup"))

    def check_manifest_stimulus(self, buf: bytearray) -> None:
        dc = mm.demotion_control(buf, "primary")
        bits = {name: (dc >> mm.DEMOTION_BITS[name]) & 1 for name in mm.DEMOTION_BITS}
        assert bits["BL1_DEMOTION_VALID"] and bits["BL1_DEMOTION_ENABLE"], (
            f"primary demotion_control is 0x{dc:08x}: BL1_DEMOTION_VALID and ENABLE must "
            f"both be set for a BL1 demotion request"
        )
        assert not (bits["BL2_DEMOTION_VALID"] or bits["BL2_DEMOTION_ENABLE"]), (
            f"primary demotion_control is 0x{dc:08x}: no BL2 request belongs in this row"
        )
        assert mm.secure_boot_control(buf, "primary") & mm.SECURE_BOOT_ENFORCED_BIT, (
            "primary does not request signed secure boot, so the demotion would not be "
            "decided on the authenticated path"
        )
        assert mm.signature_type(buf, "primary") == mm.SIG_TYPE_RSA_3072, (
            "primary is not RSA-3072 signed; PROD would refuse it and boot the backup"
        )
        assert mm.lifecycle_states(buf, "primary") == LC_STATES_PROD_ONLY
        mm.verify_layout(buf, "primary")
        self.logger.info(
            "CHK-STIMULUS-DEMOTION: outcome %s -- primary demotion_control=0x%08x "
            "(BL1 valid+enable), signed RSA-3072, PROD only. Forbidden neighbouring "
            "values: %s",
            self._OUTCOME,
            dc,
            ", ".join(self._VALUE_FORBIDS),
        )
