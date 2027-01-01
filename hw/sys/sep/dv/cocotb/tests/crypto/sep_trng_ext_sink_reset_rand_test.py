# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The TRNG reset with an external source: adapter and pool clear, traffic pause and
resume, and the crypto client requests pending across the clear.

Contract (``hw/sys/sep/doc/reset_controller.adoc``, Resetting the TRNG;
``hw/sys/sep/doc/trng.adoc``, Reset and Recovery Boundaries;
``hw/sys/sep/doc/entropy_pool.adoc``):
  * While the TRNG reset is active the post-mux crypto and pool adapters and the
    pool clear, also when external inputs are selected; the pool AXI responder
    stays accessible.
  * External traffic pauses during the clear and resumes when it ends,
    independently of the internal generators.
  * A client request (AES, KMAC, OTBN RND, OTBN URND) pending during the clear gets
    no acknowledge, stays asserted and is served with fresh data afterwards.
  * A word that the crypto adapter acknowledges to a client just before the clear
    is the word that the client takes: native requests receive no acknowledgement
    during the clear (``trng.adoc``), the EDN asserts the acknowledge with fresh
    values on the bus (OpenTitan ``edn/README.md``). OTBN RND takes its value
    directly from the EDN (``otbn/doc/theory_of_operation.md``), and every external
    word carries FIPS provenance 1 into ``edn_fips`` (``trng.adoc``, FIPS
    Provenance), so OTBN RND sets no ``rnd_fips_chk_fail`` across the clear.

Run mode: no_cpu (``lsu_stub_all_live``), ``+skip_fuse_sense``, no noise force.
Baseline ``SW_RESET_N`` = 0x36 (TRNG, KMAC, AES and OTBN released; Key Manager,
HMAC and ABR held) and ``EXT_TRNG_SRC_SEL`` = 0x6 (streams 1 and 2 external,
stream 0 internal and idle); both read back as written (``CTRL-XRST-BASELINE``).
ESRC, CSRNG and EDN stay uninitialized: every word a client or the pool takes comes
from the external stream driver (``env/sep_ext_trng_stream.py``). A per-clock trace
of this leaf reads the external port taps, the client request, acknowledge and word
probes and
``trng_reset_active_probe_o`` after each falling edge, the phase of the driver.

Randomization (``SepSeededRng`` from the run seed, drawn before the first client
operation): the reset moment (a fraction of the pool fill time), the extra reset
hold (0 to 200 clocks), N (4 to 24 pairs), M (2 to 8 pairs), the client order of the
pre-reset leg and of the trials, the trial delay (0 to 32 clocks), the unique
non-zero beat words, the AES key row, plaintext and block count, the KMAC message,
and the OTBN read counts. A reset moment, hold or delay of 0 clocks runs as 1 clock.
The adapter-clear leg is fixed: every seed runs the same sweep of write delays; only
the beat words come from the seed.

Adapter-clear leg (after the consumer trials), for each client in (KMAC, OTBN RND,
OTBN URND) and each write delay d in 0 to 9 clocks: the client starts an entropy
burst (KMAC ``CMD.entropy_req``; OTBN RND 16 whole-WSR RND reads, each stored to
DMEM, DMEM filled with a sentinel first; OTBN URND the URND reseed at EXECUTE)
while stream 1 offers unique words. The SEP_RESET_CTRL write that puts only the
TRNG in reset (0x36 to 0x16) issues d clocks after the first adapter acknowledge
of the client, with no other bus access from that acknowledge to the clear. With
the random synchronizer delay off, the write-to-clear latency is fixed and the
client is acknowledged about every ten clocks, so the sweep places the clear at
every phase of one acknowledge period. With the delay on, neither is fixed.
The phase of a trial is the clocks from the last adapter acknowledge of the client
to the rise of ``trng_reset_active_probe_o``.

Pool read in flight (after the pool leg, outside the graded window): one pool DATA
read started together with the TRNG reset write, with one word in the pool.
``CHK-XRST-POOL-INFLIGHT`` grades the stated outcome: the responder is not reset and
stays responsive (``reset_controller.adoc``), so the read completes; a DATA read pops
the word or, on an empty pool, returns SLVERR (``entropy_pool.adoc``), so the response
is SLVERR or OKAY with the sent pair. Control: one word in the pool, the read address
handshake at or before the reset rise and the R handshake of the read on the DUT
``s_axi`` port not before it.
``INFO-XRST-POOL-DATA-INFLIGHT`` logs which of the two outcomes occurs, the data and the
clocks from the read address handshake to the reset rise and from the rise to the
response (no text states which outcome wins the race).

Checkers:
  CHK-XRST-POOL    a pool STATUS read issued and answered inside the clear returns
                   OKAY and fifo_level 0. Control: fifo_level = N before the reset.
  CHK-XRST-PAUSE   no transfer completes at an active external stream inside the
                   clear while the driver holds tvalid: tready is a known 0 on
                   every clock of the clear with tvalid 1. Controls per stream:
                   tvalid is 1 on the first clock of the clear, so a clear that
                   reaches an adapter late meets a beat; transfers before and after
                   the clear; on stream 1 fewer beats since the set-up clear of the
                   pool leg than the crypto adapter stages, so it has room at the
                   rise.
  CHK-XRST-RESUME  the first transfer of each active stream after the clear comes
                   within 16 x t_xfer + 64 clocks, with no internal set-up. t_xfer
                   is the handshake of the second fill beat, which follows no clear,
                   so a late resume does not raise the bound.
  CHK-XRST-STALE   after the release fifo_level = M and the M pops return the new
                   pairs in order. Controls: pre_reset_level at least 1, and the
                   pool packer holds a half-packed word (one beat of a pair) when
                   the reset asserts. Control ``CTRL-XRST-STALE-ADAPTER``, also with
                   the random synchronizer delay on: a stream-2 beat transfers on
                   the last clock before the rise, so the pool adapter holds a word
                   there, and the pool gets no acknowledge between the reset write
                   and the rise, so the packer still holds the half-packed word.
  CHK-XRST-CLIENT  before the reset each word a client accepts and each 32-bit word of
                   each 256-bit OTBN RND value is a sent word, and the acknowledge and
                   word of the client lane read no X/Z; the AES and KMAC results equal
                   the goldens, and OTBN ``ERR_BITS`` reads 0 after each operation
                   (``otbn/doc/theory_of_operation.md`` :137). An OTBN client gets at
                   least one acknowledge after its EXECUTE write.
  CHK-XRST-CLIENT-CLEAR  per client: the request pending in the clear stays 1 with no
                   acknowledge while the driver offers stream-1 words (tvalid = 1),
                   and both vectors read no X/Z there; after the release it is
                   acknowledged with words sent after the clear; no client accepts
                   a word offered before the set-up clear or a word that the
                   source never offered, also in a trial that repeats; the client
                   lane reads no X/Z request or acknowledge before the rise and no
                   X/Z acknowledge or word after the release, and no lane reads an
                   X/Z acknowledge or word from the start of the stale-word
                   set-up on; the results equal the goldens and OTBN ``ERR_BITS``
                   reads 0. A trial served before the clear repeats; its operation
                   error, timeout or golden mismatch fails the check. A
                   request that is low at the rise and had no acknowledge since it rose
                   fails the check too, and its trial does not repeat.
                   Controls: the same client was acknowledged in the pre-reset leg,
                   the held beat shows on at least one clock of the clear, and at
                   least one stale word is buffered at the set-up clear.
  CHK-XRST-URNDFIRST  per OTBN RND trial: after the ``CMD`` = EXECUTE write the
                   first rise of ``crypto_edn_req_o[3]`` (OTBN URND) comes on a
                   clock strictly before the first rise of ``crypto_edn_req_o[2]``
                   (OTBN RND). OTBN reseeds the URND PRNG from the EDN when it starts
                   execution, before it fetches the instruction at address zero
                   (``vendor/lowRISC/opentitan/upstream/hw/ip/otbn/doc/theory_of_operation.md``
                   :80, :132-134; ``otbn.hjson`` ``SecSkipUrndReseedAtStart``
                   default 0), and RND asks the EDN only on a read or a prefetch
                   (ToO:66, :70-71); the program reads RND first at its third
                   instruction. Client numbers: ``hw/sys/sep/doc/trng.adoc`` :95.
                   Control ``CTRL-XRST-URNDFIRST``: bit 3 reads 0 on every traced
                   clock up to the clock on which the ``CMD`` write is queued, so the
                   rise is the EXECUTE reseed and not an earlier request.
  CHK-ADAPTER-CLEAR-WARMUP  the KMAC operation that starts the adapter-clear leg
                   returns its golden digest with no error of the operation.
  CHK-ADAPTER-CLEAR-HOLD  per adapter-clear trial: on every clock with
                   ``src_req_i && src_ack_o`` of a client synchronizer, the word the
                   client takes (``crypto_edn_sync_data_o``) equals the word that
                   the adapter acknowledged to that client (``crypto_edn_ack_o``
                   with ``crypto_edn_bus_o``), and that word is a sent word; no
                   handshake without an acknowledged word. No client is acknowledged
                   from the second clock of the clear to its end. Every word that the
                   adapter acknowledges after the clear transferred on stream 1 after
                   it (``reset_controller.adoc``: the adapters clear their buffered
                   state and the requests are serviced with fresh entropy), and the
                   client of the trial gets at least one. Control per client:
                   each write issues d clocks after the acknowledge. With the random
                   synchronizer delay off also: a trial with phase 5 to 9 passes, a
                   trial with phase 1 to 3 exists, a trial has a request with no
                   acknowledge and a word in the adapter at the rise, and the trials
                   reach every phase of one acknowledge period. With the delay on,
                   these four are logged only.
  CHK-ADAPTER-CLEAR-RND   per OTBN RND trial of the leg: the program ends with
                   ``ERR_BITS`` 0 and all 128 DMEM words are sent words (no
                   sentinel left). Controls: before EXECUTE of each trial, all
                   128 DMEM words read back as the sentinel, so a word kept from
                   an earlier trial cannot pass; with the random synchronizer
                   delay off, a trial with phase 5 to 9 passes and a trial with
                   phase 1 to 3 exists. With the delay on, these two are logged
                   only.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, FallingEdge, NextTimeStep, ReadOnly, RisingEdge
from env.sep_aes_golden import aes_encrypt_words
from env.sep_cdc_mode import cdc_extra_cycles
from env.sep_chk_log import SepChkLog
from env.sep_crypto_kat_rows import AES_KEY_ROWS, KMAC_SAMPLE_KEY_ROW
from env.sep_ext_trng_stream import SepExtTrngStream
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_kmac_golden import kmac_family_words
from env.sep_reg_meta import KMAC, OTBN, SEP_CPU_CTRL
from env.sep_rv32_asm import A0, ECALL, T1, addi, csrr, sw
from env.sep_seeded_rng import SepSeededRng
from sep_base_test import sep_base_test
from sep_monitor_life import MonitorLife
from seq_lib.sep_aes_seq import (
    AES_CTRL_SHADOWED,
    AES_KEY_LEN_256,
    AES_MODE_ECB,
    AES_OP_ENC,
    AES_PRS_RATE_PER_1,
    SepAes,
    build_aes_ctrl,
)
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_entropy_pool_seq import (
    POOL_POP,
    POOL_STATUS,
    RESP_OKAY,
    RESP_SLVERR,
    SepEntropyPool,
    pool_level,
)
from seq_lib.sep_kmac_seq import (
    KMAC_CMD,
    KMAC_ERR_CODE,
    KMAC_INTR_KMAC_ERR,
    KMAC_INTR_STATE,
    SepKmac,
    SepKmacCfg,
)
from seq_lib.sep_otbn_seq import SepOtbn

TEST = "sep_trng_ext_sink_reset_rand_test"

SEL_ADDR = SEP_CPU_CTRL.addr("EXT_TRNG_SRC_SEL")
SEL_EXT_12 = 0x6
PARKED = ("hmac", "abr")
CMD_ENTROPY_REQ = KMAC.field_mask("CMD", "entropy_req")

CLIENTS = ("aes", "kmac", "otbn_rnd", "otbn_urnd")
CLIENT_BIT = {"aes": 0, "kmac": 1, "otbn_rnd": 2, "otbn_urnd": 3}
# OTBN URND CSR (``vendor/lowRISC/opentitan/upstream/hw/ip/otbn/data/csr.yml``).
CSR_URND = 0xFC1

TRNG_RESET_CAP = 4_000
SETTLE_CAP = 20_000
OP_CAP = 400_000
TRIAL_REPEATS = 4
STATUS_AGREE_READS = 64
WORD_POOL = 20_000
# Pool-path settle: no stream-2 transfer (port or post-mux) and no pool EDN
# acknowledge for this many clocks before a graded STATUS read. A pool word takes
# about 4 clocks from the adapter to the pool (stage FIFO, endpoint, EDN handshake);
# the window is 16 x that. A word that lands later shows as a level mismatch.
POOL_QUIET = 64
# Stale words offered to the empty crypto adapter before the set-up clear of each
# consumer trial, and the clocks allowed for them to reach the staging FIFO.
STALE_WORDS = 4
STALE_SETTLE = 64
# Clocks from the rise of the probe until the held stream-1 beat shows on the port.
HOLD_SHOW_CAP = 16
# Stream-1 beats offered during the pool fill. With no client consuming, they stay in
# the crypto adapter, which stages S1_STAGE_WORDS words (``hw/sys/sep/doc/trng.adoc``,
# figure "SEP TRNG and DRBG entropy distribution": a four-entry staging FIFO).
POOL_LEG_S1_BEATS = 1
S1_STAGE_WORDS = 4
# Back-to-back beats queued per stream to arrive at or just before the rise of the graded
# clear, and the clocks they stay offered in the clear before the source reset.
RISE_BEATS = 12
RISE_HOLD = 4

# Adapter-clear leg. Each client gets one trial per write delay of AC_DELAYS, one
# acknowledge period of a client that keeps requesting, so with the
# random synchronizer delay off, whatever the fixed write-to-clear latency is, some
# delay puts the clear 1 to 3 clocks after an acknowledge (AC_WINDOW) and some delay
# puts it well away from one (AC_AWAY).
AC_CLIENTS = ("kmac", "otbn_rnd", "otbn_urnd")
AC_DELAYS = tuple(range(10))
AC_WINDOW = (1, 2, 3)
AC_AWAY = (5, 6, 7, 8, 9)
# Clocks the TRNG reset is held after the rise of the probe.
AC_HOLD = 16
# Bound of the wait for the first adapter acknowledge of the client in a trial.
AC_TRIGGER_CAP = 200_000
# OTBN RND: whole-WSR reads of RND, each stored to DMEM, so every EDN word of every
# RND value is read back, and the requests last well past the clear.
AC_RND_FETCHES = 16
AC_RND_WORDS = 8 * AC_RND_FETCHES
AC_SENTINEL_BASE = 0x5A5A_A5A5
# bn.wsrr w0, RND: scheme wcsr (``otbn/data/enc-schemes.yml``), WSR 1 is RND
# (``otbn/data/wsr.yml``).
BN_WSRR_W0_RND = 0x0010_700B
# bn.sid x2, 0(x6): DMEM[x6] = the WDR that x2 names (the key-dump program encoding).
BN_SID_X2_X6 = 0x0023_500B
ERR_RND_FIPS = OTBN.field_mask("ERR_BITS", "rnd_fips_chk_fail")


def _le_words(data: bytes) -> list[int]:
    return [int.from_bytes(data[i : i + 4], "little") for i in range(0, len(data), 4)]


def _golden_field(client: str, res: dict) -> int | str:
    """AES and KMAC have a golden compare; OTBN RND and URND have none (``na``)."""
    return int(res["golden_ok"]) if client in ("aes", "kmac") else "na"


def _err_field(res: dict) -> str:
    """OTBN ``ERR_BITS`` of a completed operation; ``na`` for AES, KMAC and an error."""
    return f"0x{res['err_bits']:08x}" if "err_bits" in res else "na"


def _kill(task) -> None:
    """End a client task that did not finish within its bound."""
    if task.done():
        return
    stop = getattr(task, "cancel", None) or task.kill
    stop()


def otbn_csr_prog(csr: int, reads: int) -> tuple[int, ...]:
    """OTBN program: ``reads`` reads of ``csr``, each stored to DMEM word k, then ecall."""
    prog = [addi(T1, 0, 0)]
    for k in range(reads):
        prog += [csrr(A0, csr), sw(A0, T1, 4 * k)]
    return tuple(prog + [ECALL])


def otbn_rnd_wsr_prog(fetches: int) -> tuple[int, ...]:
    """OTBN program: x2 = 0 (WDR w0), x6 = 0; per fetch w0 = RND, DMEM[x6] = w0,
    x6 += 32; then ecall."""
    prog = [addi(2, 0, 0), addi(6, 0, 0)]
    for _ in range(fetches):
        prog += [BN_WSRR_W0_RND, BN_SID_X2_X6, addi(6, 6, 32)]
    return tuple(prog + [ECALL])


def ac_sentinel(words) -> int:
    """DMEM fill value of the OTBN RND trials: the first value from AC_SENTINEL_BASE
    up that is no plan word, so a sentinel left in DMEM is never a sent word."""
    used = set(words)
    v = AC_SENTINEL_BASE
    while v in used:
        v += 1
    return v


# ----------------------------------------------------------------------------- plan
@dataclass(frozen=True)
class Plan:
    seed: int
    offset_frac: int  # per mille of T_fill
    extra_hold: int
    n_fill: int
    m_new: int
    pre_order: tuple[str, ...]
    trial_order: tuple[str, ...]
    trial_delay: dict
    aes_row: int
    aes_pt: tuple[int, ...]
    kmac_msg: tuple[int, ...]
    rnd_reads: int
    urnd_reads: int
    fill_pairs: tuple[int, ...]
    restart_pairs: tuple[int, ...]
    new_pairs: tuple[int, ...]
    words: tuple[int, ...]

    @property
    def aes_key(self) -> list[int]:
        return _le_words(AES_KEY_ROWS[256][self.aes_row][1])

    def describe(self) -> str:
        return (
            f"offset_frac={self.offset_frac}/1000 extra_hold={self.extra_hold} "
            f"N={self.n_fill} M={self.m_new} pre_order={','.join(self.pre_order)} "
            f"trial_order={','.join(self.trial_order)} "
            f"delay={[self.trial_delay[c] for c in CLIENTS]} "
            f"aes_row={AES_KEY_ROWS[256][self.aes_row][0]} aes_blocks={len(self.aes_pt) // 4} "
            f"kmac_words={len(self.kmac_msg)} rnd_reads={self.rnd_reads} "
            f"urnd_reads={self.urnd_reads}"
        )


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    used: set[int] = set()

    def take(n: int) -> tuple[int, ...]:
        out = []
        while len(out) < n:
            w = rng.getrandbits(32)
            if w and w not in used:
                used.add(w)
                out.append(w)
        return tuple(out)

    offset_frac = rng.randrange(0, 1001)
    extra_hold = rng.randrange(0, 201)
    n_fill = rng.randrange(4, 25)
    m_new = rng.randrange(2, 9)
    pre = list(CLIENTS)
    rng.shuffle(pre)
    trial = list(CLIENTS)
    rng.shuffle(trial)
    delay = {c: rng.randrange(0, 33) for c in CLIENTS}
    aes_row = rng.randrange(len(AES_KEY_ROWS[256]))
    aes_pt = take(4 * rng.randrange(1, 5))
    kmac_msg = take(rng.randrange(1, 17))
    rnd_reads = rng.randrange(1, 9)
    urnd_reads = rng.randrange(1, 9)
    fill = take(n_fill)
    restart = take(64)
    new = take(m_new)
    words = take(WORD_POOL)
    return Plan(
        seed, offset_frac, extra_hold, n_fill, m_new, tuple(pre), tuple(trial), delay,
        aes_row, aes_pt, kmac_msg, rnd_reads, urnd_reads, fill, restart, new, words,
    )  # fmt: skip


# ----------------------------------------------------------------------------- trace
def _bitstr(sig) -> str:
    value = sig.value
    bits = getattr(value, "binstr", None)
    return (bits if bits is not None else str(value)).strip()


def _known(sig) -> int | None:
    bits = _bitstr(sig)
    return int(bits, 2) if bits and all(c in "01" for c in bits) else None


def _bit(v: int | None, i: int) -> int | None:
    return None if v is None else (v >> i) & 1


def _word(v: int | None, i: int) -> int | None:
    return None if v is None else (v >> (32 * i)) & 0xFFFF_FFFF


@dataclass(frozen=True)
class Row:
    """One clock, sampled after the falling edge (None = X/Z)."""

    clk: int
    ta: int | None  # trng_reset_active_probe_o
    ev: int | None  # ext_trng_tvalid_o[2:0]
    er: int | None  # ext_trng_tready_o[2:0]
    ed: int | None  # ext_trng_tdata_o[95:0]
    pool_ack: int | None  # pool_edn_ack_o
    # Per client lane (index = CLIENT_BIT), so an X/Z on one lane hides no other.
    creq: tuple[int | None, ...]  # crypto_edn_req_o[3:0]
    cack: tuple[int | None, ...]  # crypto_edn_ack_o[3:0]
    cbus: tuple[int | None, ...]  # crypto_edn_bus_o[127:0]


class _Trace:
    """Per-clock record of the probes of this leaf (rows only between begin and end)."""

    def __init__(self, dut) -> None:
        self.dut = dut
        self.clk = 0
        self.rows: list[Row] = []
        self.recording = False
        self.ext_xfers = [0, 0, 0]
        self.stall = [0, 0, 0]
        # Clocks since the last stream-2 transfer or pool EDN acknowledge.
        self.pool_quiet = 0
        # Clock of the last rise of trng_reset_active_probe_o.
        self.rise_clk = 0
        self.life = MonitorLife("EXT-SINK-RESET-TRACE", lambda: self.clk)

    def start(self) -> "_Trace":
        self.life.start(self._run())
        return self

    async def stop(self) -> None:
        await self.life.stop()

    def begin(self) -> None:
        self.rows = []
        self.recording = True

    def end(self) -> list[Row]:
        self.recording = False
        rows, self.rows = self.rows, []
        return rows

    def snapshot(self) -> list[Row]:
        return list(self.rows)

    async def _run(self) -> None:
        d = self.dut
        prev_ta: int | None = 0
        while True:
            await FallingEdge(d.clk_i)
            await ReadOnly()
            self.clk += 1
            ta = _known(d.trng_reset_active_probe_o)
            if ta == 1 and prev_ta != 1:
                self.rise_clk = self.clk
            prev_ta = ta
            ev = _known(d.ext_trng_tvalid_o)
            er = _known(d.ext_trng_tready_o)
            for i in (1, 2):
                v, r = _bit(ev, i), _bit(er, i)
                if v == 1 and r == 1:
                    self.ext_xfers[i] += 1
                    self.stall[i] = 0
                elif v == 1 and r == 0:
                    self.stall[i] += 1
                else:
                    self.stall[i] = 0
            pool_ack = _known(d.pool_edn_ack_o)
            pool_event = (
                (_bit(ev, 2) == 1 and _bit(er, 2) == 1)
                or (_known(d.axis2_tvalid_o) == 1 and _known(d.axis2_tready_o) == 1)
                or pool_ack != 0
            )
            self.pool_quiet = 0 if pool_event else self.pool_quiet + 1
            if self.recording:
                req = _bitstr(d.crypto_edn_req_o)
                ack = _bitstr(d.crypto_edn_ack_o)
                bus = _bitstr(d.crypto_edn_bus_o)
                lanes = range(len(CLIENTS))
                self.rows.append(
                    Row(
                        self.clk,
                        ta,
                        ev,
                        er,
                        _known(d.ext_trng_tdata_o),
                        pool_ack,
                        tuple(_lane(req, c, 1) for c in lanes),
                        tuple(_lane(ack, c, 1) for c in lanes),
                        tuple(_lane(bus, c, 32) for c in lanes),
                    )
                )


def xfers(rows: list[Row], i: int) -> list[Row]:
    return [r for r in rows if _bit(r.ev, i) == 1 and _bit(r.er, i) == 1]


def acked(rows: list[Row], client: int) -> tuple[list[int | None], int]:
    """Words that client ``client`` accepts (its acknowledge with its word probe), and
    the number of clocks with an X/Z acknowledge, or an X/Z word at an acknowledge, on
    its lane."""
    words = [r.cbus[client] for r in rows if r.cack[client] == 1]
    xz = sum(1 for r in rows if r.cack[client] is None) + words.count(None)
    return words, xz


class _ClearHoldMon:
    """Per-clock record, after each falling edge, of the adapter side and the client
    side of the four crypto EDN clients, for the adapter-clear leg.

    Adapter side: ``crypto_edn_ack_o[i]`` with the word ``crypto_edn_bus_o``. Client
    side: the synchronizer handshake ``crypto_edn_sync_req_o[i] &&
    crypto_edn_sync_ack_o[i]`` with the word ``crypto_edn_sync_data_o``. One adapter
    acknowledge gives one client handshake, in order, so each handshake takes the
    oldest acknowledged word of its client. While a trial is armed, a handshake that
    takes another word, a word that is not a sent word, a handshake with no
    acknowledged word, or an X/Z request or acknowledge of the armed client is a
    recorded failure. ``ack_in_clear`` counts the acknowledges of any client in the
    clear after its first clock; an X/Z acknowledge counts as one.

    ``buffered`` is the number of words in the adapter: the stream-1 transfers minus the
    acknowledges since the last clear. The monitor starts on an empty adapter.

    ``since_clear`` holds the words of the stream-1 transfers since the last clear. In
    an armed trial each word that the adapter acknowledges to any client after the clear
    is one of them. A beat that the source holds on the port across the clear transfers
    after it, so it is one of them too.
    """

    def __init__(self, dut, sent: set[int]) -> None:
        self.dut = dut
        self.sent = sent
        self.clk = 0
        self.prev_ta = 0
        self.last_ack: list[int | None] = [None] * len(CLIENTS)
        self.pending: list[list[int | None]] = [[] for _ in CLIENTS]
        self.buffered = 0
        self.since_clear: set[int | None] = set()
        self.armed: int | None = None
        self.life = MonitorLife("ADAPTER-CLEAR-MON", lambda: self.clk)
        self._clear_trial()

    def _clear_trial(self) -> None:
        self.arm_clk = self.clk
        self.trig_clk: int | None = None
        self.write_clk: int | None = None
        self.rise_clk: int | None = None
        self.phase: int | None = None
        self.ack_clks: list[int] = []
        self.handshakes = 0
        self.armed_handshakes = 0
        self.bad: list[str] = []
        self.zero_taken = 0
        self.unmatched = 0
        self.xz = 0
        self.pending_at_clear: int | None = None
        self.taken_after_clear = 0
        self.ack_in_clear = 0
        self.waiting_at_rise = 0
        self.acks_after_clear = 0
        self.stale: list[str] = []

    def start(self) -> "_ClearHoldMon":
        self.life.start(self._run())
        return self

    async def stop(self) -> None:
        await self.life.stop()

    def arm(self, client: str) -> None:
        self._clear_trial()
        self.armed = CLIENT_BIT[client]

    def disarm(self) -> dict:
        self.life.check()
        pre = [c for c in self.ack_clks if self.rise_clk is None or c < self.rise_clk]
        gaps = [b - a for a, b in zip(pre, pre[1:])]
        out = {
            "phase": self.phase,
            "clear_seen": int(self.rise_clk is not None),
            "latency": (
                self.rise_clk - self.write_clk
                if self.rise_clk is not None and self.write_clk is not None
                else None
            ),
            "eff_d": (
                self.write_clk - self.trig_clk
                if self.write_clk is not None and self.trig_clk is not None
                else None
            ),
            "ack_period": min(gaps) if gaps else None,
            "acks_before_clear": len(pre),
            "handshakes": self.handshakes,
            "armed_handshakes": self.armed_handshakes,
            "bad": list(self.bad),
            "zero_taken": self.zero_taken,
            "unmatched": self.unmatched,
            "xz": self.xz,
            # Acknowledged words of the armed client that its synchronizer had not
            # handed over at the rise of the clear, and that it handed over after it.
            "in_flight": min(self.pending_at_clear or 0, self.taken_after_clear),
            "pending_at_clear": self.pending_at_clear,
            "ack_in_clear": self.ack_in_clear,
            # The armed client requests, has no acknowledge and a word is in the adapter.
            "waiting_at_rise": self.waiting_at_rise,
            # Acknowledges of the armed client after the clear, and the acknowledges of
            # any client after it with a word that did not transfer after it.
            "acks_after_clear": self.acks_after_clear,
            "stale": list(self.stale),
        }
        self.armed = None
        return out

    async def _run(self) -> None:
        d = self.dut
        while True:
            await FallingEdge(d.clk_i)
            await ReadOnly()
            self.clk += 1
            armed = self.armed
            # Per-lane decode: an X/Z on one client does not hide the others.
            ack = _bitstr(d.crypto_edn_ack_o)
            bus = _bitstr(d.crypto_edn_bus_o)
            sreq = _bitstr(d.crypto_edn_sync_req_o)
            sack = _bitstr(d.crypto_edn_sync_ack_o)
            sdata = _bitstr(d.crypto_edn_sync_data_o)
            ta = _known(d.trng_reset_active_probe_o)
            xfer = (
                _bit(_known(d.ext_trng_tvalid_o), 1) == 1
                and _bit(_known(d.ext_trng_tready_o), 1) == 1
            )
            if ta == 1:
                self.since_clear.clear()
            elif xfer:
                self.since_clear.add(_lane(_bitstr(d.ext_trng_tdata_o), 1, 32))
            acks = sum(_lane(ack, c, 1) == 1 for c in range(len(CLIENTS)))
            if armed is not None and ta == 1 and self.prev_ta == 1:
                self.ack_in_clear += sum(_lane(ack, c, 1) != 0 for c in range(len(CLIENTS)))
            if armed is not None and (
                _lane(sreq, armed, 1) is None or _lane(sack, armed, 1) is None
            ):
                self.xz += 1
            for c in range(len(CLIENTS)):
                if _lane(sreq, c, 1) == 1 and _lane(sack, c, 1) == 1:
                    taken = _lane(sdata, c, 32)
                    if armed is None:
                        if self.pending[c]:
                            self.pending[c].pop(0)
                        continue
                    self.handshakes += 1
                    self.armed_handshakes += int(c == armed)
                    self.taken_after_clear += int(c == armed and self.rise_clk is not None)
                    self.zero_taken += int(taken == 0)
                    if not self.pending[c]:
                        self.unmatched += 1
                        self.bad.append(f"{CLIENTS[c]}:taken={_hx(taken)}:acked=none")
                        continue
                    want = self.pending[c].pop(0)
                    if taken is None or taken != want or want not in self.sent:
                        self.bad.append(f"{CLIENTS[c]}:taken={_hx(taken)}:acked={_hx(want)}")
                if _lane(ack, c, 1) == 1:
                    word = _lane(bus, c, 32)
                    self.pending[c].append(word)
                    self.last_ack[c] = self.clk
                    if armed is not None and self.rise_clk is not None and ta != 1:
                        self.acks_after_clear += int(c == armed)
                        if word is None or word not in self.since_clear:
                            self.stale.append(f"{CLIENTS[c]}:acked={_hx(word)}")
                    if c == armed:
                        self.ack_clks.append(self.clk)
                        if self.trig_clk is None:
                            self.trig_clk = self.clk
            if armed is not None and ta == 1 and self.prev_ta != 1 and self.rise_clk is None:
                self.rise_clk = self.clk
                self.pending_at_clear = len(self.pending[armed])
                last = self.last_ack[armed]
                self.phase = None if last is None or last < self.arm_clk else self.clk - last
                req = _lane(_bitstr(d.crypto_edn_req_o), armed, 1)
                self.waiting_at_rise = int(
                    req == 1 and _lane(ack, armed, 1) == 0 and self.buffered >= 1
                )
            self.buffered = 0 if ta == 1 else self.buffered + int(xfer) - acks
            self.prev_ta = ta if ta is not None else 0


def _lane(bits: str, i: int, width: int) -> int | None:
    """Field ``[width*i +: width]`` of a bit string, MSB first (None = X/Z there)."""
    lo = len(bits) - width * (i + 1)
    field = bits[lo : lo + width] if lo >= 0 else ""
    return int(field, 2) if field and all(c in "01" for c in field) else None


def _hx(v: int | None) -> str:
    return "X" if v is None else f"0x{v:08x}"


def _na(v) -> str:
    return "na" if v is None else str(v)


# ----------------------------------------------------------------------------- leaf
class _Reg(SepAxiRegDriver):
    _DRIVER_TAG = "XRST"


@pyuvm.test()
class sep_trng_ext_sink_reset_rand_test(sep_base_test):
    """Adapter and pool clear with an external source; pending client requests."""

    required_evidence = (
        "CHK-XRST-POOL",
        "CHK-XRST-PAUSE",
        "CHK-XRST-RESUME",
        "CHK-XRST-STALE",
        "CHK-XRST-POOL-INFLIGHT",
        "CHK-XRST-CLIENT",
        "CHK-XRST-CLIENT-CLEAR",
        "CHK-XRST-URNDFIRST",
        "CHK-ADAPTER-CLEAR-WARMUP",
        "CHK-ADAPTER-CLEAR-HOLD",
        "CHK-ADAPTER-CLEAR-RND",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        await self.bring_up_no_cpu(park=PARKED)
        self.reg = _Reg(self)
        await self.reg._wr(SEL_ADDR, SEL_EXT_12)
        sel = await self.reg._rd(SEL_ADDR) & SEP_CPU_CTRL.field_mask("EXT_TRNG_SRC_SEL", "sel")
        rst_n = await self.swrst.read_back()
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x ext_trng_src_sel=0x%x", rst_n, sel)
        seed = self.random_seed()
        plan = draw_plan(seed)
        self.logger.info("INFO-PLAN seed=%d %s", seed, plan.describe())
        self.plan = plan
        self.chk = SepChkLog(self, TEST, seed)
        self.chk.ctrl(
            "XRST-BASELINE",
            sel == SEL_EXT_12 and rst_n == self.swrst.value,
            sw_reset_n=f"0x{rst_n:02x}",
            ext_trng_src_sel=f"0x{sel:x}",
        )
        self.aes = SepAes(self)
        self.kmac = SepKmac(self)
        self.otbn = SepOtbn(self)
        self.pool = SepEntropyPool(self)
        self.trace = _Trace(dut).start()
        self.ext = SepExtTrngStream(dut, logger=self.logger).start(streams=(1, 2))
        self._wi = 0
        self.sent_s: set[int] = set()
        # Every word offered on stream 1 before a set-up clear: S, the new pairs of
        # the pool leg and the post-clear words Q of earlier trials.
        self.offered: set[int] = set()
        self.offered_q: list[set[int]] = []
        self._feeders: list = []
        self.ack_before: dict[str, int] = {}
        try:
            await self._client_leg()
            await self._pool_leg()
            await self._trials()
            await self._adapter_clear_leg()
        finally:
            close_graded_window(self.logger)
            await self._stop_feeders()
        await self.ext.stop()
        await self.trace.stop()
        self.chk.finish()

    # --- words and feeders ----------------------------------------------------------
    def _next_word(self) -> int:
        if self._wi >= len(self.plan.words):
            raise AssertionError(f"plan word pool of {WORD_POOL} words exhausted")
        w = self.plan.words[self._wi]
        self._wi += 1
        return w

    async def _feed(self, stream: int, sink: set[int], stop: list[bool], gate=None) -> None:
        """Keep one unique word offered on ``stream`` until ``stop[0]``; ``gate()`` False
        holds back the next offer."""
        clk = cocotb.top.clk_i
        while not stop[0]:
            if self.ext.pending(stream) == 0 and (gate is None or gate()):
                w = self._next_word()
                sink.add(w)
                self.ext.send(stream, [w])
            await RisingEdge(clk)

    def _start_feeder(self, stream: int, sink: set[int], gate=None) -> list[bool]:
        stop = [False]
        task = cocotb.start_soon(self._feed(stream, sink, stop, gate))
        self._feeders.append((stop, task))
        return stop

    async def _stop_feeders(self) -> None:
        for stop, task in self._feeders:
            stop[0] = True
            if not task.done():
                await task
        self._feeders = []

    async def _silence(self, *streams: int) -> None:
        """Stop the feeders; the source drops what it holds or queues."""
        await self._stop_feeders()
        for i in streams:
            if self.ext.pending(i):
                await self.ext.source_reset(i)

    # --- waits ------------------------------------------------------------------------
    async def _until(self, pred, bound: int) -> int | None:
        for n in range(bound + 1):
            if pred():
                return n
            await RisingEdge(cocotb.top.clk_i)
        return None

    async def _wait_probe(self, want: int, what: str) -> int:
        dut = cocotb.top
        for clk in range(TRNG_RESET_CAP):
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.rd(dut.trng_reset_active_probe_o, allow_unknown=True) == want:
                return clk
        raise AssertionError(f"{what}: no change within {TRNG_RESET_CAP} clocks")

    async def _trng_reset(self, hold: int = 0) -> None:
        """Set-up TRNG reset: bit 5 of SW_RESET_N to 0 then 1, bounded waits."""
        dut = cocotb.top
        await self.swrst.park("trng")
        await self._wait_probe(1, "trng reset rise")
        await RisingEdge(dut.clk_i)
        if hold:
            await ClockCycles(dut.clk_i, hold)
        await self.swrst.release("trng")
        await self._wait_probe(0, "trng reset fall")
        await RisingEdge(dut.clk_i)

    async def _status_settled(self) -> int:
        """STATUS after the pool path is quiet (``POOL_QUIET`` clocks with no stream-2
        transfer and no pool acknowledge, bound ``SETTLE_CAP``), then until two
        consecutive reads agree. A path that never goes quiet leaves the last level to
        the caller's compare."""
        await self._until(lambda: self.trace.pool_quiet >= POOL_QUIET, SETTLE_CAP)
        prev = -1
        for _ in range(STATUS_AGREE_READS):
            lvl = pool_level(await self.pool.status())
            if lvl == prev:
                return lvl
            prev = lvl
        return prev

    async def _settle(self, stream: int, n: int, bound: int) -> bool:
        base = self.trace.ext_xfers[stream]
        got = await self._until(lambda: self.trace.ext_xfers[stream] - base >= n, bound)
        return got is not None

    # --- client operations -------------------------------------------------------------
    async def _op(self, client: str, *, entropy_req: bool = False) -> dict:
        """Run one client operation; returns its result and its golden compare."""
        plan = self.plan
        if client == "aes":
            key = plan.aes_key
            await self.aes.wait_idle("pre-config")
            ctrl = build_aes_ctrl(
                sideload=False,
                operation=AES_OP_ENC,
                mode=AES_MODE_ECB,
                key_len=AES_KEY_LEN_256,
                reseed_rate=AES_PRS_RATE_PER_1,
            )
            await self.aes._wr(AES_CTRL_SHADOWED, ctrl)
            await self.aes._wr(AES_CTRL_SHADOWED, ctrl)
            await self.aes.wait_idle("post-config")
            await self.aes.load_key_iv(key)
            ct = await self.aes.run_blocks(list(plan.aes_pt))
            golden = aes_encrypt_words("ecb", key, list(plan.aes_pt))
            return {"result": ct, "golden_ok": ct == golden}
        if client == "kmac":
            cfg = SepKmacCfg(
                mode="kmac",
                sec=256,
                msg_words=list(plan.kmac_msg),
                outlen_bytes=32,
                key_words=_le_words(KMAC_SAMPLE_KEY_ROW[1]),
                key_bits=256,
            )
            if entropy_req:
                await self.kmac._wait_idle("pre-entropy-req")
                await self.kmac._wr(KMAC_CMD, CMD_ENTROPY_REQ)
            digest = await self.kmac.run_family(cfg, tag="xrst", check_done_low=True)
            golden = kmac_family_words(**cfg.golden_kwargs())
            return {"result": digest, "golden_ok": digest == golden}
        rnd = client == "otbn_rnd"
        reads = plan.rnd_reads if rnd else plan.urnd_reads
        prog = otbn_rnd_wsr_prog(reads) if rnd else otbn_csr_prog(CSR_URND, reads)
        await self.otbn.load_program(prog)
        self.exec_clk = self.trace.clk
        await self.otbn.execute()
        err = await self.otbn.read_errbits()
        if err:
            raise AssertionError(f"OTBN ERR_BITS=0x{err:08x} after EXECUTE, expected 0")
        words = await self.otbn.read_dmem_words(0, 8 * reads) if rnd else []
        return {"result": words, "golden_ok": True, "rnd_words": words, "err_bits": err}

    async def _op_caught(self, client: str, **kw) -> dict:
        """``_op`` in a forked task: a client error is returned for the check to grade."""
        try:
            return await self._op(client, **kw)
        except AssertionError as exc:
            return {"result": [], "golden_ok": False, "error": str(exc)}

    async def _client_leg(self) -> None:
        """CHK-XRST-CLIENT: every accepted word and every OTBN RND word is a sent word;
        the AES ciphertext and the KMAC digest equal their goldens; OTBN ``ERR_BITS``
        reads 0; an OTBN client is acknowledged after its EXECUTE write."""
        open_graded_window(TEST, self.logger)
        for client in self.plan.pre_order:
            bit = CLIENT_BIT[client]
            self._start_feeder(1, self.sent_s)
            self.trace.begin()
            reason = ""
            self.exec_clk = None
            res: dict = {"result": [], "golden_ok": False}
            try:
                res = await self._op(client)
            except AssertionError as exc:
                reason = f"client_error:{client}:{exc}"
            rows = self.trace.end()
            await self._stop_feeders()
            words, xz = acked(rows, bit)
            checked = list(words) + list(res.get("rnd_words", []))
            members = sum(1 for w in checked if w in self.sent_s)
            # The OTBN secure wipe after reset also takes URND words, so an OTBN
            # operation counts only the acknowledges after its EXECUTE write is queued.
            x = self.exec_clk
            op_acks = sum(r.cack[bit] == 1 for r in rows if x is None or r.clk > x)
            self.ack_before[client] = op_acks
            fields = {
                "client": client,
                "words_in_sent_set": f"{members}/{len(checked)}",
                "acks": len(words),
                "op_acks": op_acks,
                "xz": xz,
                "result==golden": _golden_field(client, res),
                "otbn_err_bits": _err_field(res),
            }
            if reason:
                fields["reason"] = reason
            self.chk.ok(
                "XRST-CLIENT",
                not reason
                and op_acks >= 1
                and xz == 0
                and members == len(checked)
                and res["golden_ok"],
                **fields,
            )
        close_graded_window(self.logger)
        await self._silence(1)

    # --- pool leg -----------------------------------------------------------------------
    async def _pool_leg(self) -> None:
        plan = self.plan
        dut = cocotb.top
        # Step 3: pool fill from empty adapters and pool; both streams active. Stream 1
        # offers POOL_LEG_S1_BEATS beats only, so the crypto adapter is not full when
        # the graded clear starts.
        await RisingEdge(dut.clk_i)
        t_write = self.trace.clk
        await self._trng_reset()
        setup_latency = self.trace.rise_clk - t_write
        self.trace.begin()
        for _ in range(POOL_LEG_S1_BEATS):
            w = self._next_word()
            self.sent_s.add(w)
            self.ext.send(1, [w])
        t_start = self.trace.clk
        t_xfer = None
        for k, a in enumerate(plan.fill_pairs):
            for n in range(2):
                t_offer = self.trace.clk
                self.ext.send(2, [a])
                if not await self._settle(2, 1, SETTLE_CAP):
                    if k == 0 and n == 0:
                        # The first fill beat after a clear fall is the resume the
                        # check names; a stall there is graded, not raised.
                        self.chk.ok(
                            "XRST-RESUME", False, stream=2, phase="fill", resumed_clk="na",
                            internal_init=0, reason=f"timeout:resume bound={SETTLE_CAP}",
                        )  # fmt: skip
                        return
                    raise AssertionError(f"pool fill beat of pair {k} not taken in {SETTLE_CAP}")
                if k == 0 and n == 1:
                    t_xfer = max(1, self.trace.clk - t_offer)
        t_fill = max(1, self.trace.clk - t_start)
        level_before = await self._status_settled()
        self.chk.info("XRST-FILL", t_xfer=t_xfer, t_fill=t_fill, level_before=level_before)

        # Step 4: restart stream 2 with the first beat of one pair only, so the pool
        # holds a half-packed word (and cannot fill) when the reset asserts at the offset.
        stop2 = [False]
        a0 = plan.restart_pairs[0]

        async def feed_pairs() -> None:
            self.ext.send(2, [a0])
            while self.ext.pending(2) and not stop2[0]:
                await RisingEdge(dut.clk_i)

        # The graded window opens before the half-pair beat: that beat is a pool-stream
        # transfer with the clear window low (the before-clear transfer of the pool leg).
        open_graded_window(TEST, self.logger)
        base2 = self.trace.ext_xfers[2]
        task2 = cocotb.start_soon(feed_pairs())
        pre_reset_level = pool_level(await self.pool.status())
        offset = plan.offset_frac * t_fill // 1000
        await ClockCycles(dut.clk_i, max(1, offset))
        if await self._until(lambda: self.trace.ext_xfers[2] > base2, SETTLE_CAP) is None:
            raise AssertionError(f"half-pair beat not taken in {SETTLE_CAP}")
        await self._until(lambda: self.trace.pool_quiet >= POOL_QUIET, SETTLE_CAP)
        await ReadOnly()
        packer_depth = self.rd(dut.entropy_pool_packer_depth_o)
        await RisingEdge(dut.clk_i)
        new = list(plan.new_pairs)
        rise_s1 = [self._next_word() for _ in range(RISE_BEATS)]
        self.sent_s.update(rise_s1)
        rise_s2 = [a0] + [a for a in plan.restart_pairs[1:] for _ in range(2)]

        async def beats_at_rise() -> None:
            """Queue the beats so that the first one shows on the port two clocks before
            the rise on stream 2 and one clock before it on stream 1 with the random
            synchronizer delay off, 1 to 3 and 0 to 2 clocks before it with the delay on:
            the wait takes the write-to-rise latency of the set-up reset, the delay moves
            each of the two latencies by at most one clock, and a beat queued after a
            falling edge shows after the next one. A stream-2 lead of 1 to 3 clocks puts
            a word in the pool adapter at the rise before the pool takes one."""
            for _ in range(setup_latency - 3):
                await FallingEdge(dut.clk_i)
            self.ext.send(2, rise_s2[:RISE_BEATS])
            await FallingEdge(dut.clk_i)
            self.ext.send(1, rise_s1)

        async def at_rise() -> None:
            await self._wait_probe(1, "trng reset rise")
            await ClockCycles(dut.clk_i, RISE_HOLD)
            stop2[0] = True
            await self._stop_feeders()
            await task2
            await beats_task
            # The source's own reset with the sink reset: held beats and any partial
            # pair are forgotten; every later beat belongs to the new pairs.
            await self.ext.source_reset(1)
            await self.ext.source_reset(2)
            self.ext.send(2, [new[0]])
            w = self._next_word()
            self.offered.add(w)
            self.ext.send(1, [w])

        t_write = self.trace.clk
        beats_task = cocotb.start_soon(beats_at_rise())
        rise_task = cocotb.start_soon(at_rise())
        await self.swrst.park("trng")
        await rise_task
        latency = self.trace.rise_clk - t_write
        # Step 6: one pool STATUS read issued and answered inside the clear.
        req_in = self.rd(dut.trng_reset_active_probe_o, allow_unknown=True)
        t_req = self.trace.clk
        read = cocotb.start_soon(self.pool.access(POOL_STATUS, allow_timeout=True))
        await self._until(lambda: read.done(), SETTLE_CAP)
        resp_in = int(read.done()) and self.rd(dut.trng_reset_active_probe_o, allow_unknown=True)
        read_clk = self.trace.clk - t_req
        await ClockCycles(dut.clk_i, max(1, plan.extra_hold))
        # Step 7: release; external traffic resumes with no internal set-up.
        base = {i: self.trace.ext_xfers[i] for i in (1, 2)}
        await self.swrst.release("trng")
        await self._wait_probe(0, "trng reset fall")
        bound = 16 * t_xfer + 64
        await self._until(lambda: all(self.trace.ext_xfers[i] > base[i] for i in (1, 2)), bound)
        if not read.done():
            await read
        seq = read.result()
        # The probe wait ends in ReadOnly and the waits above may not leave it; a
        # gate write needs the next time step.
        await NextTimeStep()
        close_graded_window(self.logger)
        # Step 8: the rest of the M new pairs; stream 1 offers new words too.
        self.ext.send(2, [new[0]])
        for a in new[1:]:
            self.ext.send(2, [a, a])
        for _ in range(3):
            w = self._next_word()
            self.offered.add(w)
            self.ext.send(1, [w])
        done = await self._settle(2, 2 * plan.m_new - 1, SETTLE_CAP)
        rows = self.trace.end()
        level_after = await self._status_settled()
        pops = []
        bad_resp = 0
        for _ in range(plan.m_new):
            p = await self.pool.access(POOL_POP)
            bad_resp += int(p.resp_code != RESP_OKAY)
            pops.append(p.rdata & 0xFFFF_FFFF_FFFF_FFFF)
        await self._silence(1, 2)

        # CHK-XRST-POOL
        level_in_clear = pool_level(seq.rdata)
        self.chk.ctrl("XRST-POOL", level_before == plan.n_fill, level_before=level_before)
        pool_fields = {
            "level_before": level_before, "level_in_clear": level_in_clear,
            "resp": "OKAY" if seq.resp_code == RESP_OKAY else seq.resp_code,
            "req_in_window": req_in, "resp_in_window": resp_in, "read_clk": read_clk,
            "window_clk": sum(1 for r in rows if r.ta == 1),
        }  # fmt: skip
        if seq.timed_out:
            pool_fields["reason"] = "timeout:read"
        self.chk.ok(
            "XRST-POOL",
            not seq.timed_out
            and seq.resp_code == RESP_OKAY
            and level_in_clear == 0
            and req_in == 1
            and resp_in == 1,
            **pool_fields,
        )
        # CHK-XRST-PAUSE and CHK-XRST-RESUME, per active stream.
        first_clear = next((k for k, r in enumerate(rows) if r.ta == 1), None)
        last_clear = max((k for k, r in enumerate(rows) if r.ta == 1), default=None)
        resumed: dict[int, int | None] = {1: None, 2: None}
        if last_clear is not None and last_clear + 1 < len(rows):
            t_fall = rows[last_clear + 1].clk
            for i in (1, 2):
                first = next((r.clk for r in xfers(rows[last_clear + 1 :], i)), None)
                if first is not None and first - t_fall <= bound:
                    resumed[i] = first - t_fall
        for i in (1, 2):
            if first_clear is None:
                self.chk.ok("XRST-PAUSE", False, stream=i, reason="no_clear_window_sampled")
                continue
            win = rows[first_clear : last_clear + 1]
            before = len(xfers(rows[:first_clear], i))
            after = len(xfers(rows[last_clear + 1 :], i))
            in_clear = len(xfers(win, i))
            valid_rows = [r for r in win if _bit(r.ev, i) == 1]
            tvalid_in = int(bool(valid_rows))
            tready_low = sum(1 for r in valid_rows if _bit(r.er, i) == 0)
            # Stream 1: the crypto adapter holds every beat since the set-up clear. With
            # room left, a sink that keeps tready high takes the beat.
            room = before >= 1 and (i != 1 or before < S1_STAGE_WORDS)
            first_valid = _bit(win[0].ev, i)
            self.chk.ctrl(
                "XRST-PAUSE", room and after >= 1 and first_valid == 1, stream=i,
                xfers_before=before, xfers_after=after, tvalid_first_clk=_na(first_valid),
                write_to_rise=latency, setup_write_to_rise=setup_latency,
            )  # fmt: skip
            self.chk.ok(
                "XRST-PAUSE",
                in_clear == 0 and tvalid_in == 1 and tready_low == len(valid_rows),
                stream=i, xfers_in_clear=in_clear, tvalid_in_clear=tvalid_in,
                tvalid_clk=len(valid_rows), tready_low_clk=tready_low,
                clear_clk=len(win), xfers_before=before, xfers_after=after,
            )  # fmt: skip
            r = resumed[i]
            fields = {"stream": i, "resumed_clk": r if r is not None else "na", "t_xfer": t_xfer,
                      "internal_init": 0, "bound": bound}  # fmt: skip
            if r is None:
                fields["reason"] = f"timeout:resume bound={bound}"
            self.chk.ok("XRST-RESUME", r is not None, **fields)
        # CHK-XRST-STALE
        expect = [(a << 32) | a for a in plan.new_pairs]
        old = {(a << 32) | a for a in plan.fill_pairs + plan.restart_pairs}
        stale = sum(1 for p in pops if p in old)
        self.chk.ctrl(
            "XRST-STALE",
            pre_reset_level >= 1 and packer_depth != 0,
            pre_reset_level=pre_reset_level,
            packer_depth_at_reset=packer_depth,
        )
        lead = [r for r in rows[: first_clear or 0] if r.clk > t_write]
        taken_last = len(xfers(lead[-1:], 2))
        pool_acks = sum(1 for r in lead if r.pool_ack != 0)
        self.chk.ctrl(
            "XRST-STALE-ADAPTER",
            taken_last == 1 and pool_acks == 0,
            stream=2, taken_before_rise=len(xfers(lead, 2)), taken_last_clk=taken_last,
            pool_acks=pool_acks, write_to_rise=latency, setup_write_to_rise=setup_latency,
        )  # fmt: skip
        self.chk.ok(
            "XRST-STALE",
            done and level_after == plan.m_new and pops == expect and bad_resp == 0,
            source_reset=1, pops=len(pops), level=level_after, expect_level=plan.m_new,
            stale_pairs=stale, order_ok=int(pops == expect), bad_resp=bad_resp,
            pre_reset_level=pre_reset_level,
        )  # fmt: skip
        await self._pool_inflight_info()

    async def _pool_inflight_info(self) -> None:
        """CHK-XRST-POOL-INFLIGHT: a pool DATA read started with the TRNG reset write."""
        dut = cocotb.top
        w = self._next_word()
        self.ext.send(2, [w, w])
        if not await self._settle(2, 2, SETTLE_CAP):
            raise AssertionError(f"in-flight pair not taken in {SETTLE_CAP}")
        await self._until(lambda: self.trace.pool_quiet >= POOL_QUIET, SETTLE_CAP)
        level = pool_level(await self.pool.status())
        ar: dict[str, int] = {}

        async def watch_ar() -> None:
            """Clock of the pool AR handshake, then of the R handshake of its ID."""
            while "clk" not in ar:
                await RisingEdge(dut.clk_i)
                await ReadOnly()
                if (
                    self.rd(dut.s_axi_arvalid, allow_unknown=True) == 1
                    and self.rd(dut.s_axi_arready, allow_unknown=True) == 1
                    and self.rd(dut.s_axi_araddr, allow_unknown=True) == POOL_POP
                ):
                    ar["clk"] = self.trace.clk
                    ar["id"] = self.rd(dut.s_axi_arid, allow_unknown=True)
            while True:
                if (
                    self.rd(dut.s_axi_rvalid, allow_unknown=True) == 1
                    and self.rd(dut.s_axi_rready, allow_unknown=True) == 1
                    and self.rd(dut.s_axi_rid, allow_unknown=True) == ar["id"]
                ):
                    ar["r_clk"] = self.trace.clk
                    return
                await RisingEdge(dut.clk_i)
                await ReadOnly()

        watcher = cocotb.start_soon(watch_ar())
        pop = cocotb.start_soon(self.pool.access(POOL_POP, allow_timeout=True))
        rise = cocotb.start_soon(self._wait_probe(1, "trng reset rise"))
        await self.swrst.park("trng")
        await rise
        t_rise = self.trace.clk
        await self._until(lambda: pop.done(), SETTLE_CAP)
        await RisingEdge(dut.clk_i)
        await self.swrst.release("trng")
        await self._wait_probe(0, "trng reset fall")
        await RisingEdge(dut.clk_i)
        seq = await pop
        _kill(watcher)
        t_ar = ar.get("clk")
        t_resp = ar.get("r_clk")
        self.chk.ctrl(
            "XRST-POOL-INFLIGHT",
            level == 1 and t_ar is not None and t_ar <= t_rise
            and (t_resp >= t_rise if t_resp is not None else bool(seq.timed_out)),
            level_before=level, ar_to_rise_clk=t_rise - t_ar if t_ar is not None else "na",
            rise_to_r_clk=t_resp - t_rise if t_resp is not None else "na",
        )  # fmt: skip
        pair = (w << 32) | w
        data = (seq.rdata or 0) & 0xFFFF_FFFF_FFFF_FFFF
        self.chk.ok(
            "XRST-POOL-INFLIGHT",
            not seq.timed_out
            and (seq.resp_code == RESP_SLVERR or (seq.resp_code == RESP_OKAY and data == pair)),
            timed_out=int(seq.timed_out), resp=seq.resp_code, legal="SLVERR|OKAY+sent_pair",
        )  # fmt: skip
        self.chk.info(
            "XRST-POOL-DATA-INFLIGHT",
            level_before=level,
            resp=seq.resp_code,
            rdata=f"0x{(seq.rdata or 0) & 0xFFFF_FFFF_FFFF_FFFF:016x}",
            timed_out=int(seq.timed_out),
            ar_to_rise_clk=t_rise - ar["clk"] if "clk" in ar else "na",
            rise_to_resp_clk=t_resp - t_rise if t_resp is not None else "na",
            chk="CHK-XRST-POOL-INFLIGHT",
        )

    # --- consumer trials ----------------------------------------------------------------
    async def _trials(self) -> None:
        for client in self.plan.trial_order:
            for attempt in range(TRIAL_REPEATS + 1):
                served = await self._trial(client, attempt)
                if not served:
                    break
            else:
                self.chk.ok(
                    "XRST-CLIENT-CLEAR",
                    False,
                    client=client,
                    reason=f"served_before_clear_in_every_trial repeats={TRIAL_REPEATS}",
                )

    async def _trial(self, client: str, attempt: int) -> bool:
        """One consumer trial. Returns True when the request was served before the clear
        (the trial does not count and repeats)."""
        plan = self.plan
        dut = cocotb.top
        bit = CLIENT_BIT[client]
        await self._silence(1)
        # Set-up clear with stale words in the adapter: a first TRNG reset empties the
        # adapter, then STALE_WORDS beats go to the staging FIFO while the clients are
        # idle; a word that no client takes stays buffered until the set-up clear. No
        # client may accept a word offered before the set-up clear (B or an earlier
        # word of S) after the rise of the probe.
        await self._trng_reset()
        stale: set[int] = set()
        self.trace.begin()
        for _ in range(STALE_WORDS):
            w = self._next_word()
            stale.add(w)
            self.ext.send(1, [w])
        await self._until(lambda: self.ext.pending(1) == 0, STALE_SETTLE)
        await ClockCycles(dut.clk_i, STALE_SETTLE)
        await self._silence(1)
        self.sent_s |= stale
        before_setup = self.sent_s | self.offered | set().union(*self.offered_q)
        await self._trng_reset()
        setup_rows = self.trace.end()
        s_trial: set[int] = set()
        if client == "otbn_rnd":

            def gate() -> bool:
                req = self.rd(dut.crypto_edn_req_o, allow_unknown=True)
                ack = self.rd(dut.crypto_edn_ack_o, allow_unknown=True)
                return bool(req >> 3 & 1) and not ack >> 3 & 1 and not req >> 2 & 1

            pace = _UrndPacer(self, gate)
            self._start_feeder(1, s_trial, pace.allow)
            self._feeders.append(pace.start())
        self.trace.begin()
        # Last traced clock before the OTBN EXECUTE write is queued; ``_op`` sets it.
        self.exec_clk: int | None = None
        task = cocotb.start_soon(self._op_caught(client, entropy_req=client == "kmac"))
        n = await self._until(
            lambda: self.rd(dut.crypto_edn_req_o, allow_unknown=True) >> bit & 1, SETTLE_CAP
        )
        if client == "otbn_rnd":
            rows = self.trace.snapshot()
            urnd_at_begin = rows[0].creq[3] if rows else None
            x = self.exec_clk
            early = None if x is None else sum(r.creq[3] != 0 for r in rows if r.clk <= x)
            r3 = next((r.clk for r in rows if x is not None and r.clk > x and r.creq[3] == 1), None)
            r2 = next((r.clk for r in rows if r.creq[2] == 1), None)
            self.chk.ctrl(
                "XRST-URNDFIRST",
                urnd_at_begin == 0 and early == 0,
                urnd_at_begin=_na(urnd_at_begin),
                urnd_clks_before_execute=_na(early),
                exec_clk=_na(x),
                attempt=attempt,
            )
            self.chk.ok(
                "XRST-URNDFIRST",
                r3 is not None and (r2 is None or r3 < r2),
                urnd_before_rnd=int(r3 is not None and (r2 is None or r3 < r2)),
                urnd_rise_clk="none" if r3 is None else r3,
                rnd_rise_clk="none" if r2 is None else r2,
                attempt=attempt,
            )
        if n is None:
            self.trace.end()
            await self._stop_feeders()
            self.chk.ok(
                "XRST-CLIENT-CLEAR", False, client=client, reason=f"timeout:req bound={SETTLE_CAP}"
            )
            _kill(task)
            return False
        await ClockCycles(dut.clk_i, max(1, plan.trial_delay[client]))
        await self._stop_feeders()
        self.sent_s |= s_trial
        # The graded TRNG reset: the window stays open across it.
        open_graded_window(TEST, self.logger)
        await self.swrst.park("trng")
        await self._wait_probe(1, "trng reset rise")
        rows_pre = self.trace.snapshot()
        req_k = max(
            (k for k, r in enumerate(rows_pre) if r.creq[bit] == 1 and (
                k == 0 or rows_pre[k - 1].creq[bit] != 1)),
            default=0,
        )  # fmt: skip
        # An X/Z request or acknowledge of this client before the rise hides whether
        # its request was served: it fails the check.
        xz_pre = sum(1 for r in rows_pre if r.creq[bit] is None or r.cack[bit] is None)
        served = any(r.cack[bit] == 1 for r in rows_pre[req_k:]) or (
            rows_pre[-1].creq[bit] != 1 if rows_pre else True
        )
        # The source's own reset with the sink reset drops a beat still held from
        # before the rise. From then on the Q feeder keeps one post-clear word offered
        # (tvalid = 1) and offers the next one as soon as a word is taken, so an
        # adapter that accepts and delivers in the clear faces a stream of words, not a
        # single one; a gated adapter holds the first word for the whole clear.
        q: set[int] = set()
        if self.ext.pending(1):
            await self.ext.source_reset(1)
        self._start_feeder(1, q)
        self.offered_q.append(q)
        await self._until(
            lambda: (
                bool(self.trace.rows)
                and self.trace.rows[-1].ta == 1
                and _bit(self.trace.rows[-1].ev, 1) == 1
            ),
            HOLD_SHOW_CAP,
        )
        await RisingEdge(dut.clk_i)
        await ClockCycles(dut.clk_i, max(1, plan.extra_hold))
        await self.swrst.release("trng")
        await self._wait_probe(0, "trng reset fall")
        await RisingEdge(dut.clk_i)
        # The window stays open to the end of the client operation, so the first
        # acknowledge after the release is inside it.
        t_end = None
        for _ in range(OP_CAP):
            if task.done():
                t_end = self.trace.clk
                break
            await RisingEdge(dut.clk_i)
        close_graded_window(self.logger)
        rows = self.trace.end()
        await self._stop_feeders()
        # Stale words: buffered = B beats that reached the adapter minus B words a
        # client took before the set-up clear; served = words offered before the
        # set-up clear (B and the rest of S) that any client accepts from the rise of
        # the set-up clear to the end of the trial.
        rise = next((k for k, r in enumerate(setup_rows) if r.ta == 1), len(setup_rows))
        before_rise = setup_rows[:rise]
        stale_in = sum(1 for r in xfers(before_rise, 1) if _word(r.ed, 1) in stale)
        taken_acks = [acked(before_rise, c) for c in range(len(CLIENTS))]
        taken = [w for words, _ in taken_acks for w in words]
        stale_buffered = stale_in - sum(1 for w in taken if w in stale)
        later = setup_rows[rise:] + rows
        later_acks = [acked(later, c) for c in range(len(CLIENTS))]
        stale_served = sum(1 for words, _ in later_acks for w in words if w in before_setup)
        # A word that the source never offered, on any lane, in a counted or a served trial.
        offered = before_setup | s_trial | q
        unoffered_served = sum(1 for words, _ in later_acks for w in words if w not in offered)
        # An X/Z acknowledge or word on any lane hides a taken or a served stale word.
        stale_xz = sum(xz for _, xz in taken_acks + later_acks)
        if xz_pre or stale_xz:
            if t_end is None:
                _kill(task)
            self.chk.ok(
                "XRST-CLIENT-CLEAR", False, client=client, xz_before_rise=xz_pre,
                stale_xz=stale_xz, attempt=attempt, reason="xz",
            )  # fmt: skip
            return False
        if served:
            self.chk.info(
                "XRST-SERVED", client=client, attempt=attempt, done=int(t_end is not None)
            )
            if t_end is None:
                _kill(task)
            if stale_served:
                self.chk.ok(
                    "XRST-CLIENT-CLEAR", False, client=client, stale_buffered=stale_buffered,
                    stale_served=stale_served, attempt=attempt, reason="stale_word_served",
                )  # fmt: skip
                return False
            if unoffered_served:
                self.chk.ok(
                    "XRST-CLIENT-CLEAR", False, client=client, unoffered_served=unoffered_served,
                    attempt=attempt, reason="unoffered_word_served",
                )  # fmt: skip
            # A request stays asserted until its acknowledge, so a request that is low at
            # the rise was acknowledged since it rose.
            dropped = not any(r.cack[bit] == 1 for r in rows_pre[req_k:])
            if dropped:
                self.chk.ok(
                    "XRST-CLIENT-CLEAR", False, client=client, attempt=attempt,
                    reason="request_dropped_without_ack",
                )  # fmt: skip
            res = {"golden_ok": False} if t_end is None else task.result()
            if not res["golden_ok"]:
                why = (
                    "timeout:client_done" if t_end is None else res.get("error", "golden_mismatch")
                )
                self.chk.ok(
                    "XRST-CLIENT-CLEAR", False, client=client, attempt=attempt,
                    reason=f"served_trial:{why}",
                )  # fmt: skip
                return False
            return not (unoffered_served or dropped)
        reason = ""
        res: dict = {"result": [], "golden_ok": False}
        if t_end is None:
            reason = f"timeout:client_done bound={OP_CAP}"
            _kill(task)
        else:
            res = task.result()
            if "error" in res:
                reason = f"client_error:{res['error']}"
        clear = [r for r in rows if r.ta == 1]
        last_clear = max((k for k, r in enumerate(rows) if r.ta == 1), default=len(rows) - 1)
        post = rows[last_clear + 1 :]
        req_in = int(bool(clear) and all(r.creq[bit] == 1 for r in clear))
        ack_in = int(any(r.cack[bit] == 1 for r in clear))
        # An X/Z on any lane of the request or acknowledge vector in the clear is not
        # "no acknowledge": every such clock fails the check.
        xz_in = sum(1 for r in clear if None in r.cack or None in r.creq)
        # Clocks of the clear with the held stream-1 beat offered (tvalid = 1).
        tvalid_in = sum(1 for r in clear if _bit(r.ev, 1) == 1)
        words, xz_post = acked(post, bit)
        rnd_words = list(res.get("rnd_words", []))
        fresh = all(w in q and w not in self.sent_s for w in words) and all(
            w in q for w in rnd_words
        )
        ctrl = self.ack_before.get(client, 0)
        self.chk.ctrl("XRST-CLIENT-CLEAR", ctrl >= 1, client=client, ctrl_ack_before=int(ctrl >= 1))
        self.chk.ctrl("XRST-CLIENT-CLEAR", tvalid_in >= 1, client=client, tvalid_in_clear=tvalid_in)
        self.chk.ctrl(
            "XRST-CLIENT-CLEAR", stale_buffered >= 1, client=client, stale_buffered=stale_buffered
        )
        fields = {
            "client": client,
            "req_in_clear": req_in,
            "ack_in_clear": ack_in,
            "tvalid_in_clear": tvalid_in,
            "xz_in_clear": xz_in,
            "xz_post": xz_post,
            "stale_buffered": stale_buffered,
            "stale_served": stale_served,
            "unoffered_served": unoffered_served,
            "ack_after_release": int(len(words) >= 1),
            "words_from_post_reset": int(fresh),
            "post_words": len(words),
            "rnd_words": len(rnd_words),
            "result==golden": _golden_field(client, res),
            "otbn_err_bits": _err_field(res),
            "clear_clk": len(clear),
            "ctrl_ack_before": int(ctrl >= 1),
            "attempt": attempt,
        }
        if reason:
            fields["reason"] = reason
        self.chk.ok(
            "XRST-CLIENT-CLEAR",
            not reason
            and req_in
            and not ack_in
            and tvalid_in >= 1
            and xz_in == 0
            and xz_post == 0
            and stale_buffered >= 1
            and stale_served == 0
            and unoffered_served == 0
            and words
            and fresh
            and res["golden_ok"],
            **fields,
        )
        return False

    # --- adapter-clear leg --------------------------------------------------------------
    async def _adapter_clear_leg(self) -> None:
        """CHK-ADAPTER-CLEAR-HOLD and CHK-ADAPTER-CLEAR-RND: per client, a TRNG reset
        written d clocks after its first adapter acknowledge, for every d of AC_DELAYS."""
        await self._silence(1)
        await self._trng_reset()
        sentinel = ac_sentinel(self.plan.words)
        self.ac_mon = _ClearHoldMon(cocotb.top, self.sent_s).start()
        results: dict[str, list[dict]] = {c: [] for c in AC_CLIENTS}
        try:
            # One KMAC operation with stream 1 on sets the KMAC entropy configuration
            # that a later CMD.entropy_req reseeds from.
            self._start_feeder(1, self.sent_s)
            warm = await self._op_caught("kmac")
            await self._silence(1)
            reason = {"reason": f"client_error:{warm['error']}"} if "error" in warm else {}
            self.chk.ok(
                "ADAPTER-CLEAR-WARMUP",
                warm["golden_ok"],
                client="kmac",
                golden_ok=int(warm["golden_ok"]),
                **reason,
            )
            for client in AC_CLIENTS:
                for d in AC_DELAYS:
                    results[client].append(await self._ac_trial(client, d, sentinel))
        finally:
            await self._stop_feeders()
            await self.ac_mon.stop()
        # Controls: the sweep put the clear 1 to 3 clocks after an acknowledge while an
        # acknowledged word was still in the client synchronizer and was handed over
        # after the clear, a trial with the clear well away from an acknowledge passes
        # the same check, a clear met a waiting request with a word in the adapter, and
        # the sweep reached every phase of the measured acknowledge period. A random
        # synchronizer delay moves the clear and the acknowledges, so no delay d is sure
        # to reach a given phase, and the controls on the reached phases only log.
        fixed = cdc_extra_cycles() == 0

        def reached(name: str, cond: bool, **fields: Any) -> None:
            if fixed:
                self.chk.ctrl(name, cond, **fields)
            else:
                self.chk.info(f"{name}-REACHED", reached=int(cond), **fields)

        for client in AC_CLIENTS:
            res = results[client]
            window = [r["d"] for r in res if r["phase"] in AC_WINDOW and r["in_flight"]]
            away = [r["d"] for r in res if r["phase"] in AC_AWAY and r["hold_ok"]]
            reached("ADAPTER-CLEAR-HOLD", bool(window), client=client, window_d=window or "none")
            reached("ADAPTER-CLEAR-HOLD", bool(away), client=client, clean_away_d=away or "none")
            waiting = [r["d"] for r in res if r["waiting_at_rise"]]
            reached("ADAPTER-CLEAR-HOLD", bool(waiting), client=client, waiting_d=waiting or "none")
            eff_d = [r["eff_d"] for r in res]
            phases = [r["phase"] for r in res]
            period = min((r["ack_period"] for r in res if r["ack_period"]), default=0)
            self.chk.ctrl(
                "ADAPTER-CLEAR-HOLD",
                eff_d == list(AC_DELAYS)
                and period > 0
                and (not fixed or set(range(1, period + 1)) <= set(phases)),
                client=client,
                eff_d=[_na(v) for v in eff_d],
                phases=[_na(v) for v in phases],
                ack_period=period,
            )
        res = results["otbn_rnd"]
        window = [r["d"] for r in res if r["phase"] in AC_WINDOW and r["in_flight"]]
        away = [r["d"] for r in res if r["phase"] in AC_AWAY and r["rnd_ok"]]
        reached("ADAPTER-CLEAR-RND", bool(window), window_d=window or "none")
        reached("ADAPTER-CLEAR-RND", bool(away), clean_away_d=away or "none")

    async def _ac_start_op(self, client: str, d: int, sentinel: int) -> None:
        """The bus accesses that start the entropy burst of the client. No bus access
        follows until the TRNG reset write of the trial."""
        if client == "kmac":
            await self.kmac._wait_idle("pre-entropy-req")
            await self.kmac._wr(KMAC_CMD, CMD_ENTROPY_REQ)
            return
        await self.otbn.wait_idle("pre-load")
        if client == "otbn_rnd":
            for i in range(AC_RND_WORDS):
                await self.otbn.write_dmem(4 * i, sentinel)
            filled = await self.otbn.read_dmem_words(0, AC_RND_WORDS)
            n = sum(1 for w in filled if w == sentinel)
            self.chk.ctrl(
                "ADAPTER-CLEAR-RND",
                n == AC_RND_WORDS,
                d=d,
                sentinel=f"0x{sentinel:08x}",
                sentinel_filled=f"{n}/{AC_RND_WORDS}",
            )
            await self.otbn.load_program(otbn_rnd_wsr_prog(AC_RND_FETCHES))
        else:
            await self.otbn.load_program(otbn_csr_prog(CSR_URND, 1))
        await self.otbn.start_execute()

    async def _ac_finish_op(self, client: str) -> dict:
        """Complete the client operation after the release; an error is returned.
        ``err_bits`` is the client's error register, KMAC ``ERR_CODE`` or OTBN
        ``ERR_BITS``; ``kmac_err`` is KMAC ``INTR_STATE.kmac_err``."""
        try:
            if client == "kmac":
                res = await self._op("kmac")
                res["kmac_err"] = int(
                    bool(await self.kmac._rd(KMAC_INTR_STATE) & KMAC_INTR_KMAC_ERR)
                )
                res["err_bits"] = await self.kmac._rd(KMAC_ERR_CODE)
                return res
            await self.otbn.wait_idle("post-execute")
            err = await self.otbn.read_errbits()
            words = []
            if client == "otbn_rnd":
                words = await self.otbn.read_dmem_words(0, AC_RND_WORDS)
            return {"golden_ok": True, "err_bits": err, "rnd_words": words}
        except AssertionError as exc:
            return {"golden_ok": False, "error": str(exc)}

    async def _ac_trial(self, client: str, d: int, sentinel: int) -> dict:
        """One adapter-clear trial: the TRNG reset write issues d clocks after the first
        adapter acknowledge of the client while stream 1 keeps offering words."""
        dut = cocotb.top
        mon = self.ac_mon
        await self._silence(1)
        mon.life.require_running()
        open_graded_window(TEST, self.logger)
        mon.arm(client)
        self._start_feeder(1, self.sent_s)
        await self._ac_start_op(client, d, sentinel)
        # No bus access from the first acknowledge to the rise of the clear, so
        # without a random synchronizer delay the write-to-clear latency is the same in
        # every trial.
        if await self._until(lambda: mon.trig_clk is not None, AC_TRIGGER_CAP) is None:
            raise AssertionError(
                f"adapter-clear {client} d={d}: no adapter acknowledge in {AC_TRIGGER_CAP} clocks"
            )
        target = mon.trig_clk + d
        if await self._until(lambda: mon.clk >= target, d + 64) is None:
            raise AssertionError(f"adapter-clear {client} d={d}: write delay not reached")
        mon.write_clk = mon.clk
        await self.swrst.park("trng")
        await self._wait_probe(1, "trng reset rise")
        await RisingEdge(dut.clk_i)
        await ClockCycles(dut.clk_i, AC_HOLD)
        await self.swrst.release("trng")
        await self._wait_probe(0, "trng reset fall")
        await RisingEdge(dut.clk_i)
        task = cocotb.start_soon(self._ac_finish_op(client))
        if await self._until(lambda: task.done(), OP_CAP) is None:
            _kill(task)
            res: dict = {"golden_ok": False, "error": f"timeout:client_done bound={OP_CAP}"}
        else:
            res = task.result()
        await self._stop_feeders()
        close_graded_window(self.logger)
        pr = mon.disarm()
        phase = pr["phase"]
        self.chk.info(
            "ADAPTER-CLEAR-TRIAL", client=client, d=d, phase=_na(phase),
            latency_write_to_clear=_na(pr["latency"]), eff_d=_na(pr["eff_d"]),
            ack_period=_na(pr["ack_period"]), acks_before_clear=pr["acks_before_clear"],
            golden_ok=int(res.get("golden_ok", False)),
        )  # fmt: skip
        hold_ok = bool(
            pr["clear_seen"]
            and pr["armed_handshakes"] >= 1
            and not pr["bad"]
            and pr["xz"] == 0
            and pr["ack_in_clear"] == 0
            and pr["acks_after_clear"] >= 1
            and not pr["stale"]
            and "error" not in res
            and res.get("golden_ok")
            and res.get("err_bits") == 0
            and not res.get("kmac_err")
        )
        fields = {
            "client": client, "d": d, "phase": _na(phase), "clear_seen": pr["clear_seen"],
            "handshakes": pr["handshakes"], "armed_handshakes": pr["armed_handshakes"],
            "mismatches": len(pr["bad"]), "zero_taken": pr["zero_taken"],
            "unmatched": pr["unmatched"], "xz": pr["xz"],
            "first_bad": pr["bad"][0] if pr["bad"] else "none",
            "pending_at_clear": _na(pr["pending_at_clear"]), "in_flight": pr["in_flight"],
            "ack_in_clear": pr["ack_in_clear"], "waiting_at_rise": pr["waiting_at_rise"],
            "acks_after_clear": pr["acks_after_clear"], "stale_after_clear": len(pr["stale"]),
            "first_stale": pr["stale"][0] if pr["stale"] else "none",
            "client_golden_ok": int(bool(res.get("golden_ok"))),
            "client_err": _hx(res.get("err_bits")), "kmac_err": _na(res.get("kmac_err")),
        }  # fmt: skip
        if "error" in res:
            fields["reason"] = f"client_error:{res['error']}"
        self.chk.ok("ADAPTER-CLEAR-HOLD", hold_ok, **fields)
        rnd_ok = False
        if client == "otbn_rnd":
            words = list(res.get("rnd_words", []))
            err = res.get("err_bits")
            members = sum(1 for w in words if w in self.sent_s)
            rnd_ok = (
                "error" not in res
                and err == 0
                and len(words) == AC_RND_WORDS
                and members == AC_RND_WORDS
            )
            rfields = {
                "d": d, "phase": _na(phase),
                "err_bits": "X" if err is None else f"0x{err:08x}",
                "rnd_fips_chk_fail": int(err is not None and bool(err & ERR_RND_FIPS)),
                "words_in_sent_set": f"{members}/{AC_RND_WORDS}",
                "sentinel_left": sum(1 for w in words if w == sentinel),
                "zero_words": sum(1 for w in words if w == 0),
            }  # fmt: skip
            if "error" in res:
                rfields["reason"] = f"client_error:{res['error']}"
            self.chk.ok("ADAPTER-CLEAR-RND", rnd_ok, **rfields)
        return {
            "d": d,
            "phase": phase,
            "in_flight": pr["in_flight"],
            "waiting_at_rise": pr["waiting_at_rise"],
            "eff_d": pr["eff_d"],
            "ack_period": pr["ack_period"],
            "hold_ok": hold_ok,
            "rnd_ok": rnd_ok,
        }


class _UrndPacer:
    """Offer one stream-1 beat per OTBN URND acknowledge, only while URND requests,
    URND has no acknowledge and RND does not request, so no spare word stays in the
    staging FIFO of the crypto adapter (``hw/sys/sep/doc/trng.adoc``, Distribution and
    Source Selection)."""

    def __init__(self, test, gate) -> None:
        self.test = test
        self.gate = gate
        self.outstanding = False
        self.stop_flag = [False]

    def allow(self) -> bool:
        if self.outstanding or not self.gate():
            return False
        self.outstanding = True
        return True

    async def _run(self) -> None:
        dut = cocotb.top
        while not self.stop_flag[0]:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if self.test.rd(dut.crypto_edn_ack_o, allow_unknown=True) >> 3 & 1:
                self.outstanding = False
        # ``_stop_feeders`` resumes when this task ends; leave ReadOnly so the caller
        # may write the FCOV gate.
        await NextTimeStep()

    def start(self):
        return self.stop_flag, cocotb.start_soon(self._run())
