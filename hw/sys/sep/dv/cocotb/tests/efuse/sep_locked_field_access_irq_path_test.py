# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Locked-field shadow access raises sep_internal_interrupts[33].

no_cpu, real fuse sense, LC_PROD. Stages write-lock and read-lock on two
seed-selected SPARE fields plus an unlocked contrast in the same OTP image,
then accesses the *shadow* aperture. Source 34 (vector bit [33]) is the eFuse
locked-field access violation interrupt (hw/sys/sep/doc/interrupts.adoc:199-204;
:22-23, bit i is PIC source i + 1): a one-cycle pulse for each shadow read or
write that a field lock blocks, also stated in
hw/sys/sep/doc/otp_fuse_controller.adoc:117-120. The probe is sampled on every
clock of each access. CHK-LF-IRQ-DEASSERT grades the pulse of each locked
access: exactly one high clock edge from the edge before the access through the
first edge after its response, low at the edge after that, and, after the
locked write, no high clock edge during the read that follows.
RAND-REP: every seed runs both the write-lock and the read-lock case.

Every graded [33] value is taken while no earlier locked access can still
drive the line: each locked access is the first one after a SEP reset
(``resense``), and CTRL-IRQ-IDLE requires [33] low before it. The unlocked
access and the write-lock pre-read run after the same reset, before the locked
write. The read that follows a locked write runs with step tag 0; it grades
its data and, through CHK-LF-IRQ-DEASSERT, that [33] stays low. The reset restores every shadow from OTP, and the base test
compares the shadow with the staged image after each sense.

Each access kind runs twice. Run 1 grades the unlocked, write-locked and
read-locked access with the FCOV owner window closed; run 2 repeats them inside
the window of this leaf. Inside the window ``cp_locked_field_irq`` and
``cp_src_exclusive_other[s34]`` hold the sample of each access with the step
tag the leaf writes before it (``set_ef_hold_tag``), and sample it only when
the leaf writes that tag as the pass label (``set_ef_hold_pass``) after every
check of the step passed. A FAIL closes the window before it is raised, which
drops the held samples. The read after the locked write runs with tag 0, so it
samples nothing. A vector watch on the whole interrupt vector grades
CHK-SRC34-RISE for each locked access: bit [33] rises after the mark taken
before the access. No specification sentence states that no other bit moves in
the clock of that rise, so INFO-SRC34-COINCIDENT logs the other bits that moved,
and ``cp_src_exclusive_other[s34]`` compares them in the sampler only.

The specification (hw/sys/sep/doc/otp_fuse_controller.adoc:117-120, Shadow
Register and JTAG Access Control) states that a shadow write or read that a
lock blocks completes with SLVERR and read data ``0xBADCAB1E``, leaves the
shadow unchanged, and pulses the locked-field access interrupt for one clock. So
CHK-WRITE-LOCK grades that a write-locked field keeps its pre-write value,
CHK-LOCK-WR-RESP grades the BRESP of the locked write as SLVERR, and
CHK-READ-LOCK grades that a read-locked read completes with RRESP SLVERR and
read data ``0xBADCAB1E``, and does not return the stored field value. The stored
value is read from the sensed shadow (``efuse_shadow_probe_o``) before each
locked read: the sensing FSM reads a read-locked fuse into its shadow
(otp_fuse_controller.adoc:116-117), so CTRL-READ-STAGED requires that shadow
word to equal the staged pattern, and CHK-READ-LOCK compares the read data
with that probed word. The pattern is staged in the OTP image at time 0, and
every sense of the leaf senses that image.

The shared config in ``env/sep_locked_field_irq.py`` is also the SECURE_TM
leaf's image. Its four-spare draw and ``SIP_DIS`` / ``SYS_DIS`` = 0 pins
are this leaf's seed-to-image map.

``+secure_tm_lock`` selects the SECURE_TM leaf instead: the field map marks
LOCKS/LOCKS_SPARE, LC_STATE, SIP_DIS and SYS_DIS ``SecureTmLock``, so a
shadow write to any of them is refused while the latched strap is high. Each field is
written twice with the same seeded payload -- once with the strap low, where it
must land, and once with it high, where the value must not move: the bus
readback equals the read before the write, and the sensed shadow word
(``efuse_shadow_probe_o``) equals the word staged in the OTP image.
CTRL-SECTM-LATCH logs ``secure_tm_o`` after each sense and requires 0 before
the control half and 1 before the deny half. A refused write is a write that a
lock blocks: secure test mode adds a shadow write lock
(hw/ip/efuse/doc/architecture.adoc:438-439) on the fields that
otp_fuse_controller.adoc:222-228 (section Shadow Register Updates and Test-Mode
Protection) lists. So otp_fuse_controller.adoc:117-120
applies: CHK-LOCK-WR-RESP (``case=sectm``) grades its BRESP as SLVERR, and
CHK-SECTM-IRQ grades the one-clock pulse of [33]: low at the clock edge before
each refused write, high at exactly one clock edge of its watched window, and low at every
clock edge of the readback that follows. The same section lets an
implementation block further fields, so no specification sentence states
whether a spare takes a write at secure_tm=1: INFO-SECTM-CONTRAST logs the
response, readback and [33] clocks of a spare write with the strap high and
grades none of them.
The strap-low half is the positive control: without it a DUT whose
shadow writes never work at all would pass the deny half. LOCKS and
LOCKS_SPARE are one field-map entry, so LOCKS_SPARE carries their shared
positive control, and LOCKS takes its own on the slot-31 write-lock bit.
LC_STATE is written in bytes [31:8], which leave the lifecycle nibble alone.
The sensed LC_STATE[31:8] is 0, so CHK-SECTM-CONTROL shows that the payload
landed there and grades no other rule for those bits.
"""

from __future__ import annotations

from typing import NoReturn

import cocotb
import pyuvm
from cocotb.triggers import Event, NextTimeStep, ReadOnly, RisingEdge
from env.sep_bit_watch import SepVecWatch, VecMark, pic_vector_watch
from env.sep_efuse_image import SepEfuseImage
from env.sep_efuse_test_lib import shadow_word
from env.sep_fabric_common import RESP_SLVERR, resp_name
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_ef_hold_pass,
    set_ef_hold_tag,
)
from env.sep_lcc_golden import LC_PROD
from env.sep_locked_field_irq import (
    DENY_DATA_MARKER,
    IRQ_LOCKED_FIELD,
    SECURE_TM_LOCK_FIELDS,
    SepLockedFieldIrqCfg,
)
from sep_base_test import sep_base_test
from seq_lib.sep_locked_field_irq_seq import SepLockedFieldIrq

_MAX_SENSE_CYCLES = 20_000
_TEST = "sep_locked_field_access_irq_path_test"
# Graded steps of one run: unlocked, write-lock pre-read, locked write, locked read.
_STEPS = 4


@pyuvm.test()
class sep_locked_field_access_irq_path_test(sep_base_test):
    """Write-lock and read-lock shadow accesses raise aggregator bit [33]."""

    async def _irq(self) -> int:
        # Source 34 is a one-cycle pulse, so sample every posedge in ReadOnly.
        # This helper only observes; a second edge to leave ReadOnly would
        # skip a cycle. Callers that drive AXI wait their own edge after this
        # returns.
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        raw = cocotb.top.sep_internal_interrupts_probe_o.value
        if not raw.is_resolvable:
            raise AssertionError("sep_internal_interrupts X/Z while sampling bit [33]")
        return (int(raw) >> IRQ_LOCKED_FIELD) & 1

    async def _irq_low(self) -> bool:
        """True when bit [33] is low at the next clk_i edge.

        It samples like ``_irq`` and then leaves the ReadOnly phase
        (``NextTimeStep``), so a gate write or a drive that follows it lands
        in a writable phase. No clock edge passes in between."""
        low = await self._irq() == 0
        await NextTimeStep()
        return low

    async def _access_watching(
        self,
        drv: SepLockedFieldIrq,
        name: str,
        *,
        write: bool = False,
        wdata: int = 0,
        word_idx: int = 0,
        locked: bool = False,
    ):
        """One access; returns the sequence and the number of clock edges with [33] high.

        The watched window runs from the clock edge before the access starts
        through the first clock edge after its response returns."""
        highs = 0
        stop = Event()

        async def _watch() -> None:
            nonlocal highs
            while not stop.is_set():
                highs += await self._irq()

        task = cocotb.start_soon(_watch())
        await RisingEdge(cocotb.top.clk_i)
        seq = await drv.access(name, write=write, wdata=wdata, word_idx=word_idx, locked=locked)
        stop.set()
        await task
        # The watcher ends in ReadOnly; leave it before the caller grades,
        # writes the gate or drives.
        await NextTimeStep()
        return seq, highs

    async def _sectm_write(self, drv, cfg, name: str, blocked: bool) -> None:
        """One payload write to ``name``; require it to land, or to be refused.

        A refused write is graded twice: the bus readback equals the read
        before the write, and the sensed shadow word on
        ``efuse_shadow_probe_o`` equals the word staged in the OTP image. The
        resense before the deny half reloads every shadow from that image, so
        the staged word is the stored value. The probe does not use the bus
        read path, so a read path that returns 0 at secure_tm=1 cannot hide a
        refused write that landed in the shadow.

        CHK-SECTM-IRQ grades the one-clock pulse of [33] (interrupts.adoc:199-204;
        otp_fuse_controller.adoc:117-120): low at the clock edge before the
        refused write, high at exactly one clock edge of its watched window
        (``_access_watching``), and low at every clock edge of the readback
        window after it.
        """
        word, payload = cfg.sectm_payload[name]
        before = (await drv.access(name, word_idx=word)).rdata
        low_before = await self._irq_low()
        wr, irq = await self._access_watching(
            drv, name, word_idx=word, write=True, wdata=payload, locked=blocked
        )
        rb, rb_irq = await self._access_watching(drv, name, word_idx=word)
        after = rb.rdata
        if blocked:
            assert after == before, (
                f"CHK-SECTM-BLOCK FAIL: {name}[{word}] moved 0x{before:08x} -> 0x{after:08x} "
                f"while secure_tm=1 (payload 0x{payload:08x})"
            )
            sh_idx = SepEfuseImage.field(name).word + word
            staged = self._sectm_img.words[sh_idx]
            probe = shadow_word(self, sh_idx)
            assert probe == staged, (
                f"CHK-SECTM-BLOCK FAIL: {name}[{word}] shadow word {sh_idx} = 0x{probe:08x} "
                f"after the refused write, staged 0x{staged:08x} (payload 0x{payload:08x}, "
                f"bus readback 0x{after:08x})"
            )
            self.logger.info(
                "CHK-SECTM-BLOCK PASS: %s[%d] stayed 0x%08x, shadow word %d = 0x%08x "
                "(staged 0x%08x, payload 0x%08x)",
                name,
                word,
                after,
                sh_idx,
                probe,
                staged,
                payload,
            )
            # otp_fuse_controller.adoc:117-120: a write that a lock blocks
            # completes with SLVERR and pulses the locked-field access interrupt.
            assert wr.resp_code == RESP_SLVERR, (
                f"CHK-LOCK-WR-RESP FAIL: case=sectm {name}[{word}] "
                f"BRESP={resp_name(wr.resp_code)}, expected SLVERR"
            )
            self.logger.info(
                "CHK-LOCK-WR-RESP PASS: case=sectm field=%s[%d] BRESP=%s",
                name,
                word,
                resp_name(wr.resp_code),
            )
            assert low_before and irq == 1 and rb_irq == 0, (
                f"CHK-SECTM-IRQ FAIL: {name}[{word}] refused write: [33] "
                f"low_before={int(low_before)} high_clks={irq} readback_high_clks={rb_irq}, "
                "expected a one-clock pulse (low_before=1 high_clks=1 readback_high_clks=0)"
            )
            self.logger.info(
                "CHK-SECTM-IRQ PASS: %s[%d] refused write: [33] low_before=1 high_clks=1 "
                "readback_high_clks=0",
                name,
                word,
            )
        else:
            assert wr.resp_ok, f"{name}[{word}] write at secure_tm=0 resp={wr.resp_code}"
            want = before | payload
            assert after == want, (
                f"CHK-SECTM-CONTROL FAIL: {name}[{word}] = 0x{after:08x}, expected "
                f"0x{want:08x} (0x{before:08x} | 0x{payload:08x}) at secure_tm=0"
            )
            assert after != before, (
                f"test bug: {name}[{word}] payload 0x{payload:08x} sets no new bit over "
                f"0x{before:08x}, so the deny half below would pass vacuously"
            )
            assert irq == 0 and rb_irq == 0, (
                f"[33] high on {irq} + {rb_irq} clocks of a legal {name} write and its "
                "readback at secure_tm=0"
            )
            self.logger.info(
                "CHK-SECTM-CONTROL PASS: %s[%d] 0x%08x | 0x%08x = 0x%08x at secure_tm=0",
                name,
                word,
                before,
                payload,
                after,
            )

    def _latch(self, want: int, when: str) -> None:
        """CTRL-SECTM-LATCH: ``secure_tm_o`` holds the strap that the last sense sampled.

        hw/sys/sep/doc/test_mode.adoc:29: fuse-sense completion samples the
        strap. The strap is stable before each sense of this leaf, so the
        latched value equals the strap (0 for the control half, 1 for the
        deny half). Any other value, or an X, fails the leaf here.
        """
        got = self.rd_known(cocotb.top.secure_tm_o) & 1
        if got != want:
            msg = f"secure_tm_o={got}, expected {want} ({when})"
            self.logger.error("CTRL-SECTM-LATCH FAIL: %s", msg)
            raise AssertionError(f"CTRL-SECTM-LATCH FAIL: {msg}")
        self.logger.info("CTRL-SECTM-LATCH PASS: secure_tm_o=%d (%s)", got, when)

    async def _run_secure_tm_scenario(self, cfg) -> None:
        self.required_evidence = (
            "CHK-SECTM-CONTROL",
            "CHK-SECTM-BLOCK",
            "CHK-LOCK-WR-RESP",
            "CHK-SECTM-IRQ",
        )
        img = self.select_efuse_image(lc_raw=LC_PROD, fixed=cfg.image_fixed())
        self.write_efuse_image(img)
        self._sectm_img = img
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        self._latch(0, "strap low, after the first sense")
        assert await self._irq_low(), "[33] high before any shadow access"

        drv = SepLockedFieldIrq(self)

        # Positive control, strap low: every field takes the write it is
        # refused below. The LOCKS payload is the slot-31 (SEP_SYS_ID)
        # write-lock bit, which nothing later in the leaf reads, and resense
        # restores the shadow from OTP before the deny half.
        for name in SECURE_TM_LOCK_FIELDS:
            await self._sectm_write(drv, cfg, name, blocked=False)

        # Latch TEST_EN. resense pulses rst_ni and re-samples the strap, so the
        # shadow returns to its sensed values and every "before" below is read
        # again after the strap is up.
        cocotb.top.test_en_strap_i.value = 1
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        self._latch(1, "strap raised, after the resense")

        for name in SECURE_TM_LOCK_FIELDS:
            await self._sectm_write(drv, cfg, name, blocked=True)

        # otp_fuse_controller.adoc:222-228 lists the fields SECURE_TM blocks and
        # lets an implementation block further fields, so no specification
        # sentence states whether a spare takes a write at secure_tm=1. The
        # write tolerates any response and the outcome is logged, not graded.
        before = (await drv.access(cfg.unlocked_field, word_idx=cfg.unlocked_word)).rdata
        un_wr, un_irq = await self._access_watching(
            drv,
            cfg.unlocked_field,
            write=True,
            wdata=cfg.unlocked_write,
            word_idx=cfg.unlocked_word,
            locked=True,
        )
        un_rd, un_rd_irq = await self._access_watching(
            drv, cfg.unlocked_field, word_idx=cfg.unlocked_word
        )
        self.logger.info(
            "INFO-SECTM-CONTRAST: %s[%d] at secure_tm=1 BRESP=%s before=0x%08x "
            "wdata=0x%08x readback=0x%08x landed=%d [33] high_clks write=%d readback=%d",
            cfg.unlocked_field,
            cfg.unlocked_word,
            resp_name(un_wr.resp_code),
            before,
            cfg.unlocked_write,
            un_rd.rdata,
            int(un_rd.rdata == cfg.unlocked_write),
            un_irq,
            un_rd_irq,
        )
        self.logger.info("secure_tm shadow-write lock ALL CHECKS PASS")

    def _fail(self, name: str, msg: str) -> NoReturn:
        """A FAIL of a graded check: close the owner window first, then raise."""
        close_graded_window(self.logger)
        self.logger.error("CHK-%s FAIL: %s", name, msg)
        raise AssertionError(f"CHK-{name} FAIL: {msg}")

    def _grade(self, name: str, cond: bool, msg: str) -> None:
        if not cond:
            self._fail(name, msg)

    @staticmethod
    def _tag(run: int, step: int) -> int:
        """Step tag of the held FCOV samples, distinct for every step of the leaf."""
        return (run - 1) * _STEPS + step

    async def _release(self, tag: int) -> None:
        """Pass label of step ``tag``, written after every check of the step passed.

        The sampler samples the held samples of the tag at the next ``clk_i``
        edge; the label returns to 0 one clock later.
        """
        set_ef_hold_pass(tag, self.logger)
        await RisingEdge(cocotb.top.clk_i)
        set_ef_hold_pass(0, self.logger)

    async def _require_idle(self, run: int, before: str) -> None:
        """CTRL-IRQ-IDLE: [33] is low after a SEP reset, before the first access.

        No locked access has run since the reset, so no locked-field access
        violation is pending. A high level means the rise of the next locked
        access cannot be graded, so the leaf fails here.
        """
        if not await self._irq_low():
            close_graded_window(self.logger)
            msg = f"run={run} [33] high after the reset, before {before}"
            self.logger.error("CTRL-IRQ-IDLE FAIL: %s", msg)
            raise AssertionError(f"CTRL-IRQ-IDLE FAIL: {msg}")
        self.logger.info("CTRL-IRQ-IDLE PASS: run=%d [33] low before %s", run, before)

    async def _reset_and_sense(self, vec: SepVecWatch) -> SepVecWatch:
        """SEP reset and re-sense, with the vector watch stopped across the reset.

        The reset ends any [33] level that a locked access left, and the sense
        restores every shadow from OTP (the base test compares the shadow with
        the staged image). Returns a new vector watch started after the sense.
        """
        await vec.stop()
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        return pic_vector_watch({"s34": IRQ_LOCKED_FIELD}).start()

    def _check_rise(self, vec: SepVecWatch, mark: VecMark, run: int, access: str) -> None:
        """CHK-SRC34-RISE: bit [33] rises after ``mark``; INFO-SRC34-COINCIDENT logs the rest.

        interrupts.adoc:22-23 states bit i of the vector is PIC source i + 1, and
        :199-204 assigns source 34 (bit [33]) to the locked-field access. Each
        locked access is the first one after a reset, with [33] low before it
        (CTRL-IRQ-IDLE), so a run with no rise after the mark fails. The other
        bits that moved in the clock of a rise are logged, not graded. The six
        bits with an unstated idle level are not compared (pic_vector_watch).
        """
        try:
            rises = vec.rises_since(mark, "s34")
        except AssertionError as exc:
            self._fail("SRC34-RISE", f"run={run} access={access} {exc}")
        line = f"run={run} access={access} rises={len(rises)} rise_clks={[r.clk for r in rises]}"
        if not rises:
            self._fail("SRC34-RISE", line)
        first = rises[0]
        moved = vec.smears_since(mark, "s34")
        self.logger.info(
            "INFO-SRC34-COINCIDENT: %s coincident=%d moved=%s before=0x%011x after=0x%011x",
            line,
            len(moved),
            [(clk, hex(m)) for clk, m in moved],
            first.before,
            first.after,
        )
        self.logger.info(
            "CHK-SRC34-RISE PASS: %s before=0x%011x after=0x%011x", line, first.before, first.after
        )

    def _check_pulse(
        self, run: int, access: str, highs: int, low_after: bool, next_read_highs: int = 0
    ) -> None:
        """CHK-LF-IRQ-DEASSERT: a blocked access pulses [33] for one clock.

        interrupts.adoc:199-204 and otp_fuse_controller.adoc:117-120: one
        high clock edge in the watched window of the access
        (``_access_watching``), low at the clock edge after that window, and no
        high clock edge in the window of the read that follows a locked write.
        """
        line = (
            f"run={run} access={access} high_clks={highs} low_after={int(low_after)} "
            f"next_read_high_clks={next_read_highs}"
        )
        self._grade(
            "LF-IRQ-DEASSERT",
            highs == 1 and low_after and next_read_highs == 0,
            f"{line}, expected high_clks=1 low_after=1 next_read_high_clks=0",
        )
        self.logger.info("CHK-LF-IRQ-DEASSERT PASS: %s", line)

    def _read_staged(self, cfg: SepLockedFieldIrqCfg, run: int) -> int:
        """CTRL-READ-STAGED: the sensed shadow of the read-locked spare holds the pattern.

        The sensing FSM reads a read-locked fuse into its shadow
        (otp_fuse_controller.adoc:116-117), and the pattern is in the OTP image
        before every sense of the leaf. A shadow word that differs means the
        read-lock check below would compare against a value the field never
        held, so the leaf fails here. Returns the probed word.
        """
        word = SepEfuseImage.field(cfg.read_field).word + cfg.read_word
        shadow = shadow_word(self, word)
        if shadow != cfg.read_pattern:
            close_graded_window(self.logger)
            msg = (
                f"run={run} {cfg.read_field} shadow word {word} = 0x{shadow:08x}, "
                f"staged 0x{cfg.read_pattern:08x}"
            )
            self.logger.error("CTRL-READ-STAGED FAIL: %s", msg)
            raise AssertionError(f"CTRL-READ-STAGED FAIL: {msg}")
        self.logger.info(
            "CTRL-READ-STAGED PASS: run=%d %s shadow word %d = 0x%08x (staged 0x%08x)",
            run,
            cfg.read_field,
            word,
            shadow,
            cfg.read_pattern,
        )
        return shadow

    async def _unlocked(self, drv: SepLockedFieldIrq, cfg: SepLockedFieldIrqCfg, run: int) -> None:
        """CHK-UNLOCKED: the unlocked spare takes a write and reads it back, and [33] stays low.

        The access is the first of its segment after a reset, so the field
        holds the staged ``unlocked_pattern`` and the line is low before it
        (CTRL-IRQ-IDLE). An unlocked access is no locked-field access
        violation (interrupts.adoc:199-204), so [33] does not rise.
        """
        if cfg.unlocked_write == cfg.unlocked_pattern:
            raise AssertionError(
                f"test bug: {cfg.unlocked_field} already holds 0x{cfg.unlocked_write:08x}, "
                "so CHK-UNLOCKED would pass on a dead write path"
            )
        tag = self._tag(run, 1)
        set_ef_hold_tag(tag, self.logger)
        un_wr, un_irq = await self._access_watching(
            drv,
            cfg.unlocked_field,
            write=True,
            wdata=cfg.unlocked_write,
            word_idx=cfg.unlocked_word,
        )
        un_rd, un_rd_irq = await self._access_watching(
            drv, cfg.unlocked_field, word_idx=cfg.unlocked_word
        )
        low_after = await self._irq_low()
        self._grade(
            "UNLOCKED",
            un_wr.resp_ok
            and not un_irq
            and un_rd.resp_ok
            and un_rd.rdata == cfg.unlocked_write
            and not un_rd_irq
            and low_after,
            f"run={run} {cfg.unlocked_field} BRESP={un_wr.resp_code} wr_irq={int(un_irq)} "
            f"RRESP={un_rd.resp_code} readback=0x{un_rd.rdata:08x} "
            f"expected=0x{cfg.unlocked_write:08x} rd_irq={int(un_rd_irq)} "
            f"low_after={int(low_after)}",
        )
        self.logger.info(
            "CHK-UNLOCKED PASS: run=%d %s write/read OKAY, no [33], readback=0x%08x "
            "(staged before 0x%08x)",
            run,
            cfg.unlocked_field,
            un_rd.rdata,
            cfg.unlocked_pattern,
        )
        await self._release(tag)

    async def _write_lock(
        self, drv: SepLockedFieldIrq, cfg: SepLockedFieldIrqCfg, vec: SepVecWatch, run: int
    ) -> None:
        """CHK-WRITE-LOCK: [33] during the locked write, and the field keeps its value.

        The pre-read runs before any locked access of the segment, so it must
        raise no [33]. The read after the locked write runs with step tag 0.
        CHK-LF-IRQ-DEASSERT grades the pulse of the locked write: one high
        clock edge in its watched window, low at the edge after the window,
        and no high clock edge during the read after it. CHK-LOCK-WR-RESP grades the BRESP of the locked
        write as SLVERR (otp_fuse_controller.adoc:117-120).
        """
        tag = self._tag(run, 2)
        set_ef_hold_tag(tag, self.logger)
        pre, pre_irq = await self._access_watching(drv, cfg.write_field, word_idx=cfg.write_word)
        self._grade(
            "WRITE-LOCK",
            pre.resp_ok and pre.rdata == cfg.write_pattern and not pre_irq,
            f"run={run} pre-read RRESP={pre.resp_code} 0x{pre.rdata:08x}, expected OKAY "
            f"0x{cfg.write_pattern:08x}, irq={int(pre_irq)}",
        )
        self.logger.info(
            "CHK-WRITE-LOCK PASS: run=%d pre-read %s OKAY 0x%08x, no [33]",
            run,
            cfg.write_field,
            pre.rdata,
        )
        await self._release(tag)

        tag = self._tag(run, 3)
        set_ef_hold_tag(tag, self.logger)
        mark = vec.mark()
        wr, wr_irq = await self._access_watching(
            drv,
            cfg.write_field,
            write=True,
            wdata=cfg.write_pattern ^ 0xFFFF_FFFF,
            word_idx=cfg.write_word,
            locked=True,
        )
        wr_low = await self._irq_low()
        set_ef_hold_tag(0, self.logger)
        post, post_irq = await self._access_watching(drv, cfg.write_field, word_idx=cfg.write_word)
        self._check_pulse(run, "write_lock", wr_irq, wr_low, post_irq)
        self._grade(
            "WRITE-LOCK",
            wr_irq and post.resp_ok and post.rdata == cfg.write_pattern,
            f"run={run} {cfg.write_field} wr_irq={int(wr_irq)} "
            f"following RRESP={post.resp_code} 0x{post.rdata:08x}, expected pre-write "
            f"0x{cfg.write_pattern:08x}",
        )
        self.logger.info(
            "CHK-WRITE-LOCK PASS: run=%d [33] during write, following read=0x%08x (unchanged)",
            run,
            post.rdata,
        )
        self._grade(
            "LOCK-WR-RESP",
            wr.resp_code == RESP_SLVERR,
            f"case=write_lock run={run} {cfg.write_field} BRESP={resp_name(wr.resp_code)}, "
            "expected SLVERR",
        )
        self.logger.info(
            "CHK-LOCK-WR-RESP PASS: case=write_lock run=%d field=%s BRESP=%s",
            run,
            cfg.write_field,
            resp_name(wr.resp_code),
        )
        self._check_rise(vec, mark, run, "write_lock")
        await self._release(tag)

    async def _read_lock(
        self, drv: SepLockedFieldIrq, cfg: SepLockedFieldIrqCfg, vec: SepVecWatch, run: int
    ) -> None:
        """CHK-READ-LOCK: [33] during the locked read, RRESP SLVERR and data ``0xBADCAB1E``.

        otp_fuse_controller.adoc:117-120 states the response and the data. The
        data also differs from the stored value, the sensed shadow word of the
        read-locked spare (CTRL-READ-STAGED). The staged pattern never equals
        ``DENY_DATA_MARKER`` (env/sep_locked_field_irq.py), so both data
        compares can fail. CHK-LF-IRQ-DEASSERT grades the pulse of the read:
        one high clock edge in its watched window and low at the edge after it.
        """
        stored = self._read_staged(cfg, run)
        tag = self._tag(run, 4)
        set_ef_hold_tag(tag, self.logger)
        mark = vec.mark()
        rd, rd_irq = await self._access_watching(
            drv, cfg.read_field, word_idx=cfg.read_word, locked=True
        )
        rd_low = await self._irq_low()
        set_ef_hold_tag(0, self.logger)
        self._check_pulse(run, "read_lock", rd_irq, rd_low)
        if stored == DENY_DATA_MARKER:
            raise AssertionError(
                f"test bug: {cfg.read_field} stored word equals 0x{DENY_DATA_MARKER:08x}, "
                "so CHK-READ-LOCK cannot tell the refused read from the stored value"
            )
        self._grade(
            "READ-LOCK",
            rd.resp_code == RESP_SLVERR
            and rd.rdata == DENY_DATA_MARKER
            and rd.rdata != stored
            and rd_irq,
            f"run={run} {cfg.read_field} RRESP={resp_name(rd.resp_code)} expected SLVERR, "
            f"RDATA=0x{rd.rdata:08x} expected 0x{DENY_DATA_MARKER:08x}, "
            f"stored(shadow)=0x{stored:08x} irq={int(rd_irq)}",
        )
        self.logger.info(
            "CHK-READ-LOCK PASS: run=%d [33] during read, RRESP=%s, RDATA=0x%08x "
            "(expected 0x%08x) != stored(shadow) 0x%08x",
            run,
            resp_name(rd.resp_code),
            rd.rdata,
            DENY_DATA_MARKER,
            stored,
        )
        self._check_rise(vec, mark, run, "read_lock")
        await self._release(tag)

    async def _graded_run(
        self, drv: SepLockedFieldIrq, cfg: SepLockedFieldIrqCfg, vec: SepVecWatch, run: int
    ) -> SepVecWatch:
        """One instance of each graded access, in two segments that each start after a reset.

        Segment 1: unlocked, then write-lock. Segment 2, after its own reset:
        read-lock. Run 2 opens the owner window for each segment and closes it
        before the reset. Returns the vector watch of segment 2.
        """
        window = run == 2
        await self._require_idle(run, "the unlocked access")
        if window:
            open_graded_window(_TEST, self.logger)
        await self._unlocked(drv, cfg, run)
        await self._write_lock(drv, cfg, vec, run)
        if window:
            close_graded_window(self.logger)
        vec = await self._reset_and_sense(vec)
        await self._require_idle(run, "the read-locked read")
        if window:
            open_graded_window(_TEST, self.logger)
        await self._read_lock(drv, cfg, vec, run)
        if window:
            close_graded_window(self.logger)
        return vec

    async def run_scenario(self) -> None:
        cfg = SepLockedFieldIrqCfg(self.random_seed())
        self.logger.info("locked-field irq path: %s", cfg.summary())

        if "secure_tm_lock" in cocotb.plusargs:
            await self._run_secure_tm_scenario(cfg)
            return

        # CTRL-IRQ-IDLE fails the leaf itself when its precondition is false;
        # the evidence list names the graded CHK lines only.
        self.required_evidence = (
            "CHK-UNLOCKED",
            "CHK-WRITE-LOCK",
            "CHK-LOCK-WR-RESP",
            "CHK-READ-LOCK",
            "CHK-SRC34-RISE",
            "CHK-LF-IRQ-DEASSERT",
        )
        img = self.select_efuse_image(lc_raw=LC_PROD, fixed=cfg.image_fixed())
        assert img.lc_raw() == LC_PROD, "test bug: image LC_STATE is not PROD"
        assert img.field_int("LOCKS_SPARE") == cfg.locks_spare
        self.write_efuse_image(img)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)

        drv = SepLockedFieldIrq(self)
        vec = pic_vector_watch({"s34": IRQ_LOCKED_FIELD}).start()

        # Run 1 grades every access with the owner window closed. Run 2 repeats
        # each access inside the window. Any exception closes the window
        # before it propagates.
        try:
            vec = await self._graded_run(drv, cfg, vec, run=1)
            vec = await self._reset_and_sense(vec)
            vec = await self._graded_run(drv, cfg, vec, run=2)
        except BaseException:
            # A raise from inside ``_irq`` leaves the ReadOnly phase first.
            await NextTimeStep()
            close_graded_window(self.logger)
            raise
        await vec.stop()

        self.logger.info("locked-field irq path ALL CHECKS PASS")
