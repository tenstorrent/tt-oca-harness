# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Channel monitor and response-ready hold for the testbench AXI masters.

Two parts, both on the flat master ports of tb_top (``s_axi_*``, the CPU-LSU
master; ``m_axi_*``, the SMN-inbound external master; ``j_axi_*``, the SEP-OTP
JTAG AXI-Lite master, which :class:`SepAxiChanMon` alone watches):

* :class:`SepAxiChanMon` reads the five channels on every rising edge of
  ``clk_i``, in the read-only phase, and drives nothing. It records each
  handshake (VALID and READY high on one edge) with its clock index, ID and,
  for B and R, the response code and RLAST. It also counts, per response
  channel, the clocks on which VALID is high and READY is low, so a leaf can
  show that a held response was presented and not taken. A VALID or READY
  that resolves to X or Z fails the leaf with ``CHAN-XZ FAIL`` while
  ``xz_fail`` is set. An ID, response code or RLAST that resolves to X or Z
  on a handshake is recorded as :data:`XZ` (never as None), which compares
  unequal to every code, and fails the leaf with ``CHAN-XZ FAIL`` while
  ``xz_fail`` is set; :meth:`SepAxiChanMon.xz_beats` lists such beats for a
  caller that grades them. Verilator is 2-state.
* :class:`SepAxUserMon` records the AxUSER of every AW and AR handshake by
  address, at the same sample point, so a leaf can check that the AxUSER it
  drew reached the bus and grade against the measured value.
* :class:`SepAxiReadyHold` holds BREADY or RREADY of one master low through
  the backend channel ``pause`` that ``ocah_axi_vip`` exposes
  (``OcahAxiMasterDriver.channels``), and releases it. The VIP keeps the
  transaction outstanding while the channel is paused, so the access completes
  with its own response after the release.

The ``wait_*`` methods return in the read-only phase of a clock; a caller
awaits the next edge before it drives a signal. They raise at once when the
monitor is not running.

:meth:`SepAxiChanMon.mark` stores the monitor clock with the beat index.
:meth:`SepAxiChanMon.since`, :meth:`SepAxiChanMon.count` and
:meth:`SepAxiChanMon.xz_beats` raise :class:`ChanMonIdleError` when the
monitor took no sample after the mark (never started, stopped, or no clock
edge), so a zero count is always a sampled result.

A no_cpu leaf that holds the CPU-LSU master must first stop the background
entropy-FIFO drain that shares that master (``sep_base_test.stop_fifo_drain``).

Usage::

    mon = SepAxiChanMon("s_axi").start()
    hold = SepAxiReadyHold(test, "s_axi")
    hold.hold("r")
    m = mon.mark()
    ...issue the read; wait until mon.valid_waiting("r") ...
    assert mon.count(m, "r") == 0
    hold.release("r")
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import cocotb
from cocotb.triggers import ReadOnly, RisingEdge

CHANNELS = ("aw", "w", "ar", "b", "r")
_RESP_CH = ("b", "r")
_CHAN_KEY = {"b": "b_ready_delay", "r": "r_ready_delay"}


class ChanXZError(AssertionError):
    """A handshake signal of the watched master resolved to X or Z."""


class ChanMonIdleError(AssertionError):
    """A count or wait was asked of a monitor that sampled nothing after the mark."""


class ChanMark(int):
    """Beat index from :meth:`SepAxiChanMon.mark`, with the monitor clock at the mark."""

    clk: int

    def __new__(cls, index: int, clk: int) -> "ChanMark":
        obj = super().__new__(cls, index)
        obj.clk = clk
        return obj


class _Xz:
    """The value of a beat field that resolved to X or Z."""

    def __repr__(self) -> str:
        return "X"


XZ = _Xz()


@dataclass(frozen=True)
class ChanBeat:
    """One handshake: clock index, channel, ID, response code and RLAST.

    A field is None where the channel has no such signal (no ID port, ``last``
    on B, ``resp`` on a request channel), and :data:`XZ` where it resolved to X
    or Z.
    """

    clk: int
    ch: str
    axi_id: int | _Xz | None
    resp: int | _Xz | None = None
    last: int | _Xz | None = None

    @property
    def has_xz(self) -> bool:
        return XZ in (self.axi_id, self.resp, self.last)


def _val(sig) -> int | None:
    v = sig.value
    return int(v) if v.is_resolvable else None


def _field(sig) -> int | _Xz:
    v = sig.value
    return int(v) if v.is_resolvable else XZ


class SepAxiChanMon:
    """Per-clock monitor of the AW, W, AR, B and R channels of one master."""

    def __init__(self, prefix: str, dut=None, *, xz_fail: bool = True) -> None:
        if prefix not in ("s_axi", "m_axi", "j_axi"):
            raise ValueError(f"prefix must be 's_axi', 'm_axi' or 'j_axi', got {prefix!r}")
        self.dut: Any = dut if dut is not None else cocotb.top
        self.prefix = prefix
        self.xz_fail = xz_fail
        self.beats: list[ChanBeat] = []
        self.clk = 0
        self.waiting = {ch: 0 for ch in _RESP_CH}
        self._waiting_now = {ch: False for ch in _RESP_CH}
        self._task: Any = None
        self._sig = {
            ch: (
                getattr(self.dut, f"{prefix}_{ch}valid"),
                getattr(self.dut, f"{prefix}_{ch}ready"),
                getattr(self.dut, f"{prefix}_{ch}id", None),
            )
            for ch in CHANNELS
        }
        self._resp = {ch: getattr(self.dut, f"{prefix}_{ch}resp") for ch in _RESP_CH}
        # AXI-Lite (j_axi) has no RLAST; its R beats record last as None.
        self._rlast = None if prefix == "j_axi" else getattr(self.dut, f"{prefix}_rlast")

    def start(self) -> "SepAxiChanMon":
        if self._task is None:
            self._task = cocotb.start_soon(self._run())
        return self

    async def stop(self) -> None:
        if self._task is not None:
            self._task.kill()
            self._task = None

    def mark(self) -> ChanMark:
        """Index of the next recorded handshake, with the current monitor clock."""
        return ChanMark(len(self.beats), self.clk)

    def _require_sampled(self, mark: int) -> None:
        mark_clk = getattr(mark, "clk", 0)
        if self.clk <= mark_clk:
            raise ChanMonIdleError(
                f"CHAN-MON FAIL: {self.prefix} monitor took no sample after the mark "
                f"(running={self._task is not None} clock={self.clk} mark_clock={mark_clk})"
            )

    def _require_running(self) -> None:
        if self._task is None:
            raise ChanMonIdleError(f"CHAN-MON FAIL: {self.prefix} monitor is not running")

    def _since(self, mark: int, ch: str | None) -> list[ChanBeat]:
        return [b for b in self.beats[mark:] if ch is None or b.ch == ch]

    def since(self, mark: int, ch: str | None = None) -> list[ChanBeat]:
        """Handshakes after ``mark``; raises if the monitor sampled nothing since."""
        self._require_sampled(mark)
        return self._since(mark, ch)

    def count(self, mark: int, ch: str) -> int:
        return len(self.since(mark, ch))

    def xz_beats(self, mark: int, ch: str | None = None) -> list[ChanBeat]:
        """Handshakes after ``mark`` with an ID, response code or RLAST at X or Z."""
        return [b for b in self.since(mark, ch) if b.has_xz]

    def waiting_clocks(self, ch: str) -> int:
        """Total clocks so far with VALID high and READY low on ``ch`` (b or r)."""
        return self.waiting[ch]

    def valid_waiting(self, ch: str) -> bool:
        """True on the last sampled clock if ``ch`` VALID is high and READY low."""
        return self._waiting_now[ch]

    async def wait_valid_waiting(self, ch: str, bound: int) -> int:
        """Wait up to ``bound`` clocks for VALID high with READY low on ``ch``.

        Returns the clock index. Raises AssertionError on timeout.
        """
        self._require_running()
        start = self.clk
        while not self._waiting_now[ch]:
            if self.clk - start >= bound:
                raise AssertionError(
                    f"{self.prefix} {ch}: no VALID with READY low within {bound} clocks"
                )
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
        return self.clk

    async def wait_beat(self, mark: int, ch: str, bound: int) -> ChanBeat:
        """Wait up to ``bound`` clocks for a ``ch`` handshake after ``mark``."""
        self._require_running()
        start = self.clk
        while not self._since(mark, ch):
            if self.clk - start >= bound:
                raise AssertionError(f"{self.prefix} {ch}: no handshake within {bound} clocks")
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
        return self._since(mark, ch)[0]

    async def _run(self) -> None:
        clk = self.dut.clk_i
        while True:
            await RisingEdge(clk)
            await ReadOnly()
            self.clk += 1
            for ch in CHANNELS:
                vs, rs, ids = self._sig[ch]
                v, r = _val(vs), _val(rs)
                if v is None or r is None:
                    if self.xz_fail:
                        raise ChanXZError(
                            f"CHAN-XZ FAIL: {self.prefix}_{ch}valid={vs.value} "
                            f"{self.prefix}_{ch}ready={rs.value} at clock {self.clk}"
                        )
                    continue
                if ch in _RESP_CH:
                    w = bool(v and not r)
                    self._waiting_now[ch] = w
                    if w:
                        self.waiting[ch] += 1
                if v and r:
                    axi_id = _field(ids) if ids is not None else None
                    if ch in _RESP_CH:
                        has_last = ch == "r" and self._rlast is not None
                        last = _field(self._rlast) if has_last else None
                        beat = ChanBeat(self.clk, ch, axi_id, _field(self._resp[ch]), last)
                    else:
                        beat = ChanBeat(self.clk, ch, axi_id)
                    self.beats.append(beat)
                    if beat.has_xz and self.xz_fail:
                        raise ChanXZError(
                            f"CHAN-XZ FAIL: {self.prefix} {ch} handshake id={beat.axi_id!r} "
                            f"resp={beat.resp!r} last={beat.last!r} at clock {self.clk}"
                        )


class SepAxUserMon:
    """AxUSER of every AW and AR handshake of one master, by address."""

    def __init__(self, prefix: str = "s_axi", dut=None) -> None:
        self.dut: Any = dut if dut is not None else cocotb.top
        self.seen: dict[int, list[int | None]] = {}
        self._chans = [
            tuple(
                getattr(self.dut, f"{prefix}_{ch}{f}") for f in ("valid", "ready", "addr", "user")
            )
            for ch in ("aw", "ar")
        ]
        self._task: Any = None

    def start(self) -> "SepAxUserMon":
        self._task = cocotb.start_soon(self._run())
        return self

    def stop(self) -> None:
        if self._task is not None:
            self._task.kill()
            self._task = None

    async def _run(self) -> None:
        while True:
            await RisingEdge(self.dut.clk_i)
            await ReadOnly()
            for valid, ready, addr, user in self._chans:
                if _val(valid) and _val(ready):
                    self.seen.setdefault(int(addr.value), []).append(_val(user))

    def first(self, addr: int) -> int | None:
        """The AxUSER of the first handshake at ``addr``, or None."""
        vals = self.seen.get(addr)
        return vals[0] if vals else None

    def check(self, logger, name: str, drawn: dict[int, list[int]], seed: int) -> None:
        """``CTRL-<name>``: every address in ``drawn`` has one handshake per draw,
        with the drawn AxUSER values. Logs the PASS line, or logs and raises
        ``CTRL-MISSING <name>``."""

        def key(v):
            return -1 if v is None else v

        def fmt(vals) -> str:
            return "[" + ",".join("X" if v is None else f"0x{v:03x}" for v in vals) + "]"

        bad = [
            f"0x{a:x}:drawn={fmt(u)},seen={fmt(self.seen.get(a, []))}"
            for a, u in drawn.items()
            if sorted(self.seen.get(a, []), key=key) != sorted(u)
        ]
        seen = {v for a in drawn for v in self.seen.get(a, [])}
        line = (
            f"seed={seed} probe=s_axi requests={sum(len(u) for u in drawn.values())} "
            f"users_seen={fmt(sorted(seen, key=key))}"
        )
        if bad:
            msg = f"CTRL-MISSING {name}: {line} mismatch={bad[:4]}"
            logger.error(msg)
            raise AssertionError(msg)
        logger.info("CTRL-%s PASS: %s", name, line)


class SepAxiReadyHold:
    """Hold BREADY or RREADY of one testbench master low, and release it."""

    def __init__(self, test, prefix: str) -> None:
        if prefix == "s_axi":
            agent = test.env.axi_agent
        elif prefix == "m_axi":
            agent = test.env.ext_axi_agent
        else:
            raise ValueError(f"prefix must be 's_axi' or 'm_axi', got {prefix!r}")
        self.prefix = prefix
        self.log = test.logger
        self._drv = agent.driver.axi.driver
        self.held: set[str] = set()

    def _chan(self, ch: str):
        if ch not in _CHAN_KEY:
            raise ValueError(f"only the response channels b and r can be held, got {ch!r}")
        return self._drv.channels[_CHAN_KEY[ch]]

    def hold(self, ch: str) -> None:
        """Drive ``<prefix>_<ch>ready`` low from the next clock on."""
        chan = self._chan(ch)
        chan.clear_pause_generator()
        chan.pause = True
        self.held.add(ch)
        self.log.info("INFO-AXI-HOLD %s %sready held low", self.prefix, ch)

    def release(self, ch: str) -> None:
        chan = self._chan(ch)
        chan.pause = False
        self.held.discard(ch)
        self.log.info("INFO-AXI-HOLD %s %sready released", self.prefix, ch)

    def release_all(self) -> None:
        for ch in list(self.held):
            self.release(ch)


__all__ = [
    "CHANNELS",
    "XZ",
    "ChanBeat",
    "ChanMark",
    "ChanMonIdleError",
    "ChanXZError",
    "SepAxiChanMon",
    "SepAxUserMon",
    "SepAxiReadyHold",
]
