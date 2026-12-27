# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy-pool aperture: status, pop, write-SLVERR, unmapped, aggregator bits [36]/[37].

no_cpu host-AXI. The pool fills from the native EDN endpoint after the
shared entropy bring-up. Empty-pop SLVERR is taken only after at least one
accepted pop. Bit [36] must equal STATUS pool_low at every graded read. The
low watermark is not stated; STATUS pool_low must read 1 at the empty read
before the first fill (CTRL-POOL-CAUSE-LOW), and the value at the empty read
after the drain is logged only (INFO-POOL-LOW-REHIGH). CHK-POOL-FILL claims
that pool_low and [36] then clear at a level above 0. Bit [37] is the first fill-stall
after ESRC disable plus EDN_ENABLE=False with the pool not full: the stall
threshold is not stated, so STATUS is polled up to STALL_POLL_CAP clocks and
the time to the flag is logged (INFO-POOL-STALL-TIME). CHK-STALL-DURATION holds
the same stall STALL_THRESH * 3 clocks after the flag rose and requires [37]
and the fill-stall cause to stay set. Drain-under-fill is not claimed.

CHK-STALL-EDGE (hw/sys/sep/doc/entropy_pool.adoc:34-37: STATUS fill_stall is
also raised to the PIC): every STATUS read from the read at empty to the read
after the drain returns fill_stall equal to [37] sampled before and after it; a
read whose two samples differ is counted and not graded. The bp-read batch is in
flight together, so one [37] sample before it and one after it bracket each of its
reads. At least one graded read has both 0 and one has both 1. No document states a point where fill_stall
clears; CHK-STALL-CLEAR grades the [37] fall after the EDN and ESRC re-enable,
and the STATUS read after it must have [37] 0 before and after the read and
fill_stall 0, by the equality.

CHK-POP-DATA: each accepted pop after CHK-HALF-READ, the drain pops included,
returns the next packed word of the captured pool EDN beats, in the packing
order that CHK-HALF-READ found.

CHK-HALF-READ: a 32-bit read at a register's upper word is refused with RDATA 0
and does not pop. CHK-WRITE-ORDER: aw-first and w-first writes each get one
SLVERR and leave the pool level unchanged.

CHK-WRITE-DATA-WALK (hw/sys/sep/doc/entropy_pool.adoc:38-39, fabric.adoc:59): with the
pool armed below full, 64-bit writes of all-ones, all-zeros and WRITE_DATA_DRAWS
seeded words, each at a seeded live or unique-dead offset, answer BRESP=SLVERR
and leave fifo_level unchanged. The two fixed words move every data lane both
ways. The writes and their STATUS reads carry the VeeR LSU attributes of a
64-bit access (AxPROT 0b001, SEP source ID, AxCACHE 0xF, AxREGION addr[31:28]).
CTRL-WRITE-DATA-WALK: each write presents its word with all eight strobes at
the s_axi W handshake (stimulus check, no DUT claim).

CHK-POOL-LEVEL-STEP (hw/sys/sep/doc/entropy_pool.adoc:31-43): every pool
access followed by a 64-bit STATUS read, with no captured pool EDN beat from
the issue of the STATUS read before the access to the end of the STATUS read
after it, moves fifo_level by exactly the OKAY DATA pops between: one lower for
a pop, unchanged for a STATUS read, an IRQ_CAUSE read, a refused write and a
refused upper-word DATA read. Each of those five classes needs at least one
graded pair. In the stall phase two IRQ_CAUSE reads are followed by a STATUS
read that must show the armed level.

Queued accesses (hw/sys/sep/doc/entropy_pool.adoc:22 names the pool an AXI
aperture, so AMBA AXI IHI 0022E applies). Three writes go out with W late and
BREADY held, and four DATA reads with RREADY held, all with ID 0; the read leg
adds one read every QUEUE_STEP clocks, up to QUEUED_MAX, until an AR waits at
the pool's AXI slave port. The tap entropy_pool_axi_hs_o records the valid and
ready nets at that port. CTRL-POOL-QUEUED: of each kind, at least three requests
are issued and an AWVALID (ARVALID) waits with AWREADY (ARREADY) low while an
earlier write (read) has no B (R). The fabric in front of the pool takes each B
and R at once, so INFO-POOL-QUEUED-WAIT gives the clocks a B (R) waited with its
ready low; a B (R) that falls before its ready in those clocks fails the check
(IHI 0022E A3.2.1). CHK-POOL-QUEUED-RESP: the tap shows exactly one B per AW and
one R per AR, the master gets one response per request, each write answers
SLVERR (entropy_pool.adoc:38-39), and the reads answer in issue order (one ID):
OKAY with the next packed word while the pool holds a word, then SLVERR
(entropy_pool.adoc:31-33). The read leg starts in the drain at level 1
or 2, so it has OKAY reads followed by empty reads. CHK-POOL-LEVEL-STEP grades
the level across each leg.

IRQ_CAUSE (hw/sys/sep/doc/entropy_pool.adoc:34-37; sep_entropy_pool.rdl
IRQ_CAUSE fields pool_low and fill_stall, and the STATUS fields of the same
names): no document states whether IRQ_CAUSE is live or latched, so only a cause
bit whose STATUS flag reads 1 at the read before it is graded; a live and a
latched register both read 1 there. CHK-POOL-CAUSE-LOW: at empty, before the
first fill, STATUS pool_low reads 1 (CTRL-POOL-CAUSE-LOW) and IRQ_CAUSE pool_low
reads 1. CHK-POOL-CAUSE-STALL: the IRQ_CAUSE read after the STATUS read that
shows fill_stall 1 has fill_stall 1. The other IRQ_CAUSE values separate the
live and latched readings or are reserved bits, and are logged only
(INFO-POOL-CAUSE-IDLE, INFO-POOL-CAUSE-HELD). Every IRQ_CAUSE read also gets an
OKAY response and does not move fifo_level (CHK-POOL-LEVEL-STEP).

FCOV: the graded window (owner sep_entropy_pool_aperture_test) opens after
CHK-POOL-LOW-HIGH, before the pool EDN capture and the entropy bring-up, so
the [36] fall at the first fill is inside it, and closes after
CHK-EMPTY-SLVERR and the CHK-POOL-LEVEL-STEP class floor. A raise closes it.

CHK-RAS-ENTROPY_FILL_STALL-<HALF> (``hw/sys/sep/doc/port_table.adoc:131``, row
``sep_ras_o``, which states "The ``sep_pkg::sep_ras_t`` field comments state how each
one is held and cleared", and that field comment in ``hw/sys/sep/rtl/sep_pkg.sv``): the field is a
hang level, high once a DUT-defined number of cycles passes without an EDN acknowledge until the
next acknowledge. The tap ``sep_ras_probe_o`` and ``pool_edn_ack_o`` are watched
on every ``clk_i``. Each half is its own check line
(``CHK-RAS-ENTROPY_FILL_STALL-<HALF>``); a FAIL is recorded and the leaf raises
at the end of the graded body:
  IDLE   0 on every clock from the first fill to the EDN disable, while EDN
         acknowledges flow or the pool is full.
  RISE   rises after the EDN disable, by the STATUS read that first shows
         fill_stall 1.
  SHAPE  1 on every clock from that rise to the first clock with
         ``pool_edn_ack_o`` 1 after the EDN re-enable.
  CLEAR  0 at most STALL_RAS_CLEAR_LAG (1) clock after that acknowledge.
The field before the first fill (INFO-RAS-ENTROPY_FILL_STALL-BRINGUP; no text states
whether the detector counts before the first EDN acknowledge), the rise delay and the
fall delay (INFO-RAS-ENTROPY_FILL_STALL-DELAY) are logged only.

Attribute leg (entropy_pool.adoc:22 and fabric.adoc:21-23: an AXI aperture behind
a bridge that keeps the AXI IDs, so AMBA AXI and ACE Protocol Specification ARM IHI
0022E applies). It runs on the SMN inbound master (m_axi): the inbound path forwards
every address below 0x4000_0000 to the SEP local crossbar (memory_map.adoc:114-116;
fabric.adoc:67-75), which reaches the pool. Inbound filter entries 0 (non-secure) and
1 (secure) open the pool page for the legs and are disabled after them. With EDN off
and the pool level fixed at a nonzero value, accesses go out with drawn AxID
(nonzero), AxUSER, AxPROT, AxCACHE (AXI4 legal values, IHI 0022E A4.4), AxLOCK,
AxQOS, AxREGION and WUSER; the first access of each kind has every attribute bit but
AxLOCK 1 and the last every bit 0. The access policy (entropy_pool.adoc:31-48) does
not depend on these values. The first two seeded reads and the top-offset write are
exclusive, with AxCACHE[3:2] 0 (IHI 0022E A7.2.4). CTRL-POOL-ATTR: each drawn
attribute is presented at the m_axi port, every exclusive access there is
non-Cacheable, and the walk includes FIXED, INCR and WRAP bursts with AxLEN 1 to 3,
an INCR burst of each direction with a modifiable AxCACHE (AxCACHE[1] 1), unaligned
starts, narrow and partial-strobe writes and a write at the top of the 4 KiB window.
The control does not prove that the attributes reach the pool port.
CHK-POOL-ATTR-READ: each single-beat aligned 64-bit STATUS or IRQ_CAUSE read answers
OKAY, or OKAY or EXOKAY when AxLOCK is 1, and each STATUS read shows the fixed level
(entropy_pool.adoc:34, 40-41). IHI 0022E A7.2.5: a slave without exclusive support
answers an exclusive read OKAY, a slave with it answers EXOKAY. CHK-POOL-EXCL-SAME:
every exclusive read of the leg gets the same code, because the pool either supports
exclusive accesses or does not (IHI 0022E A7.2.5). CHK-POOL-ATTR-WRITE: each write,
whatever its shape, answers one SLVERR (entropy_pool.adoc:38-39). CHK-POOL-ID-ECHO:
every access of the leg gets a response with RID (BID) equal to its AxID (IHI 0022E
A5.2, AXI transaction identifiers). The response and data of the unaligned and burst
reads are not stated (memory_map.adoc:97-101) and are logged only
(INFO-POOL-ATTR-READ). Which of OKAY and EXOKAY the pool gives an exclusive read is not
stated, and is logged only (INFO-POOL-EXCL-RESP). CHK-POOL-LEVEL-STEP grades the level
across the leg.

s_axi ID leg, after the write-data walk with EDN off and the level fixed, on the
full 3-bit ID of the s_axi master (the attribute leg's m_axi IDs reach the local
crossbar reduced to 3 bits, fabric.adoc:152-153). A STATUS read and
a write go out on s_axi with seeded AxIDs whose top bit is 1, then a STATUS read
and a write with seeded nonzero AxIDs whose top bit is 0. CTRL-POOL-ID-TOP: each
AxID, with its top bit, is presented at the s_axi handshake. CHK-POOL-ID-ECHO
part=s_axi: each response ID equals its AxID (IHI 0022E A5.2; fabric.adoc:21-23).
The reads answer OKAY with the fixed fifo_level and the writes SLVERR
(entropy_pool.adoc:34, 38-39).

Backpressure leg, on m_axi through the same filter entries: writes, then STATUS
reads, each on the next ID of a rotation over BP_IDS seeded nonzero IDs, with BREADY
(RREADY) held, one every QUEUE_STEP clocks until a B (R) waits at the pool port with
its ready low (CTRL-POOL-BACKPRESSURE), up to QUEUED_MAX requests.
CHK-POOL-QUEUED-RESP parts bp-write and bp-read: one B (R) per request on the tap and
at the master, no response VALID falls before its ready (IHI 0022E A3.2.1), each
write answers SLVERR and each read OKAY with the fixed fifo_level.

Cold-reset leg, after the graded window: EDN and ESRC refill the pool to a level
of at least 1 and are disabled. CHK-POOL-WR-RESET: a 64-bit write to STATUS
answers BRESP=SLVERR and leaves fifo_level unchanged (entropy_pool.adoc:38-39).
CTRL-POOL-WR-RESET: the tap entropy_pool_axi_hs_o shows one AW and one B at the
pool port for that write. Then rst_ni is pulsed, which resets the local crossbar
and the pool (reset_controller.adoc:70-74). No text states fifo_level after the
reset, so INFO-POOL-RESET-EMPTY logs the STATUS response and level and the DATA
response after it.

RANDCFG: extra accepted pops, the attribute-leg draws and the backpressure ID
rotation come from the run seed. Every seed walks the high-bit mirrors of the live
registers (the offsets that catch a truncated decode) and all three unique-dead
offsets. Run mode: no_cpu with +skip_fuse_sense and +esrc_noise_force.
"""

from __future__ import annotations

import functools

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, NextTimeStep, ReadOnly, RisingEdge
from cocotb.utils import get_sim_time
from env.sep_axi_agent import SepAxiOp
from env.sep_bit_watch import BitWatchTimeout, SepBitWatch
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_ras_map import RasChkLines, check_tap_width, ras_bit
from env.sep_seeded_rng import SepSeededRng
from env.sep_spec_tables import window
from ocah_axi_vip import RESP_EXOKAY, AxiTimingProfile, worst_resp
from sep_base_test import sep_base_test
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, capture_addr_handshake, take_handshake
from seq_lib.sep_entropy_pool_seq import (
    CAUSE_FILL_STALL,
    CAUSE_POOL_LOW,
    FIFO_DEPTH,
    HALF_UPPER,
    IRQ_FILL_STALL,
    IRQ_POOL_LOW,
    POOL_BASE,
    POOL_IRQ_CAUSE,
    POOL_POP,
    POOL_STATUS,
    RESP_OKAY,
    RESP_SLVERR,
    ST_FILL_STALL,
    ST_POOL_ERROR,
    ST_POOL_LOW,
    STALL_THRESH,
    SepEntropyPool,
    SepEntropyPoolCfg,
    pool_flag,
    pool_level,
)
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg
from seq_lib.sep_sram_burst_type_seq import BURST_FIXED, BURST_INCR, BURST_WRAP

TEST = "sep_entropy_pool_aperture_test"

# CHK-POOL-LEVEL-STEP access classes (hw/sys/sep/doc/entropy_pool.adoc:31 a DATA
# read pops one word; :34 STATUS and IRQ_CAUSE are non-destructive; :38-39 a
# write changes no state; :42-43 a refused upper-word DATA read does not pop).
STEP_CLASSES = ("pop", "status", "cause", "write", "upper_data")
# DV-owned ceiling of the fill-stall poll, in clocks. The threshold is not stated
# (sep_entropy_pool.rdl STATUS.fill_stall: "the configured stall threshold"), so
# no check depends on it; a DUT threshold above this ceiling fails the poll.
STALL_POLL_CAP = 16 * STALL_THRESH
STALL_POLL_STEP = 64
# DV-owned ceiling of the CHK-POOL-FILL wait, in STATUS polls 20 clocks apart. The
# fill time is not stated, so no check depends on it. The wait starts after CSRNG
# produced genbits and the EDN stream to the pool runs, so a pool that fills ends
# the wait in a few polls. A pool that does not fill fails CHK-POOL-FILL at this
# ceiling, well inside the testlist timeout.
FILL_POLL_CAP = 4096
# The CHK-STALL-CLEAR bound, in clocks; also the wait limit for the RAS field fall.
STALL_CLEAR_CAP = 20000
# The RAS field fall bound, in clocks from the acknowledge. The field is a level on the
# SEP clock "until the next acknowledge" (port_table.adoc:131 and the sep_pkg
# entropy_fill_stall comment it delegates to), so it falls by the edge after the
# acknowledge. The RAS and acknowledge watchers sample the same clk_i edges, so the
# one clock is the register stage.
STALL_RAS_CLEAR_LAG = 1
# Queued-access legs. The write cells are the three live registers; the first
# read burst leaves at least two empty reads after the OKAY reads of level 1 or
# 2, and the read leg adds one read every QUEUE_STEP clocks, up to QUEUED_MAX,
# until an AR waits at the pool port. DV-owned counts and bounds (in clocks); no
# check depends on their values.
QUEUED_WRITE_CELLS = (POOL_STATUS, POOL_IRQ_CAUSE, POOL_POP)
QUEUED_READS = 4
QUEUED_READ_LEVEL = 2
QUEUED_MAX = 16
QUEUE_STEP = 64
QUEUE_HOLD = 16
QUEUE_WAIT_CAP = 2000
# CHK-WRITE-DATA-WALK: seeded words after the fixed all-ones and all-zeros words, on
# their own salted stream so the RANDCFG draws keep their values. DV-owned count.
WRITE_DATA_DRAWS = 4
WRITE_DATA_SALT = 0x9D07_A1E5
WORD_ONES = (1 << 64) - 1
STRB_ALL = 0xFF
# s_axi ID leg: its own salted stream so the other draws keep their values.
LSU_ID_SALT = 0x1D70_9B2C
# A 64-bit VeeR LSU access: AxPROT, AxUSER and the attributes the LSU bus buffer
# drives for AxSIZE 3 at an 8-byte-aligned address (hw/sys/sep/doc/cpu.adoc:76-93,
# :120-123).
LSU_PROT = 0b001
# Bit positions of each channel's valid in entropy_pool_axi_hs_o; ready is the
# next bit (hw/sys/sep/dv/tb/sep_tb_signal_list.svh).
POOL_HS_LSB = {"aw": 0, "w": 2, "b": 4, "ar": 6, "r": 8}
# Attribute leg. AxCACHE values AXI4 defines for a read and a write (IHI 0022E
# A4.4, memory types); the other attributes take any value of their port width.
AXI4_CACHE_LEGAL = (0b0000, 0b0001, 0b0010, 0b0011, 0b0110, 0b0111, 0b1010, 0b1011, 0b1110, 0b1111)
AXI4_CACHE_MODIFIABLE = tuple(c for c in AXI4_CACHE_LEGAL if c & 0b0010)
# An exclusive access must not be Cacheable: AxCACHE[3:2] is 0 (IHI 0022E A7.2.4).
AXI4_CACHE_EXCL = tuple(c for c in AXI4_CACHE_LEGAL if not c & 0b1100)
ATTR_FIELDS = ("id", "user", "prot", "lock", "cache", "qos", "region")
# Seeded single-beat aligned reads between the all-ones and all-zeros reads; DV-owned.
ATTR_SEEDED_READS = 4
# Keeps the attribute draws apart from the SepEntropyPoolCfg stream of the same seed.
ATTR_STREAM = 0x5A17_7E57
# Distinct IDs of a backpressure leg; DV-owned. No document states how many distinct
# IDs the inbound path keeps in flight, and no check depends on it: the leg issues
# until a response waits at the pool port, or fails on CTRL-MISSING POOL-BACKPRESSURE.
BP_IDS = 4


def _attr_widths() -> dict[str, int]:
    """Width of each attribute at the m_axi (SMN inbound) master port, and of WUSER."""
    top = cocotb.top
    widths = {f: len(getattr(top, f"m_axi_ar{f}")) for f in ATTR_FIELDS}
    widths["wuser"] = len(top.m_axi_wuser)
    return widths


def _attr_fill(widths: dict[str, int], ones: bool) -> dict[str, int]:
    """Every attribute bit 1 (``ones``) or 0, AxLOCK 0.

    0b1111 and 0b0000 are both legal AxCACHE; 0b1111 is Cacheable, so the all-ones
    access is not exclusive (IHI 0022E A7.2.4).
    """
    fill = {f: (1 << w) - 1 if ones else 0 for f, w in widths.items()}
    fill["lock"] = 0
    return fill


def _attr_draw(
    rng: SepSeededRng, widths: dict[str, int], *, lock: int | None, modifiable: bool = False
) -> dict[str, int]:
    """Seeded attributes with a nonzero AxID; AxLOCK is ``lock``, or drawn when None.

    An exclusive draw takes AxCACHE from AXI4_CACHE_EXCL; otherwise ``modifiable``
    draws AxCACHE from the values with AxCACHE[1] (Modifiable) 1.
    """
    draw = {f: rng.getrandbits(w) for f, w in widths.items()}
    draw["id"] = rng.randrange(1, 1 << widths["id"])
    draw["lock"] = rng.randrange(0, 2) if lock is None else lock
    if draw["lock"]:
        caches = AXI4_CACHE_EXCL
    else:
        caches = AXI4_CACHE_MODIFIABLE if modifiable else AXI4_CACHE_LEGAL
    draw["cache"] = rng.choice(caches)
    return draw


async def _capture_id_at(channel: str, addr: int) -> int:
    """AxID of the next ``channel`` handshake at ``addr`` on the s_axi port.

    Handshakes at other addresses (the background ESRC FIFO drain) are skipped.
    """
    top = cocotb.top
    sig = {f: getattr(top, f"s_axi_{channel}{f}") for f in ("valid", "ready", "addr", "id")}
    while True:
        await RisingEdge(top.clk_i)
        await ReadOnly()
        if sig["valid"].value == 1 and sig["ready"].value == 1 and int(sig["addr"].value) == addr:
            return int(sig["id"].value)


async def _capture_beat(channel: str, fields: tuple[str, ...]) -> dict[str, int]:
    """``fields`` of the next ``channel`` handshake at the m_axi (SMN inbound) port."""
    top = cocotb.top
    sig = {f: getattr(top, f"m_axi_{channel}{f}") for f in ("valid", "ready", *fields)}
    while True:
        await RisingEdge(top.clk_i)
        await ReadOnly()
        if sig["valid"].value == 1 and sig["ready"].value == 1:
            return {f: int(sig[f].value) for f in fields}


class _PoolHsWatch:
    """Handshakes at the pool AXI slave port, read from ``entropy_pool_axi_hs_o``.

    Each ``clk_i`` sample (after ``ReadOnly``) counts a handshake per channel
    with valid and ready both high. ``queued`` counts the samples where AWVALID
    (ARVALID) is high, its ready low, and an earlier write (read) has no B (R).
    ``resp_wait`` counts the samples where BVALID (RVALID) is high with its ready
    low; ``drops`` lists each BVALID or RVALID that fell before its ready.
    """

    def __init__(self) -> None:
        self.hs = dict.fromkeys(POOL_HS_LSB, 0)
        self.queued = {"aw": 0, "ar": 0}
        self.resp_wait = {"b": 0, "r": 0}
        self.drops: list[tuple[str, int]] = []
        self.unknown = 0
        self.clk = 0
        self._prev = 0
        self._task = None

    def start(self) -> _PoolHsWatch:
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        self._task.cancel()

    async def _run(self) -> None:
        top = cocotb.top
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            self.clk += 1
            raw = top.entropy_pool_axi_hs_o.value
            if not raw.is_resolvable:
                self.unknown += 1
                continue
            now = int(raw)
            bit = {}
            for name, lsb in POOL_HS_LSB.items():
                bit[name] = ((now >> lsb) & 1, (now >> (lsb + 1)) & 1)
            for req, rsp in (("aw", "b"), ("ar", "r")):
                valid, ready = bit[req]
                if valid and not ready and self.hs[req] > self.hs[rsp]:
                    self.queued[req] += 1
                valid, ready = bit[rsp]
                lsb = POOL_HS_LSB[rsp]
                if (self._prev >> lsb) & 1 and not (self._prev >> (lsb + 1)) & 1 and not valid:
                    self.drops.append((rsp, self.clk))
                if valid and not ready:
                    self.resp_wait[rsp] += 1
            for name, (valid, ready) in bit.items():
                if valid and ready:
                    self.hs[name] += 1
            self._prev = now

    async def wait_for(self, cond, what: str) -> None:
        """Wait up to QUEUE_WAIT_CAP clocks for ``cond()``; raise naming ``what``."""
        for _ in range(QUEUE_WAIT_CAP):
            if cond():
                return
            await RisingEdge(cocotb.top.clk_i)
        self.missing(what)

    def missing(self, what: str) -> None:
        raise AssertionError(
            f"CTRL-MISSING POOL-QUEUED: {what} not seen "
            f"(hs={self.hs} queued={self.queued} resp_wait={self.resp_wait})"
        )


async def _issue_until(evs: list, issue, cond) -> None:
    """Add ``issue(i)`` to ``evs`` every QUEUE_STEP clocks until ``cond()`` or QUEUED_MAX."""
    while True:
        for _ in range(QUEUE_STEP):
            if cond():
                return
            await RisingEdge(cocotb.top.clk_i)
        if len(evs) >= QUEUED_MAX:
            return
        evs.append(issue(len(evs)))


async def _wait_events(evs: list, cycles: int) -> int:
    """Wait up to ``cycles`` clocks for every master event; return how many are set."""
    for _ in range(cycles):
        if all(ev.is_set() for ev in evs):
            break
        await RisingEdge(cocotb.top.clk_i)
    return sum(1 for ev in evs if ev.is_set())


async def _capture_w_beat() -> tuple[int, int]:
    """(WDATA, WSTRB) of the next W handshake on the s_axi port of the DUT."""
    dut = cocotb.top
    while True:
        await RisingEdge(dut.clk_i)
        if dut.s_axi_wvalid.value == 1 and dut.s_axi_wready.value == 1:
            return int(dut.s_axi_wdata.value), int(dut.s_axi_wstrb.value)


async def _capture_ar_at(addr: int) -> dict[str, int]:
    """The next AR handshake at ``addr``; background reads at other addresses are skipped."""
    while True:
        ar = await capture_addr_handshake("ar")
        if ar["addr"] == addr:
            return ar


class _LevelStep:
    """CHK-POOL-LEVEL-STEP: the fifo_level step between two 64-bit STATUS reads.

    ``beats`` is the live list of pool EDN beats the leaf captures. A pair is
    graded only when that list does not grow from the issue of the first
    STATUS read to the end of the second, so no fill can enter either level.
    The golden is the first level minus the OKAY 64-bit DATA reads between.
    The class of a pair is the last pop, IRQ_CAUSE read, write or upper-word
    DATA read between the two STATUS reads, else ``status``.
    """

    def __init__(self, beats: list[int]) -> None:
        self.beats = beats
        self.on = False
        self._base: tuple[int, int] | None = None  # (level, beats at issue)
        self._cls = "status"
        self._pops = 0
        self.counts = dict.fromkeys(STEP_CLASSES, 0)
        self.steps: dict[str, set[tuple[int, int]]] = {c: set() for c in STEP_CLASSES}
        self.graded = 0
        self.skipped = 0
        self.last: tuple[str, int, int] | None = None  # (class, before, after)

    def note(self, addr: int, write: bool, nbytes: int, seq, issue_beats: int) -> None:
        if not self.on:
            return
        okay = seq.resp_code == RESP_OKAY
        if not write and nbytes == 8 and addr == POOL_STATUS and okay:
            self._status(pool_level(seq.rdata), issue_beats)
            return
        if self._base is None:
            return
        if write:
            self._cls = "write"
        elif nbytes == 8 and addr == POOL_POP and okay:
            self._pops += 1
            self._cls = "pop"
        elif nbytes == 8 and addr == POOL_IRQ_CAUSE and okay:
            self._cls = "cause"
        elif nbytes == 4 and addr == POOL_POP + 4:
            self._cls = "upper_data"

    def _status(self, level: int, issue_beats: int) -> None:
        if self._base is not None:
            before, base_beats = self._base
            if len(self.beats) == base_beats:
                want = before - self._pops
                if level != want:
                    raise AssertionError(
                        f"CHK-POOL-LEVEL-STEP FAIL: {self._cls} pair fifo_level "
                        f"{before} -> {level}, expected {want} ({self._pops} OKAY "
                        f"DATA pop(s) between, no pool EDN beat between)"
                    )
                self.counts[self._cls] += 1
                self.steps[self._cls].add((before, level))
                self.graded += 1
                self.last = (self._cls, before, level)
            else:
                self.skipped += 1
        self._base = (level, issue_beats)
        self._cls = "status"
        self._pops = 0

    def note_queued(self, write: bool, pops: int) -> None:
        """Queued accesses issued past ``access``: writes, or DATA reads with ``pops`` OKAY."""
        if not self.on or self._base is None:
            return
        self._pops += pops
        self._cls = "write" if write else "pop"

    def stop(self) -> None:
        self.on = False
        self._base = None

    def summary(self) -> str:
        return ", ".join(f"{c}={self.counts[c]} {sorted(self.steps[c])}" for c in STEP_CLASSES)


class _StallEdge:
    """CHK-STALL-EDGE: STATUS fill_stall equals aggregate [37] at every STATUS read.

    hw/sys/sep/doc/entropy_pool.adoc:34-37: STATUS reports the EDN fill stall
    (``fill_stall``), and the same condition is also raised to the PIC, which is
    aggregate bit [37]. [37] is sampled before the read issues and after it
    returns. A read whose two samples differ spans a [37] transition and is
    counted, not graded; every other read must return fill_stall equal to both
    samples. ``counts`` holds the graded reads per value; CHK-STALL-EDGE needs
    at least one graded read with both 0 and one with both 1.
    """

    def __init__(self, sample) -> None:
        self.sample = sample
        self.counts = {0: 0, 1: 0}
        self.spanned = 0
        self.last: tuple[int, int, int] | None = None  # ([37] before, fill_stall, [37] after)

    async def around(self, run):
        """Await ``run()``; return its result and [37] sampled before and after it."""
        pre = await self.sample(IRQ_FILL_STALL)
        out = await run()
        post = await self.sample(IRQ_FILL_STALL)
        return out, pre, post

    def grade(self, st: int, pre: int, post: int) -> None:
        """Grade one STATUS word against the [37] samples around its read."""
        flag = pool_flag(st, ST_FILL_STALL)
        self.last = (pre, flag, post)
        if pre != post:
            self.spanned += 1
            return
        if flag != post:
            raise AssertionError(
                f"CHK-STALL-EDGE FAIL: STATUS fill_stall={flag} but [37]={post} before and "
                f"after the read (status=0x{st:x} level={pool_level(st)})"
            )
        self.counts[flag] += 1

    async def status(self, read) -> int:
        st, pre, post = await self.around(read)
        self.grade(st, pre, post)
        return st


class _LevelStepPool(SepEntropyPool):
    """``SepEntropyPool`` whose every aperture access feeds ``_LevelStep``.

    With ``edge`` set, every STATUS read is also graded by ``_StallEdge``.
    """

    step: _LevelStep | None = None
    edge: _StallEdge | None = None

    async def status(self) -> int:
        if self.edge is None:
            return await super().status()
        return await self.edge.status(super().status)

    async def status_access(self, **kw) -> SepAxiAccessSeq:
        """``access(POOL_STATUS, **kw)``; with ``edge`` set, an OKAY read is graded by it."""
        if self.edge is None:
            return await self.access(POOL_STATUS, **kw)
        seq, pre, post = await self.edge.around(lambda: self.access(POOL_STATUS, **kw))
        if not kw.get("write", False) and seq.resp_code == RESP_OKAY and not seq.timed_out:
            self.edge.grade(seq.rdata, pre, post)
        return seq

    async def access(self, addr: int, *, lsu: bool = False, **kw) -> SepAxiAccessSeq:
        """``lsu=True`` issues the 64-bit access with the VeeR LSU attributes."""
        step = self.step
        issue_beats = len(step.beats) if step is not None else 0
        seq = await (self._lsu_access(addr, **kw) if lsu else super().access(addr, **kw))
        if step is not None:
            step.note(addr, kw.get("write", False), kw.get("nbytes", 8), seq, issue_beats)
        return seq

    async def _lsu_access(
        self,
        addr: int,
        *,
        write: bool = False,
        wdata: int = 0,
        expect_error: bool = False,
        axi_id: int = 0,
    ) -> SepAxiAccessSeq:
        if addr % 8:
            raise ValueError(f"a 64-bit LSU access is 8-byte aligned, not 0x{addr:08x}")
        seq = SepAxiAccessSeq(
            f"pool_lsu_{'wr' if write else 'rd'}_0x{addr:08x}",
            op=SepAxiOp.WRITE if write else SepAxiOp.READ,
            addr=addr,
            wdata=wdata,
            length=8,
            size=3,
            expect_error=expect_error,
            axi_id=axi_id,
            user=SEP_SOURCE_ID,
            prot=LSU_PROT,
            attrs=lsu_attrs(addr, 3, write=write),
        )
        await self.test.start_seq(seq)
        return seq


@pyuvm.test()
class sep_entropy_pool_aperture_test(sep_base_test):
    """64-bit entropy-pool aperture: pop, refuse, and aggregator bits [36]/[37]."""

    async def _irq(self, idx: int) -> int:
        # Sample in ReadOnly so NBA has settled. Do not await a second
        # posedge here: that makes ``_wait_irq`` count two clocks per poll.
        # Do not await ReadWrite either: cocotb forbids ReadOnly -> ReadWrite.
        # Callers that drive AXI wait their own posedge (the master driver
        # already does).
        await RisingEdge(cocotb.top.clk_i)
        await ReadOnly()
        raw = cocotb.top.sep_internal_interrupts_probe_o.value
        if not raw.is_resolvable:
            chk = "CHK-POOL-LOW-EDGE" if idx == IRQ_POOL_LOW else "CHK-STALL-EDGE"
            raise AssertionError(f"{chk} FAIL: sep_internal_interrupts X/Z at bit [{idx}]")
        return (int(raw) >> idx) & 1

    async def _wait_irq(self, idx: int, expect: int, *, cycles: int, chk: str) -> None:
        for _ in range(cycles):
            if await self._irq(idx) == expect:
                return
        raise AssertionError(
            f"{chk} FAIL: sep_internal_interrupts[{idx}] did not become {expect} in {cycles} cycles"
        )

    def _ras_chk(self, half: str, ok: bool, **fields) -> None:
        """Log one CHK-RAS-ENTROPY_FILL_STALL half; a FAIL is kept for the end of the body."""
        self._ras_lines.ok(f"RAS-ENTROPY_FILL_STALL-{half}", ok, **fields)

    async def _ras_hold_clear(self, m_dis, m_en, a_en) -> None:
        """SHAPE and CLEAR halves, from the stall rise to the fall after the next acknowledge."""
        ras, ack = self._ras, self._ack
        # Both watchers sample the same clk_i edges, so their clock counts differ by a constant.
        offset = ras.clk - ack.clk
        ack_rises = ack.rise_clks_since(a_en)
        if self._ack_level_at_en == 1:
            ack_clk = a_en.clk + offset
        elif ack_rises:
            ack_clk = ack_rises[0] + offset
        else:
            ack_clk = None
        rises = ras.rise_clks_since(m_dis)
        r1 = rises[0] if rises else None
        if r1 is not None and ack_clk is not None and ras.clk < ack_clk + STALL_CLEAR_CAP:
            if not [c for c in ras.fall_clks_since(m_dis) if c > r1 and c >= ack_clk]:
                try:
                    await ras.wait_level(0, ack_clk + STALL_CLEAR_CAP - ras.clk)
                except BitWatchTimeout:
                    pass
        falls = [c for c in ras.fall_clks_since(m_dis) if r1 is not None and c > r1]
        early = [c for c in falls if ack_clk is None or c < ack_clk]
        self._ras_chk(
            "SHAPE",
            r1 is not None and ack_clk is not None and not early,
            rise_clk=r1,
            ack_clk=ack_clk,
            falls_before_ack=early[:8],
            ack_at_enable=self._ack_level_at_en,
        )
        clear = next((c for c in falls if ack_clk is not None and c >= ack_clk), None)
        self._ras_chk(
            "CLEAR",
            clear is not None and clear <= ack_clk + STALL_RAS_CLEAR_LAG,
            ack_clk=ack_clk,
            fall_clk=clear,
            bound=STALL_RAS_CLEAR_LAG,
        )
        self._ras_lines.info(
            "RAS-ENTROPY_FILL_STALL-DELAY",
            fall_after_ack=None if clear is None else clear - ack_clk,
            enable_to_ack=None if ack_clk is None else ack_clk - m_en.clk,
            chk="CHK-RAS-ENTROPY_FILL_STALL-CLEAR",
        )

    async def _arm_not_full_no_ack(self, pool: SepEntropyPool, chk: str) -> int:
        """Pop leftover until the pool has room and EDN acks have stopped.

        A full pool holds ``req_pending`` low and clears the stall counter.
        One pop is not enough: an in-flight EDN word can refill to full
        during the next status read. Cap the pops at leftover EDN-adapter
        beats, not the CSRNG generate length (``glen``).
        """
        for _ in range(FIFO_DEPTH * 8):
            last = pool_level(await pool.status())
            if last >= FIFO_DEPTH:
                pop = await pool.access(POOL_POP)
                assert pop.resp_code == RESP_OKAY, (
                    f"{chk} FAIL: room-making pop resp={pop.resp_code} on a full pool, expected OKAY"
                )
                continue
            ack = 0
            for _c in range(32):
                await RisingEdge(cocotb.top.clk_i)
                await ReadOnly()
                raw = cocotb.top.pool_edn_ack_o.value
                if not raw.is_resolvable:
                    raise AssertionError(f"{chk} FAIL: pool_edn_ack_o X/Z during leftover wait")
                ack |= int(raw)
            await RisingEdge(cocotb.top.clk_i)
            nxt = pool_level(await pool.status())
            if (not ack) and nxt == last and nxt < FIFO_DEPTH:
                return nxt
        raise AssertionError(
            f"{chk} FAIL: EDN acks did not stop with pool not full after EDN_ENABLE=0"
        )

    async def _capture_pool_beats(self) -> None:
        """Record every 32-bit EDN beat the pool accepts, in order.

        The pool packs two native EDN beats into each 64-bit word. This record
        is the reference CHK-HALF-READ grades a popped word against. It reads
        the accepted ``pool_edn_*`` observation ports and drives nothing.
        """
        top = cocotb.top
        while True:
            await RisingEdge(top.clk_i)
            await ReadOnly()
            req, ack = top.pool_edn_req_o.value, top.pool_edn_ack_o.value
            if not (req.is_resolvable and ack.is_resolvable):
                continue
            if int(req) and int(ack):
                bus = top.pool_edn_bus_o.value
                if not bus.is_resolvable:
                    raise AssertionError(
                        "CHK-POP-DATA FAIL: pool_edn_bus_o X/Z on an accepted pool EDN beat"
                    )
                self._pool_beats.append(int(bus) & 0xFFFF_FFFF)

    def _pair_index(self, word: int) -> list[tuple[int, bool]]:
        """Each (i, hi_first) where ``word`` packs captured beats i and i+1."""
        beats = self._pool_beats
        hits = []
        for i in range(len(beats) - 1):
            lo_first = (beats[i + 1] << 32) | beats[i]
            hi_first = (beats[i] << 32) | beats[i + 1]
            if word == lo_first:
                hits.append((i, False))
            if word == hi_first:
                hits.append((i, True))
        return hits

    def _check_pop_word(self, label: str, word: int) -> None:
        """CHK-POP-DATA: ``word`` is the next packed word of the captured beats.

        The pool packs two EDN beats per 64-bit word in arrival order; the packing
        order (which beat is high) is the one CHK-HALF-READ found. The cursor then
        moves two beats.
        """
        i = self._pop_next
        nxt = self._pool_beats[i : i + 2]
        assert len(nxt) == 2, (
            f"CHK-POP-DATA FAIL: {label} 0x{word:016x} has no captured beats at index {i} "
            f"({len(self._pool_beats)} captured)"
        )
        want = (nxt[0] << 32) | nxt[1] if self._pop_hi_first else (nxt[1] << 32) | nxt[0]
        assert word == want, (
            f"CHK-POP-DATA FAIL: {label} returned 0x{word:016x}, expected the next packed "
            f"word 0x{want:016x} (beats {i}, {i + 1})"
        )
        self._pop_next = i + 2

    async def _check_half_reads(self, pool: SepEntropyPool) -> None:
        """CHK-HALF-READ: a 32-bit beat at a register's upper word is refused.

        ``sep_entropy_pool.rdl`` gives every register ``accesswidth = 64``. The
        refused read must return RDATA=0, must not pop, and must not disturb the
        FIFO: the 64-bit pop after it returns the word that follows the pop
        before it in the captured EDN beat stream.
        """
        level0 = pool_level(await pool.status())
        assert level0 >= 3, f"CHK-HALF-READ FAIL: precondition needs >=3 pool words, level={level0}"
        before = await pool.access(POOL_POP)
        assert before.resp_code == RESP_OKAY, (
            f"CHK-HALF-READ FAIL: pre-half pop resp={before.resp_code}"
        )
        level1 = pool_level(await pool.status())
        assert level1 == level0 - 1, f"pre-half pop level {level0} -> {level1}"
        hits = self._pair_index(before.rdata)
        assert len(hits) == 1, (
            f"CHK-HALF-READ FAIL: popped word 0x{before.rdata:016x} matches {len(hits)} "
            f"adjacent pairs of the {len(self._pool_beats)} captured pool EDN beats, "
            f"expected exactly one"
        )
        idx, hi_first = hits[0]
        mon = self.env.axi_monitor
        half_ar: list[int] = []
        mon.open_error_rdata_window()
        try:
            for label, addr in HALF_UPPER:
                ar_task = cocotb.start_soon(_capture_ar_at(addr))
                half = await pool.access(addr, expect_error=True, nbytes=4)
                ar = take_handshake(ar_task)
                # AxSIZE 2 is a 4-byte beat (AMBA IHI 0022E, A3.4.1), so the refusal
                # graded below answers a 32-bit read and not a wider one.
                assert ar is not None and ar["addr"] == addr and ar["size"] == 2, (
                    f"CHK-HALF-READ FAIL: {label} upper-word read presented AR={ar}, "
                    f"expected addr=0x{addr:08x} size=2"
                )
                half_ar.append(ar["size"])
                assert half.resp_code == RESP_SLVERR and half.rdata == 0 and not half.timed_out, (
                    f"CHK-HALF-READ FAIL: 32-bit read of the {label} upper word "
                    f"0x{addr:08x} resp={half.resp_code} rdata=0x{half.rdata:x} "
                    f"timed_out={half.timed_out}, expected SLVERR + RDATA=0"
                )
                level = pool_level(await pool.status())
                assert level == level1, (
                    f"CHK-HALF-READ FAIL: 32-bit read of the {label} upper word "
                    f"changed fifo_level {level1} -> {level}; a refused read popped"
                )
        finally:
            mon.close_error_rdata_window()
        after = await pool.access(POOL_POP)
        assert after.resp_code == RESP_OKAY, f"post-half pop resp={after.resp_code}"
        nxt = self._pool_beats[idx + 2 : idx + 4]
        assert len(nxt) == 2, "CHK-HALF-READ FAIL: no captured beats after the pre-half word"
        want = (nxt[0] << 32) | nxt[1] if hi_first else (nxt[1] << 32) | nxt[0]
        assert after.rdata == want, (
            f"CHK-HALF-READ FAIL: 64-bit pop after the refused half reads returned "
            f"0x{after.rdata:016x}, expected the next packed word 0x{want:016x}"
        )
        level2 = pool_level(await pool.status())
        assert level2 == level1 - 1, f"CHK-HALF-READ FAIL: post-half pop level {level1} -> {level2}"
        # CHK-POP-DATA continues from here: the next pop packs beats idx + 4, idx + 5.
        self._pop_next = idx + 4
        self._pop_hi_first = hi_first
        self.logger.info(
            "CHK-HALF-READ PASS: %d 32-bit upper-word reads (%s, arsize=%s) -> SLVERR "
            "RDATA=0, fifo_level held at %d; the next 64-bit pop returned 0x%016x, the word "
            "after 0x%016x in the captured EDN stream (beat %d, %s)",
            len(HALF_UPPER),
            ",".join(f"0x{a:08x}" for _l, a in HALF_UPPER),
            ",".join(map(str, half_ar)),
            level1,
            after.rdata,
            before.rdata,
            idx,
            "first beat high" if hi_first else "first beat low",
        )

    def _level_pair(self, graded0: int, cls: str, before: int, after: int, leg: str) -> None:
        """CHK-POOL-LEVEL-STEP for a queued leg: one new graded pair of ``cls``."""
        last = self._step.last
        if self._step.graded != graded0 + 1 or last != (cls, before, after):
            raise AssertionError(
                f"CHK-POOL-LEVEL-STEP FAIL: queued {leg} leg pair {last}, expected one new "
                f"graded pair ({cls}, {before}, {after}) (graded {graded0} -> {self._step.graded})"
            )
        self.logger.info(
            "CHK-POOL-LEVEL-STEP PASS: queued %s leg, fifo_level %d -> %d, no pool EDN beat between",
            leg,
            before,
            after,
        )

    def _queued_ctrl(self, part: str, watch: _PoolHsWatch, req: str, rsp: str, n: int) -> None:
        self.logger.info(
            "CTRL-POOL-QUEUED seen: part=%s issued=%d %s_queued_clocks=%d hs=%s",
            part,
            n,
            req,
            watch.queued[req],
            watch.hs,
        )
        self.logger.info(
            "INFO-POOL-QUEUED-WAIT: part=%s %s_wait_clocks=%d", part, rsp, watch.resp_wait[rsp]
        )

    def _queued_resp(self, part: str, watch: _PoolHsWatch, req: str, rsp: str, n: int, got: int):
        """The tap and master counts of CHK-POOL-QUEUED-RESP for one leg."""
        bad = []
        if watch.hs[req] != n or watch.hs[rsp] != n:
            bad.append(f"tap {req}={watch.hs[req]} {rsp}={watch.hs[rsp]}, expected {n} each")
        if got != n:
            bad.append(f"master got {got} of {n} responses in {QUEUE_WAIT_CAP} clocks")
        if watch.drops:
            bad.append(f"{rsp.upper()}VALID fell before its ready at clocks {watch.drops[:4]}")
        if watch.unknown:
            bad.append(f"tap X/Z on {watch.unknown} samples")
        if bad:
            raise AssertionError(f"CHK-POOL-QUEUED-RESP FAIL: part={part} " + "; ".join(bad))

    async def _write_data_walk(
        self, pool: _LevelStepPool, cfg: SepEntropyPoolCfg, level: int
    ) -> None:
        """CHK-WRITE-DATA-WALK: refused 64-bit writes of every data lane value.

        The pool is read-only: a write to any offset answers BRESP=SLVERR and
        changes no state (hw/sys/sep/doc/entropy_pool.adoc:38-39,
        hw/sys/sep/doc/fabric.adoc:59). All-ones then all-zeros move every WDATA
        bit both ways; the seeded words follow. CTRL-WRITE-DATA-WALK takes the
        word from the W handshake on the DUT port, so a lost or altered beat
        shows that the stimulus did not reach the DUT.
        """
        rng = SepSeededRng(self.random_seed() ^ WRITE_DATA_SALT)
        cells = (POOL_STATUS, POOL_IRQ_CAUSE, POOL_POP) + tuple(
            POOL_STATUS + off for off in cfg.unmapped_offs
        )
        words = [WORD_ONES, 0] + [rng.getrandbits(64) for _ in range(WRITE_DATA_DRAWS)]
        for word in words:
            addr = rng.choice(cells)
            beat = cocotb.start_soon(_capture_w_beat())
            wr = await pool.access(addr, lsu=True, write=True, wdata=word, expect_error=True)
            seen = take_handshake(beat)
            assert wr.resp_code == RESP_SLVERR and not wr.timed_out, (
                f"CHK-WRITE-DATA-WALK FAIL: write @0x{addr:08x} data 0x{word:016x} "
                f"resp={wr.resp_code} timed_out={wr.timed_out}, expected SLVERR"
            )
            st = await pool.status_access(lsu=True)
            assert st.resp_code == RESP_OKAY, f"pool status resp={st.resp_code}, expected OKAY"
            after = pool_level(st.rdata)
            assert after == level, (
                f"CHK-WRITE-DATA-WALK FAIL: write @0x{addr:08x} data 0x{word:016x} "
                f"moved fifo_level {level} -> {after}, expected unchanged"
            )
            assert seen == (word, STRB_ALL), (
                f"CTRL-WRITE-DATA-WALK FAIL: write @0x{addr:08x} of 0x{word:016x} showed "
                f"W (data, strb)={seen} at the s_axi handshake, expected "
                f"(0x{word:016x}, 0x{STRB_ALL:x})"
            )
        self.logger.info(
            "CTRL-WRITE-DATA-WALK PASS: %d 64-bit writes showed their word with strobe 0x%x "
            "at the s_axi W handshake",
            len(words),
            STRB_ALL,
        )
        self.logger.info(
            "CHK-WRITE-DATA-WALK PASS: %d 64-bit writes (all-ones, all-zeros, %d seeded) "
            "returned SLVERR, fifo_level unchanged (%d)",
            len(words),
            WRITE_DATA_DRAWS,
            level,
        )

    async def _lsu_id_leg(self, pool: _LevelStepPool, level: int) -> None:
        """CTRL-POOL-ID-TOP and CHK-POOL-ID-ECHO part=s_axi at a fixed ``level``.

        A STATUS read and a write go out on s_axi with a seeded AxID whose top
        bit is 1, then a STATUS read and a write with a seeded nonzero AxID whose
        top bit is 0. Each response ID must equal its AxID (IHI 0022E A5.2;
        fabric.adoc:21-23).
        """
        rng = SepSeededRng(self.random_seed() ^ LSU_ID_SALT)
        width = len(cocotb.top.s_axi_arid)
        msb = 1 << (width - 1)
        plan = []
        for half in ("top1", "top0"):
            for write in (False, True):
                axid = rng.randrange(msb, 1 << width) if half == "top1" else rng.randrange(1, msb)
                plan.append((half, write, axid))
        seen: list[tuple[str, str, int, int, int, int | None]] = []
        for half, write, axid in plan:
            ch = "aw" if write else "ar"
            a_task = cocotb.start_soon(_capture_id_at(ch, POOL_STATUS))
            seq = await pool.status_access(lsu=True, write=write, expect_error=write, axi_id=axid)
            pin = take_handshake(a_task)
            if seq.timed_out or seq.resp_id != axid:
                raise AssertionError(
                    f"CHK-POOL-ID-ECHO FAIL: part=s_axi {ch} {half} AxID={axid} "
                    f"response ID={seq.resp_id} timed_out={seq.timed_out}, expected {axid}"
                )
            want_resp = RESP_SLVERR if write else RESP_OKAY
            assert seq.resp_code == want_resp, (
                f"CHK-POOL-ID-ECHO FAIL: part=s_axi {ch} {half} AxID={axid} "
                f"resp={seq.resp_code}, expected {want_resp}"
            )
            got = None if write else pool_level(seq.rdata)
            assert got is None or got == level, (
                f"CHK-POOL-ID-ECHO FAIL: part=s_axi {ch} {half} AxID={axid} STATUS "
                f"fifo_level={got}, expected {level}"
            )
            seen.append((ch, half, axid, -1 if pin is None else pin, seq.resp_code, got))
        log = " ".join(
            f"{ch}:{half}:id={axid}:pin={pin}:resp={resp}" + ("" if lv is None else f":level={lv}")
            for ch, half, axid, pin, resp, lv in seen
        )
        for ch, half, axid, pin, _resp, _lv in seen:
            if pin != axid or bool(pin & msb) != (half == "top1"):
                raise AssertionError(
                    f"CTRL-MISSING POOL-ID-TOP: {ch} {half} AxID={axid} showed {pin} at the "
                    f"s_axi handshake, expected AxID[{width - 1}]={int(half == 'top1')} ({log})"
                )
        self.logger.info(
            "CTRL-POOL-ID-TOP seen: s_axi AxID[%d] 1 then 0 on AR and AW (%s)", width - 1, log
        )
        self.logger.info(
            "CHK-POOL-ID-ECHO PASS: part=s_axi %d accesses, each response ID equal to its "
            "AxID, reads OKAY with fifo_level %d, writes SLVERR (%s)",
            len(seen),
            level,
            log,
        )

    async def _queued_writes(self, pool: _LevelStepPool, drv, level: int) -> None:
        """Writes with W late and BREADY held: CTRL-POOL-QUEUED, CHK-POOL-QUEUED-RESP.

        Three writes go out with W held until an AW waits at the pool port; then
        W and BREADY are released in turn. The FIFO drain on the same master is stopped by the caller and EDN is
        disabled, so the tap sees only these writes and the level cannot move.
        """
        chans = drv.channels
        w_chan, b_chan = chans["w_delay"], chans["b_ready_delay"]
        graded0 = self._step.graded
        watch = _PoolHsWatch().start()
        w_chan.pause = True
        b_chan.pause = True
        try:
            cells = QUEUED_WRITE_CELLS
            evs = [drv.init_write(addr, 0xFFFF, awid=0) for addr in cells]
            await watch.wait_for(lambda: watch.queued["aw"] > 0, "part=write AWVALID queued")
            await ClockCycles(cocotb.top.clk_i, QUEUE_HOLD)
            w_chan.pause = False
            await ClockCycles(cocotb.top.clk_i, QUEUE_HOLD)
            b_chan.pause = False
            got = await _wait_events(evs, QUEUE_WAIT_CAP)
            await ClockCycles(cocotb.top.clk_i, 2)
        finally:
            w_chan.pause = False
            b_chan.pause = False
            watch.stop()
        n = len(evs)
        self._queued_ctrl("write", watch, "aw", "b", n)
        self._queued_resp("write", watch, "aw", "b", n, got)
        resps = [worst_resp(ev.data.resp) for ev in evs]
        if any(r != RESP_SLVERR for r in resps):
            raise AssertionError(
                f"CHK-POOL-QUEUED-RESP FAIL: part=write bresp={resps}, expected SLVERR each"
            )
        self._step.note_queued(True, 0)
        st = await pool.status()
        self._level_pair(graded0, "write", level, pool_level(st), "write")
        self.logger.info(
            "CHK-POOL-QUEUED-RESP PASS: part=write %d AW, %d B on the tap, %d master responses, "
            "bresp=%s, level %d kept",
            watch.hs["aw"],
            watch.hs["b"],
            got,
            resps,
            level,
        )

    async def _queued_reads(self, pool: _LevelStepPool, level: int) -> None:
        """DATA reads with RREADY held at ``level`` 1 or 2.

        Four reads go out, and reads are added until an AR waits at the pool
        port with an earlier read unanswered.
        The reads share ID 0, so their R beats return in issue order (AMBA AXI
        IHI 0022E, transaction identifiers and ordering): the first ``level`` pop
        the next packed words with OKAY and the rest find the pool empty and
        answer SLVERR. The empty-read data is not graded. ESRC and EDN are
        disabled; the FIFO drain on the same master is stopped for the leg.
        """
        drv = self.env.axi_agent.driver.axi.driver
        r_chan = drv.channels["r_ready_delay"]
        graded0 = self._step.graded
        await self.stop_fifo_drain()
        watch = _PoolHsWatch().start()
        r_chan.pause = True
        try:
            evs = [drv.init_read(POOL_POP, arid=0) for _ in range(QUEUED_READS)]

            def seen() -> bool:
                return watch.queued["ar"] > 0

            await _issue_until(evs, lambda _i: drv.init_read(POOL_POP, arid=0), seen)
            if not seen():
                watch.missing(f"part=read ARVALID queued after {len(evs)} reads")
            await ClockCycles(cocotb.top.clk_i, QUEUE_HOLD)
            r_chan.pause = False
            got = await _wait_events(evs, QUEUE_WAIT_CAP)
            await ClockCycles(cocotb.top.clk_i, 2)
        finally:
            r_chan.pause = False
            watch.stop()
        self.start_fifo_drain()
        n = len(evs)
        self._queued_ctrl("read", watch, "ar", "r", n)
        self._queued_resp("read", watch, "ar", "r", n, got)
        resps = [worst_resp(ev.data.resp) for ev in evs]
        want = [RESP_OKAY] * level + [RESP_SLVERR] * (n - level)
        if resps != want:
            raise AssertionError(
                f"CHK-POOL-QUEUED-RESP FAIL: part=read rresp={resps} at level {level}, "
                f"expected {want}"
            )
        words = [int.from_bytes(bytes(ev.data.data), "little") for ev in evs[:level]]
        for i, word in enumerate(words):
            self._check_pop_word(f"queued read[{i}]", word)
        self._step.note_queued(False, level)
        st = await pool.status()
        self._level_pair(graded0, "pop", level, pool_level(st), "read")
        self.logger.info(
            "CHK-POOL-QUEUED-RESP PASS: part=read %d AR, %d R on the tap, %d master responses, "
            "rresp=%s at level %d, OKAY words %s each the next packed word",
            watch.hs["ar"],
            watch.hs["r"],
            got,
            resps,
            level,
            ",".join(f"0x{w:016x}" for w in words),
        )

    async def _attr_access(self, label: str, shape: tuple, draw: dict, *, write: bool):
        """One attribute-leg access on m_axi; returns the sequence and the AW/AR and W beats.

        ``shape`` is (addr, nbytes, size, burst, graded, wdata).
        """
        addr, nbytes, size, burst, graded, wdata = shape
        a_task = cocotb.start_soon(
            _capture_beat("aw" if write else "ar", (*ATTR_FIELDS, "addr", "len", "size", "burst"))
        )
        w_task = cocotb.start_soon(_capture_beat("w", ("strb", "user"))) if write else None
        attrs = {k: draw[k] for k in ("lock", "cache", "qos", "region")}
        if write:
            attrs["wuser"] = draw["wuser"]
        seq = SepAxiAccessSeq(
            f"pool_attr_{'wr' if write else 'rd'}_{label}",
            op=SepAxiOp.WRITE if write else SepAxiOp.READ,
            addr=addr,
            wdata=wdata,
            length=nbytes,
            size=size,
            burst=burst,
            expect_error=write,
            allow_ungraded_read_resp=not write and not graded,
            axi_id=draw["id"],
            user=draw["user"],
            prot=draw["prot"],
            attrs=attrs,
        )
        await self.start_ext_seq(seq)
        return seq, take_handshake(a_task), take_handshake(w_task) if write else None

    async def _attribute_leg(self, pool: _LevelStepPool, level: int, rng: SepSeededRng) -> None:
        """CTRL-POOL-ATTR, CHK-POOL-ATTR-READ/-WRITE, -EXCL-SAME, -ID-ECHO at a fixed ``level``.

        The accesses go out on the SMN inbound master (m_axi) through the inbound
        filter entries of ``_inbound_pool_legs``. EDN is disabled, so no fill can
        enter. The all-ones access comes first and the all-zeros access last in
        each direction, so every attribute bit but AxLOCK is 1 and then 0 at the
        m_axi port on every seed; the first two seeded reads and the top-offset
        write are exclusive. The INCR bursts draw a modifiable AxCACHE, which the
        bridge may split into single beats for the pool register decoder.
        """
        if level < 1:
            raise AssertionError(
                f"CTRL-MISSING POOL-ATTR: fixed level {level}; a DATA pop moves "
                f"fifo_level only from a nonzero level"
            )
        widths = _attr_widths()
        ones, zero = _attr_fill(widths, True), _attr_fill(widths, False)
        top_off = window("EPOOL").size - 8
        # (label, (addr, nbytes, size, burst, graded, wdata), draw). Only an aligned
        # full-width single beat carries AxLOCK 1 (IHI 0022E A7.2.4 exclusive rules).
        reads = [("ones", (POOL_STATUS, 8, None, None, True, 0), ones)]
        for i in range(ATTR_SEEDED_READS):
            addr = (POOL_STATUS, POOL_IRQ_CAUSE)[i % 2]
            draw = _attr_draw(rng, widths, lock=1 if i < 2 else None)
            reads.append((f"seed{i}", (addr, 8, None, None, True, 0), draw))
        for label, shape in (
            ("unaligned", (POOL_STATUS + 3, 5, None, None, False, 0)),
            ("fixed-len3", (POOL_STATUS, 32, None, BURST_FIXED, False, 0)),
            ("wrap-len1", (POOL_STATUS, 16, None, BURST_WRAP, False, 0)),
            ("incr-len1", (POOL_STATUS, 16, None, BURST_INCR, False, 0)),
        ):
            draw = _attr_draw(rng, widths, lock=0, modifiable=shape[3] == BURST_INCR)
            reads.append((label, shape, draw))
        reads.append(("zero", (POOL_STATUS, 8, None, None, True, 0), zero))
        writes = [("ones", (POOL_STATUS, 8, None, None, True, (1 << 64) - 1), ones)]
        for label, addr, nbytes, size, burst, lock in (
            ("unaligned", POOL_STATUS + 3, 5, None, None, 0),
            ("upper-lanes", POOL_IRQ_CAUSE + 4, 4, None, None, 0),
            ("byte", POOL_POP + 5, 1, 0, None, 0),
            ("half", POOL_STATUS + 2, 2, 1, None, 0),
            ("top-offset", POOL_STATUS + top_off, 8, None, None, 1),
            ("fixed-len3", POOL_STATUS, 32, None, BURST_FIXED, 0),
            ("wrap-len1", POOL_STATUS, 16, None, BURST_WRAP, 0),
            ("incr-len2", POOL_STATUS, 24, None, BURST_INCR, 0),
        ):
            wdata = rng.getrandbits(8 * nbytes)
            shape = (addr, nbytes, size, burst, True, wdata)
            draw = _attr_draw(rng, widths, lock=lock, modifiable=burst == BURST_INCR)
            writes.append((label, shape, draw))
        writes.append(("zero", (POOL_STATUS, 8, None, None, True, 0), zero))

        graded0 = self._step.graded
        seen: dict[str, set] = {
            k: set()
            for k in (
                "ar_len",
                "aw_len",
                "ar_burst",
                "aw_burst",
                "aw_size",
                "ar_lsb",
                "aw_lsb",
                "wstrb",
                "id",
                "incr_modifiable",
            )
        }
        attr_reads: list[str] = []
        obs: list[str] = []
        excl: list[tuple[str, int]] = []
        mon = self.env.ext_axi_monitor
        mon.open_error_rdata_window()
        try:
            for write, plan in ((False, reads), (True, writes)):
                ch = "aw" if write else "ar"
                for label, shape, draw in plan:
                    run = functools.partial(self._attr_access, label, shape, draw, write=write)
                    (seq, a, w), pre, post = await self._edge.around(run)
                    addr = shape[0]
                    want = {f: draw[f] for f in ATTR_FIELDS} | {"addr": addr}
                    if (
                        a is None
                        or any(a[f] != v for f, v in want.items())
                        or (write and (w is None or w["user"] != draw["wuser"]))
                    ):
                        raise AssertionError(
                            f"CTRL-MISSING POOL-ATTR: {ch} {label} presented {a} W={w}, "
                            f"expected {want} wuser={draw['wuser'] if write else None}"
                        )
                    if a["lock"] and a["cache"] & 0b1100:
                        raise AssertionError(
                            f"CTRL-MISSING POOL-ATTR: {ch} {label} exclusive with Cacheable "
                            f"AxCACHE=0b{a['cache']:04b}; an exclusive access has AxCACHE[3:2] 0 "
                            f"(IHI 0022E A7.2.4)"
                        )
                    seen[f"{ch}_len"].add(a["len"])
                    seen[f"{ch}_burst"].add(a["burst"])
                    seen[f"{ch}_lsb"].add(a["addr"] & 3)
                    seen["id"].add(a["id"])
                    if a["burst"] == BURST_INCR and a["len"] > 0 and a["cache"] & 0b0010:
                        seen["incr_modifiable"].add(ch)
                    if write:
                        seen["aw_size"].add(a["size"])
                        seen["wstrb"].add(w["strb"])
                    # RID / BID return the AxID of the request (IHI 0022E A5.2;
                    # fabric.adoc:21-23, the bridge keeps the IDs).
                    want_id = draw["id"]
                    if seq.timed_out or seq.resp_id != want_id:
                        raise AssertionError(
                            f"CHK-POOL-ID-ECHO FAIL: {ch} {label} AxID={draw['id']} "
                            f"response ID={seq.resp_id} timed_out={seq.timed_out}, "
                            f"expected {want_id}"
                        )
                    if write:
                        # Any write terminates with BRESP=SLVERR (entropy_pool.adoc:38-39).
                        want_resp = RESP_SLVERR
                        if seq.resp_code != want_resp:
                            raise AssertionError(
                                f"CHK-POOL-ATTR-WRITE FAIL: {label} write @0x{addr:08x} "
                                f"len={a['len']} size={a['size']} burst={a['burst']} "
                                f"strb=0x{w['strb']:02x} "
                                f"bresp={seq.resp_code}, expected {want_resp}"
                            )
                        continue
                    if not shape[4]:
                        obs.append(f"{label}:resp={seq.resp_code} rdata=0x{seq.rdata:x}")
                        continue
                    # STATUS and IRQ_CAUSE are non-destructive 64-bit reads
                    # (entropy_pool.adoc:34, 40-41). IHI 0022E A7.2.5: an exclusive
                    # read answers OKAY from a slave without exclusive support and
                    # EXOKAY from one with it. EXOKAY is an exclusive-access response
                    # only (IHI 0022E A3.4.4), so a normal read must answer OKAY.
                    codes = (RESP_OKAY, RESP_EXOKAY) if draw["lock"] else (RESP_OKAY,)
                    if seq.resp_code not in codes:
                        raise AssertionError(
                            f"CHK-POOL-ATTR-READ FAIL: {label} read @0x{addr:08x} {want} "
                            f"resp={seq.resp_code}, expected one of {codes}"
                        )
                    if draw["lock"]:
                        excl.append((label, seq.resp_code))
                    if addr == POOL_STATUS:
                        want_level = level
                        got = pool_level(seq.rdata)
                        if got != want_level:
                            raise AssertionError(
                                f"CHK-POOL-ATTR-READ FAIL: {label} STATUS read {want} "
                                f"fifo_level={got}, expected {want_level}"
                            )
                        self._edge.grade(seq.rdata, pre, post)
                    attr_reads.append(f"{label}@0x{addr & 0xFF:02x}:resp={seq.resp_code}")
        finally:
            mon.close_error_rdata_window()
        reach = (
            {1, 3} <= seen["ar_len"]
            and {1, 2, 3} <= seen["aw_len"]
            and {BURST_FIXED, BURST_INCR, BURST_WRAP} <= seen["ar_burst"] & seen["aw_burst"]
            and {0, 1, 3} <= seen["aw_size"]
            and 3 in seen["ar_lsb"]
            and {1, 2, 3} <= seen["aw_lsb"]
            and any(s != 0xFF for s in seen["wstrb"])
            and {"ar", "aw"} <= seen["incr_modifiable"]
        )
        summary = ", ".join(f"{k}={sorted(v)}" for k, v in seen.items())
        if not reach:
            raise AssertionError(
                f"CTRL-MISSING POOL-ATTR: walk shapes not all presented ({summary})"
            )
        self.logger.info(
            "CTRL-POOL-ATTR seen: %d reads, %d writes, %s", len(reads), len(writes), summary
        )
        excl_log = " ".join(f"{lb}:resp={c}" for lb, c in excl)
        if len(excl) < 2:
            raise AssertionError(
                f"CTRL-MISSING POOL-ATTR: {len(excl)} exclusive read(s) ({excl_log}), "
                f"expected at least 2"
            )
        excl_codes = {c for _lb, c in excl}
        if len(excl_codes) != 1:
            raise AssertionError(
                f"CHK-POOL-EXCL-SAME FAIL: exclusive reads answered {excl_log}, "
                f"expected one code for all"
            )
        self.logger.info(
            "CHK-POOL-ATTR-READ PASS: %d single-beat aligned reads with drawn attributes "
            "(%s), each OKAY or, when exclusive, OKAY or EXOKAY; each STATUS fifo_level %d",
            len(attr_reads),
            ",".join(attr_reads),
            level,
        )
        self.logger.info(
            "CHK-POOL-EXCL-SAME PASS: %d exclusive reads each answered resp=%d (%s)",
            len(excl),
            next(iter(excl_codes)),
            excl_log,
        )
        self.logger.info(
            "CHK-POOL-ATTR-WRITE PASS: %d writes (%s) answered BRESP=SLVERR each",
            len(writes),
            ",".join(label for label, _s, _d in writes),
        )
        self.logger.info(
            "CHK-POOL-ID-ECHO PASS: %d accesses, each response ID equal to its AxID (ids %s)",
            len(reads) + len(writes),
            sorted(seen["id"]),
        )
        self.logger.info("INFO-POOL-ATTR-READ %s", " ".join(obs))
        self.logger.info("INFO-POOL-EXCL-RESP %s chk=CHK-POOL-EXCL-SAME", excl_log)
        self._step.note_queued(True, 0)
        st = await pool.status()
        self._level_pair(graded0, "write", level, pool_level(st), "attribute")

    async def _inbound_pool_legs(self, pool: _LevelStepPool, level: int) -> None:
        """The attribute and backpressure legs on the SMN inbound master (m_axi).

        The inbound path reaches the pool (hw/sys/sep/doc/fabric.adoc:67-75,
        memory_map.adoc:114-116). The inbound filter blocks by default and matches
        AxPROT[1] by equality (hw/ip/axi_filter/doc/index.adoc:57-63), so entries 0
        and 1 open the pool page for non-secure and secure requests, single beats and
        bursts. The rules are programmed from s_axi, and every entry is disabled after
        the legs.
        """
        rng = SepSeededRng(self.random_seed() ^ ATTR_STREAM)
        filt = SepInboundFilter(self)
        end = POOL_BASE + window("EPOOL").size - 1
        await filt.disable_all()
        try:
            for entry, ns in ((0, True), (1, False)):
                await filt.program_rule(
                    SepInboundFilterCfg(entry=entry, allow_addr=POOL_BASE),
                    read_allowed=True,
                    write_allowed=True,
                    allow_burst=True,
                    end_addr=end,
                    expect_page_widen=True,
                    allow_ns=ns,
                )
            self.logger.info(
                "inbound filter entries 0 (NS) and 1 (secure) allow m_axi r+w on 0x%08x..0x%08x",
                POOL_BASE,
                end,
            )
            await self._attribute_leg(pool, level, rng)
            ext = self.env.ext_axi_agent.driver.axi.driver
            await self._backpressure(pool, ext, level, rng, write=True)
            await self._backpressure(pool, ext, level, rng, write=False)
        finally:
            await filt.disable_all()

    async def _backpressure(
        self, pool: _LevelStepPool, drv, level: int, rng: SepSeededRng, *, write: bool
    ) -> None:
        """CTRL-POOL-BACKPRESSURE and CHK-POOL-QUEUED-RESP part bp-write or bp-read.

        On the m_axi master ``drv``, BREADY (RREADY) is held while writes (STATUS
        reads) go out one every QUEUE_STEP clocks, each on the next ID of a rotation
        over BP_IDS seeded nonzero IDs, until a B (R) waits at the pool port with
        its ready low.
        """
        req, rsp = ("aw", "b") if write else ("ar", "r")
        part = "bp-write" if write else "bp-read"
        chan = drv.channels["b_ready_delay" if write else "r_ready_delay"]
        free = list(range(1, 1 << len(cocotb.top.m_axi_arid)))
        rot = [free.pop(rng.randrange(0, len(free))) for _ in range(BP_IDS)]
        ids: list[int] = []

        def issue(i: int):
            axid = rot[i % BP_IDS]
            ids.append(axid)
            if write:
                return drv.init_write(POOL_STATUS, 0xFFFF, awid=axid)
            return drv.init_read(POOL_STATUS, arid=axid)

        graded0 = self._step.graded
        watch = _PoolHsWatch().start()

        def waiting() -> bool:
            return watch.resp_wait[rsp] > 0

        chan.pause = True
        try:
            pre = await self._edge.sample(IRQ_FILL_STALL)
            evs = [issue(0)]
            await _issue_until(evs, issue, waiting)
            if not waiting():
                raise AssertionError(
                    f"CTRL-MISSING POOL-BACKPRESSURE: part={part} no {rsp.upper()}VALID waited "
                    f"with its ready low at the pool port after {len(evs)} requests on IDs "
                    f"{sorted(set(ids))} (hs={watch.hs})"
                )
            await ClockCycles(cocotb.top.clk_i, QUEUE_HOLD)
            chan.pause = False
            got = await _wait_events(evs, QUEUE_WAIT_CAP)
            post = await self._edge.sample(IRQ_FILL_STALL)
            await ClockCycles(cocotb.top.clk_i, 2)
        finally:
            chan.pause = False
            watch.stop()
        n = len(evs)
        self.logger.info(
            "CTRL-POOL-BACKPRESSURE seen: part=%s issued=%d ids=%s %s_wait_clocks=%d",
            part,
            n,
            sorted(set(ids)),
            rsp,
            watch.resp_wait[rsp],
        )
        self._queued_resp(part, watch, req, rsp, n, got)
        resps = [worst_resp(ev.data.resp) for ev in evs]
        if write:
            # Any write terminates with BRESP=SLVERR (entropy_pool.adoc:38-39).
            want = RESP_SLVERR
            if any(r != want for r in resps):
                raise AssertionError(
                    f"CHK-POOL-QUEUED-RESP FAIL: part={part} bresp={resps}, expected {want} each"
                )
            self._step.note_queued(True, 0)
            levels: list[int] = []
        else:
            # STATUS is a non-destructive read of fifo_level (entropy_pool.adoc:34-35).
            want_resp, want = RESP_OKAY, level
            words = [int.from_bytes(bytes(ev.data.data), "little") for ev in evs]
            levels = [pool_level(st) for st in words]
            if any(r != want_resp for r in resps) or any(lv != want for lv in levels):
                raise AssertionError(
                    f"CHK-POOL-QUEUED-RESP FAIL: part={part} rresp={resps} fifo_level={levels}, "
                    f"expected resp {want_resp} and level {want} each"
                )
            # Every read of the batch lies between the two [37] samples.
            for st in words:
                self._edge.grade(st, pre, post)
        st = await pool.status()
        self._level_pair(graded0, "write" if write else "status", level, pool_level(st), part)
        self.logger.info(
            "CHK-POOL-QUEUED-RESP PASS: part=%s %d %s, %d %s on the tap, %d master responses, "
            "resp=%s, STATUS fifo_level=%s, level %d kept",
            part,
            watch.hs[req],
            req.upper(),
            watch.hs[rsp],
            rsp.upper(),
            got,
            resps,
            levels or "-",
            level,
        )

    async def _wait_pool_low(
        self, pool: SepEntropyPool, expect: int, *, iters: int = FILL_POLL_CAP
    ) -> int:
        """Wait on the live pool_low flag, not on an occupancy threshold."""
        for _ in range(iters):
            st = await pool.status()
            level = pool_level(st)
            err = pool_flag(st, ST_POOL_ERROR)
            assert err == 0, f"CHK-POOL-FILL FAIL: pool_err set in status 0x{st:x}"
            if pool_flag(st, ST_POOL_LOW) == expect:
                return st
            self._fill_prev_level = level
            await ClockCycles(cocotb.top.clk_i, 20)
        raise AssertionError(
            f"CHK-POOL-FILL FAIL: status pool_low never became {expect} in {iters} "
            f"status polls (last level={level})"
        )

    async def _check_low_edge(self, st: int) -> int:
        """Aggregate [36] must follow the live status pool_low flag.

        Occupancy is not compared against a FIFO watermark. The flag-to-IRQ
        connection is what this check can fail.
        """
        level = pool_level(st)
        low = pool_flag(st, ST_POOL_LOW)
        assert await self._irq(IRQ_POOL_LOW) == low, (
            f"CHK-POOL-LOW-EDGE FAIL: aggregate [36] disagrees with status "
            f"pool_low={low} at level={level}"
        )
        self._edge_levels.append(level)
        self._edge_trace.append((level, low))
        return level

    async def run_scenario(self) -> None:
        self._edge_levels: list[int] = []
        # (level, pool_low) of every _check_low_edge read, and the last fill
        # poll level that still read pool_low 1.
        self._edge_trace: list[tuple[int, int]] = []
        self._fill_prev_level: int | None = None
        self._pool_beats: list[int] = []
        self._pop_next = 0
        self._pop_hi_first = False
        cfg = SepEntropyPoolCfg(self.random_seed())
        self.logger.info("entropy-pool aperture: %s", cfg.summary())

        await self.bring_up_no_cpu()
        pool = _LevelStepPool(self)
        self._edge = pool.edge = _StallEdge(self._irq)
        check_tap_width(cocotb.top.sep_ras_probe_o)
        self._ras_lines = RasChkLines(self.logger, self.random_seed())
        self._ras = SepBitWatch(
            cocotb.top.sep_ras_probe_o,
            {"entropy_fill_stall": ras_bit("entropy_fill_stall")},
            name="sep_ras",
        ).start()
        self._ack = SepBitWatch(
            cocotb.top.pool_edn_ack_o, name="pool_edn_ack", xz_fail=False
        ).start()
        self._ras_m0 = self._ras.mark()

        # [36] carries the STATUS pool_low flag at empty, before any fill.
        st0 = await pool.status()
        level0 = pool_level(st0)
        assert level0 == 0, f"CHK-POOL-LOW-HIGH FAIL: pool not empty at reset: status=0x{st0:x}"
        low0 = pool_flag(st0, ST_POOL_LOW)
        irq0 = await self._irq(IRQ_POOL_LOW)
        cause0 = await pool.irq_cause()
        self.logger.info(
            "INFO-POOL-LOW-EMPTY level=0 status=0x%x pool_low=%d irq36=%d cause=0x%x "
            "chk=CHK-POOL-LOW-HIGH,CHK-POOL-CAUSE-LOW",
            st0,
            low0,
            irq0,
            cause0,
        )
        assert irq0 == low0, (
            f"CHK-POOL-LOW-HIGH FAIL: [36]={irq0} at empty, STATUS pool_low={low0} "
            f"(status=0x{st0:x})"
        )
        self.logger.info(
            "CHK-POOL-LOW-HIGH PASS: [36]=%d equals STATUS pool_low at empty (status=0x%x)",
            irq0,
            st0,
        )
        # The control is the STATUS read before the IRQ_CAUSE read: a pool_low of 0
        # at empty leaves the cause bit ungradable, so the leaf fails on it.
        if low0 != 1:
            raise AssertionError(
                f"CTRL-MISSING POOL-CAUSE-LOW: STATUS pool_low={low0} at empty "
                f"(status=0x{st0:x}), so IRQ_CAUSE pool_low cannot be graded"
            )
        self.logger.info("CTRL-POOL-CAUSE-LOW seen: STATUS pool_low=1 at level 0")
        cause_low = pool_flag(cause0, CAUSE_POOL_LOW)
        assert cause_low == 1, (
            f"CHK-POOL-CAUSE-LOW FAIL: IRQ_CAUSE=0x{cause0:x} pool_low={cause_low} at "
            f"empty after STATUS pool_low=1 (status=0x{st0:x}), expected 1"
        )
        self.logger.info(
            "CHK-POOL-CAUSE-LOW PASS: IRQ_CAUSE=0x%x pool_low=1 at empty, STATUS=0x%x pool_low=1",
            cause0,
            st0,
        )
        self._step = _LevelStep(self._pool_beats)
        pool.step = self._step
        open_graded_window(TEST, self.logger)
        try:
            capture = await self._graded(pool, cfg, cause0)
        except BaseException:
            # A failure may resume from ReadOnly, where no value can be written.
            await NextTimeStep()
            close_graded_window(self.logger)
            raise
        close_graded_window(self.logger)

        capture.cancel()
        level_wr = await self._write_before_reset(pool)
        await self.stop_fifo_drain()
        await self.check_entropy_alerts_zero()
        assert self.drbg_sb.report(), (
            "CHK5_pool FAIL: sep_drbg_scoreboard report failed (CHK5_pool beat floor or CHK1..CHK4)"
        )
        self.logger.info("CHK5_pool PASS: observe-mode pool adapter beats reached the floor")
        await self._reset_after_write(pool, level_wr)
        self.logger.info("entropy-pool aperture ALL CHECKS PASS")

    async def _write_before_reset(self, pool: _LevelStepPool) -> int:
        """CTRL-POOL-WR-RESET and CHK-POOL-WR-RESET: a refused write to a non-empty pool.

        EDN and ESRC refill the pool to a level of at least 1 and are disabled
        again, so the level is fixed. A 64-bit write to STATUS answers
        BRESP=SLVERR and leaves fifo_level unchanged
        (hw/sys/sep/doc/entropy_pool.adoc:38-39). CTRL-POOL-WR-RESET: the tap
        ``entropy_pool_axi_hs_o`` shows one AW and one B handshake at the pool
        port for the write, so the write reached the pool. Returns the level.
        """
        await pool.enable_edn()
        await pool.enable_esrc()
        for _ in range(FILL_POLL_CAP):
            if pool_level(await pool.status()) >= 1:
                break
            await ClockCycles(cocotb.top.clk_i, 20)
        else:
            raise AssertionError(
                f"CTRL-MISSING POOL-WR-RESET: the pool did not refill in {FILL_POLL_CAP} "
                "status polls after the EDN and ESRC re-enable"
            )
        await pool.disable_edn()
        await pool.disable_esrc()
        level = await self._arm_not_full_no_ack(pool, "CTRL-POOL-WR-RESET")
        watch = _PoolHsWatch().start()
        try:
            wr = await pool.access(POOL_STATUS, write=True, wdata=WORD_ONES, expect_error=True)
            await ClockCycles(cocotb.top.clk_i, 2)
        finally:
            watch.stop()
        after = pool_level(await pool.status())
        if level < 1 or watch.hs["aw"] != 1 or watch.hs["b"] != 1:
            raise AssertionError(
                f"CTRL-MISSING POOL-WR-RESET: level={level} (expected >= 1), pool port "
                f"AW handshakes={watch.hs['aw']} B handshakes={watch.hs['b']} (expected 1 each)"
            )
        self.logger.info(
            "CTRL-POOL-WR-RESET seen: write @0x%08x took 1 AW and 1 B at the pool port, "
            "level %d before the cold reset",
            POOL_STATUS,
            level,
        )
        ok = wr.resp_code == RESP_SLVERR and not wr.timed_out and after == level
        detail = (
            f"write @0x{POOL_STATUS:08x} resp={wr.resp_code} timed_out={wr.timed_out} "
            f"fifo_level {level} -> {after}, expected SLVERR and the level unchanged"
        )
        if not ok:
            raise AssertionError(f"CHK-POOL-WR-RESET FAIL: {detail}")
        self.logger.info("CHK-POOL-WR-RESET PASS: %s", detail)
        return level

    async def _reset_after_write(self, pool: _LevelStepPool, level: int) -> None:
        """INFO-POOL-RESET-EMPTY: the pool after a cold reset, logged and not graded.

        ``rst_ni`` resets the local crossbar and the entropy pool
        (hw/sys/sep/doc/reset_controller.adoc:70-74). No text states the
        ``fifo_level`` after the reset, so the STATUS response and level and the
        DATA response after the pulse are logged only.
        """
        await self.pulse_rst_ni()
        st = await pool.access(POOL_STATUS, allow_timeout=True)
        pop = await pool.access(POOL_POP, allow_timeout=True)
        got = pool_level(st.rdata) if st.resp_code == RESP_OKAY else None
        self.logger.info(
            "INFO-POOL-RESET-EMPTY level_before=%d status_resp=%d status_timed_out=%s "
            "fifo_level=%s data_resp=%d data_timed_out=%s reason=post_reset_level_not_stated",
            level,
            st.resp_code,
            st.timed_out,
            got,
            pop.resp_code,
            pop.timed_out,
        )

    async def _graded(self, pool: _LevelStepPool, cfg: SepEntropyPoolCfg, cause0: int):
        """The graded window body: fill, refusals, stall, pops and drain to empty."""
        # Observe-mode CHK5_pool: this test owns the entropy-pool aperture
        # (0x1095_0000), not bit-exact EDN routing (that is
        # sep_esrc_e2e_smoke_test). report() still gates the >=1-beat floor; a
        # started scoreboard that is never asked cannot fail.
        capture = cocotb.start_soon(self._capture_pool_beats())
        self._step.on = True
        await self.bring_up_entropy(strict=False, score_km=False, score_sinks={"pool": "observe"})
        assert await self.wait_genbits(), (
            "CHK-POOL-FILL FAIL: CSRNG CTR_DRBG never produced genbits"
        )
        self.start_fifo_drain()

        st_fill = await self._wait_pool_low(pool, 0)
        m_idle = self._ras.mark()
        self._ras_lines.info(
            "RAS-ENTROPY_FILL_STALL-BRINGUP",
            rises=self._ras.rises_since(self._ras_m0),
            high_clocks=self._ras.high_clocks_since(self._ras_m0),
            level_at_fill=self._ras.level(),
        )
        level_fill = pool_level(st_fill)
        self._fill_level = level_fill
        low_fill = pool_flag(st_fill, ST_POOL_LOW)
        irq_fill = await self._irq(IRQ_POOL_LOW)
        assert irq_fill == 0, (
            f"CHK-POOL-LOW-LOW FAIL: [36]={irq_fill} at the fill read, fifo_level={level_fill} "
            f"pool_low={low_fill} (status=0x{st_fill:x}), expected [36] 0"
        )
        assert level_fill > 0 and low_fill == 0 and irq_fill == 0, (
            f"CHK-POOL-FILL FAIL: fifo_level={level_fill} pool_low={low_fill} [36]={irq_fill} "
            f"(status=0x{st_fill:x}), expected fifo_level > 0 with pool_low 0 and [36] 0"
        )
        self.logger.info(
            "CHK-POOL-FILL PASS: pool_low and [36] read 1 at level 0, then 0; fifo_level=%d "
            "pool_low=0 [36]=0 pool_err=0",
            level_fill,
        )
        self.logger.info("CHK-POOL-LOW-LOW PASS: [36]=0 at level=%d", level_fill)
        await self._check_low_edge(st_fill)

        cause = await pool.irq_cause()
        self.logger.info(
            "INFO-POOL-CAUSE-IDLE cause=0x%x empty_cause=0x%x status=0x%x",
            cause,
            cause0,
            st_fill,
        )

        await pool.disable_esrc()
        # The driver packs X/Z read bits as 0, and the s_axi monitor lane-checks
        # error beats only inside an error-RDATA window. Open it so an X/Z on a
        # refused beat fails instead of passing the RDATA=0 compare below.
        mon = self.env.axi_monitor
        mon.open_error_rdata_window()
        try:
            for off in (*cfg.alias_offs, *cfg.unmapped_offs):
                unmapped = POOL_STATUS + off
                um = await pool.access(unmapped, expect_error=True)
                assert um.resp_code == RESP_SLVERR and um.rdata == 0 and not um.timed_out, (
                    f"CHK-UNMAPPED FAIL: unmapped 0x{unmapped:08x} resp={um.resp_code} "
                    f"rdata=0x{um.rdata:x}, "
                    f"expected SLVERR + RDATA=0"
                )
        finally:
            mon.close_error_rdata_window()
        self.logger.info(
            "CHK-UNMAPPED PASS: %d alias + %d unique-dead offsets -> SLVERR rdata=0",
            len(cfg.alias_offs),
            len(cfg.unmapped_offs),
        )

        idle_high = self._ras.high_clocks_since(m_idle)
        self._ras_chk(
            "IDLE", idle_high == 0, clocks=self._ras.clk - m_idle.clk, high_clocks=idle_high
        )

        # ESRC MODULE_ENABLE=0 does not drop AUTO-mode EDN acks. EDN_ENABLE=False
        # is what leaves the pool request outstanding without ack. Pop after
        # that so req_pending stays high (a full pool holds it low and clears
        # the stall counter). The live/unmapped write walk is here, with room
        # in the FIFO: a full pool cannot show a refused fill.
        m_dis = self._ras.mark()
        await pool.disable_edn()
        level_room = await self._arm_not_full_no_ack(pool, "CTRL-WRITE-ARM")
        # DUT-side precondition for the refused-fill check: the pool has an
        # outstanding entropy request, which is what keeps req_pending asserted.
        req = cocotb.top.pool_edn_req_o.value
        assert req.is_resolvable, f"CTRL-WRITE-ARM FAIL: pool_edn_req_o is unresolvable ({req})"
        arm_line = (
            f"CTRL-WRITE-ARM {'PASS' if int(req) == 1 else 'FAIL'}: "
            f"pool_edn_req_o={int(req)} level={level_room}"
        )
        assert int(req) == 1, arm_line
        self.logger.info(arm_line)
        write_cells = (
            ("status", POOL_STATUS),
            ("irq-cause", POOL_IRQ_CAUSE),
            ("data", POOL_POP),
            ("unmapped", POOL_STATUS + cfg.unmapped_offs[0]),
        )
        # These writes are the same-cycle arm of the AW/W arrival orders graded
        # below, so the order is taken from the s_axi monitor, as for the other
        # two arms, not assumed from the backend default.
        for label, addr in write_cells:
            mon.arm_write_order()
            wr = await pool.access(addr, write=True, wdata=0xFFFF, expect_error=True)
            seen = mon.last_write_stim
            aw_cyc, w_cyc = mon.write_order_cycles[0], mon.write_order_cycles[1]
            assert seen == "same-cycle", (
                f"CHK-WRITE-SLVERR FAIL: {label} write was meant to present AW and W "
                f"in the same cycle, but the s_axi monitor saw {seen} (AWVALID cycle "
                f"{aw_cyc}, WVALID cycle {w_cyc})"
            )
            assert wr.resp_code == RESP_SLVERR and not wr.timed_out, (
                f"CHK-WRITE-SLVERR FAIL: {label} write @0x{addr:08x} resp={wr.resp_code} "
                f"timed_out={wr.timed_out}, expected SLVERR"
            )
            st_after_wr = await pool.status()
            assert pool_level(st_after_wr) == level_room, (
                f"CHK-WRITE-SLVERR FAIL: {label} write changed fifo_level {level_room} -> "
                f"{pool_level(st_after_wr)}"
            )
        self.logger.info(
            "CHK-WRITE-SLVERR PASS: %d live/unmapped write cells, AW and W observed "
            "in the same cycle, returned SLVERR, level unchanged (%d)",
            len(write_cells),
            level_room,
        )
        await self._write_data_walk(pool, cfg, level_room)
        await self._lsu_id_leg(pool, level_room)

        # AW and W carry no ordering requirement between them (AMBA IHI 0022E
        # A3.3); one write transaction answers one BRESP. The backend presents
        # both in the same cycle, so the aw-first and w-first arms of that
        # handshake are unreachable without arming the master. The profile is
        # only a request: the order the DUT saw is taken from the s_axi monitor,
        # which records the first AWVALID and WVALID cycle after it is armed.
        # The background ESRC FIFO drain shares this master, so it is paused
        # while the profile is armed. The FIFO keeps taking words while the
        # drain is paused, so the pause spans only the write-order and
        # queued-write legs, and the drain runs again before the inbound legs.
        drv = self.env.axi_agent.driver.axi.driver
        await self.stop_fifo_drain()
        for order, profile in (
            ("aw-first", AxiTimingProfile(w_delay=4)),
            ("w-first", AxiTimingProfile(aw_delay=4)),
        ):
            mon.arm_write_order()
            drv.set_timing(profile)
            try:
                wr = await pool.access(POOL_STATUS, write=True, wdata=0xFFFF, expect_error=True)
                # Sample before the status read below issues more traffic.
                seen = mon.last_write_stim
                aw_cyc, w_cyc = mon.write_order_cycles[0], mon.write_order_cycles[1]
            finally:
                drv.set_timing(AxiTimingProfile())
            assert seen == order, (
                f"CHK-WRITE-ORDER FAIL: requested {order} but the s_axi monitor saw "
                f"{seen} (AWVALID cycle {aw_cyc}, WVALID cycle {w_cyc}); the arm "
                "cannot be credited from the timing profile alone"
            )
            assert wr.resp_code == RESP_SLVERR and not wr.timed_out, (
                f"CHK-WRITE-ORDER FAIL: {order} write resp={wr.resp_code} timed_out={wr.timed_out}, "
                f"expected one SLVERR; a slave that assumes same-cycle arrival "
                f"either wedges or answers twice"
            )
            st = await pool.status()
            assert pool_level(st) == level_room, (
                f"CHK-WRITE-ORDER FAIL: {order} write changed fifo_level {level_room} -> "
                f"{pool_level(st)}"
            )
            self.logger.info(
                "CHK-WRITE-ORDER PASS: %s write observed on s_axi (AWVALID cycle %s, "
                "WVALID cycle %s), BRESP=SLVERR, level unchanged (%d)",
                order,
                aw_cyc,
                w_cyc,
                level_room,
            )
        await self._queued_writes(pool, drv, level_room)
        self.start_fifo_drain()
        await self._inbound_pool_legs(pool, level_room)

        # The stall threshold is not stated: poll STATUS until fill_stall reads 1, up
        # to the DV ceiling, and log the time to the flag.
        t_stall0 = get_sim_time("ns")
        waited = 0
        st_stall = await pool.status()
        while not pool_flag(st_stall, ST_FILL_STALL) and waited < STALL_POLL_CAP:
            await ClockCycles(cocotb.top.clk_i, STALL_POLL_STEP)
            waited += STALL_POLL_STEP
            st_stall = await pool.status()
        fill_stall = pool_flag(st_stall, ST_FILL_STALL)
        ras_rises = self._ras.rise_clks_since(m_dis)
        self._ras_chk(
            "RISE",
            bool(ras_rises),
            status_fill_stall=fill_stall,
            rises=len(ras_rises),
            polled_clocks=waited,
        )
        self._ras_lines.info(
            "RAS-ENTROPY_FILL_STALL-DELAY",
            rise_after_edn_disable=ras_rises[0] - m_dis.clk if ras_rises else None,
        )
        self.logger.info(
            "INFO-POOL-STALL-TIME ns=%d polled_clocks=%d fill_stall=%d level=%d "
            "chk=CHK-STALL-ASSERT",
            get_sim_time("ns") - t_stall0,
            waited,
            fill_stall,
            pool_level(st_stall),
        )
        assert fill_stall == 1 and await self._irq(IRQ_FILL_STALL) == 1, (
            f"CHK-STALL-ASSERT FAIL: fill_stall or [37] not high within the poll ceiling "
            f"of {STALL_POLL_CAP} clocks (status=0x{st_stall:x} "
            f"level={pool_level(st_stall)} fill_stall={fill_stall} "
            f"edn_req={self.rd(cocotb.top.pool_edn_req_o, allow_unknown=True)} "
            f"edn_ack={self.rd(cocotb.top.pool_edn_ack_o, allow_unknown=True)})"
        )
        self.logger.info(
            "CHK-STALL-ASSERT PASS: STATUS fill_stall=1 and [37]=1 with the pool not full "
            "(level=%d) and the fill request outstanding",
            pool_level(st_stall),
        )
        cause_stall = await pool.irq_cause()
        stall_cause = pool_flag(cause_stall, CAUSE_FILL_STALL)
        assert stall_cause == 1, (
            f"CHK-POOL-CAUSE-STALL FAIL: IRQ_CAUSE=0x{cause_stall:x} fill_stall={stall_cause} "
            f"after STATUS fill_stall=1 (status=0x{st_stall:x}), expected 1"
        )
        self.logger.info(
            "CHK-POOL-CAUSE-STALL PASS: IRQ_CAUSE=0x%x fill_stall=1 after STATUS=0x%x fill_stall=1",
            cause_stall,
            st_stall,
        )

        # The flag reports a fill request that is still outstanding, so holding the
        # same stall for STALL_THRESH * 3 more clocks (a DV-chosen hold) must leave
        # [37] asserted. A counter that wrapped, or a flag that self-cleared, would
        # drop the fault here and let a real EDN outage go unreported.
        await ClockCycles(cocotb.top.clk_i, STALL_THRESH * 3)
        assert await self._irq(IRQ_FILL_STALL) == 1, (
            f"CHK-STALL-DURATION FAIL: [37] dropped after {STALL_THRESH * 3} further cycles of the same "
            f"stall; the flag tracks the live stall state, so a saturated counter "
            f"cannot clear it without an edn_ack"
        )
        self.logger.info(
            "CHK-STALL-DURATION PASS: [37] still 1 %d cycles after the flag rose",
            STALL_THRESH * 3,
        )
        cause_held = await pool.irq_cause()
        self.logger.info("INFO-POOL-CAUSE-HELD cause=0x%x", cause_held)

        # Stall phase: EDN is disabled and the pool is not full, so no fill can
        # enter. The two IRQ_CAUSE reads above must leave fifo_level at the armed
        # level (hw/sys/sep/doc/entropy_pool.adoc:34, non-destructive reads).
        graded0 = self._step.graded
        st_kept = await pool.status()
        kept = pool_level(st_kept)
        last = self._step.last
        if self._step.graded != graded0 + 1 or last is None or last[0] != "cause":
            raise AssertionError(
                f"CHK-POOL-LEVEL-STEP FAIL: stall-phase IRQ_CAUSE reads not followed by "
                f"a graded STATUS pair (last pair={last}, "
                f"cause_pairs={self._step.counts['cause']}, level_room={level_room})"
            )
        if kept != level_room:
            raise AssertionError(
                f"CHK-POOL-LEVEL-STEP FAIL: stall-phase STATUS level {kept} after two "
                f"IRQ_CAUSE reads, expected the armed level {level_room}"
            )
        self.logger.info(
            "CHK-POOL-LEVEL-STEP PASS: stall phase, IRQ_CAUSE 0x%x read twice, next "
            "STATUS level %d == armed level %d, no pool EDN beat between",
            cause_held,
            kept,
            level_room,
        )

        m_en = self._ras.mark()
        a_en = self._ack.mark()
        self._ack_level_at_en = self._ack.level()
        await pool.enable_edn()
        await pool.enable_esrc()
        await self._wait_irq(IRQ_FILL_STALL, 0, cycles=STALL_CLEAR_CAP, chk="CHK-STALL-CLEAR")
        # The STATUS read after the [37] fall: CHK-STALL-EDGE grades fill_stall
        # equal to [37] there, so both read 0.
        st_clr = await pool.status()
        assert self._edge.last == (0, 0, 0), (
            f"CHK-STALL-CLEAR FAIL: ([37] before, STATUS fill_stall, [37] after) = "
            f"{self._edge.last} at the STATUS read after the [37] fall "
            f"(status=0x{st_clr:x}), expected (0, 0, 0)"
        )
        self.logger.info(
            "CHK-STALL-CLEAR PASS: [37]=0 after EDN/ESRC re-enable, next STATUS=0x%x "
            "fill_stall=0 with [37]=0 before and after the read",
            st_clr,
        )
        await self._ras_hold_clear(m_dis, m_en, a_en)

        await pool.disable_edn()
        await pool.disable_esrc()
        await self._arm_not_full_no_ack(pool, "CHK-HALF-READ")
        await self._check_half_reads(pool)
        st_pre = await pool.status()
        level = pool_level(st_pre)
        assert level >= 1, "CHK-POP-DATA FAIL: pool empty before the accepted-pop leg"
        pops = min(cfg.extra_pops, max(level - 1, 1))
        popped: list[int] = []
        for i in range(pops):
            before = pool_level(await pool.status())
            pop = await pool.access(POOL_POP)
            assert pop.resp_code == RESP_OKAY, (
                f"CHK-POP-DATA FAIL: accepted pop[{i}] resp={pop.resp_code}, expected OKAY"
            )
            after = pool_level(await pool.status())
            assert after == before - 1, (
                f"CHK-POP-DATA FAIL: pop[{i}] level {before} -> {after}, expected decrement by 1"
            )
            self._check_pop_word(f"pop[{i}]", pop.rdata)
            popped.append(pop.rdata)
        self.logger.info(
            "CHK-POP-DATA PASS: %d accepted pop(s) OKAY, level-1 each, each word the next "
            "packed word of the captured pool EDN beats: %s",
            len(popped),
            ",".join(f"0x{w:016x}" for w in popped),
        )

        # Drain to empty so the empty-pop SLVERR is a real empty, not a race.
        # The queued read leg runs once, at the first drain level of 1 or 2.
        queued_reads = False
        drain_iters = 0
        drain_mark = len(self._edge_trace)
        while True:
            st_drain = await pool.status()
            level = await self._check_low_edge(st_drain)
            if level == 0:
                break
            if not queued_reads and level <= QUEUED_READ_LEVEL:
                await self._queued_reads(pool, level)
                queued_reads = True
                continue
            pop = await pool.access(POOL_POP)
            assert pop.resp_code == RESP_OKAY, (
                f"CHK-POP-DATA FAIL: drain pop resp={pop.resp_code} while level>0"
            )
            self._check_pop_word(f"drain[{drain_iters}]", pop.rdata)
            drain_iters += 1
            assert drain_iters <= FIFO_DEPTH + 2, "drain did not empty"
        if not queued_reads:
            raise AssertionError(
                "CTRL-MISSING POOL-QUEUED: part=read, the drain never read a level of "
                f"1 to {QUEUED_READ_LEVEL}, so the queued read leg did not run"
            )
        self.logger.info(
            "CHK-POOL-LOW-EDGE PASS: aggregate [36] tracked status pool_low "
            "on %d status reads down to empty",
            len(self._edge_levels),
        )
        self.logger.info(
            "CHK-POP-DATA PASS: %d drain pops, each the next packed word of the captured "
            "pool EDN beats (next beat index %d of %d)",
            drain_iters,
            self._pop_next,
            len(self._pool_beats),
        )
        # No line states the low watermark: the levels where pool_low changes are logged.
        drain = self._edge_trace[drain_mark:]
        first_low = next((lv for lv, lo in drain if lo == 1), None)
        self.logger.info(
            "INFO-POOL-LOW-LEVEL drain_first_low_level=%s fill_clear_level=%d "
            "fill_last_low_level=%s drain_trace=%s",
            first_low,
            self._fill_level,
            self._fill_prev_level,
            ",".join(f"{lv}:{lo}" for lv, lo in drain),
        )
        # The drain loop graded [36] against STATUS pool_low down to level 0
        # (CHK-POOL-LOW-EDGE); the pool_low value at empty is not stated.
        st_empty = await pool.status()
        self.logger.info(
            "INFO-POOL-LOW-REHIGH level=%d pool_low=%d irq36=%d",
            pool_level(st_empty),
            pool_flag(st_empty, ST_POOL_LOW),
            await self._irq(IRQ_POOL_LOW),
        )

        empty = await pool.access(POOL_POP, expect_error=True)
        assert empty.resp_code == RESP_SLVERR and not empty.timed_out, (
            f"CHK-EMPTY-SLVERR FAIL: empty pop resp={empty.resp_code} "
            f"timed_out={empty.timed_out}, expected SLVERR"
        )
        self.logger.info("CHK-EMPTY-SLVERR PASS: pop @0x10 -> SLVERR on empty pool")
        self._step.stop()
        missing = [c for c in STEP_CLASSES if self._step.counts[c] == 0]
        if missing:
            raise AssertionError(
                f"CHK-POOL-LEVEL-STEP FAIL: no graded pair for {','.join(missing)} "
                f"(graded={self._step.graded} skipped={self._step.skipped}: "
                f"{self._step.summary()})"
            )
        self.logger.info(
            "CHK-POOL-LEVEL-STEP PASS: %d STATUS pairs graded with no pool EDN beat "
            "between (%d skipped on a fill), level steps per class (before, after): %s",
            self._step.graded,
            self._step.skipped,
            self._step.summary(),
        )
        edge = self._edge
        if edge.counts[0] == 0 or edge.counts[1] == 0:
            raise AssertionError(
                f"CHK-STALL-EDGE FAIL: graded STATUS reads with fill_stall=[37]=0: "
                f"{edge.counts[0]}, with fill_stall=[37]=1: {edge.counts[1]}; each needs "
                f"at least one ({edge.spanned} reads spanned a [37] transition)"
            )
        self.logger.info(
            "CHK-STALL-EDGE PASS: STATUS fill_stall equal to [37] before and after the read "
            "on every graded STATUS read: %d with both 0, %d with both 1, %d spanned a "
            "[37] transition and were not graded",
            edge.counts[0],
            edge.counts[1],
            edge.spanned,
        )
        await self._ras.stop()
        await self._ack.stop()
        if self._ras_lines.fails:
            raise AssertionError("; ".join(self._ras_lines.fails))
        return capture
