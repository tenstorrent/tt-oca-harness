# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The self-check call is skipped and the token compare forced; the jump with the token faults.

The contract and the stimulus are in sep_rom_selfcheck_fault_base. With a gate withheld, the
call of rom_handoff_selfcheck becomes a nop and the caller's token compare is sent to its pass
path (a nop when the pass path is its fall-through, else a jump to its target), so the
hand-off reports, releases PMP and jumps with whatever a0 held instead of a token.

rom.adoc, Release and Jump ([S29]), item 4: "`mepc` receives `v XOR s`, where `v` is the
entry record value loaded once in item 3, and `s` is `0x8000_0000` when the token differs from
its expected value or `v` differs from the complement of the complement word, and 0 otherwise."
"A wrong token therefore places `mepc` 2 GiB away from the entry, outside the released BL1
region and the Boot ROM, the only regions executable after the release, for both the SEP SRAM
and the ICCM destination (<<tbl:pmp_regions>>); in the default `PMP_ENABLE=1` build the first
fetch takes an instruction-access fault."

The entry is the one the ROM reports after STARTING_BL1; the released region is the BL1
destination of tbl:pmp_regions (SEP SRAM or ICCM) that holds it.

Checks: CHK-SELFCHECK-SKIPPED, CHK-RELEASED-BEFORE-MRET (STARTING_BL1 with the entry and the
one PMP write after the cold rule set before the mret), CHK-JUMP-OUTSIDE-EXEC (the first
post-mret retirement is a trap at the entry XOR 0x8000_0000, which differs from the entry and
lies outside the released region and the Boot ROM), the trap contract with an
instruction-access fault (cause 1) at that address (CHK-TRAP, CHK-TRAP-HANDLER-REPORT,
CHK-TRAP-ERROR-STATUS, CHK-TRAP-FAIL-VERDICT), and CHK-NO-BL1-RETIRE (no post-mret retirement
in the released region).
"""

from __future__ import annotations

import pyuvm
from env.sep_rv32_trace_decode import CSR_PMPCFG0
from rom_fw.sep_rom_gate_ledger_base import (
    AFTER_MRET_CAP,
    CAUSE_INSN_ACCESS,
    INSN_NOP,
    PMP_CSR_LAST,
    ROM_HI,
    STATUS_PRESTART_DONE,
    STATUS_STARTING_BL1,
    force_branch,
    handoff_map,
)
from rom_fw.sep_rom_observe_base import ROM_BASE
from rom_fw.sep_rom_selfcheck_fault_base import (
    bl1_region,
    sep_rom_selfcheck_fault_base,
    status_entry,
)

# s of item 4 for every token but the expected one.
TOKEN_SKEW = 0x8000_0000


def _hex(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


@pyuvm.test()
class sep_rom_selfcheck_token_jump_test(sep_rom_selfcheck_fault_base):
    def fault_edits(self) -> dict[int, int]:
        h = handoff_map(self.img)
        edits = {h.call: INSN_NOP}
        if h.compare is not None:
            edits[h.compare] = force_branch(h.compare, h.pass_pc)
        return edits

    def grade_fault(self, obs, chk) -> None:
        body = self.img.func_pcs("rom_handoff_selfcheck")
        ran = [r for r in obs.hits if r.pc in body]
        chk.ok(
            "SELFCHECK-SKIPPED",
            not ran and not self.check_hits(obs),
            selfcheck_retired=len(ran),
            checks_run=self.check_hits(obs),
        )
        mret = obs.pre_mret[-1] if obs.pre_mret else None
        mret_t = mret.t_ps if mret is not None else None
        entry = status_entry([w for t, w in obs.status if mret_t is None or t < mret_t])
        start_t = obs.status_t(STATUS_STARTING_BL1)
        prestart = obs.status_t(STATUS_PRESTART_DONE)
        release = [
            r
            for r in obs.csr_writes(CSR_PMPCFG0, PMP_CSR_LAST)
            if prestart is not None and r.t_ps >= prestart
        ]
        chk.ok(
            "RELEASED-BEFORE-MRET",
            mret_t is not None
            and entry is not None
            and start_t is not None
            and start_t < mret_t
            and len(release) == 1
            and release[0].t_ps < mret_t,
            entry=_hex(entry),
            starting_bl1_ps=start_t if start_t is not None else -1,
            release=[f"0x{r.pc:08x}@{r.t_ps}" for r in release],
            mret_ps=mret_t if mret_t is not None else -1,
        )
        region = bl1_region(entry)
        want = entry ^ TOKEN_SKEW if entry is not None else None
        post = obs.post_mret
        chk.ok(
            "JUMP-OUTSIDE-EXEC",
            post is not None
            and region is not None
            and post.exc
            and post.pc == want
            and post.pc != entry
            and not region[0] <= post.pc < region[1]
            and not ROM_BASE <= post.pc < ROM_HI,
            post_mret_pc=_hex(post.pc if post else None),
            post_mret_trapped=bool(post and post.exc),
            entry=_hex(entry),
            want_pc=_hex(want),
            released_region=f"{_hex(region[0])}-{_hex(region[1])}" if region else "none",
        )
        self.grade_trap(obs, chk, cause=CAUSE_INSN_ACCESS, pc=want)
        in_bl1 = [
            r
            for r in obs.after_mret
            if region is not None and region[0] <= r.pc < region[1] and not r.exc
        ]
        chk.ok(
            "NO-BL1-RETIRE",
            region is not None and not in_bl1 and len(obs.after_mret) < AFTER_MRET_CAP,
            bl1_retired=[f"0x{r.pc:08x}" for r in in_bl1[:4]],
            outside_rom_after_mret=[f"0x{r.pc:08x}" for r in obs.after_mret[:4]],
        )
