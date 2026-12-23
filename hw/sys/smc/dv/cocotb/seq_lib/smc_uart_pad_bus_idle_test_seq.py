# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The pad bus bits and the idle inputs of UART1, UART2 and UART3, and three undriven pads.

`smc_uart_pad_mux_enable_test` grades the pads of UART0 only. This sequence grades the other three
wrapper instances at the pad buses the bench exposes (`tb_lsio_interface_select`,
`tb_core2pad_en_o`, `tb_core2pad_o`) and at the UART registers, without a UART VIP.

Sources:

* `hw/ip/uart/uart_log_engine_wrap/regs/uart_log_engine_ctrl.rdl`, `CTRL.UART_EN`: the LSIO
  request of the RX, TX, RTS and CTS pads of the instance, reset value 0; while it is clear the
  pads follow the GPIO selection and the receive and CTS inputs read high, the serial idle level,
  so the receiver sees no start bit and `MSR.CTS` reads 0.
* `hw/sys/smc/doc/periphs.adoc`, "Peripheral Parameter Settings": `LSIO_PAD2CORE_IDLE` is 1 on the
  UART RX and CTS pads.
* `hw/ip/gpio/doc/architecture.adoc`, "Data and Direction Ownership": a hardware LSIO request
  outranks the register sources, and with no owner the controller gives output data 0 and TX
  disabled.
* `hw/ip/uart/uart_16550/regs/uart_16550_main.rdl`: `MCR.RTS`, `MSR.CTS`, `LCR.SET_BREAK` ("forces
  the `tx_o` output to `0`"), `LSR.BI` (the receive input at 0 for an entire frame's time) and
  `LSR.DR`.
* `doc/integrator/meta/ocah_gpio_table.csv`: the pads of `UART[n].RX`, `.TX`, `.RTS`, `.CTS`, and
  pads 59 to 61 (PWM[0] to PWM[2]).
* `hw/sys/smc/doc/periphs.adoc`, "PWM Registers": `CTRL.PAD_EN` resets to 0 and a pad whose bit is
  clear is ordinary software GPIO.

Per instance, with `UART_EN` clear and `MCR.RTS` set: none of the four pads is LSIO selected and the
TX and RTS drivers are off on 64 cycles; `MSR.CTS` reads 0 with the CTS pad low and with it high;
the RX pad held low for 40 bit times raises neither `LSR.DR` nor `LSR.BI`. With `UART_EN` set: the
four pads are LSIO selected, the TX driver is on and carries 1, the RTS driver is on and carries the
inverted `MCR.RTS`; `LCR.SET_BREAK` takes the TX pad to 0 and its clear back to 1; `MSR.CTS` follows
the CTS pad in opposite polarity; the same low level on the RX pad raises `LSR.BI` and `LSR.DR`.
Meanwhile no pad of the three other instances is selected or driven. After `UART_EN` is cleared the
four pads are released again.

Before any write, pads 59 to 61 are not LSIO selected and their drivers are off on 64 cycles: with
`PAD_EN` at its reset value the PWM claims none of them, and a pad without an owner has its driver
off. No document states whether a function owns pads 52 (Thermal Emergency N) and 58 (OCCP
Interface) at reset, so their selection is recorded as `OBS-GPIO-UNDRIVEN-DEFAULT-PADS`. While it is
0, with `DATA_CTRL` and `DATA_CTRL_ENABLE` at their reset value 0, no row of the ownership table but
the last applies, so their drivers have to be off; that is compared on 64 cycles.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, Timer
from cocotb.utils import get_sim_time

from .smc_addr_map import (
    UART_CG_EN,
    smc_addr,
    smc_indexed_addr,
    uart_16550_main_u32,
    uart_16550_wo_u32,
    uart_log_engine_ctrl_u32,
)
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_pad_table import pad_index
from .smc_uart_loopback_test_seq import CLOCK_GATE_CONTROL, LCR_8N1, LCR_DLAB

_WRAP = "SMC_TOP_SMC_UART_WRAP_UART_LOG_ENGINE_WRAP"
UART_COUNT = smc_addr(f"{_WRAP}_NUM")
#: The instances this sequence grades; instance 0 is graded by `smc_uart_pad_mux_enable_test`.
INSTANCES = tuple(range(1, UART_COUNT))
PAD_ROLES = ("RX", "TX", "RTS", "CTS")
#: Pads the PWM leaves to software GPIO while `CTRL.PAD_EN` holds its reset value 0.
UNDRIVEN_FUNCTIONS = ("PWM[0]", "PWM[1]", "PWM[2]")
UNDRIVEN_PADS = tuple(pad_index(function) for function in UNDRIVEN_FUNCTIONS)
#: Pads whose owner at reset no document states: the selection is recorded, the driver is
#: compared while the pad is not selected.
RECORDED_FUNCTIONS = ("Thermal Emergency N", "OCCP Interface")

UART_EN = uart_log_engine_ctrl_u32("UART_LOG_ENGINE_CTRL__CTRL__UART_EN_bm")
LCR_SET_BREAK = uart_16550_main_u32("UART_16550_MAIN__LCR__SET_BREAK_bm")
LSR_DR = uart_16550_main_u32("UART_16550_MAIN__LSR__DR_bm")
LSR_BI = uart_16550_main_u32("UART_16550_MAIN__LSR__BI_bm")
MCR_RTS = uart_16550_main_u32("UART_16550_MAIN__MCR__RTS_bm")
MSR_CTS = uart_16550_main_u32("UART_16550_MAIN__MSR__CTS_bm")
FCR_RX_RESET = uart_16550_wo_u32("UART_16550_MAIN_WO__FCR__FIFO_ENABLE_bm") | uart_16550_wo_u32(
    "UART_16550_MAIN_WO__FCR__RCVR_FIFO_RESET_bm"
)

#: Divisor latch value of the graded instances.
DIVISOR = 1
#: Upper bound of one bit time in peripheral clock periods: 16 samples of DIVISOR periods.
BIT_PERIPH_CLOCKS = 16 * DIVISOR
#: Bit times the RX pad is held low: four 8N1 frames of ten bits.
BREAK_BITS = 40
#: `clk_smc_i` cycles a pad bus may take to follow a register write, and the length of a hold.
PAD_BOUND = 64
STEP_ORDER = ("S1",) + tuple(f"U{n}" for n in INSTANCES) + ("S9",)
CHK_ORDER = (
    "CHK-GPIO-UNDRIVEN-DEFAULT-PADS",
    "CHK-UART-PADBUS-RELEASED",
    "CHK-UART-PADBUS-INPUT-IDLE",
    "CHK-UART-PADBUS-SELECTED",
    "CHK-UART-PADBUS-ISOLATED",
    "CHK-UART-PADBUS-RTS",
    "CHK-UART-PADBUS-TX",
    "CHK-UART-PADBUS-CTS",
    "CHK-UART-PADBUS-RX",
)

SELECT = "tb_lsio_interface_select"
DRIVER = "tb_core2pad_en_o"
DATA = "tb_core2pad_o"


def _reg(name: str, instance: int) -> int:
    return smc_indexed_addr(f"{_WRAP}_UART_{name}_BASE_ADDR", instance)


def _ctrl(instance: int) -> int:
    return smc_indexed_addr(f"{_WRAP}_UART_LOG_ENGINE_CTRL_CTRL_BASE_ADDR", instance)


def _pads(instance: int) -> dict[str, int]:
    return {role: pad_index(f"UART[{instance}].{role}") for role in PAD_ROLES}


class smc_uart_pad_bus_idle_test_seq(SmcCsrSeq):
    """Grade the pad bus bits and idle inputs of UART1 to UART3 with `UART_EN` clear and set."""

    def __init__(self, name: str = "smc_uart_pad_bus_idle_test_seq") -> None:
        super().__init__(name)
        self.steps: list[tuple[str, int]] = []
        self.chk_seen: list[str] = []
        self.notes: dict[str, list[str]] = {token: [] for token in CHK_ORDER}
        self.cg_saved = 0
        self.ctrl_saved: dict[int, int] = {}
        self.break_ns = 0

    def _mark(self, step: str) -> None:
        self.steps.append((step, int(get_sim_time("ps"))))

    @staticmethod
    def _bus_bit(name: str, pad: int) -> int:
        value = getattr(cocotb.top, name).value
        assert value.is_resolvable, f"{name} is X/Z"
        return (int(value) >> pad) & 1

    def drive_pad(self, label: str, pad: int, level: int | None) -> None:
        """Drive ``pad`` to ``level`` through the top-level pad pins, or release it."""
        del label
        dut = cocotb.top
        mask = 1 << pad
        en = int(dut.tb_gpio_ext_drive_en.value)
        val = int(dut.tb_gpio_ext_drive_value.value)
        if level is None:
            dut.tb_gpio_ext_drive_en.value = en & ~mask
            dut.tb_gpio_ext_drive_value.value = val & ~mask
            return
        dut.tb_gpio_ext_drive_en.value = en | mask
        dut.tb_gpio_ext_drive_value.value = (val | mask) if level else (val & ~mask)

    async def _await_bits(self, label: str, want: dict[tuple[str, int], int]) -> int:
        """clk_smc_i cycles until every (bus, pad) reads its wanted value; expiry raises."""
        for cycle in range(PAD_BOUND):
            await RisingEdge(cocotb.top.clk_smc_i)
            if all(self._bus_bit(name, pad) == level for (name, pad), level in want.items()):
                return cycle + 1
        got = {f"{name}[{pad}]": self._bus_bit(name, pad) for (name, pad) in want}
        raise AssertionError(f"{label}: {got} after {PAD_BOUND} clk_smc_i cycles, want {want}")

    async def _hold_bits(self, label: str, want: dict[tuple[str, int], int]) -> None:
        """Every (bus, pad) reads its wanted value on each of PAD_BOUND clk_smc_i cycles."""
        for cycle in range(PAD_BOUND):
            await RisingEdge(cocotb.top.clk_smc_i)
            for (name, pad), level in want.items():
                got = self._bus_bit(name, pad)
                assert got == level, (
                    f"{label}: {name}[{pad}] reads {got} on cycle {cycle + 1}, want {level}"
                )

    async def _set_uart_en(self, label: str, instance: int, value: int) -> None:
        await self.csr_write(label, _ctrl(instance), value)
        got = await self.csr_read(f"{label}_RB", _ctrl(instance))
        assert got & UART_EN == value, (
            f"{label}: CTRL.UART_EN of instance {instance} reads {got & UART_EN} after writing "
            f"{value}"
        )

    async def _msr_cts(self, label: str, instance: int) -> int:
        # The first read clears a stale DCTS; the second carries the level.
        await self.csr_read(f"{label}_MSR_CLR", _reg("MSR", instance))
        return int(bool(await self.csr_read(f"{label}_MSR", _reg("MSR", instance)) & MSR_CTS))

    async def _await_cts(self, label: str, instance: int, want: int) -> int:
        for read in range(1, PAD_BOUND + 1):
            if await self._msr_cts(label, instance) == want:
                return read
        raise AssertionError(f"{label}: MSR.CTS never read {want} in {PAD_BOUND} reads")

    async def _rx_low(self, label: str, instance: int, rx_pad: int) -> int:
        """Reset the receive FIFO, hold the RX pad low for BREAK_BITS bit times, return LSR."""
        await self.csr_write(f"{label}_FCR", _reg("IIR", instance), FCR_RX_RESET)
        before = await self.csr_read(f"{label}_LSR_BEFORE", _reg("LSR", instance))
        assert not before & (LSR_DR | LSR_BI), (
            f"{label}: LSR reads 0x{before:02x} after the receive-FIFO reset with the RX pad high"
        )
        self.drive_pad(f"{label}_LOW", rx_pad, 0)
        await Timer(self.break_ns, "ns")
        lsr = await self.csr_read(f"{label}_LSR", _reg("LSR", instance))
        self.drive_pad(f"{label}_HIGH", rx_pad, 1)
        await Timer(self.break_ns, "ns")
        await self.csr_write(f"{label}_FCR_CLEAN", _reg("IIR", instance), FCR_RX_RESET)
        return int(lsr)

    # -- S1: the undriven pads and the setup ----------------------------------

    async def _s1(self) -> None:
        want = {}
        for pad in UNDRIVEN_PADS:
            want[(SELECT, pad)] = 0
            want[(DRIVER, pad)] = 0
        await self._hold_bits("S1_UNDRIVEN", want)
        self.notes["CHK-GPIO-UNDRIVEN-DEFAULT-PADS"].append(
            f"pads {list(UNDRIVEN_PADS)} ({', '.join(UNDRIVEN_FUNCTIONS)}): lsio_select=0 and "
            f"core2pad_en=0 on each of {PAD_BOUND} clk_smc_i cycles before any write"
        )
        recorded = {pad_index(function): function for function in RECORDED_FUNCTIONS}
        selected = dict.fromkeys(recorded, 0)
        for cycle in range(PAD_BOUND):
            await RisingEdge(cocotb.top.clk_smc_i)
            for pad, function in recorded.items():
                select = self._bus_bit(SELECT, pad)
                selected[pad] += select
                assert select or not self._bus_bit(DRIVER, pad), (
                    f"pad {pad} ({function}) is driven before any write on cycle {cycle + 1} "
                    f"although no LSIO function selects it; a pad without an owner has its "
                    f"driver off"
                )
        self.notes["CHK-GPIO-UNDRIVEN-DEFAULT-PADS"][-1] += (
            f"; pads {list(recorded)} ({', '.join(RECORDED_FUNCTIONS)}): core2pad_en=0 on each of "
            f"the next {PAD_BOUND} cycles on which the pad is not selected"
        )
        for pad, function in recorded.items():
            cocotb.log.info(
                "OBS-GPIO-UNDRIVEN-DEFAULT-PADS: pad %d (%s): lsio_select=1 on %d of %d cycles "
                "before any write (not graded)",
                pad,
                function,
                selected[pad],
                PAD_BOUND,
            )
        periph_ns = int(getattr(self.cfg, "periph_clk_period_ns", 10) or 10)
        self.break_ns = BREAK_BITS * BIT_PERIPH_CLOCKS * periph_ns
        self.cg_saved = await self.csr_read("UART_CG_SAVE", CLOCK_GATE_CONTROL)
        await self.csr_write("UART_UNGATE", CLOCK_GATE_CONTROL, self.cg_saved & ~UART_CG_EN)
        for instance in range(UART_COUNT):
            self.ctrl_saved[instance] = await self.csr_read(
                f"U{instance}_CTRL_SAVE", _ctrl(instance)
            )
            await self._set_uart_en(f"U{instance}_CTRL_CLEAR", instance, 0)
        for instance in INSTANCES:
            await self.csr_write(f"U{instance}_LCR_DLAB", _reg("LCR", instance), LCR_8N1 | LCR_DLAB)
            await self.csr_write(f"U{instance}_DLL", _reg("RBR", instance), DIVISOR)
            await self.csr_write(f"U{instance}_DLM", _reg("IER", instance), 0)
            await self.csr_write(f"U{instance}_LCR_8N1", _reg("LCR", instance), LCR_8N1)
        cocotb.log.info(
            "UART pad bus: instances %s, periph_clk=%d ns, RX low hold %d ns (%d bit times)",
            list(INSTANCES),
            periph_ns,
            self.break_ns,
            BREAK_BITS,
        )

    # -- one instance ---------------------------------------------------------

    def _others(self, instance: int) -> dict[tuple[str, int], int]:
        want = {}
        for other in range(UART_COUNT):
            if other == instance:
                continue
            pads = _pads(other)
            for pad in pads.values():
                want[(SELECT, pad)] = 0
            want[(DRIVER, pads["TX"])] = 0
            want[(DRIVER, pads["RTS"])] = 0
        return want

    async def _released_leg(self, n: int, pads: dict[str, int]) -> None:
        tag = f"U{n}_OFF"
        self.drive_pad(f"{tag}_RX_HIGH", pads["RX"], 1)
        self.drive_pad(f"{tag}_CTS_HIGH", pads["CTS"], 1)
        await self.csr_write(f"{tag}_MCR_RTS", _reg("MCR", n), MCR_RTS)
        want = {(SELECT, pad): 0 for pad in pads.values()}
        want[(DRIVER, pads["TX"])] = 0
        want[(DRIVER, pads["RTS"])] = 0
        await self._hold_bits(f"{tag}_RELEASED", want)
        self.notes["CHK-UART-PADBUS-RELEASED"].append(
            f"UART{n} UART_EN=0 MCR.RTS=1: lsio_select=0 on pads {list(pads.values())}, "
            f"core2pad_en=0 on TX pad {pads['TX']} and RTS pad {pads['RTS']} on {PAD_BOUND} cycles"
        )

        self.drive_pad(f"{tag}_CTS_LOW", pads["CTS"], 0)
        await ClockCycles(cocotb.top.clk_smc_i, PAD_BOUND)
        cts_low = await self._msr_cts(f"{tag}_CTS_PAD0", n)
        self.drive_pad(f"{tag}_CTS_HIGH_AGAIN", pads["CTS"], 1)
        await ClockCycles(cocotb.top.clk_smc_i, PAD_BOUND)
        cts_high = await self._msr_cts(f"{tag}_CTS_PAD1", n)
        assert (cts_low, cts_high) == (0, 0), (
            f"UART{n} with UART_EN=0: MSR.CTS read {cts_low} with pad {pads['CTS']} low and "
            f"{cts_high} with it high; the CTS input of a deselected UART reads high, the idle "
            f"level, so MSR.CTS reads 0"
        )
        lsr = await self._rx_low(f"{tag}_RX", n, pads["RX"])
        assert not lsr & (LSR_DR | LSR_BI), (
            f"UART{n} with UART_EN=0: LSR reads 0x{lsr:02x} after pad {pads['RX']} was low for "
            f"{BREAK_BITS} bit times; the receive input of a deselected UART reads high, the idle "
            f"level, so no start bit opens a frame"
        )
        self.notes["CHK-UART-PADBUS-INPUT-IDLE"].append(
            f"UART{n} UART_EN=0: MSR.CTS={cts_low} with pad {pads['CTS']} low and {cts_high} with "
            f"it high; LSR=0x{lsr:02x} (DR=0, BI=0) after pad {pads['RX']} low for {self.break_ns} "
            f"ns"
        )

    async def _selected_leg(self, n: int, pads: dict[str, int]) -> None:
        tag = f"U{n}_ON"
        await self._set_uart_en(f"{tag}_UART_EN", n, UART_EN)
        want = {(SELECT, pad): 1 for pad in pads.values()}
        want[(DRIVER, pads["TX"])] = 1
        want[(DATA, pads["TX"])] = 1
        want[(DRIVER, pads["RTS"])] = 1
        want[(DATA, pads["RTS"])] = 0
        cycles = await self._await_bits(f"{tag}_SELECTED", want)
        self.notes["CHK-UART-PADBUS-SELECTED"].append(
            f"UART{n} UART_EN=1 MCR.RTS=1: lsio_select=1 on pads {list(pads.values())}, TX pad "
            f"{pads['TX']} core2pad_en=1 core2pad=1, RTS pad {pads['RTS']} core2pad_en=1 "
            f"core2pad=0 in {cycles} cycles"
        )

        others = self._others(n)
        await self._hold_bits(f"{tag}_ISOLATED", others)
        self.notes["CHK-UART-PADBUS-ISOLATED"].append(
            f"UART{n} selected: lsio_select=0 on the {sum(1 for k in others if k[0] == SELECT)} "
            f"pads of the other instances and core2pad_en=0 on their TX and RTS pads on "
            f"{PAD_BOUND} cycles"
        )

        await self.csr_write(f"{tag}_MCR_RTS_CLR", _reg("MCR", n), 0)
        cycles = await self._await_bits(
            f"{tag}_RTS_HIGH", {(DRIVER, pads["RTS"]): 1, (DATA, pads["RTS"]): 1}
        )
        self.notes["CHK-UART-PADBUS-RTS"].append(
            f"UART{n}: MCR.RTS=1 gave core2pad[{pads['RTS']}]=0, MCR.RTS=0 gave 1 in {cycles} cycles"
        )

        await self.csr_write(f"{tag}_LCR_BREAK", _reg("LCR", n), LCR_8N1 | LCR_SET_BREAK)
        low = await self._await_bits(
            f"{tag}_TX_BREAK", {(DRIVER, pads["TX"]): 1, (DATA, pads["TX"]): 0}
        )
        await self.csr_write(f"{tag}_LCR_BREAK_CLR", _reg("LCR", n), LCR_8N1)
        high = await self._await_bits(
            f"{tag}_TX_IDLE", {(DRIVER, pads["TX"]): 1, (DATA, pads["TX"]): 1}
        )
        self.notes["CHK-UART-PADBUS-TX"].append(
            f"UART{n}: LCR.SET_BREAK=1 gave core2pad[{pads['TX']}]=0 in {low} cycles, "
            f"SET_BREAK=0 gave 1 in {high} cycles"
        )

        self.drive_pad(f"{tag}_CTS_LOW", pads["CTS"], 0)
        low = await self._await_cts(f"{tag}_CTS_PAD0", n, 1)
        self.drive_pad(f"{tag}_CTS_HIGH", pads["CTS"], 1)
        high = await self._await_cts(f"{tag}_CTS_PAD1", n, 0)
        self.notes["CHK-UART-PADBUS-CTS"].append(
            f"UART{n}: pad {pads['CTS']} low gave MSR.CTS=1 in {low} reads, high gave 0 in {high} "
            f"reads"
        )

        lsr = await self._rx_low(f"{tag}_RX", n, pads["RX"])
        assert lsr & LSR_BI and lsr & LSR_DR, (
            f"UART{n} with UART_EN=1: LSR reads 0x{lsr:02x} after pad {pads['RX']} was low for "
            f"{BREAK_BITS} bit times, want BI and DR set"
        )
        self.notes["CHK-UART-PADBUS-RX"].append(
            f"UART{n}: pad {pads['RX']} low for {self.break_ns} ns gave LSR=0x{lsr:02x} (BI=1, DR=1)"
        )

    async def _instance(self, n: int) -> None:
        pads = _pads(n)
        await self._released_leg(n, pads)
        await self._selected_leg(n, pads)
        await self._set_uart_en(f"U{n}_RELEASE_UART_EN", n, 0)
        want = {(SELECT, pad): 0 for pad in pads.values()}
        want[(DRIVER, pads["TX"])] = 0
        want[(DRIVER, pads["RTS"])] = 0
        await self._await_bits(f"U{n}_RELEASE", want)
        await self._hold_bits(f"U{n}_RELEASE_HOLD", want)
        self.notes["CHK-UART-PADBUS-RELEASED"].append(
            f"UART{n} UART_EN cleared again: the same six bits read 0 on {PAD_BOUND} cycles"
        )
        self.drive_pad(f"U{n}_RX_FREE", pads["RX"], None)
        self.drive_pad(f"U{n}_CTS_FREE", pads["CTS"], None)

    # -- S9: restore and report -----------------------------------------------

    async def _s9(self) -> None:
        for instance, saved in self.ctrl_saved.items():
            await self.csr_write(f"U{instance}_CTRL_RESTORE", _ctrl(instance), saved)
        await self.csr_write("UART_CG_RESTORE", CLOCK_GATE_CONTROL, self.cg_saved)
        await ClockCycles(cocotb.top.clk_smc_i, 2)

    def _report(self) -> None:
        assert tuple(s for s, _ in self.steps) == STEP_ORDER, f"step order {self.steps}"
        stamps = [ps for _, ps in self.steps]
        assert all(b > a for a, b in zip(stamps, stamps[1:])), f"stamps not increasing {stamps}"
        per_instance = len(INSTANCES)
        assert per_instance == 3, f"instances graded {INSTANCES}, want UART1, UART2 and UART3"
        for token in CHK_ORDER:
            notes = self.notes[token]
            want = {
                "CHK-GPIO-UNDRIVEN-DEFAULT-PADS": 1,
                "CHK-UART-PADBUS-RELEASED": 2 * per_instance,
            }.get(token, per_instance)
            assert len(notes) == want, f"{token}: {len(notes)} observations, want {want}"
            cocotb.log.info("%s: %s", token, "; ".join(notes))
            self.chk_seen.append(token)
        assert tuple(self.chk_seen) == CHK_ORDER, f"checker lines {self.chk_seen}"
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s, step stamps strictly increasing, every checker line "
            "carries one observation per graded instance; checker lines %s; stamps %s",
            " < ".join(STEP_ORDER),
            ",".join(self.chk_seen),
            ",".join(f"{s}={ps}" for s, ps in self.steps),
        )

    async def body(self) -> None:
        await self._s1()
        self._mark("S1")
        for n in INSTANCES:
            await self._instance(n)
            self._mark(f"U{n}")
        await self._s9()
        self._mark("S9")
        self._report()
