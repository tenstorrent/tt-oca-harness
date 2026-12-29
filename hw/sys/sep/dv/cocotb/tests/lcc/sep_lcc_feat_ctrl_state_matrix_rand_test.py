# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""FEAT_CTRL per raw state code, strap, demotion and SEC_DIS; disable-vector owners; DFT ports.

RAND-REP. Run mode no_cpu (``lsu_stub_all_live``), real fuse sense. The seed draws
one leaf plan (``env/sep_efuse_plan.py``, the same function ``dv_sim_prestage.py``
stages the t=0 image from): the follow-on leg (B 3, C 2, RMA bypass 1, earlier
owner 1, walk 2, E 2), the raw code r of the leg, the strap s of the leg A read,
the disable-vector pair (or the exception of the leg) and the leg dimensions.

With ``+sep_pin_cell=<cell>`` the plan seed is the fixed seed of the cell in
``_PIN`` in place of the run seed: ``rma_chiplet_c`` draws leg C at RMA_CHIPLET,
``test_dev_b`` leg B at TEST_DEV, ``prod_b`` leg B at PROD and ``leg_e`` leg E. The
entry that sets it stages the same image with ``+sep_efuse_preload``. The run seed
stays the ``seed=`` of every check line and draws the ``rsvd`` marker bits and the
leg A fill and past-end values; INFO-SEED prints the plan seed as ``seed=`` and ``run_seed=``,
``plan_seed=`` and ``pin=``.
``+sep_pin_plan_seed=<n>`` replaces the plan seed of the cell. CTRL-PIN-LEG: the
plan draws the pinned cell; a plan that draws another cell logs
``CTRL-MISSING PIN-LEG`` and ends the leaf before its first DUT access.

Leg A runs in every leaf: the strap-s read, the SEC_DIS demotion step, then a cold
reset at strap 0. Then only the follow-on leg runs. Every ``FEAT_CTRL`` read
is a 64-bit frontdoor read with a sample of ``lcc_feat_ctrl_probe_o``. The golden is
``feat_ctrl_profile`` (``hw/sys/sep/doc/lifecycle_controller.adoc``, Per-LC-state
Feature Control Profile, row by row) on the model shadow values (the staged pair
OR-merged with the writes of the leaf).

  CHK-FEAT-CELL     legs A and C: ``FEAT_CTRL`` (register and probe) equals the
                    profile row of the (raw, demotion, SEC_DIS, strap) cell; the
                    ``LC_STATE`` shadow word holds ``{~r, r}``; ``sep_ras_o.lc_sigint_err`` = 0;
                    ``DEMOTE_1`` and ``DEMOTE_2`` read the RW1S golden in every state (``dem=``
                    is the readback); each output pair is complementary, differs from the
                    undemoted reference pair of the first leg A read when its register is
                    demoted and equals it otherwise. Leg C also grades a cell right after
                    its first cold reset (``after=reset``): both registers read 0.
                    Hook control at the leg A read: the strap port and the latched
                    ``secure_tm_o`` equal s (``CHK-HOOK FAIL`` otherwise).
                    In leg C the SEC_DIS cell is all ones with ``security_disable_o``
                    high and the cell after the mismatch is the demotion row with it
                    low. The RMA_CHIPLET SEC_DIS cell is logged ``ctl=1``. Each
                    leg C demotion cell also requires both DEMOTE registers equal
                    to the RW1S golden; its write response is logged
                    (``INFO-LCC-WR-RESP``), not graded. Leg A also
                    grades the cell after the SEC_DIS demotion step
                    (``after=sdis_demote_mismatch``): the DEMOTE_1 row of the state.
  CHK-LC-STATE-PORT every CHK-FEAT-CELL cell: the ``lc_state_o`` port (tap
                    ``lc_state_probe_o``) equals the ``LC_STATE`` shadow byte and
                    ``{~r, r}`` (``doc/integrator/src/smu-sep.adoc``, ``lc_state_o``;
                    ``otp_fuse_controller.adoc``, LC_STATE encoding).
  CHK-FEAT-PORT     every CHK-FEAT-CELL cell, and leg A with SEC_DIS 1: the 64-bit
                    ``feat_ctrl_o`` port equals the profile row
                    (``port_table.adoc:111``: "1 = enabled", "as ``FEAT_CTRL``";
                    ``lifecycle_controller.adoc:197``, ``:360-398``, and ``:336-337``
                    for SEC_DIS 1). An X or Z bit fails.
                    The SEC_DIS cell of leg A is all ones in every leaf, so a bit that
                    is stuck at 0 fails there.
  CHK-FEAT-PORT-SENSE every cold reset of the leaf: ``feat_ctrl_o`` reads 0 on every
                    clk_i edge with ``rst_ni`` high, ``sep_fuse_sense_done_o`` 0 and SEC_DIS 0
                    (``phase=presense``; the INVALID profile and the reset value,
                    ``lifecycle_controller.adoc:147-148``, ``:885-887``), then the
                    undemoted profile row after sensing (``phase=sensed``).
                    ``contrast`` is 0 when that row is 0.
  CHK-SDIS-DEMOTE-SET leg A, every leaf: after a TOKEN_ZERO match raises
                    ``security_disable_o``, a write of ``demote`` (with a marker bit) to
                    ``DEMOTE_1`` reads back ``demote`` 1 and ``lock`` 0, and
                    ``FEAT_CTRL`` (register and probe) is all ones with
                    ``security_disable_o`` still high. ``demote`` sets while ``lock``
                    is 0 with no SEC_DIS term (``lifecycle_controller.adoc``,
                    Programming and Locking). A TOKEN_OTHER mismatch then clears
                    SEC_DIS and the next CHK-FEAT-CELL is the DEMOTE_1 row. Both
                    lines log ``sdis_contrast`` and ``demote_contrast``; the
                    ``FEAT_CTRL`` part shows the override only with
                    ``sdis_contrast=1`` and the demotion only with
                    ``demote_contrast=1`` (TEST_DEV with zero disable vectors, as in
                    leg E, gives all ones in all three rows).
  CHK-DEMOTE-MARK   every ``DEMOTE_1``/``DEMOTE_2`` write that leaves the register
                    unchanged by the RW1S golden (a blocked ``demote``, a repeated
                    ``lock``, a ``zero`` write, ...) and the leg A SEC_DIS write carry
                    one ``rsvd`` bit k in [63:32] that no write since the cold reset
                    set (k drawn with ``SepSeededRng``); the 64-bit readback right
                    after the write has bit k set. ``rsvd`` is write-one-to-set with no write enable
                    (``sep_lifecycle_ctrl.rdl`` DEMOTE_1/2), so bit k proves that the
                    write reached the register.
  CHK-GATE-BOUND    every read with SEC_DIS 0: no bit outside the OR of the SEC_DIS 0
                    rows of the state (model shadows). A read whose mask is all ones
                    logs ``INFO-GATE-BOUND LOG ... graded=0``.
  CHK-DEMOTE-STEP   leg B: after each operation both demotion registers equal the
                    RW1S golden (``demote`` sets only while ``lock`` is 0; the
                    ``rsvd`` bits [63:2] are write-one-to-set with no lock and hold
                    every bit written since the cold reset,
                    ``sep_lifecycle_ctrl.rdl`` DEMOTE_1/2 ``rsvd``) and ``FEAT_CTRL``
                    equals the row of the cumulative demotion (``rsvd`` is "Not
                    used"). The random sequence draws ``rsvd.<k>`` writes of one
                    bit k in [63:2]. The model holds the marker bits of
                    CHK-DEMOTE-MARK. The write response is not graded.
                    A write of both bits while ``lock`` is 0 sets ``demote`` and
                    ``lock`` together in the model, so this check grades that
                    ``demote`` bit too.
  CHK-DEMOTE-LOCK-ONE-WRITE
                    leg B: after each write of both bits made while ``lock`` is 0,
                    the register reads ``demote`` 1 and ``lock`` 1: while ``lock`` is
                    zero firmware can set ``demote``, and the lock can commit a
                    demoted state (``lifecycle_controller.adoc:437-441``). ``pre_lock``
                    is the ``lock`` bit of the readback before the write. A write of
                    both bits with ``lock`` already 1 logs no line of this check.
  CHK-DEMOTE-ENC    leg B: each output pair is complementary, the pair of a demoted
                    register differs from the undemoted reference pair and an
                    undemoted register keeps it, and each lock probe equals the lock
                    bit of the register.
  CHK-DEMOTE-PAIR-LEVEL
                    each ``lcc_demote_state_<n>_probe_o`` pair is ``{~v, v}`` of the
                    demotion flag v of its register (key manager
                    ``architecture.adoc``, OTP_DEMOTION_STATE, which takes the flags
                    directly): 2'b10 undemoted, 2'b01 demoted. Graded once per register and level: both registers
                    undemoted at the first leg A read and DEMOTE_1 demoted after the
                    leg A SEC_DIS demotion on every seed, DEMOTE_2 demoted in leg C
                    and in leg B when it demotes DEMOTE_2. A required cell that the
                    leaf does not reach is a FAIL line (``reason=not_reached``).
  CHK-DEMOTE-RESET  leg B: after each cold reset both registers read 0, and
                    ``FEAT_CTRL`` and both pairs equal the undemoted reference
                    (``lifecycle_controller.adoc:460-461``; ``rsvd`` reset 0x0,
                    ``sep_lifecycle_ctrl.rdl`` DEMOTE). Each reset follows a
                    non-zero demote and lock vector, except ``stage=clear``, which
                    follows the all-zero vector of cell 00 (vector 0 expected) with
                    ``rsvd`` bit 63 set in both registers (control
                    ``CTRL-DEMOTE-RESET-ARMED``: both read back nonzero, vector 0).
  CHK-DEMOTE-OTP    leg B: the ``LC_STATE`` shadow word equals the staged byte
                    ``{~r, r}`` (and keeps its leg B start value) after
                    every operation and every sense, no bank bit changes
                    (``otp_bank_probe_o``) and no program command reaches
                    ``efuse_shim_command_req_o`` from the first check cycle to the end
                    of the forced block. Control: a frontdoor program of a 0 bit of
                    the first word of the last spare shows one program command with its
                    address, a bank diff of that bit only, and the bit in the shadow
                    after the next sense.
  CHK-RMA-BYPASS    leg D: in RMA_SIP and RMA_CHIPLET both disable shadows read the
                    staged values and ``FEAT_CTRL`` equals the row.
  CHK-DIS-EARLIER   leg D: after a write of ~S to ``SYS_DIS`` and a write to
                    ``SIP_DIS`` that is 0 at S plus one marker bit outside S,
                    ``SIP_DIS`` reads S plus the marker (the marker shows the write
                    landed) and ``FEAT_CTRL`` AND S is 0; both writes
                    answer OKAY (``otp_fuse_controller.adoc:117-120``: a write that a
                    lock blocks completes with SLVERR, and no lock bit is set;
                    ``:573-576``: a set-only field is write-1-to-set); ``DEMOTE_1``
                    and ``DEMOTE_2`` read the RW1S golden after the PROD demotion writes
                    (``dem_regs=``). Control ``CTRL-DIS-START``: ``FEAT_CTRL``
                    (register and probe) equals the start row before the writes.
  CHK-DIS-STEP      leg D: after each walk write the owner shadow equals the OR-merge
                    golden and ``FEAT_CTRL`` the row; after the cold reset both shadows
                    read the staged 0 and ``FEAT_CTRL`` the undemoted row.
  CHK-DTP-FEAT      leg E: ``FEAT_CTRL`` bit k is the inverse of ``SIP_DIS`` bit k for
                    SEP_DBG 0, CHIPLET_DBG 1, SEP_FUSE_DBG 2, SMC_FUSE_DBG 3, SIP_DBG 24.
  CHK-DTP-PORT      leg E: ``sep_fuse_dft_disable_o`` reads 0 (path open) exactly on the
                    cells where SIP_DBG, CHIPLET_DBG, SEP_DBG and SEP_FUSE_DBG are
                    open, and 1 (path disabled) elsewhere; ``smc_fuse_dft_disable_o``
                    the same with SIP_DBG, CHIPLET_DBG and SMC_FUSE_DBG
                    (``doc/integrator/src/smu-sep.adoc:322-325``, "1 (disabled)").
                    Controls: the all-open and the all-closed cell differ on each port;
                    each named bit is closed alone in one cell
                    (``CTRL-DTP-PORT-ALONE``), so each term is graded without another.
  CHK-LCC-PAST-END  leg A, before the fill: 32-bit and 1-byte reads and writes past
                    ``DEMOTE_2`` with nonzero write data answer SLVERR (32-bit read data 0)
                    with the AxID of the access and change no register.
  CTRL-LCC-PAST-END-PINS leg A: the AW, W and AR handshakes of the four past-end accesses
                    and the two fill writes on the s_axi pins carry the AxID, address,
                    AxSIZE, AxPROT and write strobe that the leg drew for them, in
                    issue order, with no fill request (AxID 1 to 3) missing or added.
  CHK-DEMOTE-RSVD-FILL leg A: a 64-bit write of the whole ``rsvd`` field to each DEMOTE
                    register reads back the RW1S golden with every ``rsvd`` bit set and
                    ``FEAT_CTRL`` keeps its row; after the leg A cold reset both read 0.
  CTRL-BIND         (control, every leaf, before leg A) the SHA-256 of 32 zero
                    bytes equals the bench SEC_DIS digest.

Logged, not graded: ``INFO-LCC-WR-RESP`` gives the response of every DEMOTE write with
``applied=0`` for a write the RW1S golden leaves without effect (no document states the
response of a write the block does not apply).

``secure_tm_req_i`` is s in leg A and 0 in every follow-on leg. The leg E walk sets
the five named bits in the drawn order; the plan draws a permutation of the bits
0, 1, 2, 3 and 24 (SIP_DBG). Then each bit but the first is set alone after a cold reset.
"""

from __future__ import annotations

import copy
from itertools import zip_longest

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog
from env.sep_decode_resp import expected_unbacked, sep_map_row
from env.sep_efuse_bank_watch import SepEfuseBank, SepShimCmdMonitor, diff_is_exactly, diff_log
from env.sep_efuse_image import LC_FIELD_MASK, LC_WORD_IDX, lc_encode
from env.sep_efuse_plan import (
    CODE_MATCH,
    CODE_MISMATCH,
    DFT_GATE_BITS,
    DIS_GROUPS,
    LEG_B,
    LEG_C,
    LEG_D_EARLIER,
    LEG_D_RMA,
    LEG_D_WALK,
    LEG_E,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    ST_PROD,
    ST_RMA_CHIPLET,
    ST_TEST_DEV,
    TOKEN_OTHER,
    TOKEN_ZERO,
    feat_ctrl_profile,
    field_word,
    lc_state_class,
    plan,
    program_addr_word,
    program_ctrl_word,
    shadow_addr,
)
from env.sep_efuse_test_lib import (
    SepEfuseFd,
    StrapHold,
    bit,
    ctrl_bind,
    hook_fail,
    log_line,
    rst_pulse,
    sec_dis_go,
    shadow_word,
    wait_bit,
)
from env.sep_fabric_common import RESP_OKAY
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL, SEP_LIFECYCLE_CTRL

TEST = "sep_lcc_feat_ctrl_state_matrix_rand_test"

FEAT_CTRL = SEP_LIFECYCLE_CTRL.addr("FEAT_CTRL")
DEMOTE_ADDR = {1: SEP_LIFECYCLE_CTRL.addr("DEMOTE_1"), 2: SEP_LIFECYCLE_CTRL.addr("DEMOTE_2")}
DEMOTE_BIT = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "demote")
LOCK_BIT = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "lock")
DEMOTE_OP = {"demote": DEMOTE_BIT, "lock": LOCK_BIT, "zero": 0, "both": DEMOTE_BIT | LOCK_BIT}
OP_NAME = {"demote": "set_demote", "lock": "set_lock", "zero": "zero", "both": "set_both"}
RSVD_MASK = SEP_LIFECYCLE_CTRL.field_mask("DEMOTE_1", "rsvd")
RSVD_BITS = tuple(b for b in range(64) if (RSVD_MASK >> b) & 1)
# Marker bits sit in the upper 32-bit lane: the FCOV write class of a DEMOTE write
# (sep_lc_demote_lock_cg) reads the low lane, which then carries the op value alone.
MARK_BITS = tuple(b for b in RSVD_BITS if b >= 32)
# rsvd bit both DEMOTE registers hold before the stage=clear cold reset.
CLEAR_ARM_BIT = 1 << MARK_BITS[-1]
# Salt of the marker-bit stream; the leaf plan draws nothing from it.
_MARK_SALT = 0x4D41_524B_4445_4D4F
# Salt of the leg A fill and past-end stream.
_FILL_SALT = 0x4649_4C4C_5041_5354
# The lifecycle page and the first byte past its last register (DEMOTE_2, 64 bits).
LCC_ROW = sep_map_row(FEAT_CTRL)
LCC_PAST_END = DEMOTE_ADDR[2] + 8
# Page-offset bits that every past-end word address of leg A sets.
PAST_END_BITS = 0x2A0
# AxID of the leg A fill and past-end accesses: the IDs of the CPU LSU other than 0.
FILL_IDS = (1, 2, 3)
# Pinned cells: plan seed and the draw the cell needs.
_PIN = {
    "rma_chiplet_c": (
        85,
        lambda p: p.leg["leg"] == LEG_C and lc_state_class(p.lc_raw) == ST_RMA_CHIPLET,
    ),
    "test_dev_b": (
        21,
        lambda p: p.leg["leg"] == LEG_B and lc_state_class(p.lc_raw) == ST_TEST_DEV,
    ),
    "prod_b": (35, lambda p: p.leg["leg"] == LEG_B and lc_state_class(p.lc_raw) == ST_PROD),
    "leg_e": (3, lambda p: p.leg["leg"] == LEG_E),
}


def _pin(seed: int) -> tuple[str | None, int]:
    """Pinned cell and plan seed: no cell and the run seed without ``+sep_pin_cell``."""
    cell = cocotb.plusargs.get("sep_pin_cell")
    if cell is None:
        return None, seed
    if cell not in _PIN:
        raise AssertionError(f"SETUP FAIL seed={seed} reason=unknown sep_pin_cell {cell!r}")
    return cell, int(cocotb.plusargs.get("sep_pin_plan_seed", _PIN[cell][0]))


def _op_value(op: str) -> int:
    """Write data of a leg-B op; ``rsvd.<k>`` sets bit k of the ``rsvd`` field."""
    if op.startswith("rsvd."):
        return 1 << int(op.split(".")[1])
    return DEMOTE_OP[op]


DIS_ADDR = {"SIP_DIS": shadow_addr("SIP_DIS"), "SYS_DIS": shadow_addr("SYS_DIS")}
PROGRAM_DONE = EFUSE_INTERFACE_CTRL.field_mask("EFUSE_PROGRAM_CTRL", "program_done")
M32 = 0xFFFF_FFFF
M64 = (1 << 64) - 1
ALL_ONES = M64
# Leg E disable bits, positions from the RDL LC_DISABLE fields (lifecycle_controller.adoc,
# Disable Vector Format and Debug and Test Port Path Gating).
SEP_DBG, CHIPLET_DBG, SEP_FUSE_DBG, SMC_FUSE_DBG, SIP_DBG = DFT_GATE_BITS
LEG_E_ORDER = (SEP_DBG, CHIPLET_DBG, SEP_FUSE_DBG, SMC_FUSE_DBG, SIP_DBG)
LEG_E_ALONE = {
    1 << SEP_DBG: "SEP_DBG",
    1 << CHIPLET_DBG: "CHIPLET_DBG",
    1 << SEP_FUSE_DBG: "SEP_FUSE_DBG",
    1 << SMC_FUSE_DBG: "SMC_FUSE_DBG",
    1 << SIP_DBG: "SIP_DBG",
}
SEP_CASE_BITS = (SIP_DBG, CHIPLET_DBG, SEP_DBG, SEP_FUSE_DBG)
SMC_CASE_BITS = (SIP_DBG, CHIPLET_DBG, SMC_FUSE_DBG)
# Bounds (clocks or reads). A timeout fails the check the wait feeds.
SDIS_BOUND = 200
MATCH_READS = 400
PROGRAM_READS = 400
SENSE_BOUND = 20_000


async def _sample_presense_port(edges: list[tuple[str, ...]]) -> None:
    """Append (``rst_ni``, sense done, SEC_DIS, ``feat_ctrl_o``) on each clk_i edge of a cold
    reset, from the first with ``rst_ni`` not 0 after a low to the last before sense done.

    Start it before the reset. It returns on the edge that shows
    ``sep_fuse_sense_done_o`` 1, which it leaves out. The samples are bit strings, so X
    and Z stay visible.
    """
    dut = cocotb.top
    seen_low = False
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        rst, done = str(dut.rst_ni.value), str(dut.sep_fuse_sense_done_o.value)
        if rst == "0":
            seen_low = True
        elif seen_low:
            if done == "1":
                return
            sdis = str(dut.lcc_security_disable_probe_o.value)
            edges.append((rst, done, sdis, str(dut.feat_ctrl_o.value)))


def _port_text(bits: str) -> str:
    """A 64-bit port sample in hex, or in binary when a bit is X or Z."""
    return f"0x{int(bits, 2):016x}" if set(bits) <= {"0", "1"} else f"0b{bits}"


async def _sample_lsu_requests(seen: dict[str, list]) -> None:
    """Append each AW and AR handshake on the ``s_axi_*`` ports to ``seen`` as (AxID,
    address, AxSIZE, AxPROT) and each W handshake as (strobe,), until killed. A field
    with an X or Z bit is None."""
    dut = cocotb.top
    chans = {
        "aw": (
            dut.s_axi_awvalid,
            dut.s_axi_awready,
            (dut.s_axi_awid, dut.s_axi_awaddr, dut.s_axi_awsize, dut.s_axi_awprot),
        ),
        "w": (dut.s_axi_wvalid, dut.s_axi_wready, (dut.s_axi_wstrb,)),
        "ar": (
            dut.s_axi_arvalid,
            dut.s_axi_arready,
            (dut.s_axi_arid, dut.s_axi_araddr, dut.s_axi_arsize, dut.s_axi_arprot),
        ),
    }
    while True:
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        for ch, (valid, ready, fields) in chans.items():
            if str(valid.value) == "1" and str(ready.value) == "1":
                seen[ch].append(
                    tuple(int(f.value) if f.value.is_resolvable else None for f in fields)
                )


def _req_text(req: tuple[int | None, ...] | None) -> str:
    """A request as AxID/address/AxSIZE/AxPROT[/strobe], X for an unknown field."""
    if req is None:
        return "none"
    return "/".join("X" if v is None else f"0x{v:x}" for v in req)


def gate_mask(raw: int, sip: int, sys_: int) -> int:
    """OR of the SEC_DIS = 0 profile rows of the state for the given shadows."""
    out = 0
    for d1 in (0, 1):
        for d2 in (0, 1):
            out |= feat_ctrl_profile(raw, sip, sys_, demote_1=d1, demote_2=d2).value
    return out


def gate_bound_graded(p) -> bool:
    """True when some SEC_DIS 0 read of the leaf plan has a mask that is not all ones."""
    raw, leg = p.lc_raw, p.leg["leg"]
    masks = [gate_mask(raw, p.sip_dis, p.sys_dis)]
    if leg == LEG_D_WALK:
        sh = {"SIP_DIS": 0, "SYS_DIS": 0}
        for st in p.leg["walk"]:
            sh[st["owner"]] |= 1 << st["bit"]
            masks.append(gate_mask(raw, sh["SIP_DIS"], sh["SYS_DIS"]))
    elif leg == LEG_D_EARLIER:
        masks.append(gate_mask(raw, p.sip_dis, ~p.sip_dis & M64))
    return any(m != ALL_ONES for m in masks)


@pyuvm.test()
class sep_lcc_feat_ctrl_state_matrix_rand_test(StrapHold, sep_base_test):
    """FEAT_CTRL, demotion, disable-vector owners and DFT fuse ports follow the profile."""

    # A +sep_efuse_preload entry names the t=0 image of its pinned plan; the base
    # test fails CTRL-EFUSE-PRELOAD-IMAGE when the image differs from that file.
    efuse_preload_is_image = True

    required_evidence = (
        "CHK-FEAT-CELL",
        "CHK-LC-STATE-PORT",
        "CHK-FEAT-PORT",
        "CHK-FEAT-PORT-SENSE",
        "CHK-SDIS-DEMOTE-SET",
        "CHK-DEMOTE-MARK",
        "CHK-DEMOTE-PAIR-LEVEL",
        "CHK-DEMOTE-RSVD-FILL",
        "CHK-LCC-PAST-END",
    )

    # -- samples and model ---------------------------------------------------

    def _pair(self, reg: int) -> int:
        return self.rd_known(getattr(cocotb.top, f"lcc_demote_state_{reg}_probe_o")) & 0x3

    def _pair_level(self, reg: int, demoted: int, pair: int) -> None:
        """Grade the output pair of ``reg`` against ``{~v, v}`` once per (reg, level)."""
        if (reg, demoted) in self.pair_level_graded:
            return
        self.pair_level_graded.add((reg, demoted))
        want = (demoted ^ 1) << 1 | demoted
        self.chk.ok(
            "DEMOTE-PAIR-LEVEL",
            pair == want,
            reg=reg,
            state=self.state,
            demoted=demoted,
            pair=f"0b{pair:02b}",
            exp=f"0b{want:02b}",
        )

    def _golden(self):
        return feat_ctrl_profile(
            self.raw,
            self.sip_m,
            self.sys_m,
            demote_1=self.dem[1][0],
            demote_2=self.dem[2][0],
            sec_dis=self.sdis,
        )

    def _dem_value(self, reg: int) -> int:
        d, lk = self.dem[reg]
        return (DEMOTE_BIT if d else 0) | (LOCK_BIT if lk else 0) | self.rsvd[reg]

    def _vec(self) -> int:
        return self.dem[1][0] << 3 | self.dem[1][1] << 2 | self.dem[2][0] << 1 | self.dem[2][1]

    def _apply_op(self, reg: int, op: str) -> None:
        """RW1S golden (sep_lifecycle_ctrl.adoc DEMOTE_1/2; lifecycle_controller.adoc,
        Programming and Locking): demote sets only while lock is 0, lock always sets,
        a zero write changes nothing. A write of both bits with lock 0 sets both
        (lifecycle_controller.adoc:437-441); with lock 1 it changes nothing."""
        self.both_unlocked = None
        if op.startswith("rsvd."):
            self.rsvd[reg] |= _op_value(op) & RSVD_MASK
        elif op == "demote" and not self.dem[reg][1]:
            self.dem[reg][0] = 1
        elif op == "lock":
            self.dem[reg][1] = 1
        elif op == "both":
            if not self.dem[reg][1]:
                self.both_unlocked = reg
                self.dem[reg][0] = 1
            self.dem[reg][1] = 1

    async def _feat(self) -> tuple[int, int]:
        reg = await self.fd.rd64(FEAT_CTRL)
        probe = self.rd_known(cocotb.top.lcc_feat_ctrl_probe_o)
        self._gate_bound(reg)
        return reg, probe

    def _gate_bound(self, feat: int) -> None:
        if self.sdis:
            return
        mask = gate_mask(self.raw, self.sip_m, self.sys_m)
        if mask == ALL_ONES:
            log_line(
                self.logger,
                "INFO-GATE-BOUND",
                self.seed,
                state=self.state,
                mask="all_ones",
                graded=0,
            )
            return
        extra = feat & ~mask & M64
        self.chk.ok(
            "GATE-BOUND",
            extra == 0,
            state=self.state,
            mask=f"0x{mask:016x}",
            feat=f"0x{feat:016x}",
            extra_bits=f"0x{extra:x}",
        )

    async def _cold_reset(self, *, strap: int | None = None) -> None:
        """Cold reset with clocks running; the strap changes only while rst_ni is low.

        Grades CHK-FEAT-PORT-SENSE over the reset.
        """
        edges: list[tuple[str, ...]] = []
        sampler = cocotb.start_soon(_sample_presense_port(edges))
        await rst_pulse(self, strap=strap)
        await self.wait_fuse_sense(max_cycles=SENSE_BOUND)
        await sampler
        self.cfg.reset_done.set()
        self.sip_m, self.sys_m = self.p.sip_dis, self.p.sys_dis
        self.dem = {1: [0, 0], 2: [0, 0]}
        self.both_unlocked: int | None = None
        self.rsvd = {1: 0, 2: 0}
        self.sdis = 0
        self._feat_port_sense(edges)

    def _feat_port_sense(self, edges: list[tuple[str, ...]]) -> None:
        """CHK-FEAT-PORT-SENSE: ``feat_ctrl_o`` is 0 until sensing completes, then the row.

        A SEC_DIS match kept through the reset gives all ones (security_disable.adoc:63-64),
        so SEC_DIS must read 0 on every graded edge.
        """
        bad = [(k, e) for k, e in enumerate(edges) if e != ("1", "0", "0", "0" * 64)]

        def text(item) -> str:
            k, (rst, done, sdis, port) = item
            return f"edge:{k},rst_ni:{rst},sense_done:{done},sec_dis:{sdis},port:{_port_text(port)}"

        self.chk.ok(
            "FEAT-PORT-SENSE",
            bool(edges) and not bad,
            phase="presense",
            edges=len(edges),
            bad_edges=len(bad),
            first_bad=text(bad[0]) if bad else "none",
            last_bad=text(bad[-1]) if bad else "none",
            exp="0x0000000000000000",
        )
        row = self._golden()
        port = str(cocotb.top.feat_ctrl_o.value)
        self.chk.ok(
            "FEAT-PORT-SENSE",
            port == f"{row.value:064b}",
            phase="sensed",
            state=self.state,
            port=_port_text(port),
            exp=f"0x{row.value:016x}",
            contrast=int(row.value != 0),
            row=row.row,
        )

    def _feat_port(self, leg: str, after: str) -> None:
        """CHK-FEAT-PORT: ``feat_ctrl_o`` equals the profile row of the cell, all 64 bits."""
        row = self._golden()
        port = str(cocotb.top.feat_ctrl_o.value)
        self.chk.ok(
            "FEAT-PORT",
            port == f"{row.value:064b}",
            leg=leg,
            raw=f"0x{self.raw:x}",
            state=self.state,
            secdis=self.sdis,
            port=_port_text(port),
            exp=f"0x{row.value:016x}",
            row=row.row,
            after=after,
        )

    async def _feat_cell(
        self,
        leg: str,
        reg: int,
        probe: int,
        *,
        sdis_port,
        ctl: int = 0,
        step_ok: bool = True,
        **extra,
    ) -> None:
        row = self._golden()
        lcw = shadow_word(self, LC_WORD_IDX)
        sigint = bit(self, "lcc_sigint_err_probe_o")
        sdis_ok = sdis_port == "na" or sdis_port == self.sdis
        got = {r: await self.fd.rd64(DEMOTE_ADDR[r]) for r in (1, 2)}
        exp = {r: self._dem_value(r) for r in (1, 2)}
        pairs = {r: self._pair(r) for r in (1, 2)}
        port = self.rd_known(cocotb.top.lc_state_probe_o) & LC_FIELD_MASK
        if self.ref_pairs is None and exp[1] == exp[2] == 0:
            self.ref_pairs = dict(pairs)
        for r in (1, 2):
            self._pair_level(r, int(bool(exp[r] & DEMOTE_BIT)), pairs[r])
        self.chk.ok(
            "LC-STATE-PORT",
            port == lcw & LC_FIELD_MASK == lc_encode(self.raw),
            leg=leg,
            raw=f"0x{self.raw:x}",
            lc_state_o=f"0x{port:02x}",
            lc_shadow=f"0x{lcw & LC_FIELD_MASK:02x}",
            exp=f"0x{lc_encode(self.raw):02x}",
            secdis=self.sdis,
            after=extra.get("after", "na"),
        )
        self._feat_port(leg, extra.get("after", "na"))
        pairs_ok = self.ref_pairs is not None and all(
            pairs[r] in (0b01, 0b10)
            and (pairs[r] != self.ref_pairs[r]) == bool(exp[r] & DEMOTE_BIT)
            for r in (1, 2)
        )
        self.chk.ok(
            "FEAT-CELL",
            reg == row.value
            and probe == row.value
            and lcw & LC_FIELD_MASK == lc_encode(self.raw)
            and sigint == 0
            and sdis_ok
            and got == exp
            and pairs_ok
            and step_ok,
            leg=leg,
            raw=f"0x{self.raw:x}",
            state=self.state,
            dem=f"{got[1] & DEMOTE_BIT}{got[2] & DEMOTE_BIT}",
            dem_regs=f"0x{got[1]:x}/0x{got[2]:x}",
            dem_exp=f"0x{exp[1]:x}/0x{exp[2]:x}",
            pairs=f"0b{pairs[1]:02b}/0b{pairs[2]:02b}",
            pairs_ref=(
                f"0b{self.ref_pairs[1]:02b}/0b{self.ref_pairs[2]:02b}" if self.ref_pairs else "na"
            ),
            secdis=self.sdis,
            stm=self._strap,
            sip=f"0x{self.sip_m:016x}",
            sys=f"0x{self.sys_m:016x}",
            exp=f"0x{row.value:016x}",
            got=f"0x{reg:016x}",
            probe=f"0x{probe:016x}",
            lc_shadow=f"0x{lcw & LC_FIELD_MASK:02x}",
            rsvd=f"0x{lcw & ~LC_FIELD_MASK & M32:x}",
            sigint=sigint,
            row=row.row,
            sdis_port=sdis_port,
            ctl=ctl,
            src=row.source,
            **extra,
        )

    # -- leg A ---------------------------------------------------------------

    def _strap_hook(self) -> int:
        """Hook control of the strap drive: the DUT port ``secure_tm_req_i`` (bench net
        ``test_en_strap_i``) and the latched ``secure_tm_o`` both equal s; a miss ends the
        leaf (``CHK-HOOK FAIL``)."""
        port = bit(self, "test_en_strap_i")
        latched = bit(self, "secure_tm_o")
        if port != self._strap or latched != self._strap:
            hook_fail(
                self.chk,
                reason="strap",
                stm=self._strap,
                strap_port=port,
                secure_tm_o=latched,
            )
        self.chk.ctrl("HOOK", True, reason="strap", stm=self._strap, strap_port=port)
        return port

    async def _leg_a(self) -> None:
        reg, probe = await self._feat()
        self._strap_hook()
        await self._feat_cell("a", reg, probe, sdis_port=bit(self, "lcc_security_disable_probe_o"))
        await self._leg_a_sdis_demote()
        close_graded_window(self.logger)
        await self._leg_a_fill()
        await self._cold_reset(strap=0)
        await self._leg_a_fill_reset()
        open_graded_window(TEST, self.logger)

    def _fill_attr(self) -> dict:
        """AxID from ``FILL_IDS`` and AxPROT with bit 2 (instruction) set."""
        return {
            "axi_id": self.fill_rng.choice(FILL_IDS),
            "prot": 0b100 | self.fill_rng.randrange(0, 4),
        }

    async def _fill_access(self, op: str, addr: int, data: int, length: int, attr: dict):
        """One access of the fill leg; its request joins the CTRL-LCC-PAST-END-PINS list.

        The strobe sets the byte lanes of the access on the 64-bit bus.
        """
        size = length.bit_length() - 1
        req = (attr["axi_id"], addr, size, attr["prot"])
        if op == "w":
            self.fill_req["wr"].append((*req, ((1 << length) - 1) << (addr % 8)))
        else:
            self.fill_req["rd"].append(req)
        return await self.fd.access(
            SepAxiOp.READ if op == "r" else SepAxiOp.WRITE,
            addr,
            data,
            length=length,
            size=size,
            ungraded_read=True,
            unverified_write=True,
            **attr,
        )

    async def _leg_a_fill(self) -> None:
        """The fill leg with its s_axi pins sampled.

        CTRL-LCC-PAST-END-PINS: the pins carry each request as drawn. The readbacks
        between the accesses use AxID 0, which ``FILL_IDS`` does not hold, so the AxID
        selects the requests of the leg. One access is in flight at a time, so the k-th
        W beat belongs to the k-th AW.
        """
        self.fill_req: dict[str, list] = {"wr": [], "rd": []}
        pins: dict[str, list] = {"aw": [], "w": [], "ar": []}
        sampler = cocotb.start_soon(_sample_lsu_requests(pins))
        try:
            await self._fill_steps()
        finally:
            sampler.kill()
        writes = [(*aw, *w) for aw, w in zip(pins["aw"], pins["w"])]
        seen = {
            "wr": [req for req in writes if req[0] != 0],
            "rd": [req for req in pins["ar"] if req[0] != 0],
        }
        diffs = [
            f"{ch}[{k}]:seen={_req_text(got)},want={_req_text(want)}"
            for ch in seen
            for k, (got, want) in enumerate(zip_longest(seen[ch], self.fill_req[ch]))
            if got != want
        ]
        self.chk.ctrl(
            "LCC-PAST-END-PINS",
            not diffs and len(pins["aw"]) == len(pins["w"]),
            wr=len(seen["wr"]),
            rd=len(seen["rd"]),
            aw_beats=len(pins["aw"]),
            w_beats=len(pins["w"]),
            wr_seen=[_req_text(req) for req in seen["wr"]],
            rd_seen=[_req_text(req) for req in seen["rd"]],
            diffs=",".join(diffs[:4]) or "none",
        )

    async def _fill_steps(self) -> None:
        """Accesses past the block end, then every ``rsvd`` bit of both DEMOTE registers set.

        CHK-LCC-PAST-END: a 32-bit read and write at a drawn word past the last
        register with ``PAST_END_BITS`` set answer the Past Extent cell of the page
        (``hw/sys/sep/regs/gen/adoc/memory_map.adoc``), and a 1-byte read and write at
        byte 3 of that word answer its response (``hw/sys/sep/doc/memory_map.adoc``: the
        block answers SLVERR to an access past the end of its last register); both
        DEMOTE registers and ``FEAT_CTRL`` keep their values. The write data is nonzero
        and ``DEMOTE_2`` holds no ``rsvd`` bit here, so a write that lands on a DEMOTE
        register changes a readback. The response carries the AxID of the access (AMBA
        AXI: RID and BID match ARID and AWID). The 1-byte read data is logged.

        CHK-DEMOTE-RSVD-FILL: a 64-bit write of the whole ``rsvd`` field [63:2] to each
        register reads back the RW1S golden with every ``rsvd`` bit set, the response
        carries the AxID of the write, and ``FEAT_CTRL`` (register and probe) keeps its
        row (``sep_lifecycle_ctrl.rdl`` DEMOTE_1/2: ``rsvd`` is write-one-to-set and
        "Not used"). The write response is logged (``INFO-LCC-WR-RESP``).
        """
        lo, hi = LCC_PAST_END - LCC_ROW.base, LCC_ROW.end + 1 - LCC_ROW.base
        off = 4 * self.fill_rng.randrange(-(-lo // 4), hi // 4) | PAST_END_BITS
        word = LCC_ROW.base + off
        for op, addr, length in (
            ("r", word, 4),
            ("w", word, 4),
            ("r", word + 3, 1),
            ("w", word + 3, 1),
        ):
            exp = expected_unbacked(word, op)
            attr = self._fill_attr()
            wdata = self.fill_rng.randrange(1, 1 << (8 * length))
            seq = await self._fill_access(op, addr, wdata, length, attr)
            data_ok = op == "w" or length == 1 or (seq.rdata & M32) == exp.rdata
            d1, d2 = await self.fd.rd64(DEMOTE_ADDR[1]), await self.fd.rd64(DEMOTE_ADDR[2])
            feat, probe = await self._feat()
            row = self._golden().value
            keep = d1 == self._dem_value(1) and d2 == self._dem_value(2) and feat == probe == row
            self.chk.ok(
                "LCC-PAST-END",
                int(seq.resp_code) == exp.resp
                and seq.resp_id == attr["axi_id"]
                and data_ok
                and keep,
                op=op,
                addr=f"0x{addr:08x}",
                bytes=length,
                axi_id=attr["axi_id"],
                resp_id=seq.resp_id,
                prot=attr["prot"],
                resp=int(seq.resp_code),
                exp_resp=exp.resp,
                wdata=f"0x{wdata:0{2 * length}x}" if op == "w" else "-",
                rdata=f"0x{seq.rdata & M32:08x}" if op == "r" else "-",
                exp_rdata=f"0x{exp.rdata:08x}" if op == "r" and length == 4 else "-",
                regs_kept=int(keep),
                d1=f"0x{d1:016x}",
                d2=f"0x{d2:016x}",
            )
        for reg in (1, 2):
            attr = self._fill_attr()
            seq = await self._fill_access("w", DEMOTE_ADDR[reg], RSVD_MASK, 8, attr)
            self.chk.info(
                "LCC-WR-RESP",
                reg=f"DEMOTE_{reg}",
                op="rsvd_fill",
                applied=int(self.rsvd[reg] != RSVD_MASK),
                secdis=self.sdis,
                wdata=f"0x{RSVD_MASK:016x}",
                resp=int(seq.resp_code),
            )
            self.rsvd[reg] = RSVD_MASK
            got = await self.fd.rd64(DEMOTE_ADDR[reg])
            feat, probe = await self._feat()
            exp = self._dem_value(reg)
            row = self._golden().value
            self.chk.ok(
                "DEMOTE-RSVD-FILL",
                got == exp and seq.resp_id == attr["axi_id"] and feat == row and probe == row,
                step="fill",
                reg=reg,
                axi_id=attr["axi_id"],
                resp_id=seq.resp_id,
                prot=attr["prot"],
                got=f"0x{got:016x}",
                exp=f"0x{exp:016x}",
                feat=f"0x{feat:016x}",
                probe=f"0x{probe:016x}",
                feat_exp=f"0x{row:016x}",
            )

    async def _leg_a_fill_reset(self) -> None:
        """CHK-DEMOTE-RSVD-FILL, after the leg A cold reset: both registers read 0
        (``sep_lifecycle_ctrl.rdl`` reset value 0; ``lifecycle_controller.adoc``: a cold
        reset clears the demotion)."""
        for reg in (1, 2):
            got = await self.fd.rd64(DEMOTE_ADDR[reg])
            self.chk.ok("DEMOTE-RSVD-FILL", got == 0, step="reset", reg=reg, got=f"0x{got:016x}")

    async def _leg_a_sdis_demote(self) -> None:
        """DEMOTE_1 write while SEC_DIS is 1, then the cell after the mismatch.

        ``demote`` sets while ``lock`` is 0 with no SEC_DIS term
        (``lifecycle_controller.adoc``, Programming and Locking), and SEC_DIS forces
        ``FEAT_CTRL`` all ones (Overrides and Final Gates). After the TOKEN_OTHER
        mismatch the cell is the DEMOTE_1 row of the state. Both lines carry
        ``sdis_contrast`` (the undemoted row is not all ones) and ``demote_contrast``
        (the DEMOTE_1 row differs from the undemoted row): a value of 0 means the drawn
        state and vectors give equal rows, so that line cannot show the override or
        the demotion.
        """
        undemoted = self._golden().value
        code, reads = await sec_dis_go(self.fd, TOKEN_ZERO, CODE_MATCH, max_reads=MATCH_READS)
        rose = await wait_bit(self, "lcc_security_disable_probe_o", 1, SDIS_BOUND)
        if code != CODE_MATCH or rose is None:
            hook_fail(
                self.chk,
                reason="security_disable_o did not rise on the leg A TOKEN_ZERO match",
                code=f"0x{(code or 0):02x}",
                reads=reads,
            )
        self.sdis = 1
        sdis_wr = bit(self, "lcc_security_disable_probe_o")
        got = await self._write_demote(1, "demote", mark=True)
        self.sdis = 0
        contrast = {
            "sdis_contrast": int(undemoted != ALL_ONES),
            "demote_contrast": int(self._golden().value != undemoted),
        }
        self.sdis = 1
        reg, probe = await self._feat()
        sdis_rd = bit(self, "lcc_security_disable_probe_o")
        row = self._golden()
        self.chk.ok(
            "SDIS-DEMOTE-SET",
            sdis_wr == 1
            and sdis_rd == 1
            and got is not None
            and got & (DEMOTE_BIT | LOCK_BIT) == DEMOTE_BIT
            and reg == row.value == ALL_ONES
            and probe == row.value,
            state=self.state,
            stm=self._strap,
            sdis_port=f"{sdis_wr}/{sdis_rd}",
            demote1_rd=f"0x{(got or 0):016x}",
            demote=int(bool((got or 0) & DEMOTE_BIT)),
            lock=int(bool((got or 0) & LOCK_BIT)),
            feat=f"0x{reg:016x}",
            probe=f"0x{probe:016x}",
            exp=f"0x{row.value:016x}",
            row=row.row,
            **contrast,
        )
        self._feat_port("a", "sdis_demote")
        code, reads = await sec_dis_go(self.fd, TOKEN_OTHER, CODE_MISMATCH, max_reads=MATCH_READS)
        fell = await wait_bit(self, "lcc_security_disable_probe_o", 0, SDIS_BOUND)
        self.sdis = 0
        reg, probe = await self._feat()
        await self._feat_cell(
            "a",
            reg,
            probe,
            sdis_port=bit(self, "lcc_security_disable_probe_o"),
            step_ok=code == CODE_MISMATCH and fell is not None,
            after="sdis_demote_mismatch",
            code_mismatch=f"0x{(code or 0):02x}",
            mismatch_reads=reads,
            **contrast,
        )

    # -- leg B ---------------------------------------------------------------

    async def _cycle(self, step: str, reg: int | None, op: str | None) -> None:
        r1 = await self.fd.rd64(DEMOTE_ADDR[1])
        r2 = await self.fd.rd64(DEMOTE_ADDR[2])
        feat, probe = await self._feat()
        pairs = {1: self._pair(1), 2: self._pair(2)}
        locks = {
            1: bit(self, "lcc_demote_lock_1_probe_o"),
            2: bit(self, "lcc_demote_lock_2_probe_o"),
        }
        lcw = shadow_word(self, LC_WORD_IDX)
        diff = self.bank.diff_since(self.snap)
        progs = self.shim.programs_since(self.otp_mark)
        got = {1: r1, 2: r2}
        if op == "both" and self.both_unlocked is not None:
            pre_lock = int(bool(self.regs_rd[reg] & LOCK_BIT))
            self.chk.ok(
                "DEMOTE-LOCK-ONE-WRITE",
                pre_lock == 0 and got[reg] & (DEMOTE_BIT | LOCK_BIT) == DEMOTE_BIT | LOCK_BIT,
                reg=reg,
                pre_lock=pre_lock,
                demote_rd=int(bool(got[reg] & DEMOTE_BIT)),
                lock_rd=int(bool(got[reg] & LOCK_BIT)),
                feat=f"0x{feat:016x}",
                probe=f"0x{probe:016x}",
            )
            self.both_unlocked = None
        self.regs_rd = got
        row = self._golden()
        exp = {1: self._dem_value(1), 2: self._dem_value(2)}
        self.chk.ok(
            "DEMOTE-STEP",
            all(got[r] == exp[r] for r in (1, 2)) and feat == row.value and probe == row.value,
            step=step,
            reg=reg if reg is not None else "na",
            op=OP_NAME.get(op, op) if op else "none",
            reg_exp=f"0x{exp[reg or 1]:x}",
            reg_got=f"0x{got[reg or 1]:x}",
            other_exp=f"0x{exp[3 - (reg or 1)]:x}",
            other_got=f"0x{got[3 - (reg or 1)]:x}",
            feat_exp=f"0x{row.value:016x}",
            feat_got=f"0x{feat:016x}",
            feat_probe=f"0x{probe:016x}",
            row=row.row,
        )
        for r in (1, 2):
            demoted = bool(got[r] & DEMOTE_BIT)
            self._pair_level(r, int(demoted), pairs[r])
            comp = pairs[r] in (0b01, 0b10)
            distinct = pairs[r] != self.ref_pairs[r]
            self.chk.ok(
                "DEMOTE-ENC",
                comp
                and (distinct if demoted else not distinct)
                and locks[r] == int(bool(got[r] & LOCK_BIT)),
                step=step,
                reg=r,
                undemoted=f"0b{self.ref_pairs[r]:02b}",
                demoted=f"0b{pairs[r]:02b}" if demoted else "na",
                pair=f"0b{pairs[r]:02b}",
                complementary=comp,
                distinct=distinct,
                lock_probe=locks[r],
                lock_reg=int(bool(got[r] & LOCK_BIT)),
            )
        self._otp_note(step, lcw, diff, progs)

    def _otp_note(self, step: str, lcw: int, diff, progs) -> None:
        bad = (lcw & LC_FIELD_MASK) != self.staged_lc or lcw != self.ref_lcw or diff or progs
        self.otp_cycles += 1
        if bad:
            self.otp_bad.append(f"{step}:lc=0x{lcw:x},diff={diff_log(diff)},progs={len(progs)}")

    async def _write_demote(self, reg: int, op: str, *, mark: bool = False) -> int | None:
        """DEMOTE write; a write that leaves the register unchanged carries a marker.

        The marker is one ``rsvd`` bit k that no write since the cold reset set; ``rsvd``
        is write-one-to-set with no lock, so the readback of bit k proves that the
        write reached the register (``CHK-DEMOTE-MARK``). ``mark`` adds the marker to a
        write that changes the register too. Returns that readback, or None for a write
        with no marker. The response is logged, not graded (``INFO-LCC-WR-RESP``).
        """
        before = self._dem_value(reg)
        self._apply_op(reg, op)
        applied = self._dem_value(reg) != before
        value = _op_value(op)
        k = None
        if mark or not applied:
            free = [b for b in MARK_BITS if not (self.rsvd[reg] >> b) & 1]
            if not free:
                hook_fail(self.chk, reason="no free rsvd marker bit", reg=reg, op=op)
            k = self.mark_rng.choice(free)
            value = value | (1 << k)
            self.rsvd[reg] |= 1 << k
        resp = await self.fd.wr_graded_by_readback(DEMOTE_ADDR[reg], value, length=8)
        self.chk.info(
            "LCC-WR-RESP",
            reg=f"DEMOTE_{reg}",
            op=OP_NAME.get(op, op),
            applied=applied,
            secdis=self.sdis,
            wdata=f"0x{value:016x}",
            resp=resp,
        )
        if k is None:
            return None
        got = await self.fd.rd64(DEMOTE_ADDR[reg])
        self.chk.ok(
            "DEMOTE-MARK",
            (got >> k) & 1 == 1,
            reg=reg,
            op=OP_NAME.get(op, op),
            applied=applied,
            mark_bit=k,
            got=(got >> k) & 1,
            readback=f"0x{got:016x}",
        )
        return got

    async def _arm_clear_reset(self) -> None:
        """Set ``CLEAR_ARM_BIT`` of both DEMOTE registers before the ``stage=clear`` reset.

        ``rsvd`` is write-one-to-set with RDL reset 0x0 (``sep_lifecycle_ctrl.rdl``
        DEMOTE ``rsvd [63:2] = 0x0``) and ``demote`` and ``lock`` stay 0, so the
        vector stays 0 and both registers are nonzero before the reset. The writes
        run with the owner window closed and fill no DEMOTE write cell.
        """
        close_graded_window(self.logger)
        got = {}
        for reg in (1, 2):
            resp = await self.fd.wr_graded_by_readback(DEMOTE_ADDR[reg], CLEAR_ARM_BIT, length=8)
            self.chk.info(
                "LCC-WR-RESP",
                reg=f"DEMOTE_{reg}",
                op="clear_arm",
                applied=int(self.rsvd[reg] & CLEAR_ARM_BIT == 0),
                secdis=self.sdis,
                wdata=f"0x{CLEAR_ARM_BIT:016x}",
                resp=resp,
            )
            self.rsvd[reg] |= CLEAR_ARM_BIT
            got[reg] = await self.fd.rd64(DEMOTE_ADDR[reg])
        self.regs_rd = got
        open_graded_window(TEST, self.logger)
        exp = {r: self._dem_value(r) for r in (1, 2)}
        self.chk.ctrl(
            "DEMOTE-RESET-ARMED",
            self._vec() == 0 and all(got[r] == exp[r] != 0 for r in (1, 2)),
            vec=f"0x{self._vec():x}",
            demote_1=f"0x{got[1]:016x}",
            demote_2=f"0x{got[2]:016x}",
            exp_1=f"0x{exp[1]:016x}",
            exp_2=f"0x{exp[2]:016x}",
        )

    async def _reset_check(self, stage: str) -> None:
        """Cold reset, then CHK-DEMOTE-RESET. ``stage`` ``clear`` follows vector 0.

        ``regs_before`` is the OR of both registers in the last readback before the reset.
        """
        vec = self._vec()
        vec_ok = vec == 0 if stage == "clear" else vec != 0
        regs_before = self.regs_rd[1] | self.regs_rd[2]
        await self._cold_reset()
        r1 = await self.fd.rd64(DEMOTE_ADDR[1])
        r2 = await self.fd.rd64(DEMOTE_ADDR[2])
        feat, probe = await self._feat()
        pairs = (self._pair(1), self._pair(2))
        lcw = shadow_word(self, LC_WORD_IDX)
        self.otp_after_sense.append(lcw)
        self._otp_note(
            f"reset_{stage}",
            lcw,
            self.bank.diff_since(self.snap),
            self.shim.programs_since(self.otp_mark),
        )
        self.regs_rd = {1: r1, 2: r2}
        self.chk.ok(
            "DEMOTE-RESET",
            vec_ok
            and regs_before != 0
            and r1 == 0
            and r2 == 0
            and feat == self.ref_feat
            and probe == self.ref_feat
            and pairs == (self.ref_pairs[1], self.ref_pairs[2]),
            stage=stage,
            vec_before=f"0x{vec:x}",
            regs_before=f"0x{regs_before:x}",
            regs=f"0x{r1 | r2:x}",
            feat=f"0x{feat:016x}",
            feat_ref=f"0x{self.ref_feat:016x}",
            pairs_ref=int(pairs == (self.ref_pairs[1], self.ref_pairs[2])),
            contract="lifecycle_controller.adoc:460-461",
        )

    async def _leg_b(self) -> None:
        leg = self.p.leg
        self.bank = SepEfuseBank()
        self.snap = self.bank.snapshot()
        self.shim = SepShimCmdMonitor().start()
        await ClockCycles(cocotb.top.clk_i, 2)
        self.otp_mark = self.shim.mark()
        self.otp_bad: list[str] = []
        self.otp_cycles = 0
        self.otp_after_sense: list[int] = []
        self.ref_pairs = {1: self._pair(1), 2: self._pair(2)}
        self.ref_lcw = shadow_word(self, LC_WORD_IDX)
        self.staged_lc = lc_encode(self.raw) & LC_FIELD_MASK
        self.ref_feat = self._golden().value
        if self.state in (ST_TEST_DEV, ST_PROD):
            base = feat_ctrl_profile(self.raw, self.sip_m, self.sys_m).value
            d1 = feat_ctrl_profile(self.raw, self.sip_m, self.sys_m, demote_1=1).value
            d2 = feat_ctrl_profile(self.raw, self.sip_m, self.sys_m, demote_2=1).value
            self.chk.ctrl(
                "DEMOTE-STEP-CONTRAST",
                base != d1 and base != d2,
                state=self.state,
                undemoted=f"0x{base:016x}",
                demote_1=f"0x{d1:016x}",
                demote_2=f"0x{d2:016x}",
            )
        self.logger.info(
            "INFO-LEG-B ref pairs=0b%s/0b%s lc_shadow=0x%x feat=0x%016x",
            format(self.ref_pairs[1], "02b"),
            format(self.ref_pairs[2], "02b"),
            self.ref_lcw,
            self.ref_feat,
        )

        # Cell walk: 00, reset; 10, 11, reset; 01, reset.
        await self._cycle("cell00", None, None)
        await self._arm_clear_reset()
        await self._reset_check("clear")
        await self._write_demote(1, "demote")
        await self._cycle("cell10", 1, "demote")
        await self._write_demote(2, "demote")
        await self._cycle("cell11", 2, "demote")
        self.logger.info("INFO-LEG-B vector before reset=0x%x (cells)", self._vec())
        await self._reset_check("cell")
        await self._write_demote(2, "demote")
        await self._cycle("cell01", 2, "demote")
        self.logger.info("INFO-LEG-B vector before reset=0x%x (cell 01)", self._vec())
        await self._reset_check("cell")

        # Reset vector v: (demote 1, lock 1, demote 2, lock 2) as bits 3..0.
        v = leg["reset_vector"]
        for reg, (dbit, lbit) in ((1, (3, 2)), (2, (1, 0))):
            if (v >> dbit) & 1:
                await self._write_demote(reg, "demote")
                await self._cycle(f"vec_d{reg}", reg, "demote")
            if (v >> lbit) & 1:
                await self._write_demote(reg, "lock")
                await self._cycle(f"vec_l{reg}", reg, "lock")
        self.logger.info("INFO-LEG-B vector before reset=0x%x (v=0x%x)", self._vec(), v)
        await self._reset_check("vec")

        # Random sequence.
        for k, (op, reg) in enumerate(leg["ops"]):
            await self._write_demote(reg, op)
            await self._cycle(f"rand{k}", reg, op)
        self.logger.info("INFO-LEG-B vector before reset=0x%x (random)", self._vec())
        await self._reset_check("rand")

        # Forced block: lock then demote on A, demote then lock on B.
        a = leg["reg_a"]
        b = 3 - a
        for k, (reg, op) in enumerate(
            (
                (a, "lock"),
                (a, "demote"),
                (a, "zero"),
                (a, "lock"),
                (b, "demote"),
                (b, "zero"),
                (b, "lock"),
                (b, "demote"),
                (b, "zero"),
            )
        ):
            await self._write_demote(reg, op)
            await self._cycle(f"forced{k}", reg, op)
        self.logger.info("INFO-LEG-B vector before reset=0x%x (forced)", self._vec())
        await self._reset_check("forced")

        # Control program: one 0 bit of the first word of the last spare.
        close_graded_window(self.logger)
        ctl = leg["ctl_bit"]
        w = field_word(ctl["field"])
        staged = self.p.image.words[w]
        mark = self.shim.mark()
        await self.fd.wr(PROGRAM_ADDR_ADDR, program_addr_word(ctl["addr"]))
        await self.fd.wr(PROGRAM_CTRL_ADDR, program_ctrl_word(go=0))
        await self.fd.wr(PROGRAM_CTRL_ADDR, program_ctrl_word(go=1))
        done = None
        for n in range(1, PROGRAM_READS + 1):
            if await self.fd.rd(PROGRAM_CTRL_ADDR) & PROGRAM_DONE:
                done = n
                break
        progs = self.shim.programs_since(mark)
        await self.fd.wr(PROGRAM_CTRL_ADDR, 0)
        img = copy.deepcopy(self.p.image)
        img.words[w] |= 1 << ctl["bit"]
        self.write_efuse_image(img)
        await self._cold_reset()
        spare = shadow_word(self, w)
        lcw = shadow_word(self, LC_WORD_IDX)
        self.otp_after_sense.append(lcw)
        diff = self.bank.diff_since(self.snap)
        await self.shim.stop()
        ctl_cmd = int(len(progs) == 1 and progs[0].address == ctl["addr"])
        self.chk.ok(
            "DEMOTE-OTP",
            not self.otp_bad
            and self.otp_cycles > 0
            and (self.ref_lcw & LC_FIELD_MASK) == self.staged_lc
            and all(
                (x & LC_FIELD_MASK) == self.staged_lc and x == self.ref_lcw
                for x in self.otp_after_sense
            )
            and done is not None
            and spare == staged | (1 << ctl["bit"])
            and ctl_cmd == 1
            and diff_is_exactly(diff, ctl["addr"]),
            lc_shadow=f"0x{self.ref_lcw:x}",
            ref=f"0x{self.staged_lc:x}",
            lc_shadow_after_sense=f"0x{lcw:x}",
            cycles=self.otp_cycles,
            violations=len(self.otp_bad),
            first_violation=self.otp_bad[0] if self.otp_bad else "none",
            ctl_bit=ctl["bit"],
            ctl_spare_staged=f"0x{staged:08x}",
            ctl_spare=f"0x{spare:08x}",
            ctl_cmd=ctl_cmd,
            ctl_cmds=len(progs),
            ctl_done_reads=done if done is not None else "timeout",
            ctl_diff=diff_log(diff),
        )

    # -- leg C ---------------------------------------------------------------

    async def _sdis_cell(self) -> None:
        ctl = int(self.state == ST_RMA_CHIPLET)
        code, reads = await sec_dis_go(self.fd, TOKEN_ZERO, CODE_MATCH, max_reads=MATCH_READS)
        rose = await wait_bit(self, "lcc_security_disable_probe_o", 1, SDIS_BOUND)
        if not self.sdis_seen and (code != CODE_MATCH or rose is None):
            hook_fail(
                self.chk,
                reason="security_disable_o did not rise on the first TOKEN_ZERO match",
                code=f"0x{(code or 0):02x}",
                reads=reads,
            )
        self.sdis_seen = True
        self.sdis = 1
        reg, probe = await self._feat()
        await self._feat_cell(
            "c",
            reg,
            probe,
            sdis_port=bit(self, "lcc_security_disable_probe_o"),
            ctl=ctl,
            step_ok=code == CODE_MATCH and rose is not None,
            after="match",
            code_match=f"0x{(code or 0):02x}",
            match_reads=reads,
        )
        code, reads = await sec_dis_go(self.fd, TOKEN_OTHER, CODE_MISMATCH, max_reads=MATCH_READS)
        fell = await wait_bit(self, "lcc_security_disable_probe_o", 0, SDIS_BOUND)
        self.sdis = 0
        reg, probe = await self._feat()
        await self._feat_cell(
            "c",
            reg,
            probe,
            sdis_port=bit(self, "lcc_security_disable_probe_o"),
            step_ok=code == CODE_MISMATCH and fell is not None,
            after="mismatch",
            code_mismatch=f"0x{(code or 0):02x}",
            mismatch_reads=reads,
        )

    async def _demote_cell(self, reg_n: int) -> None:
        """Leg C demote write, then a FEAT_CTRL cell that also grades the write.

        DEMOTE_1/2 read back the RW1S golden, so a lost write fails also in a state
        whose profile row does not depend on demotion. The write response is logged
        (``INFO-LCC-WR-RESP``), not graded.
        """
        await self._write_demote(reg_n, "demote")
        got = {r: await self.fd.rd64(DEMOTE_ADDR[r]) for r in (1, 2)}
        exp = {r: self._dem_value(r) for r in (1, 2)}
        reg, probe = await self._feat()
        await self._feat_cell(
            "c",
            reg,
            probe,
            sdis_port="na",
            step_ok=got == exp,
            demote1_exp=f"0x{exp[1]:x}",
            demote1_rd=f"0x{got[1]:x}",
            demote2_exp=f"0x{exp[2]:x}",
            demote2_rd=f"0x{got[2]:x}",
        )

    async def _leg_c(self) -> None:
        self.sdis_seen = False
        reg, probe = await self._feat()
        await self._feat_cell("c", reg, probe, sdis_port="na")
        await self._sdis_cell()
        await self._demote_cell(1)
        await self._sdis_cell()
        await self._demote_cell(2)
        await self._sdis_cell()
        await self._cold_reset()
        reg, probe = await self._feat()
        await self._feat_cell("c", reg, probe, sdis_port="na", after="reset")
        await self._demote_cell(2)
        await self._sdis_cell()
        close_graded_window(self.logger)
        await self._cold_reset()

    # -- leg D ---------------------------------------------------------------

    async def _rd_dis(self) -> tuple[int, int]:
        return await self.fd.rd64(DIS_ADDR["SIP_DIS"]), await self.fd.rd64(DIS_ADDR["SYS_DIS"])

    async def _leg_d_rma(self) -> None:
        sip, sys_ = await self._rd_dis()
        reg, probe = await self._feat()
        row = self._golden()
        groups_ok = all(
            (self.p.sip_dis | self.p.sys_dis) & m and self.p.sys_dis & ~self.p.sip_dis & m
            for _g, m in DIS_GROUPS
        )
        self.chk.ctrl(
            "RMA-BYPASS-PAIR",
            groups_ok,
            sip=f"0x{self.p.sip_dis:016x}",
            sys=f"0x{self.p.sys_dis:016x}",
        )
        self.chk.ok(
            "RMA-BYPASS",
            sip == self.p.sip_dis
            and sys_ == self.p.sys_dis
            and reg == row.value
            and probe == row.value,
            state=self.state,
            shadow_sip=f"0x{sip:016x}",
            shadow_sys=f"0x{sys_:016x}",
            staged_equal=int(sip == self.p.sip_dis and sys_ == self.p.sys_dis),
            feat=f"0x{reg:016x}",
            feat_exp=f"0x{row.value:016x}",
            probe=f"0x{probe:016x}",
            row=row.row,
        )

    def _dis_start(self, reg: int, probe: int) -> None:
        """CTRL-DIS-START: ``FEAT_CTRL`` equals the start row before the disable writes."""
        row = self._golden()
        self.chk.ctrl(
            "DIS-START",
            reg == row.value and probe == row.value,
            state=self.state,
            feat=f"0x{reg:016x}",
            feat_exp=f"0x{row.value:016x}",
        )

    async def _leg_d_earlier(self) -> None:
        s = self.p.sip_dis
        if self.state == ST_PROD:
            await self._write_demote(1, "demote")
            await self._write_demote(2, "demote")
        dem = {r: await self.fd.rd64(DEMOTE_ADDR[r]) for r in (1, 2)}
        dem_exp = {r: self._dem_value(r) for r in (1, 2)}
        reg, probe = await self._feat()
        self._dis_start(reg, probe)
        not_s = ~s & M64
        resp_sys = await self.fd.wr_graded_by_readback(DIS_ADDR["SYS_DIS"], not_s, length=8)
        self.sys_m |= not_s
        free = [b for b in range(64) if not (s >> b) & 1]
        if not free:
            hook_fail(self.chk, reason="no SIP_DIS bit outside S for the marker", S=f"0x{s:016x}")
        mark = 1 << self.mark_rng.choice(free)
        resp_sip = await self.fd.wr_graded_by_readback(DIS_ADDR["SIP_DIS"], mark, length=8)
        self.sip_m |= mark
        sip, sys_ = await self._rd_dis()
        reg, probe = await self._feat()
        row = self._golden()
        self.chk.ok(
            "DIS-EARLIER",
            s != 0
            and sip == s | mark
            and sys_ == self.sys_m
            and dem == dem_exp
            and resp_sys == resp_sip == RESP_OKAY
            and reg & s == 0
            and reg == row.value
            and probe == row.value,
            state=self.state,
            S=f"0x{s:016x}",
            sip_mark=f"0x{mark:016x}",
            sip_got=f"0x{sip:016x}",
            sys=f"0x{sys_:016x}",
            sys_exp=f"0x{self.sys_m:016x}",
            feat=f"0x{reg:016x}",
            feat_exp=f"0x{row.value:016x}",
            feat_and_S=f"0x{reg & s:x}",
            dem_regs=f"0x{dem[1]:x}/0x{dem[2]:x}",
            dem_exp=f"0x{dem_exp[1]:x}/0x{dem_exp[2]:x}",
            resp_sys_wr=resp_sys,
            resp_sip_wr=resp_sip,
        )

    async def _write_dis(self, owner: str, value: int, width: int) -> None:
        addr = DIS_ADDR[owner]
        if width == 64:
            await self.fd.wr64(addr, value)
        else:
            await self.fd.wr(addr, value & M32)
            await self.fd.wr(addr + 4, value >> 32)

    async def _leg_d_walk(self) -> None:
        if self.state == ST_PROD:
            await self._write_demote(1, "demote")
            await self._write_demote(2, "demote")
        reg, probe = await self._feat()
        self._dis_start(reg, probe)
        for k, st in enumerate(self.p.leg["walk"]):
            b, owner, width = st["bit"], st["owner"], st["width"]
            await self._write_dis(owner, 1 << b, width)
            if owner == "SIP_DIS":
                self.sip_m |= 1 << b
            else:
                self.sys_m |= 1 << b
            got = await self.fd.rd64(DIS_ADDR[owner])
            reg, probe = await self._feat()
            exp_sh = self.sip_m if owner == "SIP_DIS" else self.sys_m
            row = self._golden()
            self.chk.ok(
                "DIS-STEP",
                got == exp_sh and reg == row.value and probe == row.value,
                state=self.state,
                step=k,
                bit=b,
                owner="SIP" if owner == "SIP_DIS" else "SYS",
                width=width,
                wr=f"0x{1 << b:016x}",
                shadow_exp=f"0x{exp_sh:016x}",
                shadow_got=f"0x{got:016x}",
                feat_exp=f"0x{row.value:016x}",
                feat_got=f"0x{reg:016x}",
                feat_probe=f"0x{probe:016x}",
                row=row.row,
            )
        await self._cold_reset()
        sip, sys_ = await self._rd_dis()
        reg, probe = await self._feat()
        row = self._golden()
        self.chk.ok(
            "DIS-STEP",
            sip == 0 and sys_ == 0 and reg == row.value and probe == row.value,
            state=self.state,
            step="reset",
            sip=f"0x{sip:x}",
            sys=f"0x{sys_:x}",
            feat_exp=f"0x{row.value:016x}",
            feat_got=f"0x{reg:016x}",
        )

    # -- leg E ---------------------------------------------------------------

    async def _leg_e_cell(self) -> dict:
        sip = await self.fd.rd64(DIS_ADDR["SIP_DIS"])
        reg, _probe = await self._feat()
        return {
            "sip_exp": self.sip_m,
            "sip": sip,
            "feat": reg,
            "sep": bit(self, "sep_fuse_dft_disable_o"),
            "smc": bit(self, "smc_fuse_dft_disable_o"),
        }

    async def _leg_e_close(self, st: dict) -> dict:
        """Set one SIP_DIS bit and sample the cell."""
        await self._write_dis("SIP_DIS", 1 << st["bit"], st["width"])
        self.sip_m |= 1 << st["bit"]
        return await self._leg_e_cell()

    async def _leg_e(self) -> None:
        steps = self.p.leg["leg_e"]
        cells = [await self._leg_e_cell()]
        for st in steps:
            cells.append(await self._leg_e_close(st))
        ctl_open, ctl_closed = cells[0], cells[-1]
        # SIP_DIS is set-only, so the walk closes only its first bit alone. A cold
        # reset reopens the bits, and each other bit is then closed alone.
        for st in steps[1:]:
            await self._cold_reset()
            cells.append(await self._leg_e_close(st))
        alone = [b for b in LEG_E_ORDER if any(c["sip"] == 1 << b for c in cells)]
        self.chk.ctrl("DTP-PORT-ALONE", len(alone) == len(LEG_E_ORDER), bits_closed_alone=alone)
        ctl_ok = self.chk.ctrl(
            "DTP-PORT-CLASSES",
            ctl_open["sep"] != ctl_closed["sep"] and ctl_open["smc"] != ctl_closed["smc"],
            ctl_open=f"{ctl_open['sep']},{ctl_open['smc']}",
            ctl_closed=f"{ctl_closed['sep']},{ctl_closed['smc']}",
        )
        for c in cells:
            bits = "".join(str((c["sip"] >> b) & 1) for b in LEG_E_ORDER)
            fbits = "".join(str((c["feat"] >> b) & 1) for b in LEG_E_ORDER)
            inv = all(((c["feat"] >> b) & 1) == 1 - ((c["sip"] >> b) & 1) for b in LEG_E_ORDER)
            self.chk.ok(
                "DTP-FEAT",
                inv and c["sip"] == c["sip_exp"],
                bits=f"0b{bits}",
                feat_bits=f"0b{fbits}",
                feat=f"0x{c['feat']:016x}",
                sip=f"0x{c['sip']:016x}",
                sip_exp=f"0x{c['sip_exp']:016x}",
            )
            sep_open = all(not (c["sip_exp"] >> b) & 1 for b in SEP_CASE_BITS)
            smc_open = all(not (c["sip_exp"] >> b) & 1 for b in SMC_CASE_BITS)
            sep_want = 0 if sep_open else 1
            smc_want = 0 if smc_open else 1
            self.chk.ok(
                "DTP-PORT",
                ctl_ok and c["sep"] == sep_want and c["smc"] == smc_want,
                bits=f"0b{bits}",
                alone=LEG_E_ALONE.get(c["sip"], "none"),
                sep_port=c["sep"],
                sep_exp=sep_want,
                sep_class="open_case" if sep_open else "other",
                smc_port=c["smc"],
                smc_exp=smc_want,
                smc_class="open_case" if smc_open else "other",
            )

    # -- scenario ------------------------------------------------------------

    async def run_scenario(self) -> None:
        self.seed = seed = self.random_seed()
        cell, plan_seed = _pin(seed)
        p = plan(TEST, plan_seed)
        self.p = p
        self.raw = p.lc_raw
        self.state = lc_state_class(self.raw)
        leg = p.leg["leg"]
        self._strap = p.leg["strap"]
        for line in p.log_lines(
            run_seed=seed,
            plan_seed=plan_seed,
            pin=cell or "none",
            leg=leg,
            raw=f"0x{self.raw:x}",
            stm=self._strap,
        ):
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, TEST, seed)
        if cell is not None and not self.chk.ctrl(
            "PIN-LEG",
            _PIN[cell][1](p),
            pin=cell,
            plan_seed=plan_seed,
            leg=leg,
            state=self.state,
            raw=f"0x{self.raw:x}",
        ):
            self.chk.finish()
            return
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        extra = {
            LEG_B: ("CHK-DEMOTE-STEP", "CHK-DEMOTE-ENC", "CHK-DEMOTE-OTP", "CHK-DEMOTE-RESET"),
            LEG_C: (),
            LEG_D_RMA: ("CHK-RMA-BYPASS",),
            LEG_D_EARLIER: ("CHK-DIS-EARLIER",),
            LEG_D_WALK: ("CHK-DIS-STEP",),
            LEG_E: ("CHK-DTP-FEAT", "CHK-DTP-PORT"),
        }[leg]
        gate = ("CHK-GATE-BOUND",) if gate_bound_graded(p) else ()
        self.required_evidence = (*self.required_evidence, *gate, *extra)
        self.logger.info(
            "INFO-EVIDENCE-PLAN seed=%d required=%s", seed, ",".join(self.required_evidence)
        )
        self.fd = SepEfuseFd(self)
        self.sip_m, self.sys_m = p.sip_dis, p.sys_dis
        self.dem = {1: [0, 0], 2: [0, 0]}
        self.both_unlocked: int | None = None
        self.rsvd = {1: 0, 2: 0}
        self.sdis = 0
        self.ref_pairs = None
        self.pair_level_graded: set[tuple[int, int]] = set()
        self.mark_rng = SepSeededRng(seed ^ _MARK_SALT)
        self.fill_rng = SepSeededRng(seed ^ _FILL_SALT)

        await ctrl_bind(self.chk)
        self.write_efuse_image(p.image)
        open_graded_window(TEST, self.logger)
        edges: list[tuple[str, ...]] = []
        sampler = cocotb.start_soon(_sample_presense_port(edges))
        await self.bring_up_no_cpu(max_cycles=SENSE_BOUND)
        await sampler
        self._feat_port_sense(edges)
        await self._leg_a()
        if leg == LEG_B:
            await self._leg_b()
        elif leg == LEG_C:
            await self._leg_c()
        elif leg == LEG_D_RMA:
            await self._leg_d_rma()
        elif leg == LEG_D_EARLIER:
            await self._leg_d_earlier()
        elif leg == LEG_D_WALK:
            await self._leg_d_walk()
        else:
            await self._leg_e()
        need = {(1, 0), (2, 0), (1, 1)} | ({(2, 1)} if leg == LEG_C else set())
        for reg, demoted in sorted(need - self.pair_level_graded):
            self.chk.ok("DEMOTE-PAIR-LEVEL", False, reg=reg, demoted=demoted, reason="not_reached")
        close_graded_window(self.logger)
        self.chk.finish(f" leg={leg} raw=0x{self.raw:x}")
