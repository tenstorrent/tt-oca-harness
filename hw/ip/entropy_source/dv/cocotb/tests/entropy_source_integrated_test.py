# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Integrated entropy-source datapath, CSR, and interrupt scenarios.

The DUT generates its own stream from the seeded noise lanes. The health tests reset to
enabled, and `configure_fast_path` disables them unless a case enables them. Cases that need
a known stream hold noise lanes at a constant (stuck0/stuck1 lane modes); nothing inside the
DUT is forced except the FIFO pointer fault hook and the FIFO parity deposit.
"""

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from entropy_source_base_test import (
    ALL_LANES,
    CLK_PERIOD_NS,
    ROSC_SAMPLE_PERIOD_NS,
    EntropySourceTb,
    chk,
    random_seed,
    reg_bit,
    reg_field,
    reg_pack,
)
from entropy_source_base_test import ctrl as control
from entropy_source_scenarios import (
    STUCK1_WORD,
    bypass_words,
    count_high,
    record_health_words,
    reset_dut,
    wait_boot,
)
from models.entropy_conditioning_model import EntropyBiwModel

INTR = reg.ENTROPY_SOURCE_INTR_STATUS_REG_FIELDS
CTRL = reg.ENTROPY_SOURCE_CTRL_REG_FIELDS
HT_CTRL = reg.ENTROPY_SOURCE_HEALTH_TEST_CTRL_REG_FIELDS
HT_STATUS = reg.ENTROPY_SOURCE_HEALTH_TEST_STATUS_REG_FIELDS
LANE_STATUS = reg.ENTROPY_SOURCE_GENERATOR_0_HEALTH_STATUS_REG_FIELDS
FIFO_ON = reg_pack(reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS, ENABLE=1)
FIFO_OFF = reg_pack(reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS, ENABLE=0)
REPETITION = reg_bit(HT_CTRL, "ENABLE") & 1
TOTAL_FAILS = range(reg.REPCNT_TOTAL_FAILS_REG_ADDR, reg.MARKOV_LO_TOTAL_FAILS_REG_ADDR + 4, 4)
LANE_STATUS_ADDRS = range(
    reg.GENERATOR_0_HEALTH_STATUS_REG_ADDR, reg.GENERATOR_11_HEALTH_STATUS_REG_ADDR + 4, 4
)
# The bypassed decorrelator chain is 29 stages and the sampler adds a metastable flop and a
# two-stage synchroniser (architecture.adoc, Noise Generation and Decorrelation); a constant
# lane reaches every byte bit within this many clk_i cycles.
FLUSH_CYCLES = 64
# DEBUG_CTRL.SELECT_SIGNAL: sample clocks are selections [27:16]; selection 12 is unlisted and
# drives the divider input low (entropy_source.rdl, DEBUG_CTRL).
SAMPLE_CLOCK_SELECT = 16
UNLISTED_SELECT = 12
# DECORRELATOR_MASK values for the bit-order legs of the bypass packing case. A stuck-1 lane byte
# reads as the mask (architecture.adoc, Noise Generation and Decorrelation). Across these masks
# every byte bit has its own non-zero on/off pattern, so moving, merging or dropping any bit
# inside a byte changes a leg's words.
BIT_ORDER_MASKS = (0x0F, 0x33, 0x55, 0x80)


def _fifo_level(status: int) -> int:
    return reg_field(reg.ENTROPY_SOURCE_FIFO_STATUS_REG_FIELDS, "LEVEL", status)


def _fifo_wptr(status: int) -> int:
    return reg_field(reg.ENTROPY_SOURCE_FIFO_STATUS_REG_FIELDS, "WPTR", status)


def _fifo_rptr(status: int) -> int:
    return reg_field(reg.ENTROPY_SOURCE_FIFO_STATUS_REG_FIELDS, "RPTR", status)


FIFO_DEPTH = _fifo_rptr(-1) + 1
LANE_COUNT = ALL_LANES.bit_length()


async def _wait_fifo_level(
    tb: EntropySourceTb,
    minimum: int,
    cycles: int = 5000,
    address: int = reg.FIFO_STATUS_REG_ADDR,
) -> int:
    for _ in range(cycles):
        status = await tb.seq.read(address)
        if _fifo_level(status) >= minimum:
            return status
        await ClockCycles(tb.dut.clk, 1)
    raise AssertionError(f"integrated FIFO at 0x{address:x} did not reach level {minimum}")


async def _wait_status_bit(
    tb: EntropySourceTb,
    mask: int,
    name: str,
    contract: str,
    cycles: int = 5000,
    address: int = reg.INTR_STATUS_REG_ADDR,
) -> int:
    """Poll a status register until a bit of mask sets; CHK-<name> grades it within the bound."""
    status = 0
    polls = 0
    for polls in range(1, cycles + 1):
        status = await tb.seq.read(address)
        if status & mask:
            break
        await ClockCycles(tb.dut.clk, 1)
    chk(
        name,
        bool(status & mask),
        contract,
        address=f"0x{address:x}",
        status=f"0x{status:08x}",
        mask=f"0x{mask:08x}",
        polls=polls,
        max_polls=cycles,
    )
    return status


async def _count_transitions(tb: EntropySourceTb, signal, cycles: int) -> int:
    count = 0
    previous = None
    for _ in range(cycles):
        await RisingEdge(tb.dut.clk)
        await ReadOnly()
        current = int(signal.value)
        count += previous is not None and current != previous
        previous = current
    await FallingEdge(tb.dut.clk)
    return count


async def _record_pushes(tb: EntropySourceTb, words: list[int]) -> None:
    """Record each word the stream port carries into the FIFO write, in push order."""
    while True:
        await RisingEdge(tb.dut.clk)
        await ReadOnly()
        if int(tb.dut.entropy_stream_valid.value):
            words.append(int(tb.dut.entropy_stream_data.value))


async def _drain(tb: EntropySourceTb) -> None:
    while _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR)):
        await tb.seq.read(reg.FIFO_RDATA_REG_ADDR)


async def _health_csrs(tb: EntropySourceTb) -> dict:
    return {
        "status": await tb.seq.read(reg.HEALTH_TEST_STATUS_REG_ADDR),
        "intr": await tb.seq.read(reg.INTR_STATUS_REG_ADDR),
        "rep_count": await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR),
        "total_fails": [await tb.seq.read(address) for address in TOTAL_FAILS],
    }


@cocotb.test()
async def test_integrated_entropy_stream_and_fifo_csr(dut):
    """The DUT stream is live, the FIFO holds its first 64 port words in push order, a later
    push overflows, and FIFO_RDATA reads pop."""
    tb = EntropySourceTb(dut, "integrated_entropy_stream_and_fifo_csr")
    await tb.start(disable_dut=False)
    await tb.configure_fast_path(fifo_enable=False)
    overflow = reg_bit(INTR, "FIFO_OVERFLOW")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, overflow)
    await wait_boot(tb)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, overflow)
    before = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_before = int(dut.irq.value)

    pushes: list[int] = []
    cocotb.start_soon(_record_pushes(tb, pushes))
    await ClockCycles(dut.clk, 200)
    live = pushes[:]
    chk(
        "STREAM-LIVE",
        len(live) >= 4 and len(set(live)) > 1,
        "the booted DUT pushes at least 4 stream words in 200 cycles, not all equal",
        pushes=len(live),
        distinct=len(set(live)),
    )

    first = len(pushes)
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_ON)
    last = len(pushes)
    # The flags are read before LEVEL, so a sample with LEVEL below 64 precedes any overflow.
    filling: list[tuple[int, int, int]] = []
    for _ in range(5000):
        flag = await tb.seq.read(reg.INTR_STATUS_REG_ADDR) & overflow
        irq = int(dut.irq.value)
        level = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
        if level >= FIFO_DEPTH:
            break
        filling.append((level, flag, irq))
    else:
        raise AssertionError(f"the FIFO did not fill: last level {level}")
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_OFF)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    chk(
        "FIFO-OVERFLOW",
        not before & overflow
        and irq_before == 0
        and any(level > 0 for level, _, _ in filling)
        and not any(flag or line for _, flag, line in filling)
        and status & overflow
        and irq == 1,
        "a push into the full FIFO sets INTR_STATUS.FIFO_OVERFLOW and irq; both clear before "
        "the fill and in every sample while LEVEL is below 64 (entropy_source.rdl:129)",
        fill_samples=len(filling),
        last_fill_level=filling[-1][0] if filling else None,
        irq_before=irq_before,
        before=f"0x{before:08x}",
        after=f"0x{status:08x}",
        irq=irq,
    )

    status = await tb.seq.read(reg.FIFO_STATUS_REG_ADDR)
    level_before = _fifo_level(status)
    rptr_before = _fifo_rptr(status)
    words = [await tb.seq.read(reg.FIFO_RDATA_REG_ADDR) for _ in range(4)]
    status = await tb.seq.read(reg.FIFO_STATUS_REG_ADDR)
    chk(
        "FIFO-POP",
        level_before == FIFO_DEPTH
        and _fifo_level(status) == level_before - 4
        and _fifo_rptr(status) == (rptr_before + 4) % FIFO_DEPTH,
        "four FIFO_RDATA reads of the full FIFO lower LEVEL by 4 and advance RPTR by 4",
        level=f"{level_before}->{_fifo_level(status)}",
        rptr=f"{rptr_before}->{_fifo_rptr(status)}",
    )
    words += [await tb.seq.read(reg.FIFO_RDATA_REG_ADDR) for _ in range(FIFO_DEPTH - 4)]
    offsets = [
        offset for offset in range(first, last + 1) if pushes[offset : offset + FIFO_DEPTH] == words
    ]
    chk(
        "FIFO-ORDER",
        bool(offsets),
        "the FIFO words equal the first port words after the FIFO_CTRL.ENABLE write, in order",
        enable_window=f"{first}..{last}",
        offsets=offsets,
        head=f"0x{words[0]:08x}",
    )


@cocotb.test()
async def test_integrated_bypass_fifo_byte_order(dut):
    """Compressor bypass writes word 0, 1, 2 with generator 4n+k in bits [8k+7:8k] of word n.

    In placement leg b, lane g holds a constant equal to bit b of g + 1 with an all-ones byte
    mask, so every lane carries a distinct non-zero 4-bit code over those legs and any byte or
    word permutation, or a byte tied to 0, changes a leg's words. In the bit-order legs every
    lane is stuck at 1 and its byte reads as one of BIT_ORDER_MASKS.
    """
    tb = EntropySourceTb(dut, "integrated_bypass_fifo_byte_order")
    await tb.start(disable_dut=False)
    all_ones = reg_field(reg.ENTROPY_SOURCE_DECORRELATOR_MASK_REG_FIELDS, "ENTROPY_BYTE_MASK", -1)
    legs = [([((lane + 1) >> bit) & 1 for lane in range(LANE_COUNT)], all_ones) for bit in range(4)]
    legs += [([1] * LANE_COUNT, mask) for mask in BIT_ORDER_MASKS]
    for leg, (stuck, mask) in enumerate(legs):
        tb.set_noise([f"stuck{value}" for value in stuck])
        expected = EntropyBiwModel.bypass_words_from_lanes([mask * value for value in stuck])
        ctrl = await tb.configure_fast_path(fifo_enable=False, module_enable=False)
        await tb.seq.write(
            reg.DECORRELATOR_MASK_REG_ADDR,
            reg_pack(reg.ENTROPY_SOURCE_DECORRELATOR_MASK_REG_FIELDS, ENTROPY_BYTE_MASK=mask),
        )
        await ClockCycles(dut.clk, FLUSH_CYCLES)
        await _drain(tb)
        await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_ON)
        await tb.seq.write(reg.CTRL_REG_ADDR, ctrl | reg_bit(CTRL, "MODULE_ENABLE"))
        await _wait_fifo_level(tb, 6)
        await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_OFF)
        observed = [await tb.seq.read(reg.FIFO_RDATA_REG_ADDR) for _ in range(6)]
        chk(
            "BYPASS-PACK",
            observed == expected * 2,
            f"leg {leg}: words 0, 1, 2 carry generators 4n..4n+3 in bytes 0..3, bit for bit",
            flush_cycles=FLUSH_CYCLES,
            byte_mask=f"0x{mask:02x}",
            stuck=stuck,
            expected=[f"0x{word:08x}" for word in expected],
            observed=[f"0x{word:08x}" for word in observed],
        )


@cocotb.test()
async def test_integrated_fifo_enable_and_underflow_irq(dut):
    """FIFO_CTRL.ENABLE gates only the FIFO write; an empty read sets FIFO_UNDERFLOW."""
    tb = EntropySourceTb(dut, "integrated_fifo_enable_and_underflow_irq")
    await tb.start(disable_dut=False)
    await tb.configure_fast_path(fifo_enable=False)
    await wait_boot(tb)

    pushes = await count_high(tb, dut.entropy_stream_valid, 64)
    level = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
    chk(
        "FIFO-WRITE-GATE-CLOSED",
        pushes > 0 and level == 0,
        "with FIFO_CTRL.ENABLE=0 the stream keeps pushing and LEVEL stays 0",
        stream_pushes=pushes,
        level=level,
    )

    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_ON)
    await _wait_fifo_level(tb, 4)
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_OFF)
    frozen = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
    pushes = await count_high(tb, dut.entropy_stream_valid, 64)
    level = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
    chk(
        "FIFO-WRITE-GATE-REOPEN",
        frozen >= 4 and pushes > 0 and level == frozen,
        "ENABLE=1 fills the FIFO; ENABLE=0 again freezes LEVEL while the stream pushes",
        filled=frozen,
        stream_pushes=pushes,
        level=level,
    )

    await _drain(tb)
    underflow = reg_bit(INTR, "FIFO_UNDERFLOW")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, underflow)
    before = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_before = int(dut.irq.value)
    await tb.seq.read(reg.FIFO_RDATA_REG_ADDR)
    await ClockCycles(dut.clk, 2)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    chk(
        "FIFO-UNDERFLOW",
        not before & underflow and irq_before == 0 and bool(status & underflow) and irq == 1,
        "a FIFO_RDATA read of the empty FIFO sets INTR_STATUS.FIFO_UNDERFLOW and irq; both "
        "clear before",
        before=f"0x{before:08x}",
        irq_before=irq_before,
        intr=f"0x{status:08x}",
        irq=irq,
    )
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, underflow)
    await ClockCycles(dut.clk, 2)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    chk(
        "FIFO-UNDERFLOW-W1C",
        not status & underflow and irq == 0,
        "writing 1 to FIFO_UNDERFLOW clears it and irq",
        intr=f"0x{status:08x}",
        irq=irq,
    )


@cocotb.test()
async def test_integrated_fifo_access_gate(dut):
    """fifo_access_en_i low: zero reads without a pop, no capture and no overflow, head word
    kept.

    Full FIFOs grade the read data mux, the pop gates and the push gates through the
    overflow bits. FIFOs that hold room grade the push gates through LEVEL and WPTR with
    capture enabled. An empty main FIFO grades its pop gate through FIFO_UNDERFLOW. The
    held head of each FIFO reads back after the gate opens; a head that is not 0/1 fails.
    The generator stream is the DUT's own, from the seeded noise lanes; nothing is forced.
    """
    tb = EntropySourceTb(dut, "integrated_fifo_access_gate")
    await tb.start(disable_dut=False)
    await tb.configure_fast_path()
    await wait_boot(tb)
    fifos = {
        "main": (reg.FIFO_STATUS_REG_ADDR, reg.FIFO_RDATA_REG_ADDR, reg.FIFO_CTRL_REG_ADDR),
        "biw": (reg.BIW_OBS_STATUS_REG_ADDR, reg.BIW_OBS_RDATA_REG_ADDR, reg.BIW_OBS_CTRL_REG_ADDR),
        "noise": (
            reg.NOISE_OBS_STATUS_REG_ADDR,
            reg.NOISE_OBS_RDATA_REG_ADDR,
            reg.NOISE_OBS_CTRL_REG_ADDR,
        ),
    }
    heads = {
        "main": dut.u_dut.fifo_rdata,
        "biw": dut.u_dut.biw_obs_rdata,
        "noise": dut.u_dut.noise_obs_rdata,
    }
    capture = {
        "main": reg_bit(reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS, "ENABLE"),
        "biw": reg_bit(reg.ENTROPY_SOURCE_BIW_OBS_CTRL_REG_FIELDS, "RAW_ENABLE"),
        "noise": reg_bit(reg.ENTROPY_SOURCE_NOISE_OBS_CTRL_REG_FIELDS, "RAW_ENABLE"),
    }
    intr = reg.ENTROPY_SOURCE_INTR_STATUS_REG_FIELDS
    overflows = (
        reg_bit(intr, "FIFO_OVERFLOW")
        | reg_bit(intr, "BIW_OBS_OVERFLOW")
        | reg_bit(intr, "NOISE_OBS_OVERFLOW")
    )
    underflow = reg_bit(intr, "FIFO_UNDERFLOW")
    depth = _fifo_rptr(-1) + 1

    async def set_capture(on: bool) -> None:
        for name, (_, _, ctrl) in fifos.items():
            await tb.seq.write(ctrl, capture[name] if on else 0)
            assert await tb.seq.read(ctrl) & capture[name] == (capture[name] if on else 0), name

    async def statuses() -> dict[str, int]:
        return {name: await tb.seq.read(st) for name, (st, _, _) in fifos.items()}

    async def closed_attempts(cycles: int) -> dict[str, int]:
        # Passive monitor reads of the pre-gate push strobes; a closed gate hides their effect.
        counts = dict.fromkeys(fifos, 0)
        for _ in range(cycles):
            await ClockCycles(dut.clk, 1)
            counts["main"] += int(dut.entropy_stream_valid.value)
            counts["biw"] += int(dut.u_dut.entropy_stream_valid.value) & int(
                dut.dut_boot_phase_done.value
            )
            counts["noise"] += int(dut.u_dut.noise_obs_word_push.value)
        assert all(counts.values()), f"a FIFO saw no push attempt while closed: {counts}"
        return counts

    await set_capture(True)
    for name, (status_addr, rdata_addr, _) in fifos.items():
        await _wait_fifo_level(tb, depth, cycles=50000, address=status_addr)
        # A zero head would make the closed-gate zero read below unable to fail: pop it and
        # let the FIFO refill until the head is non-zero.
        for _ in range(16):
            assert heads[name].value.is_resolvable, f"{name}: FIFO head is not 0/1"
            if int(heads[name].value):
                break
            await tb.seq.read(rdata_addr)
            await _wait_fifo_level(tb, depth, cycles=50000, address=status_addr)
    # Control: with access enabled, every full FIFO reports its overflow again.
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, overflows)
    await _wait_status_bit(
        tb,
        reg_bit(intr, "NOISE_OBS_OVERFLOW"),
        "FIFO-GATE-OVERFLOW-CONTROL",
        "with FIFO access enabled a full NOISE_OBS FIFO sets INTR_STATUS.NOISE_OBS_OVERFLOW",
        cycles=50000,
    )
    assert (await tb.seq.read(reg.INTR_STATUS_REG_ADDR)) & overflows == overflows

    for name, head in heads.items():
        assert head.value.is_resolvable, f"{name}: FIFO head is not 0/1: {head.value}"
    held = {name: int(head.value) for name, head in heads.items()}
    assert all(held.values()), f"a held FIFO head is 0, so a zero read cannot fail: {held}"
    dut.dut_fifo_access_en.value = 0
    await ClockCycles(dut.clk, 2)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, overflows)
    before = await statuses()
    assert all(_fifo_level(st) == depth for st in before.values()), before
    refused = {
        name: [await tb.seq.read(rd) for _ in range(3)] for name, (_, rd, _) in fifos.items()
    }
    attempts = await closed_attempts(2000)
    after = await statuses()
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)

    dut.dut_fifo_access_en.value = 1
    await ClockCycles(dut.clk, 2)
    reopened = {}
    rptrs = {}
    for name, (status_addr, rdata_addr, _) in fifos.items():
        reopened[name] = await tb.seq.read(rdata_addr)
        st = await tb.seq.read(status_addr)
        rptrs[name] = (_fifo_rptr(after[name]), _fifo_rptr(st))
        # Guard: the next word differs from the held word, so a read of the wrong entry fails.
        assert heads[name].value.is_resolvable, f"{name}: next head is not 0/1"
        assert int(heads[name].value) != held[name], f"{name}: next word equals held word"
    chk(
        "FIFO-GATE-FULL",
        all(words == [0, 0, 0] for words in refused.values())
        and after == before
        and not status & (overflows | underflow)
        and reopened == held
        and all(new == (old + 1) % depth for old, new in rptrs.values()),
        "with FIFO access disabled each full FIFO reads 0, its STATUS does not move and no "
        "overflow or underflow sets while its push is attempted; once access is enabled the "
        "held head word reads back and the read pointer advances by 1",
        refused={name: [hex(w) for w in words] for name, words in refused.items()},
        status_before={name: hex(st) for name, st in before.items()},
        status_after={name: hex(st) for name, st in after.items()},
        intr=f"0x{status:08x}",
        held={name: hex(word) for name, word in held.items()},
        reopened={name: hex(word) for name, word in reopened.items()},
        rptr=rptrs,
        closed_push_attempts=attempts,
    )

    # FIFOs with room and capture enabled: a closed gate captures nothing.
    await set_capture(False)
    for _, rdata_addr, _ in fifos.values():
        for _ in range(4):
            await tb.seq.read(rdata_addr)
    dut.dut_fifo_access_en.value = 0
    await ClockCycles(dut.clk, 2)
    before = await statuses()
    assert all(0 < _fifo_level(st) < depth for st in before.values()), before
    await set_capture(True)
    attempts = await closed_attempts(2000)
    after = await statuses()
    # Control: the same FIFOs capture once access is enabled again.
    dut.dut_fifo_access_en.value = 1
    levels = {}
    for name, (status_addr, _, _) in fifos.items():
        st = await _wait_fifo_level(
            tb, _fifo_level(before[name]) + 1, cycles=50000, address=status_addr
        )
        levels[name] = (_fifo_level(before[name]), _fifo_level(st))
    chk(
        "FIFO-GATE-NO-CAPTURE",
        after == before and all(new > old for old, new in levels.values()),
        "with FIFO access disabled a FIFO with room and capture enabled captures nothing while "
        "its push is attempted, and captures once access is enabled",
        status_before={name: hex(st) for name, st in before.items()},
        status_after={name: hex(st) for name, st in after.items()},
        levels_enabled=levels,
        closed_push_attempts=attempts,
    )

    # NOISE_OBS_CTRL.FLUSH discards the buffered raw-noise words.
    await set_capture(False)
    noise_status, _, noise_ctrl = fifos["noise"]
    level = _fifo_level(await tb.seq.read(noise_status))
    await tb.seq.write(noise_ctrl, reg_bit(reg.ENTROPY_SOURCE_NOISE_OBS_CTRL_REG_FIELDS, "FLUSH"))
    flushed = _fifo_level(await tb.seq.read(noise_status))
    chk(
        "FIFO-NOISE-FLUSH",
        level > 0 and flushed == 0,
        "writing 1 to NOISE_OBS_CTRL.FLUSH discards every buffered NOISE_OBS word "
        "(entropy_source.rdl:1040)",
        level=f"{level}->{flushed}",
    )

    # An empty main FIFO: a read pops (underflow) with access enabled, not with it disabled.
    while _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR)):
        await tb.seq.read(reg.FIFO_RDATA_REG_ADDR)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, underflow)
    await tb.seq.read(reg.FIFO_RDATA_REG_ADDR)
    open_status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, underflow)
    cleared = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    dut.dut_fifo_access_en.value = 0
    await ClockCycles(dut.clk, 2)
    closed_word = await tb.seq.read(reg.FIFO_RDATA_REG_ADDR)
    closed_status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    chk(
        "FIFO-GATE-EMPTY",
        open_status & underflow and not cleared & underflow and not closed_status & underflow,
        "a read of the empty main FIFO sets INTR_STATUS.FIFO_UNDERFLOW with access enabled, "
        "and does not set it with access disabled; clear before the closed read",
        open_intr=f"0x{open_status:08x}",
        cleared_intr=f"0x{cleared:08x}",
        closed_intr=f"0x{closed_status:08x}",
        closed_word_not_graded=f"0x{closed_word:08x}",
    )


@cocotb.test()
async def test_integrated_fifo_pointer_fault_irq(dut):
    tb = EntropySourceTb(dut, "integrated_fifo_pointer_fault_irq")
    await tb.start(disable_dut=False)
    await tb.configure_fast_path()
    await _wait_fifo_level(tb, 4)
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_OFF)
    live_level = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_ON)
    await ClockCycles(dut.clk, 32)
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_OFF)
    live_level_after = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
    fifo_error = reg_bit(INTR, "FIFO_ERROR")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, fifo_error)
    before = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_before = int(dut.irq.value)

    dut.fifo_pointer_fault_inject.value = 1
    await ClockCycles(dut.clk, 3)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    chk(
        "FIFO-PTR-FAULT",
        not before & fifo_error and irq_before == 0 and status & fifo_error and irq == 1,
        "a forced pointer-error detect in the output FIFO sets INTR_STATUS.FIFO_ERROR and irq; "
        "both clear before (architecture.adoc:191-192; entropy_fifo.sv pointer_error_o and "
        "security_alert_o)",
        irq_before=irq_before,
        before=f"0x{before:08x}",
        after=f"0x{status:08x}",
        irq=irq,
    )
    level = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_ON)
    enable = reg_field(
        reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS,
        "ENABLE",
        await tb.seq.read(reg.FIFO_CTRL_REG_ADDR),
    )
    await ClockCycles(dut.clk, 32)
    level_after = _fifo_level(await tb.seq.read(reg.FIFO_STATUS_REG_ADDR))
    chk(
        "FIFO-PTR-FAULT-WRITE",
        live_level_after > live_level and enable == 1 and level_after == level,
        "FIFO_STATUS.LEVEL (the main FIFO word count, entropy_source.rdl FIFO_STATUS) stays "
        "unchanged over 32 cycles with ENABLE=1 after the pointer fault, and rises over the "
        "same window before it (entropy_fifo.sv pointer_error_o: pushes and pops are blocked "
        "while set)",
        control=f"{live_level}->{live_level_after}",
        enable=enable,
        level=f"{level}->{level_after}",
    )

    dut.fifo_pointer_fault_inject.value = 0
    await reset_dut(tb)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    chk(
        "FIFO-PTR-FAULT-RESET",
        not status & fifo_error and irq == 0,
        "rst_ni returns INTR_STATUS.FIFO_ERROR to its reset value 0 and clears irq",
        intr=f"0x{status:08x}",
        irq=irq,
    )


@cocotb.test()
async def test_integrated_fifo_parity_fault_irq(dut):
    tb = EntropySourceTb(dut, "integrated_fifo_parity_fault_irq")
    await tb.start(disable_dut=False)
    await tb.configure_fast_path()
    status = await _wait_fifo_level(tb, 4)
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_OFF)
    fifo_error = reg_bit(INTR, "FIFO_ERROR")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, fifo_error)

    read_pointer = _fifo_rptr(status)
    before = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    chk(
        "FIFO-PARITY-CLEAR-BEFORE",
        not before & fifo_error,
        "INTR_STATUS.FIFO_ERROR is clear before the parity corruption",
        intr=f"0x{before:08x}",
    )
    irq_before = int(dut.irq.value)
    entry = dut.u_dut.u_entropy_fifo.mem[read_pointer]
    entry.value = int(entry.value) ^ (1 << 32)
    await ClockCycles(dut.clk, 3)
    before_read = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    cocotb.log.info(
        "OBS-FIFO-PARITY-READ-TRIGGER: INTR_STATUS=0x%08x with the corrupted head word unread; "
        'architecture.adoc:147 states "parity verification on reads"',
        before_read,
    )
    await tb.seq.read(reg.FIFO_RDATA_REG_ADDR)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    chk(
        "FIFO-PARITY",
        not before & fifo_error and irq_before == 0 and bool(status & fifo_error) and irq == 1,
        "a parity error in the FIFO head entry sets INTR_STATUS.FIFO_ERROR and irq; "
        "both clear before the corruption",
        irq_before=irq_before,
        rptr=read_pointer,
        before=f"0x{before:08x}",
        intr=f"0x{status:08x}",
        irq=irq,
    )


@cocotb.test()
async def test_integrated_health_failure_counters_and_irq(dut):
    """A constant stream fails the 32-bit repetition test once HEALTH_TEST_CTRL enables it.

    All lanes hold 1, so the bypassed decorrelators give 0xFF bytes and the BIW word is
    0xFF*0xFF+0xFF in GF(2^8) = 0xECECECEC (architecture.adoc, Decorrelation and BIW Mixing).
    The 32-bit tests see the stream without the boot gate, so no boot is needed.
    """
    tb = EntropySourceTb(dut, "integrated_health_failure_counters_and_irq")
    await tb.start(disable_dut=False)
    limit = 8
    reset_limit = reg_field(
        HT_CTRL, "REPETITION_LIMIT", reg.ENTROPY_SOURCE_HEALTH_TEST_CTRL_REG_DEFAULT
    )
    # One 32-bit health-test sample every SAMPLE_CLK_DIV+1 clk_i cycles (architecture.adoc,
    # Decorrelation and BIW Mixing). The spacing lets REPETITION_TEST_COUNT be read within
    # two samples of the failure.
    decorrelator_div = 15
    health_irq = reg_bit(INTR, "HEALTH_TEST_FAILED")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, health_irq)
    await tb.seq.write(reg.ALERT_THRESHOLD_REG_ADDR, 0)
    tb.set_noise("stuck1")
    await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        repetition_limit=limit,
        decorrelator_div=decorrelator_div,
    )

    await ClockCycles(dut.clk, FLUSH_CYCLES)
    words: list[int] = []
    cocotb.start_soon(record_health_words(dut, words))
    off_pushes = await count_high(
        tb, dut.u_dut.entropy_stream_valid, (4 * limit + 1) * (decorrelator_div + 1)
    )
    off = await _health_csrs(tb)
    irq = int(dut.irq.value)
    chk(
        "HT-REP-DISABLED",
        off_pushes >= 4 * limit
        and not off["status"]
        and not off["intr"] & health_irq
        and not any(off["total_fails"])
        and irq == 0,
        "with HEALTH_TEST_CTRL.ENABLE=0 the constant stream, at least 4 times the repetition "
        "limit in words, sets no failure",
        stream_words=off_pushes,
        status=off["status"],
        intr=f"0x{off['intr']:08x}",
        total_fails=off["total_fails"],
        irq=irq,
    )

    ht_ctrl = reg_pack(HT_CTRL, ENABLE=REPETITION, REPETITION_LIMIT=limit)
    await tb.seq.write(reg.HEALTH_TEST_CTRL_REG_ADDR, ht_ctrl)
    readback = await tb.seq.read(reg.HEALTH_TEST_CTRL_REG_ADDR)
    words_at_readback = len(words)
    await _wait_status_bit(
        tb,
        health_irq,
        "HT-REP-INTR",
        "the enabled repetition test on a constant stream sets INTR_STATUS.HEALTH_TEST_FAILED",
    )
    on = await _health_csrs(tb)
    irq = int(dut.irq.value)
    pulses = 0
    for _ in range(2 * (decorrelator_div + 1)):
        await RisingEdge(dut.clk)
        await ReadOnly()
        pulses += int(dut.dut_health_status.value) & 1
    await FallingEdge(dut.clk)
    taken = words[:]
    control(
        "HT-REP-STREAM",
        len(taken) - words_at_readback > limit and set(taken) == {STUCK1_WORD},
        f"every word recorded from the 32-bit health test input, before and after the enable, is "
        f"0x{STUCK1_WORD:08X}, with more than REPETITION_LIMIT words after the enable readback "
        "(architecture.adoc, Decorrelation and BIW Mixing)",
        words_before=words_at_readback,
        words_after=len(taken) - words_at_readback,
        distinct=sorted(f"0x{word:08x}" for word in set(taken)),
    )
    chk(
        "HT-REP-FAIL",
        readback == ht_ctrl
        and on["status"] & 1
        and on["intr"] & health_irq
        and irq == 1
        and pulses
        and limit <= on["rep_count"] <= limit + 2
        and on["total_fails"][0] >= 1,
        "a constant stream fails the repetition test with the programmed REPETITION_LIMIT in "
        "force, not the reset limit (entropy_source.rdl, HEALTH_TEST_CTRL): status bit 0, "
        "HEALTH_TEST_FAILED, irq, a status bit 0 pulse in two samples, "
        "limit <= REPETITION_TEST_COUNT <= limit + 2, REPCNT_TOTAL_FAILS >= 1; the exact "
        "failing sample is not graded here",
        ht_ctrl=f"0x{readback:08x}",
        limit=limit,
        reset_limit=reset_limit,
        status=on["status"],
        intr=f"0x{on['intr']:08x}",
        irq=irq,
        pulses=pulses,
        rep_count=on["rep_count"],
        total_fails=on["total_fails"],
    )

    await tb.seq.write(reg.HEALTH_TEST_CTRL_REG_ADDR, 0)
    disabled = await tb.seq.read(reg.HEALTH_TEST_CTRL_REG_ADDR)
    await ClockCycles(dut.clk, 3)
    latched = await tb.seq.read(reg.HEALTH_TEST_STATUS_REG_ADDR)
    latched_intr = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    await tb.seq.write(reg.HEALTH_TEST_STATUS_REG_ADDR, reg_bit(HT_STATUS, "HEALTH_STATUS"))
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, health_irq)
    await ClockCycles(dut.clk, 3)
    status = await tb.seq.read(reg.HEALTH_TEST_STATUS_REG_ADDR)
    intr = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    chk(
        "HT-REP-CLEAR",
        disabled == 0
        and latched & 1
        and latched_intr & health_irq
        and status == 0
        and not intr & health_irq
        and irq == 0,
        "HEALTH_TEST_STATUS and HEALTH_TEST_FAILED stay set after HEALTH_TEST_CTRL reads back "
        "0, and W1C then clears them and irq",
        ht_ctrl=f"0x{disabled:08x}",
        latched=latched,
        latched_intr=f"0x{latched_intr:08x}",
        status=status,
        intr=f"0x{intr:08x}",
        irq=irq,
    )


@cocotb.test()
async def test_integrated_health_test_off_in_compressor_bypass(dut):
    """The 32-bit tests are clock-gated off in compressor bypass (architecture.adoc,
    introduction), while the bypassed stream keeps pushing three words per decorrelator output."""
    tb = EntropySourceTb(dut, "integrated_health_test_off_in_compressor_bypass")
    await tb.start(disable_dut=False)
    health_irq = reg_bit(INTR, "HEALTH_TEST_FAILED")
    decorrelator_div = 3
    window = 128
    await tb.seq.write(reg.ALERT_THRESHOLD_REG_ADDR, 0)
    clear = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    control(
        "HT-BYPASS-CLEAR-BEFORE",
        not clear & health_irq,
        "HEALTH_TEST_FAILED is clear before the constant stream starts",
        intr=f"0x{clear:08x}",
    )
    limit = 8
    tb.set_noise("stuck1")
    await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        health_enable=reg_field(HT_CTRL, "ENABLE", -1),
        repetition_limit=limit,
        decorrelator_div=decorrelator_div,
    )
    await ClockCycles(dut.clk, FLUSH_CYCLES)
    words: list[int] = []
    cocotb.start_soon(record_health_words(dut, words))
    live_fails = (
        reg.REPCNT_TOTAL_FAILS_REG_ADDR,
        reg.APT_LO_TOTAL_FAILS_REG_ADDR,
        reg.MARKOV_LO_TOTAL_FAILS_REG_ADDR,
    )
    span_before = [await tb.seq.read(address) for address in live_fails]
    await ClockCycles(dut.clk, (limit + 4) * (decorrelator_div + 1))
    span_after = [await tb.seq.read(address) for address in live_fails]
    compressed = words[:]
    repcnt, apt_lo, markov_lo = (f"{old}->{new}" for old, new in zip(span_before, span_after))
    control(
        "HT-BYPASS-STREAM",
        len(compressed) > limit
        and set(compressed) == {STUCK1_WORD}
        and all(new > old for old, new in zip(span_before, span_after)),
        f"with the compressor in use every word recorded from the 32-bit health test input is "
        f"0x{STUCK1_WORD:08X}, more than REPETITION_LIMIT of them (architecture.adoc, "
        "Decorrelation and BIW Mixing), and over the same span the repetition, APT low and "
        "Markov low TOTAL_FAILS each rise: a 4-word window stays below both reset minimums "
        "(entropy_source.rdl APT_PROPORTION_LO, MARKOV_TEST_PROB_THRESHOLDS)",
        repcnt=repcnt,
        apt_lo=apt_lo,
        markov_lo=markov_lo,
        words=len(compressed),
        distinct=sorted(f"0x{word:08x}" for word in set(compressed)),
    )
    await _wait_status_bit(
        tb,
        health_irq,
        "HT-BYPASS-CONTROL",
        "HEALTH_TEST_FAILED is set with the compressor in use",
    )

    ctrl = await tb.seq.read(reg.CTRL_REG_ADDR)
    await tb.seq.write(reg.CTRL_REG_ADDR, ctrl | reg_bit(CTRL, "BYPASS_ENTROPY_COMPRESSOR"))
    await tb.seq.write(reg.HEALTH_TEST_STATUS_REG_ADDR, reg_bit(HT_STATUS, "HEALTH_STATUS"))
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, health_irq)
    before = [await tb.seq.read(address) for address in TOTAL_FAILS]
    # The window is 4 outputs, so this span holds many window wraps.
    pushed: list[int] = []
    cocotb.start_soon(_record_pushes(tb, pushed))
    pushes = await count_high(tb, dut.entropy_stream_valid, window)
    bypassed = pushed[:]
    after = await _health_csrs(tb)
    expected = bypass_words(window, decorrelator_div)
    chk(
        "HT-BYPASS-OFF",
        abs(pushes - expected) <= 3
        and set(bypassed) == {0xFFFFFFFF}
        and after["status"] == 0
        and not after["intr"] & health_irq
        and after["total_fails"] == before,
        "in compressor bypass the constant all-ones stream (architecture.adoc, Decorrelation and "
        "BIW Mixing) raises no 32-bit failure while it pushes 3 words per decorrelator output, "
        "within one output",
        distinct=sorted(f"0x{word:08x}" for word in set(bypassed)),
        decorrelator_div=decorrelator_div,
        window=window,
        expected=expected,
        stream_pushes=pushes,
        status=after["status"],
        intr=f"0x{after['intr']:08x}",
        total_fails=f"{before}->{after['total_fails']}",
    )


@cocotb.test()
async def test_integrated_autotune_failure_irq(dut):
    """A lane held at 0 fails its own repetition test; with AUTOTUNE_ENABLE the lane's detune
    toggles and AUTOTUNE_FAIL rises, without it the detune follows RING_OSC_TUNE.DETUNE."""
    tb = EntropySourceTb(dut, "integrated_autotune_failure_irq")
    await tb.start(disable_dut=False)
    lane = random_seed() % LANE_COUNT
    autotune_irq = reg_bit(INTR, "AUTOTUNE_FAIL")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, autotune_irq)
    await tb.seq.write(reg.ALERT_THRESHOLD_REG_ADDR, 0)
    ctrl = await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        health_enable=REPETITION,
        repetition_limit=reg_field(HT_CTRL, "REPETITION_LIMIT", -1),
        autotune=True,
    )
    readback = await tb.seq.read(reg.CTRL_REG_ADDR)
    edges = tb.count_detune_edges()
    before = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_before = int(dut.irq.value)
    lane_before = await tb.seq.read(LANE_STATUS_ADDRS[lane])
    tb.set_noise({lane: "stuck0"})
    status = await _wait_status_bit(
        tb,
        autotune_irq,
        "AUTOTUNE-INTR",
        "with AUTOTUNE_ENABLE a lane held at 0 sets INTR_STATUS.AUTOTUNE_FAIL",
    )
    irq = int(dut.irq.value)
    lane_status = [await tb.seq.read(address) for address in LANE_STATUS_ADDRS]
    chk(
        "AUTOTUNE-ON",
        readback == ctrl
        and not before & autotune_irq
        and irq_before == 0
        and not lane_before & 1
        and irq == 1
        and lane_status[lane] & 1
        and edges[lane] >= 1,
        "with AUTOTUNE_ENABLE a stuck lane fails its repetition test, its detune toggles and "
        "AUTOTUNE_FAIL and irq rise from clear",
        lane=lane,
        before=f"0x{before:08x}",
        irq_before=irq_before,
        intr=f"0x{status:08x}",
        irq=irq,
        lane_status_before=f"0x{lane_before:02x}",
        lane_status=f"0x{lane_status[lane]:02x}",
        detune_edges=edges[lane],
    )
    cocotb.log.info(
        "INFO-AUTOTUNE-OTHER-LANES: unbiased lanes status=%s detune_edges=%s (not graded)",
        [f"0x{value:02x}" for value in lane_status],
        edges,
    )

    tap = int(dut.dut_rosc_noise_detune.value)
    ctrl &= ~reg_bit(CTRL, "AUTOTUNE_ENABLE")
    await tb.seq.write(reg.CTRL_REG_ADDR, ctrl)
    detune = ~tap & ALL_LANES
    await tb.seq.write(
        reg.RING_OSC_TUNE_REG_ADDR,
        reg_pack(reg.ENTROPY_SOURCE_RING_OSC_TUNE_REG_FIELDS, DETUNE=detune),
    )
    tb.set_noise("unbiased")
    await ClockCycles(dut.clk, FLUSH_CYCLES)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, autotune_irq)
    await tb.seq.write(LANE_STATUS_ADDRS[lane], reg_bit(LANE_STATUS, "STATUS"))
    lane_status = await tb.seq.read(LANE_STATUS_ADDRS[lane])
    chk(
        "AUTOTUNE-LANE-CLEAR",
        lane_status == 0,
        "with the lane on unbiased noise, W1C clears its latched health status",
        lane=lane,
        lane_status=f"0x{lane_status:02x}",
    )
    tb.set_noise({lane: "stuck0"})
    await _wait_status_bit(
        tb,
        1,
        "AUTOTUNE-OFF-LANE-FAIL",
        "without AUTOTUNE_ENABLE the lane held at 0 fails its repetition test again",
        address=LANE_STATUS_ADDRS[lane],
    )
    await ClockCycles(dut.clk, FLUSH_CYCLES)
    readback = await tb.seq.read(reg.CTRL_REG_ADDR)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    lane_status = await tb.seq.read(LANE_STATUS_ADDRS[lane])
    irq = int(dut.irq.value)
    off_tap = int(dut.dut_rosc_noise_detune.value)
    chk(
        "AUTOTUNE-OFF",
        readback == ctrl
        and not status & autotune_irq
        and irq == 0
        and lane_status & 1
        and off_tap == detune,
        "without AUTOTUNE_ENABLE a lane failing after the clear raises no AUTOTUNE_FAIL and "
        "every detune follows RING_OSC_TUNE.DETUNE",
        lane=lane,
        intr=f"0x{status:08x}",
        irq=irq,
        lane_status=f"0x{lane_status:02x}",
        detune=f"0x{detune:03x}",
        tap=f"0x{off_tap:03x}",
    )


async def _poll_sha_status(tb: EntropySourceTb, values: list[int], stop: list[bool]) -> None:
    """Read SHA256_STATUS back to back through the fill until a read shows BUSY, then read it
    as soon as the whitener output count leaves 0, then back to back until stop[0] is set.

    The output phase lasts about one cycle per digest word (whitened_ready_i is tied high in
    entropy_source.sv), so the read during it starts on that edge instead of behind a read
    already in flight.
    """
    busy = reg_bit(reg.ENTROPY_SOURCE_SHA256_STATUS_REG_FIELDS, "BUSY")
    while not stop[0]:
        values.append(await tb.seq.read(reg.SHA256_STATUS_REG_ADDR))
        if values[-1] & busy:
            break
    while not stop[0] and not int(tb.dut.dut_sha_output_count.value):
        await RisingEdge(tb.dut.clk)
    while not stop[0]:
        values.append(await tb.seq.read(reg.SHA256_STATUS_REG_ADDR))


@cocotb.test()
async def test_integrated_sha_status_progress(dut):
    tb = EntropySourceTb(dut, "integrated_sha_status_progress")
    await tb.start(disable_dut=False)
    await tb.configure_fast_path(bypass_compressor=False)
    await wait_boot(tb)

    sha_status = reg.ENTROPY_SOURCE_SHA256_STATUS_REG_FIELDS
    polled = []
    stop = [False]
    poller = cocotb.start_soon(_poll_sha_status(tb, polled, stop))
    input_counts = set()
    output_counts = []
    previous_output = None
    cycles = 10000
    for _ in range(cycles):
        await ClockCycles(dut.clk, 1)
        input_counts.add(int(dut.dut_sha_input_count.value))
        output_count = int(dut.dut_sha_output_count.value)
        if output_count != previous_output:
            output_counts.append(output_count)
            previous_output = output_count
        if 8 in output_counts and output_counts[-1] == 0:
            break
    drained = 8 in output_counts and output_counts[-1] == 0
    stop[0] = True
    await poller

    csr_inputs = [reg_field(sha_status, "INPUT_COUNT", value) for value in polled]
    csr_outputs = [reg_field(sha_status, "OUTPUT_COUNT", value) for value in polled]
    csr_advanced = any(later > earlier for earlier, later in zip(csr_inputs, csr_inputs[1:]))
    csr_busy_reads = sum(bool(value & reg_bit(sha_status, "BUSY")) for value in polled)
    csr_output_counts = sorted({count for count in csr_outputs if 1 <= count <= 8})
    start = output_counts.index(8) if 8 in output_counts else 0
    status = await tb.seq.read(reg.SHA256_STATUS_REG_ADDR)
    chk(
        "SHA-PROGRESS",
        drained
        and max(input_counts) >= 15
        and output_counts[start : start + 9] == list(range(8, -1, -1))
        and csr_advanced
        and csr_busy_reads > 0
        and bool(csr_output_counts)
        and not status & (reg_bit(sha_status, "BUSY") | reg_bit(sha_status, "OUTPUT_COUNT")),
        "the DUT stream fills the 16-word SHA-256 block, so the input count (probe) reaches "
        "15 before the 16th word wraps it, and the whitener output count (probe) walks 8 to 0 "
        f"within {cycles} cycles (architecture.adoc:143, entropy_source.rdl INPUT_COUNT); "
        "SHA256_STATUS read over AXI shows INPUT_COUNT advancing, BUSY set and OUTPUT_COUNT "
        "in 1..8; BUSY and OUTPUT_COUNT read 0 after",
        drained=int(drained),
        max_input_count=max(input_counts),
        output_counts=output_counts[start : start + 9],
        csr_reads=len(polled),
        csr_input_counts=sorted(set(csr_inputs)),
        csr_busy_reads=csr_busy_reads,
        csr_output_counts=csr_output_counts,
        sha256_status=f"0x{status:08x}",
    )


@cocotb.test()
async def test_integrated_debug_monitor_csr_path(dut):
    """signal_monitor follows the DEBUG_CTRL selection and divider.

    Every lane samples the bench sample clock, which makes one transition per half period, and
    lanes 0, 1 and 2 divide it by 2, 4 and 1. The legs observe those three sample clocks with
    SELECT_FREQ_DIV 0, lane 0 also with 3, and unlisted selection 12, which holds the output
    low.
    """
    tb = EntropySourceTb(dut, "integrated_debug_monitor_csr_path")
    await tb.start(disable_dut=False)
    await tb.configure_fast_path()
    debug = reg.ENTROPY_SOURCE_DEBUG_CTRL_REG_FIELDS
    osc_enable = reg.ENTROPY_SOURCE_RING_OSC_ENABLE_REG_FIELDS
    window = 2048
    clock_transitions = window * CLK_PERIOD_NS / (ROSC_SAMPLE_PERIOD_NS / 2)
    lane0_divide = 1
    lane1_divide = 2

    # GENERATOR_i_SAMPLE_CLK_CONFIG.SAMPLE_CLK_DIVIDE=d divides by 2^d; set with the lane off.
    await tb.seq.write(reg.RING_OSC_ENABLE_REG_ADDR, reg_pack(osc_enable, ENABLE=ALL_LANES & ~0b11))
    for lane, lane_divide in enumerate((lane0_divide, lane1_divide)):
        fields = getattr(reg, f"ENTROPY_SOURCE_GENERATOR_{lane}_SAMPLE_CLK_CONFIG_REG_FIELDS")
        await tb.seq.write(
            getattr(reg, f"GENERATOR_{lane}_SAMPLE_CLK_CONFIG_REG_ADDR"),
            reg_pack(fields, SAMPLE_CLK_DIVIDE=lane_divide),
        )
    await tb.seq.write(reg.RING_OSC_ENABLE_REG_ADDR, reg_pack(osc_enable, ENABLE=ALL_LANES))

    legs = (
        ("lane 0 sample clock", SAMPLE_CLOCK_SELECT, 0, lane0_divide),
        ("lane 0 sample clock", SAMPLE_CLOCK_SELECT, 3, lane0_divide),
        ("lane 1 sample clock", SAMPLE_CLOCK_SELECT + 1, 0, lane1_divide),
        ("lane 2 sample clock", SAMPLE_CLOCK_SELECT + 2, 0, 0),
        ("unlisted selection", UNLISTED_SELECT, 0, None),
    )
    for name, select, divider, lane_divide in legs:
        await tb.seq.write(
            reg.DEBUG_CTRL_REG_ADDR,
            reg_pack(debug, SELECT_SIGNAL=select, SELECT_FREQ_DIV=divider),
        )
        if lane_divide is None:
            high = await count_high(tb, dut.signal_monitor, window)
            chk(
                "DEBUG-MONITOR-LOW",
                high == 0,
                f"{name}: signal_monitor reads 0 in every one of {window} clk_i cycles "
                "(entropy_source.rdl DEBUG_CTRL.SELECT_SIGNAL: other selections drive the "
                "divider input low)",
                select=select,
                freq_div=divider,
                high_cycles=high,
            )
            continue
        expected = clock_transitions / (1 << (divider + lane_divide))
        count = await _count_transitions(tb, dut.signal_monitor, window)
        chk(
            "DEBUG-MONITOR",
            abs(count - expected) <= 1,
            f"{name}: signal_monitor transitions in {window} clk_i cycles within 1 of expected",
            select=select,
            freq_div=divider,
            expected=f"{expected:.1f}",
            transitions=count,
        )


@cocotb.test()
async def test_integrated_downsample_rate(dut):
    """In compressor bypass, DOWNSAMPLE_RATE=N keeps every (N+1)th decorrelator output, each
    written as three words; the decorrelator outputs every SAMPLE_CLK_DIV+1 cycles."""
    tb = EntropySourceTb(dut, "integrated_downsample_rate")
    await tb.start(disable_dut=False)
    decorrelator_div = 3
    window = 1024

    for rate in (0, 7):
        await reset_dut(tb)
        await tb.configure_fast_path(
            downsample=rate, fifo_enable=False, decorrelator_div=decorrelator_div
        )
        await wait_boot(tb)
        pushes = await count_high(tb, dut.entropy_stream_valid, window)
        expected = bypass_words(window, decorrelator_div, rate)
        chk(
            "DOWNSAMPLE",
            abs(pushes - expected) <= 3,
            "stream pushes over the window equal 3 words per kept output, within one output",
            rate=rate,
            decorrelator_div=decorrelator_div,
            window=window,
            expected=expected,
            pushes=pushes,
        )


@cocotb.test()
async def test_all_interrupt_test_sources(dut):
    tb = EntropySourceTb(dut, "all_interrupt_test_sources")
    await tb.start()
    every = sum(reg_bit(INTR, field[0]) for field in INTR)
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, every)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    control(
        "INTR-CLEAR-BEFORE",
        status == 0 and irq == 0,
        "with every source enabled no status bit and no irq is set before INTR_TEST",
        status=f"0x{status:08x}",
        irq=irq,
    )

    for field in INTR:
        source = reg_bit(INTR, field[0])
        await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, every & ~source)
        await tb.seq.write(reg.INTR_TEST_REG_ADDR, source)
        await ClockCycles(dut.clk, 2)
        status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
        irq_masked = int(dut.irq.value)
        await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, source)
        await ClockCycles(dut.clk, 2)
        irq = int(dut.irq.value)
        await tb.seq.write(reg.INTR_STATUS_REG_ADDR, source)
        await ClockCycles(dut.clk, 2)
        cleared = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
        irq_cleared = int(dut.irq.value)
        chk(
            "INTR-TEST",
            status == source and irq_masked == 0 and irq == 1 and cleared == 0 and irq_cleared == 0,
            f"{field[0]}: INTR_TEST sets only its status bit; irq stays low while the source is "
            "disabled and every other is enabled, and rises when only it is enabled; W1C clears "
            "the bit and irq",
            set_status=f"0x{status:08x}",
            irq_masked=irq_masked,
            irq=irq,
            cleared_status=f"0x{cleared:08x}",
            irq_after=irq_cleared,
        )
