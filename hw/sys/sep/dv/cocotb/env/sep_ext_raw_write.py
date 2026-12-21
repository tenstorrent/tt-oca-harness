# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""One single-beat AXI write with a caller-given raw WDATA and WSTRB.

The VIP master builds each W beat from the strobed bytes only, so a lane whose
WSTRB bit is 0 always carries 0, and its driver refuses a partial explicit
strobe. An AXI master may put any value on a lane whose strobe is 0 (IHI 0022,
A3.4.3: such a lane must not update the destination). ``SepExtRawWrite`` drives
that case on one agent's AXI master.

It uses cocotbext-axi channel internals. ``write`` mirrors
``AxiMasterWrite.write`` (``in_flight_operations`` and ``_idle``) and one beat of
``_process_write`` (``active_id``, AW then W with WLAST=1, the response command
on ``tag_context_manager``), so the backend's own B path consumes the response
and the pins show a normal beat. Call it only while that master is idle: it
asserts that no write is queued, being issued or waiting for its response,
before the write and again after the B response, and that the outstanding
count of the write ID is back to its value at entry. A write queued on the
same master during the raw beat therefore fails the call.
Re-check it against the backend whenever the pinned ``cocotbext-axi`` version
changes.

The pins of ``prefix`` are sampled for the AW and W handshakes, so the caller
can show that the raw strobe and the unstrobed data reached the bus.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
from cocotb.triggers import Event, RisingEdge, SimTimeoutError, with_timeout
from cocotbext.axi.axi_master import AxiWriteRespCmd
from cocotbext.axi.constants import AxiBurstType, AxiLockType, AxiProt


@dataclass
class SepRawWriteResult:
    """BRESP of the write and the AW / W handshakes seen on the pins."""

    resp: int
    aw: list[tuple[int, int]] = field(default_factory=list)  # (AWADDR, AWSIZE)
    w: list[tuple[int, int, int]] = field(default_factory=list)  # (WSTRB, WDATA, WLAST)


def _known(sig) -> int | None:
    v = sig.value
    return int(v) if v.is_resolvable else None


class SepExtRawWrite:
    """Raw single-beat writes on ``agent``'s AXI master (pins ``<prefix>_*``)."""

    def __init__(self, agent, dut, clk, prefix: str, *, timeout_ns: int) -> None:
        self._wif = agent.driver.axi.driver.backend.write_if
        self._dut = dut
        self._clk = clk
        self._prefix = prefix
        self._timeout_ns = timeout_ns

    def _sig(self, name: str):
        return getattr(self._dut, f"{self._prefix}_{name}")

    def _assert_idle(self, when: str = "before the raw write") -> None:
        wif = self._wif
        busy = (
            not wif.write_command_queue.empty(),
            wif.current_write_command is not None,
            wif.in_flight_operations != 0,
        )
        assert not any(busy), (
            f"{self._prefix} raw write: the master has a write in flight {when} "
            f"(queued, issuing, awaiting B) = {busy}"
        )

    async def _watch(self, res: SepRawWriteResult) -> None:
        aw_v, aw_r = self._sig("awvalid"), self._sig("awready")
        w_v, w_r = self._sig("wvalid"), self._sig("wready")
        while True:
            await RisingEdge(self._clk)
            if _known(aw_v) == 1 and _known(aw_r) == 1:
                res.aw.append((_known(self._sig("awaddr")), _known(self._sig("awsize"))))
            if _known(w_v) == 1 and _known(w_r) == 1:
                res.w.append(
                    (
                        _known(self._sig("wstrb")),
                        _known(self._sig("wdata")),
                        _known(self._sig("wlast")),
                    )
                )

    async def write(
        self, addr: int, wdata: int, wstrb: int, *, size: int = 2, awid: int = 0
    ) -> SepRawWriteResult:
        """Issue one INCR beat of AxSIZE ``size`` at ``addr`` with ``wdata`` and
        ``wstrb`` as given for the whole bus width; return BRESP and the pins."""
        wif = self._wif
        self._assert_idle()
        lanes = wif.byte_lanes
        nbytes = 1 << size
        assert nbytes <= lanes and addr % nbytes == 0, (
            f"raw write: AxSIZE {size} at 0x{addr:x} is not one aligned beat of a {lanes}-byte bus"
        )
        window = ((1 << nbytes) - 1) << (addr % lanes)
        assert wstrb & ~window == 0, (
            f"raw write: WSTRB 0x{wstrb:x} is outside the active lanes 0x{window:x}"
        )
        assert 0 <= awid < wif.id_count and 0 <= wdata < 1 << (8 * lanes)

        id_before = wif.active_id[awid]
        res = SepRawWriteResult(resp=-1)
        watch = cocotb.start_soon(self._watch(res))
        event = Event()
        wif.in_flight_operations += 1
        wif._idle.clear()
        try:
            aw = wif.aw_channel._transaction_obj()
            aw.awid = awid
            aw.awaddr = addr
            aw.awlen = 0
            aw.awsize = size
            aw.awburst = AxiBurstType.INCR
            aw.awlock = AxiLockType.NORMAL
            aw.awcache = 0b0011
            aw.awprot = AxiProt.NONSECURE
            aw.awqos = 0
            aw.awregion = 0
            aw.awuser = 0
            wif.active_id[awid] += 1
            await wif.aw_channel.send(aw)

            w = wif.w_channel._transaction_obj()
            w.wdata = wdata
            w.wstrb = wstrb
            w.wlast = 1
            w.wuser = 0
            await wif.w_channel.send(w)

            wif.tag_context_manager.start_cmd(
                awid, AxiWriteRespCmd(addr, nbytes, size, 1, AxiProt.NONSECURE, [1], event)
            )
            try:
                await with_timeout(event.wait(), self._timeout_ns, "ns")
            except SimTimeoutError as exc:
                raise AssertionError(
                    f"{self._prefix} raw write at 0x{addr:x}: no B response in "
                    f"{self._timeout_ns} ns (AW handshakes {res.aw}, W handshakes {res.w})"
                ) from exc
            await RisingEdge(self._clk)
        finally:
            watch.kill()
        res.resp = int(event.data.resp)
        self._assert_idle("after the B response")
        assert wif.active_id[awid] == id_before, (
            f"{self._prefix} raw write at 0x{addr:x}: {wif.active_id[awid]} writes outstanding "
            f"on ID {awid} after the B response, {id_before} at entry"
        )
        return res
