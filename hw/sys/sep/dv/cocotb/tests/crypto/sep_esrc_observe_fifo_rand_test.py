# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC noise and BIW observe FIFOs: ungated capture, lane select, flush, overflow, lock.

Contract (``hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc``, ``NOISE_OBS_CTRL``,
``NOISE_OBS_STATUS``, ``NOISE_OBS_RDATA``, ``BIW_OBS_CTRL``, ``BIW_OBS_STATUS``,
``INTR_STATUS``, ``FIPS_LOCK``; ``hw/ip/entropy_source/doc/architecture.adoc``,
Entropy Source):
  * The noise observe FIFO sees the stream before the boot gate; the BIW observe
    FIFO captures after startup (architecture.adoc:42-43, :183, :187).
  * ``LANE_SEL`` 0 to 11 selects the lane, other values select lane 0, and a lane
    change flushes (entropy_source.adoc:825). A word holds 32 LSB-first
    pre-decorrelator samples of the selected lane (entropy_source.adoc:851).
  * A ``FLUSH`` write discards the buffered words (entropy_source.adoc:827).
  * A word offered while full is discarded and sets ``NOISE_OBS_OVERFLOW`` or
    ``BIW_OBS_OVERFLOW``, which clear by write-one (entropy_source.adoc:134, :136).
    The observe FIFOs use the same FIFO as the output FIFO (architecture.adoc:190),
    whose overflow is a write discarded while full (entropy_source.rdl:129): a full
    observe FIFO keeps its words and discards the incoming word.
  * ``FIPS_LOCK.LOCK`` prevents changes of both ``RAW_ENABLE`` fields
    (entropy_source.rdl:926, :987, :1034; architecture.adoc:240-242).

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense of a TEST_DEV image
with ``SIP_DIS`` = ``SYS_DIS`` = 0, ``+esrc_noise_force``. ``SW_RESET_N`` baseline 0x20. Every set-up selects the
external sample clock on every lane, so the stuck-at values reach the noise
observe samples on both simulators. A lane value z is applied through the ESRC
noise-source stuck-at inject (``esrc_noise_stuck_en_i``/``esrc_noise_stuck_val_i``,
docs/SEP_TB_ARCH.adoc) and, with the same value, through ``esrc_noise_ext_i``; the
inject is released at each set-up and at the end of the leaf.

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): the order of the 16 ``LANE_SEL`` values (every write changes the
effective lane), z per lane change (both values; drawn for every change and set
to 1 at the changes to 12 to 15), the flush
lane, its z and the words f before the flush, the words k at the lock moment,
z of each lock pass, the lane and bits of the sample-clock sequence leg, the
lane-0 ``LANE_SEL`` value 12 to 15 of the same-lane write, the bits of the
overflow sequence, and the first word of the ring-output leg (not 0, not all ones). In the overflow sequence bit k is the complement of bit k - 1 at
each sample edge k that lands on a ``clk_i`` rising edge; the set of these edges
comes from the window timing and the ``clk_i`` period, not from the seed.

Sample-clock sequence leg (``hw/ip/entropy_source/doc/architecture.adoc:75``: a
flop on the sampling clock, then a two-stage synchronizer into ``clk_i``). The
lane divides its sample clock by 1 (``GENERATOR_<lane>_SAMPLE_CLK_CONFIG`` = 0),
so its sampling flop takes each rising edge of ``entropy_rosc_sample_clk_i``.
The leaf stops that clock, sets ``RAW_ENABLE`` 1 on the lane, then restarts the
clock at ``8 x clk_i + 2 ps`` (not a multiple of the ``clk_i`` period), so the
first sample edge after the restart is bit 0 of the first word. Every sample edge
lies 150 ps or more from each ``clk_i`` edge. The stuck-at inject drives bit k of
the sequence for sample edge k: the leaf writes it after edge k - 1, and the
inject takes it at the next ``clk_i`` falling edge, before edge k. The leaf stops
the clock after the last edge. Sequence: 5 words of seeded bits, with bit 8 of
each word the complement of bit 7 (the named pair ``SEQ_PAIR``) and bit 159 the
complement of bit 158, so a single lost or repeated sample among samples 0 to 158
changes a graded bit or the word count.

Checkers:
  CHK-OBS-UNGATED   failing startup: BOOT_PHASE_DONE 0 and noise LEVEL > 0, with the
                    capture enabled after the repetition test has failed. Controls:
                    HEALTH_TEST_STATUS bit 0 reads 1 before the capture is enabled
                    (CTRL-OBS-UNGATED-FAIL), and BIW LEVEL 0 in the same trial with
                    the BIW RAW_ENABLE read back 1 after the wait, before it is
                    cleared: with a lost enable the level is 0 whether or not the
                    boot gate is closed. The
                    first noise word must come within LATENCY_FACTOR word times of the
                    enable, a word time being 32 sample clocks, and the noise LEVEL is
                    read less than WINDOW strobes after the TRNG reset release
                    (CTRL-OBS-UNGATED), so inside the health window that failed: a path
                    that closes on the failure and lets a word through at the window
                    wrap fails.
  CHK-OBS-LANE      LEVEL falls at an effective lane change; words 2 to 8 of the change
                    equal the lane value, and with the lane at the opposite value
                    the second word equals that value.
  CHK-OBS-PACK      the first word after each lane change equals the lane value in all
                    32 bits.
  CHK-OBS-FLUSH     no word from before a FLUSH or a lane change is popped after it;
                    with the sample clock stopped across a FLUSH, LEVEL reads 0 right
                    after the FLUSH (entropy_source.adoc:827: it discards the buffered
                    words). A lane change lowers LEVEL.
  CHK-OBS-OVERFLOW  plateau D = 64; the overflow bit reads 0 at LEVEL 64, before a further
                    word, and 1 less than 1.5 word times later (one word time: 64 clk_i
                    for BIW, architecture.adoc:108; 32 sample clocks for noise,
                    entropy_source.rdl:1076); LEVEL D after two fill times; W1C clears.
                    D: the observe FIFOs use the same FIFO as the 64-entry output FIFO
                    (architecture.adoc:190, :147).
                    Controls: the overflow bit reads 0 before the leg and 1 after
                    the drain, before the write-one; the bit read at LEVEL 64 ends less
                    than one word time after the issue of the last LEVEL read below 64.
  CHK-OBS-LOCK      locked at 1: L + 2 words delivered, last two noise words equal the
                    lane value; a FLUSH with old words of z and words of 1 - z buffered
                    and the sample clock stopped gives LEVEL 0, and every word popped
                    after it equals the word of 1 - z (no kept word); locked at 0:
                    after a write of RAW_ENABLE 1 that the lock refuses, LEVEL
                    stays 0. That write must get a B response of any code; the
                    code is logged as ``INFO-LOCK0-RESP`` and is not graded.
                    Control: the noise write also carries a LANE_SEL of 12 to 15,
                    which the lock does not hold and which keeps lane 0; it reads
                    back as written, so the write reached the register.
                    BIW_OBS_CTRL has no second field, so for the BIW FIFO the B
                    response is the only sign of arrival.
  CHK-OBS-OFF       both RAW_ENABLE fields 0, the module running after the boot phase:
                    both LEVELs read 0 after a hold of 256 strobes and at least 4 x
                    the measured first-word time of each FIFO (entropy_source.adoc:792,
                    :828: ``RAW_ENABLE`` enables the capture).
                    Control: both fields and both LEVELs read 0 before the hold.
  CHK-OBS-SEQ       sample-clock sequence leg: LEVEL is 5 after the last edge, and word w
                    equals sequence bits 32w to 32w + 31, LSB first (entropy_source.adoc:851;
                    one sample per sample edge, architecture.adoc:75).
                    Controls: divide 0 and external clock on the lane, LEVEL 0 and
                    RAW_ENABLE 1 before the first edge, the lane's synchronized bit holds
                    the preamble value.
  CHK-SYNC-DEPTH    same leg: at each sample edge k, counted in cocotb on ``clk_i``
                    rising edges, ``esrc_noise_bit_o[lane]`` (``u_generator.noise_bit``)
                    equals bit k at the 2nd ``clk_i`` rising edge after the edge, and
                    still holds the previous bit at the 1st where bit k differs from it
                    (architecture.adoc:75).
                    Control: every sample edge lies at least 150 ps from each ``clk_i``
                    rising and falling edge, measured.
  CHK-OBS-NOISE-TO-DECOR same leg, with the noise force released on the lane: on
                    every ``clk_i`` rising edge the leg watches, the decorrelator input
                    ``esrc_decor_noise_o[lane]`` (``u_decorrelator.noise_i``) equals
                    the synchronized bit ``esrc_noise_bit_o[lane]``
                    (``u_generator.noise_bit``): the synchronized sample enters the
                    decorrelator (architecture.adoc:75, :108, :110-112). The two taps
                    are the two ends of one connection, so the check fails only on a
                    connectivity fault or a force that does not release. The count
                    of compared clocks must be above 0.
  CHK-OBS-MAIN      with ``SHA256_WHITENING_ENABLE`` = 0, over 256 decorrelator strobes
                    with both observe paths on: the ``esrc_compress_vld_o`` words come at
                    the same clocks of the window as over 256 strobes with both off
                    (entropy_source.rdl ``NOISE_OBS_CTRL``: "Copy-only: the main
                    datapath is unaffected"; ``BIW_OBS_CTRL``: "without disturbing
                    the main datapath"); each of the two windows takes 256 x
                    (``SAMPLE_CLK_DIV`` + 1) ``clk_i`` cycles (architecture.adoc:108);
                    and the span from the last capture-off strobe to the end of the
                    window, with both RAW_ENABLE writes in it, takes
                    (``SAMPLE_CLK_DIV`` + 1) cycles per strobe and holds one word
                    per strobe (entropy_source.rdl ``SHA256_WHITENING_ENABLE``:
                    "When clear, BIW words pass directly to the FIFO").
                    Controls: two windows with capture off give the same word clocks, at
                    least one word, and the same 256 x (``SAMPLE_CLK_DIV`` + 1) cycles;
                    both observe LEVELs are above 0 after the on window.
  CHK-OBS-OVF-KEEP  after the sample-clock sequence leg, the same lane takes
                    FIFO_DEPTH_MAX + 2 words of a seeded sequence with the noise
                    observe FIFO empty and nothing popped: the edges driven equal the
                    sequence length, LEVEL is 64, NOISE_OBS_OVERFLOW is 1,
                    BIW_OBS_OVERFLOW is 0 in the same read (no BIW word is captured,
                    entropy_source.rdl:157), 64 words pop, and popped words 0 to 63
                    equal written words 0 to 63 (the two last words are the
                    discarded ones). Words are compared at
                    sample offset 0 (32 LSB-first samples per word,
                    entropy_source.rdl:1076), so a sample lost or repeated before or
                    inside the kept words fails the compare. The sample period
                    walks the sample edges across the clk_i period, and at each edge
                    k that lands on a clk_i rising edge in the same time step, bit k
                    is the complement of bit k - 1: a lost or repeated sample at that
                    edge changes a compared bit on every seed. Controls: both
                    overflow bits 0 before the first sample; for this sequence the kept
                    words differ from the 64 popped words of a FIFO that discards its two
                    oldest words; CTRL-OBS-OVF-CLK-EDGE:
                    the measured sample edges at 0 ps from a clk_i rising edge are
                    the predicted set, at least one, each inside kept words 1 to 63
                    and with bit k unequal to bit k - 1.
  CHK-OBS-POP-LEVEL with RAW_ENABLE read back 0 on both observe FIFOs after the overflow
                    leg (capture stops, architecture.adoc:183, :187): each
                    NOISE_OBS_RDATA / BIW_OBS_RDATA pop lowers that FIFO's LEVEL by
                    exactly 1 (entropy_source.rdl NOISE_OBS_RDATA, BIW_OBS_RDATA:
                    "Returns and removes"), for every pop of the drain. In the same
                    drain each pop moves RPTR to RPTR + 1 mod 64, WPTR keeps its
                    value, and (WPTR - RPTR) mod 64 equals LEVEL mod 64 at every
                    status read (NOISE_OBS_STATUS, BIW_OBS_STATUS WPTR and RPTR; the
                    observe FIFOs use the same 64-entry FIFO as the output FIFO,
                    architecture.adoc:190, :147).
  CHK-OBS-BIW-DRAIN same drain: the BIW observe FIFO reads LEVEL 64 before the first
                    pop and reads LEVEL 0 after exactly 64 pops (architecture.adoc:190,
                    :147: the same 64-entry FIFO as the output FIFO).
Coincident-access legs, on the sequence lane with the sample clock stopped between
steps. Bits come from a second ``SepSeededRng`` stream (run seed XOR ``COIN_SALT``):
words a, a2, b and c, each unequal to the others, to 0 and to 0xFFFFFFFF, and the
fill value z. Every attempt and leg starts with the same restart: capture off, a lane
change and back, FIFO empty, capture on, then word a2 in and out. The word moves RPTR
off 0 where a lane change clears it, so a FLUSH that keeps RPTR fails; ``rptr_before``
on the control lines logs RPTR and is not required (no text states what a lane change
does to the pointers). A NOISE_OBS_CTRL write is issued on the AXI master itself, and the
32nd sample edge of word b is placed d ``clk_i`` after it.
  CTRL-OBS-RAW-OFF-STIM  the RAW_ENABLE=0 write is aimed at the strobe of the 32nd
                    sample: d is bisected from -3 to the measured B latency of the
                    write, and the leg keeps the first d with no word next to a d - 1
                    with one word. "No word" selects d and is not a graded result: no
                    text states the clock on which RAW_ENABLE=0 takes effect. A lane
                    change restarts the packer before every attempt (entropy_source.rdl
                    LANE_SEL), so the result does not depend on the partly packed word.
  OBS-RAW-OFF-WORDS at that d, RAW_ENABLE set again and 32 samples of c: logs the
                    popped words. No text states whether clearing RAW_ENABLE discards
                    the samples already packed, so the words are not graded.
                    Control ``CTRL-OBS-RAW-OFF-WORDS``: 31 + 1 and 32 sample edges
                    and an OKAY write. LEVEL after the aim is logged, not required: a
                    DUT that keeps the packed samples can hold a word there.
  CHK-OBS-FLUSH-PUSH with word a buffered, a FLUSH write at the same d (aimed to put the
                    32nd sample of b on the FLUSH cycle), then 32 samples of c: the
                    popped words are c alone, or b then c, so no buffered word is left, and
                    LEVEL reads 0 after the pops (entropy_source.rdl FLUSH:
                    discards buffered words).
                    INFO-OBS-FLUSH-PUSH-WORD logs LEVEL after the FLUSH and whether
                    word b was kept: no text states the fate of a word completed in
                    the FLUSH cycle. Control: LEVEL 1 before. Negative control
                    ``+sep_neg_esrc_obs_flush_push``: the aimed write has FLUSH 0.
  CHK-OBS-FLUSH-FULL the same with the FIFO full of words of z (64 words of z,
                    2048 sample edges) and NOISE_OBS_OVERFLOW cleared: the popped
                    words are c alone, or b then c.
                    INFO-OBS-FLUSH-FULL-WORD logs NOISE_OBS_OVERFLOW after the FLUSH
                    (no text states whether a word offered in the FLUSH cycle of a
                    full FIFO overflows). Controls: LEVEL 64 and overflow 0 before.
                    Negative control ``+sep_neg_esrc_obs_flush_full``: FLUSH 0.
  CTRL-OBS-FLUSH-POP-STIM a FLUSH write and a NOISE_OBS_RDATA read issued s ``clk_i``
                    apart on the AXI master, with word a buffered: the read returns a
                    up to and in the FLUSH cycle and not after it. s is bisected from
                    -24 to 24, and the leg keeps the last s that returns a next to an
                    s + 1 that does not. LEVEL is 1 before every attempt.
  CHK-OBS-FLUSH-POP at that s with words a and a2 buffered: LEVEL 0 and
                    (WPTR - RPTR) mod 64 = 0 after the pair; 32 samples of c then give
                    LEVEL 1 and (WPTR - RPTR) mod 64 = 1, the pop returns c, then
                    LEVEL 0 and (WPTR - RPTR) mod 64 = 0, and INTR_STATUS.FIFO_ERROR is
                    0 (FLUSH and NOISE_OBS_RDATA in entropy_source.rdl;
                    architecture.adoc:190-192). INFO-OBS-FLUSH-POP-RDATA logs the data
                    of the read in the FLUSH cycle. CTRL-OBS-FLUSH-POP-AIM: that read
                    returns the head word a, so it did not land after the FLUSH cycle.
                    Negative control
                    ``+sep_neg_esrc_obs_flush_pop``: the write has FLUSH 0, so a2
                    stays.
  CHK-OBS-FLUSH-POP-EMPTY the same at the same s with the FIFO empty. Control: LEVEL 0
                    and RAW_ENABLE 0 before, and RAW_ENABLE 1 after: the FLUSH write
                    also sets it, so the readback shows that the write landed. A
                    FLUSH of an empty FIFO has no stated effect, so none is claimed.
                    Negative controls ``+sep_neg_esrc_obs_flush_pop_empty=<v>``,
                    one per part of the check:
                    ``fresh`` (also the bare plusarg): 31 samples of c, so LEVEL 0
                    and no word after the fresh samples.
                    ``flush``: 32 samples of c before the LEVEL read after the pair,
                    then one pop, so LEVEL 1 after the pair.
                    ``word``: the complement of c as the fresh samples, so the popped
                    word is not c.
                    ``end``: 32 samples of c after the pop, so LEVEL 1 at the end.
                    ``error``: an INTR_TEST.FIFO_ERROR write before the INTR_STATUS
                    read, so FIFO_ERROR reads 1 (cleared after the read).
  CTRL-OBS-COIN-CLEAN before the legs, the stopped sample clock has no edge and
                    NOISE_OBS_OVERFLOW and FIFO_ERROR read 0 after a write-one.
Ring-output leg, after every leg that reads noise and with the noise driver stopped.
``esrc_ring_noise_en_i``/``esrc_ring_noise_val_i`` force the noise output port of the
ring oscillator array. ``esrc_noise_ext_i`` carries the complement of each word, so a
readback that takes the forced decorrelator input fails. The stuck-at inject is off and
every lane selects the external sample clock.
  CHK-RING-NOISE-LANE ``esrc_noise_bit_o`` equals the driven word in all 12 bits, for
                    a drawn word and its complement (phase=drive), the 12 words with
                    one bit set (phase=one_hot) and the 12 words with one bit clear
                    (phase=one_cold): ring i reaches the synchronized bit of lane i
                    and of no other lane (architecture.adoc:73, :75, :98). An X or Z on a
                    lane fails. Each word is read once, after two periods of the
                    sample clock divided by 32 and the synchronizer clocks; the
                    latency is not graded.
                    Controls: CTRL-RING-NOISE-STIM reads SAMPLE_CLK_SELECT 0 and
                    counts the sample clock edges of every wait. CTRL-RING-NOISE-RELEASE,
                    with the noise rings disabled so that their outputs hold steady
                    (doc/integrator/src/smu-sep.adoc:185-186): the drawn word is driven
                    and released, then its complement; the bits read each word
                    while it is driven, and the same known bits after both releases,
                    so the inject holds no lane.
Logged only: ``INFO-OBS-EMPTY-READ`` logs, as the last observe FIFO access of the leaf and
for both observe FIFOs at LEVEL 0 with capture off, RDATA and LEVEL, WPTR and RPTR before and
after one RDATA read (no text states the result of a read of an empty observe FIFO).
``INFO-FAST``
logs the lost and repeated samples of a 64-bit sequence at a sample period of
``2 x clk_i + 2 ps`` (no stated maximum sample rate). Its control ``CTRL-OBS-FAST``:
64 sample edges, ``RAW_ENABLE`` reads 1 and LEVEL reads 0 before the window.
``OBS-LANESEL-SAME`` logs LEVEL before and after a ``LANE_SEL`` write that keeps lane 0
(the ``LANE_SEL`` text flushes on a lane change, the ``FLUSH`` text on a ``LANE_SEL``
change; they disagree here). Its control ``CTRL-OBS-LANESEL-SAME``: LEVEL is at least 4
before the write, and ``LANE_SEL`` reads back as written.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from math import ceil

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, Edge, Event, First, NextTimeStep, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog
from env.sep_esrc_pattern_noise import (
    NUM_LANES,
    Balanced,
    EsrcStrobeTimeout,
    SepEsrcPatternNoise,
    Stuck,
    balanced_lanes,
    describe,
)
from env.sep_fabric_common import resp_name
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, sym
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_bringup_seq import (
    ESRC_ALERT_THRESHOLD,
    ESRC_BIW_OBS_CTRL,
    ESRC_CTRL,
    ESRC_DECORRELATOR_CTRL,
    ESRC_FIFO_CTRL,
    ESRC_FIPS_LOCK,
    ESRC_HEALTH_TEST_STATUS,
    ESRC_INTR_ENABLE,
    ESRC_INTR_STATUS,
    ESRC_INTR_TEST,
    ESRC_MAIN_SM_STATUS,
    ESRC_RING_OSC_CTRL,
    ESRC_RING_OSC_ENABLE,
)
from seq_lib.sep_esrc_clean_start_seq import (
    BYPASS_ALL,
    LATENCY_FACTOR,
    RESET_WINDOW,
    SepEsrcCleanStart,
    SepEsrcLeafSetup,
)

TEST = "sep_esrc_observe_fifo_rand_test"

ESRC_NOISE_OBS_CTRL = sym("ENTROPY_SOURCE_NOISE_OBS_CTRL_REG_ADDR")
ESRC_NOISE_OBS_STATUS = sym("ENTROPY_SOURCE_NOISE_OBS_STATUS_REG_ADDR")
ESRC_NOISE_OBS_RDATA = sym("ENTROPY_SOURCE_NOISE_OBS_RDATA_REG_ADDR")
ESRC_BIW_OBS_STATUS = sym("ENTROPY_SOURCE_BIW_OBS_STATUS_REG_ADDR")
ESRC_BIW_OBS_RDATA = sym("ENTROPY_SOURCE_BIW_OBS_RDATA_REG_ADDR")

PARK = ("otbn", "aes", "hmac", "kmac", "abr")
# Reset value of HEALTH_TEST_WINDOW_SIZE.SIZE, in strobes (entropy_source.rdl:332).
WINDOW = RESET_WINDOW
LANE_SEL_VALUES = 16
# entropy_source.adoc:825: values 0 to 11 select the lane, other values lane 0.
LANE_SEL_SAME_AS_0 = (0, 12, 13, 14, 15)
LANE_SEL_LANES = tuple(range(1, NUM_LANES))
WORDS_BEFORE_CHANGE = 4
WORDS_AFTER_CHANGE = 8
# Words of the complement value per lane; the first may hold samples from before it.
FLIP_WORDS = 2
FLUSH_NEW_WORDS = 2
LOCK_EXTRA_POPS = 2
LOCK_FLUSH_WORDS = 4
LOCK0_WAIT_FACTOR = 4
UNGATED_WAIT_FACTOR = 4
# Reset value of HEALTH_TEST_CTRL.REPETITION_LIMIT, in strobes.
REPETITION_LIMIT = ENTROPY_SOURCE.fields("HEALTH_TEST_CTRL")["REPETITION_LIMIT"]["reset"]
HT_FAIL_BOUND_FACTOR = 8
# Decorrelator strobes per main-chain window.
MAIN_STROBES = 256
# Strobes of the capture-off leg: eight observe words of 32 samples.
OFF_STROBES = 8 * 32
# The capture-off hold also spans this many first-word times of each FIFO, measured
# in the ungated trials of the same seed (test parameter).
OFF_WORD_FACTOR = 4
DRAW_TRIES = 16
# Fail-safe bound of a drain loop, not a depth contract: more pops than this fail the
# leaf. The RDL LEVEL field is 7 bits (6:0).
FIFO_DEPTH_MAX = 64
ALL_ONES = 0xFFFF_FFFF
# Observe FIFO depth: the observe FIFOs use the same FIFO as the output FIFO
# (hw/ip/entropy_source/doc/architecture.adoc:190), which holds 64 entries (:147).
OBS_FIFO_DEPTH = 64
# Words of the overflow sequence: two more than the drain bound.
OVF_SEQ_WORDS = FIFO_DEPTH_MAX + 2
# Sample offset of a packed observe word against its 32-sample boundary: a word holds
# 32 LSB-first samples (hw/ip/entropy_source/regs/entropy_source.rdl:1076).
PACK_OFFSETS = (0,)

# Sample-clock sequence leg (test parameters).
SCLK = "entropy_rosc_sample_clk_i"
SEQ_WORDS = 5
SEQ_BITS = 32 * SEQ_WORDS
# Word bit positions that always differ in every sequence word.
SEQ_PAIR = (7, 8)
FAST_BITS = 64
SEQ_PERIOD_CLK = 8
FAST_PERIOD_CLK = 2
# Each sample period is the clk_i multiple plus this drift, so the sample edges
# walk across the clk_i period by this step.
SAMPLE_DRIFT_PS = 2
# Offset of the first sample edge after a clk_i rising edge; the drift keeps every
# graded edge in [SAMPLE_GUARD_PS, T/2 - SAMPLE_GUARD_PS].
SAMPLE_GUARD_PS = 150
# clk_i cycles from the alignment edge to the first sample edge, past the period.
SAMPLE_LEAD_CLK = 4
# Hold of a stopped sample clock; a later restart ends it.
SCLK_STOP_PS = 10**12
# Largest stated division of a lane sample clock (architecture.adoc:75).
SAMPLE_DIV_MAX = 32
# clk_i cycles from a sampling flop to noise_bit, past the divided sample periods: the
# falling edge that applies the inject, the two synchronizer flops (architecture.adoc:75)
# and one cycle for the phase between the clocks.
RING_SYNC_CLK = 4
# The preamble runs the sample clock at the window period for this many sample
# periods, plus PREAMBLE_CLK clk_i cycles.
PREAMBLE_PERIODS = 3
PREAMBLE_CLK = 8
DRAIN_CLK = 16

LAT_FACTOR = LATENCY_FACTOR
# Clocks per observe word in the outer caps of the lane, overflow and lock waits: 32
# samples at a sample clock period of at most 128 clk_i. A cap only, never a
# contract. The two ungated waits have bounds of their own; later lane, flush and
# lock waits use 16 x a clean time of the same seed.
OBS_WORD_CAP = 32 * 128

INTR_ENABLE_ALL = ENTROPY_SOURCE.mask("INTR_ENABLE")
NOISE_OVF = ENTROPY_SOURCE.fields("INTR_STATUS")["NOISE_OBS_OVERFLOW"]["bm"]
BIW_OVF = ENTROPY_SOURCE.fields("INTR_STATUS")["BIW_OBS_OVERFLOW"]["bm"]
ALL_LANES = (1 << NUM_LANES) - 1
FIFO_ERROR = ENTROPY_SOURCE.fields("INTR_STATUS")["FIFO_ERROR"]["bm"]

# Coincident-access legs (test parameters). A NOISE_OBS_CTRL write is aimed at
# the strobe of the 32nd sample of a word, and a NOISE_OBS_RDATA read at the
# FLUSH of a NOISE_OBS_CTRL write.
COIN_SALT = 0xC01C_1DE5
# Period of the aimed sample edge, in clk_i.
COIN_PERIOD_CLK = 4
# clk_i rising edges from the reference edge to the aimed write.
COIN_WRITE_CLK = 8
# Lowest aim d (sample edge d clk_i after the write): the edge must still lie one
# COIN_PERIOD_CLK period after the reference edge.
COIN_D_LO = -3
# Read issue skew searched against the FLUSH write, in clk_i.
COIN_S_SPAN = 24
# Bound of one aimed access, in clk_i.
COIN_OP_CYCLES = 2000
# Window with the sample clock stopped, in clk_i: several default sample periods.
COIN_QUIET_CLK = 64
NEG_FLUSH_PUSH = "sep_neg_esrc_obs_flush_push"
NEG_FLUSH_FULL = "sep_neg_esrc_obs_flush_full"
NEG_FLUSH_POP = "sep_neg_esrc_obs_flush_pop"
NEG_FLUSH_POP_EMPTY = "sep_neg_esrc_obs_flush_pop_empty"
# Values of NEG_FLUSH_POP_EMPTY, each the part of CHK-OBS-FLUSH-POP-EMPTY it fails.
NEG_POP_EMPTY_PARTS = ("fresh", "flush", "word", "end", "error")

FIFOS = {
    "noise": (ESRC_NOISE_OBS_STATUS, "NOISE_OBS_STATUS", ESRC_NOISE_OBS_RDATA, NOISE_OVF),
    "biw": (ESRC_BIW_OBS_STATUS, "BIW_OBS_STATUS", ESRC_BIW_OBS_RDATA, BIW_OVF),
}


def _get(value: int, reg: str, field: str) -> int:
    meta = ENTROPY_SOURCE.fields(reg)[field]
    return (value & meta["bm"]) >> meta["bp"]


def _val(reg: str, **fields: int) -> int:
    return ENTROPY_SOURCE.value(reg, **fields)


# clk_i cycles per decorrelator strobe: SAMPLE_CLK_DIV + 1 (architecture.adoc:108), with
# SAMPLE_CLK_DIV at the reset value that the clean start writes.
STROBE_CLK = (
    _get(ENTROPY_SOURCE.reset("DECORRELATOR_CTRL"), "DECORRELATOR_CTRL", "SAMPLE_CLK_DIV") + 1
)
MAIN_CLK = MAIN_STROBES * STROBE_CLK


def _noise_ctrl(raw: int, lane_sel: int, flush: int = 0) -> int:
    return _val("NOISE_OBS_CTRL", RAW_ENABLE=raw, LANE_SEL=lane_sel, FLUSH=flush)


def _effective(lane_sel: int) -> int:
    return lane_sel if lane_sel < NUM_LANES else 0


def _word(z: int) -> int:
    return ALL_ONES if z else 0


def _hex_lanes(bits: str) -> str:
    """Lane bits in hex, or as they are when one of them is not 0 or 1."""
    return bits if any(c not in "01" for c in bits) else f"0x{int(bits, 2):03x}"


@dataclass(frozen=True)
class Plan:
    seed: int
    order: tuple[int, ...]
    z_lane: tuple[int, ...]
    flush_lane: int
    flush_z: int
    f: int
    k: int
    z_lock: tuple[int, ...]
    balanced: tuple[Balanced, ...]
    seq_lane: int
    seq: tuple[int, ...]
    fast: tuple[int, ...]
    same_sel: int
    ovf_seq: tuple[int, ...]
    ovf_clk_edges: tuple[int, ...]
    ring_word: int

    def describe(self) -> str:
        return (
            f"order={list(self.order)} z_lane={list(self.z_lane)} flush_lane={self.flush_lane} "
            f"flush_z={self.flush_z} f={self.f} k={self.k} z_lock={list(self.z_lock)} "
            f"{describe(self.balanced)} seq_lane={self.seq_lane} "
            f"seq={[f'0x{w:08x}' for w in _words(self.seq)]} "
            f"fast={[f'0x{w:08x}' for w in _words(self.fast)]} same_sel={self.same_sel} "
            f"ovf_clk_edges={list(self.ovf_clk_edges)} ring_word=0x{self.ring_word:03x}"
        )


def _words(bits) -> list[int]:
    """Full 32-bit words of ``bits``, LSB first."""
    return [
        sum(b << j for j, b in enumerate(bits[32 * w : 32 * w + 32]))
        for w in range(len(bits) // 32)
    ]


def _draw_seq(rng: SepSeededRng, words: int, flip: tuple[int, ...] = ()) -> tuple[int, ...]:
    """Seeded bits; bit SEQ_PAIR[1] of each word is the complement of bit SEQ_PAIR[0],
    each bit k in ``flip`` (k >= 1) is the complement of bit k - 1, and the last bit is
    the complement of the bit before it. Every bit takes one draw."""
    bits: list[int] = []
    for w in range(words):
        for j in range(32):
            b = rng.getrandbits(1)
            if j == SEQ_PAIR[1]:
                b = 1 - bits[32 * w + SEQ_PAIR[0]]
            elif 32 * w + j in flip:
                b = 1 - bits[-1]
            bits.append(b)
    bits[-1] = 1 - bits[-2]
    return tuple(bits)


def _clk_edge_samples(n: int, clk_ps: int) -> tuple[int, ...]:
    """Sample edges k >= 1 of an ``n``-edge sequence window at the period
    ``SEQ_PERIOD_CLK`` x clk_i + ``SAMPLE_DRIFT_PS`` that land on a clk_i rising edge:
    edge k lies ``SAMPLE_GUARD_PS`` + k x ``SAMPLE_DRIFT_PS`` after one, mod the
    clk_i period."""
    return tuple(k for k in range(1, n) if (SAMPLE_GUARD_PS + SAMPLE_DRIFT_PS * k) % clk_ps == 0)


def _offset_words(bits, first: int, count: int, offset: int) -> list[int]:
    """Words ``first`` to ``first + count - 1`` of ``bits``, 32 samples LSB first, each
    starting ``offset`` samples before its word boundary (``first`` >= ``offset``)."""
    return [
        sum(b << j for j, b in enumerate(bits[32 * w - offset : 32 * w - offset + 32]))
        for w in range(first, first + count)
    ]


def _indel_align(got: list[int], want: tuple[int, ...]) -> tuple[int, int]:
    """(lost, repeated) of the fewest deletions and insertions that align ``got`` with a
    prefix of ``want``."""
    inf = (len(got) + len(want) + 1, 0, 0)
    prev = [(j, j, 0) for j in range(len(want) + 1)]
    for i in range(1, len(got) + 1):
        cur = [inf] * (len(want) + 1)
        cur[0] = (i, 0, i)
        for j in range(1, len(want) + 1):
            c, lo, rp = prev[j]
            best = (c + 1, lo, rp + 1)
            c, lo, rp = cur[j - 1]
            best = min(best, (c + 1, lo + 1, rp))
            if got[i - 1] == want[j - 1]:
                best = min(best, prev[j - 1])
            cur[j] = best
        prev = cur
    _, lost, rep = min(prev)
    return lost, rep


def _lane_order(rng: SepSeededRng) -> list[int]:
    """All 16 values; the first value and the value before each of 0, 12-15 are in 1..11.

    The five values that select lane 0 go into five drawn gaps after the eleven
    lane values, so every write changes the effective lane.
    """
    lanes = list(LANE_SEL_LANES)
    rng.shuffle(lanes)
    same = list(LANE_SEL_SAME_AS_0)
    rng.shuffle(same)
    gaps = set(rng.sample(range(len(lanes)), len(same)))
    order: list[int] = []
    for i, v in enumerate(lanes):
        order.append(v)
        if i in gaps:
            order.append(same.pop())
    return order


def draw_plan(seed: int, clk_ps: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    order = _lane_order(rng)
    z_lane: list[int] = []
    for _ in range(DRAW_TRIES):
        z_lane = [rng.getrandbits(1) for _ in range(LANE_SEL_VALUES)]
        # At 12 to 15 lane 0 carries 1, so a select that reads 0 there fails.
        z_lane = [1 if v >= NUM_LANES else z for v, z in zip(order, z_lane)]
        if 0 in z_lane and 1 in z_lane:
            break
    else:
        raise ValueError(f"seed {seed}: no z draw with both values in {DRAW_TRIES} tries")
    flush_lane = rng.randrange(NUM_LANES)
    flush_z = rng.getrandbits(1)
    f = rng.randrange(4, 9)
    k = rng.randrange(1, 5)
    z_lock = tuple(rng.getrandbits(1) for _ in range(4))
    balanced = tuple(balanced_lanes(rng))
    seq_lane = rng.randrange(NUM_LANES)
    seq = _draw_seq(rng, SEQ_WORDS)
    fast = tuple(rng.getrandbits(1) for _ in range(FAST_BITS))
    same_sel = rng.choice(LANE_SEL_SAME_AS_0[1:])
    ovf_clk_edges = _clk_edge_samples(32 * OVF_SEQ_WORDS, clk_ps)
    ovf_seq = _draw_seq(rng, OVF_SEQ_WORDS, ovf_clk_edges)
    ring_word = rng.randrange(1, ALL_LANES)
    return Plan(
        seed,
        tuple(order),
        tuple(z_lane),
        flush_lane,
        flush_z,
        f,
        k,
        z_lock,
        balanced,
        seq_lane,
        seq,
        fast,
        same_sel,
        ovf_seq,
        ovf_clk_edges,
        ring_word,
    )


@dataclass(frozen=True)
class CoinPlan:
    """Sample bits of the coincident-access legs: preload words a and a2, word b
    (31 samples, then the aimed sample), fresh word c, and the full-fill value z."""

    a: tuple[int, ...]
    a2: tuple[int, ...]
    b: tuple[int, ...]
    c: tuple[int, ...]
    z: int

    def describe(self) -> str:
        words = [f"0x{_words(x)[0]:08x}" for x in (self.a, self.a2, self.b, self.c)]
        return f"a,a2,b,c={words} z={self.z}"


def draw_coin_plan(seed: int) -> CoinPlan:
    """Draws of the coincident-access legs, from a stream salted apart from draw_plan."""
    rng = SepSeededRng(seed ^ COIN_SALT)
    for _ in range(DRAW_TRIES):
        bits = [tuple(rng.getrandbits(1) for _ in range(32)) for _ in range(4)]
        z = rng.getrandbits(1)
        words = [_words(b)[0] for b in bits]
        if len(set(words + [0, ALL_ONES])) == len(words) + 2:
            return CoinPlan(*bits, z)
    raise ValueError(f"seed {seed}: no distinct coincident-leg words in {DRAW_TRIES} tries")


async def _search(lo: int, hi: int, attempt) -> tuple[bool, int, int, list[dict]]:
    """Bisect a predicate that holds at ``lo`` and fails at ``hi``.

    ``attempt(x)`` returns a record whose ``hit`` is the predicate and ``valid`` the
    stimulus check. Returns (endpoints and every attempt valid, last x where it held,
    first x where it failed, records).
    """
    log = [await attempt(lo), await attempt(hi)]
    ok = all(r["valid"] for r in log) and log[0]["hit"] and not log[1]["hit"]
    while ok and hi - lo > 1:
        mid = (lo + hi) // 2
        rec = await attempt(mid)
        log.append(rec)
        ok = rec["valid"]
        if rec["hit"]:
            lo = mid
        else:
            hi = mid
    return ok, lo, hi, log


class _EsrcRegs(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"

    async def wr_locked(self, addr: int, data: int) -> int:
        """A write that FIPS_LOCK refuses; returns its B code, -1 if none came.

        No text states that code, so the scoreboard does not grade it.
        """
        seq = SepAxiAccessSeq(
            "esrc_wr_locked",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data,
            length=4,
            size=self._AXI_SIZE,
            allow_unverified_write_resp=True,
        )
        await self.test.start_seq(seq)
        return -1 if seq.timed_out else seq.resp_code


@pyuvm.test()
class sep_esrc_observe_fifo_rand_test(sep_base_test):
    """Ungated capture, lane select, flush, overflow and lock of the observe FIFOs."""

    # CHK-OBS-PACK grades the first word after a packer restart against the
    # 32-sample rule of NOISE_OBS_RDATA; it is graded like every other check.
    required_evidence = (
        "CHK-OBS-UNGATED",
        "CHK-OBS-LANE",
        "CHK-OBS-PACK",
        "CHK-OBS-FLUSH",
        "CHK-OBS-OVERFLOW",
        "CHK-OBS-LOCK",
        "CHK-OBS-OFF",
        "CHK-OBS-SEQ",
        "CHK-SYNC-DEPTH",
        "CHK-OBS-NOISE-TO-DECOR",
        "CHK-OBS-MAIN",
        "CHK-OBS-OVF-KEEP",
        "CHK-OBS-POP-LEVEL",
        "CHK-OBS-BIW-DRAIN",
        "CHK-OBS-FLUSH-PUSH",
        "CHK-OBS-FLUSH-FULL",
        "CHK-OBS-FLUSH-POP",
        "CHK-OBS-FLUSH-POP-EMPTY",
        "CHK-RING-NOISE-LANE",
    )

    async def run_scenario(self) -> None:
        self.write_esrc_fifo_access_image()
        await self.bring_up_no_cpu(park=PARK)
        seed = self.random_seed()
        plan = draw_plan(seed, self._clk_ps())
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.esrc = _EsrcRegs(self)
        self.p: int | None = None
        # Measured time of the first observe word of each FIFO (clk_i): BIW from the
        # clean ungated trial, noise from the failing ungated trial.
        self.t_biw_word: int | None = None
        self.t_noise_word: int | None = None
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)
        self._release_stuck()
        self.noise = SepEsrcPatternNoise(logger=self.logger)
        self.noise.start(plan.balanced)
        self.setup = SepEsrcLeafSetup(self, self.swrst, self.noise)

        t_clean = await self._ungated_clean()
        await self._ungated_failing(t_clean)
        await self._lane_leg()
        await self._flush_leg()
        await self._overflow_leg()
        await self._main_chain_leg()
        await self._off_leg()
        for i, fifo in enumerate(("noise", "biw")):
            t_cap = await self._lock1(fifo, plan.z_lock[2 * i])
            await self._lock0(fifo, plan.z_lock[2 * i + 1], t_cap)
        await self._seq_leg()
        await self._coin_legs()
        close_graded_window(self.logger)
        await self._empty_read_info()
        self._release_stuck()
        await self.noise.stop()
        await self._ring_noise_leg()
        self.chk.finish()

    # --- bus, clocks and bounds -----------------------------------------------
    async def _wr(self, addr: int, data: int) -> None:
        await self.esrc._wr(addr, data)

    async def _rd(self, addr: int) -> int:
        return await self.esrc._rd(addr)

    def _now(self) -> int:
        return self.noise.clk

    def _period(self) -> int:
        return self.setup.period()

    def _bound(self, kind: str, cap: int) -> int:
        return self.setup.bound(kind, cap)

    def _learn(self, kind: str, clocks: int) -> None:
        self.setup.learn(kind, clocks)

    async def _poll(self, addr: int, getter, pred, bound: int):
        """Reads until pred(getter(value)) holds or bound clocks pass: (ok, field, clocks)."""
        t0 = self._now()
        field = 0
        for _ in range(bound + 1):
            field = getter(await self._rd(addr))
            if pred(field):
                return True, field, self._now() - t0
            if self._now() - t0 > bound:
                break
        return False, field, self._now() - t0

    async def _level(self, fifo: str) -> int:
        addr, reg, _, _ = FIFOS[fifo]
        return _get(await self._rd(addr), reg, "LEVEL")

    async def _poll_level(self, fifo: str, pred, bound: int):
        addr, reg, _, _ = FIFOS[fifo]
        return await self._poll(addr, lambda v: _get(v, reg, "LEVEL"), pred, bound)

    async def _pop(self, fifo: str) -> int:
        return await self._rd(FIFOS[fifo][2])

    async def _pop_to_empty(self, fifo: str) -> int:
        """Pop until LEVEL reads 0 with capture off; more than FIFO_DEPTH_MAX pops fail the leaf."""
        pops = 0
        while True:
            level = await self._level(fifo)
            if level == 0:
                return pops
            for _ in range(level):
                await self._pop(fifo)
                pops += 1
            if pops > FIFO_DEPTH_MAX:
                raise AssertionError(f"{fifo} observe FIFO not empty after {pops} pops")

    async def _graded_drain(self, fifo: str) -> dict:
        """Pop until LEVEL reads 0, reading STATUS after every pop (at most FIFO_DEPTH_MAX + 1).

        Grades per pop LEVEL - 1, RPTR + 1 mod depth and WPTR kept, and at every
        STATUS read (WPTR - RPTR) mod depth == LEVEL mod depth.
        """
        start, wptr0, rptr0 = await self._status_fields(fifo)
        level, wptr, rptr = start, wptr0, rptr0
        pops = bad = 0
        rptr_bad = wptr_bad = 0
        ptr_level_bad = int((wptr0 - rptr0) % OBS_FIFO_DEPTH != start % OBS_FIFO_DEPTH)
        steps: list[str] = []
        ptr_steps: list[str] = []
        while level and pops <= FIFO_DEPTH_MAX:
            await self._pop(fifo)
            pops += 1
            after, w_after, r_after = await self._status_fields(fifo)
            if after != level - 1:
                bad += 1
                steps.append(f"{level}->{after}")
            r_bad = r_after != (rptr + 1) % OBS_FIFO_DEPTH
            w_bad = w_after != wptr0
            pl_bad = (w_after - r_after) % OBS_FIFO_DEPTH != after % OBS_FIFO_DEPTH
            rptr_bad += r_bad
            wptr_bad += w_bad
            ptr_level_bad += pl_bad
            if r_bad or w_bad or pl_bad:
                ptr_steps.append(f"{pops}:l{after}/w{w_after}/r{rptr}->{r_after}")
            level, wptr, rptr = after, w_after, r_after
        return {
            "level_start": start,
            "pops": pops,
            "level_end": level,
            "bad": bad,
            "steps": steps,
            "wptr_start": wptr0,
            "rptr_start": rptr0,
            "wptr_end": wptr,
            "rptr_end": rptr,
            "rptr_bad": rptr_bad,
            "wptr_bad": wptr_bad,
            "ptr_level_bad": ptr_level_bad,
            "ptr_steps": ptr_steps,
        }

    async def _status_fields(self, fifo: str) -> tuple[int, int, int]:
        addr, reg, _, _ = FIFOS[fifo]
        v = await self._rd(addr)
        return _get(v, reg, "LEVEL"), _get(v, reg, "WPTR"), _get(v, reg, "RPTR")

    async def _empty_read_info(self) -> None:
        """INFO-OBS-EMPTY-READ: one RDATA read of each observe FIFO at LEVEL 0, capture off."""
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=0))
        for fifo in ("noise", "biw"):
            await self._pop_to_empty(fifo)
            l0, w0, r0 = await self._status_fields(fifo)
            data = await self._pop(fifo)
            l1, w1, r1 = await self._status_fields(fifo)
            self.chk.info(
                "OBS-EMPTY-READ",
                fifo=fifo,
                rdata=f"0x{data:08x}",
                level_before=l0,
                wptr_before=w0,
                rptr_before=r0,
                level_after=l1,
                wptr_after=w1,
                rptr_after=r1,
            )

    async def _stop_samples(self) -> None:
        """Stop the sample clock and let the last sample reach the observe FIFO."""
        self.restart_clock(SCLK, self.cfg.entropy_clk_period_ns, SCLK_STOP_PS)
        await ClockCycles(cocotb.top.clk_i, DRAIN_CLK)

    async def _sample_edges(self, clocks: int) -> int:
        """Sample clock edges, rising and falling, seen in ``clocks`` clk_i periods."""
        edges = 0

        async def count() -> None:
            nonlocal edges
            while True:
                await Edge(cocotb.top.entropy_rosc_sample_clk_i)
                edges += 1

        task = cocotb.start_soon(count())
        await ClockCycles(cocotb.top.clk_i, clocks)
        task.cancel()
        return edges

    def _start_samples(self) -> None:
        self.restart_clock(SCLK, self.cfg.entropy_clk_period_ns)

    def _release_stuck(self) -> None:
        dut = cocotb.top
        dut.esrc_noise_stuck_en_i.value = 0
        dut.esrc_noise_stuck_val_i.value = 0

    def _drive(self, lane: int, z: int) -> None:
        """Lane ``lane`` carries z and every other lane the opposite value."""
        bits = [z if j == lane else 1 - z for j in range(NUM_LANES)]
        dut = cocotb.top
        dut.esrc_noise_stuck_val_i.value = sum(b << j for j, b in enumerate(bits))
        dut.esrc_noise_stuck_en_i.value = ALL_LANES
        self.noise.set_lanes([Stuck(b) for b in bits])
        self.logger.info("INFO-LANE-DRIVE lane=%d z=%d others=%d", lane, z, 1 - z)

    # --- set-up -----------------------------------------------------------------
    async def _trng_reset(self) -> int:
        return await self.setup.trng_reset(
            balanced=self.plan.balanced, before_release=self._release_stuck
        )

    async def _setup(self, *, clean: bool = True, extra_writes=(), ctrl_fields=None) -> None:
        close_graded_window(self.logger)
        self.release_mark = await self._trng_reset()
        # entropy_source.adoc RING_OSC_CTRL: a clear bit selects the external sample
        # clock; the source of a lane changes only while its generator is disabled.
        await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE", ENABLE=0))
        await self._wr(ESRC_RING_OSC_CTRL, _val("RING_OSC_CTRL", SAMPLE_CLK_SELECT=0))
        await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE"))
        await self._wr(ESRC_INTR_ENABLE, INTR_ENABLE_ALL)
        await self._wr(ESRC_ALERT_THRESHOLD, _val("ALERT_THRESHOLD", THRESHOLD=0))
        if not clean:
            return
        await SepEsrcCleanStart(
            self,
            self.noise,
            self.plan.balanced,
            window=WINDOW,
            ctrl_fields=ctrl_fields,
            extra_writes=extra_writes,
        ).run(release_mark=self.release_mark)
        self.p = await self.setup.measure_period(self.chk)
        await self.setup.wait_boot_done(self.esrc, WINDOW)

    # --- ungated leg (steps 2-4) ------------------------------------------------------
    async def _ungated_clean(self) -> int:
        extra = (
            (ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, 0)),
            (ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=1)),
        )
        await self._setup(extra_writes=extra)
        cap = WINDOW * self._period()
        ok, _, t_clean = await self._poll_level("biw", lambda v: v > 0, cap)
        # The wait of the failing trial is at least one strobe period.
        t_wait = max(t_clean, self._period())
        self.t_biw_word = t_wait if ok else None
        self.chk.ctrl("OBS-UNGATED-CLEAN", ok, t_clean_clk=t_clean, t_used_clk=t_wait, bound=cap)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=0))
        return t_wait

    async def _ungated_failing(self, t_clean: int) -> None:
        await self._setup(clean=False)
        await self._wr(ESRC_DECORRELATOR_CTRL, _val("DECORRELATOR_CTRL", BYPASS=BYPASS_ALL))
        self.noise.set_lanes([Stuck(0)] * NUM_LANES)
        await self.noise.wait_words(2, 4 * self._period() * 4)
        # The capture starts after the failure, so every noise word is one that a failed
        # startup lets through.
        ht_bound = HT_FAIL_BOUND_FACTOR * REPETITION_LIMIT * self._period()
        failed, status, t_fail = await self._poll(
            ESRC_HEALTH_TEST_STATUS,
            lambda v: _get(v, "HEALTH_TEST_STATUS", "HEALTH_STATUS"),
            lambda v: v & 1,
            ht_bound,
        )
        self.chk.ctrl(
            "OBS-UNGATED-FAIL",
            failed,
            health_status=f"0x{status:02x}",
            t_fail_clk=t_fail,
            bound=ht_bound,
        )
        bc0, bm0 = self.noise.byte_control()
        self.noise.byte_check(True)
        open_graded_window(TEST, self.logger)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=1))
        # One word is 32 samples (entropy_source.rdl:1076) of the external sample clock,
        # which the lane divides by 1 (SAMPLE_CLK_DIVIDE resets to 0, :676).
        word_clk = ceil(32 * self.cfg.entropy_clk_period_ns / self.cfg.sys_clk_period_ns)
        bound = self._bound("noise_first", LAT_FACTOR * word_clk)
        ok, _, clocks = await self._poll_level("noise", lambda v: v > 0, bound)
        self.t_noise_word = clocks if ok else None
        if ok:
            self._learn("noise_first", clocks)
        wait = UNGATED_WAIT_FACTOR * t_clean
        await ClockCycles(cocotb.top.clk_i, wait)
        done = _get(await self._rd(ESRC_MAIN_SM_STATUS), "MAIN_SM_STATUS", "BOOT_PHASE_DONE")
        noise_level = await self._level("noise")
        strobes = self.noise.words_since(self.release_mark)
        biw_level = await self._level("biw")
        close_graded_window(self.logger)
        biw_raw = await self._read_raw("biw")
        self.noise.byte_check(False)
        bc1, bm1 = self.noise.byte_control()
        compared, mism = bc1 - bc0, bm1 - bm0
        self.chk.ctrl("NOISE-BYTES", mism == 0 and compared > 0, compared=compared, mismatched=mism)
        self.chk.ctrl(
            "OBS-UNGATED",
            biw_level == 0 and biw_raw == 1 and strobes < WINDOW,
            ctrl_biw_obs_level=biw_level,
            biw_raw_enable=biw_raw,
            window_strobes=strobes,
            window=WINDOW,
        )
        fields = {
            "boot_done": done,
            "noise_obs_level": noise_level,
            "ctrl_biw_obs_level": biw_level,
            "t_clean_clk": t_clean,
            "wait_clk": wait,
            "first_word_clk": clocks,
            "bound": bound,
        }
        if not ok:
            fields["reason"] = "timeout:noise_obs_level"
        self.chk.ok("OBS-UNGATED", ok and done == 0 and noise_level > 0, **fields)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=0))

    # --- lane leg (steps 5-10) ----------------------------------------------------------
    async def _lane_leg(self) -> None:
        plan = self.plan
        await self._setup()
        open_graded_window(TEST, self.logger)
        cur = 0
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, cur))
        for v, z in zip(plan.order, plan.z_lane):
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, cur))
            await self._pop_to_empty("noise")
            self._drive(_effective(v), z)
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, cur))
            b4 = self._bound("obs_4", WORDS_BEFORE_CHANGE * OBS_WORD_CAP * 20)
            ok4, _, c4 = await self._poll_level("noise", lambda x: x >= WORDS_BEFORE_CHANGE, b4)
            if ok4:
                self._learn("obs_4", c4)
            before = await self._level("noise")
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, v))
            after = await self._level("noise")
            b8 = self._bound("obs_8", WORDS_AFTER_CHANGE * OBS_WORD_CAP * 20)
            ok8, _, c8 = await self._poll_level("noise", lambda x: x >= WORDS_AFTER_CHANGE, b8)
            if ok8:
                self._learn("obs_8", c8)
            words = [await self._pop("noise") for _ in range(WORDS_AFTER_CHANGE)] if ok8 else []
            # A lane input stuck at z passes the words above.
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, v))
            await self._pop_to_empty("noise")
            self._drive(_effective(v), 1 - z)
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, v))
            ok2, _, _ = await self._poll_level("noise", lambda x: x >= FLIP_WORDS, b4)
            flip = [await self._pop("noise") for _ in range(FLIP_WORDS)] if ok2 else []
            self._grade_lane(v, cur, z, ok4, ok8, before, after, words, flip, b4, b8)
            cur = v
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, cur))
        close_graded_window(self.logger)
        await self._lane_same_info()

    async def _lane_same_info(self) -> None:
        """LEVEL around a LANE_SEL write that keeps lane 0 selected."""
        sel = self.plan.same_sel
        await self._pop_to_empty("noise")
        self._drive(0, 0)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, 0))
        b4 = self._bound("obs_4", WORDS_BEFORE_CHANGE * OBS_WORD_CAP * 20)
        ok4, _, _ = await self._poll_level("noise", lambda x: x >= WORDS_BEFORE_CHANGE, b4)
        before = await self._level("noise")
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, sel))
        after = await self._level("noise")
        sel_rb = _get(await self._rd(ESRC_NOISE_OBS_CTRL), "NOISE_OBS_CTRL", "LANE_SEL")
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, sel))
        await self._pop_to_empty("noise")
        self.chk.ctrl(
            "OBS-LANESEL-SAME",
            ok4 and before >= WORDS_BEFORE_CHANGE and sel_rb == sel,
            sel=sel,
            lane_sel_rb=sel_rb,
            level_before=before,
        )
        fields = {
            "sel": sel,
            "lane_sel_rb": sel_rb,
            "level_before": before,
            "level_after": after,
        }
        if not ok4:
            fields["reason"] = f"timeout:level_before bound={b4}"
        self.chk.obs("LANESEL-SAME", **fields)

    def _grade_lane(self, v, cur, z, ok4, ok8, before, after, words, flip, b4, b8) -> None:
        expect = _word(z)
        old = _word(1 - z)
        lane = _effective(v)
        reason = "" if ok4 else f"timeout:level_before bound={b4}"
        reason = reason or ("" if ok8 else f"timeout:level_after bound={b8}")
        self.chk.ctrl(
            "OBS-LANE",
            ok4 and before >= WORDS_BEFORE_CHANGE and _effective(cur) != lane,
            lane_sel=v,
            level_before=before,
            prev_lane=_effective(cur),
        )
        rest = words[1:]
        mism = sum(1 for w in rest if w != expect)
        fields = {
            "lane_sel": v,
            "lane": lane,
            "z": z,
            "words": len(rest),
            "expect": f"0x{expect:08x}",
            "mismatches": mism,
            "level_before": before,
            "level_after_change": after,
            "popped": [f"0x{w:08x}" for w in words],
            "flip_word": f"0x{flip[1]:08x}" if flip else "none",
            "flip_expect": f"0x{old:08x}",
        }
        lane_reason = reason or ("" if flip else f"timeout:flip bound={b4}")
        if lane_reason:
            fields["reason"] = lane_reason
        self.chk.ok(
            "OBS-LANE",
            not lane_reason
            and len(rest) == WORDS_AFTER_CHANGE - 1
            and mism == 0
            and after < before
            and flip[1:] == [old],
            **fields,
        )
        first = words[0] if words else None
        pack = {
            "lane_sel": v,
            "lane": lane,
            "z": z,
            "first": "none" if first is None else f"0x{first:08x}",
            "expect": f"0x{expect:08x}",
        }
        if reason:
            pack["reason"] = reason
        self.chk.ok("OBS-PACK", first == expect, **pack)
        olds = sum(1 for w in words if w == old)
        self.chk.ok(
            "OBS-FLUSH",
            not reason and olds == 0 and after < before,
            via="lane",
            lane_sel=v,
            old_words_after=olds,
            words=len(words),
            old=f"0x{old:08x}",
        )

    # --- flush leg (steps 11-13) ---------------------------------------------------------
    async def _flush_leg(self) -> None:
        plan = self.plan
        a, z = plan.flush_lane, plan.flush_z
        await self._setup()
        open_graded_window(TEST, self.logger)
        self._drive(a, z)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, a))
        bound = self._bound("obs_8", WORDS_AFTER_CHANGE * OBS_WORD_CAP * 20)
        ok_f, _, _ = await self._poll_level("noise", lambda x: x >= plan.f, bound)
        self._drive(a, 1 - z)
        lc = await self._level("noise")
        ok_n, _, _ = await self._poll_level("noise", lambda x: x >= lc + FLUSH_NEW_WORDS, bound)
        await self._stop_samples()
        before = await self._level("noise")
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, a, flush=1))
        after = await self._level("noise")
        self._start_samples()
        ok_m, m, _ = await self._poll_level("noise", lambda x: x >= FLUSH_NEW_WORDS, bound)
        words = [await self._pop("noise") for _ in range(m)] if ok_m else []
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, a))
        close_graded_window(self.logger)
        new, old = _word(1 - z), _word(z)
        olds = sum(1 for w in words if w == old)
        others = sum(1 for w in words if w != new)
        self.chk.ctrl(
            "OBS-FLUSH",
            ok_f and ok_n and new != old,
            level_f_reached=int(ok_f),
            level_new_reached=int(ok_n),
            level_at_change=lc,
            f=plan.f,
            old=f"0x{old:08x}",
            new=f"0x{new:08x}",
        )
        fields = {
            "via": "flush",
            "lane": a,
            "level_before": before,
            "level_after": after,
            "old_words_after": olds,
            "not_new_words": others,
            "words": len(words),
        }
        if not (ok_f and ok_n and ok_m):
            fields["reason"] = f"timeout:level bound={bound}"
        self.chk.ok(
            "OBS-FLUSH",
            ok_f and ok_n and ok_m and after == 0 and olds == 0 and others == 0 and words,
            **fields,
        )

    # --- overflow leg (steps 14-16) ------------------------------------------------------
    async def _read_at_full(self, fifo: str, cap: int) -> dict:
        """Poll LEVEL up to the depth, then read the overflow bit once.

        ``window_clk`` runs from the issue of the last LEVEL read below the depth to the end
        of the bit read. Below one word time, at most one word came in it: the word that
        brought LEVEL to the depth, so none was discarded before the bit read.
        """
        t0 = self._now()
        t_low = None
        level = 0
        while level < OBS_FIFO_DEPTH and self._now() - t0 <= cap:
            t_read = self._now()
            level = await self._level(fifo)
            if level < OBS_FIFO_DEPTH:
                t_low = t_read
        t_full = self._now()
        bit = int(bool(await self._rd(ESRC_INTR_STATUS) & FIFOS[fifo][3]))
        window = self._now() - t_low if t_low is not None else None
        return {"level": level, "bit": bit, "t_full": t_full, "window_clk": window}

    async def _overflow_leg(self) -> None:
        await self._setup()
        # A constant lane 0 gives the noise observe words a known source; the
        # values are not graded.
        self._drive(0, 0)
        intr0 = await self._rd(ESRC_INTR_STATUS)
        pre = {f: int(bool(intr0 & FIFOS[f][3])) for f in FIFOS}
        open_graded_window(TEST, self.logger)
        t0 = self._now()
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=1))
        # The BIW FIFO fills first: one word per strobe against 32 sample clocks.
        word_clk = {
            "biw": STROBE_CLK,
            "noise": 32 * self.cfg.entropy_clk_period_ns / self.cfg.sys_clk_period_ns,
        }
        depth: dict[str, int] = {}
        fill: dict[str, int] = {}
        seen: dict[str, bool] = {}
        full: dict[str, dict] = {}
        for fifo in ("biw", "noise"):
            bit = FIFOS[fifo][3]
            cap = FIFO_DEPTH_MAX * OBS_WORD_CAP * 2
            full[fifo] = await self._read_at_full(fifo, cap)
            ok, _, _ = await self._poll(ESRC_INTR_STATUS, lambda v, b=bit: v & b, bool, cap)
            full[fifo]["overflow_clk"] = self._now() - full[fifo]["t_full"]
            seen[fifo] = ok
            fill[fifo] = self._now() - t0
            depth[fifo] = await self._level(fifo)
        wait = 2 * max(fill.values())
        await ClockCycles(cocotb.top.clk_i, wait)
        later = {fifo: await self._level(fifo) for fifo in FIFOS}
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=0))
        raw = {
            "noise": _get(await self._rd(ESRC_NOISE_OBS_CTRL), "NOISE_OBS_CTRL", "RAW_ENABLE"),
            "biw": _get(await self._rd(ESRC_BIW_OBS_CTRL), "BIW_OBS_CTRL", "RAW_ENABLE"),
        }
        w1c: dict[str, int] = {}
        held: dict[str, int] = {}
        drain: dict[str, dict] = {}
        for fifo in ("noise", "biw"):
            bit = FIFOS[fifo][3]
            drain[fifo] = await self._graded_drain(fifo)
            # The overflow bit is RW1C (entropy_source.adoc:134, :136): it still reads 1
            # after the drain, so the clear below is caused by the write-one.
            held[fifo] = int(bool(await self._rd(ESRC_INTR_STATUS) & bit))
            await self._wr(ESRC_INTR_STATUS, bit)
            w1c[fifo] = int(bool(await self._rd(ESRC_INTR_STATUS) & bit))
        close_graded_window(self.logger)
        for fifo in ("noise", "biw"):
            self.chk.ctrl("OBS-OVERFLOW", pre[fifo] == 0, fifo=fifo, overflow_before=pre[fifo])
            self.chk.ctrl(
                "OBS-OVERFLOW", held[fifo] == 1, fifo=fifo, overflow_before_w1c=held[fifo]
            )
            f = full[fifo]
            self.chk.ctrl(
                "OBS-OVERFLOW",
                f["level"] == OBS_FIFO_DEPTH
                and f["window_clk"] is not None
                and f["window_clk"] < word_clk[fifo],
                fifo=fifo,
                level_at_read=f["level"],
                window_clk=f["window_clk"] if f["window_clk"] is not None else "none",
                word_clk=word_clk[fifo],
            )
            fields = {
                "fifo": fifo,
                "depth": depth[fifo],
                "expect_depth": OBS_FIFO_DEPTH,
                "overflow_at_64": f["bit"],
                "overflow": int(seen[fifo]),
                "overflow_clk": f["overflow_clk"],
                "word_clk": word_clk[fifo],
                "level_after_two_fills": later[fifo],
                "w1c": w1c[fifo],
                "fill_clk": fill[fifo],
                "wait_clk": wait,
            }
            if not seen[fifo]:
                fields["reason"] = "timeout:overflow"
            self.chk.ok(
                "OBS-OVERFLOW",
                seen[fifo]
                and f["bit"] == 0
                and f["overflow_clk"] < 1.5 * word_clk[fifo]
                and depth[fifo] == OBS_FIFO_DEPTH
                and later[fifo] == depth[fifo]
                and w1c[fifo] == 0,
                **fields,
            )
        for fifo in ("noise", "biw"):
            d = drain[fifo]
            self.chk.ok(
                "OBS-POP-LEVEL",
                raw[fifo] == 0
                and d["pops"] > 0
                and d["bad"] == 0
                and d["level_end"] == 0
                and d["rptr_bad"] == 0
                and d["wptr_bad"] == 0
                and d["ptr_level_bad"] == 0,
                fifo=fifo,
                raw_enable=raw[fifo],
                level_start=d["level_start"],
                pops=d["pops"],
                level_end=d["level_end"],
                not_minus_one=d["bad"],
                steps=",".join(d["steps"][:8]) or "none",
                rptr_step=int(d["rptr_bad"] == 0),
                wptr_kept=int(d["wptr_bad"] == 0),
                ptr_level_ok=int(d["ptr_level_bad"] == 0),
                rptr_not_plus_one=d["rptr_bad"],
                wptr_moved=d["wptr_bad"],
                ptr_level_mismatch=d["ptr_level_bad"],
                wptr_start=d["wptr_start"],
                wptr_end=d["wptr_end"],
                rptr_start=d["rptr_start"],
                rptr_end=d["rptr_end"],
                ptr_steps=",".join(d["ptr_steps"][:8]) or "none",
            )
        d = drain["biw"]
        self.chk.ok(
            "OBS-BIW-DRAIN",
            d["level_start"] == OBS_FIFO_DEPTH
            and d["pops"] == OBS_FIFO_DEPTH
            and d["level_end"] == 0,
            level_start=d["level_start"],
            pops=d["pops"],
            level_end=d["level_end"],
            expect=OBS_FIFO_DEPTH,
        )

    # --- main-chain leg ------------------------------------------------------------
    async def _main_chain_leg(self) -> None:
        """CHK-OBS-MAIN: observe capture leaves the main-chain words and their clocks unchanged.

        ``SHA256_WHITENING_ENABLE`` = 0 passes each BIW word straight to the FIFO
        stream (entropy_source.rdl ``CTRL``). Each window starts after a strobe and
        ends on the MAIN_STROBES-th strobe after it. The strobes come from the main
        chain, so each window is also measured in ``clk_i`` cycles: MAIN_CLK. The
        enable span runs from the last strobe of the second capture-off window to the
        last strobe of the capture-on window, so it holds both RAW_ENABLE writes. Its
        words are counted from the clock after the first of these strobes to the clock of
        the last one: whole strobe periods, so the count equals the strobe count for any
        constant strobe-to-word delay shorter than a period.
        """
        await self._setup(ctrl_fields={"SHA256_WHITENING_ENABLE": 0})
        # The field resets to 1, so the leg is graded only on a readback of 0.
        whiten_rb = _get(await self._rd(ESRC_CTRL), "CTRL", "SHA256_WHITENING_ENABLE")
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        bound = 2 * (MAIN_STROBES + 1) * STROBE_CLK
        off_a, clk_off_a = await self._words_over_strobes(MAIN_STROBES, bound)
        off_b, clk_off_b = await self._words_over_strobes(MAIN_STROBES, bound)
        t0, mark = self._now(), self.noise.mark()
        span_words = 0

        async def count_words() -> None:
            nonlocal span_words
            while True:
                await RisingEdge(cocotb.top.clk_i)
                await ReadOnly()
                span_words += self.rd(cocotb.top.esrc_compress_vld_o)

        counter = cocotb.start_soon(count_words())
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=1))
        on, clk_on = await self._words_over_strobes(MAIN_STROBES, bound)
        counter.cancel()
        span_clk, span_strobes = self._now() - t0, self.noise.words_since(mark)
        levels = {fifo: await self._level(fifo) for fifo in FIFOS}
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, 0))
        await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=0))
        self.chk.ctrl(
            "OBS-MAIN",
            len(off_a) > 0
            and off_a == off_b
            and clk_off_a == clk_off_b == MAIN_CLK
            and whiten_rb == 0,
            sha256_whitening_enable_rb=whiten_rb,
            words_off_a=len(off_a),
            words_off_b=len(off_b),
            clk_off_a=clk_off_a,
            clk_off_b=clk_off_b,
            expect_clk=MAIN_CLK,
            strobes=MAIN_STROBES,
            bound=bound,
        )
        self.chk.ctrl(
            "OBS-MAIN",
            levels["noise"] > 0 and levels["biw"] > 0,
            noise_obs_level=levels["noise"],
            biw_obs_level=levels["biw"],
        )
        fields = {
            "strobes": MAIN_STROBES,
            "words_obs_on": len(on),
            "words_obs_off": len(off_b),
            "word_clk_diff": len(set(on) ^ set(off_b)),
            "clk_obs_on": clk_on,
            "clk_obs_off": clk_off_b,
            "expect_clk": MAIN_CLK,
            "enable_span_clk": span_clk,
            "enable_span_strobes": span_strobes,
            "enable_span_words": span_words,
            "expect_span_clk": span_strobes * STROBE_CLK,
        }
        if None in (clk_on, clk_off_b):
            fields["reason"] = f"timeout:strobes bound={bound}"
        self.chk.ok(
            "OBS-MAIN",
            on == off_b
            and clk_on == clk_off_b == MAIN_CLK
            and span_clk == span_strobes * STROBE_CLK
            and span_words == span_strobes,
            **fields,
        )

    # --- capture-off leg ---------------------------------------------------------------
    async def _off_leg(self) -> None:
        """CHK-OBS-OFF: with both RAW_ENABLE fields 0 and the module running after the boot
        phase, neither observe FIFO takes a word over the hold: OFF_STROBES strobes and at
        least OFF_WORD_FACTOR x the measured first-word time of each FIFO, so the hold
        spans several observe words of each FIFO."""
        await self._setup()
        raw = {fifo: await self._read_raw(fifo) for fifo in FIFOS}
        before = {fifo: await self._level(fifo) for fifo in FIFOS}
        self.chk.ctrl(
            "OBS-OFF",
            all(v == 0 for v in raw.values()) and all(v == 0 for v in before.values()),
            noise_raw=raw["noise"],
            biw_raw=raw["biw"],
            noise_level_before=before["noise"],
            biw_level_before=before["biw"],
        )
        words = {"noise": self.t_noise_word, "biw": self.t_biw_word}
        hold = max([OFF_WORD_FACTOR * t for t in words.values() if t] + [0])
        open_graded_window(TEST, self.logger)
        t0 = self._now()
        bound = 2 * (OFF_STROBES + 1) * self._period()
        reason = ""
        if None in words.values():
            reason = "no_word_time"
        try:
            await self.noise.wait_words(OFF_STROBES, bound)
        except EsrcStrobeTimeout:
            reason = f"timeout:strobes bound={bound}"
        rest = hold - (self._now() - t0)
        if rest > 0:
            await ClockCycles(cocotb.top.clk_i, rest)
        held = self._now() - t0
        after = {fifo: await self._level(fifo) for fifo in FIFOS}
        close_graded_window(self.logger)
        fields = {
            "noise_level": after["noise"],
            "biw_level": after["biw"],
            "strobes": OFF_STROBES,
            "hold_clk": held,
            "expect_hold_clk_min": hold,
            "t_noise_word_clk": words["noise"] if words["noise"] else "none",
            "t_biw_word_clk": words["biw"] if words["biw"] else "none",
        }
        if reason:
            fields["reason"] = reason
        self.chk.ok(
            "OBS-OFF",
            not reason and held >= hold and after["noise"] == 0 and after["biw"] == 0,
            **fields,
        )

    async def _words_over_strobes(self, strobes: int, bound: int) -> tuple[list[int], int | None]:
        """The clock of each ``esrc_compress_vld_o`` word, counted from a strobe of
        ``esrc_decor_valid_o``, up to the ``strobes``-th strobe after it, inclusive, and
        the clock of that last strobe: None when it is missing after ``bound`` clocks."""
        dut = cocotb.top
        seen = None
        clocks = 0
        words: list[int] = []
        for _ in range(bound):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            strobe = self.rd(dut.esrc_decor_valid_o)
            if seen is None:
                if strobe:
                    seen = 0
                continue
            clocks += 1
            if self.rd(dut.esrc_compress_vld_o):
                words.append(clocks)
            seen += strobe
            if seen == strobes:
                await NextTimeStep()
                return words, clocks
        await NextTimeStep()
        return words, None

    # --- lock leg (steps 21-26) ------------------------------------------------------------
    async def _write_raw(self, fifo: str, raw: int) -> None:
        if fifo == "noise":
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(raw, 0))
        else:
            await self._wr(ESRC_BIW_OBS_CTRL, _val("BIW_OBS_CTRL", RAW_ENABLE=raw))

    async def _read_raw(self, fifo: str) -> int:
        if fifo == "noise":
            return _get(await self._rd(ESRC_NOISE_OBS_CTRL), "NOISE_OBS_CTRL", "RAW_ENABLE")
        return _get(await self._rd(ESRC_BIW_OBS_CTRL), "BIW_OBS_CTRL", "RAW_ENABLE")

    async def _lock(self) -> int:
        await self._wr(ESRC_FIPS_LOCK, _val("FIPS_LOCK", LOCK=1))
        return _get(await self._rd(ESRC_FIPS_LOCK), "FIPS_LOCK", "LOCK")

    async def _lock1(self, fifo: str, z: int) -> int | None:
        """Locked at 1; returns t_cap (None if capture never reached 2 words)."""
        plan = self.plan
        await self._setup()
        self._drive(0, z)
        open_graded_window(TEST, self.logger)
        t0 = self._now()
        await self._write_raw(fifo, 1)
        raw_rb = await self._read_raw(fifo)
        cap = self._bound(f"cap_{fifo}", 2 * OBS_WORD_CAP * 20)
        ok2, _, t_cap = await self._poll_level(fifo, lambda x: x >= 2, cap)
        t_cap = self._now() - t0 if ok2 else None
        okk, _, _ = await self._poll_level(fifo, lambda x: x >= plan.k, cap)
        lock = await self._lock()
        level_at_lock = await self._level(fifo)
        self.chk.ctrl(
            "OBS-LOCK",
            raw_rb == 1 and lock == 1 and ok2,
            fifo=fifo,
            locked_at=1,
            raw_readback=raw_rb,
            lock=lock,
            level_2_reached=int(ok2),
        )
        words: list[int] = []
        pop_ok = ok2 and okk
        pop_bound = LAT_FACTOR * t_cap if t_cap else cap
        if pop_ok:
            for _ in range(level_at_lock + LOCK_EXTRA_POPS):
                ok, _, _ = await self._poll_level(fifo, lambda x: x > 0, pop_bound)
                if not ok:
                    pop_ok = False
                    break
                words.append(await self._pop(fifo))
        flush_after: int | str = "n/a"
        flush_fields: dict = {}
        value_ok = True
        flush_ok = True
        if fifo == "noise":
            last = words[-LOCK_EXTRA_POPS:]
            value_ok = len(last) == LOCK_EXTRA_POPS and all(w == _word(z) for w in last)
            # FLUSH under the lock (entropy_source.adoc:827: it discards the buffered
            # words). LOCK_FLUSH_WORDS words of z are buffered, then the lane changes to
            # 1 - z and FLUSH_NEW_WORDS more words are captured, so the FIFO holds old
            # words of z and words of the new value at the FLUSH. The sample clock is
            # stopped across the FLUSH, so no word completes between the FLUSH and the
            # LEVEL read, and LEVEL reads 0 after it. Every word popped after
            # the FLUSH completed after it, so it holds new samples only (the lane leg
            # grades the same: words 2 on of a change hold the new value); a word of z or
            # a mixed word popped after the FLUSH is a word the FLUSH kept.
            okz, _, _ = await self._poll_level(fifo, lambda x: x >= LOCK_FLUSH_WORDS, pop_bound)
            self._drive(0, 1 - z)
            lc = await self._level(fifo)
            okc, _, _ = await self._poll_level(fifo, lambda x: x >= lc + FLUSH_NEW_WORDS, pop_bound)
            okf = okz and okc
            await self._stop_samples()
            before = await self._level(fifo)
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, 0, flush=1))
            flush_after = await self._level(fifo)
            self._start_samples()
            okn, m, _ = await self._poll_level(fifo, lambda x: x >= FLUSH_NEW_WORDS, pop_bound)
            post = [await self._pop(fifo) for _ in range(m)] if okn else []
            new, old = _word(1 - z), _word(z)
            olds = sum(1 for w in post if w == old)
            not_new = sum(1 for w in post if w != new)
            flush_ok = (
                okf and okn and flush_after == 0 and bool(post) and olds == 0 and not_new == 0
            )
            flush_fields = {
                "noise_flush_level_before": before,
                "flush_old_words_after": olds,
                "flush_not_new_words": not_new,
                "flush_words": len(post),
                "flush_expect": f"0x{new:08x}",
            }
            if not (okf and okn):
                flush_fields["flush_reason"] = f"timeout:level bound={pop_bound}"
        close_graded_window(self.logger)
        fields = {
            "fifo": fifo,
            "locked_at": 1,
            "level_at_lock": level_at_lock,
            "post_lock_pops": len(words),
            "expect_pops": level_at_lock + LOCK_EXTRA_POPS,
            "noise_flush_level_after": flush_after,
            **flush_fields,
            "capture_clk": t_cap if t_cap is not None else "none",
            "wait_clk": pop_bound,
        }
        if fifo == "noise":
            fields["last_words"] = [f"0x{w:08x}" for w in words[-LOCK_EXTRA_POPS:]]
            fields["expect"] = f"0x{_word(z):08x}"
        if not pop_ok:
            fields["reason"] = f"timeout:level bound={pop_bound}"
        self.chk.ok(
            "OBS-LOCK",
            pop_ok and len(words) == level_at_lock + LOCK_EXTRA_POPS and value_ok and flush_ok,
            **fields,
        )
        if t_cap is not None:
            self._learn(f"cap_{fifo}", t_cap)
        return t_cap

    async def _lock0(self, fifo: str, z: int, t_cap: int | None) -> None:
        await self._setup()
        self._drive(0, z)
        noise = fifo == "noise"
        addr, reg = (
            (ESRC_NOISE_OBS_CTRL, "NOISE_OBS_CTRL")
            if noise
            else (ESRC_BIW_OBS_CTRL, "BIW_OBS_CTRL")
        )
        # LANE_SEL 12 to 15 keeps lane 0 and is not held by the lock, so its readback
        # shows that the refused write reached the register. BIW_OBS_CTRL has no such field.
        sel = self.plan.same_sel
        ctrl0 = await self._rd(addr)
        raw0 = _get(ctrl0, reg, "RAW_ENABLE")
        open_graded_window(TEST, self.logger)
        lock = await self._lock()
        data = _noise_ctrl(1, sel) if noise else _val(reg, RAW_ENABLE=1)
        resp = await self.esrc.wr_locked(addr, data)
        self.chk.info("LOCK0-RESP", fifo=fifo, b=resp_name(resp))
        ctrl_rb = await self._rd(addr)
        raw_rb = _get(ctrl_rb, reg, "RAW_ENABLE")
        sel0 = _get(ctrl0, reg, "LANE_SEL") if noise else "n/a"
        sel_rb = _get(ctrl_rb, reg, "LANE_SEL") if noise else "n/a"
        wait = LOCK0_WAIT_FACTOR * t_cap if t_cap else 0
        if wait:
            await ClockCycles(cocotb.top.clk_i, wait)
        level = await self._level(fifo)
        # Keep the window open two clocks past the STATUS read so the FCOV sampler sees it.
        await ClockCycles(cocotb.top.clk_i, 2)
        close_graded_window(self.logger)
        self.chk.ctrl(
            "OBS-LOCK",
            t_cap is not None
            and raw0 == 0
            and lock == 1
            and resp >= 0
            and raw_rb == 0
            and (not noise or (sel0 == 0 and sel_rb == sel)),
            fifo=fifo,
            locked_at=0,
            ctrl_locked1_capture_clk=t_cap if t_cap is not None else "none",
            raw_before=raw0,
            lock=lock,
            b_seen=int(resp >= 0),
            post_lock_write_readback=raw_rb,
            lane_sel_before=sel0,
            lane_sel_after=sel_rb,
            lane_sel_written=sel if noise else "n/a",
        )
        self.chk.ok(
            "OBS-LOCK",
            t_cap is not None and level == 0,
            fifo=fifo,
            locked_at=0,
            level=level,
            capture_clk=t_cap if t_cap is not None else "none",
            wait_clk=wait,
        )

    # --- sample-clock sequence leg ---------------------------------------------------------
    def _clk_ps(self) -> int:
        t = round(self.cfg.sys_clk_period_ns * 1000)
        if t % 2:
            raise ValueError(f"clk_i period {t} ps is odd: no whole-ps falling edge")
        return t

    async def _seq_leg(self) -> None:
        """CHK-OBS-SEQ and CHK-SYNC-DEPTH at a sample period of 8 x clk_i + 2 ps, then
        INFO-FAST at 2 x clk_i + 2 ps, then CHK-OBS-OVF-KEEP at 8 x clk_i + 2 ps."""
        plan = self.plan
        lane = plan.seq_lane
        t = self._clk_ps()
        last = SAMPLE_GUARD_PS + SAMPLE_DRIFT_PS * (SEQ_BITS - 1)
        if last > t // 2 - SAMPLE_GUARD_PS:
            raise ValueError(f"sample edge offset {last} ps leaves the guard of a {t} ps clk_i")
        await self._setup(clean=False)
        reg = f"GENERATOR_{lane}_SAMPLE_CLK_CONFIG"
        addr = sym(f"ENTROPY_SOURCE_{reg}_REG_ADDR")
        # entropy_source.adoc GENERATOR_<n>_SAMPLE_CLK_CONFIG: the divide of a lane
        # changes only while its generator is disabled.
        await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE", ENABLE=0))
        await self._wr(addr, _val(reg, SAMPLE_CLK_DIVIDE=0))
        await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE"))
        div = _get(await self._rd(addr), reg, "SAMPLE_CLK_DIVIDE")
        sel = _get(await self._rd(ESRC_RING_OSC_CTRL), "RING_OSC_CTRL", "SAMPLE_CLK_SELECT")
        self.chk.ctrl(
            "OBS-SEQ",
            div == 0 and not (sel >> lane) & 1,
            lane=lane,
            sample_clk_divide=div,
            sample_clk_select=f"0x{sel:03x}",
        )
        open_graded_window(TEST, self.logger)
        slow = await self._seq_window(lane, plan.seq, SEQ_PERIOD_CLK, window="sync", depth=True)
        self._grade_seq(lane, plan.seq, slow)
        fast = await self._seq_window(lane, plan.fast, FAST_PERIOD_CLK, window="fast", depth=False)
        close_graded_window(self.logger)
        await self._ovf_keep_leg(lane)
        self.restart_clock(SCLK, self.cfg.entropy_clk_period_ns)
        self._release_stuck()
        got = [(w >> j) & 1 for w in fast["words"] for j in range(32)]
        lost, rep = _indel_align(got, plan.fast)
        self.chk.ctrl(
            "OBS-FAST",
            fast["edges"] == len(plan.fast)
            and fast["pre"]["raw_enable"] == 1
            and fast["pre"]["level_before"] == 0,
            lane=lane,
            edges=fast["edges"],
            raw_enable=fast["pre"]["raw_enable"],
            level_before=fast["pre"]["level_before"],
        )
        self.chk.info(
            "FAST",
            lane=lane,
            period_ps=fast["period_ps"],
            edges=fast["edges"],
            expect_edges=len(plan.fast),
            level=fast["level"],
            bits_captured=len(got),
            lost=lost,
            repeated=rep,
            words=[f"0x{w:08x}" for w in fast["words"]],
            expect=[f"0x{w:08x}" for w in _words(plan.fast)],
            **fast["pre"],
        )

    async def _ovf_keep_leg(self, lane: int) -> None:
        """CHK-OBS-OVF-KEEP: a full noise observe FIFO keeps its oldest words."""
        bits = self.plan.ovf_seq
        await self._wr(ESRC_INTR_STATUS, NOISE_OVF)
        intr_pre = await self._rd(ESRC_INTR_STATUS)
        ovf_pre = int(bool(intr_pre & NOISE_OVF))
        biw_ovf_pre = int(bool(intr_pre & BIW_OVF))
        res = await self._seq_window(
            lane, bits, SEQ_PERIOD_CLK, window="ovf_keep", depth=False, clk_log=True
        )
        intr = await self._rd(ESRC_INTR_STATUS)
        ovf = int(bool(intr & NOISE_OVF))
        biw_ovf = int(bool(intr & BIW_OVF))
        await self._wr(ESRC_INTR_STATUS, NOISE_OVF)
        dropped = OVF_SEQ_WORDS - OBS_FIFO_DEPTH
        keep = {o: _offset_words(bits, 0, OBS_FIFO_DEPTH, o) for o in PACK_OFFSETS}
        drop = {o: _offset_words(bits, dropped, OBS_FIFO_DEPTH, o) for o in PACK_OFFSETS}
        self.chk.ctrl(
            "OBS-OVF-KEEP",
            ovf_pre == 0
            and biw_ovf_pre == 0
            and all(keep[a] != drop[b] for a in PACK_OFFSETS for b in PACK_OFFSETS),
            lane=lane,
            overflow_before=ovf_pre,
            biw_overflow_before=biw_ovf_pre,
            seq_words=OVF_SEQ_WORDS,
        )
        clk = set(res["clk_times"])
        hit = tuple(k for k, ts in enumerate(res["times"]) if ts in clk)
        kept = range(32, 32 * OBS_FIFO_DEPTH)
        self.chk.ctrl(
            "OBS-OVF-CLK-EDGE",
            len(hit) > 0
            and hit == self.plan.ovf_clk_edges
            and all(k in kept and bits[k] != bits[k - 1] for k in hit),
            lane=lane,
            clk_edge_samples=list(hit),
            expect_clk_edge_samples=list(self.plan.ovf_clk_edges),
            bits_at=[f"{bits[k - 1]}{bits[k]}" for k in hit],
            clk_edges=len(res["clk_times"]),
        )
        words = res["words"]
        offset = next((o for o in PACK_OFFSETS if words == keep[o]), None)
        ref = keep[0 if offset is None else offset]
        oldest_dropped = next((o for o in PACK_OFFSETS if words == drop[o]), None)
        timeout = res["edges"] != len(bits)
        bad = [w for w in range(min(OBS_FIFO_DEPTH, len(words))) if words[w] != ref[w]]
        fields = {
            "lane": lane,
            "seq_words": OVF_SEQ_WORDS,
            "edges": res["edges"],
            "expect_edges": len(bits),
            "overflow": ovf,
            "biw_overflow": biw_ovf,
            "level": res["level"],
            "expect_level": OBS_FIFO_DEPTH,
            "popped": len(words),
            "pack_offset": "none" if offset is None else offset,
            "matches_oldest_dropped": int(oldest_dropped is not None),
            "bad_words": bad[:8],
        }
        if timeout:
            fields["reason"] = f"timeout:sample_edges driven={res['edges']}"
        self.chk.ok(
            "OBS-OVF-KEEP",
            not timeout
            and ovf == 1
            and biw_ovf == 0
            and res["level"] == OBS_FIFO_DEPTH
            and len(words) == OBS_FIFO_DEPTH
            and offset is not None,
            **fields,
        )

    async def _seq_window(
        self,
        lane: int,
        bits,
        period_clk: int,
        *,
        window: str,
        depth: bool,
        clk_log: bool = False,
    ) -> dict:
        """Drive ``bits`` on ``lane``, one bit per sample edge, from a stopped sample clock;
        returns the edges driven, the edge times, the depth samples and the popped words.
        ``window`` names the window in the log lines. ``clk_log`` (with ``depth`` False)
        records the clk_i rising edge times of the window."""
        dut = cocotb.top
        t = self._clk_ps()
        period = period_clk * t + SAMPLE_DRIFT_PS
        period_ns = period / 1000
        n = len(bits)
        # Preamble: the lane carries the complement of bit 0 on the running clock, so
        # sample edge 0 changes the synchronized bit.
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        await self._pop_to_empty("noise")
        dut.esrc_noise_stuck_val_i.value = (1 - bits[0]) << lane
        dut.esrc_noise_stuck_en_i.value = 1 << lane
        self.restart_clock(SCLK, period_ns)
        await ClockCycles(dut.clk_i, PREAMBLE_PERIODS * (period_clk + 1) + PREAMBLE_CLK)
        self.restart_clock(SCLK, period_ns, SCLK_STOP_PS)
        await ClockCycles(dut.clk_i, DRAIN_CLK)
        pre_bit = (self.rd(dut.esrc_noise_bit_o, mask=1 << lane) >> lane) & 1
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, lane))
        raw = await self._read_raw("noise")
        level0 = await self._level("noise")
        pre = {
            "raw_enable": raw,
            "level_before": level0,
            "preamble_bit": pre_bit,
            "expect_preamble_bit": 1 - bits[0],
        }
        if depth:
            self.chk.ctrl(
                "OBS-SEQ",
                raw == 1 and level0 == 0 and pre_bit == 1 - bits[0],
                window=window,
                lane=lane,
                period_ps=period,
                **pre,
            )
        dut.esrc_noise_stuck_val_i.value = bits[0] << lane
        times: list[int] = []
        clk_times: list[int] = []
        samples: list[tuple[int, int, int]] = []
        decor: dict = {"clocks": 0, "first": None}
        done = Event()
        watched = Event()

        async def drive() -> None:
            for k in range(n):
                await RisingEdge(dut.entropy_rosc_sample_clk_i)
                times.append(get_sim_time("ps"))
                if k + 1 < n:
                    dut.esrc_noise_stuck_val_i.value = bits[k + 1] << lane
            self.restart_clock(SCLK, period_ns, SCLK_STOP_PS)
            done.set()

        async def watch(bound: int) -> None:
            # Sample edge k is seen as a 0 -> 1 change of the pin between two clk_i
            # rising edges; the bit is read at the 1st and the 2nd of them.
            prev = self.rd(dut.entropy_rosc_sample_clk_i)
            open_k: int | None = None
            first = 0
            k = 0
            for cycle in range(bound):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                clk_times.append(get_sim_time("ps"))
                lvl = self.rd(dut.entropy_rosc_sample_clk_i)
                bit = (self.rd(dut.esrc_noise_bit_o, mask=1 << lane) >> lane) & 1
                dec = (self.rd(dut.esrc_decor_noise_o, mask=1 << lane) >> lane) & 1
                decor["clocks"] += 1
                if dec != bit and decor["first"] is None:
                    decor["first"] = (cycle, clk_times[-1], bit, dec)
                if open_k is not None:
                    samples.append((open_k, first, bit))
                    open_k = None
                if prev == 0 and lvl == 1:
                    open_k, first = k, bit
                    k += 1
                prev = lvl
                if k >= n and open_k is None:
                    break
            await NextTimeStep()
            watched.set()

        async def clocks() -> None:
            while True:
                await RisingEdge(dut.clk_i)
                clk_times.append(get_sim_time("ps"))

        await RisingEdge(dut.clk_i)
        t_ref = get_sim_time("ps")
        high = self.rd(dut.entropy_rosc_sample_clk_i)
        # A clock restarts high: from a high pin its first rising edge is one period later.
        lead = (period_clk + SAMPLE_LEAD_CLK) * t + SAMPLE_GUARD_PS
        phase = lead - period if high else lead
        bound = (n + 2) * (period_clk + 1) + period_clk + 2 * SAMPLE_LEAD_CLK
        watcher = cocotb.start_soon(watch(bound)) if depth else None
        clocker = cocotb.start_soon(clocks()) if clk_log and not depth else None
        self.restart_clock(SCLK, period_ns, phase)
        driver = cocotb.start_soon(drive())
        await First(done.wait(), ClockCycles(dut.clk_i, bound))
        if not done.is_set():
            driver.cancel()
            self.restart_clock(SCLK, period_ns, SCLK_STOP_PS)
        if clocker is not None:
            clocker.cancel()
        if watcher is not None:
            await First(watched.wait(), ClockCycles(dut.clk_i, bound))
        await ClockCycles(dut.clk_i, DRAIN_CLK)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        level = await self._level("noise")
        words = [await self._pop("noise") for _ in range(min(level, FIFO_DEPTH_MAX))]
        self.logger.info(
            "INFO-SEQ-WINDOW window=%s lane=%d period_ps=%d t_ref=%d phase_ps=%d edges=%d level=%d",
            window,
            lane,
            period,
            t_ref,
            phase,
            len(times),
            level,
        )
        return {
            "period_ps": period,
            "edges": len(times),
            "times": times,
            "clk_times": clk_times,
            "samples": samples,
            "decor": decor,
            "level": level,
            "words": words,
            "pre": pre,
        }

    def _edge_distance(self, times: list[int], clk_times: list[int]) -> int | None:
        """Smallest distance (ps) of a sample edge from a clk_i rising or falling edge."""
        t = self._clk_ps()
        best: int | None = None
        for ts in times:
            i = bisect_right(clk_times, ts) - 1
            if i < 0:
                return None
            ph = ts - clk_times[i]
            d = min(ph, abs(ph - t // 2), t - ph)
            best = d if best is None else min(best, d)
        return best

    def _grade_seq(self, lane: int, bits, res: dict) -> None:
        n = len(bits)
        timeout = res["edges"] != n
        expect = _words(bits)
        words = res["words"]
        bad = [
            w
            for w in range(max(len(words), len(expect)))
            if w >= len(words) or w >= len(expect) or words[w] != expect[w]
        ]
        fields = {
            "lane": lane,
            "period_ps": res["period_ps"],
            "edges": res["edges"],
            "level": res["level"],
            "expect_level": SEQ_WORDS,
            "pair": list(SEQ_PAIR),
            "bad_words": bad,
            "words": [f"0x{w:08x}" for w in words],
            "expect": [f"0x{w:08x}" for w in expect],
        }
        if timeout:
            fields["reason"] = f"timeout:sample_edges driven={res['edges']}"
        self.chk.ok(
            "OBS-SEQ",
            not timeout and res["level"] == SEQ_WORDS and not bad,
            **fields,
        )
        dist = self._edge_distance(res["times"], res["clk_times"])
        self.chk.ctrl(
            "SYNC-DEPTH",
            dist is not None and dist >= SAMPLE_GUARD_PS and not timeout,
            lane=lane,
            edges=res["edges"],
            min_edge_distance_ps=dist if dist is not None else "none",
            guard_ps=SAMPLE_GUARD_PS,
            drift_ps=SAMPLE_DRIFT_PS,
        )
        early = []
        late = []
        transitions = 0
        for k, first, second in res["samples"]:
            prev = bits[k - 1] if k else 1 - bits[0]
            if bits[k] != prev:
                transitions += 1
                if first != prev:
                    early.append(k)
            if second != bits[k]:
                late.append(k)
        expect_tr = sum(1 for k in range(n) if bits[k] != (bits[k - 1] if k else 1 - bits[0]))
        fields = {
            "lane": lane,
            "sample_edges": len(res["samples"]),
            "expect_edges": n,
            "transitions": transitions,
            "expect_transitions": expect_tr,
            "changed_at_edge1": len(early),
            "wrong_at_edge2": len(late),
            "first_early": early[0] if early else "none",
            "first_late": late[0] if late else "none",
        }
        if timeout:
            fields["reason"] = f"timeout:sample_edges driven={res['edges']}"
        self.chk.ok(
            "SYNC-DEPTH",
            not timeout
            and len(res["samples"]) == n
            and transitions == expect_tr
            and transitions > 0
            and not early
            and not late,
            **fields,
        )
        decor = res["decor"]
        fields = {"lane": lane, "graded_clocks": decor["clocks"]}
        if decor["first"] is not None:
            cycle, ts, bit, dec = decor["first"]
            fields.update(cycle=cycle, time_ps=ts, noise_bit=bit, decor_noise=dec)
        self.chk.ok(
            "OBS-NOISE-TO-DECOR",
            decor["clocks"] > 0 and decor["first"] is None,
            **fields,
        )

    # --- coincident-access legs --------------------------------------------------------
    def _axi(self):
        return self.env.axi_agent.driver.axi

    def _raw_write(self, addr: int, data: int):
        """One 32-bit write on the AXI master itself; returns its event."""
        return self._axi().init_write(
            address=addr, data=(data & ALL_ONES).to_bytes(4, "little"), size=2
        )

    def _raw_read(self, addr: int):
        """One 32-bit read on the AXI master itself; returns its event."""
        return self._axi().init_read(address=addr, length=4, size=2)

    async def _wait_events(self, evs) -> bool:
        """Wait up to COIN_OP_CYCLES clk_i for every event; True if all completed."""
        clk = cocotb.top.clk_i
        for _ in range(COIN_OP_CYCLES):
            if all(ev.is_set() for ev in evs):
                return True
            await RisingEdge(clk)
        return all(ev.is_set() for ev in evs)

    @staticmethod
    def _ev_resp(ev) -> int:
        return worst_resp(getattr(ev.data, "resp", None)) if ev.is_set() else -1

    @staticmethod
    def _ev_rdata(ev) -> int:
        return int.from_bytes(bytes(ev.data.data), "little") & ALL_ONES if ev.is_set() else -1

    async def _write_latency(self, addr: int, data: int) -> int:
        """clk_i rising edges from the issue of one raw write to its B response."""
        clk = cocotb.top.clk_i
        await RisingEdge(clk)
        ev = self._raw_write(addr, data)
        for n in range(COIN_OP_CYCLES):
            if ev.is_set():
                return n
            await RisingEdge(clk)
        raise AssertionError(f"timeout:B of the write to 0x{addr:08x} in {COIN_OP_CYCLES} clk_i")

    async def _edges(self, lane: int, bits) -> int:
        """Drive ``bits`` on ``lane``, one per sample edge, from the stopped sample clock.

        The period is SEQ_PERIOD_CLK x clk_i + SAMPLE_DRIFT_PS and the first edge lies
        SAMPLE_GUARD_PS after a clk_i rising edge, as in the sequence windows. The
        clock stops after the last edge. Returns the sample edges seen up to the end of
        the drain, so an edge from any other clock makes the count differ from n.
        """
        n = len(bits)
        if n == 0:
            return 0
        dut = cocotb.top
        t = self._clk_ps()
        period = SEQ_PERIOD_CLK * t + SAMPLE_DRIFT_PS
        period_ns = period / 1000
        dut.esrc_noise_stuck_val_i.value = bits[0] << lane
        dut.esrc_noise_stuck_en_i.value = 1 << lane
        done = Event()
        count = 0

        async def drive() -> None:
            nonlocal count
            while True:
                await RisingEdge(dut.entropy_rosc_sample_clk_i)
                count += 1
                if count < n:
                    dut.esrc_noise_stuck_val_i.value = bits[count] << lane
                elif count == n:
                    self.restart_clock(SCLK, period_ns, SCLK_STOP_PS)
                    done.set()

        await RisingEdge(dut.clk_i)
        high = self.rd(dut.entropy_rosc_sample_clk_i)
        lead = (SEQ_PERIOD_CLK + SAMPLE_LEAD_CLK) * t + SAMPLE_GUARD_PS
        self.restart_clock(SCLK, period_ns, lead - period if high else lead)
        task = cocotb.start_soon(drive())
        bound = (n + 2) * (SEQ_PERIOD_CLK + 1) + 2 * SAMPLE_LEAD_CLK
        await First(done.wait(), ClockCycles(dut.clk_i, bound))
        if not done.is_set():
            self.restart_clock(SCLK, period_ns, SCLK_STOP_PS)
        await ClockCycles(dut.clk_i, DRAIN_CLK)
        task.cancel()
        return count

    async def _aimed(self, lane: int, bit: int, d: int, addr: int, data: int) -> tuple[int, int]:
        """One sample edge carrying ``bit``, d clk_i after a raw write of ``data`` to ``addr``.

        From the stopped sample clock: the write is issued on the COIN_WRITE_CLK-th
        clk_i rising edge after a reference edge, and the sample edge lies
        (COIN_WRITE_CLK + d) x clk_i + SAMPLE_GUARD_PS after the reference edge. The
        clock stops after that edge. Returns (sample edges seen up to the end of the
        drain, B code; -1 if none).
        """
        dut = cocotb.top
        t = self._clk_ps()
        period = COIN_PERIOD_CLK * t + SAMPLE_DRIFT_PS
        period_ns = period / 1000
        dut.esrc_noise_stuck_val_i.value = bit << lane
        dut.esrc_noise_stuck_en_i.value = 1 << lane
        seen = Event()
        count = 0

        async def one() -> None:
            nonlocal count
            while True:
                await RisingEdge(dut.entropy_rosc_sample_clk_i)
                count += 1
                if count == 1:
                    self.restart_clock(SCLK, period_ns, SCLK_STOP_PS)
                    seen.set()

        await RisingEdge(dut.clk_i)
        high = self.rd(dut.entropy_rosc_sample_clk_i)
        edge_at = (COIN_WRITE_CLK + d) * t + SAMPLE_GUARD_PS
        phase = edge_at - period if high else edge_at
        if phase < 0:
            raise ValueError(f"aim d={d} puts the sample edge inside one sample period")
        self.restart_clock(SCLK, period_ns, phase)
        task = cocotb.start_soon(one())
        await ClockCycles(dut.clk_i, COIN_WRITE_CLK)
        ev = self._raw_write(addr, data)
        await First(
            seen.wait(), ClockCycles(dut.clk_i, COIN_WRITE_CLK + abs(d) + 4 * COIN_PERIOD_CLK)
        )
        if not seen.is_set():
            self.restart_clock(SCLK, period_ns, SCLK_STOP_PS)
        await self._wait_events([ev])
        await ClockCycles(dut.clk_i, DRAIN_CLK)
        task.cancel()
        return count, self._ev_resp(ev)

    async def _pop_words(self) -> list[int]:
        level = await self._level("noise")
        return [await self._pop("noise") for _ in range(min(level, FIFO_DEPTH_MAX))]

    async def _restart_packer(self, lane: int) -> bool:
        """Capture off, a lane change and back, FIFO empty, capture on, then word a2 in and out:
        the next sample is bit 0 of a word (entropy_source.rdl LANE_SEL: "Changing lanes
        restarts packing"), LEVEL is 0, and RPTR is not 0 where a lane change clears it.
        Returns whether 32 sample edges were seen and the pop returned a2."""
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, (lane + 1) % NUM_LANES))
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        await self._pop_to_empty("noise")
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, lane))
        # A word in and out moves RPTR off 0, so a FLUSH that does not clear RPTR leaves
        # LEVEL above 0.
        n = await self._edges(lane, self.coin.a2)
        return await self._pop("noise") == _words(self.coin.a2)[0] and n == 32

    async def _coin_legs(self) -> None:
        """Coincident-access legs on the sequence lane (divide 0, external sample clock)."""
        seed = self.random_seed()
        self.coin = draw_coin_plan(seed)
        lane = self.plan.seq_lane
        self.chk.info("COIN-PLAN", lane=lane, plan=self.coin.describe())
        await self._stop_samples()
        await self._wr(ESRC_INTR_STATUS, NOISE_OVF | FIFO_ERROR)
        edges = await self._sample_edges(COIN_QUIET_CLK)
        intr = await self._rd(ESRC_INTR_STATUS)
        self.chk.ctrl(
            "OBS-COIN-CLEAN",
            edges == 0 and not intr & (NOISE_OVF | FIFO_ERROR),
            sample_edges=edges,
            quiet_clk=COIN_QUIET_CLK,
            noise_obs_overflow=int(bool(intr & NOISE_OVF)),
            fifo_error=int(bool(intr & FIFO_ERROR)),
        )
        d_star = await self._raw_off_leg(lane)
        await self._flush_push_leg(lane, d_star)
        await self._flush_full_leg(lane, d_star)
        s_star = await self._flush_pop_leg(lane)
        await self._flush_pop_empty_leg(lane, s_star)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        await self._pop_to_empty("noise")
        self.restart_clock(SCLK, self.cfg.entropy_clk_period_ns)

    async def _raw_off_try(self, lane: int, d: int, *, fresh: bool = False) -> dict:
        """31 samples of b, then a RAW_ENABLE=0 write and the 32nd sample edge d clk_i after it."""
        p = self.coin
        restarted = await self._restart_packer(lane)
        n = await self._edges(lane, p.b[:31])
        seen, resp = await self._aimed(lane, p.b[31], d, ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        level = await self._level("noise")
        rec = {
            "d": d,
            "valid": restarted and n == 31 and seen == 1 and resp == 0,
            "hit": level > 0,
            "level": level,
        }
        if fresh:
            await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, lane))
            rec["fresh_edges"] = await self._edges(lane, p.c)
            rec["valid"] = rec["valid"] and rec["fresh_edges"] == len(p.c)
            rec["words"] = await self._pop_words()
        return rec

    async def _raw_off_leg(self, lane: int) -> int:
        """CTRL-OBS-RAW-OFF-STIM: a RAW_ENABLE=0 write aimed at the strobe of the 32nd sample.

        The aim is the first d with no word, next to a d with one word: the first d at
        which the 32nd sample finds the capture off. Returns that d.
        """
        lat = await self._write_latency(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        hi = max(lat, COIN_D_LO + 2)
        ok, lo, d_star, log = await _search(COIN_D_LO, hi, lambda d: self._raw_off_try(lane, d))
        self.coin_d = d_star if ok else None
        self.chk.info(
            "OBS-RAW-OFF-SEARCH",
            b_latency_clk=lat,
            attempts=[f"d{r['d']}:l{r['level']}:v{int(r['valid'])}" for r in log],
        )
        self.chk.ctrl(
            "OBS-RAW-OFF-STIM",
            ok and d_star - lo == 1,
            last_word_d=lo,
            first_no_word_d=d_star,
            searched=f"[{COIN_D_LO},{hi}]",
        )
        rec = await self._raw_off_try(lane, d_star, fresh=True)
        self.chk.ctrl(
            "OBS-RAW-OFF-WORDS",
            rec["valid"],
            d=d_star,
            edges_valid=int(rec["valid"]),
            fresh_edges=rec["fresh_edges"],
        )
        self.chk.obs(
            "RAW-OFF-WORDS",
            d=d_star,
            edges_valid=int(rec["valid"]),
            level_after_aim=rec["level"],
            fresh_edges=rec["fresh_edges"],
            words=[f"0x{w:08x}" for w in rec["words"]],
            c_word=f"0x{_words(self.coin.c)[0]:08x}",
        )
        return d_star

    async def _push_try(self, lane: int, d: int, *, flush: int) -> dict:
        """31 samples of b, then a NOISE_OBS_CTRL write with FLUSH=``flush`` (capture on)
        and the 32nd sample edge d clk_i after it; then 32 samples of c and every word
        popped."""
        p = self.coin
        level_pre, _, rptr_pre = await self._status_fields("noise")
        n = await self._edges(lane, p.b[:31])
        seen, resp = await self._aimed(
            lane, p.b[31], d, ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, lane, flush=flush)
        )
        level_post = await self._level("noise")
        ovf = int(bool(await self._rd(ESRC_INTR_STATUS) & NOISE_OVF))
        fresh = await self._edges(lane, p.c)
        words = await self._pop_words()
        level_end = await self._level("noise")
        return {
            "valid": n == 31 and seen == 1 and resp == 0 and fresh == 32,
            "level_pre": level_pre,
            "rptr_pre": rptr_pre,
            "level_post": level_post,
            "ovf_post": ovf,
            "words": words,
            "level_end": level_end,
        }

    def _grade_push(self, name: str, d: int | None, rec: dict, old: set[int]) -> None:
        p = self.coin
        want, b_word = _words(p.c)[0], _words(p.b)[0]
        words = rec["words"]
        kept_old = sum(1 for w in words if w in old)
        # b is aimed at the FLUSH cycle; no text states whether a word completed there stays.
        allowed = words in ([want], [b_word, want])
        self.chk.info(
            f"{name}-WORD",
            level_after_flush=rec["level_post"],
            noise_obs_overflow=rec["ovf_post"],
            b_word_kept=int(b_word in words),
        )
        self.chk.ok(
            name,
            d is not None and rec["valid"] and kept_old == 0 and allowed and rec["level_end"] == 0,
            d=d if d is not None else "none",
            level_before=rec["level_pre"],
            old_words_after=kept_old,
            words=len(words),
            popped=[f"0x{w:08x}" for w in words[:4]],
            expect=f"[0x{want:08x}]|[0x{b_word:08x},0x{want:08x}]",
            level_end=rec["level_end"],
        )

    async def _flush_push_leg(self, lane: int, d: int) -> None:
        """CHK-OBS-FLUSH-PUSH: a FLUSH aimed at the strobe of the 32nd sample, FIFO not full."""
        p = self.coin
        neg = NEG_FLUSH_PUSH in cocotb.plusargs
        if neg:
            self.chk.info(
                "NEG-CONTROL", plusarg=NEG_FLUSH_PUSH, stimulus="aimed write with FLUSH 0"
            )
        restarted = await self._restart_packer(lane)
        n = await self._edges(lane, p.a)
        rec = await self._push_try(lane, d, flush=int(not neg))
        rec["valid"] = rec["valid"] and restarted and n == 32
        self.chk.ctrl(
            "OBS-FLUSH-PUSH-STIM",
            self.coin_d is not None and rec["valid"] and rec["level_pre"] == 1,
            d=d,
            level_before=rec["level_pre"],
            rptr_before=rec["rptr_pre"],
        )
        self._grade_push("OBS-FLUSH-PUSH", self.coin_d, rec, {_words(p.a)[0]})
        await self._restart_packer(lane)

    async def _flush_full_leg(self, lane: int, d: int) -> None:
        """CHK-OBS-FLUSH-FULL: a FLUSH aimed at the strobe of the 32nd sample, FIFO full."""
        p = self.coin
        neg = NEG_FLUSH_FULL in cocotb.plusargs
        if neg:
            self.chk.info(
                "NEG-CONTROL", plusarg=NEG_FLUSH_FULL, stimulus="aimed write with FLUSH 0"
            )
        restarted = await self._restart_packer(lane)
        # An exact count leaves no partly packed word behind the full FIFO.
        fill = await self._edges(lane, (p.z,) * (32 * OBS_FIFO_DEPTH))
        await self._wr(ESRC_INTR_STATUS, NOISE_OVF)
        ovf_pre = int(bool(await self._rd(ESRC_INTR_STATUS) & NOISE_OVF))
        rec = await self._push_try(lane, d, flush=int(not neg))
        rec["valid"] = rec["valid"] and restarted
        self.chk.ctrl(
            "OBS-FLUSH-FULL-STIM",
            fill == 32 * OBS_FIFO_DEPTH
            and self.coin_d is not None
            and rec["valid"]
            and rec["level_pre"] == OBS_FIFO_DEPTH
            and ovf_pre == 0,
            d=d,
            level_before=rec["level_pre"],
            rptr_before=rec["rptr_pre"],
            noise_obs_overflow_before=ovf_pre,
            fill_edges=fill,
        )
        self._grade_push("OBS-FLUSH-FULL", self.coin_d, rec, {_word(p.z)})
        await self._wr(ESRC_INTR_STATUS, NOISE_OVF)
        await self._restart_packer(lane)

    async def _pop_try(
        self, lane: int, s: int, preload, *, flush: int = 1, fresh=None, neg: str | None = None
    ) -> dict:
        """Preload words, capture off, then a FLUSH write and a NOISE_OBS_RDATA read
        issued s clk_i apart (s < 0: the read first); optionally 32 fresh samples after.

        ``neg`` names a value of NEG_FLUSH_POP_EMPTY; it adds the stimulus of that
        control and changes nothing that is graded.

        With no preload the write also sets RAW_ENABLE, read before and directly after
        the pair: the state of an empty FIFO does not show that the write landed. The
        sample clock is stopped, so RAW_ENABLE captures nothing before ``fresh``.
        """
        dut = cocotb.top
        restarted = await self._restart_packer(lane)
        n = 0
        for bits in preload:
            n += await self._edges(lane, bits)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        level_pre, _, rptr_pre = await self._status_fields("noise")
        raw_pre = raw_post = None
        if not preload:
            raw_pre = await self._read_raw("noise")
        await RisingEdge(dut.clk_i)
        ctrl = _noise_ctrl(int(not preload), lane, flush=flush)
        if s >= 0:
            evw = self._raw_write(ESRC_NOISE_OBS_CTRL, ctrl)
            if s:
                await ClockCycles(dut.clk_i, s)
            evr = self._raw_read(ESRC_NOISE_OBS_RDATA)
        else:
            evr = self._raw_read(ESRC_NOISE_OBS_RDATA)
            await ClockCycles(dut.clk_i, -s)
            evw = self._raw_write(ESRC_NOISE_OBS_CTRL, ctrl)
        done = await self._wait_events([evw, evr])
        if not preload:
            raw_post = await self._read_raw("noise")
        if neg == "flush":
            await self._capture(lane, fresh)
        level_post, w_post, r_post = await self._status_fields("noise")
        if neg == "flush":
            await self._pop("noise")
        rec = {
            "s": s,
            "valid": restarted
            and done
            and n == 32 * len(preload)
            and level_pre == len(preload)
            and self._ev_resp(evw) == 0
            and self._ev_resp(evr) == 0,
            "rdata": self._ev_rdata(evr),
            "level_pre": level_pre,
            "rptr_pre": rptr_pre,
            "raw_pre": raw_pre,
            "raw_post": raw_post,
            "level_post": level_post,
            "ptr_post": (w_post - r_post) % OBS_FIFO_DEPTH,
        }
        rec["hit"] = bool(preload) and rec["rdata"] == _words(preload[0])[0]
        if fresh is not None:
            rec["fresh_edges"] = await self._capture(lane, fresh)
            rec["valid"] = rec["valid"] and rec["fresh_edges"] == len(fresh)
            level_f, w_f, r_f = await self._status_fields("noise")
            word = await self._pop("noise") if level_f else None
            if neg == "end":
                await self._capture(lane, self.coin.c)
            level_e, w_e, r_e = await self._status_fields("noise")
            if neg == "error":
                await self._wr(ESRC_INTR_TEST, FIFO_ERROR)
            intr = await self._rd(ESRC_INTR_STATUS)
            if neg == "error":
                await self._wr(ESRC_INTR_STATUS, FIFO_ERROR)
            rec.update(
                level_fresh=level_f,
                ptr_fresh=(w_f - r_f) % OBS_FIFO_DEPTH,
                word=word,
                level_end=level_e,
                ptr_end=(w_e - r_e) % OBS_FIFO_DEPTH,
                fifo_error=int(bool(intr & FIFO_ERROR)),
            )
        return rec

    async def _capture(self, lane: int, bits) -> int:
        """Capture on, drive ``bits`` on ``lane``, capture off. Returns the edges seen."""
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(1, lane))
        n = await self._edges(lane, bits)
        await self._wr(ESRC_NOISE_OBS_CTRL, _noise_ctrl(0, lane))
        return n

    def _grade_pop(self, name: str, s: int | None, rec: dict) -> None:
        want = _words(self.coin.c)[0]
        self.chk.info(
            f"{name}-RDATA",
            s=s if s is not None else "none",
            rdata=f"0x{rec['rdata']:08x}" if rec["rdata"] >= 0 else "none",
            level_before=rec["level_pre"],
        )
        word = rec.get("word")
        self.chk.ok(
            name,
            s is not None
            and rec["valid"]
            and rec["level_post"] == 0
            and rec["ptr_post"] == 0
            and rec["level_fresh"] == 1
            and rec["ptr_fresh"] == 1
            and word == want
            and rec["level_end"] == 0
            and rec["ptr_end"] == 0
            and rec["fifo_error"] == 0,
            s=s if s is not None else "none",
            level_after_flush=rec["level_post"],
            wptr_minus_rptr_after_flush=rec["ptr_post"],
            fresh_edges=rec["fresh_edges"],
            level_fresh=rec["level_fresh"],
            wptr_minus_rptr_fresh=rec["ptr_fresh"],
            word=f"0x{word:08x}" if word is not None else "none",
            expect=f"0x{want:08x}",
            level_end=rec["level_end"],
            wptr_minus_rptr_end=rec["ptr_end"],
            fifo_error=rec["fifo_error"],
        )

    async def _flush_pop_leg(self, lane: int) -> int | None:
        """CHK-OBS-FLUSH-POP: a NOISE_OBS_RDATA pop in the FLUSH cycle, FIFO not empty.

        The read returns the head word up to and in the FLUSH cycle and not after it
        (the FIFO is then empty). The last skew s that returns the head word, next to
        an s that does not, puts the read in the FLUSH cycle. Returns that s.
        """
        p = self.coin
        ok, s_star, s_miss, log = await _search(
            -COIN_S_SPAN, COIN_S_SPAN, lambda s: self._pop_try(lane, s, (p.a,))
        )
        self.chk.info(
            "OBS-FLUSH-POP-SEARCH",
            attempts=[f"s{r['s']}:0x{r['rdata'] & ALL_ONES:08x}:v{int(r['valid'])}" for r in log],
        )
        self.chk.ctrl(
            "OBS-FLUSH-POP-STIM",
            ok and s_miss - s_star == 1,
            last_head_s=s_star,
            first_no_head_s=s_miss,
            searched=f"[{-COIN_S_SPAN},{COIN_S_SPAN}]",
        )
        s = s_star if ok else None
        neg = NEG_FLUSH_POP in cocotb.plusargs
        if neg:
            self.chk.info("NEG-CONTROL", plusarg=NEG_FLUSH_POP, stimulus="FLUSH 0 with two words")
        rec = await self._pop_try(lane, s_star, (p.a, p.a2), flush=int(not neg), fresh=p.c)
        self.chk.ctrl(
            "OBS-FLUSH-POP-AIM",
            s is not None and rec["hit"],
            s=s if s is not None else "none",
            rdata=f"0x{rec['rdata'] & ALL_ONES:08x}",
            head=f"0x{_words(p.a)[0]:08x}",
            rptr_before=rec["rptr_pre"],
        )
        self._grade_pop("OBS-FLUSH-POP", s, rec)
        return s

    async def _flush_pop_empty_leg(self, lane: int, s: int | None) -> None:
        """CHK-OBS-FLUSH-POP-EMPTY: a NOISE_OBS_RDATA pop in the FLUSH cycle, FIFO empty."""
        p = self.coin
        neg = cocotb.plusargs.get(NEG_FLUSH_POP_EMPTY)
        if neg is True:
            neg = "fresh"
        if neg is not None:
            assert neg in NEG_POP_EMPTY_PARTS, (
                f"+{NEG_FLUSH_POP_EMPTY}={neg}: expected one of {NEG_POP_EMPTY_PARTS}"
            )
            self.chk.info("NEG-CONTROL", plusarg=NEG_FLUSH_POP_EMPTY, part=neg)
        fresh = {"fresh": p.c[:31], "word": tuple(b ^ 1 for b in p.c)}.get(neg, p.c)
        rec = await self._pop_try(lane, 0 if s is None else s, (), fresh=fresh, neg=neg)
        self.chk.ctrl(
            "OBS-FLUSH-POP-EMPTY-STIM",
            s is not None
            and rec["valid"]
            and rec["level_pre"] == 0
            and rec["raw_pre"] == 0
            and rec["raw_post"] == 1,
            s=s if s is not None else "none",
            level_before=rec["level_pre"],
            rptr_before=rec["rptr_pre"],
            raw_enable_before=rec["raw_pre"],
            raw_enable_after=rec["raw_post"],
        )
        self._grade_pop("OBS-FLUSH-POP-EMPTY", s, rec)

    # --- ring-output leg ----------------------------------------------------------------
    async def _ring_bits(self) -> tuple[str, int]:
        """The 12 synchronized noise bits, MSB first, after the settle time, and the
        sample clock edges, rising and falling, seen in it."""
        t = self._clk_ps()
        span = 2 * SAMPLE_DIV_MAX * round(self.cfg.entropy_clk_period_ns * 1000)
        edges = await self._sample_edges(ceil(span / t) + RING_SYNC_CLK)
        await ReadOnly()
        value = cocotb.top.esrc_noise_bit_o.value
        bits = getattr(value, "binstr", None) or str(value)
        await NextTimeStep()
        return bits.strip(), edges

    async def _ring_noise_leg(self) -> None:
        """CHK-RING-NOISE-LANE, then CTRL-RING-NOISE-STIM and CTRL-RING-NOISE-RELEASE."""
        dut = cocotb.top
        word = self.plan.ring_word
        phases = {
            "drive": (word, word ^ ALL_LANES),
            "one_hot": tuple(1 << j for j in range(NUM_LANES)),
            "one_cold": tuple(ALL_LANES ^ (1 << j) for j in range(NUM_LANES)),
        }
        sel = _get(await self._rd(ESRC_RING_OSC_CTRL), "RING_OSC_CTRL", "SAMPLE_CLK_SELECT")
        edges: list[int] = []

        async def read() -> str:
            bits, n = await self._ring_bits()
            edges.append(n)
            return bits

        async def drive(w: int) -> str:
            dut.esrc_noise_ext_i.value = w ^ ALL_LANES
            dut.esrc_ring_noise_val_i.value = w
            dut.esrc_ring_noise_en_i.value = 1
            return await read()

        def want(w: int) -> str:
            return f"{w:0{NUM_LANES}b}"

        try:
            for phase, words in phases.items():
                got = [await drive(w) for w in words]
                self.chk.ok(
                    "RING-NOISE-LANE",
                    all(g == want(w) for g, w in zip(got, words)),
                    phase=phase,
                    driven=[f"0x{w:03x}" for w in words],
                    noise_bit=[_hex_lanes(g) for g in got],
                    bad_words=[f"0x{w:03x}" for g, w in zip(got, words) if g != want(w)],
                )
            await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE", ENABLE=0))
            off = _get(await self._rd(ESRC_RING_OSC_ENABLE), "RING_OSC_ENABLE", "ENABLE")
            driven, freed = [], []
            for w in phases["drive"]:
                driven.append(await drive(w))
                dut.esrc_ring_noise_en_i.value = 0
                freed.append(await read())
        finally:
            dut.esrc_ring_noise_en_i.value = 0
            dut.esrc_ring_noise_val_i.value = 0
            dut.esrc_noise_ext_i.value = self.noise.held_bits()
        await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE"))
        # Two divided sample periods hold 2 x SAMPLE_DIV_MAX clock periods of two edges.
        need = 4 * SAMPLE_DIV_MAX
        self.chk.ctrl(
            "RING-NOISE-STIM",
            sel == 0 and min(edges) >= need,
            sample_clk_select=f"0x{sel:03x}",
            waits=len(edges),
            min_sample_edges=min(edges),
            need_sample_edges=need,
        )
        self.chk.ctrl(
            "RING-NOISE-RELEASE",
            off == 0
            and driven == [want(w) for w in phases["drive"]]
            and freed[0] == freed[1]
            and set(freed[0]) <= set("01"),
            ring_enable=f"0x{off:03x}",
            driven=[f"0x{w:03x}" for w in phases["drive"]],
            noise_bit_driven=[_hex_lanes(b) for b in driven],
            noise_bit_released=[_hex_lanes(b) for b in freed],
        )
