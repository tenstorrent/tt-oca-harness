# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Reads that find the I2C0 controller's receive FIFO full.

With `CTRL.RX_FULL_DROP_EN` at its reset value of 0, `i2c.rdl` says the
controller "holds SCL low after the byte's eighth bit, before its ACK or NACK,
until the RX FIFO has space for it", so no read byte is lost. Six legs against
the bench EEPROM target, each read longer than the receive FIFO:

* **A hold.** A 100-byte read with no `RDATA` reads until `STATUS.RXFULL`. SCL
  must then stay low with no rise for many byte times, `STATUS.HOSTIDLE` clear
  and neither `INTR_STATE.RX_OVERFLOW` nor `CONTROLLER_RX_FIFO_ERROR` raised. A
  slow reader then gets all 100 bytes in order, and the read ends in one STOP.
* **The last byte held.** A read one byte longer than the FIFO, left undrained:
  the last byte is held before its NACK, so the target sees no STOP. One
  `RDATA` read releases it; the NACK and the STOP follow.
* **Chained entries.** Three read entries, the first two carrying `RCONT`, read
  by a slow reader: every byte arrives in order, every byte but the last is
  acknowledged, and the read ends in one STOP.
* **A stretch timeout armed.** `TIMEOUT_CTRL` in stretch mode with `EN` set
  counts only a target stretching SCL, so a hold of many times `VAL` must not
  raise `INTR_STATE.STRETCH_TIMEOUT`.
* **A bus timeout armed.** `TIMEOUT_CTRL` in bus mode counts SCL low from any
  driver, so it ends a hold: `CONTROLLER_EVENTS.BUS_TIMEOUT` halts the
  controller with both lines released. Once the event is cleared and the FIFOs
  are drained, the next transaction completes.
* **The enable cleared during a hold.** A read entry without `FDATA.STOP`,
  left undrained until the hold: clearing `CTRL.ENABLEHOST` drops the held byte
  with `INTR_STATE.RX_OVERFLOW`, NACKs it and ends the read with one STOP of
  the controller's own, as "Clearing CTRL.ENABLEHOST" in
  `hw/ip/i2c/doc/index.adoc` states.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, Timer

from .smc_addr_map import I2C_CG_EN
from .smc_i2c_controller_disable_stop_test_seq import _PadWatch
from .smc_i2c_controller_exits_test_seq import (
    EEPROM_ADDR,
    FAST_TIMING0,
    FDATA_RCONT,
    STATUS_RXEMPTY,
)
from .smc_i2c_controller_queue_shapes_test_seq import (
    EVENTS_BUS_TIMEOUT,
    I2C0_HOST_FIFO_STATUS,
    I2C0_INTR_STATE,
    I2C0_TIMEOUT_CTRL,
    INTR_CMD_COMPLETE,
    INTR_CONTROLLER_HALT,
    INTR_RX_OVERFLOW,
    RXLVL_BM,
    RXLVL_BP,
    smc_i2c_controller_queue_shapes_test_seq,
)
from .smc_i2c_field_masks import (
    I2C_FIFO_CTRL_FMTRST,
    I2C_INTR_STATE_STRETCH_TIMEOUT,
    I2C_STATUS_RXFULL,
    I2C_TIMEOUT_CTRL_EN,
    I2C_TIMEOUT_MODE_BUS,
)
from .smc_i2c_master_target_test_seq import (
    CLOCK_GATE_CONTROL,
    I2C0_CONTROLLER_EVENTS,
    I2C0_CTRL,
    I2C0_FDATA,
    I2C0_FIFO_CTRL,
    I2C0_RDATA,
    I2C0_STATUS,
    I2C0_WRAP_CTRL,
    I2C_FDATA_READB,
    I2C_FDATA_START,
    I2C_FDATA_STOP,
    I2C_FIFO_CTRL_RXRST_FMTRST,
    I2C_STATUS_HOSTIDLE,
    I2C_WRAP_ENABLE_CONTROLLER,
    _fdata,
    _i2c_u32,
)
from .smc_i2c_protocol_vip import SmcI2cEepromSlave

INTR_CONTROLLER_RX_FIFO_ERROR = _i2c_u32("I2C__INTR_STATE__CONTROLLER_RX_FIFO_ERROR_bm")

HOLD_READ = 100
RCONT_ENTRIES = (40, 40, 40)
RECOVERY_READ = 4
#: Controller clock cycles. A byte with its acknowledge takes about 130 at
#: FAST_TIMING0, so the hold lasts well over 10 byte times, and the reader's gap
#: lets the controller refill the slot each read frees and hold again.
SETTLE_CYCLES = 300
HOLD_CYCLES = 2000
DRAIN_GAP_CYCLES = 300
#: `TIMEOUT_CTRL.VAL` in stretch mode: above the few cycles a released SCL takes to
#: read back high, so normal clocking cannot trip it, and far below HOLD_CYCLES.
STRETCH_TIMEOUT_CYCLES = 32
#: `TIMEOUT_CTRL.VAL` in bus mode, well below HOLD_CYCLES.
BUS_TIMEOUT_CYCLES = 200


class _SdaAtSclRise:
    """Records the `tb_i2c0_sda` level at each rise of `tb_i2c0_scl` while it runs."""

    def __init__(self) -> None:
        self.levels: list[int] = []
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        while True:
            await RisingEdge(cocotb.top.tb_i2c0_scl)
            self.levels.append(int(cocotb.top.tb_i2c0_sda.value))

    def read_acks(self, count: int) -> list[int]:
        """SDA at the acknowledge clock of the last `count` bytes before the STOP clock."""
        return self.levels[-1 - 9 * count : -1][8::9]

    def stop(self) -> None:
        self._task.cancel()


def _pattern(seed: int, count: int) -> bytes:
    return bytes((seed + 7 * i) & 0xFF for i in range(count))


class smc_i2c_controller_rx_hold_test_seq(smc_i2c_controller_queue_shapes_test_seq):
    """A hold, the last byte held, chained entries, and a stretch and a bus timeout."""

    @staticmethod
    def _pads() -> tuple[int, int]:
        return int(cocotb.top.tb_i2c0_scl.value), int(cocotb.top.tb_i2c0_sda.value)

    async def _queue_read(
        self, label: str, offset: int, entries: tuple[tuple[int, int], ...]
    ) -> None:
        await self.csr_write(
            f"{label}_ADDR_W", I2C0_FDATA, _fdata(EEPROM_ADDR << 1, I2C_FDATA_START)
        )
        await self.csr_write(f"{label}_OFFSET", I2C0_FDATA, _fdata(offset))
        await self.csr_write(
            f"{label}_ADDR_R", I2C0_FDATA, _fdata((EEPROM_ADDR << 1) | 1, I2C_FDATA_START)
        )
        for index, (count, flags) in enumerate(entries):
            await self.csr_write(
                f"{label}_READ{index}", I2C0_FDATA, _fdata(count, I2C_FDATA_READB | flags)
            )

    async def _rx_level(self, label: str) -> int:
        level = await self.csr_read(f"{label}_RXLVL", I2C0_HOST_FIFO_STATUS)
        return (level & RXLVL_BM) >> RXLVL_BP

    async def _drain(self, label: str, count: int) -> bytes:
        got = bytearray()
        for index in range(count):
            await self._poll(f"{label}_NOT_EMPTY{index}", I2C0_STATUS, STATUS_RXEMPTY, False)
            got.append((await self.csr_read(f"{label}_RDATA{index}", I2C0_RDATA)) & 0xFF)
            await ClockCycles(cocotb.top.clk_periph_i, DRAIN_GAP_CYCLES)
        return bytes(got)

    async def _hold_frozen(self, label: str) -> tuple[_PadWatch, int, int]:
        """Wait for RXFULL and the hold after it; return the SCL watch, STATUS and INTR_STATE."""
        await self._poll(f"{label}_RXFULL", I2C0_STATUS, I2C_STATUS_RXFULL, True)
        await ClockCycles(cocotb.top.clk_periph_i, SETTLE_CYCLES)
        watch = _PadWatch()
        await ClockCycles(cocotb.top.clk_periph_i, HOLD_CYCLES)
        scl, _ = self._pads()
        status = await self.csr_read(f"{label}_HELD_STATUS", I2C0_STATUS)
        intr = await self.csr_read(f"{label}_HELD_INTR", I2C0_INTR_STATE)
        assert watch.rises == 0 and scl == 0, (
            f"{label}: with the receive FIFO full SCL rose {watch.rises} times over "
            f"{HOLD_CYCLES} cycles and reads {scl}; the controller must hold it low"
        )
        assert not status & I2C_STATUS_HOSTIDLE, (
            f"{label}: STATUS.HOSTIDLE is set during the hold (0x{status:08x})"
        )
        assert not intr & (INTR_RX_OVERFLOW | INTR_CONTROLLER_RX_FIFO_ERROR), (
            f"{label}: INTR_STATE=0x{intr:08x} during the hold; RX_OVERFLOW and "
            f"CONTROLLER_RX_FIFO_ERROR must stay clear"
        )
        return watch, status, intr

    async def _hold_leg(self) -> None:
        assert self.slave is not None
        label = "HOLD"
        await self._enable_host(label, timing0=FAST_TIMING0)
        await self._clear_intr(label)
        pattern = _pattern(0x2B, HOLD_READ)
        self.slave.write_mem(0, pattern)
        stops = self.slave.stops
        await self._queue_read(label, 0, ((HOLD_READ, I2C_FDATA_STOP),))
        watch, status, intr = await self._hold_frozen(label)
        watch.stop()
        self.rx_depth = await self._rx_level(label)
        assert 0 < self.rx_depth < HOLD_READ, f"{label}: RXLVL={self.rx_depth} at the hold"
        got = await self._drain(label, HOLD_READ)
        await self._wait_hostidle(label)
        end_intr = await self.csr_read(f"{label}_END_INTR", I2C0_INTR_STATE)
        assert got == pattern, (
            f"{label}: the slow reader got {got.hex()}, not the {HOLD_READ} bytes the target "
            f"holds, {pattern.hex()}"
        )
        assert self.slave.stops == stops + 1, (
            f"{label}: the target saw {self.slave.stops - stops} STOPs, not 1"
        )
        assert not end_intr & INTR_RX_OVERFLOW, (
            f"{label}: INTR_STATE.RX_OVERFLOW is set after the read (0x{end_intr:08x})"
        )
        cocotb.log.info(
            "CHK-I2C-CTRL-RX-HOLD: a %d-byte read left undrained until STATUS.RXFULL "
            "(RXLVL=%d) held SCL low with no rise for %d cycles, with STATUS=0x%08x "
            "(HOSTIDLE=0) and INTR_STATE=0x%08x (RX_OVERFLOW=0, CONTROLLER_RX_FIFO_ERROR=0); "
            "a slow reader then got all %d bytes in order, the read ended in one STOP, and "
            "RX_OVERFLOW stayed clear",
            HOLD_READ,
            self.rx_depth,
            HOLD_CYCLES,
            status,
            intr,
            HOLD_READ,
        )

    async def _last_byte_leg(self) -> None:
        assert self.slave is not None
        label = "LAST"
        count = self.rx_depth + 1
        await self._enable_host(label, timing0=FAST_TIMING0)
        await self._clear_intr(label)
        pattern = _pattern(0x95, count)
        self.slave.write_mem(0, pattern)
        stops = self.slave.stops
        await self._queue_read(label, 0, ((count, I2C_FDATA_STOP),))
        watch, _, _ = await self._hold_frozen(label)
        held_stops = self.slave.stops - stops
        acks = _SdaAtSclRise()
        first = (await self.csr_read(f"{label}_RDATA_RELEASE", I2C0_RDATA)) & 0xFF
        await self._wait_hostidle(label)
        watch.stop()
        acks.stop()
        rest = await self._drain(label, count - 1)
        got = bytes([first]) + rest
        assert held_stops == 0, f"{label}: the target saw a STOP while the last byte was held"
        assert acks.levels[:1] == [1] and watch.stops == 1 and self.slave.stops == stops + 1, (
            f"{label}: after one RDATA read SDA read {acks.levels} at the SCL rises and "
            f"{watch.stops} STOPs reached the pads; want a NACK, then one STOP"
        )
        assert got == pattern, (
            f"{label}: the {count} bytes read are {got.hex()}, not {pattern.hex()}"
        )
        cocotb.log.info(
            "CHK-I2C-CTRL-RX-HOLD-LAST: a %d-byte read, one more than the receive FIFO holds, "
            "held its last byte before the NACK with SCL frozen and no STOP; one RDATA read "
            "released it, the NACK and one STOP followed, and all %d bytes arrived in order",
            count,
            count,
        )

    async def _rcont_leg(self) -> None:
        assert self.slave is not None
        label = "RCONT_HOLD"
        total = sum(RCONT_ENTRIES)
        await self._enable_host(label, timing0=FAST_TIMING0)
        await self._clear_intr(label)
        pattern = _pattern(0x11, total)
        self.slave.write_mem(0x10, pattern)
        stops = self.slave.stops
        acks = _SdaAtSclRise()
        flags = [FDATA_RCONT] * (len(RCONT_ENTRIES) - 1) + [I2C_FDATA_STOP]
        await self._queue_read(label, 0x10, tuple(zip(RCONT_ENTRIES, flags)))
        got = await self._drain(label, total)
        await self._wait_hostidle(label)
        acks.stop()
        events = await self.csr_read(f"{label}_EVENTS", I2C0_CONTROLLER_EVENTS)
        intr = await self.csr_read(f"{label}_INTR", I2C0_INTR_STATE)
        read_acks = acks.read_acks(total)
        assert got == pattern, f"{label}: the slow reader got {got.hex()}, not {pattern.hex()}"
        assert read_acks == [0] * (total - 1) + [1], (
            f"{label}: SDA at the acknowledge clocks of the {total} bytes read {read_acks}; "
            f"want every byte acknowledged but the last"
        )
        assert self.slave.stops == stops + 1 and events == 0, (
            f"{label}: the target saw {self.slave.stops - stops} STOPs and "
            f"CONTROLLER_EVENTS=0x{events:08x}"
        )
        assert not intr & INTR_RX_OVERFLOW, f"{label}: RX_OVERFLOW set (0x{intr:08x})"
        cocotb.log.info(
            "CHK-I2C-CTRL-RX-HOLD-RCONT: three read entries of %s bytes, the first two "
            "carrying RCONT, read by a reader slower than the bus, returned all %d bytes in "
            "order with every byte acknowledged but the last, one STOP and RX_OVERFLOW clear",
            "/".join(str(n) for n in RCONT_ENTRIES),
            total,
        )

    async def _stretch_timeout_leg(self) -> None:
        assert self.slave is not None
        label = "STRETCH"
        count = self.rx_depth + 8
        await self._enable_host(label, timing0=FAST_TIMING0)
        timeout = I2C_TIMEOUT_CTRL_EN | STRETCH_TIMEOUT_CYCLES
        await self.csr_write(f"{label}_TIMEOUT", I2C0_TIMEOUT_CTRL, timeout)
        await self.csr_read(f"{label}_TIMEOUT_RB", I2C0_TIMEOUT_CTRL, expected=timeout)
        await self._clear_intr(label)
        pattern = _pattern(0x47, count)
        self.slave.write_mem(0, pattern)
        await self._queue_read(label, 0, ((count, I2C_FDATA_STOP),))
        watch, _, held_intr = await self._hold_frozen(label)
        watch.stop()
        held_events = await self.csr_read(f"{label}_HELD_EVENTS", I2C0_CONTROLLER_EVENTS)
        got = await self._drain(label, count)
        await self._wait_hostidle(label)
        intr = await self.csr_read(f"{label}_END_INTR", I2C0_INTR_STATE)
        events = await self.csr_read(f"{label}_END_EVENTS", I2C0_CONTROLLER_EVENTS)
        await self.csr_write(f"{label}_TIMEOUT_OFF", I2C0_TIMEOUT_CTRL, 0)
        assert not (held_intr | intr) & I2C_INTR_STATE_STRETCH_TIMEOUT, (
            f"{label}: INTR_STATE.STRETCH_TIMEOUT set with VAL={STRETCH_TIMEOUT_CYCLES} "
            f"(during the hold 0x{held_intr:08x}, after the read 0x{intr:08x})"
        )
        assert held_events == 0 and events == 0, (
            f"{label}: CONTROLLER_EVENTS=0x{held_events:08x} during the hold, "
            f"0x{events:08x} after the read"
        )
        assert got == pattern, f"{label}: the reader got {got.hex()}, not {pattern.hex()}"
        cocotb.log.info(
            "CHK-I2C-CTRL-RX-HOLD-STRETCH-TIMEOUT: with TIMEOUT_CTRL in stretch mode, EN set "
            "and VAL=%d, a hold of %d cycles and the %d-byte read around it raised no "
            "INTR_STATE.STRETCH_TIMEOUT (0x%08x during the hold, 0x%08x after) and no "
            "controller event",
            STRETCH_TIMEOUT_CYCLES,
            HOLD_CYCLES,
            count,
            held_intr,
            intr,
        )

    async def _bus_timeout_leg(self) -> None:
        assert self.slave is not None
        label = "BUSTIMEOUT"
        count = self.rx_depth + 8
        await self._enable_host(label, timing0=FAST_TIMING0)
        await self._clear_intr(label)
        pattern = _pattern(0x63, count)
        self.slave.write_mem(0, pattern)
        await self._queue_read(label, 0, ((count, I2C_FDATA_STOP),))
        await self._poll(f"{label}_RXFULL", I2C0_STATUS, I2C_STATUS_RXFULL, True)
        timeout = I2C_TIMEOUT_CTRL_EN | I2C_TIMEOUT_MODE_BUS | BUS_TIMEOUT_CYCLES
        await self.csr_write(f"{label}_TIMEOUT", I2C0_TIMEOUT_CTRL, timeout)
        events = await self._poll(
            f"{label}_EVENT", I2C0_CONTROLLER_EVENTS, EVENTS_BUS_TIMEOUT, True
        )
        await ClockCycles(cocotb.top.clk_periph_i, SETTLE_CYCLES)
        pads = self._pads()
        status = await self.csr_read(f"{label}_HALTED_STATUS", I2C0_STATUS)
        intr = await self.csr_read(f"{label}_HALTED_INTR", I2C0_INTR_STATE)
        assert pads == (1, 1), f"{label}: (SCL, SDA) read {pads} after the bus timeout"
        assert status & I2C_STATUS_HOSTIDLE and intr & INTR_CONTROLLER_HALT, (
            f"{label}: STATUS=0x{status:08x} INTR_STATE=0x{intr:08x}; the bus timeout must "
            f"leave the controller idle and halted"
        )
        await self.csr_write(f"{label}_TIMEOUT_OFF", I2C0_TIMEOUT_CTRL, 0)
        await self.csr_write(f"{label}_FMTRST", I2C0_FIFO_CTRL, I2C_FIFO_CTRL_FMTRST)
        await self.csr_write(f"{label}_EVENT_W1C", I2C0_CONTROLLER_EVENTS, EVENTS_BUS_TIMEOUT)
        level = await self._rx_level(label)
        drained = await self._drain(label, level)
        assert drained == pattern[:level], (
            f"{label}: the {level} bytes left in the receive FIFO are {drained.hex()}, not "
            f"the first {level} read, {pattern[:level].hex()}"
        )
        await self._clear_intr(label)
        stops = self.slave.stops
        await self._queue_read(label + "_NEXT", 0x40, ((RECOVERY_READ, I2C_FDATA_STOP),))
        await self._wait_hostidle(label + "_NEXT")
        got = await self._drain(label + "_NEXT", RECOVERY_READ)
        after = await self.csr_read(f"{label}_NEXT_EVENTS", I2C0_CONTROLLER_EVENTS)
        want = self.slave.read_mem(0x40, RECOVERY_READ)
        assert got == want and after == 0 and self.slave.stops == stops + 1, (
            f"{label}: the transaction after the bus timeout read {got.hex()} (want "
            f"{want.hex()}), CONTROLLER_EVENTS=0x{after:08x}, "
            f"{self.slave.stops - stops} STOPs"
        )
        cocotb.log.info(
            "CHK-I2C-CTRL-RX-HOLD-BUS-TIMEOUT: TIMEOUT_CTRL in bus mode with VAL=%d ended a "
            "hold with CONTROLLER_EVENTS=0x%08x (BUS_TIMEOUT), SCL and SDA released, STATUS "
            "HOSTIDLE=1 and INTR_STATE.CONTROLLER_HALT set; after FMTRST, the event's written "
            "one and a drain of the %d bytes read before the hold, a %d-byte read completed "
            "with one STOP",
            BUS_TIMEOUT_CYCLES,
            events,
            level,
            RECOVERY_READ,
        )

    async def _hold_disable_leg(self) -> None:
        assert self.slave is not None
        label = "HOLD_DISABLE"
        count = self.rx_depth + 8
        await self._enable_host(label, timing0=FAST_TIMING0)
        await self._clear_intr(label)
        pattern = _pattern(0x3D, count)
        self.slave.write_mem(0, pattern)
        read_acks = self.slave.read_acks
        await self._queue_read(label, 0, ((count, 0),))
        watch, _, _ = await self._hold_frozen(label)
        await self.csr_write(f"{label}_CMDC_CLR", I2C0_INTR_STATE, INTR_CMD_COMPLETE)
        cleared = await self.csr_read(f"{label}_CMDC_CLEARED", I2C0_INTR_STATE)
        assert not cleared & INTR_CMD_COMPLETE, (
            f"{label}: INTR_STATE.CMD_COMPLETE did not clear during the hold (0x{cleared:08x})"
        )
        stops = self.slave.stops
        acks = _SdaAtSclRise()
        await self.csr_write(f"{label}_CLEAR_ENABLE", I2C0_CTRL, 0)
        await self._wait_hostidle(label)
        await ClockCycles(cocotb.top.clk_periph_i, SETTLE_CYCLES)
        watch.stop()
        acks.stop()
        pads = self._pads()
        intr = await self.csr_read(f"{label}_END_INTR", I2C0_INTR_STATE)
        level = await self._rx_level(label)
        assert watch.stops == 1 and self.slave.stops == stops + 1 and watch.rises == 2, (
            f"{label}: after the clear {watch.rises} SCL rises and {watch.stops} STOPs reached "
            f"the pads and the target counted {self.slave.stops - stops}; the held byte's "
            f"acknowledge clock and the controller's own STOP were expected, and nothing after"
        )
        assert acks.levels[:1] == [1] and self.slave.read_acks - read_acks == self.rx_depth, (
            f"{label}: SDA read {acks.levels} at the SCL rises after the clear and the target "
            f"saw {self.slave.read_acks - read_acks} read bytes acknowledged; the {self.rx_depth} "
            f"bytes in the RX FIFO are acknowledged and the held byte is NACKed"
        )
        assert intr & INTR_RX_OVERFLOW and level == self.rx_depth and pads == (1, 1), (
            f"{label}: INTR_STATE=0x{intr:08x}, RXLVL={level}, (SCL, SDA)={pads}; the held "
            f"byte is dropped with RX_OVERFLOW, the RX FIFO stays full and both lines are "
            f"released"
        )
        assert intr & INTR_CMD_COMPLETE, (
            f"{label}: INTR_STATE=0x{intr:08x}; the STOP the controller drives after the clear "
            f"raises CMD_COMPLETE, which was cleared during the hold"
        )
        await self.csr_write(f"{label}_FIFO_RST", I2C0_FIFO_CTRL, I2C_FIFO_CTRL_RXRST_FMTRST)
        cocotb.log.info(
            "CHK-I2C-CTRL-RX-HOLD-DISABLE: CTRL.ENABLEHOST cleared during a hold of a %d-byte "
            "read entry without FDATA.STOP dropped the held byte with INTR_STATE.RX_OVERFLOW, "
            "NACKed it and drove one STOP with INTR_STATE.CMD_COMPLETE and no SCL rise after "
            "it; the %d bytes already in the RX FIFO stayed and both lines were released",
            count,
            self.rx_depth,
        )

    async def body(self) -> None:
        await self.prove_dut_i2c0_pins()
        cg = await self.csr_read("CLOCK_GATE_CONTROL", CLOCK_GATE_CONTROL)
        await self.csr_write("CLOCK_GATE_UNGATE_I2C", CLOCK_GATE_CONTROL, cg & ~I2C_CG_EN)
        await self.csr_write("I2C0_WRAP_HOST", I2C0_WRAP_CTRL, I2C_WRAP_ENABLE_CONTROLLER)
        await self.wait_i2c0_lsio_ready("I2C0_RX_HOLD")
        self.slave = SmcI2cEepromSlave(addr=EEPROM_ADDR, name="smc_i2c0_rx_hold_eeprom")
        await Timer(1, unit="us")

        await self._hold_leg()
        await self._last_byte_leg()
        await self._rcont_leg()
        await self._stretch_timeout_leg()
        await self._bus_timeout_leg()
        await self._hold_disable_leg()
