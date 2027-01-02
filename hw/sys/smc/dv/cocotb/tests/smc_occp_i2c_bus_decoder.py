# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Bus-level record of the address bytes on the two shared I2C channels of the dual-SMC top.

Samples the resolved open-drain SCL and SDA of each channel on a clock
(``smc_occp_bus_sampler``) and, after every START and repeated START, records the address byte
with the level of SDA at the ninth SCL rise. The record also says which instance pulled SDA low
at that rise: the dual top resolves each line as the wired-AND of the target's and the
controller's pad output enables, and both enables are sampled with the bus. Data bytes are not
decoded.
"""

from __future__ import annotations

from dataclasses import dataclass

from cocotb.utils import get_sim_time
from smc_occp_bus_sampler import BusSampler, levels, start_sampler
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


class I2cBusDecoder(BusSampler):
    """Start ``run()`` before either CPU leaves reset; await ``finish()`` before reading."""

    def __init__(self, dut) -> None:
        super().__init__(dut, "i2c", list(SHARED_I2C_CHANNELS))
        self.target_sda_low = dut.i2c_sda_dut_low
        self.controller_sda_low = dut.i2c_sda_bfm_low
        self._bits: list[list[int] | None] = [None] * len(self.channels)
        self.records: list[AddressRecord] = []

    def _on_start(self, pos: int) -> None:
        self._bits[pos] = []

    def _on_stop(self, pos: int) -> None:
        self._bits[pos] = None

    def _pulls(self, pos: int, name: str, signal) -> bool:
        level = levels(signal)[pos]
        if level not in ("0", "1"):
            self.note_unresolved(pos, name, level)
        return level == "1"

    def _on_scl_rise(self, pos: int, sda: int) -> None:
        bits = self._bits[pos]
        if bits is None:
            return
        bits.append(sda)
        if len(bits) != _ADDRESS_BITS:
            return
        byte = 0
        for bit in bits[:8]:
            byte = (byte << 1) | bit
        self.records.append(
            AddressRecord(
                self.channels[pos],
                byte >> 1,
                bool(byte & 1),
                not sda,
                self._pulls(pos, "target SDA enable", self.target_sda_low),
                self._pulls(pos, "controller SDA enable", self.controller_sda_low),
                get_sim_time("ns"),
            )
        )

    def summary(self) -> str:
        return "; ".join(record.describe() for record in self.records) or "no address byte"


def start_i2c_decoder(dut) -> I2cBusDecoder:
    return start_sampler(I2cBusDecoder(dut))
