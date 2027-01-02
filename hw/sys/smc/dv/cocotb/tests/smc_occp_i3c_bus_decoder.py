# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Bus-level record of the CCCs on the three shared I3C channels of the dual-SMC top.

Samples the resolved open-drain SCL and SDA of each channel on a clock
(``smc_occp_bus_sampler``), frames SDR transfers between START and STOP, and records each CCC
with, for a direct CCC, the address after the repeated START and whether a target acknowledged
it. A repeated START followed by 0x7E with RnW = 0 opens the header of the next CCC in the same
frame. Only the framing the OCCP address-assignment checks need is decoded; data bytes after the
CCC header are not.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.utils import get_sim_time
from smc_occp_bus_sampler import BusSampler, start_sampler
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
    # Direct CCC only: the 7-bit address after the repeated START and its ACK, None when the
    # CCC ended without one.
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


class I3cBusDecoder(BusSampler):
    """Start ``run()`` before either CPU leaves reset; await ``finish()`` before reading."""

    def __init__(self, dut) -> None:
        # Labels from the TB, so a record names the instance whose wires it watched.
        super().__init__(
            dut,
            "i3c",
            [
                int(getattr(dut, f"tb_i3c_channel_id_{pos}").value)
                for pos in range(len(SHARED_I3C_CHANNELS))
            ],
        )
        count = len(self.channels)
        self._segments: list[list[list[int]]] = [[] for _ in range(count)]
        self._bits: list[list[int] | None] = [None] * count
        self.records: list[CccRecord] = []

    def _close(self, pos: int) -> None:
        if self._bits[pos]:
            self._segments[pos].append(self._bits[pos])
        self._bits[pos] = None

    def _transfer_done(self, pos: int) -> None:
        self._close(pos)
        segments, self._segments[pos] = self._segments[pos], []
        now = get_sim_time("ns")
        channel = self.channels[pos]
        direct: int | None = None  # the direct CCC whose target addresses follow
        targets = 0

        def end_direct() -> None:
            if direct is not None and not targets:
                self.records.append(CccRecord(channel, direct, None, None, now))

        for segment in segments:
            if len(segment) < _HEADER_BITS:
                continue
            first = _byte(segment, 0)
            if first == BROADCAST_WRITE:
                end_direct()
                direct, targets = None, 0
                if segment[8] == 0 and len(segment) >= 2 * _HEADER_BITS:
                    ccc = _byte(segment, _HEADER_BITS)
                    if ccc < DIRECT_CCC_MIN:
                        self.records.append(CccRecord(channel, ccc, None, None, now))
                    else:
                        direct = ccc
            elif first >> 1 == BROADCAST_WRITE >> 1:
                continue  # 0x7E with RnW = 1: a round of a running ENTDAA, not a new CCC
            elif direct is not None:
                targets += 1
                self.records.append(CccRecord(channel, direct, first >> 1, segment[8] == 0, now))
        end_direct()

    def _on_start(self, pos: int) -> None:
        self._close(pos)
        self._bits[pos] = []

    def _on_stop(self, pos: int) -> None:
        self._transfer_done(pos)

    def _on_scl_rise(self, pos: int, sda: int) -> None:
        if self._bits[pos] is not None:
            self._bits[pos].append(sda)

    def _on_finish(self) -> None:
        for pos in range(len(self.channels)):
            self._transfer_done(pos)

    def with_ccc(self, ccc: int) -> list[CccRecord]:
        return [record for record in self.records if record.ccc == ccc]

    def summary(self) -> str:
        return "; ".join(record.describe() for record in self.records) or "no CCC"


def start_decoder(dut) -> I3cBusDecoder:
    return start_sampler(I3cBusDecoder(dut))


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

    def check_bus_record(self, check_id: str, decoder: BusSampler) -> None:
        """The decoder read a known level at every sample and saw what the bench counted."""
        faults = decoder.faults()
        self.check(
            check_id, not faults, f"{decoder.activity()}; faults of the record: {faults or 'none'}"
        )

    def check_no_entdaa(self, decoder: I3cBusDecoder) -> None:
        self.check_bus_record("CHK-I3C-BUS-RECORD", decoder)
        entdaa = decoder.with_ccc(CCC_ENTDAA)
        # An absence counts only from a decoder that did decode the CCCs of this run.
        self.check(
            "CHK-I3C-NO-ENTDAA",
            not entdaa and not decoder.faults() and bool(decoder.records),
            f"bus CCC 0x07 records on I3C {decoder.channels}: "
            f"{[rec.describe() for rec in entdaa] or 'none'}; other CCC records "
            f"{len(decoder.records) - len(entdaa)}, faults of the record "
            f"{len(decoder.faults())}",
        )

    def raise_on_failure(self) -> None:
        if self.failed:
            raise AssertionError(f"{self.case} failed:\n  " + "\n  ".join(self.failed))
