# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An unsupported SHAKE or cSHAKE strength raises kmac_err and does not start, and the engine hashes after err_processed.

Contract (``vendor/lowRISC/opentitan/overlay/regs/kmac/regs/gen/adoc/kmac.adoc``):
``CFG_SHADOWED.kstrength`` (lines 177-181): with mode SHAKE or cSHAKE only the
strengths 128 and 256 are legal, and another strength gives an error when
hashing starts. ``CFG_SHADOWED.en_unsupported_modestrength`` (lines 112-118):
with the bit clear KMAC does not propagate ``CMD.start`` to the SHA3 engine;
with the bit set it moves forward. ``CMD.err_processed`` (lines 195-197) lets
the state machine return to its reset state. ``ERR_CODE`` (lines 343-345) is 0
at reset; "Bits 31:24 contain the error code ... and bits 23:0 contain additional
debug information." (line 344). The code values come from
``vendor/lowRISC/opentitan/upstream/hw/ip/kmac/doc/theory_of_operation.md``:
"0x06 | UnexpectedModeStrength | SHA3 mode and Keccak Strength combination is not
expected." (line 726) and "The KMAC HWIP assumes the combinations of two to be
**SHA3-224**, **SHA3-256**, **SHA3-384**, **SHA3-512**, **SHAKE-128**,
**SHAKE-256**, **cSHAKE-128**, and **cSHAKE-256**. If the combination of the
`mode` and `kstrength` does not fall into above, the module reports the
`UnexpectedModeStrength` error." (lines 784-785). No text gives bits 23:0 a
value, so they are masked. Mode and command codes come from
``vendor/lowRISC/opentitan/upstream/hw/ip/kmac/data/kmac.hjson``.

The cells are the 20 of mode {SHAKE, cSHAKE} x strength {128, 224, 256, 384, 512} x
``en_unsupported_modestrength`` {0, 1}, with ``kmac_en`` = 0 in EDN entropy
mode, plus SHA3 strength 128 with ``en_unsupported_modestrength`` = 0 (not in
the list of lines 784-785), plus mode 2'b01 with a drawn strength and
``en_unsupported_modestrength`` = 0. For the SHA3-128 cell
``vendor/lowRISC/opentitan/upstream/hw/ip/kmac/doc/theory_of_operation.md``:787
says "However, the KMAC HWIP proceeds the hashing operation as other combinations
does not cause any malfunctions inside the IP.", and the TT RDL text of
``en_unsupported_modestrength``
(``vendor/lowRISC/opentitan/overlay/regs/kmac/regs/kmac.rdl``:212-218, kmac.adoc
lines 112-118) says "If not set, KMAC won't propagate the SW command (CmdStart)
to the rest of the blocks (AppIntf, KMAC Core, SHA3)." The TT RDL text rules for the SEP build, so the cell is graded
as blocked. Mode 2'b01 is no listed mode: ``kmac.hjson`` lines 442-452
give the mode codes 0 (SHA3), 2 (SHAKE) and 3 (cSHAKE) only, so no pair with
mode 2'b01 is in the list of lines 784-785 and the same blocked outcome with
code 0x06 applies. The 8 supported cells and SHA3-256 are controls and
are not graded here. Each blocked start is followed by ``CMD.err_processed``, a
write-one clear of ``kmac_err`` and a legal SHA3-256 hash of a drawn message.

Checkers:
  CHK-KMAC-UNSUP     en bit 0, unsupported strength: after CMD.start kmac_err=1,
                     sha3_idle=1, sha3_absorb=0 and kmac_done=0;
                     STATUS still idle and not absorbing after a hold of t_clean.
                     kmac_err and ERR_CODE read 0 after the CFG_SHADOWED
                     writes and before the start, and the
                     CFG_SHADOWED readback holds the written mode, kstrength
                     and en bit. INTR_ENABLE.kmac_err reads its reset value 0
                     (kmac.adoc line 67) before the start, and vector bit 22 (KMAC
                     error, source 23, ``hw/sys/sep/doc/interrupts.adoc`` lines
                     145-147) is high on no clock from the ``CMD.start`` write to
                     the end of the hold: the enable is 0, so the raised kmac_err
                     raises no interrupt (kmac.adoc line 67: "Enable interrupt
                     when INTR_STATE.kmac_err is set"). The kmac_err read of 1 in
                     the same line is the positive probe. Control
                     CTRL-KMAC-UNSUP-LINE, in the mode 2'b01 cell with
                     ``en_unsupported_modestrength`` = 1: with
                     ``INTR_ENABLE.kmac_err`` written and read 1 before
                     ``CMD.start``, kmac_err reads 1 and the same watcher of
                     vector bit 22 sees a rise within the kmac_err bound after
                     the start; a watcher bound to a dead or wrong bit fails it.
                     The SHA3-128
                     and mode 2'b01 cells are graded the same way.
  CHK-KMAC-ERRCODE   en bit 0, every unsupported cell (SHAKE/cSHAKE 224, 384,
                     512, SHA3-128 and mode 2'b01): ERR_CODE[31:24] = 0x06 on the
                     read after kmac_err sets and again after the hold, with
                     kmac_err still set. The control is the 0 read before the start
                     (CHK-KMAC-UNSUP ``pre_code``, reset value at line 343).
  CHK-KMAC-UNSUP-EN  en bit 1, unsupported strength: STATUS.sha3_absorb=1 after
                     CMD.start, and on the reads after absorb kmac_err=1 and
                     ERR_CODE[31:24] = 0x06. The error text (lines 784-785)
                     names no condition on the en bit, and kmac.adoc lines
                     180-181 say another SHAKE or cSHAKE strength "will result
                     error when hashing starts". The control is the 0 read of
                     kmac_err and ERR_CODE before the start. The mode 2'b01
                     cell with en bit 1 is graded the same way, with its
                     CFG_SHADOWED readback, after the owner window closes
                     (kmac.adoc lines 114-115: "SW may set this field for KMAC
                     to move forward with unsupported Keccak Mode and Strength
                     configurations").
  CHK-KMAC-ERRPROC   after err_processed and the W1C: kmac_err=0, sha3_idle=1;
                     the next SHA3-256 digest equals the golden and kmac_err
                     still reads 0. The check shows that the engine is usable
                     after the recovery sequence, not that err_processed was
                     needed: the blocked start left STATUS idle, and no text
                     states that a start before err_processed is refused.
                     ``OBS-KMAC-ERRPROC-DONE`` logs ``INTR_STATE.kmac_done`` on
                     the read after err_processed and the W1C of kmac_err (which
                     writes bit 2 only).
                     ``vendor/lowRISC/opentitan/upstream/hw/ip/kmac/doc/
                     programmers_guide.md``:202 says "If the error occurred while
                     the KMAC HW IP was being used from SW ..., the `kmac_done`
                     IRQ is raised when the KMAC HW IP is ready again."; the TT
                     RDL text of ``CMD.err_processed`` and
                     ``en_unsupported_modestrength`` does not say whether a start
                     that is not propagated leaves a state machine in its error
                     state. The DUT reads 0 there, and that gap is open, so the
                     bit is logged, not graded.
  CHK-KMAC-MODE01-DONE  mode 2'b01, en bit 1, after the message and
                     ``CMD.process``: ``INTR_STATE.kmac_done`` reads 0 after the
                     start and reads 1 within ``_OUTER_CLK`` clocks of the
                     process write. The poll waits on ``kmac_done`` alone, since
                     ``kmac_err`` is already set from the start.
                     ``vendor/lowRISC/opentitan/upstream/hw/ip/kmac/doc/theory_of_operation.md``:787
                     "the KMAC HWIP proceeds the hashing operation as other
                     combinations does not cause any malfunctions inside the IP."

Error-code legs. Each starts with a KMAC reset, reads ``INTR_STATE.kmac_err`` and
``ERR_CODE`` (both must read 0), applies one trigger, polls ``kmac_err`` within
the kmac_err bound from the trigger write and reads ``ERR_CODE``. Bits 23:0 are masked and logged. Each
leg ends with the recovery of CHK-KMAC-ERRPROC. Codes from the "Error Report"
table of theory_of_operation.md (lines 719-730):
  CHK-KMAC-ERR-02    SHA3-256 configuration at idle, one 32-bit ``MSG_FIFO``
                     write with no ``CMD.start``: kmac_err 1, code 0x02
                     ("MsgFifo is updated while not being in the Message Feed
                     state", line 722). The AXI response of the write is logged
                     in the line, not graded: no text states it.
  CHK-KMAC-ERR-05    a double write of ``CFG_SHADOWED`` with ``entropy_mode`` =
                     ``idle_mode`` and ``entropy_ready`` = 1 (SHA3-256,
                     ``kmac_en`` 0, ``sideload`` 0): kmac_err 1, code 0x05
                     ("When SW sets `entropy_ready`, the `entropy_mode` is
                     neither SW nor EDN", line 725; ``idle_mode`` kmac.hjson
                     lines 510-511). Before its recovery the leg writes
                     ``CFG_SHADOWED`` with ``entropy_ready`` 0
                     (programmers_guide.md lines 186-192).
  CHK-KMAC-ERR-07    keyed run: ``KEY_LEN`` 256, a drawn software key in
                     ``KEY_SHARE0`` (``KEY_SHARE1`` 0), ``PREFIX`` =
                     encode_string("") || encode_string("") instead of
                     encode_string("KMAC") || encode_string(S), read back
                     word for word, cSHAKE-256 with
                     ``kmac_en`` 1, then ``CMD.start``: kmac_err 1, code 0x07
                     (line 727). The error "does not block the hashing
                     operation" (lines 790-796), so the same line also requires
                     that one message word and right_encode(256), ``CMD.process``
                     and ``CMD.done`` reach squeeze and then idle within the
                     outer limit. The digest is not graded.
  CHK-KMAC-ERR-08    SHA3-256 configuration at idle, ``CMD`` = process with no
                     ``CMD.start``: kmac_err 1, code 0x08 (SwCmdSequence, line
                     728) or 0x80 (Sha3Control, "along with SwCmdSequence ... Can
                     be ignored", line 730).

Controls and logged values: ``CTRL-KMAC-UNSUP`` per supported cell (no
kmac_err, absorb reached; its start time sets t_clean). ``CTRL-KMAC-UNSUP-SHA3``
(SHA3-256 with the en bit 0 reaches absorb with no kmac_err; its start time
joins t_clean before the SHA3-128 cell). ``INFO-KMAC-MODE01`` logs the end state of the
mode 2'b01 run with ``en_unsupported_modestrength`` = 1 after ``kmac_done``:
``kmac_err``, ``ERR_CODE``, ``STATUS`` and four ``STATE`` words. Mode 2'b01 is a
reserved value, so no text gives its digest (theory_of_operation.md:788 "The SW
may get the incorrect digest value."), and no text states the other values.

Time bounds: t_clean is the longest clean start time of the supported group,
measured from the ``CMD.start`` write to the read that shows absorb. The
kmac_err wait and the enabled-group absorb wait are ``_ERR_BOUND_MULT`` x
t_clean. The hash waits of the recovery use the outer limit ``_OUTER_CLK`` and
log the measured clocks.

Coverage window: steps 5-7 run inside the owner window, which each cell opens
after its KMAC reset and closes at the next cell. The owned bins see their DUT
event (the kmac_err rise, the interrupt line, absorb, done) before the leaf
reads and grades the outcome, so the sampler holds each legal outcome as
pending and samples it only when the pass label ``kmac_unsup_pass`` rises to
the check that grades it: 1 after CHK-KMAC-UNSUP and CHK-KMAC-ERRCODE of the
blocked cell pass, 2 after CHK-KMAC-ERRPROC of its recovery passes, 3 after
CHK-KMAC-UNSUP-EN of the enabled cell passes, 4 after the CHK-KMAC-ERR-xx of
an error-code leg passes (``cp_kmac_err_code_class`` samples the error code of
that leg). The window close drops an
outcome no label released; illegal outcomes sample at once. The window closes
on the first FAIL and stays closed for the rest of the run.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense
+esrc_noise_force``. RAND-REP: the seed draws the three cell orders, the
recovery messages and the mode 2'b01 strength and message, then the
``MSG_FIFO`` word of CHK-KMAC-ERR-02, the key words of CHK-KMAC-ERR-07 and the
four recovery messages of the error-code legs; the other 21 cells and the four
error-code legs are the same on every seed. The mode 2'b01 cell runs first in the blocked group. The SHA3 control and the SHA3-128 cell run after
the blocked group. The error-code legs run last, in the order 0x02, 0x05,
0x07, 0x08.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_kmac_unsup_pass
from env.sep_kmac_golden import encode_string, right_encode, sha3
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import KMAC
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_kmac_seq import (
    KMAC_CFG_SHADOWED,
    KMAC_CMD,
    KMAC_CMD_DONE,
    KMAC_CMD_PROCESS,
    KMAC_CMD_START,
    KMAC_ERR_CODE,
    KMAC_INTR_STATE,
    KMAC_KEY_LEN,
    KMAC_KEY_SHARE0,
    KMAC_KEY_SHARE1,
    KMAC_KEY_WORDS,
    KMAC_KEYED_OUT_BITS,
    KMAC_KEYLEN,
    KMAC_MODE,
    KMAC_MSG_FIFO,
    KMAC_PREFIX,
    KMAC_STATUS,
    KMAC_STRENGTH,
    SepKmac,
    _hjson_enum,
    build_kmac_cfg,
)

TEST = "sep_kmac_unsupported_cfg_inject_test"

_IDLE = KMAC.field_mask("STATUS", "sha3_idle")
_ABSORB = KMAC.field_mask("STATUS", "sha3_absorb")
_SQUEEZE = KMAC.field_mask("STATUS", "sha3_squeeze")
_STAGE_MASK = _IDLE | _ABSORB | _SQUEEZE
_DONE = KMAC.field_mask("INTR_STATE", "kmac_done")
_ERR = KMAC.field_mask("INTR_STATE", "kmac_err")
_KMAC_INTR_ENABLE = KMAC.addr("INTR_ENABLE")
_ERR_EN = KMAC.field_mask("INTR_ENABLE", "kmac_err")
# hw/sys/sep/doc/interrupts.adoc lines 145-147: KMAC error is source 23, vector bit 22.
_VEC_KMAC_ERR = 22
_INTR_MASK = KMAC.mask32("INTR_STATE")
_ERR_CODE_MASK = KMAC.field_mask("ERR_CODE", "err_code")
_CMD_ERR_PROCESSED = KMAC.field_mask("CMD", "err_processed")
_EN_UNSUP_LSB = KMAC.field_lsb("CFG_SHADOWED", "en_unsupported_modestrength")
# The cell fields of CFG_SHADOWED: mode, kstrength, en_unsupported_modestrength.
_CFG_CELL_MASK = (
    KMAC.field_mask("CFG_SHADOWED", "mode")
    | KMAC.field_mask("CFG_SHADOWED", "kstrength")
    | KMAC.field_mask("CFG_SHADOWED", "en_unsupported_modestrength")
)


# cSHAKE PREFIX of the open helper: empty function name and empty
# customization string, encode_string("") || encode_string("").
_CSHAKE_EMPTY_PREFIX = encode_string(b"") + encode_string(b"")
# PREFIX_0.. read back after that write: little-endian words, unused words 0.
_PREFIX_IMAGE = _CSHAKE_EMPTY_PREFIX.ljust(4 * len(KMAC_PREFIX), b"\x00")
_CSHAKE_EMPTY_PREFIX_RD = ":".join(
    f"{int.from_bytes(_PREFIX_IMAGE[i : i + 4], 'little'):08x}"
    for i in range(0, len(_PREFIX_IMAGE), 4)
)

_XOF_MODES = ("shake", "cshake")
# kmac.adoc CFG_SHADOWED.kstrength (lines 177-181): only 128 and 256 are legal
# for SHAKE and cSHAKE.
_LEGAL_STRENGTHS = (128, 256)
_UNSUP_STRENGTHS = (224, 384, 512)
_SUPPORTED = tuple((m, s, e) for m in _XOF_MODES for s in _LEGAL_STRENGTHS for e in (0, 1))
_BLOCKED = tuple((m, s) for m in _XOF_MODES for s in _UNSUP_STRENGTHS)
_MSG_MAX_BYTES = 100
_RECOVER_STRENGTH = 256
# theory_of_operation.md:784-785: SHA3-128 is not a listed combination.
_SHA3_UNSUP = ("sha3", 128)
_SHA3_CTRL = ("sha3", 256)
# theory_of_operation.md:726 UnexpectedModeStrength; kmac.adoc:344 code in bits 31:24.
EXP_ERR_UNEXPECTED_MODE_STRENGTH = 0x06
_ERR_CODE_LSB = 24
_RECOVER_DIGEST_WORDS = _RECOVER_STRENGTH // 32
# kmac.hjson:442-452: the mode enum has the codes 0, 2 and 3 only; code 1 is
# no listed mode, so no mode/strength pair with it is supported
# (theory_of_operation.md:784-785). No generated name exists for it.
KMAC_MODE_RSVD = 1
_MODE_RSVD = "rsvd1"
_MODE_CODE = {**KMAC_MODE, _MODE_RSVD: KMAC_MODE_RSVD}
_DRAW_STRENGTHS = tuple(KMAC_STRENGTH)

# theory_of_operation.md lines 722, 725, 727, 728 and 730: the codes of the
# error-code legs, and the Sha3Control companion of SwCmdSequence.
EXP_ERR_SW_PUSHED_MSG_FIFO = 0x02
EXP_ERR_INCORRECT_ENTROPY_MODE = 0x05
EXP_ERR_INCORRECT_FUNCTION_NAME = 0x07
EXP_ERR_SW_CMD_SEQUENCE = 0x08
EXP_ERR_SHA3_CONTROL = 0x80
# Leg name -> the codes CHK-KMAC-ERR-<name> accepts, in leg order.
_ERR_EXPECTED = {
    "02": (EXP_ERR_SW_PUSHED_MSG_FIFO,),
    "05": (EXP_ERR_INCORRECT_ENTROPY_MODE,),
    "07": (EXP_ERR_INCORRECT_FUNCTION_NAME,),
    "08": (EXP_ERR_SW_CMD_SEQUENCE, EXP_ERR_SHA3_CONTROL),
}
_ERR_LEGS = tuple(_ERR_EXPECTED)
_ENTROPY_MODE = KMAC.field_mask("CFG_SHADOWED", "entropy_mode")
_ENTROPY_MODE_LSB = KMAC.field_lsb("CFG_SHADOWED", "entropy_mode")
_ENTROPY_READY = KMAC.field_mask("CFG_SHADOWED", "entropy_ready")
_IDLE_MODE = _hjson_enum("CFG_SHADOWED", "entropy_mode", ("idle_mode",))["idle_mode"]

# Pass label values of the owned bins (``set_kmac_unsup_pass``).
PASS_BLOCKED, PASS_RECOVER, PASS_ENABLED, PASS_ERRCODE = 1, 2, 3, 4
# clk_i edges the label stays high, so the sampler sees its rise while the
# owner window is open.
_PASS_HOLD_CLK = 2

# Bound multiples and the outer limit of the clean-time measurements.
_ERR_BOUND_MULT = 8
_OUTER_CLK = 20_000
_RESET_EDGE_CLK = 200


@dataclass(frozen=True)
class Plan:
    supported: tuple[tuple[str, int, int], ...]
    blocked: tuple[tuple[str, int], ...]
    enabled: tuple[tuple[str, int], ...]
    messages: tuple[bytes, ...]
    sha3_msg: bytes
    rsvd_strength: int
    rsvd_msg: bytes
    err02_word: int
    err07_key: tuple[int, ...]
    err_msgs: tuple[bytes, ...]  # recovery message of each error-code leg


def _draw_message(rng: SepSeededRng, nbytes: int) -> bytes:
    """``nbytes`` of test data whose 32-bit words differ from each other and from 0."""
    words: list[int] = []
    while len(words) * 4 < nbytes:
        w = rng.getrandbits(32)
        if w and w not in words:
            words.append(w)
    return b"".join(w.to_bytes(4, "little") for w in words)[:nbytes]


def draw_plan(seed: int) -> Plan:
    """The whole plan of one seed. Pure: no simulator access."""
    rng = SepSeededRng(seed)
    supported = list(_SUPPORTED)
    rng.shuffle(supported)
    blocked = list(_BLOCKED)
    rng.shuffle(blocked)
    enabled = list(_BLOCKED)
    rng.shuffle(enabled)
    messages = tuple(_draw_message(rng, rng.randrange(0, _MSG_MAX_BYTES + 1)) for _ in blocked)
    sha3_msg = _draw_message(rng, rng.randrange(0, _MSG_MAX_BYTES + 1))
    rsvd_strength = rng.choice(_DRAW_STRENGTHS)
    rsvd_msg = _draw_message(rng, rng.randrange(0, _MSG_MAX_BYTES + 1))
    # Drawn after the draws above, so their values for a seed stay as they are.
    err02_word = rng.randrange(1, 1 << 32)
    err07_key = tuple(rng.randrange(1, 1 << 32) for _ in range(KMAC_KEY_WORDS))
    err_msgs = tuple(_draw_message(rng, rng.randrange(0, _MSG_MAX_BYTES + 1)) for _ in _ERR_LEGS)
    return Plan(
        tuple(supported),
        tuple(blocked),
        tuple(enabled),
        messages,
        sha3_msg,
        rsvd_strength,
        rsvd_msg,
        err02_word,
        err07_key,
        err_msgs,
    )


def _cfg_word(mode: str, strength: int, en_unsup: int) -> int:
    """CFG_SHADOWED: kmac_en 0, sideload 0, EDN entropy mode, entropy_ready 1."""
    return build_kmac_cfg(
        mode=_MODE_CODE[mode], kstrength=KMAC_STRENGTH[strength], kmac_en=False, sideload=False
    ) | (int(en_unsup) << _EN_UNSUP_LSB)


def _bits(v: int, m: int) -> int:
    return int(bool(v & m))


def _code(v: int) -> int:
    """ERR_CODE[31:24], the error code (kmac.adoc:344)."""
    return (v >> _ERR_CODE_LSB) & 0xFF


@pyuvm.test()
class sep_kmac_unsupported_cfg_inject_test(sep_base_test):
    """Unsupported SHAKE/cSHAKE strengths raise kmac_err and stay idle; err_processed recovers."""

    required_evidence = (
        "CHK-KMAC-UNSUP",
        "CHK-KMAC-UNSUP-EN",
        "CHK-KMAC-ERRPROC",
        "CHK-KMAC-ERRCODE",
        "CHK-KMAC-MODE01-DONE",
        "CHK-KMAC-ERR-02",
        "CHK-KMAC-ERR-05",
        "CHK-KMAC-ERR-07",
        "CHK-KMAC-ERR-08",
    )

    # --- grading and the coverage window -------------------------------------
    def _open_window(self) -> None:
        """Open the owner window while the run is graded and no check has failed."""
        if self._graded and not self._shut:
            open_graded_window(TEST)

    def _grade(self, name: str, ok: bool, **fields) -> bool:
        """``chk.ok``; on FAIL the window closes first and stays closed."""
        if not ok:
            self._shut = True
            close_graded_window()
        return self.chk.ok(name, ok, **fields)

    def _ctrl(self, name: str, ok: bool, **fields) -> bool:
        """``chk.ctrl``; an absent control closes the window like a FAIL."""
        if not ok:
            self._shut = True
            close_graded_window()
        return self.chk.ctrl(name, ok, **fields)

    async def _passed(self, check: int) -> None:
        """Write the pass label of ``check`` while the window is open, then 0."""
        if not self._graded or self._shut:
            return
        await RisingEdge(cocotb.top.clk_i)
        set_kmac_unsup_pass(check, self.logger)
        await ClockCycles(cocotb.top.clk_i, _PASS_HOLD_CLK)
        set_kmac_unsup_pass(0, self.logger)
        await RisingEdge(cocotb.top.clk_i)

    # --- clocks and register access -----------------------------------------
    def _now_clk(self) -> int:
        return int(get_sim_time("ps")) // self._clk_ps

    async def _rd(self, addr: int) -> int:
        return await self.kmac._rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.kmac._wr(addr, data)

    async def _write_cfg(self, word: int) -> None:
        await self._wr(KMAC_CFG_SHADOWED, word)
        await self._wr(KMAC_CFG_SHADOWED, word)

    async def _poll(self, addr: int, mask: int, t0: int, bound: int) -> tuple[bool, int, int]:
        """Read ``addr`` until a bit of ``mask`` is set or ``bound`` clocks pass from ``t0``.

        Returns (seen, last value, clocks from ``t0`` to the read that showed it).
        """
        value = 0
        while True:
            value = await self._rd(addr)
            elapsed = self._now_clk() - t0
            if value & mask:
                return True, value, elapsed
            if elapsed > bound:
                return False, value, elapsed
            await ClockCycles(cocotb.top.clk_i, 4)

    async def _wait_probe(self, sig, level: int, bound: int) -> None:
        for _ in range(bound):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if self.rd_known(sig) == level:
                return
        raise AssertionError(f"{sig._name} did not read {level} within {bound} clocks")

    async def _reset_kmac(self) -> None:
        """One KMAC reset: bit 4 of SW_RESET_N low, then high, then idle."""
        probe = cocotb.top.kmac_gated_rst_n_probe_o
        await self.swrst.park("kmac")
        await self._wait_probe(probe, 0, _RESET_EDGE_CLK)
        await self.swrst.release("kmac")
        await self._wait_probe(probe, 1, _RESET_EDGE_CLK)
        await RisingEdge(cocotb.top.clk_i)
        ok, status, _ = await self._poll(KMAC_STATUS, _IDLE, self._now_clk(), _OUTER_CLK)
        if not ok:
            raise AssertionError(f"KMAC not idle after reset (STATUS=0x{status:08x})")

    async def _arm_reset(self) -> tuple[int, int]:
        """Reset with the window closed, reopen it, and return INTR_STATE and ERR_CODE."""
        close_graded_window()
        await self._reset_kmac()
        self._open_window()
        return await self._rd(KMAC_INTR_STATE), await self._rd(KMAC_ERR_CODE)

    async def _arm_cell(self, mode: str, strength: int, en_unsup: int) -> tuple[int, int, int]:
        """Reset, write PREFIX (cSHAKE) and CFG_SHADOWED twice.

        Returns INTR_STATE and ERR_CODE read after the writes and before the
        start, and the CFG_SHADOWED readback.
        """
        await self._arm_reset()
        if mode == "cshake":
            await self.kmac._write_prefix(_CSHAKE_EMPTY_PREFIX)
        await self._write_cfg(_cfg_word(mode, strength, en_unsup))
        cfg_rb = await self._rd(KMAC_CFG_SHADOWED)
        return await self._rd(KMAC_INTR_STATE), await self._rd(KMAC_ERR_CODE), cfg_rb

    # --- scenario -------------------------------------------------------------
    async def run_scenario(self) -> None:
        self._clk_ps = int(round(self.cfg.sys_clk_period_ns * 1000))
        self._graded = False
        self._shut = False
        # Step 1: OTBN, AES, HMAC and ABR held in reset; KMAC and TRNG released.
        await self.bring_up_no_cpu(park=("otbn", "aes", "hmac", "abr"))
        await self.bring_up_entropy(strict=True, score_km=False)
        self.start_fifo_drain()
        assert await self.wait_genbits(), "CSRNG CTR_DRBG never produced genbits"
        baseline = await self.swrst.read_back()
        self.logger.info("INFO-BASELINE SW_RESET_N=0x%08x", baseline)

        seed = self.random_seed()
        self.kmac = SepKmac(self)
        self.chk = SepChkLog(self, TEST, seed)
        self.vec = SepBitWatch(
            cocotb.top.sep_internal_interrupts_probe_o, {"kmac_err": _VEC_KMAC_ERR}
        ).start()
        plan = draw_plan(seed)
        self.logger.info(
            "INFO-PLAN seed=%d supported=%s blocked=%s enabled=%s msg_len=%s rsvd_kstrength=%d "
            "rsvd_len=%d",
            seed,
            ",".join(f"{m}{s}/e{e}" for m, s, e in plan.supported),
            ",".join(f"{m}{s}" for m, s in plan.blocked),
            ",".join(f"{m}{s}" for m, s in plan.enabled),
            ",".join(str(len(b)) for b in plan.messages),
            plan.rsvd_strength,
            len(plan.rsvd_msg),
        )

        t_clean = await self._supported_group(seed, plan)
        # Steps 5-7 inside the owner window.
        self._graded = True
        blocked_absorb = await self._blocked_group(seed, plan, t_clean)
        await self._sha3_cell(seed, plan, t_clean)
        await self._enabled_group(plan, t_clean, blocked_absorb)
        await self._rsvd_enabled_cell(plan, t_clean)
        await self._err_code_legs(seed, plan, t_clean)

        self._graded = False
        close_graded_window()
        await self.vec.stop()
        await self.stop_fifo_drain()
        assert self.drbg_sb.report()
        self.chk.finish()

    async def _supported_group(self, seed: int, plan: Plan) -> int:
        """Steps 3-4: the 8 legal cells reach absorb with no kmac_err; t_clean."""
        starts: list[int] = []
        for mode, strength, en in plan.supported:
            await self._arm_cell(mode, strength, en)
            t0 = self._now_clk()
            await self._wr(KMAC_CMD, KMAC_CMD_START)
            seen, status, clk = await self._poll(KMAC_STATUS, _ABSORB, t0, _OUTER_CLK)
            intr = await self._rd(KMAC_INTR_STATE)
            err = _bits(intr, _ERR)
            ok = seen and err == 0
            self._ctrl(
                "KMAC-UNSUP",
                ok,
                seed=seed,
                mode=mode,
                kstrength=strength,
                en_unsup=en,
                err=err,
                absorb=_bits(status, _ABSORB),
                start_clk=clk,
                bound=_OUTER_CLK,
            )
            if ok:
                starts.append(clk)
        # With no clean start the controls above already logged CTRL-MISSING and
        # fail the leaf; the outer limit then stands in for t_clean.
        t_clean = max(starts) if starts else _OUTER_CLK
        self.logger.info(
            "INFO-T-CLEAN seed=%d t_clean=%d starts=%s", seed, t_clean, ",".join(map(str, starts))
        )
        return t_clean

    async def _blocked_group(self, seed: int, plan: Plan, t_clean: int) -> dict:
        """Steps 5-6: the mode 2'b01 cell, then each unsupported cell with en bit 0.

        Every cell is followed by its recovery.
        """
        bound = _ERR_BOUND_MULT * t_clean
        absorb_of: dict[tuple[str, int], int] = {}
        await self._blocked_cell(
            seed, _MODE_RSVD, plan.rsvd_strength, plan.rsvd_msg, bound, t_clean
        )
        for (mode, strength), msg in zip(plan.blocked, plan.messages):
            absorb_of[(mode, strength)] = await self._blocked_cell(
                seed, mode, strength, msg, bound, t_clean
            )
        return absorb_of

    async def _sha3_cell(self, seed: int, plan: Plan, t_clean: int) -> None:
        """SHA3-256 control, then SHA3-128 with the en bit 0 graded as a blocked cell."""
        mode, strength = _SHA3_CTRL
        await self._arm_cell(mode, strength, 0)
        t0 = self._now_clk()
        await self._wr(KMAC_CMD, KMAC_CMD_START)
        seen, status, clk = await self._poll(KMAC_STATUS, _ABSORB, t0, _OUTER_CLK)
        err = _bits(await self._rd(KMAC_INTR_STATE), _ERR)
        self._ctrl(
            "KMAC-UNSUP-SHA3",
            seen and err == 0,
            seed=seed,
            mode=mode,
            kstrength=strength,
            en_unsup=0,
            err=err,
            absorb=_bits(status, _ABSORB),
            start_clk=clk,
            bound=_OUTER_CLK,
        )
        hold = max(t_clean, clk) if seen else t_clean
        mode, strength = _SHA3_UNSUP
        await self._blocked_cell(seed, mode, strength, plan.sha3_msg, _ERR_BOUND_MULT * hold, hold)

    async def _blocked_cell(
        self, seed: int, mode: str, strength: int, msg: bytes, bound: int, hold: int
    ) -> int:
        """One unsupported cell with en bit 0, then its recovery. Returns the absorb seen."""
        cell = dict(
            seed=seed, mode=mode, mode_code=_MODE_CODE[mode], kstrength=strength, en_unsup=0
        )
        pre_intr, pre_code, cfg_rb = await self._arm_cell(mode, strength, 0)
        cfg_exp = _cfg_word(mode, strength, 0) & _CFG_CELL_MASK
        err_en = _bits(await self._rd(_KMAC_INTR_ENABLE), _ERR_EN)
        mark = self.vec.mark()
        t0 = self._now_clk()
        await self._wr(KMAC_CMD, KMAC_CMD_START)
        seen, intr, err_clk = await self._poll(KMAC_INTR_STATE, _ERR, t0, bound)
        if not seen:
            status = await self._rd(KMAC_STATUS)
            self._grade(
                "KMAC-UNSUP",
                False,
                **cell,
                reason="timeout",
                bound=bound,
                cfg=f"0x{cfg_rb & _CFG_CELL_MASK:08x}",
                cfg_exp=f"0x{cfg_exp:08x}",
                err=0,
                absorb=_bits(status, _ABSORB),
                idle=_bits(status, _IDLE),
            )
            return _bits(status, _ABSORB)
        status1 = await self._rd(KMAC_STATUS)
        intr1 = await self._rd(KMAC_INTR_STATE)
        code1 = await self._rd(KMAC_ERR_CODE) & _ERR_CODE_MASK
        h0 = self._now_clk()
        await ClockCycles(cocotb.top.clk_i, hold)
        status2 = await self._rd(KMAC_STATUS)
        code2 = await self._rd(KMAC_ERR_CODE) & _ERR_CODE_MASK
        intr2 = await self._rd(KMAC_INTR_STATE)
        hold_clk = self._now_clk() - h0
        line_high = self.vec.high_clocks_since(mark, "kmac_err")
        absorb = _bits(status1, _ABSORB) | _bits(status2, _ABSORB)
        ok = (
            (cfg_rb & _CFG_CELL_MASK) == cfg_exp
            and (pre_intr & _ERR) == 0
            and (pre_code & _ERR_CODE_MASK) == 0
            and _bits(intr1, _ERR) == 1
            and _bits(status1, _IDLE) == 1
            and _bits(status2, _IDLE) == 1
            and absorb == 0
            and _bits(intr1, _DONE) == 0
            and err_en == 0
            and line_high == 0
        )
        unsup_ok = self._grade(
            "KMAC-UNSUP",
            ok,
            **cell,
            cfg=f"0x{cfg_rb & _CFG_CELL_MASK:08x}",
            cfg_exp=f"0x{cfg_exp:08x}",
            pre_err=_bits(pre_intr, _ERR),
            pre_code=f"0x{pre_code & _ERR_CODE_MASK:x}",
            err=_bits(intr1, _ERR),
            absorb=absorb,
            idle=_bits(status1, _IDLE) & _bits(status2, _IDLE),
            done=_bits(intr1, _DONE),
            err_clk=err_clk,
            hold_clk=hold_clk,
            err_en=err_en,
            vec22_high_clk=line_high,
            expected_vec22_high_clk=0,
            status=f"0x{status1 & _STAGE_MASK:x}/0x{status2 & _STAGE_MASK:x}",
            intr_rsvd=f"0x{intr1 & ~_INTR_MASK & 0xFFFF_FFFF:x}",
        )
        exp = EXP_ERR_UNEXPECTED_MODE_STRENGTH
        code_ok = self._grade(
            "KMAC-ERRCODE",
            (pre_code & _ERR_CODE_MASK) == 0
            and _code(code1) == exp
            and _code(code2) == exp
            and _bits(intr2, _ERR) == 1,
            **cell,
            pre_code=f"0x{pre_code & _ERR_CODE_MASK:x}",
            code=f"0x{_code(code1):02x}/0x{_code(code2):02x}",
            expected=f"0x{exp:02x}",
            err_after_hold=_bits(intr2, _ERR),
            debug=f"0x{code1 & 0xFF_FFFF:06x}/0x{code2 & 0xFF_FFFF:06x}",
        )
        if unsup_ok and code_ok:
            await self._passed(PASS_BLOCKED)
        await self._recover(seed, mode, strength, msg)
        return absorb

    async def _recover(self, seed: int, mode: str, strength: int, msg: bytes) -> None:
        """Step 6: err_processed, W1C of kmac_err, then a SHA3-256 hash of ``msg``."""
        fields = dict(seed=seed, mode=mode, kstrength=strength, len=len(msg))
        await self._wr(KMAC_CMD, _CMD_ERR_PROCESSED)
        await self._wr(KMAC_INTR_STATE, _ERR)
        intr = await self._rd(KMAC_INTR_STATE)
        status = await self._rd(KMAC_STATUS)
        err_cleared = int(_bits(intr, _ERR) == 0)
        idle = _bits(status, _IDLE)
        # programmers_guide.md:202 states kmac_done for this case; the DUT reads 0 (open).
        self.chk.obs(
            "KMAC-ERRPROC-DONE",
            **fields,
            kmac_done=_bits(intr, _DONE),
            expected_text=1,
            idle=idle,
            intr=f"0x{intr & _INTR_MASK:x}",
        )

        await self._write_cfg(_cfg_word("sha3", _RECOVER_STRENGTH, 0))
        t0 = self._now_clk()
        await self._wr(KMAC_CMD, KMAC_CMD_START)
        seen, status, clk = await self._poll(KMAC_STATUS, _ABSORB, t0, _OUTER_CLK)
        if not seen:
            await self._fail_recover(fields, err_cleared, idle, "timeout_absorb", clk)
            return
        await self.kmac._push_msg_bytes(msg)
        t1 = self._now_clk()
        await self._wr(KMAC_CMD, KMAC_CMD_PROCESS)
        seen, status, sq_clk = await self._poll(KMAC_STATUS, _SQUEEZE, t1, _OUTER_CLK)
        if seen:
            seen, intr, _ = await self._poll(KMAC_INTR_STATE, _DONE, t1, _OUTER_CLK)
        if not seen:
            await self._fail_recover(fields, err_cleared, idle, "timeout_squeeze", sq_clk)
            return
        digest = await self.kmac.read_digest(_RECOVER_DIGEST_WORDS)
        await self._wr(KMAC_CMD, KMAC_CMD_DONE)
        err_after = _bits(await self._rd(KMAC_INTR_STATE), _ERR)
        # FIPS 202 SHA3-256 (kmac.hjson lines 257-258), little-endian STATE words.
        gold = sha3(msg, _RECOVER_STRENGTH)
        golden = [int.from_bytes(gold[i : i + 4], "little") for i in range(0, len(gold), 4)]
        match = digest == golden
        ok = err_cleared == 1 and idle == 1 and match and err_after == 0
        if self._grade(
            "KMAC-ERRPROC",
            ok,
            **fields,
            err_cleared=err_cleared,
            idle=idle,
            digest_eq_golden=int(match),
            err_after=err_after,
            squeeze_clk=sq_clk,
            digest="" if match else ":".join(f"{w:08x}" for w in digest),
            golden="" if match else ":".join(f"{w:08x}" for w in golden),
        ):
            await self._passed(PASS_RECOVER)

    async def _fail_recover(self, fields: dict, err_cleared: int, idle: int, why: str, clk: int):
        self._grade(
            "KMAC-ERRPROC",
            False,
            **fields,
            err_cleared=err_cleared,
            idle=idle,
            reason=why,
            clk=clk,
            bound=_OUTER_CLK,
        )
        await self._reset_kmac()

    async def _enabled_group(self, plan: Plan, t_clean: int, blocked_absorb: dict):
        """Step 7: each unsupported cell with en bit 1 reaches absorb."""
        bound = _ERR_BOUND_MULT * t_clean
        for mode, strength in plan.enabled:
            pre_intr, pre_code, cfg_rb = await self._arm_cell(mode, strength, 1)
            cfg_exp = _cfg_word(mode, strength, 1) & _CFG_CELL_MASK
            t0 = self._now_clk()
            await self._wr(KMAC_CMD, KMAC_CMD_START)
            seen, status, clk = await self._poll(KMAC_STATUS, _ABSORB, t0, bound)
            intr = await self._rd(KMAC_INTR_STATE)
            code = await self._rd(KMAC_ERR_CODE) & _ERR_CODE_MASK
            exp = EXP_ERR_UNEXPECTED_MODE_STRENGTH
            en_ok = self._grade(
                "KMAC-UNSUP-EN",
                seen
                and (cfg_rb & _CFG_CELL_MASK) == cfg_exp
                and (pre_intr & _ERR) == 0
                and (pre_code & _ERR_CODE_MASK) == 0
                and _bits(intr, _ERR) == 1
                and _code(code) == exp,
                mode=mode,
                kstrength=strength,
                en_unsup=1,
                cfg=f"0x{cfg_rb & _CFG_CELL_MASK:08x}",
                cfg_exp=f"0x{cfg_exp:08x}",
                absorb=_bits(status, _ABSORB),
                absorb_clk=clk,
                bound=bound,
                pre_err=_bits(pre_intr, _ERR),
                pre_code=f"0x{pre_code & _ERR_CODE_MASK:x}",
                err=_bits(intr, _ERR),
                code=f"0x{_code(code):02x}",
                expected=f"0x{exp:02x}",
                ctrl_absorb=blocked_absorb.get((mode, strength), "na"),
                **({} if seen else {"reason": "timeout"}),
            )
            if en_ok:
                await self._passed(PASS_ENABLED)
        self._graded = False
        close_graded_window()
        await self._reset_kmac()

    async def _rsvd_enabled_cell(self, plan: Plan, t_clean: int) -> None:
        """Mode 2'b01, drawn strength, en bit 1: CHK-KMAC-UNSUP-EN grades absorb and
        CHK-KMAC-MODE01-DONE grades the completion of the hash; the end state is logged.

        ``INTR_ENABLE.kmac_err`` is set before the start, and CTRL-KMAC-UNSUP-LINE
        requires a rise of vector bit 22. Runs after the owner window closed: no
        FCOV bin owns this cell.
        """
        bound = _ERR_BOUND_MULT * t_clean
        pre_intr, pre_code, cfg_rb = await self._arm_cell(_MODE_RSVD, plan.rsvd_strength, 1)
        cfg_exp = _cfg_word(_MODE_RSVD, plan.rsvd_strength, 1) & _CFG_CELL_MASK
        await self._wr(_KMAC_INTR_ENABLE, _ERR_EN)
        err_en = _bits(await self._rd(_KMAC_INTR_ENABLE), _ERR_EN)
        mark = self.vec.mark()
        t0 = self._now_clk()
        await self._wr(KMAC_CMD, KMAC_CMD_START)
        absorb_seen, status, absorb_clk = await self._poll(KMAC_STATUS, _ABSORB, t0, bound)
        start_intr = await self._rd(KMAC_INTR_STATE)
        start_code = await self._rd(KMAC_ERR_CODE) & _ERR_CODE_MASK
        exp = EXP_ERR_UNEXPECTED_MODE_STRENGTH
        self._grade(
            "KMAC-UNSUP-EN",
            absorb_seen
            and (cfg_rb & _CFG_CELL_MASK) == cfg_exp
            and (pre_intr & _ERR) == 0
            and (pre_code & _ERR_CODE_MASK) == 0
            and _bits(start_intr, _ERR) == 1
            and _code(start_code) == exp,
            mode=_MODE_RSVD,
            mode_code=KMAC_MODE_RSVD,
            kstrength=plan.rsvd_strength,
            en_unsup=1,
            cfg=f"0x{cfg_rb & _CFG_CELL_MASK:08x}",
            cfg_exp=f"0x{cfg_exp:08x}",
            absorb=_bits(status, _ABSORB),
            absorb_clk=absorb_clk,
            bound=bound,
            pre_err=_bits(pre_intr, _ERR),
            pre_code=f"0x{pre_code & _ERR_CODE_MASK:x}",
            err=_bits(start_intr, _ERR),
            code=f"0x{_code(start_code):02x}",
            expected=f"0x{exp:02x}",
            **({} if absorb_seen else {"reason": "timeout"}),
        )
        try:
            rise_clk = await self.vec.wait_rise(mark, bound, "kmac_err")
        except BitWatchTimeout:
            rise_clk = None
        self._ctrl(
            "KMAC-UNSUP-LINE",
            err_en == 1 and _bits(start_intr, _ERR) == 1 and rise_clk is not None,
            mode=_MODE_RSVD,
            err_en=err_en,
            err=_bits(start_intr, _ERR),
            vec22_rise_clk=rise_clk if rise_clk is not None else "none",
            start_clk=mark.clk,
            bound=bound,
        )
        if absorb_seen:
            await self.kmac._push_msg_bytes(plan.rsvd_msg)
        t1 = self._now_clk()
        await self._wr(KMAC_CMD, KMAC_CMD_PROCESS)
        end_seen, _, end_clk = await self._poll(KMAC_INTR_STATE, _DONE, t1, _OUTER_CLK)
        intr = await self._rd(KMAC_INTR_STATE)
        reason = "absorb_timeout" if not absorb_seen else "" if end_seen else "done_timeout"
        self._grade(
            "KMAC-MODE01-DONE",
            absorb_seen and _bits(start_intr, _DONE) == 0 and end_seen and _bits(intr, _DONE) == 1,
            mode_code=KMAC_MODE_RSVD,
            kstrength=plan.rsvd_strength,
            en_unsup=1,
            len=len(plan.rsvd_msg),
            done_after_start=_bits(start_intr, _DONE),
            done=_bits(intr, _DONE),
            expected_done=1,
            done_clk=end_clk,
            bound=_OUTER_CLK,
            **({"reason": reason} if reason else {}),
        )
        code = await self._rd(KMAC_ERR_CODE)
        status = await self._rd(KMAC_STATUS)
        state = await self.kmac.read_digest(4)
        self.chk.info(
            "KMAC-MODE01",
            mode_code=KMAC_MODE_RSVD,
            kstrength=plan.rsvd_strength,
            en_unsup=1,
            len=len(plan.rsvd_msg),
            kmac_err=_bits(intr, _ERR),
            err_code=f"0x{code & _ERR_CODE_MASK:08x}",
            status=f"0x{status & _STAGE_MASK:x}",
            state=":".join(f"{w:08x}" for w in state),
        )
        await self._reset_kmac()

    async def _err_code_legs(self, seed: int, plan: Plan, t_clean: int) -> None:
        """CHK-KMAC-ERR-02, -05, -07 and -08 inside the owner window, each with its recovery."""
        bound = _ERR_BOUND_MULT * t_clean
        self._graded = True
        legs = (self._err02, self._err05, self._err07, self._err08)
        for leg, name, msg in zip(legs, _ERR_LEGS, plan.err_msgs):
            pre_intr, pre_code = await self._arm_reset()
            extra = await leg(plan)
            t0 = self._now_clk()
            seen, intr, err_clk = await self._poll(KMAC_INTR_STATE, _ERR, t0, bound)
            code = await self._rd(KMAC_ERR_CODE) & _ERR_CODE_MASK
            expected = _ERR_EXPECTED[name]
            ok = (
                seen
                and (pre_intr & _ERR) == 0
                and (pre_code & _ERR_CODE_MASK) == 0
                and _bits(intr, _ERR) == 1
                and _code(code) in expected
            )
            if name == "07":
                run_ok, run_fields = await self._err07_finish(plan)
                ok = ok and run_ok and extra["prefix_rd"] == _CSHAKE_EMPTY_PREFIX_RD
                extra = {**extra, **run_fields}
            elif name == "05":
                await self._write_cfg(self._err05_word() & ~_ENTROPY_READY)
            if self._grade(
                f"KMAC-ERR-{name}",
                ok,
                seed=seed,
                pre_err=_bits(pre_intr, _ERR),
                pre_code=f"0x{pre_code & _ERR_CODE_MASK:x}",
                err=_bits(intr, _ERR),
                err_clk=err_clk,
                bound=bound,
                code=f"0x{_code(code):02x}",
                expected="/".join(f"0x{e:02x}" for e in expected),
                debug=f"0x{code & 0xFF_FFFF:06x}",
                **extra,
                **({} if seen else {"reason": "timeout"}),
            ):
                await self._passed(PASS_ERRCODE)
            await self._recover(seed, f"err{name}", _RECOVER_STRENGTH, msg)
        self._graded = False
        close_graded_window()

    async def _err02(self, plan: Plan) -> dict:
        """SHA3-256 configuration at idle, then one 32-bit MSG_FIFO write and no start."""
        await self._write_cfg(_cfg_word("sha3", 256, 0))
        seq = SepAxiAccessSeq(
            "kmac_err02_msg_wr",
            op=SepAxiOp.WRITE,
            addr=KMAC_MSG_FIFO,
            wdata=plan.err02_word,
            length=4,
            size=2,
            allow_unverified_write_resp=True,
        )
        await self.start_seq(seq)
        return {"msg_word": f"0x{plan.err02_word:08x}", "wr_resp": seq.resp_code}

    @staticmethod
    def _err05_word() -> int:
        """SHA3-256 configuration with entropy_mode = idle_mode and entropy_ready = 1."""
        return (_cfg_word("sha3", 256, 0) & ~_ENTROPY_MODE) | (_IDLE_MODE << _ENTROPY_MODE_LSB)

    async def _err05(self, plan: Plan) -> dict:
        """CFG_SHADOWED with entropy_mode = idle_mode and entropy_ready = 1."""
        word = self._err05_word()
        await self._write_cfg(word)
        return {"cfg": f"0x{word:08x}"}

    async def _err07(self, plan: Plan) -> dict:
        """Keyed cSHAKE-256 with a PREFIX whose function name is not "KMAC", then start."""
        await self._wr(KMAC_KEY_LEN, KMAC_KEYLEN[256])
        await self.kmac._write_prefix(_CSHAKE_EMPTY_PREFIX)
        prefix_rd = [await self._rd(addr) for addr in KMAC_PREFIX]
        for i, word in enumerate(plan.err07_key):
            await self._wr(KMAC_KEY_SHARE0[i], word)
            await self._wr(KMAC_KEY_SHARE1[i], 0)
        cfg = build_kmac_cfg(
            mode=KMAC_MODE["cshake"], kstrength=KMAC_STRENGTH[256], kmac_en=True, sideload=False
        )
        await self._write_cfg(cfg)
        await self._wr(KMAC_CMD, KMAC_CMD_START)
        return {
            "cfg": f"0x{cfg:08x}",
            "prefix": _CSHAKE_EMPTY_PREFIX.hex(),
            "prefix_rd": ":".join(f"{w:08x}" for w in prefix_rd),
        }

    async def _err07_finish(self, plan: Plan) -> tuple[bool, dict]:
        """One message word and right_encode(256), process, squeeze, done, idle."""
        msg = plan.err07_key[0].to_bytes(4, "little") + right_encode(KMAC_KEYED_OUT_BITS)
        await self.kmac._push_msg_bytes(msg)
        t1 = self._now_clk()
        await self._wr(KMAC_CMD, KMAC_CMD_PROCESS)
        sq, _, sq_clk = await self._poll(KMAC_STATUS, _SQUEEZE, t1, _OUTER_CLK)
        idle = False
        if sq:
            await self._wr(KMAC_CMD, KMAC_CMD_DONE)
            idle, _, _ = await self._poll(KMAC_STATUS, _IDLE, self._now_clk(), _OUTER_CLK)
        return sq and idle, {
            "run_squeeze": int(sq),
            "run_squeeze_clk": sq_clk,
            "run_idle": int(idle),
            "run_bound": _OUTER_CLK,
        }

    async def _err08(self, plan: Plan) -> dict:
        """SHA3-256 configuration at idle, then CMD = process with no start."""
        await self._write_cfg(_cfg_word("sha3", 256, 0))
        await self._wr(KMAC_CMD, KMAC_CMD_PROCESS)
        return {"cmd": "process"}
