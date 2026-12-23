# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC per-lane health testers under exact lane patterns, and the 32-bit tester.

Contract (``hw/ip/entropy_source/doc/architecture.adoc`` Health Testing and SHA-256
Whitening; ``hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc``):
  * Each of the 12 generators runs the repetition, adaptive-proportion (APT) and
    Markov testers on its own byte stream, with one shared set of limits and
    one shared window (architecture.adoc:123, :125, :127). A failure latches
    ``GENERATOR_n_HEALTH_STATUS`` with the ``HEALTH_TEST_STATUS`` allocation:
    bit 0 repetition, bit 3 APT, bits 4 and 5 Markov high and low
    (architecture.adoc:127; entropy_source.adoc:423).
  * ``HEALTH_TEST_CTRL.ENABLE`` bits 0, 1 and 2 enable the repetition, APT and
    Markov testers; disabling a tester clears its state (entropy_source.adoc:256).
  * ``REPETITION_LIMIT`` is the maximum run, ``PROB_01_THRESHOLD`` the maximum and
    ``PROB_10_THRESHOLD`` the minimum alternation count, ``APT_PROPORTION_1BIT``
    the maximum and ``APT_PROPORTION_LO`` the minimum one count per lane
    (entropy_source.adoc:254, :275, :276, :326, :336).
  * The generator status is RW1C (entropy_source.adoc:423).
  * ``HEALTH_TEST_STATUS`` latches the failures of the 32-bit stream tester; bit 3
    is APT high or low (entropy_source.adoc:27). ``APT_PROPORTION_LO`` = 0
    disables the low-side test (entropy_source.adoc:336).
  * A constant-zero 32-bit stream fails the low APT and the low Markov tests:
    ``HEALTH_TEST_STATUS`` bits 3 and 5, ``APT_LO_TOTAL_FAILS``,
    ``MARKOV_LO_TOTAL_FAILS`` and ``INTR_STATUS.HEALTH_TEST_FAILED``
    (entropy_source.adoc:68, :70, :148). With the low side disabled, a constant
    word with a lane at 1 fails the 32-bit APT high test: bit 3. It also makes
    ``APT_HI_TOTAL_FAILS`` non-zero (entropy_source.adoc:67, :326); which tester
    instances that counter counts is not stated.
  * The BIW stage computes y = a*b + c in GF(2^8) on the 12 lane bytes
    (architecture.adoc:116), so constant-zero lanes give a zero 32-bit word: its
    one count and alternation count are 0, below the maximum one count
    (``APT_PROPORTION_1BIT``, entropy_source.rdl:394) and the maximum alternation
    count (``PROB_01_THRESHOLD``, entropy_source.rdl:340). No high-side test fails:
    ``HEALTH_TEST_STATUS`` bit 4 (architecture.adoc:127), ``APT_HI_TOTAL_FAILS`` and
    ``MARKOV_HI_TOTAL_FAILS`` (entropy_source.rdl:831, :851) stay 0.
  * With whitening on, 16 input words give 8 digest words
    (architecture.adoc:143; entropy_source.adoc:104).

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense of a TEST_DEV image
with ``SIP_DIS`` = ``SYS_DIS`` = 0, ``+esrc_noise_force``. SW_RESET_N baseline 0x20: only the TRNG domain runs. The
pattern noise driver (``env/sep_esrc_pattern_noise.py``) runs from before the
first TRNG reset release to the end of the leaf. Every start is a TRNG reset,
the eight defined ``INTR_ENABLE`` bits set, and the clean start
(``seq_lib/sep_esrc_clean_start_seq.py``) with ``ALERT_THRESHOLD`` = 0 and
``HEALTH_TEST_CTRL.ENABLE`` = 7. The second pattern trial, the Markov-high limit
trial, the last limit trial and the all-off leg start with ``ALERT_THRESHOLD`` at
its field maximum, so a failing window counts towards the alert and the alert
does not fire. Every window that a check uses runs the
lane-byte control, except the windows of the full-window leg: at a strobe period
of 8 clocks a byte of an alternate lane holds bits of different words
(architecture.adoc:108, the 29-stage chain), and the word count between the two
wraps of each window is the control there. A window is W strobes of
``esrc_decor_valid_o``.

Randomization (``SepSeededRng`` from the run seed, drawn before any stimulus):
the lanes of the bias70 and bias30 trials (two different lanes), their windows
(two different windows of 1024, 2048 and 4096), the order of the two pattern
trials, the order of the three limit trials, the half-period L of the square
lanes, the balanced masks and permutation, the bias one positions, the square
phases and the alternate start values (the full-window leg drives the same
alternate lanes); then the window (1024 or 2048) and the
drawn ``HEALTH_TEST_CTRL.ENABLE`` value (1 to 4) of the all-off leg, the
``MIN_ENTROPY_H`` code H (0x02 to the field maximum) of the copy leg, the
order in which that leg tries the other codes for H', the lane of the
window-length leg, and the lane, APT limit T (W/4 to W/2) and pre-reset one
count p (W/32 to W/4) of the reset-window leg (W = 2048).

Checkers:
  CHK-HT-TRIP      after 3W words of a bias pattern on lane k, of the bits
                   {0,3,4,5} of GENERATOR_k_HEALTH_STATUS exactly bit 3 is set.
  CHK-HT-PASS      bits 0, 4 and 5 of GENERATOR_k_HEALTH_STATUS read 0 in the
                   same trial (clean limits). Control (CTRL-HT-PASS-LIMITS): the
                   five limit fields read back the clean limits of W with the
                   trip limit of the trial, before the pattern starts.
  CHK-HT-OTHERS    the other 11 generator statuses read 0 in the same trial.
  CHK-HT-APT-LO-ALL
                   window W = 1024, the bias30 pattern of the plan on all 12 lanes
                   (19W/64 ones per window on every lane: the pattern repeats every
                   64 words and W is a multiple of 64), then APT_PROPORTION_LO =
                   13W/32 with the other limits clean: after two windows, of the
                   bits {0,3,4,5} exactly bit 3 is set in every generator (part
                   trip). APT_PROPORTION_LO is the minimum allowed per-lane one
                   count at the window boundary (entropy_source.rdl:404), each
                   generator tests its own byte (architecture.adoc:123) with BYPASS
                   and the mask 0xFF, so every bit of the byte is the lane bit
                   (architecture.adoc:108), and the APT tester compares the minimum
                   per-bit count with the low threshold (architecture.adoc:125).
                   Then, with every tester off, a write of 1 to the set bits of each
                   status clears it (part w1c). Controls (CTRL-HT-APT-LO-ALL): the
                   12 statuses read 0 after two windows of the pattern at the clean
                   low limit W/4 (part clean), the five limit fields read back
                   (part limits), and the statuses do not change when the testers
                   are disabled (part hold).
  CHK-HT-ENABLE    with ENABLE bit 1 clear the same bias trial latches no bit 3
                   (control CTRL-HT-ENABLE-APT-CFG: the trip limit and ENABLE = 5
                   read back before the pattern starts);
                   with ENABLE bit 0 cleared while REPETITION_TEST_COUNT reads
                   at least 100, the count reads below 100 and below its value
                   before the write after one window (the run state is cleared;
                   control CTRL-HT-ENABLE-REP-WRITE: ENABLE reads back 6 after
                   the write). After the write and a write of 1 to
                   HEALTH_TEST_STATUS bit 0, that bit reads 0 and still reads 0
                   after the window, and REPCNT_TOTAL_FAILS does not increase
                   across the window: no new repetition failure while the
                   tester is disabled (entropy_source.rdl:352, :820-826).
                   Control CTRL-HT-ENABLE-REP-LIVE: after the window, ENABLE = 7
                   on the same stuck1 stream sets that bit and raises that
                   total within REPETITION_LIMIT + 129 words.
                   INFO-HT-REPCOUNT-AFTER logs the cleared
                   value: graded by CHK-HT-ENABLE; no open specification
                   question. No count is graded past REPETITION_LIMIT: no
                   text states whether the count restarts at a failure while
                   the tester stays enabled.
  CHK-HT-W1C       a write of 1 to the set bits of GENERATOR_k_HEALTH_STATUS
                   clears them. The write runs with every tester disabled, so no
                   window end can latch a bit between the write and the read;
                   control: the bits survive the tester disable.
  CHK-HT-PRESHA    with stuck0 on all lanes and whitening on, 16 whitener input
                   words give 8 digest words, exact: over the span between the
                   first and the last quiet clock of a trace of at least 64 input
                   words (env/sep_esrc_sha_tap.py), 2 x output words ==
                   INPUT_COUNT(first) + input words - INPUT_COUNT(last). Input words
                   are strobes of esrc_whiten_push_o, output words strobes of
                   esrc_compress_vld_o. Control: at least 16 input and 8 output
                   words in the span. A push timeout logs INFO-HT-PRESHA-NOPUSH
                   (not graded; no open specification question) and the check
                   has no evidence.
  CHK-HT-LIMIT     each limit trial (repetition L-3, Markov high W/2-3, Markov
                   low W/L+3, W = 1024) sets exactly the bit of its tester in all
                   12 generators.
  CHK-HT-TOP-ZERO  constant zero: HEALTH_TEST_STATUS bits 3 and 5, non-zero
                   APT_LO and MARKOV_LO totals, INTR_STATUS.HEALTH_TEST_FAILED.
                   The constant-zero, ones, bypass-zero and bypass-sticky legs
                   run at the RDL reset limits, which the five limit fields read
                   back before the pattern starts (CTRL-HT-RESET-LIMITS); the
                   graded lines print the limits read back.
  CHK-HT-TOP-HI    the same constant-zero windows: HEALTH_TEST_STATUS bit 4 reads 0,
                   APT_HI_TOTAL_FAILS and MARKOV_HI_TOTAL_FAILS read 0. Controls:
                   every total reads 0 at the start (CTRL-HT-TOP-ZERO); the same
                   windows trip the APT and Markov low side of the same tester
                   (CHK-HT-TOP-ZERO); the ones leg of the same shard makes
                   APT_HI_TOTAL_FAILS non-zero (CHK-HT-TOP-ONE); the Markov high
                   limit trial (shard 2) sets bit 4 in all 12 generators
                   (CHK-HT-LIMIT tester=mkv_hi).
  CHK-HT-TOP-ONE   constant ones, compressor in use, whitening off,
                   APT_PROPORTION_LO = 0: HEALTH_TEST_STATUS bit 3 (the 32-bit
                   tester, high side only) and a non-zero APT_HI_TOTAL_FAILS (any
                   instance); controls: APT_PROPORTION_LO reads back 0,
                   APT_LO_TOTAL_FAILS does not change over the ones windows, and
                   APT_HI_TOTAL_FAILS reads 0 after the constant-zero leg.
  CHK-HT-ALL-OFF   ENABLE = 0 (entropy_source.rdl:314) and stuck1 on all lanes
                   for 2W words, with MARKOV PROB_10_THRESHOLD = 1 and
                   ALERT_THRESHOLD at its maximum: every GENERATOR_k_HEALTH_STATUS
                   reads 0 and ALERT_SUMMARY_FAIL_COUNTS.ANY_FAIL_COUNT reads 0.
                   Control (CTRL-HT-ALL-OFF): the same pattern with ENABLE = 7 for
                   2W more words latches bits 0, 3 and 5 in every generator and
                   makes ANY_FAIL_COUNT non-zero.
  CHK-HT-ENABLE    (tester=set) after the all-off control, the drawn ENABLE value
                   with the same pattern for 2W words latches in every generator
                   exactly the bits of the enabled testers: bit 0 for ENABLE bit
                   0, bit 3 for bit 1, bit 5 for bit 2.
  CHK-REC-COPY     window 1024 (APT_LIMIT is derived for a 1024-sample window,
                   entropy_source.rdl:971), APT_PROPORTION_LO = 0, every tester
                   off outside a trial: MIN_ENTROPY_H = H, RECOMMENDED_THRESHOLDS
                   RCT_LIMIT C and APT_LIMIT A copied into REPETITION_LIMIT and
                   APT_PROPORTION_1BIT read back exactly (part copy); writes of
                   MIN_ENTROPY_H alone, up to the first code H' whose RCT_LIMIT
                   C' differs from C by at least 3, leave both limits unchanged
                   (part h_only); with H' written and only the repetition
                   tester on, runs of C - 2 words on all lanes latch nothing
                   and runs of C + 1 latch exactly bit 0 in every generator;
                   with only the APT tester on, a 1024-word period with A ones
                   latches nothing and one with A + 1 latches exactly bit 3
                   (entropy_source.rdl:394); C' copied into REPETITION_LIMIT
                   flips the result of a run length graded at C (C + 1 when
                   C' > C, C - 2 when C' < C).
                   REPETITION_LIMIT is the "Maximum allowed" count
                   (entropy_source.rdl:320) and RCT_LIMIT is the SP 800-90B
                   cutoff C (:966), which fails at a run of C: runs of C - 1
                   and C are logged as OBS-REC-COPY-BOUNDARY with their result.
                   A run of C - 1 counts no more than C - 1 wherever the tester
                   enable lands inside it; passes are graded at C - 2 only.
                   Controls (CTRL-REC-COPY): the H readbacks, A + 1 within the
                   window, the cleared statuses and the ENABLE readback before
                   each trial.
  CHK-REC-FIRST-RUN
                   after the threshold copy trials, REPETITION_LIMIT = C
                   (RCT_LIMIT, entropy_source.rdl:966) and only the repetition
                   tester on: the first sample the tester counts after its
                   enable is the first 0 of a run of exactly C - 1 zeros, then
                   a 1, then runs of C - 1 on all lanes. A run of C - 1
                   identical samples passes, the first run after the start of
                   testing included (SP 800-90B 4.4.1, cited by
                   entropy_source.rdl:956-960 and :966; :320), so every
                   GENERATOR_k_HEALTH_STATUS reads 0. The ENABLE write lands
                   between two strobes with stuck0 on every lane, and the
                   square of half-period C - 1 starts its zero run at the word
                   in progress at the write. Control (CTRL-REC-FIRST-RUN):
                   REPETITION_LIMIT reads back C, no strobe comes between the
                   ENABLE write and its readback (at most four tries), ENABLE
                   reads back the repetition bit, the statuses read 0 before
                   the write, that word is the held stuck0 word (all lane bits
                   0) and the pattern from it holds C - 1 zeros then a 1, and the lane-byte control compares the window with no
                   mismatch. The CHK fails when the control is absent.
  CHK-ESRC-HT-BYPASS
                   ``CTRL.BYPASS_ENTROPY_COMPRESSOR`` = 1: the 32-bit health test
                   is clock-gated off (architecture.adoc:47-48; trng.adoc:64-65),
                   so HEALTH_TEST_STATUS (entropy_source.rdl:352) reads 0 after a
                   write of 1 to its set bits and still reads 0 after 3W
                   constant-zero strobes. Control (CTRL-ESRC-HT-BYPASS): CTRL
                   reads back bypass 1 and HEALTH_TEST_CTRL.ENABLE reads back 7
                   before the windows, and the lane-byte control compares at
                   least W zero strobes with no mismatch.
  CHK-ESRC-HT-STICKY
                   only the repetition tester on, window 2048: after a wrap,
                   stuck1 on every lane until HEALTH_TEST_STATUS bit 0 reads 1,
                   then ``CTRL.BYPASS_ENTROPY_COMPRESSOR`` = 1 before the next
                   wrap. HEALTH_TEST_STATUS latches its failure bits until a
                   write of one (entropy_source.rdl:352), so after that wrap bit 0
                   reads 1, and after a write of one to the read value bit 0 reads
                   0. Control (CTRL-ESRC-HT-STICKY): bit 0 read 1 before the
                   bypass write, fewer than W words from the first wrap to the
                   write, CTRL reads back bypass 1, and fewer than 2W words lie
                   between the two wraps, so the bypass write lands inside the
                   window.
  CHK-HT-MKV-HI-COUNTS
                   the Markov-high limit trial (compressor in use, ALERT_THRESHOLD
                   at its field maximum): MARKOV_HI_TOTAL_FAILS.FAIL_COUNT > 0
                   (entropy_source.rdl:851) and ALERT_FAIL_COUNTS.MARKOV_HI_FAIL_COUNT
                   > 0 (:880-881, :900), read while every window of the trial fails.
                   No text states which tester instances the counters count, so the
                   exact counts are not graded. Control (CTRL-HT-MKV-HI-BOTH):
                   HEALTH_TEST_STATUS bit 4 (the 32-bit tester, :352) and bit 4 of at
                   least one GENERATOR_k_HEALTH_STATUS read 1 before the counters, so
                   the trial fails a tester of both levels.
  CHK-HT-WINDOW-LEN
                   window W = 1024, only the APT tester on, APT_PROPORTION_LO = 0,
                   stuck1 on lane k for 2W + 4 words (DECORRELATOR_CTRL.BYPASS bit k
                   and DECORRELATOR_MASK 0xFF, so the lane byte is all ones, and
                   2W + 4 words hold a whole window of W + 1 words): at
                   APT_PROPORTION_1BIT = W, bit 3 of GENERATOR_k_HEALTH_STATUS reads
                   0 (part hold); at W - 1 it reads 1 (part trip). A window holds W
                   words (entropy_source.rdl:330) and the limit is the maximum
                   allowed one count (:394). Control (CTRL-HT-WINDOW-LEN): the
                   window, the limit, APT_PROPORTION_LO, ENABLE, lane k BYPASS and
                   the mask read back before each part.
  CHK-HT-RESET-WINDOW
                   window 2048 (the reset window), only the APT tester on,
                   APT_PROPORTION_LO = 0, APT limit T, every lane 0 except lane k:
                   after a window wrap (esrc_window_wrap_o), p ones on lane k, then
                   the TRNG reset before the window ends; the reset start
                   (SepEsrcCleanStart.run_live) writes the same set-up, and lane k
                   carries a = T - 17 ones inside the first window after the
                   release. At the first wrap, bit 3 of GENERATOR_k_HEALTH_STATUS
                   reads 0: the TRNG reset clears the tester state and counters
                   (architecture.adoc:217-218, :223-224; reset_controller.adoc:
                   208-209). At most 17 strobes come before the decorrelator bypass
                   acts, so the window holds at most a + 17 = T ones. ENABLE bit 1
                   stays 1 from the p ones to the grade, so no tester clear acts.
                   Controls (CTRL-HT-RESET-WINDOW): part pre, the set-up readback,
                   and the p ones end before the reset with fewer than W strobes
                   after the wrap; part post, the readback after the reset start,
                   at most 16 strobes from the release to the end of the reset
                   start, and the a ones inside the first window; part trip, the same p ones and a ones in one
                   window with no reset set bit 3 (p + a > T).
  CHK-HT-FULL-APT  full-window leg (shard 4): W = 0x8000 + 64, strobe period 8
                   (DECORRELATOR_CTRL.SAMPLE_CLK_DIV = 7, architecture.adoc:108),
                   compressor in use, ALERT_THRESHOLD at its field maximum, only the
                   APT and Markov testers on (ENABLE = 6), APT_PROPORTION_LO = 0,
                   PROB_10_THRESHOLD = 0, APT_PROPORTION_1BIT = W - 1 and
                   PROB_01_THRESHOLD = W/2 - 1. Three windows give lanes 0-3,
                   4-7 and 8-11 the roles (stuck1, stuck1, alternate),
                   (alternate, stuck0, stuck1) and (stuck0, alternate, stuck1). In
                   each window every stuck1 lane reads exactly bit 3 of the bits
                   {0,3,4,5} (W ones exceed W - 1: entropy_source.rdl:330, :394) and
                   every stuck0 lane reads 0. Each generator tests its own byte
                   (architecture.adoc:123); with BYPASS and the mask 0xFF every bit
                   of a stuck lane byte is the lane bit (architecture.adoc:108).
  CHK-HT-FULL-MKV  the same windows: every alternate lane reads exactly bit 4. Each
                   tap of the chain sees the lane bit a fixed number of clocks before
                   the byte, so each bit alternates from byte to byte: W/2 ones (no
                   APT trip) and W/2 differing pairs, above W/2 - 1
                   (entropy_source.rdl:340; the pair count of the vendored
                   vendor/lowRISC/opentitan/upstream/hw/ip/entropy_src/doc/theory_of_operation.md,
                   Markov Test). The low Markov side cannot fail at a limit of 0.
                   Controls (CTRL-HT-FULL-PERIOD, CTRL-HT-FULL-WINDOW): the strobe
                   period reads 8 clocks; per window the set-up reads back, the
                   statuses read 0 after the last gap wrap and W strobes lie between
                   the two wraps (esrc_window_wrap_o).
  OBS-HT-FULL-TOP  HEALTH_TEST_STATUS and HT_WATERMARK (selector MARKOV_HI in
                   window a, APT_HI in windows b and c, arbitrary) after each full
                   window, with no expected value: architecture.adoc:116 groups the
                   12 bytes into three sets of four but does not state which lanes
                   form a, b and c, so the 32-bit stream of a window has no
                   specified value, and entropy_source.rdl:792-794 does not state
                   which tester instance the watermark tracks. The open
                   specification question is the BIW byte-to-input map.
Logged only: INFO-HT-FULL-TOTALS, the five total-fail counters before and after
each full window (not graded: entropy_source.rdl:820-867 do not state which tester
instances the totals count; no open specification question).
INFO-ESRC-HT-TOTALS, the five total-fail counters after each limit
trial (not graded, except MARKOV_HI_TOTAL_FAILS > 0 in the Markov-high trial by
CHK-HT-MKV-HI-COUNTS; no open specification question).
INFO-HT-ALERT-COUNTS, the ALERT_FAIL_COUNTS fields and ALERT_THRESHOLD after each
pattern trial and each limit trial, each of which fails one tester type (not
graded, except MARKOV_HI_FAIL_COUNT > 0 in the Markov-high trial by
CHK-HT-MKV-HI-COUNTS; no open specification question).
INFO-ESRC-HT-BYPASS-TOTALS, the APT_LO and MARKOV_LO totals and
INTR_STATUS.HEALTH_TEST_FAILED before and after the constant-zero windows of
CHK-ESRC-HT-BYPASS (not graded: entropy_source.rdl:840-847, :860-867 do not state
which testers feed the totals, and the per-generator testers still see the stuck
lanes in bypass; no open specification question).
INFO-ESRC-HT-STICKY-ANY, ALERT_SUMMARY_FAIL_COUNTS.ANY_FAIL_COUNT before the bypass
write and after the wrap of CHK-ESRC-HT-STICKY (diagnostic, not graded; no open
specification question).
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_bit_watch import SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_esrc_pattern_noise import (
    BIAS30_ONES,
    BIAS70_ONES,
    NUM_LANES,
    Alternate,
    Balanced,
    EsrcStrobeTimeout,
    LanePattern,
    Ones,
    SepEsrcPatternNoise,
    Square,
    Stuck,
    alternate_lane,
    balanced_lanes,
    bias_lane,
    describe,
    square_lane,
)
from env.sep_esrc_sha_tap import BLOCK_WORDS, DIGEST_WORDS, SepEsrcShaTap
from env.sep_fcov_gate import (
    close_graded_window,
    open_graded_window,
    set_open_value_leg_pass,
)
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from env.sep_trial_wait import TrialTimeout
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, sym
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_clean_start_seq import (
    BYPASS_ALL,
    MAX_PRE_CLEAN_STROBES,
    PERIOD_CAP,
    SepEsrcCleanStart,
    SepEsrcLeafSetup,
    clean_limits,
)
from seq_lib.sep_esrc_ht_watermark_seq import APT_HI, MARKOV_HI, SEL_MASK, WATERMARK_MASK

TEST = "sep_esrc_health_pattern_rand_test"

BASELINE_PARK = ("otbn", "aes", "hmac", "kmac", "abr")
WINDOWS = (1024, 2048, 4096)
LIMIT_WINDOW = 1024
RESET_WINDOW = 2048
LIMIT_TRIALS = ("rep", "mkv_hi", "mkv_lo")
SQUARE_LS = (8, 16, 32)
OFF_WINDOWS = (1024, 2048)
DRAWN_ENABLES = (1, 2, 3, 4)
# HEALTH_TEST_CTRL.ENABLE bits 0, 1 and 2: repetition, APT, Markov (entropy_source.rdl:314).
HT_EN_REP, HT_EN_APT, HT_EN_MKV = 1, 2, 4
# Any minimum alternation count above 0 fails a stuck lane, which has none.
MKV_LO_TRIP = 1
SWITCH_WORDS = 4  # words of a pattern change with every tester off
FIRST_RUN_TRIES = 4  # enable writes tried for one with no strobe between write and readback

REPCOUNT_PRE = 100  # REPETITION_TEST_COUNT value that shows a live run
REP_WAIT_SLACK = 128  # words past a repetition count that a polled wait allows
REPCOUNT_PRE_WORDS = REP_WAIT_SLACK + REPCOUNT_PRE
PRESHA_PUSHES = 64
PRESHA_TAIL = 4  # input words past PRESHA_PUSHES, so the trace ends after a quiet clock
DRAIN_POPS = 160
# 2W + 4 words hold a whole window even when it is W + 1 words long.
WINDOW_LEN_WORDS_PAST = 4
# Reset-window leg (window RESET_WINDOW): words between a window or reset edge
# and a burst of ones, and the first burst word after the TRNG reset release.
RESET_MARGIN = 16
RESET_BURST_START = 2 * MAX_PRE_CLEAN_STROBES
# Strobes whose lane byte is not a whole bypassed pattern word: at most
# MAX_PRE_CLEAN_STROBES before the bypass write, and one taken from the chain.
RESET_UNKNOWN = MAX_PRE_CLEAN_STROBES + 1
RESET_LIMITS = (RESET_WINDOW // 4, RESET_WINDOW // 2)
RESET_PRE_ONES = (RESET_WINDOW // 32, RESET_WINDOW // 4)
# Full-window leg. A window of FULL_WINDOW words takes the one count of a stuck1
# lane past 0x8000 and the pair count of an alternate lane past 0x4000. The strobe
# period is FULL_SAMPLE_CLK_DIV + 1 clocks (architecture.adoc:108). Each window
# follows a gap window of FULL_GAP words: the leaf changes the lane patterns,
# waits FULL_LEAD strobes, which hold one strobe to apply the patterns and the
# 29 clocks of the decorrelator chain, and writes FULL_WINDOW at the next wrap.
FULL_WINDOW = 0x8000 + 64
FULL_SAMPLE_CLK_DIV = 7
FULL_GAP = 256
FULL_LEAD = 8
# W ones exceed W - 1 (entropy_source.rdl:394); W/2 pairs exceed W/2 - 1 (:340).
FULL_APT_LIMIT = FULL_WINDOW - 1
FULL_MKV_LIMIT = FULL_WINDOW // 2 - 1
# Lane roles of the three windows, one role each for lanes 0-3, 4-7 and 8-11.
# Every lane is stuck1 in at least one window and alternate in one. Each
# generator tests its own byte (architecture.adoc:123), so the graded statuses do
# not depend on how the BIW stage combines the lane bytes. No specification text
# states which lanes feed which BIW output byte (architecture.adoc:116), so the
# 32-bit stream of a window has no specified value and its results are OBS lines.
# The watermark selectors are arbitrary and no watermark value is graded; window c
# keeps the selector of window b.
FULL_PARTS = (
    ("a", ("stuck1", "stuck1", "alternate")),
    ("b", ("alternate", "stuck0", "stuck1")),
    ("c", ("stuck0", "alternate", "stuck1")),
)
FULL_WATERMARK = {"a": MARKOV_HI, "b": APT_HI}

# Shards (env/sep_shard.py). Every group starts with its own TRNG reset.
# 1: both pattern trials and the APT enable leg, which repeats the first trial,
#    then the all-generator APT low leg, the window-length leg and the
#    reset-window leg.
# 2: the repetition enable leg and the limit trials, which its grade reads (the
#    Markov-high trial also grades the Markov-high counters), then the all-off
#    leg and the threshold copy leg.
# 3: the constant-zero, constant-ones, bypass-zero and bypass-sticky legs; the ones leg
#    reads the zero leg.
# 4: the full-window leg.
SHARD_EVIDENCE = {
    1: (
        "CHK-HT-TRIP",
        "CHK-HT-PASS",
        "CHK-HT-OTHERS",
        "CHK-HT-W1C",
        "CHK-HT-ENABLE",
        "CHK-HT-APT-LO-ALL",
        "CHK-HT-WINDOW-LEN",
        "CHK-HT-RESET-WINDOW",
    ),
    2: (
        "CHK-HT-ENABLE",
        "CHK-HT-LIMIT",
        "CHK-HT-MKV-HI-COUNTS",
        "CHK-HT-ALL-OFF",
        "CHK-REC-COPY",
        "CHK-REC-FIRST-RUN",
    ),
    3: (
        "CHK-HT-PRESHA",
        "CHK-HT-TOP-ZERO",
        "CHK-HT-TOP-HI",
        "CHK-HT-TOP-ONE",
        "CHK-ESRC-HT-BYPASS",
        "CHK-ESRC-HT-STICKY",
    ),
    4: (
        "CHK-HT-FULL-APT",
        "CHK-HT-FULL-MKV",
    ),
}


def _addr(reg: str) -> int:
    return sym(f"ENTROPY_SOURCE_{reg}_REG_ADDR")


def _fbm(reg: str, field: str) -> int:
    return ENTROPY_SOURCE.fields(reg)[field]["bm"]


def _fbp(reg: str, field: str) -> int:
    return ENTROPY_SOURCE.fields(reg)[field]["bp"]


def _timeout_reason(exc: TrialTimeout | EsrcStrobeTimeout) -> str:
    return f"timeout:{exc.what}" if isinstance(exc, TrialTimeout) else "timeout:strobes"


def _freset(reg: str, field: str) -> int:
    return ENTROPY_SOURCE.fields(reg)[field]["reset"]


A_CTRL = _addr("CTRL")
A_INTR_STATUS = _addr("INTR_STATUS")
A_INTR_ENABLE = _addr("INTR_ENABLE")
A_FIFO_STATUS = _addr("FIFO_STATUS")
A_FIFO_RDATA = _addr("FIFO_RDATA")
A_HT_CTRL = _addr("HEALTH_TEST_CTRL")
A_HT_STATUS = _addr("HEALTH_TEST_STATUS")
A_WINDOW = _addr("HEALTH_TEST_WINDOW_SIZE")
A_DECOR_CTRL = _addr("DECORRELATOR_CTRL")
A_DECOR_MASK = _addr("DECORRELATOR_MASK")
A_REP_COUNT = _addr("REPETITION_TEST_COUNT")
A_APT_1BIT = _addr("APT_PROPORTION_1BIT")
A_APT_LO = _addr("APT_PROPORTION_LO")
A_MARKOV = _addr("MARKOV_TEST_PROB_THRESHOLDS")
A_ALERT_THRESHOLD = _addr("ALERT_THRESHOLD")
A_MIN_H = _addr("MIN_ENTROPY_H")
A_REC = _addr("RECOMMENDED_THRESHOLDS")
A_ALERT_FAIL_COUNTS = _addr("ALERT_FAIL_COUNTS")
A_ANY_FAIL = _addr("ALERT_SUMMARY_FAIL_COUNTS")
A_WM_NUM = _addr("HT_WATERMARK_NUM")
A_WM = _addr("HT_WATERMARK")
A_GEN_STATUS = tuple(_addr(f"GENERATOR_{n}_HEALTH_STATUS") for n in range(NUM_LANES))
TOTALS = (
    "REPCNT_TOTAL_FAILS",
    "APT_HI_TOTAL_FAILS",
    "APT_LO_TOTAL_FAILS",
    "MARKOV_HI_TOTAL_FAILS",
    "MARKOV_LO_TOTAL_FAILS",
)
A_TOTALS = {name: _addr(name) for name in TOTALS}

INTR_ENABLE_ALL = ENTROPY_SOURCE.mask("INTR_ENABLE")
M_HT_FAILED = _fbm("INTR_STATUS", "HEALTH_TEST_FAILED")
M_FIFO_LEVEL = _fbm("FIFO_STATUS", "LEVEL")
M_REP_COUNT = _fbm("REPETITION_TEST_COUNT", "REPETITION_COUNT")
M_GEN = ENTROPY_SOURCE.mask("GENERATOR_0_HEALTH_STATUS")
M_HT_STATUS = ENTROPY_SOURCE.mask("HEALTH_TEST_STATUS")
M_APT_LO = _fbm("APT_PROPORTION_LO", "LIMIT")
M_TOTAL = _fbm("REPCNT_TOTAL_FAILS", "FAIL_COUNT")
M_HT_ENABLE = _fbm("HEALTH_TEST_CTRL", "ENABLE")
P_HT_ENABLE = _fbp("HEALTH_TEST_CTRL", "ENABLE")
M_REP_LIMIT = _fbm("HEALTH_TEST_CTRL", "REPETITION_LIMIT")
P_REP_LIMIT = _fbp("HEALTH_TEST_CTRL", "REPETITION_LIMIT")
M_APT_1BIT = _fbm("APT_PROPORTION_1BIT", "LIMIT")
P_APT_1BIT = _fbp("APT_PROPORTION_1BIT", "LIMIT")
M_MIN_H = _fbm("MIN_ENTROPY_H", "H")
P_MIN_H = _fbp("MIN_ENTROPY_H", "H")
H_MAX = M_MIN_H >> P_MIN_H
# RCT_LIMIT is 1 + ceil(20 / H) in 16 bits (entropy_source.rdl:966-967), and
# REPETITION_LIMIT holds 8 bits (:322): code 0x01 gives 321, code 0x02 gives 161.
REC_H_MIN = 0x02
# The copy leg grades a pass at a run of C - 2 (C is at least 3 at H = 0xFF) and
# a flip between C and a C' at least REC_FLIP_GAP away, so that each graded run
# is at least two below or one above both limits.
REC_FLIP_GAP = 3
M_RCT = _fbm("RECOMMENDED_THRESHOLDS", "RCT_LIMIT")
P_RCT = _fbp("RECOMMENDED_THRESHOLDS", "RCT_LIMIT")
M_APT_REC = _fbm("RECOMMENDED_THRESHOLDS", "APT_LIMIT")
P_APT_REC = _fbp("RECOMMENDED_THRESHOLDS", "APT_LIMIT")
M_THR = _fbm("ALERT_THRESHOLD", "THRESHOLD")
P_THR = _fbp("ALERT_THRESHOLD", "THRESHOLD")
ALERT_THR_MAX = M_THR >> P_THR
M_ANY_FAIL = _fbm("ALERT_SUMMARY_FAIL_COUNTS", "ANY_FAIL_COUNT")
P_ANY_FAIL = _fbp("ALERT_SUMMARY_FAIL_COUNTS", "ANY_FAIL_COUNT")
ALERT_FAIL_FIELDS = ENTROPY_SOURCE.fields("ALERT_FAIL_COUNTS")

M_WINDOW = _fbm("HEALTH_TEST_WINDOW_SIZE", "SIZE")
P_WINDOW = _fbp("HEALTH_TEST_WINDOW_SIZE", "SIZE")
M_DECOR_BYPASS = _fbm("DECORRELATOR_CTRL", "BYPASS")
P_DECOR_BYPASS = _fbp("DECORRELATOR_CTRL", "BYPASS")
M_BYTE_MASK = _fbm("DECORRELATOR_MASK", "ENTROPY_BYTE_MASK")
P_BYTE_MASK = _fbp("DECORRELATOR_MASK", "ENTROPY_BYTE_MASK")
BYTE_MASK_ALL = M_BYTE_MASK >> P_BYTE_MASK
M_CTRL_BYPASS = _fbm("CTRL", "BYPASS_ENTROPY_COMPRESSOR")
P_CTRL_BYPASS = _fbp("CTRL", "BYPASS_ENTROPY_COMPRESSOR")
M_DIV = _fbm("DECORRELATOR_CTRL", "SAMPLE_CLK_DIV")
P_DIV = _fbp("DECORRELATOR_CTRL", "SAMPLE_CLK_DIV")
M_PROB_01 = _fbm("MARKOV_TEST_PROB_THRESHOLDS", "PROB_01_THRESHOLD")
P_PROB_01 = _fbp("MARKOV_TEST_PROB_THRESHOLDS", "PROB_01_THRESHOLD")
M_PROB_10 = _fbm("MARKOV_TEST_PROB_THRESHOLDS", "PROB_10_THRESHOLD")
P_PROB_10 = _fbp("MARKOV_TEST_PROB_THRESHOLDS", "PROB_10_THRESHOLD")
# Clocks the leaf holds an FCOV leg pass label before it writes 0.
LEG_LABEL_CLKS = 2

# Status bit allocation (architecture.adoc:127).
BIT_REP, BIT_APT, BIT_MKV_HI, BIT_MKV_LO = 0, 3, 4, 5
GRADED_BITS = (1 << BIT_REP) | (1 << BIT_APT) | (1 << BIT_MKV_HI) | (1 << BIT_MKV_LO)
TRIP_BIT = {"rep": BIT_REP, "mkv_hi": BIT_MKV_HI, "mkv_lo": BIT_MKV_LO}
# The generator status bit of each ENABLE bit; Markov is the low side under stuck1.
ENABLE_BITS = ((HT_EN_REP, BIT_REP), (HT_EN_APT, BIT_APT), (HT_EN_MKV, BIT_MKV_LO))


def enabled_bits(enable: int) -> int:
    """Generator status bits that stuck1 latches with ``enable``."""
    return sum(1 << bit for en, bit in ENABLE_BITS if enable & en)


# Generator status of a full window with only the APT and Markov testers on, the
# low sides at 0 and the limits FULL_APT_LIMIT and FULL_MKV_LIMIT: W ones and no
# pair on a stuck1 lane, no one and no pair on a stuck0 lane, W/2 ones and W/2
# differing pairs on an alternate lane.
FULL_ROLE_BITS = {"stuck1": 1 << BIT_APT, "stuck0": 0, "alternate": 1 << BIT_MKV_HI}


def full_lanes(roles: tuple[str, ...], alternates: tuple[Alternate, ...]) -> list[LanePattern]:
    """The lane patterns of one full window; an alternate lane keeps its drawn start."""
    lanes: list[LanePattern] = []
    for j in range(NUM_LANES):
        role = roles[j // 4]
        lanes.append(alternates[j] if role == "alternate" else Stuck(int(role == "stuck1")))
    return lanes


@dataclass(frozen=True)
class Spread(LanePattern):
    """``ones`` ones in every ``period`` words at evenly spread positions, so every
    run of ``period`` consecutive words holds exactly ``ones`` ones."""

    ones: int
    period: int

    def bit(self, n: int) -> int:
        i = n % self.period
        return (i + 1) * self.ones // self.period - i * self.ones // self.period

    def describe(self) -> str:
        return f"spread({self.ones}/{self.period})"


@dataclass(frozen=True)
class Bursts(LanePattern):
    """1 on the words of each ``(start, count)`` span of absolute word indexes, else 0."""

    spans: tuple[tuple[int, int], ...]

    def bit(self, n: int) -> int:
        return int(any(start <= n < start + count for start, count in self.spans))

    def describe(self) -> str:
        return "bursts(" + ",".join(f"{s}+{c}" for s, c in self.spans) + ")"


# Reset limits of the window 2048 (the RDL reset column).
RESET_REP_LIMIT = _freset("HEALTH_TEST_CTRL", "REPETITION_LIMIT")
# The five limit fields every tester shares, by the CleanLimits names.
LIMIT_FIELDS = (
    ("apt_1bit", "APT_PROPORTION_1BIT", "LIMIT"),
    ("apt_lo", "APT_PROPORTION_LO", "LIMIT"),
    ("prob_01", "MARKOV_TEST_PROB_THRESHOLDS", "PROB_01_THRESHOLD"),
    ("prob_10", "MARKOV_TEST_PROB_THRESHOLDS", "PROB_10_THRESHOLD"),
    ("repetition", "HEALTH_TEST_CTRL", "REPETITION_LIMIT"),
)


@dataclass(frozen=True)
class PatternTrial:
    name: str  # bias70 or bias30
    lane: int
    window: int
    pattern: Ones

    @property
    def tester(self) -> str:
        return "apt_hi" if self.name == "bias70" else "apt_lo"

    @property
    def limit_field(self) -> str:
        """The LIMIT_FIELDS key that ``_write_trip_limit`` writes."""
        return "apt_1bit" if self.name == "bias70" else "apt_lo"

    @property
    def limit(self) -> int:
        # bias70: 45W/64 ones against 19W/32; bias30: 19W/64 ones against 13W/32.
        return 19 * self.window // 32 if self.name == "bias70" else 13 * self.window // 32

    @property
    def stat(self) -> int:
        ones = BIAS70_ONES if self.name == "bias70" else BIAS30_ONES
        return ones * self.window // 64


@dataclass(frozen=True)
class Plan:
    seed: int
    balanced: tuple[Balanced, ...]
    trials: tuple[PatternTrial, ...]  # drawn order
    limit_order: tuple[str, ...]
    half_period: int
    squares: tuple[Square, ...]
    alternates: tuple[Alternate, ...]
    off_window: int
    enable_drawn: int
    rec_h: int
    rec_h_order: tuple[int, ...]
    window_lane: int
    reset_lane: int
    reset_limit: int
    reset_pre_ones: int

    def describe(self) -> str:
        tr = " ".join(
            f"{t.name}:lane={t.lane},window={t.window},limit={t.limit},"
            f"ones={sorted(t.pattern.positions)}"
            for t in self.trials
        )
        return (
            f"trials=[{tr}] limit_order={','.join(self.limit_order)} L={self.half_period} "
            f"squares=[{','.join(s.describe() for s in self.squares)}] "
            f"alternates=[{','.join(a.describe() for a in self.alternates)}] "
            f"off_window={self.off_window} enable_drawn={self.enable_drawn} "
            f"rec_h=0x{self.rec_h:02x} window_lane={self.window_lane} "
            f"reset_lane={self.reset_lane} reset_limit={self.reset_limit} "
            f"reset_pre_ones={self.reset_pre_ones} {describe(self.balanced)}"
        )


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    balanced = tuple(balanced_lanes(rng))
    lanes = rng.sample(range(NUM_LANES), 2)
    windows = rng.sample(WINDOWS, 2)
    b70 = PatternTrial("bias70", lanes[0], windows[0], bias_lane(rng, BIAS70_ONES))
    b30 = PatternTrial("bias30", lanes[1], windows[1], bias_lane(rng, BIAS30_ONES))
    trials = [b70, b30]
    rng.shuffle(trials)
    limit_order = list(LIMIT_TRIALS)
    rng.shuffle(limit_order)
    half_period = rng.choice(SQUARE_LS)
    squares = tuple(square_lane(rng, half_period) for _ in range(NUM_LANES))
    alternates = tuple(alternate_lane(rng) for _ in range(NUM_LANES))
    off_window = rng.choice(OFF_WINDOWS)
    enable_drawn = rng.choice(DRAWN_ENABLES)
    rec_h = rng.randrange(REC_H_MIN, H_MAX + 1)
    rec_h_order = [h for h in range(REC_H_MIN, H_MAX + 1) if h != rec_h]
    rng.shuffle(rec_h_order)
    window_lane = rng.randrange(NUM_LANES)
    reset_lane = rng.randrange(NUM_LANES)
    reset_limit = rng.randrange(RESET_LIMITS[0], RESET_LIMITS[1] + 1)
    reset_pre_ones = rng.randrange(RESET_PRE_ONES[0], RESET_PRE_ONES[1] + 1)
    return Plan(
        seed,
        balanced,
        tuple(trials),
        tuple(limit_order),
        half_period,
        squares,
        alternates,
        off_window,
        enable_drawn,
        rec_h,
        tuple(rec_h_order),
        window_lane,
        reset_lane,
        reset_limit,
        reset_pre_ones,
    )


class _Esrc(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"


@pyuvm.test()
class sep_esrc_health_pattern_rand_test(sep_base_test):
    """Per-lane APT trips, shared limits, enables, W1C, limit trips and the 32-bit tester."""

    required_evidence = (
        "CHK-HT-TRIP",
        "CHK-HT-PASS",
        "CHK-HT-OTHERS",
        "CHK-HT-ENABLE",
        "CHK-HT-W1C",
        "CHK-HT-APT-LO-ALL",
        "CHK-HT-PRESHA",
        "CHK-HT-LIMIT",
        "CHK-HT-TOP-ZERO",
        "CHK-HT-TOP-HI",
        "CHK-HT-TOP-ONE",
        "CHK-HT-ALL-OFF",
        "CHK-REC-COPY",
        "CHK-REC-FIRST-RUN",
        "CHK-ESRC-HT-BYPASS",
        "CHK-ESRC-HT-STICKY",
        "CHK-HT-MKV-HI-COUNTS",
        "CHK-HT-WINDOW-LEN",
        "CHK-HT-RESET-WINDOW",
        "CHK-HT-FULL-APT",
        "CHK-HT-FULL-MKV",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        shard = sep_shard(self, SHARD_EVIDENCE)
        self.write_esrc_fifo_access_image()
        await self.bring_up_no_cpu(park=BASELINE_PARK)
        self.logger.info("BASELINE sw_reset_n=0x%02x", self.swrst.value)
        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.esrc = _Esrc(self)
        self.clk = SepBitWatch(dut.rst_ni, {"rst_ni": 0}, name="clk_count").start()
        self.noise = SepEsrcPatternNoise(logger=self.logger)
        # The testers run from the TRNG reset release, so balanced noise runs before it.
        self.noise.start(plan.balanced)
        self.p: int | None = None
        self.setup = SepEsrcLeafSetup(self, self.swrst, self.noise)

        # The first start is bring-up (SepEsrcLeafSetup raises). A later set-up or
        # strobe wait that times out fails the check of its trial (reason=timeout) and
        # the leaf goes on with the next trial, which starts with its own TRNG reset.
        def runs(group: int) -> bool:
            return shard is None or shard == group

        trip_results: dict[str, bool] = {}
        if runs(1):
            for i, trial in enumerate(plan.trials):
                trip_results[trial.name] = await self._guard(
                    self._pattern_trial(trial, thr=ALERT_THR_MAX if i else 0),
                    ("HT-TRIP",),
                    False,
                    pattern=trial.name,
                    lane=trial.lane,
                )
            await self._guard(
                self._apt_enable_leg(plan.trials[0], trip_results[plan.trials[0].name]),
                ("HT-ENABLE",),
                None,
                tester="apt",
            )
            await self._guard(self._apt_lo_all_leg(), ("HT-APT-LO-ALL",), None)
            await self._guard(self._window_len_leg(), ("HT-WINDOW-LEN",), None)
            await self._guard(self._reset_window_leg(), ("HT-RESET-WINDOW",), None)
        if runs(2):
            self.rep_timeout = ""
            rep_before, rep_after, rep_top = await self._guard(
                self._rep_enable_leg(), (), (None, None, {}), tester="rep"
            )
            limit_status = await self._limit_trials()
            self._grade_rep_enable(rep_before, rep_after, rep_top, limit_status)
            await self._guard(self._all_off_leg(), ("HT-ALL-OFF", "HT-ENABLE"), None)
            await self._guard(self._rec_copy_leg(), ("REC-COPY", "REC-FIRST-RUN"), None)
        if runs(3):
            apt_hi_zero = await self._guard(self._zero_leg(), ("HT-TOP-ZERO", "HT-TOP-HI"), None)
            await self._guard(self._ones_leg(apt_hi_zero), ("HT-TOP-ONE",), None)
            await self._bypass_zero_leg()
            await self._bypass_sticky_leg()
        if runs(4):
            await self._guard(self._full_window_leg(), ("HT-FULL-APT", "HT-FULL-MKV"), None)
        close_graded_window(self.logger)

        await self.noise.stop()
        await self.clk.stop()
        self.chk.finish()

    async def _guard(self, coro, checks: tuple[str, ...], default, **fields):
        """Run one trial; a set-up or strobe timeout fails ``checks`` with the reason."""
        try:
            return await coro
        except (TrialTimeout, EsrcStrobeTimeout) as exc:
            close_graded_window(self.logger)
            self.noise.byte_check(False)
            reason = _timeout_reason(exc)
            for name in checks:
                self.chk.ok(name, False, reason=reason, bound=exc.bound, **fields)
            if not checks:
                self.rep_timeout = reason
            return default

    # --- bus helpers -----------------------------------------------------------
    async def _rd(self, addr: int) -> int:
        return await self.esrc._rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.esrc._wr(addr, data)

    def _now(self) -> int:
        return self.clk.clk

    async def _ht_ctrl(self, *, enable: int | None = None, rep_limit: int | None = None) -> None:
        """Read-modify-write of HEALTH_TEST_CTRL on its field bits."""
        v = await self._rd(A_HT_CTRL)
        if enable is not None:
            v = (v & ~M_HT_ENABLE) | ((enable << P_HT_ENABLE) & M_HT_ENABLE)
        if rep_limit is not None:
            v = (v & ~M_REP_LIMIT) | ((rep_limit << P_REP_LIMIT) & M_REP_LIMIT)
        await self._wr(A_HT_CTRL, v & ENTROPY_SOURCE.mask("HEALTH_TEST_CTRL"))

    async def _gen_statuses(self) -> list[int]:
        return [(await self._rd(a)) & M_GEN for a in A_GEN_STATUS]

    async def _clear_gen_statuses(self) -> None:
        for addr, s in zip(A_GEN_STATUS, await self._gen_statuses()):
            if s:
                await self._wr(addr, s)

    async def _any_fail(self) -> int:
        return ((await self._rd(A_ANY_FAIL)) & M_ANY_FAIL) >> P_ANY_FAIL

    async def _alert_counts_info(self, tester: str, **extra) -> tuple[int, dict[str, int]]:
        """INFO-HT-ALERT-COUNTS after a trial that fails only ``tester``.

        Returns ALERT_THRESHOLD and the ALERT_FAIL_COUNTS fields by field name.
        """
        raw = await self._rd(A_ALERT_FAIL_COUNTS)
        thr = ((await self._rd(A_ALERT_THRESHOLD)) & M_THR) >> P_THR
        counts = {f: (raw & m["bm"]) >> m["bp"] for f, m in ALERT_FAIL_FIELDS.items()}
        self.chk.info(
            "HT-ALERT-COUNTS",
            tester=tester,
            alert_threshold=thr,
            **{f.lower(): v for f, v in counts.items()},
            **extra,
        )
        return thr, counts

    async def _drain(self) -> None:
        """Pop FIFO_RDATA until FIFO_STATUS.LEVEL reads 0."""
        for _ in range(DRAIN_POPS):
            if (await self._rd(A_FIFO_STATUS)) & M_FIFO_LEVEL == 0:
                return
            await self._rd(A_FIFO_RDATA)
        raise AssertionError(f"ESRC FIFO_STATUS.LEVEL not 0 after {DRAIN_POPS} pops")

    async def _limits(self) -> dict[str, int]:
        """The shared limit fields as read back, by the CleanLimits names."""
        raw = {
            reg: await self._rd(_addr(reg)) for reg in dict.fromkeys(r for _, r, _ in LIMIT_FIELDS)
        }
        return {k: (raw[reg] & _fbm(reg, f)) >> _fbp(reg, f) for k, reg, f in LIMIT_FIELDS}

    async def _write_reset_limits(self, leg: str) -> dict[str, int]:
        """Write the RDL reset limits, read them back and require the reset values.

        Returns the readback (APT_PROPORTION_1BIT.LIMIT, APT_PROPORTION_LO.LIMIT,
        the MARKOV_TEST_PROB_THRESHOLDS word and REPETITION_LIMIT).
        """
        regs = {
            "apt_1bit": (A_APT_1BIT, "APT_PROPORTION_1BIT"),
            "apt_lo": (A_APT_LO, "APT_PROPORTION_LO"),
            "markov": (A_MARKOV, "MARKOV_TEST_PROB_THRESHOLDS"),
        }
        for addr, reg in regs.values():
            await self._wr(addr, ENTROPY_SOURCE.value(reg))
        await self._ht_ctrl(rep_limit=RESET_REP_LIMIT)
        rb = {}
        ok = True
        for key, (addr, reg) in regs.items():
            mask = ENTROPY_SOURCE.mask(reg)
            rb[key] = (await self._rd(addr)) & mask
            ok = ok and rb[key] == ENTROPY_SOURCE.value(reg) & mask
        rb["rep_limit"] = ((await self._rd(A_HT_CTRL)) & M_REP_LIMIT) >> P_REP_LIMIT
        ok = ok and rb["rep_limit"] == RESET_REP_LIMIT
        self.chk.ctrl(
            "HT-RESET-LIMITS",
            ok,
            leg=leg,
            apt_1bit=f"0x{rb['apt_1bit']:x}",
            apt_lo=f"0x{rb['apt_lo']:x}",
            markov=f"0x{rb['markov']:x}",
            rep_limit=rb["rep_limit"],
        )
        return rb

    # --- word-counted waits ----------------------------------------------------
    def _word_bound(self, count: int, window: int) -> int:
        """Clock bound of a wait for ``count`` strobes: the count plus one window."""
        return (count + window) * (self.p or 64)

    async def _wait_words(self, count: int, window: int) -> None:
        await self.noise.wait_words(count, self._word_bound(count, window))

    def _bytes_on(self) -> tuple[int, int]:
        """Turn the lane-byte control on; returns the counts at the start of the span."""
        start = self.noise.byte_control()
        self.noise.byte_check(True)
        return start

    def _bytes_off(self, start: tuple[int, int]) -> None:
        """Turn the lane-byte control off and log CTRL-NOISE-BYTES for the span."""
        self.noise.byte_check(False)
        (c0, m0), (c1, m1) = start, self.noise.byte_control()
        self.chk.ctrl("NOISE-BYTES", m1 == m0 and c1 > c0, compared=c1 - c0, mismatched=m1 - m0)

    async def _pattern_window(self, patterns: list[LanePattern], words: int, window: int) -> None:
        """Apply ``patterns`` at the next strobe, count ``words`` whole words with the
        lane-byte control on, and log the control."""
        start = self._bytes_on()
        self.noise.set_lanes(patterns)
        # The change lands at the next strobe; the words after it are whole.
        await self._wait_words(words + 1, window)
        self._bytes_off(start)

    # --- start sequence ----------------------------------------------------------
    async def _trng_reset(self) -> int:
        return await self.setup.trng_reset()

    async def _start(
        self, window: int, ctrl_fields: dict[str, int] | None = None, thr: int = 0
    ) -> None:
        """Reset sequence, INTR_ENABLE, clean start(W), BOOT_PHASE_DONE, statuses 0."""
        close_graded_window(self.logger)
        mark = await self._trng_reset()
        await self._wr(A_INTR_ENABLE, INTR_ENABLE_ALL)
        cs = SepEsrcCleanStart(
            self,
            self.noise,
            self.plan.balanced,
            window=window,
            ctrl_fields=ctrl_fields,
            health_enable=7,
            extra_writes=(
                (A_ALERT_THRESHOLD, ENTROPY_SOURCE.value("ALERT_THRESHOLD", THRESHOLD=thr)),
            ),
        )
        await cs.run(release_mark=mark)
        self.p = await self.setup.measure_period(self.chk)
        await self.setup.wait_boot_done(self.esrc, window)
        st = await self._gen_statuses()
        self.chk.ctrl(
            "HT-START-ZERO",
            all(s == 0 for s in st),
            window=window,
            gen_status=[f"0x{s:02x}" for s in st],
        )

    def _lanes_with(self, lane: int, pattern: LanePattern) -> list[LanePattern]:
        lanes: list[LanePattern] = list(self.plan.balanced)
        lanes[lane] = pattern
        return lanes

    async def _write_trip_limit(self, trial: PatternTrial) -> None:
        if trial.name == "bias70":
            await self._wr(
                A_APT_1BIT, ENTROPY_SOURCE.value("APT_PROPORTION_1BIT", LIMIT=trial.limit)
            )
        else:
            await self._wr(A_APT_LO, ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=trial.limit))

    # --- pattern trials -----------------------------------------------------------
    async def _pattern_trial(self, trial: PatternTrial, thr: int) -> bool:
        """One bias trial; returns True when lane k latched bit 3."""
        w, k = trial.window, trial.lane
        await self._start(w, thr=thr)
        open_graded_window(TEST, self.logger)
        await self._write_trip_limit(trial)
        lim = await self._limits()
        want = {k2: getattr(clean_limits(w), k2) for k2, _, _ in LIMIT_FIELDS}
        want[trial.limit_field] = trial.limit
        self.chk.ctrl(
            "HT-PASS-LIMITS",
            lim == want,
            pattern=trial.name,
            **lim,
            expect="_".join(str(v) for v in want.values()),
        )
        await self._pattern_window(self._lanes_with(k, trial.pattern), 3 * w, w)
        st = await self._gen_statuses()
        await self._alert_counts_info(trial.tester)
        gk = st[k]
        tripped = gk & GRADED_BITS == 1 << BIT_APT
        self.chk.ok(
            "HT-TRIP",
            tripped,
            pattern=trial.name,
            lane=k,
            window=w,
            tester=trial.tester,
            limit=trial.limit,
            stat=trial.stat,
            gen_status=f"0x{gk:02x}",
        )
        side = gk & ((1 << BIT_REP) | (1 << BIT_MKV_HI) | (1 << BIT_MKV_LO))
        self.chk.ok(
            "HT-PASS",
            side == 0,
            pattern=trial.name,
            lane=k,
            rep_bit=(gk >> BIT_REP) & 1,
            mkv_hi_bit=(gk >> BIT_MKV_HI) & 1,
            mkv_lo_bit=(gk >> BIT_MKV_LO) & 1,
            rep_limit=lim["repetition"],
            prob_01=lim["prob_01"],
            prob_10=lim["prob_10"],
            windows=3,
            ctrl_trip=int(bool(gk & (1 << BIT_APT))),
        )
        others = [s for j, s in enumerate(st) if j != k]
        others_flags = sum(1 << j for j, s in enumerate(st) if j != k and s)
        self.chk.ctrl("HT-OTHERS", bool(gk & (1 << BIT_APT)), lane=k, gen_status=f"0x{gk:02x}")
        self.chk.ok(
            "HT-OTHERS",
            all(s == 0 for s in others),
            pattern=trial.name,
            lane=k,
            other_generators_status=f"0x{others_flags:03x}",
            other_ones=w // 2,
            limit=trial.limit,
            ctrl_lane_latched=int(bool(gk & (1 << BIT_APT))),
        )
        # W1C under disabled testers: no window end can latch a bit between the
        # write and the read. The FCOV window stays open so the read, write-one
        # clear and read of bit 3 sample x_gen_latch.
        before = (await self._rd(A_GEN_STATUS[k])) & M_GEN
        await self._ht_ctrl(enable=0)
        hold = (await self._rd(A_GEN_STATUS[k])) & M_GEN
        self.chk.ctrl(
            "HT-W1C-HOLD",
            hold == before and bool(before & (1 << BIT_APT)),
            before=f"0x{before:02x}",
            after_disable=f"0x{hold:02x}",
        )
        await self._wr(A_GEN_STATUS[k], hold)
        after_raw = await self._rd(A_GEN_STATUS[k])
        after = after_raw & M_GEN
        self.chk.ok(
            "HT-W1C",
            bool(before & (1 << BIT_APT)) and after == 0,
            lane=k,
            before=f"0x{before:02x}",
            after=f"0x{after:02x}",
            rsvd=f"0x{after_raw & ~M_GEN & 0xFFFFFFFF:x}",
        )
        await self._ht_ctrl(enable=7)
        close_graded_window(self.logger)
        return bool(gk & (1 << BIT_APT))

    async def _apt_enable_leg(self, trial: PatternTrial, ctrl_tripped: bool) -> None:
        """The first trial again with HEALTH_TEST_CTRL.ENABLE = 5 (APT disabled)."""
        w, k = trial.window, trial.lane
        await self._start(w)
        open_graded_window(TEST, self.logger)
        await self._ht_ctrl(enable=5)
        await self._write_trip_limit(trial)
        reg = "APT_PROPORTION_1BIT" if trial.name == "bias70" else "APT_PROPORTION_LO"
        a_lim = A_APT_1BIT if trial.name == "bias70" else A_APT_LO
        lim = (await self._rd(a_lim) & _fbm(reg, "LIMIT")) >> _fbp(reg, "LIMIT")
        enable = (await self._rd(A_HT_CTRL) & M_HT_ENABLE) >> P_HT_ENABLE
        self.chk.ctrl(
            "HT-ENABLE-APT-CFG",
            lim == trial.limit and enable == 5,
            reg=reg,
            limit=lim,
            want_limit=trial.limit,
            enable=enable,
            want_enable=5,
        )
        await self._pattern_window(self._lanes_with(k, trial.pattern), 3 * w, w)
        gk = (await self._rd(A_GEN_STATUS[k])) & M_GEN
        close_graded_window(self.logger)
        self.chk.ctrl("HT-ENABLE-APT", ctrl_tripped, pattern=trial.name, ctrl_enabled_trips=1)
        self.chk.ok(
            "HT-ENABLE",
            (gk >> BIT_APT) & 1 == 0,
            tester="apt",
            pattern=trial.name,
            lane=k,
            enable_bit=0,
            latched=(gk >> BIT_APT) & 1,
            count_before="na",
            count_after_disable="na",
            gen_status=f"0x{gk:02x}",
            ctrl_enabled_trips=int(ctrl_tripped),
        )

    # --- all-generator APT low leg ---------------------------------------------------
    async def _apt_lo_all_leg(self) -> None:
        """CHK-HT-APT-LO-ALL: the bias30 pattern on all 12 lanes, below a shared low limit."""
        w = LIMIT_WINDOW
        b30 = next(t for t in self.plan.trials if t.name == "bias30")
        lo = PatternTrial("bias30", b30.lane, w, b30.pattern)
        clean = clean_limits(w)
        await self._start(w)
        await self._pattern_window([lo.pattern] * NUM_LANES, 2 * w, w)
        pre = await self._gen_statuses()
        self.chk.ctrl(
            "HT-APT-LO-ALL",
            all(s == 0 for s in pre),
            part="clean",
            apt_lo=clean.apt_lo,
            ones=lo.stat,
            gen_status_all=[f"0x{s:02x}" for s in pre],
        )
        open_graded_window(TEST, self.logger)
        await self._write_trip_limit(lo)
        lim = await self._limits()
        want = {k: getattr(clean, k) for k, _, _ in LIMIT_FIELDS}
        want["apt_lo"] = lo.limit
        self.chk.ctrl(
            "HT-APT-LO-ALL",
            lim == want,
            part="limits",
            **lim,
            expect="_".join(str(v) for v in want.values()),
        )
        start = self._bytes_on()
        mark = self.noise.mark()
        await self._wait_words(2 * w, w)
        self._bytes_off(start)
        words = self.noise.words_since(mark)
        st = await self._gen_statuses()
        stray = 0
        for s in st:
            stray |= s & GRADED_BITS & ~(1 << BIT_APT)
        self.chk.ok(
            "HT-APT-LO-ALL",
            all(s & GRADED_BITS == 1 << BIT_APT for s in st),
            part="trip",
            window=w,
            limit=lo.limit,
            ones=lo.stat,
            words=words,
            gen_status_all=[f"0x{s:02x}" for s in st],
            other_bits=f"0x{stray:02x}",
        )
        # Every tester is off for the write-one clear, so no window end latches a bit
        # between the write and the read.
        await self._ht_ctrl(enable=0)
        hold = await self._gen_statuses()
        self.chk.ctrl(
            "HT-APT-LO-ALL",
            hold == st,
            part="hold",
            gen_status_all=[f"0x{s:02x}" for s in hold],
        )
        for addr, s in zip(A_GEN_STATUS, hold):
            if s:
                await self._wr(addr, s)
        after = await self._gen_statuses()
        self.chk.ok(
            "HT-APT-LO-ALL",
            any(hold) and all(s == 0 for s in after),
            part="w1c",
            before=[f"0x{s:02x}" for s in hold],
            after=[f"0x{s:02x}" for s in after],
        )
        await self._ht_ctrl(enable=7)
        close_graded_window(self.logger)

    # --- window-length and reset-window legs ----------------------------------------
    async def _apt_only(self, limit: int) -> None:
        """Only the APT tester on, its low side off, ``APT_PROPORTION_1BIT`` = ``limit``.

        ENABLE bit 1 stays 1, so the APT tester state is not cleared.
        """
        await self._ht_ctrl(enable=HT_EN_APT)
        await self._wr(A_APT_LO, ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=0))
        await self._wr(A_APT_1BIT, ENTROPY_SOURCE.value("APT_PROPORTION_1BIT", LIMIT=limit))

    async def _apt_cfg(self, lane: int, limit: int, window: int) -> tuple[bool, dict[str, int]]:
        """Read back the APT-only set-up of ``_apt_only`` and the decorrelator of ``lane``."""
        bypass = ((await self._rd(A_DECOR_CTRL)) & M_DECOR_BYPASS) >> P_DECOR_BYPASS
        cfg = {
            "enable": ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE,
            "apt_1bit": ((await self._rd(A_APT_1BIT)) & M_APT_1BIT) >> P_APT_1BIT,
            "apt_lo": (await self._rd(A_APT_LO)) & M_APT_LO,
            "window_rb": ((await self._rd(A_WINDOW)) & M_WINDOW) >> P_WINDOW,
            "bypass_lane": (bypass >> lane) & 1,
            "byte_mask": ((await self._rd(A_DECOR_MASK)) & M_BYTE_MASK) >> P_BYTE_MASK,
        }
        ok = cfg == {
            "enable": HT_EN_APT,
            "apt_1bit": limit,
            "apt_lo": 0,
            "window_rb": window,
            "bypass_lane": 1,
            "byte_mask": BYTE_MASK_ALL,
        }
        return ok, cfg

    async def _wait_wrap(self, window: int) -> int:
        """The noise word index at the next clock where ``esrc_window_wrap_o`` reads 1.

        Sampled only while the ESRC is enabled. Bound: one window
        of strobes plus two.
        """
        dut = cocotb.top
        bound = self._word_bound(window + 2, 0)
        took = await self.setup.wait_probe(
            lambda: self.rd(dut.esrc_window_wrap_o, mask=1) == 1, bound
        )
        if took is None:
            raise TrialTimeout("window_wrap", bound)
        return self.noise.word

    async def _window_len_leg(self) -> None:
        """CHK-HT-WINDOW-LEN: stuck1 on lane k holds at limit W and trips at W - 1."""
        w, k = LIMIT_WINDOW, self.plan.window_lane
        lanes = self._lanes_with(k, Stuck(1))
        words = 2 * w + WINDOW_LEN_WORDS_PAST
        await self._start(w)
        open_graded_window(TEST, self.logger)
        for part, limit, want in (("hold", w, 0), ("trip", w - 1, 1)):
            await self._apt_only(limit)
            ok, cfg = await self._apt_cfg(k, limit, w)
            self.chk.ctrl("HT-WINDOW-LEN", ok, part=part, lane=k, limit=limit, window=w, **cfg)
            await self._pattern_window(lanes, words, w)
            gk = (await self._rd(A_GEN_STATUS[k])) & M_GEN
            bit3 = (gk >> BIT_APT) & 1
            self.chk.ok(
                "HT-WINDOW-LEN",
                bit3 == want,
                part=part,
                lane=k,
                window=w,
                limit=limit,
                ones_per_window=w,
                words=words,
                bit3=bit3,
                want_bit3=want,
                gen_status=f"0x{gk:02x}",
            )
        close_graded_window(self.logger)

    async def _reset_window_leg(self) -> None:
        """CHK-HT-RESET-WINDOW: p ones, a TRNG reset mid-window, then a ones in one window."""
        w, k = RESET_WINDOW, self.plan.reset_lane
        t, p = self.plan.reset_limit, self.plan.reset_pre_ones
        a = t - RESET_UNKNOWN
        zeros: list[LanePattern] = [Stuck(0)] * NUM_LANES

        def lanes_k(*spans: tuple[int, int]) -> list[LanePattern]:
            lanes = list(zeros)
            lanes[k] = Bursts(spans)
            return lanes

        await self._start(w)
        # The low side and the repetition and Markov testers are off before the
        # lanes go to 0; the limit T is written after a wrap, so no window holding
        # balanced words is graded at T.
        await self._ht_ctrl(enable=HT_EN_APT)
        await self._wr(A_APT_LO, ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=0))
        self.noise.set_lanes(zeros)
        await self._wait_words(2, w)
        s0 = await self._wait_wrap(w)
        await self._apt_only(t)
        ok_pre, cfg_pre = await self._apt_cfg(k, t, w)
        burst = self.noise.word + RESET_MARGIN
        span = self._bytes_on()
        self.noise.set_lanes(lanes_k((burst, p)))
        await self._wait_words(burst + p + RESET_MARGIN - self.noise.word, w)
        self._bytes_off(span)
        mark = await self.setup.trng_reset(balanced=zeros)
        pre_words = mark - s0
        self.chk.ctrl(
            "HT-RESET-WINDOW",
            ok_pre and burst > s0 and burst + p <= mark and pre_words < w,
            part="pre",
            lane=k,
            limit=t,
            pre_ones=p,
            burst_after_wrap=burst - s0,
            pre_words=pre_words,
            window=w,
            **cfg_pre,
        )

        lo0 = ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=0)
        await SepEsrcCleanStart(
            self,
            self.noise,
            self.plan.balanced,
            window=w,
            health_enable=HT_EN_APT,
            extra_writes=(
                (A_APT_LO, lo0),
                (A_APT_1BIT, ENTROPY_SOURCE.value("APT_PROPORTION_1BIT", LIMIT=t)),
            ),
        ).run_live(release_mark=mark)
        live = self.noise.words_since(mark)
        # Replaces the balanced lanes run_live set for the next strobe.
        self.noise.set_lanes(lanes_k((mark + RESET_BURST_START, a)))
        ok_post, cfg_post = await self._apt_cfg(k, t, w)
        open_graded_window(TEST, self.logger)
        span = self._bytes_on()
        s1 = await self._wait_wrap(w)
        # The control pattern: the same p ones and a ones inside the next window.
        ctrl_a = s1 + 2 * RESET_MARGIN + p
        self.noise.set_lanes(lanes_k((s1 + RESET_MARGIN, p), (ctrl_a, a)))
        first = s1 - mark
        self.chk.ctrl(
            "HT-RESET-WINDOW",
            ok_post and live <= MAX_PRE_CLEAN_STROBES and first >= RESET_BURST_START + a,
            part="post",
            lane=k,
            limit=t,
            ones=a,
            live_words=live,
            first_window_words=first,
            **cfg_post,
        )
        gk = (await self._rd(A_GEN_STATUS[k])) & M_GEN
        close_graded_window(self.logger)
        bit3 = (gk >> BIT_APT) & 1
        self.chk.ok(
            "HT-RESET-WINDOW",
            bit3 == 0,
            lane=k,
            window=w,
            limit=t,
            pre_ones=p,
            ones=a,
            unknown_max=RESET_UNKNOWN,
            pre_words=pre_words,
            first_window_words=first,
            bit3=bit3,
            gen_status=f"0x{gk:02x}",
        )
        if gk:
            await self._wr(A_GEN_STATUS[k], gk)
        cleared = (await self._rd(A_GEN_STATUS[k])) & M_GEN
        s2 = await self._wait_wrap(w)
        self._bytes_off(span)
        gk2 = (await self._rd(A_GEN_STATUS[k])) & M_GEN
        self.chk.ctrl(
            "HT-RESET-WINDOW",
            cleared == 0 and (gk2 >> BIT_APT) & 1 == 1 and s2 >= ctrl_a + a,
            part="trip",
            lane=k,
            limit=t,
            ones=p + a,
            status_before=f"0x{cleared:02x}",
            gen_status=f"0x{gk2:02x}",
            window_words=s2 - s1,
        )

    # --- repetition enable leg ------------------------------------------------------
    async def _rep_rd(self) -> tuple[int, int]:
        """HEALTH_TEST_STATUS bit 0 and REPCNT_TOTAL_FAILS."""
        status = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        total = (await self._rd(A_TOTALS["REPCNT_TOTAL_FAILS"])) & M_TOTAL
        return (status >> BIT_REP) & 1, total

    async def _rep_enable_leg(self) -> tuple[int | None, int | None, dict[str, int]]:
        """Stuck1 on all lanes, REPETITION_TEST_COUNT >= 100, then ENABLE = 6.

        The returned dict holds HEALTH_TEST_STATUS bit 0 and REPCNT_TOTAL_FAILS
        before the write, after the write with bit 0 cleared, and after the window,
        and the result of CTRL-HT-ENABLE-REP-LIVE.
        """
        w = RESET_WINDOW
        await self._start(w)
        open_graded_window(TEST, self.logger)
        self.noise.set_lanes([Stuck(1)] * NUM_LANES)
        bound = self._word_bound(REPCOUNT_PRE_WORDS, 0)
        t0 = self._now()
        before: int | None = None
        last = 0
        while self._now() - t0 <= bound:
            last = (await self._rd(A_REP_COUNT)) & M_REP_COUNT
            if last >= REPCOUNT_PRE:
                before = last
                break
        self.chk.ctrl(
            "HT-REPCOUNT-PRE",
            before is not None,
            count=last,
            want_ge=REPCOUNT_PRE,
            bound=bound,
        )
        if before is None:
            close_graded_window(self.logger)
            return None, None, {}
        top: dict[str, int] = {}
        top["rep_status_pre"], top["rep_total_pre"] = await self._rep_rd()
        await self._ht_ctrl(enable=6)
        enable_rb = ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE
        self.chk.ctrl("HT-ENABLE-REP-WRITE", enable_rb == 6, enable=enable_rb, want=6)
        # HEALTH_TEST_STATUS is write-one-to-clear (entropy_source.rdl:352).
        await self._wr(A_HT_STATUS, 1 << BIT_REP)
        top["rep_status_clr"], top["rep_total_off"] = await self._rep_rd()
        await self._wait_words(w, w)
        after = (await self._rd(A_REP_COUNT)) & M_REP_COUNT
        top["rep_status_post"], top["rep_total_post"] = await self._rep_rd()
        close_graded_window(self.logger)
        self.chk.info("HT-REPCOUNT-AFTER", value=after, before=before, chk="CHK-HT-ENABLE")
        top["rep_live"] = int(await self._rep_live(top["rep_total_post"]))
        return before, after, top

    async def _rep_live(self, total_off: int) -> bool:
        """CTRL-HT-ENABLE-REP-LIVE: ENABLE = 7 on the running stuck1 stream sets
        HEALTH_TEST_STATUS bit 0 and raises REPCNT_TOTAL_FAILS above ``total_off``."""
        await self._ht_ctrl(enable=7)
        v = await self._rd(A_HT_CTRL)
        enable_rb = (v & M_HT_ENABLE) >> P_HT_ENABLE
        limit = (v & M_REP_LIMIT) >> P_REP_LIMIT
        bound = self._word_bound(REP_WAIT_SLACK + limit + 1, 0)
        t0 = self._now()
        status, total = 0, total_off
        while self._now() - t0 <= bound:
            status, total = await self._rep_rd()
            if status and total > total_off:
                break
        count = (await self._rd(A_REP_COUNT)) & M_REP_COUNT
        return self.chk.ctrl(
            "HT-ENABLE-REP-LIVE",
            enable_rb == 7 and status == 1 and total > total_off,
            enable=enable_rb,
            rep_limit=limit,
            status_bit0=status,
            total=total,
            total_off=total_off,
            count=count,
            bound=bound,
        )

    def _grade_rep_enable(
        self,
        before: int | None,
        after: int | None,
        top: dict[str, int],
        limit_status: dict[str, list[int]],
    ) -> None:
        rep_st = limit_status.get("rep", [])
        rep_trips = bool(rep_st) and all((s >> BIT_REP) & 1 for s in rep_st)
        self.chk.ctrl("HT-ENABLE-REP", rep_trips, ctrl_enabled_trips=int(rep_trips))
        ok = before is not None and after is not None and after < REPCOUNT_PRE and after < before
        ok = (
            ok
            and bool(top)
            and top["rep_status_clr"] == 0
            and top["rep_status_post"] == 0
            and top["rep_total_post"] == top["rep_total_off"]
        )
        extra = {"reason": self.rep_timeout} if self.rep_timeout else {}
        self.chk.ok(
            "HT-ENABLE",
            ok,
            **extra,
            tester="rep",
            enable_bit=0,
            latched="na",
            count_before=before if before is not None else "na",
            count_after_disable=after if after is not None else "na",
            **top,
            ctrl_enabled_trips=int(rep_trips),
        )

    # --- limit trials -----------------------------------------------------------------
    def _limit_patterns(self, trial: str) -> list[LanePattern]:
        if trial == "mkv_hi":
            return list(self.plan.alternates)
        return list(self.plan.squares)

    def _limit_value(self, trial: str) -> int:
        w, half = LIMIT_WINDOW, self.plan.half_period
        return {"rep": half - 3, "mkv_hi": w // 2 - 3, "mkv_lo": w // half + 3}[trial]

    async def _write_limit(self, trial: str) -> None:
        lim = self._limit_value(trial)
        w = LIMIT_WINDOW
        if trial == "rep":
            await self._ht_ctrl(rep_limit=lim)
        elif trial == "mkv_hi":
            await self._wr(
                A_MARKOV,
                ENTROPY_SOURCE.value(
                    "MARKOV_TEST_PROB_THRESHOLDS", PROB_01_THRESHOLD=lim, PROB_10_THRESHOLD=0
                ),
            )
        else:
            await self._wr(
                A_MARKOV,
                ENTROPY_SOURCE.value(
                    "MARKOV_TEST_PROB_THRESHOLDS", PROB_01_THRESHOLD=w + 1, PROB_10_THRESHOLD=lim
                ),
            )

    async def _limit_trials(self) -> dict[str, list[int]]:
        out: dict[str, list[int]] = {}
        words: dict[str, int] = {}
        reasons: dict[str, str] = {}
        for trial in self.plan.limit_order:
            try:
                last = trial == self.plan.limit_order[-1]
                thr = ALERT_THR_MAX if last or trial == "mkv_hi" else 0
                await self._limit_trial(trial, out, words, thr)
            except (TrialTimeout, EsrcStrobeTimeout) as exc:
                close_graded_window(self.logger)
                self.noise.byte_check(False)
                what = exc.what if isinstance(exc, TrialTimeout) else "strobes"
                reasons[trial] = f"timeout:{what} bound={exc.bound}"
                out[trial] = []
                words[trial] = 0
                if trial == "mkv_hi":
                    self.chk.ok("HT-MKV-HI-COUNTS", False, reason=_timeout_reason(exc))
        return self._grade_limits(out, words, reasons)

    async def _limit_trial(self, trial: str, out: dict, words: dict, thr: int) -> None:
        """One limit trial: a pattern below the limit at clean limits, then the limit."""
        w = LIMIT_WINDOW
        await self._start(w, thr=thr)
        await self._pattern_window(self._limit_patterns(trial), 2 * w, w)
        pre = await self._gen_statuses()
        self.chk.ctrl(
            "HT-LIMIT",
            all(s == 0 for s in pre),
            tester=trial,
            clean_limits_status=[f"0x{s:02x}" for s in pre],
        )
        open_graded_window(TEST, self.logger)
        await self._write_limit(trial)
        start = self._bytes_on()
        mark = self.noise.mark()
        await self._wait_words(2 * w, w)
        self._bytes_off(start)
        words[trial] = self.noise.words_since(mark)
        out[trial] = await self._gen_statuses()
        status, totals, _ = await self._top_regs()
        mkv_hi = {"chk": "CHK-HT-MKV-HI-COUNTS"} if trial == "mkv_hi" else {}
        self.chk.info("ESRC-HT-TOTALS", tester=trial, windows=2, **totals, **mkv_hi)
        thr_rb, counts = await self._alert_counts_info(trial, **mkv_hi)
        if mkv_hi:
            self._grade_mkv_hi(status, out[trial], totals, thr_rb, counts)
        close_graded_window(self.logger)
        for addr, s in zip(A_GEN_STATUS, out[trial]):
            if s:
                await self._wr(addr, s)

    def _grade_mkv_hi(
        self,
        status: int,
        gen_status: list[int],
        totals: dict[str, int],
        thr: int,
        counts: dict[str, int],
    ) -> None:
        """CTRL-HT-MKV-HI-BOTH, then CHK-HT-MKV-HI-COUNTS (both counters above 0)."""
        top_bit4 = (status >> BIT_MKV_HI) & 1
        gen_bit4 = sum((s >> BIT_MKV_HI) & 1 for s in gen_status)
        self.chk.ctrl(
            "HT-MKV-HI-BOTH",
            top_bit4 == 1 and gen_bit4 > 0 and thr == ALERT_THR_MAX,
            alert_threshold=thr,
            ht_status=f"0x{status:02x}",
            ht_status_bit4=top_bit4,
            gen_bit4_count=gen_bit4,
        )
        total = totals["MARKOV_HI_TOTAL_FAILS"]
        alert = counts["MARKOV_HI_FAIL_COUNT"]
        self.chk.ok(
            "HT-MKV-HI-COUNTS",
            total > 0 and alert > 0,
            MARKOV_HI_TOTAL_FAILS=total,
            MARKOV_HI_FAIL_COUNT=alert,
            alert_threshold=thr,
            window=LIMIT_WINDOW,
            windows=2,
        )

    def _grade_limits(
        self, out: dict[str, list[int]], words: dict[str, int], reasons: dict[str, str]
    ) -> dict[str, list[int]]:
        w = LIMIT_WINDOW
        for trial in self.plan.limit_order:
            bit = TRIP_BIT[trial]
            st = out[trial]
            exact = all(s & GRADED_BITS == 1 << bit for s in st)
            others = [t for t in self.plan.limit_order if t != trial]
            ctrl_ok = all(((s >> bit) & 1) == 0 for t in others for s in out[t])
            self.chk.ctrl("HT-LIMIT-OTHER-TRIALS", ctrl_ok, tester=trial, bit=bit)
            pattern = "alternate" if trial == "mkv_hi" else f"square_{self.plan.half_period}"
            stray = 0
            for s in st:
                stray |= s & GRADED_BITS & ~(1 << bit)
            extra = {"reason": reasons[trial]} if trial in reasons else {}
            self.chk.ok(
                "HT-LIMIT",
                exact and bool(st),
                **extra,
                tester=trial,
                pattern=pattern,
                limit=self._limit_value(trial),
                window=w,
                words=words[trial],
                gen_status_all=[f"0x{s:02x}" for s in st],
                other_bits=f"0x{stray:02x}",
            )
        return out

    # --- all-off leg ------------------------------------------------------------------
    async def _all_off_leg(self) -> None:
        """CHK-HT-ALL-OFF, its ENABLE = 7 control, then CHK-HT-ENABLE for the drawn value."""
        w = self.plan.off_window
        stuck: list[LanePattern] = [Stuck(1)] * NUM_LANES
        await self._start(w, thr=ALERT_THR_MAX)
        open_graded_window(TEST, self.logger)
        await self._ht_ctrl(enable=0)
        await self._wr(
            A_MARKOV,
            ENTROPY_SOURCE.value(
                "MARKOV_TEST_PROB_THRESHOLDS",
                PROB_01_THRESHOLD=w + 1,
                PROB_10_THRESHOLD=MKV_LO_TRIP,
            ),
        )
        enable = ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE
        thr = ((await self._rd(A_ALERT_THRESHOLD)) & M_THR) >> P_THR
        await self._pattern_window(stuck, 2 * w, w)
        st = await self._gen_statuses()
        any_fail = await self._any_fail()
        top = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        self.chk.ctrl("HT-ALL-OFF", enable == 0 and thr == ALERT_THR_MAX, enable=enable, thr=thr)
        self.chk.ok(
            "HT-ALL-OFF",
            all(s == 0 for s in st) and any_fail == 0,
            enable=enable,
            window=w,
            words=2 * w,
            gen_status_all=[f"0x{s:02x}" for s in st],
            any_fail_count=any_fail,
            alert_threshold=thr,
            ht_status=f"0x{top:02x}",
        )
        close_graded_window(self.logger)

        await self._ht_ctrl(enable=HT_EN_REP | HT_EN_APT | HT_EN_MKV)
        await self._pattern_window(stuck, 2 * w, w)
        st = await self._gen_statuses()
        any_fail = await self._any_fail()
        want = enabled_bits(HT_EN_REP | HT_EN_APT | HT_EN_MKV)
        live = all(s & GRADED_BITS == want for s in st) and any_fail > 0
        self.chk.ctrl(
            "HT-ALL-OFF",
            live,
            enable=HT_EN_REP | HT_EN_APT | HT_EN_MKV,
            gen_status_all=[f"0x{s:02x}" for s in st],
            any_fail_count=any_fail,
        )

        v = self.plan.enable_drawn
        await self._ht_ctrl(enable=0)
        await self._clear_gen_statuses()
        pre = await self._gen_statuses()
        await self._ht_ctrl(enable=v)
        enable = ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE
        self.chk.ctrl(
            "HT-ENABLE-SET",
            all(s == 0 for s in pre) and enable == v,
            cleared_status=[f"0x{s:02x}" for s in pre],
            enable=enable,
            want_enable=v,
        )
        await self._pattern_window(stuck, 2 * w, w)
        st = await self._gen_statuses()
        want = enabled_bits(v)
        self.chk.ok(
            "HT-ENABLE",
            all(s & GRADED_BITS == want for s in st),
            tester="set",
            enable=v,
            want_bits=f"0x{want:02x}",
            window=w,
            gen_status_all=[f"0x{s:02x}" for s in st],
            ctrl_enabled_trips=int(live),
        )

    # --- threshold copy leg -----------------------------------------------------------
    async def _recommend(self, h: int) -> tuple[int, int, int]:
        """MIN_ENTROPY_H = ``h``; returns (H readback, RCT_LIMIT, APT_LIMIT)."""
        await self._wr(A_MIN_H, ENTROPY_SOURCE.value("MIN_ENTROPY_H", H=h))
        h_rb = ((await self._rd(A_MIN_H)) & M_MIN_H) >> P_MIN_H
        rec = await self._rd(A_REC)
        return h_rb, (rec & M_RCT) >> P_RCT, (rec & M_APT_REC) >> P_APT_REC

    async def _copied(self) -> tuple[int, int]:
        """(REPETITION_LIMIT, APT_PROPORTION_1BIT.LIMIT) read back."""
        rep = ((await self._rd(A_HT_CTRL)) & M_REP_LIMIT) >> P_REP_LIMIT
        apt = ((await self._rd(A_APT_1BIT)) & M_APT_1BIT) >> P_APT_1BIT
        return rep, apt

    async def _rec_trial(
        self, part: str, enable: int, pattern: LanePattern, words: int
    ) -> list[int]:
        """``pattern`` on all lanes for ``words`` with only ``enable`` testers on.

        The pattern changes while every tester is off, so no run or window that
        spans the change is tested. Returns the 12 generator statuses.
        """
        lanes = [pattern] * NUM_LANES
        await self._ht_ctrl(enable=0)
        await self._clear_gen_statuses()
        await self._pattern_window(lanes, SWITCH_WORDS, LIMIT_WINDOW)
        pre = await self._gen_statuses()
        await self._ht_ctrl(enable=enable)
        en = ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE
        self.chk.ctrl(
            "REC-COPY",
            all(s == 0 for s in pre) and en == enable,
            part=part,
            cleared_status=[f"0x{s:02x}" for s in pre],
            enable=en,
            want_enable=enable,
        )
        await self._pattern_window(lanes, words, LIMIT_WINDOW)
        return await self._gen_statuses()

    def _grade_rec(
        self, part: str, st: list[int], bit: int | None, ready: bool = True, **fields
    ) -> None:
        """Nothing latched (``bit`` None), or exactly ``bit`` in every generator."""
        want = 0 if bit is None else 1 << bit
        mask = M_GEN if bit is None else GRADED_BITS
        ok = ready and len(st) == NUM_LANES and all(s & mask == want for s in st)
        self.chk.ok(
            "REC-COPY",
            ok,
            part=part,
            expect="pass" if bit is None else f"bit{bit}",
            gen_status_all=[f"0x{s:02x}" for s in st],
            **fields,
        )

    async def _rec_copy_leg(self) -> None:
        """CHK-REC-COPY: RECOMMENDED_THRESHOLDS copied into the two limit registers."""
        w = LIMIT_WINDOW
        h = self.plan.rec_h
        await self._start(w)
        await self._ht_ctrl(enable=0)
        await self._wr(A_APT_LO, ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=0))
        apt_lo = (await self._rd(A_APT_LO)) & M_APT_LO
        h_rb, c, a = await self._recommend(h)
        await self._ht_ctrl(rep_limit=c)
        await self._wr(A_APT_1BIT, ENTROPY_SOURCE.value("APT_PROPORTION_1BIT", LIMIT=a))
        rep, apt = await self._copied()
        usable = h_rb == h and apt_lo == 0 and c - 2 >= 1 and a + 1 <= w
        self.chk.ctrl(
            "REC-COPY",
            usable,
            part="recommend",
            h=f"0x{h:02x}",
            h_rb=f"0x{h_rb:02x}",
            rct_limit=c,
            apt_limit=a,
            apt_lo_limit=apt_lo,
            window=w,
        )
        self.chk.ok(
            "REC-COPY",
            rep == c and apt == a,
            part="copy",
            h=f"0x{h:02x}",
            rct_limit=c,
            apt_limit=a,
            repetition_limit=rep,
            apt_1bit_limit=apt,
        )
        if not usable:
            return

        # MIN_ENTROPY_H-only writes, up to the first code whose RCT_LIMIT is at
        # least REC_FLIP_GAP from C.
        h2 = c2 = None
        tried = 0
        rb_ok = True
        for code in self.plan.rec_h_order:
            tried += 1
            rb, rct, _ = await self._recommend(code)
            rb_ok = rb_ok and rb == code
            if abs(rct - c) >= REC_FLIP_GAP:
                h2, c2 = code, rct
                break
        rep, apt = await self._copied()
        self.chk.ctrl("REC-COPY", rb_ok and h2 is not None, part="new_rct", tried=tried, c2=c2)
        self.chk.ok(
            "REC-COPY",
            rep == c and apt == a,
            part="h_only",
            h_written=f"0x{h2:02x}" if h2 is not None else "na",
            repetition_limit=rep,
            apt_1bit_limit=apt,
            want=f"{c}_{a}",
        )

        def rep_words(run: int) -> int:
            # Two whole runs after the tester turns on, then a window boundary.
            return w + 2 * run + 2

        common = {"limit": c, "h_written": f"0x{h2:02x}" if h2 is not None else "na"}
        run_pass, run_trip = c - 2, c + 1
        st = await self._rec_trial("rct_pass", HT_EN_REP, Square(run_pass, 0), rep_words(run_pass))
        self._grade_rec("rct_pass", st, None, run=run_pass, **common)
        for run in (c - 1, c):
            st = await self._rec_trial("boundary", HT_EN_REP, Square(run, 0), rep_words(run))
            if all(s & M_GEN == 0 for s in st):
                result = "pass"
            elif all(s & GRADED_BITS == 1 << BIT_REP for s in st):
                result = "trip"
            else:
                result = "mixed"
            self.chk.obs(
                "REC-COPY-BOUNDARY",
                run=run,
                result=result,
                gen_status_all=[f"0x{s:02x}" for s in st],
                **common,
            )
        st = await self._rec_trial("rct_trip", HT_EN_REP, Square(run_trip, 0), rep_words(run_trip))
        self._grade_rec("rct_trip", st, BIT_REP, run=run_trip, **common)
        if c2 is not None:
            # A run graded at C that passes at one limit and trips at the other.
            run = run_trip if c2 > c else run_pass
            await self._ht_ctrl(rep_limit=c2)
            rep, _ = await self._copied()
            st = await self._rec_trial("flip", HT_EN_REP, Square(run, 0), rep_words(run))
            self._grade_rec(
                "flip",
                st,
                None if c2 > c else BIT_REP,
                ready=rep == c2,
                run=run,
                old_limit=c,
                limit=c2,
                repetition_limit=rep,
            )
        st = await self._rec_trial("apt_pass", HT_EN_APT, Spread(a, w), 2 * w)
        self._grade_rec("apt_pass", st, None, limit=a, ones=a, window=w)
        st = await self._rec_trial("apt_trip", HT_EN_APT, Spread(a + 1, w), 2 * w)
        self._grade_rec("apt_trip", st, BIT_APT, limit=a, ones=a + 1, window=w)
        await self._rec_first_run(c, rep_words(c - 1), common)

    async def _first_run_enable(self, run: int) -> dict | None:
        """Turn on only the repetition tester between two strobes, with stuck0 on all lanes.

        Returns the alignment record, or None when a strobe came between the
        ENABLE write and its readback.
        """
        await self._ht_ctrl(enable=0)
        await self._clear_gen_statuses()
        await self._pattern_window([Stuck(0)] * NUM_LANES, SWITCH_WORDS, LIMIT_WINDOW)
        pre = await self._gen_statuses()
        v = await self._rd(A_HT_CTRL)
        v = (v & ~M_HT_ENABLE) | ((HT_EN_REP << P_HT_ENABLE) & M_HT_ENABLE)
        await self._wait_words(1, LIMIT_WINDOW)
        w0, clk0, held0 = self.noise.mark(), self.noise.clk, self.noise.held_bits()
        await self._wr(A_HT_CTRL, v & ENTROPY_SOURCE.mask("HEALTH_TEST_CTRL"))
        en = ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE
        sq = Square(run, (-w0) % (2 * run))
        self.noise.set_lanes([sq] * NUM_LANES)
        w1, clk1 = self.noise.mark(), self.noise.clk
        if w1 != w0:
            return None
        # Word w0 is the held stuck0 word; the square drives the words after it.
        bits = [1 if held0 else 0] + [sq.bit(w0 + k) for k in range(1, run + 1)]
        return {
            "pre": pre,
            "en": en,
            "word_enable": w0,
            "word_set": w1,
            "held_first": f"0x{held0:03x}",
            "clk_since_strobe": clk0 - self.noise.strobe_clk,
            "clk_write_readback": clk1 - clk0,
            "phase": sq.phase,
            "lead_zeros": bits.index(1) if 1 in bits else len(bits),
            "next_bit": bits[run],
        }

    async def _rec_first_run(self, c: int, words: int, common: dict) -> None:
        """CHK-REC-FIRST-RUN: a first run of C - 1 zeros after the tester starts passes."""
        run = c - 1
        await self._ht_ctrl(rep_limit=c)
        rep, _ = await self._copied()
        rec = None
        tries = 0
        while rec is None and tries < FIRST_RUN_TRIES:
            tries += 1
            rec = await self._first_run_enable(run)
        start = self._bytes_on()
        if rec is not None:
            await self._wait_words(words, LIMIT_WINDOW)
        self._bytes_off(start)
        (c0, m0), (c1, m1) = start, self.noise.byte_control()
        bytes_ok = c1 > c0 and m1 == m0
        aligned = (
            rec is not None
            and rep == c
            and all(s == 0 for s in rec["pre"])
            and rec["en"] == HT_EN_REP
            and rec["lead_zeros"] == run
            and rec["next_bit"] == 1
            and bytes_ok
        )
        r = rec or {}
        self.chk.ctrl(
            "REC-FIRST-RUN",
            aligned,
            tries=tries,
            repetition_limit=rep,
            word_enable=r.get("word_enable", "na"),
            word_set=r.get("word_set", "na"),
            held_first=r.get("held_first", "na"),
            clk_since_strobe=r.get("clk_since_strobe", "na"),
            clk_write_readback=r.get("clk_write_readback", "na"),
            phase=r.get("phase", "na"),
            first_zeros=r.get("lead_zeros", "na"),
            next_bit=r.get("next_bit", "na"),
            enable=r.get("en", "na"),
            cleared_status=[f"0x{s:02x}" for s in r.get("pre", [])],
            bytes_compared=c1 - c0,
            bytes_mismatched=m1 - m0,
        )
        st = await self._gen_statuses()
        self.chk.ok(
            "REC-FIRST-RUN",
            aligned and len(st) == NUM_LANES and all(s & M_GEN == 0 for s in st),
            run=run,
            aligned=aligned,
            gen_status_all=[f"0x{s:02x}" for s in st],
            **common,
        )

    # --- 32-bit tester legs -----------------------------------------------------------
    async def _top_regs(self) -> tuple[int, dict[str, int], int]:
        status = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        totals = {n: (await self._rd(a)) & M_TOTAL for n, a in A_TOTALS.items()}
        intr = (await self._rd(A_INTR_STATUS)) & M_HT_FAILED
        return status, totals, intr

    async def _zero_leg(self) -> int | None:
        """Constant zero with whitening on; returns APT_HI_TOTAL_FAILS after it."""
        w = RESET_WINDOW
        await self._start(w)
        s0, t0, i0 = await self._top_regs()
        pre_zero = s0 == 0 and all(v == 0 for v in t0.values()) and i0 == 0
        self.chk.ctrl(
            "HT-TOP-ZERO",
            pre_zero,
            status=f"0x{s0:02x}",
            totals=list(t0.values()),
            intr_health_failed=int(bool(i0)),
        )
        lim = await self._write_reset_limits("zero")
        open_graded_window(TEST, self.logger)
        await self._pattern_window([Stuck(0)] * NUM_LANES, 3 * w, w)
        s1, t1, i1 = await self._top_regs()
        ok = (
            (s1 >> BIT_APT) & 1 == 1
            and (s1 >> BIT_MKV_LO) & 1 == 1
            and t1["APT_LO_TOTAL_FAILS"] > 0
            and t1["MARKOV_LO_TOTAL_FAILS"] > 0
            and i1 == M_HT_FAILED
        )
        self.chk.ok(
            "HT-TOP-ZERO",
            ok,
            status=f"0x{s1:02x}",
            totals=f"{t1['REPCNT_TOTAL_FAILS']}_{t1['APT_LO_TOTAL_FAILS']}_"
            f"{t1['MARKOV_LO_TOTAL_FAILS']}",
            intr_health_failed=int(bool(i1)),
            ctrl_before=f"0x{s0:02x}",
            apt_lo_limit=f"0x{lim['apt_lo']:x}",
            markov_thresholds=f"0x{lim['markov']:x}",
            rep_limit=lim["rep_limit"],
        )
        bit4 = (s1 >> BIT_MKV_HI) & 1
        self.chk.ok(
            "HT-TOP-HI",
            bit4 == 0 and t1["APT_HI_TOTAL_FAILS"] == 0 and t1["MARKOV_HI_TOTAL_FAILS"] == 0,
            status=f"0x{s1:02x}",
            status_bit4=bit4,
            apt_hi_total=t1["APT_HI_TOTAL_FAILS"],
            mkv_hi_total=t1["MARKOV_HI_TOTAL_FAILS"],
            expect="0_0_0",
            window=w,
            apt_hi_limit=(lim["apt_1bit"] & M_APT_1BIT) >> P_APT_1BIT,
            prob_01_limit=(lim["markov"] & M_PROB_01) >> P_PROB_01,
        )
        await self._presha(s1, t1["REPCNT_TOTAL_FAILS"], w)
        close_graded_window(self.logger)
        return t1["APT_HI_TOTAL_FAILS"]

    async def _presha(self, status: int, repcnt_total: int, window: int) -> None:
        """Whitener input words against digest words over a span between quiet clocks.

        architecture.adoc:143: 16 input words give 8 digest words. The tap
        (``env/sep_esrc_sha_tap.py``) traces every clock from the drained FIFO until
        PRESHA_PUSHES + PRESHA_TAIL input words; between its first and last quiet clock
        2 x output words == INPUT_COUNT(first) + input words - INPUT_COUNT(last).
        """
        dut = cocotb.top
        await self._drain()
        tap = SepEsrcShaTap(self.rd).start()
        bound = self._word_bound(PRESHA_PUSHES + PRESHA_TAIL, window)
        t0 = self._now()
        while tap.pushes < PRESHA_PUSHES + PRESHA_TAIL and self._now() - t0 <= bound:
            await RisingEdge(dut.clk_i)
        await tap.stop()
        pushes = tap.pushes
        words = []
        level = (await self._rd(A_FIFO_STATUS)) & M_FIFO_LEVEL
        for _ in range(level):
            words.append(await self._rd(A_FIFO_RDATA))
        self.chk.info(
            "HT-PRESHA-WORDS",
            level=level,
            words=[f"0x{x:08x}" for x in words[:16]],
        )
        if pushes < PRESHA_PUSHES:
            self.chk.info("HT-PRESHA-NOPUSH", pushes=pushes, stream_words=tap.words, bound=bound)
            return
        span = tap.quiet_span()
        s = span or {"span_clk": 0, "in_first": 0, "in_last": 0, "in_words": 0, "out_words": 0}
        ctrl_bit0 = status & 1
        self.chk.ctrl(
            "HT-PRESHA",
            ctrl_bit0 == 1
            and repcnt_total > 0
            and span is not None
            and s["in_words"] >= BLOCK_WORDS
            and s["out_words"] >= DIGEST_WORDS,
            ctrl_status_bit0=ctrl_bit0,
            ctrl_repcnt_total=repcnt_total,
            span_in_words=s["in_words"],
            span_out_words=s["out_words"],
            min_in=BLOCK_WORDS,
            min_out=DIGEST_WORDS,
        )
        absorbed = s["in_first"] + s["in_words"] - s["in_last"]
        fields = {
            "expected_out_x2": absorbed,
            "out_words_x2": 2 * s["out_words"],
            "in_words": s["in_words"],
            "input_count_first": s["in_first"],
            "input_count_last": s["in_last"],
            "span_clk": s["span_clk"],
            "pushes": pushes,
            "stream_words": tap.words,
        }
        if span is None:
            fields["reason"] = "no_quiet_span"
        self.chk.ok("HT-PRESHA", span is not None and 2 * s["out_words"] == absorbed, **fields)

    async def _bypass_zero_leg(self) -> None:
        """Constant zero with the compressor bypassed: the 32-bit tester latches nothing.

        The windows are those of ``_zero_leg``. The 32-bit health test is clock-gated
        off in bypass (architecture.adoc:47-48; trng.adoc:64-65), so
        HEALTH_TEST_STATUS reads 0 after a write of 1 to its set bits and still
        reads 0 after the windows (CHK-ESRC-HT-BYPASS). The APT_LO and MARKOV_LO
        totals are INFO-ESRC-HT-BYPASS-TOTALS.
        """
        w = RESET_WINDOW
        try:
            await self._start(w, ctrl_fields={"BYPASS_ENTROPY_COMPRESSOR": 1})
            ctrl = await self._rd(A_CTRL)
            await self._write_reset_limits("presha")
            enable = ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE
            s_start = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
            await self._wr(A_HT_STATUS, s_start)
            s0, t0, i0 = await self._top_regs()
            open_graded_window(TEST, self.logger)
            c0, m0 = self.noise.byte_control()
            await self._pattern_window([Stuck(0)] * NUM_LANES, 3 * w, w)
            c1, m1 = self.noise.byte_control()
            s1, t1, i1 = await self._top_regs()
        except (TrialTimeout, EsrcStrobeTimeout) as exc:
            close_graded_window(self.logger)
            self.noise.byte_check(False)
            reason = _timeout_reason(exc)
            self.chk.ctrl("ESRC-HT-BYPASS", False, reason=reason, bound=exc.bound)
            self.chk.ok("ESRC-HT-BYPASS", False, reason=reason, bound=exc.bound)
            return
        bypass = (ctrl & M_CTRL_BYPASS) >> P_CTRL_BYPASS
        all_on = HT_EN_REP | HT_EN_APT | HT_EN_MKV
        words = (c1 - c0) // NUM_LANES
        if self.chk.ctrl(
            "ESRC-HT-BYPASS",
            bypass == 1 and enable == all_on and m1 == m0 and words >= w,
            ctrl=f"0x{ctrl:08x}",
            bypass=bypass,
            expect=1,
            ht_enable=enable,
            expect_ht_enable=all_on,
            words=words,
            mismatched=m1 - m0,
            window=w,
        ):
            set_open_value_leg_pass("esrc_ht_bypass_zero", self.logger)
            await ClockCycles(cocotb.top.clk_i, LEG_LABEL_CLKS)
            set_open_value_leg_pass(None, self.logger)
        close_graded_window(self.logger)
        self.chk.ok(
            "ESRC-HT-BYPASS",
            s0 == 0 and s1 == 0,
            status=f"0x{s1:02x}",
            expect_status="0x00",
            apt_bit3=(s1 >> BIT_APT) & 1,
            mkv_lo_bit5=(s1 >> BIT_MKV_LO) & 1,
            status_after_w1c=f"0x{s0:02x}",
            status_start=f"0x{s_start:02x}",
            window=w,
        )
        self.chk.info(
            "ESRC-HT-BYPASS-TOTALS",
            apt_lo_total_before=t0["APT_LO_TOTAL_FAILS"],
            apt_lo_total=t1["APT_LO_TOTAL_FAILS"],
            mkv_lo_total_before=t0["MARKOV_LO_TOTAL_FAILS"],
            mkv_lo_total=t1["MARKOV_LO_TOTAL_FAILS"],
            intr_health_failed_before=int(bool(i0)),
            intr_health_failed=int(bool(i1)),
            window=w,
        )

    async def _bypass_sticky_leg(self) -> None:
        """A repetition failure inside a window, then the compressor bypassed before
        the wrap that ends the window.

        HEALTH_TEST_STATUS latches its failure bits until a write of one
        (entropy_source.rdl:352), so bit 0 still reads 1 after that wrap, and reads 0
        after a write of one to it (CHK-ESRC-HT-STICKY). ANY_FAIL_COUNT across the
        wrap is INFO-ESRC-HT-STICKY-ANY.
        """
        w = RESET_WINDOW
        try:
            await self._start(w)
            lim = await self._write_reset_limits("sticky")
            await self._ht_ctrl(enable=HT_EN_REP)
            open_graded_window(TEST, self.logger)
            wrap0 = await self._wait_wrap(w)
            self.noise.set_lanes([Stuck(1)] * NUM_LANES)
            bound = self._word_bound(REP_WAIT_SLACK + RESET_REP_LIMIT + 1, 0)
            t0 = self._now()
            bit0 = 0
            while not bit0 and self._now() - t0 <= bound:
                bit0, _ = await self._rep_rd()
            any_pre = await self._any_fail()
            ctrl = await self._rd(A_CTRL)
            await self._wr(A_CTRL, (ctrl | M_CTRL_BYPASS) & ENTROPY_SOURCE.mask("CTRL"))
            ctrl_rb = await self._rd(A_CTRL)
            switch_words = self.noise.word - wrap0
            self.noise.set_lanes(self.plan.balanced)
            wrap1 = await self._wait_wrap(w)
            any_post = await self._any_fail()
            status = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
            await self._wr(A_HT_STATUS, status)
            cleared = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        except (TrialTimeout, EsrcStrobeTimeout) as exc:
            close_graded_window(self.logger)
            reason = _timeout_reason(exc)
            self.chk.ctrl("ESRC-HT-STICKY", False, reason=reason, bound=exc.bound)
            self.chk.ok("ESRC-HT-STICKY", False, reason=reason, bound=exc.bound)
            return
        close_graded_window(self.logger)
        bypass = (ctrl_rb & M_CTRL_BYPASS) >> P_CTRL_BYPASS
        self.chk.ctrl(
            "ESRC-HT-STICKY",
            bit0 == 1 and switch_words < w and bypass == 1 and wrap1 - wrap0 < 2 * w,
            status_bit0_before_bypass=bit0,
            switch_words=switch_words,
            bypass=bypass,
            wrap_words=wrap1 - wrap0,
            window=w,
        )
        self.chk.ok(
            "ESRC-HT-STICKY",
            (status >> BIT_REP) & 1 == 1 and cleared & (1 << BIT_REP) == 0,
            status=f"0x{status:02x}",
            expect_bit0=1,
            status_after_w1c=f"0x{cleared:02x}",
            expect_bit0_after_w1c=0,
            window=w,
            rep_limit=lim["rep_limit"],
        )
        self.chk.info("ESRC-HT-STICKY-ANY", any_fail_before=any_pre, any_fail_after=any_post)

    async def _ones_leg(self, apt_hi_zero: int | None) -> None:
        """Constant ones with the compressor in use and whitening off."""
        w = RESET_WINDOW
        await self._start(
            w, ctrl_fields={"BYPASS_ENTROPY_COMPRESSOR": 0, "SHA256_WHITENING_ENABLE": 0}
        )
        s0 = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        a0 = (await self._rd(A_TOTALS["APT_HI_TOTAL_FAILS"])) & M_TOTAL
        self.chk.ctrl("HT-TOP-ONE", s0 == 0 and a0 == 0, status=f"0x{s0:02x}", apt_hi_total=a0)
        lim = await self._write_reset_limits("one")
        # entropy_source.adoc:336: zero disables the low-side test, so bit 3 of
        # HEALTH_TEST_STATUS can come only from the 32-bit high side.
        await self._wr(A_APT_LO, ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=0))
        apt_lo = (await self._rd(A_APT_LO)) & M_APT_LO
        lo0 = (await self._rd(A_TOTALS["APT_LO_TOTAL_FAILS"])) & M_TOTAL
        await self._drain()
        open_graded_window(TEST, self.logger)
        await self._pattern_window([Stuck(1)] * NUM_LANES, 3 * w, w)
        s1 = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        a1 = (await self._rd(A_TOTALS["APT_HI_TOTAL_FAILS"])) & M_TOTAL
        lo1 = (await self._rd(A_TOTALS["APT_LO_TOTAL_FAILS"])) & M_TOTAL
        close_graded_window(self.logger)
        self.chk.ctrl(
            "HT-TOP-ONE-LO-OFF",
            apt_lo == 0 and lo1 == lo0,
            apt_lo_limit=apt_lo,
            apt_lo_total_before=lo0,
            apt_lo_total=lo1,
        )
        # Precondition: four FIFO words written after the stuck windows are one
        # constant non-zero word.
        await self._drain()
        bound = self._word_bound(w, 0)
        t0 = self._now()
        level = 0
        while self._now() - t0 <= bound:
            level = (await self._rd(A_FIFO_STATUS)) & M_FIFO_LEVEL
            if level >= 4:
                break
        words = [await self._rd(A_FIFO_RDATA) for _ in range(4)] if level >= 4 else []
        const = len(words) == 4 and len(set(words)) == 1 and words[0] != 0
        self.chk.ctrl(
            "HT-TOP-ONE-WORD",
            const,
            level=level,
            words=[f"0x{x:08x}" for x in words],
            bound=bound,
        )
        self.chk.ctrl(
            "HT-TOP-ONE-ZERO-LEG",
            apt_hi_zero == 0,
            ctrl_zero_leg_apt_hi=apt_hi_zero if apt_hi_zero is not None else "na",
        )
        fifo_word = words[0] if words else 0
        self.chk.ok(
            "HT-TOP-ONE",
            (s1 >> BIT_APT) & 1 == 1 and a1 > 0,
            fifo_word=f"0x{fifo_word:08x}",
            ones_lanes=bin(fifo_word).count("1"),
            window=w,
            apt_hi_limit=(lim["apt_1bit"] & M_APT_1BIT) >> P_APT_1BIT,
            status=f"0x{s1:02x}",
            apt_hi_total=a1,
            ctrl_before=f"0x{s0:02x}",
            ctrl_zero_leg_apt_hi=apt_hi_zero if apt_hi_zero is not None else "na",
            ctrl_apt_lo_limit=apt_lo,
            ctrl_apt_lo_total=f"{lo0}_{lo1}",
        )

    # --- full-window leg ---------------------------------------------------------------
    async def _full_window_leg(self) -> None:
        """CHK-HT-FULL-APT and CHK-HT-FULL-MKV over the three windows of FULL_PARTS."""
        await self._start(LIMIT_WINDOW, thr=ALERT_THR_MAX)
        await self._ht_ctrl(enable=HT_EN_APT | HT_EN_MKV)
        await self._wr(A_APT_LO, ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=0))
        await self._wr(
            A_APT_1BIT, ENTROPY_SOURCE.value("APT_PROPORTION_1BIT", LIMIT=FULL_APT_LIMIT)
        )
        await self._wr(
            A_MARKOV,
            ENTROPY_SOURCE.value(
                "MARKOV_TEST_PROB_THRESHOLDS",
                PROB_01_THRESHOLD=FULL_MKV_LIMIT,
                PROB_10_THRESHOLD=0,
            ),
        )
        await self._wr(
            A_DECOR_CTRL,
            ENTROPY_SOURCE.value(
                "DECORRELATOR_CTRL", BYPASS=BYPASS_ALL, SAMPLE_CLK_DIV=FULL_SAMPLE_CLK_DIV
            ),
        )
        self.p = await self.noise.measure_period(bound=PERIOD_CAP)
        self.chk.ctrl(
            "HT-FULL-PERIOD",
            self.p == FULL_SAMPLE_CLK_DIV + 1,
            p=self.p,
            sample_clk_div=FULL_SAMPLE_CLK_DIV,
        )
        for part, roles in FULL_PARTS:
            await self._full_window(part, roles)

    async def _full_cfg(self) -> dict[str, int]:
        """The set-up of the full-window leg, read back."""
        decor = await self._rd(A_DECOR_CTRL)
        markov = await self._rd(A_MARKOV)
        return {
            "window_rb": ((await self._rd(A_WINDOW)) & M_WINDOW) >> P_WINDOW,
            "enable": ((await self._rd(A_HT_CTRL)) & M_HT_ENABLE) >> P_HT_ENABLE,
            "apt_1bit": ((await self._rd(A_APT_1BIT)) & M_APT_1BIT) >> P_APT_1BIT,
            "apt_lo": (await self._rd(A_APT_LO)) & M_APT_LO,
            "prob_01": (markov & M_PROB_01) >> P_PROB_01,
            "prob_10": (markov & M_PROB_10) >> P_PROB_10,
            "bypass": (decor & M_DECOR_BYPASS) >> P_DECOR_BYPASS,
            "sample_clk_div": (decor & M_DIV) >> P_DIV,
            "byte_mask": ((await self._rd(A_DECOR_MASK)) & M_BYTE_MASK) >> P_BYTE_MASK,
            "compressor_bypass": ((await self._rd(A_CTRL)) & M_CTRL_BYPASS) >> P_CTRL_BYPASS,
        }

    async def _full_window(self, part: str, roles: tuple[str, ...]) -> None:
        """One window of FULL_WINDOW words with the lane roles of ``part``."""
        w = FULL_WINDOW
        await self._wr(A_WINDOW, ENTROPY_SOURCE.value("HEALTH_TEST_WINDOW_SIZE", SIZE=FULL_GAP))
        self.noise.set_lanes(full_lanes(roles, self.plan.alternates))
        mark = self.noise.mark()
        sel = FULL_WATERMARK.get(part)
        carry: int | str = "na"
        if sel is not None:
            await self._wr(A_WM_NUM, ENTROPY_SOURCE.value("HT_WATERMARK_NUM", WATERMARK_NUM=sel))
            carry = (await self._rd(A_WM)) & WATERMARK_MASK
        await self._clear_gen_statuses()
        top = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        if top:
            await self._wr(A_HT_STATUS, top)
        _, totals0, _ = await self._top_regs()
        lead = FULL_LEAD - self.noise.words_since(mark)
        if lead > 0:
            await self._wait_words(lead, FULL_GAP)
        start = await self._wait_wrap(FULL_GAP)
        await self._wr(A_WINDOW, ENTROPY_SOURCE.value("HEALTH_TEST_WINDOW_SIZE", SIZE=w))
        # Read after the last gap wrap, so the reads cover every gap window.
        pre_gen = await self._gen_statuses()
        pre_top = (await self._rd(A_HT_STATUS)) & M_HT_STATUS
        cfg = await self._full_cfg()
        end = await self._wait_wrap(w)
        gen = await self._gen_statuses()
        status, totals1, _ = await self._top_regs()
        wm_sel = (await self._rd(A_WM_NUM)) & SEL_MASK
        wm = (await self._rd(A_WM)) & WATERMARK_MASK
        want_cfg = {
            "window_rb": w,
            "enable": HT_EN_APT | HT_EN_MKV,
            "apt_1bit": FULL_APT_LIMIT,
            "apt_lo": 0,
            "prob_01": FULL_MKV_LIMIT,
            "prob_10": 0,
            "bypass": BYPASS_ALL,
            "sample_clk_div": FULL_SAMPLE_CLK_DIV,
            "byte_mask": BYTE_MASK_ALL,
            "compressor_bypass": 0,
        }
        self.chk.ctrl(
            "HT-FULL-WINDOW",
            cfg == want_cfg and end - start == w and pre_top == 0 and all(s == 0 for s in pre_gen),
            part=part,
            words=end - start,
            window=w,
            pre_gen_status=[f"0x{s:02x}" for s in pre_gen],
            pre_ht_status=f"0x{pre_top:02x}",
            **cfg,
        )
        got = [s & GRADED_BITS for s in gen]
        want = [FULL_ROLE_BITS[roles[j // 4]] for j in range(NUM_LANES)]
        for name, lanes, stat in (
            ("HT-FULL-APT", [j for j in range(NUM_LANES) if roles[j // 4] != "alternate"], w),
            ("HT-FULL-MKV", [j for j in range(NUM_LANES) if roles[j // 4] == "alternate"], w // 2),
        ):
            self.chk.ok(
                name,
                all(got[j] == want[j] for j in lanes),
                part=part,
                lanes=lanes,
                roles=[roles[j // 4] for j in lanes],
                window=w,
                apt_limit=FULL_APT_LIMIT,
                mkv_limit=FULL_MKV_LIMIT,
                stat=stat,
                gen_status=[f"0x{got[j]:02x}" for j in lanes],
                want=[f"0x{want[j]:02x}" for j in lanes],
            )
        self.chk.obs(
            "HT-FULL-TOP",
            part=part,
            ht_status=f"0x{status:02x}",
            watermark_sel=wm_sel,
            watermark_carry=carry,
            watermark=wm,
            window=w,
        )
        self.chk.info(
            "HT-FULL-TOTALS",
            part=part,
            **{f"{n.lower()}_before": totals0[n] for n in TOTALS},
            **{n.lower(): totals1[n] for n in TOTALS},
        )
