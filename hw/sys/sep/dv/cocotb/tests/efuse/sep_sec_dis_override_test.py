# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEC_DIS token-match override of LCC ``FEAT_CTRL``, plus the sense-gated reset.

RAND-NONE for the graded stimulus: directed match, mismatch and restore. The
seed picks the eFuse image; the graded fields (``LC_STATE``, ``SIP_DIS``,
``SYS_DIS``, ``LOCKS``) are pinned and word 0 of ``SIP_UID`` is kept off the
deny marker, so no graded field depends on the draw. Real fuse sense (no
``+skip_fuse_sense``). The comparator hashes the written ``SEC_DISABLE_TOKEN_I``
and compares it to the metal expected digest ``SEP_SEC_DISABLE_TOKEN``.
``tb_top`` binds that parameter to SHA-256 of the all-zero 32-byte token so a
frontdoor write of zeros can match. A nonzero token still mismatches. On match,
``sec_dis`` asserts and ``FEAT_CTRL`` follows ``feat_ctrl_expected(...,
sec_dis=1)`` (all features on). A later mismatch drops ``sec_dis`` and restores
the fail-closed PROD golden. The test does not force ``sec_dis``.

hw/sys/sep/doc/security_disable.adoc: a match does not release the SEP
reset. At the SEP boundary the ``sep_reset_n`` override input selects the
JTAG value in place of the sense-gated reset
(hw/sys/sep/doc/reset_controller.adoc:45-46, :53), and the token-match gate of the
override is the ``stap_sep`` level in the SMU, outside SEP
(reset_controller.adoc:176-181; hw/sys/dtp/doc/clk_rst.adoc:114-120). So the
override input with no match releases both reset probes, and feature control
stays closed, because before sensing completes the lifecycle state is INVALID
(hw/sys/sep/doc/lifecycle_controller.adoc:147-148). The match
then opens feature control without waiting for sensing
(hw/sys/sep/doc/token_processing.adoc) and leaves the reset held. Clearing
the override returns both probes to 0.

The evidence is the two reset probes and ``FEAT_CTRL``. The test drives
``jtag_sep_reset_n_ovrd_i`` and ``jtag_sep_reset_n_val_i``. A read of a
block that reset holds, and a shift of the IC_RESET TDR, are
``sep_sec_dis_reset_reach_test``.

Until sensing completes the SEP core is held in reset
(hw/sys/sep/doc/reset_controller.adoc), so the core load path issues nothing
then. The test uses the masters that exist in that state: the OTP JTAG port
presents the stopped-sense tokens (a marker mismatch, the match and the
CHK-DROP mismatch) and makes the JTAG eFuse accesses of the retained window, and
each frontdoor access of ``FEAT_CTRL`` or the shadow map while sense stays stopped
runs inside a release by the IC_RESET override, which security_disable.adoc
names as the release of a part whose sense does not complete. Each such release ends with both probes
back at 0 before the next step.

While SEC_DIS is active and sensing is still open, a read of the
``LC_STATE`` shadow-map word must return AXI OKAY.

A match while sensing is still open stops the sense: the shim stream does
not reach the shadow registers, so ``sep_fuse_sense_done_o`` stays 0.
SEC_DIS is for a part whose sense is already broken, and the recovery
flow is a reset after the token. The token digest and its valid bit are
latches that ``rst_ni`` does not clear (hw/sys/sep/doc/security_disable.adoc:
the token state is retained across reset), so after that reset SEC_DIS is
still active, sense stays stopped, the map stays open, and the IC_RESET
override still releases the SEP reset. A mismatch token then drops SEC_DIS
and a second reset runs a full sense against the staged image. That sense
is the live control for both stuck windows: it must finish in fewer cycles
than each window waited.

In that retained window (SEC_DIS=1, sense stopped, every shadow at its reset
value) the JTAG AXI-Lite port reads and writes the shadow map. JTAG reaches
beyond the token block only in TEST_DEV and RMA_CHIPLET, and the held
``LC_STATE`` is INVALID, so each JTAG read of a shadow word answers SLVERR with
``0xBADCAB1E`` (CHK-SECDIS-JTAG-RD-DENY) and each JTAG write answers SLVERR. A
frontdoor read in an override release after the window shows each written word
at its reset value (CHK-SECDIS-JTAG-WR-DENY for ``REQUIRED_SIGNERS``,
CHK-SECDIS-LC-WR for ``LC_STATE``); a frontdoor write in the same release
lands, so that read can show a change (CTRL-SECDIS-FD-WR-LIVE). A JTAG read of
the token block answers OKAY with the retained MATCH code before and after the
denied accesses (CTRL-SECDIS-JTAG-LIVE). The external debug bus is watched
around the writes and in a quiet window on each side of them and logged
(INFO-SECDIS-DBG-BUS). SEP lane 15, bits [255:240], carries the eFuse controller
flags and the read, program and sense FSM codes (hw/sys/smc/doc/dfd.adoc:175-176,
:203); no text states the meaning of a flag bit or the value of an FSM code, so
the line has no verdict.

Before sense and before any token, on the first ``clk_i`` edge with ``rst_ni``
high, ``lc_state_o`` reads the ``LC_STATE`` reset value 0x0F, the INVALID
encoding (CHK-LC-STATE-PORT). The debug and test gate ports are read in two
windows with sense still open: before the token (SEC_DIS 0, the INVALID
profile, every feature closed) and after the stopped-sense match (SEC_DIS 1,
every feature open). ``dbg_disable_<path>_o`` has a stated level in both
(CHK-DBG-DISABLE). ``sep_fuse_dft_disable_o`` and ``smc_fuse_dft_disable_o`` read
1 when their path is disabled (doc/integrator/src/smu-sep.adoc:322-325, "1
(disabled)") and 0 when it is open. They are graded in those two windows and in
two more after the full sense, the fail-closed PROD profile (closed, 1) and the
post-sense match (open, 0) (CHK-FUSE-DFT-CLASS).

``dbg_disable_o`` leaves ``sep_lifecycle_ctrl`` from flops on ``clk_i`` that
reset to disabled; the two OTP JTAG2AXIL bits are constant 0 outside the flop
(lifecycle_controller.adoc, Debug and Test Port Path Gating). Around the
stopped-sense match, the ports on every clk_i edge equal the decode of the
feature control sampled one edge before, so the edge where the match opens
feature control still shows every gated path closed (CHK-DBG-DISABLE-LATENCY).
In the retained window the decode opens every gated path, yet while ``rst_ni``
is low and at its release each gated port reads 1, and the first edge after
the release loads the decode (CHK-DBG-DISABLE-RST).

``feat_ctrl_o``, ``sep_fuse_dft_disable_o`` and ``smc_fuse_dft_disable_o`` leave
``sep_lifecycle_ctrl`` from flops on ``clk_i`` too; ``feat_ctrl_o`` resets to all
zeros and the two fuse DFT disables reset to 1 (lifecycle_controller.adoc:885-887,
hw/sys/sep/doc/port_table.adoc:111, :113-114). The same two windows grade them:
the match changes all 64 feature bits from 0 to 1, and in the retained window the
decode is all ones and both fuse DFT paths are open, so each reset value differs
from the decode. These four checks record a failure and the leaf runs on; the
scenario raises for all of them at its end.

The CSRNG ``lc_hw_debug_en_i`` input (``csrng_lc_hw_debug_en_o``) carries Case 3
from flops on ``clk_i`` that reset to ``Off`` (the same section). It is read at
the points of CHK-DBG-DISABLE (CHK-CSRNG-LC-DBG-EN) and of CHK-DBG-DISABLE-RST
(CHK-CSRNG-LC-DBG-EN-RST) and graded against Case 3 of the feature-control golden.

After a later full sense, a fresh match on the PROD image opens
``FEAT_CTRL`` with the ``TEST_EN`` strap at 0: the register and the
feature-control probe are all ones and ``secure_tm_o`` is 0.

The staged image read-locks ``SIP_UID`` and write-locks ``SYS_UID`` (``LOCKS``
bits from the generated map). After the full sense and with SEC_DIS 0, both
locks are in force (CTRL-SECDIS-LOCK-LIVE, otp_fuse_controller.adoc). The same
two accesses then run with the SEC_DIS match held, and the locks still refuse
them (CHK-SECDIS-LOCK-ACCESS, hw/sys/sep/doc/otp_fuse_controller.adoc:117-120).

Checks (``CHK-<ID>`` and ``CTRL-<ID>`` PASS lines; every failure raises, the
CHK-FEAT-PORT-* and CHK-FUSE-DFT-RST/-LATENCY failures at the scenario end;
INFO-SECDIS-DBG-BUS is a log line):

  CHK-LC-STATE-PORT      first clk_i edge after the rst_ni release, sense open:
                         lc_state_o == LC_STATE reset value 0x0F (INVALID)
  CHK-OVR-ALONE          before any match, the SEP override input releases the reset,
                         FEAT_CTRL closed
  CHK-DBG-DISABLE        sense open: every gated dbg_disable path 1 and the ungated
                         paths 0 before the token; every path 0 under the match
  CHK-CSRNG-LC-DBG-EN    at the same two points: csrng_lc_hw_debug_en_o Off before the
                         token, On under the match; any other value, X included, fails
  CHK-DBG-DISABLE-LATENCY  every clk_i edge from before the match to the last edge
                         of the 32-cycle window: each dbg_disable port equals the
                         decode of lcc_feat_ctrl_probe_o on the edge before; at least
                         one edge changes the decode (the match: old decode on that
                         edge, new decode one edge later)
  CHK-FEAT-PORT-LATENCY  on the same edges: feat_ctrl_o equals lcc_feat_ctrl_probe_o
                         on the edge before; one edge changes it from 0 to all ones
  CHK-FUSE-DFT-LATENCY   on the same edges: both fuse DFT ports equal the decode of
                         lcc_feat_ctrl_probe_o on the edge before; one edge changes
                         the decode of both ports from 1 to 0
  CTRL-SECDIS-ZERO-LANDS a marker token with every word nonzero answers MISMATCH
                         with sec_dis 0 and all eight token words then read
                         0xffffffff at token_sdis_words_o; the zero token after it
                         answers MATCH and all eight words then read 0 there, so its
                         eight zero words replaced the marker words
  CHK-SENSE-GATED-RESET  a match does not release the sense-gated reset: both
                         reset probes read 0 on every clk_i edge of a 32-cycle
                         window with sense open (the cycle count is logged), and on
                         every clk_i edge from before the zero token to the last
                         edge of the 32-cycle window, with the sec_dis rise inside
  CHK-FEAT-PRESENSE      at one clock after the match, with no override, sense not
                         done: lcc_feat_ctrl_probe_o all ones and
                         sep_cpu_reset_n_o = dbg_sep_reset_n_o = 0. Control window:
                         an override release in the same window reads both resets
                         1 and a frontdoor FEAT_CTRL of all ones
  CHK-OVR-AFTER          the override releases the reset after the match
  CHK-MAP-OPEN           LC_STATE shadow read answers OKAY under SEC_DIS
  CHK-SENSE-STUCK        sense stays stopped and the reset held under SEC_DIS
  CHK-DBG-DISABLE-RST    rst_ni pulse with the match kept (decode: every gated path
                         0): on each edge with rst_ni low and at the release every
                         gated dbg_disable port 1, both OTP JTAG2AXIL ports 0; the
                         first clk_i edge after the release reads the decode
  CHK-CSRNG-LC-DBG-EN-RST  in that pulse: csrng_lc_hw_debug_en_o Off on each edge with
                         rst_ni low and at the release, On at the first clk_i edge
                         after the release
  CHK-FEAT-PORT-RST      in that pulse (decode all ones): feat_ctrl_o 0 on each edge with
                         rst_ni low and at the release, the decode at the first
                         clk_i edge after the release
  CHK-FUSE-DFT-RST       in that pulse (decode 0, open): both fuse DFT ports 1 on each
                         edge with rst_ni low and at the release, 0 at the first
                         clk_i edge after the release
  CHK-RETAIN-*           the same five contracts after rst_ni with the token kept
  CHK-RETAIN-LC-RESET    after that rst_ni the LC_STATE word reads its reset value
                         0x0F (control: the word read a sensed value before it)
  CTRL-SECDIS-JTAG-LIVE  in that window, before and after the shadow accesses, a JTAG
                         read of SEC_DISABLE_TOKEN_MATCH answers OKAY with MATCH
  CHK-SECDIS-JTAG-RD-DENY  each JTAG read of REQUIRED_SIGNERS and LC_STATE in that
                         window answers SLVERR with 0xBADCAB1E
  CTRL-SECDIS-SHADOW-WR  SEC_DIS 1 and sense stopped around both JTAG writes
  CHK-SECDIS-JTAG-WR-DENY  the JTAG REQUIRED_SIGNERS write answers SLVERR; a frontdoor
                         read in an override release reads the RDL reset word
  CTRL-SECDIS-FD-WR-LIVE a frontdoor write of REQUIRED_SIGNERS in that release lands
  CHK-SECDIS-LC-WR       the JTAG write of PROD to the INVALID LC_STATE word answers
                         SLVERR; the frontdoor read reads 0x0000000f
  CHK-SECDIS-JTAG-TOKEN-RESP  each JTAG token presentation: every token word write,
                         the go write and every match read answers OKAY
  CHK-DROP               a mismatch drops SEC_DIS
  CHK-SENSE-CONTROL      a healthy sense finishes inside each stuck window
  CHK-MISMATCH, CHK-NO-OVERRIDE  mismatch code and the fail-closed PROD FEAT_CTRL
  CTRL-SECDIS-LOCK-LIVE  SEC_DIS 0, both lock bits set at the shadow probe: the
                         SIP_UID word-0 read answers SLVERR with 0xBADCAB1E and the
                         probe word equals the staged image word before and after it
                         (acc=rd); the SYS_UID word-0 write answers SLVERR, the probe
                         word equals the staged image word before and after it, and
                         its read-back answers OKAY with that word (acc=wr)
  CHK-MATCH, CHK-OVERRIDE        match code and the all-ones FEAT_CTRL
  CHK-OVERRIDE-TM0       at CHK-OVERRIDE with the strap at 0 (control: CHK-HOOK):
                         FEAT_CTRL == lcc_feat_ctrl_probe_o == all ones, secure_tm_o == 0
  CTRL-SECDIS-LOCK-RD-REACH, CTRL-SECDIS-LOCK-WR-REACH  with the match held:
                         SEC_DIS 1 and the lock bit set right before and after the
                         SIP_UID read and the SYS_UID write
  CHK-SECDIS-LOCK-ACCESS with the match held, both locks still refuse: acc=rd
                         SLVERR with 0xBADCAB1E; acc=wr SLVERR, and the read-back
                         equals the staged image word; the probe word equals the
                         staged image word before and after each access, and source 34
                         rises once each
  CTRL-SECDIS-LOCK-WR-RB the read-back of the written SYS_UID word answers OKAY
  CHK-FUSE-DFT-CLASS     each fuse DFT port: 1 before sense and at the sensed PROD
                         profile, 0 under the stopped-sense and the post-sense match
  CHK-DEACTIVATE, CHK-RESTORE    mismatch code and the PROD FEAT_CTRL again

FCOV owner windows (``env/sep_fcov_gate.py``). ``cp_alone`` ``override_open``
and ``x_secdis_stm_feat`` ``secure_tm_0`` are held as pending and sample only on
the rise of their bit of the pass label ``ovr_pass``, which the leaf writes after
the check of that event passes. A FAIL closes the window before the label, which
drops the pending event. ``cp_presense_port`` and the ``x_cond_gate`` cells sample
at their condition while the owner window is open.

* From before the first ``rst_ni`` release to the stopped-sense gate read: the
  port value at the first clock after the release
  (``sep_lc_port_gate_cg.cp_presense_port``) and the before-sense and SEC_DIS
  cells of ``x_cond_gate``. Both points carry their level in ``illegal_bins``
  (the fuse DFT cells record the condition only). The window closes before the
  first override release under SEC_DIS, so the pending events below start
  empty.
* CHK-OVR-AFTER in the first stopped-sense window: the override release with
  SEC_DIS on (``sep_sec_dis_boot_cg.cp_alone`` ``override_open``), released by
  bit 0 after CHK-OVR-AFTER passes.
* After the full sense with the strap at 0, from the match to CHK-OVERRIDE-TM0:
  the entry into SEC_DIS with the feature-control probe all ones
  (``x_secdis_stm_feat`` ``secure_tm_0``), released by bit 1 after
  CHK-OVERRIDE-TM0 passes.

CHK-RETAIN-OVR and the matches after it until the full sense run with no window
open; the stuck-sense match runs in the first window, which closes before any
pass label rises, so its pending ``x_secdis_stm_feat`` event drops: there
``secure_tm_o`` holds its reset value, not a strap sample.
"""

from __future__ import annotations

from collections.abc import Awaitable
from typing import NamedTuple

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
from env.sep_efuse_image import LC_FIELD_MASK, SepEfuseImage, lc_encode
from env.sep_efuse_plan import field_word, shadow_addr
from env.sep_efuse_test_lib import SepEfuseFd, probe_word, shadow_word, sig_bits
from env.sep_fabric_common import RESP_OKAY, RESP_SLVERR, resp_name
from env.sep_fcov_gate import (
    OVR_PASS_ALONE_OPEN,
    OVR_PASS_STM0,
    close_graded_window,
    open_graded_window,
    set_override_pass,
)
from env.sep_lcc_golden import (
    DBG_DISABLE_FIELDS,
    LC_PROD,
    LC_TX_OFF,
    M64,
    dbg_disable_expected,
    feat_ctrl_expected,
    fuse_dft_disable_expected,
    is_invalid_lc,
    lc_hw_debug_en_expected,
    lc_state_name,
)
from env.sep_locked_field_irq import DENY_DATA_MARKER, IRQ_LOCKED_FIELD
from env.sep_rma_token import token_digest
from sep_base_test import sep_base_test
from sep_reg_meta import RegBlock, register_fields, word_reset
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_efuse_rma_token_seq import (
    _MATCH_ADDR,
    TOKEN_MATCH,
    TOKEN_MISMATCH,
    TOKEN_SEC_DISABLE,
    SepRmaTokenMatchSeq,
)
from seq_lib.sep_efuse_rma_token_seq import _MATCH_STATUS_LSB as _STATUS_LSB
from seq_lib.sep_efuse_rma_token_seq import _MATCH_STATUS_MASK as _STATUS_MASK
from seq_lib.sep_lcc_inbound_filter_gating_seq import SepLccFeatCtrlCheckSeq

_TEST = "sep_sec_dis_override_test"
_MAX_SENSE_CYCLES = 20_000
# Cycles a stopped sense is watched. CHK-SENSE-CONTROL requires a healthy
# sense after rst_ni release to finish in fewer cycles than this.
_STUCK_CYCLES = 4_000
_RST_HOLD_CYCLES = 20
_RESET_SYNC_CYCLES = 32
_SIP_DIS = 0x0F0F_0F0F_0F0F_0F0F
_SYS_DIS = 0x00FF_00FF_00FF_00FF
_MATCH_TOKEN = 0
_MISMATCH_TOKEN = 1
# Every 32-bit word nonzero: a zero-token presentation that drops any word
# write leaves a marker word in place, which the word readback shows.
_MARKER_TOKEN = (1 << 256) - 1
_TOKEN_WORDS = 8
# hw/sys/sep/doc/lifecycle_controller.adoc: the OTP controller initializes
# the shadow output to the INVALID encoding (4'b1111), and the life-cycle
# controller produces the INVALID feature-control profile before sensing
# completes. That encoding is outside the named lifecycle set, so the
# golden's other-encodings row is the closed feature-control value.
_WITHHELD_LC = 0xF
# SHA-256 of 32 zero bytes; must match ``SecDisTbDigest`` in ``tb/tb_top.sv``.
_TB_SEC_DIS_DIGEST = 0x66687AADF862BD776C8FC18B8E9F8E20089714856EE233B3902A591D0D5F2925
_M32 = 0xFFFF_FFFF
# Cycles the debug bus is watched after the last JTAG write of the event window,
# the first quiet window, and the floor of the second (the second is also at least
# twice the event window).
_DBG_SETTLE_CYCLES = 16
_DBG_QUIET_CYCLES = 256
# Clocks the stopped-sense SEC_DIS condition holds before the gate ports are read;
# the FCOV sampler records a gate condition after 8 stable clocks.
_GATE_SETTLE_CYCLES = 16
_FUSE_DFT_PORTS = ("sep_fuse_dft_disable", "smc_fuse_dft_disable")
# lifecycle_controller.adoc (Debug and Test Port Path Gating): the OTP JTAG2AXIL
# disables are constant 0 and do not pass through the dbg_disable flop.
_OTP_JTAG2AXI = ("smc_otp_jtag2axi", "sep_otp_jtag2axi")
_GATED_DBG = tuple(n for n in DBG_DISABLE_FIELDS if n not in _OTP_JTAG2AXI)
# Staged LOCKS bits: SIP_UID is read-locked, SYS_UID is write-locked and stays
# readable, so a write to it can be read back.
_SIP_UID_READ_LOCK = RegBlock("SEP_EFUSE_MAP").field_mask("LOCKS", "sip_uid_read_lock")
_SYS_UID_WRITE_LOCK = RegBlock("SEP_EFUSE_MAP").field_mask("LOCKS", "sys_uid_write_lock")
# Clocks after the B of a shadow write before the probe and the read-back.
_WR_SETTLE = 16


class _BusChangeWatch:
    """Record every bit of a bus that changes from the start value or between clock edges.

    The value is compared as a 0/1/X/Z string, so an X that appears or clears
    is a change too. No bit position is interpreted.
    """

    def __init__(self, sig, clk) -> None:
        self._sig = sig
        self._clk = clk
        self._stop = False
        self.changed = 0
        self.edges = 0
        self.first = ""
        self.last = ""

    async def _run(self) -> None:
        prev = self.first
        while True:
            await RisingEdge(self._clk)
            await ReadOnly()
            cur = str(self._sig.value)
            if cur != prev:
                width = len(cur)
                for i, (a, b) in enumerate(zip(prev, cur)):
                    if a != b:
                        self.changed |= 1 << (width - 1 - i)
            prev = cur
            self.last = cur
            self.edges += 1
            if self._stop:
                return

    def start(self) -> "_BusChangeWatch":
        # The baseline is the value when the watch starts, so a change on the
        # first sampled edge counts.
        self.first = str(self._sig.value)
        cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        self._stop = True
        await ClockCycles(self._clk, 2)


class _EdgeTrace:
    """Record ``sample()`` in the read-only phase of every clk_i rising edge until stopped."""

    def __init__(self, sample, clk) -> None:
        self._sample = sample
        self._clk = clk
        self._stop = False
        self.rows: list = []

    async def _run(self) -> None:
        while not self._stop:
            await RisingEdge(self._clk)
            await ReadOnly()
            self.rows.append(self._sample())

    def start(self) -> "_EdgeTrace":
        cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        self._stop = True
        await ClockCycles(self._clk, 2)


def _dbg_word(bits: dict[str, int]) -> str:
    """The dbg_disable bits in ``DBG_DISABLE_FIELDS`` order."""
    return "".join(str(bits[n]) for n in DBG_DISABLE_FIELDS)


class _PortSample(NamedTuple):
    """One sample of the registered outputs; the ports are bit strings, so X and Z stay visible."""

    rst: int
    done: int
    sec_dis: int
    feat: int  # lcc_feat_ctrl_probe_o, the decode before the flops
    feat_port: str
    dft_ports: str  # in _FUSE_DFT_PORTS order


def _dft_decode(feat: int) -> str:
    """Both fuse DFT disables that ``feat`` gives, in ``_FUSE_DFT_PORTS`` order."""
    want = fuse_dft_disable_expected(feat)
    return "".join(str(want[n]) for n in _FUSE_DFT_PORTS)


# Check name stem, observed port bits, golden port bits for a decode, and reset value
# (lifecycle_controller.adoc:885-887) of each registered output.
_REG_PORTS = (
    ("CHK-FEAT-PORT", lambda s: s.feat_port, lambda feat: f"{feat:064b}", "0" * 64),
    ("CHK-FUSE-DFT", lambda s: s.dft_ports, _dft_decode, "11"),
)


def _show(bits: str) -> str:
    """A known 64-bit value in hex; a short value, or one with an X or Z bit, in binary."""
    return f"0x{int(bits, 2):016x}" if len(bits) == 64 and set(bits) <= {"0", "1"} else f"0b{bits}"


# Eight token words, the go and at least one match read.
_TOKEN_ACCESSES_MIN = 10


class _CountedTokenSeq(SepRmaTokenMatchSeq):
    """Token presentation that counts the Idle (0x00) status reads after its go.

    token_processing.adoc, Token Submission: a go clears digest validity, so the
    comparison reads Idle until the new digest is available. A poll that reads
    Idle at least once shows that this go, and not a result kept from an earlier
    one, gave the code it returns.

    With ``jtag`` set, every access goes through that JTAG AXI-Lite op instead
    of the LSU sequencer and is counted in ``jtag_accesses``, and each non-OKAY
    response is kept in ``bad_resp``.
    """

    def __init__(self, kind: int, token: int, jtag=None) -> None:
        super().__init__(kind, token)
        self.idle_reads = 0
        self._jtag = jtag
        self.jtag_accesses = 0
        self.bad_resp: list[tuple[str, int, int]] = []

    async def _write(self, addr: int, data: int, label: str) -> None:
        if self._jtag is None:
            await super()._write(addr, data, label)
            return
        resp, _ = await self._jtag(write=True, addr=addr, wdata=data)
        self.jtag_accesses += 1
        if resp != RESP_OKAY:
            self.bad_resp.append((label, addr, resp))

    async def _read(self, addr: int, label: str) -> int:
        if self._jtag is None:
            raw = await super()._read(addr, label)
        else:
            resp, raw = await self._jtag(write=False, addr=addr)
            self.jtag_accesses += 1
            if resp != RESP_OKAY:
                self.bad_resp.append((label, addr, resp))
        if label == "token_match" and (raw & _STATUS_MASK) >> _STATUS_LSB == 0:
            self.idle_reads += 1
        return raw


@pyuvm.test()
class sep_sec_dis_override_test(sep_base_test):
    """Match opens FEAT_CTRL but does not release the sense-gated reset."""

    required_evidence = (
        "CHK-CSRNG-LC-DBG-EN",
        "CHK-CSRNG-LC-DBG-EN-RST",
        "CHK-FEAT-PORT-LATENCY",
        "CHK-FEAT-PORT-RST",
        "CHK-FUSE-DFT-LATENCY",
        "CHK-FUSE-DFT-RST",
    )

    async def _present(self, token: int) -> _CountedTokenSeq:
        seq = _CountedTokenSeq(TOKEN_SEC_DISABLE, token)
        await self.start_seq(seq)
        return seq

    async def _present_jtag(self, token: int, label: str) -> _CountedTokenSeq:
        """Present a SEC_DIS token over the OTP JTAG port while the core is held in reset.

        otp_fuse_controller.adoc, Shadow Register and JTAG Access Control: the
        held INVALID state before sense restricts JTAG to the eFuse MMR token
        block, and every token presentation access is inside that block. Every
        other JTAG access completes with SLVERR, so each of these answers OKAY
        (CHK-SECDIS-JTAG-TOKEN-RESP). The match code the caller grades shows
        that the go reached the block; CTRL-SECDIS-ZERO-LANDS reads the token
        words of the marker and of the zero token back at the token registers.
        """
        seq = _CountedTokenSeq(TOKEN_SEC_DISABLE, token, jtag=self.jtag_axil_op)

        def _line() -> str:
            bad = ", ".join(f"({lb}, 0x{a:08x}, {r})" for lb, a, r in seq.bad_resp) or "-"
            return f"{label} accesses={seq.jtag_accesses} non_okay={len(seq.bad_resp)} {bad}"

        try:
            await seq.body()
        except AssertionError:
            # A refused access can also stop the match poll; name the refusal.
            if seq.bad_resp:
                self.logger.error("CHK-SECDIS-JTAG-TOKEN-RESP FAIL: %s", _line())
            raise
        assert seq.jtag_accesses >= _TOKEN_ACCESSES_MIN and not seq.bad_resp, (
            f"CHK-SECDIS-JTAG-TOKEN-RESP FAIL: {_line()}"
        )
        self.logger.info("CHK-SECDIS-JTAG-TOKEN-RESP PASS: %s", _line())
        return seq

    async def _check_feat(self, sec_dis: int, label: str) -> int:
        observed = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        feat = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=sec_dis)
        if sec_dis:
            # hw/sys/sep/doc/lifecycle_controller.adoc: SEC_DIS=1 forces feat_ctrl
            # to all ones; the fail-closed word above is the contrast.
            assert feat == M64, f"{label} FAIL: override golden 0x{feat:016x} is not all ones"
        else:
            assert feat not in (0, M64), (
                f"{label} FAIL: fail-closed golden collapsed to 0x{feat:016x}"
            )
        ctl = SepLccFeatCtrlCheckSeq(feat)
        await self.start_seq(ctl)
        assert observed == sec_dis and ctl.feat_ctrl == feat, (
            f"{label} FAIL: sec_dis={observed} want {sec_dis} "
            f"FEAT_CTRL=0x{ctl.feat_ctrl:016x} want 0x{feat:016x}"
        )
        self.logger.info(
            "%s PASS: %s sec_dis=%d FEAT_CTRL=0x%016x",
            label,
            lc_state_name(LC_PROD),
            observed,
            ctl.feat_ctrl,
        )
        return ctl.feat_ctrl

    async def _check_reset_stays_sense_gated(
        self, label: str = "CHK-SENSE-GATED-RESET", *, feat_label: str | None = None
    ) -> None:
        """A SEC_DIS match alone must NOT release the sense-gated reset.

        hw/sys/sep/doc/reset_controller.adoc: ``sep_reset_n`` holds every
        IP in reset until eFuse sensing completes during boot.
        ``ext_boot_seq_done_i`` is already 1, so sense is the only term
        still holding the reset -- this checker fails if a match releases
        it. Both reset probes are sampled on the first clock and then on
        every ``clk_i`` edge for ``_RESET_SYNC_CYCLES`` cycles, the bound
        the override release is given (``_wait_resets``), and must read 0/0
        on every sample. Sense must still be open on every sample; a sense
        that finishes inside the window closes it (WINDOW-CLOSED).

        With ``feat_label``, the first sample also grades the open feature
        control: security_disable.adoc, "A match does not release the SEP
        reset, which stays held until fuse sensing completes", and
        lifecycle_controller.adoc (Overrides and Final Gates): SEC_DIS = 1
        forces ``feat_ctrl`` to all ones. So ``lcc_feat_ctrl_probe_o`` reads
        all ones while both reset probes read 0, with the IC_RESET override
        pins at 0.
        """
        dut = cocotb.top
        assert self.rd(dut.ext_boot_seq_done_i), (
            f"{label} WINDOW-CLOSED: ext_boot_seq_done_i is 0, so sense "
            "is not the only held term and this window does not grade the contract"
        )
        sec_dis = int(dut.lcc_security_disable_probe_o.value) & 0x1
        assert sec_dis == 1, f"{label} FAIL: sec_dis={sec_dis} want 1 before the reset check"
        probe = self.rd_known(dut.lcc_feat_ctrl_probe_o) if feat_label else 0
        ovrd = self.rd_known(dut.jtag_sep_reset_n_ovrd_i)
        for cycle in range(_RESET_SYNC_CYCLES + 1):
            if cycle:
                await RisingEdge(dut.clk_i)
            assert not self.rd_known(dut.sep_fuse_sense_done_o), (
                f"{label} WINDOW-CLOSED: sense finished {cycle} cycles into the "
                f"{_RESET_SYNC_CYCLES}-cycle reset window, so the pre-sense window was "
                "not observed. This is not the reset contract failing -- rerun; if it "
                "repeats, present the token earlier"
            )
            cpu_rst = self.rd_known(dut.sep_cpu_reset_n_o)
            fabric_rst = self.rd_known(dut.dbg_sep_reset_n_o)
            assert cpu_rst == 0 and fabric_rst == 0, (
                f"{label} FAIL: sec_dis=1 sense_done=0 ext_boot_seq_done=1 "
                f"but sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst} at cycle "
                f"{cycle} of {_RESET_SYNC_CYCLES}, want 0/0 "
                f"-- a SEC_DIS match bypassed the sense gate on the reset"
            )
        self.logger.info(
            "%s PASS: sec_dis=1 sense_done=0 ext_boot_seq_done=1 "
            "sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0 on every clk_i edge of %d cycles "
            "(match alone leaves the reset held)",
            label,
            _RESET_SYNC_CYCLES,
        )
        if feat_label is None:
            return
        assert ovrd == 0, (
            f"{feat_label} WINDOW-CLOSED: jtag_sep_reset_n_ovrd_i={ovrd}, so the held "
            "reset is not the sense gate alone"
        )
        want = feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=1)
        assert want == M64, f"{feat_label} FAIL: override golden 0x{want:016x} is not all ones"
        assert probe == want, (
            f"{feat_label} FAIL: sec_dis=1 sense_done=0 sep_cpu_reset_n_o=0 "
            f"dbg_sep_reset_n_o=0 lcc_feat_ctrl_probe_o=0x{probe:016x} want 0x{want:016x}"
        )
        self.logger.info(
            "%s PASS: held: sec_dis=1 sense_done=0 ovrd=0 sep_cpu_reset_n_o=0 "
            "dbg_sep_reset_n_o=0 lcc_feat_ctrl_probe_o=0x%016x exp=0x%016x",
            feat_label,
            probe,
            want,
        )

    def _require_sense_open(self, label: str, *, sec_dis: int | None = None) -> None:
        """Fail if fuse sense has already finished, so this window was not observed."""
        dut = cocotb.top
        assert not self.rd_known(dut.sep_fuse_sense_done_o), (
            f"{label} WINDOW-CLOSED: sense finished before this check. "
            "This is not the contract failing -- rerun; if it repeats, move the check earlier"
        )
        assert self.rd(dut.ext_boot_seq_done_i), (
            f"{label} WINDOW-CLOSED: ext_boot_seq_done_i is 0, so sense is not the only held term"
        )
        if sec_dis is not None:
            got = int(dut.lcc_security_disable_probe_o.value) & 0x1
            assert got == sec_dis, f"{label} FAIL: sec_dis={got} want {sec_dis}"

    def _drive_sep_reset_override(self, ovrd: int, val: int) -> None:
        dut = cocotb.top
        dut.jtag_sep_reset_n_ovrd_i.value = ovrd
        dut.jtag_sep_reset_n_val_i.value = val

    async def _wait_resets(self, want: int, label: str, *, sec_dis: int) -> None:
        """Poll both reset probes until they equal ``want``, while sense stays open."""
        dut = cocotb.top
        for _ in range(_RESET_SYNC_CYCLES):
            await RisingEdge(dut.clk_i)
            self._require_sense_open(label, sec_dis=sec_dis)
            cpu_rst = self.rd_known(dut.sep_cpu_reset_n_o)
            fabric_rst = self.rd_known(dut.dbg_sep_reset_n_o)
            if cpu_rst == want and fabric_rst == want:
                return
        cpu_rst = self.rd_known(dut.sep_cpu_reset_n_o)
        fabric_rst = self.rd_known(dut.dbg_sep_reset_n_o)
        raise AssertionError(
            f"{label} FAIL: sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst} "
            f"want {want}/{want} within {_RESET_SYNC_CYCLES} cycles "
            f"(jtag_sep_reset_n_ovrd_i={int(dut.jtag_sep_reset_n_ovrd_i.value)} "
            f"jtag_sep_reset_n_val_i={int(dut.jtag_sep_reset_n_val_i.value)})"
        )

    async def _check_window_feat(self, sec_dis: int, label: str) -> None:
        """Read FEAT_CTRL while sensing is still open.

        The withheld map presents the invalid lifecycle encoding, so the closed
        golden is that row. ``sec_dis=1`` forces every feature bit on.
        """
        self._require_sense_open(label, sec_dis=sec_dis)
        observed = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        feat = feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=sec_dis)
        ctl = SepLccFeatCtrlCheckSeq(feat)
        await self.start_seq(ctl)
        self._require_sense_open(label, sec_dis=sec_dis)
        assert observed == sec_dis and ctl.feat_ctrl == feat, (
            f"{label} FAIL: sec_dis={observed} want {sec_dis} "
            f"FEAT_CTRL=0x{ctl.feat_ctrl:016x} want 0x{feat:016x} while sense_done=0"
        )
        self.logger.info(
            "%s PASS: sense_done=0 sec_dis=%d FEAT_CTRL=0x%016x",
            label,
            observed,
            ctl.feat_ctrl,
        )

    async def _first_clock_port(self) -> tuple[str, str]:
        """``lc_state_o`` and sense done on the first clk_i edge with rst_ni high after a low."""
        dut = cocotb.top
        seen_low = False
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            rst = str(dut.rst_ni.value)
            if rst == "0":
                seen_low = True
            elif seen_low and rst == "1":
                return str(dut.lc_state_probe_o.value), str(dut.sep_fuse_sense_done_o.value)

    def _check_presense_port(self, port: str, done: str) -> None:
        """CHK-LC-STATE-PORT: ``lc_state_o`` holds the INVALID reset value before sense.

        lifecycle_controller.adoc: the OTP controller holds the shadow output at
        the INVALID encoding 4'b1111 until fuse sensing completes.
        otp_fuse_controller.adoc (Fuse Fields, ``LC_STATE``) and
        doc/integrator/src/smu-sep.adoc: ``lc_state_o`` is ``{~raw, raw}``.
        sep_efuse_map.rdl: ``lc_state`` resets to 0x0F. The sample is the first
        clk_i edge after the rst_ni release, with sense not done.
        """
        label = "CHK-LC-STATE-PORT"
        lc_addr = SepEfuseImage.field("LC_STATE").shadow_addr
        want = word_reset(lc_addr) & LC_FIELD_MASK
        assert want == lc_encode(_WITHHELD_LC), (
            f"test bug: LC_STATE RDL reset 0x{want:02x} is not INVALID "
            f"0x{lc_encode(_WITHHELD_LC):02x}"
        )
        assert done == "0", (
            f"{label} WINDOW-CLOSED: sep_fuse_sense_done_o={done} on the first clock "
            "after the rst_ni release"
        )
        got = int(port, 2) if set(port) <= {"0", "1"} else None
        assert got == want, (
            f"{label} FAIL: first clk_i edge after the rst_ni release, sense_done=0: "
            f"lc_state_o={port} want 0x{want:02x} (LC_STATE reset value, INVALID)"
        )
        self.logger.info(
            "%s PASS: first clk_i edge after the rst_ni release sense_done=0 "
            "got_port=0x%02x exp=0x%02x",
            label,
            got,
            want,
        )

    def _gate_ports(self) -> dict[str, int]:
        """Every ``dbg_disable_<path>_o`` and both fuse DFT disable ports, read by name."""
        dut = cocotb.top
        ports = {n: self.rd_known(getattr(dut, f"dbg_disable_{n}_o")) for n in DBG_DISABLE_FIELDS}
        for n in _FUSE_DFT_PORTS:
            ports[n] = self.rd_known(getattr(dut, f"{n}_o"))
        return ports

    def _read_gates(self, window: str, feat: int) -> None:
        """Read the gate ports for ``window`` and grade ``dbg_disable`` against ``feat``.

        doc/integrator/src/smu-sep.adoc: ``dbg_disable_o`` is active-high (1 =
        path disabled). lifecycle_controller.adoc (Debug and Test Port Path
        Gating) and hw/sys/dtp/doc/jtag.adoc: each path opens with its case
        (Case 1 SIP_DBG, Case 2 adds CHIPLET_DBG, Case 3 adds SEP_DBG), and the
        OTP JTAG2AXI paths are ungated. ``feat`` is the feature-control golden
        of the window. The fuse DFT ports are kept for CHK-FUSE-DFT-CLASS.
        """
        ports = self._gate_ports()
        want = dbg_disable_expected(feat)
        bad = [f"{n}={ports[n]}/{want[n]}" for n in DBG_DISABLE_FIELDS if ports[n] != want[n]]
        word = "".join(str(ports[n]) for n in DBG_DISABLE_FIELDS)
        assert not bad, (
            f"CHK-DBG-DISABLE FAIL: window={window} feat=0x{feat:016x} "
            f"field=got/want {','.join(bad)} (fields {','.join(DBG_DISABLE_FIELDS)}: {word})"
        )
        self.logger.info(
            "CHK-DBG-DISABLE PASS: window=%s sense_done=0 feat=0x%016x dbg_disable=%s (fields %s)",
            window,
            feat,
            word,
            ",".join(DBG_DISABLE_FIELDS),
        )
        self._gates[window] = (ports, feat)
        self._check_csrng_dbg_en(window, feat)

    @staticmethod
    def _csrng_dbg_en() -> str:
        """The CSRNG ``lc_hw_debug_en_i`` input as a bit string; X and Z stay visible."""
        return str(cocotb.top.csrng_lc_hw_debug_en_o.value)

    def _check_csrng_dbg_en(self, window: str, feat: int) -> None:
        """CHK-CSRNG-LC-DBG-EN: the CSRNG debug enable against Case 3 of the golden ``feat``."""
        got = self._csrng_dbg_en()
        want = lc_hw_debug_en_expected(feat)
        fields = f"window={window} csrng_lc_hw_debug_en=0b{got} golden=0b{want} feat=0x{feat:016x}"
        assert got == want, f"CHK-CSRNG-LC-DBG-EN FAIL: {fields}"
        self.logger.info("CHK-CSRNG-LC-DBG-EN PASS: %s", fields)

    def _check_csrng_dbg_en_rst(self, held: list[str], first: str) -> None:
        """CHK-CSRNG-LC-DBG-EN-RST: ``Off`` under ``rst_ni``, the decode one clk_i after it.

        ``held`` is the input on each clk_i edge with ``rst_ni`` low and at the
        release, ``first`` on the first edge after the release. SEC_DIS is 1 in
        the whole pulse, so Case 3 of the feature-control golden is open and the
        reset level differs from the decode.
        """
        label = "CHK-CSRNG-LC-DBG-EN-RST"
        decode = lc_hw_debug_en_expected(feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=1))
        assert decode != LC_TX_OFF, f"test bug: {label} decode equals the reset level"
        for k, got in enumerate(held):
            phase = "release" if k == len(held) - 1 else f"held edge {k}"
            assert got == LC_TX_OFF, (
                f"{label} FAIL: {phase} csrng_lc_hw_debug_en=0b{got} want 0b{LC_TX_OFF} "
                f"(decode would give 0b{decode})"
            )
        assert first == decode, (
            f"{label} FAIL: first clk_i edge after the release csrng_lc_hw_debug_en=0b{first} "
            f"want the decode 0b{decode}"
        )
        self.logger.info(
            "%s PASS: sec_dis=1 decode=0b%s; rst_ni low for %d edges and at the release "
            "csrng_lc_hw_debug_en=0b%s; first clk_i edge after the release 0b%s",
            label,
            decode,
            len(held) - 1,
            LC_TX_OFF,
            first,
        )

    def _keep_gates(self, window: str, feat: int) -> None:
        """Read the fuse DFT ports of a control window (feature control known, no grade)."""
        self._gates[window] = (self._gate_ports(), feat)

    def _check_fuse_dft_class(self) -> None:
        """CHK-FUSE-DFT-CLASS: each fuse DFT port sits in the class its window states.

        lifecycle_controller.adoc (Debug and Test Port Path Gating) and
        port_table.adoc: ``sep_fuse_dft_disable_o`` follows Case 3 AND
        SEP_FUSE_DBG, ``smc_fuse_dft_disable_o`` Case 2 AND SMC_FUSE_DBG.
        doc/integrator/src/smu-sep.adoc:322-325: the value 1 is "disabled". So
        a closed window reads 1 and an open window reads 0. The INVALID profile
        before sense and the sensed fail-closed PROD profile close every case;
        each match opens every feature (SEC_DIS = 1).
        """
        label = "CHK-FUSE-DFT-CLASS"
        want = {}
        for window, level in (("presense", 1), ("sec_dis", 0), ("closed", 1), ("open", 0)):
            feat = self._gates[window][1]
            want[window] = fuse_dft_disable_expected(feat)
            assert set(want[window].values()) == {level}, (
                f"test bug: window={window} feat=0x{feat:016x} does not put both fuse DFT "
                f"ports in the {'closed' if level else 'open'} class: {want[window]}"
            )
        for n in _FUSE_DFT_PORTS:
            got = {w: self._gates[w][0][n] for w in want}
            line = f"{n}_o " + " ".join(f"{w}={got[w]} exp={want[w][n]}" for w in want)
            assert all(got[w] == want[w][n] for w in want), f"{label} FAIL: {line}"
            self.logger.info("%s PASS: %s", label, line)

    async def _check_override_alone(self) -> None:
        """The override input releases reset and leaves feature control closed.

        hw/sys/sep/doc/reset_controller.adoc:45-46: the SEP override mux selects
        the JTAG value, and :53 ANDs it into the CPU reset. The token-match
        gate is upstream of the SEP port
        (reset_controller.adoc:176-181). This step runs before any match.
        """
        self._require_sense_open("CHK-OVR-ALONE", sec_dis=0)
        self._drive_sep_reset_override(1, 1)
        await self._wait_resets(1, "CHK-OVR-ALONE", sec_dis=0)
        await self._check_window_feat(0, "CHK-OVR-ALONE")
        cpu_rst = self.rd_known(cocotb.top.sep_cpu_reset_n_o)
        fabric_rst = self.rd_known(cocotb.top.dbg_sep_reset_n_o)
        assert cpu_rst == 1 and fabric_rst == 1, (
            f"CHK-OVR-ALONE FAIL: feature control stayed closed but the reset moved "
            f"sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst}, want 1/1"
        )
        self.logger.info(
            "CHK-OVR-ALONE PASS: ovrd=1 sense_done=0 sec_dis=0 "
            "sep_cpu_reset_n_o=1 dbg_sep_reset_n_o=1"
        )
        self._drive_sep_reset_override(0, 0)
        await self._wait_resets(0, "CHK-OVR-ALONE", sec_dis=0)
        self.logger.info(
            "CHK-OVR-ALONE PASS: ovrd=0 sense_done=0 sec_dis=0 "
            "sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0"
        )

    async def _check_override_after_match(self, label: str) -> None:
        """The same override inputs release the reset after the match.

        A match has already left both probes at 0. This drives
        ``jtag_sep_reset_n_ovrd_i`` and ``jtag_sep_reset_n_val_i``. The DTP
        IC_RESET register write is not claimed.
        """
        self._require_sense_open(label, sec_dis=1)
        self._drive_sep_reset_override(1, 1)
        await self._wait_resets(1, label, sec_dis=1)
        self.logger.info(
            "%s PASS: ovrd=1 val=1 sense_done=0 sec_dis=1 sep_cpu_reset_n_o=1 dbg_sep_reset_n_o=1",
            label,
        )
        self._drive_sep_reset_override(0, 0)
        await self._wait_resets(0, label, sec_dis=1)
        self.logger.info(
            "%s PASS: ovrd=0 sense_done=0 sec_dis=1 sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0",
            label,
        )

    async def _released(self, label: str, step: Awaitable[int | None]) -> int | None:
        """Run a frontdoor ``step`` while the IC_RESET override releases the SEP reset.

        The LSU master is the SEP core, which does not run while
        ``sep_cpu_reset_n`` is held (reset_controller.adoc: ``sep_reset_n`` holds
        every IP in reset until sensing completes). With sense stopped by
        SEC_DIS, the override is what releases it (security_disable.adoc), so
        each frontdoor access of the stopped-sense window runs inside one
        override release; both probes read 0 again before the next step.
        """
        self._drive_sep_reset_override(1, 1)
        await self._wait_resets(1, label, sec_dis=1)
        result = await step
        self._drive_sep_reset_override(0, 0)
        await self._wait_resets(0, label, sec_dis=1)
        return result

    async def _read_shadow_map(self, label: str) -> int:
        """Require an OKAY read of the LC_STATE shadow word while sense is open.

        The scoreboard does not also grade this response: this checker owns it.
        Returns the read data.
        """
        self._require_sense_open(label, sec_dis=1)
        addr = SepEfuseImage.field("LC_STATE").shadow_addr
        seq = SepAxiAccessSeq(
            "sec_dis_map_rd",
            op=SepAxiOp.READ,
            addr=addr,
            size=2,
            allow_ungraded_read_resp=True,
        )
        await self.start_seq(seq)
        self._require_sense_open(label, sec_dis=1)
        assert seq.resp_ok and not seq.timed_out, (
            f"{label} FAIL: sec_dis=1 sense_done=0 "
            f"LC_STATE @0x{addr:08x} resp_ok={int(seq.resp_ok)} resp={seq.resp_code} "
            f"timed_out={int(seq.timed_out)} rdata=0x{seq.rdata & 0xFFFF_FFFF:08x}, "
            "want AXI OKAY"
        )
        self.logger.info(
            "%s PASS: LC_STATE @0x%08x AXI OKAY rdata=0x%08x while sec_dis=1 sense_done=0",
            label,
            addr,
            seq.rdata & 0xFFFF_FFFF,
        )
        return seq.rdata & 0xFFFF_FFFF

    def _check_lc_reset_after_pulse(self, pre: int, post: int) -> None:
        """CHK-RETAIN-LC-RESET: the rst_ni pulse under SEC_DIS returns LC_STATE to reset.

        security_disable.adoc, Reset Persistence: after a cold reset with the match
        kept, "Fuse sensing then does not start, every shadow register keeps its
        reset value". The reset value is the RDL ``lc_state`` reset 0x0F, the
        INVALID hold that otp_fuse_controller.adoc (Fuse Sensing and Boot
        Sequencing) gives before sensing completes. The control is the read
        before the pulse: the sense that the match stopped had loaded the LC_STATE
        word, so it differs from the reset value, and a DUT that ignores the pulse
        keeps it.
        """
        addr = SepEfuseImage.field("LC_STATE").shadow_addr
        want = word_reset(addr) & 0xFFFF_FFFF
        assert pre != want, (
            f"CHK-RETAIN-LC-RESET FAIL: control: LC_STATE read 0x{pre:08x} before the "
            f"rst_ni pulse, equal to its reset value 0x{want:08x}, so the readback after "
            "the pulse cannot show the reset"
        )
        assert post == want, (
            f"CHK-RETAIN-LC-RESET FAIL: LC_STATE @0x{addr:08x} read 0x{post:08x} after "
            f"rst_ni under SEC_DIS, want its reset value 0x{want:08x} "
            f"(before the pulse 0x{pre:08x})"
        )
        self.logger.info(
            "CHK-RETAIN-LC-RESET PASS: LC_STATE @0x%08x pre=0x%08x post=0x%08x want=0x%08x",
            addr,
            pre,
            post,
            want,
        )

    async def _check_sense_stuck(self, label: str) -> None:
        """Sense must stay open for ``_STUCK_CYCLES`` while SEC_DIS is active.

        Both reset probes must also stay 0: with sense stopped, only the
        IC_RESET override can release the SEP reset.
        """
        dut = cocotb.top
        for _ in range(_STUCK_CYCLES):
            await RisingEdge(dut.clk_i)
            assert not self.rd_known(dut.sep_fuse_sense_done_o), (
                f"{label} FAIL: sep_fuse_sense_done_o rose while sec_dis=1 -- "
                "the match did not stop the sense"
            )
            self._require_sense_open(label, sec_dis=1)
            cpu_rst = self.rd_known(dut.sep_cpu_reset_n_o)
            fabric_rst = self.rd_known(dut.dbg_sep_reset_n_o)
            assert cpu_rst == 0 and fabric_rst == 0, (
                f"{label} FAIL: sense stopped but sep_cpu_reset_n_o={cpu_rst} "
                f"dbg_sep_reset_n_o={fabric_rst}, want 0/0"
            )
        self.logger.info(
            "%s PASS: sec_dis=1 sense_done=0 for %d cycles, "
            "sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0",
            label,
            _STUCK_CYCLES,
        )

    def _token_words_held(self, who: str, want: int) -> int:
        """Require every SEC_DIS token word to read ``want``; return how many do.

        ``SEC_DISABLE_TOKEN_I`` is ``sw = rw`` (hw/ip/efuse/regs/efuse_mmr.rdl), so
        each word holds the value last written to it. ``token_sdis_words_o`` shows
        the eight word registers, and a read of it takes no simulation time, so the
        sense window and the clock edges that the later checks sample stay in place.
        An X or Z bit is a miss.
        """
        bits = sig_bits(cocotb.top.token_sdis_words_o)
        words = [probe_word(bits, k) for k in range(_TOKEN_WORDS)]
        held = [k for k, w in enumerate(words) if w == want]
        assert len(held) == _TOKEN_WORDS, (
            f"CTRL-SECDIS-ZERO-LANDS FAIL: after the {who} token {len(held)} of "
            f"{_TOKEN_WORDS} token words read 0x{want:08x}, words that do not: "
            f"{[k for k in range(_TOKEN_WORDS) if k not in held]}"
        )
        return len(held)

    async def _pulse_rst(self) -> None:
        """Pulse ``rst_ni`` with the clocks running. Does not wait for sense."""
        dut = cocotb.top
        self.logger.info("Pulsing rst_ni")
        dut.rst_ni.value = 0
        await ClockCycles(dut.clk_i, _RST_HOLD_CYCLES)
        dut.rst_ni.value = 1

    def _dbg_sample(self) -> tuple[int, int, int, dict[str, int]]:
        """(``rst_ni``, SEC_DIS probe, ``lcc_feat_ctrl_probe_o``, every ``dbg_disable_<path>_o``)."""
        dut = cocotb.top
        ports = {n: self.rd_known(getattr(dut, f"dbg_disable_{n}_o")) for n in DBG_DISABLE_FIELDS}
        return (
            self.rd_known(dut.rst_ni),
            self.rd_known(dut.lcc_security_disable_probe_o) & 0x1,
            self.rd_known(dut.lcc_feat_ctrl_probe_o),
            ports,
        )

    def _reset_sample(self) -> tuple[int, int]:
        """(``sep_cpu_reset_n_o``, ``dbg_sep_reset_n_o``)."""
        dut = cocotb.top
        return self.rd_known(dut.sep_cpu_reset_n_o), self.rd_known(dut.dbg_sep_reset_n_o)

    def _match_sample(self) -> tuple[tuple, int, int, int, _PortSample]:
        """(``_dbg_sample()``, both reset probes, sense done, ``_port_sample()``)."""
        sense_done = self.rd_known(cocotb.top.sep_fuse_sense_done_o)
        return (self._dbg_sample(), *self._reset_sample(), sense_done, self._port_sample())

    def _port_sample(self) -> _PortSample:
        """The registered lifecycle outputs next to the decode that they load."""
        dut = cocotb.top
        return _PortSample(
            self.rd_known(dut.rst_ni),
            self.rd_known(dut.sep_fuse_sense_done_o),
            self.rd_known(dut.lcc_security_disable_probe_o) & 0x1,
            self.rd_known(dut.lcc_feat_ctrl_probe_o),
            str(dut.feat_ctrl_o.value),
            "".join(str(getattr(dut, f"{n}_o").value) for n in _FUSE_DFT_PORTS),
        )

    def _port_verdict(self, label: str, bad: list[str], passed: str) -> None:
        """Log the verdict of a registered-output check; a failure raises at the scenario end."""
        if bad:
            line = f"{label} FAIL: {bad[0]} (first of {len(bad)} failing samples)"
            self.logger.error(line)
            self._port_fails.append(line)
        else:
            self.logger.info("%s PASS: %s", label, passed)

    def _check_port_latency(self, rows: list[_PortSample]) -> None:
        """CHK-FEAT-PORT-LATENCY, CHK-FUSE-DFT-LATENCY: the ports follow the decode by one clk_i.

        port_table.adoc:111, :113-114: each output is "Registered on ``clk_i``", read as
        one flop (lifecycle_controller.adoc:885-887). So the port on an edge equals the
        decode of ``lcc_feat_ctrl_probe_o`` on the edge before. The decode is a DUT value,
        so its two levels are graded too: before sensing it is the INVALID row, 0 with
        SEC_DIS 0 and all ones with SEC_DIS 1 (lifecycle_controller.adoc:395-397). The
        window needs an edge that changes the decode from the first level to the second
        and has a successor in ``rows``. A pair with ``rst_ni`` 0 on either edge is left
        out, because the reset acts between clock edges.
        """
        closed = feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=0)
        opened = feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=1)
        pairs = [k for k in range(1, len(rows)) if rows[k - 1].rst and rows[k].rst]
        opens = [
            k
            for k in pairs
            if (rows[k - 1].feat, rows[k].feat) == (closed, opened) and k + 1 in pairs
        ]
        for stem, port, decode, _reset in _REG_PORTS:
            bad = []
            for k in pairs:
                prev, now = rows[k - 1], rows[k]
                want = decode(prev.feat)
                if port(now) != want or prev.feat not in (closed, opened):
                    bad.append(
                        f"edge {k} port={_show(port(now))} want {_show(want)}, the decode on the "
                        f"edge before (decode now {_show(decode(now.feat))}, feat "
                        f"0x{prev.feat:016x}->0x{now.feat:016x}, "
                        f"sec_dis {prev.sec_dis}->{now.sec_dis}, sense_done={now.done})"
                    )
            if not opens:
                bad.append(
                    f"WINDOW-CLOSED: no edge of {len(rows)} changes feat from 0x{closed:016x} "
                    f"to 0x{opened:016x} with an edge after it"
                )
            passed = "".join(
                f"; edge {n} feat 0x{closed:016x}->0x{opened:016x}: port={_show(port(rows[n]))} on "
                f"that edge (old decode), {_show(port(rows[n + 1]))} one edge later (new decode)"
                for n in opens
            )
            self._port_verdict(f"{stem}-LATENCY", bad, f"{len(pairs)} edges compared{passed}")

    def _check_port_rst(self, held: list[_PortSample], first: _PortSample) -> None:
        """CHK-FEAT-PORT-RST, CHK-FUSE-DFT-RST: the reset value, then the decode one clk_i later.

        ``held`` has each clk_i edge with ``rst_ni`` low, then the release;
        ``first`` is the first edge after the release. port_table.adoc:111, :113-114 and
        lifecycle_controller.adoc:885-887: ``feat_ctrl_o`` resets to all zeros and the
        two fuse DFT disables reset to 1. The retained match keeps feature control at
        all ones (security_disable.adoc:60-66), so the decode is the inverse of each
        reset value; a sample where it is not cannot show the reset. The first edge is
        the live-port control: a two-state simulator reads an open port as 0.
        """
        opened = feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=1)
        for stem, port, decode, reset in _REG_PORTS:
            want = decode(opened)
            bad = []
            for k, row in enumerate(held):
                phase = "release" if k == len(held) - 1 else f"held edge {k}"
                if row.sec_dis != 1 or row.feat != opened:
                    bad.append(
                        f"WINDOW-CLOSED: {phase} sec_dis={row.sec_dis} feat=0x{row.feat:016x}: "
                        "the decode does not differ from the reset value"
                    )
                if port(row) != reset:
                    bad.append(
                        f"{phase} rst_ni={row.rst} port={_show(port(row))} want the reset value "
                        f"{_show(reset)} (decode would give {_show(want)})"
                    )
            if port(first) != want:
                bad.append(
                    f"first clk_i edge after the release rst_ni={first.rst} "
                    f"port={_show(port(first))} want the decode {_show(want)}"
                )
            self._port_verdict(
                f"{stem}-RST",
                bad,
                f"sec_dis=1 decode={_show(want)}; rst_ni low for {len(held) - 1} edges and at the "
                f"release port={_show(port(held[-1]))}; first clk_i edge after the release "
                f"port={_show(port(first))}",
            )

    async def _pulse_rst_dbg_disable(self) -> None:
        """Pulse ``rst_ni`` with the match retained; grade the reset level of each gated output.

        lifecycle_controller.adoc (Debug and Test Port Path Gating):
        ``dbg_disable_o`` leaves ``sep_lifecycle_ctrl`` from flops on ``clk_i``
        that reset to disabled, and the two OTP JTAG2AXIL disables are constant 0
        outside the flop. The retained match keeps SEC_DIS at 1 through
        ``rst_ni`` (security_disable.adoc, Reset Persistence), so feature control
        is all ones and the decode opens every gated path (0). On each clk_i edge
        while ``rst_ni`` is low, and at the release, every gated port reads 1 and
        both OTP bits read 0. The release is driven on a falling edge, so the next
        rising edge is the first that loads the flop: there each port reads the
        decode of the feature control sampled at the release. CHK-FEAT-PORT-RST,
        CHK-FUSE-DFT-RST and CHK-CSRNG-LC-DBG-EN-RST grade the same samples.

        Both reset probes read 0 on the same held edges and at the release
        (CHK-RETAIN-RESET). The task returns on the first rising edge after the
        release, in the read-only phase, and does not grade the reset probes there:
        that edge is the first sample of the caller's CHK-RETAIN-RESET window.
        """
        label = "CHK-DBG-DISABLE-RST"
        dut = cocotb.top
        reset_level = {n: int(n in _GATED_DBG) for n in DBG_DISABLE_FIELDS}
        self.logger.info("Pulsing rst_ni")
        dut.rst_ni.value = 0
        held, resets, csrng_held, ports_held = [], [], [], []
        for _ in range(_RST_HOLD_CYCLES):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            held.append(self._dbg_sample())
            resets.append(self._reset_sample())
            csrng_held.append(self._csrng_dbg_en())
            ports_held.append(self._port_sample())
        await FallingEdge(dut.clk_i)
        dut.rst_ni.value = 1
        await ReadOnly()
        release = self._dbg_sample()
        resets.append(self._reset_sample())
        csrng_held.append(self._csrng_dbg_en())
        ports_held.append(self._port_sample())
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        first = self._dbg_sample()
        csrng_first = self._csrng_dbg_en()
        self._check_port_rst(ports_held, self._port_sample())

        for k, (rst, sec_dis, feat, ports) in enumerate(held + [release]):
            phase = "release" if k == len(held) else f"held edge {k}"
            assert rst == int(k == len(held)), f"test bug: {label} {phase} rst_ni={rst}"
            decode = dbg_disable_expected(feat)
            assert sec_dis == 1 and any(decode[n] == 0 for n in _GATED_DBG), (
                f"{label} WINDOW-CLOSED: {phase} sec_dis={sec_dis} feat=0x{feat:016x} "
                f"decode={_dbg_word(decode)}: the decode opens no gated path, so the "
                "reset level is not distinguishable from it"
            )
            assert ports == reset_level, (
                f"{label} FAIL: {phase} rst_ni={rst} dbg_disable={_dbg_word(ports)} "
                f"want {_dbg_word(reset_level)} (decode would give {_dbg_word(decode)}) "
                f"(fields {','.join(DBG_DISABLE_FIELDS)})"
            )
        decode = dbg_disable_expected(release[2])
        assert first[0] == 1 and first[3] == decode, (
            f"{label} FAIL: first clk_i edge after the release rst_ni={first[0]} "
            f"dbg_disable={_dbg_word(first[3])} want the decode {_dbg_word(decode)} of "
            f"feat=0x{release[2]:016x} (fields {','.join(DBG_DISABLE_FIELDS)})"
        )
        self.logger.info(
            "%s PASS: sec_dis=1 feat=0x%016x decode=%s; rst_ni low for %d edges and at "
            "the release dbg_disable=%s; first clk_i edge after the release dbg_disable=%s "
            "(fields %s)",
            label,
            release[2],
            _dbg_word(decode),
            len(held),
            _dbg_word(reset_level),
            _dbg_word(first[3]),
            ",".join(DBG_DISABLE_FIELDS),
        )
        moved = [(k, *r) for k, r in enumerate(resets) if r != (0, 0)]
        assert not moved, (
            f"CHK-RETAIN-RESET FAIL: (sample, sep_cpu_reset_n_o, dbg_sep_reset_n_o)={moved[0]} "
            f"is the first of {len(moved)} samples with a reset released while rst_ni is low "
            f"(samples 0 to {len(held) - 1}) or at its release (sample {len(held)}), want 0/0"
        )
        self.logger.info(
            "CHK-RETAIN-RESET PASS: sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0 on %d clk_i edges "
            "with rst_ni low and at its release",
            len(held),
        )
        self._check_csrng_dbg_en_rst(csrng_held, csrng_first)

    def _check_dbg_disable_latency(self, rows: list) -> None:
        """CHK-DBG-DISABLE-LATENCY: each ``dbg_disable`` port follows the decode one clk_i later.

        lifecycle_controller.adoc (Debug and Test Port Path Gating): each bit
        leaves ``sep_lifecycle_ctrl`` from one flop on ``clk_i``.
        ``lcc_feat_ctrl_probe_o`` is the feature control the decode reads. So the
        ports sampled on an edge equal ``dbg_disable_expected`` of the feature
        control sampled on the edge before. On the edge where the SEC_DIS match
        changes feature control the ports still show the old decode, and one edge
        later they show the new one. At least one edge in ``rows`` must change a
        gated bit of the decode, or the window does not grade the latency.
        """
        label = "CHK-DBG-DISABLE-LATENCY"
        changes = []
        for k in range(1, len(rows)):
            _rst, sec_prev, feat_prev, _p = rows[k - 1]
            _rst, sec_now, feat_now, ports = rows[k]
            want = dbg_disable_expected(feat_prev)
            assert ports == want, (
                f"{label} FAIL: edge {k} dbg_disable={_dbg_word(ports)} want "
                f"{_dbg_word(want)}, the decode of feat=0x{feat_prev:016x} on the edge "
                f"before (feat now 0x{feat_now:016x}, sec_dis {sec_prev}->{sec_now}) "
                f"(fields {','.join(DBG_DISABLE_FIELDS)})"
            )
            if dbg_disable_expected(feat_now) != want:
                changes.append(k)
        graded = [n for n in changes if n + 1 < len(rows)]
        assert graded, (
            f"{label} WINDOW-CLOSED: {len(rows)} edges, decode changes at {changes}: no "
            "edge with the edge after it in the trace changes the decode"
        )
        for n in graded:
            self.logger.info(
                "%s PASS: edge %d sec_dis %d->%d feat 0x%016x->0x%016x: dbg_disable=%s on "
                "that edge (old decode), %s one edge later (new decode) (fields %s)",
                label,
                n,
                rows[n - 1][1],
                rows[n][1],
                rows[n - 1][2],
                rows[n][2],
                _dbg_word(rows[n][3]),
                _dbg_word(rows[n + 1][3]),
                ",".join(DBG_DISABLE_FIELDS),
            )

    def _check_reset_over_match(self, rows: list) -> None:
        """CHK-SENSE-GATED-RESET on the edges around the match itself.

        security_disable.adoc: "A match does not release the SEP reset, which stays
        held until fuse sensing completes". ``rows`` starts before the zero token,
        so the edge where ``sec_dis`` rises and the status reads that follow it are
        in the trace. Both reset probes read 0 on every edge. A trace without
        exactly one ``sec_dis`` rise, or with sense done, does not grade the match.
        """
        label = "CHK-SENSE-GATED-RESET"
        sec_dis = [dbg[1] for dbg, *_ in rows]
        rises = [k for k in range(1, len(rows)) if (sec_dis[k - 1], sec_dis[k]) == (0, 1)]
        done = sum(row[3] for row in rows)
        assert len(rises) == 1 and done == 0, (
            f"{label} WINDOW-CLOSED: {len(rows)} edges, sec_dis rises at {rises} want one, "
            f"sense done on {done} edges want 0"
        )
        moved = [(k, cpu, fabric) for k, (_d, cpu, fabric, *_) in enumerate(rows) if cpu or fabric]
        assert not moved, (
            f"{label} FAIL: (edge, sep_cpu_reset_n_o, dbg_sep_reset_n_o)={moved[0]} is the first "
            f"of {len(moved)} edges with a reset released, sec_dis rises at edge {rises[0]}, want "
            "0/0 on every edge -- the match released the reset"
        )
        self.logger.info(
            "%s PASS: sep_cpu_reset_n_o=0 dbg_sep_reset_n_o=0 on every one of %d clk_i edges "
            "around the match, sec_dis rises at edge %d, sense_done=0",
            label,
            len(rows),
            rises[0],
        )

    async def _healthy_sense_cycles(self) -> int:
        """Pulse ``rst_ni`` with SEC_DIS inactive and count cycles to sense-done."""
        dut = cocotb.top
        await self._pulse_rst()
        for cycle in range(_MAX_SENSE_CYCLES):
            await RisingEdge(dut.clk_i)
            if self.rd(dut.sep_fuse_sense_done_o):
                break
        else:
            raise AssertionError(
                "CHK-SENSE-CONTROL FAIL: sep_fuse_sense_done_o never asserted "
                f"within {_MAX_SENSE_CYCLES} cycles after rst_ni release with sec_dis=0"
            )
        # Runs the post-sense shadow compare against the staged image.
        await self.wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)
        self.cfg.reset_done.set()
        return cycle

    def _check_override_tm0(self, feat_reg: int) -> None:
        """Sample the strap, the probe and ``secure_tm_o`` at the CHK-OVERRIDE read.

        hw/sys/sep/doc/lifecycle_controller.adoc (Overrides and Final Gates):
        "when SEC_DIS = 1, feat_ctrl is forced to all-1s -- every feature
        enabled, regardless of the LC state, the DIS vectors, or the sigint
        result", and "SECURE_TM is *not* a term in feat_ctrl_o".
        hw/sys/sep/doc/security_disable.adoc: "SECURE_TM is not a term in the
        feature-control computation, so SEC_DIS neither qualifies nor overrides
        it." hw/sys/sep/doc/test_mode.adoc: "SECURE_TM does not qualify those
        bits." So with the strap at 0 every feature bit is still 1. The
        test_mode.adoc sampling table loads the strap at fuse-sense completion,
        so after the full sense with the strap at 0, ``secure_tm_o`` is 0.
        """
        label = "CHK-OVERRIDE-TM0"
        dut = cocotb.top
        strap = self.rd_known(dut.test_en_strap_i) & 0x1
        if strap != 0:
            raise AssertionError(
                f"CHK-HOOK FAIL: {label} test_en_strap_i={strap} want 0 -- the "
                "strap-0 cell is not in place, so the check does not grade it"
            )
        sec_dis = self.rd_known(dut.lcc_security_disable_probe_o) & 0x1
        probe = self.rd_known(dut.lcc_feat_ctrl_probe_o)
        stm = self.rd_known(dut.secure_tm_o) & 0x1
        want = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, secure_tm=0, sec_dis=1)
        assert want == M64, f"{label} FAIL: override golden 0x{want:016x} is not all ones"
        assert sec_dis == 1 and feat_reg == want and probe == want and stm == 0, (
            f"{label} FAIL: strap=0 sec_dis={sec_dis} want 1 "
            f"FEAT_CTRL=0x{feat_reg:016x} probe=0x{probe:016x} want 0x{want:016x}, "
            f"secure_tm_o={stm} want 0"
        )
        self.logger.info(
            "%s PASS: %s strap=0 sec_dis=1 secure_tm_o=0 FEAT_CTRL=0x%016x "
            "probe=0x%016x exp=0x%016x",
            label,
            lc_state_name(LC_PROD),
            feat_reg,
            probe,
            want,
        )

    async def _jtag_token_live(self, when: str) -> int:
        """CTRL-SECDIS-JTAG-LIVE: the JTAG port reaches the token block in the retained window.

        otp_fuse_controller.adoc, Shadow Register and JTAG Access Control: in
        every LC_STATE the JTAG port reaches the eFuse MMR token block, and the
        match-status registers are part of it. security_disable.adoc, Reset
        Persistence: the token state is retained across reset, so the
        ``SEC_DISABLE_TOKEN_MATCH`` status still reads MATCH. A read that answers
        OKAY with that code, before and after the denied accesses, shows that the
        port is alive and that the filter, not a dead port, refuses the shadow
        map. CHK-DROP, later over the same port, changes the code to MISMATCH.
        """
        label = "CTRL-SECDIS-JTAG-LIVE"
        addr = _MATCH_ADDR[TOKEN_SEC_DISABLE]
        self._require_sense_open(label, sec_dis=1)
        resp, raw = await self.jtag_axil_op(write=False, addr=addr)
        self._require_sense_open(label, sec_dis=1)
        code = (raw & _STATUS_MASK) >> _STATUS_LSB
        msg = (
            f"{when} sec_dis=1 sense_done=0 JTAG rd SEC_DISABLE_TOKEN_MATCH @0x{addr:08x} "
            f"resp={resp} rdata=0x{raw & _M32:08x} code=0x{code:02x}"
        )
        assert resp == RESP_OKAY and code == TOKEN_MATCH, (
            f"{label} FAIL: {msg}, want resp={RESP_OKAY} code=0x{TOKEN_MATCH:02x} (MATCH)"
        )
        self.logger.info("%s PASS: %s", label, msg)
        return code

    async def _jtag_read_denied(self, addr: int, what: str) -> None:
        """CHK-SECDIS-JTAG-RD-DENY: a JTAG read of a shadow word in the retained window.

        otp_fuse_controller.adoc, Shadow Register and JTAG Access Control: in
        every LC_STATE except TEST_DEV and RMA_CHIPLET the JTAG port reaches only
        the token block, and every other access completes with SLVERR and read
        data ``0xBADCAB1E``. The held ``LC_STATE`` is INVALID 4'b1111
        (lifecycle_controller.adoc), which is neither allowed state.
        """
        label = "CHK-SECDIS-JTAG-RD-DENY"
        self._require_sense_open(label, sec_dis=1)
        resp, raw = await self.jtag_axil_op(write=False, addr=addr)
        self._require_sense_open(label, sec_dis=1)
        msg = f"sec_dis=1 sense_done=0 JTAG rd {what} @0x{addr:08x} resp={resp} rdata=0x{raw & _M32:08x}"
        assert resp == RESP_SLVERR and raw & _M32 == DENY_DATA_MARKER, (
            f"{label} FAIL: {msg}, want resp={RESP_SLVERR} (SLVERR) rdata=0x{DENY_DATA_MARKER:08x}"
        )
        self.logger.info("%s PASS: %s", label, msg)

    async def _watch_quiet(self, cycles: int) -> _BusChangeWatch:
        """Watch the debug bus for ``cycles`` with no eFuse access; the result is logged."""
        self._require_sense_open("CTRL-SECDIS-SHADOW-WR", sec_dis=1)
        dut = cocotb.top
        watch = _BusChangeWatch(dut.ext_debug_bus_o, dut.clk_i).start()
        await ClockCycles(dut.clk_i, cycles)
        await watch.stop()
        self._require_sense_open("CTRL-SECDIS-SHADOW-WR", sec_dis=1)
        return watch

    async def _check_jtag_writes_under_sec_dis(self) -> None:
        """JTAG shadow accesses in the retained SEC_DIS window, and the debug bus around them.

        Golden (hw/sys/sep/doc, no RTL):

        * security_disable.adoc, Reset Persistence: after the reset with the
          match kept, "Fuse sensing then does not start, every shadow register
          keeps its reset value".
        * otp_fuse_controller.adoc, Shadow Register and JTAG Access Control: in
          every LC_STATE except TEST_DEV and RMA_CHIPLET the JTAG port reaches
          only the eFuse MMR token block, and every other JTAG access completes
          with SLVERR and read data ``0xBADCAB1E``. The held ``LC_STATE`` is
          INVALID 4'b1111 (lifecycle_controller.adoc), so JTAG reaches only the
          token block in this window.
        * LC_STATE: "LC_STATE bits can only be set" and an INVALID encoding is
          "permanent" (lifecycle_controller.adoc), and raw 4'b1111 has no bit
          left to set; sep_efuse_map.rdl gives the ``lc_state`` reset 0x0f.

        CTRL-SECDIS-JTAG-LIVE, before the first and after the last shadow access:
        a JTAG read of ``SEC_DISABLE_TOKEN_MATCH`` answers OKAY with the retained
        MATCH code, so the port is alive and the token block reachable.
        CHK-SECDIS-JTAG-RD-DENY: each JTAG read of ``REQUIRED_SIGNERS`` and
        ``LC_STATE``, before and after the writes, answers SLVERR with
        ``0xBADCAB1E``.

        CHK-SECDIS-JTAG-WR-DENY: the JTAG write that sets one more
        ``required_co_signers`` bit answers SLVERR, and a frontdoor read in an
        IC_RESET override release after the window answers OKAY with the RDL
        reset word. CTRL-SECDIS-FD-WR-LIVE: in the same release a frontdoor
        write of that word reads back the written word, so that read path shows
        a write that lands. CHK-SECDIS-LC-WR: the JTAG write of PROD to the
        INVALID ``LC_STATE`` word answers SLVERR, and the frontdoor read answers
        OKAY with the RDL reset word 0x0000000f.

        CTRL-SECDIS-SHADOW-WR: SEC_DIS stays 1 and sense stays stopped around
        the debug-bus watch and both JTAG writes. SEP lane 15 of
        ``ext_debug_bus_o``, bits [255:240], carries the eFuse controller flags
        and FSM codes (hw/sys/smc/doc/dfd.adoc:175-176, :203), but no text
        states the meaning of a flag bit or the value of an FSM code, so
        INFO-SECDIS-DBG-BUS logs the bits that change while the two JTAG writes
        run and in a quiet window before them and one after them, without a
        verdict. The frontdoor write keeps its new bit until the rst_ni pulse
        ahead of the next full sense, which reloads every shadow from the staged
        image before any later check reads it.
        """
        dut = cocotb.top
        rs_addr = SepEfuseImage.field("REQUIRED_SIGNERS").shadow_addr
        lc_addr = SepEfuseImage.field("LC_STATE").shadow_addr
        _width, rs_fields = register_fields(rs_addr)
        rs_field = next(f for f in rs_fields if f.name == "required_co_signers")
        # rs_reset | (1 << rs_bit) sets the bit under plain read-write and under
        # write-1-to-set; any other write modifier makes the control meaningless.
        assert (
            rs_field.access == "read-write"
            and rs_field.write_modifier in (None, "oneToSet")
            and rs_field.reset is not None
        ), (
            "test bug: REQUIRED_SIGNERS.required_co_signers is not plain read-write or "
            "write-1-to-set with a reset in the RDL"
        )
        rs_reset = word_reset(rs_addr)
        free = rs_field.mask & ~rs_reset & _M32
        assert free, "test bug: REQUIRED_SIGNERS word 0 has no 0 bit at its RDL reset"
        rs_bit = (free & -free).bit_length() - 1
        lc_invalid = lc_encode(_WITHHELD_LC)
        lc_new = lc_encode(LC_PROD)
        assert is_invalid_lc(_WITHHELD_LC) and lc_new != lc_invalid
        lc_reset = word_reset(lc_addr) & _M32
        assert lc_reset & LC_FIELD_MASK == lc_invalid, (
            f"test bug: LC_STATE RDL reset 0x{lc_reset:08x} is not INVALID 0x{lc_invalid:02x}"
        )
        assert DENY_DATA_MARKER not in (rs_reset, lc_reset), (
            "test bug: a shadow reset word equals the deny marker, so a denied read "
            "and a read that reaches the word give the same data"
        )
        rs_wdata = rs_reset | (1 << rs_bit)
        lc_wdata = (lc_reset & ~LC_FIELD_MASK & _M32) | lc_new

        await self._jtag_token_live("pre")
        await self._jtag_read_denied(rs_addr, "REQUIRED_SIGNERS")
        await self._jtag_read_denied(lc_addr, "lc_state")

        # The JTAG reads above are the last eFuse accesses before the
        # first quiet window.
        await ClockCycles(dut.clk_i, _DBG_SETTLE_CYCLES)
        pre_quiet = await self._watch_quiet(_DBG_QUIET_CYCLES)

        self._require_sense_open("CTRL-SECDIS-SHADOW-WR", sec_dis=1)
        event = _BusChangeWatch(dut.ext_debug_bus_o, dut.clk_i).start()
        rs_resp, _ = await self.jtag_axil_op(write=True, addr=rs_addr, wdata=rs_wdata)
        lc_resp, _ = await self.jtag_axil_op(write=True, addr=lc_addr, wdata=lc_wdata)
        await ClockCycles(dut.clk_i, _DBG_SETTLE_CYCLES)
        await event.stop()
        self._require_sense_open("CTRL-SECDIS-SHADOW-WR", sec_dis=1)
        self.logger.info(
            "CTRL-SECDIS-SHADOW-WR PASS: sec_dis=1 sense_done=0 around the debug-bus watch "
            "and both JTAG writes"
        )

        post_quiet = await self._watch_quiet(max(_DBG_QUIET_CYCLES, 2 * event.edges))

        await self._jtag_read_denied(rs_addr, "REQUIRED_SIGNERS")
        await self._jtag_read_denied(lc_addr, "lc_state")
        await self._jtag_token_live("post")

        for label, what, addr, wdata, resp in (
            ("CHK-SECDIS-JTAG-WR-DENY", "REQUIRED_SIGNERS", rs_addr, rs_wdata, rs_resp),
            ("CHK-SECDIS-LC-WR", "LC_STATE", lc_addr, lc_wdata, lc_resp),
        ):
            assert resp == RESP_SLVERR, (
                f"{label} FAIL: sec_dis=1 sense_done=0 JTAG wr {what} @0x{addr:08x} "
                f"wdata=0x{wdata:08x} resp={resp}, want {RESP_SLVERR} (SLVERR)"
            )

        fd = SepEfuseFd(self)

        async def frontdoor() -> tuple:
            self._require_sense_open("CHK-SECDIS-JTAG-WR-DENY", sec_dis=1)
            rs = await fd.rd_graded_by_data(rs_addr)
            lc = await fd.rd_graded_by_data(lc_addr)
            ctl_resp = await fd.wr_graded_by_readback(rs_addr, rs_wdata)
            ctl = await fd.rd_graded_by_data(rs_addr)
            self._require_sense_open("CTRL-SECDIS-FD-WR-LIVE", sec_dis=1)
            return rs, lc, ctl_resp, ctl

        (
            (rs_rb_resp, rs_rb),
            (lc_rb_resp, lc_rb),
            ctl_resp,
            (ctl_rb_resp, ctl_rb),
        ) = await self._released("CHK-SECDIS-JTAG-WR-DENY", frontdoor())

        msg = (
            f"sec_dis=1 sense_done=0 frontdoor wr REQUIRED_SIGNERS @0x{rs_addr:08x} "
            f"wdata=0x{rs_wdata:08x} resp={ctl_resp}, rb_resp={ctl_rb_resp} rb=0x{ctl_rb:08x}"
        )
        assert ctl_rb_resp == RESP_OKAY and ctl_rb == rs_wdata, (
            f"CTRL-SECDIS-FD-WR-LIVE FAIL: {msg}, want rb_resp={RESP_OKAY} rb=wdata -- the "
            "frontdoor read cannot show a JTAG write that lands"
        )
        self.logger.info("CTRL-SECDIS-FD-WR-LIVE PASS: %s", msg)

        for label, what, addr, wdata, resp, rb_resp, rb, want in (
            (
                "CHK-SECDIS-JTAG-WR-DENY",
                "REQUIRED_SIGNERS",
                rs_addr,
                rs_wdata,
                rs_resp,
                rs_rb_resp,
                rs_rb,
                rs_reset,
            ),
            (
                "CHK-SECDIS-LC-WR",
                "LC_STATE",
                lc_addr,
                lc_wdata,
                lc_resp,
                lc_rb_resp,
                lc_rb,
                lc_reset,
            ),
        ):
            msg = (
                f"sec_dis=1 sense_done=0 JTAG wr {what} @0x{addr:08x} wdata=0x{wdata:08x} "
                f"resp={resp}; frontdoor rd resp={rb_resp} rdata=0x{rb:08x} want=0x{want:08x}"
            )
            assert rb_resp == RESP_OKAY and rb == want, (
                f"{label} FAIL: {msg}: the JTAG write changed the word or the frontdoor "
                f"read did not answer {RESP_OKAY} (OKAY)"
            )
            self.logger.info("%s PASS: %s", label, msg)

        self.logger.info(
            "INFO-SECDIS-DBG-BUS: event edges=%d changed_bits=%d mask=0x%x; "
            "quiet pre edges=%d mask=0x%x, post edges=%d mask=0x%x",
            event.edges,
            bin(event.changed).count("1"),
            event.changed,
            pre_quiet.edges,
            pre_quiet.changed,
            post_quiet.edges,
            post_quiet.changed,
        )

    async def run_scenario(self) -> None:
        image = self.select_efuse_image(
            lc_raw=LC_PROD,
            fixed={
                "SIP_DIS": _SIP_DIS,
                "SYS_DIS": _SYS_DIS,
                "LOCKS": _SIP_UID_READ_LOCK | _SYS_UID_WRITE_LOCK,
            },
        )
        # A read-locked word staged as the deny marker would read the same with
        # the lock in force and with the lock bypassed.
        sip_uid0 = field_word("SIP_UID")
        if image.words[sip_uid0] == DENY_DATA_MARKER:
            image.words[sip_uid0] ^= 1
        self.write_efuse_image(image)

        zero_digest = token_digest(_MATCH_TOKEN)
        assert zero_digest == _TB_SEC_DIS_DIGEST, (
            "test bug: SHA-256(0)="
            f"0x{zero_digest:064x} want TB digest 0x{_TB_SEC_DIS_DIGEST:064x} "
            "-- the match token and the tb_top bind constant disagree "
            "(DV consistency, not a DUT checker)"
        )

        closed = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=0)
        opened = feat_ctrl_expected(LC_PROD, _SIP_DIS, _SYS_DIS, demote_1=0, sec_dis=1)
        assert closed != opened, "CHK-OVERRIDE FAIL: fail-closed and override goldens are identical"

        self._gates: dict[str, tuple[dict[str, int], int]] = {}
        self._port_fails: list[str] = []
        open_graded_window(_TEST, self.logger)
        first = cocotb.start_soon(self._first_clock_port())
        await self.release_no_cpu_reset()
        self._check_presense_port(*(await first))
        await self._check_override_alone()
        self._require_sense_open("CHK-DBG-DISABLE", sec_dis=0)
        self._read_gates("presense", feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=0))
        # Until sense completes the core is held in reset, so the OTP JTAG port is
        # the master that presents the token, and every frontdoor access while
        # sense stays stopped runs inside an override release (_released).
        # The token words have no reset, and simulation reads unwritten words as
        # 0, so the zero token matches even if its word writes are dropped. A
        # marker token first puts a nonzero value in every word, and both tokens
        # are read back at the token registers.
        marker = await self._present_jtag(_MARKER_TOKEN, "CTRL-SECDIS-ZERO-LANDS")
        marker_sec_dis = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        assert marker.match_code == TOKEN_MISMATCH and marker_sec_dis == 0, (
            f"CTRL-SECDIS-ZERO-LANDS FAIL: marker token code=0x{(marker.match_code or 0):02x} "
            f"want MISMATCH 0x{TOKEN_MISMATCH:02x}, sec_dis={marker_sec_dis} want 0"
        )
        marker_words = self._token_words_held("marker", _M32)
        self._require_sense_open("CTRL-SECDIS-ZERO-LANDS", sec_dis=0)
        trace = _EdgeTrace(self._match_sample, cocotb.top.clk_i).start()
        pre = await self._present_jtag(_MATCH_TOKEN, "CHK-SENSE-GATED-RESET")
        assert pre.match_code == TOKEN_MATCH, (
            f"CTRL-SECDIS-ZERO-LANDS FAIL: zero token code=0x{(pre.match_code or 0):02x} "
            f"want MATCH 0x{TOKEN_MATCH:02x} before sense-done"
        )
        zero_words = self._token_words_held("zero", 0)
        self.logger.info(
            "CTRL-SECDIS-ZERO-LANDS PASS: marker token code=0x%02x sec_dis=0 "
            "words_0xffffffff=%d/%d, then zero token code=0x%02x words_0x00000000=%d/%d: "
            "the zero words replaced the marker words",
            marker.match_code,
            marker_words,
            _TOKEN_WORDS,
            pre.match_code,
            zero_words,
            _TOKEN_WORDS,
        )
        await self._check_reset_stays_sense_gated(feat_label="CHK-FEAT-PRESENSE")
        await trace.stop()
        self._check_reset_over_match(trace.rows)
        self._check_dbg_disable_latency([dbg for dbg, *_ in trace.rows])
        self._check_port_latency([row[4] for row in trace.rows])
        await ClockCycles(cocotb.top.clk_i, _GATE_SETTLE_CYCLES)
        self._require_sense_open("CHK-DBG-DISABLE", sec_dis=1)
        self._read_gates("sec_dis", feat_ctrl_expected(_WITHHELD_LC, 0, 0, sec_dis=1))
        close_graded_window(self.logger)
        # Control window of CHK-FEAT-PRESENSE: the override releases both resets and a
        # frontdoor read shows the same open feature control.
        await self._released("CHK-FEAT-PRESENSE", self._check_window_feat(1, "CHK-FEAT-PRESENSE"))
        await self._graded(self._check_override_after_match("CHK-OVR-AFTER"), OVR_PASS_ALONE_OPEN)
        lc_pre_reset = await self._released("CHK-MAP-OPEN", self._read_shadow_map("CHK-MAP-OPEN"))
        await self._check_sense_stuck("CHK-SENSE-STUCK")

        # Recovery flow: reset with the token kept.
        await self._pulse_rst_dbg_disable()
        await self._check_reset_stays_sense_gated("CHK-RETAIN-RESET")
        await self._released("CHK-RETAIN-FEAT", self._check_window_feat(1, "CHK-RETAIN-FEAT"))
        lc_post_reset = await self._released(
            "CHK-RETAIN-MAP-OPEN", self._read_shadow_map("CHK-RETAIN-MAP-OPEN")
        )
        self._check_lc_reset_after_pulse(lc_pre_reset, lc_post_reset)
        await self._check_jtag_writes_under_sec_dis()
        await self._check_override_after_match("CHK-RETAIN-OVR")
        await self._check_sense_stuck("CHK-RETAIN-STUCK")

        drop = await self._present_jtag(_MISMATCH_TOKEN, "CHK-DROP")
        observed = int(cocotb.top.lcc_security_disable_probe_o.value) & 0x1
        assert drop.match_code == TOKEN_MISMATCH and observed == 0, (
            f"CHK-DROP FAIL: token=1 code=0x{(drop.match_code or 0):02x} "
            f"want MISMATCH 0x{TOKEN_MISMATCH:02x}, sec_dis={observed} want 0"
        )
        self.logger.info(
            "CHK-DROP PASS: SEC_DISABLE_TOKEN_MATCH=0x%02x sec_dis=0 (sense_done=%d)",
            drop.match_code,
            self.rd_known(cocotb.top.sep_fuse_sense_done_o),
        )

        healthy = await self._healthy_sense_cycles()
        assert healthy < _STUCK_CYCLES, (
            f"CHK-SENSE-CONTROL FAIL: a healthy sense took {healthy} cycles, not fewer "
            f"than the {_STUCK_CYCLES}-cycle stuck windows, so those windows prove nothing"
        )
        cpu_rst = self.rd_known(cocotb.top.sep_cpu_reset_n_o)
        fabric_rst = self.rd_known(cocotb.top.dbg_sep_reset_n_o)
        assert cpu_rst == 1 and fabric_rst == 1, (
            f"CHK-SENSE-CONTROL FAIL: after sense-done "
            f"sep_cpu_reset_n_o={cpu_rst} dbg_sep_reset_n_o={fabric_rst}, want 1/1 "
            "-- the pre-sense low check has no live high control without this"
        )
        # _healthy_sense_cycles raises unless the backdoor compare of every staged
        # word against the sensed shadow finds no mismatch.
        self.logger.info(
            "CHK-SENSE-CONTROL PASS: healthy sense done %d cycles after rst_ni release "
            "(< %d-cycle stuck windows); shadow_vs_staged words=%d mismatches=0; "
            "sep_cpu_reset_n_o=%d dbg_sep_reset_n_o=%d",
            healthy,
            _STUCK_CYCLES,
            len(self._efuse_compare_image.words),
            cpu_rst,
            fabric_rst,
        )

        # CHK-DROP left a Mismatch result, which a retained digest gives again after
        # the reset, so the code alone does not show that this go ran.
        mm = await self._present(_MISMATCH_TOKEN)
        assert mm.match_code == TOKEN_MISMATCH and mm.idle_reads >= 1, (
            f"CHK-MISMATCH FAIL: token=1 code=0x{(mm.match_code or 0):02x} "
            f"want MISMATCH 0x{TOKEN_MISMATCH:02x}, idle_reads={mm.idle_reads} want >= 1 "
            "(no Idle read after the go: the code can be the result of the earlier go)"
        )
        self.logger.info(
            "CHK-MISMATCH PASS: SEC_DISABLE_TOKEN_MATCH=0x%02x after token=1, idle_reads=%d",
            mm.match_code,
            mm.idle_reads,
        )
        self._keep_gates("closed", await self._check_feat(0, "CHK-NO-OVERRIDE"))
        await self._check_lock_live()

        await self._graded(self._match_override_tm0(), OVR_PASS_STM0)
        await self._locked_access_under_sec_dis()
        self._check_fuse_dft_class()
        await self._deactivate_restore()
        assert not self._port_fails, "; ".join(self._port_fails)

    async def _graded(self, step: Awaitable[None], bit: int) -> None:
        """Run ``step`` inside the owner window; raise pass label ``bit`` only after it passes.

        A FAIL raises before the label, and the finally clause closes the
        window, which drops the pending event.
        """
        set_override_pass(0, self.logger)
        open_graded_window(_TEST, self.logger)
        try:
            await step
            set_override_pass(bit, self.logger)
            await ClockCycles(cocotb.top.clk_i, 2)
            set_override_pass(0, self.logger)
        finally:
            close_graded_window(self.logger)

    async def _match_override_tm0(self) -> None:
        """CHK-MATCH, CHK-OVERRIDE and CHK-OVERRIDE-TM0 on the sensed PROD image."""
        hit = await self._present(_MATCH_TOKEN)
        assert hit.match_code == TOKEN_MATCH, (
            f"CHK-MATCH FAIL: zero token code=0x{(hit.match_code or 0):02x} "
            f"want MATCH 0x{TOKEN_MATCH:02x}"
        )
        self.logger.info(
            "CHK-MATCH PASS: SEC_DISABLE_TOKEN_MATCH=0x%02x after all-zero token", hit.match_code
        )
        feat_open = await self._check_feat(1, "CHK-OVERRIDE")
        self._keep_gates("open", feat_open)
        self._check_override_tm0(feat_open)

    async def _deactivate_restore(self) -> None:
        """CHK-DEACTIVATE and CHK-RESTORE: a mismatch closes FEAT_CTRL again."""
        deact = await self._present(_MISMATCH_TOKEN)
        assert deact.match_code == TOKEN_MISMATCH, (
            f"CHK-DEACTIVATE FAIL: token=1 code=0x{(deact.match_code or 0):02x} "
            f"want MISMATCH 0x{TOKEN_MISMATCH:02x}"
        )
        self.logger.info(
            "CHK-DEACTIVATE PASS: SEC_DISABLE_TOKEN_MATCH=0x%02x after token=1", deact.match_code
        )
        await self._check_feat(0, "CHK-RESTORE")

    def _lock_state(self, mask: int) -> tuple[int, int]:
        """(``lcc_security_disable_probe_o``, LOCKS bit ``mask`` at ``efuse_shadow_probe_o``)."""
        off = (mask.bit_length() - 1) // 32
        locks = shadow_word(self, field_word("LOCKS") + off)
        sec_dis = self.rd_known(cocotb.top.lcc_security_disable_probe_o) & 0x1
        return sec_dis, int(locks & (mask >> (32 * off)) != 0)

    @staticmethod
    def _write_data(staged: int) -> int:
        """A write value that differs from ``staged``, from 0 and from the deny marker."""
        wdata = staged ^ _M32
        if wdata in (0, DENY_DATA_MARKER):
            wdata ^= 1
        return wdata

    async def _irq_rises(self, access: Awaitable[tuple]) -> tuple[tuple, int]:
        """Run ``access``; return its result and the rises of the locked-field
        interrupt (PIC source 34) from the clock before it to ``_WR_SETTLE`` clocks after.

        otp_fuse_controller.adoc, section Shadow Register and JTAG Access Control: a lock-refused access pulses source 34; the
        APB decode-error answer, which has the same SLVERR and ``0xBADCAB1E``, does not.
        """
        watch = SepBitWatch(
            cocotb.top.sep_internal_interrupts_probe_o,
            {"locked": IRQ_LOCKED_FIELD},
            name="pic_locked_field",
        ).start()
        await RisingEdge(cocotb.top.clk_i)
        mark = watch.mark()
        result = await access
        await ClockCycles(cocotb.top.clk_i, _WR_SETTLE)
        rises = watch.rises_since(mark)
        await watch.stop()
        return result, rises

    def _staged_word(self, name: str) -> int:
        """Word 0 of field ``name`` as the staged image senses it."""
        return self._efuse_compare_image.shadow_word(field_word(name)) & _M32

    async def _locked_read(self) -> tuple[int, str, int, int, int, int]:
        """Frontdoor read of ``SIP_UID`` word 0.

        Returns (address, response name, data, probe word before, probe word
        ``_WR_SETTLE`` clocks after the R, source 34 rises).
        """
        addr = shadow_addr("SIP_UID")
        idx = field_word("SIP_UID")
        before = shadow_word(self, idx)
        (resp, rdata), rises = await self._irq_rises(self._read_back(addr))
        return addr, resp, rdata, before, shadow_word(self, idx), rises

    async def _locked_write(self) -> tuple[int, int, str, int, int, int]:
        """Frontdoor write of ``SYS_UID`` word 0 with ``_write_data`` of its probe word.

        Returns (address, write data, response name, probe word before, probe word
        ``_WR_SETTLE`` clocks after the B, source 34 rises).
        """
        addr = shadow_addr("SYS_UID")
        idx = field_word("SYS_UID")
        before = shadow_word(self, idx)
        wdata = self._write_data(before)
        resp, rises = await self._irq_rises(SepEfuseFd(self).wr_graded_by_readback(addr, wdata))
        return addr, wdata, resp_name(resp), before, shadow_word(self, idx), rises

    async def _read_back(self, addr: int) -> tuple[str, int]:
        """Frontdoor read of ``addr``: (response name, data)."""
        seq = await SepEfuseFd(self).access(
            SepAxiOp.READ, addr, ungraded_read=True, allow_timeout=True
        )
        return ("TIMEOUT" if seq.timed_out else resp_name(seq.resp_code)), seq.rdata & _M32

    async def _check_lock_live(self) -> None:
        """CTRL-SECDIS-LOCK-LIVE: with SEC_DIS 0 the two staged locks are in force.

        otp_fuse_controller.adoc, Shadow Register and JTAG Access Control: a read
        of a read-locked shadow completes with SLVERR and read data ``0xBADCAB1E``,
        a write to a write-locked shadow completes with SLVERR, and each leaves the
        shadow unchanged and pulses the locked-field interrupt (PIC source 34) once,
        which an APB decode error does not. ``SYS_UID`` is not read-locked, so its
        read-back answers OKAY with the stored word. These are the controls of the
        same two accesses under SEC_DIS. ``staged`` is the word of the staged image;
        the probe word before the access must equal it, so a shadow that lost the
        word fails.
        """
        label = "CTRL-SECDIS-LOCK-LIVE"
        staged = self._staged_word("SIP_UID")
        sec_dis, lock = self._lock_state(_SIP_UID_READ_LOCK)
        addr, resp, rdata, before, after, rises = await self._locked_read()
        msg = (
            f"acc=rd sec_dis={sec_dis} lock={lock} addr=0x{addr:08x} resp={resp} "
            f"rdata=0x{rdata:08x} staged=0x{staged:08x} probe_before=0x{before:08x} "
            f"probe_after=0x{after:08x} src34_rises={rises}"
        )
        assert (
            sec_dis == 0
            and lock == 1
            and resp == resp_name(RESP_SLVERR)
            and rdata == DENY_DATA_MARKER
            and before == staged
            and after == before
            and rises == 1
        ), (
            f"{label} FAIL: {msg}; want sec_dis=0 lock=1 resp=SLVERR "
            f"rdata=0x{DENY_DATA_MARKER:08x} probe_before=probe_after=staged src34_rises=1"
        )
        self.logger.info("%s PASS: %s", label, msg)

        staged = self._staged_word("SYS_UID")
        sec_dis, lock = self._lock_state(_SYS_UID_WRITE_LOCK)
        addr, wdata, resp, before, after, rises = await self._locked_write()
        rb_resp, rb = await self._read_back(addr)
        msg = (
            f"acc=wr sec_dis={sec_dis} lock={lock} addr=0x{addr:08x} wdata=0x{wdata:08x} "
            f"resp={resp} staged=0x{staged:08x} probe_before=0x{before:08x} "
            f"probe_after=0x{after:08x} src34_rises={rises} rb_resp={rb_resp} rb=0x{rb:08x}"
        )
        assert (
            sec_dis == 0
            and lock == 1
            and resp == resp_name(RESP_SLVERR)
            and before == staged
            and after == before
            and rises == 1
            and rb_resp == resp_name(RESP_OKAY)
            and rb == staged
        ), (
            f"{label} FAIL: {msg}; want sec_dis=0 lock=1 resp=SLVERR "
            "probe_before=probe_after=staged src34_rises=1 rb_resp=OKAY rb=staged"
        )
        self.logger.info("%s PASS: %s", label, msg)

    async def _locked_access_under_sec_dis(self) -> None:
        """The two locked accesses of CTRL-SECDIS-LOCK-LIVE with the SEC_DIS match held.

        CHK-SECDIS-LOCK-ACCESS: the field lock stays in force under SEC_DIS
        (hw/sys/sep/doc/otp_fuse_controller.adoc:117-120: a shadow write or read
        that a lock blocks completes with SLVERR and read data ``0xBADCAB1E``,
        leaves the shadow unchanged, and pulses PIC source 34). The ``SIP_UID``
        read answers SLVERR with ``0xBADCAB1E``, the probe word equals the word of
        the staged image before and after the access, and source 34 rises once
        (acc=rd); the ``SYS_UID`` write answers SLVERR, the probe word before and
        after it and the read-back equal the word of the staged image, and source
        34 rises once (acc=wr). Both legs are
        graded and one FAIL line lists every failing leg. CTRL-SECDIS-LOCK-RD-REACH and
        CTRL-SECDIS-LOCK-WR-REACH sample SEC_DIS 1 and the lock bit set right
        before and right after each access. CTRL-SECDIS-LOCK-WR-RB: the read-back
        of the written ``SYS_UID`` word answers OKAY (security_disable.adoc: a
        read of the shadow map over the SEP bus completes with OKAY; the field is
        not read-locked) with either the probe word before the write or the written word, and the
        shadow probe holds the same word.
        """
        label = "CTRL-SECDIS-LOCK-RD-REACH"
        pre = self._lock_state(_SIP_UID_READ_LOCK)
        addr, resp, rdata, before, after, rises = await self._locked_read()
        post = self._lock_state(_SIP_UID_READ_LOCK)
        msg = f"(sec_dis, lock) pre={pre} post={post}"
        assert pre == (1, 1) and post == (1, 1), f"{label} FAIL: {msg}; want (1, 1) at both"
        self.logger.info("%s PASS: %s", label, msg)
        want_resp = resp_name(RESP_SLVERR)
        staged = self._staged_word("SIP_UID")
        legs = {
            "rd": (
                f"addr=0x{addr:08x} resp={resp} rdata=0x{rdata:08x} staged=0x{staged:08x} "
                f"probe_before=0x{before:08x} probe_after=0x{after:08x} src34_rises={rises}",
                resp == want_resp
                and rdata == DENY_DATA_MARKER
                and before == staged
                and after == before
                and rises == 1,
            )
        }

        label = "CTRL-SECDIS-LOCK-WR-REACH"
        pre = self._lock_state(_SYS_UID_WRITE_LOCK)
        addr, wdata, resp, before, after, rises = await self._locked_write()
        post = self._lock_state(_SYS_UID_WRITE_LOCK)
        msg = f"(sec_dis, lock) pre={pre} post={post}"
        assert pre == (1, 1) and post == (1, 1), f"{label} FAIL: {msg}; want (1, 1) at both"
        self.logger.info("%s PASS: %s", label, msg)

        label = "CTRL-SECDIS-LOCK-WR-RB"
        rb_resp, rb = await self._read_back(addr)
        msg = (
            f"read-back @0x{addr:08x} resp={rb_resp} rb=0x{rb:08x} probe_after=0x{after:08x} "
            f"probe_before=0x{before:08x} wdata=0x{wdata:08x}"
        )
        assert rb_resp == resp_name(RESP_OKAY) and rb == after and rb in (before, wdata), (
            f"{label} FAIL: {msg}; want OKAY, rb=probe_after, rb in (probe_before, wdata)"
        )
        self.logger.info("%s PASS: %s", label, msg)
        staged = self._staged_word("SYS_UID")
        legs["wr"] = (
            f"addr=0x{addr:08x} wdata=0x{wdata:08x} resp={resp} staged=0x{staged:08x} "
            f"probe_before=0x{before:08x} probe_after=0x{after:08x} rb=0x{rb:08x} "
            f"landed={int(rb == wdata)} src34_rises={rises}",
            resp == want_resp
            and before == staged
            and after == before
            and rb == staged
            and rises == 1,
        )
        bad = [f"acc={acc} {msg}" for acc, (msg, ok) in legs.items() if not ok]
        assert not bad, (
            f"CHK-SECDIS-LOCK-ACCESS FAIL: sec_dis=1 lock=1: {'; '.join(bad)}; want "
            f"resp={want_resp} rdata=0x{DENY_DATA_MARKER:08x} (rd), rb=staged (wr), "
            "probe_before=probe_after=staged and src34_rises=1 (both)"
        )
        for acc, (msg, _) in legs.items():
            self.logger.info("CHK-SECDIS-LOCK-ACCESS PASS: sec_dis=1 lock=1 acc=%s %s", acc, msg)
