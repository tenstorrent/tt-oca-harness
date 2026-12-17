# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A store fault in C code is fatal, and its ERROR status reaches a valid status ring.

The requirement and the trap contract are in sep_rom_trap_fatal_base. rom.adoc, Status output
channels:

    |Status ring |SMC SRAM (offset from scratch[11]) |Every non-`DEBUG` status, consumed by the
    SMC and forwarded to the platform (OCCP).

status-errors.adoc: "Other types are also offered to the SMC-SRAM ring when ring reporting is
enabled and valid."

The two instructions at the entry of rom_manifest_boot, a C function, become `lui t0, 0x10040`
and `sw zero, 0(t0)`, a store to the Boot ROM base, which tbl:pmp_regions grants `R-X`.
Expected: a store access fault (cause 7) at the store's own PC, and the trap contract.

Before the boot the leaf publishes a valid status ring: `head` at offset 0, `tail` at 4,
`num_entries` at 8 and the entries from 12, the layout the plan's status-ring leaves take from
the SMC ROM documents, since the SEP ROM documents name the fields without one. The ring has 256
entries at SMC SRAM offset `0x000F0000`, outside the packed SMC image, `head` = `tail` = 0, each
entry a distinct fill word, and nothing drains it.

* CTRL-RING-VALID: at the end the ring still has 256 entries and `tail` 0, `head` is past the
  statuses before the trap with more than the three INFO reserve slots left, and no entry
  before `head` is an overflow marker, so no status before the trap was dropped or replaced.
* CHK-TRAP-RING: the entry just below the final `head` is the ERROR status
  SEP_MSG_GENERAL_EXCEPTION, that slot still held its fill word when the trap retired, and every
  slot from `head` on holds its fill word, so it is the last entry the SEP wrote, after the trap.

DV shortcut: the ring is written into the SMC SRAM model before reset release.

Not graded: a ring that wraps or that a consumer drains, and the guard of the handler's ring
offer.
"""

from __future__ import annotations

import pyuvm
from env import sep_rv32_asm as asm
from env.sep_smc_mem import SMC_SCRATCH11_ADDR, SMC_SRAM_BASE
from rom_fw.sep_rom_gate_ledger_base import STATUS_TRAP_ERROR
from rom_fw.sep_rom_status_ring_model import INFO_OVERFLOW, WARNING_OVERFLOW
from rom_fw.sep_rom_trap_fatal_base import CAUSE_STORE_ACCESS, sep_rom_trap_fatal_base, split

# The Boot ROM base (tbl:pmp_regions).
TARGET = 0x1004_0000
RING_OFFSET = 0x000F_0000
RING = SMC_SRAM_BASE + RING_OFFSET
RING_ENTRIES = 256
HEADER_WORDS = 3
FILL = 0x5E5E_0000
# Free slots an INFO insert keeps for a warning and an error (SEP-ROM-STAT-020).
INFO_RESERVE = 3


def _hex(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


@pyuvm.test()
class sep_rom_trap_c_fatal_test(sep_rom_trap_fatal_base):
    cause = CAUSE_STORE_ACCESS

    def edits(self) -> dict[int, int]:
        hi, lo = split(TARGET)
        return {self.site(): asm.lui(asm.T0, hi), self.trap_pc(): asm.sw(asm.ZERO, asm.T0, lo)}

    def trap_pc(self) -> int:
        return self.site() + 4

    def fault_addr(self) -> int:
        return TARGET

    def read_ring(self) -> list[int]:
        mem = self.cfg.smc_mem
        return [mem.read32(RING + 4 * i) for i in range(HEADER_WORDS + RING_ENTRIES)]

    def prepare(self) -> None:
        mem = self.cfg.smc_mem
        assert mem is not None, (
            "the rom_boot target did not bind its SMC responder; run this leaf on the rom_boot "
            "target, which sets cfg.smc_mem"
        )
        self.ring_at_trap: list[int] | None = None
        mem.write32(SMC_SCRATCH11_ADDR, RING_OFFSET)
        for i, word in enumerate((0, 0, RING_ENTRIES)):
            mem.write32(RING + 4 * i, word)
        for i in range(RING_ENTRIES):
            mem.write32(RING + 4 * (HEADER_WORDS + i), FILL | i)

    def on_trap(self, obs) -> None:
        self.ring_at_trap = self.read_ring()

    def grade(self, obs, chk) -> None:
        super().grade(obs, chk)
        end = self.read_ring()
        head, tail, num = end[:HEADER_WORDS]
        entries = end[HEADER_WORDS:]
        at_trap = self.ring_at_trap[HEADER_WORDS:] if self.ring_at_trap else None
        markers = [
            i
            for i, w in enumerate(entries[:head])
            if w & 0xFFFF in (INFO_OVERFLOW, WARNING_OVERFLOW)
        ]
        chk.ctrl(
            "RING-VALID",
            num == RING_ENTRIES
            and tail == 0
            and 1 < head < RING_ENTRIES - INFO_RESERVE
            and not markers,
            head=head,
            tail=tail,
            num_entries=num,
            overflow_marker_slots=markers[:4],
        )
        slot = head - 1
        fresh = 0 <= slot < RING_ENTRIES and at_trap is not None and at_trap[slot] == FILL | slot
        untouched = all(entries[i] == FILL | i for i in range(max(head, 0), RING_ENTRIES))
        chk.ok(
            "TRAP-RING",
            0 <= slot < RING_ENTRIES and entries[slot] == STATUS_TRAP_ERROR and fresh and untouched,
            want=_hex(STATUS_TRAP_ERROR),
            head=head,
            last_entry=_hex(entries[slot]) if 0 <= slot < RING_ENTRIES else "none",
            slot_at_trap=_hex(at_trap[slot]) if at_trap and 0 <= slot < RING_ENTRIES else "none",
            head_at_trap=self.ring_at_trap[0] if self.ring_at_trap else -1,
            slots_past_head_untouched=untouched,
        )
        chk.obs(
            "RING-BEFORE-TRAP",
            last=_hex(entries[slot - 1]) if 1 <= slot < RING_ENTRIES else "none",
        )
