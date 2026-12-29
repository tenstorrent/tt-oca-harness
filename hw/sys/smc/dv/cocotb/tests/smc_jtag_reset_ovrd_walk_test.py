# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Fuse, cold, cool, warm and every subsystem cold/warm jtag_reset_ctrl_i override."""

from __future__ import annotations

import pyuvm
from seq_lib.smc_jtag_reset_ovrd_walk_test_seq import smc_jtag_reset_ovrd_walk_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_jtag_reset_ovrd_walk_test(smc_base_test):
    """The override muxes smc_jtag_reset_ctrl_test leaves idle, and the cool mux over its source."""

    required_evidence = (
        "CHK-JTAG-OVRD-WALK-BASIC",
        "CHK-JTAG-OVRD-WALK-COLD",
        "CHK-JTAG-OVRD-WALK-COOL",
        "CHK-JTAG-OVRD-WALK-FUSE",
        "CHK-JTAG-OVRD-WALK-IDLE",
        "CHK-JTAG-OVRD-WALK-SS-COLD",
        "CHK-JTAG-OVRD-WALK-SS-WARM",
        "CHK-JTAG-OVRD-WALK-WARM",
    )
    min_evidence = 8

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_jtag_reset_ovrd_walk_test_seq("jtag_reset_ovrd_walk_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        legs = {
            name: getattr(seq, f"{name}_ok")
            for name in ("ss_warm", "ss_cold", "warm", "fuse", "cool", "cold")
        }
        assert all(legs.values()), f"jtag_reset_ovrd_walk incomplete {legs}"
