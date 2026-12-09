# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A sense response with its status bit set leaves one shadow word at reset; a late program response.

Leg A: a shim response whose status bit is set during sensing still advances the
sensing word counter and leaves that shadow word unwritten, so it reads its reset
value 0x0, and sense done still rises. Every other word loads its staged value.
Leg B: a program request that waits for its shim response, with the program timeout
disabled, shows ``program_busy`` and not ``program_done`` while it waits, and shows
``program_done`` with ``program_status`` 0 and no busy after the response.
Leg C: a bank APB error on a post-sense READ or PROGRAM ends the command: the read
shows ``read_done``, ``read_status`` 1 and no busy, and the program shows ``program_done``,
``program_status`` 1 and no busy.

Sources: ``hw/sys/sep/doc/otp_fuse_controller.adoc`` (section Fuse Sensing and Boot
Sequencing, the sensing sequence, lines 96-103: ST_READ issues a single READ command for
all 256 shadow words, the shim returns one strobe per word, a strobe with its status bit
set advances the counter and leaves that word unwritten, and sense done rises after the
strobe of the last word); ``hw/sys/sep/regs/gen/adoc/blocks/sep_efuse_map.adoc``
(reset value 0x0 of every field except ``LC_STATE``);
``hw/ip/efuse/regs/gen/adoc/efuse_interface_ctrl.adoc`` (``EFUSE_INTERFACE_CTRL_STATUS``,
``EFUSE_PROGRAM_CTRL``, ``EFUSE_PROGRAM_REQ_TIMEOUT``, ``EFUSE_READ_CTRL``);
``hw/ip/efuse/doc/interface.adoc`` (section Fuse Command Protocol, the response status
bit and the READ command encoding; the reference SHIM sets the status on a write or
read-back PSLVERR); ``doc/integrator/src/smu-smc.adoc`` (a set status ends a firmware
read or program command with an error); ``doc/programmer/src/smc-programming.adoc``
(poll until busy clears and done is set).

Image: fixed TEST_DEV image of ``env/sep_efuse_plan.py`` (non-zero distinct words in
shadow words 10 to 254, no lock bit), written before the first reset. Draws:
``plan(test, seed)`` (word class and word w, spare bits a, b, c, timeout cycles T, hold
multiple m); after them the leaf stream draws spare bit d, read word r (10 to 254,
staged non-zero, no secret, digest or control word) and spare bits e and f (staged 0)
and s (staged 1), outside the control words and distinct from a, b, c, d.

Hooks: ``efuse_sense_status_inject_i`` with ``efuse_sense_status_word_i`` (status bit on
the sense response of word w); ``efuse_status_inject_read_i``,
``efuse_status_inject_write_i`` and ``efuse_status_inject_readback_i`` with the same
word select (after sense done, PSLVERR on the bank response of a READ, of the write of
a PROGRAM, or of its read-back, to that word); ``efuse_shim_resp_hold_i`` (the shim
response of a program request is withheld while it is high).

Checkers:
  CHK-SENSE-STATUS  sense shape, graded in both senses (``sense=control``, then
                    ``sense=injected``): from the ``rst_ni`` release to the
                    ``sep_fuse_sense_done_o`` rise the post-guard command tap
                    (``efuse_shim_cmd_*_o``) shows exactly one READ command, the
                    response tap shows exactly one strobe per shadow word, and at the
                    sensing FSM ports (``efuse_shadow_resp_valid_o``,
                    ``efuse_shadow_sense_done_o``) there is one strobe per word and
                    ``fuse_sense_done_o`` first reads 1 exactly two cycles after the
                    cycle of the last strobe (``done_lat=2``).
                    The injected sense runs twice (``sense=injected``, then
                    ``sense=injected_binned``) and each instance also requires: sense
                    done rises within the bound, word w
                    reads 0x0 at ``efuse_shadow_probe_o`` and at the frontdoor, every
                    other word equals its staged value, and ``efuse_sense_done`` reads 1.
                    Control: the first sense loads word w with its non-zero staged value.
                    The check also requires that in the injected sense the shim responses at the
                    ``sep`` input (taps ``efuse_shim_resp_*_o``) are one per word, and
                    exactly one carries status 1: the response of word w, with the
                    staged data of word w.
  CHK-PROG-LIFE     with the response held, ``program_busy`` 1 and ``program_done`` 0 at
                    every clock of the window and every frontdoor read; after the
                    release done 1, status 0, busy 0 and the bit reads 1 at the direct
                    read. Control: the same program without a hold completes and burns.
                    Hook control: the held program shows its program command to the bit at
                    ``efuse_shim_command_req_o``, and the unheld control program completes in
                    fewer clocks than the held program spends from its go to the end of the
                    held window, so a response that the hold did not withhold would show
                    ``program_done`` inside the window (``CHK-HOOK FAIL`` otherwise). The
                    command request stays valid while the response is withheld, so the tap
                    shows one command.
  CHK-PROG-RESET    ``EFUSE_PROGRAM_CTRL`` read after the ``rst_ni`` that follows the
                    control program equals its RDL reset value on every field
                    (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl``, ``EFUSE_PROGRAM_CTRL``).
                    Control (``CTRL-PROG-RESET-PRE``): after the control program the
                    leaf clears ``program_enable`` and keeps ``efuse_data`` 1
                    (the address is in ``EFUSE_PROGRAM_ADDR``), and the read right before that ``rst_ni`` shows
                    ``efuse_data`` 1, so a register that the reset does not clear fails.

  CHK-SENSE-STATUS-CTRLWORD  a last sense with the status bit on the response of a
                    control word, drawn from shadow words 0 to 9 whose staged value
                    differs from the RDL reset value: that word reads its RDL reset value
                    at ``efuse_shadow_probe_o`` and ``sep_fuse_sense_done_o`` reads 1
                    (same sensing-sequence source as CHK-SENSE-STATUS).
  CHK-SENSE-STATUS-CTRLWORD-FEAT  the same last sense, every drawn word (255 included):
                    ``lcc_feat_ctrl_probe_o`` equals the profile row of the sensed
                    ``LC_STATE``, ``SIP_DIS`` and ``SYS_DIS`` shadows, with the drawn word
                    at its RDL reset value (``hw/sys/sep/doc/lifecycle_controller.adoc``,
                    Debug and Functional Feature Control and Per-LC-state Feature
                    Control Profile; an unwritten ``LC_STATE`` word decodes as INVALID,
                    which disables every feature). Word 255 is no profile input.
  CTRL-SENSE-FEAT-ROW  after the sense of the control program (step 6), with no
                    inject, ``lcc_feat_ctrl_probe_o`` equals the TEST_DEV profile row
                    of the staged ``SIP_DIS`` and ``SYS_DIS``, which is not 0
                    (``hw/sys/sep/doc/lifecycle_controller.adoc:366-367``: TEST_DEV,
                    SEC_DIS 0, no demotion enables ``~(SIP_DIS | SYS_DIS)`` per group;
                    the fixed filter-legal pair leaves a 0 bit in every group). It
                    shows that the feature-control output follows a sensed row, so the
                    INVALID row 0x0 of CHK-SENSE-STATUS-CTRLWORD-FEAT is not an output
                    stuck at 0 or held in reset.
  CHK-PROG-TIMEOUT-WAIT  a held program with the timeout enabled at T cycles: at the
                    (T-1)-th clock after the first clock ``efuse_program_busy_o`` reads 1,
                    ``efuse_program_busy_o`` reads 1 and ``efuse_program_done_o`` reads 0.
                    A missing busy rise fails. Control (``CTRL-PROG-TIMEOUT-ARMED``):
                    ``EFUSE_PROGRAM_REQ_TIMEOUT`` reads back the enable and T before the go.
  CHK-PROG-TIMEOUT-STATUS  the same held program: the ``EFUSE_PROGRAM_CTRL`` read
                    m x T clocks after the go, before the hold release, shows
                    ``program_done`` 1 and ``program_status`` 1. A program that times out
                    fails, and a failed program completes with its done and status bits
                    set (``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:96``;
                    ``doc/programmer/src/smc-programming.adoc:1787-1788,1809-1811``).
                    Control (``CTRL-PROG-TIMEOUT-PRE``): ``EFUSE_PROGRAM_CTRL`` shows
                    ``program_done`` and ``program_status`` 0 before the go, so a done or
                    status bit left from before the go cannot pass. A refused go also
                    sets both bits; ``CHK-PROG-TIMEOUT-WAIT`` shows that the go was
                    accepted. Control (``CTRL-PROG-TIMEOUT-HELD``): from the go to the
                    clock ``efuse_program_done_o`` rises, at least T clocks pass and no
                    shim response strobe or response status bit reaches the ``sep``
                    input, so the done and status come from the timeout and not from a
                    response or a bank error.
  CHK-READ-BANK-ERR  after a reset, a frontdoor READ of word r with the READ bank
                    error on: the first ``EFUSE_READ_CTRL`` read with ``read_done`` 1,
                    inside the poll bound, shows ``read_busy`` 0. No done fails.
  CHK-READ-BANK-ERR-STATUS  the same ``EFUSE_READ_CTRL`` read shows ``read_status`` 1.
                    A read that fails completes with its done and status bits set, and
                    an error from the eFuse macro is a failure that reaches the bank
                    (``doc/programmer/src/smc-programming.adoc:1787-1788,1809-1811``).
                    No done fails. Control (``CTRL-READ-BANK-ERR-PRE``):
                    ``EFUSE_READ_CTRL`` shows ``read_done``, ``read_busy`` and
                    ``read_status`` 0 before the go, so a status bit left from before
                    the go cannot pass. ``CTRL-BANK-ERR-INJ`` (``leg=read``) shows that
                    the read reached the bank, so a refused go cannot pass.
  CHK-PROG-BANK-ERR  one line per leg: ``leg=write`` (bit e, write error),
                    ``leg=write_set`` (bit s, which reads 1 at the direct read before the
                    go, so the read-back passes; write error), ``leg=readback`` (bit f,
                    read-back error). After the done poll ``program_done`` 1,
                    ``program_busy`` 0, ``program_status`` 1, and the one shim response at
                    the ``sep`` input carried status 1. A reset precedes the ``write_set``
                    and ``readback`` legs. Control (``CTRL-PROG-BANK-ERR-PRE``, one line per
                    leg): ``EFUSE_PROGRAM_CTRL`` shows done, busy and status 0 before the go.
                    Control (``CTRL-BANK-ERR-INJ``, one line per leg including
                    ``leg=read``): from the go to the done there is exactly one shim
                    response at the ``sep`` input; for the read leg it carries status 1.

Log-only: ``OBS-PROG-TIMEOUT`` (``program_busy`` at the same read after m x T clocks of
the held program with the timeout enabled, with the done and status that
CHK-PROG-TIMEOUT-STATUS grades; no text states when busy clears after a timeout).
``OBS-SENSE-STATUS-CTRLWORD`` (the same last sense when the drawn word is 255: that
shadow word, ``sep_fuse_sense_done_o`` and ``lcc_feat_ctrl_probe_o``; the sensing
sequence says both that a strobe with its status bit set leaves its word unwritten and
that the strobe at counter 255 stores the last word).
``OBS-PROG-AFTER-TIMEOUT`` (after that timed-out program and the hold release, with no
reset between, a new unheld program of a fourth spare bit d with the timeout disabled
and its cycle count at the reset value: ``program_done``, ``program_status`` and ``program_busy`` of the new
request, and bits d and c at the direct OTP read). At the timeout the SHIM abandons the
command it had started (``doc/integrator/src/smu-smc.adoc:447-449``); the outcome of the
next request is logged, not graded. Bit d enters the
shadow golden only when the direct read shows it programmed.
``OBS-READ-BANK-ERR`` (``EFUSE_READ_INTERFACE_READ_DATA`` after the READ of word r with
the bank error, and the staged word; the specification does not state the read data
after a bank error).
``INFO-PROG-BANK-ERR-BIT`` (bits e and f at the direct read after their legs; a bit
that reads 1 enters the shadow golden).

FCOV: the graded window is open over the second injected sense and the held program,
each to its own grade. The control sense and the first injected sense are graded
with the window closed, so the window opens on a sense only after the same check has
passed. The bank-error legs run with the window closed and sample nothing. Every
sample of the leaf (``cp_sense_status_word``, ``cp_sense_shape``, ``x_prog_lifecycle``) is held with the tag of its graded step (``set_ef_hold_tag``)
and samples only when the leaf writes that tag to the pass label
(``set_ef_hold_pass``) after the check of that instance passed: CHK-SENSE-STATUS of
the second injected sense, and CHK-PROG-RESET with its control and CHK-PROG-LIFE
with its hook control for the held program. The first failed check or missing control closes the window and keeps it
closed for the rest of the leaf.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_chk_log import SepChkLog, word_digest
from env.sep_efuse_bank_watch import WORD_MASK, SepShimCmdMonitor, bank_words
from env.sep_efuse_image import SHADOW_BASE
from env.sep_efuse_plan import (
    DIGEST_FIELDS,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    READ_ADDR_ADDR,
    READ_CTRL_ADDR,
    SECRET_FIELDS,
    SHIM_CTRL_WORDS,
    SPARE_FIELDS,
    STATUS_ADDR,
    T_SHIM_FAULT,
    bit_address,
    feat_ctrl_profile,
    field_n_words,
    field_word,
    plan,
    program_addr_word,
    program_ctrl_word,
    read_addr_word,
    read_ctrl_word,
    used_bits,
    zero_bits,
)
from env.sep_efuse_test_lib import (
    SepEfuseFd,
    clocks_to_sense,
    direct_word,
    probe_words,
    rst_pulse,
    set_shadow_golden,
)
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_ef_hold_pass,
    set_ef_hold_tag,
)
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, sym, word_reset

TEST = T_SHIM_FAULT

_IC = EFUSE_INTERFACE_CTRL
_PG_TMO_ADDR = _IC.addr("EFUSE_PROGRAM_REQ_TIMEOUT")
_TMO_EN = _IC.field_mask("EFUSE_PROGRAM_REQ_TIMEOUT", "program_req_timeout_enable")
_TMO_CYC = _IC.field_mask("EFUSE_PROGRAM_REQ_TIMEOUT", "program_req_timeout_cycles")
_TMO_CYC_RESET = _IC.field_reset("EFUSE_PROGRAM_REQ_TIMEOUT", "program_req_timeout_cycles")
_M_SENSE_DONE = _IC.field_mask("EFUSE_INTERFACE_CTRL_STATUS", "efuse_sense_done")
_M_PG_BUSY = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_busy")
_M_PG_DONE = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
_M_PG_STATUS = _IC.field_mask("EFUSE_PROGRAM_CTRL", "program_status")
_M_PG_DATA = _IC.field_mask("EFUSE_PROGRAM_CTRL", "efuse_data")
_M_PG_FIELDS = _IC.mask32("EFUSE_PROGRAM_CTRL")
_PG_RESET = _IC.reset32("EFUSE_PROGRAM_CTRL")
_M_RD_DONE = _IC.field_mask("EFUSE_READ_CTRL", "read_done")
_M_RD_BUSY = _IC.field_mask("EFUSE_READ_CTRL", "read_busy")
_M_RD_STATUS = _IC.field_mask("EFUSE_READ_CTRL", "read_status")
_RD_DATA_ADDR = _IC.addr("EFUSE_READ_INTERFACE_READ_DATA")
# One shadow word per 32-bit register of the MAP window.
_N_WORDS = sym("SEP_EFUSE_WRAP_SEP_EFUSE_MAP_REG_MAP_SIZE") // 4
# READ commands of one sense: ST_READ issues a single READ command for all shadow
# words (hw/sys/sep/doc/otp_fuse_controller.adoc:102).
_SENSE_READ_CMDS = 1
# Sense-done latency at the sensing FSM ports, in clk_i cycles from the cycle of the
# last response strobe: the last word arrives in cycle n+1, the FSM is in
# ST_FINISHED from cycle n+2 and fuse_sense_done_o is high from cycle n+3
# (hw/sys/sep/doc/otp_fuse_controller.adoc:107-108 and its sensing timing diagram).
_SENSE_DONE_LAT = 2

# Test parameters (the contract leaves them to the test).
_FIRST_SENSE_BOUND = 20_000
_SENSE_BOUND_MULT = 4  # injected-sense bound, in sense times
_HOLD_MULT = 2  # held window, in sense times (over the 64-clock sampler window)
_HOLD_READS = 4  # frontdoor reads of EFUSE_PROGRAM_CTRL inside the held window
_POLL_BOUND_MULT = 4  # bound of a program_done or busy poll, in sense times
_REL_SETTLE = 128  # clocks after the release done (over the 64-clock sampler window)
_RST_HOLD = 20
# Shadow words of the secret and token-digest fields: a log prints them only as a digest.
_HIDDEN_WORDS = frozenset(
    field_word(f) + k for f in SECRET_FIELDS + DIGEST_FIELDS for k in range(field_n_words(f))
)
_PASS_HOLD = 2  # clocks a step tag stays on the pass label
# Hold tags of the graded steps (set_ef_hold_tag).
_TAG_SENSE, _TAG_LIFE = 1, 2


def _b(v: int, m: int) -> int:
    return int(bool(v & m))


def _wfmt(word: int, v: int, spec: str = "08x") -> str:
    """Shadow word ``word`` with value ``v`` in hex; a non-zero hidden word as ``sha:<word_digest>``."""
    return f"sha:{word_digest([v])}" if v and word in _HIDDEN_WORDS else f"0x{v:{spec}}"


class _SenseRec:
    """Taps of one sense, from the ``rst_ni`` release to the sense-done rise.

    ``resp`` holds (status, data) of each response strobe and ``strobe_clks`` its
    clock; ``rise_clk`` is the clock on which ``sep_fuse_sense_done_o`` first reads 1.
    ``fsm_strobe_clks`` and ``fsm_rise_clk`` are the same two events at the sensing
    FSM ports (taps ``efuse_shadow_resp_valid_o`` and ``efuse_shadow_sense_done_o``),
    where the specification states the sense-done latency.
    Clock 1 is the first clock with ``rst_ni`` high. ``shim`` is the command-tap
    monitor, started while ``rst_ni`` is low and the command valid is known (the reset
    holds it at 0, so every command it records after ``m0`` is a command of this
    sense); ``m_end`` is its mark at the sense-done rise.
    """

    def __init__(self) -> None:
        self.resp: list[tuple[int, int]] = []
        self.strobe_clks: list[int] = []
        self.rise_clk: int | None = None
        self.fsm_strobe_clks: list[int] = []
        self.fsm_rise_clk: int | None = None
        self.shim: SepShimCmdMonitor | None = None
        self.m0 = None
        self.m_end = None

    def clear(self) -> None:
        self.resp.clear()
        self.strobe_clks.clear()
        self.rise_clk = None
        self.fsm_strobe_clks.clear()
        self.fsm_rise_clk = None

    def cmds(self) -> list:
        """Command records of the sense, from ``m0`` to the sense-done rise."""
        if self.shim is None or self.m_end is None:
            return []
        return [c for c in self.shim.commands_since(self.m0) if c.clk <= self.m_end.clk]

    async def stop(self) -> None:
        if self.shim is not None:
            await self.shim.stop()

    def shape(self, done: bool) -> dict:
        """Graded sense shape; ``done`` says that the monitor saw the rise."""
        cmds = self.cmds()
        reads = sum(int(c.is_read) for c in cmds)
        last = self.fsm_strobe_clks[-1] if self.fsm_strobe_clks else None
        rise = self.fsm_rise_clk
        lat = None if rise is None or last is None else rise - last
        exact = done and len(self.fsm_strobe_clks) == _N_WORDS and lat == _SENSE_DONE_LAT
        ok = done and reads == _SENSE_READ_CMDS and len(self.resp) == _N_WORDS and exact
        return {
            "ok": ok,
            "read_cmds": reads,
            "cmds": len(cmds),
            "strobes": len(self.resp),
            "fsm_strobes": len(self.fsm_strobe_clks),
            "fsm_last_strobe_clk": "none" if last is None else last,
            "fsm_rise_clk": "none" if rise is None else rise,
            "done_lat": "none" if lat is None else lat,
            "done_lat_exp": _SENSE_DONE_LAT,
            "rise_clk": "none" if self.rise_clk is None else self.rise_clk,
        }


def _profile_row(words: list[int]):
    """Feature-control profile row of the ``LC_STATE``, ``SIP_DIS`` and ``SYS_DIS`` shadows."""
    sip_w, sys_w = field_word("SIP_DIS"), field_word("SYS_DIS")
    return feat_ctrl_profile(
        words[field_word("LC_STATE")] & 0xF,
        words[sip_w] | words[sip_w + 1] << 32,
        words[sys_w] | words[sys_w + 1] << 32,
    )


@pyuvm.test()
class sep_efuse_shim_response_fault_test(sep_base_test):
    """Sense status bit on one word; program lifecycle with a withheld shim response."""

    required_evidence = (
        "CHK-SENSE-STATUS",
        "CHK-PROG-LIFE",
        "CHK-PROG-RESET",
        "CHK-SENSE-STATUS-CTRLWORD-FEAT",
        "CHK-PROG-TIMEOUT-WAIT",
        "CHK-PROG-TIMEOUT-STATUS",
        "CHK-READ-BANK-ERR",
        "CHK-READ-BANK-ERR-STATUS",
        "CHK-PROG-BANK-ERR",
    )

    async def _rd(self, addr: int) -> int:
        return await self.fd.rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.fd.wr(addr, data)

    async def _direct_bit(self, spare: dict) -> tuple[int, int]:
        """(word, bit) of a programmed spare bit at the direct OTP read."""
        word = await direct_word(self, spare["addr"] // 32)
        return word, (word >> spare["bit"]) & 1

    async def _otp_read_obs(self, bit_addr: int, bound: int) -> tuple[int, int, int] | None:
        """(read_done, read_status, data) of the OTP word that holds ``bit_addr``.

        Polls ``EFUSE_READ_CTRL`` every 8 clocks for ``read_done``; None at the bound.
        It never raises on ``read_status`` or a missing done, so a log-only record can
        report every outcome. ``read_enable`` is cleared before it returns.
        """
        dut = cocotb.top
        await self._wr(READ_ADDR_ADDR, read_addr_word(bit_addr // 32 * 32))
        await self._wr(READ_CTRL_ADDR, read_ctrl_word())
        out = None
        start = self.clk
        while self.clk - start < bound:
            v = await self._rd(READ_CTRL_ADDR)
            if v & _M_RD_DONE:
                out = (1, _b(v, _M_RD_STATUS), await self._rd(_RD_DATA_ADDR))
                break
            await ClockCycles(dut.clk_i, 8)
        await self._wr(READ_CTRL_ADDR, 0)
        return out

    def _probe_words(self) -> list[int]:
        return probe_words(self, cocotb.top.efuse_shadow_probe_o, _N_WORDS)

    async def _poll_pg(self, mask: int, bound: int) -> int | None:
        """Read ``EFUSE_PROGRAM_CTRL`` until every bit of ``mask`` is 1; None at the bound."""
        dut = cocotb.top
        start = self.clk
        while self.clk - start < bound:
            v = await self._rd(PROGRAM_CTRL_ADDR)
            if v & mask == mask:
                return v
            await ClockCycles(dut.clk_i, 8)
        return None

    async def _sense_mon(self, rec: _SenseRec) -> None:
        """Command and response taps of one sense, into ``rec``.

        Records, from the first clock after ``rst_ni`` was seen low to the
        ``sep_fuse_sense_done_o`` rise, (status, data) and the clock of every clock with
        the response valid at the ``sep`` input (taps ``efuse_shim_resp_*_o``). The
        sense reads words 0 to 255 in order, so response k is the response of word k.
        The clocks of the response valid and the first ``fuse_sense_done_o`` high at
        the sensing FSM ports (taps ``efuse_shadow_*_o``) are recorded in the same
        loop. Commands at the post-guard tap (``efuse_shim_cmd_*_o``) are recorded by a
        ``SepShimCmdMonitor`` started on the first clock with ``rst_ni`` low and the
        command valid known.
        """
        dut = cocotb.top
        seen_reset = False
        clk = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if not self.rd_known(dut.rst_ni) & 1:
                seen_reset = True
                rec.clear()
                clk = 0
                if rec.shim is None and str(dut.efuse_shim_cmd_valid_o.value).strip() in (
                    "0",
                    "1",
                ):
                    rec.shim = SepShimCmdMonitor(dut).start()
                    rec.m0 = rec.shim.mark()
                continue
            if not seen_reset:
                continue
            clk += 1
            if self.rd_known(dut.efuse_shim_resp_valid_o) & 1:
                rec.resp.append(
                    (
                        self.rd_known(dut.efuse_shim_resp_status_o) & 1,
                        self.rd_known(dut.efuse_shim_resp_data_o) & WORD_MASK,
                    )
                )
                rec.strobe_clks.append(clk)
            if self.rd_known(dut.efuse_shadow_resp_valid_o) & 1:
                rec.fsm_strobe_clks.append(clk)
            if rec.fsm_rise_clk is None and self.rd_known(dut.efuse_shadow_sense_done_o) & 1:
                rec.fsm_rise_clk = clk
            if self.rd_known(dut.sep_fuse_sense_done_o) & 1:
                rec.rise_clk = clk
                if rec.shim is not None:
                    rec.m_end = rec.shim.mark()
                return

    def _grade(self, name: str, cond: bool, **fields) -> bool:
        """Grade one check; the first FAIL closes the graded window for the rest of the leaf."""
        if not cond:
            close_graded_window(self.logger)
            self.graded_fail = True
        return self.chk.ok(name, cond, **fields)

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """Log one control; a missing control closes the graded window like a FAIL."""
        if not cond:
            close_graded_window(self.logger)
            self.graded_fail = True
        return self.chk.ctrl(name, cond, **fields)

    async def _feat_row_live(self, staged: list[int]) -> None:
        """CTRL-SENSE-FEAT-ROW: after a sense of the staged image, the feature controls
        equal its non-zero TEST_DEV profile row, so a CHK-SENSE-STATUS-CTRLWORD-FEAT
        pass at the all-zero INVALID row is not an output stuck at 0."""
        dut = cocotb.top
        await ReadOnly()
        feat = self.rd_known(dut.lcc_feat_ctrl_probe_o)
        await RisingEdge(dut.clk_i)
        row = _profile_row(staged)
        self._ctrl(
            "SENSE-FEAT-ROW",
            row.state == "TEST_DEV" and row.value != 0 and feat == row.value,
            feat=f"0x{feat:016x}",
            exp=f"0x{row.value:016x}",
            state=row.state,
            row=row.row,
        )

    def _open_window(self) -> None:
        """Open the graded window unless a check or control of this leaf has failed."""
        if not self.graded_fail:
            open_graded_window(TEST, self.logger)

    async def _release(self, tag: int, ok: bool) -> None:
        """End step ``tag``; its held samples sample only when ``ok`` and no FAIL so far.

        The window is still open here; the caller closes it after.
        """
        set_ef_hold_tag(0, self.logger)
        if not ok or self.graded_fail:
            return
        set_ef_hold_pass(tag, self.logger)
        await ClockCycles(cocotb.top.clk_i, _PASS_HOLD)
        set_ef_hold_pass(0, self.logger)

    async def _injected_sense(
        self,
        w: int,
        staged: list[int],
        sense_bound: int,
        ctl_ok: bool,
        ctl_w: int,
        label: str,
        binned: bool,
    ) -> bool:
        """One injected sense at word ``w`` and its ``CHK-SENSE-STATUS`` grade.

        With ``binned`` the graded window is open from before the reset to the end of
        the sense (``_open_window``: only while no check or control has failed).
        """
        dut = cocotb.top
        p = self.p
        dut.efuse_sense_status_word_i.value = w
        dut.efuse_sense_status_inject_i.value = 1
        if binned:
            self._open_window()
            set_ef_hold_tag(_TAG_SENSE, self.logger)
        rec = _SenseRec()
        resp_task = cocotb.start_soon(self._sense_mon(rec))
        await rst_pulse(self, hold=_RST_HOLD)
        n = await clocks_to_sense(self, sense_bound, started=True)
        await ClockCycles(dut.clk_i, 20)
        resp_done = resp_task.done()
        if not resp_done:
            resp_task.cancel()
        shape = rec.shape(resp_done)
        await rec.stop()
        resp = rec.resp
        # Exactly one response of the sense carries status 1, at word w,
        # with the staged data, and the sense has one response per word.
        err_idx = [k for k, (st, _d) in enumerate(resp) if st]
        resp_w = resp[w] if len(resp) > w else None
        resp_ok = (
            resp_done
            and len(resp) == _N_WORDS
            and err_idx == [w]
            and resp_w is not None
            and resp_w[1] == staged[w]
        )
        probe = self._probe_words()
        got_w = await self._rd(SHADOW_BASE + 4 * w)
        got_w1 = await self._rd(SHADOW_BASE + 4 * (w + 1))
        status = await self._rd(STATUS_ADDR)
        dut.efuse_sense_status_inject_i.value = 0
        others = [i for i in range(_N_WORDS) if i != w and probe[i] != staged[i]]
        rst_w = word_reset(SHADOW_BASE + 4 * w)
        ok = self._grade(
            "SENSE-STATUS",
            n is not None
            and ctl_ok
            and resp_ok
            and shape["ok"]
            and probe[w] == rst_w
            and got_w == rst_w
            and got_w1 == staged[w + 1]
            and not others
            and _b(status, _M_SENSE_DONE) == 1,
            sense=label,
            word=w,
            word_class=p.leg["word_class"],
            got_probe=_wfmt(w, probe[w], "x"),
            got_read=_wfmt(w, got_w, "x"),
            reset=f"0x{rst_w:x}",
            staged=_wfmt(w, staged[w]),
            next_read=_wfmt(w + 1, got_w1),
            others_equal=int(not others),
            others_bad=",".join(str(i) for i in others[:8]) or "none",
            sense_done=int(n is not None),
            t_sense_inj="none" if n is None else n,
            status_sense_done=_b(status, _M_SENSE_DONE),
            ctl_word=_wfmt(w, ctl_w),
            resp_strobes=len(resp),
            resp_status_words=",".join(str(k) for k in err_idx[:8]) or "none",
            resp_w_status="none" if resp_w is None else resp_w[0],
            resp_w_data="none" if resp_w is None else _wfmt(w, resp_w[1]),
            read_cmds=shape["read_cmds"],
            cmds=shape["cmds"],
            fsm_strobes=shape["fsm_strobes"],
            fsm_last_strobe_clk=shape["fsm_last_strobe_clk"],
            fsm_rise_clk=shape["fsm_rise_clk"],
            done_lat=shape["done_lat"],
            done_lat_exp=shape["done_lat_exp"],
            rise_clk=shape["rise_clk"],
        )
        if binned:
            await self._release(_TAG_SENSE, ok)
        close_graded_window(self.logger)
        return ok

    def _draw_spare(self, name: str, cands: list, taken: set[int]) -> dict:
        """One spare bit from ``cands`` ((field, (word, bit)) pairs), not in ``taken``."""
        fld, (ww, bit) = self.p.draw.choice(
            name, [(fl, wb) for fl, wb in cands if bit_address(fl, *wb) not in taken]
        )
        spare = {"field": fld, "word": ww, "bit": bit, "addr": bit_address(fld, ww, bit)}
        self.logger.info(
            "INFO-DRAW seed=%d name=%s value={field:%s,word:%d,bit:%d,addr:0x%x}",
            self.seed,
            name,
            fld,
            ww,
            bit,
            spare["addr"],
        )
        return spare

    async def _resp_mon(self, out: list[int]) -> None:
        """Status of every shim response strobe at the ``sep`` input, into ``out``."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd_known(dut.efuse_shim_resp_valid_o) & 1:
                out.append(self.rd_known(dut.efuse_shim_resp_status_o) & 1)

    async def _reset_to_frontdoor(self, sense_bound: int) -> None:
        """Pulse ``rst_ni``, wait for sense done and for the CPU reset release.

        The frontdoor enters at the CPU LSU demux, which sep_cpu_reset_n holds in
        reset for the reset synchronizer clocks after sense done. An AW sent before
        that release is not counted, and its B response underflows the ID counter.
        """
        dut = cocotb.top
        await rst_pulse(self, hold=_RST_HOLD)
        if await clocks_to_sense(self, sense_bound, started=True) is None:
            raise AssertionError(f"sense done missing after the bank-error reset seed={self.seed}")
        for _ in range(8):
            if self.rd(dut.sep_cpu_reset_n_o, allow_unknown=True):
                break
            await RisingEdge(dut.clk_i)
            await ReadOnly()
        else:
            raise AssertionError(
                f"sep_cpu_reset_n_o low after the bank-error sense seed={self.seed}"
            )
        await RisingEdge(dut.clk_i)

    async def _prog_bank_err(
        self, leg: str, spare: dict, mode, bound: int, pre_bit: int | None
    ) -> None:
        """One program of ``spare`` with the bank-error mode ``mode`` on its word.

        Grades ``CHK-PROG-BANK-ERR``: after the done, ``program_done`` 1,
        ``program_busy`` 0, ``program_status`` 1, and the one shim response at the
        ``sep`` input carried status 1. ``CTRL-BANK-ERR-INJ`` requires that one response.
        ``CTRL-PROG-BANK-ERR-PRE`` requires ``program_done``, ``program_busy`` and
        ``program_status`` 0 before the go, so the graded done and status are this leg's.
        """
        dut = cocotb.top
        dut.efuse_sense_status_word_i.value = spare["addr"] // 32
        resp: list[int] = []
        mon = cocotb.start_soon(self._resp_mon(resp))
        mode.value = 1
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        pre = await self._rd(PROGRAM_CTRL_ADDR)
        self._ctrl(
            "PROG-BANK-ERR-PRE",
            _b(pre, _M_PG_DONE) == 0 and _b(pre, _M_PG_STATUS) == 0 and _b(pre, _M_PG_BUSY) == 0,
            leg=leg,
            pg=f"0x{pre:08x}",
            done=_b(pre, _M_PG_DONE),
            busy=_b(pre, _M_PG_BUSY),
            status=_b(pre, _M_PG_STATUS),
        )
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(spare["addr"]))
        go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        pg = await self._poll_pg(_M_PG_DONE, bound)
        clks = self.clk - go
        pg = await self._rd(PROGRAM_CTRL_ADDR) if pg is not None else None
        mode.value = 0
        mon.cancel()
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1, enable=0, go=0))
        resp_status = ",".join(map(str, resp)) or "none"
        self._ctrl(
            "BANK-ERR-INJ",
            len(resp) == 1,
            leg=leg,
            addr=spare["addr"],
            resp_n=len(resp),
            resp_status=resp_status,
        )
        extra = {} if pre_bit is None else {"pre_bit": pre_bit}
        self._grade(
            "PROG-BANK-ERR",
            pg is not None
            and _b(pg, _M_PG_DONE) == 1
            and _b(pg, _M_PG_BUSY) == 0
            and _b(pg, _M_PG_STATUS) == 1
            and resp == [1],
            leg=leg,
            bit_addr=spare["addr"],
            **extra,
            resp_n=len(resp),
            resp_status=resp_status,
            pg="none" if pg is None else f"0x{pg:08x}",
            done="none" if pg is None else _b(pg, _M_PG_DONE),
            busy="none" if pg is None else _b(pg, _M_PG_BUSY),
            status="none" if pg is None else _b(pg, _M_PG_STATUS),
            clks=clks,
        )

    async def _clk_counter(self) -> None:
        while True:
            await RisingEdge(cocotb.top.clk_i)
            self.clk += 1

    def _set_golden(self) -> None:
        """Post-sense shadow golden of the base test: the staged image plus burned bits."""
        set_shadow_golden(self, self.p.image, burned=[b["addr"] for b in self.burned])

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.seed = seed = self.random_seed()
        self.p = p = plan(TEST, seed)
        for line in p.log_lines():
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        self.fd = SepEfuseFd(self)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        w = int(p.leg["word"])
        staged = list(p.image.words)
        if not (10 <= w <= 254) or staged[w] == 0 or staged[w + 1] == 0:
            raise AssertionError(f"SETUP FAIL seed={seed} reason=word_filter w={w}")
        a, b, c = p.leg["spare_a"], p.leg["spare_b"], p.leg["spare_c"]
        t_cyc, m = int(p.leg["timeout_T"]), int(p.leg["hold_m"])
        self.burned: list[dict] = []
        self.graded_fail = False
        close_graded_window(self.logger)
        set_ef_hold_tag(0, self.logger)
        set_ef_hold_pass(0, self.logger)
        dut.efuse_sense_status_inject_i.value = 0
        dut.efuse_sense_status_word_i.value = 0
        dut.efuse_shim_resp_hold_i.value = 0
        dut.efuse_status_inject_read_i.value = 0
        dut.efuse_status_inject_write_i.value = 0
        dut.efuse_status_inject_readback_i.value = 0
        self.clk = 0
        cocotb.start_soon(self._clk_counter())

        # Steps 2-3: fixed image, strap 0; control sense with both injects low.
        self.write_efuse_image(p.image)
        ctl_rec = _SenseRec()
        ctl_task = cocotb.start_soon(self._sense_mon(ctl_rec))
        timer = cocotb.start_soon(clocks_to_sense(self, _FIRST_SENSE_BOUND, started=False))
        await self.bring_up_no_cpu(max_cycles=_FIRST_SENSE_BOUND)
        t_sense = await timer
        if t_sense is None:
            raise AssertionError("sense time not measured")
        await ClockCycles(dut.clk_i, 1)
        ctl_sense_done = ctl_task.done()
        if not ctl_sense_done:
            ctl_task.cancel()
        ctl_shape = ctl_rec.shape(ctl_sense_done)
        await ctl_rec.stop()
        self.suppress_host_axi_transaction_info()
        sense_bound = _SENSE_BOUND_MULT * t_sense
        poll_bound = _POLL_BOUND_MULT * t_sense
        hold_win = _HOLD_MULT * t_sense
        self.logger.info(
            "INFO-SHIM-PARAM seed=%d t_sense=%d sense_bound=%d hold_win=%d hold_reads=%d "
            "poll_bound=%d rel_settle=%d",
            seed,
            t_sense,
            sense_bound,
            hold_win,
            _HOLD_READS,
            poll_bound,
            _REL_SETTLE,
        )
        ctl_probe = self._probe_words()
        ctl_w = await self._rd(SHADOW_BASE + 4 * w)
        ctl_w1 = await self._rd(SHADOW_BASE + 4 * (w + 1))
        ctl_ok = ctl_probe == staged and ctl_w == staged[w] and ctl_w1 == staged[w + 1]
        self._ctrl(
            "SENSE-STATUS",
            ctl_ok,
            word=w,
            ctl_word=_wfmt(w, ctl_w),
            ctl_next=_wfmt(w + 1, ctl_w1),
            staged=_wfmt(w, staged[w]),
            probe_equal=sum(int(x == y) for x, y in zip(ctl_probe, staged)),
        )
        self._grade(
            "SENSE-STATUS",
            ctl_shape["ok"],
            sense="control",
            **{k: v for k, v in ctl_shape.items() if k != "ok"},
        )

        # Steps 4-5: injected sense at word w, twice. The first instance runs with the
        # graded window closed. The second always runs; the window is open for it only
        # when no check or control so far failed, so a sense-time FCOV sample is taken
        # only after the same check has passed on an identical sense.
        await self._injected_sense(w, staged, sense_bound, ctl_ok, ctl_w, "injected", False)
        await self._injected_sense(w, staged, sense_bound, ctl_ok, ctl_w, "injected_binned", True)

        # Step 6: control program of a, no hold.
        await self.pulse_rst_ni(max_sense_cycles=sense_bound)
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(a["addr"]))
        ctl_go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        pg = await self._poll_pg(_M_PG_DONE, poll_bound)
        ctl_clks = self.clk - ctl_go if pg is not None else None
        pg = await self._rd(PROGRAM_CTRL_ADDR) if pg is not None else None
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1, enable=0, go=0))
        ctl_word_a, ctl_bit = await self._direct_bit(a)
        await self._feat_row_live(staged)
        ctl_done = pg is not None and _b(pg, _M_PG_DONE) == 1
        ctl_clean = pg is not None and _b(pg, _M_PG_STATUS) == 0 and _b(pg, _M_PG_BUSY) == 0
        self._ctrl(
            "PROG-LIFE",
            ctl_done and ctl_clean and ctl_bit == 1,
            bit_addr=a["addr"],
            ctl_done=int(ctl_done),
            ctl_pg="none" if pg is None else f"0x{pg:08x}",
            ctl_bit_read=ctl_bit,
            ctl_word=f"0x{ctl_word_a:08x}",
        )
        self.burned.append(a)
        self._set_golden()

        # Steps 7-9: held program of b.
        pg_pre = await self._rd(PROGRAM_CTRL_ADDR)
        self._ctrl(
            "PROG-RESET-PRE",
            _b(pg_pre, _M_PG_DATA) == 1,
            pg=f"0x{pg_pre:08x}",
            efuse_data=_b(pg_pre, _M_PG_DATA),
            program_done=_b(pg_pre, _M_PG_DONE),
        )
        await self.pulse_rst_ni(max_sense_cycles=sense_bound)
        pg_reset = await self._rd(PROGRAM_CTRL_ADDR)
        self._grade(
            "PROG-RESET",
            pg_reset & _M_PG_FIELDS == _PG_RESET & _M_PG_FIELDS,
            pg=f"0x{pg_reset:08x}",
            exp=f"0x{_PG_RESET & _M_PG_FIELDS:08x}",
            field_mask=f"0x{_M_PG_FIELDS:08x}",
        )
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        cmds = SepShimCmdMonitor(dut).start()
        m_go = cmds.mark()
        dut.efuse_shim_resp_hold_i.value = 1
        self._open_window()
        set_ef_hold_tag(_TAG_LIFE, self.logger)
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(b["addr"]))
        held_go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        busy_seen = None
        start = self.clk
        while self.clk - start < poll_bound:
            v = await self._rd(PROGRAM_CTRL_ADDR)
            if _b(v, _M_PG_BUSY) and self.rd(dut.efuse_program_busy_o):
                busy_seen = v
                break
        held = {"n": 0, "bad": 0, "first_bad": None}

        async def _sample() -> None:
            for _ in range(hold_win):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                held["n"] += 1
                busy = self.rd(dut.efuse_program_busy_o)
                done = self.rd(dut.efuse_program_done_o)
                if busy != 1 or done != 0:
                    held["bad"] += 1
                    if held["first_bad"] is None:
                        held["first_bad"] = (held["n"], busy, done)

        reads: list[int] = []
        if busy_seen is not None:
            task = cocotb.start_soon(_sample())
            gap = hold_win // (_HOLD_READS + 1)
            for _ in range(_HOLD_READS):
                await ClockCycles(dut.clk_i, gap)
                reads.append(await self._rd(PROGRAM_CTRL_ADDR))
            await task
        held_span = self.clk - held_go
        if busy_seen is not None:
            await ClockCycles(dut.clk_i, 1)
        held_cmds = len(cmds.programs_since(m_go, address=b["addr"]))
        held_busy = int(
            busy_seen is not None
            and held["bad"] == 0
            and held["n"] == hold_win
            and len(reads) == _HOLD_READS
            and all(_b(r, _M_PG_BUSY) for r in reads)
        )
        held_done = int(busy_seen is None or any(_b(r, _M_PG_DONE) for r in reads))
        dut.efuse_shim_resp_hold_i.value = 0
        rel = await self._poll_pg(_M_PG_DONE, poll_bound)
        rel = await self._rd(PROGRAM_CTRL_ADDR) if rel is not None else None
        await ReadOnly()
        p_busy = self.rd(dut.efuse_program_busy_o)
        p_done = self.rd(dut.efuse_program_done_o)
        p_err = self.rd(dut.efuse_program_error_o)
        await ClockCycles(dut.clk_i, _REL_SETTLE)
        set_ef_hold_tag(0, self.logger)
        await cmds.stop()
        await self._wr(PROGRAM_CTRL_ADDR, 0)
        word_b, bit_b = await self._direct_bit(b)
        hook = held_cmds >= 1 and ctl_clks is not None and ctl_clks < held_span
        fields = {
            "check": "PROG-LIFE",
            "held_prog_cmds": held_cmds,
            "bit_addr": b["addr"],
            "ctl_clks": "none" if ctl_clks is None else ctl_clks,
            "held_span": held_span,
        }
        if hook:
            self.chk.ctrl("HOOK", True, **fields)
        else:
            self._grade("HOOK", False, **fields)
        rel_done = rel is not None and _b(rel, _M_PG_DONE) == 1
        rel_status = None if rel is None else _b(rel, _M_PG_STATUS)
        rel_busy = None if rel is None else _b(rel, _M_PG_BUSY)
        ok = self._grade(
            "PROG-LIFE",
            hook
            and held_busy == 1
            and held_done == 0
            and rel_done
            and rel_status == 0
            and rel_busy == 0
            and bit_b == 1
            and ctl_done
            and ctl_clean
            and ctl_bit == 1,
            bit_addr=b["addr"],
            held_busy=held_busy,
            held_done=held_done,
            held_samples=held["n"],
            held_bad=held["bad"],
            held_first_bad="none" if held["first_bad"] is None else held["first_bad"],
            held_reads=",".join(f"0x{r:08x}" for r in reads) or "none",
            rel_done=int(rel_done),
            rel_status="none" if rel_status is None else rel_status,
            rel_busy="none" if rel_busy is None else rel_busy,
            rel_probe=f"{p_busy}{p_done}{p_err}",
            bit_read=bit_b,
            word_read=f"0x{word_b:08x}",
            ctl_done=int(ctl_done),
            ctl_bit_read=ctl_bit,
        )
        await self._release(_TAG_LIFE, ok and hook)
        close_graded_window(self.logger)
        self.burned.append(b)
        self._set_golden()

        # Step 10: timeout cell. Before T graded at the program taps; after T done and
        # status graded at the frontdoor, busy logged.
        await self.pulse_rst_ni(max_sense_cycles=sense_bound)
        tmo_want = _TMO_EN | (t_cyc & _TMO_CYC)
        await self._wr(_PG_TMO_ADDR, tmo_want)
        tmo = await self._rd(_PG_TMO_ADDR)
        self._ctrl(
            "PROG-TIMEOUT-ARMED",
            tmo & (_TMO_EN | _TMO_CYC) == tmo_want,
            cycles=t_cyc,
            tmo=f"0x{tmo:08x}",
            exp=f"0x{tmo_want:08x}",
        )
        pre = await self._rd(PROGRAM_CTRL_ADDR)
        self._ctrl(
            "PROG-TIMEOUT-PRE",
            _b(pre, _M_PG_DONE) == 0 and _b(pre, _M_PG_STATUS) == 0,
            pg=f"0x{pre:08x}",
            done=_b(pre, _M_PG_DONE),
            status=_b(pre, _M_PG_STATUS),
            busy=_b(pre, _M_PG_BUSY),
        )
        dut.efuse_shim_resp_hold_i.value = 1
        wait: dict = {"rise": None, "at": None, "busy": None, "done": None}

        async def _wait_sample() -> None:
            # The wait cannot start before busy rises, so T-1 clocks after the rise
            # the interface has waited at most T-1 cycles.
            for _ in range(poll_bound):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if self.rd_known(dut.efuse_program_busy_o) & 1:
                    wait["rise"] = self.clk
                    break
            if wait["rise"] is None:
                return
            await ClockCycles(dut.clk_i, t_cyc - 1)
            await ReadOnly()
            wait["at"] = self.clk
            wait["busy"] = self.rd_known(dut.efuse_program_busy_o) & 1
            wait["done"] = self.rd_known(dut.efuse_program_done_o) & 1

        held: dict = {"clks": 0, "resp_n": 0, "status_n": 0, "done_clk": None}

        async def _held_sample() -> None:
            # Every clock until efuse_program_done_o rises, including the clock that
            # decides the done: shim response strobes and status bits at the sep input.
            for _ in range(m * t_cyc + poll_bound):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if self.rd_known(dut.efuse_program_done_o) & 1:
                    held["done_clk"] = self.clk
                    return
                held["clks"] += 1
                held["resp_n"] += self.rd_known(dut.efuse_shim_resp_valid_o) & 1
                held["status_n"] += self.rd_known(dut.efuse_shim_resp_status_o) & 1

        wait_task = cocotb.start_soon(_wait_sample())
        held_task = cocotb.start_soon(_held_sample())
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(c["addr"]))
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        await ClockCycles(dut.clk_i, m * t_cyc)
        if not wait_task.done():
            wait_task.cancel()
        if not held_task.done():
            held_task.cancel()
        self._ctrl(
            "PROG-TIMEOUT-HELD",
            held["done_clk"] is not None
            and held["clks"] >= t_cyc
            and held["resp_n"] == 0
            and held["status_n"] == 0,
            cycles=t_cyc,
            held=f"{m}x",
            clks=held["clks"],
            done_clk="none" if held["done_clk"] is None else held["done_clk"],
            resp_n=held["resp_n"],
            status_n=held["status_n"],
        )
        v = await self._rd(PROGRAM_CTRL_ADDR)
        self._grade(
            "PROG-TIMEOUT-STATUS",
            _b(v, _M_PG_DONE) == 1 and _b(v, _M_PG_STATUS) == 1,
            cycles=t_cyc,
            held=f"{m}x",
            pg=f"0x{v:08x}",
            done=_b(v, _M_PG_DONE),
            status=_b(v, _M_PG_STATUS),
            busy=_b(v, _M_PG_BUSY),
            bit_addr=c["addr"],
        )
        dut.efuse_shim_resp_hold_i.value = 0
        self.logger.info(
            "OBS-PROG-TIMEOUT LOG seed=%d cycles=%d held=%dx busy=%d done=%d status=%d bit_addr=%d",
            seed,
            t_cyc,
            m,
            _b(v, _M_PG_BUSY),
            _b(v, _M_PG_DONE),
            _b(v, _M_PG_STATUS),
            c["addr"],
        )
        self._grade(
            "PROG-TIMEOUT-WAIT",
            wait["at"] is not None and wait["busy"] == 1 and wait["done"] == 0,
            cycles=t_cyc,
            held=f"{m}x",
            busy_rise_clk="none" if wait["rise"] is None else wait["rise"],
            sample_clk="none" if wait["at"] is None else wait["at"],
            busy="none" if wait["busy"] is None else wait["busy"],
            done="none" if wait["done"] is None else wait["done"],
            bit_addr=c["addr"],
        )
        await ClockCycles(dut.clk_i, 64)
        await self._wr(PROGRAM_CTRL_ADDR, 0)

        # Step 11, logged only: a new unheld program of spare bit d on the same
        # interface, with no reset after the timeout. Bit d is a zero spare bit of the
        # staged image other than a, b and c, outside SHIM_CTRL_WORDS, so the step-12
        # control compares no word that d can change. Its draw follows every plan draw.
        abc = {s["addr"] for s in (a, b, c)}
        d_cands = [
            (f, wb)
            for f in SPARE_FIELDS
            for wb in zero_bits(p.image, f)
            if bit_address(f, *wb) not in abc and field_word(f) + wb[0] not in SHIM_CTRL_WORDS
        ]
        f_d, (ww_d, bit_d) = p.draw.choice("spare_bit_d", d_cands)
        d = {"field": f_d, "word": ww_d, "bit": bit_d, "addr": bit_address(f_d, ww_d, bit_d)}
        self.logger.info(
            "INFO-DRAW seed=%d name=spare_bit_d value={field:%s,word:%d,bit:%d,addr:0x%x}",
            seed,
            f_d,
            ww_d,
            bit_d,
            d["addr"],
        )
        await self._wr(_PG_TMO_ADDR, _TMO_CYC_RESET)
        await self._wr(PROGRAM_ADDR_ADDR, program_addr_word(d["addr"]))
        next_go = self.clk
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1))
        next_pg = await self._poll_pg(_M_PG_DONE, poll_bound)
        next_clks = self.clk - next_go if next_pg is not None else None
        next_pg = await self._rd(PROGRAM_CTRL_ADDR) if next_pg is not None else None
        await self._wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=1, enable=0, go=0))
        d_rd = await self._otp_read_obs(d["addr"], poll_bound)
        c_rd = await self._otp_read_obs(c["addr"], poll_bound)
        d_got = None if d_rd is None else (d_rd[2] >> bit_d) & 1
        c_got = None if c_rd is None else (c_rd[2] >> c["bit"]) & 1

        self.logger.info(
            "OBS-PROG-AFTER-TIMEOUT LOG seed=%d d_addr=%d d_field=%s d_word=%d c_addr=%d "
            "tmo_reg=0x%x next_clks=%s next_pg=%s next_done=%s next_status=%s next_busy=%s "
            "d_rd=%s d_word_read=%s d_bit=%s c_rd=%s c_word_read=%s c_bit=%s graded=0",
            seed,
            d["addr"],
            f_d,
            field_word(f_d) + ww_d,
            c["addr"],
            _TMO_CYC_RESET,
            "none" if next_clks is None else next_clks,
            "none" if next_pg is None else f"0x{next_pg:08x}",
            "none" if next_pg is None else _b(next_pg, _M_PG_DONE),
            "none" if next_pg is None else _b(next_pg, _M_PG_STATUS),
            "none" if next_pg is None else _b(next_pg, _M_PG_BUSY),
            "none" if d_rd is None else f"{d_rd[0]}/{d_rd[1]}",
            "none" if d_rd is None else f"0x{d_rd[2]:08x}",
            "none" if d_got is None else d_got,
            "none" if c_rd is None else f"{c_rd[0]}/{c_rd[1]}",
            "none" if c_rd is None else f"0x{c_rd[2]:08x}",
            "none" if c_got is None else c_got,
        )
        if d_rd is not None and d_rd[1] == 0 and d_got == 1:
            self.burned.append(d)
            self._set_golden()

        # Step 11b: a bank APB error on a post-sense READ (word r) and on a PROGRAM in
        # its write phase (bit e, and bit s that already reads 1, so the read-back
        # passes and only the write error can set the status) and in its read-back
        # phase (bit f). The reset first clears the interface state of the step 10 timeout;
        # a reset before the write_set and readback legs clears the done and status of
        # the leg before.
        # The graded window is closed and the hold tag is 0 for the whole step.
        abcd = abc | {d["addr"]}
        r_cands = [
            k
            for k in range(10, _N_WORDS - 1)
            if staged[k] and k not in _HIDDEN_WORDS and k not in SHIM_CTRL_WORDS
        ]
        r = p.draw.choice("read_word_r", r_cands)
        self.chk.info("DRAW", draw="read_word_r", value=r)
        e = self._draw_spare("spare_bit_e", d_cands, abcd)
        s_cands = [
            (fl, wb)
            for fl in SPARE_FIELDS
            for wb in used_bits(fl)
            if (staged[field_word(fl) + wb[0]] >> wb[1]) & 1
            and field_word(fl) + wb[0] not in SHIM_CTRL_WORDS
        ]
        s = self._draw_spare("spare_bit_s", s_cands, abcd | {e["addr"]})
        f = self._draw_spare("spare_bit_f", d_cands, abcd | {e["addr"]})
        await self._reset_to_frontdoor(sense_bound)

        dut.efuse_sense_status_word_i.value = r
        r_addr = 32 * r
        resp: list[int] = []
        mon = cocotb.start_soon(self._resp_mon(resp))
        dut.efuse_status_inject_read_i.value = 1
        rd_pre = await self._rd(READ_CTRL_ADDR)
        self._ctrl(
            "READ-BANK-ERR-PRE",
            _b(rd_pre, _M_RD_DONE) == 0
            and _b(rd_pre, _M_RD_BUSY) == 0
            and _b(rd_pre, _M_RD_STATUS) == 0,
            rd=f"0x{rd_pre:08x}",
            done=_b(rd_pre, _M_RD_DONE),
            busy=_b(rd_pre, _M_RD_BUSY),
            status=_b(rd_pre, _M_RD_STATUS),
        )
        await self._wr(READ_ADDR_ADDR, read_addr_word(r_addr))
        rd_go = self.clk
        await self._wr(READ_CTRL_ADDR, read_ctrl_word())
        rd = None
        while self.clk - rd_go < poll_bound:
            v = await self._rd(READ_CTRL_ADDR)
            if v & _M_RD_DONE:
                rd = v
                break
            await ClockCycles(dut.clk_i, 8)
        rd_clks = self.clk - rd_go
        rd_data = await self._rd(_RD_DATA_ADDR)
        dut.efuse_status_inject_read_i.value = 0
        mon.cancel()
        await self._wr(READ_CTRL_ADDR, 0)
        self._ctrl(
            "BANK-ERR-INJ",
            resp == [1],
            leg="read",
            addr=r_addr,
            resp_n=len(resp),
            resp_status=",".join(map(str, resp)) or "none",
        )
        self._grade(
            "READ-BANK-ERR",
            rd is not None and _b(rd, _M_RD_BUSY) == 0,
            word=r,
            addr=r_addr,
            rd="none" if rd is None else f"0x{rd:08x}",
            done=int(rd is not None),
            busy="none" if rd is None else _b(rd, _M_RD_BUSY),
            clks=rd_clks,
        )
        self._grade(
            "READ-BANK-ERR-STATUS",
            rd is not None and _b(rd, _M_RD_STATUS) == 1,
            word=r,
            addr=r_addr,
            rd="none" if rd is None else f"0x{rd:08x}",
            done=int(rd is not None),
            status="none" if rd is None else _b(rd, _M_RD_STATUS),
        )
        self.chk.obs(
            "READ-BANK-ERR",
            word=r,
            staged=f"0x{staged[r]:08x}",
            read_data=f"0x{rd_data:08x}",
            graded=0,
        )

        for leg, spare, mode in (
            ("write", e, dut.efuse_status_inject_write_i),
            ("write_set", s, dut.efuse_status_inject_write_i),
            ("readback", f, dut.efuse_status_inject_readback_i),
        ):
            if leg != "write":
                await self._reset_to_frontdoor(sense_bound)
            pre_bit = None
            if leg == "write_set":
                _word_s, pre_bit = await self._direct_bit(spare)
                if pre_bit != 1:
                    raise AssertionError(
                        f"SETUP FAIL seed={seed} reason=bit_s_clear addr={spare['addr']}"
                    )
            await self._prog_bank_err(leg, spare, mode, poll_bound, pre_bit)
            if leg == "write_set":
                continue
            word_x, bit_x = await self._direct_bit(spare)
            self.chk.info(
                "PROG-BANK-ERR-BIT",
                leg=leg,
                bit_addr=spare["addr"],
                word=f"0x{word_x:08x}",
                bit=bit_x,
            )
            if bit_x == 1:
                self.burned.append(spare)
                self._set_golden()

        # Step 12: status bit on the sense response of one control word.
        cw = int(p.leg["ctrl_word"])
        # The bank keeps the programs of the steps before (a spare bit can lie in word
        # 255), so the sense of word cw carries the bank word, not the staged one.
        bank_cw = bank_words(self.rd_known(dut.otp_bank_probe_o))[cw]
        dut.efuse_sense_status_word_i.value = cw
        dut.efuse_sense_status_inject_i.value = 1
        cw_rec = _SenseRec()
        cw_task = cocotb.start_soon(self._sense_mon(cw_rec))
        await rst_pulse(self, hold=_RST_HOLD)
        n = await clocks_to_sense(self, sense_bound, started=True)
        await ClockCycles(dut.clk_i, 20)
        cw_done = cw_task.done()
        if not cw_done:
            cw_task.cancel()
        await cw_rec.stop()
        # The inject reached the drawn word: exactly one response of the sense
        # carries status 1, at word cw, with the bank data.
        cw_err = [k for k, (st, _d) in enumerate(cw_rec.resp) if st]
        cw_resp = cw_rec.resp[cw] if len(cw_rec.resp) > cw else None
        self._ctrl(
            "SENSE-STATUS-CTRLWORD-INJ",
            cw_done
            and len(cw_rec.resp) == _N_WORDS
            and cw_err == [cw]
            and cw_resp is not None
            and cw_resp[1] == bank_cw,
            word=cw,
            n_resp=len(cw_rec.resp),
            err_idx=cw_err[:4],
            data="none" if cw_resp is None else f"0x{cw_resp[1]:08x}",
            bank=f"0x{bank_cw:08x}",
            staged=f"0x{staged[cw]:08x}",
        )
        await ReadOnly()
        shadow = self._probe_words()[cw]
        done_o = self.rd(dut.sep_fuse_sense_done_o, allow_unknown=True)
        feat = self.rd_known(dut.lcc_feat_ctrl_probe_o)
        await RisingEdge(dut.clk_i)
        want = word_reset(SHADOW_BASE + 4 * cw)
        sensed = list(staged)
        sensed[cw] = want
        row = _profile_row(sensed)
        self._grade(
            "SENSE-STATUS-CTRLWORD-FEAT",
            done_o == 1 and feat == row.value,
            word=cw,
            feat=f"0x{feat:016x}",
            exp=f"0x{row.value:016x}",
            state=row.state,
            row=row.row,
            sense_done=done_o,
        )
        if cw == _N_WORDS - 1:
            self.logger.info(
                "OBS-SENSE-STATUS-CTRLWORD LOG seed=%d word=%d shadow=0x%08x staged=0x%08x "
                "sense_done=%d t_sense=%s feat=0x%016x",
                seed,
                cw,
                shadow,
                staged[cw],
                done_o,
                "none" if n is None else n,
                feat,
            )
        else:
            self._grade(
                "SENSE-STATUS-CTRLWORD",
                n is not None and done_o == 1 and staged[cw] != want and shadow == want,
                word=cw,
                shadow=f"0x{shadow:08x}",
                want=f"0x{want:08x}",
                staged=f"0x{staged[cw]:08x}",
                sense_done=done_o,
                t_sense="none" if n is None else n,
            )
        dut.efuse_sense_status_inject_i.value = 0
        self.chk.finish()
