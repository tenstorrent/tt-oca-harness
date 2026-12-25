# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A shadow file preloaded with ``+sep_shadow_reg_preload`` reads back the staged image.

With ``+skip_fuse_sense`` the shadow registers do not sense the fuse bank. The
``+sep_shadow_reg_preload=<file>`` plusarg names a 256-word ``$readmemh`` image that the
shadow file takes in place of the sense (``doc/integrator/src/defines.adoc``, ``SIMULATION``,
the ``+sep_shadow_reg_preload`` row). The testlist entry stages the committed default image.

``CHK-PRELOAD-MAP`` grades every software-readable shadow word over AXI against the
preloaded file word, verbatim. No text states an encoding on the preload path, so the
staged ``LC_STATE`` word is already in the ``{~raw, raw}`` form of a sensed shadow
(``hw/sys/sep/doc/otp_fuse_controller.adoc``, fuse fields table, row ``LC_STATE``), and
the leaf fails as a test bug when a golden word differs from its file word. A verbatim
copy and an encoding copy give the same value for that word, so the check does not grade
the encoding. The lock bits of the six signing-policy fields are the one exception to the
verbatim copy: the preload loads them as 0 whatever the file holds
(``hw/ip/efuse/doc/architecture.adoc``, table eFuse lock-bit masks, rows
``TIED_ZERO_LOCKS`` and ``SENSE_ZERO_LOCKS``). The same check requires
``sep_fuse_sense_done_o`` at 1. A field whose read lock the file sets is not read. Each
read is a 4-byte beat: an 8-byte beat at ``PUBK_REVOKE`` would also read ``BL1_VERSION``,
whose read lock the policy image sets.

``CTRL-PRELOAD-BANK-DIFF`` shows that a sense of the OTP bank would not give the graded
words: ``+sep_efuse_hex`` loads the bank from another image, and the bank words at
``otp_bank_probe_o`` differ from the preload golden.

The entry ``sep_efuse_shadow_preload_test_policy_locks`` preloads the image of
``sep_efuse_policy_lock_preload.toml``, which sets both lock bits of every slot.
``CHK-PRELOAD-POLICY-LOCKS`` reads each lock word: the policy lock bits are 0 and every
other lock bit is kept. The leaf requires that evidence whenever the entry or the preload
file names a policy lock bit.
"""

from __future__ import annotations

from pathlib import Path

import cocotb
import pyuvm
from env.sep_efuse_field_map import POLICY_LOCK_MASK
from env.sep_efuse_image import SepEfuseImage
from env.sep_efuse_plan import (
    LOCK_SLOTS,
    SLOT_OF_FIELD,
    WORD_BITS,
    WORD_MASK,
    field_word,
    read_lock_bit,
    shadow_addr,
)
from env.sep_efuse_test_lib import SepEfuseFd, probe_words
from env.sep_fabric_common import RESP_OKAY
from sep_base_test import sep_base_test
from seq_lib.sep_efuse_shadow_check_seq import sep_efuse_shadow_check_seq

_PLUSARG = "sep_shadow_reg_preload"
# Set only by the entry whose preload file is built from a configuration.
_CONFIG_PLUSARG = "sep_efuse_preload"
# The image of the OTP bank model.
_BANK_PLUSARG = "sep_efuse_hex"
# (register, word) of each 32-bit word of the lock vector.
_LOCK_REGS = (("LOCKS", 0), ("LOCKS", 1), ("LOCKS_SPARE", 0))
_LOCK_WORDS = tuple(enumerate(_LOCK_REGS))
_POLICY_BITS = {
    field_word(reg) + w: (POLICY_LOCK_MASK >> (WORD_BITS * k)) & WORD_MASK
    for k, (reg, w) in _LOCK_WORDS
}
# Both lock bits of every assigned slot.
_SLOT_BITS = sum(1 << b for _name, *bits in LOCK_SLOTS for b in bits)


def _golden(path: Path) -> SepEfuseImage:
    """The golden of the staged preload file."""
    return SepEfuseImage().load(path)


def _readable_fields(img: SepEfuseImage) -> list[str]:
    """The fields that no preloaded read lock closes. ``LC_STATE`` ignores its lock bits and
    the read locks of the policy fields have no effect (``otp_fuse_controller.adoc``, Shadow
    Register and JTAG Access Control)."""
    vec = sum(img.shadow_word(field_word(r) + w) << (WORD_BITS * k) for k, (r, w) in _LOCK_WORDS)
    return [
        f
        for f in img.check_fields()
        if f == "LC_STATE"
        or f not in SLOT_OF_FIELD
        or not vec >> read_lock_bit(SLOT_OF_FIELD[f]) & 1
    ]


@pyuvm.test()
class sep_efuse_shadow_preload_test(sep_base_test):
    """Every readable shadow word equals the preloaded image golden."""

    async def run_scenario(self) -> None:
        for name in ("skip_fuse_sense", _PLUSARG, _BANK_PLUSARG):
            assert name in cocotb.plusargs, f"CHK-PRELOAD-MAP FAIL: +{name} is not set"
        path = Path(str(cocotb.plusargs[_PLUSARG]))
        img = _golden(path)
        raw = img.words
        recoded = [
            i
            for i in range(len(raw))
            if img.shadow_word(i) != raw[i] & WORD_MASK & ~_POLICY_BITS.get(i, 0)
        ]
        assert not recoded, (
            f"test bug: {path.name} words {recoded} are not in their shadow form, so the "
            "golden is not the file word with the policy lock bits at 0"
        )
        # A file with a policy lock bit, or the entry that must stage them, needs the check.
        policy_leg = _CONFIG_PLUSARG in cocotb.plusargs or any(
            raw[i] & bits for i, bits in _POLICY_BITS.items()
        )
        if policy_leg:
            self.required_evidence = type(self).required_evidence + ("CHK-PRELOAD-POLICY-LOCKS",)
        fill = SepEfuseImage()
        fields = _readable_fields(img)
        seq = sep_efuse_shadow_check_seq(
            img, name="preload_check_seq", fields=fields, check_sense_status=False, size=2
        )
        words = sum(len(img.expected_field(n)) for n in seq.field_names)
        changed = sum(
            want != zero
            for n in seq.field_names
            for (_, want), (_, zero) in zip(img.expected_field(n), fill.expected_field(n))
        )
        assert changed, (
            f"CHK-PRELOAD-MAP FAIL: the graded words of {path.name} equal the zero fill, so "
            "they cannot show the load"
        )
        await self.bring_up_no_cpu()
        self._check_bank_differs(img, seq.field_names, policy_leg)
        if policy_leg:
            await self._check_policy_locks(raw)

        mark = self.sb_mark()
        await self.start_seq(seq)
        judged = self.assert_sb_judged(mark, "CHK-PRELOAD-MAP", expected=words)
        done = int(self.rd(cocotb.top.sep_fuse_sense_done_o))
        assert done == 1, f"CHK-PRELOAD-MAP FAIL: sep_fuse_sense_done_o={done}"
        self.logger.info(
            "CHK-PRELOAD-MAP PASS: file=%s fields=%d judged=%d of %d shadow words "
            "graded words differing from the zero fill=%d sep_fuse_sense_done_o=%d",
            path.name,
            len(fields),
            judged,
            words,
            changed,
            done,
        )

    def _check_bank_differs(self, img: SepEfuseImage, fields: list[str], lock_words: bool) -> None:
        """A sense of the OTP bank gives other words than the preload golden: at least one
        graded word, and with ``lock_words`` each lock word."""
        bank = SepEfuseImage()
        bank.words = probe_words(self, cocotb.top.otp_bank_probe_o, len(bank.words))
        differ = {
            i
            for f in fields
            for i in range(field_word(f), field_word(f) + img.field(f).n_words)
            if bank.shadow_word(i) != img.shadow_word(i)
        }
        locks = [int(field_word(reg) + w in differ) for reg, w in _LOCK_REGS]
        ok = bool(differ) and (not lock_words or all(locks))
        line = (
            f"bank={Path(str(cocotb.plusargs[_BANK_PLUSARG])).name} graded words that a sense "
            f"of the bank gives another value={len(differ)} lock_words_differ={locks}"
        )
        assert ok, f"CTRL-MISSING PRELOAD-BANK-DIFF: {line}"
        self.logger.info("CTRL-PRELOAD-BANK-DIFF seen: %s", line)

    async def _check_policy_locks(self, raw: list[int]) -> None:
        """Each lock word reads its file word with the policy lock bits at 0."""
        fd = SepEfuseFd(self)
        for k, (reg, w) in _LOCK_WORDS:
            i = field_word(reg) + w
            policy = _POLICY_BITS[i]
            kept = raw[i] & ~policy
            every = (_SLOT_BITS >> (WORD_BITS * k)) & WORD_MASK
            assert raw[i] == every, (
                f"test bug: {reg} word {w} of the preload file is 0x{raw[i]:08x}; it must set "
                f"both lock bits of every slot (0x{every:08x})"
            )
            resp, got = await fd.rd_graded_by_data(shadow_addr(reg, w))
            line = (
                f"reg={reg} word={w} resp={resp} got=0x{got:08x} want=0x{kept:08x} "
                f"file=0x{raw[i]:08x} policy_bits=0x{got & policy:08x}"
            )
            assert resp == RESP_OKAY and got == kept, f"CHK-PRELOAD-POLICY-LOCKS FAIL: {line}"
            self.logger.info("CHK-PRELOAD-POLICY-LOCKS PASS: %s", line)
