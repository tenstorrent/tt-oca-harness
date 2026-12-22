# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A wrong SHA-256 known-answer reference halts the ROM with 0xF002.

rom.adoc SEP-ROM-CPU-090: "The ROM shall self-test the SHA-256 engine against a known-answer
vector (FIPS 180-4 `"abc"` digest) before any security decision consumes a hash result. A
mismatch or engine timeout is fatal (`ROM_ERR_CRYPTO_SELFTEST_FAILED`, `0xF002`)."

The boot takes the SMC-SRAM manifest path. The leaf finds the reference as the one copy in the
loaded image of the digest of "abc" that Python `hashlib` computes. At the reset stub's
RUNTIME_INIT_OK store, before [S14], a parity-valid ROM flip XORs a seed-chosen non-zero mask
into a seed-chosen byte of that copy. The engine itself is healthy.

* CHK-KAT-DIGEST-UNIQUE: the loaded image holds exactly one copy of the digest.
* CHK-KAT-FLIP-TOOK-EFFECT: the ROM word holding the chosen byte reads its image value before
  the flip and has that byte, and only that byte, changed after it, before the
  CRYPTO_INIT_CHECK word of [S14].
* CTRL-ENGINE-COMPLETED: between CRYPTO_INIT_CHECK and the fatal word the completion wait ends
  on a read of INTR_STATE.hmac_done or STATUS.hmac_idle set, so the engine finished the
  self-test hash.
* The fatal outcome of sep_rom_fatal_code_base with code 0xF002, measured from
  CRYPTO_INIT_CHECK; bl0_state.error_code is graded when a BL0_STATE_INIT word precedes that
  point, and logged as OBS otherwise.

Not graded: the KAT input and its order against the other [S14] steps.
"""

from __future__ import annotations

import hashlib

import pyuvm
from rom_fw.sep_rom_fatal_code_base import (
    ITEM5_AFTER_S10,
    find_all,
    first_msg_t,
    hx,
    ps,
    sep_rom_fatal_code_base,
)

KAT_DIGEST = hashlib.sha256(b"abc").digest()


@pyuvm.test()
class sep_rom_sha_kat_mismatch_test(sep_rom_fatal_code_base):
    code = 0xF002
    item5 = ITEM5_AFTER_S10
    max_run_cycles = 1_200_000

    def extra_watch(self) -> set[int]:
        return {self.sites.init_ok}

    def copies(self) -> list[int]:
        return find_all(self.img, KAT_DIGEST)

    async def inject(self, obs) -> None:
        copies = self.copies()
        if len(copies) != 1:
            return
        index = self.rng.randrange(len(KAT_DIGEST))
        mask = self.rng.randrange(1, 0x100)
        addr = copies[0] + index
        self.choice = (addr, mask)
        self.chk.info("KAT-BYTE-CHOSEN", byte=index, addr=hx(addr), xor=f"0x{mask:02x}")
        await self.wait_hit(obs, self.sites.init_ok)
        self.flip = await self.patch_word(addr & ~3, mask << 8 * (addr % 4))

    def grade(self, obs, chk) -> None:
        copies = self.copies()
        chk.ok(
            "KAT-DIGEST-UNIQUE",
            len(copies) == 1,
            digest=KAT_DIGEST.hex(),
            copies=[hx(a) for a in copies],
        )
        addr, mask = getattr(self, "choice", (None, None))
        before, after, flip_t = getattr(self, "flip", (None, None, None))
        start_t = first_msg_t(obs.status, "CRYPTO_INIT_CHECK")
        expect = None
        if addr is not None:
            word = self.img.insn(addr & ~3)
            expect = word ^ (mask << 8 * (addr % 4))
        chk.ok(
            "KAT-FLIP-TOOK-EFFECT",
            expect is not None
            and before == self.img.insn(addr & ~3)
            and after == expect
            and start_t is not None
            and flip_t < start_t,
            word=hx(addr & ~3 if addr is not None else None),
            rom_before=hx(before),
            rom_after=hx(after),
            expect=hx(expect),
            flip_ps=ps(flip_t),
            crypto_init_check_ps=ps(start_t),
        )
        fatal_t = self.fatal_t(obs)
        done = self.completions(obs, start_t, fatal_t) if start_t is not None else []
        chk.ctrl(
            "ENGINE-COMPLETED",
            bool(done),
            crypto_init_check_ps=ps(start_t),
            fatal_ps=ps(fatal_t),
            wait_ends=len(done),
        )
        self.grade_fatal(obs, chk, start_t)
