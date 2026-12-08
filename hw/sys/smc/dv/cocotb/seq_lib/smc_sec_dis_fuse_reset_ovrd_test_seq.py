# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG fuse-reset override with sep_security_disable_i held at 1 from time 0.

The run carries `+smc_sep_security_disable`, so fuse sensing is skipped and
`fuse_sense_done` stays 0: the fuse reset is never released by the eFuse
controller and holds the warm reset, the scratch RAM zero-fill and
`smc_fuse_reset_n_delayed_o` (hw/sys/smc/doc/clk_rst.adoc, Primary and Warm
Reset). The fuse override of `jtag_reset_ctrl_i` is the one release: with
ovrd=1/val=1 the warm reset, the delayed fuse reset and `smc_init_mem_done_o`
must all rise, the cluster must leave isolation and hart 0 must retire an
instruction, while `fuse_sense_done` reads 0 on every sampled edge. Dropping
the override must take the warm reset, the delayed fuse reset and
`smc_init_mem_done_o` low again. The cold, primary and watchdog resets stay
released throughout, through the reset agent.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from .smc_addr_map import jtag_smc_reset_ctrl_bit, jtag_smc_reset_ctrl_width
from .smc_reset_seq_base import SmcResetSeqBase

# Stages of the smc_fuse_reset_n_delayed_o pipeline (port_table.adoc).
_FUSE_PIPE_STAGES = 16
# The overridden fuse reset deasserts synchronised to clk_smc_i (clk_rst.adoc) ahead of
# the pipeline; a synchroniser has at least two stages. Assertion is asynchronous.
_FUSE_RISE_MIN = _FUSE_PIPE_STAGES + 2
# Edges the held state is sampled over before the override and after its drop.
_HELD_EDGES = 256
# Reset synchronizer, the pipeline and the isolate release delay, with margin.
_RELEASE_BOUND = 64
_RETIRE_BOUND = 60_000
# The override releases the warm domain and the zero-fill together (clk_rst.adoc), and
# the bypassed sequencer reports done two edges after its reset releases; margin of two.
_INIT_AFTER_WARM = 4
# rom.adoc: "The cold-reset CPU vector is 0xC004_0000".
SPEC_ROM_RESET_VECTOR = 0xC004_0000

_WARM = "tb_rst_warm_smc_clk_n"
_FUSE = "tb_fuse_reset_n"
_INIT = "smc_init_mem_done_o"
_SENSE = "tb_fuse_sense_done"
_ISOLATE = "tb_cpu_cluster_isolate"
_RETIRE = "tb_cpu_trace_valid"
_HOOK = "tb_sep_security_disable"
_PROBES = (_HOOK, "tb_jtag_reset_ctrl", _WARM, _FUSE, _INIT, _SENSE, _ISOLATE, _RETIRE)


def _fuse_release_pack() -> int:
    """Fuse override selected with the released (1) value."""
    return (1 << jtag_smc_reset_ctrl_bit("fuse_reset_n_ovrd")) | (
        1 << jtag_smc_reset_ctrl_bit("fuse_reset_n_val")
    )


class smc_sec_dis_fuse_reset_ovrd_test_seq(SmcResetSeqBase):
    """With fuse sensing skipped, the fuse override releases every fuse-reset consumer."""

    def __init__(self, name: str = "smc_sec_dis_fuse_reset_ovrd_test_seq") -> None:
        super().__init__(name)
        self.edges = 0
        self.first_retire_edge: int | None = None
        self.first_retire_pc = 0
        self.done = False

    def _bit(self, name: str) -> int:
        value = getattr(cocotb.top, name).value
        if not value.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {value}")
        return int(value) & 1

    async def _edge(self, label: str) -> None:
        """One clk_smc_i edge on which the bypass must still hold fuse sensing off."""
        await RisingEdge(cocotb.top.clk_smc_i)
        self.edges += 1
        assert self._bit(_HOOK) == 1, f"{label}: {_HOOK} read 0"
        assert self._bit(_SENSE) == 0, (
            f"{label}: {_SENSE} read 1 with sep_security_disable_i held, so sensing was not skipped"
        )
        if self.first_retire_edge is None and self._bit(_RETIRE) == 1:
            self.first_retire_edge = self.edges
            self.first_retire_pc = int(cocotb.top.tb_cpu_trace_pc.value)

    async def _hold(self, names: tuple[str, ...], want: int, edges: int, label: str) -> None:
        for edge in range(edges):
            await self._edge(label)
            for name in names:
                got = self._bit(name)
                assert got == want, f"{label}: {name} read {got} at edge {edge} want {want}"

    async def _first(self, wants: dict[str, int], bound: int, label: str) -> dict[str, int]:
        """First edge, counted from the call, on which each probe reads its wanted level."""
        seen: dict[str, int] = {}
        for edge in range(1, bound + 1):
            await self._edge(label)
            for name, want in wants.items():
                if name not in seen and self._bit(name) == want:
                    seen[name] = edge
            if len(seen) == len(wants):
                return seen
        stuck = {name: self._bit(name) for name in wants if name not in seen}
        raise AssertionError(
            f"{label}: after {bound} clk_smc_i edges these probes never left the level shown: "
            f"{stuck}"
        )

    async def body(self) -> None:
        dut = cocotb.top
        for name in _PROBES:
            assert hasattr(dut, name), f"{name} missing"
        nbits = len(dut.tb_jtag_reset_ctrl.value)
        want_bits = jtag_smc_reset_ctrl_width()
        assert nbits == want_bits, f"jtag_reset_ctrl width {nbits} want {want_bits}"

        # Held: the cold chain, the primary and the watchdog reset are released
        # and no override is active, so the fuse reset alone holds its consumers.
        assert int(dut.tb_jtag_reset_ctrl.value) == 0, "jtag_reset_ctrl_i not idle"
        await self._wait_released("HELD_CHAIN")
        await self._hold((_ISOLATE,), 1, 1, "HELD")
        await self._hold((_WARM, _FUSE, _INIT), 0, _HELD_EDGES, "HELD")
        assert self._bit(_ISOLATE) == 1, f"HELD: {_ISOLATE} read 0"
        await self._wait_released("HELD_END")
        cocotb.log.info(
            "CHK-SEC-DIS-OVRD-HELD: sep_security_disable_i=1 and fuse_sense_done=0 on %d edges "
            "with the cold chain, primary and watchdog resets released and jtag_reset_ctrl_i=0: "
            "warm reset, delayed fuse_reset_n and init_mem_done all read 0, cluster isolated",
            _HELD_EDGES,
        )

        # Release: the override is the only source that can raise them.
        dut.tb_jtag_reset_ctrl.value = _fuse_release_pack()
        release_edge = self.edges
        rise = await self._first(
            {_WARM: 1, _INIT: 1, _FUSE: 1, _ISOLATE: 0}, _RELEASE_BOUND, "RELEASE"
        )
        assert rise[_FUSE] >= _FUSE_RISE_MIN, (
            f"RELEASE: {_FUSE} rose {rise[_FUSE]} edges after the override, under the "
            f"{_FUSE_PIPE_STAGES} pipeline stages behind a synchroniser of at least two stages"
        )
        assert rise[_WARM] <= rise[_FUSE], (
            f"RELEASE: {_WARM} rose at edge {rise[_WARM]}, after {_FUSE} at edge {rise[_FUSE]}"
        )
        assert rise[_WARM] <= rise[_INIT] <= rise[_WARM] + _INIT_AFTER_WARM, (
            f"RELEASE: {_INIT} rose at edge {rise[_INIT]}, not within {_INIT_AFTER_WARM} edges "
            f"after {_WARM} at edge {rise[_WARM]}"
        )
        assert rise[_INIT] < rise[_FUSE], (
            f"RELEASE: {_INIT} rose at edge {rise[_INIT]}, not before the delayed {_FUSE} at "
            f"edge {rise[_FUSE]}"
        )
        assert rise[_ISOLATE] > rise[_INIT], (
            f"RELEASE: {_ISOLATE} fell at edge {rise[_ISOLATE]}, not after {_INIT} rose at edge "
            f"{rise[_INIT]}"
        )
        cocotb.log.info(
            "CHK-SEC-DIS-OVRD-RELEASE: fuse override ovrd=1/val=1 raised the warm reset at edge "
            "%d, init_mem_done at edge %d (within %d of the warm reset) and the delayed "
            "fuse_reset_n at edge %d (after init_mem_done, at least %d); "
            "cluster isolate fell at edge %d, after init_mem_done; fuse_sense_done 0 on every "
            "edge",
            rise[_WARM],
            rise[_INIT],
            _INIT_AFTER_WARM,
            rise[_FUSE],
            _FUSE_RISE_MIN,
            rise[_ISOLATE],
        )

        # Run: hart 0 retires an instruction in the released domain.
        for _ in range(_RETIRE_BOUND):
            if self.first_retire_edge is not None:
                break
            await self._edge("RETIRE")
        assert self.first_retire_edge is not None, (
            f"RETIRE: hart 0 retired no instruction within {_RETIRE_BOUND} clk_smc_i edges"
        )
        isolate_edge = release_edge + rise[_ISOLATE]
        assert self.first_retire_edge > isolate_edge, (
            f"RUN: hart 0 retired at edge {self.first_retire_edge}, not after the cluster isolate "
            f"fell at edge {isolate_edge}"
        )
        retire = self.first_retire_edge - isolate_edge
        pc = self.first_retire_pc
        assert pc == SPEC_ROM_RESET_VECTOR, (
            f"RUN: first retired PC 0x{pc:x} is not the cold-reset ROM vector "
            f"0x{SPEC_ROM_RESET_VECTOR:x}"
        )
        for name in (_WARM, _FUSE, _INIT):
            assert self._bit(name) == 1, f"RUN: {name} dropped under the held override"
        assert self._bit(_ISOLATE) == 0, f"RUN: {_ISOLATE} read 1 under the held override"
        await self._wait_released("RUN_CHAIN")
        cocotb.log.info(
            "CHK-SEC-DIS-OVRD-RUN: hart 0 first retired PC 0x%x, the ROM vector, %d edges after the cluster isolate "
            "fell, with the warm reset, the delayed fuse_reset_n and init_mem_done still 1, the "
            "cluster not isolated and fuse_sense_done still 0",
            pc,
            retire,
        )

        # Reassert: without the override the unreleased fuse reset holds them again.
        dut.tb_jtag_reset_ctrl.value = 0
        fall = await self._first({_WARM: 0, _INIT: 0, _FUSE: 0}, _RELEASE_BOUND, "REASSERT")
        assert fall[_FUSE] >= _FUSE_PIPE_STAGES, (
            f"REASSERT: {_FUSE} fell {fall[_FUSE]} edges after the override dropped, under the "
            f"{_FUSE_PIPE_STAGES} pipeline stages"
        )
        assert fall[_INIT] < fall[_FUSE], (
            f"REASSERT: {_INIT} fell at edge {fall[_INIT]}, not before the delayed {_FUSE} at "
            f"edge {fall[_FUSE]}"
        )
        await self._hold((_WARM, _FUSE, _INIT), 0, _HELD_EDGES, "REASSERT")
        assert self._bit(_ISOLATE) == 1, f"REASSERT: {_ISOLATE} read 0 with the warm reset held"
        await self._wait_released("REASSERT_CHAIN")
        cocotb.log.info(
            "CHK-SEC-DIS-OVRD-REASSERT: override dropped: warm reset fell at edge %d, "
            "init_mem_done at edge %d and the delayed fuse_reset_n at edge %d (at least %d), "
            "all 0 over the next %d edges with the cluster isolated and the cold chain, primary "
            "and watchdog resets still released; %d clk_smc_i edges sampled in all",
            fall[_WARM],
            fall[_INIT],
            fall[_FUSE],
            _FUSE_PIPE_STAGES,
            _HELD_EDGES,
            self.edges,
        )
        self.done = True
