# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Every legal AW/W ordering from the SMN inbound master lands at every swept register.

Its own module so the leaf name selects one testcase: the runner sets MODULE,
and a module holding two `@pyuvm.test()` classes runs both under each leaf
name.

m_axi reaches the same register adapters as the CPU-LSU splice, through the
inbound filter, so an adapter that mishandles a channel ordering has to be
caught from both TB-driven masters. The filter denies by default, so the walk
opens allow windows from the CPU-LSU side first.

The sixteen INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL blocks are not swept here and are counted as
skips: those CSRs gate the access in flight, so writing them mid-walk would
measure filter reprogramming rather than adapter ordering. They stay swept on
s_axi, which has no inbound filter.

CTRL-SI-BACKPRESSURE, CHK-SI-BACKPRESSURE: after the sweep, each allow window
takes up to six writes and then six reads on distinct IDs, issued together
while BREADY (writes) or RREADY (reads) is held low for a seeded 48 to 96
clocks. The control requires at least three requests (or every request of a
smaller group) accepted before the first response and at least one response
cycle waiting on the master, so the responses queued inside the fabric. The
check requires every B and R on its own ID with OKAY, RLAST on each read beat,
and every register reading back its written value under the RDL write mask.
AXI lets a master hold BREADY and RREADY low (IHI 0022 A3.2.1); the CPU-LSU
splice never does, so this leg runs on m_axi only.

After the walk, with the same allow windows open, the inbound backpressure leg
runs. The SMN inbound master models an external AXI master, so holding RREADY
or BREADY low, and holding W back after its AW, is legal stimulus on it (IHI
0022 A3.2.1: a master may wait for VALID before it asserts READY; AW and W are
independent channels). The CPU-LSU master keeps the shape the LSU issues:
single beats, INCR, AxPROT 0b001, AxUSER 0xF, AxREGION = address[31:28],
AxCACHE 0, IDs 0..3, at most four in flight, RREADY and BREADY high.

  CTRL-INB-BP-WHOLD, CTRL-INB-BP-RHOLD
                    with BREADY (RREADY) held low and the write (read) set in
                    flight, the m_axi pins show B (R) VALID without READY and
                    AW (AR) VALID without READY: the hold reached the port and
                    the path in front of it stopped accepting.
  CHK-INB-BP-WRITE  per AWID, one B per AW, in AW order (IHI 0022 A6); every
                    BID is an issued AWID; BRESP OKAY at an RW register and
                    SLVERR in the Secure DMA page past its 512-byte register
                    window (hw/sys/sep/doc/dma.adoc); each register then reads
                    back, under its RDL software mask, the last value written
                    to it (same-ID writes to one register complete in order).
  CTRL-INB-BP-PRIME before the write set, each register is written with the
                    complement of its final value under its RDL software mask
                    and reads it back, so a held write that never lands
                    cannot match.
  CHK-INB-BP-READ   per ARID, one R beat per planned read, in plan order,
                    RLAST 1, RRESP OKAY and the register's value under its RDL
                    software mask, or SLVERR with read data 0xBADCAB1E past the
                    Secure DMA register window (hw/sys/sep/doc/dma.adoc).
  GUARD-INB-BP-LIVE every access of a hold completes within its bound after
                    the release; an expired bound fails the test.
  CTRL-INB-BP-LSUBLOCK
                    with the inbound master holding W until its AW stalls
                    at the m_axi pins for SETTLE clocks (holding RREADY) on
                    the system-CSR bridge, every LSU write (read) to the other
                    scratch words is on offer at the s_axi pins (an AW (AR)
                    handshake or a VALID stall) and gets no B (R) in the hold
                    window, which is at least four times the lone LSU read
                    latency measured before it.
  CHK-INB-BP-LSU    after the release every LSU and inbound access of that
                    contention answers OKAY, every scratch word reads back the
                    value its own master wrote, and the reads return them.
  CTRL-INB-BP-BLK   with RREADY (BREADY) held low, refused reads (writes) fill
                    the path to the inbound filter's error subordinate: AR (AW)
                    VALID without READY and R (B) VALID without READY at the
                    m_axi pins.
  CHK-INB-BP-BLOCKED
                    each access outside every allow window answers DECERR
                    (hw/ip/axi_filter/doc/index.adoc, Blocked Transactions),
                    the response IDs equal the request IDs (IHI 0022 A6), and
                    the filter entry register it addressed keeps its value.
                    The write IDs are two seed draws and their complements, so
                    every BID bit takes both values.
  CTRL-INB-TGT-HOLD for each local-crossbar target (SRAM, Secure DMA
                    registers, watchdog timer, SPI controller, crypto region)
                    and each of a
                    write set with BREADY held and a read set with RREADY held:
                    the m_axi pins show B (R) VALID without READY, and AW (AR)
                    VALID without READY in each of the SETTLE clocks before the
                    first B (R) handshake, so the path is full at the release.
  CHK-INB-TGT-WRITE per target, four registers (SRAM words) on four IDs, each
                    register on its own ID (three on the crypto region),
                    primed first as CTRL-INB-TGT-PRIME (the complement of its
                    final value under its mask, read back), and
                    at least 48 single-beat writes in all, the same count on
                    each ID: every write answers OKAY, and each
                    register then reads back, under its RDL software mask, the
                    last value written to it.
  CHK-INB-TGT-READ  per target, the same registers read on the same IDs, as
                    many reads: every read answers OKAY with the register's last
                    written value under its RDL software mask.

The watchdog clock runs at 8 core clocks per period, so the watchdog timer
accesses of the per-target holds complete inside the hold bounds.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_chan_mon import SepAxiChanMon, SepAxiReadyHold
from env.sep_fabric_common import lsu_kw
from env.sep_seeded_rng import SepSeededRng
from ocah_axi_vip import worst_resp
from sep_reg_meta import RegBlock, RegInfo, sym

# Import the parent test module, not its class. A class imported here
# registers in this module, and the runner then runs both tests under this
# leaf. seq_lib registers no tests, so its names are imported directly.
from seq_lib.sep_axi_order_sweep_seq import (
    M_AXI_ALLOW_WINDOWS,
    M_AXI_CELL_FLOOR,
    WORD_DRAWS,
    MemWord,
    SepAxiOrderSweep,
    SepAxiOrderSweepCfg,
    distinct_words,
    exchange_seen,
    sweep_candidates,
)
from seq_lib.sep_inbound_filter_rule_seq import (
    SepInboundFilter,
    SepInboundFilterCfg,
)
from seq_lib.sep_outbound_contention_seq import LSU_PROT, PinWatch
from seq_lib.sep_reg_bit_bash_seq import touch_write_value, write_mask

import tests.system.sep_axi_order_sweep_test as _s_axi

RESP_OKAY = 0
RESP_SLVERR = 2
RESP_DECERR = 3
SIZE_4B = 2
# hw/sys/sep/doc/dma.adoc: the register path passes the registers their
# 512-byte window and answers the rest of the 4 KiB page with SLVERR and read
# data 0xBADCAB1E.
DMA_BASE = sym("SECURE_DMA_REG_MAP_BASE_ADDR")
DMA_REG_WINDOW = 0x200
DMA_PAGE = 0x1000
DEAD_RDATA = 0xBADC_AB1E
# Target blocks by the peripheral-crossbar leg they sit behind: the system-CSR
# bridge, the mailbox bridge, and two targets past the local crossbar.
BP_TARGETS: dict[str, tuple[str, ...]] = {
    "csr": ("SEP_SCRATCH_WRAP_SCRATCH_COLD", "SEP_SCRATCH_WRAP_SCRATCH_WARM"),
    "mbx": ("AXIL_MAILBOX_OUTBOUND_MAILBOX_0", "AXIL_MAILBOX_INBOUND_MAILBOX_0"),
    "dma": ("SECURE_DMA",),
    "spi": ("SPI_CONTROLLER",),
}
REGS_PER_TARGET = 4
WRITES_PER_REG = 3
READS_PER_REG = 3
DEAD_ACCESSES = 6
IDS_PER_TARGET = 2
# Refused reads and writes on four IDs. The set size is a stimulus choice: no
# document states how many refused accesses the path holds, and CTRL-INB-BP-BLK
# fails if the set does not fill it. The write IDs are two seed draws and their
# complements, so every BID bit takes both values.
BLOCKED_READS = 48
BLOCKED_READ_IDS = 4
BLOCKED_WRITES = 48
LSU_ACCESSES = 4
INB_CONTENDERS_W = 24
INB_CONTENDERS_R = 10
# Register blocks of the per-target holds, by local-crossbar target: the Secure
# DMA registers, the SPI controller (sep_io) and the crypto region. The SRAM
# target uses SRAM words.
TGT_BLOCKS: dict[str, tuple[str, ...]] = {
    "dma_csr": ("SECURE_DMA",),
    "sep_io": ("SPI_CONTROLLER",),
    "sep_crypto": ("OTBN", "HMAC", "KMAC"),
}
# The watchdog timer target uses its four plain-storage threshold registers
# (sw=rw); the order sweep leaves WDT_TIMER out, so they are not sweep
# candidates.
WDT = RegBlock("WDT_TIMER")
WDT_HOLD_REGS = ("WKUP_THOLD_HI", "WKUP_THOLD_LO", "WDOG_BARK_THOLD", "WDOG_BITE_THOLD")
WDT_CLK_RATIO = 8
# Bounds, in system clocks.
FILL_CAP = 4000
QUEUE_HOLD = 32
DRAIN_CAP = 40000
LSU_HOLD = 400
SETTLE = 8

# Salt of this leg's seed stream, apart from the sweep walk's stream.
_INB_BP_SALT = 0x494E_4250

# Per-target holds past the local crossbar: one register (an SRAM word) per ID,
# TGT_IDS IDs, at least TGT_ACCESSES accesses in all. The set size is a stimulus
# choice: no document states how many accesses the inbound path holds, and
# CTRL-INB-TGT-HOLD fails if the set does not fill it.
TGT_IDS = 4
TGT_ACCESSES = 48
TGT_SRAM_WORDS = 0x100
TGT_QUEUE_HOLD = 256
_TGT_HOLD_SALT = 0x5447_484C
SRAM_BASE = sym("SEP_SRAM_MEM_BASE_ADDR")


def _in_window(addr: int) -> bool:
    return any(lo <= addr <= hi for _n, lo, hi in M_AXI_ALLOW_WINDOWS)


def _lane(data: int, addr: int) -> int:
    return (data >> (32 * ((addr >> 2) & 1))) & 0xFFFF_FFFF


@dataclass(frozen=True)
class Access:
    """One single-beat 4-byte access of a hold set; ``reg`` None is a dead probe."""

    addr: int
    axi_id: int
    value: int = 0
    reg: RegInfo | None = None


def _values_to(final: int, mask: int, n: int, rng: SepSeededRng) -> list[int]:
    """``n`` write values that end in ``final``, each different from the next under ``mask``."""
    out = [final]
    while len(out) < n:
        out.append(touch_write_value(out[-1], mask, rng))
    return out[::-1]


class InboundBpCfg:
    """Seed draws of the inbound backpressure leg."""

    def __init__(self, rng: SepSeededRng) -> None:
        cands, _ = sweep_candidates("m_axi")
        pool: dict[str, list[RegInfo]] = {}
        for t, blocks in BP_TARGETS.items():
            regs = [
                i for i in cands if i.block in blocks and "SHADOWED" not in i.name and write_mask(i)
            ]
            assert regs, f"inbound backpressure: target {t} has no write-safe register"
            for i in regs:
                assert _in_window(i.addr), f"{i.block}.{i.name} is outside every allow window"
            pool[t] = regs
        assert sym("SECURE_DMA_REG_MAP_SIZE") <= DMA_REG_WINDOW, "DMA map exceeds 512 B"
        assert DMA_BASE + DMA_PAGE <= sym("WDT_TIMER_REG_MAP_BASE_ADDR"), "DMA page overlaps WDT"
        ids = rng.sample(list(range(64)), IDS_PER_TARGET * len(BP_TARGETS))
        self.ids = {
            t: ids[k * IDS_PER_TARGET : (k + 1) * IDS_PER_TARGET] for k, t in enumerate(BP_TARGETS)
        }
        self.regs = {t: rng.sample(pool[t], min(REGS_PER_TARGET, len(pool[t]))) for t in pool}
        csr_rest = [i for i in pool["csr"] if i not in self.regs["csr"]]
        assert len(csr_rest) >= LSU_ACCESSES, "too few scratch words for the LSU set"
        self.lsu_regs = rng.sample(csr_rest, LSU_ACCESSES)
        span = (DMA_PAGE - DMA_REG_WINDOW) // 4
        self.dead = [
            DMA_BASE + DMA_REG_WINDOW + 4 * rng.randrange(0, span) for _ in range(DEAD_ACCESSES)
        ]
        for a in self.dead:
            assert _in_window(a), f"dead probe 0x{a:08x} is outside every allow window"
        dma_ids = self.ids["dma"]
        dead_q = [Access(a, dma_ids[k % IDS_PER_TARGET]) for k, a in enumerate(self.dead)]

        # Writes: WRITES_PER_REG values per register on one ID, merged in a
        # seeded order that keeps each register's own order. The dead probes
        # go first and share the DMA IDs, so the B ranks of one ID mix SLVERR
        # and OKAY.
        self.final: dict[int, int] = {}
        wq: list[list[Access]] = []
        rq: list[list[Access]] = []
        # Within a target, and so on one ID, no register's final value passes
        # as another's; across targets an exchange of two values fails.
        for _ in range(WORD_DRAWS):
            words = {t: distinct_words(t, regs, rng) for t, regs in self.regs.items()}
            if exchange_seen(tuple(w for ws in words.values() for w in ws)):
                break
        else:
            raise ValueError("inbound backpressure: no distinct values for the read set")
        for t, regs in self.regs.items():
            for j, (info, word) in enumerate(zip(regs, words[t])):
                axi_id = self.ids[t][j % IDS_PER_TARGET]
                self.final[info.addr] = word.new
                wq.append(
                    [
                        Access(info.addr, axi_id, v, info)
                        for v in _values_to(word.new, word.mask, WRITES_PER_REG, rng)
                    ]
                )
                rq.append([Access(info.addr, axi_id, word.new, info)] * READS_PER_REG)
        self.writes = dead_q + self._merge(rng, wq)
        self.reads = dead_q + self._merge(rng, rq)

        # LSU contention: inbound contenders on the csr set, the LSU on four
        # other scratch words.
        self.lsu_values = [w.new for w in distinct_words("lsu", self.lsu_regs, rng)]
        csr = self.regs["csr"]
        self.inb_w = [
            Access(
                csr[k % len(csr)].addr,
                self.ids["csr"][0],
                touch_write_value(csr[k % len(csr)].reset, write_mask(csr[k % len(csr)]), rng),
                csr[k % len(csr)],
            )
            for k in range(INB_CONTENDERS_W)
        ]
        self.inb_r = [
            Access(csr[k % len(csr)].addr, self.ids["csr"][1], 0, csr[k % len(csr)])
            for k in range(INB_CONTENDERS_R)
        ]

        # Refused accesses: the first inbound-filter entry register, which no
        # allow window covers.
        self.blk_addr = sym("INBOUND_FILTER_CTRL_WRAP_FILTER_CTRL_0__REG_MAP_BASE_ADDR")
        assert not _in_window(self.blk_addr)
        v = rng.getrandbits(6)
        w = rng.choice([x for x in range(64) if x not in (v, v ^ 0x3F)])
        wids = (v, v ^ 0x3F, w, w ^ 0x3F)
        self.blk_wids = [wids[k % len(wids)] for k in range(BLOCKED_WRITES)]
        rids = rng.sample(list(range(64)), BLOCKED_READ_IDS)
        self.blk_rids = [rids[k % BLOCKED_READ_IDS] for k in range(BLOCKED_READS)]

    @staticmethod
    def _merge(rng: SepSeededRng, queues: list[list[Access]]) -> list[Access]:
        qs = [list(q) for q in queues if q]
        out: list[Access] = []
        while qs:
            k = rng.randrange(0, len(qs))
            out.append(qs[k].pop(0))
            if not qs[k]:
                qs.pop(k)
        return out

    def summary(self) -> str:
        regs = " ".join(f"{t}={len(r)}" for t, r in self.regs.items())
        return (
            f"ids={self.ids} regs[{regs}] writes={len(self.writes)} reads={len(self.reads)} "
            f"dead={len(self.dead)} lsu={len(self.lsu_regs)} blk_wids={self.blk_wids} "
            f"blk_reads={len(self.blk_rids)}"
        )


async def _wait_all(evs, cap: int) -> int:
    """Clocks waited until every event is set, or -1 when ``cap`` expires."""
    clk = cocotb.top.clk_i
    for n in range(cap):
        if all(ev.is_set() for ev in evs):
            return n
        await RisingEdge(clk)
    return cap if all(ev.is_set() for ev in evs) else -1


async def _wait_until(cond, cap: int) -> bool:
    """Wait up to ``cap`` clocks for ``cond``; return whether it held."""
    clk = cocotb.top.clk_i
    for _ in range(cap):
        if cond():
            return True
        await RisingEdge(clk)
    return bool(cond())


def _stalled_for(stalls: list, start: int, n: int) -> bool:
    """The last ``n`` stall records after index ``start`` are ``n`` consecutive clocks."""
    return len(stalls) - start >= n and stalls[-1][0] - stalls[-n][0] == n - 1


def _presented(recs: list, stalls: list, planned: set) -> int:
    """How many of the planned (ID, address) requests reached the pins.

    A request counts once whether it completed its handshake or stalled with
    VALID high: either way it was on offer at the pins.
    """
    seen = {(x[1], x[2]) for x in recs} | {(x[1], x[2]) for x in stalls}
    return len(seen & planned)


def _rdata(ev) -> int:
    return int.from_bytes(bytes(ev.data.data), "little") & 0xFFFF_FFFF


class TargetHoldCfg:
    """Seed draws of the per-target holds: cells, IDs and the access order per target."""

    def __init__(self, rng: SepSeededRng) -> None:
        cands, _ = sweep_candidates("m_axi")
        regs: dict[str, list[RegInfo] | list[MemWord]] = {}
        for t, blocks in TGT_BLOCKS.items():
            pool = [
                i for i in cands if i.block in blocks and "SHADOWED" not in i.name and write_mask(i)
            ]
            assert pool, f"target hold: {t} has no write-safe register"
            regs[t] = rng.sample(pool, min(TGT_IDS, len(pool)))
        words = rng.sample(range(TGT_SRAM_WORDS), TGT_IDS)
        regs["sram"] = [MemWord("SRAM", f"D{w}", SRAM_BASE + 8 * w) for w in words]
        wdt = [
            MemWord("WDT_TIMER", r, WDT.addr(r), WDT.reset32(r), WDT.mask32(r))
            for r in WDT_HOLD_REGS
        ]
        regs["sep_wdt"] = rng.sample(wdt, min(TGT_IDS, len(wdt)))
        # No cell's final value passes as another's under either mask.
        self.cells = {t: distinct_words(t, r, rng) for t, r in regs.items()}
        for t, cells in self.cells.items():
            for c in cells:
                assert _in_window(c.addr), f"{t} 0x{c.addr:08x} is outside every allow window"
        self.ids: dict[str, list[int]] = {}
        self.writes: dict[str, list[Access]] = {}
        self.reads: dict[str, list[Access]] = {}
        self.final: dict[int, int] = {}
        for t, cells in self.cells.items():
            ids = rng.sample(list(range(64)), len(cells))
            per_id = -(-TGT_ACCESSES // len(cells))
            wq, rq = [], []
            for c, axi_id in zip(cells, ids):
                self.final[c.addr] = c.new
                wq.append(
                    [Access(c.addr, axi_id, v) for v in _values_to(c.new, c.mask, per_id, rng)]
                )
                rq.append([Access(c.addr, axi_id, c.new)] * per_id)
            self.ids[t] = ids
            self.writes[t] = InboundBpCfg._merge(rng, wq)
            self.reads[t] = InboundBpCfg._merge(rng, rq)

    def mask(self, t: str, addr: int) -> int:
        return next(c.mask for c in self.cells[t] if c.addr == addr)

    def summary(self) -> str:
        return " ".join(
            f"{t}:ids={self.ids[t]}/cells="
            + ",".join(f"0x{c.addr:08x}" for c in cells)
            + f"/writes={len(self.writes[t])}/reads={len(self.reads[t])}"
            for t, cells in self.cells.items()
        )


class InboundBackpressureLeg:
    """R/B holds, a W hold and a refused-access fill from the SMN inbound master."""

    def __init__(self, test) -> None:
        self.t = test
        self.log = test.logger
        self.clk = cocotb.top.clk_i
        self.m = test.env.ext_axi_agent.driver.axi.driver
        self.s = test.env.axi_agent.driver.axi.driver

    def _fail(self, chk: str, msg: str) -> None:
        self.log.error("%s FAIL: %s", chk, msg)
        raise AssertionError(f"{chk} FAIL: {msg}")

    def _ctrl_missing(self, name: str, msg: str) -> None:
        self.log.error("CTRL-MISSING %s: %s", name, msg)
        raise AssertionError(f"CTRL-MISSING {name}: {msg}")

    async def _rd(self, drv, addr: int, *, lsu: bool) -> tuple[int, int]:
        kw = lsu_kw(addr, LSU_PROT) if lsu else {"size": SIZE_4B}
        ev = drv.init_read(addr, 4, arid=0, **kw)
        if await _wait_all([ev], DRAIN_CAP) < 0:
            self._fail(
                "GUARD-INB-BP-LIVE", f"read 0x{addr:08x} did not return in {DRAIN_CAP} clocks"
            )
        return worst_resp(ev.data.resp), _rdata(ev)

    async def _wr(self, addr: int, value: int) -> int:
        ev = self.m.init_write(addr, value, awid=0, size=SIZE_4B)
        if await _wait_all([ev], DRAIN_CAP) < 0:
            self._fail(
                "GUARD-INB-BP-LIVE", f"write 0x{addr:08x} did not return in {DRAIN_CAP} clocks"
            )
        return worst_resp(ev.data.resp)

    async def _prime(self, name: str, cells: list[tuple[int, int, int]]) -> None:
        """Write each (addr, mask, final) cell with ``final ^ mask`` and read it back.

        The prime differs from the final value in every software bit, so a held
        write that never lands reads back as the prime.
        """
        bad: list[str] = []
        for addr, mask, final in cells:
            prime = (final ^ mask) & 0xFFFF_FFFF
            wresp = await self._wr(addr, prime)
            rresp, got = await self._rd(self.m, addr, lsu=False)
            if wresp != RESP_OKAY or rresp != RESP_OKAY or (got & mask) != (prime & mask):
                bad.append(
                    f"0x{addr:08x} wrote 0x{prime:08x} resp={wresp}, read 0x{got:08x} "
                    f"resp={rresp} mask 0x{mask:08x}"
                )
        if bad:
            self._ctrl_missing(name, "; ".join(bad[:6]))
        self.log.info("CTRL-%s seen: %d cell(s) primed off their final value", name, len(cells))

    async def run(self, seed: int) -> None:
        cfg = InboundBpCfg(SepSeededRng(seed ^ _INB_BP_SALT))
        self.log.info("INB-BP config: seed=%d %s", seed, cfg.summary())
        self.pin = PinWatch("m_axi").start()
        self.pin_s = PinWatch("s_axi").start()
        self.chan = SepAxiChanMon("m_axi").start()
        self.hold = SepAxiReadyHold(self.t, "m_axi")
        try:
            await self._write_hold(cfg)
            await self._read_hold(cfg)
            await self._lsu_contention(cfg)
            await self._blocked(cfg)
            await self._target_holds(TargetHoldCfg(SepSeededRng(seed ^ _TGT_HOLD_SALT)))
        finally:
            self.hold.release_all()
            self.m.channels["w_delay"].pause = False
            self.pin.stop()
            self.pin_s.stop()
            await self.chan.stop()
        self._no_xz()

    def _no_xz(self) -> None:
        """Fail on an X or Z the pin watches recorded, before any grade reads an ID."""
        for name, p in (("m_axi", self.pin), ("s_axi", self.pin_s)):
            if p.xz:
                self._fail("GUARD-INB-BP-LIVE", f"{name} X/Z on a handshake: {p.xz[:3]}")

    def _hold_on(self, ch: str) -> None:
        self.hold.hold(ch)

    def _hold_off(self, ch: str) -> None:
        if ch in self.hold.held:
            self.hold.release(ch)

    # ---- R/B holds over the four crossbar legs ------------------------------
    async def _held_set(self, ch: str, accesses: list[Access], issue) -> tuple[int, int, int]:
        """Issue ``accesses`` with ``ch`` READY held; return (stall, wait, drain clocks)."""
        stalls = self.pin.aw_stalls if ch == "b" else self.pin.ar_stalls
        hs = self.pin.aw if ch == "b" else self.pin.ar
        st0, hs0, w0 = len(stalls), len(hs), self.chan.waiting_clocks(ch)
        self._hold_on(ch)
        evs = [issue(a) for a in accesses]
        n = len(evs)
        await _wait_until(lambda: len(stalls) > st0 or len(hs) - hs0 >= n, FILL_CAP)
        await ClockCycles(self.clk, QUEUE_HOLD)
        stall, wait = len(stalls) - st0, self.chan.waiting_clocks(ch) - w0
        self._hold_off(ch)
        took = await _wait_all(evs, DRAIN_CAP)
        if took < 0:
            done = sum(1 for e in evs if e.is_set())
            self._fail(
                "GUARD-INB-BP-LIVE",
                f"{ch}-hold set: {done}/{n} completed in {DRAIN_CAP} clocks after the release",
            )
        await ClockCycles(self.clk, SETTLE)
        self._no_xz()
        return stall, wait, took

    def _ctrl_hold(self, name: str, ch: str, req: str, stall: int, wait: int, n: int) -> None:
        line = (
            f"{ch}valid-without-ready clocks={wait} {req}valid-without-ready clocks={stall} "
            f"accesses={n}"
        )
        if stall <= 0 or wait <= 0:
            self._ctrl_missing(name, line)
        self.log.info("CTRL-%s seen: %s", name, line)

    @staticmethod
    def _by_id(req: list, rsp: list) -> dict:
        out: dict[int, tuple[list, list]] = defaultdict(lambda: ([], []))
        for x in req:
            out[x[1]][0].append(x)
        for x in rsp:
            out[x[1]][1].append(x)
        return out

    async def _write_hold(self, cfg: InboundBpCfg) -> None:
        await self._prime(
            "INB-BP-PRIME",
            [
                (i.addr, write_mask(i), cfg.final[i.addr])
                for regs in cfg.regs.values()
                for i in regs
            ],
        )
        m0 = self.pin.mark()
        issued = list(cfg.writes)
        stall, wait, took = await self._held_set(
            "b",
            issued,
            lambda a: self.m.init_write(a.addr, a.value, awid=a.axi_id, size=SIZE_4B),
        )
        self._ctrl_hold("INB-BP-WHOLD", "b", "aw", stall, wait, len(issued))
        self.log.info(
            "GUARD-INB-BP-LIVE seen: write set of %d completed %d clocks after the release",
            len(issued),
            took,
        )
        aw, b = self.pin.aw[m0[0] :], self.pin.b[m0[1] :]
        dead = set(cfg.dead)
        bad: list[str] = []
        if len(aw) != len(cfg.writes) or len(b) != len(cfg.writes):
            bad.append(f"aw={len(aw)} b={len(b)} issued={len(cfg.writes)}")
        issued_ids = {a.axi_id for a in cfg.writes}
        for axi_id, (reqs, rsps) in sorted(self._by_id(aw, b).items()):
            if axi_id not in issued_ids:
                bad.append(f"BID {axi_id} was never issued")
                continue
            if len(reqs) != len(rsps):
                bad.append(f"id={axi_id} aw={len(reqs)} b={len(rsps)}")
            for k, (req, rsp) in enumerate(zip(reqs, rsps)):
                want = RESP_SLVERR if req[2] in dead else RESP_OKAY
                if rsp[2] != want:
                    bad.append(
                        f"id={axi_id} rank {k} addr=0x{req[2]:08x} bresp={rsp[2]} want={want}"
                    )
        checked = 0
        for t, regs in cfg.regs.items():
            for info in regs:
                resp, got = await self._rd(self.m, info.addr, lsu=False)
                mask = write_mask(info)
                want = cfg.final[info.addr]
                if resp != RESP_OKAY or (got & mask) != (want & mask):
                    bad.append(
                        f"{t} {info.block}.{info.name} resp={resp} read 0x{got:08x} "
                        f"want 0x{want:08x} mask 0x{mask:08x}"
                    )
                checked += 1
        if bad:
            self._fail("CHK-INB-BP-WRITE", "; ".join(bad[:6]))
        self.log.info(
            "CHK-INB-BP-WRITE PASS: %d writes on %d IDs, one B per AW in AW order per ID, "
            "%d dead-page SLVERR, %d registers hold their last value",
            len(cfg.writes),
            len(issued_ids),
            len(cfg.dead),
            checked,
        )

    async def _read_hold(self, cfg: InboundBpCfg) -> None:
        m0 = self.pin.mark()
        issued = list(cfg.reads)
        stall, wait, took = await self._held_set(
            "r",
            issued,
            lambda a: self.m.init_read(a.addr, 4, arid=a.axi_id, size=SIZE_4B),
        )
        self._ctrl_hold("INB-BP-RHOLD", "r", "ar", stall, wait, len(issued))
        self.log.info(
            "GUARD-INB-BP-LIVE seen: read set of %d completed %d clocks after the release",
            len(issued),
            took,
        )
        ar, r = self.pin.ar[m0[2] :], self.pin.r[m0[3] :]
        dead = set(cfg.dead)
        bad: list[str] = []
        if len(ar) != len(cfg.reads) or len(r) != len(cfg.reads):
            bad.append(f"ar={len(ar)} r={len(r)} planned={len(cfg.reads)}")
        plan: dict[int, list[Access]] = defaultdict(list)
        for a in cfg.reads:
            plan[a.axi_id].append(a)
        rsp_by_id: dict[int, list] = defaultdict(list)
        for x in r:
            rsp_by_id[x[1]].append(x)
        for axi_id in sorted(set(rsp_by_id) - set(plan)):
            bad.append(f"RID {axi_id} was never planned")
        for axi_id, reqs in sorted(plan.items()):
            rsps = rsp_by_id[axi_id]
            if len(reqs) != len(rsps):
                bad.append(f"id={axi_id} planned={len(reqs)} r={len(rsps)}")
            for k, (a, rsp) in enumerate(zip(reqs, rsps)):
                addr, (_c, _i, resp, data, last) = a.addr, rsp
                if addr in dead:
                    want_r, want_d, mask = RESP_SLVERR, DEAD_RDATA, 0xFFFF_FFFF
                else:
                    want_r, want_d, mask = RESP_OKAY, cfg.final[addr], write_mask(a.reg)
                lane = None if data is None else _lane(data, addr)
                if resp != want_r or last != 1 or lane is None or (lane & mask) != (want_d & mask):
                    lane_s = "X" if lane is None else f"0x{lane:08x}"
                    bad.append(
                        f"id={axi_id} rank {k} addr=0x{addr:08x} rresp={resp} last={last} "
                        f"data={lane_s} want resp={want_r} data=0x{want_d:08x} mask=0x{mask:08x}"
                    )
        if bad:
            self._fail("CHK-INB-BP-READ", "; ".join(bad[:6]))
        self.log.info(
            "CHK-INB-BP-READ PASS: %d reads on %d IDs, one R per planned read in plan order "
            "per ID, register values and dead-page SLVERR/0x%08X",
            len(cfg.reads),
            len(plan),
            DEAD_RDATA,
        )

    # ---- the LSU behind an inbound hold on the system-CSR bridge ------------
    async def _lsu_contention(self, cfg: InboundBpCfg) -> None:
        probe = cfg.lsu_regs[0].addr
        planned = {(k, i.addr) for k, i in enumerate(cfg.lsu_regs)}
        ev = self.s.init_read(probe, 4, arid=0, **lsu_kw(probe, LSU_PROT))
        lone = await _wait_all([ev], DRAIN_CAP)
        if lone < 0 or lone * 4 > LSU_HOLD:
            self._ctrl_missing(
                "INB-BP-LSUBLOCK", f"lone LSU read took {lone} clocks, hold window {LSU_HOLD}"
            )
        bad: list[str] = []

        # W held on the inbound master: its AWs fill the path to the bridge
        # until AW stalls at the m_axi pins, and the LSU writes queue behind
        # its W. The master's W queue is unbounded for the hold: at its
        # default depth of 2 a paused W channel stops the master's AWs after
        # the third.
        wch = self.m.channels["w_delay"]
        w_depth = wch.queue_occupancy_limit
        aw0, st0 = len(self.pin.aw), len(self.pin.aw_stalls)
        wch.queue_occupancy_limit = -1
        wch.pause = True
        try:
            in_w = [
                self.m.init_write(a.addr, a.value, awid=a.axi_id, size=SIZE_4B) for a in cfg.inb_w
            ]
            stalled = await _wait_until(
                lambda: _stalled_for(self.pin.aw_stalls, st0, SETTLE), FILL_CAP
            )
            in_aw = len(self.pin.aw) - aw0
            if not stalled:
                self._ctrl_missing(
                    "INB-BP-LSUBLOCK",
                    f"write: AW not stalled {SETTLE} clocks at the m_axi pins within "
                    f"{FILL_CAP} clocks, inbound aw={in_aw}/{len(in_w)} with W held",
                )
            ms = self.pin_s.mark()
            sw0 = len(self.pin_s.aw_stalls)
            lsu_w = [
                self.s.init_write(i.addr, v, awid=k, **lsu_kw(i.addr, LSU_PROT, write=True))
                for k, (i, v) in enumerate(zip(cfg.lsu_regs, cfg.lsu_values))
            ]
            await ClockCycles(self.clk, LSU_HOLD)
            held_b = len(self.pin_s.b) - ms[1]
            lsu_aw = _presented(self.pin_s.aw[ms[0] :], self.pin_s.aw_stalls[sw0:], planned)
            in_aw = len(self.pin.aw) - aw0
        finally:
            wch.pause = False
            wch.queue_occupancy_limit = w_depth
        line = (
            f"inbound aw={in_aw}/{len(in_w)} AW stalled at the m_axi pins, "
            f"lsu aw presented={lsu_aw}/{len(planned)} lsu b in {LSU_HOLD} clocks={held_b} "
            f"lone_read_clocks={lone}"
        )
        if held_b != 0 or lsu_aw != len(planned):
            self._ctrl_missing("INB-BP-LSUBLOCK", f"write: {line}")
        self.log.info("CTRL-INB-BP-LSUBLOCK seen: write %s", line)
        if await _wait_all(in_w + lsu_w, DRAIN_CAP) < 0:
            self._fail("GUARD-INB-BP-LIVE", "W-hold contention did not drain")
        for ev in in_w + lsu_w:
            if worst_resp(ev.data.resp) != RESP_OKAY:
                bad.append(f"write bresp={worst_resp(ev.data.resp)}")
        expect = {a.addr: (a.value, a.reg) for a in cfg.inb_w}
        expect.update({i.addr: (v, i) for i, v in zip(cfg.lsu_regs, cfg.lsu_values)})
        for addr, (want, info) in expect.items():
            resp, got = await self._rd(self.m, addr, lsu=False)
            mask = write_mask(info)
            if resp != RESP_OKAY or (got & mask) != (want & mask):
                bad.append(f"0x{addr:08x} resp={resp} read 0x{got:08x} want 0x{want:08x}")

        # RREADY held on the inbound master: its reads fill the bridge, and the
        # LSU reads queue behind them.
        ar0, st0 = len(self.pin.ar), len(self.pin.ar_stalls)
        self._hold_on("r")
        in_r = [self.m.init_read(a.addr, 4, arid=a.axi_id, size=SIZE_4B) for a in cfg.inb_r]
        await _wait_until(
            lambda: len(self.pin.ar_stalls) > st0 or len(self.pin.ar) - ar0 >= len(in_r),
            FILL_CAP,
        )
        await ClockCycles(self.clk, QUEUE_HOLD)
        ms = self.pin_s.mark()
        sr0 = len(self.pin_s.ar_stalls)
        lsu_r = [
            self.s.init_read(i.addr, 4, arid=k, **lsu_kw(i.addr, LSU_PROT))
            for k, i in enumerate(cfg.lsu_regs)
        ]
        await ClockCycles(self.clk, LSU_HOLD)
        held_r = len(self.pin_s.r) - ms[3]
        lsu_ar = _presented(self.pin_s.ar[ms[2] :], self.pin_s.ar_stalls[sr0:], planned)
        self._hold_off("r")
        line = (
            f"inbound ar={len(self.pin.ar) - ar0} lsu ar presented={lsu_ar}/{len(planned)} "
            f"lsu r in {LSU_HOLD} clocks={held_r} lone_read_clocks={lone}"
        )
        if held_r != 0 or lsu_ar != len(planned):
            self._ctrl_missing("INB-BP-LSUBLOCK", f"read: {line}")
        self.log.info("CTRL-INB-BP-LSUBLOCK seen: read %s", line)
        if await _wait_all(in_r + lsu_r, DRAIN_CAP) < 0:
            self._fail("GUARD-INB-BP-LIVE", "R-hold contention did not drain")
        for ev, a in zip(in_r, cfg.inb_r):
            want, info = expect[a.addr]
            got, mask = _rdata(ev), write_mask(info)
            if worst_resp(ev.data.resp) != RESP_OKAY or (got & mask) != (want & mask):
                bad.append(
                    f"inbound read 0x{a.addr:08x} resp={worst_resp(ev.data.resp)} "
                    f"data 0x{got:08x} want 0x{want:08x}"
                )
        for ev, i, v in zip(lsu_r, cfg.lsu_regs, cfg.lsu_values):
            got, mask = _rdata(ev), write_mask(i)
            if worst_resp(ev.data.resp) != RESP_OKAY or (got & mask) != (v & mask):
                bad.append(
                    f"LSU read 0x{i.addr:08x} resp={worst_resp(ev.data.resp)} "
                    f"data 0x{got:08x} want 0x{v:08x}"
                )
        if bad:
            self._fail("CHK-INB-BP-LSU", "; ".join(bad[:6]))
        self.log.info(
            "CHK-INB-BP-LSU PASS: %d LSU and %d inbound writes, %d LSU and %d inbound reads "
            "OKAY with their own values",
            len(lsu_w),
            len(in_w),
            len(lsu_r),
            len(in_r),
        )

    # ---- per-target holds past the local crossbar ---------------------------
    async def _target_set(self, t: str, ch: str, accesses: list[Access], issue) -> list:
        """One held set to target ``t``.

        CTRL-INB-TGT-HOLD needs a waiting response and a request channel that is
        stalled in each of the SETTLE clocks before the first response handshake:
        the path is full when READY is released.
        """
        stalls = self.pin.aw_stalls if ch == "b" else self.pin.ar_stalls
        rsps = self.pin.b if ch == "b" else self.pin.r
        st0, rsp0, w0 = len(stalls), len(rsps), self.chan.waiting_clocks(ch)
        evs = await self.t.run_held_response_set(
            self.chan,
            self.hold,
            ch,
            lambda: [issue(a) for a in accesses],
            fill_cap=FILL_CAP,
            queue_clocks=TGT_QUEUE_HOLD,
            drain_cap=DRAIN_CAP,
            guard="GUARD-INB-BP-LIVE",
        )
        req = "aw" if ch == "b" else "ar"
        stall, wait = len(stalls) - st0, self.chan.waiting_clocks(ch) - w0
        stalled = {c for c, *_ in stalls[st0:]}
        first = rsps[rsp0][0] if len(rsps) > rsp0 else 0
        full = 0
        while first - full - 1 in stalled:
            full += 1
        line = (
            f"target={t} {ch}valid-without-ready clocks={wait} "
            f"{req}valid-without-ready clocks={stall}, {full} of them up to the first {ch} "
            f"(floor {SETTLE}) accesses={len(accesses)}"
        )
        if full < SETTLE or wait <= 0:
            self._ctrl_missing("INB-TGT-HOLD", line)
        self.log.info("CTRL-INB-TGT-HOLD seen: %s", line)
        await ClockCycles(self.clk, SETTLE)
        self._no_xz()
        return evs

    async def _target_holds(self, cfg: TargetHoldCfg) -> None:
        """CHK-INB-TGT-WRITE / CHK-INB-TGT-READ: a held set to each local-crossbar target."""
        self.log.info("INB-TGT config: %s", cfg.summary())
        wch = self.m.channels["w_delay"]
        w_depth = wch.queue_occupancy_limit
        for t in cfg.cells:
            await self._prime(
                "INB-TGT-PRIME", [(c.addr, c.mask, cfg.final[c.addr]) for c in cfg.cells[t]]
            )
            # An unbounded W queue keeps the master issuing AWs while W stalls.
            wch.queue_occupancy_limit = -1
            try:
                evs = await self._target_set(
                    t,
                    "b",
                    cfg.writes[t],
                    lambda a: self.m.init_write(a.addr, a.value, awid=a.axi_id, size=SIZE_4B),
                )
            finally:
                wch.queue_occupancy_limit = w_depth
            bad = [
                f"id={a.axi_id} 0x{a.addr:08x} bresp={worst_resp(ev.data.resp)}"
                for a, ev in zip(cfg.writes[t], evs)
                if worst_resp(ev.data.resp) != RESP_OKAY
            ]
            for c in cfg.cells[t]:
                resp, got = await self._rd(self.m, c.addr, lsu=False)
                want = cfg.final[c.addr]
                if resp != RESP_OKAY or (got & c.mask) != (want & c.mask):
                    bad.append(
                        f"0x{c.addr:08x} resp={resp} read 0x{got:08x} want 0x{want:08x} "
                        f"mask 0x{c.mask:08x}"
                    )
            if bad:
                self._fail("CHK-INB-TGT-WRITE", f"target={t} " + "; ".join(bad[:6]))
            self.log.info(
                "CHK-INB-TGT-WRITE PASS: target=%s %d writes on %d IDs answered OKAY, "
                "%d cells hold their last value",
                t,
                len(evs),
                len(cfg.ids[t]),
                len(cfg.cells[t]),
            )

            evs = await self._target_set(
                t,
                "r",
                cfg.reads[t],
                lambda a: self.m.init_read(a.addr, 4, arid=a.axi_id, size=SIZE_4B),
            )
            bad = []
            for a, ev in zip(cfg.reads[t], evs):
                resp, got = worst_resp(ev.data.resp), _rdata(ev)
                mask, want = cfg.mask(t, a.addr), cfg.final[a.addr]
                if resp != RESP_OKAY or (got & mask) != (want & mask):
                    bad.append(
                        f"id={a.axi_id} 0x{a.addr:08x} rresp={resp} read 0x{got:08x} "
                        f"want 0x{want:08x} mask 0x{mask:08x}"
                    )
            if bad:
                self._fail("CHK-INB-TGT-READ", f"target={t} " + "; ".join(bad[:6]))
            self.log.info(
                "CHK-INB-TGT-READ PASS: target=%s %d reads on %d IDs answered OKAY with "
                "each cell's last written value",
                t,
                len(evs),
                len(cfg.ids[t]),
            )

    # ---- refused accesses: error-subordinate fill and ID echo ---------------
    async def _blocked(self, cfg: InboundBpCfg) -> None:
        resp0, before = await self._rd(self.s, cfg.blk_addr, lsu=True)
        m0 = self.pin.mark()
        refused = [Access(cfg.blk_addr, i) for i in cfg.blk_rids]
        stall, wait, _took = await self._held_set(
            "r",
            refused,
            lambda a: self.m.init_read(a.addr, 4, arid=a.axi_id, size=SIZE_4B),
        )
        flipped = ~before & 0xFFFF_FFFF
        # The error subordinate takes W only while its two-entry B FIFO has
        # room, so with BREADY low W stalls first. The master's W queue is
        # unbounded for the hold: at its default depth of 2 a stalled W
        # channel stops the master's AWs before AW stalls at the pins.
        wch = self.m.channels["w_delay"]
        w_depth = wch.queue_occupancy_limit
        wch.queue_occupancy_limit = -1
        try:
            stall_w, wait_w, _took = await self._held_set(
                "b",
                [Access(cfg.blk_addr, i) for i in cfg.blk_wids],
                lambda a: self.m.init_write(a.addr, flipped, awid=a.axi_id, size=SIZE_4B),
            )
        finally:
            wch.queue_occupancy_limit = w_depth
        line = (
            f"refused reads={len(cfg.blk_rids)} ar_stall={stall} r_wait={wait} "
            f"refused writes={len(cfg.blk_wids)} aw_stall={stall_w} b_wait={wait_w}"
        )
        if min(stall, wait, stall_w, wait_w) <= 0:
            self._ctrl_missing("INB-BP-BLK", line)
        self.log.info("CTRL-INB-BP-BLK seen: %s", line)
        bad: list[str] = []
        want_resp = RESP_DECERR
        ar, r = self.pin.ar[m0[2] :], self.pin.r[m0[3] :]
        aw, b = self.pin.aw[m0[0] :], self.pin.b[m0[1] :]
        for kind, reqs, rsps in (("r", ar, r), ("b", aw, b)):
            want_ids = sorted(x[1] for x in reqs)
            got_ids = sorted(x[1] for x in rsps)
            if want_ids != got_ids:
                bad.append(f"{kind}: response IDs {got_ids[:8]} != request IDs {want_ids[:8]}")
            codes = {x[2] for x in rsps}
            if codes != {want_resp}:
                bad.append(f"{kind}: response codes {sorted(codes)} want {want_resp}")
        resp1, after = await self._rd(self.s, cfg.blk_addr, lsu=True)
        if resp0 != RESP_OKAY or resp1 != RESP_OKAY or after != before:
            bad.append(
                f"filter entry 0x{cfg.blk_addr:08x} 0x{before:08x}->0x{after:08x} "
                f"resp {resp0}/{resp1}"
            )
        if bad:
            self._fail("CHK-INB-BP-BLOCKED", "; ".join(bad[:6]))
        self.log.info(
            "CHK-INB-BP-BLOCKED PASS: %d refused reads and %d refused writes answered DECERR, "
            "response IDs equal request IDs (BID %s), entry register unchanged",
            len(r),
            len(b),
            [x[1] for x in b],
        )


@pyuvm.test()
class sep_axi_order_sweep_m_axi_test(_s_axi.sep_axi_order_sweep_test):
    """The s_axi sweep contracts hold on the SMN inbound master.

    The SEP inbound filter blocks unmatched traffic, and a transaction that no
    enabled entry matches takes that policy (hw/ip/axi_filter/doc/index.adoc,
    Instances and Match, Then Permit), so the CPU-LSU master programs coarse
    read+write allow windows over the swept span before the walk starts. The
    windows leave the filter rule bank itself outside every window, and the
    rule-bank registers are excluded from this walk, so the sweep cannot
    rewrite the gate it is driving through.
    """

    SWEEP_BUS = "m_axi"
    required_evidence = (
        "CHK-SI-BACKPRESSURE",
        "CHK-ORDER-LAND",
        "CHK-INB-BP-WRITE",
        "CHK-INB-BP-READ",
        "CHK-INB-BP-LSU",
        "CHK-INB-BP-BLOCKED",
        "CHK-INB-TGT-WRITE",
        "CHK-INB-TGT-READ",
    )
    CELL_FLOOR = M_AXI_CELL_FLOOR

    async def open_sweep_path(self, cfg: SepAxiOrderSweepCfg) -> None:
        """Program the inbound-filter allow windows from the CPU-LSU side."""
        filt = SepInboundFilter(self)
        await filt.disable_all()
        for entry, (name, start, end) in enumerate(M_AXI_ALLOW_WINDOWS):
            rule = SepInboundFilterCfg(entry=entry, allow_addr=start)
            await filt.program_rule(rule, read_allowed=True, write_allowed=True, end_addr=end)
            self.logger.info(
                "inbound filter entry %d allows %s 0x%08x..0x%08x r+w", entry, name, start, end
            )

    async def run_scenario(self) -> None:
        """The sweep, then the backpressure legs; the allow windows close at the end."""
        leg_failed = True
        self.cfg.wdt_clk_period_ns = WDT_CLK_RATIO * self.cfg.sys_clk_period_ns
        self.logger.info(
            "INFO-WDT-CLK clk_wdt=%s ns (%dx core)", self.cfg.wdt_clk_period_ns, WDT_CLK_RATIO
        )
        try:
            await super().run_scenario()
            cfg = SepAxiOrderSweepCfg(self.random_seed(), bus=self.SWEEP_BUS)
            sweep = SepAxiOrderSweep(self, bus=self.SWEEP_BUS)
            await sweep.run_backpressure_leg(cfg.bp_leg)
            await InboundBackpressureLeg(self).run(self.random_seed())
            leg_failed = False
        finally:
            await self.close_allow_windows(leg_failed=leg_failed)

    async def close_allow_windows(self, *, leg_failed: bool) -> None:
        """Close every inbound-filter window.

        A failure to close is raised only when the legs passed. After a leg
        failure it is logged, so the leg's own failure stays the test verdict.
        """
        try:
            await SepInboundFilter(self).disable_all()
        except Exception:
            if not leg_failed:
                raise
            self.logger.exception("inbound filter windows did not close after a leg failure")
