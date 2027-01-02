# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The target does not answer the strap fallback address of another ADDR_SEL value.

``interfaces.adoc``, Address selection: the four ``ADDR_SEL`` straps (strap pins
``CHIP_ID[3:0]``) "select the address of one die among identical dies". The target's straps are
pinned with ``+occp_addr_sel=<n>`` and its identifier slots are unprogrammed, so it holds the
fallback address of n. ``+occp_i3c_other_addr_sel=<m>`` publishes the fallback address of m to
the controller, the address a die strapped m answers in ``smc_occp_i3c_addr_sel_static_addr_test``.
The SETDASA to it must not be acknowledged, and the controller must end in TEST_FAIL without
ENTDAA.

That the target is up on the bus when the SETDASA is sent rests on the controller firmware,
which waits for the target ready GPIO first and prints a line the leaf requires, and on the
target's I3C registers holding its own fallback address with STATIC_ADDR_VALID when the run
ends. Not compared: I2C on the bus.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from env.smc_virt_console import VirtConsole
from smc_dual_base_test import DualCsr, SmcDualHarness, dual_test
from smc_occp_addr_sel_checks import (
    check_i3c_static_registers,
    check_strap_fallback_premises,
    pinned_addr_sel,
)
from smc_occp_dual_defs import (
    CPU_RESET_VECTOR_ROM,
    SCRATCH_PASS_FAIL,
    TEST_FAIL,
    TEST_PASS,
    occp_i3c_fallback_address,
)
from smc_occp_i3c_bus_decoder import CCC_SETDASA, Verdicts, start_decoder
from smc_occp_rom_only_test import POLL_CYCLES, poll_iterations

CASE = "smc_occp_i3c_addr_sel_other_die_nack_test"
# The controller firmware's console line for a SETDASA that fails.
SETDASA_FAIL_LINE = "FAIL: SETDASA to the static address failed"
# The controller firmware's console line after its wait for the target ready GPIO.
TARGET_READY_LINE = "I3C target is ready!"
REQUIRED_EVIDENCE = (
    "CHK-ADDRSEL-STRAPS",
    "CHK-ADDRSEL-SLOTS-UNPROGRAMMED",
    "CHK-ADDRSEL-CHIPLET-TYPE",
    "CHK-ADDRSEL-I3C-STATIC-REG",
    "CHK-ADDRSEL-OTHER-DIE-PUBLISHED",
    "CHK-ADDRSEL-I3C-OTHER-DIE-NACK",
    "CHK-I3C-SETDASA-FAIL-VERDICT",
    "CHK-I3C-BUS-RECORD",
    "CHK-I3C-NO-ENTDAA",
)


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_i3c_addr_sel_other_die_nack_test(harness: SmcDualHarness) -> None:
    dut = harness.dut
    addr_sel = pinned_addr_sel(CASE)
    other_arg = cocotb.plusargs.get("occp_i3c_other_addr_sel")
    if other_arg is None:
        raise AssertionError(f"{CASE} requires +occp_i3c_other_addr_sel=<m> in its testlist entry")
    other_sel = int(str(other_arg), 0)
    poll_iters, poll_source = poll_iterations()
    cocotb.log.info("%s: %s", CASE, poll_source)

    await harness.bring_up(hold_dut_boot=True, hold_bfm_boot=True)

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

    verdicts = Verdicts(CASE)
    own_addr, _ = await check_strap_fallback_premises(verdicts, harness, dut_csr, addr_sel)
    await check_i3c_static_registers(verdicts, dut_csr, own_addr)

    published = harness.published_i3c_addr
    other_addr = occp_i3c_fallback_address(other_sel)
    verdicts.check(
        "CHK-ADDRSEL-OTHER-DIE-PUBLISHED",
        other_sel != addr_sel and published == other_addr != own_addr,
        f"controller scratch 4 byte 2 = {published:#04x}; the fallback address of ADDR_SEL "
        f"{other_sel:#x} is {other_addr:#04x}; the target is pinned {addr_sel:#x}, whose "
        f"fallback address is {own_addr:#04x}",
    )
    setdasa = decoder.with_ccc(CCC_SETDASA)
    ready = any(TARGET_READY_LINE in line for line in bfm_console.lines)
    verdicts.check(
        "CHK-ADDRSEL-I3C-OTHER-DIE-NACK",
        ready
        and any(rec.address == published and rec.acked is False for rec in setdasa)
        and not any(rec.acked for rec in setdasa),
        f"bus CCC 0x87 records: {[rec.describe() for rec in setdasa]}; need one to "
        f"{published:#04x} that no target ACKs, and no ACKed SETDASA; controller console line "
        f"{TARGET_READY_LINE!r}: {'seen' if ready else 'absent'}",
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
