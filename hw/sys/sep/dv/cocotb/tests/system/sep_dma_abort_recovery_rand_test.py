# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Secure DMA ABORT at a drawn phase, the quiet bus after it and a clean recovery copy.

The DMA abort contract (``secure_dma.adoc``, CONTROL.ABORT, STATUS.ABORTED):
a write of CONTROL.ABORT during a transfer sets STATUS.ABORTED once the
aborted operation drains, so no DMA beat (AR, AW, W or B handshake) follows the
ABORTED rise.
ABORTED clears by write-one-to-clear. A copy after the abort, with no reset,
completes with the right data (``sep-programming.adoc``, DMA).

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense with a PROD image
and zero disable vectors, because the leaf pulses ``rst_ni``. Every abort run
starts from a cold reset; the recovery copy of a run follows with no reset.

Randomization (``SepSeededRng`` from the run seed): chunk size C (1024 to 4096
bytes), chunk count n (2 or more, T = n * C from 4 KiB to 16 KiB), the phase
class of abort run 2 (first transaction, chunk boundary or final transaction;
run 1 is always mid chunk), the abort point inside the class, the source and
destination offsets and guards in the SEP SRAM, the sentinel byte, the source
words and the recovery copy shapes. The reference copy measures its clean time
t_clean (clocks from the end of the first GO write to the STATUS read that
first shows DONE=1, re-GO gaps included). t_clean sets the abort delay only;
it is never an expected value. ``CTRL-DMA-REF-COPY`` passes when the reference
copy reads DONE=1 and ERROR=0 and its destination equals the source words
(``mismatch_words=0``); otherwise it fails the leaf before any abort run.

Abort-run repeats (no grade from a repeated run, each from a cold reset):

* ``busy_at_abort`` = 0 (``dma_busy_probe_o`` on the clock in which the W beat
  of the ABORT write completes on ``s_axi``): ``INFO-DMA-ABORT-REDRAW`` case
  ``not_started`` (larger delay) or ``ended`` (smaller delay); at most
  ``MAX_REDRAW`` repeats, then ``CTRL-MISSING``. Each change is
  t_clean / (10 n), never below 0.
* final-transaction or chunk-boundary class, and the wait ends with DONE or
  CHUNK_DONE, BUSY=0 and ABORTED=0: case ``finished`` (smaller delay), same
  bound.
* the AR beat count k at that W beat is outside the window of the class
  (``INFO-DMA-ABORT-LANDING``): repeat with the delay moved by (target - k)
  times t_clean / N, never below 0; at most ``MAX_LANDING`` repeats, then
  ``CTRL-MISSING``. Windows, with M = C / 4 transactions per chunk, N = T / 4
  and W = max(4, M / 20): first transaction 1 <= k <= W; mid chunk
  W < k < M - W; chunk boundary |k - j * M| <= W; final transaction
  N - N / 10 <= k <= N.

Checkers:
  CHK-DMA-ABORT        with busy_at_abort = 1, ABORTED reads 1 within the
                       bounded wait; ABORTED read 0 before the GO write.
  CHK-DMA-ABORT-QUIET  the destination and guard image read after ABORTED
                       equals the image read again t_clean clocks later.
                       Seed control: one graded run left both a written and a
                       sentinel destination word (``CTRL-MISSING`` otherwise).
  CHK-DMA-ABORT-BEATS  no AR, AW, W or B handshake on ``dma_axi_req_probe_o``
                       from the ABORTED rise on ``dma_status_probe_o`` to the
                       GO write of the recovery copy. Controls: AR or AW beats
                       appear before the ABORT write, and AR, AW, W and B beats
                       each appear after the recovery GO write. The probe
                       carries no R channel, so R beats are not graded.
  CHK-DMA-ABORT-CLR    a write of 1 to STATUS.ABORTED clears it.
  CHK-DMA-RW1C         in runs 1 and 2, a write of 0 to STATUS returns OKAY
                       (``w0_resp``) and leaves ABORTED at 1, and the write
                       of 1 that follows clears it (STATUS.ABORTED is RW1C).
  CHK-DMA-RECOVER      RANGE_VALID reads 1 before the recovery GO with no
                       write to the range registers since the abort (it resets
                       to 0, ``secure_dma.rdl:137``, so a reset in between
                       fails); the recovery copy sets DONE, leaves ERROR and
                       ERROR_CODE clear, copies the data and leaves the guards
                       and the rest of the destination at the sentinel.

SHA abort run (every seed, from a cold reset, with the same redraw and landing
rules): a one-chunk SHA-256 run (OPCODE SHA-256, INITIAL_TRANSFER=1, width 4,
CHUNK_DATA_SIZE = TOTAL_DATA_SIZE = T) of the source words takes an ABORT inside
the window W < k < N - W. Then, with no reset, an INITIAL_TRANSFER SHA-256 run of
the 56-byte FIPS 180-4 example message follows.

  CHK-DMA-ABORT-SHA    the SHA run reads ABORTED=1 after an ABORT with
                       busy_at_abort = 1; the recovery hash reads DONE=1,
                       ERROR=0, ERROR_CODE=0 and SHA2_DIGEST_VALID=1, and
                       SHA2_DIGEST_0..7 equal the FIPS 180-4 SHA-256 digest of
                       the message (DIGEST_SWAP=0: word n is the big-endian read
                       of digest bytes 4n..4n+3; golden from
                       ``env/sep_hmac_golden.py``). Control: the digest words
                       read before the recovery GO differ from that digest
                       (``CTRL-MISSING`` otherwise). Control
                       (``CTRL-DMA-ABORT-OPCODE``, else ``CTRL-MISSING``):
                       CONTROL.OPCODE reads SHA-256 after the GO write of the
                       aborted run (``secure_dma.rdl:205-210``, ``sw = rw``).

In-flight reset (every seed, after the SHA run): a cold reset of ``rst_ni``
while a copy is in flight. A sampler on ``dma_axi_req_probe_o`` and
``dma_busy_probe_o`` waits, from a drawn delay inside the first chunk, for a
clock with BUSY=1 and an open beat (an AW with no B yet, or AR, AW or W VALID
without READY), bounded by ``BUSY_RISE_BOUND`` + t_clean clocks
(``CTRL-MISSING`` when none is seen). The probe carries no R channel, so an
outstanding read is not observable.

Logged only: ``INFO-DMA-RESET-INFLIGHT`` (the open beats at the ``rst_ni`` fall,
the AR, AW, W and B handshakes from the fall to t_clean clocks after the reset
release, and STATUS and CONTROL after the release; no text states how much of the
destination a transfer in flight at reset has written, and CHK-DMA-RESET-POINT grades
the register reset values and the absence of later beats, ``reset_controller.adoc:45-50``,
``secure_dma.rdl:253``, ``dma.adoc:84-85``), ``INFO-DMA-ABORT chk=CHK-DMA-ABORT,CHK-DMA-ABORT-BEATS``
(BUSY, GO, DONE and ERROR after the abort, which the register description does
not state; the stated part, ABORTED set and no further beats, is graded by
CHK-DMA-ABORT and CHK-DMA-ABORT-BEATS) and the destination content after the
abort.

Abort-phase leg (every seed, after the SHA run, no reset): PHASE_DRAWS copy
aborts and PHASE_SHA_DRAWS SHA-256 aborts, each on a one-chunk transfer of
PHASE_WORDS words. A clean copy of the same size first measures the clocks
between AR handshakes on ``dma_axi_req_probe_o`` (``phase_p``, the median); it
sets the delay range only and is never an expected value. Each abort waits for
PHASE_ANCHOR AR handshakes after its GO write, then a drawn delay of 0 to
``phase_p`` - 1 clocks (copy) or 0 to 16 * ``phase_p`` - 1 clocks (SHA-256, one
hash block of words), then writes CONTROL.ABORT. The delay spreads the abort over
the phases of one transaction or one hash block, so it lands in the address
set-up, the read and write request and the hash wait of the engine on some
draws. No probe shows the engine state, so the state an abort lands in is not
graded: ``INFO-DMA-ABORT-PHASE`` logs, per abort, the clocks from the last AR,
AW, W or B handshake to the ABORT W handshake and the channel of that
handshake, and a summary line counts the aborts per (channel, clocks) pair.

  CHK-DMA-ABORT-PHASE  per abort: BUSY=1 on the clock of the ABORT W
                       handshake and fewer AR handshakes than PHASE_WORDS
                       before it (else ``CTRL-MISSING``); ABORTED reads 1
                       within ABORT_POLL_BOUND STATUS reads; a write of 1 to
                       STATUS.ABORTED clears it; then a copy of
                       PHASE_REC_WORDS drawn words, with no reset, reads
                       DONE=1, ERROR=0 and ERROR_CODE 0, its destination
                       equals the source words and the word after it holds
                       the sentinel (``secure_dma.rdl:241-244,308-309``
                       CONTROL.ABORT, STATUS.ABORTED; ``sep-programming.adoc``: "request
                       `CONTROL.ABORT` and wait for `STATUS.ABORTED` before
                       reusing its buffers or configuration"). Control
                       (``CTRL-DMA-PHASE-REF``, else the leaf fails): the
                       clean copy reads DONE=1, ERROR=0 and ERROR_CODE 0, its
                       destination equals the source, the word after it holds
                       the sentinel and it shows at least two AR handshakes.
                       Control of each SHA-256 abort
                       (``CTRL-DMA-ABORT-OPCODE``, else ``CTRL-MISSING``):
                       CONTROL.OPCODE reads SHA-256 after the GO write.

Abort sweep (every seed, after the abort-phase leg, no reset): one copy abort
for each delay d from 0 to ``phase_p`` - 1, in a seeded order, each on the
one-chunk PHASE_WORDS copy of the abort-phase leg. Each abort waits for a
seeded number of AR handshakes after its GO write (SWEEP_ANCHOR_LO to
SWEEP_ANCHOR_HI), then d clocks, then writes CONTROL.ABORT. The ABORT write
reaches the DMA a fixed number of clocks after its W handshake on ``s_axi``, so
the clocks from the last AR handshake to that W handshake (``since_ar``) fix the
point of the copy beat at which the abort takes effect. One beat repeats every
``phase_p`` clocks, so when ``since_ar`` takes every value from 0 to
``phase_p`` - 1 the sweep has put an abort on every clock of a beat, whatever
the write latency is. A value that no draw gave is aimed at once more with the
delay the other aborts map to it.

  CHK-DMA-ABORT-SWEEP  per abort, the checks of CHK-DMA-ABORT-PHASE: BUSY=1 on
                       the clock of the ABORT W handshake and fewer AR
                       handshakes than PHASE_WORDS before it (else
                       ``CTRL-MISSING``); ABORTED reads 1 within
                       ABORT_POLL_BOUND STATUS reads; a write of 1 to
                       STATUS.ABORTED clears it; the recovery copy with no
                       reset reads DONE=1, ERROR=0 and ERROR_CODE 0, its
                       destination equals the source words and the word
                       after it holds the sentinel (``secure_dma.rdl:241-244,
                       308-309``; ``sep-programming.adoc:822-823``).
  CTRL-DMA-ABORT-SWEEP-COVER  ``since_ar`` took every value from 0 to
                       ``phase_p`` - 1 (else ``CTRL-MISSING``).

Logged only: ``INFO-DMA-ABORT-SWEEP-BUSY``, STATUS.BUSY on the read that first
shows ABORTED=1. The register text does not state BUSY after an abort.

Reset points (every seed, after the in-flight reset): three cold resets, each
on a targeted clock of a one-chunk PHASE_WORDS copy, read on
``dma_axi_req_probe_o``. The DMA master request passes a registered stage
between the TL-UL to AXI-Lite bridge of the DMA and the probe, so the probe
shows an AR or AW VALID one clock after the bridge issued it. Each point waits
for a seeded number of AR (or AW) VALID rises with the last two rise gaps equal
(the beat period ``p`` of this copy), then:

* ``r``: ``rst_ni`` falls on the clock after an AR VALID rise, while the read
  data of that request is still to come. Control: the AR rise to AW rise gap of
  the beat before is at least 5 + delta clocks.
* ``aw``: ``rst_ni`` falls so that ``sep_reset_n`` falls on the clock of the
  next AW VALID rise, ``p`` clocks after the anchor rise.
* ``ar``: ``rst_ni`` falls so that ``sep_reset_n`` falls one clock before the
  next AR VALID rise.

delta is the clocks from the ``rst_ni`` fall to the ``dbg_sep_reset_n_o`` fall,
measured at the ``r`` point and used by the two others; each later point
measures it again (``CTRL-MISSING`` when it differs). A rise of the target
channel between the anchor and the ``rst_ni`` fall also ends the leaf with
``CTRL-MISSING``, as does BUSY=0 on the fall clock.

  CHK-DMA-RESET-POINT  per point: the first reads after the reset return the
                       RDL reset value of STATUS, CONTROL, SRC_ADDR_LO,
                       DST_ADDR_LO, TOTAL_DATA_SIZE, CHUNK_DATA_SIZE,
                       ENABLED_MEMORY_RANGE_BASE, ENABLED_MEMORY_RANGE_LIMIT
                       and RANGE_VALID (the last seven programmed to other
                       values before the reset, else ``CTRL-MISSING``;
                       STATUS.BUSY is 1 at the fall); no AR, AW, W
                       or B handshake from the ``sep_reset_n`` fall to ``p``
                       * PHASE_WORDS clocks after those reads
                       (``reset_controller.adoc:45-50``: ``sep_reset_n``
                       resets the DMA; ``secure_dma.rdl:253``, CONTROL.GO
                       resets to 0, and ``dma.adoc:84-85``, a start is a
                       write of CONTROL.GO); a copy after the reset reads
                       DONE=1, ERROR=0 and ERROR_CODE 0, its destination
                       equals the source words and the word after it holds the
                       sentinel. Control (else ``CTRL-MISSING``): the copy
                       after the reset shows AR, AW, W and B handshakes.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import SepBitWatch
from env.sep_dma_model import DmaXfer, bytes_to_words, words_to_bytes
from env.sep_dma_model import draw_source_words as _draw_words
from env.sep_dma_tap import FIELDS as TAP_FIELDS
from env.sep_dma_tap import SepDmaTap
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_field_compare import field_compare
from env.sep_hmac_golden import digest_words, sha2_bytes
from env.sep_lcc_golden import LC_PROD
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_reg_meta import sym
from seq_lib.sep_dma_ops import (
    _D,
    CONTROL,
    ERROR_CODE,
    ERROR_CODE_MASK,
    OP_COPY,
    OP_SHA256,
    ST_ABORTED,
    ST_CHUNK_DONE,
    SepDmaOps,
    SepMemWords,
    asid_word,
    control_word,
    dma_asid_codes,
)

TEST = "sep_dma_abort_recovery_rand_test"

# SEP SRAM (generated memory map): the DMA enabled range and the home of every buffer.
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
SRAM_LIMIT = SRAM_BASE + SRAM_SIZE - 1
# Both sides in the SEP address space: ADDR_SPACE_ID OT_ADDR (dma.hjson enum).
_OT_ADDR = dma_asid_codes()["OT_ADDR"]
ASID_SEP = asid_word(_OT_ADDR, _OT_ADDR)

MAX_REDRAW = 8
MAX_LANDING = 8
ABORT_POLL_BOUND = 400
BUSY_RISE_BOUND = 2_000
POLL_PER_KIB = 1_500
CLASSES_RUN2 = ("first", "boundary", "final")

CTRL_GO_MASK = _D.field_mask("CONTROL", "go")
CTRL_OPCODE_MASK = _D.field_mask("CONTROL", "opcode")
CTRL_OPCODE_LSB = _D.field_lsb("CONTROL", "opcode")
STATUS = _D.addr("STATUS")
VALID_POLL_BOUND = 200
# Draws of the SHA abort point and the in-flight reset point come from this salted
# stream, so the per-seed values of the main stream do not move.
LATE_SALT = 0x5A_A5_93_0E
# Abort-phase leg: its own draw stream, transfer size, AR anchor and draw counts.
PHASE_SALT = 0x0FA5_E0AB
PHASE_DRAWS = 12
PHASE_SHA_DRAWS = 4
PHASE_WORDS = 64
PHASE_ANCHOR = 8
PHASE_SHA_ANCHOR = 16
PHASE_REC_WORDS = 16
# Abort sweep and reset points: their own draw stream, drawn after every other.
SWEEP_SALT = 0x5EE9_0D17
SWEEP_ANCHOR_LO = 4
SWEEP_ANCHOR_HI = 32
POINT_KINDS = ("r", "aw", "ar")
POINT_ANCHOR_LO = 4
POINT_ANCHOR_HI = 16
POINT_RESET_REGS = (
    "STATUS",
    "CONTROL",
    "SRC_ADDR_LO",
    "DST_ADDR_LO",
    "TOTAL_DATA_SIZE",
    "CHUNK_DATA_SIZE",
    "ENABLED_MEMORY_RANGE_BASE",
    "ENABLED_MEMORY_RANGE_LIMIT",
    "RANGE_VALID",
)
DELTA_BOUND = 8
# FIPS 180-4 SHA-256 example message (56 bytes, two blocks after padding).
FIPS_MSG56 = b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"
_TAP_F = {name: (lsb, width) for name, lsb, width in TAP_FIELDS}
_TAP_CH = ("ar", "aw", "w", "b")
_TAP_HS = tuple(f"{ch}_{x}" for ch in _TAP_CH for x in ("valid", "ready"))
_TAP_HS_MASK = sum(1 << _TAP_F[k][0] for k in _TAP_HS)


def _word(b: int) -> int:
    return b * 0x0101_0101


@dataclass
class _RunPlan:
    idx: int
    cls: str
    j: int = 0
    rec_chunk: int = 0
    rec_total: int = 0
    rec_words: list[int] | None = None


@dataclass
class _Attempt:
    outcome: str  # graded | not_started | ended | finished | landing_low | landing_high
    d: int
    k: int
    busy_at_abort: int


class _Cfg:
    """Seed-drawn plan of the leaf."""

    def __init__(self, seed: int) -> None:
        rng = SepSeededRng(seed)
        self.seed = seed
        self.chunk = 4 * rng.randrange(256, 1025)
        n_lo = max(2, -(-4096 // self.chunk))
        n_hi = 16384 // self.chunk
        self.n = rng.randrange(n_lo, n_hi + 1)
        self.total = self.n * self.chunk
        self.guard = 4 * rng.randrange(1, 17)
        self.run2_cls = rng.choice(CLASSES_RUN2)
        # Abort points in per-mille of the class base (stimulus only).
        self.mid_pm = rng.randrange(250, 751)
        self.bnd_j = rng.randrange(1, self.n)
        self.bnd_pm = rng.randrange(-50, 51)
        self.fin_pm = rng.randrange(900, 991)
        # Placement: two footprints of T + 2 guards, in a drawn order and gap.
        span = self.total + 2 * self.guard
        self.src_first = bool(rng.getrandbits(1))
        gap = 4 * rng.randrange(0, 1025)
        start = 4 * rng.randrange(0, (SRAM_SIZE - 2 * span - gap) // 4 + 1)
        lo = SRAM_BASE + start + self.guard
        hi = SRAM_BASE + start + span + gap + self.guard
        self.src, self.dst = (lo, hi) if self.src_first else (hi, lo)
        # Data: the sentinel byte first, then source words that never hold it.
        self.sentinel = rng.randrange(256)
        self.src_words = _draw_words(rng, self.total // 4, self.sentinel)
        self.runs = [_RunPlan(1, "mid"), _RunPlan(2, self.run2_cls)]
        for r in self.runs:
            r.rec_chunk = 4 * rng.randrange(16, 257)
            r.rec_total = r.rec_chunk * rng.randrange(1, 4)
            r.rec_words = _draw_words(rng, r.rec_total // 4, self.sentinel)
        for a, b in ((self.src, self.dst), (self.dst, self.src)):
            assert a - self.guard >= SRAM_BASE and a + self.total + self.guard - 1 <= SRAM_LIMIT
            assert a + self.total + self.guard <= b - self.guard or b + self.total <= a
        self.m_txn = self.chunk // 4
        self.n_txn = self.total // 4
        self.w_txn = max(4, self.m_txn // 20)
        late = SepSeededRng(seed ^ LATE_SALT)
        self.sha_pm = late.randrange(250, 751)
        self.rst_pm = late.randrange(200, 801)

    def draw_line(self) -> str:
        return (
            f"seed={self.seed} chunk={self.chunk} n={self.n} total={self.total} "
            f"src=0x{self.src:08x} dst=0x{self.dst:08x} guard={self.guard} "
            f"src_first={int(self.src_first)} sentinel=0x{self.sentinel:02x} "
            f"run2_class={self.run2_cls} mid_pm={self.mid_pm} bnd_j={self.bnd_j} "
            f"bnd_pm={self.bnd_pm} fin_pm={self.fin_pm} sha_pm={self.sha_pm} "
            f"rst_pm={self.rst_pm} "
            + " ".join(f"rec{r.idx}={r.rec_total}/{r.rec_chunk}" for r in self.runs)
        )

    def window(self, cls: str, j: int) -> tuple[int, int]:
        """Inclusive AR-beat window of a phase class at the ABORT write."""
        m, w, n = self.m_txn, self.w_txn, self.n_txn
        if cls == "first":
            return 1, w
        if cls == "mid":
            return w + 1, m - w - 1
        if cls == "boundary":
            return j * m - w, j * m + w
        if cls == "sha":
            return w + 1, n - w - 1
        return n - n // 10, n

    def target(self, cls: str, j: int) -> int:
        """AR-beat count that a landing repeat aims at inside the class window."""
        m, w, n = self.m_txn, self.w_txn, self.n_txn
        return {
            "first": max(1, w // 2),
            "mid": m // 2,
            "boundary": j * m - w // 2,
            "final": n - n // 20,
            "sha": n // 2,
        }[cls]


@pyuvm.test()
class sep_dma_abort_recovery_rand_test(sep_base_test):
    """ABORT during a transfer, the quiet bus after ABORTED and a recovery copy."""

    required_evidence = (
        "CHK-DMA-ABORT",
        "CHK-DMA-ABORT-QUIET",
        "CHK-DMA-ABORT-BEATS",
        "CHK-DMA-ABORT-CLR",
        "CHK-DMA-RECOVER",
        "CHK-DMA-RW1C",
        "CHK-DMA-ABORT-SHA",
        "CHK-DMA-ABORT-PHASE",
        "CHK-DMA-ABORT-SWEEP",
        "CHK-DMA-RESET-POINT",
    )

    # ---- helpers -----------------------------------------------------------
    def _pass(self, chk: str, line: str) -> None:
        self.logger.info("%s PASS seed=%d %s", chk, self.cfg_t.seed, line)
        self.n_checks += 1

    def _fail(self, chk: str, line: str) -> None:
        msg = f"{chk} FAIL seed={self.cfg_t.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    def _ctrl_missing(self, line: str) -> None:
        msg = f"CTRL-MISSING seed={self.cfg_t.seed} {line}"
        self.logger.error(msg)
        raise AssertionError(msg)

    async def _sha_opcode(self, what: str) -> int:
        """CTRL-DMA-ABORT-OPCODE: CONTROL.OPCODE reads SHA-256 after the GO write."""
        ctl = await self.ops.rd(CONTROL)
        got = (ctl & CTRL_OPCODE_MASK) >> CTRL_OPCODE_LSB
        line = f"{what} control=0x{ctl:08x} opcode_readback={got} expect={OP_SHA256}"
        if got != OP_SHA256:
            self._ctrl_missing(f"CTRL-DMA-ABORT-OPCODE {line}")
        self.logger.info("CTRL-DMA-ABORT-OPCODE PASS seed=%d %s", self.cfg_t.seed, line)
        return got

    @property
    def clk(self) -> int:
        return self.busy.clk

    async def _cold_reset(self) -> None:
        close_graded_window(self.logger)
        await self.pulse_rst_ni()

    async def _setup_copy(self, src_words: list[int], chunk: int | None = None) -> None:
        """Range, ASID, source, sentinel destination and guards, transfer registers."""
        c = self.cfg_t
        ops = self.ops
        await ops.program_range(SRAM_BASE, SRAM_LIMIT, valid=True)
        await ops.wr(_D.addr("ADDR_SPACE_ID"), ASID_SEP)
        await self.mem.fill(c.src, src_words)
        await self._fill_dst_sentinel()
        await ops.program_transfer(
            src=c.src, dst=c.dst, total=c.total, chunk=chunk if chunk is not None else c.chunk
        )

    async def _fill_dst_sentinel(self) -> None:
        c = self.cfg_t
        n = (c.total + 2 * c.guard) // 4
        await self.mem.fill(c.dst - c.guard, [_word(c.sentinel)] * n)

    async def _read_dst_image(self) -> list[int]:
        c = self.cfg_t
        return await self.mem.read(c.dst - c.guard, (c.total + 2 * c.guard) // 4)

    # ---- reference copy ----------------------------------------------------
    async def _reference(self) -> None:
        c = self.cfg_t
        await self._cold_reset()
        await self._setup_copy(c.src_words)
        t_rd0 = self.clk
        await self.ops.read_status()
        self.read_cost = max(1, self.clk - t_rd0)
        await self.ops.go(initial=1)
        t0 = self.clk
        res = await self.ops.run_to_done(
            c.total, busy=self.busy, w1c_chunk_done=True, busy_bound=BUSY_RISE_BOUND, tag=" ref"
        )
        self.t_clean = self.clk - t0
        img = await self.mem.read(c.dst, c.total // 4)
        bad = sum(1 for a, b in zip(img, c.src_words) if a != b)
        line = (
            f"t_clean={self.t_clean} go_writes={res.go_writes} polls={res.polls} "
            f"read_cost={self.read_cost} {res.status.fmt()} mismatch_words={bad}"
        )
        if not (res.status.done and not res.status.error and bad == 0):
            self._fail("CTRL-DMA-REF-COPY", f"reference copy did not complete clean: {line}")
        self.logger.info("CTRL-DMA-REF-COPY PASS seed=%d %s", c.seed, line)
        self.step = max(1, self.t_clean // (10 * c.n))

    def _initial_delay(self, plan: _RunPlan) -> int:
        c = self.cfg_t
        share = self.t_clean // c.n
        if plan.cls == "mid":
            return share * c.mid_pm // 1000
        if plan.cls == "first":
            return 0
        if plan.cls == "sha":
            return self.t_clean * c.sha_pm // 1000
        if plan.cls == "boundary":
            plan.j = c.bnd_j
            return max(0, c.bnd_j * share + share * c.bnd_pm // 1000)
        return self.t_clean * c.fin_pm // 1000

    # ---- one abort attempt -------------------------------------------------
    async def _delay_with_rego(self, t0: int, d: int) -> int:
        """Run the delay ``d`` from clock ``t0``, applying the re-GO rule; return GO writes."""
        ops = self.ops
        go_writes = 1
        while self.clk - t0 < d:
            if d - (self.clk - t0) > 2 * self.read_cost:
                st = await ops.read_status()
                if st.chunk_done and not st.done and not st.busy:
                    await ops.wr(_D.addr("STATUS"), ST_CHUNK_DONE)
                    m = self.busy.mark()
                    await ops.wr(
                        CONTROL, (ops.last_control & ~control_word(initial=1)) | control_word(go=1)
                    )
                    go_writes += 1
                    await self.busy.wait_rise(m, BUSY_RISE_BOUND)
            else:
                await RisingEdge(cocotb.top.clk_i)
        return go_writes

    async def _abort_w_handshake(self, out: dict) -> None:
        """Record ``dma_busy_probe_o`` and a tap mark on the clock of the ABORT W handshake.

        In the read-only phase after edge t, VALID and READY high mean the beat
        transfers at edge t + 1, and the BUSY level is the value it holds into
        that edge: the level on the clock in which the ABORT write completes on
        ``s_axi``.
        """
        top = cocotb.top
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if self.rd(top.s_axi_wvalid) and self.rd(top.s_axi_wready):
                out["busy"] = self.rd(top.dma_busy_probe_o)
                out["clk"] = self.clk
                out["mark"] = self.tap.mark()
                return

    async def _attempt(
        self, plan: _RunPlan, d: int, rec: dict, *, opcode: int = OP_COPY, chunk: int | None = None
    ) -> _Attempt:
        c = self.cfg_t
        ops = self.ops
        sha = plan.cls == "sha"
        await self._cold_reset()
        await self._setup_copy(c.src_words, chunk)
        st0 = await ops.read_status()
        rec["aborted_before"] = st0.aborted
        if st0.aborted:
            self._ctrl_missing(f"run={plan.idx} ABORTED reads 1 before GO: {st0.fmt()}")

        if not sha:
            open_graded_window(TEST, self.logger)
        m_tap_go = self.tap.mark()
        m_busy_go = self.busy.mark()
        await ops.go(opcode=opcode, initial=1)
        t0 = self.clk
        if sha:
            # The delay counts from t0, so the read does not move the ABORT write.
            rec["opcode_readback"] = await self._sha_opcode(f"run={plan.idx} phase=sha")
        go_writes = await self._delay_with_rego(t0, d)
        t_ab0 = self.clk
        w_hs: dict = {}
        watch = cocotb.start_soon(self._abort_w_handshake(w_hs))
        await ops.abort()
        t_ab1 = self.clk
        if "busy" not in w_hs:
            watch.cancel()
            self._ctrl_missing(f"run={plan.idx} no W handshake of the ABORT write on s_axi")
        busy_at_abort = w_hs["busy"]
        k = len(self.tap.between(m_tap_go, w_hs["mark"]).ar)
        lo, hi = c.window(plan.cls, plan.j)
        self.logger.info(
            "INFO-ABORT-WRITE LOG seed=%d run=%d phase=%s d=%d go_writes=%d write_clks=%d..%d "
            "w_handshake_clk=%d busy_at_abort=%d busy_at_return=%s ar_beats=%d window=%d..%d",
            c.seed,
            plan.idx,
            plan.cls,
            d,
            go_writes,
            t_ab0 - t0,
            t_ab1 - t0,
            w_hs["clk"] - t0,
            busy_at_abort,
            self.busy.level(),
            k,
            lo,
            hi,
        )
        if not busy_at_abort:
            case = "ended" if self.busy.rose_since(m_busy_go) else "not_started"
            return _Attempt(case, d, k, 0)
        if k < lo:
            return _Attempt("landing_low", d, k, 1)
        if k > hi:
            return _Attempt("landing_high", d, k, 1)

        # Wait for ABORTED, or for a chunk or transfer that finished first.
        st = None
        for _ in range(ABORT_POLL_BOUND):
            st = await ops.read_status()
            if st.aborted:
                break
            if not st.busy and (st.done or st.chunk_done):
                await ClockCycles(cocotb.top.clk_i, 16)
                st = await ops.read_status()
                break
        assert st is not None
        if not st.aborted:
            finished = not st.busy and (st.done or st.chunk_done)
            if finished and plan.cls in ("final", "boundary"):
                return _Attempt("finished", d, k, 1)
            self._fail(
                "CHK-DMA-ABORT-SHA" if sha else "CHK-DMA-ABORT",
                f"phase={plan.cls} busy_at_abort=1 aborted=0 aborted_before=0 "
                f"bound={ABORT_POLL_BOUND} {st.fmt()}",
            )
        rec.update(
            m_tap_go=m_tap_go,
            m_tap_ab=w_hs["mark"],
            k=k,
            d=d,
            busy=busy_at_abort,
            aborted=st.aborted,
        )
        return _Attempt("graded", d, k, 1)

    # ---- one graded run ------------------------------------------------------
    async def _graded_attempt(self, plan: _RunPlan, **kw) -> tuple[dict, int, int]:
        """Repeat ``_attempt`` under the redraw and landing rules; returns (rec, redraws, landing)."""
        c = self.cfg_t
        d = self._initial_delay(plan)
        redraws = landing = 0
        rec: dict = {}
        while True:
            att = await self._attempt(plan, d, rec, **kw)
            if att.outcome == "graded":
                break
            if att.outcome.startswith("landing"):
                landing += 1
                self.logger.info(
                    "INFO-DMA-ABORT-LANDING seed=%d phase=%s ar_beats=%d window=%d..%d d=%d "
                    "repeat=%d",
                    c.seed,
                    plan.cls,
                    att.k,
                    *c.window(plan.cls, plan.j),
                    d,
                    landing,
                )
                if landing > MAX_LANDING:
                    self._ctrl_missing(
                        f"run={plan.idx} phase={plan.cls}: no landing in the class window "
                        f"after {MAX_LANDING} repeats"
                    )
                # A landing repeat moves the delay by the beat error times the
                # clean clocks per transaction, toward the target of the class.
                cpt = max(1, self.t_clean // c.n_txn)
                d = max(0, d + (c.target(plan.cls, plan.j) - att.k) * cpt)
                continue
            redraws += 1
            self.logger.info(
                "INFO-DMA-ABORT-REDRAW seed=%d phase=%s busy_at_abort=%d case=%s d=%d",
                c.seed,
                plan.cls,
                att.busy_at_abort,
                att.outcome,
                d,
            )
            if redraws > MAX_REDRAW:
                self._ctrl_missing(
                    f"run={plan.idx} phase={plan.cls}: no graded abort after {MAX_REDRAW} repeats"
                )
            d = d + self.step if att.outcome == "not_started" else max(0, d - self.step)
        return rec, redraws, landing

    async def _abort_run(self, plan: _RunPlan) -> dict:
        c = self.cfg_t
        ops = self.ops
        rec, redraws, landing = await self._graded_attempt(plan)

        # Step 8: INFO-DMA-ABORT.
        st = await ops.read_status()
        ctl = await ops.rd(CONTROL)
        self.logger.info(
            "INFO-DMA-ABORT chk=CHK-DMA-ABORT,CHK-DMA-ABORT-BEATS seed=%d busy=%d go=%d done=%d "
            "error=%d",
            c.seed,
            st.busy,
            int(bool(ctl & CTRL_GO_MASK)),
            st.done,
            st.error,
        )
        # Step 9: images.
        img1 = await self._read_dst_image()
        await ClockCycles(cocotb.top.clk_i, self.t_clean)
        img2 = await self._read_dst_image()
        g = c.guard // 4
        dest1 = img1[g : g + c.total // 4]
        sw = _word(c.sentinel)
        n_written = sum(1 for x in dest1 if x != sw)
        n_sent = len(dest1) - n_written
        diff = [i for i, (a, b) in enumerate(zip(img1, img2)) if a != b]
        rec.update(quiet_ok=not diff, quiet_diff=diff[:4], written=n_written, sentinel=n_sent)
        # Step 10: ABORTED holds on a write of 0, then clears on a write of 1.
        st_b = await ops.read_status()
        w0 = await ops.access(SepAxiOp.WRITE, STATUS, 0, ungraded=True)
        st_0 = await ops.read_status()
        await ops.wr(STATUS, ST_ABORTED)
        st_a = await ops.read_status()
        fc_0 = field_compare(st_0.raw, ST_ABORTED, ST_ABORTED)
        fc_b = field_compare(st_b.raw, ST_ABORTED, ST_ABORTED)
        fc_a = field_compare(st_a.raw, 0, ST_ABORTED)
        clr_line = (
            f"aborted_before_w1c={st_b.aborted} aborted_after_w1c={st_a.aborted} "
            f"before[{fc_b.fields()}] after[{fc_a.fields()}]"
        )
        if not fc_b.ok:
            self._ctrl_missing(f"CHK-DMA-ABORT-CLR control: ABORTED not 1 before W1C: {clr_line}")
        # Step 11: recovery copy, no reset.
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        await self.mem.fill(c.src, plan.rec_words)
        await self._fill_dst_sentinel()
        await ops.program_transfer(src=c.src, dst=c.dst, total=plan.rec_total, chunk=plan.rec_chunk)
        range_valid = (await ops.rd(_D.addr("RANGE_VALID"))) & _D.mask32("RANGE_VALID")
        m_tap_rec = self.tap.mark()
        await ops.go(initial=1)
        res = await ops.run_to_done(
            plan.rec_total,
            busy=self.busy,
            w1c_chunk_done=True,
            busy_bound=BUSY_RISE_BOUND,
            tag=" recovery",
        )
        ecode = await ops.rd(ERROR_CODE)
        img_r = await self._read_dst_image()
        await ClockCycles(cocotb.top.clk_i, 8)
        ev_go = self.tap.since(rec["m_tap_go"])
        ev_rec = self.tap.since(m_tap_rec)
        close_graded_window(self.logger)

        # Model image of the recovery copy over the sentinel destination and guards.
        x = DmaXfer(c.src, c.dst, plan.rec_total, plan.rec_chunk)
        init = words_to_bytes(c.dst - c.guard, [sw] * len(img_r))
        want = bytes_to_words(
            x.dst_image(words_to_bytes(c.src, plan.rec_words), init), c.dst - c.guard, len(img_r)
        )
        n_rec = plan.rec_total // 4
        mem_bad = sum(1 for i in range(n_rec) if img_r[g + i] != want[g + i])
        guard_idx = [i for i in range(len(img_r)) if not g <= i < g + n_rec]
        guard_bad = sum(1 for i in guard_idx if img_r[i] != want[i])

        # CHK-DMA-ABORT (the run reached ABORTED=1 in _attempt).
        self._pass(
            "CHK-DMA-ABORT",
            f"phase={plan.cls} busy_at_abort={rec['busy']} aborted={rec['aborted']} "
            f"aborted_before={rec['aborted_before']} "
            f"dest_words_written={n_written} redraws={redraws} landing_repeats={landing} "
            f"d={rec['d']} ar_beats_at_abort={rec['k']}",
        )
        # CHK-DMA-ABORT-CLR.
        if not fc_a.ok:
            self._fail("CHK-DMA-ABORT-CLR", clr_line)
        self._pass("CHK-DMA-ABORT-CLR", clr_line)
        # CHK-DMA-RW1C.
        rw1c_line = (
            f"run={plan.idx} w0_resp={w0.resp_code} aborted_before_w0={st_b.aborted} "
            f"aborted_after_w0={st_0.aborted} "
            f"aborted_after_w1c={st_a.aborted} after_w0[{fc_0.fields()}] "
            f"after_w1c[{fc_a.fields()}]"
        )
        if not (w0.resp_ok and fc_0.ok and fc_a.ok):
            self._fail("CHK-DMA-RW1C", rw1c_line)
        self._pass("CHK-DMA-RW1C", rw1c_line)
        # CHK-DMA-ABORT-BEATS.
        rises = [t for t in ev_go.rises("aborted") if t >= rec["m_tap_ab"].clk]
        ev_pre = self.tap.between(rec["m_tap_go"], rec["m_tap_ab"])
        before = ev_pre.ar + ev_pre.aw
        if not rises:
            self._fail(
                "CHK-DMA-ABORT-BEATS",
                f"phase={plan.cls} no ABORTED rise on dma_status_probe_o after the ABORT write",
            )
        t_rise = rises[0]
        after = sorted(
            (b for b in ev_go.ar + ev_go.aw + ev_go.w + ev_go.b if t_rise <= b.clk < m_tap_rec.clk),
            key=lambda b: b.clk,
        )
        # Every graded channel must show beats in the recovery copy, so a dead or
        # misdecoded AR, AW, W or B tap cannot pass the silence check.
        rec_ch = {ch: len(getattr(ev_rec, ch)) for ch in ("ar", "aw", "w", "b")}
        n_rec_beats = sum(rec_ch.values())
        last_drain = max(
            [b.clk for b in ev_go.ar + ev_go.aw + ev_go.w + ev_go.b if b.clk < t_rise],
            default=None,
        )
        beats_line = (
            f"phase={plan.cls} beats_before_abort={len(before)} beats_after_aborted={len(after)} "
            f"beats_recovery={n_rec_beats} aborted_rise_clk={t_rise} abort_write_clk="
            f"{rec['m_tap_ab'].clk} last_beat_before_rise={last_drain} "
            + " ".join(f"{ch}_recovery={n}" for ch, n in rec_ch.items())
            + " "
            + " ".join(
                f"{ch}_after={sum(1 for b in after if b.ch == ch)}" for ch in ("ar", "aw", "w", "b")
            )
        )
        if not before or min(rec_ch.values()) == 0:
            self._ctrl_missing(f"CHK-DMA-ABORT-BEATS control: {beats_line}")
        if after:
            b0 = after[0]
            self._fail(
                "CHK-DMA-ABORT-BEATS",
                beats_line
                + f" first_after={b0.ch}@{b0.clk}"
                + (f" addr=0x{b0.addr:08x}" if b0.addr is not None else ""),
            )
        self._pass("CHK-DMA-ABORT-BEATS", beats_line)
        # CHK-DMA-RECOVER.
        fc_e = field_compare(ecode, 0, ERROR_CODE_MASK)
        rec_line = (
            f"range_valid_before_go={range_valid} done={res.status.done} "
            f"error={res.status.error} "
            f"mem_mismatch={mem_bad} guard_ok={int(guard_bad == 0)} go_writes={res.go_writes} "
            f"error_code[{fc_e.fields()}]"
        )
        if not (
            range_valid == 1
            and res.status.done
            and not res.status.error
            and fc_e.ok
            and mem_bad == 0
            and guard_bad == 0
        ):
            self._fail("CHK-DMA-RECOVER", rec_line)
        self._pass("CHK-DMA-RECOVER", rec_line)
        return rec

    # ---- SHA abort run ---------------------------------------------------------
    async def _abort_sha_run(self) -> None:
        c = self.cfg_t
        ops = self.ops
        plan = _RunPlan(3, "sha")
        rec, redraws, landing = await self._graded_attempt(plan, opcode=OP_SHA256, chunk=c.total)
        st_ab = await ops.read_status()
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        n_msg = len(FIPS_MSG56)
        msg_words = [int.from_bytes(FIPS_MSG56[i : i + 4], "little") for i in range(0, n_msg, 4)]
        await self.mem.fill(c.src, msg_words)
        await ops.program_transfer(src=c.src, dst=c.dst, total=n_msg, chunk=n_msg)
        want = digest_words(sha2_bytes(FIPS_MSG56, 256), "be")
        pre = await ops.read_digest(len(want))
        await ops.go(opcode=OP_SHA256, initial=1)
        res = await ops.run_to_done(
            n_msg, busy=self.busy, busy_bound=BUSY_RISE_BOUND, tag=" sha recovery"
        )
        st = res.status
        for _ in range(VALID_POLL_BOUND):
            if st.digest_valid or not st.done:
                break
            st = await ops.read_status()
        ecode = await ops.rd(ERROR_CODE)
        got = await ops.read_digest(len(want))
        fc_e = field_compare(ecode, 0, ERROR_CODE_MASK)
        bad = [i for i, (a, b) in enumerate(zip(got, want)) if a != b]
        line = (
            f"opcode_readback={rec['opcode_readback']} phase=sha busy_at_abort={rec['busy']} "
            f"aborted={st_ab.aborted} "
            f"ar_beats_at_abort={rec['k']} d={rec['d']} redraws={redraws} "
            f"landing_repeats={landing} recovery_len={n_msg} done={res.status.done} "
            f"error={st.error} digest_valid={st.digest_valid} error_code[{fc_e.fields()}] "
            f"digest_mismatch_words={len(bad)} "
            f"digest={','.join(f'0x{w:08x}' for w in got)} "
            f"digest_before_go={','.join(f'0x{w:08x}' for w in pre)}"
        )
        if pre == want:
            self._ctrl_missing(
                f"CHK-DMA-ABORT-SHA control: digest equals the golden before GO: {line}"
            )
        if not (
            st_ab.aborted
            and res.status.done
            and not st.error
            and st.digest_valid
            and fc_e.ok
            and not bad
        ):
            self._fail("CHK-DMA-ABORT-SHA", line)
        self._pass("CHK-DMA-ABORT-SHA", line)

    # ---- abort-phase leg -------------------------------------------------------
    async def _phase_setup(self, words: list[int], opcode: int = OP_COPY) -> None:
        """Clean state, then a one-chunk transfer of ``words`` onto len(words) + 1 sentinel words."""
        c = self.cfg_t
        ops = self.ops
        await ops.clean_state()
        await ops.wr(CONTROL, control_word())
        await self.mem.fill(c.src, words)
        await self.mem.fill(c.dst, [_word(c.sentinel)] * (len(words) + 1))
        n = 4 * len(words)
        await ops.program_transfer(src=c.src, dst=c.dst, total=n, chunk=n)

    async def _phase_copy(self, words: list[int], tag: str) -> tuple:
        """Run a copy of ``words`` to DONE; returns (result, ERROR_CODE, mismatches, tail ok)."""
        c = self.cfg_t
        ops = self.ops
        await self._phase_setup(words)
        await ops.go(initial=1)
        res = await ops.run_to_done(
            4 * len(words), busy=self.busy, busy_bound=BUSY_RISE_BOUND, tag=tag
        )
        ecode = await ops.rd(ERROR_CODE)
        img = await self.mem.read(c.dst, len(words) + 1)
        bad = sum(1 for a, b in zip(img, words) if a != b)
        return res, ecode, bad, img[-1] == _word(c.sentinel)

    async def _phase_period(self, rng: SepSeededRng) -> None:
        c = self.cfg_t
        words = _draw_words(rng, PHASE_WORDS, c.sentinel)
        m = self.tap.mark()
        res, ecode, bad, tail_ok = await self._phase_copy(words, " phase ref")
        clks = [b.clk for b in self.tap.since(m).ar]
        gaps = sorted(b - a for a, b in zip(clks, clks[1:]))
        line = (
            f"done={res.status.done} error={res.status.error} mismatch_words={bad} "
            f"ar_beats={len(clks)} tail_ok={int(tail_ok)} error_code=0x{ecode:x}"
        )
        if not (
            res.status.done
            and not res.status.error
            and not ecode & ERROR_CODE_MASK
            and bad == 0
            and tail_ok
            and len(gaps) >= 1
        ):
            self._fail("CTRL-DMA-PHASE-REF", line)
        self.phase_p = max(1, gaps[len(gaps) // 2])
        self.logger.info(
            "CTRL-DMA-PHASE-REF PASS seed=%d %s phase_p=%d", c.seed, line, self.phase_p
        )

    async def _abort_recover(
        self,
        chk: str,
        info: str,
        head: str,
        words: list[int],
        rec_words: list[int],
        d: int,
        anchor: int,
        opcode: int = OP_COPY,
        tag: str = " phase recovery",
    ) -> dict:
        """One abort of a one-chunk transfer of ``words`` and its recovery copy, graded as ``chk``.

        Waits for ``anchor`` AR handshakes after the GO write, then ``d`` clocks,
        then writes CONTROL.ABORT. Returns the AR count and the clocks from the
        last handshake and from the last AR handshake to the ABORT W handshake.
        """
        c = self.cfg_t
        ops = self.ops
        top = cocotb.top
        sha = opcode == OP_SHA256
        await self._phase_setup(words, opcode)
        m_go = self.tap.mark()
        await ops.go(opcode=opcode, initial=1)
        op_field = ""
        if sha:
            # The ABORT write is timed from AR handshake ``anchor``, which comes
            # after this read ends.
            op_field = f" opcode_readback={await self._sha_opcode(head)}"
            if len(self.tap.since(m_go).ar) >= anchor:
                self._ctrl_missing(f"{chk} {head}: AR beat {anchor} before the CONTROL read ended")
        for _ in range(BUSY_RISE_BOUND + self.t_clean):
            await RisingEdge(top.clk_i)
            if len(self.tap.since(m_go).ar) >= anchor:
                break
        else:
            self._ctrl_missing(f"{head} fewer than {anchor} AR beats after GO")
        if d:
            await ClockCycles(top.clk_i, d)
        w_hs: dict = {}
        watch = cocotb.start_soon(self._abort_w_handshake(w_hs))
        await ops.abort()
        if "busy" not in w_hs:
            watch.cancel()
            self._ctrl_missing(f"{head} no W handshake of the ABORT write on s_axi")
        ev = self.tap.between(m_go, w_hs["mark"])
        last = max(ev.ar + ev.aw + ev.w + ev.b, key=lambda b: b.clk)
        since = w_hs["mark"].clk - last.clk
        since_ar = w_hs["mark"].clk - ev.ar[-1].clk
        k = len(ev.ar)
        self.logger.info(
            "%s seed=%d %s ar_beats=%d last_beat=%s clks_since_last_beat=%d "
            "clks_since_last_ar=%d busy_at_abort=%d",
            info,
            c.seed,
            head,
            k,
            last.ch,
            since,
            since_ar,
            w_hs["busy"],
        )
        if not w_hs["busy"] or k >= len(words):
            self._ctrl_missing(
                f"{chk} {head}: not mid transfer at the ABORT write "
                f"busy_at_abort={w_hs['busy']} ar_beats={k}/{len(words)}"
            )
        st = None
        for _ in range(ABORT_POLL_BOUND):
            st = await ops.read_status()
            if st.aborted:
                break
        assert st is not None
        await ops.wr(STATUS, ST_ABORTED)
        st_a = await ops.read_status()
        res, ecode, bad, tail_ok = await self._phase_copy(rec_words, tag)
        fc_e = field_compare(ecode, 0, ERROR_CODE_MASK)
        line = (
            f"{head}{op_field} ar_beats={k} last_beat={last.ch} clks_since_last_beat={since} "
            f"clks_since_last_ar={since_ar} busy_at_abort={w_hs['busy']} "
            f"aborted={st.aborted} bound={ABORT_POLL_BOUND} "
            f"aborted_after_w1c={st_a.aborted} recovery_done={res.status.done} "
            f"recovery_error={res.status.error} error_code[{fc_e.fields()}] "
            f"mem_mismatch={bad} tail_ok={int(tail_ok)}"
        )
        if not (
            st.aborted
            and not st_a.aborted
            and res.status.done
            and not res.status.error
            and fc_e.ok
            and bad == 0
            and tail_ok
        ):
            self._fail(chk, line)
        self._pass(chk, line)
        return {"k": k, "last": last.ch, "since": since, "since_ar": since_ar, "st": st}

    async def _phase_abort(self, i: int, rng: SepSeededRng, sha: bool, hist: dict) -> None:
        c = self.cfg_t
        opcode = OP_SHA256 if sha else OP_COPY
        anchor = PHASE_SHA_ANCHOR if sha else PHASE_ANCHOR
        span = 16 * self.phase_p if sha else self.phase_p
        words = _draw_words(rng, PHASE_WORDS, c.sentinel)
        rec_words = _draw_words(rng, PHASE_REC_WORDS, c.sentinel)
        d = rng.randrange(span)
        r = await self._abort_recover(
            "CHK-DMA-ABORT-PHASE",
            "INFO-DMA-ABORT-PHASE",
            f"abort={i} sha={int(sha)} d={d} span={span}",
            words,
            rec_words,
            d,
            anchor,
            opcode,
        )
        hist[(r["last"], r["since"])] = hist.get((r["last"], r["since"]), 0) + 1

    async def _abort_phase_leg(self) -> None:
        c = self.cfg_t
        rng = SepSeededRng(c.seed ^ PHASE_SALT)
        await self._phase_period(rng)
        hist: dict = {}
        for i in range(PHASE_DRAWS + PHASE_SHA_DRAWS):
            await self._phase_abort(i, rng, i >= PHASE_DRAWS, hist)
        self.logger.info(
            "INFO-DMA-ABORT-PHASE summary seed=%d phase_p=%d aborts=%d %s",
            c.seed,
            self.phase_p,
            PHASE_DRAWS + PHASE_SHA_DRAWS,
            " ".join(f"{ch}+{n}:{v}" for (ch, n), v in sorted(hist.items())),
        )

    # ---- abort sweep -----------------------------------------------------------
    async def _abort_sweep_leg(self, rng: SepSeededRng) -> None:
        """One copy abort per delay 0 to ``phase_p`` - 1, then one aim per missing ``since_ar``."""
        c = self.cfg_t
        p = self.phase_p
        words = _draw_words(rng, PHASE_WORDS, c.sentinel)
        order = list(range(p))
        for i in range(p - 1, 0, -1):
            j = rng.randrange(i + 1)
            order[i], order[j] = order[j], order[i]
        seen: dict[int, int] = {}
        offsets: list[int] = []
        n = 0

        async def one(d: int) -> None:
            nonlocal n
            anchor = rng.randrange(SWEEP_ANCHOR_LO, SWEEP_ANCHOR_HI + 1)
            rec_words = _draw_words(rng, PHASE_REC_WORDS, c.sentinel)
            r = await self._abort_recover(
                "CHK-DMA-ABORT-SWEEP",
                "INFO-DMA-ABORT-SWEEP",
                f"sweep={n} d={d} anchor={anchor} phase_p={p}",
                words,
                rec_words,
                d,
                anchor,
                tag=" sweep recovery",
            )
            self.logger.info(
                "INFO-DMA-ABORT-SWEEP-BUSY seed=%d sweep=%d %s", c.seed, n, r["st"].fmt()
            )
            if r["since_ar"] < p:
                seen.setdefault(r["since_ar"], n)
                offsets.append((r["since_ar"] - d) % p)
            n += 1

        for d in order:
            await one(d)
        missing = [x for x in range(p) if x not in seen]
        if missing and offsets:
            off = sorted(offsets)[len(offsets) // 2]
            for x in missing:
                await one((x - off) % p)
        missing = [x for x in range(p) if x not in seen]
        line = f"phase_p={p} aborts={n} since_ar_values={len(seen)}/{p} missing={missing}"
        if missing:
            self._ctrl_missing(f"CTRL-DMA-ABORT-SWEEP-COVER {line}")
        self.logger.info("CTRL-DMA-ABORT-SWEEP-COVER PASS seed=%d %s", c.seed, line)

    # ---- in-flight reset -------------------------------------------------------
    async def _reset_when_open(self, d: int, bound: int, out: dict) -> None:
        """From clock ``d`` after start, pulse ``rst_ni`` on the first clock with BUSY=1 and an open beat.

        The handshake counts start at the call, which comes before the GO write.
        """
        top = cocotb.top
        n = dict.fromkeys(_TAP_CH, 0)
        for t in range(1, bound + 1):
            await RisingEdge(top.clk_i)
            base = self.tap.clk
            await ReadOnly()
            v = self.rd(top.dma_axi_req_probe_o, _TAP_HS_MASK)
            lvl = {k: (v >> _TAP_F[k][0]) & 1 for k in _TAP_HS}
            for ch in _TAP_CH:
                if lvl[f"{ch}_valid"] and lvl[f"{ch}_ready"]:
                    n[ch] += 1
            busy = self.rd(top.dma_busy_probe_o)
            stall = {
                ch: int(bool(lvl[f"{ch}_valid"] and not lvl[f"{ch}_ready"]))
                for ch in ("ar", "aw", "w")
            }
            aw_minus_b = n["aw"] - n["b"]
            if t >= d and busy and (aw_minus_b > 0 or any(stall.values())):
                out.update(
                    clk=t,
                    busy=busy,
                    aw_minus_b=aw_minus_b,
                    **{f"{ch}_valid": lvl[f"{ch}_valid"] for ch in ("ar", "aw", "w")},
                    **{f"{ch}_stall": stall[ch] for ch in stall},
                    **{f"{ch}_count": n[ch] for ch in _TAP_CH},
                )
                # pulse_rst_ni() drives rst_ni low at the next edge.
                out["fall_idx"] = base + 2
                out["mark"] = self.tap.mark()
                await self.pulse_rst_ni()
                return

    async def _reset_inflight(self) -> None:
        c = self.cfg_t
        ops = self.ops
        await self._cold_reset()
        await self._setup_copy(c.src_words)
        d = (self.t_clean // c.n) * c.rst_pm // 1000
        bound = d + BUSY_RISE_BOUND + self.t_clean
        out: dict = {}
        sampler = cocotb.start_soon(self._reset_when_open(d, bound, out))
        await ops.go(initial=1)
        await sampler
        if "mark" not in out:
            self._ctrl_missing(
                f"INFO-DMA-RESET-INFLIGHT: no clock with BUSY=1 and an open beat from {d} to "
                f"{bound} clocks after the sampler start"
            )
        await ClockCycles(cocotb.top.clk_i, self.t_clean)
        ev = self.tap.since(out["mark"])
        late = {ch: sum(b.clk >= out["fall_idx"] for b in getattr(ev, ch)) for ch in _TAP_CH}
        st = await ops.read_status()
        ctl = await ops.rd(CONTROL)
        self.logger.info(
            "INFO-DMA-RESET-INFLIGHT seed=%d rst_clk=%d delay=%d busy=%d aw_minus_b=%d "
            "ar_valid=%d aw_valid=%d w_valid=%d ar_stall=%d aw_stall=%d w_stall=%d "
            "ar_count=%d aw_count=%d w_count=%d b_count=%d after_rst_fall ar=%d aw=%d w=%d b=%d "
            "window_clks=%d r_channel=unobserved %s CONTROL=0x%08x",
            c.seed,
            out["clk"],
            d,
            out["busy"],
            out["aw_minus_b"],
            out["ar_valid"],
            out["aw_valid"],
            out["w_valid"],
            out["ar_stall"],
            out["aw_stall"],
            out["w_stall"],
            out["ar_count"],
            out["aw_count"],
            out["w_count"],
            out["b_count"],
            late["ar"],
            late["aw"],
            late["w"],
            late["b"],
            self.tap.clk - out["mark"].clk,
            st.fmt(),
            ctl,
        )

    # ---- reset points ----------------------------------------------------------
    async def _fall_delay(self, out: dict) -> None:
        """Clocks from the ``rst_ni`` fall edge to the first ``dbg_sep_reset_n_o`` = 0 sample."""
        top = cocotb.top
        for n in range(DELTA_BOUND + 1):
            await RisingEdge(top.clk_i)
            await ReadOnly()
            if not self.rd(top.dbg_sep_reset_n_o):
                out["delta"] = n
                return

    async def _point_sampler(self, kind: str, anchor: int, bound: int, out: dict) -> None:
        """Pulse ``rst_ni`` at the ``kind`` point of the copy started after this call."""
        top = cocotb.top
        rise: dict[str, list[int]] = {"ar": [], "aw": []}
        prev = {"ar": 0, "aw": 0}
        ch = "aw" if kind == "aw" else "ar"
        fire_at = None
        for t in range(1, bound + 1):
            await RisingEdge(top.clk_i)
            base = self.tap.clk
            await ReadOnly()
            v = self.rd(top.dma_axi_req_probe_o, _TAP_HS_MASK)
            for x in rise:
                lvl = (v >> _TAP_F[f"{x}_valid"][0]) & 1
                if lvl and not prev[x]:
                    rise[x].append(t)
                prev[x] = lvl
            r = rise[ch]
            if fire_at is None and len(r) >= max(anchor, 3) and r[-1] == t:
                p = r[-1] - r[-2]
                if p != r[-2] - r[-3]:
                    continue
                ar = rise["ar"]
                g = None
                if len(ar) >= 2:
                    g = next((a - ar[-2] for a in rise["aw"] if a > ar[-2]), None)
                if kind == "r":
                    off = 0
                else:
                    off = p - (1 if kind == "aw" else 2) - self.rst_delta
                if off < 0:
                    self._ctrl_missing(
                        f"CHK-DMA-RESET-POINT point={kind} period={p} delta={self.rst_delta}: "
                        "no clock to land on"
                    )
                fire_at = t + off
                out.update(p=p, g=g, anchor_clk=t, off=off, n_rise=len(r))
            if fire_at is not None and t >= fire_at:
                out.update(
                    fire=t,
                    late=[x for x in r if out["anchor_clk"] < x <= t],
                    busy=self.rd(top.dma_busy_probe_o),
                    set_idx=base + 2,
                )
                fall = cocotb.start_soon(self._fall_delay(out))
                await self.pulse_rst_ni()
                await fall
                return

    async def _program_space(self) -> None:
        await self.ops.program_range(SRAM_BASE, SRAM_LIMIT, valid=True)
        await self.ops.wr(_D.addr("ADDR_SPACE_ID"), ASID_SEP)

    async def _reset_point(self, kind: str, rng: SepSeededRng) -> None:
        c = self.cfg_t
        ops = self.ops
        words = _draw_words(rng, PHASE_WORDS, c.sentinel)
        rec_words = _draw_words(rng, PHASE_REC_WORDS, c.sentinel)
        anchor = rng.randrange(POINT_ANCHOR_LO, POINT_ANCHOR_HI + 1)
        n = 4 * PHASE_WORDS
        armed = {
            "SRC_ADDR_LO": c.src,
            "DST_ADDR_LO": c.dst,
            "TOTAL_DATA_SIZE": n,
            "CHUNK_DATA_SIZE": n,
            "ENABLED_MEMORY_RANGE_BASE": SRAM_BASE,
            "ENABLED_MEMORY_RANGE_LIMIT": SRAM_LIMIT,
            "RANGE_VALID": 1,
        }
        expect = {r: _D.reset32(r) & _D.mask32(r) for r in POINT_RESET_REGS}
        same = [r for r, v in armed.items() if v & _D.mask32(r) == expect[r]]
        if same:
            self._ctrl_missing(f"CHK-DMA-RESET-POINT point={kind}: programmed at reset {same}")
        await self._program_space()
        await self._phase_setup(words)
        rb = {r: (await ops.rd(_D.addr(r))) & _D.mask32(r) for r in armed}
        arm_line = f"point={kind} " + " ".join(
            f"{r}=0x{rb[r]:x}/0x{v & _D.mask32(r):x}" for r, v in armed.items()
        )
        if any(rb[r] != v & _D.mask32(r) for r, v in armed.items()):
            self._ctrl_missing(f"CTRL-DMA-RESET-POINT-ARMED {arm_line}")
        self.logger.info("CTRL-DMA-RESET-POINT-ARMED PASS seed=%d %s", c.seed, arm_line)
        m_go = self.tap.mark()
        out: dict = {}
        sampler = cocotb.start_soon(
            self._point_sampler(kind, anchor, BUSY_RISE_BOUND + self.t_clean, out)
        )
        await ops.go(initial=1)
        await sampler
        if "fire" not in out:
            self._ctrl_missing(
                f"CHK-DMA-RESET-POINT point={kind}: no steady {anchor}th VALID rise in the bound"
            )
        delta = out.get("delta")
        if kind == "r" and delta is not None:
            self.rst_delta = delta
        self.logger.info(
            "INFO-DMA-RESET-POINT seed=%d point=%s anchor=%d period=%d ar_to_aw=%s off=%d "
            "fire_clk=%d delta=%s busy=%d late_rises=%s",
            c.seed,
            kind,
            anchor,
            out["p"],
            out["g"],
            out["off"],
            out["fire"],
            delta,
            out["busy"],
            out["late"],
        )
        ctl = [
            ("busy_at_fall", out["busy"] == 1),
            ("delta_seen", delta is not None),
            ("no_late_rise", not out["late"]),
            ("delta_same", kind == "r" or delta == self.rst_delta),
            (
                "read_pending",
                kind != "r"
                or (out["g"] is not None and delta is not None and out["g"] >= 5 + delta),
            ),
        ]
        bad_ctl = [name for name, ok in ctl if not ok]
        if bad_ctl:
            self._ctrl_missing(f"CHK-DMA-RESET-POINT point={kind} controls {bad_ctl}")
        got = {r: (await ops.rd(_D.addr(r))) & _D.mask32(r) for r in POINT_RESET_REGS}
        line = (
            f"point={kind} period={out['p']} delta={delta} delta_ref={self.rst_delta} "
            f"busy_at_fall={out['busy']} ar_to_aw={out['g']} late_rises={len(out['late'])} "
        ) + " ".join(f"{r}=0x{got[r]:x}/0x{expect[r]:x}" for r in POINT_RESET_REGS)
        if any(got[r] != expect[r] for r in POINT_RESET_REGS):
            self._fail("CHK-DMA-RESET-POINT", line)
        await ClockCycles(cocotb.top.clk_i, out["p"] * PHASE_WORDS)
        ev = self.tap.since(m_go)
        fall_idx = out["set_idx"] + delta
        after = sorted(
            (b for b in ev.ar + ev.aw + ev.w + ev.b if b.clk >= fall_idx), key=lambda b: b.clk
        )
        line += f" beats_after_fall={len(after)}"
        if after:
            self._fail("CHK-DMA-RESET-POINT", line + f" first_after={after[0].ch}@{after[0].clk}")
        await self._program_space()
        m_rec = self.tap.mark()
        res, ecode, bad, tail_ok = await self._phase_copy(rec_words, " reset point recovery")
        await ClockCycles(cocotb.top.clk_i, 8)
        ev_rec = self.tap.since(m_rec)
        rec_ch = {x: len(getattr(ev_rec, x)) for x in _TAP_CH}
        fc_e = field_compare(ecode, 0, ERROR_CODE_MASK)
        line += (
            f" recovery_done={res.status.done} recovery_error={res.status.error} "
            f"error_code[{fc_e.fields()}] mem_mismatch={bad} tail_ok={int(tail_ok)} "
            + " ".join(f"{x}_recovery={v}" for x, v in rec_ch.items())
        )
        if min(rec_ch.values()) == 0:
            self._ctrl_missing(f"CHK-DMA-RESET-POINT control: {line}")
        if not (res.status.done and not res.status.error and fc_e.ok and bad == 0 and tail_ok):
            self._fail("CHK-DMA-RESET-POINT", line)
        self._pass("CHK-DMA-RESET-POINT", line)

    # ---- scenario ----------------------------------------------------------
    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.cfg_t = c = _Cfg(seed)
        self.n_checks = 0
        self.logger.info(
            "PLAN seed=%d reference copy, abort run 1 (mid), abort run 2 (%s), each with a "
            "recovery copy, a SHA-256 abort run with a FIPS 180-4 recovery hash, an in-flight "
            "reset; repeats <= %d (redraw) and <= %d (landing) per run",
            seed,
            c.run2_cls,
            MAX_REDRAW,
            MAX_LANDING,
        )
        self.logger.info("DRAW %s", c.draw_line())

        image = self.select_efuse_image(lc_raw=LC_PROD, fixed={"SIP_DIS": 0, "SYS_DIS": 0})
        self.write_efuse_image(image)
        await self.bring_up_no_cpu()
        self.suppress_host_axi_transaction_info()
        self.ops = SepDmaOps(self)
        # One STATUS read takes fewer clocks than the DMA needs per KiB at width 4,
        # so the wait for DONE allows more reads per KiB than the helper default.
        self.ops.POLL_PER_KIB = POLL_PER_KIB
        self.mem = SepMemWords(self)
        self.busy = SepBitWatch(cocotb.top.dma_busy_probe_o, {"busy": 0}).start()
        self.tap = SepDmaTap().start()
        await ClockCycles(cocotb.top.clk_i, 2)

        await self._reference()
        self.logger.info("DRAW seed=%d t_clean=%d step=%d", seed, self.t_clean, self.step)
        recs = []
        for plan in c.runs:
            recs.append(await self._abort_run(plan))
        close_graded_window(self.logger)

        ctrl = next((r for r in recs if r["written"] >= 1 and r["sentinel"] >= 1), None)
        if ctrl is None:
            self._ctrl_missing(
                "no graded abort run left both a written and a sentinel destination word: "
                + " ".join(f"run{i + 1}={r['written']}/{r['sentinel']}" for i, r in enumerate(recs))
            )
        for i, r in enumerate(recs):
            line = (
                f"image_after_aborted_eq_image_later={int(r['quiet_ok'])} "
                f"control_nonsentinel_words={ctrl['written']} "
                f"control_sentinel_words={ctrl['sentinel']} run={i + 1} "
                f"run_written={r['written']} run_sentinel={r['sentinel']}"
            )
            if not r["quiet_ok"]:
                self._fail("CHK-DMA-ABORT-QUIET", line + f" first_diff_idx={r['quiet_diff']}")
            self._pass("CHK-DMA-ABORT-QUIET", line)

        await self._abort_sha_run()
        await self._abort_phase_leg()
        late_rng = SepSeededRng(seed ^ SWEEP_SALT)
        await self._abort_sweep_leg(late_rng)
        await self._reset_inflight()
        self.rst_delta = None
        for kind in POINT_KINDS:
            await self._reset_point(kind, late_rng)

        await self.tap.stop()
        await self.busy.stop()
        self.result_pass(TEST, seed, self.n_checks)
