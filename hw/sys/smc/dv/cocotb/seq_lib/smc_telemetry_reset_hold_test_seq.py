# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Hold the telemetry reset on its own and require every receiver to reject ATB data.

``hw/sys/smc/doc/port_table.adoc`` gives ``rst_telemetry_ni`` as the reset of
the telemetry receiver logic, and ``clk_rst.adoc`` narrows it: it "resets the
telemetry-clock side of ``u_telemetry_receiver_wrap``", while "the receiver
core and its CSRs operate in the SMC domain". The receiver's own
``interface.adoc`` places the boundary: ATB traffic arrives on
``clk_telemetry_i`` / ``rst_telemetry_ni`` and crosses into ``clk_i`` /
``rst_ni`` "through an eight-entry asynchronous FIFO per receiver".

So with ``rst_telemetry_ni`` low and the SMC resets released, no ATB beat may
cross into a receiver, and the receiver core keeps running. For each of the
three receivers this sequence:

* sends a run of beats with the reset released and reads it back, which
  measures how many STATUS polls a beat needs to reach the buffer;
* writes ``INTR_ENABLE``, a register of the receiver core;
* holds ``rst_telemetry_ni`` low through the bench, with the cold and primary
  resets observed high, and offers every beat of a second run;
* requires ``STATUS.BUFFER_EMPTY`` to stay 1 for a window several times the
  measured latency, during the hold and again after the release, and
  ``INTR_ENABLE`` to still read what was written, so the core was not reset;
* releases the reset, sends a third run and requires exactly its beats to read
  back from ``TELEMETRY_DATA`` in order, then an empty buffer. A beat of the
  held run that had crossed would read back ahead of the third run.

The level of ``telemetry_atready_o`` while its FIFO is in reset is not stated
in the documents, so the offered beats are counted by the ready level seen and
logged, not compared.

The beat source and the ``TELEMETRY_DATA`` readout are those of
:mod:`seq_lib.smc_telemetry_atb_capture_test_seq`.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from .smc_addr_map import TELEMETRY_CG_EN, smc_addr, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_telemetry_atb_capture_test_seq import (
    BUFFER_EMPTY_BM,
    ENABLE_THRESHOLD_BM,
    Beat,
    _HeldSource,
    _stream,
    expect_empty,
    pop_expect,
)

RECEIVERS = 3
CLOCK_GATE_CONTROL = smc_addr("SMC_TOP_SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_BASE_ADDR")
# telemetry_receiver.rdl INTR_ENABLE: its one writable field.
INTR_ENABLE_WORD = ENABLE_THRESHOLD_BM

# Each run is BEATS_PER_RUN beats whose ATIDs and data bytes no other run of any
# receiver shares, so a beat that reached the wrong buffer, or a held beat read
# back ahead of the third run, differs from the expected beat.
BEATS_PER_RUN = 4
CONTROL_RUNS = tuple(
    _stream(0x10 + 0x10 * rx, 0x10 + 0x18 * rx, BEATS_PER_RUN) for rx in range(RECEIVERS)
)
HELD_RUNS = tuple(
    _stream(0x14 + 0x10 * rx, 0x60 + 0x18 * rx, BEATS_PER_RUN) for rx in range(RECEIVERS)
)
AFTER_RUNS = tuple(
    _stream(0x18 + 0x10 * rx, 0xB0 + 0x18 * rx, BEATS_PER_RUN) for rx in range(RECEIVERS)
)
_ALL_BEATS = [
    beat for runs in (CONTROL_RUNS, HELD_RUNS, AFTER_RUNS) for run in runs for beat in run
]
assert len(set(_ALL_BEATS)) == len(_ALL_BEATS), "telemetry reset-hold beats are not distinct"

# Cycles one beat is offered for while the reset is held.
OFFER_CYCLES = 4
# Cycles from a change of the hold knob to the first observation.
HOLD_SETTLE_CYCLES = 8
BUFFER_POLL_BOUND = 200
POLL_GAP_CYCLES = 4
# The empty window is this many times the polls the control run needed,
# and never shorter than WINDOW_MIN_POLLS.
WINDOW_FACTOR = 4
WINDOW_MIN_POLLS = 16


def _rx_addr(register: str, rx: int) -> int:
    return smc_indexed_addr(
        f"SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_TELEMETRY_RECEIVER_{register}_BASE_ADDR", rx
    )


def _level(signal) -> int:
    raw = signal.value
    assert raw.is_resolvable, f"{signal._name} is X/Z: {raw}"
    return int(raw)


class smc_telemetry_reset_hold_test_seq(SmcCsrSeq):
    """Hold rst_telemetry_ni low on its own and require the receivers to reject ATB data."""

    def __init__(self, name: str = "smc_telemetry_reset_hold_test_seq") -> None:
        super().__init__(name)
        self.control_polls: list[int] = []
        self.window_polls: list[int] = []
        self.offered: list[dict[str, int]] = []
        self.after: list[list[int]] = []

    async def _wait_buffer(self, rx: int, empty: bool, label: str) -> int:
        status = 0
        for polls in range(1, BUFFER_POLL_BOUND + 1):
            status = await self.csr_read(f"RX{rx}_STATUS_{label}", _rx_addr("STATUS", rx))
            if bool(status & BUFFER_EMPTY_BM) == empty:
                return polls
            await ClockCycles(cocotb.top.clk_smc_i, POLL_GAP_CYCLES)
        raise AssertionError(
            f"receiver {rx} {label}: STATUS.BUFFER_EMPTY never reached {int(empty)} over "
            f"{BUFFER_POLL_BOUND} polls (last STATUS=0x{status:08x})"
        )

    async def _stays_empty(self, rx: int, polls: int, label: str) -> None:
        for poll in range(polls):
            status = await self.csr_read(f"RX{rx}_STATUS_{label}{poll}", _rx_addr("STATUS", rx))
            assert status & BUFFER_EMPTY_BM, (
                f"receiver {rx} {label}: STATUS.BUFFER_EMPTY cleared at poll {poll} of {polls} "
                f"(STATUS=0x{status:08x}); a beat offered while rst_telemetry_ni was low "
                f"reached the buffer"
            )
            await ClockCycles(cocotb.top.clk_smc_i, POLL_GAP_CYCLES)

    async def _send(self, dut, rx: int, beats: list[Beat], label: str) -> int:
        await _HeldSource(dut, beats, rx).task
        return await self._wait_buffer(rx, False, label)

    async def _read_exact(self, rx: int, beats: list[Beat], label: str) -> list[int]:
        words = [
            await pop_expect(self, f"RX{rx}_{label}_{index}", beat, rx)
            for index, beat in enumerate(beats)
        ]
        await expect_empty(self, f"RX{rx}_{label}_DRAINED", rx)
        return words

    async def _offer_held(self, dut, rx: int, beats: list[Beat]) -> dict[str, int]:
        """Offer every beat of ``beats`` without requiring the handshake; count ready levels."""
        atdata = getattr(dut, f"tb_telemetry{rx}_atdata")
        atid = getattr(dut, f"tb_telemetry{rx}_atid")
        atvalid = getattr(dut, f"tb_telemetry{rx}_atvalid")
        atready = getattr(dut, f"tb_telemetry{rx}_atready")
        seen = {"beats": 0, "ready_high": 0, "ready_low": 0, "ready_unknown": 0}
        for beat_atid, beat_data in beats:
            atdata.value = beat_data
            atid.value = beat_atid
            atvalid.value = 1
            for _ in range(OFFER_CYCLES):
                await RisingEdge(dut.clk_smc_i)
                raw = atready.value
                if not raw.is_resolvable:
                    seen["ready_unknown"] += 1
                elif int(raw):
                    seen["ready_high"] += 1
                    break
                else:
                    seen["ready_low"] += 1
            atvalid.value = 0
            seen["beats"] += 1
        return seen

    def _resets_released(self, dut, label: str) -> None:
        assert _level(dut.rst_cold_ni) == 1, f"{label}: rst_cold_ni is low"
        assert _level(dut.rst_primary_smc_clk_no) == 1, (
            f"{label}: rst_primary_smc_clk_no is low, the SMC domain is in reset"
        )

    async def _hold_leg(self, dut, rx: int) -> None:
        intr_enable = _rx_addr("INTR_ENABLE", rx)

        control_polls = await self._send(dut, rx, CONTROL_RUNS[rx], "CONTROL")
        await self._read_exact(rx, CONTROL_RUNS[rx], "CONTROL")
        window = max(WINDOW_MIN_POLLS, WINDOW_FACTOR * control_polls)
        self.control_polls.append(control_polls)
        self.window_polls.append(window)

        await self.csr_write(f"RX{rx}_INTR_ENABLE_SET", intr_enable, INTR_ENABLE_WORD)
        await self.csr_read(f"RX{rx}_INTR_ENABLE_SET_RB", intr_enable, expected=INTR_ENABLE_WORD)

        assert _level(dut.tb_rst_telemetry_n) == 1, (
            "rst_telemetry_ni is low before the hold; the bench is not following the cold reset"
        )
        dut.tb_rst_telemetry_hold.value = 1
        await ClockCycles(dut.clk_smc_i, HOLD_SETTLE_CYCLES)
        assert _level(dut.tb_rst_telemetry_n) == 0, (
            "rst_telemetry_ni stayed high with tb_rst_telemetry_hold driven to 1"
        )
        self._resets_released(dut, f"receiver {rx} hold")

        self.offered.append(await self._offer_held(dut, rx, HELD_RUNS[rx]))
        await self._stays_empty(rx, window, "HELD")
        await self.csr_read(f"RX{rx}_INTR_ENABLE_HELD", intr_enable, expected=INTR_ENABLE_WORD)
        self._resets_released(dut, f"receiver {rx} hold end")
        assert _level(dut.tb_rst_telemetry_n) == 0, "rst_telemetry_ni rose during the hold"

        dut.tb_rst_telemetry_hold.value = 0
        await ClockCycles(dut.clk_smc_i, HOLD_SETTLE_CYCLES)
        assert _level(dut.tb_rst_telemetry_n) == 1, (
            "rst_telemetry_ni stayed low with tb_rst_telemetry_hold driven to 0"
        )
        await self._stays_empty(rx, window, "RELEASED")

        await self._send(dut, rx, AFTER_RUNS[rx], "AFTER")
        self.after.append(await self._read_exact(rx, AFTER_RUNS[rx], "AFTER"))
        await self._stays_empty(rx, WINDOW_MIN_POLLS, "AFTER_EMPTY")

        await self.csr_write(f"RX{rx}_INTR_ENABLE_CLEAR", intr_enable, 0)
        await self.csr_read(f"RX{rx}_INTR_ENABLE_CLEAR_RB", intr_enable, expected=0)

    async def body(self) -> None:
        dut = cocotb.top
        original_cg = await self.csr_read("CLOCK_GATE_CONTROL_SAVE", CLOCK_GATE_CONTROL)
        ungated = original_cg & ~TELEMETRY_CG_EN
        await self.csr_write("CLOCK_GATE_CONTROL_TEL_ON", CLOCK_GATE_CONTROL, ungated)
        await self.csr_read("CLOCK_GATE_CONTROL_TEL_ON_RB", CLOCK_GATE_CONTROL, expected=ungated)

        for rx in range(RECEIVERS):
            await self.csr_read(
                f"RX{rx}_STATUS_ENTRY", _rx_addr("STATUS", rx), expected=BUFFER_EMPTY_BM
            )
            await self._hold_leg(dut, rx)

        cocotb.log.info(
            "CHK-TELEMETRY-RESET-HOLD-REJECT: with rst_telemetry_ni held low by the bench and "
            "rst_cold_ni and rst_primary_smc_clk_no high, the %d beats offered to each of "
            "receivers 0..%d left STATUS.BUFFER_EMPTY at 1 for %s polls during the hold and %s "
            "more after the release; beats sent with the reset released needed %s polls. Ready levels seen while held (observed, not compared): %s",
            self.offered[0]["beats"],
            RECEIVERS - 1,
            self.window_polls,
            self.window_polls,
            self.control_polls,
            self.offered,
        )
        await self.csr_read("CLOCK_GATE_CONTROL_HELD_RB", CLOCK_GATE_CONTROL, expected=ungated)
        cocotb.log.info(
            "CHK-TELEMETRY-RESET-HOLD-CORE-ALIVE: INTR_ENABLE of each receiver, written 0x%x "
            "before the hold, read 0x%x through it, and CLOCK_GATE_CONTROL kept 0x%08x, so the "
            "telemetry reset did not reset the receiver core or the SMC domain",
            INTR_ENABLE_WORD,
            INTR_ENABLE_WORD,
            ungated,
        )
        cocotb.log.info(
            "CHK-TELEMETRY-RESET-RELEASE-CAPTURE: after the release each receiver's "
            "TELEMETRY_DATA returned exactly the next %d beats in order (%s) and then 0, and "
            "its buffer stayed empty for %d more polls",
            BEATS_PER_RUN,
            "; ".join(", ".join(f"0x{w:08x}" for w in words) for words in self.after),
            WINDOW_MIN_POLLS,
        )

        await self.csr_write("CLOCK_GATE_CONTROL_RESTORE", CLOCK_GATE_CONTROL, original_cg)
        await self.csr_read(
            "CLOCK_GATE_CONTROL_RESTORE_RB", CLOCK_GATE_CONTROL, expected=original_cg
        )
