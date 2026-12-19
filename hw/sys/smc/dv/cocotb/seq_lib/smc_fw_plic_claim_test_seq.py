# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Firmware programs the cluster PLIC, then claims a real external interrupt.

`fw/tests/plic_sanity/plic_sanity.c` clears every context's enable words,
writes eight threshold values that the driver's init then overwrites with 0 for
the hart's context (no check reads a threshold back), registers a handler for
one source, zeroes the claim-count word CPU_CTRL SCRATCH_8, enables the source,
publishes an arm word, and parks in `wfi`. Its handler counts the claim and
writes the count to SCRATCH_8; main posts the verdict.

What ties the first two claims to source 1 is the registration, not the ID
compare inside the handler. `riscv_plic0.c` dispatches `metal_exint_table[idx]`
where `idx` is the value the PLIC's claim register returned, and until the
second delivery of source 1 `plic_sanity.c` has a handler registered at that
index only; the table entry of every other source is NULL, so the driver
calls no handler for it, completes the claim and counts nothing. In those two
claims the handler's own ID compare is unreachable for that reason and is not
relied on here. The image then
registers sources 2-17 and 280, and in the later legs that compare is reached
and fails the image on an unexpected ID.

The CPU is the only master that can program this PLIC: the aperture at
0xC400_0000 answers SEP_IN AXI reads but takes no writes from it, so the
enable/threshold/priority path is driven by firmware. The path proven is
pin -> synchroniser -> gateway -> enable and priority against threshold ->
MEIP -> trap -> claim -> the ID the CPU reads back -> complete;
`smc_ext_interrupts_pin_test` watches `ext_interrupts_i[0]` through the
synchroniser only, and `smc_hang_detector_plic_route_test` checks a route with
testbench probes and reads no PLIC register.

The stimulus is `ext_interrupts_i[0]`, driven on the same `tb_ext_interrupt_0_i`
that `smc_ext_interrupts_pin_test` drives. No forced internal state: the pin is
a DUT input, and everything between it and the verdict is the DUT
([NO-FORCED-INTERNAL-STATE]).

Ordering is what makes it a measurement rather than a coincidence:

1. The arm word has to arrive first. `check_cpu_firmware_boot_contract` fails a
   PASS that was never preceded by it, so an image that reached its verdict
   without going through the wait state cannot be counted.
2. The pin stays low for a bounded window after the arm word. At the end of it
   SCRATCH_0 must still hold the arm word and the claim count in SCRATCH_8,
   which the bench set to a marker before the release and the image zeroed
   before enabling the source, must read 0. SCRATCH_0 alone cannot show this:
   the image writes it only at the arm word and at the verdict, so a claim of
   source 1 inside the window leaves it unchanged. The count is the source 1
   handler's: a claim of another source in the window is not dispatched (its
   table entry is NULL), is completed and is not counted. This compare does
   not exclude it, and no other compare of this leaf detects it.
3. Only then do the pins rise, and the claim count must reach 1 or more within
   a bounded wait. Source 1 is claimed, completed and re-delivered
   alone; the firmware then enables sources 2-17 against the pins already high
   and raises I2C0 (source 280) through INTR_TEST, requires every one of them
   to arrive once under its own ID in priority order, then claims each source
   alone at thresholds 1-6 and reads an idle claim at every threshold.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from .smc_addr_map import smc_indexed_addr
from .smc_cpu_vip_utils import CPU_CTRL_SCRATCH_0, check_cpu_firmware_boot_contract
from .smc_csr_seq_utils import SmcCsrSeq

# `write_scratch(0, 0xaaaaaaaa)` in plic_sanity.c, published after the PLIC is
# programmed and immediately before the wfi loop.
FW_ARMED_WORD = 0xAAAA_AAAA

# CLAIM_COUNT_SCRATCH in plic_sanity.c: the handler writes its claim count here.
CLAIM_COUNT_ADDR = smc_indexed_addr("SMC_TOP_SMC_CPU_CTRL_SCRATCH_BASE_ADDR", 8)
# Written by the bench before the release, so a 0 read later is the image's own write.
CLAIM_COUNT_MARKER = 0xC1A1_0BAD
# Bound on the wait for the first claim after the pins rise, in polls of 100
# clk_smc_i cycles plus one SEP_IN read each. A bench bound, like QUIET_CYCLES:
# no document gives either. The image is parked in wfi with the source enabled.
FIRST_CLAIM_POLLS = 200
# Claims the image makes before its verdict: two of source 1, one of each of
# sources 2-17 and I2C0, then each of the 18 sources once at thresholds 1-6.
IMAGE_CLAIMS = 2 + 17 + 6 * 18

# How long the pin stays low after the arm word, in clk_smc_i cycles. Long
# enough that a spontaneous trap-and-claim would have landed: the firmware
# takes well under this to get from its own store to the wfi.
QUIET_CYCLES = 2_000

# Verdict-poll bound, in units of 100 clk_smc_i cycles. This image is slow
# before it arms: __metal_driver_riscv_plic0_init walks all 336 sources,
# disabling each and zeroing its priority, and plic_sanity.c clears every
# context's enable words on top of that -- each one an MMIO round trip across
# the cluster boundary, so the verdict lands after the default bound. The
# bound leaves a few multiples of headroom above that init time without letting
# a genuine failure run long before it reports.
POLL_ITERATIONS = 6_000


class smc_fw_plic_claim_test_seq(SmcCsrSeq):
    """Arm the firmware, require a source 1 claim count of 0 with the pins low, then raise them."""

    def __init__(self, name: str = "smc_fw_plic_claim_test_seq") -> None:
        super().__init__(name)
        self.boot: dict[str, object] = {}
        self.quiet_ok = False
        self.first_claim_ok = False
        self.total_ok = False

    async def _raise_ext_irq0(self) -> None:
        dut = cocotb.top
        assert hasattr(dut, "tb_ext_interrupt_0_i"), "tb_ext_interrupt_0_i missing"

        # Negative control first: with the PLIC armed and the pin still low,
        # the verdict must not move.
        await ClockCycles(dut.clk_smc_i, QUIET_CYCLES)
        still = await self.csr_read("PLIC_QUIET_SCRATCH0", CPU_CTRL_SCRATCH_0)
        assert still == FW_ARMED_WORD, (
            f"CHK-FW-PLIC-QUIET: SCRATCH_0 moved to 0x{still:08x} during "
            f"{QUIET_CYCLES} cycles with the PLIC armed and "
            f"ext_interrupts_i[0] still low. Whatever produced that was not "
            f"the interrupt this testcase raises, so a later PASS would not "
            f"be evidence for the claim path."
        )
        count = await self.csr_read("PLIC_QUIET_CLAIM_COUNT", CLAIM_COUNT_ADDR)
        assert count == 0, (
            f"CHK-FW-PLIC-QUIET: the claim count in SCRATCH_8 reads 0x{count:08x} after "
            f"{QUIET_CYCLES} cycles with the PLIC armed and ext_interrupts_i[16:0] still low, "
            f"expected 0 (the bench wrote 0x{CLAIM_COUNT_MARKER:08x} before the release, the "
            f"image writes 0 before it enables source 1 and its handler writes the count after "
            f"each claim)"
        )
        self.quiet_ok = True
        cocotb.log.info(
            "CHK-FW-PLIC-QUIET: SCRATCH_0 held 0x%08x and the claim count in SCRATCH_8 read 0 "
            "after %d cycles with the pins low",
            FW_ARMED_WORD,
            QUIET_CYCLES,
        )

        # Every pin the firmware registers rises together: source 1 first
        # (the only enabled one, so the claim and re-delivery legs see it
        # alone), then sources 2-17 are enabled by the firmware against pins
        # already high, and the I2C0 source is raised by the firmware itself.
        dut.tb_ext_interrupt_0_i.value = 1
        dut.tb_temp_interrupt_i.value = 1
        dut.tb_ext_interrupts_hi_i.value = (1 << 15) - 1
        count = 0
        for _ in range(FIRST_CLAIM_POLLS):
            await ClockCycles(dut.clk_smc_i, 100)
            count = await self.csr_read("PLIC_FIRST_CLAIM_COUNT", CLAIM_COUNT_ADDR)
            if count:
                break
        assert 1 <= count <= IMAGE_CLAIMS, (
            f"the claim count in SCRATCH_8 reads 0x{count:08x} within {FIRST_CLAIM_POLLS * 100} "
            f"cycles after ext_interrupts_i[16:0] rose, expected 1 to {IMAGE_CLAIMS}: it read 0 "
            f"at the end of the quiet window, so a claim has to follow the pins"
        )
        self.first_claim_ok = True
        cocotb.log.info(
            "CHK-FW-PLIC-STIMULUS: the claim count in SCRATCH_8 went from 0 at the end of the "
            "quiet window to %d after ext_interrupts_i[16:0] were driven high",
            count,
        )

    async def body(self) -> None:
        cocotb.top.tb_ext_interrupt_0_i.value = 0
        cocotb.top.tb_temp_interrupt_i.value = 0
        cocotb.top.tb_ext_interrupts_hi_i.value = 0
        await self.csr_write("PLIC_CLAIM_COUNT_MARKER", CLAIM_COUNT_ADDR, CLAIM_COUNT_MARKER)
        await self.csr_read(
            "PLIC_CLAIM_COUNT_MARKER_RB", CLAIM_COUNT_ADDR, expected=CLAIM_COUNT_MARKER
        )
        self.boot = await check_cpu_firmware_boot_contract(
            self,
            require_image=True,
            arm_value=FW_ARMED_WORD,
            on_armed=self._raise_ext_irq0,
            poll_iterations=POLL_ITERATIONS,
        )
        total = await self.csr_read("PLIC_FINAL_CLAIM_COUNT", CLAIM_COUNT_ADDR)
        assert total == IMAGE_CLAIMS, (
            f"the claim count in SCRATCH_8 reads {total} after PASS, expected {IMAGE_CLAIMS}: "
            f"two claims of source 1, one of each of sources 2-17 and I2C0, and each of the 18 "
            f"sources once at thresholds 1-6"
        )
        self.total_ok = True
        cocotb.log.info(
            "CHK-FW-PLIC-CLAIM: %d claims counted by the handler; %s",
            total,
            ", ".join(f"{k}={v}" for k, v in sorted(self.boot.items())),
        )
