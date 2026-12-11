# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy-source register writes with byte stores, single-pulse and read-only registers.

The entropy-source register block takes AXI4-Lite write strobes
(``hw/sys/sep/doc/fabric.adoc``, SEP interconnect: "Write strobes remain
available on AXI4-Lite"), so a byte or halfword store changes only the fields
in its own byte lanes (IHI 0022 A3.4.3). Every store here has an LSU shape: one
beat, AxSIZE 0 or 1, WSTRB on the addressed lanes only, and the LSU
attributes of ``lsu_attrs``.

The expected value of each field comes from its RDL access in the shared
register model (``register_fields``): a read-write field takes the strobed
bytes and keeps the others, a ``woset`` field only sets on a strobed 1, and a
read-only, write-only, volatile or ``woclr`` field is not compared. The
register is first written with a full word and read back; that read-back is
the old value of the byte store. FIPS_LOCK.LOCK stays 0 for the whole leg: the
lock makes every compared field ignore writes (``entropy_source.rdl``
``swwel``), so a lock read as 1 before the leg is a bench-state failure.

INTR_TEST is single-pulse write-only: a 1 pulses the interrupt source, which
latches the matching INTR_STATUS bit ("Write one to pulse ...",
``entropy_source.rdl`` INTR_TEST; INTR_STATUS "Reports latched interrupt
status; write one to clear a bit"). The test bits of one byte lane go out in a
byte store, so the INTR_STATUS bits of that lane must set and the bits of the
other lanes must stay 0. That phase runs with CTRL.MODULE_ENABLE and
FIFO_CTRL.ENABLE at 0, so no entropy-path event sets a status bit while it
runs ("Clearing this field holds the main state machine idle"; FIFO_CTRL
ENABLE "Enables FIFO writes").

FIFO_RDATA and BIW_OBS_RDATA are read-only (``sw = r``); a read of either pops
one word. A full-word write to FIFO_RDATA must not move FIFO_STATUS.RPTR. A
read of FIFO_RDATA after it must move RPTR by one, so the pointer is shown to
observe a pop. The leg drives the raw noise (``+esrc_noise_force``) and waits,
bounded, for FIFO_STATUS.LEVEL above 0 before the write, so both checks grade
on every seed; a FIFO that stays empty fails the leaf. The response of a write to a read-only register and of a read of
INTR_TEST have no specification line and are logged only.

DEBUG_CTRL takes every SELECT_SIGNAL value 0..255, each with SELECT_FREQ_DIV
set to the value modulo 8, and each write reads back as written (read-write
fields in ``entropy_source.rdl``). The selected and divided monitor signal has
no observer: ``hw/sys/sep/rtl/sep_trng.sv`` leaves ``signal_monitor_o`` open,
so only the register readback is graded.

The read-write pairs put a write to DEBUG_CTRL and a read of ALERT_THRESHOLD
(another 8-byte block) in flight together, issued 0 to RW_SKEW_MAX clocks
apart in either order. Each access is one LSU-shape beat on its own ID. The
register block takes one request per clock, so a read and a write that reach
it together are serialised. The write must read back as written and the read
must return the ALERT_THRESHOLD reset value, which nothing in this test
writes (read-write fields in ``entropy_source.rdl``). With
``+sep_esrc_rw_ctrl`` the expected write value has one graded bit inverted,
which turns CHK-ESRC-RW-PAIR red.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from env.sep_axi_agent import SepAxiOp
from env.sep_fabric_common import lsu_kw
from env.sep_fabric_tap import AXPROT_LSU
from env.sep_seeded_rng import SepSeededRng
from sep_reg_meta import register_fields, sym, word_reset

# Seed salt: the draws of this leg do not shift the other streams of the test.
ESRC_STROBE_SALT = 0x4553_5243
# Bound on the wait for the first main-FIFO word: FIFO_STATUS polls spaced by
# FIFO_POLL_CYCLES clk_i edges. A FIFO still empty after it fails the leaf.
FIFO_POLL_CYCLES = 512
FIFO_POLL_LIMIT = 400
# Read-write pairs: issue skews 0..RW_SKEW_MAX clocks in either order, RW_PAIRS of
# each, on IDs RW_RD_ID and RW_WR_ID; a pair still open after RW_DRAIN clocks fails.
RW_SKEW_MAX = 3
RW_PAIRS = 2
RW_RD_ID = 1
RW_WR_ID = 2
RW_DRAIN = 2000


def esrc_addr(reg: str) -> int:
    return sym(f"ENTROPY_SOURCE_{reg}_REG_ADDR")


def field_mask(reg: str, name: str) -> int:
    _w, fields = register_fields(esrc_addr(reg))
    return next(f.mask for f in fields if f.name == name)


def graded_mask(addr: int) -> int:
    """Bits whose value after a write the RDL fixes: plain read-write and woset fields."""
    _w, fields = register_fields(addr)
    mask = 0
    for f in fields:
        if f.access == "read-write" and not f.volatile and f.write_modifier in (None, "oneToSet"):
            mask |= f.mask
    return mask


def expected_after_store(addr: int, old: int, data: int, lane: int, nbytes: int) -> int:
    """Register value after a store of ``nbytes`` at byte ``lane``, from the RDL access."""
    lanes = ((1 << (8 * nbytes)) - 1) << (8 * lane)
    wdata = (data << (8 * lane)) & lanes
    _w, fields = register_fields(addr)
    new = old
    for f in fields:
        if f.access != "read-write" or f.volatile:
            continue
        hit = f.mask & lanes
        if f.write_modifier is None:
            new = (new & ~hit) | (wdata & hit)
        elif f.write_modifier == "oneToSet":
            new |= wdata & hit
    return new & 0xFFFF_FFFF


@dataclass(frozen=True)
class EsrcStore:
    """A full-word prime, then a store of ``nbytes`` at byte ``lane``."""

    reg: str
    prime: int
    lane: int
    nbytes: int
    data: int


# Registers whose byte stores this leg walks, with the fields each prime sets to
# 1. A store to one lane leaves the fields of every other lane in place, so a
# register with fields in several lanes takes a store in each lane.
_MERGE_TARGETS: tuple[tuple[str, tuple[str, ...], tuple[int, ...]], ...] = (
    (
        "CTRL",
        (
            "MODULE_ENABLE",
            "AUTOTUNE_ENABLE",
            "BYPASS_ENTROPY_COMPRESSOR",
            "SHA256_WHITENING_ENABLE",
        ),
        (2,),
    ),
    (
        "INTR_ENABLE",
        (
            "HEALTH_TEST_FAILED",
            "FIFO_ERROR",
            "FIFO_OVERFLOW",
            "FIFO_UNDERFLOW",
            "PERSISTENT_FAILURE",
            "AUTOTUNE_FAIL",
            "BIW_OBS_OVERFLOW",
            "NOISE_OBS_OVERFLOW",
        ),
        (0, 1, 2, 3),
    ),
    ("FIFO_CTRL", ("ENABLE", "ENTROPY_CHURN_ENABLE"), (1,)),
    ("BIW_OBS_CTRL", ("RAW_ENABLE",), (1,)),
    ("NOISE_OBS_CTRL", ("RAW_ENABLE", "LANE_SEL"), (1,)),
)

# Full-word value walk: each named field bit is written to 1 and back to its
# reset value, and both read-backs are compared.
_WALK_BITS: tuple[tuple[str, str, tuple[int, ...]], ...] = (
    ("RING_OSC_TUNE", "SAMPLE_CLK_DETUNE", (6, 8, 10)),
    ("HEALTH_TEST_WINDOW_SIZE", "SIZE", (13,)),
)


class SepEsrcStrobeCfg:
    """The seeded byte stores of the leg: one per (register, prime, lane)."""

    def __init__(self, seed: int) -> None:
        self.seed = seed
        rng = SepSeededRng(seed ^ ESRC_STROBE_SALT)
        stores: list[EsrcStore] = []
        for reg, names, lanes in _MERGE_TARGETS:
            ones = sum(field_mask(reg, n) for n in names)
            reset = word_reset(esrc_addr(reg))
            for prime in ((reset & ~ones) | ones, reset & ~ones):
                for lane in lanes:
                    stores.append(EsrcStore(reg, prime, lane, 1, rng.getrandbits(8)))
        self.stores = tuple(stores)
        self.fips_lock_byte = rng.getrandbits(8)
        dbg = graded_mask(esrc_addr("DEBUG_CTRL"))
        skews = range(-RW_SKEW_MAX, RW_SKEW_MAX + 1)
        self.rw_pairs = tuple(
            (skew, rng.getrandbits(32) & dbg) for skew in skews for _ in range(RW_PAIRS)
        )

    def summary(self) -> str:
        regs = sorted({s.reg for s in self.stores})
        return f"seed={self.seed} stores={len(self.stores)} regs={','.join(regs)}"


class SepEsrcStrobe:
    """Drives the entropy-source byte-store leg; ``fails`` collects every FAIL line."""

    def __init__(self, test, cfg: SepEsrcStrobeCfg) -> None:
        self.test = test
        self.cfg = cfg
        self.log = test.logger
        self.fails: list[str] = []
        self.merge_ok = 0

    def _fail(self, line: str) -> None:
        self.fails.append(line)
        self.log.error(line)

    async def _rd(self, addr: int) -> int:
        seq = await self.test._lsu(SepAxiOp.READ, addr, 4)
        if not seq.resp_ok:
            raise AssertionError(f"ESRC read @0x{addr:08x} resp={seq.resp_code} not OKAY")
        return seq.rdata & 0xFFFF_FFFF

    async def _wr(self, addr: int, data: int, nbytes: int = 4, **kw):
        seq = await self.test._lsu(SepAxiOp.WRITE, addr, nbytes, data, **kw)
        if not kw and not seq.resp_ok:
            raise AssertionError(f"ESRC write @0x{addr:08x} resp={seq.resp_code} not OKAY")
        return seq

    async def run(self) -> None:
        lock_addr = esrc_addr("FIPS_LOCK")
        lock = await self._rd(lock_addr)
        if lock & field_mask("FIPS_LOCK", "LOCK"):
            raise AssertionError(
                f"CTRL-MISSING ESRC-STROBE-UNLOCKED: FIPS_LOCK=0x{lock:08x} before the leg"
            )
        self.log.info("CTRL-ESRC-STROBE-UNLOCKED seen: FIPS_LOCK=0x%08x", lock)

        noise = self.test.start_esrc_noise_driver(seed_base=self.cfg.seed)
        try:
            await self._ro_write()
            await self._merge()
            await self._fips_lock_store()
            await self._intr_test()
            await self._value_walk()
            await self._debug_select_walk()
            await self._rw_pairs()
            for reg, _names, _lanes in _MERGE_TARGETS:
                await self._wr(esrc_addr(reg), word_reset(esrc_addr(reg)))
        finally:
            await noise.stop()
        if self.fails:
            raise AssertionError(f"ESRC strobe leg: {len(self.fails)} failure(s): {self.fails[0]}")

    async def _merge(self) -> None:
        for s in self.cfg.stores:
            addr = esrc_addr(s.reg)
            mask = graded_mask(addr)
            await self._wr(addr, s.prime)
            old = await self._rd(addr)
            if (old ^ s.prime) & mask:
                self._fail(
                    f"CHK-ESRC-STROBE FAIL: {s.reg} prime 0x{s.prime:08x} read back 0x{old:08x}"
                    f" mask 0x{mask:08x}"
                )
                continue
            await self._wr(addr + s.lane, s.data, s.nbytes)
            got = await self._rd(addr)
            want = expected_after_store(addr, old, s.data, s.lane, s.nbytes)
            if (got ^ want) & mask:
                self._fail(
                    f"CHK-ESRC-STROBE FAIL: {s.reg} old 0x{old:08x} store 0x{s.data:02x}@lane{s.lane}"
                    f" read 0x{got:08x} want 0x{want:08x} mask 0x{mask:08x}"
                )
                continue
            self.merge_ok += 1
            self.log.info(
                "CHK-ESRC-STROBE PASS: %s old=0x%08x store=0x%02x@lane%d read=0x%08x mask=0x%08x",
                s.reg,
                old,
                s.data,
                s.lane,
                got,
                mask,
            )
        if self.merge_ok != len(self.cfg.stores):
            self._fail(
                f"CHK-ESRC-STROBE FAIL: {self.merge_ok} of {len(self.cfg.stores)} byte stores matched"
            )
        else:
            self.log.info(
                "CHK-ESRC-STROBE PASS: %d byte store(s) kept every field outside their lane",
                self.merge_ok,
            )

    async def _fips_lock_store(self) -> None:
        """A byte store to lane 1 of FIPS_LOCK leaves LOCK (bit 0, woset) at 0."""
        addr = esrc_addr("FIPS_LOCK")
        await self._wr(addr + 1, self.cfg.fips_lock_byte, 1)
        got = await self._rd(addr)
        if got & field_mask("FIPS_LOCK", "LOCK"):
            self._fail(f"CHK-ESRC-FIPS-LOCK-HOLD FAIL: FIPS_LOCK=0x{got:08x} after a lane-1 store")
        else:
            self.log.info(
                "CHK-ESRC-FIPS-LOCK-HOLD PASS: FIPS_LOCK=0x%08x after store 0x%02x@lane1",
                got,
                self.cfg.fips_lock_byte,
            )

    async def _intr_test(self) -> None:
        """Byte store of one lane's INTR_TEST bits sets that lane's INTR_STATUS bits only."""
        ctrl, fifo_ctrl = esrc_addr("CTRL"), esrc_addr("FIFO_CTRL")
        status, test = esrc_addr("INTR_STATUS"), esrc_addr("INTR_TEST")
        await self._wr(ctrl, word_reset(ctrl) & ~field_mask("CTRL", "MODULE_ENABLE"))
        await self._wr(fifo_ctrl, word_reset(fifo_ctrl) & ~field_mask("FIFO_CTRL", "ENABLE"))
        _w, fields = register_fields(test)
        all_bits = sum(f.mask for f in fields)
        rd = await self.test._lsu(SepAxiOp.READ, test, 4, allow_ungraded_read_resp=True)
        self.log.info(
            "INFO-ESRC-INTR-TEST-READ: resp=%d rdata=0x%08x", rd.resp_code, rd.rdata & 0xFFFF_FFFF
        )
        for lane in range(4):
            lane_bits = all_bits & (0xFF << (8 * lane))
            await self._wr(status, all_bits)
            pre = await self._rd(status)
            if pre & all_bits:
                raise AssertionError(
                    f"CTRL-MISSING ESRC-INTR-TEST-PRE: INTR_STATUS=0x{pre:08x} after the clear,"
                    f" lane {lane}"
                )
            self.log.info("CTRL-ESRC-INTR-TEST-PRE seen: INTR_STATUS=0x%08x lane %d", pre, lane)
            await self._wr(test + lane, lane_bits >> (8 * lane), 1)
            got = await self._rd(status)
            if (got & all_bits) != lane_bits:
                self._fail(
                    f"CHK-ESRC-INTR-TEST-LANE FAIL: lane {lane} INTR_STATUS=0x{got:08x}"
                    f" want 0x{lane_bits:08x}"
                )
                continue
            self.log.info("CHK-ESRC-INTR-TEST-LANE PASS: lane %d INTR_STATUS=0x%08x", lane, got)
            await self._wr(status, lane_bits)
            clr = await self._rd(status)
            if clr & all_bits:
                self._fail(f"CHK-ESRC-INTR-STATUS-CLEAR FAIL: lane {lane} INTR_STATUS=0x{clr:08x}")
            else:
                self.log.info(
                    "CHK-ESRC-INTR-STATUS-CLEAR PASS: lane %d INTR_STATUS 0x%08x -> 0x%08x",
                    lane,
                    got,
                    clr,
                )
        await self._wr(ctrl, word_reset(ctrl))
        await self._wr(fifo_ctrl, word_reset(fifo_ctrl))

    async def _ro_write(self) -> None:
        """A write to FIFO_RDATA does not pop; a read after it does."""
        st_addr = esrc_addr("FIFO_STATUS")
        level_m, rptr_m = field_mask("FIFO_STATUS", "LEVEL"), field_mask("FIFO_STATUS", "RPTR")
        before = await self._rd(st_addr)
        polls = 0
        while not before & level_m:
            polls += 1
            if polls > FIFO_POLL_LIMIT:
                raise AssertionError(
                    f"CTRL-MISSING ESRC-FIFO-FILL: FIFO_STATUS=0x{before:08x} after"
                    f" {FIFO_POLL_LIMIT * FIFO_POLL_CYCLES} clk_i cycles of driven noise"
                )
            await ClockCycles(cocotb.top.clk_i, FIFO_POLL_CYCLES)
            before = await self._rd(st_addr)
        self.log.info(
            "CTRL-ESRC-FIFO-FILL seen: FIFO_STATUS=0x%08x after %d poll(s)", before, polls
        )
        wr = await self._wr(esrc_addr("FIFO_RDATA"), 0xFFFF_FFFF, allow_unverified_write_resp=True)
        after = await self._rd(st_addr)
        await self._rd(esrc_addr("FIFO_RDATA"))
        popped = await self._rd(st_addr)
        self.log.info(
            "INFO-ESRC-RO-WRITE: FIFO_RDATA resp=%d FIFO_STATUS before=0x%08x after=0x%08x"
            " after_read=0x%08x",
            wr.resp_code,
            before,
            after,
            popped,
        )
        lsb = (rptr_m & -rptr_m).bit_length() - 1
        step = ((popped & rptr_m) - (after & rptr_m)) >> lsb & (rptr_m >> lsb)
        if step != 1:
            raise AssertionError(
                f"CTRL-MISSING ESRC-FIFO-POP: FIFO_STATUS 0x{after:08x} -> 0x{popped:08x}"
                " after a FIFO_RDATA read"
            )
        self.log.info("CTRL-ESRC-FIFO-POP seen: RPTR moved by 1 on a FIFO_RDATA read")
        if (before ^ after) & rptr_m:
            self._fail(
                f"CHK-ESRC-RO-NO-POP FAIL: FIFO_STATUS 0x{before:08x} -> 0x{after:08x}"
                " after a FIFO_RDATA write"
            )
        else:
            self.log.info(
                "CHK-ESRC-RO-NO-POP PASS: RPTR unchanged by a FIFO_RDATA write (0x%08x -> 0x%08x)",
                before,
                after,
            )
        obs = esrc_addr("BIW_OBS_STATUS")
        ob0 = await self._rd(obs)
        bw = await self._wr(
            esrc_addr("BIW_OBS_RDATA"), 0xFFFF_FFFF, allow_unverified_write_resp=True
        )
        ob1 = await self._rd(obs)
        self.log.info(
            "INFO-ESRC-RO-WRITE: BIW_OBS_RDATA resp=%d BIW_OBS_STATUS 0x%08x -> 0x%08x",
            bw.resp_code,
            ob0,
            ob1,
        )

    async def _debug_select_walk(self) -> None:
        addr = esrc_addr("DEBUG_CTRL")
        sel_m, div_m = (
            field_mask("DEBUG_CTRL", "SELECT_SIGNAL"),
            field_mask("DEBUG_CTRL", "SELECT_FREQ_DIV"),
        )
        sel_lsb = (sel_m & -sel_m).bit_length() - 1
        div_lsb = (div_m & -div_m).bit_length() - 1
        mask = graded_mask(addr)
        count = (sel_m >> sel_lsb) + 1
        div_count = (div_m >> div_lsb) + 1
        ok = 0
        for sel in range(count):
            want = (sel << sel_lsb) | ((sel % div_count) << div_lsb)
            await self._wr(addr, want)
            got = await self._rd(addr)
            if (got ^ want) & mask:
                self._fail(
                    f"CHK-ESRC-DEBUG-SELECT-WALK FAIL: DEBUG_CTRL wrote 0x{want:08x} read 0x{got:08x}"
                )
            else:
                ok += 1
        await self._wr(addr, word_reset(addr))
        if ok == count:
            self.log.info(
                "CHK-ESRC-DEBUG-SELECT-WALK PASS: %d SELECT_SIGNAL values, SELECT_FREQ_DIV 0..%d,"
                " read back as written",
                ok,
                div_count - 1,
            )

    async def _value_walk(self) -> None:
        for reg, name, bits in _WALK_BITS:
            addr = esrc_addr(reg)
            reset = word_reset(addr)
            lsb = (field_mask(reg, name) & -field_mask(reg, name)).bit_length() - 1
            value = reset | sum(1 << (lsb + b) for b in bits)
            mask = graded_mask(addr)
            for want in (value, reset):
                await self._wr(addr, want)
                got = await self._rd(addr)
                if (got ^ want) & mask:
                    self._fail(
                        f"CHK-ESRC-VALUE-WALK FAIL: {reg} wrote 0x{want:08x} read 0x{got:08x}"
                    )
                else:
                    self.log.info(
                        "CHK-ESRC-VALUE-WALK PASS: %s.%s wrote 0x%08x read 0x%08x",
                        reg,
                        name,
                        want,
                        got,
                    )

    async def _rw_pair(self, drv, skew: int, value: int) -> tuple[bool, int, int, int]:
        """One read-write pair; returns (overlap, read resp, read data, write resp)."""
        rd_addr, wr_addr = esrc_addr("ALERT_THRESHOLD"), esrc_addr("DEBUG_CTRL")

        def rd():
            return drv.init_read(rd_addr, 4, arid=RW_RD_ID, **lsu_kw(rd_addr, AXPROT_LSU))

        def wr():
            kw = lsu_kw(wr_addr, AXPROT_LSU, write=True)
            return drv.init_write(wr_addr, value, awid=RW_WR_ID, **kw)

        first, second = (wr, rd) if skew >= 0 else (rd, wr)
        ev_a = first()
        if abs(skew):
            await ClockCycles(cocotb.top.clk_i, abs(skew))
        overlap = not ev_a.is_set()
        ev_b = second()
        ev_w, ev_r = (ev_a, ev_b) if skew >= 0 else (ev_b, ev_a)
        for _ in range(RW_DRAIN):
            if ev_w.is_set() and ev_r.is_set():
                break
            await RisingEdge(cocotb.top.clk_i)
        if not (ev_w.is_set() and ev_r.is_set()):
            raise AssertionError(
                f"ESRC read-write pair skew {skew}: not complete after {RW_DRAIN} clocks"
            )
        rdata = int.from_bytes(bytes(ev_r.data.data), "little") & 0xFFFF_FFFF
        return overlap, int(ev_r.data.resp), rdata, int(ev_w.data.resp)

    async def _rw_pairs(self) -> None:
        drv = self.test.env.axi_agent.driver.axi.driver
        wr_addr, rd_addr = esrc_addr("DEBUG_CTRL"), esrc_addr("ALERT_THRESHOLD")
        wr_mask, rd_mask = graded_mask(wr_addr), graded_mask(rd_addr)
        rd_want = word_reset(rd_addr)
        flip = (wr_mask & -wr_mask) if "sep_esrc_rw_ctrl" in cocotb.plusargs else 0
        overlaps = ok = 0
        for skew, value in self.cfg.rw_pairs:
            overlap, r_resp, rdata, w_resp = await self._rw_pair(drv, skew, value)
            overlaps += overlap
            got = await self._rd(wr_addr)
            want = value ^ flip
            if r_resp or w_resp or (got ^ want) & wr_mask or (rdata ^ rd_want) & rd_mask:
                self._fail(
                    f"CHK-ESRC-RW-PAIR FAIL: skew {skew} wrote DEBUG_CTRL 0x{want:08x}"
                    f" (bresp {w_resp}) read back 0x{got:08x}; ALERT_THRESHOLD read"
                    f" 0x{rdata:08x} (rresp {r_resp}) want 0x{rd_want:08x}"
                )
            else:
                ok += 1
        await self._wr(wr_addr, word_reset(wr_addr))
        if not overlaps:
            raise AssertionError(
                f"CTRL-MISSING ESRC-RW-OVERLAP: none of {len(self.cfg.rw_pairs)} pairs"
                " had both accesses in flight"
            )
        self.log.info(
            "CTRL-ESRC-RW-OVERLAP seen: %d of %d pairs had both accesses in flight",
            overlaps,
            len(self.cfg.rw_pairs),
        )
        if ok == len(self.cfg.rw_pairs):
            self.log.info(
                "CHK-ESRC-RW-PAIR PASS: %d read-write pairs, skews -%d..%d; every write read"
                " back as written and every ALERT_THRESHOLD read returned 0x%08x OKAY",
                ok,
                RW_SKEW_MAX,
                RW_SKEW_MAX,
                rd_want,
            )
