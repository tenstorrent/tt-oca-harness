# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""On the memory-clear build, a jump to the ICCM base traps on the fetch.

rom.adoc, Fence Policy (Normative):

    [SEP-ROM-PMP-010] From PMP programming (before the first C instruction) until the hand-off
    release (<<sec:handoff>>), instruction fetch shall be possible only from the Boot ROM region
    (`0x1004_0000`, 64 KiB). A fetch from any other region shall trap (fatal, per
    SEP-ROM-CPU-070).

tbl:pmp_regions grants ICCM (`0xC000_0000`, 256 KiB) `RW-` until the hand-off. The leaf runs
the memory-clear build (build_clear/, `ROM_ICCM_CLEAR_FULL=1`), whose [S16] zeroes all of ICCM,
so the fetched word carries valid ECC and an ECC error cannot stand in for the PMP refusal,
which gives the same cause. The two instructions at the entry of rom_manifest_boot become
`lui t0, 0xC0000` and `jalr x0, 0(t0)`, a jump to `0xC000_0000`. Expected: an instruction access
fault (cause 1) at `0xC000_0000` with no retirement there, and the trap contract of
sep_rom_trap_fatal_base, which names the DV shortcut and the checks.

* CHK-MEM-CLEAR-BUILD: the loaded image is the build_clear/ image, and an ICCM_CLEAR_DONE status
  word (tbl:stage_trace [C9a/b]) precedes the first edited instruction.

Not graded: fetches from the rest of ICCM and from other regions, the ICCM clear itself, the
window from PMP programming to [S17], the hand-off release, and SEP-ROM-PMP-030, which the
fetch also exercises.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
import pyuvm
from env import sep_rv32_asm as asm
from rom_fw.sep_rom_gate_ledger_base import CAUSE_INSN_ACCESS
from rom_fw.sep_rom_trap_fatal_base import lui_offset, sep_rom_trap_fatal_base

# The ICCM base (tbl:pmp_regions).
TARGET = 0xC000_0000
# BL0 (1) SEP_MSG_ICCM_CLEAR_DONE (0x0094, hw/sys/sep/doc/gen/status_values.adoc), any type.
ICCM_CLEAR_DONE_ID = (1 << 16) | 0x0094
CLEAR_BUILD_DIR = "build_clear"


@pyuvm.test()
class sep_rom_pmp_fetch_iccm_test(sep_rom_trap_fatal_base):
    cause = CAUSE_INSN_ACCESS
    max_run_cycles = 6_000_000

    def edits(self) -> dict[int, int]:
        hi, lo = lui_offset(TARGET)
        return {self.site(): asm.lui(asm.T0, hi), self.site() + 4: asm.jalr(asm.ZERO, asm.T0, lo)}

    def trap_pc(self) -> int:
        return TARGET

    def fault_addr(self) -> int:
        return TARGET

    def grade(self, obs, chk) -> None:
        super().grade(obs, chk)
        t_stim = min((t for t in self.edit_times(obs).values() if t is not None), default=None)
        t_done = next((t for t, w in obs.status if w & 0x00FF_FFFF == ICCM_CLEAR_DONE_ID), None)
        image_dir = Path(cocotb.plusargs.get("sep_boot_rom_image", "")).parent.name
        chk.ok(
            "MEM-CLEAR-BUILD",
            image_dir == CLEAR_BUILD_DIR
            and t_done is not None
            and t_stim is not None
            and t_done < t_stim,
            image_dir=image_dir,
            iccm_clear_done_ps=t_done if t_done is not None else -1,
            stimulus_ps=t_stim if t_stim is not None else -1,
        )
