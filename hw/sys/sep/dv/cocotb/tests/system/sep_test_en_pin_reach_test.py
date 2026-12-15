# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""test_en_i reaches every SEP-owned clock-gater test port, the Secure DMA scanmode_i and clock gater, and the VeeR core scan_mode.

no_cpu with ``+skip_fuse_sense`` (no fuse content is used) and
``+sep_require_full_cpu``, VCS only (the walk reads the hierarchy). On VCS the
``lsu_stub_all_live`` target runs on the full-CPU default build. No draw: every
run walks the same hierarchy and drives the same two edges. The test drives no AXI
traffic, so it builds no AXI environment and no AXI scoreboard
(``build_env = False``); its evidence is the CHK lines on the DUT pins.

Contract (``hw/sys/sep/doc/port_table.adoc``, ``test_en_i``: "Drives the
clock-gater test enables and the VeeR core ``scan_mode`` input"; the
clock-gater clause read as every such input):

* Every graded clock-gater pin equals ``test_en_i`` within ``PIN_BOUND``
  ``clk_i`` cycles after the 0 to 1 edge and after the 1 to 0 edge of
  ``test_en_i``.
* Every graded mubi4 pin (the Secure DMA ``scanmode_i``, the clock-gater test
  enable of that IP) reads kMultiBitBool4True (0x6) with ``test_en_i`` = 1 and
  kMultiBitBool4False (0x9) with ``test_en_i`` = 0, within the same bound
  (encodings: ``vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/registers.md:347-348``).
* The VeeR core ``scan_mode`` input
  (``u_dut.u_sep.u_sep_cpu.u_el2_veer_wrapper.scan_mode``) equals ``test_en_i``
  within ``PIN_BOUND`` ``clk_i`` cycles after each edge.

Graded set: the committed inventory (``sep_test_en_pin_inventory.py``, path
and class of each pin), ``GRADED_PINS`` and ``GRADED_MUBI4_PINS``, on every
build. Its selection rule is the SEP-owned boundary: the clock-gater test
inputs that OCAH RTL drives from ``test_en_i``: the test port of each
clock-gater instance that OCAH RTL instantiates, and for the Secure DMA, whose
``scanmode_i`` OCAH RTL drives, both that mubi4 input and the test port of its
clock gater ``dma_clk_gate``. The VeeR core inside ``sep_cpu`` has its own check. The inventory changes only by a reviewed edit.
It is bench configuration that sets the scope of the "every such input"
reading, not a behaviour golden. ``env/sep_test_en_walk.py`` walks ``u_dut``
and finds the handle of each inventory pin. Its source-tree ownership scan
gives the group of each walked pin for the log only: it never selects or fails
a graded pin. ``PIN_BOUND`` is a bench bound: the specification states no
latency.

Checkers:
  CTRL-FULL-CPU      with +sep_require_full_cpu, the build has the full
                    ``sep_cpu`` with the VeeR core; a CPU-stub build fails, so
                    CHK-TEST-EN-CORE-SCAN-MODE always runs.
  CTRL-PIN-WALK      every inventory pin is in the walk with its inventory
                    class, and every mubi4 inventory path resolves: a FAIL
                    names every inventory pin that is not walked or does not
                    resolve and every class mismatch. Walked pins that are not in the
                    inventory are logged with their group and a count per
                    group (INFO-TEST-EN-UNGRADED), and scopes that the simulator
                    cannot iterate are logged by name (INFO-TEST-EN-UNWALKABLE).
  CHK-TEST-EN-PINS  every clock-gater inventory pin equals test_en_i, and
                    every mubi4 inventory pin reads 0x6 for test_en_i = 1 and
                    0x9 for test_en_i = 0, PIN_BOUND clk_i cycles after each
                    edge. A FAIL names every pin that does not (path, class,
                    cell, instantiating module, edge; for a mubi4 pin its
                    value). A pin
                    that holds 0 on both edges equals test_en_i after the 1 to
                    0 edge, so it fails the 0 to 1 edge only; the FAIL line
                    counts it in fail_pins and in stuck_0.
  CHK-TEST-EN-CORE-SCAN-MODE  the VeeR core ``scan_mode`` input equals
                    test_en_i PIN_BOUND clk_i cycles after each edge. The line
                    also logs its value (0, 1 or X) before the first edge and
                    on the first clk_i edge after each drive. Without
                    +sep_require_full_cpu a stub build logs that the pin is
                    absent (INFO-TEST-EN-CORE-SCAN-MODE) and the evidence gate
                    fails the run.

Coverage: the test owns ``sep_static_tieoff_cg.cp_test_en_consumer``. Its
graded window opens after CTRL-PIN-WALK passes and the base read, right before
the 0 to 1 edge, and closes after CHK-TEST-EN-CORE-SCAN-MODE. The cells sample
only from the pass label ``te_pin_pass`` (``env/sep_fcov_gate.py``), which the
test writes only after CHK-TEST-EN-PINS and CHK-TEST-EN-CORE-SCAN-MODE pass:
bit ``test_en_i`` for each edge with at least one graded pin and no failing pin
at that edge. A FAIL closes the window first and writes no label, so no cell
fills.
"""

from __future__ import annotations

from typing import Any

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge
from env.sep_fcov_gate import close_graded_window, open_graded_window, set_test_en_pin_pass
from env.sep_test_en_walk import (
    CLASS_NAMES,
    PIN_BOUND,
    TestEnPin,
    TestEnWalk,
    pin_value,
    pins_not_equal,
    walk_test_en_pins,
)
from sep_base_test import sep_base_test

from tests.system.sep_test_en_pin_inventory import GRADED_MUBI4_PINS, GRADED_PINS

TEST = "sep_test_en_pin_reach_test"

H = 32  # hold after the bound, clk_i cycles (test parameter)
SENSE_BOUND = 20_000
FAIL_LINES = 64  # failing pins printed in the FAIL line; every pin has a log line
# prim_mubi_pkg mubi4 encodings
# (vendor/lowRISC/opentitan/upstream/hw/ip/dma/doc/registers.md:347-348).
MUBI4 = {1: 0x6, 0: 0x9}


def _bit(handle: Any) -> str:
    """Bit 0 of ``handle`` as ``0``/``1``, or ``X`` when it holds X or Z."""
    v = handle.value
    if not getattr(v, "is_resolvable", True):
        return "X"
    return str(int(v) & 1)


def _word(handle: Any) -> int | None:
    """The value of ``handle``, or None when it holds X or Z."""
    v = handle.value
    if not getattr(v, "is_resolvable", True):
        return None
    return int(v)


def _resolve(top: Any, path: str) -> Any | None:
    """The handle at ``path`` (rooted at ``u_dut`` below ``top``), or None."""
    h = top
    for name in path.split("."):
        try:
            h = getattr(h, name)
        except AttributeError:
            return None
    return h


def _fmt(v: int | None) -> str:
    return "X" if v is None else f"0x{v:x}"


@pyuvm.test()
class sep_test_en_pin_reach_test(sep_base_test):
    """Every SEP-owned test pin follows test_en_i on both edges."""

    build_env = False
    required_evidence = ("CHK-TEST-EN-PINS", "CHK-TEST-EN-CORE-SCAN-MODE")

    async def _edge(
        self,
        pins: list[TestEnPin],
        mubi: list[tuple[str, Any]],
        value: int,
        scan_mode: Any | None,
    ) -> tuple[
        list[TestEnPin], int, dict[str, int | None], tuple[str, str], list[tuple[str, int | None]]
    ]:
        """Drive test_en_i to ``value`` and read the pins PIN_BOUND cycles later.

        Returns the pins that do not equal ``value`` at that edge, the count
        that equal it on the first clk_i edge after the drive, the value of
        each pin at the PIN_BOUND read, the core ``scan_mode`` value on the
        first clk_i edge and at the PIN_BOUND read (``-`` when absent), and
        each mubi4 pin (path, value) that does not read ``MUBI4[value]`` at the
        PIN_BOUND read.
        """
        dut: Any = cocotb.top
        await RisingEdge(dut.clk_i)
        dut.test_en_i.value = value
        await RisingEdge(dut.clk_i)
        await ReadOnly()
        first = sum(1 for p in pins if pin_value(p) == value)
        sm_first = _bit(scan_mode) if scan_mode is not None else "-"
        await ClockCycles(dut.clk_i, PIN_BOUND - 1)
        await ReadOnly()
        bad = pins_not_equal(pins, value)
        vals = {p.path: pin_value(p) for p in pins}
        mubi_bad = [(path, _word(h)) for path, h in mubi if _word(h) != MUBI4[value]]
        sm_bound = _bit(scan_mode) if scan_mode is not None else "-"
        await RisingEdge(dut.clk_i)
        await ClockCycles(dut.clk_i, H)
        return bad, first, vals, (sm_first, sm_bound), mubi_bad

    @staticmethod
    def _select_inventory(
        walk: TestEnWalk, inventory: tuple[tuple[str, str], ...]
    ) -> tuple[list[TestEnPin], list[str]]:
        """The walked pin of each inventory path, and every inventory pin that
        is not walked or has another class."""
        walked = walk.by_path()
        graded: list[TestEnPin] = []
        problems: list[str] = []
        for path, cls in inventory:
            p = walked.get(path)
            if p is None:
                problems.append(f"missing {path} class={cls} (not walked)")
            elif p.cls != cls:
                problems.append(f"class {path} inventory={cls} walked={p.cls}")
            else:
                graded.append(p)
        return graded, problems

    async def run_scenario(self) -> None:
        seed = self.random_seed()
        self.logger.info("SEED seed=%d", seed)
        self.logger.info("CFG pin_bound=%d hold=%d (no draw)", PIN_BOUND, H)
        dut: Any = cocotb.top
        dut.test_en_i.value = 0
        dut.scan_rst_ni_i.value = 1
        await self.bring_up_no_cpu(max_cycles=SENSE_BOUND)
        dut.test_en_i.value = 0
        dut.scan_rst_ni_i.value = 1

        full_cpu = self.full_cpu_build()
        required = "sep_require_full_cpu" in cocotb.plusargs
        if required and not full_cpu:
            raise AssertionError(
                "CTRL-FULL-CPU FAIL: +sep_require_full_cpu and the build has the CPU stub"
            )
        self.logger.info("CTRL-FULL-CPU: required=%d full_cpu=%d", required, full_cpu)
        inventory = GRADED_PINS
        scan_mode = dut.u_dut.u_sep.u_sep_cpu.u_el2_veer_wrapper.scan_mode if full_cpu else None

        walk = walk_test_en_pins(dut.u_dut, "u_dut")
        graded, problems = self._select_inventory(walk, inventory)
        mubi = [(path, _resolve(dut, path)) for path in GRADED_MUBI4_PINS]
        problems += [f"missing {path} class=mubi4 (not resolved)" for path, h in mubi if h is None]
        mubi = [(path, h) for path, h in mubi if h is not None]
        for path, _h in mubi:
            self.logger.info("INFO-TEST-EN-PIN LOG: %s class=mubi4 graded=1", path)
        in_inventory = {p.path for p in graded}
        others = [p for p in walk.pins if p.path not in in_inventory]
        self.logger.info(
            "INFO-TEST-EN-WALK LOG: root=%s scopes=%d pins=%d inventory=%d index_files=%d unwalkable=%d",
            walk.root,
            walk.scopes,
            len(walk.pins),
            len(inventory),
            walk.index.files,
            len(walk.unwalkable),
        )
        for p in graded:
            self.logger.info("INFO-TEST-EN-PIN LOG: %s group=%s graded=1", p.label(), p.owner)
        inv_groups = walk.group_counts(graded)
        for owner, n in inv_groups.items():
            self.logger.info("INFO-TEST-EN-INVENTORY-GROUP: group=%s pins=%d", owner, n)
        other_groups = walk.group_counts(others)
        for owner, n in other_groups.items():
            self.logger.info("INFO-TEST-EN-UNGRADED: group=%s pins=%d", owner, n)
        for p in others:
            self.logger.info("INFO-TEST-EN-UNGRADED pin: %s group=%s", p.label(), p.owner)
        for u in walk.unwalkable:
            self.logger.info("INFO-TEST-EN-UNWALKABLE: %s", u.label())
        per_class = {c: sum(1 for p in graded if p.cls == c) for c in CLASS_NAMES}
        for line in problems:
            self.logger.info("CTRL-PIN-WALK mismatch: %s", line)
        assert not problems, (
            f"CTRL-PIN-WALK FAIL: walked={len(graded)} inventory={len(inventory)} "
            f"problems={len(problems)}: "
            + "; ".join(problems[:FAIL_LINES])
            + (" ..." if len(problems) > FAIL_LINES else "")
        )
        self.logger.info(
            "CTRL-PIN-WALK: graded=%d inventory=%d missing=0 class_mismatch=0 %s mubi4=%d "
            "walked=%d not_in_inventory=%d unwalkable=%d inventory_groups=%s logged=%s",
            len(graded) + len(mubi),
            len(inventory) + len(GRADED_MUBI4_PINS),
            " ".join(f"{c}={n}" for c, n in per_class.items()),
            len(mubi),
            len(walk.pins),
            len(others),
            len(walk.unwalkable),
            ",".join(f"{k}:{v}" for k, v in inv_groups.items()) or "none",
            ",".join(f"{k}:{v}" for k, v in other_groups.items()) or "none",
        )

        await ReadOnly()
        base = pins_not_equal(graded, 0)
        mubi_base = " ".join(f"{path}={_fmt(_word(h))}" for path, h in mubi)
        sm_base = _bit(scan_mode) if scan_mode is not None else "-"
        await RisingEdge(dut.clk_i)
        self.logger.info(
            "INFO-TEST-EN-BASE LOG: test_en_i=0 graded pins not 0 before the first edge=%d "
            "mubi4[%s]",
            len(base),
            mubi_base,
        )

        open_graded_window(TEST, self.logger)
        set_test_en_pin_pass(0, self.logger)
        rise_bad, rise_first, rise_val, rise_sm, rise_mubi = await self._edge(
            graded, mubi, 1, scan_mode
        )
        fall_bad, fall_first, fall_val, fall_sm, fall_mubi = await self._edge(
            graded, mubi, 0, scan_mode
        )
        mubi_fail = [("0to1", path, v) for path, v in rise_mubi]
        mubi_fail += [("1to0", path, v) for path, v in fall_mubi]

        failing: list[tuple[TestEnPin, str]] = [(p, "0to1") for p in rise_bad]
        failing += [(p, "1to0") for p in fall_bad]
        for p, edge in failing:
            self.logger.info(
                "INFO-TEST-EN-PINS not_following: edge=%s %s value=%s",
                edge,
                p.label(),
                pin_value(p),
            )
        parents = sorted({f"{p.parent}.{p.cell}" for p, _e in failing})
        for name in parents:
            n = sum(1 for p, _e in failing if f"{p.parent}.{p.cell}" == name)
            self.logger.info("INFO-TEST-EN-PINS group: parent.cell=%s failing_edges=%d", name, n)
        fail_pins = {p.path for p, _e in failing}
        stuck = {
            v: sum(1 for x in fail_pins if rise_val[x] == v and fall_val[x] == v) for v in (0, 1)
        }
        counts = (
            f"graded={len(graded)} "
            + " ".join(f"{c}={n}" for c, n in per_class.items())
            + f" fail_pins={len(fail_pins)} stuck_0={stuck[0]} stuck_1={stuck[1]}"
            f" fail_0to1={len(rise_bad)} fail_1to0={len(fall_bad)}"
            f" follow_first_edge_0to1={rise_first} follow_first_edge_1to0={fall_first}"
            f" pin_bound={PIN_BOUND}"
            f" mubi4={len(mubi)} fail_mubi4={len(mubi_fail)}"
            f" mubi4_expect=1:0x{MUBI4[1]:x},0:0x{MUBI4[0]:x}"
        )
        if failing or mubi_fail:
            close_graded_window(self.logger)
            raise AssertionError(
                f"CHK-TEST-EN-PINS FAIL: {counts}: "
                + "; ".join(f"{e}:{p.path} ({p.cls}, {p.parent})" for p, e in failing[:FAIL_LINES])
                + (" ..." if len(failing) > FAIL_LINES else "")
                + "".join(
                    f"; {e}:{path} (mubi4) value={_fmt(v)} expect=0x{MUBI4[int(e == '0to1')]:x}"
                    for e, path, v in mubi_fail
                )
            )
        self.logger.info("CHK-TEST-EN-PINS PASS: %s", counts)

        if scan_mode is None:
            self.logger.info("INFO-TEST-EN-CORE-SCAN-MODE: absent (CPU-stub build, no VeeR core)")
        else:
            sm_line = (
                "path=u_dut.u_sep.u_sep_cpu.u_el2_veer_wrapper.scan_mode "
                f"test_en_i=0 base={sm_base} test_en_i=1 first_edge={rise_sm[0]} "
                f"at_bound={rise_sm[1]} test_en_i=0 first_edge={fall_sm[0]} "
                f"at_bound={fall_sm[1]} pin_bound={PIN_BOUND}"
            )
            if (rise_sm[1], fall_sm[1]) != ("1", "0"):
                close_graded_window(self.logger)
                raise AssertionError(f"CHK-TEST-EN-CORE-SCAN-MODE FAIL: {sm_line}")
            self.logger.info("CHK-TEST-EN-CORE-SCAN-MODE PASS: %s", sm_line)

        # Pass label: bit test_en_i, for each edge with at least one graded
        # pin and no failing pin at that edge.
        cells = 0
        for te, bad in ((0, fall_bad), (1, rise_bad)):
            if graded and not bad:
                cells |= 1 << te
        self.logger.info(
            "INFO-TEST-EN-PIN-PASS LOG: cells=%#x te0_clock_gater=%d te1_clock_gater=%d",
            cells,
            cells & 1,
            (cells >> 1) & 1,
        )
        set_test_en_pin_pass(cells, self.logger)
        await ClockCycles(dut.clk_i, 2)
        set_test_en_pin_pass(0, self.logger)
        await RisingEdge(dut.clk_i)
        close_graded_window(self.logger)
        self.result_pass(TEST, seed, 2)
