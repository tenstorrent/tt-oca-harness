# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Health-test and oscillator-tuning scenarios.

Leaf cases drive the standalone health-test and tune-FSM instances through their ports.
Cases that name the production DUT program it through its CSRs and hold noise lanes at a
constant through the stuck0/stuck1 lane modes.
"""

import cocotb
import entropy_source_reg as reg
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge, Timer
from cocotb.utils import get_sim_time
from entropy_source_base_test import (
    ALL_LANES,
    CLK_PERIOD_NS,
    EntropySourceTb,
    chk,
    random_seed,
    reg_bit,
    reg_field,
    reg_pack,
)
from models.entropy_conditioning_model import EntropyBiwModel

ONES = 0xFFFFFFFF
CTRL = reg.ENTROPY_SOURCE_CTRL_REG_FIELDS
HT_CTRL = reg.ENTROPY_SOURCE_HEALTH_TEST_CTRL_REG_FIELDS
ALL_TESTS = reg_field(HT_CTRL, "ENABLE", -1)
REPETITION = 0b001
APT = 0b010
MARKOV = 0b100
MAX_LIMIT = reg_field(HT_CTRL, "REPETITION_LIMIT", -1)
MAX_COUNT = reg_field(reg.ENTROPY_SOURCE_APT_PROPORTION_1BIT_REG_FIELDS, "LIMIT", -1)
LANE_COUNT = ALL_LANES.bit_length()
TOTAL_FAILS = range(reg.REPCNT_TOTAL_FAILS_REG_ADDR, reg.MARKOV_LO_TOTAL_FAILS_REG_ADDR + 4, 4)
# HEALTH_TEST_STATUS bit allocation, shared by GENERATOR_i_HEALTH_STATUS (entropy_source.rdl).
STATUS_REPETITION = 1 << 0
STATUS_APT = 1 << 3
STATUS_MARKOV_HI = 1 << 4
STATUS_MARKOV_LO = 1 << 5
# The bypassed decorrelator chain is 29 stages and the sampler adds a metastable flop and a
# two-stage synchroniser (architecture.adoc, Noise Generation and Decorrelation); a constant
# lane reaches every byte bit within this many clk_i cycles.
FLUSH_CYCLES = 64
# With every lane stuck at 1 each lane byte equals DECORRELATOR_MASK, and each BIW byte is
# y = m*m + m (architecture.adoc, Decorrelation and BIW Mixing) whatever the lane grouping.
# This mask gives stream 0xFFFFFFFF and mask 0 gives 0, so switching between them changes
# every one of the 32 lanes.
ONES_BYTE_MASK = min(m for m in range(256) if EntropyBiwModel.gf256_muladd(m, m, m) == 0xFF)


async def _start(dut, name):
    tb = EntropySourceTb(dut, name)
    await tb.start()
    return tb


async def _word(dut, value):
    dut.health_entropy.value = value
    dut.health_valid.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.health_valid.value = 0


async def _wrap(dut) -> int:
    """Raise the window wrap for one clock edge; return the health_status that edge takes.

    The status is read once the wrap has settled, and no input changes before the edge.
    """
    dut.health_window_wrap.value = 1
    await ReadOnly()
    status = int(dut.health_status.value)
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.health_window_wrap.value = 0
    return status


async def _toggle_tune(dut):
    before = int(dut.tune_state.value)
    dut.tune_health_error.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.tune_health_error.value = 0
    await RisingEdge(dut.clk)
    return before, int(dut.tune_state.value)


class _HealthMonitor:
    """Per-cycle OR of the leaf health_status pulses and a count of health_valid strobes.

    A strobe is counted at the rising edge that takes it, from the value the edge samples. A
    failure is a one-cycle pulse after the sample's clock edge, so status is sampled once that
    edge settles.
    """

    def __init__(self, dut) -> None:
        self.dut = dut
        self.status = 0
        self.strobes = 0
        cocotb.start_soon(self._run())

    async def _run(self) -> None:
        while True:
            await RisingEdge(self.dut.clk)
            self.strobes += int(self.dut.health_valid.value)
            await ReadOnly()
            self.status |= int(self.dut.health_status.value)

    def take(self) -> int:
        status, self.status = self.status, 0
        return status


async def _wait_reg_bits(tb: EntropySourceTb, address: int, mask: int, polls: int = 5000) -> int:
    value = 0
    for _ in range(polls):
        value = await tb.seq.read(address)
        if value & mask:
            break
    return value


async def _set_byte_mask(tb: EntropySourceTb, mask: int) -> None:
    await tb.seq.write(
        reg.DECORRELATOR_MASK_REG_ADDR,
        reg_pack(reg.ENTROPY_SOURCE_DECORRELATOR_MASK_REG_FIELDS, ENTROPY_BYTE_MASK=mask),
    )


async def _next_count(tb: EntropySourceTb, previous: int, polls: int) -> int:
    """Poll REPETITION_TEST_COUNT until it leaves previous; return the value read last."""
    value = previous
    for _ in range(polls):
        value = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
        if value != previous:
            break
    return value


async def _alternate_stream(tb: EntropySourceTb, period: int, outputs: int) -> None:
    """Make every lane change on each of the next outputs, then hold the stream at zero.

    Precondition: all lanes hold 1, the byte mask is 0, and the decorrelator outputs every
    period cycles. The ONES_BYTE_MASK write changes every lane, so REPETITION_TEST_COUNT
    restarts at 1 at the next output. The first toggle is written as soon as that restart
    is read, and each later toggle one period after the one before it, so each write lands
    between two outputs and every output sees the opposite mask of the output before it.
    """
    await _set_byte_mask(tb, ONES_BYTE_MASK)
    count = 0
    for _ in range(4 * period):
        count = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
        if count == 1:
            break
    if count != 1:
        raise AssertionError(f"no output restarted REPETITION_TEST_COUNT at 1: count={count}")
    masks = [0 if index % 2 == 0 else ONES_BYTE_MASK for index in range(outputs - 1)]
    if outputs % 2:
        masks.append(0)
    start = get_sim_time(unit="ns")
    for index, mask in enumerate(masks):
        wait = start + index * period * CLK_PERIOD_NS - get_sim_time(unit="ns")
        if index and wait <= 0:
            raise AssertionError(f"a byte-mask write took longer than one {period}-cycle output")
        if wait > 0:
            await Timer(wait, unit="ns")
        await _set_byte_mask(tb, mask)
    await ClockCycles(tb.dut.clk, period)


def _log_cleared_repetition(trigger: str, count: int) -> None:
    """Log the repetition count read after a clear and before any new sample."""
    cocotb.log.info(
        "OBS-HT-CLEAR-REP-VALUE: trigger=%s repetition count=%d after the clear with no new "
        "sample; the vendored OpenTitan repetition count test waveform "
        "(entropy_src/doc/theory_of_operation.md) shows 0 before the first repeat but has no "
        "clear event, and no TT text states the value after a clear",
        trigger,
        count,
    )


@cocotb.test()
async def test_3_1_1_health_test_enable_disable(dut):
    await _start(dut, "health_enable")
    monitor = _HealthMonitor(dut)
    dut.health_repetition_limit.value = MAX_LIMIT
    dut.health_enable.value = REPETITION
    await _word(dut, ONES)
    count = int(dut.health_repetition_count.value)
    chk(
        "HT-REP-FIRST-COUNT",
        count == 1,
        "one sample gives repetition count 1 (SP 800-90B 4.4.1: B=1 after A)",
        word=f"0x{ONES:08x}",
        count=count,
    )

    monitor.take()
    dut.health_repetition_limit.value = 2
    await _word(dut, ONES)
    failed = monitor.take()
    dut.health_enable.value = 0
    for _ in range(3):
        await _word(dut, ONES)
    disabled = monitor.take()
    chk(
        "HT-REP-DISABLE",
        failed & STATUS_REPETITION and disabled == 0,
        "the second identical sample fails at limit 2 (SP 800-90B 4.4.1 cutoff C; "
        "entropy_source.rdl RECOMMENDED_THRESHOLDS copies C into REPETITION_LIMIT); a disabled "
        "test fails on none of 3 more",
        status_enabled=failed,
        status_disabled=disabled,
    )

    dut.health_enable.value = REPETITION
    await _word(dut, ONES)
    count = int(dut.health_repetition_count.value)
    chk(
        "HT-REP-DISABLE-CLEARS",
        count == 1,
        "disabling a test clears its state (entropy_source.rdl HEALTH_TEST_CTRL.ENABLE): "
        "re-enable and one sample give count 1",
        count=count,
    )

    # A zero first word separates a count that starts at the first sample from one that also
    # counts the cleared previous sample.
    dut.health_enable.value = 0
    await ClockCycles(dut.clk, 2)
    dut.health_enable.value = REPETITION
    await _word(dut, 0)
    count = int(dut.health_repetition_count.value)
    chk(
        "HT-REP-FIRST-COUNT",
        count == 1,
        "one sample gives repetition count 1 (SP 800-90B 4.4.1: B=1 after A)",
        word="0x00000000",
        count=count,
    )


@cocotb.test()
async def test_3_1_2_threshold_register_configuration(dut):
    tb = await _start(dut, "health_threshold_csrs")
    writes = {
        reg.HEALTH_TEST_CTRL_REG_ADDR: reg_pack(HT_CTRL, ENABLE=ALL_TESTS, REPETITION_LIMIT=0x35),
        reg.APT_PROPORTION_1BIT_REG_ADDR: 0x1234,
        reg.APT_PROPORTION_LO_REG_ADDR: 0x0020,
        reg.MARKOV_TEST_PROB_THRESHOLDS_REG_ADDR: reg_pack(
            reg.ENTROPY_SOURCE_MARKOV_TEST_PROB_THRESHOLDS_REG_FIELDS,
            PROB_01_THRESHOLD=0x0042,
            PROB_10_THRESHOLD=0x5678,
        ),
    }
    for address, value in writes.items():
        await tb.seq.write(address, value)
    for address, value in writes.items():
        readback = await tb.seq.read(address)
        chk(
            "HT-THRESHOLD-CSR",
            readback == value,
            "a health-test threshold register reads back the value written",
            address=f"0x{address:03x}",
            written=f"0x{value:08x}",
            readback=f"0x{readback:08x}",
        )


@cocotb.test()
async def test_3_1_3_register_monitoring_and_counters(dut):
    """The production DUT's count CSRs follow a constant stream.

    All lanes hold 1, so the 32-bit stream is 0xECECECEC, then 0xFFFFFFFF and 0 under the
    ONES_BYTE_MASK and zero byte masks (architecture.adoc, Decorrelation and BIW Mixing). With
    MODULE_ENABLE=0 the enabled tests keep running (architecture.adoc, Health Testing). The
    decorrelator outputs every SAMPLE_CLK_DIV+1 cycles, so a read taken a whole number of
    output periods after a count change brackets that many outputs, and a mask written just
    after a count change takes effect at the next output. An alternating byte mask then shows
    the APT pattern and Markov transition counts rising.
    """
    tb = await _start(dut, "health_counters")
    tb.set_noise("stuck1")
    period = 64
    outputs = 4
    await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        module_enable=False,
        repetition_limit=MAX_LIMIT,
        decorrelator_div=period - 1,
        window_size=reg_field(reg.ENTROPY_SOURCE_HEALTH_TEST_WINDOW_SIZE_REG_FIELDS, "SIZE", -1),
    )
    await ClockCycles(dut.clk, FLUSH_CYCLES)
    ht_ctrl = reg_pack(HT_CTRL, ENABLE=ALL_TESTS, REPETITION_LIMIT=MAX_LIMIT)
    await tb.seq.write(reg.HEALTH_TEST_CTRL_REG_ADDR, ht_ctrl)
    readback = await tb.seq.read(reg.HEALTH_TEST_CTRL_REG_ADDR)
    await ClockCycles(dut.clk, outputs * period)

    apt_hi = await tb.seq.read(reg.APT_PATTERN_COUNT_1BIT_REG_ADDR)
    apt_lo = await tb.seq.read(reg.APT_PATTERN_COUNT_2BIT_REG_ADDR)
    markov = await tb.seq.read(reg.MARKOV_TEST_COUNTS_0_REG_ADDR)
    count_01 = reg_field(reg.ENTROPY_SOURCE_MARKOV_TEST_COUNTS_0_REG_FIELDS, "COUNT_01", markov)
    chk(
        "HT-CSR-APT-MARKOV",
        apt_hi > 0 and apt_lo == 0 and count_01 == 0,
        "0xECECECEC: the highest one-count is above 0, the lowest (a 0 bit) is 0, and no "
        "lane alternates",
        apt_pattern_count_1bit=apt_hi,
        apt_pattern_count_2bit=apt_lo,
        count_01=count_01,
    )

    await _set_byte_mask(tb, ONES_BYTE_MASK)
    await ClockCycles(dut.clk, 2 * period)
    start = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    first = await _next_count(tb, start, 4 * period)
    await ClockCycles(dut.clk, outputs * period)
    second = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    await _set_byte_mask(tb, 0)
    restart = await _next_count(tb, second, 4 * period)
    await ClockCycles(dut.clk, outputs * period)
    third = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    chk(
        "HT-CSR-REP-COUNT",
        readback == ht_ctrl
        and first == start + 1
        and second == first + outputs
        and restart == 1
        and third == 1 + outputs,
        "REPETITION_TEST_COUNT rises by 1 per output of a constant stream and restarts at 1 "
        "when every lane changes (SP 800-90B 4.4.1; entropy_source.rdl REPETITION_TEST_COUNT)",
        ht_ctrl=f"0x{readback:08x}",
        counts=f"{start}->{first}->{second}->{restart}->{third}",
        outputs=outputs,
    )

    # Every lane changes on each of 2*outputs outputs: half of them are ones, and every
    # sample pair inside the run alternates (architecture.adoc, Health Testing).
    apt_lo_before = await tb.seq.read(reg.APT_PATTERN_COUNT_2BIT_REG_ADDR)
    markov_before = await tb.seq.read(reg.MARKOV_TEST_COUNTS_0_REG_ADDR)
    alternations = 2 * outputs
    await _alternate_stream(tb, period, alternations)
    apt_lo = await tb.seq.read(reg.APT_PATTERN_COUNT_2BIT_REG_ADDR)
    markov = await tb.seq.read(reg.MARKOV_TEST_COUNTS_0_REG_ADDR)
    counts_0 = reg.ENTROPY_SOURCE_MARKOV_TEST_COUNTS_0_REG_FIELDS
    count_01_delta = reg_field(counts_0, "COUNT_01", markov) - reg_field(
        counts_0, "COUNT_01", markov_before
    )
    count_10_delta = reg_field(counts_0, "COUNT_10", markov) - reg_field(
        counts_0, "COUNT_10", markov_before
    )
    chk(
        "HT-CSR-APT-MARKOV-LIVE",
        apt_lo - apt_lo_before >= alternations // 2
        and count_01_delta >= (alternations - 1) // 2
        and count_10_delta >= (alternations - 1) // 2,
        f"{alternations} outputs on which every lane changes: the lowest one-count rises by at "
        "least the ones outputs and the highest and lowest alternation counts by at least the "
        "whole pairs",
        apt_pattern_count_2bit=f"{apt_lo_before}->{apt_lo}",
        count_01_delta=count_01_delta,
        count_10_delta=count_10_delta,
    )


@cocotb.test()
async def test_3_2_1_health_tests_with_decorrelation(dut):
    """Unbiased noise through the real decorrelators raises no failure at the threshold
    extremes; the same thresholds still fail a constant stream. Each APT and Markov limit,
    tightened in turn, raises its TOTAL_FAILS from 0."""
    tb = await _start(dut, "health_decorrelated")
    markov = reg.ENTROPY_SOURCE_MARKOV_TEST_PROB_THRESHOLDS_REG_FIELDS
    await tb.seq.write(reg.APT_PROPORTION_1BIT_REG_ADDR, MAX_COUNT)
    await tb.seq.write(reg.APT_PROPORTION_LO_REG_ADDR, 0)
    await tb.seq.write(
        reg.MARKOV_TEST_PROB_THRESHOLDS_REG_ADDR,
        reg_pack(markov, PROB_01_THRESHOLD=MAX_COUNT, PROB_10_THRESHOLD=0),
    )
    await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        health_enable=ALL_TESTS,
        repetition_limit=MAX_LIMIT,
        decorrelator_bypass=False,
    )
    await tb.seq.write(
        reg.HEALTH_TEST_STATUS_REG_ADDR,
        reg_bit(reg.ENTROPY_SOURCE_HEALTH_TEST_STATUS_REG_FIELDS, "HEALTH_STATUS"),
    )
    pushes = 0
    for _ in range(1024):
        await RisingEdge(dut.clk)
        await ReadOnly()
        pushes += int(dut.entropy_stream_valid.value)
    await FallingEdge(dut.clk)
    status = await tb.seq.read(reg.HEALTH_TEST_STATUS_REG_ADDR)
    fails = [await tb.seq.read(address) for address in TOTAL_FAILS]
    chk(
        "HT-DECOR-NO-FAIL",
        pushes > 0 and status == 0 and not any(fails),
        "decorrelated unbiased noise over many 4-output windows: no 32-bit failure, stream live",
        stream_pushes=pushes,
        status=status,
        total_fails=fails,
    )

    tb.set_noise("stuck1")
    await tb.seq.write(
        reg.DECORRELATOR_CTRL_REG_ADDR,
        reg_pack(reg.ENTROPY_SOURCE_DECORRELATOR_CTRL_REG_FIELDS, BYPASS=ALL_LANES),
    )
    repcnt_fails = await _wait_reg_bits(tb, reg.REPCNT_TOTAL_FAILS_REG_ADDR, -1)
    chk(
        "HT-DECOR-CONTROL",
        repcnt_fails >= 1,
        "with the same limits a constant stream fails the repetition test",
        repcnt_total_fails=repcnt_fails,
    )

    # Each APT and Markov TOTAL_FAILS counter counts once its own limit is tightened. The
    # window is `window` outputs; the stream is constant (0xECECECEC, lanes at 1 and at 0) for
    # the first three legs and alternates on every output for the Markov high leg.
    window = reg_field(
        reg.ENTROPY_SOURCE_HEALTH_TEST_WINDOW_SIZE_REG_FIELDS,
        "SIZE",
        await tb.seq.read(reg.HEALTH_TEST_WINDOW_SIZE_REG_ADDR),
    )
    extremes = {
        reg.APT_PROPORTION_1BIT_REG_ADDR: MAX_COUNT,
        reg.APT_PROPORTION_LO_REG_ADDR: 0,
        reg.MARKOV_TEST_PROB_THRESHOLDS_REG_ADDR: reg_pack(
            markov, PROB_01_THRESHOLD=MAX_COUNT, PROB_10_THRESHOLD=0
        ),
    }
    apt_lo_fields = reg.ENTROPY_SOURCE_APT_PROPORTION_LO_REG_FIELDS
    legs = (
        (
            "apt_hi",
            reg.APT_HI_TOTAL_FAILS_REG_ADDR,
            reg.APT_PROPORTION_1BIT_REG_ADDR,
            reg_pack(reg.ENTROPY_SOURCE_APT_PROPORTION_1BIT_REG_FIELDS, LIMIT=window - 1),
        ),
        (
            "apt_lo",
            reg.APT_LO_TOTAL_FAILS_REG_ADDR,
            reg.APT_PROPORTION_LO_REG_ADDR,
            reg_pack(apt_lo_fields, LIMIT=1),
        ),
        (
            "markov_lo",
            reg.MARKOV_LO_TOTAL_FAILS_REG_ADDR,
            reg.MARKOV_TEST_PROB_THRESHOLDS_REG_ADDR,
            reg_pack(markov, PROB_01_THRESHOLD=MAX_COUNT, PROB_10_THRESHOLD=1),
        ),
        (
            "markov_hi",
            reg.MARKOV_HI_TOTAL_FAILS_REG_ADDR,
            reg.MARKOV_TEST_PROB_THRESHOLDS_REG_ADDR,
            reg_pack(markov, PROB_01_THRESHOLD=window // 2 - 1, PROB_10_THRESHOLD=0),
        ),
    )
    period = 64
    for leg, fails_addr, limit_addr, limit in legs:
        before = await tb.seq.read(fails_addr)
        await tb.seq.write(limit_addr, limit)
        if leg == "markov_hi":
            await _set_byte_mask(tb, 0)
            await tb.seq.write(
                reg.DECORRELATOR_CTRL_REG_ADDR,
                reg_pack(
                    reg.ENTROPY_SOURCE_DECORRELATOR_CTRL_REG_FIELDS,
                    BYPASS=ALL_LANES,
                    SAMPLE_CLK_DIV=period - 1,
                ),
            )
            await ClockCycles(dut.clk, FLUSH_CYCLES + 2 * period)
            await _alternate_stream(tb, period, 3 * window)
        after = await _wait_reg_bits(tb, fails_addr, -1)
        await tb.seq.write(limit_addr, extremes[limit_addr])
        chk(
            "HT-DECOR-FAILS-LIVE",
            before == 0 and after >= 1,
            f"leg {leg}: a limit the stream violates in every {window}-output window raises "
            "its TOTAL_FAILS counter from 0",
            limit=f"0x{limit:08x}",
            total_fails=f"{before}->{after}",
        )


@cocotb.test()
async def test_3_3_1_repetition_test_failure(dut):
    await _start(dut, "health_repetition_fail")
    dut.health_enable.value = REPETITION
    dut.health_repetition_limit.value = 3
    for _ in range(5):
        await _word(dut, 0)
    status = int(dut.health_status.value)
    chk(
        "HT-REP-FAIL",
        status & STATUS_REPETITION,
        "five identical samples fail the repetition test at limit 3",
        status=status,
    )


@cocotb.test()
async def test_3_3_2_apt_test_failure(dut):
    await _start(dut, "health_apt_fail")
    dut.health_enable.value = APT
    dut.health_apt_hi_limit.value = 2
    for _ in range(4):
        await _word(dut, ONES)
    status = await _wrap(dut)
    chk(
        "HT-APT-FAIL",
        status & STATUS_APT,
        "four all-ones samples exceed APT high limit 2 at the window end",
        status=status,
    )


@cocotb.test()
async def test_3_3_3_markov_test_failure(dut):
    await _start(dut, "health_markov_fail")
    dut.health_enable.value = MARKOV
    dut.health_markov_01_limit.value = 1
    for word in (0, ONES, 0, ONES):
        await _word(dut, word)
    status = await _wrap(dut)
    chk(
        "HT-MARKOV-HI-FAIL",
        status & STATUS_MARKOV_HI and not status & STATUS_MARKOV_LO,
        "two switching pairs per lane exceed Markov high limit 1; low limit 0 does not fail",
        status=status,
    )


@cocotb.test()
async def test_3_3_4_multiple_simultaneous_failures(dut):
    await _start(dut, "health_multiple_fail")
    dut.health_enable.value = ALL_TESTS
    dut.health_repetition_limit.value = 2
    dut.health_apt_hi_limit.value = 1
    dut.health_markov_01_limit.value = 0
    for _ in range(4):
        await _word(dut, ONES)
    status = await _wrap(dut)
    chk(
        "HT-MULTIPLE-FAIL",
        status & STATUS_REPETITION and status & STATUS_APT,
        "four all-ones samples fail repetition (limit 2) and APT high (limit 1) together",
        status=status,
    )


@cocotb.test()
async def test_3_4_1_threshold_at_failure_boundary(dut):
    """At limit 3 the repetition test fails on the 3rd identical sample (SP 800-90B 4.4.1,
    cutoff C counted from the first sample; entropy_source.rdl RECOMMENDED_THRESHOLDS lets
    firmware copy C into REPETITION_LIMIT). Samples 1-2 never fail and sample 4 always
    fails under every reading of the limit."""
    await _start(dut, "health_boundary")
    monitor = _HealthMonitor(dut)
    limit = 3
    dut.health_repetition_limit.value = limit
    for leg, word in (("ones", ONES), ("zeros", 0)):
        dut.health_enable.value = 0
        await ClockCycles(dut.clk, 2)
        dut.health_enable.value = REPETITION
        monitor.take()
        pulses = []
        for _ in range(limit + 1):
            await _word(dut, word)
            pulses.append(monitor.take() & STATUS_REPETITION)
        trip = pulses.index(1) + 1 if 1 in pulses else None
        cocotb.log.info(
            "OBS-HT-REP-BOUNDARY: leg=%s limit=%d first failing sample=%s; SP 800-90B 4.4.1 "
            "with entropy_source.rdl RECOMMENDED_THRESHOLDS (firmware copies RCT cutoff C into "
            "REPETITION_LIMIT) is graded (sample 3); entropy_source.rdl "
            "HEALTH_TEST_CTRL.REPETITION_LIMIT ('Maximum allowed ... before the test fails') "
            "and architecture.adoc ('exceeded') read as sample 4 and conflict with it",
            leg,
            limit,
            trip,
        )
        chk(
            "HT-REP-BOUNDARY",
            pulses == [0] * (limit - 1) + [1, 1],
            f"leg {leg}: at limit {limit} samples 1-2 pass and samples 3 and 4 fail (SP 800-90B "
            "4.4.1 cutoff C; entropy_source.rdl RECOMMENDED_THRESHOLDS copies C into "
            "REPETITION_LIMIT)",
            word=f"0x{word:08x}",
            pulses=pulses,
        )


@cocotb.test()
async def test_3_5_1_extended_operation_without_failures(dut):
    await _start(dut, "health_extended")
    monitor = _HealthMonitor(dut)
    dut.health_enable.value = ALL_TESTS
    dut.health_repetition_limit.value = MAX_LIMIT
    dut.health_apt_hi_limit.value = MAX_COUNT
    dut.health_apt_lo_limit.value = 0
    dut.health_markov_01_limit.value = MAX_COUNT
    dut.health_markov_10_limit.value = 0
    words = 256
    for i in range(words):
        await _word(dut, (i * 0xA511E9B3) & ONES)
    wrapped = await _wrap(dut)
    status = monitor.take() | wrapped
    strobes = monitor.strobes
    count_error = int(dut.health_count_error.value)
    chk(
        "HT-EXTENDED-NO-FAIL",
        status == 0 and strobes == words and count_error == 0,
        f"{words} samples at the threshold extremes: no failure on any cycle or at the wrap",
        status=status,
        strobes=strobes,
        count_error=count_error,
    )

    # The zero word changes every lane that is 1 in the last word, and the first all-ones
    # word then changes every lane, so each lane counts exactly the three all-ones words.
    await _word(dut, 0)
    limit = 3
    dut.health_repetition_limit.value = limit
    monitor.take()
    pulses = []
    for _ in range(limit):
        await _word(dut, ONES)
        pulses.append(monitor.take() & STATUS_REPETITION)
    chk(
        "HT-EXTENDED-CONTROL",
        pulses == [0] * (limit - 1) + [STATUS_REPETITION],
        f"after the run and one zero word, the third identical sample fails at limit {limit} "
        "and the first two do not (SP 800-90B 4.4.1 cutoff C; entropy_source.rdl "
        "RECOMMENDED_THRESHOLDS copies C into REPETITION_LIMIT)",
        pulses=pulses,
    )


@cocotb.test()
async def test_3_5_2_repeated_failure_recovery_cycles(dut):
    await _start(dut, "health_recovery")
    monitor = _HealthMonitor(dut)
    for cycle in range(3):
        dut.health_enable.value = REPETITION
        dut.health_repetition_limit.value = 2
        monitor.take()
        for _ in range(3):
            await _word(dut, ONES)
        failed = monitor.take()
        dut.health_enable.value = 0
        for _ in range(3):
            await _word(dut, ONES)
        disabled = monitor.take()
        dut.health_enable.value = REPETITION
        await _word(dut, ONES)
        count = int(dut.health_repetition_count.value)
        chk(
            "HT-RECOVERY",
            failed & STATUS_REPETITION and disabled == 0 and count == 1,
            f"cycle {cycle}: fail within 3 samples at limit 2, no failure while disabled, "
            "count 1 after re-enable and one sample",
            status_enabled=failed,
            status_disabled=disabled,
            count=count,
        )


@cocotb.test()
async def test_3_5_3_clear_restarts_counts(dut):
    await _start(dut, "health_clear")
    dut.health_enable.value = ALL_TESTS
    dut.health_repetition_limit.value = 4
    dut.health_apt_hi_limit.value = 3
    dut.health_markov_01_limit.value = 0
    for value in (0xAAAAAAAA, 0x55555555, ONES, ONES):
        await _word(dut, value)
    counts = (
        int(dut.health_repetition_count.value),
        int(dut.health_apt_hi_count.value),
        int(dut.health_markov_01_count.value),
    )
    chk(
        "HT-CLEAR-BEFORE",
        counts[0] == 3 and counts[1] == 3 and counts[2] > 0,
        "before the clear: repetition 3, APT high 3, Markov 01 above 0",
        counts=counts,
    )
    before = counts
    dut.health_clear.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.health_clear.value = 0
    counts = (
        int(dut.health_repetition_count.value),
        int(dut.health_apt_hi_count.value),
        int(dut.health_markov_01_count.value),
    )
    chk(
        "HT-CLEAR-RESTART",
        counts[1:] == (0, 0) and counts[0] != before[0] and counts[0] <= 1,
        "the clear clears the APT high and Markov 01 counts to 0 and the repetition count "
        "from its pre-clear value to at most 1",
        counts=f"{before}->{counts}",
    )
    _log_cleared_repetition("health_clear_i", counts[0])
    # Without the clear this word and window end trip all three limits.
    await _word(dut, ONES)
    status = await _wrap(dut)
    count = int(dut.health_repetition_count.value)
    chk(
        "HT-CLEAR-NO-FAIL",
        status == 0 and count == 1,
        "after the clear one more sample and a window end fail nothing",
        status=status,
        count=count,
    )


@cocotb.test()
async def test_3_5_4_enable_rise_in_bypass_clears_top_test(dut):
    """A MODULE_ENABLE rise in compressor bypass clears the clock-gated 32-bit counts.

    All lanes hold 1 and MODULE_ENABLE is 0, so the enabled 32-bit tests count the stream
    (architecture.adoc, Health Testing). The switch from the ONES_BYTE_MASK stream to the zero
    stream changes every lane, so the count restarts at 1 and rises by 1 per output (SP 800-90B
    4.4.1). Bypass stops the tests' clock except on the MODULE_ENABLE rise, which clears them
    (architecture.adoc, Overview).
    """
    tb = await _start(dut, "health_bypass_clear")
    tb.set_noise("stuck1")
    period = 64
    outputs = 4
    ctrl = await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        module_enable=False,
        health_enable=REPETITION,
        repetition_limit=MAX_LIMIT,
        decorrelator_div=period - 1,
    )
    await _set_byte_mask(tb, ONES_BYTE_MASK)
    await ClockCycles(dut.clk, FLUSH_CYCLES + 2 * period)
    bypass = reg_bit(CTRL, "BYPASS_ENTROPY_COMPRESSOR")
    enable = reg_bit(CTRL, "MODULE_ENABLE")

    start = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    aligned = await _next_count(tb, start, 4 * period)
    await _set_byte_mask(tb, 0)
    restart = await _next_count(tb, aligned, 4 * period)
    await ClockCycles(dut.clk, outputs * period)
    await tb.seq.write(reg.CTRL_REG_ADDR, ctrl | bypass)
    ctrl_bypass = await tb.seq.read(reg.CTRL_REG_ADDR)
    stale = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    await ClockCycles(dut.clk, 2 * period)
    held = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    chk(
        "HT-BYPASS-FROZEN",
        ctrl_bypass == ctrl | bypass and restart == 1 and stale == 1 + outputs and held == stale,
        "with MODULE_ENABLE=0 the count restarts at 1 when every lane changes and counts "
        "each output; bypass freezes it",
        ctrl=f"0x{ctrl_bypass:08x}",
        counts=f"{aligned}->{restart}->{stale}->{held}",
        outputs=outputs,
    )

    await tb.seq.write(reg.CTRL_REG_ADDR, ctrl | bypass | enable)
    ctrl_rise = await tb.seq.read(reg.CTRL_REG_ADDR)
    cleared = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    chk(
        "HT-BYPASS-RISE-CLEARS",
        ctrl_rise == ctrl | bypass | enable and cleared != stale and cleared <= 1,
        "a MODULE_ENABLE rise with BYPASS_ENTROPY_COMPRESSOR still set clears the count",
        ctrl=f"0x{ctrl_rise:08x}",
        counts=f"{stale}->{cleared}",
    )
    _log_cleared_repetition("MODULE_ENABLE rise", cleared)


@cocotb.test()
async def test_3_6_1_health_intr_test_injection(dut):
    tb = await _start(dut, "health_interrupt")
    health_irq = reg_bit(reg.ENTROPY_SOURCE_INTR_STATUS_REG_FIELDS, "HEALTH_TEST_FAILED")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, health_irq)
    await tb.seq.write(reg.INTR_TEST_REG_ADDR, health_irq)
    await RisingEdge(dut.clk)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, health_irq)
    cleared = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    chk(
        "HT-INTR-TEST",
        status & health_irq and irq == 1 and not cleared & health_irq,
        "INTR_TEST sets HEALTH_TEST_FAILED and irq; W1C clears the bit",
        status=f"0x{status:08x}",
        irq=irq,
        cleared=f"0x{cleared:08x}",
    )


@cocotb.test()
async def test_3_7_1_manual_detune_per_channel(dut):
    """With AUTOTUNE_ENABLE clear, RING_OSC_TUNE.DETUNE drives each noise-ring detune and any
    SAMPLE_CLK_DETUNE bit drives the shared-ring detune (rosc_ctrl_o)."""
    tb = await _start(dut, "manual_detune")
    tune = reg.ENTROPY_SOURCE_RING_OSC_TUNE_REG_FIELDS
    settings = [(0x5AA, 0x055)] + [(1 << lane, 0) for lane in range(LANE_COUNT)]
    for detune, sample_detune in settings:
        value = reg_pack(tune, DETUNE=detune, SAMPLE_CLK_DETUNE=sample_detune)
        await tb.seq.write(reg.RING_OSC_TUNE_REG_ADDR, value)
        readback = await tb.seq.read(reg.RING_OSC_TUNE_REG_ADDR)
        noise_detune = int(dut.dut_rosc_noise_detune.value)
        shared_detune = int(dut.dut_rosc_shared_detune.value)
        chk(
            "HT-MANUAL-DETUNE",
            readback == value
            and noise_detune == detune
            and shared_detune == int(sample_detune != 0),
            "rosc_ctrl_o noise_detune equals DETUNE and shared_detune is the OR of "
            "SAMPLE_CLK_DETUNE",
            ring_osc_tune=f"0x{readback:06x}",
            noise_detune=f"0x{noise_detune:03x}",
            shared_detune=shared_detune,
        )


async def _autotune_leg(
    dut,
    name: str,
    test: int,
    status_bit: int,
    mode: str,
    thresholds: dict[int, int],
    window_size: int,
) -> None:
    """Hold one seeded lane at a constant so its own test fails, with AUTOTUNE_ENABLE set.

    The failing lane latches its GENERATOR_i_HEALTH_STATUS bit and its detune toggles on the
    failure's rising edge (architecture.adoc, Noise Generation). Unbiased lanes are logged.
    """
    tb = await _start(dut, name)
    lane = random_seed() % LANE_COUNT
    for address, value in thresholds.items():
        await tb.seq.write(address, value)
    await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        module_enable=False,
        autotune=True,
        health_enable=test,
        repetition_limit=MAX_LIMIT,
        window_size=window_size,
    )
    edges = tb.count_detune_edges()
    tb.set_noise({lane: mode})
    lane_status_addr = reg.GENERATOR_0_HEALTH_STATUS_REG_ADDR + 4 * lane
    status = await _wait_reg_bits(tb, lane_status_addr, status_bit)
    chk(
        "HT-AUTOTUNE",
        status & status_bit and edges[lane] >= 1,
        f"{name}: a lane held at {mode} fails its own test and its detune toggles",
        lane=lane,
        lane_status=f"0x{status:02x}",
        detune_edges=edges[lane],
    )
    others = [
        await tb.seq.read(reg.GENERATOR_0_HEALTH_STATUS_REG_ADDR + 4 * other)
        for other in range(LANE_COUNT)
    ]
    cocotb.log.info(
        "INFO-AUTOTUNE-OTHER-LANES: %s status=%s detune_edges=%s (unbiased lanes, not graded)",
        name,
        [f"0x{value:02x}" for value in others],
        edges,
    )


@cocotb.test()
async def test_3_7_2_autotune_repetition_test(dut):
    await _autotune_leg(dut, "autotune_repetition", REPETITION, STATUS_REPETITION, "stuck0", {}, 4)


@cocotb.test()
async def test_3_7_3_autotune_apt_test(dut):
    window = 256
    await _autotune_leg(
        dut,
        "autotune_apt",
        APT,
        STATUS_APT,
        "stuck1",
        {reg.APT_PROPORTION_1BIT_REG_ADDR: window - 1, reg.APT_PROPORTION_LO_REG_ADDR: 0},
        window,
    )


@cocotb.test()
async def test_3_7_4_autotune_markov_test(dut):
    markov = reg.ENTROPY_SOURCE_MARKOV_TEST_PROB_THRESHOLDS_REG_FIELDS
    await _autotune_leg(
        dut,
        "autotune_markov",
        MARKOV,
        STATUS_MARKOV_LO,
        "stuck0",
        {
            reg.MARKOV_TEST_PROB_THRESHOLDS_REG_ADDR: reg_pack(
                markov, PROB_01_THRESHOLD=MAX_COUNT, PROB_10_THRESHOLD=1
            )
        },
        256,
    )

    before, state = await _toggle_tune(dut)
    states = [before, state]
    for _ in range(3):
        _, state = await _toggle_tune(dut)
        states.append(state)
    cocotb.log.info(
        "OBS-TUNE-RESET-STATE: standalone tune FSM state before the first rising edge=%d; "
        "no document states the post-reset state",
        before,
    )
    chk(
        "HT-TUNE-TOGGLE",
        all(current != previous for previous, current in zip(states, states[1:], strict=False)),
        "each health-error rising edge toggles the tune FSM state",
        states=states,
    )


@cocotb.test()
async def test_tune_fsm_edge_semantics(dut):
    await _start(dut, "tune_fsm_edges")
    initial = int(dut.tune_state.value)

    dut.tune_health_error.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    toggled = int(dut.tune_state.value)

    await ClockCycles(dut.clk, 8)
    held_high = int(dut.tune_state.value)

    await FallingEdge(dut.clk)
    dut.tune_health_error.value = 0
    await ClockCycles(dut.clk, 4)
    held_low = int(dut.tune_state.value)
    chk(
        "HT-TUNE-EDGE",
        toggled != initial and held_high == toggled and held_low == toggled,
        "the tune FSM toggles on the rising edge only, not while the error is held or falls",
        states=(initial, toggled, held_high, held_low),
    )
