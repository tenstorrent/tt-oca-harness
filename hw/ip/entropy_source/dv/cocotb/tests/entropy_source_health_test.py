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
from cocotb.utils import get_sim_steps, get_sim_time
from entropy_source_base_test import (
    ALL_LANES,
    CLK_PERIOD_NS,
    EntropySourceTb,
    chk,
    ctrl,
    random_seed,
    reg_bit,
    reg_field,
    reg_pack,
)
from entropy_source_scenarios import STUCK1_WORD, record_health_words
from models.entropy_conditioning_model import EntropyBiwModel
from models.entropy_decorrelator_model import SR_LENGTH, SR_MASK, EntropyDecorrelatorModel
from models.entropy_noise_model import xorshift32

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


class _StrobeCounter:
    """Per-bit count of the clk_i edges that sample a strobe vector high, until stop().

    Each edge is counted from the value it samples. The strobes are monitor taps on the
    valid inputs of the health tests.
    """

    def __init__(self, dut, strobes, width: int) -> None:
        self.counts = [0] * width
        self._clk = dut.clk
        self._running = True
        cocotb.start_soon(self._run(dut, strobes))

    async def _run(self, dut, strobes) -> None:
        while True:
            await RisingEdge(dut.clk)
            if not self._running:
                return
            value = int(strobes.value)
            for bit in range(len(self.counts)):
                self.counts[bit] += value >> bit & 1

    async def stop(self) -> list[int]:
        # The falling edge lets the counter take the rising edge the caller stops on.
        await FallingEdge(self._clk)
        self._running = False
        return self.counts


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
    start = int(get_sim_time(unit="step"))
    period_steps = get_sim_steps(period * CLK_PERIOD_NS, unit="ns")
    for index, mask in enumerate(masks):
        wait = start + index * period_steps - int(get_sim_time(unit="step"))
        if index and wait <= 0:
            raise AssertionError(f"a byte-mask write took longer than one {period}-cycle output")
        if wait > 0:
            await Timer(wait, unit="step")
        await _set_byte_mask(tb, mask)
    await ClockCycles(tb.dut.clk, period)


def _stuck1_lane_bytes(
    state: int, sample_clk_div: int, outputs: int, bypass: int = 0, byte_mask: int = 0xFF
) -> list[int]:
    """Bytes the decorrelator model emits from chain state with its noise bit held at 1."""
    model = EntropyDecorrelatorModel()
    model.init(0, sample_clk_div=sample_clk_div, bypass=bypass, byte_mask=byte_mask)
    model.set_sr(0, state)
    lane_bytes = []
    while len(lane_bytes) < outputs:
        model.step(0, 1)
        if model.output_valid(0):
            lane_bytes.append(model.get_output(0))
    return lane_bytes


def _seeded_chain_states(count: int) -> list[int]:
    state = random_seed()
    states = []
    for _ in range(count):
        state = xorshift32(state)
        states.append(state & SR_MASK)
    return states


def _repetition_fails(samples: list[int], limit: int, width: int = 8) -> int:
    """Return 1 if a bit holds its value over limit consecutive samples, else 0.

    The first sample gives count 1 and each identical next sample adds 1; the test fails at
    count == limit (SP 800-90B 4.4.1 cutoff C).
    """
    counts = [1] * width
    for previous, sample in zip(samples, samples[1:]):
        for bit in range(width):
            same = (previous >> bit) & 1 == (sample >> bit) & 1
            counts[bit] = counts[bit] + 1 if same else 1
        if max(counts) >= limit:
            return 1
    return 0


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
        "entropy_source.rdl RECOMMENDED_THRESHOLDS: firmware may copy C into REPETITION_LIMIT); "
        "a disabled "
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

    dut.health_enable.value = 0
    await ClockCycles(dut.clk, 2)
    dut.health_enable.value = APT
    for _ in range(2):
        await _word(dut, ONES)
    counted = int(dut.health_apt_hi_count.value)
    dut.health_enable.value = 0
    await ClockCycles(dut.clk, 2)
    cleared = int(dut.health_apt_hi_count.value)
    chk(
        "HT-APT-DISABLE-CLEARS",
        counted == 2 and cleared == 0,
        "disabling the APT test clears its count (entropy_source.rdl HEALTH_TEST_CTRL.ENABLE): "
        "two all-ones samples give 2, and it reads 0 once disabled",
        count=f"{counted}->{cleared}",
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
    ctrl_wr = await tb.configure_fast_path(
        bypass_compressor=False,
        fifo_enable=False,
        module_enable=False,
        repetition_limit=MAX_LIMIT,
        decorrelator_div=period - 1,
        window_size=reg_field(reg.ENTROPY_SOURCE_HEALTH_TEST_WINDOW_SIZE_REG_FIELDS, "SIZE", -1),
    )
    await ClockCycles(dut.clk, FLUSH_CYCLES)
    words: list[int] = []
    cocotb.start_soon(record_health_words(dut, words))
    # Enable just after a word, so the words that follow are the words the tests count.
    for _ in range(2 * period):
        if words:
            break
        await ClockCycles(dut.clk, 1)
    before_enable = len(words)
    ht_ctrl = reg_pack(HT_CTRL, ENABLE=ALL_TESTS, REPETITION_LIMIT=MAX_LIMIT)
    await tb.seq.write(reg.HEALTH_TEST_CTRL_REG_ADDR, ht_ctrl)
    readback = await tb.seq.read(reg.HEALTH_TEST_CTRL_REG_ADDR)
    await ClockCycles(dut.clk, outputs * period)

    apt_hi = await tb.seq.read(reg.APT_PATTERN_COUNT_1BIT_REG_ADDR)
    apt_lo = await tb.seq.read(reg.APT_PATTERN_COUNT_2BIT_REG_ADDR)
    markov = await tb.seq.read(reg.MARKOV_TEST_COUNTS_0_REG_ADDR)
    count_01 = reg_field(reg.ENTROPY_SOURCE_MARKOV_TEST_COUNTS_0_REG_FIELDS, "COUNT_01", markov)
    ctrl_rd = await tb.seq.read(reg.CTRL_REG_ADDR)
    constant = words[:]
    counted = len(constant) - before_enable
    chk(
        "HT-CSR-APT-MARKOV",
        ctrl_rd == ctrl_wr
        and set(constant) == {STUCK1_WORD}
        and before_enable > 0
        and counted >= outputs
        and apt_hi == counted
        and apt_lo == 0
        and count_01 == 0,
        f"CTRL reads back with MODULE_ENABLE=0, every word recorded is 0x{STUCK1_WORD:08X}: at "
        f"least {outputs} words are taken since the enable and the highest one-count equals "
        "their number (entropy_source.rdl APT_PATTERN_COUNT_1BIT), the lowest (a 0 bit) is 0, "
        "and no lane alternates",
        ctrl=f"0x{ctrl_rd:08x}",
        module_enable=reg_field(reg.ENTROPY_SOURCE_CTRL_REG_FIELDS, "MODULE_ENABLE", ctrl_rd),
        words=counted,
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

    # Every lane changes on each of 2*outputs outputs, and _alternate_stream holds the stream
    # at zero before and after them: half the outputs are ones, and either sample-pair
    # alignment gives alternations // 2 switching pairs (OpenTitan entropy_src theory of
    # operation, Markov Test).
    apt_hi_before = await tb.seq.read(reg.APT_PATTERN_COUNT_1BIT_REG_ADDR)
    apt_lo_before = await tb.seq.read(reg.APT_PATTERN_COUNT_2BIT_REG_ADDR)
    markov_before = await tb.seq.read(reg.MARKOV_TEST_COUNTS_0_REG_ADDR)
    alternations = 2 * outputs
    mark = len(words)
    await _alternate_stream(tb, period, alternations)
    apt_hi = await tb.seq.read(reg.APT_PATTERN_COUNT_1BIT_REG_ADDR)
    apt_lo = await tb.seq.read(reg.APT_PATTERN_COUNT_2BIT_REG_ADDR)
    markov = await tb.seq.read(reg.MARKOV_TEST_COUNTS_0_REG_ADDR)
    counts_0 = reg.ENTROPY_SOURCE_MARKOV_TEST_COUNTS_0_REG_FIELDS
    count_01_delta = reg_field(counts_0, "COUNT_01", markov) - reg_field(
        counts_0, "COUNT_01", markov_before
    )
    count_10_delta = reg_field(counts_0, "COUNT_10", markov) - reg_field(
        counts_0, "COUNT_10", markov_before
    )
    run = words[mark - 1 :]
    start = run.index(0xFFFFFFFF) if 0xFFFFFFFF in run else 0
    toggled = run[start : start + alternations]
    chk(
        "HT-CSR-APT-MARKOV-LIVE",
        start > 0
        and not any(run[:start])
        and toggled == [0xFFFFFFFF, 0] * outputs
        and apt_hi - apt_hi_before == alternations // 2
        and apt_lo - apt_lo_before == alternations // 2
        and count_01_delta == alternations // 2
        and count_10_delta == alternations // 2,
        f"after zero words, {alternations} consecutive words on which every lane changes: the "
        "highest and lowest one-counts rise by exactly the ones words, and, with all lanes alternating "
        "together, the highest and lowest alternation counts each by exactly the switching "
        "sample pairs (OpenTitan entropy_src theory of operation, Markov Test)",
        zero_words_before=start,
        toggled=[f"0x{word:08x}" for word in toggled],
        apt_pattern_count_1bit=f"{apt_hi_before}->{apt_hi}",
        apt_pattern_count_2bit=f"{apt_lo_before}->{apt_lo}",
        count_01_delta=count_01_delta,
        count_10_delta=count_10_delta,
    )


@cocotb.test()
async def test_3_2_1_health_tests_with_decorrelation(dut):
    """Health tests on the decorrelated stream of the production DUT.

    With every limit at its extreme, unbiased noise raises no failure. Lanes held at 1 then
    feed the non-bypassed decorrelators. The 29-stage chain with feedback from its last stage
    (architecture.adoc, Decorrelation and BIW Mixing) returns to its start state after twice
    its length in shifts of a constant 1 bit, so with that sample period every lane byte
    repeats, the 32-bit word repeats whatever the lane grouping, and REPETITION_TEST_COUNT
    rises by 1 per output. The decorrelator model confirms the repeat on seeded chain states.
    The same limits then fail a constant bypassed stream, and each APT and Markov limit,
    tightened in turn, raises its TOTAL_FAILS from 0. Last, with a sample period of the
    chain length the model complements every lane byte on each output, so no per-generator
    repetition test fails at limit 2, while the bypassed chain fails it on every lane. Under
    ONES_BYTE_MASK the same period complements every 32-bit word, so REPETITION_TEST_COUNT
    stays at 1, while the bypassed chain gives a constant word."""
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
        "with every limit at its extreme, decorrelated unbiased noise raises no 32-bit "
        "failure and the output stream pushes",
        stream_pushes=pushes,
        status=status,
        total_fails=fails,
    )

    decor_fields = reg.ENTROPY_SOURCE_DECORRELATOR_CTRL_REG_FIELDS
    fed_period = 2 * SR_LENGTH
    fed_outputs = 4
    model_states = _seeded_chain_states(8)
    model_bytes = [_stuck1_lane_bytes(s, fed_period - 1, fed_outputs + 1) for s in model_states]
    if any(len(set(lane_bytes)) != 1 for lane_bytes in model_bytes):
        raise AssertionError(
            f"decorrelator model: a stuck-1 lane does not repeat its byte every {fed_period} "
            f"cycles: states={[hex(s) for s in model_states]} bytes={model_bytes}"
        )
    tb.set_noise("stuck1")
    await tb.seq.write(
        reg.DECORRELATOR_CTRL_REG_ADDR,
        reg_pack(decor_fields, BYPASS=0, SAMPLE_CLK_DIV=fed_period - 1),
    )
    await ClockCycles(dut.clk, FLUSH_CYCLES + 2 * fed_period)
    fed_counts = [await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)]
    for _ in range(fed_outputs):
        fed_counts.append(await _next_count(tb, fed_counts[-1], 4 * fed_period))
    chk(
        "HT-DECOR-FED-COUNT",
        all(after == before + 1 for before, after in zip(fed_counts, fed_counts[1:])),
        f"lanes at 1 through the non-bypassed decorrelators, one output per {fed_period} "
        "cycles: the decorrelator model repeats every lane byte, so REPETITION_TEST_COUNT "
        "rises by 1 per output (SP 800-90B 4.4.1; entropy_source.rdl REPETITION_TEST_COUNT)",
        sample_clk_div=fed_period - 1,
        model_states=len(model_states),
        model_bytes=[hex(lane_bytes[0]) for lane_bytes in model_bytes],
        counts="->".join(str(count) for count in fed_counts),
    )

    repcnt_before = await tb.seq.read(reg.REPCNT_TOTAL_FAILS_REG_ADDR)
    await tb.seq.write(
        reg.DECORRELATOR_CTRL_REG_ADDR,
        reg_pack(decor_fields, BYPASS=ALL_LANES),
    )
    repcnt_fails = await _wait_reg_bits(tb, reg.REPCNT_TOTAL_FAILS_REG_ADDR, -1)
    chk(
        "HT-DECOR-CONTROL",
        repcnt_before == 0 and repcnt_fails >= 1,
        "with the same limits a constant stream fails the repetition test; no failure counted "
        "before it",
        repcnt_total_fails=f"{repcnt_before}->{repcnt_fails}",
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

    # With lanes at 1 and a sample period of the chain length, the decorrelator model emits
    # the complement of the previous byte on every output whatever the chain state, so no lane
    # bit repeats; a bypassed chain emits a constant byte, whose second sample fails at
    # repetition limit 2.
    gen_fields = reg.ENTROPY_SOURCE_GENERATOR_0_HEALTH_STATUS_REG_FIELDS
    gen_status = [
        getattr(reg, f"GENERATOR_{lane}_HEALTH_STATUS_REG_ADDR") for lane in range(LANE_COUNT)
    ]
    gen_limit = 2
    gen_period = SR_LENGTH
    gen_outputs = 8
    predicted = {}
    for bypass in (0, 1):
        verdicts = {
            _repetition_fails(
                _stuck1_lane_bytes(s, gen_period - 1, gen_outputs + 2, bypass)[2:], gen_limit
            )
            for s in model_states
        }
        if len(verdicts) != 1:
            raise AssertionError(
                f"decorrelator model: the bypass={bypass} repetition verdict depends on the "
                f"chain state: {verdicts}"
            )
        predicted[bypass] = verdicts.pop()
    if predicted[0] == predicted[1]:
        raise AssertionError(
            f"decorrelator model: the active and bypassed chains give the same repetition "
            f"verdict {predicted[0]}"
        )
    await _set_byte_mask(
        tb, reg_field(reg.ENTROPY_SOURCE_DECORRELATOR_MASK_REG_FIELDS, "ENTROPY_BYTE_MASK", -1)
    )
    await tb.seq.write(
        reg.HEALTH_TEST_CTRL_REG_ADDR,
        reg_pack(HT_CTRL, ENABLE=ALL_TESTS, REPETITION_LIMIT=gen_limit),
    )
    observed = {}
    lane_outputs = {}
    for bypass in (0, 1):
        await tb.seq.write(
            reg.DECORRELATOR_CTRL_REG_ADDR,
            reg_pack(
                decor_fields, BYPASS=ALL_LANES if bypass else 0, SAMPLE_CLK_DIV=gen_period - 1
            ),
        )
        await ClockCycles(dut.clk, FLUSH_CYCLES + 2 * gen_period)
        for address in gen_status:
            await tb.seq.write(address, reg_field(gen_fields, "STATUS", -1))
        strobes = _StrobeCounter(dut, dut.u_dut.u_generator_complex.entropy_byte_valid, LANE_COUNT)
        await ClockCycles(dut.clk, gen_outputs * gen_period)
        lane_outputs[bypass] = await strobes.stop()
        observed[bypass] = [
            reg_field(gen_fields, "STATUS", await tb.seq.read(address)) for address in gen_status
        ]
    repetition = {
        bypass: [int(bool(status & STATUS_REPETITION)) for status in statuses]
        for bypass, statuses in observed.items()
    }
    if repetition[1] != [predicted[1]] * LANE_COUNT:
        raise AssertionError(
            f"CTRL-HT-DECOR-FED-BYPASS FAIL: bypassed lanes at 1 at limit {gen_limit}: "
            f"predicted repetition={predicted[1]} status={[hex(s) for s in observed[1]]}"
        )
    cocotb.log.info(
        "CTRL-HT-DECOR-FED-BYPASS PASS: bypassed lanes at 1 fail the per-generator repetition "
        "test at limit %d as the model predicts predicted=%d status=%s",
        gen_limit,
        predicted[1],
        [hex(s) for s in observed[1]],
    )
    chk(
        "HT-DECOR-FED",
        repetition[0] == [predicted[0]] * LANE_COUNT and min(lane_outputs[0]) >= gen_outputs,
        f"lanes at 1 through the non-bypassed decorrelators, one output per {gen_period} "
        f"cycles: every lane health test takes at least {gen_outputs} outputs in the "
        f"{gen_outputs * gen_period}-cycle graded window, and the decorrelator model "
        "complements every lane byte on each output, so no GENERATOR_i_HEALTH_STATUS "
        f"repetition bit sets at limit {gen_limit}; a bypassed chain sets it "
        "(architecture.adoc, Decorrelation and BIW Mixing; SP 800-90B 4.4.1)",
        predicted_active=predicted[0],
        predicted_bypassed=predicted[1],
        model_states=len(model_states),
        min_outputs=gen_outputs,
        lane_outputs=lane_outputs[0],
        status=[hex(s) for s in observed[0]],
    )

    # The bypassed leg leaves every chain at all ones, so the 12 lanes stay equal and each BIW
    # byte is f(v) = v*v + v, which is linear over GF(2) (architecture.adoc, Decorrelation and
    # BIW Mixing). Under ONES_BYTE_MASK, f(ONES_BYTE_MASK) = 0xFF, so when the active chain
    # complements each lane byte every 32-bit word is the complement of the word before it; a
    # bypassed chain gives a constant word.
    word_outputs = 6
    word_predicted = {}
    for bypass in (0, 1):
        verdicts = set()
        for state in (SR_MASK, *model_states):
            lane_bytes = _stuck1_lane_bytes(
                state, gen_period - 1, word_outputs + 2, bypass, ONES_BYTE_MASK
            )[2:]
            words = [EntropyBiwModel.gf256_muladd(v, v, v) * 0x01010101 for v in lane_bytes]
            verdicts.add(_repetition_fails(words, gen_limit, width=32))
        if len(verdicts) != 1:
            raise AssertionError(
                f"decorrelator model: the bypass={bypass} 32-bit repetition verdict depends on "
                f"the chain state: {verdicts}"
            )
        word_predicted[bypass] = verdicts.pop()
    if word_predicted[0] == word_predicted[1]:
        raise AssertionError(
            f"decorrelator model: the active and bypassed chains give the same 32-bit "
            f"repetition verdict {word_predicted[0]}"
        )
    await _set_byte_mask(tb, ONES_BYTE_MASK)
    word_counts = {}
    word_fails = {}
    word_strobes = {}
    for bypass in (0, 1):
        await tb.seq.write(
            reg.DECORRELATOR_CTRL_REG_ADDR,
            reg_pack(
                decor_fields, BYPASS=ALL_LANES if bypass else 0, SAMPLE_CLK_DIV=gen_period - 1
            ),
        )
        await ClockCycles(dut.clk, FLUSH_CYCLES + (window + 2) * gen_period)
        word_strobes[bypass] = 0
        fails_before = await tb.seq.read(reg.REPCNT_TOTAL_FAILS_REG_ADDR)
        counts = [await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)]
        for _ in range(word_outputs):
            if bypass:
                counts.append(await _next_count(tb, counts[-1], 4 * gen_period))
            else:
                strobes = _StrobeCounter(dut, dut.u_dut.health_test_valid_gated, 1)
                await ClockCycles(dut.clk, gen_period)
                word_strobes[bypass] += (await strobes.stop())[0]
                counts.append(await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR))
        word_counts[bypass] = counts
        word_fails[bypass] = (fails_before, await tb.seq.read(reg.REPCNT_TOTAL_FAILS_REG_ADDR))
    bypass_counts = word_counts[1]
    if not all(after == before + 1 for before, after in zip(bypass_counts, bypass_counts[1:])):
        raise AssertionError(
            f"CTRL-HT-DECOR-FED-WORD-BYPASS FAIL: a bypassed constant word does not raise "
            f"REPETITION_TEST_COUNT by 1 per output counts={bypass_counts}"
        )
    cocotb.log.info(
        "CTRL-HT-DECOR-FED-WORD-BYPASS PASS: the bypassed chain gives a constant word and "
        "REPETITION_TEST_COUNT rises by 1 per output counts=%s",
        "->".join(str(count) for count in bypass_counts),
    )
    fails_before, fails_after = word_fails[0]
    chk(
        "HT-DECOR-FED-WORD",
        word_counts[0] == [1] * (word_outputs + 1)
        and fails_after == fails_before
        and word_strobes[0] >= word_outputs,
        f"lanes at 1 through the non-bypassed decorrelators, one output per {gen_period} "
        "cycles, byte mask ONES_BYTE_MASK: the 32-bit health test takes at least "
        f"{word_outputs} words in the graded window, and the decorrelator model complements "
        "every 32-bit word, so REPETITION_TEST_COUNT reads 1 after every output and no "
        f"repetition failure counts at limit {gen_limit} (architecture.adoc, Decorrelation "
        "and BIW Mixing; SP 800-90B 4.4.1)",
        byte_mask=f"0x{ONES_BYTE_MASK:02x}",
        predicted_active=word_predicted[0],
        predicted_bypassed=word_predicted[1],
        min_outputs=word_outputs,
        word_outputs=word_strobes[0],
        counts="->".join(str(count) for count in word_counts[0]),
        repcnt_total_fails=f"{fails_before}->{fails_after}",
    )


@cocotb.test()
async def test_3_3_1_repetition_test_failure(dut):
    await _start(dut, "health_repetition_fail")
    monitor = _HealthMonitor(dut)
    dut.health_enable.value = REPETITION
    dut.health_repetition_limit.value = 3
    await ClockCycles(dut.clk, 2)
    before = monitor.take()
    for _ in range(5):
        await _word(dut, 0)
    status = int(dut.health_status.value)
    chk(
        "HT-REP-FAIL",
        before == 0 and status == STATUS_REPETITION,
        "five identical samples at limit 3 set the repetition status bit and no other; status "
        "clear before the first (architecture.adoc:127: bit 0 is the repetition count failure)",
        status_before=before,
        status=status,
    )


@cocotb.test()
async def test_3_3_2_apt_test_failure(dut):
    await _start(dut, "health_apt_fail")
    monitor = _HealthMonitor(dut)
    dut.health_enable.value = APT
    dut.health_apt_hi_limit.value = 2
    for _ in range(4):
        await _word(dut, ONES)
    before_wrap = monitor.take()
    status = await _wrap(dut)
    chk(
        "HT-APT-FAIL",
        before_wrap == 0 and status == STATUS_APT,
        "four all-ones samples exceed APT high limit 2: the APT status bit and no other sets "
        "at the window end, and nothing before it (architecture.adoc:125, :127: APT compares "
        "lane counts against the high threshold; bit 3 is the APT failure)",
        status_before_window_end=before_wrap,
        status=status,
    )


@cocotb.test()
async def test_3_3_3_markov_test_failure(dut):
    await _start(dut, "health_markov_fail")
    monitor = _HealthMonitor(dut)
    dut.health_enable.value = MARKOV
    dut.health_markov_01_limit.value = 1
    for word in (0, ONES, 0, ONES):
        await _word(dut, word)
    before_wrap = monitor.take()
    status = await _wrap(dut)
    chk(
        "HT-MARKOV-HI-FAIL",
        before_wrap == 0 and status == STATUS_MARKOV_HI,
        "two switching sample pairs per lane (OpenTitan entropy_src theory of operation, "
        "Markov Test) exceed Markov high limit 1 at the window end and not before it; low "
        "limit 0 does not fail",
        status_before_window_end=before_wrap,
        status=status,
    )

    # Only the low 16 lanes alternate, so the highest and lowest alternation counts differ.
    dut.health_enable.value = 0
    await ClockCycles(dut.clk, 2)
    dut.health_enable.value = MARKOV
    dut.health_markov_10_limit.value = 1
    monitor.take()
    for word in (0, 0xFFFF, 0, 0xFFFF):
        await _word(dut, word)
    before_wrap = monitor.take()
    counts = (int(dut.health_markov_01_count.value), int(dut.health_markov_10_count.value))
    status = await _wrap(dut)
    chk(
        "HT-MARKOV-HI-LO-SPLIT",
        before_wrap == 0 and counts == (2, 0) and status == STATUS_MARKOV_HI | STATUS_MARKOV_LO,
        "with 16 lanes alternating and 16 constant the highest alternation count reads 2 and "
        "the lowest 0, so high limit 1 and low limit 1 both fail at the window end "
        "(entropy_source.rdl MARKOV_TEST_COUNTS_0; OpenTitan entropy_src theory of operation, "
        "Markov Test: alternations are counted per sample pair)",
        status_before_window_end=before_wrap,
        counts=counts,
        status=status,
    )


@cocotb.test()
async def test_3_3_4_multiple_simultaneous_failures(dut):
    await _start(dut, "health_multiple_fail")
    monitor = _HealthMonitor(dut)
    dut.health_enable.value = ALL_TESTS
    dut.health_repetition_limit.value = 2
    dut.health_apt_hi_limit.value = 1
    dut.health_markov_01_limit.value = 0
    await ClockCycles(dut.clk, 2)
    before = monitor.take()
    for _ in range(4):
        await _word(dut, ONES)
    status = await _wrap(dut)
    chk(
        "HT-MULTIPLE-FAIL",
        before == 0 and status == STATUS_REPETITION | STATUS_APT,
        "four all-ones samples fail repetition (limit 2) and APT high (limit 1) together, and "
        "no other test; status clear before the first (architecture.adoc:127: bit 0 is the "
        "repetition failure, bit 3 the APT failure)",
        status_before=before,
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
            "with entropy_source.rdl RECOMMENDED_THRESHOLDS (firmware may copy RCT cutoff C into "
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
            "4.4.1 cutoff C; entropy_source.rdl RECOMMENDED_THRESHOLDS: firmware may copy C into "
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
        "RECOMMENDED_THRESHOLDS: firmware may copy C into REPETITION_LIMIT)",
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
    # Five words leave the Markov test in the middle of a sample pair at the clear, and the
    # last one differs from the first word driven after it.
    for value in (0x55555555, 0xAAAAAAAA, 0x55555555, ONES, 0x0000FFFF):
        await _word(dut, value)
    counts = (
        int(dut.health_repetition_count.value),
        int(dut.health_apt_hi_count.value),
        int(dut.health_markov_01_count.value),
    )
    chk(
        "HT-CLEAR-BEFORE",
        counts[0] == 3 and counts[1] == 4 and counts[2] > 0,
        "before the clear: repetition 3, APT high 4, Markov 01 above 0",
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
        counts[1:] == (0, 0) and counts[0] != before[0],
        "the clear clears the APT high and Markov 01 counts to 0 and moves the repetition "
        "count off its pre-clear value (architecture.adoc, Health Testing: the clear sets "
        '"the counts and previous samples of every test"; entropy_source.rdl CTRL.MODULE_ENABLE)',
        counts=f"{before}->{counts}",
    )
    cleared = counts[0]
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
    chk(
        "HT-CLEAR-REP-ZERO",
        cleared == 0,
        "the clear clears the repetition count to 0 before any new sample (architecture.adoc, "
        'Health Testing: the clear sets "the counts and previous samples of every test"; '
        "entropy_source.rdl CTRL.MODULE_ENABLE)",
        counts=f"{before[0]}->{cleared}",
    )


@cocotb.test()
async def test_3_5_4_enable_rise_in_bypass_clears_top_test(dut):
    """A MODULE_ENABLE rise in compressor bypass clears the clock-gated repetition count.

    All lanes hold 1 and MODULE_ENABLE is 0, so the enabled 32-bit tests count the stream
    (architecture.adoc, Health Testing). The switch from the ONES_BYTE_MASK stream to the zero
    stream changes every lane, so the count restarts at 1 and rises by 1 per output (SP 800-90B
    4.4.1). Bypass stops the tests' clock except on the MODULE_ENABLE rise, which clears them
    (architecture.adoc, introduction).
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
    strobes = _StrobeCounter(dut, dut.u_dut.u_generator_complex.entropy_byte_valid, LANE_COUNT)
    await ClockCycles(dut.clk, 2 * period)
    lane_outputs = await strobes.stop()
    held = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    chk(
        "HT-BYPASS-FROZEN",
        ctrl_bypass == ctrl | bypass
        and restart == 1
        and stale == 1 + outputs
        and held == stale
        and min(lane_outputs) >= 2,
        "with MODULE_ENABLE=0 the count restarts at 1 when every lane changes and counts "
        "each output; bypass freezes it while every lane delivers at least 2 more outputs",
        lane_outputs=lane_outputs,
        ctrl=f"0x{ctrl_bypass:08x}",
        counts=f"{aligned}->{restart}->{stale}->{held}",
        outputs=outputs,
    )

    await tb.seq.write(reg.CTRL_REG_ADDR, ctrl | bypass | enable)
    ctrl_rise = await tb.seq.read(reg.CTRL_REG_ADDR)
    cleared = await tb.seq.read(reg.REPETITION_TEST_COUNT_REG_ADDR)
    chk(
        "HT-BYPASS-RISE-CLEARS",
        ctrl_rise == ctrl | bypass | enable and cleared <= 1,
        "a MODULE_ENABLE rise with BYPASS_ENTROPY_COMPRESSOR still set takes the count from "
        "its held value to at most 1",
        ctrl=f"0x{ctrl_rise:08x}",
        counts=f"{stale}->{cleared}",
    )
    chk(
        "HT-BYPASS-RISE-REP-ZERO",
        cleared == 0,
        "a MODULE_ENABLE rise with BYPASS_ENTROPY_COMPRESSOR still set clears the repetition "
        "count to 0 before any new sample (architecture.adoc, Health Testing; "
        "entropy_source.rdl CTRL.MODULE_ENABLE: clears the counts and previous samples)",
        counts=f"{stale}->{cleared}",
    )


@cocotb.test()
async def test_3_6_1_health_intr_test_injection(dut):
    tb = await _start(dut, "health_interrupt")
    health_irq = reg_bit(reg.ENTROPY_SOURCE_INTR_STATUS_REG_FIELDS, "HEALTH_TEST_FAILED")
    await tb.seq.write(reg.INTR_ENABLE_REG_ADDR, health_irq)
    before = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_before = int(dut.irq.value)
    await tb.seq.write(reg.INTR_TEST_REG_ADDR, health_irq)
    await RisingEdge(dut.clk)
    status = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq = int(dut.irq.value)
    await tb.seq.write(reg.INTR_STATUS_REG_ADDR, health_irq)
    cleared = await tb.seq.read(reg.INTR_STATUS_REG_ADDR)
    irq_cleared = int(dut.irq.value)
    chk(
        "HT-INTR-TEST",
        not before & health_irq
        and irq_before == 0
        and status & health_irq
        and irq == 1
        and not cleared & health_irq
        and irq_cleared == 0,
        "INTR_TEST sets HEALTH_TEST_FAILED and irq from clear; W1C clears the bit and irq "
        "(entropy_source.rdl:218 INTR_TEST.HEALTH_TEST_FAILED; :112-115 INTR_STATUS level "
        "interrupt, write one to clear)",
        before=f"0x{before:08x}",
        irq_before=irq_before,
        irq_cleared=irq_cleared,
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
    settings = [(0x5AA, 0x055)]
    settings += [(1 << bit, 0) for bit in range(LANE_COUNT)]
    settings += [(0, 1 << bit) for bit in range(LANE_COUNT)]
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
            "SAMPLE_CLK_DETUNE (entropy_source.rdl:580, :585: DETUNE per noise ring while "
            "autotune is off, SAMPLE_CLK_DETUNE when any bit is set; architecture.adoc:89-90)",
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

    The failing lane latches its GENERATOR_i_HEALTH_STATUS bit and its detune toggles at least
    once: Entropy_Noise_Source_for_TRNG.pdf p.11 and the "toggles on fail" label in
    entropy-source-rosc-complex.svg. test_tune_fsm_edge_semantics grades the edge behaviour.
    Unbiased lanes are logged.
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
    lane_status_addr = getattr(reg, f"GENERATOR_{lane}_HEALTH_STATUS_REG_ADDR")
    edges = tb.count_detune_edges()
    # The repetition test has no window; its limit bounds how soon a stuck lane can fail.
    idle_samples = 2 * max(window_size, MAX_LIMIT)
    await ClockCycles(dut.clk, FLUSH_CYCLES)
    strobes = _StrobeCounter(dut, dut.u_dut.u_generator_complex.entropy_byte_valid, LANE_COUNT)
    await ClockCycles(dut.clk, idle_samples)
    outputs = (await strobes.stop())[lane]
    idle_status = await tb.seq.read(lane_status_addr)
    ctrl(
        "HT-AUTOTUNE-IDLE",
        outputs >= idle_samples and idle_status == 0 and edges[lane] == 0,
        f"{name}: with unbiased noise for two health-test windows and twice the repetition "
        "limit of lane outputs the lane status stays clear and its detune does not toggle",
        lane=lane,
        lane_outputs=outputs,
        lane_status=f"0x{idle_status:02x}",
        detune_edges=edges[lane],
    )
    tb.set_noise({lane: mode})
    status = await _wait_reg_bits(tb, lane_status_addr, status_bit)
    chk(
        "HT-AUTOTUNE",
        status & status_bit and edges[lane] >= 1,
        f"{name}: a lane held at {mode} fails its own test and its detune toggles "
        "(Entropy_Noise_Source_for_TRNG.pdf p.11; entropy-source-rosc-complex.svg)",
        lane=lane,
        lane_status=f"0x{status:02x}",
        detune_edges=edges[lane],
    )
    others = [
        await tb.seq.read(getattr(reg, f"GENERATOR_{other}_HEALTH_STATUS_REG_ADDR"))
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
    chk(
        "HT-TUNE-RESET-STATE",
        before == 0,
        "the standalone tune FSM state reads 0 before the first health-error rising edge "
        "(entropy_rosc_tune_fsm.sv tune_state_o: low after reset)",
        state=before,
    )
    chk(
        "HT-TUNE-TOGGLE",
        all(current != previous for previous, current in zip(states, states[1:], strict=False)),
        "each health-error rising edge toggles the tune FSM state",
        states=states,
    )


@cocotb.test()
async def test_tune_fsm_edge_semantics(dut):
    """The tune FSM toggles on a health-error rising edge only.

    Entropy_Noise_Source_for_TRNG.pdf p.11: "test fail transitions are not level sensitive but
    rather sensitive to test failure positive assertion", and the FSM stays in the new state
    until the next failure assertion; entropy-source-rosc-complex.svg labels the FSM "toggles on
    fail".
    """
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
        "the tune FSM toggles on the rising edge only, not while the error is held or falls "
        "(Entropy_Noise_Source_for_TRNG.pdf p.11; entropy-source-rosc-complex.svg)",
        states=(initial, toggled, held_high, held_low),
    )
