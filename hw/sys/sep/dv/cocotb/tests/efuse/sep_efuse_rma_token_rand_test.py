# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An RMA token match updates LC_STATE; a mismatch and a comparator fault do not.

RANDCFG.

A matching token authorizes the LC_STATE OTP bit and the resense shows the
new lifecycle code plus the spec-derived FEAT_CTRL. Before each program the test
expects refused, ``EFUSE_PROGRAM_CTRL`` reads ``program_done`` 0 and
``program_status`` 0 at ``site=mismatch``, and at least one of them 0 at
``site=rehash`` (CTRL-PROG-FRESH), so the refusal read at done comes from that
go and not from the done and status an earlier refusal left set. After the match, a hash of a
wrong token on the same channel gives Mismatch and the program of the LC_STATE bit
returns PROGRAM_ERR (CHK-TOKEN-REHASH-REVOKE, ``token_processing.adoc``: a new start
clears validity); the legal token is then presented again before the program that
lands. That program ends with ``program_status`` 0 on its first go (CHK-MATCH,
``efuse_interface_ctrl.rdl``, ``program_status``). A mismatch does not
match, the program is rejected, and LC/FEAT_CTRL stay at the pre-attempt
golden. Each refused program reads ``program_done`` 1 and ``program_status`` 1,
issues no program command at ``efuse_shim_command_req_o`` and leaves the bit 0 at
``otp_bank_probe_o`` (``efuse_interface_ctrl.rdl:76``,
``otp_fuse_controller.adoc:181-182``); for CHK-TOKEN-REHASH-REVOKE that window also
spans the legal re-match. No document states whether a token-gate refusal sets
``efuse_req_error``, so its value at done is logged (``INFO-RMA-REQ-ERR``); before
the go it must be 0 (``CTRL-MISSING RMA-REQ-ERR-PRE``). Token values come from the run seed. Both SIP and CHIPLET kinds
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
no frontdoor; the bench injects them on the rails of the selected comparator, and
each collapse or disagreement pattern is read back there before the grade
(CTRL-CMP-RAILS). A cold reset clears the sticky fault bits and the interrupt, and the detector re-arms after
it (CHK-FAULT-RESET). At RMA_CHIP_1 a JTAG read of TOKEN_MATCH_FAULT equals the
AXI read (CHK-JTAG-FAULT). Directly after the cold-reset re-sense of
CHK-FAULT-RESET, with LC_STATE sensed from the fuses as RMA_CHIP_1, JTAG reads and
writes ``EFUSE_BANK_INIT_TIME`` in the shim window: the read returns the RDL reset
value, and a written seeded value reads back over JTAG and on the CPU-LSU master
(CHK-JTAG-SHIM-ALLOW-RMA). JTAG then writes the RDL reset value back. Then, after a second cold-reset re-sense shows the
SIP fault bit and the interrupt at 0 (CTRL-DISAGREE-PRE), a two-instance
disagreement sets both (CHK-DISAGREE).

Between the SIP and the CHIPLET walk, with LC_STATE at RMA_SIP, one zero bit of
a spare field with no write lock in the image is programmed through
``EFUSE_PROGRAM_CTRL`` (read-back verify on). No document states whether RMA_SIP
accepts that program, so it is logged, not graded (``INFO-PROG-RMA LOG``: the bit
at ``otp_bank_probe_o`` before and after, the bank diff, ``program_status`` and
``efuse_req_error``). The bit as the bank then holds it goes into the image, so
the later senses compare every other shadow word against the image. A resense
follows, as after every other program of the leaf, so the CHIPLET walk starts with
``program_done`` and ``program_status`` at 0 (``CTRL-PROG-FRESH`` requires both 0
before each ``site=mismatch`` program).

In the CHIPLET walk, after the legal re-match and before the program that lands,
the bench forces the guard copy of the sensed LC_STATE bit 1 pair to 2'b11 (a broken
pair that decodes level 1). No document states whether the program of the chiplet
bit is refused with a broken sensed pair, so it is logged, not graded
(``OBS-EFUSE-SIP-SIGINT-PROG LOG``: ``program_status``, ``efuse_req_error`` and the
bank bit before and after). If the bit lands, the walk skips its own program of that
bit (``INFO-SIP-SIGINT-LANDED``). A read of an unlocked spare word under the same force
completes with the image word, and a set ``efuse_req_error`` clears by
write-one-to-clear (CHK-EFUSE-SIP-SIGINT-READ). CTRL-EFUSE-SIP-SIGINT-TERM reads level
1 and the integrity error at the guard on every forced clock.

After the disagreement check, a cold reset cuts a hash in progress on each of
the three token channels (RMA_SIP, RMA_CHIPLET, SEC_DISABLE). Each cut starts
from a completed wrong-token hash (Mismatch held, CTRL-HASH-CUT-HELD, first read
Idle, CTRL-TOKEN-GO-IDLE), writes the legal token words, writes the go bit over
the JTAG AXI-Lite port and asserts ``rst_ni`` a counted number of cycles after
that write's AW and W handshakes, then re-senses. A cut before the start keeps
the held Mismatch; a cut after the start and before the hash ends reads Idle,
because a start clears the digest validity and reset does not restore it
(``hw/sys/sep/doc/token_processing.adoc``, Token Matching Mechanism and Token
Submission). Before each go the eight legal words are read back
(CTRL-HASH-CUT-WORDS). The offset walks up from 0 until the first Idle, which is
the cut in the one cycle after the start (CHK-HASH-CUT-START); a second cut at a
seeded offset 1 to 8 cycles later also reads Idle (CHK-HASH-CUT-MID; by the
feeder timing that range lies while the token words stream, which is not
graded). Neither half-hashed legal token gives a Match or turns SEC_DIS on. On
the RMA channels the same go cut after the hash ends reads the retained Match
(CTRL-HASH-CUT-RUNS), so the go starts a hash that runs. A full legal hash
afterwards matches the FIPS 180-4 digest and, on SEC_DISABLE, a wrong-token hash
drops SEC_DIS again (CHK-HASH-CUT-RECOVER).

Last, each comparator in turn gets a cold-reset re-sense and a finished compare
with the inject off, first read Idle (CTRL-TOKEN-GO-IDLE), which leaves its fault
bit and the interrupt at 0 (CTRL-COLLAPSE-ALL-PRE), and all three of its copies
collapse with no new go: RMA_SIP and SEC_DISABLE at the rail level the seed
draws, RMA_CHIPLET at the other level. The rails read back 00,00,00 or 11,11,11
(CTRL-CMP-RAILS). The copies still agree, so only the
collapsed-pair detector can raise the fault: each collapse gives 6'b111111,
exactly its own fault bit and the interrupt (CHK-COLLAPSE-ALL).

CHK-LC-FEAT grades the LC_STATE shadow and LCC FEAT_CTRL after every re-sense:
the PROD baseline, each walk re-sense, every cold-reset re-sense and every
hash-cut re-sense. Each of these re-senses holds no SEC_DIS match (no cut
completes a SEC_DIS hash), so the FEAT_CTRL golden takes SEC_DIS deasserted.

The valid SIP retry after the collapse, the hash before each common-mode inject,
the compare before each all-copies collapse, the wrong-token hash before each
hash cut and each presentation of CHK-HASH-CUT-RECOVER read the match status once
right after the go write's response, with no clock wait, and that read must be
Idle ``0x00`` (CTRL-TOKEN-GO-IDLE): a start clears the retained digest validity,
so the comparison returns Idle while the new digest is unavailable
(``hw/sys/sep/doc/token_processing.adoc:109-111``). The code each of these
presentations returns is therefore the result of its own go.

The end-to-end LC stitch is graded by lcc/sep_efuse_lcc_lc_state_stitch_test.
Real fuse sense. Starts in PROD so the SIP then CHIPLET walk is W1S-legal.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_efuse_bank_watch import (
    SepEfuseBank,
    SepShimCmdMonitor,
    WatchMark,
    bank_diff,
    diff_log,
)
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
    field_n_words,
    field_word,
    read_lock_bit,
    write_lock_bit,
    zero_bits,
)
from env.sep_fabric_common import RESP_DECERR, resp_name
from env.sep_lcc_golden import LC_PROD, LC_RMA_CHIP_1, lc_state_name
from env.sep_pair_inject import SepPairInject
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import RESP_OKAY
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, RegBlock
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_efuse_direct_read_seq import sep_efuse_direct_read_seq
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
_LOCKS_BITS = field_n_words("LOCKS") * 32
# (p, n) of comparator copies 0, 1, 2 under each fault inject (docs/SEP_TB_ARCH.adoc,
# Token-comparator fault inject).
_CMP_RAILS = {
    TOKEN_CMP_INJECT_COLLAPSE: "00,10,10",
    TOKEN_CMP_INJECT_DISAGREE: "01,10,10",
    TOKEN_CMP_INJECT_COLLAPSE_ALL_LOW: "00,00,00",
    TOKEN_CMP_INJECT_COLLAPSE_ALL_HIGH: "11,11,11",
}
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
# Sensed RMA SiP pair inject at the guard: {diff_n, diff_p} 2'b01 is LC_STATE bit 1
# sensed set, 2'b11 is a broken pair that decodes level 1. efuse_rma_sip_dec_o packs
# {pair, level, sigint}.
_SIP_PAIR_SET = 0b01
_SIP_PAIR_BROKEN = 0b11
_SIP_DEC_SET = (_SIP_PAIR_SET << 2) | 0b10
_SIP_DEC_BROKEN = (_SIP_PAIR_BROKEN << 2) | 0b11
# The read word draw of the sensed-SiP leg uses its own salted stream.
_SIP_SIGINT_SALT = 0x5349_4753
_READ_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "read_done")
_READ_STATUS = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_CTRL", "read_status")
_SHIM = RegBlock("SEP_EXTERNAL_EFUSE_SHIM_CTRL")
_SHIM_ADDR = _SHIM.addr("EFUSE_BANK_INIT_TIME")
_SHIM_RESET = _SHIM.reset("EFUSE_BANK_INIT_TIME")
# The shim write value uses its own salted stream. It is above the reset value, so the
# register never holds an init time shorter than the reset one, and below this bound.
_SHIM_ALLOW_SALT = 0x5348_524D
_SHIM_WDATA_BOUND = 1 << 16
# Negative controls of the sensed-SiP leg (scratch runs only, never in a testlist):
# legal = value 2'b01 (SiP RMA set), level0 = value 2'b00, read_refuse = the read go
# with read_enable clear.
_NEG_SIP_SIGINT = "sep_neg_sip_sigint"
# (match-seq kind, token-plan channel, name) of each hash-cut channel.
_CUT_CHANNELS = (
    (TOKEN_RMA_SIP, CH_SIP, "RMA_SIP"),
    (TOKEN_RMA_CHIPLET, CH_CHIPLET, "RMA_CHIPLET"),
    (TOKEN_SEC_DISABLE, CH_SEC_DIS, "SEC_DISABLE"),
)


_HELD_WANT = "want program_done=1 program_status=1 shim_prog=0 otp_bit=0->0"


@dataclass
class _Refusal:
    """A refused program in flight: the bank and command taps and the status at done."""

    bit: int
    bank: SepEfuseBank
    shim: SepShimCmdMonitor
    mark: WatchMark
    otp_pre: int
    done: int
    status: int


def _write_locked(image: SepEfuseImage, name: str) -> bool:
    """True when the image sets the write lock of field ``name``."""
    slot = SLOT_OF_FIELD.get(name)
    if slot is None:
        return False
    b = write_lock_bit(slot)
    reg, b = ("LOCKS", b) if b < _LOCKS_BITS else ("LOCKS_SPARE", b - _LOCKS_BITS)
    return bool((image.words[field_word(reg) + b // 32] >> (b % 32)) & 1)


def _read_locked(image: SepEfuseImage, name: str) -> bool:
    """True when the image sets the read lock of field ``name``."""
    slot = SLOT_OF_FIELD.get(name)
    if slot is None:
        return False
    b = read_lock_bit(slot)
    reg, b = ("LOCKS", b) if b < _LOCKS_BITS else ("LOCKS_SPARE", b - _LOCKS_BITS)
    return bool((image.words[field_word(reg) + b // 32] >> (b % 32)) & 1)


@pyuvm.test()
class sep_efuse_rma_token_rand_test(sep_base_test):
    """Match updates LC; mismatch does not; comparator fault path both ways."""

    required_evidence = ("CHK-EFUSE-SIP-SIGINT-READ", "CHK-JTAG-SHIM-ALLOW-RMA")

    # OTP (word, mask) of the spare bit the RMA_SIP program set, or None.
    _spare_landed: tuple[int, int] | None = None

    async def _check_lc(self, image: SepEfuseImage, raw: int, tag: str) -> None:
        # The image pins SEC_DISABLE clear and no call site holds a SEC_DIS
        # match, so the value is known ahead of the read. Feeding the probe into
        # the golden would let a spuriously asserted security-disable move the
        # expectation with it instead of failing.
        sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        assert sec_dis == 0, (
            f"CHK-LC-FEAT {tag} FAIL: SEC_DIS asserted ({sec_dis}) with no SEC_DIS "
            "match held; the FEAT_CTRL golden below would follow the DUT rather than grade it"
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
            lc_state_name(seq.observed_lc_raw),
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
        refusal = await self._refused_program(bit, name, "mismatch")
        held, held_txt = await self._refusal_held(refusal)
        # The exact mismatch code, not "not a match": the redundancy-fault code
        # is a different contract.
        if not (bad.match_code == TOKEN_MISMATCH and held):
            msg = (
                f"CHK-MISMATCH FAIL: {name} wrong token code=0x{bad.match_code:02x} "
                f"(want 0x{TOKEN_MISMATCH:02x}), LC_STATE bit {bit} {held_txt} ({_HELD_WANT})"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lc(image, before, f"{name}-mismatch")
        self.logger.info(
            "CHK-MISMATCH PASS: %s wrong token code=0x%02x, LC_STATE bit %d %s, LC stayed %s",
            name,
            bad.match_code,
            bit,
            held_txt,
            lc_state_name(before),
        )

        good = SepRmaTokenMatchSeq(kind, token)
        await self.start_seq(good)
        assert good.matched is True, (
            f"CTRL-REHASH-REVOKE-MATCH FAIL: {name} legal token code=0x{good.match_code:02x}, "
            f"want Match 0x{TOKEN_MATCH:02x} before the wrong-token re-hash"
        )
        self.logger.info(
            "CTRL-REHASH-REVOKE-MATCH PASS: %s legal token code=0x%02x before the re-hash",
            name,
            good.match_code,
        )
        # token_processing.adoc:52: a new start clears validity, so a wrong-token
        # hash after the match revokes the program authorization.
        rehash = SepRmaTokenMatchSeq(kind, token ^ 1)
        await self.start_seq(rehash)
        await self._check_fresh(bit, name, "rehash")
        refusal = await self._refused_program(bit, name, "rehash")
        # The legal token is presented again before the grade, so the bank and command
        # window also spans the re-match: a refused program that lands late shows here,
        # before the legal program below sets the same bit.
        rematch = SepRmaTokenMatchSeq(kind, token)
        await self.start_seq(rematch)
        held, held_txt = await self._refusal_held(refusal)
        codes = (
            f"legal token code=0x{good.match_code:02x}, "
            f"wrong-token hash code=0x{rehash.match_code:02x}"
        )
        if not (good.match_code == TOKEN_MATCH and rehash.match_code == TOKEN_MISMATCH and held):
            msg = (
                f"CHK-TOKEN-REHASH-REVOKE FAIL: {name} {codes} (want 0x{TOKEN_MATCH:02x} then "
                f"0x{TOKEN_MISMATCH:02x}), LC_STATE bit {bit} {held_txt} ({_HELD_WANT})"
            )
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info(
            "CHK-TOKEN-REHASH-REVOKE PASS: %s %s, LC_STATE bit %d %s", name, codes, bit, held_txt
        )
        assert rematch.matched is True, f"{name} legal token did not match after the re-hash"
        landed = kind == TOKEN_RMA_CHIPLET and await self._sip_sigint_leg(image, bit)
        retries: int | str = "skipped"
        if landed:
            self.logger.info(
                "INFO-SIP-SIGINT-LANDED %s: LC_STATE bit %d already set, program skipped",
                name,
                bit,
            )
        else:
            prog = sep_efuse_otp_program_seq(bit)
            await self.start_seq(prog)
            retries = prog.retry_count
            assert retries == 0, (
                f"CHK-MATCH FAIL: {name} authorized program of LC_STATE bit {bit} ended with "
                f"program_status 1 before it landed (program_retries={retries})"
            )
        image.set_lc_state(after)
        self.write_efuse_image(image)
        await self.resense(max_cycles=_MAX_SENSE_CYCLES)
        await self._check_lc(image, after, f"{name}-match")
        self.logger.info(
            "CHK-MATCH PASS: %s legal token updated LC %s -> %s program_retries=%s",
            name,
            lc_state_name(before),
            lc_state_name(after),
            retries,
        )

    async def _refused_program(self, bit: int, name: str, site: str) -> _Refusal:
        """One program of ``bit`` that the token gate must refuse; returns its observables.

        A refused request issues no command and completes at once with ``program_done``
        1 and ``program_status`` 1 (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:76``),
        and only a match allows the program of ``LC_STATE`` bits 1 and 2
        (``hw/sys/sep/doc/otp_fuse_controller.adoc:181-182``), so the fuse bit stays 0. The
        caller grades these with :meth:`_refusal_held`. ``program_done`` and
        ``program_status`` are read-only and a refused go leaves them set, so
        CTRL-PROG-FRESH before the go makes the values at done belong to this go.

        No document states whether a token-gate refusal sets ``efuse_req_error``
        (``efuse_interface_ctrl.rdl:24`` names a read lock or a program lock), so its
        value at done is logged (``INFO-RMA-REQ-ERR``). Before the go it must be 0
        (``CTRL-MISSING RMA-REQ-ERR-PRE``): with the bit set every request completes at
        once with done 1 and status 1 (``efuse_interface_ctrl.rdl:102``), which reads
        the same as a token refusal. A set bit is cleared by write-one-to-clear before
        the next request.
        """
        dut = cocotb.top
        bank = SepEfuseBank(dut)
        shim = SepShimCmdMonitor(dut).start()
        try:
            mark = shim.mark()
            pre = bank.read()
            label = f"{name}_{site}"
            err_pre = int(bool(await self._iface_status(f"{label}_st_pre") & _REQ_ERROR))
            if err_pre:
                msg = f"CTRL-MISSING RMA-REQ-ERR-PRE: {label} efuse_req_error 1 before the go"
                self.logger.error(msg)
                raise AssertionError(msg)
            prog = sep_efuse_otp_program_once_seq(bit)
            await self.start_seq(prog)
            status = prog.status or 0
            err_done = int(bool(await self._iface_status(f"{label}_st_done") & _REQ_ERROR))
            self.logger.info(
                "INFO-RMA-REQ-ERR seed=%d ch=%s site=%s bit=%d efuse_req_error=%d->%d",
                self.random_seed(),
                name,
                site,
                bit,
                err_pre,
                err_done,
            )
            if err_done:
                clr = SepAxiAccessSeq(
                    f"{label}_err_clear", op=SepAxiOp.WRITE, addr=_IF_STATUS, wdata=_REQ_ERROR_CLEAR
                )
                await self.start_seq(clr)
                if await self._iface_status(f"{label}_st_clr") & _REQ_ERROR:
                    msg = f"CTRL-MISSING RMA-REQ-ERR-CLEAR: {label} efuse_req_error 1 after its W1C"
                    self.logger.error(msg)
                    raise AssertionError(msg)
        except BaseException:
            await shim.stop()
            raise
        return _Refusal(
            bit=bit,
            bank=bank,
            shim=shim,
            mark=mark,
            otp_pre=(pre[bit >> 5] >> (bit & 31)) & 1,
            done=int(bool(status & _PROGRAM_DONE)),
            status=int(bool(status & _PROGRAM_STATUS)),
        )

    async def _refusal_held(self, r: _Refusal) -> tuple[bool, str]:
        """Grade a refusal from :meth:`_refused_program` up to now: ``program_done`` 1,
        ``program_status`` 1, no program command at ``efuse_shim_command_req_o`` and
        the bit at ``otp_bank_probe_o`` 0 before the go and now."""
        progs = len(r.shim.programs_since(r.mark))
        await r.shim.stop()
        post = r.bank.read()
        otp_post = (post[r.bit >> 5] >> (r.bit & 31)) & 1
        ok = r.done == 1 and r.status == 1 and progs == 0 and r.otp_pre == 0 and otp_post == 0
        txt = (
            f"program_done={r.done} program_status={r.status} shim_prog={progs} "
            f"otp_bit={r.otp_pre}->{otp_post}"
        )
        return ok, txt

    async def _iface_status(self, label: str) -> int:
        st = SepAxiAccessSeq(label, op=SepAxiOp.READ, addr=_IF_STATUS)
        await self.start_seq(st)
        assert st.resp_ok, f"{label}: EFUSE_INTERFACE_CTRL_STATUS read not OKAY"
        return st.rdata

    async def _sip_sigint_leg(self, image: SepEfuseImage, bit: int) -> bool:
        """OBS-EFUSE-SIP-SIGINT-PROG and CHK-EFUSE-SIP-SIGINT-READ: a broken sensed SiP pair.

        LC_STATE is RMA_SIP and the RMA_CHIPLET token matches, so only the sensed-SiP
        term of the guard decides the program of the chiplet bit. The bench forces the
        guard copy of the sensed LC_STATE bit 1 pair to 2'b11 (eFuse guard sensed RMA
        SiP pair inject, ``docs/SEP_TB_ARCH.adoc``): it decodes level 1 with an
        integrity error. A program of the chiplet bit "requires the SiP RMA bit to have
        been set in the fuses at the last sense"
        (``hw/sys/sep/doc/token_processing.adoc:183-184``); the fuses hold it set, and no
        document states the outcome with a broken sensed pair, so the program outcome
        is logged, not graded. With the pair still forced, a read of an unlocked spare
        word completes with ``read_done`` 1, ``read_status`` 0 and the image word
        (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:115``: a read is refused only with
        ``read_enable`` clear, out of bounds, or locked or blocked), and a set
        ``efuse_req_error`` reads 0 after its write-one-to-clear and after the read.
        Returns True when the program set the bank bit.
        """
        dut = cocotb.top
        seed = self.random_seed()
        neg = cocotb.plusargs.get(_NEG_SIP_SIGINT, "")
        value = {"legal": _SIP_PAIR_SET, "level0": 0b00}.get(neg, _SIP_PAIR_BROKEN)
        cands = [
            (f, w)
            for f in SPARE_FIELDS
            if not _read_locked(image, f)
            for w in range(field_n_words(f))
        ]
        if not cands:
            msg = f"CTRL-MISSING EFUSE-SIP-SIGINT-READ seed={seed} no unlocked spare word"
            self.logger.error(msg)
            raise AssertionError(msg)
        f, w = SepSeededRng(seed ^ _SIP_SIGINT_SALT).choice(cands)
        word = field_word(f) + w
        self.logger.info(
            "INFO-DRAW sip_sigint: seed=%d value=0b%s read_field=%s read_word=%d neg=%s",
            seed,
            format(value, "02b"),
            f,
            word,
            neg or "none",
        )

        def taps() -> tuple[int]:
            return (self.rd(dut.efuse_rma_sip_dec_o),)

        dut.efuse_rma_sip_inject_i.value = 0
        bank = SepEfuseBank(dut)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        (dec_pre,) = taps()
        await NextTimeStep()
        pre = bank.read()
        otp_pre = (pre[bit >> 5] >> (bit & 31)) & 1
        err_pre = int(bool(await self._iface_status("sip_sigint_st_pre") & _REQ_ERROR))
        pre_txt = (
            f"seed={seed} dec=0b{dec_pre:04b} want=0b{_SIP_DEC_SET:04b} otp_bit{bit}={otp_pre} "
            f"efuse_req_error={err_pre}"
        )
        if dec_pre != _SIP_DEC_SET or otp_pre or err_pre:
            msg = f"CTRL-MISSING EFUSE-SIP-SIGINT-PRE {pre_txt}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CTRL-EFUSE-SIP-SIGINT-PRE PASS: %s", pre_txt)

        inj = SepPairInject(dut.efuse_rma_sip_inject_i, dut.efuse_rma_sip_inject_val_i, taps)
        await inj.start(value)
        await inj.hold(1)
        prog = sep_efuse_otp_program_once_seq(bit)
        await self.start_seq(prog)
        post = bank.read()
        otp_post = (post[bit >> 5] >> (bit & 31)) & 1
        err_done = int(bool(await self._iface_status("sip_sigint_st_done") & _REQ_ERROR))
        if err_done:
            clr = SepAxiAccessSeq(
                "sip_sigint_err_clear", op=SepAxiOp.WRITE, addr=_IF_STATUS, wdata=_REQ_ERROR_CLEAR
            )
            await self.start_seq(clr)
        err_clr = int(bool(await self._iface_status("sip_sigint_st_clr") & _REQ_ERROR))
        rd = sep_efuse_direct_read_seq(word, check_status=False, read_enable=neg != "read_refuse")
        await self.start_seq(rd)
        err_rd = int(bool(await self._iface_status("sip_sigint_st_rd") & _REQ_ERROR))
        await inj.stop(_SIP_PAIR_SET)
        forced = [t[0] for t in inj.forced()]

        fails = []
        term_txt = (
            f"seed={seed} value=0b{value:02b} forced_clk={len(forced)} "
            f"dec={sorted({f'{d:04b}' for d in forced})} want=0b{_SIP_DEC_BROKEN:04b}"
        )
        if not forced:
            fails.append(f"CTRL-MISSING EFUSE-SIP-SIGINT-TERM {term_txt}")
        elif any(d != _SIP_DEC_BROKEN for d in forced):
            fails.append(f"CTRL-EFUSE-SIP-SIGINT-TERM FAIL: {term_txt}")
        else:
            self.logger.info("CTRL-EFUSE-SIP-SIGINT-TERM PASS: %s", term_txt)
        self.logger.info(
            "OBS-EFUSE-SIP-SIGINT-PROG LOG seed=%d bit=%d program_status=%d "
            "efuse_req_error=%d otp_before=%d otp_after=%d",
            seed,
            bit,
            int(bool(prog.program_err)),
            err_done,
            otp_pre,
            otp_post,
        )
        st = rd.status if rd.status is not None else 0
        got = (rd.rdata or 0) & 0xFFFF_FFFF
        rd_txt = (
            f"seed={seed} field={f} word={word} read_done={int(bool(st & _READ_DONE))} "
            f"read_status={int(bool(st & _READ_STATUS))} data=0x{got:08x} "
            f"image=0x{image.words[word]:08x} "
            f"efuse_req_error_after_w1c={err_clr if err_done else 'none'} "
            f"efuse_req_error={err_rd}"
        )
        rd_ok = st & _READ_DONE and not st & _READ_STATUS and got == image.words[word]
        if rd_ok and not err_clr and not err_rd:
            self.logger.info("CHK-EFUSE-SIP-SIGINT-READ PASS: %s", rd_txt)
        else:
            fails.append(f"CHK-EFUSE-SIP-SIGINT-READ FAIL: {rd_txt}")
        for line in fails:
            self.logger.error(line)
        if fails:
            raise AssertionError("; ".join(fails))
        return bool(otp_post)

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
            self.logger.info("INFO-PROG-RMA LOG seed=%d lc=%s candidates=0 programmed=0", seed, lc)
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
            "INFO-PROG-RMA LOG seed=%d lc=%s field=%s word=%d bit=%d addr=%d otp_before=%d "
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
        answers OKAY or SLVERR to that write, so INFO-FAULT-WR-RESP logs the code.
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
            "INFO-FAULT-WR-RESP: TOKEN_MATCH_FAULT write 0x%08x BRESP=%s chk=CHK-FAULT-WR-RESP "
            "(OKAY or SLVERR not stated)",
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

    async def _present_kind(self, kind: int, token: int, idle_where: str | None = None) -> int:
        """Present ``token`` and return its terminal code.

        ``idle_where`` names the presentation and adds CTRL-TOKEN-GO-IDLE. Use it only
        with the inject off: forced rails read non-Idle while no comparison is valid.
        """
        seq = SepRmaTokenMatchSeq(kind, token, read_first=idle_where is not None)
        await self.start_seq(seq)
        # The sequence raises if the status never settles, so reaching here means
        # a terminal code was observed.
        assert seq.match_code in (TOKEN_MATCH, TOKEN_MISMATCH, TOKEN_ERROR), (
            f"token kind {kind} settled on 0x{seq.match_code:02x}, which is not a "
            "defined match status code"
        )
        if idle_where is not None:
            self._check_go_idle(seq, idle_where)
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

    async def _inject_fault(self, mode: int, sel: int, name: str) -> str:
        """Drive a fault pattern and require it on the gated rails (CTRL-CMP-RAILS)."""
        await self._set_inject(mode, sel)
        lsb = 3 * sel
        p = self.rd_known(cocotb.top.token_cmp_match_p_o, 0b111 << lsb) >> lsb
        n = self.rd_known(cocotb.top.token_cmp_match_n_o, 0b111 << lsb) >> lsb
        rails = ",".join(f"{(p >> k) & 1}{(n >> k) & 1}" for k in range(3))
        line = f"{name} rails (p,n of copies 0,1,2)={rails} want {_CMP_RAILS[mode]}"
        if rails != _CMP_RAILS[mode]:
            self.logger.error("CTRL-CMP-RAILS FAIL: %s", line)
            raise AssertionError(f"CTRL-CMP-RAILS FAIL: {line}")
        self.logger.info("CTRL-CMP-RAILS PASS: %s", line)
        return rails

    async def _common_mode_leg(
        self,
        token: int,
        pre_want: int,
        mode: int,
        forced: int,
        pre_ctrl: str,
        ctrl: str,
        chk: str,
    ) -> None:
        """Force a unanimous legal pair on a finished RMA_SIP compare; grade no fault.

        The pair rules hold when comparison is valid
        (``token_processing.adoc:133-134``), so the fault check means something
        only on a valid comparison. A terminal code proves one (Idle ``0x00`` is
        no valid comparison, ``:119``), and it holds until the next go. The
        token is presented with the inject off and its first status read must be Idle
        (CTRL-TOKEN-GO-IDLE); its hash code and a separate status read must both be
        ``pre_want`` (``pre_ctrl``), so the comparator holds a fresh digest of the
        token. Then the inject forces the other legal code with no new go. A status read
        equal to the forced code proves the forced pair reached the gated rails of a
        valid comparison (``ctrl``); FAULT and irq39 are then read with the inject held.
        """
        pre = await self._present_kind(
            TOKEN_RMA_SIP, token, f"RMA_SIP hash before common-mode inject, want 0x{pre_want:02x}"
        )
        held = SepRmaTokenStatusSeq(TOKEN_RMA_SIP)
        await self.start_seq(held)
        line = (
            f"inject off, hash code=0x{pre:02x} status read=0x{held.match_code:02x} "
            f"want 0x{pre_want:02x}"
        )
        if pre != pre_want or held.match_code != pre_want:
            msg = f"CTRL-MISSING {pre_ctrl.removeprefix('CTRL-')} {line}"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("%s PASS: %s", pre_ctrl, line)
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
            "%s PASS: unanimous legal pair code=0x%02x on a valid comparison -> "
            "FAULT=0x%08x irq39=%d",
            chk,
            status.match_code,
            fault,
            irq,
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
            "CTRL-COMMON-MODE-PRE",
            "CTRL-COMMON-MODE-VLD",
            "CHK-COMMON-MODE",
        )
        await self._common_mode_leg(
            sip_token ^ 1,
            TOKEN_MISMATCH,
            TOKEN_CMP_INJECT_COMMON_MATCH,
            TOKEN_MATCH,
            "CTRL-COMMON-MODE-MATCH-PRE",
            "CTRL-COMMON-MODE-MATCH-VLD",
            "CHK-COMMON-MODE-MATCH",
        )

        rails = await self._inject_fault(TOKEN_CMP_INJECT_COLLAPSE, TOKEN_CMP_SEL_SIP, "RMA_SIP")
        code = await self._present_sip(sip_token)
        fault = await self._rd_fault()
        irq = self._irq39()
        assert code == TOKEN_ERROR, (
            f"CHK-COLLAPSE FAIL: one-copy collapsed pair rails={rails} must force 6'b111111, "
            f"got 0x{code:02x}"
        )
        assert fault & FAULT_RMA_SIP, (
            f"CHK-COLLAPSE FAIL: one-copy collapse rails={rails} did not set SIP fault: 0x{fault:x}"
        )
        all_three = FAULT_RMA_SIP | FAULT_RMA_CHIPLET | FAULT_SEC_DISABLE
        fault_after_sip = fault & all_three
        assert fault_after_sip == FAULT_RMA_SIP, (
            f"CHK-WHICH-TOKEN FAIL: FAULT=0x{fault:08x} after the SIP collapse; of "
            f"0x{all_three:08x} only SIP bit0 (0x{FAULT_RMA_SIP:08x}) may be set"
        )
        assert irq == 1, "collapse did not raise sep_internal_interrupts[39]"
        self.logger.info(
            "CHK-COLLAPSE PASS: collapsed pair in one copy rails=%s -> code=0x%02x "
            "FAULT=0x%08x irq39=%d",
            rails,
            code,
            fault,
            irq,
        )
        self.logger.info("CHK-ERROR-CODE PASS: every match-status bit is 1 (0x%02x)", code)
        self.logger.info("CHK-IRQ-39 PASS: sep_internal_interrupts[39]=%d (PIC source 40)", irq)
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

        await self._inject_fault(TOKEN_CMP_INJECT_COLLAPSE, TOKEN_CMP_SEL_CHIPLET, "RMA_CHIPLET")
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

        await self._inject_fault(TOKEN_CMP_INJECT_COLLAPSE, TOKEN_CMP_SEL_SEC, "SEC_DISABLE")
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

    async def _cold_resense(self, cfg: SepRmaTokenCfg, tag: str) -> SepEfuseImage:
        """Drop any comparator injection, cold-reset re-sense at RMA_CHIP_1 and
        grade CHK-LC-FEAT. Returns the staged image."""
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
        await self._check_lc(image, LC_RMA_CHIP_1, f"cold-resense-{tag}")
        return image

    async def _disagree_from_reset(self, cfg: SepRmaTokenCfg) -> SepEfuseImage:
        """A two-instance disagreement sets the SIP fault bit and raises irq39.

        Runs from a cold-reset re-sense, so both start at 0 and the 0 -> 1
        change follows the disagreement. Returns the image the re-sense staged.
        """
        image = await self._cold_resense(cfg, "disagree")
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
        rails = await self._inject_fault(TOKEN_CMP_INJECT_DISAGREE, TOKEN_CMP_SEL_SIP, "RMA_SIP")
        code = await self._present_sip(cfg.sip_token)
        fault = await self._rd_fault()
        irq = self._irq39()
        await self._set_inject(TOKEN_CMP_INJECT_OFF)
        assert code == TOKEN_ERROR and fault & FAULT_RMA_SIP and irq == 1, (
            f"CHK-DISAGREE FAIL: instance disagree rails={rails} -> code=0x{code:02x} "
            f"(want 0x{TOKEN_ERROR:02x}), FAULT 0x{fault_pre:08x} -> 0x{fault:08x} (want bit0 "
            f"0x{FAULT_RMA_SIP:08x} set), irq39 {irq_pre} -> {irq} (want 1)"
        )
        self.logger.info(
            "CHK-DISAGREE PASS: instance disagree rails=%s -> code=0x%02x "
            "FAULT 0x%08x -> 0x%08x irq39 %d -> %d",
            rails,
            code,
            fault_pre,
            fault,
            irq_pre,
            irq,
        )
        return image

    async def _collapse_all_from_reset(self, cfg: SepRmaTokenCfg) -> None:
        """A collapse of all three copies raises the fault with no disagreement.

        The three copies agree, so only the collapsed-pair detector can raise the
        fault. Each comparator gets its own cold-reset re-sense, so its fault
        bit and the interrupt start at 0. RMA_SIP and SEC_DISABLE collapse at
        the rail level the seed draws and RMA_CHIPLET at the other level. The
        rails read back 00,00,00 or 11,11,11 (CTRL-CMP-RAILS). Each collapse is
        forced on a finished compare with no new go, so the comparison is valid
        when the rails collapse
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
            await self._cold_resense(cfg, f"collapse-all-{name}")
            pre = await self._present_kind(
                kind, token, f"{name} compare before the all-copies collapse"
            )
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
            rails = await self._inject_fault(mode, sel, name)
            status = SepRmaTokenStatusSeq(kind)
            await self.start_seq(status)
            code = status.match_code
            fault = await self._rd_fault()
            irq = self._irq39()
            await self._set_inject(TOKEN_CMP_INJECT_OFF)
            if code != TOKEN_ERROR or (fault & all_three) != want or irq != 1:
                msg = (
                    f"{name} compare finished at 0x{pre:02x}, then all three copies collapsed, "
                    f"rails={rails}, with no new go -> code=0x{code:02x} "
                    f"(want 0x{TOKEN_ERROR:02x}), FAULT=0x{fault:08x} (want 0x{want:08x} of "
                    f"0x{all_three:08x}), irq39={irq} (want 1)"
                )
                self.logger.error("CHK-COLLAPSE-ALL FAIL: %s", msg)
                raise AssertionError(f"CHK-COLLAPSE-ALL FAIL: {msg}")
            self.logger.info(
                "CHK-COLLAPSE-ALL PASS: %s compare finished at 0x%02x, then all three copies "
                "collapsed, rails=%s, with no new go -> code=0x%02x FAULT=0x%08x irq39=%d",
                name,
                pre,
                rails,
                code,
                fault,
                irq,
            )

    async def _jtag_shim_allow_rma(self) -> None:
        """CHK-JTAG-SHIM-ALLOW-RMA: JTAG reaches the shim window in RMA_CHIPLET.

        In every LC_STATE except TEST_DEV and RMA_CHIPLET, JTAG may reach only the token
        block, and every other JTAG access, the SHIM included, answers SLVERR with
        ``0xBADCAB1E`` (``hw/sys/sep/doc/otp_fuse_controller.adoc:157-168``). The caller
        has sensed RMA_CHIP_1, so each JTAG access here answers OKAY.
        ``EFUSE_BANK_INIT_TIME`` is ``sw = rw`` with reset 0x20
        (``hw/ip/efuse/dv/models/regs/efuse_shim_ctrl.rdl:15-18``): the first JTAG read
        returns the reset value, and after the JTAG write of a drawn value the CPU-LSU
        read, which does not use the JTAG port, and a JTAG read return that value. The
        restore write returns the register to the reset value before the next fuse command.
        """
        seed = self.random_seed()
        wdata = SepSeededRng(seed ^ _SHIM_ALLOW_SALT).randrange(_SHIM_RESET + 1, _SHIM_WDATA_BOUND)
        rd_resp, rdata = await self.jtag_axil_op(write=False, addr=_SHIM_ADDR)
        wr_resp, _ = await self.jtag_axil_op(write=True, addr=_SHIM_ADDR, wdata=wdata)
        lsu = SepAxiAccessSeq(
            "shim_allow_rma_lsu_rd",
            op=SepAxiOp.READ,
            addr=_SHIM_ADDR,
            size=2,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(lsu)
        lsu_resp, lsu_data = int(lsu.resp_code), lsu.rdata & 0xFFFF_FFFF
        back_resp, back = await self.jtag_axil_op(write=False, addr=_SHIM_ADDR)
        restore_resp, _ = await self.jtag_axil_op(write=True, addr=_SHIM_ADDR, wdata=_SHIM_RESET)
        end_resp, end = await self.jtag_axil_op(write=False, addr=_SHIM_ADDR)
        line = (
            f"seed={seed} lc=RMA_CHIP_1 addr=0x{_SHIM_ADDR:08x} rd_resp={rd_resp} "
            f"rdata=0x{rdata:08x} reset=0x{_SHIM_RESET:08x} wr_resp={wr_resp} "
            f"wdata=0x{wdata:08x} lsu_resp={lsu_resp} lsu_rdata=0x{lsu_data:08x} "
            f"back_resp={back_resp} back=0x{back:08x} restore_resp={restore_resp} "
            f"end_resp={end_resp} end=0x{end:08x}"
        )
        resps = (rd_resp, wr_resp, lsu_resp, back_resp, restore_resp, end_resp)
        if any(r != RESP_OKAY for r in resps) or (rdata, lsu_data, back, end) != (
            _SHIM_RESET,
            wdata,
            wdata,
            _SHIM_RESET,
        ):
            msg = f"CHK-JTAG-SHIM-ALLOW-RMA FAIL: {line} (want every resp {int(RESP_OKAY)})"
            self.logger.error(msg)
            raise AssertionError(msg)
        self.logger.info("CHK-JTAG-SHIM-ALLOW-RMA PASS: %s", line)

    async def _fault_clears_on_reset(self, cfg: SepRmaTokenCfg) -> None:
        """The sticky fault bits clear on cold reset.

        The phases above prove the bits survive a retry with a valid token,
        which is the tamper-evidence property. They cannot tell that apart from
        a latch that never clears at all: a fault bit wired to a non-resettable
        flop passes every one of them. A cold-reset re-sense and a re-read
        is what separates the two.
        """
        fault_pre = await self._rd_fault()
        assert fault_pre != 0, (
            "reset-clear check needs a latched fault to start from, but "
            "TOKEN_MATCH_FAULT is already 0 -- the phases above left nothing set"
        )
        irq_pre = self._irq39()
        assert irq_pre == 1, (
            "reset-clear check: a fault is latched but the interrupt is low, so "
            "the release below would prove nothing about the interrupt"
        )

        await self._cold_resense(cfg, "fault-reset")
        await self._jtag_shim_allow_rma()

        fault_clr = await self._rd_fault()
        irq_clr = self._irq39()
        assert fault_clr == 0, (
            f"CHK-FAULT-RESET: TOKEN_MATCH_FAULT=0x{fault_clr:08x} after cold reset, "
            "expected 0 -- the sticky latch is not reset-clearable"
        )
        assert irq_clr == 0, (
            "CHK-FAULT-RESET: token-match-fault interrupt still asserted after "
            "cold reset, so the PIC source does not follow the latch"
        )
        # Two zero reads on their own would also pass if the reset had wedged the
        # detector or the CSR read path -- a register block that returns 0 for
        # everything satisfies both. Re-arm once so the phase ends on a zero to
        # one transition rather than on a pair of zeroes.
        await self._inject_fault(TOKEN_CMP_INJECT_COLLAPSE, TOKEN_CMP_SEL_SIP, "RMA_SIP")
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
            "CHK-FAULT-RESET PASS: cold reset FAULT 0x%08x -> 0x%08x irq39 %d -> %d, "
            "re-armed 0x%08x irq39=%d",
            fault_pre,
            fault_clr,
            irq_pre,
            irq_clr,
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
        self,
        kind: int,
        ch: str,
        name: str,
        legal: int,
        offset: int,
        label: str,
        image: SepEfuseImage,
        *,
        go: int,
    ) -> tuple[int, int]:
        """Hold a Mismatch, write the legal words, cut a go at ``offset``, re-sense.

        Returns the channel's match code and the SEC_DIS probe after the re-sense.
        With SEC_DIS deasserted, CHK-LC-FEAT first grades the re-sense against
        ``image`` at RMA_CHIP_1; every caller fails a cut that asserts SEC_DIS.
        """
        prior = SepRmaTokenMatchSeq(kind, legal ^ 1, read_first=True)
        await self.start_seq(prior)
        assert prior.match_code == TOKEN_MISMATCH, (
            f"CTRL-HASH-CUT-HELD FAIL: {name} offset {offset}: the wrong-token hash before the "
            f"cut read 0x{prior.match_code:02x}, want Mismatch 0x{TOKEN_MISMATCH:02x}"
        )
        self._check_go_idle(prior, f"{name} wrong-token hash before the cut at offset {offset}")
        self.logger.info(
            "CTRL-HASH-CUT-HELD PASS: %s offset=%d wrong-token hash before the cut code=0x%02x",
            name,
            offset,
            prior.match_code,
        )
        await self._write_token_words(ch, legal, name, offset)
        b_back = await self._go_then_cut(ch, offset, go)
        # The cuts end the leaf and access only the eFuse token registers, the
        # LC_STATE shadow and FEAT_CTRL, so the re-sense does not wait out the
        # SRAM zeroing, which the next cut restarts.
        try:
            await self.resense(max_cycles=_MAX_SENSE_CYCLES, sram_init=False)
        except AssertionError as exc:
            sec = self.rd(cocotb.top.lcc_security_disable_probe_o, 0x1, allow_unknown=True)
            held = "; a SEC_DIS match holds sensing off" if sec else ""
            raise AssertionError(
                f"{label} FAIL: {name} offset {offset}: re-sense after the cut failed "
                f"(lcc_security_disable_probe_o={sec}){held}: {exc}"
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
        if sec == 0:
            await self._check_lc(image, LC_RMA_CHIP_1, f"{label} {name} offset {offset}")
        return st.match_code, sec

    async def _hash_cut(self, cfg: SepRmaTokenCfg, image: SepEfuseImage) -> None:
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
                    kind, ch, name, legal, d, "CHK-HASH-CUT-START", image, go=go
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
                        "Mismatch code=0x%02x sec_dis=%d",
                        name,
                        d,
                        code,
                        sec,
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
                "offset %d (the cycle after the start) reads Idle 0x%02x sec_dis=%d",
                name,
                start - 1,
                TOKEN_MISMATCH,
                start,
                code,
                sec,
            )

            # Graded: a cut 1 to 8 cycles after the start cut reads Idle. The feeder
            # takes at most one token word per cycle and leaves its stream state
            # only on the eighth, so this range lies in the stream state; that
            # placement is a coverage target, not a graded result.
            step = rng.randrange(1, len(TOKEN_ARRAY_ADDR[ch]) + 1)
            offset = start + step
            code, sec = await self._cut_once(
                kind, ch, name, legal, offset, "CHK-HASH-CUT-MID", image, go=go
            )
            assert (code, sec) == (CODE_IDLE, 0), (
                f"CHK-HASH-CUT-MID FAIL: {name} cut at offset {offset} ({step} after the "
                f"start cut) read code=0x{code:02x} sec_dis={sec}, want Idle "
                f"0x{CODE_IDLE:02x} and 0"
            )
            self.logger.info(
                "CHK-HASH-CUT-MID PASS: %s cut at offset %d, %d cycles after the start cut, "
                "reads Idle 0x%02x sec_dis=%d",
                name,
                offset,
                step,
                code,
                sec,
            )

            if kind != TOKEN_SEC_DISABLE:
                # The same go and cut, moved past the end of the hash: the hash the
                # go starts completes, and the retained Match holds over the reset.
                # A completed SEC_DIS match would hold sensing off, so SEC_DIS has
                # no such cut.
                late_cut = start + _CUT_PAST_END_SHIFT
                code, sec = await self._cut_once(
                    kind, ch, name, legal, late_cut, "CTRL-HASH-CUT-RUNS", image, go=go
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

            # A wrong-token hash first moves the channel to Mismatch, so the legal
            # hash below must run to read Match: the RMA cut above leaves a retained
            # Match.
            pre = SepRmaTokenMatchSeq(kind, legal ^ 1)
            await self.start_seq(pre)
            assert pre.match_code == TOKEN_MISMATCH, (
                f"CTRL-HASH-CUT-RECOVER-PRE FAIL: {name} wrong-token hash after the cuts "
                f"read 0x{pre.match_code:02x}, want Mismatch 0x{TOKEN_MISMATCH:02x}"
            )
            self.logger.info(
                "CTRL-HASH-CUT-RECOVER-PRE PASS: %s wrong-token hash after the cuts reads "
                "Mismatch 0x%02x",
                name,
                pre.match_code,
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
            line = f"{name} legal hash after the cuts code=0x{good.match_code:02x} sec_dis={sec_on}"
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
                line += f"; after a wrong-token hash code=0x{drop.match_code:02x} sec_dis={sec_off}"
            self.logger.info("CHK-HASH-CUT-RECOVER PASS: %s", line)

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
        image = await self._disagree_from_reset(cfg)
        await self._hash_cut(cfg, image)
        await self._collapse_all_from_reset(cfg)
