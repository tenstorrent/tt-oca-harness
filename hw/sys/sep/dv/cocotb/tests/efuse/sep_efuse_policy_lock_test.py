# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Lock rules of the six signing-policy slots, beside slots that keep the ordinary rules.

Contract (``hw/sys/sep/doc/otp_fuse_controller.adoc``, Shadow Register and JTAG Access
Control; ``hw/sys/sep/doc/lifecycle_controller.adoc``, Policy Fuse Updates; the
``LOCKS`` and ``LOCKS_SPARE`` field descriptions in
``hw/sys/sep/regs/blocks/sep_efuse_map/sep_efuse_map.rdl``): the lock pair of
``PUBK_REVOKE``, ``REQUIRED_SIGNERS``, ``REQUIRED_ALGS``, ``SIGNATURE_REVOKE``,
``VERIFIER_REVOKE`` and ``VERIFIER_VERSION`` ignores its fuse. Sensing loads both bits
as 0. The read-lock bit is reserved, reads 0 after a write of 1 and never blocks a read.
The write-lock bit is set only by firmware, a write of 0 does not clear it, and the next
cold reset does. A set write lock refuses a program of its field, and a shadow write of
every policy field other than ``REQUIRED_SIGNERS`` and ``REQUIRED_ALGS``. Every other
slot keeps its sensed locks.

no_cpu, real fuse sense. The t=0 image and every drawn cell come from
``plan_policy_lock`` (``env/sep_efuse_plan.py``): eleven of the twelve policy lock fuses
burned, the fuse write lock of one control slot and the fuse read lock of another, both
neighbours of a policy slot, and a drawn value in each policy field. Each shadow write of
``REQUIRED_SIGNERS`` or ``REQUIRED_ALGS`` sets a zero bit and clears a bit that is 1, so
the expected word (``shadow_sw_written``, from the RDL) shows the plain write of
``REQUIRED_SIGNERS`` (the cleared bit reads 0) apart from the write-one-to-set of
``REQUIRED_ALGS`` (it reads 1).

  CTRL-POLICY-FUSE-BURNED   direct reads of the three OTP lock words return the staged
                            words, so the burned policy lock fuses are in the array.
  CHK-POLICY-SENSE-ZERO     the shadow lock words read the staged words with the twelve
                            policy lock bits at 0.
  CHK-POLICY-SENSE-CTL      the same reads hold the fuse locks of the two control slots.
  CHK-POLICY-READABLE       each word of each policy field reads its value through the
                            shadow (OKAY) and the read interface (accepted).
  CHK-POLICY-CTL-RLOCK      the read-locked control refuses the shadow read (SLVERR,
                            ``0xBADCAB1E``) and the read-interface request.
  CHK-POLICY-CTL-WLOCK      the write-locked control refuses the program, which leaves
                            its OTP word and its shadow word, and the shadow write, which
                            leaves its shadow.
  CHK-POLICY-REQ-ERR-CLEAR  after each refused request the write-one clear returns
                            ``efuse_req_error`` to 0; before each request it reads 0.
  CHK-POLICY-FUSE-PROG      a program of the unburned policy lock fuse is accepted and
                            lands in the OTP word, and the shadow lock bit stays 0.
  CHK-POLICY-OPEN-PROG      with no write lock set, a program of each policy field is
                            accepted, lands exactly its bit in the OTP word and leaves the
                            shadow word.
  CHK-POLICY-OPEN-SHADOW    with no write lock set, a shadow write of each policy field
                            lands with its RDL write rule.
  CTRL-POLICY-JTAG-OPEN     with no write lock set, a JTAG shadow write of the drawn
                            non-exempt policy field lands.
  CTRL-POLICY-RT-OPEN       each reach-slot field reads OKAY before its runtime read lock.
  CHK-POLICY-RLOCK-TIED     after a write of 1 to the six policy read-lock bits, the lock
                            words read them 0.
  CTRL-POLICY-RLOCK-REACH   the reach-slot read-lock bit in the same write reads 1.
  CHK-POLICY-RLOCK-NOEFFECT every policy field still reads through both paths, and again in
                            the interrupt window of its second frontdoor read.
  CHK-POLICY-RLOCK-CTL      each reach-slot field now refuses the shadow read.
  CTRL-POLICY-JTAG-RLOCK-REACH each reach-slot field refuses the JTAG shadow read too.
  CHK-POLICY-JTAG-READ      after that write every policy word reads its value through JTAG
                            (OKAY), in TEST_DEV.
  CHK-POLICY-WLOCK-SET      the six write locks are set one at a time, in a drawn order; each
                            write of one policy write-lock bit adds that bit and no other to
                            the three lock words.
  CHK-POLICY-WLOCK-INDEP    after each of these writes the field just locked refuses a
                            program, which leaves its OTP word and its shadow word (and, for
                            a non-exempt field, a shadow write), and the next field of the
                            order still takes both. A second walk after the
                            resense takes the reverse order, so each ordered pair of policy
                            slots is seen with the first locked and the second open.
  CHK-POLICY-WLOCK-NEIGHBOUR with all six write locks set, each non-policy neighbour of a
                            policy slot (7, 9, 20, 23, 31, 33, 40) takes a program and a
                            shadow write. The write-locked control is closed by its own
                            fuse and is not probed; the read-locked control takes the
                            program only.
  CHK-POLICY-WLOCK-CTL      with all six write locks set, the two control slots still refuse.
  CHK-POLICY-WLOCK-STICKY   a write of 0 to them leaves them 1.
  CTRL-POLICY-CLEAR-REACH   the reach-slot write-lock bit in that write reads 1.
  CHK-POLICY-WLOCK-PROG     each policy field refuses a program and its OTP word and its
                            shadow word stay.
  CHK-POLICY-WLOCK-SHADOW   the four non-exempt fields refuse a shadow write (SLVERR,
                            shadow unchanged); ``REQUIRED_SIGNERS`` takes the written
                            word and ``REQUIRED_ALGS`` the OR.
  CHK-POLICY-JTAG-WLOCK-SHADOW the same rule for JTAG shadow writes in TEST_DEV, where
                            JTAG reaches the shadows: the drawn non-exempt field refuses
                            (SLVERR, shadow unchanged); ``REQUIRED_SIGNERS`` takes the
                            written word and ``REQUIRED_ALGS`` the OR.
  CTRL-POLICY-JTAG-PROG-OPEN with no write lock set, a program of the drawn field whose
                            address and go writes come from JTAG lands.
  CHK-POLICY-JTAG-WLOCK-PROG the same program of another bit is refused under the lock, and the
                            OTP word and the shadow word stay.
  CHK-POLICY-IRQ            the locked-field interrupt (PIC source 34) is high for exactly one
                            clock at each refused policy shadow write, from the frontdoor and
                            from JTAG, and stays low at each open write, each exempt write
                            under the lock and each policy read after the read-lock write.
                            Each window ends ``_IRQ_TAIL`` clocks after the response.
  CHK-POLICY-IRQ-TOTAL      over the whole run the interrupt rises once, for one clock, per
                            shadow access that the leaf expects a lock to refuse, so a pulse
                            outside every window counts too.
  CTRL-POLICY-IRQ-REACH     one pulse at each refused read of a reach-slot field.
  CHK-POLICY-RESENSE-LOCKS  after a cold reset the lock words read the OTP words with
                            the policy lock bits at 0, so the runtime locks are gone.
  CHK-POLICY-RESENSE-FIELDS each policy field reads its OTP value.
  CHK-POLICY-RESENSE-OPEN   the reach-slot fields read again, a policy program lands and
                            a non-exempt policy shadow write lands.
  CHK-POLICY-RESENSE-CTL    the control slots still refuse.
  CHK-POLICY-WR-RESP        each frontdoor shadow write that the locks allow answers
                            OKAY: every policy field with its write lock clear,
                            ``REQUIRED_SIGNERS`` and ``REQUIRED_ALGS`` under theirs,
                            and each open neighbour slot under the policy locks.
  CHK-POLICY-JTAG-WR-RESP   the same for each JTAG shadow write that the locks allow.
  CHK-POLICY-LOCKS-WR-RESP  each write of a lock word answers OKAY: ``LOCKS`` and
                            ``LOCKS_SPARE`` have no lock slot. That includes the write
                            of 1 to the reserved read-lock bits and the write of 0 over
                            set bits.

The three response checks compare the raw code, so EXOKAY fails.
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_bit_watch import BitMark, SepBitWatch
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_efuse_field_map import POLICY_LOCK_MASK, POLICY_READ_LOCK_MASK
from env.sep_efuse_image import SepEfuseImage
from env.sep_efuse_plan import (
    LOCK_SLOT_FIELD,
    POLICY_FIELDS,
    POLICY_SHADOW_WRITABLE,
    SECRET_FIELDS,
    SLOT_OF_FIELD,
    T_POLICY_LOCK,
    WORD_BITS,
    WORD_MASK,
    field_n_words,
    field_offset,
    field_word,
    plan,
    policy_cell_mask,
    read_lock_bit,
    shadow_addr,
    shadow_sw_written,
    write_lock_bit,
)
from env.sep_efuse_test_lib import SepEfuseFd
from env.sep_fabric_common import RESP_OKAY, RESP_SLVERR
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_ef_hold_pass,
    set_ef_hold_tag,
)
from env.sep_locked_field_irq import DENY_DATA_MARKER, IRQ_LOCKED_FIELD
from sep_base_test import sep_base_test
from seq_lib.sep_efuse_lock_req_seq import sep_efuse_lock_req_seq

TEST = T_POLICY_LOCK
_SENSE_CYCLES = 20_000
_PASS_HOLD = 2  # clocks a step tag stays on the FCOV pass label
# Clocks sampled after the response of an access whose interrupt is graded, and after the
# last access of the leaf. Bench windows: no specification text states a latency.
_IRQ_TAIL = 4
_IRQ_END = 200
# Lock-vector word k is shadow (register, word) _LOCK_REGS[k].
_LOCK_REGS = (("LOCKS", 0), ("LOCKS", 1), ("LOCKS_SPARE", 0))
_POLICY_WRITE_LOCK_MASK = POLICY_LOCK_MASK & ~POLICY_READ_LOCK_MASK


def _vword(vec: int, k: int) -> int:
    return (vec >> (WORD_BITS * k)) & WORD_MASK


def _h(v: int | None) -> str:
    return "none" if v is None else f"0x{v:08x}"


def _hf(field: str, v: int | None) -> str:
    """``_h``, or a digest for a word of a secret field."""
    return f"sha256:{word_digest(v)}" if field in SECRET_FIELDS and v is not None else _h(v)


@pyuvm.test()
class sep_efuse_policy_lock_test(sep_base_test):
    """Policy-slot lock fuses are ignored; firmware-set policy locks follow their own rules."""

    required_evidence = (
        "CHK-POLICY-SENSE-ZERO",
        "CHK-POLICY-SENSE-CTL",
        "CHK-POLICY-READABLE",
        "CHK-POLICY-CTL-RLOCK",
        "CHK-POLICY-CTL-WLOCK",
        "CHK-POLICY-REQ-ERR-CLEAR",
        "CHK-POLICY-FUSE-PROG",
        "CHK-POLICY-OPEN-PROG",
        "CHK-POLICY-OPEN-SHADOW",
        "CHK-POLICY-RLOCK-TIED",
        "CHK-POLICY-RLOCK-NOEFFECT",
        "CHK-POLICY-RLOCK-CTL",
        "CHK-POLICY-JTAG-READ",
        "CHK-POLICY-WLOCK-SET",
        "CHK-POLICY-WLOCK-INDEP",
        "CHK-POLICY-WLOCK-NEIGHBOUR",
        "CHK-POLICY-WLOCK-CTL",
        "CHK-POLICY-WLOCK-STICKY",
        "CHK-POLICY-WLOCK-PROG",
        "CHK-POLICY-WLOCK-SHADOW",
        "CHK-POLICY-JTAG-WLOCK-SHADOW",
        "CHK-POLICY-JTAG-WLOCK-PROG",
        "CHK-POLICY-IRQ",
        "CHK-POLICY-IRQ-TOTAL",
        "CHK-POLICY-RESENSE-LOCKS",
        "CHK-POLICY-RESENSE-FIELDS",
        "CHK-POLICY-RESENSE-OPEN",
        "CHK-POLICY-RESENSE-CTL",
        "CHK-POLICY-WR-RESP",
        "CHK-POLICY-JTAG-WR-RESP",
        "CHK-POLICY-LOCKS-WR-RESP",
    )

    # -- requests ------------------------------------------------------------

    async def _jtag_wr(self, addr: int, data: int) -> int:
        """One JTAG AXI-Lite write; returns its response code."""
        resp, _ = await self.jtag_axil_op(write=True, addr=addr, wdata=data)
        return resp

    async def _req(self, kind: str, bit_addr: int, jtag: bool = False) -> sep_efuse_lock_req_seq:
        seq = sep_efuse_lock_req_seq(kind, bit_addr, wr=self._jtag_wr if jtag else None)
        await self.start_seq(seq)
        return seq

    def _req_fields(self, r: sep_efuse_lock_req_seq) -> dict[str, Any]:
        return {
            "kind": r.kind,
            "bit_addr": r.bit_addr,
            "addr_rb": r.addr_rb,
            "pre_req_err": r.pre_req_err,
            "pre_done": r.pre_done,
            "busy_seen": r.busy_seen,
            "fresh": r.fresh,
            "done": r.done,
            "status": r.status,
            "req_err": r.req_err,
            "clr_req_err": "na" if r.clr_req_err is None else r.clr_req_err,
        }

    def _grade_clear(self, r: sep_efuse_lock_req_seq, where: str) -> None:
        """CHK-POLICY-REQ-ERR-CLEAR: fresh flag before the go, cleared after a set flag."""
        self.chk.ok(
            "POLICY-REQ-ERR-CLEAR",
            r.pre_req_err == 0 and (r.req_err == 0 or r.clr_req_err == 0),
            where=where,
            **self._req_fields(r),
        )

    @staticmethod
    def _rd_fields(rd: sep_efuse_lock_req_seq) -> dict[str, Any]:
        """Freshness fields of the read that checks a program's OTP word."""
        return {
            "rd_addr_rb": rd.addr_rb,
            "rd_pre_done": rd.pre_done,
            "rd_busy_seen": rd.busy_seen,
            "rd_fresh": rd.fresh,
        }

    # A lost go exits the poll on the done and status of the previous request, so a
    # verdict needs ``fresh``: the status comes from this go. ``addr_rb`` shows that the go
    # targets the requested bit: a refusal at another locked bit looks the same.
    def _sent(self, r: sep_efuse_lock_req_seq) -> bool:
        return r.pre_req_err == 0 and r.addr_rb == r.bit_addr and r.fresh == 1

    def _accepted(self, r: sep_efuse_lock_req_seq) -> bool:
        return self._sent(r) and r.status == 0 and r.req_err == 0

    def _refused(self, r: sep_efuse_lock_req_seq) -> bool:
        return self._sent(r) and r.status == 1 and r.req_err == 1

    async def _direct(self, word: int, where: str) -> sep_efuse_lock_req_seq:
        r = await self._req("read", WORD_BITS * word)
        self._grade_clear(r, where)
        return r

    async def _program(
        self, bit_addr: int, where: str, jtag: bool = False
    ) -> sep_efuse_lock_req_seq:
        r = await self._req("program", bit_addr, jtag)
        if jtag:
            addr_resp, go_resp = r.wr_resps
            self.chk.info(
                "POLICY-JTAG-PROG-WR-RESP",
                where=where,
                bit_addr=bit_addr,
                addr_resp=addr_resp,
                go_resp=go_resp,
            )
        self._grade_clear(r, where)
        return r

    # -- shadow accesses -----------------------------------------------------

    async def _srd(self, name: str, word: int = 0) -> tuple[int, int]:
        return await self.fd.rd_graded_by_data(shadow_addr(name, word))

    async def _swr(self, name: str, data: int, word: int = 0) -> int:
        return await self.fd.wr_graded_by_readback(shadow_addr(name, word), data)

    def _otp_idx(self, name: str, word: int = 0) -> int:
        return field_word(name) + word

    async def _irq_since(self, mark: BitMark) -> tuple[int, int]:
        """(high clocks, rises) of the locked-field interrupt since ``mark``."""
        await ClockCycles(cocotb.top.clk_i, _IRQ_TAIL)
        return self.irq.high_clocks_since(mark), self.irq.rises_since(mark)

    def _grade_irq(self, irq: tuple[int, int], blocked: bool, access: str, **fields: Any) -> None:
        """CHK-POLICY-IRQ: a one-clock pulse for a blocked access, no pulse for any other."""
        want = int(blocked)
        self.chk.ok(
            "POLICY-IRQ",
            irq == (want, want),
            access=access,
            blocked=blocked,
            **fields,
            high_clocks=irq[0],
            rises=irq[1],
            want=want,
        )

    async def _grade_irq_total(self, start: BitMark) -> None:
        """CHK-POLICY-IRQ-TOTAL: one one-clock pulse per refused shadow access of the run."""
        await ClockCycles(cocotb.top.clk_i, _IRQ_END)
        high, rises = self.irq.high_clocks_since(start), self.irq.rises_since(start)
        want = self.refused_accesses
        self.chk.ok(
            "POLICY-IRQ-TOTAL",
            want > 0 and (high, rises) == (want, want),
            high_clocks=high,
            rises=rises,
            refused_accesses=want,
        )

    async def _lock_words(self) -> list[tuple[int, int]]:
        return [await self._srd(reg, w) for reg, w in _LOCK_REGS]

    # -- scenario ------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        p = plan(TEST, seed)
        for line in p.log_lines():
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        self.fd = SepEfuseFd(self)
        self.leg = p.leg
        self.otp = list(p.image.words)
        self.shadow = [p.image.shadow_word(i) for i in range(len(self.otp))]
        self.write_efuse_image(p.image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_SENSE_CYCLES)
        self.irq = SepBitWatch(
            cocotb.top.sep_internal_interrupts_probe_o, {"locked_field": IRQ_LOCKED_FIELD}
        ).start()
        irq_start = self.irq.mark()
        self.refused_accesses = 0  # shadow accesses that a lock refuses, by the golden

        await self._sense_step()
        await self._open_step()
        await self._read_lock_step()
        await self._write_lock_step()
        await self._neighbour_step()
        await self._locked_step()
        await self._resense_step()
        await self._grade_irq_total(irq_start)
        await self.irq.stop()
        self.chk.finish()

    async def _sense_step(self) -> None:
        leg, chk = self.leg, self.chk
        staged = [self.otp[self._otp_idx(reg, w)] for reg, w in _LOCK_REGS]
        vec = sum(v << (WORD_BITS * k) for k, v in enumerate(staged))
        burned = vec & POLICY_LOCK_MASK
        for k, (reg, w) in enumerate(_LOCK_REGS):
            r = await self._direct(self._otp_idx(reg, w), "sense")
            chk.ctrl(
                "POLICY-FUSE-BURNED",
                self._accepted(r) and r.data == staged[k],
                reg=reg,
                word=w,
                otp=_h(r.data),
                staged=_h(staged[k]),
                policy_fuse_bits=_h(_vword(burned, k)),
                **self._req_fields(r),
            )
        ctl_bits = (1 << write_lock_bit(leg["ctl_w"])) | (1 << read_lock_bit(leg["ctl_r"]))
        for k, (resp, got) in enumerate(await self._lock_words()):
            reg, w = _LOCK_REGS[k]
            want = staged[k] & ~_vword(POLICY_LOCK_MASK, k)
            chk.ok(
                "POLICY-SENSE-ZERO",
                resp == RESP_OKAY and got == want,
                reg=reg,
                word=w,
                resp=resp,
                got=_h(got),
                want=_h(want),
                policy_bits=_h(got & _vword(POLICY_LOCK_MASK, k)),
            )
            cbits = _vword(ctl_bits, k)
            if cbits:
                chk.ok(
                    "POLICY-SENSE-CTL",
                    resp == RESP_OKAY and got & cbits == cbits,
                    reg=reg,
                    word=w,
                    got=_h(got),
                    ctl_bits=_h(cbits),
                    ctl_w=leg["ctl_w"],
                    ctl_r=leg["ctl_r"],
                )
        await self._check_readable("POLICY-READABLE", "sense")
        await self._check_ctl("POLICY-CTL-RLOCK", "POLICY-CTL-WLOCK", "sense")

    async def _check_readable(self, name: str, where: str) -> None:
        """Every word of every policy field reads its golden through both paths."""
        for f in POLICY_FIELDS:
            for w in range(field_n_words(f)):
                i = self._otp_idx(f, w)
                resp, got = await self._srd(f, w)
                r = await self._direct(i, where)
                self.chk.ok(
                    name,
                    resp == RESP_OKAY
                    and got == self.shadow[i]
                    and self._accepted(r)
                    and r.data == self.otp[i],
                    where=where,
                    field=f,
                    word=w,
                    shadow_resp=resp,
                    shadow=_h(got),
                    shadow_want=_h(self.shadow[i]),
                    otp=_h(r.data),
                    otp_want=_h(self.otp[i]),
                    **self._req_fields(r),
                )

    async def _check_ctl(self, rname: str, wname: str, where: str) -> None:
        """The fuse-locked controls refuse: read lock on ``ctl_r``, write lock on ``ctl_w``."""
        leg, chk = self.leg, self.chk
        fr = LOCK_SLOT_FIELD[leg["ctl_r"]]
        self.refused_accesses += 2  # this read and the write of ``fw`` below
        resp, got = await self._srd(fr)
        r = await self._direct(self._otp_idx(fr), where)
        chk.ok(
            rname,
            resp == RESP_SLVERR and got == DENY_DATA_MARKER and self._refused(r),
            where=where,
            field=fr,
            shadow_resp=resp,
            shadow=_h(got),
            **self._req_fields(r),
        )
        fw = LOCK_SLOT_FIELD[leg["ctl_w"]]
        cp, cs = leg["ctl_cells"]["prog"], leg["ctl_cells"]["sw"]
        i = self._otp_idx(fw, cp["word"])
        r = await self._program(cp["addr"], where)
        rd = await self._direct(i, where)
        presp, pgot = await self._srd(fw, cp["word"])
        j = self._otp_idx(fw, cs["word"])
        wresp = await self._swr(fw, self.shadow[j] | 1 << cs["bit"], cs["word"])
        sresp, sgot = await self._srd(fw, cs["word"])
        chk.ok(
            wname,
            self._refused(r)
            and self._accepted(rd)
            and rd.data == self.otp[i]
            and presp == RESP_OKAY
            and pgot == self.shadow[i]
            and wresp == RESP_SLVERR
            and sresp == RESP_OKAY
            and sgot == self.shadow[j],
            where=where,
            field=fw,
            prog_bit=cp["addr"],
            otp=_h(rd.data),
            otp_want=_h(self.otp[i]),
            prog_shadow_resp=presp,
            prog_shadow=_h(pgot),
            prog_shadow_want=_h(self.shadow[i]),
            wr_resp=wresp,
            shadow=_h(sgot),
            shadow_want=_h(self.shadow[j]),
            **self._req_fields(r),
            **self._rd_fields(rd),
        )

    async def _prog_lands(
        self, name: str, field: str, rec: dict, where: str, jtag: bool = False
    ) -> None:
        """A program of ``rec`` is accepted, its OTP word gains exactly that bit and its shadow
        word stays: a program does not change the shadow until the next sense."""
        i = self._otp_idx(field, rec["word"])
        want = self.otp[i] | 1 << rec["bit"]
        r = await self._program(rec["addr"], where, jtag)
        rd = await self._direct(i, where)
        sresp, sgot = await self._srd(field, rec["word"])
        (self.chk.ctrl if jtag else self.chk.ok)(
            name,
            self._accepted(r)
            and self._accepted(rd)
            and rd.data == want
            and want != self.otp[i]
            and sresp == RESP_OKAY
            and sgot == self.shadow[i],
            where=where,
            field=field,
            otp=_hf(field, rd.data),
            want=_hf(field, want),
            shadow_resp=sresp,
            shadow=_hf(field, sgot),
            shadow_want=_hf(field, self.shadow[i]),
            **self._req_fields(r),
            **self._rd_fields(rd),
        )
        self.otp[i] = want

    async def _prog_refused(
        self, name: str, field: str, rec: dict, where: str, jtag: bool = False
    ) -> None:
        """A program of ``rec`` is refused, and its OTP word and its shadow word stay: only a
        sense loads the shadow from the fuses (``lifecycle_controller.adoc:1671-1672``)."""
        i = self._otp_idx(field, rec["word"])
        r = await self._program(rec["addr"], where, jtag)
        rd = await self._direct(i, where)
        sresp, sgot = await self._srd(field, rec["word"])
        self.chk.ok(
            name,
            self._refused(r)
            and self._accepted(rd)
            and rd.data == self.otp[i]
            and sresp == RESP_OKAY
            and sgot == self.shadow[i],
            where=where,
            field=field,
            otp=_h(rd.data),
            otp_want=_h(self.otp[i]),
            shadow_resp=sresp,
            shadow=_h(sgot),
            shadow_want=_h(self.shadow[i]),
            **self._req_fields(r),
            **self._rd_fields(rd),
        )

    def _wdata(self, field: str, rec: dict, old: int) -> tuple[int, int | None]:
        """Write data of a shadow write: ``old`` with ``rec``'s bit added. For
        ``REQUIRED_SIGNERS`` and ``REQUIRED_ALGS`` the data also clears the lowest cell bit
        that is 1 in ``old``, so a plain write (bit reads 0) and a write-one-to-set (bit
        reads 1) give different words. Returns (data, cleared bit or None)."""
        data = old | 1 << rec["bit"]
        if field not in POLICY_SHADOW_WRITABLE:
            return data, None
        ones = old & policy_cell_mask(field, rec["word"]) & ~(1 << rec["bit"])
        if not ones:
            raise RuntimeError(f"{field} word {rec['word']}: no 1 cell bit to clear")
        clr = (ones & -ones).bit_length() - 1
        return data & ~(1 << clr), clr

    async def _shadow_write(
        self, field: str, rec: dict, jtag: bool = False
    ) -> tuple[int, int, int, int, int, int | None]:
        """Shadow write, through the frontdoor or JTAG, of ``_wdata``, then a frontdoor
        read: (resp, readback resp, got, old, data, cleared bit). The locked-field interrupt
        of the write is kept in ``self.wr_irq``."""
        i = self._otp_idx(field, rec["word"])
        old = self.shadow[i]
        data, clr = self._wdata(field, rec, old)
        mark = self.irq.mark()
        if jtag:
            resp = await self._jtag_wr(shadow_addr(field, rec["word"]), data)
        else:
            resp = await self._swr(field, data, rec["word"])
        self.wr_irq = await self._irq_since(mark)
        sresp, got = await self._srd(field, rec["word"])
        return resp, sresp, got, old, data, clr

    @staticmethod
    def _written(field: str, rec: dict, old: int, data: int) -> int:
        off = field_offset(field) + 4 * rec["word"]
        return shadow_sw_written(off, old, data)

    def _grade_wr_resp(self, field: str, resp: int, where: str, jtag: bool) -> None:
        """An allowed shadow write answers OKAY; only a lock-blocked one answers SLVERR
        (``otp_fuse_controller.adoc:117-120``, ``:132-138``)."""
        self.chk.ok(
            "POLICY-JTAG-WR-RESP" if jtag else "POLICY-WR-RESP",
            resp == RESP_OKAY,
            where=where,
            field=field,
            resp=resp,
            exp_resp=RESP_OKAY,
        )

    async def _shadow_lands(
        self, name: str, field: str, rec: dict, where: str, jtag: bool = False
    ) -> None:
        resp, sresp, got, old, data, clr = await self._shadow_write(field, rec, jtag)
        want = self._written(field, rec, old, data)
        (self.chk.ctrl if jtag else self.chk.ok)(
            name,
            sresp == RESP_OKAY and got == want and want != old,
            where=where,
            field=field,
            word=rec["word"],
            bit=rec["bit"],
            clr_bit="none" if clr is None else clr,
            data=_hf(field, data),
            old=_hf(field, old),
            got=_hf(field, got),
            want=_hf(field, want),
        )
        self._grade_wr_resp(field, resp, where, jtag)
        access = "jtag_write" if jtag else "write"
        self._grade_irq(self.wr_irq, False, access, where=where, field=field)
        self.shadow[self._otp_idx(field, rec["word"])] = got

    async def _open_step(self) -> None:
        leg, chk = self.leg, self.chk
        fr = leg["fresh"]
        k = fr["vec_bit"] // WORD_BITS
        reg, w = _LOCK_REGS[k]
        i = self._otp_idx(reg, w)
        want = self.otp[i] | 1 << fr["bit"]
        r = await self._program(fr["addr"], "open")
        rd = await self._direct(i, "open")
        resp, got = await self._srd(reg, w)
        chk.ok(
            "POLICY-FUSE-PROG",
            self._accepted(r)
            and self._accepted(rd)
            and rd.data == want
            and resp == RESP_OKAY
            and got == self.shadow[i]
            and not (got >> fr["bit"]) & 1,
            reg=reg,
            word=w,
            bit=fr["bit"],
            otp=_h(rd.data),
            otp_want=_h(want),
            shadow=_h(got),
            shadow_want=_h(self.shadow[i]),
            **self._req_fields(r),
            **self._rd_fields(rd),
        )
        self.otp[i] = want
        for f, cell in leg["cells"].items():
            await self._prog_lands("POLICY-OPEN-PROG", f, cell["prog_a"], "open")
            await self._shadow_lands("POLICY-OPEN-SHADOW", f, cell["sw_a"], "open")
        jt = self.leg["jtag"]
        await self._shadow_lands("POLICY-JTAG-OPEN", jt["field"], jt["open"], "open", jtag=True)
        jp = self.leg["jtag_prog"]
        await self._prog_lands("POLICY-JTAG-PROG-OPEN", jp["field"], jp["open"], "open", jtag=True)

    async def _write_lock_word(self, k: int, bits: int, where: str) -> None:
        """Write lock word ``k`` with its part of ``bits`` and grade the write response."""
        reg, w = _LOCK_REGS[k]
        data = _vword(bits, k)
        resp = await self._swr(reg, data, w)
        self.chk.ok(
            "POLICY-LOCKS-WR-RESP",
            resp == RESP_OKAY,
            where=where,
            reg=reg,
            word=w,
            data=_h(data),
            resp=resp,
            exp_resp=RESP_OKAY,
        )

    async def _write_lock_words(self, bits: int, where: str) -> list[tuple[int, int]]:
        """Write each lock word with its part of ``bits``; return (readback resp, got) per
        word."""
        out = []
        for k, (reg, w) in enumerate(_LOCK_REGS):
            await self._write_lock_word(k, bits, where)
            sresp, got = await self._srd(reg, w)
            out.append((sresp, got))
            self.shadow[self._otp_idx(reg, w)] = got
        return out

    def _rt_bits(self, read: bool) -> int:
        lock = read_lock_bit if read else write_lock_bit
        return sum(1 << lock(s) for s in self.leg["rt"])

    async def _read_lock_step(self) -> None:
        leg, chk = self.leg, self.chk
        for s in leg["rt"]:
            f = LOCK_SLOT_FIELD[s]
            resp, got = await self._srd(f)
            want = self.shadow[self._otp_idx(f)]
            chk.ctrl(
                "POLICY-RT-OPEN",
                resp == RESP_OKAY and got == want,
                slot=s,
                field=f,
                resp=resp,
                got=_h(got),
            )
        before = [self.shadow[self._otp_idx(reg, w)] for reg, w in _LOCK_REGS]
        rt = self._rt_bits(read=True)
        res = await self._write_lock_words(POLICY_READ_LOCK_MASK | rt, "read_lock")
        for k, (sresp, got) in enumerate(res):
            reg, w = _LOCK_REGS[k]
            want = before[k] | _vword(rt, k)
            chk.ok(
                "POLICY-RLOCK-TIED",
                sresp == RESP_OKAY and got & _vword(POLICY_READ_LOCK_MASK, k) == 0 and got == want,
                reg=reg,
                word=w,
                got=_h(got),
                want=_h(want),
                policy_read_bits=_h(got & _vword(POLICY_READ_LOCK_MASK, k)),
            )
            chk.ctrl(
                "POLICY-RLOCK-REACH",
                got & _vword(rt, k) == _vword(rt, k),
                reg=reg,
                word=w,
                rt_bit=_h(_vword(rt, k)),
                got=_h(got),
            )
        await self._check_readable("POLICY-RLOCK-NOEFFECT", "read_lock")
        for s in leg["rt"]:
            f = LOCK_SLOT_FIELD[s]
            self.refused_accesses += 2  # the frontdoor and the JTAG read
            mark = self.irq.mark()
            resp, got = await self._srd(f)
            irq = await self._irq_since(mark)
            chk.ok(
                "POLICY-RLOCK-CTL",
                resp == RESP_SLVERR and got == DENY_DATA_MARKER,
                slot=s,
                field=f,
                resp=resp,
                got=_h(got),
            )
            jresp, jgot, jirq = await self._jtag_read(f)
            chk.ctrl(
                "POLICY-JTAG-RLOCK-REACH",
                jresp == RESP_SLVERR and jgot == DENY_DATA_MARKER,
                slot=s,
                field=f,
                resp=jresp,
                got=_h(jgot),
            )
            for access, (high, rises) in (("read", irq), ("jtag_read", jirq)):
                chk.ctrl(
                    "POLICY-IRQ-REACH",
                    (high, rises) == (1, 1),
                    access=access,
                    slot=s,
                    field=f,
                    high_clocks=high,
                    rises=rises,
                )
        await self._policy_reads_after_read_lock()

    async def _jtag_read(self, field: str, word: int = 0) -> tuple[int, int, tuple[int, int]]:
        """JTAG shadow read: (resp, data, interrupt of the read)."""
        mark = self.irq.mark()
        resp, got = await self.jtag_axil_op(write=False, addr=shadow_addr(field, word))
        return resp, got & WORD_MASK, await self._irq_since(mark)

    async def _policy_reads_after_read_lock(self) -> None:
        """Every policy word through JTAG, and the interrupt of its frontdoor and JTAG read."""
        for f in POLICY_FIELDS:
            for w in range(field_n_words(f)):
                want = self.shadow[self._otp_idx(f, w)]
                resp, got, jirq = await self._jtag_read(f, w)
                self.chk.ok(
                    "POLICY-JTAG-READ",
                    resp == RESP_OKAY and got == want,
                    field=f,
                    word=w,
                    resp=resp,
                    got=_h(got),
                    want=_h(want),
                )
                mark = self.irq.mark()
                fresp, fgot = await self._srd(f, w)
                irq = await self._irq_since(mark)
                self.chk.ok(
                    "POLICY-RLOCK-NOEFFECT",
                    fresp == RESP_OKAY and fgot == want,
                    where="irq_window",
                    field=f,
                    word=w,
                    shadow_resp=fresp,
                    shadow=_h(fgot),
                    shadow_want=_h(want),
                )
                self._grade_irq(irq, False, "read", where="read_lock", field=f, word=w)
                self._grade_irq(jirq, False, "jtag_read", where="read_lock", field=f, word=w)

    async def _set_write_lock(self, field: str, where: str) -> None:
        """Write the write-lock bit of ``field`` alone; the lock words gain only that bit."""
        bit = write_lock_bit(SLOT_OF_FIELD[field])
        k = bit // WORD_BITS
        await self._write_lock_word(k, 1 << bit, where)
        for n, (sresp, got) in enumerate(await self._lock_words()):
            reg, w = _LOCK_REGS[n]
            i = self._otp_idx(reg, w)
            old = self.shadow[i]
            want = old | _vword(1 << bit, n)
            self.chk.ok(
                "POLICY-WLOCK-SET",
                sresp == RESP_OKAY and got == want and (n != k or want != old),
                where=where,
                field=field,
                reg=reg,
                word=w,
                old=_h(old),
                got=_h(got),
                want=_h(want),
            )
            self.shadow[i] = got

    async def _lock_walk(self, walk: dict, where: str) -> None:
        """Set the six policy write locks one at a time. After each, the field just locked
        refuses, and the next field of the order, still open, takes a program and a shadow
        write."""
        name = "POLICY-WLOCK-INDEP"
        order = walk["order"]
        for n, f in enumerate(order):
            await self._set_write_lock(f, where)
            cell = self.leg["cells"][f]
            await self._prog_refused(name, f, cell["prog_b"], where)
            if f not in POLICY_SHADOW_WRITABLE:
                await self._locked_shadow(f, cell["sw_b"], where, name=name)
            for nxt in order[n + 1 : n + 2]:
                await self._prog_lands(name, nxt, walk["bits"][nxt], where)
                await self._shadow_lands(name, nxt, walk["bits"][nxt], where)

    async def _write_lock_step(self) -> None:
        chk = self.chk
        await self._lock_walk(self.leg["walks"][0], "walk")
        before = [self.shadow[self._otp_idx(reg, w)] for reg, w in _LOCK_REGS]
        # The zero write carries 1 only at the reach-slot write lock, so a landed write
        # shows on that bit while the policy write-lock bits receive 0.
        rt = self._rt_bits(read=False)
        res = await self._write_lock_words(rt, "zero_write")
        for k, (sresp, got) in enumerate(res):
            reg, w = _LOCK_REGS[k]
            wbits = _vword(_POLICY_WRITE_LOCK_MASK, k)
            want = before[k] | _vword(rt, k)
            chk.ctrl(
                "POLICY-CLEAR-REACH",
                got & _vword(rt, k) == _vword(rt, k),
                reg=reg,
                word=w,
                rt_bit=_h(_vword(rt, k)),
                got=_h(got),
            )
            chk.ok(
                "POLICY-WLOCK-STICKY",
                sresp == RESP_OKAY and got == want and got & wbits == wbits,
                reg=reg,
                word=w,
                got=_h(got),
                want=_h(want),
            )

    async def _neighbour_step(self) -> None:
        """With all six policy write locks set, the slots beside the policy slots keep their
        own rules: the open ones take accesses and the fuse-locked controls refuse."""
        name = "POLICY-WLOCK-NEIGHBOUR"
        for s, cell in self.leg["neighbours"].items():
            f = LOCK_SLOT_FIELD[s]
            if s != self.leg["ctl_r"]:
                await self._prog_lands(name, f, cell["prog"], "locked")
                await self._shadow_lands(name, f, cell["sw"], "locked")
                continue
            # The read lock of this slot closes both readbacks. The compare after the
            # resense shows that the programmed bit landed.
            r = await self._program(cell["prog"]["addr"], "locked")
            self.chk.ok(
                name,
                self._accepted(r),
                where="locked",
                field=f,
                otp="read_locked",
                **self._req_fields(r),
            )
            self.otp[self._otp_idx(f, cell["prog"]["word"])] |= 1 << cell["prog"]["bit"]
        await self._check_ctl("POLICY-WLOCK-CTL", "POLICY-WLOCK-CTL", "locked")

    async def _locked_step(self) -> None:
        chk = self.chk
        for f, cell in self.leg["cells"].items():
            await self._prog_refused("POLICY-WLOCK-PROG", f, cell["prog_b"], "locked")
            await self._locked_shadow(f, cell["sw_b"], "locked")
        jp = self.leg["jtag_prog"]
        await self._prog_refused(
            "POLICY-JTAG-WLOCK-PROG", jp["field"], jp["locked"], "locked", jtag=True
        )
        jt = self.leg["jtag"]
        for tag, (f, rec) in enumerate([*jt["exempt"].items(), (jt["field"], jt["locked"])], 1):
            # The JTAG REQUIRED_SIGNERS and REQUIRED_ALGS writes are the FCOV cells of
            # this leaf (x_shadow_write_lock); each samples only after its check passes.
            graded = f in POLICY_SHADOW_WRITABLE and chk.failures == 0
            if graded:
                open_graded_window(TEST, self.logger)
                set_ef_hold_tag(tag, self.logger)
            ok = await self._locked_shadow(f, rec, "locked", jtag=True)
            if graded:
                set_ef_hold_tag(0, self.logger)
                if ok and chk.failures == 0:
                    set_ef_hold_pass(tag, self.logger)
                    await ClockCycles(cocotb.top.clk_i, _PASS_HOLD)
                    set_ef_hold_pass(0, self.logger)
                close_graded_window(self.logger)

    async def _locked_shadow(
        self, f: str, rec: dict, where: str, jtag: bool = False, name: str | None = None
    ) -> bool:
        """Under the write lock an exempt field takes the shadow write, any other policy
        field refuses it with SLVERR and keeps its shadow."""
        exempt = f in POLICY_SHADOW_WRITABLE
        self.refused_accesses += not exempt
        resp, sresp, got, old, data, clr = await self._shadow_write(f, rec, jtag)
        want = self._written(f, rec, old, data) if exempt else old
        ok = sresp == RESP_OKAY and got == want and (want != old if exempt else resp == RESP_SLVERR)
        self.chk.ok(
            name or ("POLICY-JTAG-WLOCK-SHADOW" if jtag else "POLICY-WLOCK-SHADOW"),
            ok,
            where=where,
            field=f,
            exempt=exempt,
            word=rec["word"],
            bit=rec["bit"],
            clr_bit="none" if clr is None else clr,
            data=_h(data),
            old=_h(old),
            wr_resp=resp,
            got=_h(got),
            want=_h(want),
        )
        if exempt:
            self._grade_wr_resp(f, resp, where, jtag)
        self._grade_irq(
            self.wr_irq, not exempt, "jtag_write" if jtag else "write", where=where, field=f
        )
        self.shadow[self._otp_idx(f, rec["word"])] = got
        return ok

    async def _resense_step(self) -> None:
        leg, chk = self.leg, self.chk
        img = SepEfuseImage()
        img.words = list(self.otp)
        self.write_efuse_image(img)
        await self.resense(max_cycles=_SENSE_CYCLES)
        self.shadow = [img.shadow_word(i) for i in range(len(self.otp))]
        for k, (resp, got) in enumerate(await self._lock_words()):
            reg, w = _LOCK_REGS[k]
            want = self.otp[self._otp_idx(reg, w)] & ~_vword(POLICY_LOCK_MASK, k)
            chk.ok(
                "POLICY-RESENSE-LOCKS",
                resp == RESP_OKAY and got == want,
                reg=reg,
                word=w,
                got=_h(got),
                want=_h(want),
            )
        await self._check_readable("POLICY-RESENSE-FIELDS", "resense")
        for s in leg["rt"]:
            f = LOCK_SLOT_FIELD[s]
            resp, got = await self._srd(f)
            want = self.shadow[self._otp_idx(f)]
            chk.ok(
                "POLICY-RESENSE-OPEN",
                resp == RESP_OKAY and got == want,
                part="rt_read",
                slot=s,
                field=f,
                got=_h(got),
                want=_h(want),
            )
        pp, ps = leg["post_prog"], leg["post_sw"]
        await self._prog_lands("POLICY-RESENSE-OPEN", pp["field"], pp, "resense")
        await self._shadow_lands("POLICY-RESENSE-OPEN", ps["field"], ps, "resense")
        await self._check_ctl("POLICY-RESENSE-CTL", "POLICY-RESENSE-CTL", "resense")
        await self._lock_walk(leg["walks"][1], "resense_walk")
