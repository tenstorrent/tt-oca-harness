# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG boot-stall override of GPIO pad57 sticky."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_jtag_boot_stall_sanity_test_seq import (
    smc_jtag_boot_stall_sanity_test_seq,
)
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_jtag_boot_stall_sanity_test(smc_base_test):
    """JTAG boot-stall override clears sticky while pad 57 is held."""

    required_evidence = (
        "CHK-JTAG-BOOT-STALL-BASIC",
        "CHK-JTAG-BOOT-STALL-HOLD",
        "CHK-JTAG-BOOT-STALL-LOCK",
        "CHK-JTAG-BOOT-STALL-OVRD",
        "CHK-JTAG-BOOT-STALL-TAKEOVER",
        "CHK-JTAG-BOOT-STALL-TAKEOVER-OVRD-FIRST",
        "CHK-JTAG-BOOT-STALL-TAP-RESET",
        "CHK-JTAG-BOOT-STALL-WARM",
    )
    min_evidence = 8

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_jtag_boot_stall_sanity_test_seq("jtag_boot_stall_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert (
            seq.held_ok
            and seq.takeover_ovrd_first_ok
            and seq.tap_reset_ok
            and seq.takeover_ok
            and seq.override_ok
            and seq.lockout_ok
        ), (
            f"jtag boot stall incomplete hold={seq.held_ok} "
            f"takeover_ovrd_first={seq.takeover_ovrd_first_ok} tap_reset={seq.tap_reset_ok} "
            f"takeover={seq.takeover_ok} ovrd={seq.override_ok} lock={seq.lockout_ok}"
        )
