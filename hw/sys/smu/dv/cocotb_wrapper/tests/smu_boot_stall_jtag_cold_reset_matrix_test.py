# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_boot_stall_jtag_cold_reset_matrix_test - boot-stall sticky matrix.

Deepens smu_dft_dtp_boot_stall_test with an explicit TRST-clear contrast:

  1. Stall asserted across cold reset (TRST held high) stays sticky; fuse gated
  2. TRST pulse (reset_tap) clears DEBUG_CONTROL / boot-stall exports
  3. fuse_reset releases after TRST clear
  4. Sticky: re-assert stall without primary reset does not re-gate fuse_reset
  5. Source priority with the GPIO pad driving as well: the SMC combines the
     two sources as ovrd ? jtag_val : pad, so an override reading 0 releases
     the gate while the pad is still driving 1
  6. TAP reset with both sources requesting a stall, once by Test-Logic-Reset
     with TRST deasserted and once by TRST with TMS low, each after its own cold
     reset: both DEBUG_CONTROL bits clear and the gate stays shut on every
     clk_smu, because "A stall that the strap and `boot_stall` both request
     continues through each of these changes"
     (doc/programmer/src/dtp-programming.adoc, Boot-Stall Override). The pad
     then goes to 0 and the gate opens, so the pad held it

The SMC eFuse sense runs for real on the wrapper: every fuse_reset compare is
anchored on smc_fuse_sense_done_o for the primary reset it follows, and the
release after the clear is bounded by the gate path, not the sense.

Each release (bring-up, TRST clear, override low over the pad, pad low after each TAP
reset) is also followed to the SMC's first ROM read request: a passive per-clk_smu
sampler requires a first read request at word address 0x0000 (byte 0xC0040000, the
cold-reset vector at the base of the ROM) within a declared liveness bound. The ROM reads
seen while the fuse reset is held are logged as an observation and not graded: the window
counted here is not held by the fuse reset alone, and its fuse-only part is shorter than
the first-fetch latency.

Must FAIL if sticky broken, if TRST fails to clear DEBUG_CONTROL, if the
GPIO pad holds the gate shut against an override that reads 0, or if a TAP
reset opens the gate while the pad still requests the stall.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from seq_lib.smu_axi_helpers import wait_signal_high
from seq_lib.smu_compose_helpers import hier
from seq_lib.smu_fuse_gate_helpers import (
    FUSE_GATE_HOLD_CYCLES,
    RomFetchSampler,
    arm_gate_release,
    assert_hold_window_covers,
    expect_gate_held_after_sense,
    expect_gate_release,
    expect_no_regate,
    expect_release_after_sense,
    hold_level,
)
from seq_lib.smu_jtag_helpers import make_smu_jtag_tap, pack_debug_control
from seq_lib.smu_tb_pins import smc_primary_reset, smu_scope
from smu_base_test import smu_base_test

# The cold-reset vector is the first word of the ROM (hw/sys/smc/doc/cpu.adoc:145,
# hw/sys/smc/doc/rom.adoc:9-10).
FIRST_WORD_ADDR = 0x0000

# The pad-57 strap as the SMC receives it from its pad ring.
STRAP_PATH = "u_smc.u_smc_peripherals.boot_stall_from_bp"
# TCK cycles of each TAP reset: five with TMS high reach Test-Logic-Reset from any state.
TAP_RESET_TCKS = 5

EXPECTED_FENCE = [
    "S2 bring-up release",
    "CHK-FIRST-FETCH-AFTER-RELEASE bring-up",
    "S3 cold+stall hold",
    "S4 TRST-clear release",
    "CHK-FIRST-FETCH-AFTER-RELEASE trst-clear",
    "S5 sticky re-assert",
    "S6 pad-only hold",
    "S6 both-sources hold",
    "S7 override-low release",
    "CHK-FIRST-FETCH-AFTER-RELEASE ovrd-low-over-pad",
    "S8 tlr-under-pad hold",
    "S8 tlr-under-pad kept",
    "S8 tlr-under-pad pad release",
    "CHK-FIRST-FETCH-AFTER-RELEASE tlr-under-pad",
    "S9 trst-under-pad hold",
    "S9 trst-under-pad kept",
    "S9 trst-under-pad pad release",
    "CHK-FIRST-FETCH-AFTER-RELEASE trst-under-pad",
]


@pyuvm.test()
class smu_boot_stall_jtag_cold_reset_matrix_test(smu_base_test):
    """Boot-stall cold-reset sticky + TRST clear matrix."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        dut = cocotb.top
        sb = self.env.scoreboard
        log = self.logger

        sampler = RomFetchSampler(dut, log)
        jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await self.cfg.reset_done.wait()
        sampler.begin_leg("bring-up", record_count_at_arm=True)
        await jtag.reset_tap()
        await ClockCycles(dut.clk_smu_i, 8)

        # Bring-up: no stall, so the sense completes and the release follows it.
        await expect_release_after_sense(
            dut, sb, log, phase="bring-up", name="fuse_reset released after bring-up sense"
        )
        sampler.mark("S2 bring-up release")
        sampler.check_held(log, "bring-up")
        await sampler.check_first_fetch(sb, log, "bring-up", expect_word_addr=FIRST_WORD_ADDR)

        # --- Assert stall; cold reset with TRST high (DEBUG sticky) ---
        await jtag.write(
            "DEBUG_CONTROL",
            pack_debug_control(boot_stall_ovrd=1, boot_stall=1),
        )
        await ClockCycles(dut.clk_smu_i, 8)
        sb.expect_eq("stall ovrd before cold", int(dut.jtag_boot_stall_ovrd.value), 1)
        sb.expect_eq("stall val before cold", int(dut.jtag_boot_stall.value), 1)

        log.info("Cold reset with TRST held high (stall sticky)")
        dut.rst_cold_ni.value = 0
        await ClockCycles(dut.clk_ref_i, 64)
        dut.rst_cold_ni.value = 1
        sampler.begin_leg("trst-clear")
        # Arm the sense-done observation at the release itself: the flag reads 0
        # in reset, and the settle below can outlast the whole sense.
        gate_held = cocotb.start_soon(
            expect_gate_held_after_sense(
                dut,
                sb,
                log,
                phase="cold+stall",
                name="fuse_reset gated while stall sticky",
                evidence="STALL_COLD_STICKY",
            )
        )
        await ClockCycles(dut.clk_ref_i, self.cfg.post_reset_settle_cycles)
        await wait_signal_high(
            smc_primary_reset(dut),
            dut.clk_smu_i,
            timeout_cycles=2000,
            name="rst_primary after cold+stall",
        )
        await ClockCycles(dut.clk_smu_i, 64)

        sb.expect_eq(
            "stall ovrd survives cold (TRST high)",
            int(dut.jtag_boot_stall_ovrd.value),
            1,
        )
        sb.expect_eq(
            "stall val survives cold (TRST high)",
            int(dut.jtag_boot_stall.value),
            1,
        )
        # The cold reset restarted the sense; the gate is judged only once it is done.
        await gate_held
        sampler.mark("S3 cold+stall hold")

        # --- TRST pulse clears DEBUG_CONTROL ---
        armed_ns = arm_gate_release(dut, sb, name="fuse_reset high after TRST clear")
        await jtag.reset_tap()
        await ClockCycles(dut.clk_smu_i, 16)
        sb.expect_eq(
            "stall ovrd cleared by TRST",
            int(dut.jtag_boot_stall_ovrd.value),
            0,
        )
        sb.expect_eq(
            "stall val cleared by TRST",
            int(dut.jtag_boot_stall.value),
            0,
        )
        await expect_gate_release(
            dut,
            sb,
            log,
            armed_ns=armed_ns,
            phase="TRST clear",
            name="fuse_reset high after TRST clear",
            evidence="STALL_TRST_CLEAR",
        )
        sampler.check_clear_to_release(log, "trst-clear")
        sampler.mark("S4 TRST-clear release")
        sampler.check_held(log, "trst-clear")
        await sampler.check_first_fetch(sb, log, "trst-clear", expect_word_addr=FIRST_WORD_ADDR)

        # --- Sticky re-assert: must NOT re-gate fuse_reset ---
        await jtag.write(
            "DEBUG_CONTROL",
            pack_debug_control(boot_stall_ovrd=1, boot_stall=1),
        )
        await ClockCycles(dut.clk_smu_i, 8)
        sb.expect_eq("re-assert ovrd", int(dut.jtag_boot_stall_ovrd.value), 1)
        sb.expect_eq("re-assert val", int(dut.jtag_boot_stall.value), 1)
        await expect_no_regate(
            dut,
            sb,
            log,
            phase="sticky re-assert",
            name="fuse_reset stays high on sticky re-assert",
            evidence="STALL_REASSERT_STICKY",
        )
        sampler.mark("S5 sticky re-assert")

        await jtag.write("DEBUG_CONTROL", 0)
        await ClockCycles(dut.clk_smu_i, 8)

        # --- GPIO pad alone gates, then both sources, then override-low wins ---
        # The pad-only leg is the positive control for the two that follow: it
        # proves the pad really reaches boot_stall_from_bp on this run, so a
        # later release cannot be credited to a pad that was never driving.
        dut.gpio_boot_stall_drive_i.value = 1
        await ClockCycles(dut.clk_smu_i, 8)

        log.info("Cold reset with the GPIO pad driving and the JTAG override idle")
        dut.rst_cold_ni.value = 0
        await ClockCycles(dut.clk_ref_i, 64)
        dut.rst_cold_ni.value = 1
        sampler.begin_leg("ovrd-low-over-pad")
        # Armed at the release, as the cold+stall leg is: with the pad the only
        # stall source the sense completes within a hundred clk_smu of the
        # release, inside the settle below.
        pad_gate_held = cocotb.start_soon(
            expect_gate_held_after_sense(
                dut,
                sb,
                log,
                phase="cold+GPIO pad only",
                name="fuse_reset gated by the GPIO pad with the override idle",
                evidence="STALL_PAD_ONLY",
            )
        )
        await ClockCycles(dut.clk_ref_i, self.cfg.post_reset_settle_cycles)
        await wait_signal_high(
            smc_primary_reset(dut),
            dut.clk_smu_i,
            timeout_cycles=2000,
            name="rst_primary after cold+GPIO stall",
        )
        await ClockCycles(dut.clk_smu_i, 64)
        sb.expect_eq("pad-only leg: jtag ovrd idle", int(dut.jtag_boot_stall_ovrd.value), 0)
        await pad_gate_held
        sampler.mark("S6 pad-only hold")

        # Both sources asserted: the override selects its own 1, which agrees
        # with the pad, so the gate stays shut.
        await jtag.write(
            "DEBUG_CONTROL",
            pack_debug_control(boot_stall_ovrd=1, boot_stall=1),
        )
        await ClockCycles(dut.clk_ref_i, 16)
        sb.expect_eq("both sources: jtag ovrd", int(dut.jtag_boot_stall_ovrd.value), 1)
        sb.expect_eq("both sources: jtag val", int(dut.jtag_boot_stall.value), 1)
        await hold_level(
            dut.smc_fuse_reset_n_delayed_o,
            dut.clk_smu_i,
            expect=0,
            cycles=FUSE_GATE_HOLD_CYCLES,
            name="smc_fuse_reset_n_delayed_o (both sources)",
        )
        sb.expect_eq(
            "fuse_reset gated with both stall sources asserted",
            int(dut.smc_fuse_reset_n_delayed_o.value),
            0,
            evidence="STALL_BOTH_SOURCES",
        )
        sampler.mark("S6 both-sources hold")

        # Override forced low while the pad still drives 1: the mux takes the
        # JTAG value, so the gate must open.
        armed_ns = arm_gate_release(dut, sb, name="fuse_reset released by override-low over pad")
        await jtag.write(
            "DEBUG_CONTROL",
            pack_debug_control(boot_stall_ovrd=1, boot_stall=0),
        )
        await ClockCycles(dut.clk_smu_i, 8)
        sb.expect_eq("override low: ovrd still set", int(dut.jtag_boot_stall_ovrd.value), 1)
        sb.expect_eq("override low: val reads 0", int(dut.jtag_boot_stall.value), 0)
        await expect_gate_release(
            dut,
            sb,
            log,
            armed_ns=armed_ns,
            phase="override low over pad",
            name="fuse_reset released by override-low over pad",
            evidence="STALL_OVRD_MASKS_PAD",
        )
        sampler.check_clear_to_release(log, "ovrd-low-over-pad")
        sampler.mark("S7 override-low release")
        sampler.check_held(log, "ovrd-low-over-pad")
        await sampler.check_first_fetch(
            sb, log, "ovrd-low-over-pad", expect_word_addr=FIRST_WORD_ADDR
        )

        # --- TAP reset while the pad and DEBUG_CONTROL both request a stall ---
        async def test_logic_reset() -> None:
            for _ in range(TAP_RESET_TCKS):
                await jtag.step(1)

        async def trst_with_tms_low() -> None:
            await jtag.assert_trst(tck_cycles=TAP_RESET_TCKS, tms=0)
            await jtag.release_trst(tck_cycles=2, tms=0)

        await self._tap_reset_leg(
            sampler, jtag, "S8", "tlr-under-pad", test_logic_reset, "STALL_TLR_KEPT"
        )
        await self._tap_reset_leg(
            sampler, jtag, "S9", "trst-under-pad", trst_with_tms_low, "STALL_TRST_KEPT"
        )
        sampler.check_fence(sb, log, EXPECTED_FENCE)

        dut.gpio_boot_stall_drive_i.value = 0
        await jtag.write("DEBUG_CONTROL", 0)
        await ClockCycles(dut.clk_smu_i, 8)
        log.info(
            "smu_boot_stall_jtag_cold_reset_matrix_test: sticky+TRST+source-priority+TAP-reset OK"
        )

    async def _tap_reset_leg(
        self,
        sampler: RomFetchSampler,
        jtag,
        step: str,
        leg: str,
        tap_reset: Callable[[], Awaitable[None]],
        evidence: str,
    ) -> None:
        """Both sources stall across a cold reset; ``tap_reset`` must not open the gate."""
        dut = cocotb.top
        sb = self.env.scoreboard
        log = self.logger
        strap = hier(smu_scope(dut), STRAP_PATH)

        dut.gpio_boot_stall_drive_i.value = 1
        await jtag.write("DEBUG_CONTROL", pack_debug_control(boot_stall_ovrd=1, boot_stall=1))
        await ClockCycles(dut.clk_smu_i, 8)
        log.info("Cold reset with the GPIO pad and the JTAG override driving (%s)", leg)
        dut.rst_cold_ni.value = 0
        await ClockCycles(dut.clk_ref_i, 64)
        dut.rst_cold_ni.value = 1
        sampler.begin_leg(leg)
        gate_held = cocotb.start_soon(
            expect_gate_held_after_sense(
                dut, sb, log, phase=leg, name=f"fuse_reset gated by both sources ({leg})"
            )
        )
        await ClockCycles(dut.clk_ref_i, self.cfg.post_reset_settle_cycles)
        await wait_signal_high(
            smc_primary_reset(dut),
            dut.clk_smu_i,
            timeout_cycles=2000,
            name=f"rst_primary after cold+both sources ({leg})",
        )
        await gate_held
        sampler.mark(f"{step} {leg} hold")
        sb.expect_eq(
            f"both stall requests at the SMC before the TAP reset ({leg}): "
            "(boot_stall_ovrd, boot_stall, pad-57 strap)",
            (int(dut.jtag_boot_stall_ovrd.value), int(dut.jtag_boot_stall.value), int(strap.value)),
            (1, 1, 1),
        )

        await tap_reset()
        # The window starts at the clear edge inside the TAP reset, so this wait covers it.
        await ClockCycles(dut.clk_smu_i, FUSE_GATE_HOLD_CYCLES + 1)
        sb.expect_eq(
            f"DEBUG_CONTROL stall bits cleared by the TAP reset ({leg}): "
            "(boot_stall_ovrd, boot_stall)",
            (int(dut.jtag_boot_stall_ovrd.value), int(dut.jtag_boot_stall.value)),
            (0, 0),
        )
        held = sampler.check_held_through_clear(leg)
        sb.expect_eq(
            f"fuse_reset stays gated through the TAP reset ({leg})",
            int(dut.smc_fuse_reset_n_delayed_o.value),
            0,
            evidence=evidence,
        )
        log.info(
            "CHK-STALL-TAP-RESET: leg=%s gate=0 on every clk_smu edge since the cold reset, "
            "%d of them after the clear edge (min %d) strap=%d PASS",
            leg,
            held,
            FUSE_GATE_HOLD_CYCLES,
            int(strap.value),
        )
        sampler.mark(f"{step} {leg} kept")

        # The pad is the only request left: its release opens the gate.
        armed_ns = arm_gate_release(dut, sb, name=f"fuse_reset high after the pad release ({leg})")
        pad_low_at = sampler.cycle
        dut.gpio_boot_stall_drive_i.value = 0
        await expect_gate_release(
            dut,
            sb,
            log,
            armed_ns=armed_ns,
            phase=f"pad release {leg}",
            name=f"fuse_reset high after the pad release ({leg})",
        )
        assert_hold_window_covers(
            sampler.legs[leg].release_at - pad_low_at, label=f"{leg} pad release", log=log
        )
        sampler.mark(f"{step} {leg} pad release")
        sampler.check_held(log, leg)
        await sampler.check_first_fetch(sb, log, leg, expect_word_addr=FIRST_WORD_ADDR)
