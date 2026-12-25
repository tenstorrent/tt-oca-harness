# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG override forces stall low while pad 57 is held (clears sticky).

Before the release, the override takes over the pad-57 stall twice. The override select and value
reach the SMC clock over paths of different delay, so an SMC clock edge can fall between their
changes. The first takeover sets ovrd and val=1 as one Update-DR does: ovrd half a cycle before a
rising edge and val just after it, the order in which that edge sees the override select val=0.
A Test-Logic-Reset or TRST then clears ovrd and val together: val half a cycle before a rising edge
and ovrd just after it, the order in which that edge sees the override select a released stall.
The second takeover sets val=1 and, 16 cycles later, ovrd. Boot stall must hold through each step.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer

from .smc_addr_map import smc_addr
from .smc_csr_seq_utils import SmcCsrSeq

# prim_sync3 (3) -> two-sample release (1) -> sticky flop (1). Fail-closed stay window.
_LOCKOUT_CYCLES = 16
SCRATCH_COLD_WARM_0 = smc_addr("SMC_TOP_SMC_MISC_WRAP_SCRATCH_COLD_WARM_BASE_ADDR")


class smc_jtag_boot_stall_sanity_test_seq(SmcCsrSeq):
    """JTAG override releases sticky stall while pad 57 stays held."""

    def __init__(self, name: str = "smc_jtag_boot_stall_sanity_test_seq") -> None:
        super().__init__(name)
        self.held_ok = False
        self.takeover_ovrd_first_ok = False
        self.takeover_ok = False
        self.tap_reset_ok = False
        self.override_ok = False
        self.lockout_ok = False

    @staticmethod
    def _stall(dut) -> int:
        assert dut.tb_boot_stall_combined_o.value.is_resolvable, (
            "tb_boot_stall_combined_o unresolvable"
        )
        return int(dut.tb_boot_stall_combined_o.value)

    async def _wait_stall(self, dut, expect: int, label: str) -> None:
        clk = dut.clk_smc_i
        for _ in range(2000):
            if dut.tb_boot_stall_combined_o.value.is_resolvable:
                if int(dut.tb_boot_stall_combined_o.value) == expect:
                    return
            await RisingEdge(clk)
        raise AssertionError(
            f"{label}: tb_boot_stall_combined_o!={expect} last={dut.tb_boot_stall_combined_o.value}"
        )

    async def _stay(self, dut, expect: int, label: str) -> None:
        clk = dut.clk_smc_i
        for cycle in range(_LOCKOUT_CYCLES):
            await RisingEdge(clk)
            if int(dut.tb_hold_cpu_boot.value) != 1:
                raise AssertionError(f"{label}: pad hold dropped at cycle {cycle}")
            if not dut.tb_gpio_pad57.value.is_resolvable:
                raise AssertionError(f"{label}: tb_gpio_pad57 unresolvable at {cycle}")
            if int(dut.tb_gpio_pad57.value) != 1:
                raise AssertionError(
                    f"{label}: pad57={int(dut.tb_gpio_pad57.value)} at {cycle}; hold not on pad"
                )
            if not dut.tb_boot_stall_combined_o.value.is_resolvable:
                raise AssertionError(f"{label}: combined unresolvable at {cycle}")
            if int(dut.tb_boot_stall_combined_o.value) != expect:
                raise AssertionError(
                    f"{label}: combined={int(dut.tb_boot_stall_combined_o.value)} want={expect} "
                    f"at cycle {cycle} while pad57 still held"
                )

    async def body(self) -> None:
        dut = cocotb.top
        # Stall holds fuse_reset_n; do not wait for the warm domain.

        assert int(dut.tb_hold_cpu_boot.value) == 1, (
            "+smc_hold_cpu_boot required so pad 57 is 1 when JTAG override fires"
        )
        await self._wait_stall(dut, 1, "HOLD")
        self.held_ok = True
        cocotb.log.info("CHK-JTAG-BOOT-STALL-HOLD: combined=1 before JTAG override")

        clk = dut.clk_smc_i
        # Assumes no +cdc_instrumentation_enabled=1: it can delay any synchronizer bit by a clock.
        await FallingEdge(clk)
        dut.tb_boot_stall_jtag_ovrd_i.value = 1
        await RisingEdge(clk)
        await Timer(1, unit="ps")
        dut.tb_boot_stall_jtag_val_i.value = 1
        await self._stay(dut, 1, "TAKEOVER_OVRD_FIRST")
        self.takeover_ovrd_first_ok = True
        cocotb.log.info(
            "CHK-JTAG-BOOT-STALL-TAKEOVER-OVRD-FIRST: combined stayed 1 for %d cycles after ovrd "
            "and val=1 set on either side of one clk_smc_i rising edge with pad57 held",
            _LOCKOUT_CYCLES,
        )

        # Assumes no +cdc_instrumentation_enabled=1: it can delay any synchronizer bit by a clock.
        await FallingEdge(clk)
        dut.tb_boot_stall_jtag_val_i.value = 0
        await RisingEdge(clk)
        await Timer(1, unit="ps")
        dut.tb_boot_stall_jtag_ovrd_i.value = 0
        await self._stay(dut, 1, "TAP_RESET")
        self.tap_reset_ok = True
        cocotb.log.info(
            "CHK-JTAG-BOOT-STALL-TAP-RESET: combined stayed 1 for %d cycles after val and ovrd "
            "cleared on either side of one clk_smc_i rising edge with pad57 held",
            _LOCKOUT_CYCLES,
        )

        dut.tb_boot_stall_jtag_val_i.value = 1
        await ClockCycles(clk, _LOCKOUT_CYCLES)
        dut.tb_boot_stall_jtag_ovrd_i.value = 1
        await self._stay(dut, 1, "TAKEOVER")
        self.takeover_ok = True
        cocotb.log.info(
            "CHK-JTAG-BOOT-STALL-TAKEOVER: combined stayed 1 for %d cycles after val=1 then "
            "ovrd=1 with pad57 held",
            _LOCKOUT_CYCLES,
        )

        dut.tb_boot_stall_jtag_val_i.value = 0
        dut.tb_boot_stall_jtag_ovrd_i.value = 1
        await self._wait_stall(dut, 0, "JTAG_OVRD")
        assert int(dut.tb_hold_cpu_boot.value) == 1, "pad hold dropped; JTAG path not proven"
        self.override_ok = True
        cocotb.log.info(
            "CHK-JTAG-BOOT-STALL-OVRD: combined=0 with ovrd=1 val=0 while pad57 still held"
        )

        dut.tb_boot_stall_jtag_ovrd_i.value = 0
        await self._stay(dut, 0, "LOCK")
        self.lockout_ok = True
        cocotb.log.info("CHK-JTAG-BOOT-STALL-LOCK: combined stayed 0 after ovrd drop")
        await self.wait_fuse_sense_done()
        got = await self.csr_read("SCRATCH_COLD_WARM_0", SCRATCH_COLD_WARM_0, expected=0)
        cocotb.log.info(
            "CHK-JTAG-BOOT-STALL-WARM: SCRATCH_COLD_WARM_0=0x%x after JTAG release", got
        )
        cocotb.log.info(
            "CHK-JTAG-BOOT-STALL-BASIC: hold=%s takeover_ovrd_first=%s tap_reset=%s takeover=%s "
            "ovrd=%s lock=%s",
            self.held_ok,
            self.takeover_ovrd_first_ok,
            self.tap_reset_ok,
            self.takeover_ok,
            self.override_ok,
            self.lockout_ok,
        )
