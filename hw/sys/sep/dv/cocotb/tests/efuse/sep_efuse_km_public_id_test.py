# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""KM public-ID OTP fields carry the sensed SEP_*_ID eFuse values; secure test mode
blanks the four secrets to valid zero before the KM captures them.

no_cpu, real fuse sense, LC_PROD, ``+km_rom_hex=km_rom_otp_id.parhex``. RANDCFG.

``SepKmOtpIdCfg(seed)`` stages three public IDs with no zero, all-ones or
shared word, and sets the eFuse read lock of one of them, so every seed grades
a read-locked field next to two unlocked ones. A staged word of the locked
field equal to ``0xBADCAB1E`` fails the leaf as a test bug. The four secret
fields carry their fixed named vectors. Every expected value comes from the staged image.

Before its copies the image stores a sentinel to the KM SRAM words that hold the
public-ID dump, the locked OR, the lock readback, the four secret rail words,
``OTP_LIFE_CYCLE`` and ``OTP_DEMOTION_STATE``.
KM SRAM keeps its content over ``rst_ni``, so without it a strap-1 copy that does not
land would leave the strap-0 values, which equal the strap-1 goldens.
``CTRL-KM-SENTINEL`` requires the sentinel to differ from every golden of those
words (the seeded IDs and their complements, 0, the lock mask, all ones and the
``OTP_LIFE_CYCLE`` encode of the staged LC_STATE), and
in each leg requires the lock-readback word of KM SRAM to hold the sentinel at some
clock between the clear of word 0 and the done marker, so the executed image has
the pre-fill.

Two legs, in this order: strap 0 (``secure_tm_req_i`` = 0, the bring-up) and
strap 1 (a cold reset with ``secure_tm_req_i`` = 1 from before the release and
a second real sense). Each leg releases the KM and waits for the image to
clear KM SRAM word 0 and then to store its done marker, so the strap-1 leg
never reads the marker of the strap-0 leg.

The specification sources: ``hw/sys/sep/doc/otp_fuse_controller.adoc`` routes
SEP_CHIPLET_ID, SEP_SIP_ID and SEP_SYS_ID to the Key Manager and blocks a
read-locked shadow read; ``hw/ip/key_manager/regs/km_csr.rdl`` places each field
at OTP_SEP_*_ID_VAL_0..7 (value) and CPL_0..7 (complement), zeroed while
OTP_READ_LOCK holds the field's bit.

  CHK-KM-ID-PORT        each field on the KM ``otp_data_i`` port is
                        ``{~id, id}`` of the staged value, before and after
                        the KM-side lock.
  CHK-KM-ID-EFUSE-LOCK  a shadow read of the eFuse-read-locked field completes
                        with RRESP SLVERR and read data ``0xBADCAB1E``
                        (``otp_fuse_controller.adoc:117-118``, section Shadow
                        Register and JTAG Access Control) and does not
                        return its staged word; the same read of an unlocked
                        ID returns it, judged by the scoreboard.
  CHK-KM-ID-CSR         the 48 KMCSR words KM firmware read, the eFuse-locked
                        field included, are the staged words and their
                        complements.
  CHK-KM-ID-KM-LOCK     after KM firmware sets the three public-ID bits of
                        OTP_READ_LOCK, the register reads back exactly those
                        bits and the same 48 words read zero (their OR is 0).
  CHK-KM-SECRET-TM0     strap 0: the 32 KMCSR VAL words of the four secret
                        fields equal the staged words, and for each field the
                        AND over k of VAL_k XOR CPL_k is all ones (every CPL
                        word is the complement of its VAL word).
  CHK-KM-SECRET-TM1     strap 1 (``secure_tm_o`` = 1): every secret VAL word
                        reads 0 and every per-field rail word is all ones, so
                        every CPL word reads 0xFFFFFFFF: the valid zero of
                        ``hw/ip/key_manager/doc/architecture.adoc`` (secure test
                        mode replaces the four Class 1 sources with valid zero
                        values before KM captures them; a dual-rail value word is
                        the bitwise inverse of its complement word). A KM read
                        lock gives VAL = CPL = 0 and fails the rail word.
                        Control: CHK-KM-SECRET-TM0 of the same leaf.
  CHK-KM-PUBID-TM1      strap 1 (``secure_tm_o`` = 1): the 48 KMCSR public-ID
                        words KM firmware read, the eFuse-read-locked field
                        included, are the staged words and their complements.
                        ``hw/ip/key_manager/doc/architecture.adoc``: public
                        identities remain available in secure test mode;
                        ``hw/sys/sep/doc/test_mode.adoc`` disconnects only
                        CHIPLET_UID, SIP_UID, SYS_UID and CLASS_KEY. A public
                        ID masked to zero reads VAL = 0 against a staged word
                        that is never 0. Control: CHK-KM-ID-CSR at strap 0.
  CHK-KM-OTHER-TM1      strap 1: each KM port public-ID tap equals the dual-rail
                        encode of its staged ID, and the ``OTP_LIFE_CYCLE`` word KM
                        firmware read equals the strap-0 read and, at both
                        straps, the differential encode ``{~lc, lc}`` of the
                        staged LC_STATE (``:952``).
                        ``hw/ip/key_manager/doc/architecture.adoc:916-922``: the
                        public identities remain on the KM port in secure test mode;
                        ``:924-926``: the life-cycle state is non-secret and neither
                        locked nor wiped. The line also logs ``OTP_DEMOTION_STATE``
                        at both straps and ``OTP_READ_LOCK``, which it does not grade.

FCOV owner window (``env/sep_fcov_gate.py``): open in the strap-0 leg from the
first CHK-KM-ID-PORT to its second run after the KM-side lock, so
``cp_otp_efuse_lock_port`` samples the KM release that CHK-KM-ID-PORT and
CHK-KM-ID-EFUSE-LOCK grade. A FAIL closes it; the strap-1 leg runs with it
closed.
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import RisingEdge
from env.sep_chk_log import diff_words, word_digest
from env.sep_efuse_image import LC_PROD, SepEfuseImage, lc_encode
from env.sep_efuse_test_lib import rst_pulse, wait_bit
from env.sep_fabric_common import RESP_SLVERR, resp_name
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_km_otp_id import (
    DEMOTION_WORD,
    DONE_MARKER,
    DONE_WORD,
    DUMP_WORDS,
    ID_FIELDS,
    ID_WORDS,
    KM_SECRET_FIELDS,
    LAST_WORD,
    LIFE_CYCLE_WORD,
    LOCK_READBACK_WORD,
    LOCKED_OR_WORD,
    OPEN_DUMP_WORD,
    RAIL_ALL_ONES,
    SECRET_RAIL_WORD,
    SECRET_VAL_WORD,
    SECRET_WORDS,
    SECRETS,
    WORD_BITS,
    WORD_MASK,
    SepKmOtpIdCfg,
    dual_rail,
    expected_window,
    id_word,
    km_id_lock_mask,
    secret_label,
    secret_val_words,
    window_label,
)
from env.sep_locked_field_irq import DENY_DATA_MARKER
from sep_base_test import sep_base_test
from seq_lib.sep_efuse_shadow_check_seq import sep_efuse_shadow_check_seq
from seq_lib.sep_km_mem_smoke_seq import sep_km_release_seq
from seq_lib.sep_locked_field_irq_seq import SepLockedFieldIrq

_MAX_SENSE_CYCLES = 20_000
_MAX_KM_CYCLES = 50_000
_STM_BOUND = 16
# SENTINEL of km_rom_otp_id.S: the image stores it to KM SRAM words 1..50 and
# 83..88 before it copies, so a copy store that does not land leaves it there.
_SENTINEL = 0xC0DE5E17

TEST = "sep_efuse_km_public_id_test"

_PROBES = {
    "SEP_CHIPLET_ID": "km_otp_sep_chiplet_id_o",
    "SEP_SIP_ID": "km_otp_sep_sip_id_o",
    "SEP_SYS_ID": "km_otp_sep_sys_id_o",
}


@pyuvm.test()
class sep_efuse_km_public_id_test(sep_base_test):
    """Sensed public IDs reach the KM port and KMCSR; each lock domain masks only its own path."""

    required_evidence = (
        "CHK-KM-ID-PORT",
        "CHK-KM-ID-EFUSE-LOCK",
        "CHK-KM-ID-CSR",
        "CHK-KM-ID-KM-LOCK",
        "CHK-KM-SECRET-TM0",
        "CHK-KM-SECRET-TM1",
        "CHK-KM-PUBID-TM1",
        "CHK-KM-OTHER-TM1",
    )

    def _check_port(self, cfg: SepKmOtpIdCfg, when: str) -> None:
        for field in ID_FIELDS:
            observed = self.rd_known(getattr(cocotb.top, _PROBES[field]))
            expected = dual_rail(cfg.ids[field])
            got_w = [id_word(observed, k) for k in range(2 * ID_WORDS)]
            exp_w = [id_word(expected, k) for k in range(2 * ID_WORDS)]
            assert observed == expected, (
                f"CHK-KM-ID-PORT FAIL ({when}): KM otp_data_i.{field.lower()} differs from "
                f"{{~id, id}} at words {diff_words(got_w, exp_w)}: "
                f"got_sha={word_digest(got_w)} exp_sha={word_digest(exp_w)}"
            )
        self.logger.info(
            "CHK-KM-ID-PORT PASS (%s): KM otp_data_i carries {~id, id} for %s",
            when,
            ", ".join(ID_FIELDS),
        )

    async def _check_efuse_lock(self, cfg: SepKmOtpIdCfg, img: SepEfuseImage) -> None:
        drv = SepLockedFieldIrq(self)
        for k in range(ID_WORDS):
            staged = id_word(cfg.ids[cfg.locked_field], k)
            assert staged != DENY_DATA_MARKER, (
                f"test bug: {cfg.locked_field}[{k}] is staged as 0x{DENY_DATA_MARKER:08x}, "
                "the read data of a read-locked shadow"
            )
            rd = await drv.access(cfg.locked_field, word_idx=k, locked=True)
            assert (
                rd.resp_code == RESP_SLVERR and rd.rdata == DENY_DATA_MARKER and rd.rdata != staged
            ), (
                f"CHK-KM-ID-EFUSE-LOCK FAIL: read-locked {cfg.locked_field}[{k}] "
                f"RRESP={resp_name(rd.resp_code)} expected SLVERR, RDATA=0x{rd.rdata:08x} "
                f"expected 0x{DENY_DATA_MARKER:08x}, eq_staged={int(rd.rdata == staged)} "
                f"word_sha={word_digest(staged)}"
            )
        mark = self.sb_mark()
        await self.start_seq(
            sep_efuse_shadow_check_seq(
                img,
                "km_id_unlocked_shadow",
                fields=list(cfg.unlocked_fields),
                check_sense_status=False,
            )
        )
        judged = self.assert_sb_judged(
            mark, "CHK-KM-ID-EFUSE-LOCK", expected=ID_WORDS * len(cfg.unlocked_fields)
        )
        self.logger.info(
            "CHK-KM-ID-EFUSE-LOCK PASS: %d shadow reads of read-locked %s returned "
            "SLVERR and 0x%08x, not the staged words; %d reads of %s returned them "
            "(scoreboard judged %d)",
            ID_WORDS,
            cfg.locked_field,
            DENY_DATA_MARKER,
            ID_WORDS * len(cfg.unlocked_fields),
            " and ".join(cfg.unlocked_fields),
            judged,
        )

    def _km_sram_words(self) -> list[int]:
        probe = cocotb.top.km_sram_probe_o
        count = len(probe) // WORD_BITS
        assert count > LAST_WORD, (
            f"test bug: km_sram_probe_o holds {count} words, the image writes word {LAST_WORD}"
        )
        value = self.rd_known(probe)
        return [(value >> (WORD_BITS * i)) & WORD_MASK for i in range(count)]

    async def _wait_km_done(self, leg: str) -> None:
        """Wait for word 0 to leave the marker (the image clears it first), then for it.

        CTRL-KM-SENTINEL: between those two points KM SRAM word ``LOCK_READBACK_WORD``
        holds the sentinel, which only the pre-fill of the executed image stores there."""
        dut: Any = cocotb.top
        cleared = None
        prefill = None
        for cycle in range(1, _MAX_KM_CYCLES + 1):
            await RisingEdge(dut.clk_i)
            word0 = self.rd(dut.km_sram_word0_o, allow_unknown=True)
            if cleared is None:
                if word0 != DONE_MARKER:
                    cleared = cycle
                continue
            if prefill is None and self._km_sram_words()[LOCK_READBACK_WORD] == _SENTINEL:
                prefill = cycle
            if word0 == DONE_MARKER:
                self.logger.info(
                    "STEP KM firmware done (%s) after %d cycles, word 0 left the marker at %d",
                    leg,
                    cycle,
                    cleared,
                )
                line = (
                    f"leg={leg} word={LOCK_READBACK_WORD} sentinel=0x{_SENTINEL:08x} "
                    f"prefill_cycle={prefill} "
                    f"final=0x{self._km_sram_words()[LOCK_READBACK_WORD]:08x}"
                )
                assert prefill is not None, f"CTRL-MISSING KM-SENTINEL: {line}"
                self.logger.info("CTRL-KM-SENTINEL seen: %s", line)
                return
        word0 = self.rd(dut.km_sram_word0_o, allow_unknown=True)
        raise AssertionError(
            f"KM firmware never stored its done marker 0x{DONE_MARKER:08x} to KM SRAM "
            f"word {DONE_WORD} in {_MAX_KM_CYCLES} cycles (word0=0x{word0:08x}, "
            f"KM ROM fetches={self.rd(dut.km_rom_req_count_o)})"
        )

    @staticmethod
    def _mismatches(observed: list[int], expected: list[int]) -> list[str]:
        return [window_label(i) for i in diff_words(observed, expected)]

    async def _km_run(self, leg: str) -> list[int]:
        await self.start_seq(sep_km_release_seq(f"km_release_{leg}"))
        await self._wait_km_done(leg)
        return self._km_sram_words()

    def _secret_check(self, sram: list[int], strap: int, stm: int) -> tuple[bool, str]:
        vals = sram[SECRET_VAL_WORD : SECRET_VAL_WORD + SECRET_WORDS]
        rails = sram[SECRET_RAIL_WORD : SECRET_RAIL_WORD + len(KM_SECRET_FIELDS)]
        want = secret_val_words(SECRETS) if strap == 0 else [0] * SECRET_WORDS
        bad = [secret_label(i) for i in diff_words(vals, want)]
        bad += [
            f"rail {f}=0x{r:08x} (expected 0x{RAIL_ALL_ONES:08x})"
            for f, r in zip(KM_SECRET_FIELDS, rails)
            if r != RAIL_ALL_ONES
        ]
        line = (
            f"strap={strap} secure_tm_o={stm} val_words={SECRET_WORDS} "
            f"val_match={SECRET_WORDS - len(diff_words(vals, want))}/{SECRET_WORDS} "
            f"val_sha={word_digest(vals)} expected_sha={word_digest(want)} rails="
            + ",".join(f"0x{r:08x}" for r in rails)
        )
        return not bad, line + ("" if not bad else ": " + "; ".join(bad[:8]))

    def _check_sentinel(self, cfg: SepKmOtpIdCfg) -> None:
        """CTRL-KM-SENTINEL: the image's sentinel differs from every golden it pre-fills."""
        goldens = {
            "public_id": expected_window(cfg.ids),
            "locked_or": [0],
            "lock_readback": [km_id_lock_mask()],
            "rail": [RAIL_ALL_ONES],
            "life_cycle": [lc_encode(LC_PROD)],
        }
        hits = [name for name, words in goldens.items() if _SENTINEL in words]
        line = f"sentinel=0x{_SENTINEL:08x} goldens={','.join(goldens)} equal={','.join(hits)}"
        assert not hits, f"CTRL-MISSING KM-SENTINEL: {line}"
        self.logger.info("CTRL-KM-SENTINEL seen: %s", line)

    async def run_scenario(self) -> None:
        cfg = SepKmOtpIdCfg(self.random_seed())
        self.logger.info("KM public-ID readout: %s", cfg.summary())
        self._check_sentinel(cfg)

        img = self.select_efuse_image(lc_raw=LC_PROD, fixed=cfg.image_fixed())
        assert img.lc_raw() == LC_PROD, "test bug: image LC_STATE is not PROD"
        for field in ID_FIELDS:
            assert img.field_int(field) == cfg.ids[field], f"test bug: {field} not pinned"
        assert img.field_int("LOCKS") == cfg.locks, "test bug: LOCKS not pinned"
        for field in KM_SECRET_FIELDS:
            assert img.field_int(field) == SECRETS[field], f"test bug: {field} not pinned"
        self.write_efuse_image(img)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)

        open_graded_window(TEST, self.logger)
        try:
            sram = await self._strap0_leg(cfg, img)
        finally:
            close_graded_window(self.logger)

        ok0, line0 = self._secret_check(sram, 0, self.rd_known(cocotb.top.secure_tm_o))
        assert ok0, f"CHK-KM-SECRET-TM0 FAIL: {line0}"
        self.logger.info("CHK-KM-SECRET-TM0 PASS: %s", line0)
        other0 = (sram[LIFE_CYCLE_WORD], sram[DEMOTION_WORD])
        await self._strap1_leg(cfg, other0)

    async def _strap0_leg(self, cfg: SepKmOtpIdCfg, img: SepEfuseImage) -> list[int]:
        """Strap 0: CHK-KM-ID-PORT, -EFUSE-LOCK, -CSR, -KM-LOCK; returns the KM SRAM dump."""
        self._check_port(cfg, "after sense")
        await self._check_efuse_lock(cfg, img)

        sram = await self._km_run("strap0")

        opened = sram[OPEN_DUMP_WORD : OPEN_DUMP_WORD + DUMP_WORDS]
        bad = self._mismatches(opened, expected_window(cfg.ids))
        assert not bad, f"CHK-KM-ID-CSR FAIL: {len(bad)} of {DUMP_WORDS} words: " + "; ".join(
            bad[:8]
        )
        self.logger.info(
            "CHK-KM-ID-CSR PASS: KM firmware read %d OTP_SEP_*_ID_{VAL,CPL} words equal "
            "to the staged IDs and their complements (eFuse-read-locked %s included)",
            DUMP_WORDS,
            cfg.locked_field,
        )

        readback = sram[LOCK_READBACK_WORD]
        assert readback == km_id_lock_mask(), (
            f"CHK-KM-ID-KM-LOCK FAIL: OTP_READ_LOCK read back 0x{readback:08x} after "
            f"setting the public-ID bits, expected 0x{km_id_lock_mask():08x}"
        )
        locked_or = sram[LOCKED_OR_WORD]
        assert locked_or == 0, (
            f"CHK-KM-ID-KM-LOCK FAIL: the OR of the {DUMP_WORDS} OTP_SEP_*_ID words read under "
            f"OTP_READ_LOCK is 0x{locked_or:08x}, expected 0"
        )
        self.logger.info(
            "CHK-KM-ID-KM-LOCK PASS: OTP_READ_LOCK=0x%08x; OR of all %d OTP_SEP_*_ID words=0x%08x",
            readback,
            DUMP_WORDS,
            locked_or,
        )
        self._check_port(cfg, "after KM OTP_READ_LOCK")
        return sram

    async def _strap1_leg(self, cfg: SepKmOtpIdCfg, other0: tuple[int, int]) -> None:
        """Strap 1: CHK-KM-SECRET-TM1, CHK-KM-PUBID-TM1 and CHK-KM-OTHER-TM1."""
        # Strap-1 leg: cold reset with the strap at 1, second real sense.
        dut: Any = cocotb.top
        await rst_pulse(self, strap=1)
        await self.wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        self.cfg.reset_done.set()
        n = await wait_bit(self, "secure_tm_o", 1, _STM_BOUND)
        await RisingEdge(dut.clk_i)
        assert n is not None, (
            f"CHK-KM-SECRET-TM1 FAIL: precondition: secure_tm_o did not read 1 within "
            f"{_STM_BOUND} cycles after sensing with the strap at 1"
        )
        self.logger.info("STEP strap=1 secure_tm_o=1 after the second sense")
        port = {f: self.rd_known(getattr(dut, _PROBES[f])) for f in ID_FIELDS}
        sram1 = await self._km_run("strap1")

        ok1, line1 = self._secret_check(sram1, 1, self.rd_known(dut.secure_tm_o))
        assert ok1, f"CHK-KM-SECRET-TM1 FAIL: {line1}"
        self.logger.info("CHK-KM-SECRET-TM1 PASS: %s control_tm0=1", line1)

        opened1 = sram1[OPEN_DUMP_WORD : OPEN_DUMP_WORD + DUMP_WORDS]
        bad1 = self._mismatches(opened1, expected_window(cfg.ids))
        zero1 = sum(1 for w in opened1 if w == 0)
        assert not bad1, (
            f"CHK-KM-PUBID-TM1 FAIL: strap=1 secure_tm_o=1 {len(bad1)} of {DUMP_WORDS} "
            f"words differ from the staged IDs (zero={zero1}): " + "; ".join(bad1[:8])
        )
        self.logger.info(
            "CHK-KM-PUBID-TM1 PASS: strap=1 secure_tm_o=1 KM firmware read %d "
            "OTP_SEP_*_ID_{VAL,CPL} words equal to the staged IDs and their complements "
            "(eFuse-read-locked %s included) zero=%d words_sha=%s",
            DUMP_WORDS,
            cfg.locked_field,
            zero1,
            word_digest(opened1),
        )
        # The public IDs stay on the KM port in secure test mode, and the
        # life-cycle state is neither locked nor wiped (key_manager architecture.adoc,
        # Public identity delivery and Life-cycle state).
        taps_eq = {f: int(port[f] == dual_rail(cfg.ids[f])) for f in ID_FIELDS}
        fields = (
            "taps_eq_staged="
            + ",".join(f"{f}:{taps_eq[f]}" for f in ID_FIELDS)
            + f" OTP_LIFE_CYCLE strap0=0x{other0[0]:08x} strap1=0x{sram1[LIFE_CYCLE_WORD]:08x}"
            + f" OTP_DEMOTION_STATE strap0=0x{other0[1]:08x}"
            + f" strap1=0x{sram1[DEMOTION_WORD]:08x}"
            + f" OTP_READ_LOCK strap1=0x{sram1[LOCK_READBACK_WORD]:08x}"
            + f" locked_or strap1=0x{sram1[LOCKED_OR_WORD]:08x}"
        )
        lc_exp = lc_encode(LC_PROD)
        fields += f" OTP_LIFE_CYCLE exp=0x{lc_exp:08x}"
        lc_ok = sram1[LIFE_CYCLE_WORD] == other0[0] == lc_exp
        assert all(taps_eq.values()) and lc_ok, f"CHK-KM-OTHER-TM1 FAIL: strap=1 {fields}"
        self.logger.info("CHK-KM-OTHER-TM1 PASS: strap=1 %s", fields)
