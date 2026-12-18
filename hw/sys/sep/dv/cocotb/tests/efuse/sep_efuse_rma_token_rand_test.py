# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An RMA token match updates LC_STATE; a mismatch and a comparator fault do not.

RANDCFG.

A matching token authorizes the LC_STATE OTP bit and the resense shows the
new lifecycle code plus the spec-derived FEAT_CTRL. Before each program the test
expects refused, ``EFUSE_PROGRAM_CTRL`` reads ``program_done`` 0 or
``program_status`` 0 (CTRL-PROG-FRESH), so the refusal read at done comes from that
go and not from the done and status an earlier refusal left set. After the match, a hash of a
wrong token on the same channel gives Mismatch and the program of the LC_STATE bit
returns PROGRAM_ERR (CHK-TOKEN-REHASH-REVOKE, ``token_processing.adoc``: a new start
clears validity); the legal token is then presented again before the program that
lands. A mismatch does not
match, the program is rejected, and LC/FEAT_CTRL stay at the pre-attempt
golden. Token values come from the run seed. Both SIP and CHIPLET kinds
walk match and mismatch.

After that walk, the same test covers the token-comparator redundancy fault
path: common-mode invert of a finished match (legal mismatch, no sticky),
common-mode invert of a finished mismatch (legal match, no sticky -- the
fail-open hole), each forced after the status reached its terminal code with no
new go (CTRL-COMMON-MODE-VLD, CTRL-COMMON-MODE-MATCH-VLD), a collapsed pair in
one comparator copy (that copy then also disagrees with the other two, and both
faults give the same code and bit) raising 6'b111111 on the match status and the
SIP fault bit, sticky bit / IRQ survive a valid-token retry, and
``sep_internal_interrupts[39]`` (PIC source 40). Collapse and disagreement have
no frontdoor; the tb injects them on the RMA_SIP comparator rails. A cold reset
clears the sticky fault bits and the interrupt, and the detector re-arms after
it (CHK-FAULT-RESET). At RMA_CHIP_1 a JTAG read of TOKEN_MATCH_FAULT equals the
AXI read (CHK-JTAG-FAULT). Last, after a second cold-reset re-sense shows the
SIP fault bit and the interrupt at 0 (CTRL-DISAGREE-PRE), a two-instance
disagreement sets both (CHK-DISAGREE). Then each comparator in turn gets a
cold-reset re-sense and a finished compare with the inject off, which leaves its
fault bit and the interrupt at 0 (CTRL-COLLAPSE-ALL-PRE), and all three of its
copies collapse with no new go: RMA_SIP and SEC_DISABLE at the rail level the
seed draws, RMA_CHIPLET at the other level. The copies still agree, so only the
collapsed-pair detector can raise the fault: each collapse gives 6'b111111,
exactly its own fault bit and the interrupt (CHK-COLLAPSE-ALL).

Between the SIP and the CHIPLET walk, with LC_STATE at RMA_SIP, one zero bit of
a spare field with no write lock in the image is programmed through
``EFUSE_PROGRAM_CTRL`` (read-back verify on). No document states whether RMA_SIP
accepts that program, so it is logged, not graded (``OBS-PROG-RMA LOG``: the bit
at ``otp_bank_probe_o`` before and after, the bank diff, ``program_status`` and
``efuse_req_error``). The bit as the bank then holds it goes into the image, so
the later senses compare every other shadow word against the image. A resense
follows, as after every other program of the leaf, so the CHIPLET walk starts with
``program_done`` and ``program_status`` at 0 (``CTRL-PROG-FRESH`` requires both 0
before each wrong-token program).

Last, a cold reset cuts a hash in progress on each of the three token
channels (RMA_SIP, RMA_CHIPLET, SEC_DISABLE). Each cut starts from a completed
wrong-token hash (Mismatch held), writes the legal token words, writes the go
bit over the JTAG AXI-Lite port and asserts ``rst_ni`` a counted number of
cycles after that write's AW and W handshakes, then re-senses. A cut before the
start keeps the held Mismatch; a cut after the start and before the hash ends
reads Idle, because a start clears the digest validity and reset does not
restore it (``hw/sys/sep/doc/token_processing.adoc``, Token Matching Mechanism and Token
Submission). Before each go the eight legal words are read back
(CTRL-HASH-CUT-WORDS). The offset walks up from 0 until the first Idle, which
is the cut in the one cycle after the start (CHK-HASH-CUT-START); a second cut
at a seeded offset 1 to 8 cycles later also reads Idle (CHK-HASH-CUT-MID; by
the feeder timing that range lies while the token words stream, which is not
graded). Neither half-hashed legal token gives a Match or turns SEC_DIS on.
On the RMA channels the same go cut after the hash ends reads the retained
Match (CTRL-HASH-CUT-RUNS), so the go starts a hash that runs. A full legal
hash afterwards matches the FIPS 180-4 digest and a wrong-token hash drops
SEC_DIS again (CHK-HASH-CUT-RECOVER).

The valid SIP retry after the collapse and each presentation of the hash-cut
recovery read the match status once right after the go write's response, with
no clock wait, and that read must be Idle ``0x00`` (CTRL-TOKEN-GO-IDLE): a start
clears the retained digest validity, so the comparison returns Idle while the
new digest is unavailable (``hw/sys/sep/doc/token_processing.adoc:109-111``). The
code each of these graded presentations returns is therefore the result of its
own go.

The end-to-end LC stitch is graded by lcc/sep_efuse_lcc_lc_state_stitch_test.
Real fuse sense. Starts in PROD so the SIP then CHIPLET walk is W1S-legal.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_efuse_bank_watch import SepEfuseBank, bank_diff, diff_log
from env.sep_efuse_image import SepEfuseImage
from env.sep_efuse_plan import (
    CH_CHIPLET,
    CH_SEC_DIS,
    CH_SIP,
    CODE_IDLE,
    GO_MASK,
    RIGHT_TOKEN,
    SLOT_OF_FIELD,
    SPARE_FIELDS,
    TOKEN_ARRAY_ADDR,
    TOKEN_EOP_ADDR,
    bit_address,
    field_word,
    write_lock_bit,
    zero_bits,
)
from env.sep_fabric_common import RESP_DECERR, resp_name
from env.sep_lcc_golden import LC_PROD, LC_RMA_CHIP_1, lc_state_name
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_efuse_otp_program_seq import (
    sep_efuse_otp_program_once_seq,
    sep_efuse_otp_program_seq,
)
from seq_lib.sep_efuse_rma_token_seq import (
    FAULT_RMA_CHIPLET,
    FAULT_RMA_SIP,
    FAULT_SEC_DISABLE,
    IRQ_TOKEN_MATCH_FAULT,
    TOKEN_CMP_INJECT_COLLAPSE,
    TOKEN_CMP_INJECT_COLLAPSE_ALL_HIGH,
    TOKEN_CMP_INJECT_COLLAPSE_ALL_LOW,
    TOKEN_CMP_INJECT_COMMON,
    TOKEN_CMP_INJECT_COMMON_MATCH,
    TOKEN_CMP_INJECT_DISAGREE,
    TOKEN_CMP_INJECT_OFF,
    TOKEN_CMP_SEL_CHIPLET,
    TOKEN_CMP_SEL_SEC,
    TOKEN_CMP_SEL_SIP,
    TOKEN_ERROR,
    TOKEN_MATCH,
    TOKEN_MATCH_FAULT,
    TOKEN_MISMATCH,
    TOKEN_RMA_CHIPLET,
    TOKEN_RMA_SIP,
    TOKEN_SEC_DISABLE,
    SepRmaTokenCfg,
    SepRmaTokenMatchSeq,
    SepRmaTokenStatusSeq,
    rma_lc_bit,
    rma_lc_raw,
)
from seq_lib.sep_lcc_stitch_check_seq import sep_lcc_stitch_check_seq

_MAX_SENSE_CYCLES = 20_000
# The RMA_SIP spare-bit draw comes from a separate stream, so the token draws keep
# their seed mapping.
_SPARE_SALT = 0x524D_4153
_IF_STATUS = EFUSE_INTERFACE_CTRL.addr("EFUSE_INTERFACE_CTRL_STATUS")
_PROGRAM_CTRL = EFUSE_INTERFACE_CTRL.addr("EFUSE_PROGRAM_CTRL")
_PROGRAM_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
_PROGRAM_STATUS = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_status")
_REQ_ERROR = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_INTERFACE_CTRL_STATUS", "efuse_req_error")
_REQ_ERROR_CLEAR = EFUSE_INTERFACE_CTRL.field_mask(
    "EFUSE_INTERFACE_CTRL_STATUS", "efuse_req_error_clear"
)
# Bits of the lock vector held in LOCKS; the rest are in LOCKS_SPARE.
_LOCKS_BITS = 64
# The hash-cut offset draws use their own salted stream, so they do not shift the
# token draws.
_CUT_SALT = 0x4355_5453
# Cut offsets walked to find the start edge, counted in clk_i cycles after the
# go write's AW and W handshakes.
_CUT_SWEEP = 32
# Bound on the AW and W handshakes of the go write.
_CUT_HS_BOUND = 64
# Shift that moves a cut past the end of the hash.
_CUT_PAST_END_SHIFT = 400
# (match-seq kind, token-plan channel, name) of each hash-cut channel.
_CUT_CHANNELS = (
    (TOKEN_RMA_SIP, CH_SIP, "RMA_SIP"),
    (TOKEN_RMA_CHIPLET, CH_CHIPLET, "RMA_CHIPLET"),
    (TOKEN_SEC_DISABLE, CH_SEC_DIS, "SEC_DISABLE"),
)


def _write_locked(image: SepEfuseImage, name: str) -> bool:
    """True when the image sets the write lock of field ``name``."""
    slot = SLOT_OF_FIELD.get(name)
    if slot is None:
        return False
    b = write_lock_bit(slot)
    reg, b = ("LOCKS", b) if b < _LOCKS_BITS else ("LOCKS_SPARE", b - _LOCKS_BITS)
    return bool((image.words[field_word(reg) + b // 32] >> (b % 32)) & 1)


@pyuvm.test()
class sep_efuse_rma_token_rand_test(sep_base_test):
    """Match updates LC; mismatch does not; comparator fault path both ways."""

    # OTP (word, mask) of the spare bit the RMA_SIP program set, or None.
    _spare_landed: tuple[int, int] | None = None

    async def _check_lc(self, image: SepEfuseImage, raw: int, tag: str) -> None:
        # The image pins SEC_DISABLE clear and only wrong SEC_DIS tokens are presented, so
        # the value is known ahead of the read. Feeding the probe into the golden
        # would let a spuriously asserted security-disable move the expectation
        # with it instead of failing.
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        assert sec_dis == 0, (
            f"SEC_DIS asserted ({sec_dis}) but this test presents no legal token; the "
            "FEAT_CTRL golden below would follow the DUT rather than grade it"
        )
        seq = sep_lcc_stitch_check_seq(image, sec_dis=0)
        mark = self.sb_mark()
        await self.start_seq(seq)
        assert seq.observed_lc_raw == raw, (
            f"{tag}: observed LC 0x{seq.observed_lc_raw:x} != {lc_state_name(raw)}"
        )
        # FEAT_CTRL is graded by the scoreboard against item.expected; the PASS
        # line below rests on that judgment, not on the deferred check_phase.
        self.assert_sb_judged(mark, f"CHK-LC-FEAT {tag}")
        self.logger.info(
            "CHK-LC-FEAT PASS: %s LC=%s FEAT_CTRL=0x%016x",
            tag,
            lc_state_name(raw),
            seq.observed_feat,
        )

    async def _check_fresh(self, bit: int, name: str, site: str, both_zero: bool = False) -> None:
        """CTRL-PROG-FRESH: the state before a program expected refused cannot pass it.

        ``program_done`` resets to 0, is cleared when a go is accepted, and a refused
        request leaves it set and sets ``program_status``
        (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``, ``EFUSE_PROGRAM_CTRL``). With
        ``program_done`` 0 or ``program_status`` 0 before the go, a poll that ends on
        done with status 1 reads the refusal of this go, not one left from before.
        With ``both_zero``, both bits must read 0: a resense precedes the go.
        """
        rd = SepAxiAccessSeq(f"pre_{site}_pctl", op=SepAxiOp.READ, addr=_PROGRAM_CTRL)
        await self.start_seq(rd)
        done = int(bool(rd.rdata & _PROGRAM_DONE))
        status = int(bool(rd.rdata & _PROGRAM_STATUS))
        line = (
            f"{name} site={site} LC_STATE bit {bit} program_done={done} "
            f"program_status={status} pctl=0x{rd.rdata:08x} resp_ok={int(rd.resp_ok)}"
        )
        stale = (done or status) if both_zero else (done and status)
        if not rd.resp_ok or stale:
            want = "both 0" if both_zero else "program_done 0 or program_status 0"
            msg = f"{line} (want {want} before the go)"
            self.logger.error("CTRL-PROG-FRESH FAIL: %s", msg)
            raise AssertionError(f"CTRL-PROG-FRESH FAIL: {msg}")
        self.logger.info("CTRL-PROG-FRESH PASS: %s", line)

    async def _mismatch_then_match(
        self,
        image: SepEfuseImage,
        kind: int,
        token: int,
    ) -> None:
        name = "RMA_SIP" if kind == TOKEN_RMA_SIP else "RMA_CHIPLET"
        before = image.lc_raw()
        bit = rma_lc_bit(kind)
        after = rma_lc_raw(kind)

        bad = SepRmaTokenMatchSeq(kind, token ^ 1)
        await self.start_seq(bad)
        await self._check_fresh(bit, name, "mismatch", both_zero=True)
        locked = sep_efuse_otp_program_seq(bit, expect_err=True)
        await self.start_seq(locked)
        # The exact mismatch code, not "not a match": the redundancy-fault code
        # is a different contract.
        assert bad.match_code == TOKEN_MISMATCH and locked.saw_err, (
            f"CHK-MISMATCH FAIL: {name} wrong token code=0x{bad.match_code:02x} "
            f"(want 0x{TOKEN_MISMATCH:02x}), LC_STATE bit {bit} program "
            f"saw_err={int(bool(locked.saw_err))} (want 1)"
        )
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lc(image, before, f"{name}-mismatch")
        self.logger.info(
            "CHK-MISMATCH PASS: %s wrong token code=0x%02x program saw_err=%d, LC stayed %s",
            name,
            bad.match_code,
            int(bool(locked.saw_err)),
            lc_state_name(before),
        )

        good = SepRmaTokenMatchSeq(kind, token)
        await self.start_seq(good)
        # token_processing.adoc:52, :128: a new start clears validity, so a wrong-token
        # hash after the match revokes the program authorization.
        rehash = SepRmaTokenMatchSeq(kind, token ^ 1)
        await self.start_seq(rehash)
        await self._check_fresh(bit, name, "rehash")
        revoked = sep_efuse_otp_program_seq(bit, expect_err=True)
        await self.start_seq(revoked)
        assert (
            good.match_code == TOKEN_MATCH
            and rehash.match_code == TOKEN_MISMATCH
            and revoked.saw_err
        ), (
            f"CHK-TOKEN-REHASH-REVOKE FAIL: {name} legal token code "
            f"0x{good.match_code:02x} (want 0x{TOKEN_MATCH:02x}), then wrong-token hash "
            f"code 0x{rehash.match_code:02x} (want 0x{TOKEN_MISMATCH:02x}), LC_STATE bit "
            f"{bit} program saw_err={int(revoked.saw_err)} (want 1)"
        )
        self.logger.info(
            "CHK-TOKEN-REHASH-REVOKE PASS: %s legal token code=0x%02x, wrong-token hash "
            "code=0x%02x, program saw_err=1",
            name,
            good.match_code,
            rehash.match_code,
        )
        good = SepRmaTokenMatchSeq(kind, token)
        await self.start_seq(good)
        assert good.matched is True, f"{name} legal token did not match after the re-hash"
        await self.start_seq(sep_efuse_otp_program_seq(bit))
        image.set_lc_state(after)
        self.write_efuse_image(image)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lc(image, after, f"{name}-match")
        self.logger.info(
            "CHK-MATCH PASS: %s legal token updated LC %s -> %s",
            name,
            lc_state_name(before),
            lc_state_name(after),
        )

    async def _rma_spare_program(self, image: SepEfuseImage, seed: int) -> None:
        """Program one unlocked spare bit at RMA_SIP and log the outcome."""
        lc = lc_state_name(image.lc_raw())
        cands = [
            (f, w, b)
            for f in SPARE_FIELDS
            if not _write_locked(image, f)
            for w, b in zero_bits(image, f)
        ]
        if not cands:
            self.logger.info("OBS-PROG-RMA LOG seed=%d lc=%s candidates=0 programmed=0", seed, lc)
            return
        f, w, b = SepSeededRng(seed ^ _SPARE_SALT).choice(cands)
        addr = bit_address(f, w, b)
        bank = SepEfuseBank(cocotb.top)
        pre = bank.read()
        prog = sep_efuse_otp_program_once_seq(addr)
        await self.start_seq(prog)
        post = bank.read()
        diff = bank_diff(pre, post)
        st = SepAxiAccessSeq("rma_spare_status", op=SepAxiOp.READ, addr=_IF_STATUS)
        await self.start_seq(st)
        req_err = int(bool(st.rdata & _REQ_ERROR))
        otp_bit = (post[addr >> 5] >> (addr & 31)) & 1
        self.logger.info(
            "OBS-PROG-RMA LOG seed=%d lc=%s field=%s word=%d bit=%d addr=%d otp_before=%d "
            "otp_after=%d otp_diff=%s program_status=%d efuse_req_error=%d candidates=%d",
            seed,
            lc,
            f,
            w,
            b,
            addr,
            (pre[addr >> 5] >> (addr & 31)) & 1,
            otp_bit,
            "none" if not diff else diff_log(diff),
            int(bool(prog.program_err)),
            req_err,
            len(cands),
        )
        if req_err:
            clr = SepAxiAccessSeq(
                "rma_spare_err_clear", op=SepAxiOp.WRITE, addr=_IF_STATUS, wdata=_REQ_ERROR_CLEAR
            )
            await self.start_seq(clr)
            st = SepAxiAccessSeq("rma_spare_status_clr", op=SepAxiOp.READ, addr=_IF_STATUS)
            await self.start_seq(st)
            left = int(bool(st.rdata & _REQ_ERROR))
            ok = st.resp_ok and not left
            line = (
                f"CTRL-PROG-RMA-ERR-CLEAR: efuse_req_error before=1 after_w1c={left} "
                f"resp_ok={int(st.resp_ok)}"
            )
            if not ok:
                self.logger.error("%s (control not met)", line)
                raise AssertionError(f"{line} (control not met)")
            self.logger.info(line)
        if otp_bit:
            image.words[addr >> 5] |= 1 << (addr & 31)
            self._spare_landed = (addr >> 5, 1 << (addr & 31))
            self.write_efuse_image(image)

    def _irq39(self) -> int:
        mask = 1 << IRQ_TOKEN_MATCH_FAULT
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask)
        return (vec >> IRQ_TOKEN_MATCH_FAULT) & 1

    async def _rd_fault(self) -> int:
        # TOKEN_MATCH_FAULT is the last 32-bit register of the block, and a 64-bit
        # beat runs past its end and answers SLVERR (doc/trm/src/memory_map.adoc,
        # generated register blocks), so the access is one 4-byte beat.
        seq = SepAxiAccessSeq("token_fault_rd", op=SepAxiOp.READ, addr=TOKEN_MATCH_FAULT, size=2)
        await self.start_seq(seq)
        assert seq.resp_ok, "TOKEN_MATCH_FAULT read not OKAY"
        return seq.rdata

    async def _wr_fault(self, data: int) -> int:
        """Write ``data`` to TOKEN_MATCH_FAULT; CHK-FAULT-WR-RESP grades that its owner answers.

        The register is owned by the eFuse block (doc/trm/src/memory_map.adoc:125-126), so
        DECERR, the no-owner response (:90-92), is wrong whichever response the owner
        gives. Without this grade a write that never reached the block passes the
        sticky check as a read-only field does. Every field is ``sw = r``
        (hw/ip/efuse/regs/efuse_mmr.rdl:62-81), but no text states whether the owner
        answers OKAY or SLVERR to that write, so OBS-FAULT-WR-RESP logs the code.
        Returns the response code.
        """
        seq = SepAxiAccessSeq(
            "token_fault_wr",
            op=SepAxiOp.WRITE,
            addr=TOKEN_MATCH_FAULT,
            wdata=data,
            size=2,
            allow_unverified_write_resp=True,
        )
        await self.start_seq(seq)
        code = int(seq.resp_code)
        self.logger.info(
            "OBS-FAULT-WR-RESP: TOKEN_MATCH_FAULT write 0x%08x BRESP=%s (OKAY or SLVERR not stated)",
            data,
            resp_name(code),
        )
        if code == RESP_DECERR:
            msg = (
                f"TOKEN_MATCH_FAULT write 0x{data:08x} BRESP={resp_name(code)}: the owned "
                "register answered as unowned, so the write never reached the eFuse block"
            )
            self.logger.error("CHK-FAULT-WR-RESP FAIL: %s", msg)
            raise AssertionError(f"CHK-FAULT-WR-RESP FAIL: {msg}")
        self.logger.info(
            "CHK-FAULT-WR-RESP PASS: TOKEN_MATCH_FAULT write 0x%08x BRESP=%s, not DECERR",
            data,
            resp_name(code),
        )
        return code

    async def _present_sip(self, token: int) -> int:
        return await self._present_kind(TOKEN_RMA_SIP, token)

    async def _present_kind(self, kind: int, token: int) -> int:
        seq = SepRmaTokenMatchSeq(kind, token)
        await self.start_seq(seq)
        # The sequence raises if the status never settles, so reaching here means
        # a terminal code was observed.
        assert seq.match_code in (TOKEN_MATCH, TOKEN_MISMATCH, TOKEN_ERROR), (
            f"token kind {kind} settled on 0x{seq.match_code:02x}, which is not a "
            "defined match status code"
        )
        return seq.match_code

    def _check_go_idle(self, seq: SepRmaTokenMatchSeq, where: str) -> None:
        """CTRL-TOKEN-GO-IDLE: the status read right after the go reads Idle.

        ``hw/sys/sep/doc/token_processing.adoc:109-111``: starting a hash clears the
        retained digest validity, so the comparison returns Idle while the new digest
        is unavailable. An Idle first read shows that the code the poll then returns
        comes from this go and not from an earlier result.
        """
        if seq.first_code != CODE_IDLE:
            raise AssertionError(
                f"CTRL-TOKEN-GO-IDLE FAIL: {where} first status read after the go "
                f"returned 0x{seq.first_code:02x}, want Idle 0x{CODE_IDLE:02x}"
            )
        self.logger.info(
            "CTRL-TOKEN-GO-IDLE seen: %s first status read after the go = 0x%02x (Idle), "
            "final code=0x%02x",
            where,
            seq.first_code,
            seq.match_code,
        )

    async def _set_inject(self, mode: int, sel: int = TOKEN_CMP_SEL_SIP) -> None:
        cocotb.top.token_cmp_fault_sel_i.value = sel
        cocotb.top.token_cmp_fault_inject_i.value = mode
        await ClockCycles(cocotb.top.clk_i, 2)

    async def _common_mode_leg(
        self, token: int, pre_want: int, mode: int, forced: int, ctrl: str, chk: str
    ) -> None:
        """Force a unanimous legal pair on a finished RMA_SIP compare; grade no fault.

        The pair rules hold when comparison is valid
        (``token_processing.adoc:133-134``), so the fault check means something
        only on a valid comparison. A terminal code proves one (Idle ``0x00`` is
        no valid comparison, ``:119``), and it holds until the next go. The
        token is presented with the inject off, then the inject forces the other
        legal code with no new go. A status read equal
        to the forced code proves the forced pair reached the gated rails of a
        valid comparison (CTRL line); FAULT and irq39 are then read with the
        inject held.
        """
        pre = await self._present_sip(token)
        assert pre == pre_want, (
            f"{ctrl} FAIL: RMA_SIP token gave code 0x{pre:02x} with the inject off, "
            f"want 0x{pre_want:02x}"
        )
        await self._set_inject(mode)
        status = SepRmaTokenStatusSeq(TOKEN_RMA_SIP)
        await self.start_seq(status)
        if status.match_code != forced:
            msg = (
                f"pre=0x{pre:02x} forced=0x{status.match_code:02x} want 0x{forced:02x}: "
                "the inject did not reach the rails of the finished comparison"
            )
            self.logger.error("%s FAIL: %s", ctrl, msg)
            raise AssertionError(f"{ctrl} FAIL: {msg}")
        self.logger.info(
            "%s PASS: compare finished at code=0x%02x, then the inject forced code=0x%02x "
            "with no new go",
            ctrl,
            pre,
            status.match_code,
        )
        fault = await self._rd_fault()
        irq = self._irq39()
        await self._set_inject(TOKEN_CMP_INJECT_OFF)
        if fault != 0 or irq != 0:
            msg = (
                f"a unanimous legal pair on a valid comparison set a fault: "
                f"code=0x{status.match_code:02x} FAULT=0x{fault:x} irq39={irq}"
            )
            self.logger.error("%s FAIL: %s", chk, msg)
            raise AssertionError(f"{chk} FAIL: {msg}")
        self.logger.info(
            "%s PASS: unanimous legal pair code=0x%02x on a valid comparison -> FAULT=0x0 irq39=0",
            chk,
            status.match_code,
        )

    async def _token_fault_path(self, cfg: SepRmaTokenCfg) -> None:
        fault = await self._rd_fault()
        irq = self._irq39()
        assert fault == 0 and irq == 0, (
            f"fault path baseline: TOKEN_MATCH_FAULT=0x{fault:x} irq39={irq}"
        )

        sip_token = cfg.sip_token
        await self._common_mode_leg(
            sip_token,
            TOKEN_MATCH,
            TOKEN_CMP_INJECT_COMMON,
            TOKEN_MISMATCH,
            "CTRL-COMMON-MODE-VLD",
            "CHK-COMMON-MODE",
        )
        await self._common_mode_leg(
            sip_token ^ 1,
            TOKEN_MISMATCH,
            TOKEN_CMP_INJECT_COMMON_MATCH,
            TOKEN_MATCH,
            "CTRL-COMMON-MODE-MATCH-VLD",
            "CHK-COMMON-MODE-MATCH",
        )

        await self._set_inject(TOKEN_CMP_INJECT_COLLAPSE)
        code = await self._present_sip(sip_token)
        fault = await self._rd_fault()
        irq = self._irq39()
        assert code == TOKEN_ERROR, (
            f"one-copy collapsed pair must force 6'b111111, got 0x{code:02x}"
        )
        assert fault & FAULT_RMA_SIP, f"one-copy collapse did not set SIP fault: 0x{fault:x}"
        all_three = FAULT_RMA_SIP | FAULT_RMA_CHIPLET | FAULT_SEC_DISABLE
        fault_after_sip = fault & all_three
        assert fault_after_sip == FAULT_RMA_SIP, (
            f"CHK-WHICH-TOKEN FAIL: FAULT=0x{fault:08x} after the SIP collapse; of "
            f"0x{all_three:08x} only SIP bit0 (0x{FAULT_RMA_SIP:08x}) may be set"
        )
        assert irq == 1, "collapse did not raise sep_internal_interrupts[39]"
        self.logger.info(
            "CHK-COLLAPSE PASS: collapsed pair in one copy -> code=0x%02x FAULT=0x%08x irq39=1",
            code,
            fault,
        )
        self.logger.info("CHK-ERROR-CODE PASS: every match-status bit is 1 (0x%02x)", code)
        self.logger.info("CHK-IRQ-39 PASS: sep_internal_interrupts[39] (PIC source 40) asserted")
        await self._set_inject(TOKEN_CMP_INJECT_OFF)

        pre = await self._present_sip(sip_token ^ 1)
        retry = SepRmaTokenMatchSeq(TOKEN_RMA_SIP, sip_token, read_first=True)
        await self.start_seq(retry)
        self._check_go_idle(retry, "RMA_SIP valid retry after the collapse")
        code = retry.match_code
        assert pre == TOKEN_MISMATCH and code == TOKEN_MATCH, (
            f"CTRL-STICKY-RETRY-FRESH FAIL: wrong-token hash code 0x{pre:02x} "
            f"(want 0x{TOKEN_MISMATCH:02x}), then valid retry code 0x{code:02x} "
            f"(want 0x{TOKEN_MATCH:02x})"
        )
        self.logger.info(
            "CTRL-STICKY-RETRY-FRESH PASS: wrong-token hash code=0x%02x, then valid retry "
            "code=0x%02x",
            pre,
            code,
        )
        fault = await self._rd_fault()
        irq = self._irq39()
        assert fault & FAULT_RMA_SIP, f"sticky SIP fault cleared on retry: 0x{fault:x}"
        assert irq == 1, "irq39 dropped on a valid-token retry"
        wr_code = await self._wr_fault(0)
        still = await self._rd_fault()
        assert still & FAULT_RMA_SIP, f"TOKEN_MATCH_FAULT is sw=r; write-0 left 0x{still:x}"
        irq_after = self._irq39()
        assert irq_after == 1, "irq39 dropped after the write-0 to TOKEN_MATCH_FAULT"
        self.logger.info(
            "CHK-STICKY PASS: valid retry code=0x%02x, FAULT=0x%08x irq39=%d after "
            "the write-0 (BRESP=%s), so the fault and the interrupt stayed set",
            code,
            still,
            irq_after,
            resp_name(wr_code),
        )

        await self._set_inject(TOKEN_CMP_INJECT_COLLAPSE, TOKEN_CMP_SEL_CHIPLET)
        code = await self._present_kind(TOKEN_RMA_CHIPLET, cfg.chiplet_token)
        fault = await self._rd_fault()
        assert code == TOKEN_ERROR, f"CHIPLET collapse must force 6'b111111, got 0x{code:02x}"
        assert fault & FAULT_RMA_CHIPLET, f"CHIPLET collapse did not set bit 8: FAULT=0x{fault:x}"
        fault_after_chiplet = fault & all_three
        assert fault_after_chiplet == FAULT_RMA_SIP | FAULT_RMA_CHIPLET, (
            f"CHK-WHICH-TOKEN FAIL: FAULT=0x{fault:08x} after the CHIPLET collapse; of "
            f"0x{all_three:08x} only SIP bit0 and CHIPLET bit8 "
            f"(0x{FAULT_RMA_SIP | FAULT_RMA_CHIPLET:08x}) may be set"
        )
        await self._set_inject(TOKEN_CMP_INJECT_OFF)

        await self._set_inject(TOKEN_CMP_INJECT_COLLAPSE, TOKEN_CMP_SEL_SEC)
        code = await self._present_kind(TOKEN_SEC_DISABLE, 1)
        fault = await self._rd_fault()
        assert code == TOKEN_ERROR, f"SEC_DISABLE collapse must force 6'b111111, got 0x{code:02x}"
        assert fault & FAULT_SEC_DISABLE, (
            f"SEC_DISABLE collapse did not set bit 16: FAULT=0x{fault:x}"
        )
        await self._set_inject(TOKEN_CMP_INJECT_OFF)
        assert (fault & all_three) == all_three, (
            f"CHK-WHICH-TOKEN FAIL: FAULT=0x{fault:08x} after the third collapse; each fault "
            f"bit is sticky, so all of 0x{all_three:08x} must still be set"
        )
        self.logger.info(
            "CHK-WHICH-TOKEN PASS: fault bits after each collapse SIP=0x%08x (want 0x%08x) "
            "CHIPLET=0x%08x (want 0x%08x) SEC_DISABLE=0x%08x (want 0x%08x); FAULT=0x%08x",
            fault_after_sip,
            FAULT_RMA_SIP,
            fault_after_chiplet,
            FAULT_RMA_SIP | FAULT_RMA_CHIPLET,
            fault & all_three,
            all_three,
            fault,
        )

        # LC is RMA_CHIP_1, where JTAG reaches the whole fuse block, so the fault
        # CSR, outside the token block, is a legal JTAG read. Do not treat a PROD
        # OKAY as coverage.
        jtag_resp, jtag_data = await self.jtag_axil_op(write=False, addr=TOKEN_MATCH_FAULT)
        assert jtag_resp == 0, f"JTAG TOKEN_MATCH_FAULT at RMA_CHIP must be OKAY, resp={jtag_resp}"
        assert jtag_data == fault, f"JTAG TOKEN_MATCH_FAULT 0x{jtag_data:x} != AXI 0x{fault:x}"
        self.logger.info("CHK-JTAG-FAULT PASS: JTAG read 0x%08x == AXI after RMA_CHIP", jtag_data)

    async def _cold_resense(self, cfg: SepRmaTokenCfg) -> None:
        """Drop any comparator injection and cold-reset re-sense at RMA_CHIP_1."""
        # Drop the injection first: a fault still being driven would re-latch on
        # the next comparison.
        await self._set_inject(TOKEN_CMP_INJECT_OFF)

        # Re-sense at the state the part has actually reached. The walks above
        # advanced LC_STATE to RMA_CHIPLET_1, and the LC_STATE shadow is not
        # rolled back by a re-sense -- staging a PROD image here would make the
        # backdoor shadow check compare the sensed 0x7 against an expected 0x1.
        # resense, not bring_up: bring_up_no_cpu calls start_clocks, which has no
        # idempotence guard, so a mid-test call spawns a second driver on clk_i,
        # clk_wdt_i and entropy_rosc_sample_clk_i. resense pulses rst_ni with the
        # clocks already running.
        image = self.select_efuse_image(lc_raw=LC_RMA_CHIP_1, fixed=cfg.image_fixed())
        # The OTP keeps the spare bit the RMA_SIP program set; the golden keeps it too.
        if self._spare_landed is not None:
            word, mask = self._spare_landed
            image.words[word] |= mask
        self.write_efuse_image(image)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lc(image, LC_RMA_CHIP_1, "cold-resense")

    async def _disagree_from_reset(self, cfg: SepRmaTokenCfg) -> None:
        """A two-instance disagreement sets the SIP fault bit and raises irq39.

        Runs from a cold-reset re-sense, so both start at 0 and the 0 -> 1
        change follows the disagreement.
        """
        await self._cold_resense(cfg)
        fault_pre = await self._rd_fault()
        irq_pre = self._irq39()
        assert fault_pre == 0 and irq_pre == 0, (
            f"CTRL-DISAGREE-PRE FAIL: after the cold-reset re-sense "
            f"TOKEN_MATCH_FAULT=0x{fault_pre:08x} irq39={irq_pre}, expected 0 and 0"
        )
        self.logger.info(
            "CTRL-DISAGREE-PRE PASS: TOKEN_MATCH_FAULT=0x%08x irq39=%d before the disagreement",
            fault_pre,
            irq_pre,
        )
        await self._set_inject(TOKEN_CMP_INJECT_DISAGREE)
        code = await self._present_sip(cfg.sip_token)
        fault = await self._rd_fault()
        irq = self._irq39()
        await self._set_inject(TOKEN_CMP_INJECT_OFF)
        assert code == TOKEN_ERROR and fault & FAULT_RMA_SIP and irq == 1, (
            f"CHK-DISAGREE FAIL: instance disagree -> code=0x{code:02x} (want "
            f"0x{TOKEN_ERROR:02x}), FAULT 0x{fault_pre:08x} -> 0x{fault:08x} (want bit0 "
            f"0x{FAULT_RMA_SIP:08x} set), irq39 {irq_pre} -> {irq} (want 1)"
        )
        self.logger.info(
            "CHK-DISAGREE PASS: instance disagree -> code=0x%02x FAULT 0x%08x -> 0x%08x "
            "irq39 %d -> %d",
            code,
            fault_pre,
            fault,
            irq_pre,
            irq,
        )

    async def _collapse_all_from_reset(self, cfg: SepRmaTokenCfg) -> None:
        """A collapse of all three copies raises the fault with no disagreement.

        The three copies agree, so only the collapsed-pair detector can raise the
        fault. Each comparator gets its own cold-reset re-sense, so its fault
        bit and the interrupt start at 0. RMA_SIP and SEC_DISABLE collapse at
        the rail level the seed draws and RMA_CHIPLET at the other level. Each
        collapse is forced on a finished compare with no new go, so the
        comparison is valid when the rails collapse
        (``token_processing.adoc:133-134``): the legal token for the RMA
        channels, a wrong token for SEC_DISABLE, which must stay clear. Both
        rails at 1 already read as the error code, so the fault bit, not the
        code, separates a detector that fires.
        """
        all_three = FAULT_RMA_SIP | FAULT_RMA_CHIPLET | FAULT_SEC_DISABLE
        high = cfg.collapse_all_sip_high
        legs = (
            (
                "RMA_SIP",
                TOKEN_RMA_SIP,
                TOKEN_CMP_SEL_SIP,
                cfg.sip_token,
                TOKEN_MATCH,
                high,
                FAULT_RMA_SIP,
            ),
            (
                "RMA_CHIPLET",
                TOKEN_RMA_CHIPLET,
                TOKEN_CMP_SEL_CHIPLET,
                cfg.chiplet_token,
                TOKEN_MATCH,
                not high,
                FAULT_RMA_CHIPLET,
            ),
            (
                "SEC_DISABLE",
                TOKEN_SEC_DISABLE,
                TOKEN_CMP_SEL_SEC,
                1,
                TOKEN_MISMATCH,
                high,
                FAULT_SEC_DISABLE,
            ),
        )
        for name, kind, sel, token, pre_want, rails_high, want in legs:
            mode = (
                TOKEN_CMP_INJECT_COLLAPSE_ALL_HIGH
                if rails_high
                else TOKEN_CMP_INJECT_COLLAPSE_ALL_LOW
            )
            level = 1 if rails_high else 0
            await self._cold_resense(cfg)
            pre = await self._present_kind(kind, token)
            fault_pre = await self._rd_fault()
            irq_pre = self._irq39()
            if pre != pre_want or fault_pre != 0 or irq_pre != 0:
                msg = (
                    f"{name} after a cold-reset re-sense and a compare with the inject off: "
                    f"code=0x{pre:02x} (want 0x{pre_want:02x}), "
                    f"TOKEN_MATCH_FAULT=0x{fault_pre:08x} irq39={irq_pre} (want 0 and 0)"
                )
                self.logger.error("CTRL-COLLAPSE-ALL-PRE FAIL: %s", msg)
                raise AssertionError(f"CTRL-COLLAPSE-ALL-PRE FAIL: {msg}")
            self.logger.info(
                "CTRL-COLLAPSE-ALL-PRE PASS: %s compare finished at 0x%02x with the inject "
                "off, TOKEN_MATCH_FAULT=0x%08x irq39=%d before the collapse",
                name,
                pre,
                fault_pre,
                irq_pre,
            )
            await self._set_inject(mode, sel)
            status = SepRmaTokenStatusSeq(kind)
            await self.start_seq(status)
            code = status.match_code
            fault = await self._rd_fault()
            irq = self._irq39()
            await self._set_inject(TOKEN_CMP_INJECT_OFF)
            if code != TOKEN_ERROR or (fault & all_three) != want or irq != 1:
                msg = (
                    f"{name} compare finished at 0x{pre:02x}, then all three copies collapsed "
                    f"to {level}{level} with no new go -> code=0x{code:02x} "
                    f"(want 0x{TOKEN_ERROR:02x}), FAULT=0x{fault:08x} (want 0x{want:08x} of "
                    f"0x{all_three:08x}), irq39={irq} (want 1)"
                )
                self.logger.error("CHK-COLLAPSE-ALL FAIL: %s", msg)
                raise AssertionError(f"CHK-COLLAPSE-ALL FAIL: {msg}")
            self.logger.info(
                "CHK-COLLAPSE-ALL PASS: %s compare finished at 0x%02x, then all three copies "
                "collapsed to %d%d with no new go -> code=0x%02x FAULT=0x%08x irq39=%d",
                name,
                pre,
                level,
                level,
                code,
                fault,
                irq,
            )

    async def _fault_clears_on_reset(self, cfg: SepRmaTokenCfg) -> None:
        """The sticky fault bits clear on cold reset.

        The phases above prove the bits survive a retry with a valid token,
        which is the tamper-evidence property. They cannot tell that apart from
        a latch that never clears at all: a fault bit wired to a non-resettable
        flop passes every one of them. A cold-reset re-sense and a re-read
        is what separates the two.
        """
        fault = await self._rd_fault()
        assert fault != 0, (
            "reset-clear check needs a latched fault to start from, but "
            "TOKEN_MATCH_FAULT is already 0 -- the phases above left nothing set"
        )
        assert self._irq39() == 1, (
            "reset-clear check: a fault is latched but the interrupt is low, so "
            "the release below would prove nothing about the interrupt"
        )

        await self._cold_resense(cfg)

        fault = await self._rd_fault()
        irq = self._irq39()
        assert fault == 0, (
            f"CHK-FAULT-RESET: TOKEN_MATCH_FAULT=0x{fault:08x} after cold reset, "
            "expected 0 -- the sticky latch is not reset-clearable"
        )
        assert irq == 0, (
            "CHK-FAULT-RESET: token-match-fault interrupt still asserted after "
            "cold reset, so the PIC source does not follow the latch"
        )
        # Two zero reads on their own would also pass if the reset had wedged the
        # detector or the CSR read path -- a register block that returns 0 for
        # everything satisfies both. Re-arm once so the phase ends on a zero to
        # one transition rather than on a pair of zeroes.
        await self._set_inject(TOKEN_CMP_INJECT_COLLAPSE)
        await self._present_sip(cfg.sip_token)
        fault = await self._rd_fault()
        irq = self._irq39()
        assert fault != 0 and irq == 1, (
            f"CHK-FAULT-RESET: the detector did not re-arm after the reset "
            f"(FAULT=0x{fault:08x} irq={irq}), so the zero reads above could "
            "have come from a wedged comparator rather than a cleared latch"
        )
        await self._set_inject(TOKEN_CMP_INJECT_OFF)

        self.logger.info(
            "CHK-FAULT-RESET PASS: cold reset cleared TOKEN_MATCH_FAULT and released "
            "the interrupt, and the detector re-armed afterwards (0x%08x, irq=%d)",
            fault,
            irq,
        )

    def _sec_dis(self) -> int:
        return self.rd_known(cocotb.top.lcc_security_disable_probe_o, 0x1)

    async def _write_token_words(self, ch: str, token: int, name: str, offset: int) -> None:
        """Write the eight token words of ``ch``, word 0 first, and read them back.

        No go bit. The array is ``sw=rw`` (``hw/ip/efuse/regs/efuse_mmr.rdl`` RMA_TOKEN_I,
        SEC_DISABLE_TOKEN_I), so each word reads back as written. The array
        held the token with bit 0 flipped, so a lost word-0 write reads back
        different.
        """
        for i, addr in enumerate(TOKEN_ARRAY_ADDR[ch]):
            seq = SepAxiAccessSeq(
                "cut_token_word",
                op=SepAxiOp.WRITE,
                addr=addr,
                wdata=(token >> (32 * i)) & 0xFFFF_FFFF,
                size=2,
            )
            await self.start_seq(seq)
            assert seq.resp_ok, (
                f"SETUP-HASH-CUT FAIL: {name} token word {i} write @0x{addr:08x} not OKAY"
            )
        got = []
        for addr in TOKEN_ARRAY_ADDR[ch]:
            rd = SepAxiAccessSeq("cut_token_word_rd", op=SepAxiOp.READ, addr=addr, size=2)
            await self.start_seq(rd)
            assert rd.resp_ok, f"SETUP-HASH-CUT FAIL: {name} token word read @0x{addr:08x} not OKAY"
            got.append(rd.rdata & 0xFFFF_FFFF)
        want = [(token >> (32 * i)) & 0xFFFF_FFFF for i in range(len(got))]
        words = " ".join(f"0x{v:08x}" for v in got)
        if got != want:
            raise AssertionError(
                f"CTRL-HASH-CUT-WORDS FAIL: {name} offset {offset}: token words read back "
                f"{words}, want {' '.join(f'0x{v:08x}' for v in want)}"
            )
        self.logger.info(
            "CTRL-HASH-CUT-WORDS PASS: %s offset=%d legal token words read back %s",
            name,
            offset,
            words,
        )

    async def _go_then_cut(self, ch: str, offset: int, go: int) -> int:
        """Write ``go`` to TOKEN_EOP over JTAG AXI-Lite and assert ``rst_ni``
        ``offset`` cycles after the write's AW and W handshakes.

        ``rst_ni`` falls on the falling ``clk_i`` edge, so the cut lies inside one
        cycle and never on the edge that moves the hash FSM. Returns 1 when the
        write response came back before the cut, 0 when the cut flushed it.
        """
        dut = cocotb.top
        ev = self.jtag_axil_master().init_write(addr=TOKEN_EOP_ADDR, data=go)
        aw = w = False
        for _ in range(_CUT_HS_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            aw = aw or bool(self.rd_known(dut.j_axi_awvalid) and self.rd_known(dut.j_axi_awready))
            w = w or bool(self.rd_known(dut.j_axi_wvalid) and self.rd_known(dut.j_axi_wready))
            if aw and w:
                break
        else:
            raise AssertionError(
                f"SETUP-HASH-CUT FAIL: {ch} TOKEN_EOP write over JTAG: aw={int(aw)} w={int(w)} "
                f"handshakes within {_CUT_HS_BOUND} cycles, want both"
            )
        for _ in range(offset + 1):
            await RisingEdge(dut.clk_i)
        await FallingEdge(dut.clk_i)
        b_back = int(ev.is_set())
        dut.rst_ni.value = 0
        return b_back

    async def _cut_once(
        self, kind: int, ch: str, name: str, legal: int, offset: int, label: str, *, go: int
    ) -> tuple[int, int]:
        """Hold a Mismatch, write the legal words, cut a go at ``offset``, re-sense.

        Returns the channel's match code and the SEC_DIS probe after the re-sense.
        """
        prior = SepRmaTokenMatchSeq(kind, legal ^ 1)
        await self.start_seq(prior)
        assert prior.match_code == TOKEN_MISMATCH, (
            f"SETUP-HASH-CUT FAIL: {name} offset {offset}: the wrong-token hash before the cut "
            f"read 0x{prior.match_code:02x}, want Mismatch 0x{TOKEN_MISMATCH:02x}"
        )
        await self._write_token_words(ch, legal, name, offset)
        b_back = await self._go_then_cut(ch, offset, go)
        # The cuts end the leaf and access only the eFuse token registers, so the
        # re-sense does not wait out the SRAM zeroing, which the next cut restarts.
        try:
            await self.resense(max_cycles=_MAX_SENSE_CYCLES, sram_init=False)
        except AssertionError as exc:
            sec = self.rd(cocotb.top.lcc_security_disable_probe_o, 0x1, allow_unknown=True)
            raise AssertionError(
                f"{label} FAIL: {name} offset {offset}: no fuse sense after the cut "
                f"(lcc_security_disable_probe_o={sec}); a SEC_DIS match holds sensing off: {exc}"
            ) from exc
        st = SepRmaTokenStatusSeq(kind)
        await self.start_seq(st)
        sec = self._sec_dis()
        self.logger.info(
            "INFO-HASH-CUT %s offset=%d code=0x%02x sec_dis=%d b_returned=%d",
            name,
            offset,
            st.match_code,
            sec,
            b_back,
        )
        return st.match_code, sec

    async def _hash_cut(self, cfg: SepRmaTokenCfg) -> None:
        """A cold reset during a token hash leaves no valid digest on that channel.

        ``hw/sys/sep/doc/token_processing.adoc`` (Token Matching Mechanism): a new start clears
        validity, hash completion replaces the digest, and the digest and its
        valid bit survive reset. (Token Submission): the result reads Idle
        ``0x00`` while the new digest is unavailable; reset does not erase the
        retained digest or digest-valid state. ``hw/ip/efuse/regs/efuse_mmr.rdl`` TOKEN_MATCH:
        ``token_match_status`` resets to 0. So a cut before the start keeps the
        held Mismatch, and a cut after it and before completion reads Idle.
        """
        rng = SepSeededRng(cfg.seed ^ _CUT_SALT)
        legal_of = {
            TOKEN_RMA_SIP: cfg.sip_token,
            TOKEN_RMA_CHIPLET: cfg.chiplet_token,
            TOKEN_SEC_DISABLE: RIGHT_TOKEN[CH_SEC_DIS],
        }
        for kind, ch, name in _CUT_CHANNELS:
            legal = legal_of[kind]
            go = GO_MASK[ch]
            start = None
            for d in range(_CUT_SWEEP):
                code, sec = await self._cut_once(
                    kind, ch, name, legal, d, "CHK-HASH-CUT-START", go=go
                )
                if d == 0:
                    if (code, sec) != (TOKEN_MISMATCH, 0):
                        raise AssertionError(
                            f"CTRL-HASH-CUT-PRE FAIL: {name} cut at offset {d} read "
                            f"code=0x{code:02x} sec_dis={sec}, want the held Mismatch "
                            f"0x{TOKEN_MISMATCH:02x} and 0: the walk starts after the start"
                        )
                    self.logger.info(
                        "CTRL-HASH-CUT-PRE PASS: %s cut at offset %d keeps the held "
                        "Mismatch code=0x%02x sec_dis=0",
                        name,
                        d,
                        code,
                    )
                    continue
                if (code, sec) == (TOKEN_MISMATCH, 0):
                    continue
                if (code, sec) != (CODE_IDLE, 0):
                    raise AssertionError(
                        f"CHK-HASH-CUT-START FAIL: {name} cut at offset {d} read "
                        f"code=0x{code:02x} sec_dis={sec}, want the held Mismatch "
                        f"0x{TOKEN_MISMATCH:02x} or Idle 0x{CODE_IDLE:02x}, with sec_dis 0"
                    )
                start = d
                break
            if start is None:
                raise AssertionError(
                    f"CHK-HASH-CUT-START FAIL: {name} no cut at offsets 0.."
                    f"{_CUT_SWEEP - 1} read Idle 0x{CODE_IDLE:02x}; every one kept "
                    f"the held Mismatch 0x{TOKEN_MISMATCH:02x}"
                )
            self.logger.info(
                "CHK-HASH-CUT-START PASS: %s cut at offset %d kept Mismatch 0x%02x, cut at "
                "offset %d (the cycle after the start) reads Idle 0x%02x sec_dis=0",
                name,
                start - 1,
                TOKEN_MISMATCH,
                start,
                CODE_IDLE,
            )

            # Graded: a cut 1 to 8 cycles after the start cut reads Idle. The feeder
            # takes at most one token word per cycle and leaves its stream state
            # only on the eighth, so this range lies in the stream state; that
            # placement is a coverage target, not a graded result.
            step = rng.randrange(1, len(TOKEN_ARRAY_ADDR[ch]) + 1)
            offset = start + step
            code, sec = await self._cut_once(
                kind, ch, name, legal, offset, "CHK-HASH-CUT-MID", go=go
            )
            assert (code, sec) == (CODE_IDLE, 0), (
                f"CHK-HASH-CUT-MID FAIL: {name} cut at offset {offset} ({step} after the "
                f"start cut) read code=0x{code:02x} sec_dis={sec}, want Idle "
                f"0x{CODE_IDLE:02x} and 0"
            )
            self.logger.info(
                "CHK-HASH-CUT-MID PASS: %s cut at offset %d, %d cycles after the start cut, "
                "reads Idle 0x%02x sec_dis=0",
                name,
                offset,
                step,
                code,
            )

            if kind != TOKEN_SEC_DISABLE:
                # The same go and cut, moved past the end of the hash: the hash the
                # go starts completes, and the retained Match holds over the reset.
                # A completed SEC_DIS match would hold sensing off, so SEC_DIS has
                # no such cut.
                late_cut = start + _CUT_PAST_END_SHIFT
                code, sec = await self._cut_once(
                    kind, ch, name, legal, late_cut, "CTRL-HASH-CUT-RUNS", go=go
                )
                assert (code, sec) == (TOKEN_MATCH, 0), (
                    f"CTRL-HASH-CUT-RUNS FAIL: {name} cut at offset {late_cut} read "
                    f"code=0x{code:02x} sec_dis={sec}, want the retained Match "
                    f"0x{TOKEN_MATCH:02x} and 0"
                )
                self.logger.info(
                    "CTRL-HASH-CUT-RUNS PASS: %s cut at offset %d, after the hash ends, "
                    "reads the retained Match 0x%02x",
                    name,
                    late_cut,
                    code,
                )

            # Golden: SHA-256 (FIPS 180-4) of the legal token, staged in the OTP
            # image for the RMA channels and bound by the bench for SEC_DIS.
            good = SepRmaTokenMatchSeq(kind, legal, read_first=True)
            await self.start_seq(good)
            self._check_go_idle(good, f"{name} legal hash after the cuts")
            sec_on = self._sec_dis()
            want_on = 1 if kind == TOKEN_SEC_DISABLE else 0
            assert good.match_code == TOKEN_MATCH and sec_on == want_on, (
                f"CHK-HASH-CUT-RECOVER FAIL: {name} legal hash after the cuts code="
                f"0x{good.match_code:02x} sec_dis={sec_on}, want Match 0x{TOKEN_MATCH:02x} "
                f"and {want_on}"
            )
            sec_off = 0
            if kind == TOKEN_SEC_DISABLE:
                drop = SepRmaTokenMatchSeq(kind, legal ^ 1, read_first=True)
                await self.start_seq(drop)
                self._check_go_idle(drop, f"{name} wrong-token hash after the match")
                sec_off = self._sec_dis()
                assert drop.match_code == TOKEN_MISMATCH and sec_off == 0, (
                    f"CHK-HASH-CUT-RECOVER FAIL: {name} wrong-token hash after the match "
                    f"code=0x{drop.match_code:02x} sec_dis={sec_off}, want Mismatch "
                    f"0x{TOKEN_MISMATCH:02x} and 0"
                )
            self.logger.info(
                "CHK-HASH-CUT-RECOVER PASS: %s legal hash after the cuts code=0x%02x "
                "sec_dis=%d; after a wrong-token hash sec_dis=%d",
                name,
                good.match_code,
                sec_on,
                sec_off,
            )

    async def run_scenario(self) -> None:
        cfg = SepRmaTokenCfg(self.random_seed())
        self.logger.info("rma token RANDCFG: %s", cfg.summary())

        # t=0 OTP load is staged by cocotb/dv_sim_prestage.py via SepRmaTokenCfg.
        image = self.select_efuse_image(lc_raw=LC_PROD, fixed=cfg.image_fixed())
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lc(image, LC_PROD, "prod-baseline")

        await self._mismatch_then_match(image, TOKEN_RMA_SIP, cfg.sip_token)
        await self._rma_spare_program(image, cfg.seed)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lc(image, image.lc_raw(), "post-spare")
        await self._mismatch_then_match(image, TOKEN_RMA_CHIPLET, cfg.chiplet_token)

        self.logger.info(
            "INFO-RANDCFG: SIP and CHIPLET match+mismatch walked; tokens from seed %d", cfg.seed
        )

        await self._token_fault_path(cfg)
        await self._fault_clears_on_reset(cfg)
        await self._disagree_from_reset(cfg)
        await self._hash_cut(cfg)
        await self._collapse_all_from_reset(cfg)
