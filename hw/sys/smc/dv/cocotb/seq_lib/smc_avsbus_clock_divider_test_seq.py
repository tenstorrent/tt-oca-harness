# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Reprogramming the AVSBus clock divider and measuring the clock it produces.

`interface.adoc` "Clock Architecture": the AVS clock is `clk_reg_i` divided by
`AVS_CFG_1.CLK_DIVIDER_VALUE`, high for `CLK_DIVIDER_DUTY_CYCLE_NUMERATOR`/256
of each period, with the high time "rounded down to a whole number of
`clk_reg_i` cycles, at least one". A divisor below 2 is treated as 2 and a
numerator of 0 as 1. Out of reset the AVS clock is `clk_reg_i` divided by 8 at
a 50% duty cycle, which is what the two fields read back. In the SMC
`clk_reg_i` is the peripheral clock.

This leaf measures the AVS clock at the pad against the peripheral clock
period the bench drives: first at the reset setting, then with the divisor
written on its own, then with the numerator written on its own, then on an odd
divisor where "a 50% duty cycle is only reachable with an even divider", then
at each field's floor, and last with the register's reset values written back.
Every expected period is the divisor times the peripheral clock period, and
every expected high time is the rounded-down whole number of peripheral clock
cycles.

A divider field is written with a single register write: "A new value in
either divider field takes effect at the start of the next AVS clock period."

The observable is `tb_avs_clk_from_dut`, the AVS clock the block drives onto
its pad. Nothing else in this leaf can move it.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, Edge, First, Timer
from cocotb.utils import get_sim_time

from .smc_avsbus_protocol_utils import AVS_CFG_1, avs_field
from .smc_csr_seq_utils import SmcCsrSeq

DIVIDER_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_VALUE_bm")
DIVIDER_BP = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_VALUE_bp")
NUMERATOR_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_bm")
NUMERATOR_BP = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_bp")
STOP_ON_IDLE_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__STOP_AVS_CLOCK_ON_IDLE_bm")

#: The divider settings in use out of reset, which the two fields reset to.
RESET_DIVISOR = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_VALUE_reset")
RESET_NUMERATOR = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_reset")
#: The divisors written, each double the last so a wrong scaling cannot pass
#: as the right one, and neither equal to the reset divisor.
DIVISORS = (2 * RESET_DIVISOR, 4 * RESET_DIVISOR)
#: A quarter duty cycle: the numerator is divided by 256 to give the high
#: fraction of the period.
QUARTER_NUMERATOR = 0x40
#: The 50% numerator, half of 256.
HALF_NUMERATOR = 0x80
#: The divisor assumed for any written value below it.
MINIMUM_DIVISOR = 2
#: The numerator assumed for a written value of 0.
MINIMUM_NUMERATOR = 1
#: An odd divisor, on which the 50% numerator cannot give a half-period high time.
ODD_DIVISOR = 5
#: Edges timed per measurement.
MEASURE_PERIODS = 8
#: An AVS clock period is orders of magnitude shorter than this, so the bound
#: only catches a clock that has stopped.
EDGE_TIMEOUT_NS = 100_000
SETTLE_CYCLES = 200
#: The measured period and high time are allowed this fraction of one
#: peripheral clock cycle against the programmed ones, which covers the
#: sampling of the edges that bound a measurement.
CYCLE_TOLERANCE = 0.05


def high_cycles(divisor: int, numerator: int) -> int:
    """Peripheral clock cycles the AVS clock is high for, per `interface.adoc`."""
    divisor = max(divisor, MINIMUM_DIVISOR)
    numerator = max(numerator, MINIMUM_NUMERATOR)
    return max(divisor * numerator // 256, 1)


class smc_avsbus_clock_divider_test_seq(SmcCsrSeq):
    """A written divisor and duty cycle must reach the AVS clock at the pad."""

    def __init__(self, name: str = "smc_avsbus_clock_divider_test_seq") -> None:
        super().__init__(name)

    @staticmethod
    def _clk() -> int:
        raw = cocotb.top.tb_avs_clk_from_dut.value
        assert raw.is_resolvable, f"the AVS clock at the pad is not resolvable: {raw}"
        return int(raw)

    async def _next_edge(self, label: str) -> None:
        """Wait for either edge of the AVS clock, or fail if it has stopped."""
        result = await First(
            Edge(cocotb.top.tb_avs_clk_from_dut), Timer(EDGE_TIMEOUT_NS, unit="ns")
        )
        if not isinstance(result, Edge):
            raise AssertionError(
                f"{label}: the AVS clock at the pad did not change in {EDGE_TIMEOUT_NS} ns; "
                f"it reads {self._clk()} and the measurement below needs it running"
            )

    async def _measure(self, label: str) -> tuple[float, float]:
        """Mean period in ns, and the high fraction of it, over several periods."""
        while self._clk() != 0:
            await self._next_edge(f"{label} align low")
        await self._next_edge(f"{label} first rise")
        start = get_sim_time("ns")
        high_ns = 0.0
        rose = start
        for period in range(MEASURE_PERIODS):
            await self._next_edge(f"{label} fall {period}")
            high_ns += get_sim_time("ns") - rose
            await self._next_edge(f"{label} rise {period}")
            rose = get_sim_time("ns")
        span = rose - start
        assert span > 0, f"{label}: {MEASURE_PERIODS} AVS clock periods measured 0 ns"
        return span / MEASURE_PERIODS, high_ns / span

    async def _program(self, label: str, held: int, divisor: int, numerator: int) -> int:
        """Write one divider setting with a single register write.

        ``held`` is the AVS_CFG_1 value the register holds on entry, so the
        write moves nothing but the divider fields.
        """
        want = held & ~(DIVIDER_BM | NUMERATOR_BM)
        want |= (divisor << DIVIDER_BP) & DIVIDER_BM
        want |= (numerator << NUMERATOR_BP) & NUMERATOR_BM
        await self.csr_write(f"AVS_CFG_1_{label}", AVS_CFG_1, want)
        await self.csr_read(f"AVS_CFG_1_{label}_RB", AVS_CFG_1, expected=want)
        await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)
        return want

    async def _check(self, label: str, divisor: int, numerator: int) -> tuple[float, float]:
        """Measure the AVS clock and require the period and high time of the setting.

        Returns the measured period and high time in peripheral clock cycles.
        """
        source_ns = self.cfg.periph_clk_period_ns
        period_ns, duty = await self._measure(label)
        period = period_ns / source_ns
        high = duty * period
        want_period = max(divisor, MINIMUM_DIVISOR)
        want_high = high_cycles(divisor, numerator)
        assert abs(period - want_period) <= CYCLE_TOLERANCE, (
            f"{label}: CLK_DIVIDER_VALUE {divisor} gave an AVS clock period of {period_ns:.2f} "
            f"ns, {period:.2f} peripheral clock cycles of {source_ns:g} ns; the divider "
            f"contract gives {want_period}"
        )
        assert abs(high - want_high) <= CYCLE_TOLERANCE, (
            f"{label}: CLK_DIVIDER_VALUE {divisor} with numerator 0x{numerator:02x} gave an AVS "
            f"clock high for {high:.2f} peripheral clock cycles ({100 * duty:.1f}% of "
            f"{period_ns:.2f} ns); {numerator}/256 of the period rounded down to a whole "
            f"cycle, at least one, is {want_high}"
        )
        return period, high

    async def body(self) -> None:
        cfg1 = await self.csr_read("AVS_CFG_1_SAVE", AVS_CFG_1)
        assert (cfg1 & STOP_ON_IDLE_BM) == 0, (
            f"STOP_AVS_CLOCK_ON_IDLE is set (AVS_CFG_1=0x{cfg1:08x}); the clock would stop "
            f"between commands and a period measured across the gap would be meaningless"
        )
        divisor = (cfg1 & DIVIDER_BM) >> DIVIDER_BP
        numerator = (cfg1 & NUMERATOR_BM) >> NUMERATOR_BP
        assert (divisor, numerator) == (RESET_DIVISOR, RESET_NUMERATOR), (
            f"AVS_CFG_1 reads CLK_DIVIDER_VALUE {divisor} and CLK_DIVIDER_DUTY_CYCLE_NUMERATOR "
            f"0x{numerator:02x} before any write, not the reset values {RESET_DIVISOR} and "
            f"0x{RESET_NUMERATOR:02x} (AVS_CFG_1=0x{cfg1:08x})"
        )
        source_ns = self.cfg.periph_clk_period_ns

        # The reset setting, measured before anything is written: the fields
        # read back the settings the divider uses out of reset.
        base_period, base_high = await self._check("RESET", RESET_DIVISOR, RESET_NUMERATOR)
        cocotb.log.info(
            "CHK-AVS-CLKDIV-RESET: before any write AVS_CFG_1 read CLK_DIVIDER_VALUE %d and "
            "numerator 0x%02x, and the AVS clock at the pad measured %.2f peripheral clock "
            "cycles of %g ns per period with %.2f cycles high",
            RESET_DIVISOR,
            RESET_NUMERATOR,
            base_period,
            source_ns,
            base_high,
        )

        # Only the divisor changes. The numerator holds its reset value, so
        # the high time follows the divisor at the same fraction.
        held = cfg1
        measured: list[tuple[int, float]] = []
        highs: list[tuple[int, float]] = []
        for divisor in DIVISORS:
            held = await self._program(f"DIV{divisor}", held, divisor, RESET_NUMERATOR)
            period, high = await self._check(f"DIV{divisor}", divisor, RESET_NUMERATOR)
            measured.append((divisor, period))
            highs.append((divisor, high))
        cocotb.log.info(
            "CHK-AVS-CLKDIV-PERIOD: each written divisor reached the AVS clock at the pad, in "
            "peripheral clock cycles of %g ns: %s, against %.2f at the reset divisor of %d",
            source_ns,
            ", ".join(f"{d} -> {p:.2f}" for d, p in measured),
            base_period,
            RESET_DIVISOR,
        )
        cocotb.log.info(
            "CHK-AVS-DIVIDER-ALONE-PULSE: CLK_DIVIDER_VALUE written with the numerator left at "
            "its reset 0x%02x gave a high time of that fraction of each divisor, in peripheral "
            "clock cycles: %s",
            RESET_NUMERATOR,
            ", ".join(f"{d} -> {h:.2f}" for d, h in highs),
        )

        # Only the numerator changes now, so this leg moves the duty cycle
        # without moving the period.
        held_divisor = DIVISORS[-1]
        held = await self._program("DUTY", held, held_divisor, QUARTER_NUMERATOR)
        duty_period, duty_high = await self._check("DUTY", held_divisor, QUARTER_NUMERATOR)
        cocotb.log.info(
            "CHK-AVS-CLKDIV-DUTY: numerator 0x%02x on its own took the AVS clock to %.2f of "
            "%.2f peripheral clock cycles high at the unchanged divisor of %d",
            QUARTER_NUMERATOR,
            duty_high,
            duty_period,
            held_divisor,
        )

        # A numerator of 0 is treated as 1, and the high time is at least one
        # peripheral clock cycle.
        held = await self._program("NUM0", held, held_divisor, 0)
        _, floor_high = await self._check("NUM0", held_divisor, 0)
        cocotb.log.info(
            "CHK-AVS-CLKDIV-NUMERATOR-MINIMUM: a written numerator of 0 at divisor %d gave a "
            "high pulse of %.2f peripheral clock cycles, the one-cycle minimum",
            held_divisor,
            floor_high,
        )

        # An odd divisor with the 50% numerator. Half of five peripheral clock
        # cycles is not a whole cycle, so the high time rounds down.
        held = await self._program("ODD", held, ODD_DIVISOR, HALF_NUMERATOR)
        odd_period, odd_high = await self._check("ODD", ODD_DIVISOR, HALF_NUMERATOR)
        cocotb.log.info(
            "CHK-AVS-ODD-DIVIDER-DUTY: divisor %d with numerator 0x%02x gave a period of %.2f "
            "peripheral clock cycles with %.2f high, the half period rounded down to a whole "
            "cycle rather than the half period an even divisor reaches",
            ODD_DIVISOR,
            HALF_NUMERATOR,
            odd_period,
            odd_high,
        )

        # A divisor below the minimum is treated as the minimum.
        held = await self._program("CLAMP", held, 0, HALF_NUMERATOR)
        clamped, _ = await self._check("CLAMP", 0, HALF_NUMERATOR)
        cocotb.log.info(
            "CHK-AVS-CLKDIV-MINIMUM: a written divisor of 0 was taken as the minimum of %d, "
            "giving a period of %.2f peripheral clock cycles",
            MINIMUM_DIVISOR,
            clamped,
        )

        # Back to the reset rate, by writing the register's reset values.
        await self._program("RESTORE", held, RESET_DIVISOR, RESET_NUMERATOR)
        restored, restored_high = await self._check("RESTORE", RESET_DIVISOR, RESET_NUMERATOR)
        cocotb.log.info(
            "CHK-AVS-CLKDIV-RESTORE: the reset divisor %d and numerator 0x%02x written back "
            "returned the AVS clock to %.2f peripheral clock cycles per period with %.2f high, "
            "against %.2f with %.2f before any change",
            RESET_DIVISOR,
            RESET_NUMERATOR,
            restored,
            restored_high,
            base_period,
            base_high,
        )
