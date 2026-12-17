# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An AES fault during payload decryption must halt, not refuse the slot.

``+sep_aes_hw_fault`` selects the lever, raised at INFO ``DECRYPTION_START``:

* ``reset``: ``aes_sw_rst_readback_inject_i`` makes SW_RESET_N read back with the AES still
  in reset, so ``aes_init()`` prints ``AES_RST_FAIL`` and the halt reports
  ``AES_ERR_RESET``.
* ``ctrl``: ``aes_ctrl_update_err_inject_i`` raises ALERT_RECOV_CTRL_UPDATE_ERR on the
  cipher configuration, so ``aes_cbc_decrypt()`` prints ``AES_CTRL_REJECTED`` before the key
  load and the halt reports ``AES_ERR_ALERT``.

``sep_decrypt_fault_halt_base`` describes the halt, the fuse locks and the SRAM clear that
both cases require.
"""

from __future__ import annotations

import cocotb
import pyuvm
from rom_fw.sep_decrypt_fault_halt_base import sep_decrypt_fault_halt_base

_CASES = {
    "reset": ("aes_sw_rst_readback_inject_i", "AES_ERR_RESET", "AES_RST_FAIL"),
    "ctrl": ("aes_ctrl_update_err_inject_i", "AES_ERR_ALERT", "AES_CTRL_REJECTED"),
}


@pyuvm.test()
class sep_aes_hw_fault_test(sep_decrypt_fault_halt_base):
    """AES reset or CTRL fault at the decryption stage: the ROM halts on the AES."""

    engine = "AES"

    async def run_scenario(self) -> None:
        case = cocotb.plusargs.get("sep_aes_hw_fault", "")
        assert case in _CASES, (
            f"+sep_aes_hw_fault={case!r} is not one of {tuple(_CASES)}; set it in the testlist"
        )
        self.lever, raw, self.lever_marker = _CASES[case]
        self.raw = ("aes_driver.h", raw)
        await super().run_scenario()
