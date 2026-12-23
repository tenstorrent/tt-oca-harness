# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A read-lock bit the [S25] lock write leaves clear halts the ROM with 0xF003.

rom.adoc SEP-ROM-HOFF-030: "Before hand-off the ROM shall set the SET-only read-locks in
`SEP_EFUSE_MAP_LOCKS` for all six protected fuse fields — `CLASS_KEY`, `RMA_SIP_TOKEN_DIGEST`,
`RMA_CHIPLET_TOKEN_DIGEST`, `CHIPLET_UID`, `SIP_UID` and `SYS_UID` — so no post-ROM software can
read them, and shall then *independently re-read* the LOCKS register and confirm every lock bit
is set ([S26]). Failure to confirm is fatal (`ROM_ERR_FUSE_SECRETS_NOT_LOCKED`, `0xF003`)."
tbl:stage_trace, [S25]: "`FUSE_SECRETS_NOT_LOCKED` (ERROR) + `ROM_ERR_FUSE_SECRETS_NOT_LOCKED`".

The boot takes the SMC-SRAM manifest path. At the DMA_INIT_CHECK word of [S20], after the
[S17] self-hash, a parity-valid ROM flip rewrites the constant that lock_fuse_secrets stores to
LOCKS so that it holds the six read-lock bits of the SystemRDL minus one, chosen from the
leaf's seed. The [S26] confirmation and its mask are untouched.

* CHK-LOCK-STORE-TOOK-EFFECT: the flipped words read back, and the lock store retires after
  the flip and stores the six bits minus the chosen one.
* CHK-LOCKS-FIVE-OF-SIX: LOCKS, read from the eFuse shadow after the halt, has the five other
  read-lock bits set and the chosen one clear at the SystemRDL bit positions. The bits are
  SET-only, so the [S26] confirmation saw no more of them.
* CTRL-MANIFEST-VALIDATED: a MANIFEST_VALIDATED word of [S23] precedes the lock store, so the
  boot reached [S25] through a validated manifest.
* CHK-NOT-LOCKED-FIRST: a FUSE_SECRETS_NOT_LOCKED word of type ERROR follows the lock store and
  precedes the 0xF003 word, which the fatal outcome lists as an allowed ERROR word.
* OBS-SLOT1-ORDER: the slot-1 enrollment's INFO_EXT slot-1 word and the lock store, since the
  order of ATT-030 against the fuse-secret locks is disputed.
* OBS-DEMOTE: every change of the DEMOTE probes, since a DEMOTE_1 write before the [S26]
  confirmation is disputed.
* The fatal outcome of sep_rom_fatal_code_base with code 0xF003, measured from the lock store,
  bl0_state.error_code included.

Not graded: the order of the slot-1 enrollment against the locks; a DEMOTE_1 write before
[S26]; and whether the [S26] confirmation re-reads LOCKS or checks the value the ROM wrote,
since the flip removes the chosen bit from that value and both refuse alike. Not graded per
run: the [S26] refusal for the five read-lock bits the seed does not choose.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from env import sep_rv32_asm as asm
from env.sep_rv32_trace_decode import OP_LUI, OP_OP_IMM, OP_STORE, funct3, opcode, rd_of, rs1_of
from rom_fw.sep_rom_fatal_code_base import (
    ERROR,
    ITEM5_ALWAYS,
    SRI,
    DemoteMonitor,
    first_msg_t,
    hx,
    ps,
    rom_read32,
    sep_rom_fatal_code_base,
    slot1_enrolled_t,
    status_word,
)
from sep_reg_meta import RegBlock, sym

LOCK_FN = "lock_fuse_secrets"
_EFUSE = RegBlock("SEP_EFUSE_WRAP_SEP_EFUSE_MAP")
LOCKS = _EFUSE.addr("LOCKS")
LOCK_BITS = {
    name: _EFUSE.field_lsb("LOCKS", f"{name.lower()}_read_lock")
    for name in (
        "CLASS_KEY",
        "RMA_SIP_TOKEN_DIGEST",
        "RMA_CHIPLET_TOKEN_DIGEST",
        "CHIPLET_UID",
        "SIP_UID",
        "SYS_UID",
    )
}
LOCK_MASK = sum(1 << b for b in LOCK_BITS.values())
# efuse_shadow_probe_o puts OTP word i at bits 32*i.
_LOCKS_WORD = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_LOCKS_REG_OFFSET") // 4
NOT_LOCKED = status_word(ERROR, "FUSE_SECRETS_NOT_LOCKED")


class LockStore:
    def __init__(self, img) -> None:
        body = img.scan(LOCK_FN)
        stores = [i for i in body if opcode(i.word) == OP_STORE and i.mem == LOCKS]
        assert len(stores) == 1, f"{LOCK_FN} stores to LOCKS at {[hex(i.pc) for i in stores]}"
        self.pc = stores[0].pc
        reg = (stores[0].word >> 20) & 0x1F
        head = [i for i in body if i.pc < self.pc and rd_of(i.word) == reg]
        lui = [i.pc for i in head if opcode(i.word) == OP_LUI]
        addi = [
            i.pc
            for i in head
            if opcode(i.word) == OP_OP_IMM and funct3(i.word) == 0 and rs1_of(i.word) == reg
        ]
        assert lui and addi, f"{LOCK_FN}: no lui/addi pair loads the LOCKS value"
        self.reg, self.lui, self.addi = reg, lui[-1], addi[-1]

    def edits(self, value: int) -> dict[int, int]:
        hi, lo = asm._hi_lo(value)
        return {self.lui: asm.lui(self.reg, hi), self.addi: asm.addi(self.reg, self.reg, lo)}


def locks_now() -> int:
    probe = int(cocotb.top.efuse_shadow_probe_o.value)
    return (probe >> (32 * _LOCKS_WORD)) & 0xFFFF_FFFF


@pyuvm.test()
class sep_rom_fuse_lock_confirm_fail_test(sep_rom_fatal_code_base):
    code = 0xF003
    item5 = ITEM5_ALWAYS

    def allowed_error_words(self) -> tuple[str, ...]:
        return (SRI, "FUSE_SECRETS_NOT_LOCKED")

    @property
    def lock(self) -> LockStore:
        if not hasattr(self, "_lock"):
            self._lock = LockStore(self.img)
        return self._lock

    def extra_watch(self) -> set[int]:
        return {self.lock.pc}

    async def inject(self, obs) -> None:
        while not obs.retired:
            await RisingEdge(cocotb.top.clk_i)
        self.demote = DemoteMonitor(self).start()
        name = self.rng.choice(sorted(LOCK_BITS))
        self.value = LOCK_MASK & ~(1 << LOCK_BITS[name])
        self.chosen = name
        self.chk.info("LOCK-BIT-CHOSEN", field=name, bit=LOCK_BITS[name], value=hx(self.value))
        await self.wait_status(obs, "DMA_INIT_CHECK")
        edits = self.lock.edits(self.value)
        await self.patch(edits)
        self.patched = (
            all(rom_read32(pc) == word for pc, word in edits.items()),
            int(get_sim_time("ps")),
        )

    async def before_grade(self, obs) -> None:
        self.locks = locks_now()

    def grade(self, obs, chk) -> None:
        stores = obs.at(self.lock.pc)
        store = stores[0] if stores else None
        value = getattr(self, "value", None)
        landed, patch_t = getattr(self, "patched", (False, None))
        chk.ok(
            "LOCK-STORE-TOOK-EFFECT",
            store is not None
            and landed
            and patch_t is not None
            and store.t_ps > patch_t
            and value is not None
            and store.mem_data == value,
            patch_read_back=landed,
            patch_ps=ps(patch_t),
            lock_store_pc=hx(self.lock.pc),
            lock_store_ps=ps(store.t_ps if store else None),
            stored=hx(store.mem_data if store else None),
            expect=hx(value),
        )
        locks = getattr(self, "locks", None)
        name = getattr(self, "chosen", None)
        clear = sorted(n for n, b in LOCK_BITS.items() if locks is None or not locks >> b & 1)
        chk.ok(
            "LOCKS-FIVE-OF-SIX",
            name is not None and clear == [name],
            locks=hx(locks),
            chosen=name,
            clear=clear,
            rdl_bits={n: b for n, b in sorted(LOCK_BITS.items())},
        )
        store_t = store.t_ps if store else None
        validated = first_msg_t(obs.status, "MANIFEST_VALIDATED")
        chk.ctrl(
            "MANIFEST-VALIDATED",
            validated is not None and store_t is not None and validated < store_t,
            manifest_validated_ps=ps(validated),
            lock_store_ps=ps(store_t),
        )
        chk.obs(
            "SLOT1-ORDER",
            slot1_ps=ps(slot1_enrolled_t(obs.status)),
            lock_store_ps=ps(store_t),
        )
        fatal_t = self.fatal_t(obs)
        first = next(
            (t for t, w in obs.status if w == NOT_LOCKED and store_t is not None and t > store_t),
            None,
        )
        chk.ok(
            "NOT-LOCKED-FIRST",
            first is not None and fatal_t is not None and first < fatal_t,
            word=hx(NOT_LOCKED),
            not_locked_ps=ps(first),
            fatal_ps=ps(fatal_t),
        )
        changes = self.demote.changes if hasattr(self, "demote") else []
        chk.obs(
            "DEMOTE",
            changes=[f"{t}:0b{s1:02b}/{l1}/0b{s2:02b}/{l2}" for t, s1, l1, s2, l2 in changes[:8]],
        )
        self.grade_fatal(obs, chk, store_t)
