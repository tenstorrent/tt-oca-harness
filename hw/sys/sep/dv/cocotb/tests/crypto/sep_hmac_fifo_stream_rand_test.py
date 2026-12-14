# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The HMAC message FIFO reports its occupancy, back-pressures a full write and loses no word.

RAND-REP, ``no_cpu``. The leaf drives the HMAC engine over the CPU-LSU master. On every seed it
runs the same plan shape in drawn orders:

    25 length cells   SHA-256 with 0, 1, 3, 4, 55, 56, 63, 64, 65, 200 and 1000 bytes;
                      SHA-384 and SHA-512 with 111, 112, 127, 128, 129, 200 and 1000 bytes;
                      plain SHA-2 or HMAC and the write mode drawn per cell
    3 stalled legs    one per write mode (burst of back-to-back posted single-beat writes, single
                      writes with a drawn gap, single-byte writes): the FIFO fills under the
                      drain stall, a later beat is held, the stall is released, the
                      1000-byte message completes
    2 fifo_empty legs a FIFO that was full, and a FIFO that never reaches full
    1 wipe leg        ``WIPE_SECRET`` overwrites the digest and the secret key; the graded
                      FCOV window is open from the ``WIPE_SECRET`` write to its check
    1 busy-wipe leg   ``WIPE_SECRET`` written halfway through a keyed message, window closed;
                      the busy hash is logged only (``INFO-HMAC-WIPE-BUSY``); once it is
                      complete and HMAC is idle, a second ``WIPE_SECRET`` write is graded
                      (``CHK-HMAC-WIPE-AFTER-BUSY``)

The not-full fifo_empty leg ends with a write to ``INTR_TEST.fifo_empty`` with the window
closed. The first ``INTR_STATE`` read after it is graded (CHK-HMAC-FE-INTRTEST); the reads
after a settle window and after a write-one clear are logged only (``INFO-HMAC-FE-INTRTEST``).
Its ``state_before`` field repeats the notfull-leg read that ``CHK-HMAC-FIFOEMPTY`` grades;
the other two bits are not graded. No open specification question.

The drain stall is the bench input ``hmac_fifo_drain_stall_i``: it holds the read side of the
message FIFO idle (``tb/tb_top.sv``, HMAC message-FIFO drain stall).

Spec: ``vendor/lowRISC/opentitan/overlay/regs/hmac/regs/gen/adoc/hmac.adoc`` (``INTR_STATE``
:45-49 ``fifo_empty`` needs a FIFO that has been full and a FIFO that software can still
write; ``CFG``:120 ``endian_swap`` = 0 adds each value in little-endian byte order; ``STATUS``
:157-160 ``fifo_depth``, ``fifo_full`` with back-pressure on the interconnect, ``fifo_empty``)
and ``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/data/hmac.hjson`` (``WIPE_SECRET``:420-425,
the written value overwrites the secret key and the digest and is duplicated into each 64-bit
word; ``KEY``:446, ``KEY_0`` is the most-significant key word).

Checkers:
  CHK-HMAC-STATUS        on every ``STATUS`` sample ``fifo_empty`` = 1 iff ``fifo_depth`` = 0,
                         ``fifo_full`` = 1 implies ``fifo_empty`` = 0, and no not-full sample
                         reports a depth above a full sample of the seed. On each ``STATUS``
                         read with the drain stall held after 32-bit writes only (the fill
                         loops of the measurement run and of the full fifo_empty leg, and the
                         read after N writes of a 32-bit stalled leg), ``fifo_depth`` equals
                         the number of writes since the HMAC reset emptied the FIFO
                         (``depth_exp``; hmac.adoc:157 "FIFO entry count", each 32-bit write
                         is one entry of the 32 x 32-bit FIFO, hmac/README.md:24). Reads
                         after single-byte writes log no ``depth_exp``: the packer coalesces
                         bytes into words (theory_of_operation.md:56), and the text does not
                         state when a partial word becomes an entry.
  CHK-HMAC-FIFO-CAP      on every ``STATUS`` sample with ``fifo_full`` = 1, ``fifo_depth`` reads
                         32, so every sample with ``fifo_depth`` below 32 reads ``fifo_full`` = 0
                         (``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/README.md``:24 "32 x
                         32-bit message FIFO buffer"; ``hmac.hjson``:396-402 ``fifo_full``
                         "FIFO full", ``fifo_depth`` "FIFO entry count")
  CHK-HMAC-BACKPRESSURE-HOLD
                         with the drain stall held and ``fifo_full`` read 1, one of the next
                         ``BP_BEAT_BOUND`` beats (a termination bound of the leg, not a spec
                         value) gets no write response for 16 times the clean write
                         latency; after the release every beat completes OKAY and the
                         digest equals the golden of the whole message
  CHK-HMAC-MSG           the digest equals the software golden of the whole message
  CHK-HMAC-FIFOEMPTY     ``INTR_STATE.fifo_empty`` reads 1 after a full FIFO drains and 0 for a
                         FIFO that was never full, both before ``hash_process``
  CHK-HMAC-WIPE          after a write of w to ``WIPE_SECRET`` every DIGEST word reads w, and
                         the next HMAC with no ``KEY`` write hashes with an all-w key
  CHK-HMAC-WIPE-AFTER-BUSY
                         after the busy-wipe hash reads ``hmac_done`` = 1 and ``STATUS``
                         reads ``hmac_idle`` = 1, a write of w3 to ``WIPE_SECRET`` makes
                         every DIGEST word of the digest size read w3 in the leaf's byte
                         order (``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/doc/registers.md``:329-331,
                         the written value overwrites the digest and is duplicated into each
                         64-bit word). The window is closed.
  CHK-HMAC-NARROW-WRITE  one fixed SHA-256 message written with 8-bit writes at byte lanes
                         0, 1, 2 and 3 and 16-bit writes at byte lanes 0 and 2 of the
                         ``MSG_FIFO`` window: every write completes OKAY and the digest equals
                         the golden of the bytes in write order, each value in little-endian
                         byte order (``hmac.hjson``:526-529, ``MSG_FIFO``
                         ``byte-write: "true"``; only address bits [1:0] matter to a write
                         in the window; ``hmac.adoc``:120 ``endian_swap`` = 0; the packer
                         coalesces small writes into 32-bit words,
                         ``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/doc/theory_of_operation.md``:56).
                         It runs once per seed, last, after an HMAC reset, with the graded
                         FCOV window closed.
  CHK-HMAC-FE-INTRTEST   with the window closed, ``INTR_STATE.fifo_empty`` reads 0 right before
                         a write of 1 to ``INTR_TEST.fifo_empty`` (``CTRL-HMAC-FE-INTRTEST``),
                         and the first read one clock after the write reads 1 (``hmac.adoc``:74
                         "Write 1 to force !!INTR_STATE.fifo_empty to 1.")
  CHK-HMAC-IDLE-DONE     ``STATUS.hmac_idle`` reads 1 at the ``STATUS`` read that follows the
                         ``INTR_STATE`` read showing ``hmac_done`` = 1 after ``hash_process``,
                         with no command between them (``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/doc/programmers_guide.md``:112,
                         ``hmac_done`` or ``hmac_idle`` shows that ``hash_process`` is
                         complete). Every cell that ends with ``hash_process`` reads it.

The measurement run of each stalled leg counts the writes until a ``STATUS`` read after each
write shows ``fifo_full`` = 1 (N). The graded run posts N writes, reads ``fifo_full`` = 1 and
issues the next beats one at a time until one is held. The register text states that data
written to the FIFO whilst it is full is back-pressured (``vendor/lowRISC/opentitan/overlay/regs/hmac/regs/gen/adoc/hmac.adoc``:159), and a byte packer
sits in front of the FIFO. The index of the held beat is log-only
(``INFO-HMAC-BP-HOLD-BEAT``): not graded; no open specification question. The graded part
is a hold before the termination bound of the leg, ``BP_BEAT_BOUND`` beats (a bound that ends the leg, not a spec value), and no lost
data. The measurement run issues up to ``PROBE_EXTRA_MAX`` more writes with the stall held
and logs how many complete; that count is not graded.

DIGEST byte order: ``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/data/hmac.hjson``:465-469 (DIGEST)
gives digest[511:0] = {DIGEST0, DIGEST1, ...} for the SHA-2 hash value, which FIPS 180-4
defines as H0 || H1 || ..., so at ``digest_swap`` = 0 DIGEST word n is the big-endian read
of digest bytes 4n..4n+3 ("be"). ``digest_swap`` = 1 "reverses the byte-order in the final
HMAC or SHA hash" (``vendor/lowRISC/opentitan/upstream/hw/ip/hmac/doc/programmers_guide.md``:13),
so each word is the little-endian read ("le").
Every digest-to-golden compare of the leaf is at ``digest_swap`` = 0 and expects the
big-endian read (``env/sep_hmac_golden.py`` ``SepDigestOrder``). The wipe writes w into every
digest word, so the all-w DIGEST read of CHK-HMAC-WIPE expects the big-endian read of the
bytes of w (``digest_words``).

Controls: ``CTRL-HMAC-POSTED`` (each posted burst group of two or more beats has at least
two AW handshakes on ``s_axi`` before its first B handshake; a one-beat group, the tail of a
32-bit run, logs ``INFO-HMAC-POSTED-SINGLE``), ``CTRL-HMAC-POSTED-GROUPS`` (at least one
group was graded), ``CTRL-HMAC-STALL-FULL`` (a stalled leg reads ``fifo_full`` = 1),
``CTRL-HMAC-BP-CLEAN`` (a beat into a FIFO that is not full completes), ``CTRL-HMAC-LENGTHS``
(every length cell ran), ``CTRL-HMAC-FE-DEPTH`` (the not-full leg writes fewer words than the
depth at full), ``CTRL-HMAC-WIPE-PRE`` (DIGEST before the wipe equals the golden and differs
from w), ``CTRL-HMAC-WIPE-AFTER-BUSY`` (the busy-wipe hash reads ``hmac_done`` = 1 and
``hmac_err`` = 0, ``STATUS.hmac_idle`` reads 1 before the w3 write, the DIGEST byte order is
known and neither byte order of w3 is a word of the digest read before the write). Log-only: ``INFO-HMAC-IDLE`` (``STATUS.hmac_idle`` at the reset, ``run``,
``stalled`` and ``drain`` reads; the reset read is graded by ``CHK-HMAC-STATUS``; no open
specification question), ``INFO-HMAC-STALL-N`` (N and the count of writes that the
measurement run completes with the stall held), ``INFO-HMAC-BP-HOLD-BEAT`` (index of the held
beat, beats accepted after ``fifo_full`` reads 1, ``no_resp_clk``, ``hold_clk``),
``INFO-HMAC-WIPE-BUSY`` (``WIPE_SECRET`` written while the keyed hash is in progress: the
completion flags and the compares of the digest with the unwiped golden and with the wipe
value; no text states the effect of a wipe while busy, so nothing of it is graded).

FCOV gate: a FAIL or a missing control closes the graded window for the rest of the leaf, and
no later leg opens it again. The sampler holds each cell of this leaf (``x_len_class``,
``x_fifo_state_mode``, ``cp_backpressure``, ``cp_hmac_fifo_empty_qual``, the
``hmac_fifo_empty`` cell of ``cp_hw_raise``, ``cp_wipe_secret``) at its DUT event; the leaf
writes the pass label ``hmac_fifo_pass`` for the cells a check graded only after that check
passes (``set_hmac_fifo_pass``), so no cell samples before its check.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_chk_log import SepChkLog
from env.sep_crypto_kat_rows import RFC4231_KEYS
from env.sep_fcov_gate import (
    HMAC_FIFO_PASS_BACKPRESSURE,
    HMAC_FIFO_PASS_EMPTY_AFTER_FULL,
    HMAC_FIFO_PASS_EMPTY_NOT_FULL,
    HMAC_FIFO_PASS_FIFO_STATE,
    HMAC_FIFO_PASS_HW_RAISE,
    HMAC_FIFO_PASS_LEN_CLASS,
    HMAC_FIFO_PASS_WIPE_DIGEST,
    HMAC_FIFO_PASS_WIPE_KEY,
    close_graded_window,
    open_graded_window,
    set_hmac_fifo_pass,
)
from env.sep_hmac_golden import SepDigestOrder, digest_words, hmac_sha2_bytes, sha2_bytes
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_base_test import sep_base_test
from sep_reg_meta import HMAC
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_resp_handshake, take_handshake
from seq_lib.sep_hmac_seq import (
    HMAC_CMD,
    HMAC_CMD_HASH_PROCESS,
    HMAC_CMD_HASH_START,
    HMAC_DIGEST,
    HMAC_DIGEST_WORDS,
    HMAC_ILLEGAL_KEYED,
    HMAC_INTR_DONE,
    HMAC_INTR_STATE,
    HMAC_KEY,
    HMAC_KEY_LENGTH,
    HMAC_MSG_FIFO,
    HMAC_STATUS,
    SepHmac,
    build_cfg,
)
from seq_lib.sep_sw_reset_seq import SW_RESET_N_RESET_DEFAULT, SepSwReset

TEST = "sep_hmac_fifo_stream_rand_test"

# SW_RESET_N baseline: the RDL reset value, every engine released except the Key
# Manager (bit 0) (hw/sys/sep/regs/gen/adoc/blocks/sep_reset_ctrl.adoc).
SW_RESET_BASELINE = SW_RESET_N_RESET_DEFAULT

HMAC_WIPE_SECRET = HMAC.addr("WIPE_SECRET")
RESP_OKAY = 0  # AXI BRESP OKAY
# Fewest beats in one posted group of the burst mode: the second beat is issued while the
# first is still outstanding.
POST_MIN = 2
ST_IDLE = HMAC.field_mask("STATUS", "hmac_idle")
ST_EMPTY = HMAC.field_mask("STATUS", "fifo_empty")
ST_FULL = HMAC.field_mask("STATUS", "fifo_full")
ST_DEPTH = HMAC.field_mask("STATUS", "fifo_depth")
ST_DEPTH_LSB = HMAC.field_lsb("STATUS", "fifo_depth")
ST_FIELDS = ST_IDLE | ST_EMPTY | ST_FULL | ST_DEPTH
# Message FIFO capacity in 32-bit entries (hmac/README.md:24, "32 x 32-bit message FIFO").
FIFO_CAP = 32
ST_RESET_IDLE = HMAC.field_reset("STATUS", "hmac_idle")
ST_RESET_EMPTY = HMAC.field_reset("STATUS", "fifo_empty")
INTR_FIFO_EMPTY = HMAC.field_mask("INTR_STATE", "fifo_empty")
INTR_HMAC_ERR = HMAC.field_mask("INTR_STATE", "hmac_err")
HMAC_INTR_TEST = HMAC.addr("INTR_TEST")
INTR_TEST_FIFO_EMPTY = HMAC.field_mask("INTR_TEST", "fifo_empty")
INTR_FIELDS = HMAC_INTR_DONE | INTR_FIFO_EMPTY | INTR_HMAC_ERR

# Length cells (bytes) per digest size. The SHA-256 block is 64 bytes and the SHA-384/512
# block is 128 bytes; the lengths sit on, below and above the padding and block edges.
LEN_CELLS: tuple[tuple[int, int], ...] = tuple(
    [(256, n) for n in (0, 1, 3, 4, 55, 56, 63, 64, 65, 200, 1000)]
    + [(sha, n) for sha in (384, 512) for n in (111, 112, 127, 128, 129, 200, 1000)]
)
MODES = ("burst", "gap", "byte")
STALL_MSG_BYTES = 1000

# HMAC keys of the RFC 4231 test cases 1 to 6 (env/sep_crypto_kat_rows.py). A row is
# zero-padded or cut to the 128 bytes of the 32 KEY registers; KEY_0 holds the first four
# bytes, big-endian (hmac.hjson:446).
_RFC4231_KEYS = RFC4231_KEYS
KEY_ROWS: tuple[tuple[int, ...], ...] = tuple(
    tuple(int.from_bytes(k.ljust(128, b"\0")[:128][i : i + 4], "big") for i in range(0, 128, 4))
    for k in _RFC4231_KEYS
)

# Outer limits of clean-time measurements only; never a contract.
DONE_BOUND = 200_000
DRAIN_BOUND = 50_000
RESET_BOUND = 2_000
CLEAN_BOUND = 2_000  # clocks for one beat into a FIFO that is not full
PROBE_EXTRA_MAX = 8  # log-only writes after fifo_full reads 1 in the measurement run
# Fixed narrow-lane message of CHK-HMAC-NARROW-WRITE: (byte lane, width in bytes) per write
# and the value of each write. The bytes join the message in write order, each value in
# little-endian byte order (endian_swap = 0).
NARROW_WRITES = ((0, 1), (1, 1), (2, 1), (3, 1), (2, 2), (0, 2), (1, 1), (3, 1), (2, 2), (3, 1))
NARROW_VALUES = (0x5B, 0xA1, 0xB2, 0xC3, 0xE5D4, 0x7C6D, 0xF6, 0x17, 0x3928, 0x4A)
AXSIZE = {1: 0, 2: 1, 4: 2}
# Termination bound of the hold window: the leg issues at most this many beats after
# fifo_full reads 1, then stops. It is not a spec value. The register text states that a write
# to a full FIFO is back-pressured and gives no packer capacity. A DUT that holds no beat
# within the bound, or that loses data, fails CHK-HMAC-BACKPRESSURE-HOLD. Logged as bound=.
BP_BEAT_BOUND = 16
# Clocks the cp_hmac_fifo_empty_qual sampler waits after a rise of STATUS.fifo_empty before
# it holds empty_not_full (CySettle of cov/sv/sep_fcov.sv); the not-full leg waits this long
# before its pass label. A testbench timing, not a spec value.
FQ_SETTLE_CLK = 64
# Pass-label bits of a hash whose digest a check graded: its length cell and the FIFO state
# at each of its message writes.
PASS_HASH = HMAC_FIFO_PASS_LEN_CLASS | HMAC_FIFO_PASS_FIFO_STATE
# Odd step added to the drawn w3 of CHK-HMAC-WIPE-AFTER-BUSY until neither byte order of w3
# is a word of the digest read before the write. A testbench constant, not a spec value.
W3_STEP = 0x9E3779B9


def _bswap32(v: int) -> int:
    return int.from_bytes(v.to_bytes(4, "big"), "little")


def legal_key_bits(sha: int) -> list[int]:
    return [k for k in HMAC_KEY_LENGTH if (sha, k) not in HMAC_ILLEGAL_KEYED]


def golden_digest(sha: int, hmac_en: bool, key_words, key_bits: int | None, msg: bytes) -> bytes:
    """Digest bytes of the hash; a DIGEST readback is graded with ``SepDigestOrder``."""
    if hmac_en:
        assert key_bits is not None
        key = b"".join(w.to_bytes(4, "big") for w in key_words[: key_bits // 32])
        out = hmac_sha2_bytes(key, msg, sha)
    else:
        out = sha2_bytes(msg, sha)
    assert len(out) == HMAC_DIGEST_WORDS[sha] * 4
    return out


def chunks(msg: bytes, mode: str) -> list[tuple[int, int]]:
    """The writes of a message as (byte count, value). Lane order little-endian (endian_swap 0).

    Burst and gap modes write whole words as 32-bit beats and a tail as one-byte beats.
    """
    if mode == "byte":
        return [(1, b) for b in msg]
    whole = len(msg) - len(msg) % 4
    out = [(4, int.from_bytes(msg[i : i + 4], "little")) for i in range(0, whole, 4)]
    out += [(1, b) for b in msg[whole:]]
    return out


@dataclass
class Hash:
    sha: int
    hmac_en: bool
    key_row: int
    key_bits: int | None

    def tag(self) -> str:
        return f"sha{self.sha}/{'hmac' if self.hmac_en else 'plain'}/k{self.key_bits}"


@dataclass
class Cell:
    h: Hash
    length: int
    mode: str
    gap: int
    rb: int
    msg: bytes


@dataclass
class StallLeg:
    h: Hash
    mode: str
    gap: int
    rb: int
    msg: bytes
    probe: bytes


@dataclass
class FeLeg:
    h: Hash
    probe: bytes


@dataclass
class WipeLeg:
    h: Hash
    msg1: bytes
    msg2: bytes
    w: int


@dataclass
class Plan:
    cells: list[Cell]
    stall: list[StallLeg]
    fe_full: FeLeg
    fe_notfull: FeLeg
    wipe: WipeLeg
    wipe_busy_w: int
    wipe_busy_w3: int


def _unique_msg(rng: SepSeededRng, nbytes: int) -> bytes:
    """Message bytes from 32-bit words that are unique and non-zero (the MSG_FIFO reset value)."""
    words: list[int] = []
    seen: set[int] = set()
    while len(words) * 4 < nbytes:
        w = rng.getrandbits(32)
        if w and w not in seen:
            seen.add(w)
            words.append(w)
    return b"".join(w.to_bytes(4, "little") for w in words)[:nbytes]


def _draw_hash(rng: SepSeededRng, sha: int | None = None, hmac_en: bool | None = None) -> Hash:
    if sha is None:
        sha = rng.choice((256, 384, 512))
    if hmac_en is None:
        hmac_en = bool(rng.choice((0, 1)))
    key_row = rng.randrange(len(KEY_ROWS))
    key_bits = rng.choice(legal_key_bits(sha)) if hmac_en else None
    return Hash(sha, hmac_en, key_row, key_bits)


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, as a pure function of the seed."""
    rng = SepSeededRng(seed)
    order = list(range(len(LEN_CELLS)))
    rng.shuffle(order)
    cells = []
    for idx in order:
        sha, length = LEN_CELLS[idx]
        mode = rng.choice(MODES)
        gap = rng.randrange(0, 201)
        rb = rng.randrange(1, 9)
        h = _draw_hash(rng, sha=sha)
        cells.append(Cell(h, length, mode, gap, rb, _unique_msg(rng, length)))
    modes = list(MODES)
    rng.shuffle(modes)
    stall = []
    for mode in modes:
        h = _draw_hash(rng)
        gap = rng.randrange(0, 201)
        rb = rng.randrange(1, 9)
        msg = _unique_msg(rng, STALL_MSG_BYTES)
        probe = _unique_msg(rng, STALL_MSG_BYTES)
        stall.append(StallLeg(h, mode, gap, rb, msg, probe))
    fe_full = FeLeg(_draw_hash(rng), _unique_msg(rng, STALL_MSG_BYTES))
    fe_notfull = FeLeg(_draw_hash(rng), _unique_msg(rng, 8))
    wh = _draw_hash(rng, hmac_en=True)
    msg1 = _unique_msg(rng, rng.randrange(1, 257))
    msg2 = _unique_msg(rng, rng.randrange(1, 257))
    g1 = golden_digest(wh.sha, True, KEY_ROWS[wh.key_row], wh.key_bits, msg1)
    d1 = digest_words(g1, "be") + digest_words(g1, "le")
    while True:
        w = int.from_bytes(bytes(rng.sample(range(256), 4)), "big")
        if w not in d1:
            break
    wipe_busy_w = rng.getrandbits(32)
    wipe_busy_w3 = rng.getrandbits(32)
    return Plan(
        cells, stall, fe_full, fe_notfull, WipeLeg(wh, msg1, msg2, w), wipe_busy_w, wipe_busy_w3
    )


class _TrialTimeout(Exception):
    """A bounded wait inside a trial expired; ``owner`` is the check that owns the wait."""

    def __init__(self, owner: str, bound: int, what: str) -> None:
        super().__init__(f"{owner} {what} bound={bound}")
        self.owner = owner
        self.bound = bound
        self.what = what


@pyuvm.test()
class sep_hmac_fifo_stream_rand_test(sep_base_test):
    """HMAC FIFO status, back-pressure, long messages, fifo_empty interrupt and secret wipe."""

    required_evidence = (
        "CHK-HMAC-STATUS",
        "CHK-HMAC-FIFO-CAP",
        "CHK-HMAC-BACKPRESSURE-HOLD",
        "CHK-HMAC-MSG",
        "CHK-HMAC-FIFOEMPTY",
        "CHK-HMAC-WIPE",
        "CHK-HMAC-WIPE-AFTER-BUSY",
        "CHK-HMAC-NARROW-WRITE",
        "CHK-HMAC-FE-INTRTEST",
        "CHK-HMAC-IDLE-DONE",
    )

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        plan = draw_plan(seed)
        self.chk = SepChkLog(self, TEST, seed)
        self._fcov_dead = False
        self._post_group = 0
        self._post_graded = 0
        self.digest_order = SepDigestOrder()
        self.logger.info(
            "INFO-PLAN seed=%d cells=[%s] stalled=[%s] fe_full=%s fe_notfull=%s wipe=%s/w=0x%08x/"
            "len1=%d/len2=%d wipe_busy=w2:0x%08x/w3:0x%08x",
            seed,
            ",".join(
                f"{c.h.tag()}:{c.length}:{c.mode}:gap{c.gap}:rb{c.rb}:row{c.h.key_row}"
                for c in plan.cells
            ),
            ",".join(f"{s.mode}:{s.h.tag()}:gap{s.gap}:rb{s.rb}" for s in plan.stall),
            plan.fe_full.h.tag(),
            plan.fe_notfull.h.tag(),
            plan.wipe.h.tag(),
            plan.wipe.w,
            len(plan.wipe.msg1),
            len(plan.wipe.msg2),
            plan.wipe_busy_w,
            plan.wipe_busy_w3,
        )

        await self.bring_up_no_cpu()
        self.dut = cocotb.top
        self._period_ps = round(self.cfg.sys_clk_period_ns * 1000)
        self.hmac = SepHmac(self)
        self.swrst = SepSwReset(self)
        self.swrst.value = SW_RESET_BASELINE
        await self.swrst.release("hmac")
        self.logger.info("INFO-BASELINE sw_reset_n=0x%02x", SW_RESET_BASELINE)
        self.dut.hmac_fifo_drain_stall_i.value = 0

        self.samples: list[tuple[str, int, int, int]] = []
        self.ran_lengths: set[tuple[int, int]] = set()

        # Reset values of STATUS (RDL reset: fifo_empty = 1, hmac_idle = 1).
        await self._reset_hmac()
        await self._status("idle", expect_reset=True)

        for i, cell in enumerate(plan.cells):
            await self._trial(self._cell_leg(cell), cell=i, len=cell.length, mode=cell.mode)
        for leg in plan.stall:
            await self._trial(self._stall_leg(leg), leg="stalled", mode=leg.mode)
        d_full = None
        try:
            d_full = await self._fe_full_leg(plan.fe_full)
        except _TrialTimeout as t:
            await self._timeout_fail(t, leg="full")
        if d_full is not None:
            await self._trial(self._fe_notfull_leg(plan.fe_notfull, d_full), leg="notfull")
        await self._trial(self._wipe_leg(plan.wipe), leg="wipe")
        await self._wipe_busy_leg(plan.wipe, plan.wipe_busy_w, plan.wipe_busy_w3)

        # Cross-sample relation: a depth read with fifo_full = 0 never exceeds a depth read
        # with fifo_full = 1 (hmac.adoc:157-159).
        full_depths = [d for _, d, f, _ in self.samples if f]
        notfull_depths = [d for _, d, f, _ in self.samples if not f]
        self._ctrl("HMAC-STALL-FULL", bool(full_depths), phase="all", full_samples=len(full_depths))
        if full_depths:
            self._grade(
                "HMAC-STATUS",
                max(notfull_depths, default=0) <= min(full_depths),
                phase="all",
                samples=len(self.samples),
                max_notfull_depth=max(notfull_depths, default=0),
                min_full_depth=min(full_depths),
            )
        self._ctrl(
            "HMAC-LENGTHS",
            self.ran_lengths == set(LEN_CELLS),
            ran=len(self.ran_lengths),
            cells=len(LEN_CELLS),
        )
        self._ctrl(
            "HMAC-POSTED-GROUPS",
            self._post_graded > 0,
            graded=self._post_graded,
            groups=self._post_group,
        )

        await self._reset_hmac()
        close_graded_window(self.logger)
        await self._narrow_write_leg()
        self.chk.finish()

    async def _narrow_write_leg(self) -> None:
        """CHK-HMAC-NARROW-WRITE: the fixed message at byte lanes 0 to 3, plain SHA-256.

        The graded FCOV window stays closed. A bounded wait that expires is a FAIL of this
        check, then an HMAC reset.
        """
        msg = b"".join(v.to_bytes(w, "little") for (_, w), v in zip(NARROW_WRITES, NARROW_VALUES))
        golden = golden_digest(256, False, KEY_ROWS[0], None, msg)
        n_words = len(golden) // 4
        tag = dict(
            sha=256,
            len=len(msg),
            lanes_widths=",".join(f"{lane}/{w}" for lane, w in NARROW_WRITES),
        )
        await self._reset_hmac()
        await self._wr(HMAC.addr("CFG"), build_cfg(hmac_en=False, sha_bits=256, key_bits=None))
        await self._wr(HMAC_CMD, HMAC_CMD_HASH_START)
        refused: list[str] = []
        for (lane, width), value in zip(NARROW_WRITES, NARROW_VALUES):
            seq = SepAxiAccessSeq(
                "hmac_msg_narrow_wr",
                op=SepAxiOp.WRITE,
                addr=HMAC_MSG_FIFO + lane,
                wdata=value,
                length=width,
                size=AXSIZE[width],
                # The check grades the response of each write.
                allow_unverified_write_resp=True,
            )
            await self.start_seq(seq)
            if not seq.resp_ok:
                refused.append(f"{lane}/{width}/{seq.resp_code}")
        await self._wr(HMAC_CMD, HMAC_CMD_HASH_PROCESS)
        t0 = self._now_clk()
        done = False
        while True:
            if await self._rd(HMAC_INTR_STATE) & HMAC_INTR_DONE:
                done = True
                break
            if self._now_clk() - t0 > DONE_BOUND:
                break
            await ClockCycles(self.dut.clk_i, 10)
        got = [await self._rd(HMAC_DIGEST[i]) for i in range(n_words)] if done else []
        match = bool(got) and self.digest_order.match(got, golden)[0]
        self._grade(
            "HMAC-NARROW-WRITE",
            done and not refused and match,
            **tag,
            writes=len(NARROW_WRITES),
            all_okay=int(not refused),
            refused_lane_width_resp=",".join(refused) or "-",
            digest_eq_golden=int(match),
            digest0=f"0x{got[0]:08x}" if got else "none",
            golden0=f"0x{self.digest_order.expected(golden)[0]:08x}",
            **({} if done else {"reason": "timeout", "bound": DONE_BOUND}),
        )
        await self._reset_hmac()

    # ------------------------------------------------------------------ helpers

    def _now_clk(self) -> int:
        return int(get_sim_time("ps")) // self._period_ps

    def _grade(self, name: str, cond: bool, **fields) -> bool:
        """Grade one check; a FAIL closes the FCOV window for the rest of the leaf."""
        cond = bool(cond)
        if not cond:
            close_graded_window(self.logger)
            self._fcov_dead = True
        return self.chk.ok(name, cond, **fields)

    def _ctrl(self, name: str, cond: bool, **fields) -> bool:
        """Log one control; a missing control closes the FCOV window like a FAIL."""
        cond = bool(cond)
        if not cond:
            close_graded_window(self.logger)
            self._fcov_dead = True
        return self.chk.ctrl(name, cond, **fields)

    async def _trial(self, coro, **fields) -> None:
        try:
            await coro
        except _TrialTimeout as t:
            await self._timeout_fail(t, **fields)
        except BaseException:
            close_graded_window(self.logger)
            self._fcov_dead = True
            raise

    async def _timeout_fail(self, t: _TrialTimeout, **fields) -> None:
        self._grade(t.owner, False, reason="timeout", wait=t.what, bound=t.bound, **fields)
        self.dut.hmac_fifo_drain_stall_i.value = 0
        await self._reset_hmac()

    async def _reset_hmac(self) -> None:
        """Clear SW_RESET_N bit 3, wait for the gated reset, restore, wait for an OKAY read."""
        close_graded_window(self.logger)
        dut = self.dut
        await self.swrst.park("hmac")
        for _ in range(RESET_BOUND):
            if self.rd(dut.hmac_gated_rst_n_probe_o) == 0:
                break
            await ClockCycles(dut.clk_i, 1)
        else:
            raise AssertionError(f"hmac_gated_rst_n_probe_o not active within {RESET_BOUND} clocks")
        await self.swrst.release("hmac")
        assert self.swrst.value == SW_RESET_BASELINE, f"SW_RESET_N 0x{self.swrst.value:x}"
        for _ in range(200):
            seq = SepAxiAccessSeq(
                "hmac_status",
                op=SepAxiOp.READ,
                addr=HMAC_STATUS,
                size=2,
                allow_ungraded_read_resp=True,
            )
            await self.start_seq(seq)
            if seq.resp_ok:
                return
            await ClockCycles(dut.clk_i, 10)
        raise AssertionError("HMAC STATUS read not OKAY within 200 tries after the reset")

    def _open(self) -> None:
        """Open the FCOV window, unless a check of the leaf has failed."""
        if self._fcov_dead:
            self.logger.info("FCOV-GATE stays closed: a check of this leaf failed")
            return
        open_graded_window(TEST, self.logger)

    async def _pass(self, bits: int) -> None:
        """Write ``hmac_fifo_pass`` for the cells a check graded, after that check passed.

        The bits rise on a clk_i edge inside the open window, hold for two edges, and
        return to 0 one edge before any later window close.
        """
        if self._fcov_dead:
            return
        clk = self.dut.clk_i
        await RisingEdge(clk)
        set_hmac_fifo_pass(bits, self.logger)
        await ClockCycles(clk, 2)
        set_hmac_fifo_pass(0, self.logger)
        await RisingEdge(clk)

    async def _rd(self, addr: int) -> int:
        return await self.hmac._rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.hmac._wr(addr, data)

    def _msg_seq(self, n: int, value: int) -> SepAxiAccessSeq:
        return SepAxiAccessSeq(
            "hmac_msg_wr",
            op=SepAxiOp.WRITE,
            addr=HMAC_MSG_FIFO,
            wdata=value,
            length=n,
            size={4: 2, 1: 0}[n],
        )

    async def _wr_chunk(self, n: int, value: int) -> None:
        seq = self._msg_seq(n, value)
        await self.start_seq(seq)
        if not seq.resp_ok:
            raise AssertionError(f"HMAC MSG_FIFO write of {n} byte(s) not OKAY")

    async def _timed_write(self, n: int, value: int) -> int:
        """Clocks from the issue of a beat to its write response (at least 1)."""
        cap = cocotb.start_soon(capture_resp_handshake("b"))
        t0 = int(get_sim_time("ps"))
        await self._wr_chunk(n, value)
        t1 = take_handshake(cap)
        if t1 is None:
            raise AssertionError("no B handshake seen for a completed MSG_FIFO write")
        return max(1, round((t1 - t0) / self._period_ps))

    async def _status(
        self,
        phase: str,
        *,
        expect_reset: bool = False,
        expect_done_idle: bool = False,
        depth_exp: int | None = None,
    ) -> dict:
        """Read STATUS and grade one sample (hmac.adoc:157-160).

        ``expect_done_idle`` marks the read after ``hmac_done`` = 1: it grades
        ``hmac_idle`` = 1 as CHK-HMAC-IDLE-DONE. Every other read logs ``hmac_idle`` as
        INFO-HMAC-IDLE. ``depth_exp`` is the known entry count of a read with the drain
        stall held; CHK-HMAC-STATUS then also grades ``fifo_depth`` == ``depth_exp``.
        """
        raw = await self._rd(HMAC_STATUS)
        st = {
            "depth": (raw & ST_DEPTH) >> ST_DEPTH_LSB,
            "full": int(bool(raw & ST_FULL)),
            "empty": int(bool(raw & ST_EMPTY)),
            "idle": int(bool(raw & ST_IDLE)),
        }
        cond = st["empty"] == int(st["depth"] == 0) and not (st["full"] and st["empty"])
        extra = {}
        if expect_reset:
            cond = cond and st["empty"] == ST_RESET_EMPTY and st["idle"] == ST_RESET_IDLE
            extra = {"reset_empty": ST_RESET_EMPTY, "reset_idle": ST_RESET_IDLE}
        if depth_exp is not None:
            cond = cond and st["depth"] == depth_exp
            extra["depth_exp"] = depth_exp
        self._grade(
            "HMAC-STATUS",
            cond,
            phase=phase,
            depth=st["depth"],
            full=st["full"],
            empty=st["empty"],
            idle=st["idle"],
            rsvd=f"0x{raw & ~ST_FIELDS & 0xFFFF_FFFF:x}",
            **extra,
        )
        self._grade(
            "HMAC-FIFO-CAP",
            not st["full"] or st["depth"] == FIFO_CAP,
            phase=phase,
            depth=st["depth"],
            full=st["full"],
            cap=FIFO_CAP,
        )
        if expect_done_idle:
            self._grade(
                "HMAC-IDLE-DONE",
                st["idle"] == 1,
                phase=phase,
                idle=st["idle"],
                expect=1,
                depth=st["depth"],
                empty=st["empty"],
            )
        else:
            self.chk.info(
                "HMAC-IDLE",
                phase=phase,
                idle=st["idle"],
                **({"chk": "CHK-HMAC-STATUS"} if expect_reset else {}),
            )
        self.samples.append((phase, st["depth"], st["full"], st["empty"]))
        return st

    async def _setup(self, h: Hash) -> None:
        """CFG (sha_en = 1), the 32 KEY words of the row in HMAC mode, then hash_start."""
        await self._wr(
            HMAC.addr("CFG"), build_cfg(hmac_en=h.hmac_en, sha_bits=h.sha, key_bits=h.key_bits)
        )
        if h.hmac_en:
            for i, word in enumerate(KEY_ROWS[h.key_row]):
                await self._wr(HMAC_KEY[i], word)
        await self._wr(HMAC_CMD, HMAC_CMD_HASH_START)

    async def _post_words(self, group: list[tuple[int, int]]) -> None:
        """Post 32-bit MSG_FIFO beats back to back: each beat is issued without a wait for
        the write response of the beat before it.

        The sequencer runs one access at a time, so the beats go on the CPU-LSU master
        directly. Every beat must complete OKAY within CLEAN_BOUND clocks per beat.
        ``CTRL-HMAC-POSTED`` requires at least two AW handshakes on ``s_axi`` before the
        first B handshake of a group of two or more beats, so a group the DUT takes one
        write at a time fails the leaf. A one-beat group has no second write to overlap
        and is logged only.
        """
        axi = self.env.axi_agent.driver.axi
        self._post_group += 1
        overlap = cocotb.start_soon(self._aw_before_first_b())
        evs = [
            axi.init_write(address=HMAC_MSG_FIFO, data=v.to_bytes(n, "little"), size=2)
            for n, v in group
        ]
        bound = CLEAN_BOUND * len(evs)
        for _ in range(bound + 1):
            if all(ev.is_set() for ev in evs):
                break
            await RisingEdge(self.dut.clk_i)
        for k, ev in enumerate(evs):
            if not ev.is_set() or ev.data is None:
                raise AssertionError(
                    f"posted MSG_FIFO beat {k} of {len(evs)} not answered in {bound} clocks"
                )
            code = worst_resp(getattr(ev.data, "resp", None))
            if code != RESP_OKAY:
                raise AssertionError(f"posted MSG_FIFO beat {k} of {len(evs)} resp={code}")
        issued = take_handshake(overlap)
        if len(evs) < 2:
            self.chk.info(
                "HMAC-POSTED-SINGLE",
                group=self._post_group,
                beats=len(evs),
                issued_before_first_b=issued,
            )
            return
        self._post_graded += 1
        self._ctrl(
            "HMAC-POSTED",
            issued is not None and issued >= 2,
            mode="burst",
            group=self._post_group,
            beats=len(evs),
            issued_before_first_b=issued,
        )

    async def _aw_before_first_b(self) -> int:
        """AW handshakes on ``s_axi`` up to and including the edge of the first B handshake.

        Sampled in ReadOnly after each clock edge, as ``capture_resp_handshake`` does.
        """
        dut = self.dut
        count = 0
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            if dut.s_axi_awvalid.value == 1 and dut.s_axi_awready.value == 1:
                count += 1
            if dut.s_axi_bvalid.value == 1 and dut.s_axi_bready.value == 1:
                return count

    async def _post_run(self, ch: list[tuple[int, int]], size: int, phase: str | None) -> int:
        """Post the 32-bit beats at the head of ``ch`` in groups of ``size``; read STATUS
        after each group when ``phase`` is set. Returns the number of beats written."""
        i = 0
        while i < len(ch) and ch[i][0] == 4:
            j = i
            while j < len(ch) and ch[j][0] == 4 and j - i < size:
                j += 1
            await self._post_words(ch[i:j])
            if phase is not None:
                await self._status(phase)
            i = j
        return i

    async def _write_msg(
        self, ch: list[tuple[int, int]], mode: str, gap: int, rb: int, phase: str
    ) -> None:
        """Write the chunks of a message. Burst mode posts the 32-bit beats in groups of
        max(POST_MIN, rb) and reads STATUS after each group; the one-byte tail and the other
        modes write one beat at a time and read STATUS after every rb writes."""
        start = 0
        if mode == "burst":
            start = await self._post_run(ch, max(POST_MIN, rb), phase)
        for i, (n, v) in enumerate(ch[start:], start):
            await self._wr_chunk(n, v)
            if mode == "gap" and gap:
                await ClockCycles(self.dut.clk_i, gap)
            if (i + 1) % rb == 0:
                await self._status(phase)

    async def _finish(self, sha: int, owner: str) -> list[int]:
        """hash_process, poll hmac_done, STATUS sample, read DIGEST, W1C hmac_done."""
        await self._wr(HMAC_CMD, HMAC_CMD_HASH_PROCESS)
        t0 = self._now_clk()
        while not (await self._rd(HMAC_INTR_STATE) & HMAC_INTR_DONE):
            if self._now_clk() - t0 > DONE_BOUND:
                raise _TrialTimeout(owner, DONE_BOUND, "hmac_done")
            await ClockCycles(self.dut.clk_i, 10)
        await self._status("idle", expect_done_idle=True)
        digest = [await self._rd(HMAC_DIGEST[i]) for i in range(HMAC_DIGEST_WORDS[sha])]
        await self._wr(HMAC_INTR_STATE, HMAC_INTR_DONE)
        return digest

    def _grade_msg(self, h: Hash, msg: bytes, mode: str, digest: list[int]) -> bool:
        golden = golden_digest(h.sha, h.hmac_en, KEY_ROWS[h.key_row], h.key_bits, msg)
        ok, _ = self.digest_order.match(digest, golden)
        return self._grade(
            "HMAC-MSG",
            ok,
            len=len(msg),
            mode=mode,
            sha=h.sha,
            hmac_en=int(h.hmac_en),
            key_bits=h.key_bits,
            **{"digest==golden": int(ok)},
            digest0=f"0x{digest[0]:08x}",
            golden0=f"0x{self.digest_order.expected(golden)[0]:08x}",
        )

    async def _drain(self, bound: int, owner: str) -> int:
        """Read STATUS until fifo_depth reads 0; return the clocks from the call. One read at least."""
        t0 = self._now_clk()
        while True:
            st = await self._status("drain")
            if st["depth"] == 0:
                return self._now_clk() - t0
            if self._now_clk() - t0 > bound:
                raise _TrialTimeout(owner, bound, "fifo_depth==0")

    async def _held_write(self, n: int, v: int):
        """Issue a beat as a task. Returns (task, seq, B-capture task, issue time in ps)."""
        cap = cocotb.start_soon(capture_resp_handshake("b"))
        seq = self._msg_seq(n, v)
        t0 = int(get_sim_time("ps"))
        task = cocotb.start_soon(self.start_seq(seq))
        return task, seq, cap, t0

    async def _wait_task(self, task, bound: int) -> bool:
        for _ in range(bound + 1):
            if task.done():
                return True
            await RisingEdge(self.dut.clk_i)
        return task.done()

    # ------------------------------------------------------------------ legs

    async def _cell_leg(self, c: Cell) -> None:
        await self._reset_hmac()
        self._open()
        await self._setup(c.h)
        await self._write_msg(chunks(c.msg, c.mode), c.mode, c.gap, c.rb, "run")
        digest = await self._finish(c.h.sha, "HMAC-MSG")
        if self._grade_msg(c.h, c.msg, c.mode, digest):
            await self._pass(PASS_HASH)
        self.ran_lengths.add((c.h.sha, c.length))

    async def _probe_n(self, leg: StallLeg) -> int | None:
        """Measurement run: N, the count of writes until ``STATUS`` reads ``fifo_full`` = 1.

        The writes that complete after that read with the stall held are logged only.
        """
        dut = self.dut
        await self._reset_hmac()
        await self._setup_stalled(leg.h)
        ch = chunks(leg.probe, leg.mode)
        word_mode = leg.mode != "byte"
        t_wr = await self._timed_write(*ch[0])
        count = 1
        st = await self._status("stalled", depth_exp=count if word_mode else None)
        while not st["full"] and count < len(ch):
            await self._wr_chunk(*ch[count])
            count += 1
            st = await self._status("stalled", depth_exp=count if word_mode else None)
        n_full = count
        if not st["full"]:
            self._ctrl("HMAC-STALL-FULL", False, mode=leg.mode, writes=count, run="probe")
            dut.hmac_fifo_drain_stall_i.value = 0
            await self._reset_hmac()
            return None
        pending = None
        for _ in range(PROBE_EXTRA_MAX):
            if count >= len(ch):
                break
            task, _seq, cap, _t0 = await self._held_write(*ch[count])
            if await self._wait_task(task, 16 * t_wr):
                take_handshake(cap)
                count += 1
                continue
            pending = (task, cap)
            break
        self.chk.info(
            "HMAC-STALL-N",
            mode=leg.mode,
            n_full=n_full,
            completed_with_stall=count,
            answered_after_full=count - n_full,
            t_wr=t_wr,
            held=int(pending is not None),
        )
        dut.hmac_fifo_drain_stall_i.value = 0
        if pending is not None:
            if not await self._wait_task(pending[0], 64 * t_wr):
                raise AssertionError(
                    f"measurement-run beat stays unanswered {64 * t_wr} clocks after the stall release"
                )
            take_handshake(pending[1])
        await self._reset_hmac()
        return n_full

    async def _setup_stalled(self, h: Hash) -> None:
        await self._wr(
            HMAC.addr("CFG"), build_cfg(hmac_en=h.hmac_en, sha_bits=h.sha, key_bits=h.key_bits)
        )
        if h.hmac_en:
            for i, word in enumerate(KEY_ROWS[h.key_row]):
                await self._wr(HMAC_KEY[i], word)
        self.dut.hmac_fifo_drain_stall_i.value = 1
        await ClockCycles(self.dut.clk_i, 2)
        await self._wr(HMAC_CMD, HMAC_CMD_HASH_START)

    async def _stall_leg(self, leg: StallLeg) -> None:
        dut = self.dut
        n = await self._probe_n(leg)
        if n is None:
            return
        # The measurement run ends with an HMAC reset.
        self._open()
        await self._setup_stalled(leg.h)
        ch = chunks(leg.msg, leg.mode)
        assert len(ch) > n + BP_BEAT_BOUND, (
            f"message of {len(ch)} writes cannot hold {n} + {BP_BEAT_BOUND} writes"
        )
        # Clean write: the FIFO is empty, so the beat completes OKAY within
        # CLEAN_BOUND clocks. A beat that is held or refused here leaves the
        # held-beat check below without its control.
        task, seq, cap, t0 = await self._held_write(*ch[0])
        answered = await self._wait_task(task, CLEAN_BOUND)
        t_resp = take_handshake(cap)
        clean_ok = answered and t_resp is not None and seq.resp_ok
        t_clean = (
            max(1, round((t_resp - t0) / self._period_ps)) if t_resp is not None else CLEAN_BOUND
        )
        self._ctrl(
            "HMAC-BP-CLEAN",
            clean_ok,
            mode=leg.mode,
            clean_clk=t_clean if t_resp is not None else "none",
            bound=CLEAN_BOUND,
            resp="OKAY" if seq.resp_ok else f"code{seq.resp_code}",
        )
        if not clean_ok:
            dut.hmac_fifo_drain_stall_i.value = 0
            if not answered and not await self._wait_task(task, DRAIN_BOUND):
                raise AssertionError(
                    "clean MSG_FIFO beat never answered; the single host path is blocked, "
                    "so the leaf stops"
                )
            await self._reset_hmac()
            return
        first = 1
        if leg.mode == "burst":
            # Posted groups below the fill count: the FIFO takes every one of them.
            first += await self._post_run(ch[1:n], max(POST_MIN, leg.rb), None)
        for i in range(first, n):
            await self._wr_chunk(*ch[i])
            if leg.mode == "gap" and leg.gap:
                await ClockCycles(dut.clk_i, leg.gap)
        st = await self._status("stalled", depth_exp=n if leg.mode != "byte" else None)
        self._ctrl("HMAC-STALL-FULL", st["full"] == 1, mode=leg.mode, writes=n, run="leg")

        # Hold window: with the stall held and fifo_full read 1, issue the next beats one at a
        # time. A beat with no write response for `hold` clocks is the held beat. The byte
        # packer in front of the FIFO can accept beats after fifo_full reads 1, and the register
        # text (hmac.adoc:159) does not state how many, so the index of the held beat is
        # log-only; the graded part is that a beat is held before the termination bound
        # BP_BEAT_BOUND (not a spec value). No other
        # access goes on the host path during a hold.
        hold = 16 * t_clean
        accepted: list[str] = []
        held = None
        no_resp_clk = None
        idx = n
        while idx < n + BP_BEAT_BOUND:
            task, seq, cap, t0 = await self._held_write(*ch[idx])
            await ClockCycles(dut.clk_i, hold)
            if not cap.done() and not task.done():
                held = (task, seq, cap, t0)
                no_resp_clk = hold
                break
            await self._wait_task(task, hold)
            t_resp = take_handshake(cap)
            no_resp_clk = None if t_resp is None else round((t_resp - t0) / self._period_ps)
            accepted.append("OKAY" if seq.resp_ok else f"code{seq.resp_code}")
            idx += 1
        dut.hmac_fifo_drain_stall_i.value = 0
        self.chk.info(
            "HMAC-BP-HOLD-BEAT",
            mode=leg.mode,
            n_full=n,
            hold_beat=idx + 1 if held is not None else "none",
            accepted_after_full=len(accepted),
            no_resp_clk=no_resp_clk if no_resp_clk is not None else "none",
            hold_clk=hold,
        )
        held_resp = "none"
        if held is not None:
            task, seq, cap, t0 = held
            bound = 64 * t_clean
            if not await self._wait_task(task, bound):
                self._grade(
                    "HMAC-BACKPRESSURE-HOLD",
                    False,
                    mode=leg.mode,
                    reason="timeout",
                    bound=bound,
                    clean_clk=t_clean,
                )
                raise AssertionError(
                    "held MSG_FIFO beat never answered after the stall release; the single "
                    "host path is blocked, so the leaf stops"
                )
            take_handshake(cap)
            held_resp = "OKAY" if seq.resp_ok else f"code{seq.resp_code}"
            idx += 1

        await self._write_msg(ch[idx:], leg.mode, leg.gap, leg.rb, "drain")
        await self._drain(DRAIN_BOUND, "HMAC-STATUS")
        digest = await self._finish(leg.h.sha, "HMAC-MSG")
        self._grade_msg(leg.h, leg.msg, leg.mode, digest)
        golden = golden_digest(
            leg.h.sha, leg.h.hmac_en, KEY_ROWS[leg.h.key_row], leg.h.key_bits, leg.msg
        )
        no_loss, _ = self.digest_order.match(digest, golden)
        accepted_ok = all(r == "OKAY" for r in accepted)
        bp_ok = self._grade(
            "HMAC-BACKPRESSURE-HOLD",
            held is not None and held_resp == "OKAY" and accepted_ok and no_loss,
            mode=leg.mode,
            full=st["full"],
            held=int(held is not None),
            bound=BP_BEAT_BOUND,
            hold_clk=hold,
            clean_clk=t_clean,
            accepted_resp=",".join(accepted) or "none",
            held_resp_after_release=held_resp,
            **{"digest==golden": int(no_loss)},
        )
        if bp_ok:
            await self._pass(PASS_HASH | HMAC_FIFO_PASS_BACKPRESSURE)

    async def _fe_full_leg(self, leg: FeLeg) -> int | None:
        dut = self.dut
        await self._reset_hmac()
        self._open()
        await self._setup_stalled(leg.h)
        ch = chunks(leg.probe, "burst")
        st = {"full": 0}
        writes = 0
        while not st["full"] and writes < len(ch):
            await self._wr_chunk(*ch[writes])
            writes += 1
            st = await self._status("stalled", depth_exp=writes)
        if not st["full"]:
            self._ctrl("HMAC-STALL-FULL", False, leg="full", writes=writes)
            dut.hmac_fifo_drain_stall_i.value = 0
            await self._reset_hmac()
            return None
        d_full = st["depth"]
        dut.hmac_fifo_drain_stall_i.value = 0
        t_drain = max(1, await self._drain(DRAIN_BOUND, "HMAC-FIFOEMPTY"))
        await ClockCycles(dut.clk_i, 4 * t_drain)
        intr = await self._rd(HMAC_INTR_STATE) & INTR_FIELDS
        state = int(bool(intr & INTR_FIFO_EMPTY))
        if self._grade(
            "HMAC-FIFOEMPTY",
            state == 1,
            leg="full",
            full_before=1,
            state=state,
            t_drain=t_drain,
            depth_at_full=d_full,
            writes=writes,
        ):
            await self._pass(HMAC_FIFO_PASS_EMPTY_AFTER_FULL | HMAC_FIFO_PASS_HW_RAISE)
        self.t_drain = t_drain
        return d_full

    async def _fe_notfull_leg(self, leg: FeLeg, d_full: int) -> None:
        dut = self.dut
        await self._reset_hmac()
        self._open()
        await self._setup(leg.h)
        ch = chunks(leg.probe, "burst")[:2]
        self._ctrl("HMAC-FE-DEPTH", d_full > len(ch), writes=len(ch), depth_at_full=d_full)
        for n, v in ch:
            await self._wr_chunk(n, v)
            await self._status("run")
        await self._drain(4 * self.t_drain, "HMAC-STATUS")
        await ClockCycles(dut.clk_i, 4 * self.t_drain)
        intr = await self._rd(HMAC_INTR_STATE) & INTR_FIELDS
        state = int(bool(intr & INTR_FIFO_EMPTY))
        if self._grade(
            "HMAC-FIFOEMPTY",
            state == 0,
            leg="notfull",
            full_before=0,
            state=state,
            t_drain=self.t_drain,
            writes=len(ch),
        ):
            await ClockCycles(dut.clk_i, FQ_SETTLE_CLK)
            await self._pass(HMAC_FIFO_PASS_EMPTY_NOT_FULL)
        # Control: the writes reached the message. The hash of the written bytes
        # equals its golden, so a dropped write cannot leave fifo_empty at 0 here.
        h = leg.h
        msg = b"".join(v.to_bytes(n, "little") for n, v in ch)
        digest = await self._finish(h.sha, "HMAC-FE-MSG")
        golden = golden_digest(h.sha, h.hmac_en, KEY_ROWS[h.key_row], h.key_bits, msg)
        self._ctrl(
            "HMAC-FE-MSG",
            self.digest_order.match(digest, golden)[0],
            writes=len(ch),
            len=len(msg),
            digest0=f"0x{digest[0]:08x}",
            golden0=f"0x{self.digest_order.expected(golden)[0]:08x}",
        )
        # A software write to INTR_TEST.fifo_empty; the window is closed so the forced
        # bit reaches no FCOV sample. The read right before the write must show 0, so a
        # 1 after it comes from the INTR_TEST write.
        close_graded_window(self.logger)
        st_pre = int(bool(await self._rd(HMAC_INTR_STATE) & INTR_FIFO_EMPTY))
        self._ctrl("HMAC-FE-INTRTEST", st_pre == 0, state_pre_write=st_pre)
        await self._wr(HMAC_INTR_TEST, INTR_TEST_FIFO_EMPTY)
        await ClockCycles(dut.clk_i, 1)
        st_1 = int(bool(await self._rd(HMAC_INTR_STATE) & INTR_FIFO_EMPTY))
        self._grade("HMAC-FE-INTRTEST", st_1 == 1, state_pre_write=st_pre, state_1clk=st_1)
        await ClockCycles(dut.clk_i, FQ_SETTLE_CLK)
        st_settle = await self._rd(HMAC_INTR_STATE) & INTR_FIFO_EMPTY
        await self._wr(HMAC_INTR_STATE, INTR_FIFO_EMPTY)
        st_w1c = await self._rd(HMAC_INTR_STATE) & INTR_FIFO_EMPTY
        self.chk.info(
            "HMAC-FE-INTRTEST",
            state_before=state,
            state_settle=int(bool(st_settle)),
            settle_clk=FQ_SETTLE_CLK,
            state_after_w1c=int(bool(st_w1c)),
            graded="none",
        )

    async def _wipe_leg(self, leg: WipeLeg) -> None:
        """CHK-HMAC-WIPE on the values of ``leg``.

        The FCOV window opens right before the ``WIPE_SECRET`` write; after the check passes
        the leaf writes the pass label of the wipe cells and of the next hash, then closes
        the window.
        """
        h = leg.h
        n_words = HMAC_DIGEST_WORDS[h.sha]
        await self._reset_hmac()
        await self._setup(h)
        await self._write_msg(chunks(leg.msg1, "burst"), "burst", 0, 8, "run")
        d1 = await self._finish(h.sha, "HMAC-WIPE")
        self._grade_msg(h, leg.msg1, "burst", d1)
        g1 = golden_digest(h.sha, True, KEY_ROWS[h.key_row], h.key_bits, leg.msg1)
        d1_ok, _ = self.digest_order.match(d1, g1)
        # hmac.hjson:420-425: the value overwrites the secret key and the digest; a 64-bit
        # word of SHA-384/512 holds the 32-bit value twice, so every digest word holds w.
        # A DIGEST word reads the big-endian read of the bytes of w (digest_swap = 0).
        w_read = self.digest_order.expected(leg.w.to_bytes(4, "big") * n_words)
        self._ctrl(
            "HMAC-WIPE-PRE",
            d1_ok and self.digest_order.order is not None and w_read[0] not in d1,
            w=f"0x{leg.w:08x}",
            expect_word=f"0x{w_read[0]:08x}",
            dswap0=self.digest_order.order or "-",
            digest_eq_golden=int(d1_ok),
        )

        self._open()
        await self._wr(HMAC_WIPE_SECRET, leg.w)
        after = [await self._rd(HMAC_DIGEST[i]) for i in range(n_words)]
        digest_all_w = self.digest_order.order is not None and after == w_read

        # The next HMAC writes CFG and no KEY word, so it hashes with a key of all-w words.
        await self._wr(
            HMAC.addr("CFG"), build_cfg(hmac_en=True, sha_bits=h.sha, key_bits=h.key_bits)
        )
        await self._wr(HMAC_CMD, HMAC_CMD_HASH_START)
        await self._write_msg(chunks(leg.msg2, "burst"), "burst", 0, 8, "run")
        d2 = await self._finish(h.sha, "HMAC-WIPE")
        g2 = golden_digest(h.sha, True, [leg.w] * 32, h.key_bits, leg.msg2)
        key_ok, _ = self.digest_order.match(d2, g2)
        ok = self._grade(
            "HMAC-WIPE",
            digest_all_w and key_ok,
            sha=h.sha,
            klen=h.key_bits,
            w=f"0x{leg.w:08x}",
            expect_word=f"0x{w_read[0]:08x}",
            dswap0=self.digest_order.order or "-",
            words=n_words,
            digest_all_w=int(digest_all_w),
            **{"key_half_digest==golden_key_w": int(key_ok)},
            digest_after0=f"0x{after[0]:08x}",
            digest_after=",".join(f"0x{v:08x}" for v in after),
        )
        if ok:
            await self._pass(PASS_HASH | HMAC_FIFO_PASS_WIPE_DIGEST | HMAC_FIFO_PASS_WIPE_KEY)
        close_graded_window(self.logger)

    async def _wipe_busy_leg(self, leg: WipeLeg, w2: int, w3: int) -> None:
        """A ``WIPE_SECRET`` write while a keyed hash is in progress, then one at idle.

        The window stays closed. The hash writes half of the message, then ``w2`` to
        ``WIPE_SECRET``, then the rest of the message, then hash_process; that part is
        logged only. After the hash completes and HMAC is idle, a write of w3 to
        ``WIPE_SECRET`` is graded as CHK-HMAC-WIPE-AFTER-BUSY.
        """
        h = leg.h
        n_words = HMAC_DIGEST_WORDS[h.sha]
        await self._reset_hmac()
        await self._setup(h)
        ch = chunks(leg.msg2, "burst")
        half = len(ch) // 2
        for n, v in ch[:half]:
            await self._wr_chunk(n, v)
        st = await self._rd(HMAC_STATUS)
        await self._wr(HMAC_WIPE_SECRET, w2)
        for n, v in ch[half:]:
            await self._wr_chunk(n, v)
        await self._wr(HMAC_CMD, HMAC_CMD_HASH_PROCESS)
        t0 = self._now_clk()
        intr = 0
        while not (intr & (HMAC_INTR_DONE | INTR_HMAC_ERR)):
            if self._now_clk() - t0 > DONE_BOUND:
                break
            await ClockCycles(self.dut.clk_i, 10)
            intr = await self._rd(HMAC_INTR_STATE)
        digest = [await self._rd(HMAC_DIGEST[i]) for i in range(n_words)]
        golden = golden_digest(h.sha, True, KEY_ROWS[h.key_row], h.key_bits, leg.msg2)
        w2_read = self.digest_order.expected(w2.to_bytes(4, "big") * n_words)
        self.chk.info(
            "HMAC-WIPE-BUSY",
            sha=h.sha,
            klen=h.key_bits,
            w2=f"0x{w2:08x}",
            words_before=half,
            words_total=len(ch),
            status_at_wipe=f"0x{st:08x}",
            idle_at_wipe=int(bool(st & ST_IDLE)),
            done=int(bool(intr & HMAC_INTR_DONE)),
            hmac_err=int(bool(intr & INTR_HMAC_ERR)),
            **{"digest==golden_key": int(self.digest_order.match(digest, golden)[0])},
            digest_all_w2=int(self.digest_order.order is not None and digest == w2_read),
            digest0=f"0x{digest[0]:08x}",
            graded="none",
        )

        done = bool(intr & HMAC_INTR_DONE)
        err = bool(intr & INTR_HMAC_ERR)
        st_idle = await self._rd(HMAC_STATUS)
        await self._wr(HMAC_INTR_STATE, HMAC_INTR_DONE)
        # w3 is out of the digest just read, in either byte order, so the graded read
        # cannot match a DIGEST that the write left unchanged.
        w3_draw = w3
        while w3 in digest or _bswap32(w3) in digest:
            w3 = (w3 + W3_STEP) & 0xFFFFFFFF
        w3_free = w3 not in digest and _bswap32(w3) not in digest
        w3_read = self.digest_order.expected(w3.to_bytes(4, "big") * n_words)
        self._ctrl(
            "HMAC-WIPE-AFTER-BUSY",
            done
            and not err
            and bool(st_idle & ST_IDLE)
            and self.digest_order.order is not None
            and w3_free,
            done=int(done),
            hmac_err=int(err),
            status_pre_write=f"0x{st_idle:08x}",
            idle_pre_write=int(bool(st_idle & ST_IDLE)),
            dswap0=self.digest_order.order or "-",
            w3_draw=f"0x{w3_draw:08x}",
            w3=f"0x{w3:08x}",
            w3_free=int(w3_free),
        )
        await self._wr(HMAC_WIPE_SECRET, w3)
        after = [await self._rd(HMAC_DIGEST[i]) for i in range(n_words)]
        self._grade(
            "HMAC-WIPE-AFTER-BUSY",
            self.digest_order.order is not None and after == w3_read,
            sha=h.sha,
            w3=f"0x{w3:08x}",
            expect_word=f"0x{w3_read[0]:08x}",
            dswap0=self.digest_order.order or "-",
            words=n_words,
            digest_before0=f"0x{digest[0]:08x}",
            digest_after=",".join(f"0x{v:08x}" for v in after),
        )
        await self._reset_hmac()
