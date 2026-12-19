# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SEP accesses to the SMC CPU_CTRL registers and SMC SRAM while SMC hart 0 is in reset.

SEP BL1 holds SMC hart 0 in reset, and later pulses it, while it reads RESET_CTRL and the
reset-pulse count and reads and writes SMC SRAM through the SEP's view of the SMC. The
image hw/sys/sep/dv/fw/tests/sep_smu_cpu_ctrl_core_reset_access makes those accesses in
both states. It posts each step to cold_scratch[1] before the access, the value read to
cold_scratch[2], and the step of a wrong value to cold_scratch[3], then ends on the mailbox
verdict.

Every access must complete: each step must give way to the next within a bounded number of
cycles. A stall is reported with the step it stopped in. Hart 0 must see exactly one reset
pulse, started while the image is in its pulsed steps: holding and releasing it start none.
"""

from __future__ import annotations

import os

import cocotb
from cocotb.triggers import ClockCycles, First, RisingEdge

# The image's steps, in the order it posts them (sep_smu_cpu_ctrl_core_reset_access.c).
STEPS = {
    0x01: "FILTER_OPEN",
    0x02: "HOLD",
    0x03: "HELD_RESET_CTRL",
    0x04: "HELD_PULSE_COUNT",
    0x05: "HELD_SRAM_READ",
    0x06: "HELD_SRAM_WRITE",
    0x07: "RELEASE",
    0x08: "PULSE",
    0x09: "PULSED_RESET_CTRL",
    0x0A: "PULSED_PULSE_COUNT",
    0x0B: "PULSED_SRAM_READ",
    0x0C: "PULSED_SRAM_WRITE",
    0x0D: "PULSE_DONE",
    0xFF: "DONE",
}
STEP_DONE = 0xFF
#: From the pulse write to the poll for its completion. The write to SMC CPU_CTRL is posted, so
#: the strobe can land after the image has posted a later step.
PULSE_STEPS = range(0x08, 0x0E)


class SmuCpuCtrlCoreResetAccessSeq:
    """Require every step of the image to complete within the per-step bound."""

    EVIDENCE = ("SMU_CPU_CTRL_CORE_RESET_ACCESS_OK",)
    #: Cycles from reset release to the image's first step: the boot-ROM trampoline and crt0.
    BOOT_CYCLES = 300_000
    #: Cycles one step may take. An SMC access through the SMU crossbar takes hundreds.
    STEP_CYCLES_DEFAULT = 20_000

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.step_cycles = int(
            os.environ.get("SMU_CORE_RESET_ACCESS_STEP_CYCLES", str(self.STEP_CYCLES_DEFAULT)), 0
        )
        test.declare_evidence(*self.EVIDENCE)

    def _rd(self, handle, name):
        return self.test.read_int(handle, name, allow_xz=True)

    def _step_name(self, step: int) -> str:
        return STEPS.get(step, f"0x{step:x}")

    async def run(self) -> None:
        dut = self.dut
        seen: list[int] = []
        pulse_steps: list[int] = []

        async def record_pulses() -> None:
            while True:
                await RisingEdge(dut.smc_core0_pulse_start_o)
                pulse_steps.append(self._rd(dut.sep_cold_scratch_1_o, "cold_scratch[1]"))

        cocotb.start_soon(record_pulses())
        step = self._rd(dut.sep_cold_scratch_1_o, "cold_scratch[1]")
        bound = self.BOOT_CYCLES
        while step != STEP_DONE:
            timeout = ClockCycles(dut.clk_smu_i, bound)
            if await First(dut.sep_cold_scratch_1_o.value_change, timeout) is timeout:
                last = self._rd(dut.sep_cold_scratch_2_o, "cold_scratch[2]")
                where = self._step_name(step) if seen else "before the first step"
                raise AssertionError(
                    f"SEP access stalled {bound} cycles in step {where}; last value read "
                    f"0x{last:08x}; steps so far: {[self._step_name(s) for s in seen]}"
                )
            step = self._rd(dut.sep_cold_scratch_1_o, "cold_scratch[1]")
            seen.append(step)
            bound = self.step_cycles
            self.log.info("core-reset access step %s", self._step_name(step))

        timeout = ClockCycles(dut.clk_smu_i, self.step_cycles)
        if not self._rd(dut.fw_done_o, "fw_done_o"):
            if await First(dut.fw_done_o.value_change, timeout) is timeout:
                raise AssertionError("the image reached DONE but wrote no mailbox verdict")
        if not self._rd(dut.fw_pass_o, "fw_pass_o"):
            failed = self._rd(dut.sep_cold_scratch_3_o, "cold_scratch[3]")
            raise AssertionError(
                f"the image read a wrong value in step {self._step_name(failed)}; "
                f"value 0x{self._rd(dut.sep_cold_scratch_2_o, 'cold_scratch[2]'):08x}"
            )
        missing = [name for s, name in STEPS.items() if s not in seen]
        assert not missing, f"steps never posted: {missing}"
        assert len(pulse_steps) == 1 and pulse_steps[0] in PULSE_STEPS, (
            "expected one hart 0 reset pulse, in the pulsed steps; pulses started in steps "
            f"{[self._step_name(s) for s in pulse_steps]}"
        )
        self.log.info(
            "CHK-CORE-RESET-ACCESS: PASS (every access completed in both states; one hart 0 "
            "reset pulse, in step %s)",
            self._step_name(pulse_steps[0]),
        )
        for token in self.EVIDENCE:
            self.log.info("EVIDENCE: %s", token)
