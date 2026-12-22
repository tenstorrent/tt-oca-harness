# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP-side KM mailbox accesses with a timing profile: AW/W order and B/R backpressure.

A plain SEP access presents AW and W in one cycle and takes its response at
once, so the mailbox never sees a write address wait for its data, a second
request arrive while a response waits, or a response held by the master. The
VIP master accepts an ``AxiTimingProfile`` (``ocah_axi_vip``) that delays one
write channel behind the other and holds BREADY or RREADY for a number of
clocks. This module applies one profile per call and issues the accesses on
the external SMN-inbound master (``m_axi``). The CPU-LSU splice issues only
what the core issues: BREADY and RREADY held at 1 and AW with W, so timing
profiles go to ``m_axi``, which passes the inbound filter. ``m_axi_window``
opens one filter entry over the SEP-side mailbox registers for the legs and
disables it on exit (``SepInboundFilter.window``). ``MaxiShape``
records the handshakes and ready holds each call put on the m_axi ports.
``ungraded`` issues single accesses of the shapes the core
issues, on the CPU-LSU splice.

``concurrent`` issues several single-beat accesses in one cycle on one AXI ID,
so they are outstanding together. AXI keeps same-ID responses in issue order,
and each result is returned in issue order.
"""

from __future__ import annotations

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field

import cocotb
from cocotb.triggers import FallingEdge
from ocah_axi_vip import AxiTimingProfile

from seq_lib.sep_axi_access_seq import SepAxiAccessSeq, SepAxiOp
from seq_lib.sep_inbound_filter_rule_seq import SepInboundFilter
from seq_lib.sep_km_mailbox_seq import KM_MBOX_BASE, KM_MBOX_SIZE

# Clocks one access may take before it counts as stuck. The longest profile
# holds a response for well under 100 clocks.
BP_TIMEOUT_CYCLES = 4000
ORDERS = ("same", "aw_first", "w_first")
# A BREADY or RREADY hold counts from the start of the call, not from the
# response, so every drawn hold adds these clocks for the m_axi response to
# arrive. A shape check fails a call whose response did not wait.
BP_ANSWER_CLKS = 32


@dataclass(frozen=True)
class MboxAccess:
    """One single-beat 32-bit access; ``data`` None is a read."""

    offset: int
    data: int | None = None


@dataclass(frozen=True)
class MboxResult:
    resp: int
    data: int
    timed_out: bool


def draw_fifo_cells(rng, extra: int) -> tuple[tuple[str, int, int, int], ...]:
    """(order, depth, BREADY hold, word) of the single SEP_WRITE_DATA writes of a
    backpressure fill: every order of ``ORDERS`` once, then ``extra`` drawn orders."""
    cells = []
    for order in (*ORDERS, *(rng.choice(ORDERS) for _ in range(extra))):
        hold = BP_ANSWER_CLKS + rng.randrange(8, 25)
        cells.append((order, rng.randrange(1, 5), hold, rng.getrandbits(32)))
    return tuple(cells)


def profile_for(order: str, depth: int, b_ready: int = 0, r_ready: int = 0) -> AxiTimingProfile:
    """The timing profile of one write order: ``depth`` clocks between AW and W."""
    if order not in ORDERS:
        raise ValueError(f"unknown write order {order!r}")
    return AxiTimingProfile(
        aw_delay=depth if order == "w_first" else 0,
        w_delay=depth if order == "aw_first" else 0,
        b_ready_delay=b_ready,
        r_ready_delay=r_ready,
    )


@dataclass
class MaxiShape:
    """Handshakes and ready holds seen on the m_axi ports during one call.

    Sampled at each falling clock edge from the ``sep_uvm_top`` m_axi ports.
    ``w_out`` / ``r_out`` are the most writes (AW handshakes not yet answered
    by a B handshake) and reads (AR not yet answered by R) outstanding at
    once. ``b_held`` / ``r_held`` are the most consecutive samples with the
    response valid at 1 and its ready at 0. ``w`` counts W handshakes,
    ``w_valid`` the samples with WVALID at 1, and ``w_held`` the most
    consecutive samples with WVALID at 1 and WREADY at 0: a write with an AW
    handshake and no B response shows whether the master never offered W
    (``w_valid`` 0) or the DUT never took it (``w_held`` up to the timeout).
    ``aw_at`` / ``w_at`` are the index of the first sample of the call with
    AWVALID / WVALID at 1 (-1 if none); ``write_order`` turns them into the
    AW/W order and gap of the call's first write.
    """

    aw: int = 0
    ar: int = 0
    b: int = 0
    r: int = 0
    w: int = 0
    w_valid: int = 0
    w_held: int = 0
    w_out: int = 0
    r_out: int = 0
    b_held: int = 0
    r_held: int = 0
    unknown: int = 0
    aw_at: int = -1
    w_at: int = -1
    _n: int = field(default=0, repr=False)
    _b_run: int = field(default=0, repr=False)
    _r_run: int = field(default=0, repr=False)
    _w_run: int = field(default=0, repr=False)

    def text(self) -> str:
        return (
            f"aw={self.aw} b={self.b} ar={self.ar} r={self.r} w_out={self.w_out} "
            f"r_out={self.r_out} b_held={self.b_held} r_held={self.r_held} "
            f"unknown={self.unknown} w={self.w} w_valid={self.w_valid} w_held={self.w_held} "
            f"aw_at={self.aw_at} w_at={self.w_at}"
        )

    def write_order(self) -> tuple[str, int] | None:
        """(order, gap) of the first AWVALID and WVALID samples, in ``ORDERS``
        terms; None if either valid never rose."""
        if self.aw_at < 0 or self.w_at < 0:
            return None
        if self.aw_at == self.w_at:
            return "same", 0
        if self.aw_at < self.w_at:
            return "aw_first", self.w_at - self.aw_at
        return "w_first", self.aw_at - self.w_at


class _MaxiShapeMonitor:
    _PORTS = (
        "awvalid",
        "awready",
        "wvalid",
        "wready",
        "bvalid",
        "bready",
        "arvalid",
        "arready",
        "rvalid",
        "rready",
    )

    def __init__(self) -> None:
        top = cocotb.top
        self.clk = top.clk_i
        self.sig = {n: getattr(top, f"m_axi_{n}") for n in self._PORTS}
        self.shape = MaxiShape()
        self.task = None

    def start(self) -> None:
        self.task = cocotb.start_soon(self._run())

    def stop(self) -> MaxiShape:
        self.task.cancel()
        return self.shape

    async def _run(self) -> None:
        s = self.shape
        while True:
            await FallingEdge(self.clk)
            s._n += 1
            vals = {n: h.value for n, h in self.sig.items()}
            if not all(v.is_resolvable for v in vals.values()):
                s.unknown += 1
                continue
            v = {n: int(x) for n, x in vals.items()}
            if v["awvalid"] and s.aw_at < 0:
                s.aw_at = s._n
            if v["wvalid"] and s.w_at < 0:
                s.w_at = s._n
            # A response that retires on the edge a request is accepted is
            # counted first: the two are never outstanding on the same clock.
            s.b += v["bvalid"] & v["bready"]
            s.r += v["rvalid"] & v["rready"]
            s.aw += v["awvalid"] & v["awready"]
            s.ar += v["arvalid"] & v["arready"]
            s.w_out = max(s.w_out, s.aw - s.b)
            s.r_out = max(s.r_out, s.ar - s.r)
            s.w += v["wvalid"] & v["wready"]
            s.w_valid += v["wvalid"]
            s._w_run = s._w_run + 1 if v["wvalid"] and not v["wready"] else 0
            s.w_held = max(s.w_held, s._w_run)
            s._b_run = s._b_run + 1 if v["bvalid"] and not v["bready"] else 0
            s._r_run = s._r_run + 1 if v["rvalid"] and not v["rready"] else 0
            s.b_held = max(s.b_held, s._b_run)
            s.r_held = max(s.r_held, s._r_run)


class SepKmMailboxBp:
    """Profiled accesses to the SEP-side KM mailbox registers on m_axi.

    ``shape`` holds the ``MaxiShape`` of the last ``write``, ``read`` or
    ``concurrent`` call.
    """

    def __init__(self, test, *, base: int = KM_MBOX_BASE) -> None:
        self.test = test
        self.base = base
        self.shape = MaxiShape()

    def m_axi_window(self) -> AbstractAsyncContextManager[None]:
        """Inbound-filter entry 0 allows m_axi reads and writes of the mailbox registers."""
        return SepInboundFilter(self.test).window(
            self.base, self.base + KM_MBOX_SIZE - 1, write=True, what="the KM mailbox"
        )

    def shape_check(
        self, *, out: int, held: str, order: str | None = None, depth: int = 0
    ) -> tuple[bool, tuple[str, int] | None]:
        """Whether the last call put ``out`` accesses outstanding at once and held
        the ``held`` ready ("b" or "r") at 0 for at least one sample with its valid
        at 1, with no unknown sample; for a write call with a drawn ``order``,
        whether the first AWVALID and WVALID samples show that order at least
        ``depth`` samples apart. Returns the verdict and the observed order."""
        s = self.shape
        got_out = s.w_out if held == "b" else s.r_out
        got_held = s.b_held if held == "b" else s.r_held
        ok = s.unknown == 0 and got_out >= out and got_held >= 1
        seen = s.write_order()
        if order is not None:
            want_gap = 0 if order == "same" else depth
            ok = ok and seen is not None and seen[0] == order and seen[1] >= want_gap
        return ok, seen

    def _driver(self):
        """(VIP master sequence, VIP driver) behind the m_axi agent."""
        master = getattr(getattr(self.test.env.ext_axi_agent, "driver", None), "axi", None)
        drv = getattr(master, "driver", None)
        if master is None or drv is None or not hasattr(drv, "set_timing"):
            raise RuntimeError(
                "no VIP master with set_timing() behind env.ext_axi_agent.driver.axi.driver; "
                "a profiled mailbox access would run unprofiled"
            )
        return master, drv

    async def write(self, offset: int, data: int, profile: AxiTimingProfile) -> int:
        """One profiled 32-bit write; returns the response code."""
        _seq, drv = self._driver()
        drv.set_timing(profile)
        mon = _MaxiShapeMonitor()
        mon.start()
        try:
            acc = SepAxiAccessSeq(
                "km_mbox_bp_wr",
                op=SepAxiOp.WRITE,
                addr=self.base + offset,
                wdata=data & 0xFFFF_FFFF,
                size=2,
            )
            await self.test.start_ext_seq(acc)
        finally:
            drv.set_timing(AxiTimingProfile())
            self.shape = mon.stop()
        return acc.resp_code

    async def read(self, offset: int, profile: AxiTimingProfile) -> tuple[int, int]:
        """One profiled 32-bit read; returns (response code, data)."""
        _seq, drv = self._driver()
        drv.set_timing(profile)
        mon = _MaxiShapeMonitor()
        mon.start()
        try:
            acc = SepAxiAccessSeq(
                "km_mbox_bp_rd", op=SepAxiOp.READ, addr=self.base + offset, size=2
            )
            await self.test.start_ext_seq(acc)
        finally:
            drv.set_timing(AxiTimingProfile())
            self.shape = mon.stop()
        return acc.resp_code, acc.rdata & 0xFFFF_FFFF

    async def concurrent(
        self, accesses: list[MboxAccess], profile: AxiTimingProfile, *, axi_id: int = 0
    ) -> list[MboxResult]:
        """Issue ``accesses`` from one cycle on ``axi_id``; results in issue order."""
        master, drv = self._driver()
        timeout_ns = int(BP_TIMEOUT_CYCLES * self.test.cfg.sys_clk_period_ns)
        kw = dict(
            size=2, id=axi_id, check_response=False, timeout_ns=timeout_ns, allow_timeout=True
        )
        drv.set_timing(profile)
        mon = _MaxiShapeMonitor()
        mon.start()
        try:
            calls = []
            for a in accesses:
                addr = self.base + a.offset
                if a.data is None:
                    calls.append(master.read_bytes_result(addr, 4, **kw))
                else:
                    payload = (a.data & 0xFFFF_FFFF).to_bytes(4, "little")
                    calls.append(master.write_bytes_result(addr, payload, **kw))
            tasks = [cocotb.start_soon(c) for c in calls]
            raw = [await t for t in tasks]
        finally:
            drv.set_timing(AxiTimingProfile())
            self.shape = mon.stop()
        out = []
        for a, r in zip(accesses, raw, strict=True):
            data = 0
            if a.data is None and not r.timed_out:
                data = int.from_bytes(bytes(r.data_bytes[:4]), "little")
            out.append(MboxResult(int(r.resp), data, bool(r.timed_out)))
        return out

    async def ungraded(self, offset: int, nbytes: int, data: int | None = None) -> tuple[int, int]:
        """One access of ``nbytes`` at byte ``offset`` whose response the caller grades or logs.

        The scoreboard does not grade the response. A 3-byte access is one
        4-byte beat with three byte strobes. Returns (resp, data); data is 0
        for a write.
        """
        size = {1: 0, 2: 1, 3: 2, 4: 2}[nbytes]
        mask = (1 << (8 * nbytes)) - 1
        if data is None:
            acc = SepAxiAccessSeq(
                "km_mbox_ungraded_rd",
                op=SepAxiOp.READ,
                addr=self.base + offset,
                length=nbytes,
                size=size,
                allow_ungraded_read_resp=True,
            )
        else:
            acc = SepAxiAccessSeq(
                "km_mbox_ungraded_wr",
                op=SepAxiOp.WRITE,
                addr=self.base + offset,
                wdata=data & mask,
                length=nbytes,
                size=size,
                allow_unverified_write_resp=True,
            )
        await self.test.start_seq(acc)
        if data is not None:
            return acc.resp_code, 0
        return acc.resp_code, acc.rdata & mask
