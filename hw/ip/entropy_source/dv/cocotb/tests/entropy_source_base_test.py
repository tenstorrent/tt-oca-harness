# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Helpers for the Entropy Source native cocotb bench."""

from __future__ import annotations

import logging
import os

import cocotb
import entropy_source_reg as reg
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from models.entropy_noise_model import EntropyNoiseModel
from ocah_axi_vip import OcahAxiLiteMasterAgent

CLK_PERIOD_NS = 10
ROSC_SAMPLE_PERIOD_NS = 34


def random_seed() -> int:
    return int(os.environ.get("RANDOM_SEED", "1"), 0)


def reg_field(fields: tuple, name: str, value: int) -> int:
    lsb, msb = next((f[1], f[2]) for f in fields if f[0] == name)
    return (value >> lsb) & ((1 << (msb - lsb + 1)) - 1)


def reg_pack(fields: tuple, **values: int) -> int:
    word = 0
    for name, value in values.items():
        lsb, msb = next((f[1], f[2]) for f in fields if f[0] == name)
        assert 0 <= value < 1 << (msb - lsb + 1), (name, value)
        word |= value << lsb
    return word


def reg_bit(fields: tuple, name: str) -> int:
    """Return the in-place mask of a register field."""
    return reg_field(fields, name, -1) << next(f[1] for f in fields if f[0] == name)


def chk(name: str, ok: bool, contract: str, **values) -> None:
    """Raise on a failed check, else log the positive CHK line with the graded values."""
    detail = " ".join(f"{key}={value}" for key, value in values.items())
    if not ok:
        raise AssertionError(f"CHK-{name} FAIL: {contract} {detail}")
    cocotb.log.info("CHK-%s PASS: %s %s", name, contract, detail)


ALL_LANES = reg_field(reg.ENTROPY_SOURCE_RING_OSC_ENABLE_REG_FIELDS, "ENABLE", -1)


class EntropySourceTb:
    """Clock/reset, AXI4-Lite, and deterministic leaf-harness helpers."""

    def __init__(self, dut, name: str = "entropy_source_tb") -> None:
        self.dut = dut
        self.log = logging.getLogger(f"cocotb.tb.{name}")
        self.agent = None
        self.seq = None
        self.noise = EntropyNoiseModel()
        self.noise.configure("unbiased", seed_base=random_seed())

    def _initialize_inputs(self) -> None:
        dut = self.dut
        dut.rst_n.value = 0
        dut.rosc_sample_clk.value = 0
        dut.dut_fifo_access_en.value = 1
        dut.dut_rosc_noise_inject_enable.value = 1
        dut.dut_rosc_noise_inject.value = 0

        dut.fifo_push.value = 0
        dut.fifo_pop.value = 0
        dut.fifo_clear.value = 0
        dut.fifo_wdata.value = 0
        dut.fifo_churn_enable.value = 0
        dut.fifo_pointer_fault_inject.value = 0

        dut.health_entropy.value = 0
        dut.health_valid.value = 0
        dut.health_enable.value = 0
        dut.health_clear.value = 0
        dut.health_repetition_limit.value = 0xFF
        dut.health_apt_hi_limit.value = 0xFFFF
        dut.health_apt_lo_limit.value = 0
        dut.health_markov_01_limit.value = 0xFFFF
        dut.health_markov_10_limit.value = 0
        dut.health_window_wrap.value = 0

        dut.decor_enable.value = 0
        dut.decor_noise.value = 0
        dut.decor_bypass.value = 0
        dut.decor_byte_mask.value = 0xFF
        dut.decor_sample_clk_div.value = 0

        dut.sha_entropy_valid.value = 0
        dut.sha_entropy_data.value = 0
        dut.sha_whitened_ready.value = 0
        dut.sha_enable.value = 0

        dut.sampler_select.value = 0
        dut.sampler_enable.value = 0
        dut.sampler_detune.value = 0
        dut.sampler_divide_0.value = 0
        dut.sampler_divide_1.value = 0
        dut.noise_source_enable.value = 0
        dut.noise_source_detune.value = 0

        dut.debug_signals.value = 0
        dut.debug_select_signal.value = 0
        dut.debug_select_div.value = 0
        dut.tune_health_error.value = 0

    async def _drive_rosc_noise(self) -> None:
        while True:
            await FallingEdge(self.dut.clk)
            self.dut.dut_rosc_noise_inject.value = self.noise.step_all()

    def set_noise(self, mode) -> None:
        """Select the noise-lane modes; the lane driver takes them from its next step."""
        self.noise.configure(mode, seed_base=random_seed())

    async def _count_detune_edges(self, edges: list[int]) -> None:
        previous = None
        while True:
            await RisingEdge(self.dut.clk)
            await ReadOnly()
            current = int(self.dut.dut_rosc_noise_detune.value)
            if previous is not None:
                for lane in range(len(edges)):
                    edges[lane] += ((current ^ previous) >> lane) & 1
            previous = current

    def count_detune_edges(self) -> list[int]:
        """Return per-lane counts of rosc_ctrl_o noise-detune changes, updated every clk_i."""
        edges = [0] * EntropyNoiseModel.MAX_LANES
        cocotb.start_soon(self._count_detune_edges(edges))
        return edges

    async def configure_fast_path(
        self,
        *,
        downsample: int = 0,
        bypass_compressor: bool = True,
        fifo_enable: bool = True,
        health_enable: int = 0,
        repetition_limit: int = 25,
        autotune: bool = False,
        module_enable: bool = True,
        decorrelator_bypass: bool = True,
        decorrelator_div: int = 0,
        window_size: int = 4,
    ) -> int:
        """Program the production DUT for a short simulation cadence; return the CTRL value.

        Every lane samples the bench sample clock undivided. The source and the division
        change while the generators are disabled (architecture.adoc, Noise Generation).
        """
        seq = self.seq
        ctrl_fields = reg.ENTROPY_SOURCE_CTRL_REG_FIELDS
        osc_enable = reg.ENTROPY_SOURCE_RING_OSC_ENABLE_REG_FIELDS
        await seq.write(reg.CTRL_REG_ADDR, reg_pack(ctrl_fields, BYPASS_ENTROPY_COMPRESSOR=1))
        await seq.write(
            reg.HEALTH_TEST_WINDOW_SIZE_REG_ADDR,
            reg_pack(reg.ENTROPY_SOURCE_HEALTH_TEST_WINDOW_SIZE_REG_FIELDS, SIZE=window_size),
        )
        await seq.write(
            reg.HEALTH_TEST_CTRL_REG_ADDR,
            reg_pack(
                reg.ENTROPY_SOURCE_HEALTH_TEST_CTRL_REG_FIELDS,
                ENABLE=health_enable,
                REPETITION_LIMIT=repetition_limit,
            ),
        )
        await seq.write(reg.RING_OSC_ENABLE_REG_ADDR, 0)
        await seq.write(reg.RING_OSC_CTRL_REG_ADDR, 0)
        for lane in range(ALL_LANES.bit_length()):
            await seq.write(getattr(reg, f"GENERATOR_{lane}_SAMPLE_CLK_CONFIG_REG_ADDR"), 0)
        await seq.write(reg.RING_OSC_ENABLE_REG_ADDR, reg_pack(osc_enable, ENABLE=ALL_LANES))
        await seq.write(
            reg.DECORRELATOR_CTRL_REG_ADDR,
            reg_pack(
                reg.ENTROPY_SOURCE_DECORRELATOR_CTRL_REG_FIELDS,
                BYPASS=ALL_LANES if decorrelator_bypass else 0,
                SAMPLE_CLK_DIV=decorrelator_div,
            ),
        )
        await seq.write(
            reg.DECORRELATOR_MASK_REG_ADDR,
            reg_field(reg.ENTROPY_SOURCE_DECORRELATOR_MASK_REG_FIELDS, "ENTROPY_BYTE_MASK", -1),
        )
        await seq.write(
            reg.FIFO_CTRL_REG_ADDR,
            reg_pack(reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS, ENABLE=int(fifo_enable)),
        )
        ctrl = reg_pack(
            ctrl_fields,
            MODULE_ENABLE=int(module_enable),
            AUTOTUNE_ENABLE=int(autotune),
            BYPASS_ENTROPY_COMPRESSOR=int(bypass_compressor),
            DOWNSAMPLE_RATE=downsample,
            SHA256_WHITENING_ENABLE=1,
        )
        await seq.write(reg.CTRL_REG_ADDR, ctrl)
        return ctrl

    async def start(self, *, disable_dut: bool = True) -> None:
        self._initialize_inputs()
        cocotb.start_soon(Clock(self.dut.clk, CLK_PERIOD_NS, unit="ns").start())
        cocotb.start_soon(self._drive_rosc_noise())
        cocotb.start_soon(
            Clock(
                self.dut.rosc_sample_clk,
                ROSC_SAMPLE_PERIOD_NS,
                unit="ns",
            ).start()
        )
        self.agent = OcahAxiLiteMasterAgent.from_prefix(
            self.dut,
            "axil",
            self.dut.clk,
            self.dut.rst_n,
            name="entropy_source_axil_host",
            timeout_cycles=1000,
        )
        self.seq = self.agent.sequence
        await self.agent.start()
        await ClockCycles(self.dut.clk, 5)
        self.dut.rst_n.value = 1
        await ClockCycles(self.dut.clk, 5)
        if disable_dut:
            await self.seq.write(
                reg.CTRL_REG_ADDR,
                reg_pack(reg.ENTROPY_SOURCE_CTRL_REG_FIELDS, SHA256_WHITENING_ENABLE=1),
            )

    async def pulse(self, signal, cycles: int = 1) -> None:
        signal.value = 1
        await ClockCycles(self.dut.clk, cycles)
        await FallingEdge(self.dut.clk)
        signal.value = 0

    async def fifo_push_word(self, value: int) -> None:
        await RisingEdge(self.dut.clk)
        self.dut.fifo_wdata.value = value
        self.dut.fifo_push.value = 1
        await RisingEdge(self.dut.clk)
        await FallingEdge(self.dut.clk)
        self.dut.fifo_push.value = 0

    async def fifo_pop_word(self) -> int:
        value = int(self.dut.fifo_rdata.value)
        await self.pulse(self.dut.fifo_pop)
        return value

    async def health_word(self, value: int) -> None:
        await RisingEdge(self.dut.clk)
        self.dut.health_entropy.value = value
        self.dut.health_valid.value = 1
        await RisingEdge(self.dut.clk)
        await FallingEdge(self.dut.clk)
        self.dut.health_valid.value = 0


__all__ = [
    "ALL_LANES",
    "CLK_PERIOD_NS",
    "ROSC_SAMPLE_PERIOD_NS",
    "EntropySourceTb",
    "chk",
    "random_seed",
    "reg_bit",
    "reg_field",
    "reg_pack",
]
