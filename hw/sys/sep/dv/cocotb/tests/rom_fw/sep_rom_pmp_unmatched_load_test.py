# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A load from the SEP SRAM alias window, which no PMP rule covers, traps precisely.

rom.adoc, Fence Policy (Normative):

    [SEP-ROM-PMP-070] After the locked rule set is programmed, the ROM shall set
    `mseccfg.MMWP=1`, establishing machine-mode default-deny: any access matching no rule
    faults. No catch-all entry is used; a window the rule set fails to grant shall manifest as a
    precise trap (fatal per SEP-ROM-CPU-070), never as silent access.

At reset the local alias window starts at `0xD000_0000` and aliases SEP SRAM
(hw/sys/sep/doc/memory_map.adoc); no tbl:pmp_regions rule covers it. The two instructions at
the entry of rom_manifest_boot become `lui t0, 0xD0000` and `lw t0, 0(t0)`. Expected: a load
access fault (cause 5) at the load's own PC, and the trap contract of sep_rom_trap_fatal_base,
which names the DV shortcut and the checks.

Not graded: PMP-070 for stores and fetches, the rest of the alias window, and every behaviour
after the hand-off release.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_trap_fatal_base import CAUSE_LOAD_ACCESS, lui_offset, sep_rom_trap_fatal_base

# The first word of the SEP SRAM alias window, [0xD000_0000, 0xD004_0000).
TARGET = 0xD000_0000


@pyuvm.test()
class sep_rom_pmp_unmatched_load_test(sep_rom_trap_fatal_base):
    cause = CAUSE_LOAD_ACCESS

    def edits(self) -> dict[int, int]:
        hi, lo = lui_offset(TARGET)
        return {self.site(): asm.lui(asm.T0, hi), self.trap_pc(): asm.lw(asm.T0, asm.T0, lo)}

    def trap_pc(self) -> int:
        return self.site() + 4

    def fault_addr(self) -> int:
        return TARGET
