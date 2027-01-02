# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The external TRNG stream handshake, the source select and its lock, and the pool pop.

Contract (``hw/sys/sep/doc/trng.adoc``, Distribution and Source Selection;
``hw/sys/sep/regs/gen/adoc/blocks/sep_cpu_ctrl.adoc``, EXT_TRNG_SRC_SEL and
EXT_TRNG_SRC_SEL_LOCK; ``hw/sys/sep/doc/interrupts.adoc``, source 17;
``hw/sys/sep/doc/entropy_pool.adoc``, Access Policy;
``hw/sys/sep/regs/gen/adoc/blocks/sep_entropy_pool.adoc``, STATUS and DATA):
  * An external stream has tvalid, tready, 32-bit tdata and 4-bit tstrb; a source
    holds tvalid and tdata until tready. The mux gives each external beat a tuser
    of 1, so each word a client accepts carries edn_fips = 1.
  * The selected sink receives each accepted word unchanged and in order. The
    crypto and pool adapters accept only strobe 0xF; a partial strobe stalls them.
  * ``ext_trng_irq_i`` is PIC source 17 (vector bit 16).
  * ``EXT_TRNG_SRC_SEL.sel`` bit N selects the source of stream N (0 Key Manager,
    1 crypto, 2 pool): 0 internal, 1 external. ``EXT_TRNG_SRC_SEL_LOCK.lock``
    (RW1S) freezes the select until the CPU-control bank resets; a TRNG reset
    alone does not clear it.
  * An unselected external input receives ready high and its beats are
    discarded. An unselected internal endpoint is back-pressured and keeps its
    queued data. A 64-bit read of the pool ``DATA`` pops one entry.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``,
``+esrc_noise_force``. Baseline ``SW_RESET_N`` = 0x24 (TRNG and AES released;
the Key Manager and the other engines held). The external stream driver and
monitor (``env/sep_ext_trng_stream.py``) drive the three streams; a per-clock
trace of this leaf reads the external port taps, the post-mux probes
(``axis1_*``, ``axis2_*``, ``km_entropy_*``), the internal DRBG endpoint tap
(``drbg_int_*``) and the client acknowledge probes in the same clock phase as the
driver (after the falling edge, the values the next rising edge sees).

Randomization (``SepSeededRng`` from the run seed, drawn before the first
stimulus): the stream order, the beat counts (stream 1: 8 to 96; stream 2: even,
8 to 64), the gap pattern (back-to-back, random gaps of 0 to 20 clocks, or one
long gap), the partial strobe (0x0 to 0xE), the hold H (16 to 64 clocks), the hold
window (64 to 256 clocks), the unique non-zero beat words, the select values d, s,
a and b, the idle gap before the lock write (0 to 32 clocks), the initial pool fill
L (0 to 32 pairs) and the random pool operations (20 to 60).

Checkers: CHK-SEL-RW, CHK-EXT-XFER, CHK-EXT-STRB, CHK-EXT-DROP, CHK-EXT-BP,
CHK-EXT-IRQ, CHK-EXT-IRQ-HOLD, CHK-SEL-READY, CHK-SEL-HOLD, CHK-SEL-LOCK, CHK-SEL-LOCKFIRST,
CHK-SEL-GLOBAL, CHK-POOL-DATA, CHK-EDN-FIFO-DEPTH (contracts in the docstring of
each leg), CHK-EXT-NOSRC-POP (below), and CHK-SEL-RESET: the first reads of the select and the lock return
their RDL reset values (``EXT_TRNG_SRC_SEL.sel`` 0x7, ``EXT_TRNG_SRC_SEL_LOCK.lock``
0x0, sep_cpu_ctrl.adoc).

CHK-EXT-NOSRC-POP: after the back-pressure leg, with stream 2 external and no beat
offered, one DATA pop after the second level read answers SLVERR when that level is
0 and OKAY otherwise, with no timeout (``entropy_pool.adoc``, Access Policy).

CHK-EXT-NOSRC-LEVEL: in the same step, a transfer needs ``tvalid`` (``trng.adoc``,
random-data stream contract: "A word is available; transfer occurs with ``tready``
high"), so over the hold of ``DRAIN_WINDOW`` clocks no beat completes at external
port 2, the pool takes no word (``pool_edn_ack_o`` 0) and fifo_level after the hold
equals fifo_level before it. Control: port 2 ``tvalid`` reads a known 0 on every
clock of the hold, the source holds no beat, and the transfer leg of the same pass
moved stream-2 beats.

CHK-SEL-READY0: in the ready leg, when the select read back has bit 0 clear, the
external stream 0 input sees ``tready`` 1 on every clock it holds ``tvalid`` 1
(``trng.adoc``: an unselected external input receives ready high). Control:
stream 0 held ``tvalid`` 1 on at least one clock of the leg. Graded only on the
passes whose s has bit 0 clear, so it is not in ``required_evidence``.

Logged only (no stated outcome): ``INFO-SEL-READY0`` when bit 0 is set (no text
states when the Key Manager sink lowers ready). ``INFO-EXT-NOSRC`` in the same step:
the data of the pop (no text states the data of a SLVERR pop), with the levels of
CHK-EXT-NOSRC-LEVEL.

Coverage gate: a FAIL closes the graded window and keeps it closed for the rest of
the leaf. The sampler holds the cells of the external beats, the external stalls,
the pool pops and the endpoint FIFO depth, and samples a held cell only when the
leaf raises its ``xhs_pass`` bit after the check that grades it passes.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, NextTimeStep, ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog
from env.sep_ext_trng_stream import SepExtTrngStream
from env.sep_fabric_common import resp_name
from env.sep_fcov_gate import (
    XHS_PASS_FIFO_DEPTH,
    XHS_PASS_FULL,
    XHS_PASS_PARTIAL,
    XHS_PASS_POOL_POP,
    XHS_PASS_STALL,
    close_graded_window,
    open_graded_window,
    set_xhs_pass,
)
from env.sep_pic_map import SRC_TIED, vec_bit
from env.sep_reg_meta import SEP_CPU_CTRL
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_monitor_life import MonitorLife
from seq_lib.sep_aes_seq import (
    AES_STATUS_IDLE,
    AES_TRIGGER,
    AES_TRIGGER_PRNG_RESEED,
    SepAes,
)
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_entropy_pool_seq import (
    POOL_POP,
    RESP_OKAY,
    RESP_SLVERR,
    SepEntropyPool,
    pool_level,
)
from seq_lib.sep_sw_reset_seq import SW_RESET_N_RESET_DEFAULT, SepSwReset

TEST = "sep_trng_ext_stream_handshake_rand_test"

SEL_ADDR = SEP_CPU_CTRL.addr("EXT_TRNG_SRC_SEL")
LOCK_ADDR = SEP_CPU_CTRL.addr("EXT_TRNG_SRC_SEL_LOCK")
SEL_MASK = SEP_CPU_CTRL.field_mask("EXT_TRNG_SRC_SEL", "sel")
SEL_RESET = SEP_CPU_CTRL.reset("EXT_TRNG_SRC_SEL")
LOCK_MASK = SEP_CPU_CTRL.field_mask("EXT_TRNG_SRC_SEL_LOCK", "lock")
LOCK_RESET = SEP_CPU_CTRL.reset("EXT_TRNG_SRC_SEL_LOCK") & LOCK_MASK

# PIC source 17, the external TRNG interrupt (interrupts.adoc), on vector bit 16.
VEC_EXT_IRQ = vec_bit(SRC_TIED)

STRB_FULL = 0xF
# The pool holds 32 entries of 64 bits (trng.adoc; entropy_pool.adoc).
POOL_DEPTH = 32
# Back-pressure bound in pairs and ready-leg bound in accepted beats (test parameters).
BP_PAIR_BOUND = 64
READY_BEAT_BOUND = 2000
# Engines held by the baseline: SW_RESET_N = 0x24 keeps TRNG and AES released.
PARKED = ("otbn", "hmac", "kmac", "abr")
GAP_PATTERNS = ("b2b", "random", "long")
RANDOM_GAP_MAX = 20
LONG_GAP = 200
IRQ_BOUND = 64
# Clocks that ext_trng_irq_i keeps each level after vector bit 16 follows it.
IRQ_HOLD = 8
# Clock edges from a drive written after a rising edge until vector bit 16 follows.
# Vector bit 16 is the PIC input, ahead of the two-flop resynchronizer that
# interrupts.adoc places in the PIC gateway, so the bound covers the bench force
# (applied at the falling edge) with margin; it does not measure the resynchronizer.
IRQ_FOLLOW = 3
# Outer caps of a first measurement (design rule: 20 x the clean value of the logs).
TRNG_RESET_CAP = 4_000
SETTLE_CAP = 20_000
DRAIN_WINDOW = 4_000
STATUS_AGREE_READS = 64
# Pool-path settle: no stream-2 transfer (port or post-mux) and no pool EDN
# acknowledge for this many clocks before a graded STATUS read. A pool word takes
# about 4 clocks from the adapter to the pool (stage FIFO, endpoint, EDN handshake);
# the window is 16 x that. A word that lands later shows as a level mismatch.
POOL_QUIET = 64
STREAMS = (0, 1, 2)
# Words of the AXI-Stream FIFO that EDN fills per endpoint
# (hw/sys/sep/doc/trng.adoc:30-31, "one 8-entry AXI-Stream FIFO per endpoint").
ENDPOINT_FIFO_DEPTH = 8
# Clocks with the endpoint output held (tvalid 1, tready 0) and no push: once before the
# select write and once after the select readback, before the FIFO count is graded (test
# parameter; the cp_adapter_fifo_depth sampler uses the same bound).
ADAPTER_QUIET = 64
# AES PRNG reseeds during the drain of a crypto endpoint, one per DRAIN_WINDOW /
# DRAIN_RESEEDS clocks, so the crypto clients take the held words.
DRAIN_RESEEDS = 8


# ----------------------------------------------------------------------------- plan
@dataclass(frozen=True)
class StreamPlan:
    stream: int
    d: int
    s: int
    gap_pattern: str
    xfer_words: tuple[int, ...]
    xfer_gaps: tuple[int, ...]
    strobe: int
    ctrl_word: int
    part_words: tuple[int, ...]
    recov_word: int
    drop_words: tuple[int, ...]
    bp_pairs: tuple[int, ...]
    ready_words: tuple[tuple[int, ...], ...]
    hold_win: int
    pop_sel: int
    fill_pairs: tuple[int, ...]
    ops: tuple[str, ...]
    feed_pairs: tuple[int, ...]

    @property
    def bit(self) -> int:
        return 1 << self.stream

    def describe(self) -> str:
        return (
            f"stream{self.stream}:d=0x{self.d:x},s=0x{self.s:x},beats={len(self.xfer_words)},"
            f"gap={self.gap_pattern},strobe=0x{self.strobe:x},hold_win={self.hold_win},"
            f"L={len(self.fill_pairs)},ops={len(self.ops)}"
        )


@dataclass(frozen=True)
class Plan:
    seed: int
    order: tuple[int, ...]
    hold: int
    streams: dict[int, StreamPlan] = field(hash=False)
    a: int = 0
    b: int = 0
    idle_gap: int = 0

    def describe(self) -> str:
        parts = " ".join(self.streams[i].describe() for i in self.order)
        return (
            f"order={list(self.order)} H={self.hold} {parts} a=0x{self.a:x} b=0x{self.b:x} "
            f"idle_gap={self.idle_gap}"
        )


class _Words:
    """Unique non-zero 32-bit words; no word repeats, so no word equals a neighbour."""

    def __init__(self, rng: SepSeededRng) -> None:
        self.rng = rng
        self.used: set[int] = set()

    def take(self, n: int) -> tuple[int, ...]:
        out = []
        while len(out) < n:
            w = self.rng.getrandbits(32)
            if w and w not in self.used:
                self.used.add(w)
                out.append(w)
        return tuple(out)


def _draw_sel(rng: SepSeededRng, *, must: int = 0, avoid: tuple[int, ...] = ()) -> int:
    while True:
        v = rng.randrange(0, SEL_MASK + 1) | must
        if v not in avoid:
            return v


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    words = _Words(rng)
    order = [1, 2]
    rng.shuffle(order)
    hold = rng.randrange(16, 65)
    held = SEL_RESET
    streams: dict[int, StreamPlan] = {}
    for i in order:
        bit = 1 << i
        d = _draw_sel(rng, avoid=(held,))
        s = _draw_sel(rng, must=bit, avoid=(d,))
        n = rng.randrange(8, 97) if i == 1 else rng.randrange(8, 65, 2)
        pattern = rng.choice(GAP_PATTERNS)
        if pattern == "random":
            gaps = tuple(rng.randrange(0, RANDOM_GAP_MAX + 1) for _ in range(n))
        else:
            gaps = tuple(0 for _ in range(n))
        xfer = words.take(n)
        strobe = rng.randrange(0, STRB_FULL)
        ctrl_word, recov_word = words.take(2)
        part = words.take(2)
        drop = words.take(n)
        bp = words.take(BP_PAIR_BOUND + 1)
        ready = tuple(words.take(READY_BEAT_BOUND + 1) for _ in STREAMS)
        hold_win = rng.randrange(64, 257)
        # Pop golden leg (stream 2): bit 2 set, bit 1 clear, bit 0 from s.
        pop_sel = (s & 0b001) | 0b100
        fill = words.take(rng.randrange(0, 33))
        n_ops = rng.randrange(20, 61)
        ops = tuple(rng.choice(("pop", "status", "feed")) for _ in range(n_ops))
        # Feeds: the corner run (34 - L feeds) plus the drawn feeds.
        feeds = words.take(POOL_DEPTH + 2 + n_ops)
        streams[i] = StreamPlan(
            i, d, s, pattern, xfer, gaps, strobe, ctrl_word, part, recov_word, drop, bp,
            ready, hold_win, pop_sel, fill, ops, feeds,
        )  # fmt: skip
        # The value held before the next select write of the plan: the hold leg
        # writes 0x7 with the bit of the stream cleared; the pop leg of stream 2
        # writes pop_sel after it.
        held = pop_sel if i == 2 else (SEL_MASK & ~bit)
    # a differs from the value held at the lock leg, so the pre-lock write changes
    # the select and CTRL-SEL-LOCK can fail.
    a = _draw_sel(rng, avoid=(SEL_RESET, held))
    b = _draw_sel(rng, avoid=(a,))
    idle_gap = rng.randrange(0, 33)
    return Plan(seed, tuple(order), hold, streams, a, b, idle_gap)


# ----------------------------------------------------------------------------- trace
def _bitstr(sig) -> str:
    value = sig.value
    bits = getattr(value, "binstr", None)
    return (bits if bits is not None else str(value)).strip()


def _known(sig, width: int = 0) -> int | None:
    """Value of ``sig``, or of its low ``width`` bits when given (None = X/Z there)."""
    bits = _bitstr(sig)[-width:]
    return int(bits, 2) if bits and all(c in "01" for c in bits) else None


@dataclass(frozen=True)
class Row:
    """One clock of the trace, sampled after the falling edge (None = X/Z)."""

    clk: int
    ev: int | None  # ext_trng_tvalid_o[2:0]
    er: int | None  # ext_trng_tready_o[2:0]
    ed: int | None  # ext_trng_tdata_o[95:0]
    pv: tuple  # post-mux tvalid of streams 0..2 (km_entropy, axis1, axis2)
    pr: tuple  # post-mux tready
    pd: tuple  # post-mux tdata
    iv: int | None  # drbg_int_tvalid_o[2:0]
    ir: int | None  # drbg_int_tready_o[2:0]
    idata: int | None  # drbg_int_tdata_o[95:0]
    cack: int | None  # crypto_edn_ack_o[3:0]
    cfips: int | None  # crypto_edn_fips_o[3:0]
    creq: int | None  # crypto_edn_req_o[3:0]
    cbus0: int | None  # crypto_edn_bus_o[31:0], the word of client 0 (AES)
    pack: int | None  # pool_edn_ack_o
    pfips: int | None  # pool_edn_fips_o
    push: int | None  # drbg_adapter_push_o[2:0]


def _bit(v: int | None, i: int) -> int | None:
    return None if v is None else (v >> i) & 1


def _word(v: int | None, i: int) -> int | None:
    return None if v is None else (v >> (32 * i)) & 0xFFFF_FFFF


class _Trace:
    """Per-clock record of the stream taps and probes of this leaf.

    Samples after each falling edge of ``clk_i`` in the read-only phase, the phase of
    the external stream monitor. Running counters (``ext_xfers``, ``sink_acks``,
    ``stall`` and the endpoint FIFO counters) update on every clock; ``rows`` fills only
    between ``begin`` and ``end``.

    Endpoint FIFO of internal stream i (``drbg_adapter_push_o`` bit i writes one
    word, a ``drbg_int`` handshake reads one): ``occ`` is the pushes minus the pops
    since the output last read empty (tvalid 0), ``run_push`` the pushes in that
    time, ``pushes`` every push, ``pops`` every pop, ``quiet`` the clocks in a row
    with the output held (tvalid 1, tready 0) and no push, ``max_gap`` the largest
    number of clocks between two pushes since ``gap_reset``.
    """

    def __init__(self, dut) -> None:
        self.dut = dut
        self.clk = 0
        self.rows: list[Row] = []
        self.recording = False
        self.ext_xfers = [0, 0, 0]
        # Words acknowledged to AES (stream 1) and to the pool (stream 2).
        self.sink_acks = [0, 0, 0]
        self.stall = [0, 0, 0]
        # Clocks since the last stream-2 transfer or pool EDN acknowledge.
        self.pool_quiet = 0
        self.occ = [0, 0, 0]
        self.run_push = [0, 0, 0]
        self.pushes = [0, 0, 0]
        self.pops = [0, 0, 0]
        self.quiet = [0, 0, 0]
        self.since_push = [0, 0, 0]
        self.max_gap = [0, 0, 0]
        self.life = MonitorLife("EXT-STREAM-TRACE", lambda: self.clk)
        d = dut
        self._post = (
            (d.km_entropy_tvalid_o, d.km_entropy_tready_o, d.km_entropy_tdata_o),
            (d.axis1_tvalid_o, d.axis1_tready_o, d.axis1_tdata_o),
            (d.axis2_tvalid_o, d.axis2_tready_o, d.axis2_tdata_o),
        )

    def start(self) -> "_Trace":
        self.life.start(self._run())
        return self

    async def stop(self) -> None:
        await self.life.stop()

    def begin(self) -> int:
        self.rows = []
        self.recording = True
        return self.clk

    def end(self) -> list[Row]:
        self.recording = False
        rows, self.rows = self.rows, []
        return rows

    def gap_reset(self, i: int) -> None:
        self.since_push[i] = 0
        self.max_gap[i] = 0

    def _endpoint(self, iv: int | None, ir: int | None, pu: int | None) -> None:
        for i in STREAMS:
            push = _bit(pu, i) == 1
            vld = _bit(iv, i) == 1
            pop = vld and _bit(ir, i) == 1
            if not vld:
                self.occ[i] = int(push)
                self.run_push[i] = int(push)
            elif self.occ[i] == 0 and pop and not push:
                self.occ[i] = 0
            else:
                self.occ[i] += int(push) - int(pop)
                self.run_push[i] += int(push)
            self.pushes[i] += int(push)
            self.pops[i] += int(pop)
            held = vld and _bit(ir, i) == 0
            self.quiet[i] = self.quiet[i] + 1 if held and not push else 0
            if push:
                self.max_gap[i] = max(self.max_gap[i], self.since_push[i])
                self.since_push[i] = 0
            else:
                self.since_push[i] += 1

    async def _run(self) -> None:
        d = self.dut
        while True:
            await FallingEdge(d.clk_i)
            await ReadOnly()
            self.clk += 1
            ev = _known(d.ext_trng_tvalid_o)
            er = _known(d.ext_trng_tready_o)
            for i in STREAMS:
                v, r = _bit(ev, i), _bit(er, i)
                if v == 1 and r == 1:
                    self.ext_xfers[i] += 1
                    self.stall[i] = 0
                elif v == 1 and r == 0:
                    self.stall[i] += 1
                else:
                    self.stall[i] = 0
            pack = _known(d.pool_edn_ack_o)
            self.sink_acks[1] += int(_known(d.crypto_edn_ack_o, 1) == 1)
            self.sink_acks[2] += int(pack == 1)
            pool_event = (
                (_bit(ev, 2) == 1 and _bit(er, 2) == 1)
                or (_known(d.axis2_tvalid_o) == 1 and _known(d.axis2_tready_o) == 1)
                or pack != 0
            )
            self.pool_quiet = 0 if pool_event else self.pool_quiet + 1
            iv = _known(d.drbg_int_tvalid_o)
            ir = _known(d.drbg_int_tready_o)
            pu = _known(d.drbg_adapter_push_o)
            self._endpoint(iv, ir, pu)
            if not self.recording:
                continue
            self.rows.append(
                Row(
                    self.clk,
                    ev,
                    er,
                    _known(d.ext_trng_tdata_o),
                    tuple(_known(p[0]) for p in self._post),
                    tuple(_known(p[1]) for p in self._post),
                    tuple(_known(p[2]) for p in self._post),
                    iv,
                    ir,
                    _known(d.drbg_int_tdata_o),
                    _known(d.crypto_edn_ack_o),
                    _known(d.crypto_edn_fips_o),
                    _known(d.crypto_edn_req_o),
                    _known(d.crypto_edn_bus_o, 32),
                    pack,
                    _known(d.pool_edn_fips_o),
                    pu,
                )
            )


def ext_xfers(rows: list[Row], i: int) -> list[int | None]:
    """Words that complete at external port i (tvalid and tready high)."""
    return [_word(r.ed, i) for r in rows if _bit(r.ev, i) == 1 and _bit(r.er, i) == 1]


def post_xfers(rows: list[Row], i: int) -> list[int | None]:
    """Words that complete at the post-mux probe of stream i."""
    return [r.pd[i] for r in rows if r.pv[i] == 1 and r.pr[i] == 1]


def _final_stall(rows: list[Row], i: int, min_len: int) -> int | None:
    """Index of the first row of the trailing run of rows where stream i has tvalid 1
    and tready 0, or None when that run is shorter than ``min_len``."""
    k = len(rows)
    while k > 0 and _bit(rows[k - 1].ev, i) == 1 and _bit(rows[k - 1].er, i) == 0:
        k -= 1
    return k if len(rows) - k >= min_len else None


# ----------------------------------------------------------------------------- leaf
class _Reg(SepAxiRegDriver):
    """Select and lock register access; ``bresp`` is the B response of the last write.

    ``locked`` marks a write to the set lock or to the locked select. The scoreboard
    does not grade its B code and no code raises; a missing response fails at the
    response timeout of the AXI agent. CHK-SEL-LOCK requires OKAY on the write of 0 to
    the set lock. No text states the code of a select write that the lock refuses.
    """

    _DRIVER_TAG = "SEL"
    bresp = -1
    locked = False

    async def _write_access(self, addr: int, data: int, *, size: int | None, length: int) -> None:
        seq = SepAxiAccessSeq(
            "sel_wr", op=SepAxiOp.WRITE, addr=addr, wdata=data, length=length, size=size,
            allow_unverified_write_resp=self.locked,
        )  # fmt: skip
        await self.test.start_seq(seq)
        self.bresp = -1 if seq.timed_out else seq.resp_code


@pyuvm.test()
class sep_trng_ext_stream_handshake_rand_test(sep_base_test):
    """External stream handshake, source select and lock, pool pop golden."""

    required_evidence = (
        "CHK-SEL-RW",
        "CHK-EXT-XFER",
        "CHK-EXT-STRB",
        "CHK-EXT-DROP",
        "CHK-EXT-BP",
        "CHK-EXT-IRQ",
        "CHK-EXT-IRQ-HOLD",
        "CHK-SEL-READY",
        "CHK-SEL-HOLD",
        "CHK-SEL-LOCK",
        "CHK-SEL-LOCKFIRST",
        "CHK-SEL-GLOBAL",
        "CHK-POOL-DATA",
        "CHK-EDN-FIFO-DEPTH",
        "CHK-SEL-RESET",
        "CHK-EXT-NOSRC-POP",
        "CHK-EXT-NOSRC-LEVEL",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        # Step 1: the select and the lock are the first accesses of the leaf.
        await self.release_no_cpu_reset(park=PARKED)
        await self.wait_fuse_sense()
        self.reg = _Reg(self)
        sel0 = await self.reg._rd(SEL_ADDR)
        lock0 = await self.reg._rd(LOCK_ADDR)
        self.swrst = SepSwReset(self)
        await self.swrst.park(*PARKED)
        await ClockCycles(dut.clk_i, 2)
        self._jtag_sw_rst_hold(PARKED, False)
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", self.swrst.value)

        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        sel0 &= SEL_MASK
        lock0 &= LOCK_MASK
        self._grade(
            "SEL-RESET",
            sel0 == SEL_RESET and lock0 == LOCK_RESET,
            sel=f"0x{sel0:x}",
            lock=lock0,
            want_sel=f"0x{SEL_RESET:x}",
            want_lock=LOCK_RESET,
        )
        self.aes = SepAes(self)
        self.pool = SepEntropyPool(self)
        self.trace = _Trace(dut).start()
        self.ext = SepExtTrngStream(dut, logger=self.logger).start(streams=STREAMS)
        self.sb = None
        self.xfer_seen: dict[int, int] = {}
        failed = True
        try:
            for i in plan.order:
                await self._stream_pass(plan.streams[i])
            await self._irq_leg()
            await self._lock_leg()
            await self._global_leg()
            await self._lockfirst_leg()
            failed = False
        finally:
            if failed:
                # A failure may resume from ReadOnly, where no value can be written.
                await NextTimeStep()
            set_xhs_pass(0, self.logger)
            close_graded_window(self.logger)
            if self.sb is not None:
                await self.sb.stop()
        await self.ext.stop()
        await self.trace.stop()
        self.chk.finish()

    # --- coverage gate -----------------------------------------------------------------
    def _open(self) -> None:
        """Open the graded window, unless a check or control already failed."""
        if self.chk.failures == 0:
            open_graded_window(TEST, self.logger)

    def _grade(self, name: str, cond: bool, **fields) -> bool:
        """``chk.ok`` that records a FAIL, then closes the graded window."""
        res = self.chk.ok(name, cond, **fields)
        if not cond:
            close_graded_window(self.logger)
        return res

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """``chk.ctrl`` that records a missing control, then closes the graded window."""
        res = self.chk.ctrl(name, cond, **fields)
        if not cond:
            close_graded_window(self.logger)
        return res

    async def _release(self, bits: int) -> None:
        """Raise the ``xhs_pass`` bits after a passing check: each rise samples its held
        cell. The bits stay 2 clocks, then 0 for 1 clock before the next access."""
        if self.chk.failures or not bits:
            return
        set_xhs_pass(bits, self.logger)
        await self._clocks(2)
        set_xhs_pass(0, self.logger)
        await self._clocks(1)

    # --- bus and waits ---------------------------------------------------------------
    async def _sel(self, value: int, *, locked: bool = False) -> int:
        self.reg.locked = locked
        try:
            await self.reg._wr(SEL_ADDR, value)
        finally:
            self.reg.locked = False
        return await self.reg._rd(SEL_ADDR) & SEL_MASK

    async def _clocks(self, n: int) -> None:
        if n > 0:
            await ClockCycles(cocotb.top.clk_i, n)

    async def _until(self, pred, bound: int) -> int | None:
        """Clocks until ``pred()`` holds (checked after each rising edge), or None."""
        for n in range(bound + 1):
            if pred():
                return n
            await RisingEdge(cocotb.top.clk_i)
        return None

    async def _wait_probe(self, sig, want_zero: bool, what: str) -> int:
        dut = cocotb.top
        for clk in range(TRNG_RESET_CAP):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if (self.rd(sig, allow_unknown=True) == 0) == want_zero:
                return clk
        raise AssertionError(f"{what}: no change within {TRNG_RESET_CAP} clocks")

    async def _trng_reset(self, *, source_reset: int | None = None) -> tuple[int, int]:
        """Bit 5 of SW_RESET_N to 0 then 1; wait for the fall of the reset probe.
        Returns the clocks to the rise and to the fall of the probe.

        With ``source_reset`` the driver resets that source at the rise of the
        probe, together with the sink reset.
        """
        dut = cocotb.top
        if self.sb is not None:
            await self.sb.stop()
            self.sb = None
        await self.swrst.park("trng")
        rise = await self._wait_probe(dut.trng_reset_active_probe_o, False, "trng reset rise")
        await RisingEdge(dut.clk_i)
        if source_reset is not None:
            dropped = await self.ext.source_reset(source_reset)
            self.logger.info("INFO-SOURCE-RESET stream=%d dropped=%d", source_reset, dropped)
        await self.swrst.release("trng")
        fall = await self._wait_probe(dut.trng_reset_active_probe_o, True, "trng reset fall")
        await RisingEdge(dut.clk_i)
        self.logger.info(
            "INFO-TRNG-RESET-EDGES rise_clk=%d fall_clk=%d cap=%d", rise, fall, TRNG_RESET_CAP
        )
        return rise, fall

    async def _drop_source(self, *streams: int) -> None:
        """End of a leg: the source drops whatever it still holds or queues."""
        for i in streams:
            if self.ext.pending(i):
                await self.ext.source_reset(i)

    async def _settle_pairs(self, stream: int, target: int, bound: int) -> int | None:
        """Wait until ``target`` beats completed at port ``stream`` since the counter
        value at the call, or a beat stays pending H clocks. Returns the clocks or None
        on a stall."""
        base = self.trace.ext_xfers[stream]
        h = self.plan.hold
        n = await self._until(
            lambda: self.trace.ext_xfers[stream] - base >= target or self.trace.stall[stream] >= h,
            bound,
        )
        if n is None or self.trace.ext_xfers[stream] - base < target:
            return None
        return n

    async def _settle_pending(self, pend_base: int, bound: int) -> bool:
        """After a pop: True when both beats of the pair offered at counter value
        ``pend_base`` have completed at port 2. False when a beat stays pending (tvalid 1,
        tready 0) for H clocks counted from the call, or at ``bound``."""
        h = self.plan.hold
        t0 = self.trace.clk

        def done() -> bool:
            return self.trace.ext_xfers[2] - pend_base >= 2

        def stalled() -> bool:
            since = self.trace.clk - t0
            return since >= h and self.trace.stall[2] >= since

        await self._until(lambda: done() or stalled(), bound)
        return done()

    async def _status_settled(self) -> tuple[int, int]:
        """STATUS after the pool path is quiet (``POOL_QUIET`` clocks with no stream-2
        transfer and no pool acknowledge, bound ``SETTLE_CAP``), then until two
        consecutive reads agree. Returns (level, reads); reads is -1 when the path
        never went quiet or no two consecutive reads agreed within the bound. A caller
        that grades the level fails its check with ``reason=timeout:settle`` on -1 and
        logs every read count as ``settle_reads``."""
        quiet = await self._until(lambda: self.trace.pool_quiet >= POOL_QUIET, SETTLE_CAP)
        prev = -1
        for n in range(1, STATUS_AGREE_READS + 1):
            lvl = pool_level(await self.pool.status())
            if lvl == prev:
                return lvl, (n if quiet is not None else -1)
            prev = lvl
        return prev, -1

    async def _pop(self) -> tuple[int, int]:
        seq = await self.pool.access(POOL_POP)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF_FFFF_FFFF

    # --- one stream ------------------------------------------------------------------
    async def _stream_pass(self, sp: StreamPlan) -> None:
        i = sp.stream
        await self._trng_reset()
        await self._select_leg(sp)
        await self._transfer_leg(sp)
        await self._strobe_leg(sp)
        await self._drop_leg(sp)
        if i == 2:
            await self._bp_leg(sp)
        await self._ready_leg(sp)
        await self._hold_leg(sp)
        if i == 2:
            await self._pop_leg(sp)

    async def _select_leg(self, sp: StreamPlan) -> None:
        """CHK-SEL-RW: a drawn select value reads back as written (RW)."""
        self._open()
        for v in (sp.d, sp.s):
            got = await self._sel(v)
            self._grade("SEL-RW", got == v, stream=sp.stream, wrote=f"0x{v:x}", read=f"0x{got:x}")
        close_graded_window(self.logger)

    async def _feed(self, stream: int, words, gaps, pattern: str, bound: int) -> bool:
        """Offer ``words`` on ``stream``. Returns False when a beat stays pending H clocks."""
        if pattern == "b2b":
            self.ext.send(stream, words)
            return await self._settle_pairs(stream, len(words), bound) is not None
        half = len(words) // 2
        for k, (w, gap) in enumerate(zip(words, gaps, strict=True)):
            self.ext.send(stream, [w])
            if await self._settle_pairs(stream, 1, bound) is None:
                return False
            if pattern == "long" and k == half - 1:
                await self._clocks(LONG_GAP)
            else:
                await self._clocks(gap)
        return True

    async def _sink_done(self, i: int, xfers0: int, acks0: int) -> str:
        """Wait until the sink of stream ``i`` takes no more of the words port ``i`` accepted
        since the counter values ``xfers0`` and ``acks0``, then ``POOL_QUIET`` clocks, in
        which an acknowledge too many still shows. Returns ``taken`` when the sink took
        every word and none is offered; ``aes_idle`` when words stay in the adapter of
        stream 1 and AES ``STATUS.IDLE`` is 1 (aes.rdl: 0 while a PRNG reseed runs), so AES
        asks for no more; ``timeout`` at ``SETTLE_CAP`` clocks."""
        t = self.trace
        t0 = t.clk
        end = "taken"
        while self.ext.pending(i) or t.ext_xfers[i] - xfers0 > t.sink_acks[i] - acks0:
            if t.clk - t0 > SETTLE_CAP:
                return "timeout"
            if i == 1 and await self.aes.read_status() >> AES_STATUS_IDLE & 1:
                end = "aes_idle"
                break
            await self._clocks(1)
        await self._clocks(POOL_QUIET)
        return end

    async def _transfer_leg(self, sp: StreamPlan) -> None:
        """CHK-EXT-XFER: every beat that completes at the external port appears at the
        post-mux probe in order and value; each accepted word has edn_fips = 1. The record
        ends after the sink took its last word (``_sink_done``). On stream 1 AES is the
        only client out of reset and the adapter starts empty, so the words AES is
        acknowledged with are the first words of the port, in order. On stream 2 the empty
        pool takes every beat with no stall, and each beat is one acknowledged word. A
        pass releases the held full-beat cell of the stream."""
        i = sp.stream
        dut = cocotb.top
        self._open()
        xfers0, acks0 = self.trace.ext_xfers[i], self.trace.sink_acks[i]
        self.trace.begin()
        if i == 1:
            await self.aes._wr(AES_TRIGGER, AES_TRIGGER_PRNG_RESEED)
            self.chk.info("EXT-AES-REQ", crypto_edn_req0=self.rd(dut.crypto_edn_req_o, 1))
        bound = len(sp.xfer_words) * (RANDOM_GAP_MAX + LONG_GAP + 16) + SETTLE_CAP
        done = await self._feed(i, sp.xfer_words, sp.xfer_gaps, sp.gap_pattern, bound)
        record_end = await self._sink_done(i, xfers0, acks0)
        rows = self.trace.end()
        ext = ext_xfers(rows, i)
        post = post_xfers(rows, i)
        client_ok = True
        client_fields = {}
        if i == 1:
            fips = [_bit(r.cfips, 0) for r in rows if _bit(r.cack, 0) == 1]
            got = [r.cbus0 for r in rows if _bit(r.cack, 0) == 1]
            # Two words or more, so the compare covers the order.
            client_ok = len(got) >= 2 and got == ext[: len(got)]
            client_fields = {"client_words": len(got), "client_order_ok": int(client_ok)}
        else:
            fips = [r.pfips for r in rows if r.pack == 1]
        self.xfer_seen[i] = len(ext)
        # Stream 2: the even count of 8 to 64 beats fits the empty 32-entry pool, so the
        # pool takes every beat and the feed never stalls.
        all_taken = i != 2 or (done and len(ext) == len(sp.xfer_words) and len(fips) == len(ext))
        if record_end == "timeout":
            client_fields["reason"] = "timeout:sink_words"
        passed = self._grade(
            "EXT-XFER",
            len(ext) >= 1
            and ext == post
            and len(fips) >= 1
            and all(f == 1 for f in fips)
            and all_taken
            and client_ok
            and record_end != "timeout",
            stream=i,
            beats=len(sp.xfer_words),
            xfers=len(ext),
            post_mux=len(post),
            order_ok=int(ext == post),
            fips=int(bool(fips) and all(f == 1 for f in fips)),
            fips_words=len(fips),
            gap=sp.gap_pattern,
            ended_by_stall=int(not done),
            record_end=record_end,
            **client_fields,
        )
        if passed:
            await self._release(XHS_PASS_FULL[i - 1])
        close_graded_window(self.logger)
        await self._drop_source(i)

    async def _wait_pending(self, stream: int, transferred: int, bound: int) -> bool:
        """Wait until ``transferred`` beats completed and one beat is held on the port."""
        base = self.trace.ext_xfers[stream]
        n = await self._until(
            lambda: (
                self.trace.ext_xfers[stream] - base >= transferred and self.trace.stall[stream] >= 1
            ),
            bound,
        )
        return n is not None

    async def _strobe_leg(self, sp: StreamPlan) -> None:
        """CHK-EXT-STRB: a partial-strobe beat stays pending at the mux output for H
        clocks (and a pair with a partial second beat leaves fifo_level unchanged);
        after the TRNG reset and the source reset a 0xF beat completes. The window stays
        open until the verdict; a pass releases the held partial-beat cell."""
        i = sp.stream
        h = self.plan.hold
        await self._trng_reset()
        reason = ""
        # Control: a full-strobe beat (pair for stream 2) is accepted.
        if i == 2:
            lvl0, r0 = await self._status_settled()
            self.ext.send(2, [sp.ctrl_word, sp.ctrl_word])
            ok = await self._settle_pairs(2, 2, SETTLE_CAP) is not None
            lvl1, r1 = await self._status_settled()
            ctrl_delta = lvl1 - lvl0
            self._ctrl(
                "EXT-STRB",
                ok and ctrl_delta == 1 and min(r0, r1) > 0,
                stream=2,
                ctrl_f_delta=ctrl_delta,
                settle_reads=[r0, r1],
            )
        else:
            self.ext.send(1, [sp.ctrl_word])
            ok = await self._settle_pairs(1, 1, SETTLE_CAP) is not None
            ctrl_delta = int(ok)
            self._ctrl("EXT-STRB", ok, stream=1, ctrl_f_beat=int(ok))
            await self._trng_reset()
            lvl1 = 0
            r1 = 0
        # Error injection: a legal source beat with a partial strobe.
        self._open()
        if i == 2:
            self.ext.send(2, [sp.part_words[0]])
            self.ext.send(2, [sp.part_words[1]], strb=sp.strobe)
            held = await self._wait_pending(2, 1, SETTLE_CAP)
        else:
            self.ext.send(1, [sp.part_words[0]], strb=sp.strobe)
            held = await self._wait_pending(1, 0, SETTLE_CAP)
        self.trace.begin()
        await self._clocks(h)
        rows = self.trace.end()
        pending = held and all(r.pv[i] == 1 and r.pr[i] == 0 for r in rows) and len(rows) >= h
        pool_delta: int | str = "na"
        settle: list[int] | str = "na"
        if i == 2:
            lvl2, r2 = await self._status_settled()
            pool_delta = lvl2 - lvl1
            settle = [r1, r2]
        # Recovery (graded by the same check): the sink reset and the source reset
        # together, then a 0xF beat.
        await self._trng_reset(source_reset=i)
        words = [sp.recov_word, sp.recov_word] if i == 2 else [sp.recov_word]
        self.ext.send(i, words)
        post_ok = await self._settle_pairs(i, len(words), SETTLE_CAP) is not None
        settled = settle == "na" or min(settle) > 0
        if not held:
            reason = "partial_beat_not_held"
        elif not settled:
            reason = "timeout:settle"
        fields = {
            "stream": i,
            "tstrb": f"0x{sp.strobe:x}",
            "pending": int(pending),
            "hold_clk": h,
            "pool_delta": pool_delta,
            "settle_reads": settle,
            "ctrl_f_delta": ctrl_delta,
            "post_reset_f_beat": int(post_ok),
        }
        if reason:
            fields["reason"] = reason
        passed = self._grade(
            "EXT-STRB", pending and settled and pool_delta in (0, "na") and post_ok, **fields
        )
        if passed:
            await self._release(XHS_PASS_PARTIAL[i - 1])
        close_graded_window(self.logger)

    async def _drop_leg(self, sp: StreamPlan) -> None:
        """CHK-EXT-DROP: with the select bit cleared every beat sees tready 1, no word
        reaches the post-mux probe and fifo_level does not change."""
        i = sp.stream
        sel = sp.s & ~sp.bit
        lvl0, r0 = await self._status_settled() if i == 2 else (0, 0)
        self._open()
        got = await self._sel(sel)
        self.trace.begin()
        self.ext.send(i, sp.drop_words)
        done = await self._settle_pairs(i, len(sp.drop_words), 8 * len(sp.drop_words) + 200)
        await self._clocks(8)
        rows = self.trace.end()
        close_graded_window(self.logger)
        await self._drop_source(i)
        lvl1, r1 = await self._status_settled() if i == 2 else (0, 0)
        settled = i != 2 or min(r0, r1) > 0
        tready_low = sum(1 for r in rows if _bit(r.er, i) != 1)
        post = post_xfers(rows, i)
        ctrl = self.xfer_seen.get(i, 0)
        self._ctrl("EXT-DROP", ctrl >= 1, stream=i, ctrl_xfers=ctrl)
        post_unknown = any(r.pv[i] is None for r in rows)
        # An X or Z post-mux tready with tvalid 1 is unknown, not a refused beat.
        ready_unknown = any(r.pv[i] == 1 and r.pr[i] is None for r in rows)
        reason = (
            {"reason": "timeout:settle"}
            if not settled
            else {"reason": "unknown:post_mux_tvalid"}
            if post_unknown
            else {"reason": "unknown:post_mux_tready"}
            if ready_unknown
            else {}
        )
        self._grade(
            "EXT-DROP",
            settled
            and not post_unknown
            and not ready_unknown
            and got == sel
            and done is not None
            and tready_low == 0
            and not post
            and lvl1 == lvl0,
            **reason,
            stream=i,
            sel=f"0x{got:x}",
            sel_bit=(got >> i) & 1,
            tready_low=tready_low,
            post_mux_beats=len(post),
            pool_delta=lvl1 - lvl0 if i == 2 else "na",
            settle_reads=[r0, r1] if i == 2 else "na",
            beats=len(sp.drop_words),
            ctrl_xfers=ctrl,
        )

    async def _bp_leg(self, sp: StreamPlan) -> None:
        """CHK-EXT-BP (stream 2): with the pool full tready falls with a beat pending;
        after the pops every pair appears once and in order. The pool then reads empty and
        a marker pair {m, m} comes back alone and whole, so no pair and no half pair is
        left behind the last pop. A pass releases the held pool stall and pool pop cells."""
        h = self.plan.hold
        await self._sel(sp.s)
        await self._trng_reset()
        self._open()
        self.trace.begin()
        sent: list[int] = []
        stalled = False
        for a in sp.bp_pairs[:BP_PAIR_BOUND]:
            sent.append(a)
            self.ext.send(2, [a, a])
            if await self._settle_pairs(2, 2, SETTLE_CAP) is None:
                stalled = self.trace.stall[2] >= h
                break
        rows = self.trace.end()
        ncal = len(ext_xfers(rows, 2))
        tready_low = sum(1 for r in rows if _bit(r.ev, 2) == 1 and _bit(r.er, 2) == 0)
        level_at_stall, settle_reads = await self._status_settled()
        pops: list[int] = []
        bad_resp = 0
        timeout = ""
        for _ in sent:
            lvl_ok = False
            for _ in range(STATUS_AGREE_READS):
                if pool_level(await self.pool.status()) >= 1:
                    lvl_ok = True
                    break
                await self._clocks(8)
            if not lvl_ok:
                timeout = "timeout:pool_level"
                break
            resp, data = await self._pop()
            bad_resp += int(resp != RESP_OKAY)
            pops.append(data)
        level_end, end_reads = await self._status_settled()
        marker = sp.bp_pairs[BP_PAIR_BOUND]
        self.ext.send(2, [marker, marker])
        marker_in = await self._settle_pairs(2, 2, SETTLE_CAP) is not None
        level_marker, marker_reads = await self._status_settled()
        marker_resp, marker_data = await self._pop()
        marker_want = (marker << 32) | marker
        drained = (
            level_end == 0
            and marker_in
            and level_marker == 1
            and marker_resp == RESP_OKAY
            and marker_data == marker_want
        )
        reads = [settle_reads, end_reads, marker_reads]
        expect = [(a << 32) | a for a in sent]
        lost = sum(1 for e in expect if e not in pops)
        dup = len(pops) - len(set(pops))
        fields = {
            "stream": 2,
            "tready_low_cycles": tready_low,
            "level_at_stall": level_at_stall,
            "settle_reads": reads,
            "ncal": ncal,
            "pairs": len(sent),
            "lost": lost,
            "dup": dup,
            "order_ok": int(pops == expect),
            "bad_resp": bad_resp,
            "level_end": level_end,
            "marker_in": int(marker_in),
            "level_marker": level_marker,
            "marker_resp": marker_resp,
            "marker_data": f"0x{marker_data:016x}",
            "marker_expect": f"0x{marker_want:016x}",
        }
        if not stalled:
            fields["reason"] = f"no_stall_within_bound={BP_PAIR_BOUND}"
        elif min(reads) < 0:
            fields["reason"] = "timeout:settle"
        if timeout:
            fields["reason"] = timeout
        passed = self._grade(
            "EXT-BP",
            stalled and not timeout and min(reads) > 0 and level_at_stall == POOL_DEPTH
            and pops == expect
            and bad_resp == 0
            and drained,
            **fields,
        )  # fmt: skip
        if passed:
            await self._release(XHS_PASS_STALL[1] | XHS_PASS_POOL_POP)
        close_graded_window(self.logger)
        await self._drop_source(2)
        await self._no_source_info()

    async def _no_source_info(self) -> None:
        """Pool STATUS and one DATA pop with stream 2 external and no beat offered."""
        old = await self.reg._rd(SEL_ADDR) & SEL_MASK
        sel = await self._sel(old | 1 << 2)
        level0, settle_reads = await self._status_settled()
        pending = self.ext.pending(2)
        self.trace.begin()
        await self._clocks(DRAIN_WINDOW)
        rows = self.trace.end()
        level1, settle_after = await self._status_settled()
        seq = await self.pool.access(POOL_POP, allow_timeout=True)
        await self._sel(old)
        want = RESP_SLVERR if level1 == 0 else RESP_OKAY
        self.chk.ok(
            "EXT-NOSRC-POP",
            not seq.timed_out and seq.resp_code == want,
            level=level1, resp=resp_name(seq.resp_code), expect=resp_name(want),
            timed_out=int(seq.timed_out),
        )  # fmt: skip
        tvalid_low = sum(1 for r in rows if _bit(r.ev, 2) == 0)
        self.chk.ctrl(
            "EXT-NOSRC-LEVEL",
            bool(rows)
            and tvalid_low == len(rows)
            and pending == 0
            and self.xfer_seen.get(2, 0) >= 1,
            sel=f"0x{sel:x}",
            hold_clk=len(rows),
            tvalid_low_clk=tvalid_low,
            pending=pending,
            pass_xfers=self.xfer_seen.get(2, 0),
        )
        xfers = len(ext_xfers(rows, 2))
        acks = sum(1 for r in rows if r.pack != 0)
        fields = {
            "level_before": level0,
            "level_after": level1,
            "port_xfers": xfers,
            "pool_acks": acks,
            "settle_reads": [settle_reads, settle_after],
        }
        if min(settle_reads, settle_after) < 0:
            fields["reason"] = "timeout:settle"
        self.chk.ok(
            "EXT-NOSRC-LEVEL",
            min(settle_reads, settle_after) > 0 and level1 == level0 and xfers == 0 and acks == 0,
            **fields,
        )
        self.chk.info(
            "EXT-NOSRC",
            sel=f"0x{sel:x}",
            pending=self.ext.pending(2),
            wait_clk=DRAIN_WINDOW,
            level_before=level0,
            level_after=level1,
            rdata=f"0x{(seq.rdata or 0) & 0xFFFF_FFFF_FFFF_FFFF:016x}",
            chk="CHK-EXT-NOSRC-LEVEL",
        )

    async def _ready_leg(self, sp: StreamPlan) -> None:
        """CHK-SEL-READY: for a selected stream 1 or 2 with no sink draining, tready
        falls with a beat pending; stream 2 accepts at least 64 beats first; for
        stream 1 an AES PRNG reseed after the fall completes the pending beat. A pass of
        stream 1 releases the held crypto stall cell."""
        h = self.plan.hold
        got = await self._sel(sp.s)
        await self._trng_reset()
        graded = [j for j in (1, 2) if sp.s >> j & 1]
        self._open()
        self.trace.begin()
        for j in STREAMS:
            self.ext.send(j, sp.ready_words[j])
        bound = 4 * READY_BEAT_BOUND + SETTLE_CAP
        n = await self._until(lambda: all(self.trace.stall[j] >= h for j in graded), bound)
        rows = self.trace.end()
        rise: dict[int, int | str] = {j: "na" for j in graded}
        if 1 in graded and n is not None:
            base = self.trace.ext_xfers[1]
            await self.aes._wr(AES_TRIGGER, AES_TRIGGER_PRNG_RESEED)
            r = await self._until(lambda: self.trace.ext_xfers[1] > base, TRNG_RESET_CAP)
            rise[1] = int(r is not None)
        s0 = [_bit(r.er, 0) for r in rows if _bit(r.ev, 0) == 1]
        ready0 = {
            "sel": f"0x{got:x}",
            "sel_bit": got & 1,
            "tvalid_clk": len(s0),
            "tready_low_clk": sum(1 for v in s0 if v == 0),
        }
        if got & 1:
            self.chk.info("SEL-READY0", **ready0)
        else:
            self._ctrl("SEL-READY0", len(s0) >= 1, **ready0)
            self._grade("SEL-READY0", ready0["tready_low_clk"] == 0, **ready0)
        for j in graded:
            # The fall is the start of the stall that ends the leg: the last run of
            # clocks with tvalid 1 and tready 0 that reaches the end of the record and
            # lasts at least H clocks. Shorter stalls before it are the adapter staging
            # FIFO filling faster than the sink drains it.
            fall = _final_stall(rows, j, h)
            accepted = len(ext_xfers(rows[:fall] if fall is not None else rows, j))
            low = sum(1 for r in rows if _bit(r.ev, j) == 1 and _bit(r.er, j) == 0)
            first_ok = accepted >= 1
            self._ctrl("SEL-READY", first_ok, stream=j, first_beat_accepted=int(first_ok))
            ok = n is not None and fall is not None and accepted < READY_BEAT_BOUND
            if j == 2:
                ok = ok and accepted >= 2 * POOL_DEPTH
            if j == 1:
                ok = ok and rise[1] == 1
            fields = {
                "stream": j,
                "sel_bit": 1,
                "tready_low_cycles": low,
                "accepted": accepted,
                "ncal": accepted,
                "final_stall_clk": len(rows) - fall if fall is not None else "na",
                "rise_after_drain": rise[j],
            }
            if n is None:
                fields["reason"] = f"no_fall_within_bound={READY_BEAT_BOUND}"
            if self._grade("SEL-READY", ok, **fields) and j == 1:
                await self._release(XHS_PASS_STALL[0])
        close_graded_window(self.logger)
        await self._drop_source(*STREAMS)

    async def _hold_leg(self, sp: StreamPlan) -> None:
        """CHK-SEL-HOLD: with the external source selected the filled internal endpoint
        holds tvalid 1, tready 0 and its word; after the reselect it delivers that word
        first. Control: with the internal source selected and a consumer active the
        endpoint drains.

        CTRL-EDN-FIFO-DRAIN: after the reselect at least ENDPOINT_FIFO_DEPTH words pass
        the post-mux probe of the stream and the first is the held word.

        CHK-EDN-FIFO-DEPTH (``_depth_check``): EDN fills one 8-entry FIFO per endpoint.
        After the drain the leg waits until the queue is full and held, then selects the
        external source again; the queue keeps its words across that select change."""
        i = sp.stream
        dut = cocotb.top
        # Bring-up of the internal chain; the bring-up writes the select itself.
        self.sb = await self.bring_up_entropy(strict=False, score_km="observe")
        sel_all = await self._sel(SEL_MASK)
        if i == 2:
            for _ in range(2 * POOL_DEPTH + 8):
                if pool_level(await self.pool.status()) == 0:
                    break
                await self._pop()
        reason = ""
        level0, settle0 = await self._status_settled() if i == 2 else (0, 0)
        n = await self._until(lambda: _bit(_known(dut.drbg_int_tvalid_o), i) == 1, SETTLE_CAP)
        self._open()
        changes = 0
        w = None
        held_ok = False
        if n is None:
            reason = f"timeout:endpoint_tvalid bound={SETTLE_CAP}"
        else:
            self.trace.begin()
            await self._clocks(sp.hold_win)
            rows = self.trace.end()
            w = _word(rows[0].idata, i) if rows else None
            changes = sum(1 for r in rows if _word(r.idata, i) != w)
            # An X or Z endpoint word reads None and fails the hold: None never matches.
            if w is None:
                reason = "unknown:endpoint_tdata"
            held_ok = (
                w is not None
                and bool(rows)
                and all(
                    _bit(r.iv, i) == 1 and _bit(r.ir, i) == 0 and _word(r.idata, i) == w
                    for r in rows
                )
            )
        # Reselect the internal source for the stream; a consumer is active.
        resel = SEL_MASK & ~sp.bit
        self.trace.begin()
        self.trace.gap_reset(i)
        got = await self._sel(resel)
        reseeds = await self._drain(i)
        rows = self.trace.end()
        post = post_xfers(rows, i)
        first_ok = bool(post) and w is not None and post[0] is not None and post[0] == w
        if not reason and post and post[0] is None:
            reason = "unknown:post_mux_tdata"
        need = 1 if i == 1 else 2
        self._ctrl("SEL-HOLD", len(post) >= need, stream=i, ctrl_drain_beats=len(post))
        fields = {
            "stream": i,
            "tvalid": int(held_ok),
            "tready": 0 if held_ok else "x",
            "tdata_changes": changes,
            "first_after_reselect==held": int(first_ok),
            "held": f"0x{w:08x}" if w is not None else "na",
            "ctrl_drain_beats": len(post),
            "hold_win": sp.hold_win,
            "sel_all": f"0x{sel_all:x}",
            "reselect": f"0x{got:x}",
            "pool_level_before_hold": level0 if i == 2 else "na",
            "settle_reads": settle0 if i == 2 else "na",
        }
        if not reason and settle0 < 0:
            reason = "timeout:settle"
        if reason:
            fields["reason"] = reason
        self._grade(
            "SEL-HOLD",
            not reason and held_ok and changes == 0 and first_ok and sel_all == SEL_MASK
            and got == resel and level0 == 0,
            **fields,
        )  # fmt: skip
        self._ctrl(
            "EDN-FIFO-DRAIN",
            len(post) >= ENDPOINT_FIFO_DEPTH and first_ok,
            stream=i,
            drain_beats=len(post),
            need=ENDPOINT_FIFO_DEPTH,
            first_after_reselect_held=int(first_ok),
            aes_reseeds=reseeds,
        )
        await self._depth_check(i)
        close_graded_window(self.logger)
        # Stream 2 keeps the external select, so its endpoint queue still holds its words
        # at the TRNG reset of the pop leg.
        if i == 1:
            await self._sel(resel)
        await self.sb.stop()
        self.sb = None

    async def _drain(self, i: int) -> int:
        """DRAIN_WINDOW clocks after the reselect. For stream 1 an AES PRNG reseed at
        the start of each of DRAIN_RESEEDS equal parts, so the crypto clients take
        words; the pool takes stream 2 words while it has room. Returns the reseeds."""
        parts = DRAIN_RESEEDS if i == 1 else 1
        for _ in range(parts):
            if i == 1:
                await self.aes._wr(AES_TRIGGER, AES_TRIGGER_PRNG_RESEED)
            await self._clocks(DRAIN_WINDOW // parts)
        return parts if i == 1 else 0

    async def _depth_check(self, i: int) -> None:
        """CHK-EDN-FIFO-DEPTH: the endpoint queue of stream i holds ENDPOINT_FIFO_DEPTH
        words (hw/sys/sep/doc/trng.adoc:30-31) and keeps them when the select goes from
        internal to external (trng.adoc:106-110: an unselected internal endpoint "is
        backpressured and retains queued data", with no automatic flush).

        The select write waits for a full queue with its output held (tvalid 1, tready 0)
        and no push for ADAPTER_QUIET clocks. From before that write to the end of the
        hold: no pop, no push, and on every clock tvalid 1, tready 0 and the same known
        head word. After the select readback the output stays held for ADAPTER_QUIET
        clocks (``held_since_select``) and the count, the pushes minus the pops since the
        output last read empty, is ENDPOINT_FIFO_DEPTH. Positive probes in the same line:
        at least ENDPOINT_FIFO_DEPTH pushes seen on the push tap, the select reads 0x7.
        Each wait is bounded by SETTLE_CAP and a timeout fails. A pass releases the held
        depth cell of the stream."""
        t = self.trace
        expect = ENDPOINT_FIFO_DEPTH
        full = await self._until(
            lambda: t.occ[i] >= expect and t.quiet[i] >= ADAPTER_QUIET, SETTLE_CAP
        )
        # Baselines before the write: a word can leave the queue on the clock of the
        # select change, which is before the readback returns.
        occ0, pops0, pushes0 = t.occ[i], t.pops[i], t.pushes[i]
        t.begin()
        got = await self._sel(SEL_MASK)
        clk0 = t.clk

        def held() -> int:
            return min(t.quiet[i], t.clk - clk0)

        n = await self._until(lambda: held() >= ADAPTER_QUIET, SETTLE_CAP)
        await self._clocks(2)
        held_clk = held()
        rows = t.end()
        pops, pushes = t.pops[i] - pops0, t.pushes[i] - pushes0
        # An X or Z head word reads None and fails: None never matches.
        head = _word(rows[0].idata, i) if rows else None
        head_kept = head is not None and all(
            _bit(r.iv, i) == 1 and _bit(r.ir, i) == 0 and _word(r.idata, i) == head for r in rows
        )
        self.chk.info("EDN-PUSH-GAP", stream=i, max_push_gap=t.max_gap[i], quiet=ADAPTER_QUIET)
        fields = {
            "stream": i,
            "occ": t.occ[i],
            "expected": expect,
            "occ_before_select": occ0,
            "pushes": t.run_push[i],
            "pops_since_select": pops,
            "quiet_clk": t.quiet[i],
            "held_since_select": held_clk,
            "pushes_since_select": pushes,
            "head": f"0x{head:08x}" if head is not None else "na",
            "head_kept": int(head_kept),
            "head_clk": len(rows),
            "sel": f"0x{got:x}",
        }
        if full is None:
            fields["reason"] = f"timeout:full bound={SETTLE_CAP}"
        elif pops:
            fields["reason"] = "hold_broken"
        elif pushes or not head_kept:
            fields["reason"] = "queue_changed"
        elif n is None:
            fields["reason"] = f"timeout:quiet bound={SETTLE_CAP}"
        ok = (
            "reason" not in fields
            and got == SEL_MASK
            and occ0 == expect
            and t.occ[i] == expect
            and t.run_push[i] >= expect
            and t.quiet[i] >= ADAPTER_QUIET
            and held_clk >= ADAPTER_QUIET
        )
        if self._grade("EDN-FIFO-DEPTH", ok, **fields):
            await self._release(XHS_PASS_FIFO_DEPTH[i])

    async def _pop_leg(self, sp: StreamPlan) -> None:
        """CHK-POOL-DATA: each pop answers OKAY with the next pair in order, and the
        settled fifo_level equals the model level min(32, completed pairs - pops). A pair
        left pending at level 32 completes after the next pop; a beat still pending H
        clocks after that pop response fails (``reason=timeout:pending_feed``). Each
        passing line releases the held pool stall and pool pop cells.

        The TRNG reset before the fill meets a pool endpoint queue with words in it
        (control). The internal select after the reset moves a word that the queue kept
        into the empty pool, where the fill level shows it."""
        h = self.plan.hold
        queued, pops0 = self.trace.occ[2], self.trace.pops[2]
        await self._trng_reset()
        popped = self.trace.pops[2] - pops0
        internal = SEL_MASK & ~sp.bit
        got = await self._sel(internal)
        # Two words make one pool entry.
        self._ctrl(
            "POOL-DATA",
            queued >= 2 and popped == 0 and got == internal,
            queue_words=queued,
            pops_to_release=popped,
            sel=f"0x{got:x}",
        )
        await self._clocks(POOL_QUIET)
        got = await self._sel(sp.pop_sel)
        self._ctrl("POOL-DATA", got == sp.pop_sel, sel=f"0x{got:x}")
        self._open()
        sent: list[int] = []
        completed = 0
        pops = 0
        # Counter value of port 2 at the offer of a pair that stays pending at level 32.
        pend_base: int | None = None
        for a in sp.fill_pairs:
            sent.append(a)
            self.ext.send(2, [a, a])
            if await self._settle_pairs(2, 2, SETTLE_CAP) is not None:
                completed += 1
        lvl, reads = await self._status_settled()
        expect = min(POOL_DEPTH, completed - pops)
        fill_reason = {} if reads > 0 else {"reason": "timeout:settle"}
        if self._grade(
            "POOL-DATA", reads > 0 and lvl == expect, **fill_reason, op="fill", level_after=lvl,
            expect_level=expect, settle_reads=reads, pairs=len(sent),
        ):  # fmt: skip
            await self._release(XHS_PASS_STALL[1] | XHS_PASS_POOL_POP)
        feeds = list(sp.feed_pairs)
        # Corner run: feeds to model level 32, one feed offered at level 32 and a pop that
        # lets it in, a pop to 31, then a feed to 32 and a pop as the next operation, with
        # no pair staged behind that feed.
        corner = ["feed"] * (POOL_DEPTH - expect) + ["feed_full", "pop", "pop", "feed", "pop"]
        for k, op in enumerate(corner + list(sp.ops)):
            model = min(POOL_DEPTH, completed - pops)
            if op == "pop" and model == 0:
                op = "status"
            if op == "feed" and model == POOL_DEPTH and k >= len(corner):
                op = "status"
            fields: dict = {"op": op, "level_before": model}
            ok = True
            if op in ("feed", "feed_full"):
                a = feeds.pop(0)
                sent.append(a)
                base = self.trace.ext_xfers[2]
                self.ext.send(2, [a, a])
                if await self._settle_pairs(2, 2, SETTLE_CAP) is not None:
                    completed += 1
                elif op == "feed_full" and self.trace.stall[2] >= h:
                    pend_base = base
                else:
                    ok = False
                    fields["reason"] = f"timeout:feed bound={SETTLE_CAP}"
            elif op == "pop":
                resp, data = await self._pop()
                want = (sent[pops] << 32) | sent[pops]
                pops += 1
                ok = resp == RESP_OKAY and data == want
                fields.update(pop=pops, resp=resp, data=f"0x{data:016x}", expect=f"0x{want:016x}")
                if pend_base is not None:
                    # The pop makes room, so the pending pair must complete: a beat still
                    # pending H clocks after the pop response is a stall and fails.
                    if await self._settle_pending(pend_base, SETTLE_CAP):
                        completed += 1
                        pend_base = None
                    else:
                        ok = False
                        fields["reason"] = f"timeout:pending_feed hold={h}"
            lvl, reads = await self._status_settled()
            expect = min(POOL_DEPTH, completed - pops)
            if reads < 0:
                ok = False
                fields.setdefault("reason", "timeout:settle")
            fields.update(
                level_after=lvl,
                expect_level=expect,
                settle_reads=reads,
                pending=int(pend_base is not None),
            )
            if self._grade("POOL-DATA", ok and lvl == expect, **fields):
                await self._release(XHS_PASS_STALL[1] | XHS_PASS_POOL_POP)
            if "reason" in fields:
                break
        close_graded_window(self.logger)
        await self._drop_source(2)

    # --- legs after both streams -------------------------------------------------------
    async def _irq_leg(self) -> None:
        """CHK-EXT-IRQ: ext_trng_irq_i = 1 gives vector bit 16 = 1, and 0 gives 0.
        CHK-EXT-IRQ-HOLD: bit 16 follows each drive within IRQ_FOLLOW clock edges, and
        then equals the input on each of the IRQ_HOLD clocks the input keeps the level.
        The text states that SEP adds no edge detection or pulse stretching, and puts
        the two-flop resynchronizer in the PIC gateway, after vector bit 16
        (``hw/sys/sep/doc/interrupts.adoc``, source 17)."""
        dut = cocotb.top
        vec = dut.sep_internal_interrupts_probe_o
        mask = 1 << VEC_EXT_IRQ

        def bit16() -> int:
            return (self.rd(vec, mask) >> VEC_EXT_IRQ) & 1

        before = bit16()
        self._ctrl("EXT-IRQ", before == 0, vec16_before=before)
        self._open()
        for level in (1, 0):
            await RisingEdge(dut.clk_i)
            self.ext.set_irq(level)
            n = await self._until(lambda lv=level: bit16() == lv, IRQ_BOUND)
            fields = {"irq_i": level, "vec16": bit16(), "clk": n if n is not None else "na"}
            if n is None:
                fields["reason"] = f"timeout:vec16 bound={IRQ_BOUND}"
            self._grade("EXT-IRQ", n is not None, **fields)
            if n is None:
                break
            held = 0
            for _ in range(IRQ_HOLD):
                await RisingEdge(dut.clk_i)
                held += int(bit16() == self.rd(dut.ext_trng_irq_drive_i, 1))
            self._grade(
                "EXT-IRQ-HOLD",
                n <= IRQ_FOLLOW and held == IRQ_HOLD,
                irq_i=level,
                follow_clk=n,
                follow_max=IRQ_FOLLOW,
                vec16_eq_irq_i_clk=held,
                hold=IRQ_HOLD,
            )
        close_graded_window(self.logger)

    async def _lock(self, value: int, *, locked: bool = False) -> int:
        self.reg.locked = locked
        try:
            await self.reg._wr(LOCK_ADDR, value)
        finally:
            self.reg.locked = False
        return await self.reg._rd(LOCK_ADDR) & LOCK_MASK

    async def _lock_leg(self) -> None:
        """CHK-SEL-LOCK: after the lock write of 1, a write of 0 leaves it at 1, a
        select write leaves the old value, and a TRNG reset leaves the lock at 1. The
        write of 0 to the lock must answer OKAY: ``lock`` is ``sw=rw`` with ``woset``
        (``hw/sys/sep/regs/blocks/sep_cpu_ctrl/sep_cpu_ctrl.rdl:336-347``), so the
        lock does not refuse the write (AMBA IHI 0022 Issue E, A3.4.4), and an error code
        is a refusal of the access (``doc/trm/src/memory_map.adoc:82-93``). The select
        write under the lock must get a B response of any code; the code is logged as
        INFO-SEL-LOCK-RESP and is not graded.
        Controls: the pre-lock write of a lands and a differs from the value held
        before it (the plan draws a away from that value); the TRNG reset probe rises
        and falls (clocks logged)."""
        plan = self.plan
        held = await self.reg._rd(SEL_ADDR) & SEL_MASK
        self._open()
        pre = await self._sel(plan.a)
        self._ctrl(
            "SEL-LOCK",
            pre == plan.a and held != plan.a,
            held_sel=f"0x{held:x}",
            pre_lock_sel=f"0x{pre:x}",
        )
        await self._clocks(plan.idle_gap)
        lock1 = await self._lock(LOCK_MASK)
        lock0 = await self._lock(0, locked=True)
        write0_b = self.reg.bresp
        kept = await self._sel(plan.b, locked=True)
        sel_b = self.reg.bresp
        self.chk.info(
            "SEL-LOCK-RESP", leg="lock", sel_write_bresp=resp_name(sel_b), chk="CHK-SEL-LOCK"
        )
        rise, fall = await self._trng_reset()
        self._ctrl(
            "SEL-LOCK",
            rise < TRNG_RESET_CAP and fall < TRNG_RESET_CAP,
            trng_reset_rise_clk=rise, trng_reset_fall_clk=fall, cap=TRNG_RESET_CAP,
        )  # fmt: skip
        lock_r = await self.reg._rd(LOCK_ADDR) & LOCK_MASK
        sel_r = await self.reg._rd(SEL_ADDR) & SEL_MASK
        self.pre_global = (lock_r, sel_r)
        self._grade(
            "SEL-LOCK",
            lock1 == LOCK_MASK and lock0 == LOCK_MASK and write0_b == RESP_OKAY
            and kept == plan.a and sel_b >= 0 and lock_r == LOCK_MASK and sel_r == plan.a,
            lock=lock1, write0_lock=lock0, write0_bresp=resp_name(write0_b), sel_kept=f"0x{kept:x}",
            tried=f"0x{plan.b:x}", sel_write_b_seen=int(sel_b >= 0),
            after_trng_reset_lock=lock_r, ctrl_sel=f"0x{sel_r:x}", pre_lock_sel=f"0x{pre:x}",
        )  # fmt: skip

    async def _global_reset(self) -> None:
        await self.pulse_rst_ni()
        self.swrst.value = SW_RESET_N_RESET_DEFAULT

    async def _global_leg(self) -> None:
        """CHK-SEL-GLOBAL: after a rst_ni pulse the lock is 0 and the select is 0x7."""
        pre_lock, pre_sel = self.pre_global
        self._ctrl(
            "SEL-GLOBAL",
            pre_lock == LOCK_MASK and pre_sel != SEL_RESET,
            pre_lock=pre_lock,
            pre_sel=f"0x{pre_sel:x}",
        )
        # The window stays open across the global reset (the graded stimulus).
        await self._global_reset()
        lock = await self.reg._rd(LOCK_ADDR) & LOCK_MASK
        sel = await self.reg._rd(SEL_ADDR) & SEL_MASK
        close_graded_window(self.logger)
        self._grade(
            "SEL-GLOBAL",
            lock == 0 and sel == SEL_RESET,
            lock=lock,
            sel=f"0x{sel:x}",
            pre_lock=pre_lock,
            pre_sel=f"0x{pre_sel:x}",
        )

    async def _lockfirst_leg(self) -> None:
        """CHK-SEL-LOCKFIRST: with the lock set before any select write, a select write
        leaves the select at 0x7. That write must get a B response of any code; the
        code is logged as INFO-SEL-LOCK-RESP and is not graded.
        Control: after a rst_ni pulse a select write lands."""
        self._open()
        lock = await self._lock(LOCK_MASK)
        sel = await self._sel(0, locked=True)
        sel_b = self.reg.bresp
        self.chk.info(
            "SEL-LOCK-RESP",
            leg="lockfirst",
            sel_write_bresp=resp_name(sel_b),
            chk="CHK-SEL-LOCKFIRST",
        )
        close_graded_window(self.logger)
        await self._global_reset()
        lock_after = await self.reg._rd(LOCK_ADDR) & LOCK_MASK
        lands = await self._sel(0)
        ctrl = lock_after == 0 and lands == 0
        self._ctrl("SEL-LOCKFIRST", ctrl, ctrl_after_reset_write_lands=int(ctrl))
        self._grade(
            "SEL-LOCKFIRST",
            lock == LOCK_MASK and sel == SEL_RESET and sel_b >= 0,
            lock=lock,
            write="0x0",
            sel_write_b_seen=int(sel_b >= 0),
            sel=f"0x{sel:x}",
            ctrl_after_reset_write_lands=int(ctrl),
        )
