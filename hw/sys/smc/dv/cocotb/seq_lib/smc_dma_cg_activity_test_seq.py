# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""
DV-CARD: SMC_DMA_CG_ACTIVITY_TEST ANCHOR: smc_dma_cg_activity_test

DV-CARD: SMC_CG_P2_001 ANCHOR: smc_dma_cg_activity_test

body() runs the activity steps and checkers, and ``_p2_extension``, called once
at its end, runs the full-range hysteresis sweep {0,1,32,63,64} and the
activity-reassert race. CG_HYSTERESIS_W is 6 (hw/sys/smc/doc/dma.adoc), so
gap=64 exercises the field's own truncation (64 & 0x3F == 0) and is graded as
the truncated value 0.

What the documents state about this gate: the idma_wrapper page of the TRM (RTL
Modules Reference), to which hw/sys/smc/doc/dma.adoc points, says that the gated
clock "runs while the frontend or a backend is busy", and of cg_hysteresis_i: "Idle
clk_i cycles each clock gate waits after activity ends before it stops its clock."
The build generates that page from the comments of idma_wrapper; it is not a
committed file, and dma.adoc itself gives no count. Read as a number of clk_smc_i
cycles: after the activity input of the gate falls the gated clock runs for exactly the
programmed number of cycles, and while that input is high it runs at every cycle,
whatever the hysteresis. cg.gated_clock_errors gives this reading and which rise is the
first idle one. cg.DmaActivityWatch checks the activity input of the gate, the reference
of the clock compares: it is 1 while the frontend or a backend is busy and 0 while the
DMA is idle. The hysteresis sweep and the race use register reads of the DMA as activity.
No document says that a control command alone has to raise that input; these legs need it
as their stimulus and fail when it does not.

Sweep gaps {0, 1, 32, 63, 64} plus seed extras are all driven and all compared;
only {32, 63, 64} are booked as covered cells, and P2_LOW_BAND_EXCLUSION_REASON
states why 0 and 1 are not.
"""

from __future__ import annotations

import json
import os
import random
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge, Timer
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from . import smc_addr_map as _addr
from . import smc_cg_obs_utils as cg
from ._one_shot import _OneShot
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_output_fabric_vip_utils import PASS_ALL_CONFIG

# Every record this sequence emits goes through `cocotb.log`: a module-level
# `logging.getLogger(__name__)` is not captured by the cocotb/pyuvm runner, so
# the STEP/CHK/FENCE and P2_COVERAGE_ARTIFACT evidence written through one never
# reaches the kept log ([EVIDENCE-TOKEN-CONDITIONAL]).


def _p2_coverage_report_dirs() -> list[Path]:
    """Prefer the run's log/coverage dirs so the artifact sits beside the kept log."""
    candidates: list[Path] = []
    env_dir = os.environ.get("SMC_DV_RUN_LOGDIR")
    if env_dir:
        candidates.append(Path(env_dir))
    results = os.environ.get("COCOTB_RESULTS_FILE")
    if results:
        item_dir = Path(results).resolve().parent.parent
        candidates.append(item_dir / "logs")
        candidates.append(item_dir / "coverage")
    cwd = Path.cwd()
    candidates.append(cwd / "logs")
    candidates.append(cwd / "coverage")
    candidates.append(cwd)
    seen: set[Path] = set()
    out: list[Path] = []
    for path in candidates:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            out.append(resolved)
    return out


def _emit_p2_hyst_sweep_coverage_report(
    cells_hit: list[str], cell_measurements: dict[str, dict[str, int]]
) -> Path:
    """Functional-coverage-report for SMC-CG-DMA-HYST.S1 required_cells.

    ``cells_hit`` must be derived from the sweep results (a cell is hit only
    after its deassert-cycle compares PASSED), never restated from the
    required list -- otherwise the artifact records intent, not measurement
    ([EVIDENCE-TOKEN-CONDITIONAL]). ``cell_measurements`` carries the observed
    numbers behind each hit so the artifact is auditable on its own.
    """
    required = [f"hyst-gap={g}" for g in P2_REQUIRED_SWEEP_GAPS]
    payload = {
        "artifact_type": "functional-coverage-report",
        "feature_key": "SMC-CG-DMA-HYST.S1",
        "method": "RANDOMIZED",
        "seed": int(os.environ.get("RANDOM_SEED", os.environ.get("SEED", "1")), 0),
        "required_cells": required,
        "cells_hit": cells_hit,
        "cell_measurements": cell_measurements,
        "excluded_cells": [f"hyst-gap={g}" for g in P2_LOW_BAND_SWEEP_GAPS],
        "excluded_reason": P2_LOW_BAND_EXCLUSION_REASON,
        "satisfied": set(cells_hit) >= set(required),
    }
    text = json.dumps(payload, indent=2) + "\n"
    written: list[Path] = []
    for out_dir in _p2_coverage_report_dirs():
        try:
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / "functional-coverage-report.json"
            out_path.write_text(text, encoding="utf-8")
            written.append(out_path)
        except OSError:
            continue
    if not written:
        raise AssertionError("failed to write functional-coverage-report.json")
    cocotb.log.info(
        "P2_COVERAGE_ARTIFACT: functional-coverage-report.json path=%s cells=%s",
        written[0],
        ",".join(cells_hit),
    )
    return written[0]


# Authoritative addresses / field masks (generated headers via smc_addr_map).
CLOCK_GATE_CONTROL = _addr.CLOCK_GATE_CONTROL
DMA_CG_EN = _addr.DMA_CG_EN
CG_HYST_SHIFT = _addr.CG_HYST_SHIFT
CG_HYST_MASK = _addr.CG_HYST_MASK

DMA_CTRL_CONFIG = _addr.DMA_CTRL_CONFIG
DMA_CTRL_STATUS_0 = _addr.DMA_CTRL_STATUS_0
DMA_CTRL_NEXT_ID_0 = _addr.DMA_CTRL_NEXT_ID_0
DMA_CTRL_DONE_0 = _addr.DMA_CTRL_DONE_0
DMA_CTRL_DST_ADDRESS_LO = _addr.DMA_CTRL_DST_ADDRESS_LO
DMA_CTRL_DST_ADDRESS_HI = _addr.DMA_CTRL_DST_ADDRESS_HI
DMA_CTRL_SRC_ADDRESS_LO = _addr.DMA_CTRL_SRC_ADDRESS_LO
DMA_CTRL_SRC_ADDRESS_HI = _addr.DMA_CTRL_SRC_ADDRESS_HI
DMA_CTRL_LENGTH_LO = _addr.DMA_CTRL_LENGTH_LO
DMA_CTRL_LENGTH_HI = _addr.DMA_CTRL_LENGTH_HI
DMA_CTRL_DST_STRIDE_LO = _addr.DMA_CTRL_DST_STRIDE_LO
DMA_CTRL_DST_STRIDE_HI = _addr.DMA_CTRL_DST_STRIDE_HI
DMA_CTRL_SRC_STRIDE_LO = _addr.DMA_CTRL_SRC_STRIDE_LO
DMA_CTRL_SRC_STRIDE_HI = _addr.DMA_CTRL_SRC_STRIDE_HI
DMA_CTRL_NUM_REPETITIONS_LO = _addr.DMA_CTRL_NUM_REPETITIONS_LO
DMA_CTRL_NUM_REPETITIONS_HI = _addr.DMA_CTRL_NUM_REPETITIONS_HI
DMA_CONFIG_ENABLED_ND = _addr.DMA_CONFIG_ENABLED_ND

INBOUND0_FILTER_CONFIG = _addr.INBOUND0_FILTER_CONFIG
INBOUND0_START = _addr.INBOUND0_START
INBOUND0_END = _addr.INBOUND0_END
OUTBOUND0_FILTER_CONFIG = _addr.OUTBOUND0_FILTER_CONFIG
OUTBOUND0_START = _addr.OUTBOUND0_START
OUTBOUND0_END = _addr.OUTBOUND0_END

DMA_SRC_ADDR = 0x0200_0000
DMA_DST_ADDR = 0x0200_0100
DMA_MODEL_REGION = "dma_cg_output_fabric"
DMA_MODEL_SIZE = 0x2000
# S2: short transfer. S3: longer so frontend can clear while backend remains busy.
DMA_PAYLOAD_S2 = bytes.fromhex("A1B2C3D4E5F60708")
DMA_PAYLOAD_S3 = bytes([(i * 17) & 0xFF for i in range(256)])

# Directed hysteresis for measurable gate-off (DIRECTED scenarios).
HYST_CYCLES = 8
IDLE_OBSERVE = 16
GATE_OFF_TIMEOUT_SMC = 256
RESUME_TIMEOUT_SMC = 64
BACKEND_ONLY_TIMEOUT_SMC = 512
# Rises graded after the read that starts the DMA has returned.
WAKEUP_WINDOW = 4
# S3: rises recorded after DONE has been read, enough for the countdown and 8 stopped rises.
TRANSFER_TAIL = HYST_CYCLES + 8
# S3: observe every-cycle toggles across a multi-cycle backend-only window.
S3_MEASURE_WINDOW = 8

# P2 (SMC_CG_P2_001) additions: hysteresis full-range sweep + reassert race.
# Cells GRADED for SMC-CG-DMA-HYST.S1: 32-mid, 63-max, 64-just-over-max
# (the last exercises the 6-bit CG_HYSTERESIS_W field's own truncation).
# Seed-driven extras (inventory random_knobs: hysteresis_value) are appended
# on top of these anchors so required_cells stay closed every seed.
P2_REQUIRED_SWEEP_GAPS = (32, 63, 64)

# Expected side of the booked-cell check and of the SWEEP-COMPLETE fence term:
# an independent literal, so a change to P2_REQUIRED_SWEEP_GAPS, the sweep loop
# or the `cells_hit` construction fails here.
P2_GRADED_CELL_NAMES = ("hyst-gap=32", "hyst-gap=63", "hyst-gap=64")

# The 0..8 hysteresis band is SWEPT at 0 and 1 and compared below, but
# it is NOT booked as covered by this testcase's coverage artifact: the
# hysteresis-scaling proof holds for 9..63 only. The two gaps
# stay as stimulus and as a fail-capable compare.
P2_LOW_BAND_SWEEP_GAPS = (0, 1)
P2_LOW_BAND_EXCLUSION_REASON = (
    "The 0..8 hysteresis band is UNPROVEN and must not be counted as covered "
    "by any closure report. Swept and compared here, but not booked."
)

P2_NUM_RANDOM_GAPS = 3
# Bound derivations.
# Worst-case sweep observation window: max hysteresis 63 clk_smc_i cycles of
# countdown + the CSR-read activity pulse and its gater-busy tail, rounded up.
P2_SWEEP_MAX_CYCLES = 130
# Trailing cycles scanned after the last activity de-assert, >= max hysteresis
# 63 plus margin, so the deassert edge is always inside the captured timeline.
P2_SWEEP_TRAIL_MARGIN = 90
# Idle-settle bound: max hysteresis 63 + the DMA frontend/backend drain, with
# ~3x margin so a slow drain fails loudly instead of racing the next step.
P2_SETTLE_TIMEOUT_SMC = 200
P2_RACE_HYST_DEFAULT = 40
P2_RACE_EARLY_OFFSET_DEFAULT = 4
P2_RACE_B2B_OFFSET_DEFAULT = 1
P2_RACE_LATE_MARGIN_DEFAULT = 5
# Bound on the stimulus of the bench, from no document: most idle cycles that may be left of the
# countdown when the late reassertion arrives.
P2_RACE_LATE_LEFT_MAX = 12
# Extra cycles beyond the programmed hysteresis allowed for the final
# countdown to expire after the last re-assert (countdown restart + settle).
P2_RACE_FINAL_MARGIN = 20
# Bound on waiting for a single activity pulse to be observed on the gater;
# an activity pulse that never appears within this many cycles is a failure.
P2_RACE_PULSE_BOUND = 200


def _p2_seeded_knobs(seed: int) -> tuple[tuple[int, ...], int, int, int, int]:
    """Return (sweep_gaps, race_hyst, early_off, b2b_off, late_margin)."""
    rng = random.Random(seed ^ 0x0DAC_C6A7)
    extras: list[int] = []
    anchors = tuple(P2_LOW_BAND_SWEEP_GAPS) + tuple(P2_REQUIRED_SWEEP_GAPS)
    while len(extras) < P2_NUM_RANDOM_GAPS:
        gap = rng.randint(2, 62)
        if gap not in anchors and gap not in extras:
            extras.append(gap)
    sweep = tuple(list(anchors) + extras)
    # The late reassertion needs room for the read latency before it (`_race_trial`).
    race_hyst = rng.randint(40, 62)
    early = rng.randint(2, 8)
    b2b = rng.randint(1, 3)
    late_margin = rng.randint(4, 8)
    return sweep, race_hyst, early, b2b, late_margin


class smc_dma_cg_activity_test_seq(SmcCsrSeq):
    """LIVE DMA clock-gating activity sequence for SMC_DMA_CG_ACTIVITY_TEST."""

    def __init__(self, name: str = "smc_dma_cg_activity_test_seq") -> None:
        super().__init__(name)
        self.fence: list[tuple[str, int]] = []
        self.chk_seen: dict[str, str] = {}

    def _dut(self):
        return cocotb.top

    def _log_step(self, step_id: str, msg: str) -> None:
        cocotb.log.info("STEP %s: %s", step_id, msg)

    def _emit_chk(self, name: str, line: str) -> None:
        # One substantive checker → exactly one greppable evidence line.
        cocotb.log.info("%s", line)
        self.chk_seen[name] = line

    def _mark_fence(self, term: str) -> None:
        t = int(get_sim_time(unit="ns"))
        self.fence.append((term, t))
        cocotb.log.info("FENCE %s @ %dns", term, t)

    def _sample_bit(self, name: str) -> int:
        handle = getattr(self._dut(), name)
        val = handle.value
        if val.is_resolvable is False:
            raise AssertionError(f"{name} sample is X/Z (unobservable)")
        return int(val)

    async def _wait_gated_off(self, hyst: int) -> None:
        """Wait until IDLE_OBSERVE consecutive smc cycles show zero gated rising edges."""
        for cyc in range(0, GATE_OFF_TIMEOUT_SMC, IDLE_OBSERVE):
            edges = await cg.count_enabled_at_smc_rise(
                self._dut(), "tb_dma_gated_clk", IDLE_OBSERVE
            )
            if edges == 0 and cyc >= hyst:
                return
        busy = self._sample_bit("tb_dma_busy")
        cg_en = self._sample_bit("tb_dma_cg_en")
        raise AssertionError(
            f"TIMEOUT waiting DMA gated clock off: tb_dma_busy={busy} tb_dma_cg_en={cg_en} "
            f"hyst={hyst}"
        )

    async def _program_cg(self, *, enable: bool, hyst: int) -> None:
        cur = await self.csr_read("CLOCK_GATE_CONTROL_RD", CLOCK_GATE_CONTROL, length=8)
        nxt = (cur & ~DMA_CG_EN & ~CG_HYST_MASK) | ((hyst << CG_HYST_SHIFT) & CG_HYST_MASK)
        if enable:
            nxt |= DMA_CG_EN
        await self.csr_write("CLOCK_GATE_CONTROL_WR", CLOCK_GATE_CONTROL, nxt, length=8)
        rb = await self.csr_read("CLOCK_GATE_CONTROL_RB", CLOCK_GATE_CONTROL, length=8)
        want_en = DMA_CG_EN if enable else 0
        got_en = rb & DMA_CG_EN
        assert got_en == want_en, f"dma_cg_en readback {got_en} != {want_en}"
        got_h = (rb & CG_HYST_MASK) >> CG_HYST_SHIFT
        assert got_h == hyst, f"cg_hysteresis readback {got_h} != {hyst}"

    async def _program_output_fabric_pass_all(self) -> None:
        await self.csr_write("INBOUND0_START_PASS_ALL", INBOUND0_START, 0x0, length=8)
        await self.csr_write("INBOUND0_END_PASS_ALL", INBOUND0_END, 0x00FF_FFFF_FFFF_FFFF, length=8)
        await self.csr_write(
            "INBOUND0_FILTER_CONFIG_PASS_ALL", INBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG, length=8
        )
        await self.csr_write("OUTBOUND0_START_PASS_ALL", OUTBOUND0_START, 0x0, length=8)
        await self.csr_write(
            "OUTBOUND0_END_PASS_ALL", OUTBOUND0_END, 0x00FF_FFFF_FFFF_FFFF, length=8
        )
        await self.csr_write(
            "OUTBOUND0_FILTER_CONFIG_PASS_ALL", OUTBOUND0_FILTER_CONFIG, PASS_ALL_CONFIG, length=8
        )

    async def _write_bytes(self, addr: int, data: bytes) -> None:
        """Frontdoor preload via 8-byte AXI beats (agent AxSIZE limit)."""
        assert self.env is not None
        assert len(data) % 8 == 0, f"preload length must be 8-byte aligned, got {len(data)}"
        for off in range(0, len(data), 8):
            chunk = data[off : off + 8]
            item_name = f"jtag_dma_cg_wr_0x{addr + off:x}"
            item = SmcSysAxiItem(item_name)
            item.op = SmcSysAxiOp.WRITE
            item.addr = addr + off
            item.length = 8
            item.wdata = int.from_bytes(chunk, "little")
            item.update_golden = True
            item.memory_region = DMA_MODEL_REGION
            await _OneShot(item, f"{item_name}_os").start(self.env.jtag_axi_agent.sequencer)

    async def _program_dma_descriptors(self, length: int) -> None:
        await self.csr_write("DMA_CONFIG", DMA_CTRL_CONFIG, DMA_CONFIG_ENABLED_ND)
        await self.csr_write(
            "DMA_DST_ADDRESS_LO", DMA_CTRL_DST_ADDRESS_LO, DMA_DST_ADDR & 0xFFFF_FFFF
        )
        await self.csr_write("DMA_DST_ADDRESS_HI", DMA_CTRL_DST_ADDRESS_HI, DMA_DST_ADDR >> 32)
        await self.csr_write(
            "DMA_SRC_ADDRESS_LO", DMA_CTRL_SRC_ADDRESS_LO, DMA_SRC_ADDR & 0xFFFF_FFFF
        )
        await self.csr_write("DMA_SRC_ADDRESS_HI", DMA_CTRL_SRC_ADDRESS_HI, DMA_SRC_ADDR >> 32)
        await self.csr_write("DMA_LENGTH_LO", DMA_CTRL_LENGTH_LO, length)
        await self.csr_write("DMA_LENGTH_HI", DMA_CTRL_LENGTH_HI, 0)
        await self.csr_write("DMA_DST_STRIDE_LO", DMA_CTRL_DST_STRIDE_LO, 0)
        await self.csr_write("DMA_DST_STRIDE_HI", DMA_CTRL_DST_STRIDE_HI, 0)
        await self.csr_write("DMA_SRC_STRIDE_LO", DMA_CTRL_SRC_STRIDE_LO, 0)
        await self.csr_write("DMA_SRC_STRIDE_HI", DMA_CTRL_SRC_STRIDE_HI, 0)
        await self.csr_write("DMA_NUM_REPETITIONS_LO", DMA_CTRL_NUM_REPETITIONS_LO, 1)
        await self.csr_write("DMA_NUM_REPETITIONS_HI", DMA_CTRL_NUM_REPETITIONS_HI, 0)

    async def _start_dma(self) -> int:
        start_id = await self.csr_read("DMA_NEXT_ID_0_START", DMA_CTRL_NEXT_ID_0)
        assert start_id != 0, "DMA command was not accepted"
        return start_id

    async def _wait_dma_done(self, baseline_done: int) -> None:
        for _ in range(200):
            done = await self.csr_read("DMA_DONE_0_POLL", DMA_CTRL_DONE_0)
            if done > baseline_done:
                return
            await ClockCycles(self._dut().clk_smc_i, 20)
        status = await self.csr_read("DMA_STATUS_0_TIMEOUT", DMA_CTRL_STATUS_0)
        raise AssertionError(
            f"DMA did not complete: baseline_done={baseline_done} status=0x{status:x}"
        )

    async def _observe_backend_only_keep_enabled(self, window: int) -> dict:
        """Prove keep-enabled under backend-only after a free-running wake.

        S3 / CHK-DMA-WAKEUP-BACKEND:
          1) prior activity wake leaves the shared DMA clock free-running
          2) establish backend_busy=1 && frontend_busy=0
          3) gated clock toggles every cycle for the entire observed window
        Not gated-off→resume.
        """
        dut = self._dut()
        state = {
            "be_at": -1,
            "smc": 0,
            "edges_before_be": 0,
            "fe_seen": 0,
            "busy_seen": 0,
            "free_running": False,
        }
        stop_pre = {"done": False}

        async def _edge_before_be() -> None:
            while not stop_pre["done"]:
                await RisingEdge(dut.tb_dma_gated_clk)
                if not stop_pre["done"]:
                    state["edges_before_be"] += 1
                    # Multiple gated edges ⇒ free-running after activity wake.
                    if state["edges_before_be"] >= 4:
                        state["free_running"] = True

        edge_mon = cocotb.start_soon(_edge_before_be())
        # Accept backend-only only after free-running is established (and after
        # some frontend/busy activity), so startup be=1&fe=0 glitches cannot
        # stand in for keep-enabled under a free-running clock.
        for cyc in range(BACKEND_ONLY_TIMEOUT_SMC):
            await RisingEdge(dut.clk_smc_i)
            state["smc"] = cyc + 1
            fe = self._sample_bit("tb_dma_frontend_busy")
            be = self._sample_bit("tb_dma_backend_busy")
            busy = self._sample_bit("tb_dma_busy")
            if fe == 1:
                state["fe_seen"] = 1
            if busy == 1:
                state["busy_seen"] = 1
            if (
                state["free_running"]
                and (state["fe_seen"] or state["busy_seen"])
                and be == 1
                and fe == 0
            ):
                state["be_at"] = state["smc"]
                break
        stop_pre["done"] = True
        await Timer(1, unit="ps")
        edge_mon.kill()

        if state["be_at"] < 0:
            fe = self._sample_bit("tb_dma_frontend_busy")
            be = self._sample_bit("tb_dma_backend_busy")
            raise AssertionError(
                f"TIMEOUT waiting backend-only keep-enabled window: "
                f"frontend_busy={fe} backend_busy={be} "
                f"edges_before={state['edges_before_be']} "
                f"free_running={state['free_running']} "
                f"fe_seen={state['fe_seen']} busy_seen={state['busy_seen']}"
            )

        # Observe the entire backend-only window. Per cycle, the busy pair is sampled before the
        # clk_smc_i rise and a gated edge has to fall on that rise.
        edges = 0
        fe_seen = 0
        be_min = 1
        for cyc in range(window):
            fe_seen |= self._sample_bit("tb_dma_frontend_busy")
            be_min &= self._sample_bit("tb_dma_backend_busy")
            _, edge = await self._cycle_step()
            if not edge:
                raise AssertionError(
                    f"missing toggle on DMA gated clock during backend-only "
                    f"window at cycle {cyc}: edges_so_far={edges} window={window}"
                )
            edges += 1

        if fe_seen != 0:
            raise AssertionError(
                f"frontend_busy asserted during claimed backend-only window "
                f"(fe_seen={fe_seen} window={window})"
            )
        if be_min != 1:
            raise AssertionError(
                f"backend_busy dropped during claimed backend-only window "
                f"(be_min={be_min} window={window})"
            )
        if edges != window:
            raise AssertionError(
                f"incomplete every-cycle observation during backend-only window: "
                f"edges={edges} window={window}"
            )

        return {
            "be_at": state["be_at"],
            "edges": edges,
            "window": window,
            "edges_before_be": state["edges_before_be"],
            "fe_seen_before": state["fe_seen"],
            "frontend_busy": 0,
            "backend_busy": 1,
        }

    # ---- P2 (SMC_CG_P2_001) helpers -----------------------------------
    # Producer for the hysteresis gater's busy_i is `dma_frontend_wakeup |
    # dma_backend_busy` (hw/ip/idma_wrapper/rtl/idma_wrapper.sv); tb_top.sv
    # exposes it verbatim as tb_dma_gater_busy ("Gater busy_i ... T0 for
    # hyst measure"). A plain status *read* pulses only the frontend's
    # control-bridge busy (idma_frontend_wrapper.sv, an AXI transaction
    # accepted by the AXI4-Lite bridge and not yet answered) -- a short,
    # frontdoor, backend-free activity pulse, never a force/deposit.

    async def _cycle_step(self) -> tuple[int, int]:
        """Advance to the next clk_smc_i rise; return (gater busy, gated clock edge) of it."""
        return await cg.clock_step(self._dut(), "tb_dma_gated_clk", "tb_dma_gater_busy")

    async def _program_cg_field(self, *, enable: bool, hyst_value: int) -> int:
        """Program DMA_CG_EN / CG_HYSTERESIS via the generated field mask/shift
        (never a hand literal -- policy
        [ADDRESS-FROM-AUTHORITATIVE-MAP]). `hyst_value` may exceed the field's
        own width (e.g. 64 against the 6-bit CG_HYSTERESIS_W field); the write
        is masked through CG_HYST_MASK exactly as firmware computing the same
        register word would, so an out-of-range request truncates on the real
        register rather than being special-cased here. Returns the resulting
        stored field value (post-truncation), independent of the DUT's own
        clock-enable trace.
        """
        cur = await self.csr_read("P2_CLOCK_GATE_CONTROL_RD", CLOCK_GATE_CONTROL, length=8)
        shifted = (hyst_value << CG_HYST_SHIFT) & CG_HYST_MASK
        nxt = (cur & ~DMA_CG_EN & ~CG_HYST_MASK) | shifted
        if enable:
            nxt |= DMA_CG_EN
        await self.csr_write("P2_CLOCK_GATE_CONTROL_WR", CLOCK_GATE_CONTROL, nxt, length=8)
        rb = await self.csr_read("P2_CLOCK_GATE_CONTROL_RB", CLOCK_GATE_CONTROL, length=8)
        want_en = DMA_CG_EN if enable else 0
        got_en = rb & DMA_CG_EN
        assert got_en == want_en, f"dma_cg_en readback {got_en} != {want_en}"
        stored = (rb & CG_HYST_MASK) >> CG_HYST_SHIFT
        expected_stored = shifted >> CG_HYST_SHIFT
        assert stored == expected_stored, (
            f"cg_hysteresis readback {stored} != expected truncated value "
            f"{expected_stored} (requested {hyst_value})"
        )
        return stored

    async def _p2_settle_idle(self, bound: int, need_idle: int = 8) -> None:
        """Bounded wait for a clean idle+gated baseline (TIMEOUT-MUST-FAIL:
        finite bound, fails with last-state diagnostic on expiry)."""
        consecutive = 0
        for _ in range(bound):
            busy, edge = await self._cycle_step()
            if edge or busy:
                consecutive = 0
            else:
                consecutive += 1
                if consecutive >= need_idle:
                    return
        busy = self._sample_bit("tb_dma_gater_busy")
        raise AssertionError(
            f"P2 settle: DUT did not reach idle+gated within {bound} cycles "
            f"(last gater_busy={busy})"
        )

    async def _scan_activity_and_gate(
        self, trigger_coro, max_cycles: int, trail_margin: int
    ) -> list[tuple[int, int]]:
        """Run one frontdoor activity pulse concurrently while sampling
        (busy, gated_edge) every clk_smc_i period, for up to `max_cycles`
        periods, stopping once the pulse has completed and at least
        `trail_margin` extra periods have been observed (enough room to see
        the countdown expire). TIMEOUT-MUST-FAIL: bounded, fails with the
        tail of the observed timeline on expiry."""
        task = cocotb.start_soon(trigger_coro)
        timeline: list[tuple[int, int]] = []
        trailing = 0
        for _ in range(max_cycles):
            busy, edge = await self._cycle_step()
            timeline.append((busy, edge))
            if task.done():
                trailing += 1
                if trailing >= trail_margin:
                    break
        if not task.done():
            raise AssertionError(
                f"activity pulse task did not complete within {max_cycles} cycles "
                f"(timeline_tail={timeline[-10:]})"
            )
        return timeline

    def _find_last_deassert(
        self, timeline: list[tuple[int, int]], start_idx: int, label: str
    ) -> int:
        result = None
        for i in range(start_idx, len(timeline) - 1):
            if timeline[i][0] == 1 and timeline[i + 1][0] == 0:
                result = i + 1
        if result is None:
            raise AssertionError(
                f"{label}: no activity (busy) de-assert edge found from index "
                f"{start_idx} (timeline_tail={timeline[start_idx:][-10:]})"
            )
        return result

    @staticmethod
    def _assert_delay_grows(measured: dict[str, tuple[int, int]]) -> None:
        """Of any two measurements the larger field value gives the longer delay.

        ``measured`` maps a label to (stored field value, delay). Two measurements of the same
        field value are not compared with each other.
        """
        wrong = [
            (low, high)
            for low, (field_low, delay_low) in measured.items()
            for high, (field_high, delay_high) in measured.items()
            if field_low < field_high and delay_low >= delay_high
        ]
        assert not wrong, (
            f"re-gate delay does not grow with the programmed hysteresis for {wrong}; "
            f"(field, delay) measured {measured}"
        )

    async def _race_trial(
        self,
        hyst_value: int,
        *,
        early_offset: int = P2_RACE_EARLY_OFFSET_DEFAULT,
        b2b_offset: int = P2_RACE_B2B_OFFSET_DEFAULT,
        late_margin: int = P2_RACE_LATE_MARGIN_DEFAULT,
    ) -> dict:
        """Activity-reassert race (SMC-CG-DMA-HYST.S2): activity returns three times inside the
        countdown, the third time in its last cycles, and the final countdown then runs without
        a disturbance. Every clk_smc_i rise from the first activity on is graded."""
        timeline: list[tuple[int, int]] = []

        async def _cycle() -> None:
            busy, edge = await self._cycle_step()
            timeline.append((busy, edge))

        async def _run_pulse(
            label: str, margin: int = 3, bound: int = P2_RACE_PULSE_BOUND
        ) -> tuple[int, int, int]:
            """One CSR read; returns the index it started at and where busy rose and last fell."""
            start = len(timeline)
            task = cocotb.start_soon(self.csr_read(label, DMA_CTRL_STATUS_0))
            waited = 0
            while not task.done():
                if waited >= bound:
                    raise AssertionError(
                        f"{label}: CSR activity pulse did not complete within {bound} cycles"
                    )
                await _cycle()
                waited += 1
            for _ in range(margin):
                await _cycle()
            fall = self._find_last_deassert(timeline, start, label)
            rise = next(i for i in range(start, fall) if timeline[i][0] == 1)
            return start, rise, fall

        activity = cg.DmaActivityWatch(self._dut())
        _, first_busy, t1 = await _run_pulse("P2_RACE_TRIGGER_1_INIT")
        for _ in range(early_offset):
            await _cycle()
        _, early_rise, t2 = await _run_pulse("P2_RACE_TRIGGER_2_EARLY")
        for _ in range(b2b_offset):
            await _cycle()
        start3, b2b_rise, t3 = await _run_pulse("P2_RACE_TRIGGER_3_B2B")

        # The activity of a read reaches the gate some cycles after the read starts, so the last
        # read starts that much before the countdown cycle it aims at. The delay of the read just
        # done stands for it; the cycle really hit is measured and checked below.
        latency = b2b_rise - start3
        late_wait = hyst_value - late_margin - latency - (len(timeline) - t3)
        assert late_wait >= 1, (
            f"race hyst {hyst_value} too small for late margin {late_margin} + read latency "
            f"{latency} + already-elapsed {len(timeline) - t3}"
        )
        for _ in range(late_wait):
            await _cycle()
        _, late_rise, t4 = await _run_pulse("P2_RACE_TRIGGER_4_LATE")
        for _ in range(hyst_value + P2_RACE_FINAL_MARGIN):
            await _cycle()
        await activity.finish("race", transfer=False)

        # Idle cycles before each reassertion. The activity must return while the countdown
        # runs, or the clock may stop and the race is not exercised.
        idle = {
            "early": early_rise - t1,
            "back-to-back": b2b_rise - t2,
            "late": late_rise - t3,
        }
        for name, cycles in idle.items():
            assert 0 < cycles < hyst_value, (
                f"race {name} reassertion came after {cycles} idle cycles, not inside the "
                f"countdown of {hyst_value}"
            )
        late_left = hyst_value - idle["late"]
        assert late_left <= P2_RACE_LATE_LEFT_MAX, (
            f"the late reassertion left {late_left} cycles of the countdown, more than "
            f"{P2_RACE_LATE_LEFT_MAX} (drawn margin {late_margin})"
        )

        # From the first activity to the last busy fall no idle stretch outlasts the
        # hysteresis, so every rise is due a gated edge.
        missing = [i for i in range(first_busy, t4) if not timeline[i][1]]
        assert not missing, (
            f"the gated clock misses {len(missing)} of {t4 - first_busy} edges between the first "
            f"activity (index {first_busy}) and the last busy fall (index {t4}); busy fell at "
            f"{[t1, t2, t3]} and rose at {[early_rise, b2b_rise, late_rise]}; missing at "
            f"(index, busy) {[(i, timeline[i][0]) for i in missing[:8]]}"
        )
        final_countdown = sum(edge for _, edge in timeline[t4:])
        assert final_countdown == hyst_value, (
            "post-clear countdown did not restart from the full window: "
            f"exactly {hyst_value} expected, observed {final_countdown}"
        )
        errors = cg.gated_clock_errors(timeline, hyst_value)
        assert not errors, (
            f"race: the gated clock differs from its run condition at {len(errors)} of "
            f"{len(timeline)} clk_smc_i rises: {errors[:8]}"
        )

        return {
            "hyst": hyst_value,
            "missing_edges": len(missing),
            "graded_edges": t4 - first_busy,
            "early_offset": idle["early"],
            "b2b_gap": idle["back-to-back"],
            "late_offset": idle["late"],
            "final_countdown": final_countdown,
        }

    async def _p2_extension(self) -> None:
        """P2 extension (SMC_CG_P2_001), additive after the P1 flow in body():
        required-cell hysteresis sweep + seed-driven extras + reassert race."""
        seed = int(os.environ.get("RANDOM_SEED", "1"), 0)
        sweep_gaps, race_hyst_val, early_off, b2b_off, late_margin = _p2_seeded_knobs(seed)
        cocotb.log.info(
            "SEED: %d P2 knobs sweep=%s race_hyst=%d early=%d b2b=%d late_margin=%d",
            seed,
            sweep_gaps,
            race_hyst_val,
            early_off,
            b2b_off,
            late_margin,
        )

        self._log_step(
            "P2-S1",
            "SETUP: re-enable DMA clock gating and confirm idle baseline (no "
            "frontend wakeup, no backend busy, hysteresis counter settling to "
            "0) before the P2 hysteresis sweep",
        )
        self._mark_fence("SETUP")
        await self._program_cg_field(enable=True, hyst_value=0)
        await self._p2_settle_idle(P2_SETTLE_TIMEOUT_SMC)
        assert self._sample_bit("tb_dma_frontend_busy") == 0
        assert self._sample_bit("tb_dma_backend_busy") == 0
        assert self._sample_bit("tb_dma_gater_busy") == 0
        self._mark_fence("ACTIVITY-BASELINE")

        self._log_step(
            "P2-S2",
            "ACTION/RESPONSE/EFFECT for SMC-CG-DMA-HYST.S1: sweep the "
            f"programmed hysteresis over {sweep_gaps} clk_smc_i cycles "
            f"(required={P2_REQUIRED_SWEEP_GAPS} + seed extras)",
        )
        sweep_results: dict[int, tuple[int, int]] = {}
        for gap in sweep_gaps:
            actual_hyst = await self._program_cg_field(enable=True, hyst_value=gap)
            activity = cg.DmaActivityWatch(self._dut())
            timeline = await self._scan_activity_and_gate(
                self.csr_read(f"P2_HYST_SWEEP_GAP_{gap}", DMA_CTRL_STATUS_0),
                max_cycles=P2_SWEEP_MAX_CYCLES,
                trail_margin=P2_SWEEP_TRAIL_MARGIN,
            )
            label = f"gap={gap}(hyst_field={actual_hyst})"
            await activity.finish(label, transfer=False)
            t0 = self._find_last_deassert(timeline, 0, label)
            observed = sum(edge for _, edge in timeline[t0:])
            # The first idle cycle is the first clk_smc_i rise that samples the
            # activity input of the gate at 0, and that rise is counted as 1. Equality
            # has no slack: one cycle more or fewer fails. CG_HYSTERESIS is a 6-bit
            # field, so gap=64 truncates to `actual_hyst == 0`, and a gate that clamps
            # it to a large value fails this compare.
            assert observed == actual_hyst, (
                f"{label}: the gated clock gave {observed} edges after the last activity "
                f"de-assert, expected one at each of the {actual_hyst} idle cycles "
                f"programmed"
                + (
                    f" (programmed gap {gap} truncates to {actual_hyst} in the "
                    f"6-bit CG_HYSTERESIS field)"
                    if gap > 63
                    else ""
                )
            )
            # The clock also runs at every rise with activity, whatever the hysteresis: with a
            # field value of 0 the count above is met by a gate that never opens.
            errors = cg.gated_clock_errors(timeline, actual_hyst)
            assert not errors, (
                f"{label}: the gated clock differs from its run condition at {len(errors)} of "
                f"{len(timeline)} clk_smc_i rises: {errors[:8]}"
            )
            # Recorded ONLY after the compares passed above.
            sweep_results[gap] = (actual_hyst, observed)
        # Implied by the equality above; an extra compare over the swept values.
        self._assert_delay_grows({f"gap={g}": m for g, m in sweep_results.items()})
        missing_required = [g for g in P2_REQUIRED_SWEEP_GAPS if g not in sweep_results]
        assert not missing_required, f"sweep required cells not observed: {missing_required}"
        # Coverage artifact books the required_cells, and books a cell only
        # from a measurement that passed its compares -- not from a
        # restatement of the required list. The 0..8 band is swept above but
        # excluded from the booking per P2_LOW_BAND_EXCLUSION_REASON.
        cells_hit = [f"hyst-gap={g}" for g in P2_REQUIRED_SWEEP_GAPS if g in sweep_results]
        cell_measurements = {
            f"hyst-gap={g}": {
                "programmed_gap": g,
                "hyst_field": sweep_results[g][0],
                "observed_deassert_cycle": sweep_results[g][1],
            }
            for g in sweep_results
        }
        cov_path = _emit_p2_hyst_sweep_coverage_report(cells_hit, cell_measurements)
        self._emit_chk(
            "CHK-DMA-HYST-SWEEP",
            "CHK-DMA-HYST-SWEEP: "
            + " ".join(
                f"gap{g}(hyst_field={sweep_results[g][0]},deassert_cyc={sweep_results[g][1]})"
                for g in sweep_gaps
            )
            + f" coverage_artifact={cov_path.name} cells={','.join(cells_hit)}"
            + " excluded="
            + ",".join(f"hyst-gap={g}" for g in P2_LOW_BAND_SWEEP_GAPS)
            + f" seed={seed}",
        )
        self._mark_fence(f"SWEEP-COMPLETE({len(cells_hit)}-cells)")

        self._log_step(
            "P2-S3",
            "ACTION/RESPONSE/EFFECT for SMC-CG-DMA-HYST.S2: activity-reassert "
            "race (three reassertions inside the countdown, the last one shortly before expiry)",
        )
        race_hyst = await self._program_cg_field(enable=True, hyst_value=race_hyst_val)
        await self._p2_settle_idle(P2_SETTLE_TIMEOUT_SMC)
        race = await self._race_trial(
            race_hyst,
            early_offset=early_off,
            b2b_offset=b2b_off,
            late_margin=late_margin,
        )
        self._assert_delay_grows(
            {f"gap={g}": m for g, m in sweep_results.items()}
            | {"race": (race_hyst, race["final_countdown"])}
        )
        self._emit_chk(
            "CHK-DMA-HYST-RACE",
            "CHK-DMA-HYST-RACE: missing_edges={}/{} hyst={} early_offset={} "
            "b2b_gap={} late_offset={} final_countdown_restarted_full={}".format(
                race["missing_edges"],
                race["graded_edges"],
                race["hyst"],
                race["early_offset"],
                race["b2b_gap"],
                race["late_offset"],
                race["final_countdown"],
            ),
        )
        self._mark_fence("RACE-REASSERT-EARLY")
        self._mark_fence("RACE-REASSERT-LAST")

        self._log_step(
            "P2-S4",
            "TIMEOUT: every bounded wait above has a finite bound, "
            "a fail-on-expiry path, and a last-state diagnostic",
        )
        self._emit_chk(
            "CHK-TIMEOUT-PATHS",
            "CHK-TIMEOUT-PATHS: sweep_bound_smc_cycles={} settle_bound_smc_cycles={} "
            "race_pulse_bound_smc_cycles={} race_final_bound_smc_cycles={} "
            "last_gater_busy={} dma_cg_en={}".format(
                P2_SWEEP_MAX_CYCLES,
                P2_SETTLE_TIMEOUT_SMC,
                P2_RACE_PULSE_BOUND,
                race_hyst + P2_RACE_FINAL_MARGIN,
                self._sample_bit("tb_dma_gater_busy"),
                self._sample_bit("tb_dma_cg_en"),
            ),
        )

        # OBSERVED side: the cells actually booked by the sweep, each appended
        # only after its deassert-cycle compares passed. EXPECTED side:
        # the independent literal P2_GRADED_CELL_NAMES.
        sweep_fence = f"SWEEP-COMPLETE({len(cells_hit)}-cells)"
        assert cells_hit == list(P2_GRADED_CELL_NAMES), (
            f"P2 sweep booked {cells_hit}, expected exactly "
            f"{list(P2_GRADED_CELL_NAMES)} (independent literal, not derived "
            f"from P2_REQUIRED_SWEEP_GAPS or from cells_hit)"
        )
        fence_terms = [t for t, _ in self.fence[-5:]]
        expected_p2_pre_pass = [
            "SETUP",
            "ACTIVITY-BASELINE",
            # Literal-derived count, so the emitted fence term (built from
            # len(cells_hit) in `sweep_fence`) is compared against a number this
            # sequence states independently of what it booked.
            f"SWEEP-COMPLETE({len(P2_GRADED_CELL_NAMES)}-cells)",
            "RACE-REASSERT-EARLY",
            "RACE-REASSERT-LAST",
        ]
        assert fence_terms == expected_p2_pre_pass, f"P2 NONVAC fence order wrong: {fence_terms}"
        # The token is written under the SAME name the testcase gate requires
        # (`CHK-NONVAC-P2`), so each required name resolves to exactly one
        # greppable line in the kept log and the P1 and P2 fences do not share a
        # spelling ([EVIDENCE-TOKEN-CONDITIONAL]).
        p2_nonvac_line = (
            f"CHK-NONVAC-P2: SETUP < ACTIVITY-BASELINE < {sweep_fence} < "
            "RACE-REASSERT-EARLY < RACE-REASSERT-LAST < PASS"
        )
        cocotb.log.info("%s", p2_nonvac_line)
        self.chk_seen["CHK-NONVAC-P2"] = p2_nonvac_line
        self._mark_fence("PASS")
        cocotb.log.info("smc_dma_cg_activity_test_seq P2 extension PASS")

    async def body(self) -> None:
        dut = self._dut()
        for port in (
            "tb_dma_cg_en",
            "tb_dma_gated_clk",
            "tb_dma_busy",
            "tb_dma_frontend_busy",
            "tb_dma_backend_busy",
            "tb_dma_gater_busy",
            "tb_dma_frontend_wakeup",
        ):
            assert hasattr(dut, port), f"missing TB observation port {port}"

        if DMA_MODEL_REGION not in self.memory_model.regions:
            self.memory_model.add_region(DMA_MODEL_REGION, DMA_SRC_ADDR, DMA_MODEL_SIZE)

        await self._program_output_fabric_pass_all()
        # Prefill both S2 and S3 source/dest buffers.
        await self._write_bytes(DMA_SRC_ADDR, DMA_PAYLOAD_S3)
        await self._write_bytes(DMA_DST_ADDR, bytes(0x5A for _ in range(len(DMA_PAYLOAD_S3))))

        # ---- S1: gate-off while idle, cg enabled ----
        self._log_step("S1", "enable dma_cg_en, idle, observe shared DMA clock gates off")
        # The hysteresis is programmed while gating is still disabled: the count of the gate
        # reloads until the enable rises, so it starts from this value.
        await self._program_cg(enable=False, hyst=HYST_CYCLES)
        (free,) = await cg.count_edges_at_smc_rise(dut, ("tb_dma_gated_clk",), IDLE_OBSERVE)
        assert free == IDLE_OBSERVE, (
            f"gated clock not free-running before the enable: edges={free}/{IDLE_OBSERVE}"
        )
        assert self._sample_bit("tb_dma_gater_busy") == 0
        # The recording starts before the enable write and ends IDLE_OBSERVE rises after the last
        # one that may carry an edge, so no edge in between goes unseen.
        meter = cg.GatedClockMeter(dut, "tb_dma_gated_clk", "tb_dma_cg_en")
        await self._program_cg(enable=True, hyst=HYST_CYCLES)
        await ClockCycles(dut.clk_smc_i, HYST_CYCLES + IDLE_OBSERVE)
        assert self._sample_bit("tb_dma_gater_busy") == 0
        before, after = cg.split_at_enable(await meter.finish(), "tb_dma_cg_en")
        assert all(before), (
            f"the gated clock has {sum(before)} edges in the {len(before)} clk_smc_i rises "
            f"before the enable, expected one at each"
        )
        # The port has been idle since before the enable, so the clock stops no later than the
        # hysteresis after it (clk_rst.adoc) and does not start again. Every edge is counted.
        edges_after_enable = sum(after)
        assert edges_after_enable <= HYST_CYCLES, (
            f"the gated clock gave {edges_after_enable} edges in the {len(after)} clk_smc_i "
            f"rises after gating was enabled on an idle DMA, expected at most the hysteresis "
            f"of {HYST_CYCLES}"
        )
        assert not any(after[edges_after_enable:]), (
            f"the gated clock stopped and ran again on an idle DMA after gating was enabled: "
            f"edges at rises {[n for n, edge in enumerate(after, 1) if edge]}"
        )
        self._emit_chk(
            "CHK-DMA-GATE-OFF",
            f"CHK-DMA-GATE-OFF: edges_after_enable={edges_after_enable} "
            f"hyst={HYST_CYCLES} stopped_for={len(after) - edges_after_enable}",
        )
        self._mark_fence("gate-off-observed")

        # ---- S2: frontend wakeup via DMA start ----
        self._log_step("S2", "start DMA (frontend activity) and observe clock resume")
        baseline_done = await self.csr_read("DMA_DONE_0_BASELINE", DMA_CTRL_DONE_0)
        await self._program_dma_descriptors(len(DMA_PAYLOAD_S2))
        # Descriptors may wake the gater; re-settle so NEXT_ID is the wakeup edge.
        await self._wait_gated_off(HYST_CYCLES)

        # The recording starts on the stopped clock and covers the launch. CHANGELOG.md states
        # when this gate opens: "SMC DMA clock gate waited for its busy hysteresis instead
        # of opening as soon as the DMA had work". It agrees with the idma_wrapper page, where the
        # clock "runs while the frontend or a backend is busy". The "bus-aware wakeup" of
        # clk_rst.adoc is the frontend gate. So the first clk_smc_i rise that finds the DMA with
        # work must already be a gated rise, and the DMA has work no later than its busy output
        # rises.
        meter = cg.GatedClockMeter(dut, "tb_dma_gated_clk", "tb_dma_gater_busy")
        busy_meter = cg.GatedClockMeter(dut, "tb_dma_gated_clk", "tb_dma_busy")
        activity = cg.DmaActivityWatch(dut)
        # The read that starts the DMA runs beside the recording and is judged after it: a lost
        # clock edge can keep the read from returning.
        launch = cocotb.start_soon(self._start_dma())
        busy_seen = False
        for _ in range(RESUME_TIMEOUT_SMC * 8):
            await RisingEdge(dut.clk_smc_i)
            busy_seen = busy_seen or self._sample_bit("tb_dma_busy") == 1
            if launch.done() and busy_seen:
                break
        await ClockCycles(dut.clk_smc_i, WAKEUP_WINDOW)
        samples = await meter.finish()
        work = [level for level, _ in samples]
        busy_out = [level for level, _ in await busy_meter.finish()]
        clock = [edge for _, edge in samples]
        assert 1 in work and 1 in clock, (
            f"DMA start: work at {sum(work)} and gated edges at {sum(clock)} of {len(samples)} "
            f"clk_smc_i rises, expected both"
        )
        work_at, resume_at = work.index(1), clock.index(1)
        lost_cycles = resume_at - work_at
        assert lost_cycles == 0, (
            f"the gated clock resumed {lost_cycles} clk_smc_i cycle(s) after the first rise that "
            f"found the DMA with work (rise {work_at})"
        )
        # From the stopped clock on, the clock follows its run condition at every rise.
        errors = cg.gated_clock_errors(samples, HYST_CYCLES)
        assert not errors, (
            f"DMA start: the gated clock differs from its run condition at {len(errors)} of "
            f"{len(samples)} clk_smc_i rises: {errors[:8]}; first work at rise {work_at}"
        )
        assert launch.done() and busy_seen, (
            f"DMA start: read returned={launch.done()} DMA busy seen={busy_seen} within "
            f"{RESUME_TIMEOUT_SMC * 8} clk_smc_i cycles"
        )
        start_task_id = await launch
        # The reference itself must not be late: a work signal that follows the busy output would
        # hide a gate that opens late.
        busy_at = busy_out.index(1)
        assert work_at <= busy_at, (
            f"the activity input of the clock gate rose at rise {work_at}, after the DMA busy "
            f"output at rise {busy_at}"
        )
        await activity.finish("DMA start")
        self._emit_chk(
            "CHK-DMA-WAKEUP-FRONTEND",
            f"CHK-DMA-WAKEUP-FRONTEND: from a stopped clock, cycles lost between the DMA having "
            f"work and the gated clock={lost_cycles} (DMA busy "
            f"{busy_at - work_at} cycles later), then edges={sum(clock)} at the "
            f"{len(samples) - work_at} rises recorded from there on, as the run condition requires "
            f"start_id={start_task_id}",
        )
        self._mark_fence("frontend-wakeup-observed")
        await self._wait_dma_done(baseline_done)

        # ---- S3: keep-enabled under backend-only ----
        # After a prior activity wake leaves the shared DMA clock free-running,
        # establish backend_busy=1 && frontend_busy=0 and prove the gated clock
        # toggles every cycle for the entire observed window.
        # Do NOT re-settle to gated-off or measure gated-off→resume.
        self._log_step(
            "S3",
            "gating enabled; after activity wake free-running, observe backend-only "
            "keep-enabled (every-cycle toggles for entire window)",
        )
        assert self._sample_bit("tb_dma_cg_en") == 1, "S3: dma_cg_en unexpectedly 0"
        baseline_done = await self.csr_read("DMA_DONE_0_BASELINE2", DMA_CTRL_DONE_0)
        await self._program_dma_descriptors(len(DMA_PAYLOAD_S3))
        # START is the prior activity wake that leaves the shared clock free-running.
        # Do not wait for gated-off before START.
        # The window below opens some cycles after the backend becomes busy and is short, so the
        # whole transfer is recorded as well, up to a clock that has stopped after it.
        meter = cg.GatedClockMeter(dut, "tb_dma_gated_clk", "tb_dma_gater_busy")
        busy_meter = cg.GatedClockMeter(dut, "tb_dma_gated_clk", "tb_dma_busy")
        activity = cg.DmaActivityWatch(dut)
        try:
            await self._start_dma()
            obs = await self._observe_backend_only_keep_enabled(S3_MEASURE_WINDOW)
            await self._wait_dma_done(baseline_done)
            await ClockCycles(dut.clk_smc_i, TRANSFER_TAIL)
        finally:
            # Judged even when a step above fails: a lost clock edge can be the cause.
            samples = await meter.finish()
            busy_out = [level for level, _ in await busy_meter.finish()]
            # The clock is compared with the activity input of its gate, so that input is checked
            # first: it must not be 0 while the DMA reports busy, and it must agree with the
            # frontend and backend signals at every rise.
            pairs = zip(samples, busy_out)
            unseen = [i for i, ((work, _), busy) in enumerate(pairs) if busy and not work]
            assert not unseen, (
                f"DMA transfer: the activity input of the clock gate is 0 at {len(unseen)} of "
                f"{sum(busy_out)} clk_smc_i rises at which the DMA reports busy, first at rises "
                f"{unseen[:8]}"
            )
            dma_busy_rises = await activity.finish("DMA transfer")
            # Before the first activity the clock may still run down from the descriptor writes.
            first_work = next((i for i, (busy, _) in enumerate(samples) if busy), len(samples))
            transfer = samples[first_work:]
            errors = cg.gated_clock_errors(transfer, HYST_CYCLES)
            assert not errors, (
                f"DMA transfer: the gated clock differs from its run condition at {len(errors)} "
                f"of {len(transfer)} clk_smc_i rises: {errors[:8]}"
            )
        active = sum(busy for busy, _ in transfer)
        idle_edges = sum(edge for busy, edge in transfer if not busy)
        # With no error, a rise without an edge is one at which the clock had to be stopped.
        stopped = sum(not edge for _, edge in transfer)
        assert sum(busy_out) and stopped, (
            f"DMA transfer: DMA busy at {sum(busy_out)} rises and the clock stopped at {stopped}, "
            f"expected both in the recording"
        )
        self._emit_chk(
            "CHK-DMA-WAKEUP-BACKEND",
            "CHK-DMA-WAKEUP-BACKEND: during a backend-only window "
            "(backend_busy=1 && frontend_busy=0), the shared DMA clock toggles "
            f"every cycle for the entire observed window "
            f"(edges={obs['edges']} window={obs['window']} "
            f"edges_before_be={obs['edges_before_be']} be_at={obs['be_at']}); over the "
            f"whole transfer an edge at each of the {active} rises with activity, "
            f"idle_rises={len(transfer) - active} idle_edges={idle_edges} stopped_rises={stopped}; "
            f"activity seen at all {sum(busy_out)} rises with DMA busy and at all "
            f"{dma_busy_rises} rises with the frontend or a backend busy, and at none with the DMA "
            f"idle",
        )
        self._mark_fence("backend-only-keep-enabled-observed")

        # ---- S4: gating disabled keeps clock continuous while idle ----
        self._log_step("S4", "deassert dma_cg_en; idle clock stays continuously enabled")
        await self._program_cg(enable=False, hyst=HYST_CYCLES)
        assert self._sample_bit("tb_dma_cg_en") == 0
        await ClockCycles(dut.clk_smc_i, HYST_CYCLES + 4)
        (edges,) = await cg.count_edges_at_smc_rise(dut, ("tb_dma_gated_clk",), IDLE_OBSERVE)
        # Continuously enabled: every clk_smc_i rise has a gated rising edge.
        assert edges == IDLE_OBSERVE, (
            f"gated intervals while cg disabled: edges={edges} window={IDLE_OBSERVE}"
        )
        self._emit_chk(
            "CHK-DMA-GATING-DISABLED",
            f"CHK-DMA-GATING-DISABLED: edges={edges} window={IDLE_OBSERVE}",
        )
        self._mark_fence("gating-disabled-observed")

        # ---- CHK-NONVAC ordered fence ----
        order = [t for t, _ in self.fence]
        expected = [
            "gate-off-observed",
            "frontend-wakeup-observed",
            "backend-only-keep-enabled-observed",
            "gating-disabled-observed",
        ]
        assert order == expected, f"NONVAC fence order wrong: {order}"
        self._emit_chk(
            "CHK-NONVAC",
            "CHK-NONVAC: gate-off-observed < frontend-wakeup-observed < "
            "backend-only-keep-enabled-observed < gating-disabled-observed < PASS",
        )
        self._mark_fence("PASS")
        cocotb.log.info("smc_dma_cg_activity_test_seq PASS")

        # ---- P2 (SMC_CG_P2_001) extension ----
        await self._p2_extension()
