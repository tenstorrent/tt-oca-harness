# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC main FIFO: fill, pops, restart, word order, churn and integrity errors.

Contract (``hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc``, ``INTR_STATUS``,
``FIFO_CTRL``, ``FIFO_STATUS``, ``FIFO_RDATA``; ``hw/ip/entropy_source/doc/architecture.adoc``,
Output FIFO):
  * The main FIFO has 64 entries (architecture.adoc:147). ``LEVEL`` counts the valid
    words and ``RPTR``/``WPTR`` move modulo 64 (entropy_source.adoc:231-235). A write
    while full is discarded and sets ``FIFO_OVERFLOW`` (entropy_source.adoc:144).
  * With ``FIFO_CTRL.ENABLE`` = 0 writes stop and reads continue
    (entropy_source.adoc:221); a ``FIFO_RDATA`` read returns and removes the next
    word (entropy_source.adoc:244).
  * ``ENTROPY_CHURN_ENABLE`` XORs each incoming word with the entry 32 positions
    ahead of the write pointer (entropy_source.adoc:219).
  * The stream port carries each word as it is written into the FIFO
    (architecture.adoc:149).
  * A parity error on a read word, or a pointer-copy mismatch, sets
    ``INTR_STATUS.FIFO_ERROR``, which clears by write-one (architecture.adoc:147;
    entropy_source.adoc:146).
  * A source whose ``INTR_ENABLE`` bit is 0 raises no interrupt
    (``hw/ip/entropy_source/regs/entropy_source.rdl``:168-210): with every enable bit 0,
    PIC source 16 (bit 15 of ``sep_internal_interrupts``, ``hw/sys/sep/doc/interrupts.adoc``
    :22-24, :110-112) stays 0 while a FIFO overflow or underflow is live, and reads 1
    when only the enable bit of that live cause is set (:183, :188).
  * ``FIFO_ERROR`` is a ``level intr`` field (entropy_source.rdl:117-123): while a
    pointer-copy mismatch holds and FIFO_ERROR has set before any pop or push, a
    write-one clear does not leave it at 0.
  * The BIW and raw-noise observe FIFOs use the same FIFO as the main FIFO, with
    the same byte parity and pointer-pair checks, and a parity or pointer error
    in any of the three sets ``INTR_STATUS.FIFO_ERROR`` (architecture.adoc:190-192).
  * The TRNG reset is a full-IP reset (architecture.adoc:223-224), and
    ``INTR_STATUS`` resets to 0 (entropy_source.rdl:117-123).

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense of a TEST_DEV image
with ``SIP_DIS`` = ``SYS_DIS`` = 0, ``+esrc_noise_force``. ``SW_RESET_N`` baseline 0x20. The exact-pattern noise
driver (``env/sep_esrc_pattern_noise.py``) drives ``balanced`` from before the
first TRNG reset release. The ESRC FIFO integrity inject
(``esrc_fifo_parity_*``, ``esrc_fifo_ptr_*``, docs/SEP_TB_ARCH.adoc) forces one
stored parity bit of the entry at the read pointer, or holds one bit of one
pointer copy, of the FIFO that the bench variable ``esrc_fifo_inj_fifo`` selects
(0 main, 1 BIW observe, 2 raw-noise observe). The raw-noise observe leg selects
the external sample clock on every lane (RING_OSC_CTRL.SAMPLE_CLK_SELECT = 0,
written with the generators off), so the lane samples reach that FIFO on both
simulators.

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): the pop count k, the churn mask M, the idle reads between fill
samples, the held word count H, the parity bit, and the pointer, copy and bit
of the pointer trial.

Checkers:
  CHK-FIFO-FILL          LEVEL rises to 64 and stays, with WPTR and RPTR held while full
                         (a write while full is discarded), FIFO_OVERFLOW = 1,
                         (WPTR - RPTR) mod 64 == LEVEL mod 64 at every sample.
  CHK-FIFO-POP           each pop with the producer stopped: LEVEL - 1, RPTR + 1, WPTR kept;
                         LEVEL and WPTR still kept after the stream port offers a word;
                         control: CTRL-FIFO-POP, ENABLE reads back 0 and the stream
                         port offers >= 1 word after the first pop, when LEVEL < 64.
  CHK-FIFO-RESUME        LEVEL rises from 0 after ENABLE = 1.
  CHK-FIFO-POP-LIVE      pops with ENABLE = 1 and the producer running. A window is a
                         FIFO_STATUS read A, one FIFO_RDATA pop and a FIFO_STATUS read B;
                         t counts the stream words between the return of read A and the
                         start of read B. A window is graded when no stream word falls
                         inside read A or read B, 1 <= L(A) <= 62 and L(A) + t <= 64 (no
                         word can be discarded): L(B) == L(A) - 1 + t, RPTR moves by 1
                         and WPTR by t (mod 64), so a push and a pop lost together fail
                         (entropy_source.rdl FIFO_STATUS.LEVEL, FIFO_RDATA, FIFO_CTRL.ENABLE;
                         architecture.adoc:149). The push_pop window at L(A) = 62 runs
                         with CTRL.SHA256_WHITENING_ENABLE = 0, so each decorrelator
                         output reaches the FIFO as one BIW word (entropy_source.rdl:69,
                         architecture.adoc:116) and t can be 1 or 2; CTRL is restored
                         after the full-FIFO window. Controls: CTRL-FIFO-POP-LIVE, graded
                         windows per L(A) class {1, mid, 62} and per kind {pop_only
                         (t = 0), push_pop (t >= 1)}, each above 0, and a graded push_pop
                         window at L(A) = 62 with the CTRL readback showing whitening off.
                         kind=overlap, whitening off: one graded window for each clock of
                         the pop access on which a stream word can come (t = 1), so
                         a push on the clock of the pop is covered.
                         Control: CTRL-FIFO-POP-LIVE kind=overlap, the leads that put the
                         word inside the access are contiguous, the word is before the
                         access one lead below them and after it one lead above, and the
                         access length is constant.
  CHK-FIFO-POP-LIVE-DATA all words popped in the overlap sweep and in the drain after it ==
                         all stream words from ENABLE = 1 to ENABLE = 0, and
                         FIFO_OVERFLOW == 0: the FIFO opens empty and never fills. The
                         lanes carry seeded bits (DATA_SALT, DATA_PERIOD), and each
                         stream word inside a pop access differs from the word 64 before
                         it, which its entry held, so a push whose write does not land
                         breaks the match. Control: CTRL-FIFO-POP-LIVE-DATA, no stream
                         word passes from the start of the recording to the response of
                         the ENABLE = 1 write or during the ENABLE = 0 write,
                         FIFO_OVERFLOW reads 0 after its clear, and more than 64 words
                         are recorded.
  CHK-FIFO-POP-LIVE-FULL a window from a full FIFO with ENABLE = 1: LEVEL steered to
                         64, read A at LEVEL 64, a bounded wait for one stream word,
                         which the full FIFO discards, FIFO_OVERFLOW read 1
                         (entropy_source.rdl:129: set by a write discarded while
                         full), cleared, one FIFO_RDATA pop, FIFO_OVERFLOW read back
                         0, no stream word from the clear's response to the pop
                         response, exactly two stream words from the pop response to
                         the end of the last read,
                         read B: L(B) == 64, RPTR and WPTR each one step ahead of read A
                         (mod 64), and FIFO_OVERFLOW == 1. Discarded words move no
                         pointer, so read A holds until the pop; the pop leaves 63, the
                         first later word fills the FIFO, and the second is
                         discarded (entropy_source.rdl:129, :265, :286-296). A try that
                         does not reach 64, gets no word, reads FIFO_OVERFLOW 0 before
                         the clear or 1 after the pop, has a word between the clear and
                         the pop, or does not see exactly two words after the pop is
                         tried again, at most LIVE_TRIES times.
                         Control: CTRL-FIFO-POP-LIVE-FULL, the FIFO reached 64,
                         FIFO_OVERFLOW read 1 before the clear and 0 after the pop, no
                         word came between the clear and the pop and exactly two words
                         came after the pop response.
  CHK-FIFO-ORDER         64 popped words == the first 64 stream words after ENABLE = 1,
                         with at least one more word offered while LEVEL reads 64, so a
                         discarded word changes no stored word; and FIFO_OVERFLOW == 0
                         when LEVEL reads 64 and 64 words have passed, so the write that
                         fills the FIFO sets no flag (entropy_source.rdl:129).
                         Control: CTRL-FIFO-ORDER, no stream word passes between the
                         start of the recording and the response of the ENABLE write
                         (the write follows a stream word and LIVE_QUIET_CLK quiet
                         clocks, at most LIVE_TRIES tries), so the first recorded word
                         is the first word the FIFO accepts; FIFO_OVERFLOW reads 0 after
                         its clear and 1 after the discard; 64 words have passed at the
                         flag read at LEVEL 64; the last discarded word is none of the
                         64; no word passes during the ENABLE = 0 write; and at least 63
                         of the 64 stream words are distinct, so a reorder or a lost word
                         breaks the match.
  CHK-FIFO-CHURN         w_k XOR w_(k-32) == C for k = 32..63; control: churn off, every word == C.
  CHK-FIFO-NOERR         FIFO_ERROR reads 0 after each leg; control: INTR_TEST sets it.
  CHK-FIFO-INTEG-PARITY  0 after the intact pop; 1 after the pop of the corrupted entry,
                         and each of the two pops lowers LEVEL by 1. The value before that pop is
                         logged (INFO-FIFO-INTEG-PARITY-PRE-POP).
  CHK-FIFO-INTEG-PTR     1 within 16 x the clean pop time after a pointer-copy error,
                         one write (at least one stream word offered with ENABLE = 1)
                         and one pop; the FIFO is first filled to 64 and popped down
                         to H, so a misaddressed pop reads an entry with a matching
                         parity.
  CHK-FIFO-INTEG-W1C     the parity trial bit reads 1, then 0 after the write-one clear.
  CHK-FIFO-PTR-W1C       with the pointer-copy inject held and no pointer moved since it
                         rose, FIFO_ERROR reads 1 after its write-one clear. Graded only
                         when FIFO_ERROR reads 1 under the inject within 16 x the clean
                         pop time, before any pop or push; otherwise
                         OBS-FIFO-PTR-W1C logs set_under_inject=0 and the read after
                         the clear (no text states when a pointer-copy mismatch sets
                         FIFO_ERROR). Control: CTRL-FIFO-PTR-W1C logs the branch, and in
                         the graded branch FIFO_ERROR reads 0 before the inject. In both
                         branches the same write also clears FIFO_UNDERFLOW, set just
                         before by INTR_TEST with no FIFO_RDATA read: it reads 1 before
                         and 0 after, so the write landed. FIFO_CTRL.ENABLE reads 0
                         before the inject, and FIFO_STATUS (LEVEL, WPTR, RPTR) reads
                         the same just after the inject and after the clear, so no
                         pointer moved in the window.
  CHK-FIFO-FLAGS-CLEAR   FIFO_OVERFLOW and FIFO_UNDERFLOW read 0 after their write-one
                         clear (entropy_source.rdl FIFO_OVERFLOW, FIFO_UNDERFLOW);
                         control: CTRL-FIFO-FLAGS sees both at 1 before the clear.
  CHK-ESRC-LIVE-MASKED   with INTR_ENABLE = 0, PIC source 16 reads 0 after a stream word
                         is offered while LEVEL reads 64 before and after it (overflow), and
                         after a FIFO_RDATA read while LEVEL reads 0 before and after it
                         (underflow). Controls: CTRL-ESRC-LIVE-LINE, after each grade an
                         INTR_TEST pulse of PERSISTENT_FAILURE with only its enable set
                         raises source 16 (entropy_source.rdl:193); CTRL-ESRC-LIVE-CAUSE,
                         the same cause with only its enable set, after a write-one clear
                         (for underflow the bit and source 16 then read 0), sets its
                         INTR_STATUS bit
                         (entropy_source.rdl:129, :136).
  CHK-ESRC-LIVE-PIC16    in that same state (only the live cause's enable bit set),
                         PIC source 16 reads 1, for FIFO_OVERFLOW and FIFO_UNDERFLOW.
  CHK-FIFO-STREAM-FULL   with LEVEL held at 64, the stream port (``esrc_compress_vld_o``)
                         carries at least one word in a window of 2 x the longest gap
                         between stream words of the fill, and LEVEL reads 64 after it
                         (``hw/ip/entropy_source/regs/entropy_source.rdl``:269 "Words
                         offered to the FIFO are also the DRBG seed stream";
                         ``hw/ip/entropy_source/doc/architecture.adoc``:178-179 "The same
                         words leave on ``entropy_stream_data_o`` whatever the FIFO does.");
                         control: CTRL-FIFO-STREAM-FULL, the fill offered at least two words.
  CHK-FIFO-TRNG-RESET    a TRNG reset taken with ENABLE = 1, LEVEL >= H and the producer
                         live gives LEVEL = 0, WPTR = 0, RPTR = 0 (the RDL reset values)
                         at the first FIFO_STATUS read after release
                         (``hw/ip/entropy_source/doc/architecture.adoc``:221-224
                         "This is a full-IP reset"; entropy_source.rdl FIFO_STATUS);
                         one FIFO_RDATA pop before the reset moves RPTR off 0;
                         control: CTRL-FIFO-TRNG-RESET, ENABLE reads 1 and
                         H <= LEVEL <= 63, WPTR != 0 and RPTR != 0 before the reset,
                         at least one stream word just before the reset, no stream
                         word from the end of the reset wait to the graded read,
                         BOOT_PHASE_DONE = 0 and FIFO_CTRL.ENABLE = 1 (its reset value)
                         after it.
  CHK-FIFO-PTR-RESET     after a pointer-copy error whose inject has dropped (the copies
                         stay apart, so FIFO_ERROR reads 1 after its write-one clear), a
                         TRNG reset gives FIFO_ERROR = 0 at the first INTR_STATUS read
                         after release (architecture.adoc:147, :192, :223-224,
                         entropy_source.rdl FIFO_ERROR reset 0), with no inject held; ``fifo=main`` after the
                         pointer trial, ``fifo=biw`` after its CHK-FIFO-PTR-BLOCK and
                         ``fifo=noise`` after CHK-FIFO-PTR-FLUSH and a new
                         pointer-copy error. Control: CTRL-FIFO-PTR-RESET, FIFO_ERROR
                         reads 1 after the write-one clear just before the reset.
  CHK-FIFO-OBS-PARITY    one line per observe FIFO (``fifo=biw``, ``fifo=noise``). With
                         the observe FIFO filled to 64 words, its capture off, the main
                         FIFO drained with FIFO_CTRL.ENABLE = 0 and FIFO_ERROR = 0, the
                         parity inject on that FIFO, then one pop of it (BIW_OBS_RDATA or
                         NOISE_OBS_RDATA): FIFO_ERROR reads 1 and the pop lowers its
                         LEVEL by 1; after the release and a write-one clear FIFO_ERROR
                         reads 0 (architecture.adoc:147, :190-192; the stored array is not
                         written). The value before the pop is logged
                         (INFO-FIFO-OBS-PARITY-PRE-POP). Control: CTRL-FIFO-OBS-PARITY,
                         ``esrc_fifo_inj_fifo`` reads back the selected FIFO, the fill
                         reached 64, the main FIFO LEVEL reads 0 and FIFO_ERROR reads 0
                         before the inject.
  CHK-FIFO-OBS-PTR       one line per observe FIFO: with 1 to 63 words in it and capture
                         off, the pointer inject holds the secondary copy of the drawn
                         pointer (so the FIFO's pointers keep their values), capture is
                         on for 4 x the mean fill time per word and off again, and one pop
                         of that FIFO follows: FIFO_ERROR reads 1 within 16 x the clean pop
                         time (architecture.adoc:190-192). Control: CTRL-FIFO-OBS-PTR,
                         the select reads back, the clean pop lowers LEVEL by 1,
                         1 <= LEVEL <= 63 and FIFO_ERROR reads 0 before the inject, and the capture enable reads back 1.
  CHK-FIFO-PTR-BLOCK     while a pointer error is present the FIFO ignores pushes and
                         pops (architecture.adoc:147, :192). ``fifo=main``: after the
                         inject has dropped (the copies stay apart), a stream word
                         offered with ENABLE = 1 and then one FIFO_RDATA read each
                         leave LEVEL, WPTR and RPTR as they were, and FIFO_OVERFLOW
                         reads 1 when LEVEL is 64 and 0 when it is below 64
                         (:147, "only if the FIFO is full"; a LEVEL above 64 comes
                         from a corrupted primary copy and its flag is logged, not
                         graded). ``case=held`` runs in the pointer trial with H - 1
                         words, ``case=part`` with 1 to 63 words and ``case=full``
                         with 64 words. The last two corrupt the secondary copy, so
                         LEVEL is the true count and the flag is always graded.
                         ``fifo=biw`` / ``fifo=noise``: a capture window and then one
                         pop leave the observe LEVEL, WPTR and RPTR as they were.
                         Control: CTRL-FIFO-PTR-BLOCK, FIFO_ERROR reads 1 after a
                         write-one clear before the first step and after the last, the
                         FIFO is not empty, the write or capture enable reads back 1 in
                         the window, and a word came: the stream tap (main),
                         SHA256_STATUS.INPUT_COUNT changes (biw), or the refill of
                         CHK-FIFO-PTR-FLUSH in a window of the same length (noise).
  CHK-FIFO-PTR-FLUSH     a FLUSH of the raw-noise observe FIFO ends its pointer error
                         (architecture.adoc:192): FIFO_ERROR reads 0 after a write-one
                         clear and LEVEL reads 0; a capture window then raises LEVEL,
                         one pop lowers it by 1, and FIFO_ERROR still reads 0. Control:
                         CTRL-FIFO-PTR-FLUSH, FIFO_ERROR reads 1 after a write-one
                         clear just before the FLUSH.
Logged only: ``INFO-FIFO-PARITY-EMPTY`` (``fifo=main``, ``biw``, ``noise``: FIFO_ERROR
with the parity inject held over the FIFO drained after 64 pushes and 64 pops, so the
read pointer is back at a written entry; the text states parity verification on reads
and nothing for an empty FIFO; control CTRL-FIFO-PARITY-EMPTY, LEVEL, WPTR and RPTR read
0 after the drain), ``INFO-FIFO-OBS-PARITY-PRE-POP``, ``INFO-FIFO-CHURN-FIRST32`` (the first 32 churned words XOR C: the churn rule
names no partner for them), ``INFO-FIFO-INTEG-PARITY-PRE-POP`` (FIFO_ERROR with the parity
error forced and before the pop of that entry: the text states parity verification on
reads and no check before the read), ``INFO-FIFO-ERR-ALERT`` (after the parity and the pointer
trial, with FIFO_ERROR as read: the ESRC interrupt line, and LEVEL and WPTR before and
after the stream offers a word with ENABLE = 1; no text states an alert for a FIFO error
or a write stop for a parity error, and the entropy source has no alert output at the SEP
boundary, so the line records ``alert=none-at-sep-boundary``; the write stop of a pointer
error is graded by CHK-FIFO-PTR-BLOCK).

FCOV pass label ``u_sep_fcov.esrc_fifo_pass`` (``ESRC_FIFO_PASS_*``): the leaf pulses
the bit of CHK-FIFO-FILL, CHK-FIFO-POP, each CHK-FIFO-POP-LIVE window and CHK-FIFO-CHURN
after that check passes.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_chk_log import SepChkLog
from env.sep_esrc_pattern_noise import (
    NUM_LANES,
    Balanced,
    SepEsrcPatternNoise,
    Stuck,
    balanced_lanes,
    describe,
    seeded_lanes,
)
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_esrc_fifo_pass
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, sym
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_alert_seq import IRQ_AGG_IDX
from seq_lib.sep_esrc_bringup_seq import (
    ESRC_ALERT_THRESHOLD,
    ESRC_BIW_OBS_CTRL,
    ESRC_CTRL,
    ESRC_DECORRELATOR_CTRL,
    ESRC_DECORRELATOR_MASK,
    ESRC_FIFO_CTRL,
    ESRC_FIFO_RDATA,
    ESRC_FIFO_STATUS,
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
    SepEsrcCleanStart,
    SepEsrcLeafSetup,
)

TEST = "sep_esrc_fifo_flow_rand_test"

PARK = ("otbn", "aes", "hmac", "kmac", "abr")
WINDOW = 2048
DEPTH = 64  # architecture.adoc:147
PTR_MOD = 64
STREAM_WINDOW_GAPS = 2  # the full-FIFO stream window spans this many fill word gaps
# Distinct words among the 64 of CHK-FIFO-ORDER; one repeat can occur by chance.
ORDER_MIN_DISTINCT = DEPTH - 1
CHURN_DISTANCE = 32  # entropy_source.adoc:219
CHURN_SETTLE_WORDS = 6
POINTERS = ("wptr", "rptr")
# esrc_fifo_inj_fifo of the ESRC FIFO integrity inject (docs/SEP_TB_ARCH.adoc).
INJ_FIFO = {"main": 0, "biw": 1, "noise": 2}
# The observe-FIFO pointer inject holds the secondary copy of prim_count, so the
# pointers that set the FIFO's level keep their values (bench choice).
OBS_PTR_COPY = 1
# SHA256_STATUS.INPUT_COUNT changes that prove a BIW word in a capture window: one can
# belong to a word taken before the window and one to the end of a 16-word block.
BIW_COUNT_CHANGES = 3
# Allowed LEVEL at the start of each main-FIFO CHK-FIFO-PTR-BLOCK case. In case=held the
# corrupted copy can be the one LEVEL reads, so LEVEL can be any value but 0.
PTR_BLOCK_LEVELS = {
    "held": range(1, 2 * DEPTH),
    "part": range(1, DEPTH),
    "full": range(DEPTH, DEPTH + 1),
}
# Clocks the parity inject is held over an empty FIFO before FIFO_ERROR is read.
PARITY_EMPTY_HOLD_CLK = 4
# Mean fill times per word that capture stays on under the pointer inject (reach only).
OBS_PUSH_WORDS = 4
# Outer cap of a raw-noise observe word wait: 32 samples at a sample clock period of
# at most 128 clk_i. A cap only, never a contract.
OBS_WORD_CAP = 32 * 128
ESRC_NOISE_OBS_CTRL = sym("ENTROPY_SOURCE_NOISE_OBS_CTRL_REG_ADDR")
ESRC_NOISE_OBS_STATUS = sym("ENTROPY_SOURCE_NOISE_OBS_STATUS_REG_ADDR")
ESRC_NOISE_OBS_RDATA = sym("ENTROPY_SOURCE_NOISE_OBS_RDATA_REG_ADDR")
ESRC_BIW_OBS_STATUS = sym("ENTROPY_SOURCE_BIW_OBS_STATUS_REG_ADDR")
ESRC_BIW_OBS_RDATA = sym("ENTROPY_SOURCE_BIW_OBS_RDATA_REG_ADDR")
ESRC_SHA256_STATUS = sym("ENTROPY_SOURCE_SHA256_STATUS_REG_ADDR")
# Observe FIFO -> (control register, status register, its RDL name, read register).
OBS_FIFOS = {
    "biw": (ESRC_BIW_OBS_CTRL, ESRC_BIW_OBS_STATUS, "BIW_OBS_STATUS", ESRC_BIW_OBS_RDATA),
    "noise": (ESRC_NOISE_OBS_CTRL, ESRC_NOISE_OBS_STATUS, "NOISE_OBS_STATUS", ESRC_NOISE_OBS_RDATA),
}

LAT_FACTOR = LATENCY_FACTOR
# Cap of the first fill (no clean fill time yet): 2W + 64 strobes; a healthy fill
# needs far fewer (64 digest words from about 128 whitener input words).
FILL_STROBE_CAP = 2 * WINDOW + 64

INTR_ENABLE_ALL = ENTROPY_SOURCE.mask("INTR_ENABLE")

# Live pop leg. A window from L(A) = 63 or 64 can lose a push to a full FIFO
# (entropy_source.rdl:129), so the highest graded L(A) is 62.
LIVE_TOP = DEPTH - 2
LIVE_MID = DEPTH // 2
LIVE_CLASSES = ("1", "mid", "62")
LIVE_KINDS = ("pop_only", "push_pop")
# Windows per (L(A) target, kind) attempt, and full-FIFO windows, before the leg moves on
# (test parameter).
LIVE_TRIES = 8
# Clocks from the start of the pop access to the stream word in the overlap sweep: first
# lead, and the last one before the sweep gives up (reach only; the control needs both ends).
OVERLAP_MARGIN = 2
OVERLAP_LEAD_MAX = 32
# A push_pop window holds read B until the stream is quiet for this many clocks, so a
# burst of digest words does not overlap read B (reach only; read B is graded only
# when no word falls inside it).
LIVE_QUIET_CLK = 16
LIVE_PLAN = (
    (LIVE_TOP, "pop_only"),
    (LIVE_MID, "pop_only"),
    (LIVE_MID, "push_pop"),
    (1, "push_pop"),
    (1, "pop_only"),
)
# Windows run with SHA-256 whitening off: one stream word per decorrelator output, so a
# push_pop window from 62 can hold t <= 2 words.
LIVE_PLAN_WORDWISE = ((LIVE_TOP, "push_pop"),)
# Stream words the full-FIFO window waits for after its pop response: one refills the
# FIFO and the next is discarded.
LIVE_FULL_WORDS = 2
# Seeded lanes of the overlap and order legs. ``balanced`` repeats after 64 strobes, and a
# word that equals the one DEPTH words before it hides a write that did not land.
DATA_PERIOD = 4096
DATA_SALT = 0x4613_F1F0
SHA_ON = ENTROPY_SOURCE.fields("CTRL")["SHA256_WHITENING_ENABLE"]["bm"]

# Bits of u_sep_fcov.esrc_fifo_pass, one per check of this leaf.
ESRC_FIFO_PASS_FILL = 1 << 0  # CHK-FIFO-FILL
ESRC_FIFO_PASS_POP = 1 << 1  # CHK-FIFO-POP
ESRC_FIFO_PASS_POP_LIVE = 1 << 2  # CHK-FIFO-POP-LIVE
ESRC_FIFO_PASS_CHURN = 1 << 3  # CHK-FIFO-CHURN
# Clocks the leaf holds a pass bit before it writes 0.
FIFO_PASS_HOLD_CLKS = 2


def _get(value: int, reg: str, field: str) -> int:
    meta = ENTROPY_SOURCE.fields(reg)[field]
    return (value & meta["bm"]) >> meta["bp"]


def _val(reg: str, **fields: int) -> int:
    return ENTROPY_SOURCE.value(reg, **fields)


def _live_class(level: int) -> str:
    return "1" if level == 1 else "62" if level == LIVE_TOP else "mid"


def _status(value: int) -> tuple[int, int, int]:
    return (
        _get(value, "FIFO_STATUS", "LEVEL"),
        _get(value, "FIFO_STATUS", "WPTR"),
        _get(value, "FIFO_STATUS", "RPTR"),
    )


FIFO_STATUS_RESET = tuple(
    ENTROPY_SOURCE.fields("FIFO_STATUS")[f]["reset"] for f in ("LEVEL", "WPTR", "RPTR")
)

INTR_FIFO_ERROR = ENTROPY_SOURCE.fields("INTR_STATUS")["FIFO_ERROR"]["bm"]
INTR_FIFO_OVERFLOW = ENTROPY_SOURCE.fields("INTR_STATUS")["FIFO_OVERFLOW"]["bm"]
INTR_FIFO_UNDERFLOW = ENTROPY_SOURCE.fields("INTR_STATUS")["FIFO_UNDERFLOW"]["bm"]
INTR_PF = ENTROPY_SOURCE.fields("INTR_STATUS")["PERSISTENT_FAILURE"]["bm"]


@dataclass(frozen=True)
class Plan:
    seed: int
    k: int
    churn_mask: int
    idle_reads: int
    held: int
    parity_bit: int
    pointer: str
    copy: int
    ptr_bit: int
    balanced: tuple[Balanced, ...]

    @property
    def c_word(self) -> int:
        """The constant incoming word: M in each of its four byte lanes."""
        return self.churn_mask * 0x0101_0101

    def describe(self) -> str:
        return (
            f"k={self.k} m=0x{self.churn_mask:02x} c=0x{self.c_word:08x} "
            f"idle_reads={self.idle_reads} h={self.held} parity_bit={self.parity_bit} "
            f"pointer={self.pointer} copy={self.copy} ptr_bit={self.ptr_bit} "
            f"{describe(self.balanced)}"
        )


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    k = rng.randrange(1, DEPTH + 1)
    churn_mask = rng.randrange(1, 256)
    idle_reads = rng.randrange(0, 4)
    held = rng.randrange(2, 41)
    parity_bit = rng.randrange(4)
    pointer = rng.choice(POINTERS)
    copy = rng.randrange(2)
    ptr_bit = rng.randrange(7)
    balanced = tuple(balanced_lanes(rng))
    return Plan(seed, k, churn_mask, idle_reads, held, parity_bit, pointer, copy, ptr_bit, balanced)


class _EsrcRegs(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"


class _StreamTap:
    """Every-clock reader of esrc_compress_vld_o and esrc_compress_data_o."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.words = 0
        self.max_gap = 0
        self._prev_clk: int | None = None
        self.recording = False
        self.record: list[int] = []
        self._on = False
        self._task = None

    def start(self) -> "_StreamTap":
        self._on = True
        self._task = cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        self._on = False
        if self._task is not None:
            await self._task
            self._task = None

    def mark_gaps(self) -> None:
        """Restart the longest-gap measure; the next word starts it."""
        self.max_gap = 0
        self._prev_clk = None

    @property
    def last_clk(self) -> int:
        """Clock of the last stream word."""
        return self._prev_clk

    def last(self, n: int) -> list[int]:
        return self.record[-n:]

    async def _run(self) -> None:
        rd = self.test.rd
        while self._on:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            if rd(self.dut.esrc_compress_vld_o):
                self.words += 1
                now = self.test._now()
                if self._prev_clk is not None:
                    self.max_gap = max(self.max_gap, now - self._prev_clk)
                self._prev_clk = now
                if self.recording:
                    self.record.append(rd(self.dut.esrc_compress_data_o))


@pyuvm.test()
class sep_esrc_fifo_flow_rand_test(sep_base_test):
    """Fill, pop, restart, order, churn and integrity of the ESRC main FIFO."""

    required_evidence = (
        "CHK-FIFO-FILL",
        "CHK-FIFO-POP",
        "CHK-FIFO-RESUME",
        "CHK-FIFO-POP-LIVE",
        "CHK-FIFO-POP-LIVE-DATA",
        "CHK-FIFO-POP-LIVE-FULL",
        "CHK-FIFO-ORDER",
        "CHK-FIFO-CHURN",
        "CHK-FIFO-NOERR",
        "CHK-FIFO-INTEG-PARITY",
        "CHK-FIFO-INTEG-PTR",
        "CHK-FIFO-INTEG-W1C",
        "CHK-FIFO-FLAGS-CLEAR",
        "CHK-FIFO-STREAM-FULL",
        "CHK-ESRC-LIVE-MASKED",
        "CHK-ESRC-LIVE-PIC16",
        "CHK-FIFO-TRNG-RESET",
        "CHK-FIFO-PTR-RESET",
        "CHK-FIFO-PTR-BLOCK",
        "CHK-FIFO-PTR-FLUSH",
        "CHK-FIFO-OBS-PARITY",
        "CHK-FIFO-OBS-PTR",
    )

    async def run_scenario(self) -> None:
        self.write_esrc_fifo_access_image()
        await self.bring_up_no_cpu(park=PARK)
        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.esrc = _EsrcRegs(self)
        self.p: int | None = None
        self.fill_clk: int | None = None
        self.noerr_legs = 0
        self.pop_log: list[int] | None = None
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)
        self._release_injects()
        self.noise = SepEsrcPatternNoise(logger=self.logger)
        self.noise.start(plan.balanced)
        self.setup = SepEsrcLeafSetup(self, self.swrst, self.noise)
        self.tap = _StreamTap(self).start()

        await self._setup()
        open_graded_window(TEST, self.logger)
        if await self._fill_leg():
            await self._pop_leg()
            await self._resume_leg()
            await self._pop_live_leg()
            await self._order_leg()
            await self._churn_leg()
        await self._intr_test_ctrl()
        close_graded_window(self.logger)
        await self._live_cause_leg()
        await self._trng_reset_leg()
        await self._parity_trial()
        await self._pointer_trial()
        await self._ptr_block_main("held")
        await self._ptr_reset("main")
        await self._ptr_part_leg()
        await self._parity_empty_main()
        await self._ptr_full_leg()
        for fifo in OBS_FIFOS:
            await self._obs_integrity_leg(fifo)
        close_graded_window(self.logger)
        self._release_injects()
        await self.tap.stop()
        await self.noise.stop()
        self.chk.finish()

    # --- bus, clocks and bounds -----------------------------------------------
    async def _wr(self, addr: int, data: int) -> None:
        await self.esrc._wr(addr, data)

    async def _rd(self, addr: int) -> int:
        value = await self.esrc._rd(addr)
        if self.pop_log is not None and addr == ESRC_FIFO_RDATA:
            self.pop_log.append(value)
        return value

    def _now(self) -> int:
        return self.noise.clk

    def _period(self) -> int:
        return self.setup.period()

    def _fill_bound(self) -> int:
        """16 x the clean fill time, or the strobe cap before the first fill."""
        if self.fill_clk is not None:
            return LAT_FACTOR * self.fill_clk
        return FILL_STROBE_CAP * self._period()

    def _word_bound(self) -> int:
        """16 x the fill time per word (the resume latency bound)."""
        if self.fill_clk is not None:
            return LAT_FACTOR * max(1, self.fill_clk // DEPTH)
        return FILL_STROBE_CAP * self._period()

    def _release_injects(self) -> None:
        dut = cocotb.top
        dut.esrc_fifo_parity_inject_i.value = 0
        dut.esrc_fifo_ptr_inject_i.value = 0
        dut.esrc_fifo_inj_fifo.value = INJ_FIFO["main"]

    async def _poll(self, addr: int, getter, pred, bound: int):
        """Reads until pred(getter(value)) holds or bound clocks pass: (ok, value, clocks)."""
        t0 = self._now()
        value = 0
        for _ in range(bound + 1):
            value = await self._rd(addr)
            if pred(getter(value)):
                return True, value, self._now() - t0
            if self._now() - t0 > bound:
                break
        return False, value, self._now() - t0

    async def _level(self) -> int:
        return _get(await self._rd(ESRC_FIFO_STATUS), "FIFO_STATUS", "LEVEL")

    async def _pop_to_empty(self) -> int:
        pops = 0
        for _ in range(DEPTH + 2):
            level = await self._level()
            if level == 0:
                return pops
            for _ in range(level):
                await self._rd(ESRC_FIFO_RDATA)
                pops += 1
        raise AssertionError(f"FIFO_STATUS.LEVEL did not reach 0 after {pops} pops")

    async def _overflow_flag(self) -> int:
        return _get(await self._rd(ESRC_INTR_STATUS), "INTR_STATUS", "FIFO_OVERFLOW")

    async def _fifo_error(self) -> int:
        return _get(await self._rd(ESRC_INTR_STATUS), "INTR_STATUS", "FIFO_ERROR")

    async def _fifo_pass(self, bits: int) -> None:
        """Pulse the esrc_fifo_pass bits of a check that passed (FIFO_PASS_HOLD_CLKS)."""
        if set_esrc_fifo_pass(bits, self.logger):
            await ClockCycles(cocotb.top.clk_i, FIFO_PASS_HOLD_CLKS)
            set_esrc_fifo_pass(0, self.logger)
            await RisingEdge(cocotb.top.clk_i)

    async def _next_word(self) -> bool:
        """Wait for the next stream word, at most the per-word bound; True when one came."""
        w0 = self.tap.words
        bound = self._word_bound()
        t0 = self._now()
        while self.tap.words == w0 and self._now() - t0 <= bound:
            await RisingEdge(cocotb.top.clk_i)
        return self.tap.words > w0

    async def _noerr(self, leg: str) -> None:
        err = await self._fifo_error()
        self.noerr_legs += 1
        self.chk.ok("FIFO-NOERR", err == 0, leg=leg, fifo_error=err)

    # --- set-up -----------------------------------------------------------------
    async def _trng_reset(self) -> int:
        return await self.setup.trng_reset(
            balanced=self.plan.balanced, before_release=self._release_injects
        )

    async def _setup(self, *, ext_sclk: bool = False) -> None:
        close_graded_window(self.logger)
        mark = await self._trng_reset()
        if ext_sclk:
            # entropy_source.adoc RING_OSC_CTRL: a clear bit selects the external sample
            # clock; the source of a lane changes only while its generator is disabled.
            await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE", ENABLE=0))
            await self._wr(ESRC_RING_OSC_CTRL, _val("RING_OSC_CTRL", SAMPLE_CLK_SELECT=0))
            await self._wr(ESRC_RING_OSC_ENABLE, _val("RING_OSC_ENABLE"))
        await self._wr(ESRC_INTR_ENABLE, INTR_ENABLE_ALL)
        await self._wr(ESRC_ALERT_THRESHOLD, _val("ALERT_THRESHOLD", THRESHOLD=0))
        await SepEsrcCleanStart(self, self.noise, self.plan.balanced, window=WINDOW).run(
            release_mark=mark
        )
        self.p = await self.setup.measure_period(self.chk)
        await self.setup.wait_boot_done(self.esrc, WINDOW)

    # --- fill leg (steps 2-7) -------------------------------------------------------
    async def _fill_leg(self) -> bool:
        plan = self.plan
        bound = self._fill_bound()
        fill_w0 = self.tap.words
        self.tap.mark_gaps()
        t0 = self._now()
        samples: list[tuple[int, int, int]] = []
        ptr_bad = 0
        part_reads = 0
        early_overflow = 0
        full = False
        while self._now() - t0 <= bound:
            # LEVEL only rises here, so a LEVEL below 64 after the flag read shows that no
            # write was discarded before it.
            flags = await self._rd(ESRC_INTR_STATUS)
            lvl, wp, rp = _status(await self._rd(ESRC_FIFO_STATUS))
            samples.append((lvl, wp, rp))
            if lvl < DEPTH:
                part_reads += 1
                early_overflow += _get(flags, "INTR_STATUS", "FIFO_OVERFLOW")
            ptr_bad += ((wp - rp) % PTR_MOD) != (lvl % PTR_MOD)
            if lvl == DEPTH:
                full = True
                break
            for _ in range(plan.idle_reads):
                await self._rd(ESRC_MAIN_SM_STATUS)
        fill = self._now() - t0
        fill_words, fill_gap = self.tap.words - fill_w0, self.tap.max_gap
        if not full:
            self.chk.ok(
                "FIFO-FILL",
                False,
                level_max=max(s[0] for s in samples),
                reason=f"timeout:level64 bound={bound}",
            )
            return False
        self.fill_clk = max(1, fill)
        self.chk.info("FIFO-FILL-REF", clean=self.fill_clk, bound=LAT_FACTOR * self.fill_clk)
        ok, intr, _ = await self._poll(
            ESRC_INTR_STATUS, lambda v: v & INTR_FIFO_OVERFLOW, bool, self._fill_bound()
        )
        overflow = _get(intr, "INTR_STATUS", "FIFO_OVERFLOW")
        plateau_bad = 0
        full_ptrs = samples[-1][1:]
        t1 = self._now()
        while self._now() - t1 <= self.fill_clk:
            lvl, wp, rp = _status(await self._rd(ESRC_FIFO_STATUS))
            samples.append((lvl, wp, rp))
            plateau_bad += lvl != DEPTH or (wp, rp) != full_ptrs
            ptr_bad += ((wp - rp) % PTR_MOD) != (lvl % PTR_MOD)
        # Stream words in a window of STREAM_WINDOW_GAPS x the longest gap between stream
        # words of the fill, with LEVEL held at 64. Control: the fill offered at least two
        # words, so every window of that length inside the fill held at least one word.
        window_clk = STREAM_WINDOW_GAPS * fill_gap
        self.chk.ctrl(
            "FIFO-STREAM-FULL", fill_words >= 2, fill_words=fill_words, fill_max_gap_clk=fill_gap
        )
        w0 = self.tap.words
        await ClockCycles(cocotb.top.clk_i, max(1, window_clk))
        full_window = self.tap.words - w0
        level_after = _status(await self._rd(ESRC_FIFO_STATUS))[0]
        self.chk.ok(
            "FIFO-STREAM-FULL",
            full_window >= 1 and level_after == DEPTH,
            full_window_words=full_window,
            window_clk=window_clk,
            fill_max_gap_clk=fill_gap,
            level_after=level_after,
        )
        first = samples[0][0]
        self.chk.ctrl("FIFO-FILL", first < DEPTH, level_first=first)
        lvl, wp, rp = samples[-1]
        if self.chk.ok(
            "FIFO-FILL",
            ok
            and overflow == 1
            and part_reads >= 1
            and early_overflow == 0
            and ptr_bad == 0
            and plateau_bad == 0,
            level_max=max(s[0] for s in samples),
            overflow=overflow,
            overflow_below_64=early_overflow,
            reads_below_64=part_reads,
            wptr=wp,
            rptr=rp,
            ptr_diff_ok=ptr_bad == 0,
            plateau_bad=plateau_bad,
            samples=len(samples),
            fill_clk=fill,
        ):
            await self._fifo_pass(ESRC_FIFO_PASS_FILL)
        await self._noerr("fill")
        return True

    # --- pop leg (steps 8-11) ---------------------------------------------------------
    async def _pop_leg(self) -> None:
        plan = self.plan
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        enable_rb = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        l0, w0, r0 = _status(await self._rd(ESRC_FIFO_STATUS))
        prev = (l0, w0, r0)
        bad = 0
        for i in range(plan.k):
            await self._rd(ESRC_FIFO_RDATA)
            if i == 0:
                # Counted from the first pop: a word offered on a full FIFO is
                # discarded whatever ENABLE holds.
                tap0 = self.tap.words
            cur = _status(await self._rd(ESRC_FIFO_STATUS))
            bad += cur != (prev[0] - 1, prev[1], (prev[2] + 1) % PTR_MOD)
            prev = cur
        # The stream port offers words whatever FIFO_CTRL.ENABLE is (architecture.adoc:151):
        # the window stays open until one word is offered, and then LEVEL and WPTR must hold.
        bound = self._word_bound()
        t0 = self._now()
        while self.tap.words == tap0 and self._now() - t0 <= bound:
            await self._rd(ESRC_FIFO_STATUS)
        offered = self.tap.words - tap0
        cur = _status(await self._rd(ESRC_FIFO_STATUS))
        bad += cur != prev
        prev = cur
        self.chk.ctrl(
            "FIFO-POP",
            enable_rb == 0 and offered >= 1,
            enable_rb=enable_rb,
            offered=offered,
            wait_bound=bound,
        )
        l1, w1, r1 = prev
        if self.chk.ok(
            "FIFO-POP",
            bad == 0,
            pops=plan.k,
            level_start=l0,
            level_end=l1,
            rptr_delta=(r1 - r0) % PTR_MOD,
            wptr_delta=(w1 - w0) % PTR_MOD,
            bad_pops=bad,
        ):
            await self._fifo_pass(ESRC_FIFO_PASS_POP)
        await self._pop_to_empty()
        await self._rd(ESRC_FIFO_RDATA)  # one read while empty (data undefined, not graded)
        intr = await self._rd(ESRC_INTR_STATUS)
        ovf = _get(intr, "INTR_STATUS", "FIFO_OVERFLOW")
        udf = _get(intr, "INTR_STATUS", "FIFO_UNDERFLOW")
        self.chk.ctrl("FIFO-FLAGS", ovf == 1 and udf == 1, overflow=ovf, underflow=udf)
        await self._noerr("pop")
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_OVERFLOW | INTR_FIFO_UNDERFLOW)
        after = await self._rd(ESRC_INTR_STATUS)
        ovf_after = _get(after, "INTR_STATUS", "FIFO_OVERFLOW")
        udf_after = _get(after, "INTR_STATUS", "FIFO_UNDERFLOW")
        self.chk.ok(
            "FIFO-FLAGS-CLEAR",
            ovf_after == 0 and udf_after == 0,
            overflow=ovf_after,
            underflow=udf_after,
        )

    # --- resume leg (step 12) ---------------------------------------------------------
    async def _resume_leg(self) -> None:
        l0 = await self._level()
        self.chk.ctrl("FIFO-RESUME", l0 == 0, level_before=l0)
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        bound = self._word_bound()
        ok, v, clocks = await self._poll(
            ESRC_FIFO_STATUS, lambda x: _get(x, "FIFO_STATUS", "LEVEL"), lambda x: x > 0, bound
        )
        fields = {"level_rises": ok, "level": _status(v)[0], "clk": clocks}
        if not ok:
            fields["reason"] = f"timeout:level bound={bound}"
        self.chk.ok("FIFO-RESUME", ok and l0 == 0, **fields)
        await self._noerr("resume")

    # --- live pop leg (step 13) -------------------------------------------------------------------
    async def _steer(self, target: int) -> int:
        """With ENABLE = 1, pop or wait for stream words until LEVEL reads ``target``.

        Pops only the words above ``target`` that a LEVEL read showed, so it never
        reads an empty FIFO. Returns the last LEVEL read.
        """
        level = await self._level()
        for _ in range(4 * DEPTH):
            if level == target:
                break
            if level > target:
                for _ in range(level - target):
                    await self._rd(ESRC_FIFO_RDATA)
            elif not await self._next_word():
                break
            level = await self._level()
        return level

    async def _quiet(self) -> bool:
        """Wait until LIVE_QUIET_CLK clocks pass with no stream word; True when they did."""
        last = self.tap.words
        quiet = 0
        for _ in range(DEPTH * LIVE_QUIET_CLK):
            await RisingEdge(cocotb.top.clk_i)
            if self.tap.words != last:
                last, quiet = self.tap.words, 0
                continue
            quiet += 1
            if quiet >= LIVE_QUIET_CLK:
                return True
        return False

    async def _open_recorded(self) -> dict[str, int]:
        """Drain, clear FIFO_OVERFLOW, record the stream and write ENABLE = 1.

        With no stream word between the start of the recording and the write response, the
        first recorded word is the first word that the FIFO accepts.
        """
        for tries in range(1, LIVE_TRIES + 1):
            self.tap.recording = False
            await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
            await self._pop_to_empty()
            await self._wr(ESRC_INTR_STATUS, INTR_FIFO_OVERFLOW)
            overflow = await self._overflow_flag()
            await self._next_word()
            await self._quiet()
            self.tap.record = []
            self.tap.recording = True
            await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
            early = len(self.tap.record)
            if early == 0:
                break
        return {"words_before_enable": early, "tries": tries, "overflow_before": overflow}

    async def _close_recorded(self) -> int:
        """Write ENABLE = 0 and stop the recording; the words recorded during the write."""
        n = len(self.tap.record)
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        self.tap.recording = False
        return len(self.tap.record) - n

    async def _live_window(self, hold: bool, pop_at: int | None = None) -> dict | None:
        """Read A, one pop, (``hold``: the next word and a quiet stream), read B.

        ``pop_at`` is the clock on which the pop access starts. Returns None without a
        pop when read A shows LEVEL 0.
        """
        a0 = self.tap.words
        la, wa, ra = _status(await self._rd(ESRC_FIFO_STATUS))
        a1 = self.tap.words
        if la == 0:
            return None
        while pop_at is not None and self._now() < pop_at:
            await RisingEdge(cocotb.top.clk_i)
        start = self._now()
        p0 = self.tap.words
        await self._rd(ESRC_FIFO_RDATA)
        in_pop = self.tap.words - p0
        pop_clk = self._now() - start
        if hold and await self._next_word():
            await self._quiet()
        b0 = self.tap.words
        lb, wb, rb = _status(await self._rd(ESRC_FIFO_STATUS))
        b1 = self.tap.words
        t = b0 - a1
        return {
            "l_a": la,
            "l_b": lb,
            "t": t,
            "rptr_delta": (rb - ra) % PTR_MOD,
            "wptr_delta": (wb - wa) % PTR_MOD,
            "inside_a": a1 - a0,
            "inside_b": b1 - b0,
            "pop_start": start,
            "pop_clk": pop_clk,
            "in_pop": in_pop,
            "graded": a1 == a0 and b1 == b0 and 1 <= la <= LIVE_TOP and la + t <= DEPTH,
        }

    def _live_ok(self, w: dict, enable: int, **fields) -> bool:
        """CHK-FIFO-POP-LIVE: the one pop and the t pushes of a graded window all count."""
        return self.chk.ok(
            "FIFO-POP-LIVE",
            enable == 1
            and w["l_b"] == w["l_a"] - 1 + w["t"]
            and w["rptr_delta"] == 1
            and w["wptr_delta"] == w["t"],
            enable=enable,
            **{k: w[k] for k in ("l_a", "l_b", "t", "rptr_delta", "wptr_delta")},
            level_class=_live_class(w["l_a"]),
            **fields,
        )

    async def _pop_live_leg(self) -> None:
        """CHK-FIFO-POP-LIVE: pops with ENABLE = 1 while the stream writes the FIFO."""
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        enable = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        by_class = dict.fromkeys(LIVE_CLASSES, 0)
        by_kind = dict.fromkeys(LIVE_KINDS, 0)
        skipped = 0

        async def run(live_plan) -> set[tuple[str, str]]:
            nonlocal skipped
            graded: set[tuple[str, str]] = set()
            for target, want in live_plan:
                cell = (_live_class(target), want)
                for _ in range(LIVE_TRIES):
                    if cell in graded:
                        break
                    await self._steer(target)
                    w = await self._live_window(want == "push_pop")
                    if w is None or not w["graded"]:
                        skipped += 1
                        continue
                    kind = "pop_only" if w["t"] == 0 else "push_pop"
                    cls = _live_class(w["l_a"])
                    by_class[cls] += 1
                    by_kind[kind] += 1
                    graded.add((cls, kind))
                    if self._live_ok(w, enable, kind=kind):
                        await self._fifo_pass(ESRC_FIFO_PASS_POP_LIVE)
            return graded

        await run(LIVE_PLAN)
        ctrl0 = await self._rd(ESRC_CTRL)
        await self._wr(ESRC_CTRL, ctrl0 & ~SHA_ON)
        ctrl_rb = await self._rd(ESRC_CTRL)
        wordwise = await run(LIVE_PLAN_WORDWISE)
        self.noise.set_lanes(seeded_lanes(self.plan.seed, DATA_SALT, DATA_PERIOD))
        enable = await self._live_overlap()
        await self._live_full_window(enable)
        await self._wr(ESRC_CTRL, ctrl0)
        self.chk.info("FIFO-POP-LIVE-SKIP", windows=skipped)
        for cls in LIVE_CLASSES:
            self.chk.ctrl("FIFO-POP-LIVE", by_class[cls] > 0, level_class=cls, graded=by_class[cls])
        for kind in LIVE_KINDS:
            self.chk.ctrl("FIFO-POP-LIVE", by_kind[kind] > 0, kind=kind, graded=by_kind[kind])
        for cls, kind in ((_live_class(t), k) for t, k in LIVE_PLAN_WORDWISE):
            self.chk.ctrl(
                "FIFO-POP-LIVE",
                (cls, kind) in wordwise and ctrl_rb & SHA_ON == 0,
                level_class=cls,
                kind=kind,
                whitening_off=ctrl_rb & SHA_ON == 0,
                ctrl_rb=f"0x{ctrl_rb:08x}",
            )

    async def _live_overlap(self) -> int:
        """CHK-FIFO-POP-LIVE kind=overlap: a stream word on each clock of the pop access.

        With whitening off the words come at a constant gap, so the next word is due one
        gap after the last. ``lead`` is the number of clocks from the start of the pop
        access to that word. The sweep starts with the word before the access and ends
        with the word after it, so one of its windows has the word on the clock that
        moves the read pointer.

        CHK-FIFO-POP-LIVE-DATA: the FIFO opens empty and never fills, so the popped words of
        the whole leg are the stream words in order. A word inside the pop access differs
        from the word DEPTH before it, which its entry held, so a write that does not land
        shows. Returns the ENABLE readback of the restart after the drain.
        """
        opened = await self._open_recorded()
        self.pop_log = []
        rec = self.tap.record
        enable = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        for _ in range(2 * DEPTH):
            if len(rec) >= DEPTH or not await self._next_word():
                break
            await self._steer(LIVE_MID)
        inside: dict[int, bool] = {}
        pop_clks: set[int] = set()
        for lead in range(-OVERLAP_MARGIN, OVERLAP_LEAD_MAX + 1):
            for _ in range(LIVE_TRIES):
                await self._steer(LIVE_MID)
                await self._next_word()
                prev = self.tap.last_clk
                await self._next_word()
                due = 2 * self.tap.last_clk - prev
                w = await self._live_window(False, pop_at=due - lead)
                on_time = w and w["pop_start"] == due - lead and self.tap.last_clk == due
                fresh = len(rec) > DEPTH and rec[-1] != rec[-1 - DEPTH]
                if on_time and (w["in_pop"] == 0 or (w["graded"] and fresh)):
                    break
            else:
                continue
            inside[lead] = w["in_pop"] == 1
            if inside[lead]:
                pop_clks.add(w["pop_clk"])
                if self._live_ok(w, enable, kind="overlap", lead=lead):
                    await self._fifo_pass(ESRC_FIFO_PASS_POP_LIVE)
            elif any(inside.values()):
                break
        leads = [lead for lead, hit in inside.items() if hit] or [0]
        first, last = leads[0], leads[-1]
        self.chk.ctrl(
            "FIFO-POP-LIVE",
            leads == list(range(first, last + 1))
            and inside.get(first - 1) is False
            and inside.get(last + 1) is False
            and len(pop_clks) == 1,
            kind="overlap",
            first_lead=first,
            last_lead=last,
            windows=sum(inside.values()),
            pop_clk=sorted(pop_clks),
        )
        await self._next_word()
        await self._quiet()
        closing = await self._close_recorded()
        await self._pop_to_empty()
        popped, self.pop_log = self.pop_log, None
        overflow = await self._overflow_flag()
        self.chk.ctrl(
            "FIFO-POP-LIVE-DATA",
            opened["words_before_enable"] == 0
            and opened["overflow_before"] == 0
            and closing == 0
            and len(rec) > DEPTH,
            **opened,
            words_in_disable=closing,
            recorded=len(rec),
        )
        bad = next((i for i, (p, r) in enumerate(zip(popped, rec)) if p != r), "none")
        self.chk.ok(
            "FIFO-POP-LIVE-DATA",
            popped == rec and overflow == 0,
            popped=len(popped),
            recorded=len(rec),
            first_mismatch=bad,
            fifo_overflow=overflow,
        )
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        return _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")

    async def _live_full_window(self, enable: int) -> None:
        """CHK-FIFO-POP-LIVE-FULL: one pop from a full FIFO while the stream runs.

        A try steers LEVEL to 64, takes read A and waits for one stream word, which the
        full FIFO discards, so FIFO_OVERFLOW reads 1. The clear and the pop follow that
        word at once, so the window between them is two register accesses, shorter
        than the gap to the next word. A window is taken when no stream word comes from
        the clear's response to the pop response, FIFO_OVERFLOW reads back 0 after the
        pop, and exactly LIVE_FULL_WORDS words come from the pop response to the last
        read, so the first fills the freed entry and the second is the one discard.
        """
        level = la = lb = wa = wb = ra = rb = 0
        ovf_set = 0
        ovf_clr = ovf = 1
        before = words = 0
        tries = 0
        taken = False
        while not taken and tries < LIVE_TRIES:
            tries += 1
            ovf_set = words = 0
            level = await self._steer(DEPTH)
            la, wa, ra = _status(await self._rd(ESRC_FIFO_STATUS))
            if level != DEPTH or la != DEPTH or not await self._next_word():
                continue
            ovf_set = await self._overflow_flag()
            if ovf_set != 1:
                continue
            await self._wr(ESRC_INTR_STATUS, INTR_FIFO_OVERFLOW)
            w_clr = self.tap.words
            await self._rd(ESRC_FIFO_RDATA)
            w_pop = self.tap.words
            ovf_clr = await self._overflow_flag()
            before = w_pop - w_clr
            if ovf_clr or before:
                continue
            while self.tap.words - w_pop < LIVE_FULL_WORDS:
                if not await self._next_word():
                    break
            lb, wb, rb = _status(await self._rd(ESRC_FIFO_STATUS))
            ovf = await self._overflow_flag()
            words = self.tap.words - w_pop
            taken = words == LIVE_FULL_WORDS
        self.chk.ctrl(
            "FIFO-POP-LIVE-FULL",
            taken,
            steer_level=level,
            l_a=la,
            overflow_set=ovf_set,
            overflow_clear=ovf_clr,
            words_before_pop=before,
            words_after_pop=words,
            tries=tries,
            word_bound=self._word_bound(),
        )
        if taken and self.chk.ok(
            "FIFO-POP-LIVE-FULL",
            enable == 1
            and lb == DEPTH
            and (rb - ra) % PTR_MOD == 1
            and (wb - wa) % PTR_MOD == 1
            and ovf == 1,
            enable=enable,
            l_a=la,
            l_b=lb,
            rptr_delta=(rb - ra) % PTR_MOD,
            wptr_delta=(wb - wa) % PTR_MOD,
            overflow_set=ovf_set,
            overflow_clear=ovf_clr,
            words_before_pop=before,
            words_after_pop=words,
            fifo_overflow=ovf,
            level_class="64",
            kind="push_pop",
        ):
            await self._fifo_pass(ESRC_FIFO_PASS_POP_LIVE)
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_OVERFLOW)

    # --- order leg (steps 14-16) --------------------------------------------------------
    async def _order_leg(self) -> None:
        opened = await self._open_recorded()
        rec = self.tap.record
        bound = self._fill_bound()
        ok, _, _ = await self._poll(
            ESRC_FIFO_STATUS,
            lambda x: _get(x, "FIFO_STATUS", "LEVEL"),
            lambda x: x == DEPTH,
            bound,
        )
        ovf_full = await self._overflow_flag()
        n_full = len(rec)
        fresh = False
        for _ in range(LIVE_TRIES):
            if fresh or not ok or not await self._next_word():
                break
            await self._quiet()
            fresh = len(rec) > DEPTH and rec[-1] not in rec[:DEPTH]
        ovf_end = await self._overflow_flag()
        closing = await self._close_recorded()
        if not ok:
            self.chk.ok("FIFO-ORDER", False, words=0, reason=f"timeout:level64 bound={bound}")
            return
        popped = [await self._rd(ESRC_FIFO_RDATA) for _ in range(DEPTH)]
        distinct = len(set(rec[:DEPTH]))
        self.chk.ctrl(
            "FIFO-ORDER",
            opened["words_before_enable"] == 0
            and opened["overflow_before"] == 0
            and distinct >= ORDER_MIN_DISTINCT
            and n_full == DEPTH
            and fresh
            and ovf_end == 1
            and closing == 0,
            **opened,
            distinct_words=distinct,
            words_at_64=n_full,
            discarded=len(rec) - DEPTH,
            last_discarded_is_new=fresh,
            overflow_after_discard=ovf_end,
            words_in_disable=closing,
        )
        equal = popped == rec[:DEPTH]
        bad = next((i for i, (p, r) in enumerate(zip(popped, rec)) if p != r), "none")
        self.chk.ok(
            "FIFO-ORDER",
            equal and ovf_full == 0,
            words=DEPTH,
            equal_order=equal,
            first_mismatch=bad,
            overflow_at_64=ovf_full,
            recorded=len(rec),
        )
        await self._noerr("order")

    # --- churn leg (steps 17-20) --------------------------------------------------------
    async def _churn_leg(self) -> None:
        plan = self.plan
        c = plan.c_word
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        await self._pop_to_empty()
        await self._wr(ESRC_DECORRELATOR_CTRL, _val("DECORRELATOR_CTRL", BYPASS=BYPASS_ALL))
        await self._wr(
            ESRC_DECORRELATOR_MASK, _val("DECORRELATOR_MASK", ENTROPY_BYTE_MASK=plan.churn_mask)
        )
        await self._wr(ESRC_CTRL, _val("CTRL", BYPASS_ENTROPY_COMPRESSOR=1))
        self.noise.set_lanes([Stuck(1)] * NUM_LANES)
        self.tap.record = []
        self.tap.recording = True
        bound = self._fill_bound()
        t0 = self._now()
        settled = False
        while self._now() - t0 <= bound:
            last = self.tap.last(CHURN_SETTLE_WORDS)
            if len(last) == CHURN_SETTLE_WORDS and all(w == c for w in last):
                settled = True
                break
            await RisingEdge(cocotb.top.clk_i)
        self.tap.recording = False
        self.chk.ctrl("FIFO-CHURN-C", settled, c=f"0x{c:08x}", settle_bound=bound)
        if not settled:
            self.chk.ok("FIFO-CHURN", False, reason=f"timeout:constant_word bound={bound}")
            await self._noerr("churn")
            return
        on = await self._fill_and_pop(churn=1)
        off = None
        if on is not None:
            await self._pop_to_empty()
            off = await self._fill_and_pop(churn=0)
        pairs = 0
        bad = 0
        if on is not None:
            for k in range(CHURN_DISTANCE, DEPTH):
                pairs += 1
                bad += (on[k] ^ on[k - CHURN_DISTANCE]) != c
            self.chk.info(
                "FIFO-CHURN-FIRST32",
                c=f"0x{c:08x}",
                words_xor_c=",".join(f"0x{on[k] ^ c:08x}" for k in range(CHURN_DISTANCE)),
            )
        ctrl_ok = off is not None and all(w == c for w in off)
        self.chk.ctrl("FIFO-CHURN", ctrl_ok, ctrl_churn_off_words_equal_c=ctrl_ok)
        fields = {
            "pairs": pairs,
            "c": f"0x{c:08x}",
            "mismatches": bad,
            "ctrl_churn_off_words_equal_c": ctrl_ok,
        }
        if on is None:
            fields["reason"] = f"timeout:level64 bound={self._fill_bound()}"
        if self.chk.ok("FIFO-CHURN", on is not None and pairs > 0 and bad == 0, **fields):
            await self._fifo_pass(ESRC_FIFO_PASS_CHURN)
        await self._noerr("churn")

    async def _fill_and_pop(self, *, churn: int) -> list[int] | None:
        """ENABLE = 1 with the churn bit, poll LEVEL 64, ENABLE = 0, pop 64 words."""
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1, ENTROPY_CHURN_ENABLE=churn))
        bound = self._fill_bound()
        ok, _, _ = await self._poll(
            ESRC_FIFO_STATUS,
            lambda x: _get(x, "FIFO_STATUS", "LEVEL"),
            lambda x: x == DEPTH,
            bound,
        )
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0, ENTROPY_CHURN_ENABLE=churn))
        if not ok:
            return None
        return [await self._rd(ESRC_FIFO_RDATA) for _ in range(DEPTH)]

    async def _intr_test_ctrl(self) -> None:
        """Control of CHK-FIFO-NOERR: INTR_TEST.FIFO_ERROR sets the bit, W1C clears it."""
        await self._wr(ESRC_INTR_TEST, INTR_FIFO_ERROR)
        set_v = await self._fifo_error()
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR)
        clr_v = await self._fifo_error()
        self.chk.ctrl(
            "FIFO-NOERR",
            set_v == 1 and clr_v == 0 and self.noerr_legs > 0,
            intr_test_sets=set_v,
            w1c=clr_v,
            legs=self.noerr_legs,
        )

    # --- live causes with the interrupt masked ------------------------------------------
    def _pic16(self) -> int:
        vec = self.rd_known(cocotb.top.sep_internal_interrupts_probe_o, mask=1 << IRQ_AGG_IDX)
        return (vec >> IRQ_AGG_IDX) & 1

    async def _set_enable(self, value: int) -> int:
        await self._wr(ESRC_INTR_ENABLE, value)
        return await self._rd(ESRC_INTR_ENABLE) & INTR_ENABLE_ALL

    async def _overflow(self) -> tuple[bool, dict]:
        """One stream word offered while LEVEL reads 64 before and after it."""
        l0 = await self._level()
        w0 = self.tap.words
        bound = self._word_bound()
        t0 = self._now()
        while self.tap.words == w0 and self._now() - t0 <= bound:
            await RisingEdge(cocotb.top.clk_i)
        offered = self.tap.words - w0
        l1 = await self._level()
        live = l0 == DEPTH and offered >= 1 and l1 == DEPTH
        return live, {"level_before": l0, "words_offered": offered, "level_after": l1}

    async def _underflow(self) -> tuple[bool, dict]:
        """One FIFO_RDATA read while LEVEL reads 0 before and after it."""
        l0 = await self._level()
        await self._rd(ESRC_FIFO_RDATA)
        l1 = await self._level()
        return l0 == 0 and l1 == 0, {"level_before": l0, "level_after": l1}

    async def _live_line(self, cause: str) -> None:
        """CTRL-ESRC-LIVE-LINE: INTR_TEST.PERSISTENT_FAILURE with its enable raises source 16."""
        en = await self._set_enable(INTR_PF)
        await self._wr(ESRC_INTR_TEST, INTR_PF)
        st = await self._rd(ESRC_INTR_STATUS)
        pic = self._pic16()
        await self._wr(ESRC_INTR_STATUS, INTR_PF)
        self.chk.ctrl(
            "ESRC-LIVE-LINE",
            en == INTR_PF and st & INTR_PF and pic == 1,
            after=cause,
            intr_enable=f"0x{en:08x}",
            intr_status=f"0x{st:08x}",
            vector_bit15=pic,
        )

    async def _cause_legs(self, cause: str, bm: int, drive) -> None:
        en = await self._set_enable(0)
        live, fields = await drive()
        pic = self._pic16()
        self.chk.ok(
            "ESRC-LIVE-MASKED",
            live and en == 0 and pic == 0,
            cause=cause,
            intr_enable=f"0x{en:08x}",
            vector_bit15=pic,
            **fields,
        )
        await self._live_line(cause)
        en = await self._set_enable(bm)
        await self._wr(ESRC_INTR_STATUS, bm)
        # Underflow has no cause between the clear and the next FIFO_RDATA read; the
        # producer can overflow the full FIFO again before this read.
        cleared = await self._rd(ESRC_INTR_STATUS) & bm
        pic_cleared = self._pic16()
        live, fields = await drive()
        st = await self._rd(ESRC_INTR_STATUS)
        pic = self._pic16()
        self.chk.ctrl(
            "ESRC-LIVE-CAUSE",
            live
            and en == bm
            and st & bm
            and (bm != INTR_FIFO_UNDERFLOW or (cleared == 0 and pic_cleared == 0)),
            cause=cause,
            intr_enable=f"0x{en:08x}",
            cleared=int(bool(cleared)),
            vector_bit15_cleared=pic_cleared,
            intr_status=f"0x{st:08x}",
            **fields,
        )
        self.chk.ok(
            "ESRC-LIVE-PIC16",
            pic == 1,
            cause=cause,
            intr_enable=f"0x{en:08x}",
            intr_status=f"0x{st:08x}",
            vector_bit15=pic,
        )

    async def _live_cause_leg(self) -> None:
        """Overflow with the producer running into a full FIFO, then underflow once empty."""
        await self._setup()
        await self._poll(
            ESRC_FIFO_STATUS,
            lambda x: _get(x, "FIFO_STATUS", "LEVEL"),
            lambda x: x == DEPTH,
            self._fill_bound(),
        )
        await self._cause_legs("FIFO_OVERFLOW", INTR_FIFO_OVERFLOW, self._overflow)
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        await self._pop_to_empty()
        await self._cause_legs("FIFO_UNDERFLOW", INTR_FIFO_UNDERFLOW, self._underflow)

    async def _trng_reset_leg(self) -> None:
        """A TRNG reset with ENABLE = 1, LEVEL >= H and the producer live empties the FIFO."""
        plan = self.plan
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        enable = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        held_ok, _, _ = await self._poll(
            ESRC_FIFO_STATUS,
            lambda x: _get(x, "FIFO_STATUS", "LEVEL"),
            lambda x: x >= plan.held,
            self._fill_bound(),
        )
        await self._rd(ESRC_FIFO_RDATA)
        w0 = self.tap.words
        await self._next_word()
        pre = _status(await self._rd(ESRC_FIFO_STATUS))
        words_pre = self.tap.words - w0
        await self._trng_reset()
        w2 = self.tap.words
        post = _status(await self._rd(ESRC_FIFO_STATUS))
        words_post = self.tap.words - w2
        boot_done = _get(await self._rd(ESRC_MAIN_SM_STATUS), "MAIN_SM_STATUS", "BOOT_PHASE_DONE")
        enable_post = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        self.chk.ctrl(
            "FIFO-TRNG-RESET",
            enable == 1
            and held_ok
            and plan.held <= pre[0] <= DEPTH - 1
            and pre[1] != 0
            and pre[2] != 0
            and words_pre >= 1
            and words_post == 0
            and boot_done == 0
            and enable_post == 1,
            enable=enable,
            h=plan.held,
            level_pre=pre[0],
            wptr_pre=pre[1],
            rptr_pre=pre[2],
            words_pre=words_pre,
            words_post=words_post,
            boot_phase_done=boot_done,
            enable_post=enable_post,
        )
        self.chk.ok(
            "FIFO-TRNG-RESET",
            post == FIFO_STATUS_RESET,
            level=post[0],
            wptr=post[1],
            rptr=post[2],
            exp=FIFO_STATUS_RESET,
            level_pre=pre[0],
        )

    # --- integrity trials (steps 24-44) -------------------------------------------------
    async def _err_alert_obs(self, trial: str) -> None:
        """INFO-FIFO-ERR-ALERT: after a FIFO error, does the FIFO still take a stream word."""
        close_graded_window(self.logger)
        err = await self._fifo_error()
        irq = self._pic16()
        l0, w0, _ = _status(await self._rd(ESRC_FIFO_STATUS))
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        tap0 = self.tap.words
        await self._next_word()
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        offered = self.tap.words - tap0
        l1, w1, _ = _status(await self._rd(ESRC_FIFO_STATUS))
        self.chk.info(
            "FIFO-ERR-ALERT",
            trial=trial,
            fifo_error=err,
            esrc_irq=irq,
            level_before=l0,
            wptr_before=w0,
            words_offered=offered,
            level_after=l1,
            wptr_after=w1,
            fifo_error_after=await self._fifo_error(),
            alert="none-at-sep-boundary",
        )
        open_graded_window(TEST, self.logger)

    async def _hold(self, fill_all: bool = False) -> tuple[bool, int]:
        """Set-up, LEVEL >= H, ENABLE = 0; returns (ok, held count).

        With ``fill_all`` the FIFO first fills to DEPTH and pops down to H, so every
        entry holds a word written after the TRNG reset and a read at any address
        meets a stored parity that matches its data.
        """
        plan = self.plan
        await self._setup()
        target = DEPTH if fill_all else plan.held
        ok, _, _ = await self._poll(
            ESRC_FIFO_STATUS,
            lambda x: _get(x, "FIFO_STATUS", "LEVEL"),
            lambda x: x >= target,
            self._fill_bound(),
        )
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        if fill_all:
            for _ in range(DEPTH - plan.held):
                await self._rd(ESRC_FIFO_RDATA)
        return ok, await self._level()

    async def _parity_trial(self) -> None:
        plan = self.plan
        dut = cocotb.top
        ok, held = await self._hold()
        e0 = await self._fifo_error()
        await self._rd(ESRC_FIFO_RDATA)
        e1 = await self._fifo_error()
        open_graded_window(TEST, self.logger)
        dut.esrc_fifo_parity_bit_i.value = plan.parity_bit
        dut.esrc_fifo_parity_inject_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        # No text states whether the parity check waits for the read, so the value
        # before the pop is logged and not graded.
        self.chk.info(
            "FIFO-INTEG-PARITY-PRE-POP",
            fifo_error=await self._fifo_error(),
            reason="time_of_parity_check_before_read_not_stated",
        )
        level_before = await self._level()
        await self._rd(ESRC_FIFO_RDATA)
        e2 = await self._fifo_error()
        level_after = await self._level()
        dut.esrc_fifo_parity_inject_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        popped = level_before == held - 1 and level_after == level_before - 1
        fields = {
            "held": held,
            "parity_bit": plan.parity_bit,
            "pre_error": e0,
            "intact_pop_error": e1,
            "parity_pop_error": e2,
            "level_before_pop": level_before,
            "level_after_pop": level_after,
        }
        if not ok:
            fields["reason"] = f"timeout:held bound={self._fill_bound()}"
        self.chk.ctrl("FIFO-INTEG-PARITY", e2 == 1, parity_pop_error=e2)
        self.chk.ok(
            "FIFO-INTEG-PARITY", ok and e0 == 0 and e1 == 0 and e2 == 1 and popped, **fields
        )
        await self._err_alert_obs("parity")
        before = await self._fifo_error()
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR)
        after = await self._fifo_error()
        self.chk.ctrl("FIFO-INTEG-W1C", before == 1, before=before)
        self.chk.ok("FIFO-INTEG-W1C", before == 1 and after == 0, before=before, after=after)
        close_graded_window(self.logger)

    async def _pointer_trial(self) -> None:
        plan = self.plan
        dut = cocotb.top
        ok, held = await self._hold(fill_all=True)
        e0 = await self._fifo_error()
        t0 = self._now()
        await self._rd(ESRC_FIFO_RDATA)
        clean_pop = max(1, self._now() - t0)
        e1 = await self._fifo_error()
        clean_level = await self._level()
        enable_rb = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        open_graded_window(TEST, self.logger)
        dut.esrc_fifo_ptr_sel_i.value = (POINTERS.index(plan.pointer) << 1) | plan.copy
        dut.esrc_fifo_ptr_bit_i.value = plan.ptr_bit
        dut.esrc_fifo_ptr_inject_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        # Both reads are under the inject: the status may show the forced copy.
        st_inject = _status(await self._rd(ESRC_FIFO_STATUS))
        # The relatch is graded only when FIFO_ERROR sets before any FIFO operation.
        bound = LAT_FACTOR * clean_pop
        held_set, _, set_clk = await self._poll(
            ESRC_INTR_STATUS, lambda v: _get(v, "INTR_STATUS", "FIFO_ERROR"), bool, bound
        )
        # FIFO_UNDERFLOW sets only on a FIFO_RDATA read of the empty FIFO, and none is
        # issued before the clear, so it reads 0 after the clear only if the clear landed.
        await self._wr(ESRC_INTR_TEST, INTR_FIFO_UNDERFLOW)
        udf_set = _get(await self._rd(ESRC_INTR_STATUS), "INTR_STATUS", "FIFO_UNDERFLOW")
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR | INTR_FIFO_UNDERFLOW)
        after = await self._rd(ESRC_INTR_STATUS)
        relatch = _get(after, "INTR_STATUS", "FIFO_ERROR")
        udf_after = _get(after, "INTR_STATUS", "FIFO_UNDERFLOW")
        st_clear = _status(await self._rd(ESRC_FIFO_STATUS))
        landed = udf_set == 1 and udf_after == 0
        still = enable_rb == 0 and st_clear == st_inject
        self.chk.ctrl(
            "FIFO-PTR-W1C",
            (e1 == 0 or not held_set) and landed and still,
            branch="at_once" if held_set else "not_set",
            pre_inject_error=e1,
            set_under_inject=int(held_set),
            set_clk=set_clk if held_set else "none",
            bound=bound,
            udf_set=udf_set,
            udf_after_w1c=udf_after,
            enable_rb=enable_rb,
            status_inject=list(st_inject),
            status_clear=list(st_clear),
        )
        w1c = {
            "set_under_inject": int(held_set),
            "after_w1c": relatch,
            "udf_after_w1c": udf_after,
            "pointer": plan.pointer,
            "copy": plan.copy,
            "bit": plan.ptr_bit,
        }
        if held_set:
            self.chk.ok("FIFO-PTR-W1C", relatch == 1 and landed and still, **w1c)
        else:
            self.chk.obs(
                "FIFO-PTR-W1C",
                **w1c,
                reason="set_timing_of_pointer_copy_mismatch_not_stated",
            )
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        push_enable_rb = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        word_passed = await self._next_word()
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        await self._rd(ESRC_FIFO_RDATA)
        detect, _, clocks = await self._poll(
            ESRC_INTR_STATUS, lambda v: _get(v, "INTR_STATUS", "FIFO_ERROR"), bool, bound
        )
        dut.esrc_fifo_ptr_inject_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        self.chk.ctrl(
            "FIFO-INTEG-PTR",
            e0 == 0
            and e1 == 0
            and held == plan.held
            and clean_level == held - 1
            and push_enable_rb == 1
            and word_passed,
            ctrl_pre_error=e0 | e1,
            held=held,
            level_after_pop=clean_level,
            enable_rb=push_enable_rb,
            word_passed=word_passed,
        )
        fields = {
            "pointer": plan.pointer,
            "copy": plan.copy,
            "bit": plan.ptr_bit,
            "held": held,
            "detect_clk": clocks if detect else "none",
            "clean_pop_clk": clean_pop,
            "bound": bound,
            "fifo_error": int(detect),
            "ctrl_pre_error": e0 | e1,
            "word_passed": word_passed,
        }
        if not detect:
            fields["reason"] = "timeout"
        self.chk.ok(
            "FIFO-INTEG-PTR", ok and detect and word_passed and e0 == 0 and e1 == 0, **fields
        )
        await self._err_alert_obs("pointer")
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR)
        close_graded_window(self.logger)

    # --- pointer reset, empty parity and observe-FIFO integrity legs ----------------------
    async def _ptr_reset(self, fifo: str) -> None:
        """CHK-FIFO-PTR-RESET: a TRNG reset ends a pointer-copy error that outlived its inject."""
        close_graded_window(self.logger)
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR)
        pre = await self._fifo_error()
        await self._trng_reset()
        post = await self._fifo_error()
        self.chk.ctrl("FIFO-PTR-RESET", pre == 1, fifo=fifo, pre_reset_error=pre)
        self.chk.ok(
            "FIFO-PTR-RESET",
            pre == 1 and post == 0,
            fifo=fifo,
            pre_reset_error=pre,
            fifo_error=post,
        )

    async def _ptr_error(self) -> None:
        """Set the secondary copy of the drawn pointer apart from the primary, then release."""
        dut = cocotb.top
        dut.esrc_fifo_ptr_sel_i.value = (POINTERS.index(self.plan.pointer) << 1) | OBS_PTR_COPY
        dut.esrc_fifo_ptr_bit_i.value = self.plan.ptr_bit
        dut.esrc_fifo_ptr_inject_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        dut.esrc_fifo_ptr_inject_i.value = 0
        await ClockCycles(dut.clk_i, 2)

    async def _error_after_w1c(self) -> int:
        """FIFO_ERROR after its write-one clear: 1 while an error is present."""
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR)
        return await self._fifo_error()

    async def _ptr_block_main(self, case: str) -> None:
        """CHK-FIFO-PTR-BLOCK fifo=main: a stream word and a pop under a pointer error."""
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_OVERFLOW)
        ovf_before = _get(await self._rd(ESRC_INTR_STATUS), "INTR_STATUS", "FIFO_OVERFLOW")
        err_before = await self._error_after_w1c()
        before = _status(await self._rd(ESRC_FIFO_STATUS))
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        enable_rb = _get(await self._rd(ESRC_FIFO_CTRL), "FIFO_CTRL", "ENABLE")
        offered = await self._next_word()
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        after_push = _status(await self._rd(ESRC_FIFO_STATUS))
        ovf = _get(await self._rd(ESRC_INTR_STATUS), "INTR_STATUS", "FIFO_OVERFLOW")
        await self._rd(ESRC_FIFO_RDATA)
        after_pop = _status(await self._rd(ESRC_FIFO_STATUS))
        err_after = await self._error_after_w1c()
        level = before[0]
        self.chk.ctrl(
            "FIFO-PTR-BLOCK",
            err_before == 1
            and err_after == 1
            and ovf_before == 0
            and enable_rb == 1
            and offered
            and level in PTR_BLOCK_LEVELS[case],
            fifo="main",
            case=case,
            error_before=err_before,
            error_after=err_after,
            overflow_before=ovf_before,
            enable_rb=enable_rb,
            word_offered=offered,
            level=level,
        )
        self.chk.ok(
            "FIFO-PTR-BLOCK",
            after_push == before
            and after_pop == before
            and (level > DEPTH or ovf == int(level == DEPTH)),
            fifo="main",
            case=case,
            before=before,
            after_push=after_push,
            after_pop=after_pop,
            fifo_overflow=ovf,
            overflow_graded=level <= DEPTH,
        )

    async def _ptr_part_leg(self) -> None:
        """CHK-FIFO-PTR-BLOCK case=part: the FIFO holds H words, then the pointer error."""
        await self._hold()
        await self._ptr_error()
        await self._ptr_block_main("part")

    async def _ptr_full_leg(self) -> None:
        """CHK-FIFO-PTR-BLOCK case=full: the drained FIFO fills to 64, then the pointer error."""
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=1))
        await self._poll(
            ESRC_FIFO_STATUS,
            lambda x: _get(x, "FIFO_STATUS", "LEVEL"),
            lambda x: x == DEPTH,
            self._fill_bound(),
        )
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        await self._ptr_error()
        await self._ptr_block_main("full")

    async def _biw_words_pass(self, bound: int) -> int:
        """Changes of SHA256_STATUS.INPUT_COUNT seen, at most BIW_COUNT_CHANGES or bound clocks."""
        t0 = self._now()
        changes = 0
        last = None
        while changes < BIW_COUNT_CHANGES and self._now() - t0 <= bound:
            count = _get(await self._rd(ESRC_SHA256_STATUS), "SHA256_STATUS", "INPUT_COUNT")
            changes += last is not None and count != last
            last = count
        return changes

    async def _ptr_block_obs(self, fifo: str, push_clk: int) -> None:
        """CHK-FIFO-PTR-BLOCK fifo=biw|noise: a capture window and a pop under a pointer error."""
        err_before = await self._error_after_w1c()
        before = await self._obs_status(fifo)
        await self._obs_capture(fifo, 1)
        raw_enable_rb = await self._obs_capture_rb(fifo)
        if fifo == "biw":
            changes = await self._biw_words_pass(LAT_FACTOR * push_clk)
            live = {"input_count_changes": changes}
            word_ok = changes == BIW_COUNT_CHANGES
        else:
            await ClockCycles(cocotb.top.clk_i, push_clk)
            live = {"window_clk": push_clk, "live_by": "CHK-FIFO-PTR-FLUSH"}
            word_ok = True  # CHK-FIFO-PTR-FLUSH refills in a window of this length
        await self._obs_capture(fifo, 0)
        after_push = await self._obs_status(fifo)
        await self._rd(OBS_FIFOS[fifo][3])
        after_pop = await self._obs_status(fifo)
        err_after = await self._error_after_w1c()
        self.chk.ctrl(
            "FIFO-PTR-BLOCK",
            err_before == 1
            and err_after == 1
            and raw_enable_rb == 1
            and word_ok
            and 1 <= before[0] <= DEPTH - 1,
            fifo=fifo,
            error_before=err_before,
            error_after=err_after,
            raw_enable_rb=raw_enable_rb,
            level=before[0],
            **live,
        )
        self.chk.ok(
            "FIFO-PTR-BLOCK",
            after_push == before and after_pop == before,
            fifo=fifo,
            before=before,
            after_push=after_push,
            after_pop=after_pop,
        )

    async def _ptr_flush(self, push_clk: int) -> None:
        """CHK-FIFO-PTR-FLUSH: a FLUSH ends the pointer error of the raw-noise observe FIFO."""
        err_before = await self._error_after_w1c()
        await self._wr(
            ESRC_NOISE_OBS_CTRL, _val("NOISE_OBS_CTRL", RAW_ENABLE=0, LANE_SEL=0, FLUSH=1)
        )
        err_flushed = await self._error_after_w1c()
        level_flushed = (await self._obs_status("noise"))[0]
        await self._obs_capture("noise", 1)
        await ClockCycles(cocotb.top.clk_i, push_clk)
        await self._obs_capture("noise", 0)
        level_refill = (await self._obs_status("noise"))[0]
        await self._rd(ESRC_NOISE_OBS_RDATA)
        level_pop = (await self._obs_status("noise"))[0]
        err_after = await self._fifo_error()
        self.chk.ctrl("FIFO-PTR-FLUSH", err_before == 1, error_before_flush=err_before)
        self.chk.ok(
            "FIFO-PTR-FLUSH",
            err_flushed == 0
            and level_flushed == 0
            and level_refill >= 1
            and level_pop == level_refill - 1
            and err_after == 0,
            error_after_flush=err_flushed,
            level_after_flush=level_flushed,
            window_clk=push_clk,
            level_refill=level_refill,
            level_after_pop=level_pop,
            error_after_refill=err_after,
        )

    async def _parity_empty(self, fifo: str, status: tuple[int, int, int], pops: int) -> None:
        """INFO-FIFO-PARITY-EMPTY: the parity inject held over a FIFO drained after a wrap."""
        dut = cocotb.top
        self.chk.ctrl(
            "FIFO-PARITY-EMPTY",
            status == (0, 0, 0) and pops >= DEPTH,
            fifo=fifo,
            level=status[0],
            wptr=status[1],
            rptr=status[2],
            pops=pops,
        )
        dut.esrc_fifo_inj_fifo.value = INJ_FIFO[fifo]
        dut.esrc_fifo_parity_bit_i.value = self.plan.parity_bit
        dut.esrc_fifo_parity_inject_i.value = 1
        await ClockCycles(dut.clk_i, PARITY_EMPTY_HOLD_CLK)
        err = await self._fifo_error()
        dut.esrc_fifo_parity_inject_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        self.chk.info(
            "FIFO-PARITY-EMPTY",
            fifo=fifo,
            parity_bit=self.plan.parity_bit,
            fifo_error=err,
            reason="parity_check_of_empty_fifo_not_stated",
        )
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR)

    async def _parity_empty_main(self) -> None:
        """The main FIFO takes 64 words and is drained, then INFO-FIFO-PARITY-EMPTY."""
        ok, _ = await self._hold(fill_all=True)
        pops = DEPTH - self.plan.held + await self._pop_to_empty()
        status = _status(await self._rd(ESRC_FIFO_STATUS))
        await self._parity_empty("main", status if ok else (-1, -1, -1), pops)

    async def _obs_status(self, fifo: str) -> tuple[int, int, int]:
        _, st_addr, st_reg, _ = OBS_FIFOS[fifo]
        value = await self._rd(st_addr)
        return tuple(_get(value, st_reg, f) for f in ("LEVEL", "WPTR", "RPTR"))

    async def _obs_capture(self, fifo: str, raw: int) -> None:
        ctrl_addr = OBS_FIFOS[fifo][0]
        if fifo == "noise":
            await self._wr(ctrl_addr, _val("NOISE_OBS_CTRL", RAW_ENABLE=raw, LANE_SEL=0, FLUSH=0))
        else:
            await self._wr(ctrl_addr, _val("BIW_OBS_CTRL", RAW_ENABLE=raw))

    async def _obs_capture_rb(self, fifo: str) -> int:
        return _get(await self._rd(OBS_FIFOS[fifo][0]), f"{fifo.upper()}_OBS_CTRL", "RAW_ENABLE")

    async def _obs_fill(self, fifo: str, target: int, bound: int) -> tuple[bool, int]:
        """Capture on until LEVEL >= target or bound clocks, then off: (ok, clocks)."""
        _, st_addr, st_reg, _ = OBS_FIFOS[fifo]
        await self._obs_capture(fifo, 1)
        ok, _, clocks = await self._poll(
            st_addr, lambda v: _get(v, st_reg, "LEVEL"), lambda x: x >= target, bound
        )
        await self._obs_capture(fifo, 0)
        return ok, clocks

    async def _obs_integrity_leg(self, fifo: str) -> None:
        """The integrity checks of one observe FIFO.

        CHK-FIFO-OBS-PARITY, INFO-FIFO-PARITY-EMPTY, CHK-FIFO-OBS-PTR, CHK-FIFO-PTR-BLOCK,
        CHK-FIFO-PTR-FLUSH (raw-noise FIFO only) and CHK-FIFO-PTR-RESET.

        Golden: architecture.adoc:190-192 (the observe FIFOs have the parity and
        pointer-pair checks of the main FIFO, and an error in any of the three sets
        INTR_STATUS.FIFO_ERROR), :147 (parity verification on reads) and
        entropy_source.rdl FIFO_ERROR (level intr, write one to clear). The main FIFO
        is drained with its writes off first, so no main FIFO read meets a word.
        """
        plan = self.plan
        dut = cocotb.top
        rd_addr = OBS_FIFOS[fifo][3]
        sel = INJ_FIFO[fifo]
        await self._setup(ext_sclk=fifo == "noise")
        await self._wr(ESRC_FIFO_CTRL, _val("FIFO_CTRL", ENABLE=0))
        await self._pop_to_empty()
        main_level = await self._level()
        cap = self._fill_bound() if fifo == "biw" else DEPTH * OBS_WORD_CAP
        full_ok, fill_clk = await self._obs_fill(fifo, DEPTH, cap)
        word_clk = max(1, fill_clk // DEPTH)
        # Parity: one pop of the corrupted head entry.
        e0 = await self._fifo_error()
        dut.esrc_fifo_inj_fifo.value = sel
        dut.esrc_fifo_parity_bit_i.value = plan.parity_bit
        await RisingEdge(dut.clk_i)
        sel_rb = int(dut.esrc_fifo_inj_fifo.value)
        dut.esrc_fifo_parity_inject_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        self.chk.info(
            "FIFO-OBS-PARITY-PRE-POP",
            fifo=fifo,
            fifo_error=await self._fifo_error(),
            reason="time_of_parity_check_before_read_not_stated",
        )
        level_before = (await self._obs_status(fifo))[0]
        await self._rd(rd_addr)
        e2 = await self._fifo_error()
        level_after = (await self._obs_status(fifo))[0]
        dut.esrc_fifo_parity_inject_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        await self._wr(ESRC_INTR_STATUS, INTR_FIFO_ERROR)
        e3 = await self._fifo_error()
        self.chk.ctrl(
            "FIFO-OBS-PARITY",
            full_ok and sel_rb == sel and main_level == 0 and e0 == 0,
            fifo=fifo,
            sel_rb=sel_rb,
            fill_ok=int(full_ok),
            fill_clk=fill_clk,
            main_level=main_level,
            pre_error=e0,
        )
        self.chk.ok(
            "FIFO-OBS-PARITY",
            e0 == 0 and e2 == 1 and level_after == level_before - 1 and e3 == 0,
            fifo=fifo,
            parity_bit=plan.parity_bit,
            pre_error=e0,
            parity_pop_error=e2,
            level_before_pop=level_before,
            level_after_pop=level_after,
            after_w1c=e3,
        )
        # Drained after 64 pushes and 64 pops: the read pointer is back at entry 0.
        pops = 1 + await self._obs_pop_to_empty(fifo)
        await self._parity_empty(fifo, await self._obs_status(fifo), pops)
        # Pointer: a FIFO that is neither empty nor full, one push window and one pop.
        dut.esrc_fifo_inj_fifo.value = sel
        part_ok, _ = await self._obs_fill(fifo, 2, LAT_FACTOR * OBS_PUSH_WORDS * word_clk)
        part_level = (await self._obs_status(fifo))[0]
        t0 = self._now()
        await self._rd(rd_addr)
        clean_pop = max(1, self._now() - t0)
        level = (await self._obs_status(fifo))[0]
        e4 = await self._fifo_error()
        dut.esrc_fifo_ptr_sel_i.value = (POINTERS.index(plan.pointer) << 1) | OBS_PTR_COPY
        dut.esrc_fifo_ptr_bit_i.value = plan.ptr_bit
        dut.esrc_fifo_ptr_inject_i.value = 1
        await ClockCycles(dut.clk_i, 2)
        push_clk = OBS_PUSH_WORDS * word_clk
        await self._obs_capture(fifo, 1)
        raw_enable_rb = await self._obs_capture_rb(fifo)
        await ClockCycles(dut.clk_i, push_clk)
        await self._obs_capture(fifo, 0)
        await self._rd(rd_addr)
        bound = LAT_FACTOR * clean_pop
        detect, _, clocks = await self._poll(
            ESRC_INTR_STATUS, lambda v: _get(v, "INTR_STATUS", "FIFO_ERROR"), bool, bound
        )
        dut.esrc_fifo_ptr_inject_i.value = 0
        await ClockCycles(dut.clk_i, 2)
        self.chk.ctrl(
            "FIFO-OBS-PTR",
            part_ok
            and int(dut.esrc_fifo_inj_fifo.value) == sel
            and level == part_level - 1
            and 1 <= level <= DEPTH - 1
            and raw_enable_rb == 1
            and e4 == 0,
            fifo=fifo,
            level_before_pop=part_level,
            level_before_inject=level,
            raw_enable_rb=raw_enable_rb,
            pre_error=e4,
        )
        fields = {
            "fifo": fifo,
            "pointer": plan.pointer,
            "copy": OBS_PTR_COPY,
            "bit": plan.ptr_bit,
            "push_clk": push_clk,
            "detect_clk": clocks if detect else "none",
            "clean_pop_clk": clean_pop,
            "bound": bound,
            "fifo_error": int(detect),
        }
        if not detect:
            fields["reason"] = "timeout"
        self.chk.ok("FIFO-OBS-PTR", detect and e4 == 0, **fields)
        await self._ptr_block_obs(fifo, push_clk)
        if fifo == "noise":
            await self._ptr_flush(push_clk)
            await self._ptr_error()
        await self._ptr_reset(fifo)

    async def _obs_pop_to_empty(self, fifo: str) -> int:
        rd_addr = OBS_FIFOS[fifo][3]
        pops = 0
        for _ in range(DEPTH + 2):
            level = (await self._obs_status(fifo))[0]
            if level == 0:
                return pops
            for _ in range(level):
                await self._rd(rd_addr)
                pops += 1
        raise AssertionError(f"{fifo} observe LEVEL did not reach 0 after {pops} pops")
