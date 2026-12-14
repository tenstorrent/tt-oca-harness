# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Inbound decode of the M-mode / Xvisor regions and the PLIC, CLINT and BEU units.

Spec sources: memmap.adoc Address Space Organization and Memory Map, smc_base_config.rdl
REGION_SIZE (read-only, 16 MiB), doc/integrator smu-smc.adoc Address Map and Aperture,
cpu.adoc Debug (system bus access).
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_region_gated_units_decode_test_seq import (
    smc_region_gated_units_decode_test_seq,
)
from smc_base_test import smc_base_test

# AXI accesses the sequence issues: setup 7, reset DECERR 24, remap regions 40, JTAG 4,
# DECERR after the REGION_SIZE write 14, Debug Module reset release 3, past extent 48, restore 7.
STIMULUS_FLOOR = 147


@pyuvm.test()
class smc_region_gated_units_decode_test(smc_base_test):
    """Inbound DECERR above the fixed 16 MiB window; the units answer on the cluster side."""

    required_evidence = (
        "CHK-CLUSTER-UNITS-CLUSTER-SIDE",
        "CHK-CLUSTER-UNITS-DECERR-AFTER-WRITE",
        "CHK-CLUSTER-UNITS-PAST-EXTENT",
        "CHK-CLUSTER-UNITS-RESET-DECERR",
        "CHK-NONVAC",
        "CHK-REMAP-REGION-DECERR",
        "CHK-REMAP-REGION-JTAG-OBSERVE",
        "CHK-TIMEOUT-PATHS",
    )
    min_evidence = 8

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_region_gated_units_decode_test_seq("region_gated_units_decode_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        seq.assert_all_reachable(STIMULUS_FLOOR, "REGION_GATED_UNITS_DECODE")
        seq.log_timeout_paths()
        seq.nonvac_fence(STIMULUS_FLOOR)
