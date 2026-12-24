# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The OCTS pulse timing on pads 55 and 56, the role masks and the TIMER_GPIO_ENABLE pad effect.

Statements graded, from `hw/ip/system_timer_octs/doc/interface.adoc` (OCTS Synchronization
Interface), `architecture.adoc` (OCTS credit management; Pulse Generation and Clock
Crossing) and `regs/system_timer_octs.rdl` (TIMER_GPIO_ENABLE):

* a running PRIMARY asserts `timer_sync_load_o` for `CTRL.PULSE_WIDTH` cycles when its count
  reaches a newly written preset, in the cycle the count equals the preset, and
  `timer_cnt_credit_o` for `CTRL.PULSE_WIDTH` cycles every `CTRL.CREDIT_VAL` cycles; a
  `PULSE_WIDTH` of zero is treated as one;
* on a match the count is not reloaded and the credit interval does not restart;
* each generator drops, rather than queues, a trigger that arrives while its own pulse is
  high, and a dropped match leaves the primary's count unchanged;
* any synchronization input is ignored in PRIMARY mode; in SECONDARY mode the outputs remain
  inactive;
* `TIMER_GPIO_ENABLE.GPIO_ENABLE` enables the GPIO pad LSIO interface for the timer, which
  `smc_padring` places on pads 55 (sync load) and 56 (credit): driven on a primary, sampled on
  a secondary. The `smc_padring` page of the TRM (RTL Modules Reference, which the build
  generates from the port comments) says of `chiplet_is_primary_i`: "Timer pad direction: high
  drives GPIO 55 and 56 from the timer inputs, low samples them." The direction is one or the
  other, so the receivers of a primary's two pads are off and those of a secondary are on.

The bench samples `tb_octs_sync_load_from_dut` (pad 55 data), `tb_octs_cnt_credit_from_dut`
(pad 56 data), the timer's own pulse ports on either side of the padring
(`tb_octs_core_*_out`, `tb_octs_core_*_in`) and the live count `tb_octs_timer_count` on every
`clk_smc_i` rise, the clock the timer counts on, so a pulse width, a credit spacing and a
count step are cycle counts of that trace. The role masks are graded where each sentence
places them: a SECONDARY's outputs at the timer ports and at the pads; a PRIMARY's inputs by
the count, with the pulses that reached the timer's input ports reported, since the padring
disables the pad receivers of a PRIMARY before the timer masks a synchronized edge. A match's
cycle is read from the trace as the cycle the count equals the preset, so no leg depends on
the latency of the AXI writes that carry the preset.

The timer runs from the SECONDARY phase's load on, so every PRIMARY leg raises its load
pulse with a preset match. `CTRL` changes only raise `CREDIT_VAL` and `PULSE_WIDTH`, which
keeps both above the counters they bound.

The SECONDARY phase runs first: switching a chiplet to SECONDARY with a live count would
leave the count ahead of the expected count the sync pulse sets.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, ReadOnly, RisingEdge, with_timeout

from .smc_addr_map import gpio_intf_u32, reg_field_encode, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_octs_dual_sync_test_seq import (
    _OCTS_COUNT_HI,
    _OCTS_COUNT_LO,
    _OCTS_CTRL,
    _OCTS_GPIO_ENABLE,
    _OCTS_H,
    _OCTS_PRESET_HI,
    _OCTS_PRESET_LO,
    _OCTS_STATUS,
    _OCTS_STATUS_MODE,
    _OCTS_STATUS_RUNNING,
    _OCTS_TIMER_GPIO_ENABLE,
)
from .smc_octs_sync_bfm import drive_secondary_sync_then_credits, pulse_high
from .smc_pad_table import pad_index

SYNC_PAD = pad_index("System Timer Sync Load")
CREDIT_PAD = pad_index("System Timer Credit Count")
SYNC_DATA_CTRL = smc_indexed_addr("SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_BASE_ADDR", SYNC_PAD)
CREDIT_DATA_CTRL = smc_indexed_addr(
    "SMC_TOP_GPIO_INTF_WRAP_GPIO_INTF_DATA_CTRL_BASE_ADDR", CREDIT_PAD
)
#: DATA_CTRL word that makes the register path own a pad as an output driving 1.
REG_DRIVES_ONE = (
    gpio_intf_u32("GPIO_INTF__DATA_CTRL__INTERFACE_ENABLE_bm")
    | (1 << gpio_intf_u32("GPIO_INTF__DATA_CTRL__ENABLE_RX_TX_bp"))
    | gpio_intf_u32("GPIO_INTF__DATA_CTRL__CORE2PAD_bm")
)
#: The preset the SECONDARY phase loads.
PRESET = 0x100
SHORT_CREDIT = 0x10
LONG_CREDIT = 0xFF
#: (CREDIT_VAL, PULSE_WIDTH, high run the document gives) graded on both pads, in the order
#: that only raises either field.
PULSE_SETTINGS = (
    (SHORT_CREDIT, 0, 1),
    (SHORT_CREDIT, 2, 2),
    (SHORT_CREDIT, 7, 7),
    (LONG_CREDIT, 7, 7),
)
#: The pulse that covers most of a LONG_CREDIT interval, so a second match lands inside it.
WIDE_PULSE = 0xF0
INJECT_PULSES = 3
INJECT_WIDTH = 4
#: clk_smc_i cycles for an injected credit to cross the pad and the synchronizer.
CREDIT_SETTLE_CYCLES = 16
INJECT_GAP = 20
#: Counts a preset is written ahead of the live count, above the two AXI writes that carry it.
MATCH_AHEAD = 0x100
#: Counts between the two presets of the no-queue leg: the second match lands inside the
#: first one's WIDE_PULSE.
IN_PULSE_AHEAD = 200
#: Rises a bounded trace wait may take: two credit rises after a CTRL write, a match after a
#: preset write, a pad level after a DATA_CTRL write.
TRACE_BOUND = 3 * LONG_CREDIT + 32
#: Cycles the SECONDARY outputs are watched for after the inject, in credit intervals.
QUIET_INTERVALS = 4


def _ctrl(credit: int, pulse: int) -> int:
    return reg_field_encode(
        _OCTS_H, "SYSTEM_TIMER_OCTS", "CTRL", credit_val=credit, pulse_width=pulse, step=1
    )


class _OctsTrace:
    """Per-`clk_smc_i` samples of pad 55, pad 56, the timer's pulse ports and the live count."""

    PORTS = (
        "tb_octs_core_sync_load_out",
        "tb_octs_core_credit_out",
        "tb_octs_core_sync_load_in",
        "tb_octs_core_credit_in",
    )

    def __init__(self, dut) -> None:
        self.dut = dut
        self.sync: list[int] = []
        self.credit: list[int] = []
        self.count: list[int] = []
        self.ports: dict[str, list[int]] = {name: [] for name in self.PORTS}
        self.stop = False

    @property
    def cycle(self) -> int:
        return len(self.sync)

    async def run(self) -> None:
        clk = self.dut.clk_smc_i
        while not self.stop:
            await RisingEdge(clk)
            await ReadOnly()
            samples = []
            for name in ("tb_octs_sync_load_from_dut", "tb_octs_cnt_credit_from_dut"):
                value = getattr(self.dut, name).value
                assert value.is_resolvable, f"{name} unresolvable at trace cycle {self.cycle}"
                samples.append(int(value))
            count = self.dut.tb_octs_timer_count.value
            assert count.is_resolvable, f"tb_octs_timer_count unresolvable at {self.cycle}"
            self.sync.append(samples[0])
            self.credit.append(samples[1])
            self.count.append(int(count))
            for name in self.PORTS:
                value = getattr(self.dut, name).value
                assert value.is_resolvable, f"{name} unresolvable at trace cycle {self.cycle}"
                self.ports[name].append(int(value))

    def port_high(self, name: str, lo: int, hi: int) -> int:
        """Samples of timer port `name` at 1 in [lo, hi)."""
        return sum(self.ports[name][lo:hi])

    @staticmethod
    def rises(samples: list[int], lo: int, hi: int) -> list[int]:
        """Cycles in (lo, hi] at which `samples` goes 0 -> 1."""
        return [i for i in range(lo + 1, hi + 1) if samples[i] and not samples[i - 1]]

    @staticmethod
    def runs(samples: list[int], lo: int, hi: int) -> list[tuple[int, int]]:
        """(start, length) of every high run that starts after lo and ends at or before hi."""
        out = []
        start = None
        for i in range(lo + 1, hi + 1):
            if samples[i] and not samples[i - 1]:
                start = i
            elif not samples[i] and start is not None:
                out.append((start, i - start))
                start = None
        return out

    def first_at(self, target: int, lo: int) -> int | None:
        """The first cycle at or after `lo` at which the count equals `target`."""
        for i in range(lo, self.cycle):
            if self.count[i] == target:
                return i
        return None

    def off_course(self, lo: int, hi: int) -> list[tuple[int, int]]:
        """(cycle, step) of every count step in (lo, hi] that is not +1."""
        steps = ((i, self.count[i] - self.count[i - 1]) for i in range(lo + 1, hi + 1))
        return [(i, d) for i, d in steps if d != 1]


class smc_octs_pulse_timing_test_seq(SmcCsrSeq):
    """Grade the OCTS pulse widths, credit spacing, match rules, role masks and pad enable."""

    def __init__(self, name: str = "smc_octs_pulse_timing_test_seq") -> None:
        super().__init__(name)
        self.chk_seen: set[str] = set()
        self.waits: list[str] = []
        self.matches = 0

    def _chk(self, token: str, text: str) -> None:
        cocotb.log.info("%s: %s", token, text)
        self.chk_seen.add(token)

    # ---- bench samples ---------------------------------------------------------------------

    @staticmethod
    def _bit(name: str, pad: int) -> int:
        value = getattr(cocotb.top, name).value
        assert value.is_resolvable, f"{name} unresolvable"
        return (int(value) >> pad) & 1

    def _pad_state(self) -> dict[str, int]:
        return {
            f"{n}[{p}]": self._bit(n, p)
            for n in ("tb_lsio_interface_select", "tb_core2pad_en_o", "tb_pad2core_en_o")
            for p in (SYNC_PAD, CREDIT_PAD)
        }

    async def _await_pad(self, label: str, name: str, pad: int, want: int) -> int:
        """Poll `name[pad]` every rise until it reads `want`; expiry fails."""
        clk = cocotb.top.clk_smc_i
        last = None
        for cycle in range(1, TRACE_BOUND + 1):
            await RisingEdge(clk)
            await ReadOnly()
            last = self._bit(name, pad)
            if last == want:
                self.waits.append(f"{label}: {name}[{pad}]=={want} after {cycle} rises")
                await RisingEdge(clk)
                return cycle
        raise AssertionError(
            f"{label}: {name}[{pad}] read {last}, not {want}, within {TRACE_BOUND} clk_smc_i"
        )

    async def _await_trace(self, label: str, trace: _OctsTrace, found) -> int:
        """Advance the trace until `found(trace)` returns a cycle; expiry fails."""
        clk = cocotb.top.clk_smc_i
        for cycle in range(1, TRACE_BOUND + 1):
            await RisingEdge(clk)
            hit = found(trace)
            if hit is not None:
                self.waits.append(f"{label}: trace cycle {hit} after {cycle} rises")
                return hit
        raise AssertionError(f"{label}: not seen within {TRACE_BOUND} clk_smc_i")

    async def _read_count(self, label: str) -> int:
        lo = await self.csr_read(f"{label}_LO", _OCTS_COUNT_LO)
        hi = await self.csr_read(f"{label}_HI", _OCTS_COUNT_HI)
        return (hi << 32) | lo

    async def _match(
        self, label: str, trace: _OctsTrace, target: int | None = None
    ) -> tuple[int, int]:
        """Write a preset ahead of the count; return it and the trace cycle the count equals it."""
        if target is None:
            target = trace.count[-1] + MATCH_AHEAD
        await self.csr_write(f"{label}_LO", _OCTS_PRESET_LO, target & 0xFFFF_FFFF)
        await self.csr_write(f"{label}_HI", _OCTS_PRESET_HI, target >> 32)
        written = trace.cycle
        assert trace.count[-1] < target, (
            f"{label}: the count is 0x{trace.count[-1]:x} when the TIMER_PRESET_HI write returns, "
            f"at or past the preset 0x{target:x}; the leg needs the preset ahead of the count"
        )
        match = await self._await_trace(
            f"{label} match", trace, lambda t: t.first_at(target, written - 1)
        )
        self.matches += 1
        return target, match

    async def _credit_rise(self, label: str, trace: _OctsTrace, nth: int = 1) -> int:
        """The trace cycle of the `nth` credit rise on the pad after this call."""
        mark = trace.cycle
        return await self._await_trace(
            label,
            trace,
            lambda t: (t.rises(t.credit, mark, t.cycle - 1)[nth - 1 : nth] or [None])[0],
        )

    # ---- legs --------------------------------------------------------------------------------

    async def _entry(self) -> None:
        status = await self.csr_read("STATUS_ENTRY", _OCTS_STATUS)
        assert not status & (_OCTS_STATUS_MODE | _OCTS_STATUS_RUNNING), (
            f"STATUS=0x{status:08x} at entry; the strap is PRIMARY and nothing started the timer"
        )
        gpio_enable = await self.csr_read("GPIO_ENABLE_ENTRY", _OCTS_TIMER_GPIO_ENABLE)
        assert not gpio_enable & _OCTS_GPIO_ENABLE, f"TIMER_GPIO_ENABLE=0x{gpio_enable:x} at entry"
        state = self._pad_state()
        assert all(state[f"tb_lsio_interface_select[{p}]"] == 0 for p in (SYNC_PAD, CREDIT_PAD)), (
            f"pads {SYNC_PAD}/{CREDIT_PAD} LSIO-selected with TIMER_GPIO_ENABLE clear: {state}"
        )
        await self.csr_write("CTRL_ENTRY", _OCTS_CTRL, _ctrl(SHORT_CREDIT, 1))
        await self.csr_write("PRESET_LO", _OCTS_PRESET_LO, PRESET)
        await self.csr_write("PRESET_HI", _OCTS_PRESET_HI, 0)

    async def _secondary_phase(self, trace: _OctsTrace) -> dict[str, int]:
        """SECONDARY strap with the pads enabled: direction, inject, then quiet outputs."""
        dut = cocotb.top
        clk = dut.clk_smc_i
        await self.csr_write("GPIO_ENABLE_SET", _OCTS_TIMER_GPIO_ENABLE, _OCTS_GPIO_ENABLE)
        await self.csr_read(
            "GPIO_ENABLE_SET_RB", _OCTS_TIMER_GPIO_ENABLE, expected=_OCTS_GPIO_ENABLE
        )
        dut.tb_chiplet_is_primary.value = 0
        dut.tb_octs_sync_load_ext.value = 0
        dut.tb_octs_cnt_credit_ext.value = 0
        status = await self.csr_read("STATUS_SECONDARY", _OCTS_STATUS)
        assert status & _OCTS_STATUS_MODE, f"STATUS=0x{status:08x} under the SECONDARY strap"
        await self._await_pad("SEC_IE", "tb_pad2core_en_o", SYNC_PAD, 1)
        secondary = self._pad_state()
        assert all(
            secondary[f"tb_lsio_interface_select[{p}]"] == 1 for p in (SYNC_PAD, CREDIT_PAD)
        ), f"TIMER_GPIO_ENABLE=1 did not select pads {SYNC_PAD}/{CREDIT_PAD}: {secondary}"
        assert all(
            secondary[f"tb_core2pad_en_o[{p}]"] == 0 and secondary[f"tb_pad2core_en_o[{p}]"] == 1
            for p in (SYNC_PAD, CREDIT_PAD)
        ), f"SECONDARY pads are not inputs: {secondary}"

        mark = trace.cycle
        await drive_secondary_sync_then_credits(
            dut, clk, pulse_width=INJECT_WIDTH, num_credits=2, credit_gap_cycles=SHORT_CREDIT + 4
        )
        await ClockCycles(clk, SHORT_CREDIT + CREDIT_SETTLE_CYCLES)
        count = await self._read_count("COUNT_SECONDARY")
        status = await self.csr_read("STATUS_SECONDARY_RUN", _OCTS_STATUS)
        assert status & _OCTS_STATUS_RUNNING, (
            f"STATUS=0x{status:08x}: the injected sync did not start the SECONDARY"
        )
        want = PRESET + 3 * SHORT_CREDIT
        assert count == want, (
            f"SECONDARY COUNT 0x{count:x} after a sync and 2 credits, expected PRESET + 3 * "
            f"CREDIT_VAL = 0x{want:x}"
        )
        await ClockCycles(clk, QUIET_INTERVALS * SHORT_CREDIT)
        end = trace.cycle
        high = sum(trace.sync[mark:end]) + sum(trace.credit[mark:end])
        rises = len(trace.rises(trace.sync, mark, end - 1)) + len(
            trace.rises(trace.credit, mark, end - 1)
        )
        quiet = self._pad_state()
        core_high = trace.port_high("tb_octs_core_sync_load_out", mark, end) + trace.port_high(
            "tb_octs_core_credit_out", mark, end
        )
        assert high == 0 and rises == 0 and core_high == 0, (
            f"SECONDARY running (COUNT 0x{count:x}) drove pad {SYNC_PAD}/{CREDIT_PAD} data high on "
            f"{high} samples with {rises} rises and its own pulse outputs high on {core_high} "
            f"samples over {end - mark} clk_smc_i; the outputs remain inactive in SECONDARY mode"
        )
        assert all(quiet[f"tb_core2pad_en_o[{p}]"] == 0 for p in (SYNC_PAD, CREDIT_PAD)), (
            f"SECONDARY output enable set after the inject: {quiet}"
        )
        self._chk(
            "CHK-OCTS-SECONDARY-OUTPUTS-QUIET",
            f"SECONDARY strap, sync then 2 credits injected on pads {SYNC_PAD}/{CREDIT_PAD}: "
            f"RUNNING=1, COUNT=0x{count:x} = PRESET + 3 * CREDIT_VAL; over the {end - mark} clk_smc_i "
            f"from the inject to {QUIET_INTERVALS} x CREDIT_VAL 0x{SHORT_CREDIT:x} past it, the "
            f"timer's sync_load/credit outputs high on {core_high} samples and pad data high on "
            f"{high} samples, {rises} rises; core2pad_en[{SYNC_PAD}]="
            f"{quiet[f'tb_core2pad_en_o[{SYNC_PAD}]']} core2pad_en[{CREDIT_PAD}]="
            f"{quiet[f'tb_core2pad_en_o[{CREDIT_PAD}]']}",
        )
        return secondary

    async def _gpio_enable_pads(self, trace: _OctsTrace, secondary: dict[str, int]) -> None:
        """PRIMARY strap: GPIO_ENABLE 0 leaves the pads to the registers, 1 to the timer."""
        dut = cocotb.top
        clk = dut.clk_smc_i
        dut.tb_chiplet_is_primary.value = 1
        status = await self.csr_read("STATUS_PRIMARY", _OCTS_STATUS)
        assert not status & _OCTS_STATUS_MODE, f"STATUS=0x{status:08x} under the PRIMARY strap"
        await self.csr_write("GPIO_ENABLE_CLR", _OCTS_TIMER_GPIO_ENABLE, 0)
        await self.csr_read("GPIO_ENABLE_CLR_RB", _OCTS_TIMER_GPIO_ENABLE, expected=0)
        await self._await_pad("CLR_SEL", "tb_lsio_interface_select", SYNC_PAD, 0)
        released = self._pad_state()
        assert all(
            released[f"tb_lsio_interface_select[{p}]"] == 0 for p in (SYNC_PAD, CREDIT_PAD)
        ), f"pads still LSIO-selected with TIMER_GPIO_ENABLE clear: {released}"
        await self.csr_write("SYNC_PAD_REG", SYNC_DATA_CTRL, REG_DRIVES_ONE)
        await self.csr_write("CREDIT_PAD_REG", CREDIT_DATA_CTRL, REG_DRIVES_ONE)
        await self._await_pad("REG_OE", "tb_core2pad_en_o", CREDIT_PAD, 1)
        owned = self._pad_state()
        assert all(owned[f"tb_core2pad_en_o[{p}]"] == 1 for p in (SYNC_PAD, CREDIT_PAD)), (
            f"DATA_CTRL did not take pads {SYNC_PAD}/{CREDIT_PAD} with the select clear: {owned}"
        )
        preset, match = await self._match("MATCH_PADS_OFF", trace)
        status = await self.csr_read("STATUS_PADS_OFF", _OCTS_STATUS)
        assert status & _OCTS_STATUS_RUNNING, f"STATUS=0x{status:08x} under the PRIMARY strap"
        await ClockCycles(clk, 2 * SHORT_CREDIT)
        end = trace.cycle
        low = (end - match) * 2 - sum(trace.sync[match:end]) - sum(trace.credit[match:end])
        off_rises = len(trace.rises(trace.sync, match - 1, end - 1)) + len(
            trace.rises(trace.credit, match - 1, end - 1)
        )
        core_load = trace.port_high("tb_octs_core_sync_load_out", match, end)
        core_credit = trace.port_high("tb_octs_core_credit_out", match, end)
        assert core_load and core_credit, (
            f"the timer's own outputs were high on {core_load} (sync load) and {core_credit} "
            f"(credit) samples over {end - match} clk_smc_i from the preset match at trace cycle "
            f"{match}; the leg needs both pulses behind the pads it grades"
        )
        assert low == 0 and off_rises == 0, (
            f"with TIMER_GPIO_ENABLE clear the timer reached pads {SYNC_PAD}/{CREDIT_PAD}: data "
            f"low on {low} samples, {off_rises} rises over {end - match} clk_smc_i after the "
            f"preset match at trace cycle {match}, although DATA_CTRL holds both pads at 1"
        )

        await self.csr_write("GPIO_ENABLE_SET2", _OCTS_TIMER_GPIO_ENABLE, _OCTS_GPIO_ENABLE)
        await self.csr_read(
            "GPIO_ENABLE_SET2_RB", _OCTS_TIMER_GPIO_ENABLE, expected=_OCTS_GPIO_ENABLE
        )
        await self._await_pad("TIMER_DATA", "tb_octs_sync_load_from_dut", 0, 0)
        primary = self._pad_state()
        assert all(
            primary[f"tb_lsio_interface_select[{p}]"] == 1
            and primary[f"tb_core2pad_en_o[{p}]"] == 1
            and primary[f"tb_pad2core_en_o[{p}]"] == 0
            for p in (SYNC_PAD, CREDIT_PAD)
        ), f"PRIMARY pads with TIMER_GPIO_ENABLE set are not timer outputs: {primary}"
        mark = trace.cycle
        await ClockCycles(clk, 2 * SHORT_CREDIT + 4)
        end = trace.cycle
        credit_rises = trace.rises(trace.credit, mark, end - 1)
        sync_high = sum(trace.sync[mark:end])
        assert len(credit_rises) >= 2 and sync_high == 0, (
            f"with TIMER_GPIO_ENABLE set pad {CREDIT_PAD} showed {len(credit_rises)} credit rises "
            f"(need >= 2) and pad {SYNC_PAD} was high on {sync_high} samples with no match, over "
            f"{end - mark} clk_smc_i, although DATA_CTRL holds both pads at 1"
        )
        await self.csr_write("SYNC_PAD_RESTORE", SYNC_DATA_CTRL, 0)
        await self.csr_write("CREDIT_PAD_RESTORE", CREDIT_DATA_CTRL, 0)
        self._chk(
            "CHK-OCTS-GPIO-ENABLE-PADS",
            f"GPIO_ENABLE=1 SECONDARY: select[{SYNC_PAD}:{CREDIT_PAD}]=1, core2pad_en=0/0, "
            f"pad2core_en=1/1; GPIO_ENABLE=0 PRIMARY: select=0/0, DATA_CTRL=0x{REG_DRIVES_ONE:x} "
            f"took both pads (core2pad_en=1/1) and a match of preset 0x{preset:x} at trace cycle "
            f"{match} left them at 1 ({low} low samples, {off_rises} rises over "
            f"{2 * SHORT_CREDIT} clk_smc_i) while the timer's own sync-load and credit outputs "
            f"were high on {core_load} and {core_credit} samples; "
            f"GPIO_ENABLE=1 PRIMARY: select=1/1, core2pad_en=1/1, pad2core_en=0/0, pad "
            f"{CREDIT_PAD} carried {len(credit_rises)} credit rises and pad {SYNC_PAD} stayed 0 "
            f"over {end - mark} clk_smc_i with DATA_CTRL still 0x{REG_DRIVES_ONE:x}; "
            f"secondary state {secondary}",
        )

    async def _pulse_width_and_period(self, trace: _OctsTrace) -> None:
        clk = cocotb.top.clk_smc_i
        widths: list[str] = []
        periods: list[str] = []
        for credit, pulse, want in PULSE_SETTINGS:
            label = f"CV{credit:02X}_PW{pulse:02X}"
            ctrl = _ctrl(credit, pulse)
            await self.csr_write(f"CTRL_{label}", _OCTS_CTRL, ctrl)
            await self.csr_read(f"CTRL_{label}_RB", _OCTS_CTRL, expected=ctrl)
            settled = await self._credit_rise(f"{label} second credit rise", trace, nth=2)
            preset, match = await self._match(f"MATCH_{label}", trace)
            await ClockCycles(clk, 3 * credit + want + 4)
            end = trace.cycle - 1
            sync_runs = trace.runs(trace.sync, settled, end)
            credit_runs = trace.runs(trace.credit, settled, end)
            credit_rises = trace.rises(trace.credit, settled - 1, end)
            assert sync_runs == [(match, want)], (
                f"{label}: load pulse (start, length) runs {sync_runs} between trace cycles "
                f"{settled} and {end}, expected one run of {want} (PULSE_WIDTH {pulse}) that "
                f"starts at {match}, the cycle the count equals the preset 0x{preset:x}"
            )
            assert len(credit_runs) >= 2 and all(n == want for _, n in credit_runs), (
                f"{label}: credit pulse high runs {[n for _, n in credit_runs]} clk_smc_i, expected "
                f">= 2 runs of {want} (PULSE_WIDTH {pulse})"
            )
            gaps = [b - a for a, b in zip(credit_rises, credit_rises[1:])]
            after = [r for r in credit_rises if r > match]
            assert len(after) >= 2 and all(g == credit for g in gaps), (
                f"{label}: credit rises at {credit_rises} around the match at {match}: spacings "
                f"{gaps}, expected every one == CREDIT_VAL {credit} and >= 2 rises after the match"
            )
            off = trace.off_course(settled, end)
            assert not off, (
                f"{label}: the count left its +1 course at (cycle, step) {off[:8]} around the "
                f"match at {match}; a match does not reload the count"
            )
            widths.append(
                f"PW {pulse}: load {sync_runs[0][1]} from the match at {match}, credit "
                f"{sorted({n for _, n in credit_runs})}"
            )
            periods.append(
                f"CREDIT_VAL 0x{credit:02x}: {len(gaps)} spacings {sorted(set(gaps))}, match "
                f"{(match - credit_rises[0]) % credit} cycles into an interval"
            )
        self._chk(
            "CHK-OCTS-PULSE-WIDTH",
            "high run of every load and credit pulse in clk_smc_i == PULSE_WIDTH, 0 -> 1, the "
            "load pulse rising in the cycle the count equals the preset: " + "; ".join(widths),
        )
        self._chk(
            "CHK-OCTS-CREDIT-PERIOD",
            "credit rises spaced CREDIT_VAL clk_smc_i before and after a preset match, the count "
            "stepping +1 through it: " + "; ".join(periods),
        )

    async def _match_keeps_interval(self, trace: _OctsTrace) -> None:
        clk = cocotb.top.clk_smc_i
        credit, pulse = PULSE_SETTINGS[-1][:2]
        phase = credit // 3
        last = await self._credit_rise("INTERVAL credit rise", trace)
        preset, match = await self._match(
            "MATCH_INTERVAL", trace, trace.count[last] + credit + phase
        )
        assert match == last + credit + phase, (
            f"the count 0x{trace.count[last]:x} at the credit rise {last} reached the preset "
            f"0x{preset:x} at trace cycle {match}, not {credit + phase} cycles later"
        )
        await ClockCycles(clk, credit + pulse + 4)
        end = trace.cycle - 1
        rises = trace.rises(trace.credit, last, end)
        sync_rises = trace.rises(trace.sync, last, end)
        off = trace.off_course(last, end)
        assert sync_rises == [match], (
            f"load pulse rises {sync_rises} after the credit rise at {last}, expected one at the "
            f"match cycle {match}"
        )
        assert rises == [last + credit, last + 2 * credit], (
            f"after the match at {match} ({phase} cycles into the interval that began at "
            f"{last + credit}) the credit rises are {rises}: expected {last + credit} and "
            f"{last + 2 * credit}; a restarted interval would have pulsed at {match + credit}"
        )
        assert not off, f"the count left its +1 course at (cycle, step) {off[:8]} around the match"
        self._chk(
            "CHK-OCTS-MATCH-KEEPS-INTERVAL",
            f"CREDIT_VAL 0x{credit:02x}: credit rise at {last}, preset 0x{preset:x} matched at "
            f"{match} ({phase} cycles into the next interval) with one load pulse, next credit at "
            f"{rises[1]} == the interval's own phase; a restarted interval would have pulsed at "
            f"{match + credit}; all {end - last} count steps == 1",
        )

    async def _pulse_no_queue(self, trace: _OctsTrace) -> None:
        clk = cocotb.top.clk_smc_i
        credit, pulse = LONG_CREDIT, WIDE_PULSE
        ctrl = _ctrl(credit, pulse)
        await self.csr_write("CTRL_WIDE", _OCTS_CTRL, ctrl)
        await self.csr_read("CTRL_WIDE_RB", _OCTS_CTRL, expected=ctrl)
        first, rise = await self._match("MATCH_WIDE", trace)
        second, inside = await self._match("MATCH_IN_PULSE", trace, first + IN_PULSE_AHEAD)
        await self.csr_read("MATCH_IN_PULSE_LO_RB", _OCTS_PRESET_LO, expected=second & 0xFFFF_FFFF)
        await self.csr_read("MATCH_IN_PULSE_HI_RB", _OCTS_PRESET_HI, expected=second >> 32)
        assert trace.sync[inside - 1] and inside - rise < pulse, (
            f"the second preset 0x{second:x} matched at {inside}, outside the load pulse that "
            f"rose at {rise} (width {pulse}); the no-queue rule needs a match inside a pulse"
        )
        await ClockCycles(clk, credit + pulse + 8)
        end = trace.cycle - 1
        sync_runs = trace.runs(trace.sync, rise - 1, end)
        credit_high = sum(trace.credit[rise : rise + pulse])
        off = trace.off_course(rise, end)
        assert sync_runs == [(rise, pulse)], (
            f"load pulse (start, length) runs {sync_runs} from the first match at {rise} to "
            f"{end}: expected the one run ({rise}, {pulse}); the second match at {inside}, "
            f"{inside - rise} cycles into it, is dropped, not queued"
        )
        assert not off, (
            f"the count left its +1 course at (cycle, step) {off[:8]} around the dropped match at "
            f"{inside}"
        )
        self._chk(
            "CHK-OCTS-PULSE-NO-QUEUE",
            f"CREDIT_VAL 0x{credit:02x} PULSE_WIDTH 0x{pulse:02x}: preset 0x{first:x} matched at "
            f"{rise} and its load pulse ran {sync_runs[0][1]} cycles; preset 0x{second:x} matched "
            f"at {inside}, {inside - rise} cycles into that pulse, and pad {SYNC_PAD} showed no "
            f"second pulse over the {end - rise} clk_smc_i watched; all count steps == 1; pad "
            f"{CREDIT_PAD} was high on {credit_high} samples under the load pulse; "
            f"{self.matches - 1} matches outside a load pulse each raised the load output",
        )

    async def _primary_ignores_inputs(self, trace: _OctsTrace) -> None:
        dut = cocotb.top
        clk = dut.clk_smc_i
        credit = SHORT_CREDIT
        mark = trace.cycle
        for _ in range(INJECT_PULSES):
            await pulse_high(dut.tb_octs_sync_load_ext, clk, INJECT_WIDTH, INJECT_GAP)
            await pulse_high(dut.tb_octs_cnt_credit_ext, clk, INJECT_WIDTH, INJECT_GAP)
        dut.tb_octs_sync_load_ext.value = 0
        dut.tb_octs_cnt_credit_ext.value = 0
        await ClockCycles(clk, 2 * credit)
        end = trace.cycle - 1
        off = trace.off_course(mark, end)
        status = await self.csr_read("STATUS_INJECT", _OCTS_STATUS)
        assert not off, (
            f"PRIMARY count left its +1 course at (cycle, step) {off[:8]} while {INJECT_PULSES} "
            f"sync and {INJECT_PULSES} credit pulses were injected on pads {SYNC_PAD}/{CREDIT_PAD}"
        )
        assert (status & (_OCTS_STATUS_MODE | _OCTS_STATUS_RUNNING)) == _OCTS_STATUS_RUNNING, (
            f"STATUS=0x{status:08x} after the inject under the PRIMARY strap"
        )
        rises = trace.rises(trace.credit, mark, end)
        gaps = [b - a for a, b in zip(rises, rises[1:])]
        reached = trace.port_high("tb_octs_core_sync_load_in", mark, end + 1) + trace.port_high(
            "tb_octs_core_credit_in", mark, end + 1
        )
        assert len(rises) >= 3 and all(g == credit for g in gaps), (
            f"PRIMARY credit rises during the inject {rises}, spacings {gaps}, expected CREDIT_VAL "
            f"{credit}"
        )
        self._chk(
            "CHK-OCTS-PRIMARY-IGNORES-INPUTS",
            f"PRIMARY running, {INJECT_PULSES} sync and {INJECT_PULSES} credit pulses of "
            f"{INJECT_WIDTH} clk_smc_i injected on pads {SYNC_PAD}/{CREDIT_PAD}: all "
            f"{end - mark} count steps == 1 (count 0x{trace.count[mark]:x} -> "
            f"0x{trace.count[end]:x}), STATUS=0x{status:08x}, own credit rises {len(rises)} "
            f"spaced {sorted(set(gaps))}; the timer's sync_load/credit input ports were high on "
            f"{reached} samples (the padring disables a PRIMARY's pad receivers); the same pins "
            f"loaded the SECONDARY count earlier in this run",
        )

    def _timeout_paths(self, trace: _OctsTrace) -> None:
        self._chk(
            "CHK-TIMEOUT-PATHS",
            f"{self.accesses} SEP_IN accesses bounded by the AXI driver timeout; {len(self.waits)} "
            f"trace waits bounded by {TRACE_BOUND} clk_smc_i: " + "; ".join(self.waits) + f"; "
            f"trace {trace.cycle} cycles",
        )

    async def body(self) -> None:
        dut = cocotb.top
        trace = _OctsTrace(dut)
        task = cocotb.start_soon(trace.run())
        try:
            await self._entry()
            secondary = await self._secondary_phase(trace)
            await self._gpio_enable_pads(trace, secondary)
            await self._primary_ignores_inputs(trace)
            await self._pulse_width_and_period(trace)
            await self._match_keeps_interval(trace)
            await self._pulse_no_queue(trace)
            self._timeout_paths(trace)
        finally:
            trace.stop = True
            await with_timeout(task, 1_000, "ns")
