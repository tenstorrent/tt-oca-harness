# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_isolation_ack_exit_test. No signal is forced; every register access goes
over the JTAG2AXI frontdoor and the acknowledges are driven on the wrapper's own input.

Steps S1-S4, checkers CHK-SMU-ISO-ACK-EARLY-EXIT, CHK-SMU-ISO-ACK-TIMEOUT-CAPTURE and
CHK-SMU-ISO-ACK-ALL-LANES.
Spec: hw/sys/smc/doc/clk_rst.adoc (Isolation Sequence and Cool Reset, Timing and Recovery),
hw/sys/smc/regs/blocks/reset_unit/reset_unit.rdl (ISOLATE_REQ_SMCEN_REG, ISOLATE_REQ_VIS,
ISOLATE_REQ_ACK_CAPTURE, ISOLATE_REQ_FLR_COUNTER_VALUE), hw/sys/smu/doc/port_table.adoc
(isolate_req_ack_i, isolate_req_o).

The isolation sequence asserts the cool reset when every subsystem enabled in
``ISOLATE_REQ_SMCEN_REG`` raises ``isolate_req_ack_i``, or when
``ISOLATE_REQ_FLR_COUNTER_VALUE`` expires, whichever is first. The bench answers the way a
subsystem does: it waits for ``isolate_req_o`` to carry the enabled lanes and then raises the
acknowledges of those lanes. ``ISOLATE_REQ_VIS.cool_reset_cause`` and
``ISOLATE_REQ_ACK_CAPTURE`` are read after the reset with the acknowledges low again.

S4 enables all 32 subsystems and raises their acknowledges one lane at a time, 128 reference
clock cycles apart, from a lane the seed draws and on in ascending order: ``isolate_req_ack_i``
bit i "ends the isolation sequence's wait for subsystem i" (``hw/sys/smu/doc/port_table.adoc``),
and the sequence asserts the cool reset when every enabled subsystem has acknowledged
(``hw/sys/smc/doc/clk_rst.adoc``), so the reset falls only after the 32nd lane, within 64 cycles
of it, the cause is the acknowledge and the capture holds all 32 lanes. A wait that ends on a
lane that is not its own would let the reset fall before the last lane.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import reset_unit_u32, smc_addr
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    axi64_pack32,
    axi64_unpack32,
    jtag2axi_single_read,
    jtag2axi_single_write,
    make_smu_jtag_tap,
    require_jtag_tdo_resolved,
)

SMC_REG = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_SMC_REG_BASE_ADDR")
SMCEN_REG = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_SMCEN_REG_BASE_ADDR")
VIS_REG = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_VIS_BASE_ADDR")
ACK_CAPTURE_REG = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_ACK_CAPTURE_BASE_ADDR")
FLR_COUNTER = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_FLR_COUNTER_VALUE_BASE_ADDR")
FLR_RESET_COUNTER = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_FLR_RESET_COUNTER_VALUE_BASE_ADDR")

SMC_BM = reset_unit_u32("RESET_UNIT__ISOLATE_REQ_SMC_REG__ISOLATE_REQ_SMC_REG_bm")
VIS_CAUSE_BM = reset_unit_u32("RESET_UNIT__ISOLATE_REQ_VIS__COOL_RESET_CAUSE_bm")
VIS_CAUSE_BP = reset_unit_u32("RESET_UNIT__ISOLATE_REQ_VIS__COOL_RESET_CAUSE_bp")
CAUSE_NONE, CAUSE_SEQ_ACK, CAUSE_SEQ_TIMEOUT = 0, 2, 3
CAUSE_NAME = {0: "none", 1: "pin", 2: "seq_ack", 3: "seq_timeout"}

#: Enabled subsystems: lanes 0, 2, 16 and 31. The timeout leg leaves lane 16 unanswered.
MASK = 0x8001_0005
MISSING_LANE = 1 << 16
#: Timeout of the acknowledged leg, the reference-clock cycles it waits before acknowledging,
#: and the cycles allowed from the acknowledge to the SMC primary reset.
LONG_N = 20_000
ACK_DELAY_REF_CYCLES = 256
ACK_TO_RESET_BOUND = 64
#: Timeout of the leg that runs to it, and the hold count of both legs.
SHORT_N = 600
HOLD_M = 64
#: reset_unit.rdl: the cool reset asserts N+1 reference-clock cycles after the synchronized
#: trigger edge. This leaf counts from the first clk_ref_i edge on which isolate_req_o carried
#: the enabled lanes and sees the reset on the SMU output, so the timed-out leg must land within
#: this many cycles of N+1, either side: the bench's bound on the synchronizers between the
#: two starting points and to the output, not a specified latency.
TIMEOUT_WINDOW_REF_CYCLES = 32

ISOLATION_PIN_GPIO = 53
ISOLATE_REQ_BOUND_SMU_CYCLES = 64
RESET_RELEASE_BOUND_REF_CYCLES = 8192
CDC_REF_CYCLES = 128
SYNC_CYCLES = 32

CHK_EARLY = "CHK-SMU-ISO-ACK-EARLY-EXIT"
CHK_TIMEOUT = "CHK-SMU-ISO-ACK-TIMEOUT-CAPTURE"
#: S4: every subsystem enabled and acknowledged one lane at a time, this many clk_ref cycles
#: apart, more than the bound from the acknowledge to the reset.
ALL_LANES = 0xFFFF_FFFF
LANES = 32
ACK_STEP_REF_CYCLES = 128
CHK_ALL = "CHK-SMU-ISO-ACK-ALL-LANES"
STEP_ORDER = ["S1", "S2", "S3", "S4", "PASS"]


class smu_isolation_ack_exit_test_seq:
    """One acknowledged isolation sequence and one that times out with a lane missing."""

    EVIDENCE = (CHK_EARLY, CHK_TIMEOUT, CHK_ALL)

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.log = test.logger
        self.steps: list[str] = []
        test.declare_evidence(*self.EVIDENCE)

    def _word(self, name: str) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on this TB top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return int(val)

    async def _rd32(self, addr: int, what: str) -> int:
        status, rdata = await jtag2axi_single_read(
            self.jtag,
            addr,
            size=SMC_DBG_AXSIZE_4B,
            require_complete=True,
        )
        require_jtag_tdo_resolved(f"{what} RD @0x{addr:08x}")
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"{what} read @0x{addr:08x} status={status}")
        return axi64_unpack32(addr, rdata)

    async def _wr32(self, addr: int, data: int, what: str) -> None:
        wstrb, beat = axi64_pack32(addr, data)
        status, _ = await jtag2axi_single_write(
            self.jtag,
            addr,
            beat,
            wstrb=wstrb,
            size=SMC_DBG_AXSIZE_4B,
            require_complete=True,
        )
        require_jtag_tdo_resolved(f"{what} WR @0x{addr:08x}")
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"{what} write @0x{addr:08x} status={status}")

    async def _wr_rb(self, addr: int, data: int, what: str) -> None:
        await self._wr32(addr, data, what)
        got = await self._rd32(addr, what)
        if got != data:
            raise AssertionError(f"{what} reads 0x{got:08x} after a write of 0x{data:08x}")

    async def _open_tap(self) -> None:
        self.jtag = make_smu_jtag_tap(self.dut, self.cfg.jtag_period_ns)
        await self.jtag.reset_tap()
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await self.jtag.step_tms(0)
        idcode = await self.jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        if self._word("tb_smc_jtag2axi_security_disable") & 1:
            raise AssertionError("SMC JTAG2AXI gated; the isolation CSRs cannot be accessed")

    def _drive_isolation_pin(self, level: int) -> None:
        dut = self.dut
        mask = 1 << ISOLATION_PIN_GPIO
        en = int(dut.tb_gpio_drive_en.value) | mask
        val = int(dut.tb_gpio_drive_val.value) & ~mask
        if level:
            val |= mask
        dut.tb_gpio_drive_val.value = val
        dut.tb_gpio_drive_en.value = en

    async def _record(self) -> tuple[int, int]:
        vis = await self._rd32(VIS_REG, "ISOLATE_REQ_VIS")
        capture = await self._rd32(ACK_CAPTURE_REG, "ISOLATE_REQ_ACK_CAPTURE")
        return (vis & VIS_CAUSE_BM) >> VIS_CAUSE_BP, capture

    async def _sequence(
        self,
        label: str,
        n: int,
        answer: int,
        ack_delay: int,
        mask: int = MASK,
        order: list[int] | None = None,
    ) -> dict:
        """Program, trigger, answer ``isolate_req_o`` with ``answer`` and return the measures.

        The reference-clock cycles are counted from the first ``clk_ref_i`` edge on which
        ``isolate_req_o`` carried the enabled lanes, to the acknowledge and to the fall of the
        SMC primary reset. ``ack_at`` is None when the reset fell before the acknowledge. With
        ``order`` the lanes are acknowledged one at a time in that order, ``ACK_STEP_REF_CYCLES``
        apart; ``ack_at`` is then the last lane's acknowledge and ``acked`` the lanes raised.
        """
        dut = self.dut
        await self._wr_rb(SMCEN_REG, mask, "ISOLATE_REQ_SMCEN_REG")
        await self._wr_rb(FLR_COUNTER, n, "ISOLATE_REQ_FLR_COUNTER_VALUE")
        await self._wr_rb(FLR_RESET_COUNTER, HOLD_M, "ISOLATE_REQ_FLR_RESET_COUNTER_VALUE")
        await ClockCycles(dut.clk_ref_i, CDC_REF_CYCLES)
        if self._word("tb_isolate_req") != 0 or (self._word("obs_smc_rst_n_o") & 1) != 1:
            raise AssertionError(f"{label}: isolate_req_o or the primary reset is not idle")
        dut.tb_isolate_sequence_trigger.value = 1
        for _ in range(ISOLATE_REQ_BOUND_SMU_CYCLES):
            await RisingEdge(dut.clk_smu_i)
            if self._word("tb_isolate_req") == mask:
                break
        else:
            raise AssertionError(
                f"TIMEOUT {label}: isolate_req_o=0x{self._word('tb_isolate_req'):08x}, want "
                f"0x{mask:08x} within {ISOLATE_REQ_BOUND_SMU_CYCLES} clk_smu of the trigger"
            )
        ref = 0
        ack_at = fall_at = None
        acked = 0
        pending = list(order or [])
        for _ in range(n + CDC_REF_CYCLES + ACK_TO_RESET_BOUND):
            await RisingEdge(dut.clk_ref_i)
            ref += 1
            if (self._word("obs_smc_rst_n_o") & 1) == 0:
                fall_at = ref
                break
            if order is not None:
                due = ack_delay + (len(order) - len(pending)) * ACK_STEP_REF_CYCLES
                if pending and ref >= due:
                    acked |= 1 << pending.pop(0)
                    dut.tb_isolate_req_ack.value = self._word("tb_isolate_req") & acked
                    if not pending:
                        ack_at = ref
            elif ack_at is None and ref >= ack_delay:
                dut.tb_isolate_req_ack.value = self._word("tb_isolate_req") & answer
                ack_at = ref
        if fall_at is None:
            raise AssertionError(f"TIMEOUT {label}: no SMC primary reset in {ref} clk_ref cycles")
        dut.tb_isolate_req_ack.value = 0
        for _ in range(RESET_RELEASE_BOUND_REF_CYCLES):
            await RisingEdge(dut.clk_ref_i)
            if (self._word("obs_smc_rst_n_o") & 1) == 1:
                break
        else:
            raise AssertionError(f"TIMEOUT {label}: the SMC primary reset did not release")
        dut.tb_isolate_sequence_trigger.value = 0
        await ClockCycles(dut.clk_smu_i, SYNC_CYCLES)
        await self._open_tap()
        cause, capture = await self._record()
        await self._wr32(SMC_REG, SMC_BM, "ISOLATE_REQ_SMC_REG clear")
        latch = await self._rd32(SMC_REG, "ISOLATE_REQ_SMC_REG")
        if latch & SMC_BM:
            raise AssertionError(f"{label}: ISOLATE_REQ_SMC_REG=0x{latch:x} after the clear")
        return {
            "ack_at": ack_at,
            "fall_at": fall_at,
            "cause": cause,
            "capture": capture,
            "acked": acked,
        }

    async def run(self) -> None:
        dut = self.dut
        if getattr(dut, "tb_isolate_req_ack", None) is None:
            raise AssertionError("tb_isolate_req_ack unobservable on this TB top")
        await self.cfg.reset_done.wait()
        await self._open_tap()
        self._drive_isolation_pin(0)
        dut.tb_isolate_req_ack.value = 0
        dut.tb_isolate_sequence_trigger.value = 0
        await ClockCycles(dut.clk_smu_i, SYNC_CYCLES)
        cause, capture = await self._record()
        if cause != CAUSE_NONE or capture != 0:
            raise AssertionError(
                f"before any sequence cool_reset_cause={CAUSE_NAME[cause]} "
                f"ISOLATE_REQ_ACK_CAPTURE=0x{capture:08x}"
            )
        self.steps.append("S1")

        # S2: every enabled lane answers; the reset comes with the acknowledge, not the timeout.
        early = await self._sequence("S2", LONG_N, MASK, ACK_DELAY_REF_CYCLES)
        if early["ack_at"] is None:
            raise AssertionError(
                f"{CHK_EARLY} FAIL: SMCEN=0x{MASK:08x} N={LONG_N} M={HOLD_M}; the SMC primary "
                f"reset fell at cycle {early['fall_at']}, before the acknowledge due at cycle "
                f"{ACK_DELAY_REF_CYCLES} was driven; cool_reset_cause="
                f"{CAUSE_NAME[early['cause']]} ISOLATE_REQ_ACK_CAPTURE=0x{early['capture']:08x}"
            )
        after_ack = early["fall_at"] - early["ack_at"]
        if not (
            0 < after_ack <= ACK_TO_RESET_BOUND
            and early["fall_at"] < LONG_N
            and early["cause"] == CAUSE_SEQ_ACK
            and early["capture"] == MASK
        ):
            raise AssertionError(
                f"{CHK_EARLY} FAIL: SMCEN=0x{MASK:08x} N={LONG_N} M={HOLD_M}; every enabled lane "
                f"of isolate_req_o acknowledged {early['ack_at']} clk_ref cycles after "
                f"isolate_req_o carried them; the SMC primary reset fell at cycle "
                f"{early['fall_at']} "
                f"({after_ack} after the acknowledge, want 1..{ACK_TO_RESET_BOUND} and before "
                f"{LONG_N}); cool_reset_cause={CAUSE_NAME[early['cause']]} "
                f"ISOLATE_REQ_ACK_CAPTURE=0x{early['capture']:08x}, want seq_ack and "
                f"0x{MASK:08x}"
            )
        self.log.info(
            "%s: SMCEN=0x%08x N=%d M=%d; isolate_req_o carried the enabled lanes and the bench "
            "acknowledged them %d clk_ref cycles later; the SMC primary reset fell at cycle "
            "%d of that count, %d after the acknowledge; cool_reset_cause=%s "
            "ISOLATE_REQ_ACK_CAPTURE=0x%08x",
            CHK_EARLY,
            MASK,
            LONG_N,
            HOLD_M,
            early["ack_at"],
            early["fall_at"],
            after_ack,
            CAUSE_NAME[early["cause"]],
            early["capture"],
        )
        self.log.info("EVIDENCE: %s", CHK_EARLY)
        self.steps.append("S2")

        # S3: lane 16 never answers; the reset waits for the timeout and the capture names it.
        partial = MASK & ~MISSING_LANE
        late = await self._sequence("S3", SHORT_N, partial, 1)
        missing = MASK & ~late["capture"] & 0xFFFF_FFFF
        lo = SHORT_N + 1 - TIMEOUT_WINDOW_REF_CYCLES
        hi = SHORT_N + 1 + TIMEOUT_WINDOW_REF_CYCLES
        if not (
            late["ack_at"] is not None
            and lo <= late["fall_at"] <= hi
            and late["cause"] == CAUSE_SEQ_TIMEOUT
            and late["capture"] == partial
            and missing == MISSING_LANE
        ):
            raise AssertionError(
                f"{CHK_TIMEOUT} FAIL: SMCEN=0x{MASK:08x} N={SHORT_N} M={HOLD_M}; lanes "
                f"0x{partial:08x} acknowledged at cycle {late['ack_at']}; the SMC primary reset "
                f"fell at cycle {late['fall_at']} (want {lo}..{hi}, N+1 within "
                f"{TIMEOUT_WINDOW_REF_CYCLES}); "
                f"cool_reset_cause={CAUSE_NAME[late['cause']]} "
                f"ISOLATE_REQ_ACK_CAPTURE=0x{late['capture']:08x}, want seq_timeout, "
                f"0x{partial:08x} and SMCEN & ~capture=0x{MISSING_LANE:08x}"
            )
        self.log.info(
            "%s: SMCEN=0x%08x N=%d M=%d; lanes 0x%08x acknowledged at clk_ref cycle %d and lane "
            "16 never; the SMC primary reset fell at cycle %d, inside %d..%d around N+1; "
            "cool_reset_cause=%s ISOLATE_REQ_ACK_CAPTURE=0x%08x, SMCEN & ~capture=0x%08x",
            CHK_TIMEOUT,
            MASK,
            SHORT_N,
            HOLD_M,
            partial,
            late["ack_at"],
            late["fall_at"],
            lo,
            hi,
            CAUSE_NAME[late["cause"]],
            late["capture"],
            missing,
        )
        self.log.info("EVIDENCE: %s", CHK_TIMEOUT)
        self.steps.append("S3")

        # S4: all 32 subsystems enabled and acknowledged one lane at a time from a drawn lane;
        # the reset comes only with the last lane's acknowledge.
        first = self.test.random_seed() % LANES
        order = [(first + k) % LANES for k in range(LANES)]
        self.log.info(
            "SEED: S4 acknowledges lanes %d..31 then 0..%d, last lane %d",
            first,
            (first - 1) % LANES,
            order[-1],
        )
        every = await self._sequence(
            "S4", LONG_N, ALL_LANES, ACK_DELAY_REF_CYCLES, ALL_LANES, order
        )
        after_all = None if every["ack_at"] is None else every["fall_at"] - every["ack_at"]
        if not (
            after_all is not None
            and 0 < after_all <= ACK_TO_RESET_BOUND
            and every["fall_at"] < LONG_N
            and every["cause"] == CAUSE_SEQ_ACK
            and every["capture"] == ALL_LANES
        ):
            raise AssertionError(
                f"{CHK_ALL} FAIL: SMCEN=0x{ALL_LANES:08x} N={LONG_N} M={HOLD_M}; lanes "
                f"acknowledged in turn from lane {first}, 0x{every['acked']:08x} raised when the "
                f"reset fell; last lane {order[-1]} acknowledged at clk_ref cycle "
                f"{every['ack_at']}; the SMC primary reset fell at "
                f"cycle {every['fall_at']} ({after_all} after the acknowledge, want "
                f"1..{ACK_TO_RESET_BOUND} and before {LONG_N}); "
                f"cool_reset_cause={CAUSE_NAME[every['cause']]} "
                f"ISOLATE_REQ_ACK_CAPTURE=0x{every['capture']:08x}, want seq_ack and "
                f"0x{ALL_LANES:08x}"
            )
        self.log.info(
            "%s: SMCEN=0x%08x N=%d M=%d; lanes acknowledged in turn from lane %d, %d clk_ref "
            "cycles apart; the last, lane %d, %d clk_ref cycles after isolate_req_o carried them; "
            "the SMC primary reset fell at cycle %d, %d after the last acknowledge; "
            "cool_reset_cause=%s ISOLATE_REQ_ACK_CAPTURE=0x%08x",
            CHK_ALL,
            ALL_LANES,
            LONG_N,
            HOLD_M,
            first,
            ACK_STEP_REF_CYCLES,
            order[-1],
            every["ack_at"],
            every["fall_at"],
            after_all,
            CAUSE_NAME[every["cause"]],
            every["capture"],
        )
        self.log.info("EVIDENCE: %s", CHK_ALL)
        self.steps.append("S4")

        await self._wr_rb(SMCEN_REG, 0, "ISOLATE_REQ_SMCEN_REG")
        await self._wr_rb(FLR_RESET_COUNTER, 0, "ISOLATE_REQ_FLR_RESET_COUNTER_VALUE")
        await self._wr_rb(FLR_COUNTER, 0, "ISOLATE_REQ_FLR_COUNTER_VALUE")
        self.steps.append("PASS")
        if self.steps != STEP_ORDER:
            raise AssertionError(f"step order {self.steps} != {STEP_ORDER}")
