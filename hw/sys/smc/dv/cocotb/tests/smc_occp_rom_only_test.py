# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Shared driver for the rom-only OCCP tests: controller firmware drives, target ROM answers.

Testlist entries differ only in the controller image and plusargs; nothing is transferred or
jumped. TEST_FAIL in either instance's scratch 0 fails the run; TEST_PASS in either passes it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path

import cocotb
from cocotb.triggers import ClockCycles
from env.smc_virt_console import VirtConsole
from smc_dual_base_test import (
    SMC_CLK_PERIOD_NS,
    DualCsr,
    SmcDualHarness,
    dual_test,
    random_seed,
)
from smc_occp_dual_defs import (
    CPU_RESET_VECTOR_ROM,
    SCRATCH_PASS_FAIL,
    SCRATCH_POST_CODE,
    TEST_FAIL,
    TEST_PASS,
    bus_activity,
    describe_post_code,
    format_activity,
    i2c_bus_activity,
    required_plusarg,
)

POLL_CYCLES = 2000
DEFAULT_POLL_ITERS = 4000
PROGRESS_EVERY = 200
REQUIRED_EVIDENCE = ("CHK-OCCP-SANITY", "CHK-ROM-NO-ADOPTER-GPIO-CTRL")


@dataclass(frozen=True)
class OccpRomOnlyResult:
    target_scratch0: int
    controller_scratch0: int
    target_post_code: int
    # The run's AXI managers; a second agent on the same port would fight these.
    dut_csr: DualCsr
    bfm_csr: DualCsr


def _poll_interval_ns() -> float:
    return POLL_CYCLES * SMC_CLK_PERIOD_NS


def poll_iterations() -> tuple[int, str]:
    budget = cocotb.plusargs.get("rom_test_timeout")
    if budget is None:
        return DEFAULT_POLL_ITERS, f"default bound {DEFAULT_POLL_ITERS} polls"
    budget_ns = int(str(budget), 0)
    if budget_ns <= 0:
        raise AssertionError(f"+rom_test_timeout must be a positive ns value, got {budget!r}")
    interval = _poll_interval_ns()
    iters = max(1, int(-(-budget_ns // interval)))
    return iters, f"+rom_test_timeout={budget_ns} ns / {interval} ns -> {iters} polls"


def _case_name() -> str:
    named = cocotb.plusargs.get("occp_case")
    if named is not None:
        return str(named)
    image = cocotb.plusargs.get("smc_bfm_rom_image")
    if image is not None:
        return Path(str(image)).name.removesuffix(".rom.hex")
    return "smc_occp_rom_only_test"


async def await_occp_verdict(
    harness: SmcDualHarness,
    dut_csr: DualCsr,
    bfm_csr: DualCsr,
    *,
    case: str,
    consoles: tuple[VirtConsole, VirtConsole],
) -> OccpRomOnlyResult:
    """Poll both scratch 0 words until TEST_PASS or TEST_FAIL, then log the bus activity."""
    dut = harness.dut
    controller_image = required_plusarg("smc_bfm_rom_image", case)
    poll_iters, poll_source = poll_iterations()
    bfm_console, dut_console = consoles

    baseline_activity = bus_activity(dut)
    baseline_i2c = i2c_bus_activity(dut)
    cocotb.log.info(
        "both CPUs released; bus baseline [%s]",
        format_activity(baseline_activity, baseline_i2c),
    )

    target_scratch0 = 0
    ctrl_scratch0 = 0
    for iteration in range(poll_iters):
        await ClockCycles(dut.clk_smc_i, POLL_CYCLES)

        target_scratch0 = await dut_csr.read("TARGET_PASS", SCRATCH_PASS_FAIL)
        ctrl_scratch0 = await bfm_csr.read("CTRL_PASS", SCRATCH_PASS_FAIL)

        if target_scratch0 == TEST_FAIL or ctrl_scratch0 == TEST_FAIL:
            bfm_console.flush()
            dut_console.flush()
            post = await dut_csr.read("TARGET_POST_CODE_FAIL", SCRATCH_POST_CODE)
            raise AssertionError(
                f"{case} reported failure.\n"
                f"  controller image    = {controller_image}\n"
                f"  target scratch0     = {target_scratch0:#010x}\n"
                f"  controller scratch0 = {ctrl_scratch0:#010x}\n"
                f"  (TEST_FAIL is {TEST_FAIL:#010x})\n"
                f"  target POST         = {describe_post_code(post)}\n"
                f"  I3C bus [{format_activity(bus_activity(dut), i2c_bus_activity(dut))}]\n"
                f"controller firmware trace:\n{bfm_console.tail()}\n"
                f"target firmware trace:\n{dut_console.tail()}\n"
                f"CPU state:\n{harness.cpu_trace_report()}"
            )
        if target_scratch0 == TEST_PASS or ctrl_scratch0 == TEST_PASS:
            break

        if iteration and iteration % PROGRESS_EVERY == 0:
            cocotb.log.info(
                "%s in flight (poll %d/%d): target=%#010x ctrl=%#010x, bus [%s], ctrl wb_pc0=%#x",
                case,
                iteration,
                poll_iters,
                target_scratch0,
                ctrl_scratch0,
                format_activity(bus_activity(dut), i2c_bus_activity(dut)),
                int(dut.bfm_wb_pc0.value),
            )
    else:
        bfm_console.flush()
        dut_console.flush()
        post = await dut_csr.read("TARGET_POST_CODE", SCRATCH_POST_CODE)
        raise AssertionError(
            f"{case} did not complete within {poll_iters}x{POLL_CYCLES} clk_smc_i "
            f"({poll_source}).\n"
            f"  controller image    = {controller_image}\n"
            f"  target scratch0     = {target_scratch0:#010x} "
            f"(expected {TEST_PASS:#010x})\n"
            f"  controller scratch0 = {ctrl_scratch0:#010x}\n"
            f"  target POST         = {describe_post_code(post)}\n"
            f"  target rom_reads={int(dut.dut_rom_read_count.value)} "
            f"wb_pc0={int(dut.dut_wb_pc0.value):#x}\n"
            f"  controller rom_reads={int(dut.bfm_rom_read_count.value)} "
            f"wb_pc0={int(dut.bfm_wb_pc0.value):#x}\n"
            f"  I3C bus [{format_activity(bus_activity(dut), i2c_bus_activity(dut))}]\n"
            f"controller firmware trace (last lines):\n{bfm_console.tail()}\n"
            f"target firmware trace (last lines):\n{dut_console.tail()}\n"
            f"CPU state:\n{harness.cpu_trace_report()}"
        )

    bfm_console.flush()
    dut_console.flush()
    harness.dump_cpu_trace(logging.INFO)
    post = await dut_csr.read("TARGET_POST_CODE_FINAL", SCRATCH_POST_CODE)

    activity = bus_activity(dut)
    moved = [
        f"I3C{ch} (+{falls - base_falls} scl_falls, +{starts - base_starts} starts)"
        for (ch, falls, starts), (_, base_falls, base_starts) in zip(activity, baseline_activity)
        if falls > base_falls
    ]
    moved += [
        f"I2C{ch} (+{falls - base_falls} scl_falls, +{starts - base_starts} starts)"
        for (ch, falls, starts), (_, base_falls, base_starts) in zip(
            i2c_bus_activity(dut), baseline_i2c
        )
        if falls > base_falls
    ]
    if moved:
        cocotb.log.info("%s bus activity: %s", case, ", ".join(moved))
    else:
        cocotb.log.info(
            "NOTE: no I3C or I2C bus saw an SCL fall. The pass did not come from a transfer "
            "on the wire; this is informational, not a gate."
        )

    cocotb.log.info(
        "CHK-OCCP-SANITY: target scratch0=%#010x, controller scratch0=%#010x; "
        "OCCP exchange completed. Final target POST %s",
        target_scratch0,
        ctrl_scratch0,
        describe_post_code(post),
    )
    return OccpRomOnlyResult(target_scratch0, ctrl_scratch0, post, dut_csr, bfm_csr)


async def run_occp_rom_only(
    harness: SmcDualHarness,
    *,
    case: str,
    bring_up_kwargs: dict[str, object] | None = None,
    before_release: Callable[[DualCsr, DualCsr], Awaitable[None]] | None = None,
    dut_preload: tuple[tuple[int, int], ...] = (),
    bfm_preload: tuple[tuple[int, int], ...] = (),
) -> OccpRomOnlyResult:
    """Bring up, release the target then the controller, and wait for the OCCP verdict.

    ``before_release`` runs after bring-up and before either CPU fetches, so it can drive
    pins the ROM samples early and read what they latched.
    """
    dut = harness.dut

    required_plusarg("smc_rom_image", case)
    controller_image = required_plusarg("smc_bfm_rom_image", case)
    _, poll_source = poll_iterations()

    cocotb.log.info(
        "%s (RANDOM_SEED=%d): u_dut = production ROM target, u_bfm = %s controller; %s",
        case,
        random_seed(),
        controller_image,
        poll_source,
    )

    await harness.bring_up(hold_dut_boot=True, hold_bfm_boot=True, **(bring_up_kwargs or {}))

    bfm_console = VirtConsole(dut.bfm_scratch2, "ctrl-fw")
    dut_console = VirtConsole(dut.dut_scratch2, "target-fw")
    cocotb.start_soon(bfm_console.run())
    cocotb.start_soon(dut_console.run())

    dut_csr = DualCsr("s_axi", dut.dut_rst_primary_smc_clk_no)
    bfm_csr = DualCsr("bfm_axi", dut.bfm_rst_primary_smc_clk_no)

    if before_release is not None:
        await before_release(dut_csr, bfm_csr)

    await harness.release_cpu(dut_csr, "dut", CPU_RESET_VECTOR_ROM, preload=dut_preload)
    await harness.release_cpu(bfm_csr, "bfm", CPU_RESET_VECTOR_ROM, preload=bfm_preload)

    result = await await_occp_verdict(
        harness, dut_csr, bfm_csr, case=case, consoles=(bfm_console, dut_console)
    )
    assert int(dut.dut_external_gpio_ctrl_access_seen.value) == 0, (
        f"{case}: the production ROM accessed the adopter-owned external GPIO control aperture"
    )
    cocotb.log.info(
        "CHK-ROM-NO-ADOPTER-GPIO-CTRL: the production ROM made no request to the external "
        "per-pad GPIO control aperture"
    )
    return result


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_sanity_test(harness: SmcDualHarness) -> None:
    case = _case_name()
    # The target samples its lifecycle at cold reset, so it must be passed to bring_up().
    lc_named = cocotb.plusargs.get("lc_state")
    await run_occp_rom_only(
        harness,
        case=case,
        bring_up_kwargs={"dut_lc_state": None if lc_named is None else int(str(lc_named), 0)},
    )
    cocotb.log.info("%s PASS", case)
