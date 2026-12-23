# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy FIFO functional and security scenarios."""

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import FallingEdge, ReadOnly, RisingEdge, Timer
from entropy_source_base_test import EntropySourceTb, chk, ctrl, reg_bit
from entropy_source_scenarios import FIFO_DEPTH, fifo_flush, fifo_pop, fifo_push

# 32 data bits and 4 byte parity bits per entry (architecture.adoc:147).
ENTRY_BITS = 36

FIFO_ENABLE = reg_bit(reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS, "ENABLE")
FIFO_ERROR_ENABLE = reg_bit(reg.ENTROPY_SOURCE_INTR_ENABLE_REG_FIELDS, "FIFO_ERROR")
FIFO_ERROR_TEST = reg_bit(reg.ENTROPY_SOURCE_INTR_TEST_REG_FIELDS, "FIFO_ERROR")
FIFO_ERROR_STATUS = reg_bit(reg.ENTROPY_SOURCE_INTR_STATUS_REG_FIELDS, "FIFO_ERROR")

ERROR_REPORT = (
    "raises parity_error_o and the FIFO error output security_alert_o "
    "(entropy_fifo.sv security_alert_o: the OR of parity_error_o and pointer_error_o; architecture.adoc:147, :191-192)"
)


async def _start(dut, name):
    tb = EntropySourceTb(dut, name)
    await tb.start()
    return tb


def _words(words):
    return "[" + ",".join(f"0x{word:08x}" for word in words) + "]"


def _first_diff(observed, expected):
    return next((i for i, (o, e) in enumerate(zip(observed, expected)) if o != e), None)


async def _strobe_and_sample(dut, strobe, flag):
    """Drive strobe high for exactly one cycle from a falling edge and sample flag.

    overflow_o and underflow_o are combinational on the pre-edge FIFO state, so
    flag is sampled with strobe high before the rising edge that acts on it.
    Returns the flag before the strobe and with strobe high.
    """
    await FallingEdge(dut.clk)
    before = int(flag.value)
    strobe.value = 1
    await Timer(1, unit="ns")
    await ReadOnly()
    sampled = int(flag.value)
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    strobe.value = 0
    return before, sampled


async def _pop_on_empty(tb):
    """Pop for exactly one cycle and return underflow_o before the pop and during it."""
    dut = tb.dut
    return await _strobe_and_sample(dut, dut.fifo_pop, dut.fifo_underflow)


@cocotb.test()
async def test_2_1_1_reset_behavior(dut):
    await _start(dut, "fifo_reset")
    level = int(dut.fifo_level.value)
    wptr = int(dut.fifo_wptr.value)
    rptr = int(dut.fifo_rptr.value)
    alert = int(dut.fifo_security_alert.value)
    chk(
        "FIFO-RESET",
        level == 0 and wptr == 0 and rptr == 0 and alert == 0,
        "after the power-up rst_ni the FIFO is empty, both pointers read 0 and "
        "security_alert_o is low (architecture.adoc:217-218, entropy_source.rdl:286, :291, "
        ":296 reset values 0)",
        level=level,
        wptr=wptr,
        rptr=rptr,
        security_alert=alert,
    )


@cocotb.test()
async def test_2_1_2_single_push_operation(dut):
    tb = await _start(dut, "fifo_single_push")
    level_before = int(dut.fifo_level.value)
    await fifo_push(tb, 0xA55A1234)
    level = int(dut.fifo_level.value)
    head = int(dut.fifo_rdata.value)
    chk(
        "FIFO-PUSH",
        level_before == 0 and level == 1 and head == 0xA55A1234,
        "one push into the empty FIFO stores one word at the head (architecture.adoc:147)",
        level_before=level_before,
        level=level,
        head=f"0x{head:08x}",
        expected="0xa55a1234",
    )


@cocotb.test()
async def test_2_1_3_single_pop_operation(dut):
    tb = await _start(dut, "fifo_single_pop")
    await fifo_push(tb, 0x10203040)
    level_before = int(dut.fifo_level.value)
    popped = await fifo_pop(tb)
    level = int(dut.fifo_level.value)
    chk(
        "FIFO-POP",
        level_before == 1 and popped == 0x10203040 and level == 0,
        "a pop returns the stored word and empties a one-word FIFO (architecture.adoc:147)",
        popped=f"0x{popped:08x}",
        expected="0x10203040",
        level_before=level_before,
        level=level,
    )


@cocotb.test()
async def test_2_1_4_fill_and_drain_sequence(dut):
    tb = await _start(dut, "fifo_fill_drain")
    expected = [0x60000000 | i for i in range(FIFO_DEPTH)]
    for word in expected:
        await fifo_push(tb, word)
    full_level = int(dut.fifo_level.value)
    observed = [await fifo_pop(tb) for _ in expected]
    level = int(dut.fifo_level.value)
    chk(
        "FIFO-FILL-DRAIN",
        full_level == FIFO_DEPTH and observed == expected and level == 0,
        f"{FIFO_DEPTH} pushes fill the 64-entry FIFO and drain in order (architecture.adoc:147)",
        full_level=full_level,
        words=len(observed),
        first_diff=_first_diff(observed, expected),
        drained_level=level,
    )


@cocotb.test()
async def test_2_1_5_simultaneous_push_and_pop(dut):
    tb = await _start(dut, "fifo_simultaneous")
    await fifo_push(tb, 0x11111111)
    level_before = int(dut.fifo_level.value)
    head_before = int(dut.fifo_rdata.value)
    dut.fifo_wdata.value = 0x22222222
    dut.fifo_push.value = 1
    dut.fifo_pop.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.fifo_push.value = 0
    dut.fifo_pop.value = 0
    level = int(dut.fifo_level.value)
    head = int(dut.fifo_rdata.value)
    chk(
        "FIFO-SIMUL",
        level_before == 1 and head_before == 0x11111111 and level == 1 and head == 0x22222222,
        "a push and a pop in one cycle keep the level and advance the head (entropy_fifo.sv "
        "push_i and pop_i: ignored only when full, empty, on a pointer error or during clr_i)",
        level=f"{level_before}->{level}",
        head=f"0x{head_before:08x}->0x{head:08x}",
        expected="0x11111111->0x22222222",
    )


@cocotb.test()
async def test_2_2_1_pointer_wraparound(dut):
    tb = await _start(dut, "fifo_wrap")
    expected = list(range(FIFO_DEPTH * 2))
    observed = []
    walk = {"wptr": [], "rptr": []}
    for i in expected:
        await fifo_push(tb, i)
        observed.append(await fifo_pop(tb))
        walk["wptr"].append(int(dut.fifo_wptr.value))
        walk["rptr"].append(int(dut.fifo_rptr.value))
    level = int(dut.fifo_level.value)
    top = {name: max(ptrs) for name, ptrs in walk.items()}
    wraps = {name: sum(b < a for a, b in zip(ptrs, ptrs[1:])) for name, ptrs in walk.items()}
    laps = len(expected) // FIFO_DEPTH
    chk(
        "FIFO-WRAP",
        observed == expected
        and level == 0
        and all(top[name] == FIFO_DEPTH - 1 for name in walk)
        and all(wraps[name] == laps for name in walk)
        and walk["wptr"][-1] == 0
        and walk["rptr"][-1] == 0,
        f"{len(expected)} push/pop pairs walk both pointers of the 64-entry FIFO up to "
        f"{FIFO_DEPTH - 1}, wrap them to 0 {laps} times and keep the words in order "
        "(architecture.adoc:147)",
        pairs=len(observed),
        first_diff=_first_diff(observed, expected),
        level=level,
        max_wptr=top["wptr"],
        max_rptr=top["rptr"],
        wptr_wraps=wraps["wptr"],
        rptr_wraps=wraps["rptr"],
        wptr=walk["wptr"][-1],
        rptr=walk["rptr"][-1],
    )


@cocotb.test()
async def test_2_3_1_overflow_detection(dut):
    tb = await _start(dut, "fifo_overflow")
    expected = list(range(FIFO_DEPTH))
    fill_flags = []
    for word in expected:
        dut.fifo_wdata.value = word
        fill_flags.append(await _strobe_and_sample(dut, dut.fifo_push, dut.fifo_overflow))
    full_level = int(dut.fifo_level.value)
    ctrl(
        "FIFO-FULL",
        full_level == FIFO_DEPTH,
        f"{FIFO_DEPTH} pushes fill the FIFO before the extra push",
        level=full_level,
    )
    dut.fifo_wdata.value = 0xDEADBEEF
    idle, overflow = await _strobe_and_sample(dut, dut.fifo_push, dut.fifo_overflow)
    level = int(dut.fifo_level.value)
    drained = [await fifo_pop(tb) for _ in expected]
    chk(
        "FIFO-OVERFLOW",
        not any(any(flags) for flags in fill_flags)
        and idle == 0
        and overflow == 1
        and level == FIFO_DEPTH
        and drained == expected,
        f"overflow is low before and during each of the {FIFO_DEPTH} fill pushes and with no "
        "push, and a one-cycle push into the full FIFO reports overflow and is discarded: the "
        "level stays full and the drained words are the words pushed before it "
        "(entropy_source.rdl:129 FIFO_OVERFLOW, architecture.adoc:147)",
        fill_pushes=len(fill_flags),
        fill_overflows=sum(any(flags) for flags in fill_flags),
        overflow_before=idle,
        overflow=overflow,
        level=level,
        drained=len(drained),
        first_diff=_first_diff(drained, expected),
    )


@cocotb.test()
async def test_2_3_2_underflow_detection(dut):
    tb = await _start(dut, "fifo_underflow")
    level_before = int(dut.fifo_level.value)
    ctrl("FIFO-EMPTY", level_before == 0, "the FIFO is empty before the pop", level=level_before)
    idle, underflow = await _pop_on_empty(tb)
    chk(
        "FIFO-UNDERFLOW",
        idle == 0 and underflow == 1,
        "underflow is low with no pop, and a one-cycle pop from an empty FIFO reports "
        "underflow (entropy_fifo.sv underflow_o: a pop requested while empty)",
        level_before=level_before,
        underflow_before=idle,
        underflow=underflow,
    )


@cocotb.test()
async def test_2_4_1_data_pattern_tests(dut):
    tb = await _start(dut, "fifo_patterns")
    patterns = [0, 0xFFFFFFFF, 0xAAAAAAAA, 0x55555555, 0x01234567, 0x89ABCDEF]
    patterns += [1 << bit for bit in range(32)]
    patterns += [0xFFFFFFFF ^ (1 << bit) for bit in range(32)]
    observed = []
    for start in range(0, len(patterns), FIFO_DEPTH):
        batch = patterns[start : start + FIFO_DEPTH]
        for word in batch:
            await fifo_push(tb, word)
        observed += [await fifo_pop(tb) for _ in batch]
    chk(
        "FIFO-PATTERNS",
        observed == patterns,
        "all-zero, all-one, alternating, walking-one and walking-zero patterns pass through "
        "unchanged (architecture.adoc:147)",
        words=len(observed),
        first_diff=_first_diff(observed, patterns),
        head=_words(observed[:6]),
    )


@cocotb.test()
async def test_2_5_1_fifo_enable_csr(dut):
    tb = await _start(dut, "fifo_control")
    readbacks = []
    for value in (0, FIFO_ENABLE, 0):
        await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, value)
        readbacks.append(await tb.seq.read(reg.FIFO_CTRL_REG_ADDR) & FIFO_ENABLE)
    chk(
        "FIFO-ENABLE",
        readbacks == [0, FIFO_ENABLE, 0],
        "FIFO_CTRL.ENABLE is sw=rw: each written value 0, 1, 0 reads back "
        "(entropy_source.rdl:267-271)",
        after_clear=readbacks[0],
        after_set=readbacks[1],
        after_clear_again=readbacks[2],
        mask=f"0x{FIFO_ENABLE:x}",
    )


@cocotb.test()
async def test_2_5_2_fifo_pop_advances_head(dut):
    tb = await _start(dut, "fifo_pop_advance")
    for word in (0xA, 0xB, 0xC):
        await fifo_push(tb, word)
    level_before = int(dut.fifo_level.value)
    popped = await fifo_pop(tb)
    level = int(dut.fifo_level.value)
    head = int(dut.fifo_rdata.value)
    chk(
        "FIFO-POP-ADVANCE",
        level_before == 3 and popped == 0xA and level == 2 and head == 0xB,
        "a pop removes the head word and exposes the next one (architecture.adoc:147)",
        level_before=level_before,
        popped=f"0x{popped:x}",
        level=level,
        head=f"0x{head:x}",
    )


@cocotb.test()
async def test_2_6_1_fifo_intr_test_and_error(dut):
    tb = await _start(dut, "fifo_interrupt")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, FIFO_ERROR_ENABLE)
    status_before = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_before = int(dut.irq.value)
    await tb.seq.write(reg.INTR_TEST_REG_ADDR, FIFO_ERROR_TEST)
    await RisingEdge(dut.clk)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_set = int(dut.irq.value)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, FIFO_ERROR_STATUS)
    await RisingEdge(dut.clk)
    irq_clear = int(dut.irq.value)
    status_clear = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    chk(
        "FIFO-INTR",
        not status_before & FIFO_ERROR_STATUS
        and irq_before == 0
        and bool(status & FIFO_ERROR_STATUS)
        and irq_set == 1
        and irq_clear == 0
        and not status_clear & FIFO_ERROR_STATUS,
        "INTR_TEST.FIFO_ERROR sets INTR_STATUS.FIFO_ERROR and raises the enabled interrupt; "
        "write one clears it (entropy_source.rdl:122-123, :179, :223-225)",
        status_before=f"0x{status_before:08x}",
        irq_before=irq_before,
        status=f"0x{status:08x}",
        irq_set=irq_set,
        status_after_clear=f"0x{status_clear:08x}",
        irq_after_clear=irq_clear,
    )


@cocotb.test()
async def test_2_7_1_parity_generation(dut):
    tb = await _start(dut, "fifo_parity_generation")
    words = [(i * 0x10204081) & 0xFFFFFFFF for i in range(FIFO_DEPTH)]
    push_errors = 0
    pop_errors = 0
    for word in words:
        await fifo_push(tb, word)
        push_errors += int(dut.fifo_parity_error.value)
    full_level = int(dut.fifo_level.value)
    entries = [int(dut.u_fifo.mem[index].value) for index in range(FIFO_DEPTH)]
    popped = []
    for _ in words:
        popped.append(await fifo_pop(tb))
        pop_errors += int(dut.fifo_parity_error.value)
    chk(
        "FIFO-PARITY-GEN",
        full_level == FIFO_DEPTH and popped == words and push_errors == 0 and pop_errors == 0,
        f"{FIFO_DEPTH} words fill the FIFO and read back unchanged with no parity error",
        full_level=full_level,
        words=len(popped),
        first_diff=_first_diff(popped, words),
        push_errors=push_errors,
        pop_errors=pop_errors,
    )
    # Odd byte parity sets a byte's parity bit when the byte has an even number of ones, so
    # each 36-bit entry holds that many more ones than its data word (architecture.adoc:147).
    expected = [
        sum(1 for k in range(4) if bin((word >> (8 * k)) & 0xFF).count("1") % 2 == 0)
        for word in words
    ]
    parity_ones = [
        bin(entry).count("1") - bin(word).count("1") for entry, word in zip(entries, words)
    ]
    chk(
        "FIFO-PARITY-ODD",
        parity_ones == expected,
        f"each of the {FIFO_DEPTH} stored entries carries 4 byte-wise odd parity bits "
        "(architecture.adoc:147)",
        first_diff=_first_diff(parity_ones, expected),
        word1=f"0x{words[1]:08x}",
        parity_ones1=parity_ones[1],
        expected1=expected[1],
    )


@cocotb.test()
async def test_2_7_2_parity_error_detection(dut):
    tb = await _start(dut, "fifo_parity_fault")
    await fifo_push(tb, 0x12345678)
    before = (int(dut.fifo_parity_error.value), int(dut.fifo_security_alert.value))
    entry = dut.u_fifo.mem[0]
    missed = []
    stuck = []
    for bit in range(ENTRY_BITS):
        for flags, wrong in (((1, 1), missed), ((0, 0), stuck)):
            entry.value = int(entry.value) ^ (1 << bit)
            await Timer(1, unit="ns")
            if (int(dut.fifo_parity_error.value), int(dut.fifo_security_alert.value)) != flags:
                wrong.append(bit)
    chk(
        "FIFO-PARITY-FAULT",
        before == (0, 0) and not missed and not stuck,
        f"each single flipped bit of the {ENTRY_BITS}-bit head entry {ERROR_REPORT}; both read "
        "0 before the first flip and once each bit is restored",
        before=before,
        bits=ENTRY_BITS,
        missed=missed,
        not_restored=stuck,
    )


@cocotb.test()
async def test_2_7_3_pointer_fault_detection(dut):
    """The write pointer has a normal and an inverted copy, and the FIFO detects a mismatch
    between them (architecture.adoc, Output FIFO)."""
    tb = await _start(dut, "fifo_pointer_fault")
    level_empty = int(dut.fifo_level.value)
    await fifo_push(tb, 0x12345678)
    level_one = int(dut.fifo_level.value)
    before = int(dut.fifo_pointer_error.value)
    alert_before = int(dut.fifo_security_alert.value)

    dut.fifo_wptr_inverted_hold.value = 1
    await fifo_push(tb, 0x9ABCDEF0)
    dut.fifo_wptr_inverted_hold.value = 0
    cycles = 4
    for waited in range(1, cycles + 1):
        await FallingEdge(dut.clk)
        if int(dut.fifo_pointer_error.value):
            break
    after = int(dut.fifo_pointer_error.value)
    alert_after = int(dut.fifo_security_alert.value)
    chk(
        "FIFO-PTR-PAIR-MISMATCH",
        before == 0 and alert_before == 0 and after == 1 and alert_after == 1,
        "a push that advances only the normal write-pointer copy raises pointer_error_o and "
        f"the FIFO error output security_alert_o within {cycles} cycles; both read 0 before "
        "(entropy_fifo.sv security_alert_o: the OR of parity_error_o and pointer_error_o; architecture.adoc:147, :191-192)",
        pointer_error_before=before,
        security_alert_before=alert_before,
        pointer_error_after=after,
        security_alert_after=alert_after,
        cycles=waited,
    )

    level = int(dut.fifo_level.value)
    pointer_error = int(dut.fifo_pointer_error.value)
    await fifo_push(tb, 0xDEADBEEF)
    level_after = int(dut.fifo_level.value)
    chk(
        "FIFO-PTR-FAULT-WRITE",
        level_empty == 0 and level_one == 1 and pointer_error == 1 and level_after == level,
        "a push with pointer_error_o set leaves the level unchanged, and a push before the "
        "fault raises it (entropy_fifo.sv push_i and pointer_error_o: pushes are blocked "
        "while set)",
        control=f"{level_empty}->{level_one}",
        pointer_error=pointer_error,
        level=f"{level}->{level_after}",
    )

    rptr = int(dut.fifo_rptr.value)
    pointer_error = int(dut.fifo_pointer_error.value)
    await fifo_pop(tb)
    level_popped = int(dut.fifo_level.value)
    rptr_popped = int(dut.fifo_rptr.value)
    chk(
        "FIFO-PTR-FAULT-READ",
        level_after > 0
        and pointer_error == 1
        and level_popped == level_after
        and rptr_popped == rptr,
        "a pop from a non-empty FIFO with pointer_error_o set leaves the level and the read "
        "pointer unchanged (entropy_fifo.sv pop_i and pointer_error_o: pops are blocked while set)",
        pointer_error=pointer_error,
        level=f"{level_after}->{level_popped}",
        rptr=f"{rptr}->{rptr_popped}",
    )


@cocotb.test()
async def test_2_7_4_parity_fault_security_alert(dut):
    tb = await _start(dut, "fifo_security_alert")
    await fifo_push(tb, 0xCAFEBABE)
    parity_before = int(dut.fifo_parity_error.value)
    alert_before = int(dut.fifo_security_alert.value)
    entry = dut.u_fifo.mem[0]
    entry.value = int(entry.value) ^ (1 << 33)
    await Timer(1, unit="ns")
    parity = int(dut.fifo_parity_error.value)
    alert = int(dut.fifo_security_alert.value)
    chk(
        "FIFO-SECURITY-ALERT",
        parity_before == 0 and alert_before == 0 and parity == 1 and alert == 1,
        f"a flipped parity bit (entry bit 33) of the head entry {ERROR_REPORT}; both read 0 before "
        "the flip",
        parity_error_before=parity_before,
        security_alert_before=alert_before,
        parity_error=parity,
        security_alert=alert,
    )

    await fifo_flush(tb)
    level = int(dut.fifo_level.value)
    wptr = int(dut.fifo_wptr.value)
    rptr = int(dut.fifo_rptr.value)
    parity = int(dut.fifo_parity_error.value)
    pointer = int(dut.fifo_pointer_error.value)
    alert = int(dut.fifo_security_alert.value)
    chk(
        "FIFO-FLUSH-STATE",
        level == 0 and wptr == rptr and parity == 0 and pointer == 0 and alert == 0,
        "a flush of a FIFO with a parity error empties it, so parity_error_o and "
        "security_alert_o fall (entropy_fifo.sv header and clr_i: flush to empty; "
        "parity_error_o: a non-empty FIFO only; security_alert_o: OR of both errors)",
        level=level,
        wptr=wptr,
        rptr=rptr,
        parity_error=parity,
        pointer_error=pointer,
        security_alert=alert,
    )


@cocotb.test()
async def test_2_7_5_flush_discards_buffered_words(dut):
    tb = await _start(dut, "fifo_flush")
    buffered = [0xCAFEBABE, 0x0F1E2D3C, 0x4B5A6978, 0x8796A5B4]
    for word in buffered:
        await fifo_push(tb, word)
    level_before = int(dut.fifo_level.value)
    await fifo_flush(tb)
    level_after = int(dut.fifo_level.value)
    idle, underflow = await _pop_on_empty(tb)
    fresh = 0x5EED0001
    await fifo_push(tb, fresh)
    popped = await fifo_pop(tb)
    chk(
        "FIFO-FLUSH",
        level_before == len(buffered)
        and level_after == 0
        and idle == 0
        and underflow == 1
        and popped == fresh,
        "a flush discards every buffered word: the level reads 0, underflow is low just before "
        "the next pop, which raises it, and the next pushed word is the next word read "
        "(entropy_fifo.sv clr_i: synchronous flush of pointers and level to empty)",
        level_before=level_before,
        level_after=level_after,
        underflow=f"{idle}->{underflow}",
        popped=f"0x{popped:08x}",
        expected=f"0x{fresh:08x}",
    )


@cocotb.test()
async def test_fifo_churn_xor_behavior(dut):
    tb = await _start(dut, "fifo_churn")
    half = FIFO_DEPTH // 2
    baseline = [(0x10204081 * (index + 1)) & 0xFFFFFFFF for index in range(FIFO_DEPTH)]
    for word in baseline:
        await fifo_push(tb, word)
    first = [await fifo_pop(tb) for _ in range(half)]

    incoming = [0xA5000000 | index for index in range(half)]
    expected = [word ^ baseline[index + half] for index, word in enumerate(incoming)]
    for word in incoming:
        await fifo_push(tb, word, churn=True)

    second = [await fifo_pop(tb) for _ in range(half)]
    churned = [await fifo_pop(tb) for _ in range(half)]
    chk(
        "FIFO-CHURN",
        first == baseline[:half] and second == baseline[half:] and churned == expected,
        "at write positions 0 to 31, churn XORs each incoming word with the entry 32 "
        "positions ahead of the write pointer and leaves stored words unchanged "
        "(architecture.adoc:147, entropy_source.rdl:275 ENTROPY_CHURN_ENABLE, driven here on "
        "the FIFO's churn input)",
        first_diff=_first_diff(first, baseline[:half]),
        second_diff=_first_diff(second, baseline[half:]),
        churn_diff=_first_diff(churned, expected),
        churned_head=f"0x{churned[0]:08x}",
        expected_head=f"0x{expected[0]:08x}",
    )
