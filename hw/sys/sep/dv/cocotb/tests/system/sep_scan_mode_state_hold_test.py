# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A scan session (test_en_i = 1 and a scan_rst_ni pulse) moves no SECURE_TM state.

RAND-REP, no_cpu on ``lsu_stub_all_live`` with real fuse sense, VCS only (the
nets can hold X across the scan pulse). The seed draws every eFuse image field
that the leaf does not pin, and the checks take their expected words from the
staged image. It also draws the low width ``w`` of
``scan_rst_ni`` (4 to 64 ``clk_i`` cycles; the floor is an environment
choice), its fall and release ``phase`` (10 to 90 percent of the ``clk_i``
period after a ``clk_i`` rising edge), the order of the two strap legs and
the three strap-flip cycles ``f1``, ``f2`` < ``f3`` (1 to H-1).
Every run runs the strap-0 leg, the strap-1 leg and the SEC_DIS leg (last).
``clk_wdt_i`` runs at ``P_W`` ``clk_i`` periods with its rising edge ``WDT_PHASE_PCT``
percent of a ``clk_i`` period after a ``clk_i`` rising edge (environment choice), so
``aon_rst_n`` (``rst_ni`` synchronized into ``clk_wdt_i``) releases within the tap
bound after each cold boot and no ``clk_wdt_i`` edge meets a ``clk_i`` sample.

Each leg: a cold boot with real fuse sense at the leg strap, DEMOTE_1 and
DEMOTE_2 set and locked, the Key Manager released, then the scan session:
``test_en_i`` 0 to 1, a hold, a ``scan_rst_ni`` pulse of ``w`` cycles with
``test_en_i`` = 1, a hold, ``test_en_i`` 1 to 0, a hold. With ``test_en_i`` = 1
the strap ``test_en_strap_i`` moves to the opposite of the leg strap at cycle
``f1`` of the first hold (it stays there through the pulse), back at cycle
``f2`` of the second hold and to the opposite value again at cycle ``f3``, so it
is opposite at the ``scan_rst_ni`` release and at the ``test_en_i`` fall. It is
set back after the session. Every probe is sampled on every ``clk_i`` rising
edge of the session.

Contract:

* ``hw/sys/sep/doc/test_mode.adoc`` (Entry and Exit): only a cold reset, the
  early capture under SEC_DIS and the fuse-sense completion sample the strap;
  otherwise ``SECURE_TM`` keeps its value. ``hw/sys/sep/doc/reset_controller.adoc``
  (SEP Reset Controller): ``scan_rst_ni`` replaces the outputs of
  ``u_sep_reset_sync``, the scan bypass muxes, ``u_rst_wdt_sync`` and the Key
  Manager reset conditioners; ``hw/sys/sep/doc/port_table.adoc``
  (``scan_rst_ni``): it bypasses the reset synchronizers, which include the two
  of the reference counter. ``scan_rst_ni`` is not a cold reset
  (``hw/sys/sep/doc/clk_rst.adoc``, Reset Architecture).
* ``hw/sys/sep/doc/test_mode.adoc`` (Protection While Active) and
  ``hw/sys/sep/doc/otp_fuse_controller.adoc``: while ``SECURE_TM`` = 1 the
  secret shadow outputs ``CHIPLET_UID``, ``SIP_UID``, ``SYS_UID`` and
  ``CLASS_KEY`` read zero downstream.
* ``hw/sys/sep/doc/otp_fuse_controller.adoc:222-224`` (Shadow Register Updates
  and Test-Mode Protection) and ``hw/sys/sep/doc/test_mode.adoc:55-56``
  (Protection While Active): while ``SECURE_TM`` = 1 the shadows of ``LOCKS``,
  ``LOCKS_SPARE``, ``LC_STATE``, ``SIP_DIS`` and ``SYS_DIS`` take no update from
  any source. Of that set the leaf writes ``SIP_DIS`` word 0 only. Secure test
  mode acts as a shadow write lock (``hw/ip/efuse/doc/architecture.adoc:462-463``),
  and a shadow write that a lock blocks completes with SLVERR
  (``otp_fuse_controller.adoc:117-120``).
* ``hw/sys/sep/doc/attack_countermeasures.adoc`` (a nested ``_n0_scan`` name
  remains Class 1) and ``hw/sys/sep/doc/lifecycle_controller.adoc`` (scan
  classes 1a and 1b): every word of the ``shadow_efuse_values_n0_scan`` storage
  array is a Class-1 shadow word. The Class-1 shadow words are the fields of
  rows 1a and 1b at their ``sep_efuse_map.rdl`` word indices (``CLASS1_FIELDS``).
* ``hw/sys/sep/doc/token_processing.adoc`` (Token Submission) and
  ``hw/sys/sep/doc/security_disable.adoc`` (Reset Persistence): the computed
  digest and its valid bit survive reset and change only at a new start or a
  hash completion. Test enable freezes both (``token_processing.adoc:51-53``).
  The digest comparison is combinational (``:51``) and SEC_DIS needs only a
  valid digest (``:57-60``), so a frozen matching digest keeps the match.

Checkers:
  CTRL-SCAN-PRE         the 14 nets of CTRL-SCAN-REACH read 1 before the session
                        of each leg.
  CTRL-SCAN-REACH        each pulse drives 14 of the 17 replaced reset nets of
                        sep_scan_reset_override_test low on every clk_i edge
                        with scan_rst_ni low (all high before).
  CHK-SCAN-TM-HOLD      secure_tm_o keeps the leg strap value (0 and 1) on
                        every sample of the session while the strap moves
                        (no cold reset and no fuse-sense completion, so no
                        sampling event). Control per session, from the
                        sampled strap with test_en_i = 1: f1 opposite on
                        every scan_rst_ni-low edge and at the release, f2
                        back at the leg value on at least 1 sample, f3
                        opposite on every sample from its move to the
                        test_en_i fall (at least 1).
  CTRL-SCAN-TE-FALL      every session ends with test_en_i = 0 on each sample
                        after its last test_en_i = 1 sample (at least 1).
  CHK-SCAN-SECRET-ZERO  at strap 1 the 32 secret shadow words read 0 on every
                        sample of the session. Control: at strap 0 they read
                        the staged words before the session.
  CTRL-SCAN-SECRET-STORED after the strap-1 session, the shadow storage
                        (shadow_efuse_values_n0_scan and shadow_efuse_values)
                        holds every staged secret word.
  CTRL-SECDIS-SET        security_disable_o goes 0 to 1 at the SEC_DIS go with
                        the token whose digest tb_top binds.
  CHK-SCAN-SECDIS-HOLD  security_disable_o, the SEC_DIS digest and its valid
                        bit keep their values on every sample of the session.
  CHK-SCAN-SECDIS-FREEZE after the last session, with test_en_i = 1, a SEC_DIS
                        go with TOKEN_OTHER leaves the retained digest and its
                        valid bit at the values sampled before the go, on
                        every clock from the go to the test_en_i fall
                        (``hw/sys/sep/doc/port_table.adoc:44``: test_en_i
                        freezes the retained eFuse token digests;
                        ``hw/sys/sep/doc/token_processing.adoc:51-53``). Control
                        (else CTRL-MISSING): before the go the valid bit is 1
                        and the digest is the bound TOKEN_ZERO digest, so a go
                        that is not frozen clears the valid bit and replaces
                        the digest with the TOKEN_OTHER digest; test_en_i
                        and security_disable_o are 1. test_en_i reads 1 on
                        every clock of the check.
  CHK-SCAN-SECDIS-GO     the same frozen go leaves the match: every read of the
                        SEC_DIS match register after the go gives the match
                        code 0x15 (``hw/ip/efuse/regs/efuse_mmr.rdl:58``), and
                        security_disable_o keeps 1 on every clock from the go to
                        the test_en_i fall. Control: CTRL-SECDIS-FREEZE-LIVE
                        shows the mismatch code after the same go with
                        test_en_i = 0.
  CTRL-SECDIS-FREEZE-GO  the eight token writes and the go write of that
                        frozen go each answer OKAY, so the go reached the
                        token block.
  CTRL-SECDIS-FREEZE-LIVE after the test_en_i fall and the eight TOKEN_OTHER
                        word writes, just before the go write, test_en_i is
                        0, the valid bit is 1 and the digest is the bound
                        TOKEN_ZERO digest; the go then clears the valid bit
                        on at least one clock (``token_processing.adoc:52``:
                        a new start clears validity) and the match register
                        then gives the mismatch code. So the clear comes
                        from this go, and the engine that the frozen go
                        reached is live.
  CTRL-SCAN-SHADOW-WR-TE  for each of the four shadow writes below, the DUT
                        input test_en_i reads the value the leg names just
                        before the read before and just after the read after.
  CHK-SCAN-SHADOW-WR    strap-1 leg, after the boot, secure_tm_o = 1: with
                        test_en_i = 0 and then with test_en_i = 1, a
                        frontdoor write of SIP_DIS word 0 with its lowest 0
                        bit set leaves the word: the read before equals the
                        staged word, the write answers SLVERR and the read
                        after equals the read before. The line names the
                        source of the blocked set and the one graded member.
                        Control (CTRL-SCAN-SHADOW-WR-LIVE, strap-0 leg,
                        test_en_i = 0, no write-lock staged): the same write
                        sets the bit (``sep_efuse_map.rdl`` ``LC_DISABLE``,
                        woset).
  CHK-SCAN-SHADOW-WR-OPEN  strap-0 leg, secure_tm_o = 0 and test_en_i = 1:
                        after the control write, a frontdoor write of the
                        next 0 bit of SIP_DIS word 0 answers OKAY and sets
                        the bit. Only SECURE_TM = 1 blocks the shadow
                        (``otp_fuse_controller.adoc:222-226``, a normative and
                        exhaustive list), and a write that no lock blocks
                        does not answer SLVERR (``:117-120``).
  CTRL-SCAN-N0-STAGED    after the first sense, the two shadow storage arrays
                        (shadow_efuse_values and shadow_efuse_values_n0_scan)
                        together hold the 256 staged shadow words, as a
                        multiset.
  CHK-SCAN-N0-CLASS1    after the first sense, every entry of
                        shadow_efuse_values_n0_scan holds the staged value of a
                        Class-1 shadow word and none holds the value of another
                        word; at least one entry holds a non-zero Class-1
                        value. The storage is compacted, so each entry is
                        identified by its value: the image stages every
                        non-Class-1 word to a non-zero value that no Class-1
                        word holds.
  CHK-SCAN-N0-COMPLETE  the same array holds the staged value of each of the 56
                        Class-1 shadow words (``otp_fuse_controller.adoc:22-25``:
                        these fields are held in non-scannable storage;
                        ``hw/sys/smc/doc/scan_protection.adoc:66-73``, ``:131-133``:
                        ``efuse_shadow_regs`` names that array with the
                        ``_n0_scan`` suffix, and only the name carries the
                        exclusion).

Logged, not graded: INFO-SCAN-SENSE-HOLD (``sep_fuse_sense_done_o``),
INFO-SCAN-FEAT-HOLD (``FEAT_CTRL``, the DEMOTE state and lock bits and the
``LC_STATE`` shadow word), INFO-SCAN-CLASS1-NAME (storage names that carry
``_n0_scan``, ``demote`` or ``sense_done``), OBS-SCAN-SECRET0 (in the strap-0
leg, the samples on which the four secret shadow outputs equal the staged words;
open question: whether these outputs keep the sensed words through a scan reset
while ``SECURE_TM`` is 0) and INFO-SCAN-KM-COPY (the three Key Manager OTP copy
signals through each session). ``INFO-SCAN-FEAT-ORIENT`` prints the PROD profile
words of DEMOTE 0/0 and 1/1 (model values) for orientation. The specification does
not state these values under a scan reset.

The graded window (owner code of this test) is open for each session only.
"""

from __future__ import annotations

import re
from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import word_digest
from env.sep_efuse_plan import (
    CH_SEC_DIS,
    CODE_MATCH,
    CODE_MISMATCH,
    DEFAULT_VECTOR,
    DIGEST_FIELDS,
    FIELD_NAMES,
    FIELD_VECTORS,
    MATCH_ADDR,
    MATCH_STATUS_MASK,
    NUM_FUSE_WORDS,
    SECRET_FIELDS,
    TOKEN_OTHER,
    TOKEN_ZERO,
    feat_ctrl_profile,
    field_n_words,
    field_word,
    poll_code,
    shadow_addr,
    token_go,
    token_go_op,
    token_write_ops,
    words_token,
    write_token,
)
from env.sep_efuse_test_lib import (
    SepEfuseFd,
    bound_sec_dis_digest,
    probe_word,
    rst_pulse,
    sec_dis_go,
    sig_bits,
    wait_bit,
)
from env.sep_fabric_common import RESP_SLVERR, resp_name
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_lcc_golden import LC_PROD
from env.sep_seeded_rng import SepSeededRng
from env.sep_test_en_walk import PIN_BOUND
from sep_base_test import sep_base_test
from sep_reg_meta import SEP_LIFECYCLE_CTRL
from seq_lib.sep_sw_reset_seq import SepSwReset

TEST = "sep_scan_mode_state_hold_test"

# 14 of the 17 replaced nets of sep_scan_reset_override_test (all but refcnt_settle_rst,
# sep_wdt_reset_n and efuse_rst_sync) and their tb_top taps (bit 0 of km_cond_rst_probe_o is
# rst_warm_sync_n, bit 1 rst_cold_aasd_n; bit 0 of refcnt_rst_n_probe_o is the
# clk_i side of the reference counter, bit 1 the clk_ref_i side).
NETS: tuple[tuple[str, str, int], ...] = (
    ("sep_reset_n", "dbg_sep_reset_n_o", 0),
    ("sep_cpu_reset_n", "sep_cpu_reset_n_o", 0),
    ("ip_rst_n[0]", "km_gated_rst_n_probe_o", 0),
    ("ip_rst_n[1]", "otbn_gated_rst_n_probe_o", 0),
    ("ip_rst_n[2]", "aes_gated_rst_n_probe_o", 0),
    ("ip_rst_n[3]", "hmac_gated_rst_n_probe_o", 0),
    ("ip_rst_n[4]", "kmac_gated_rst_n_probe_o", 0),
    ("ip_rst_n[5]", "trng_gated_rst_n_probe_o", 0),
    ("ip_rst_n[6]", "abr_gated_rst_n_probe_o", 0),
    ("aon_rst_n", "aon_rst_n_probe_o", 0),
    ("km_cond_rst[0]", "km_cond_rst_probe_o", 0),
    ("km_cond_rst[1]", "km_cond_rst_probe_o", 1),
    ("refcnt_rst[0]", "refcnt_rst_n_probe_o", 0),
    ("refcnt_rst[1]", "refcnt_rst_n_probe_o", 1),
)
N_NETS = len(NETS)

_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF
M32 = 0xFFFF_FFFF
_SIP_DIS_W0 = _SIP_DIS & M32
_SIP_DIS_ADDR = shadow_addr("SIP_DIS")
# The shadows that SECURE_TM = 1 blocks from every update: LOCKS, LOCKS_SPARE,
# LC_STATE, SIP_DIS and SYS_DIS. The leaf writes SIP_DIS word 0 only.
_SHADOW_WR_CONTRACT = (
    "set=otp_fuse_controller.adoc:222-224(Shadow_Register_Updates_and_Test-Mode_Protection),"
    "test_mode.adoc:55-56(Protection_While_Active) graded_member=SIP_DIS.word0 "
    "resp=architecture.adoc:462-463(Write_Lock_Contribution),otp_fuse_controller.adoc:117-120"
)

H = 32  # hold of each session step, clk_i cycles (test parameter)
PRE = 8  # samples before the test_en_i rise
P_W = 8  # clk_wdt_i period in clk_i periods
WDT_PHASE_PCT = 5  # clk_wdt_i rising edge, percent of a clk_i period after clk_i
SENSE_BOUND = 40_000
TAP_BOUND = 2_000
STM_BOUND = 16
SDIS_BOUND = 200
MATCH_READS = 400

DEMOTE_ADDR = {1: SEP_LIFECYCLE_CTRL.addr("DEMOTE_1"), 2: SEP_LIFECYCLE_CTRL.addr("DEMOTE_2")}
DEMOTE_BIT = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "demote")
LOCK_BIT = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "lock")

SECRET_WORDS: tuple[tuple[str, int], ...] = tuple(
    (f, field_word(f) + k) for f in SECRET_FIELDS for k in range(field_n_words(f))
)
SECRETS = {f: words_token(FIELD_VECTORS[DEFAULT_VECTOR[f]]) for f in SECRET_FIELDS}
LC_WORD = field_word("LC_STATE")
_CLASS1_NAME = re.compile(r"_n0_scan|demote|sense_done", re.I)

# Class-1 shadow fields: rows 1a and 1b of the scan-class table in
# hw/sys/sep/doc/lifecycle_controller.adoc. Each word index comes from the
# generated hw/sys/sep/regs/blocks/sep_efuse_map/sep_efuse_map.rdl geometry.
# The other 1a/1b items (the *_TOKEN_I registers, raw fuse read-back, the
# token-hash digest and valid bit, the RMA match state) are not shadow words.
CLASS1_FIELDS: tuple[str, ...] = (
    "LOCKS",
    "LOCKS_SPARE",
    "LC_STATE",
    "SIP_DIS",
    "SYS_DIS",
    "RMA_SIP_TOKEN_DIGEST",
    "RMA_CHIPLET_TOKEN_DIGEST",
    "CLASS_KEY",
    "CHIPLET_UID",
    "SIP_UID",
    "SYS_UID",
)
CLASS1_WORDS: tuple[tuple[str, int], ...] = tuple(
    (f, field_word(f) + k) for f in CLASS1_FIELDS for k in range(field_n_words(f))
)
CLASS1_IDX = frozenset(i for _f, i in CLASS1_WORDS)
SHADOW_REGS = "u_dut.u_sep.u_sep_crypto.u_sep_efuse_wrapper.u_efuse_interface_controller"
SHADOW_REGS += ".u_efuse_shadow_regs"


def _n0_distinct_fixed(base: Any) -> tuple[dict[str, int], int]:
    """Pins for every non-Class-1 field: non-zero and disjoint from every Class-1 value.

    A word keeps its value in ``base`` unless that value is 0, a Class-1 value or
    the value of an earlier non-Class-1 word; then it steps by 1 until it is none
    of these. The result is a pure function of ``base``. Returns the pins and
    the number of words that stepped.
    """
    used = {base.shadow_word(i) for i in CLASS1_IDX} | {0}
    out: dict[str, int] = {}
    stepped = 0
    for name in FIELD_NAMES:
        w0, n = field_word(name), field_n_words(name)
        idxs = set(range(w0, w0 + n))
        if idxs <= CLASS1_IDX:
            continue
        assert not idxs & CLASS1_IDX, f"test bug: {name} is partly Class 1"
        value = 0
        for k in range(n):
            v = base.words[w0 + k] & M32
            for _ in range(2 * NUM_FUSE_WORDS + 1):
                if v not in used:
                    break
                v = (v + 1) & M32
            else:
                raise AssertionError(f"test bug: no free value for {name} word {k}")
            stepped += int(v != base.words[w0 + k] & M32)
            used.add(v)
            value |= v << (32 * k)
        out[name] = value
    return out, stepped


class _Cfg:
    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.w = rng.randrange(4, 65)
        self.phase = rng.randrange(10, 91)
        order = [0, 1]
        rng.shuffle(order)
        self.straps = tuple(order)
        # Strap flips with test_en_i = 1, in clk_i cycles: f1 into the hold before
        # the scan_rst_ni pulse, f2 < f3 into the hold after it.
        self.f1 = rng.randrange(1, H)
        self.f2 = rng.randrange(1, H - 1)
        self.f3 = rng.randrange(self.f2 + 1, H)


def _bit(bits: str, idx: int = 0) -> int | None:
    """Bit ``idx`` of an MSB-first bit string; None for X or Z."""
    if idx >= len(bits):
        return None
    c = bits[len(bits) - 1 - idx]
    return int(c) if c in "01" else None


def _int(bits: str) -> int | None:
    return int(bits, 2) if bits and set(bits) <= {"0", "1"} else None


def _hex(v: int | None, width: int = 8) -> str:
    return "X" if v is None else f"0x{v:0{width}x}"


@pyuvm.test()
class sep_scan_mode_state_hold_test(sep_base_test):
    """secure_tm_o, the secret mask and the SEC_DIS state hold through a scan session."""

    required_evidence = (
        "CHK-SCAN-TM-HOLD",
        "CHK-SCAN-SECRET-ZERO",
        "CHK-SCAN-SECDIS-HOLD",
        "CHK-SCAN-SECDIS-FREEZE",
        "CHK-SCAN-SECDIS-GO",
        "CHK-SCAN-N0-CLASS1",
        "CHK-SCAN-N0-COMPLETE",
        "CHK-SCAN-SHADOW-WR",
        "CHK-SCAN-SHADOW-WR-OPEN",
    )

    # -- sampler ---------------------------------------------------------------

    def _sample(self) -> dict:
        dut: Any = cocotb.top
        nets = []
        for _n, port, b in NETS:
            nets.append(_bit(sig_bits(getattr(dut, port)), b))
        shadow = sig_bits(dut.efuse_shadow_probe_o)
        return {
            "t": int(get_sim_time("ps")),
            "te": _bit(sig_bits(dut.u_dut.test_en_i)),
            "scan": _bit(sig_bits(dut.scan_rst_ni_i)),
            "strap": _bit(sig_bits(dut.test_en_strap_i)),
            "stm": _bit(sig_bits(dut.secure_tm_o)),
            "nets": nets,
            "secret": [probe_word(shadow, idx) for _f, idx in SECRET_WORDS],
            "lcw": probe_word(shadow, LC_WORD),
            "done": _bit(sig_bits(dut.sep_fuse_sense_done_o)),
            "feat": _int(sig_bits(dut.lcc_feat_ctrl_probe_o)),
            "d1": _int(sig_bits(dut.lcc_demote_state_1_probe_o)),
            "d2": _int(sig_bits(dut.lcc_demote_state_2_probe_o)),
            "l1": _bit(sig_bits(dut.lcc_demote_lock_1_probe_o)),
            "l2": _bit(sig_bits(dut.lcc_demote_lock_2_probe_o)),
            "secdis": _bit(sig_bits(dut.lcc_security_disable_probe_o)),
            "dvalid": _bit(sig_bits(dut.token_digest_sdis_valid_o)),
            "digest": _int(sig_bits(dut.token_digest_sdis_sticky_o)),
            "km_rlock": _int(sig_bits(dut.km_csr_otp_read_lock_o)),
            "km_rlock_cold": _int(sig_bits(dut.km_csr_otp_read_lock_cold_o)),
            "km_chg": _int(sig_bits(dut.km_csr_otp_change_status_o)),
        }

    async def _sampler(self, rec: list, stop: dict) -> None:
        top: Any = cocotb.top
        while not stop["v"]:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            rec.append(self._sample())

    # -- stimulus --------------------------------------------------------------

    async def _boot(self, strap: int, first: bool) -> None:
        """Cold boot with real fuse sense and the strap stable from before the release."""
        dut: Any = cocotb.top
        close_graded_window(self.logger)
        if first:
            self.drive_idle_defaults(dut, cpu_run=False)
            dut.test_en_i.value = 0
            dut.scan_rst_ni_i.value = 1
            dut.test_en_strap_i.value = strap
            await self.assert_cold_reset(dut)
            self.start_clocks(dut)
            await ClockCycles(dut.clk_i, 20)
            dut.rst_ni.value = 1
            await ClockCycles(dut.clk_i, 2)
            self.cfg.reset_done.set()
        else:
            await rst_pulse(self, strap=strap)
        await self.wait_fuse_sense(max_cycles=SENSE_BOUND)
        self.cfg.reset_done.set()
        for port in ("dbg_sep_reset_n_o", "sep_cpu_reset_n_o", "aon_rst_n_probe_o"):
            n = await wait_bit(self, port, 1, TAP_BOUND)
            await RisingEdge(dut.clk_i)
            assert n is not None, f"{port} did not read 1 within {TAP_BOUND} clk_i cycles"
        n = await wait_bit(self, "secure_tm_o", strap, STM_BOUND)
        await RisingEdge(dut.clk_i)
        assert n is not None, (
            f"CHK-SCAN-TM-HOLD FAIL: control: secure_tm_o did not read {strap} within "
            f"{STM_BOUND} cycles after sensing with the strap at {strap}"
        )
        self.logger.info("INFO-BOOT strap=%d secure_tm_o=%d after sensing", strap, strap)

    async def _demote_and_lock(self) -> None:
        for reg in (1, 2):
            for op, val in (("demote", DEMOTE_BIT), ("lock", LOCK_BIT)):
                resp = await self.fd.wr_graded_by_readback(DEMOTE_ADDR[reg], val, length=8)
                self.logger.info("INFO-DEMOTE LOG: reg=DEMOTE_%d op=%s resp=%d", reg, op, resp)

    async def _release_km(self) -> None:
        dut: Any = cocotb.top
        swrst = SepSwReset(self)
        swrst.value = await swrst.read_back()
        await swrst.release("km")
        for _ in range(TAP_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.km_cond_rst_probe_o, allow_unknown=True) == 0x3:
                break
        # The clk_ref_i side of the reference counter releases 16 clk_ref_i
        # cycles after sep_reset_n.
        for _ in range(TAP_BOUND):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.refcnt_rst_n_probe_o, allow_unknown=True) == 0x3:
                break
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        base = [n for n, v in zip([x[0] for x in NETS], self._sample()["nets"]) if v != 1]
        await RisingEdge(dut.clk_i)
        line = f"nets_high={N_NETS - len(base)}/{N_NETS} not_high={base}"
        # Same text as SepChkLog.ctrl(): CTRL-SCAN-REACH grades a fall of these
        # nets, so each must be released high before the session.
        if base:
            self.logger.error("CTRL-MISSING SCAN-PRE: %s", line)
            raise AssertionError(f"CTRL-MISSING SCAN-PRE: {line}")
        self.logger.info("CTRL-SCAN-PRE seen: %s", line)

    async def _shadow_write(self, test_en: int) -> dict[str, int]:
        """Read, set the lowest 0 bit of, and read back SIP_DIS word 0 with ``test_en_i``.

        CTRL-SCAN-SHADOW-WR-TE samples the DUT input ``test_en_i`` before the
        first read and after the last one.
        """
        dut: Any = cocotb.top
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = test_en
        await ClockCycles(dut.clk_i, PIN_BOUND)
        await ReadOnly()
        stm = _bit(sig_bits(dut.secure_tm_o))
        te_before = _bit(sig_bits(dut.u_dut.test_en_i))
        await RisingEdge(dut.clk_i)
        r0, before = await self.fd.rd_graded_by_data(_SIP_DIS_ADDR)
        bit = next(i for i in range(32) if not (before >> i) & 1) if before != M32 else 0
        new = before | (1 << bit)
        wresp = await self.fd.wr_graded_by_readback(_SIP_DIS_ADDR, new)
        r1, after = await self.fd.rd_graded_by_data(_SIP_DIS_ADDR)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        te_after = _bit(sig_bits(dut.u_dut.test_en_i))
        await RisingEdge(dut.clk_i)
        line = f"u_dut.test_en_i want={test_en} before={te_before} after={te_after}"
        if not te_before == te_after == test_en:
            self.logger.error("CTRL-MISSING SCAN-SHADOW-WR-TE: %s", line)
            raise AssertionError(f"CTRL-MISSING SCAN-SHADOW-WR-TE: {line}")
        self.logger.info("CTRL-SCAN-SHADOW-WR-TE seen: %s", line)
        dut.test_en_i.value = 0
        await ClockCycles(dut.clk_i, H)
        return {
            "before": before,
            "new": new,
            "after": after,
            "r0": r0,
            "r1": r1,
            "wresp": wresp,
            "stm": stm,
            "te": te_after,
        }

    @staticmethod
    def _wr_line(strap: int, r: dict[str, int]) -> str:
        return (
            f"strap={strap} test_en_i={r['te']} secure_tm_o={r['stm']} field=SIP_DIS word=0 "
            f"staged=0x{_SIP_DIS_W0:08x} "
            f"before=0x{r['before']:08x} wrote=0x{r['new']:08x} after=0x{r['after']:08x} "
            f"rresp={r['r0']},{r['r1']} wresp={r['wresp']}"
        )

    async def _shadow_write_strap0(self) -> None:
        """CTRL-SCAN-SHADOW-WR-LIVE (test_en_i = 0), then CHK-SCAN-SHADOW-WR-OPEN (1)."""
        ctl = await self._shadow_write(0)
        line = self._wr_line(0, ctl)
        # Same text as SepChkLog.ctrl(): CHK-SCAN-SHADOW-WR at strap 1 needs a write
        # that lands on the same word at SECURE_TM = 0 with no write-lock.
        if not (
            ctl["before"] == _SIP_DIS_W0
            and ctl["after"] == ctl["new"]
            and ctl["r0"] == ctl["r1"] == 0
        ):
            self.logger.error("CTRL-MISSING SCAN-SHADOW-WR-LIVE: %s", line)
            raise AssertionError(f"CTRL-MISSING SCAN-SHADOW-WR-LIVE: {line}")
        self.shadow_wr_ctl = line
        self.logger.info("CTRL-SCAN-SHADOW-WR-LIVE seen: %s", line)
        r = await self._shadow_write(1)
        line = f"{self._wr_line(0, r)} exp_after=wrote exp_wresp=0"
        assert (
            r["stm"] == 0
            and r["r0"] == r["r1"] == r["wresp"] == 0
            and r["before"] == ctl["new"]
            and r["after"] == r["new"]
        ), (
            "CHK-SCAN-SHADOW-WR-OPEN FAIL: a SIP_DIS shadow write at secure_tm_o=0 with "
            f"test_en_i=1 did not answer OKAY and set its bit: {line}"
        )
        self.logger.info("CHK-SCAN-SHADOW-WR-OPEN PASS: %s", line)

    async def _shadow_write_strap1(self) -> None:
        """CHK-SCAN-SHADOW-WR: at SECURE_TM = 1 a SIP_DIS shadow write leaves the word.

        The write runs with test_en_i = 0 and then with test_en_i = 1. The
        test_en_i = 0 write differs from CTRL-SCAN-SHADOW-WR-LIVE only in SECURE_TM.
        """
        lines = []
        for test_en in (0, 1):
            r = await self._shadow_write(test_en)
            line = self._wr_line(1, r)
            assert (
                r["stm"] == 1
                and r["r0"] == r["r1"] == 0
                and r["wresp"] == RESP_SLVERR
                and r["before"] == _SIP_DIS_W0
                and r["after"] == r["before"]
            ), (
                f"CHK-SCAN-SHADOW-WR FAIL: secure_tm_o=1 SIP_DIS shadow word changed, did not "
                f"read its staged value, a read was not OKAY or the write was not SLVERR "
                f"(exp rresp=0,0 wresp={RESP_SLVERR} after=before=0x{_SIP_DIS_W0:08x}; "
                f"{_SHADOW_WR_CONTRACT}): {line}"
            )
            lines.append(line)
        self.shadow_wr_chk = "; ".join(lines)

    async def _hold_flip(self, leg: str, at: dict[int, int], where: str) -> None:
        """Hold H clk_i cycles and drive the strap to ``at[n]`` after cycle ``n``."""
        dut: Any = cocotb.top
        for n in range(1, H + 1):
            await RisingEdge(dut.clk_i)
            if n in at:
                dut.test_en_strap_i.value = at[n]
                self.strap_flips.append(
                    f"leg={leg} strap->{at[n]} t={int(get_sim_time('ps'))} test_en_i=1 {where}"
                )

    async def _session(self, leg: str, strap: int) -> dict:
        """test_en_i 0 to 1, scan_rst_ni pulse, test_en_i 1 to 0, every edge sampled.

        With test_en_i = 1 the strap moves to the opposite value before the pulse
        (it stays there through the pulse), back to ``strap`` after the pulse and
        to the opposite value again before the test_en_i fall. It is set back to
        ``strap`` after the session. No cold reset and no fuse sense occur in the
        session, so none of these moves is a sampling event.
        """
        dut: Any = cocotb.top
        cfg = self.tcfg
        period_ps = self.sys_ps
        rec: list[dict] = []
        stop = {"v": False}
        task = cocotb.start_soon(self._sampler(rec, stop))
        await ClockCycles(dut.clk_i, PRE)
        open_graded_window(TEST, self.logger)
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = 1
        t_te_rise = int(get_sim_time("ps"))
        await self._hold_flip(leg, {cfg.f1: 1 - strap}, "before_pulse")
        await RisingEdge(dut.clk_i)
        await Timer(cfg.phase * period_ps // 100, unit="ps")
        dut.scan_rst_ni_i.value = 0
        t_fall = int(get_sim_time("ps"))
        for _ in range(cfg.w):
            await RisingEdge(dut.clk_i)
        await ReadOnly()
        last_edge = int(get_sim_time("ps"))
        await Timer(cfg.phase * period_ps // 100, unit="ps")
        dut.scan_rst_ni_i.value = 1
        t_rise = int(get_sim_time("ps"))
        await self._hold_flip(leg, {cfg.f2: strap, cfg.f3: 1 - strap}, "after_pulse")
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = 0
        await ClockCycles(dut.clk_i, H)
        await ReadOnly()
        t_end = int(get_sim_time("ps"))
        stop["v"] = True
        await task
        await RisingEdge(dut.clk_i)
        dut.test_en_strap_i.value = strap
        close_graded_window(self.logger)
        assert rec and rec[-1]["t"] >= t_end, f"{leg}: sampler did not sample to the session end"
        pre = [s for s in rec if s["t"] < t_te_rise]
        win = [s for s in rec if s["t"] >= t_te_rise]
        during = [s for s in rec if t_fall < s["t"] <= last_edge]
        names = [n[0] for n in NETS]
        not_low = [(s["t"], [names[i] for i, v in enumerate(s["nets"]) if v != 0]) for s in during]
        not_low = [x for x in not_low if x[1]]
        assert len(during) == cfg.w and not not_low, (
            f"CTRL-MISSING SCAN-REACH: leg={leg} edges_low={len(during)} expected={cfg.w}: "
            f"nets not low with scan_rst_ni=0 test_en_i=1: {not_low[:4]}"
        )
        self.logger.info(
            "CTRL-SCAN-REACH seen: leg=%s nets_low=%d/%d on %d edges w=%d phase=%d scan_rst_ni "
            "fell t=%d rose t=%d",
            leg,
            N_NETS,
            N_NETS,
            len(during),
            cfg.w,
            cfg.phase,
            t_fall,
            t_rise,
        )
        assert len(pre) >= PRE - 1 and win, f"{leg}: too few samples (pre={len(pre)})"
        # One count per strap move, each from the sampled strap with test_en_i = 1:
        # f1 opposite on every scan_rst_ni-low edge and on the last edge before the
        # release, f2 back at the leg value after the release, f3 opposite again on
        # every edge from its move to the test_en_i fall.
        opp = 1 - strap
        held = [x for x in win if x["t"] < t_rise and x["te"] == 1]
        after = [x for x in win if x["t"] > t_rise and x["te"] == 1]
        back = [i for i, x in enumerate(after) if x["strap"] == strap]
        tail = after[back[-1] + 1 :] if back else []
        moves = {
            "f1": sum(1 for x in during if x["strap"] == opp and x["te"] == 1),
            "f2": len(back),
            "f3": sum(1 for x in tail if x["strap"] == opp),
        }
        flips = ",".join(f"{k}:{v}" for k, v in moves.items())
        assert (
            moves["f1"] == cfg.w
            and held
            and held[-1]["strap"] == opp
            and moves["f2"] >= 1
            and moves["f3"] >= 1
            and moves["f3"] == len(tail)
        ), (
            f"CHK-SCAN-TM-HOLD FAIL: control: leg={leg} strap moves not seen with "
            f"test_en_i=1: samples {flips} (f1 needs {cfg.w} opposite on the scan_rst_ni-low "
            f"edges and opposite at the release, f2 >= 1 back at {strap}, f3 >= 1 opposite "
            f"up to the test_en_i fall)"
        )
        last_te1 = max((i for i, x in enumerate(win) if x["te"] == 1), default=-1)
        fell = win[last_te1 + 1 :]
        line = (
            f"leg={leg} te1_samples={sum(1 for x in win if x['te'] == 1)} "
            f"te0_samples_after={len(fell)} last_te1_t="
            f"{win[last_te1]['t'] if last_te1 >= 0 else '-'} t_end={t_end}"
        )
        # Same text as SepChkLog.ctrl(): f3 and the session checks grade the
        # strap at the test_en_i fall, so a session whose test_en_i never falls
        # fails the leaf.
        if last_te1 < 0 or not fell or any(x["te"] != 0 for x in fell):
            self.logger.error("CTRL-MISSING SCAN-TE-FALL: %s", line)
            raise AssertionError(f"CTRL-MISSING SCAN-TE-FALL: {line}")
        self.logger.info("CTRL-SCAN-TE-FALL seen: %s", line)
        for line in self.strap_flips[-3:]:
            self.logger.info("INFO-STRAP-FLIP LOG: %s", line)
        return {"pre": pre, "win": win, "t_rise": t_rise, "flips": flips}

    # -- logged items ----------------------------------------------------------

    def _obs_hold(self, leg: str, strap: int, s: dict) -> None:
        base = s["pre"][-1]
        win = s["win"]
        done = [x["done"] for x in win]
        self.logger.info(
            "INFO-SCAN-SENSE-HOLD: leg=%s strap=%d before=%s samples=%d ones=%d zeros=%d x=%d",
            leg,
            strap,
            base["done"],
            len(done),
            done.count(1),
            done.count(0),
            done.count(None),
        )
        keys = ("feat", "d1", "d2", "l1", "l2", "lcw")
        moved = {k: sum(1 for x in win if x[k] != base[k]) for k in keys}
        feats = sorted({_hex(x["feat"], 16) for x in win})
        self.logger.info(
            "INFO-SCAN-FEAT-HOLD: leg=%s strap=%d before feat=%s demote=%s/%s lock=%s/%s "
            "lc_state_word=%s; samples=%d moved %s; feat values %s",
            leg,
            strap,
            _hex(base["feat"], 16),
            base["d1"],
            base["d2"],
            base["l1"],
            base["l2"],
            _hex(base["lcw"]),
            len(win),
            " ".join(f"{k}={v}" for k, v in moved.items()),
            ",".join(feats[:4]),
        )
        km = ("km_rlock", "km_rlock_cold", "km_chg")
        self.logger.info(
            "INFO-SCAN-KM-COPY: leg=%s strap=%d before %s; samples=%d moved %s; during %s; last %s",
            leg,
            strap,
            " ".join(f"{k}={_hex(base[k], 3)}" for k in km),
            len(win),
            " ".join(f"{k}={sum(1 for x in win if x[k] != base[k])}" for k in km),
            " ".join(f"{k}={','.join(sorted({_hex(x[k], 3) for x in win}))}" for k in km),
            " ".join(f"{k}={_hex(win[-1][k], 3)}" for k in km),
        )

    def _obs_class1_names(self) -> None:
        from cocotb.handle import HierarchyArrayObject, HierarchyObject

        top: Any = cocotb.top
        crypto = top.u_dut.u_sep.u_sep_crypto
        found: list[str] = []

        def visit(h, path: str, depth: int) -> None:
            try:
                children = list(h)
            except Exception:  # noqa: BLE001 - a scope the simulator cannot iterate
                return
            for c in children:
                name = getattr(c, "_name", "")
                p = f"{path}.{name}"
                scope = isinstance(c, (HierarchyObject, HierarchyArrayObject))
                # Storage and signal handles only: an instance or struct scope is not
                # storage, and a parameter is a constant.
                const = bool(getattr(c, "is_const", False)) or type(c).__name__ == "ConstantObject"
                if not scope and not const and _CLASS1_NAME.search(name):
                    found.append(p)
                if depth < 12 and scope:
                    visit(c, p, depth + 1)

        for inst in ("u_sep_efuse_wrapper", "u_sep_lifecycle_ctrl"):
            h = getattr(crypto, inst, None)
            if h is not None:
                visit(h, f"u_dut.u_sep.u_sep_crypto.{inst}", 0)
        for p in sorted(set(found)):
            self.logger.info("INFO-SCAN-CLASS1-NAME: %s", p)
        self.logger.info(
            "INFO-SCAN-CLASS1-NAME: names=%d n0_scan=%d demote=%d sense_done=%d",
            len(set(found)),
            sum(1 for p in set(found) if "_n0_scan" in p.lower()),
            sum(1 for p in set(found) if "demote" in p.lower()),
            sum(1 for p in set(found) if "sense_done" in p.lower()),
        )

    async def _storage(self, tag: str) -> tuple[list, list]:
        """The words of shadow_efuse_values_n0_scan and shadow_efuse_values."""
        dut: Any = cocotb.top
        h: Any = dut
        for part in SHADOW_REGS.split("."):
            h = getattr(h, part, None)
            assert h is not None, f"{tag} FAIL: no handle {SHADOW_REGS} ({part})"
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        n0_bits = sig_bits(h.shadow_efuse_values_n0_scan)
        nm_bits = sig_bits(h.shadow_efuse_values)
        await RisingEdge(dut.clk_i)
        assert n0_bits and len(n0_bits) % 32 == 0 and nm_bits and len(nm_bits) % 32 == 0, (
            f"{tag} FAIL: storage widths n0_scan={len(n0_bits)} normal={len(nm_bits)} bits"
        )
        n0 = [probe_word(n0_bits, k) for k in range(len(n0_bits) // 32)]
        nm = [probe_word(nm_bits, k) for k in range(len(nm_bits) // 32)]
        return n0, nm

    async def _n0_scan_check(self) -> None:
        """CTRL-SCAN-N0-STAGED, CHK-SCAN-N0-CLASS1 and CHK-SCAN-N0-COMPLETE after a sense."""
        img = self.n0_img
        n0, nm = await self._storage("CHK-SCAN-N0-CLASS1")
        staged = [img.shadow_word(i) for i in range(NUM_FUSE_WORDS)]
        owner: dict[int, list[str]] = {}
        for i, v in enumerate(staged):
            owner.setdefault(v, []).append(f"w{i}")
        c1_vals = {staged[i] for i in CLASS1_IDX}
        nc_vals = {v for i, v in enumerate(staged) if i not in CLASS1_IDX}

        got = sorted(v if v is not None else -1 for v in n0 + nm)
        assert got == sorted(staged), (
            f"CTRL-MISSING SCAN-N0-STAGED: the two storage arrays (n0_scan={len(n0)} "
            f"normal={len(nm)} entries) do not hold the {NUM_FUSE_WORDS} staged words: "
            f"extra={sorted(set(got) - set(staged))[:4]} "
            f"missing={sorted(set(staged) - set(got))[:4]}"
        )
        self.logger.info(
            "CTRL-SCAN-N0-STAGED seen: n0_scan=%d normal=%d entries hold the %d staged words",
            len(n0),
            len(nm),
            NUM_FUSE_WORDS,
        )

        bad = [
            (k, _hex(v), owner.get(v, ["none"])[:3])
            for k, v in enumerate(n0)
            if v is None or v not in c1_vals or v in nc_vals
        ]
        anchor = [k for k, v in enumerate(n0) if v and v in c1_vals]
        assert not bad and anchor, (
            f"CHK-SCAN-N0-CLASS1 FAIL: shadow_efuse_values_n0_scan entries={len(n0)}: "
            f"entries not a Class-1 value (entry, value, staged word): {bad[:6]}; "
            f"non-zero Class-1 entries={len(anchor)}"
        )
        self.logger.info(
            "CHK-SCAN-N0-CLASS1 PASS: shadow_efuse_values_n0_scan entries=%d all hold a "
            "Class-1 value (golden words=%d values=%d, non-Class-1 values=%d disjoint); "
            "non-zero Class-1 entries=%d",
            len(n0),
            len(CLASS1_WORDS),
            len(c1_vals),
            len(nc_vals),
            len(anchor),
        )

        left = [v for v in n0 if v is not None]
        missing: list[str] = []
        for f, i in CLASS1_WORDS:
            v = staged[i]
            if v in left:
                left.remove(v)
                continue
            text = f"sha:{word_digest(v)}" if f in SECRET_FIELDS or f in DIGEST_FIELDS else _hex(v)
            missing.append(f"{f}[{i - field_word(f)}]={text}")
        line = f"class1_words={len(CLASS1_WORDS)} n0_scan_entries={len(n0)} missing={len(missing)}"
        assert not missing, (
            "CHK-SCAN-N0-COMPLETE FAIL: Class-1 shadow words are not in "
            f"shadow_efuse_values_n0_scan: {line} {missing}"
        )
        self.logger.info("CHK-SCAN-N0-COMPLETE PASS: %s", line)

    # -- legs ------------------------------------------------------------------

    async def _strap_leg(self, strap: int, first: bool) -> None:
        leg = f"strap{strap}"
        await self._boot(strap, first)
        if first:
            await self._n0_scan_check()
        if strap == 0:
            await self._shadow_write_strap0()
        else:
            await self._shadow_write_strap1()
        await self._demote_and_lock()
        await self._release_km()
        s = await self._session(leg, strap)
        self._obs_hold(leg, strap, s)
        staged = [(SECRETS[f] >> (32 * (idx - field_word(f)))) & M32 for f, idx in SECRET_WORDS]
        win = s["win"]
        bad = [(x["t"], x["stm"]) for x in win if x["stm"] != strap]
        assert not bad, (
            f"CHK-SCAN-TM-HOLD FAIL: leg={leg} secure_tm_o left {strap} during the scan "
            f"session (w={self.tcfg.w}): {bad[:4]}"
        )
        self.tm_pass.append(
            f"strap={strap} secure_tm_o={strap} samples={len(win)} w={self.tcfg.w} "
            f"strap_move_samples={s['flips']}"
        )
        if strap == 1:
            nz = [
                (x["t"], SECRET_WORDS[i][0], _hex(v) if v is None else f"sha:{word_digest(v)}")
                for x in win
                for i, v in enumerate(x["secret"])
                if v != 0
            ]
            assert not nz, (
                f"CHK-SCAN-SECRET-ZERO FAIL: leg={leg} secure_tm_o=1: secret shadow word not 0 "
                f"during the scan session: {nz[:4]}"
            )
            self.secret1 = len(win)
            n0, nm = await self._storage("CTRL-MISSING SCAN-SECRET-STORED")
            left = [v for v in n0 + nm if v is not None]
            absent = []
            for (f, idx), v in zip(SECRET_WORDS, staged):
                if v in left:
                    left.remove(v)
                else:
                    absent.append((f, idx - field_word(f), f"sha:{word_digest(v)}"))
            line = (
                f"leg={leg} after the session: secret words={len(SECRET_WORDS)} "
                f"non-zero staged={sum(1 for v in staged if v)} in storage="
                f"{len(SECRET_WORDS) - len(absent)} absent={absent[:4]}"
            )
            # Same text as SepChkLog.ctrl(): CHK-SCAN-SECRET-ZERO at strap 1 needs
            # the secret words held in the shadow storage through the session, so
            # a zero output is the mask and not an empty store.
            if absent or not any(staged):
                self.logger.error("CTRL-MISSING SCAN-SECRET-STORED: %s", line)
                raise AssertionError(f"CTRL-MISSING SCAN-SECRET-STORED: {line}")
            self.logger.info("CTRL-SCAN-SECRET-STORED seen: %s", line)
        else:
            ctl = [x["secret"] == staged for x in s["pre"]]
            self.secret0 = (sum(ctl), len(ctl), staged[0])
            same = sum(1 for x in win if x["secret"] == staged)
            self.logger.info(
                "OBS-SCAN-SECRET0: leg=%s secure_tm_o=0 samples=%d equal_staged=%d",
                leg,
                len(win),
                same,
            )

    async def _secdis_leg(self) -> None:
        dut: Any = cocotb.top
        leg = "secdis"
        await self._boot(0, False)
        await self._demote_and_lock()
        await self._release_km()
        bound = bound_sec_dis_digest()
        await ReadOnly()
        before = self._sample()
        await RisingEdge(dut.clk_i)
        code, reads = await sec_dis_go(self.fd, TOKEN_ZERO, CODE_MATCH, max_reads=MATCH_READS)
        rose = await wait_bit(self, "lcc_security_disable_probe_o", 1, SDIS_BOUND)
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        after = self._sample()
        await RisingEdge(dut.clk_i)
        line = (
            f"strap=0 security_disable_o {before['secdis']}->{after['secdis']} code="
            f"{_hex(code, 2)} reads={reads} valid={after['dvalid']} digest="
            f"{_hex(after['digest'], 64)} bound={_hex(bound, 64)}"
        )
        assert (
            before["secdis"] == 0
            and code == CODE_MATCH
            and rose is not None
            and after["secdis"] == 1
            and after["dvalid"] == 1
            and bound is not None
            and after["digest"] == bound
        ), f"CTRL-MISSING SECDIS-SET: {line}"
        self.logger.info("CTRL-SECDIS-SET seen: %s", line)
        s = await self._session(leg, 0)
        self._obs_hold(leg, 0, s)
        win = s["win"]
        bad = [
            (x["t"], x["secdis"], x["dvalid"], _hex(x["digest"], 64))
            for x in win
            if x["secdis"] != 1 or x["dvalid"] != 1 or x["digest"] != after["digest"]
        ]
        assert not bad, (
            f"CHK-SCAN-SECDIS-HOLD FAIL: security_disable_o, digest valid or digest moved "
            f"during the scan session (w={self.tcfg.w}): {bad[:4]}"
        )
        self.logger.info(
            "CHK-SCAN-SECDIS-HOLD PASS: samples=%d security_disable_o=1 valid=1 digest=%s "
            "unchanged w=%d control_set=%s->%s",
            len(win),
            _hex(after["digest"], 64),
            self.tcfg.w,
            before["secdis"],
            after["secdis"],
        )
        tm_bad = [(x["t"], x["stm"]) for x in win if x["stm"] != 0]
        assert not tm_bad, f"CHK-SCAN-TM-HOLD FAIL: leg={leg} secure_tm_o left 0: {tm_bad[:4]}"
        self.tm_pass.append(
            f"strap=0 sec_dis=1 secure_tm_o=0 samples={len(win)} strap_move_samples={s['flips']}"
        )

        # CHK-SCAN-SECDIS-FREEZE and CHK-SCAN-SECDIS-GO: a go with test_en_i = 1.
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = 1
        await ClockCycles(dut.clk_i, PIN_BOUND)
        await ReadOnly()
        pre = self._sample()
        ctl = (
            f"test_en_i={pre['te']} security_disable_o={pre['secdis']} valid={pre['dvalid']} "
            f"digest={_hex(pre['digest'], 64)} bound={_hex(bound, 64)}"
        )
        assert (
            pre["te"] == 1 and pre["secdis"] == 1 and pre["dvalid"] == 1 and pre["digest"] == bound
        ), f"CTRL-MISSING SECDIS-FREEZE: {ctl}"
        self.logger.info("CTRL-SECDIS-FREEZE seen: %s", ctl)
        moved: list = []
        dropped: list = []
        te_low: list = []
        codes: list[int] = []
        n_frz = [0]

        async def _watch() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                x = self._sample()
                n_frz[0] += 1
                if x["dvalid"] != pre["dvalid"] or x["digest"] != pre["digest"]:
                    moved.append((x["t"], x["dvalid"], _hex(x["digest"], 64)))
                if x["secdis"] != pre["secdis"]:
                    dropped.append((x["t"], x["secdis"]))
                if x["te"] != 1:
                    te_low.append((x["t"], x["te"]))

        async def _rd_code(addr: int) -> int:
            word = await self.fd.rd(addr)
            codes.append(word & MATCH_STATUS_MASK)
            return word

        await RisingEdge(dut.clk_i)
        watch = cocotb.start_soon(_watch())
        go_ops = [*token_write_ops(CH_SEC_DIS, TOKEN_OTHER, range(8)), token_go_op(CH_SEC_DIS)]
        go_resp = []
        for addr, data in go_ops:
            wr = await self.fd.access(SepAxiOp.WRITE, addr, data, unverified_write=True)
            go_resp.append((addr, wr.resp_code))
        await poll_code(_rd_code, CH_SEC_DIS, max_reads=MATCH_READS, until=CODE_MISMATCH)
        go_line = f"test_en_i={pre['te']} token=TOKEN_OTHER writes=" + ",".join(
            f"0x{a:08x}:{resp_name(c)}" for a, c in go_resp
        )
        assert all(c == 0 for _, c in go_resp), f"CTRL-MISSING SECDIS-FREEZE-GO: {go_line}"
        self.logger.info("CTRL-SECDIS-FREEZE-GO seen: %s exp=OKAY", go_line)
        await _rd_code(MATCH_ADDR[CH_SEC_DIS])
        await ClockCycles(dut.clk_i, H)
        await ReadOnly()
        go = self._sample()
        watch.kill()
        assert not te_low, f"CTRL-MISSING SECDIS-FREEZE: test_en_i left 1: {te_low[:4]}"
        frz = (
            f"test_en_i={go['te']} token=TOKEN_OTHER samples={n_frz[0]} valid {pre['dvalid']}->"
            f"{go['dvalid']} digest {_hex(pre['digest'], 64)}->{_hex(go['digest'], 64)}"
        )
        assert not moved and go["dvalid"] == pre["dvalid"] and go["digest"] == pre["digest"], (
            f"CHK-SCAN-SECDIS-FREEZE FAIL: {frz} moved={moved[:4]}"
        )
        self.logger.info(
            "CHK-SCAN-SECDIS-FREEZE PASS: contract=hw/sys/sep/doc/port_table.adoc:44 %s", frz
        )
        wrong = [(i, _hex(c, 2)) for i, c in enumerate(codes) if c != CODE_MATCH]
        go_line = (
            f"contract=hw/sys/sep/doc/token_processing.adoc:51-53,57-60 test_en_i={go['te']} "
            f"token=TOKEN_OTHER reads={len(codes)} codes="
            f"{','.join(_hex(c, 2) for c in sorted(set(codes)))} exp={_hex(CODE_MATCH, 2)} "
            f"samples={n_frz[0]} security_disable_o {pre['secdis']}->{go['secdis']}"
        )
        assert not wrong and not dropped and go["secdis"] == pre["secdis"], (
            f"CHK-SCAN-SECDIS-GO FAIL: {go_line} wrong_codes={wrong[:4]} dropped={dropped[:4]}"
        )
        self.logger.info("CHK-SCAN-SECDIS-GO PASS: %s", go_line)
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = 0
        await ClockCycles(dut.clk_i, H)

        # CTRL-SECDIS-FREEZE-LIVE: the same go with test_en_i = 0 clears the valid bit,
        # which is 1 with the bound digest just before the go write, and gives the
        # mismatch code.
        cleared: list = []
        n_live = [0]

        async def _watch_clear() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                x = self._sample()
                n_live[0] += 1
                if x["dvalid"] == 0:
                    cleared.append(x["t"])

        await RisingEdge(dut.clk_i)
        await write_token(self.fd.wr, CH_SEC_DIS, TOKEN_OTHER, range(8))
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        pre_live = self._sample()
        ctl = (
            f"test_en_i={pre_live['te']} valid_before={pre_live['dvalid']} "
            f"digest_before={_hex(pre_live['digest'], 64)}"
        )
        assert pre_live["te"] == 0 and pre_live["dvalid"] == 1 and pre_live["digest"] == bound, (
            f"CTRL-MISSING SECDIS-FREEZE-LIVE: {ctl} bound={_hex(bound, 64)}, expected "
            "test_en_i=0, valid 1 and the bound digest just before the go"
        )
        await RisingEdge(dut.clk_i)
        watch = cocotb.start_soon(_watch_clear())
        await token_go(self.fd.wr, CH_SEC_DIS)
        code_live, reads_live = await poll_code(
            self.fd.rd, CH_SEC_DIS, max_reads=MATCH_READS, until=CODE_MISMATCH
        )
        await ClockCycles(dut.clk_i, H)
        await ReadOnly()
        end = self._sample()
        watch.kill()
        live = (
            f"{ctl} token=TOKEN_OTHER samples={n_live[0]} valid_low_samples={len(cleared)} "
            f"mismatch_code_seen={int(code_live is not None)} reads={reads_live} "
            f"valid_end={end['dvalid']} digest_end={_hex(end['digest'], 64)}"
        )
        assert cleared and code_live == CODE_MISMATCH, (
            f"CTRL-MISSING SECDIS-FREEZE-LIVE: {live}, expected the valid bit low on at least "
            "one clock and the mismatch code"
        )
        self.logger.info(
            "CTRL-SECDIS-FREEZE-LIVE seen: contract=hw/sys/sep/doc/token_processing.adoc:52 %s",
            live,
        )
        await RisingEdge(dut.clk_i)

    # -- leaf ------------------------------------------------------------------

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("INFO-SEED seed=%d", seed)
        self.tcfg = cfg = _Cfg(seed)
        self.logger.info(
            "INFO-DRAW w=%d phase=%d strap_order=%s strap_flip=%d,%d,%d",
            cfg.w,
            cfg.phase,
            ",".join(str(s) for s in cfg.straps),
            cfg.f1,
            cfg.f2,
            cfg.f3,
        )
        self.sys_ps = int(round(self.cfg.sys_clk_period_ns * 1000))
        self.cfg.wdt_clk_period_ns = P_W * self.cfg.sys_clk_period_ns
        self.clock_phases_ps = {"clk_wdt_i": WDT_PHASE_PCT * self.sys_ps // 100}
        self.logger.info(
            "INFO-CFG H=%d pre=%d p_w=%d wdt_phase_pct=%d sense_bound=%d tap_bound=%d stm_bound=%d",
            H,
            PRE,
            P_W,
            WDT_PHASE_PCT,
            SENSE_BOUND,
            TAP_BOUND,
            STM_BOUND,
        )
        close_graded_window(self.logger)
        fixed = {"SIP_DIS": _SIP_DIS, "SYS_DIS": _SYS_DIS, "LOCKS": 0, **SECRETS}
        base = self.select_efuse_image(lc_raw=LC_PROD, fixed=fixed)
        n0_fixed, stepped = _n0_distinct_fixed(base)
        img = self.select_efuse_image(lc_raw=LC_PROD, fixed={**fixed, **n0_fixed})
        for f in SECRET_FIELDS:
            assert img.field_int(f) == SECRETS[f], f"test bug: {f} not pinned"
        c1_vals = {img.shadow_word(i) for i in CLASS1_IDX}
        nc = [img.shadow_word(i) for i in range(NUM_FUSE_WORDS) if i not in CLASS1_IDX]
        assert 0 not in nc and not c1_vals & set(nc), (
            "test bug: a non-Class-1 word is 0 or holds a Class-1 value"
        )
        self.logger.info(
            "INFO-N0-STAGE LOG: class1_words=%d class1_values=%d non_class1_words=%d distinct=%d "
            "stepped=%d",
            len(CLASS1_IDX),
            len(c1_vals),
            len(nc),
            len(set(nc)),
            stepped,
        )
        self.n0_img = img
        self.write_efuse_image(img)
        self.fd = SepEfuseFd(self)
        self.tm_pass: list[str] = []
        self.strap_flips: list[str] = []
        self.secret1 = 0
        self.secret0 = (0, 0, 0)
        self.shadow_wr_chk = ""
        self.shadow_wr_ctl = ""
        orient = {
            d: feat_ctrl_profile(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=d, demote_2=d).value
            for d in (0, 1)
        }
        self.logger.info(
            "INFO-SCAN-FEAT-ORIENT: profile PROD demote 0/0=0x%016x 1/1=0x%016x "
            "(staged SIP_DIS=0x%016x SYS_DIS=0x%016x)",
            orient[0],
            orient[1],
            _SIP_DIS,
            _SYS_DIS,
        )

        for i, strap in enumerate(cfg.straps):
            await self._strap_leg(strap, first=(i == 0))
            if i == 0:
                self._obs_class1_names()
        await self._secdis_leg()

        straps_seen = sorted({int(x.split()[0].split("=")[1]) for x in self.tm_pass})
        assert straps_seen == [0, 1], f"CHK-SCAN-TM-HOLD FAIL: control: strap values {straps_seen}"
        for line in self.tm_pass:
            self.logger.info("CHK-SCAN-TM-HOLD PASS: %s control_values=0,1", line)
        ok0, n0, w0 = self.secret0
        assert n0 and ok0 == n0 and w0 != 0, (
            f"CHK-SCAN-SECRET-ZERO FAIL: control: strap-0 secret words equal the staged words "
            f"on {ok0}/{n0} samples before the session"
        )
        self.logger.info(
            "CHK-SCAN-SECRET-ZERO PASS: strap=1 words=%d zero on %d session samples; "
            "control strap=0 staged on %d/%d samples (CHIPLET_UID word0_sha=%s)",
            len(SECRET_WORDS),
            self.secret1,
            ok0,
            n0,
            word_digest(w0),
        )
        assert self.shadow_wr_chk and self.shadow_wr_ctl, (
            "CHK-SCAN-SHADOW-WR FAIL: control: the strap-1 write or the strap-0 control did not run"
        )
        self.logger.info(
            "CHK-SCAN-SHADOW-WR PASS: %s %s exp_after=before exp_wresp=%d; control %s",
            _SHADOW_WR_CONTRACT,
            self.shadow_wr_chk,
            RESP_SLVERR,
            self.shadow_wr_ctl,
        )
        self.result_pass(TEST, seed, len(self.required_evidence))
