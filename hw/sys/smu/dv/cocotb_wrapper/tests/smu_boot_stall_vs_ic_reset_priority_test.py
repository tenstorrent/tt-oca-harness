# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_boot_stall_vs_ic_reset_priority_test - stall vs IC_RESET priority.

Boot-stall (DEBUG_CONTROL) and IC_RESET are independent TDRs. After stall is
made sticky across cold (fuse gated), this corner checks:

  1. IC_RESET warm then cold while stall sticky: ovrd asserts; stall survives;
     the cold override asserts the SMC primary reset
  2. IC_RESET DEFAULT: domain ovrd clears; the primary reset releases again and
     the still-sticky stall gates fuse_reset across that reset too
  3. Test-Logic-Reset without TRST clears the stall and leaves the IC_RESET
     overrides, and fuse_reset releases; TRST then clears the overrides. The
     warm and cold overrides are armed again first, each with reset_control 1
     and with reset_hold at 0, and the arming word is read back from the TDR,
     reset_hold 0 included. Five TCK cycles with TMS high and TRST deasserted
     then walk the TAP into Test-Logic-Reset, and fuse_reset must release
     from the end of that walk. After ten more such cycles (as many as the
     TAP reset clocks with TRST asserted) the override flags must still read
     1 and the stall must read 0. Only then is TRST pulsed, and the override
     flags must read 0. The stall is clear before the TRST, so this leaf does
     not show a TRST clearing the stall. The walk step and the TRST step
     differ in TRST and also in the TCK cycles spent in Test-Logic-Reset: the
     TRST step adds its ten to those of the walk. Only the override flags
     (reset_enable) are sampled after the walk and the TRST; reset_control is
     armed at 1, its reset value, so its hold across the walk is not graded

The SMC eFuse sense runs for real on the wrapper: every gated fuse_reset is
sampled only after smc_fuse_sense_done_o has risen for the primary reset it
follows (the cold reset, then the IC_RESET-driven one), and the release is
waited for from the end of the five-cycle walk that clears the stall, with the
bench bound of the gate path, not the sense.

Must FAIL if IC_RESET clears stall, stall survives the Test-Logic-Reset walk,
an IC_RESET override armed with reset_hold 0 is cleared by that walk or survives
TRST, or wrong IC_RESET domain asserts while stall is active.
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from seq_lib.smu_axi_helpers import wait_signal_high
from seq_lib.smu_fuse_gate_helpers import (
    FUSE_GATE_RELEASE_BOUND_CYCLES,
    arm_gate_release,
    expect_gate_held_after_sense,
    expect_gate_release,
    expect_release_after_sense,
    hold_level,
    wait_level,
)
from seq_lib.smu_jtag_helpers import (
    SMU_IC_RESET_DEFAULT,
    SMU_IC_RESET_SMC_COLD_PORT,
    SMU_IC_RESET_SMC_WARM_PORT,
    make_smu_jtag_tap,
    pack_debug_control,
    pack_ic_reset_ports,
    read_smc_reset_ctrl_bit,
)
from seq_lib.smu_tb_pins import smc_primary_reset
from smu_base_test import smu_base_test


@pyuvm.test()
class smu_boot_stall_vs_ic_reset_priority_test(smu_base_test):
    """Stall sticky isolation vs IC_RESET; TLR clears stall only, TRST the overrides."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        dut = cocotb.top
        sb = self.env.scoreboard
        log = self.logger

        jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await self.cfg.reset_done.wait()
        await jtag.reset_tap()
        await ClockCycles(dut.clk_smu_i, 8)

        # Bring-up: no stall, so the sense completes and the release follows it.
        await expect_release_after_sense(
            dut, sb, log, phase="bring-up", name="fuse_reset released after bring-up sense"
        )

        # --- Make stall sticky across cold (the same window as
        #     smu_boot_stall_jtag_cold_reset_matrix_test uses) ---
        await jtag.write(
            "DEBUG_CONTROL",
            pack_debug_control(boot_stall_ovrd=1, boot_stall=1),
        )
        await ClockCycles(dut.clk_smu_i, 8)
        sb.expect_eq("stall ovrd before cold", int(dut.jtag_boot_stall_ovrd.value), 1)
        sb.expect_eq("stall val before cold", int(dut.jtag_boot_stall.value), 1)

        log.info("Cold reset with TRST held high (stall sticky + fuse gate)")
        dut.rst_cold_ni.value = 0
        await ClockCycles(dut.clk_ref_i, 64)
        dut.rst_cold_ni.value = 1
        # Arm the sense-done observation at the release itself: the flag reads 0
        # in reset, and the settle below can outlast the whole sense.
        gate_held = cocotb.start_soon(
            expect_gate_held_after_sense(
                dut,
                sb,
                log,
                phase="cold+stall",
                name="fuse_reset gated while stall sticky",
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
            "stall ovrd sticky after cold",
            int(dut.jtag_boot_stall_ovrd.value),
            1,
        )
        sb.expect_eq(
            "stall val sticky after cold",
            int(dut.jtag_boot_stall.value),
            1,
        )
        # The cold reset restarted the sense; the gate is judged only once it is done.
        await gate_held

        # --- IC_RESET warm while stall sticky ---
        warm_pat = pack_ic_reset_ports(
            reset_hold=1,
            port_enable={SMU_IC_RESET_SMC_WARM_PORT: 0},
            port_control={SMU_IC_RESET_SMC_WARM_PORT: 0},
        )
        await jtag.write("IC_RESET", warm_pat)
        await ClockCycles(dut.clk_smu_i, 16)
        sb.expect_eq(
            "warm ovrd while stall",
            read_smc_reset_ctrl_bit(dut, "warm_reset_n_ovrd"),
            1,
        )
        sb.expect_eq(
            "cold idle while warm+stall",
            read_smc_reset_ctrl_bit(dut, "cold_reset_n_ovrd"),
            0,
        )
        sb.expect_eq(
            "stall survives IC_RESET warm",
            int(dut.jtag_boot_stall_ovrd.value),
            1,
            evidence="STALL_VS_IC_RESET",
        )
        sb.expect_eq(
            "fuse still gated during warm ovrd",
            int(dut.smc_fuse_reset_n_delayed_o.value),
            0,
        )

        # --- Switch to cold ovrd while stall sticky ---
        cold_pat = pack_ic_reset_ports(
            reset_hold=1,
            port_enable={SMU_IC_RESET_SMC_COLD_PORT: 0},
            port_control={SMU_IC_RESET_SMC_COLD_PORT: 0},
        )
        await jtag.write("IC_RESET", cold_pat)
        await ClockCycles(dut.clk_smu_i, 16)
        sb.expect_eq(
            "cold ovrd while stall",
            read_smc_reset_ctrl_bit(dut, "cold_reset_n_ovrd"),
            1,
        )
        sb.expect_eq(
            "warm cleared when cold packed alone",
            read_smc_reset_ctrl_bit(dut, "warm_reset_n_ovrd"),
            0,
        )
        sb.expect_eq(
            "stall survives IC_RESET cold",
            int(dut.jtag_boot_stall_ovrd.value),
            1,
        )
        # The cold override drives the SMC primary reset; under it fuse_reset is
        # in reset, so the gate is judged again once that reset releases below.
        cold_assert_cycles = await wait_level(
            smc_primary_reset(dut),
            dut.clk_smu_i,
            expect=0,
            timeout_cycles=FUSE_GATE_RELEASE_BOUND_CYCLES,
            name="rst_primary under IC_RESET cold ovrd",
        )
        sb.expect_eq(
            "primary reset asserted by IC_RESET cold ovrd",
            int(smc_primary_reset(dut).value),
            0,
        )
        sb.expect_eq(
            "fuse_reset low under IC_RESET cold ovrd",
            int(dut.smc_fuse_reset_n_delayed_o.value),
            0,
        )

        # --- Release IC_RESET; stall + fuse gate remain ---
        await jtag.write("IC_RESET", SMU_IC_RESET_DEFAULT)
        await ClockCycles(dut.clk_smu_i, 16)
        sb.expect_eq(
            "cold cleared by DEFAULT",
            read_smc_reset_ctrl_bit(dut, "cold_reset_n_ovrd"),
            0,
        )
        await wait_signal_high(
            smc_primary_reset(dut),
            dut.clk_smu_i,
            timeout_cycles=2000,
            name="rst_primary after IC_RESET DEFAULT",
        )
        await ClockCycles(dut.clk_smu_i, 64)
        sb.expect_eq(
            "stall sticky after IC_RESET DEFAULT",
            int(dut.jtag_boot_stall_ovrd.value),
            1,
        )
        # That primary reset restarted the sense and re-latched the sticky stall.
        await expect_gate_held_after_sense(
            dut,
            sb,
            log,
            phase="IC_RESET DEFAULT",
            name="fuse still gated after IC_RESET DEFAULT",
        )

        # --- Arm both overrides again, so the TAP resets below have something to clear ---
        # hw/ip/jtag/jtag_ptap/doc/architecture.adoc, "PTAP IC_RESET fields": reset_enable
        # resets to 1 (override off), and "TRST/POR will always reset all bits"; with
        # reset_hold at 0 "TLR will not reset the reset_enable and reset_control bits": the
        # walk into Test-Logic-Reset further down must leave them, and the TRST clear them. Each
        # port's reset_control stays at 1 and, per port, only its select moves
        # (doc/programmer/src/dtp-programming.adoc, "IC_RESET Overrides"), so the override
        # drives each port at its deasserted level and the SMC primary reset must stay
        # released. No document gives the latency from the override to that reset: the hold
        # below lasts FUSE_GATE_RELEASE_BOUND_CYCLES, the bench bound the cold leg above
        # gives the same path to assert the reset, which that leg measures in this bench.
        armed_ports = (SMU_IC_RESET_SMC_WARM_PORT, SMU_IC_RESET_SMC_COLD_PORT)
        armed_pat = pack_ic_reset_ports(
            reset_hold=0,
            port_enable={port: 0 for port in armed_ports},
            port_control={port: 1 for port in armed_ports},
        )
        await jtag.write("IC_RESET", armed_pat)
        await ClockCycles(dut.clk_smu_i, 16)
        # The hold below watches, from the same point after its scan, the number of
        # clk_smu edges the cold leg above gave the override to assert the primary reset;
        # the wait of that leg fails beyond that bound, so the latency it measured is never
        # above the window. The log line after the hold carries both numbers.
        await hold_level(
            smc_primary_reset(dut),
            dut.clk_smu_i,
            expect=1,
            cycles=FUSE_GATE_RELEASE_BOUND_CYCLES,
            name=(
                "rst_primary under the warm and cold overrides armed with reset_control 1 "
                f"(bench bound {FUSE_GATE_RELEASE_BOUND_CYCLES} clk_smu, the bound of the cold "
                "override leg; not a specification value)"
            ),
        )
        log.info(
            "IC-RESET-ARMED-HOLD: rst_primary read 1 on each of %d clk_smu from 16 clk_smu "
            "after the arming scan (bench bound); the cold override leg asserted it after "
            "%d clk_smu in this run",
            FUSE_GATE_RELEASE_BOUND_CYCLES,
            cold_assert_cycles,
        )
        # Sampled in the same time step the hold ends, before any second scan: only the
        # Update-DR of the arming write has reached the TDR here.
        sb.expect_eq(
            "warm and cold overrides armed by the arming scan alone, before the read-back "
            "scan (warm_reset_n_ovrd, cold_reset_n_ovrd)",
            [
                read_smc_reset_ctrl_bit(dut, "warm_reset_n_ovrd"),
                read_smc_reset_ctrl_bit(dut, "cold_reset_n_ovrd"),
            ],
            [1, 1],
        )
        # "PTAP IC_RESET fields" gives reset_hold, reset_enable and reset_control as RW:
        # the scan below reads the word the arming write left and shifts the same word in,
        # so its Update-DR writes the bits the TDR already holds. reset_hold is bit 0: a
        # word that comes back with it at 1 fails here, before the Test-Logic-Reset walk
        # that reset_hold 1 would allow to reset the bits. The scan comes after the hold,
        # so the hold keeps its window; the primary reset is not watched during this scan,
        # and the override flags below are sampled 16 clk_smu after it (a bench settle
        # bound).
        armed_readback = int(await jtag.read("IC_RESET", shift_value=armed_pat))
        sb.expect_eq(
            "IC_RESET reads back the arming word, reset_hold 0 included, before the TAP resets",
            f"0x{armed_readback:x}",
            f"0x{armed_pat:x}",
        )
        await ClockCycles(dut.clk_smu_i, 16)
        armed_leaves = (
            "warm_reset_n_ovrd",
            "cold_reset_n_ovrd",
            "warm_reset_n_val",
            "cold_reset_n_val",
        )
        sb.expect_eq(
            "warm and cold overrides armed with reset_control 1 before the TAP resets "
            f"{armed_leaves}",
            [read_smc_reset_ctrl_bit(dut, leaf) for leaf in armed_leaves],
            [1, 1, 1, 1],
        )
        sb.expect_eq(
            "stall survives the armed overrides",
            int(dut.jtag_boot_stall_ovrd.value),
            1,
        )
        sb.expect_eq(
            "fuse still gated under the armed overrides",
            int(dut.smc_fuse_reset_n_delayed_o.value),
            0,
        )

        # --- Test-Logic-Reset without TRST: clears the stall, leaves IC_RESET ---
        # hw/ip/jtag/jtag_ptap/doc/architecture.adoc, "PTAP reset hierarchy": Test-Logic-Reset
        # "resets instruction and data registers", and DEBUG_CONTROL (boot_stall_ovrd and
        # boot_stall, reset 0) has no hold bit. "PTAP IC_RESET fields", reset_hold: "When 0,
        # TLR will not reset the reset_enable and reset_control bits". Five TCK cycles with
        # TMS high reach Test-Logic-Reset from any TAP state; TRST stays deasserted, so a
        # clear seen after this walk is the doing of the TAP state alone. The stall gate
        # opens from here: the gate is armed before the walk and its release is waited for
        # straight after it, before the TRST, so the release follows the stall clear by
        # the walk.
        armed_ns = arm_gate_release(dut, sb, name="fuse_reset high after the Test-Logic-Reset walk")
        for _ in range(5):
            await jtag.step(1)
        await expect_gate_release(
            dut,
            sb,
            log,
            armed_ns=armed_ns,
            phase="TLR clear",
            name="fuse_reset high after the Test-Logic-Reset walk",
        )
        # Ten more TCK cycles with TMS high, all inside Test-Logic-Reset and as many as the
        # TAP reset below clocks with TRST asserted. The two steps differ in TRST and in the
        # TCK cycles spent in Test-Logic-Reset: the TRST step adds its ten to these.
        for _ in range(10):
            await jtag.step(1)
        # A bench settle bound: no document gives the latency from the TAP state to the
        # stall and override outputs.
        await ClockCycles(dut.clk_smu_i, 16)
        sb.expect_eq(
            "warm and cold overrides, armed with reset_hold 0, still set after "
            "Test-Logic-Reset without TRST (warm_reset_n_ovrd, cold_reset_n_ovrd)",
            [
                read_smc_reset_ctrl_bit(dut, "warm_reset_n_ovrd"),
                read_smc_reset_ctrl_bit(dut, "cold_reset_n_ovrd"),
            ],
            [1, 1],
            evidence="IC_RESET_TLR_HOLD",
        )
        sb.expect_eq(
            "stall ovrd cleared by Test-Logic-Reset without TRST",
            int(dut.jtag_boot_stall_ovrd.value),
            0,
        )
        sb.expect_eq(
            "stall val cleared by Test-Logic-Reset without TRST",
            int(dut.jtag_boot_stall.value),
            0,
        )

        # --- TRST clears IC_RESET ---
        await jtag.reset_tap()
        await ClockCycles(dut.clk_smu_i, 16)
        sb.expect_eq(
            "stall ovrd still 0 after TRST",
            int(dut.jtag_boot_stall_ovrd.value),
            0,
        )
        sb.expect_eq(
            "stall val still 0 after TRST",
            int(dut.jtag_boot_stall.value),
            0,
        )
        # Sampled 16 clk_smu after the TRST pulse ends: a bench settle bound, no document
        # gives the latency from TRST to the override outputs. The same two flags read 1
        # after the Test-Logic-Reset walk above, so their 0 here follows the TRST.
        sb.expect_eq(
            "warm and cold overrides, armed with reset_hold 0, cleared by TRST "
            "(warm_reset_n_ovrd, cold_reset_n_ovrd)",
            [
                read_smc_reset_ctrl_bit(dut, "warm_reset_n_ovrd"),
                read_smc_reset_ctrl_bit(dut, "cold_reset_n_ovrd"),
            ],
            [0, 0],
            evidence="IC_RESET_TRST_CLEAR",
        )

        log.info("smu_boot_stall_vs_ic_reset_priority_test: stall|IC_RESET isolation+TRST OK")
