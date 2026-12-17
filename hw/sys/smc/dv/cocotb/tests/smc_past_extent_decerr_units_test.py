# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Past-extent and last-aperture-word response of the DECERR write units.

Spec sources: smc.rdl ocah_past_extent_resp placements, memmap.adoc Address Space Organization,
wdt.rdl (KEY unlock: the watchdog is unlocked while its CMP is compared across the writes).
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_past_extent_decerr_units_test_seq import (
    ACCESSES_PER_UNIT,
    WDT_UNITS,
    smc_past_extent_decerr_units_test_seq,
)
from smc_base_test import smc_base_test

# Accesses the sequence issues: 4 watchdog units x 14.
STIMULUS_FLOOR = 56
assert STIMULUS_FLOOR == len(WDT_UNITS) * ACCESSES_PER_UNIT


@pyuvm.test()
class smc_past_extent_decerr_units_test(smc_base_test):
    """Exact DECERR and 0xBADCAB1E past the extent of the four DECERR write units."""

    required_evidence = (
        "CHK-NONVAC",
        "CHK-PAST-EXTENT-WDT",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 3

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_past_extent_decerr_units_test_seq("past_extent_decerr_units_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        seq.assert_all_reachable(STIMULUS_FLOOR, "PAST_EXTENT_DECERR_UNITS")
        seq.log_timeout_paths()
        seq.nonvac_fence(STIMULUS_FLOOR)
