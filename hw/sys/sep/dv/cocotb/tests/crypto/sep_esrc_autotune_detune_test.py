# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC lane detune: the manual DETUNE mask, the auto-tune toggle and AUTOTUNE_FAIL.

Contract (``hw/ip/entropy_source/doc/architecture.adoc`` Noise Generation;
``hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc`` CTRL, INTR_STATUS,
RING_OSC_TUNE):
  * With ``CTRL.AUTOTUNE_ENABLE`` clear the detune of lane i follows
    ``RING_OSC_TUNE.DETUNE`` bit i (architecture.adoc:88-90;
    entropy_source.adoc:368), and a lane failure does not move it.
  * With ``AUTOTUNE_ENABLE`` set the lane detune follows the auto-tune state
    machine, which toggles the lane on a rising edge of a health-test failure
    (architecture.adoc:73, :88-89); a written DETUNE mask is ignored and the
    other lanes do not change.
  * ``INTR_STATUS.AUTOTUNE_FAIL`` sets on a per-generator health-test failure
    while automatic detuning is enabled (entropy_source.adoc:138, :110), and
    stays 0 with it clear. The failing lane latches bit 0 (repetition) of its
    ``GENERATOR_k_HEALTH_STATUS`` (architecture.adoc:127; the stuck lane holds
    a run of W words against ``REPETITION_LIMIT`` = 200, entropy_source.adoc:254).
  * A lane on the external sample clock (``RING_OSC_CTRL.SAMPLE_CLK_SELECT``
    bit clear, entropy_source.rdl:595) runs at that clock divided by 1, 2, 4,
    8, 16 or 32 for ``SAMPLE_CLK_DIVIDE`` 0 to 5, and by 4 for any other value;
    software changes the division only while the generator is disabled
    (architecture.adoc:75; entropy_source.rdl:674). The programming guide
    disables ``RING_OSC_ENABLE.ENABLE`` while software programs the
    entropy-source policy (``doc/programmer/src/sep-programming.adoc:417``), so a
    divide written with that field clear and ``CTRL.MODULE_ENABLE`` set takes
    the stated ratio once the field is restored.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+esrc_noise_force``. SW_RESET_N baseline 0x20: only the TRNG is released.
From the end of the clean start INTR_ENABLE holds AUTOTUNE_FAIL only. PIC source
16 is bit ``IRQ_AGG_IDX`` of ``sep_internal_interrupts_probe_o``, read as a
known value.
The noise model drives ``balanced`` on all 12 lanes from before the TRNG reset
release; a burst is one whole window of stuck1 on lane k with ``balanced`` on the
other lanes. The detune select of each lane is read on ``esrc_detune_o``
(observation tap, ``tb/tb_top.sv``), sampled on every value change.

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): lane k, the window W (256, 512 or 2048), the three clean gaps (2, 3
or 4 windows), the non-zero masks m1 != m2, the non-zero mask m3 that is not
all ones (its complement m3c is non-zero) and differs from m2, the ``balanced`` masks and
permutation, the order of the divide values 0 to 5 (the divide-by-4 value never
last, the SAMPLE_CLK_DIVIDE reset value never first), one divide value of 6 to
the field maximum, the one enable (module or ring) of the one-enable step and
its new divide value (0 to 5, at a ratio other than that of the last value), and
the divide value of the guide step (0 to 5, at a ratio other than that of the
one-enable value and of the value before it, so the guide ratio differs from
the lane ratio before the guide write).

Checkers:
  CHK-TUNE-MANUAL   probe == DETUNE readback == written mask for m1, 0, m2 (in that order,
                    so each write changes the readback and the probe); with
                    autotune off no probe bit changes from the off-leg burst start
                    to the end of its gap. Controls: a failure-leg burst toggles
                    probe bit k, and the off-leg burst latches status k bit 0.
  CHK-TUNE-IGNORED  with autotune on and clean noise the probe keeps p0 after
                    DETUNE = m3 and after DETUNE = m3c, and the edge record
                    shows zero probe changes from the p0 sample to the end of
                    the leg (count logged), and the DETUNE readback after each
                    write equals the written mask. Control: the leg lasts at least as
                    long as the latest first toggle of bit k after a burst
                    start (CHK-TUNE-TOGGLE), so a tune state machine that
                    toggles with no failure at the failing-noise rate changes
                    the probe in this leg.
  CHK-TUNE-AUTO     after each of three autotune bursts, AUTOTUNE_FAIL = 1 and
                    status k bit 0 = 1; both read 0 before each burst (control).
  CHK-TUNE-TOGGLE   in each autotune burst and its gap probe bit k changes at
                    least once and no other probe bit changes (count logged);
                    probe bit k does not change from the p0 sample of the
                    ignored leg, or from the end of the previous gap, to the
                    burst start (changes_outside); probe bit k does not change
                    from the settle point of the burst, W + 1 strobes after its
                    last stuck word is driven, to the end of the gap
                    (changes_settled); no probe bit is X or Z from the start of
                    the first of these spans to the end of the gap
                    (xz_episodes); and each change of bit k holds at least
                    two clk_i cycles (min_hold_clk). A toggle needs a rising
                    edge of the failure (last sentence of
                    hw/ip/entropy_source/doc/architecture.adoc:73), the
                    failure is a clk_i signal (architecture.adoc:75, :94),
                    and two rising edges of one clk_i signal are at least two
                    cycles apart. The hold after the last change is counted
                    to the end of the gap.
  CHK-TUNE-OFF      after the autotune-off burst status k bit 0 = 1 and
                    AUTOTUNE_FAIL = 0. Control: CHK-TUNE-AUTO sets it.
  CHK-TUNE-IRQ      with INTR_ENABLE = AUTOTUNE_FAIL only, after each autotune
                    burst INTR_STATUS.AUTOTUNE_FAIL = 1 (entropy_source.rdl:150,
                    :198).
  CHK-TUNE-PIC16    in the same read, AUTOTUNE_FAIL reads 1 and PIC source 16 reads 1:
                    AUTOTUNE_FAIL is the only enabled source (entropy_source.rdl:150,
                    :198). Controls: CTRL-TUNE-PIC16-LIVE, and CHK-TUNE-W1C reads the
                    line 0 after the clear.
  CHK-TUNE-OFF-NOIRQ after the autotune-off burst INTR_STATUS.AUTOTUNE_FAIL = 0
                    and PIC source 16 reads 0: AUTOTUNE_FAIL is the only enabled
                    source (entropy_source.rdl:168-169). Then, with that enable
                    unchanged, an INTR_TEST pulse of PERSISTENT_FAILURE (a
                    disabled source) leaves PIC source 16 at 0 (pic16_disabled),
                    and its write-one clear reads the bit back 0 with the line 0
                    (entropy_source.rdl:193-194, :212-243;
                    hw/sys/sep/doc/interrupts.adoc:110-112). Controls:
                    CHK-TUNE-IRQ sets the bit in the same leaf,
                    CTRL-TUNE-PIC16-LIVE, and the pulse reads
                    PERSISTENT_FAILURE 1 (pf_disabled_set).
  CHK-TUNE-W1C      after each autotune burst and its clean gap, a write of 1 to
                    AUTOTUNE_FAIL reads it back 0 and PIC source 16 reads 0
                    (entropy_source.rdl:145-151, woclr). Control: the bit reads 1
                    after the generator status clear and before the write.
  CTRL-TUNE-SETUP   shard 2 only, before the graded window opens: no wait of the
                    ignored leg expired, both probe samples were taken and
                    every DETUNE readback of the manual and ignored legs
                    equals the written mask. A missing control fails the leaf
                    and the graded window stays closed.
  CTRL-TUNE-PIC16-LIVE before the legs, with INTR_ENABLE = PERSISTENT_FAILURE
                    only, an INTR_TEST pulse of that source sets its status bit
                    and raises PIC source 16, and its write-one clear drops the
                    line (hw/sys/sep/doc/interrupts.adoc:110-112); then
                    INTR_ENABLE reads back AUTOTUNE_FAIL only.
  CHK-SCLK-DIV      for each divide value v of lane 0, written with
                    CTRL.MODULE_ENABLE and RING_OSC_ENABLE.ENABLE bit 0 clear:
                    after two discarded periods, four consecutive periods of
                    the lane 0 sample clock (``esrc_sample_clk_lane0_o``) each
                    equal the stated ratio times the period of
                    ``entropy_rosc_sample_clk_i``, exact in ps. Positive probes
                    in the same line: the DIVIDE readback is v, the whole
                    SAMPLE_CLK_SELECT field reads its reset with bit 0 clear,
                    the whole RING_OSC_ENABLE word reads its reset and
                    MODULE_ENABLE reads 1. Controls: CTRL-SCLK-DISABLE reads
                    MODULE_ENABLE 0 and ENABLE bit 0 clear while the divide is
                    written; CTRL-SCLK-SRC reads four periods of
                    ``entropy_rosc_sample_clk_i`` equal to the bench
                    period. After a pass, three more lane periods are graded
                    the same way inside the graded window.
  CHK-SCLK-GUIDE    with the graded window closed, after the one-enable step:
                    RING_OSC_ENABLE.ENABLE written 0 with SAMPLE_CLK_ENABLE at
                    its reset value and CTRL.MODULE_ENABLE left 1, the drawn
                    guide divide written, the RING_OSC_ENABLE reset value
                    restored; after two discarded periods, four lane 0 periods
                    each equal the stated ratio of the guide value times the
                    source period, exact in ps. Positive probes in the same
                    line: RING_OSC_ENABLE reads the written word and
                    MODULE_ENABLE reads 1 while the field is clear, and after
                    the restore RING_OSC_ENABLE reads its reset value and the
                    DIVIDE readback is the guide value.
Ring wiring leg, the last leg, with the graded window closed, AUTOTUNE_ENABLE 0 and
MODULE_ENABLE 1. ``esrc_ring_ctrl_probe_o`` taps the enable and detune inputs of the
ring oscillator array, which ``entropy_source`` drives (architecture.adoc:73). Each
expected value is the written word; an X or Z on a graded bit fails.
  CHK-RING-EN       the 12 noise ring enables equal RING_OSC_ENABLE.ENABLE for all
                    ones, 0 and each word with one bit set (entropy_source.rdl:563).
  CHK-RING-DETUNE   part=noise: the 12 noise ring detunes equal RING_OSC_TUNE.DETUNE
                    for the same words (entropy_source.rdl:579). part=shared: the
                    shared ring detune is 0 with SAMPLE_CLK_DETUNE 0, 1 for each
                    of the 12 words with one bit set, and 0 again
                    (entropy_source.rdl:585, "when any bit is set"); DETUNE is all
                    ones at the two 0 steps and 0 at the 1 steps, so a shared detune
                    that follows DETUNE fails.
  CHK-RING-SHARED-EN the shared ring enable is 0 with SAMPLE_CLK_ENABLE 0, 1 for each of
                    the 12 words with one bit set, and 0 again (entropy_source.rdl:569,
                    "when any bit is set"), with ENABLE at the opposite value in the
                    same way.
                    In all three checks each register reads back the written word.
                    Control: CTRL-RING-WIRING reads AUTOTUNE_ENABLE 0 before the leg
                    (DETUNE acts only then) and the reset values of both registers
                    after it.

Logged only: INFO-ESRC-ANY-FAIL-GEN, ALERT_SUMMARY_FAIL_COUNTS before and after
each burst (no text states whether a generator failure counts in it).
INFO-TUNE-DETUNE-AFTER, the probe bit k before each
autotune burst and after its clean gap (no text states the detune value after the
failure ends).
INFO-SCLK-ONE-ENABLE, with the graded window closed: only one of
CTRL.MODULE_ENABLE and RING_OSC_ENABLE.ENABLE bit 0 is cleared, the lane 0 edges
are counted for four old periods, a new divide is written, the enable is
restored and the lane periods are logged against the new and old ratio. The
guide names the whole ``RING_OSC_ENABLE.ENABLE`` field (CHK-SCLK-GUIDE); no text
states whether ``MODULE_ENABLE`` alone or one bit of that field disables a
generator.

Functional coverage (owner code of this leaf, docs/SEP_FCOV.adoc): the
tuning bins are held by the sampler and sampled only when the pass label
``esrc_tune_pass`` rises, which the leaf writes after every check and control
of the tuning legs passed. In shard 2 the manual and ignored legs are set-up
only, so the window opens at the first burst, and only when CTRL-TUNE-SETUP is
seen. ``cp_div_ratio`` holds the lane periods of the window that follows a
passed CHK-SCLK-DIV of the same value, and samples them only when bit 1 of
``esrc_tune_pass`` rises, which the leaf writes after the in-window CHK-SCLK-DIV
of that value passes. The window does not open again after the first FAIL or
missing control of the run.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, Event, First, NextTimeStep, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_bit_watch import SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_edge_timer import SepEdgeTimer
from env.sep_esrc_pattern_noise import (
    NUM_LANES,
    Balanced,
    EsrcStrobeTimeout,
    LanePattern,
    SepEsrcPatternNoise,
    Stuck,
    balanced_lanes,
    describe,
)
from env.sep_fcov_gate import (
    ESRC_TUNE_PASS_SCLK,
    close_graded_window,
    open_graded_window,
    set_esrc_tune_pass,
)
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from env.sep_trial_wait import TrialTimeout
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, sym
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_alert_seq import IRQ_AGG_IDX
from seq_lib.sep_esrc_clean_start_seq import SepEsrcCleanStart, SepEsrcLeafSetup

TEST = "sep_esrc_autotune_detune_test"

BASELINE_PARK = ("otbn", "aes", "hmac", "kmac", "abr")
WINDOWS = (256, 512, 2048)
GAPS = (2, 3, 4)
DETUNE_BITS = (1 << NUM_LANES) - 1

# Clocks between a DETUNE write and the probe sample. No spec states this
# latency, so 4 is a DV choice; a slower DETUNE-to-probe path leaves the probe
# unequal to the written mask and fails CHK-TUNE-MANUAL rather than passing.
PROBE_SETTLE = 4
PERIOD_STROBES = 8

# Clocks the pass label stays 1, so the sampler sees its rise on a clk_i edge.
LABEL_HOLD_CLK = 2

# Lane words of the ring wiring leg: all ones, 0, then each lane alone.
RING_WORDS = (DETUNE_BITS, 0, *(1 << j for j in range(NUM_LANES)))
# (wanted shared ring input, SAMPLE_CLK_* field, noise lane field) of each shared-ring
# step: the noise lane field is at the opposite value.
RING_SHARED_STEPS = (
    ("0", 0, DETUNE_BITS),
    *(("1", 1 << j, 0) for j in range(NUM_LANES)),
    ("0", 0, DETUNE_BITS),
)

# CHK-TUNE-TOGGLE: least clk_i cycles between two changes of the lane detune.
TOGGLE_MIN_HOLD_CLK = 2

# CHK-SCLK-DIV. architecture.adoc:75: SAMPLE_CLK_DIVIDE 0 to 5 select division by
# 1, 2, 4, 8, 16 and 32 (in that order, entropy_source.rdl:674); a value outside
# 0-5 selects divide-by-4.
DIV_RATIOS = (1, 2, 4, 8, 16, 32)
DIV_OTHER_RATIO = 4
SCLK_DISCARD = 2  # lane periods dropped after the re-enable (mux and divider settle)
SCLK_GRADE = 4  # consecutive lane periods graded per value with the window closed
# Lane periods graded inside the window; the sampler needs two matching periods
# before a rising edge samples (cov/sv/sep_fcov.sv, cp_div_ratio).
SCLK_HOLD = 3
SRC_GRADE = 4  # periods of entropy_rosc_sample_clk_i in CTRL-SCLK-SRC
# Bound of an edge wait: this factor times the time of the edges at the largest
# stated ratio, so a lane at a wrong ratio still logs its periods.
SCLK_BOUND_FACTOR = 2
# Old lane periods held with one generator enable clear in the one-enable step.
SCLK_ONE_HOLD = 4
ONE_ENABLES = ("module", "ring")

# Shards (env/sep_shard.py). Each shard boots once.
# 1: the manual, off and ignored legs and burst 1, which gives the controls of the
#    manual and off grades, then the sample-clock divide leg.
# 2: the manual and ignored legs again as set-up, outside the graded window, so the
#    bursts start from the same AUTOTUNE_ENABLE and DETUNE values as in the whole
#    leaf, then bursts 1, 2 and 3 after that one AUTOTUNE_ENABLE rise, then the
#    ring wiring leg.
SHARD_EVIDENCE = {
    1: (
        "CHK-TUNE-MANUAL",
        "CHK-TUNE-IGNORED",
        "CHK-TUNE-AUTO",
        "CHK-TUNE-TOGGLE",
        "CHK-TUNE-OFF",
        "CHK-TUNE-IRQ",
        "CHK-TUNE-PIC16",
        "CHK-TUNE-OFF-NOIRQ",
        "CHK-TUNE-W1C",
        "CHK-SCLK-DIV",
        "CHK-SCLK-GUIDE",
    ),
    2: (
        "CHK-TUNE-AUTO",
        "CHK-TUNE-TOGGLE",
        "CHK-TUNE-IRQ",
        "CHK-TUNE-PIC16",
        "CHK-TUNE-W1C",
        "CHK-RING-EN",
        "CHK-RING-DETUNE",
        "CHK-RING-SHARED-EN",
    ),
}


def _addr(reg: str) -> int:
    return sym(f"ENTROPY_SOURCE_{reg}_REG_ADDR")


def _fmask(reg: str, field: str) -> int:
    return ENTROPY_SOURCE.fields(reg)[field]["bm"]


def _fbp(reg: str, field: str) -> int:
    return ENTROPY_SOURCE.fields(reg)[field]["bp"]


A_CTRL = _addr("CTRL")
A_INTR_STATUS = _addr("INTR_STATUS")
A_INTR_ENABLE = _addr("INTR_ENABLE")
A_INTR_TEST = _addr("INTR_TEST")
A_RING_OSC_TUNE = _addr("RING_OSC_TUNE")
A_ALERT_THRESHOLD = _addr("ALERT_THRESHOLD")
A_RING_OSC_CTRL = _addr("RING_OSC_CTRL")
A_RING_OSC_ENABLE = _addr("RING_OSC_ENABLE")
REG_DIV0 = "GENERATOR_0_SAMPLE_CLK_CONFIG"
A_DIV0 = _addr(REG_DIV0)
A_ANY_FAIL = _addr("ALERT_SUMMARY_FAIL_COUNTS")

M_INTR_ALL = ENTROPY_SOURCE.mask("INTR_ENABLE")
M_INTR_STATUS = ENTROPY_SOURCE.mask("INTR_STATUS")
M_AUTOTUNE_FAIL = _fmask("INTR_STATUS", "AUTOTUNE_FAIL")
M_AUTOTUNE_EN = _fmask("INTR_ENABLE", "AUTOTUNE_FAIL")
M_PF = _fmask("INTR_STATUS", "PERSISTENT_FAILURE")
M_PF_EN = _fmask("INTR_ENABLE", "PERSISTENT_FAILURE")
M_PF_TEST = _fmask("INTR_TEST", "PERSISTENT_FAILURE")
M_DETUNE = _fmask("RING_OSC_TUNE", "DETUNE")
BP_DETUNE = _fbp("RING_OSC_TUNE", "DETUNE")
M_MODULE_ENABLE = _fmask("CTRL", "MODULE_ENABLE")
M_SELECT = _fmask("RING_OSC_CTRL", "SAMPLE_CLK_SELECT")
BP_SELECT = _fbp("RING_OSC_CTRL", "SAMPLE_CLK_SELECT")
M_RING_OSC_ENABLE = ENTROPY_SOURCE.mask("RING_OSC_ENABLE")
M_DIVIDE = _fmask(REG_DIV0, "SAMPLE_CLK_DIVIDE")
M_ANY_FAIL = _fmask("ALERT_SUMMARY_FAIL_COUNTS", "ANY_FAIL_COUNT")
BP_DIVIDE = _fbp(REG_DIV0, "SAMPLE_CLK_DIVIDE")
DIVIDE_MAX = M_DIVIDE >> BP_DIVIDE
DIVIDE_RESET = ENTROPY_SOURCE.fields(REG_DIV0)["SAMPLE_CLK_DIVIDE"]["reset"]
# Lane 0 is the only lane whose sample clock the bench taps (esrc_sample_clk_lane0_o).
LANE0 = 0x1
SELECT_RESET = ENTROPY_SOURCE.fields("RING_OSC_CTRL")["SAMPLE_CLK_SELECT"]["reset"]
ENABLE_RESET = ENTROPY_SOURCE.fields("RING_OSC_ENABLE")["ENABLE"]["reset"]
# The lane 0 source select written once: the reset value with bit 0 clear.
SELECT_EXT0 = SELECT_RESET & ~LANE0
RING_OSC_ENABLE_RESET = ENTROPY_SOURCE.value("RING_OSC_ENABLE")
M_AUTOTUNE_ENABLE = _fmask("CTRL", "AUTOTUNE_ENABLE")
# Bit 0 of the generator status is the repetition-count failure (architecture.adoc:127).
GEN_REP_BIT = 0x1


def _gen_status_addr(k: int) -> int:
    return _addr(f"GENERATOR_{k}_HEALTH_STATUS")


def _gen_status_mask(k: int) -> int:
    return ENTROPY_SOURCE.mask(f"GENERATOR_{k}_HEALTH_STATUS")


def div_ratio(v: int) -> int:
    """The stated division of SAMPLE_CLK_DIVIDE value ``v`` (architecture.adoc:75)."""
    return DIV_RATIOS[v] if v < len(DIV_RATIOS) else DIV_OTHER_RATIO


def _periods(times: list[int]) -> list[int]:
    return [b - a for a, b in zip(times, times[1:])]


def _hex_bits(bits: str) -> str:
    """``bits`` in hex, or as they are when one of them is not 0 or 1."""
    if any(c not in "01" for c in bits):
        return bits
    return f"0x{int(bits, 2):0{-(-len(bits) // 4)}x}"


@dataclass(frozen=True)
class Plan:
    seed: int
    lane: int
    window: int
    gaps: tuple[int, int, int]
    m1: int
    m2: int
    m3: int
    balanced: tuple[Balanced, ...]
    div_order: tuple[int, ...]
    div_other: int
    one_enable: str
    div_v2: int
    div_guide: int

    @property
    def m3c(self) -> int:
        return ~self.m3 & DETUNE_BITS

    @property
    def div_values(self) -> tuple[int, ...]:
        return (*self.div_order, self.div_other)

    def describe(self) -> str:
        return (
            f"lane={self.lane} window={self.window} gaps={list(self.gaps)} "
            f"m1=0x{self.m1:03x} m2=0x{self.m2:03x} m3=0x{self.m3:03x} m3c=0x{self.m3c:03x} "
            f"{describe(self.balanced)} divide={list(self.div_values)} "
            f"one_enable={self.one_enable} divide_v2={self.div_v2} "
            f"divide_guide={self.div_guide}"
        )


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    lane = rng.randrange(NUM_LANES)
    window = rng.choice(WINDOWS)
    gaps = tuple(rng.choice(GAPS) for _ in range(3))
    m1 = 0
    while m1 == 0:
        m1 = rng.getrandbits(NUM_LANES)
    m2 = 0
    while m2 == 0 or m2 == m1:
        m2 = rng.getrandbits(NUM_LANES)
    m3 = 0
    while m3 in (0, DETUNE_BITS, m2):
        m3 = rng.getrandbits(NUM_LANES)
    balanced = tuple(balanced_lanes(rng))
    div_order = list(range(len(DIV_RATIOS)))
    rng.shuffle(div_order)
    # The value before div_other is not at DIV_OTHER_RATIO, so a lane that keeps its
    # last divide on an out-of-range value fails CHK-SCLK-DIV.
    if DIV_RATIOS[div_order[-1]] == DIV_OTHER_RATIO:
        div_order.insert(0, div_order.pop())
    # The first divide write differs from the reset value, so a write that is not
    # stored leaves the readback and the ratio at the reset state and fails.
    if div_order[0] == DIVIDE_RESET:
        div_order[0], div_order[1] = div_order[1], div_order[0]
    div_other = rng.randrange(len(DIV_RATIOS), DIVIDE_MAX + 1)
    one_enable = rng.choice(ONE_ENABLES)
    div_v2 = rng.choice(
        [v for v in range(len(DIV_RATIOS)) if DIV_RATIOS[v] != div_ratio(div_other)]
    )
    # The lane runs at the ratio of div_other or of div_v2 after the one-enable step
    # (INFO-SCLK-ONE-ENABLE logs which), so the guide ratio differs from both.
    div_guide = rng.choice(
        [
            v
            for v in range(len(DIV_RATIOS))
            if DIV_RATIOS[v] not in (DIV_RATIOS[div_v2], div_ratio(div_other))
        ]
    )
    return Plan(
        seed,
        lane,
        window,
        gaps,  # type: ignore[arg-type]
        m1,
        m2,
        m3,
        balanced,
        tuple(div_order),
        div_other,
        one_enable,
        div_v2,
        div_guide,
    )


class _Esrc(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"


def _now_ps() -> int:
    return int(get_sim_time("ps"))


@pyuvm.test()
class sep_esrc_autotune_detune_test(sep_base_test):
    """Manual detune, the ignored mask under autotune, the toggle and AUTOTUNE_FAIL."""

    required_evidence = (
        "CHK-TUNE-MANUAL",
        "CHK-TUNE-IGNORED",
        "CHK-TUNE-AUTO",
        "CHK-TUNE-TOGGLE",
        "CHK-TUNE-OFF",
        "CHK-TUNE-IRQ",
        "CHK-TUNE-PIC16",
        "CHK-TUNE-OFF-NOIRQ",
        "CHK-TUNE-W1C",
        "CHK-SCLK-DIV",
        "CHK-SCLK-GUIDE",
        "CHK-RING-EN",
        "CHK-RING-DETUNE",
        "CHK-RING-SHARED-EN",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        shard = sep_shard(self, SHARD_EVIDENCE)
        await self.bring_up_no_cpu(park=BASELINE_PARK)
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)

        seed = self.random_seed()
        plan = draw_plan(seed)
        self.plan = plan
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.chk = SepChkLog(self, TEST, seed)
        self.esrc = _Esrc(self)
        self.clk = SepBitWatch(dut.rst_ni, {"rst_ni": 0}, name="clk_count").start()
        self.noise = SepEsrcPatternNoise(logger=self.logger)
        self.noise.start(plan.balanced)
        self.setup = SepEsrcLeafSetup(self, self.swrst, self.noise)
        self.p = self.setup.period()

        mark = await self._trng_reset()
        cs = SepEsrcCleanStart(
            self,
            self.noise,
            plan.balanced,
            window=plan.window,
            ctrl_fields={"AUTOTUNE_ENABLE": 0},
            extra_writes=(
                (A_ALERT_THRESHOLD, ENTROPY_SOURCE.value("ALERT_THRESHOLD", THRESHOLD=0)),
            ),
        )
        await cs.run(release_mark=mark)
        self.p = await self.setup.measure_period(self.chk, PERIOD_STROBES)
        await self.setup.wait_boot_done(self.esrc, plan.window)
        self.line_live = await self._line_live()

        self.timer = SepEdgeTimer(dut.esrc_detune_o, name="esrc_detune_o").start()
        # Time from each autotune burst start to the first change of probe bit k.
        self.first_toggle_ps: list[int] = []
        # Start of the span before the next autotune burst in which probe bit k stays.
        self.quiet_since_ps = _now_ps()
        set_esrc_tune_pass(False, self.logger)

        grades = shard in (None, 1)
        if grades:
            open_graded_window(TEST, self.logger)
        manual = await self._manual_leg()
        off = await self._off_leg() if grades else None
        ignored = await self._ignored_leg(manual)
        if not grades and self._ctrl(
            "TUNE-SETUP",
            not ignored["reason"]
            and len(ignored["probes"]) == 2
            and tuple(ignored["readbacks"]) == (plan.m3, plan.m3c)
            and all(rb == mask for mask, rb, _ in manual["rows"]),
            reason=ignored["reason"] or "none",
            manual_regs=",".join(f"0x{rb:03x}" for _, rb, _ in manual["rows"]),
            ignored_regs=",".join(f"0x{rb:03x}" for rb in ignored["readbacks"]) or "na",
        ):
            open_graded_window(TEST, self.logger)
        bursts = {None: (0, 1, 2), 1: (0,), 2: (0, 1, 2)}[shard]
        toggles: list[int | None] = []
        for i in bursts:
            toggles.append(await self._auto_burst(i))
        close_graded_window(self.logger)
        await self._clear_status(clear_autotune=True)

        self.chk.info(
            "TUNE-TOGGLES",
            lane=plan.lane,
            toggles=",".join("na" if t is None else str(t) for t in toggles),
        )
        if grades:
            ctrl_auto_toggle = any(t for t in toggles if t is not None)
            self._grade_manual(manual, off, ctrl_auto_toggle)
            self._grade_off(off, ctrl_auto_fail=self.auto_fail_seen)
            self._grade_ignored(ignored, manual)
        await self._release_tune_bins()

        if grades:
            await self._sclk_div_leg()

        await self.timer.stop()
        if shard in (None, 2):
            await self._ring_wiring_leg()
        await self.noise.stop()
        await self.clk.stop()
        self.chk.finish()

    # --- grading wrappers and the pass label -------------------------------------
    def _ok(self, name: str, cond: bool, **fields) -> bool:
        """``SepChkLog.ok``; a FAIL is recorded, then the graded window closes."""
        res = self.chk.ok(name, cond, **fields)
        if not cond:
            close_graded_window(self.logger)
        return res

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """``SepChkLog.ctrl``; a missing control is recorded, then the graded window closes."""
        res = self.chk.ctrl(name, cond, **fields)
        if not cond:
            close_graded_window(self.logger)
        return res

    async def _release_tune_bins(self) -> None:
        """Pulse the pass label of the held tuning bins when every grade so far passed.

        The sampler holds the cp_detune_mode, cp_detune_lane and cp_autotune hits
        of the window and samples them only on the rise of the label. The label
        rises only after the checks and controls of this shard's tuning legs have
        all passed, so a run with any FAIL or missing control samples none of them.
        """
        failures = self.chk.failures
        self.chk.info("TUNE-BIN-RELEASE", released=failures == 0, failures=failures)
        if failures:
            return
        set_esrc_tune_pass(True, self.logger)
        await ClockCycles(cocotb.top.clk_i, LABEL_HOLD_CLK)
        set_esrc_tune_pass(False, self.logger)

    # --- bus, waits and probes ------------------------------------------------
    def _pic16(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << IRQ_AGG_IDX)
        return (vec >> IRQ_AGG_IDX) & 1

    async def _line_live(self) -> bool:
        """CTRL-TUNE-PIC16-LIVE, then INTR_ENABLE = AUTOTUNE_FAIL only for every leg."""
        wr, rd = self.esrc._wr, self.esrc._rd
        await wr(A_INTR_ENABLE, M_PF_EN)
        await wr(A_INTR_TEST, M_PF_TEST)
        pf_set = await rd(A_INTR_STATUS) & M_PF
        line_set = self._pic16()
        await wr(A_INTR_STATUS, M_PF)
        pf_clr = await rd(A_INTR_STATUS) & M_PF
        line_clr = self._pic16()
        await wr(A_INTR_ENABLE, M_AUTOTUNE_EN)
        en_rb = await rd(A_INTR_ENABLE) & M_INTR_ALL
        return self._ctrl(
            "TUNE-PIC16-LIVE",
            pf_set == M_PF
            and line_set == 1
            and pf_clr == 0
            and line_clr == 0
            and en_rb == M_AUTOTUNE_EN,
            pf_set=int(bool(pf_set)),
            pic16_set=line_set,
            pf_after_clear=int(bool(pf_clr)),
            pic16_after_clear=line_clr,
            intr_enable=f"0x{en_rb:08x}",
            want_intr_enable=f"0x{M_AUTOTUNE_EN:08x}",
        )

    async def _probe(self) -> int:
        await ClockCycles(cocotb.top.clk_i, PROBE_SETTLE)
        return self.rd_known(cocotb.top.esrc_detune_o)

    def _word_bound(self, count: int) -> int:
        # The stimulus word count plus at most one window (never above 2x the
        # count), converted to clocks with the measured strobe period.
        return (count + min(count, self.plan.window)) * self.p + 64

    async def _words(self, count: int, what: str) -> None:
        bound = self._word_bound(count)
        try:
            await self.noise.wait_words(count, bound)
        except EsrcStrobeTimeout as exc:
            raise TrialTimeout(what, bound) from exc

    async def _trng_reset(self) -> int:
        """TRNG bit of SW_RESET_N 0 then 1 (SepEsrcLeafSetup). A timeout raises."""
        mark = await self.setup.trng_reset()
        # Common rule "ESRC interrupt status": the eight defined INTR_ENABLE bits set.
        await self.esrc._wr(A_INTR_ENABLE, M_INTR_ALL)
        return mark

    async def _write_detune(self, mask: int) -> int:
        await self.esrc._wr(A_RING_OSC_TUNE, ENTROPY_SOURCE.value("RING_OSC_TUNE", DETUNE=mask))
        return (await self.esrc._rd(A_RING_OSC_TUNE) & M_DETUNE) >> BP_DETUNE

    async def _write_autotune(self, on: int) -> None:
        await self.esrc._wr(
            A_CTRL, ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=1, AUTOTUNE_ENABLE=on)
        )

    async def _reads(self) -> tuple[int, int, int]:
        """(AUTOTUNE_FAIL, GENERATOR_k_HEALTH_STATUS field bits, INTR_STATUS)."""
        k = self.plan.lane
        intr = await self.esrc._rd(A_INTR_STATUS) & M_INTR_STATUS
        gen = await self.esrc._rd(_gen_status_addr(k)) & _gen_status_mask(k)
        return int(bool(intr & M_AUTOTUNE_FAIL)), gen, intr

    async def _clear_status(self, *, clear_autotune: bool) -> None:
        k = self.plan.lane
        gen = await self.esrc._rd(_gen_status_addr(k)) & _gen_status_mask(k)
        if gen:
            await self.esrc._wr(_gen_status_addr(k), gen)
        if clear_autotune:
            await self.esrc._wr(A_INTR_STATUS, M_AUTOTUNE_FAIL)

    def _burst_lanes(self) -> list[LanePattern]:
        lanes: list[LanePattern] = list(self.plan.balanced)
        lanes[self.plan.lane] = Stuck(1)
        return lanes

    async def _burst(self, gap: int, what: str) -> tuple[int, int, int]:
        """One window of stuck1 on lane k, then ``gap`` clean windows.

        Returns the times in ps of the burst start, the settle point and the gap
        end. The lane-byte control covers the burst and the gap.
        """
        W = self.plan.window
        any_fail_before = await self._any_fail()
        c0, m0 = self.noise.byte_control()
        self.noise.byte_check(True)
        t0 = _now_ps()
        self.noise.set_lanes(self._burst_lanes())
        try:
            # The new patterns apply at the next strobe; W strobes later W stuck words ran.
            await self._words(1, f"{what}_start")
            await self._words(W - 1, f"{what}_stuck")
            self.noise.set_lanes(self.plan.balanced)
            # The next strobe samples the last stuck word, so the last window that can
            # hold a stuck sample ends W strobes from here. One strobe more is the
            # allowance for the path to the probe; no specification states that latency.
            await self._words(W + 1, f"{what}_settle")
            t_settle = _now_ps()
            await self._words((gap - 1) * W, f"{what}_gap")
        finally:
            self.noise.byte_check(False)
            c1, m1 = self.noise.byte_control()
            self._ctrl(
                "NOISE-BYTES",
                m1 - m0 == 0 and c1 - c0 > 0,
                leg=what,
                compared=c1 - c0,
                mismatched=m1 - m0,
            )
        t1 = _now_ps()
        self.chk.info(
            "ESRC-ANY-FAIL-GEN",
            leg=what,
            lane=self.plan.lane,
            any_fail_before=any_fail_before,
            any_fail_after=await self._any_fail(),
        )
        return t0, t_settle, t1

    async def _any_fail(self) -> int:
        return (await self.esrc._rd(A_ANY_FAIL) & M_ANY_FAIL) >> _fbp(
            "ALERT_SUMMARY_FAIL_COUNTS", "ANY_FAIL_COUNT"
        )

    # --- legs --------------------------------------------------------------------
    async def _manual_leg(self) -> dict:
        plan = self.plan
        rows = []
        for mask in (plan.m1, 0, plan.m2):
            rb = await self._write_detune(mask)
            probe = await self._probe()
            rows.append((mask, rb, probe))
        return {"rows": rows}

    async def _off_leg(self) -> dict:
        plan = self.plan
        pre_fail, pre_gen, _ = await self._reads()
        self._ctrl(
            "TUNE-OFF",
            pre_fail == 0 and pre_gen == 0,
            pre_autotune_fail=pre_fail,
            pre_gen_status=f"0x{pre_gen:02x}",
        )
        out: dict = {"pre_fail": pre_fail, "pre_gen": pre_gen, "reason": ""}
        try:
            t0, _, t1 = await self._burst(plan.gaps[0], "off")
        except TrialTimeout as exc:
            out["reason"] = f"timeout:{exc.what} bound={exc.bound}"
            return out
        changes = [c for c in self.timer.since(t0, until_ps=t1) if c.t_ps > t0]
        after = await self._probe()
        fail, gen, intr = await self._reads()
        out.update(
            changes=len(changes), after=after, fail=fail, gen=gen, intr=intr, pic16=self._pic16()
        )
        out.update(await self._disabled_source())
        await self._clear_status(clear_autotune=False)
        return out

    async def _disabled_source(self) -> dict:
        """With INTR_ENABLE = AUTOTUNE_FAIL only, pulse PERSISTENT_FAILURE and clear it.

        The status bit sets with its enable clear and PIC source 16 stays 0
        (entropy_source.rdl:193-194, :212-243; hw/sys/sep/doc/interrupts.adoc:110-112).
        """
        wr, rd = self.esrc._wr, self.esrc._rd
        await wr(A_INTR_TEST, M_PF_TEST)
        pf_intr = await rd(A_INTR_STATUS) & M_INTR_STATUS
        pic16_disabled = self._pic16()
        await wr(A_INTR_STATUS, M_PF)
        pf_clr = await rd(A_INTR_STATUS) & M_INTR_STATUS
        return {
            "pf_set": int(bool(pf_intr & M_PF)),
            "pf_intr": pf_intr,
            "pic16_disabled": pic16_disabled,
            "pf_clr": int(bool(pf_clr & M_PF)),
            "pic16_clr": self._pic16(),
        }

    async def _ignored_leg(self, manual: dict) -> dict:
        W = self.plan.window
        out: dict = {"reason": ""}
        await self._write_autotune(1)
        p0 = await self._probe()
        t_p0 = _now_ps()
        self.quiet_since_ps = t_p0
        probes = []
        readbacks = []
        try:
            for mask in (self.plan.m3, self.plan.m3c):
                readbacks.append(await self._write_detune(mask))
                await self._words(W, "ignored_window")
                probes.append(await self._probe())
        except TrialTimeout as exc:
            out["reason"] = f"timeout:{exc.what} bound={exc.bound}"
        t_end = _now_ps()
        changes = [c for c in self.timer.since(t_p0, until_ps=t_end) if c.t_ps > t_p0]
        out.update(
            p0=p0, probes=probes, readbacks=readbacks, changes=len(changes), span_ps=t_end - t_p0
        )
        return out

    async def _auto_burst(self, i: int) -> int | None:
        """Burst i+1 of the failure leg. Returns the toggle count of probe bit k."""
        plan = self.plan
        k = plan.lane
        pre_fail, pre_gen, _ = await self._reads()
        self._ctrl(
            "TUNE-AUTO",
            pre_fail == 0 and pre_gen == 0,
            burst=i + 1,
            pre_autotune_fail=pre_fail,
            pre_gen_status=f"0x{pre_gen:02x}",
        )
        detune_before = await self._probe()
        try:
            t0, t_settle, t1 = await self._burst(plan.gaps[i], f"auto{i + 1}")
        except TrialTimeout as exc:
            reason = f"timeout:{exc.what} bound={exc.bound}"
            for name in ("TUNE-TOGGLE", "TUNE-AUTO", "TUNE-IRQ", "TUNE-PIC16", "TUNE-W1C"):
                self._ok(name, False, lane=k, burst=i + 1, reason=reason)
            await self._clear_status(clear_autotune=True)
            self.quiet_since_ps = _now_ps()
            return None
        edges = self._bit_changes(t0, t1, k)
        toggles = len(edges)
        if edges:
            self.first_toggle_ps.append(edges[0] - t0)
        quiet = self.quiet_since_ps
        outside = [t for t in self._bit_changes(quiet, t0, k) if quiet < t < t0]
        settled = self._bit_changes(t_settle, t1, k)
        self.quiet_since_ps = t1
        sys_ps = self._sys_ps()
        holds = [(b - a) // sys_ps for a, b in zip(edges, [*edges[1:], t1])]
        min_hold = min(holds, default=None)
        xz = self.timer.xz_episodes(quiet, until_ps=t1)
        moved = [
            j
            for j in range(NUM_LANES)
            if j != k
            and (
                self.timer.rises(t0, until_ps=t1, bit=j) or self.timer.falls(t0, until_ps=t1, bit=j)
            )
        ]
        self._ok(
            "TUNE-TOGGLE",
            toggles >= 1
            and not moved
            and not outside
            and not settled
            and not xz
            and min_hold is not None
            and min_hold >= TOGGLE_MIN_HOLD_CLK,
            lane=k,
            burst=i + 1,
            changes_ge1=toggles >= 1,
            others_unchanged=not moved,
            toggles=toggles,
            moved_lanes=moved or "none",
            changes_outside=len(outside),
            outside_ps=t0 - quiet,
            changes_settled=len(settled),
            settled_ps=t1 - t_settle,
            xz_episodes=len(xz),
            min_hold_clk="na" if min_hold is None else min_hold,
            want_min_hold_clk=TOGGLE_MIN_HOLD_CLK,
        )
        fail, gen, intr = await self._reads()
        line = self._pic16()
        detune_after = await self._probe()
        if fail:
            self.auto_fail_seen = True
        self._ok(
            "TUNE-AUTO",
            fail == 1 and bool(gen & GEN_REP_BIT),
            lane=k,
            burst=i + 1,
            autotune_fail=fail,
            gen_bit0=gen & GEN_REP_BIT,
            gen_status=f"0x{gen:02x}",
        )
        self._ok("TUNE-IRQ", fail == 1, lane=k, burst=i + 1, autotune_fail=fail)
        self._ok(
            "TUNE-PIC16",
            fail == 1 and line == 1,
            lane=k,
            burst=i + 1,
            pic16=line,
            expect_pic16=1,
            autotune_fail=fail,
            intr_status=f"0x{intr:08x}",
            want_intr_enable=f"0x{M_AUTOTUNE_EN:08x}",
        )
        self.chk.info(
            "TUNE-DETUNE-AFTER",
            lane=k,
            burst=i + 1,
            bit_k_before=(detune_before >> k) & 1,
            bit_k_after=(detune_after >> k) & 1,
            detune_before=f"0x{detune_before:03x}",
            detune_after=f"0x{detune_after:03x}",
        )
        await self._clear_status(clear_autotune=False)
        mid = await self.esrc._rd(A_INTR_STATUS) & M_INTR_STATUS
        await self.esrc._wr(A_INTR_STATUS, M_AUTOTUNE_FAIL)
        cleared = await self.esrc._rd(A_INTR_STATUS) & M_INTR_STATUS
        line = self._pic16()
        self._ctrl(
            "TUNE-W1C",
            bool(mid & M_AUTOTUNE_FAIL),
            burst=i + 1,
            autotune_fail_before=fail,
            autotune_fail_after_gen_clear=int(bool(mid & M_AUTOTUNE_FAIL)),
        )
        self._ok(
            "TUNE-W1C",
            not cleared & M_AUTOTUNE_FAIL and line == 0,
            lane=k,
            burst=i + 1,
            autotune_fail=int(bool(cleared & M_AUTOTUNE_FAIL)),
            pic16=line,
            intr_status=f"0x{cleared:08x}",
        )
        return toggles

    def _bit_changes(self, since_ps: int, until_ps: int, bit: int) -> list[int]:
        """Times in ps of every change of probe ``bit`` from ``since_ps`` to ``until_ps``."""
        t = self.timer
        return sorted(
            t.rises(since_ps, until_ps=until_ps, bit=bit)
            + t.falls(since_ps, until_ps=until_ps, bit=bit)
        )

    auto_fail_seen = False

    # --- grading -----------------------------------------------------------------
    def _grade_manual(self, manual: dict, off: dict, ctrl_auto_toggle: bool) -> None:
        plan = self.plan
        rows = manual["rows"]
        follow = all(rb == mask and probe == mask for mask, rb, probe in rows)
        ctrl_off_bit0 = bool(off.get("gen", 0) & GEN_REP_BIT)
        self._ctrl("TUNE-MANUAL", ctrl_auto_toggle, ctrl_auto_toggle=ctrl_auto_toggle)
        self._ctrl("TUNE-MANUAL", ctrl_off_bit0, ctrl_off_gen_bit0=ctrl_off_bit0)
        fields = {
            "detune_reg": ",".join(f"0x{rb:03x}" for _, rb, _ in rows),
            "probe": ",".join(f"0x{p:03x}" for _, _, p in rows),
            "written": ",".join(f"0x{m:03x}" for m, _, _ in rows),
            "after_fail": f"0x{off['after']:03x}" if "after" in off else "na",
            "off_changes": off.get("changes", "na"),
            "ctrl_auto_toggle": ctrl_auto_toggle,
            "ctrl_off_gen_bit0": ctrl_off_bit0,
        }
        if off["reason"]:
            fields["reason"] = off["reason"]
        still = not off["reason"] and off.get("changes") == 0 and off.get("after") == plan.m2
        self._ok("TUNE-MANUAL", follow and still, **fields)

    def _grade_off(self, off: dict, *, ctrl_auto_fail: bool) -> None:
        self._ctrl("TUNE-OFF", ctrl_auto_fail, ctrl_auto_fail=ctrl_auto_fail)
        fields = {
            "lane": self.plan.lane,
            "gen_status": f"0x{off['gen']:02x}" if "gen" in off else "na",
            "autotune_fail": off.get("fail", "na"),
            "ctrl_auto_fail": ctrl_auto_fail,
        }
        if off["reason"]:
            fields["reason"] = off["reason"]
        ok = not off["reason"] and off.get("fail") == 0 and bool(off.get("gen", 0) & GEN_REP_BIT)
        self._ok("TUNE-OFF", ok, **fields)
        live = ctrl_auto_fail and self.line_live
        self._ctrl("TUNE-OFF-NOIRQ", live, ctrl_auto_fail=ctrl_auto_fail, line_live=self.line_live)
        pf_set = off.get("pf_set", "na")
        if not off["reason"]:
            self._ctrl(
                "TUNE-OFF-NOIRQ",
                pf_set == 1,
                pf_disabled_set=pf_set,
                intr_status_pf=f"0x{off['pf_intr']:08x}" if "pf_intr" in off else "na",
            )
        noirq = {
            "lane": self.plan.lane,
            "autotune_fail": off.get("fail", "na"),
            "pic16": off.get("pic16", "na"),
            "intr_status": f"0x{off['intr']:08x}" if "intr" in off else "na",
            "pf_disabled_set": pf_set,
            "pic16_disabled": off.get("pic16_disabled", "na"),
            "pf_after_clear": off.get("pf_clr", "na"),
            "pic16_after_clear": off.get("pic16_clr", "na"),
            "want_intr_enable": f"0x{M_AUTOTUNE_EN:08x}",
        }
        if off["reason"]:
            noirq["reason"] = off["reason"]
        quiet = (
            not off["reason"]
            and off.get("fail") == 0
            and off.get("pic16") == 0
            and off.get("pic16_disabled") == 0
            and off.get("pf_clr") == 0
            and off.get("pic16_clr") == 0
        )
        self._ok("TUNE-OFF-NOIRQ", quiet, **noirq)

    def _grade_ignored(self, ign: dict, manual: dict) -> None:
        plan = self.plan
        p0 = ign["p0"]
        probes = ign["probes"]
        changes = ign["changes"]
        span_ps = ign["span_ps"]
        # A healthy failing-noise burst changes bit k within this time; the leg
        # must be at least that long for zero changes to mean anything.
        need_ps = max(self.first_toggle_ps, default=None)
        span_ok = need_ps is not None and span_ps >= need_ps
        self._ctrl(
            "TUNE-IGNORED",
            span_ok,
            span_ps=span_ps,
            first_toggle_ps=self.first_toggle_ps or "na",
        )
        readbacks = ign["readbacks"]
        written = (plan.m3, plan.m3c)
        fields = {
            "detune_written": f"0x{plan.m3:03x},0x{plan.m3c:03x}",
            "detune_regs": ",".join(f"0x{rb:03x}" for rb in readbacks) or "na",
            "p0": f"0x{p0:03x}",
            "probe": ",".join(f"0x{p:03x}" for p in probes) or "na",
            "changes_after_p0": changes,
            "span_ps": span_ps,
            "ctrl_manual_probe": f"0x{manual['rows'][-1][2]:03x}",
        }
        if ign["reason"]:
            fields["reason"] = ign["reason"]
        ok = (
            not ign["reason"]
            and len(probes) == 2
            and all(p == p0 for p in probes)
            and changes == 0
            and tuple(readbacks) == written
        )
        self._ok("TUNE-IGNORED", ok, **fields)

    # --- sample-clock divide leg -----------------------------------------------
    def _src_ps(self) -> int:
        """Period of ``entropy_rosc_sample_clk_i`` the bench drives (env/sep_env_cfg.py)."""
        return round(self.cfg.entropy_clk_period_ns * 1000)

    def _sys_ps(self) -> int:
        """Period of ``clk_i`` the bench drives (env/sep_env_cfg.py)."""
        return round(self.cfg.sys_clk_period_ns * 1000)

    def _edge_bound(self, edges: int) -> int:
        """clk_i cycles for ``edges`` rising edges at the largest stated ratio, with margin."""
        span_ps = (edges + 1) * max(DIV_RATIOS) * self._src_ps() * SCLK_BOUND_FACTOR
        return -(-span_ps // self._sys_ps())

    async def _rises(self, sig, count: int) -> list[int]:
        """Times in ps of the next ``count`` rising edges of ``sig``, within a bound.

        Fewer than ``count`` times come back when the bound expires; the caller
        grades the count.
        """
        times: list[int] = []
        done = Event()

        async def collect() -> None:
            while len(times) < count:
                await RisingEdge(sig)
                times.append(_now_ps())
            done.set()

        task = cocotb.start_soon(collect())
        await First(done.wait(), ClockCycles(cocotb.top.clk_i, self._edge_bound(count)))
        if not done.is_set():
            task.cancel()
        return list(times)

    async def _write_divide(self, v: int, *, select: bool) -> None:
        """SAMPLE_CLK_DIVIDE of lane 0 = ``v`` (and the lane 0 source select when
        ``select``) with the generator disabled: CTRL.MODULE_ENABLE and
        RING_OSC_ENABLE.ENABLE bit 0 clear (architecture.adoc:75), then both back on."""
        wr = self.esrc._wr
        await wr(A_CTRL, ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=0, AUTOTUNE_ENABLE=0))
        await wr(
            A_RING_OSC_ENABLE, ENTROPY_SOURCE.value("RING_OSC_ENABLE", ENABLE=ENABLE_RESET & ~LANE0)
        )
        if select:
            await wr(
                A_RING_OSC_CTRL,
                ENTROPY_SOURCE.value("RING_OSC_CTRL", SAMPLE_CLK_SELECT=SELECT_EXT0),
            )
        await wr(A_DIV0, ENTROPY_SOURCE.value(REG_DIV0, SAMPLE_CLK_DIVIDE=v))
        # The spec does not name the enable that disables a generator; the leg
        # clears both and reads both back.
        rd = self.esrc._rd
        module_enable = int(bool(await rd(A_CTRL) & M_MODULE_ENABLE))
        ring = await rd(A_RING_OSC_ENABLE) & M_RING_OSC_ENABLE
        self._ctrl(
            "SCLK-DISABLE",
            module_enable == 0 and not ring & LANE0,
            v=v,
            module_enable=module_enable,
            ring_osc_enable=f"0x{ring:06x}",
        )
        await wr(A_RING_OSC_ENABLE, RING_OSC_ENABLE_RESET)
        await wr(A_CTRL, ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=1, AUTOTUNE_ENABLE=0))

    async def _sclk_div_leg(self) -> None:
        """CHK-SCLK-DIV for every drawn divide value of lane 0."""
        src_ps = self._src_ps()
        src = await self._rises(cocotb.top.entropy_rosc_sample_clk_i, SRC_GRADE + 1)
        src_periods = _periods(src)
        self._ctrl(
            "SCLK-SRC",
            len(src_periods) == SRC_GRADE and all(p == src_ps for p in src_periods),
            period_ps=",".join(str(p) for p in src_periods) or "none",
            want_ps=src_ps,
        )
        for i, v in enumerate(self.plan.div_values):
            await self._sclk_one(v, select=i == 0, src_ps=src_ps)
        await self._sclk_one_enable(src_ps)
        await self._sclk_guide(src_ps)

    async def _sclk_one_enable(self, src_ps: int) -> None:
        """INFO-SCLK-ONE-ENABLE: clear only one generator enable of lane 0, count
        the lane edges while it is clear, write a new divide, restore the enable
        and measure the lane period. The graded window is closed."""
        plan = self.plan
        wr, rd = self.esrc._wr, self.esrc._rd
        v_before = (await rd(A_DIV0) & M_DIVIDE) >> BP_DIVIDE
        want_old = div_ratio(v_before) * src_ps
        want_new = div_ratio(plan.div_v2) * src_ps
        if plan.one_enable == "module":
            await wr(A_CTRL, ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=0, AUTOTUNE_ENABLE=0))
        else:
            await wr(
                A_RING_OSC_ENABLE,
                ENTROPY_SOURCE.value("RING_OSC_ENABLE", ENABLE=ENABLE_RESET & ~LANE0),
            )
        lane = cocotb.top.esrc_sample_clk_lane0_o
        edges = 0

        async def count() -> None:
            nonlocal edges
            while True:
                await RisingEdge(lane)
                edges += 1

        counter = cocotb.start_soon(count())
        await ClockCycles(cocotb.top.clk_i, -(-SCLK_ONE_HOLD * want_old // self._sys_ps()))
        counter.cancel()
        await wr(A_DIV0, ENTROPY_SOURCE.value(REG_DIV0, SAMPLE_CLK_DIVIDE=plan.div_v2))
        if plan.one_enable == "module":
            await wr(A_CTRL, ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=1, AUTOTUNE_ENABLE=0))
        else:
            await wr(A_RING_OSC_ENABLE, RING_OSC_ENABLE_RESET)
        v_after = (await rd(A_DIV0) & M_DIVIDE) >> BP_DIVIDE
        periods = _periods(await self._rises(lane, SCLK_DISCARD + SCLK_GRADE + 1))[SCLK_DISCARD:]
        self.chk.info(
            "SCLK-ONE-ENABLE",
            which=plan.one_enable,
            v_before=v_before,
            v_after=v_after,
            lane_edges_while_disabled=edges,
            period_ps_after=",".join(str(p) for p in periods) or "none",
            want_ps_new=want_new,
            want_ps_old=want_old,
        )

    async def _sclk_guide(self, src_ps: int) -> None:
        """CHK-SCLK-GUIDE: the divide change of the programming guide on lane 0, with
        RING_OSC_ENABLE.ENABLE clear and MODULE_ENABLE set. The graded window is closed."""
        v = self.plan.div_guide
        wr, rd = self.esrc._wr, self.esrc._rd
        ring_off = ENTROPY_SOURCE.value("RING_OSC_ENABLE", ENABLE=0)
        await wr(A_RING_OSC_ENABLE, ring_off)
        en_rb = await rd(A_RING_OSC_ENABLE) & M_RING_OSC_ENABLE
        men_rb = int(bool(await rd(A_CTRL) & M_MODULE_ENABLE))
        await wr(A_DIV0, ENTROPY_SOURCE.value(REG_DIV0, SAMPLE_CLK_DIVIDE=v))
        await wr(A_RING_OSC_ENABLE, RING_OSC_ENABLE_RESET)
        restore_rb = await rd(A_RING_OSC_ENABLE) & M_RING_OSC_ENABLE
        restore_want = RING_OSC_ENABLE_RESET & M_RING_OSC_ENABLE
        div_rb = (await rd(A_DIV0) & M_DIVIDE) >> BP_DIVIDE
        want = div_ratio(v) * src_ps
        lane = cocotb.top.esrc_sample_clk_lane0_o
        periods = _periods(await self._rises(lane, SCLK_DISCARD + SCLK_GRADE + 1))[SCLK_DISCARD:]
        ring_want = ring_off & M_RING_OSC_ENABLE
        probes_ok = (
            en_rb == ring_want and restore_rb == restore_want and men_rb == 1 and div_rb == v
        )
        self.chk.ok(
            "SCLK-GUIDE",
            probes_ok and len(periods) == SCLK_GRADE and all(p == want for p in periods),
            v=v,
            ratio=div_ratio(v),
            period_ps=",".join(str(p) for p in periods) or "none",
            want_ps=want,
            ring_osc_enable_off_rb=f"0x{en_rb:06x}",
            ring_osc_enable_off_want=f"0x{ring_want:06x}",
            ring_osc_enable_restore_rb=f"0x{restore_rb:06x}",
            ring_osc_enable_restore_want=f"0x{restore_want:06x}",
            module_enable_rb=men_rb,
            divide_rb=div_rb,
            src_ps=src_ps,
        )

    async def _sclk_one(self, v: int, *, select: bool, src_ps: int) -> None:
        rd = self.esrc._rd
        await self._write_divide(v, select=select)
        div_rb = (await rd(A_DIV0) & M_DIVIDE) >> BP_DIVIDE
        sel_rb = (await rd(A_RING_OSC_CTRL) & M_SELECT) >> BP_SELECT
        en_rb = await rd(A_RING_OSC_ENABLE) & M_RING_OSC_ENABLE
        men_rb = int(bool(await rd(A_CTRL) & M_MODULE_ENABLE))
        ratio = div_ratio(v)
        want = ratio * src_ps
        lane = cocotb.top.esrc_sample_clk_lane0_o
        rises = await self._rises(lane, SCLK_DISCARD + SCLK_GRADE + 1)
        periods = _periods(rises)[SCLK_DISCARD:]
        probes_ok = (
            div_rb == v and sel_rb == SELECT_EXT0 and en_rb == RING_OSC_ENABLE_RESET and men_rb == 1
        )
        fields = {
            "v": v,
            "ratio": ratio,
            "period_ps": ",".join(str(p) for p in periods) or "none",
            "want_ps": want,
            "divide_rb": div_rb,
            "select_rb": f"0x{sel_rb:03x}",
            "select_want": f"0x{SELECT_EXT0:03x}",
            "ring_osc_enable_rb": f"0x{en_rb:06x}",
            "ring_osc_enable_want": f"0x{RING_OSC_ENABLE_RESET:06x}",
            "module_enable_rb": men_rb,
            "src_ps": src_ps,
        }
        ok = probes_ok and len(periods) == SCLK_GRADE and all(p == want for p in periods)
        if not self._ok("SCLK-DIV", ok, phase="closed", **fields):
            return
        # The window stays closed after the first FAIL or missing control of the run.
        if self.chk.failures:
            return
        # One more graded instance of the same value inside the window: the
        # sampler holds the bin at a lane edge after two matching periods and
        # samples it only on the label written after this grade passes.
        open_graded_window(TEST, self.logger)
        held = _periods(await self._rises(lane, SCLK_HOLD + 1))
        close_graded_window(self.logger)
        ok = self._ok(
            "SCLK-DIV",
            len(held) == SCLK_HOLD and all(p == want for p in held),
            phase="window",
            v=v,
            ratio=ratio,
            period_ps=",".join(str(p) for p in held) or "none",
            want_ps=want,
        )
        if ok and set_esrc_tune_pass(True, self.logger, bits=ESRC_TUNE_PASS_SCLK):
            await ClockCycles(cocotb.top.clk_i, LABEL_HOLD_CLK)
            set_esrc_tune_pass(False, self.logger, bits=ESRC_TUNE_PASS_SCLK)

    # --- ring wiring leg ---------------------------------------------------------
    async def _ring_step(self, reg: str, **fields: int) -> tuple[bool, str, str]:
        """Write ``reg``, then return (readback equals the written word, readback,
        the 26 bits of ``esrc_ring_ctrl_probe_o``, MSB first)."""
        addr, mask = _addr(reg), ENTROPY_SOURCE.mask(reg)
        value = ENTROPY_SOURCE.value(reg, **fields)
        await self.esrc._wr(addr, value)
        # The probe is combinational from the register, as esrc_detune_o is.
        await ClockCycles(cocotb.top.clk_i, PROBE_SETTLE)
        await ReadOnly()
        probe = cocotb.top.esrc_ring_ctrl_probe_o.value
        bits = getattr(probe, "binstr", None) or str(probe)
        await NextTimeStep()
        rb = await self.esrc._rd(addr) & mask
        return rb == value & mask, f"0x{rb:06x}", bits.strip()

    def _grade_ring(self, name: str, part: str, field: slice, rows: list) -> None:
        """Grade ``field`` of the probe of each row (want bits, step result)."""
        got = [bits[field] for _, (_, _, bits) in rows]
        self.chk.ok(
            name,
            all(ok and g == want for g, (want, (ok, _, _)) in zip(got, rows)),
            part=part,
            want=[_hex_bits(want) for want, _ in rows],
            probe=[_hex_bits(g) for g in got],
            bad_steps=[i for i, (g, (want, _)) in enumerate(zip(got, rows)) if g != want],
            reg=[rb for _, (_, rb, _) in rows],
            bad_regs=[i for i, (_, (ok, _, _)) in enumerate(rows) if not ok],
        )

    async def _ring_wiring_leg(self) -> None:
        """CHK-RING-EN, CHK-RING-DETUNE and CHK-RING-SHARED-EN at the ring array inputs."""
        rd = self.esrc._rd
        await self._write_autotune(0)
        autotune = int(bool(await rd(A_CTRL) & M_AUTOTUNE_ENABLE))

        # Probe bits [25] shared detune, [24] shared enable, [23:12] noise detune,
        # [11:0] noise enable; the string has bit 25 first.
        def lanes(word: int) -> str:
            return f"{word:0{NUM_LANES}b}"

        rows = [(lanes(w), await self._ring_step("RING_OSC_ENABLE", ENABLE=w)) for w in RING_WORDS]
        self._grade_ring("RING-EN", "noise", slice(14, 26), rows)

        rows = [
            (want, await self._ring_step("RING_OSC_ENABLE", SAMPLE_CLK_ENABLE=s, ENABLE=n))
            for want, s, n in RING_SHARED_STEPS
        ]
        self._grade_ring("RING-SHARED-EN", "shared", slice(1, 2), rows)
        enable = await self._ring_step("RING_OSC_ENABLE")

        rows = [(lanes(w), await self._ring_step("RING_OSC_TUNE", DETUNE=w)) for w in RING_WORDS]
        self._grade_ring("RING-DETUNE", "noise", slice(2, 14), rows)
        rows = [
            (want, await self._ring_step("RING_OSC_TUNE", SAMPLE_CLK_DETUNE=s, DETUNE=n))
            for want, s, n in RING_SHARED_STEPS
        ]
        self._grade_ring("RING-DETUNE", "shared", slice(0, 1), rows)
        tune = await self._ring_step("RING_OSC_TUNE")

        self.chk.ctrl(
            "RING-WIRING",
            autotune == 0 and enable[0] and tune[0],
            autotune_enable=autotune,
            ring_osc_enable_restored=enable[1],
            ring_osc_tune_restored=tune[1],
        )
