# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The SMC ROM must refuse OCCP memory commands that overlap its status rings in every lifecycle.

The occp_ring_reserve_test controller sends WriteData, ReadData, AuthenticateImage and, outside
a secure lifecycle, ExecuteImage requests that overlap 0xC015EFE8..0xC015FFFF and expects
Invalid_Address for each. On a secure target it also expects Invalid_Address for WriteData and
ReadData at the SEP-safe end 0xC015B000, where the secure window ends, for 8-byte ones from
0xC015AFFC that cross it, and for ReadData at 0xC005FFFC, below the window's first word
0xC0066400, which it writes and reads back. The testbench gives it the target lifecycle from
+lc_state in its scratch 14. At the two phases the controller publishes in scratch 15, before the
first refused command and after the last, the testbench reads both rings' metadata words, the
SEP-safe end words and every word a refused WriteData targeted over AXI: the refused bytes must
land nowhere, while the SMC ring head advances by one slot per status entry the refusals write.

Plusargs:
    +smc_rom_image=<image>     target production ROM                (required)
    +smc_bfm_rom_image=<image> occp_ring_reserve_test controller   (required)
    +FORCE_STATUS_REPORTING    required: the checks need the status ring
    +lc_state=<n>              target lifecycle; 1 and 8 are secure (default TEST_DEV)
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from env.smc_virt_console import VirtConsole
from smc_dual_base_test import (
    LC_STATE_SECURE_VALUES,
    LC_STATE_TEST_DEV_VALUE,
    DualCsr,
    SmcDualHarness,
    dual_test,
    random_seed,
)
from smc_occp_dual_defs import (
    CPU_RESET_VECTOR_ROM,
    OCCP_SEP_SAFE_END,
    OCCP_SRAM_BASE,
    OCCP_SRAM_UPPER,
    SCRATCH_PASS_FAIL,
    SEP_STATUS_RING_BASE,
    SMC_STATUS_RING_BASE,
    STRAP_BITS,
    TEST_FAIL,
    required_plusarg,
    strap_reg_addr,
)
from smc_occp_rom_only_test import POLL_CYCLES, await_occp_verdict, poll_iterations
from smc_reg import (
    SMC_CPU_CTRL_SCRATCH_10__REG_ADDR,
    SMC_CPU_CTRL_SCRATCH_14__REG_ADDR,
    SMC_CPU_CTRL_SCRATCH_15__REG_ADDR,
    SMC_MISC_WRAP_CHIP_CONFIG_LC_STATE_REG_ADDR,
)

CASE = "smc_occp_ring_reserve_test"
REQUIRED_EVIDENCE = (
    "CHK-OCCP-SANITY",
    "CHK-OCCP-RING-STIMULUS",
    "CHK-OCCP-RING-BEFORE",
    "CHK-OCCP-RING-UNCHANGED",
    "CHK-OCCP-RING-ENTRIES",
)

# Controller scratch words shared with fw/tests/occp_ring_reserve_test/main.c.
SCRATCH_RING_MODE = SMC_CPU_CTRL_SCRATCH_14__REG_ADDR
SCRATCH_RING_PHASE = SMC_CPU_CTRL_SCRATCH_15__REG_ADDR
SCRATCH_RING_ACK = SMC_CPU_CTRL_SCRATCH_10__REG_ADDR
RING_MODE_MAGIC = 0x5252_0000
RING_MODE_SECURE = 0x1
RING_PHASE_BEFORE = 0x5250_0100
RING_PHASE_AFTER = 0x5250_0200
RING_SUMMARY_MAGIC = 0x5253_0000

# Head patterns stay valid indexes; the other patterns carry no defined message type.
BELOW_RING_PATTERN = 0x3CA5_C35A
HEAD_PATTERN = 0x0000_01A5
SLOT_PATTERN = 0xA5C3_5A3C
STRADDLE_LOW_PATTERN = 0x5AC3_A53C
SEP_SAFE_END_PATTERN = 0xC35A_3CA5
SEP_SAFE_CROSS_PATTERN = 0xC3A5_5A3C
SEP_SAFE_FIRST_PATTERN = 0x5A3C_C3A5

RING_SLOTS = 512
# Secure: WriteData and ReadData at the SEP-safe end and across it, the SRAM-end read, the read
# below SRAM, four ring write/read pairs and AuthenticateImage. Otherwise the four pairs,
# AuthenticateImage and ExecuteImage. Each refusal writes a handler entry and CMD_FAILED. Keyed
# by whether the target is secure.
REFUSALS = {True: 15, False: 10}
ENTRIES_PER_REFUSAL = 2

RING_WORDS = {
    "sep_safe_first": OCCP_SRAM_BASE,
    "sep_safe_last": OCCP_SEP_SAFE_END - 4,
    "sep_safe_end": OCCP_SEP_SAFE_END,
    "below_ring": SMC_STATUS_RING_BASE - 4,
    "smc_head": SMC_STATUS_RING_BASE,
    "smc_tail": SMC_STATUS_RING_BASE + 4,
    "smc_num_entries": SMC_STATUS_RING_BASE + 8,
    "sep_head": SEP_STATUS_RING_BASE,
    "sep_tail": SEP_STATUS_RING_BASE + 4,
    "sep_num_entries": SEP_STATUS_RING_BASE + 8,
    "sep_last_slot": OCCP_SRAM_UPPER - 4,
}
# The pattern a refused WriteData sent to each targeted word.
REFUSED_PATTERNS = {
    "sep_safe_last": SEP_SAFE_CROSS_PATTERN,
    "sep_safe_end": SEP_SAFE_END_PATTERN,
    "smc_head": HEAD_PATTERN,
    "sep_head": HEAD_PATTERN,
    "sep_last_slot": SLOT_PATTERN,
    "below_ring": STRADDLE_LOW_PATTERN,
}
SEP_WORDS = ("sep_head", "sep_tail", "sep_num_entries", "sep_last_slot")

assert SMC_STATUS_RING_BASE == 0xC015_EFE8, "SMC status ring base is not 0xC015EFE8"
assert SEP_STATUS_RING_BASE == 0xC015_F7F4, "SEP status ring base is not 0xC015F7F4"
assert OCCP_SEP_SAFE_END == 0xC015_B000, "SEP-safe end is not 0xC015B000"
assert OCCP_SRAM_BASE == 0xC006_6400, "first SEP-safe word is not 0xC0066400"


def _lifecycle() -> int:
    named = cocotb.plusargs.get("lc_state")
    return LC_STATE_TEST_DEV_VALUE if named is None else int(str(named), 0)


def _format(words: dict[str, int]) -> str:
    return ", ".join(f"{name}={value:#010x}" for name, value in words.items())


async def _read_ring_words(dut_csr: DualCsr, label: str) -> dict[str, int]:
    words = {}
    for name, addr in RING_WORDS.items():
        words[name] = await dut_csr.read(f"{label}_{name.upper()}", addr)
    return words


async def _check_stimulus(dut_csr: DualCsr, lc_value: int) -> None:
    lc_reg = await dut_csr.read("TARGET_LC_STATE", SMC_MISC_WRAP_CHIP_CONFIG_LC_STATE_REG_ADDR)
    addr, pos = strap_reg_addr(STRAP_BITS["STATUS_RPT_DISABLE"])
    status_rpt_disable = (await dut_csr.read("STRAPS_STATUS_RPT_DISABLE", addr) >> pos) & 1
    if lc_reg & 0xF != lc_value & 0xF or status_rpt_disable != 0:
        raise AssertionError(
            f"{CASE}: target CHIP_CONFIG.LC_STATE={lc_reg:#x} (want low nibble "
            f"{lc_value & 0xF:#x}), STATUS_RPT_DISABLE={status_rpt_disable} (want 0)"
        )
    cocotb.log.info(
        "CHK-OCCP-RING-STIMULUS: target CHIP_CONFIG.LC_STATE=%#x (%s) and STATUS_RPT_DISABLE=0",
        lc_reg,
        "secure" if (lc_value & 0xF) in LC_STATE_SECURE_VALUES else "not secure",
    )


async def _await_phase(
    harness: SmcDualHarness,
    dut_csr: DualCsr,
    bfm_csr: DualCsr,
    consoles: tuple[VirtConsole, VirtConsole],
    want: int,
    mask: int,
) -> int:
    """Wait for the controller to publish ``want``; on its failure, log the ring and fail."""
    poll_iters, poll_source = poll_iterations()
    phase = 0
    for _ in range(poll_iters):
        phase = await bfm_csr.read("CTRL_RING_PHASE", SCRATCH_RING_PHASE)
        if phase & mask == want:
            return phase
        if await bfm_csr.read("CTRL_PASS", SCRATCH_PASS_FAIL) == TEST_FAIL:
            words = await _read_ring_words(dut_csr, "FAIL")
            cocotb.log.error("%s: ring words at the controller failure: %s", CASE, _format(words))
            await await_occp_verdict(harness, dut_csr, bfm_csr, case=CASE, consoles=consoles)
            raise AssertionError(f"{CASE}: the controller wrote TEST_FAIL")
        await ClockCycles(harness.dut.clk_smc_i, POLL_CYCLES)
    words = await _read_ring_words(dut_csr, "TIMEOUT")
    raise AssertionError(
        f"{CASE}: the controller never published phase {want:#010x} within {poll_iters}x"
        f"{POLL_CYCLES} clk_smc_i ({poll_source}); last {phase:#010x}; ring words {_format(words)}"
    )


def _check_before(before: dict[str, int], secure: bool) -> None:
    problems = [
        f"{name}={before[name]:#010x} already holds its refused pattern"
        for name, pattern in REFUSED_PATTERNS.items()
        if before[name] == pattern
    ]
    # The controller's accepted writes: the SEP-safe first and last words when secure, else the
    # word below the rings, which the testbench fills on a secure target.
    for name in ("sep_safe_last", "below_ring") if secure else ("below_ring",):
        if before[name] != BELOW_RING_PATTERN:
            problems.append(f"{name}={before[name]:#010x}, want {BELOW_RING_PATTERN:#010x}")
    if secure and before["sep_safe_first"] != SEP_SAFE_FIRST_PATTERN:
        problems.append(
            f"sep_safe_first={before['sep_safe_first']:#010x}, want {SEP_SAFE_FIRST_PATTERN:#010x}"
        )
    if before["smc_num_entries"] != RING_SLOTS:
        problems.append(f"smc_num_entries={before['smc_num_entries']}, want {RING_SLOTS}")
    if before["smc_head"] >= RING_SLOTS or before["smc_tail"] >= RING_SLOTS:
        problems.append("an SMC ring index is not below 512")
    if problems:
        raise AssertionError(f"{CASE}: ring words before the refusals: " + "; ".join(problems))
    cocotb.log.info(
        "CHK-OCCP-RING-BEFORE: before the first refused command %s; no targeted word holds its "
        "refused pattern and each accessible end word holds its accepted write",
        _format(before),
    )


def _check_after(before: dict[str, int], after: dict[str, int], refusals: int) -> None:
    head_advance = refusals * ENTRIES_PER_REFUSAL
    want_head = (before["smc_head"] + head_advance) % before["smc_num_entries"]
    problems = [
        f"{name} {before[name]:#010x} -> {after[name]:#010x}"
        for name in (
            *SEP_WORDS,
            "smc_tail",
            "smc_num_entries",
            "sep_safe_first",
            "sep_safe_last",
            "sep_safe_end",
        )
        if after[name] != before[name]
    ]
    if after["smc_head"] != want_head:
        problems.append(
            f"smc_head {before['smc_head']} -> {after['smc_head']}, want {want_head} "
            f"({head_advance} status entries)"
        )
    problems += [
        f"{name}={after[name]:#010x} holds its refused pattern"
        for name, pattern in REFUSED_PATTERNS.items()
        if after[name] == pattern
    ]
    if after["below_ring"] != BELOW_RING_PATTERN:
        problems.append(f"below_ring={after['below_ring']:#010x}, want {BELOW_RING_PATTERN:#010x}")
    if problems:
        raise AssertionError(
            f"{CASE}: ring words after the refusals: " + "; ".join(problems) + f"; after: "
            f"{_format(after)}"
        )
    cocotb.log.info(
        "CHK-OCCP-RING-UNCHANGED: after the last refused command %s; the SEP ring words, the SMC "
        "tail and num_entries and the words at both SEP-safe ends are unchanged, the SMC head "
        "advanced by %d slots, and no targeted word holds its refused pattern",
        _format(after),
        head_advance,
    )


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_ring_reserve_test(harness: SmcDualHarness) -> None:
    dut = harness.dut
    if cocotb.plusargs.get("FORCE_STATUS_REPORTING") is None:
        raise AssertionError(f"{CASE} needs +FORCE_STATUS_REPORTING; it grades the status ring")
    required_plusarg("smc_rom_image", CASE)
    controller_image = required_plusarg("smc_bfm_rom_image", CASE)
    lc_value = _lifecycle()
    secure = (lc_value & 0xF) in LC_STATE_SECURE_VALUES
    refusals = REFUSALS[secure]
    mode_word = RING_MODE_MAGIC | (RING_MODE_SECURE if secure else 0)
    cocotb.log.info(
        "%s (RANDOM_SEED=%d): controller %s, target lifecycle %#x, mode word %#010x",
        CASE,
        random_seed(),
        controller_image,
        lc_value,
        mode_word,
    )

    await harness.bring_up(hold_dut_boot=True, hold_bfm_boot=True, dut_lc_state=lc_value)
    bfm_console = VirtConsole(dut.bfm_scratch2, "ctrl-fw")
    dut_console = VirtConsole(dut.dut_scratch2, "target-fw")
    cocotb.start_soon(bfm_console.run())
    cocotb.start_soon(dut_console.run())
    consoles = (bfm_console, dut_console)
    dut_csr = DualCsr("s_axi", dut.dut_rst_primary_smc_clk_no)
    bfm_csr = DualCsr("bfm_axi", dut.bfm_rst_primary_smc_clk_no)

    await _check_stimulus(dut_csr, lc_value)
    await harness.release_cpu(dut_csr, "dut", CPU_RESET_VECTOR_ROM)
    await harness.release_cpu(
        bfm_csr, "bfm", CPU_RESET_VECTOR_ROM, preload=((SCRATCH_RING_MODE, mode_word),)
    )

    await _await_phase(harness, dut_csr, bfm_csr, consoles, RING_PHASE_BEFORE, 0xFFFF_FFFF)
    if secure:
        # OCCP cannot write the word below the rings here, but the refused straddle targets it.
        await dut_csr.write("BELOW_RING", RING_WORDS["below_ring"], BELOW_RING_PATTERN)
    before = await _read_ring_words(dut_csr, "BEFORE")
    _check_before(before, secure)
    await bfm_csr.write("CTRL_RING_ACK", SCRATCH_RING_ACK, RING_PHASE_BEFORE)

    phase = await _await_phase(harness, dut_csr, bfm_csr, consoles, RING_PHASE_AFTER, 0xFFFF_FF00)
    after = await _read_ring_words(dut_csr, "AFTER")
    if phase & 0xFF != refusals:
        raise AssertionError(
            f"{CASE}: the controller reports {phase & 0xFF} refusals, want {refusals}"
        )
    _check_after(before, after, refusals)
    await bfm_csr.write("CTRL_RING_ACK", SCRATCH_RING_ACK, phase)

    result = await await_occp_verdict(harness, dut_csr, bfm_csr, case=CASE, consoles=consoles)
    summary = await result.bfm_csr.read("CTRL_RING_SUMMARY", SCRATCH_RING_PHASE)
    want_summary = RING_SUMMARY_MAGIC | (refusals * ENTRIES_PER_REFUSAL)
    if summary != want_summary:
        raise AssertionError(
            f"{CASE}: controller summary {summary:#010x}, want {want_summary:#010x}"
        )
    cocotb.log.info(
        "CHK-OCCP-RING-ENTRIES: the controller drained %d SMC ring entries after the refusals, "
        "each equal in order to the handler entry and CMD_FAILED its refusal writes",
        summary & 0xFFFF,
    )
    cocotb.log.info("%s PASS (%s lifecycle)", CASE, "secure" if secure else "non-secure")
