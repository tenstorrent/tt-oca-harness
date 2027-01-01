# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Pin-level I3C targets for the I3C buses of the single-instance SMC bench.

``tb/tb_top.sv`` resolves the I3C0 pads as a wired-AND of the controller's pull
and ``tb_i3c0_{scl,sda}_ext_low``. This model owns ``tb_i3c0_sda_ext_low`` and
puts any number of logical I3C SDR targets on that bus. It never touches SCL.

Each target has a 48-bit Provisional ID, a BCR and a DCR, and starts without a
dynamic address. The model implements what a target needs for dynamic address
assignment and a private write, from the MIPI I3C Basic specification:

* every target acknowledges the broadcast header ``7'h7E`` with RnW = 0 and
  takes the next byte as a broadcast CCC; ENTDAA (0x07) puts every target
  without a dynamic address into the assignment procedure until STOP;
* a target in the procedure acknowledges ``7'h7E`` with RnW = 1 and then sends
  its 48-bit PID, BCR and DCR, most significant bit first, open drain; a target
  that releases SDA for a 1 and reads 0 has lost the arbitration and stays
  silent for the rest of the round;
* the winner takes the next eight bits as its 7-bit dynamic address and an odd
  parity bit, and acknowledges only a correct parity;
* a target with a dynamic address acknowledges that address with RnW = 0 and
  stores the data bytes that follow (each has a ninth bit, the odd parity T
  bit, which the model checks and records).

`SmcI3cPadTargetModel` puts the same targets on the bus of one of I3C1 to I3C5.
The bench resolves only the I3C0 pads, so for those instances it pulls the SDA
pad through ``tb_gpio_ext_drive_en`` / ``tb_gpio_ext_drive_value``: the pad is
driven to 0 while a target pulls and is not driven otherwise, which leaves it to
the controller and the pad pull-up.

The bus is sampled once per ``clk_periph_i`` cycle. The model changes its pull
only on a sample that sees SCL fall, so it cannot create a START or STOP.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import cocotb
from cocotb.triggers import RisingEdge

BROADCAST_ADDR = 0x7E
CCC_ENTDAA = 0x07
#: SDA falls with SCL held low that make up the HDR Exit Pattern of the MIPI I3C
#: Basic specification; the STOP follows them.
HDR_EXIT_SDA_FALLS = 4
DAA_ID_BITS = 64


def odd_parity(value: int) -> int:
    """The bit that makes the count of ones in ``value`` plus this bit odd."""
    return 1 - (bin(value).count("1") & 1)


@dataclass
class I3cTarget:
    """One logical target: identity, assigned address and what it received."""

    name: str
    pid: int
    bcr: int
    dcr: int
    dynamic_addr: int | None = None
    #: One list of data bytes per private write this target acknowledged.
    writes: list[list[int]] = field(default_factory=list)
    #: Data bytes whose T bit was not the odd parity of the byte.
    parity_errors: int = 0
    #: Dynamic addresses this target refused because their parity bit was wrong.
    refused_addresses: int = 0

    @property
    def daa_id(self) -> int:
        """The 64 bits sent during assignment: PID, then BCR, then DCR."""
        return (self.pid << 16) | (self.bcr << 8) | self.dcr


@dataclass
class Header:
    """One address header seen after a START or repeated START."""

    addr: int
    rnw: int
    acked_by: tuple[str, ...]


class SmcI3cTargetModel:
    """Drive ``tb_i3c0_sda_ext_low`` for a set of I3C targets on the I3C0 bus."""

    def __init__(self, targets: list[I3cTarget]) -> None:
        self.targets = targets
        self.headers: list[Header] = []
        self.cccs: list[int] = []
        #: Per assignment round that reached the address: (winner, address, parity accepted).
        self.daa_rounds: list[tuple[str, int, bool]] = []
        self.starts = 0
        self.stops = 0
        #: Per HDR Exit Pattern: (headers, STOPs) seen when its last SDA fall came.
        self.hdr_exits: list[tuple[int, int]] = []
        self._sda_falls_scl_low = 0
        #: Samples of an SCL rise inside the 64 ID bits on which the controller pulled SDA low.
        self.controller_low_in_id = 0
        self._stop = False
        self._task = None
        self._reset_frame()
        self._daa_mode = False

    # -- the bus this model sits on ----------------------------------------
    def _sample(self, dut) -> tuple[int, int, int]:
        """(SCL, SDA, controller pulls SDA low) of this sample."""
        return (
            self._level(dut.tb_i3c0_scl),
            self._level(dut.tb_i3c0_sda),
            self._level(dut.tb_i3c0_sda_dut_low),
        )

    def _drive(self, dut, pull: bool) -> None:
        dut.tb_i3c0_sda_ext_low.value = int(pull)

    # -- lifecycle ---------------------------------------------------------
    def start(self) -> None:
        self._drive(cocotb.top, False)
        self._stop = False
        self._task = cocotb.start_soon(self._run())

    async def stop(self) -> None:
        self._stop = True
        await self._task
        self._drive(cocotb.top, False)

    # -- frame state -------------------------------------------------------
    def _reset_frame(self) -> None:
        self._phase = "idle"
        self._shift = 0
        self._bits = 0
        self._pull = False
        self._header: tuple[int, int] | None = None
        self._ackers: list[I3cTarget] = []
        self._contenders: list[I3cTarget] = []
        self._writer: I3cTarget | None = None
        self._first_bcast_byte = True
        self._addr_ok = False

    @staticmethod
    def _level(handle) -> int:
        value = handle.value
        assert value.is_resolvable, f"{handle._name} is not resolvable: {value}"
        return int(value)

    async def _run(self) -> None:
        dut = cocotb.top
        prev_scl = prev_sda = 1
        while not self._stop:
            await RisingEdge(dut.clk_periph_i)
            scl, sda, controller_low = self._sample(dut)
            if prev_scl and scl and prev_sda and not sda:
                self.starts += 1
                self._reset_frame()
                self._phase = "header"
            elif prev_scl and scl and not prev_sda and sda:
                self.stops += 1
                self._reset_frame()
                self._daa_mode = False
            elif not prev_scl and scl:
                self._on_rise(sda, controller_low)
            elif prev_scl and not scl:
                self._sda_falls_scl_low = 0
                self._on_fall()
                self._drive(dut, self._pull)
            elif not prev_scl and prev_sda and not sda:
                self._sda_falls_scl_low += 1
                if self._sda_falls_scl_low == HDR_EXIT_SDA_FALLS:
                    self.hdr_exits.append((len(self.headers), self.stops))
            prev_scl, prev_sda = scl, sda

    # -- SCL rising: sample ------------------------------------------------
    def _on_rise(self, sda: int, controller_low: int) -> None:
        phase = self._phase
        if phase in ("header", "bcast", "write", "daa_addr"):
            if self._bits < 8:
                self._shift = (self._shift << 1) | sda
            elif phase == "write" and self._writer is not None:
                byte = self._shift & 0xFF
                self._writer.writes[-1].append(byte)
                if sda != odd_parity(byte):
                    self._writer.parity_errors += 1
            self._bits += 1
        elif phase == "daa_id":
            self.controller_low_in_id += controller_low
            bit_index = DAA_ID_BITS - 1 - self._bits
            self._contenders = [
                t for t in self._contenders if not ((t.daa_id >> bit_index) & 1 and not sda)
            ]
            self._bits += 1

    # -- SCL falling: decide the next pull ----------------------------------
    def _on_fall(self) -> None:
        phase = self._phase
        if phase == "header":
            if self._bits == 8:
                addr, rnw = (self._shift >> 1) & 0x7F, self._shift & 1
                self._header = (addr, rnw)
                self._ackers = self._header_ackers(addr, rnw)
                self.headers.append(Header(addr, rnw, tuple(t.name for t in self._ackers)))
                self._pull = bool(self._ackers)
            elif self._bits == 9:
                self._after_header()
        elif phase in ("bcast", "write"):
            if self._bits == 9:
                if phase == "bcast" and self._first_bcast_byte:
                    ccc = self._shift & 0xFF
                    self.cccs.append(ccc)
                    self._first_bcast_byte = False
                    if ccc == CCC_ENTDAA:
                        self._daa_mode = True
                self._shift = 0
                self._bits = 0
        elif phase == "daa_id":
            if self._bits < DAA_ID_BITS:
                self._drive_id_bit()
            else:
                self._pull = False
                self._phase = "daa_addr"
                self._shift = 0
                self._bits = 0
        elif phase == "daa_addr":
            if self._bits == 8:
                self._take_address()
            elif self._bits == 9:
                self._pull = False
                self._phase = "ignore"

    def _header_ackers(self, addr: int, rnw: int) -> list[I3cTarget]:
        if addr == BROADCAST_ADDR and not rnw:
            return list(self.targets)
        if addr == BROADCAST_ADDR and rnw:
            if not self._daa_mode:
                return []
            return [t for t in self.targets if t.dynamic_addr is None]
        if not rnw:
            return [t for t in self.targets if t.dynamic_addr == addr]
        return []

    def _after_header(self) -> None:
        addr, rnw = self._header
        self._pull = False
        self._shift = 0
        self._bits = 0
        if not self._ackers:
            self._phase = "ignore"
        elif addr == BROADCAST_ADDR and not rnw:
            self._phase = "bcast"
            self._first_bcast_byte = True
        elif addr == BROADCAST_ADDR:
            self._phase = "daa_id"
            self._contenders = list(self._ackers)
            self._drive_id_bit()
        else:
            self._phase = "write"
            self._writer = self._ackers[0]
            self._writer.writes.append([])

    def _drive_id_bit(self) -> None:
        bit_index = DAA_ID_BITS - 1 - self._bits
        self._pull = any(not ((t.daa_id >> bit_index) & 1) for t in self._contenders)

    def _take_address(self) -> None:
        if len(self._contenders) != 1:
            # Two targets with one identity cannot be told apart; nobody answers.
            self._pull = False
            return
        winner = self._contenders[0]
        addr, parity = (self._shift >> 1) & 0x7F, self._shift & 1
        accepted = parity == odd_parity(addr)
        self.daa_rounds.append((winner.name, addr, accepted))
        if accepted:
            winner.dynamic_addr = addr
        else:
            winner.refused_addresses += 1
        self._pull = accepted

    # -- reporting ---------------------------------------------------------
    def trace(self) -> str:
        """The headers seen, as ``addr/R|W:ackers`` in bus order."""
        return " ".join(
            f"{h.addr:02x}/{'R' if h.rnw else 'W'}:{'+'.join(h.acked_by) or 'nack'}"
            for h in self.headers
        )


class OpenDrainPads:
    """The pads several target models pull low, merged into one drive vector.

    ``tb_gpio_ext_drive_en`` is one vector over all pads. Models that wrote their own bit
    with a read-modify-write on the same clock would lose each other's update, so they
    share this image of the vector.
    """

    def __init__(self) -> None:
        self._enable = 0
        self._claimed: set[int] = set()

    def claim(self, pad: int) -> None:
        dut = cocotb.top
        assert pad not in self._claimed, f"pad {pad} already has a target model"
        if not self._claimed:
            self._enable = int(dut.tb_gpio_ext_drive_en.value)
        assert not (self._enable >> pad) & 1, f"pad {pad} is already driven by the bench"
        self._claimed.add(pad)
        value = int(dut.tb_gpio_ext_drive_value.value)
        assert not (value >> pad) & 1, f"pad {pad} would be driven high, not pulled low"

    def pull(self, pad: int, low: bool) -> None:
        enable = (self._enable | (1 << pad)) if low else (self._enable & ~(1 << pad))
        if enable != self._enable:
            self._enable = enable
            cocotb.top.tb_gpio_ext_drive_en.value = enable


class SmcI3cPadTargetModel(SmcI3cTargetModel):
    """A set of I3C targets on the bus of I3C1 to I3C5 (``inst``), pulling its SDA pad."""

    def __init__(
        self, targets: list[I3cTarget], inst: int, sda_pad: int, pads: OpenDrainPads
    ) -> None:
        super().__init__(targets)
        assert inst != 0, "the GPIO pad drive does not reach the I3C0 pads"
        self.inst = inst
        self.sda_pad = sda_pad
        self.pads = pads
        self._driven_low = False
        #: Bench contention guard. The model forms the bus level as the AND of the
        #: controller's and the targets' pulls, which stands for the pad only while
        #: the controller does not drive it high against a target. `pull_samples`
        #: counts the samples with SCL high on which a target pulled the pad low,
        #: `high_against_pull` those on which the controller drove it high.
        self.pull_samples = 0
        self.high_against_pull = 0

    def start(self) -> None:
        self.pads.claim(self.sda_pad)
        super().start()

    @staticmethod
    def _bit(handle, index: int) -> int:
        """One bit of a vector; an X or Z on any other bit is of no concern here."""
        bit = str(handle.value)[-1 - index]
        assert bit in "01", f"{handle._name}[{index}] is not resolvable: {bit}"
        return int(bit)

    def _sample(self, dut) -> tuple[int, int, int]:
        scl_low = self._bit(dut.tb_i3c_scl_dut_low_all, self.inst)
        sda_low = self._bit(dut.tb_i3c_sda_dut_low_all, self.inst)
        if self._driven_low and not scl_low:
            self.pull_samples += 1
            if self._bit(dut.tb_core2pad_en_o, self.sda_pad):
                self.high_against_pull += self._bit(dut.tb_core2pad_o, self.sda_pad)
        return 1 - scl_low, int(not (sda_low or self._driven_low)), sda_low

    def _drive(self, dut, pull: bool) -> None:
        self._driven_low = pull
        self.pads.pull(self.sda_pad, pull)
