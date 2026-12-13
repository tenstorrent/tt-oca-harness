# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC persistent-failure threshold: trip, no trip, gap, disable, halt and exit.

Contract (``hw/ip/entropy_source/doc/architecture.adoc:146``, ``:167`` and ``:169``;
``hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc:71``, ``:140``,
``:209``, ``:409``, ``:411``, ``:728``, ``:762``):
  * ``ALERT_SUMMARY_FAIL_COUNTS.ANY_FAIL_COUNT`` counts consecutive failing
    health-test windows. When it reaches ``ALERT_THRESHOLD.THRESHOLD`` (T, reset
    0x4) the main state machine enters AlertHang: ``MAIN_SM_STATUS.ALERT`` and
    ``INTR_STATUS.PERSISTENT_FAILURE`` set and the entropy output halts.
  * The state machine sees the count first at the end of window T + 1, the
    window after the one that makes it reach T (``architecture.adoc``,
    "Persistent Failure and AlertHang", and the table "Persistent-failure trip
    at the end of window T+1"). With the boot health-test phase done, the alert
    trips there whether window T + 1 fails or passes. In the boot phase it trips
    there if window T + 1 fails; if window T + 1 passes, the boot phase
    completes, the counter clears and the alert does not trip.
  * A threshold of 0 disables the comparator; the counter keeps counting.
  * AlertHang lasts until a reset or until ``CTRL.MODULE_ENABLE`` is cleared.
    A write of one clears the sticky bits and does not resume the output.
  * The TRNG reset is a full-IP reset (``architecture.adoc:276``), so
    ``ALERT_THRESHOLD`` reads its reset value after it.
  * ``MAIN_SM_STATUS.ERR`` (``entropy_source.rdl:650``, RW1C, reset 0x0)
    latches a health-test counter integrity error and clears on a write of 1
    (W1C) or on the full entropy-source reset (``architecture.adoc:167``).
    ``INTR_STATUS.PERSISTENT_FAILURE`` (``entropy_source.rdl:143``, reset 0x0)
    also indicates a health-test counter error.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+esrc_noise_force``. ``SW_RESET_N`` baseline 0x20: the TRNG is released, the
Key Manager and every crypto engine are held. The noise model drives
``balanced`` on all 12 lanes from before the first TRNG reset release; a burst
drives ``stuck0`` on all lanes for whole windows (W strobes of
``esrc_decor_valid_o``), then the four break words (``BREAK``), then
``balanced`` again. Every ESRC start is a clean start of the window W.

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): the trip thresholds, 3 and a drawn T_d (4, 5 or 7), or in shard 3
both 5 and 7 (drawn without replacement, so every shard-3 seed trips at 5 and at
7); the order of the blocks, with the threshold 0 after at least one trip block;
the window of each threshold (256 or 512), the clean gap of the
consecutive leg (2, 3 or 4 windows), the order of the two trips of each
threshold, the masks and the permutation of ``balanced``, and the two counter
bits of the ERR leg (two different bits of the 32-bit counter copy), and the
illegal main-state encoding of the illegal-state leg. A second stream
(``SepSeededRng(seed ^ CC_TARGET_SALT)``, so the draws above keep their values)
draws the order of the six target legs of CHK-SM-ERR, and for each target the
lane (0 to 11, lane targets only), the counter within the target (``slot``)
and the bit below that counter's width (CC_TARGETS). A third stream
(``SepSeededRng(seed ^ PF_ROW_SALT)``) draws, per trip threshold, which of its
two trips also fails window T + 1 (the other passes it), the threshold of the
boot-phase leg, and the order of its two rows.

Shards (``env/sep_shard.py``): shard 1 is the reset leg and the threshold
blocks; shard 2 is the reset leg and the ERR leg; shard 3 is the reset leg and
the threshold blocks 0, 5 and 7, with no no-trip leg, and it does not grade
CHK-PF-NOTRIP and CHK-PF-TRIP-HOLD: it logs ``INFO-BLOCKED CHK-PF-TRIP-HOLD``
at each trip, with the reason, and releases no cell by them. The exact peak
of every trip is still graded there, by CTRL-PF-TRIP-LATENCY. Shard 1 and the
entry without ``+sep_shard`` grade both. The entry without
``+sep_shard`` runs every leg, the ERR leg last.

Checkers:
  CHK-PF-RESET    ALERT_THRESHOLD reads 0x4 after a TRNG reset that follows a
                  write of 7. Control: it read 7 before the reset.
  CHK-PF-TRIP-COUNT  every trip: exactly T failing windows (an exact burst,
                  below), in one of the two trips of a threshold one more
                  failing window (T + 1), then clean noise. ALERT reads 1 within LAT_WINDOWS
                  windows of words from the start of window T (a wait bound,
                  not a graded latency), PF reads 1, and the peak of
                  ANY_FAIL_COUNT is at least T, in every shard;
                  CHK-PF-TRIP-HOLD grades it as exactly the number of failing
                  windows (T, or T + 1). Control: ALERT = PF = 0 and
                  ANY_FAIL_COUNT = 0 before the burst, and ALERT_THRESHOLD read
                  back T after the start of the trip. Its FCOV cells are
                  released only when the peak is exactly the number of failing
                  windows, the value CHK-PF-TRIP-HOLD grades; otherwise the leaf
                  logs INFO-PF-TRIP-COUNT-HOLD with the peak and releases none.
                  This holds in shard 3 too, where only CTRL-PF-TRIP-LATENCY
                  grades the exact peak, after this release: with another peak
                  it fills no trip cell.
  CHK-PF-TRIP-HOLD   every trip: at a read after the clean window that follows
                  the last failing window has ended, ALERT = PF = 1, and the
                  peak of ANY_FAIL_COUNT is the number of failing windows.
                  Control: the clean noise ran for at least W + W/8 words after
                  the break words.
  CHK-PF-TRIP-LATENCY  every trip, with BOOT_PHASE_DONE 1 (the BootPhaseDone
                  row of the trip table): ALERT reads 0 at every poll whose
                  MAIN_SM_STATUS read completes before window T + 1 can end,
                  and 1 at every poll issued TRIP_SLACK_WORDS word after window
                  T + 1 must have ended, whether window T + 1 fails or passes
                  (``t1_fail``). The window ends are bounded from the reads of
                  ANY_FAIL_COUNT around the wrap that ends window T - 1
                  (``window_t1_split``). A DUT that trips at the end of window T
                  fails the first part; one that trips at the end of window
                  T + 2 or later fails the second. Control: BOOT_PHASE_DONE
                  reads 1 before the end, at least one poll falls in window
                  T + 1 after the end of window T, at least one poll comes
                  after the end of window T + 1, and the peak of
                  ANY_FAIL_COUNT is T + ``t1_fail`` in every entry, shard 3
                  included, so a trip drawn with ``t1_fail`` = 1 whose window
                  T + 1 passes logs ``CTRL-MISSING PF-TRIP-LATENCY`` and fails.
  CHK-PF-BOOT-TRIP  one leg per leaf, at the drawn boot threshold: the boot
                  health-test phase starts with stuck noise (``_boot_leg``),
                  windows 1 to T + 1 fail, and ALERT reads 0 before window
                  T + 1 can end and 1 after it must have ended (the BootHTRunning
                  row with a failing window T + 1). Control: BOOT_PHASE_DONE
                  reads 0 at the enable and at every poll before the end of
                  window T + 1, the peak of ANY_FAIL_COUNT is T + 1, polls
                  fall on both sides of that end, and ALERT_THRESHOLD read
                  back T after the start of the leg. INFO-PF-BOOT-TRIP-STATE logs
                  BOOT_PHASE_DONE and ANY_FAIL_COUNT after the trip.
  CHK-PF-BOOT-NOTRIP  the same leg with only windows 1 to T failing: ALERT and
                  PF read 0 at every poll up to LAT_WINDOWS windows of words
                  from the start of window T, every ANY_FAIL_COUNT read issued
                  after window T + 1 must have ended reads 0, and
                  BOOT_PHASE_DONE reads 1 at the last poll (the BootHTRunning
                  row with a passing window T + 1). Control: as CHK-PF-BOOT-TRIP,
                  with the peak T.
  INFO-PF-BOOT-DONE-TRIP  every trip, after the burst: MAIN_SM_STATUS
                  BOOT_PHASE_DONE and ALERT. Logged, not graded: no text states
                  whether BOOT_PHASE_DONE drops at the trip.
  CHK-PF-NOTRIP   an exact burst of T - 1 failing windows, then clean noise:
                  ALERT = PF = 0 at every poll up to LAT_WINDOWS windows of
                  words from the start of window T - 1 (the alert bound of the
                  trip legs), the peak of ANY_FAIL_COUNT is T - 1, and
                  ANY_FAIL_COUNT reads 0 at the last read. Control: the trips
                  of the same threshold reach the alert, the peak is non-zero,
                  and ALERT_THRESHOLD read back T after the start of the leg.
  CHK-PF-CONSEC   consec_bursts(T) bursts of T - 2 stuck windows (three at
                  T = 3, two at T >= 4), each pair apart by a clean gap: the
                  peak of ANY_FAIL_COUNT of each burst is at least T - 2, no
                  alert at any poll up to LAT_WINDOWS windows of words after the
                  last burst, and the count clears by the wrap 2W words after
                  the break words (below). A burst of n x W stuck words holds a
                  zero run above REPETITION_LIMIT = 200 for its last
                  n x W - 200 > (n - 1) x W words, so at least n windows fail
                  in it, whatever its offset to the window wraps. The bursts
                  sum to at least T failing windows, so a DUT that accumulates
                  across the gaps trips at every threshold and offset. Control: the
                  trips of the same threshold reach the alert, and
                  ALERT_THRESHOLD read back T after the start of the leg.
  CHK-PF-DISABLE  T = 0, ten stuck windows: no alert at any poll up to
                  LAT_WINDOWS windows of words after the burst, ANY_FAIL_COUNT
                  peak > 8, and after the burst the count clears by the wrap 2W
                  words after the break words (below). Then INTR_ENABLE is
                  set to PERSISTENT_FAILURE only and every INTR_STATUS bit is
                  cleared (W1C): INTR_STATUS AND INTR_ENABLE reads 0
                  (CTRL-PF-DISABLE-PIC16) and vector bit 15 of
                  ``sep_internal_interrupts_probe_o`` (PIC source 16) reads 0,
                  since no enabled source is set (entropy_source.rdl
                  INTR_ENABLE). A set PERSISTENT_FAILURE bit fails the check;
                  the CHK line carries ``pic16_graded``. Control: every trip of the blocks that ran
                  before it reaches the alert, and CHK-PIC16 of the same leaf
                  reads the source at 1.
  CHK-PF-DISABLE-PIC16-SET  runs only when CHK-PF-DISABLE fails because an
                  enabled INTR_STATUS bit is still set after the clear: PIC source
                  16 reads 1 (entropy_source.rdl:141-145, :193). A correct DUT does
                  not reach it, so it is not required evidence.
  CHK-PF-HALT     after a trip, BUSY = 0 and a drain: LEVEL stays 0 and
                  ``esrc_compress_vld_o`` is silent for H = t_ref. Control: the
                  clean run shows 24 stream strobes in t_ref (CTRL-PF-STREAM;
                  the CHK line prints the counted strobes as ctrl_stream_vld).
  CHK-SM-ERR      the last leg, after a TRNG reset. ``leg=set``: ERR reads 0,
                  then the counter-copy inject (``esrc_cntr_inject_i``: one
                  copy of the ``REPCNT_TOTAL_FAILS`` counter differs from the
                  other in one drawn bit, ``docs/SEP_TB_ARCH.adoc``), a wait of
                  SM_ERR_WAIT_CLKS clocks, and ONE read: ERR reads 1. With
                  INTR_ENABLE written to all ones before the leg,
                  PERSISTENT_FAILURE reads 0 before the inject and 1 after it.
                  ``leg=reset_clears``: a second inject in the other drawn
                  bit, ERR reads 1, a TRNG reset (the inject drops before the
                  release), and ERR reads 0 and PERSISTENT_FAILURE reads 0.
                  Each line grades the whole ERR field (and the
                  PERSISTENT_FAILURE field where named); the read words are
                  logged. The ``leg=set`` line above carries ``target=repcnt``.
  CHK-SM-ERR ``leg=set target=<t>``  after the sticky leg, one leg per target
                  ``window``, ``lane_rep``, ``lane_apt``, ``lane_markov``,
                  ``total`` (APT high/low, Markov high/low totals and the
                  any-alert fails counter), ``alert`` (the five alert-fails
                  counters), in the drawn order, each after its own TRNG reset:
                  the ``leg=set`` grade above with one copy of the drawn counter
                  of that target held apart from its partner. ERR 0 and
                  PERSISTENT_FAILURE 0 before the inject, ERR 1 and
                  PERSISTENT_FAILURE 1 one read after SM_ERR_WAIT_CLKS + 1
                  clocks (``entropy_source.rdl`` ERR: "health-test counter
                  integrity error"; ``architecture.adoc:134``: the window counter
                  is a ``prim_count``). Every counter of the six targets runs on
                  ``clk_i``, so the legs need no compressor setting. A TRNG reset
                  after the last target leg clears ERR for the illegal-state leg.
  CTRL-SM-ERR-INTR-EN  the leg=set leg and each target leg, after its TRNG
                  reset and before the window opens: INTR_ENABLE is written to all
                  ones of its defined bits and read back; the readback must
                  equal the written mask (``entropy_source.rdl`` INTR_ENABLE).
                  The line logs the written value and the readback. A missing
                  control fails the leaf and releases no cell of the next grade.
  CTRL-SM-ERR-TARGET  each target leg: the lane and slot variables read back
                  the drawn values, ``esrc_cntr_copy_err_o``, the copy mismatch
                  flag of the selected counter itself, reads 0 before the inject
                  and 1 at a clock while the inject is held (``err_clk``); the
                  two copies of that counter are logged (``pri``, ``sec``). It
                  shows that the inject reached the counter, apart from the
                  error path that the CHK grades.
  INFO-SM-ERR-CAUSE-W0  the inject is dropped (the copies stay apart), a write
                  of 0 to MAIN_SM_STATUS, then ERR at the next read. Logged, not
                  graded: the integrity error persists, so ERR latches again
                  whatever the write did. CHK-SM-ERR-W0 grades the write of 0
                  with no cause left.
  INFO-SM-ERR-CAUSE-W1C  a write of 1 to ERR while the integrity error
                  persists, then ERR at the next read. Logged, not graded: no
                  text states whether a write of 1 clears ERR while its cause
                  persists. Both INFO writes run with the coverage window closed.
  CHK-SM-ERR ``leg=sticky``  after ``leg=reset_clears``, in its own window:
                  ERR reads 0, then ``esrc_main_sm_err_inject_i`` forces the
                  state machine error output to 1 for SM_ERR_WAIT_CLKS clocks
                  and ERR reads 1; the input drops (the state machine is not
                  forced, so no cause remains; ``docs/SEP_TB_ARCH.adoc``), and
                  SM_ERR_WAIT_CLKS clocks later ERR still reads 1
                  (``entropy_source.rdl`` ERR: woclr, stickybit). Control:
                  CTRL-SM-ERR-STICKY-CAUSE, at that read the inject input
                  reads 0 and the STATE field equals the STATE of the read
                  before the force (ERR 0 there), so no cause drives ERR at
                  the graded read.
  CHK-SM-ERR-W0   then a write of 0 to MAIN_SM_STATUS, and ERR still reads 1
                  (``entropy_source.rdl`` ERR: woclr, so only a 1 clears).
                  Control: CTRL-SM-ERR-W0, ERR read 0 before the force and 1
                  before the write. Control: CTRL-SM-ERR-W0-WR, the CPU-LSU
                  master port shows the AW handshake at MAIN_SM_STATUS and a B
                  handshake with BRESP OKAY for the write of 0.
  CHK-SM-ERR-W1C  then a write of 1 to ERR, and ERR reads 0 (``entropy_source.rdl``
                  ERR: "Write one or reset the block to clear"). The leaf then
                  clears PERSISTENT_FAILURE, which the inject also set.
  INFO-SM-ILLEGAL  VCS only, after the ERR leg, when ERR reads 0 (logged in
                  the OBS line): the leaf forces a drawn encoding
                  outside the state set of the main state machine design
                  package on its state flops for 2 clocks and releases it; after
                  SM_ERR_WAIT_CLKS clocks ERR is logged. Logged, not graded: no
                  .adoc or RDL lists the legal encodings of MAIN_SM_STATUS.STATE,
                  so no specification makes the forced value an illegal state.
                  The leg cannot fail the leaf: under Verilator (the state
                  flops are not public), with no handle, or with ERR not 0
                  before the force it logs ``INFO-SM-ILLEGAL-SKIP`` and ends.
  INFO-SM-ILLEGAL-PF  INTR_STATUS.PERSISTENT_FAILURE after the illegal state.
                  Logged, not graded: the RDL names a health-test failure or a
                  counter error for it, not an illegal state.
  CHK-PIC16       every trip that ends by a MODULE_ENABLE cycle, once ALERT
                  reads 1: vector bit 15 of ``sep_internal_interrupts_probe_o``
                  (PIC source 16, the entropy-source interrupt;
                  ``hw/sys/sep/doc/interrupts.adoc:23``, ``:109-113``) reads 1,
                  with INTR_ENABLE.PERSISTENT_FAILURE set by the clean start
                  (``entropy_source.adoc:164``). Every other INTR_STATUS bit
                  is cleared (W1C) before the read. Control: INTR_STATUS then
                  reads PERSISTENT_FAILURE and no other bit (CTRL-PIC16).
  CHK-PF-RECOVER  W1C: both bits 0 and the output stays halted for H; a
                  MODULE_ENABLE cycle or a TRNG reset restarts the output
                  (BOOT_PHASE_DONE = 1, LEVEL rises); the reset clears both bits.
                  After the TRNG reset the leaf writes no CTRL before the grade:
                  MODULE_ENABLE keeps its reset value 1, the leaf writes the
                  clean limits of the reset window W0 = 2048 and BYPASS only
                  (``SepEsrcCleanStart.run_live``), and BOOT_PHASE_DONE and
                  LEVEL then show that the reset alone ended AlertHang.
                  Control: both bits read 1 before the clear and the reset.
Count clear of CHK-PF-CONSEC and CHK-PF-DISABLE: ANY_FAIL_COUNT clears after an
accepted passing window (``entropy_source.adoc:71``). The window that holds the
break words ends at most W words after them and the next window holds clean
noise only, so the count is 0 from the wrap 2W words after the break words. A
read of the count must read 0, and every read issued more than 2W words after
the break words must read 0 (``zero_word``, ``last_nonzero_word``). The word
count is taken at the issue of the read, so the read latency is not in the
bound. A DUT that keeps the count one more clean window fails.
Exact burst of n failing windows: ANY_FAIL_COUNT reads 0, then stuck0 from
the next strobe and back-to-back reads of ANY_FAIL_COUNT. ANY_FAIL_COUNT counts
one failing window at each window wrap (``architecture.adoc:146``), so the
first read of n - 1 comes just after the wrap that starts window n (word o).
A window that holds no stuck word passes (the clean-window rule below), so the
first failing window ends at word 1 or later and the wrap that ends failing
window n - 1 comes after word (n - 2) x W: CHK-PF-TRIP-COUNT, CHK-PF-TRIP-HOLD
and CHK-PF-NOTRIP fail with ``reason=early:count_<n - 1>`` when o <= (n - 2) x W
(``wrap_obs`` = [word of the read before, o], ``expect_wrap_word_gt``).
Every stuck word extends the zero run of every lane, so the run is above
REPETITION_LIMIT = 200 from word 201. A run of REPETITION_LIMIT identical values
fails (``architecture.adoc:134``), so word 201 is past the limit (conservative).
The window that holds word 201 fails and ends at or before word 200 + W; each
later stuck window fails too (its run stays above the limit, and its lanes hold
0 ones, under the APT low limit W/4). So the wrap that ends failing window n - 1
comes at or before word (n - 1) x W + 200, and a read issued more than one word
after it reads n - 1.
The three checks fail with ``reason=late:count_<n - 1>`` when the last read that
read below n - 1 was issued after word (n - 1) x W + 201 (``last_below_issue``,
``expect_last_below_issue_max``). The word is taken at the issue of the read, so
the read latency is outside the bound. A DUT that drops one failing window
reads n - 1 one wrap later and fails this bound when the first failing window
ends after word 201.
Stuck0 stays until word o + W - W/8, then the break words and balanced. Window
n holds at least 7W/8 >= 224 stuck words, a zero run above REPETITION_LIMIT =
200 inside the window alone, so it fails. The break words end every
stream-bit zero run W/8 - 4 >= 28 words before the next wrap, so the next
window holds clean noise only and no health test fails in it. The leaf logs
the sum of the ``*_TOTAL_FAILS`` counters after the wrap that ends window n
minus the sum at that wrap (``test_fails_after_window_n``), the DUT record
that the later windows hold no failure. Before the consecutive leg and before
the first trip of a block, a leg that left ALERT, PF or ANY_FAIL_COUNT set is
followed by a restart (``INFO-PF-LEG-RESTART``). CHK-PF-TRIP-HOLD and
CHK-PF-NOTRIP grade the peak of ANY_FAIL_COUNT as exactly n, so a misplaced
switch fails a check and never passes one.

Coverage: each leg runs in its own graded window. Every cell that this leaf
fills from a DUT event is held by the sampler and released by the pass label
``esrc_pa_pass`` (``set_esrc_pa_pass``), which the leaf writes only after the
check that grades that leg passes; a FAIL closes the window. A check releases
nothing when a control was logged absent since the previous grade, or when its
own control (``CTRL-<check>``) is not logged as seen just before it. The trips
of a block run before its no-trip and consecutive legs, and the threshold 0 runs
after a trip block, so the controls of CHK-PF-NOTRIP, CHK-PF-CONSEC and
CHK-PF-DISABLE are logged before those checks are graded. CHK-PF-TRIP-HOLD
is graded at the end of its trip: its values are taken before the halt and exit
legs, which it does not grade. The ``cp_sm_err`` cells set and reset_clears are
held and released by ``ESRC_PA_SM_ERR`` after the CHK-SM-ERR line of that leg
passes, and the w1c_clears cell after CHK-SM-ERR-W1C passes; the two INFO
writes of the ERR leg run with the window closed. Each target leg releases its
``cp_sm_err_target`` cell, and the ``cp_sm_err`` set cell, the same way; a
CTRL-SM-ERR-TARGET logged absent releases nothing.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.handle import Force, Release
from cocotb.triggers import ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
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
from env.sep_fcov_gate import (
    ESRC_PA_CONSEC,
    ESRC_PA_DISABLE,
    ESRC_PA_HALT,
    ESRC_PA_NOTRIP,
    ESRC_PA_RECOVER_E,
    ESRC_PA_RECOVER_R,
    ESRC_PA_RESET,
    ESRC_PA_SM_ERR,
    ESRC_PA_TRIP_COUNT,
    close_graded_window,
    open_graded_window,
    set_esrc_af_clear_bound,
    set_esrc_pa_pass,
)
from env.sep_seeded_rng import SepSeededRng
from env.sep_shard import sep_shard
from env.sep_trial_wait import TrialTimeout, poll_until
from ocah_axi_vip import RESP_OKAY
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, sym
from seq_lib.sep_axi_access_seq import (
    SepAxiAccessSeq,
    capture_addr_handshake,
    capture_resp_handshake,
    take_handshake,
)
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_bringup_seq import (
    ESRC_ALERT_SUMMARY_FAIL_COUNTS,
    ESRC_ALERT_THRESHOLD,
    ESRC_CTRL,
    ESRC_FIFO_RDATA,
    ESRC_FIFO_STATUS,
    ESRC_INTR_ENABLE,
    ESRC_INTR_STATUS,
    ESRC_MAIN_SM_STATUS,
)
from seq_lib.sep_esrc_clean_start_seq import (
    CLEAN_REPETITION_LIMIT,
    LATENCY_FACTOR,
    RESET_WINDOW,
    SepEsrcCleanStart,
    SepEsrcLeafSetup,
)

TEST = "sep_esrc_persistent_alert_rand_test"

ESRC_SHA256_STATUS = sym("ENTROPY_SOURCE_SHA256_STATUS_REG_ADDR")
TOTAL_ADDRS = tuple(
    sym(f"ENTROPY_SOURCE_{name}_TOTAL_FAILS_REG_ADDR")
    for name in ("REPCNT", "APT_HI", "APT_LO", "MARKOV_HI", "MARKOV_LO")
)

BASELINE_PARK = ("otbn", "aes", "hmac", "kmac", "abr")
T_DRAWN = (4, 5, 7)
# Shard 3 runs both of these trip thresholds, in a drawn order, in place of 3 and
# T_d. It trips at 5 and at 7 on every seed. The reset leg reads 4 on every
# seed, and the alert test grades the trip at 3.
T_SHARD3 = (5, 7)
WINDOWS = (256, 512)
GAPS = (2, 3, 4)
DISABLE_WINDOWS = 10
STREAM_STROBES = 24  # three digests of 8 words (architecture.adoc:173)


def consec_bursts(thr: int) -> int:
    """Bursts of T - 2 windows in the consecutive leg: the fewest k with k x (T - 2) >= T."""
    return -(-thr // (thr - 2))


def _fm(reg: str, field: str) -> tuple[int, int]:
    meta = ENTROPY_SOURCE.fields(reg)[field]
    return meta["bm"], meta["bp"]


def _fw(reg: str, field: str) -> int:
    """Width in bits of one RDL field."""
    bm, bp = _fm(reg, field)
    return (bm >> bp).bit_length()


M_ALERT, _ = _fm("MAIN_SM_STATUS", "ALERT")
M_BOOT, _ = _fm("MAIN_SM_STATUS", "BOOT_PHASE_DONE")
M_PF, _ = _fm("INTR_STATUS", "PERSISTENT_FAILURE")
M_PF_EN, _ = _fm("INTR_ENABLE", "PERSISTENT_FAILURE")
M_LEVEL, _ = _fm("FIFO_STATUS", "LEVEL")
M_BUSY, _ = _fm("SHA256_STATUS", "BUSY")
M_ANY, _ = _fm("ALERT_SUMMARY_FAIL_COUNTS", "ANY_FAIL_COUNT")
M_THR, _ = _fm("ALERT_THRESHOLD", "THRESHOLD")
M_ERR, ERR_BP = _fm("MAIN_SM_STATUS", "ERR")
M_STATE, _ = _fm("MAIN_SM_STATUS", "STATE")
STATE_BITS = M_STATE.bit_length()
# Stimulus of an OBS leg only: the encodings of the main state machine, from
# vendor/lowRISC/opentitan/upstream/hw/ip/entropy_src/rtl/entropy_src_main_sm_pkg.sv
# (state_e). No .adoc or RDL lists them, so INFO-SM-ILLEGAL, which forces a value
# outside this set, grades nothing.
MAIN_SM_ENCODINGS = frozenset(
    (
        0b011110101, 0b111010010, 0b101101110, 0b010001110, 0b000101100,
        0b100000001, 0b110100101, 0b000010111, 0b001000000, 0b110100010,
        0b011000011, 0b001011001, 0b100001111, 0b011111000, 0b010111111,
        0b110011000, 0b111001101, 0b111111011, 0b001110011,
    )
)  # fmt: skip
# The main state machine under SEP_ESRC (tb/tb_top.sv). The illegal-state leg
# forces the state flop of u_state_regs and, where it exists, the state_q flop
# that PRIM_FLOP_SPARSE_FSM adds beside it under SIMULATION, with one value, so
# the two stay equal; both are variables and keep the value after the release
# until the next clock edge loads the next state into both.
MAIN_SM_PATH = "u_dut.u_sep.u_sep_crypto.u_sep_trng.u_entropy_source_s3c_scan.u_main_sm"
MAIN_SM_FLOPS = ("u_state_regs.u_state_flop.q_o", "state_q")
# Clocks the illegal value is held on the state flop output.
ILLEGAL_HOLD_CLKS = 2
# Bits of the counter copy that the inject can flip: REPCNT_TOTAL_FAILS.FAIL_COUNT
# is 32 bits (entropy_source.adoc:682).
CNTR_BITS = ENTROPY_SOURCE.mask("REPCNT_TOTAL_FAILS").bit_length()
# Counter-copy inject targets after REPCNT_TOTAL_FAILS (code 0), selected by
# esrc_cntr_inject_bit_i[7:5] with the bench variables esrc_cntr_inj_lane and
# esrc_cntr_inj_slot (docs/SEP_TB_ARCH.adoc): name -> (code, lane target, the
# counters that the slot selects as (label, width)). The widths bound the drawn
# bit; they are not goldens. The totals, the any-alert fails and the alert
# counters take the width of their RDL field (entropy_source.rdl *_TOTAL_FAILS
# FAIL_COUNT, ALERT_SUMMARY_FAIL_COUNTS.ANY_FAIL_COUNT, ALERT_FAIL_COUNTS). The
# window counter and the per-lane test counters have no RDL field, so they take
# the prim_count width of the RTL instance: u_window_cntr 16
# (entropy_generator_complex.sv) and the per-lane test counters 16
# (entropy_health_test.sv RegWidth, one gen_cntrs entry per bit of the 8-bit lane
# stream).
LANE_SLOTS = 8
CC_CODE_SHIFT = 5
CC_TARGET_SALT = 0x5E9C_C7A6
PF_ROW_SALT = 0x7A1E_B007
TOTAL_NAMES = ("apt_hi", "apt_lo", "markov_hi", "markov_lo")
CC_TARGETS: dict[str, tuple[int, bool, tuple[tuple[str, int], ...]]] = {
    "window": (1, False, (("u_window_cntr", 16),)),
    "lane_rep": (2, True, tuple((f"repcnt_cntr{s}", 16) for s in range(LANE_SLOTS))),
    "lane_apt": (3, True, tuple((f"adaptp_cntr{s}", 16) for s in range(LANE_SLOTS))),
    "lane_markov": (4, True, tuple((f"markov_cntr{s}", 16) for s in range(LANE_SLOTS))),
    "total": (
        5,
        False,
        (
            *((n, _fw(f"{n.upper()}_TOTAL_FAILS", "FAIL_COUNT")) for n in TOTAL_NAMES),
            ("any_alert_fails", M_ANY.bit_length()),
        ),
    ),
    "alert": (
        6,
        False,
        tuple(
            (f"{n}_alert", _fw("ALERT_FAIL_COUNTS", f"{n.upper()}_FAIL_COUNT"))
            for n in ("repcnt", *TOTAL_NAMES)
        ),
    ),
}
# A write with no bit set: a write of 0 to ERR (and to ALERT).
SM_W0 = 0
THR_FIELDS = ENTROPY_SOURCE.mask("ALERT_THRESHOLD")
THR_RESET = ENTROPY_SOURCE.reset("ALERT_THRESHOLD")  # 0x4 (entropy_source.adoc:762)
INTR_ENABLE_ALL = ENTROPY_SOURCE.mask("INTR_ENABLE")
INTR_STATUS_ALL = ENTROPY_SOURCE.mask("INTR_STATUS")
CTRL_OFF = ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=0)
CTRL_ON = ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=1)

STREAM_CAP_STROBES = 256  # outer limit of the first 24-word stream count, in strobes
DRAIN_ROUNDS = 64

# The stuck words of the last failing window of an exact burst stop W/TAIL_DIV
# words before the end of that window (see the module docstring).
TAIL_DIV = 8
# A trip waits for ALERT up to this many windows of words from the start of
# window T: window T, the window in which the design acts, and two windows of
# slack. A wait bound only; CHK-PF-TRIP-LATENCY grades the trip window.
LAT_WINDOWS = 4
# Words from the strobe that ends window T + 1 to a read that must see ALERT: the
# main state machine sets ALERT a few clocks after that window end, inside one
# strobe period.
TRIP_SLACK_WORDS = 1
# ANY_FAIL_COUNT clears at the latest at the wrap CLEAR_WINDOWS windows of words
# after the last failing word: the rest of the window that holds it, then one
# clean window (entropy_source.adoc:71: it clears after an accepted passing window).
CLEAR_WINDOWS = 2
# Clocks from the inject rise to the one graded ERR read. A wait bound: no text
# states the latch latency, and a later latch fails CHK-SM-ERR leg=set.
SM_ERR_WAIT_CLKS = 64
# Clocks the leaf holds a bit of esrc_pa_pass before it writes 0.
PA_HOLD_CLKS = 2

# Shards (env/sep_shard.py). Shard 1: the reset leg and the threshold blocks.
# Shard 2: the reset leg and the ERR leg, which no ANY_FAIL_COUNT grade touches.
# Shard 3: the reset leg and the blocks 0, 5 and 7, without the no-trip leg and
# without the CHK-PF-TRIP-HOLD grade.
SHARD_EVIDENCE = {
    1: (
        "CHK-PF-RESET",
        "CHK-PF-TRIP-COUNT",
        "CHK-PF-TRIP-HOLD",
        "CHK-PF-TRIP-LATENCY",
        "CHK-PF-BOOT-TRIP",
        "CHK-PF-BOOT-NOTRIP",
        "CHK-PF-NOTRIP",
        "CHK-PF-CONSEC",
        "CHK-PF-DISABLE",
        "CHK-PF-HALT",
        "CHK-PF-RECOVER",
        "CHK-PIC16",
    ),
    2: ("CHK-PF-RESET", "CHK-SM-ERR", "CHK-SM-ERR-W0", "CHK-SM-ERR-W1C"),
    3: (
        "CHK-PF-RESET",
        "CHK-PF-TRIP-COUNT",
        "CHK-PF-TRIP-LATENCY",
        "CHK-PF-BOOT-TRIP",
        "CHK-PF-BOOT-NOTRIP",
        "CHK-PF-CONSEC",
        "CHK-PF-DISABLE",
        "CHK-PF-HALT",
        "CHK-PF-RECOVER",
        "CHK-PIC16",
    ),
}
# Checks that shard 3 does not grade: it runs no no-trip leg, and it logs the
# CHK-PF-TRIP-HOLD values as an INFO line.
SHARD3_UNGRADED = ("PF-NOTRIP", "PF-TRIP-HOLD")
# Checks whose pass bit releases cells only when the control of the same check
# was logged as seen just before the grade (``_grade``).
CTRL_GATED = ("PF-RESET", "PF-TRIP-COUNT", "PF-NOTRIP", "PF-CONSEC", "PF-DISABLE", "PF-RECOVER")

STUCK0 = [Stuck(0)] * NUM_LANES
STUCK1 = [Stuck(1)] * NUM_LANES
# The break words that end a stuck0 burst. The BIW stage computes y = a*b + c in
# GF(2^8) over three sets of four lanes (architecture.adoc:116). All lanes at 1
# give 0xFF*0xFF + 0xFF, which leaves some stream bits at 0, so one break word
# does not end every stream-bit run. Then one word per set with that set at 1
# and the other two at 0: in the word of the addend set every stream byte reads
# 0xFF, whichever set is the addend, so every stream-bit zero run ends inside the
# break.
SETS = 3
BREAK = [STUCK1] + [
    [Stuck(1) if lane // (NUM_LANES // SETS) == k else Stuck(0) for lane in range(NUM_LANES)]
    for k in range(SETS)
]


@dataclass(frozen=True)
class CcLeg:
    """One target leg of CHK-SM-ERR: the target, its lane and counter, and the flipped bit."""

    target: str
    lane: int
    slot: int
    bit: int

    @property
    def counter(self) -> str:
        return CC_TARGETS[self.target][2][self.slot][0]

    @property
    def inject_bits(self) -> int:
        """esrc_cntr_inject_bit_i: the bit index in [4:0] and the target code in [7:5]."""
        return self.bit | (CC_TARGETS[self.target][0] << CC_CODE_SHIFT)


@dataclass(frozen=True)
class Plan:
    seed: int
    trip_thr: tuple[int, ...]
    order: tuple[int, ...]
    window: dict[int, int]
    gap: dict[int, int]
    trips: dict[int, tuple[str, str]]
    balanced: tuple[Balanced, ...]
    inj_bits: tuple[int, int]
    illegal_state: int
    cc_legs: tuple[CcLeg, ...]
    t1_fail: dict[int, tuple[bool, bool]]
    boot_thr: int
    boot_rows: tuple[str, str]

    def describe(self) -> str:
        blocks = " ".join(
            f"T{t}:win={self.window[t]}"
            + (f",gap={self.gap[t]},trips={'+'.join(self.trips[t])}" if t else "")
            for t in self.order
        )
        return (
            f"trip_thr={','.join(str(t) for t in self.trip_thr)} order={','.join(str(t) for t in self.order)} {blocks} "
            f"{describe(self.balanced)} inj_bits={self.inj_bits[0]},{self.inj_bits[1]} "
            f"illegal_state=0x{self.illegal_state:03x} cc_legs="
            + ",".join(f"{c.target}:{c.lane}:{c.counter}:{c.bit}" for c in self.cc_legs)
            + " t1_fail="
            + ",".join(
                f"T{t}:{'+'.join(str(int(f)) for f in self.t1_fail[t])}"
                for t in sorted(self.t1_fail)
            )
            + f" boot_thr={self.boot_thr} boot_rows={'+'.join(self.boot_rows)}"
        )


def draw_plan(seed: int, shard: int | None = None) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access.

    The trip thresholds are 3 and T_d (drawn from T_DRAWN), or in shard 3 the two
    values of T_SHARD3 (drawn without replacement, so only their order is drawn).
    The threshold 0 runs after at least one trip block: the trips of the blocks
    before it are the control of CHK-PF-DISABLE.
    """
    rng = SepSeededRng(seed)
    if shard == 3:
        trip_thr = list(T_SHARD3)
    else:
        trip_thr = [3, rng.choice(T_DRAWN)]
    rng.shuffle(trip_thr)
    pos = rng.choice(range(1, len(trip_thr) + 1))
    order = trip_thr[:pos] + [0] + trip_thr[pos:]
    window: dict[int, int] = {}
    gap: dict[int, int] = {}
    trips: dict[int, tuple[str, str]] = {}
    for t in (0, *sorted(trip_thr)):
        window[t] = rng.choice(WINDOWS)
        if t:
            gap[t] = rng.choice(GAPS)
            tr = ["E", "R"]
            rng.shuffle(tr)
            trips[t] = (tr[0], tr[1])
    balanced = tuple(balanced_lanes(rng))
    bit_a = rng.choice(range(CNTR_BITS))
    bit_b = rng.choice([b for b in range(CNTR_BITS) if b != bit_a])
    illegal = rng.choice([v for v in range(1 << STATE_BITS) if v not in MAIN_SM_ENCODINGS])
    return Plan(
        seed,
        tuple(trip_thr),
        tuple(order),
        window,
        gap,
        trips,
        balanced,
        (bit_a, bit_b),
        illegal,
        draw_cc_legs(seed),
        *draw_rows(seed, trip_thr),
    )


def draw_rows(
    seed: int, trip_thr: list[int]
) -> tuple[dict[int, tuple[bool, bool]], int, tuple[str, str]]:
    """The rows of the alert trip table, from a stream of their own.

    Per trip threshold, the window after window T fails in one of its two trips
    and passes in the other (drawn order), so every block runs both rows of the
    boot-phase-done state. The threshold of the boot-phase leg and the order of
    its two rows (``trip``: window T + 1 fails, ``notrip``: it passes) are drawn.
    """
    rng = SepSeededRng(seed ^ PF_ROW_SALT)
    t1_fail: dict[int, tuple[bool, bool]] = {}
    for t in sorted(trip_thr):
        f = [False, True]
        rng.shuffle(f)
        t1_fail[t] = (f[0], f[1])
    boot_thr = rng.choice(sorted(trip_thr))
    rows = ["trip", "notrip"]
    rng.shuffle(rows)
    return t1_fail, boot_thr, (rows[0], rows[1])


def draw_cc_legs(seed: int) -> tuple[CcLeg, ...]:
    """The target legs of CHK-SM-ERR, from a stream of their own.

    Every target runs once, in a drawn order; the lane (lane targets only), the
    counter within the target and a bit below its width are drawn per target.
    """
    rng = SepSeededRng(seed ^ CC_TARGET_SALT)
    names = list(CC_TARGETS)
    rng.shuffle(names)
    legs = []
    for name in names:
        _, per_lane, counters = CC_TARGETS[name]
        lane = rng.randrange(NUM_LANES) if per_lane else 0
        slot = rng.randrange(len(counters))
        bit = rng.randrange(counters[slot][1])
        legs.append(CcLeg(name, lane, slot, bit))
    return tuple(legs)


def _handle(path: str):
    """The simulator handle at a dotted path below the tb top, or None."""
    node = cocotb.top
    for part in path.split("."):
        node = getattr(node, part, None)
        if node is None:
            return None
    return node


def window_t1_split(recs: list, issue_prev: int, o: int, win: int) -> dict:
    """Split the polls of an exact burst at the end of window T + 1.

    The wrap that ends window T - 1 comes at or after the word at the issue of
    the last read of ANY_FAIL_COUNT below T - 1 (``issue_prev``) and at or before
    the word at the completion of the first read of T - 1 (``o``). Windows hold W words, so the wrap that ends
    window T + 1 comes at word ``issue_prev`` + 2W or later and at word o + 2W or
    earlier. ``before``: polls whose MAIN_SM_STATUS read completed before word
    ``issue_prev`` + 2W, so before that wrap; ``in_t1``: those of them issued
    after word o + W, after the wrap that ends window T; ``after``: polls whose
    MAIN_SM_STATUS read was issued TRIP_SLACK_WORDS words after word o + 2W or
    later; ``after_cnt``: polls whose ANY_FAIL_COUNT read was issued then.
    """
    pre = issue_prev + 2 * win - 1
    post = o + 2 * win + TRIP_SLACK_WORDS
    before = [r for r in recs if r[1] <= pre]
    return {
        "pre": pre,
        "post": post,
        "before": before,
        "in_t1": [r for r in before if r[0] > o + win],
        "after": [r for r in recs if r[0] >= post],
        "after_cnt": [r for r in recs if r[4] >= post],
    }


class _Esrc(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"


@dataclass
class _Block:
    """Results of one threshold block, graded after its last leg."""

    thr: int
    win: int
    t_ref: int | None = None
    notrip: dict | None = None
    consec: dict | None = None
    trip_alert: list[int] | None = None
    start_timeout: str | None = None
    notrip_thr: int | None = None  # ALERT_THRESHOLD readback before the no-trip burst
    consec_thr: int | None = None  # ALERT_THRESHOLD readback before the consecutive bursts


@pyuvm.test()
class sep_esrc_persistent_alert_rand_test(sep_base_test):
    """Threshold reset value, trip, no trip, consecutive gap, disable, halt and exits."""

    required_evidence = (
        "CHK-PF-RESET",
        "CHK-PF-TRIP-COUNT",
        "CHK-PF-TRIP-HOLD",
        "CHK-PF-TRIP-LATENCY",
        "CHK-PF-BOOT-TRIP",
        "CHK-PF-BOOT-NOTRIP",
        "CHK-PF-NOTRIP",
        "CHK-PF-CONSEC",
        "CHK-PF-DISABLE",
        "CHK-PF-HALT",
        "CHK-PF-RECOVER",
        "CHK-PIC16",
        "CHK-SM-ERR",
        "CHK-SM-ERR-W0",
        "CHK-SM-ERR-W1C",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        shard = sep_shard(self, SHARD_EVIDENCE)
        await self.bring_up_no_cpu(park=BASELINE_PARK)
        seed = self.random_seed()
        plan = draw_plan(seed, shard)
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)
        self.esrc = _Esrc(self)
        self.clk = SepBitWatch(dut.rst_ni, {"rst_ni": 0}, name="clk_count").start()
        self.noise = SepEsrcPatternNoise(logger=self.logger)
        self.noise.start(list(plan.balanced))
        self.vld: SepBitWatch | None = None
        self.p: int | None = None
        self.setup = SepEsrcLeafSetup(self, self.swrst, self.noise)
        self.stream_clean: int | None = None
        self.t_ref_strobes: int | None = None
        # Per trip block that has run: the alert of each of its trips (control of
        # CHK-PF-DISABLE).
        self.block_trips: dict[int, list[int]] = {}
        # Control of each check, logged just before its grade; popped by _grade.
        self.ctrl_seen: dict[str, bool] = {}
        # A control that was logged absent since the last grade.
        self.ctrl_absent = False
        self.disable_result: dict | None = None
        self.started = False
        self.thr_rb: int | None = None
        self.trip_graded = False
        self.trip_hold: dict | None = None
        self.ungraded = SHARD3_UNGRADED if shard == 3 else ()
        self.run_notrip = shard != 3

        await self._reset_value_leg()
        if shard != 2:
            for thr in plan.order:
                if thr == 0:
                    await self._block_disable()
                else:
                    await self._block_trip(thr)
            close_graded_window(self.logger)
        if shard not in (1, 3):
            await self._sm_err_leg()
            await self._sm_err_target_legs()
            await self._sm_illegal_leg()
        close_graded_window(self.logger)

        await self.noise.stop()
        if self.vld is not None:
            await self.vld.stop()
        await self.clk.stop()
        self.chk.finish()

    # --- bus, clocks and bounds ----------------------------------------------------
    def _now(self) -> int:
        return self.clk.clk

    async def _rd(self, addr: int) -> int:
        return await self.esrc._rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.esrc._wr(addr, data)

    async def _wr_ctrl(self, name: str, addr: int, data: int) -> None:
        """One register write, logged as control ``name`` from the CPU-LSU master port.

        The control is seen only when the port shows an AW handshake at ``addr``
        and a B handshake, and the write response is OKAY. A write that issues
        no handshake, or a response that is not OKAY, logs ``CTRL-MISSING``.
        """
        aw = cocotb.start_soon(capture_addr_handshake("aw"))
        b = cocotb.start_soon(capture_resp_handshake("b"))
        seq = SepAxiAccessSeq(
            "esrc_wr",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data,
            length=4,
            size=_Esrc._AXI_SIZE,
        )
        await self.start_seq(seq)
        aw_seen = take_handshake(aw)
        b_seen = take_handshake(b) is not None
        aw_addr = None if aw_seen is None else aw_seen["addr"]
        self._ctrl(
            name,
            aw_addr == addr and b_seen and seq.resp_code == RESP_OKAY,
            addr=f"0x{addr:08x}",
            aw_addr="none" if aw_addr is None else f"0x{aw_addr:08x}",
            wdata=f"0x{data:08x}",
            b_seen=b_seen,
            bresp=seq.resp_code,
            expect_bresp=RESP_OKAY,
        )

    def _clocks(self, words: int) -> int:
        assert self.p is not None, "strobe period not measured"
        return words * self.p

    def _word_bound(self, count: int, win: int) -> int:
        """Clocks for ``count`` strobes: the count plus at most one window."""
        return self._clocks(count + min(count, win) + 1)

    def _boot_bound(self, win: int) -> int:
        return self._clocks(2 * win + 64)

    def _latency_bound(self) -> int:
        assert self.stream_clean is not None
        return LATENCY_FACTOR * self.stream_clean

    async def _release(self, bits: int) -> None:
        """Pulse the pass bits of a check that passed (esrc_pa_pass, PA_HOLD_CLKS)."""
        if set_esrc_pa_pass(bits, self.logger):
            for _ in range(PA_HOLD_CLKS):
                await RisingEdge(cocotb.top.clk_i)
            set_esrc_pa_pass(0, self.logger)
            await RisingEdge(cocotb.top.clk_i)

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """Log one control; ``_grade`` of the same check reads the result."""
        seen = self.chk.ctrl(name, cond, **fields)
        self.ctrl_seen[name] = seen
        if not seen:
            self.ctrl_absent = True
        return seen

    async def _grade(self, name: str, cond: bool, bits: int, **fields) -> bool:
        """Grade one check; a FAIL closes the window first, a PASS releases ``bits``.

        A PASS releases nothing, and closes the window, when a control was logged
        absent since the last grade, or when the check is in CTRL_GATED and its own
        control was not logged as seen just before this grade.
        """
        ctrl = self.ctrl_seen.pop(name, None)
        held = self.ctrl_absent or (name in CTRL_GATED and ctrl is not True)
        self.ctrl_absent = False
        if not cond:
            close_graded_window(self.logger)
            return self.chk.ok(name, False, **fields)
        self.chk.ok(name, True, **fields)
        if held:
            close_graded_window(self.logger)
            self.logger.info(
                "INFO-FCOV-ESRC-PA-HOLD %s: a control is absent, no cell released", name
            )
            return True
        if bits:
            await self._release(bits)
        return True

    def _fail(self, name: str, **fields) -> None:
        """A check that cannot be graded (a timeout): the check fails, then the window closes."""
        self.chk.ok(name, False, **fields)
        close_graded_window(self.logger)

    def _pic16(self) -> int:
        """PIC source 16: vector bit 15 of the internal interrupt probe, X fails."""
        v = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << 15)
        return (v >> 15) & 1

    async def _disable_pic16(self) -> dict:
        """The PIC16 part of CHK-PF-DISABLE: INTR_ENABLE = PERSISTENT_FAILURE only,
        W1C every INTR_STATUS bit, then PIC16.

        Graded only when INTR_STATUS AND INTR_ENABLE reads 0 after the clear
        (CTRL-PF-DISABLE-PIC16). Otherwise CHK-PF-DISABLE fails, and
        CHK-PF-DISABLE-PIC16-SET grades PIC16 = 1 for the enabled bit that is set.
        The next clean start enables every source again.
        """
        await self._wr(ESRC_INTR_ENABLE, M_PF_EN)
        await self._wr(ESRC_INTR_STATUS, INTR_STATUS_ALL)
        st = (await self._rd(ESRC_INTR_STATUS)) & INTR_STATUS_ALL
        en = (await self._rd(ESRC_INTR_ENABLE)) & INTR_ENABLE_ALL
        pic = self._pic16()
        fields = {"intr_status": f"0x{st:x}", "intr_enable": f"0x{en:x}"}
        if st & en:
            self.chk.ok("PF-DISABLE-PIC16-SET", pic == 1, **fields, pic16=pic, expect_pic16=1)
            return {"pic16": None, "pic16_graded": 0}
        self.chk.ctrl("PF-DISABLE-PIC16", en == M_PF_EN, **fields)
        return {"pic16": pic, "pic16_graded": 1}

    async def _grade_pic16(self, thr: int, pf: int) -> None:
        """CHK-PIC16 after a trip: vector bit 15 (PIC source 16) reads 1.

        PIC source 16 is the entropy-source interrupt on vector bit 15
        (interrupts.adoc:23, :109-111), and INTR_ENABLE.PERSISTENT_FAILURE, set by
        the clean start, enables the persistent-failure interrupt
        (entropy_source.adoc:18, :164). The clean start enables every interrupt,
        so every other INTR_STATUS bit is cleared (W1C) first. Control: the
        INTR_STATUS read after that clear has PERSISTENT_FAILURE set and no other
        bit, so only PERSISTENT_FAILURE can drive the source.
        """
        await self._wr(ESRC_INTR_STATUS, INTR_STATUS_ALL & ~M_PF)
        st = (await self._rd(ESRC_INTR_STATUS)) & INTR_STATUS_ALL
        pic = self._pic16()
        self._ctrl("PIC16", pf == 1 and st == M_PF, thr=thr, pf=pf, intr_status=f"0x{st:x}")
        await self._grade("PIC16", pic == 1, 0, thr=thr, value=pic, expect_value=1)

    # --- reset and start -----------------------------------------------------------
    async def _trng_reset(self) -> int:
        """TRNG bit 0 then 1 (SepEsrcLeafSetup). Returns the strobe mark at the release."""
        mark = await self.setup.trng_reset()
        if self.vld is None:
            self.vld = SepBitWatch(
                cocotb.top.esrc_compress_vld_o, name="esrc_compress_vld_o"
            ).start()
        return mark

    async def _clean_start(self, win: int, thr: int | None, release_mark: int | None) -> None:
        extra = [(ESRC_INTR_ENABLE, INTR_ENABLE_ALL)]
        if thr is not None:
            extra.append(
                (ESRC_ALERT_THRESHOLD, ENTROPY_SOURCE.value("ALERT_THRESHOLD", THRESHOLD=thr))
            )
        cs = SepEsrcCleanStart(
            self, self.noise, list(self.plan.balanced), window=win, extra_writes=extra
        )
        if release_mark is None:
            await cs.run()
        else:
            await cs.run(release_mark=release_mark)
        self.p = await self.setup.measure_period(self.chk)

    async def _boot_and_level(self, win: int, what: str) -> tuple[bool, bool]:
        """Poll BOOT_PHASE_DONE to 1, then LEVEL above 0. Returns (boot_done, level_rose)."""
        boot, _ = await poll_until(
            lambda: self._rd(ESRC_MAIN_SM_STATUS),
            self._now,
            M_BOOT,
            M_BOOT,
            self._boot_bound(win),
        )
        if not boot:
            self.logger.info(
                "INFO-START-TIMEOUT %s: BOOT_PHASE_DONE not 1 bound=%d", what, self._boot_bound(win)
            )
            return False, False
        bound = self._latency_bound() if self.stream_clean else self._clocks(STREAM_CAP_STROBES)
        level, _ = await self._poll_level_gt0(bound)
        if not level:
            self.logger.info(
                "INFO-START-TIMEOUT %s: FIFO_STATUS.LEVEL stayed 0 bound=%d", what, bound
            )
        return True, level

    async def _poll_level_gt0(self, bound: int) -> tuple[bool, list]:
        t0 = self._now()
        samples = []
        while self._now() - t0 <= bound:
            v = await self._rd(ESRC_FIFO_STATUS)
            samples.append(v)
            if v & M_LEVEL:
                return True, samples
        return False, samples

    async def _start_seq(self, thr: int, win: int) -> None:
        """Reset sequence, clean start with T and W, BOOT_PHASE_DONE and LEVEL.

        The first start of the leaf is bring-up: a failure raises ``AssertionError``.
        A later failure raises ``TrialTimeout``; the leg that owns the start fails its
        check with ``reason=timeout:start`` and the leaf goes on.
        """
        close_graded_window(self.logger)
        mark = await self._trng_reset()
        await self._clean_start(win, thr, mark)
        self.thr_rb = (await self._rd(ESRC_ALERT_THRESHOLD)) & M_THR
        boot, level = await self._boot_and_level(win, "start")
        if not (boot and level):
            what = f"start_boot{int(boot)}_level{int(level)}"
            if self.started:
                raise TrialTimeout(what, self._boot_bound(win))
            raise AssertionError(
                f"ESRC start thr={thr} win={win} boot_done={int(boot)} level_rose={int(level)}"
            )
        self.started = True

    # --- FIFO and stream -------------------------------------------------------------
    async def _drain(self) -> bool:
        """Pop FIFO_RDATA until LEVEL reads 0 (bounded rounds)."""
        for _ in range(DRAIN_ROUNDS):
            lvl = (await self._rd(ESRC_FIFO_STATUS)) & M_LEVEL
            if lvl == 0:
                return True
            for _ in range(lvl):
                await self._rd(ESRC_FIFO_RDATA)
        return False

    async def _count_stream(self, n: int, bound: int, box: list[int]) -> None:
        """Count high clocks of esrc_compress_vld_o up to ``n``; box gets the clocks and the count."""
        dut = cocotb.top
        seen = 0
        for clk in range(1, bound + 1):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.esrc_compress_vld_o):
                seen += 1
                if seen >= n:
                    box += [clk, seen]
                    return

    async def _measure_t_ref(self) -> int | None:
        """Clocks from the end of a drain to the 24th stream strobe, popping meanwhile."""
        await self._drain()
        bound = (
            self._clocks(STREAM_CAP_STROBES)
            if self.stream_clean is None
            else LATENCY_FACTOR * self.stream_clean
        )
        box: list[int] = []
        task = cocotb.start_soon(self._count_stream(STREAM_STROBES, bound, box))
        while not task.done():
            lvl = (await self._rd(ESRC_FIFO_STATUS)) & M_LEVEL
            for _ in range(lvl):
                await self._rd(ESRC_FIFO_RDATA)
        await task
        if not box:
            self._ctrl(
                "PF-STREAM", False, strobes_lt=STREAM_STROBES, reason="timeout:stream", bound=bound
            )
            return None
        t_ref, self.t_ref_strobes = box
        self._ctrl("PF-STREAM", True, strobes=self.t_ref_strobes, t_ref=t_ref)
        if self.stream_clean is None:
            self.stream_clean = t_ref
        self.logger.info("INFO-T-REF t_ref=%d clk_i (24 stream strobes) bound=%d", t_ref, bound)
        return t_ref

    async def _hold(self, hold: int) -> tuple[int, int]:
        """Poll LEVEL back to back for ``hold`` clocks. Returns (level_max, stream high clocks)."""
        assert self.vld is not None
        m = self.vld.mark()
        t0 = self._now()
        level_max = 0
        while self._now() - t0 < hold:
            level_max = max(level_max, (await self._rd(ESRC_FIFO_STATUS)) & M_LEVEL)
        return level_max, self.vld.high_clocks_since(m)

    # --- noise schedule ----------------------------------------------------------------
    async def _schedule(
        self, segs: list[tuple[list, int]], win: int, done: list[int] | None = None
    ) -> None:
        """Drive each segment for its words; then ``balanced`` from the next strobe.

        ``done[0]`` counts the segments that have ended.
        """
        for pats, words in segs:
            self.noise.set_lanes(pats)
            await self.noise.wait_words(words, self._word_bound(words, win))
            if done is not None:
                done[0] += 1
        self.noise.set_lanes(list(self.plan.balanced))

    def _burst_segs(self, windows: int, win: int, tail_words: int = 0) -> list[tuple[list, int]]:
        segs = [(STUCK0, windows * win)] + [(word, 1) for word in BREAK]
        if tail_words:
            segs.append((list(self.plan.balanced), tail_words))
        return segs

    async def _to_clean(self) -> None:
        """The break words, then balanced. With no strobe a break word is skipped."""
        bound = self._clocks(2)
        for word in BREAK:
            self.noise.set_lanes(word)
            m = self.noise.mark()
            t0 = self._now()
            while self.noise.words_since(m) < 1 and self._now() - t0 <= bound:
                await RisingEdge(cocotb.top.clk_i)
            if self.noise.words_since(m) < 1:
                self.chk.info("PF-BREAK", strobes=0, bound=bound)
        self.noise.set_lanes(list(self.plan.balanced))

    async def _fail_totals(self) -> int:
        """Sum of the five per-test failure counters (``*_TOTAL_FAILS``)."""
        total = 0
        for addr in TOTAL_ADDRS:
            total += await self._rd(addr)
        return total

    async def _ensure_clean(self, thr: int, win: int, leg: str) -> None:
        """Restart the ESRC if the previous leg left ALERT, PF or ANY_FAIL_COUNT set.

        A failing leg then cannot change the start state of the next leg. Raises
        ``TrialTimeout`` from the start sequence.
        """
        a, f, cnt = await self._poll_triple()
        if a or f or cnt:
            self.chk.info("PF-LEG-RESTART", thr=thr, leg=leg, alert=int(a), pf=int(f), any_fail=cnt)
            close_graded_window(self.logger)
            await self._start_seq(thr, win)
            await self._drain()
            open_graded_window(TEST, self.logger)

    async def _poll_triple(self) -> tuple[int, int, int]:
        sm = await self._rd(ESRC_MAIN_SM_STATUS)
        st = await self._rd(ESRC_INTR_STATUS)
        cnt = await self._rd(ESRC_ALERT_SUMMARY_FAIL_COUNTS)
        return (sm & M_ALERT) != 0, (st & M_PF) != 0, cnt & M_ANY

    async def _poll_rec(self, recs: list, poll_word) -> tuple[bool, bool, int]:
        """``_poll_triple`` that keeps one record per poll in ``recs``.

        A record is (word at the issue of the MAIN_SM_STATUS read, word at its
        completion, ALERT, BOOT_PHASE_DONE, word at the issue of the
        ANY_FAIL_COUNT read, ANY_FAIL_COUNT).
        """
        i_sm = poll_word()
        sm = await self._rd(ESRC_MAIN_SM_STATUS)
        d_sm = poll_word()
        st = await self._rd(ESRC_INTR_STATUS)
        i_cnt = poll_word()
        cnt = (await self._rd(ESRC_ALERT_SUMMARY_FAIL_COUNTS)) & M_ANY
        a = (sm & M_ALERT) != 0
        recs.append((i_sm, d_sm, int(a), int((sm & M_BOOT) != 0), i_cnt, cnt))
        return a, (st & M_PF) != 0, cnt

    async def _burst_and_settle(self, segs, win: int, splits: tuple[int, ...] = ()) -> dict:
        """Run ``segs`` while polling, then poll for LAT_WINDOWS windows of words.

        The last segment ends with the break words, the last failing words. The
        window that holds them ends at most W words later, and the next window
        holds clean noise only, so ANY_FAIL_COUNT clears at the latest at the wrap
        2W words after the last segment (``ALERT_SUMMARY_FAIL_COUNTS``: it clears
        after an accepted passing window). ``zero``: a read of ANY_FAIL_COUNT reads
        0, and no read issued more than CLEAR_WINDOWS x W words after the last
        segment reads a non-zero count. The word count is taken at the issue of the
        read, so the read latency is outside the bound. ALERT and PF are polled to
        LAT_WINDOWS windows of words after the last segment, the alert bound of the
        trip legs. With ``splits`` the peak of ANY_FAIL_COUNT is kept apart per
        burst: burst i + 1 holds the polls from the end of segment ``splits[i - 1]``
        to the end of segment ``splits[i]``, and the last burst the polls after the
        last split. The FCOV sampler gets the same bound (``set_esrc_af_clear_bound``).
        """
        self.noise.byte_check(True)
        c0, mm0 = self.noise.byte_control()
        done = [0]
        task = cocotb.start_soon(self._schedule(segs, win, done))
        alert = pf = 0
        peak = 0
        peaks = [0] * (len(splits) + 1)
        polls = 0

        def track(a: bool, f: bool, cnt: int) -> None:
            nonlocal alert, pf, peak, polls
            alert |= a
            pf |= f
            peak = max(peak, cnt)
            k = sum(done[0] >= sp for sp in splits)
            peaks[k] = max(peaks[k], cnt)
            polls += 1

        while not task.done():
            track(*(await self._poll_triple()))
        timeout = None
        try:
            await task
        except EsrcStrobeTimeout as exc:
            timeout = f"timeout:strobes bound={exc.bound}"
        bound = CLEAR_WINDOWS * win
        look = LAT_WINDOWS * win
        look_bound = self._word_bound(look, win)
        m = self.noise.mark()
        set_esrc_af_clear_bound(bound, self.logger)
        t0 = self._now()
        after = None
        zero_word = None
        nonzero_word = None
        while timeout is None and self._now() - t0 <= look_bound:
            sm = await self._rd(ESRC_MAIN_SM_STATUS)
            st = await self._rd(ESRC_INTR_STATUS)
            issued = self.noise.words_since(m)
            cnt = (await self._rd(ESRC_ALERT_SUMMARY_FAIL_COUNTS)) & M_ANY
            track((sm & M_ALERT) != 0, (st & M_PF) != 0, cnt)
            if cnt == 0 and zero_word is None:
                zero_word = issued
            if cnt != 0:
                nonzero_word = issued
            if after is None and issued > bound:
                after = cnt
            if self.noise.words_since(m) >= look:
                break
        set_esrc_af_clear_bound(0, self.logger)
        watch = self.noise.words_since(m)
        if timeout is None and watch < look:
            timeout = f"timeout:strobes bound={look_bound}"
        c1, mm1 = self.noise.byte_control()
        self.noise.byte_check(False)
        self._ctrl("NOISE-BYTES", mm1 == mm0 and c1 > c0, compared=c1 - c0, mismatched=mm1 - mm0)
        return {
            "alert": int(alert),
            "pf": int(pf),
            "peak": peak,
            "peaks": peaks if splits else None,
            "watch_words": watch,
            "after": after,
            "zero": (
                timeout is None
                and after == 0
                and zero_word is not None
                and (nonzero_word is None or nonzero_word <= bound)
            ),
            "zero_word": zero_word,
            "nonzero_word": nonzero_word,
            "polls": polls,
            "bound": bound,
            "timeout": timeout,
        }

    async def _exact_burst(
        self, win: int, target: int, trip: bool, extra_fail: bool = False
    ) -> dict:
        """Exactly ``target`` failing windows, then clean noise (module docstring).

        With ``extra_fail`` the stuck noise also fills window ``target`` + 1 up to
        W/8 words before its end, so that window fails too. Polls ALERT, PF and
        ANY_FAIL_COUNT at least until the end of the clean window that follows the
        last failing window plus the margin: word o + 2W + W/8, or o + 3W + W/8
        with ``extra_fail``. With ``trip`` the polls go on until ALERT
        reads 1, at most o + LAT_WINDOWS x W words. Without ``trip`` the polls go
        on to word o + LAT_WINDOWS x W, the alert bound of the trip legs, so a
        late alert inside that bound fails the leg. Every poll from word o on is
        kept in ``recs`` (``_poll_rec``) for the trip-table grades.
        """
        res: dict = {"reason": None, "peak": 0, "alert_any": 0, "pf_any": 0, "recs": []}
        self.noise.byte_check(True)
        c0, mm0 = self.noise.byte_control()
        a0, f0, cnt0 = await self._poll_triple()
        res.update(alert_before=int(a0), pf_before=int(f0), count_before=cnt0)
        self.noise.set_lanes(STUCK0)
        m = self.noise.mark()

        def poll_word() -> int:
            return self.noise.words_since(m)

        def track(a: bool, f: bool, cnt: int) -> None:
            res["alert_any"] |= int(a)
            res["pf_any"] |= int(f)
            res["peak"] = max(res["peak"], cnt)

        track(a0, f0, cnt0)
        o_prev = 0
        issue_prev = 0
        o = None
        if cnt0 != 0:
            res["reason"] = "count_not_zero_before"
        else:
            bound = self._word_bound(target * win, win)
            t0 = self._now()
            while self._now() - t0 <= bound:
                issue = poll_word()
                cnt = (await self._rd(ESRC_ALERT_SUMMARY_FAIL_COUNTS)) & M_ANY
                w = poll_word()
                track(False, False, cnt)
                if cnt >= target - 1:
                    o = w
                    break
                o_prev = w
                issue_prev = issue
            if o is None:
                res["reason"] = f"timeout:count_{target - 1}"
                res["bound"] = bound
        if o is not None:
            # n - 1 failing windows need more than (n - 2) x W stuck words (module
            # docstring), so a read of n - 1 at or before that word is an early count.
            early_max = (target - 2) * win
            # Failing window n - 1 ends at or before word (n - 1) x W + REPETITION_LIMIT
            # (module docstring), so a read issued more than one word after it that
            # still reads below n - 1 is a late count.
            late_max = (target - 1) * win + CLEAN_REPETITION_LIMIT + 1
            res.update(
                wrap_obs=[o_prev, o],
                expect_wrap_word_gt=early_max,
                last_below_issue=issue_prev,
                expect_last_below_issue_max=late_max,
            )
            if o <= early_max:
                res["reason"] = f"early:count_{target - 1}"
            elif issue_prev > late_max:
                res["reason"] = f"late:count_{target - 1}"
            span = (2 if extra_fail else 1) * win
            stop = o + span - win // TAIL_DIV
            bound = self._word_bound(span, win)
            t0 = self._now()
            while poll_word() < stop and self._now() - t0 <= bound:
                track(*(await self._poll_rec(res["recs"], poll_word)))
            if poll_word() < stop and res["reason"] is None:
                res["reason"] = f"timeout:strobes bound={bound}"
        await self._to_clean()
        switch = poll_word()
        if o is not None and res["reason"] is None:
            end = o + (3 if extra_fail else 2) * win + win // TAIL_DIV
            last = o + LAT_WINDOWS * win
            need = end if trip else last
            bound = self._word_bound(LAT_WINDOWS * win, win)
            t0 = self._now()
            while self._now() - t0 <= bound:
                a, f, cnt = await self._poll_rec(res["recs"], poll_word)
                w = poll_word()
                track(a, f, cnt)
                if cnt >= target and "totals_at_n" not in res:
                    res["totals_at_n"] = await self._fail_totals()
                    res["count_at_n"] = cnt
                if a and "alert_word" not in res:
                    res.update(alert_word=w, alert_count=cnt)
                if trip and w >= end and res["alert_any"]:
                    break
                if w >= last:
                    break
            res["watch_words"] = poll_word() - o
            if poll_word() < need:
                res["reason"] = f"timeout:strobes bound={bound}"
            elif trip and not res["alert_any"]:
                res["reason"] = "timeout:alert"
                res["bound_words"] = last - o
        a, f, cnt = await self._poll_triple()
        track(a, f, cnt)
        if "totals_at_n" in res:
            # Health-test failures that the DUT recorded after the wrap that ends
            # window n: 0 when the windows after window n hold clean noise only.
            res["test_fails_after_window_n"] = await self._fail_totals() - res["totals_at_n"]
        res.update(
            o=o,
            alert_final=int(a),
            pf_final=int(f),
            count_final=cnt,
            final_word=poll_word(),
            clean_words=poll_word() - switch,
        )
        c1, mm1 = self.noise.byte_control()
        self.noise.byte_check(False)
        self._ctrl("NOISE-BYTES", mm1 == mm0 and c1 > c0, compared=c1 - c0, mismatched=mm1 - mm0)
        return res

    async def _trip(self, thr: int, win: int, t1_fail: bool) -> dict:
        """An exact burst of T failing windows; grades TRIP-COUNT, TRIP-LATENCY and TRIP-HOLD.

        With ``t1_fail`` window T + 1 fails too, so ANY_FAIL_COUNT peaks at T + 1.
        """
        self.trip_graded = True
        r = await self._exact_burst(win, thr, trip=True, extra_fail=t1_fail)
        peak_exp = thr + int(t1_fail)
        reason = {"reason": r["reason"]} if r["reason"] else {}
        self._ctrl(
            "PF-TRIP-COUNT",
            r["alert_before"] == 0
            and r["pf_before"] == 0
            and r["count_before"] == 0
            and self.thr_rb == thr,
            thr=thr,
            thr_readback=self.thr_rb,
            alert_before=r["alert_before"],
            pf_before=r["pf_before"],
            count_before=r["count_before"],
        )
        # The cells of the trip are released only when the peak is the count of the
        # failing windows (architecture.adoc, "Persistent Failure and AlertHang");
        # the check itself grades the trip, and CHK-PF-TRIP-HOLD grades the peak.
        exact = r["peak"] == peak_exp
        if not exact:
            self.chk.info(
                "PF-TRIP-COUNT-HOLD",
                thr=thr,
                any_fail_peak=r["peak"],
                expect_any_fail_peak=peak_exp,
                released=0,
            )
        await self._grade(
            "PF-TRIP-COUNT",
            r["reason"] is None and r["peak"] >= thr and r["alert_any"] and r["pf_final"],
            ESRC_PA_TRIP_COUNT if exact else 0,
            **reason,
            thr=thr,
            win=win,
            failing_windows=peak_exp,
            any_fail_peak=r["peak"],
            expect_any_fail_peak_min=thr,
            alert=r["alert_any"],
            pf=r["pf_final"],
            wrap_obs=r.get("wrap_obs"),
            expect_wrap_word_gt=r.get("expect_wrap_word_gt"),
            last_below_issue=r.get("last_below_issue"),
            expect_last_below_issue_max=r.get("expect_last_below_issue_max"),
            alert_bound_windows=LAT_WINDOWS,
        )
        o = r["o"]
        rel_final = None if o is None else r["final_word"] - (o + win)
        hold_min = win + win // TAIL_DIV
        # Graded at the end of the trip (_flush_trip_hold): the values are taken
        # here, before the halt and exit legs, which this check does not grade.
        self.trip_hold = {
            "ctrl": r["clean_words"] >= hold_min,
            "ctrl_fields": {
                "thr": thr,
                "clean_words": r["clean_words"],
                "expect_clean_words_min": hold_min,
            },
            "cond": r["reason"] is None
            and r["alert_final"]
            and r["pf_final"]
            and r["peak"] == peak_exp,
            "fields": {
                **reason,
                "thr": thr,
                "win": win,
                "t1_fail": int(t1_fail),
                "read_word_after_window_t": rel_final,
                "alert_after_clean": r["alert_final"],
                "pf_after_clean": r["pf_final"],
                "any_fail_peak": r["peak"],
                "expect_any_fail_peak": peak_exp,
                "any_fail_final": r["count_final"],
                "test_fails_after_window_t": r.get("test_fails_after_window_n"),
            },
        }
        await self._grade_trip_latency(r, thr, win, t1_fail)
        sm = await self._rd(ESRC_MAIN_SM_STATUS)
        self.chk.info(
            "PF-BOOT-DONE-TRIP",
            thr=thr,
            alert=int(bool(sm & M_ALERT)),
            boot_phase_done=int(bool(sm & M_BOOT)),
            word=f"0x{sm:08x}",
            **reason,
        )
        return {
            "alert": int(r["reason"] is None and bool(r["alert_any"])),
            "alert_after": r["alert_final"],
            "pf": r["pf_final"],
            "bound": r.get("bound", r.get("bound_words")),
            **reason,
        }

    @staticmethod
    def _split_fields(r: dict, sp: dict) -> dict:
        """The window T + 1 bounds and the polls on each side of its end."""
        return {
            "wrap_obs": r.get("wrap_obs"),
            "last_below_issue": r.get("last_below_issue"),
            "window_t1_end_min": sp["pre"] + 1,
            "window_t1_end_max": sp["post"] - TRIP_SLACK_WORDS,
            "polls_window_t1": len(sp["in_t1"]),
            "polls_after": len(sp["after"]),
            "alert_polls_before": [rec[1] for rec in sp["before"] if rec[2]],
            "noalert_polls_after": [rec[0] for rec in sp["after"] if not rec[2]],
        }

    async def _grade_trip_latency(self, r: dict, thr: int, win: int, t1_fail: bool) -> None:
        """CHK-PF-TRIP-LATENCY: with BOOT_PHASE_DONE 1, the trip comes at the end of window T + 1.

        Golden: architecture.adoc, "Persistent Failure and AlertHang" and its
        table (BootPhaseDone row): the state machine sees the count first at the
        end of window T + 1, whether that window fails or passes, and output
        continues during window T + 1. ALERT reads 0 at every poll that completes
        before that window can end, and 1 at every poll issued after it must have
        ended (``window_t1_split``). Control: BOOT_PHASE_DONE reads 1 at the polls
        before the end, at least one poll falls in window T + 1 after the end of
        window T, at least one poll comes after the end of window T + 1, and the
        peak of ANY_FAIL_COUNT is T + ``t1_fail``: window T + 1 failed exactly
        when ``t1_fail`` is 1, so the graded row is the row that ran.
        """
        o = r.get("o")
        if r.get("reason") or o is None:
            self._fail("PF-TRIP-LATENCY", thr=thr, reason=r.get("reason") or "no:window_t")
            return
        sp = window_t1_split(r["recs"], r["last_below_issue"], o, win)
        f = self._split_fields(r, sp)
        boot = all(rec[3] for rec in sp["before"])
        peak_exp = thr + int(t1_fail)
        self._ctrl(
            "PF-TRIP-LATENCY",
            boot and f["polls_window_t1"] > 0 and f["polls_after"] > 0 and r["peak"] == peak_exp,
            thr=thr,
            t1_fail=int(t1_fail),
            boot_done_before=int(boot),
            polls_window_t1=f["polls_window_t1"],
            polls_after=f["polls_after"],
            any_fail_peak=r["peak"],
            expect_any_fail_peak=peak_exp,
        )
        await self._grade(
            "PF-TRIP-LATENCY",
            not f["alert_polls_before"] and not f["noalert_polls_after"],
            0,
            thr=thr,
            win=win,
            t1_fail=int(t1_fail),
            pic16=self._pic16(),
            **f,
        )

    async def _boot_leg(self, thr: int, win: int, row: str) -> None:
        """One boot-phase row of the trip table: T failing boot windows, then window T + 1.

        A start sequence, then MODULE_ENABLE 0 with stuck0 on every lane until
        ANY_FAIL_COUNT rises (a failing window ends), then MODULE_ENABLE 1 at once:
        the boot health-test phase starts with stuck noise, and the first window
        after the enable holds stuck words only. Then the exact burst of T failing
        windows (module docstring); with ``row`` = ``trip`` window T + 1 fails too.
        Graded by CHK-PF-BOOT-TRIP or CHK-PF-BOOT-NOTRIP.
        """
        name = "PF-BOOT-TRIP" if row == "trip" else "PF-BOOT-NOTRIP"
        close_graded_window(self.logger)
        try:
            await self._start_seq(thr, win)
            await self._drain()
        except TrialTimeout as exc:
            self._fail(name, thr=thr, reason=f"timeout:{exc.what}", bound=exc.bound)
            return
        await self._wr(ESRC_CTRL, CTRL_OFF)
        self.noise.set_lanes(STUCK0)
        c0 = (await self._rd(ESRC_ALERT_SUMMARY_FAIL_COUNTS)) & M_ANY
        bound = self._word_bound(3 * win, win)
        t0 = self._now()
        synced = False
        while self._now() - t0 <= bound:
            if (await self._rd(ESRC_ALERT_SUMMARY_FAIL_COUNTS)) & M_ANY > c0:
                synced = True
                break
        await self._wr(ESRC_CTRL, CTRL_ON)
        sm0 = await self._rd(ESRC_MAIN_SM_STATUS)
        trip = row == "trip"
        r = await self._exact_burst(win, thr, trip=trip, extra_fail=trip)
        o = r.get("o")
        if not synced or r.get("reason") or o is None:
            reason = "timeout:sync" if not synced else (r.get("reason") or "no:window_t")
            self._fail(name, thr=thr, row=row, reason=reason, bound=bound)
            return
        sp = window_t1_split(r["recs"], r["last_below_issue"], o, win)
        f = self._split_fields(r, sp)
        boot_before = [rec[1] for rec in sp["before"] if rec[3]]
        peak_exp = thr + int(trip)
        self._ctrl(
            name,
            not sm0 & M_BOOT
            and not boot_before
            and f["polls_window_t1"] > 0
            and f["polls_after"] > 0
            and r["peak"] == peak_exp
            and self.thr_rb == thr,
            thr=thr,
            thr_readback=self.thr_rb,
            boot_done_at_enable=int(bool(sm0 & M_BOOT)),
            boot_done_polls_before=boot_before,
            polls_window_t1=f["polls_window_t1"],
            polls_after=f["polls_after"],
            any_fail_peak=r["peak"],
            expect_any_fail_peak=peak_exp,
        )
        last = r["recs"][-1] if r["recs"] else None
        if trip:
            await self._grade(
                name,
                not f["alert_polls_before"] and not f["noalert_polls_after"],
                0,
                thr=thr,
                win=win,
                **f,
            )
            self.chk.info(
                "PF-BOOT-TRIP-STATE",
                thr=thr,
                boot_done_last=None if last is None else last[3],
                any_fail_final=r.get("count_final"),
            )
            return
        alerts = [rec[1] for rec in r["recs"] if rec[2]]
        count_after = [rec[5] for rec in sp["after_cnt"] if rec[5] != 0]
        boot_last = None if last is None else last[3]
        await self._grade(
            name,
            not alerts
            and not r["pf_any"]
            and not count_after
            and bool(sp["after_cnt"])
            and boot_last == 1,
            0,
            thr=thr,
            win=win,
            alert_polls=alerts,
            pf=r["pf_any"],
            nonzero_count_after=count_after,
            count_polls_after=len(sp["after_cnt"]),
            boot_done_last=boot_last,
            expect_boot_done_last=1,
            watch_words=r.get("watch_words"),
            **f,
        )

    def _not_graded(self, name: str) -> bool:
        """In shard 3, log an ungraded check as INFO-BLOCKED and return True."""
        if name not in self.ungraded:
            return False
        self.chk.blocked(
            name, "shard 3 does not grade it; shard 1 and the entry without +sep_shard grade it"
        )
        return True

    def _flush_trip_hold(self) -> None:
        """Grade the CHK-PF-TRIP-HOLD values that the last trip took."""
        th = self.trip_hold
        self.trip_hold = None
        if th is None:
            return
        if self._not_graded("PF-TRIP-HOLD"):
            return
        self.chk.ctrl("PF-TRIP-HOLD", th["ctrl"], **th["ctrl_fields"])
        self.chk.ok("PF-TRIP-HOLD", th["cond"], **th["fields"])
        if not th["cond"]:
            close_graded_window(self.logger)

    # --- legs --------------------------------------------------------------------------
    async def _reset_value_leg(self) -> None:
        close_graded_window(self.logger)
        await self._trng_reset()
        await self._wr(ESRC_ALERT_THRESHOLD, ENTROPY_SOURCE.value("ALERT_THRESHOLD", THRESHOLD=7))
        before = await self._rd(ESRC_ALERT_THRESHOLD)
        self._ctrl("PF-RESET", before & THR_FIELDS == 7, before=f"0x{before & THR_FIELDS:x}")
        try:
            await self._trng_reset()
        except TrialTimeout as exc:
            self._fail("PF-RESET", reason=f"timeout:{exc.what}", bound=exc.bound)
            return
        # The graded window opens after the reset: the stored 7 of the control write
        # is never sampled; the stored-value sample and this read see the reset value.
        open_graded_window(TEST, self.logger)
        after = await self._rd(ESRC_ALERT_THRESHOLD)
        close_graded_window(self.logger)
        await self._grade(
            "PF-RESET",
            after & THR_FIELDS == THR_RESET,
            ESRC_PA_RESET,
            alert_threshold=f"0x{after & THR_FIELDS:x}",
            expect=f"0x{THR_RESET:x}",
            rsvd=f"0x{after & ~THR_FIELDS & 0xFFFF_FFFF:x}",
            ctrl_before=f"0x{before & THR_FIELDS:x}",
        )

    async def _block_trip(self, thr: int) -> None:
        """Trips first, then the no-trip and consecutive legs.

        The trips are the controls of CHK-PF-NOTRIP and CHK-PF-CONSEC, so each of
        those controls is logged before its check is graded, and a check releases
        its cells only after its control is seen (``_grade``).
        """
        plan = self.plan
        win = plan.window[thr]
        blk = _Block(thr, win)
        try:
            await self._start_seq(thr, win)
        except TrialTimeout as exc:
            blk.start_timeout = f"timeout:{exc.what} bound={exc.bound}"
            self.block_trips[thr] = [0]
            for name in ("PF-TRIP-COUNT", "PF-TRIP-HOLD"):
                self._fail(name, thr=thr, reason=blk.start_timeout)
            await self._deny_legs(blk)
            return
        blk.t_ref = await self._measure_t_ref()
        hold = blk.t_ref

        alerts: list[int] = []
        first = True
        for kind, t1_fail in zip(plan.trips[thr], plan.t1_fail[thr]):
            try:
                if first:
                    await self._ensure_clean(thr, win, "trip")
                    close_graded_window(self.logger)
                else:
                    await self._start_seq(thr, win)
                    await self._drain()
            except TrialTimeout as exc:
                close_graded_window(self.logger)
                self.trip_graded = False
                res = self._trip_start_timeout(thr, kind, exc)
                alerts.append(res["alert"])
                first = False
                continue
            self.trip_graded = False
            try:
                if kind == "E":
                    res = await self._trip_e(thr, win, hold, t1_fail)
                else:
                    res = await self._trip_r(thr, win, t1_fail)
            except TrialTimeout as exc:
                close_graded_window(self.logger)
                res = self._trip_start_timeout(thr, kind, exc)
            self._flush_trip_hold()
            alerts.append(res["alert"])
            first = False
        blk.trip_alert = alerts
        self.block_trips[thr] = alerts
        if thr == plan.boot_thr:
            for row in plan.boot_rows:
                await self._boot_leg(thr, win, row)

        # The trips leave the module halted, or at the reset configuration after a
        # TRNG reset: the start sequence for T and W runs again before the legs
        # that must not trip.
        try:
            await self._start_seq(thr, win)
            await self._drain()
        except TrialTimeout as exc:
            blk.start_timeout = f"timeout:{exc.what} bound={exc.bound}"
        await self._deny_legs(blk)

    async def _deny_legs(self, blk: _Block) -> None:
        """No-trip leg (not in shard 3) and consecutive leg, each control before its grade."""
        thr, win = blk.thr, blk.win
        if self.run_notrip:
            if not blk.start_timeout:
                open_graded_window(TEST, self.logger)
                blk.notrip_thr = self.thr_rb
                blk.notrip = await self._exact_burst(win, thr - 1, trip=False)
                close_graded_window(self.logger)
            self._ctrl_notrip(blk)
            await self._grade_notrip(blk)
        if not blk.start_timeout:
            n = thr - 2
            g = self.plan.gap[thr]
            gap_burst = self._burst_segs(n, win, tail_words=g * win - len(BREAK))
            segs: list[tuple[list, int]] = []
            splits = []
            for _ in range(consec_bursts(thr) - 1):
                segs += gap_burst
                splits.append(len(segs))
            segs += self._burst_segs(n, win)
            open_graded_window(TEST, self.logger)
            try:
                await self._ensure_clean(thr, win, "consec")
                blk.consec_thr = self.thr_rb
                blk.consec = await self._burst_and_settle(segs, win, splits=tuple(splits))
            except TrialTimeout as exc:
                blk.consec = {"timeout": f"timeout:{exc.what} bound={exc.bound}"}
            close_graded_window(self.logger)
        self._ctrl_consec(blk)
        await self._grade_consec(blk)

    def _trip_start_timeout(self, thr: int, kind: str, exc: TrialTimeout) -> dict:
        """A trip whose set-up or wait timed out: its exit check fails with the reason."""
        reason = f"timeout:{exc.what}"
        close_graded_window(self.logger)
        if not self.trip_graded:
            for name in ("PF-TRIP-COUNT", "PF-TRIP-HOLD"):
                self.chk.ok(name, False, thr=thr, reason=reason, bound=exc.bound)
        if kind == "E":
            self.chk.ok("PF-HALT", False, thr=thr, reason=reason, bound=exc.bound)
        self.chk.ok(
            "PF-RECOVER",
            False,
            thr=thr,
            exit="enable_cycle" if kind == "E" else "trng_reset",
            reason=reason,
            bound=exc.bound,
        )
        return {"alert": 0, "bound": exc.bound, "reason": reason}

    async def _trip_e(self, thr: int, win: int, hold: int | None, t1_fail: bool) -> dict:
        """Trip ended by a MODULE_ENABLE cycle; grades HALT and RECOVER (enable_cycle)."""
        open_graded_window(TEST, self.logger)
        res = await self._trip(thr, win, t1_fail)
        if res["alert"]:
            await self._grade_pic16(thr, res["pf"])
        if not res["alert"]:
            close_graded_window(self.logger)
            self.chk.ok("PF-HALT", False, thr=thr, reason="timeout:alert", bound=res["bound"])
            self.chk.ok(
                "PF-RECOVER",
                False,
                thr=thr,
                exit="enable_cycle",
                reason="timeout:alert",
                bound=res["bound"],
            )
            return res
        # Halt leg: BUSY to 0 (popping meanwhile), drain, hold H.
        busy_clear = False
        if hold is not None:
            bound = self._latency_bound()
            t0 = self._now()
            while self._now() - t0 <= bound:
                if (await self._rd(ESRC_SHA256_STATUS)) & M_BUSY == 0:
                    busy_clear = True
                    break
                lvl = (await self._rd(ESRC_FIFO_STATUS)) & M_LEVEL
                for _ in range(lvl):
                    await self._rd(ESRC_FIFO_RDATA)
        drained = await self._drain()
        if hold is None or not busy_clear or not drained:
            self._fail(
                "PF-HALT",
                thr=thr,
                sha_busy_clear=int(busy_clear),
                drained=int(drained),
                reason="timeout:busy_or_drain" if hold is not None else "no_t_ref",
            )
            level_max, vld = None, None
        else:
            level_max, vld = await self._hold(hold)
            await self._grade(
                "PF-HALT",
                level_max == 0 and vld == 0,
                ESRC_PA_HALT,
                thr=thr,
                sha_busy_clear=1,
                level_max=level_max,
                stream_vld=vld,
                hold_clk=hold,
                ctrl_stream_vld=self.t_ref_strobes,
            )
        # Clear leg: W1C of ALERT and PERSISTENT_FAILURE, hold H, enable cycle.
        sm_before = await self._rd(ESRC_MAIN_SM_STATUS)
        st_before = await self._rd(ESRC_INTR_STATUS)
        bits_before = (sm_before & M_ALERT != 0) and (st_before & M_PF != 0)
        self._ctrl(
            "PF-RECOVER",
            bits_before,
            exit="enable_cycle",
            alert_before=int(sm_before & M_ALERT != 0),
            pf_before=int(st_before & M_PF != 0),
        )
        await self._wr(ESRC_MAIN_SM_STATUS, M_ALERT)
        await self._wr(ESRC_INTR_STATUS, M_PF)
        alert_c = (await self._rd(ESRC_MAIN_SM_STATUS)) & M_ALERT != 0
        pf_c = (await self._rd(ESRC_INTR_STATUS)) & M_PF != 0
        if hold is not None:
            lvl_w1c, vld_w1c = await self._hold(hold)
        else:
            lvl_w1c, vld_w1c = None, None
        await self._wr(ESRC_CTRL, CTRL_OFF)
        await self._wr(ESRC_CTRL, CTRL_ON)
        boot, level = await self._boot_and_level(win, "enable_cycle")
        close_graded_window(self.logger)
        halted = lvl_w1c == 0 and vld_w1c == 0
        await self._grade(
            "PF-RECOVER",
            (not alert_c) and (not pf_c) and halted and boot and level,
            ESRC_PA_RECOVER_E,
            thr=thr,
            exit="enable_cycle",
            after_w1c_alert=int(alert_c),
            after_w1c_pf=int(pf_c),
            after_w1c_level=lvl_w1c,
            after_w1c_stream_vld=vld_w1c,
            boot_done=int(boot),
            level_rises=int(level),
        )
        return res

    async def _trip_r(self, thr: int, win: int, t1_fail: bool) -> dict:
        """Trip ended by a TRNG reset; grades RECOVER (trng_reset)."""
        open_graded_window(TEST, self.logger)
        res = await self._trip(thr, win, t1_fail)
        if not res["alert"]:
            close_graded_window(self.logger)
            self.chk.ok(
                "PF-RECOVER",
                False,
                thr=thr,
                exit="trng_reset",
                reason="timeout:alert",
                bound=res["bound"],
            )
            return res
        self._ctrl(
            "PF-RECOVER",
            res["alert_after"] and res["pf"],
            exit="trng_reset",
            alert_before=res["alert_after"],
            pf_before=res["pf"],
        )
        # No CTRL write from here to the grade: MODULE_ENABLE keeps its reset value 1
        # (entropy_source.adoc:112), so only the reset can end AlertHang. The live
        # start writes the clean limits of the reset window and no CTRL.
        mark = await self._trng_reset()
        alert_r = (await self._rd(ESRC_MAIN_SM_STATUS)) & M_ALERT != 0
        pf_r = (await self._rd(ESRC_INTR_STATUS)) & M_PF != 0
        await SepEsrcCleanStart(
            self, self.noise, list(self.plan.balanced), window=RESET_WINDOW
        ).run_live(release_mark=mark)
        boot, level = await self._boot_and_level(RESET_WINDOW, "trng_reset")
        close_graded_window(self.logger)
        await self._grade(
            "PF-RECOVER",
            (not alert_r) and (not pf_r) and boot and level,
            ESRC_PA_RECOVER_R,
            thr=thr,
            exit="trng_reset",
            window=RESET_WINDOW,
            alert_after_reset=int(alert_r),
            pf_after_reset=int(pf_r),
            after_w1c_level="na",
            boot_done=int(boot),
            level_rises=int(level),
        )
        return res

    async def _block_disable(self) -> None:
        win = self.plan.window[0]
        try:
            await self._start_seq(0, win)
        except TrialTimeout as exc:
            self.disable_result = {"win": win, "reason": f"timeout:{exc.what} bound={exc.bound}"}
            await self._grade_disable()
            return
        # The burst, then clean noise until ANY_FAIL_COUNT reads 0 (two windows), all in
        # the graded window, so the count falls to 0 with the module enabled.
        open_graded_window(TEST, self.logger)
        r = await self._burst_and_settle(self._burst_segs(DISABLE_WINDOWS, win), win)
        close_graded_window(self.logger)
        pic = await self._disable_pic16()
        self.disable_result = {
            **pic,
            "alert": r["alert"],
            "pf": r["pf"],
            "peak": r["peak"],
            "polls": r["polls"],
            "win": win,
            "after": r["after"],
            "zero": r["zero"],
            "watch_words": r["watch_words"],
            **self._clear_fields(r, win),
        }
        if r["timeout"]:
            self.disable_result["reason"] = r["timeout"]
        await self._grade_disable()

    # --- grading -----------------------------------------------------------------------
    @staticmethod
    def _clear_fields(r: dict, win: int | None) -> dict:
        """The count-clear evidence of ``_burst_and_settle``, and its reason if it failed."""
        fields = {
            "zero_word": r.get("zero_word"),
            "last_nonzero_word": r.get("nonzero_word"),
            "expect_last_nonzero_word_max": CLEAR_WINDOWS * win if win else None,
        }
        if r.get("timeout") or r.get("zero", True):
            return fields
        fields["reason"] = "timeout:count_zero" if r.get("zero_word") is None else "late:count_zero"
        return fields

    async def _grade_notrip(self, blk: _Block) -> None:
        """CHK-PF-NOTRIP at the end of the no-trip leg (its control follows the trips)."""
        nt = blk.notrip or {}
        fields = {
            "thr": blk.thr,
            "win": blk.win,
            "failing_windows": blk.thr - 1,
            "alert": nt.get("alert_any"),
            "pf": nt.get("pf_any"),
            "any_fail_peak": nt.get("peak"),
            "expect_any_fail_peak": blk.thr - 1,
            "any_fail_after": nt.get("count_final"),
            "test_fails_after_window_n": nt.get("test_fails_after_window_n"),
            "wrap_obs": nt.get("wrap_obs"),
            "expect_wrap_word_gt": nt.get("expect_wrap_word_gt"),
            "last_below_issue": nt.get("last_below_issue"),
            "expect_last_below_issue_max": nt.get("expect_last_below_issue_max"),
            "watch_words": nt.get("watch_words"),
            "expect_watch_words_min": LAT_WINDOWS * blk.win,
        }
        if blk.start_timeout:
            fields["reason"] = blk.start_timeout
        elif nt.get("reason"):
            fields["reason"] = nt["reason"]
            if nt.get("bound") is not None:
                fields["bound"] = nt["bound"]
        if self._not_graded("PF-NOTRIP"):
            return
        await self._grade(
            "PF-NOTRIP",
            not blk.start_timeout
            and nt.get("reason") is None
            and nt.get("peak") == blk.thr - 1
            and nt.get("alert_any") == 0
            and nt.get("pf_any") == 0
            and nt.get("count_final") == 0,
            ESRC_PA_NOTRIP,
            **fields,
        )

    async def _grade_consec(self, blk: _Block) -> None:
        """CHK-PF-CONSEC at the end of the consecutive leg (its control follows the trips)."""
        cs = blk.consec or {}
        peaks = cs.get("peaks")
        fields = {
            "thr": blk.thr,
            "bursts": [blk.thr - 2] * consec_bursts(blk.thr),
            "gap": self.plan.gap[blk.thr],
            "alert": cs.get("alert"),
            "pf": cs.get("pf"),
            "any_fail_peaks": peaks,
            "expect_any_fail_peak_min": blk.thr - 2,
            "any_fail_after": cs.get("after"),
            "watch_words": cs.get("watch_words"),
            "expect_watch_words_min": LAT_WINDOWS * blk.win,
        }
        clear = self._clear_fields(cs, blk.win)
        fields.update({k: v for k, v in clear.items() if k != "reason"})
        if blk.start_timeout:
            fields["reason"] = blk.start_timeout
        elif cs.get("timeout"):
            fields["reason"] = cs["timeout"]
        elif "reason" in clear:
            fields["reason"] = clear["reason"]
        counted = peaks is not None and all(pk >= blk.thr - 2 for pk in peaks)
        if not fields.get("reason") and not counted:
            fields["reason"] = "burst_not_counted"
        await self._grade(
            "PF-CONSEC",
            cs.get("alert") == 0 and cs.get("pf") == 0 and cs.get("zero") and counted,
            ESRC_PA_CONSEC,
            **fields,
        )

    @staticmethod
    def _tripped(alerts: list[int] | None) -> bool:
        """Every trip of a block reached the alert."""
        return bool(alerts) and all(alerts)

    def _ctrl_notrip(self, blk: _Block) -> None:
        """Control of CHK-PF-NOTRIP: the trips of the block reach the alert."""
        tripped = self._tripped(blk.trip_alert)
        nt = blk.notrip or {}
        self._ctrl(
            "PF-NOTRIP",
            tripped and nt.get("peak", 0) > 0 and blk.notrip_thr == blk.thr,
            thr=blk.thr,
            thr_readback=blk.notrip_thr,
            ctrl_trip=int(tripped),
            any_fail_peak=nt.get("peak"),
        )

    def _ctrl_consec(self, blk: _Block) -> None:
        """Control of CHK-PF-CONSEC: the trips of the block reach the alert."""
        tripped = self._tripped(blk.trip_alert)
        # A start that timed out leaves no readback; CHK-PF-CONSEC fails on its reason.
        timed_out = bool(blk.start_timeout or (blk.consec or {}).get("timeout"))
        thr_ok = blk.consec_thr == blk.thr or (blk.consec_thr is None and timed_out)
        self._ctrl(
            "PF-CONSEC",
            tripped and thr_ok,
            thr=blk.thr,
            thr_readback=blk.consec_thr,
            ctrl_single_burst_alert=int(tripped),
        )

    async def _grade_disable(self) -> None:
        """CHK-PF-DISABLE at the end of the disable leg (its control follows the trips)."""
        self._ctrl_disable()
        d = self.disable_result or {}
        extra = {"reason": d["reason"]} if d.get("reason") else {}
        await self._grade(
            "PF-DISABLE",
            not d.get("reason")
            and d.get("alert") == 0
            and d.get("pf") == 0
            and d.get("peak", 0) > DISABLE_WINDOWS - 2
            and d.get("zero") is True
            and d.get("pic16") == 0
            and d.get("pic16_graded") == 1,
            ESRC_PA_DISABLE,
            **extra,
            thr=0,
            win=d.get("win"),
            failing_windows=DISABLE_WINDOWS,
            alert=d.get("alert"),
            pf=d.get("pf"),
            any_fail=d.get("peak"),
            any_fail_after=d.get("after"),
            zero_word=d.get("zero_word"),
            last_nonzero_word=d.get("last_nonzero_word"),
            expect_last_nonzero_word_max=d.get("expect_last_nonzero_word_max"),
            watch_words=d.get("watch_words"),
            expect_watch_words_min=LAT_WINDOWS * d["win"] if d.get("win") else None,
            pic16=d.get("pic16"),
            expect_pic16=0,
            pic16_graded=d.get("pic16_graded", 0),
        )

    def _ctrl_disable(self) -> None:
        """Control of CHK-PF-DISABLE: every trip of the blocks that ran before it reaches the alert."""
        before = sorted(self.block_trips)
        ctrl_ok = bool(before) and all(self._tripped(self.block_trips[t]) for t in before)
        self._ctrl("PF-DISABLE", ctrl_ok, ctrl_trip_thr=before, ctrl_trip_alert=int(ctrl_ok))

    # --- MAIN_SM_STATUS.ERR leg ------------------------------------------------------
    async def _sm_illegal_leg(self) -> None:
        """INFO-SM-ILLEGAL and INFO-SM-ILLEGAL-PF, after the ERR leg (VCS only).

        Logged, not graded: no .adoc or RDL lists the legal encodings of
        MAIN_SM_STATUS.STATE (entropy_source.rdl: "sparse-encoded"), so no
        specification makes the forced value an illegal state. The leaf forces the
        drawn encoding on the state flops (MAIN_SM_FLOPS) for ILLEGAL_HOLD_CLKS
        clocks, releases it, waits SM_ERR_WAIT_CLKS clocks and reads ERR once.
        ERR reads 0 before the force (the target legs end with a TRNG reset). The
        main state machine stays in its error state until a reset, so this leg is
        the last. The leg only logs: under Verilator (the state flop is not public
        to cocotb), with no handle, or with ERR not 0 before the force it logs
        INFO-SM-ILLEGAL-SKIP and ends.
        """
        if "verilator" in str(getattr(cocotb, "SIM_NAME", "") or "").lower():
            self.chk.info("SM-ILLEGAL-SKIP", reason="verilator: the main state flop is not public")
            return
        flops = [_handle(f"{MAIN_SM_PATH}.{f}") for f in MAIN_SM_FLOPS]
        if flops[0] is None:
            self.chk.info("SM-ILLEGAL-SKIP", reason=f"no handle:{MAIN_SM_PATH}.{MAIN_SM_FLOPS[0]}")
            return
        close_graded_window(self.logger)
        illegal = self.plan.illegal_state
        err0, w0 = await self._err_read()
        if err0 != 0:
            self.chk.info(
                "SM-ILLEGAL-SKIP", reason="ERR not 0 before the force", word=f"0x{w0:08x}"
            )
            return
        flops = [h for h in flops if h is not None]
        await RisingEdge(cocotb.top.clk_i)
        for h in flops:
            h.value = Force(illegal)
        await self._clocks_wait(ILLEGAL_HOLD_CLKS)
        for h in flops:
            h.value = Release()
        await self._clocks_wait(SM_ERR_WAIT_CLKS)
        err1, w1 = await self._err_read()
        pf1 = await self._pf_read()
        self.chk.info(
            "SM-ILLEGAL",
            state_forced=f"0x{illegal:03x}",
            flops_forced=len(flops),
            hold_clk=ILLEGAL_HOLD_CLKS,
            wait_clk=SM_ERR_WAIT_CLKS,
            err_before=err0,
            err=err1,
            word=f"0x{w1:08x}",
        )
        self.chk.info("SM-ILLEGAL-PF", state_forced=f"0x{illegal:03x}", pf=pf1)

    async def _intr_enable_all(self, **fields) -> None:
        """CTRL-SM-ERR-INTR-EN: write all ones to the defined INTR_ENABLE bits and read them back.

        The ERR legs grade INTR_STATUS.PERSISTENT_FAILURE with every interrupt
        enabled; a TRNG reset returns INTR_ENABLE to 0, so each leg writes it
        after its reset. The readback must equal the written mask
        (entropy_source.rdl INTR_ENABLE).
        """
        wr = INTR_ENABLE_ALL
        await self._wr(ESRC_INTR_ENABLE, wr)
        rb = (await self._rd(ESRC_INTR_ENABLE)) & INTR_ENABLE_ALL
        self._ctrl(
            "SM-ERR-INTR-EN",
            rb == INTR_ENABLE_ALL,
            **fields,
            wr=f"0x{wr:08x}",
            rb=f"0x{rb:08x}",
            expect_rb=f"0x{INTR_ENABLE_ALL:08x}",
        )

    async def _err_read(self) -> tuple[int, int]:
        """One MAIN_SM_STATUS read: (the ERR field, the whole word)."""
        word = await self._rd(ESRC_MAIN_SM_STATUS)
        return (word & M_ERR) >> ERR_BP, word

    async def _pf_read(self) -> int:
        """One INTR_STATUS read: the PERSISTENT_FAILURE field."""
        return int((await self._rd(ESRC_INTR_STATUS)) & M_PF != 0)

    def _sm_err_force(self, on: bool) -> None:
        cocotb.top.esrc_main_sm_err_inject_i.value = 1 if on else 0

    def _inject(self, on: bool, bit: int) -> None:
        dut = cocotb.top
        dut.esrc_cntr_inject_bit_i.value = bit
        dut.esrc_cntr_inject_i.value = 1 if on else 0

    async def _clocks_wait(self, n: int) -> None:
        for _ in range(n):
            await RisingEdge(cocotb.top.clk_i)

    async def _sm_err_leg(self) -> None:
        """CHK-SM-ERR (set, reset_clears, sticky), CHK-SM-ERR-W0, CHK-SM-ERR-W1C and the INFO
        writes, the last leg.

        Golden: entropy_source.rdl:650 (ERR, RW1C, reset 0x0: it latches a
        health-test counter integrity error; a reset of the block clears it) and
        architecture.adoc:167 (the full entropy-source reset clears it). The main
        state machine stays in its error state until the reset, so the ERR legs
        run last.
        """
        bit_a, bit_b = self.plan.inj_bits
        close_graded_window(self.logger)
        try:
            await self._trng_reset()
        except TrialTimeout as exc:
            for leg in ("set", "reset_clears"):
                self._fail("SM-ERR", leg=leg, reason=f"timeout:{exc.what}", bound=exc.bound)
            return
        # Leg set: ERR 0 and PERSISTENT_FAILURE 0 (the probes), the inject, a wait,
        # then one read of each. A poll would pair two reads after the inject and is
        # not used. The interrupt enables are written before the window opens, so
        # PIC source 16 follows each status bit (common rule "ESRC interrupt status").
        await self._intr_enable_all(leg="set", target="repcnt")
        open_graded_window(TEST, self.logger)
        err0, w0 = await self._err_read()
        pf0 = await self._pf_read()
        self._inject(True, bit_a)
        await self._clocks_wait(SM_ERR_WAIT_CLKS)
        err1, w1 = await self._err_read()
        pf1 = await self._pf_read()
        await self._grade(
            "SM-ERR",
            err0 == 0 and pf0 == 0 and err1 == 1 and pf1 == 1,
            ESRC_PA_SM_ERR,
            leg="set",
            target="repcnt",
            inj_bit=bit_a,
            err_before=err0,
            expect_err_before=0,
            pf_before=pf0,
            expect_pf_before=0,
            err=err1,
            expect_err=1,
            pf=pf1,
            expect_pf=1,
            wait_clk=SM_ERR_WAIT_CLKS,
            word_before=f"0x{w0:08x}",
            word=f"0x{w1:08x}",
        )
        # Write of 0, then write of 1, while the cause persists: the copies stay
        # apart after the drop, so ERR latches again whatever a write does. Both
        # are logged only, with the window closed, so no cell takes these reads.
        close_graded_window(self.logger)
        self._inject(False, bit_a)
        await self._wr(ESRC_MAIN_SM_STATUS, SM_W0)
        err2, w2 = await self._err_read()
        self.chk.info(
            "SM-ERR-CAUSE-W0",
            err_before=err1,
            wr=f"0x{SM_W0:08x}",
            err=err2,
            word=f"0x{w2:08x}",
            cause="counter_copies_apart",
        )
        await self._wr(ESRC_MAIN_SM_STATUS, M_ERR)
        err3, w3 = await self._err_read()
        self.chk.info(
            "SM-ERR-CAUSE-W1C",
            err_before=err2,
            wr=f"0x{M_ERR:08x}",
            err=err3,
            word=f"0x{w3:08x}",
            cause="counter_copies_apart",
        )
        # Leg reset_clears: a second inject in the other bit sets ERR again whatever
        # the write of 1 did; then the TRNG reset (the inject drops before the
        # release) and one read.
        self._inject(True, bit_b)
        await self._clocks_wait(SM_ERR_WAIT_CLKS)
        open_graded_window(TEST, self.logger)
        err4, w4 = await self._err_read()
        reset_seen = 0
        try:
            await self.setup.trng_reset(before_release=lambda: self._inject(False, bit_b))
            reset_seen = 1
        except TrialTimeout as exc:
            self._inject(False, bit_b)
            self._fail("SM-ERR", leg="reset_clears", reason=f"timeout:{exc.what}", bound=exc.bound)
            return
        err5, w5 = await self._err_read()
        pf5 = await self._pf_read()
        await self._grade(
            "SM-ERR",
            err4 == 1 and reset_seen == 1 and err5 == 0 and pf5 == 0,
            ESRC_PA_SM_ERR,
            leg="reset_clears",
            inj_bit=bit_b,
            err_before_reset=err4,
            expect_err_before_reset=1,
            trng_reset_seen=reset_seen,
            err=err5,
            expect_err=0,
            pf=pf5,
            expect_pf=0,
            word_before_reset=f"0x{w4:08x}",
            word=f"0x{w5:08x}",
        )
        await self._sm_err_sticky_leg()

    def _inject_drop(self) -> None:
        cocotb.top.esrc_cntr_inject_i.value = 0

    async def _sm_err_target_legs(self) -> None:
        """CHK-SM-ERR leg=set target=<t> and CTRL-SM-ERR-TARGET, one leg per target.

        Golden: entropy_source.rdl MAIN_SM_STATUS.ERR ("Latches an illegal state or
        health-test counter integrity error"), architecture.adoc:134 (the window
        counter is a prim_count) and :167 (the full entropy-source reset clears
        ERR). Each leg: a TRNG reset (the previous inject drops before the release,
        so the copies start equal), INTR_ENABLE all ones, then the ``leg=set``
        sequence of _sm_err_leg on one copy of the drawn counter. The control reads
        the copy-mismatch flag of that counter: 0 with the selection written and the
        inject off, then 1 at a clock of the wait. A TRNG reset after the last leg
        leaves ERR 0 for the illegal-state leg.
        """
        dut = cocotb.top
        legs = self.plan.cc_legs
        for i, leg in enumerate(legs):
            fields = {
                "leg": "set",
                "target": leg.target,
                "lane": leg.lane,
                "slot": leg.slot,
                "counter": leg.counter,
                "inj_bit": leg.bit,
            }
            close_graded_window(self.logger)
            try:
                await self.setup.trng_reset(before_release=self._inject_drop)
            except TrialTimeout as exc:
                self._inject_drop()
                for rest in legs[i:]:
                    self._fail(
                        "SM-ERR",
                        leg="set",
                        target=rest.target,
                        reason=f"timeout:{exc.what}",
                        bound=exc.bound,
                    )
                return
            await self._intr_enable_all(leg="set", target=leg.target)
            open_graded_window(TEST, self.logger)
            err0, w0 = await self._err_read()
            pf0 = await self._pf_read()
            dut.esrc_cntr_inj_lane.value = leg.lane
            dut.esrc_cntr_inj_slot.value = leg.slot
            self._inject(False, leg.inject_bits)
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            lane_rb = int(dut.esrc_cntr_inj_lane.value)
            slot_rb = int(dut.esrc_cntr_inj_slot.value)
            err_o_before = self.rd(dut.esrc_cntr_copy_err_o, mask=1)
            await RisingEdge(dut.clk_i)
            self._inject(True, leg.inject_bits)
            err_clk = None
            pri = sec = 0
            for clk in range(1, SM_ERR_WAIT_CLKS + 1):
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if err_clk is None and self.rd(dut.esrc_cntr_copy_err_o, mask=1):
                    err_clk = clk
                    pri = self.rd(dut.esrc_cntr_copy_pri_o)
                    sec = self.rd(dut.esrc_cntr_copy_sec_o)
            await RisingEdge(dut.clk_i)
            err1, w1 = await self._err_read()
            pf1 = await self._pf_read()
            if err_clk is None:
                pri = self.rd(dut.esrc_cntr_copy_pri_o)
                sec = self.rd(dut.esrc_cntr_copy_sec_o)
            self._ctrl(
                "SM-ERR-TARGET",
                lane_rb == leg.lane
                and slot_rb == leg.slot
                and err_o_before == 0
                and err_clk is not None,
                **fields,
                inject_bits=f"0x{leg.inject_bits:02x}",
                lane_rb=lane_rb,
                slot_rb=slot_rb,
                err_o_before=err_o_before,
                expect_err_o_before=0,
                err_o=int(err_clk is not None),
                expect_err_o=1,
                err_clk=err_clk,
                pri=f"0x{pri:08x}",
                sec=f"0x{sec:08x}",
            )
            await self._grade(
                "SM-ERR",
                err0 == 0 and pf0 == 0 and err1 == 1 and pf1 == 1,
                ESRC_PA_SM_ERR,
                **fields,
                err_before=err0,
                expect_err_before=0,
                pf_before=pf0,
                expect_pf_before=0,
                err=err1,
                expect_err=1,
                pf=pf1,
                expect_pf=1,
                wait_clk=SM_ERR_WAIT_CLKS + 1,
                word_before=f"0x{w0:08x}",
                word=f"0x{w1:08x}",
            )
        close_graded_window(self.logger)
        await self.setup.trng_reset(before_release=self._inject_drop)
        self._inject(False, 0)
        dut.esrc_cntr_inj_lane.value = 0
        dut.esrc_cntr_inj_slot.value = 0

    async def _sm_err_sticky_leg(self) -> None:
        """CHK-SM-ERR leg sticky, CHK-SM-ERR-W0 and CHK-SM-ERR-W1C, with the error-output inject.

        Golden: entropy_source.rdl MAIN_SM_STATUS.ERR (woclr, stickybit; "Write one
        or reset the block to clear"). The inject leaves no cause after its input
        drops (docs/SEP_TB_ARCH.adoc), so ERR stays 1 only by the sticky latch: a
        write of 0 leaves it 1, and a write of 1 then clears it. CTRL-SM-ERR-STICKY-CAUSE
        shows no cause at the graded read: the inject input reads 0, and the STATE
        field of that read equals the STATE of the read before the force, which read
        ERR 0. The error output is a function of the state alone, so the state of
        a read with ERR 0 drives no error.
        """
        close_graded_window(self.logger)
        open_graded_window(TEST, self.logger)
        err0, w0 = await self._err_read()
        self._sm_err_force(True)
        await self._clocks_wait(SM_ERR_WAIT_CLKS)
        err1, w1 = await self._err_read()
        self._sm_err_force(False)
        await self._clocks_wait(SM_ERR_WAIT_CLKS)
        err2, w2 = await self._err_read()
        inject = self.rd_known(cocotb.top.esrc_main_sm_err_inject_i)
        st0, st2 = w0 & M_STATE, w2 & M_STATE
        self._ctrl(
            "SM-ERR-STICKY-CAUSE",
            inject == 0 and err0 == 0 and st2 == st0,
            inject=inject,
            expect_inject=0,
            err_before=err0,
            state_before=f"0x{st0:03x}",
            state=f"0x{st2:03x}",
        )
        await self._grade(
            "SM-ERR",
            err0 == 0 and err1 == 1 and err2 == 1,
            0,
            leg="sticky",
            err_before=err0,
            expect_err_before=0,
            err_forced=err1,
            expect_err_forced=1,
            err=err2,
            expect_err=1,
            wait_clk=SM_ERR_WAIT_CLKS,
            word_forced=f"0x{w1:08x}",
            word=f"0x{w2:08x}",
        )
        self._ctrl("SM-ERR-W0", err0 == 0 and err2 == 1, err_before_force=err0, err_before=err2)
        await self._wr_ctrl("SM-ERR-W0-WR", ESRC_MAIN_SM_STATUS, SM_W0)
        err_w0, w_w0 = await self._err_read()
        await self._grade(
            "SM-ERR-W0",
            err2 == 1 and err_w0 == 1,
            0,
            err_before=err2,
            expect_err_before=1,
            wr=f"0x{SM_W0:08x}",
            err=err_w0,
            expect_err=1,
            word=f"0x{w_w0:08x}",
        )
        await self._wr(ESRC_MAIN_SM_STATUS, M_ERR)
        err3, w3 = await self._err_read()
        await self._grade(
            "SM-ERR-W1C",
            err_w0 == 1 and err3 == 0,
            ESRC_PA_SM_ERR,
            err_before=err_w0,
            expect_err_before=1,
            wr=f"0x{M_ERR:08x}",
            err=err3,
            expect_err=0,
            word=f"0x{w3:08x}",
        )
        close_graded_window(self.logger)
        await self._wr(ESRC_INTR_STATUS, M_PF)
