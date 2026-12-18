# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A transfer on all six I3C controllers at the same time.

The six I3C instances share one wrapper, one clock and one register window
decoder, and each has its own pads. This leaf brings all six up as the active
controller and has every one of them on its bus at once:

* I3C1 to I3C5 each get a one-byte private write to a different address, with
  a slow open-drain clock so that the header lasts thousands of peripheral
  clocks. Nothing answers on those buses, so each ends in an address NACK.
* While those five headers are on the wire, I3C0 runs the complete ENTDAA of
  `smc_i3c_entdaa_multi_target_test_seq.py` against two pin-level targets,
  with the same checks on the response, the DCT and the targets.

`tb_i3c_scl_dut_low_all` and `tb_i3c_sda_dut_low_all` carry every instance's
open-drain pull at the wrapper outputs, in front of the pad ring. From them the
leaf takes, per instance, the span from the first to the last peripheral clock
with SCL pulled low and the first address header the controller put on its own
bus.

The same decode runs a second time on the harness GPIO bus bits of the twelve
I3C pads (`tb_lsio_interface_select`, `tb_core2pad_en_o`, `tb_core2pad_o`), at
the pad numbers `doc/integrator/meta/ocah_gpio_table.csv` gives `I3C[n] SCL`
and `I3C[n] SDA`. `hw/ip/gpio/doc/architecture.adoc`, "SMC Pad Ring": the LSIO
pad map assigns the I3C functions to fixed pads and drives the LSIO plane of
each controller; "Data and Direction Ownership": a hardware LSIO request gives
the pad the LSIO data and direction. A pad pulls low on a sample with its
driver enable 1 and its data 0.

What must hold:

* the six spans have a common part, and the span of I3C0, its whole ENTDAA,
  lies inside the span of each of the other five;
* the assignment on I3C0 is correct in every respect, with the two targets
  given their two addresses;
* all six controllers pull SCL low on the same peripheral clock at least once;
* the only header on each of the I3C1 to I3C5 buses is that instance's own
  address with RnW = 0, each of those five buses carries exactly the ten SCL
  low phases of one unanswered header, and each response is an address NACK
  with that instance's own TID;
* the twelve I3C pads are LSIO selected on every sample; the headers decoded
  from the pad bus bits of I3C1 to I3C5 are each that instance's own header
  with ten SCL low phases; the pad bus bits of I3C0 open with the broadcast
  header 0x7E, RnW = 0, and carry the header list and the SCL low phase count
  the wrapper outputs of I3C0 carry.

The slow clock is a stimulus choice within the 20-bit timing registers; it
makes the overlap independent of how long the CSR writes that queue the six
commands take.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from .smc_i3c_entdaa_multi_target_test_seq import (
    DYNAMIC_ADDRS,
    UNASSIGNED_ENTRY,
    response_fields,
    smc_i3c_entdaa_multi_target_test_seq,
)
from .smc_i3c_irq_route_test_seq import NUM_I3C
from .smc_i3c_private_write_test_seq import ERR_NACK, TIMING, _immediate_write
from .smc_pad_table import pad_index

#: Open-drain SCL high and low time of I3C1 to I3C5, in core clocks.
SLOW_OD_CLOCKS = 1000
SLOW_TIMING = tuple(
    (name, SLOW_OD_CLOCKS if name in ("T_HIGH_OD_REG", "T_LOW_OD_REG") else value)
    for name, value in TIMING
)
assert sum(value == SLOW_OD_CLOCKS for _name, value in SLOW_TIMING) == 2
#: The five NACKed writes: instance i addresses 0x50 + i with TID i + 1.
OTHERS = tuple(range(1, NUM_I3C))
WRITE_ADDR_BASE = 0x50
WRITE_BYTE_BASE = 0xB0
#: SCL low phases of one unanswered address header, from the I3C bus protocol:
#: the START leaves SCL high, each of the nine header bits (seven address bits,
#: RnW and the acknowledge slot) is a high phase preceded by one low phase, and
#: the STOP needs one more low phase after the ninth bit in which SDA is taken
#: low before SCL and then SDA rise. Nine plus one.
HEADER_BITS = 9
HEADER_SCL_LOW_PHASES = HEADER_BITS + 1
#: (SCL pad, SDA pad) of each instance, from the integrator pad table.
I3C_PADS = tuple(
    (pad_index(f"I3C[{inst}] SCL"), pad_index(f"I3C[{inst}] SDA")) for inst in range(NUM_I3C)
)
assert len({pad for pair in I3C_PADS for pad in pair}) == 2 * NUM_I3C, I3C_PADS
#: The I3C broadcast address 0x7E with RnW = 0, the header that opens an ENTDAA frame.
BROADCAST_WRITE_HEADER = 0x7E << 1


def write_addr(inst: int) -> int:
    return WRITE_ADDR_BASE + inst


class I3cPadSpans:
    """Per-instance SCL activity and first address header, from the pad pulls."""

    def __init__(self, instances: int) -> None:
        self.instances = instances
        self.sample = 0
        self.first_low: list[int | None] = [None] * instances
        self.last_low: list[int | None] = [None] * instances
        self.low_phases = [0] * instances
        #: Every address header (address and RnW) after a START or repeated START, in order.
        self.headers: list[list[int]] = [[] for _ in range(instances)]
        self.all_low_samples = 0
        self._prev_scl = [1] * instances
        self._prev_sda = [1] * instances
        self._shift: list[int | None] = [None] * instances
        self._bits = [0] * instances
        self._stop = False
        self._task = None

    def start(self) -> None:
        self._stop = False
        self._task = cocotb.start_soon(self._run())

    async def stop(self) -> None:
        self._stop = True
        await self._task

    def _pulls(self, dut) -> tuple[int, int]:
        """Per-instance SCL and SDA pulls of this sample, bit i for instance i."""
        scl_low_v, sda_low_v = (
            dut.tb_i3c_scl_dut_low_all.value,
            dut.tb_i3c_sda_dut_low_all.value,
        )
        assert scl_low_v.is_resolvable and sda_low_v.is_resolvable, (
            f"I3C pad pulls are not resolvable: SCL {scl_low_v}, SDA {sda_low_v}"
        )
        return int(scl_low_v), int(sda_low_v)

    async def _run(self) -> None:
        dut = cocotb.top
        everyone = (1 << self.instances) - 1
        while not self._stop:
            await RisingEdge(dut.clk_periph_i)
            scl_low, sda_low = self._pulls(dut)
            self.sample += 1
            self.all_low_samples += int(scl_low == everyone)
            for i in range(self.instances):
                scl, sda = 1 - ((scl_low >> i) & 1), 1 - ((sda_low >> i) & 1)
                prev_scl, prev_sda = self._prev_scl[i], self._prev_sda[i]
                if not scl:
                    if self.first_low[i] is None:
                        self.first_low[i] = self.sample
                    self.last_low[i] = self.sample
                    self.low_phases[i] += prev_scl
                if prev_scl and scl and prev_sda and not sda:
                    self._shift[i], self._bits[i] = 0, 0
                elif not prev_scl and scl and self._shift[i] is not None and self._bits[i] < 8:
                    self._shift[i] = (self._shift[i] << 1) | sda
                    self._bits[i] += 1
                    if self._bits[i] == 8:
                        self.headers[i].append(self._shift[i])
                self._prev_scl[i], self._prev_sda[i] = scl, sda

    def common_span(self) -> tuple[int, int]:
        """(start, end) sample of the part every instance's span covers; empty if start > end."""
        assert all(v is not None for v in self.first_low), (
            f"first SCL low per instance {self.first_low}: an instance never pulled SCL low"
        )
        return max(self.first_low), min(self.last_low)


class I3cPadBusSpans(I3cPadSpans):
    """The same decode on the harness GPIO bus bits of the I3C pads."""

    def __init__(self, pads: tuple[tuple[int, int], ...]) -> None:
        super().__init__(len(pads))
        self.pads = pads
        #: Samples on which a pad's hardware LSIO select read 0, per pad.
        self.unselected: dict[int, int] = {pad: 0 for pair in pads for pad in pair}

    def _pulls(self, dut) -> tuple[int, int]:
        select_v, enable_v, data_v = (
            dut.tb_lsio_interface_select.value,
            dut.tb_core2pad_en_o.value,
            dut.tb_core2pad_o.value,
        )
        assert select_v.is_resolvable and enable_v.is_resolvable and data_v.is_resolvable, (
            f"pad bus bits are not resolvable: select {select_v}, enable {enable_v}, data {data_v}"
        )
        select, pull = int(select_v), int(enable_v) & ~int(data_v)
        for pad in self.unselected:
            self.unselected[pad] += 1 - ((select >> pad) & 1)
        scl_low = sda_low = 0
        for inst, (scl_pad, sda_pad) in enumerate(self.pads):
            scl_low |= ((pull >> scl_pad) & 1) << inst
            sda_low |= ((pull >> sda_pad) & 1) << inst
        return scl_low, sda_low


class smc_i3c_six_controller_test_seq(smc_i3c_entdaa_multi_target_test_seq):
    """Run ENTDAA on I3C0 while I3C1 to I3C5 each have a write on their bus."""

    def __init__(self, name: str = "smc_i3c_six_controller_test_seq") -> None:
        super().__init__(name)
        self.spans = I3cPadSpans(NUM_I3C)
        self.pad_bus = I3cPadBusSpans(I3C_PADS)
        self.responses: dict[int, int] = {}

    async def body(self) -> None:
        for inst in OTHERS:
            await self.bring_up(inst, SLOW_TIMING)
            await self.set_dynamic_address(inst, 0, write_addr(inst))
        await self.bring_up(0)
        self.model.start()
        self.spans.start()
        self.pad_bus.start()
        for inst in OTHERS:
            await self.queue(inst, "WR", _immediate_write(0, inst + 1, WRITE_BYTE_BASE + inst))
        await self.assign()
        for inst in OTHERS:
            self.responses[inst] = await self.response(inst, "WR")
        await self.spans.stop()
        await self.pad_bus.stop()
        await self.model.stop()

        spans = self.spans
        start, end = spans.common_span()
        assert start <= end, (
            f"the six controllers were never inside a transfer together: first SCL low per "
            f"instance at samples {spans.first_low}, last at {spans.last_low}"
        )
        outside = [
            inst
            for inst in OTHERS
            if not (
                spans.first_low[inst] < spans.first_low[0]
                and spans.last_low[0] < spans.last_low[inst]
            )
        ]
        assert not outside, (
            f"I3C0 pulled SCL low from sample {spans.first_low[0]} to {spans.last_low[0]} for "
            f"its ENTDAA; instances {outside} were not inside their own transfer over all of "
            f"that span (first SCL low per instance {spans.first_low}, last {spans.last_low})"
        )
        assert spans.all_low_samples > 0, (
            f"the six controllers never pulled SCL low on the same peripheral clock although "
            f"their transfers overlap from sample {start} to {end}"
        )
        cocotb.log.info(
            "CHK-I3C-SIX-OVERLAP: all six I3C controllers were inside a transfer together from "
            "peripheral clock sample %d to %d (first SCL low per instance %s, last %s): the "
            "whole two-target ENTDAA of I3C0 ran while each of I3C1 to I3C5 was inside its own "
            "transfer, and all six pulled SCL low on the same clock on %d samples",
            start,
            end,
            spans.first_low,
            spans.last_low,
            spans.all_low_samples,
        )
        for inst in OTHERS:
            resp = self.responses[inst]
            err, tid, _length = response_fields(resp)
            assert (err, tid) == (ERR_NACK, inst + 1), (
                f"I3C{inst}: response 0x{resp:08x} carries error status 0x{err:x} and TID {tid}; "
                f"its write to the unanswered 0x{write_addr(inst):02x} reports NACK "
                f"(0x{ERR_NACK:x}) with TID {inst + 1}"
            )
            headers = spans.headers[inst]
            assert headers == [write_addr(inst) << 1], (
                f"I3C{inst}: the headers on its bus were {[f'0x{h:02x}' for h in headers]} "
                f"(address and RnW); it queued one write to 0x{write_addr(inst):02x}, so its bus "
                f"carries the one header 0x{write_addr(inst) << 1:02x}"
            )
        phases = [spans.low_phases[inst] for inst in OTHERS]
        assert phases == [HEADER_SCL_LOW_PHASES] * len(OTHERS), (
            f"I3C1 to I3C5 pulled SCL low {phases} times; one unanswered header takes "
            f"{HEADER_SCL_LOW_PHASES} SCL low phases, one before each of its {HEADER_BITS} bits "
            f"and one for the STOP"
        )
        cocotb.log.info(
            "CHK-I3C-SIX-NO-INTERFERENCE: with all six controllers busy, I3C0 gave targets "
            "'low' and 'high' 0x%02x and 0x%02x and filled DCT entries 0 and 1 with what they "
            "sent, and each of I3C1 to I3C5 put its own header and no other on its own bus (%s), "
            "pulled SCL low exactly %d times and answered NACK with its own TID (%s)",
            DYNAMIC_ADDRS[0],
            DYNAMIC_ADDRS[1],
            " ".join(f"0x{spans.headers[i][0]:02x}" for i in OTHERS),
            phases[0],
            " ".join(f"0x{self.responses[i]:08x}" for i in OTHERS),
        )
        self._check_pad_bus()
        for inst in OTHERS:
            await self.restore(inst, 1)
        await self.restore(0, UNASSIGNED_ENTRY + 1)

    def _check_pad_bus(self) -> None:
        spans, bus = self.spans, self.pad_bus
        assert bus.sample > 0 and not any(bus.unselected.values()), (
            f"pads with lsio_interface_select 0, and on how many of {bus.sample} samples: "
            f"{ {pad: n for pad, n in bus.unselected.items() if n} }; the LSIO pad map requests "
            f"every I3C pad {I3C_PADS}"
        )
        for inst in OTHERS:
            scl_pad, sda_pad = I3C_PADS[inst]
            assert bus.headers[inst] == [write_addr(inst) << 1], (
                f"I3C{inst}: the headers on pad bus bits {scl_pad} (SCL) and {sda_pad} (SDA) were "
                f"{[f'0x{h:02x}' for h in bus.headers[inst]]}; the pad table gives these pads to "
                f"I3C[{inst}], whose one header is 0x{write_addr(inst) << 1:02x}"
            )
            assert bus.low_phases[inst] == HEADER_SCL_LOW_PHASES, (
                f"I3C{inst}: pad bus bit {scl_pad} pulled SCL low {bus.low_phases[inst]} times; "
                f"one unanswered header takes {HEADER_SCL_LOW_PHASES}"
            )
        scl_pad, sda_pad = I3C_PADS[0]
        assert bus.headers[0][:1] == [BROADCAST_WRITE_HEADER], (
            f"I3C0: the headers on pad bus bits {scl_pad} (SCL) and {sda_pad} (SDA) were "
            f"{[f'0x{h:02x}' for h in bus.headers[0]]}; its ENTDAA opens with the broadcast "
            f"header 0x{BROADCAST_WRITE_HEADER:02x}"
        )
        assert (bus.headers[0], bus.low_phases[0]) == (spans.headers[0], spans.low_phases[0]), (
            f"I3C0: pad bus bits {scl_pad} and {sda_pad} carried headers "
            f"{[f'0x{h:02x}' for h in bus.headers[0]]} and {bus.low_phases[0]} SCL low phases; "
            f"the wrapper outputs of I3C0 carried {[f'0x{h:02x}' for h in spans.headers[0]]} and "
            f"{spans.low_phases[0]}"
        )
        cocotb.log.info(
            "CHK-I3C-SIX-PADBUS-BITS: on %d peripheral clock samples the twelve I3C pads %s were "
            "LSIO selected; pad bus bits of I3C1 to I3C5 carried each instance's own header (%s) "
            "with %d SCL low phases; pad bus bits %d and %d of I3C0 carried %d headers, the first "
            "0x%02x, and %d SCL low phases, as its wrapper outputs did",
            bus.sample,
            list(I3C_PADS),
            " ".join(f"0x{bus.headers[i][0]:02x}" for i in OTHERS),
            HEADER_SCL_LOW_PHASES,
            scl_pad,
            sda_pad,
            len(bus.headers[0]),
            bus.headers[0][0],
            bus.low_phases[0],
        )
