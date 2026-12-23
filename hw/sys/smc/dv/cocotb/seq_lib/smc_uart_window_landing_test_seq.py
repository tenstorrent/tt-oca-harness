# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""UART0 register writes swept across the clock a transmit or receive event fires.

Two events of the UART can meet a register write that undoes them, and no other
leaf times a register write to the UART clock:

* **The transmit FIFO emptying.** `architecture.adoc` has a THR write clear the
  transmit-empty interrupt latch and "a subsequent transition back to empty"
  re-arm it, so a THR write can land on the clock of that transition.
* **The receive timeout.** It is raised when the FIFO "holds data and its
  occupancy has not changed for roughly four character times", and "a change of
  `FCR.FIFO_ENABLE` also clears it", so a write clearing that bit can land on
  the clock the timeout is raised.

The register path from SEP_IN to the UART crosses into the UART clock, so its
length in UART clocks depends on the run's clock periods. Each run measures
it first: a write setting `LCR.SET_BREAK` drives the TX pad low one clock
after it takes effect, so the clocks from the write's call to the TX pad
falling give the path's length. Each event is then timed once without the
write, by the clock UART0's interrupt request rises, counted from an anchor the
bench controls or sees:

* With `IER.ETBEI` set, two bytes are queued. The request rises when the second
  moves to the transmitter and leaves the FIFO empty. The anchor is the first
  byte's start bit on the TX pad, and the rise has to fall inside that byte's
  frame.
* With `IER.ERBFI` set and the receive trigger at four characters, one byte is
  driven on the RX pad. Only the timeout can raise the request, and IIR has to
  report its ID. The anchor is the start bit, and the rise has to come one
  character and roughly four more after it.

The write is called that many clocks after the same anchor, less the path's
length, and swept over four clocks either side. The request shows on which side
of the event each write landed: a write ahead of the event suppresses the rise,
one behind it does not. The earliest point has to show no rise and the latest
one a rise, so the sweep, in steps of one clock, crosses the event.

Every sweep point still has to behave as the registers describe: with the TX pad
wired back to the RX pad, all three bytes of each transmit point have to arrive
in order. After each receive point `IIR.FIFOS_ENABLED` has to read off, then on
once the FIFO is enabled again, and a byte received then has to read back intact.
Both reads of IIR also have to show no request pending: changing
`FCR.FIFO_ENABLE` "clears both FIFOs and the single-character holding state" and
the timeout, and `IER.ERBFI` enables no source other than received data and the
timeout.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, Edge, FallingEdge, ReadOnly, RisingEdge

from .smc_addr_map import UART_CG_EN, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_log_engine_utils import (
    FCR_RCVR_TRIGGER_SHIFT,
    IER_ERBFI,
    IIR_FIFOS_ENABLED,
    IIR_ID,
    IIR_ID_SHIFT,
    IIR_PENDING,
)
from .smc_probe_positive_control import IER_ETBEI
from .smc_uart_rbr_error_path_test_seq import (
    CLOCK_GATE_CONTROL,
    FCR_FIFO_ENABLE,
    LCR_DLAB,
    LSR_DR,
    UART_EN,
    WLS_8,
    _uart_reg,
)

UART = 0
#: Divisor 1: one bit is 16 UART clocks.
DIVISOR = 1
BIT_CYCLES = 16
LCR_BREAK = 1 << 6
FCR_RESETS = 0x6
#: 8N1: start bit, eight data bits, stop bit.
CHAR_BITS = 10
#: Clocks from the first byte's start bit on the TX pad within which the second
#: byte moves to the transmitter: the first byte's frame, and one bit for the
#: free-running baud tick.
EMPTY_WINDOW = (BIT_CYCLES + 1, (CHAR_BITS + 1) * BIT_CYCLES)
#: Clocks from a bench-driven start bit to the receive timeout: the character
#: and "roughly four character times" (architecture.adoc), give or take the 2.5
#: bits `smc_uart_core_mode_select_test_seq` allows.
TIMEOUT_NOMINAL = 5 * CHAR_BITS * BIT_CYCLES
TIMEOUT_WINDOW = (TIMEOUT_NOMINAL - 40, TIMEOUT_NOMINAL + 40)
#: FCR.RCVR_TRIGGER "0x1 - 4 characters": one byte is below it.
TRIGGER_4_CHARS = 0x1 << FCR_RCVR_TRIGGER_SHIFT
IIR_ID_TIMEOUT = 0x6
OFFSETS = tuple(range(-4, 5))
#: A rise this many clocks from the timed one still counts as the event's.
RISE_SLACK = 3
TX_BYTES = (0x11, 0x22, 0x33)
RX_BYTE = 0x3C
CHECK_BYTE = 0xA6
POLL_LIMIT = 400


class smc_uart_window_landing_test_seq(SmcCsrSeq):
    """Sweep a THR write across TX-empty and an FCR write across the RX timeout."""

    def __init__(self, name: str = "smc_uart_window_landing_test_seq") -> None:
        super().__init__(name)
        self.r = {
            "ctrl": smc_indexed_addr(
                "SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP_UART_LOG_ENGINE_CTRL_CTRL_BASE_ADDR",
                UART,
            ),
            **{k: _uart_reg(k.upper(), UART) for k in ("rbr", "ier", "iir", "lcr", "mcr", "lsr")},
        }
        self.cable_on = False
        self.path = -1
        self.empty_at = -1
        self.timeout_at = -1

    async def _cable(self) -> None:
        dut = cocotb.top
        while True:
            await Edge(dut.tb_uart0_tx_from_dut)
            if self.cable_on:
                dut.tb_uart0_rx_ext_drive.value = int(dut.tb_uart0_tx_from_dut.value)

    async def _setup(self, tag: str, *, ier: int = 0, trigger: int = 0) -> None:
        r = self.r
        await self.csr_write(f"{tag}_EN", r["ctrl"], UART_EN)
        await self.csr_write(f"{tag}_MCR", r["mcr"], 0)
        await self.csr_write(f"{tag}_LCR_DLAB", r["lcr"], WLS_8 | LCR_DLAB)
        await self.csr_write(f"{tag}_DLL", r["rbr"], DIVISOR)
        await self.csr_write(f"{tag}_DLH", r["ier"], 0)
        await self.csr_write(f"{tag}_LCR", r["lcr"], WLS_8)
        await self.csr_write(f"{tag}_FCR", r["iir"], FCR_FIFO_ENABLE | FCR_RESETS | trigger)
        await self.csr_write(f"{tag}_IER", r["ier"], ier)

    async def _edges(self, count: int) -> None:
        for _ in range(count):
            await RisingEdge(cocotb.top.clk_periph_i)

    async def _trace_irq(self, trace: list[int]) -> None:
        """Append UART0's interrupt request at every clock after the caller's edge."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_periph_i)
            await ReadOnly()
            raw = dut.tb_uart_irq_raw.value
            assert raw.is_resolvable, f"tb_uart_irq_raw is {raw}"
            trace.append((int(raw) >> UART) & 1)

    @staticmethod
    def _rises(trace: list[int]) -> list[int]:
        """Clocks after the anchor at which the request rose."""
        return [n for n in range(2, len(trace) + 1) if trace[n - 1] and not trace[n - 2]]

    def _event_clock(self, tag: str, trace: list[int], window: tuple[int, int]) -> int:
        """The one rise inside `window`, timed without a write near it."""
        rises = [n for n in self._rises(trace) if window[0] <= n <= window[1]]
        assert len(rises) == 1, (
            f"{tag}: UART0's interrupt request rose at clocks {self._rises(trace)} after the "
            f"start bit, one rise in {window[0]}..{window[1]} expected"
        )
        assert 0 < self.path < rises[0] + min(OFFSETS), (
            f"{tag}: the register path measured {self.path} clocks and the event comes "
            f"{rises[0]} clocks after its anchor, too few to place a write ahead of it"
        )
        return rises[0]

    def _rose_at(self, trace: list[int], event: int) -> bool:
        return any(abs(n - event) <= RISE_SLACK for n in self._rises(trace))

    @staticmethod
    def _check_crossed(tag: str, rose: list[bool]) -> str:
        """The first point lands ahead of the event and the last behind it."""
        text = " ".join(f"{o:+d}:{'rise' if r else 'none'}" for o, r in zip(OFFSETS, rose))
        assert not rose[0] and rose[-1], (
            f"{tag}: the interrupt request per offset was {text}; a write ahead of the event "
            f"suppresses the rise and one behind it does not, so the sweep did not cross it"
        )
        return text

    async def _tx_fall(self) -> int:
        """Clocks until the TX pad reads low, counted from the caller's edge."""
        dut = cocotb.top
        edges = 0
        while True:
            await RisingEdge(dut.clk_periph_i)
            edges += 1
            await ReadOnly()
            if not int(dut.tb_uart0_tx_from_dut.value):
                return edges

    async def _measure_path(self) -> int:
        """Clocks from a register write's call to its effect in the UART."""
        await RisingEdge(cocotb.top.clk_periph_i)
        write = cocotb.start_soon(self.csr_write("PATH_BREAK", self.r["lcr"], WLS_8 | LCR_BREAK))
        # SET_BREAK reaches the pad through one output flop.
        path = await self._tx_fall() - 1
        await write
        await self.csr_write("PATH_BREAK_OFF", self.r["lcr"], WLS_8)
        await ClockCycles(cocotb.top.clk_periph_i, 4 * BIT_CYCLES)
        return path

    async def _read_bytes(self, tag: str, count: int) -> list[int]:
        got: list[int] = []
        for _ in range(POLL_LIMIT):
            if len(got) == count:
                break
            lsr = await self.csr_read(f"{tag}_LSR", self.r["lsr"])
            if lsr & LSR_DR:
                got.append(await self.csr_read(f"{tag}_RBR", self.r["rbr"]) & 0xFF)
            else:
                await ClockCycles(cocotb.top.clk_periph_i, BIT_CYCLES)
        return got

    async def _launch_after(self, edges: int, tag: str, addr: int, value: int) -> None:
        await self._edges(edges)
        await self.csr_write(tag, addr, value)

    async def _empty_leg(self, tag: str, offset: int | None) -> bool:
        """Three bytes with the last write at `offset`, or two to time the event."""
        dut = cocotb.top
        await self._setup(tag, ier=IER_ETBEI)
        self.cable_on = True
        await RisingEdge(dut.clk_periph_i)
        first = cocotb.start_soon(self.csr_write(f"{tag}_THR0", self.r["rbr"], TX_BYTES[0]))
        await self._tx_fall()
        trace: list[int] = []
        tracer = cocotb.start_soon(self._trace_irq(trace))
        third = None
        if offset is not None:
            third = cocotb.start_soon(
                self._launch_after(
                    self.empty_at - self.path + offset, f"{tag}_THR2", self.r["rbr"], TX_BYTES[2]
                )
            )
        await first
        await self.csr_write(f"{tag}_THR1", self.r["rbr"], TX_BYTES[1])
        if third is not None:
            await third
        want = list(TX_BYTES if offset is not None else TX_BYTES[:2])
        got = await self._read_bytes(tag, len(want))
        tracer.cancel()
        self.cable_on = False
        assert got == want, (
            f"{tag}: the TX pad wired back to RX delivered {[hex(b) for b in got]}, not "
            f"{[hex(b) for b in want]}; a THR write offset {offset} clocks from the FIFO "
            f"emptying lost or reordered a byte"
        )
        if offset is None:
            self.empty_at = self._event_clock(tag, trace, EMPTY_WINDOW)
            return True
        return self._rose_at(trace, self.empty_at)

    async def _drive_rx_byte(self, value: int) -> None:
        dut = cocotb.top
        for bit in [0] + [(value >> i) & 1 for i in range(8)] + [1]:
            dut.tb_uart0_rx_ext_drive.value = bit
            await ClockCycles(dut.clk_periph_i, BIT_CYCLES, rising=False)

    async def _time_timeout(self, tag: str) -> None:
        """One byte below the trigger and no write: the clock the timeout is raised."""
        dut = cocotb.top
        await self._setup(tag, ier=IER_ERBFI, trigger=TRIGGER_4_CHARS)
        await RisingEdge(dut.clk_periph_i)
        await FallingEdge(dut.clk_periph_i)
        trace: list[int] = []
        tracer = cocotb.start_soon(self._trace_irq(trace))
        await self._drive_rx_byte(RX_BYTE)
        await self._edges(TIMEOUT_WINDOW[1] - CHAR_BITS * BIT_CYCLES + 1)
        tracer.cancel()
        self.timeout_at = self._event_clock(tag, trace, TIMEOUT_WINDOW)
        iir = await self.csr_read(f"{tag}_IIR", self.r["iir"])
        assert not iir & IIR_PENDING and (iir & IIR_ID) >> IIR_ID_SHIFT == IIR_ID_TIMEOUT, (
            f"{tag}: IIR reads 0x{iir:02x} after the request rose, a pending receive timeout "
            f"(ID 0x{IIR_ID_TIMEOUT:x}) expected"
        )
        got = await self._read_bytes(tag, 1)
        assert got == [RX_BYTE], f"{tag}: received {[hex(b) for b in got]}, not 0x{RX_BYTE:02x}"

    async def _fifos_enabled(self, tag: str, want: int) -> None:
        """IIR right after an FCR write that changed FIFO_ENABLE, with only ERBFI set."""
        iir = await self.csr_read(tag, self.r["iir"])
        assert iir & IIR_FIFOS_ENABLED == want, (
            f"{tag}: IIR reads 0x{iir:02x}, FIFOS_ENABLED 0x{want:02x} expected"
        )
        # INTERRUPT_PENDING is active-low.
        assert iir & IIR_PENDING, (
            f"{tag}: IIR reads 0x{iir:02x}, a request pending with ID "
            f"0x{(iir & IIR_ID) >> IIR_ID_SHIFT:x}; the change of FCR.FIFO_ENABLE clears the "
            f"received data and the timeout, so none may be"
        )

    async def _timeout_leg(self, tag: str, offset: int) -> bool:
        dut = cocotb.top
        await self._setup(tag, ier=IER_ERBFI, trigger=TRIGGER_4_CHARS)
        await RisingEdge(dut.clk_periph_i)
        await FallingEdge(dut.clk_periph_i)
        trace: list[int] = []
        tracer = cocotb.start_soon(self._trace_irq(trace))
        writer = cocotb.start_soon(
            self._launch_after(
                self.timeout_at - self.path + offset, f"{tag}_FCR_OFF", self.r["iir"], 0
            )
        )
        await self._drive_rx_byte(RX_BYTE)
        await writer
        await self._fifos_enabled(f"{tag}_IIR_OFF", 0)
        tracer.cancel()
        await self.csr_write(f"{tag}_FCR_ON", self.r["iir"], FCR_FIFO_ENABLE | FCR_RESETS)
        await self._fifos_enabled(f"{tag}_IIR_ON", IIR_FIFOS_ENABLED)
        await ClockCycles(dut.clk_periph_i, BIT_CYCLES)
        await RisingEdge(dut.clk_periph_i)
        await FallingEdge(dut.clk_periph_i)
        await self._drive_rx_byte(CHECK_BYTE)
        got = await self._read_bytes(f"{tag}_CHECK", 1)
        assert got == [CHECK_BYTE], (
            f"{tag}: with the FIFO enabled again after an FCR write offset {offset} clocks "
            f"from the receive timeout, a received 0x{CHECK_BYTE:02x} read back as "
            f"{[hex(b) for b in got]}"
        )
        return self._rose_at(trace, self.timeout_at)

    async def body(self) -> None:
        dut = cocotb.top
        dut.tb_uart0_rx_ext_drive.value = 1
        cg = await self.csr_read("CG", CLOCK_GATE_CONTROL)
        await self.csr_write("CG_UNGATE", CLOCK_GATE_CONTROL, cg & ~UART_CG_EN)
        await self._setup("SETUP")
        cocotb.start_soon(self._cable())
        self.path = await self._measure_path()
        await self._empty_leg("EMPTY_TIMED", None)
        rose = [await self._empty_leg(f"EMPTY{n}", offset) for n, offset in enumerate(OFFSETS)]
        crossed = self._check_crossed("EMPTY", rose)
        cocotb.log.info(
            "CHK-UART-THR-ON-EMPTY: the register path measured %d clocks and the transmit-empty "
            "request rose %d clocks after the first start bit; a THR write swept across that "
            "clock left the request (%s), and every point delivered its three bytes in order "
            "over the TX-to-RX wire",
            self.path,
            self.empty_at,
            crossed,
        )
        await self._time_timeout("RXTO_TIMED")
        rose = [await self._timeout_leg(f"RXTO{n}", offset) for n, offset in enumerate(OFFSETS)]
        crossed = self._check_crossed("RXTO", rose)
        await self.csr_write("FCR_RESTORE", self.r["iir"], 0)
        await self.csr_write("CG_RESTORE", CLOCK_GATE_CONTROL, cg)
        cocotb.log.info(
            "CHK-UART-FCR-ON-TIMEOUT: the receive timeout request rose %d clocks after the "
            "start bit with its ID in IIR; an FCR write clearing FIFO_ENABLE swept across that "
            "clock left the request (%s), IIR.FIFOS_ENABLED read off after it and on once "
            "enabled again, both times with no request pending, and a byte received then read back intact at every point",
            self.timeout_at,
            crossed,
        )
