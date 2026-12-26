# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared stimulus and probes for the sticky GPIO interrupt pending and summary leaves.

Spec sources: hw/ip/gpio/regs/gpio_intf.rdl, hw/ip/gpio/regs/gpio_intr_summary.rdl,
hw/sys/smc/doc/interrupts.adoc.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time

from .smc_addr_map import gpio_intf_u32, smc_addr, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq

PINS_PER_BANK = 32
NUM_PINS = smc_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_NUM")
NUM_BANKS = smc_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTR_SUMMARY_PENDING_NUM")
# interrupts.adoc: peripheral line 28 carries bank 0, line 29 the OR of banks 1 and 2, and
# peripheral interrupt n is raw source 256 + n.
LOWER_LINE = 28
UPPER_LINE = 29
RAW_BASE = 256

RX_ENABLE = 2 << gpio_intf_u32("GPIO_INTF__DATA_CTRL__ENABLE_RX_TX_bp")
IF_ENABLE = gpio_intf_u32("GPIO_INTF__DATA_CTRL__INTERFACE_ENABLE_bm")
ARM = gpio_intf_u32("GPIO_INTF__DATA_CTRL__INTERRUPT_ENABLE_bm")
MASK = gpio_intf_u32("GPIO_INTF__DATA_CTRL__INTERRUPT_PENDING_ENABLE_bm")
LSIO_DISABLE = gpio_intf_u32("GPIO_INTF__DATA_CTRL__LSIO_DISABLE_bm")
LSIO_ENABLE = gpio_intf_u32("GPIO_INTF__DATA_CTRL__LSIO_ENABLE_bm")
PAD2CORE = gpio_intf_u32("GPIO_INTF__DATA_CTRL__PAD2CORE_bm")
TYPE_BP = gpio_intf_u32("GPIO_INTF__DATA_CTRL__INTERRUPT_TYPE_bp")
TYPE_LEVEL_HIGH = 0 << TYPE_BP
TYPE_LEVEL_LOW = 1 << TYPE_BP
TYPE_RISING = 2 << TYPE_BP
TYPE_FALLING = 3 << TYPE_BP
PENDING = gpio_intf_u32("GPIO_INTF__INTERRUPT_STATUS__PENDING_bm")
TEST = gpio_intf_u32("GPIO_INTF__INTERRUPT_STATUS__TEST_bm")

LINE_BOUND = 64


def bank_of(pin: int) -> int:
    return pin // PINS_PER_BANK


def line_of(pin: int) -> int:
    return LOWER_LINE if bank_of(pin) == 0 else UPPER_LINE


def data_ctrl(pin: int) -> int:
    return smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_BASE_ADDR", pin)


def interrupt_status(pin: int) -> int:
    return smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_INTERRUPT_STATUS_BASE_ADDR", pin)


def summary_pending(bank: int) -> int:
    return smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTR_SUMMARY_PENDING_BASE_ADDR", bank)


def summary_active(bank: int) -> int:
    return smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTR_SUMMARY_ACTIVE_BASE_ADDR", bank)


def bank_word(pin_vector: int, bank: int) -> int:
    """The 32 bits of a per-pin vector that `bank` covers."""
    return (pin_vector >> (bank * PINS_PER_BANK)) & 0xFFFF_FFFF


def _read_probe(dut, name: str) -> int:
    value = getattr(dut, name).value
    assert value.is_resolvable, f"{name} unresolvable {value}"
    return int(value)


class SmcGpioIrqSeq(SmcCsrSeq):
    """Pending, mask and summary stimulus over the GPIO interface instances."""

    STEP_ORDER: tuple[str, ...] = ()
    CHK_ORDER: tuple[tuple[str, str], ...] = ()

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.steps: list[tuple[str, int]] = []
        self.chk_steps: list[tuple[str, str]] = []
        self.lsio_dis: dict[int, int] = {}
        self.drive_en = 0
        self.drive_val = 0
        self.masked = 0

    # ---- bookkeeping ----
    def mark(self, step: str) -> None:
        self.steps.append((step, int(get_sim_time("ps"))))

    def chk(self, step: str, chk_id: str, text: str) -> None:
        assert self.steps and self.steps[-1][0] == step, f"{chk_id} printed before {step} ended"
        self.chk_steps.append((step, chk_id))
        cocotb.log.info("%s: %s", chk_id, text)

    def nonvac(self) -> None:
        assert tuple(s for s, _ in self.steps) == self.STEP_ORDER, f"step order {self.steps}"
        stamps = [ps for _, ps in self.steps]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"stamps not increasing {stamps}"
        assert tuple(self.chk_steps) == self.CHK_ORDER, f"checker lines {self.chk_steps}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; checker lines %s; stamps %s",
            " < ".join(self.STEP_ORDER),
            ",".join(c for _, c in self.chk_steps),
            ",".join(f"{s}={ps}" for s, ps in self.steps),
        )

    # ---- probes ----
    @staticmethod
    def raw_vector(dut) -> int:
        return _read_probe(dut, "tb_gpio_interrupt")

    @staticmethod
    def pending_vector(dut) -> int:
        return _read_probe(dut, "tb_gpio_interrupt_pending")

    @staticmethod
    def bank_vector(dut) -> int:
        return _read_probe(dut, "tb_gpio_bank_interrupt")

    @staticmethod
    def lines(dut) -> tuple[int, int]:
        per = _read_probe(dut, "tb_peripheral_interrupts")
        return (per >> LOWER_LINE) & 1, (per >> UPPER_LINE) & 1

    @staticmethod
    def raw_lines(dut) -> tuple[int, int]:
        vec = _read_probe(dut, "tb_cpu_interrupts")
        return (vec >> (RAW_BASE + LOWER_LINE)) & 1, (vec >> (RAW_BASE + UPPER_LINE)) & 1

    @staticmethod
    def lines_for_banks(bank_vector: int) -> tuple[int, int]:
        return bank_vector & 1, int(bank_vector >> 1 != 0)

    async def wait_for(self, name: str, cond, state) -> int:
        """Poll `cond()` once per clk_smc_i cycle; raise with `state()` after LINE_BOUND cycles."""
        dut = cocotb.top
        for cycle in range(LINE_BOUND + 1):
            if cond():
                return cycle
            await ClockCycles(dut.clk_smc_i, 1)
        raise AssertionError(f"{name}: not met within {LINE_BOUND} cycles, last {state()}")

    async def hold(self, name: str, cond, state, cycles: int) -> None:
        dut = cocotb.top
        for cycle in range(cycles):
            assert cond(), f"{name}: broken at hold cycle {cycle}, {state()}"
            await ClockCycles(dut.clk_smc_i, 1)

    async def wait_outputs(self, name: str, pending_vector: int) -> None:
        """Wait until the pending probe, bank levels and lines all follow `pending_vector`
        under the masks programmed so far."""
        dut = cocotb.top
        banks = 0
        for bank in range(NUM_BANKS):
            if bank_word(pending_vector & self.masked, bank):
                banks |= 1 << bank
        want = (pending_vector, banks, self.lines_for_banks(banks))

        def state():
            return (self.pending_vector(dut), self.bank_vector(dut), self.lines(dut))

        await self.wait_for(name, lambda: state() == want, lambda: f"{state()} want {want}")

    # ---- stimulus ----
    def drive(self, pin: int, level: int | None) -> None:
        """Update the bench drive vectors from a shadow; reading them back would miss writes
        made earlier in the same time step."""
        dut = cocotb.top
        mask = 1 << pin
        if level is None:
            self.drive_en &= ~mask
        else:
            self.drive_en |= mask
            self.drive_val = (self.drive_val | mask) if level else (self.drive_val & ~mask)
        dut.tb_gpio_ext_drive_en.value = self.drive_en
        dut.tb_gpio_ext_drive_value.value = self.drive_val

    async def claim(self, pins) -> None:
        """Drive each pin's pad low, clear its DATA_CTRL and take it from LSIO."""
        for pin in pins:
            self.drive(pin, 0)
            await self.csr_write(f"GPIO{pin}_ZERO", data_ctrl(pin), 0)
            word = await self.csr_read(f"GPIO{pin}_LSIO", data_ctrl(pin))
            self.lsio_dis[pin] = 0
            if word & LSIO_ENABLE:
                self.lsio_dis[pin] = LSIO_DISABLE
                await self.csr_write(f"GPIO{pin}_LSIO_DIS", data_ctrl(pin), LSIO_DISABLE)
                word = await self.csr_read(f"GPIO{pin}_LSIO2", data_ctrl(pin))
                assert not word & LSIO_ENABLE, f"pin {pin}: lsio_enable still 1 (0x{word:08x})"

    async def program(self, pin: int, irq_type: int, arm: bool, mask: bool) -> None:
        word = RX_ENABLE | IF_ENABLE | irq_type | self.lsio_dis[pin]
        word |= (ARM if arm else 0) | (MASK if mask else 0)
        if mask:
            self.masked |= 1 << pin
        else:
            self.masked &= ~(1 << pin)
        await self.csr_write(f"GPIO{pin}_CFG", data_ctrl(pin), word)

    async def ack(self, pin: int) -> None:
        await self.csr_write(f"GPIO{pin}_ACK", interrupt_status(pin), PENDING)

    async def test_set(self, pin: int) -> None:
        await self.csr_write(f"GPIO{pin}_TEST", interrupt_status(pin), TEST)

    async def status(self, pin: int, label: str) -> int:
        return await self.csr_read(f"GPIO{pin}_{label}", interrupt_status(pin))

    async def release(self, pins) -> None:
        """Release the pads, clear DATA_CTRL and acknowledge each pin, then require every
        pending bit, bank level and line to read 0."""
        dut = cocotb.top
        for pin in pins:
            self.drive(pin, None)
            await self.csr_write(f"GPIO{pin}_RESTORE", data_ctrl(pin), 0)
            await self.ack(pin)
        self.masked = 0
        mask = ~(PAD2CORE | LSIO_ENABLE) & 0xFFFF_FFFF
        for pin in pins:
            word = await self.csr_read(f"GPIO{pin}_RESTORE_RB", data_ctrl(pin))
            assert word & mask == 0, f"pin {pin}: DATA_CTRL 0x{word:08x} after restore"
        await self.wait_outputs("restore", 0)
        assert self.lines(dut) == (0, 0)
