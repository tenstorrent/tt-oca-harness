# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Lifecycle integrity error: FEAT_CTRL fails closed, SEC_DIS wins, the JTAG filter refuses.

RAND-REP. Run mode no_cpu (``lsu_stub_all_live``), real fuse sense. The seed draws
the nibble n of the t=0 image (``{~n, n}`` in ``LC_STATE``) from the seven
open-profile nibbles (0000 weight 2, 0001, 0010, 0011, 0110, 0111, 1000 weight 1)
and a filter-legal disable-vector pair; ``dv_sim_prestage.py`` stages the image
from ``env/sep_efuse_plan.py`` and the leaf builds the same plan. A leaf that draws
0000 (TEST_DEV) also draws leg C: the JTAG shadow word, the control bit and the
drawn bit of ``SIP_DIS`` (two bits the staged ``SIP_DIS`` lacks), the counts c1
and c2, and the word order of the token write. A leaf with another nibble runs the
read part of leg C instead; its shadow word and token word come from a stream of
the seed with its own salt, so the draws above keep their seed mapping.

Contract (``hw/sys/sep/doc/lifecycle_controller.adoc``, sections Lifecycle States,
In-Field Debug Demotion, Programming and Locking, Reset Behavior, Overrides and Final
Gates (SEC_DIS), Per-LC-state Feature Control Profile, Debug and Test Port Path Gating,
row SEP OTP JTAG2AXIL path;
``hw/sys/sep/doc/security_disable.adoc``, sections Token Activation, Implementation
Requirements; ``doc/integrator/src/smu-sep.adoc``, ``dbg_disable_o`` polarity):

  CTRL-BIND         (control) the SHA-256 of 32 zero bytes equals the SEC_DIS digest that the
                    bench binds, read through the simulator handle of
                    ``SecDisTbDigest`` (``tb/tb_top.sv``).
  CHK-SIGINT        leg A, one line per inject epoch. The leaf walks the 30 pairs
                    (pair mask 1 to 15, bad rail value 0 or 1) in seeded order with
                    no demotion, sets the drawn demotion, and walks the 30 pairs
                    again in a second seeded order. An epoch raises
                    ``lc_sigint_inject_i`` with ``lc_sigint_pair_mask_i`` and
                    ``lc_sigint_bad_value_i``: each selected pair of the byte at the
                    lifecycle decoder input has both rails at the bad value. On
                    every clock from the first clock ``sep_ras_o.lc_sigint_err``
                    (``lcc_sigint_err_probe_o``) reads 1 until the inject falls,
                    ``sep_ras_o.lc_sigint_err`` = 1 and ``lcc_feat_ctrl_probe_o`` = 0,
                    and one ``FEAT_CTRL`` register read inside the epoch is 0.
                    Control: the epoch before the walk reads the non-zero profile row
                    with ``sep_ras_o.lc_sigint_err`` = 0. Nibble 0111 is logged
                    ``role=control``.
  CTRL-SIGINT-EPOCHS the number of epochs whose stimulus reached the lifecycle
                    decoder input (``u_lc_state_dec.data_i`` shows exactly the pairs
                    of the epoch's mask broken, both rails at its bad value) equals
                    the number of epochs of the two walks (60).
  CHK-SIGINT-PAIRS  in each epoch, on every clock from the rise of the inject until it
                    falls, each demote pair
                    (``lcc_demote_state_1_probe_o``, ``lcc_demote_state_2_probe_o``)
                    equals its own level read before the walk. Control of the demoted
                    walk: the pair of a demoted register differs from its level after
                    the cold reset and the pair of the other register does not.
                    ``clocks_from_rise`` counts the compared clocks from the rise;
                    an epoch whose error does not rise within the bound fails.
  CHK-DEMOTE-PAIR-LEVEL each demote pair is ``{~v, v}`` of the demotion flag v of its
                    register (key manager ``architecture.adoc``, OTP_DEMOTION_STATE,
                    which takes the flags directly): both pairs read 2'b10 before the
                    walks, and after the drawn demotion a demoted register reads
                    2'b01 and the other 2'b10. Every drawn demotion demotes at least
                    one register, so every seed grades both levels.
  CHK-SIGINT-DEMOTE-REG in the last epoch of the demoted walk, the 64-bit
                    ``DEMOTE_1`` and ``DEMOTE_2`` readbacks equal the value written
                    before the walk: the drawn demote bit and one drawn ``rsvd``
                    marker bit (``sep_lifecycle_ctrl.rdl``, ``rsvd`` is ``woset``), lock
                    0. The same readback before the walk shows the write landed.
  CHK-DBG-DISABLE   in each epoch, on every clock from the clock after the first clock
                    the error reads 1 until the inject falls, every
                    ``dbg_disable_<name>_o`` port of a gated path (Case 1, 2 or 3 of
                    the path table) reads 1. The ports leave the lifecycle controller
                    from flops on ``clk_i`` (``lifecycle_controller.adoc:865``), so
                    they follow the error by one clock. Before each walk each port
                    reads the level of the profile row of that walk. Control: under
                    the leg B ``TOKEN_ZERO`` match every gated port reads 0.
  CHK-FUSE-DFT-CLASS ``sep_fuse_dft_disable_o`` and ``smc_fuse_dft_disable_o`` read 1
                    (path disabled) on the same clocks of every epoch (flops on
                    ``clk_i``, ``lifecycle_controller.adoc:885-886``), 0 (path open)
                    under the leg B
                    ``TOKEN_ZERO`` match, 1 at the first clock after the bring-up
                    ``rst_ni`` release with fuse sense running, SEC_DIS 0 and the
                    port at 0 or 1, and before each walk the level of the profile
                    row of that walk. Level: ``doc/integrator/src/smu-sep.adoc:322-325``,
                    "1 (disabled)"; composition: DTP path feature gates.
  CTRL-SIGINT-SECDIS-REACH in leg B, before the ``TOKEN_ZERO`` go, at the all-ones
                    sample and at the sample after the ``TOKEN_OTHER`` mismatch, the
                    lifecycle decoder input (``lc_dec_data_probe_o``) shows all four
                    pairs broken with both rails at 0, and each demote pair equals its
                    level after the drawn demotion. A miss fails the leaf as
                    ``CTRL-MISSING SIGINT-SECDIS-REACH``.
  CHK-SIGINT-SECDIS with the inject raised again on every pair (both rails 0, the
                    drawn demotion still set), a ``TOKEN_ZERO`` SEC_DIS match
                    gives an all-ones ``FEAT_CTRL`` (register and probe) with
                    ``sep_ras_o.lc_sigint_err`` = 1, and a ``TOKEN_OTHER`` mismatch
                    returns both to 0. Control:
                    ``security_disable_o`` rises on the match (else ``CHK-HOOK FAIL``).
  CHK-JTAG-SIGINT   leg C (n = 0000): while ``jtag_filter_lc_sigint_err_probe_o`` = 1
                    under ``jtag_filter_lc_sigint_inject_i``, a JTAG read of a shadow
                    word and of ``EFUSE_PROGRAM_CTRL``, a JTAG write to ``SIP_DIS`` and
                    a JTAG write to ``EFUSE_READ_REQ_TIMEOUT`` answer SLVERR,
                    and a frontdoor read shows each written register unchanged
                    (``hw/ip/efuse/doc/architecture.adoc:380-381``:
                    a decode integrity error is a restricted state, ``:406-408``: a SEP
                    JTAG access outside the MMR space in a restricted state is blocked
                    with an SLVERR response), and each denied read returns 0xBADCAB1E
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:157-168``); the token word
                    writes, the token word reads, the go and the match read answer
                    OKAY, and each of the eight token words reads back the word written.
                    The match register does not hold the golden before the go, and the
                    first code after it that is not Idle, polled over JTAG, is the
                    SHA-256 golden of ``TOKEN_OTHER`` (Mismatch, 0x2a,
                    ``hw/sys/sep/doc/token_processing.adoc``, Token result encodings).
                    Control (``CTRL-JTAG-SIGINT-CONTROL``): the epoch without the
                    inject answers OKAY to the two
                    reads and to a JTAG write of the control bit and of c1, and the
                    frontdoor shows both writes landed. A probe that stays 0 under the
                    inject fails the leaf with ``CHK-HOOK FAIL``.
                    A leaf with another nibble runs the read part of leg C: under the
                    same inject, a JTAG read of a drawn shadow word and of
                    ``EFUSE_PROGRAM_CTRL`` answers SLVERR with 0xBADCAB1E and a JTAG
                    read of a drawn ``RMA_SIP_TOKEN_I`` word answers OKAY with the seeded value the
                    leaf wrote to it over the CPU-LSU port before the reads (``sw =
                    rw``, ``hw/ip/efuse/regs/efuse_mmr.rdl:11-18``; the field has no
                    reset value). Control (``CTRL-JTAG-SIGINT-CONTROL``): the epoch
                    without the inject shows the probe at 0.
  CHK-JTAG-LC-POLICY  the read part of leg C, the epoch without the inject: the
                    shadow read, the ``EFUSE_PROGRAM_CTRL`` read and the token read
                    answer as the lifecycle state of n requires. JTAG reaches only the
                    token block in every LC_STATE except TEST_DEV and RMA_CHIPLET
                    (``hw/sys/sep/doc/otp_fuse_controller.adoc:157-168``), so in PROD,
                    RMA_SIP and PROD_END (nibbles 0001, 0010, 0011, 1000) the two
                    reads answer SLVERR with 0xBADCAB1E and the token read OKAY; the
                    token read returns the seeded value in every nibble; in RMA_CHIPLET
                    (0110, 0111) all three answer OKAY (the image sets no read lock,
                    ``otp_fuse_controller.adoc``, Shadow Register and JTAG Access
                    Control), and the two reads return the staged word and the
                    ``efuse_data`` bit that the leaf set over the CPU-LSU port before
                    the reads and clears after them, so both values are not 0. The bit starts
                    no program without the go bit, and it does not take the command path
                    from a read (``hw/ip/efuse/doc/architecture.adoc``, Command-path
                    ownership). ``CTRL-JTAG-PROGRAM-CTRL-SET`` shows the bit in a CPU-LSU
                    read before the JTAG read. In RMA_CHIPLET this is the positive probe
                    of the SLVERR under the inject.
  CHK-LC-PORT-SIGINT in each epoch, on every clock from the first clock the error
                    reads 1 until the inject falls, ``lc_state_o``
                    (``lc_state_probe_o``) reads the complementary shadow codeword
                    ``{~n, n}`` of the staged nibble: the port is the
                    differentially encoded LC_STATE shadow
                    (``doc/integrator/src/smu-sep.adoc:288``), which the decoder-input
                    inject does not reach.
  CHK-LC-SIGINT-RELEASE after the first epoch of the first walk, when the inject falls: the
                    decoder input holds no broken pair, ``sep_ras_o.lc_sigint_err`` reads
                    0 within the bound, and ``FEAT_CTRL`` and ``lcc_feat_ctrl_probe_o``
                    both equal the profile row of the walk: the error is raised on a
                    non-complementary codeword (``lifecycle_controller.adoc:42-43``).
                    After both walks a ``stage=walks`` line requires that every epoch
                    released (no broken pair at the decoder input and the error at 0
                    within the bound), that no epoch took a restore, and that one clock after
                    the last release of each walk the error is 0 and
                    ``lcc_feat_ctrl_probe_o`` equals the profile row of that walk.
  CHK-LC-SIGINT-FILTER under the filter-side inject (leg C and its read part), on every
                    clock from the first clock the filter error reads 1 until the
                    inject falls,
                    ``sep_ras_o.lc_sigint_err`` reads 0: the lifecycle decoder input
                    keeps a complementary codeword (``lifecycle_controller.adoc:42-43``).

An epoch that finds the error still 1 or
``lcc_feat_ctrl_probe_o`` off the row of its walk first restores a clean start: a cold
reset and, in the demoted walk, the demotion write again (``INFO-SIGINT-RESTORE``). The
restore keeps the later epochs graded; the ``stage=walks`` line of
``CHK-LC-SIGINT-RELEASE`` then fails.
``CTRL-SIGINT-FRESH`` is the bench control of that start: the error at 0 and the probe at
the row of the walk. Each DEMOTE write response is logged (``INFO-LCC-WR-RESP``), not
graded. In the read part of leg C the clocks
from the inject fall to the filter error at 0 are logged (``INFO-JTAG-SIGINT-RELEASE``).
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_chk_log import SepChkLog
from env.sep_efuse_image import NUM_FUSE_WORDS, SepEfuseImage
from env.sep_efuse_plan import (
    CH_SIP,
    CODE_MATCH,
    CODE_MISMATCH,
    GO_MASK,
    MATCH_ADDR,
    MATCH_STATUS_MASK,
    PROGRAM_CTRL_ADDR,
    SHADOW_BASE,
    TOKEN_ARRAY_ADDR,
    TOKEN_EOP_ADDR,
    TOKEN_OTHER,
    TOKEN_ZERO,
    feat_ctrl_profile,
    jtag_restricted,
    match_code,
    plan,
    poll_code,
    program_ctrl_word,
    shadow_addr,
    token_words,
)
from env.sep_efuse_test_lib import (
    SepEfuseFd,
    bit,
    ctrl_bind,
    hook_fail,
    sec_dis_go,
    wait_bit,
)
from env.sep_fabric_common import RESP_SLVERR
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_lcc_golden import (
    DBG_DISABLE_FIELDS,
    dbg_disable_expected,
    fuse_dft_disable_expected,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, SEP_LIFECYCLE_CTRL, register_fields

TEST = "sep_lcc_state_codeword_rand_test"

FEAT_CTRL = SEP_LIFECYCLE_CTRL.addr("FEAT_CTRL")
READ_TIMEOUT = EFUSE_INTERFACE_CTRL.addr("EFUSE_READ_REQ_TIMEOUT")
READ_TIMEOUT_FIELDS = EFUSE_INTERFACE_CTRL.field_mask(
    "EFUSE_READ_REQ_TIMEOUT", "read_req_timeout_cycles"
) | EFUSE_INTERFACE_CTRL.field_mask("EFUSE_READ_REQ_TIMEOUT", "read_req_timout_enable")
DEMOTE_ADDR = {1: SEP_LIFECYCLE_CTRL.addr("DEMOTE_1"), 2: SEP_LIFECYCLE_CTRL.addr("DEMOTE_2")}
DEMOTE_BIT = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "demote")
RSVD_MASK = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "rsvd")
RSVD_BITS = tuple(b for b in range(64) if (RSVD_MASK >> b) & 1)
ALL_ONES = (1 << 64) - 1
# Bad rail values of an inject epoch: both rails 0, both rails 1.
BAD_VALUES = (0, 1)
# Demotion set between the two walks: (DEMOTE_1, DEMOTE_2).
DEMOTE_SETS = ((1, 0), (0, 1), (1, 1))
# Clocks an epoch holds before its register reads; the FCOV gate-port point
# samples a condition once it has held 8 clocks.
EPOCH_HOLD = 16
# dbg_disable ports of a gated path: the ones that FEAT_CTRL = 0 closes.
GATED_DBG = tuple(k for k, v in dbg_disable_expected(0).items() if v == 1)
FUSE_PORTS = {"sep": "sep_fuse_dft_disable_o", "smc": "smc_fuse_dft_disable_o"}


def _fuse_want(feat: int) -> dict[str, int]:
    """Level of each fuse DFT port for the ``FEAT_CTRL`` golden ``feat`` (1 = disabled)."""
    exp = fuse_dft_disable_expected(feat)
    return {k: exp[sig.removesuffix("_o")] for k, sig in FUSE_PORTS.items()}


_WALK_SALT = 0x5349_4749_4E54_5741
_READS_SALT = 0x4A54_4147_5245_4144
NIBBLE_CONTROL = 0b0111
OKAY = 0
# Read data of a JTAG read outside the token block in a restricted state or on an
# LC_STATE integrity error (hw/sys/sep/doc/otp_fuse_controller.adoc:157-168).
DENY_RDATA = 0xBADCAB1E
# First graded clock of the gate ports in an epoch, counted from the first clock the
# error reads 1: the ports leave flops on clk_i (lifecycle_controller.adoc:865, :885-886).
GATE_FIRST_CLK = 1
# Bounds (clocks or reads). A timeout fails the check the wait feeds.
SIGINT_BOUND = 200
SDIS_BOUND = 200
MATCH_READS = 400
SENSE_BOUND = 20_000


@pyuvm.test()
class sep_lcc_state_codeword_rand_test(sep_base_test):
    """Integrity error forces FEAT_CTRL to 0, SEC_DIS overrides it, the JTAG filter refuses."""

    required_evidence = (
        "CHK-SIGINT",
        "CHK-SIGINT-PAIRS",
        "CHK-DEMOTE-PAIR-LEVEL",
        "CHK-SIGINT-DEMOTE-REG",
        "CHK-DBG-DISABLE",
        "CHK-FUSE-DFT-CLASS",
        "CHK-SIGINT-SECDIS",
        "CHK-JTAG-SIGINT",
        "CHK-LC-PORT-SIGINT",
        "CHK-LC-SIGINT-RELEASE",
        "CHK-LC-SIGINT-FILTER",
    )

    # -- samples -------------------------------------------------------------

    async def _feat(self) -> tuple[int, int]:
        """64-bit frontdoor read of FEAT_CTRL and the probe right after it."""
        reg = await self.fd.rd64(FEAT_CTRL)
        return reg, self.rd_known(cocotb.top.lcc_feat_ctrl_probe_o)

    async def _cold_reset(self) -> None:
        await RisingEdge(cocotb.top.clk_i)
        await self.resense(max_cycles=SENSE_BOUND)

    def _pairs(self) -> tuple[int, int]:
        return tuple(
            self.rd_known(getattr(cocotb.top, f"lcc_demote_state_{r}_probe_o")) & 0x3
            for r in (1, 2)
        )

    @staticmethod
    def _port(name: str) -> int | None:
        """Bit 0 of a top-level port; None when it is X or Z."""
        v = getattr(cocotb.top, name).value
        return int(v) & 1 if v.is_resolvable else None

    def _fuse_ports(self) -> dict[str, int | None]:
        return {k: self._port(sig) for k, sig in FUSE_PORTS.items()}

    async def _presense_sample(self) -> dict:
        """Gate ports before sense: the first clock after the bring-up ``rst_ni``
        release with sense running, SEC_DIS 0 and both fuse DFT ports known."""
        dut = cocotb.top
        seen_low = False
        clk = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            rst = dut.rst_ni.value
            if not rst.is_resolvable or int(rst) == 0:
                seen_low = True
                continue
            if not seen_low:
                continue
            got = {
                **self._fuse_ports(),
                "sense_done": self._port("sep_fuse_sense_done_o"),
                "sdis": self._port("lcc_security_disable_probe_o"),
                "clk": clk,
            }
            clk += 1
            known = got["sep"] is not None and got["smc"] is not None
            if got["sense_done"] != 0 or (got["sdis"] == 0 and known) or clk > SENSE_BOUND:
                return got

    async def _gate_levels(self, label: str, feat: int) -> None:
        """Gated ``dbg_disable`` ports and fuse DFT ports before a walk, after ``ReadOnly``.

        ``feat`` is the ``FEAT_CTRL`` golden of the walk.
        """
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        dbg = {k: self._port(f"dbg_disable_{k}_o") for k in GATED_DBG}
        self.pre_levels.append((label, dbg, self._fuse_ports(), feat))
        await RisingEdge(cocotb.top.clk_i)

    # -- checks --------------------------------------------------------------

    @staticmethod
    async def _watch(st: dict, sample) -> None:
        """Call ``sample(st)`` on every clock until ``st["stop"]``.

        The caller sets ``stop`` in the clock in which it lowers the inject, before
        ``ReadOnly``, so that clock is not sampled.
        """
        while True:
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if st["stop"]:
                return
            sample(st)

    def _filter_sample(self, st: dict) -> None:
        """One clock of CHK-LC-SIGINT-FILTER."""
        sig = self._port("lcc_sigint_err_probe_o")
        if st["bad"] is None and sig != 0:
            st["bad"] = f"clk{st['clocks']}:lc_sigint_err={sig}"
        st["clocks"] += 1

    def _filter_watch(self) -> tuple[dict, cocotb.task.Task]:
        """Start CHK-LC-SIGINT-FILTER in the ``ReadOnly`` phase of its first clock."""
        st = {"stop": False, "clocks": 0, "bad": None}
        self._filter_sample(st)
        return st, cocotb.start_soon(self._watch(st, self._filter_sample))

    async def _filter_grade(self, st: dict, task: cocotb.task.Task) -> None:
        """Grade the window after ``stop``; returns in the ``ReadOnly`` phase."""
        await task
        self.chk.ok(
            "LC-SIGINT-FILTER",
            st["clocks"] > 0 and st["bad"] is None,
            clocks=st["clocks"],
            first_bad=st["bad"] or "none",
        )

    @staticmethod
    def _pairs_diff(exp: tuple[int, int]) -> str | None:
        """Both demote pairs when they differ from ``exp`` (``x`` for an X or Z), else None."""
        pairs = tuple(
            int(p.value) & 0x3 if p.value.is_resolvable else None
            for p in (cocotb.top.lcc_demote_state_1_probe_o, cocotb.top.lcc_demote_state_2_probe_o)
        )
        if pairs == exp:
            return None
        return ",".join("x" if p is None else f"0b{p:02b}" for p in pairs)

    def _epoch_sample(self, st: dict) -> None:
        """One clock of an epoch: the error, FEAT_CTRL, the demote pairs, ``lc_state_o``
        and, from ``GATE_FIRST_CLK``, the gate ports."""
        clk = st["clocks"]
        st["clocks"] += 1
        sig = self._port("lcc_sigint_err_probe_o")
        v = cocotb.top.lcc_feat_ctrl_probe_o.value
        feat = int(v) if v.is_resolvable else None
        if st["bad"] is None and (sig != 1 or feat != 0):
            st["bad"] = f"clk{clk}:sigint={sig},feat={'x' if feat is None else hex(feat)}"
        pairs = self._pairs_diff(st["exp_pairs"])
        if st["pair_bad"] is None and pairs is not None:
            st["pair_bad"] = f"clk{clk}:{pairs}"
        pv = cocotb.top.lc_state_probe_o.value
        st["port"] = int(pv) if pv.is_resolvable else None
        if st["port_bad"] is None and st["port"] != st["legal"]:
            st["port_bad"] = f"clk{clk}:{pv}"
        if clk < GATE_FIRST_CLK:
            return
        st["gate_clocks"] += 1
        dbg = {k: self._port(f"dbg_disable_{k}_o") for k in GATED_DBG}
        fuse = self._fuse_ports()
        if st["dbg_bad"] is None and any(v != 1 for v in dbg.values()):
            st["dbg_bad"] = f"clk{clk}:" + ",".join(f"{k}={v}" for k, v in dbg.items() if v != 1)
        for k, want in _fuse_want(0).items():
            if fuse[k] != want:
                st["fuse_bad"].setdefault(k, f"clk{clk}:{fuse[k]}")

    async def _epoch(self, mask: int, value: int, walk: dict) -> None:
        """One inject epoch: raise the error on the pairs of ``mask`` at ``value``."""
        dut = cocotb.top
        n, sip, sys_ = walk["n"], walk["sip"], walk["sys"]
        cell = dict(
            n=f"0x{n:x}",
            mask=f"0x{mask:x}",
            value=value,
            demoted=walk["dem_label"],
        )
        pre_sigint, pre_feat = await self._pre_sample()
        if pre_sigint != 0 or pre_feat != walk["pre_exp"]:
            self.restores += 1
            self.chk.info(
                "SIGINT-RESTORE",
                **cell,
                sigint=pre_sigint,
                feat="x" if pre_feat is None else f"0x{pre_feat:016x}",
                exp_feat=f"0x{walk['pre_exp']:016x}",
                action="cold_reset" + ("+demotion" if "dem_written" in walk else ""),
            )
            await self._cold_reset()
            if "dem_written" in walk:
                await self._write_demotion(walk["dem_written"])
            pre_sigint, pre_feat = await self._pre_sample()
        await RisingEdge(dut.clk_i)
        self._set_pin(dut, "lc_sigint_pair_mask_i", mask)
        self._set_pin(dut, "lc_sigint_bad_value_i", value)
        self._set_pin(dut, "lc_sigint_inject_i", 1)
        applied, waited = None, None
        rise_bad = None
        rise_clocks = 0
        for k in range(SIGINT_BOUND + 1):
            await ReadOnly()
            pairs = self._pairs_diff(walk["exp_pairs"])
            rise_clocks += 1
            if rise_bad is None and pairs is not None:
                rise_bad = f"rise+{k}:{pairs}"
            if applied is None and self._dec_broken() == (mask, value):
                applied = k
            if waited is None and self._port("lcc_sigint_err_probe_o") == 1:
                waited = k
            if applied is not None and waited is not None:
                break
            await RisingEdge(dut.clk_i)
        legal = (~n & 0xF) << 4 | n
        st = {
            "stop": False,
            "clocks": 0,
            "bad": None,
            "pair_bad": rise_bad,
            "exp_pairs": walk["exp_pairs"],
            "legal": legal,
            "port": None,
            "port_bad": None,
            "gate_clocks": 0,
            "dbg_bad": None,
            "fuse_bad": {},
        }
        task = None
        if waited is not None:
            self._epoch_sample(st)
            task = cocotb.start_soon(self._watch(st, self._epoch_sample))
        await ClockCycles(dut.clk_i, EPOCH_HOLD)
        feat, probe = await self._feat()
        last = walk["last"] and (mask, value) == walk["final"]
        if last:
            dem_rb = {r: await self.fd.rd64(DEMOTE_ADDR[r]) for r in (1, 2)}
        await ClockCycles(dut.clk_i, 2)
        st["stop"] = True
        self._set_pin(dut, "lc_sigint_inject_i", 0)
        if task is not None:
            await task
        await RisingEdge(dut.clk_i)
        released = await wait_bit(self, "lcc_sigint_err_probe_o", 0, SIGINT_BOUND)
        rel_dec = self._dec_broken()
        if released is None or rel_dec is None or rel_dec[0] != 0:
            self.unreleased.append(f"{mask:x}/{value}/{walk['dem_label']}")

        self.walk_count += 1
        if applied is not None:
            self.applied += 1
        fail_row = feat_ctrl_profile(n, sip, sys_, sigint_err=1)
        self.chk.ctrl(
            "SIGINT-FRESH",
            pre_sigint == 0 and pre_feat == walk["pre_exp"],
            **cell,
            pre_sigint=pre_sigint,
            pre_feat="x" if pre_feat is None else f"0x{pre_feat:016x}",
            exp_feat=f"0x{walk['pre_exp']:016x}",
        )
        self.chk.ok(
            "SIGINT",
            walk["ctl_ok"]
            and waited is not None
            and st["clocks"] > 0
            and st["bad"] is None
            and feat == fail_row.value
            and probe == fail_row.value,
            **cell,
            role=walk["role"],
            clocks=st["clocks"],
            first_bad=st["bad"] or "none",
            exp_feat=f"0x{fail_row.value:x}",
            got_feat=f"0x{feat:x}",
            got_probe=f"0x{probe:x}",
            sigint_wait_clks=waited if waited is not None else "timeout",
            applied_clks=applied if applied is not None else "none",
            pre_sigint=pre_sigint,
            pre_feat="x" if pre_feat is None else f"0x{pre_feat:016x}",
            ctl=walk["ctl"],
            src=fail_row.source,
        )
        self.chk.ok(
            "SIGINT-PAIRS",
            walk["pair_ctl_ok"]
            and waited is not None
            and st["clocks"] > 0
            and st["pair_bad"] is None,
            **cell,
            clocks=st["clocks"],
            # The last clock of the wait loop is also the first one of ``clocks``.
            clocks_from_rise=max(rise_clocks - 1, 0) + st["clocks"],
            exp=",".join(f"0b{p:02b}" for p in walk["exp_pairs"]),
            first_bad=st["pair_bad"] or "none",
            ctl=walk["pair_ctl"],
        )
        self.chk.ok(
            "LC-PORT-SIGINT",
            st["clocks"] > 0 and st["port_bad"] is None,
            **cell,
            clocks=st["clocks"],
            first_bad=st["port_bad"] or "none",
            port="x" if st["port"] is None else f"0x{st['port']:02x}",
            legal=f"0x{legal:02x}",
        )
        self.epoch_gates.append((f"{mask:x}/{value}/{walk['dem_label']}", st))
        if last:
            exp = walk["dem_written"]
            before = walk["dem_before"]
            self.chk.ok(
                "SIGINT-DEMOTE-REG",
                all(dem_rb[r] == exp[r] and before[r] == exp[r] for r in (1, 2)),
                **cell,
                exp_1=f"0x{exp[1]:016x}",
                got_1=f"0x{dem_rb[1]:016x}",
                before_1=f"0x{before[1]:016x}",
                exp_2=f"0x{exp[2]:016x}",
                got_2=f"0x{dem_rb[2]:016x}",
                before_2=f"0x{before[2]:016x}",
            )
        if not self.release_logged:
            self.release_logged = True
            await RisingEdge(dut.clk_i)
            rel_feat, rel_probe = await self._feat()
            rel_sigint = self._port("lcc_sigint_err_probe_o")
            self.chk.ok(
                "LC-SIGINT-RELEASE",
                released is not None
                and rel_dec is not None
                and rel_dec[0] == 0
                and rel_sigint == 0
                and rel_feat == walk["pre_exp"]
                and rel_probe == walk["pre_exp"],
                **cell,
                release_clks=released if released is not None else "none",
                broken_pairs="x" if rel_dec is None else f"0x{rel_dec[0]:x}",
                sigint=rel_sigint,
                exp_feat=f"0x{walk['pre_exp']:016x}",
                feat=f"0x{rel_feat:016x}",
                probe=f"0x{rel_probe:016x}",
            )

    async def _pre_sample(self) -> tuple[int | None, int | None]:
        """``lcc_sigint_err_probe_o`` and ``lcc_feat_ctrl_probe_o`` at the next clock."""
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        v = cocotb.top.lcc_feat_ctrl_probe_o.value
        return self._port("lcc_sigint_err_probe_o"), int(v) if v.is_resolvable else None

    def _dec_broken(self) -> tuple[int, int | str] | None:
        """Broken pairs at the lifecycle decoder input: (pair mask, rail value).

        Pair i is ``{data_i[pairs + i], data_i[i]}``; a broken pair has equal rails.
        The value is ``mixed`` when broken pairs differ in rail value.
        """
        v = self.dec_in.value
        if not v.is_resolvable:
            return None
        pairs = len(self.dec_in) // 2
        d = int(v)
        lo, hi = d & ((1 << pairs) - 1), d >> pairs
        broken = ~(lo ^ hi) & ((1 << pairs) - 1)
        rails = {(lo >> i) & 1 for i in range(pairs) if (broken >> i) & 1}
        return broken, (rails.pop() if len(rails) == 1 else "mixed")

    async def _walk(self, walk: dict) -> None:
        pairs = len(cocotb.top.lc_state_probe_o) // 2
        order = [(m, v) for m in range(1, 1 << pairs) for v in BAD_VALUES]
        self.epochs_exp += len(order)
        self.rng.shuffle(order)
        walk["final"] = order[-1]
        self.chk.info(
            "SIGINT-WALK",
            demoted=walk["dem_label"],
            order=",".join(f"{m:x}/{v}" for m, v in order),
        )
        for mask, value in order:
            await self._epoch(mask, value, walk)
        end_sigint, end_feat = await self._pre_sample()
        self.walk_ends.append((end_sigint, end_feat, walk["pre_exp"]))

    async def _write_demotion(self, written: dict[int, int]) -> None:
        """64-bit write of ``written[r]`` to ``DEMOTE_<r>``; the response is logged only."""
        for r in (1, 2):
            resp = await self.fd.wr_graded_by_readback(DEMOTE_ADDR[r], written[r], length=8)
            self.chk.info("LCC-WR-RESP", reg=f"DEMOTE_{r}", wdata=f"0x{written[r]:016x}", resp=resp)

    async def _set_demotion(self) -> dict:
        """Write the drawn demotion with one ``rsvd`` marker bit in each register."""
        await RisingEdge(cocotb.top.clk_i)
        dsel = self.rng.choice(DEMOTE_SETS)
        written = {
            r: (DEMOTE_BIT if dsel[r - 1] else 0) | (1 << self.rng.choice(RSVD_BITS))
            for r in (1, 2)
        }
        await self._write_demotion(written)
        before = {r: await self.fd.rd64(DEMOTE_ADDR[r]) for r in (1, 2)}
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        pairs = self._pairs()
        await RisingEdge(cocotb.top.clk_i)
        label = {(1, 0): "d1", (0, 1): "d2", (1, 1): "d1d2"}[dsel]
        return {
            "dsel": dsel,
            "label": label,
            "written": written,
            "before": before,
            "pairs": pairs,
        }

    async def _legs_a_b(self, n: int, sip: int, sys_: int) -> None:
        dut = cocotb.top
        role = "control" if n == NIBBLE_CONTROL else "new"
        ctl_row = feat_ctrl_profile(n, sip, sys_)
        self.logger.info("GOLDEN ctl n=0x%x %s value=0x%016x", n, ctl_row.log(), ctl_row.value)
        ctl_feat, ctl_probe = await self._feat()
        ctl_sigint = bit(self, "lcc_sigint_err_probe_o")
        ref_pairs = self._pairs()
        ctl_ok = (
            ctl_row.value != 0
            and ctl_feat == ctl_row.value
            and ctl_probe == ctl_row.value
            and ctl_sigint == 0
        )
        ctl = (
            f"feat=0x{ctl_feat:016x},probe=0x{ctl_probe:016x},"
            f"exp=0x{ctl_row.value:016x},sigint={ctl_sigint},row={ctl_row.row}"
        )

        # Leg A, inject walks. The 0111 cell of leg A is a control and is not
        # credited, so its window opens at leg B.
        if role == "new":
            open_graded_window(TEST, self.logger)
        self.walk_count = 0
        self.applied = 0
        self.epochs_exp = 0
        self.dec_in = dut.lc_dec_data_probe_o
        self.epoch_gates: list[tuple[str, dict]] = []
        self.unreleased: list[str] = []
        self.restores = 0
        self.walk_ends: list[tuple[int | None, int | None, int]] = []
        self.release_logged = False
        self.pre_levels: list[tuple[str, dict, dict, int]] = []
        await self._gate_levels("none", ctl_row.value)
        walk = {
            "n": n,
            "sip": sip,
            "sys": sys_,
            "role": role,
            "ctl_ok": ctl_ok,
            "ctl": ctl,
            "pre_exp": ctl_row.value,
            "dem_label": "none",
            "exp_pairs": ref_pairs,
            "pair_ctl_ok": True,
            "pair_ctl": "undemoted",
            "last": False,
        }
        await self._walk(walk)

        d = await self._set_demotion()
        pair_ctl_ok = all(
            (d["pairs"][r - 1] != ref_pairs[r - 1]) == bool(d["dsel"][r - 1]) for r in (1, 2)
        )
        want = tuple((v ^ 1) << 1 | v for v in d["dsel"])
        self.chk.ok(
            "DEMOTE-PAIR-LEVEL",
            ref_pairs == (0b10, 0b10) and d["pairs"] == want,
            demoted=d["label"],
            undemoted_1=f"0b{ref_pairs[0]:02b}",
            undemoted_2=f"0b{ref_pairs[1]:02b}",
            level_1=f"0b{d['pairs'][0]:02b}",
            level_2=f"0b{d['pairs'][1]:02b}",
            exp_undemoted="0b10",
            exp_level_1=f"0b{want[0]:02b}",
            exp_level_2=f"0b{want[1]:02b}",
        )
        walk.update(
            dem_label=d["label"],
            exp_pairs=d["pairs"],
            pair_ctl_ok=pair_ctl_ok,
            pair_ctl=(
                f"ref={ref_pairs[0]:02b}{ref_pairs[1]:02b},"
                f"demoted={d['pairs'][0]:02b}{d['pairs'][1]:02b},sel={d['label']}"
            ),
            dem_written=d["written"],
            dem_before=d["before"],
            pre_exp=feat_ctrl_profile(
                n, sip, sys_, demote_1=d["dsel"][0], demote_2=d["dsel"][1]
            ).value,
            last=True,
        )
        await self._gate_levels(d["label"], walk["pre_exp"])
        await self._walk(walk)
        self.chk.ctrl(
            "SIGINT-EPOCHS",
            self.applied == self.epochs_exp,
            count=self.applied,
            exp=self.epochs_exp,
            epochs=self.walk_count,
        )
        self.chk.ok(
            "LC-SIGINT-RELEASE",
            self.walk_count == self.epochs_exp
            and not self.unreleased
            and self.restores == 0
            and len(self.walk_ends) == 2
            and all(sig == 0 and feat == exp for sig, feat, exp in self.walk_ends),
            stage="walks",
            epochs=self.walk_count,
            unreleased=len(self.unreleased),
            first_unreleased=self.unreleased[0] if self.unreleased else "none",
            restores=self.restores,
            **{
                f"{name}_{k}": "x" if v is None else f"0x{v:x}"
                for k, end in enumerate(self.walk_ends, 1)
                for name, v in zip(("end_sigint", "end_feat", "end_exp"), end)
            },
        )

        # Leg B: SEC_DIS over the integrity error on every pair, then a mismatch.
        # The walk returns in the read-only phase; the clock edge leaves it before
        # the gate write.
        await RisingEdge(dut.clk_i)
        open_graded_window(TEST, self.logger)
        self._set_pin(dut, "lc_sigint_pair_mask_i", 0)
        self._set_pin(dut, "lc_sigint_bad_value_i", 0)
        self._set_pin(dut, "lc_sigint_inject_i", 1)
        if await wait_bit(self, "lcc_sigint_err_probe_o", 1, SIGINT_BOUND) is None:
            hook_fail(
                self.chk,
                n=f"0x{n:x}",
                reason="lcc_sigint_err_probe_o stayed 0 under the leg B inject",
                bound=SIGINT_BOUND,
            )
        reach = [(self._dec_broken(), self._pairs_diff(d["pairs"]))]
        await RisingEdge(dut.clk_i)
        code_m, reads_m = await sec_dis_go(self.fd, TOKEN_ZERO, CODE_MATCH, max_reads=MATCH_READS)
        rose = await wait_bit(self, "lcc_security_disable_probe_o", 1, SDIS_BOUND)
        if code_m != CODE_MATCH or rose is None:
            hook_fail(
                self.chk,
                n=f"0x{n:x}",
                reason="security_disable_o did not rise on the TOKEN_ZERO match",
                code=f"0x{(code_m or 0):02x}",
                reads=reads_m,
            )
        await RisingEdge(dut.clk_i)
        on_feat, on_probe = await self._feat()
        on_sigint = bit(self, "lcc_sigint_err_probe_o")
        on_sdis = bit(self, "lcc_security_disable_probe_o")
        reach.append((self._dec_broken(), self._pairs_diff(d["pairs"])))
        opened = self._fuse_ports()
        opened_dbg = {k: self._port(f"dbg_disable_{k}_o") for k in DBG_DISABLE_FIELDS}
        on_row = feat_ctrl_profile(n, sip, sys_, sec_dis=1, sigint_err=1)
        code_mm, reads_mm = await sec_dis_go(
            self.fd, TOKEN_OTHER, CODE_MISMATCH, max_reads=MATCH_READS
        )
        off_feat, off_probe = await self._feat()
        off_sigint = bit(self, "lcc_sigint_err_probe_o")
        reach.append((self._dec_broken(), self._pairs_diff(d["pairs"])))
        off_row = feat_ctrl_profile(n, sip, sys_, sec_dis=0, sigint_err=1)
        broken_exp = ((1 << len(self.dec_in) // 2) - 1, 0)
        self.chk.ctrl(
            "SIGINT-SECDIS-REACH",
            all(r == (broken_exp, None) for r in reach),
            samples="before_go,all_ones,after_mismatch",
            dec_broken=";".join(str(dec) for dec, _ in reach),
            exp_broken=broken_exp,
            pairs_diff=";".join(diff or "none" for _, diff in reach),
            exp_pairs=",".join(f"0b{p:02b}" for p in d["pairs"]),
        )
        self.chk.ok(
            "SIGINT-SECDIS",
            on_row.value == ALL_ONES
            and on_feat == on_row.value
            and on_probe == on_row.value
            and on_sigint == 1
            and on_sdis == 1
            and code_mm == CODE_MISMATCH
            and off_feat == off_row.value
            and off_probe == off_row.value
            and off_sigint == 1,
            n=f"0x{n:x}",
            demoted=d["label"],
            got_feat=f"0x{on_feat:016x}",
            got_probe=f"0x{on_probe:016x}",
            sigint=on_sigint,
            sdis=on_sdis,
            after_mismatch=f"0x{off_feat:x}",
            after_mismatch_probe=f"0x{off_probe:x}",
            after_mismatch_sigint=off_sigint,
            code_match=f"0x{code_m:02x}",
            code_mismatch=f"0x{(code_mm or 0):02x}",
            mismatch_reads=reads_mm,
            src=on_row.source,
        )
        self._dbg_class(opened_dbg, on_sdis)
        self._fuse_class(opened, on_sdis)
        close_graded_window(self.logger)
        self._set_pin(dut, "lc_sigint_inject_i", 0)
        await RisingEdge(dut.clk_i)
        self._set_pin(dut, "lc_sigint_pair_mask_i", 0)
        await self._cold_reset()

    def _dbg_class(self, opened: dict, open_sdis: int) -> None:
        """Gated ``dbg_disable`` ports: 1 on every graded clock of every epoch, 0 under the
        leg B match, and before each walk at the level of its profile row."""
        bad = [f"{tag}:{st['dbg_bad']}" for tag, st in self.epoch_gates if st["dbg_bad"]]
        clocks_min = min(st["gate_clocks"] for _tag, st in self.epoch_gates)
        pre_bad = [
            f"{lbl}:{k}={d[k]}"
            for lbl, d, _f, feat in self.pre_levels
            for k in GATED_DBG
            if d[k] != dbg_disable_expected(feat)[k]
        ]
        open_bad = [f"{k}={opened[k]}" for k in GATED_DBG if opened[k] != 0]
        pre_open = [f"{lbl}:{k}" for lbl, d, *_ in self.pre_levels for k in GATED_DBG if d[k] == 0]
        if not pre_open:
            self.chk.info(
                "DBG-DISABLE-NODISC",
                reason="every gated port read 1 before both walks",
                walks=len(self.pre_levels),
            )
        self.chk.ok(
            "DBG-DISABLE",
            open_sdis == 1
            and not open_bad
            and len(self.epoch_gates) == self.epochs_exp
            and clocks_min > 0
            and not bad
            and len(self.pre_levels) == 2
            and not pre_bad,
            stage="sigint",
            gated=len(GATED_DBG),
            epochs=len(self.epoch_gates),
            clocks_min=clocks_min,
            mismatches=len(bad),
            first_bad=bad[0] if bad else "none",
            open_ctl_bad=",".join(open_bad) or "none",
            pre_open=len(pre_open),
            pre_bad=";".join(pre_bad) or "none",
        )

    def _fuse_class(self, opened: dict, open_sdis: int) -> None:
        """Each fuse DFT port: disabled before sense and on every graded clock of every
        epoch, open under the leg B match, and before each walk at the level of its
        profile row."""
        closed = self.closed_ctl
        presense_ok = closed["sense_done"] == 0 and closed["sdis"] == 0 and open_sdis == 1
        exp_closed, exp_open = _fuse_want(0), _fuse_want(ALL_ONES)
        clocks_min = min(st["gate_clocks"] for _tag, st in self.epoch_gates)
        for k in FUSE_PORTS:
            bad = [
                f"{tag}:{st['fuse_bad'][k]}" for tag, st in self.epoch_gates if k in st["fuse_bad"]
            ]
            pre_bad = [
                f"{lbl}:got={f[k]},exp={_fuse_want(feat)[k]}"
                for lbl, _d, f, feat in self.pre_levels
                if f[k] != _fuse_want(feat)[k]
            ]
            moved = [lbl for lbl, _d, f, _feat in self.pre_levels if f[k] == exp_open[k]]
            if not moved:
                self.chk.info(
                    "FUSE-DFT-NODISC",
                    port=FUSE_PORTS[k],
                    reason="the port did not read open before either walk",
                    walks=len(self.pre_levels),
                )
            self.chk.ok(
                "FUSE-DFT-CLASS",
                presense_ok
                and closed[k] == exp_closed[k]
                and opened[k] == exp_open[k]
                and len(self.epoch_gates) == self.epochs_exp
                and clocks_min > 0
                and not bad
                and len(self.pre_levels) == 2
                and not pre_bad,
                stage="sigint",
                port=FUSE_PORTS[k],
                closed=closed[k],
                exp_closed=exp_closed[k],
                open=opened[k],
                exp_open=exp_open[k],
                epochs=len(self.epoch_gates),
                clocks_min=clocks_min,
                mismatches=len(bad),
                first_bad=bad[0] if bad else "none",
                closed_sense_done=closed["sense_done"],
                closed_sdis=closed["sdis"],
                closed_clk=closed["clk"],
                pre_open_walks=len(moved),
                pre_bad=";".join(pre_bad) or "none",
            )

    # -- leg C ---------------------------------------------------------------

    async def _jtag(self, *, write: bool, addr: int, wdata: int = 0) -> tuple[int, int]:
        return await self.jtag_axil_op(write=write, addr=addr, wdata=wdata)

    async def _leg_c(self, leg: dict, sip_staged: int, image: SepEfuseImage) -> None:
        dut = cocotb.top
        word = leg["jtag_shadow_word"]
        shadow = SHADOW_BASE + 4 * word
        ctl_bit, drawn_bit = leg["ctl_bit"], leg["drawn_bit"]
        c1, c2 = leg["c1"], leg["c2"]
        sip_addr = shadow_addr("SIP_DIS")

        # Control epoch, no inject.
        probe0 = bit(self, "jtag_filter_lc_sigint_err_probe_o")
        r_sh, _ = await self._jtag(write=False, addr=shadow)
        r_pg, _ = await self._jtag(write=False, addr=PROGRAM_CTRL_ADDR)
        r_wr, _ = await self._jtag(
            write=True, addr=shadow_addr("SIP_DIS", ctl_bit // 32), wdata=1 << (ctl_bit % 32)
        )
        sip_ctl = await self.fd.rd64(sip_addr)
        r_cw, _ = await self._jtag(write=True, addr=READ_TIMEOUT, wdata=c1)
        cw = await self.fd.rd(READ_TIMEOUT)
        ctl_bit_set = (sip_ctl >> ctl_bit) & 1 == 1 and (sip_ctl >> drawn_bit) & 1 == 0
        ctl_cw_landed = cw & READ_TIMEOUT_FIELDS == c1
        ctl_ok = self.chk.ctrl(
            "JTAG-SIGINT-CONTROL",
            probe0 == 0
            and (r_sh, r_pg, r_wr, r_cw) == (OKAY, OKAY, OKAY, OKAY)
            and ctl_bit_set
            and ctl_cw_landed
            and sip_ctl == sip_staged | (1 << ctl_bit),
            filter_err=probe0,
            shadow_word=word,
            resp_shadow=r_sh,
            resp_program_ctrl=r_pg,
            resp_sip_wr=r_wr,
            resp_cw=r_cw,
            sip_dis=f"0x{sip_ctl:016x}",
            ctl_bit=ctl_bit,
            drawn_bit=drawn_bit,
            cw=f"0x{cw:08x}",
            c1=f"0x{c1:07x}",
        )
        ctl = {
            "ctl_resp": "OKAY" if (r_sh, r_pg) == (OKAY, OKAY) else "ERR",
            "ctl_wr_resp": "OKAY" if r_wr == OKAY else "ERR",
            "ctl_bit_set": ctl_bit_set,
            "ctl_cw_resp": "OKAY" if r_cw == OKAY else "ERR",
            "ctl_cw_landed": ctl_cw_landed,
        }

        # Injection epoch.
        open_graded_window(TEST, self.logger)
        self._set_pin(dut, "jtag_filter_lc_sigint_inject_i", 1)
        waited = await wait_bit(self, "jtag_filter_lc_sigint_err_probe_o", 1, SIGINT_BOUND)
        if waited is None:
            await RisingEdge(dut.clk_i)
            close_graded_window(self.logger)
            hook_fail(
                self.chk,
                reason="jtag_filter_lc_sigint_err_probe_o stayed 0 under the inject",
                bound=SIGINT_BOUND,
            )
        filter_st, filter_task = self._filter_watch()
        sip_before = await self.fd.rd64(sip_addr)

        def line(tgt: str, op: str, exp: str, resp: int, ok: bool, **extra) -> None:
            err = bit(self, "jtag_filter_lc_sigint_err_probe_o")
            good = resp == (OKAY if exp == "allow" else RESP_SLVERR)
            self.chk.ok(
                "JTAG-SIGINT",
                ctl_ok and err == 1 and good and ok,
                filter_err=err,
                tgt=tgt,
                op=op,
                exp=exp,
                resp=resp,
                **extra,
                **ctl,
            )

        for tgt, addr in (("shadow", shadow), ("ifctl", PROGRAM_CTRL_ADDR)):
            resp, data = await self._jtag(write=False, addr=addr)
            line(
                tgt,
                "rd",
                "deny",
                resp,
                data == DENY_RDATA,
                addr=f"0x{addr:08x}",
                data=f"0x{data:08x}",
                exp_data=f"0x{DENY_RDATA:08x}",
            )

        resp, _ = await self._jtag(
            write=True, addr=shadow_addr("SIP_DIS", drawn_bit // 32), wdata=1 << (drawn_bit % 32)
        )
        sip_after = await self.fd.rd64(sip_addr)
        line(
            "shadow",
            "wr",
            "deny",
            resp,
            sip_after == sip_ctl and sip_before == sip_ctl and (sip_after >> drawn_bit) & 1 == 0,
            addr=f"0x{sip_addr:08x}",
            drawn_bit=drawn_bit,
            sip_dis_ctl=f"0x{sip_ctl:016x}",
            sip_dis_before=f"0x{sip_before:016x}",
            sip_dis_after=f"0x{sip_after:016x}",
        )

        resp, _ = await self._jtag(write=True, addr=READ_TIMEOUT, wdata=c2)
        cw_after = await self.fd.rd(READ_TIMEOUT)
        line(
            "ifctl",
            "wr",
            "deny",
            resp,
            cw_after & READ_TIMEOUT_FIELDS == c1,
            addr=f"0x{READ_TIMEOUT:08x}",
            reg=f"0x{cw_after & READ_TIMEOUT_FIELDS:08x}",
            exp_reg=f"0x{c1:08x}",
        )

        words = token_words(TOKEN_OTHER)
        order = leg["token_order"]
        for k in order:
            addr = TOKEN_ARRAY_ADDR[CH_SIP][k]
            resp, _ = await self._jtag(write=True, addr=addr, wdata=words[k])
            line("token_word", "wr", "allow", resp, True, addr=f"0x{addr:08x}", index=k)
        for k in order:
            addr = TOKEN_ARRAY_ADDR[CH_SIP][k]
            resp, rb = await self._jtag(write=False, addr=addr)
            line(
                "token_word",
                "rd",
                "allow",
                resp,
                rb == words[k],
                addr=f"0x{addr:08x}",
                index=k,
                data=f"0x{rb:08x}",
                exp_data=f"0x{words[k]:08x}",
            )
        golden = match_code(CH_SIP, TOKEN_OTHER, image)
        pre = await self.fd.rd(MATCH_ADDR[CH_SIP]) & MATCH_STATUS_MASK
        resp, _ = await self._jtag(write=True, addr=TOKEN_EOP_ADDR, wdata=GO_MASK[CH_SIP])
        line("eop", "wr", "allow", resp, True, addr=f"0x{TOKEN_EOP_ADDR:08x}")
        resps: list[int] = []

        async def match_rd(addr: int) -> int:
            resp, data = await self._jtag(write=False, addr=addr)
            resps.append(resp)
            return data

        code, reads = await poll_code(match_rd, CH_SIP, max_reads=MATCH_READS)
        line(
            "match",
            "rd",
            "allow",
            next((r for r in resps if r != OKAY), OKAY),
            code == golden and pre != golden,
            addr=f"0x{MATCH_ADDR[CH_SIP]:08x}",
            data="none" if code is None else f"0x{code:02x}",
            exp_data=f"0x{golden:02x}",
            pre=f"0x{pre:02x}",
            reads=reads,
        )

        close_graded_window(self.logger)
        filter_st["stop"] = True
        self._set_pin(dut, "jtag_filter_lc_sigint_inject_i", 0)
        await self._filter_grade(filter_st, filter_task)
        await self._cold_reset()

    async def _leg_c_reads(self, n: int, seed: int, image: SepEfuseImage) -> None:
        """The read part of leg C, in a leaf whose nibble is not 0000."""
        dut = cocotb.top
        rng = SepSeededRng(seed ^ _READS_SALT)
        word = rng.randrange(0, NUM_FUSE_WORDS)
        k = rng.randrange(0, len(TOKEN_ARRAY_ADDR[CH_SIP]))
        token = TOKEN_ARRAY_ADDR[CH_SIP][k]
        token_value = rng.getrandbits(32)
        pg_word = program_ctrl_word(data=1, enable=0, go=0)
        restricted = jtag_restricted(n)
        if not restricted:
            # A zero word reads the same as a port that returns 0 with OKAY.
            while image.shadow_word(word) == 0:
                word = (word + 1) % NUM_FUSE_WORDS
        shadow = SHADOW_BASE + 4 * word
        self.chk.info(
            "JTAG-SIGINT-READS",
            n=f"0x{n:x}",
            restricted=int(restricted),
            shadow_word=word,
            token_index=k,
            token_value=f"0x{token_value:08x}",
        )
        await self.fd.wr(token, token_value)
        await self.fd.wr(PROGRAM_CTRL_ADDR, pg_word)
        pg_rb = await self.fd.rd(PROGRAM_CTRL_ADDR)

        _width, pg_fields = register_fields(PROGRAM_CTRL_ADDR)
        pg_mask = sum(((1 << f.width) - 1) << f.lsb for f in pg_fields)
        self.chk.ctrl(
            "JTAG-PROGRAM-CTRL-SET",
            pg_rb & pg_mask == pg_word,
            program_ctrl=f"0x{pg_rb:08x}",
            exp_program_ctrl=f"0x{pg_word:08x}",
        )

        # Control epoch, no inject.
        probe0 = bit(self, "jtag_filter_lc_sigint_err_probe_o")
        r_sh, d_sh = await self._jtag(write=False, addr=shadow)
        r_pg, d_pg = await self._jtag(write=False, addr=PROGRAM_CTRL_ADDR)
        r_tk, d_tk = await self._jtag(write=False, addr=token)
        await self.fd.wr(PROGRAM_CTRL_ADDR, 0)
        exp = (RESP_SLVERR, RESP_SLVERR, OKAY) if restricted else (OKAY, OKAY, OKAY)
        ctl_ok = self.chk.ctrl("JTAG-SIGINT-CONTROL", probe0 == 0, n=f"0x{n:x}", filter_err=probe0)
        want_sh = DENY_RDATA if restricted else image.shadow_word(word)
        want_pg = DENY_RDATA if restricted else pg_word
        pg_cmp = 0xFFFF_FFFF if restricted else pg_mask
        policy_ok = self.chk.ok(
            "JTAG-LC-POLICY",
            (r_sh, r_pg, r_tk) == exp
            and d_tk == token_value
            and d_sh == want_sh
            and d_pg & pg_cmp == want_pg & pg_cmp,
            n=f"0x{n:x}",
            restricted=int(restricted),
            shadow_word=word,
            resp_shadow=r_sh,
            resp_program_ctrl=r_pg,
            resp_token=r_tk,
            exp=",".join(str(r) for r in exp),
            data_token=f"0x{d_tk:08x}",
            data_shadow=f"0x{d_sh:08x}",
            exp_shadow=f"0x{want_sh:08x}",
            data_program_ctrl=f"0x{d_pg:08x}",
            exp_program_ctrl=f"0x{want_pg:08x}",
        )

        # Injection epoch.
        open_graded_window(TEST, self.logger)
        self._set_pin(dut, "jtag_filter_lc_sigint_inject_i", 1)
        if await wait_bit(self, "jtag_filter_lc_sigint_err_probe_o", 1, SIGINT_BOUND) is None:
            await RisingEdge(dut.clk_i)
            close_graded_window(self.logger)
            hook_fail(
                self.chk,
                reason="jtag_filter_lc_sigint_err_probe_o stayed 0 under the inject",
                bound=SIGINT_BOUND,
            )
        filter_st, filter_task = self._filter_watch()
        reads = (
            ("shadow", shadow, RESP_SLVERR, DENY_RDATA),
            ("ifctl", PROGRAM_CTRL_ADDR, RESP_SLVERR, DENY_RDATA),
            ("token_word", token, OKAY, token_value),
        )
        # In RMA_CHIPLET the no-inject responses are the positive probe of the SLVERR below.
        probe_ok = restricted or policy_ok
        for tgt, addr, want, want_data in reads:
            resp, data = await self._jtag(write=False, addr=addr)
            err = bit(self, "jtag_filter_lc_sigint_err_probe_o")
            if not probe_ok:
                self.chk.blocked("JTAG-SIGINT", "lc_policy_probe_failed")
                continue
            self.chk.ok(
                "JTAG-SIGINT",
                ctl_ok and err == 1 and resp == want and data == want_data,
                n=f"0x{n:x}",
                filter_err=err,
                tgt=tgt,
                op="rd",
                exp="allow" if want == OKAY else "deny",
                resp=resp,
                addr=f"0x{addr:08x}",
                data=f"0x{data:08x}",
                exp_data=f"0x{want_data:08x}",
            )

        close_graded_window(self.logger)
        filter_st["stop"] = True
        self._set_pin(dut, "jtag_filter_lc_sigint_inject_i", 0)
        released = await wait_bit(self, "jtag_filter_lc_sigint_err_probe_o", 0, SIGINT_BOUND)
        self.chk.info(
            "JTAG-SIGINT-RELEASE", release_clks=released if released is not None else "none"
        )
        await self._filter_grade(filter_st, filter_task)
        await self._cold_reset()

    # -- scenario ------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        p = plan(TEST, seed)
        n = p.lc_raw
        for line in p.log_lines(n=f"0b{n:04b}"):
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        leg_c = bool(p.leg["leg_c"])
        if not leg_c:
            self.required_evidence = (*self.required_evidence, "CHK-JTAG-LC-POLICY")
        self.logger.info(
            "INFO-EVIDENCE-PLAN seed=%d required=%s", seed, ",".join(self.required_evidence)
        )
        close_graded_window(self.logger)
        self.fd = SepEfuseFd(self)
        self.rng = SepSeededRng(seed ^ _WALK_SALT)

        await ctrl_bind(self.chk)
        self.write_efuse_image(p.image)
        presense = cocotb.start_soon(self._presense_sample())
        await self.bring_up_no_cpu(max_cycles=SENSE_BOUND)
        self.closed_ctl = await presense
        await self._legs_a_b(n, p.sip_dis, p.sys_dis)

        if leg_c:
            await self._leg_c(p.leg, p.sip_dis, p.image)
        else:
            await self._leg_c_reads(n, seed, p.image)
        self.chk.finish(f" n=0x{n:x}")
