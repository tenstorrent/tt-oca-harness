# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A token match updates the LC_STATE shadow with TRANSIENT_RMA_EN = 1, burns no fuse,
and a program of LC_STATE bit 1 or 2 lands only with its own channel matched.

RAND-REP. no_cpu, real fuse sense. The seed draws one t=0 image: the pair
(TRANSIENT_RMA_EN, start state), the X bit of an RMA start state and the
disable-vector pair (``env/sep_efuse_plan.py``, ``plan_transient_rma``; the
pre-sim hook stages the same image). It also draws the token script, the spare
bit of the window control and every token word-write order.

With ``+sep_rma_require_legb`` the plan seed is the fixed ``_S_B``, whose image
draws leg B (TEST_DEV, enable 0), in place of the run seed; the entry that sets
it stages the same image with ``+sep_efuse_preload``. The plan seed draws the
image and every stimulus choice above; the run seed is the ``seed=`` of every
check line. INFO-SEED prints the plan seed as ``seed=`` and both seeds as
``run_seed=`` and ``plan_seed=``.

With ``+sep_pin_cell=<cell>`` the plan seed is the fixed seed of the cell in
``_PIN`` in place of the run seed. ``prod`` draws enable 0 and start PROD, so the
leaf runs neither leg B nor leg S and reaches the out-of-order program of bit 2.
``rma_sip`` draws enable 1, start RMA_SIP and the script SIP then CHIPLET, so the
leaf reaches the CHIPLET match after the leg-A cold reset. ``legs`` draws enable
1 and start PROD, so the leaf runs leg S. The entry that sets a cell stages the
same image with ``+sep_efuse_preload``. INFO-SEED also prints ``pin=``. ``+sep_pin_plan_seed=<n>`` replaces the plan seed of the cell;
``+sep_pin_cell`` with ``+sep_rma_require_legb`` is a setup failure. CTRL-PIN-LEG:
the plan draws the pinned pair; a plan that draws another pair logs
``CTRL-MISSING PIN-LEG`` and ends the leaf before its first DUT access.

Leg A (every leaf): each script step presents ``TOKEN_T1`` on RMA_SIP or
``TOKEN_T2`` on RMA_CHIPLET, waits for Match ``0x15`` and a window W, and reads the
``LC_STATE`` shadow and ``FEAT_CTRL``. With the enable at 1 a SIP match sets bit 1
from TEST_DEV and PROD, a CHIPLET match sets bit 2 when bit 1 is set, and INVALID
stays INVALID; with the enable at 0 the shadow never changes
(``hw/sys/sep/doc/otp_fuse_controller.adoc``, section Fuse Fields, rows
``LC_STATE`` and ``TRANSIENT_RMA_EN``; ``hw/sys/sep/doc/token_processing.adoc``,
section Post Token Matching Handling). ``FEAT_CTRL`` follows the profile table
for the new state (``hw/sys/sep/doc/lifecycle_controller.adoc``, section
Per-LC-state Feature Control Profile). The OTP ``LC_STATE`` word stays the staged
word, and no program command reaches the post-guard port during the script. A
cold reset restores the sensed state.

After that reset, when the enable is 1, the start is RMA_SIP and a leg-A CHIPLET
match moved the shadow to RMA_CHIPLET, a CHIPLET match from the restored RMA_SIP
state lands RMA_CHIPLET again (CHK-TRANSIENT ``step=a_rst_chp``): the update
follows each token match, and the update before the reset does not block it. The
match then ends, and a second cold reset restores the sensed state
(CHK-TRANSIENT-RESET ``leg=a_rst_chp``).

Leg S (enable 1, start TEST_DEV or PROD): an RMA_CHIPLET match is held while
``TOKEN_T1`` matches on RMA_SIP. The chiplet path has priority and needs
RMA_SIP already set, so the SIP match does not fall through: after W the
``LC_STATE`` shadow, its probe and ``FEAT_CTRL`` keep the start state, with both
channels at Match before and after W (``otp_fuse_controller.adoc``, row
``TRANSIENT_RMA_EN``). The script ends both matches. A lone SIP match right
after it lands RMA_SIP without a reset (CHK-TRANSIENT-AFTER-BLOCK): the update
follows each token match (``otp_fuse_controller.adoc:301-307``, row
``TRANSIENT_RMA_EN``) and the block
covers only a SIP match made while the chiplet match is held. A lone CHIPLET
match after that lands RMA_CHIPLET without a reset
(CHK-TRANSIENT-AFTER-BLOCK-CHP), so the blocked CHIPLET match of the script does
not use up the CHIPLET update either. A cold reset follows; the twin then
presents the
SIP match alone from the sensed start state and lands RMA_SIP, and a second
cold reset restores the sensed state. The lone SIP and CHIPLET matches and the
cold reset after them run with the graded coverage window closed.

Held SIP match (leg-S leaves; ``+sep_pin_cell=legs`` reaches it on every run):
after the twin, an RMA_CHIPLET match is held and ``TOKEN_T1`` matches on
RMA_SIP. After W both channels read Match and the ``LC_STATE`` shadow word, its
probe byte and ``FEAT_CTRL`` and its probe keep the start state
(CTRL-TRMA-SIP-HELD ``phase=pre``). The CHIPLET match then ends while the SIP
match stays held; after W the CHIPLET channel reads Mismatch and the SIP channel
Match (CTRL-TRMA-SIP-HELD ``phase=post``). OBS-TRMA-SIP-HELD logs the codes and,
before and after the CHIPLET end, the shadow word, its probe byte,
``FEAT_CTRL``, its probe and ``lc_state_probe_o``. It is not graded: no
specification text states whether a held SIP match updates the shadow when the
CHIPLET match that blocks it ends. The SIP match ends
(CTRL-TRMA-SIP-HELD-END) and a cold reset restores the sensed state. Other
leaves log INFO-TRMA-SIP-HELD-SKIP.

Enable rise (starts TEST_DEV, PROD and RMA_SIP): a match on the channel that
moves the start state with the enable at 1 (RMA_SIP from TEST_DEV and PROD,
RMA_CHIPLET from RMA_SIP) is held with the ``TRANSIENT_RMA_EN`` shadow at 0.
With the sensed enable at 1 the leaf first writes that shadow to 0
(CTRL-TRMA-EN-ZERO: the frontdoor reads 1 before the write, and the frontdoor
and the probe read 0 after it). After the match and W the channel reads Match,
the enable reads 0 and the start state shows (CTRL-TRMA-EN-RISE ``phase=pre``;
``otp_fuse_controller.adoc``, row ``TRANSIENT_RMA_EN``: with the enable at 0 a
match does not update ``LC_STATE``). The leaf writes the enable to 1, and the
frontdoor and the probe read 1 (``phase=wr``); after W the channel still reads
Match (``phase=post``). OBS-TRMA-EN-RISE-HELD logs the write responses and,
before and after the enable write, the shadow word, its probe byte,
``FEAT_CTRL``, its probe and ``lc_state_probe_o``. It is not graded: no
specification text states whether the enable acts on a match already held or
only on a later match. The match ends (CTRL-TRMA-EN-RISE-END) and a cold reset
re-senses the staged enable and state, which the post-sense shadow compare
grades. Other starts log INFO-TRMA-EN-RISE-SKIP. The ``legb``, ``prod``,
``rma_sip`` and ``legs`` cells reach this step on every run. The held-SIP and
enable-rise steps run after leg S and before leg B, with the graded coverage
window closed, and each ends with its cold reset, so leg B and the last step
start from the sensed state.

Every ``LC_STATE`` shadow read is graded as the whole 32-bit word: ``{~r, r}``
in bits [7:0] and, in the reserved bits [31:8], the staged word's 0: a read of
those bits returns what the fuse word or the last write left in them
(``hw/sys/sep/regs/blocks/sep_efuse_map/sep_efuse_map.rdl:613``), the staged
word holds 0 there, and the transient update writes only [7:0].

Leg B (TEST_DEV image with the enable at 0): a program of ``LC_STATE`` bit 1 with
only RMA_CHIPLET matched changes no bank bit and issues no program command; the
same program with RMA_SIP matched lands. A program of bit 2 with only RMA_SIP
matched is refused (a control of the open refusal, ``role=control``); with
RMA_CHIPLET matched it lands. The bus response of the go write of each refused
program is not graded: no specification text states the response of a go write
that the token gate refuses. CHK-IF-RMA-REQ-ERR grades, after each refused
program, ``EFUSE_PROGRAM_CTRL`` as the refused program leaves it W clocks after
the go: ``program_busy`` 0, ``program_done`` 1 and ``program_status`` 1
(``hw/ip/efuse/regs/efuse_interface_ctrl.rdl:76``: a refused request issues no
command and completes at once with ``program_done`` 1 and ``program_status`` 1;
``:90``: it leaves ``program_done`` set). INFO-IF-RMA-REQ-ERR logs the response
code (``go_resp``) and the interface status word with ``efuse_req_error``,
``efuse_program_addr_error`` and ``efuse_read_addr_error``, read before
``efuse_req_error_clear``.

Leg B, before the resense of bit 1: a program of bit 2 with RMA_CHIPLET matched
while bit 1 is in the OTP but not yet sensed is refused (CHK-PROG-LC-RESENSE: no
program command within W, OTP word unchanged). The controller takes bit 1 from the
fuses at the last sense, so bit 2 needs a cold reset after bit 1 lands
(``doc/programmer/src/sep-programming.adoc``, section Token Matching).

Leg B, after the resense of bit 1 and before the bit-2 programs: a SEC_DIS match and a
cold reset with the token kept hold off the sense (``hw/sys/sep/doc/security_disable.adoc``,
Reset Persistence). With the SEP reset released by the IC_RESET override, the CHIPLET
token is presented and a program of bit 2 is refused (CHK-PROG-LC-SECDIS: no program
command within W, OTP word unchanged): ``otp_fuse_controller.adoc`` (Fuse Programming and
RMA Authorization) refuses a program of ``LC_STATE[2]`` while security disable holds off
fuse sensing, even with bit 1 in the fuses. The RMA comparators also wait for sense done
(``token_processing.adoc``), so the CHIPLET channel holds no match there and the check
does not tell the token gate from the sensed-bit-1 gate. Its control is the bit-2 program
of leg B that lands after a sense with the CHIPLET channel matched (CHK-PROG-LC
``bit=2 match=own``). CTRL-PROG-LC-SECDIS-TOKEN shows the CHIPLET words read back under
SEC_DIS and the CHIPLET Match after the resense with no new go, from the digest the go
under SEC_DIS left. CTRL-PROG-LC-SECDIS-HOLD shows the SEC_DIS match, the release, and
SEC_DIS 1 with sense not done before the token and after the program;
CTRL-PROG-LC-SECDIS-GO shows the go reached ``EFUSE_PROGRAM_CTRL``.
CHK-PROG-LC-SECDIS-IDLE requires sense not done before the token write and grades
the CHIPLET code W clocks after its go under SEC_DIS as Idle ``0x00``: RMA results
remain idle until fuse sensing completes (``hw/sys/sep/doc/token_processing.adoc:98-99``).
OBS-PROG-LC-SECDIS-STATUS logs the interface status of the refused program. A SEC_DIS
mismatch go, a cold reset and a CHIPLET mismatch go end the step (CTRL-PROG-LC-SECDIS-END: SEC_DIS 0, the
resensed ``LC_STATE`` shadow word equal to the one before the step, CHIPLET at
Mismatch after its mismatch go). The step runs with the graded coverage window closed.

Last step, starts PROD and TEST_DEV without leg B: a program of bit 2 with
RMA_CHIPLET matched (CTRL-PROG-LC-ORDER-MATCH) and bit 1 clear is refused
(CHK-PROG-LC-ORDER ``step=clear``): ``otp_fuse_controller.adoc`` (row ``LC_STATE``)
requires bit 1 in the pre-write state. The CHIPLET match then ends, a sensed
``TRANSIENT_RMA_EN`` of 1 is written to 0 (CTRL-PROG-LC-ORDER-EN-ZERO) so that no
match updates the shadow, a shadow write with RMA_SIP matched sets bit 1 in the
``LC_STATE`` shadow, the SIP match ends and the CHIPLET match is presented again
(CTRL-PROG-LC-ORDER-SHADOW grades the codes and the whole shadow word before the
write, after it and right before the go), and the same program is still refused (CHK-PROG-LC-ORDER ``step=shadow``): the controller reads
bit 1 from the fuses as sensed, not from the shadow
(``doc/programmer/src/sep-programming.adoc``). A refusal is no program command within
W and the OTP word equal to the staged word. CTRL-PROG-LC-ORDER-GO: the request fields
of ``EFUSE_PROGRAM_CTRL`` read back as each go wrote them, so the go reached the DUT.
The step runs with the graded coverage window closed. After each resense the shadow byte is ``{~r, r}`` with r the raw
nibble OR the programmed bit (``otp_fuse_controller.adoc``, sections Fuse Programming
and RMA Authorization, Shadow Register Updates and Test-Mode Protection). Every match
and mismatch go of leg B must reach its code (``0x15`` or ``0x2a``) inside the bounded
poll; a go that does not fails CHK-PROG-LC and ends the leaf before the program it sets
up is graded.

Time: the window W is a multiple of the sense time the leaf measures, at least
256 clocks. Every program wait lasts the full W with no early exit. The window
control programs a free spare bit and must land inside W, so a "never" wait of
W is as long as a landing wait. Every match ends with a mismatch go on its
channel before the next cold reset. In leg A a CHIPLET match also ends before
a later SIP step; leg S and the held-SIP step hold it on purpose.

Checkers: CHK-TRANSIENT, CHK-TRANSIENT-NOBURN, CHK-TRANSIENT-RESET (every
leaf); CHK-TRANSIENT-SIMUL, CHK-TRANSIENT-AFTER-BLOCK and
CHK-TRANSIENT-AFTER-BLOCK-CHP (leg S); CHK-PROG-LC and CHK-PROG-LC-RESENSE (leg B);
CHK-PROG-LC-SECDIS, CHK-PROG-LC-SECDIS-IDLE and CHK-IF-RMA-REQ-ERR (leg B);
CHK-PROG-LC-ORDER (last step). Controls: CTRL-WINDOW-CTL,
CTRL-TRMA-SIP-HELD, CTRL-TRMA-SIP-HELD-END, CTRL-TRMA-EN-ZERO, CTRL-TRMA-EN-RISE,
CTRL-TRMA-EN-RISE-END,
CTRL-TRANSIENT-EN (the sensed ``TRANSIENT_RMA_EN`` shadow equals the staged
enable, every leaf), CTRL-PROG-LC-ORDER-MATCH, CTRL-PROG-LC-ORDER-GO,
CTRL-PROG-LC-ORDER-SHADOW, CTRL-PROG-LC-RESENSE-GO, CTRL-PROG-LC-SECDIS-HOLD,
CTRL-PROG-LC-SECDIS-GO, CTRL-PROG-LC-SECDIS-TOKEN, CTRL-PROG-LC-SECDIS-END,
CTRL-PROG-PRE-REQ-ERR (before each
program go, ``efuse_req_error`` reads 0, so no error left by an earlier request
refuses the program),
CTRL-PROG-LC-GO (leg B: after each refused program, ``efuse_data`` and
``program_enable`` of ``EFUSE_PROGRAM_CTRL`` read back as the go wrote them), CTRL-RMA-LEGB (with
``+sep_rma_require_legb`` only: the plan drew leg B and both refused programs
issued a go write that returned a response). A failing hook control
logs ``CHK-HOOK FAIL`` and ends the leaf. A match that does not end with its
Mismatch go before a cold reset ends the leaf at that control or check: the
next sense would load the transient state, and the graded failure is the
leaf verdict.

FCOV (owner ``sep_efuse_transient_rma_rand_test``): the graded window opens
after the window control and stays open to the end of the leaf, except for the
lone SIP and CHIPLET matches of leg S and their cold reset, the held-SIP and
enable-rise steps, and the SEC_DIS step and the bit-2 control program of leg B. The
sampler holds each legal outcome of ``x_transient``,
``cp_simultaneous_match``, ``cp_reset_restore`` and ``x_lc_prog_gate`` as
pending, and samples it only on the rise of its bit of the pass label
``tr_pass``, which the leaf writes after the check that grades that outcome
passes (CHK-TRANSIENT, CHK-TRANSIENT-SIMUL, CHK-TRANSIENT-RESET, and CHK-PROG-LC with
CHK-PROG-LC-RESENSE for ``x_lc_prog_gate``). The first failed check or control closes the window for the rest of the leaf,
which drops every pending outcome.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_chk_log import SepChkLog
from env.sep_efuse_bank_watch import SepShimCmdMonitor
from env.sep_efuse_image import LC_FIELD_MASK, LC_RAW_WIDTH, lc_encode
from env.sep_efuse_plan import (
    CH_CHIPLET,
    CH_SIP,
    CODE_IDLE,
    CODE_MATCH,
    CODE_MISMATCH,
    NARROW_USED,
    PROGRAM_ADDR_ADDR,
    PROGRAM_CTRL_ADDR,
    RIGHT_TOKEN,
    ST_PROD,
    ST_RMA_SIP,
    ST_TEST_DEV,
    STATUS_ADDR,
    T_TRANSIENT,
    TOKEN_ARRAY_ADDR,
    TOKEN_OTHER,
    TOKEN_ZERO,
    bit_address,
    feat_ctrl_profile,
    field_word,
    lc_state_class,
    plan,
    poll_code,
    program_addr_word,
    program_ctrl_word,
    require_addr_readback,
    shadow_addr,
    token_go,
    token_words,
    write_token,
)
from env.sep_efuse_test_lib import (
    SenseClock,
    SepEfuseFd,
    direct_word,
    hook_fail,
    log_line,
    probe_word,
    rst_pulse,
    sec_dis_go,
    set_shadow_golden,
    shadow_word,
    sig_bits,
)
from env.sep_fabric_common import resp_name
from env.sep_fcov_gate import (
    TR_PASS_PROG_LC,
    TR_PASS_RESET,
    TR_PASS_SIMUL,
    TR_PASS_TRANSIENT,
    close_graded_window,
    open_graded_window,
    set_transient_pass,
)
from sep_base_test import sep_base_test
from sep_reg_meta import EFUSE_INTERFACE_CTRL

_NAME = "sep_efuse_transient_rma_rand_test"
# Test parameters (the contract leaves them open). W = _W_MULT x the measured sense
# time, and never below _W_MIN (the x_transient outcome window of the sampler).
_W_MULT = 2
_W_MIN = 256
_SENSE_BOUND = 100_000
_POLL_READS = 400
# Clocks for both SEP reset probes to follow the IC_RESET override.
_RESET_SYNC = 32
_LC_WORD = field_word("LC_STATE")
_EN_MASK = NARROW_USED["TRANSIENT_RMA_EN"]
_EN_WORD = field_word("TRANSIENT_RMA_EN")
_EN_ADDR = shadow_addr("TRANSIENT_RMA_EN")
# Raw LC_STATE bits a token match sets (otp_fuse_controller.adoc:283-293,
# row LC_STATE; lifecycle_controller.adoc:88-90): bit 1 with an RMA_SIP match, bit 2 with an
# RMA_CHIPLET match from a state with bit 1 set.
_LC_SIP_BIT = 1
_LC_CHP_BIT = 2
_LC_RAW_MASK = (1 << LC_RAW_WIDTH) - 1
_LC_BIT1 = bit_address("LC_STATE", 0, _LC_SIP_BIT)
_LC_BIT2 = bit_address("LC_STATE", 0, _LC_CHP_BIT)
_PG = "EFUSE_PROGRAM_CTRL"
_PG_BUSY = EFUSE_INTERFACE_CTRL.field_mask(_PG, "program_busy")
_PG_DONE = EFUSE_INTERFACE_CTRL.field_mask(_PG, "program_done")
_PG_STATUS = EFUSE_INTERFACE_CTRL.field_mask(_PG, "program_status")
# The sw=rw request fields of EFUSE_PROGRAM_CTRL read back as written
# (efuse_interface_ctrl.rdl); efuse_program_go is a single pulse and is not read.
_PG_REQ = EFUSE_INTERFACE_CTRL.field_mask(_PG, "efuse_data") | EFUSE_INTERFACE_CTRL.field_mask(
    _PG, "program_enable"
)
_ST = "EFUSE_INTERFACE_CTRL_STATUS"
_REQ_ERR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error")
_PROG_ADDR_ERR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_program_addr_error")
_RD_ADDR_ERR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_read_addr_error")
_REQ_ERR_CLR = EFUSE_INTERFACE_CTRL.field_mask(_ST, "efuse_req_error_clear")
_CH_NAME = {CH_SIP: "sip", CH_CHIPLET: "chp"}
_SCRIPT_CH = {"SIP": CH_SIP, "CHIPLET": CH_CHIPLET}
# Leg S runs from the two start states a SIP match updates with the enable at 1.
_LEG_S_STARTS = ("TEST_DEV", "PROD")
# Plan seed of ``+sep_rma_require_legb``: plan(T_TRANSIENT, _S_B) draws leg B.
_S_B = 8
# Pinned cells: plan seed and the draw the cell needs.
_PIN = {
    "prod": (15, lambda p: p.leg["enable"] == 0 and p.leg["start"] == "PROD"),
    "rma_sip": (
        9,
        lambda p: (
            p.leg["enable"] == 1
            and p.leg["start"] == "RMA_SIP"
            and tuple(p.leg["script"]) == ("SIP", "CHIPLET")
        ),
    ),
    "legs": (27, lambda p: p.leg["enable"] == 1 and p.leg["start"] == "PROD"),
}


def _pin(seed: int) -> tuple[str | None, int]:
    """Pinned cell and plan seed: no cell and the run seed without ``+sep_pin_cell``."""
    cell = cocotb.plusargs.get("sep_pin_cell")
    if cell is None:
        return None, seed
    if cell not in _PIN:
        raise AssertionError(f"SETUP FAIL seed={seed} reason=unknown sep_pin_cell {cell!r}")
    return cell, int(cocotb.plusargs.get("sep_pin_plan_seed", _PIN[cell][0]))


def _hex2(code: int | None) -> str:
    return "none" if code is None else f"0x{code:02x}"


def _lc_word(raw: int) -> int:
    """Whole LC_STATE shadow word for raw state ``raw``: ``{~raw, raw}`` in [7:0], 0 in
    the reserved bits [31:8]. Those bits read what the fuse word or the last write left
    in them (``hw/sys/sep/regs/blocks/sep_efuse_map/sep_efuse_map.rdl:613``); the staged
    word holds 0 there and the transient update writes only [7:0]."""
    return lc_encode(raw)


def _transient_next(raw: int, ch: str, enable: int) -> int:
    """Raw state after a match on ``ch`` (otp_fuse_controller.adoc, rows LC_STATE and
    TRANSIENT_RMA_EN; token_processing.adoc, Post Token Matching Handling).

    Enable 0: no change. Enable 1: a SIP match sets bit 1 from TEST_DEV and PROD; a
    CHIPLET match sets bit 2 when bit 1 is set (RMA_SIP); every other state, INVALID
    included, keeps its code.
    """
    if not enable:
        return raw
    cls = lc_state_class(raw)
    if ch == CH_SIP and cls in (ST_TEST_DEV, ST_PROD):
        return raw | (1 << _LC_SIP_BIT)
    if ch == CH_CHIPLET and cls == ST_RMA_SIP:
        return raw | (1 << _LC_CHP_BIT)
    return raw


def _snap_fields(tag: str, got: dict[str, int | None]) -> dict[str, str]:
    """Log fields of a ``_snap`` read, each name prefixed with ``tag``."""

    def hx(v: int | None, digits: int) -> str:
        return "x" if v is None else f"0x{v:0{digits}x}"

    probe_byte = None if got["probe_lc"] is None else got["probe_lc"] & LC_FIELD_MASK
    return {
        f"{tag}_word": hx(got["word"], 8),
        f"{tag}_probe_byte": hx(probe_byte, 2),
        f"{tag}_feat": hx(got["feat"], 16),
        f"{tag}_probe_feat": hx(got["probe_feat"], 16),
        f"{tag}_lc_state_port": hx(got["lc_port"], 2),
    }


@pyuvm.test()
class sep_efuse_transient_rma_rand_test(sep_base_test):
    """Transient RMA shadow update, no burn, reset restore and the LC_STATE program gate."""

    # A +sep_efuse_preload entry names the t=0 image of its pinned plan; the base
    # test fails CTRL-EFUSE-PRELOAD-IMAGE when the image differs from that file.
    efuse_preload_is_image = True

    required_evidence = ("CHK-TRANSIENT", "CHK-TRANSIENT-NOBURN", "CHK-TRANSIENT-RESET")

    # ------------------------------------------------------------------ grading

    def _close_window(self) -> None:
        """Close the graded coverage window for the rest of the leaf."""
        if not self.window_dead:
            close_graded_window(self.logger)
            self.window_dead = True

    def _reopen_window(self) -> None:
        """Reopen the window after an ungraded step, unless a check already failed."""
        if not self.window_dead:
            open_graded_window(_NAME, self.logger)

    async def _label(self, bit: int) -> None:
        """Raise pass label ``bit`` for two clocks, unless a check already failed.

        Call it only after the check that grades the outcome of ``bit`` passed.
        """
        if self.window_dead:
            return
        set_transient_pass(bit, self.logger)
        await ClockCycles(cocotb.top.clk_i, 2)
        set_transient_pass(0, self.logger)

    def _stop_if_held(self, check: str, codes: dict[str, int | None], **fields: object) -> None:
        """End the leaf when a match did not end with its Mismatch go before a cold reset.

        With a match held the next sense loads the transient state, so the
        reset would fail the base post-sense shadow compare before the leaf
        verdict. The FAIL of ``check`` is the verdict instead.
        """
        if all(c == CODE_MISMATCH for c in codes.values()):
            return
        self._grade(
            check,
            False,
            reason="match_held_at_reset",
            end_codes=",".join(f"{k}:{_hex2(v)}" for k, v in codes.items()),
            **fields,
        )
        self.chk.finish()

    def _grade(self, name: str, cond: bool, **fields: object) -> bool:
        """``SepChkLog.ok``; a FAIL closes the window before it is recorded."""
        if not cond:
            self._close_window()
        return self.chk.ok(name, cond, **fields)

    def _ctrl(self, name: str, cond: bool, **fields: object) -> bool:
        """``SepChkLog.ctrl``; a missing control closes the window before it is recorded."""
        if not cond:
            self._close_window()
        return self.chk.ctrl(name, cond, **fields)

    def _grade_transient(
        self,
        step: int | str,
        ch: str,
        code: int | None,
        raw: int,
        got: dict[str, int | None],
        name: str = "TRANSIENT",
    ) -> bool:
        """CHK-<name>: Match code, whole LC_STATE word, its probe and FEAT_CTRL for ``raw``."""
        p = self.plan
        exp_word = _lc_word(raw)
        exp_feat = feat_ctrl_profile(raw, p.sip_dis, p.sys_dis)
        probe_byte = None if got["probe_lc"] is None else got["probe_lc"] & LC_FIELD_MASK
        ok = (
            code == CODE_MATCH
            and got["word"] == exp_word
            and probe_byte == lc_encode(raw)
            and got["feat"] == exp_feat.value
            and got["probe_feat"] == exp_feat.value
        )
        return self._grade(
            name,
            ok,
            en=self.en,
            start=self.start,
            step=step,
            tok=_CH_NAME[ch],
            code=_hex2(code),
            exp_word=f"0x{exp_word:08x}",
            got_word=f"0x{got['word']:08x}",
            probe_byte="x" if probe_byte is None else f"0x{probe_byte:02x}",
            exp_feat=f"0x{exp_feat.value:016x}",
            got_feat=f"0x{got['feat']:016x}",
            probe_feat="x" if got["probe_feat"] is None else f"0x{got['probe_feat']:016x}",
            exp_state=lc_state_class(raw),
            profile=exp_feat.log(),
            go_to_shadow_clks="none" if self.lc_change_clks is None else self.lc_change_clks,
        )

    def _grade_reset(
        self,
        leg: str,
        codes: dict[str, int | None],
        after: dict[str, int | None],
        raw_upd: int,
        pre_reset_word: int,
    ) -> bool:
        """CHK-TRANSIENT-RESET: after a cold reset the sense restores the staged state.

        Every match of the leg ended with a Mismatch go before the reset; the whole
        LC_STATE word read after the last Mismatch go and just before the reset
        equals the updated golden ``raw_upd``; after the reset the whole LC_STATE
        word, its probe, FEAT_CTRL and its probe equal the staged state; and when
        the leg updated the shadow, the byte before the reset differs from the
        staged byte (otp_fuse_controller.adoc:8-11, :301-307, row TRANSIENT_RMA_EN).
        """
        p = self.plan
        raw0 = p.lc_raw & _LC_RAW_MASK
        updated = raw_upd != raw0
        exp_pre_word = _lc_word(raw_upd)
        exp_word = _lc_word(raw0)
        staged_byte = lc_encode(raw0)
        staged_feat = feat_ctrl_profile(raw0, p.sip_dis, p.sys_dis)
        probe_byte = None if after["probe_lc"] is None else after["probe_lc"] & LC_FIELD_MASK
        pre_byte = pre_reset_word & LC_FIELD_MASK
        ok = (
            all(c == CODE_MISMATCH for c in codes.values())
            and pre_reset_word == exp_pre_word
            and after["word"] == exp_word
            and probe_byte == staged_byte
            and after["feat"] == staged_feat.value
            and after["probe_feat"] == staged_feat.value
            and (not updated or pre_byte != staged_byte)
        )
        return self._grade(
            "TRANSIENT-RESET",
            ok,
            leg=leg,
            pre_reset_codes=",".join(f"{k}:{_hex2(v)}" for k, v in codes.items()) or "none",
            exp_word=f"0x{exp_word:08x}",
            got_word=f"0x{after['word']:08x}",
            probe_byte="x" if probe_byte is None else f"0x{probe_byte:02x}",
            exp_feat=f"0x{staged_feat.value:016x}",
            got_feat=f"0x{after['feat']:016x}",
            probe_feat="x" if after["probe_feat"] is None else f"0x{after['probe_feat']:016x}",
            updated=int(updated),
            exp_pre_reset_word=f"0x{exp_pre_word:08x}",
            shadow_pre_reset_word=f"0x{pre_reset_word:08x}",
            shadow_pre_reset=f"0x{pre_byte:02x}",
        )

    async def _pre_reset_word(self) -> int:
        """Frontdoor LC_STATE shadow word after the last Mismatch go of a leg."""
        return await self.fd.rd(shadow_addr("LC_STATE"))

    # ------------------------------------------------------------------ steps

    async def _lc_and_feat(self) -> dict[str, int | None]:
        """Frontdoor LC_STATE shadow word and FEAT_CTRL, with both probes."""
        word = await self.fd.rd(shadow_addr("LC_STATE"))
        feat = await self.fd.feat_ctrl()
        await ReadOnly()
        dut = cocotb.top
        probe_lc = probe_word(sig_bits(dut.efuse_shadow_probe_o), _LC_WORD)
        probe_feat_bits = sig_bits(dut.lcc_feat_ctrl_probe_o)
        probe_feat = int(probe_feat_bits, 2) if set(probe_feat_bits) <= {"0", "1"} else None
        await RisingEdge(dut.clk_i)
        return {"word": word, "feat": feat, "probe_lc": probe_lc, "probe_feat": probe_feat}

    async def _snap(self) -> dict[str, int | None]:
        """``_lc_and_feat`` with ``lc_state_port``: the ``lc_state_probe_o`` byte."""
        got = await self._lc_and_feat()
        await ReadOnly()
        dut = cocotb.top
        bits = sig_bits(dut.lc_state_probe_o)
        got["lc_port"] = int(bits, 2) if set(bits) <= {"0", "1"} else None
        await RisingEdge(dut.clk_i)
        return got

    def _shows(self, got: dict[str, int | None], raw: int) -> bool:
        """The whole LC_STATE word, its probe byte, FEAT_CTRL and its probe show ``raw``."""
        feat = feat_ctrl_profile(raw, self.plan.sip_dis, self.plan.sys_dis).value
        probe_byte = None if got["probe_lc"] is None else got["probe_lc"] & LC_FIELD_MASK
        return (
            got["word"] == _lc_word(raw)
            and probe_byte == lc_encode(raw)
            and got["feat"] == feat
            and got["probe_feat"] == feat
        )

    def _en_probe(self) -> int:
        """``TRANSIENT_RMA_EN`` on the sensed-shadow probe ``efuse_shadow_probe_o``."""
        return shadow_word(self, _EN_WORD) & _EN_MASK

    async def _present(self, ch: str, token: int, until: int, label: str) -> int | None:
        """Write ``token`` to ``ch`` in a drawn word order, go, poll until ``until``.

        Returns the code, or None when the bounded poll ends first. A code that
        already equals ``until`` before the go fails the leaf, so a go that has no
        effect times the poll out.
        """
        order = self.plan.draw.word_order(label)
        await write_token(self.fd.wr, ch, token, order)
        pre = await self.fd.match(ch)
        if pre == until:
            self._close_window()
            hook_fail(
                self.chk,
                reason="code_before_go_equals_until",
                ch=_CH_NAME[ch],
                label=label,
                code=f"0x{pre:02x}",
            )
        dut = cocotb.top
        lc_pre = probe_word(sig_bits(dut.efuse_shadow_probe_o), _LC_WORD)
        await token_go(self.fd.wr, ch)
        self.lc_change_clks = None
        self.lc_watch_gen += 1
        cocotb.start_soon(self._watch_lc_change(lc_pre, self.lc_watch_gen))
        code, _n = await poll_code(self.fd.rd, ch, max_reads=_POLL_READS, until=until)
        return code

    async def _watch_lc_change(self, lc_pre: int | None, gen: int) -> None:
        """Clocks from the go write to the first change of the LC_STATE shadow probe.

        Bounded by 4 W, and ends at the next go; ``lc_change_clks`` stays None when
        the word does not change.
        """
        dut = cocotb.top
        for n in range(1, 4 * self.w + 1):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if gen != self.lc_watch_gen:
                return
            if probe_word(sig_bits(dut.efuse_shadow_probe_o), _LC_WORD) != lc_pre:
                self.lc_change_clks = n
                return

    async def _match(self, ch: str, label: str) -> int | None:
        code = await self._present(ch, RIGHT_TOKEN[ch], CODE_MATCH, label)
        if ch not in self.staging_seen:
            # The first Match read of each channel is the control of the digest staging.
            if code != CODE_MATCH:
                self._close_window()
                hook_fail(
                    self.chk,
                    reason="digest_staging",
                    ch=_CH_NAME[ch],
                    code="none" if code is None else code,
                )
            self.staging_seen.add(ch)
        return code

    async def _mismatch(self, ch: str, label: str) -> int | None:
        return await self._present(ch, TOKEN_OTHER, CODE_MISMATCH, label)

    async def _program(
        self, bit_addr: int, *, go_by_readback: bool = False, read_word: bool = True
    ) -> dict[str, int | None]:
        """Program one bit with the full W wait, then read status and the OTP word.

        Three writes: the address, which is read back and must equal the written value,
        then enable with data 0 and no go, then the same with data 1 and the go bit. The
        data bit differs between the two control writes, so the request fields read back
        show the go write landed; the first control write has no go and starts no
        program (``efuse_interface_ctrl.rdl``). A status read between the second write
        and the go must show ``efuse_req_error`` at 0 (CTRL-PROG-PRE-REQ-ERR), so no
        error left by an earlier request can refuse the program. The command record
        runs from the go write to the end of W. ``program_enable`` is
        dropped before the direct read, so the read interface reaches the bank. A
        refused program sets the sticky ``efuse_req_error``, which holds off every
        later read and program request until software writes
        ``efuse_req_error_clear`` (``efuse_interface_ctrl.adoc``); the flag is
        returned (logged, not graded) and cleared before the direct read.

        With ``go_by_readback`` the go write does not grade its response, and
        ``go_resp`` returns its code; otherwise a go write that is not OKAY fails
        the leaf and ``go_resp`` is None. A go write that gets no B response
        fails the leaf at the bus timeout of the access. Without ``read_word`` no
        direct read runs, and ``word`` and ``bit`` are None.
        """
        addr = program_addr_word(bit_addr)
        await self.fd.wr(PROGRAM_ADDR_ADDR, addr)
        addr_rb = await require_addr_readback(self.fd.rd, PROGRAM_ADDR_ADDR, addr)
        await self.fd.wr(PROGRAM_CTRL_ADDR, program_ctrl_word(data=0, go=0))
        pre = await self.fd.rd(STATUS_ADDR)
        self._ctrl(
            "PROG-PRE-REQ-ERR",
            not pre & _REQ_ERR,
            bit_addr=bit_addr,
            status=f"0x{pre:08x}",
            req_error=int(bool(pre & _REQ_ERR)),
        )
        mark = self.shim.mark()
        go_word = program_ctrl_word(go=1)
        if go_by_readback:
            go_resp = await self.fd.wr_graded_by_readback(PROGRAM_CTRL_ADDR, go_word)
        else:
            await self.fd.wr(PROGRAM_CTRL_ADDR, go_word)
            go_resp = None
        await ClockCycles(cocotb.top.clk_i, self.w)
        own = len(self.shim.programs_since(mark, address=bit_addr))
        every = len(self.shim.programs_since(mark))
        status = await self.fd.rd(STATUS_ADDR)
        pctl = await self.fd.rd(PROGRAM_CTRL_ADDR)
        await self.fd.wr(PROGRAM_CTRL_ADDR, 0)
        req_err = int(bool(status & _REQ_ERR))
        if req_err:
            await self.fd.wr(STATUS_ADDR, _REQ_ERR_CLR)
        word = await direct_word(self, bit_addr // 32) if read_word else None
        return {
            "cmd": own,
            "cmd_all": every,
            "status": status,
            "busy": int(bool(pctl & _PG_BUSY)),
            "done": int(bool(pctl & _PG_DONE)),
            "pstatus": int(bool(pctl & _PG_STATUS)),
            "pctl": pctl,
            "req_err": req_err,
            "word": word,
            "bit": None if word is None else (word >> (bit_addr % 32)) & 1,
            "go_resp": go_resp,
            "addr_rb": addr_rb,
        }

    def _go_issued(self, bit: int, bit_addr: int, res: dict, name: str = "PROG-LC-GO") -> bool:
        """The request fields of a refused program read back as the go wrote them.

        ``efuse_data`` is 0 before the go write and 1 in it, so a lost go write fails.
        """
        exp = program_ctrl_word(go=0)
        return self._ctrl(
            name,
            res["pctl"] & _PG_REQ == exp,
            bit=bit,
            program_ctrl=f"0x{res['pctl']:08x}",
            exp_req=f"0x{exp:08x}",
            program_addr=f"0x{res['addr_rb']:08x}",
            exp_addr=f"0x{program_addr_word(bit_addr):08x}",
        )

    def _grade_refused(self, bit: int, res: dict) -> None:
        """CHK-IF-RMA-REQ-ERR: a program the token gate refuses ends with busy 0, done 1
        and status 1 (``efuse_interface_ctrl.rdl:76``, ``:90``). INFO-IF-RMA-REQ-ERR logs
        the interface status word and the go response, which no text states."""
        st = res["status"]
        self._grade(
            "IF-RMA-REQ-ERR",
            (res["busy"], res["done"], res["pstatus"]) == (0, 1, 1),
            plan_seed=self.plan_seed,
            bit=bit,
            pctl=f"0x{res['pctl']:08x}",
            busy=res["busy"],
            done=res["done"],
            program_status=res["pstatus"],
            exp="busy0/done1/status1",
        )
        self.chk.info(
            "IF-RMA-REQ-ERR",
            plan_seed=self.plan_seed,
            bit=bit,
            match="other_only",
            status=f"0x{st:08x}",
            req_error=int(bool(st & _REQ_ERR)),
            prog_addr_err=int(bool(st & _PROG_ADDR_ERR)),
            rd_addr_err=int(bool(st & _RD_ADDR_ERR)),
            go_resp=res["go_resp"],
        )

    def _golden_with(self, otp_word: int) -> None:
        """Make the post-sense golden carry the current OTP LC_STATE word and spare bit."""
        self.golden.words[_LC_WORD] = otp_word
        set_shadow_golden(self, self.golden)

    # ------------------------------------------------------------------ scenario

    async def run_scenario(self) -> None:
        dut = cocotb.top
        seed = self.random_seed()
        require_legb = "sep_rma_require_legb" in cocotb.plusargs
        cell, pin_seed = _pin(seed)
        if require_legb and cell is not None:
            raise AssertionError(
                f"SETUP FAIL seed={seed} reason=sep_pin_cell with sep_rma_require_legb"
            )
        plan_seed = _S_B if require_legb else pin_seed
        p = plan(T_TRANSIENT, plan_seed)
        self.plan = p
        self.plan_seed = plan_seed
        self.refused_programs = 0
        leg = p.leg
        en = int(leg["enable"])
        start = leg["start"]
        script = [_SCRIPT_CH[s] for s in leg["script"]]
        leg_b = bool(leg["leg_b"])
        leg_s = en == 1 and start in _LEG_S_STARTS
        self.en = en
        self.start = start
        self.window_dead = False
        seed_fields = {
            "run_seed": seed,
            "plan_seed": plan_seed,
            "pin": cell or "none",
            "en": en,
            "start": start,
            "script": "_then_".join(leg["script"]),
            "leg_b": int(leg_b),
            "leg_s": int(leg_s),
        }
        for line in p.log_lines(**seed_fields):
            self.logger.info("%s", line)
        self.chk = SepChkLog(self, _NAME, seed)
        if cell is not None and not self.chk.ctrl(
            "PIN-LEG",
            _PIN[cell][1](p),
            pin=cell,
            plan_seed=plan_seed,
            en=en,
            start=start,
            leg_b=int(leg_b),
            leg_s=int(leg_s),
        ):
            self.chk.finish()
            return
        self.fd = SepEfuseFd(self)
        if p.setup_fail:
            raise AssertionError(f"SETUP FAIL seed={seed} reason={p.setup_fail}")
        if leg_b:
            self.required_evidence = (
                *type(self).required_evidence,
                "CHK-PROG-LC",
                "CHK-PROG-LC-RESENSE",
                "CHK-PROG-LC-SECDIS",
            )
        elif start in (ST_PROD, ST_TEST_DEV):
            self.required_evidence = (*type(self).required_evidence, "CHK-PROG-LC-ORDER")
        if leg_s:
            self.required_evidence = (
                *self.required_evidence,
                "CHK-TRANSIENT-SIMUL",
                "CHK-TRANSIENT-AFTER-BLOCK",
                "CHK-TRANSIENT-AFTER-BLOCK-CHP",
            )
        self.logger.info("EVIDENCE-REQUIRED seed=%d ids=%s", seed, ",".join(self.required_evidence))

        raw0 = p.lc_raw & _LC_RAW_MASK
        staged_word = p.image.words[_LC_WORD] & 0xFFFF_FFFF
        staged_byte = lc_encode(raw0)
        self.staging_seen: set[str] = set()
        self.lc_change_clks: int | None = None
        self.lc_watch_gen = 0
        self.golden = type(p.image)()
        self.golden.words = list(p.image.words)

        # The image staged before the first reset is the one the pre-sim hook wrote.
        self.write_efuse_image(p.image)
        sense = SenseClock(self).start()
        await self.release_no_cpu_reset()
        # secure_tm_req_i stays 0 for the whole leaf.
        self._set_pin(dut, "test_en_strap_i", 0)
        await self.wait_fuse_sense(max_cycles=_SENSE_BOUND)
        if sense.clocks is None:
            sense.stop()
            raise AssertionError("the sense clock did not see the sep_fuse_sense_done_o rise")
        t_sense = sense.clocks
        self.w = max(_W_MULT * t_sense, _W_MIN)
        log_line(self.logger, "INFO-TIME", seed, t_sense=t_sense, w_cycles=self.w, mult=_W_MULT)
        self.shim = SepShimCmdMonitor(dut).start()
        await ClockCycles(dut.clk_i, 2)

        # Window control: a free spare bit lands inside W, and its command shows.
        spare = leg["spare"]
        ctl = await self._program(spare["addr"])
        landed = ctl["busy"] == 0 and ctl["done"] == 1 and ctl["bit"] == 1
        ctl_seen = landed and ctl["cmd"] == 1 and ctl["cmd_all"] == 1
        self.chk.ctrl(
            "WINDOW-CTL",
            ctl_seen,
            bit_addr=spare["addr"],
            busy=ctl["busy"],
            done=ctl["done"],
            bit=ctl["bit"],
            cmds=ctl["cmd"],
            cmds_all=ctl["cmd_all"],
            w_cycles=self.w,
        )
        if not landed:
            hook_fail(
                self.chk,
                reason="window_control",
                bit_addr=spare["addr"],
                busy=ctl["busy"],
                done=ctl["done"],
                bit=ctl["bit"],
                w_cycles=self.w,
            )
        if not ctl_seen:
            hook_fail(
                self.chk,
                reason="window_control_cmd",
                bit_addr=spare["addr"],
                cmds=ctl["cmd"],
                cmds_all=ctl["cmd_all"],
            )
        log_line(self.logger, "INFO-WINDOW-CTL", seed, w_cycles=self.w, landed=1)
        spare_word = field_word(spare["field"]) + spare["word"]
        self.golden.words[spare_word] = ctl["word"]
        set_shadow_golden(self, self.golden)

        # Every CHK-TRANSIENT cell rests on the staged enable: the sensed shadow shows it.
        en_shadow = self._en_probe()
        if not self._ctrl("TRANSIENT-EN", en_shadow == en, staged=en, shadow=en_shadow):
            hook_fail(self.chk, reason="transient_rma_en_shadow", staged=en, shadow=en_shadow)

        # ---------------------------------------------------------- leg A
        open_graded_window(_NAME, self.logger)
        base = await self._lc_and_feat()
        self.chk.info(
            "TRANSIENT-BASE",
            word=f"0x{base['word']:08x}",
            feat=f"0x{base['feat']:016x}",
            staged_byte=f"0x{staged_byte:02x}",
        )
        raw = raw0
        held: dict[str, bool] = {CH_SIP: False, CH_CHIPLET: False}
        pre_reset_codes: dict[str, int | None] = {}
        burn_mark = self.shim.mark()
        for k, ch in enumerate(script, start=1):
            if ch == CH_SIP and held[CH_CHIPLET]:
                # Leg A: a CHIPLET match ends before a later SIP step.
                pre_reset_codes[_CH_NAME[CH_CHIPLET]] = await self._mismatch(
                    CH_CHIPLET, f"a{k}.chp_end"
                )
                held[CH_CHIPLET] = False
            code = await self._match(ch, f"a{k}.{_CH_NAME[ch]}")
            held[ch] = code == CODE_MATCH
            await ClockCycles(dut.clk_i, self.w)
            got = await self._lc_and_feat()
            raw = _transient_next(raw, ch, en)
            if self._grade_transient(k, ch, code, raw, got):
                await self._label(TR_PASS_TRANSIENT)
        for ch in (CH_SIP, CH_CHIPLET):
            if await self.fd.match(ch) == CODE_MATCH:
                pre_reset_codes[_CH_NAME[ch]] = await self._mismatch(ch, f"a.end.{_CH_NAME[ch]}")
                held[ch] = False
        lc_otp = await direct_word(self, _LC_WORD)
        burn_cmds = self.shim.programs_since(burn_mark)
        self._grade(
            "TRANSIENT-NOBURN",
            lc_otp == staged_word and not burn_cmds and ctl["bit"] == 1 and ctl["cmd"] == 1,
            lc_otp_word=f"0x{lc_otp:08x}",
            staged_word=f"0x{staged_word:08x}",
            ctl_spare_bit=ctl["bit"],
            ctl_cmd=ctl["cmd"],
            prog_cmds_in_window=len(burn_cmds),
        )

        # The leg-A reset runs in the window: cp_reset_restore holds the restore
        # at the sense rise, and CHK-TRANSIENT-RESET releases it.
        self._stop_if_held("TRANSIENT-RESET", pre_reset_codes, leg="a")
        shadow_pre_reset = await self._pre_reset_word()
        await self.pulse_rst_ni()
        after = await self._lc_and_feat()
        if self._grade_reset("a", pre_reset_codes, after, raw, shadow_pre_reset):
            await self._label(TR_PASS_RESET)
        if en == 1 and start == ST_RMA_SIP and CH_CHIPLET in script:
            await self._chiplet_after_reset(raw0)

        if leg_s:
            await self._simul(raw0)
            await self._twin_reset(raw0)
            await self._sip_held(raw0)
        else:
            self.chk.info("TRANSIENT-SIMUL-SKIP", en=en, start=start)
            self.chk.info("TRMA-SIP-HELD-SKIP", en=en, start=start)
        await self._en_rise(raw0)
        if leg_b:
            await self._leg_b(seed, staged_word)
        if require_legb:
            self._ctrl(
                "RMA-LEGB",
                leg_b and self.refused_programs == 2,
                leg_b=int(leg_b),
                refused_programs=self.refused_programs,
                plan_seed=plan_seed,
            )
        close_graded_window(self.logger)
        await self._prog_order(raw0, staged_word, leg_b)
        await self.shim.stop()
        self.chk.finish()

    async def _chiplet_after_reset(self, raw0: int) -> None:
        """A CHIPLET match after the leg-A cold reset lands RMA_CHIPLET again.

        Leg A moved the shadow from RMA_SIP to RMA_CHIPLET, and the cold reset
        restored RMA_SIP. The update follows each token match
        (``otp_fuse_controller.adoc:301-307``, row ``TRANSIENT_RMA_EN``;
        ``token_processing.adoc:180-186``),
        so the CHIPLET match after the reset sets bit 2 again (CHK-TRANSIENT
        ``step=a_rst_chp``). The match ends, and a cold reset restores the sensed
        state (CHK-TRANSIENT-RESET ``leg=a_rst_chp``).
        """
        raw = raw0 | (1 << _LC_CHP_BIT)
        code = await self._match(CH_CHIPLET, "a_rst.chp")
        await ClockCycles(cocotb.top.clk_i, self.w)
        got = await self._lc_and_feat()
        if self._grade_transient("a_rst_chp", CH_CHIPLET, code, raw, got):
            await self._label(TR_PASS_TRANSIENT)
        codes = {_CH_NAME[CH_CHIPLET]: await self._mismatch(CH_CHIPLET, "a_rst.chp_end")}
        self._stop_if_held("TRANSIENT-RESET", codes, leg="a_rst_chp")
        pre_reset_word = await self._pre_reset_word()
        await self.pulse_rst_ni()
        after = await self._lc_and_feat()
        if self._grade_reset("a_rst_chp", codes, after, raw, pre_reset_word):
            await self._label(TR_PASS_RESET)

    async def _prog_order(self, raw0: int, staged_word: int, leg_b: bool) -> None:
        """CHK-PROG-LC-ORDER: a bit-2 program with RMA_CHIPLET matched and bit 1 not sensed.

        ``otp_fuse_controller.adoc`` (row ``LC_STATE``) requires bit 1 in the
        pre-write state, and ``doc/programmer/src/sep-programming.adoc`` (section
        Token Matching) takes bit 1 from the fuses at the last sense. ``step=clear``:
        bit 1 is clear in the fuses and in the shadow, and the program is refused.
        ``step=shadow``: with the CHIPLET match ended and the ``TRANSIENT_RMA_EN``
        shadow at 0 (a sensed 1 is written to 0, CTRL-PROG-LC-ORDER-EN-ZERO), the
        shadow reads the start word with RMA_SIP matched, and a shadow write sets
        bit 1 in the ``LC_STATE`` shadow only; after the SIP match ends and the
        CHIPLET match is presented again, the shadow still reads the written word
        right before the go (CTRL-PROG-LC-ORDER-SHADOW), and the program is still
        refused. A refusal is no program command within W and the OTP word equal to
        the staged word. CTRL-PROG-LC-ORDER-MATCH shows the RMA_CHIPLET match, and
        CTRL-PROG-LC-ORDER-GO shows each go write reached ``EFUSE_PROGRAM_CTRL``. The
        step runs last, with the graded window closed, because a landed bit changes
        every later state. A leaf that does not run it logs
        ``INFO-PROG-LC-ORDER-SKIP``.
        """
        if leg_b or self.start not in (ST_PROD, ST_TEST_DEV) or (raw0 >> _LC_SIP_BIT) & 1:
            self.chk.info("PROG-LC-ORDER-SKIP", start=self.start, leg_b=int(leg_b))
            return
        code = await self._match(CH_CHIPLET, "o.chp")
        self._ctrl("PROG-LC-ORDER-MATCH", code == CODE_MATCH, chp_code=_hex2(code))
        clear = await self._program(_LC_BIT2, go_by_readback=True)
        go_clear = self._go_issued(2, _LC_BIT2, clear, name="PROG-LC-ORDER-GO")
        self._grade_order_refused("clear", go_clear, clear, staged_word, code)

        # The CHIPLET match ends before bit 1 reaches the shadow, so no held match
        # acts on the shadow word that the control grades. With the enable at 0 no
        # match updates LC_STATE, so the shadow write alone sets bit 1.
        chp_mid = await self._mismatch(CH_CHIPLET, "o.chp_mid")
        if self.en:
            await self._en_zero("PROG-LC-ORDER-EN-ZERO")
        lc_addr = shadow_addr("LC_STATE")
        sip = await self._match(CH_SIP, "o.sip")
        start_shadow = _lc_word(raw0)
        pre_wr = await self.fd.rd(lc_addr)
        exp_shadow = _lc_word(raw0 | (1 << _LC_SIP_BIT))
        wr_resp = await self.fd.wr_graded_by_readback(lc_addr, exp_shadow)
        shadow = await self.fd.rd(lc_addr)
        sip_end = await self._mismatch(CH_SIP, "o.sip_end")
        chp_code = await self._match(CH_CHIPLET, "o.chp2")
        pre_go = await self.fd.rd(lc_addr)
        self._ctrl(
            "PROG-LC-ORDER-SHADOW",
            chp_mid == CODE_MISMATCH
            and sip == CODE_MATCH
            and pre_wr == start_shadow
            and shadow == exp_shadow
            and sip_end == CODE_MISMATCH
            and chp_code == CODE_MATCH
            and pre_go == exp_shadow,
            chp_mid=_hex2(chp_mid),
            sip_code=_hex2(sip),
            pre_wr=f"0x{pre_wr:08x}",
            start_shadow=f"0x{start_shadow:08x}",
            shadow=f"0x{shadow:08x}",
            exp_shadow=f"0x{exp_shadow:08x}",
            wr_resp=wr_resp,
            sip_end=_hex2(sip_end),
            chp_code=_hex2(chp_code),
            pre_go=f"0x{pre_go:08x}",
        )
        sh = await self._program(_LC_BIT2, go_by_readback=True)
        go_sh = self._go_issued(2, _LC_BIT2, sh, name="PROG-LC-ORDER-GO")
        self._grade_order_refused("shadow", go_sh, sh, staged_word, chp_code)
        await self._mismatch(CH_CHIPLET, "o.chp_end")

    def _grade_order_refused(
        self, step: str, go: bool, res: dict, staged_word: int, chp_code: int | None
    ) -> None:
        """CHK-PROG-LC-ORDER: the bit-2 program issued no command and left the OTP word."""
        self._grade(
            "PROG-LC-ORDER",
            go and res["cmd"] == 0 and res["cmd_all"] == 0 and res["word"] == staged_word,
            step=step,
            start=self.start,
            bit=2,
            chp_code=_hex2(chp_code),
            shim_cmd=res["cmd"],
            shim_cmd_all=res["cmd_all"],
            w_cycles=self.w,
            lc_otp_word=f"0x{res['word']:08x}",
            exp_otp_word=f"0x{staged_word:08x}",
            landed=res["bit"],
            busy=res["busy"],
            done=res["done"],
            req_err=res["req_err"],
            program_status=res["pstatus"],
            go_resp=res["go_resp"],
        )

    async def _simul(self, raw0: int) -> None:
        """Leg S: an RMA_SIP match while an RMA_CHIPLET match is held.

        From TEST_DEV or PROD with the enable at 1, a CHIPLET match changes nothing
        (CHK-TRANSIENT ``step=simul_chp``). The SIP match that follows while the
        CHIPLET match is held does not fall through to RMA_SIP: after W the whole
        LC_STATE word, its probe and FEAT_CTRL keep the start state
        (otp_fuse_controller.adoc:301-307, row TRANSIENT_RMA_EN). Both channels read
        Match after the SIP match and the CHIPLET channel still reads Match after W, in
        the same line, so
        a script that never held both cannot pass. SIP ends first, then CHIPLET;
        an end go that does not reach Mismatch ends the leaf before the cold
        reset of the twin script.
        """
        dut = cocotb.top
        p = self.plan
        tag = "s1"
        chp = await self._match(CH_CHIPLET, f"{tag}.chp")
        await ClockCycles(dut.clk_i, self.w)
        got = await self._lc_and_feat()
        if self._grade_transient(
            "simul_chp", CH_CHIPLET, chp, _transient_next(raw0, CH_CHIPLET, 1), got
        ):
            await self._label(TR_PASS_TRANSIENT)

        sip = await self._match(CH_SIP, f"{tag}.sip")
        chp_held = await self.fd.match(CH_CHIPLET)
        sip_held = await self.fd.match(CH_SIP)
        await ClockCycles(dut.clk_i, self.w)
        got = await self._lc_and_feat()
        chp_after_w = await self.fd.match(CH_CHIPLET)
        held = {
            "chp_go": chp,
            "sip_go": sip,
            "chp_held": chp_held,
            "sip_held": sip_held,
            "chp_after_w": chp_after_w,
        }
        held_ok = all(c == CODE_MATCH for c in held.values())
        held_fields = {k: _hex2(v) for k, v in held.items()}
        self._ctrl("TRANSIENT-SIMUL-HELD", held_ok, **held_fields)
        exp_raw = raw0
        exp_word = _lc_word(exp_raw)
        exp_feat = feat_ctrl_profile(exp_raw, p.sip_dis, p.sys_dis)
        probe_byte = None if got["probe_lc"] is None else got["probe_lc"] & LC_FIELD_MASK
        ok = self._grade(
            "TRANSIENT-SIMUL",
            held_ok
            and got["word"] == exp_word
            and probe_byte == lc_encode(exp_raw)
            and got["feat"] == exp_feat.value
            and got["probe_feat"] == exp_feat.value,
            start=self.start,
            **held_fields,
            w_cycles=self.w,
            exp_word=f"0x{exp_word:08x}",
            got_word=f"0x{got['word']:08x}",
            probe_byte="x" if probe_byte is None else f"0x{probe_byte:02x}",
            exp_feat=f"0x{exp_feat.value:016x}",
            got_feat=f"0x{got['feat']:016x}",
            probe_feat="x" if got["probe_feat"] is None else f"0x{got['probe_feat']:016x}",
            exp_state=lc_state_class(exp_raw),
        )
        if ok:
            await self._label(TR_PASS_SIMUL)
        sip_end = await self._mismatch(CH_SIP, f"{tag}.sip_end")
        chp_end = await self._mismatch(CH_CHIPLET, f"{tag}.chp_end")
        ends_ok = sip_end == CODE_MISMATCH and chp_end == CODE_MISMATCH
        self._ctrl(
            "TRANSIENT-SIMUL-END",
            ends_ok,
            sip_end=_hex2(sip_end),
            chp_end=_hex2(chp_end),
        )
        if not ends_ok:
            self.chk.finish()

    async def _twin_reset(self, raw0: int) -> None:
        """SIP match alone, then a cold reset, graded by CHK-TRANSIENT-RESET.

        First, right after the simultaneous script, a lone SIP match must land
        RMA_SIP without a reset (CHK-TRANSIENT-AFTER-BLOCK,
        ``otp_fuse_controller.adoc:301-307``, row ``TRANSIENT_RMA_EN``). After its
        Mismatch go a lone
        CHIPLET match must then land RMA_CHIPLET without a reset
        (CHK-TRANSIENT-AFTER-BLOCK-CHP): the CHIPLET match blocked in the
        simultaneous script does not use up the CHIPLET update. Both Mismatch
        goes must reach their code (CTRL-TRANSIENT-AFTER-BLOCK-END; a missing
        end ends the leaf there), and a cold reset follows, all with the window
        closed. The window opens again after that reset. Then the
        twin SIP match lands RMA_SIP from the sensed start state (CHK-TRANSIENT
        ``step=simul_twin``); after its Mismatch go a cold reset restores the
        staged state (CHK-TRANSIENT-RESET ``leg=simul``), so that reset always
        follows a transient update.
        """
        dut = cocotb.top
        tag = "t1"
        close_graded_window(self.logger)
        obs_sip = await self._match(CH_SIP, f"{tag}.obs_sip")
        await ClockCycles(dut.clk_i, self.w)
        obs = await self._lc_and_feat()
        self._grade_transient(
            "after_block",
            CH_SIP,
            obs_sip,
            _transient_next(raw0, CH_SIP, 1),
            obs,
            name="TRANSIENT-AFTER-BLOCK",
        )
        obs_end = await self._mismatch(CH_SIP, f"{tag}.obs_sip_end")
        sip_raw = _transient_next(raw0, CH_SIP, 1)
        obs_chp = await self._match(CH_CHIPLET, f"{tag}.obs_chp")
        await ClockCycles(dut.clk_i, self.w)
        obs = await self._lc_and_feat()
        self._grade_transient(
            "after_block_chp",
            CH_CHIPLET,
            obs_chp,
            _transient_next(sip_raw, CH_CHIPLET, 1),
            obs,
            name="TRANSIENT-AFTER-BLOCK-CHP",
        )
        chp_end = await self._mismatch(CH_CHIPLET, f"{tag}.obs_chp_end")
        if not self._ctrl(
            "TRANSIENT-AFTER-BLOCK-END",
            obs_end == CODE_MISMATCH and chp_end == CODE_MISMATCH,
            sip_end=_hex2(obs_end),
            chp_end=_hex2(chp_end),
        ):
            self.chk.finish()
        await self.pulse_rst_ni()
        self._reopen_window()
        twin = await self._match(CH_SIP, f"{tag}.sip")
        await ClockCycles(dut.clk_i, self.w)
        got = await self._lc_and_feat()
        if self._grade_transient("simul_twin", CH_SIP, twin, _transient_next(raw0, CH_SIP, 1), got):
            await self._label(TR_PASS_TRANSIENT)
        codes = {"twin_sip": await self._mismatch(CH_SIP, f"{tag}.sip_end")}
        self._stop_if_held("TRANSIENT-RESET", codes, leg="simul")
        pre_reset_word = await self._pre_reset_word()
        await self.pulse_rst_ni()
        after = await self._lc_and_feat()
        raw_twin = _transient_next(raw0, CH_SIP, 1)
        if self._grade_reset("simul", codes, after, raw_twin, pre_reset_word):
            await self._label(TR_PASS_RESET)

    async def _sip_held(self, raw0: int) -> None:
        """OBS-TRMA-SIP-HELD: a held SIP match when the CHIPLET match that blocks it ends.

        From TEST_DEV or PROD with the enable at 1, a CHIPLET match is held and a
        SIP match follows. After W both channels read Match and the start state
        shows (CTRL-TRMA-SIP-HELD ``phase=pre``). The CHIPLET match ends first;
        after W the CHIPLET channel reads Mismatch and the SIP channel Match
        (``phase=post``). The OBS line logs the state before and after the
        CHIPLET end. The SIP match then ends (CTRL-TRMA-SIP-HELD-END; a missing
        end ends the leaf there) and a cold reset restores the sensed state, all
        with the window closed.
        """
        dut = cocotb.top
        tag = "h1"
        close_graded_window(self.logger)
        codes: dict[str, int | None] = {}
        codes["chp_go"] = await self._match(CH_CHIPLET, f"{tag}.chp")
        codes["sip_go"] = await self._match(CH_SIP, f"{tag}.sip")
        await ClockCycles(dut.clk_i, self.w)
        codes["chp_held"] = await self.fd.match(CH_CHIPLET)
        codes["sip_held"] = await self.fd.match(CH_SIP)
        before = await self._snap()
        self._ctrl(
            "TRMA-SIP-HELD",
            all(c == CODE_MATCH for c in codes.values()) and self._shows(before, raw0),
            phase="pre",
            exp_state=lc_state_class(raw0),
            exp_word=f"0x{_lc_word(raw0):08x}",
            **{k: _hex2(v) for k, v in codes.items()},
            **_snap_fields("before", before),
        )
        post: dict[str, int | None] = {}
        post["chp_end"] = await self._mismatch(CH_CHIPLET, f"{tag}.chp_end")
        await ClockCycles(dut.clk_i, self.w)
        post["chp_after_w"] = await self.fd.match(CH_CHIPLET)
        post["sip_after_w"] = await self.fd.match(CH_SIP)
        after = await self._snap()
        self._ctrl(
            "TRMA-SIP-HELD",
            post["chp_end"] == CODE_MISMATCH
            and post["chp_after_w"] == CODE_MISMATCH
            and post["sip_after_w"] == CODE_MATCH,
            phase="post",
            **{k: _hex2(v) for k, v in post.items()},
        )
        self.chk.obs(
            "TRMA-SIP-HELD",
            start=self.start,
            w_cycles=self.w,
            **{k: _hex2(v) for k, v in {**codes, **post}.items()},
            **_snap_fields("before", before),
            **_snap_fields("after", after),
        )
        sip_end = await self._mismatch(CH_SIP, f"{tag}.sip_end")
        if not self._ctrl(
            "TRMA-SIP-HELD-END",
            post["chp_end"] == CODE_MISMATCH and sip_end == CODE_MISMATCH,
            chp_end=_hex2(post["chp_end"]),
            sip_end=_hex2(sip_end),
        ):
            self.chk.finish()
        await self.pulse_rst_ni()
        self._reopen_window()

    async def _en_zero(self, ctrl: str) -> int:
        """Write the ``TRANSIENT_RMA_EN`` shadow from 1 to 0, other bits as read.

        ``ctrl``: the frontdoor reads 1 before the write, and the frontdoor and the
        probe read 0 after it. Returns the write response.
        """
        keep = ~_EN_MASK & 0xFFFF_FFFF
        en_word = await self.fd.rd(_EN_ADDR)
        resp = await self.fd.wr_graded_by_readback(_EN_ADDR, en_word & keep)
        zero_fd = await self.fd.rd(_EN_ADDR) & _EN_MASK
        zero_probe = self._en_probe()
        self._ctrl(
            ctrl,
            (en_word & _EN_MASK) == 1 and zero_fd == 0 and zero_probe == 0,
            en_before=en_word & _EN_MASK,
            wr_resp=resp_name(resp),
            en_fd=zero_fd,
            en_probe=zero_probe,
        )
        return resp

    async def _en_rise(self, raw0: int) -> None:
        """OBS-TRMA-EN-RISE-HELD: a held match when ``TRANSIENT_RMA_EN`` goes from 0 to 1.

        The channel is the one whose match moves the start state with the enable
        at 1: SIP from TEST_DEV and PROD, CHIPLET from RMA_SIP. Other starts log
        INFO-TRMA-EN-RISE-SKIP. With the sensed enable at 1 the leaf first writes
        the enable shadow to 0 (CTRL-TRMA-EN-ZERO: the frontdoor reads 1 before
        the write and the frontdoor and probe read 0 after it). The match is
        made; after W the channel reads Match, the enable reads 0 and the start
        state shows (CTRL-TRMA-EN-RISE ``phase=pre``). The leaf writes the enable
        to 1, and the frontdoor and probe read 1 (``phase=wr``); after W the
        channel still reads Match (``phase=post``). The OBS line logs the write
        responses and the state before and after the enable write. The match
        ends (CTRL-TRMA-EN-RISE-END; a missing end ends the leaf there) and a
        cold reset re-senses the staged enable and state, all with the window
        closed. Each write keeps the other bits of the enable word as read.
        """
        if self.start in (ST_TEST_DEV, ST_PROD):
            ch = CH_SIP
        elif self.start == ST_RMA_SIP:
            ch = CH_CHIPLET
        else:
            self.chk.info("TRMA-EN-RISE-SKIP", en=self.en, start=self.start)
            return
        dut = cocotb.top
        tag = "e1"
        keep = ~_EN_MASK & 0xFFFF_FFFF
        close_graded_window(self.logger)
        zero_resp = await self._en_zero("TRMA-EN-ZERO") if self.en else None
        code = await self._match(ch, f"{tag}.{_CH_NAME[ch]}")
        await ClockCycles(dut.clk_i, self.w)
        held_pre = await self.fd.match(ch)
        en_word = await self.fd.rd(_EN_ADDR)
        pre_probe = self._en_probe()
        before = await self._snap()
        self._ctrl(
            "TRMA-EN-RISE",
            code == CODE_MATCH
            and held_pre == CODE_MATCH
            and (en_word & _EN_MASK) == 0
            and pre_probe == 0
            and self._shows(before, raw0),
            phase="pre",
            tok=_CH_NAME[ch],
            code=_hex2(code),
            held=_hex2(held_pre),
            en_fd=en_word & _EN_MASK,
            en_probe=pre_probe,
            exp_state=lc_state_class(raw0),
            exp_word=f"0x{_lc_word(raw0):08x}",
            **_snap_fields("before", before),
        )
        rise_resp = await self.fd.wr_graded_by_readback(_EN_ADDR, (en_word & keep) | _EN_MASK)
        rise_fd = await self.fd.rd(_EN_ADDR) & _EN_MASK
        rise_probe = self._en_probe()
        self._ctrl(
            "TRMA-EN-RISE",
            rise_fd == 1 and rise_probe == 1,
            phase="wr",
            wr_resp=resp_name(rise_resp),
            en_fd=rise_fd,
            en_probe=rise_probe,
        )
        await ClockCycles(dut.clk_i, self.w)
        held_post = await self.fd.match(ch)
        after = await self._snap()
        self._ctrl("TRMA-EN-RISE", held_post == CODE_MATCH, phase="post", held=_hex2(held_post))
        self.chk.obs(
            "TRMA-EN-RISE-HELD",
            start=self.start,
            tok=_CH_NAME[ch],
            sensed_en=self.en,
            w_cycles=self.w,
            zero_wr_resp="none" if zero_resp is None else resp_name(zero_resp),
            rise_wr_resp=resp_name(rise_resp),
            code=_hex2(code),
            held_pre=_hex2(held_pre),
            held_post=_hex2(held_post),
            en_fd=rise_fd,
            en_probe=rise_probe,
            **_snap_fields("before", before),
            **_snap_fields("after", after),
        )
        end = await self._mismatch(ch, f"{tag}.{_CH_NAME[ch]}_end")
        if not self._ctrl(
            "TRMA-EN-RISE-END", end == CODE_MISMATCH, tok=_CH_NAME[ch], end=_hex2(end)
        ):
            self.chk.finish()
        await self.pulse_rst_ni()
        self._reopen_window()

    def _leg_b_code(self, step: str, code: int | None, want: int) -> None:
        """Grade the code a leg B match or mismatch go reaches.

        The program authorization that follows a go is graded only after the go
        reaches its code. A bounded poll that ends first, or a different code,
        fails CHK-PROG-LC and ends the leaf, so no refusal is graded against a
        channel state other than the one the step sets up.
        """
        self.leg_b_codes.append(f"{step}:{'none' if code is None else f'0x{code:02x}'}")
        if code != want:
            self._grade(
                "PROG-LC",
                False,
                step=step,
                exp_code=f"0x{want:02x}",
                code="none" if code is None else f"0x{code:02x}",
                w_cycles=self.w,
            )
            self.chk.finish()

    async def _release_sep_reset(self) -> bool:
        """Release the SEP reset with the IC_RESET override; True when both probes read 1.

        Under a SEC_DIS match that holds off the sense, the SEP reset stays held, and
        the override is the release of a part whose sense does not complete
        (``hw/sys/sep/doc/security_disable.adoc``). The frontdoor master needs it.
        """
        dut = cocotb.top
        dut.jtag_sep_reset_n_ovrd_i.value = 1
        dut.jtag_sep_reset_n_val_i.value = 1
        released = False
        for _ in range(_RESET_SYNC):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.sep_cpu_reset_n_o, allow_unknown=True) and self.rd(
                dut.dbg_sep_reset_n_o, allow_unknown=True
            ):
                released = True
                break
        await RisingEdge(dut.clk_i)
        return released

    async def _sd_sense(self) -> tuple[int, int]:
        """``lcc_security_disable_probe_o`` and ``sep_fuse_sense_done_o``.

        An unknown SEC_DIS reads 0 and an unknown sense done reads 1, so neither
        passes the held SEC_DIS state.
        """
        dut = cocotb.top
        await ReadOnly()
        sd = sig_bits(dut.lcc_security_disable_probe_o)
        done = sig_bits(dut.sep_fuse_sense_done_o)
        await RisingEdge(dut.clk_i)
        return int(sd == "1"), int(done != "0")

    async def _secdis_bit2(self, sense1: int) -> dict:
        """A bit-2 program under a SEC_DIS match that holds off the sense.

        Bit 1 is in the fuses and was sensed (``sense1``). A SEC_DIS match and a cold
        reset with the token kept hold off the sense (``security_disable.adoc``,
        Reset Persistence). With the SEP reset released by the IC_RESET override,
        ``TOKEN_T2`` is presented on the CHIPLET channel and, after W, bit 2 is
        programmed. ``otp_fuse_controller.adoc`` (Fuse Programming and RMA
        Authorization): while security disable holds off fuse sensing, a program of
        LC_STATE[2] is always refused. No text defines a direct OTP read before sense
        done, so the step reads no OTP word under SEC_DIS: the refusal is the shim
        command count of the program, and the OTP word is read after the cold reset
        that ends the step. CTRL-PROG-LC-SECDIS-HOLD: the SEC_DIS go read
        Match before the reset, the override released both reset probes, and SEC_DIS
        reads 1 with sense not done before the token and after the program.
        CTRL-PROG-LC-SECDIS-GO: the go reached ``EFUSE_PROGRAM_CTRL``.
        CHK-PROG-LC-SECDIS-IDLE: sense done reads 0 before the token write, and the
        CHIPLET code read W clocks after its go is Idle ``0x00``
        (``token_processing.adoc:98-99``: RMA results remain idle until fuse sensing
        completes). OBS-PROG-LC-SECDIS-STATUS logs the
        interface status: no text states the status of a refused program under
        SEC_DIS. The SEC_DIS channel then gets ``TOKEN_OTHER``, the override
        is cleared and a cold reset senses the fuses again. The digest and its valid
        bit survive reset, and a retained digest gives a result again once sense is
        done (``token_processing.adoc``, Token Submission and Reset Persistence); the
        CHIPLET digest before the step is that of ``TOKEN_OTHER``. So
        CTRL-PROG-LC-SECDIS-TOKEN: the CHIPLET array reads back the ``TOKEN_T2`` words
        under SEC_DIS, and the CHIPLET channel reaches Match after the resense with no
        new go, which only the go under SEC_DIS explains. A mismatch go then ends the
        CHIPLET match (CTRL-PROG-LC-SECDIS-END: SEC_DIS dropped, the ``LC_STATE``
        shadow word equals ``sense1`` and the CHIPLET channel reads Mismatch). The step
        runs with
        the graded window closed. Every token uses word order 0 to 7 and the step
        takes no draw from the plan.
        """
        dut = cocotb.top
        order = range(8)
        close_graded_window(self.logger)
        sd_code, _n = await sec_dis_go(self.fd, TOKEN_ZERO, CODE_MATCH, max_reads=_POLL_READS)
        await rst_pulse(self)
        released = await self._release_sep_reset()
        sd_pre, done_pre = await self._sd_sense()
        await write_token(self.fd.wr, CH_CHIPLET, RIGHT_TOKEN[CH_CHIPLET], order)
        tok_rb = [await self.fd.rd(a) for a in TOKEN_ARRAY_ADDR[CH_CHIPLET]]
        await token_go(self.fd.wr, CH_CHIPLET)
        await ClockCycles(dut.clk_i, self.w)
        chp = await self.fd.match(CH_CHIPLET)
        self._grade(
            "PROG-LC-SECDIS-IDLE",
            chp == CODE_IDLE and done_pre == 0,
            chp_code=_hex2(chp),
            exp=_hex2(CODE_IDLE),
            sense_done=done_pre,
            exp_sense_done=0,
            w_cycles=self.w,
        )
        res = await self._program(_LC_BIT2, go_by_readback=True, read_word=False)
        sd_post, done_post = await self._sd_sense()
        go = self._go_issued(2, _LC_BIT2, res, name="PROG-LC-SECDIS-GO")
        if res["cmd"] or res["cmd_all"]:
            # Graded here: the sense after the closing cold reset would report a
            # landed bit through the backdoor shadow check first.
            self._grade(
                "PROG-LC-SECDIS",
                False,
                bit=2,
                stage="program",
                chp_code=_hex2(chp),
                shim_cmd=res["cmd"],
                shim_cmd_all=res["cmd_all"],
                w_cycles=self.w,
            )
            self.chk.finish()
        hold = self._ctrl(
            "PROG-LC-SECDIS-HOLD",
            sd_code == CODE_MATCH
            and released
            and (sd_pre, done_pre, sd_post, done_post) == (1, 0, 1, 0),
            sd_code=_hex2(sd_code),
            released=int(released),
            sec_dis_pre=sd_pre,
            sense_done_pre=done_pre,
            sec_dis_post=sd_post,
            sense_done_post=done_post,
        )
        st = res["status"]
        self.chk.obs(
            "PROG-LC-SECDIS-STATUS",
            plan_seed=self.plan_seed,
            status=f"0x{st:08x}",
            req_error=int(bool(st & _REQ_ERR)),
            prog_addr_err=int(bool(st & _PROG_ADDR_ERR)),
            pctl=f"0x{res['pctl']:08x}",
            busy=res["busy"],
            done=res["done"],
            program_status=res["pstatus"],
            go_resp=res["go_resp"],
        )
        drop, _n = await sec_dis_go(self.fd, TOKEN_OTHER, CODE_MISMATCH, max_reads=_POLL_READS)
        sd_drop, _done = await self._sd_sense()
        dut.jtag_sep_reset_n_ovrd_i.value = 0
        dut.jtag_sep_reset_n_val_i.value = 0
        await self.pulse_rst_ni()
        resense = await self.fd.rd(shadow_addr("LC_STATE"))
        chp_resense, _n = await poll_code(
            self.fd.rd, CH_CHIPLET, max_reads=_POLL_READS, until=CODE_MATCH
        )
        exp_words = token_words(RIGHT_TOKEN[CH_CHIPLET])
        token = self._ctrl(
            "PROG-LC-SECDIS-TOKEN",
            tok_rb == exp_words and chp_resense == CODE_MATCH,
            token_rb=",".join(f"0x{w:08x}" for w in tok_rb),
            exp_token=",".join(f"0x{w:08x}" for w in exp_words),
            chp_secdis=_hex2(chp),
            chp_resense=_hex2(chp_resense),
        )
        await write_token(self.fd.wr, CH_CHIPLET, TOKEN_OTHER, order)
        await token_go(self.fd.wr, CH_CHIPLET)
        chp_end, _n = await poll_code(
            self.fd.rd, CH_CHIPLET, max_reads=_POLL_READS, until=CODE_MISMATCH
        )
        res["word"] = await direct_word(self, _LC_WORD)
        res["bit"] = (res["word"] >> _LC_CHP_BIT) & 1
        end = self._ctrl(
            "PROG-LC-SECDIS-END",
            drop == CODE_MISMATCH
            and sd_drop == 0
            and resense == sense1
            and chp_end == CODE_MISMATCH,
            sd_drop_code=_hex2(drop),
            sec_dis=sd_drop,
            lc_shadow=f"0x{resense:08x}",
            exp_lc_shadow=f"0x{sense1:08x}",
            chp_end=_hex2(chp_end),
        )
        if not end:
            self.chk.finish()
        self._reopen_window()
        return {"res": res, "go": go, "hold": hold, "token": token, "chp": chp}

    def _grade_secdis(self, sd: dict, otp1: int, own2_ok: bool) -> bool:
        """CHK-PROG-LC-SECDIS: the bit-2 program under SEC_DIS issued no command.

        The OTP word stays ``otp1`` (bit 1 only). The control is the same CHIPLET
        match and bit-2 program after a sense with no SEC_DIS match, which lands
        (CHK-PROG-LC ``bit=2 match=own``, ``ctl_own_landed``).
        """
        res = sd["res"]
        return self._grade(
            "PROG-LC-SECDIS",
            sd["go"]
            and sd["hold"]
            and sd["token"]
            and res["cmd"] == 0
            and res["cmd_all"] == 0
            and res["word"] == otp1
            and own2_ok,
            bit=2,
            chp_code=_hex2(sd["chp"]),
            shim_cmd=res["cmd"],
            shim_cmd_all=res["cmd_all"],
            w_cycles=self.w,
            lc_otp_word=f"0x{res['word']:08x}",
            exp_otp_word=f"0x{otp1:08x}",
            landed=res["bit"],
            req_err=res["req_err"],
            ctl_own_landed=int(own2_ok),
        )

    async def _leg_b(self, seed: int, staged_word: int) -> None:
        """Program authorization of LC_STATE bits 1 and 2 (TEST_DEV, enable 0)."""
        self.leg_b_codes: list[str] = []
        shadow0 = await self.fd.rd(shadow_addr("LC_STATE"))

        # Bit 1 with only RMA_CHIPLET matched: refused.
        self._leg_b_code("b1.chp", await self._match(CH_CHIPLET, "b1.chp"), CODE_MATCH)
        ref1 = await self._program(_LC_BIT1, go_by_readback=True)
        go1 = self._go_issued(1, _LC_BIT1, ref1)
        self._grade_refused(1, ref1)
        self.refused_programs += 1
        shadow_ref1 = await self.fd.rd(shadow_addr("LC_STATE"))
        self._leg_b_code(
            "b1.chp_end", await self._mismatch(CH_CHIPLET, "b1.chp_end"), CODE_MISMATCH
        )

        # Bit 1 with RMA_SIP matched: lands.
        self._leg_b_code("b1.sip", await self._match(CH_SIP, "b1.sip"), CODE_MATCH)
        own1 = await self._program(_LC_BIT1)
        shadow_own1 = await self.fd.rd(shadow_addr("LC_STATE"))
        sip_end = await self._mismatch(CH_SIP, "b1.sip_end")
        chp_code = await self.fd.match(CH_CHIPLET)
        otp1 = staged_word | (1 << _LC_SIP_BIT)

        # Bit 2 with RMA_CHIPLET matched while bit 1 is in the OTP but not yet
        # sensed: refused.
        self._leg_b_code("b2.unsensed", await self._match(CH_CHIPLET, "b2.unsensed"), CODE_MATCH)
        uns = await self._program(_LC_BIT2, go_by_readback=True)
        go_uns = self._go_issued(2, _LC_BIT2, uns, name="PROG-LC-RESENSE-GO")
        uns_end = await self._mismatch(CH_CHIPLET, "b2.unsensed_end")
        resense_graded = self._grade(
            "PROG-LC-RESENSE",
            go_uns
            and uns["cmd"] == 0
            and uns["cmd_all"] == 0
            and uns["word"] == otp1
            and own1["word"] == otp1
            and uns_end == CODE_MISMATCH,
            bit=2,
            shim_cmd=uns["cmd"],
            shim_cmd_all=uns["cmd_all"],
            w_cycles=self.w,
            lc_otp_word=f"0x{uns['word']:08x}",
            exp_otp_word=f"0x{otp1:08x}",
            landed=uns["bit"],
            busy=uns["busy"],
            done=uns["done"],
            req_err=uns["req_err"],
            program_status=uns["pstatus"],
            go_resp=uns["go_resp"],
            chp_end=_hex2(uns_end),
        )
        if own1["bit"] == 1:
            self._golden_with(own1["word"])
        await self.pulse_rst_ni()
        sense1 = await self.fd.rd(shadow_addr("LC_STATE"))
        r1 = (staged_word & _LC_RAW_MASK) | (1 << _LC_SIP_BIT)
        exp1 = _lc_word(r1)
        own1_ok = (
            own1["cmd"] >= 1
            and own1["busy"] == 0
            and own1["done"] == 1
            and own1["word"] == otp1
            and shadow_own1 == shadow0
            and sense1 == exp1
            and sip_end == CODE_MISMATCH
            and chp_code == CODE_MISMATCH
        )
        ref1_graded = self._grade(
            "PROG-LC",
            go1
            and ref1["cmd"] == 0
            and ref1["cmd_all"] == 0
            and ref1["word"] == staged_word
            and shadow_ref1 == shadow0
            and own1_ok,
            bit=1,
            match="other_only",
            role="new",
            shim_cmd=ref1["cmd"],
            shim_cmd_all=ref1["cmd_all"],
            w_cycles=self.w,
            lc_otp_word=f"0x{ref1['word']:08x}",
            landed=ref1["bit"],
            busy=ref1["busy"],
            done=ref1["done"],
            req_err=ref1["req_err"],
            shadow_pre=f"0x{shadow0 & LC_FIELD_MASK:02x}",
            shadow_after_sense="na",
            exp_after_sense="na",
            state_after_sense="na",
            ctl_own_landed=int(own1_ok),
            go_codes=",".join(self.leg_b_codes),
        )
        own1_graded = self._grade(
            "PROG-LC",
            own1_ok,
            bit=1,
            match="own",
            role="new",
            shim_cmd=int(own1["cmd"] >= 1),
            w_cycles=self.w,
            lc_otp_word=f"0x{own1['word']:08x}",
            landed=own1["bit"],
            shadow_pre=f"0x{shadow_own1 & LC_FIELD_MASK:02x}",
            shadow_after_sense=f"0x{sense1:08x}",
            exp_after_sense=f"0x{exp1:08x}",
            state_after_sense=lc_state_class(r1),
            sip_end=f"0x{sip_end:02x}" if sip_end is not None else "none",
            chp_code=f"0x{chp_code:02x}",
            go_codes=",".join(self.leg_b_codes),
        )
        # Both bit-1 programs (other channel refused, own channel landed) and the
        # unsensed bit-2 program are graded above; the label releases their
        # x_lc_prog_gate cells.
        if ref1_graded and own1_graded and resense_graded:
            await self._label(TR_PASS_PROG_LC)

        secdis = await self._secdis_bit2(sense1)

        # Bit 2 with only RMA_SIP matched: refused (control of the open refusal).
        self._leg_b_code("b2.sip", await self._match(CH_SIP, "b2.sip"), CODE_MATCH)
        chp_held = await self.fd.match(CH_CHIPLET)
        self.chk.info("PROG-LC-CHP", chp_code=f"0x{chp_held:02x}")
        close_graded_window(self.logger)
        ref2 = await self._program(_LC_BIT2, go_by_readback=True)
        self._reopen_window()
        go2 = self._go_issued(2, _LC_BIT2, ref2)
        self._grade_refused(2, ref2)
        self.refused_programs += 1
        shadow_ref2 = await self.fd.rd(shadow_addr("LC_STATE"))

        # Bit 2 with RMA_CHIPLET matched: lands.
        self._leg_b_code("b2.chp", await self._match(CH_CHIPLET, "b2.chp"), CODE_MATCH)
        own2 = await self._program(_LC_BIT2)
        shadow_own2 = await self.fd.rd(shadow_addr("LC_STATE"))
        sip_end2 = await self._mismatch(CH_SIP, "b2.sip_end")
        chp_end2 = await self._mismatch(CH_CHIPLET, "b2.chp_end")
        otp2 = otp1 | (1 << _LC_CHP_BIT)
        if own2["bit"] == 1:
            self._golden_with(own2["word"])
        await self.pulse_rst_ni()
        sense2 = await self.fd.rd(shadow_addr("LC_STATE"))
        r2 = r1 | (1 << _LC_CHP_BIT)
        exp2 = _lc_word(r2)
        own2_ok = (
            own2["cmd"] >= 1
            and own2["busy"] == 0
            and own2["done"] == 1
            and own2["word"] == otp2
            and shadow_own2 == sense1
            and sense2 == exp2
            and sip_end2 == CODE_MISMATCH
            and chp_end2 == CODE_MISMATCH
        )
        ref2_graded = self._grade(
            "PROG-LC",
            chp_held != CODE_MATCH
            and go2
            and ref2["cmd"] == 0
            and ref2["cmd_all"] == 0
            and ref2["word"] == otp1
            and shadow_ref2 == sense1
            and own2_ok,
            bit=2,
            match="other_only",
            role="control",
            shim_cmd=ref2["cmd"],
            shim_cmd_all=ref2["cmd_all"],
            w_cycles=self.w,
            lc_otp_word=f"0x{ref2['word']:08x}",
            landed=ref2["bit"],
            busy=ref2["busy"],
            done=ref2["done"],
            req_err=ref2["req_err"],
            chp_code=f"0x{chp_held:02x}",
            shadow_pre=f"0x{sense1 & LC_FIELD_MASK:02x}",
            shadow_after_sense="na",
            exp_after_sense="na",
            state_after_sense="na",
            ctl_own_landed=int(own2_ok),
            go_codes=",".join(self.leg_b_codes),
        )
        own2_graded = self._grade(
            "PROG-LC",
            own2_ok,
            bit=2,
            match="own",
            role="new",
            shim_cmd=int(own2["cmd"] >= 1),
            w_cycles=self.w,
            lc_otp_word=f"0x{own2['word']:08x}",
            landed=own2["bit"],
            shadow_pre=f"0x{shadow_own2 & LC_FIELD_MASK:02x}",
            shadow_after_sense=f"0x{sense2:08x}",
            exp_after_sense=f"0x{exp2:08x}",
            state_after_sense=lc_state_class(r2),
            sip_end=f"0x{sip_end2:02x}" if sip_end2 is not None else "none",
            chp_end=f"0x{chp_end2:02x}" if chp_end2 is not None else "none",
            go_codes=",".join(self.leg_b_codes),
        )
        self._grade_secdis(secdis, otp1, own2_ok)
        # The bit-2 control and the own-channel program are graded above; the
        # label releases the bit-2 own-landed x_lc_prog_gate cell.
        if ref2_graded and own2_graded:
            await self._label(TR_PASS_PROG_LC)
