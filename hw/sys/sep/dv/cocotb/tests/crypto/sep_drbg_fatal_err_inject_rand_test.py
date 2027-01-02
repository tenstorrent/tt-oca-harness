# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Forced CSRNG and EDN errors, their interrupt and alert, and the EDN command FIFO limit.

Contract (``vendor/lowRISC/opentitan/overlay/regs/csrng/regs/gen/adoc/csrng.adoc`` and
``vendor/lowRISC/opentitan/overlay/regs/edn/regs/gen/adoc/edn.adoc``, ``INTR_STATE``,
``ERR_CODE``, ``ERR_CODE_TEST``, ``RESEED_CMD``, ``GENERATE_CMD``;
``hw/sys/sep/doc/interrupts.adoc``; ``hw/sys/sep/doc/crypto.adoc``):
  * A write of a defined source bit number to ``ERR_CODE_TEST`` forces that error
    (csrng.adoc:417-422; edn.adoc:336). The ``ERR_CODE`` source bit stays set until
    reset, except EDN bit 0, whose text does not say so (csrng.adoc:382-407;
    edn.adoc:310-322).
  * CSRNG sets ``CS_FATAL_ERR`` for a FIFO error or a fatal alert (csrng.adoc:47);
    EDN sets ``edn_fatal_err`` for a FIFO error (edn.adoc:41). Both clear by
    write-one. CSRNG fatal error is vector bit 26 and EDN fatal error vector bit 28
    (interrupts.adoc:162-164, :169-171).
  * The sources that "signal a fatal alert" (CSRNG 20, 21, 22, 25, 26; EDN 20, 21,
    22) pulse the Crypto alert, vector bit 32 (csrng.adoc:381-396; edn.adoc:309-315;
    crypto.adoc:154; interrupts.adoc:186-187).
  * A TRNG reset clears ``ERR_CODE`` (hw/ip/entropy_source/doc/architecture.adoc:220-224).
  * ``CTRL.CMD_FIFO_RST`` True clears both command FIFOs (edn.adoc:98-101).
  * ``RESEED_CMD`` and ``GENERATE_CMD`` take up to 13 words; a 14th sets
    ``SFIFO_RESCMD_ERR`` or ``SFIFO_GENCMD_ERR``, ``edn_fatal_err`` and a fatal
    alert (edn.adoc:225, :232, :241, :249, :318, :323), and ``FIFO_WRITE_ERR``,
    the type bit of a write to a full FIFO (edn.adoc:305). The drop of the 14th
    word is not graded: the level tap is read only before the first test data word,
    and nothing reads the FIFO contents.
  * A write to ``RESEED_CMD`` or ``GENERATE_CMD`` fills its FIFO (edn.adoc:225,
    :241). The monitor tap ``edn_cmd_fifo_depth_o`` reads the level of both
    FIFOs for the controls of the FIFO trials.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+esrc_noise_force``. ``SW_RESET_N`` baseline 0x20. Each trial pulses the TRNG
reset, brings up ESRC and CSRNG (``seq_lib/sep_drbg_mode_bringup_seq.py``) and
enables EDN in software-port mode, so no command consumes the EDN command FIFOs.
Each set-up then sends one EDN ``SW_CMD_REQ`` Instantiate (the ``BOOT_INS_CMD`` reset
value, flag0 false) through the software command port, not through the command
FIFOs, so CSRNG takes one entropy-source seed. The interrupt vector probe ``sep_internal_interrupts_probe_o`` is watched on
every ``clk_i``.

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): the order of the 12 source-bit cells, the order of the two FIFO
trials, the extra word count e (2 to 12) of each FIFO, the test data words, the
count k (1 to 12) of words each FIFO holds before the clear and those words.

Checkers:
  CHK-DRBG-ERRCODE  the forced bit sets; the fatal state is 1 (CSRNG all, EDN 0 and 1)
                    and the vector bit reads 0 after the enable write and rises after
                    the ERR_CODE_TEST write. Control: ERR_CODE and state 0 before.
  CHK-DRBG-ALERT    vector bit 32 is high for at least one clock after the write and
                    0 before it, for the fatal-alert sources.
  CHK-DRBG-STICKY   after a write-one clear of the state the source bit stays (all but
                    EDN 0); the FIFO-error cells read the state 0 after the clear.
                    On the fatal-alert cells the state can read 1 before and after the
                    clear, so the check there grades only that the source bit
                    stays set until reset, not that the clear landed. On CSRNG 21
                    and EDN 20 and 21 the forced error also holds the state machine
                    of that source in its error state, which sets the bit again, so a
                    clear of ERR_CODE with the state does not show there.
  CHK-DRBG-RESET    ERR_CODE reads 0 after a TRNG reset. Control: non-zero before.
  CHK-EDN-FIFO13    the FIFO holds k words, then a CTRL.CMD_FIFO_RST pulse
                    (edn.adoc:98-101), then 1, e and 13 words: ERR_CODE 0, INTR_STATE 0,
                    vector bits 28 and 32 low. A clear that keeps the k words errs at
                    word 14 - k, at or before the 13-word read. Controls:
                    CTRL-EDN-FIFO-HELD, a trial on the same FIFO with the same k
                    held words and no clear, reads ERR_CODE 0 after 13 words and
                    the FIFO source bit after word 14, so the k words land; then
                    a TRNG reset, and CTRL-EDN-FIFO-PRECLEAR reads ERR_CODE 0 and
                    the level tap k for the FIFO and 0 for the other after the
                    same k words, before the clear; CTRL-EDN-FIFO-CLEARED reads
                    the tap 0 for both FIFOs after the clear.
  CHK-EDN-FIFO14    the 14th word: ERR_CODE equals the FIFO error bit plus
                    FIFO_WRITE_ERR, INTR_STATE equals edn_fatal_err, vector bit 28 high
                    and at least one clock of vector bit 32.
  CHK-DRBG-RESUME   at every set-up, after the TRNG reset (one domain: ESRC, CSRNG,
                    EDN, endpoint queues; ``hw/sys/sep/doc/trng.adoc``, reset), a
                    strict DRBG scoreboard grades the data the chain makes again:
                    the EDN Instantiate gets ``CMD_ACK``, and the report has no
                    mismatch with at least 8 decorrelator words and one CSRNG seed
                    equal to 12 DUT conditioned words from the conditioner output
                    tap, packed in order (``hw/sys/sep/doc/trng.adoc``, seed
                    packer). CHK2_sha grades each conditioned word against the
                    SHA-256 (FIPS 180-4) of the whitener input tap; the FIFO
                    transport is not run (INFO-CHK2-FIFO-TRANSPORT). Count line:
                    the set-ups that follow
                    the reset leg of a source-bit cell and pass equal the cell
                    count (12).
                    Control ``CTRL-DRBG-RESUME``: a write-one clear of EDN
                    ``edn_cmd_req_done`` and of the CSRNG non-fatal ``INTR_STATE``
                    bits reads them 0, so CHK-EDN-FIFO13 reads ``INTR_STATE`` 0 from
                    a clean state.
Every ERR_CODE compare uses the field bits of the register text; the Reserved
bits are logged as ``rsvd``. Logged only, not graded: the other source bits and
the type bits after each forced source bit (``INFO-DRBG-ERRCODE-FIELDS``; the
fatal alert of the cell is graded by ``CHK-DRBG-ALERT``), and ``ERR_CODE`` after
the write-one clear in the EDN bit 0 cell (``INFO-EDN-STICKY0``).

RAS port checks (``hw/sys/sep/doc/port_table.adoc:131``, row ``sep_ras_o``, which
states "The ``sep_pkg::sep_ras_t`` field comments state how each one is held and
cleared", and those field comments in ``hw/sys/sep/rtl/sep_pkg.sv``): ``csrng_fatal`` and
``edn_fatal`` are one-``clk_i``-cycle pulses per fatal alert handshake, and a
fatal error repeats the pulse until reset. The tap ``sep_ras_probe_o`` is
watched on every ``clk_i`` from the ``rst_ni`` release. Each half is its own
check on its own line (``CHK-RAS-<FIELD>-BOOT``, ``-IDLE``, ``-RISE``, ``-MODE2``,
``-SHAPE``); a FAIL is recorded and the leaf fails at its end.
  CHK-RAS-CSRNG_FATAL-<HALF>, CHK-RAS-EDN_FATAL-<HALF>
    BOOT   both fields read 0 on every clock from the ``rst_ni`` release to the
           end of the set-up of the first cell, before any error of the leaf.
           A field that reads X or Z on a clock of the window fails the check.
           Clocks with ``rst_ni`` low are counted, not graded. Control
           ``CTRL-RAS-BOOT-WINDOW``: the window holds at least one clock.
    IDLE   both fields read 0 on every clock of the first cell from the end of
           its set-up to its ERR_CODE_TEST write, before any error of the leaf.
    RISE   in each fatal-alert cell of the unit, the field rises after the
           ERR_CODE_TEST write and at most 16 x t_ref clocks after the write
           completes.
    MODE2  in each fatal-alert cell of the unit, the field rises at least twice
           after the ERR_CODE_TEST write, and once more within 16 x t_ref clocks
           after the write-one clear of the state: the repeat continues to the
           end of the cell window, before its TRNG reset.
    SHAPE  every high run of the field from the end of the bring-up to the end
           of the leaf is exactly one clock.
  CHK-RAS-EDN_FATAL-FIFO: the EDN FIFO errors are fatal
  (``vendor/lowRISC/opentitan/overlay/regs/edn/regs/gen/adoc/edn.adoc:321,326``)
  and a fatal error repeats ``edn_fatal`` until reset
  (``hw/sys/sep/rtl/sep_pkg.sv:501-504``, delegated by ``port_table.adoc:131``).
  In each EDN FIFO-error cell the field rises at least twice from the
  ERR_CODE_TEST write to the end of the cell window, before its TRNG reset. In
  each EDN FIFO trial it rises at least twice from the word-14 write to the
  trial reset; the rises of the held-word control before the second set-up are
  logged (``held_and_trial_rises``), not graded. Each line logs ``window_clk``.
  Control ``CTRL-RAS-<FIELD>-PRE``: in each fatal-alert cell and each EDN
  FIFO-error cell, the field of the unit has no high clock from the end of the
  set-up to the ERR_CODE_TEST write, so RISE, MODE2 and CHK-RAS-EDN_FATAL-FIFO
  count only the pulses that follow the write of that cell. In each EDN FIFO
  trial, ``CTRL-RAS-EDN_FATAL-PRE`` requires no high clock from the end of the
  second set-up to the word-14 write.
  The field in each cell window after a TRNG reset is logged
  (INFO-RAS-<FIELD>-RESET-STOP, from the end of the set-up to the ERR_CODE_TEST
  write): not graded; no open specification question. CTRL-RAS-<FIELD>-PRE needs
  the same window quiet, so a repeat still running there fails the leaf instead of
  being credited to the next cell. Also logged only: the rise
  delay (INFO-RAS-<FIELD>-DELAY) and the repeat intervals (INFO-RAS-<FIELD>-REPEAT):
  not graded; no open specification question. The CSRNG field in the CSRNG
  FIFO-error cells is logged only (INFO-RAS-CSRNG_FATAL-FIFO): the CSRNG FIFO
  bits name no alert, and
  ``vendor/lowRISC/opentitan/overlay/regs/csrng/regs/csrng.rdl:32`` lists a FIFO
  error apart from a fatal alert. ALERT_TEST is not written in this leaf.

FCOV (owner of the graded window, ``env/sep_fcov_gate.py``): each source-bit
cell and each FIFO trial opens the window after its set-up and sets the pass
label ``drbg_fatal_pass`` only after every check of that step passed; the
sampler holds the other cells of the step until then. The ``cp_hw_raise`` and
``x_line_gate`` cells of cs_fatal_err and edn_fatal_err are not held: they
sample on the DUT rise of the interrupt source inside the window, not on the
pass of a named check. The first FAIL closes the window, and no later step
opens it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_drbg_fatal_pass
from env.sep_ras_map import check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import agg_from_pic
from sep_base_test import sep_base_test
from sep_reg_meta import CSRNG, EDN, sym
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_drbg_mode_bringup_seq import drbg_bring_up
from seq_lib.sep_esrc_bringup_seq import SepEntropyCfg

TEST = "sep_drbg_fatal_err_inject_rand_test"

PARK = ("otbn", "aes", "hmac", "kmac", "abr")
TRNG_RELEASE_CAP = 4_000
LAT_FACTOR = 16
FIFO_WORDS = 13  # edn.adoc:225, :241
FIFO_TRIALS = ("reseed", "generate")

# Multi-bit booleans: the RDL resets EDN CTRL fields to kMultiBitBool4False (0x9);
# kMultiBitBool4True is its complement over the 4-bit field (0x6).
_MUBI_FALSE = EDN.fields("CTRL")["EDN_ENABLE"]["reset"]
_MUBI_TRUE = (~_MUBI_FALSE) & ((1 << EDN.fields("CTRL")["EDN_ENABLE"]["bw"]) - 1)
# Software-port mode: BOOT_REQ_MODE, AUTO_REQ_MODE and CMD_FIFO_RST False.
EDN_CTRL_SW_PORT = EDN.value(
    "CTRL",
    EDN_ENABLE=_MUBI_TRUE,
    BOOT_REQ_MODE=_MUBI_FALSE,
    AUTO_REQ_MODE=_MUBI_FALSE,
    CMD_FIFO_RST=_MUBI_FALSE,
)
EDN_CTRL_FIFO_RST = EDN.value(
    "CTRL",
    EDN_ENABLE=_MUBI_TRUE,
    BOOT_REQ_MODE=_MUBI_FALSE,
    AUTO_REQ_MODE=_MUBI_FALSE,
    CMD_FIFO_RST=_MUBI_TRUE,
)
EDN_CTRL_ADDR = sym("EDN_CTRL_REG_ADDR")
# EDN software command port. The Instantiate word is the RDL reset value of
# BOOT_INS_CMD (acmd instantiate, clen 0, flag0 false), so CSRNG takes its seed
# from the entropy source.
EDN_SW_CMD_REQ = sym("EDN_SW_CMD_REQ_REG_ADDR")
EDN_SW_CMD_STS = sym("EDN_SW_CMD_STS_REG_ADDR")
EDN_SW_INSTANTIATE = EDN.reset("BOOT_INS_CMD")
ED_STS_RDY = (
    EDN.fields("SW_CMD_STS")["CMD_REG_RDY"]["bm"] | EDN.fields("SW_CMD_STS")["CMD_RDY"]["bm"]
)
ED_STS_ACK = EDN.fields("SW_CMD_STS")["CMD_ACK"]["bm"]
ED_STS_STS = EDN.fields("SW_CMD_STS")["CMD_STS"]
# SW_CMD_STS polls (one bus read each) before the software command gives up.
SW_CMD_POLLS = 400
# Non-fatal interrupt state bits that the resume Instantiate can set.
EDN_NONFATAL = EDN.fields("INTR_STATE")["EDN_CMD_REQ_DONE"]["bm"]
CSRNG_NONFATAL = CSRNG.mask("INTR_STATE") & ~CSRNG.fields("INTR_STATE")["CS_FATAL_ERR"]["bm"]
# Strict resume report: the conditioned words come from the conditioner output
# tap, because no FIFO drain runs in this leaf.
RESUME_CFG = SepEntropyCfg(chk2_source="backdoor")


def _bits(block, *names: str) -> tuple[int, ...]:
    """Bit positions of the named ``ERR_CODE`` fields, from the generated register map."""
    fields = block.fields("ERR_CODE")
    return tuple(fields[n]["bp"] for n in names)


# ERR_CODE type bits (FIFO_WRITE_ERR, FIFO_READ_ERR, FIFO_STATE_ERR); the source
# bits are every bit below the lowest type bit.
_TYPE_NAMES = ("FIFO_WRITE_ERR", "FIFO_READ_ERR", "FIFO_STATE_ERR")
TYPE_BITS = sum(1 << b for b in _bits(EDN, *_TYPE_NAMES))
SOURCE_BITS = (1 << min(_bits(EDN, *_TYPE_NAMES))) - 1
# Source bits per unit: the FIFO errors, and the sources that signal a fatal alert
# (csrng.adoc:381-407; edn.adoc:309-322).
CSRNG_FIFO_BITS = _bits(CSRNG, "SFIFO_CMD_ERR", "SFIFO_GENBITS_ERR")
CSRNG_ALERT_BITS = _bits(
    CSRNG, "CMD_STAGE_SM_ERR", "MAIN_SM_ERR", "CTR_DRBG_SM_ERR", "AES_CIPHER_SM_ERR", "CTR_ERR"
)
EDN_FIFO_BITS = _bits(EDN, "SFIFO_RESCMD_ERR", "SFIFO_GENCMD_ERR")
EDN_ALERT_BITS = _bits(EDN, "EDN_ACK_SM_ERR", "EDN_MAIN_SM_ERR", "EDN_CNTR_ERR")


@dataclass(frozen=True)
class Unit:
    name: str
    block: object
    err_code: int
    err_code_test: int
    intr_state: int
    intr_enable: int
    fatal_bm: int
    vec_key: str
    alert_bits: tuple[int, ...]
    fifo_bits: tuple[int, ...]

    @property
    def cells(self) -> tuple[int, ...]:
        return tuple(sorted(self.fifo_bits + self.alert_bits))

    @property
    def err_mask(self) -> int:
        return self.block.mask("ERR_CODE")

    @property
    def state_mask(self) -> int:
        return self.block.mask("INTR_STATE")


UNITS = {
    "csrng": Unit(
        "csrng",
        CSRNG,
        sym("CSRNG_ERR_CODE_REG_ADDR"),
        sym("CSRNG_ERR_CODE_TEST_REG_ADDR"),
        sym("CSRNG_INTR_STATE_REG_ADDR"),
        sym("CSRNG_INTR_ENABLE_REG_ADDR"),
        CSRNG.fields("INTR_STATE")["CS_FATAL_ERR"]["bm"],
        "cs_fatal",
        CSRNG_ALERT_BITS,
        CSRNG_FIFO_BITS,
    ),
    "edn": Unit(
        "edn",
        EDN,
        sym("EDN_ERR_CODE_REG_ADDR"),
        sym("EDN_ERR_CODE_TEST_REG_ADDR"),
        sym("EDN_INTR_STATE_REG_ADDR"),
        sym("EDN_INTR_ENABLE_REG_ADDR"),
        EDN.fields("INTR_STATE")["EDN_FATAL_ERR"]["bm"],
        "edn_fatal",
        EDN_ALERT_BITS,
        EDN_FIFO_BITS,
    ),
}
# ERR_CODE after the 14th word: the FIFO source bit and the full-FIFO write type
# bit (edn.adoc:305, :318-326).
EDN_FIFO_WRITE_ERR = EDN.fields("ERR_CODE")["FIFO_WRITE_ERR"]["bm"]
EDN_CMD_FIFO = {
    "reseed": (sym("EDN_RESEED_CMD_REG_ADDR"), EDN.fields("ERR_CODE")["SFIFO_RESCMD_ERR"]),
    "generate": (sym("EDN_GENERATE_CMD_REG_ADDR"), EDN.fields("ERR_CODE")["SFIFO_GENCMD_ERR"]),
}
VEC_BITS = {
    "cs_fatal": agg_from_pic("CSRNG fatal error"),
    "edn_fatal": agg_from_pic("EDN fatal error"),
    "alert": agg_from_pic("Crypto alert"),
}
# sep_ras_o field of the fatal alert of each unit (port_table.adoc:131).
RAS_FIELD = {"csrng": "csrng_fatal", "edn": "edn_fatal"}
# Monitor tap edn_cmd_fifo_depth_o: the level of each EDN command FIFO, 4 bits each.
FIFO_DEPTH_LSB = {"reseed": 0, "generate": 4}
FIFO_DEPTH_MASK = 0xF


def _binstr(sig) -> str:
    value = sig.value
    return str(getattr(value, "binstr", value)).strip()


def _fifo_depths() -> dict[str, int | None]:
    """The level of each EDN command FIFO on the tap, None when a bit is X or Z."""
    bits = _binstr(cocotb.top.edn_cmd_fifo_depth_o)
    if not bits or any(c not in "01" for c in bits):
        return dict.fromkeys(FIFO_DEPTH_LSB)
    v = int(bits, 2)
    return {f: (v >> lsb) & FIFO_DEPTH_MASK for f, lsb in FIFO_DEPTH_LSB.items()}


RAS_HALVES = ("BOOT", "IDLE", "RISE", "MODE2", "SHAPE")


def _per_field(value) -> dict:
    return dict.fromkeys(RAS_FIELD.values(), value)


@dataclass
class BootRas:
    """Samples of the RAS fields from the ``rst_ni`` release; per field the high and X/Z clocks."""

    rst_low_clocks: int = 0
    clocks: int = 0
    high: dict = field(default_factory=lambda: _per_field(0))
    first_high: dict = field(default_factory=lambda: _per_field("na"))
    xz: dict = field(default_factory=lambda: _per_field(0))
    first_xz: dict = field(default_factory=lambda: _per_field("na"))
    done: bool = False


def long_runs(rises: list[int], falls: list[int], end: int) -> list[tuple[int, int]]:
    """``(rise clock, length)`` of each high run that is not one clock long.

    A run with no fall before ``end`` lasts to ``end``; its length counts the
    clock of ``end``.
    """
    out = []
    for r in rises:
        f = next((c for c in falls if c > r), None)
        n = (f if f is not None else end + 1) - r
        if n != 1:
            out.append((r, n))
    return out


@dataclass(frozen=True)
class Plan:
    seed: int
    cells: tuple[tuple[str, int], ...]
    fifo_order: tuple[str, ...]
    extra: dict
    words: dict
    pre: dict
    pre_words: dict

    def describe(self) -> str:
        cells = ",".join(f"{u}:{b}" for u, b in self.cells)
        words = " ".join(
            f"{f}_words={[f'0x{w:08x}' for w in self.words[f]]}" for f in self.fifo_order
        )
        pre = " ".join(
            f"{f}_held={[f'0x{w:08x}' for w in self.pre_words[f]]}" for f in self.fifo_order
        )
        return (
            f"cells={cells} fifo_order={','.join(self.fifo_order)} "
            f"e_reseed={self.extra['reseed']} e_generate={self.extra['generate']} "
            f"fatal_enable=1 {words} k_reseed={self.pre['reseed']} "
            f"k_generate={self.pre['generate']} {pre}"
        )


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    cells = [(u, b) for u in ("csrng", "edn") for b in UNITS[u].cells]
    rng.shuffle(cells)
    fifo_order = list(FIFO_TRIALS)
    rng.shuffle(fifo_order)
    extra = {f: rng.randrange(2, FIFO_WORDS) for f in FIFO_TRIALS}
    used: set[int] = set()
    words: dict[str, tuple[int, ...]] = {}
    for f in FIFO_TRIALS:
        out: list[int] = []
        while len(out) < FIFO_WORDS + 1:
            w = rng.getrandbits(32)
            if w not in used:
                used.add(w)
                out.append(w)
        words[f] = tuple(out)
    pre = {f: rng.randrange(1, FIFO_WORDS) for f in FIFO_TRIALS}
    pre_words: dict[str, tuple[int, ...]] = {}
    for f in FIFO_TRIALS:
        held: list[int] = []
        while len(held) < pre[f]:
            w = rng.getrandbits(32)
            if w not in used:
                used.add(w)
                held.append(w)
        pre_words[f] = tuple(held)
    return Plan(seed, tuple(cells), tuple(fifo_order), extra, words, pre, pre_words)


class _DrbgRegs(SepAxiRegDriver):
    _DRIVER_TAG = "DRBG"


@pyuvm.test()
class sep_drbg_fatal_err_inject_rand_test(sep_base_test):
    """Forced CSRNG/EDN error sources and the EDN command FIFO limit."""

    required_evidence = (
        "CHK-DRBG-ERRCODE",
        "CHK-DRBG-ALERT",
        "CHK-DRBG-STICKY",
        "CHK-DRBG-RESET",
        "CHK-EDN-FIFO13",
        "CHK-EDN-FIFO14",
        "CHK-DRBG-RESUME",
        *(f"CHK-RAS-{f}-{h}" for f in ("CSRNG_FATAL", "EDN_FATAL") for h in RAS_HALVES),
        "CHK-RAS-EDN_FATAL-FIFO",
    )

    async def run_scenario(self) -> None:
        check_tap_width(cocotb.top.sep_ras_probe_o)
        self.ras_boot = BootRas()
        self.ras_boot_task = cocotb.start_soon(self._ras_boot_watch())
        await self.bring_up_no_cpu(park=PARK)
        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.regs = _DrbgRegs(self)
        self.sb = None
        self.t_ref = 1
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)
        self.vec = SepBitWatch(
            cocotb.top.sep_internal_interrupts_probe_o, dict(VEC_BITS), name="pic_vec"
        ).start()
        self.ras = SepBitWatch(
            cocotb.top.sep_ras_probe_o,
            {f: ras_bit(f) for f in RAS_FIELD.values()},
            name="sep_ras",
        ).start()
        ras_m0 = self.ras.mark()
        self.ras_faulted = False
        self.after_cell_reset = False
        self.resumed_after_error = 0

        for unit, bit in plan.cells:
            await self._cell(UNITS[unit], bit)
        for fifo in plan.fifo_order:
            await self._fifo_trial(fifo)
        self._ok(
            "DRBG-RESUME",
            self.resumed_after_error == len(plan.cells),
            count_line=1,
            resumed_after_error=self.resumed_after_error,
            cells=len(plan.cells),
        )
        close_graded_window(self.logger)
        set_drbg_fatal_pass(False, self.logger)
        self._ras_shape(ras_m0)
        await self._stop_sb()
        await self.vec.stop()
        await self.ras.stop()
        self.chk.finish()

    # --- graded window and pass label ---------------------------------------------
    def _open_window(self) -> None:
        """Open the window of the leaf unless a check or control already failed."""
        if self.chk.failures == 0:
            open_graded_window(TEST, self.logger)

    def _ok(self, name: str, cond: bool, **fields) -> bool:
        """Grade one check; a FAIL is recorded, then the window closes."""
        res = self.chk.ok(name, cond, **fields)
        if not cond:
            close_graded_window(self.logger)
        return res

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """Log one control; an absent control is recorded, then the window closes."""
        res = self.chk.ctrl(name, cond, **fields)
        if not cond:
            close_graded_window(self.logger)
        return res

    async def _release(self) -> None:
        """Pulse the pass label after every check of the step passed, then close."""
        if self.chk.failures == 0:
            set_drbg_fatal_pass(True, self.logger)
            await ClockCycles(cocotb.top.clk_i, 2)
            set_drbg_fatal_pass(False, self.logger)
        close_graded_window(self.logger)

    # --- bus, clocks and set-up ---------------------------------------------------
    async def _wr(self, addr: int, data: int) -> None:
        await self.regs._wr(addr, data)

    async def _rd(self, addr: int) -> int:
        return await self.regs._rd(addr)

    def _now(self) -> int:
        return self.vec.clk

    async def _stop_sb(self) -> None:
        if self.sb is not None:
            await self.sb.stop()
            self.sb = None

    async def _wait_probe(self, cond, bound: int) -> bool:
        for _ in range(bound):
            await RisingEdge(cocotb.top.clk_i)
            await ReadOnly()
            if cond():
                await NextTimeStep()
                return True
        await NextTimeStep()
        return False

    async def _trng_reset(self) -> None:
        """TRNG reset 0 then 1 on SW_RESET_N bit 5, with the probes of the release."""
        dut = cocotb.top
        await self._stop_sb()
        await self.swrst.park("trng")
        if not await self._wait_probe(
            lambda: self.rd(dut.trng_reset_active_probe_o, mask=1) == 1, TRNG_RELEASE_CAP
        ):
            raise AssertionError(f"TRNG reset not active bound={TRNG_RELEASE_CAP}")
        await self.swrst.release("trng")
        if not await self._wait_probe(
            lambda: (
                self.rd(dut.trng_reset_active_probe_o, mask=1) == 0
                and self.rd(dut.trng_axi_isolated_probe_o) == 0
            ),
            TRNG_RELEASE_CAP,
        ):
            raise AssertionError(f"TRNG reset release not seen bound={TRNG_RELEASE_CAP}")

    async def _setup(self) -> None:
        close_graded_window(self.logger)
        after_error = self.after_cell_reset
        self.after_cell_reset = False
        await self._trng_reset()
        self.sb = await drbg_bring_up(self, edn_ctrl=EDN_CTRL_SW_PORT, strict=True, cfg=RESUME_CFG)
        self.sb.set_min_matches(CHK4_genbits=0)
        if await self._resume(after_error):
            self.resumed_after_error += int(after_error)
        t0 = self._now()
        await self._rd(UNITS["csrng"].err_code)
        self.t_ref = max(1, self._now() - t0)
        self.logger.info("INFO-T-REF t_ref=%d bound=%d", self.t_ref, LAT_FACTOR * self.t_ref)

    async def _poll_sw_sts(self, mask: int) -> tuple[bool, int]:
        """Read EDN ``SW_CMD_STS`` until every bit of ``mask`` is set, at most ``SW_CMD_POLLS`` reads."""
        sts = 0
        for _ in range(SW_CMD_POLLS):
            sts = await self._rd(EDN_SW_CMD_STS)
            if sts & mask == mask:
                return True, sts
        return False, sts

    async def _resume(self, after_error: bool) -> bool:
        """CHK-DRBG-RESUME: one EDN software Instantiate, then the strict report."""
        rdy, sts = await self._poll_sw_sts(ED_STS_RDY)
        acked = False
        if rdy:
            await self._wr(EDN_SW_CMD_REQ, EDN_SW_INSTANTIATE)
            acked, sts = await self._poll_sw_sts(ED_STS_ACK)
        try:
            clean = self.sb.report()
        except AssertionError:
            clean = False
        res = self.sb.results
        chk3 = res["CHK3_seed"].matches
        fields = {
            "after_cell_reset": int(after_error),
            "cmd_rdy": int(rdy),
            "cmd_ack": int(acked),
            "cmd_sts": (sts & ED_STS_STS["bm"]) >> ED_STS_STS["bp"],
            "report_clean": int(clean),
            "chk1_match": res["CHK1_decor"].matches,
            "chk2_sha_match": res["CHK2_sha"].matches,
            "chk3_match": chk3,
            "chk3_mismatch": res["CHK3_seed"].mismatches,
        }
        if not (rdy and acked):
            fields["reason"] = f"timeout:sw_cmd_sts polls={SW_CMD_POLLS}"
        ok = self._ok("DRBG-RESUME", rdy and acked and clean and chk3 > 0, **fields)
        edn_st, cs_st = UNITS["edn"].intr_state, UNITS["csrng"].intr_state
        await self._wr(edn_st, EDN_NONFATAL)
        await self._wr(cs_st, CSRNG_NONFATAL)
        edn_after = await self._rd(edn_st) & EDN_NONFATAL
        cs_after = await self._rd(cs_st) & CSRNG_NONFATAL
        self._ctrl(
            "DRBG-RESUME",
            edn_after == 0 and cs_after == 0,
            edn_nonfatal_after_w1c=f"0x{edn_after:x}",
            csrng_nonfatal_after_w1c=f"0x{cs_after:x}",
        )
        return ok

    async def _wait_err_bit(self, unit: Unit, bit_mask: int) -> tuple[bool, int, int]:
        """Read ERR_CODE until ``bit_mask`` is set, at most 16 x t_ref clocks."""
        bound = LAT_FACTOR * self.t_ref
        t0 = self._now()
        value = 0
        for _ in range(bound + 1):
            value = await self._rd(unit.err_code)
            if value & bit_mask:
                return True, value, bound
            if self._now() - t0 > bound:
                break
        return False, value, bound

    @staticmethod
    def _err_fields(unit: Unit, value: int) -> dict:
        return {
            "err_code": f"0x{value & unit.err_mask:08x}",
            "rsvd": f"0x{value & ~unit.err_mask & 0xFFFF_FFFF:08x}",
        }

    async def _reset_leg(self, unit: Unit, **key) -> None:
        before = await self._rd(unit.err_code)
        self._ctrl(
            "DRBG-RESET",
            (before & unit.err_mask) != 0,
            unit=unit.name,
            **key,
            err_code_before=f"0x{before & unit.err_mask:08x}",
        )
        await self._trng_reset()
        after = await self._rd(unit.err_code)
        self._ok(
            "DRBG-RESET",
            (after & unit.err_mask) == 0,
            unit=unit.name,
            **key,
            after_trng_reset=1,
            **self._err_fields(unit, after),
        )

    # --- sep_ras_o fatal-alert fields ----------------------------------------------------
    async def _ras_boot_watch(self) -> None:
        """Sample both fields on every ``clk_i`` from the ``rst_ni`` release until ``done``."""
        dut = cocotb.top
        b = self.ras_boot
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if b.done:
                return
            if b.clocks == 0 and _binstr(dut.rst_ni) != "1":
                b.rst_low_clocks += 1
                continue
            b.clocks += 1
            bits = _binstr(dut.sep_ras_probe_o)
            for f in RAS_FIELD.values():
                c = bits[len(bits) - 1 - ras_bit(f)]
                if c == "1":
                    b.high[f] += 1
                    if b.first_high[f] == "na":
                        b.first_high[f] = b.clocks
                elif c != "0":
                    b.xz[f] += 1
                    if b.first_xz[f] == "na":
                        b.first_xz[f] = f"{b.clocks}:{c}"

    def _ras_boot(self) -> None:
        """BOOT half: the window from the ``rst_ni`` release to the end of the first set-up."""
        b = self.ras_boot
        b.done = True
        alive = not self.ras_boot_task.done()
        self._ctrl(
            "RAS-BOOT-WINDOW",
            alive and b.clocks > 0,
            clocks=b.clocks,
            rst_low_clocks=b.rst_low_clocks,
            sampler_alive=alive,
        )
        for f in RAS_FIELD.values():
            self._ok(
                f"RAS-{f.upper()}-BOOT",
                b.high[f] == 0 and b.xz[f] == 0,
                clocks=b.clocks,
                high_clocks=b.high[f],
                first_high_clk=b.first_high[f],
                xz_clocks=b.xz[f],
                first_xz=b.first_xz[f],
            )

    def _ras_idle(self, mark, **key) -> None:
        """IDLE half before the first error of the leaf; after it, the field is logged."""
        for f in RAS_FIELD.values():
            name = f.upper()
            fields = {
                **key,
                "clocks": self.ras.clk - mark.clk,
                "rises": self.ras.rises_since(mark, f),
                "high_clocks": self.ras.high_clocks_since(mark, f),
            }
            if self.ras_faulted:
                self.chk.info(f"RAS-{name}-RESET-STOP", after_trng_reset=1, **fields)
            else:
                self._ok(f"RAS-{name}-IDLE", fields["high_clocks"] == 0, **fields)

    def _ras_pre(self, unit: Unit, bit: int, mark) -> None:
        """Control of a fatal-alert or EDN FIFO-error cell: the field is idle before the write."""
        f = RAS_FIELD[unit.name]
        high = self.ras.high_clocks_since(mark, f)
        self._ctrl(
            f"RAS-{f.upper()}-PRE",
            high == 0,
            unit=unit.name,
            bit=bit,
            clocks=self.ras.clk - mark.clk,
            high_clocks=high,
        )

    async def _ras_rise_by(self, mark, deadline: int, f: str) -> int | None:
        """Clock of the first rise of ``f`` after ``mark`` and at or before ``deadline``."""
        if not self.ras.rise_clks_since(mark, f) and self.ras.clk < deadline:
            try:
                await self.ras.wait_rise(mark, deadline - self.ras.clk, f)
            except BitWatchTimeout:
                pass
        return next((c for c in self.ras.rise_clks_since(mark, f) if c <= deadline), None)

    async def _ras_cell(self, unit: Unit, bit: int, m_err, m_wrote, m_w1c) -> None:
        """RISE and MODE2 halves of a fatal-alert cell, before its TRNG reset."""
        f = RAS_FIELD[unit.name]
        name = f.upper()
        bound = LAT_FACTOR * self.t_ref
        rise = await self._ras_rise_by(m_err, m_wrote.clk + bound, f)
        self._ok(
            f"RAS-{name}-RISE",
            rise is not None,
            unit=unit.name,
            bit=bit,
            bound=bound,
            rose=int(rise is not None),
        )
        if rise is not None:
            self.chk.info(f"RAS-{name}-DELAY", unit=unit.name, bit=bit, clocks=rise - m_wrote.clk)
        late = await self._ras_rise_by(m_w1c, m_w1c.clk + bound, f)
        rises = self.ras.rise_clks_since(m_err, f)
        self._ok(
            f"RAS-{name}-MODE2",
            len(rises) >= 2 and late is not None,
            unit=unit.name,
            bit=bit,
            rises=len(rises),
            rise_after_w1c=int(late is not None),
            bound=bound,
        )
        self.chk.info(
            f"RAS-{name}-REPEAT",
            unit=unit.name,
            bit=bit,
            intervals=[b - a for a, b in zip(rises, rises[1:])][:8],
        )

    def _ras_shape(self, m0) -> None:
        """SHAPE half: every high run of each field over the whole leaf is one clock."""
        for f in RAS_FIELD.values():
            rises = self.ras.rise_clks_since(m0, f)
            high = self.ras.high_clocks_since(m0, f)
            bad = long_runs(rises, self.ras.fall_clks_since(m0, f), self.ras.clk)
            self._ok(
                f"RAS-{f.upper()}-SHAPE",
                len(rises) >= 1 and high == len(rises) and not bad,
                rises=len(rises),
                high_clocks=high,
                long_runs=[f"{c}:{n}" for c, n in bad[:8]],
            )

    # --- source-bit cells (steps 3-8) -------------------------------------------------
    async def _cell(self, unit: Unit, bit: int) -> None:
        await self._setup()
        if not self.ras_boot.done:
            self._ras_boot()
        self._open_window()
        m_ras = self.ras.mark()
        vec_key = unit.vec_key
        fifo_bit = bit in unit.fifo_bits
        alert_src = bit in unit.alert_bits
        state_graded = unit.name == "csrng" or fifo_bit
        src = 1 << bit

        err0 = await self._rd(unit.err_code)
        st0 = await self._rd(unit.intr_state)
        m_watch = self.vec.mark()
        await self._wr(unit.intr_enable, unit.fatal_bm)
        pre_alert_clocks = self.vec.high_clocks_since(m_watch, "alert")
        pre_level = self.vec.level("alert")
        # The vector bit of the unit reads 0 with the fatal enable set and the state
        # clear, so a rise after the forced error is a change the error causes.
        vec_pre = self.vec.level(vec_key)
        m_err = self.vec.mark()
        self._ras_idle(m_ras, unit=unit.name, bit=bit)
        if alert_src or unit.name == "edn":
            self._ras_pre(unit, bit, m_ras)
        ras_err = self.ras.mark()
        await self._wr(unit.err_code_test, unit.block.value("ERR_CODE_TEST", ERR_CODE_TEST=bit))
        ras_wrote = self.ras.mark()
        self.ras_faulted = True
        set_ok, err, bound = await self._wait_err_bit(unit, src)
        st = await self._rd(unit.intr_state)
        en = await self._rd(unit.intr_enable)
        fatal_state = int(bool(st & unit.fatal_bm))
        enabled = int(bool(en & unit.fatal_bm))
        vec_level = self.vec.level(vec_key)
        vec_rose = int(self.vec.rises_since(m_err, vec_key) >= 1)
        other = err & unit.err_mask & SOURCE_BITS & ~src
        typ = err & unit.err_mask & TYPE_BITS

        pre_ok = (err0 & unit.err_mask) == 0 and (st0 & unit.fatal_bm) == 0
        self._ctrl(
            "DRBG-ERRCODE",
            pre_ok,
            unit=unit.name,
            bit=bit,
            err_code_before=f"0x{err0 & unit.err_mask:08x}",
            fatal_state_before=int(bool(st0 & unit.fatal_bm)),
        )
        self.chk.info(
            "DRBG-ERRCODE-FIELDS",
            graded="none",
            unit=unit.name,
            bit=bit,
            other_src=f"0x{other:08x}",
            type=f"0x{typ:08x}",
        )
        fields = {
            "unit": unit.name,
            "bit": bit,
            **self._err_fields(unit, err),
            "source_bit_set": int(bool(err & src)),
            "fatal_state": fatal_state,
            "enable": enabled,
            "vec": vec_level,
            "vec_pre": vec_pre,
            "vec_rose": vec_rose,
            "state_graded": int(state_graded),
        }
        if not set_ok:
            fields["reason"] = f"timeout:err_code bound={bound}"
        graded = (
            set_ok
            and enabled == 1
            and (
                not state_graded
                or (fatal_state == 1 and vec_pre == 0 and vec_rose == 1 and vec_level == 1)
            )
        )
        self._ok("DRBG-ERRCODE", graded, **fields)

        # Sticky leg (step 8).
        s_before = int(bool(await self._rd(unit.intr_state) & unit.fatal_bm))
        await self._wr(unit.intr_state, unit.fatal_bm)
        ras_w1c = self.ras.mark()
        s_after = int(bool(await self._rd(unit.intr_state) & unit.fatal_bm))
        err2 = await self._rd(unit.err_code)
        kept = int(bool(err2 & src))
        alert_cycles = self.vec.high_clocks_since(m_err, "alert")

        if alert_src:
            pre = pre_alert_clocks + (pre_level or 0)
            self._ctrl("DRBG-ALERT", pre == 0, unit=unit.name, bit=bit, pre=pre)
            self._ok(
                "DRBG-ALERT",
                pre == 0 and alert_cycles >= 1,
                unit=unit.name,
                bit=bit,
                pic33_high_cycles=alert_cycles,
                pre=pre,
                t_ref=self.t_ref,
            )
        else:
            self.chk.info("DRBG-ALERT", unit=unit.name, bit=bit, pic33_high_cycles=alert_cycles)

        if fifo_bit:
            self._ctrl("DRBG-STICKY", s_before == 1, unit=unit.name, bit=bit, state_before=s_before)
        else:
            self.chk.info(
                "DRBG-STATE-AFTER-W1C", unit=unit.name, bit=bit, before=s_before, after=s_after
            )
        edn0 = unit.name == "edn" and bit == 0
        if edn0:
            self.chk.info("EDN-STICKY0", **self._err_fields(unit, err2), graded="none")
        sticky = (edn0 or kept == 1) and (not fifo_bit or s_after == 0)
        self._ok(
            "DRBG-STICKY",
            set_ok and sticky,
            unit=unit.name,
            bit=bit,
            after_w1c=1,
            **self._err_fields(unit, err2),
            source_bit_kept="na" if edn0 else kept,
            state_graded=int(fifo_bit),
            fatal_state=s_after,
        )

        if alert_src:
            await self._ras_cell(unit, bit, ras_err, ras_wrote, ras_w1c)
        elif unit.name == "edn":
            rises = self.ras.rise_clks_since(ras_err, "edn_fatal")
            self._ok(
                "RAS-EDN_FATAL-FIFO",
                len(rises) >= 2,
                unit=unit.name,
                bit=bit,
                rises=len(rises),
                first_rise_clk=rises[0] - ras_err.clk if rises else "na",
                last_rise_clk=rises[-1] - ras_err.clk if rises else "na",
                window_clk=self.ras.clk - ras_err.clk,
                high_clocks=self.ras.high_clocks_since(ras_err, "edn_fatal"),
            )
        else:
            self.chk.info(
                "RAS-CSRNG_FATAL-FIFO",
                unit=unit.name,
                bit=bit,
                rises=self.ras.rises_since(ras_err, "csrng_fatal"),
                high_clocks=self.ras.high_clocks_since(ras_err, "csrng_fatal"),
            )

        # Reset leg (step 9).
        await self._reset_leg(unit, bit=bit)
        self.after_cell_reset = True
        await self._release()

    # --- EDN command FIFO trials (steps 10-13) -----------------------------------------
    async def _fifo_trial(self, fifo: str) -> None:
        plan = self.plan
        unit = UNITS["edn"]
        addr, err_meta = EDN_CMD_FIFO[fifo]
        words = plan.words[fifo]
        e = plan.extra[fifo]
        k = plan.pre[fifo]
        await self._setup()
        ras_t = self.ras.mark()
        # Control, no clear: the k held words count toward the 13-word limit, so the
        # FIFO stays clean through word 13 and errs at word 14, which is test data
        # word 14 - k. A held word that did not land moves the error later.
        for w in plan.pre_words[fifo]:
            await self._wr(addr, w)
        for w in words[: FIFO_WORDS - k]:
            await self._wr(addr, w)
        clean = await self._rd(unit.err_code)
        await self._wr(addr, words[FIFO_WORDS - k])
        held_err, held_val, held_bound = await self._wait_err_bit(unit, err_meta["bm"])
        held_fields = {
            "fifo": fifo,
            "held_before_clear": k,
            "err_code_at_13": f"0x{clean & unit.err_mask:08x}",
            "src_bit_at_14": int(held_err),
            **self._err_fields(unit, held_val),
        }
        if not held_err:
            held_fields["reason"] = f"timeout:err_code bound={held_bound}"
        self._ctrl(
            "EDN-FIFO-HELD",
            (clean & unit.err_mask) == 0 and held_err,
            **held_fields,
        )
        await self._setup()
        ras_pre = self.ras.mark()
        # The FIFO holds k words (1 to 12) before the clear. CMD_FIFO_RST True clears
        # both command FIFOs, and software returns it to its reset state before the
        # next command word (edn.adoc:98-101), so the FIFO takes 13 words after the
        # clear and errs on the 14th. A FIFO that keeps the k words errs at word 14 - k.
        for w in plan.pre_words[fifo]:
            await self._wr(addr, w)
        held = await self._rd(unit.err_code)
        other = next(f for f in FIFO_TRIALS if f != fifo)
        depth = _fifo_depths()
        self._ctrl(
            "EDN-FIFO-PRECLEAR",
            (held & unit.err_mask) == 0 and depth[fifo] == k and depth[other] == 0,
            fifo=fifo,
            held_before_clear=k,
            depth=depth[fifo],
            other_depth=depth[other],
            **self._err_fields(unit, held),
        )
        self._open_window()
        await self._wr(EDN_CTRL_ADDR, EDN_CTRL_FIFO_RST)
        await self._wr(EDN_CTRL_ADDR, EDN_CTRL_SW_PORT)
        depth = _fifo_depths()
        self._ctrl(
            "EDN-FIFO-CLEARED",
            depth[fifo] == 0 and depth[other] == 0,
            fifo=fifo,
            held_before_clear=k,
            depth=depth[fifo],
            other_depth=depth[other],
        )
        await self._wr(unit.intr_enable, unit.fatal_bm)
        m = self.vec.mark()
        n = 0
        ok13 = True
        for target in (1, e, FIFO_WORDS):
            while n < target:
                await self._wr(addr, words[n])
                n += 1
            err = await self._rd(unit.err_code)
            st = await self._rd(unit.intr_state)
            hi28 = self.vec.high_clocks_since(m, "edn_fatal")
            hi32 = self.vec.high_clocks_since(m, "alert")
            ok = (err & unit.err_mask) == 0 and (st & unit.state_mask) == 0 and hi28 == hi32 == 0
            ok13 = ok13 and ok
            self._ok(
                "EDN-FIFO13",
                ok,
                fifo=fifo,
                held_before_clear=k,
                words=n,
                **self._err_fields(unit, err),
                intr_state=f"0x{st & unit.state_mask:x}",
                vec28_high_cycles=hi28,
                vec32_high_cycles=hi32,
            )
        m14 = self.vec.mark()
        pre_high = self.ras.high_clocks_since(ras_pre, "edn_fatal")
        self._ctrl(
            "RAS-EDN_FATAL-PRE",
            pre_high == 0,
            trial=f"fifo_{fifo}",
            clocks=self.ras.clk - ras_pre.clk,
            high_clocks=pre_high,
        )
        m14_ras = self.ras.mark()
        await self._wr(addr, words[FIFO_WORDS])
        # The graded ERR_CODE value is the first read that shows the FIFO source bit.
        set_ok, err, bound = await self._wait_err_bit(unit, err_meta["bm"])
        st = await self._rd(unit.intr_state)
        vec28 = self.vec.level("edn_fatal")
        alert = self.vec.high_clocks_since(m14, "alert")
        want_err = err_meta["bm"] | EDN_FIFO_WRITE_ERR
        self._ctrl("EDN-FIFO14", ok13, fifo=fifo, ctrl_fifo13_ok=ok13)
        fields = {
            "fifo": fifo,
            "held_before_clear": k,
            "words": FIFO_WORDS + 1,
            **self._err_fields(unit, err),
            "err_code_expected": f"0x{want_err:08x}",
            "intr_state": f"0x{st & unit.state_mask:x}",
            "intr_state_expected": f"0x{unit.fatal_bm:x}",
            "vec28": vec28,
            "alert_cycles": alert,
        }
        if not set_ok:
            fields["reason"] = f"timeout:err_code bound={bound}"
        self._ok(
            "EDN-FIFO14",
            set_ok
            and (err & unit.err_mask) == want_err
            and (st & unit.state_mask) == unit.fatal_bm
            and vec28 == 1
            and alert >= 1,
            **fields,
        )
        after14 = self.ras.rises_since(m14_ras, "edn_fatal")
        self._ok(
            "RAS-EDN_FATAL-FIFO",
            pre_high == 0 and after14 >= 2,
            trial=f"fifo_{fifo}",
            rises_after_word14=after14,
            window_clk=self.ras.clk - m14_ras.clk,
            pre_high_clocks=pre_high,
            held_and_trial_rises=self.ras.rises_since(ras_t, "edn_fatal"),
        )
        await self._reset_leg(unit, trial=f"fifo_{fifo}")
        await self._release()
