# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""AVS_CFG_0, AVS_CFG_1 and AVS_CONFIG behaviour across the AVSBus CDC bridge.

Sources: hw/ip/avsbus_controller/regs/avsbus_controller.rdl,
hw/ip/avsbus_controller/doc/architecture.adoc, hw/sys/smc/doc/clk_rst.adoc.

Every AVS_CFG_1 field change is one write, read back as written. The force-bit write is
graded by the slave resync it requests: one AVS_SLAVE_RESYNC episode on the FSM debug bus
after the write, none in a window of the same length before it, with
AVS_CFG_0.RESYNC_INTERVAL at its maximum so that no periodic resync falls in either window.
The write of ones to the bits without a field also changes CLK_DIVIDER_VALUE, whose
readback and pad period show that the write reached the register. AVS_CFG_1 and AVS_CFG_0
are returned to the words read at the start.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, Edge, First, RisingEdge, Timer
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiGroupItem, SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import smc_addr
from .smc_avsbus_protocol_utils import AVS_CFG_0, AVS_CFG_1, avs_field
from .smc_avsbus_resync_force_test_seq import IDLE, RESYNC, STATE_WAIT_CYCLES, _Probes
from .smc_csr_seq_utils import SmcCsrSeq

AVS_CONFIG = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_CONFIG_BASE_ADDR")

_F = "AVSBUS_CONTROLLER__AVS_CFG_1__"
STOP_BM = avs_field(_F + "STOP_AVS_CLOCK_ON_IDLE_bm")
FORCE_BM = avs_field(_F + "FORCE_SLAVE_RESYNC_OPERATION_bm")
DIVIDER_BM = avs_field(_F + "CLK_DIVIDER_VALUE_bm")
DIVIDER_BP = avs_field(_F + "CLK_DIVIDER_VALUE_bp")
DIVIDER_RESET = avs_field(_F + "CLK_DIVIDER_VALUE_reset")
NUMERATOR_BM = avs_field(_F + "CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_bm")
NUMERATOR_BP = avs_field(_F + "CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_bp")
NUMERATOR_RESET = avs_field(_F + "CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_reset")
GPIO_ENABLE_RESET = avs_field("AVSBUS_CONTROLLER__AVS_CONFIG__AVS_GPIO_ENABLE_reset")
GPIO_ENABLE_BM = avs_field("AVSBUS_CONTROLLER__AVS_CONFIG__AVS_GPIO_ENABLE_bm")
MAX_RETRIES_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_0__MAX_RETRIES_bm")
MAX_RETRIES_BP = avs_field("AVSBUS_CONTROLLER__AVS_CFG_0__MAX_RETRIES_bp")
MAX_RETRIES_RESET = avs_field("AVSBUS_CONTROLLER__AVS_CFG_0__MAX_RETRIES_reset")
RESYNC_INTERVAL_RESET = avs_field("AVSBUS_CONTROLLER__AVS_CFG_0__RESYNC_INTERVAL_reset")
RESYNC_INTERVAL_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_0__RESYNC_INTERVAL_bm")

DEFINED_BM = STOP_BM | FORCE_BM | DIVIDER_BM | NUMERATOR_BM
WORD_MASK = 0xFFFF_FFFF
UNALLOCATED_BM = WORD_MASK & ~DEFINED_BM

DIVIDER_S3 = 0x0C
NUMERATOR_S3 = 0x40
DIVIDER_LANE2 = 0x10
DIVIDER_UNALLOCATED = 0x18
LANE2_STROBE = 0x4
#: Length of the no-write control window and of the window in which the forced resync must
#: start, in clk_periph_i cycles: one reset RESYNC_INTERVAL.
FORCE_WINDOW_PERIPH_CYCLES = RESYNC_INTERVAL_RESET
MEASURE_PERIODS = 8
ACCESS_TIMEOUT_NS = 50_000
EDGE_TIMEOUT_NS = 100_000
OKAY = 0
GROUP_AXI_ID = 0x21

STEPS = ("S1", "S2", "S3", "S4", "S5", "S6", "S7", "S8")
FENCE_TERMS = (
    "RESET_WORDS_READ",
    "FIELDS_WRITTEN",
    "BYTE_LANE_WRITTEN",
    "FORCE_WRITTEN",
    "UNALLOCATED_WRITTEN",
    "DIVIDER_RT",
    "ORDER_CHECKED",
    "AVS_CFG_1_RESTORED",
)
CHECKER_STEPS = (
    ("CHK-AVS-CSR-RESET", "S2"),
    ("CHK-AVS-CSR-FIELDS", "S3"),
    ("CHK-AVS-CSR-BYTE-LANE-2", "S4"),
    ("CHK-AVS-CSR-FORCE-CONTROL", "S5"),
    ("CHK-AVS-CSR-FORCE-PULSE", "S5"),
    ("CHK-AVS-CSR-UNALLOCATED", "S6"),
    ("CHK-CDC-AVS-RT", "S7"),
    ("CHK-CDC-AVS-ORDER", "S8"),
)


def _field(word: int, mask: int, pos: int) -> int:
    return (word & mask) >> pos


class smc_avs_cfg_csr_cdc_test_seq(SmcCsrSeq):
    """AVS_CFG_1 and AVS_CONFIG through the CDC bridge.

    Fields, strobes, the force bit reading 0 and ordering.
    """

    def __init__(self, name: str = "smc_avs_cfg_csr_cdc_test_seq") -> None:
        super().__init__(name)
        self.stamps: dict[str, int] = {}
        self.chk_stamps: dict[str, int] = {}
        self.chk_order: list[str] = []
        self.last_resp: int | None = None
        self.edge_waits = 0
        self.last_edge_state = "no edge wait yet"
        self.probes = _Probes()
        self.probe_waits = 0
        self.probe_wait_state = "no probe wait yet"

    @staticmethod
    def _member(
        label: str, op: SmcSysAxiOp, addr: int, data: int = 0, wstrb: int | None = None
    ) -> SmcSysAxiItem:
        item = SmcSysAxiItem(f"{'rd' if op == SmcSysAxiOp.READ else 'wr'}_{label}")
        item.op = op
        item.addr = addr
        item.length = 4
        item.timeout_ns = ACCESS_TIMEOUT_NS
        if op == SmcSysAxiOp.WRITE:
            item.wdata = data
            if wstrb is not None:
                item.wstrb = wstrb
        return item

    async def _access(
        self, label: str, op: SmcSysAxiOp, addr: int, data: int = 0, wstrb: int | None = None
    ) -> int:
        item = self._member(label, op, addr, data, wstrb)
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        self.last_resp = item.resp_code
        assert item.resp_code == OKAY, (
            f"{label} @ 0x{addr:08x}: response code {item.resp_code}, expected OKAY ({OKAY})"
        )
        return item.rdata

    async def _rd(self, label: str, addr: int, expected: int | None = None) -> int:
        got = await self._access(label, SmcSysAxiOp.READ, addr)
        if expected is not None:
            assert got == expected, f"{label}: read 0x{got:08x}, expected 0x{expected:08x}"
        return got

    async def _wr(self, label: str, addr: int, data: int, wstrb: int | None = None) -> None:
        await self._access(label, SmcSysAxiOp.WRITE, addr, data, wstrb)

    async def _group(self, name: str, items: list[SmcSysAxiItem]) -> None:
        """Issue accesses on one AXI ID so that they are outstanding together."""
        for item in items:
            item.axi_id = GROUP_AXI_ID
        group = SmcSysAxiGroupItem(name, items)
        await self.start_item(group)
        await self.finish_item(group)
        self.accesses += len(items)
        for item in items:
            self.last_resp = item.resp_code
            assert item.resp_code == OKAY, (
                f"{item.get_name()} @ 0x{item.addr:08x}: response code {item.resp_code}, "
                f"expected OKAY ({OKAY})"
            )

    async def _field_write(self, label: str, current: int, new: int) -> int:
        """Write a word that differs from the held one and read it back."""
        assert new != current, f"{label}: write 0x{new:08x} equals the held word"
        await self._wr(f"{label}_FIELDS", AVS_CFG_1, new)
        return await self._rd(f"{label}_RB", AVS_CFG_1, expected=new)

    @staticmethod
    def _clk() -> int:
        raw = cocotb.top.tb_avs_clk_from_dut.value
        assert raw.is_resolvable, f"the AVS clock at the pad is not resolvable: {raw}"
        return int(raw)

    async def _next_edge(self, label: str) -> None:
        self.edge_waits += 1
        result = await First(
            Edge(cocotb.top.tb_avs_clk_from_dut), Timer(EDGE_TIMEOUT_NS, unit="ns")
        )
        self.last_edge_state = f"{label} level={self._clk()}"
        if not isinstance(result, Edge):
            raise AssertionError(
                f"{label}: the AVS clock at the pad did not change in {EDGE_TIMEOUT_NS} ns; "
                f"it reads {self._clk()}"
            )

    async def _period_ps(self, label: str) -> int:
        """Span of MEASURE_PERIODS AVS clock periods at the pad, in ps."""
        while self._clk() != 0:
            await self._next_edge(f"{label} align low")
        await self._next_edge(f"{label} first rise")
        start = get_sim_time("ps")
        for period in range(MEASURE_PERIODS):
            await self._next_edge(f"{label} fall {period}")
            await self._next_edge(f"{label} rise {period}")
        span = get_sim_time("ps") - start
        assert span > 0, f"{label}: {MEASURE_PERIODS} AVS clock periods measured 0 ps"
        return span

    async def _probe_wait(self, label: str, cond) -> None:
        """Wait for ``cond`` on the FSM probe; fail after STATE_WAIT_CYCLES clk_periph_i cycles."""
        self.probe_waits += 1
        for used in range(STATE_WAIT_CYCLES):
            assert self.probes.fault is None, f"{label}: {self.probes.fault}"
            if cond():
                self.probe_wait_state = f"{label} met after {used} cycles"
                return
            await RisingEdge(cocotb.top.clk_periph_i)
        raise AssertionError(
            f"{label}: not met within {STATE_WAIT_CYCLES} clk_periph_i cycles; probe state "
            f"{self.probes.current}, AVS_SLAVE_RESYNC episodes {self.probes.resyncs}"
        )

    def _stamp(self, step: str) -> None:
        now = int(get_sim_time("ps"))
        self.stamps[step] = now
        cocotb.log.info("STEP %s: complete at %d ps", step, now)

    def _chk(self, chk_id: str, text: str) -> None:
        self.chk_order.append(chk_id)
        self.chk_stamps[chk_id] = int(get_sim_time("ps"))
        cocotb.log.info("%s: %s", chk_id, text)

    def _assert_fence(self) -> tuple[list[int], str]:
        assert list(self.stamps) == list(STEPS), f"step order {list(self.stamps)} != {STEPS}"
        times = [self.stamps[s] for s in STEPS]
        for prev, cur, step in zip(times, times[1:], STEPS[1:]):
            assert cur > prev, f"step {step} stamp {cur} ps is not after {prev} ps"
        expected = [c for c, _ in CHECKER_STEPS]
        assert self.chk_order == expected, f"checker lines {self.chk_order} != {expected}"
        for chk_id, step in CHECKER_STEPS:
            assert self.chk_stamps[chk_id] >= self.stamps[step], (
                f"{chk_id} printed at {self.chk_stamps[chk_id]} ps before {step} "
                f"completed at {self.stamps[step]} ps"
            )
        return times, ", ".join(f"{s}@{t}" for s, t in zip(STEPS, times))

    async def body(self) -> None:
        for sig in (
            "tb_avs_clk_from_dut",
            "tb_avs_mdata_from_dut",
            "tb_avsbus_cur_state_debug",
            "clk_periph_i",
        ):
            assert hasattr(cocotb.top, sig), f"{sig} is not visible on the bench top"

        # S1: setup is the base bring-up at the default triple; the words to restore are read.
        reset0 = (MAX_RETRIES_RESET << MAX_RETRIES_BP) | RESYNC_INTERVAL_RESET
        saved0 = await self._rd("AVS_CFG_0_SAVE", AVS_CFG_0, expected=reset0)
        saved1 = await self._rd("AVS_CFG_1_SAVE", AVS_CFG_1)
        self._stamp("S1")

        # S2: reset words.
        reset1 = (DIVIDER_RESET << DIVIDER_BP) | (NUMERATOR_RESET << NUMERATOR_BP)
        reset_cfg = await self._rd("AVS_CFG_1_RESET", AVS_CFG_1, expected=reset1)
        reset_config = await self._rd("AVS_CONFIG_RESET", AVS_CONFIG, expected=GPIO_ENABLE_RESET)
        assert saved1 == reset_cfg, (
            f"AVS_CFG_1 saved 0x{saved1:08x} != reset read 0x{reset_cfg:08x}"
        )
        self._stamp("S2")
        self._chk(
            "CHK-AVS-CSR-RESET",
            f"AVS_CFG_1=0x{reset_cfg:08x} (reset 0x{reset1:08x}) and "
            f"AVS_CONFIG=0x{reset_config:08x} (reset 0x{GPIO_ENABLE_RESET:08x}), both OKAY; "
            f"AVS_CFG_0=0x{saved0:08x} (reset 0x{reset0:08x}; MAX_RETRIES and RESYNC_INTERVAL "
            f"fields 0x{saved0 & (MAX_RETRIES_BM | RESYNC_INTERVAL_BM):08x})",
        )

        # S3: each field alone.
        cur = saved1
        notes: list[str] = []
        new = cur | STOP_BM
        cur = await self._field_write("STOP_1", cur, new)
        notes.append(f"stop={_field(cur, STOP_BM, 8)}")
        new = cur & ~STOP_BM
        cur = await self._field_write("STOP_0", cur, new)
        notes.append(f"stop={_field(cur, STOP_BM, 8)}")
        new = (cur & ~DIVIDER_BM) | (DIVIDER_S3 << DIVIDER_BP)
        cur = await self._field_write("DIVIDER", cur, new)
        notes.append(f"divider=0x{_field(cur, DIVIDER_BM, DIVIDER_BP):02x}")
        new = (cur & ~NUMERATOR_BM) | (NUMERATOR_S3 << NUMERATOR_BP)
        cur = await self._field_write("NUMERATOR", cur, new)
        notes.append(f"numerator=0x{_field(cur, NUMERATOR_BM, NUMERATOR_BP):02x}")
        self._stamp("S3")
        self._chk(
            "CHK-AVS-CSR-FIELDS",
            "each single-field write read back as written with every other field held: "
            f"{', '.join(notes)}; AVS_CFG_1=0x{cur:08x}",
        )

        # S4: byte-lane-2-only write.
        pre = await self._rd("BYTE_LANE_PRE", AVS_CFG_1, expected=cur)
        data = 0xA5 << 24 | DIVIDER_LANE2 << 16 | 0x5A << 8 | 0xC3
        assert (data >> 24) & 0xFF != (pre >> 24) & 0xFF
        assert (data >> 16) & 0xFF != (pre >> 16) & 0xFF
        assert (data >> 8) & 0xFF != (pre >> 8) & 0xFF
        assert data & 0xFF != pre & 0xFF
        await self._wr("BYTE_LANE_2", AVS_CFG_1, data, wstrb=LANE2_STROBE)
        post = await self._rd("BYTE_LANE_POST", AVS_CFG_1)
        want = (pre & ~DIVIDER_BM) | (DIVIDER_LANE2 << DIVIDER_BP)
        assert post == want, (
            f"byte-lane-2 write of data 0x{data:08x}: read 0x{post:08x}, expected 0x{want:08x} "
            f"(pre-write 0x{pre:08x})"
        )
        cur = post
        self._stamp("S4")
        self._chk(
            "CHK-AVS-CSR-BYTE-LANE-2",
            f"strobe 0x{LANE2_STROBE:x} data 0x{data:08x}: CLK_DIVIDER_VALUE="
            f"0x{_field(post, DIVIDER_BM, DIVIDER_BP):02x}, bytes 0,1,3 read "
            f"0x{post & 0xFF:02x},0x{(post >> 8) & 0xFF:02x},0x{(post >> 24) & 0xFF:02x} "
            f"= pre-write 0x{pre & 0xFF:02x},0x{(pre >> 8) & 0xFF:02x},"
            f"0x{(pre >> 24) & 0xFF:02x}",
        )

        # S5: single-pulse force bit, graded by the slave resync it requests.
        cfg0_far = saved0 | RESYNC_INTERVAL_BM
        assert cfg0_far != saved0, "AVS_CFG_0.RESYNC_INTERVAL already reads its maximum"
        await self._wr("RESYNC_INTERVAL_MAX", AVS_CFG_0, cfg0_far)
        await self._rd("RESYNC_INTERVAL_MAX_RB", AVS_CFG_0, expected=cfg0_far)
        probes = self.probes
        probes.start()
        await self._probe_wait("FORCE_PRE_IDLE", lambda: probes.current == IDLE)
        base = probes.resyncs
        base_events = len(probes.events)
        window_start = int(get_sim_time("ps"))
        await ClockCycles(cocotb.top.clk_periph_i, FORCE_WINDOW_PERIPH_CYCLES)
        window_ps = int(get_sim_time("ps")) - window_start
        assert probes.fault is None, f"control window: {probes.fault}"
        control = probes.resyncs - base
        assert control == 0 and probes.current == IDLE, (
            f"{control} AVS_SLAVE_RESYNC episodes in {FORCE_WINDOW_PERIPH_CYCLES} clk_periph_i "
            f"cycles without a force write, probe state {probes.current}; expected none with "
            f"RESYNC_INTERVAL at its maximum"
        )
        write_ps = int(get_sim_time("ps"))
        await self._wr("FORCE_1", AVS_CFG_1, cur | FORCE_BM)
        first = await self._rd("FORCE_IMMEDIATE", AVS_CFG_1)
        await self._probe_wait(
            "FORCE_RESYNC_DONE", lambda: probes.resyncs > base and probes.current == IDLE
        )
        second = await self._rd("FORCE_LATER", AVS_CFG_1)
        probes.stop()
        assert probes.fault is None, f"force window: {probes.fault}"
        forced = probes.resyncs - base
        assert forced == 1, f"{forced} AVS_SLAVE_RESYNC episodes after one force write, expected 1"
        entry = next(
            i for i in range(base_events, len(probes.events)) if probes.events[i][1] == RESYNC
        )
        entry_ps = probes.events[entry][0]
        exit_ps = probes.events[entry + 1][0]
        assert write_ps < entry_ps <= write_ps + window_ps, (
            f"AVS_SLAVE_RESYNC entered at {entry_ps} ps, outside the {window_ps} ps window "
            f"that starts with the force write at {write_ps} ps"
        )
        for label, value in (("immediate", first), ("after the resync", second)):
            assert value & FORCE_BM == 0, f"FORCE bit reads 1 on the {label} read: 0x{value:08x}"
            assert value == cur, f"{label} read 0x{value:08x} differs from held word 0x{cur:08x}"
        await self._wr("RESYNC_INTERVAL_BACK", AVS_CFG_0, saved0)
        await self._rd("RESYNC_INTERVAL_BACK_RB", AVS_CFG_0, expected=saved0)
        self._stamp("S5")
        self._chk(
            "CHK-AVS-CSR-FORCE-CONTROL",
            f"AVS_CFG_0=0x{cfg0_far:08x} read back; {control} AVS_SLAVE_RESYNC episodes in "
            f"{FORCE_WINDOW_PERIPH_CYCLES} clk_periph_i cycles ({window_ps} ps) without a force "
            f"write, probe state {IDLE} throughout",
        )
        self._chk(
            "CHK-AVS-CSR-FORCE-PULSE",
            f"after write of bit 9 at {write_ps} ps: {forced} AVS_SLAVE_RESYNC episode, entered "
            f"{entry_ps - write_ps} ps after the write (window {window_ps} ps), held "
            f"{exit_ps - entry_ps} ps (measured), back to {IDLE}; immediate read 0x{first:08x} "
            f"bit9={_field(first, FORCE_BM, 9)}, read after the resync 0x{second:08x} "
            f"bit9={_field(second, FORCE_BM, 9)}",
        )

        # S6: bits that carry no field, written together with a divider change.
        before = await self._rd("UNALLOC_BEFORE", AVS_CFG_1)
        period_before = await self._period_ps("UNALLOC_BEFORE")
        div_before = _field(before, DIVIDER_BM, DIVIDER_BP)
        assert div_before not in (0, DIVIDER_UNALLOCATED), (
            f"held CLK_DIVIDER_VALUE 0x{div_before:02x} cannot show the divider change"
        )
        defined_new = (before & DEFINED_BM & ~DIVIDER_BM) | (DIVIDER_UNALLOCATED << DIVIDER_BP)
        await self._wr("UNALLOC_ONES", AVS_CFG_1, defined_new | UNALLOCATED_BM)
        after = await self._rd("UNALLOC_AFTER", AVS_CFG_1)
        period_after = await self._period_ps("UNALLOC_AFTER")
        assert after & DEFINED_BM == defined_new, (
            f"defined fields read 0x{after & DEFINED_BM:08x} after the write, expected "
            f"0x{defined_new:08x} (CLK_DIVIDER_VALUE 0x{DIVIDER_UNALLOCATED:02x}, other fields "
            f"held from 0x{before & DEFINED_BM:08x})"
        )
        assert period_after * div_before == period_before * DIVIDER_UNALLOCATED, (
            f"AVS clock span over {MEASURE_PERIODS} periods: {period_before} ps at divider "
            f"0x{div_before:02x}, {period_after} ps at divider 0x{DIVIDER_UNALLOCATED:02x}; "
            f"expected the span to scale with the divider"
        )
        await self._wr("UNALLOC_CLEAR", AVS_CFG_1, before & DEFINED_BM)
        cleared = await self._rd("UNALLOC_CLEARED", AVS_CFG_1)
        period_cleared = await self._period_ps("UNALLOC_CLEARED")
        assert cleared & DEFINED_BM == before & DEFINED_BM, (
            f"defined fields 0x{cleared & DEFINED_BM:08x} after clearing, "
            f"expected 0x{before & DEFINED_BM:08x}"
        )
        assert period_cleared == period_before, (
            f"AVS clock span over {MEASURE_PERIODS} periods {period_cleared} ps with the "
            f"divider back at 0x{div_before:02x}, expected {period_before} ps"
        )
        cur = cleared
        self._stamp("S6")
        self._chk(
            "CHK-AVS-CSR-UNALLOCATED",
            f"unallocated mask 0x{UNALLOCATED_BM:08x}: read before 0x{before & UNALLOCATED_BM:08x}"
            f", after writing ones 0x{after & UNALLOCATED_BM:08x}, after writing zeros "
            f"0x{cleared & UNALLOCATED_BM:08x} (not specified, measured); the ones write carried "
            f"CLK_DIVIDER_VALUE 0x{div_before:02x} -> 0x{DIVIDER_UNALLOCATED:02x}: defined fields "
            f"0x{before & DEFINED_BM:08x} -> 0x{after & DEFINED_BM:08x} -> "
            f"0x{cleared & DEFINED_BM:08x}; AVS clock span {MEASURE_PERIODS} periods "
            f"{period_before} ps -> {period_after} ps -> {period_cleared} ps",
        )

        # S7: divider round trip.
        new = (cur & ~DIVIDER_BM) | (DIVIDER_S3 << DIVIDER_BP)
        rt = await self._field_write("RT", cur, new)
        self._stamp("S7")
        self._chk(
            "CHK-CDC-AVS-RT",
            f"read at 0x{AVS_CFG_1:08x} after write: CLK_DIVIDER_VALUE="
            f"0x{_field(rt, DIVIDER_BM, DIVIDER_BP):02x}, other fields "
            f"0x{rt & ~DIVIDER_BM & WORD_MASK:08x} = before 0x{cur & ~DIVIDER_BM & WORD_MASK:08x}",
        )
        cur = rt

        # S8: write then read, then two outstanding writes and two outstanding reads.
        imm = (cur & ~DIVIDER_BM) | (0x06 << DIVIDER_BP)
        got_imm = await self._field_write("IMM", cur, imm)
        new0 = saved0 ^ (MAX_RETRIES_BM & (1 << 16)) ^ (RESYNC_INTERVAL_BM & 1)
        assert new0 != saved0
        pair1 = (imm & ~DIVIDER_BM) | (DIVIDER_S3 << DIVIDER_BP)
        assert pair1 != imm
        writes = [
            self._member("PAIR_CFG_0", SmcSysAxiOp.WRITE, AVS_CFG_0, new0),
            self._member("PAIR_CFG_1", SmcSysAxiOp.WRITE, AVS_CFG_1, pair1),
        ]
        await self._group("PAIR_WR", writes)
        reads = [
            self._member("PAIR_RD_CFG_0", SmcSysAxiOp.READ, AVS_CFG_0),
            self._member("PAIR_RD_CFG_1", SmcSysAxiOp.READ, AVS_CFG_1),
        ]
        await self._group("PAIR_RD", reads)
        read0, read1 = reads[0].rdata, reads[1].rdata
        assert read0 == new0, f"PAIR_RD_CFG_0: read 0x{read0:08x}, expected 0x{new0:08x}"
        assert read1 == pair1, f"PAIR_RD_CFG_1: read 0x{read1:08x}, expected 0x{pair1:08x}"
        cur = read1
        self._stamp("S8")
        self._chk(
            "CHK-CDC-AVS-ORDER",
            f"write then read returned 0x{got_imm:08x} (wrote 0x{imm:08x}); outstanding writes "
            f"AVS_CFG_0=0x{new0:08x}, AVS_CFG_1=0x{pair1:08x} read back in order "
            f"0x{read0:08x}, 0x{read1:08x}",
        )

        # Restore.
        await self._wr("AVS_CFG_0_RESTORE", AVS_CFG_0, saved0)
        await self._rd("AVS_CFG_0_RESTORE_RB", AVS_CFG_0, expected=saved0)
        restored = await self._field_write("AVS_CFG_1_RESTORE", cur, saved1)
        assert restored == saved1
        self.restored_stamp = int(get_sim_time("ps"))

        waits = (
            f"SEP_IN_access={ACCESS_TIMEOUT_NS}ns last_resp={self.last_resp} "
            f"fail=AssertionError(access timeout or non-OKAY) accesses={self.accesses}",
            f"avs_clk_edge={EDGE_TIMEOUT_NS}ns last={self.last_edge_state} "
            f"fail=AssertionError(no edge) edge_waits={self.edge_waits}",
            f"fsm_probe={STATE_WAIT_CYCLES}clk_periph_i_cycles last={self.probe_wait_state} "
            f"fail=AssertionError(state not reached) probe_waits={self.probe_waits}",
            f"force_window={FORCE_WINDOW_PERIPH_CYCLES}clk_periph_i_cycles "
            f"fail=AssertionError(resync episode without a write, or none inside the window "
            f"after it)",
        )
        cocotb.log.info("CHK-TIMEOUT-PATHS: %d bounded waits: %s", len(waits), " ".join(waits))

        times, stamp_text = self._assert_fence()
        assert self.restored_stamp > times[-1]
        terms = " < ".join(FENCE_TERMS)
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; checker lines %s; stamps %s, AVS_CFG_1_RESTORED@%d",
            terms,
            ", ".join(c for c, _ in CHECKER_STEPS),
            stamp_text,
            self.restored_stamp,
        )
