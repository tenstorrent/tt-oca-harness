# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Bus-level record of the address bytes on the two shared I2C channels of the dual-SMC top.

Watches the resolved open-drain SCL and SDA of each channel and, after every START and
repeated START, records the address byte with the level of SDA at the ninth SCL rise. The
record also says which instance pulled SDA low at that rise: the dual top resolves each line
as the wired-AND of the target's and the controller's pad output enables, and both enables are
sampled with the bus. Data bytes are not decoded.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import First, ValueChange
from cocotb.utils import get_sim_time
from smc_occp_dual_defs import SHARED_I2C_CHANNELS

# Seven address bits, the direction bit and the acknowledge bit.
_ADDRESS_BITS = 9


@dataclass(frozen=True)
class AddressRecord:
    channel: int
    address: int
    read: bool
    # SDA of the resolved bus at the ninth SCL rise: low is an acknowledge.
    sda_low: bool
    target_pulls: bool
    controller_pulls: bool
    time_ns: float

    @property
    def target_acked(self) -> bool:
        return self.sda_low and self.target_pulls and not self.controller_pulls

    @property
    def nacked(self) -> bool:
        return not self.sda_low and not self.target_pulls

    def describe(self) -> str:
        target = "low" if self.target_pulls else "released"
        controller = "low" if self.controller_pulls else "released"
        return (
            f"I2C{self.channel} {self.address:#04x} {'R' if self.read else 'W'} "
            f"{'ACK' if self.sda_low else 'NACK'} (target pad {target}, "
            f"controller pad {controller}) at {self.time_ns:.0f} ns"
        )


class I2cBusDecoder:
    """Start ``run()`` before either CPU leaves reset."""

    def __init__(self, dut) -> None:
        self.scl = dut.i2c_scl_bus
        self.sda = dut.i2c_sda_bus
        self.target_sda_low = dut.i2c_sda_dut_low
        self.controller_sda_low = dut.i2c_sda_bfm_low
        self.channels = list(SHARED_I2C_CHANNELS)
        count = len(self.channels)
        self._bits: list[list[int] | None] = [None] * count
        self.records: list[AddressRecord] = []
        self._scl = self._sda = (1 << count) - 1

    @staticmethod
    def _level(signal, unresolved: int) -> int:
        value = signal.value
        return int(value) if value.is_resolvable else unresolved

    def _bus(self, signal) -> int:
        # An unresolved net reads as the pulled-up idle level.
        return self._level(signal, (1 << len(self.channels)) - 1)

    def step(self, scl: int, sda: int) -> None:
        """Take the next SCL and SDA levels of every channel, one bit per channel position."""
        for pos, channel in enumerate(self.channels):
            was_scl, was_sda = (self._scl >> pos) & 1, (self._sda >> pos) & 1
            is_scl, is_sda = (scl >> pos) & 1, (sda >> pos) & 1
            if was_scl and is_scl and was_sda != is_sda:
                # SDA falling is a START or repeated START, SDA rising a STOP.
                self._bits[pos] = None if is_sda else []
            elif not was_scl and is_scl and self._bits[pos] is not None:
                bits = self._bits[pos]
                bits.append(is_sda)
                if len(bits) == _ADDRESS_BITS:
                    byte = 0
                    for bit in bits[:8]:
                        byte = (byte << 1) | bit
                    self.records.append(
                        AddressRecord(
                            channel,
                            byte >> 1,
                            bool(byte & 1),
                            not is_sda,
                            bool((self._level(self.target_sda_low, 0) >> pos) & 1),
                            bool((self._level(self.controller_sda_low, 0) >> pos) & 1),
                            get_sim_time("ns"),
                        )
                    )
        self._scl, self._sda = scl, sda

    async def run(self) -> None:
        self._scl = self._bus(self.scl)
        self._sda = self._bus(self.sda)
        while True:
            await First(ValueChange(self.scl), ValueChange(self.sda))
            self.step(self._bus(self.scl), self._bus(self.sda))

    def summary(self) -> str:
        return "; ".join(record.describe() for record in self.records) or "no address byte"


def start_i2c_decoder(dut) -> I2cBusDecoder:
    decoder = I2cBusDecoder(dut)
    cocotb.start_soon(decoder.run())
    return decoder
