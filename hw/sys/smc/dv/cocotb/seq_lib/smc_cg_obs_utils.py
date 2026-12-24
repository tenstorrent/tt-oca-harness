# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared LIVE observation helpers for SMC clock-gating cocotb sequences.

Logging policy: every record this module emits goes through ``cocotb.log``.
A module-level ``logging.getLogger(__name__)`` is **not** captured by the
cocotb/pyuvm runner, so the ``CHK-*`` / ``STEP`` / ``FENCE`` records written
through one never reach the kept log -- an evidence token that exists only in
the Python process cannot be re-verified by an audit
(``[EVIDENCE-TOKEN-CONDITIONAL]``). No module-level logger belongs here.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time

from . import smc_addr_map as _addr

# Re-exported: callers do `import smc_cg_obs_utils as cg` then `cg.PASS_ALL_CONFIG`.
from .smc_output_fabric_vip_utils import PASS_ALL_CONFIG as PASS_ALL_CONFIG

# Authoritative addresses / field masks (generated headers via smc_addr_map).
CLOCK_GATE_CONTROL = _addr.CLOCK_GATE_CONTROL
DMA_CG_EN = _addr.DMA_CG_EN
ZEROER_CG_EN = _addr.ZEROER_CG_EN
CG_HYST_SHIFT = _addr.CG_HYST_SHIFT
CG_HYST_MASK = _addr.CG_HYST_MASK

INBOUND0_FILTER_CONFIG = _addr.INBOUND0_FILTER_CONFIG
INBOUND0_START = _addr.INBOUND0_START
INBOUND0_END = _addr.INBOUND0_END
OUTBOUND0_FILTER_CONFIG = _addr.OUTBOUND0_FILTER_CONFIG
OUTBOUND0_START = _addr.OUTBOUND0_START
OUTBOUND0_END = _addr.OUTBOUND0_END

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

ZEROER_CTRL_DEST_ADDR = _addr.ZEROER_CTRL_DEST_ADDR
ZEROER_CTRL_SIZE = _addr.ZEROER_CTRL_SIZE
ZEROER_CTRL_STATUS = _addr.ZEROER_CTRL_STATUS

#: `clk_rst.adoc`: the cool-reset pin passes a 32-sample reference-clock
#: de-glitcher before it reaches the primary reset. The pin falls between two
#: samples, so the assertion completes within one more reference cycle.
COOL_RESET_DEGLITCH_REF_CYCLES = 32
COOL_RESET_ASSERT_BOUND_REF_CYCLES = COOL_RESET_DEGLITCH_REF_CYCLES + 1


def sample_bit(dut, name: str) -> int:
    handle = getattr(dut, name)
    val = handle.value
    if val.is_resolvable is False:
        raise AssertionError(f"{name} sample is X/Z (unobservable)")
    return int(val)


def mark_fence(fence: list[tuple[str, int]], term: str) -> None:
    t = int(get_sim_time(unit="ns"))
    fence.append((term, t))
    cocotb.log.info("FENCE %s @ %dns", term, t)


def emit_chk(chk_seen: dict[str, str], name: str, line: str) -> None:
    cocotb.log.info("%s", line)
    chk_seen[name] = line


def log_step(step_id: str, msg: str) -> None:
    cocotb.log.info("STEP %s: %s", step_id, msg)


async def count_gated_rising(dut, gated_clk_name: str, smc_cycles: int) -> int:
    """Count rising edges on a TB-lifted gated clock over ~smc_cycles of clk_smc_i.

    Yields one timestep before raising the stop flag so a same-time gated edge
    at the window close can be counted (mitigates free-running N-1 under-count).
    Prefer :func:`count_enabled_at_smc_rise` for exact every-cycle proof.
    """
    edges = {"n": 0}
    stop = {"done": False}
    gated = getattr(dut, gated_clk_name)

    async def _edge_counter() -> None:
        while not stop["done"]:
            await RisingEdge(gated)
            if not stop["done"]:
                edges["n"] += 1

    counter = cocotb.start_soon(_edge_counter())
    await ClockCycles(dut.clk_smc_i, smc_cycles)
    # Let a same-timestep gated RisingEdge handler run before we stop it.
    await Timer(1, unit="ps")
    stop["done"] = True
    await Timer(1, unit="ps")
    counter.cancel()
    return edges["n"]


async def count_enabled_at_smc_rise(dut, gated_clk_name: str, smc_cycles: int) -> int:
    """Count how many of ``smc_cycles`` successive clk_smc rising edges sample gated==1.

    Same-domain free-running gated clocks (test_en bypass / disable_cg) sample 1
    on every SMC rise → return equals ``smc_cycles``.  A gated-off cycle samples 0.
    This avoids RisingEdge start/stop races that under- or over-count edge totals.
    Leaves the scheduler outside ReadOnly so the caller may drive TB pins next.
    """
    gated = getattr(dut, gated_clk_name)
    hits = 0
    for _ in range(smc_cycles):
        await RisingEdge(dut.clk_smc_i)
        await ReadOnly()
        val = gated.value
        if val.is_resolvable is False:
            raise AssertionError(f"{gated_clk_name} sample is X/Z (unobservable)")
        if int(val) == 1:
            hits += 1
    # Exit ReadOnly before returning (caller may drive tb_test_en_i etc.).
    await Timer(1, unit="ps")
    return hits


async def count_enabled_pair_at_smc_rise(
    dut, gated_a: str, gated_b: str, smc_cycles: int
) -> tuple[int, int]:
    """Concurrent per-SMC-rise enable samples for two gated clocks (same window)."""
    ga = getattr(dut, gated_a)
    gb = getattr(dut, gated_b)
    hits_a = 0
    hits_b = 0
    for _ in range(smc_cycles):
        await RisingEdge(dut.clk_smc_i)
        await ReadOnly()
        va = ga.value
        vb = gb.value
        if va.is_resolvable is False:
            raise AssertionError(f"{gated_a} sample is X/Z (unobservable)")
        if vb.is_resolvable is False:
            raise AssertionError(f"{gated_b} sample is X/Z (unobservable)")
        if int(va) == 1:
            hits_a += 1
        if int(vb) == 1:
            hits_b += 1
    await Timer(1, unit="ps")
    return hits_a, hits_b


async def count_enabled_triple_at_smc_rise(
    dut, gated_a: str, gated_b: str, gated_c: str, smc_cycles: int
) -> tuple[int, int, int]:
    """Concurrent per-SMC-rise enable samples for three gated clocks (same window)."""
    ga = getattr(dut, gated_a)
    gb = getattr(dut, gated_b)
    gc = getattr(dut, gated_c)
    hits_a = 0
    hits_b = 0
    hits_c = 0
    for _ in range(smc_cycles):
        await RisingEdge(dut.clk_smc_i)
        await ReadOnly()
        va = ga.value
        vb = gb.value
        vc = gc.value
        if va.is_resolvable is False:
            raise AssertionError(f"{gated_a} sample is X/Z (unobservable)")
        if vb.is_resolvable is False:
            raise AssertionError(f"{gated_b} sample is X/Z (unobservable)")
        if vc.is_resolvable is False:
            raise AssertionError(f"{gated_c} sample is X/Z (unobservable)")
        if int(va) == 1:
            hits_a += 1
        if int(vb) == 1:
            hits_b += 1
        if int(vc) == 1:
            hits_c += 1
    await Timer(1, unit="ps")
    return hits_a, hits_b, hits_c


def gated_clock_errors(samples: list[tuple[int, int]], hyst: int) -> list[str]:
    """Compare a gated clock with its run condition at every clk_smc_i rise.

    ``samples`` holds one ``(busy, edge)`` pair per rise: the activity input of the gate sampled
    at the rise, and 1 when the gated clock rose with it. The recording starts with the clock
    stopped. The clock runs while there is activity and for ``hyst`` idle cycles after it, so an
    edge is due at every busy rise and at the first ``hyst`` idle rises, and at no other rise.
    Returns one entry per rise that differs.
    """
    errors: list[str] = []
    idle = hyst
    for index, (busy, edge) in enumerate(samples):
        idle = 0 if busy else idle + 1
        due = idle <= hyst
        if bool(edge) != due:
            where = "busy" if busy else f"idle rise {idle}"
            errors.append(f"{'missing' if due else 'extra'} edge at sample {index} ({where})")
    return errors


def _check_edge_times(gated_clk_name: str, edges: list[int], rises: set[int]) -> None:
    """A gated clock has its rising edges at clk_smc_i rises only; any other edge fails."""
    stray = [time for time in edges if time not in rises]
    assert not stray, (
        f"{gated_clk_name} rose {len(stray)} time(s) away from a clk_smc_i rise, first at "
        f"simulation steps {stray[:8]}"
    )


async def clock_step(dut, gated_clk_name: str, busy_name: str) -> tuple[int, int]:
    """Advance to the next clk_smc_i rise; return ``(busy, edge)`` of that rise.

    ``busy`` is the signal sampled at the rise and ``edge`` is 1 when the gated clock rose with
    it, matched by time. A gated edge at any other time since the previous step fails. Returns
    one time step after the rise.
    """
    gated = getattr(dut, gated_clk_name)
    entry = get_sim_time("step")
    edges: list[int] = []

    async def _watch() -> None:
        while True:
            await RisingEdge(gated)
            edges.append(get_sim_time("step"))

    watcher = cocotb.start_soon(_watch())
    await RisingEdge(dut.clk_smc_i)
    rise = get_sim_time("step")
    busy = sample_bit(dut, busy_name)
    # The two tasks wake in no fixed order at the rise.
    await Timer(1, unit="ps")
    watcher.cancel()
    # An edge at the entry time belongs to the rise before this step.
    _check_edge_times(gated_clk_name, edges, {entry, rise})
    return busy, int(rise in edges)


class GatedClockMeter:
    """Record ``(level, edge)`` of a gated clock at every clk_smc_i rise.

    ``level_name`` is a signal sampled at each rise, for example the activity input of the gate.
    A gated edge falls on the same time as its clk_smc_i rise and the two tasks wake in no fixed
    order, so an edge is matched to its rise by time. An edge at any other time fails.
    """

    def __init__(self, dut, gated_clk_name: str, level_name: str) -> None:
        self._dut = dut
        self._gated_name = gated_clk_name
        self._level_name = level_name
        self._rises: list[tuple[int, int]] = []
        self._edges: list[int] = []
        self._tasks = [cocotb.start_soon(self._sample_level()), cocotb.start_soon(self._watch())]

    async def _sample_level(self) -> None:
        while True:
            await RisingEdge(self._dut.clk_smc_i)
            self._rises.append((get_sim_time("step"), sample_bit(self._dut, self._level_name)))

    async def _watch(self) -> None:
        gated = getattr(self._dut, self._gated_name)
        while True:
            await RisingEdge(gated)
            self._edges.append(get_sim_time("step"))

    def _match(self, rises: list[tuple[int, int]], end: int) -> list[tuple[int, int]]:
        if not rises:
            return []
        edges = [time for time in self._edges if rises[0][0] <= time < end]
        _check_edge_times(self._gated_name, edges, {time for time, _ in rises})
        with_edge = set(edges)
        return [(level, int(time in with_edge)) for time, level in rises]

    def samples(self) -> list[tuple[int, int]]:
        """Every complete rise so far; the newest is left out, its edge may not be recorded yet."""
        if not self._rises:
            return []
        return self._match(self._rises[:-1], self._rises[-1][0])

    async def finish(self) -> list[tuple[int, int]]:
        """Stop recording one time step later and return every rise, the newest included."""
        await Timer(1, unit="ps")
        for task in self._tasks:
            task.cancel()
        return self._match(self._rises, get_sim_time("step") + 1)


class DmaActivityWatch:
    """Check the activity input of the DMA clock gate against the busy signals of the DMA.

    The clock compares use ``tb_dma_gater_busy`` as their reference. That net also drives the
    gate, so a fault on it moves the clock and the reference together.

    * Busy: ``dma.adoc`` says that "the request manager and backend use a separate
      activity/hysteresis gate" and that "Clock gating does not abort transfers". Read here as: the
      net is 1 while a backend is busy (``tb_dma_backend_busy``).
    * Idle: ``clk_rst.adoc`` says that "Most gates in ``u_smc_base`` are activity-based" and that
      each stops its clock "once the port has been idle for the programmed hysteresis". It gives
      the DMA as the example of a block with "activity detection and hysteresis controls": "DMA
      uses a six-bit hysteresis input and bus-aware wakeup". Read here as: the net is 0 while the
      backend and the frontend (``tb_dma_frontend_busy``) are idle and no AXI control command is
      in flight (``tb_dma_frontend_wakeup``).

    No document gives a time for either, so the first ``MARGIN`` rises of every busy and every idle
    phase are not graded; how many of them differ is logged. Rises with only the frontend busy or
    only a control command in flight are logged and not graded: no document says that they are
    activity of this gate.

    Limits: the backend and wakeup signals are the inputs of the net. One that is itself wrong moves
    both sides and is not seen here, and a net that is late by up to ``MARGIN`` rises passes. A
    design that stops the backend clock while a transfer is stalled for long would fail the busy
    side, although no document forbids it in so many words.
    """

    PARTS = ("tb_dma_frontend_wakeup", "tb_dma_frontend_busy", "tb_dma_backend_busy")
    #: Bench margin in clk_smc_i rises at the start of a phase; not a value from a document.
    MARGIN = 2

    def __init__(self, dut) -> None:
        self._dut = dut
        self._rises: list[tuple[int, int, int, int]] = []
        self._task = cocotb.start_soon(self._sample())

    async def _sample(self) -> None:
        while True:
            await RisingEdge(self._dut.clk_smc_i)
            wakeup, frontend, backend = (sample_bit(self._dut, name) for name in self.PARTS)
            activity = sample_bit(self._dut, "tb_dma_gater_busy")
            self._rises.append((activity, backend, frontend, wakeup))

    async def finish(self, label: str, *, transfer: bool = True) -> int:
        """Stop, fail on a graded difference, and return the number of graded busy rises.

        ``transfer`` says that the recording holds a DMA transfer, so graded busy rises are
        required. Without one, only control commands are activity and they must be seen.
        """
        await Timer(1, unit="ps")
        self._task.cancel()
        graded = {"busy": 0, "idle": 0}
        margin = {"busy": 0, "idle": 0}
        wrong: dict[str, list[int]] = {"busy": [], "idle": []}
        other: list[int] = []
        previous, length = "", 0
        for i, (activity, backend, frontend, wakeup) in enumerate(self._rises):
            phase = "busy" if backend else "other" if frontend or wakeup else "idle"
            length = length + 1 if phase == previous else 1
            previous = phase
            if phase == "other":
                other.append(activity)
                continue
            differs = activity != (phase == "busy")
            if length <= self.MARGIN:
                margin[phase] += differs
                continue
            graded[phase] += 1
            if differs:
                wrong[phase].append(i)
        cocotb.log.info(
            "OBS-DMA-ACTIVITY-INPUT: %s: %d clk_smc_i rises; within the bench margin of %d rises "
            "the activity input is 0 at %d rises with a backend busy and 1 at %d idle rises; with "
            "only the frontend busy or a control command in flight it is 1 at %d of %d rises; "
            "not graded",
            label,
            len(self._rises),
            self.MARGIN,
            margin["busy"],
            margin["idle"],
            sum(other),
            len(other),
        )
        assert not wrong["idle"], (
            f"{label}: the activity input of the clock gate is 1 at {len(wrong['idle'])} of "
            f"{graded['idle']} clk_smc_i rises at which the DMA has been idle for more than "
            f"{self.MARGIN} rises, first at rises {wrong['idle'][:8]}"
        )
        assert not wrong["busy"], (
            f"{label}: the activity input of the clock gate is 0 at {len(wrong['busy'])} of "
            f"{graded['busy']} clk_smc_i rises at which a DMA backend has been busy for more than "
            f"{self.MARGIN} rises, first at rises {wrong['busy'][:8]}"
        )
        assert graded["idle"] and (graded["busy"] if transfer else other), (
            f"{label}: nothing to grade: {graded['idle']} idle rises, {graded['busy']} rises with "
            f"a backend busy, {len(other)} with only the frontend or a control command"
        )
        return graded["busy"]


async def count_edges_at_smc_rise(
    dut, gated_clk_names: tuple[str, ...], smc_cycles: int
) -> tuple[int, ...]:
    """Count the rising edges of each gated clock over ``smc_cycles`` clk_smc_i rises.

    Every edge has to fall on one of the rises. A clock that is stuck at 1 has no edge and
    counts 0, where :func:`count_enabled_at_smc_rise` samples its level and counts every rise.
    """
    meters = [GatedClockMeter(dut, name, "clk_smc_i") for name in gated_clk_names]
    await ClockCycles(dut.clk_smc_i, smc_cycles)
    counts = []
    for meter in meters:
        samples = await meter.finish()
        assert len(samples) == smc_cycles, f"recorded {len(samples)} rises, not {smc_cycles}"
        counts.append(sum(edge for _, edge in samples))
    return tuple(counts)


def split_at_enable(
    samples: list[tuple[int, int]], enable_name: str
) -> tuple[list[int], list[int]]:
    """Edge flags before and after the gate enable rises.

    ``samples`` comes from a :class:`GatedClockMeter` whose level is the enable. The first rise
    that samples the enable at 1 is the first one the gate can act on, so it opens the second
    list. The enable must be 0 at the first rise and must not fall again.
    """
    levels = [level for level, _ in samples]
    assert 1 in levels, f"{enable_name} did not rise in {len(samples)} clk_smc_i rises"
    at = levels.index(1)
    assert at > 0, f"{enable_name} is already 1 at the first rise, so its rise was not seen"
    assert all(levels[at:]), f"{enable_name} fell again in the recorded window"
    edges = [edge for _, edge in samples]
    return edges[:at], edges[at:]


def idle_tail(samples: list[tuple[int, int]]) -> list[int]:
    """The edge flags of the rises after the last busy one; empty when busy was never seen."""
    last_busy = max((i for i, (busy, _) in enumerate(samples) if busy), default=len(samples))
    return [edge for _, edge in samples[last_busy + 1 :]]


async def measure_gate_off_latency(
    dut,
    gated_clk_name: str,
    *,
    max_smc: int,
    diag_names: tuple[str, ...] = (),
) -> int:
    """Cycles from now until gated clock samples 0 at an SMC rise (then stays 0 once).

    Returns the cycle index of the first gated-off sample (0 = already off on the
    first rise). Raises on timeout. Used for the idle gate-off checks.
    """
    gated = getattr(dut, gated_clk_name)
    for cyc in range(max_smc):
        await RisingEdge(dut.clk_smc_i)
        await ReadOnly()
        val = gated.value
        if val.is_resolvable is False:
            raise AssertionError(f"{gated_clk_name} sample is X/Z (unobservable)")
        off = int(val) == 0
        await Timer(1, unit="ps")
        if off:
            return cyc
    diag = " ".join(f"{n}={sample_bit(dut, n)}" for n in diag_names)
    raise AssertionError(
        f"TIMEOUT waiting {gated_clk_name} gate-off within {max_smc} smc cycles {diag}"
    )


async def measure_gate_off_from_enable(
    dut,
    enable_name: str,
    gated_clk_name: str,
    *,
    enable_wait_smc: int,
    max_smc: int,
    diag_names: tuple[str, ...] = (),
) -> tuple[int, int]:
    """Cycles from the gate enable's own rising edge until the gated clock samples 0.

    Both nets are sampled at every clk_smc_i rise. The enable must read 0 on
    the first sample, so the origin is a real edge and not a level already
    present, and must rise within ``enable_wait_smc`` samples. The sample on
    which it first reads 1 is cycle 0; the result is ``(enable_at, latency)``
    with ``enable_at`` that sample's index and ``latency`` the number of
    samples after it on which the gated clock first read 0. Start this as a
    task before the enable is written: the frontdoor accesses that program the
    enable, and any readback after it, then cannot move the origin. Either
    wait expiring is a failure, never a pass ([TIMEOUT-MUST-FAIL]).
    """
    enable = getattr(dut, enable_name)
    gated = getattr(dut, gated_clk_name)
    enable_at = -1
    for cyc in range(enable_wait_smc + max_smc):
        await RisingEdge(dut.clk_smc_i)
        await ReadOnly()
        en_val = enable.value
        g_val = gated.value
        if en_val.is_resolvable is False:
            raise AssertionError(f"{enable_name} sample is X/Z (unobservable)")
        if g_val.is_resolvable is False:
            raise AssertionError(f"{gated_clk_name} sample is X/Z (unobservable)")
        en_on = int(en_val) == 1
        off = int(g_val) == 0
        await Timer(1, unit="ps")
        if enable_at < 0:
            if en_on and cyc == 0:
                raise AssertionError(
                    f"{enable_name} already reads 1 on the first sample: the gate-off "
                    f"latency origin must be the enable's own rising edge"
                )
            if not en_on:
                if cyc + 1 >= enable_wait_smc:
                    diag = " ".join(f"{n}={sample_bit(dut, n)}" for n in diag_names)
                    raise AssertionError(
                        f"TIMEOUT waiting {enable_name} to rise within {enable_wait_smc} "
                        f"smc cycles {diag}"
                    )
                continue
            enable_at = cyc
        if off:
            return enable_at, cyc - enable_at
        if cyc - enable_at >= max_smc:
            break
    diag = " ".join(f"{n}={sample_bit(dut, n)}" for n in diag_names)
    raise AssertionError(
        f"TIMEOUT waiting {gated_clk_name} gate-off within {max_smc} smc cycles of "
        f"{enable_name} rising {diag}"
    )


async def wait_gate_off_edge(
    dut,
    gated_clk_name: str,
    *,
    max_smc: int,
    diag_names: tuple[str, ...] = (),
) -> tuple[float, int]:
    """Wait for the gated clock to sample 1 and then 0 at successive clk_smc_i rises.

    Returns the simulation time in ns of the first gated-off sample that
    follows an enabled one, and the number of samples taken to reach it. A
    caller that starts this as a task before waking the clock is handed the
    gate-off boundary that wake produces and can issue its next access from
    that instant. Expiry is a failure ([TIMEOUT-MUST-FAIL]).
    """
    gated = getattr(dut, gated_clk_name)
    seen_on = False
    for cyc in range(max_smc):
        await RisingEdge(dut.clk_smc_i)
        await ReadOnly()
        val = gated.value
        if val.is_resolvable is False:
            raise AssertionError(f"{gated_clk_name} sample is X/Z (unobservable)")
        on = int(val) == 1
        await Timer(1, unit="ps")
        if on:
            seen_on = True
        elif seen_on:
            return get_sim_time(unit="ns"), cyc + 1
    diag = " ".join(f"{n}={sample_bit(dut, n)}" for n in diag_names)
    raise AssertionError(
        f"TIMEOUT waiting {gated_clk_name} to run and gate off again within {max_smc} smc "
        f"cycles (seen_enabled={seen_on}) {diag}"
    )


async def wait_gated_off(
    dut,
    gated_clk_name: str,
    *,
    hyst: int,
    idle_observe: int,
    timeout_smc: int,
    diag_names: tuple[str, ...] = (),
) -> tuple[int, int]:
    """Wait until idle_observe consecutive smc cycles show zero gated rising edges."""
    last_toggle_at = -1
    for cyc in range(0, timeout_smc, idle_observe):
        edges = await count_gated_rising(dut, gated_clk_name, idle_observe)
        if edges == 0 and cyc >= hyst:
            return cyc + idle_observe, last_toggle_at
        if edges > 0:
            last_toggle_at = cyc + idle_observe
    diag = " ".join(f"{n}={sample_bit(dut, n)}" for n in diag_names)
    raise AssertionError(
        f"TIMEOUT waiting {gated_clk_name} off: last_toggle_at={last_toggle_at} hyst={hyst} {diag}"
    )


async def wait_reset_asserted(dut, rst_name: str, *, ref_cycles: int, ref_period_ns: float) -> int:
    """Wait for an active-low reset output to read 0, sampling every SMC rise.

    The bound is ``ref_cycles`` reference-clock periods of simulation time, so
    it holds at any SMC-to-reference clock ratio. Expiry is a FAILURE
    ([TIMEOUT-MUST-FAIL]). Returns the SMC cycles waited.
    """
    sig = getattr(dut, rst_name)
    start_ns = get_sim_time("ns")
    cycles = 0
    while int(sig.value) != 0:
        if get_sim_time("ns") - start_ns >= ref_cycles * ref_period_ns:
            raise AssertionError(
                f"TIMEOUT waiting {rst_name} assert within {ref_cycles} reference-clock "
                f"cycles ({cycles} smc cycles)"
            )
        await RisingEdge(dut.clk_smc_i)
        cycles += 1
    return cycles


async def wait_enabled(
    dut,
    gated_clk_name: str,
    *,
    timeout_smc: int,
    diag_names: tuple[str, ...] = (),
) -> int:
    """Wait until a gated clock samples enabled again; return the cycle it did.

    The event-driven counterpart to :func:`wait_gated_off`, for the settle
    between driving a bypass/enable and starting a counted window. Expiry is a
    FAILURE with the last observed state of ``diag_names``, never a pass
    ([TIMEOUT-MUST-FAIL]), so it cannot be used as a blind delay.
    """
    for cyc in range(timeout_smc):
        if await count_gated_rising(dut, gated_clk_name, 1) > 0:
            return cyc + 1
    diag = " ".join(f"{n}={sample_bit(dut, n)}" for n in diag_names)
    raise AssertionError(
        f"TIMEOUT waiting {gated_clk_name} to become enabled within "
        f"{timeout_smc} smc cycle(s): {diag}"
    )


async def measure_regate_delay(
    dut,
    gated_clk_name: str,
    *,
    hyst: int,
    timeout_smc: int,
) -> int:
    """Measure cycles from now until gated clock stays quiet for 2 cycles.

    Call immediately after activity ends (busy fallen / access done). Returns the
    cycle index of the last observed gated rising edge (0 if already quiet).
    """
    last_edge_at = -1
    for cyc in range(timeout_smc):
        # Sample one smc cycle of gated edges.
        edges = await count_gated_rising(dut, gated_clk_name, 1)
        if edges > 0:
            last_edge_at = cyc
        elif last_edge_at >= 0 and (cyc - last_edge_at) >= 2:
            return last_edge_at + 1
        elif last_edge_at < 0 and cyc >= max(1, hyst):
            # Never toggled after idle start — delay ≈ 0.
            return 0
    raise AssertionError(
        f"TIMEOUT measuring re-gate delay on {gated_clk_name}: "
        f"last_edge_at={last_edge_at} hyst={hyst}"
    )


def assert_fence_order(fence: list[tuple[str, int]], expected: list[str]) -> None:
    """Structural record only: the term order equals the source order.

    In a straight-line body the recorded order equals ``expected`` by
    construction, so this cannot fail on any RTL -- it is a bookkeeping
    restatement, not a proof. A sequence whose non-vacuity token rests on the
    fence must use :func:`assert_fence_progress` (which adds the DUT-time
    claim) and pair it with a measured contrast in the same token
    (``[NO-ALWAYS-PASS-CHECKER]``).
    """
    order = [t for t, _ in fence]
    assert order == expected, f"NONVAC fence order wrong: {order} expected {expected}"


def assert_fence_progress(fence: list[tuple[str, int]], expected: list[str]) -> list[int]:
    """Fence order **plus** strictly increasing simulation timestamps.

    Unlike :func:`assert_fence_order`, the timestamp leg is a claim about the
    run and not about the source text: it fails if two phases were recorded at
    the same simulation time, i.e. if a phase completed without the DUT
    advancing (a gater that never gates, an activity window that consumed no
    time, a wait that returned immediately). Returns the timestamps so the
    caller can carry them in its evidence token.
    """
    assert_fence_order(fence, expected)
    times = [t for _, t in fence]
    for prev, nxt in zip(times, times[1:]):
        assert nxt > prev, (
            f"NONVAC fence timestamps are not strictly increasing: {fence} -- a "
            f"phase was recorded at the same simulation time as its "
            f"predecessor, so no DUT time elapsed between them"
        )
    return times
