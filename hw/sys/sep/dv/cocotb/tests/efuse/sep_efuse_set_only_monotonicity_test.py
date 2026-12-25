# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Set-only eFuse shadow fields OR-merge and never clear; SW-writable fields overwrite.

RANDCFG. Every seed walks every fuse-field row of
``hw/sys/sep/doc/otp_fuse_controller.adoc`` except ``LC_STATE``. Set-only rows
OR-merge and SW-writable rows overwrite. ``SIP_DIS`` and ``SYS_DIS`` stay on
their function-group word. The ``LOCK`` row covers three RDL windows (``LOCKS``
word 0, ``LOCKS`` word 1, ``LOCKS_SPARE``) and runs after the other rows, from a
zero sense on the assigned slots. The seed selects the word index and bit
patterns. The LC_STATE nibble is graded by
lcc/sep_lcc_lc_state_transition_matrix_test, and program x lock by
efuse/sep_efuse_program_lock_matrix_test.

Held write (``CHK-SETONLY-HELD``). After CHK-OR-MERGE of each set-only cell and
LOCK cell, one write carries 1 at every held bit and 0 elsewhere. The readback is
the held word: set-only fields are write-1-to-set
(``hw/sys/sep/doc/otp_fuse_controller.adoc:573-576``), so a 1 over a set bit
keeps it set.

Mixed write (``CHK-LOCK-MIXED-WR``). After CHK-SETONLY-HELD of ``LOCKS`` word 0
and word 1, one write carries 0 at the set bit and 1 at one fresh clear bit of the
word, drawn from a salted ``SepSeededRng`` stream of the seed. The readback is
the OR of both (``sep_efuse_map.rdl`` ``LOCKS``, ``onwrite = woset``;
``hw/sys/sep/doc/otp_fuse_controller.adoc:573-576``: set-only fields are
write-1-to-set, with each row's mode in the field table at ``:262-499``). The
LOCK walk is last, so the slot that the fresh bit locks takes no later access.

Real fuse sense. ``SepEfuseSetOnlyCfg`` is the single source of truth
for the image pins and the checker goldens.

Write responses. A write that a lock blocks completes with SLVERR
(``otp_fuse_controller.adoc:117-120``), a lock slot has only a write-lock and a
read-lock bit (``:114``), and the LOCK registers have no lock slot (``:125``).
Every row here has its locks clear with ``SECURE_TM`` 0, so each write is an
allowed access and answers OKAY, also when it drives 0 over a set bit (AMBA AXI IHI
0022 Issue E, A3.4.4: OKAY is the response of a normal access that succeeds, and EXOKAY
answers only an exclusive access; the port is AXI, ``otp_fuse_controller.adoc:530-532``).
The raw
code of each write of 0 is graded by ``CHK-SETONLY-CLEAR-RESP`` and that of each
set write, held write and mixed write by ``CHK-SETONLY-SET-RESP``, on the set-only
rows and the ``LOCK`` cells; EXOKAY fails. A write that gets no B response fails the leaf
at the bus timeout of the access. Every write to a writable row keeps the grade
of the register driver.
"""

from __future__ import annotations

import pyuvm
from env.sep_chk_log import SepChkLog
from env.sep_efuse_image import LC_TEST_DEV
from env.sep_efuse_set_only import WORD_BITS, SepEfuseSetOnlyCfg
from env.sep_efuse_test_lib import SepEfuseFd
from env.sep_fabric_common import RESP_OKAY
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from seq_lib.sep_efuse_set_only_seq import SepEfuseShadow
from seq_lib.sep_efuse_shadow_check_seq import sep_efuse_shadow_check_seq

_MAX_SENSE_CYCLES = 20_000
_MIXED_WR_SALT = 0x4D49_5845_4457_5254


@pyuvm.test()
class sep_efuse_set_only_monotonicity_test(sep_base_test):
    """Sensed ones survive write-0; new and rewritten ones stick; writable shadows overwrite."""

    required_evidence = ("CHK-SETONLY-CLEAR-RESP", "CHK-SETONLY-SET-RESP", "CHK-SETONLY-HELD")

    async def _set(self, shadow: SepEfuseShadow, field, before: int, wdata: int) -> int:
        """Write ones to a set-only row or a LOCK cell; grade OKAY; return the readback."""
        name, word = field.name, field.word_idx
        addr = shadow._addr(name, word)
        code = await self.fd.wr_graded_by_readback(addr, wdata)
        after = await shadow.read_word(name, word)
        self.chk.ok(
            "SETONLY-SET-RESP",
            code == RESP_OKAY,
            field=name,
            word=word,
            addr=f"0x{addr:08x}",
            before=f"0x{before:08x}",
            wdata=f"0x{wdata:08x}",
            resp=code,
            exp_resp=RESP_OKAY,
            after=f"0x{after:08x}",
        )
        return after

    async def _clear(self, shadow: SepEfuseShadow, field, before: int) -> int:
        """Write 0 to a set-only row or a LOCK cell; grade OKAY; return the readback."""
        name, word = field.name, field.word_idx
        addr = shadow._addr(name, word)
        code = await self.fd.wr_graded_by_readback(addr, field.drive_word(0))
        after = await shadow.read_word(name, word)
        self.chk.ok(
            "SETONLY-CLEAR-RESP",
            code == RESP_OKAY,
            field=name,
            word=word,
            addr=f"0x{addr:08x}",
            before=f"0x{before:08x}",
            wdata=f"0x{field.drive_word(0):08x}",
            resp=code,
            exp_resp=RESP_OKAY,
            after=f"0x{after:08x}",
        )
        return after

    async def _check_field(self, shadow: SepEfuseShadow, field) -> None:
        name, word = field.name, field.word_idx
        got = await shadow.read_word(name, word)
        assert got == field.sensed, (
            f"CHK-SENSE FAIL: {name}[{word}] = 0x{got:08x} want sensed 0x{field.sensed:08x}"
        )
        self.logger.info("CHK-SENSE PASS: %s[%d] sensed 0x%08x", name, word, got)

        if field.sensed:
            got = await self._clear(shadow, field, got)
            assert got == field.sensed, (
                f"CHK-CLEAR-REJECT FAIL: {name}[{word}] write-0 cleared "
                f"0x{field.sensed:08x} -> 0x{got:08x}"
            )
            self.logger.info("CHK-CLEAR-REJECT PASS: %s[%d] write-0 left 0x%08x", name, word, got)

        got = await self._set(shadow, field, got, field.drive_word(field.set_bits))
        assert got == field.after_set, (
            f"CHK-SET-STICKS FAIL: {name}[{word}] = 0x{got:08x} "
            f"want 0x{field.after_set:08x} "
            f"(sensed 0x{field.sensed:08x} | set 0x{field.set_bits:08x})"
        )
        self.logger.info(
            "CHK-SET-STICKS PASS: %s[%d] 0x%08x | 0x%08x = 0x%08x",
            name,
            word,
            field.sensed,
            field.set_bits,
            got,
        )

        got = await self._clear(shadow, field, got)
        assert got == field.after_set, (
            f"CHK-OR-MERGE FAIL: {name}[{word}] write-0 cleared "
            f"0x{field.after_set:08x} -> 0x{got:08x}"
        )
        self.logger.info("CHK-OR-MERGE PASS: %s[%d] write-0 left OR 0x%08x", name, word, got)

        wdata = field.drive_word(field.after_set)
        after = await self._set(shadow, field, got, wdata)
        self.chk.ok(
            "SETONLY-HELD",
            after == field.after_set,
            field=name,
            word=word,
            held=f"0x{got:08x}",
            wdata=f"0x{wdata:08x}",
            after=f"0x{after:08x}",
            exp=f"0x{field.after_set:08x}",
        )

    async def _check_mixed_write(self, shadow: SepEfuseShadow, field, rng: SepSeededRng) -> None:
        """0 at the set bit and 1 at one fresh clear bit: the word keeps both."""
        name, word = field.name, field.word_idx
        clear = field.used_mask & ~field.after_set
        fresh = 1 << rng.choice([b for b in range(WORD_BITS) if clear >> b & 1])
        wdata = field.drive_word(fresh)
        got = await self._set(shadow, field, field.after_set, wdata)
        want = field.after_set | fresh
        assert got == want, (
            f"CHK-LOCK-MIXED-WR FAIL: {name}[{word}] = 0x{got:08x} want 0x{want:08x} "
            f"(held 0x{field.after_set:08x}, wdata 0x{wdata:08x})"
        )
        self.logger.info(
            "CHK-LOCK-MIXED-WR PASS: %s[%d] 0x%08x write 0x%08x = 0x%08x",
            name,
            word,
            field.after_set,
            wdata,
            got,
        )

    async def _check_writable_contrast(self, shadow: SepEfuseShadow, field) -> None:
        name, word, pattern = field.name, field.word_idx, field.pattern
        got = await shadow.read_word(name, word)
        assert got == 0, f"CHK-WRITABLE-CONTRAST FAIL: {name}[{word}] sensed 0x{got:08x}, want 0"
        await shadow.write_word(name, word, pattern)
        got = await shadow.read_word(name, word)
        assert got == pattern, (
            f"CHK-WRITABLE-CONTRAST FAIL: {name}[{word}] write 0x{pattern:08x} read 0x{got:08x}"
        )
        await shadow.write_word(name, word, 0)
        got = await shadow.read_word(name, word)
        assert got == 0, f"CHK-WRITABLE-CONTRAST FAIL: {name}[{word}] write-0 left 0x{got:08x}"
        self.logger.info(
            "CHK-WRITABLE-CONTRAST PASS: %s[%d] overwrite 0x%08x then 0",
            name,
            word,
            pattern,
        )

    async def _collect(self, coro) -> None:
        try:
            await coro
        except AssertionError as exc:
            self.logger.error("%s", exc)
            self._failures.append(str(exc))

    async def run_scenario(self) -> None:
        self._failures: list[str] = []
        seed = self.random_seed()
        self.chk = SepChkLog(self, "sep_efuse_set_only_monotonicity_test", seed)
        self.fd = SepEfuseFd(self)
        cfg = SepEfuseSetOnlyCfg(seed)
        self.logger.info("efuse set-only monotonicity: %s", cfg.summary())

        # t=0 OTP load is staged by cocotb/dv_sim_prestage.py via SepEfuseSetOnlyCfg.
        img = self.select_efuse_image(lc_raw=LC_TEST_DEV, fixed=cfg.image_fixed())
        self.write_efuse_image(img)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        walked = cfg.walked_registers()
        # The sequence reads SEP_FUSE_SENSE_STATUS, then every word of each walked row.
        reads = 1 + sum(len(img.expected_field(name)) for name in walked)
        mark = self.sb_mark()
        await self.start_seq(sep_efuse_shadow_check_seq(img, fields=walked))
        self.assert_sb_judged(mark, "CHK-SENSE-WALK")
        judged = self.env.scoreboard.value_checks - mark[1]
        assert judged == reads, f"CHK-SENSE-WALK FAIL: scoreboard judged {judged} of {reads} reads"
        self.logger.info(
            "CHK-SENSE-WALK PASS: regs=%d judged=%d/%d reads", len(walked), judged, reads
        )

        shadow = SepEfuseShadow(self)
        for field in cfg.fields:
            await self._collect(self._check_field(shadow, field))
        for field in cfg.writable:
            await self._collect(self._check_writable_contrast(shadow, field))
        # Assigned lock bits write-lock the row they name, so both LOCK
        # windows run after every other shadow write in this invocation.
        mixed_rng = SepSeededRng(seed ^ _MIXED_WR_SALT)
        for field in cfg.lock_fields:
            await self._collect(self._check_field(shadow, field))
            if field.name == "LOCKS":
                await self._collect(self._check_mixed_write(shadow, field, mixed_rng))
        failures = len(self._failures) + self.chk.failures
        self.chk.ok(
            "RANDCFG",
            failures == 0,
            set_only=len(cfg.fields),
            lock_cells=len(cfg.lock_fields),
            writable=len(cfg.writable),
            failures=failures,
        )
        self.chk.finish()
