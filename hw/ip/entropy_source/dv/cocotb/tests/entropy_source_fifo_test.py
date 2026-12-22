# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Entropy FIFO functional and security scenarios."""

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import FallingEdge, RisingEdge, Timer
from entropy_source_base_test import EntropySourceTb, chk, reg_bit
from entropy_source_scenarios import FIFO_DEPTH, fifo_flush, fifo_pop, fifo_push

# fifo_wptr_copy_hold bit 1 holds the inverted copy of the write-pointer count.
INVERTED_COPY = 0b10

FIFO_ENABLE = reg_bit(reg.ENTROPY_SOURCE_FIFO_CTRL_REG_FIELDS, "ENABLE")
FIFO_ERROR_ENABLE = reg_bit(reg.ENTROPY_SOURCE_INTR_ENABLE_REG_FIELDS, "FIFO_ERROR")
FIFO_ERROR_TEST = reg_bit(reg.ENTROPY_SOURCE_INTR_TEST_REG_FIELDS, "FIFO_ERROR")
FIFO_ERROR_STATUS = reg_bit(reg.ENTROPY_SOURCE_INTR_STATUS_REG_FIELDS, "FIFO_ERROR")

ERROR_REPORT = (
    "a parity or pointer error is reported to the CSR block (architecture.adoc:147, :191-192)"
)


async def _start(dut, name):
    tb = EntropySourceTb(dut, name)
    await tb.start()
    return tb


def _words(words):
    return "[" + ",".join(f"0x{word:08x}" for word in words) + "]"


def _first_diff(observed, expected):
    return next((i for i, (o, e) in enumerate(zip(observed, expected)) if o != e), None)


async def _pop_on_empty(tb):
    """Hold pop for one cycle and return the sampled underflow_o."""
    dut = tb.dut
    dut.fifo_pop.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    underflow = int(dut.fifo_underflow.value)
    dut.fifo_pop.value = 0
    return underflow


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
        "rst_ni resets the FIFOs to empty with no error report "
        "(architecture.adoc:217-218, entropy_source.rdl:123 FIFO_ERROR reset 0)",
        level=level,
        wptr=wptr,
        rptr=rptr,
        security_alert=alert,
    )


@cocotb.test()
async def test_2_1_2_single_push_operation(dut):
    tb = await _start(dut, "fifo_single_push")
    await fifo_push(tb, 0xA55A1234)
    level = int(dut.fifo_level.value)
    head = int(dut.fifo_rdata.value)
    chk(
        "FIFO-PUSH",
        level == 1 and head == 0xA55A1234,
        "one push stores one word at the head (architecture.adoc:147)",
        level=level,
        head=f"0x{head:08x}",
        expected="0xa55a1234",
    )


@cocotb.test()
async def test_2_1_3_single_pop_operation(dut):
    tb = await _start(dut, "fifo_single_pop")
    await fifo_push(tb, 0x10203040)
    popped = await fifo_pop(tb)
    level = int(dut.fifo_level.value)
    chk(
        "FIFO-POP",
        popped == 0x10203040 and level == 0,
        "a pop returns the stored word and empties a one-word FIFO (architecture.adoc:147)",
        popped=f"0x{popped:08x}",
        expected="0x10203040",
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
        level == 1 and head == 0x22222222,
        "a push and a pop in one cycle keep the level and advance the head (architecture.adoc:147)",
        level=level,
        head=f"0x{head:08x}",
        expected="0x22222222",
    )


@cocotb.test()
async def test_2_2_1_pointer_wraparound(dut):
    tb = await _start(dut, "fifo_wrap")
    expected = list(range(FIFO_DEPTH * 2))
    observed = []
    for i in expected:
        await fifo_push(tb, i)
        observed.append(await fifo_pop(tb))
    level = int(dut.fifo_level.value)
    wptr = int(dut.fifo_wptr.value)
    rptr = int(dut.fifo_rptr.value)
    chk(
        "FIFO-WRAP",
        observed == expected and level == 0 and wptr == 0 and rptr == 0,
        f"{len(expected)} push/pop pairs wrap both pointers of the 64-entry FIFO "
        "back to 0 in order (architecture.adoc:147)",
        pairs=len(observed),
        first_diff=_first_diff(observed, expected),
        level=level,
        wptr=wptr,
        rptr=rptr,
    )


@cocotb.test()
async def test_2_3_1_overflow_detection(dut):
    tb = await _start(dut, "fifo_overflow")
    for i in range(FIFO_DEPTH):
        await fifo_push(tb, i)
    dut.fifo_wdata.value = 0xDEADBEEF
    dut.fifo_push.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    overflow = int(dut.fifo_overflow.value)
    level = int(dut.fifo_level.value)
    dut.fifo_push.value = 0
    chk(
        "FIFO-OVERFLOW",
        overflow == 1 and level == FIFO_DEPTH,
        "a push into a full FIFO reports overflow and stores nothing (architecture.adoc:147)",
        overflow=overflow,
        level=level,
    )


@cocotb.test()
async def test_2_3_2_underflow_detection(dut):
    tb = await _start(dut, "fifo_underflow")
    underflow = await _pop_on_empty(tb)
    chk(
        "FIFO-UNDERFLOW",
        underflow == 1,
        "a pop from an empty FIFO reports underflow (architecture.adoc:147)",
        underflow=underflow,
    )


@cocotb.test()
async def test_2_4_1_data_pattern_tests(dut):
    tb = await _start(dut, "fifo_patterns")
    patterns = [0, 0xFFFFFFFF, 0xAAAAAAAA, 0x55555555, 0x01234567, 0x89ABCDEF]
    for word in patterns:
        await fifo_push(tb, word)
    observed = [await fifo_pop(tb) for _ in patterns]
    chk(
        "FIFO-PATTERNS",
        observed == patterns,
        "all-zero, all-one, alternating and walking patterns pass through unchanged (architecture.adoc:147)",
        observed=_words(observed),
        expected=_words(patterns),
    )


@cocotb.test()
async def test_2_5_1_fifo_enable_disable(dut):
    tb = await _start(dut, "fifo_control")
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, FIFO_ENABLE)
    set_value = await tb.seq.read(reg.FIFO_CTRL_REG_ADDR)
    await tb.seq.write(reg.FIFO_CTRL_REG_ADDR, 0)
    clear_value = await tb.seq.read(reg.FIFO_CTRL_REG_ADDR)
    chk(
        "FIFO-ENABLE",
        bool(set_value & FIFO_ENABLE) and not clear_value & FIFO_ENABLE,
        "FIFO_CTRL.ENABLE reads back 1 then 0 (entropy_source.rdl:268-271 FIFO_CTRL.ENABLE sw=rw)",
        after_set=f"0x{set_value:08x}",
        after_clear=f"0x{clear_value:08x}",
        mask=f"0x{FIFO_ENABLE:x}",
    )


@cocotb.test()
async def test_2_5_2_fifo_rdata_autopop(dut):
    tb = await _start(dut, "fifo_autopop")
    for word in (0xA, 0xB, 0xC):
        await fifo_push(tb, word)
    popped = await fifo_pop(tb)
    level = int(dut.fifo_level.value)
    head = int(dut.fifo_rdata.value)
    chk(
        "FIFO-AUTOPOP",
        popped == 0xA and level == 2 and head == 0xB,
        "a pop removes the head word and exposes the next one (architecture.adoc:147)",
        popped=f"0x{popped:x}",
        level=level,
        head=f"0x{head:x}",
    )


@cocotb.test()
async def test_2_6_1_fifo_intr_test_and_error(dut):
    tb = await _start(dut, "fifo_interrupt")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, FIFO_ERROR_ENABLE)
    await tb.seq.write(reg.INTR_TEST_REG_ADDR, FIFO_ERROR_TEST)
    await RisingEdge(dut.clk)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_set = int(dut.irq.value)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, FIFO_ERROR_STATUS)
    await RisingEdge(dut.clk)
    irq_clear = int(dut.irq.value)
    chk(
        "FIFO-INTR",
        bool(status & FIFO_ERROR_STATUS) and irq_set == 1 and irq_clear == 0,
        "INTR_TEST.FIFO_ERROR sets INTR_STATUS.FIFO_ERROR and raises the enabled interrupt; "
        "write one clears it (entropy_source.rdl:122-123, :179, :223-225)",
        status=f"0x{status:08x}",
        irq_set=irq_set,
        irq_after_clear=irq_clear,
    )


@cocotb.test()
async def test_2_7_1_parity_generation(dut):
    tb = await _start(dut, "fifo_parity_generation")
    push_errors = 0
    pop_errors = 0
    for i in range(FIFO_DEPTH):
        await fifo_push(tb, (i * 0x10204081) & 0xFFFFFFFF)
        push_errors += int(dut.fifo_parity_error.value)
    for _ in range(FIFO_DEPTH):
        await fifo_pop(tb)
        pop_errors += int(dut.fifo_parity_error.value)
    chk(
        "FIFO-PARITY-GEN",
        push_errors == 0 and pop_errors == 0,
        "words stored with generated byte parity read back with no parity error "
        "(architecture.adoc:147)",
        pushes_checked=FIFO_DEPTH,
        pops_checked=FIFO_DEPTH,
        push_errors=push_errors,
        pop_errors=pop_errors,
    )


@cocotb.test()
async def test_2_7_2_parity_error_detection(dut):
    tb = await _start(dut, "fifo_parity_fault")
    await fifo_push(tb, 0x12345678)
    entry = dut.u_fifo.mem[0]
    entry.value = int(entry.value) ^ (1 << 32)
    await Timer(1, unit="ns")
    parity = int(dut.fifo_parity_error.value)
    alert = int(dut.fifo_security_alert.value)
    chk(
        "FIFO-PARITY-FAULT",
        parity == 1 and alert == 1,
        f"a flipped parity bit of the head entry is detected and {ERROR_REPORT}",
        parity_error=parity,
        security_alert=alert,
    )


@cocotb.test()
async def test_2_7_3_pointer_fault_detection(dut):
    """The FIFO keeps normal and inverted pointer pairs and detects a mismatch
    (architecture.adoc, Output FIFO)."""
    tb = await _start(dut, "fifo_pointer_fault")
    await fifo_push(tb, 0x12345678)
    before = int(dut.fifo_pointer_error.value)

    dut.fifo_wptr_copy_hold.value = INVERTED_COPY
    await fifo_push(tb, 0x9ABCDEF0)
    dut.fifo_wptr_copy_hold.value = 0
    cycles = 4
    for waited in range(1, cycles + 1):
        await FallingEdge(dut.clk)
        if int(dut.fifo_pointer_error.value):
            break
    after = int(dut.fifo_pointer_error.value)
    chk(
        "FIFO-PTR-PAIR-MISMATCH",
        before == 0 and after == 1,
        "a push that advances only the normal write-pointer copy raises pointer_error_o "
        f"within {cycles} cycles; it reads 0 before",
        before=before,
        after=after,
        cycles=waited,
    )
    cocotb.log.info(
        "INFO-FIFO-PTR-ALERT: security_alert_o=%d with pointer_error_o=%d",
        int(dut.fifo_security_alert.value),
        after,
    )

    level = int(dut.fifo_level.value)
    await fifo_push(tb, 0xDEADBEEF)
    cocotb.log.info(
        "OBS-FIFO-PTR-FAULT-WRITE: level %d -> %d after a push with the pointer error set; "
        "no document states whether a pointer error blocks FIFO writes",
        level,
        int(dut.fifo_level.value),
    )


@cocotb.test()
async def test_2_7_4_combined_security_alert(dut):
    tb = await _start(dut, "fifo_security_alert")
    await fifo_push(tb, 0xCAFEBABE)
    entry = dut.u_fifo.mem[0]
    entry.value = int(entry.value) ^ (1 << 33)
    await Timer(1, unit="ns")
    parity = int(dut.fifo_parity_error.value)
    alert = int(dut.fifo_security_alert.value)
    chk(
        "FIFO-SECURITY-ALERT",
        parity == 1 and alert == 1,
        f"a flipped parity bit of the head entry is detected and {ERROR_REPORT}",
        parity_error=parity,
        security_alert=alert,
    )

    await fifo_flush(tb)
    cocotb.log.info(
        "OBS-FIFO-FLUSH-STATE: wptr=%d rptr=%d parity_error=%d security_alert=%d after a "
        "flush of a FIFO with a parity error; no document states whether a flush ends a "
        "FIFO error",
        int(dut.fifo_wptr.value),
        int(dut.fifo_rptr.value),
        int(dut.fifo_parity_error.value),
        int(dut.fifo_security_alert.value),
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
    underflow = await _pop_on_empty(tb)
    fresh = 0x5EED0001
    await fifo_push(tb, fresh)
    popped = await fifo_pop(tb)
    chk(
        "FIFO-FLUSH",
        level_before == len(buffered) and level_after == 0 and underflow == 1 and popped == fresh,
        "a flush discards every buffered word: the level reads 0, the next pop underflows "
        "and the next pushed word is the next word read (entropy_source.rdl:1040 FLUSH, "
        "architecture.adoc:190 same FIFO)",
        level_before=level_before,
        level_after=level_after,
        underflow=underflow,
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
        "churn XORs each incoming word with the entry 32 positions ahead of the write "
        "pointer and leaves stored words unchanged (architecture.adoc:147, "
        "entropy_source.rdl:275 FIFO_CTRL.ENTROPY_CHURN_ENABLE)",
        first_diff=_first_diff(first, baseline[:half]),
        second_diff=_first_diff(second, baseline[half:]),
        churn_diff=_first_diff(churned, expected),
        churned_head=f"0x{churned[0]:08x}",
        expected_head=f"0x{expected[0]:08x}",
    )
