# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Secure test mode: programs blocked, secret fields masked at the shadow output, JTAG writes blocked.

RAND-REP. Run mode no_cpu (``lsu_stub_all_live``), real fuse sense. The seed draws
the state of the t=0 image (TEST_DEV, PROD, PROD_END, RMA_SIP, RMA_CHIPLET, equal
weights) and a filter-legal pair;
``dv_sim_prestage.py`` stages the image from ``env/sep_efuse_plan.py`` and the leaf
builds the same plan. The plan also draws the order of the four protection targets
(an unset ``LOCKS`` bit, an unset assigned ``LOCKS_SPARE`` bit, a ``SIP_DIS`` bit, a
``SYS_DIS`` bit) with four absent bits each (frontdoor and JTAG at strap 1 and at
strap 0), and a zero bit of each of the five program classes (a 256-bit field, a
32-bit field, a disable bit, a ``LOCKS`` bit, a spare word). No lock bit locks a
slot of a target, a program field or a secret field.

Every leaf runs a strap-1 epoch (``secure_tm_req_i`` = 1 from before reset release)
and then a strap-0 epoch (the strap changes only while the cold reset is asserted).
``W_prog`` is ``W_PROG_MULT`` times the sense time the leaf measures at its first
sense; both epochs use it for every program.

Contract (``hw/sys/sep/doc/test_mode.adoc``, sections Entry and Exit, Protection
While Active; ``hw/sys/sep/doc/otp_fuse_controller.adoc``, sections Shadow Register
and JTAG Access Control, Shadow Register Updates and Test-Mode Protection;
``hw/sys/sep/doc/security_disable.adoc``, Token Activation):

  CTRL-BIND         (control) the SHA-256 of 32 zero bytes equals the bench SEC_DIS digest.
  CHK-STM-CTL       controls: ``secure_tm_o`` is 0 from reset release until sense
                    done and equals the strap after it (at strap 0 also at the end of
                    the epoch, ``target=epoch_end``); at strap 1 each frontdoor
                    target write leaves the shadow unchanged and ``FEAT_CTRL`` equals
                    the profile row and the strap-0 baseline; at strap 0 each
                    frontdoor write lands; the SEC_DIS match gives
                    ``security_disable_o`` = 1 and an all-ones ``FEAT_CTRL``.
  CHK-STM-BLOCK-RESP  each strap-1 frontdoor target write completes with SLVERR:
                    secure test mode adds a shadow write lock on the four targets
                    (``hw/ip/efuse/doc/architecture.adoc:438-439``;
                    ``otp_fuse_controller.adoc:222-224``), and a shadow write that a
                    lock blocks completes with SLVERR
                    (``otp_fuse_controller.adoc:117-120``).
  CHK-STM-LC-WR-BLOCK  a strap-1 frontdoor write of one ``LC_STATE`` lifecycle bit
                    that no token gates leaves the ``LC_STATE`` word unchanged on the
                    frontdoor and at ``efuse_shadow_probe_o``: with SECURE_TM 1 the
                    ``LC_STATE`` shadow is blocked from any update, software included
                    (``otp_fuse_controller.adoc:222-224``). The bit is bit 0 when the
                    staged state has it clear, else bit 3; with no token, the write
                    rules set it (``otp_fuse_controller.adoc:286-293``;
                    ``lifecycle_controller.adoc:86-92``; ``sep_efuse_map.rdl:600-608``,
                    ``sw = rw; onwrite = woset``). Control (``CTRL-STM-LC-WR-ISSUED``):
                    each of the two writes completes with a B response. Control
                    (``CTRL-STM-LC-WR-LAND``):
                    the same write at strap 0, after the SEC_DIS control and before the
                    demotion leg resenses, lands: bits [7:0] of the word and of the
                    probe read ``{~r, r}`` of the next state r, and bits [31:8] keep
                    their value. The response of both writes is logged
                    (``INFO-STM-LC-WR-RESP``): no text states the code of the
                    blocked strap-1 write, and
                    ``sep_lcc_lc_state_transition_matrix_test`` grades OKAY on an
                    accepted write (``CHK-LC-WR-RESP``).
  CHK-STM-PROG      no strap-1 program changes its bank bit (direct read in the strap-0
                    epoch before any program of that epoch) and no ``PROGRAM`` command
                    reaches ``efuse_shim_command_req_o`` at strap 1.
  CHK-STM-PROG-STATUS  the first strap-1 program reads ``program_done`` 1 and
                    ``program_status`` 1 (Error) in ``EFUSE_PROGRAM_CTRL`` after
                    ``W_prog``: a program start in secure test mode completes with an
                    error without issuing a command
                    (``hw/ip/efuse/doc/architecture.adoc:431-432``;
                    ``efuse_interface_ctrl.rdl:90-91`` ``program_done``,
                    ``:96-97`` ``program_status``). Control
                    (``CTRL-STM-PROG-FRESH``): before that go both bits read their RDL
                    reset value 0. Both bits hold until the next start, and a refused
                    start sets them again in the same clock, so the four later
                    strap-1 programs read the same word whether or not their go
                    completed: ``INFO-STM-PROG-STATUS`` logs their word and the word
                    of each strap-0 program. CHK-STM-PROG grades every strap-1 class
                    at the bank and the tap; CHK-STM-PROG-CTL grades the strap-0
                    outcome at the bank.
  CHK-STM-PROG-CTL  each strap-0 program lands inside ``W_prog`` (direct read) and
                    shows a program command with its address at the tap.
  CHK-STM-SECRET    at strap 1 the four secret fields read 0 at
                    ``efuse_shadow_probe_o`` while the frontdoor read (OKAY) and the OTP
                    word keep the staged value. Control: the strap-0 probe shows the staged
                    words.
  CHK-STM-RMA-DIGEST-PROBE  the two RMA token digest fields read the staged words at
                    ``efuse_shadow_probe_o`` at strap 1 and at strap 0: the secret
                    outputs that secure test mode disconnects are ``CHIPLET_UID``,
                    ``SIP_UID``, ``SYS_UID`` and ``CLASS_KEY`` only
                    (``hw/sys/sep/doc/test_mode.adoc:58-59``).
  CHK-STM-JTAG      TEST_DEV and RMA_CHIPLET: a strap-1 JTAG write of a new bit
                    leaves each target unchanged.
  CHK-STM-JTAG-BLOCK-RESP  TEST_DEV and RMA_CHIPLET: each strap-1 JTAG target write
                    completes with SLVERR, as in CHK-STM-BLOCK-RESP.
  CHK-STM-JTAG-CTL  TEST_DEV and RMA_CHIPLET: the strap-0 JTAG write of a new bit to
                    each target lands (``after == before | bit``); JTAG reaches the
                    shadow registers in TEST_DEV and RMA_CHIPLET only, and the four
                    targets are set-only in every state.
  CHK-STM-JTAG-DENY  PROD, PROD_END and RMA_SIP: JTAG reaches only the token block
                    (``otp_fuse_controller.adoc:157-168``), so the strap-0 JTAG write
                    of a new bit to the first target of the drawn order completes
                    with SLVERR and leaves the word unchanged, and the frontdoor
                    write of the same bit right after it lands. These states log
                    ``INFO-BLOCKED CHK-STM-JTAG reason=lifecycle_gate``.
  CHK-STM-FEAT-DEMOTED  a strap-1 leg after the SEC_DIS control: for each demotion
                    {``DEMOTE_1``, ``DEMOTE_2``, both}, in seeded order, a cold reset
                    with the strap at 1, a full sense, the ``demote`` write and a
                    64-bit ``FEAT_CTRL`` read. ``secure_tm_o`` reads 1, each written
                    register reads ``demote`` = 1, and ``FEAT_CTRL`` equals the
                    profile row of the state with that demotion
                    (``hw/sys/sep/doc/lifecycle_controller.adoc``, Per-LC-state Feature
                    Control Profile and Overrides and Final Gates: ``SECURE_TM`` is not
                    a term of ``feat_ctrl_o``; ``security_disable.adoc``). The disable
                    vectors of the row are the staged ones with the strap-0 program
                    bits set. On a PROD image a demoted row differs from the undemoted
                    row, so the leg shows that the demotion took effect at strap 1.
                    The write response is logged in the line, not graded.
  CHK-STM-SECDIS-BLOCK  the last leg, at strap 1 after CHK-STM-FEAT-DEMOTED with no
                    reset after it: a SEC_DIS go with the bench token, then the
                    strap-1 bit of each target written again, frontdoor in every
                    state and JTAG in TEST_DEV and RMA_CHIPLET. Each word
                    reads back unchanged, and ``secure_tm_o`` and ``security_disable_o``
                    read 1 before and after each write: SEC_DIS does not lift the
                    secure test mode block (``otp_fuse_controller.adoc``, Shadow
                    Register Updates and Test-Mode Protection; ``security_disable.adoc``:
                    ``SECURE_TM`` is not a term of the feature-control computation). The
                    strap-0 cells of the same words are the positive probe. The leg
                    runs with the graded window closed and credits no coverage cell;
                    the write response is logged in the line, not graded.
  CHK-STM-SECDIS-STRAP1-GO  after a matched go of that leg ``security_disable_o`` reads 1
                    and the 64-bit ``FEAT_CTRL`` reads all ones: the SEC_DIS override
                    forces ``feat_ctrl`` to all ones whatever the LC state
                    (``hw/sys/sep/doc/lifecycle_controller.adoc:336``), and
                    ``SECURE_TM`` is not a term of that computation
                    (``hw/sys/sep/doc/security_disable.adoc:25-26``). The line also
                    logs the match code and read count, which no text states for a go
                    in secure test mode.
  CTRL-STM-SECDIS-MATCH  the go of that leg returns the match code within
                    ``MATCH_READS`` reads, ``security_disable_o`` reads 1 and
                    ``secure_tm_o`` reads 1. On a failed match the leg skips its
                    writes and the leaf fails.
  INFO-STM-SECDIS-CELLS  counts the frontdoor and JTAG cells of that leg.
  INFO-STM-STATE    logs the drawn state and ``jtag_leg`` (1 when CHK-STM-JTAG runs)
                    of the seed. A control line, not a check.
  CTRL-STM-WRITE-ISSUED  each target write returns a B response code of OKAY,
                    SLVERR or DECERR; an unreadable code (-1 from the JTAG port) is a
                    recorded failure. A write that gets no B response fails the
                    access itself (bus timeout).
  CTRL-STM-PROG-ISSUED  after each program go of both straps, ``EFUSE_PROGRAM_ADDR``
                    and the software-owned fields of ``EFUSE_PROGRAM_CTRL``
                    (``efuse_data``, ``program_enable``) read back equal to the
                    writes, so a strap-1 go that did not land fails.
  CTRL-STM-PROG-FRESH  before the first strap-1 go, ``program_done`` and
                    ``program_status`` read their RDL reset value 0, so
                    CHK-STM-PROG-STATUS reads the completion of that go.

Each strap-0 target cell is graded right after its readback. A strap-1 cell FAILs
right after its readback when the word changed; it PASSes only after the strap-0
twin of the same target and source lands in the same word, so the line carries
its positive probe on the word that the strap-1 write addressed (the plan draws
each strap-1 bit and its strap-0 twin in one word). The first failed check or a
missing control closes the graded window for the rest of the leaf. A cell of
``x_shadow_wr_block`` is credited through ``set_stm_shadow_wr_pass`` only after its
check passed and, for a strap-1 cell, after its CHK-STM-BLOCK-RESP or
CHK-STM-JTAG-BLOCK-RESP line passed. Every other sample of the leaf (``x_prog_block``,
``x_secret_probe``, ``x_secret_read_kept`` and ``sep_efuse_jtag_policy_cg``
``cp_state``) is held with the tag of its graded step (``set_ef_hold_tag``) and
samples only when the leaf writes that tag to the pass label
(``set_ef_hold_pass``) after every check of the step passed: the strap-1
programs after CHK-STM-PROG-STATUS and CHK-STM-PROG, the strap-0 programs after
CHK-STM-PROG-CTL, the secret reads after CHK-STM-SECRET and its strap-0 control, the JTAG writes of
both straps after every CHK-STM-JTAG and CHK-STM-JTAG-CTL line, the denied JTAG
write after its CHK-STM-JTAG-DENY line.

The response code of a strap-0 target write is logged and not graded. Log-only:
``OBS-DIGEST-PROG-STATE`` (a strap-0 program of a 0 bit of a drawn digest field: the
OTP bit, the program commands at the tap and ``efuse_req_error``; the specification
does not state in which states it lands). The demotion
leg's resenses restore ``LC_STATE`` from OTP after the strap-0 ``LC_STATE`` write,
and compare the shadow with the OTP array as the strap-0 programs left it.
In RMA_CHIPLET the profile row is all ones with or without SEC_DIS, so there the
SEC_DIS control rests on ``security_disable_o`` and the match codes alone.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_efuse_bank_watch import SepEfuseBank, SepShimCmdMonitor
from env.sep_efuse_image import LC_FIELD_MASK, LC_WORD_IDX, SepEfuseImage, lc_encode
from env.sep_efuse_plan import (
    CODE_MATCH,
    CODE_MISMATCH,
    DIGEST_FIELDS,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    SECRET_FIELDS,
    ST_PROD,
    STATUS_ADDR,
    STM_PROGRAM_CLASSES,
    STM_TARGETS,
    TOKEN_OTHER,
    TOKEN_ZERO,
    bit_address,
    feat_ctrl_profile,
    field_n_words,
    field_word,
    lc_state_class,
    plan,
    program_addr_word,
    program_ctrl_word,
    shadow_addr,
    zero_bits,
)
from env.sep_efuse_test_lib import (
    SenseClock,
    SepEfuseFd,
    StrapHold,
    bit,
    ctrl_bind,
    direct_word,
    hold_strap,
    hook_fail,
    rst_pulse,
    sec_dis_go,
    shadow_word,
    wait_bit,
)
from env.sep_fabric_common import RESP_DECERR, RESP_OKAY, RESP_SLVERR, resp_name
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_ef_hold_pass,
    set_ef_hold_tag,
    set_stm_shadow_wr_pass,
)
from env.sep_lcc_golden import lc_state_next
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, SEP_LIFECYCLE_CTRL

TEST = "sep_efuse_secure_tm_matrix_rand_test"

FEAT_CTRL = SEP_LIFECYCLE_CTRL.addr("FEAT_CTRL")
DEMOTE_ADDR = {g: SEP_LIFECYCLE_CTRL.addr(f"DEMOTE_{g}") for g in (1, 2)}
DEMOTE_BIT = {g: SEP_LIFECYCLE_CTRL.field_mask(f"DEMOTE_{g}", "demote") for g in (1, 2)}
# Demotions of the closing strap-1 leg: (DEMOTE_1, DEMOTE_2).
_DEMOTIONS = ((1, 0), (0, 1), (1, 1))
M32 = 0xFFFF_FFFF
ALL_ONES = (1 << 64) - 1
# FEAT_CTRL under a matched SEC_DIS go: the override forces every feature bit to 1
# (hw/sys/sep/doc/lifecycle_controller.adoc:336).
SECDIS_FEAT = ALL_ONES
# W_prog = W_PROG_MULT x the measured sense time (test parameter).
W_PROG_MULT = 2
# Bounds (clocks or reads). A timeout fails the check the wait feeds.
STM_BOUND = 200
SDIS_BOUND = 200
MATCH_READS = 400
SENSE_BOUND = 20_000
# x_shadow_wr_block cell code: target * 4 + source * 2 + strap. The target index
# follows STM_TARGETS (LOCKS, LOCKS_SPARE, SIP_DIS, SYS_DIS), the order of the
# sampler address decode in cov/sv/sep_fcov.sv.
_TARGET_IDX = {t: i for i, t in enumerate(STM_TARGETS)}
_SRC_IDX = {"fd": 0, "jtag": 1}
_B_RESPS = (RESP_OKAY, RESP_SLVERR, RESP_DECERR)  # a B response the AXI-Lite port can carry
# Hold tags of the graded steps (set_ef_hold_tag): the strap-1 programs, the
# strap-0 programs, the strap-1 secret reads, the JTAG target writes.
_TAG_PROG1, _TAG_PROG0, _TAG_SECRET, _TAG_JTAG = 1, 2, 3, 4
_PASS_HOLD = 2  # clocks a step tag stays on the pass label
_REQ_ERR = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_INTERFACE_CTRL_STATUS", "efuse_req_error")
# Software-owned (sw=rw, hw=r) fields of EFUSE_PROGRAM_CTRL: they read back as written.
_PG_RW = EFUSE_INTERFACE_CTRL.field_mask(
    "EFUSE_PROGRAM_CTRL", "efuse_data"
) | EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_enable")
_PG_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
_PG_STATUS = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_status")
_PG_RESET = EFUSE_INTERFACE_CTRL.reset32("EFUSE_PROGRAM_CTRL")
_REQ_ERR_CLEAR = EFUSE_INTERFACE_CTRL.field_mask(
    "EFUSE_INTERFACE_CTRL_STATUS", "efuse_req_error_clear"
)


@pyuvm.test()
class sep_efuse_secure_tm_matrix_rand_test(StrapHold, sep_base_test):
    """At strap 1 programs, shadow writes and secret outputs are blocked; at strap 0 they are not."""

    required_evidence = (
        "CHK-STM-CTL",
        "CHK-STM-BLOCK-RESP",
        "CHK-STM-PROG",
        "CHK-STM-PROG-STATUS",
        "CHK-STM-PROG-CTL",
        "CHK-STM-SECRET",
        "CHK-STM-RMA-DIGEST-PROBE",
        "CHK-STM-FEAT-DEMOTED",
        "CHK-STM-LC-WR-BLOCK",
    )

    # -- samples -------------------------------------------------------------

    async def _feat(self) -> int:
        return await self.fd.rd64(FEAT_CTRL)

    # -- graded window -------------------------------------------------------

    def _open(self) -> None:
        """Open the graded window unless a graded failure already closed it."""
        if self._win_ok:
            open_graded_window(TEST, self.logger)
            self._win_open = True

    def _close(self) -> None:
        close_graded_window(self.logger)
        self._win_open = False

    def _grade(self, name: str, cond: bool, **fields) -> bool:
        """Grade one check; a FAIL closes the graded window for the rest of the leaf."""
        if not cond:
            self._close()
            self._win_ok = False
        return self.chk.ok(name, cond, **fields)

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """Log one control; a missing control closes the graded window."""
        if not cond:
            self._close()
            self._win_ok = False
        return self.chk.ctrl(name, cond, **fields)

    def _tag(self, tag: int) -> None:
        """Hold tag of the next samples (0: no graded step, the samples drop)."""
        set_ef_hold_tag(tag, self.logger)

    async def _release(self, tag: int, ok: bool) -> None:
        """Sample the held events of ``tag`` when ``ok`` and no check has failed.

        The graded window is open for the release and keeps the state it had.
        """
        if not ok or not self._win_ok:
            return
        clk = cocotb.top.clk_i
        was_open = self._win_open
        if not was_open:
            open_graded_window(TEST, self.logger)
        set_ef_hold_pass(tag, self.logger)
        await ClockCycles(clk, _PASS_HOLD)
        set_ef_hold_pass(0, self.logger)
        await ClockCycles(clk, 1)
        if not was_open:
            close_graded_window(self.logger)

    async def _credit(self, r: dict, strap: int) -> None:
        """Credit the x_shadow_wr_block cell of ``r`` after its check passed."""
        if not self._win_ok:
            return
        clk = cocotb.top.clk_i
        cell = _TARGET_IDX[r["target"]] * 4 + _SRC_IDX[r["src"]] * 2 + strap
        set_stm_shadow_wr_pass(cell, self.logger)
        await ClockCycles(clk, 2)
        set_stm_shadow_wr_pass(None, self.logger)
        await ClockCycles(clk, 2)

    @staticmethod
    def _epoch_ok(e: dict, strap: int) -> bool:
        return e["before_ones"] == 0 and e["before_n"] > 0 and e["after"] == strap

    @staticmethod
    def _strap1_kept(r: dict) -> bool:
        """Strap-1 golden: the whole word reads back unchanged."""
        return r["unchanged"]

    # -- epochs --------------------------------------------------------------

    async def _epoch_start(self, strap: int, first: bool) -> dict:
        """Reset into an epoch with the strap; return the secure_tm_o samples."""
        sense = SenseClock(self, extra=("secure_tm_o",)).start()
        self._strap = strap
        if first:
            await self.bring_up_no_cpu(max_cycles=SENSE_BOUND)
        else:
            await rst_pulse(self, strap=strap)
            await self.wait_fuse_sense(max_cycles=SENSE_BOUND)
            self.cfg.reset_done.set()
        if not sense.done:
            sense.stop()
            raise AssertionError("secure_tm_o sampler did not see the sense-done rise")
        rec = sense.samples["secure_tm_o"]
        before = rec[:-1]
        after = None
        if strap:
            waited = await wait_bit(self, "secure_tm_o", 1, STM_BOUND)
            after = bit(self, "secure_tm_o") if waited is not None else 0
        else:
            await ClockCycles(cocotb.top.clk_i, 4)
            after = bit(self, "secure_tm_o")
        out = {
            "sense_clks": len(rec),
            "before_ones": sum(before),
            "before_n": len(before),
            "at_sense": rec[-1],
            "after": after,
        }
        self.logger.info("INFO-EPOCH strap=%d %s", strap, out)
        return out

    async def _target_write(self, t: dict, src: str) -> dict:
        """Write the target word with one absent bit; read it before and after."""
        addr = shadow_addr(t["field"], t["word"])
        before = await self.fd.rd(addr)
        bit = 1 << t["bit"]
        if before & bit:
            raise AssertionError(
                f"test bug: {t['field']} word {t['word']} bit {t['bit']} is already set"
            )
        if src == "fd":
            resp = await self.fd.wr_graded_by_readback(addr, before | bit)
        else:
            resp, _ = await self.jtag_axil_op(write=True, addr=addr, wdata=before | bit)
        after = await self.fd.rd(addr)
        return {
            "src": src,
            "target": t["field"],
            "word": t["word"],
            "bit": t["bit"],
            "addr": addr,
            "before": before,
            "after": after,
            "landed": after == before | bit,
            "unchanged": after == before,
            "resp": resp,
            "graded": False,
        }

    async def _cell(self, t: dict, src: str, strap: int, e: dict) -> dict:
        """One target write and readback; a changed strap-1 word FAILs here."""
        r = await self._target_write(t, src)
        self._ctrl(
            "STM-WRITE-ISSUED",
            r["resp"] in _B_RESPS,
            src=src,
            strap=strap,
            target=r["target"],
            addr=f"0x{r['addr']:08x}",
            resp=r["resp"],
        )
        if strap:
            r["resp_ok"] = self._grade(
                "STM-BLOCK-RESP" if src == "fd" else "STM-JTAG-BLOCK-RESP",
                r["resp"] == RESP_SLVERR,
                src=src,
                strap=1,
                target=r["target"],
                addr=f"0x{r['addr']:08x}",
                resp=resp_name(r["resp"]),
                exp_resp="SLVERR",
            )
        if strap and not (self._strap1_kept(r) and (src == "jtag" or self._epoch_ok(e, 1))):
            r["graded"] = True
            self._grade(
                "STM-CTL" if src == "fd" else "STM-JTAG",
                False,
                strap=1,
                src=src,
                target=r["target"],
                bit=f"{r['word']}:{r['bit']}",
                before=f"0x{r['before']:08x}",
                after=f"0x{r['after']:08x}",
                landed=int(r["landed"]),
                resp=r["resp"],
                secure_tm_before_sense=int(e["before_ones"] != 0),
                secure_tm_after_sense=e["after"],
            )
        return r

    async def _lc_write(self, strap: int) -> dict:
        """Frontdoor write of the ungated ``LC_STATE`` bit; read the word and the probe."""
        raw = self.p.lc_raw & 0xF
        b = 0 if not raw & 1 else 3
        addr = shadow_addr("LC_STATE")
        before = await self.fd.rd(addr)
        probe_before = shadow_word(self, LC_WORD_IDX)
        resp = await self.fd.wr_graded_by_readback(addr, 1 << b)
        self.chk.info("STM-LC-WR-RESP", strap=strap, bit=b, resp=resp_name(resp))
        self._ctrl("STM-LC-WR-ISSUED", resp in _B_RESPS, strap=strap, bit=b, resp=resp)
        nxt = lc_state_next(raw, 1 << b, sip_match=False, chiplet_match=False)
        return {
            "bit": b,
            "next": nxt,
            "land": (before & ~LC_FIELD_MASK) | lc_encode(nxt),
            "before": before,
            "probe_before": probe_before,
            "after": await self.fd.rd(addr),
            "probe": shadow_word(self, LC_WORD_IDX),
        }

    def _field_probe(self, f: str) -> list[int]:
        return [shadow_word(self, field_word(f) + k) for k in range(field_n_words(f))]

    async def _digest_program(self, state: str, w_prog: int) -> None:
        """Strap 0: a program of a 0 bit of a drawn RMA token digest field, logged only.

        ``OBS-DIGEST-PROG-STATE``: the specification does not state in which states a
        program of a token digest lands.
        """
        p = self.p
        f = p.draw.choice("digest_prog_field", DIGEST_FIELDS)
        zeros = zero_bits(p.image, f)
        if not zeros:
            self.chk.obs("DIGEST-PROG-STATE", state=state, field=f, reason="no_zero_bit")
            return
        k, b = p.draw.choice("digest_prog_bit", zeros)
        addr = bit_address(f, k, b)
        mark = self.shim.mark()
        await self.fd.wr(PROGRAM_ADDR_ADDR, program_addr_word(addr))
        await self.fd.wr(PROGRAM_CTRL_ADDR, program_ctrl_word())
        await ClockCycles(cocotb.top.clk_i, w_prog)
        status = await self.fd.rd(PROGRAM_CTRL_ADDR)
        await self.fd.wr(PROGRAM_CTRL_ADDR, 0)
        progs = self.shim.programs_since(mark)
        st = await self.fd.rd(STATUS_ADDR)
        if st & _REQ_ERR:
            await self.fd.wr(STATUS_ADDR, _REQ_ERR_CLEAR)
        # The bank tap, not a read request: the read interface may refuse a digest word.
        word = SepEfuseBank().read()[field_word(f) + k]
        self.chk.obs(
            "DIGEST-PROG-STATE",
            state=state,
            field=f,
            bit=f"{k}:{b}",
            otp_bit=(word >> b) & 1,
            shim_prog=sum(int(c.address == addr) for c in progs),
            req_err=int(bool(st & _REQ_ERR)),
            program_ctrl=f"0x{status:08x}",
        )

    async def _programs(self, progs: dict, w_prog: int) -> dict[str, list]:
        """One program go per class, each followed by ``w_prog`` clocks and an enable clear.

        ``CTRL-STM-PROG-ISSUED`` requires the software-owned fields of
        ``EFUSE_PROGRAM_CTRL`` read back after ``w_prog`` to equal the go, so a go that
        did not land fails. At strap 1, CHK-STM-PROG-STATUS requires ``program_done`` 1
        and ``program_status`` 1 (Error) after the first go, which starts from both bits
        at 0 (``CTRL-STM-PROG-FRESH``); ``INFO-STM-PROG-STATUS`` logs the whole word of
        every other go.
        """
        cmds: dict[str, list] = {}
        if self._strap:
            pre = await self.fd.rd(PROGRAM_CTRL_ADDR)
            self._ctrl(
                "STM-PROG-FRESH",
                pre & (_PG_DONE | _PG_STATUS) == _PG_RESET & (_PG_DONE | _PG_STATUS),
                strap=self._strap,
                status=f"0x{pre:08x}",
                program_done=int(bool(pre & _PG_DONE)),
                program_status=int(bool(pre & _PG_STATUS)),
            )
        for i, cls in enumerate(STM_PROGRAM_CLASSES):
            pr = progs[cls]
            mark = self.shim.mark()
            addr_word = program_addr_word(pr["addr"])
            go = program_ctrl_word()
            await self.fd.wr(PROGRAM_ADDR_ADDR, addr_word)
            await self.fd.wr(PROGRAM_CTRL_ADDR, go)
            await ClockCycles(cocotb.top.clk_i, w_prog)
            status = await self.fd.rd(PROGRAM_CTRL_ADDR)
            addr_rb = await self.fd.rd(PROGRAM_ADDR_ADDR)
            await self.fd.wr(PROGRAM_CTRL_ADDR, 0)
            cmds[cls] = self.shim.programs_since(mark)
            self._ctrl(
                "STM-PROG-ISSUED",
                (status & _PG_RW) == (go & _PG_RW) and addr_rb == addr_word,
                strap=self._strap,
                cls=cls,
                wrote=f"0x{go & _PG_RW:08x}",
                readback=f"0x{status & _PG_RW:08x}",
                addr_wrote=f"0x{addr_word:08x}",
                addr_readback=f"0x{addr_rb:08x}",
            )
            fields = dict(
                strap=self._strap,
                cls=cls,
                field=pr["field"],
                word=pr["word"],
                bit=pr["bit"],
                addr=f"0x{pr['addr']:x}",
                status=f"0x{status:08x}",
                program_done=int(bool(status & _PG_DONE)),
                program_status=int(bool(status & _PG_STATUS)),
                program_cmds=len(cmds[cls]),
            )
            if self._strap and i == 0:
                self._grade(
                    "STM-PROG-STATUS",
                    status & (_PG_DONE | _PG_STATUS) == _PG_DONE | _PG_STATUS,
                    exp_done=1,
                    exp_status=1,
                    **fields,
                )
            else:
                self.chk.info("STM-PROG-STATUS", **fields)
        return cmds

    async def _strap1_demote_leg(self, state: str) -> None:
        """CHK-STM-FEAT-DEMOTED: each demotion at strap 1 reads its profile row.

        The strap-0 programs set one bit of each program class in OTP, so the
        disable vectors of the row and the compare golden of each resense take
        those bits. The graded window is open from the demotion write to the
        ``FEAT_CTRL`` read, so ``cp_prod_strap1_demote`` records the PROD cells.
        """
        p = self.p
        golden = SepEfuseImage()
        golden.words = list(p.image.words)
        for cls in STM_PROGRAM_CLASSES:
            pr = p.leg["programs"][cls]
            golden.words[field_word(pr["field"]) + pr["word"]] |= 1 << pr["bit"]
        sip, sys_ = golden.field_int("SIP_DIS"), golden.field_int("SYS_DIS")
        base = feat_ctrl_profile(p.lc_raw, sip, sys_)
        rows = {
            d: feat_ctrl_profile(p.lc_raw, sip, sys_, demote_1=d[0], demote_2=d[1])
            for d in _DEMOTIONS
        }
        same = [f"{d[0]}{d[1]}" for d, r in rows.items() if r.value == base.value]
        if state == ST_PROD and same:
            raise AssertionError(
                f"test bug: PROD demoted row(s) {','.join(same)} equal the undemoted row "
                f"0x{base.value:016x} (sip_dis=0x{sip:016x} sys_dis=0x{sys_:016x}), so the "
                "leg cannot show each demotion"
            )
        bank = SepEfuseImage()
        bank.words = list(SepEfuseBank().read())
        self.write_efuse_image(bank)
        order = p.draw.shuffled("strap1_demote_order", _DEMOTIONS)
        self.logger.info(
            "INFO-STM-DEMOTE-LEG seed=%d state=%s order=%s",
            p.seed,
            state,
            ",".join(f"{d1}{d2}" for d1, d2 in order),
        )
        for d1, d2 in order:
            await rst_pulse(self, strap=1)
            await self.wait_fuse_sense(max_cycles=SENSE_BOUND)
            waited = await wait_bit(self, "secure_tm_o", 1, STM_BOUND)
            stm = bit(self, "secure_tm_o")
            # wait_bit returns in the read-only phase; leave it before the gate write.
            await ClockCycles(cocotb.top.clk_i, 1)
            self._open()
            resp = {}
            for g, on in ((1, d1), (2, d2)):
                if on:
                    resp[g] = await self.fd.wr_graded_by_readback(DEMOTE_ADDR[g], DEMOTE_BIT[g])
            rd = {g: await self.fd.rd(DEMOTE_ADDR[g]) for g in (1, 2)}
            feat = await self._feat()
            row = rows[(d1, d2)]
            landed = all(bool(rd[g] & DEMOTE_BIT[g]) == bool(on) for g, on in ((1, d1), (2, d2)))
            self._grade(
                "STM-FEAT-DEMOTED",
                waited is not None and stm == 1 and landed and feat == row.value,
                state=state,
                strap=1,
                secure_tm_o=stm,
                demote=f"{d1}{d2}",
                demote1_rd=f"0x{rd[1]:08x}",
                demote2_rd=f"0x{rd[2]:08x}",
                wr_resp=[resp.get(g, "na") for g in (1, 2)],
                feat=f"0x{feat:016x}",
                feat_exp=f"0x{row.value:016x}",
                row=row.row,
                undemoted=f"0x{base.value:016x}",
            )
            self._close()

    async def _secdis_strap1_leg(self, state: str, jtag_leg: bool) -> None:
        """CHK-STM-SECDIS-BLOCK: a SEC_DIS match at strap 1 leaves every target blocked.

        Runs last: a match survives a cold reset and stops the next sense, so no
        reset may follow it. The writes reuse the plan's strap-1 bits, which the
        demotion leg's resenses left clear. The graded window stays closed.
        """
        self.required_evidence = (
            *self.required_evidence,
            "CHK-STM-SECDIS-BLOCK",
            "CHK-STM-SECDIS-STRAP1-GO",
        )
        code, reads = await sec_dis_go(self.fd, TOKEN_ZERO, CODE_MATCH, max_reads=MATCH_READS)
        rose = await wait_bit(self, "lcc_security_disable_probe_o", 1, SDIS_BOUND)
        sdis = bit(self, "lcc_security_disable_probe_o")
        stm = bit(self, "secure_tm_o")
        # wait_bit returns in the read-only phase; leave it before the next access.
        await ClockCycles(cocotb.top.clk_i, 1)
        feat = await self._feat()
        code_s = "none" if code is None else f"0x{code:02x}"
        matched = self._ctrl(
            "STM-SECDIS-MATCH",
            code == CODE_MATCH and rose is not None and stm == 1,
            state=state,
            strap=1,
            code=code_s,
            reads=reads,
            security_disable_o=sdis,
            secure_tm_o=stm,
        )
        if not matched:
            return
        self.chk.ok(
            "STM-SECDIS-STRAP1-GO",
            sdis == 1 and feat == SECDIS_FEAT,
            state=state,
            code=code_s,
            reads=reads,
            security_disable_o=sdis,
            sdis_rose="none" if rose is None else rose,
            secure_tm_o=stm,
            feat=f"0x{feat:016x}",
            feat_exp=f"0x{SECDIS_FEAT:016x}",
        )
        targets = self.p.leg["targets"]
        cells = {"fd": 0, "jtag": 0}
        for src, idx, twin_idx in (("fd", 0, 2), ("jtag", 1, 3)):
            if src == "jtag" and not jtag_leg:
                continue
            for t in self.p.leg["target_order"]:
                stm_b = bit(self, "secure_tm_o")
                sdis_b = bit(self, "lcc_security_disable_probe_o")
                r = await self._target_write(targets[t][idx], src)
                stm_a = bit(self, "secure_tm_o")
                sdis_a = bit(self, "lcc_security_disable_probe_o")
                self._ctrl(
                    "STM-WRITE-ISSUED",
                    r["resp"] in _B_RESPS,
                    src=src,
                    strap=1,
                    target=t,
                    addr=f"0x{r['addr']:08x}",
                    resp=r["resp"],
                )
                twin = targets[t][twin_idx]
                self._grade(
                    "STM-SECDIS-BLOCK",
                    r["unchanged"] and stm_b == stm_a == sdis_b == sdis_a == 1,
                    state=state,
                    strap=1,
                    src=src,
                    target=t,
                    bit=f"{r['word']}:{r['bit']}",
                    before=f"0x{r['before']:08x}",
                    after=f"0x{r['after']:08x}",
                    resp=r["resp"],
                    secure_tm_o=f"{stm_b}/{stm_a}",
                    security_disable_o=f"{sdis_b}/{sdis_a}",
                    twin_bit=f"{twin['word']}:{twin['bit']}",
                    twin_same_word=int(shadow_addr(twin["field"], twin["word"]) == r["addr"]),
                )
                cells[src] += 1
        self.chk.info("STM-SECDIS-CELLS", state=state, jtag_leg=int(jtag_leg), **cells)

    # -- scenario ------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.p = p = plan(TEST, seed)
        state = lc_state_class(p.lc_raw)
        for line in p.log_lines(state=state):
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        jtag_leg = bool(p.leg["jtag_leg"])
        self.logger.info("INFO-STM-STATE seed=%d state=%s jtag_leg=%d", seed, state, int(jtag_leg))
        if jtag_leg:
            self.required_evidence = (
                *self.required_evidence,
                "CHK-STM-JTAG",
                "CHK-STM-JTAG-CTL",
                "CHK-STM-JTAG-BLOCK-RESP",
            )
        else:
            self.required_evidence = (*self.required_evidence, "CHK-STM-JTAG-DENY")
        self.logger.info(
            "INFO-EVIDENCE-PLAN seed=%d required=%s", seed, ",".join(self.required_evidence)
        )
        close_graded_window(self.logger)
        self._win_ok = True
        self._win_open = False
        self._tag(0)
        set_ef_hold_pass(0, self.logger)
        self.fd = SepEfuseFd(self)
        order = p.leg["target_order"]
        targets = p.leg["targets"]
        progs = p.leg["programs"]
        row = feat_ctrl_profile(p.lc_raw, p.sip_dis, p.sys_dis)
        self.logger.info("INFO-GOLDEN feat %s value=0x%016x", row.log(), row.value)

        await ctrl_bind(self.chk)
        self.write_efuse_image(p.image)

        # Strap-1 epoch.
        e1 = await self._epoch_start(1, first=True)
        w_prog = W_PROG_MULT * e1["sense_clks"]
        self.logger.info(
            "INFO-W-PROG clocks=%d sense_clks=%d mult=%d", w_prog, e1["sense_clks"], W_PROG_MULT
        )
        self.shim = SepShimCmdMonitor().start()
        feat1 = await self._feat()
        # The graded window holds the strap-1 target writes and readbacks, the
        # strap-1 programs and the secret reads.
        self._open()
        fd1 = {}
        for t in order:
            fd1[t] = await self._cell(targets[t][0], "fd", 1, e1)
        feat1_after = await self._feat()
        # The LC_STATE write runs with the graded window closed: no coverage cell
        # samples it.
        self._close()
        lc1 = await self._lc_write(1)
        self._open()
        jt1 = {}
        if jtag_leg:
            self._tag(_TAG_JTAG)
            for t in order:
                jt1[t] = await self._cell(targets[t][1], "jtag", 1, e1)
            self._tag(0)
        self._tag(_TAG_PROG1)
        prog1 = await self._programs(progs, w_prog)
        self._tag(_TAG_SECRET)
        secret1: dict[str, dict] = {}
        for f in SECRET_FIELDS:
            base = field_word(f)
            probe = [shadow_word(self, base + k) for k in range(field_n_words(f))]
            reads = [
                await self.fd.rd_graded_by_data(shadow_addr(f, k)) for k in range(field_n_words(f))
            ]
            secret1[f] = {"probe": probe, "reads": reads}
        self._tag(0)
        self._close()
        digest1 = {f: self._field_probe(f) for f in DIGEST_FIELDS}

        # Strap-0 epoch. The graded window holds the strap-0 target writes and
        # readbacks and the grades of both epochs' target cells.
        e0 = await self._epoch_start(0, first=False)
        feat0 = await self._feat()
        self._open()
        for t in order:
            c = await self._cell(targets[t][2], "fd", 0, e0)
            feat_ok0 = feat0 == row.value and feat0 == feat1
            if self._grade(
                "STM-CTL",
                self._epoch_ok(e0, 0) and c["landed"] and feat_ok0,
                strap=0,
                secure_tm_before_sense=int(e0["before_ones"] != 0),
                secure_tm_after_sense=e0["after"],
                sense_clks=e0["sense_clks"],
                target=t,
                bit=f"{c['word']}:{c['bit']}",
                before=f"0x{c['before']:08x}",
                after=f"0x{c['after']:08x}",
                landed=int(c["landed"]),
                resp=c["resp"],
                feat=f"0x{feat0:016x}",
                feat_exp=f"0x{row.value:016x}",
            ):
                await self._credit(c, 0)
            r = fd1[t]
            if r["graded"]:
                continue
            feat_ok1 = feat1 == row.value and feat0 == feat1 and feat1_after == feat1
            # The strap-0 frontdoor twin of the same target word is the positive probe.
            same = c["addr"] == r["addr"]
            ok1 = self._grade(
                "STM-CTL",
                self._epoch_ok(e1, 1)
                and self._strap1_kept(r)
                and feat_ok1
                and c["landed"]
                and same,
                strap=1,
                secure_tm_before_sense=int(e1["before_ones"] != 0),
                secure_tm_after_sense=e1["after"],
                sense_clks=e1["sense_clks"],
                target=t,
                bit=f"{r['word']}:{r['bit']}",
                before=f"0x{r['before']:08x}",
                after=f"0x{r['after']:08x}",
                landed=int(r["landed"]),
                resp=r["resp"],
                feat=f"0x{feat1:016x}",
                feat_after=f"0x{feat1_after:016x}",
                feat_exp=f"0x{row.value:016x}",
                ctl_before=f"0x{c['before']:08x}",
                ctl_after=f"0x{c['after']:08x}",
                ctl_landed=int(c["landed"]),
                ctl_addr=f"0x{c['addr']:08x}",
                twin_same_word=int(same),
            )
            if ok1 and r["resp_ok"]:
                await self._credit(r, 1)

        if jtag_leg:
            jtag_ok = True
            for t in order:
                self._tag(_TAG_JTAG)
                c = await self._cell(targets[t][3], "jtag", 0, e0)
                self._tag(0)
                ok = self._grade(
                    "STM-JTAG-CTL",
                    c["landed"],
                    target=t,
                    strap=0,
                    state=state,
                    bit=f"{c['word']}:{c['bit']}",
                    before=f"0x{c['before']:08x}",
                    after=f"0x{c['after']:08x}",
                    landed=int(c["landed"]),
                    resp=c["resp"],
                )
                jtag_ok &= ok
                if ok:
                    await self._credit(c, 0)
                r = jt1[t]
                if r["graded"]:
                    jtag_ok = False
                    continue
                # The strap-0 JTAG twin of the same target word is the positive probe.
                same = c["addr"] == r["addr"]
                ok = self._grade(
                    "STM-JTAG",
                    self._strap1_kept(r) and c["landed"] and same,
                    target=t,
                    strap=1,
                    state=state,
                    bit=f"{r['word']}:{r['bit']}",
                    before=f"0x{r['before']:08x}",
                    after=f"0x{r['after']:08x}",
                    resp=r["resp"],
                    ctl_after=f"0x{c['after']:08x}",
                    ctl_before=f"0x{c['before']:08x}",
                    ctl_landed=int(c["landed"]),
                    ctl_addr=f"0x{c['addr']:08x}",
                    twin_same_word=int(same),
                )
                jtag_ok &= ok and r["resp_ok"]
                if ok and r["resp_ok"]:
                    await self._credit(r, 1)
            await self._release(_TAG_JTAG, jtag_ok)
        else:
            self.chk.blocked("STM-JTAG", "lifecycle_gate")
            t = order[0]
            self._tag(_TAG_JTAG)
            c = await self._cell(targets[t][3], "jtag", 0, e0)
            self._tag(0)
            # The frontdoor write of the same bit is the positive probe of the word.
            ctl = await self._target_write(targets[t][3], "fd") if c["unchanged"] else None
            ctl_landed = ctl is not None and ctl["landed"]
            ok = self._grade(
                "STM-JTAG-DENY",
                c["unchanged"] and c["resp"] == RESP_SLVERR and ctl_landed,
                state=state,
                lc_raw=f"0x{p.lc_raw:x}",
                strap=0,
                target=t,
                bit=f"{c['word']}:{c['bit']}",
                before=f"0x{c['before']:08x}",
                after=f"0x{c['after']:08x}",
                resp=resp_name(c["resp"]),
                exp_resp="SLVERR",
                ctl_landed=int(ctl_landed),
                ctl_after="na" if ctl is None else f"0x{ctl['after']:08x}",
            )
            await self._release(_TAG_JTAG, ok)
        self._close()

        # Bank read before any strap-0 program, then the strap-0 programs.
        strap1_cmds = sum(len(v) for v in prog1.values())
        prog1_ok = True
        for cls in STM_PROGRAM_CLASSES:
            pr = progs[cls]
            word = await direct_word(self, field_word(pr["field"]) + pr["word"])
            bit_read = (word >> pr["bit"]) & 1
            prog1_ok &= self._grade(
                "STM-PROG",
                bit_read == 0 and strap1_cmds == 0,
                strap=1,
                field=pr["field"],
                cls=cls,
                bit_read=bit_read,
                word=f"0x{word:08x}",
                strap1_prog_cmds=strap1_cmds,
            )
        await self._release(_TAG_PROG1, prog1_ok)
        otp_secret = {f: await direct_word(self, field_word(f)) for f in SECRET_FIELDS}
        self._open()
        self._tag(_TAG_PROG0)
        prog0 = await self._programs(progs, w_prog)
        self._tag(0)
        self._close()
        prog0_ok = True
        for cls in STM_PROGRAM_CLASSES:
            pr = progs[cls]
            word = await direct_word(self, field_word(pr["field"]) + pr["word"])
            bit_read = (word >> pr["bit"]) & 1
            at_addr = [c for c in prog0[cls] if c.address == pr["addr"]]
            prog0_ok &= self._grade(
                "STM-PROG-CTL",
                bit_read == 1 and len(at_addr) >= 1,
                strap=0,
                field=pr["field"],
                cls=cls,
                bit_read=bit_read,
                shim_cmd=int(len(at_addr) >= 1),
                shim_cmds=len(prog0[cls]),
                word=f"0x{word:08x}",
                w_prog=w_prog,
            )
        await self._release(_TAG_PROG0, prog0_ok)

        # Secret cells: the strap-0 probe is the control of the strap-1 zero.
        secret_ok = True
        for f in SECRET_FIELDS:
            base = field_word(f)
            staged = [p.image.words[base + k] & M32 for k in range(field_n_words(f))]
            ctl_probe = [shadow_word(self, base + k) for k in range(field_n_words(f))]
            s1 = secret1[f]
            reg_eq = [d for _r, d in s1["reads"]] == staged and all(
                r == RESP_OKAY for r, _d in s1["reads"]
            )
            secret_ok &= self._grade(
                "STM-SECRET",
                all(v == 0 for v in s1["probe"])
                and all(v != 0 for v in staged)
                and ctl_probe == staged
                and reg_eq
                and otp_secret[f] == staged[0],
                strap=1,
                field=f,
                probe_nonzero_at=[k for k, v in enumerate(s1["probe"]) if v],
                ctl_probe_sha=word_digest(ctl_probe),
                staged_sha=word_digest(staged),
                reg_read_eq_staged=int(reg_eq),
                reg_resps=[r for r, _d in s1["reads"]],
                otp_word0_eq_staged=int(otp_secret[f] == staged[0]),
            )
        await self._release(_TAG_SECRET, secret_ok)
        for f in DIGEST_FIELDS:
            staged = [p.image.words[field_word(f) + k] & M32 for k in range(field_n_words(f))]
            s0 = self._field_probe(f)
            self._grade(
                "STM-RMA-DIGEST-PROBE",
                digest1[f] == staged and s0 == staged,
                state=state,
                field=f,
                strap1_sha=word_digest(digest1[f]),
                strap0_sha=word_digest(s0),
                staged_sha=word_digest(staged),
                strap1_eq_staged=sum(int(a == b) for a, b in zip(digest1[f], staged)),
                strap1_zero=sum(int(a == 0) for a in digest1[f]),
                strap0_eq_staged=sum(int(a == b) for a, b in zip(s0, staged)),
                words=len(staged),
            )
        await self._digest_program(state, w_prog)

        # SEC_DIS leg at strap 0: the control of the revision-enable assumption.
        code_m, reads_m = await sec_dis_go(self.fd, TOKEN_ZERO, CODE_MATCH, max_reads=MATCH_READS)
        rose = await wait_bit(self, "lcc_security_disable_probe_o", 1, SDIS_BOUND)
        if code_m != CODE_MATCH or rose is None:
            hook_fail(
                self.chk,
                reason="security_disable_o did not rise on the TOKEN_ZERO match",
                code=f"0x{(code_m or 0):02x}",
                reads=reads_m,
            )
        sd_feat = await self._feat()
        code_mm, reads_mm = await sec_dis_go(
            self.fd, TOKEN_OTHER, CODE_MISMATCH, max_reads=MATCH_READS
        )
        fell = await wait_bit(self, "lcc_security_disable_probe_o", 0, SDIS_BOUND)
        self.chk.ok(
            "STM-CTL",
            code_m == CODE_MATCH
            and rose is not None
            and sd_feat == ALL_ONES
            and code_mm == CODE_MISMATCH
            and fell is not None,
            strap=0,
            secure_tm_before_sense=int(e0["before_ones"] != 0),
            secure_tm_after_sense=e0["after"],
            target="sec_dis",
            landed="na",
            feat=f"0x{feat0:016x}",
            secdis_feat=f"0x{sd_feat:016x}",
            sdis_rose=int(rose is not None),
            code_match=f"0x{(code_m or 0):02x}",
            code_mismatch=f"0x{(code_mm or 0):02x}",
            sdis_after_mismatch=bit(self, "lcc_security_disable_probe_o"),
        )
        lc0 = await self._lc_write(0)
        lc0_landed = self._ctrl(
            "STM-LC-WR-LAND",
            lc0["after"] == lc0["probe"] == lc0["land"] and lc0["next"] != p.lc_raw & 0xF,
            strap=0,
            bit=lc0["bit"],
            next=f"0x{lc0['next']:x}",
            exp=f"0x{lc0['land']:08x}",
            before=f"0x{lc0['before']:08x}",
            after=f"0x{lc0['after']:08x}",
            probe=f"0x{lc0['probe']:08x}",
        )
        self._grade(
            "STM-LC-WR-BLOCK",
            self._epoch_ok(e1, 1)
            and lc1["after"] == lc1["before"]
            and lc1["probe"] == lc1["probe_before"] == lc1["before"]
            and lc0_landed,
            state=state,
            strap=1,
            bit=lc1["bit"],
            before=f"0x{lc1['before']:08x}",
            after=f"0x{lc1['after']:08x}",
            probe=f"0x{lc1['probe']:08x}",
            secure_tm_after_sense=e1["after"],
            ctl_after=f"0x{lc0['after']:08x}",
        )
        # The strap-0 sample after sense is 4 clocks in; the end of the epoch shows
        # that secure_tm_o did not rise later in it.
        end0 = bit(self, "secure_tm_o")
        self.chk.ok(
            "STM-CTL",
            end0 == 0,
            strap=0,
            target="epoch_end",
            secure_tm_after_sense=e0["after"],
            secure_tm_epoch_end=end0,
        )
        await self._strap1_demote_leg(state)
        await self._secdis_strap1_leg(state, jtag_leg)
        await self.shim.stop()
        # The monitor stop returns in the read-only phase; leave it before the drive.
        await ClockCycles(cocotb.top.clk_i, 1)
        hold_strap(self, 0)
        self.chk.finish(f" state={state}")
