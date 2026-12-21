# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Concurrent reads on distinct AXI IDs, and where each response lands.

Every access defaults to ``AxID = 0`` (``SepAxiItem.axi_id``), so the
transaction-ID dimension of the SEP crossbars is exercised only where a test
sets it. That dimension matters: the crossbar prepends the master index
to the incoming ID and the demux keeps one outstanding counter per ID, so the
whole ID field is address-like state on the response path.

What that state can get wrong, and what this sequence is built to catch:

* A response returned under the wrong ID. The master matches responses by ID,
  so a mangled or truncated ID delivers a read's data to a different
  outstanding request.
* An ID field carried only in its low bits. Any access on the top ID still
  completes, but it aliases onto a lower slot, so two "different" IDs share
  one counter.

Both need SEVERAL reads outstanding at once, each on its own ID and each from
a location holding a DIFFERENT value: with one access in flight there is only
one response to deliver and any routing would look correct. The per-ID value
is what turns a routing defect into a data mismatch.

The concurrency comes from calling the VIP master sequence directly, the way
``sep_axi_concurrent_rw_seq`` does. The SEP AXI sequencer awaits each item to
completion, so nothing overlaps through it.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge
from cocotb.utils import get_sim_time
from sep_reg_meta import RegBlock, sym

from seq_lib.sep_axi_reg_driver import SepAxiRegDriver

# SCRATCH_COLD is eight independent R/W registers in one block, which is one
# location per ID on a 3-bit port with no aliasing between them. Each address
# comes from its own generated symbol: the registers are 64-bit and sit on an
# 8-byte stride, so a base-plus-4*index walk addresses the upper half of every
# other one and reads zero there.
SCRATCH_ADDRS = tuple(sym(f"SEP_SCRATCH_WRAP_SCRATCH_COLD_SCRATCH_{i}__REG_ADDR") for i in range(8))
SCRATCH_WORDS = len(SCRATCH_ADDRS)

RESP_OKAY = 0


def _bit(sig) -> bool:
    """One signal bit, with X/Z read as 0 (no handshake)."""
    try:
        return bool(int(sig.value))
    except ValueError:
        return False


def _hs(valid, ready) -> bool:
    """A handshake completed on this edge."""
    return _bit(valid) and _bit(ready)


class _UnknownBit(Exception):
    """A handshake bit read by the outstanding-depth count was X or Z."""


def _known_bit(sig) -> bool:
    """One signal bit; X or Z raises ``_UnknownBit`` naming the signal."""
    val = sig.value
    if not val.is_resolvable:
        raise _UnknownBit(f"{sig._name}={val}")
    return bool(int(val))


# The TB drives the LSU master position of the SEP local crossbar, whose AXI ID
# is 3 bits wide: the LSU master is AXI4 with 3-bit IDs (sep-cpu.svg description,
# figure at hw/sys/sep/doc/cpu.adoc:39) and the local crossbar initiator IDs are
# 3 bits (sep-local-fabric.svg description, hw/sys/sep/doc/fabric.adoc:159). So 0..7
# is the whole field and 7 is the top of it.
ID_WIDTH = 3
ID_MAX = (1 << ID_WIDTH) - 1

_READ_TIMEOUT_NS = 20_000

# WKUP_THOLD_LO is a read/write register of the watchdog timer, which counts on
# the dedicated watchdog clock clk_wdt_i (hw/sys/sep/doc/watchdog.adoc). A read
# of it issued right after a write of it may wait on that clock, so
# the bound is in clk_wdt_i periods (5 us each in the default environment).
_WDT = RegBlock("WDT_TIMER")
SLOW_ADDR = _WDT.addr("WKUP_THOLD_LO")
SLOW_MASK = _WDT.mask32("WKUP_THOLD_LO")
_SLOW_TIMEOUT_NS = 200_000


def _selftest() -> None:
    # Pinned against the generated header so a register-layout change fails at
    # import rather than as reads of an unwritable upper half mid-simulation.
    assert SCRATCH_WORDS == 8
    assert SCRATCH_ADDRS[0] == 0x1080_2000
    strides = {b - a for a, b in zip(SCRATCH_ADDRS, SCRATCH_ADDRS[1:])}
    assert strides == {8}, f"SCRATCH_COLD stride is not 8 bytes: {strides}"


_selftest()


class SepAxiIdRouting(SepAxiRegDriver):
    """Primes one scratch word per ID, then reads them all at once."""

    _DRIVER_TAG = "AXI-ID"

    # Deepest AR-accepted-minus-R-returned depth concurrent_reads() observed.
    # Zero until it has run, so a caller grading it cannot read a stale pass.
    max_outstanding = 0
    # The same depth over the two reads of slow_then_fast(). Zero until it has run.
    slow_max_outstanding = 0
    # The X/Z handshake bit that stopped the last depth count; empty if none.
    unknown_bus = ""

    @staticmethod
    def addr_for(idx: int) -> int:
        return SCRATCH_ADDRS[idx]

    @staticmethod
    def value_for(idx: int) -> int:
        """A value that names its own word, so a response that arrives under
        the wrong ID carries a value that identifies where it came from."""
        return 0xA5_00_0000 | ((idx + 1) << 8) | (idx + 1)

    def _master(self):
        """The VIP master sequence, bypassing the one-item-at-a-time sequencer.

        Raises rather than returning None: without it nothing overlaps, and a
        walk of sequential single accesses would report ID routing it never
        put under stress.
        """
        seq = getattr(getattr(self.test.env.axi_agent, "driver", None), "axi", None)
        if seq is None or not hasattr(seq, "read_bytes_result"):
            raise RuntimeError(
                "no VIP master sequence behind env.axi_agent.driver.axi; the "
                "ID walk cannot hold several reads outstanding and would "
                "report routing it never exercised"
            )
        return seq

    async def prime(self) -> list[str]:
        """Write the per-word values and read each back. Returns mismatches.

        The readback is not redundant with the concurrent leg: it establishes
        that the eight words are independent storage holding eight distinct
        values. Without it a block that aliased every word onto one register
        would make the routing compare pass for the one ID whose value
        happened to be last written.
        """
        bad: list[str] = []
        for idx in range(SCRATCH_WORDS):
            await self._wr(self.addr_for(idx), self.value_for(idx))
        for idx in range(SCRATCH_WORDS):
            got = await self._rd(self.addr_for(idx))
            if got != self.value_for(idx):
                bad.append(
                    f"word{idx} @0x{self.addr_for(idx):08x} read 0x{got:08x}, "
                    f"wrote 0x{self.value_for(idx):08x}"
                )
        return bad

    async def concurrent_reads(self, ids: list[int]) -> list[tuple[int, int, int, int]]:
        """Hold one read per ID outstanding at once.

        ``ids[k]`` reads word ``k``, so the ID and the expected value are
        independent of each other and a response delivered under the wrong ID
        carries a value that names the word it really came from. Returns
        (axi_id, word index, resp, data); resp is -1 when nothing returned.
        """
        master = self._master()
        # The overlap is the contract, not a side effect: an ID field carried
        # in too few bits still answers every access, and only a response that
        # is in flight beside its aliasing partner can expose the truncation.
        # The LSU demux bounds outstanding transactions, so the depth this bus
        # actually reaches is measured rather than assumed.
        watch = cocotb.start_soon(self._watch_outstanding("max_outstanding"))
        tasks = [
            cocotb.start_soon(
                master.read_bytes_result(
                    self.addr_for(idx),
                    4,
                    size=2,
                    id=axi_id,
                    check_response=False,
                    timeout_ns=_READ_TIMEOUT_NS,
                    allow_timeout=True,
                )
            )
            for idx, axi_id in enumerate(ids)
        ]
        out: list[tuple[int, int, int, int]] = []
        for idx, (axi_id, task) in enumerate(zip(ids, tasks)):
            res = await task
            if res.timed_out:
                out.append((axi_id, idx, -1, 0))
                continue
            data = int.from_bytes(res.data_bytes, "little") if res.data_bytes else res.data
            out.append((axi_id, idx, res.resp, data))
        watch.kill()
        self._require_known("CHK-ID-OVERLAP")
        return out

    async def slow_then_fast(
        self, value: int, slow_id: int, fast_id: int, fast_idx: int
    ) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
        """Write ``value`` to WKUP_THOLD_LO, then read it on ``slow_id`` and a
        scratch word on ``fast_id`` with both reads outstanding together.

        The write completes before the reads issue, so the slow read returns the
        written value. The scratch read is issued after the slow read, on its
        own ID; AXI4 (IHI 0022, Transaction Identifiers) puts no order on the responses of
        different IDs, so it may return first. Returns (resp, data, AXI ID) for
        the write, the slow read and the scratch read; resp is -1 when nothing
        returned. The deepest number of these reads outstanding together is left
        in ``slow_max_outstanding`` for the caller to grade.
        """
        master = self._master()
        wr = await master.write_bytes_result(
            SLOW_ADDR,
            value.to_bytes(4, "little"),
            size=2,
            id=slow_id,
            check_response=False,
            timeout_ns=_SLOW_TIMEOUT_NS,
            allow_timeout=True,
        )
        watch = cocotb.start_soon(self._watch_outstanding("slow_max_outstanding"))
        slow = cocotb.start_soon(
            master.read_bytes_result(
                SLOW_ADDR,
                4,
                size=2,
                id=slow_id,
                check_response=False,
                timeout_ns=_SLOW_TIMEOUT_NS,
                allow_timeout=True,
            )
        )
        fast = cocotb.start_soon(
            master.read_bytes_result(
                self.addr_for(fast_idx),
                4,
                size=2,
                id=fast_id,
                check_response=False,
                timeout_ns=_SLOW_TIMEOUT_NS,
                allow_timeout=True,
            )
        )
        out = [(-1 if wr.timed_out else wr.resp, 0, slow_id)]
        for axi_id, task in ((slow_id, slow), (fast_id, fast)):
            res = await task
            if res.timed_out:
                out.append((-1, 0, axi_id))
                continue
            data = int.from_bytes(res.data_bytes, "little") if res.data_bytes else res.data
            out.append((res.resp, data, axi_id))
        watch.kill()
        self._require_known("CHK-ID-SLOW-OVERLAP")
        return out[0], out[1], out[2]

    async def _watch_outstanding(self, attr: str) -> None:
        """Track in ``attr`` the deepest AR-accepted-minus-R-returned the bus reaches.

        An X or Z on ARVALID, on ARREADY with ARVALID at 1, on RVALID, on RREADY
        with RVALID at 1, or on RLAST in an R handshake stops the count and
        leaves the signal in ``unknown_bus``; ``_require_known`` fails on it.

        An R-last and an AR on the same edge are one read retiring as the next
        is accepted, not two reads in flight together: the retire applies
        before the accept, and the maximum is taken after both.
        """
        dut = cocotb.top
        setattr(self, attr, 0)
        self.unknown_bus = ""
        live = 0
        try:
            while True:
                await RisingEdge(dut.clk_i)
                accepted = _known_bit(dut.s_axi_arvalid) and _known_bit(dut.s_axi_arready)
                retired = (
                    _known_bit(dut.s_axi_rvalid)
                    and _known_bit(dut.s_axi_rready)
                    and _known_bit(dut.s_axi_rlast)
                )
                live = live - int(retired) + int(accepted)
                setattr(self, attr, max(getattr(self, attr), live))
        except _UnknownBit as exc:
            self.unknown_bus = f"{exc} at {get_sim_time('ns')} ns"

    def _require_known(self, check: str) -> None:
        """Fail ``check`` when the depth count stopped on an X or Z bit."""
        if self.unknown_bus:
            raise AssertionError(
                f"{check} FAIL: unknown handshake bit {self.unknown_bus}; the outstanding "
                "depth cannot be counted"
            )
