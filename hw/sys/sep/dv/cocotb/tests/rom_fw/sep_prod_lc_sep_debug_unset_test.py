# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""PROD, secure boot enforced, no demotion requested: sep_debug stays 0 for the whole boot.

``feat_ctrl.sep_debug`` bypasses the SEP inbound filter, so on a PROD part it must not
rise while the ROM stages and verifies the manifest. This runs the boot of
``sep_firmware_demotion_decision_no_flag_prod_test`` (signed RSA-3072 primary, PROD only,
no demotion input; DEMOTE_1 ends locked, not demoted) and adds the per-cycle watch in
``sep_debug_watch_base.py``: sep_debug reads 0 from its first known sample to the end of
the run. ``sep_prod_lc_sep_debug_demoted_test`` covers a manifest that asks for a BL1
demotion.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_debug_watch_base import _sep_debug_watch_mixin
from rom_fw.sep_firmware_demotion_decision_no_flag_prod_test import (
    sep_firmware_demotion_decision_no_flag_prod_test,
)


@pyuvm.test()
class sep_prod_lc_sep_debug_unset_test(
    _sep_debug_watch_mixin, sep_firmware_demotion_decision_no_flag_prod_test
):
    """PROD, no demotion: sep_debug=0 from reset to the end of the boot."""

    sep_debug_rises = False
