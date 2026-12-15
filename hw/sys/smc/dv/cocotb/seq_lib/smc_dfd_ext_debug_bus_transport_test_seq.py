# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Drive ``ext_debug_bus_i`` and read every one of its bits on the SMC debug bus.

``hw/sys/smc/doc/dfd.adoc`` is the source of every expected value here:

* "Lanes 32 to 63 carry the 512-bit ``ext_debug_bus_i``: lane 32+k is bits
  [16k+15:16k]", behind a three-stage synchronizer to ``clk_smc_i`` that
  synchronizes each bit on its own.
* "The level-3 muxes have IDs 7 to 14 and each takes eight consecutive
  debug-bus lanes; the level-2 muxes have IDs 3 to 6 and each drives four
  consecutive CLA input lanes." A mux takes eight input lanes and drives
  four, so level-3 mux 7+m takes lanes 8m to 8m+7 and level-2 mux 3+j takes
  the outputs of level-3 muxes 7+2j and 8+2j and drives CLA input lanes 4j to
  4j+3.
* "Each lane select is a binary index: 0 passes input lane n to output lane n,
  and 1 to 4 select input lanes 4 to 7. The CLA's own stage, programmed
  through ``CDbgMuxSelLo`` with ``DbmId`` 0, decodes its selects the same way,
  so 1 to 12 select CLA input lanes 4 to 15."

The external lanes therefore reach the CLA through level-3 muxes 11 to 14 and
level-2 muxes 5 and 6, on CLA input lanes 8 to 15. The 64-bit bus the CLA
evaluates is four lanes wide, so the 32 external lanes are read in eight
windows of four consecutive lanes. For window w, lanes 32+4w to 32+4w+3, the
expected bus is bits [64w+63:64w] of ``ext_debug_bus_i``, read through the node
0 pair 0 debug-signal snapshot with that pair held activating.

Per window the sequence drives, each followed by a settle and one snapshot:

* the bus at 0, which must read 0;
* a pattern with a different 16-bit value in each of the 32 lanes, then its
  complement, so a lane routed from another lane or a swapped lane order reads
  a different value;
* 1 in every bit outside the window and 0 inside it, which must read 0;
* each of the 64 bits of the window alone, every other bit of the 512 at 0,
  which must read exactly that bit.

The addresses and field positions come from the generated register map; the
vendored RTL is not a source for any value this sequence programs or compares.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from .smc_cla_regmap import cla_register
from .smc_dfd_cla_live_bus_test_seq import smc_dfd_cla_live_bus_test_seq
from .smc_dfd_trace_accumulator_fill_test_seq import (
    DBM_MODE_NORMAL,
    dfd_register,
    pack_fields,
    set_dbm,
    traced_bus,
)

LANE_BITS = 16
BUS_LANES = 64
# dfd.adoc Debug bus lanes: the first lane of ext_debug_bus_i and its lane count.
EXT_FIRST_LANE = 32
EXT_LANES = 32
EXT_BITS = EXT_LANES * LANE_BITS
# dfd.adoc: a mux takes eight input lanes and drives four.
MUX_INPUT_LANES = 8
MUX_OUTPUT_LANES = 4
LEVEL3_FIRST_ID = 7
LEVEL2_FIRST_ID = 3
DBM_MODE_OFF = 0
WINDOWS = EXT_LANES // MUX_OUTPUT_LANES
WINDOW_BITS = MUX_OUTPUT_LANES * LANE_BITS
WINDOW_MASK = (1 << WINDOW_BITS) - 1
EXT_MASK = (1 << EXT_BITS) - 1
# Cycles from a change of the driven bus or of a mux to the snapshot read: the
# three synchronizer stages plus the mux tree, with margin.
SETTLE_CYCLES = 16


def _lane_value(k: int) -> int:
    """A 16-bit value for external lane ``k``, different in every lane."""
    return ((0x9E37 * (k + 1)) ^ (k << 11) ^ 0x5A5A) & ((1 << LANE_BITS) - 1)


LANE_PATTERN = sum(_lane_value(k) << (LANE_BITS * k) for k in range(EXT_LANES))
assert len({_lane_value(k) for k in range(EXT_LANES)}) == EXT_LANES
assert len({_lane_value(k) ^ 0xFFFF for k in range(EXT_LANES)} | {0}) == EXT_LANES + 1
assert 0 not in {_lane_value(k) for k in range(EXT_LANES)}


def window_route(window: int) -> dict[str, object]:
    """The mux programming dfd.adoc gives for external lanes 32+4w to 32+4w+3."""
    first_lane = EXT_FIRST_LANE + MUX_OUTPUT_LANES * window
    level3 = first_lane // MUX_INPUT_LANES
    upper3 = first_lane % MUX_INPUT_LANES >= MUX_OUTPUT_LANES
    level2 = level3 // 2
    upper2 = level3 % 2 == 1
    cla_first = MUX_OUTPUT_LANES * level2
    # A select of 0 passes input lane n to output lane n; k from 1 to 4 selects
    # input lane k+3 (1 to 12 and lane k+3 on the CLA's own stage).
    return {
        "first_lane": first_lane,
        "level3_id": LEVEL3_FIRST_ID + level3,
        "level3_selects": [n + 1 if upper3 else 0 for n in range(MUX_OUTPUT_LANES)],
        "level2_id": LEVEL2_FIRST_ID + level2,
        "level2_selects": [n + 1 if upper2 else 0 for n in range(MUX_OUTPUT_LANES)],
        "cla_selects": [cla_first + n - 3 for n in range(MUX_OUTPUT_LANES)],
    }


def expected_bus(ext_bus: int, window: int) -> int:
    """Bits [64w+63:64w] of ext_debug_bus_i: lanes 32+4w to 32+4w+3, lowest lane lowest."""
    return (ext_bus >> (WINDOW_BITS * window)) & WINDOW_MASK


class smc_dfd_ext_debug_bus_transport_test_seq(smc_dfd_cla_live_bus_test_seq):
    """Read every bit of ext_debug_bus_i through the debug-bus mux tree."""

    def __init__(self, name: str = "smc_dfd_ext_debug_bus_transport_test_seq") -> None:
        super().__init__(name)
        self.routes: list[dict[str, object]] = []
        self.lane_reads: list[tuple[int, int, int]] = []
        self.bit_reads = 0
        self.zero_reads = 0
        self.logical_op = -1

    async def _drive(self, ext_bus: int) -> None:
        cocotb.top.tb_ext_debug_bus.value = ext_bus & EXT_MASK
        await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)

    async def _expect(self, ext_bus: int, window: int, label: str) -> int:
        await self._drive(ext_bus)
        want = expected_bus(ext_bus, window)
        bus = await traced_bus(self, f"w{window}_{label}")
        route = self.routes[window]
        assert bus == want, (
            f"window {window} [{label}]: the CLA bus reads 0x{bus:016x}, expected 0x{want:016x}, "
            f"bits [{WINDOW_BITS * window + WINDOW_BITS - 1}:{WINDOW_BITS * window}] of "
            f"ext_debug_bus_i on debug-bus lanes {route['first_lane']} to "
            f"{route['first_lane'] + MUX_OUTPUT_LANES - 1} (level-3 mux {route['level3_id']} "
            f"selects {route['level3_selects']}, level-2 mux {route['level2_id']} selects "
            f"{route['level2_selects']}, CLA selects {route['cla_selects']})"
        )
        return bus

    async def _program(self, window: int) -> None:
        route = self.routes[window]
        for key, mux in (("level3", "l3"), ("level2", "l2")):
            identity = route[f"{key}_id"]
            # The mode is taken first; the lane selects are taken once it is 1.
            await set_dbm(
                self, {"Dbmmode": DBM_MODE_NORMAL, "Dbmid": identity}, f"w{window}_{mux}_mode"
            )
            await set_dbm(
                self,
                {
                    "Dbmmode": DBM_MODE_NORMAL,
                    "Dbmid": identity,
                    **{f"Muxselseg{n}": s for n, s in enumerate(route[f"{key}_selects"])},
                },
                f"w{window}_{mux}_sel",
            )
        cla_mux = cla_register("CDbgMuxSelLo")
        await self._write(
            cla_mux, pack_fields(cla_mux, {"Dbmmode": DBM_MODE_NORMAL, "Dbmid": 0}), f"w{window}_m"
        )
        await self._write_check(
            cla_mux,
            {
                "Dbmmode": DBM_MODE_NORMAL,
                "Dbmid": 0,
                **{f"Muxselseg{n}": s for n, s in enumerate(route["cla_selects"])},
            },
            f"w{window}_sel",
        )

    async def _window(self, window: int) -> None:
        await self._program(window)
        base = WINDOW_BITS * window
        outside = EXT_MASK & ~(WINDOW_MASK << base)

        await self._expect(0, window, "zero")
        await self._expect(outside, window, "outside")
        self.zero_reads += 2
        first = await self._expect(LANE_PATTERN, window, "lanes")
        second = await self._expect(LANE_PATTERN ^ EXT_MASK, window, "lanes_n")
        assert first ^ second == WINDOW_MASK
        self.lane_reads.append((self.routes[window]["first_lane"], first, second))
        for bit in range(WINDOW_BITS):
            await self._expect(1 << (base + bit), window, f"bit{bit}")
            self.bit_reads += 1

    async def _restore_ext(self) -> None:
        await self._drive(0)
        cla_mux = cla_register("CDbgMuxSelLo")
        await self._write(cla_mux, cla_mux.reset_word, "restore")
        mux = dfd_register("dfx_ctrl/DEBUG_BUS_MUX")
        for identity in sorted(
            {r["level3_id"] for r in self.routes} | {r["level2_id"] for r in self.routes}
        ):
            await set_dbm(self, {"Dbmmode": DBM_MODE_OFF, "Dbmid": identity}, f"off{identity}")
        await self._write(mux, mux.reset_word, "restore")
        eap = cla_register("CDbgNode0Eap0")
        await self._write(eap, eap.reset_word, "restore")
        ctrl = cla_register("CDbgClaCtrlStatus")
        await self._write(ctrl, ctrl.reset_word, "restore")
        clk = dfd_register("dfx_ctrl/DEBUG_CTRL")
        await self._write(clk, clk.reset_word, "restore")

    async def body(self) -> None:
        await self.wait_fuse_sense_done()
        self.routes = [window_route(w) for w in range(WINDOWS)]
        clk = dfd_register("dfx_ctrl/DEBUG_CTRL")
        await self._write(clk, pack_fields(clk, {"force_clk_en": 1}), "force")
        await self._ctrl(1, 1, "arm")
        self.logical_op = await self._activating_op(0)

        for window in range(WINDOWS):
            await self._window(window)

        cocotb.log.info(
            "CHK-DFD-EXT-BUS-LANE-MAP: each of the %d external debug-bus lanes read its own "
            "16-bit value and then its complement through the mux tree, lane 32+k as bits "
            "[16k+15:16k] of ext_debug_bus_i, in %d windows of %d lanes (first lane, value, "
            "complement): %s",
            EXT_LANES,
            WINDOWS,
            MUX_OUTPUT_LANES,
            " ".join(f"{lane}:{a:016x}/{b:016x}" for lane, a, b in self.lane_reads),
        )
        cocotb.log.info(
            "CHK-DFD-EXT-BUS-BIT-WALK: each of the %d bits of ext_debug_bus_i, driven alone, "
            "read as exactly that bit of its lane on the CLA bus (%d reads)",
            EXT_BITS,
            self.bit_reads,
        )
        cocotb.log.info(
            "CHK-DFD-EXT-BUS-WINDOW-ZERO: with the path of each window open, the bus at 0 and "
            "then 1 in every bit outside the window both read 0 (%d reads); the lane and bit "
            "reads of the same window are the non-zero control",
            self.zero_reads,
        )
        assert len(self.lane_reads) == WINDOWS and self.bit_reads == EXT_BITS
        await self._restore_ext()
