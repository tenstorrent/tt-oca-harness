# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Bus-level record of the CCCs on the three shared I3C channels of the dual-SMC top.

Watches the resolved open-drain SCL and SDA of each channel, frames SDR transfers between
START and STOP, and records each CCC with, for a direct CCC, the address after the repeated
START and whether a target acknowledged it. Only the framing the OCCP address-assignment
checks need is decoded; data bytes after the CCC header are not.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import First, ValueChange
from cocotb.utils import get_sim_time
from smc_occp_dual_defs import SHARED_I3C_CHANNELS
from smc_reg import (
    OCA_I3C_WRAP_I3C_CSR_0__I3C_EC_STDBYCTRLMODE_STBY_CR_DEVICE_ADDR_REG_ADDR,
    OCA_I3C_WRAP_I3C_CSR_1__I3C_EC_STDBYCTRLMODE_STBY_CR_DEVICE_ADDR_REG_ADDR,
    OCA_I3C_WRAP_I3C_CSR_3__I3C_EC_STDBYCTRLMODE_STBY_CR_DEVICE_ADDR_REG_ADDR,
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_0__REG_ADDR,
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_1__REG_ADDR,
    SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_3__REG_ADDR,
)

BROADCAST_WRITE = (0x7E << 1) | 0
CCC_ENTDAA = 0x07
CCC_SETDASA = 0x87
DIRECT_CCC_MIN = 0x80
# Address byte plus its ACK bit, then the CCC byte plus its T bit.
_HEADER_BITS = 9


@dataclass(frozen=True)
class CccRecord:
    channel: int
    ccc: int
    # Direct CCC only: the 7-bit address after the repeated START and its ACK.
    address: int | None
    acked: bool | None
    time_ns: float

    def describe(self) -> str:
        where = f"I3C{self.channel} CCC {self.ccc:#04x} at {self.time_ns:.0f} ns"
        if self.address is None:
            return where
        return f"{where} to {self.address:#04x} {'ACK' if self.acked else 'NACK'}"


def _byte(bits: list[int], start: int) -> int:
    value = 0
    for bit in bits[start : start + 8]:
        value = (value << 1) | bit
    return value


class I3cBusDecoder:
    """Start ``run()`` before either CPU leaves reset; call ``finish()`` before reading."""

    def __init__(self, dut) -> None:
        self.scl = dut.i3c_scl_bus
        self.sda = dut.i3c_sda_bus
        # Labels from the TB, so a record names the instance whose wires it watched.
        self.channels = [
            int(getattr(dut, f"tb_i3c_channel_id_{pos}").value)
            for pos in range(len(SHARED_I3C_CHANNELS))
        ]
        count = len(self.channels)
        self._segments: list[list[list[int]]] = [[] for _ in range(count)]
        self._bits: list[list[int] | None] = [None] * count
        self.records: list[CccRecord] = []
        self._scl = self._sda = (1 << count) - 1

    @staticmethod
    def _level(signal) -> int:
        value = signal.value
        # An unresolved net reads as the pulled-up idle level.
        return int(value) if value.is_resolvable else (1 << len(value)) - 1

    def _close(self, pos: int) -> None:
        if self._bits[pos]:
            self._segments[pos].append(self._bits[pos])
        self._bits[pos] = None

    def _transfer_done(self, pos: int) -> None:
        self._close(pos)
        segments, self._segments[pos] = self._segments[pos], []
        if not segments:
            return
        head = segments[0]
        if len(head) < 2 * _HEADER_BITS or _byte(head, 0) != BROADCAST_WRITE or head[8] != 0:
            return
        ccc = _byte(head, _HEADER_BITS)
        now = get_sim_time("ns")
        channel = self.channels[pos]
        if ccc < DIRECT_CCC_MIN:
            self.records.append(CccRecord(channel, ccc, None, None, now))
            return
        for segment in segments[1:]:
            if len(segment) < _HEADER_BITS:
                continue
            address = _byte(segment, 0) >> 1
            if address == BROADCAST_WRITE >> 1:
                continue
            self.records.append(CccRecord(channel, ccc, address, segment[8] == 0, now))

    def step(self, scl: int, sda: int) -> None:
        """Take the next SCL and SDA levels of every channel, one bit per channel position."""
        for pos in range(len(self.channels)):
            was_scl, was_sda = (self._scl >> pos) & 1, (self._sda >> pos) & 1
            is_scl, is_sda = (scl >> pos) & 1, (sda >> pos) & 1
            if was_scl and is_scl and was_sda != is_sda:
                if is_sda:
                    self._transfer_done(pos)  # STOP
                else:
                    self._close(pos)  # START or repeated START
                    self._bits[pos] = []
            elif not was_scl and is_scl and self._bits[pos] is not None:
                self._bits[pos].append(is_sda)
        self._scl, self._sda = scl, sda

    async def run(self) -> None:
        self._scl = self._level(self.scl)
        self._sda = self._level(self.sda)
        while True:
            await First(ValueChange(self.scl), ValueChange(self.sda))
            self.step(self._level(self.scl), self._level(self.sda))

    def finish(self) -> None:
        """Record any transfer still open, e.g. one the run ended inside."""
        for pos in range(len(self.channels)):
            self._transfer_done(pos)

    def with_ccc(self, ccc: int) -> list[CccRecord]:
        return [record for record in self.records if record.ccc == ccc]

    def summary(self) -> str:
        return "; ".join(record.describe() for record in self.records) or "no CCC"


def start_decoder(dut) -> I3cBusDecoder:
    decoder = I3cBusDecoder(dut)
    cocotb.start_soon(decoder.run())
    return decoder


# The draw range of +fuse_i3c_static_addr in randomize_efuse.py.
I3C_STATIC_ADDR_MIN = 0x10
I3C_STATIC_ADDR_MAX = 0x3D

_DEVICE_ADDR = {
    0: OCA_I3C_WRAP_I3C_CSR_0__I3C_EC_STDBYCTRLMODE_STBY_CR_DEVICE_ADDR_REG_ADDR,
    1: OCA_I3C_WRAP_I3C_CSR_1__I3C_EC_STDBYCTRLMODE_STBY_CR_DEVICE_ADDR_REG_ADDR,
    3: OCA_I3C_WRAP_I3C_CSR_3__I3C_EC_STDBYCTRLMODE_STBY_CR_DEVICE_ADDR_REG_ADDR,
}
_DYNAMIC_ADDR_SHIFT = 16
_DYNAMIC_ADDR_VALID = 1 << 31
_EFUSE_I3C_ID = {
    0: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_0__REG_ADDR,
    1: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_1__REG_ADDR,
    3: SMC_EFUSE_WRAP_SMC_EFUSE_MAP_I2C_I3C_ID_3__REG_ADDR,
}


def require_i3c_static_addr(harness, case: str) -> int:
    addr = harness.efuse.i3c_static_addr
    if addr is None:
        raise AssertionError(f"{case} requires +fuse_i3c_static_addr in its testlist entry")
    return addr


async def read_efuse_i3c_slots(dut_csr) -> dict[int, int]:
    """The target's eFuse map words for I3C slots 0, 1 and 3."""
    return {
        slot: await dut_csr.read(f"EFUSE_I2C_I3C_ID_{slot}", addr, length=8)
        for slot, addr in _EFUSE_I3C_ID.items()
    }


async def read_target_device_addrs(dut_csr) -> dict[int, tuple[int, bool]]:
    """(DYNAMIC_ADDR, DYNAMIC_ADDR_VALID) of each target I3C channel, read from the target."""
    result = {}
    for channel, addr in _DEVICE_ADDR.items():
        word = await dut_csr.read(f"I3C{channel}_DEVICE_ADDR", addr)
        result[channel] = ((word >> _DYNAMIC_ADDR_SHIFT) & 0x7F, bool(word & _DYNAMIC_ADDR_VALID))
    return result


class Verdicts:
    """Logs each check as ``CHK-<ID>: PASS|FAIL`` and fails the leaf only after all have run."""

    def __init__(self, case: str) -> None:
        self.case = case
        self.failed: list[str] = []

    def check(self, check_id: str, ok: bool, detail: str) -> None:
        cocotb.log.info("%s: %s %s", check_id, "PASS" if ok else "FAIL", detail)
        if not ok:
            self.failed.append(f"{check_id}: {detail}")

    def check_static_addr_range(self, addr: int) -> None:
        self.check(
            "CHK-I3C-SA-RANGE",
            I3C_STATIC_ADDR_MIN <= addr <= I3C_STATIC_ADDR_MAX,
            f"eFuse I3C static address {addr:#04x} must lie in "
            f"{I3C_STATIC_ADDR_MIN:#04x}..{I3C_STATIC_ADDR_MAX:#04x}",
        )

    def check_no_entdaa(self, decoder: I3cBusDecoder) -> None:
        entdaa = decoder.with_ccc(CCC_ENTDAA)
        self.check(
            "CHK-I3C-NO-ENTDAA",
            not entdaa,
            f"bus CCC 0x07 records on I3C {decoder.channels}: "
            f"{[rec.describe() for rec in entdaa] or 'none'}",
        )

    def raise_on_failure(self) -> None:
        if self.failed:
            raise AssertionError(f"{self.case} failed:\n  " + "\n  ".join(self.failed))
