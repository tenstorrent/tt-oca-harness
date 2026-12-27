# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An embedded self-hash that differs from the recomputed one halts the ROM with 0xF005.

rom.adoc SEP-ROM-ATT-010: "The ROM image shall embed the SHA-256 hash of its own code region,
computed and inserted at build time (`tools/insert-rom-sha256.py`; the hash covers the `.text` +
`.metadata` bytes — `[ROM base, __metadata_end)` — and the result is stored as an 80-byte ASCII
string in `.rodata`, outside the hashed region, so there is no circular dependency)."
SEP-ROM-ATT-060: "Before enrollment, the ROM shall *verify* its embedded self-hash by
recomputing SHA-256 over the hashed ROM region and comparing against the embedded value; a
mismatch is fatal (`ROM_ERR_ROM_HASH_MISMATCH`, `0xF005`). [...] This runs after the crypto
self-test ([S14]) and `bl0_state` initialization ([S10])."

The boot takes the SMC-SRAM manifest path. The leaf computes the SHA-256 of
`[ROM base, __metadata_end)` of the loaded image with Python `hashlib` and finds its lowercase
hex text in the image. At the CRYPTO_INIT_CHECK word of [S14], after [S05] has reported the
hash, a parity-valid ROM flip turns a seed-chosen hex digit of that text into a seed-chosen
other hex digit, so the string still parses and holds another value. The engine and the hashed
region are untouched.

* CHK-SELF-HASH-FLIP-TOOK-EFFECT: before the flip the image holds the `hashlib` digest's hex
  text exactly once, outside the hashed region; after the flip the ROM word holds the chosen
  digit changed to the chosen other hex digit and nothing else changed.
* CHK-KAT-PASSED: the completion wait ends on a read of INTR_STATE.hmac_done or
  STATUS.hmac_idle set between CRYPTO_INIT_CHECK and the entry of the [S17] enrollment, and no
  0xF002 word appears.
* CTRL-RECOMPUTE-COMPLETED: the completion wait ends on such a read between that entry and the
  fatal word, so the engine finished the [S17] recompute.
* The fatal outcome of sep_rom_fatal_code_base with code 0xF005, measured from the flip,
  bl0_state.error_code included.

Not graded: the unparsable-hash case of 0xF005, the order of [S17] against [S10], the slot-0
enrollment and `bl0_state.rom_hash`. CHK-KAT-PASSED relies on [S14] before [S17], which
SEP-ROM-ATT-060 states.
"""

from __future__ import annotations

import hashlib
import string

import pyuvm
from rom_fw.sep_rom_fatal_code_base import (
    ITEM5_ALWAYS,
    fatal_word,
    find_all,
    first_msg_t,
    hx,
    image_bytes,
    ps,
    sep_rom_fatal_code_base,
)
from rom_fw.sep_rom_observe_base import ROM_BASE

HEX = string.hexdigits[:16]
ENROLL_FN = "measurement_enroll_rom_hash"
KAT_FAIL = 0xF002


@pyuvm.test()
class sep_rom_self_hash_mismatch_test(sep_rom_fatal_code_base):
    code = 0xF005
    item5 = ITEM5_ALWAYS
    max_run_cycles = 3_200_000

    def digest_hex(self) -> bytes:
        end = self.img.syms["__metadata_end"]
        return hashlib.sha256(image_bytes(self.img, ROM_BASE, end)).hexdigest().encode()

    def extra_watch(self) -> set[int]:
        return {self.img.syms[ENROLL_FN]}

    async def inject(self, obs) -> None:
        copies = find_all(self.img, self.digest_hex())
        if len(copies) != 1:
            return
        index = self.rng.randrange(64)
        addr = copies[0] + index
        old = chr(self.digest_hex()[index])
        new = self.rng.choice([c for c in HEX if c != old])
        self.choice = (addr, old, new)
        self.chk.info("SELF-HASH-DIGIT-CHOSEN", digit=index, addr=hx(addr), old=old, new=new)
        await self.wait_status(obs, "CRYPTO_INIT_CHECK")
        self.flip = await self.patch_word(addr & ~3, (ord(old) ^ ord(new)) << 8 * (addr % 4))

    def grade(self, obs, chk) -> None:
        text = self.digest_hex()
        copies = find_all(self.img, text)
        end = self.img.syms["__metadata_end"]
        addr, old, new = getattr(self, "choice", (None, None, None))
        before, after, flip_t = getattr(self, "flip", (None, None, None))
        expect = None
        if addr is not None:
            expect = self.img.insn(addr & ~3) ^ ((ord(old) ^ ord(new)) << 8 * (addr % 4))
        chk.ok(
            "SELF-HASH-FLIP-TOOK-EFFECT",
            len(copies) == 1
            and copies[0] >= end
            and expect is not None
            and before == self.img.insn(addr & ~3)
            and after == expect,
            hashlib_sha256=text.decode(),
            copies=[hx(a) for a in copies],
            metadata_end=hx(end),
            word=hx(addr & ~3 if addr is not None else None),
            rom_before=hx(before),
            rom_after=hx(after),
            expect=hx(expect),
            flip_ps=ps(flip_t),
        )
        start_t = first_msg_t(obs.status, "CRYPTO_INIT_CHECK")
        enroll = obs.at(self.img.syms[ENROLL_FN])
        enroll_t = enroll[0].t_ps if enroll else None
        kat_done = (
            self.completions(obs, start_t, enroll_t)
            if start_t is not None and enroll_t is not None
            else []
        )
        kat_fail = obs.status_t(fatal_word(KAT_FAIL))
        chk.ok(
            "KAT-PASSED",
            bool(kat_done) and kat_fail is None,
            crypto_init_check_ps=ps(start_t),
            enroll_entry_ps=ps(enroll_t),
            wait_ends=len(kat_done),
            f002_ps=ps(kat_fail),
        )
        fatal_t = self.fatal_t(obs)
        done = self.completions(obs, enroll_t, fatal_t) if enroll_t is not None else []
        chk.ctrl(
            "RECOMPUTE-COMPLETED",
            bool(done),
            enroll_entry_ps=ps(enroll_t),
            fatal_ps=ps(fatal_t),
            wait_ends=len(done),
        )
        self.grade_fatal(obs, chk, flip_t)
