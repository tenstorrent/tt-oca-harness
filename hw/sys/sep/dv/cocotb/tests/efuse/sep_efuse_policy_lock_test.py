# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Lock rules of the six policy slots, next to slots that follow the ordinary rules.

otp_fuse_controller.adoc, Shadow Register and JTAG Access Control. The lock pair of
``PUBK_REVOKE``, ``REQUIRED_SIGNERS``, ``REQUIRED_ALGS``, ``SIGNATURE_REVOKE``,
``VERIFIER_REVOKE`` and ``VERIFIER_VERSION`` senses as 0 whatever the fuse holds,
their read lock never applies, and a firmware-set write lock holds until cold reset:
it blocks programming of all six and shadow writes of all but ``REQUIRED_SIGNERS``
and ``REQUIRED_ALGS``.

no_cpu, real fuse sense. The t=0 image (``env/sep_efuse_policy_lock.py``) burns the
write and read lock fuses of the six policy slots and of ``ROM_CTL`` and ``SPARE0``.

  CHK-POLICY-SENSE      the lock fuses read 1 through the direct read, the shadow
                        ``LOCKS``/``LOCKS_SPARE`` hold the control locks and not the
                        policy locks, and each policy field reads through the shadow
                        and the direct read. Control: ``ROM_CTL`` and ``SPARE0``
                        refuse both reads.
  CHK-POLICY-READ-LOCK  firmware writes 1 to the read locks of the policy slots and of
                        ``SPARE1``; the policy read locks read back 0 and the policy
                        fields still read through both paths. Control: ``SPARE1``
                        reads back its read lock and refuses both reads.
  CHK-POLICY-UNLOCKED   with no write lock set, a 0 bit of each policy field programs
                        and a shadow write of each sets a bit.
  CHK-POLICY-WRITE-LOCK firmware sets the write locks of the policy slots and of
                        ``SPARE1``, and they read back set.
  CHK-POLICY-LOCK-CLEAR a write of 0 to each ``LOCKS``/``LOCKS_SPARE`` word leaves
                        every lock bit set. After it each policy field refuses a
                        program, the four revocation and version fields refuse a
                        shadow write, and ``REQUIRED_SIGNERS`` and ``REQUIRED_ALGS``
                        take one (CHK-POLICY-WRITE-LOCK). Control: ``SPARE1``
                        refuses the program and the shadow write.
  CHK-POLICY-RESENSE    after a cold reset the policy locks read 0 again and each
                        policy field holds its programmed bit.
"""

from __future__ import annotations

import pyuvm
from env.sep_efuse_field_map import POLICY_LOCK_MASK
from env.sep_efuse_image import SepEfuseImage
from env.sep_efuse_plan import (
    READ_ADDR_ADDR,
    READ_CTRL_ADDR,
    STATUS_ADDR,
    bit_address,
    field_word,
    read_addr_word,
    read_ctrl_word,
    shadow_addr,
)
from env.sep_efuse_policy_lock import (
    FUSE_LOCKED_CONTROLS,
    FUSE_LOCKS,
    POLICY_FIELDS,
    RUNTIME_CONTROL,
    SHADOW_WRITABLE_LOCKED,
    image_pins,
    lock_vector,
)
from env.sep_efuse_test_lib import SepEfuseFd
from env.sep_fabric_common import RESP_OKAY, RESP_SLVERR
from env.sep_lcc_golden import LC_TEST_DEV
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL
from seq_lib.sep_efuse_otp_program_seq import sep_efuse_otp_program_seq

_MAX_SENSE_CYCLES = 20_000
_READ_POLLS = 200
_WORD = 0xFFFF_FFFF
_RD = "EFUSE_READ_CTRL"
_RD_DONE = EFUSE_INTERFACE_CTRL.field_mask(_RD, "read_done")
_RD_STATUS = EFUSE_INTERFACE_CTRL.field_mask(_RD, "read_status")
_RD_DATA_ADDR = EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_INTERFACE_READ_DATA")
_ST = "EFUSE_INTERFACE_CTRL_STATUS"
_REQ_ERR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error")
_REQ_ERR_CLEAR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error_clear")
# Shadow word of each lock register and the 32 lock-vector bits it holds.
_LOCK_WORDS = (("LOCKS", 0), ("LOCKS", 1), ("LOCKS_SPARE", 0))
# Bit 1 of each policy field is programmed; bits 2 and 3 are set by shadow writes.
_PROGRAM_BIT = 1
_UNLOCKED_SHADOW_BIT = 2
_LOCKED_SHADOW_BIT = 3


@pyuvm.test()
class sep_efuse_policy_lock_test(sep_base_test):
    """Policy-slot lock fuses are ignored; firmware-set policy locks follow their own rules."""

    async def _direct_read(self, word: int) -> tuple[bool, int]:
        """(refused, data) of OTP word ``word`` through the read interface."""
        fd = self.fd
        await fd.wr(READ_ADDR_ADDR, read_addr_word(32 * word))
        await fd.wr(READ_CTRL_ADDR, read_ctrl_word())
        for _ in range(_READ_POLLS):
            ctrl = await fd.rd(READ_CTRL_ADDR)
            if ctrl & _RD_DONE:
                break
        else:
            raise AssertionError(f"direct read of OTP word {word}: read_done never set")
        data = await fd.rd(_RD_DATA_ADDR)
        await fd.wr(READ_CTRL_ADDR, 0)
        req_err = bool(await fd.rd(STATUS_ADDR) & _REQ_ERR)
        refused = bool(ctrl & _RD_STATUS)
        if refused != req_err:
            raise AssertionError(
                f"direct read of OTP word {word}: read_status={int(refused)} "
                f"efuse_req_error={int(req_err)}"
            )
        if req_err:
            await fd.wr(STATUS_ADDR, _REQ_ERR_CLEAR)
        return refused, data & _WORD

    async def _shadow_read(self, name: str, word: int = 0) -> tuple[int, int]:
        """(response, data) of one shadow word."""
        return await self.fd.rd_graded_by_data(shadow_addr(name, word))

    async def _shadow_write(self, name: str, data: int, word: int = 0) -> int:
        """Response of a shadow write of one word."""
        return await self.fd.wr_graded_by_readback(shadow_addr(name, word), data)

    async def _set_locks(self, vector: int) -> None:
        """Write-1-to-set ``vector`` into the shadow lock registers."""
        for name, w in _LOCK_WORDS:
            bits = (vector >> (32 * (w + (2 if name == "LOCKS_SPARE" else 0)))) & _WORD
            if bits:
                assert await self._shadow_write(name, bits, w) == RESP_OKAY, f"{name}[{w}] write"

    def _expect_readable(self, chk: str, name: str, resp: int, got: int, want: int) -> None:
        assert resp == RESP_OKAY and got == want, (
            f"{chk} FAIL: {name} shadow read resp={resp} data=0x{got:08x}, want OKAY 0x{want:08x}"
        )

    async def _check_reads(self, chk: str, golden: SepEfuseImage) -> None:
        """Every policy field reads its staged word through the shadow and the direct read."""
        for f in POLICY_FIELDS:
            w = field_word(f)
            resp, got = await self._shadow_read(f)
            self._expect_readable(chk, f, resp, got, golden.words[w])
            refused, data = await self._direct_read(w)
            assert not refused and data == golden.words[w], (
                f"{chk} FAIL: {f} direct read refused={refused} data=0x{data:08x}, "
                f"want 0x{golden.words[w]:08x}"
            )

    async def _check_refused_reads(self, chk: str, name: str) -> None:
        resp, got = await self._shadow_read(name)
        assert resp == RESP_SLVERR, f"{chk} FAIL: read-locked {name} shadow read resp={resp}"
        refused, _ = await self._direct_read(field_word(name))
        assert refused, f"{chk} FAIL: read-locked {name} direct read was not refused"

    async def _check_lock_words(self, chk: str, golden: SepEfuseImage, extra: int) -> None:
        """Shadow LOCKS/LOCKS_SPARE equal the sensed fuse locks without the policy pairs,
        plus ``extra`` (firmware-set locks)."""
        want_vec = (FUSE_LOCKS & ~POLICY_LOCK_MASK) | extra
        for name, w in _LOCK_WORDS:
            vec_word = w + (2 if name == "LOCKS_SPARE" else 0)
            fuse = golden.words[field_word(name) + w]
            refused, otp = await self._direct_read(field_word(name) + w)
            assert not refused and otp == fuse, (
                f"{chk} FAIL: OTP {name}[{w}] = 0x{otp:08x}, staged 0x{fuse:08x}"
            )
            want = (want_vec >> (32 * vec_word)) & _WORD
            resp, got = await self._shadow_read(name, w)
            self._expect_readable(chk, f"{name}[{w}]", resp, got, want)

    async def run_scenario(self) -> None:
        self.fd = SepEfuseFd(self)
        img = self.select_efuse_image(lc_raw=LC_TEST_DEV, fixed=image_pins())
        for f, v in image_pins().items():
            assert img.field_int(f) == v, f"image pin {f} not staged"
        self.write_efuse_image(img)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        golden = SepEfuseImage()
        golden.words = list(img.words)

        await self._check_lock_words("CHK-POLICY-SENSE", golden, 0)
        await self._check_reads("CHK-POLICY-SENSE", golden)
        for f in FUSE_LOCKED_CONTROLS:
            await self._check_refused_reads("CHK-POLICY-SENSE", f)
        self.logger.info(
            "CHK-POLICY-SENSE PASS: policy lock fuses burned and sensed as 0; %s read-locked",
            "/".join(FUSE_LOCKED_CONTROLS),
        )

        control_read_lock = lock_vector((RUNTIME_CONTROL,), write=False, read=True)
        await self._set_locks(
            lock_vector(POLICY_FIELDS, write=False, read=True) | control_read_lock
        )
        await self._check_lock_words("CHK-POLICY-READ-LOCK", golden, control_read_lock)
        await self._check_reads("CHK-POLICY-READ-LOCK", golden)
        await self._check_refused_reads("CHK-POLICY-READ-LOCK", RUNTIME_CONTROL)
        self.logger.info("CHK-POLICY-READ-LOCK PASS: policy read locks have no effect")

        shadow = {f: golden.words[field_word(f)] for f in POLICY_FIELDS}
        for f in POLICY_FIELDS:
            addr = bit_address(f, 0, _PROGRAM_BIT)
            await self.start_seq(sep_efuse_otp_program_seq(addr))
            golden.words[field_word(f)] |= 1 << _PROGRAM_BIT
            refused, data = await self._direct_read(field_word(f))
            assert not refused and data == golden.words[field_word(f)], (
                f"CHK-POLICY-UNLOCKED FAIL: {f} OTP word 0x{data:08x} after program"
            )
            value = shadow[f] | 1 << _UNLOCKED_SHADOW_BIT
            resp = await self._shadow_write(f, value)
            _, got = await self._shadow_read(f)
            assert resp == RESP_OKAY and got == value, (
                f"CHK-POLICY-UNLOCKED FAIL: {f} shadow write resp={resp} readback 0x{got:08x}"
            )
            shadow[f] = got
        self.logger.info("CHK-POLICY-UNLOCKED PASS: each policy field programs and shadow-writes")

        write_locks = lock_vector((*POLICY_FIELDS, RUNTIME_CONTROL), write=True, read=False)
        await self._set_locks(write_locks)
        await self._check_lock_words(
            "CHK-POLICY-WRITE-LOCK", golden, control_read_lock | write_locks
        )
        for name, w in _LOCK_WORDS:
            resp = await self._shadow_write(name, 0, w)
            self.logger.info("INFO-POLICY-LOCK-CLEAR %s[%d] write 0 resp=%s", name, w, resp)
        await self._check_lock_words(
            "CHK-POLICY-LOCK-CLEAR", golden, control_read_lock | write_locks
        )
        self.logger.info("CHK-POLICY-LOCK-CLEAR PASS: a write of 0 leaves the lock words set")
        for f in POLICY_FIELDS:
            refused = sep_efuse_otp_program_seq(
                bit_address(f, 0, _PROGRAM_BIT + 3), expect_err=True
            )
            await self.start_seq(refused)
            assert refused.saw_err, f"CHK-POLICY-WRITE-LOCK FAIL: write-locked {f} programmed"
            value = shadow[f] | 1 << _LOCKED_SHADOW_BIT
            resp = await self._shadow_write(f, value)
            _, got = await self._shadow_read(f)
            if f in SHADOW_WRITABLE_LOCKED:
                ok = resp == RESP_OKAY and got == value
            else:
                ok = resp == RESP_SLVERR and got == shadow[f]
            assert ok, (
                f"CHK-POLICY-WRITE-LOCK FAIL: {f} shadow write resp={resp} readback 0x{got:08x} "
                f"(before 0x{shadow[f]:08x})"
            )
        ctl = sep_efuse_otp_program_seq(bit_address(RUNTIME_CONTROL, 0, 0), expect_err=True)
        await self.start_seq(ctl)
        assert ctl.saw_err, f"CHK-POLICY-WRITE-LOCK FAIL: write-locked {RUNTIME_CONTROL} programmed"
        resp = await self._shadow_write(RUNTIME_CONTROL, 1)
        assert resp == RESP_SLVERR, (
            f"CHK-POLICY-WRITE-LOCK FAIL: write-locked {RUNTIME_CONTROL} shadow write resp={resp}"
        )
        self.logger.info(
            "CHK-POLICY-WRITE-LOCK PASS: programs refused; shadow writes refused except %s",
            "/".join(sorted(SHADOW_WRITABLE_LOCKED)),
        )

        self.write_efuse_image(golden)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lock_words("CHK-POLICY-RESENSE", golden, 0)
        await self._check_reads("CHK-POLICY-RESENSE", golden)
        self.logger.info("CHK-POLICY-RESENSE PASS: cold reset clears the firmware-set locks")
