# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sticky GPIO interrupt pending bit: latch, mask, write-1-to-clear, test and priority.

Spec sources: hw/ip/gpio/regs/gpio_intf.rdl (DATA_CTRL.interrupt_enable,
DATA_CTRL.interrupt_pending_enable, INTERRUPT_STATUS), hw/sys/smc/doc/interrupts.adoc.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_gpio_irq_pending_utils import (
    PAD2CORE,
    PENDING,
    TYPE_BP,
    TYPE_FALLING,
    TYPE_LEVEL_HIGH,
    TYPE_LEVEL_LOW,
    TYPE_RISING,
    SmcGpioIrqSeq,
    bank_of,
    data_ctrl,
    interrupt_status,
    line_of,
)

# One pin per bank: bank 0 drives line 28, banks 1 and 2 share line 29.
PINS = (4, 32, 64)
PRIORITY_PIN = 32
LEVEL_PIN = 64
TEST_PIN = 4
HOLD_CYCLES = 32
# Bound on one forked write, from launch to completion, in clk_smc_i cycles.
WRITE_BOUND = 200
# Cycles sampled after a forked write completes, so a late re-set is seen.
WRITE_TAIL = 16
# Edge offsets tried on each side of the one that lands on the clearing cycle.
SWEEP_SPAN = 2
_LOWER_HALF_BYTE_LANES = 0b1110

STEPS = (
    "BASELINE",
    "LATCH_UNMASKED",
    "MASK_RAISES",
    "WRITE_ZERO",
    "W1C_ONE",
    "TEST_SETS",
    "LEVEL_RESET",
    "SET_WINS",
    "DISARMED",
    "TYPE_CHANGE",
    "RESTORE",
)
CHKS = (
    ("LATCH_UNMASKED", "CHK-GPIO-PEND-LATCH-UNMASKED"),
    ("MASK_RAISES", "CHK-GPIO-PEND-MASK-RAISES"),
    ("WRITE_ZERO", "CHK-GPIO-PEND-WRITE-ZERO"),
    ("W1C_ONE", "CHK-GPIO-PEND-W1C-ONE"),
    ("TEST_SETS", "CHK-GPIO-PEND-TEST-SETS"),
    ("LEVEL_RESET", "CHK-GPIO-PEND-LEVEL-RESET"),
    ("SET_WINS", "CHK-GPIO-PEND-SET-WINS"),
    ("DISARMED", "CHK-GPIO-PEND-DISARMED"),
    ("TYPE_CHANGE", "CHK-GPIO-PEND-TYPE-CHANGE"),
)


def _pins_vector(pins) -> int:
    vec = 0
    for pin in pins:
        vec |= 1 << pin
    return vec


class smc_gpio_irq_pending_test_seq(SmcGpioIrqSeq):
    """Pending bit behaviour on one pin of each bank."""

    STEP_ORDER = STEPS
    CHK_ORDER = CHKS

    def __init__(self, name: str = "smc_gpio_irq_pending_test_seq") -> None:
        super().__init__(name)

    def _quiet(self, pending: int):
        dut = cocotb.top
        return lambda: self.pending_vector(dut) == pending and self.lines(dut) == (0, 0)

    def _state(self):
        dut = cocotb.top
        return lambda: (
            f"raw 0x{self.raw_vector(dut):x} pending 0x{self.pending_vector(dut):x} "
            f"banks 0b{self.bank_vector(dut):b} lines {self.lines(dut)}"
        )

    async def _wait_pad(self, pin: int, level: int) -> None:
        """Read DATA_CTRL until its pad2core shows the pad at `level`."""
        for poll in range(8):
            word = await self.csr_read(f"GPIO{pin}_PAD{level}_{poll}", data_ctrl(pin))
            if bool(word & PAD2CORE) == bool(level):
                return
        raise AssertionError(f"pin {pin}: pad2core never read {level} (DATA_CTRL 0x{word:08x})")

    async def _edge(self, pin: int) -> None:
        """Drive the pad from low to high and wait for its raw interrupt to pulse and end."""
        dut = cocotb.top
        await self._wait_pad(pin, 0)
        self.drive(pin, 1)
        await self.wait_for(
            f"pin{pin}_raw", lambda: (self.raw_vector(dut) >> pin) & 1, self._state()
        )
        await self.wait_for(
            f"pin{pin}_raw_end", lambda: not (self.raw_vector(dut) >> pin) & 1, self._state()
        )

    async def _s_baseline(self) -> None:
        dut = cocotb.top
        for name in (
            "tb_gpio_interrupt",
            "tb_gpio_interrupt_pending",
            "tb_gpio_bank_interrupt",
            "tb_peripheral_interrupts",
            "tb_cpu_interrupts",
        ):
            assert hasattr(dut, name), f"tb_top probe {name} missing"
        dut.tb_gpio_ext_drive_en.value = 0
        dut.tb_gpio_ext_drive_value.value = 0
        await self.claim(PINS)
        for pin in PINS:
            got = await self.status(pin, "BASE")
            assert got == 0, f"pin {pin}: INTERRUPT_STATUS 0x{got:08x} at baseline"
        await self.wait_outputs("baseline", 0)
        assert self.raw_lines(dut) == (0, 0), f"raw sources {self.raw_lines(dut)} at baseline"
        self.mark("BASELINE")

    async def _s_latch_unmasked(self) -> str:
        dut = cocotb.top
        for pin in PINS:
            await self.program(pin, TYPE_RISING, arm=True, mask=False)
        latched = 0
        for pin in PINS:
            await self._edge(pin)
            latched |= 1 << pin
            await self.wait_outputs(f"pin{pin}_latched", latched)
            await self.hold(
                f"pin{pin}_unmasked",
                lambda want=latched: (
                    self.pending_vector(dut) == want
                    and self.bank_vector(dut) == 0
                    and self.lines(dut) == (0, 0)
                ),
                self._state(),
                HOLD_CYCLES,
            )
            got = await self.status(pin, "LATCHED")
            assert got == PENDING, f"pin {pin}: INTERRUPT_STATUS 0x{got:08x} after its edge"
        self.mark("LATCH_UNMASKED")
        return (
            f"rising edges on pins {PINS} with the mask clear each set INTERRUPT_STATUS.pending "
            f"(read 0x{PENDING:x}) and held it after the raw pulse ended, with every bank level "
            f"and lines 28/29 at 0 for {HOLD_CYCLES} cycles"
        )

    async def _s_mask_raises(self) -> str:
        dut = cocotb.top
        latched = _pins_vector(PINS)
        out = []
        for pin in PINS:
            await self.program(pin, TYPE_RISING, arm=True, mask=True)
            await self.wait_outputs(f"pin{pin}_masked", latched)
            await self.wait_for(
                f"pin{pin}_raw_line",
                lambda: self.raw_lines(dut) == self.lines(dut),
                lambda: f"raw {self.raw_lines(dut)} lines {self.lines(dut)}",
            )
            out.append(
                f"pin {pin}: banks 0b{self.bank_vector(dut):03b}, lines {self.lines(dut)}, "
                f"raw sources {self.raw_lines(dut)}"
            )
        self.mark("MASK_RAISES")
        return (
            "setting interrupt_pending_enable on one latched pin at a time raised that pin's "
            "bank level and line with no pad activity; " + "; ".join(out)
        )

    async def _s_write_zero(self) -> str:
        dut = cocotb.top
        pin = PRIORITY_PIN
        latched = _pins_vector(PINS)
        await self.csr_write(f"GPIO{pin}_W0", interrupt_status(pin), 0)
        await self.csr_write_strobed(
            f"GPIO{pin}_W1_NO_LANE0", interrupt_status(pin), PENDING, _LOWER_HALF_BYTE_LANES
        )
        got = await self.status(pin, "AFTER_W0")
        assert got == PENDING, f"pin {pin}: INTERRUPT_STATUS 0x{got:08x} after a write of 0"
        await self.hold(
            "write_zero",
            lambda: self.pending_vector(dut) == latched and self.bank_vector(dut) == 0b111,
            self._state(),
            HOLD_CYCLES,
        )
        self.mark("WRITE_ZERO")
        return (
            f"pin {pin}: a write of 0 and a write of 1 with byte lane 0 disabled left "
            f"INTERRUPT_STATUS 0x{got:x}, every pending bit and all three bank levels unchanged"
        )

    async def _s_w1c_one(self) -> str:
        dut = cocotb.top
        left = _pins_vector(PINS)
        out = []
        for pin in (32, 64, 4):
            await self.ack(pin)
            left &= ~(1 << pin)
            await self.wait_outputs(f"ack{pin}", left)
            await self.hold(
                f"ack{pin}_hold",
                lambda want=left: self.pending_vector(dut) == want,
                self._state(),
                HOLD_CYCLES,
            )
            for other in PINS:
                got = await self.status(other, f"AFTER_ACK{pin}")
                want = PENDING if (left >> other) & 1 else 0
                assert got == want, (
                    f"after acknowledging pin {pin}: pin {other} INTERRUPT_STATUS 0x{got:08x}, "
                    f"want 0x{want:x}"
                )
            out.append(f"ack {pin} -> banks 0b{self.bank_vector(dut):03b} lines {self.lines(dut)}")
        self.mark("W1C_ONE")
        return (
            "writing 1 to INTERRUPT_STATUS cleared only the written pin; line 29 stayed up "
            "while pin 64 still held it after pin 32 cleared; " + "; ".join(out)
        )

    async def _s_test_sets(self) -> str:
        dut = cocotb.top
        pin = TEST_PIN
        await self.program(pin, TYPE_RISING, arm=False, mask=True)
        await self.test_set(pin)
        await self.wait_outputs("test_set", 1 << pin)
        got = await self.status(pin, "AFTER_TEST")
        assert got == PENDING, f"pin {pin}: INTERRUPT_STATUS 0x{got:08x} after test, test reads 0"
        lines = self.lines(dut)
        await self.ack(pin)
        await self.wait_outputs("test_ack", 0)
        self.mark("TEST_SETS")
        return (
            f"pin {pin} disarmed with its mask set: writing test set pending (read 0x{got:x}, "
            f"test reads 0) and raised line {line_of(pin)} {lines}; the acknowledge cleared both"
        )

    async def _s_level_reset(self) -> str:
        dut = cocotb.top
        pin = LEVEL_PIN
        await self.program(pin, TYPE_LEVEL_HIGH, arm=True, mask=True)
        self.drive(pin, 1)
        await self.wait_outputs("level_set", 1 << pin)
        trace = await self._forked_ack(pin, edge_at=None)
        assert all(trace["pending"]), f"pin {pin}: pending dropped under a held level {trace}"
        got = await self.status(pin, "LEVEL_AFTER_ACK")
        assert got == PENDING, f"pin {pin}: INTERRUPT_STATUS 0x{got:08x} after ack, level held"
        self.drive(pin, 0)
        await self.wait_for(
            "level_raw_low", lambda: not (self.raw_vector(dut) >> pin) & 1, self._state()
        )
        await self.ack(pin)
        await self.wait_outputs("level_ack", 0)
        self.mark("LEVEL_RESET")
        return (
            f"pin {pin} armed active-high with the pad high: pending read 1 on each of "
            f"{len(trace['pending'])} cycles across an acknowledge and INTERRUPT_STATUS read "
            f"0x{got:x} after it; with the pad low the acknowledge cleared it and bank "
            f"{bank_of(pin)} fell"
        )

    async def _forked_ack(self, pin: int, edge_at: int | None) -> dict:
        """Write 1 to `pin`'s INTERRUPT_STATUS from a forked task and sample the raw bit and
        the pending bit on every clk_smc_i rise from the launch. With `edge_at`, the pad is
        driven high on that sample."""
        dut = cocotb.top
        item = SmcSysAxiItem(f"wr_GPIO{pin}_FORKED_ACK")
        item.op = SmcSysAxiOp.WRITE
        item.addr = interrupt_status(pin)
        item.length = 4
        item.wdata = PENDING
        outcome = {"done": False}

        async def write() -> None:
            await self.start_item(item)
            await self.finish_item(item)
            outcome["done"] = True

        task = cocotb.start_soon(write())
        trace: dict = {"aw": None, "raw": [], "pending": []}
        tail = None
        for cycle in range(WRITE_BOUND + WRITE_TAIL):
            if edge_at is not None and cycle == edge_at:
                self.drive(pin, 1)
            await RisingEdge(dut.clk_smc_i)
            aw = dut.s_axi_awvalid.value
            assert aw.is_resolvable, "s_axi_awvalid is X/Z"
            if trace["aw"] is None and int(aw):
                trace["aw"] = cycle
            trace["raw"].append((self.raw_vector(dut) >> pin) & 1)
            trace["pending"].append((self.pending_vector(dut) >> pin) & 1)
            if tail is None and outcome["done"]:
                tail = cycle + WRITE_TAIL
            if tail is not None and cycle >= tail:
                break
        assert task.done() and trace["aw"] is not None, (
            f"pin {pin}: forked acknowledge not seen on AW or not completed within "
            f"{WRITE_BOUND} cycles"
        )
        self.accesses += 1
        return trace

    @staticmethod
    def _outcome(pending: list[int]) -> tuple[str, int]:
        zeros = [i for i, v in enumerate(pending) if not v]
        if not zeros:
            return "held", 0
        assert zeros == list(range(zeros[0], zeros[-1] + 1)), f"pending trace {pending}"
        if pending[-1] == 0:
            return "cleared", zeros[0]
        return "re-set", len(zeros)

    async def _arm_trial(self, pin: int) -> None:
        self.drive(pin, 0)
        await self._wait_pad(pin, 0)
        await self.test_set(pin)
        await self.wait_outputs(f"pin{pin}_preset", 1 << pin)

    async def _end_trial(self, pin: int) -> None:
        self.drive(pin, 0)
        await self.ack(pin)
        await self.wait_outputs(f"pin{pin}_trial_end", 0)

    async def _s_set_wins(self) -> str:
        dut = cocotb.top
        pin = PRIORITY_PIN
        await self.program(pin, TYPE_RISING, arm=True, mask=True)

        self.drive(pin, 0)
        await self._wait_pad(pin, 0)
        self.drive(pin, 1)
        pad_to_raw = await self.wait_for(
            "pad_to_raw", lambda: (self.raw_vector(dut) >> pin) & 1, self._state()
        )
        await self._end_trial(pin)

        async def control() -> int:
            await self._arm_trial(pin)
            trace = await self._forked_ack(pin, edge_at=None)
            kind, drop = self._outcome(trace["pending"])
            assert kind == "cleared", f"control acknowledge: {kind} {trace}"
            await self._end_trial(pin)
            return drop - 1

        clear_at = await control()
        centre = clear_at - pad_to_raw + 1
        rows = []
        landed = 0
        for edge_at in range(max(0, centre - SWEEP_SPAN), centre + SWEEP_SPAN + 1):
            await self._arm_trial(pin)
            trace = await self._forked_ack(pin, edge_at=edge_at)
            pulses = [i for i, v in enumerate(trace["raw"]) if v]
            assert len(pulses) == 1, f"edge at {edge_at}: raw samples {trace['raw']}"
            pulse = pulses[0]
            kind, gap = self._outcome(trace["pending"])
            if pulse < clear_at:
                want = ("cleared", None)
            elif pulse == clear_at:
                want = ("held", 0)
                landed += 1
            else:
                want = ("re-set", pulse - clear_at)
            assert kind == want[0] and (want[1] is None or gap == want[1]), (
                f"edge at {edge_at}: raw pulse sampled at {pulse}, clearing cycle {clear_at}, "
                f"pending {kind}/{gap}, want {want}; trace {trace}"
            )
            rows.append(f"pulse@{pulse}:{kind}" + (f"/{gap}" if kind == "re-set" else ""))
            await self._end_trial(pin)
        assert landed == 1, f"{landed} edges landed on clearing cycle {clear_at}: {rows}"
        assert await control() == clear_at, "clearing cycle moved between the control writes"
        self.mark("SET_WINS")
        return (
            f"pin {pin} rising edge swept across an acknowledge whose clearing cycle is sample "
            f"{clear_at} of the forked write (pad-to-raw {pad_to_raw} cycles, same in both "
            f"control writes): {', '.join(rows)}; the edge on the clearing cycle left pending set, "
            "an earlier one was cleared and a later one set it again after the gap"
        )

    async def _s_disarmed(self) -> str:
        dut = cocotb.top
        for pin in PINS:
            await self.program(pin, TYPE_LEVEL_HIGH, arm=False, mask=True)
            self.drive(pin, 1)
        await self.hold(
            "disarmed_level",
            lambda: self.raw_vector(dut) == 0 and self._quiet(0)(),
            self._state(),
            HOLD_CYCLES,
        )
        for pin in PINS:
            await self.program(pin, TYPE_RISING, arm=False, mask=True)
            self.drive(pin, 0)
        for pin in PINS:
            await self._wait_pad(pin, 0)
        for pin in PINS:
            self.drive(pin, 1)
        await self.hold(
            "disarmed_edge",
            lambda: self.raw_vector(dut) == 0 and self._quiet(0)(),
            self._state(),
            HOLD_CYCLES,
        )
        pin = PINS[0]
        self.drive(pin, 0)
        await self.program(pin, TYPE_RISING, arm=True, mask=True)
        await self._edge(pin)
        await self.wait_outputs("disarmed_control", 1 << pin)
        await self._end_trial(pin)
        for other in PINS:
            self.drive(other, 0)
        self.mark("DISARMED")
        return (
            f"pins {PINS} with interrupt_enable clear and the mask set: a high level and then a "
            f"rising edge on every pad left the raw bits, pending bits and lines 0 for "
            f"{HOLD_CYCLES} cycles each; armed again, pin {pin}'s next edge latched"
        )

    async def _s_type_change(self) -> str:
        dut = cocotb.top
        pin = PRIORITY_PIN
        self.drive(pin, 1)
        order = (TYPE_LEVEL_LOW, TYPE_LEVEL_HIGH, TYPE_FALLING, TYPE_RISING, TYPE_LEVEL_HIGH)
        for irq_type in order:
            await self.program(pin, irq_type, arm=False, mask=True)
            self.drive(pin, 0 if irq_type == TYPE_FALLING else 1)
            await self.hold(
                f"type{irq_type}",
                lambda: self.raw_vector(dut) == 0 and self._quiet(0)(),
                self._state(),
                HOLD_CYCLES,
            )
        got = await self.status(pin, "TYPE_CHANGE")
        assert got == 0, f"pin {pin}: INTERRUPT_STATUS 0x{got:08x} after disarmed type changes"
        self.drive(pin, 0)
        self.mark("TYPE_CHANGE")
        return (
            f"pin {pin} disarmed with the mask set: interrupt_type stepped through "
            f"{[t >> TYPE_BP for t in order]} with the pad moving between them latched nothing and "
            f"INTERRUPT_STATUS read 0x{got:x}"
        )

    async def body(self) -> None:
        await self._s_baseline()
        self.chk("LATCH_UNMASKED", "CHK-GPIO-PEND-LATCH-UNMASKED", await self._s_latch_unmasked())
        self.chk("MASK_RAISES", "CHK-GPIO-PEND-MASK-RAISES", await self._s_mask_raises())
        self.chk("WRITE_ZERO", "CHK-GPIO-PEND-WRITE-ZERO", await self._s_write_zero())
        self.chk("W1C_ONE", "CHK-GPIO-PEND-W1C-ONE", await self._s_w1c_one())
        self.chk("TEST_SETS", "CHK-GPIO-PEND-TEST-SETS", await self._s_test_sets())
        self.chk("LEVEL_RESET", "CHK-GPIO-PEND-LEVEL-RESET", await self._s_level_reset())
        self.chk("SET_WINS", "CHK-GPIO-PEND-SET-WINS", await self._s_set_wins())
        self.chk("DISARMED", "CHK-GPIO-PEND-DISARMED", await self._s_disarmed())
        self.chk("TYPE_CHANGE", "CHK-GPIO-PEND-TYPE-CHANGE", await self._s_type_change())
        await self.release(PINS)
        self.mark("RESTORE")
        self.assert_all_reachable(self.accesses, "GPIO_IRQ_PENDING")
        self.nonvac()
