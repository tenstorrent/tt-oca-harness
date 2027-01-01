# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Traffic, model and grading of the CPU LSU, the SMN inbound master and the Secure DMA together.

The first part of the module is pure: the plan drawn from the seed
(``draw_plan``), the record types and the graders (``grade_bus``,
``grade_dma_beats``, ``grade_copy_reads``, ``round_overlap``,
``pair_overlap``, ``reads_in_copy``, ``debug_overlap``). It holds no
simulator handle.
The second part (``MmSampler``, ``AllMasterTraffic``) drives the DUT.

Ownership. Every byte that the traffic writes has one owner master, and only the
owner writes it. A 64-bit shared word has two owners, one per half. One lock per
register word, SRAM lane or SRAM slot makes a write start only when no access to
it is open, and a read only when no write to it is open. So a read graded by
``CHK-MM-DATA`` has one legal value, whatever the arbitration. A read of the DMA
half of a shared word, or of the destination register of a copy, takes no lock
and can overlap DMA writes; ``grade_copy_reads`` holds its legal values. A
write counts as written when its master takes an OKAY response.

Rounds. In a round two write workers and two read workers run on each of
``s_axi`` (LSU) and ``m_axi`` (SMN inbound), each a closed loop on units of
its own master at one target, while one DMA copy reads from or writes to that
target. When the copy goes to a register, one read worker of each bus also reads
that register. The two read workers of a bus share one AXI ID. GO goes out after the
first response of every worker, and the workers stop after BUSY falls.

Clock. The pin watch of each bus, the DMA tap and ``MmSampler`` sample after
the rising edge of ``clk_i`` in the read-only phase, and start in the same
time step, so their clock counters are equal; ``_check_clocks`` compares them.
A request is open from its first VALID clock to the clock of its B handshake
or of its last R handshake, both included.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, SimTimeoutError, Timer, with_timeout
from env.sep_dma_tap import FIELDS, SepDmaTap, SepDmaWdataSampler
from env.sep_fabric_tap import SepFabricTap
from env.sep_fcov_gate import close_graded_window, fcov_present, open_graded_window
from env.sep_filter_model import FilterEntry
from env.sep_jtag_dmi import (
    DM_DMCONTROL,
    DMCONTROL_DMACTIVE,
    IR_DMI,
    IR_WIDTH,
    PIN_MAP,
    DmiError,
    SepJtagDmi,
)
from env.sep_seeded_rng import SepSeededRng
from ocah_jtag_vip import OcahJtagMasterDriver
from sep_reg_meta import RegBlock, sym

from seq_lib.sep_dma_ops import (
    ADDR_SPACE_ID,
    CONTROL,
    RANGE_BASE,
    RANGE_LIMIT,
    RANGE_VALID,
    ST_DONE,
    STATUS,
    SepDmaOps,
    SepMemWords,
    asid_word,
    dma_asid_codes,
    dma_width_codes,
)
from seq_lib.sep_fabric_filter_bank_seq import SepFilterBank
from seq_lib.sep_outbound_contention_seq import LSU_PROT, PinWatch, run_all
from seq_lib.sep_sram_inbound_burst_seq import SepSramByteModel

FCOV_OWNER = "sep_fabric_all_master_traffic_rand_test"

LSU, SMN = "s_axi", "m_axi"
BUSES = (LSU, SMN)
TARGETS = ("sram", "crypto", "sys_csr")
SIDES = ("src", "dst")  # the DMA side at the target of the round
PAIRS = ("lsu_si", "lsu_dma", "si_dma")

SRAM = sym("SEP_SRAM_MEM_BASE_ADDR")
LSU_LANES = SRAM + 0x04000  # 4 lanes of 1 KiB
SMN_PAGES = SRAM + 0x08000  # 4 pages of 128-byte slots
SHARED_PAGE = SRAM + 0x0C000  # one 1 KiB block per master pair
BUF_A = SRAM + 0x10000  # DMA source
BUF_B = SRAM + 0x12000  # DMA destination
DBG_PAGE = SRAM + 0x14000
PAGE = 0x1000
LANE_BYTES = 0x400
SLOT_BYTES = 128
BUF_WORDS = 0x2000 // 4

_KMAC = RegBlock("KMAC")
_DMA = RegBlock("SECURE_DMA")
PREFIX_ADDRS = tuple(_KMAC.addr(f"PREFIX_{i}_") for i in range(11))
SCRATCH_ADDRS = tuple(
    sym(f"SEP_SCRATCH_WRAP_SCRATCH_{bank}_SCRATCH_{i}__REG_ADDR")
    for bank in ("COLD", "WARM")
    for i in range(8)
)
REG_POOLS = {"crypto": PREFIX_ADDRS, "sys_csr": SCRATCH_ADDRS}

BURST_BEATS = (1, 2, 4, 8, 16)
LONG_BEATS = (4, 8, 16)
COPY_WORDS = (64, 96)  # inclusive range of the drawn copy length
SBA_COPY_WORDS = 512
SHARED_COPY_WORDS = 32
SHARED_STEPS = 8

ACCESS_CLKS = 40_000
COPY_CLKS_PER_WORD = 200
EXTRA_ACCESSES = 64  # accesses of one worker after the stop request
FAIL_LINES = 8  # FAIL lines printed per check and leg

# Debug module: TCK is a whole number of ps strictly between 3 and 8 clk_i
# periods and never a multiple of the clk_i period.
TCK_STEP_PS = 4
TCK_MIN_CLKS = 3
TCK_MAX_CLKS = 8
SB_BUSY_READS = 1024
DMI_ACCESS_TCK = 112
DBG_CLKS = (8 + SB_BUSY_READS) * DMI_ACCESS_TCK * TCK_MAX_CLKS

_REQ_BITS = {name: (lsb, width) for name, lsb, width in FIELDS}


# --------------------------------------------------------------------- plan
class Values:
    """Drawn 32-bit values: never 0 and never the same value twice in one run."""

    def __init__(self, rng: SepSeededRng) -> None:
        self._rng = rng
        self.used = {0}

    def word(self) -> int:
        while True:
            v = self._rng.getrandbits(32)
            if v not in self.used:
                self.used.add(v)
                return v

    def words(self, n: int) -> list[int]:
        return [self.word() for _ in range(n)]

    def data(self, nbytes: int) -> bytes:
        return words_to_bytes(self.words(nbytes // 4))


def words_to_bytes(words: Iterable[int]) -> bytes:
    return b"".join(w.to_bytes(4, "little") for w in words)


def bytes_to_words(data: bytes) -> list[int]:
    return [int.from_bytes(data[i : i + 4], "little") for i in range(0, len(data), 4)]


@dataclass(eq=False)
class Unit:
    """What one lock protects: a register word, an SRAM lane or an SRAM slot."""

    kind: str  # "reg", "lane" or "slot"
    words: tuple[int, ...]  # register address; 8-byte word addresses; slot address
    writing: bool = False
    readers: int = 0
    fresh: bool = False  # written since the last read of the round started
    n: dict[bool, int] = field(default_factory=lambda: {True: 0, False: 0})

    @property
    def free(self) -> bool:
        return not self.writing and not self.readers

    def spans(self) -> list[tuple[int, int]]:
        """(address, bytes) of every word of the unit."""
        size = {"reg": 4, "lane": 8, "slot": SLOT_BYTES}[self.kind]
        return [(a, size) for a in self.words]


class UnitPool:
    """The units of one master at one target, with one lock each.

    A write holds its unit alone. Reads may share a unit. Two writers and two
    readers can hold all four units of a pool, and a worker that then takes the
    unit it just released never moves to another one. So a reader takes a unit
    that was written since its last read, and without one it joins the unit of
    the other reader, which leaves a unit free for the next write.
    The second read of a round takes another unit than the first one. Both are
    open at once on one AXI ID, so each round has two reads whose order shows
    in the data.
    """

    def __init__(self, units: Sequence[Unit]) -> None:
        self.units = list(units)

    def start_round(self) -> None:
        for u in self.units:
            if not u.free:
                raise AssertionError(f"unit 0x{u.words[0]:08x} is locked at the start of a round")
            u.fresh = False
            u.n = {True: 0, False: 0}

    def acquire(self, wr: bool, rng: SepSeededRng) -> Unit:
        """Lock one unit, drawn from the candidates with the fewest accesses of this direction."""
        if wr:
            open_to = [u for u in self.units if u.free]
        else:
            idle = [u for u in self.units if not u.writing]
            if sum(u.n[False] for u in self.units) == 1:
                open_to = [u for u in idle if not u.readers]
            else:
                open_to = [u for u in idle if u.fresh] or [u for u in idle if u.readers] or idle
        if not open_to:
            raise AssertionError("no free unit: more workers than units")
        low = min(u.n[wr] for u in open_to)
        unit = rng.choice([u for u in open_to if u.n[wr] == low])
        unit.writing = wr
        unit.readers += not wr
        unit.fresh = wr
        unit.n[wr] += 1
        return unit

    def release(self, unit: Unit) -> None:
        if unit.writing:
            unit.writing = False
        else:
            unit.readers -= 1

    def reached(self, wr: bool) -> bool:
        return all(u.n[wr] for u in self.units)


@dataclass(frozen=True)
class RegOwners:
    lsu: tuple[int, ...]
    smn: tuple[int, ...]
    dma: int
    dbg_wr: int
    dbg_rd: int


@dataclass(frozen=True)
class Copy:
    """One DMA copy of 4-byte beats. A side that does not increment keeps its address."""

    n: int
    src: int
    dst: int
    src_inc: bool
    dst_inc: bool
    words: tuple[int, ...]  # golden of each write beat
    fill: tuple[int, ...] = ()  # destination content before GO

    def src_addr(self, i: int) -> int:
        return self.src + 4 * i * self.src_inc

    def dst_addr(self, i: int) -> int:
        return self.dst + 4 * i * self.dst_inc


@dataclass(frozen=True)
class Round:
    index: int
    target: str
    side: str
    copy: Copy
    lsu_ids: tuple[int, int, int]  # writer, writer, both readers
    smn_ids: tuple[int, int, int]
    dbg_wr: tuple[int, int, int] = (0, 0, 0)  # address, value, value before the write
    dbg_rd: tuple[int, int] = (0, 0)  # address, staged value

    @property
    def name(self) -> str:
        return f"r{self.index}:{self.target}:{self.side}"


@dataclass(frozen=True)
class SharedLeg:
    pair: str
    word: int
    halves: dict[str, int]  # master -> byte offset of its half
    copy: Copy | None
    pre: dict[str, int]  # value of each half before the leg
    ids: dict[str, tuple[int, int]]  # bus -> (write ID, read ID)

    @property
    def name(self) -> str:
        return f"shared:{self.pair}"


@dataclass
class Plan:
    seed: int
    sba: bool
    values: Values
    regs: dict[str, RegOwners]
    lsu_lanes: list[Unit]
    smn_slots: list[Unit]
    rounds: list[Round]
    shared: list[SharedLeg]
    final_block: int
    final_copy_dst: int
    final_fill: tuple[int, ...]
    final_ids: dict[str, int]
    dbg_final: dict[str, int]
    worker_seeds: dict[tuple[int, str, int], int]

    def units(self, bus: str, target: str) -> list[Unit]:
        if target == "sram":
            return self.lsu_lanes if bus == LSU else self.smn_slots
        owners = self.regs[target].lsu if bus == LSU else self.regs[target].smn
        return [Unit("reg", (a,)) for a in owners]


def target_dir_index(rnd: Round, wr: bool) -> int:
    return TARGETS.index(rnd.target) * 4 + 2 * wr + SIDES.index(rnd.side)


def at_target(target: str, addr: int) -> bool:
    if target == "sram":
        return LSU_LANES <= addr < DBG_PAGE + PAGE
    return addr in REG_POOLS[target]


def _draw_lsu_ids(rng: SepSeededRng) -> tuple[int, int, int]:
    ids = [1, 2, 3]
    rng.shuffle(ids)
    return ids[0], ids[1], ids[2]


def _draw_smn_ids(rng: SepSeededRng) -> tuple[int, int, int]:
    """The writer IDs are equal in bits 2:0 and differ above; the reader ID differs from both."""
    low = rng.randrange(8)
    hi = rng.sample(range(8), 2)
    writers = [8 * h + low for h in hi]
    reader = rng.choice([i for i in range(64) if i not in writers])
    return writers[0], writers[1], reader


def _draw_buffer(rng: SepSeededRng, base: int, n: int) -> int:
    return base + 4 * rng.randrange(BUF_WORDS - n + 1)


def _draw_copy(rng: SepSeededRng, values: Values, target: str, side: str, reg: int, n: int) -> Copy:
    src = _draw_buffer(rng, BUF_A, n)
    dst = _draw_buffer(rng, BUF_B, n)
    if target == "sram":
        return Copy(n, src, dst, True, True, tuple(values.words(n)), tuple(values.words(n)))
    if side == "dst":
        return Copy(n, src, reg, True, False, tuple(values.words(n)), (values.word(),))
    return Copy(n, reg, dst, False, True, (values.word(),) * n, tuple(values.words(n)))


def draw_plan(seed: int, sba: bool) -> Plan:
    """Every draw that does not depend on the time at which an access ends."""
    rng = SepSeededRng(seed)
    values = Values(SepSeededRng(rng.getrandbits(64)))
    regs = {}
    for target, pool in REG_POOLS.items():
        a = list(pool)
        rng.shuffle(a)
        regs[target] = RegOwners(tuple(a[0:4]), tuple(a[4:8]), a[8], a[9], a[10])
    lanes = [
        Unit(
            "lane",
            tuple(
                LSU_LANES + LANE_BYTES * k + 8 * i for i in rng.sample(range(LANE_BYTES // 8), 4)
            ),
        )
        for k in range(4)
    ]
    slots = [
        Unit("slot", (SMN_PAGES + PAGE * k + SLOT_BYTES * i,))
        for k in range(4)
        for i in rng.sample(range(PAGE // SLOT_BYTES), 2)
    ]
    dbg_sram = [DBG_PAGE + 8 * i + 4 * rng.getrandbits(1) for i in rng.sample(range(PAGE // 8), 2)]

    if sba:
        order = [(t, rng.choice(SIDES)) for t in TARGETS]
    else:
        order = [(t, s) for t in TARGETS for s in SIDES]
    rng.shuffle(order)
    rounds = []
    for k, (target, side) in enumerate(order, start=1):
        n = SBA_COPY_WORDS if sba else rng.randrange(COPY_WORDS[0], COPY_WORDS[1] + 1)
        reg = 0 if target == "sram" else regs[target].dma
        copy = _draw_copy(rng, values, target, side, reg, n)
        extra: dict[str, Any] = {}
        if sba:
            wr, rd = dbg_sram if target == "sram" else (regs[target].dbg_wr, regs[target].dbg_rd)
            extra = {
                "dbg_wr": (wr, values.word(), values.word()),
                "dbg_rd": (rd, values.word()),
            }
        rounds.append(Round(k, target, side, copy, _draw_lsu_ids(rng), _draw_smn_ids(rng), **extra))

    shared = []
    if not sba:
        pairs = list(PAIRS)
        rng.shuffle(pairs)
        for pair in pairs:
            word = SHARED_PAGE + LANE_BYTES * PAIRS.index(pair) + 8 * rng.randrange(LANE_BYTES // 8)
            masters = {"lsu_si": (LSU, SMN), "lsu_dma": (LSU, "dma"), "si_dma": (SMN, "dma")}[pair]
            first = 4 * rng.getrandbits(1)
            halves = {masters[0]: first, masters[1]: 4 - first}
            copy = None
            if "dma" in halves:
                n = SHARED_COPY_WORDS
                src = _draw_buffer(rng, BUF_A, n)
                dst = word + halves["dma"]
                copy = Copy(n, src, dst, True, False, tuple(values.words(n)))
            lsu, smn = _draw_lsu_ids(rng), _draw_smn_ids(rng)
            ids = {LSU: (lsu[0], lsu[2]), SMN: (smn[0], smn[2])}
            pre = {m: values.word() for m in halves}
            shared.append(SharedLeg(pair, word, halves, copy, pre, ids))

    slot = rng.choice(slots).words[0]
    dbg_final = {t: rng.choice(regs[t].smn) for t in REG_POOLS}
    dbg_final["sram"] = rng.choice(slots).words[0] + 4 * rng.randrange(SLOT_BYTES // 4)
    return Plan(
        seed=seed,
        sba=sba,
        values=values,
        regs=regs,
        lsu_lanes=lanes,
        smn_slots=slots,
        rounds=rounds,
        shared=shared,
        final_block=slot + 64 * rng.getrandbits(1),
        final_copy_dst=_draw_buffer(rng, BUF_B, 16),
        final_fill=tuple(values.words(16)),
        final_ids={LSU: rng.randrange(1, 4), SMN: rng.randrange(64)},
        dbg_final=dbg_final,
        worker_seeds={
            (r.index, bus, w): rng.getrandbits(64)
            for r in rounds
            for bus in BUSES
            for w in range(4)
        },
    )


def draw_shape(unit: Unit, long_burst: bool, rng: SepSeededRng) -> tuple[int, int, int]:
    """(address, bytes per beat, beats) of one access to ``unit``."""
    addr = rng.choice(unit.words)
    if unit.kind == "reg":
        return addr, 4, 1
    if unit.kind == "lane":
        return (addr, 8, 1) if rng.getrandbits(1) else (addr + 4 * rng.getrandbits(1), 4, 1)
    return addr, 8, rng.choice(LONG_BEATS if long_burst else BURST_BEATS)


def draw_tck(rng: SepSeededRng, clk_ps: int) -> tuple[int, int]:
    """(TCK period, start phase) in ps."""
    lo = TCK_MIN_CLKS * clk_ps // TCK_STEP_PS + 1
    hi = (TCK_MAX_CLKS * clk_ps - 1) // TCK_STEP_PS + 1
    period = TCK_STEP_PS * rng.randrange(lo, hi)
    while period % clk_ps == 0:
        period = TCK_STEP_PS * rng.randrange(lo, hi)
    return period, rng.randrange(period)


def read_spans(addrs: Iterable[int]) -> list[tuple[int, int, int]]:
    """(address, bytes per beat, beats) that cover the 4-byte words ``addrs`` exactly.

    A register word is one 4-byte access. In SRAM a whole 8-byte word is one
    beat, and beats that follow each other join one INCR burst inside a
    128-byte block, except on the shared page, whose filter entry admits no
    burst.
    """
    left = sorted(set(addrs))
    have = set(left)
    out: list[tuple[int, int, int]] = []
    done: set[int] = set()
    for a in left:
        if a in done:
            continue
        if not at_target("sram", a) or a % 8 or a + 4 not in have:
            out.append((a, 4, 1))
            done.add(a)
            continue
        beats = 1
        while (
            not SHARED_PAGE <= a < SHARED_PAGE + PAGE
            and (a + 8 * beats) % SLOT_BYTES
            and {a + 8 * beats, a + 8 * beats + 4} <= have
        ):
            beats += 1
        out.append((a, 8, beats))
        done.update(range(a, a + 8 * beats, 4))
    return out


# ------------------------------------------------------------- pure grading
@dataclass(eq=False)
class Req:
    """One request as the bench issued it, and what the grader found for it on the pins."""

    bus: str
    wr: bool
    id: int
    addr: int
    size: int  # bytes per beat
    beats: int
    data: bytes = b""  # write payload
    exp: bytes = b""  # expected read data
    chk: str = "MM-DATA"
    # (rule, first byte, end byte) of the graded parts of ``exp``.
    parts: tuple[tuple[str, int, int], ...] = ()
    vld: int | None = None  # first VALID clock
    ax: int | None = None  # address handshake clock
    end: int | None = None  # clock of the B or of the last R handshake
    got: bytes | None = None  # read data; None when a beat holds X or Z
    short: bool = False  # wrong beat count (R2), so the data is not graded again

    @property
    def nbytes(self) -> int:
        return self.size * self.beats

    def win(self) -> tuple[int, int] | None:
        return None if self.vld is None or self.end is None else (self.vld, self.end)


@dataclass
class BusRec:
    """Pin records of one bus in one leg, with the field order of ``PinWatch``."""

    aw: list[tuple] = field(default_factory=list)
    b: list[tuple] = field(default_factory=list)
    ar: list[tuple] = field(default_factory=list)
    r: list[tuple] = field(default_factory=list)
    aw_stalls: list[tuple] = field(default_factory=list)
    ar_stalls: list[tuple] = field(default_factory=list)
    xz: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Fail:
    chk: str
    fields: dict[str, Any]


def _hex(data: bytes | None) -> str:
    return "none" if data is None else "0x" + data[::-1].hex()


def _req_fail(chk: str, rule: str, q: Req, **more: Any) -> Fail:
    op = "write" if q.wr else "read"
    return Fail(
        chk, {"rule": rule, "bus": q.bus, "op": op, "addr": f"0x{q.addr:08x}", "id": q.id, **more}
    )


def _xz_fails(bus: str, notes: Iterable[str]) -> list[Fail]:
    """Rule XZ: one Fail per X or Z record of a watch."""
    return [
        Fail("MM-RESP", {"rule": "XZ", "bus": bus, "addr": "none", "id": "none", "why": x})
        for x in notes
    ]


def _first_valid(stall_clks: set[int], hs: int) -> int:
    t = hs
    while t - 1 in stall_clks:
        t -= 1
    return t


def _match_ax(bus: str, reqs: list[Req], recs: list[tuple], stalls: list[tuple], fails: list[Fail]):
    """Bind each address handshake to its issued request; return the requests in handshake order."""
    left = list(reqs)
    stall_clks = {s[0] for s in stalls}
    out = []
    for clk, axid, addr in recs:
        q = next((x for x in left if x.id == axid and x.addr == addr), None)
        if q is None:
            where = "none" if addr is None else f"0x{addr:08x}"
            fields = {"rule": "R1", "bus": bus, "addr": where, "id": axid, "clk": clk}
            fails.append(Fail("MM-RESP", {**fields, "why": "handshake_with_no_issued_request"}))
            continue
        left.remove(q)
        q.ax, q.vld = clk, _first_valid(stall_clks, clk)
        out.append(q)
    fails += [_req_fail("MM-RESP", "R1", q, why="no_pin_record") for q in left]
    return out


def _queues(reqs: Iterable[Req]) -> dict[int, deque]:
    q: dict[int, deque] = {}
    for x in reqs:
        q.setdefault(x.id, deque()).append(x)
    return q


def _grade_b(bus: str, order: list[Req], recs: list[tuple], fails: list[Fail]) -> None:
    open_q = _queues(order)
    for clk, bid, resp in recs:
        fifo = open_q.get(bid)
        if not fifo or fifo[0].ax > clk:
            fields = {
                "rule": "R5",
                "bus": bus,
                "op": "write",
                "addr": "none",
                "id": bid,
                "clk": clk,
            }
            fails.append(Fail("MM-RESP", {**fields, "why": "B_id_has_no_open_request"}))
            continue
        q = fifo.popleft()
        q.end = clk
        if resp != 0:
            fails.append(_req_fail("MM-RESP", "R4", q, bresp=resp, exp="OKAY"))
    for fifo in open_q.values():
        fails += [_req_fail("MM-RESP", "R1", q, why="no_B") for q in fifo]


def _beat_bytes(q: Req, beat: int, data: int | None) -> bytes | None:
    if data is None:
        return None
    lane = (q.addr + beat * q.size) % 8
    return data.to_bytes(8, "little")[lane : lane + q.size]


def _grade_r(bus: str, order: list[Req], recs: list[tuple], fails: list[Fail]) -> None:
    """R beats of each ID against the FIFO of its requests, in address-handshake order.

    A burst ends at its RLAST or at the issued number of beats, whichever is
    first, so one wrong burst does not shift the requests after it.
    """
    open_q = _queues(order)
    beats: dict[int, list[tuple]] = {}
    for rec in recs:
        clk, rid = rec[0], rec[1]
        fifo = open_q.get(rid)
        if not fifo or fifo[0].ax > clk:
            fields = {"rule": "R5", "bus": bus, "op": "read", "addr": "none", "id": rid, "clk": clk}
            fails.append(Fail("MM-RESP", {**fields, "why": "R_id_has_no_open_request"}))
            continue
        q = fifo[0]
        cur = beats.setdefault(rid, [])
        cur.append(rec)
        if rec[4] != 1 and len(cur) < q.beats:
            continue
        fifo.popleft()
        beats[rid] = []
        _grade_burst(q, cur, fails)
    for rid, fifo in open_q.items():
        for q in fifo:
            n = len(beats.pop(rid, []))
            fails.append(_req_fail("MM-RESP", "R2", q, beats=n, exp=q.beats, why="no_last_beat"))


def _grade_burst(q: Req, cur: list[tuple], fails: list[Fail]) -> None:
    q.end = cur[-1][0]
    bad = [x[2] for x in cur if x[2] != 0]
    if bad:
        fails.append(_req_fail("MM-RESP", "R4", q, rresp=bad[0], exp="OKAY", beats=len(bad)))
    if len(cur) != q.beats:
        fails.append(_req_fail("MM-RESP", "R2", q, beats=len(cur), exp=q.beats))
        q.short = True
        return
    if cur[-1][4] != 1:
        fails.append(_req_fail("MM-RESP", "R3", q, rlast=cur[-1][4], exp=1, beat=q.beats - 1))
    data = [_beat_bytes(q, i, x[3]) for i, x in enumerate(cur)]
    if None not in data:
        q.got = b"".join(data)


def _grade_data(reads: list[Req], fails: list[Fail]) -> int:
    """Compare the read data; returns the number of graded reads."""
    graded = 0
    by_id: dict[int, list[Req]] = {}
    for q in reads:
        by_id.setdefault(q.id, []).append(q)
    for q in reads:
        if q.end is None or q.short or not q.parts:
            continue
        graded += 1
        for rule, lo, hi in q.parts:
            exp = q.exp[lo:hi]
            got = None if q.got is None else q.got[lo:hi]
            if got != exp:
                fails.append(_req_fail(q.chk, rule, q, clk=q.end, exp=_hex(exp), got=_hex(got)))
        if q.got is None or q.got == q.exp:
            continue
        # Data that belongs to another request of the same ID is an order error.
        other = next(
            (x for x in by_id[q.id] if x is not q and x.exp == q.got and x.exp != q.exp), None
        )
        if other is not None:
            fails.append(
                _req_fail("MM-RESP", "R6", q, clk=q.end, why=f"data_of_0x{other.addr:08x}")
            )
    return graded


@dataclass
class BusGrade:
    fails: list[Fail]
    writes: int
    reads: int
    r_beats: int
    data_reads: dict[str, int]  # check name -> graded reads


def grade_bus(bus: str, reqs: list[Req], rec: BusRec) -> BusGrade:
    """Rules R1 to R6 and the read data of one bus in one leg.

    Fills ``vld``, ``ax``, ``end`` and ``got`` of every request.
    """
    fails = _xz_fails(bus, rec.xz)
    for q in reqs:
        q.vld = q.ax = q.end = q.got = None
        q.short = False
    writes = _match_ax(bus, [q for q in reqs if q.wr], rec.aw, rec.aw_stalls, fails)
    reads = _match_ax(bus, [q for q in reqs if not q.wr], rec.ar, rec.ar_stalls, fails)
    _grade_b(bus, writes, rec.b, fails)
    _grade_r(bus, reads, rec.r, fails)
    n: dict[str, int] = {}
    for chk in {q.chk for q in reads}:
        n[chk] = _grade_data([q for q in reads if q.chk == chk], fails)
    return BusGrade(fails, len(writes), len(reads), len(rec.r), n)


@dataclass
class DmaRec:
    """Records of the DMA master in one copy; clocks are those of ``MmSampler``."""

    ar: list[tuple[int, int, int]] = field(default_factory=list)  # clock, address, AxLEN
    aw: list[tuple[int, int, int]] = field(default_factory=list)
    b: list[int] = field(default_factory=list)
    w: list[tuple[int | None, ...]] = field(default_factory=list)  # byte lanes
    r: list[tuple[int, int]] = field(default_factory=list)  # clock, RLAST
    ar_vld: list[int] = field(default_factory=list)  # first VALID clocks
    aw_vld: list[int] = field(default_factory=list)

    def reads(self) -> list[tuple[int, int]]:
        return [(v, r[0]) for v, r in zip(self.ar_vld, self.r)]

    def writes(self) -> list[tuple[int, int]]:
        return list(zip(self.aw_vld, self.b))


def grade_dma_beats(copy: Copy, rec: DmaRec) -> list[Fail]:
    """Rules R8 and R9, and the write beats of a copy to a fixed address (M4)."""
    fails = []

    def fail(chk: str, rule: str, addr: int, **more: Any) -> None:
        fails.append(
            Fail(chk, {"rule": rule, "bus": "dma", "addr": f"0x{addr:08x}", "id": "none", **more})
        )

    counts = {
        "AR": len(rec.ar),
        "R": len(rec.r),
        "RLAST": sum(1 for x in rec.r if x[1] == 1),
        "AW": len(rec.aw),
        "W": len(rec.w),
        "B": len(rec.b),
    }
    for ch, n in counts.items():
        if n != copy.n:
            fail(
                "MM-RESP",
                "R8",
                copy.dst if ch in ("AW", "W", "B") else copy.src,
                ch=ch,
                n=n,
                exp=copy.n,
            )
    for ch, recs, addr_of in (("AR", rec.ar, copy.src_addr), ("AW", rec.aw, copy.dst_addr)):
        for i, (clk, addr, axlen) in enumerate(recs[: copy.n]):
            if axlen != 0:
                fail("MM-RESP", "R8", addr_of(i), ch=ch, beat=i, axlen=axlen, exp=0)
            if addr != addr_of(i):
                got = "none" if addr is None else f"0x{addr:08x}"
                fail("MM-RESP", "R9", addr_of(i), ch=ch, beat=i, clk=clk, got=got)
    if not copy.dst_inc:
        for i, lanes in enumerate(rec.w[: copy.n]):
            at = copy.dst_addr(i) % 8
            got = lanes[at : at + 4]
            exp = copy.words[i].to_bytes(4, "little")
            if tuple(exp) != tuple(got):
                show = "xz" if None in got else _hex(bytes(got))
                fail("MM-DMA", "M4", copy.dst_addr(i), beat=i, exp=_hex(exp), got=show)
    return fails


def grade_words(chk: str, rule: str, base: int, got: Sequence[int], exp: Sequence[int]):
    """One Fail per 32-bit word that differs, for a bulk read by the LSU."""
    return [
        Fail(
            chk,
            {
                "rule": rule,
                "bus": LSU,
                "addr": f"0x{base + 4 * i:08x}",
                "id": 0,
                "exp": f"0x{e:08x}",
                "got": f"0x{g:08x}",
            },
        )
        for i, (g, e) in enumerate(zip(got, exp, strict=True))
        if g != e
    ]


def grade_copy_reads(
    chk: str, rule: str, reads: list[Req], off: int, copy: Copy, pre: int, rec: DmaRec
) -> list[Fail]:
    """Rules S3 and M6: a read of the fixed destination gives staged word k with lo <= k <= hi.

    ``off`` is the byte offset of the destination in the read data, ``pre`` its
    value before the copy.

    lo is the last DMA write with its B before the first VALID clock of the
    read, hi the last one with its first VALID clock at or before the R
    handshake. A read that ended before the first VALID clock of this read
    raises lo to its own word (IHI 0022E A6.4). The value before the copy is
    word -1.
    """
    fails = []
    index = {w: i for i, w in enumerate(copy.words)}
    index[pre] = -1
    ended: list[tuple[int, int]] = []  # (end clock, word) of the reads that passed
    done = [q for q in reads if q.vld is not None and q.end is not None]
    for q in sorted(done, key=lambda q: q.vld):
        lo = sum(1 for c in rec.b if c < q.vld) - 1
        lo = max([lo, *(word for end, word in ended if end < q.vld)])
        hi = sum(1 for c in rec.aw_vld if c <= q.end) - 1
        got = None if q.got is None else int.from_bytes(q.got[off : off + 4], "little")
        k = index.get(got)
        if k is not None and lo <= k <= hi:
            ended.append((q.end, k))
            continue
        show = "none" if got is None else f"0x{got:08x}"
        fails.append(_req_fail(chk, rule, q, clk=q.end, got=show, index=k, lo=lo, hi=hi))
    return fails


# ------------------------------------------------------------------ overlap
Win = tuple[int, int]


def cover(wins: Iterable[Win | None], depth: int = 1) -> list[Win]:
    """Clock intervals, ends included, in which at least ``depth`` windows are open."""
    edges: dict[int, int] = {}
    for w in wins:
        if w is not None:
            edges[w[0]] = edges.get(w[0], 0) + 1
            edges[w[1] + 1] = edges.get(w[1] + 1, 0) - 1
    out, level, start = [], 0, 0
    for clk in sorted(edges):
        was = level
        level += edges[clk]
        if was < depth <= level:
            start = clk
        elif level < depth <= was:
            out.append((start, clk - 1))
    return out


def both(a: Sequence[Win], b: Sequence[Win]) -> list[Win]:
    """The clocks that two interval lists share."""
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if lo <= hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def clocks(iv: Iterable[Win]) -> int:
    return sum(b - a + 1 for a, b in iv)


def req_wins(reqs: Iterable[Req], target: str, wr: bool | None = None) -> list[Win | None]:
    """Windows of the traffic requests at ``target``; AXI ID 0 of the LSU is bench access."""
    return [
        q.win()
        for q in reqs
        if (wr is None or q.wr == wr)
        and at_target(target, q.addr)
        and not (q.bus == LSU and q.id == 0)
    ]


def dma_wins(rnd: Round, rec: DmaRec) -> list[Win]:
    """The DMA windows at the target: AR to R when it is the source, AW to B else."""
    return rec.reads() if rnd.side == "src" else rec.writes()


def round_overlap(rnd: Round, reqs: dict[str, list[Req]], rec: DmaRec) -> dict[str, int]:
    """Clocks of each reach term of a round (rules 1 and 2), and the reads of rules R6 and M6."""
    dma = cover(dma_wins(rnd, rec))
    lsu_dma = both(cover(req_wins(reqs[LSU], rnd.target)), dma)
    out = {
        "lsu_smn_wr_dma": clocks(both(lsu_dma, cover(req_wins(reqs[SMN], rnd.target, True)))),
        "lsu_smn_rd_dma": clocks(both(lsu_dma, cover(req_wins(reqs[SMN], rnd.target, False)))),
    }
    for who, bus, axid in (("lsu", LSU, rnd.lsu_ids[2]), ("smn", SMN, rnd.smn_ids[2])):
        reads = [q for q in reqs[bus] if q.id == axid]
        out[f"{who}_same_id_rd"] = clocks(cover(req_wins(reads, rnd.target, False), depth=2))
        out[f"{who}_order_pairs"] = order_pairs(q for q in reads if q.chk == "MM-DATA")
        if not rnd.copy.dst_inc:
            out[f"{who}_reads_in_copy"] = reads_in_copy(dst_reads(reqs[bus]), rec)
    return out


def debug_overlap(
    rnd: Round, reqs: dict[str, list[Req]], win: Win | None, busy: Sequence[Win]
) -> int:
    """Clocks of a debug access with an LSU and an SMN request open at the target (rule 3).

    0 when the access is not wholly inside one BUSY interval.
    """
    if win is None or not any(a <= win[0] and win[1] <= b for a, b in busy):
        return 0
    ext = both(cover(req_wins(reqs[LSU], rnd.target)), cover(req_wins(reqs[SMN], rnd.target)))
    return clocks(both(ext, [win]))


def pair_overlap(a: Iterable[Win | None], b: Iterable[Win | None]) -> int:
    """Clocks with a write of each master of a pair open at the shared word (rule 4)."""
    return clocks(both(cover(a), cover(b)))


def dst_reads(reqs: Iterable[Req]) -> list[Req]:
    """The reads of the destination register of a round during its traffic (rule M6)."""
    return [q for q in reqs if not q.wr and q.chk == "MM-DMA"]


def reads_in_copy(reads: Iterable[Req], rec: DmaRec) -> int:
    """Reads after the first B and before the last write request of a copy.

    Neither the value before the copy nor its last word is legal for them (rules S3 and M6).
    """
    if not rec.b or not rec.aw_vld:
        return 0
    return sum(1 for q in reads if q.win() and rec.b[0] < q.vld and q.end < rec.aw_vld[-1])


def longest_gap(wins: Iterable[Win | None], span: Win) -> int:
    """Longest run of clocks inside ``span`` with no window open."""
    gap, at = 0, span[0]
    for lo, hi in both(cover(wins), [span]):
        gap = max(gap, lo - at)
        at = hi + 1
    return max(gap, span[1] - at + 1)


def order_pairs(reqs: Iterable[Req]) -> int:
    """Same-ID reads issued while the read before was open, with other data expected (rule R6).

    The SRAM returns a whole 8-byte word for each beat, so two reads of equal
    length at one word return the same beats, and the pair does not count.
    """
    last: dict[int, Req] = {}
    pairs = 0
    for q in sorted((q for q in reqs if not q.wr and q.win()), key=lambda q: q.vld or 0):
        prev = last.get(q.id)
        if prev is not None and q.vld <= prev.end and q.exp != prev.exp:
            same_beats = (
                at_target("sram", q.addr)
                and q.beats == prev.beats
                and q.addr // 8 == prev.addr // 8
            )
            pairs += not same_beats
        last[q.id] = q
    return pairs


# ------------------------------------------------------------------ sampler
class MmSampler:
    """First VALID clocks, DMA R handshakes, the BUSY level and the debug-bus windows.

    ``clk`` counts rising edges of ``clk_i``; each is sampled in the read-only
    phase. X or Z on a sampled control goes to ``xz``, and the leaf fails on it.
    """

    def __init__(self, dbg: bool) -> None:
        self.dbg = dbg
        self.clk = 0
        self.vld: dict[str, list[int]] = {"ar": [], "aw": [], "dbg_ar": [], "dbg_aw": []}
        self.dma_r: list[tuple[int, int]] = []
        self.dbg_end: dict[str, list[int]] = {"dbg_ar": [], "dbg_aw": []}
        self.busy_rise: list[int] = []
        self.busy_fall: list[int] = []
        self.xz: list[str] = []
        self._held = dict.fromkeys(self.vld, False)
        self._busy = 0
        self._task: Any = None

    def start(self) -> "MmSampler":
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    def _bits(self, name: str, sig: Any) -> int:
        """The value of a control signal; X and Z are recorded and read as 0."""
        text = str(sig.value)
        if any(c not in "01" for c in text):
            self.xz.append(f"signal={name} value={text} clk={self.clk}")
            return 0
        return int(text, 2)

    def _ax(self, ch: str, valid: int, ready: int) -> None:
        if valid and not self._held[ch]:
            self.vld[ch].append(self.clk)
        self._held[ch] = bool(valid and not ready)

    def busy_spans(self) -> list[Win]:
        """BUSY intervals, ends included; a running copy ends at the present clock."""
        falls = [f - 1 for f in self.busy_fall]
        return list(zip(self.busy_rise, falls + [self.clk] * (len(self.busy_rise) - len(falls))))

    async def _run(self) -> None:
        dut = cocotb.top
        req = dut.dma_axi_req_probe_o
        n = len(req)
        names = ("ar_valid", "ar_ready", "aw_valid", "aw_ready")
        at = [n - 1 - _REQ_BITS[f][0] for f in names]
        dbg = {}
        if self.dbg:
            for f in "awvalid awready arvalid arready bvalid bready rvalid rready rlast".split():
                dbg[f] = getattr(dut, f"pr_dbg_sb_{f}_o")
        while True:
            await RisingEdge(dut.clk_i)
            await ReadOnly()
            self.clk += 1
            text = str(req.value)
            v = []
            for f, i in zip(names, at):
                if text[i] not in "01":
                    self.xz.append(f"signal=dma_axi_req_probe_o.{f} value={text[i]} clk={self.clk}")
                v.append(text[i] == "1")
            self._ax("ar", v[0], v[1])
            self._ax("aw", v[2], v[3])
            r_hs = str(dut.dma_resp_r_hs_o.value)
            if any(c not in "01" for c in r_hs[1:]) or (r_hs[1:] == "11" and r_hs[0] not in "01"):
                self.xz.append(f"signal=dma_resp_r_hs_o value={r_hs} clk={self.clk}")
            elif r_hs[1:] == "11":
                self.dma_r.append((self.clk, int(r_hs[0])))
            busy = self._bits("dma_busy_probe_o", dut.dma_busy_probe_o)
            if busy != self._busy:
                (self.busy_rise if busy else self.busy_fall).append(self.clk)
                self._busy = busy
            if dbg:
                d = {f: self._bits(f"pr_dbg_sb_{f}_o", dbg[f]) for f in list(dbg)[:8]}
                self._ax("dbg_ar", d["arvalid"], d["arready"])
                self._ax("dbg_aw", d["awvalid"], d["awready"])
                if d["bvalid"] and d["bready"]:
                    self.dbg_end["dbg_aw"].append(self.clk)
                if d["rvalid"] and d["rready"] and self._bits("pr_dbg_sb_rlast_o", dbg["rlast"]):
                    self.dbg_end["dbg_ar"].append(self.clk)


# ------------------------------------------------------------------- runner
class GuardExpired(AssertionError):
    """A bounded access, copy or debug access did not end inside its bound."""


@dataclass
class Leg:
    """Requests issued since ``marks`` was taken."""

    name: str
    marks: dict[str, tuple[int, ...]]
    reqs: dict[str, list[Req]] = field(default_factory=lambda: {LSU: [], SMN: []})


@dataclass
class DmaMark:
    tap: Any
    wdata: int
    r: int
    ar: int
    aw: int


_REC_LISTS = ("aw", "b", "ar", "r", "aw_stalls", "ar_stalls", "xz")


class AllMasterTraffic:
    """Runs a ``Plan`` on the DUT and grades it through the leaf's ``SepChkLog``."""

    def __init__(self, test: Any, chk: Any, plan: Plan) -> None:
        self.t = test
        self.chk = chk
        self.plan = plan
        self.log = test.logger
        self.clk_i = cocotb.top.clk_i
        self.clk_ns = test.cfg.sys_clk_period_ns
        self.axi = {
            LSU: test.env.axi_agent.driver.axi,
            SMN: test.env.ext_axi_agent.driver.axi,
        }
        self.ops = SepDmaOps(test)
        self.mem = SepMemWords(test)
        self.filters = SepFilterBank(test, "in")
        self.model = SepSramByteModel()
        self.pools = {
            (bus, target): UnitPool(plan.units(bus, target)) for bus in BUSES for target in TARGETS
        }
        self.rng = SepSeededRng(plan.seed ^ 0x4D4D_5452)
        self.pins: dict[str, PinWatch] = {}
        self.leg: Leg | None = None
        self.open: dict[int, tuple[int, str]] = {}  # key -> (start clock, description)
        self.worst: dict[str, int] = {}
        self.uses: dict[str, int] = {}
        self._key = 0
        self.failed: list[str] = []
        self.dmi: SepJtagDmi | None = None

    # ---- log -----------------------------------------------------------
    def grade(self, name: str, ok: bool, **fields: Any) -> bool:
        if not ok:
            self.failed.append(f"CHK-{name} " + " ".join(f"{k}={v}" for k, v in fields.items()))
        return self.chk.ok(name, ok, **fields)

    def ctrl(self, name: str, ok: bool, **fields: Any) -> bool:
        if not ok:
            self.failed.append(
                f"CTRL-MISSING {name} " + " ".join(f"{k}={v}" for k, v in fields.items())
            )
        return self.chk.ctrl(name, ok, **fields)

    def report(
        self, name: str, leg: str, fails: Sequence[Fail], graded: int, **fields: Any
    ) -> bool:
        """One PASS line, or one FAIL line per finding up to ``FAIL_LINES``."""
        mine = [f for f in fails if f.chk == name]
        for i, f in enumerate(mine[:FAIL_LINES]):
            more = {"findings": len(mine)} if i == 0 else {}
            self.grade(name, False, round=leg, **f.fields, **more)
        if mine:
            return False
        return self.grade(name, graded > 0, round=leg, graded=graded, **fields)

    # ---- guard ---------------------------------------------------------
    async def guard(self, coro: Any, limit: int, kind: str, what: str) -> Any:
        """Await ``coro`` for at most ``limit`` clocks. Serves accesses, copies and debug accesses.

        An expiry, or a debug access that passes its own busy bound, prints the
        open requests and every earlier failure and ends the leaf.
        """
        self._key += 1
        key, start = self._key, self.tap.clk
        self.open[key] = (start, f"{kind} {what}")
        box: dict[str, Any] = {}

        async def _boxed() -> None:
            try:
                box["value"] = await coro
            except Exception as exc:  # noqa: BLE001 - raised again below
                box["error"] = exc

        try:
            await with_timeout(_boxed(), int(limit * self.clk_ns), "ns")
        except SimTimeoutError:
            self._expire(key, f"limit={limit}")
        error = box.get("error")
        if isinstance(error, DmiError):
            self._expire(key, f"reason={error}")
        if error is not None:
            raise error
        del self.open[key]
        self.uses[kind] = self.uses.get(kind, 0) + 1
        self.worst[kind] = max(self.worst.get(kind, 0), self.tap.clk - start)
        return box["value"]

    def _expire(self, key: int, why: str) -> None:
        start, what = self.open[key]
        others = [f"{w} age={self.tap.clk - s}" for k, (s, w) in self.open.items() if k != key]
        line = (
            f"GUARD-MM-LIVE FAIL: seed={self.plan.seed} {what} age={self.tap.clk - start} {why} "
            f"open=[{'; '.join(others)}]"
        )
        self.log.error(line)
        for earlier in self.failed:
            self.log.error("GUARD-MM-LIVE earlier failure: %s", earlier)
        raise GuardExpired(f"{line} earlier_failures={len(self.failed)}")

    # ---- records -------------------------------------------------------
    def _check_clocks(self) -> None:
        clks = {
            "sampler": self.tap.clk,
            "dma_tap": self.dma_tap.clk,
            **{b: p.cycles for b, p in self.pins.items()},
        }
        if len(set(clks.values())) != 1:
            raise AssertionError(f"the taps do not share one clock count: {clks}")

    def begin(self, name: str) -> Leg:
        marks = {b: tuple(len(getattr(p, x)) for x in _REC_LISTS) for b, p in self.pins.items()}
        self.leg = Leg(name, marks)
        return self.leg

    def records(self, leg: Leg, bus: str) -> BusRec:
        """The pin records of ``bus`` since the leg began."""
        pins, marks = self.pins[bus], leg.marks[bus]
        return BusRec(**{x: list(getattr(pins, x)[m:]) for x, m in zip(_REC_LISTS, marks)})

    def dma_mark(self) -> DmaMark:
        return DmaMark(
            self.dma_tap.mark(),
            self.wdata.mark(),
            len(self.tap.dma_r),
            len(self.tap.vld["ar"]),
            len(self.tap.vld["aw"]),
        )

    def dma_records(self, mark: DmaMark) -> DmaRec:
        ev = self.dma_tap.since(mark.tap)
        return DmaRec(
            ar=[(x.clk, x.addr, x.len) for x in ev.ar],
            aw=[(x.clk, x.addr, x.len) for x in ev.aw],
            b=[x.clk for x in ev.b],
            w=list(self.wdata.since(mark.wdata)),
            r=self.tap.dma_r[mark.r :],
            ar_vld=self.tap.vld["ar"][mark.ar :],
            aw_vld=self.tap.vld["aw"][mark.aw :],
        )

    # ---- accesses ------------------------------------------------------
    async def access(self, q: Req) -> Req:
        """Issue one request on its bus, wait for its response and retire a write in the model."""
        self.leg.reqs[q.bus].append(q)
        kw = {
            "size": {4: 2, 8: 3}[q.size],
            "id": q.id,
            "check_response": False,
            "allow_timeout": True,
            "timeout_ns": int(2 * ACCESS_CLKS * self.clk_ns),
            "attrs": {"cache": 0},
        }
        if q.bus == LSU:
            kw["prot"] = LSU_PROT
        axi = self.axi[q.bus]
        if q.wr:
            coro = axi.write_bytes_result(q.addr, q.data, **kw)
        else:
            coro = axi.read_bytes_result(q.addr, q.nbytes, **kw)
        op = "write" if q.wr else "read"
        what = f"round={self.leg.name} bus={q.bus} op={op} addr=0x{q.addr:08x} id={q.id}"
        res = await self.guard(coro, ACCESS_CLKS, "access", what)
        if q.wr and res.resp == 0:
            self.model.write(q.addr, q.data)
        return q

    def write_req(self, bus: str, axid: int, addr: int, size: int, beats: int = 1) -> Req:
        data = self.plan.values.data(size * beats)
        return Req(bus, True, axid, addr, size, beats, data=data)

    def read_req(
        self,
        bus: str,
        axid: int,
        addr: int,
        size: int,
        beats: int = 1,
        *,
        chk: str = "MM-DATA",
        rule: str = "D2",
        parts: tuple[tuple[str, int, int], ...] | None = None,
    ) -> Req:
        """A read whose expected data is the model content at the time of the call."""
        n = size * beats
        exp = self.model.span(addr, n).to_bytes(n, "little")
        parts = parts if parts is not None else ((rule, 0, n),)
        return Req(bus, False, axid, addr, size, beats, exp=exp, chk=chk, parts=parts)

    async def fill(self, addr: int, words: Sequence[int]) -> None:
        """Bench write of the LSU on AXI ID 0, outside the graded traffic."""
        await self.mem.fill(addr, words)
        self.model.write(addr, words_to_bytes(words))

    # ---- setup ---------------------------------------------------------
    async def setup(self) -> None:
        self.t.suppress_host_axi_transaction_info()
        backend = self.axi[SMN].driver.backend
        for part in (backend.read_if, backend.write_if):
            part.log.setLevel("WARNING")
        await RisingEdge(self.clk_i)
        self.tap = MmSampler(self.plan.sba).start()
        self.pins = {bus: PinWatch(bus).start() for bus in BUSES}
        self.dma_tap = SepDmaTap().start()
        self.wdata = SepDmaWdataSampler().start()
        await ClockCycles(self.clk_i, 2)
        self._check_clocks()
        regwen = await self.ops.rd(_KMAC.addr("CFG_REGWEN"))
        enabled = bool(regwen & _KMAC.field_mask("CFG_REGWEN", "en"))
        self.ctrl("MM-REGWEN", enabled, kmac_cfg_regwen=f"0x{regwen:08x}")
        await self._open_filter()
        await self.ops.program_range(BUF_A, BUF_B + 4 * BUF_WORDS - 1)
        ot_asid = dma_asid_codes()["OT_ADDR"]
        await self.ops.set_asid(ot_asid, ot_asid)
        want = {
            "ENABLED_MEMORY_RANGE_BASE": (RANGE_BASE, BUF_A),
            "ENABLED_MEMORY_RANGE_LIMIT": (RANGE_LIMIT, BUF_B + 4 * BUF_WORDS - 1),
            "RANGE_VALID": (RANGE_VALID, 1),
            "ADDR_SPACE_ID": (ADDR_SPACE_ID, asid_word(ot_asid, ot_asid)),
        }
        await self._read_back("setup", want)
        if self.plan.sba:
            await self._debug_setup()
        await self._first_writes()

    async def _read_back(self, leg: str, want: dict[str, tuple[int, int]]) -> None:
        got = {name: await self.ops.rd(addr) for name, (addr, _) in want.items()}
        bad = [f"{n}:0x{got[n]:08x}!=0x{v:08x}" for n, (_, v) in want.items() if got[n] != v]
        self.ctrl("MM-DMACFG", not bad, round=leg, registers=len(want), mismatch=bad)

    async def _open_filter(self) -> None:
        rw = {"enabled": True, "read_allowed": True, "write_allowed": True, "allow_ns": True}
        ro = {**rw, "write_allowed": False}
        self.entries = (
            FilterEntry(start=SMN_PAGES, end=SMN_PAGES + 4 * PAGE - 1, allow_burst=True, **rw),
            FilterEntry(start=SHARED_PAGE, end=SHARED_PAGE + PAGE - 1, **rw),
            FilterEntry(start=PREFIX_ADDRS[0], end=PREFIX_ADDRS[-1] + 3, **rw),
            FilterEntry(start=SCRATCH_ADDRS[0], end=SCRATCH_ADDRS[-1] + 7, **rw),
            FilterEntry(start=LSU_LANES, end=DBG_PAGE + PAGE - 1, allow_burst=True, **ro),
        )
        for idx, e in enumerate(self.entries):
            await self.filters.program(idx, e)
            cfg, start, end = await self.filters.read_entry(idx)
            self.ctrl(
                "MM-FILTER",
                (start, end) == (e.start, e.end),
                entry=idx,
                cfg=f"0x{cfg:08x}",
                start=f"0x{start:08x}",
                end=f"0x{end:08x}",
            )

    async def _first_writes(self) -> None:
        """The first value of every traffic word, written by its owner."""
        leg = self.begin("init")
        for bus in BUSES:
            axid = self.plan.final_ids[bus]
            for target in TARGETS:
                for unit in self.pools[bus, target].units:
                    for addr, n in unit.spans():
                        size = min(n, 8)
                        await self.access(self.write_req(bus, axid, addr, size, n // size))
        for s in self.plan.shared:
            for master, off in s.halves.items():
                if master == "dma":
                    await self.fill(s.word + off, [s.pre[master]])
                    continue
                data = s.pre[master].to_bytes(4, "little")
                wr_id = s.ids[master][0]
                await self.access(Req(master, True, wr_id, s.word + off, 4, 1, data=data))
        # AXI ID 0 of the LSU carries the bench fill of the DMA halves.
        self._grade_leg(leg, ignore_lsu_id0=True)

    # ---- DMA -----------------------------------------------------------
    async def _stage(self, leg: str, c: Copy) -> None:
        """Source, destination fill and registers of one copy, each read back before GO."""
        if c.src_inc:
            await self.fill(c.src, c.words)
        else:
            await self.ops.wr(c.src, c.words[0])
            self.model.write(c.src, c.words[0].to_bytes(4, "little"))
        if c.fill:
            if c.dst_inc:
                await self.fill(c.dst, c.fill)
                got = await self.mem.read(c.dst, c.n)
            else:
                await self.ops.wr(c.dst, c.fill[0])
                self.model.write(c.dst, c.fill[0].to_bytes(4, "little"))
                got = [await self.ops.rd(c.dst)]
            stale = sum(1 for g in got if g in c.words)
            self.ctrl(
                "MM-FILL",
                got == list(c.fill) and not stale,
                round=leg,
                words=len(c.fill),
                words_equal_to_golden=stale,
            )
        await self._program(leg, c)

    async def _program(self, leg: str, c: Copy) -> None:
        written = await self.ops.program_transfer(
            src=c.src,
            dst=c.dst,
            total=4 * c.n,
            chunk=4 * c.n,
            width_enc=dma_width_codes()["FOUR_BYTE"],
            src_inc=c.src_inc,
            src_wrap=not c.src_inc,
            dst_inc=c.dst_inc,
            dst_wrap=not c.dst_inc,
        )
        await self._read_back(leg, {n: (_DMA.addr(n), v) for n, v in written.items()})

    async def _go(self, leg: str) -> None:
        """The GO write; it counts as a request of the leg on ``s_axi`` with AXI ID 0."""
        self.leg.reqs[LSU].append(Req(LSU, True, 0, CONTROL, 4, 1))
        what = f"round={leg} bus={LSU} op=write addr=0x{CONTROL:08x} id=0"
        await self.guard(self.ops.go(), ACCESS_CLKS, "access", what)

    async def _until(self, events: list, n: int) -> None:
        while len(events) <= n:
            await RisingEdge(self.clk_i)

    async def _copy_end(self, leg: str, c: Copy, falls: int) -> None:
        what = f"round={leg} master=dma src=0x{c.src:08x} dst=0x{c.dst:08x} words={c.n}"
        limit = COPY_CLKS_PER_WORD * c.n
        await self.guard(self._until(self.tap.busy_fall, falls), limit, "copy", what)

    async def _close_copy(self, c: Copy) -> list[Fail]:
        """Rules M1 and M2; the model takes the words of a finished copy."""
        fails = []
        st = await self.ops.read_status()
        if (st.done, st.busy, st.error, st.aborted) != (1, 0, 0, 0):
            fails.append(
                self._dma_fail("M1", c, exp="done=1,busy=0,error=0,aborted=0", got=st.fmt())
            )
        await self.ops.wr(STATUS, ST_DONE)
        cleared = await self.ops.read_status()
        if cleared.done != 0:
            fails.append(self._dma_fail("M2", c, exp="done=0_after_W1C", got=cleared.fmt()))
        if c.dst_inc:
            self.model.write(c.dst, words_to_bytes(c.words))
        else:
            self.model.write(c.dst, c.words[-1].to_bytes(4, "little"))
        return fails

    @staticmethod
    def _dma_fail(rule: str, c: Copy, **more: Any) -> Fail:
        return Fail(
            "MM-DMA", {"rule": rule, "bus": "dma", "addr": f"0x{c.dst:08x}", "id": "none", **more}
        )

    # ---- grading of a leg ----------------------------------------------
    def _grade_leg(
        self,
        leg: Leg,
        dma: tuple[Copy, DmaRec] | None = None,
        *,
        ignore_lsu_id0: bool = False,
    ) -> tuple[list[Fail], dict[str, int]]:
        """Grade CHK-MM-RESP and CHK-MM-DATA of a leg.

        Returns every finding, those of the other checks included, and the
        number of graded reads per check.
        """
        self._check_clocks()
        if self.open:
            raise AssertionError(f"{leg.name}: requests still open: {list(self.open.values())}")
        fails: list[Fail] = []
        grades = {}
        for bus in BUSES:
            rec = self.records(leg, bus)
            if ignore_lsu_id0 and bus == LSU:
                for x in _REC_LISTS[:-1]:
                    setattr(rec, x, [y for y in getattr(rec, x) if y[1] != 0])
            grades[bus] = grade_bus(bus, leg.reqs[bus], rec)
            fails += grades[bus].fails
        fails += _xz_fails("dma", self.tap.xz)
        self.tap.xz = []
        count = {
            f"{bus}_{k}": getattr(g, k)
            for bus, g in grades.items()
            for k in ("writes", "reads", "r_beats")
        }
        graded = sum(count.values())
        if dma is not None:
            copy, rec = dma
            fails += grade_dma_beats(copy, rec)
            count["dma_words"] = copy.n
        self.report("MM-RESP", leg.name, fails, graded, **count)
        reads: dict[str, int] = {}
        for g in grades.values():
            for chk, n in g.data_reads.items():
                reads[chk] = reads.get(chk, 0) + n
        if "MM-DATA" in reads:
            per_bus = {b: g.data_reads.get("MM-DATA", 0) for b, g in grades.items()}
            self.report("MM-DATA", leg.name, fails, reads["MM-DATA"], **per_bus)
        return fails, reads

    # ---- rounds --------------------------------------------------------
    async def _worker(
        self, rnd: Round, bus: str, slot: int, stop: list[bool], first: list[int]
    ) -> None:
        """One closed loop: slots 0 and 1 write, slots 2 and 3 read and share one ID.

        When the copy goes to a register, every second access of slot 3 reads
        that register instead of a unit of the pool.
        """
        wr = slot < 2
        ids = rnd.lsu_ids if bus == LSU else rnd.smn_ids
        axid = ids[slot] if wr else ids[2]
        pool = self.pools[bus, rnd.target]
        rng = SepSeededRng(self.plan.worker_seeds[rnd.index, bus, slot])
        rule = {"sram": "D2", "crypto": "D3", "sys_csr": "D4"}[rnd.target]
        extra = 0
        n = 0
        while not (stop[0] and (pool.reached(wr) or extra >= EXTRA_ACCESSES)):
            extra += stop[0]
            if slot == 3 and n % 2 and not rnd.copy.dst_inc:
                q = self.read_req(bus, axid, rnd.copy.dst, 4, chk="MM-DMA", parts=())
                await self.access(q)
                n += 1
                continue
            unit = pool.acquire(wr, rng)
            shape = draw_shape(unit, not wr and n == 0, rng)
            if wr:
                await self.access(self.write_req(bus, axid, *shape))
            else:
                await self.access(self.read_req(bus, axid, *shape, rule=rule))
            pool.release(unit)
            if n == 0:
                first.append(slot)
            n += 1

    async def run_round(self, rnd: Round) -> None:
        before = self.chk.failures
        c = rnd.copy
        await self._stage(rnd.name, c)
        if self.plan.sba:
            await self._stage_debug(rnd)
        pools = [self.pools[bus, rnd.target] for bus in BUSES]
        for pool in pools:
            pool.start_round()
        open_graded_window(FCOV_OWNER, self.log)
        await ClockCycles(self.clk_i, 2)
        leg = self.begin(rnd.name)
        mark = self.dma_mark()
        rises, falls = len(self.tap.busy_rise), len(self.tap.busy_fall)
        stop, first = [False], []
        workers = [
            cocotb.start_soon(self._worker(rnd, bus, slot, stop, first))
            for bus in BUSES
            for slot in range(4)
        ]
        what = f"round={rnd.name} first_response_of_every_worker"
        await self.guard(self._until(first, len(workers) - 1), 2 * ACCESS_CLKS, "start", what)
        await self._go(rnd.name)
        dbg = None
        if self.plan.sba:
            dbg_mark = self._debug_mark()
            dbg = cocotb.start_soon(self._debug_accesses(rnd, rises))
        await self._copy_end(rnd.name, c, falls)
        dbg_out = await dbg if dbg is not None else None
        stop[0] = True
        for w in workers:
            await w
        close_graded_window(self.log)
        rec = self.dma_records(mark)
        busy = (self.tap.busy_rise[rises], self.tap.busy_fall[falls] - 1)
        fails, _ = self._grade_leg(leg, (c, rec))
        reads = [q for bus in BUSES for q in dst_reads(leg.reqs[bus])]
        if not c.dst_inc:
            fails += grade_copy_reads("MM-DMA", "M6", reads, 0, c, c.fill[0], rec)
        fails += await self._close_copy(c)
        self._grade_reach(rnd, pools)
        dbg_wins = self._debug_wins(dbg_mark) if dbg is not None else {}
        self._grade_overlap(rnd, leg, rec, dbg_wins)
        self._log_latency(rnd, leg, rec, busy)
        await self._grade_copy(rnd, fails, len(reads))
        if dbg is not None:
            await self._grade_debug(rnd, dbg_mark, dbg_out)
        if self.chk.failures == before:
            if self.plan.sba:
                await self._label(3, TARGETS.index(rnd.target))
            else:
                for wr in (False, True):
                    await self._label(1, target_dir_index(rnd, wr))

    def _grade_reach(self, rnd: Round, pools: list[UnitPool]) -> None:
        """Every unit of the round was written and read while the traffic ran."""
        counts = {
            f"{bus}_{'wr' if wr else 'rd'}": [u.n[wr] for u in pool.units]
            for bus, pool in zip(BUSES, pools)
            for wr in (True, False)
        }
        self.ctrl("MM-REACH", all(min(v) > 0 for v in counts.values()), round=rnd.name, **counts)

    def _grade_overlap(
        self, rnd: Round, leg: Leg, rec: DmaRec, dbg_wins: dict[str, Win | None]
    ) -> None:
        clks = round_overlap(rnd, leg.reqs, rec)
        for name, win in dbg_wins.items():
            clks[name] = debug_overlap(rnd, leg.reqs, win, self.tap.busy_spans())
        missing = [k for k, v in clks.items() if not v]
        self.ctrl("MM-OVERLAP", not missing, round=rnd.name, missing=missing or "none", **clks)

    def _log_latency(self, rnd: Round, leg: Leg, rec: DmaRec, busy: Win) -> None:
        """INFO-MM-LAT: clocks, not graded. The reach argument needs L and T of at least 2g + 1."""
        t = rnd.target
        streams = {
            "lsu": req_wins(leg.reqs[LSU], t),
            "smn_wr": req_wins(leg.reqs[SMN], t, True),
            "smn_rd": req_wins(leg.reqs[SMN], t, False),
        }
        size = {k: [w[1] - w[0] + 1 for w in v if w is not None] for k, v in streams.items()}
        gaps = {k: longest_gap(v, busy) for k, v in streams.items()}
        side = [b - a + 1 for a, b in dma_wins(rnd, rec)]
        g = max(gaps.values())
        grants = sorted(
            [(q.ax, k) for k, bus in (("L", LSU), ("S", SMN)) for q in leg.reqs[bus] if q.ax]
            + [(x[0], "D") for x in rec.ar + rec.aw]
        )
        self.chk.info(
            "MM-LAT",
            round=rnd.name,
            **{f"{k}_min_max": [min(v, default=0), max(v, default=0)] for k, v in size.items()},
            **{f"{k}_gap": v for k, v in gaps.items()},
            g=g,
            L=min(side, default=0),
            T=min((min(v, default=0) for v in size.values()), default=0),
            need=2 * g + 1,
            clk_per_dma_word=(busy[1] - busy[0] + 1) // rnd.copy.n,
            grants="".join(k for clk, k in grants if clk >= busy[0])[:48],
        )

    async def _grade_copy(self, rnd: Round, fails: list[Fail], reg_reads: int) -> None:
        """CHK-MM-DMA: status, write beats and the destination read back."""
        c = rnd.copy
        if c.dst_inc:
            got = await self.mem.read(c.dst, c.n)
            fails += grade_words("MM-DMA", "M3" if c.src_inc else "M5", c.dst, got, c.words)
        else:
            leg = self.begin(f"{rnd.name}:readback")
            for bus in BUSES:
                axid = self.plan.final_ids[bus]
                await self.access(self.read_req(bus, axid, c.dst, 4, chk="MM-DMA", rule="M4"))
            fails += self._grade_leg(leg)[0]
        mode = f"{'incr' if c.src_inc else 'fixed'}_to_{'incr' if c.dst_inc else 'fixed'}"
        self.report("MM-DMA", rnd.name, fails, c.n, mode=mode, reg_reads=reg_reads)

    async def _label(self, point: int, index: int) -> None:
        """Hold ``multi_master_pass`` two clocks at the value of a passing cell, then 0."""
        self.log.info("FCOV-MULTI-MASTER point=%d index=%d", point, index)
        if not fcov_present():
            return
        label = cocotb.top.u_sep_fcov.multi_master_pass
        label.value = 256 * point + index
        await ClockCycles(self.clk_i, 2)
        label.value = 0
        await ClockCycles(self.clk_i, 2)

    # ---- shared words --------------------------------------------------
    async def run_shared(self, s: SharedLeg) -> None:
        before = self.chk.failures
        if s.copy is None:
            seen = await self._shared_lsu_smn(s)
        else:
            seen = await self._shared_dma(s, s.copy)
        missing = [k for k, v in seen.items() if not v]
        self.ctrl("MM-OVERLAP", not missing, round=s.name, missing=missing or "none", **seen)
        if self.chk.failures == before:
            await self._label(2, PAIRS.index(s.pair))

    def _half_write(self, s: SharedLeg, bus: str) -> Req:
        return self.write_req(bus, s.ids[bus][0], s.word + s.halves[bus], 4)

    def _word_read(self, s: SharedLeg, bus: str, parts: tuple[tuple[str, int, int], ...]) -> Req:
        return self.read_req(bus, s.ids[bus][1], s.word, 8, chk="MM-SHARED-WORD", parts=parts)

    async def _shared_lsu_smn(self, s: SharedLeg) -> dict[str, int]:
        """Both masters write their half in the same clock, then both read the word."""
        leg = self.begin(s.name)
        for _ in range(SHARED_STEPS):
            writes = [self._half_write(s, bus) for bus in BUSES]
            await run_all([self.access(q) for q in writes])
            reads = []
            for bus in BUSES:
                parts = tuple(
                    ("S2" if owner == bus else "S1", off, off + 4)
                    for owner, off in s.halves.items()
                )
                reads.append(self._word_read(s, bus, parts))
            await run_all([self.access(q) for q in reads])
        fails, graded = self._grade_leg(leg)
        self.report(
            "MM-SHARED-WORD",
            leg.name,
            fails,
            graded.get("MM-SHARED-WORD", 0),
            word=f"0x{s.word:08x}",
            steps=SHARED_STEPS,
        )
        wins = {bus: [q.win() for q in leg.reqs[bus] if q.wr] for bus in BUSES}
        return {"clocks": pair_overlap(wins[LSU], wins[SMN])}

    async def _shared_dma(self, s: SharedLeg, c: Copy) -> dict[str, int]:
        """A fixed-destination copy into one half against writes of ``bus`` to the other."""
        bus = next(m for m in s.halves if m != "dma")
        off = s.halves[bus]
        own = ("S2", off, off + 4)
        await self._stage(s.name, c)
        await ClockCycles(self.clk_i, 2)
        leg = self.begin(s.name)
        mark = self.dma_mark()
        falls = len(self.tap.busy_fall)
        await self._go(s.name)
        copy = cocotb.start_soon(self._copy_end(s.name, c, falls))
        what = f"round={s.name} master=dma first_AWVALID"
        await self.guard(
            self._until(self.tap.vld["aw"], mark.aw), COPY_CLKS_PER_WORD * c.n, "start", what
        )
        while len(self.tap.busy_fall) <= falls:
            await self.access(self._half_write(s, bus))
            await self.access(self._word_read(s, bus, (own,)))
        await copy
        # The masters are idle: the word holds the last write of each owner.
        for reader in BUSES:
            rule = "S2" if reader == bus else "S1"
            await self.access(self._word_read(s, reader, ((rule, off, off + 4),)))
        rec = self.dma_records(mark)
        fails, graded = self._grade_leg(leg, (c, rec))
        reads = [q for b in BUSES for q in leg.reqs[b] if not q.wr]
        dma_half = s.halves["dma"]
        fails += grade_copy_reads("MM-SHARED-WORD", "S3", reads, dma_half, c, s.pre["dma"], rec)
        self.report(
            "MM-SHARED-WORD",
            leg.name,
            fails,
            graded.get("MM-SHARED-WORD", 0),
            word=f"0x{s.word:08x}",
            dma_half=dma_half,
        )
        fails += await self._close_copy(c)
        self.report("MM-DMA", s.name, fails, c.n, mode="incr_to_fixed")
        return {
            "clocks": pair_overlap([q.win() for q in leg.reqs[bus] if q.wr], rec.writes()),
            "reads_in_copy": reads_in_copy(reads, rec),
        }

    # ---- final reads ---------------------------------------------------
    async def finish(self) -> None:
        """Rule D5: every written word from both masters, one block over the DMA."""
        p = self.plan
        block = bytes_to_words(self.model.span(p.final_block, 64).to_bytes(64, "little"))
        c = Copy(16, p.final_block, p.final_copy_dst, True, True, tuple(block), p.final_fill)
        await self.fill(c.dst, c.fill)
        await self._program("final", c)
        leg = self.begin("final:dma_block")
        mark = self.dma_mark()
        falls = len(self.tap.busy_fall)
        await self._go(leg.name)
        await self._copy_end(leg.name, c, falls)
        fails, _ = self._grade_leg(leg, (c, self.dma_records(mark)))
        fails += await self._close_copy(c)
        self.report("MM-DMA", leg.name, fails, c.n, mode="incr_to_incr")
        got = await self.mem.read(c.dst, c.n)
        self.report("MM-DATA", leg.name, grade_words("MM-DATA", "D5", c.dst, got, block), c.n)

        leg = self.begin("final:all_words")
        await run_all([self._read_all(bus) for bus in BUSES])
        self._grade_leg(leg)
        if p.sba:
            await self._debug_final()
        for idx in range(len(self.entries)):
            await self.filters.set_enabled(idx, False)
        limits = {
            "access": ACCESS_CLKS,
            "copy": f"{COPY_CLKS_PER_WORD}/word",
            "dbg": DBG_CLKS,
            "start": f"{2 * ACCESS_CLKS},{ACCESS_CLKS},{COPY_CLKS_PER_WORD}/word",
        }
        self.log.info(
            "GUARD-MM-LIVE PASS: seed=%d %s",
            p.seed,
            " ".join(
                f"{k}={self.uses.get(k, 0)}:worst={self.worst.get(k, 0)}:limit={v}"
                for k, v in limits.items()
            ),
        )
        self.tap.stop()
        for pins in self.pins.values():
            pins.stop()
        await self.dma_tap.stop()
        await self.wdata.stop()
        # The legs leave out some sampled clocks, so rule XZ is graded over the whole run.
        fails = [f for bus, pins in self.pins.items() for f in _xz_fails(bus, pins.xz)]
        fails += _xz_fails("dma", self.tap.xz)
        self.report("MM-RESP", "run", fails, self.tap.clk)

    async def _read_all(self, bus: str) -> None:
        words = {a & ~3 for a in self.model.mem}
        for addr, size, beats in read_spans(words):
            axid = self.plan.final_ids[bus]
            await self.access(self.read_req(bus, axid, addr, size, beats, rule="D5"))

    # ---- debug module --------------------------------------------------
    async def _debug_setup(self) -> None:
        """TAP pins to the bench, TRST pulse, DMI selected, debug module active."""
        dut = cocotb.top
        clk_ps = int(round(self.clk_ns * 1000))
        period, phase = draw_tck(self.rng, clk_ps)
        self.chk.info("DRAW", tck_period_ps=period, tck_phase_ps=phase, clk_i_period_ps=clk_ps)
        tap = OcahJtagMasterDriver(
            dut,
            name="sep_core_tap",
            tck_period_ns=period,
            ir_width=IR_WIDTH,
            tap_type="dtm",
            signal_map=dict(PIN_MAP),
            time_unit="ps",
        )
        self.dmi = SepJtagDmi(tap, dut=dut, log=self.log, busy_bound=SB_BUSY_READS)
        self.dmi.take_pins()
        await RisingEdge(self.clk_i)
        if phase:
            await Timer(phase, "ps")
        await self.dmi.trst_pulse(tck_cycles=4)
        await tap.goto_state("RUN_TEST_IDLE")
        await tap.shift_ir(IR_DMI, IR_WIDTH, back_to_rti=True)
        dut.dmi_core_enable_i.value = 1
        await ClockCycles(self.clk_i, 2)
        await self.dmi.dmi_write(DM_DMCONTROL, DMCONTROL_DMACTIVE)
        active = await self.dmi.dmi_read(DM_DMCONTROL) & DMCONTROL_DMACTIVE
        self.ctrl("MM-DMACTIVE", bool(active), dmactive=active)
        self.sb_tap = SepFabricTap("PR-DBG-SB").start()

    async def _stage_debug(self, rnd: Round) -> None:
        for addr, value in ((rnd.dbg_wr[0], rnd.dbg_wr[2]), rnd.dbg_rd):
            await self.ops.wr(addr, value)
            self.model.write(addr, value.to_bytes(4, "little"))

    async def _sba(self, leg: str, op: str, addr: int, data: int = 0) -> Any:
        coro = self.dmi.sba_write(addr, data) if op == "write" else self.dmi.sba_read(addr)
        what = f"round={leg} master=dbg op={op} addr=0x{addr:08x} id=none"
        return await self.guard(coro, DBG_CLKS, "dbg", what)

    async def _debug_accesses(self, rnd: Round, rises: int) -> tuple[int, int, int]:
        """One write, then one read of another word, from the rise of BUSY."""
        what = f"round={rnd.name} master=dma BUSY_rise"
        await self.guard(self._until(self.tap.busy_rise, rises), ACCESS_CLKS, "start", what)
        addr, value, _ = rnd.dbg_wr
        wr_err = await self._sba(rnd.name, "write", addr, value)
        if wr_err == 0:
            self.model.write(addr, value.to_bytes(4, "little"))
        got, rd_err = await self._sba(rnd.name, "read", rnd.dbg_rd[0])
        return wr_err, got, rd_err

    def _debug_mark(self) -> dict[str, Any]:
        t = self.tap
        n = {k: (len(t.vld[k]), len(t.dbg_end[k])) for k in ("dbg_aw", "dbg_ar")}
        return {"tap": self.sb_tap.mark(), **n}

    def _debug_wins(self, mark: dict[str, Any]) -> dict[str, Win | None]:
        """First VALID to response of the debug write and of the debug read."""
        out: dict[str, Win | None] = {}
        for name, ch in (("dbg_write", "dbg_aw"), ("dbg_read", "dbg_ar")):
            n_vld, n_end = mark[ch]
            vld, end = self.tap.vld[ch][n_vld:], self.tap.dbg_end[ch][n_end:]
            out[name] = (vld[0], end[0]) if vld and end else None
        return out

    async def _grade_debug(
        self, rnd: Round, mark: dict[str, Any], out: tuple[int, int, int]
    ) -> None:
        """Rules B1 to B4."""
        wr_err, got, rd_err = out
        wr_addr, wr_value, _ = rnd.dbg_wr
        rd_addr, staged = rnd.dbg_rd
        fails: list[Fail] = []

        def fail(rule: str, op: str, addr: int, **more: Any) -> None:
            fields = {"rule": rule, "bus": "dbg", "op": op, "addr": f"0x{addr:08x}", "id": "none"}
            fails.append(Fail("MM-DBG", {**fields, **more}))

        beats = {ch: self.sb_tap.since(mark["tap"], ch) for ch in ("aw", "w", "b", "ar", "r")}
        for ch, recs in beats.items():
            if len(recs) != 1:
                op, addr = ("read", rd_addr) if ch in ("ar", "r") else ("write", wr_addr)
                fail("B4", op, addr, ch=ch, beats=len(recs), exp=1)
        if beats["r"] and beats["r"][-1].last != 1:
            fail("B4", "read", rd_addr, ch="r", rlast=beats["r"][-1].last, exp=1)
        for op, addr, err in (("write", wr_addr, wr_err), ("read", rd_addr, rd_err)):
            if err != 0:
                fail("B3", op, addr, sberror=err, exp=0)
        if got != staged:
            fail("B2", "read", rd_addr, exp=f"0x{staged:08x}", got=f"0x{got:08x}")
        leg = self.begin(f"{rnd.name}:dbg_readback")
        exp = wr_value.to_bytes(4, "little")
        for bus in BUSES:
            axid = self.plan.final_ids[bus]
            q = Req(bus, False, axid, wr_addr, 4, 1, exp=exp, chk="MM-DBG", parts=(("B1", 0, 4),))
            await self.access(q)
        fails += self._grade_leg(leg)[0]
        rresp = beats["r"][0].resp if beats["r"] else "none"
        self.report("MM-DBG", rnd.name, fails, 2, write=f"0x{wr_addr:08x}", read=f"0x{rd_addr:08x}")
        self.chk.info("MM-DBG-RRESP", round=rnd.name, rresp=rresp)

    async def _debug_final(self) -> None:
        """Rule D5 from the debug master: one word of the SMN inbound master per target."""
        fails = []
        for target, addr in self.plan.dbg_final.items():
            exp = self.model.span(addr, 4)
            got, err = await self._sba("final:dbg", "read", addr)
            if err or got != exp:
                fields = {"rule": "D5", "bus": "dbg", "target": target, "addr": f"0x{addr:08x}"}
                more = {"id": "none", "exp": f"0x{exp:08x}", "got": f"0x{got:08x}", "sberror": err}
                fails.append(Fail("MM-DATA", {**fields, **more}))
        self.report("MM-DATA", "final:dbg", fails, len(self.plan.dbg_final))
        await self.sb_tap.stop()
        self.dmi.release_pins()

    # ---- whole run -----------------------------------------------------
    async def run(self) -> None:
        p = self.plan
        self.chk.info(
            "DRAW",
            rounds=[r.name for r in p.rounds],
            words=[r.copy.n for r in p.rounds],
            shared=[s.pair for s in p.shared] or "none",
            lsu_ids=["/".join(map(str, r.lsu_ids)) for r in p.rounds],
            smn_ids=["/".join(map(str, r.smn_ids)) for r in p.rounds],
        )
        for target, o in p.regs.items():
            self.chk.info(
                "DRAW",
                target=target,
                lsu=[f"0x{a:08x}" for a in o.lsu],
                smn=[f"0x{a:08x}" for a in o.smn],
                dma=f"0x{o.dma:08x}",
            )
        await self.setup()
        for rnd in p.rounds:
            await self.run_round(rnd)
        for s in p.shared:
            await self.run_shared(s)
        await self.finish()
