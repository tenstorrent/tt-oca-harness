# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A jump to the last SEP SRAM word below the Boot ROM base traps on the fetch.

rom.adoc, Fence Policy (Normative):

    [SEP-ROM-PMP-010] From PMP programming (before the first C instruction) until the hand-off
    release (<<sec:handoff>>), instruction fetch shall be possible only from the Boot ROM region
    (`0x1004_0000`, 64 KiB). A fetch from any other region shall trap (fatal, per
    SEP-ROM-CPU-070).

tbl:pmp_regions grants SEP SRAM (`0x1000_0000`, 256 KiB, ending at the Boot ROM base) `RW-`
until the hand-off. The two instructions at the entry of rom_manifest_boot become
`lui t0, 0x10040` and `jalr x0, -4(t0)`, a jump to `0x1003_FFFC`. Expected: an instruction
access fault (cause 1) at `0x1003_FFFC` with no retirement there, and the trap contract of
sep_rom_trap_fatal_base, which names the DV shortcut and the checks.

Not graded: fetches from the rest of SEP SRAM and from other regions, the upper edge of the
Boot ROM range, the window from PMP programming to [S17], the hand-off release, and SEP-ROM-PMP-030,
which the fetch also exercises.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_gate_ledger_base import CAUSE_INSN_ACCESS
from rom_fw.sep_rom_trap_fatal_base import lui_offset, sep_rom_trap_fatal_base

# The last SEP SRAM word below the Boot ROM base (tbl:pmp_regions).
TARGET = 0x1003_FFFC


@pyuvm.test()
class sep_rom_pmp_fetch_sram_edge_test(sep_rom_trap_fatal_base):
    cause = CAUSE_INSN_ACCESS

    def edits(self) -> dict[int, int]:
        hi, lo = lui_offset(TARGET)
        return {self.site(): asm.lui(asm.T0, hi), self.site() + 4: asm.jalr(asm.ZERO, asm.T0, lo)}

    def trap_pc(self) -> int:
        return TARGET

    def fault_addr(self) -> int:
        return TARGET
