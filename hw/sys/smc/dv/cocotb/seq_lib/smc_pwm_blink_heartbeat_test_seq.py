# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smc_pwm_blink_heartbeat_test: the SMC PWM duty-cycle modulation, pulse by pulse, on pads 59-62.

Sources: vendor/lowRISC/opentitan/overlay/regs/pwm/regs/pwm.rdl (PWM_PARAM.BLINK_EN and HTBT_EN,
DUTY_CYCLE.A and B, BLINK_PARAM.X and Y), its generated ``pwm.h`` and
hw/sys/smc/doc/periphs.adoc (PWM Registers: a claimed pad whose channel is off drives the idle
level selected by INVERT).

pwm.rdl gives the pulse widths:

* blink: duty cycle A for X+1 pulses, then B for Y+1 pulses, and so on;
* heartbeat: the duty cycle starts at A and goes linearly to B and back in steps of Y+1 units of
  2^-16 cycles, one step every X+1 pulses;
* BLINK_EN clear: constant at A, whatever HTBT_EN holds.

Only the top DC_RESN+1 bits of a duty cycle are used. The graded heartbeats have B-A a whole
number of steps and a step that is a whole number of used units, so every pulse width follows from
those sentences. pwm.rdl does not say what happens at the end of the range when the last step goes
past B, or past the 16-bit range; those settings are driven and their widths logged.

The constant settings take their A, B and Y from the same draw as the heartbeats, so a heartbeat or
a blink that runs where it must not moves a pulse by at least one used unit within the recording.

The recording of a setting starts before PWM_EN is written, while every channel idles. The enable
lands anywhere in a period and cuts at most one pulse short, so the first duty cycle is held for X
or X+1 whole pulses; every later run is held to its exact length. pwm.rdl does not say how a pulse
counts whose leading edge falls on the clock of the enable. With CLK_DIV 0 and the leading edge in
the last slice of the period that pulse is whole and comes on top of the X+1, so that phase is
drawn only with CLK_DIV above 0, where the enable cuts the pulse short.

PWM_PARAM.PHASE_DELAY is the "Phase delay of the PWM leading edge". The four channels share one
phase counter, so with all four enabled each leading edge is graded by its distance from the
leading edge of channel 0.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from itertools import groupby

import cocotb
from cocotb.triggers import RisingEdge

from .smc_addr_map import _PWM_H, reg_field_encode
from .smc_csr_seq_utils import RESP_NAME, SmcCsrSeq
from .smc_pwm_sanity_test_seq import (
    ALERT_TEST,
    ALL_CH,
    FUSE_SENSE_MAX_CYCLES,
    LOCKED_REGS,
    NUM_CH,
    PWM_CFG,
    PWM_CTRL,
    PWM_EN,
    PWM_INVERT,
    PWM_PADS,
    RW_ENTRIES,
    _cfg_word,
    _chan_addr,
    _pad_en,
    _rw_mask,
)

CHK_ORDER = (
    "CHK-PWM-MOD-NEIGHBOURS",
    "CHK-PWM-MOD-BLINK",
    "CHK-PWM-MOD-HEARTBEAT",
    "CHK-PWM-MOD-PHASE",
    "CHK-PWM-MOD-CONSTANT",
    "CHK-PWM-MOD-OFF",
)

BLINK_UP = "blink-up"
BLINK_DOWN = "blink-down"
HTBT_UP = "heartbeat-up"
HTBT_DOWN = "heartbeat-down"
HTBT_ONLY = "heartbeat-without-blink"
HTBT_FLAT = "heartbeat-equal-duty"
PLAIN = "plain"
OFF = "off"
MODULATED = (BLINK_UP, BLINK_DOWN, HTBT_UP, HTBT_DOWN)
CONSTANT = (HTBT_ONLY, HTBT_FLAT, PLAIN, OFF)
ENDS = ("rise-past-b", "fall-past-b", "rise-past-range", "fall-past-range")
assert len(MODULATED) == len(CONSTANT) == len(ENDS) == NUM_CH, "one kind per channel and setting"

#: Each channel takes each modulated kind twice: once at phase 0 and once at a non-zero phase,
#: with opposite INVERT bits.
NUM_MODULATED = 2 * NUM_CH
DC_RESN_RANGE = (2, 4)
CLK_DIV_RANGE = (0, 3)
#: Pulses after the enable of a constant or logged setting.
CONSTANT_PERIODS = 10
ENDS_PERIODS = 14
MAX_PERIOD = (CLK_DIV_RANGE[1] + 1) << (DC_RESN_RANGE[1] + 1)
CLAIM_BOUND = 4 * MAX_PERIOD

TARGET = "BLINK_PARAM_0"
#: The data of the partial writes. Every byte lane differs from the pattern of every register that
#: has writable bits in that lane, so a write that lands in writable bits of another register shows.
STROBE_DATA = 0x9F9F_6060
#: Strobes of the partial writes to TARGET; 0x0 enables no byte lane.
STROBES = (0x0, 0x1, 0x2, 0x4, 0x8, 0x3, 0xC, 0x6, 0x7, 0xE)


@dataclass(frozen=True)
class Channel:
    """One channel's setting; duty cycles, phase and Y are register words."""

    kind: str
    a: int
    b: int
    x: int
    y: int
    phase: int

    @property
    def blink_en(self) -> int:
        return int(self.kind not in (HTBT_ONLY, PLAIN))

    @property
    def htbt_en(self) -> int:
        return int(self.kind not in (BLINK_UP, BLINK_DOWN, PLAIN, OFF))


@dataclass(frozen=True)
class Setting:
    clk_div: int
    dc_resn: int
    invert: int
    channels: tuple[Channel, ...]

    @property
    def unused(self) -> int:
        """Low duty-cycle and phase bits that DC_RESN leaves unused."""
        return 15 - self.dc_resn

    @property
    def beat(self) -> int:
        return self.clk_div + 1

    @property
    def period(self) -> int:
        return self.beat << (self.dc_resn + 1)

    def active_level(self, ch: int) -> int:
        return 1 ^ ((self.invert >> ch) & 1)

    def cycle(self, ch: int) -> list[tuple[int, int]]:
        """(used duty units, pulses) of each run of one modulation cycle, from pwm.rdl."""
        c = self.channels[ch]
        first, last = c.a >> self.unused, c.b >> self.unused
        if c.kind in (BLINK_UP, BLINK_DOWN):
            return [(first, c.x + 1), (last, c.y + 1)]
        assert c.kind in (HTBT_UP, HTBT_DOWN), c.kind
        steps, rest = divmod(abs(c.b - c.a), c.y + 1)
        assert rest == 0 and (c.y + 1) % (1 << self.unused) == 0, f"{c}: not whole steps"
        sign = 1 if c.b > c.a else -1
        rise = [(c.a + sign * k * (c.y + 1)) >> self.unused for k in range(steps + 1)]
        assert rise[-1] == last
        return [(duty, c.x + 1) for duty in (*rise, *rise[-2:0:-1])]

    def describe(self, ch: int) -> str:
        c = self.channels[ch]
        return (
            f"ch{ch} {c.kind} CLK_DIV={self.clk_div} DC_RESN={self.dc_resn} A=0x{c.a:04x} "
            f"B=0x{c.b:04x} X={c.x} Y=0x{c.y:04x} PHASE=0x{c.phase:04x} "
            f"INVERT={(self.invert >> ch) & 1}"
        )


def _draw_channel(
    rng: random.Random, kind: str, clk_div: int, dc_resn: int, phased: bool
) -> Channel:
    unused = 15 - dc_resn
    top = (1 << (dc_resn + 1)) - 1
    low = rng.getrandbits(unused)
    x, y = rng.randint(0, 2), rng.randint(0, 2)
    if kind not in (BLINK_UP, BLINK_DOWN):
        steps = rng.randint(2, min(4, top - 1))
        step = rng.randint(1, (top - 1) // steps)
        lo = rng.randint(1, top - steps * step)
        hi = lo + steps * step
        # Equal unused bits keep B-A a whole number of steps.
        words = [(lo << unused) | low, (hi << unused) | low]
        y = (step << unused) - 1
    else:
        lo, hi = sorted(rng.sample(range(1, top + 1), 2))
        words = [(lo << unused) | low, (hi << unused) | rng.getrandbits(unused)]
    if kind in (BLINK_DOWN, HTBT_DOWN):
        words.reverse()
    if kind == HTBT_FLAT:
        words[1] = words[0]
    # The module docstring says why the last slice needs CLK_DIV above 0.
    last = top if clk_div else top - 1
    phase = (rng.randint(1, last) << unused) | rng.getrandbits(unused) if phased else 0
    return Channel(kind, words[0], words[1], x, y, phase)


def draw_settings(rng: random.Random, kinds: tuple[str, ...], count: int) -> list[Setting]:
    """`count` settings; setting k gives channel c the kind (c+k) modulo the number of kinds."""
    invert = rng.getrandbits(NUM_CH)
    settings = []
    for k in range(count):
        half = (k // len(kinds)) & 1
        dc_resn = rng.randint(*DC_RESN_RANGE)
        clk_div = rng.randint(*CLK_DIV_RANGE)
        settings.append(
            Setting(
                clk_div,
                dc_resn,
                invert ^ (ALL_CH if (k + half) & 1 else 0),
                tuple(
                    _draw_channel(rng, kinds[(ch + k) % len(kinds)], clk_div, dc_resn, bool(half))
                    for ch in range(NUM_CH)
                ),
            )
        )
    return settings


def ends_settings() -> list[Setting]:
    """Heartbeats whose last step goes past B, or past 0 or 0xFFFF; each kind on each channel."""
    shapes = {
        ENDS[0]: (0x2000, 0x7000, 0x1FFF),
        ENDS[1]: (0xB000, 0x6000, 0x1FFF),
        ENDS[2]: (0x9000, 0xFFFF, 0x2FFF),
        ENDS[3]: (0x7000, 0x0001, 0x2FFF),
    }
    return [
        Setting(
            0,
            DC_RESN_RANGE[1],
            0,
            tuple(
                Channel(kind, shapes[kind][0], shapes[kind][1], 0, shapes[kind][2], 0)
                for kind in (ENDS[(ch + k) % NUM_CH] for ch in range(NUM_CH))
            ),
        )
        for k in range(NUM_CH)
    ]


def pulse_units(setting: Setting, ch: int, trace: list[int], label: str) -> list[int]:
    """Used duty units of every whole pulse in `trace`, taken period by period.

    The leading edge sits at one offset of every period, so the last one places the period grid.
    Each period of the grid must be one active run from its start and idle after it.
    """
    pad, active, period = PWM_PADS[ch], setting.active_level(ch), setting.period
    bits = [(word >> pad) & 1 == active for word in trace]
    edges = [t for t in range(1, len(bits)) if bits[t] and not bits[t - 1]]
    where = f"{label}: pad {pad}, {setting.describe(ch)}"
    assert not bits[0], f"{where}: active before PWM_EN was written"
    assert len(edges) >= 2, f"{where}: {len(edges)} leading edges in {len(trace)} clocks"
    # The first edge is the enable itself when it lands inside a pulse.
    start = edges[0] + (edges[-1] - edges[0]) % period
    units = []
    for t in range(start, len(bits) - period + 1, period):
        run = sum(bits[t : t + period])
        assert all(bits[t : t + run]), (
            f"{where}: the period from clock {t} is not one active run from its start"
        )
        assert run % setting.beat == 0, f"{where}: {run} active clocks are not whole beats"
        units.append(run // setting.beat)
    return units


def check_phase(setting: Setting, trace: list[int], label: str) -> str:
    """Hold the leading edge of each channel to its phase delay, relative to channel 0."""
    last = []
    for pad, active in ((PWM_PADS[ch], setting.active_level(ch)) for ch in range(NUM_CH)):
        bits = [(word >> pad) & 1 == active for word in trace]
        last.append(max(t for t in range(1, len(bits)) if bits[t] and not bits[t - 1]))
    slices = [c.phase >> setting.unused for c in setting.channels]
    got = [(edge - last[0]) % setting.period for edge in last]
    want = [(s - slices[0]) * setting.beat % setting.period for s in slices]
    phases = [f"0x{c.phase:04x}" for c in setting.channels]
    where = f"PHASE_DELAY {phases} CLK_DIV={setting.clk_div} DC_RESN={setting.dc_resn}"
    assert got == want, (
        f"{label}: leading edges {got} clocks after channel 0 in {setting.period}, want {want}; "
        f"{where}"
    )
    return f"{where} {got}"


def runs_of(units: list[int]) -> list[tuple[int, int]]:
    return [(duty, len(list(group))) for duty, group in groupby(units)]


def show(runs: list[tuple[int, int]]) -> str:
    return " ".join(f"{duty}x{count}" for duty, count in runs)


def check_modulation(setting: Setting, ch: int, trace: list[int], label: str) -> str:
    """Hold every pulse of one blinking or heartbeat channel to the cycle pwm.rdl gives."""
    cycle = setting.cycle(ch)
    runs = runs_of(pulse_units(setting, ch, trace, label))
    where = f"{label}: pad {PWM_PADS[ch]}, {setting.describe(ch)}: runs {show(runs)}"
    # With X=0 the pulse the enable cut short can be the whole first run.
    skipped = int(cycle[0][1] == 1 and runs[0][0] == cycle[1][0])
    want = [cycle[(k + skipped) % len(cycle)] for k in range(len(runs))]
    assert len(runs) > len(cycle), f"{where}: not one whole cycle {show(cycle)}"
    assert [duty for duty, _ in runs] == [duty for duty, _ in want], (
        f"{where}: duty sequence differs from {show(want)}"
    )
    first, full = runs[0][1], want[0][1]
    assert first == full or (not skipped and first == full - 1), (
        f"{where}: the first duty cycle lasted {first} whole pulses, want {full} or one fewer"
    )
    for (duty, count), (_, length) in zip(runs[1:-1], want[1:-1]):
        assert count == length, f"{where}: duty {duty} lasted {count} pulses, want {length}"
    assert runs[-1][1] <= want[-1][1], f"{where}: the last run is longer than {want[-1][1]}"
    return f"{setting.describe(ch)} [{show(runs)}]"


class smc_pwm_blink_heartbeat_test_seq(SmcCsrSeq):
    """Blink, heartbeat and constant settings of every PWM channel, graded pulse by pulse."""

    def __init__(self, name: str = "smc_pwm_blink_heartbeat_test_seq", *, seed: int = 1) -> None:
        super().__init__(name)
        self.seed = seed
        self.chk_seen: list[str] = []
        self._recording = False

    def _chk(self, chk_id: str, text: str) -> None:
        cocotb.log.info("%s: %s", chk_id, text)
        self.chk_seen.append(chk_id)

    @staticmethod
    def _word(sig_name: str) -> int:
        raw = getattr(cocotb.top, sig_name).value
        assert raw.is_resolvable, f"{sig_name} is X/Z: {raw}"
        return int(raw)

    async def _recorder(self, trace: list[int]) -> None:
        while self._recording:
            trace.append(self._word("tb_core2pad_o"))
            await RisingEdge(cocotb.top.clk_smc_i)

    async def _run_setting(self, setting: Setting, periods: int) -> list[int]:
        """core2pad from before the enable of `setting` until `periods` periods after it."""
        await self.csr_write("PWM_EN_STOP", PWM_EN, 0)
        cfg = (setting.clk_div, setting.dc_resn)
        await self.csr_write("CFG_STOP", PWM_CFG, _cfg_word(*cfg, 0))
        for ch, c in enumerate(setting.channels):
            words = {
                "PWM_PARAM": {
                    "phase_delay": c.phase,
                    "htbt_en": c.htbt_en,
                    "blink_en": c.blink_en,
                },
                "DUTY_CYCLE": {"a": c.a, "b": c.b},
                "BLINK_PARAM": {"x": c.x, "y": c.y},
            }
            for reg, fields in words.items():
                await self.csr_write_readback(
                    f"{reg}_{ch}",
                    _chan_addr(reg, ch),
                    reg_field_encode(_PWM_H, "PWM", reg, **fields),
                )
        await self.csr_write_readback("INVERT", PWM_INVERT, setting.invert)
        await self.csr_write_readback("CFG", PWM_CFG, _cfg_word(*cfg, 1))
        enabled = sum(1 << ch for ch, c in enumerate(setting.channels) if c.kind != OFF)
        trace: list[int] = []
        self._recording = True
        task = cocotb.start_soon(self._recorder(trace))
        await self.csr_write_readback("PWM_EN", PWM_EN, enabled)
        for _ in range(periods * setting.period):
            await RisingEdge(cocotb.top.clk_smc_i)
        self._recording = False
        await task
        return trace

    async def _claim_pads(self) -> None:
        await self.csr_write_readback("PAD_EN_ALL", PWM_CTRL, _pad_en(ALL_CH))
        want = sum(1 << pad for pad in PWM_PADS)
        for _ in range(CLAIM_BOUND):
            select = self._word("tb_lsio_interface_select") & want
            if select == want and self._word("tb_core2pad_en_o") & want == want:
                return
            await RisingEdge(cocotb.top.clk_smc_i)
        raise AssertionError(f"pads {PWM_PADS} not claimed within {CLAIM_BOUND} clocks")

    async def _check_neighbours(self) -> None:
        """Partial writes to one register and ALERT_TEST writes leave the other registers alone."""
        for label, addr, pattern, _reset in RW_ENTRIES:
            await self.csr_write_readback(f"{label}_LOAD", addr, pattern)
        addr, pattern = next((a, p) for label, a, p, _ in RW_ENTRIES if label == TARGET)
        others = [entry for entry in RW_ENTRIES if entry[0] != TARGET]
        for (label, _addr, held, _reset), (_label, reg, *_) in zip(RW_ENTRIES, LOCKED_REGS):
            mask = _rw_mask(reg)
            for lane in (0xFF << shift for shift in range(0, 32, 8)):
                assert not mask & lane or (STROBE_DATA ^ held) & mask & lane, (
                    f"{label} holds the strobed data on the lane {lane:#010x}"
                )
            assert held not in (0, 1 & mask), f"{label} holds an ALERT_TEST word"
        seen = []
        for wstrb in STROBES:
            await self.csr_write(f"{TARGET}_RELOAD", addr, pattern)
            resp = await self.csr_write_observed(
                f"{TARGET}_S{wstrb:X}", addr, STROBE_DATA, wstrb=wstrb
            )
            after = await self.csr_read(f"{TARGET}_S{wstrb:X}_RB", addr)
            seen.append(f"0b{wstrb:04b}: {RESP_NAME[resp]} read 0x{after:08x}")
            for label, other, held, _reset in others:
                await self.csr_read(f"{label}_AFTER_S{wstrb:X}", other, expected=held)
        await self.csr_write(f"{TARGET}_RELOAD", addr, pattern)
        for value in (1, 0):
            await self.csr_write(f"ALERT_TEST_{value}", ALERT_TEST[2], value)
            for label, other, held, _reset in RW_ENTRIES:
                await self.csr_read(f"{label}_AFTER_ALERT_{value}", other, expected=held)
        for label, other, _pattern, reset in RW_ENTRIES:
            await self.csr_restore(label, other, reset)
        cocotb.log.info(
            "OBS-PWM-STROBE: %s held 0x%08x before each write of 0x%08x; no document states how "
            "the PWM registers take a partial or a zero strobe, so the response and the word are "
            "not compared: %s",
            TARGET,
            pattern,
            STROBE_DATA,
            "; ".join(seen),
        )
        self._chk(
            "CHK-PWM-MOD-NEIGHBOURS",
            f"{len(others)} registers held their patterns after each of {len(STROBES)} strobed "
            f"writes to {TARGET}, and all {len(RW_ENTRIES)} after ALERT_TEST was written 1 and 0",
        )

    async def _check_modulated(self, rng: random.Random) -> None:
        graded: dict[str, list[str]] = {kind: [] for kind in MODULATED}
        phases = []
        for k, setting in enumerate(draw_settings(rng, MODULATED, NUM_MODULATED)):
            pulses = max(sum(n for _, n in setting.cycle(ch)) for ch in range(NUM_CH))
            trace = await self._run_setting(setting, 2 * pulses + 3)
            for ch, c in enumerate(setting.channels):
                text = check_modulation(setting, ch, trace, f"setting {k} {c.kind}")
                graded[c.kind].append(text)
            phases.append(check_phase(setting, trace, f"setting {k} phase"))
        for chk_id, kinds in (
            ("CHK-PWM-MOD-BLINK", (BLINK_UP, BLINK_DOWN)),
            ("CHK-PWM-MOD-HEARTBEAT", (HTBT_UP, HTBT_DOWN)),
        ):
            texts = [text for kind in kinds for text in graded[kind]]
            assert len(texts) == NUM_MODULATED * len(kinds), f"{chk_id}: {len(texts)} settings"
            self._chk(
                chk_id,
                f"seed {self.seed}: {len(texts)} channel settings, each channel up and down at "
                "phase 0 and at a non-zero phase with INVERT 0 and 1; runs as used duty units x "
                "pulses: " + "; ".join(texts),
            )
        self._chk(
            "CHK-PWM-MOD-PHASE",
            f"in {len(phases)} modulated settings every leading edge lies its phase delay from "
            "that of channel 0, in clocks: " + "; ".join(phases),
        )

    async def _check_constant(self, rng: random.Random) -> None:
        constant, idle = [], []
        for k, setting in enumerate(draw_settings(rng, CONSTANT, NUM_CH)):
            trace = await self._run_setting(setting, CONSTANT_PERIODS)
            for ch, c in enumerate(setting.channels):
                label = f"constant setting {k} {c.kind}"
                if c.kind == OFF:
                    level = {(word >> PWM_PADS[ch]) & 1 for word in trace}
                    want = 1 ^ setting.active_level(ch)
                    assert level == {want}, (
                        f"{label}: pad {PWM_PADS[ch]} took levels {sorted(level)} with PWM_EN 0, "
                        f"want {want}; {setting.describe(ch)}"
                    )
                    idle.append(f"{setting.describe(ch)} level {want} for {len(trace)} clocks")
                    continue
                units = pulse_units(setting, ch, trace, label)
                want = c.a >> setting.unused
                assert len(units) >= CONSTANT_PERIODS - 2 and set(units) == {want}, (
                    f"{label}: pad {PWM_PADS[ch]} pulses {show(runs_of(units))}, want every one "
                    f"at duty {want}; {setting.describe(ch)}"
                )
                constant.append(f"{setting.describe(ch)} [{show(runs_of(units))}]")
        self._chk(
            "CHK-PWM-MOD-CONSTANT",
            "every pulse at DUTY_CYCLE.A with BLINK_EN 0 (HTBT_EN 0 and 1) and in a heartbeat "
            "with A equal to B, on each channel: " + "; ".join(constant),
        )
        self._chk(
            "CHK-PWM-MOD-OFF",
            "PWM_EN 0 with BLINK_EN 1 held the idle level on each channel: " + "; ".join(idle),
        )

    async def _observe_ends(self) -> None:
        seen = []
        for setting in ends_settings():
            trace = await self._run_setting(setting, ENDS_PERIODS)
            for ch in range(NUM_CH):
                units = [
                    sum((w >> PWM_PADS[ch]) & 1 for w in trace[t : t + setting.period])
                    for t in range(0, len(trace) - setting.period + 1, setting.period)
                ]
                seen.append(f"{setting.describe(ch)} active clocks per period {units}")
        cocotb.log.info(
            "OBS-PWM-HEARTBEAT-ENDS: the last step passes B or the 16-bit range; pwm.rdl does not "
            "state the duty cycle there, so nothing is compared: %s",
            "; ".join(seen),
        )

    async def body(self) -> None:
        for sig in ("tb_lsio_interface_select", "tb_core2pad_o", "tb_core2pad_en_o"):
            assert hasattr(cocotb.top, sig), f"{sig} is not visible on the bench top"
        await self.wait_fuse_sense_done(FUSE_SENSE_MAX_CYCLES)
        rng = random.Random(self.seed)

        await self._check_neighbours()
        await self._claim_pads()
        await self._check_modulated(rng)
        await self._check_constant(rng)
        await self._observe_ends()

        await self.csr_write("PWM_EN_OFF", PWM_EN, 0)
        await self.csr_write_readback("PAD_EN_RELEASE", PWM_CTRL, _pad_en(0))
        for label, addr, _pattern, reset in RW_ENTRIES:
            await self.csr_restore(label, addr, reset)
        assert tuple(self.chk_seen) == CHK_ORDER, f"checker lines {self.chk_seen} out of order"
