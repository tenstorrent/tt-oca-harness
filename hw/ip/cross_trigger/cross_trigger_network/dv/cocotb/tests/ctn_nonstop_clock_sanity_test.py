# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sanity test of the separate cross-trigger clock; not a DV test.

``u_dut_nonstop`` of ``tb_top`` is a network whose ``clk_i`` stops while its own
``stop_clks_o`` is high and whose ``clk_xtrig_i`` always runs. It has the inputs
of ``u_dut``, which has one clock that never stops, so the outputs of the two
must agree at each cycle.

1. A trigger passes with both clocks running.
2. The JTAG clock stop stops ``clk_i``; a trigger still passes, to an external
   and to an internal port.
3. A reset ends the stop; ``clk_i`` runs again, and the CSRs take a new route.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from ctn_base_test import (
    E2E_LATENCY,
    EXT_WIRE_OR_STRETCH,
    NUM_CTP,
    BitWatcher,
    CtnTb,
    int_ct_matrix_port,
)

SOURCE_CTP = 0
TARGET_CTP = 1
NEW_TARGET_CTP = 2
TARGET_INT_CT = 2
STOP_LATENCY = 6
STOPPED_CYCLES = 40


class ClockCounter:
    """Count the rising edges of the clk_i of u_dut_nonstop."""

    def __init__(self, dut) -> None:
        self.edges = 0
        self._dut = dut
        cocotb.start_soon(self._run())

    async def _run(self) -> None:
        while True:
            await RisingEdge(self._dut.nonstop_clk_i)
            self.edges += 1


class OutputCompare:
    """Compare the trigger outputs of the two networks at each cycle."""

    def __init__(self, dut) -> None:
        self.samples = 0
        self._dut = dut
        self._task = cocotb.start_soon(self._run())

    async def _run(self) -> None:
        dut = self._dut
        while True:
            await FallingEdge(dut.clk)
            for name in ("ctm_src_req", "ctp_req_out_dout_en"):
                reference = int(getattr(dut, name).value)
                observed = int(getattr(dut, f"nonstop_{name}").value)
                assert observed == reference, (
                    f"nonstop_{name} 0x{observed:x} differs from {name} 0x{reference:x}"
                )
            self.samples += 1

    def check_running(self) -> None:
        """Fail if the comparison ended on a mismatch or made no comparison."""
        if self._task.done():
            self._task.result()
        assert self.samples > 0, "the output comparison made no sample"


async def _route(tb: CtnTb, target_ctp: int) -> None:
    await tb.config_ctp(SOURCE_CTP, mode=0, stretch=EXT_WIRE_OR_STRETCH)
    await tb.config_ctp(target_ctp, mode=0, stretch=EXT_WIRE_OR_STRETCH)
    await tb.route(target_ctp, 1 << SOURCE_CTP)
    await tb.route(int_ct_matrix_port(TARGET_INT_CT), 1 << SOURCE_CTP)


async def _trigger(tb: CtnTb, compare: OutputCompare, target_ctp: int, what: str) -> None:
    """Pull the source wire once; each target of u_dut_nonstop must fire once."""
    dut = tb.dut
    external = BitWatcher(tb, dut.nonstop_ctp_req_out_dout_en, target_ctp, "external").start()
    internal = BitWatcher(tb, dut.nonstop_ctm_src_req, TARGET_INT_CT, "internal").start()
    await tb.assert_wire(SOURCE_CTP)
    await ClockCycles(dut.clk, 2 * E2E_LATENCY)
    await external.stop()
    await internal.stop()
    assert external.pulses == 1, f"{what}: external target fired {external.pulses} times"
    assert external.high_samples == EXT_WIRE_OR_STRETCH + 1, (
        f"{what}: external pulse of {external.high_samples} cycles"
    )
    assert internal.pulses == 1, f"{what}: internal target fired {internal.pulses} times"
    compare.check_running()


@cocotb.test()
async def ctn_nonstop_clock_sanity_test(dut) -> None:
    """Triggers pass while clk_i is stopped, and clk_i runs again after a reset."""
    assert NUM_CTP > NEW_TARGET_CTP
    tb = CtnTb(dut, name="ctn_nonstop_clock_sanity_test")
    await tb.start()
    clock = ClockCounter(dut)
    compare = OutputCompare(dut)
    await _route(tb, TARGET_CTP)

    tb.log.info("1: both clocks run")
    edges = clock.edges
    await _trigger(tb, compare, TARGET_CTP, "clocks running")
    assert clock.edges > edges, "clk_i of u_dut_nonstop does not run"

    tb.log.info("2: JTAG clock stop")
    dut.jtag_clock_stop.value = 1
    await tb.wait_bit(dut.nonstop_stop_clks, 0, 1, STOP_LATENCY, "stop request")
    await ClockCycles(dut.clk, 2)
    edges = clock.edges
    await _trigger(tb, compare, TARGET_CTP, "clk_i stopped")
    await ClockCycles(dut.clk, STOPPED_CYCLES)
    assert clock.edges == edges, f"clk_i had {clock.edges - edges} edges during the stop"

    tb.log.info("3: a reset ends the stop")
    dut.rst_n.value = 0
    dut.jtag_clock_stop.value = 0
    await ClockCycles(dut.clk, 5)
    dut.rst_n.value = 1
    await ClockCycles(dut.clk, 5)
    assert int(dut.nonstop_stop_clks.value) == 0, "stop_clks_o is high after the reset"
    edges = clock.edges
    await _route(tb, NEW_TARGET_CTP)
    await _trigger(tb, compare, NEW_TARGET_CTP, "after the reset")
    assert clock.edges > edges, "clk_i of u_dut_nonstop does not run after the reset"
