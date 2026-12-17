# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A slot-1 boot-state enrollment whose hash never completes halts the ROM with 0xF006.

rom.adoc SEP-ROM-ATT-030: "After the manifest has fully validated and the demotion decision has
been applied — and before the fuse-secret locks and hand-off — the ROM shall compose the
boot-state record below, enroll it into slot 1, and store the raw record in
`bl0_state.meas_boot_record` for BL1. An enrollment failure is fatal
(`ROM_ERR_MEASUREMENT_FAILED`, `0xF006`)."
rom.adoc, bounded waits: "The remaining waits are bounded too and fail through their callers'
error paths: [...] the HMAC completion wait".

The boot takes the SMC-SRAM manifest path. When the slot-1 enrollment function is entered,
after every earlier hash of the boot, the leaf raises `hmac_fifo_drain_stall_i`, so the engine
takes no message word, and through the ROM bit-flip hook sets the poll bound that the HMAC
completion wait loads to STALL_BOUND (DV shortcut, see the Known Limitations of
SEP_ROM_VPLAN.adoc). Only the stalled wait runs under that bound. The stall is held to the end
of the run.

The completion wait ends on a read of INTR_STATE.hmac_done or STATUS.hmac_idle set.

* CTRL-EARLIER-HASHES-COMPLETED: every completion wait entered before the enrollment ends on
  such a read before the next wait or the enrollment starts.
* CHK-STALL-HELD: the stall rises at the enrollment's entry, before its first write to the
  message FIFO, and never drops.
* CHK-NO-COMPLETION: the completion wait reads INTR_STATE and STATUS after the entry and never
  reads hmac_done or hmac_idle set.
* OBS-WAIT-BOUND: the bound the loaded image and the hook leave in effect.
* OBS-HMAC-FIFO-TIMEOUT: the HMAC_FIFO_TIMEOUT words after the entry. tbl:stage_trace lists the
  word for any stalled hash, while the bounded-wait table gives it for the message-FIFO room
  wait only.
* OBS-ATT-030-ORDER: the enrollment's entry and any FUSE_SECRETS_LOCK word, since the order of
  ATT-030 against the fuse-secret locks is disputed.
* The fatal outcome of sep_rom_fatal_code_base with code 0xF006, measured from the entry,
  bl0_state.error_code included.

Not graded: the boot-state record, `bl0_state.meas_boot_record`, the ordering clauses, whether
the stall reports HMAC_FIFO_TIMEOUT, and the value of the HMAC completion bound, which no ROM
document gives.
"""

from __future__ import annotations

import pyuvm
from rom_fw.sep_rom_fatal_code_base import (
    ITEM5_ALWAYS,
    first_msg_t,
    hx,
    log_fifo_timeout,
    ps,
    rom_read32,
    sep_rom_fatal_code_base,
    wait_bound,
)

ENROLL_FN = "measurement_enroll_boot_state"
STALL_BOUND = 0x400


@pyuvm.test()
class sep_rom_boot_state_enroll_fail_test(sep_rom_fatal_code_base):
    code = 0xF006
    item5 = ITEM5_ALWAYS

    def extra_watch(self) -> set[int]:
        return {self.img.syms[ENROLL_FN]}

    async def inject(self, obs) -> None:
        await self.wait_hit(obs, self.img.syms[ENROLL_FN])
        await self.set_stall(1)
        await self.patch(self.bound_edits(STALL_BOUND))
        w = self.wait
        self.bound = wait_bound(rom_read32(w.bound_lui), rom_read32(w.bound_addi))

    def grade(self, obs, chk) -> None:
        enter = obs.at(self.img.syms[ENROLL_FN])
        entry_t = enter[0].t_ps if enter else None
        waits = [r.t_ps for r in obs.at(self.wait.entry)]
        earlier = [t for t in waits if entry_t is not None and t < entry_t]
        bounds = earlier[1:] + [entry_t]
        missing = [t for t, hi in zip(earlier, bounds) if not self.completions(obs, t, hi)]
        chk.ctrl(
            "EARLIER-HASHES-COMPLETED",
            bool(earlier) and not missing,
            enroll_entry_ps=ps(entry_t),
            waits_before=len(earlier),
            waits_without_end=[ps(t) for t in missing],
        )

        rises = [t for t, v in self.stall_log if v == 1]
        writes = self.fifo_writes(obs, entry_t) if entry_t is not None else []
        first = writes[0].t_ps if writes else None
        drops = self.stall_drops(rises[0]) if rises else []
        chk.ok(
            "STALL-HELD",
            bool(rises)
            and entry_t is not None
            and rises[0] > entry_t
            and first is not None
            and rises[0] < first
            and not drops,
            enroll_entry_ps=ps(entry_t),
            raised_ps=ps(rises[0] if rises else None),
            first_fifo_write_ps=ps(first),
            drops=[ps(t) for t in drops],
        )
        reads = self.wait_reads(obs, entry_t) if entry_t is not None else []
        chk.ok(
            "NO-COMPLETION",
            bool(reads) and all(v is not None and not v & bit for _, v, bit in reads),
            wait_reads=len(reads),
            ending_reads=sum(1 for _, v, bit in reads if v is None or v & bit),
        )
        chk.obs(
            "WAIT-BOUND",
            image=hx(self.wait.bound),
            in_effect=hx(getattr(self, "bound", None)),
        )
        log_fifo_timeout(chk, obs.status, entry_t)
        chk.obs(
            "ATT-030-ORDER",
            enroll_entry_ps=ps(entry_t),
            fuse_secrets_lock_ps=ps(first_msg_t(obs.status, "FUSE_SECRETS_LOCK")),
        )
        self.grade_fatal(obs, chk, entry_t)
