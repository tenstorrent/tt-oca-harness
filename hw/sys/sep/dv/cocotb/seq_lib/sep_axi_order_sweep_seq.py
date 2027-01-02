# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""AW/W ordering sweep across every register the export says is safe to write.

Every block behind the crossbar has its own register adapter, so one scratch
word does not stand for the others. This sweep presents the three orderings at
the master port for every register bit-bash already establishes as write-safe
storage, and grades each write end to end at that register. The crossbar can
re-serialize a write before a block adapter sees it, so the sweep makes no
claim about the ordering each adapter port receives.

Two checks per cell, because an ordering bug has two distinct signatures:

* **Dropped write.** Prime with the complement, write under the ordering, read
  back. An adapter that latches its pending-write flag on AW accept and then
  reads that flag in the same cycle the W arrives answers OKAY while dropping
  the data. Only a data compare sees it.
* **Displaced write.** After the ordering write, write a DIFFERENT register in
  the same block at default timing and read that one back. A stale pending
  flag left set by the first access makes the next W handshake in the block
  commit the wrong data. The dropped-write check cannot see this: it reads the
  register that was written, and the corruption lands on the neighbour.

The register inventory and the exclusion reasons come from
sep_reg_bit_bash_seq, not a second list here. Two sweeps disagreeing about
which registers are safe to write would be a defect in itself, and a register
this sweep must skip is one bit-bash must skip too.

Ordering is a fabric property and applies to every register; transfer size is
a lane property and needs one target. So the sweep runs 4-byte beats over the
whole inventory, and crosses ordering with 1/2/4-byte sizes on the scratch
words, where a narrow write has no side effect and the lane model is exact.
The readback cannot tell a narrow write from a 4-byte beat whose WSTRB covers
the same lanes, so each cell's AW and W are also sampled on the pins: AWSIZE,
AWLEN and AWADDR, and WSTRB and WLAST, against the cell (CTRL-ORDER-BEAT). The
same control requires the drawn response stall of the cell: BVALID of the write
and RVALID of its readback each wait at least the drawn clocks for READY.
sep_axi_strobe_window_test owns the strobe and window-data axis at default
timing; the size cells here exist to cross size WITH ordering, which no other
test does.

One leg holds several same-ID transactions in flight at once, which the cell
walk never does: it issues one access at a time. The leg targets
SEP_SCRATCH_COLD, plain RW storage behind the system-CSR ``axi_to_axi_lite``
bridge, which splits bursts and keeps the AXI IDs it needs for the responses
(hw/sys/sep/doc/fabric.adoc, Interconnect). AXI orders responses of one ID in
request order (IHI 0022H A6), so a path that reorders, drops or re-labels a
same-ID read response hands a request its neighbour's word. A B carries no
data, so the four same-ID B beats are graded by ID, OKAY, rank timing (each
after the AW and W of its rank) and the readback of every register. One target and a
non-zero ID: the s_axi demux holds back a same-ID read while that ID is
outstanding to another target, so a second target would serialize the leg.

* CTRL-BRIDGE-ID-PRIME: every register of the leg reads back its distinct
  primed value before the reads, so each read beat has one register it can
  match.
* CTRL-BRIDGE-ID-DEPTH: at least BRIDGE_ID_DEPTH_FLOOR AR (AW) handshakes of
  the leg by the cycle of the first R (B) handshake of the leg ID on the pins,
  and at least BRIDGE_ID_DEPTH_FLOOR AR (AW) handshakes of the leg at the
  system-CSR AXI-Lite port behind the bridge by the cycle of the first R (B)
  handshake on that port (``watch_sys_csr_lite``). Without it the leg could
  pass one access at a time.
* CHK-BRIDGE-ID-ORDER: each R beat, sampled from the channel, carries the leg
  ID, OKAY, RLAST and the primed value of the register named by the AR of the
  same rank. Each B carries the leg ID and OKAY and follows the AW and W of the
  same rank, and each register then reads back the value written to it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_common import SEP_SOURCE_ID, lsu_attrs
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import AxiTimingProfile
from sep_reg_meta import SEP_RESET_CTRL, RegInfo, iter_register_walk, sym

from seq_lib.sep_abr_bus_seq import ID_WIDTH, lane_value
from seq_lib.sep_axi_access_seq import SepAxiAccessSeq
from seq_lib.sep_reg_bit_bash_seq import (
    TOUCH_BLOCKS,
    must_refuse_violations,
    side_effect_reason,
    touch_reason,
    touch_write_value,
    write_mask,
    write_reason,
)

RESP_OKAY = 0
# The record each cell failure is reported under.
LAND = "CHK-ORDER-LAND"
DISPLACE = "CHK-ORDER-DISPLACE"
STIM = "CTRL-MISSING ORDER-STIM"
BEAT = "CTRL-MISSING ORDER-BEAT"
SIZE_BYTES = {0: 1, 1: 2, 2: 4}
SIZE_4B = 2

# Blocks whose registers are plain scratch storage: a sub-word write there has
# no side effect and the surviving lanes are exactly the AXI lane rule, so the
# size axis can be crossed with ordering without modelling a block's own
# behaviour.
SIZE_CROSS_BLOCKS = ("SEP_SCRATCH_WRAP_SCRATCH_COLD", "SEP_SCRATCH_WRAP_SCRATCH_WARM")

# Blocks kept out of the sweep for a reason that is about the access, not
# about the register. Each entry states what a probe there would measure
# instead of the ordering contract.
BLOCK_EXCLUDE: dict[str, str] = {
    # aon_timer runs on clk_wdt at 5000 ns against the 1.25 ns system clock, so
    # one register access crosses into a domain 4000x slower, and the 50000 ns
    # AXI timeout spans about ten of its clock edges. Whether a round trip
    # fits depends on the phase the access arrives on, so a probe here
    # measures CDC latency against the timeout, not whether AW and W were
    # delivered. sep_reg_bit_bash_rand_test covers the block's storage with a
    # single touch.
    "WDT_TIMER": "slow always-on clock domain; the access outruns the AXI timeout",
}

# Blocks kept out of the sweep when it is driven from the SMN inbound master,
# for a reason that belongs to that path.
BLOCK_EXCLUDE_M_AXI: dict[str, str] = {
    # The m_axi leaf runs clk_wdt at eight core clocks per period, so the slow-domain
    # reason of BLOCK_EXCLUDE does not hold there. The walk keeps the block set
    # of the CPU-LSU walk, and the leaf reaches the watchdog timer from this
    # master in its per-target hold leg, on the four threshold registers.
    "WDT_TIMER": "watchdog timer: the per-target hold leg of this leaf reaches it from "
    "this master; the walk keeps the CPU-LSU walk's block set",
    # Every INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_<n>_ block IS the rule set that gates this bus.
    # hw/sys/sep/doc/fabric.adoc (Filtering and Protection) states the inbound
    # filter has 16 entries and that each entry is one filter_ctrl register
    # triple -- FILTER_CONFIG, START_ADDR, END_ADDR -- so the swept registers are
    # that entry's own address window. A sweep write there moves the address window
    # of the access in flight, so the cell would measure filter reprogramming rather
    # than an adapter's channel ordering. Reaching them from m_axi at all would also
    # need an allow window over the filter CSR bank, which is the software hole
    # sep_fabric_inbound_filter_rule_matrix_test asserts must stay shut. The CPU-LSU
    # sweep covers these registers; that path has no inbound filter.
    **{
        f"INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_{n}_": "inbound-filter rule bank: the entry's own address window gates this "
        "bus, so a sweep write reprograms the path under the walk"
        for n in range(16)
    },
}

# Coarse inbound-filter allow windows for the m_axi walk, as
# (name, start, end_inclusive).
#
# The comparison granule is the specification's, not the design's:
# hw/ip/axi_filter/doc/index.adoc (Address Range Granule) states that with
# allow_burst = 0 the granule is the data bus width -- 8 bytes on a 64-bit bus
# -- and address bits [2:0] are ignored, that START_ADDR widens *down* to the
# base of its granule and END_ADDR widens *up* to the top of its granule. So END
# below is the last byte address inside the window and reads back with its low
# three bits set. allow_burst stays 0, so the 4 KB page widen does not apply.
#
# Six windows out of the sixteen filter entries, coarse so the walk needs no
# reprogramming mid-sweep. None of them covers the filter CSR bank at
# INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0__REG_MAP_BASE_ADDR: the external master must not be able
# to rewrite the rules that gate it.
#
# Both bounds come from the generated register map. START is the
# <BLOCK>_REG_MAP_BASE_ADDR of the first block in the window. END is the last
# byte of the block span (the last block's base plus its _REG_MAP_SIZE, minus 1),
# rounded up to the top of its 4 KB page. The page rounding is this sequence's
# choice of a coarse window, not a filter rule. The one exception is cpu_ctrl:
# it covers only the first 4 KB page of SEP_CPU_CTRL, which holds every
# SEP_CPU_CTRL register the walk sweeps. The block continues into a second page
# (SEP_CPU_CTRL_SEP_VERSION_ID_REG_ADDR) that the window leaves out.
_WINDOW_PAGE = 0x1000


def _page_top(addr: int) -> int:
    """Return the last byte address of the 4 KB page that holds ``addr``."""
    return addr | (_WINDOW_PAGE - 1)


def _block_last_byte(block: str) -> int:
    """Return the last byte address of ``block`` in the generated register map."""
    return sym(f"{block}_REG_MAP_BASE_ADDR") + sym(f"{block}_REG_MAP_SIZE") - 1


M_AXI_ALLOW_WINDOWS: tuple[tuple[str, int, int], ...] = (
    # SECURE_DMA, WDT_TIMER, SEP_SCRATCH_COLD and SEP_SCRATCH_WARM.
    (
        "dma_csr+scratch",
        sym("SECURE_DMA_REG_MAP_BASE_ADDR"),
        _page_top(_block_last_byte("SEP_SCRATCH_WRAP_SCRATCH_WARM")),
    ),
    # OTBN through KMAC.
    ("crypto", sym("OTBN_REG_MAP_BASE_ADDR"), _page_top(_block_last_byte("KMAC"))),
    # Outbound and inbound mailbox 0.
    (
        "mailbox",
        sym("AXIL_MAILBOX_OUTBOUND_MAILBOX_0_REG_MAP_BASE_ADDR"),
        _page_top(_block_last_byte("AXIL_MAILBOX_INBOUND_MAILBOX_0")),
    ),
    (
        "cpu_ctrl",
        sym("SEP_CPU_CTRL_REG_MAP_BASE_ADDR"),
        _page_top(sym("SEP_CPU_CTRL_REG_MAP_BASE_ADDR")),
    ),
    (
        "spi",
        sym("SPI_CONTROLLER_REG_MAP_BASE_ADDR"),
        _page_top(_block_last_byte("SPI_CONTROLLER")),
    ),
    # SEP SRAM: the System Interface reaches every local target except the CPU
    # TCM, reset controller and System Periph (hw/sys/sep/doc/fabric.adoc,
    # System Interface initiator). No register is swept here; the backpressure
    # leg and the per-target hold leg use it.
    (
        "sram",
        sym("SEP_SRAM_MEM_BASE_ADDR"),
        sym("SEP_SRAM_MEM_BASE_ADDR") + sym("SEP_SRAM_MEM_SIZE") - 1,
    ),
)

# A floor on the m_axi walk, set to the count the walk presents: 110 cells per
# ordering over 78 registers in 11 blocks. The inbound-filter rule banks are the
# only blocks this walk drops that the CPU-LSU walk sweeps, so a map or routing
# change that removes even one register must fail here rather than let a
# shrinking walk report a clean pass.
M_AXI_CELL_FLOOR = 330

# The same floor for s_axi, set to the count the walk presents, like
# M_AXI_CELL_FLOOR: slack here is registers that can go missing without failing
# anything, and three orderings per register means even a small slack hides
# several of them.
S_AXI_CELL_FLOOR = 426

# The three legal write orderings, as (aw_delay, w_delay) offsets. The seed
# scales the separation; the ordering itself is fixed, so every seed covers
# all three on every register.
WRITE_ORDERS: tuple[tuple[str, int, int], ...] = (
    ("same-cycle", 0, 0),
    ("aw-first", 0, 1),
    ("w-first", 1, 0),
)


# The same-ID leg. hw/sys/sep/doc/fabric.adoc (Interconnect) states that the
# system-CSR axi_to_axi_lite bridge retains the AXI IDs it needs for the
# responses; no document states how many transactions it holds. Four requests,
# with three in flight before the first response on the pins and on the
# AXI-Lite port, is a stimulus size, and CTRL-BRIDGE-ID-DEPTH fails if the path
# does not hold that many.
BRIDGE_ID_BLOCK = "SEP_SCRATCH_WRAP_SCRATCH_COLD"
BRIDGE_ID_REQUESTS = 4
BRIDGE_ID_DEPTH_FLOOR = 3
# Bound on the whole leg, in system clocks. A healthy register access retires
# in tens of clocks; the failure this bounds is a wedge.
BRIDGE_ID_TIMEOUT_CYCLES = 4000
# Clocks the pin sampler keeps running after the last access returns.
BRIDGE_ID_SAMPLE_LAG = 8


@dataclass(frozen=True)
class SameIdLeg:
    """The same-ID leg of one seed: registers in issue order, ID and values."""

    regs: tuple[RegInfo, ...]
    axi_id: int
    primes: tuple[int, ...]
    writes: tuple[int, ...]

    @staticmethod
    def draw(rng: SepSeededRng, bus: str) -> "SameIdLeg":
        pool = [i for i in iter_register_walk().regs if i.block == BRIDGE_ID_BLOCK]
        picked = rng.sample(pool, BRIDGE_ID_REQUESTS)
        rng.shuffle(picked)
        regs = tuple(picked)
        axi_id = rng.randrange(1, 1 << ID_WIDTH[bus])
        # Distinct values that differ from the reset value, so a beat that
        # carries a neighbour's word, or a register that missed its write,
        # never reads back as a match.
        taken = {i.reset & write_mask(i) for i in regs}
        values: list[int] = []
        for info in regs + regs:
            mask = write_mask(info)
            v = rng.getrandbits(32) & mask
            while v in taken:
                v = rng.getrandbits(32) & mask
            taken.add(v)
            values.append(v)
        n = len(regs)
        return SameIdLeg(regs, axi_id, tuple(values[:n]), tuple(values[n:]))

    def summary(self) -> str:
        return f"id={self.axi_id} regs=[{' '.join(i.name for i in self.regs)}]"


# The m_axi backpressure leg. Each allow window gets up to BP_REQUESTS
# accesses on distinct IDs, issued together while BREADY or RREADY is held
# low for a seeded hold. A hold far above the access latency lets every
# request the fabric accepts reach its response stage before the first B or R
# is taken, so the responses queue inside the fabric. AXI permits a master to
# hold BREADY and RREADY low for any time (IHI 0022 A3.2.1); the CPU-LSU splice
# never does, so the leg runs on m_axi only.
BP_REQUESTS = 6
BP_HOLD_RANGE = (48, 97)
BP_DEPTH_FLOOR = BRIDGE_ID_DEPTH_FLOOR


def _window_of(addr: int) -> str | None:
    for name, lo, hi in M_AXI_ALLOW_WINDOWS:
        if lo <= addr <= hi:
            return name
    return None


@dataclass(frozen=True)
class MemWord:
    """A 32-bit location in the shape write_mask() reads. The defaults are those of
    an SRAM word: every bit is storage (hw/sys/sep/doc/fabric.adoc, SRAM target)."""

    block: str
    name: str
    addr: int
    reset: int = 0
    mask: int = 0xFFFF_FFFF


@dataclass(frozen=True)
class BackpressureGroup:
    """One allow window: registers, their distinct IDs, primes and values."""

    window: str
    regs: tuple[RegInfo | MemWord, ...]
    ids: tuple[int, ...]
    primes: tuple[int, ...]
    writes: tuple[int, ...]
    hold: int


@dataclass(frozen=True)
class BackpressureLeg:
    groups: tuple[BackpressureGroup, ...]

    @staticmethod
    def draw(rng: SepSeededRng, regs: tuple[RegInfo, ...], bus: str) -> "BackpressureLeg":
        by_win: dict[str, list[RegInfo]] = defaultdict(list)
        for info in regs:
            # A shadowed register commits on a second identical write, so one
            # write in flight would read back as a lost write.
            if "SHADOWED" in info.name:
                continue
            win = _window_of(info.addr)
            if win is not None:
                by_win[win].append(info)
        sram_base = sym("SEP_SRAM_MEM_BASE_ADDR")
        offs = rng.sample(range(sym("SEP_SRAM_MEM_SIZE") // 4), BP_REQUESTS)
        by_win["sram"] = [MemWord("SRAM", f"W{o}", sram_base + 4 * o) for o in offs]
        groups = []
        for win in sorted(by_win):
            pool = by_win[win]
            picked = rng.sample(pool, min(BP_REQUESTS, len(pool)))
            ids = rng.sample(range(1, 1 << ID_WIDTH[bus]), len(picked))
            for info in picked:
                assert write_mask(info), f"{info.block}.{info.name} has no software-usable bit"
            # The prime is the complement under the mask, so every
            # software-usable bit moves and a dropped write cannot match.
            words = distinct_words(win, picked, rng)
            primes = tuple(w.prime & w.mask for w in words)
            writes = tuple(w.new & w.mask for w in words)
            hold = rng.randrange(*BP_HOLD_RANGE)
            groups.append(BackpressureGroup(win, tuple(picked), tuple(ids), primes, writes, hold))
        return BackpressureLeg(tuple(groups))

    def summary(self) -> str:
        return " ".join(f"{g.window}:{len(g.regs)}@hold{g.hold}" for g in self.groups)


class _PinWatch:
    """AR, AW, W, R and B handshakes of one master, sampled after ReadOnly().

    A field that resolves to X or Z is recorded as -1, which matches no ID,
    address, response or value.

    ``lite`` is the handshake list of a running ``watch_sys_csr_lite`` task
    with ``rsp``: a request address, or ``None`` for a response.
    """

    _SIGS = (
        "arvalid arready arid araddr awvalid awready awid awaddr awlen awsize "
        "wvalid wready wlast wstrb rvalid rready rid rresp rdata rlast bvalid bready bid bresp"
    ).split()
    # Request attributes sampled with ``shape``; WUSER is sampled per W beat.
    _SHAPE = ("len", "size", "burst", "lock", "cache", "prot", "qos", "region", "user")

    def __init__(
        self, bus: str, lite: list[int | None] | None = None, *, shape: bool = False
    ) -> None:
        dut = cocotb.top
        self._clk = dut.clk_i
        names = list(self._SIGS)
        if shape:
            names += [f"{ch}{f}" for ch in ("ar", "aw") for f in self._SHAPE] + ["wuser"]
        self._s = {n: getattr(dut, f"{bus}_{n}") for n in dict.fromkeys(names)}
        self._shape = shape
        # (channel, addr, {attribute: value}) per AR and AW handshake.
        self.shapes: list[tuple[str, int, dict[str, int]]] = []
        self.wusers: list[int] = []
        self.strb_bytes = len(self._s["wstrb"])
        self.cycle = 0
        # (cycle, id, addr) for AR; (cycle, id, addr, len, size) for AW.
        self.ar: list[tuple[int, int, int]] = []
        self.aw: list[tuple[int, int, int, int, int]] = []
        # (cycle, wlast, wstrb)
        self.w: list[tuple[int, int, int]] = []
        self.r: list[tuple[int, int, int, int, int]] = []
        self.b: list[tuple[int, int, int]] = []
        # Cycles each channel held VALID high with READY low.
        self.stall: dict[str, int] = defaultdict(int)
        # The part of ``stall`` before the first handshake of the channel.
        self.held: dict[str, int] = defaultdict(int)
        self.lite = lite
        self._task = None

    def _v(self, name: str) -> int:
        v = self._s[name].value
        return int(v) if v.is_resolvable else -1

    def _hs(self, ch: str) -> bool:
        return self._v(f"{ch}valid") == 1 and self._v(f"{ch}ready") == 1

    def start(self) -> "_PinWatch":
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def settle(self) -> None:
        """Keep sampling BRIDGE_ID_SAMPLE_LAG clocks past the last VIP return.

        The VIP can return on the edge the sampler has not yet read, and a
        late extra beat must still be recorded to fail the exact count.
        """
        for _ in range(BRIDGE_ID_SAMPLE_LAG):
            await RisingEdge(self._clk)

    async def _run(self) -> None:
        v = self._v
        while True:
            await RisingEdge(self._clk)
            await ReadOnly()
            self.cycle += 1
            c = self.cycle
            if self._hs("ar"):
                self.ar.append((c, v("arid"), v("araddr")))
            if self._hs("aw"):
                self.aw.append((c, v("awid"), v("awaddr"), v("awlen"), v("awsize")))
            if self._hs("w"):
                self.w.append((c, v("wlast"), v("wstrb")))
                if self._shape:
                    self.wusers.append(v("wuser"))
            if self._shape:
                for ch in ("ar", "aw"):
                    if self._hs(ch):
                        attrs = {f: v(f"{ch}{f}") for f in self._SHAPE}
                        self.shapes.append((ch, v(f"{ch}addr"), attrs))
            if self._hs("r"):
                self.r.append((c, v("rid"), v("rresp"), v("rdata"), v("rlast")))
            if self._hs("b"):
                self.b.append((c, v("bid"), v("bresp")))
            for ch in ("ar", "aw", "w", "r", "b"):
                if v(f"{ch}valid") == 1 and v(f"{ch}ready") == 0:
                    self.stall[ch] += 1
                    if not getattr(self, ch):
                        self.held[ch] += 1

    def full_rounds(self, n: int) -> int:
        """Rounds of ``n`` single-beat accesses whose last request came before their first response.

        A round is issued only after the previous one is answered, so the k-th
        ``n`` requests and the k-th ``n`` responses belong to round k.
        """
        reqs = sorted(c for c, *_ in self.ar + self.aw)
        rsps = sorted(c for c, *_ in self.r + self.b)
        return sum(last < first for last, first in zip(reqs[n - 1 :: n], rsps[::n]))

    def first_response(self, ch: str) -> int | None:
        beats = self.r if ch == "r" else self.b
        return beats[0][0] if beats else None

    def accepted_before(self, req: str, cycle: int | None) -> int:
        """Requests on ``req`` accepted on a clock before ``cycle``."""
        return 0 if cycle is None else sum(1 for c, *_ in getattr(self, req) if c < cycle)


@dataclass(frozen=True)
class OrderCell:
    """One register under one write ordering, with its displacement witness."""

    order: str
    info: RegInfo
    value: int
    size: int
    profile: AxiTimingProfile
    # The register read back to catch a displaced write: a different register
    # in the same block. None when the block offers only one candidate, and
    # the cell then checks the dropped-write signature alone.
    witness: RegInfo | None
    # Which software-usable bit of the witness to flip, as an index into its
    # mask bits. A bit rather than a value: the follow-on write has to differ
    # from whatever the witness holds when the cell reaches it, which is not
    # known when the cell is built.
    witness_bit: int

    @property
    def key(self) -> tuple[str, str, str, int]:
        return (self.order, self.info.block, self.info.name, self.size)

    @property
    def cross_key(self) -> tuple[str, int]:
        """The (ordering, size) cell this register contributes to."""
        return (self.order, SIZE_BYTES[self.size])


def block_exclusions(bus: str) -> dict[str, str]:
    """Block -> reason, for the bus the sweep is driven from.

    A block excluded on one bus stays swept on the other, so the reason has to
    be looked up per walk rather than folded into one table.
    """
    out = dict(BLOCK_EXCLUDE)
    if bus == "m_axi":
        out.update(BLOCK_EXCLUDE_M_AXI)
    return out


def sweep_candidates(bus: str = "s_axi") -> tuple[list[RegInfo], dict[str, int]]:
    """Registers to sweep, and the skip tally by reason.

    Two sources, both already justified in sep_reg_bit_bash_seq:

    * ``write_reason() is None`` -- the no-side-effect blocks whose full write
      bash is safe (scratch, CPU control, the inbound filter windows).
    * ``touch_reason() is None and side_effect_reason() is None`` restricted
      to ``TOUCH_BLOCKS`` -- plain RW storage inside the other major IPs whose
      write has no side effect, the storage-touch gate of the bit-bash.
      Restricted to that list: a block outside that list may be held in reset
      or need an init sequence, and a readback mismatch there would report
      bring-up state as an ordering bug.

    ``block_exclusions(bus)`` then removes blocks where the access itself,
    rather than the register, would decide the result.

    Raises when a register of the must-refuse list passes either gate.
    """
    walk = iter_register_walk()
    broken = must_refuse_violations(walk.words)
    if broken:
        raise RuntimeError("must-refuse list: " + "; ".join(broken))
    skipped: dict[str, int] = defaultdict(int)
    out: list[RegInfo] = []
    seen: set[tuple[str, str]] = set()
    excluded = block_exclusions(bus)
    for info in walk.regs:
        block_why = excluded.get(info.block)
        if block_why is not None:
            skipped[block_why] += 1
            continue
        why_w = write_reason(info)
        if why_w is None:
            out.append(info)
            seen.add((info.block, info.name))
            continue
        if (
            info.block in TOUCH_BLOCKS
            and touch_reason(info) is None
            and side_effect_reason(info) is None
        ):
            out.append(info)
            seen.add((info.block, info.name))
            continue
        # Counted under the write reason: that is the sweep this register is
        # being kept out of. A silent skip is a bug.
        skipped[why_w] += 1
    return out, dict(skipped)


class SepAxiOrderSweepCfg:
    """Every (write-safe register x ordering) cell. Seed varies data only."""

    def __init__(self, seed: int, *, bus: str = "s_axi") -> None:
        self.seed = seed
        self.bus = bus
        rng = SepSeededRng(seed)
        regs, self.skipped = sweep_candidates(bus)
        if not regs:
            raise RuntimeError("ordering sweep is empty after exclusions")
        self.regs = tuple(regs)

        by_block: dict[str, list[RegInfo]] = defaultdict(list)
        for info in regs:
            by_block[info.block].append(info)
        self.blocks = tuple(sorted(by_block))

        cells: list[OrderCell] = []
        for info in regs:
            peers = [p for p in by_block[info.block] if p.name != info.name]
            # 4-byte everywhere; the narrow sizes only where a sub-word write
            # has no side effect and the surviving lanes are exactly the AXI
            # lane rule.
            sizes = (SIZE_4B,)
            if info.block in SIZE_CROSS_BLOCKS:
                sizes = tuple(sorted(SIZE_BYTES))
            for order, aw_off, w_off in WRITE_ORDERS:
                for size in sizes:
                    # At least 1 so an offset of 1 always separates the channels.
                    depth = 1 + rng.randrange(0, 4)
                    profile = AxiTimingProfile(
                        aw_delay=aw_off * depth,
                        w_delay=w_off * depth,
                        b_ready_delay=rng.randrange(0, 3),
                        r_ready_delay=rng.randrange(0, 3),
                    )
                    mask = write_mask(info)
                    value = touch_write_value(info.reset, mask, rng)
                    witness = peers[rng.randrange(0, len(peers))] if peers else None
                    w_bit = rng.randrange(0, 32)
                    cells.append(OrderCell(order, info, value, size, profile, witness, w_bit))
        self.cells = tuple(cells)
        # Drawn after the cells, so the cells keep their seed-to-value mapping.
        self.id_leg = SameIdLeg.draw(rng, bus)
        # Drawn last for the same reason. m_axi only: see BP_REQUESTS.
        self.bp_leg = BackpressureLeg.draw(rng, self.regs, bus) if bus == "m_axi" else None

    def n_cells(self) -> int:
        wide = sum(1 for i in self.regs if i.block not in SIZE_CROSS_BLOCKS)
        narrow = len(self.regs) - wide
        return len(WRITE_ORDERS) * (wide + narrow * len(SIZE_BYTES))

    def n_witnessed(self) -> int:
        """Cells that carry the displacement check.

        A block with only one swept register offers no second register to
        write, so its cells prove the land contract alone. The count is
        stated here so the test can require exactly it rather than requiring
        merely that some cell ran.
        """
        return sum(1 for c in self.cells if c.witness is not None)

    def cross_cells(self) -> set[tuple[str, int]]:
        """Every (ordering, size) pair the sweep must report a compare for."""
        return {
            (order, SIZE_BYTES[s]) for order, _a, _w in WRITE_ORDERS for s in sorted(SIZE_BYTES)
        }

    def summary(self) -> str:
        orders = ",".join(o for o, _a, _w in WRITE_ORDERS)
        skips = " ".join(f"{k}={v}" for k, v in sorted(self.skipped.items()))
        return (
            f"seed={self.seed} bus={self.bus} regs={len(self.regs)} "
            f"blocks={len(self.blocks)} "
            f"cells={len(self.cells)}/{self.n_cells()} orders=[{orders}] "
            f"skipped: {skips}"
        )


class SepAxiOrderSweep:
    """Drives each cell and checks both ordering-bug signatures."""

    def __init__(self, test, *, bus: str = "s_axi") -> None:
        self.test = test
        # Which TB-driven bus this walk drives. s_axi is the CPU-LSU splice;
        # m_axi is the SMN inbound master, which reaches the same adapters
        # through the inbound filter, so a block that mishandles an ordering
        # has to be caught on both.
        self.bus = bus
        env = test.env
        self._agent_name = "env.axi_agent" if bus == "s_axi" else "env.ext_axi_agent"
        self._agent = env.axi_agent if bus == "s_axi" else env.ext_axi_agent
        self._mon = env.axi_monitor if bus == "s_axi" else env.ext_axi_monitor
        self._start = test.start_seq if bus == "s_axi" else test.start_ext_seq
        self.covered: dict[str, int] = defaultdict(int)
        self.cross_covered: dict[tuple[str, int], int] = defaultdict(int)
        self.blocks_hit: set[str] = set()
        self.witnessed = 0
        # Cells whose AW and W on the pins matched the cell, per transfer size.
        self.beats: dict[int, int] = defaultdict(int)
        # Cells whose B (R) waited for a drawn stall of at least one clock.
        self.stalled: dict[str, int] = defaultdict(int)
        self.stim_seen: dict[str, int] = defaultdict(int)
        self.hs_seen: dict[str, int] = defaultdict(int)
        self.dropped: dict[tuple[str, str, str, int], str] = {}

    def _driver(self):
        """The VIP master driver behind the SEP agent.

        Raises rather than returning None: without a timing handle no profile
        is applied, and the sweep would report orderings it never drove.
        """
        agent = self._agent
        seq = getattr(getattr(agent, "driver", None), "axi", None)
        drv = getattr(seq, "driver", None)
        if drv is None or not hasattr(drv, "set_timing"):
            raise RuntimeError(
                f"no VIP master with set_timing() behind "
                f"{self._agent_name}.driver.axi.driver on {self.bus}; the "
                f"ordering sweep cannot apply a timing profile and would "
                f"report cells it never drove"
            )
        return drv

    async def _rd(self, addr: int, *, size: int = SIZE_4B) -> tuple[int, int]:
        seq = SepAxiAccessSeq(
            f"ord_rd_0x{addr:08x}",
            op=SepAxiOp.READ,
            addr=addr,
            length=SIZE_BYTES[size],
            size=size,
        )
        await self._start(seq)
        return seq.resp_code, seq.rdata & 0xFFFF_FFFF

    async def _wr(self, addr: int, data: int, *, size: int = SIZE_4B) -> int:
        nbytes = SIZE_BYTES[size]
        # The item carries exactly nbytes; a wider value is a caller error the
        # driver reports as OverflowError rather than as a lane mismatch.
        seq = SepAxiAccessSeq(
            f"ord_wr_0x{addr:08x}",
            op=SepAxiOp.WRITE,
            addr=addr,
            wdata=data & ((1 << (8 * nbytes)) - 1),
            length=nbytes,
            size=size,
        )
        await self._start(seq)
        return seq.resp_code

    async def _commit(self, info: RegInfo, data: int, *, size: int = SIZE_4B) -> int:
        """One register write, honouring a shadowed register's two-write commit.

        A shadowed register latches on the second identical write, so a single
        write leaves the stored value unchanged and would read back as a lost
        write. The profile arms a one-shot release, so it shapes the FIRST
        write only: the committing second write always goes out same-cycle.
        The ordering under test is the one the register sees first, and the
        commit itself is not an ordered access.
        """
        resp = await self._wr(info.addr, data, size=size)
        if resp == RESP_OKAY and "SHADOWED" in info.name:
            resp = await self._wr(info.addr, data, size=size)
        return resp

    def _grade_beats(self, cell: OrderCell, pins: _PinWatch, writes: int) -> str | None:
        """CTRL-ORDER-BEAT: the profiled write went out at the size the cell asked for.

        The readback cannot tell a 1- or 2-byte write from a 4-byte beat whose
        WSTRB covers the same lanes, so the size cell is graded on the pins:
        each write is one AW with AWADDR at the register, AWLEN 0 and AWSIZE
        the cell's size, and one W with WLAST and the WSTRB of a narrow
        transfer at that address (IHI 0022H A3.4.3, Data read and write
        structure: the strobe marks the byte lanes the transfer addresses).
        Returns the failure, or None.
        """
        info = cell.info
        nbytes = SIZE_BYTES[cell.size]
        strb = ((1 << nbytes) - 1) << (info.addr % pins.strb_bytes)
        aws = [(a, ln, sz) for _c, _i, a, ln, sz in pins.aw]
        ws = [(last, st) for _c, last, st in pins.w]
        if aws != [(info.addr, 0, cell.size)] * writes or ws != [(1, strb)] * writes:
            return (
                f"write 0x{info.addr:08x} presented AW (addr, len, size) "
                f"{[(hex(a), ln, sz) for a, ln, sz in aws]} and W (wlast, wstrb) "
                f"{[(last, hex(st)) for last, st in ws]}, expected {writes} x "
                f"AW (0x{info.addr:08x}, 0, {cell.size}) and W (1, 0x{strb:x}); "
                f"the {nbytes}-byte cell did not go out as a {nbytes}-byte transfer"
            )
        return None

    async def _hold_ready(self, ch: str, clocks: int) -> None:
        """Hold BREADY or RREADY low until ``clocks`` clocks after VALID rises."""
        chan = self._driver().channels[f"{ch}_ready_delay"]
        clk, valid = cocotb.top.clk_i, getattr(cocotb.top, f"{self.bus}_{ch}valid")
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            if valid.value.is_resolvable and int(valid.value) == 1:
                break
        for _ in range(clocks):
            await RisingEdge(clk)
        chan.pause = False

    def _start_stall(self, ch: str, clocks: int):
        """Pause the response channel now, before the request it stalls is issued."""
        if not clocks:
            return None
        self._driver().channels[f"{ch}_ready_delay"].pause = True
        return cocotb.start_soon(self._hold_ready(ch, clocks))

    def _grade_stall(self, cell: OrderCell, pins: _PinWatch, ch: str, clocks: int) -> str | None:
        """CTRL-ORDER-BEAT: the first response on ``ch`` waited at least ``clocks`` clocks."""
        if pins.held[ch] < clocks:
            return (
                f"0x{cell.info.addr:08x} {ch.upper()}VALID waited {pins.held[ch]} clock(s) "
                f"for {ch.upper()}READY, drawn stall {clocks}"
            )
        self.stalled[ch] += clocks > 0
        return None

    async def run_cell(self, cell: OrderCell) -> tuple[str, str] | None:
        """None when the cell passed, else (record, failure)."""
        drv = self._driver()
        info = cell.info
        nbytes = SIZE_BYTES[cell.size]
        lane_mask = (1 << (8 * nbytes)) - 1
        # The compare covers the whole software-usable word, not just the
        # lanes written. A narrow write must deliver its own lanes AND leave
        # the others alone, and both halves of that have to hold under a
        # non-default channel ordering.
        mask = write_mask(info)
        tag = f"[{cell.order} {nbytes}B {info.block}.{info.name}]"
        # An empty mask compares nothing while still counting as covered, so it
        # is a build error rather than a silent pass.
        assert mask != 0, (
            f"{tag} has no software-usable bit; the compare would be vacuous "
            f"but would still count toward coverage"
        )
        assert mask & lane_mask, (
            f"{tag} has no software-usable bit in the written lanes; the "
            f"write could not be observed"
        )

        drv.set_timing(AxiTimingProfile())  # prime at default timing
        # Prime the complement across the whole word, so the written lanes
        # always change and the untouched lanes hold a value a widened strobe
        # would destroy. A prime of the reset value would leave the upper
        # lanes at zero, which a strobe-ignoring write also produces.
        prime = (info.reset & ~mask) | (~cell.value & mask)
        if await self._commit(info, prime) != RESP_OKAY:
            self.dropped[cell.key] = "prime write refused"
            return None
        resp, staged = await self._rd(info.addr)
        if resp != RESP_OKAY or (staged & mask) != (prime & mask):
            self.dropped[cell.key] = (
                f"prime readback 0x{staged:08x} != 0x{prime:08x} under mask 0x{mask:08x}"
            )
            return None

        mon = self._mon
        mon.arm_write_order()
        prof = cell.profile
        drv.set_timing(replace(prof, b_ready_delay=0, r_ready_delay=0))
        pins = _PinWatch(self.bus).start()
        stall = self._start_stall("b", prof.b_ready_delay)
        try:
            resp = await self._commit(info, cell.value, size=cell.size)
            await pins.settle()
            # Sample before the readback and the witness write, or the
            # measurement describes those instead of the profiled write.
            stim, hs = mon.last_write_stim, mon.last_write_hs
            cyc = mon.write_order_cycles
            if resp != RESP_OKAY:
                return (
                    LAND,
                    f"{tag} write 0x{info.addr:08x} resp={resp}, expected "
                    f"OKAY -- all three orderings are legal AXI",
                )
            beat_miss = self._grade_beats(cell, pins, 2 if "SHADOWED" in info.name else 1)
            beat_miss = beat_miss or self._grade_stall(cell, pins, "b", prof.b_ready_delay)
            if beat_miss is not None:
                return BEAT, f"{tag} {beat_miss}"
            # The AR goes out at default timing; only the R beat of the readback waits.
            drv.set_timing(AxiTimingProfile())
            stall = self._start_stall("r", prof.r_ready_delay)
            resp, after = await self._rd(info.addr)
            await pins.settle()
            beat_miss = self._grade_stall(cell, pins, "r", prof.r_ready_delay)
            if beat_miss is not None:
                return BEAT, f"{tag} {beat_miss}"
            self.beats[nbytes] += 1
        finally:
            pins.stop()
            if stall is not None:
                stall.cancel()
            drv.set_timing(AxiTimingProfile())

        if resp != RESP_OKAY:
            return LAND, f"{tag} readback resp={resp}"

        # The AXI lane rule (IHI 0022H A3.4.3): the addressed lanes take the
        # new data, every other lane keeps what it held. The strobe reaches the
        # register: hw/sys/sep/doc/fabric.adoc:24-25, "Write strobes remain
        # available on AXI4-Lite".
        want = (prime & ~lane_mask) | (cell.value & lane_mask)
        if (after & mask) != (want & mask):
            if (after & mask & lane_mask) == (prime & mask & lane_mask):
                hint = (
                    " -- the write did not land; an adapter that latches its "
                    "pending-write flag on AW accept and reads it the same "
                    "cycle W arrives fails exactly here"
                )
            elif (after & mask & ~lane_mask) != (prime & mask & ~lane_mask):
                hint = (
                    " -- the write reached lanes it did not address; the "
                    "strobe was widened somewhere on the path"
                )
            else:
                hint = ""
            return (
                LAND,
                f"{tag} 0x{info.addr:08x}: wrote 0x{cell.value:08x} over "
                f"0x{prime:08x}, read 0x{after:08x}, expected 0x{want:08x} "
                f"under mask 0x{mask:08x} ({cell.profile.summary()}){hint}",
            )

        # Displaced-write check: the NEXT write in this block must land on the
        # register it addresses, not on this one. A pending flag the ordering
        # left set commits the next W to the wrong target.
        if cell.witness is not None:
            wit = cell.witness
            wmask = write_mask(wit)
            resp, wbefore = await self._rd(wit.addr)
            if resp != RESP_OKAY:
                return (
                    DISPLACE,
                    f"{tag} witness {wit.block}.{wit.name} "
                    f"(0x{wit.addr:08x}) resp={resp} before the follow-on write",
                )
            # The follow-on value has to differ from what the witness already
            # holds. A value the register happens to contain would read back
            # correct even if the write never arrived, and the compare would
            # prove nothing. Flip one software-usable bit, chosen by the seed.
            bits = [b for b in range(32) if wmask & (1 << b)]
            flip = 1 << bits[cell.witness_bit % len(bits)]
            wvalue = (wbefore & 0xFFFF_FFFF) ^ flip

            resp = await self._commit(wit, wvalue)
            if resp != RESP_OKAY:
                return (
                    DISPLACE,
                    f"{tag} follow-on write to {wit.block}.{wit.name} "
                    f"(0x{wit.addr:08x}) resp={resp}, expected OKAY -- the "
                    f"{cell.order} access left the block unable to accept the "
                    f"next write",
                )
            resp, wafter = await self._rd(wit.addr)
            if resp != RESP_OKAY:
                return (
                    DISPLACE,
                    f"{tag} witness {wit.block}.{wit.name} readback "
                    f"resp={resp} after the follow-on write",
                )
            if (wafter & wmask) != (wvalue & wmask):
                return (
                    DISPLACE,
                    f"{tag} follow-on write to {wit.block}.{wit.name} "
                    f"(0x{wit.addr:08x}) wrote 0x{wvalue:08x} over "
                    f"0x{wbefore:08x}, read 0x{wafter:08x} under mask "
                    f"0x{wmask:08x} -- a pending-write flag left set by the "
                    f"{cell.order} access displaced the next write in the block",
                )
            # The swept register must not have taken the witness write either.
            resp, again = await self._rd(info.addr)
            if resp != RESP_OKAY:
                return DISPLACE, f"{tag} 0x{info.addr:08x} re-read resp={resp}"
            if (again & mask) != (want & mask):
                return (
                    DISPLACE,
                    f"{tag} 0x{info.addr:08x} changed to 0x{again:08x} when "
                    f"{wit.name} was written -- the {cell.order} access left "
                    f"this register latched as the target",
                )
            self.witnessed += 1

        self.test.logger.info(
            "CTRL-ORDER-STIM %s: requested=%s presented=%s handshake=%s "
            "(awv=%s wv=%s awhs=%s whs=%s) awsize=%d wstrb=0x%x %s.%s",
            "OK " if stim == cell.order else "DIFF",
            cell.order,
            stim,
            hs,
            *cyc,
            pins.aw[0][4],
            pins.w[0][2],
            info.block,
            info.name,
        )
        if stim != cell.order:
            return (
                STIM,
                f"{tag} requested {cell.order} but presented {stim} "
                f"(awvalid cycle {cyc[0]}, wvalid cycle {cyc[1]}); the "
                f"ordering under test never reached the bus",
            )
        # AXI lets a slave take AW and W in either order whatever order they
        # are presented in (IHI 0022H A3.3.1), so the handshake is logged above
        # and not graded.
        self.stim_seen[stim] += 1
        if hs is not None:
            self.hs_seen[hs] += 1
        self.covered[cell.order] += 1
        self.cross_covered[cell.cross_key] += 1
        self.blocks_hit.add(info.block)
        return None

    def _fail(self, rec: str, msg: str) -> None:
        line = f"{rec} FAIL: bus={self.bus} {msg}"
        self.test.logger.error("%s", line)
        raise AssertionError(line)

    async def _concurrent(self, leg: SameIdLeg, values: tuple[int, ...] | None) -> _PinWatch:
        """Issue one access per leg register on the leg ID, all from one cycle.

        ``values`` None issues reads; otherwise each register gets its value.
        """
        master = self._agent.driver.axi
        timeout_ns = int(BRIDGE_ID_TIMEOUT_CYCLES * self.test.cfg.sys_clk_period_ns)
        nbytes = SIZE_BYTES[SIZE_4B]
        kw = dict(
            size=SIZE_4B,
            id=leg.axi_id,
            check_response=False,
            timeout_ns=timeout_ns,
            allow_timeout=True,
        )
        self._driver().set_timing(AxiTimingProfile())
        lite_task, lite = self.test.watch_sys_csr_lite(write=values is not None, rsp=True)
        watch = _PinWatch(self.bus, lite).start()
        try:
            if values is None:
                calls = [master.read_bytes_result(i.addr, nbytes, **kw) for i in leg.regs]
            else:
                calls = [
                    master.write_bytes_result(i.addr, v.to_bytes(nbytes, "little"), **kw)
                    for i, v in zip(leg.regs, values)
                ]
            tasks = [cocotb.start_soon(c) for c in calls]
            results = [await t for t in tasks]
            await watch.settle()
        finally:
            watch.stop()
            lite_task.kill()
        stuck = [i.name for i, r in zip(leg.regs, results) if r.timed_out]
        if stuck:
            op = "read" if values is None else "write"
            self._fail(
                "CHK-BRIDGE-ID-ORDER",
                f"{op} id={leg.axi_id}: {stuck} got no response within "
                f"{BRIDGE_ID_TIMEOUT_CYCLES} clocks",
            )
        return watch

    def _grade_requests(self, op: str, leg: SameIdLeg, reqs: list) -> list[int]:
        """The leg's requests on the pins: leg ID each, each register once.

        Returns the request addresses in handshake order, which is the order
        the same-ID responses must follow.
        """
        addrs = [r[2] for r in reqs]
        ids = {r[1] for r in reqs}
        if ids != {leg.axi_id} or sorted(addrs) != sorted(i.addr for i in leg.regs):
            self._fail(
                "CHK-BRIDGE-ID-ORDER",
                f"{op} id={leg.axi_id}: requests on the pins "
                f"{[(r[1], hex(r[2])) for r in reqs]} are not the leg's "
                f"{len(leg.regs)} requests on one ID",
            )
        return addrs

    def _grade_depth(self, op: str, leg: SameIdLeg, w: _PinWatch) -> None:
        """CTRL-BRIDGE-ID-DEPTH: requests accepted by the first response's cycle.

        Counted on each side of the path against that side's own first
        response: on the pins, and at the system-CSR AXI-Lite port behind the
        bridge. The pins sit upstream of the inbound filter and the crossbar,
        and on s_axi the pin response path is long enough that a port taking one
        request at a time still accepts three before the first R reaches the
        pins. The AXI-Lite count stops at the first R (B) on that port, so a
        port that holds one request at a time counts one. Both counts must
        meet the floor.
        """
        reqs, resps = (w.ar, w.r) if op == "read" else (w.aw, w.b)
        ch, rsp = ("ar", "r") if op == "read" else ("aw", "b")
        if not resps:
            self._fail("CTRL-MISSING BRIDGE-ID-DEPTH", f"{op} id={leg.axi_id}: no response")
        first = resps[0][0]
        depth = sum(1 for r in reqs if r[0] <= first)
        words = {i.addr & ~0x7 for i in leg.regs}
        lite_depth = 0
        for a in w.lite:
            if a is None:
                if lite_depth:
                    break
            elif (a & ~0x7) in words:
                lite_depth += 1
        else:
            self._fail(
                "CTRL-MISSING BRIDGE-ID-DEPTH",
                f"{op} id={leg.axi_id}: no AXI-Lite {rsp.upper()} handshake after "
                f"{lite_depth} AXI-Lite {ch.upper()} handshake(s) of the leg",
            )
        if min(depth, lite_depth) < BRIDGE_ID_DEPTH_FLOOR:
            line = (
                f"CTRL-MISSING BRIDGE-ID-DEPTH: bus={self.bus} {op} id={leg.axi_id} "
                f"{ch}_before_first_{rsp}={depth} "
                f"lite_{ch}_before_first_lite_{rsp}={lite_depth} "
                f"floor {BRIDGE_ID_DEPTH_FLOOR}; the leg did not hold same-ID requests "
                "in flight through the system-CSR bridge, so its order check proves nothing"
            )
            self.test.logger.error("%s", line)
            raise AssertionError(line)
        self.test.logger.info(
            "CTRL-BRIDGE-ID-DEPTH PASS: bus=%s %s id=%d %s_before_first_%s=%d "
            "lite_%s_before_first_lite_%s=%d floor %d",
            self.bus,
            op,
            leg.axi_id,
            ch,
            rsp,
            depth,
            ch,
            rsp,
            lite_depth,
            BRIDGE_ID_DEPTH_FLOOR,
        )

    async def run_same_id_leg(self, leg: SameIdLeg) -> None:
        """Prime, then same-ID reads and writes in flight together; raise on a miss."""
        width = len(getattr(cocotb.top, f"{self.bus}_arid"))
        if width != ID_WIDTH[self.bus]:
            raise RuntimeError(
                f"{self.bus}_arid is {width} bits, ID_WIDTH says {ID_WIDTH[self.bus]}"
            )
        self.test.logger.info("INFO-BRIDGE-ID leg bus=%s %s", self.bus, leg.summary())
        self._driver().set_timing(AxiTimingProfile())
        prime = {}
        for info, value in zip(leg.regs, leg.primes):
            wresp = await self._wr(info.addr, value)
            rresp, got = await self._rd(info.addr)
            mask = write_mask(info)
            if wresp != RESP_OKAY or rresp != RESP_OKAY or (got & mask) != value:
                line = (
                    f"CTRL-MISSING BRIDGE-ID-PRIME: bus={self.bus} {info.name} "
                    f"(0x{info.addr:08x}) wrote 0x{value:08x} resp={wresp}, read "
                    f"0x{got:08x} resp={rresp} under mask 0x{mask:08x}"
                )
                self.test.logger.error("%s", line)
                raise AssertionError(line)
            prime[info.addr] = value
        self.test.logger.info(
            "CTRL-BRIDGE-ID-PRIME PASS: bus=%s %s",
            self.bus,
            " ".join(f"{i.name}=0x{v:08x}" for i, v in zip(leg.regs, leg.primes)),
        )
        names = {i.addr: i.name for i in leg.regs}

        # Reads: the k-th R beat of the ID answers the k-th AR on the pins.
        w = await self._concurrent(leg, None)
        order = self._grade_requests("read", leg, w.ar)
        self._grade_depth("read", leg, w)
        expected = list(order)
        if len(w.r) != len(expected):
            self._fail(
                "CHK-BRIDGE-ID-ORDER",
                f"read id={leg.axi_id}: {len(w.r)} R beat(s) for {len(expected)} reads",
            )
        beats = []
        for k, ((cyc, rid, rresp, rdata, rlast), addr) in enumerate(zip(w.r, expected)):
            got = lane_value(addr, SIZE_BYTES[SIZE_4B], rdata) if rdata >= 0 else -1
            beats.append(f"{names[addr]}=0x{got & 0xFFFF_FFFF:08x}@{cyc}")
            if (rid, rresp, rlast, got) != (leg.axi_id, RESP_OKAY, 1, prime[addr]):
                self._fail(
                    "CHK-BRIDGE-ID-ORDER",
                    f"read id={leg.axi_id} R beat #{k} at cycle {cyc}: rid={rid} "
                    f"rresp={rresp} rlast={rlast} data=0x{got & 0xFFFF_FFFF:08x}, "
                    f"expected rid={leg.axi_id} OKAY rlast=1 "
                    f"{names[addr]}=0x{prime[addr]:08x} (AR order "
                    f"{[names[a] for a in order]})",
                )
        self.test.logger.info(
            "CHK-BRIDGE-ID-ORDER PASS: bus=%s read id=%d R beats in AR order: %s",
            self.bus,
            leg.axi_id,
            " ".join(beats),
        )

        # Writes: the k-th B of the ID follows the k-th AW and W on the pins,
        # and each register then holds the value written to it.
        w = await self._concurrent(leg, leg.writes)
        order = self._grade_requests("write", leg, w.aw)
        self._grade_depth("write", leg, w)
        if len(w.b) != len(order) or len(w.w) != len(order):
            self._fail(
                "CHK-BRIDGE-ID-ORDER",
                f"write id={leg.axi_id}: {len(w.b)} B and {len(w.w)} W beat(s) "
                f"for {len(order)} writes",
            )
        for k, (
            (cyc, bid, bresp),
            (aw_cyc, _i, addr, _len, _sz),
            (w_cyc, wlast, _strb),
        ) in enumerate(zip(w.b, w.aw, w.w)):
            if (bid, bresp, wlast) != (leg.axi_id, RESP_OKAY, 1) or cyc <= max(aw_cyc, w_cyc):
                self._fail(
                    "CHK-BRIDGE-ID-ORDER",
                    f"write id={leg.axi_id} B #{k} at cycle {cyc}: bid={bid} "
                    f"bresp={bresp}, for {names[addr]} AW at {aw_cyc} W at {w_cyc} "
                    f"wlast={wlast}; expected bid={leg.axi_id} OKAY after both",
                )
        written = dict(zip((i.addr for i in leg.regs), leg.writes))
        landed = []
        for addr in order:
            rresp, got = await self._rd(addr)
            info = next(i for i in leg.regs if i.addr == addr)
            if rresp != RESP_OKAY or (got & write_mask(info)) != written[addr]:
                self._fail(
                    "CHK-BRIDGE-ID-ORDER",
                    f"write id={leg.axi_id}: {names[addr]} read 0x{got:08x} "
                    f"resp={rresp} after the same-ID writes, expected "
                    f"0x{written[addr]:08x}",
                )
            landed.append(f"{names[addr]}=0x{got:08x}")
        self.test.logger.info(
            "CHK-BRIDGE-ID-ORDER PASS: bus=%s write id=%d each B after the AW and W "
            "of its rank, landed: %s",
            self.bus,
            leg.axi_id,
            " ".join(landed),
        )

    async def _bp_issue(self, g: BackpressureGroup, values: tuple[int, ...] | None) -> _PinWatch:
        """Issue the group's accesses on distinct IDs with B or R held for g.hold."""
        master = self._agent.driver.axi
        timeout_ns = int((BRIDGE_ID_TIMEOUT_CYCLES + g.hold) * self.test.cfg.sys_clk_period_ns)
        nbytes = SIZE_BYTES[SIZE_4B]
        kw = dict(size=SIZE_4B, check_response=False, timeout_ns=timeout_ns, allow_timeout=True)
        if values is None:
            self._driver().set_timing(AxiTimingProfile(r_ready_delay=g.hold))
        else:
            self._driver().set_timing(AxiTimingProfile(b_ready_delay=g.hold))
        watch = _PinWatch(self.bus).start()
        try:
            if values is None:
                calls = [
                    master.read_bytes_result(i.addr, nbytes, id=axi_id, **kw)
                    for i, axi_id in zip(g.regs, g.ids)
                ]
            else:
                calls = [
                    master.write_bytes_result(i.addr, v.to_bytes(nbytes, "little"), id=axi_id, **kw)
                    for i, v, axi_id in zip(g.regs, values, g.ids)
                ]
            tasks = [cocotb.start_soon(c) for c in calls]
            results = [await t for t in tasks]
            await watch.settle()
        finally:
            watch.stop()
            self._driver().set_timing(AxiTimingProfile())
        stuck = [i.name for i, r in zip(g.regs, results) if r.timed_out]
        if stuck:
            op = "read" if values is None else "write"
            self._fail(
                "CHK-SI-BACKPRESSURE",
                f"{g.window} {op}: {stuck} got no response within "
                f"{BRIDGE_ID_TIMEOUT_CYCLES} clocks after a {g.hold}-clock hold",
            )
        return watch

    def _bp_ctrl(self, g: BackpressureGroup, op: str, reqs: list, resps: list, stall: int):
        """CTRL-SI-BACKPRESSURE: requests in flight before the first response,
        and responses that waited on the master."""
        first = resps[0][0] if resps else None
        depth = sum(1 for c, *_ in reqs if first is not None and c < first)
        floor = min(BP_DEPTH_FLOOR, len(g.regs))
        line = (
            f"bus={self.bus} {g.window} {op} hold={g.hold} requests_before_first_resp="
            f"{depth} floor {floor} resp_stall_cycles={stall}"
        )
        if depth < floor or stall < 1:
            line = (
                f"CTRL-MISSING SI-BACKPRESSURE: {line}; the responses did not queue "
                "behind a held ready, so the leg proves nothing about backpressure"
            )
            self.test.logger.error("%s", line)
            raise AssertionError(line)
        self.test.logger.info("CTRL-SI-BACKPRESSURE PASS: %s", line)

    async def run_backpressure_leg(self, leg: BackpressureLeg) -> None:
        """Distinct-ID writes then reads per allow window, B or R held; raise on a miss."""
        self.test.logger.info("INFO-SI-BACKPRESSURE leg bus=%s %s", self.bus, leg.summary())
        for g in leg.groups:
            names = {axi_id: i.name for i, axi_id in zip(g.regs, g.ids)}
            want = {axi_id: v for v, axi_id in zip(g.writes, g.ids)}
            masks = {axi_id: write_mask(i) for i, axi_id in zip(g.regs, g.ids)}
            for info, value in zip(g.regs, g.primes):
                wresp = await self._wr(info.addr, value)
                rresp, got = await self._rd(info.addr)
                if wresp != RESP_OKAY or rresp != RESP_OKAY or (got & write_mask(info)) != value:
                    line = (
                        f"CTRL-MISSING SI-BACKPRESSURE-PRIME: bus={self.bus} {info.block}."
                        f"{info.name} wrote 0x{value:08x} resp={wresp}, read 0x{got:08x} "
                        f"resp={rresp}"
                    )
                    self.test.logger.error("%s", line)
                    raise AssertionError(line)
            self.test.logger.info(
                "CTRL-SI-BACKPRESSURE-PRIME PASS: bus=%s %s n=%d %s",
                self.bus,
                g.window,
                len(g.regs),
                " ".join(f"{i.block}.{i.name}=0x{v:08x}" for i, v in zip(g.regs, g.primes)),
            )

            # Writes: each B carries its own ID and OKAY, and each register
            # then holds its value under the RDL write mask.
            w = await self._bp_issue(g, g.writes)
            self._bp_ctrl(g, "write", w.aw, w.b, w.stall["b"])
            bids = sorted(i for _c, i, _r in w.b)
            bad = [(names.get(i, i), r) for _c, i, r in w.b if r != RESP_OKAY]
            if bids != sorted(g.ids) or bad:
                self._fail(
                    "CHK-SI-BACKPRESSURE",
                    f"{g.window} write: B IDs {bids} expected {sorted(g.ids)}, non-OKAY {bad}",
                )
            landed = []
            for info, axi_id in zip(g.regs, g.ids):
                rresp, got = await self._rd(info.addr)
                if rresp != RESP_OKAY or (got & masks[axi_id]) != want[axi_id]:
                    self._fail(
                        "CHK-SI-BACKPRESSURE",
                        f"{g.window} write: {info.block}.{info.name} read 0x{got:08x} "
                        f"resp={rresp} after the held-B writes, expected "
                        f"0x{want[axi_id]:08x} under mask 0x{masks[axi_id]:08x}",
                    )
                landed.append(f"{info.name}=0x{got:08x}")
            self.test.logger.info(
                "CHK-SI-BACKPRESSURE PASS: bus=%s %s write ids=%s each B on its own ID "
                "OKAY, landed: %s",
                self.bus,
                g.window,
                sorted(g.ids),
                " ".join(landed),
            )

            # Reads: each R carries its own ID, OKAY, RLAST and the value written.
            w = await self._bp_issue(g, None)
            self._bp_ctrl(g, "read", w.ar, w.r, w.stall["r"])
            addr_of = {axi_id: i.addr for i, axi_id in zip(g.regs, g.ids)}
            seen = []
            for cyc, rid, rresp, rdata, rlast in w.r:
                if rid not in addr_of:
                    self._fail(
                        "CHK-SI-BACKPRESSURE",
                        f"{g.window} read: R at cycle {cyc} rid={rid} matches no request",
                    )
                if rdata < 0:
                    self._fail(
                        "CHK-SI-BACKPRESSURE",
                        f"{g.window} read: {names[rid]} rid={rid} rdata is X or Z, expected "
                        f"0x{want[rid]:08x} under mask 0x{masks[rid]:08x}",
                    )
                got = lane_value(addr_of[rid], SIZE_BYTES[SIZE_4B], rdata)
                if (rresp, rlast) != (RESP_OKAY, 1) or (got & masks[rid]) != want[rid]:
                    self._fail(
                        "CHK-SI-BACKPRESSURE",
                        f"{g.window} read: {names[rid]} rid={rid} rresp={rresp} "
                        f"rlast={rlast} data=0x{got & 0xFFFF_FFFF:08x}, expected OKAY "
                        f"rlast=1 0x{want[rid]:08x} under mask 0x{masks[rid]:08x}",
                    )
                seen.append(rid)
            if sorted(seen) != sorted(g.ids):
                self._fail(
                    "CHK-SI-BACKPRESSURE",
                    f"{g.window} read: R IDs {sorted(seen)} expected {sorted(g.ids)}",
                )
            self.test.logger.info(
                "CHK-SI-BACKPRESSURE PASS: bus=%s %s read ids=%s each R on its own ID "
                "OKAY RLAST with the written value",
                self.bus,
                g.window,
                sorted(g.ids),
            )

    def coverage_report(self, cfg: SepAxiOrderSweepCfg) -> str:
        want = {o for o, _a, _w in WRITE_ORDERS}
        missing = sorted(want - set(self.covered))
        cross_missing = sorted(cfg.cross_cells() - set(self.cross_covered))
        counts = " ".join(f"{k}={v}" for k, v in sorted(self.covered.items()))
        return (
            f"{counts}; blocks={len(self.blocks_hit)}/{len(cfg.blocks)}; "
            f"order x size {len(self.cross_covered)}/{len(cfg.cross_cells())}; "
            f"displacement witnesses={self.witnessed}"
            + (f"; NOT covered: {missing}" if missing else "")
            + (f"; order x size NOT covered: {cross_missing}" if cross_missing else "")
            + (f"; dropped: {len(self.dropped)}" if self.dropped else "")
        )


# Response-backpressure legs. They make responses queue inside the fabric,
# from two legal sources:
#
# * The SMN inbound master holds RREADY or BREADY low while several requests
#   are in flight. It reaches the mailboxes, the system CSRs and, through the
#   loopback, every local-crossbar target except CPU TCM, the reset controller
#   and System Periph (hw/sys/sep/doc/fabric.adoc, Interconnect). The inbound
#   filter blocks by default, so the legs open allow windows first.
# * The CPU-LSU master keeps RREADY and BREADY high and drives only the request
#   shape the LSU issues, but up to four tags in flight to different targets
#   make their responses meet at the LSU's crossbar port. The reset controller
#   and System Periph, which the inbound master cannot reach, are driven so.
READY_PRESSURE_SALT = 0x5245_4459
SW_RESET_N_ADDR = SEP_RESET_CTRL.addr("SW_RESET_N")
SW_RESET_N_MASK = SEP_RESET_CTRL.mask32("SW_RESET_N")
SW_RESET_N_RESET = SEP_RESET_CTRL.reset32("SW_RESET_N")
# The one SW_RESET_N field the LSU leg moves. No other access of the leg goes
# to HMAC, so its reset and isolation change no other response.
SW_RESET_N_MOVE = SEP_RESET_CTRL.field_mask("SW_RESET_N", "hmac_sw_rst_n")
# AxPROT of the SMN inbound master in these legs. The inbound filter matches
# prot[1] against allow_ns (hw/ip/axi_filter/doc/index.adoc), so the windows
# are programmed with allow_ns=1.
IN_PROT = 0b010
# The LSU request shape (hw/sys/sep/doc/cpu.adoc, AxPROT table): AxPROT 0b001,
# the attributes of ``lsu_attrs`` (AxCACHE, AxREGION, lock, qos and WUSER),
# AxUSER = SEP's source ID, and one of four tags as the AXI ID.
LSU_PROT = 0b001
LSU_TAGS = 4
# Clocks the inbound master holds RREADY (BREADY) low, counted from arming.
# A register or SRAM access retires in tens of clocks, so every response of a
# held leg is presented while READY is low.
HELD_CYCLES = 192
# Words per held target; the selftest keeps at least this many.
HELD_MIN_WORDS = 3
HELD_MAX_WORDS = 8
# Requests of a held set accepted before the first response. No SEP document
# states how many requests the path accepts, so this is a stimulus condition.
# Three is one more than a two-entry register stage at the port can take.
HELD_DEPTH_FLOOR = 3
# (label, blocks) of each local-crossbar target the held legs drive.
HELD_TARGETS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("dma_csr", ("SECURE_DMA",)),
    ("crypto", ("OTBN", "HMAC", "KMAC")),
    ("io", ("SPI_CONTROLLER",)),
)
# The register of each block of a multi-block target that every seed holds.
HELD_BLOCK_REG = "INTR_ENABLE"
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")
SRAM_SIZE = sym("SEP_SRAM_MEM_SIZE")
SRAM_PAGE = 0x1000
# The system-CSR leg: writes to the scratch register bank held unanswered on
# two IDs, then reads to the same bank while BREADY is low.
SYSCSR_BLOCK = BRIDGE_ID_BLOCK
SYSCSR_HOLD_CYCLES = 256
SYSCSR_READS = 3
# (register slot, ID slot) of each write in issue order. Slot 0 is written
# twice on one ID, so same-ID writes must reach the bank in order (IHI 0022 A6).
SYSCSR_WRITE_PLAN: tuple[tuple[int, int], ...] = ((0, 0), (1, 1), (0, 0), (2, 1), (3, 0), (4, 1))
# Accepted before the first B. Three AW hold both writes of slot 0 in flight, and
# three of either is one more than a two-entry register stage at the port takes.
SYSCSR_AW_FLOOR = 3
SYSCSR_AR_FLOOR = 3
LSU_ROUNDS = 24
LSU_WORDS_PER_TARGET = 4
# Redraws of one register value before the configuration is refused.
WORD_DRAWS = 1000
READY_TIMEOUT_CYCLES = 8000


@dataclass(frozen=True)
class Word:
    """One 32-bit location: its target, software mask and the leg's two values."""

    target: str
    name: str
    addr: int
    mask: int
    prime: int
    new: int


def _reg_word(target: str, info: RegInfo | MemWord, rng: SepSeededRng) -> Word:
    mask = write_mask(info)
    prime = touch_write_value(info.reset, mask, rng)
    return Word(target, f"{info.block}.{info.name}", info.addr, mask, prime, prime ^ mask)


def _sram_words(rng: SepSeededRng, page: int, n: int) -> tuple[Word, ...]:
    offs = rng.sample(range(0, SRAM_PAGE, 4), n)
    out = []
    # Distinct and non-zero: SRAM reads zero after the bring-up init.
    primes: list[int] = []
    while len(primes) < n:
        v = rng.randrange(1, 1 << 32)
        if v not in primes:
            primes.append(v)
    for off, prime in zip(offs, primes):
        out.append(
            Word(
                "sram",
                f"SRAM+0x{page + off - SRAM_BASE:05x}",
                page + off,
                0xFFFF_FFFF,
                prime,
                prime ^ 0xFFFF_FFFF,
            )
        )
    return tuple(out)


def distinct_words(
    target: str, regs: list[RegInfo] | list[MemWord], rng: SepSeededRng
) -> tuple[Word, ...]:
    """One word per register, every two told apart under either register's mask."""
    words: dict[int, Word] = {}
    # Narrow masks first: they have the fewest values to choose from.
    for i in sorted(regs, key=lambda r: write_mask(r).bit_count()):
        for _ in range(WORD_DRAWS):
            w = _reg_word(target, i, rng)
            if _distinct((*words.values(), w)):
                words[i.addr] = w
                break
        else:
            raise ValueError(f"{target}: no distinct value for {i.block}.{i.name}")
    return tuple(words[i.addr] for i in regs)


def _distinct(words: tuple[Word, ...]) -> bool:
    """Every two primes, and every two new values, differ on the bits both words hold.

    The word of one register then never passes as the word of another, in an
    exchange or in one direction only.
    """
    return all(
        (a.prime ^ b.prime) & a.mask & b.mask and (a.new ^ b.new) & a.mask & b.mask
        for k, a in enumerate(words)
        for b in words[:k]
    )


def exchange_seen(words: tuple[Word, ...]) -> bool:
    """Of every two words, an exchange of the new values fails the compare of at least one.

    This holds for words of different targets, whose narrow masks can offer
    fewer values than ``_distinct`` needs.
    """
    return all((a.new ^ b.new) & (a.mask | b.mask) for k, a in enumerate(words) for b in words[:k])


def _held_pool(blocks: tuple[str, ...]) -> list[RegInfo]:
    regs, _ = sweep_candidates("m_axi")
    return [i for i in regs if i.block in blocks and "SHADOWED" not in i.name and write_mask(i)]


@dataclass(frozen=True)
class HeldTarget:
    label: str
    words: tuple[Word, ...]
    read_ids: tuple[int, ...]
    write_ids: tuple[int, ...]


@dataclass(frozen=True)
class LsuOp:
    tag: int
    word: Word
    write: bool
    # The write data, or the value the read must return.
    value: int


class SepReadyPressureCfg:
    """The backpressure legs of one seed, drawn on their own salted stream."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed)
        ids = range(1 << ID_WIDTH["m_axi"])
        pages = rng.sample(range(1, SRAM_SIZE // SRAM_PAGE), 2)
        held_page, lsu_page = (SRAM_BASE + p * SRAM_PAGE for p in pages)

        targets = []
        for label, blocks in HELD_TARGETS:
            pool = _held_pool(blocks)
            fixed = [i for i in pool if len(blocks) > 1 and i.name == HELD_BLOCK_REG]
            rest = [i for i in pool if i not in fixed]
            picked = fixed + rng.sample(rest, min(HELD_MAX_WORDS - len(fixed), len(rest)))
            rng.shuffle(picked)
            words = distinct_words(label, picked, rng)
            targets.append(
                HeldTarget(
                    label,
                    words,
                    tuple(rng.sample(ids, len(words))),
                    tuple(rng.sample(ids, len(words))),
                )
            )
        sram = _sram_words(rng, held_page, HELD_MAX_WORDS)
        targets.append(
            HeldTarget(
                "sram", sram, tuple(rng.sample(ids, len(sram))), tuple(rng.sample(ids, len(sram)))
            )
        )
        self.held = tuple(targets)
        self.windows = M_AXI_ALLOW_WINDOWS

        cold = [i for i in iter_register_walk().regs if i.block == SYSCSR_BLOCK]
        rng.shuffle(cold)
        self.sys_words = tuple(_reg_word("sys_csr", i, rng) for i in cold)
        n_w = 1 + max(k for k, _ in SYSCSR_WRITE_PLAN)
        self.sys_reads = self.sys_words[n_w : n_w + SYSCSR_READS]
        self.sys_write_ids = tuple(rng.sample(ids, 2))
        self.sys_read_ids = tuple(rng.sample(ids, SYSCSR_READS))
        model = {w.addr: w.prime for w in self.sys_words[:n_w]}
        writes = []
        for k, slot in SYSCSR_WRITE_PLAN:
            w = self.sys_words[k]
            v = touch_write_value(model[w.addr], w.mask, rng)
            model[w.addr] = v
            writes.append((w, self.sys_write_ids[slot], v))
        self.sys_writes = tuple(writes)
        self.sys_final = model

        rst = Word(
            "reset_ctrl",
            "SEP_RESET_CTRL.SW_RESET_N",
            SW_RESET_N_ADDR,
            SW_RESET_N_MASK,
            SW_RESET_N_RESET,
            SW_RESET_N_RESET,
        )
        self.rst = rst
        warm = [i for i in iter_register_walk().regs if i.block == "SEP_SCRATCH_WRAP_SCRATCH_WARM"]
        dma = _held_pool(("SECURE_DMA",))
        others = (
            [_reg_word("sys_periph", i, rng) for i in rng.sample(warm, LSU_WORDS_PER_TARGET)]
            + [_reg_word("dma_csr", i, rng) for i in rng.sample(dma, LSU_WORDS_PER_TARGET)]
            + list(_sram_words(rng, lsu_page, LSU_WORDS_PER_TARGET))
        )
        self.lsu_words = tuple(others)
        model = {w.addr: w.prime for w in others}
        model[rst.addr] = rst.prime
        rounds = []
        for n in range(LSU_ROUNDS):
            picks = [rst] + rng.sample(others, LSU_TAGS - 1)
            # A second reset-controller access on the last tag in about half
            # the rounds, so that block sees a request while one is in flight.
            # AXI orders no read against a write, so SW_RESET_N moves only in a
            # round with one access to it. The first round moves it on every seed.
            pair = bool(rng.randrange(0, 2)) and n > 0
            if pair:
                picks[-1] = rst
            ops = []
            for tag, w in enumerate(picks):
                write = bool(rng.randrange(0, 2))
                if tag == 0 and n == 0:
                    write = True
                if write:
                    if w is rst:
                        v = model[w.addr] ^ (0 if pair else SW_RESET_N_MOVE)
                    else:
                        v = touch_write_value(model[w.addr], w.mask, rng)
                    ops.append(LsuOp(tag, w, True, v))
                else:
                    ops.append(LsuOp(tag, w, False, model[w.addr]))
            for op in ops:
                if op.write:
                    model[op.word.addr] = op.value
            rounds.append(tuple(ops))
            # Each round is followed by a read of its words on the same tags, so
            # every write is read back before the next write to its word.
            rounds.append(tuple(LsuOp(op.tag, op.word, False, model[op.word.addr]) for op in ops))
        self.lsu_rounds = tuple(rounds)
        self.lsu_final = model

    def lsu_counts(self) -> dict[str, int]:
        out: dict[str, int] = defaultdict(int)
        for rnd in self.lsu_rounds:
            for op in rnd:
                out[f"{op.word.target}_{'wr' if op.write else 'rd'}"] += 1
        return dict(out)

    def summary(self) -> str:
        held = " ".join(f"{t.label}={len(t.words)}" for t in self.held)
        return (
            f"seed={self.seed} held[{held}] hold={HELD_CYCLES} "
            f"sys_csr writes={len(self.sys_writes)} ids={self.sys_write_ids} "
            f"reads={len(self.sys_reads)} hold={SYSCSR_HOLD_CYCLES} "
            f"lsu rounds={len(self.lsu_rounds)} tags={LSU_TAGS}"
        )


class SepReadyPressure:
    """Runs the backpressure legs; every response and every word is graded."""

    def __init__(self, test, cfg: SepReadyPressureCfg) -> None:
        self.test = test
        self.cfg = cfg
        self._sweep = {bus: SepAxiOrderSweep(test, bus=bus) for bus in ("s_axi", "m_axi")}
        self._timeout_ns = int(READY_TIMEOUT_CYCLES * test.cfg.sys_clk_period_ns)
        self._filt = None

    def _fail(self, rec: str, msg: str) -> None:
        line = f"{rec} FAIL: {msg}"
        self.test.logger.error("%s", line)
        raise AssertionError(line)

    def _master(self, bus: str):
        return self._sweep[bus]._agent.driver.axi

    def _kw(self, bus: str, addr: int, axi_id: int, *, write: bool = False) -> dict:
        kw = dict(
            size=SIZE_4B,
            id=axi_id,
            check_response=False,
            timeout_ns=self._timeout_ns,
            allow_timeout=True,
        )
        if bus == "s_axi":
            kw.update(prot=LSU_PROT, user=SEP_SOURCE_ID, attrs=lsu_attrs(addr, write=write))
        else:
            kw.update(prot=IN_PROT)
        return kw

    async def _read(self, bus: str, addr: int, axi_id: int):
        return await self._master(bus).read_bytes_result(addr, 4, **self._kw(bus, addr, axi_id))

    async def _write(self, bus: str, addr: int, value: int, axi_id: int):
        payload = (value & 0xFFFF_FFFF).to_bytes(4, "little")
        return await self._master(bus).write_bytes_result(
            addr, payload, **self._kw(bus, addr, axi_id, write=True)
        )

    def _check(
        self,
        rec: str,
        what: str,
        res,
        axi_id: int,
        expect: int | None,
        mask: int,
        pin: tuple[int | None, int | None] | None = None,
    ) -> None:
        """OKAY, the issued ID echoed on the response pins, and the read value.

        ``pin`` is the (ID, response code) of the pin beat ``_pin_ids`` matched
        to a concurrent transaction; a serial transaction leaves it ``None``
        and takes the VIP's own ID capture.
        """
        got = None
        if expect is not None and not res.timed_out:
            got = int.from_bytes(res.data_bytes[:4], "little")
        seen = res.observed_id if pin is None else pin[0]
        bad = (
            res.timed_out
            or res.resp != RESP_OKAY
            or seen is None
            or int(seen) != axi_id
            or (pin is not None and pin[1] != res.resp)
            or (got is not None and (got & mask) != (expect & mask))
        )
        if bad:
            shown = "-" if got is None else f"0x{got:08x}"
            want = "" if expect is None else f" data 0x{expect & mask:08x} under 0x{mask:08x}"
            pin_resp = "" if pin is None else f" pin_resp={pin[1]}"
            self._fail(
                rec,
                f"{what}: timed_out={res.timed_out} resp={res.resp}{pin_resp} id={seen} "
                f"data={shown}; expected OKAY id={axi_id}{want}",
            )

    def _pin_ids(
        self, rec: str, what: str, watch: _PinWatch, ch: str, issued: list[int]
    ) -> list[tuple[int | None, int | None]]:
        """The (ID, response code) of the completing pin beat each transaction owns.

        The VIP's per-transaction ID capture takes the first completing beat
        after the call, which belongs to that call only when transactions are
        serial. For concurrent ones, the n-th transaction issued on an ID owns
        the n-th completing beat that carries that ID (same-ID responses return
        in issue order, IHI 0022 A6). That holds only if the pin saw exactly the
        issued requests per ID, so a request count per ID that differs from the
        issued count fails. A transaction with no completing beat gets
        ``(None, None)``; a completing beat that no transaction owns fails.
        """
        req_ch = "ar" if ch == "r" else "aw"
        reqs = dict(sorted(Counter(beat[1] for beat in getattr(watch, req_ch)).items()))
        want = dict(sorted(Counter(issued).items()))
        if reqs != want:
            self._fail(
                rec,
                f"{what}: {req_ch.upper()} requests per ID {reqs} differ from the issued "
                f"count per ID {want}",
            )
        beats = watch.r if ch == "r" else watch.b
        queues: dict[int, list] = defaultdict(list)
        for beat in beats:
            if ch == "b" or beat[4] == 1:
                queues[beat[1]].append(beat)
        out: list[tuple[int | None, int | None]] = []
        for axi_id in issued:
            q = queues.get(axi_id)
            beat = q.pop(0) if q else None
            out.append((None, None) if beat is None else (beat[1], beat[2]))
        stray = sorted((b[0], b[1]) for q in queues.values() for b in q)
        if stray:
            self._fail(
                rec,
                f"{what}: completing {ch.upper()} beat(s) (cycle, id) {stray} answer no "
                "issued transaction",
            )
        return out

    async def _prime(self, bus: str, words, rec: str) -> None:
        for w in words:
            wres = await self._write(bus, w.addr, w.prime, 0)
            rres = await self._read(bus, w.addr, 0)
            got = int.from_bytes(rres.data_bytes[:4], "little") if not rres.timed_out else -1
            if (
                wres.timed_out
                or rres.timed_out
                or RESP_OKAY != wres.resp
                or RESP_OKAY != rres.resp
                or (got & w.mask) != (w.prime & w.mask)
            ):
                self._fail(
                    f"CTRL-MISSING {rec}-PRIME",
                    f"bus={bus} {w.name} (0x{w.addr:08x}) wrote 0x{w.prime:08x} "
                    f"resp={wres.resp}, read 0x{got & 0xFFFF_FFFF:08x} resp={rres.resp}",
                )
        self.test.logger.info("CTRL-%s-PRIME PASS: bus=%s %d word(s)", rec, bus, len(words))

    async def open_inbound(self) -> None:
        """Allow windows for the inbound master; nothing else changes the path."""
        from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter, SepInboundFilterCfg

        self._filt = SepInboundFilter(self.test)
        await self._filt.disable_all()
        for entry, (name, lo, hi) in enumerate(self.cfg.windows):
            rule = SepInboundFilterCfg(entry=entry, allow_addr=lo)
            await self._filt.program_rule(
                rule, read_allowed=True, write_allowed=True, end_addr=hi, allow_ns=True
            )
            self.test.logger.info(
                "INFO-READY inbound entry %d allows %s 0x%08x..0x%08x r+w", entry, name, lo, hi
            )

    async def close_inbound(self) -> None:
        if self._filt is not None:
            await self._filt.disable_all()

    async def _held(self, bus: str, profile: AxiTimingProfile, calls) -> tuple[list, _PinWatch]:
        drv = self._sweep[bus]._driver()
        watch = _PinWatch(bus).start()
        drv.set_timing(profile)
        try:
            tasks = [cocotb.start_soon(c) for c in calls]
            results = [await t for t in tasks]
            await watch.settle()
        finally:
            watch.stop()
            drv.set_timing(AxiTimingProfile())
        return results, watch

    def _grade_hold(self, rec: str, what: str, watch: _PinWatch, ch: str) -> str:
        """A response waited at the master with READY low, behind several accepted requests."""
        first = watch.first_response(ch)
        depth = watch.accepted_before("ar" if ch == "r" else "aw", first)
        stall = watch.held[ch]
        if first is None or stall == 0:
            self._fail(
                f"CTRL-MISSING {rec}-PIN-HOLD",
                f"{what}: {ch} VALID never met READY low before the first {ch} (stall=0); the "
                "responses were not held",
            )
        if depth < HELD_DEPTH_FLOOR:
            self._fail(
                f"CTRL-MISSING {rec}-PIN-HOLD",
                f"{what}: {depth} request(s) accepted before the first {ch} response, "
                f"floor {HELD_DEPTH_FLOOR}; the requests were not in flight together",
            )
        self.test.logger.info(
            "CTRL-%s-PIN-HOLD PASS: %s %s_stall=%d requests_before_first_%s=%d floor %d",
            rec,
            what,
            ch,
            stall,
            ch,
            depth,
            HELD_DEPTH_FLOOR,
        )
        return f"{ch}_stall={stall} depth={depth}"

    async def run_held_target(self, t: HeldTarget) -> None:
        """Reads with RREADY held, writes with BREADY held, then the readback."""
        bus = "m_axi"
        await self._prime(bus, t.words, "HELD-RSP")
        results, watch = await self._held(
            bus,
            AxiTimingProfile(r_ready_delay=HELD_CYCLES),
            [self._read(bus, w.addr, i) for w, i in zip(t.words, t.read_ids)],
        )
        rhold = self._grade_hold("HELD-RSP", f"{t.label} reads", watch, "r")
        pins = self._pin_ids("CHK-HELD-RSP", f"{t.label} reads", watch, "r", list(t.read_ids))
        for w, i, res, pin in zip(t.words, t.read_ids, results, pins):
            self._check(
                "CHK-HELD-RSP", f"{t.label} held read {w.name}", res, i, w.prime, w.mask, pin
            )
        results, watch = await self._held(
            bus,
            AxiTimingProfile(b_ready_delay=HELD_CYCLES),
            [self._write(bus, w.addr, w.new, i) for w, i in zip(t.words, t.write_ids)],
        )
        bhold = self._grade_hold("HELD-RSP", f"{t.label} writes", watch, "b")
        pins = self._pin_ids("CHK-HELD-RSP", f"{t.label} writes", watch, "b", list(t.write_ids))
        for w, i, res, pin in zip(t.words, t.write_ids, results, pins):
            self._check("CHK-HELD-RSP", f"{t.label} held write {w.name}", res, i, None, w.mask, pin)
        for w in t.words:
            res = await self._read(bus, w.addr, 0)
            self._check("CHK-HELD-RSP", f"{t.label} readback {w.name}", res, 0, w.new, w.mask)
        self.test.logger.info(
            "CHK-HELD-RSP PASS: target=%s %d read(s) under RREADY hold (%s) and %d write(s) "
            "under BREADY hold (%s) answered OKAY on their IDs with the primed and written values: %s",
            t.label,
            len(t.words),
            rhold,
            len(t.words),
            bhold,
            ", ".join(w.name for w in t.words),
        )

    async def run_syscsr_held_b(self) -> None:
        """Writes to the scratch bank held unanswered, then reads to the same bank."""
        bus = "m_axi"
        cfg = self.cfg
        await self._prime(bus, cfg.sys_words, "SYSCSR")
        plan = list(cfg.sys_writes)
        drv = self._sweep[bus]._driver()
        watch = _PinWatch(bus).start()
        drv.set_timing(AxiTimingProfile(b_ready_delay=SYSCSR_HOLD_CYCLES))
        try:
            wtasks = [cocotb.start_soon(self._write(bus, w.addr, v, i)) for w, i, v in plan]
            # Pacing only: the reads go out once three writes are accepted, or
            # after half the hold. CTRL-SYSCSR-PIN-HOLD grades the accepted counts.
            for _ in range(SYSCSR_HOLD_CYCLES // 2):
                if len(watch.aw) >= SYSCSR_AW_FLOOR:
                    break
                await RisingEdge(cocotb.top.clk_i)
            rtasks = [
                cocotb.start_soon(self._read(bus, w.addr, i))
                for w, i in zip(cfg.sys_reads, cfg.sys_read_ids)
            ]
            wres = [await t for t in wtasks]
            rres = [await t for t in rtasks]
            await watch.settle()
        finally:
            watch.stop()
            drv.set_timing(AxiTimingProfile())

        first_b = watch.first_response("b")
        aw_held = watch.accepted_before("aw", first_b)
        ar_held = watch.accepted_before("ar", first_b)
        r_held = watch.accepted_before("r", first_b)
        if first_b is None or watch.held["b"] == 0:
            self._fail(
                "CTRL-MISSING SYSCSR-PIN-HOLD",
                f"B VALID never met BREADY low before the first B (b_stall={watch.held['b']}); the "
                "writes were not held",
            )
        if aw_held < SYSCSR_AW_FLOOR or ar_held < SYSCSR_AR_FLOOR:
            self._fail(
                "CTRL-MISSING SYSCSR-PIN-HOLD",
                f"{aw_held} AW and {ar_held} AR accepted before the first B, floor "
                f"{SYSCSR_AW_FLOOR} AW and {SYSCSR_AR_FLOOR} AR; the reads did not meet the "
                "held writes",
            )
        self.test.logger.info(
            "CTRL-SYSCSR-PIN-HOLD PASS: b_stall=%d aw_before_first_b=%d floor %d "
            "ar_before_first_b=%d floor %d",
            watch.held["b"],
            aw_held,
            SYSCSR_AW_FLOOR,
            ar_held,
            SYSCSR_AR_FLOOR,
        )
        self.test.logger.info(
            "INFO-SYSCSR-AR-STALL: before the first B the path accepted %d of %d AW and "
            "%d of %d AR and returned %d R; m_axi ar_stall=%d aw_stall=%d w_stall=%d",
            aw_held,
            len(cfg.sys_writes),
            ar_held,
            len(cfg.sys_reads),
            r_held,
            watch.stall["ar"],
            watch.stall["aw"],
            watch.stall["w"],
        )
        wpins = self._pin_ids(
            "CHK-SYSCSR-HELD-B", "writes", watch, "b", [i for _w, i, _v in cfg.sys_writes]
        )
        rpins = self._pin_ids("CHK-SYSCSR-HELD-B", "reads", watch, "r", list(cfg.sys_read_ids))
        for k, ((w, i, _v), res, pin) in enumerate(zip(cfg.sys_writes, wres, wpins)):
            self._check("CHK-SYSCSR-HELD-B", f"write #{k} {w.name}", res, i, None, w.mask, pin)
        for w, i, res, pin in zip(cfg.sys_reads, cfg.sys_read_ids, rres, rpins):
            self._check("CHK-SYSCSR-HELD-B", f"read {w.name}", res, i, w.prime, w.mask, pin)
        landed = []
        for w in cfg.sys_words:
            if w.addr not in cfg.sys_final:
                continue
            res = await self._read(bus, w.addr, 0)
            self._check(
                "CHK-SYSCSR-HELD-B", f"readback {w.name}", res, 0, cfg.sys_final[w.addr], w.mask
            )
            got = int.from_bytes(res.data_bytes[:4], "little")
            landed.append(f"{w.name}=0x{got:08x}")
        self.test.logger.info(
            "CHK-SYSCSR-HELD-B PASS: %d write(s) on IDs %s and %d read(s) under BREADY hold "
            "answered OKAY on their IDs; reads returned the primed words; landed %s",
            len(cfg.sys_writes),
            cfg.sys_write_ids,
            len(cfg.sys_reads),
            " ".join(landed),
        )

    def _grade_shape(self, watch: _PinWatch, done: list) -> None:
        """Every request of the rounds left the pins in the LSU request shape."""
        fixed = {
            "len": 0,
            "size": 2,
            "burst": 1,
            "lock": 0,
            "cache": 0,
            "prot": LSU_PROT,
            "qos": 0,
            "user": SEP_SOURCE_ID,
        }
        bad = [
            f"{ch} 0x{addr:08x} {attrs}"
            for ch, addr, attrs in watch.shapes
            if attrs != {**fixed, "region": addr >> 28}
        ]
        bad += [f"w wuser=0x{u:x}" for u in watch.wusers if u != SEP_SOURCE_ID]
        seen = Counter(ch for ch, *_ in watch.shapes)
        writes = sum(op.write for _n, op, _r in done)
        want = {"ar": len(done) - writes, "aw": writes, "w": writes}
        got = {"ar": seen["ar"], "aw": seen["aw"], "w": len(watch.wusers)}
        if bad or got != want:
            self._fail(
                "CTRL-MISSING LSU-SHAPE",
                f"handshakes {got}, expected {want}; off the LSU shape: {'; '.join(bad[:4])}",
            )
        self.test.logger.info(
            "CTRL-LSU-SHAPE PASS: ar=%d aw=%d w=%d handshake(s) in the LSU request shape",
            got["ar"],
            got["aw"],
            got["w"],
        )

    async def run_lsu_collide(self) -> None:
        """Four LSU tags per round to the reset controller and other targets at once."""
        bus = "s_axi"
        cfg = self.cfg
        self._sweep[bus]._driver().set_timing(AxiTimingProfile())
        res = await self._read(bus, cfg.rst.addr, 0)
        self._check("CHK-LSU-COLLIDE", "SW_RESET_N at entry", res, 0, cfg.rst.prime, cfg.rst.mask)
        await self._prime(bus, cfg.lsu_words, "LSU-COLLIDE")
        watch = _PinWatch(bus, shape=True).start()
        done = []
        try:
            for n, rnd in enumerate(cfg.lsu_rounds):
                calls = [
                    self._write(bus, op.word.addr, op.value, op.tag)
                    if op.write
                    else self._read(bus, op.word.addr, op.tag)
                    for op in rnd
                ]
                results = [await t for t in [cocotb.start_soon(c) for c in calls]]
                done.extend((n, op, r) for op, r in zip(rnd, results))
            await watch.settle()
        finally:
            watch.stop()
        pins = {}
        for ch, write in (("b", True), ("r", False)):
            idx = [k for k, (_n, op, _r) in enumerate(done) if op.write is write]
            tags = [done[k][1].tag for k in idx]
            pins.update(zip(idx, self._pin_ids("CHK-LSU-COLLIDE", ch, watch, ch, tags)))
        for k, (n, op, r) in enumerate(done):
            self._check(
                "CHK-LSU-COLLIDE",
                f"round {n} tag {op.tag} {'write' if op.write else 'read'} {op.word.name}",
                r,
                op.tag,
                None if op.write else op.value,
                op.word.mask,
                pins[k],
            )
        held, moves = cfg.rst.prime, 0
        for _n, op, r in done:
            if op.word is cfg.rst and not op.write:
                got = int.from_bytes(r.data_bytes[:4], "little") & cfg.rst.mask
                moves += got != held
                held = got
        # Release every engine the walk needs before the walk starts.
        r = await self._write(bus, cfg.rst.addr, cfg.rst.prime, 0)
        self._check("CHK-LSU-COLLIDE", "restore write SW_RESET_N", r, 0, None, cfg.rst.mask)
        for w, want in (
            (cfg.rst, cfg.rst.prime),
            *((w, cfg.lsu_final[w.addr]) for w in cfg.lsu_words),
        ):
            r = await self._read(bus, w.addr, 0)
            self._check("CHK-LSU-COLLIDE", f"readback {w.name}", r, 0, want, w.mask)
        self._grade_shape(watch, done)
        full = watch.full_rounds(LSU_TAGS)
        if full != len(cfg.lsu_rounds):
            self._fail(
                "CTRL-MISSING LSU-PIN-DEPTH",
                f"{full} of {len(cfg.lsu_rounds)} round(s) had all {LSU_TAGS} tags in flight",
            )
        self.test.logger.info(
            "CTRL-LSU-PIN-DEPTH PASS: %d of %d round(s) had all %d tags in flight",
            full,
            len(cfg.lsu_rounds),
            LSU_TAGS,
        )
        self.test.logger.info(
            "CHK-LSU-COLLIDE PASS: %d round(s) of %d tags, every response OKAY on its tag "
            "with the modelled value, SW_RESET_N read back moved %d time(s) and restored to its "
            "RDL reset 0x%08x; %s",
            len(cfg.lsu_rounds),
            LSU_TAGS,
            moves,
            cfg.rst.prime,
            " ".join(f"{k}={v}" for k, v in sorted(cfg.lsu_counts().items())),
        )


def _selftest() -> None:
    cfg = SepAxiOrderSweepCfg(1)
    assert cfg.regs, "no registers in the ordering sweep"
    assert len(cfg.cells) == cfg.n_cells(), f"{len(cfg.cells)} cells"
    # Every ordering present on every register, every seed.
    for seed in (1, 2, 3):
        c = SepAxiOrderSweepCfg(seed)
        by_reg: dict[tuple[str, str], set[str]] = defaultdict(set)
        for cell in c.cells:
            by_reg[(cell.info.block, cell.info.name)].add(cell.order)
            assert cell.profile.write_order == cell.order, (
                f"profile {cell.profile.summary()} is not {cell.order}"
            )
            assert cell.value < (1 << 32), cell
        for reg, orders in by_reg.items():
            assert len(orders) == len(WRITE_ORDERS), f"{reg} covers {orders}"
        # The nine (ordering x size) cells must all be constructible, or the
        # sweep does not subsume the axis it claims to.
        assert {cell.cross_key for cell in c.cells} == c.cross_cells(), (
            f"seed {seed} does not build every ordering x size cell"
        )
    # A witness with an empty mask has no bit to flip, so the displacement
    # compare could not be built for it.
    for cell in cfg.cells:
        if cell.witness is not None:
            assert write_mask(cell.witness) != 0, (
                f"witness {cell.witness.block}.{cell.witness.name} has no "
                f"software-usable bit to flip"
            )
    # The sweep must reach past the scratch words, or it proves only stimulus.
    assert len(cfg.blocks) > 1, f"only {cfg.blocks} in the sweep"
    assert any(b in TOUCH_BLOCKS for b in cfg.blocks), (
        f"no IP block from TOUCH_BLOCKS reached: {cfg.blocks}"
    )
    # The m_axi walk: every register it keeps must sit inside a programmed
    # allow window, no window may cover the filter rule bank, and the walk must
    # not shrink below its floor.
    m = SepAxiOrderSweepCfg(1, bus="m_axi")
    assert len(m.cells) >= M_AXI_CELL_FLOOR, (
        f"CTRL-MISSING COVERAGE: m_axi walk built {len(m.cells)} cells, below the floor of "
        f"{M_AXI_CELL_FLOOR}; a map or routing change removed registers the "
        f"inbound master can still reach"
    )
    for info in m.regs:
        assert any(lo <= info.addr <= hi for _n, lo, hi in M_AXI_ALLOW_WINDOWS), (
            f"{info.block}.{info.name} (0x{info.addr:08x}) is swept from "
            f"m_axi but no inbound-filter allow window covers it; every cell "
            f"there would be refused and counted as a drop"
        )
    infilt_base = sym("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0__REG_MAP_BASE_ADDR")
    for name, lo, hi in M_AXI_ALLOW_WINDOWS:
        assert not (lo <= infilt_base <= hi), (
            f"allow window {name} 0x{lo:08x}..0x{hi:08x} covers the inbound "
            f"filter rule bank at 0x{infilt_base:08x}; that opens the external "
            f"master's own gate to rewriting"
        )
    # The same-ID leg: distinct scratch registers, a non-zero ID that fits the
    # bus, distinct values, and on m_axi inside an allow window.
    for bus in ("s_axi", "m_axi"):
        for seed in (1, 2, 3):
            leg = SepAxiOrderSweepCfg(seed, bus=bus).id_leg
            assert len({i.addr for i in leg.regs}) == BRIDGE_ID_REQUESTS >= BRIDGE_ID_DEPTH_FLOOR
            assert all(i.block == BRIDGE_ID_BLOCK for i in leg.regs), leg.summary()
            assert 0 < leg.axi_id < (1 << ID_WIDTH[bus]), leg.summary()
            vals = leg.primes + leg.writes
            assert len(set(vals)) == len(vals), leg
            assert not {i.reset & write_mask(i) for i in leg.regs} & set(vals), leg
            if bus == "m_axi":
                for g in SepAxiOrderSweepCfg(seed, bus=bus).bp_leg.groups:
                    vals = list(zip(g.writes, (write_mask(i) for i in g.regs)))
                    assert all(
                        (v ^ x) & m & n for k, (v, m) in enumerate(vals) for x, n in vals[:k]
                    ), g
                for i in leg.regs:
                    assert any(lo <= i.addr <= hi for _n, lo, hi in M_AXI_ALLOW_WINDOWS), i
    # The backpressure legs: every inbound word inside an allow window, the
    # system-CSR reads disjoint from its writes, LSU tags 0..3 per round, no
    # word but SW_RESET_N twice in one, and SW_RESET_N moved only on its HMAC
    # bit and only in a round with one access to it.
    for seed in (1, 2, 3):
        rp = SepReadyPressureCfg(seed ^ READY_PRESSURE_SALT)
        inbound = [w for t in rp.held for w in t.words] + list(rp.sys_words)
        for w in inbound:
            assert any(lo <= w.addr <= hi for _n, lo, hi in rp.windows), w
            assert w.mask and (w.prime & w.mask) != (w.new & w.mask), w
        for t in rp.held:
            assert len(t.words) >= HELD_MIN_WORDS, t.label
            blocks = dict(HELD_TARGETS).get(t.label, ())
            if len(blocks) > 1:
                names = {w.name for w in t.words}
                assert {f"{b}.{HELD_BLOCK_REG}" for b in blocks} <= names, (t.label, names)
            assert _distinct(t.words), t.label
            assert len(set(t.read_ids)) == len(set(t.write_ids)) == len(t.words), t.label
        assert not {w.addr for w in rp.sys_reads} & set(rp.sys_final), rp.summary()
        assert len(rp.sys_reads) == SYSCSR_READS and len(set(rp.sys_write_ids)) == 2
        held = SW_RESET_N_RESET
        for rnd, reads in zip(rp.lsu_rounds[::2], rp.lsu_rounds[1::2]):
            assert [(o.tag, o.word) for o in rnd] == [(o.tag, o.word) for o in reads], rp.summary()
            assert not any(o.write for o in reads), rp.summary()
        first = rp.lsu_rounds[0][0]
        assert first.write and first.value != rp.rst.prime, rp.summary()
        for rnd in rp.lsu_rounds:
            assert [op.tag for op in rnd] == list(range(LSU_TAGS)), rnd
            assert len({op.word.target for op in rnd}) >= 2, rnd
            others = [op.word.addr for op in rnd if op.word is not rp.rst]
            assert len(others) == len(set(others)), rnd
            rst_ops = [op for op in rnd if op.word is rp.rst]
            for op in rst_ops:
                assert op.value in (held, held ^ SW_RESET_N_MOVE), rnd
                assert op.value == held or (op.write and len(rst_ops) == 1), rnd
                held = op.value
    # Seed changes data, not coverage.
    a, b = SepAxiOrderSweepCfg(1), SepAxiOrderSweepCfg(2)
    assert {c.key for c in a.cells} == {c.key for c in b.cells}, (
        "seed changed which cells run; it must change data only"
    )


_selftest()
