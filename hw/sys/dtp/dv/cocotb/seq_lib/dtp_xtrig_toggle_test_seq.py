# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Toggle-lane scenarios of the ``toggle_lanes`` build, dispatched on ``scenario``.

- ``toggle``: every toggle lane transmits a directed and a seeded ``ct_src``
  pattern, judged against the toggle model, and receives a seeded level
  sequence on both edges; the acknowledges stay unused throughout.
- ``toggle_reset``: a system reset with toggle outputs and peer levels high,
  the first level after it, and a reset of the peer alone with the lanes'
  routes open and then closed.
- ``ctm_toggle_routes``: routes between a toggle lane and a wire-OR lane, a
  second toggle lane, and an external CTP in each mode, both ways.

Each scenario needs two toggle lanes and two wire-OR lanes. The SV-UVM twin
is ``uvm/seq_lib/dtp_xtrig_toggle_test_seq.svh``.
"""

from __future__ import annotations

from collections.abc import Sequence
from itertools import pairwise
from random import Random

from cocotb.triggers import ClockCycles
from env.dtp_xtrig_ctm_model import DtpXtrigCtmModel
from env.dtp_xtrig_toggle_model import (
    DtpXtrigToggleModel,
    DtpXtrigToggleTransmit,
    high_cycles,
    level_changes,
    rise_cycles,
)
from env.dtp_xtrig_types import (
    XTRIG_CT_DST_LATENCY,
    XTRIG_CTP_MODE_P2P,
    XTRIG_CTP_MODE_WIRE_OR,
    XTRIG_NUM_CTP,
    DtpXtrigLaneMode,
    external_ctp_port,
    internal_ct_mask,
    internal_ct_port,
)

from .dtp_xtrig_base_test_seq import dtp_xtrig_base_test_seq

# Observables of a transmit window: the lane's ct_src, its request level and
# level change, and the acknowledge outputs.
TX_SIGNALS = (
    "xtrig_int_ct_src",
    "xtrig_ctm_src_req",
    "xtrig_ctm_src_req_edge",
    "xtrig_ctm_dst_ack",
)
# Observables of a receive window: the peer levels, the receive pulses, and
# the acknowledge outputs.
RX_SIGNALS = ("xtrig_ctm_dst_req", "xtrig_int_ct_dst", "xtrig_ctm_dst_ack")
# Observables of a reset window.
RESET_SIGNALS = (
    "xtrig_ctm_src_req",
    "xtrig_ctm_src_req_edge",
    "xtrig_ctm_dst_req",
    "xtrig_int_ct_dst",
)
# Observables of a peer-reset window: the receive pulses and every output a
# route can reach.
PEER_RESET_SIGNALS = (
    "xtrig_int_ct_dst",
    "xtrig_ctm_src_trig",
    "xtrig_ctp_req_out_dout_en",
    "xtrig_ctp_req_out_dout",
)


def lane_mask(lanes: Sequence[int]) -> int:
    """One bit per internal lane of ``lanes``."""
    return sum(1 << lane for lane in lanes)


class dtp_xtrig_toggle_test_seq(dtp_xtrig_base_test_seq):
    """Toggle-lane transmit, receive, reset and route scenarios."""

    # Window cycles a seeded transmit pattern spans, and the chance that a
    # cycle of it carries a ct_src pulse.
    TX_RANDOM_CYCLES = 40
    TX_RANDOM_DENSITY = 0.4
    # Cycles from the last ct_src pulse of a pattern until its window
    # closes, past the hold and the two-cycle transmit latency.
    TX_DRAIN_CYCLES = 4
    # Cycles from a wire-OR source request to the ct_src it gives, through
    # the receive latency and the CTM.
    TX_SOURCE_CYCLES = 6
    # Level changes in a seeded receive sequence, and the cycles each level
    # holds; the first two hold the two-cycle minimum the peer must keep.
    RX_CHANGES = 8
    RX_HOLD_MIN_CYCLES = 2
    RX_HOLD_MAX_CYCLES = 6
    RX_DRAIN_CYCLES = XTRIG_CT_DST_LATENCY + 3
    # Cycles the system reset holds, and the cycles watched after its
    # release: past the second cycle after the input enable rises, when the
    # edge detector starts reporting.
    RESET_HOLD_CYCLES = 3
    RESET_TAIL_CYCLES = 8

    # ------------------------------------------------------------------
    # Lanes
    # ------------------------------------------------------------------
    @property
    def toggle_lanes(self) -> list[int]:
        return self.xtrig.int_lanes.lanes(DtpXtrigLaneMode.TOGGLE)

    @property
    def wire_or_lanes(self) -> list[int]:
        return self.xtrig.int_lanes.lanes(DtpXtrigLaneMode.WIRE_OR)

    def toggle_model(self, lane: int) -> DtpXtrigToggleModel:
        return DtpXtrigToggleModel(self.xtrig.int_lanes.stretches[lane])

    def require_toggle_lanes(self) -> None:
        if len(self.toggle_lanes) < 2 or len(self.wire_or_lanes) < 2:
            raise ValueError(
                f"{self.scenario} needs two toggle and two wire-OR internal lanes; "
                "run it on the toggle_lanes build target"
            )

    @staticmethod
    def seeded_subset(rng: Random, lanes: Sequence[int]) -> list[int]:
        """A seeded non-empty subset of ``lanes``."""
        return sorted(rng.sample(list(lanes), rng.randint(1, len(lanes))))

    def toggle_levels(self, name: str) -> int:
        return self.xtrig.sample_signal(name) & self.xtrig.int_lanes.toggle_mask

    # ------------------------------------------------------------------
    # Transmit, hold, burst, receive and acknowledges
    # ------------------------------------------------------------------
    async def run_toggle(self) -> None:
        self.log_banner("DTP XTRIG toggle lanes: transmit, hold, burst, receive, acknowledges")
        self.require_toggle_lanes()
        rng = self.rng("xtrig_toggle")
        lanes = rng.sample(self.toggle_lanes, len(self.toggle_lanes))
        for lane in lanes:
            sources = rng.sample(self.wire_or_lanes, 2)
            self.log_step(
                "transmit",
                "Toggle lane %d (stretch_mult=%d) fed by wire-OR lanes %d and %d",
                lane,
                self.xtrig.int_lanes.stretches[lane],
                *sources,
            )
            await self.program_routes(
                internal_ct_mask(*sources),
                1 << internal_ct_port(lane),
                label=f"toggle.lane{lane}.tx",
            )
            await self.run_toggle_transmit_directed(lane, sources)
            await self.run_toggle_transmit_random(lane, sources, rng)
            self.log_step("receive", "Toggle lane %d receives a seeded level sequence", lane)
            await self.run_toggle_receive(lane, rng)
        await self.clear_ctm_routes()
        self.log_summary("toggle", lanes=lanes)

    async def drive_ct_src_pattern(self, sources: Sequence[int], offsets: Sequence[int]) -> None:
        """Give the lane the two sources route to a ct_src pulse at every offset.

        Each pulse is a one-cycle request on the source the offset's parity
        selects, so two pulses one cycle apart come from different sources
        and each source's requests have a low cycle between them.
        """
        wanted = set(offsets)
        for cycle in range(max(offsets) + 1):
            levels = self.toggle_levels("xtrig_ctm_dst_req")
            if cycle in wanted:
                levels |= 1 << sources[cycle % 2]
            self.xtrig.set_ctm_dst_req(levels)
            await ClockCycles(self.xtrig.clk, 1)
        self.xtrig.set_ctm_dst_req(self.toggle_levels("xtrig_ctm_dst_req"))

    async def transmit_window(
        self, lane: int, sources: Sequence[int], offsets: Sequence[int], *, label: str
    ) -> tuple[DtpXtrigToggleTransmit, tuple[int, ...], tuple[int, ...]]:
        """Drive ``offsets`` onto the lane's ct_src and judge what it transmits.

        Returns the model's verdict on the ct_src the lane saw, the window
        cycles its level changed, and the window cycles of its ct_src pulses.
        The pattern reaches ct_src as driven (CHK-XTRIG-SIGNAL); the lane
        changes its level once per accepted pulse, two cycles after it
        (CHK-XTRIG-TOGGLE-TX); each level lasts the hold at least
        (CHK-XTRIG-TOGGLE-HOLD); and the acknowledge outputs of the toggle
        lanes stay low (CHK-XTRIG-TOGGLE-ACK).
        """
        model = self.toggle_model(lane)
        window = self.xtrig.activity_window(TX_SIGNALS, trace=True)
        window.start()
        await ClockCycles(self.xtrig.clk, 2)
        await self.drive_ct_src_pattern(sources, offsets)
        await ClockCycles(
            self.xtrig.clk, self.TX_SOURCE_CYCLES + model.hold_cycles + self.TX_DRAIN_CYCLES
        )
        activity, _hold, _last = await window.stop()
        ct_src = high_cycles(window.bit_trace("xtrig_int_ct_src", lane))
        changes = high_cycles(window.bit_trace("xtrig_ctm_src_req_edge", lane))
        verdict = model.transmit(window.bit_trace("xtrig_int_ct_src", lane))
        first = ct_src[0] if ct_src else -1
        self.check_evidence(
            self.CHK_SIGNAL,
            f"{label}.ct_src_pattern",
            int(tuple(cycle - first for cycle in ct_src) == tuple(o - offsets[0] for o in offsets)),
            1,
            context=f"ct_src@{ct_src} offsets={tuple(offsets)}",
        )
        self.check_evidence(
            self.CHK_TOGGLE_TX,
            f"{label}.changes",
            int(changes == verdict.changes),
            1,
            context=f"changed@{changes} predicted@{verdict.changes} "
            f"accepted@{verdict.accepted} discarded@{verdict.discarded}",
        )
        self.check_evidence(
            self.CHK_TOGGLE_TX,
            f"{label}.one_change_per_accept",
            len(changes),
            len(verdict.accepted),
        )
        shortest = min((b - a for a, b in pairwise(changes)), default=model.hold_cycles)
        self.check_evidence(
            self.CHK_TOGGLE_HOLD,
            f"{label}.min_level",
            int(shortest >= model.hold_cycles),
            1,
            context=f"shortest level {shortest} cycles, hold {model.hold_cycles}",
        )
        self.check_evidence(
            self.CHK_TOGGLE_ACK,
            f"{label}.dst_ack_idle",
            activity["xtrig_ctm_dst_ack"] & self.xtrig.int_lanes.toggle_mask,
            0,
        )
        return verdict, changes, ct_src

    async def run_toggle_transmit_directed(self, lane: int, sources: Sequence[int]) -> None:
        """A pulse in the last cycle of a hold, the first free cycle, and a burst filling the next hold.

        With hold ``h`` the pulses are at 0, h-1, h to 2h-1, and 2h: the lane
        accepts 0, h and 2h. The source acknowledge input of every toggle lane
        is held high throughout, which leaves the transmit as the model
        predicts (CHK-XTRIG-TOGGLE-ACK).
        """
        label = f"toggle.lane{lane}.directed"
        hold = self.toggle_model(lane).hold_cycles
        offsets = (0, hold - 1, *range(hold, 2 * hold), 2 * hold)
        await self.idle_inputs()
        self.xtrig.set_ctm_src_ack(self.xtrig.int_lanes.toggle_mask)
        verdict, changes, ct_src = await self.transmit_window(lane, sources, offsets, label=label)
        self.xtrig.set_ctm_src_ack(0)
        first = ct_src[0] if ct_src else 0
        self.check_evidence(
            self.CHK_TOGGLE_HOLD,
            f"{label}.hold_ends",
            int(tuple(b - a for a, b in pairwise(changes))[:1] == (hold,)),
            1,
            context=f"changed@{changes}: the pulse at +{hold - 1} is discarded, +{hold} accepted",
        )
        burst_end = first + 2 * hold + 2
        self.check_evidence(
            self.CHK_TOGGLE_BURST,
            f"{label}.one_change",
            sum(1 for cycle in changes if first + hold + 2 <= cycle < burst_end),
            1,
            context=f"changed@{changes}: {hold} pulses from +{hold} give one change",
        )
        self.check_evidence(
            self.CHK_TOGGLE_ACK,
            f"{label}.src_ack_ignored",
            int(changes == verdict.changes),
            1,
            context=f"ctm_src_ack=0x{self.xtrig.int_lanes.toggle_mask:x} changed@{changes}",
        )

    async def run_toggle_transmit_random(
        self, lane: int, sources: Sequence[int], rng: Random
    ) -> None:
        """A seeded ct_src pattern judged against the model."""
        offsets = [
            cycle for cycle in range(self.TX_RANDOM_CYCLES) if rng.random() < self.TX_RANDOM_DENSITY
        ] or [0]
        await self.idle_inputs()
        await self.transmit_window(lane, sources, offsets, label=f"toggle.lane{lane}.random")

    async def run_toggle_receive(self, lane: int, rng: Random) -> None:
        """A seeded level sequence on the lane gives one ct_dst per change, three cycles later.

        CHK-XTRIG-TOGGLE-RX compares the receive pulses with the model and
        counts them on rising and on falling levels; the acknowledge outputs
        stay low (CHK-XTRIG-TOGGLE-ACK).
        """
        label = f"toggle.lane{lane}.receive"
        holds = [self.RX_HOLD_MIN_CYCLES] * 2 + [
            rng.randint(self.RX_HOLD_MIN_CYCLES, self.RX_HOLD_MAX_CYCLES)
            for _ in range(self.RX_CHANGES - 2)
        ]
        await self.idle_inputs()
        window = self.xtrig.activity_window(RX_SIGNALS, trace=True)
        window.start()
        await ClockCycles(self.xtrig.clk, 2)
        for hold in holds:
            self.xtrig.set_ctm_dst_req(self.toggle_levels("xtrig_ctm_dst_req") ^ (1 << lane))
            await ClockCycles(self.xtrig.clk, hold)
        await ClockCycles(self.xtrig.clk, self.RX_DRAIN_CYCLES)
        activity, _hold, _last = await window.stop()
        levels = window.bit_trace("xtrig_ctm_dst_req", lane)
        received = high_cycles(window.bit_trace("xtrig_int_ct_dst", lane))
        predicted = DtpXtrigToggleModel.receive(levels)
        self.check_evidence(
            self.CHK_TOGGLE_RX,
            f"{label}.ct_dst",
            int(received == predicted),
            1,
            context=f"holds={holds} ct_dst@{received} predicted@{predicted}",
        )
        rises = set(rise_cycles(levels))
        falls = set(level_changes(levels)) - rises
        for edge, cycles in (("rise", rises), ("fall", falls)):
            self.check_evidence(
                self.CHK_TOGGLE_RX,
                f"{label}.{edge}s_received",
                sum(1 for cycle in cycles if cycle + XTRIG_CT_DST_LATENCY in received),
                len(cycles),
                context=f"{edge}s@{sorted(cycles)} ct_dst@{received}",
            )
        self.check_evidence(
            self.CHK_TOGGLE_ACK,
            f"{label}.dst_ack_idle",
            activity["xtrig_ctm_dst_ack"] & self.xtrig.int_lanes.toggle_mask,
            0,
        )

    # ------------------------------------------------------------------
    # Reset
    # ------------------------------------------------------------------
    async def run_toggle_reset(self) -> None:
        self.log_banner("DTP XTRIG toggle lanes: first level after reset, one-end reset")
        self.require_toggle_lanes()
        rng = self.rng("xtrig_toggle_reset")
        lanes = self.toggle_lanes
        outputs_high = self.seeded_subset(rng, lanes)
        peer_high = self.seeded_subset(rng, lanes)
        await self.set_toggle_outputs(lane_mask(outputs_high), rng)
        self.xtrig.set_ctm_dst_req(lane_mask(peer_high))
        await ClockCycles(self.xtrig.clk, self.RX_HOLD_MIN_CYCLES + self.RX_DRAIN_CYCLES)
        self.log_step(
            "reset",
            "System reset with toggle outputs %s and peer levels %s high",
            outputs_high,
            peer_high,
        )
        await self.run_toggle_system_reset(outputs_high, peer_high)
        self.log_step("first_change", "Every toggle lane's peer changes its level once")
        await self.run_toggle_first_change()
        peer_reset = self.seeded_subset(rng, lanes)
        destination = rng.choice(self.wire_or_lanes)
        self.log_step(
            "peer_reset",
            "The peer of lanes %s resets, routed to wire-OR lane %d, then with routes closed",
            peer_reset,
            destination,
        )
        await self.run_toggle_peer_reset(peer_reset, destination, routed=True)
        await self.run_toggle_peer_reset(peer_reset, destination, routed=False)
        self.log_summary(
            "toggle_reset",
            outputs_high=outputs_high,
            peer_high=peer_high,
            peer_reset=peer_reset,
            destination=destination,
        )

    async def set_toggle_outputs(self, mask: int, rng: Random) -> None:
        """Bring the toggle lane outputs to ``mask`` with one trigger on each lane that differs.

        A seeded wire-OR lane routed to those lanes requests once; the routes
        close again once the longest hold has passed (CHK-XTRIG-SIGNAL).
        """
        flips = self.toggle_levels("xtrig_ctm_src_req") ^ mask
        if flips:
            source = rng.choice(self.wire_or_lanes)
            await self.program_routes(
                internal_ct_mask(source),
                internal_ct_mask(*(lane for lane in self.toggle_lanes if (flips >> lane) & 1)),
                label="toggle_reset.set_outputs",
            )
            await self.xtrig.pulse_ctm_dst_req(1 << source)
            longest = max(self.toggle_model(lane).hold_cycles for lane in self.toggle_lanes)
            await ClockCycles(self.xtrig.clk, self.TX_SOURCE_CYCLES + longest)
            await self.clear_ctm_routes()
        self.check_evidence(
            self.CHK_SIGNAL,
            "toggle_reset.outputs_set",
            self.toggle_levels("xtrig_ctm_src_req"),
            mask,
        )

    async def run_toggle_system_reset(self, outputs_high: list[int], peer_high: list[int]) -> None:
        """A system reset changes each high toggle output once and gives no trigger on release.

        The toggle register resets to 0, so each output that was high falls
        once, which is the one trigger the peer sees, and the others do not
        move (CHK-XTRIG-TOGGLE-RESET). The peer holds its levels through the
        reset; the first level after it is the reference, so no toggle lane
        gives a ct_dst (CHK-XTRIG-TOGGLE-FIRST). The reset is counted
        (CHK-RESET-COUNT) and the CSR shadows reset with the DUT.
        """
        before = self.cfg.tb_if.sample("sys_rst_assert_count")
        window = self.xtrig.activity_window(RESET_SIGNALS, trace=True)
        window.start()
        await ClockCycles(self.xtrig.clk, 1)
        self.xtrig.set_sys_reset(active=True)
        await ClockCycles(self.xtrig.clk, self.RESET_HOLD_CYCLES)
        self.xtrig.set_sys_reset(active=False)
        self.ctm_model = DtpXtrigCtmModel()
        self.cfg.xtrig_ctp_shadow.clear()
        await ClockCycles(self.xtrig.clk, self.RESET_TAIL_CYCLES)
        activity, hold, last = await window.stop()
        self.check_reset_counted(
            "sys_rst_assert_count",
            before,
            self.cfg.tb_if.sample("sys_rst_assert_count"),
            f"toggle_reset cycles={self.RESET_HOLD_CYCLES}",
        )
        for lane in self.toggle_lanes:
            changes = high_cycles(window.bit_trace("xtrig_ctm_src_req_edge", lane))
            self.check_evidence(
                self.CHK_TOGGLE_RESET,
                f"toggle_reset.dut.lane{lane}.changes",
                len(changes),
                int(lane in outputs_high),
                context=f"changed@{changes} outputs_high={outputs_high}",
            )
        toggle = self.xtrig.int_lanes.toggle_mask
        self.check_evidence(
            self.CHK_TOGGLE_RESET,
            "toggle_reset.dut.outputs_low",
            last["xtrig_ctm_src_req"] & toggle,
            0,
        )
        peer = lane_mask(peer_high)
        self.check_evidence(
            self.CHK_SIGNAL,
            "toggle_reset.peer_held",
            int(
                (activity["xtrig_ctm_dst_req"] & toggle, hold["xtrig_ctm_dst_req"] & toggle)
                == (peer, peer)
            ),
            1,
            context=f"peer levels 0x{peer:x}",
        )
        self.check_evidence(
            self.CHK_TOGGLE_FIRST,
            "toggle_reset.first_level",
            activity["xtrig_int_ct_dst"] & toggle,
            0,
            context=f"peer levels 0x{peer:x} through the reset and {self.RESET_TAIL_CYCLES} cycles",
        )

    async def run_toggle_first_change(self) -> None:
        """The first level change after the reset gives one ct_dst on every toggle lane.

        The reference is the level the peer held through the reset, so a
        lane held high gives its trigger on the fall and a lane held low on
        the rise (CHK-XTRIG-TOGGLE-FIRST).
        """
        window = self.xtrig.activity_window(RX_SIGNALS, trace=True)
        window.start()
        await ClockCycles(self.xtrig.clk, 2)
        self.xtrig.set_ctm_dst_req(
            self.toggle_levels("xtrig_ctm_dst_req") ^ self.xtrig.int_lanes.toggle_mask
        )
        await ClockCycles(self.xtrig.clk, self.RX_HOLD_MIN_CYCLES + self.RX_DRAIN_CYCLES)
        await window.stop()
        for lane in self.toggle_lanes:
            levels = window.bit_trace("xtrig_ctm_dst_req", lane)
            received = high_cycles(window.bit_trace("xtrig_int_ct_dst", lane))
            self.check_evidence(
                self.CHK_TOGGLE_FIRST,
                f"toggle_reset.lane{lane}.first_change",
                int(received == DtpXtrigToggleModel.receive(levels) and len(received) == 1),
                1,
                context=f"from level {levels[0]} ct_dst@{received}",
            )

    async def run_toggle_peer_reset(
        self, lanes: list[int], destination: int, *, routed: bool
    ) -> None:
        """The peer of ``lanes`` resets alone while their levels are high.

        Each lane receives the fall as one trigger (CHK-XTRIG-TOGGLE-RESET).
        With the lanes routed to the wire-OR ``destination`` it requests once;
        with every route closed no output moves.
        """
        label = f"toggle_reset.peer.{'routed' if routed else 'closed'}"
        mask = lane_mask(lanes)
        await self.clear_ctm_routes()
        self.xtrig.set_ctm_dst_req(self.toggle_levels("xtrig_ctm_dst_req") | mask)
        await ClockCycles(self.xtrig.clk, self.RX_HOLD_MIN_CYCLES + self.RX_DRAIN_CYCLES)
        if routed:
            await self.program_routes(
                internal_ct_mask(*lanes), internal_ct_mask(destination), label=label
            )
        window = self.xtrig.activity_window(PEER_RESET_SIGNALS)
        window.start()
        await ClockCycles(self.xtrig.clk, 2)
        self.xtrig.set_ctm_dst_req(self.toggle_levels("xtrig_ctm_dst_req") & ~mask)
        await ClockCycles(self.xtrig.clk, self.TX_SOURCE_CYCLES + self.ISOLATION_TAIL_CYCLES)
        activity, hold, _last = await window.stop()
        for lane in self.toggle_lanes:
            self.check_evidence(
                self.CHK_TOGGLE_RESET,
                f"{label}.lane{lane}.ct_dst",
                window.rises["xtrig_int_ct_dst"].get(lane, 0),
                int(lane in lanes),
            )
        self.check_evidence(
            self.CHK_TOGGLE_RESET,
            f"{label}.outputs",
            self.fired_vector(activity, hold),
            internal_ct_mask(destination) if routed else 0,
        )
        if routed:
            self.check_evidence(
                self.CHK_TOGGLE_RESET,
                f"{label}.one_trigger",
                window.rises["xtrig_ctm_src_trig"].get(destination, 0),
                1,
            )
        await self.clear_ctm_routes()

    # ------------------------------------------------------------------
    # Routes
    # ------------------------------------------------------------------
    async def run_ctm_toggle_routes(self) -> None:
        self.log_banner("DTP XTRIG CTM routes through a toggle lane")
        self.require_toggle_lanes()
        rng = self.rng("ctm_toggle_routes")
        lane, other = rng.sample(self.toggle_lanes, 2)
        wire_or = rng.choice(self.wire_or_lanes)
        ctp_wire_or, ctp_p2p = rng.sample(range(XTRIG_NUM_CTP), 2)
        toggle = internal_ct_port(lane)
        routes = [
            ("toggle_to_wire_or_lane", toggle, internal_ct_port(wire_or), XTRIG_CTP_MODE_WIRE_OR),
            ("wire_or_lane_to_toggle", internal_ct_port(wire_or), toggle, XTRIG_CTP_MODE_WIRE_OR),
            ("toggle_to_toggle", toggle, internal_ct_port(other), XTRIG_CTP_MODE_WIRE_OR),
            (
                "toggle_to_wire_or_ctp",
                toggle,
                external_ctp_port(ctp_wire_or),
                XTRIG_CTP_MODE_WIRE_OR,
            ),
            (
                "wire_or_ctp_to_toggle",
                external_ctp_port(ctp_wire_or),
                toggle,
                XTRIG_CTP_MODE_WIRE_OR,
            ),
            ("toggle_to_p2p_ctp", toggle, external_ctp_port(ctp_p2p), XTRIG_CTP_MODE_P2P),
            ("p2p_ctp_to_toggle", external_ctp_port(ctp_p2p), toggle, XTRIG_CTP_MODE_P2P),
        ]
        rng.shuffle(routes)
        for name, source, destination, mode in routes:
            self.log_step("route", "%s: CTM port %d to %d", name, source, destination)
            await self.verify_route(source, 1 << destination, mode, label=f"toggle_route.{name}")
        await self.program_ctp(ctp_p2p, mode=XTRIG_CTP_MODE_WIRE_OR)
        await self.clear_ctm_routes()
        self.log_summary(
            "ctm_toggle_routes",
            toggle_lane=lane,
            second_toggle_lane=other,
            wire_or_lane=wire_or,
            wire_or_ctp=ctp_wire_or,
            p2p_ctp=ctp_p2p,
            order=[name for name, *_ in routes],
        )
