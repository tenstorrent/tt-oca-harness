# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""A published I3C static address the target does not hold ends in TEST_FAIL, not ENTDAA.

The target's I3C eFuse slots hold one static address; the testbench publishes that address
XOR 0x01 in controller scratch 4 byte 2. The target answers only its own static address, so
the controller's SETDASA is not acknowledged, and the controller firmware must report
TEST_FAIL in its own scratch 0 without assigning the address any other way.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from env.smc_virt_console import VirtConsole
from smc_dual_base_test import DualCsr, SmcDualHarness, dual_test
from smc_occp_dual_defs import (
    CPU_RESET_VECTOR_ROM,
    SCRATCH_PASS_FAIL,
    TEST_FAIL,
    TEST_PASS,
)
from smc_occp_i3c_bus_decoder import (
    CCC_SETDASA,
    Verdicts,
    require_i3c_static_addr,
    start_decoder,
)
from smc_occp_rom_only_test import POLL_CYCLES, poll_iterations

CASE = "smc_occp_i3c_setdasa_wrong_addr_test"
# The controller firmware's console line for a SETDASA that fails.
SETDASA_FAIL_LINE = "FAIL: SETDASA to the static address failed"
REQUIRED_EVIDENCE = (
    "CHK-I3C-SA-RANGE",
    "CHK-I3C-SA-WRONG-PUBLISHED",
    "CHK-I3C-SETDASA-NACK",
    "CHK-I3C-SETDASA-FAIL-VERDICT",
    "CHK-I3C-BUS-RECORD",
    "CHK-I3C-NO-ENTDAA",
)


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_i3c_setdasa_wrong_addr_test(harness: SmcDualHarness) -> None:
    dut = harness.dut
    poll_iters, poll_source = poll_iterations()
    cocotb.log.info("%s: %s", CASE, poll_source)

    await harness.bring_up(hold_dut_boot=True, hold_bfm_boot=True)
    static_addr = require_i3c_static_addr(harness, CASE)

    bfm_console = VirtConsole(dut.bfm_scratch2, "ctrl-fw")
    dut_console = VirtConsole(dut.dut_scratch2, "target-fw")
    cocotb.start_soon(bfm_console.run())
    cocotb.start_soon(dut_console.run())
    dut_csr = DualCsr("s_axi", dut.dut_rst_primary_smc_clk_no)
    bfm_csr = DualCsr("bfm_axi", dut.bfm_rst_primary_smc_clk_no)
    decoder = start_decoder(dut)

    await harness.release_cpu(dut_csr, "dut", CPU_RESET_VECTOR_ROM)
    await harness.release_cpu(bfm_csr, "bfm", CPU_RESET_VECTOR_ROM)

    ctrl_scratch0 = target_scratch0 = 0
    for _ in range(poll_iters):
        await ClockCycles(dut.clk_smc_i, POLL_CYCLES)
        ctrl_scratch0 = await bfm_csr.read("CTRL_PASS", SCRATCH_PASS_FAIL)
        target_scratch0 = await dut_csr.read("TARGET_PASS", SCRATCH_PASS_FAIL)
        if ctrl_scratch0 in (TEST_FAIL, TEST_PASS) or target_scratch0 in (TEST_FAIL, TEST_PASS):
            break
    bfm_console.flush()
    dut_console.flush()
    await decoder.finish()

    published = harness.published_i3c_addr
    verdicts = Verdicts(CASE)
    verdicts.check_static_addr_range(static_addr)
    verdicts.check(
        "CHK-I3C-SA-WRONG-PUBLISHED",
        published == static_addr ^ 0x01,
        f"controller scratch 4 byte 2 = {published:#04x}; eFuse static address "
        f"{static_addr:#04x} XOR 0x01 = {static_addr ^ 0x01:#04x}",
    )
    setdasa = decoder.with_ccc(CCC_SETDASA)
    verdicts.check(
        "CHK-I3C-SETDASA-NACK",
        any(rec.address == published and rec.acked is False for rec in setdasa)
        and not any(rec.acked for rec in setdasa),
        f"bus CCC 0x87 records: {[rec.describe() for rec in setdasa]}; need one to "
        f"{published:#04x} that no target ACKs, and no ACKed SETDASA",
    )
    named = [line for line in bfm_console.lines if SETDASA_FAIL_LINE in line]
    verdicts.check(
        "CHK-I3C-SETDASA-FAIL-VERDICT",
        ctrl_scratch0 == TEST_FAIL and target_scratch0 != TEST_PASS and bool(named),
        f"controller scratch0={ctrl_scratch0:#010x} (want {TEST_FAIL:#010x}), target "
        f"scratch0={target_scratch0:#010x} (must not be {TEST_PASS:#010x}), controller "
        f"console line {SETDASA_FAIL_LINE!r}: {'seen' if named else 'absent'}",
    )
    verdicts.check_no_entdaa(decoder)

    cocotb.log.info("%s bus CCCs: %s", CASE, decoder.summary())
    if verdicts.failed:
        cocotb.log.info("controller firmware trace:\n%s", bfm_console.tail())
    verdicts.raise_on_failure()
    cocotb.log.info("%s PASS", CASE)
