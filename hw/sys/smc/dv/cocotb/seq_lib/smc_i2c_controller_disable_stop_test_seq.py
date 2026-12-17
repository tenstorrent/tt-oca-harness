# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The STOP the I2C0 controller makes on its own when its enable is cleared.

A controller that has started a transaction owns the bus until it gives a
STOP. The OpenTitan I2C theory of operation, which `hw/ip/i2c/doc/index.adoc`
adopts for controller behaviour, states what clearing `CTRL.ENABLEHOST` does
to an open transaction: software may "end the current transaction by setting
CTRL.ENABLEHOST to 1'b0", and "if a NACK handling timeout occurs or
CTRL.ENABLEHOST is cleared, then the FSM will halt again after the STOP
condition is sent. The STOP condition terminates the transaction, leaving the
FSM halted in the 'bus idle' state, with SDA and SCL released." Two open
transactions are driven to that STOP:

* **Parked.** The format FIFO runs dry without a STOP: `STATUS.FMTEMPTY` sets,
  `STATUS.HOSTIDLE` stays clear and the controller holds SCL low. Clearing
  the enable there must make the STOP.
* **Halted on a NACK.** The address nobody on the bench bus answers is NACKed.
  The theory of operation says the controller then "stops immediately
  following the (N)ACK bit's hold time after the SCL falling edge, and SCL
  remains asserted low", with `CONTROLLER_EVENTS.NACK` set and
  `INTR_STATE.CONTROLLER_HALT` raised. Clearing the enable there is the case
  the specification describes.

`INTR_STATE.CMD_COMPLETE` is raised only when the controller finishes a STOP or
a repeated START (`i2c.rdl`), so it is the register witness that the STOP was
the controller's; the bench target counts the STOP on the pads, and both pads
must read released afterwards.

The remaining legs clear the enable while a transfer is under way and grade it
against "Clearing CTRL.ENABLEHOST" in `hw/ip/i2c/doc/index.adoc`: inside a
written byte at three points, inside the entry that carries `FDATA.STOP`, just
after a NACKed address, inside a read byte with and without `FDATA.RCONT`,
inside a read address and parked after one with the target transmitting,
both again with the enable set back inside the byte the target then sends,
before the first START has begun, and before a repeated START has begun. Each
clear is placed at a pad or register event: an SCL rise counted from the leg's
START, the SCL fall after a counted rise, `CONTROLLER_EVENTS.NACK`,
`STATUS.FMTEMPTY`, or `STATUS.HOSTIDLE` reading 0. A leg placed on a pad edge
or a park fails as "placement missed" if the clear lands elsewhere. Every leg
then requires the STOP count, the SCL rise count, `INTR_STATE.CMD_COMPLETE` and the FIFO levels
the section gives, both pads released with no SCL rise after the STOP, no SCL
high pulse shorter than the programmed timing allows, and a clean write
afterwards that the bench target must hold.
"""

from __future__ import annotations

from typing import NamedTuple

import cocotb
from cocotb.triggers import ClockCycles, Timer

from .smc_addr_map import I2C_CG_EN, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_i2c_field_masks import (
    I2C_CONTROLLER_EVENTS_NACK,
    I2C_HOST_FIFO_STATUS_FMTLVL_BM,
    I2C_HOST_FIFO_STATUS_RXLVL_BM,
    I2C_HOST_FIFO_STATUS_RXLVL_BP,
    I2C_STATUS_FMTEMPTY,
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
from .smc_i2c_protocol_vip import SmcI2cEepromSlave

EEPROM_ADDR = 0x50
#: An address no device on the bench bus answers, so its acknowledge slot
#: carries a NACK and the controller halts.
ABSENT_ADDR = 0x51
EEPROM_OFFSET = 0x70
EEPROM_WRITE = EEPROM_ADDR << 1
EEPROM_READ = (EEPROM_ADDR << 1) | 1
#: Offset the mid-transfer legs write or read at, and the byte the closing
#: clean write leaves there.
LEG_OFFSET = 0x10
RECOVERY_BYTE = 0x5A
DATA_WRITE_ENTRIES = (
    _fdata(EEPROM_WRITE, I2C_FDATA_START),
    _fdata(LEG_OFFSET),
    _fdata(0x11),
    _fdata(0x22),
    _fdata(0x33, I2C_FDATA_STOP),
)
#: The byte the target sends in the read-address legs. Bit 7 is 0, so the target
#: holds SDA low until the controller clocks the byte out of it.
READ_ADDR_BYTE = b"\x5a"
READ_SETUP_ENTRIES = (
    _fdata(EEPROM_WRITE, I2C_FDATA_START),
    _fdata(LEG_OFFSET),
    _fdata(EEPROM_READ, I2C_FDATA_START),
)

I2C0_INTR_STATE = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_INTR_STATE_BASE_ADDR", 0)
I2C0_HOST_FIFO_STATUS = smc_indexed_addr("SMC_TOP_SMC_I2C_WRAP_I2C_HOST_FIFO_STATUS_BASE_ADDR", 0)
INTR_CMD_COMPLETE = _i2c_u32("I2C__INTR_STATE__CMD_COMPLETE_bm")
INTR_CONTROLLER_HALT = _i2c_u32("I2C__INTR_STATE__CONTROLLER_HALT_bm")
INTR_ALL = 0xFFFF_FFFF
FDATA_RCONT = _i2c_u32("I2C__FDATA__RCONT_bm")

# Controller timing, in controller clock cycles.
THIGH = 0x1A
TLOW = 0x32
TSU_STA = 5
TSU_STO = 4
#: The shortest SCL high the controller makes with the timing above: a pulse on
#: the pads shorter than this is a glitch.
MIN_SCL_HIGH = min(THIGH, TSU_STA, TSU_STO)
#: Long enough that a clear written once the controller leaves idle lands
#: inside the first START's setup, before either line moves.
PRE_START_TSU_STA = 2000
#: Long enough that a clear written after the SCL fall that ends the offset
#: byte's acknowledge lands before the repeated START's setup begins.
RESTART_TLOW = 2048

POLL_CYCLES = 100
IDLE_POLLS = 2000
PARK_SETTLE_CYCLES = 400
STOP_WAIT_CYCLES = 20_000
RISE_WAIT_CYCLES = 400_000


class _PadWatch:
    """Records SCL rises and falls, STARTs, STOPs, SDA falls and SCL high widths on `tb_i2c0_*`.

    Samples on the controller's clock, so cycle counts and widths are in the
    units of the `TIMING*` registers.
    """

    def __init__(self) -> None:
        self.cycle = 0
        self.rise_cycles: list[int] = []
        self.stop_cycles: list[int] = []
        self.sda_fall_cycles: list[int] = []
        self.scl_falls = 0
        self.starts = 0
        self.high_widths: list[int] = []
        self._task = cocotb.start_soon(self._run())

    @property
    def rises(self) -> int:
        return len(self.rise_cycles)

    @property
    def stops(self) -> int:
        return len(self.stop_cycles)

    async def _run(self) -> None:
        scl_pad = cocotb.top.tb_i2c0_scl
        sda_pad = cocotb.top.tb_i2c0_sda
        prev_scl = int(scl_pad.value)
        prev_sda = int(sda_pad.value)
        high_start: int | None = None
        while True:
            await ClockCycles(cocotb.top.clk_periph_i, 1)
            self.cycle += 1
            scl = int(scl_pad.value)
            sda = int(sda_pad.value)
            if scl and not prev_scl:
                self.rise_cycles.append(self.cycle)
                high_start = self.cycle
            if prev_scl and not scl:
                self.scl_falls += 1
                if high_start is not None:
                    self.high_widths.append(self.cycle - high_start)
                high_start = None
            if prev_sda and not sda:
                self.sda_fall_cycles.append(self.cycle)
                if scl and prev_scl:
                    self.starts += 1
            if scl and prev_scl and sda and not prev_sda:
                self.stop_cycles.append(self.cycle)
            prev_scl = scl
            prev_sda = sda

    def stop(self) -> None:
        self._task.cancel()


class _LegEnd(NamedTuple):
    """What a mid-transfer leg reads once the controller reports idle."""

    rises: int
    stops: int
    target_stops: int
    target_starts: int
    target_read_acks: int
    pads: tuple[int, int]
    fmt_level: int
    rx_data: bytes
    intr: int
    events: int


class smc_i2c_controller_disable_stop_test_seq(SmcCsrSeq):
    """Clear the enable with a transaction open: parked, halted on a NACK, and mid-transfer."""

    def __init__(self, name: str = "smc_i2c_controller_disable_stop_test_seq") -> None:
        super().__init__(name)
        self.slave: SmcI2cEepromSlave | None = None

    @staticmethod
    def _pads() -> tuple[int, int]:
        return int(cocotb.top.tb_i2c0_scl.value), int(cocotb.top.tb_i2c0_sda.value)

    async def _configure(self, label: str, tlow: int = TLOW, tsu_sta: int = TSU_STA) -> None:
        await self.csr_write(f"{label}_DISABLE", I2C0_CTRL, 0)
        await self.csr_write(f"{label}_OVRD_OFF", I2C0_OVRD, I2C_OVRD_OFF)
        await self.csr_write(f"{label}_TIMING0", I2C0_TIMING0, _pack_timing0(THIGH, tlow))
        await self.csr_write(f"{label}_TIMING1", I2C0_TIMING1, _pack_timing1(2, 2))
        await self.csr_write(f"{label}_TIMING2", I2C0_TIMING2, _pack_timing2(tsu_sta, 4))
        await self.csr_write(f"{label}_TIMING3", I2C0_TIMING3, _pack_timing3(2, 5))
        await self.csr_write(f"{label}_TIMING4", I2C0_TIMING4, _pack_timing4(TSU_STO, 5))
        await self.csr_write(f"{label}_FIFO_RST", I2C0_FIFO_CTRL, I2C_FIFO_CTRL_RXRST_FMTRST)
        await self.csr_write(
            f"{label}_EVENTS_CLR", I2C0_CONTROLLER_EVENTS, I2C_CONTROLLER_EVENTS_ALL
        )
        await self.csr_write(f"{label}_INTR_CLR", I2C0_INTR_STATE, INTR_ALL)
        intr = await self.csr_read(f"{label}_INTR_ENTRY", I2C0_INTR_STATE)
        assert intr & INTR_CMD_COMPLETE == 0, (
            f"{label}: INTR_STATE.CMD_COMPLETE is still set before the leg starts (0x{intr:08x})"
        )

    async def _poll_status(
        self, label: str, mask: int, message: str, want: bool = True, polls: int = IDLE_POLLS
    ) -> int:
        status = 0
        for _ in range(polls):
            status = await self.csr_read(f"{label}_STATUS", I2C0_STATUS)
            if bool(status & mask) == want:
                return status
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        raise AssertionError(f"{label}: {message} (STATUS=0x{status:08x})")

    async def _wait_hostidle(self, label: str, polls: int = IDLE_POLLS) -> int:
        return await self._poll_status(
            label,
            I2C_STATUS_HOSTIDLE,
            "STATUS.HOSTIDLE never set after the enable was cleared",
            polls=polls,
        )

    async def _wait_stop(self, watch: _PadWatch) -> bool:
        for _ in range(STOP_WAIT_CYCLES):
            if watch.stops > 0:
                return True
            await ClockCycles(cocotb.top.clk_smc_i, 1)
        return False

    async def _clear_enable_for_stop(self, label: str, where: str) -> None:
        """Clear `CTRL.ENABLEHOST` and require one controller STOP on the pads."""
        assert self.slave is not None
        intr = await self.csr_read(f"{label}_INTR_OPEN", I2C0_INTR_STATE)
        assert intr & INTR_CMD_COMPLETE == 0, (
            f"{label}: INTR_STATE.CMD_COMPLETE is set before any STOP (0x{intr:08x})"
        )
        stops_before = self.slave.stops
        watch = _PadWatch()
        await self.csr_write(f"{label}_CLEAR_ENABLE", I2C0_CTRL, 0)
        stopped = await self._wait_stop(watch)
        watch.stop()
        assert stopped, (
            f"{label}: no STOP appeared on the pads within {STOP_WAIT_CYCLES} cycles of "
            f"CTRL.ENABLEHOST being cleared with the controller {where}"
        )
        intr = await self.csr_read(f"{label}_INTR_STOP", I2C0_INTR_STATE)
        assert intr & INTR_CMD_COMPLETE, (
            f"{label}: a STOP appeared on the pads but INTR_STATE.CMD_COMPLETE is clear "
            f"(0x{intr:08x}); the STOP was not the controller's"
        )
        assert self.slave.stops == stops_before + 1, (
            f"{label}: the bench target counted {self.slave.stops - stops_before} STOPs "
            f"after the enable was cleared, not 1"
        )
        await ClockCycles(cocotb.top.clk_smc_i, PARK_SETTLE_CYCLES)
        assert self._pads() == (1, 1), (
            f"{label}: the pads read {self._pads()} after the STOP; SDA and SCL are released "
            f"once the STOP terminates the transaction"
        )

    async def _parked_leg(self) -> None:
        """Let the format FIFO run dry mid-transaction, then clear the enable."""
        label = "PARKED"
        await self._configure(label)
        await self.csr_write(f"{label}_ENABLEHOST", I2C0_CTRL, I2C_CTRL_ENABLEHOST)
        await self.csr_write(f"{label}_ADDR", I2C0_FDATA, _fdata(EEPROM_WRITE, I2C_FDATA_START))
        await self.csr_write(f"{label}_OFFSET", I2C0_FDATA, _fdata(EEPROM_OFFSET))
        await self._poll_status(label, I2C_STATUS_FMTEMPTY, "the format FIFO never drained")
        await ClockCycles(cocotb.top.clk_smc_i, PARK_SETTLE_CYCLES)
        status = await self.csr_read(f"{label}_PARKED_STATUS", I2C0_STATUS)
        assert not status & I2C_STATUS_HOSTIDLE, (
            f"{label}: STATUS.HOSTIDLE is set with the transaction still open "
            f"(0x{status:08x}); the controller is not parked"
        )
        scl, _ = self._pads()
        assert scl == 0, f"{label}: SCL is released while the controller is parked"
        await self._clear_enable_for_stop(label, "parked with its format FIFO empty")
        await self._wait_hostidle(label)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-IDLE: with the controller parked mid-transaction, "
            "holding SCL low with STATUS.FMTEMPTY set and STATUS.HOSTIDLE clear, clearing "
            "CTRL.ENABLEHOST made one STOP on the pads, raised INTR_STATE.CMD_COMPLETE, "
            "released both pads and returned the controller to idle"
        )

    async def _halted_leg(self) -> None:
        """Halt the controller on a NACKed address, then clear the enable."""
        label = "HALTED"
        await self._configure(label)
        await self.csr_write(f"{label}_ENABLEHOST", I2C0_CTRL, I2C_CTRL_ENABLEHOST)
        await self.csr_write(f"{label}_ADDR", I2C0_FDATA, _fdata(ABSENT_ADDR << 1, I2C_FDATA_START))
        await self.csr_write(f"{label}_OFFSET", I2C0_FDATA, _fdata(EEPROM_OFFSET))
        await self._wait_nack(label)
        await ClockCycles(cocotb.top.clk_smc_i, PARK_SETTLE_CYCLES)
        status = await self.csr_read(f"{label}_HALTED_STATUS", I2C0_STATUS)
        assert not status & I2C_STATUS_HOSTIDLE, (
            f"{label}: STATUS.HOSTIDLE is set while the controller is halted on the NACK "
            f"(0x{status:08x})"
        )
        assert not status & I2C_STATUS_FMTEMPTY, (
            f"{label}: the format FIFO is empty (0x{status:08x}); the halted controller still "
            f"holds the byte queued behind the address, so this is a halt and not a park"
        )
        intr = await self.csr_read(f"{label}_INTR_HALTED", I2C0_INTR_STATE)
        assert intr & INTR_CONTROLLER_HALT, (
            f"{label}: INTR_STATE.CONTROLLER_HALT is clear with CONTROLLER_EVENTS.NACK set "
            f"(0x{intr:08x})"
        )
        scl, _ = self._pads()
        assert scl == 0, f"{label}: SCL is released while the controller is halted on the NACK"
        await self._clear_enable_for_stop(label, "halted on a NACKed address")
        await self.csr_write(
            f"{label}_EVENTS_RELEASE", I2C0_CONTROLLER_EVENTS, I2C_CONTROLLER_EVENTS_ALL
        )
        await self.csr_write(f"{label}_FIFO_RST", I2C0_FIFO_CTRL, I2C_FIFO_CTRL_RXRST_FMTRST)
        await self._wait_hostidle(label)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-HALTED: with the controller halted on a NACKed "
            "address, holding SCL low with CONTROLLER_EVENTS.NACK set, STATUS.HOSTIDLE clear "
            "and a byte still queued, clearing CTRL.ENABLEHOST made one STOP on the pads, "
            "raised INTR_STATE.CMD_COMPLETE and released both pads; the controller returned "
            "to idle once the halt events were cleared"
        )

    async def _wait_nack(self, label: str) -> None:
        """Poll back to back until `CONTROLLER_EVENTS.NACK` reads 1."""
        events = 0
        for _ in range(IDLE_POLLS):
            events = await self.csr_read(f"{label}_EVENTS", I2C0_CONTROLLER_EVENTS)
            if events & I2C_CONTROLLER_EVENTS_NACK:
                return
        raise AssertionError(
            f"{label}: CONTROLLER_EVENTS.NACK never set after the address nobody answers "
            f"(CONTROLLER_EVENTS=0x{events:08x})"
        )

    # --- Mid-transfer legs ---------------------------------------------------------

    async def _start_transfer(
        self, label: str, entries: tuple[int, ...], tlow: int = TLOW, tsu_sta: int = TSU_STA
    ) -> _PadWatch:
        await self._configure(label, tlow=tlow, tsu_sta=tsu_sta)
        await self.csr_write(f"{label}_ENABLEHOST", I2C0_CTRL, I2C_CTRL_ENABLEHOST)
        watch = _PadWatch()
        for index, word in enumerate(entries):
            await self.csr_write(f"{label}_FDATA{index}", I2C0_FDATA, word)
        return watch

    async def _wait_rise(self, label: str, watch: _PadWatch, rise: int) -> None:
        for _ in range(RISE_WAIT_CYCLES):
            if watch.rises >= rise:
                return
            await ClockCycles(cocotb.top.clk_periph_i, 1)
        raise AssertionError(f"{label}: only {watch.rises} of {rise} SCL rises appeared")

    async def _clear_enable(self, label: str) -> None:
        await self.csr_write(f"{label}_CLEAR_ENABLE", I2C0_CTRL, 0)

    async def _clear_at_rise(self, label: str, watch: _PadWatch, rise: int) -> None:
        """Clear the enable while SCL rise `rise` is the last one on the pads."""
        await self._wait_rise(label, watch, rise)
        await self._clear_enable(label)
        assert watch.rises == rise, (
            f"{label}: placement missed: the clear meant for SCL rise {rise} completed at rise "
            f"{watch.rises}"
        )

    async def _set_enable_at_rise(self, label: str, watch: _PadWatch, rise: int) -> None:
        """Set `CTRL.ENABLEHOST` again while SCL rise `rise` is the last one on the pads."""
        await self._wait_rise(label, watch, rise)
        await self.csr_write(f"{label}_SET_ENABLE", I2C0_CTRL, I2C_CTRL_ENABLEHOST)
        assert watch.rises == rise, (
            f"{label}: placement missed: the set meant for SCL rise {rise} completed at rise "
            f"{watch.rises}"
        )

    async def _clear_cmd_complete(self, label: str) -> None:
        await self.csr_write(f"{label}_CMDC_CLR", I2C0_INTR_STATE, INTR_CMD_COMPLETE)
        intr = await self.csr_read(f"{label}_CMDC_CLEARED", I2C0_INTR_STATE)
        assert not intr & INTR_CMD_COMPLETE, (
            f"{label}: INTR_STATE.CMD_COMPLETE did not clear before the enable is cleared "
            f"(0x{intr:08x})"
        )

    async def _leg_end(
        self,
        label: str,
        watch: _PadWatch,
        starts: int,
        stops: int,
        read_acks: int,
        idle_polls: int = IDLE_POLLS,
        settle_cycles: int = PARK_SETTLE_CYCLES,
    ) -> _LegEnd:
        """Wait for idle, then read the bus record, the FIFO levels and the event registers.

        Also requires the bus rules every leg shares: both pads released, no SCL
        rise after the STOP, and no SCL high pulse shorter than `MIN_SCL_HIGH`.
        """
        assert self.slave is not None
        await self._wait_hostidle(label, polls=idle_polls)
        await ClockCycles(cocotb.top.clk_periph_i, settle_cycles)
        watch.stop()
        fifo_status = await self.csr_read(f"{label}_FIFO_STATUS", I2C0_HOST_FIFO_STATUS)
        rx_level = (fifo_status & I2C_HOST_FIFO_STATUS_RXLVL_BM) >> I2C_HOST_FIFO_STATUS_RXLVL_BP
        rx_data = bytes(
            [(await self.csr_read(f"{label}_RDATA{i}", I2C0_RDATA)) & 0xFF for i in range(rx_level)]
        )
        end = _LegEnd(
            rises=watch.rises,
            stops=watch.stops,
            target_stops=self.slave.stops - stops,
            target_starts=self.slave.starts - starts,
            target_read_acks=self.slave.read_acks - read_acks,
            pads=self._pads(),
            fmt_level=fifo_status & I2C_HOST_FIFO_STATUS_FMTLVL_BM,
            rx_data=rx_data,
            intr=await self.csr_read(f"{label}_INTR_END", I2C0_INTR_STATE),
            events=await self.csr_read(f"{label}_EVENTS_END", I2C0_CONTROLLER_EVENTS),
        )
        assert end.pads == (1, 1), (
            f"{label}: (SCL, SDA) read {end.pads} with STATUS.HOSTIDLE set; both are released "
            f"once the transaction ends ({end})"
        )
        if watch.stop_cycles and watch.rise_cycles:
            assert watch.rise_cycles[-1] < watch.stop_cycles[-1], (
                f"{label}: SCL rose at cycle {watch.rise_cycles[-1]}, after the STOP at cycle "
                f"{watch.stop_cycles[-1]}"
            )
        short = [w for w in watch.high_widths if w < MIN_SCL_HIGH]
        assert not short, (
            f"{label}: SCL high pulses of {short} controller cycles on the pads, shorter than "
            f"the {MIN_SCL_HIGH} the programmed timing allows (all widths {watch.high_widths})"
        )
        return end

    @staticmethod
    def _expect_stop(label: str, end: _LegEnd, rises: int) -> None:
        """One STOP the controller drove after `rises` SCL rises, and the event it raises."""
        got = {
            "rises": end.rises,
            "pad STOPs": end.stops,
            "target STOPs": end.target_stops,
            "CMD_COMPLETE": int(bool(end.intr & INTR_CMD_COMPLETE)),
        }
        want = {"rises": rises, "pad STOPs": 1, "target STOPs": 1, "CMD_COMPLETE": 1}
        assert got == want, (
            f"{label}: after the clear the bus and INTR_STATE show {got}; the controller ends "
            f"the transaction with one STOP of its own, which raises CMD_COMPLETE, so {want} "
            f"was expected ({end})"
        )

    async def _recover(self, label: str) -> None:
        """Reset the FIFOs and events, re-enable, and require a clean write the target holds."""
        assert self.slave is not None
        await self._configure(f"{label}_REC")
        self.slave.write_mem(LEG_OFFSET, b"\x00")
        await self.csr_write(f"{label}_REC_ENABLEHOST", I2C0_CTRL, I2C_CTRL_ENABLEHOST)
        for index, word in enumerate(
            (
                _fdata(EEPROM_WRITE, I2C_FDATA_START),
                _fdata(LEG_OFFSET),
                _fdata(RECOVERY_BYTE, I2C_FDATA_STOP),
            )
        ):
            await self.csr_write(f"{label}_REC_FDATA{index}", I2C0_FDATA, word)
        await self._poll_status(f"{label}_REC", I2C_STATUS_FMTEMPTY, "the clean write never left")
        await self._wait_hostidle(f"{label}_REC")
        events = await self.csr_read(f"{label}_REC_EVENTS", I2C0_CONTROLLER_EVENTS)
        held = self.slave.read_mem(LEG_OFFSET, 1)[0]
        await self.csr_write(f"{label}_REC_DISABLE", I2C0_CTRL, 0)
        assert held == RECOVERY_BYTE and events == 0, (
            f"{label}: the clean write after the leg left 0x{held:02x} at offset "
            f"0x{LEG_OFFSET:02x} (want 0x{RECOVERY_BYTE:02x}) and "
            f"CONTROLLER_EVENTS=0x{events:08x}"
        )

    async def _mid_write_leg(self) -> None:
        """Clear inside the address byte, the offset byte and the first data byte."""
        assert self.slave is not None
        # (clear at rise, rises with the STOP, FMT entries left, EEPROM at the offset)
        points = (
            (4, 10, 4, b"\x00\x00\x00"),
            (13, 19, 3, b"\x00\x00\x00"),
            (22, 28, 2, b"\x11\x00\x00"),
        )
        for clear_rise, rises, fmt_left, memory in points:
            label = f"MID_WRITE_R{clear_rise}"
            self.slave.write_mem(LEG_OFFSET, b"\x00\x00\x00")
            starts, stops = self.slave.starts, self.slave.stops
            watch = await self._start_transfer(label, DATA_WRITE_ENTRIES)
            await self._clear_at_rise(label, watch, clear_rise)
            end = await self._leg_end(label, watch, starts, stops, self.slave.read_acks)
            self._expect_stop(label, end, rises)
            assert end.fmt_level == fmt_left and end.events == 0, (
                f"{label}: FMTLVL={end.fmt_level} and CONTROLLER_EVENTS=0x{end.events:08x}; the "
                f"entry in progress leaves the FIFO and later ones stay, so {fmt_left} entries "
                f"and no event were expected"
            )
            held = self.slave.read_mem(LEG_OFFSET, 3)
            assert held == memory, (
                f"{label}: the target holds {held.hex()} at 0x{LEG_OFFSET:02x}, not "
                f"{memory.hex()}: only bytes sent before the STOP are written"
            )
            await self._recover(label)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-MID-WRITE: CTRL.ENABLEHOST cleared inside the address "
            "byte, the offset byte and the first data byte of a five-entry write let that byte "
            "and its acknowledge finish, then the controller drove one STOP (pads and target), "
            "raised INTR_STATE.CMD_COMPLETE and released both pads, with FMTLVL 4, 3 and 2, no "
            "controller event, only the bytes sent written, no SCL rise after the STOP and no "
            "SCL high under %d cycles; a clean write followed each",
            MIN_SCL_HIGH,
        )

    async def _stop_entry_leg(self) -> None:
        """Clear inside the entry that carries `FDATA.STOP`: still exactly one STOP."""
        assert self.slave is not None
        label = "STOP_ENTRY"
        self.slave.write_mem(LEG_OFFSET, b"\x00\x00\x00")
        starts, stops = self.slave.starts, self.slave.stops
        watch = await self._start_transfer(label, DATA_WRITE_ENTRIES)
        await self._clear_at_rise(label, watch, 40)
        end = await self._leg_end(label, watch, starts, stops, self.slave.read_acks)
        self._expect_stop(label, end, 46)
        held = self.slave.read_mem(LEG_OFFSET, 3)
        assert end.fmt_level == 0 and end.events == 0 and held == b"\x11\x22\x33", (
            f"{label}: FMTLVL={end.fmt_level}, CONTROLLER_EVENTS=0x{end.events:08x}, target "
            f"holds {held.hex()}; the whole write lands and the FIFO empties"
        )
        await self._recover(label)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-STOP-ENTRY: CTRL.ENABLEHOST cleared inside the entry "
            "that carries FDATA.STOP gave exactly one STOP after the last byte, with "
            "INTR_STATE.CMD_COMPLETE, FMTLVL 0 and every byte written"
        )

    async def _nack_tail_leg(self) -> None:
        """Clear as soon as the NACK of an absent address reads back."""
        assert self.slave is not None
        label = "NACK_TAIL"
        starts, stops = self.slave.starts, self.slave.stops
        watch = await self._start_transfer(
            label, (_fdata(ABSENT_ADDR << 1, I2C_FDATA_START), _fdata(LEG_OFFSET))
        )
        await self._wait_nack(label)
        await self._clear_enable(label)
        end = await self._leg_end(label, watch, starts, stops, self.slave.read_acks)
        self._expect_stop(label, end, 10)
        assert end.fmt_level == 1 and end.events & I2C_CONTROLLER_EVENTS_NACK, (
            f"{label}: FMTLVL={end.fmt_level} and CONTROLLER_EVENTS=0x{end.events:08x}; the "
            f"NACKed address entry leaves the FIFO and CONTROLLER_EVENTS.NACK stays set"
        )
        await self._recover(label)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-NACK-TAIL: CTRL.ENABLEHOST cleared as soon as "
            "CONTROLLER_EVENTS.NACK read 1 for an absent address gave one STOP with "
            "INTR_STATE.CMD_COMPLETE, FMTLVL 1 and STATUS.HOSTIDLE set"
        )

    async def _read_leg(self, label: str, memory: bytes, read_flags: int, count: int) -> None:
        """Clear inside the first byte of a read: that byte is NACKed and the STOP follows."""
        assert self.slave is not None
        self.slave.write_mem(LEG_OFFSET, memory)
        starts, stops, read_acks = self.slave.starts, self.slave.stops, self.slave.read_acks
        watch = await self._start_transfer(
            label, (*READ_SETUP_ENTRIES, _fdata(count, I2C_FDATA_READB | read_flags))
        )
        await self._wait_rise(label, watch, 22)
        await self._clear_cmd_complete(label)
        await self._clear_at_rise(label, watch, 31)
        end = await self._leg_end(label, watch, starts, stops, read_acks)
        self._expect_stop(label, end, 38)
        assert (end.target_read_acks, end.rx_data, end.fmt_level) == (0, memory[:1], 1), (
            f"{label}: the target saw {end.target_read_acks} read bytes acknowledged, the RX "
            f"FIFO holds {end.rx_data.hex()} and FMTLVL={end.fmt_level}; the byte on the bus "
            f"completes and is NACKed, lands in the RX FIFO, and the read entry stays"
        )
        assert end.events == 0, f"{label}: CONTROLLER_EVENTS=0x{end.events:08x}"
        await self._recover(label)

    async def _mid_read_leg(self) -> None:
        await self._read_leg("MID_READ", b"\xff\x80\xff\x80", 0, 4)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-MID-READ: CTRL.ENABLEHOST cleared inside the first byte "
            "of a four-byte read let that byte finish, NACKed it and drove one STOP with "
            "INTR_STATE.CMD_COMPLETE; the byte landed in the RX FIFO and the read entry stayed"
        )

    async def _rcont_read_leg(self) -> None:
        await self._read_leg("RCONT_READ", b"\xff\xff\x00\x00", FDATA_RCONT, 2)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-RCONT-READ: CTRL.ENABLEHOST cleared inside the first "
            "byte of a read entry carrying FDATA.RCONT NACKed that byte anyway and drove one "
            "STOP, so the target released SDA and both pads read 1"
        )

    async def _read_addr_case(
        self, label: str, parked: bool, set_enable_again: bool = False
    ) -> None:
        """Clear inside a read address, or parked after it: one byte read, NACK, STOP.

        With `set_enable_again`, `CTRL.ENABLEHOST` is set again inside that byte (rise 31),
        before its acknowledge: the byte is still NACKed and the STOP still follows.
        """
        assert self.slave is not None
        self.slave.write_mem(LEG_OFFSET, READ_ADDR_BYTE)
        starts, stops, read_acks = self.slave.starts, self.slave.stops, self.slave.read_acks
        watch = await self._start_transfer(label, READ_SETUP_ENTRIES)
        if parked:
            await self._poll_status(label, I2C_STATUS_FMTEMPTY, "the format FIFO never drained")
            await ClockCycles(cocotb.top.clk_smc_i, PARK_SETTLE_CYCLES)
            status = await self.csr_read(f"{label}_PARKED_STATUS", I2C0_STATUS)
            assert not status & I2C_STATUS_HOSTIDLE and watch.rises == 28, (
                f"{label}: placement missed: STATUS=0x{status:08x} after {watch.rises} SCL "
                f"rises; the controller parks after the read address acknowledge (rise 28)"
            )
            await self._clear_cmd_complete(label)
            await self._clear_enable(label)
        else:
            await self._wait_rise(label, watch, 20)
            await self._clear_cmd_complete(label)
            await self._clear_at_rise(label, watch, 24)
        if set_enable_again:
            await self._set_enable_at_rise(label, watch, 31)
        end = await self._leg_end(
            label, watch, starts, stops, read_acks, idle_polls=STOP_WAIT_CYCLES // POLL_CYCLES
        )
        self._expect_stop(label, end, 38)
        got = (end.target_read_acks, end.rx_data, end.fmt_level, end.events)
        assert got == (0, READ_ADDR_BYTE, 0, 0), (
            f"{label}: the target saw {end.target_read_acks} read bytes acknowledged, the RX "
            f"FIFO holds {end.rx_data.hex()}, FMTLVL={end.fmt_level}, "
            f"CONTROLLER_EVENTS=0x{end.events:08x}; the controller reads the byte the "
            f"target is sending (0x{READ_ADDR_BYTE.hex()}), NACKs it and stores it"
        )
        await self._recover(label)

    async def _read_addr_leg(self) -> None:
        for label, parked in (("READ_ADDR_R24", False), ("READ_ADDR_PARKED", True)):
            await self._read_addr_case(label, parked)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-READ-ADDR: CTRL.ENABLEHOST cleared inside an "
            "acknowledged read address, and with the controller parked after one, made it "
            "read the byte the target was sending, NACK it, store it in the RX FIFO and drive "
            "one STOP; STATUS.HOSTIDLE set within %d cycles",
            STOP_WAIT_CYCLES,
        )

    async def _one_byte_read(self, label: str) -> None:
        """A complete one-byte read with a STOP, which ends on the last byte of its count."""
        assert self.slave is not None
        self.slave.write_mem(LEG_OFFSET, READ_ADDR_BYTE)
        starts, stops, read_acks = self.slave.starts, self.slave.stops, self.slave.read_acks
        watch = await self._start_transfer(
            label, (*READ_SETUP_ENTRIES, _fdata(1, I2C_FDATA_READB | I2C_FDATA_STOP))
        )
        end = await self._leg_end(label, watch, starts, stops, read_acks)
        got = (end.target_stops, end.target_read_acks, end.rx_data, end.fmt_level, end.events)
        assert got == (1, 0, READ_ADDR_BYTE, 0, 0), (
            f"{label}: (target STOPs, read bytes acknowledged, RX FIFO, FMTLVL, "
            f"CONTROLLER_EVENTS) read {got}; a one-byte read NACKs its byte and stops"
        )

    async def _read_reenable_leg(self) -> None:
        """Set the enable again inside the byte a cleared read address makes the controller NACK.

        The controller reads that byte without loading a byte count from the format
        FIFO, so each placement runs after a read cut short in the first of four
        bytes and after a complete one-byte read, which leave different counts.
        """
        for before in ("MID_READ", "ONE_BYTE_READ"):
            for placement, parked in (("R24", False), ("PARKED", True)):
                label = f"READ_REENABLE_{before}_{placement}"
                if before == "MID_READ":
                    await self._read_leg(f"{label}_BEFORE", b"\xff\x80\xff\x80", 0, 4)
                else:
                    await self._one_byte_read(f"{label}_BEFORE")
                await self._read_addr_case(label, parked, set_enable_again=True)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-READ-REENABLE: CTRL.ENABLEHOST cleared inside an "
            "acknowledged read address, and parked after one, then set again inside the byte "
            "the target was sending, after a four-byte read cut short and after a one-byte "
            "read: the byte was still NACKed and stored, one STOP followed with "
            "INTR_STATE.CMD_COMPLETE and FMTLVL 0, and STATUS.HOSTIDLE set"
        )

    async def _pre_start_leg(self) -> None:
        """Clear during the setup of the first START: nothing reaches the bus."""
        assert self.slave is not None
        label = "PRE_START"
        starts, stops = self.slave.starts, self.slave.stops
        watch = await self._start_transfer(
            label,
            (_fdata(EEPROM_WRITE, I2C_FDATA_START), _fdata(LEG_OFFSET)),
            tsu_sta=PRE_START_TSU_STA,
        )
        await self._poll_status(
            label, I2C_STATUS_HOSTIDLE, "the controller never left idle", want=False
        )
        await self._clear_enable(label)
        assert watch.rises == 0 and watch.scl_falls == 0 and not watch.sda_fall_cycles, (
            f"{label}: placement missed: {watch.rises} SCL rises, {watch.scl_falls} SCL falls "
            f"and SDA falls at {watch.sda_fall_cycles} before the clear completed"
        )
        end = await self._leg_end(
            label, watch, starts, stops, self.slave.read_acks, settle_cycles=2 * PRE_START_TSU_STA
        )
        got = (
            watch.sda_fall_cycles,
            end.target_starts,
            end.rises,
            end.stops,
            end.fmt_level,
            bool(end.intr & INTR_CMD_COMPLETE),
        )
        assert got == ([], 0, 0, 0, 2, False), (
            f"{label}: SDA fell at {got[0]}, the target saw {got[1]} STARTs, {got[2]} SCL rises "
            f"and {got[3]} STOPs, FMTLVL={got[4]}, CMD_COMPLETE={int(got[5])}; a START not yet "
            f"begun is not issued and both entries stay ({end})"
        )
        await self._recover(label)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-PRE-START: CTRL.ENABLEHOST cleared during the setup of "
            "the first START left both pads untouched, issued no START, kept both entries "
            "(FMTLVL 2), raised no INTR_STATE.CMD_COMPLETE and returned STATUS.HOSTIDLE to 1"
        )

    async def _restart_leg(self) -> None:
        """Clear while SCL is low before a repeated START: no repeated START, one STOP."""
        assert self.slave is not None
        label = "RESTART"
        self.slave.write_mem(LEG_OFFSET, b"\x00")
        starts, stops, read_acks = self.slave.starts, self.slave.stops, self.slave.read_acks
        watch = await self._start_transfer(
            label,
            (*READ_SETUP_ENTRIES, _fdata(1, I2C_FDATA_READB | I2C_FDATA_STOP)),
            tlow=RESTART_TLOW,
        )
        await self._wait_rise(label, watch, 18)
        ack_rise = watch.rise_cycles[17]
        falls = watch.scl_falls
        for _ in range(RISE_WAIT_CYCLES):
            if watch.scl_falls > falls:
                break
            await ClockCycles(cocotb.top.clk_periph_i, 1)
        await self._clear_enable(label)
        placed = watch.rises == 18 and watch.scl_falls == falls + 1
        assert placed and not [c for c in watch.sda_fall_cycles if c > ack_rise], (
            f"{label}: placement missed: {watch.rises} SCL rises, {watch.scl_falls - falls} SCL "
            f"falls after rise 18 and SDA falls at {watch.sda_fall_cycles} by the clear; it is "
            f"meant for the SCL low after the offset acknowledge (rise 18 at cycle {ack_rise}), "
            f"before the repeated START"
        )
        end = await self._leg_end(label, watch, starts, stops, read_acks)
        self._expect_stop(label, end, 19)
        held = self.slave.read_mem(LEG_OFFSET, 1)
        got = (end.target_starts, held, end.fmt_level, end.rx_data, end.events)
        assert got == (1, b"\x00", 2, b"", 0), (
            f"{label}: the target saw {got[0]} STARTs and holds {got[1].hex()} at "
            f"0x{LEG_OFFSET:02x}, FMTLVL={got[2]}, RX FIFO {got[3].hex()}, "
            f"CONTROLLER_EVENTS=0x{got[4]:08x}; a repeated START not yet begun is not issued, "
            f"its address is not sent as data, and the read entries stay"
        )
        await self._recover(label)
        cocotb.log.info(
            "CHK-I2C-CTRL-DISABLE-STOP-RESTART: CTRL.ENABLEHOST cleared with SCL low before a "
            "repeated START issued no repeated START and sent no address as data; the "
            "controller drove one STOP with INTR_STATE.CMD_COMPLETE and both read entries "
            "stayed (FMTLVL 2)"
        )

    async def body(self) -> None:
        await self.prove_dut_i2c0_pins()
        cg = await self.csr_read("CLOCK_GATE_CONTROL", CLOCK_GATE_CONTROL)
        await self.csr_write("CLOCK_GATE_UNGATE_I2C", CLOCK_GATE_CONTROL, cg & ~I2C_CG_EN)
        await self.csr_write("I2C0_WRAP_HOST", I2C0_WRAP_CTRL, I2C_WRAP_ENABLE_CONTROLLER)
        await self.wait_i2c0_lsio_ready("I2C0_DISABLE_STOP")
        self.slave = SmcI2cEepromSlave(addr=EEPROM_ADDR, name="smc_i2c0_disable_stop_eeprom")
        await Timer(1, unit="us")

        await self._parked_leg()
        await self._halted_leg()
        await self._mid_write_leg()
        await self._stop_entry_leg()
        await self._nack_tail_leg()
        await self._mid_read_leg()
        await self._rcont_read_leg()
        await self._read_addr_leg()
        await self._read_reenable_leg()
        await self._pre_start_leg()
        await self._restart_leg()
