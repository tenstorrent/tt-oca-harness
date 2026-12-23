# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Counter and window semantics for the three health-test algorithms."""

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, ReadOnly, RisingEdge
from entropy_source_base_test import EntropySourceTb, chk, ctrl

ONES = 0xFFFFFFFF
# HEALTH_TEST_STATUS adaptive-proportion bit (entropy_source.rdl).
STATUS_APT = 1 << 3


async def _start(dut, name):
    tb = EntropySourceTb(dut, name)
    await tb.start()


async def _word(dut, value):
    dut.health_entropy.value = value
    dut.health_valid.value = 1
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.health_valid.value = 0


async def _window_end(dut) -> tuple[int, int]:
    """Raise the window wrap for one clock edge; return health_status and apt_fail_lo.

    Both are read once the wrap has settled, and no input changes before the edge.
    """
    dut.health_window_wrap.value = 1
    await ReadOnly()
    taken = int(dut.health_status.value), int(dut.health_apt_fail_lo.value)
    await RisingEdge(dut.clk)
    await FallingEdge(dut.clk)
    dut.health_window_wrap.value = 0
    return taken


def _markov_counts(dut) -> tuple[int, int]:
    """The highest and lowest per-lane alternation counts (entropy_source.rdl)."""
    return int(dut.health_markov_01_count.value), int(dut.health_markov_10_count.value)


@cocotb.test()
async def test_repetition_run_boundaries(dut):
    """At limit 4 the repetition test fails on the 4th identical sample (SP 800-90B 4.4.1,
    cutoff C counted from the first sample; entropy_source.rdl RECOMMENDED_THRESHOLDS lets
    firmware copy C into REPETITION_LIMIT), and a changed sample restarts the count at 1."""
    await _start(dut, "repetition_boundaries")
    limit = 4
    dut.health_repetition_limit.value = limit
    legs = []
    for leg, word in (("ones", ONES), ("zeros", 0)):
        dut.health_enable.value = 0
        await ClockCycles(dut.clk, 2)
        dut.health_enable.value = 0b001
        fails = []
        for _ in range(limit):
            await _word(dut, word)
            fails.append(int(dut.health_status.value) & 1)
        await _word(dut, word ^ ONES)
        legs.append((leg, word, fails, int(dut.health_repetition_count.value)))

    for leg, _, _, count in legs:
        chk(
            "HT-REP-RUN-RESTART",
            count == 1,
            f"leg {leg}: a changed sample restarts the count at 1",
            count=count,
        )
    for leg, word, fails, _ in legs:
        chk(
            "HT-REP-RUN-BOUNDARY",
            fails == [0] * (limit - 1) + [1],
            f"leg {leg}: at limit {limit} samples 1-3 pass and sample 4 fails",
            word=f"0x{word:08x}",
            fails=fails,
        )


@cocotb.test()
async def test_repetition_parallel_bit_patterns(dut):
    await _start(dut, "repetition_patterns")
    dut.health_enable.value = 0b001
    dut.health_repetition_limit.value = 0xFF
    counts = []
    for pattern in (0, ONES, 0xAAAAAAAA, 0x55555555, 0xCCCCCCCC):
        await _word(dut, pattern)
        counts.append(int(dut.health_repetition_count.value))
    count_error = int(dut.health_count_error.value)
    chk(
        "HT-REP-PATTERNS",
        counts[1:] == [1, 2, 1, 2] and count_error == 0,
        "after each of words 2 to 5 the count is the highest run among the 32 lanes: 1 after a "
        "word that changes every lane and 2 after a word that holds some lanes, with no counter "
        "error (entropy_source.rdl REPETITION_TEST_COUNT; SP 800-90B 4.4.1); HT-REP-FIRST-COUNT "
        "grades the count of a first sample",
        counts_after_each_word=counts,
        count_error=count_error,
    )


@cocotb.test()
async def test_apt_window_boundaries(dut):
    await _start(dut, "apt_window")
    dut.health_enable.value = 0b010
    dut.health_apt_hi_limit.value = 4
    dut.health_apt_lo_limit.value = 4
    for _ in range(4):
        await _word(dut, ONES)
    counts = (int(dut.health_apt_hi_count.value), int(dut.health_apt_lo_count.value))
    status, _ = await _window_end(dut)
    after = int(dut.health_apt_hi_count.value)
    chk(
        "HT-APT-WINDOW",
        counts == (4, 4) and status == 0 and after == 0,
        "four all-ones samples give every lane one-count 4, which is within low limit 4 and "
        "high limit 4 at the window end, and the window end clears the count "
        "(entropy_source.rdl APT_PROPORTION_1BIT, APT_PROPORTION_LO, APT_PATTERN_COUNT_1BIT)",
        counts=counts,
        highest_after=after,
        status=status,
    )
    for _ in range(5):
        await _word(dut, ONES)
    count = int(dut.health_apt_hi_count.value)
    status, fail_lo = await _window_end(dut)
    chk(
        "HT-APT-HIGH-BOUNDARY",
        count == 5 and status == STATUS_APT and fail_lo == 0,
        "five all-ones samples give one-count 5, one above high limit 4, so the high side fails "
        "at the window end (entropy_source.rdl APT_PROPORTION_1BIT)",
        count=count,
        apt_fail_lo=fail_lo,
        status=status,
    )
    for _ in range(3):
        await _word(dut, ONES)
    counts = (int(dut.health_apt_hi_count.value), int(dut.health_apt_lo_count.value))
    status, fail_lo = await _window_end(dut)
    chk(
        "HT-APT-LOW-BOUNDARY",
        counts == (3, 3) and status == STATUS_APT and fail_lo == 1,
        "three all-ones samples give every lane one-count 3, one below low limit 4, so the low "
        "side fails at the window end (entropy_source.rdl APT_PROPORTION_LO)",
        counts=counts,
        apt_fail_lo=fail_lo,
        status=status,
    )


@cocotb.test()
async def test_apt_low_failure(dut):
    await _start(dut, "apt_low_failure")
    dut.health_enable.value = 0b010
    dut.health_apt_hi_limit.value = 0xFFFF
    dut.health_apt_lo_limit.value = 3
    before = 0
    for word in (ONES, ONES, 0, 0):
        await _word(dut, word)
        before |= int(dut.health_status.value)
    counts = (int(dut.health_apt_hi_count.value), int(dut.health_apt_lo_count.value))
    status, fail_lo = await _window_end(dut)
    chk(
        "HT-APT-LOW-FAIL",
        counts == (2, 2) and before == 0 and fail_lo == 1 and status == STATUS_APT,
        "two all-ones and two all-zero samples give every lane one-count 2, below low limit "
        "3, so the low side fails at the window end and not before (entropy_source.rdl "
        "APT_PROPORTION_LO, APT_PATTERN_COUNT_2BIT)",
        counts=counts,
        status_before_window_end=before,
        apt_fail_lo=fail_lo,
        status=status,
    )


@cocotb.test()
async def test_markov_transition_counts(dut):
    await _start(dut, "markov_counts")
    dut.health_enable.value = 0b100
    dut.health_markov_01_limit.value = 0xFFFF
    dut.health_markov_10_limit.value = 0
    for word in (0, ONES, 0, ONES):
        await _word(dut, word)
    counts = _markov_counts(dut)
    chk(
        "HT-MARKOV-COUNT",
        counts == (2, 2),
        "four alternating samples make two switching sample pairs on every lane, so the "
        "highest and lowest alternation counts are 2 (OpenTitan entropy_src theory of "
        "operation, Markov Test; entropy_source.rdl MARKOV_TEST_COUNTS_0)",
        counts=counts,
    )


@cocotb.test()
async def test_markov_pattern_battery(dut):
    await _start(dut, "markov_pattern_battery")
    dut.health_markov_01_limit.value = 0xFFFF
    dut.health_markov_10_limit.value = 0
    legs = (
        ("stuck", (ONES,) * 6, 6, (0, 0)),
        ("alternating", (0, ONES) * 3, 3, (3, 3)),
        ("blocked", (0, 0, ONES, ONES, 0, 0), 2, (0, 0)),
    )
    for leg, words, ones, expected in legs:
        dut.health_enable.value = 0
        await ClockCycles(dut.clk, 2)
        # The APT test beside Markov counts the all-ones words that each lane takes.
        dut.health_enable.value = 0b110
        for word in words:
            await _word(dut, word)
        taken = int(dut.health_apt_hi_count.value)
        ctrl(
            "HT-MARKOV-WORDS",
            taken == ones,
            f"leg {leg}: every all-ones word of the pattern is sampled",
            apt_one_count=taken,
            expected=ones,
        )
        counts = _markov_counts(dut)
        chk(
            "HT-MARKOV-PATTERN",
            counts == expected,
            f"leg {leg}: the highest and lowest alternation counts equal the switching sample "
            "pairs of the pattern (OpenTitan entropy_src theory of operation, Markov Test; "
            "entropy_source.rdl MARKOV_TEST_COUNTS_0)",
            counts=counts,
            expected=expected,
        )


@cocotb.test()
async def test_markov_window_reset(dut):
    await _start(dut, "markov_window")
    dut.health_enable.value = 0b100
    dut.health_markov_01_limit.value = 0xFFFF
    dut.health_markov_10_limit.value = 0
    for word in (0, ONES, 0):
        await _word(dut, word)
    before = _markov_counts(dut)
    await _window_end(dut)
    after = _markov_counts(dut)
    chk(
        "HT-MARKOV-WINDOW-CLEAR",
        before == (1, 1) and after == (0, 0),
        "three alternating samples complete one switching sample pair on every lane, and the "
        "window end clears both alternation counts (entropy_source.rdl MARKOV_TEST_COUNTS_0)",
        counts=f"{before}->{after}",
    )
