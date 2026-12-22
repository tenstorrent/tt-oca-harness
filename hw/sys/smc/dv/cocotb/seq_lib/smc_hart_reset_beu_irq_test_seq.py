# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A debug-module hart reset does not strand the hart's bus-error interrupt in the PLIC gateway.

Sources: hw/sys/smc/doc/interrupts.adoc (core BEU PLIC outputs 0-3 are PLIC IDs 333-336),
hw/sys/smc/doc/clk_rst.adoc (the hart reset request from the debug module resets one tile),
hw/sys/smc/regs/blocks/bus_error_unit/bus_error_unit.rdl.

The debug module raises the hart reset request from a TCK-clocked register. The tile reset it
drives clears the tile's bus-error interrupt, which reaches the PLIC gateway without a
synchronizer. A reset that clears the interrupt on a PLIC sampling edge leaves the gateway with
the interrupt in flight and nothing pending, so the tile's later bus-error interrupts never
pend. Zero-delay simulation samples the interrupt identically in both gateway flops, so the
race itself cannot be shown; what is checked is the property that rules it out: the tile reset
asserts on a `clk_smc_i` edge, a fixed number of cycles after the debug module's register sets.
The interrupt of core 0 is then raised, claimed and completed once before the reset and once
after it.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, Edge, RisingEdge
from cocotb.utils import get_sim_time

from .smc_addr_map import smc_addr, smc_indexed_addr
from .smc_dm_sba_utils import SmcDmSba
from .smc_ecc_l1_cache_beu_test_seq import (
    EVT_ICACHE_CORRECTABLE,
    ONE_BIT,
    _SmcL1CacheBeuSeq,
)
from .smc_ecc_poke_utils import POKE_ICACHE_DATA

DMI_DMCONTROL = 0x10
DMCONTROL_DMACTIVE = 1 << 0
DMCONTROL_HARTRESET = 1 << 29
CORE = 0
# PLIC ID of core 0's BEU (interrupts.adoc).
BEU_SOURCE = 333
PLIC = "SMC_TOP_SMC_CLUSTER_PLIC_"
# The edge that first samples the register is the first stage of the request's three-flop
# synchronizer into clk_smc_i; the tile reset asserts two edges later.
MIN_LATENCY_CYCLES = 2
_PEND_BOUND_CYCLES = 40_000
_RESET_BOUND_CYCLES = 1_000
_SETTLE_CYCLES = 50
_WORD = 8


def _beu_plic_enable() -> int:
    return smc_addr(f"SMC_TOP_SMC_CLUSTER_CORE{CORE}_BEU_PLIC_ENABLE_BASE_ADDR")


def _priority() -> int:
    return smc_indexed_addr(PLIC + "PRIORITY_BASE_ADDR", BEU_SOURCE)


def _enable_word() -> int:
    return smc_indexed_addr(PLIC + f"CORE{CORE}_MEIP_ENABLE_BASE_ADDR", BEU_SOURCE // 32)


def _claim() -> int:
    return smc_addr(PLIC + f"CORE{CORE}_MEIP_CLAIM_COMPLETE_BASE_ADDR")


class smc_hart_reset_beu_irq_test_seq(_SmcL1CacheBeuSeq):
    """Raise core 0's BEU interrupt, reset core 0 through the Debug Module, raise it again."""

    def __init__(self, name: str = "smc_hart_reset_beu_irq_test_seq") -> None:
        super().__init__(name)
        self._sba: SmcDmSba | None = None
        self.cycle = 0
        self.dm_rise_cycle: int | None = None
        self.tile_fall_cycle: int | None = None
        self.tile_fall_time: int | None = None
        self.clk_edges: list[int] = []

    async def _count_cycles(self) -> None:
        clk = cocotb.top.clk_smc_i
        while True:
            await RisingEdge(clk)
            self.cycle += 1
            if len(self.clk_edges) < 2:
                self.clk_edges.append(get_sim_time("ps"))

    async def _watch_dm_reset(self) -> None:
        """Stamp the cycle the debug module's register for the core sets."""
        dut = cocotb.top
        while True:
            await RisingEdge(dut.clk_smc_i)
            if int(dut.tb_cpu_hart_reset_dm.value) >> CORE & 1:
                self.dm_rise_cycle = self.cycle
                return

    async def _watch_tile_reset(self) -> None:
        """Stamp the cycle and the time the tile reset of the core asserts."""
        dut = cocotb.top
        while True:
            await Edge(dut.tb_cpu_tile_resets_n)
            if not int(dut.tb_cpu_tile_resets_n.value) >> CORE & 1:
                self.tile_fall_cycle = self.cycle
                self.tile_fall_time = get_sim_time("ps")
                return

    async def _enable_beu_interrupt(self, label: str) -> None:
        assert self._sba is not None
        await self._sba.write(f"{label}_PLIC_PRIORITY", _priority(), 1)
        await self._sba.write(f"{label}_PLIC_ENABLE", _enable_word(), 1 << (BEU_SOURCE % 32))
        await self._sba.write(
            f"{label}_BEU_PLIC_ENABLE", _beu_plic_enable(), 1 << EVT_ICACHE_CORRECTABLE, _WORD
        )

    async def _await_pending(self, label: str) -> None:
        clk = cocotb.top.clk_smc_i
        for _ in range(_PEND_BOUND_CYCLES):
            if int(cocotb.top.tb_plic_pending_333.value):
                return
            await ClockCycles(clk, 1)
        raise AssertionError(
            f"{label}: PLIC source {BEU_SOURCE} did not pend within {_PEND_BOUND_CYCLES} cycles "
            f"of an I-cache parity error on core {CORE}"
        )

    async def _claim_and_complete(self, label: str) -> None:
        assert self._sba is not None
        got = await self._sba.read(f"{label}_CLAIM", _claim())
        assert got == BEU_SOURCE, (
            f"{label}: claim on core {CORE}'s MEIP context read {got}, expected {BEU_SOURCE}"
        )
        # The BEU holds its interrupt until the loop clears the event; a complete before that
        # lets the source pend again.
        await self._arm(f"{label}_CLR")
        await self._sba.write(f"{label}_COMPLETE", _claim(), BEU_SOURCE)
        await ClockCycles(cocotb.top.clk_smc_i, _SETTLE_CYCLES)
        assert not int(cocotb.top.tb_plic_pending_333.value), (
            f"{label}: source {BEU_SOURCE} pends after its claim and complete with the BEU clear"
        )

    async def _raise_claim_complete(self, label: str) -> None:
        await self._arm(label)
        await self._enable_beu_interrupt(label)
        await self._poke_both_codewords(POKE_ICACHE_DATA, ONE_BIT, f"ICACHE_{label}")
        await self._await_pending(label)
        await self._claim_and_complete(label)

    async def body(self) -> None:
        dut = cocotb.top
        clk = dut.clk_smc_i
        await self._boot_and_baseline()
        self._sba = SmcDmSba(self, "smc_hart_reset_beu_irq_sba")
        await self._sba.open()
        cocotb.start_soon(self._count_cycles())

        await self._raise_claim_complete("BEFORE")
        self._chk(
            "CHK-HART-RESET-BEU-IRQ-BEFORE",
            f"an I-cache parity error on core {CORE} pended PLIC source {BEU_SOURCE}; the claim "
            f"read {BEU_SOURCE} and the complete cleared it",
        )

        # Leave the interrupt asserted across the reset: the core's own BEU holds it.
        await self._arm("DURING")
        await self._enable_beu_interrupt("DURING")
        await self._poke_both_codewords(POKE_ICACHE_DATA, ONE_BIT, "ICACHE_DURING")
        await self._await_pending("DURING")
        hartsel = CORE << 16
        cocotb.start_soon(self._watch_dm_reset())
        cocotb.start_soon(self._watch_tile_reset())
        await self._sba.dmi_write(DMI_DMCONTROL, DMCONTROL_DMACTIVE | DMCONTROL_HARTRESET | hartsel)
        for _ in range(_RESET_BOUND_CYCLES):
            if self.tile_fall_cycle is not None:
                break
            await ClockCycles(clk, 1)
        assert self.tile_fall_cycle is not None, (
            f"the tile reset of core {CORE} did not assert within {_RESET_BOUND_CYCLES} cycles "
            "of a debug module hart reset"
        )
        await self._sba.dmi_write(DMI_DMCONTROL, DMCONTROL_DMACTIVE | hartsel)
        assert self.dm_rise_cycle is not None, "the debug module's hart reset register never set"
        latency = self.tile_fall_cycle - self.dm_rise_cycle
        period = self.clk_edges[1] - self.clk_edges[0]
        on_edge = (self.tile_fall_time - self.clk_edges[0]) % period == 0
        assert latency >= MIN_LATENCY_CYCLES and on_edge, (
            f"the tile reset of core {CORE} asserted {latency} clk_smc_i cycles after the debug "
            f"module's hart reset register set (on a clk_smc_i edge: {on_edge}), expected "
            f"at least {MIN_LATENCY_CYCLES} and on an edge: it is launched by the TCK domain"
        )
        self._chk(
            "CHK-HART-RESET-TILE-ON-CLK",
            f"the tile reset of core {CORE} asserted {latency} clk_smc_i cycles after the debug "
            f"module's hart reset register set, on a clk_smc_i edge",
        )

        await ClockCycles(clk, _RESET_BOUND_CYCLES)
        await self._claim_and_complete("AFTER_RESET_HELD")

        await self._raise_claim_complete("AFTER")
        self._chk(
            "CHK-HART-RESET-BEU-IRQ-AFTER",
            f"after a hart reset taken with source {BEU_SOURCE} pending, claimed and completed, "
            f"a new I-cache parity error on core {CORE} pended it again; the claim read "
            f"{BEU_SOURCE}",
        )
