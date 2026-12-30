# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A frontdoor LC_STATE shadow write moves the state only as the W1S and token rules allow.

No testlist entry carries this module's name. Seven entries in
``testlists/efuse_lcc.toml`` run it, each selecting a start state with
``+lc_start=N``: sep_lcc_lc_state_w1s_prod_test (1),
sep_lcc_lc_state_w1s_prod_demote_test, sep_lcc_lc_state_w1s_rma_sip_test,
sep_lcc_lc_state_w1s_rma_chiplet_test, sep_lcc_lc_state_w1s_prod_end_test,
sep_lcc_lc_state_w1s_prod_end_rma_test (the two PROD_END exits, pinned with
``+lc_prod_end_exit``) and sep_lcc_lc_state_w1s_transient_test. Run one of those
names, not this one.

The lifecycle stitch walk covers the OTP-program path: burn a fuse bit, re-sense,
check the decode. This test covers the other writer of LC_STATE -- the frontdoor
shadow write, whose setup phase computes the next lifecycle state in
``hw/ip/efuse/rtl/efuse_shadow_regs.sv``. This test owns the
token-gated writes and the terminal states of that path.

The contract, from ``hw/sys/sep/doc/lifecycle_controller.adoc``, is three rules
and no destination table:

  * write-1-to-set: a lifecycle bit only goes 0 -> 1, never 1 -> 0;
  * bit 0 is a DON'T CARE inside RMA_SIP (``4'b001X``) and RMA_CHIPLET
    (``4'b011X``), and bit 3 is ungated, so setting either is not a transition
    the lifecycle constrains;
  * the RMA ordering is hardware-enforced: bit 1 needs an RMA_SIP token match,
    and bit 2 needs an RMA_CHIPLET token match AND RMA_SIP already established.

What the chapter says about destinations follows from those three: INVALID is
end-of-life and terminal, and from PROD_END every reachable set lands outside
the named encodings -- the chapter's "the only permitted transition is to
INVALID". Demotion is not a term: it is volatile, separate from the RMA
transitions, and does not change the OTP state
(``lifecycle_controller.adoc:72-73``), so a demoted part must transition exactly
like a non-demoted one.

The golden of every graded write cell is the chapter's: ``otp_fuse_controller.adoc``
(Fuse Fields) gives LC_STATE as SW writable set-only under these rules, and
``sep_efuse_map.rdl`` (register ``LC_STATE``) gives ``lc_state`` as sw = rw,
onwrite = woset. Bits [31:8] (``rsvd``) hold the last write: CHK-LC-UPPER.

One sensed starting state per leaf. ``efuse_bank_model`` deposits the OTP image
in a time-0 ``initial`` and a fuse survives reset, so a test cannot re-sense its
way to a different starting state -- only a superset is reachable, by programming
bits for real. Each starting state is therefore its own leaf, staged at t=0 by
``dv_sim_prestage.py`` and selected by ``+lc_start`` (with ``+lc_demote`` /
``+lc_transient_rma`` for the two variant leaves). Real fuse sense throughout;
no backdoor deposit anywhere on the lifecycle path.

Both halves of every cell are value-checked: the LC_STATE shadow word (the
differential ``{~raw, raw}``) and the LCC FEAT_CTRL decode of that same state.
In a cell whose profile changes, FEAT_CTRL proves that the write reached the
lifecycle controller and not only the shadow storage. A hold cell and CHK-RMA-BIT0
keep the same FEAT_CTRL value. For a state outside the named set it must read 0
("all features disabled by fail-closed default"), which no in-spec state
produces under these disable vectors.

Checkers, by leaf (``+lc_start`` value). Every leaf starts with CHK-START-SENSED
(the sensed LC_STATE equals the staged start state), except the demoted and
transient leaves, and ends with ``INFO-LEAF`` (the walk, the seed and the
required checks; it grades nothing). Each walk names its required checks
(``_REQUIRED``), and a leaf that misses one fails.

  1 (PROD)
    * CHK-W1S-NO-CLEAR   a write of 0 clears no lifecycle bit.
    * CHK-GATE-SIP       bit 1 without an RMA_SIP token match does not set.
    * CHK-GATE-CHIP-ORD  bit 2 with a CHIPLET match but no RMA_SIP does not set
                         -- the ordering gate, with the token gate already open.
    * CHK-GATE-SIP-FAULT a collapsed SIP comparator reports the error code, and
                         bit 1 then does not set (the gate fails closed).
    * CHK-SIP-HELD-W1S   with the RMA_SIP match held, a write without bit 1
                         sets nothing: the match opens the gate, the write sets
                         the bit.
    * CHK-SIP-ADVANCE    bit 1 with a match advances PROD -> RMA_SIP.
  1 + demote
    * CHK-DEMOTE-NOSTROBE  a 4-byte write to the upper word of DEMOTE_1 and
                           DEMOTE_2, with the demote and lock bits on the
                           unstrobed byte-0 lane, sets neither bit. The write
                           sets ``rsvd`` bit 32, which reads back 1
                           (CTRL-DEMOTE-NOSTROBE-LANDED).
    * CHK-DEMOTE-OPEN      DEMOTE_1+DEMOTE_2 in PROD is observable in FEAT_CTRL,
                           so the cell below cannot pass vacuously.
    * CHK-DEMOTE-NO-BLOCK  the same PROD -> RMA_SIP advance succeeds demoted, and
                           both DEMOTE registers read 1 after it.
  2 (RMA_SIP_0)
    * CHK-RMA-BIT0       bit 0 sets inside RMA_SIP (0x2 -> 0x3).
    * CHK-SIP-HELD-W1S   with the RMA_SIP match held, a write of 0 keeps bit 1:
                         the token gate does not turn the write into an
                         assignment.
    * CHK-GATE-CHIP-TOK  bit 2 without a CHIPLET match does not set.
    * CHK-CHIP-ADVANCE   bit 2 with a match reaches RMA_CHIPLET.
    * CHK-INVALID-REACH  a write of bit 3 lands outside the named set, and
                         FEAT_CTRL fails closed to 0.
  6 (RMA_CHIP_0)
    * CHK-RMA-BIT0       bit 0 sets inside RMA_CHIPLET (0x6 -> 0x7).
  8 (PROD_END)
    * CHK-PROD-END-INVALID  PROD_END's reachable destination is INVALID. The
                           seed selects one of the two exits (one sensed start
                           per leaf): a write of the ungated bit 0 lands on 0x9,
                           or an RMA_SIP token match and a write of bit 1 lands
                           on INVALID 0xA, not on a named RMA state. FEAT_CTRL
                           fails closed to 0 on both exits.
    * CHK-INVALID-TERM     from that INVALID state, a write of the remaining
                           lifecycle bits with both tokens matched leaves
                           the state unchanged.
  8 + transient RMA
    * CTRL-TRANSIENT-EN-ARMED the TRANSIENT_RMA_EN shadow bit 0 reads 1 after
                             sense (``efuse_shadow_probe_o``), so both cells run armed.
    * CHK-TRANSIENT-NO-TOKEN with TRANSIENT_RMA_EN armed and no token presented,
                             the state holds at PROD_END.
    * CHK-TRANSIENT-INVALID  with the RMA_SIP token matched, the transient path
                             sets bit 1 with no bus request, and the result is the
                             INVALID code 0xA. ``sep_efuse_transient_rma_rand_test``
                             grades the bit-2 rules of this path.

Every graded cell grades LC_STATE[7:0] against ``{~raw, raw}`` of the golden
state. Every write cell, graded or not, grades ``CHK-LC-WR-NIBBLE``: bits [7:4] of
the readback word equal the complement of its bits [3:0], not the nibble the write
carried in bits [7:4] (``hw/sys/sep/doc/otp_fuse_controller.adoc:284-285``: the
shadow encodes the state as ``{~raw[3:0], raw[3:0]}``). Each write that strobes byte
0 carries 0xF in bits [7:4], and no walked state has the raw code 0, so a DUT that
stores or ORs the written nibble fails. "A write of 0" in this test is a write with
bits [3:0] = 0.
Every write cell that no token gate and no terminal rule refuses, graded or not,
grades ``CHK-LC-WR-RESP``: the write completes with OKAY. A shadow write that a
lock blocks completes with SLVERR, and LC_STATE ignores its lock bits
(``otp_fuse_controller.adoc:117-120``, ``:126-127``), so an accepted write is not
an error.
Every graded cell grades ``CHK-LC-STATE-PORT``: the ``lc_state_o`` port (tap
``lc_state_probe_o``) equals LC_STATE[7:0] at ``efuse_shadow_probe_o`` and
``{~raw, raw}`` of the cell's golden state. ``doc/integrator/src/smu-sep.adoc:288``
gives ``lc_state_o`` as the differentially encoded LC_STATE shadow, and
``hw/sys/sep/doc/otp_fuse_controller.adoc:283-285`` (fuse fields table, row ``LC_STATE``) gives that encoding as
``{~raw[3:0], raw[3:0]}`` in bits [7:0].
Every write cell also carries, in LC_STATE[31:8], one bit that no earlier write
or the sensed word set; ``CTRL-LC-WR-LANDED`` requires that bit in the readback,
so a dropped write fails the leaf whether the bytes overwrite or OR-merge. The
seeded patterns leave LC_STATE[31:24] clear (``_MARK_POOL``), so every write cell
of every walk has such a bit on every seed.
Every leaf with a bus-write cell also writes a second seed-derived [31:8]
pattern that differs from the first in both directions (a CHK-W1S-NO-CLEAR
cell), then writes the first pattern again to bytes 1-3 only (WSTRB 0b1110),
with lifecycle bit 3 in the unstrobed byte 0. The VIP drives 0 on an unstrobed
W lane, so the bench puts that byte on its lane, and ``CTRL-LC-B13-BYTE0``
requires the s_axi W handshake to carry it with the lane strobe low.

  * CHK-LC-B13-NOSTROBE  the strobed-out byte 0 moves nothing: LC_STATE[7:0],
                         lc_state_o and FEAT_CTRL keep the state before the
                         write (AXI IHI 0022 A3.4.3; ``fabric.adoc`` keeps the
                         strobes as TL-UL byte masks). Bit 3 is ungated, so a
                         path that takes byte 0 moves the state. Graded in the
                         PROD, demoted PROD, RMA_SIP and RMA_CHIPLET leaves. In
                         the PROD_END and transient leaves the state is INVALID
                         by then, which is terminal, so the cell is not graded
                         and logs ``CHK-LC-B13-NOSTROBE N/A reason=invalid_terminal``.
  * CHK-LC-UPPER         at every write cell that no token gate and no terminal
                         rule refuses, LC_STATE[31:8] reads the [31:8] of that
                         write, the last write (``sep_efuse_map.rdl`` ``rsvd``
                         desc: "A read returns whatever the fuse word or the
                         last write left in them"). The B13 cell of every leaf
                         clears bit 9, which the cell before it set, so a DUT
                         that ORs the write into the prior [31:8] fails.
                         ``rsvd`` also has ``onwrite = woset``, and the fuse
                         fields table gives LC_STATE as set-only
                         (``otp_fuse_controller.adoc:283``); the check grades the
                         field description.
``CTRL-TOKEN-MATCH`` (each token match), ``CTRL-GATE-SIP-FAULT`` (the
collapsed comparator code), ``CTRL-GATE-SIP-FAULT-TOKEN`` (the same presentation
reads the match code once the fault is released, so its token was valid) and
``CTRL-TOKEN-SIP-HELD`` (the SIP match before
CHK-INVALID-TERM) record the preconditions of the hold cells.
``CTRL-SEC-DIS-OFF`` records that the security-disable override
(``lcc_security_disable_probe_o``) is 0 after sense, so no FEAT_CTRL check
passes on the forced all-ones value.

Log-only: every hold cell whose write a token gate or the terminal rule
refuses (the CHK-GATE-* cells and CHK-INVALID-TERM): ``INFO-LC-UPPER``
(LC_STATE[31:8] written, prior and read; no text states whether the refusal
covers [31:8]; the exception is the one new bit that CTRL-LC-WR-LANDED requires
as proof that the write arrived, so a DUT that refuses the whole word stops the
leaf as CTRL-MISSING) and ``INFO-LC-WR-REFUSED-RESP`` (the write response; no text
states the response of a refused write, so the scoreboard does not grade it).

RANDCFG: the tokens and the LC_STATE[23:8] patterns come from the run seed
(``SepLcTransitionCfg``, masked with ``_MARK_POOL``). The two PROD_END leaves pin the exit with
``+lc_prod_end_exit=bit0|rma_sip``; without it the seed selects one
(``_prod_end_exit``).
Every other cell within a leaf is fixed.
"""

from __future__ import annotations

from functools import partial

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_efuse_image import LC_WORD_IDX, SepEfuseImage, lc_encode
from env.sep_efuse_test_lib import shadow_word
from env.sep_fabric_common import RESP_OKAY
from env.sep_lc_transition import SIP_DIS, SYS_DIS, SepLcTransitionCfg
from env.sep_lcc_golden import (
    LC_PROD,
    LC_PROD_END,
    LC_RMA_CHIP_0,
    LC_RMA_SIP_0,
    LCC_DEMOTE_1,
    LCC_DEMOTE_2,
    feat_ctrl_expected,
    is_invalid_lc,
    is_valid_lc_transition,
    lc_state_name,
    lc_state_next,
)
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import sep_reg
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_efuse_rma_token_seq import (
    TOKEN_CMP_INJECT_COLLAPSE,
    TOKEN_CMP_INJECT_OFF,
    TOKEN_CMP_SEL_SIP,
    TOKEN_ERROR,
    TOKEN_MATCH,
    TOKEN_RMA_CHIPLET,
    TOKEN_RMA_SIP,
    SepRmaTokenMatchSeq,
    SepRmaTokenStatusSeq,
)
from seq_lib.sep_lc_shadow_write_seq import (
    LC_STATE_BYTE_MASK,
    LC_STATE_SHADOW,
    LC_STATE_UPPER_MASK,
    SepLcShadowWriteSeq,
)
from seq_lib.sep_lcc_inbound_filter_gating_seq import (
    DEMOTE_BIT,
    DEMOTE_FIELD_MASK,
    SepLccDemoteSeq,
)

_MAX_SENSE_CYCLES = 20_000
# Byte offset of the upper 32-bit word of a 64-bit DEMOTE register.
_DEMOTE_HI_OFF = sep_reg.SEP_LIFECYCLE_CTRL_DEMOTE_REG_WIDTH // 16

# Starting states this test knows how to walk. A leaf that asks for anything
# else is a testlist/registry mistake, not a DUT failure, so it fails loudly.
_SUPPORTED_STARTS = (LC_PROD, LC_RMA_SIP_0, LC_RMA_CHIP_0, LC_PROD_END)

# The two exits from PROD_END. One sensed start per leaf, and each exit leaves
# PROD_END, so a leaf walks one of them; the seed selects which.
_PROD_END_EXITS = ("bit0", "rma_sip")
# Salt for the exit-choice stream, so it is independent of the SepLcTransitionCfg
# stream drawn from the same seed.
_PROD_END_EXIT_SALT = 0x5052_4F44_454E_4400
# LC_STATE bits kept out of the seeded [31:8] patterns, so CTRL-LC-WR-LANDED has
# an unused bit for each write cell. Eight bits cover the longest walk (eight writes).
_MARK_POOL = 0xFF00_0000
# Checks each walk emits; a leaf that misses one fails its evidence gate.
_REQUIRED = {
    "prod-gates": (
        "CHK-START-SENSED",
        "CHK-W1S-NO-CLEAR",
        "CHK-GATE-SIP",
        "CHK-GATE-CHIP-ORD",
        "CHK-GATE-SIP-FAULT",
        "CHK-SIP-HELD-W1S",
        "CHK-SIP-ADVANCE",
        "CHK-LC-B13-NOSTROBE",
    ),
    "prod-demoted": (
        "CHK-DEMOTE-NOSTROBE",
        "CHK-DEMOTE-OPEN",
        "CHK-W1S-NO-CLEAR",
        "CHK-DEMOTE-NO-BLOCK",
        "CHK-LC-B13-NOSTROBE",
    ),
    "rma-sip + invalid-reach": (
        "CHK-START-SENSED",
        "CHK-RMA-BIT0",
        "CHK-W1S-NO-CLEAR",
        "CHK-SIP-HELD-W1S",
        "CHK-GATE-CHIP-TOK",
        "CHK-CHIP-ADVANCE",
        "CHK-INVALID-REACH",
        "CHK-LC-B13-NOSTROBE",
    ),
    "rma-chiplet": (
        "CHK-START-SENSED",
        "CHK-RMA-BIT0",
        "CHK-W1S-NO-CLEAR",
        "CHK-LC-B13-NOSTROBE",
    ),
    "prod-end": (
        "CHK-START-SENSED",
        "CHK-PROD-END-INVALID",
        "CHK-W1S-NO-CLEAR",
        "CHK-INVALID-TERM",
    ),
    "transient-rma": ("CHK-TRANSIENT-NO-TOKEN", "CHK-TRANSIENT-INVALID", "CHK-W1S-NO-CLEAR"),
}
# Every walk grades the lc_state_o port in every cell, LC_STATE[7:4] in every write
# cell, and LC_STATE[31:8] and the response in every write cell that is not refused.
_REQUIRED = {
    walk: (*ids, "CHK-LC-STATE-PORT", "CHK-LC-WR-NIBBLE", "CHK-LC-UPPER", "CHK-LC-WR-RESP")
    for walk, ids in _REQUIRED.items()
}


@pyuvm.test()
class sep_lcc_lc_state_transition_matrix_test(sep_base_test):
    """Shadow-write LC_STATE next state: W1S, token gates, INVALID terminal."""

    # -- leaf selection ------------------------------------------------------
    def _lc_start(self) -> int:
        raw = cocotb.plusargs.get("lc_start")
        start = LC_PROD if raw in (None, "", True) else int(str(raw), 0)
        assert start in _SUPPORTED_STARTS, (
            f"+lc_start=0x{start:x} is not a starting state this test walks "
            f"(supported: {[hex(s) for s in _SUPPORTED_STARTS]})"
        )
        return start

    @staticmethod
    def _flag(name: str) -> bool:
        return name in cocotb.plusargs

    def _prod_end_exit(self) -> str:
        """PROD_END exit for this seed, or the ``+lc_prod_end_exit`` override."""
        raw = cocotb.plusargs.get("lc_prod_end_exit")
        if raw not in (None, "", True):
            choice = str(raw)
            assert choice in _PROD_END_EXITS, (
                f"+lc_prod_end_exit={choice} is not one of {_PROD_END_EXITS}"
            )
            return choice
        rng = SepSeededRng(self.cfg_lc.seed ^ _PROD_END_EXIT_SALT)
        return _PROD_END_EXITS[rng.randrange(len(_PROD_END_EXITS))]

    # -- setup ---------------------------------------------------------------
    async def _sense(self, lc_raw: int, *, transient_rma: bool) -> None:
        """Bring up on the t=0 image for this leaf's starting state."""
        fixed = dict(self.cfg_lc.image_fixed())
        if transient_rma:
            fixed["TRANSIENT_RMA_EN"] = 1
        image = self.select_efuse_image(lc_raw=lc_raw, fixed=fixed)
        assert image.lc_raw() == lc_raw, (
            f"test bug: image LC 0x{image.lc_raw():x} != requested 0x{lc_raw:x}"
        )
        self.write_efuse_image(image)
        await self.bring_up_and_wait_fuse_sense(max_cycles=_MAX_SENSE_CYCLES)

        self._sip_match = False
        self._chiplet_match = False
        self._demote_1 = 0
        self._demote_2 = 0
        self._cur = lc_raw
        # Bytes [31:8] of the sensed LC word, before any shadow write.
        self._upper = image.shadow_word(LC_WORD_IDX) & LC_STATE_UPPER_MASK
        # Every [31:8] bit written or sensed so far. A bit outside this set is
        # absent from the readback whether the bytes overwrite or OR-merge.
        self._nuisance = self.cfg_lc.nuisance & ~_MARK_POOL
        self._nuisance2 = self.cfg_lc.nuisance2 & ~_MARK_POOL
        self._upper_seen = self._upper | self._nuisance | self._nuisance2
        sec_dis = int(getattr(cocotb.top, "lcc_security_disable_probe_o").value) & 0x1
        assert sec_dis == 0, (
            "CTRL-SEC-DIS-OFF FAIL sec_dis=1: SEC_DIS is asserted, which forces "
            "FEAT_CTRL to all-ones and would make every decode check in this walk vacuous"
        )
        self.logger.info("CTRL-SEC-DIS-OFF LOG sec_dis=%d", sec_dis)
        # The sensed nibble, read off the DUT, must be the state the leaf asked
        # for -- otherwise every cell below measures the wrong starting state.
        probe = int(getattr(cocotb.top, "efuse_shadow_probe_o").value)
        sensed = (probe >> (32 * LC_WORD_IDX)) & 0xF
        assert sensed == lc_raw, (
            f"leaf asked to start at {lc_state_name(lc_raw)} but the DUT sensed "
            f"{lc_state_name(sensed)}; the t=0 image staged by dv_sim_prestage.py "
            "does not match this leaf's +lc_start"
        )
        self.logger.info(
            "INFO-LC-START leaf start %s sensed from OTP (transient_rma=%d)",
            lc_state_name(lc_raw),
            int(transient_rma),
        )

    async def _match(self, kind: int) -> None:
        token = (
            self.cfg_lc.tokens.sip_token
            if kind == TOKEN_RMA_SIP
            else self.cfg_lc.tokens.chiplet_token
        )
        seq = SepRmaTokenMatchSeq(kind, token)
        await self.start_seq(seq)
        name = "RMA_SIP" if kind == TOKEN_RMA_SIP else "RMA_CHIPLET"
        code = "none" if seq.match_code is None else f"0x{seq.match_code:02x}"
        # Same text as SepChkLog.ctrl(): a miss logs CTRL-MISSING and fails the
        # leaf, because the gate cells after it would pass for the wrong reason.
        if seq.matched is not True:
            line = f"CTRL-MISSING TOKEN-MATCH: kind={name} code={code}"
            self.logger.error(line)
            raise AssertionError(line)
        if kind == TOKEN_RMA_SIP:
            self._sip_match = True
        else:
            self._chiplet_match = True
        self.logger.info("CTRL-TOKEN-MATCH seen: kind=%s code=%s", name, code)

    async def _match_under_fault(self, kind: int) -> int:
        """Present a good token with the comparator faulted; expect the error code.

        The comparator ORs 6'b111111 onto every status bit on a redundancy
        fault, and the lifecycle gate compares for equality with the match code.
        So the token itself is valid and would otherwise open the gate: the only
        reason the advance must not land is the fault. Returns the status code.
        """
        token = (
            self.cfg_lc.tokens.sip_token
            if kind == TOKEN_RMA_SIP
            else self.cfg_lc.tokens.chiplet_token
        )
        seq = SepRmaTokenMatchSeq(kind, token)
        await self.start_seq(seq)
        assert seq.match_code is not None, "token match status never sampled"
        return int(seq.match_code)

    async def _set_token_inject(self, mode: int, sel: int = TOKEN_CMP_SEL_SIP) -> None:
        cocotb.top.token_cmp_fault_sel_i.value = sel
        cocotb.top.token_cmp_fault_inject_i.value = mode
        await ClockCycles(cocotb.top.clk_i, 2)

    async def _demote(self) -> None:
        for group in (1, 2):
            seq = SepLccDemoteSeq(group, DEMOTE_BIT)
            await self.start_seq(seq)
            assert seq.demote == 1, f"DEMOTE_{group} did not read back asserted"
        self._demote_1 = 1
        self._demote_2 = 1

    async def _write_strobed_out(
        self, seq, byte0: int, addr: int = LC_STATE_SHADOW, ctrl: str = "LC-B13-BYTE0"
    ) -> None:
        """Run ``seq`` with ``byte0`` on the W lane of byte address ``addr``, strobe low.

        The VIP drives 0 on every unstrobed lane, which a W1S word ignores. The
        W-channel send of the s_axi master puts ``byte0`` on that lane, and a
        pin tap of the s_axi W handshakes requires the write's one beat to carry
        it there with the lane strobe low (``CTRL-<ctrl>``).
        """
        dut = cocotb.top
        lane = addr % (len(dut.s_axi_wdata) // 8)
        channel = self.env.axi_agent.driver.axi.driver.channels["w_delay"]
        original = channel.send

        async def send(beat) -> None:
            if not int(beat.wstrb) >> lane & 1:
                beat.wdata = int(beat.wdata) | byte0 << 8 * lane
            await original(beat)

        beats: list[tuple[int, int]] = []

        async def tap() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if dut.s_axi_wvalid.value == 1 and dut.s_axi_wready.value == 1:
                    beats.append((int(dut.s_axi_wstrb.value), int(dut.s_axi_wdata.value)))

        channel.send = send
        watch = cocotb.start_soon(tap())
        try:
            await self.start_seq(seq)
        finally:
            watch.kill()
            channel.send = original
        lane_bytes = [(strb >> lane & 1, data >> 8 * lane & 0xFF) for strb, data in beats]
        assert lane_bytes == [(0, byte0)], (
            f"CTRL-MISSING {ctrl}: expected one s_axi W beat with lane {lane} "
            f"strobe 0 and data 0x{byte0:02x}, saw (strobe, data) {lane_bytes}"
        )
        self.logger.info(
            "CTRL-%s LOG lane=%d wstrb=0x%02x lane_data=0x%02x",
            ctrl,
            lane,
            beats[0][0],
            byte0,
        )

    # -- one cell ------------------------------------------------------------
    async def _cell(
        self,
        wdata: int,
        tag: str,
        *,
        do_write: bool = True,
        expect: int | None = None,
        upper: int | None = None,
        wstrb: int = 0xF,
        grade: bool = True,
    ) -> int:
        """Run one cell; the expected next state comes from the chapter golden.

        ``wstrb`` selects the LC_STATE bytes the write carries. A write with the
        byte-0 strobe low carries byte 0 of ``wdata`` on its unstrobed lane
        (``_write_strobed_out``) and expects the state before the write.
        ``grade=False`` keeps the reads, ``CTRL-LC-WR-LANDED``, CHK-LC-UPPER,
        CHK-LC-WR-NIBBLE, CHK-LC-WR-RESP and the INFO lines, and emits no other
        CHK line.
        """
        prev = self._cur
        # One [31:8] bit no earlier write or sense set: its readback shows that
        # this write reached the shadow (CTRL-LC-WR-LANDED).
        free = LC_STATE_UPPER_MASK & ~self._upper_seen
        mark = free & -free
        pattern = (self._nuisance if upper is None else upper) | mark
        full_wdata = (wdata & LC_STATE_BYTE_MASK) | pattern
        if do_write:
            assert mark, f"CTRL-MISSING LC-WR-LANDED {tag}: no unused LC_STATE[31:8] bit left"
            self._upper_seen |= pattern
            # A byte lane whose strobe is low carries no data (AXI IHI 0022
            # A3.4.3), so a write without the byte-0 strobe asks for no transition.
            expected = (
                lc_state_next(
                    prev,
                    wdata,
                    sip_match=self._sip_match,
                    chiplet_match=self._chiplet_match,
                )
                if wstrb & 1
                else prev
            )
            # No walked state encodes to 0xF in [7:4], so a stored or ORed nibble shows.
            if wstrb & 1:
                full_wdata |= 0xF0
        else:
            # Readback-only cell: the move was caused by something other than a
            # bus write, so the caller supplies the golden.
            assert expect is not None, "a readback-only cell needs an expected state"
            expected = expect

        # A write that sets a lifecycle bit still 0 and leaves the state where it
        # was is one a token gate or the terminal rule refuses. No text states the
        # response of a refused write, so it is logged (INFO-LC-WR-REFUSED-RESP).
        refused = do_write and bool(wstrb & 1) and expected == prev and bool(wdata & 0xF & ~prev)
        seq = SepLcShadowWriteSeq(
            full_wdata,
            expected,
            sip_dis=SIP_DIS,
            sys_dis=SYS_DIS,
            demote_1=self._demote_1,
            demote_2=self._demote_2,
            do_write=do_write,
            wstrb=wstrb,
            graded=grade,
            name=f"lc_w1s_{tag}",
        )
        if do_write and not wstrb & 1:
            await self._write_strobed_out(seq, full_wdata & LC_STATE_BYTE_MASK)
        else:
            await self.start_seq(seq)
        if refused:
            self.logger.info(
                "INFO-LC-WR-REFUSED-RESP tag=%s prev=%s wdata=0x%08x resp=%s",
                tag,
                lc_state_name(prev),
                full_wdata,
                seq.write_resp,
            )
        elif do_write:
            fields = (
                f"tag={tag} prev={lc_state_name(prev)} wdata=0x{full_wdata:08x} "
                f"wstrb=0x{wstrb:x} resp={seq.write_resp} exp_resp={RESP_OKAY}"
            )
            assert seq.write_resp == RESP_OKAY, f"CHK-LC-WR-RESP FAIL: {fields}"
            self.logger.info("CHK-LC-WR-RESP PASS: %s", fields)
        observed = seq.observed_lc_raw
        assert observed is not None, "sequence did not publish an observed LC code"
        assert seq.observed_feat is not None, "sequence did not publish a FEAT_CTRL value"
        dut = cocotb.top
        lc_shift = 32 * LC_WORD_IDX
        shadow = self.rd(dut.efuse_shadow_probe_o, 0xFFFF_FFFF << lc_shift) >> lc_shift
        lanes = int.from_bytes(bytes(0xFF * (wstrb >> i & 1) for i in range(4)), "little")
        written = full_wdata & lanes
        if do_write and seq.observed_word is not None:
            observed_hi = (seq.observed_word >> 4) & 0xF
            raw_lo = seq.observed_word & 0xF
            fields = (
                f"tag={tag} wdata=0x{written:08x} wstrb=0x{wstrb:x} "
                f"wdata_hi=0x{(written >> 4) & 0xF:x} observed_hi=0x{observed_hi:x} "
                f"raw_lo=0x{raw_lo:x} expect_hi=0x{~raw_lo & 0xF:x} "
                f"resp={seq.write_resp} word=0x{seq.observed_word:08x}"
            )
            assert observed_hi == ~raw_lo & 0xF, f"CHK-LC-WR-NIBBLE FAIL: {fields}"
            self.logger.info("CHK-LC-WR-NIBBLE PASS: %s", fields)
        # lc_state_o is the differentially encoded LC_STATE shadow, {~raw, raw}.
        # It is graded against the shadow probe and against the encoding of the
        # cell's state, so a probe fault cannot mask a port fault.
        if grade:
            port = self.rd(dut.lc_state_probe_o, 0xFF) & 0xFF
            assert port == shadow & LC_STATE_BYTE_MASK == lc_encode(expected), (
                f"CHK-LC-STATE-PORT FAIL: tag={tag} lc_state_o=0x{port:02x} "
                f"shadow=0x{shadow & 0xFFFF_FFFF:08x} expect=0x{lc_encode(expected):02x}"
            )
            self.logger.info(
                "CHK-LC-STATE-PORT PASS: tag=%s lc_state_o=0x%02x shadow=0x%08x expect=0x%02x",
                tag,
                port,
                shadow & 0xFFFF_FFFF,
                lc_encode(expected),
            )

        assert seq.observed_word is not None
        word = seq.observed_word
        if grade:
            # The transition rules again, in observed-code form, against the code
            # the DUT returned. It overlaps the per-cell value check and fails on
            # a step that is wrong in a way the expectation shares.
            assert is_valid_lc_transition(prev, observed), (
                f"{tag} FAIL: DUT stepped {lc_state_name(prev)} -> {lc_state_name(observed)}, "
                "which the lifecycle does not permit"
            )
            assert word & LC_STATE_BYTE_MASK == lc_encode(expected), (
                f"{tag} FAIL: LC_STATE[7:0] 0x{word & LC_STATE_BYTE_MASK:02x} != "
                f"0x{lc_encode(expected):02x}"
            )
        got_upper = word & LC_STATE_UPPER_MASK
        if do_write:
            assert got_upper & mark, (
                f"CTRL-MISSING LC-WR-LANDED {tag}: unused bit 0x{mark:08x} written, "
                f"LC_STATE[31:8] reads 0x{got_upper:08x}"
            )
            self.logger.info(
                "CTRL-LC-WR-LANDED LOG tag=%s mark=0x%08x upper=0x%08x",
                tag,
                mark,
                got_upper,
            )
        # A write leaves its strobed [31:8] bytes in LC_STATE (sep_efuse_map.rdl
        # ``rsvd`` desc: a read returns what the last write left). A refused
        # write is logged: no text states whether the refusal covers [31:8].
        want_upper = (self._upper & ~lanes | written) & LC_STATE_UPPER_MASK
        or_upper = self._upper | (written & LC_STATE_UPPER_MASK)
        if refused:
            self.logger.info(
                "INFO-LC-UPPER LOG tag=%s wrote=0x%08x prior=0x%08x read=0x%08x "
                "overwrite=%d or_merge=%d",
                tag,
                pattern,
                self._upper,
                got_upper,
                int(got_upper == pattern),
                int(got_upper == or_upper),
            )
        elif do_write:
            assert got_upper == want_upper, (
                f"CHK-LC-UPPER FAIL: tag={tag} prior=0x{self._upper:08x} "
                f"wrote=0x{written & LC_STATE_UPPER_MASK:08x} read=0x{got_upper:08x} "
                f"expect=0x{want_upper:08x}"
            )
            self.logger.info(
                "CHK-LC-UPPER PASS: tag=%s prior=0x%08x wrote=0x%08x read=0x%08x",
                tag,
                self._upper,
                written & LC_STATE_UPPER_MASK,
                got_upper,
            )
        self._upper = got_upper
        if grade:
            want_feat = feat_ctrl_expected(
                expected,
                SIP_DIS,
                SYS_DIS,
                demote_1=self._demote_1,
                demote_2=self._demote_2,
                sec_dis=0,
            )
            assert observed == expected, (
                f"{tag} FAIL: DUT LC 0x{observed:x} ({lc_state_name(observed)}) != "
                f"golden 0x{expected:x} ({lc_state_name(expected)})"
            )
            assert seq.observed_feat == want_feat, (
                f"{tag} FAIL: FEAT_CTRL 0x{seq.observed_feat:016x} != golden 0x{want_feat:016x}"
            )
            action = f"write 0x{full_wdata:08x} wstrb=0x{wstrb:x}" if do_write else "no write"
            self.logger.info(
                "%s PASS: %s + %s (sip_match=%d chiplet_match=%d demote=%d%d) -> %s",
                tag,
                lc_state_name(prev),
                action,
                int(self._sip_match),
                int(self._chiplet_match),
                self._demote_1,
                self._demote_2,
                lc_state_name(observed),
            )
        if grade:
            self._cur = int(observed)
        return int(observed)

    async def _prove_upper_write(self) -> None:
        """A second [31:8] pattern over the first, then the first to bytes 1-3.

        The two patterns differ in both directions: bit 8 is set only in the
        first and bit 9 only in the second, so CHK-LC-UPPER fails a DUT that
        keeps the prior [31:8] bits. The nibble cell is a write of 0 (CHK-W1S-NO-CLEAR). The
        bytes 1-3 cell carries lifecycle bit 3 in the strobed-out byte 0
        (CHK-LC-B13-NOSTROBE). From INVALID, which is terminal, no byte-0 bit
        can move the state, so that cell is not graded there.
        """
        await self._cell(0x0, "CHK-W1S-NO-CLEAR", upper=self._nuisance2)
        if is_invalid_lc(self._cur):
            await self._cell(LC_PROD_END, "LC-B13", upper=self._nuisance, wstrb=0xE, grade=False)
            self.logger.info(
                "CHK-LC-B13-NOSTROBE N/A reason=invalid_terminal seed=%d state=%s",
                self.cfg_lc.seed,
                lc_state_name(self._cur),
            )
        else:
            await self._cell(LC_PROD_END, "CHK-LC-B13-NOSTROBE", upper=self._nuisance, wstrb=0xE)

    # -- per-leaf walks ------------------------------------------------------
    async def _walk_prod(self) -> None:
        # Read the preloaded state before touching it. Two things depend on
        # this: nothing else asserts the image actually starts where the walk
        # claims, and the coverage sampler only records an LC state on a real
        # LC_STATE read -- every cell below writes first, so without this the
        # start state is never observed.
        await self._cell(0x0, "CHK-START-SENSED", do_write=False, expect=LC_PROD)
        await self._cell(0x0, "CHK-W1S-NO-CLEAR")
        await self._prove_upper_write()
        await self._cell(0x2, "CHK-GATE-SIP")
        # CHIPLET matched but RMA_SIP not established: the ordering gate holds
        # here with the token gate already open.
        await self._match(TOKEN_RMA_CHIPLET)
        await self._cell(0x4, "CHK-GATE-CHIP-ORD")
        # A faulted comparator must fail CLOSED at the lifecycle gate, not just
        # report an error code. self._sip_match stays False, so the golden holds
        # the state and the cell fails if the DUT advances. This is the cell that
        # separates a gate written as "== match code" from one written as "not a
        # mismatch": the fault code 0x3F would pass the latter.
        await self._set_token_inject(TOKEN_CMP_INJECT_COLLAPSE, TOKEN_CMP_SEL_SIP)
        code = await self._match_under_fault(TOKEN_RMA_SIP)
        assert code == TOKEN_ERROR, (
            "CHK-GATE-SIP-FAULT: a collapsed SIP comparator must report the error "
            f"code 0x{TOKEN_ERROR:02x}, got 0x{code:02x}; the fail-closed cell "
            "below would otherwise pass for the wrong reason"
        )
        self.logger.info("CTRL-GATE-SIP-FAULT LOG code=0x%02x", code)
        await self._cell(0x2, "CHK-GATE-SIP-FAULT")
        await self._set_token_inject(TOKEN_CMP_INJECT_OFF, TOKEN_CMP_SEL_SIP)
        # The digest stays valid until a new start, so the released comparator
        # reports whether the token presented under the fault was the right one
        # (token_processing.adoc:51-53, :150-152).
        sip = SepRmaTokenStatusSeq(TOKEN_RMA_SIP)
        await self.start_seq(sip)
        assert sip.match_code == TOKEN_MATCH, (
            "CTRL-MISSING GATE-SIP-FAULT-TOKEN: RMA_SIP_TOKEN_MATCH reads "
            f"0x{sip.match_code:02x} after the fault release, expected 0x{TOKEN_MATCH:02x}; "
            "the token presented under the fault was not valid"
        )
        self.logger.info("CTRL-GATE-SIP-FAULT-TOKEN LOG code=0x%02x", sip.match_code)

        await self._match(TOKEN_RMA_SIP)
        await self._cell(0x0, "CHK-SIP-HELD-W1S")
        await self._cell(0x2, "CHK-SIP-ADVANCE")

    async def _demote_nostrobe(self) -> None:
        """CHK-DEMOTE-NOSTROBE: DEMOTE bits on an unstrobed byte lane set nothing.

        A 4-byte write to the upper word of each DEMOTE register carries the demote
        and lock bits on the W lane of byte 0, whose strobe is low. A lane whose
        strobe is low holds no data (AXI IHI 0022 A3.4.3), so both registers keep
        demote and lock at their reset value 0 (``sep_lifecycle_ctrl.rdl``, register
        ``DEMOTE``: ``onwrite = woset``). ``CHK-DEMOTE-OPEN`` then sets both demote
        bits, which a lock set here would refuse.

        The upper-word write sets ``rsvd`` bit 32 (``sep_lifecycle_ctrl.rdl``,
        ``rsvd [63:2]``, ``onwrite = woset``). ``CTRL-DEMOTE-NOSTROBE-LANDED`` requires
        bit 0 of the upper word to read 1, so the write reached the register and a
        dropped write cannot pass the check.
        """
        got = {}
        for group, base in ((1, LCC_DEMOTE_1), (2, LCC_DEMOTE_2)):
            hi_addr = base + _DEMOTE_HI_OFF
            wr = SepAxiAccessSeq(
                f"demote{group}_nostrobe", op=SepAxiOp.WRITE, addr=hi_addr, wdata=1
            )
            await self._write_strobed_out(
                wr, DEMOTE_FIELD_MASK, addr=base, ctrl="DEMOTE-NOSTROBE-BYTE0"
            )
            rd = SepAxiAccessSeq(f"demote{group}_nostrobe_rd", op=SepAxiOp.READ, addr=base)
            await self.start_seq(rd)
            rd_hi = SepAxiAccessSeq(f"demote{group}_nostrobe_rd_hi", op=SepAxiOp.READ, addr=hi_addr)
            await self.start_seq(rd_hi)
            hi = rd_hi.rdata & 0xFFFF_FFFF
            assert hi & 1, (
                f"CTRL-MISSING DEMOTE-NOSTROBE-LANDED: DEMOTE_{group} upper word "
                f"0x{hi:08x} after a write of 0x1, expect bit 0 set"
            )
            self.logger.info(
                "CTRL-DEMOTE-NOSTROBE-LANDED LOG group=%d addr=0x%08x upper=0x%08x",
                group,
                hi_addr,
                hi,
            )
            got[group] = (int(wr.resp_code), int(rd.resp_ok), rd.rdata & DEMOTE_FIELD_MASK)
        ok = all(r_ok == 1 and bits == 0 for _, r_ok, bits in got.values())
        line = " ".join(
            f"demote{g}_bits=0x{b:x} wr_resp={w} rd_ok={r}" for g, (w, r, b) in got.items()
        )
        assert ok, f"CHK-DEMOTE-NOSTROBE FAIL: {line} expect bits=0x0"
        self.logger.info("CHK-DEMOTE-NOSTROBE PASS: %s", line)

    async def _walk_prod_demoted(self) -> None:
        await self._demote_nostrobe()
        await self._demote()
        # Non-vacuity for the advance below: this readback's FEAT_CTRL golden
        # carries demote_1/2=1, so it passes only if the demotion took effect.
        await self._cell(0x0, "CHK-DEMOTE-OPEN")
        await self._prove_upper_write()
        await self._match(TOKEN_RMA_SIP)
        await self._cell(0x2, "CHK-DEMOTE-NO-BLOCK")
        got = {}
        for group, addr in ((1, LCC_DEMOTE_1), (2, LCC_DEMOTE_2)):
            rd = SepAxiAccessSeq(f"demote{group}_after_advance", op=SepAxiOp.READ, addr=addr)
            await self.start_seq(rd)
            got[group] = (int(rd.resp_ok), rd.rdata & DEMOTE_FIELD_MASK)
        line = " ".join(f"DEMOTE_{g}=0x{v:x} rd_ok={ok}" for g, (ok, v) in got.items())
        assert all(v == (1, DEMOTE_BIT) for v in got.values()), (
            f"CHK-DEMOTE-NO-BLOCK FAIL: after the advance {line}, want demote 1 lock 0"
        )
        self.logger.info("CHK-DEMOTE-NO-BLOCK PASS: after the advance %s", line)

    async def _walk_rma_sip(self) -> None:
        # Read the preloaded state first (see _walk_prod).
        await self._cell(0x0, "CHK-START-SENSED", do_write=False, expect=LC_RMA_SIP_0)
        await self._cell(0x1, "CHK-RMA-BIT0")
        await self._prove_upper_write()
        await self._match(TOKEN_RMA_SIP)
        await self._cell(0x0, "CHK-SIP-HELD-W1S")
        # No CHIPLET token presented yet: the token gate alone.
        await self._cell(0x4, "CHK-GATE-CHIP-TOK")
        await self._match(TOKEN_RMA_CHIPLET)
        await self._cell(0x4, "CHK-CHIP-ADVANCE")
        # Leave the named set: bit 3 from RMA_CHIPLET.
        await self._cell(0x8, "CHK-INVALID-REACH")

    async def _walk_rma_chiplet(self) -> None:
        # Read the preloaded state first (see _walk_prod).
        await self._cell(0x0, "CHK-START-SENSED", do_write=False, expect=LC_RMA_CHIP_0)
        await self._cell(0x1, "CHK-RMA-BIT0")
        await self._prove_upper_write()

    async def _walk_prod_end(self, exit_path: str) -> None:
        # Read the preloaded state first (see _walk_prod).
        await self._cell(0x0, "CHK-START-SENSED", do_write=False, expect=LC_PROD_END)
        if exit_path == "rma_sip":
            # The RMA path, which the chapter forbids from PROD_END. The SIP
            # token gate is open, so the exact compare fails on a DUT that moves
            # PROD_END into a named RMA state, and on one that holds bit 1 and
            # stays in PROD_END. The golden result is outside the named set.
            exit_wdata = 0x2
            await self._match(TOKEN_RMA_SIP)
        else:
            exit_wdata = 0x1
        want = lc_state_next(
            LC_PROD_END,
            exit_wdata,
            sip_match=self._sip_match,
            chiplet_match=self._chiplet_match,
        )
        assert is_invalid_lc(want), (
            f"test bug: the golden for the {exit_path} exit from PROD_END is "
            f"{lc_state_name(want)}, not INVALID"
        )
        got = await self._cell(exit_wdata, "CHK-PROD-END-INVALID")
        await self._prove_upper_write()
        # The lifecycle bits the exit left clear: bits 1 and 2 after the bit-0
        # exit, bits 0 and 2 after the bit-1 exit. With both tokens matched,
        # bit 1 is open from 0x9 and bits 0 and 2 are open from 0xA, so a DUT
        # that treated INVALID as ordinary W1S would move on either leaf. From
        # 0x9 the ordering rule also holds bit 2, because bit 1 is clear.
        remaining = 0x7 & ~got
        await self._match(TOKEN_RMA_SIP)
        await self._match(TOKEN_RMA_CHIPLET)
        # Live control for the bit-1 half of the claim: the SIP match must still
        # hold after the CHIPLET presentation, or a DUT that treats INVALID as
        # ordinary W1S would also hold the state here and pass.
        sip = SepRmaTokenStatusSeq(TOKEN_RMA_SIP)
        await self.start_seq(sip)
        assert sip.match_code == TOKEN_MATCH, (
            "CHK-INVALID-TERM: RMA_SIP_TOKEN_MATCH reads "
            f"0x{sip.match_code:02x} after the RMA_CHIPLET match, expected the match "
            f"code 0x{TOKEN_MATCH:02x}; the hold below would not be under test"
        )
        self.logger.info("CTRL-TOKEN-SIP-HELD LOG code=0x%02x", sip.match_code)
        held = await self._cell(remaining, "CHK-INVALID-TERM")
        assert held == got, (
            f"CHK-INVALID-TERM: from INVALID 0x{got:x} a write of the remaining "
            f"lifecycle bits 0x{remaining:x} with both tokens matched must hold, "
            f"got 0x{held:x}"
        )

    async def _walk_transient(self) -> None:
        """Transient RMA: the same gates, with no bus request at all."""
        expected = lc_state_next(LC_PROD_END, 0x2, sip_match=True, chiplet_match=False)
        assert is_invalid_lc(expected), "test bug: PROD_END + bit1 should be INVALID"

        en = shadow_word(self, SepEfuseImage.field("TRANSIENT_RMA_EN").word) & 1
        assert en == 1, (
            f"CTRL-MISSING TRANSIENT-EN-ARMED: TRANSIENT_RMA_EN shadow bit 0 reads {en} "
            "after sense, staged 1"
        )
        self.logger.info(
            "CTRL-TRANSIENT-EN-ARMED seen: seed=%d staged=1 shadow=%d", self.cfg_lc.seed, en
        )

        # TRANSIENT_RMA_EN is armed but no token has been presented. The state
        # must hold: the transient path applies the token gates, it does not
        # bypass them. Without this cell the walk below could pass on a DUT that
        # moves as soon as the enable bit is sensed.
        await self._cell(0x0, "CHK-TRANSIENT-NO-TOKEN", do_write=False, expect=LC_PROD_END)

        await self._match(TOKEN_RMA_SIP)
        got = await self._cell(0x0, "CHK-TRANSIENT-INVALID", do_write=False, expect=expected)
        assert got == expected, (
            "CHK-TRANSIENT-INVALID: the transient path must apply the same W1S and "
            f"token rules as the bus path; expected 0x{expected:x}, got 0x{got:x}"
        )
        # The transient cells never write the shadow. A later bus write of 0
        # keeps INVALID and lets the two-pattern upper-byte write run on this
        # leaf too.
        await self._cell(0x0, "CHK-W1S-NO-CLEAR")
        await self._prove_upper_write()

    # -- entry ---------------------------------------------------------------
    async def run_scenario(self) -> None:
        self.cfg_lc = SepLcTransitionCfg(self.random_seed())
        start = self._lc_start()
        demote = self._flag("lc_demote")
        transient = self._flag("lc_transient_rma")
        prod_end_exit = self._prod_end_exit() if start == LC_PROD_END and not transient else None
        self.logger.info(
            "INFO-LC-LEAF start=%s demote=%d transient_rma=%d RANDCFG: %s%s",
            lc_state_name(start),
            int(demote),
            int(transient),
            self.cfg_lc.summary(),
            f" prod_end_exit={prod_end_exit}" if prod_end_exit else "",
        )

        if transient:
            assert start == LC_PROD_END, (
                "+lc_transient_rma is defined only from PROD_END here, where the "
                "transient result is outside the named set"
            )
            walked, walk = "transient-rma", self._walk_transient
        elif start == LC_PROD and demote:
            walked, walk = "prod-demoted", self._walk_prod_demoted
        elif start == LC_PROD:
            walked, walk = "prod-gates", self._walk_prod
        elif start == LC_RMA_SIP_0:
            walked, walk = "rma-sip + invalid-reach", self._walk_rma_sip
        elif start == LC_RMA_CHIP_0:
            walked, walk = "rma-chiplet", self._walk_rma_chiplet
        else:
            walked, walk = "prod-end", partial(self._walk_prod_end, prod_end_exit)
        self.required_evidence = _REQUIRED[walked]

        await self._sense(start, transient_rma=transient)
        await walk()

        self.logger.info(
            "INFO-LEAF walked=%s exit=%s start=%s seed=%d required=%s",
            walked,
            prod_end_exit or "na",
            lc_state_name(start),
            self.cfg_lc.seed,
            ",".join(self.required_evidence),
        )
