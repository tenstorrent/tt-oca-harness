# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_smc_wdt_boundary_timeout_test. No force.

smu_smc_wdt_timeout_irq_test proves the CORE0 watchdog's pending bit; it
programs WDOGENALWAYS and WDOGZEROCMP but not WDOGRSTEN, the bit that "enables
a sticky reset signal to outputted to top level" (``wdt.rdl``), so its
watchdog does not drive the SMU boundary.

This leaf sets WDOGRSTEN as well and follows the timeout out to the two
wrapper outputs:

S1  With the watchdog disarmed, both ``smc_ras_o.wdt_first_timeout`` and
    ``smc_ras_o.wdt_second_timeout`` read low and ``WDOGIP0`` is clear -- a
    starting point the checks below can move away from.

S2  The compare ``CMP.wdogcmp0`` is drawn from the seed over the whole 16-bit
    field (1 to 0xFFFF; ``wdt.rdl``), written after the KEY unlock and read
    back masked to the field. Two legs check the counter through its registers
    only:

    * with ``CTRL`` 0, so with both count enables clear, ``COUNT`` holds its value (``wdt.rdl``,
      ``wdogenalways``), and hardware sets ``wdogip0`` "on every cycle the
      scaled count is at or above ``CMP``" (``hw/sys/smc/doc/watchdog.adoc``,
      "Operation"). A ``COUNT`` of ``cmp - 1`` has to leave the bit clear and
      a ``COUNT`` of ``cmp`` has to set it, which tells the programmed compare
      from its neighbours without a latency;
    * with the enables of the timeout leg below, WDOGRSTEN included, ``COUNT``
      "increments on every clock cycle" (``watchdog.adoc``). ``CMP`` is at its
      field maximum and ``wdogscale`` at 2 for this leg only. The scale "only
      shifts the value compared with ``CMP``" (``watchdog.adoc``), so ``COUNT``
      still advances every clock and the timeout moves to 262,140 cycles, well
      after the leg stops the counter. On every ``clk_smu`` from the enabling
      write until the stopping write completes, the first timeout has to stay
      low and the warm reset released. Each of two reads takes the count between its AR
      and its R handshake, so the difference has to lie between the shortest
      and the longest time those four handshakes allow.

    ``smc_ras_o.wdt_first_timeout`` is the CPU cluster watchdog's first timeout
    (``hw/sys/smc/doc/port_table.adoc``), so arming CORE0 with WDOGRSTEN has
    to raise it, and ``WDOGIP0`` has to read set afterwards, while the first
    timeout is held. The count
    starts after the arming write updates ``CTRL``, and ``watchdog.adoc``
    calls the time from the write's bus handshake to that update
    implementation-defined. The pin is polled every ``clk_smu``: it must not
    rise earlier than ``cmp`` cycles after the AW handshake of the arming
    write on the DTP's SMC debug port (the bench counter
    ``dtp_smc_dbg_aw_count_o``), and it must rise within the bench bound
    ``FIRST_TIMEOUT_BOUND_NS``. The measured latency is logged.

S3  ``CPU_CTRL.WDT_TIMEOUT`` is the "Number of cycles after a core's 1st stage
    watchdog timeout at which the 2nd stage watchdog timeout occurs"
    (``cpu_ctrl.rdl``), "in SMC clock cycles"
    (``doc/programmer/src/smc-programming.adoc``); ``clk_smc_i`` is SMU
    ``clk_smu_i`` (``doc/integrator/src/smu-composition.adoc``). The
    ``smc_cpu_ctrl_wrap`` page of the TRM RTL Modules Reference, which is
    generated from the port comments of the RTL, gives the count at that
    module's ports: while ``wdt_timeout_cluster_i`` is high the counter "counts
    down, and while low it reloads from WDT_TIMEOUT", and
    ``wdt_second_timeout_o`` is "Registered", "high while any core's
    first-stage timeout is high and its counter is zero". The counter is zero
    ``WDT_TIMEOUT`` cycles after the first timeout rises and the register adds
    one, so the two ports have to rise exactly ``WDT_TIMEOUT + 1`` cycles
    apart. ``cpu_ctrl.rdl`` alone could be read as ``WDT_TIMEOUT`` cycles at
    the output; this leaf reads its number as the count and takes the register
    from the port comment. No document states the delay from the port to
    ``smc_ras_o.wdt_second_timeout``, so the pin must not rise earlier than
    that and must rise within the bench bound ``SECOND_TIMEOUT_BOUND_NS``. The
    first timeout does not reach the reset logic and the second one asserts the
    watchdog reset, which asserts the warm reset (``hw/sys/smc/doc/clk_rst.adoc``,
    "Reset Architecture" and the ``rst_wdt_n`` and ``rst_warm_n`` equations), so
    ``rst_wdt_smc_clk_no`` and the SMC warm reset have to stay high until that
    count has passed and then drop. The cycles of all three are logged.

S4  The warm reset covers the per-core watchdog timers (``clk_rst.adoc``,
    "Warm Reset") and the request latched through ``wdogrsten`` stays latched
    until then (``watchdog.adoc``), so the first timeout has to hold until the
    warm reset drops and fall after it. The second timeout is cleared by the
    reset it causes and the watchdog reset releases after it
    (``clk_rst.adoc``), so the second timeout has to return low with both
    resets released.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import Event, RisingEdge
from cocotb.utils import get_sim_time
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import _CPU_CTRL_H, c_header_u32, cpu_ctrl_bm, smc_addr, wdt_bm
from seq_lib.smu_compose_helpers import hier, sample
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
    wdt_unlock,
)
from seq_lib.smu_tb_pins import smu_scope, tb_pin

WDT_CTRL = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_CTRL_BASE_ADDR")
WDT_CMP = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_CMP_BASE_ADDR")
WDT_COUNT = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_COUNT_BASE_ADDR")
WDT_FEED = smc_addr("SMC_TOP_SMC_CLUSTER_WDT_WRAP_CORE0_WDT_FEED_BASE_ADDR")
CPU_CTRL_WDT_TIMEOUT = smc_addr("SMC_TOP_SMC_CPU_CTRL_WDT_TIMEOUT_BASE_ADDR")

WDT_IP0_BM = wdt_bm("WDT__CTRL__WDOGIP0_bm")
WDT_ALWAYS_BM = wdt_bm("WDT__CTRL__WDOGENALWAYS_bm")
WDT_ZEROCMP_BM = wdt_bm("WDT__CTRL__WDOGZEROCMP_bm")
WDT_RSTEN_BM = wdt_bm("WDT__CTRL__WDOGRSTEN_bm")
WDT_CMP_BM = wdt_bm("WDT__CMP__WDOGCMP0_bm")
WDT_COUNT_BM = wdt_bm("WDT__COUNT__WDOGCOUNT_bm")
WDT_ARM = WDT_ALWAYS_BM | WDT_ZEROCMP_BM | WDT_RSTEN_BM
# CTRL.wdogscale of the count-rate leg. The leg stops the counter after about 90,000
# clk_smu at the slowest JTAG period the seed draws, which is past the largest compare
# at scale 0.
WDT_RATE_SCALE = 2
WDT_SCALE_BM = wdt_bm("WDT__CTRL__WDOGSCALE_bm")
WDT_RATE_CTRL = WDT_ARM | (WDT_RATE_SCALE * (WDT_SCALE_BM & -WDT_SCALE_BM))
# wdt.rdl, FEED: "Writing 0xD09F00D will reset the counter value back to 0".
WDT_FEED_MAGIC = 0xD09F00D
WDT_TIMEOUT_BM = cpu_ctrl_bm("CPU_CTRL__WDT_TIMEOUT__DATA_bm")

# Second-stage count at a 5 ns sys clock, the register's reset value; scaled to
# the period in use so the window between the two timeouts keeps its length
# and the JTAG read of the pending bit lands inside it.
WDT_TIMEOUT_5NS_CYCLES = 16384
WDT_TIMEOUT_RESET = c_header_u32(_CPU_CTRL_H, "CPU_CTRL__WDT_TIMEOUT__DATA_reset")
# Bench bound on the first timeout, in time; the poll converts it to clk_smu
# cycles. It covers the JTAG round trip of the arming write and the largest
# compare, 65,535 cycles, and is not a latency the design has to meet.
FIRST_TIMEOUT_BOUND_NS = 650_000
AW_COUNT_PIN = "dtp_smc_dbg_aw_count_o"
AR_COUNT_PIN = "dtp_smc_dbg_ar_count_o"
R_COUNT_PIN = "dtp_smc_dbg_r_count_o"
# Bench bound on one read's AR and R handshakes, in time.
READ_BOUND_NS = 650_000
# Bench bound on the second timeout, in time; the wait converts it to clk_smu cycles.
SECOND_TIMEOUT_BOUND_NS = 330_000
WARM_RESET_PATH = "u_smc.rst_warm_smc_clk_n"
WDT_RESET_PATH = "u_smc.rst_wdt_smc_clk_no"
CPU_PATH = "u_smc.u_smc_cpu_wrapper.u_smc_cpu"
# The nets on the wdt_timeout_cluster_i and wdt_second_timeout_o ports of smc_cpu_ctrl_wrap.
FIRST_PORT_PATH = "u_smc.u_smc_cpu_wrapper.wdt_timeout_cluster"
SECOND_PORT_PATH = "u_smc.u_smc_cpu_wrapper.wdt_second_timeout_o"
CORE0_BM = 1


class smu_smc_wdt_boundary_timeout_seq:
    """The CORE0 watchdog followed out to the two SMU watchdog outputs."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.log = test.logger
        self.sb = test.env.scoreboard
        self.seed = test.random_seed()
        self.rng = random.Random(self.seed)
        # The whole field; a compare of 0 raises the timeout on the arming
        # write, a leg the checkers do not have.
        self.cmp = self.rng.randint(1, WDT_CMP_BM)
        # Cycle numbers _watch records, None until seen.
        self.armed_at: int | None = None
        self.first_rose: int | None = None
        self.second_rose: int | None = None
        self.port_first_rose: int | None = None
        self.port_second_rose: int | None = None
        self.wdt_fell: int | None = None
        self.warm_fell: int | None = None
        self.first_fell: int | None = None

    def _bit(self, name: str) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on this TB top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return int(val) & 1

    async def _rd32(self, addr: int, what: str) -> int:
        status, rdata = await jtag2axi_single_read(
            self.jtag, addr, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        require_jtag_tdo_resolved(f"{what} RD @0x{addr:08x}")
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"{what} read @0x{addr:08x} status={status}")
        return axi64_unpack32(addr, rdata)

    async def _wr32(self, addr: int, data: int, what: str) -> None:
        wstrb, beat = axi64_pack32(addr, data)
        status, _ = await jtag2axi_single_write(
            self.jtag, addr, beat, wstrb=wstrb, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        require_jtag_tdo_resolved(f"{what} WR @0x{addr:08x}")
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"{what} write @0x{addr:08x} status={status}")

    def _cpu_state(self) -> str:
        """The cluster gating terms the watchdog outputs pass through."""
        smu = smu_scope(self.dut)
        out = []
        for leaf in (
            "cluster_boundary_isolate",
            "cluster_boundary_ready",
            "init_mem_complete",
            "wdt_reset_raw",
            "wdt_reset_o",
        ):
            try:
                out.append(f"{leaf}={sample(hier(smu, f'{CPU_PATH}.{leaf}'), leaf)}")
            except Exception as exc:  # noqa: BLE001 - diagnostic only
                out.append(f"{leaf}=<{exc}>")
        return " ".join(out)

    async def _wr_wdt(self, addr: int, data: int, what: str) -> None:
        """One watchdog write behind its KEY unlock."""
        status = await wdt_unlock(self.jtag)
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"WDT unlock status={status}")
        await self._wr32(addr, data, what)

    async def _wr_cmp(self, value: int, drawn: str) -> None:
        """Write CMP and read it back."""
        await self._wr_wdt(WDT_CMP, value, "CORE0 WDT CMP")
        cmp_rb = await self._rd32(WDT_CMP, "CORE0 WDT CMP")
        self.sb.expect_eq(
            f"the compare value 0x{value:04x} holds {drawn}",
            cmp_rb & WDT_CMP_BM,
            value,
            evidence="CHK-SMU-WDT-FIRST",
        )

    async def _stop_and_clear(self, drawn: str) -> None:
        """Stop the counter, feed it and clear WDOGIP0; the next leg starts from reset values."""
        await self._wr_wdt(WDT_CTRL, 0, "CORE0 WDT CTRL")
        await self._wr_wdt(WDT_FEED, WDT_FEED_MAGIC, "CORE0 WDT FEED")
        await self._wr_wdt(WDT_CTRL, 0, "CORE0 WDT CTRL")
        ctrl = await self._rd32(WDT_CTRL, "CORE0 WDT CTRL")
        count = await self._rd32(WDT_COUNT, "CORE0 WDT COUNT")
        self.sb.expect_eq(
            f"a feed with the counter stopped leaves COUNT 0, and WDOGIP0 clears {drawn}",
            (count & WDT_COUNT_BM, ctrl & WDT_IP0_BM),
            (0, 0),
            evidence="CHK-SMU-WDT-COUNT",
        )

    async def _threshold_leg(self, drawn: str) -> None:
        """WDOGIP0 against a held COUNT one below the compare and at the compare."""
        for count, pending in ((self.cmp - 1, 0), (self.cmp, WDT_IP0_BM)):
            await self._wr_wdt(WDT_COUNT, count, "CORE0 WDT COUNT")
            held = await self._rd32(WDT_COUNT, "CORE0 WDT COUNT")
            ctrl = await self._rd32(WDT_CTRL, "CORE0 WDT CTRL")
            self.sb.expect_eq(
                f"with the counter stopped COUNT holds 0x{count:04x} and WDOGIP0 reads "
                f"{int(pending != 0)} {drawn}",
                (held & WDT_COUNT_BM, ctrl & WDT_IP0_BM),
                (count, pending),
                evidence="CHK-SMU-WDT-COUNT",
            )

    async def _time_read(self, bound: int) -> tuple[int, int]:
        """Times in ps at which the next AR and R handshakes on the DTP's SMC debug port show."""
        pins = [(name, tb_pin(self.dut, name)) for name in (AR_COUNT_PIN, R_COUNT_PIN)]
        before = [sample(pin, name) for name, pin in pins]
        seen: list[int | None] = [None, None]
        for _ in range(bound):
            await RisingEdge(self.dut.clk_smu_i)
            for i, (name, pin) in enumerate(pins):
                if seen[i] is None and sample(pin, name) != before[i]:
                    seen[i] = int(get_sim_time("ps"))
            if seen[0] is not None and seen[1] is not None:
                return seen[0], seen[1]
        raise AssertionError(f"TIMEOUT COUNT read: AR and R times {seen} within {bound} clk_smu")

    async def _watch_quiet(self) -> tuple[int, int | None, int | None]:
        """Sample the first timeout and the warm reset on every clk_smu until rate_stopped.

        Returns the samples taken and the first one with the timeout high and with the reset low.
        """
        warm = hier(smu_scope(self.dut), WARM_RESET_PATH)
        cycle = 0
        first_high: int | None = None
        warm_low: int | None = None
        while not self.rate_stopped.is_set():
            await RisingEdge(self.dut.clk_smu_i)
            cycle += 1
            if first_high is None and self._bit("tb_smc_wdt_first_timeout"):
                first_high = cycle
            if warm_low is None and sample(warm, WARM_RESET_PATH) == 0:
                warm_low = cycle
        return cycle, first_high, warm_low

    async def _rate_leg(self, drawn: str) -> None:
        """Two COUNT reads of the armed counter against the time between their handshakes.

        CMP at its field maximum and WDT_RATE_SCALE keep the timeout out of the leg;
        _watch_quiet requires that from the enabling write to the stopping one.
        """
        bound = int(READ_BOUND_NS / self.cfg.smu_clk_period_ns)
        await self._wr_cmp(WDT_CMP_BM, drawn)
        self.rate_stopped = Event()
        quiet = cocotb.start_soon(self._watch_quiet())
        await self._wr_wdt(WDT_CTRL, WDT_RATE_CTRL, "CORE0 WDT CTRL")
        reads = []
        for _ in range(2):
            timer = cocotb.start_soon(self._time_read(bound))
            count = await self._rd32(WDT_COUNT, "CORE0 WDT COUNT")
            reads.append((count & WDT_COUNT_BM, *await timer))
        (count_a, ar_a, r_a), (count_b, ar_b, r_b) = reads
        period_ps = self.cfg.smu_clk_period_ns * 1000
        low = round((ar_b - r_a) / period_ps)
        high = round((r_b - ar_a) / period_ps)
        self.sb.expect_eq(
            f"COUNT advances once per clk_smu: {count_a} to {count_b} is {count_b - count_a}, "
            f"with {low} to {high} clk_smu between the two reads {drawn}",
            0 < low <= count_b - count_a <= high,
            True,
            evidence="CHK-SMU-WDT-COUNT",
        )
        await self._wr_wdt(WDT_CTRL, 0, "CORE0 WDT CTRL")
        self.rate_stopped.set()
        cycles, first_high, warm_low = await quiet
        self.sb.expect_eq(
            f"the first timeout stays low and the SMC warm reset released on each of {cycles} "
            f"clk_smu samples of the count-rate leg {drawn}",
            (cycles > 0, first_high, warm_low),
            (True, None, None),
            evidence="CHK-SMU-WDT-COUNT",
        )
        held = await self._rd32(WDT_COUNT, "CORE0 WDT COUNT")
        self.log.info(
            "OBSERVATION the count-rate leg stopped the counter at COUNT %d of %d, jtag_tck %s ns",
            held & WDT_COUNT_BM,
            WDT_CMP_BM << WDT_RATE_SCALE,
            self.cfg.jtag_period_ns,
        )
        await self._stop_and_clear(drawn)
        await self._wr_cmp(self.cmp, drawn)

    async def _watch(self, first_bound: int, second_bound: int, warm, wdt_reset) -> None:
        """Poll every clk_smu from before the arming write and record the first cycle of its AW
        handshake, of each timeout's rise at the pin and at the smc_cpu_ctrl_wrap port, of each
        reset's fall and of the first timeout's fall."""
        first_port = hier(smu_scope(self.dut), FIRST_PORT_PATH)
        second_port = hier(smu_scope(self.dut), SECOND_PORT_PATH)
        aw_count = tb_pin(self.dut, AW_COUNT_PIN)
        aw_before = sample(aw_count, AW_COUNT_PIN)
        cycle = 0
        end = first_bound
        while cycle < end:
            await RisingEdge(self.dut.clk_smu_i)
            cycle += 1
            first = self._bit("tb_smc_wdt_first_timeout")
            if self.armed_at is None and sample(aw_count, AW_COUNT_PIN) != aw_before:
                self.armed_at = cycle
            if self.port_first_rose is None:
                if sample(first_port, FIRST_PORT_PATH) & CORE0_BM:
                    self.port_first_rose = cycle
            if self.port_second_rose is None and sample(second_port, SECOND_PORT_PATH):
                self.port_second_rose = cycle
            if self.first_rose is None:
                if first:
                    self.first_rose = cycle
                    end = cycle + second_bound
                    self.first_done.set()
            elif self.first_fell is None and not first:
                self.first_fell = cycle
            if self.second_rose is None and self._bit("tb_smc_wdt_second_timeout"):
                self.second_rose = cycle
            if self.wdt_fell is None and sample(wdt_reset, WDT_RESET_PATH) == 0:
                self.wdt_fell = cycle
            if self.warm_fell is None and sample(warm, WARM_RESET_PATH) == 0:
                self.warm_fell = cycle
            if None not in (self.first_fell, self.second_rose, self.wdt_fell, self.warm_fell):
                break
        self.first_done.set()

    async def run(self) -> None:
        dut = self.dut
        drawn = f"drawn wdogcmp0=0x{self.cmp:04x}"
        self.log.info("SEED: RANDOM_SEED=%d %s", self.seed, drawn)
        await self.cfg.reset_done.wait()
        self.jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await self.jtag.reset_tap()
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await self.jtag.step_tms(0)
        idcode = await self.jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        if self._bit("tb_smc_jtag2axi_security_disable"):
            raise AssertionError("SMC JTAG2AXI still gated; no CSR leg can run")

        # S1: disarmed starting point.
        ctrl = await self._rd32(WDT_CTRL, "CORE0 WDT CTRL")
        self.sb.expect_eq(
            "the CORE0 watchdog is not pending before it is armed",
            ctrl & WDT_IP0_BM,
            0,
            evidence="CHK-SMU-WDT-FIRST",
        )
        self.sb.expect_eq(
            "smc_ras_o.wdt_first_timeout low before the watchdog is armed",
            self._bit("tb_smc_wdt_first_timeout"),
            0,
            evidence="CHK-SMU-WDT-FIRST",
        )
        self.sb.expect_eq(
            "smc_ras_o.wdt_second_timeout low before the watchdog is armed",
            self._bit("tb_smc_wdt_second_timeout"),
            0,
            evidence="CHK-SMU-WDT-SECOND",
        )

        # The second stage counts down from CPU_CTRL.WDT_TIMEOUT once the
        # cluster timeout stops reloading it. Its reset value is checked, then
        # the count this leaf waits out is written scaled to the sys period.
        timeout_rb = await self._rd32(CPU_CTRL_WDT_TIMEOUT, "CPU_CTRL WDT_TIMEOUT")
        self.sb.expect_eq(
            "the second-stage counter is at its reset count",
            timeout_rb & WDT_TIMEOUT_BM,
            WDT_TIMEOUT_RESET,
            evidence="CHK-SMU-WDT-SECOND",
        )
        second_stage = int(WDT_TIMEOUT_5NS_CYCLES * 5 / self.cfg.smu_clk_period_ns)
        await self._wr32(CPU_CTRL_WDT_TIMEOUT, second_stage, "CPU_CTRL WDT_TIMEOUT")

        # S2: the compare and the counter through the registers.
        await self._wr_cmp(self.cmp, drawn)
        await self._threshold_leg(drawn)
        await self._stop_and_clear(drawn)
        await self._rate_leg(drawn)

        # Arm CORE0 with the reset enable the pending-bit leaf omits.
        status = await wdt_unlock(self.jtag)
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"WDT unlock status={status}")
        warm = hier(smu_scope(dut), WARM_RESET_PATH)
        wdt_reset = hier(smu_scope(dut), WDT_RESET_PATH)
        first_bound = int(FIRST_TIMEOUT_BOUND_NS / self.cfg.smu_clk_period_ns)
        second_bound = int(SECOND_TIMEOUT_BOUND_NS / self.cfg.smu_clk_period_ns)
        self.first_done = Event()
        watch = cocotb.start_soon(self._watch(first_bound, second_bound, warm, wdt_reset))
        await self._wr32(WDT_CTRL, WDT_ARM, "CORE0 WDT CTRL")
        armed = await self._rd32(WDT_CTRL, "CORE0 WDT CTRL")
        self.log.info(
            "CORE0 WDT CTRL after arming = 0x%08x (rsten=%d always=%d zerocmp=%d)",
            armed,
            bool(armed & WDT_RSTEN_BM),
            bool(armed & WDT_ALWAYS_BM),
            bool(armed & WDT_ZEROCMP_BM),
        )
        self.sb.expect_eq(
            "CORE0 WDT CTRL holds the arming word, WDOGRSTEN included, with wdogscale 0",
            armed & (WDT_ARM | WDT_SCALE_BM),
            WDT_ARM,
            evidence="CHK-SMU-WDT-FIRST",
        )
        await self.first_done.wait()
        if self.armed_at is None:
            raise AssertionError(
                f"TIMEOUT first watchdog timeout: no AW handshake on {AW_COUNT_PIN} within "
                f"{first_bound} clk_smu cycles of the arming write"
            )
        if self.first_rose is None:
            raise AssertionError(
                f"TIMEOUT first watchdog timeout: tb_smc_wdt_first_timeout stayed 0 for "
                f"{first_bound} clk_smu cycles; {self._cpu_state()}"
            )
        cycles = self.first_rose - self.armed_at
        self.log.info(
            "OBSERVATION smc_ras_o.wdt_first_timeout rose %d clk_smu after the AW handshake of the "
            "arming write (cmp + %d) %s",
            cycles,
            cycles - self.cmp,
            drawn,
        )
        self.sb.expect_eq(
            f"the first timeout rises no earlier than cmp clk_smu after the arming write's AW "
            f"handshake ({cycles} clk_smu) {drawn}",
            cycles >= self.cmp,
            True,
            evidence="CHK-SMU-WDT-FIRST",
        )
        self.sb.expect_eq(
            f"arming CORE0 with WDOGRSTEN raises smc_ras_o.wdt_first_timeout {drawn}",
            self._bit("tb_smc_wdt_first_timeout"),
            1,
            evidence="CHK-SMU-WDT-FIRST",
        )
        ctrl = await self._rd32(WDT_CTRL, "CORE0 WDT CTRL")
        self.sb.expect_eq(
            f"WDOGIP0 reads set while the first timeout is held {drawn}",
            ctrl & WDT_IP0_BM,
            WDT_IP0_BM,
            evidence="CHK-SMU-WDT-FIRST",
        )

        # S3: the held first timeout runs the second stage down. The events are
        # transient, so _watch records them cycle by cycle.
        self.sb.expect_eq(
            "the SMC warm reset is released while only the first stage has fired",
            sample(warm, WARM_RESET_PATH),
            1,
            evidence="CHK-SMU-WDT-SECOND",
        )
        await watch
        if self.second_rose is None:
            raise AssertionError(
                f"TIMEOUT second watchdog timeout: tb_smc_wdt_second_timeout never rose "
                f"in {second_bound} clk_smu cycles; {self._cpu_state()}"
            )

        def after_first(cycle: int | None) -> int | None:
            return None if cycle is None else cycle - self.first_rose

        second, wdt_low, warm_low, first_low = (
            after_first(c)
            for c in (self.second_rose, self.wdt_fell, self.warm_fell, self.first_fell)
        )
        self.log.info(
            "OBSERVATION clk_smu after the first timeout, WDT_TIMEOUT %d: second timeout rose %s, "
            "watchdog reset fell %s, warm reset fell %s, first timeout fell %s",
            second_stage,
            second,
            wdt_low,
            warm_low,
            first_low,
        )
        if self.port_first_rose is None or self.port_second_rose is None:
            raise AssertionError(
                f"TIMEOUT smc_cpu_ctrl_wrap ports: first timeout rose at {self.port_first_rose}, "
                f"second at {self.port_second_rose}, while both pins rose"
            )
        pin_second = self.second_rose - self.port_first_rose
        port_second = self.port_second_rose - self.port_first_rose
        self.log.info(
            "OBSERVATION clk_smu after the first timeout at the smc_cpu_ctrl_wrap port: second "
            "timeout rose %d at the port, %d at the pin",
            port_second,
            pin_second,
        )
        # The counter reaches zero after WDT_TIMEOUT cycles; the registered output shows it one
        # cycle later.
        expected = second_stage + 1
        self.sb.expect_eq(
            f"smc_ras_o.wdt_second_timeout rises no earlier than WDT_TIMEOUT + 1 = {expected} "
            f"clk_smu after the first timeout at the smc_cpu_ctrl_wrap port ({pin_second} "
            f"clk_smu) {drawn}",
            pin_second >= expected,
            True,
            evidence="CHK-SMU-WDT-SECOND",
        )
        self.sb.expect_eq(
            f"at the smc_cpu_ctrl_wrap ports the second timeout rises exactly WDT_TIMEOUT + 1 "
            f"clk_smu after the first {drawn}",
            port_second,
            expected,
            evidence="CHK-SMU-WDT-SECOND",
        )
        self.sb.expect_eq(
            f"the watchdog reset and the SMC warm reset stay released until WDT_TIMEOUT="
            f"{second_stage} clk_smu after the first timeout and then drop "
            f"({wdt_low}, {warm_low} clk_smu) {drawn}",
            tuple(low is not None and low >= second_stage for low in (wdt_low, warm_low)),
            (True, True),
            evidence="CHK-SMU-WDT-SECOND",
        )

        # S4: the warm reset clears the per-core watchdog holding the first
        # timeout, and the second timeout and both resets return.
        released = None
        for _ in range(second_bound):
            await RisingEdge(dut.clk_smu_i)
            released = (
                self._bit("tb_smc_wdt_second_timeout"),
                sample(warm, WARM_RESET_PATH),
                sample(wdt_reset, WDT_RESET_PATH),
            )
            if released == (0, 1, 1):
                break
        self.sb.expect_eq(
            f"CHK-SMU-WDT-RELEASE the second timeout clears and both resets release {drawn}",
            released,
            (0, 1, 1),
            evidence="CHK-SMU-WDT-RELEASE",
        )
        self.sb.expect_eq(
            f"CHK-SMU-WDT-RELEASE the first timeout holds until the warm reset drops and falls "
            f"after it ({warm_low}, {first_low} clk_smu) {drawn}",
            first_low is not None and first_low >= warm_low,
            True,
            evidence="CHK-SMU-WDT-RELEASE",
        )
