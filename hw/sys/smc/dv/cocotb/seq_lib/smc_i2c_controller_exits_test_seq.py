# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A read that continues past its last byte, and a NACK left unhandled.

Two endings of an I2C controller transaction:

* **A read that continues.** When the last byte of a read carries no STOP, the
  controller goes back to the format FIFO for the next entry instead of
  stopping, which is the only way it leaves the read acknowledge into
  `POP_FMT_FIFO`. The entries behind it write a byte whose place at the target
  holds the complement when the leg starts, on every instance.
* **A NACK left unhandled.** `i2c.rdl` describes `HOST_NACK_HANDLER_TIMEOUT`
  as the limit on how long software may leave the controller halted on an
  unexpected NACK; past it the controller raises
  `CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT` as well.

The last leg is also where `CONTROLLER_EVENTS` is checked as a register rather
than as a flag. Its fields clear on a written one, so two writes that must
*not* clear them are made first: a word of zeros over a set bit, and a word
with ones only in the events that are not set. The bit is read back set after
each, and only a written one clears it.

The bench EEPROM target answers the first leg; the second addresses a device
that is not there.

The controller's third ending, the automatic stop it makes when
`CTRL.ENABLEHOST` is cleared with a transaction still open, is driven on I2C0
by `smc_i2c_controller_disable_stop_test`. This leaf adds the clear that lands
after SCL has been released for a repeated START ("Clearing CTRL.ENABLEHOST" in
`hw/ip/i2c/doc/index.adoc`: it "lets that SCL high period end, so the bus sees
one more clock with SDA high before the STOP"), on each of the three instances.

`+smc_i2c_shared_bus` puts I2C0, I2C1 and I2C2 on one open-drain bus, so the
same legs run with I2C1 and then I2C2 as the controller: the read that
continues, the clear before a repeated START and the clear inside and after a
read address. On those two instances a second controller on the bus also gives
a START inside the bus free time that follows its own STOP. `i2c.rdl`,
`TIMING4.T_BUF`, has a controller with `CTRL.MULTI_CONTROLLER_MONITOR_EN` wait
that time after every STOP, so an entry queued on the instance stays queued
until the wait after the second STOP has run.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, Timer

from .smc_addr_map import I2C_CG_EN, smc_indexed_addr
from .smc_i2c_controller_disable_stop_test_seq import (
    EEPROM_WRITE,
    I2C0_HOST_FIFO_STATUS,
    LEG_OFFSET,
    PRE_START_TSU_STA,
    READ_SETUP_ENTRIES,
    TSU_STO,
    _PadWatch,
    smc_i2c_controller_disable_stop_test_seq,
)
from .smc_i2c_field_masks import (
    I2C_CTRL_MULTI_CONTROLLER_MONITOR_EN,
    I2C_HOST_FIFO_STATUS_FMTLVL_BM,
)
from .smc_i2c_master_target_test_seq import (
    CLOCK_GATE_CONTROL,
    I2C0_CONTROLLER_EVENTS,
    I2C0_CTRL,
    I2C0_FDATA,
    I2C0_FIFO_CTRL,
    I2C0_OVRD,
    I2C0_RDATA,
    I2C0_STATUS,
    I2C0_TIMING0,
    I2C0_TIMING1,
    I2C0_TIMING2,
    I2C0_TIMING3,
    I2C0_TIMING4,
    I2C0_WRAP_CTRL,
    I2C_CONTROLLER_EVENTS_ALL,
    I2C_CTRL_ENABLEHOST,
    I2C_FDATA_READB,
    I2C_FDATA_START,
    I2C_FDATA_STOP,
    I2C_FIFO_CTRL_RXRST_FMTRST,
    I2C_OVRD_OFF,
    I2C_STATUS_HOSTIDLE,
    I2C_WRAP_ENABLE_CONTROLLER,
    _fdata,
    _i2c_u32,
    _pack_timing0,
    _pack_timing1,
    _pack_timing2,
    _pack_timing3,
    _pack_timing4,
)
from .smc_i2c_protocol_vip import SmcI2cEepromSlave, SmcI2cMasterVip, SmcI2cVipError

EEPROM_ADDR = 0x50
#: An address no device on the bench bus answers.
ABSENT_ADDR = 0x51
EEPROM_OFFSET = 0x60
READ_BACK_BYTE = 0xC3
WRITE_BYTE = 0xD4
#: What the target holds before the write of `WRITE_BYTE`: every bit differs. The target is shared
#: by the three instances, so without it the byte one instance wrote would pass for the next.
WRITE_BYTE_BEFORE = WRITE_BYTE ^ 0xFF

I2C0_HOST_NACK_HANDLER_TIMEOUT = smc_indexed_addr(
    "SMC_TOP_SMC_I2C_WRAP_I2C_HOST_NACK_HANDLER_TIMEOUT_BASE_ADDR", 0
)

EVENTS_NACK = _i2c_u32("I2C__CONTROLLER_EVENTS__NACK_bm")
FDATA_RCONT = _i2c_u32("I2C__FDATA__RCONT_bm")
STATUS_RXEMPTY = _i2c_u32("I2C__STATUS__RXEMPTY_bm")
#: A read count of zero in `FDATA.FBYTE` asks for 256 bytes (`i2c.rdl`), one more
#: than any nonzero count can express, and four times the depth of the
#: controller's receive FIFO, so software has to drain while it runs.
FULL_READ_BYTES = 256
#: Read lengths for the read that continues across two format entries: the
#: first entry's last byte is acknowledged because it carries `RCONT`.
RCONT_FIRST = 2
RCONT_SECOND = 1
#: A controller bit period short enough that the 256-byte read costs a few
#: hundred microseconds of simulation. The bench target samples on the SMC
#: clock, far faster than this.
FAST_TIMING0 = (4, 6)
EVENTS_UNHANDLED_NACK_TIMEOUT = _i2c_u32("I2C__CONTROLLER_EVENTS__UNHANDLED_NACK_TIMEOUT_bm")
NACK_TIMEOUT_VAL = _i2c_u32("I2C__HOST_NACK_HANDLER_TIMEOUT__VAL_bm")
NACK_TIMEOUT_EN = _i2c_u32("I2C__HOST_NACK_HANDLER_TIMEOUT__EN_bm")

#: Cycles of the controller's own clock that software is given to handle a
#: NACK. Short, so the leg does not wait on it.
NACK_HANDLER_CYCLES = 256

#: I2C instances, and the ones that repeat the I2C0 endings as the controller.
INSTANCES = (0, 1, 2)
REPEAT_INSTANCES = (1, 2)
I2C0_WINDOW = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_INTR_STATE_BASE_ADDR", 0)
I2C_STRIDE = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_INTR_STATE_BASE_ADDR", 1) - I2C0_WINDOW
I2C_WRAP_STRIDE = (
    smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_CTRL_REGS_I2C_CTRL_BASE_ADDR", 1) - I2C0_WRAP_CTRL
)
I2C0_HOST_TIMEOUT_CTRL = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_HOST_TIMEOUT_CTRL_BASE_ADDR", 0)
#: The second controller of the bus-retaken leg. At this rate its longest quiet SCL high,
#: 500 controller clocks, is far below RETAKE_HOST_TIMEOUT, and it gives its second START
#: 250 controller clocks after its first STOP, far inside RETAKE_TBUF.
RETAKE_SPEED = 400_000
RETAKE_TBUF = 4000
RETAKE_HOST_TIMEOUT = 3000
RETAKE_BYTES = (0x21, 0x42)
RETAKE_HOST_BYTE = 0x84
RETAKE_WAIT_CYCLES = 100_000

POLL_CYCLES = 200
IDLE_POLLS = 2000
EVENT_POLLS = 2000


class smc_i2c_controller_exits_test_seq(smc_i2c_controller_disable_stop_test_seq):
    """A read that continues, a NACK left unhandled, and the endings of I2C1 and I2C2.

    Every leg addresses the I2C0 registers; an access goes to the same register of
    instance ``host``.
    """

    def __init__(self, name: str = "smc_i2c_controller_exits_test_seq") -> None:
        super().__init__(name)
        self.host = 0
        self.restart_setup: list[int] = []
        self.endings: list[int] = []
        self.retaken: list[tuple[int, int]] = []
        self.retained: list[str] = []
        self.rcont = b""
        self.full_read = 0

    def _host_name(self, name: str) -> str:
        return f"I2C{self.host}_{name}" if self.host else name

    def _on_host(self, addr: int) -> int:
        """The address on instance ``host`` of an I2C0 register; other addresses pass through."""
        if addr == I2C0_WRAP_CTRL:
            return addr + self.host * I2C_WRAP_STRIDE
        if I2C0_WINDOW <= addr < I2C0_WINDOW + I2C_STRIDE:
            return addr + self.host * I2C_STRIDE
        return addr

    async def csr_read(
        self, name: str, addr: int, expected: int | None = None, length: int = 4, prot: int = 0
    ) -> int:
        return await super().csr_read(
            self._host_name(name), self._on_host(addr), expected, length, prot
        )

    async def csr_write(
        self, name: str, addr: int, data: int, length: int = 4, prot: int = 0
    ) -> None:
        await super().csr_write(self._host_name(name), self._on_host(addr), data, length, prot)

    async def _wait_hostidle(self, label: str, polls: int = IDLE_POLLS) -> int:
        for _ in range(polls):
            status = await self.csr_read(f"{label}_IDLE", I2C0_STATUS)
            if status & I2C_STATUS_HOSTIDLE:
                return status
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        events = await self.csr_read(f"{label}_EVENTS", I2C0_CONTROLLER_EVENTS)
        raise AssertionError(
            f"{label}: I2C{self.host}: the controller never returned to idle "
            f"(CONTROLLER_EVENTS=0x{events:08x})"
        )

    async def _wait_busy(self, label: str) -> None:
        for _ in range(IDLE_POLLS):
            status = await self.csr_read(f"{label}_BUSY", I2C0_STATUS)
            if not status & I2C_STATUS_HOSTIDLE:
                return
            await ClockCycles(cocotb.top.clk_smc_i, 20)
        raise AssertionError(f"{label}: the controller never left idle after the queue")

    async def _enable_host(
        self, label: str, nack_timeout: bool = False, timing0: tuple[int, int] = (0x1A, 0x32)
    ) -> None:
        await self.csr_write(f"{label}_DISABLE", I2C0_CTRL, 0)
        await self.csr_write(f"{label}_OVRD_OFF", I2C0_OVRD, I2C_OVRD_OFF)
        await self.csr_write(f"{label}_TIMING0", I2C0_TIMING0, _pack_timing0(*timing0))
        await self.csr_write(f"{label}_TIMING1", I2C0_TIMING1, _pack_timing1(2, 2))
        await self.csr_write(f"{label}_TIMING2", I2C0_TIMING2, _pack_timing2(5, 4))
        await self.csr_write(f"{label}_TIMING3", I2C0_TIMING3, _pack_timing3(2, 5))
        await self.csr_write(f"{label}_TIMING4", I2C0_TIMING4, _pack_timing4(4, 5))
        await self.csr_write(f"{label}_FIFO_RST", I2C0_FIFO_CTRL, I2C_FIFO_CTRL_RXRST_FMTRST)
        want = (NACK_TIMEOUT_EN | NACK_HANDLER_CYCLES) if nack_timeout else 0
        await self.csr_write(f"{label}_NACK_TIMEOUT", I2C0_HOST_NACK_HANDLER_TIMEOUT, want)
        await self.csr_read(
            f"{label}_NACK_TIMEOUT_RB", I2C0_HOST_NACK_HANDLER_TIMEOUT, expected=want
        )
        await self.csr_write(
            f"{label}_EVENTS_CLR", I2C0_CONTROLLER_EVENTS, I2C_CONTROLLER_EVENTS_ALL
        )
        events = await self.csr_read(f"{label}_EVENTS_ENTRY", I2C0_CONTROLLER_EVENTS)
        assert events == 0, f"{label}: CONTROLLER_EVENTS reads 0x{events:08x} before the leg starts"
        await self.csr_write(f"{label}_ENABLEHOST", I2C0_CTRL, I2C_CTRL_ENABLEHOST)
        await ClockCycles(cocotb.top.clk_smc_i, 20)

    async def _read_continues_leg(self) -> None:
        """A read whose last byte carries no STOP, followed by another entry."""
        label = "READCONT"
        await self._enable_host(label)
        self.slave.write_mem(EEPROM_OFFSET, bytes([READ_BACK_BYTE, WRITE_BYTE_BEFORE]))
        stops = self.slave.stops
        await self.csr_write(
            f"{label}_ADDR_W", I2C0_FDATA, _fdata(EEPROM_ADDR << 1, I2C_FDATA_START)
        )
        await self.csr_write(f"{label}_OFFSET", I2C0_FDATA, _fdata(EEPROM_OFFSET))
        await self.csr_write(
            f"{label}_ADDR_R", I2C0_FDATA, _fdata((EEPROM_ADDR << 1) | 1, I2C_FDATA_START)
        )
        # No STOP on the read: the controller has to return to the format FIFO
        # for the entries that follow.
        await self.csr_write(f"{label}_READ", I2C0_FDATA, _fdata(1, I2C_FDATA_READB))
        await self.csr_write(
            f"{label}_ADDR_W2", I2C0_FDATA, _fdata(EEPROM_ADDR << 1, I2C_FDATA_START)
        )
        await self.csr_write(f"{label}_OFFSET2", I2C0_FDATA, _fdata(EEPROM_OFFSET + 1))
        await self.csr_write(f"{label}_DATA", I2C0_FDATA, _fdata(WRITE_BYTE, I2C_FDATA_STOP))
        await self._wait_hostidle(label)

        got = await self.csr_read(f"{label}_RDATA", I2C0_RDATA)
        assert got & 0xFF == READ_BACK_BYTE, (
            f"{label}: the controller read back 0x{got & 0xFF:02x} where the target holds "
            f"0x{READ_BACK_BYTE:02x}"
        )
        wrote = self.slave.read_mem(EEPROM_OFFSET + 1, 1)
        assert wrote == bytes([WRITE_BYTE]), (
            f"{label}: I2C{self.host}: the entry queued after the read left 0x{wrote.hex()} at "
            f"the target, not 0x{WRITE_BYTE:02x} (0x{WRITE_BYTE_BEFORE:02x} before the leg); the "
            f"controller has to come back to the format FIFO for it"
        )
        assert self.slave.stops == stops + 1, (
            f"{label}: the target saw {self.slave.stops - stops} stops; the read carried none, "
            f"so the whole sequence is one transaction ending in the write's stop"
        )
        cocotb.log.info(
            "CHK-I2C-CTRL-READ-CONTINUES: on I2C%d a read whose last byte carried no stop "
            "returned to the format FIFO instead of stopping: the byte read back was 0x%02x, the "
            "entry queued behind it changed the target's byte from 0x%02x to 0x%02x, and the "
            "target saw a single stop",
            self.host,
            READ_BACK_BYTE,
            WRITE_BYTE_BEFORE,
            WRITE_BYTE,
        )

    async def _read_continue_leg(self) -> None:
        """A read split across two format entries, the first carrying RCONT."""
        label = "RCONT"
        await self._enable_host(label)
        pattern = bytes((0xE0 + i) & 0xFF for i in range(RCONT_FIRST + RCONT_SECOND))
        self.slave.write_mem(EEPROM_OFFSET + 8, pattern)
        starts, stops = self.slave.starts, self.slave.stops
        await self.csr_write(
            f"{label}_ADDR_W", I2C0_FDATA, _fdata(EEPROM_ADDR << 1, I2C_FDATA_START)
        )
        await self.csr_write(f"{label}_OFFSET", I2C0_FDATA, _fdata(EEPROM_OFFSET + 8))
        await self.csr_write(
            f"{label}_ADDR_R", I2C0_FDATA, _fdata((EEPROM_ADDR << 1) | 1, I2C_FDATA_START)
        )
        await self.csr_write(
            f"{label}_READ1", I2C0_FDATA, _fdata(RCONT_FIRST, I2C_FDATA_READB | FDATA_RCONT)
        )
        await self.csr_write(
            f"{label}_READ2", I2C0_FDATA, _fdata(RCONT_SECOND, I2C_FDATA_READB | I2C_FDATA_STOP)
        )
        await self._wait_hostidle(label)
        got = bytes(
            [
                (await self.csr_read(f"{label}_RDATA{i}", I2C0_RDATA)) & 0xFF
                for i in range(RCONT_FIRST + RCONT_SECOND)
            ]
        )
        assert got == pattern, (
            f"{label}: the read split across two format entries returned {got.hex()}, not "
            f"the {pattern.hex()} the target holds; RCONT makes the controller acknowledge the "
            f"first entry's last byte and carry on reading"
        )
        assert self.slave.starts == starts + 2 and self.slave.stops == stops + 1, (
            f"{label}: the target saw {self.slave.starts - starts} starts and "
            f"{self.slave.stops - stops} stops; the write, the restart and the continued read "
            f"are one transaction"
        )
        self.rcont = got

    async def _full_read_leg(self) -> None:
        """A read count of zero reads 256 bytes."""
        label = "READ256"
        await self._enable_host(label, timing0=FAST_TIMING0)
        pattern = bytes((0x3C + 7 * i) & 0xFF for i in range(FULL_READ_BYTES))
        self.slave.write_mem(0, pattern)
        await self.csr_write(
            f"{label}_ADDR_W", I2C0_FDATA, _fdata(EEPROM_ADDR << 1, I2C_FDATA_START)
        )
        await self.csr_write(f"{label}_OFFSET", I2C0_FDATA, _fdata(0))
        await self.csr_write(
            f"{label}_ADDR_R", I2C0_FDATA, _fdata((EEPROM_ADDR << 1) | 1, I2C_FDATA_START)
        )
        await self.csr_write(
            f"{label}_READ", I2C0_FDATA, _fdata(0, I2C_FDATA_READB | I2C_FDATA_STOP)
        )
        got = bytearray()
        for _ in range(IDLE_POLLS * 8):
            status = await self.csr_read(f"{label}_STATUS", I2C0_STATUS)
            if not status & STATUS_RXEMPTY:
                got.append((await self.csr_read(f"{label}_RDATA", I2C0_RDATA)) & 0xFF)
                continue
            if status & I2C_STATUS_HOSTIDLE and len(got) >= FULL_READ_BYTES:
                break
            if status & I2C_STATUS_HOSTIDLE:
                # Idle with the receive FIFO empty: the read has ended.
                break
            await ClockCycles(cocotb.top.clk_smc_i, 10)
        events = await self.csr_read(f"{label}_EVENTS", I2C0_CONTROLLER_EVENTS)
        assert len(got) == FULL_READ_BYTES, (
            f"{label}: a read with a count of zero returned {len(got)} bytes, not "
            f"{FULL_READ_BYTES} (CONTROLLER_EVENTS=0x{events:08x})"
        )
        assert bytes(got) == pattern, (
            f"{label}: the 256 bytes read back differ from the target's memory; first "
            f"difference at {next(i for i, (a, b) in enumerate(zip(got, pattern)) if a != b)}"
        )
        self.full_read = len(got)

    async def _retain_checks(self, label: str, bit: int, name: str) -> None:
        """A set event must survive both writes that are not a written one."""
        zero = await self.csr_read(f"{label}_{name}_BEFORE", I2C0_CONTROLLER_EVENTS)
        assert zero & bit, f"{label}: {name} is not set before the retain checks (0x{zero:08x})"
        await self.csr_write(f"{label}_{name}_ZERO", I2C0_CONTROLLER_EVENTS, 0)
        after_zero = await self.csr_read(f"{label}_{name}_AFTER_ZERO", I2C0_CONTROLLER_EVENTS)
        assert after_zero & bit, (
            f"{label}: {name} cleared on a word of zeros (0x{after_zero:08x}); the field "
            f"clears on a written one"
        )
        others = I2C_CONTROLLER_EVENTS_ALL & ~after_zero
        assert others, f"{label}: every event is set, so no other event can take a one"
        await self.csr_write(f"{label}_{name}_OTHERS", I2C0_CONTROLLER_EVENTS, others)
        after_others = await self.csr_read(f"{label}_{name}_AFTER_OTHERS", I2C0_CONTROLLER_EVENTS)
        assert after_others & bit, (
            f"{label}: {name} cleared on a word with ones only in the other events "
            f"(0x{others:08x}, read 0x{after_others:08x})"
        )
        await self.csr_write(f"{label}_{name}_CLEAR", I2C0_CONTROLLER_EVENTS, bit)
        cleared = await self.csr_read(f"{label}_{name}_CLEARED", I2C0_CONTROLLER_EVENTS)
        assert cleared & bit == 0, f"{label}: {name} survived a written one (0x{cleared:08x})"
        self.retained.append(name)

    async def _unhandled_nack_leg(self) -> None:
        """A NACK software does not clear must raise the handler timeout too."""
        label = "NACKTIMEOUT"
        await self._enable_host(label, nack_timeout=True)
        await self.csr_write(f"{label}_ADDR", I2C0_FDATA, _fdata(ABSENT_ADDR << 1, I2C_FDATA_START))
        await self.csr_write(f"{label}_DATA", I2C0_FDATA, _fdata(WRITE_BYTE, I2C_FDATA_STOP))

        events = 0
        for _ in range(EVENT_POLLS):
            events = await self.csr_read(f"{label}_EVENTS", I2C0_CONTROLLER_EVENTS)
            if events & EVENTS_NACK:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(
                f"{label}: CONTROLLER_EVENTS.NACK never set for a write to an address no "
                f"device answers (0x{events:08x})"
            )

        for _ in range(EVENT_POLLS):
            events = await self.csr_read(f"{label}_EVENTS_TIMEOUT", I2C0_CONTROLLER_EVENTS)
            if events & EVENTS_UNHANDLED_NACK_TIMEOUT:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(
                f"{label}: CONTROLLER_EVENTS.UNHANDLED_NACK_TIMEOUT never set although the "
                f"NACK was left unhandled for far longer than the {NACK_HANDLER_CYCLES} "
                f"cycles programmed (0x{events:08x})"
            )
        cocotb.log.info(
            "CHK-I2C-CTRL-NACK-TIMEOUT: a write to an address no device answers halted the "
            "controller with CONTROLLER_EVENTS.NACK, and leaving it unhandled past the %d "
            "cycles programmed in HOST_NACK_HANDLER_TIMEOUT raised UNHANDLED_NACK_TIMEOUT "
            "beside it (CONTROLLER_EVENTS=0x%08x)",
            NACK_HANDLER_CYCLES,
            events,
        )

        await self._retain_checks(label, EVENTS_UNHANDLED_NACK_TIMEOUT, "UNHANDLED_NACK_TIMEOUT")
        await self._retain_checks(label, EVENTS_NACK, "NACK")
        cocotb.log.info(
            "CHK-I2C-CTRL-EVENTS-RETAIN: each of %s survived a word of zeros written over it "
            "and a word with ones only in the events that were not set, and cleared on a "
            "written one",
            " and ".join(self.retained),
        )
        await self.csr_write(
            f"{label}_EVENTS_CLR_FINAL", I2C0_CONTROLLER_EVENTS, I2C_CONTROLLER_EVENTS_ALL
        )
        await self._wait_hostidle(label)

    async def _restart_setup_leg(self) -> None:
        """Clear with SCL released for a repeated START, before SDA falls."""
        assert self.slave is not None
        label = "RESTART_SETUP"
        self.slave.write_mem(LEG_OFFSET, b"\x00")
        starts, stops, read_acks = self.slave.starts, self.slave.stops, self.slave.read_acks
        watch = await self._start_transfer(
            label,
            (*READ_SETUP_ENTRIES, _fdata(1, I2C_FDATA_READB | I2C_FDATA_STOP)),
            tsu_sta=PRE_START_TSU_STA,
        )
        # Rises 1 to 18 clock the address and offset bytes; rise 19 is the repeated START's.
        await self._clear_at_rise(label, watch, 19)
        setup_rise = watch.rise_cycles[18]
        assert not [c for c in watch.sda_fall_cycles if c > setup_rise], (
            f"{label}: placement missed: SDA fell at {watch.sda_fall_cycles}, after SCL was "
            f"released for the repeated START at cycle {setup_rise}, before the clear completed"
        )
        end = await self._leg_end(label, watch, starts, stops, read_acks)
        self._expect_stop(label, end, 20)
        got = (end.target_starts, end.fmt_level, end.rx_data, end.events)
        assert got == (1, 2, b"", 0), (
            f"{label}: I2C{self.host}: the target saw {got[0]} STARTs, FMTLVL={got[1]}, RX FIFO "
            f"{got[2].hex()}, CONTROLLER_EVENTS=0x{got[3]:08x}; the repeated START is not issued "
            f"and the read entries stay"
        )
        await self._recover(label)
        self.restart_setup.append(self.host)

    async def _bus_retaken_leg(self) -> None:
        """Another controller gives a START inside the bus free time after its own STOP."""
        assert self.slave is not None
        label = "BUS_RETAKEN"
        await self._configure(label)
        await self.csr_write(f"{label}_TIMING4", I2C0_TIMING4, _pack_timing4(TSU_STO, RETAKE_TBUF))
        await self.csr_write(f"{label}_HOST_TIMEOUT", I2C0_HOST_TIMEOUT_CTRL, RETAKE_HOST_TIMEOUT)
        await self.csr_write(
            f"{label}_ENABLEHOST",
            I2C0_CTRL,
            I2C_CTRL_ENABLEHOST | I2C_CTRL_MULTI_CONTROLLER_MONITOR_EN,
        )
        # The monitor starts in Bus Busy and counts HOST_TIMEOUT_CTRL to Bus Free.
        await ClockCycles(cocotb.top.clk_periph_i, 2 * RETAKE_HOST_TIMEOUT)
        self.slave.write_mem(LEG_OFFSET, b"\x00\x00\x00")
        starts, stops = self.slave.starts, self.slave.stops
        watch = _PadWatch()
        other = SmcI2cMasterVip(speed=RETAKE_SPEED, name="smc_i2c_other_controller")

        async def _two_writes() -> str:
            try:
                for offset, data in enumerate(RETAKE_BYTES):
                    await other.write(EEPROM_ADDR, bytes([LEG_OFFSET + offset, data]))
            except SmcI2cVipError as exc:
                return str(exc)
            return ""

        writes = cocotb.start_soon(_two_writes())
        await self._wait_rise(label, watch, 2)
        for index, word in enumerate(
            (
                _fdata(EEPROM_WRITE, I2C_FDATA_START),
                _fdata(LEG_OFFSET + 2),
                _fdata(RETAKE_HOST_BYTE, I2C_FDATA_STOP),
            )
        ):
            await self.csr_write(f"{label}_FDATA{index}", I2C0_FDATA, word)
        assert watch.stops == 0, (
            f"{label}: placement missed: the entries are meant to be queued inside the other "
            f"controller's first write, and its STOP is already on the pads"
        )
        error = await writes
        fifo_status = await self.csr_read(f"{label}_FIFO_STATUS", I2C0_HOST_FIFO_STATUS)
        queued = fifo_status & I2C_HOST_FIFO_STATUS_FMTLVL_BM
        got = (error, self.slave.starts - starts, self.slave.stops - stops, queued)
        assert got == ("", 2, 2, 3), (
            f"{label}: I2C{self.host}: other controller error {got[0]!r}, {got[1]} STARTs and "
            f"{got[2]} STOPs at the target, FMTLVL={got[3]}; the second START came inside the "
            f"bus free time of the first STOP, so the bus is not free and the instance keeps "
            f"its three entries until both writes have ended"
        )
        for _ in range(RETAKE_WAIT_CYCLES):
            if watch.stops == 3:
                break
            await ClockCycles(cocotb.top.clk_periph_i, 1)
        await self._wait_hostidle(label)
        watch.stop()
        events = await self.csr_read(f"{label}_EVENTS", I2C0_CONTROLLER_EVENTS)
        held = self.slave.read_mem(LEG_OFFSET, 3)
        want = bytes((*RETAKE_BYTES, RETAKE_HOST_BYTE))
        got_end = (watch.starts, watch.stops, held, events)
        assert got_end == (3, 3, want, 0), (
            f"{label}: I2C{self.host}: {watch.starts} STARTs and {watch.stops} STOPs on the pads, "
            f"target memory {held.hex()} (want {want.hex()}), CONTROLLER_EVENTS=0x{events:08x}; "
            f"the queued write follows the other controller's two writes"
        )
        free = min(c for c in watch.sda_fall_cycles if c > watch.stop_cycles[1])
        gap = free - watch.stop_cycles[1]
        assert gap >= RETAKE_TBUF, (
            f"{label}: I2C{self.host}: START {gap} controller clocks after the second STOP, "
            f"inside TIMING4.T_BUF = {RETAKE_TBUF}"
        )
        await self.csr_write(f"{label}_HOST_TIMEOUT_OFF", I2C0_HOST_TIMEOUT_CTRL, 0)
        await self._recover(label)
        self.retaken.append((self.host, gap))

    async def _take_host(self, host: int) -> None:
        """Hand the bus to instance ``host``: the one before it is disabled and disconnected."""
        await self.csr_write("CTRL_OFF", I2C0_CTRL, 0)
        await self.csr_write("WRAP_OFF", I2C0_WRAP_CTRL, 0)
        self.host = host
        await self.csr_write("WRAP_HOST", I2C0_WRAP_CTRL, I2C_WRAP_ENABLE_CONTROLLER)
        await ClockCycles(cocotb.top.clk_periph_i, POLL_CYCLES)
        assert self._pads() == (1, 1), f"I2C{host}: the bus is not released before its legs"

    async def _repeat_endings(self) -> None:
        for host in REPEAT_INSTANCES:
            await self._take_host(host)
            cocotb.log.info("STEP I2C%d is the controller on the shared bus", host)
            await self._read_continues_leg()
            await self._restart_leg()
            await self._restart_setup_leg()
            await self._read_addr_leg()
            self.endings.append(host)
            await self._bus_retaken_leg()
        assert tuple(self.restart_setup) == INSTANCES, self.restart_setup
        assert tuple(self.endings) == REPEAT_INSTANCES, self.endings
        assert tuple(h for h, _ in self.retaken) == REPEAT_INSTANCES, self.retaken
        cocotb.log.info(
            "CHK-I2C-CTRL-RESTART-SETUP-CLEAR: on I2C%s, CTRL.ENABLEHOST cleared with SCL "
            "released for a repeated START and SDA still high let that SCL high end and drove "
            "one STOP on the next: 20 SCL rises, one START, both read entries kept",
            self.restart_setup,
        )
        cocotb.log.info(
            "CHK-I2C-CTRL-INSTANCE-ENDINGS: on I2C%s, a read whose last byte carried no stop "
            "went on with the entry behind it, a clear before a repeated START drove one STOP "
            "and no START, and a clear inside or after a read address read one byte, NACKed it "
            "and drove one STOP",
            self.endings,
        )
        cocotb.log.info(
            "CHK-I2C-CTRL-BUS-RETAKEN: with another controller's START inside TIMING4.T_BUF = "
            "%d of its own STOP, the queued write stayed queued through that second write and "
            "started after the second STOP; (instance, controller clocks after it) %s",
            RETAKE_TBUF,
            self.retaken,
        )

    async def body(self) -> None:
        await self.prove_dut_i2c0_pins()
        cg = await self.csr_read("CLOCK_GATE_CONTROL", CLOCK_GATE_CONTROL)
        await self.csr_write("CLOCK_GATE_UNGATE_I2C", CLOCK_GATE_CONTROL, cg & ~I2C_CG_EN)
        await self.csr_write("I2C0_WRAP_HOST", I2C0_WRAP_CTRL, I2C_WRAP_ENABLE_CONTROLLER)
        await self.wait_i2c0_lsio_ready("I2C0_CONTROLLER_EXITS")
        self.slave = SmcI2cEepromSlave(addr=EEPROM_ADDR, name="smc_i2c0_exits_eeprom")
        await Timer(1, unit="us")

        await self._read_continues_leg()
        await self._read_continue_leg()
        await self._full_read_leg()
        cocotb.log.info(
            "CHK-I2C-CTRL-READ-RCONT: a read split across two format entries, the first "
            "carrying RCONT, came back as one continuous read of %d bytes (%s) inside a single "
            "transaction: the controller acknowledged the first entry's last byte and carried "
            "on",
            len(self.rcont),
            self.rcont.hex(),
        )
        cocotb.log.info(
            "CHK-I2C-CTRL-READ-256: a read with a count of zero returned %d bytes, the whole "
            "of the target's memory in order, drained from a receive FIFO a quarter that deep",
            self.full_read,
        )
        await self._unhandled_nack_leg()
        await self._restart_setup_leg()
        await self._repeat_endings()
