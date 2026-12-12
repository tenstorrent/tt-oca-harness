# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The SMC ROM must never index a status ring through an out-of-range head or tail.

OCCP cannot reach the rings, so the testbench writes each bad header word over AXI at a phase
the occp_ring_index_bound_test controller publishes in scratch 15, then acknowledges it in
scratch 10. In turn the SMC head and the SMC tail hold 512, then an index above 512, then 512
again with the SMC num_entries above 512, and the SEP head and the SEP tail hold 512, while the
controller makes the ROM write SMC ring entries and read the rings through GetStatus. At the
next phase every word of both rings must equal the testbench model: a write through a bad index
stores nothing and a read moves no index, so the ring compare decides each read case even where
the value returned alone would not. With the SEP indexes valid again over one filled slot,
GetStatus 0x8000 must return that slot and move the SEP tail by one. The testbench restores the
headers before the last phase, after which the next refusal must reach the SMC ring again.

Plusargs:
    +smc_rom_image=<image>     target production ROM                    (required)
    +smc_bfm_rom_image=<image> occp_ring_index_bound_test controller   (required)
    +FORCE_STATUS_REPORTING    required: the controller reads the rings
    +lc_state=<n>              target lifecycle (default TEST_DEV)
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles
from env.smc_sep_ring_buffer_driver import (
    SHADOW_BASE,
    SHADOW_ENTRIES_OFFSET,
    SHADOW_HEAD_OFFSET,
    SHADOW_TAIL_OFFSET,
)
from env.smc_virt_console import VirtConsole
from smc_dual_base_test import (
    LC_STATE_TEST_DEV_VALUE,
    DualCsr,
    SmcDualHarness,
    dual_test,
    random_seed,
)
from smc_occp_dual_defs import (
    CPU_RESET_VECTOR_ROM,
    OCCP_SRAM_UPPER,
    SCRATCH_PASS_FAIL,
    SEP_STATUS_RING_BASE,
    SMC_STATUS_RING_BASE,
    STATUS_RING_BYTES,
    STRAP_BITS,
    TEST_FAIL,
    required_plusarg,
    strap_reg_addr,
)
from smc_occp_rom_only_test import POLL_CYCLES, await_occp_verdict, poll_iterations
from smc_reg import (
    SMC_CPU_CTRL_SCRATCH_10__REG_ADDR,
    SMC_CPU_CTRL_SCRATCH_15__REG_ADDR,
)

CASE = "smc_occp_ring_index_bound_test"
REQUIRED_EVIDENCE = (
    "CHK-OCCP-SANITY",
    "CHK-RING-INDEX-START",
    "CHK-RING-INDEX-SMC-HEAD",
    "CHK-RING-INDEX-SMC-TAIL",
    "CHK-RING-INDEX-SMC-HEAD-ABOVE",
    "CHK-RING-INDEX-SMC-TAIL-ABOVE",
    "CHK-RING-INDEX-NUM-ENTRIES-HEAD",
    "CHK-RING-INDEX-NUM-ENTRIES-TAIL",
    "CHK-RING-INDEX-SEP-HEAD",
    "CHK-RING-INDEX-SEP-TAIL",
    "CHK-RING-INDEX-SEP-READ",
    "CHK-RING-INDEX-RESTORED",
)

# Controller scratch words shared with fw/tests/occp_ring_index_bound_test/main.c.
SCRATCH_PHASE = SMC_CPU_CTRL_SCRATCH_15__REG_ADDR
SCRATCH_ACK = SMC_CPU_CTRL_SCRATCH_10__REG_ADDR
PHASE_SMC_HEAD = 0x5249_0100
PHASE_SMC_TAIL = 0x5249_0200
PHASE_SMC_HEAD_ABOVE = 0x5249_0300
PHASE_SMC_TAIL_ABOVE = 0x5249_0400
PHASE_NUM_ENTRIES_HEAD = 0x5249_0500
PHASE_NUM_ENTRIES_TAIL = 0x5249_0600
PHASE_SEP_HEAD = 0x5249_0700
PHASE_SEP_TAIL = 0x5249_0800
PHASE_SEP_READ = 0x5249_0900
PHASE_RESTORED = 0x5249_0A00
SUMMARY = 0x5249_5300 | 2

RING_SLOTS = 512
BAD_INDEX = RING_SLOTS
# The bound is the slot count: an index above it, and a num_entries above it, change nothing.
ABOVE_INDEX = 0x300
NUM_ENTRIES_ABOVE = 2 * RING_SLOTS
# A valid SEP index for the read cases, and the word stored in that SEP slot.
SEP_PARK_INDEX = 0x1A5
SEP_SLOT_FILL = 0x5A5A_C3C3

RING_WORDS = (OCCP_SRAM_UPPER - SMC_STATUS_RING_BASE) // 4
SMC_HEAD, SMC_TAIL, SMC_NUM_ENTRIES = 0, 1, 2
SEP_HEAD = (SEP_STATUS_RING_BASE - SMC_STATUS_RING_BASE) // 4
SEP_TAIL, SEP_NUM_ENTRIES = SEP_HEAD + 1, SEP_HEAD + 2
SEP_PARK_SLOT = SEP_HEAD + 3 + SEP_PARK_INDEX

assert STATUS_RING_BYTES == 4 * (3 + RING_SLOTS), "a ring is not 3 metadata words and 512 slots"
assert SMC_HEAD + 3 + RING_SLOTS == SEP_HEAD, "the SEP ring does not follow the SMC ring"
assert RING_WORDS == SEP_HEAD + 3 + RING_SLOTS, "the SEP ring does not end SRAM"


def _word_name(index: int) -> str:
    ring, offset = ("smc", index) if index < SEP_HEAD else ("sep", index - SEP_HEAD)
    return (
        f"{ring}_{('head', 'tail', 'num_entries')[offset]}"
        if offset < 3
        else f"{ring}_slot{offset - 3}"
    )


async def _read_rings(dut_csr: DualCsr, label: str) -> list[int]:
    data = await dut_csr.read_bytes(label, SMC_STATUS_RING_BASE, 4 * RING_WORDS)
    return [int.from_bytes(data[i : i + 4], "little") for i in range(0, len(data), 4)]


async def _write_word(dut_csr: DualCsr, model: list[int], index: int, value: int) -> None:
    await dut_csr.write(
        f"RING_{_word_name(index).upper()}", SMC_STATUS_RING_BASE + 4 * index, value
    )
    model[index] = value
    cocotb.log.info("testbench wrote %s = %#x over AXI", _word_name(index), value)


async def _check_rings(dut_csr: DualCsr, model: list[int], check: str, what: str) -> None:
    actual = await _read_rings(dut_csr, check)
    changed = [
        f"{_word_name(i)}={actual[i]:#010x} (model {model[i]:#010x})"
        for i in range(RING_WORDS)
        if actual[i] != model[i]
    ]
    if changed:
        raise AssertionError(
            f"{CASE}: {check}: {what}; ring words off the model: " + "; ".join(changed)
        )
    cocotb.log.info(
        "%s: %s; all %d words of both rings equal the model (smc head=%d tail=%d, sep head=%d tail=%d)",
        check,
        what,
        RING_WORDS,
        actual[SMC_HEAD],
        actual[SMC_TAIL],
        actual[SEP_HEAD],
        actual[SEP_TAIL],
    )


def _check_start(start: list[int]) -> None:
    problems = []
    for head, tail, num in (
        (SMC_HEAD, SMC_TAIL, SMC_NUM_ENTRIES),
        (SEP_HEAD, SEP_TAIL, SEP_NUM_ENTRIES),
    ):
        if start[num] != RING_SLOTS:
            problems.append(f"{_word_name(num)}={start[num]}, want {RING_SLOTS}")
        if start[head] != start[tail] or start[head] >= RING_SLOTS:
            problems.append(
                f"{_word_name(head)}={start[head]}, {_word_name(tail)}={start[tail]}: not an empty ring"
            )
    if start[SEP_HEAD] == SEP_PARK_INDEX or start[SEP_PARK_SLOT] == SEP_SLOT_FILL:
        problems.append("the SEP ring already holds the park index or the slot fill")
    if problems:
        raise AssertionError(f"{CASE}: ring words at the first phase: " + "; ".join(problems))
    cocotb.log.info(
        "CHK-RING-INDEX-START: both rings are empty with valid indexes (smc head=tail=%d, sep "
        "head=tail=%d) and num_entries=%d",
        start[SMC_HEAD],
        start[SEP_HEAD],
        RING_SLOTS,
    )


async def _await_phase(
    harness: SmcDualHarness,
    dut_csr: DualCsr,
    bfm_csr: DualCsr,
    consoles: tuple[VirtConsole, VirtConsole],
    want: int,
) -> None:
    poll_iters, poll_source = poll_iterations()
    phase = 0
    for _ in range(poll_iters):
        phase = await bfm_csr.read("CTRL_PHASE", SCRATCH_PHASE)
        if phase == want:
            return
        if await bfm_csr.read("CTRL_PASS", SCRATCH_PASS_FAIL) == TEST_FAIL:
            await await_occp_verdict(harness, dut_csr, bfm_csr, case=CASE, consoles=consoles)
            raise AssertionError(
                f"{CASE}: the controller wrote TEST_FAIL before phase {want:#010x}"
            )
        await ClockCycles(harness.dut.clk_smc_i, POLL_CYCLES)
    raise AssertionError(
        f"{CASE}: the controller never published phase {want:#010x} within {poll_iters}x"
        f"{POLL_CYCLES} clk_smc_i ({poll_source}); last {phase:#010x}"
    )


async def _check_stimulus(dut_csr: DualCsr) -> None:
    addr, pos = strap_reg_addr(STRAP_BITS["STATUS_RPT_DISABLE"])
    if (await dut_csr.read("STRAPS_STATUS_RPT_DISABLE", addr) >> pos) & 1:
        raise AssertionError(
            f"{CASE}: target STATUS_RPT_DISABLE is set; the controller reads the rings"
        )


@dual_test(REQUIRED_EVIDENCE)
async def smc_occp_ring_index_bound_test(harness: SmcDualHarness) -> None:
    dut = harness.dut
    if cocotb.plusargs.get("FORCE_STATUS_REPORTING") is None:
        raise AssertionError(
            f"{CASE} needs +FORCE_STATUS_REPORTING; the controller reads the rings"
        )
    required_plusarg("smc_rom_image", CASE)
    controller_image = required_plusarg("smc_bfm_rom_image", CASE)
    named = cocotb.plusargs.get("lc_state")
    lc_value = LC_STATE_TEST_DEV_VALUE if named is None else int(str(named), 0)
    cocotb.log.info(
        "%s (RANDOM_SEED=%d): controller %s, target lifecycle %#x",
        CASE,
        random_seed(),
        controller_image,
        lc_value,
    )

    await harness.bring_up(hold_dut_boot=True, hold_bfm_boot=True, dut_lc_state=lc_value)
    bfm_console = VirtConsole(dut.bfm_scratch2, "ctrl-fw")
    dut_console = VirtConsole(dut.dut_scratch2, "target-fw")
    cocotb.start_soon(bfm_console.run())
    cocotb.start_soon(dut_console.run())
    consoles = (bfm_console, dut_console)
    dut_csr = DualCsr("s_axi", dut.dut_rst_primary_smc_clk_no)
    bfm_csr = DualCsr("bfm_axi", dut.bfm_rst_primary_smc_clk_no)

    await _check_stimulus(dut_csr)
    await harness.release_cpu(dut_csr, "dut", CPU_RESET_VECTOR_ROM)
    await harness.release_cpu(bfm_csr, "bfm", CPU_RESET_VECTOR_ROM)

    async def phase(want: int) -> None:
        await _await_phase(harness, dut_csr, bfm_csr, consoles, want)

    async def ack(want: int) -> None:
        await bfm_csr.write("CTRL_ACK", SCRATCH_ACK, want)

    await phase(PHASE_SMC_HEAD)
    start = await _read_rings(dut_csr, "START")
    _check_start(start)
    model = list(start)
    await _write_word(dut_csr, model, SMC_HEAD, BAD_INDEX)
    await ack(PHASE_SMC_HEAD)

    await phase(PHASE_SMC_TAIL)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-SMC-HEAD",
        "with the SMC head at 512 a refused ReadData stored nothing and GetStatus 0x8001 moved "
        "no index",
    )
    await _write_word(dut_csr, model, SMC_HEAD, start[SMC_HEAD])
    await _write_word(dut_csr, model, SMC_TAIL, BAD_INDEX)
    await _write_word(dut_csr, model, SEP_HEAD, SEP_PARK_INDEX)
    await _write_word(dut_csr, model, SEP_TAIL, SEP_PARK_INDEX)
    await ack(PHASE_SMC_TAIL)

    await phase(PHASE_SMC_HEAD_ABOVE)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-SMC-TAIL",
        "with the SMC tail at 512 a refused ReadData stored nothing and GetStatus 0x8001 moved no index",
    )
    await _write_word(dut_csr, model, SMC_TAIL, start[SMC_TAIL])
    await _write_word(dut_csr, model, SMC_HEAD, ABOVE_INDEX)
    await ack(PHASE_SMC_HEAD_ABOVE)

    await phase(PHASE_SMC_TAIL_ABOVE)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-SMC-HEAD-ABOVE",
        f"with the SMC head at {ABOVE_INDEX} a refused ReadData stored nothing and GetStatus "
        "0x8001 moved no index",
    )
    await _write_word(dut_csr, model, SMC_HEAD, start[SMC_HEAD])
    await _write_word(dut_csr, model, SMC_TAIL, ABOVE_INDEX)
    await ack(PHASE_SMC_TAIL_ABOVE)

    await phase(PHASE_NUM_ENTRIES_HEAD)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-SMC-TAIL-ABOVE",
        f"with the SMC tail at {ABOVE_INDEX} a refused ReadData stored nothing and GetStatus "
        "0x8001 moved no index",
    )
    await _write_word(dut_csr, model, SMC_TAIL, start[SMC_TAIL])
    await _write_word(dut_csr, model, SMC_NUM_ENTRIES, NUM_ENTRIES_ABOVE)
    await _write_word(dut_csr, model, SMC_HEAD, BAD_INDEX)
    await ack(PHASE_NUM_ENTRIES_HEAD)

    await phase(PHASE_NUM_ENTRIES_TAIL)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-NUM-ENTRIES-HEAD",
        f"with the SMC num_entries at {NUM_ENTRIES_ABOVE} and the SMC head at 512 a refused "
        "ReadData stored nothing and GetStatus 0x8001 moved no index",
    )
    await _write_word(dut_csr, model, SMC_HEAD, start[SMC_HEAD])
    await _write_word(dut_csr, model, SMC_TAIL, BAD_INDEX)
    await ack(PHASE_NUM_ENTRIES_TAIL)

    await phase(PHASE_SEP_HEAD)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-NUM-ENTRIES-TAIL",
        f"with the SMC num_entries at {NUM_ENTRIES_ABOVE} and the SMC tail at 512 a refused "
        "ReadData stored nothing and GetStatus 0x8001 moved no index",
    )
    await _write_word(dut_csr, model, SMC_TAIL, start[SMC_TAIL])
    await _write_word(dut_csr, model, SMC_NUM_ENTRIES, start[SMC_NUM_ENTRIES])
    await _write_word(dut_csr, model, SEP_PARK_SLOT, SEP_SLOT_FILL)
    await _write_word(dut_csr, model, SEP_HEAD, BAD_INDEX)
    await ack(PHASE_SEP_HEAD)

    await phase(PHASE_SEP_TAIL)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-SEP-HEAD",
        "with the SEP head at 512 GetStatus 0x8000 moved no index",
    )
    await _write_word(dut_csr, model, SEP_HEAD, SEP_PARK_INDEX)
    await _write_word(dut_csr, model, SEP_TAIL, BAD_INDEX)
    await ack(PHASE_SEP_TAIL)

    await phase(PHASE_SEP_READ)
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-SEP-TAIL",
        "with the SEP tail at 512 GetStatus 0x8000 moved no index",
    )
    await _write_word(dut_csr, model, SEP_TAIL, SEP_PARK_INDEX)
    await _write_word(dut_csr, model, SEP_HEAD, SEP_PARK_INDEX + 1)
    # The controller compares GetStatus 0x8000 with its shadow copy, which must hold the same entry.
    await bfm_csr.write(
        "SHADOW_ENTRY", SHADOW_BASE + SHADOW_ENTRIES_OFFSET + 4 * SEP_PARK_INDEX, SEP_SLOT_FILL
    )
    await bfm_csr.write("SHADOW_TAIL", SHADOW_BASE + SHADOW_TAIL_OFFSET, SEP_PARK_INDEX)
    await bfm_csr.write("SHADOW_HEAD", SHADOW_BASE + SHADOW_HEAD_OFFSET, SEP_PARK_INDEX + 1)
    await ack(PHASE_SEP_READ)

    await phase(PHASE_RESTORED)
    # Reading the one entry advances the SEP tail to the head.
    model[SEP_TAIL] = SEP_PARK_INDEX + 1
    await _check_rings(
        dut_csr,
        model,
        "CHK-RING-INDEX-SEP-READ",
        f"with the SEP tail at {SEP_PARK_INDEX:#x} and the SEP head at {SEP_PARK_INDEX + 1:#x} "
        f"GetStatus 0x8000 read the slot holding {SEP_SLOT_FILL:#x} and moved the SEP tail to "
        "the head",
    )
    for index in (SEP_HEAD, SEP_TAIL, SEP_PARK_SLOT):
        await _write_word(dut_csr, model, index, start[index])
    if model != start:
        raise AssertionError(f"{CASE}: the restored model differs from the first-phase rings")
    await ack(PHASE_RESTORED)

    result = await await_occp_verdict(harness, dut_csr, bfm_csr, case=CASE, consoles=consoles)
    summary = await result.bfm_csr.read("CTRL_SUMMARY", SCRATCH_PHASE)
    if summary != SUMMARY:
        raise AssertionError(f"{CASE}: controller summary {summary:#010x}, want {SUMMARY:#010x}")
    cocotb.log.info(
        "CHK-RING-INDEX-RESTORED: with both headers restored the next refusal wrote its two "
        "entries to the SMC ring and the SEP ring read empty (controller summary %#010x)",
        summary,
    )
    cocotb.log.info("%s PASS", CASE)
