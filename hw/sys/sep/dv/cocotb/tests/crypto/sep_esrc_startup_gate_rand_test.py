# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ESRC boot gate, idle hold and the restart of startup testing by MODULE_ENABLE.

Contract:
  * ``CTRL.MODULE_ENABLE`` starts startup health testing, and clearing it holds
    the main state machine idle
    (``hw/ip/entropy_source/regs/gen/adoc/entropy_source.adoc:112``,
    ``MAIN_SM_STATUS.IDLE`` at ``:412``).
  * ``MAIN_SM_STATUS.BOOT_PHASE_DONE`` reports a passing startup window and
    permits entropy output (``entropy_source.adoc:409``). The boot gate qualifies
    the whitener input, the uncompressed-byte path and the BIW observe FIFO; the
    32-bit health test sees the stream ungated
    (``hw/ip/entropy_source/doc/architecture.adoc:40-43``;
    ``BIW_OBS_CTRL.RAW_ENABLE`` at ``entropy_source.adoc:792``).
  * ``SHA256_STATUS.BUSY`` is set while SHA-256 processing or digest output is
    active (``entropy_source.adoc:209``).
  * ``HEALTH_TEST_STATUS`` bit 0 latches a 32-bit stream repetition failure
    (``hw/ip/entropy_source/regs/entropy_source.rdl:352``).
  * The five total-failure counters count since the last ``MODULE_ENABLE``
    rising edge (``entropy_source.rdl:821-861``), and a disable and re-enable
    restarts startup health testing: the rise clears the window counter, the
    test counts and the latched mid-window failure, so ``BOOT_PHASE_DONE`` sets
    only after one whole passing window of samples taken after it
    (``entropy_source.adoc:112``, ``CTRL.MODULE_ENABLE``;
    ``architecture.adoc:125``). A falling edge is not that edge, so it does not
    clear a counter.

Run mode: no_cpu (``lsu_stub_all_live``), real fuse sense of a TEST_DEV image
with ``SIP_DIS`` = ``SYS_DIS`` = 0, ``+esrc_noise_force``. ``SW_RESET_N`` baseline 0x20: the TRNG domain runs, the
Key Manager and every engine stay in reset. The noise model drives
``esrc_noise_ext_i`` from before the first TRNG reset release to the end of the
leaf (``env/sep_esrc_pattern_noise.py``); every start writes
``DECORRELATOR_CTRL.BYPASS`` on all lanes, so each lane byte is the held bit.

Start: TRNG reset; ``MODULE_ENABLE`` = 0; ``ALERT_THRESHOLD`` = 0, BYPASS, the
clean limits of the reset window 2048, ``BIW_OBS_CTRL.RAW_ENABLE``; the noise of
the leg; ``MODULE_ENABLE`` = 1 at t0. With ``balanced`` on every lane the startup
window passes by construction; with stuck0 it fails. A poll reads
``BIW_OBS_STATUS.LEVEL``, ``FIFO_STATUS.LEVEL`` and ``MAIN_SM_STATUS`` back to back.

Randomization (``SepSeededRng`` from the run seed, drawn before any stimulus):
the ``balanced`` masks and permutation, the order of the three toggle moments,
the fall instant of each moment (at the boot and after_boot moments a fraction
of the clean boot time of the same seed, at the bad_pattern moment W/4 + 128 to
W/2 strobes after a window end), the ``RAW_ENABLE`` value of each toggle leg, and the lane codes and
word positions of the window-fail pattern (per 64 words: 52 words with every
lane 1, 4 with every lane 0, and 8 mixed words that set every lane triple to
exactly two ones at least once, so it fails both adaptive-proportion limits
under any lane map of the BIW stage).

Checkers:
  CHK-BOOT-CLEAN    every poll with a level above 0 reads BOOT_PHASE_DONE = 1.
                    Control: both levels rise after the gate opens.
  CHK-BOOT-BAD      stuck0 start, hold of 3 t_boot: BOOT_PHASE_DONE 0, both
                    levels 0, no strobe on ``esrc_whiten_push_o`` or
                    ``esrc_compress_vld_o``, HEALTH_TEST_STATUS bit 0 = 1.
                    Control: the clean start shows levels and tap strobes, and
                    ``BIW_OBS_CTRL.RAW_ENABLE`` reads 1 before the stuck0 enable
                    (CTRL-BOOT-BAD; its reset value 0 also keeps the BIW level 0);
                    after the enable ``CTRL.MODULE_ENABLE`` reads 1 and
                    MAIN_SM_STATUS.IDLE reads 0 (CTRL-BOOT-BAD-EN).
  CHK-BOOT-IDLE     after MODULE_ENABLE = 0: IDLE = 1, and after BUSY = 0 and a
                    drain the FIFO stays empty and the stream tap silent for
                    3 t_fill. Control: IDLE 0 and a level above 0 before.
  CHK-BOOT-RESTART  after the rise every counter that read non-zero before the
                    fall reads 0 at once, and BOOT_PHASE_DONE returns to 1 from
                    W - 64 to W + 64 strobes after the rise: the rise clears the
                    window counter and the failure latched by the bad start, so
                    the first window of clean samples after it passes
                    (``entropy_source.adoc:112``; ``architecture.adoc:40-41``,
                    ``:125``).
                    Control: REPCNT_TOTAL_FAILS and APT_LO_TOTAL_FAILS read
                    non-zero before (the stuck0 start fails both). The clean
                    limits pass every count of a stuck0 stream on the APT high
                    and Markov testers, so their three counters read 0 and are
                    not shown kept or cleared here.
  CHK-BOOT-FALL-KEEP in the same leg, the five counters read after the
                    MODULE_ENABLE = 0 write and before the rise are each at least
                    their value before the fall (no clear at the fall). Control:
                    CTRL-BOOT-RESTART, REPCNT_TOTAL_FAILS and APT_LO_TOTAL_FAILS
                    non-zero before. The
                    values after the fall are also logged as INFO-BOOT-COUNTERS:
                    graded by CHK-BOOT-FALL-KEEP; no open specification question.
  CHK-BOOT-TOGGLE   per drawn moment (boot, after_boot, bad_pattern): IDLE = 1
                    after the fall; after the rise every counter that read
                    non-zero before the fall reads 0 at once, the first
                    MAIN_SM_STATUS read reads BOOT_PHASE_DONE 0, and
                    BOOT_PHASE_DONE returns to 1 from W - 64 to W + 64 strobes
                    after the rise: a disable and re-enable restarts startup health
                    testing and the gate opens after one whole window of samples
                    taken after the rise (``entropy_source.adoc:112``;
                    ``architecture.adoc:125``), not at the end of the old one
                    resumed; the rise also clears the window counts and the latched
                    failure, so at the bad_pattern moment the first window of clean
                    samples passes (``architecture.adoc:40-41``). At the boot
                    moment the fall comes 10% to 50% of the clean boot time after
                    the window-fail read below, so inside the second startup
                    window, and an old window resumed ends more than 64 strobes
                    short. At the bad_pattern moment stuck1 runs on every lane
                    until APT_HI_TOTAL_FAILS reads above its value before, a
                    window end, then W/4 + 128 to W/2 strobes more up to the fall,
                    and the rise comes fewer than W - 64 strobes after that window
                    end (the window counter keeps running while MODULE_ENABLE is
                    0, ``architecture.adoc:125``). A DUT that keeps the test
                    counts through the rise reads a first-window one count of at
                    least W/4 + 128 + W/2, above the limit 3W/4
                    (``entropy_source.rdl:394``), and opens the gate about a
                    window late; one that keeps the window counter ends the old
                    window early; one that keeps the latched failure (stuck1
                    trips REPCNT) opens late: each fails the bound on every
                    seed. The rise clears the counts and
                    previous samples of every test (``architecture.adoc:125``), so
                    a stuck1 sample still in the pipeline at the bad_pattern
                    moment starts a new run far below the repetition limit:
                    REPCNT_TOTAL_FAILS reads 0 again when BOOT_PHASE_DONE reads 1
                    (``rep_at_boot_done``). The other four counters at
                    BOOT_PHASE_DONE are logged as INFO-BOOT-COUNTERS only.
                    At the boot and after_boot moments the window-fail pattern
                    runs until APT_HI_TOTAL_FAILS and APT_LO_TOTAL_FAILS read
                    above 0, then ``balanced`` (at the boot moment from t0, so
                    the first startup window fails and the fall instant counts
                    from that read; at the after_boot moment after
                    BOOT_PHASE_DONE). So every moment has counters above 0 at
                    the fall, and the line lists them (``graded``).
                    Control: IDLE 0 before the fall; the boot moment reads
                    BOOT_PHASE_DONE 0 last; boot and after_boot read both APT
                    totals above 0 (leg=window_fail); bad_pattern reads
                    APT_HI_TOTAL_FAILS and REPCNT_TOTAL_FAILS above 0 before the
                    fall, at least W/4 + 128 stuck1 strobes from the window end
                    to the fall, and the rise fewer than W - 64 strobes after it.
  CHK-BOOT-TRANSIENT clean start with ``RAW_ENABLE`` 0; strobes W/4 to W/4 +
                    REPETITION_LIMIT + 8 after the enable carry stuck0, then the lanes
                    return to ``balanced``, so the run ends before strobe W/2 and only
                    the first window fails. Two grades (architecture.adoc:40-41: the gate
                    passes only after a passing boot window; entropy_source.rdl
                    BOOT_PHASE_DONE):
                    half=closed, from the enable to strobe W: BOOT_PHASE_DONE 0 and
                    FIFO LEVEL 0 at every poll, no strobe on ``esrc_compress_vld_o`` or
                    ``esrc_whiten_push_o``;
                    half=opens, within 4W strobes of the enable (3 windows after the
                    failing window) and no earlier than W strobes after the first stuck0
                    strobe (the failing window ends at or after the failure and a whole
                    passing window follows it): BOOT_PHASE_DONE reads 1, then the stream
                    tap shows a word, no earlier than the first poll that read
                    BOOT_PHASE_DONE 1.
                    Control: CTRL-BOOT-TRANSIENT, HEALTH_TEST_STATUS bit 0 reads 0 at a
                    poll before strobe W/4 and 1 at a poll before strobe W/2.
  CHK-BOOT-ONE-WINDOW in the transient leg: BOOT_PHASE_DONE reads 1 no later than
                    strobe stuck_first + 2W + 64 after the enable. The window that
                    holds the first stuck0 strobe fails and ends by stuck_first + W,
                    and the gate opens after one passing boot window
                    (``hw/ip/entropy_source/doc/architecture.adoc``:40-41; the enable
                    restarts startup testing, :125, :227-228). The two-window rule of
                    ``vendor/lowRISC/opentitan/upstream/hw/ip/entropy_src/doc/
                    theory_of_operation.md``:41-46 is the FIPS startup test, which
                    this block has no register to select. A gate that waits for two
                    passing windows opens near strobe 3W and fails. The same line
                    logs the strobes from the end of the stuck0 run to that read.
Every bound is a multiple of a clean time of the same seed and is logged.
Logged only: INFO-ESRC-SM-STATE, each new MAIN_SM_STATUS.STATE value a poll reads
(not graded; no open specification question).
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles
from env.sep_bit_watch import SepBitWatch
from env.sep_chk_log import SepChkLog
from env.sep_esrc_pattern_noise import (
    PERIOD,
    Balanced,
    EsrcStrobeTimeout,
    Ones,
    SepEsrcPatternNoise,
    Stuck,
    balanced_lanes,
    describe,
)
from env.sep_fcov_gate import close_graded_window, open_graded_window
from env.sep_seeded_rng import SepSeededRng
from env.sep_trial_wait import TrialTimeout, poll_until
from sep_base_test import sep_base_test
from sep_reg_meta import ENTROPY_SOURCE, sym
from seq_lib.sep_axi_reg_driver import SepAxiRegDriver
from seq_lib.sep_esrc_bringup_seq import (
    ESRC_ALERT_THRESHOLD,
    ESRC_APT_PROPORTION_1BIT,
    ESRC_APT_PROPORTION_LO,
    ESRC_BIW_OBS_CTRL,
    ESRC_CTRL,
    ESRC_DECORRELATOR_CTRL,
    ESRC_FIFO_RDATA,
    ESRC_FIFO_STATUS,
    ESRC_HEALTH_TEST_CTRL,
    ESRC_HEALTH_TEST_STATUS,
    ESRC_HEALTH_TEST_WINDOW_SIZE,
    ESRC_MAIN_SM_STATUS,
    ESRC_MARKOV_TEST_PROB_THRESHOLDS,
)
from seq_lib.sep_esrc_clean_start_seq import (
    BYPASS_ALL,
    LATENCY_FACTOR,
    SepEsrcCleanStart,
    SepEsrcLeafSetup,
    clean_limits,
)

TEST = "sep_esrc_startup_gate_rand_test"

WINDOW = 2048
# Strobes by which the first poll that reads a passing window after a rise may
# differ from one whole window: the enable write, the gate pipeline and the poll
# (test parameter, the same slack as the 2W + 64 bound of the clean leg).
BOOT_RISE_SLACK = 64
ONE_WINDOW_MIN = WINDOW - BOOT_RISE_SLACK
ONE_WINDOW_MAX = WINDOW + BOOT_RISE_SLACK
BOOT_FALL_MIN_PM = 100
# Bad-pattern moment: the fall comes BAD_FALL_MIN to BAD_FALL_MAX strobes of stuck1
# after an APT_HI_TOTAL_FAILS increment, which marks a window end. A per-lane one
# count kept through the rise is then at least BAD_FALL_MIN + W/2 after one window of
# balanced samples, above the clean APT_PROPORTION_1BIT limit 3W/4
# (entropy_source.rdl:394). The window counter keeps running while MODULE_ENABLE
# is 0 (architecture.adoc:125). The control requires the rise fewer than
# W - BOOT_RISE_SLACK strobes after that window end, so no window ends between the
# increment and the rise, and an old window resumed after the rise ends early.
BAD_FALL_MIN = WINDOW // 4 + 128
BAD_FALL_MAX = WINDOW // 2
NUM_LANES = 12
MOMENTS = ("boot", "after_boot", "bad_pattern")
BASELINE_PARK = ("otbn", "aes", "hmac", "kmac", "abr")

ESRC_BIW_OBS_STATUS = sym("ENTROPY_SOURCE_BIW_OBS_STATUS_REG_ADDR")
ESRC_SHA256_STATUS = sym("ENTROPY_SOURCE_SHA256_STATUS_REG_ADDR")
TOTALS = (
    ("rep", "REPCNT_TOTAL_FAILS"),
    ("apt_hi", "APT_HI_TOTAL_FAILS"),
    ("apt_lo", "APT_LO_TOTAL_FAILS"),
    ("mkv_hi", "MARKOV_HI_TOTAL_FAILS"),
    ("mkv_lo", "MARKOV_LO_TOTAL_FAILS"),
)
TOTAL_ADDR = {k: sym(f"ENTROPY_SOURCE_{r}_REG_ADDR") for k, r in TOTALS}
TOTAL_REG = dict(TOTALS)


def _fm(reg: str, field: str) -> tuple[int, int]:
    meta = ENTROPY_SOURCE.fields(reg)[field]
    return meta["bm"], meta["bp"]


def _one_window(strobes: int) -> bool:
    return ONE_WINDOW_MIN <= strobes <= ONE_WINDOW_MAX


def _fld(reg: str, field: str, value: int) -> int:
    bm, bp = _fm(reg, field)
    return (value & bm) >> bp


SM_IDLE, _ = _fm("MAIN_SM_STATUS", "IDLE")
SM_BOOT, _ = _fm("MAIN_SM_STATUS", "BOOT_PHASE_DONE")
SHA_BUSY, _ = _fm("SHA256_STATUS", "BUSY")

# Outer caps of a first latency measurement: a cap, never a contract.
FIRST_LATENCY_CAP = 20_000
HOLD_FACTOR = 3
# Transient leg: the stuck0 run starts at this strobe after the enable and is
# REPETITION_LIMIT + TRANSIENT_EXTRA strobes long (test parameters); the closed half
# spans one window from the enable, the open half TRANSIENT_WINDOWS windows.
TRANSIENT_START = WINDOW // 4
TRANSIENT_EXTRA = 8
TRANSIENT_WINDOWS = 4
# Strobes past stuck_first + 2W allowed for the MAIN_SM_STATUS poll that reads
# BOOT_PHASE_DONE 1; fewer than the REPETITION_LIMIT + TRANSIENT_EXTRA strobes of
# the stuck0 run.
BOOT_DONE_MARGIN = 64
MAX_POPS = 4 * 64
PRE_CLEAN_MAX = 16
# Window-fail pattern of the boot and after_boot moments. The 32-bit tester reads
# the BIW output and compares the highest and lowest per-bit one count of a window
# with its limits (architecture.adoc:116, :123, :125). Each output byte is
# y = a*b + c in GF(2^8) of three lane bytes (:116); no specification text states
# which lanes, or which roles, feed which byte, so the pattern holds under every
# such map. With BYPASS a lane byte is 0x00 or 0xFF. Three 0xFF inputs give
# 0xFF*0xFF + 0xFF = 0xEC (0x1B polynomial), exactly two give 0xFF*0xFF = 0x13
# (a and b) or 0xFF (c and one factor), none or one give 0x00 or 0xFF.
# Each lane has a distinct 4-bit code. Of every 64 words, WF_MIXED_WORDS are
# mixed: mixed word 2b + v sets the lanes whose code bit b is 1 - v. Three
# distinct codes differ in some bit b, so for every byte one of the two mixed
# words of b sets exactly two of its three lanes, and bits 0, 1 and 4 (0x13) read
# 1 in that word. WF_ZERO_WORDS words set no lane and end every run of ones within
# 64 words. The other 52 words set every lane, so bits 2, 3, 5, 6 and 7 (0xEC)
# read 1 at least 13W/16 times per window, above the clean APT_PROPORTION_1BIT of
# 3W/4. Bits 0, 1 and 4 read 1 only in mixed words, at most W/8 times, below the
# clean APT_PROPORTION_LO of W/4, and at least once per 64 words, so no run
# reaches 128 words. Every run is below REPETITION_LIMIT and the clean Markov
# limits pass every count, so only the two adaptive-proportion totals count.
WF_CODE_BITS = 4
WF_MIXED_WORDS = 2 * WF_CODE_BITS
WF_ZERO_WORDS = 4


@dataclass(frozen=True)
class Plan:
    seed: int
    balanced: tuple[Balanced, ...]
    order: tuple[str, ...]
    boot_pm: int
    after_boot_pm: int
    bad_pattern_pm: int
    raw: tuple[int, int, int]
    window_fail: tuple[Ones, ...]

    @property
    def bad_fall_strobes(self) -> int:
        return BAD_FALL_MIN + self.bad_pattern_pm * (BAD_FALL_MAX - BAD_FALL_MIN) // 1000

    def describe(self) -> str:
        return (
            f"order={','.join(self.order)} boot_fall_pm={self.boot_pm} "
            f"after_boot_delay_pm={self.after_boot_pm} "
            f"bad_pattern_fall_strobes={self.bad_fall_strobes} "
            f"raw_enable={list(self.raw)} window={WINDOW} {describe(self.balanced)} "
            f"window_fail: {describe(self.window_fail)}"
        )


def draw_plan(seed: int) -> Plan:
    """Every draw of the leaf, in a fixed order, with no simulator access."""
    rng = SepSeededRng(seed)
    balanced = tuple(balanced_lanes(rng))
    order = list(MOMENTS)
    rng.shuffle(order)
    # Fractions in per mille of the clean t_boot of the same seed; scaled at run time.
    # The boot fall comes at least BOOT_FALL_MIN_PM of the clean boot time after the
    # window-fail read, so an old window resumed after the rise ends more than
    # BOOT_RISE_SLACK strobes short of a whole window and fails the one-window floor
    # of CHK-BOOT-TOGGLE.
    boot_pm = rng.randrange(BOOT_FALL_MIN_PM, 500)
    after_boot_pm = rng.randrange(0, 1001)
    bad_pattern_pm = rng.randrange(0, 1001)
    raw = (rng.getrandbits(1), rng.getrandbits(1), rng.getrandbits(1))
    codes = rng.sample(range(1 << WF_CODE_BITS), NUM_LANES)
    words = rng.sample(range(PERIOD), PERIOD)
    mixed, ones = words[:WF_MIXED_WORDS], words[WF_MIXED_WORDS + WF_ZERO_WORDS :]
    window_fail = tuple(
        Ones(
            f"wf_code{code:x}",
            frozenset(ones) | {n for i, n in enumerate(mixed) if (code >> (i // 2) & 1) != (i & 1)},
        )
        for code in codes
    )
    return Plan(
        seed, balanced, tuple(order), boot_pm, after_boot_pm, bad_pattern_pm, raw, window_fail
    )


class _Esrc(SepAxiRegDriver):
    _DRIVER_TAG = "ESRC"


@dataclass
class Poll:
    biw: int
    fifo: int
    sm: int
    clk: int

    @property
    def done(self) -> int:
        return _fld("MAIN_SM_STATUS", "BOOT_PHASE_DONE", self.sm)

    @property
    def idle(self) -> int:
        return _fld("MAIN_SM_STATUS", "IDLE", self.sm)


@pyuvm.test()
class sep_esrc_startup_gate_rand_test(sep_base_test):
    """Boot gate on clean and failing starts, idle hold, counter restart, three toggles."""

    required_evidence = (
        "CHK-BOOT-CLEAN",
        "CHK-BOOT-BAD",
        "CHK-BOOT-IDLE",
        "CHK-BOOT-RESTART",
        "CHK-BOOT-FALL-KEEP",
        "CHK-BOOT-TOGGLE",
        "CHK-BOOT-TRANSIENT",
        "CHK-BOOT-ONE-WINDOW",
    )

    async def run_scenario(self) -> None:
        dut = cocotb.top
        self.write_esrc_fifo_access_image()
        await self.bring_up_no_cpu(park=BASELINE_PARK)
        seed = self.random_seed()
        plan = draw_plan(seed)
        self.plan = plan
        self.logger.info("PLAN seed=%d %s", seed, plan.describe())
        self.logger.info("BASELINE sw_reset_n=0x%02x", self.swrst.value)
        self.chk = SepChkLog(self, TEST, seed)
        self._last_state: int | None = None
        self.esrc = _Esrc(self)
        self.clk = SepBitWatch(dut.rst_ni, {"rst_ni": 0}, name="clk_count").start()
        self.whiten = SepBitWatch(dut.esrc_whiten_push_o, name="esrc_whiten_push_o").start()
        self.vld = SepBitWatch(dut.esrc_compress_vld_o, name="esrc_compress_vld_o").start()
        self.noise = SepEsrcPatternNoise(logger=self.logger)
        # The noise runs from before the first TRNG reset release (the testers run from it).
        self.noise.start(list(plan.balanced))
        self.setup = SepEsrcLeafSetup(self, self.swrst, self.noise)
        self.idle_clean: int | None = None
        self.t_boot = 0
        self.t_fill = 0
        self.ctrl_whiten = 0
        self.ctrl_vld = 0
        self.ctrl_fifo_max = 0
        self.ctrl_biw_max = 0

        # A set-up or strobe wait that times out inside a leg fails the check of that
        # leg (reason=timeout) and the leaf goes on with the next leg.
        await self._guard(self._clean_leg(), "BOOT-CLEAN")
        await self._guard(self._idle_leg(), "BOOT-IDLE")
        await self._guard(self._bad_leg(), "BOOT-BAD")
        await self._guard(self._restart_leg(), "BOOT-RESTART")
        for i, moment in enumerate(plan.order):
            await self._guard(self._toggle_leg(moment, plan.raw[i]), "BOOT-TOGGLE", moment=moment)
        await self._guard(self._transient_leg(), "BOOT-TRANSIENT")
        close_graded_window(self.logger)

        self.noise.byte_check(False)
        await self.noise.stop()
        await self.whiten.stop()
        await self.vld.stop()
        await self.clk.stop()
        self.chk.finish()

    async def _guard(self, coro, check: str, **fields) -> None:
        """Run one leg; a set-up or strobe timeout fails ``check`` with the reason."""
        try:
            await coro
        except (TrialTimeout, EsrcStrobeTimeout) as exc:
            close_graded_window(self.logger)
            self.noise.byte_check(False)
            what = exc.what if isinstance(exc, TrialTimeout) else "strobes"
            self.chk.ok(check, False, reason=f"timeout:{what}", bound=exc.bound, **fields)

    # --- bus, polls, waits -----------------------------------------------------
    def _now(self) -> int:
        return self.clk.clk

    async def _rd(self, addr: int) -> int:
        return await self.esrc._rd(addr)

    async def _wr(self, addr: int, data: int) -> None:
        await self.esrc._wr(addr, data)

    async def _poll(self) -> Poll:
        biw = await self._rd(ESRC_BIW_OBS_STATUS)
        fifo = await self._rd(ESRC_FIFO_STATUS)
        sm = await self._rd(ESRC_MAIN_SM_STATUS)
        state = _fld("MAIN_SM_STATUS", "STATE", sm)
        if state != self._last_state:
            self._last_state = state
            self.chk.info(
                "ESRC-SM-STATE",
                state=f"0x{state:03x}",
                idle=_fld("MAIN_SM_STATUS", "IDLE", sm),
                boot_phase_done=_fld("MAIN_SM_STATUS", "BOOT_PHASE_DONE", sm),
                alert=_fld("MAIN_SM_STATUS", "ALERT", sm),
                clk=self._now(),
            )
        return Poll(
            _fld("BIW_OBS_STATUS", "LEVEL", biw),
            _fld("FIFO_STATUS", "LEVEL", fifo),
            sm & ENTROPY_SOURCE.mask("MAIN_SM_STATUS"),
            self._now(),
        )

    async def _sm(self) -> int:
        return await self._rd(ESRC_MAIN_SM_STATUS)

    async def _fifo_level(self) -> int:
        return _fld("FIFO_STATUS", "LEVEL", await self._rd(ESRC_FIFO_STATUS))

    async def _enable(self, value: int) -> None:
        await self._wr(ESRC_CTRL, ENTROPY_SOURCE.value("CTRL", MODULE_ENABLE=value))

    async def _totals(self) -> dict[str, int]:
        out = {}
        for key, reg in TOTALS:
            out[key] = _fld(reg, "FAIL_COUNT", await self._rd(TOTAL_ADDR[key]))
        return out

    @staticmethod
    def _fmt_totals(t: dict[str, int] | None) -> str:
        if t is None:
            return "na"
        return "_".join(str(t[k]) for k, _ in TOTALS)

    async def _drain(self) -> bool:
        """Pop FIFO_RDATA until FIFO_STATUS.LEVEL reads 0 (pops only a non-empty FIFO)."""
        pops = 0
        while pops <= MAX_POPS:
            level = await self._fifo_level()
            if level == 0:
                return True
            for _ in range(level):
                await self._rd(ESRC_FIFO_RDATA)
                pops += 1
        return False

    async def _wait_idle(self, what: str) -> tuple[bool, int, int]:
        """Poll MAIN_SM_STATUS.IDLE to 1. Returns (matched, clocks, bound)."""
        bound = (
            FIRST_LATENCY_CAP
            if self.idle_clean is None
            else LATENCY_FACTOR * max(1, self.idle_clean)
        )
        t = self._now()
        ok, samples = await poll_until(self._sm, self._now, SM_IDLE, SM_IDLE, bound)
        clocks = (samples[-1][0] if samples else self._now()) - t
        if ok and self.idle_clean is None:
            self.idle_clean = max(1, clocks)
        self.logger.info("%s idle ok=%d clk=%d bound=%d", what, ok, clocks, bound)
        return ok, clocks, bound

    async def _wait_done(self, bound: int) -> tuple[bool, int]:
        """Poll BOOT_PHASE_DONE to 1 within ``bound`` clocks. Returns (matched, clocks)."""
        t = self._now()
        ok, samples = await poll_until(self._sm, self._now, SM_BOOT, SM_BOOT, bound)
        return ok, (samples[-1][0] if samples else self._now()) - t

    # --- noise lane-byte control -------------------------------------------------
    def _bytes_begin(self) -> tuple[int, int]:
        self.noise.byte_check(True)
        return self.noise.byte_control()

    def _bytes_end(self, leg: str, base: tuple[int, int]) -> None:
        c, mm = self.noise.byte_control()
        dc, dm = c - base[0], mm - base[1]
        self.chk.ctrl("NOISE-BYTES", dm == 0 and dc > 0, leg=leg, compared=dc, mismatched=dm)
        self.noise.byte_check(False)

    # --- reset and starts -----------------------------------------------------------
    async def _trng_reset(self) -> int:
        """SW_RESET_N TRNG bit 0 then 1 (SepEsrcLeafSetup). Returns the release mark."""
        close_graded_window(self.logger)
        self.noise.byte_check(False)
        return await self.setup.trng_reset()

    async def _clean_start(self, raw: int) -> int:
        """Reset sequence and clean start with ``balanced``; returns t0 (clock of the enable)."""
        mark = await self._trng_reset()
        open_graded_window(TEST, self.logger)
        cs = SepEsrcCleanStart(
            self,
            self.noise,
            list(self.plan.balanced),
            window=WINDOW,
            extra_writes=(
                (ESRC_ALERT_THRESHOLD, ENTROPY_SOURCE.value("ALERT_THRESHOLD", THRESHOLD=0)),
                (ESRC_BIW_OBS_CTRL, ENTROPY_SOURCE.value("BIW_OBS_CTRL", RAW_ENABLE=raw)),
            ),
            logger=self.logger,
        )
        await cs.run(release_mark=mark)
        return self._now()

    async def _bad_start(self) -> tuple[int, object, object]:
        """Reset sequence and a stuck0 start; returns (t0, whiten mark, stream mark)."""
        mark = await self._trng_reset()
        open_graded_window(TEST, self.logger)
        lim = clean_limits(WINDOW)
        await self._enable(0)
        await self._wr(
            ESRC_DECORRELATOR_CTRL, ENTROPY_SOURCE.value("DECORRELATOR_CTRL", BYPASS=BYPASS_ALL)
        )
        await self._wr(
            ESRC_HEALTH_TEST_WINDOW_SIZE,
            ENTROPY_SOURCE.value("HEALTH_TEST_WINDOW_SIZE", SIZE=lim.window),
        )
        await self._wr(
            ESRC_APT_PROPORTION_1BIT,
            ENTROPY_SOURCE.value("APT_PROPORTION_1BIT", LIMIT=lim.apt_1bit),
        )
        await self._wr(
            ESRC_APT_PROPORTION_LO, ENTROPY_SOURCE.value("APT_PROPORTION_LO", LIMIT=lim.apt_lo)
        )
        await self._wr(
            ESRC_MARKOV_TEST_PROB_THRESHOLDS,
            ENTROPY_SOURCE.value(
                "MARKOV_TEST_PROB_THRESHOLDS",
                PROB_01_THRESHOLD=lim.prob_01,
                PROB_10_THRESHOLD=lim.prob_10,
            ),
        )
        await self._wr(
            ESRC_HEALTH_TEST_CTRL,
            ENTROPY_SOURCE.value("HEALTH_TEST_CTRL", REPETITION_LIMIT=lim.repetition),
        )
        await self._wr(ESRC_ALERT_THRESHOLD, ENTROPY_SOURCE.value("ALERT_THRESHOLD", THRESHOLD=0))
        await self._wr(ESRC_BIW_OBS_CTRL, ENTROPY_SOURCE.value("BIW_OBS_CTRL", RAW_ENABLE=1))
        raw_rb = _fld("BIW_OBS_CTRL", "RAW_ENABLE", await self._rd(ESRC_BIW_OBS_CTRL))
        self.chk.ctrl("BOOT-BAD", raw_rb == 1, biw_obs_raw_enable_rb=raw_rb)
        # MODULE_ENABLE = 0 here, so the immediate change applies stuck0 from the first sample.
        self.noise.set_lanes([Stuck(0)] * NUM_LANES, immediate=True)
        pre = self.noise.words_since(mark)
        self.logger.info("INFO-ESRC-BAD-START %s pre_clean_strobes=%d", lim.describe(), pre)
        if pre > PRE_CLEAN_MAX:
            raise AssertionError(f"pre_clean_strobes={pre} above {PRE_CLEAN_MAX}")
        wm, vm = self.whiten.mark(), self.vld.mark()
        await self._enable(1)
        return self._now(), wm, vm

    # --- legs -------------------------------------------------------------------------
    async def _clean_leg(self) -> None:
        """Clean start: the gate rule at every poll, t_boot, t_fill and the tap counts."""
        wm, vm = self.whiten.mark(), self.vld.mark()
        t0 = await self._clean_start(1)
        base = self._bytes_begin()
        word0 = self.noise.mark()
        # Word-counted bound: the first window can be partial, so done comes within 2W + 64.
        word_bound = 2 * WINDOW + 64
        violations: list[str] = []
        viol_fifo = viol_biw = 0
        biw_max = fifo_max = 0
        t_done = None
        polls = 0
        while t_done is None:
            if self.noise.words_since(word0) > word_bound:
                # The later legs bound their waits from t_boot and t_fill: use the
                # word bounds.
                self.t_boot = word_bound * self.setup.period()
                self.t_fill = WINDOW * self.setup.period()
                self._bytes_end("clean_boot", base)
                raise TrialTimeout("boot_done", word_bound * self.setup.period())
            p = await self._poll()
            polls += 1
            biw_max, fifo_max = max(biw_max, p.biw), max(fifo_max, p.fifo)
            if (p.biw or p.fifo) and not p.done:
                viol_fifo += int(p.fifo > 0)
                viol_biw += int(p.biw > 0)
                violations.append(f"clk{p.clk - t0}:biw{p.biw}:fifo{p.fifo}")
            if p.done:
                t_done = p.clk
        self.t_boot = max(1, t_done - t0)
        self._bytes_end("clean_boot", base)
        # Keep polling until both levels read above 0 (bounded: one more window of words).
        word1 = self.noise.mark()
        fill_bound = WINDOW
        t_fifo = None
        both = False
        while not both and self.noise.words_since(word1) <= fill_bound:
            p = await self._poll()
            polls += 1
            biw_max, fifo_max = max(biw_max, p.biw), max(fifo_max, p.fifo)
            if (p.biw or p.fifo) and not p.done:
                viol_fifo += int(p.fifo > 0)
                viol_biw += int(p.biw > 0)
                violations.append(f"clk{p.clk - t0}:biw{p.biw}:fifo{p.fifo}")
            if p.fifo and t_fifo is None:
                t_fifo = p.clk
            both = p.biw > 0 and p.fifo > 0
        self.t_fill = max(1, (t_fifo or self._now()) - t_done)
        self.ctrl_whiten = self.whiten.high_clocks_since(wm)
        self.ctrl_vld = self.vld.high_clocks_since(vm)
        self.ctrl_fifo_max, self.ctrl_biw_max = fifo_max, biw_max
        self.logger.info(
            "INFO-CLEAN-START t_boot=%d t_fill=%d polls=%d whiten_push=%d stream_vld=%d",
            self.t_boot,
            self.t_fill,
            polls,
            self.ctrl_whiten,
            self.ctrl_vld,
        )
        self.chk.ctrl(
            "BOOT-CLEAN",
            both,
            fifo_level_max=fifo_max,
            biw_obs_level_max=biw_max,
            fill_bound_words=fill_bound,
        )
        self.chk.ctrl(
            "BOOT-TAPS", self.ctrl_whiten > 0, tap="esrc_whiten_push_o", n=self.ctrl_whiten
        )
        self.chk.ctrl("BOOT-TAPS", self.ctrl_vld > 0, tap="esrc_compress_vld_o", n=self.ctrl_vld)
        self.chk.ok(
            "BOOT-CLEAN",
            not violations,
            boot_done_clk=self.t_boot,
            fifo_gt0_implies_done=int(viol_fifo == 0),
            biw_obs_gt0_implies_done=int(viol_biw == 0),
            fifo_level_max=fifo_max,
            biw_obs_level_max=biw_max,
            violations=",".join(violations[:8]) or "none",
        )
        await self.setup.measure_period(self.chk)

    async def _idle_leg(self) -> None:
        """MODULE_ENABLE = 0 after the clean start: IDLE, then no new FIFO word for 3 t_fill."""
        level_before = await self._fifo_level()
        drained0 = await self._drain()
        idle_before = _fld("MAIN_SM_STATUS", "IDLE", await self._sm())
        self.chk.ctrl(
            "BOOT-IDLE",
            idle_before == 0 and level_before > 0 and drained0,
            idle_before=idle_before,
            level_before=level_before,
            drained=drained0,
        )
        await self._enable(0)
        idle_ok, idle_clk, idle_bound = await self._wait_idle("idle_leg")
        reason = "" if idle_ok else f"timeout:idle bound={idle_bound}"
        busy_ok = False
        if idle_ok:
            busy_ok, _ = await poll_until(
                lambda: self._rd(ESRC_SHA256_STATUS), self._now, SHA_BUSY, 0, FIRST_LATENCY_CAP
            )
            if not busy_ok:
                reason = f"timeout:sha_busy bound={FIRST_LATENCY_CAP}"
        drained = await self._drain() if busy_ok else False
        if busy_ok and not drained:
            reason = f"drain_not_empty pops={MAX_POPS}"
        hold = HOLD_FACTOR * self.t_fill
        levels: list[int] = []
        stream = None
        if drained:
            vm = self.vld.mark()
            t = self._now()
            while self._now() - t < hold:
                levels.append(await self._fifo_level())
            stream = self.vld.high_clocks_since(vm)
        stable = bool(levels) and all(v == 0 for v in levels)
        fields = {
            "idle_before": idle_before,
            "idle": int(idle_ok),
            "idle_clk": idle_clk,
            "sha_busy_clear": int(busy_ok),
            "level_before": level_before,
            "level_stable": int(stable),
            "stream_vld": stream if stream is not None else "na",
            "hold_clk": hold,
            "polls": len(levels),
            "ctrl_stream_vld": self.ctrl_vld,
        }
        if reason:
            fields["reason"] = reason
        self.chk.ok("BOOT-IDLE", idle_ok and busy_ok and stable and stream == 0, **fields)

    async def _bad_leg(self) -> None:
        """Stuck0 start: for 3 t_boot no gate, no level, no tap strobe; HT status bit 0 set."""
        t0, wm, vm = await self._bad_start()
        # Every CHK-BOOT-BAD term is also the value of a disabled module, so the enable
        # must be shown to land: MODULE_ENABLE reads 1 and the state machine has left
        # idle (entropy_source.adoc:112, MAIN_SM_STATUS.IDLE at :412).
        en_rb = _fld("CTRL", "MODULE_ENABLE", await self._rd(ESRC_CTRL))
        sm_en = await self._sm()
        idle_en = _fld("MAIN_SM_STATUS", "IDLE", sm_en)
        self.chk.ctrl(
            "BOOT-BAD-EN",
            en_rb == 1 and idle_en == 0,
            module_enable_rb=en_rb,
            idle=idle_en,
            sm=f"0x{sm_en:08x}",
        )
        base = self._bytes_begin()
        window = HOLD_FACTOR * self.t_boot
        done_seen = biw_seen = fifo_seen = 0
        polls = 0
        while self._now() - t0 < window:
            p = await self._poll()
            polls += 1
            done_seen |= p.done
            biw_seen = max(biw_seen, p.biw)
            fifo_seen = max(fifo_seen, p.fifo)
        push = self.whiten.high_clocks_since(wm)
        stream = self.vld.high_clocks_since(vm)
        ht = await self._rd(ESRC_HEALTH_TEST_STATUS)
        ht_bit0 = _fld("HEALTH_TEST_STATUS", "HEALTH_STATUS", ht) & 1
        self._bytes_end("bad_start", base)
        self.chk.ok(
            "BOOT-BAD",
            done_seen == 0
            and biw_seen == 0
            and fifo_seen == 0
            and push == 0
            and stream == 0
            and ht_bit0 == 1,
            window_clk=window,
            polls=polls,
            boot_done=done_seen,
            fifo_level=fifo_seen,
            biw_obs_level=biw_seen,
            whiten_push=push,
            stream_vld=stream,
            ht_status_bit0=ht_bit0,
            rsvd=f"0x{ht & ~ENTROPY_SOURCE.mask('HEALTH_TEST_STATUS') & 0xFFFFFFFF:x}",
            ctrl_fifo_level_max=self.ctrl_fifo_max,
            ctrl_biw_obs_level_max=self.ctrl_biw_max,
            ctrl_whiten_push=self.ctrl_whiten,
            ctrl_stream_vld=self.ctrl_vld,
        )

    async def _restart_leg(self) -> None:
        """After the bad start: the rising edge clears the counters and restarts boot."""
        before = await self._totals()
        self.chk.ctrl(
            "BOOT-RESTART",
            before["rep"] > 0 and before["apt_lo"] > 0,
            rep_before=before["rep"],
            apt_lo_before=before["apt_lo"],
        )
        base = self._bytes_begin()
        self.noise.set_lanes(list(self.plan.balanced))
        await self.noise.wait_words(2, LATENCY_FACTOR * self.t_boot)
        await self._enable(0)
        idle_ok, _, idle_bound = await self._wait_idle("restart_leg")
        after_fall = await self._totals()
        self.chk.info(
            "BOOT-COUNTERS",
            leg="restart",
            after_fall=self._fmt_totals(after_fall),
            chk="CHK-BOOT-FALL-KEEP",
        )
        cleared = [k for k, _ in TOTALS if after_fall[k] < before[k]]
        self.chk.ok(
            "BOOT-FALL-KEEP",
            not cleared,
            total_fails_before=self._fmt_totals(before),
            total_fails_after_fall=self._fmt_totals(after_fall),
            below_before=cleared,
            expect="each_after_fall>=before",
        )
        await self._enable(1)
        rise_mark = self.noise.mark()
        after_edge = await self._totals()
        done_ok, done_clk = await self._wait_done(HOLD_FACTOR * self.t_boot)
        done_words = self.noise.words_since(rise_mark)
        self._bytes_end("restart_boot", base)
        nonzero = [k for k, _ in TOTALS if before[k] and after_edge[k]]
        fields = {
            "boot_done_again": int(done_ok),
            "done_clk": done_clk,
            "done_strobes_after_rise": done_words,
            "one_window": f"{ONE_WINDOW_MIN}-{ONE_WINDOW_MAX}",
            "total_fails_before": self._fmt_totals(before),
            "total_fails_after_edge": self._fmt_totals(after_edge),
            "rep_before_nonzero": int(before["rep"] > 0),
            "nonzero_after_edge": len(nonzero),
        }
        if not idle_ok:
            fields["reason"] = f"timeout:idle bound={idle_bound}"
        elif not done_ok:
            fields["reason"] = f"timeout:boot_done bound={HOLD_FACTOR * self.t_boot}"
        self.chk.ok(
            "BOOT-RESTART",
            idle_ok and done_ok and _one_window(done_words) and not nonzero,
            **fields,
        )

    async def _window_fail(self, moment: str, bound: int) -> str:
        """Drive the window-fail pattern until both adaptive-proportion totals read
        above 0, then ``balanced``; returns a timeout reason or ""."""
        self.noise.set_lanes(list(self.plan.window_fail))
        t = self._now()
        tot = await self._totals()
        while not (tot["apt_hi"] and tot["apt_lo"]) and self._now() - t <= bound:
            tot = await self._totals()
        self.noise.set_lanes(list(self.plan.balanced))
        seen = bool(tot["apt_hi"] and tot["apt_lo"])
        self.chk.ctrl(
            "BOOT-TOGGLE",
            seen,
            moment=moment,
            leg="window_fail",
            apt_hi=tot["apt_hi"],
            apt_lo=tot["apt_lo"],
            rep=tot["rep"],
            fail_clk=self._now() - t,
            bound=bound,
        )
        return "" if seen else f"timeout:window_fail bound={bound}"

    async def _bad_pattern_run(self, bound: int) -> tuple[str, tuple[int, int] | None]:
        """Stuck1 on every lane until APT_HI_TOTAL_FAILS reads above its value before
        (a window end), then ``plan.bad_fall_strobes`` more strobes. Returns a timeout
        reason or "", and the marks (window_end_after, window_end_by): the window end
        is after the first and at or before the second."""
        reg = TOTAL_REG["apt_hi"]
        mark = self.noise.mark()
        base = _fld(reg, "FAIL_COUNT", await self._rd(TOTAL_ADDR["apt_hi"]))
        self.noise.set_lanes([Stuck(1)] * NUM_LANES)
        t = self._now()
        while self._now() - t <= bound:
            prev, mark = mark, self.noise.mark()
            if _fld(reg, "FAIL_COUNT", await self._rd(TOTAL_ADDR["apt_hi"])) > base:
                marks = (prev, self.noise.mark())
                await self.noise.wait_words(self.plan.bad_fall_strobes, bound)
                return "", marks
        return f"timeout:apt_hi_window_end bound={bound}", None

    def _bad_pattern_ctrl(
        self,
        before: dict[str, int] | None,
        marks: tuple[int, int] | None,
        fall_mark: int,
        rise_mark: int,
    ) -> None:
        """CTRL-BOOT-TOGGLE of the bad_pattern moment: both stuck1 failures counted
        before the fall, at least BAD_FALL_MIN stuck1 strobes from the window end to
        the fall, and the rise inside the window that starts at that window end."""
        apt_hi = before["apt_hi"] if before else 0
        rep = before["rep"] if before else 0
        fall = fall_mark - marks[1] if marks else 0
        rise = rise_mark - marks[0] if marks else WINDOW
        self.chk.ctrl(
            "BOOT-TOGGLE",
            apt_hi > 0 and rep > 0 and fall >= BAD_FALL_MIN and rise + BOOT_RISE_SLACK < WINDOW,
            moment="bad_pattern",
            apt_hi_before=apt_hi,
            rep_before=rep,
            fall_strobes_after_window_end=fall,
            fall_min=BAD_FALL_MIN,
            rise_strobes_after_window_end=rise,
            rise_max=WINDOW - BOOT_RISE_SLACK - 1,
        )

    async def _toggle_leg(self, moment: str, raw: int) -> None:
        """One fall moment with clean noise, then a rise: IDLE, restart, counters cleared."""
        plan = self.plan
        dut = cocotb.top
        await self._clean_start(raw)
        base = self._bytes_begin()
        done_bound = HOLD_FACTOR * self.t_boot
        reason = ""
        idle_before = None
        last_done = None
        before: dict[str, int] | None = None
        bad_marks: tuple[int, int] | None = None
        if moment == "boot":
            reason = await self._window_fail(moment, done_bound)
            t_fail = self._now()
            instant = plan.boot_pm * self.t_boot // 1000
            seen_running = False
            sm = 0
            while True:
                sm = await self._sm()
                seen_running = seen_running or not (sm & SM_IDLE)
                if seen_running and self._now() - t_fail >= instant:
                    break
                if self._now() - t_fail > done_bound:
                    reason = f"timeout:running bound={done_bound}"
                    break
            idle_before = _fld("MAIN_SM_STATUS", "IDLE", sm)
            last_done = _fld("MAIN_SM_STATUS", "BOOT_PHASE_DONE", sm)
            pre_fall_clk = self._now() - t_fail
            self.chk.ctrl(
                "BOOT-TOGGLE",
                idle_before == 0 and last_done == 0,
                moment=moment,
                idle_before=idle_before,
                last_done=last_done,
                fall_clk=pre_fall_clk,
            )
            before = await self._totals()
        else:
            ok, _ = await self._wait_done(done_bound)
            if not ok:
                reason = f"timeout:boot_done bound={done_bound}"
            if moment == "after_boot" and not reason:
                reason = await self._window_fail(moment, done_bound)
            if moment == "bad_pattern":
                t = self._now()
                if not reason:
                    reason, bad_marks = await self._bad_pattern_run(done_bound)
                delay = self._now() - t
            else:
                delay = plan.after_boot_pm * self.t_boot // 1000
                if delay:
                    await ClockCycles(dut.clk_i, delay)
            pre_fall_clk = delay
            before = await self._totals()
            idle_before = _fld("MAIN_SM_STATUS", "IDLE", await self._sm())
            self.chk.ctrl(
                "BOOT-TOGGLE",
                idle_before == 0,
                moment=moment,
                idle_before=idle_before,
                delay_clk=delay,
            )
        fall_mark = self.noise.mark()
        await self._enable(0)
        idle_ok, idle_clk, idle_bound = await self._wait_idle(f"toggle_{moment}")
        if not idle_ok and not reason:
            reason = f"timeout:idle bound={idle_bound}"
        # MODULE_ENABLE = 0: the immediate change returns every lane to balanced.
        self.noise.set_lanes(list(plan.balanced), immediate=True)
        await self._enable(1)
        rise_mark = self.noise.mark()
        if moment == "bad_pattern":
            self._bad_pattern_ctrl(before, bad_marks, fall_mark, rise_mark)
        # REPCNT_TOTAL_FAILS is read first, before the first strobe after the rise;
        # the window counters fail only at a window end, a whole window later.
        after = await self._totals()
        # The rise restarts startup health testing (entropy_source.adoc:112), and
        # BOOT_PHASE_DONE reports its completion (entropy_source.adoc:409), so the
        # first MAIN_SM_STATUS read after the rise, a few register reads into a
        # startup window, reads BOOT_PHASE_DONE = 0.
        done_at_rise = _fld("MAIN_SM_STATUS", "BOOT_PHASE_DONE", await self._sm())
        done_ok, _ = await self._wait_done(done_bound)
        done_words = self.noise.words_since(rise_mark)
        if not done_ok and not reason:
            reason = f"timeout:boot_done_again bound={done_bound}"
        # A disable and re-enable restarts startup health testing (entropy_source.adoc:112,
        # architecture.adoc:125), so the gate waits a whole new window: an old window
        # resumed after the rise opens it sooner, and a kept count or latched failure
        # fails the first clean window and opens it a window later.
        one_window = _one_window(done_words)
        # Stale samples reach the testers after the rise, before BOOT_PHASE_DONE. The
        # rise clears the counts and previous samples of every test (architecture.adoc
        # :125), so they start a new run far below the repetition limit, and
        # REPCNT_TOTAL_FAILS reads 0 at BOOT_PHASE_DONE.
        at_done = await self._totals()
        self.chk.info(
            "BOOT-COUNTERS", leg=f"toggle_{moment}", at_boot_done=self._fmt_totals(at_done)
        )
        self._bytes_end(f"toggle_{moment}", base)
        graded = [k for k, _ in TOTALS if before and before[k]]
        nonzero = [k for k in graded if after[k]]
        fields = {
            "moment": moment,
            "raw_enable": raw,
            "idle_before": idle_before,
            "idle_clk": idle_clk,
            "done_at_rise": done_at_rise,
            "boot_done_again": int(done_ok),
            "done_strobes_after_rise": done_words,
            "one_window": f"{ONE_WINDOW_MIN}-{ONE_WINDOW_MAX}",
            "pre_fall_clk": pre_fall_clk,
            "rep_before": before["rep"] if before else "na",
            "total_fails_before": self._fmt_totals(before),
            "total_fails_after_rise": self._fmt_totals(after),
            "graded": graded,
            "nonzero_after_rise": len(nonzero),
            "rep_at_boot_done": at_done["rep"],
        }
        if reason:
            fields["reason"] = reason
        self.chk.ok(
            "BOOT-TOGGLE",
            not reason
            and idle_ok
            and done_at_rise == 0
            and done_ok
            and one_window
            and graded
            and not nonzero
            and at_done["rep"] == 0,
            **fields,
        )

    async def _stuck_burst(self, m0: int, length: int) -> tuple[int, int]:
        """Stuck0 on every lane for ``length`` whole words from strobe TRANSIENT_START + 1
        after ``m0``, then ``balanced``; returns the first stuck and first balanced word
        after ``m0``."""
        bound = LATENCY_FACTOR * self.t_boot
        await self.noise.wait_words(max(0, m0 + TRANSIENT_START - self.noise.mark()), bound)
        self.noise.set_lanes([Stuck(0)] * NUM_LANES)
        first = self.noise.mark() + 1
        await self.noise.wait_words(length, bound)
        self.noise.set_lanes(list(self.plan.balanced))
        return first - m0, self.noise.mark() + 1 - m0

    async def _transient_leg(self) -> None:
        """One failing startup window after the enable, then clean windows: the gate
        stays closed through the failing window and opens after a passing one."""
        lim = clean_limits(WINDOW)
        length = lim.repetition + TRANSIENT_EXTRA
        if TRANSIENT_START + length >= WINDOW // 2:
            raise ValueError(f"stuck0 run {length} from strobe {TRANSIENT_START} reaches W/2")
        await self._clean_start(0)
        m0 = self.noise.mark()
        wm, vm = self.whiten.mark(), self.vld.mark()
        base = self._bytes_begin()
        burst = cocotb.start_soon(self._stuck_burst(m0, length))
        try:
            polls = done_seen = fifo_seen = 0
            ht_before: int | None = None
            ht_word: int | None = None
            while self.noise.words_since(m0) < WINDOW:
                p = await self._poll()
                ht = await self._rd(ESRC_HEALTH_TEST_STATUS)
                ht0 = _fld("HEALTH_TEST_STATUS", "HEALTH_STATUS", ht) & 1
                w = self.noise.words_since(m0)
                polls += 1
                done_seen |= p.done
                fifo_seen = max(fifo_seen, p.fifo)
                if w < TRANSIENT_START:
                    ht_before = max(ht_before or 0, ht0)
                if ht0 and ht_word is None:
                    ht_word = w
            closed_words = self.noise.words_since(m0)
            push = self.whiten.high_clocks_since(wm)
            stream = self.vld.high_clocks_since(vm)
            stuck_first, stuck_end = await burst
        finally:
            if not burst.done():
                burst.cancel()
        self.chk.ctrl(
            "BOOT-TRANSIENT",
            ht_before == 0 and ht_word is not None and ht_word < WINDOW // 2,
            ht_status_bit0_before=ht_before if ht_before is not None else "na",
            ht_status_bit0_first_strobe=ht_word if ht_word is not None else "none",
            stuck_strobes=f"{stuck_first}-{stuck_end}",
        )
        self.chk.ok(
            "BOOT-TRANSIENT",
            done_seen == 0 and fifo_seen == 0 and push == 0 and stream == 0,
            half="closed",
            strobes=closed_words,
            polls=polls,
            boot_phase_done=done_seen,
            level=fifo_seen,
            whiten_push=push,
            pushes=stream,
            ctrl_stream_vld=self.ctrl_vld,
        )
        bound = TRANSIENT_WINDOWS * WINDOW
        done_word: int | None = None
        push_word: int | None = None
        # Clock at the start of the last read of BOOT_PHASE_DONE 0: the bit rose after
        # it, so the first stream word must rise after it too.
        closed_clk = vm.clk
        while push_word is None and self.noise.words_since(m0) <= bound:
            read_clk = self.vld.clk
            sm = await self._sm()
            w = self.noise.words_since(m0)
            if done_word is None:
                if sm & SM_BOOT:
                    done_word = w
                else:
                    closed_clk = read_clk
            if self.vld.any_high_since(vm):
                push_word = w
        rises = self.vld.rise_clks_since(vm)
        push_clk = rises[0] if rises else None
        self._bytes_end("transient_boot", base)
        # The failing window ends at or after the first stuck0 strobe, and a whole
        # passing window follows it before the gate opens.
        lower = stuck_first + WINDOW
        self.chk.ok(
            "BOOT-TRANSIENT",
            done_word is not None
            and push_word is not None
            and lower <= done_word <= push_word
            and push_clk is not None
            and push_clk > closed_clk,
            half="opens",
            done_strobe=done_word if done_word is not None else "none",
            first_push_strobe=push_word if push_word is not None else "none",
            lower_bound_strobes=lower,
            bound_strobes=bound,
            last_closed_read_clk=closed_clk,
            first_push_clk=push_clk if push_clk is not None else "none",
        )
        upper = stuck_first + 2 * WINDOW + BOOT_DONE_MARGIN
        self.chk.ok(
            "BOOT-ONE-WINDOW",
            done_word is not None and done_word <= upper,
            window=WINDOW,
            done_strobe=done_word if done_word is not None else "none",
            upper_bound_strobes=upper,
            stuck_strobes=f"{stuck_first}-{stuck_end}",
            ht_fail_strobe=ht_word if ht_word is not None else "none",
            strobes_stuck_end_to_done=done_word - stuck_end if done_word is not None else "na",
        )
