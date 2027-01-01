# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""DAT and DCT accesses on every I3C instance through its CSR window.

On each of the six I3C instances, DAT entry 0 is written with a pattern of its
own over the fields `DAT_structure.rdl` declares, and all six are read back
after all six are written. Each entry is then cleared and read back 0, then takes every
declared field at 1 together and reads it back, and is cleared again. DCT
entry 0, which only dynamic address assignment writes, is read twice on every
instance. Every read must complete OKAY, and the two reads must agree on every
bit known in both; unwritten RAM reads X under a four-state simulator. DAT
slot 16 must alias entry 0 both ways, and a write to DCT entry 0 or slot 16
must be dropped, as `memmap.adoc` and `oca_i3c_wrap.rdl` state.

Then fourteen pin-level targets on the bus of each instance are assigned addresses
with one ENTDAA per instance, the last queued before the first ends. The target of
each round must be given the address of its own DAT entry, and DCT entries 0 to 13 of
every instance must hold what the target that won that round sent and accepted,
read at their own slots and again through slots 16 to 29 after a write to
entry 0.
"""

from __future__ import annotations

import pyuvm
from seq_lib.smc_i3c_dct_fill_seq import NUM_I3C, TARGETS_PER_INSTANCE, smc_i3c_dct_fill_seq
from seq_lib.smc_i3c_dxt_table_test_seq import smc_i3c_dxt_table_test_seq
from smc_base_test import smc_base_test


@pyuvm.test()
class smc_i3c_dxt_table_test(smc_base_test):
    """Write/read the DAT, and read the DCT before and after it is filled, on all six."""

    required_evidence = (
        "CHK-I3C-DAT-ALIAS-16",
        "CHK-I3C-DAT-ALL-ONES",
        "CHK-I3C-DAT-TABLE-RW",
        "CHK-I3C-DCT-ALIAS-CONTENT",
        "CHK-I3C-DCT-CONTENT",
        "CHK-I3C-DCT-TABLE-READ",
        "CHK-I3C-DCT-WRITE-DROPPED",
    )
    min_evidence = 7

    auto_protocol_vip = False

    async def run_scenario(self) -> None:
        seq = smc_i3c_dxt_table_test_seq("smc_i3c_dxt_table_test_seq")
        await self.start_seq(seq, self.env.sys_axi_agent.sequencer)
        assert seq.dat_checked == 6, f"{seq.dat_checked} DAT entries checked, expected 6"
        assert seq.dct_checked == 6, f"{seq.dct_checked} DCT entries checked, expected 6"
        assert seq.dat_saturated == 6, f"{seq.dat_saturated} DAT entries saturated, expected 6"
        assert seq.dat_aliased == 6, f"{seq.dat_aliased} DAT aliases checked, expected 6"
        assert seq.dct_dropped == 6, f"{seq.dct_dropped} DCT writes checked, expected 6"
        fill = smc_i3c_dct_fill_seq("smc_i3c_dct_fill_seq")
        await self.start_seq(fill, self.env.sys_axi_agent.sequencer)
        entries = NUM_I3C * TARGETS_PER_INSTANCE
        assert entries == 84, f"the plan has {entries} targets, expected 14 on each of 6 instances"
        assert fill.assigned == entries, f"{fill.assigned} targets assigned, expected {entries}"
        assert fill.entries_checked == entries, (
            f"{fill.entries_checked} DCT entries compared, expected {entries}"
        )
        assert fill.alias_entries_checked == entries, (
            f"{fill.alias_entries_checked} aliased DCT entries compared, expected {entries}"
        )
