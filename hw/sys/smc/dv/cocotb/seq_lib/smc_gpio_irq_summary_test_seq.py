# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""GPIO interrupt summary: per-bank PENDING and ACTIVE words and the bank interrupt levels.

Spec sources: hw/ip/gpio/regs/gpio_intr_summary.rdl, hw/ip/gpio/regs/gpio_intf.rdl,
hw/sys/smc/doc/interrupts.adoc.
"""

from __future__ import annotations

import cocotb
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import gpio_intf_u32, smc_indexed_addr
from .smc_gpio_irq_pending_utils import (
    LSIO_ENABLE,
    MASK,
    NUM_BANKS,
    NUM_PINS,
    PAD2CORE,
    PINS_PER_BANK,
    SmcGpioIrqSeq,
    bank_word,
    data_ctrl,
    summary_active,
    summary_pending,
)

ALL_PINS = tuple(range(NUM_PINS))
# Distinct in every bank, with both edges of each bank boundary.
PATTERN = tuple(p for p in ALL_PINS if p % 7 in (0, 3)) + (31, 32, 63, 64, 66)
MASKED = (0, 5, 31, 33, 40, 63, 65)
ACKED = (5, 40)
BANK_WALK = ((40,), (65,), (0,), (0, 65), ())
_HW_FIELDS = PAD2CORE | LSIO_ENABLE
# Pin -> ARPROT its read filter requires: several values in bank 1, a masked active pin in banks 0
# and 2 so the bank levels can be seen unfiltered.
READ_FILTERED = {0: 3, 33: 0, 34: 1, 41: 2, 50: 5, 63: 7, 65: 6}
ARPROT_VALUES = tuple(range(8))


def _filter_field(field: str, suffix: str) -> int:
    return gpio_intf_u32(f"GPIO_INTF__ACCESS_FILTER__{field}_{suffix}")


_ACCESS_FILTER_RESET = sum(
    _filter_field(field, "reset") << _filter_field(field, "bp")
    for field in (
        "WRITE_FILTER_ENABLE",
        "READ_FILTER_ENABLE",
        "AWPROT_REQUIREMENT",
        "ARPROT_REQUIREMENT",
    )
)


def _read_filter_word(arprot: int) -> int:
    """ACCESS_FILTER at reset, but with the read filter armed for ``arprot``."""
    word = _ACCESS_FILTER_RESET & ~_filter_field("ARPROT_REQUIREMENT", "bm")
    word |= _filter_field("READ_FILTER_ENABLE", "bm")
    return word | arprot << _filter_field("ARPROT_REQUIREMENT", "bp")


STEPS = (
    "BASELINE",
    "PENDING_BANKS",
    "BANK2_WIDTH",
    "ACTIVE_MASK",
    "BANK_LINES",
    "WRITE_IGNORED",
    "READ_FILTER",
    "RESTORE",
)
CHKS = (
    ("PENDING_BANKS", "CHK-GPIO-SUM-PENDING"),
    ("BANK2_WIDTH", "CHK-GPIO-SUM-BANK2-WIDTH"),
    ("ACTIVE_MASK", "CHK-GPIO-SUM-ACTIVE-MASK"),
    ("BANK_LINES", "CHK-GPIO-SUM-BANK-LINES"),
    ("WRITE_IGNORED", "CHK-GPIO-SUM-WRITE-IGNORED"),
    ("READ_FILTER", "CHK-GPIO-SUM-FILTER"),
)


def _vector(pins) -> int:
    vec = 0
    for pin in pins:
        vec |= 1 << pin
    return vec


def _access_filter(pin: int) -> int:
    return smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_ACCESS_FILTER_BASE_ADDR", pin)


def _visible(arprot: int) -> int:
    """Pins a read with ``arprot`` may see: unfiltered pins and those requiring ``arprot``."""
    hidden = _vector(pin for pin, need in READ_FILTERED.items() if need != arprot)
    return ((1 << NUM_PINS) - 1) & ~hidden


class smc_gpio_irq_summary_test_seq(SmcGpioIrqSeq):
    """Summary words and bank levels over all GPIO interface instances."""

    STEP_ORDER = STEPS
    CHK_ORDER = CHKS

    def __init__(self, name: str = "smc_gpio_irq_summary_test_seq") -> None:
        super().__init__(name)
        self.snapshot: dict[int, int] = {}
        self.pending = 0

    async def _read_summary(self, label: str) -> tuple[list[int], list[int]]:
        pending = [
            await self.csr_read(f"PENDING{b}_{label}", summary_pending(b)) for b in range(NUM_BANKS)
        ]
        active = [
            await self.csr_read(f"ACTIVE{b}_{label}", summary_active(b)) for b in range(NUM_BANKS)
        ]
        return pending, active

    async def _expect_summary(self, label: str) -> tuple[list[int], list[int]]:
        await self.wait_outputs(label, self.pending)
        pending, active = await self._read_summary(label)
        want_p = [bank_word(self.pending, b) for b in range(NUM_BANKS)]
        want_a = [bank_word(self.pending & self.masked, b) for b in range(NUM_BANKS)]
        assert pending == want_p, f"{label}: PENDING {[hex(w) for w in pending]} want " + str(
            [hex(w) for w in want_p]
        )
        assert active == want_a, f"{label}: ACTIVE {[hex(w) for w in active]} want " + str(
            [hex(w) for w in want_a]
        )
        return pending, active

    async def _set_pending(self, pins) -> None:
        for pin in pins:
            await self.test_set(pin)
        self.pending |= _vector(pins)

    async def _ack(self, pins) -> None:
        for pin in pins:
            await self.ack(pin)
        self.pending &= ~_vector(pins)

    async def _set_masks(self, pins) -> None:
        want = _vector(pins)
        for pin in ALL_PINS:
            if ((want ^ self.masked) >> pin) & 1:
                word = self.snapshot[pin] & ~_HW_FIELDS
                word |= MASK if (want >> pin) & 1 else 0
                await self.csr_write(f"GPIO{pin}_MASK", data_ctrl(pin), word)
        self.masked = want

    async def _s_baseline(self) -> None:
        dut = cocotb.top
        for name in ("tb_gpio_interrupt_pending", "tb_gpio_bank_interrupt"):
            assert hasattr(dut, name), f"tb_top probe {name} missing"
        for pin in ALL_PINS:
            word = await self.csr_read(f"GPIO{pin}_SNAPSHOT", data_ctrl(pin))
            assert not word & MASK, f"pin {pin}: DATA_CTRL 0x{word:08x} has the mask set"
            self.snapshot[pin] = word
        await self._expect_summary("baseline")
        self.mark("BASELINE")

    async def _s_pending_banks(self) -> str:
        await self._set_pending(PATTERN)
        pending, active = await self._expect_summary("pattern")
        self.mark("PENDING_BANKS")
        return (
            f"test set pending on {len(PATTERN)} pins (pin mod 7 in 0, 3, and 31, 32, 63, 64, "
            f"66): PENDING read {[f'0x{w:08x}' for w in pending]}, the pending pins of each bank "
            f"at bit pin - {PINS_PER_BANK} * bank, ACTIVE {[f'0x{w:x}' for w in active]} with "
            "every mask clear"
        )

    async def _s_bank2_width(self) -> str:
        await self._set_pending(tuple(p for p in ALL_PINS if not (self.pending >> p) & 1))
        pending, _ = await self._expect_summary("all")
        top = NUM_PINS - (NUM_BANKS - 1) * PINS_PER_BANK
        assert pending[-1] == (1 << top) - 1, f"last bank PENDING 0x{pending[-1]:08x}"
        self.mark("BANK2_WIDTH")
        return (
            f"all {NUM_PINS} pins pending: PENDING read {[f'0x{w:08x}' for w in pending]}; "
            f"bank {NUM_BANKS - 1} holds bits {top - 1}:0 only"
        )

    async def _s_active_mask(self) -> str:
        await self._set_masks(MASKED)
        _, active = await self._expect_summary("masked")
        await self._ack(ACKED)
        _, after_ack = await self._expect_summary("masked_acked")
        await self._set_masks(())
        pending, unmasked = await self._expect_summary("unmasked")
        self.mark("ACTIVE_MASK")
        return (
            f"masks on pins {MASKED}: ACTIVE {[f'0x{w:08x}' for w in active]}; acknowledging "
            f"{ACKED} dropped them from both words, ACTIVE {[f'0x{w:08x}' for w in after_ack]}; "
            f"masks cleared: ACTIVE {[f'0x{w:x}' for w in unmasked]} with PENDING "
            f"{[f'0x{w:08x}' for w in pending]} unchanged"
        )

    async def _s_bank_lines(self) -> str:
        dut = cocotb.top
        rows = []
        for pins in BANK_WALK:
            await self._set_masks(pins)
            await self._expect_summary(f"walk{'_'.join(map(str, pins)) or 'none'}")
            await self.wait_for(
                f"raw_lines_{pins}",
                lambda: self.raw_lines(dut) == self.lines(dut),
                lambda: f"raw {self.raw_lines(dut)} lines {self.lines(dut)}",
            )
            rows.append(
                f"masks {list(pins)} -> banks 0b{self.bank_vector(dut):03b} lines "
                f"{self.lines(dut)} raw {self.raw_lines(dut)}"
            )
        self.mark("BANK_LINES")
        return (
            "with every pin pending, the bank levels followed |ACTIVE of each bank, line 28 "
            "bank 0 and line 29 banks 1 and 2: " + "; ".join(rows)
        )

    async def _s_write_ignored(self) -> str:
        await self._set_masks((0, 40, 65))
        before = await self._expect_summary("before_writes")
        for word in (0xFFFF_FFFF, 0):
            for bank in range(NUM_BANKS):
                await self.csr_write(f"PENDING{bank}_W{word:x}", summary_pending(bank), word)
                await self.csr_write(f"ACTIVE{bank}_W{word:x}", summary_active(bank), word)
        after = await self._expect_summary("after_writes")
        assert after == before, f"summary {after} after writes, {before} before"
        self.mark("WRITE_IGNORED")
        return (
            f"writes of all-ones and 0 to every PENDING and ACTIVE word answered OKAY and left "
            f"both words, the pending bits and the bank levels unchanged (ACTIVE "
            f"{[f'0x{w:x}' for w in after[1]]})"
        )

    async def _set_read_filters(self, filters: dict[int, int | None]) -> None:
        """Arm each pin's read filter for its ARPROT, or restore its reset value for None."""
        for pin, need in filters.items():
            word = _ACCESS_FILTER_RESET if need is None else _read_filter_word(need)
            await self.csr_write(f"GPIO{pin}_ACCESS_FILTER", _access_filter(pin), word)

    async def _s_read_filter(self) -> str:
        await self._set_read_filters(READ_FILTERED)
        await self.wait_outputs("read_filtered", self.pending)
        registers = [(f"PENDING{b}", summary_pending(b), self.pending, b) for b in range(NUM_BANKS)]
        registers += [
            (f"ACTIVE{b}", summary_active(b), self.pending & self.masked, b)
            for b in range(NUM_BANKS)
        ]
        hidden_reads = 0
        for rotation in ARPROT_VALUES:
            items = []
            for index, (name, addr, model, bank) in enumerate(registers):
                item = SmcSysAxiItem(f"rd_{name}_R{rotation}")
                item.op = SmcSysAxiOp.READ
                item.addr = addr
                item.prot = ARPROT_VALUES[(rotation + index) % len(ARPROT_VALUES)]
                items.append((item, bank_word(model & _visible(item.prot), bank), model, bank))
            group = SmcSysAxiGroupItem(f"summary_filter_R{rotation}", [i for i, *_ in items])
            await self.start_item(group)
            await self.finish_item(group)
            self.accesses += len(items)
            for item, want, model, bank in items:
                got = item.rdata & 0xFFFF_FFFF
                assert got == want, (
                    f"{item.get_name()} ARPROT={item.prot}: read 0x{got:08x}, want 0x{want:08x}"
                )
                if got != bank_word(model, bank):
                    hidden_reads += 1
        assert hidden_reads, "no read hid a filtered pin"
        await self._set_read_filters(dict.fromkeys(READ_FILTERED))
        await self._expect_summary("read_unfiltered")
        self.mark("READ_FILTER")
        return (
            f"read filters on pins {READ_FILTERED} (pin: required ARPROT): "
            f"{len(ARPROT_VALUES)} groups of {len(registers)} pipelined summary reads, each read "
            f"of a group under a different ARPROT, returned exactly the pending pins visible to "
            f"its ARPROT ({hidden_reads} reads hid a filtered pin); the bank levels followed the "
            "unfiltered ACTIVE words throughout, and with the filters cleared every word read "
            "whole again"
        )

    async def _s_restore(self) -> None:
        await self._set_masks(())
        await self._ack(ALL_PINS)
        await self._expect_summary("restore")
        self.mark("RESTORE")

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        await self._s_baseline()
        self.chk("PENDING_BANKS", "CHK-GPIO-SUM-PENDING", await self._s_pending_banks())
        self.chk("BANK2_WIDTH", "CHK-GPIO-SUM-BANK2-WIDTH", await self._s_bank2_width())
        self.chk("ACTIVE_MASK", "CHK-GPIO-SUM-ACTIVE-MASK", await self._s_active_mask())
        self.chk("BANK_LINES", "CHK-GPIO-SUM-BANK-LINES", await self._s_bank_lines())
        self.chk("WRITE_IGNORED", "CHK-GPIO-SUM-WRITE-IGNORED", await self._s_write_ignored())
        self.chk("READ_FILTER", "CHK-GPIO-SUM-FILTER", await self._s_read_filter())
        await self._s_restore()
        self.assert_all_reachable(self.accesses, "GPIO_IRQ_SUMMARY")
        self.nonvac()
