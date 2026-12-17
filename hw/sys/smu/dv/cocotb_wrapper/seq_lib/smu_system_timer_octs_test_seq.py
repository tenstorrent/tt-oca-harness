# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""SYS-TIMER-OCTS: primary strap + free-run COUNT via product pin.

S1: SMC_ATTRIBUTES.chiplet_is_primary vs tb_top hardwire.
S2: PRESET + TIMER_START → STATUS.RUNNING; tb_timer_count advances.
S3: a new PRESET and a second START on the running primary have no effect on
    the count: only the first START after reset loads the preset, later writes
    are ignored and only a reset restarts the timer (system_timer_octs.rdl
    TIMER_START.START). The pin keeps counting from where it was, by at most
    one per clk_smu_i edge, and does not jump to the new preset (whose low and
    high words both differ from the count). A pulse on rst_cold_ni then resets
    the timer: the count and STATUS.RUNNING read 0, and the first START after that reset loads a preset
    above the count reached before it, so the pin sits at that preset and
    advances.
S4: the 64-bit PRESET (TIMER_PRESET_HI/LO, read-write) at a value with every
    bit from 13 up set is the preset of the S3 reload, so bits 13..63 of the
    count output rise. A second cold reset brings them back to 0, and the first
    START after it, with a zero preset, starts the free run from zero; the
    count output then free-runs from zero, updating every cycle while the timer
    runs (``hw/ip/system_timer_octs/doc/interface.adoc``), and is sampled every
    clock until each of bits 0..12 has been seen at 0 and at 1.

TIMER_COUNT_{HI,LO} is read over J2A and bracketed between two samples of
the product pin ``tb_timer_count`` (``timer_count_o``) taken either side of
the read, so the CSR view and the pin view of the same counter are compared.

32-bit CSRs at addr[2]=1 use the upper 64b J2A lane (wstrb=0xF0), matching
``wdt_unlock``.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import (
    cpu_ctrl_bm,
    smc_addr,
    system_timer_octs_bm,
)
from seq_lib.smu_compose_helpers import sample
from seq_lib.smu_jtag_helpers import (
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    jtag2axi_single_read,
    jtag2axi_single_write,
    make_smu_jtag_tap,
)
from seq_lib.smu_tb_pins import smc_primary_reset

ADDR_ATTRS = smc_addr("SMC_TOP_SMC_CPU_CTRL_SMC_ATTRIBUTES_BASE_ADDR")
ATTR_PRIMARY_BM = cpu_ctrl_bm("CPU_CTRL__SMC_ATTRIBUTES__CHIPLET_IS_PRIMARY_bm")

ADDR_START = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_TIMER_START_BASE_ADDR")
ADDR_STATUS = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_STATUS_BASE_ADDR")
ADDR_PRESET_LO = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_TIMER_PRESET_LO_BASE_ADDR")
ADDR_PRESET_HI = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_TIMER_PRESET_HI_BASE_ADDR")
ADDR_COUNT_LO = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_TIMER_COUNT_LO_BASE_ADDR")
ADDR_COUNT_HI = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_TIMER_COUNT_HI_BASE_ADDR")
STATUS_RUNNING = system_timer_octs_bm("SYSTEM_TIMER_OCTS__STATUS__RUNNING_bm")

# Well above the ticks one J2A access costs at any sys-clock period (about
# 12000 at 800 MHz), so the count sampled after START can only be reached
# from the preset, not from zero.
PRESET = 0x10000
STATUS_POLL_MAX = 4096
PIN_POLL_MAX = 8192
PIN_POLL_STEP = 8
POLL_STEP = 32
# Timer ticks of STATUS/J2A overhead after START before the pin sample, at a
# 10 ns timer clock; the check scales it to the sys-clock period in use.
RELOAD_PIN_SLACK_10NS = 4096
# Every bit from 13 up set; the extremes leg backs it off by whole low-bit
# spans so the count cannot wrap inside the reload slack before the pin sample.
PRESET_HIGH = ((1 << 64) - 1) & ~((1 << 13) - 1)
LOW_BITS = 13
LOW_BIT_BOUND = 1 << 18
# The preset written before the second START lies this far above the running
# count, in both 32-bit halves, so a load of either half alone or of both would
# put the pin far outside the free-run bound.
SECOND_START_OFFSET = (1 << 40) + (1 << 31)
# rst_cold_ni is held low this many clk_ref edges after the SMC primary reset
# is seen low; both waits on the primary reset are bounded.
RESET_LOW_CLK_REF = 64
RESET_ASSERT_BOUND_REF = 5000
RESET_RELEASE_BOUND_SMU = 20000
MASK64 = (1 << 64) - 1


class smu_system_timer_octs_test_seq:
    """Prove OCTS primary free-run via STATUS + tb_timer_count."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.s1_ok = False
        self.s2_ok = False
        self.s3_ok = False
        self.s4_ok = False
        self.pin_ok = False
        self.edges = 0
        self.count_edges = False

    def _log(self, msg: str) -> None:
        cocotb.log.info(msg)

    @staticmethod
    def _j2a_word32_lane(addr: int, data: int = 0) -> tuple[int, int, int]:
        """Map a 32b CSR onto the 64b J2A data/wstrb lane (see wdt_unlock)."""
        word = int(data) & 0xFFFFFFFF
        if addr & 0x4:
            return addr, word << 32, 0xF0
        return addr, word, 0x0F

    async def _j2a_rd32(self, jtag, addr: int, label: str) -> int:
        st, rdata = await jtag2axi_single_read(
            jtag, addr, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        if st != J2A_STATUS_SUCCESS:
            raise AssertionError(f"J2A RD fail {label} @0x{addr:x} status={st}")
        raw = int(rdata)
        if addr & 0x4:
            return (raw >> 32) & 0xFFFFFFFF
        return raw & 0xFFFFFFFF

    async def _j2a_wr32(self, jtag, addr: int, data: int, label: str) -> None:
        _, packed, wstrb = self._j2a_word32_lane(addr, data)
        st, _ = await jtag2axi_single_write(
            jtag,
            addr,
            packed,
            wstrb=wstrb,
            size=SMC_DBG_AXSIZE_4B,
            require_complete=True,
        )
        if st != J2A_STATUS_SUCCESS:
            raise AssertionError(f"J2A WR fail {label} @0x{addr:x} status={st}")

    def _sample_pin_count(self) -> int | None:
        pin = getattr(self.dut, "tb_timer_count", None)
        if pin is None:
            return None
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on tb_timer_count: {val}")
        return int(val) & ((1 << 64) - 1)

    async def _read_csr_count_bracketed(self, jtag) -> tuple[int, int, int]:
        """Read TIMER_COUNT_{HI,LO} between two ``tb_timer_count`` samples.

        The counter free-runs during the J2A read, so the pin samples taken
        either side of it are the tightest bound the bench can place on the
        value the CSR should return.
        """
        pin_before = self._sample_pin_count()
        if pin_before is None:
            raise AssertionError("tb_timer_count unobservable before COUNT CSR read")
        count_hi = await self._j2a_rd32(jtag, ADDR_COUNT_HI, "TIMER_COUNT_HI")
        count_lo = await self._j2a_rd32(jtag, ADDR_COUNT_LO, "TIMER_COUNT_LO")
        pin_after = self._sample_pin_count()
        if pin_after is None:
            raise AssertionError("tb_timer_count unobservable after COUNT CSR read")
        return (count_hi << 32) | count_lo, pin_before, pin_after

    async def _poll_status_running(self, jtag, label: str) -> int:
        last = 0
        for _ in range(STATUS_POLL_MAX // POLL_STEP):
            last = await self._j2a_rd32(jtag, ADDR_STATUS, "STATUS")
            if last & STATUS_RUNNING:
                return last
            await ClockCycles(self.dut.clk_smu_i, POLL_STEP)
        raise AssertionError(
            f"TIMEOUT {label}: STATUS not RUNNING after "
            f"{STATUS_POLL_MAX} cycles (last=0x{last:08x})"
        )

    async def _poll_pin_above(self, prior: int, label: str) -> int:
        last = prior
        for i in range(PIN_POLL_MAX // PIN_POLL_STEP):
            await ClockCycles(self.dut.clk_smu_i, PIN_POLL_STEP)
            last = self._sample_pin_count()
            if last is None:
                raise AssertionError("tb_timer_count unobservable")
            if last > prior:
                return last
            if i > 0 and (i % 64) == 0:
                self._log(
                    f"{label}: pin still {last} (prior={prior}) after {i * PIN_POLL_STEP} cycles"
                )
        raise AssertionError(
            f"TIMEOUT {label}: tb_timer_count did not exceed {prior} "
            f"(last={last}) after {PIN_POLL_MAX} cycles"
        )

    async def _edge_counter(self) -> None:
        """Count clk_smu_i rising edges while ``count_edges`` is set."""
        while self.count_edges:
            await RisingEdge(self.dut.clk_smu_i)
            self.edges += 1

    def _pin(self, when: str) -> int:
        pin = self._sample_pin_count()
        if pin is None:
            raise AssertionError(f"tb_timer_count unobservable {when}")
        return pin

    async def _tap_up(self, jtag) -> None:
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)
        idcode = await jtag.read_idcode()
        if idcode != 0x1:
            raise AssertionError(f"IDCODE want 0x1 got 0x{idcode:08x}")

    async def _cold_reset(self, jtag, tag: str) -> None:
        """Pulse rst_cold_ni, wait for the SMC primary reset to fall and rise, bring J2A back.

        The OCTS block sits on the SMC primary reset (rst_primary_smc_clk_no), which is the only
        thing that restarts a started primary.
        """
        dut = self.dut
        primary = smc_primary_reset(dut)
        await RisingEdge(dut.clk_ref_i)
        dut.rst_cold_ni.value = 0
        for cyc in range(RESET_ASSERT_BOUND_REF):
            if sample(primary, "rst_primary_smc_clk_no") == 0:
                break
            await RisingEdge(dut.clk_ref_i)
        else:
            raise AssertionError(
                f"TIMEOUT {tag}: SMC primary reset still high {RESET_ASSERT_BOUND_REF} clk_ref "
                "after rst_cold_ni fell"
            )
        await ClockCycles(dut.clk_ref_i, RESET_LOW_CLK_REF)
        dut.rst_cold_ni.value = 1
        for rel in range(RESET_RELEASE_BOUND_SMU):
            if sample(primary, "rst_primary_smc_clk_no") == 1:
                break
            await RisingEdge(dut.clk_smu_i)
        else:
            raise AssertionError(
                f"TIMEOUT {tag}: SMC primary reset still low {RESET_RELEASE_BOUND_SMU} clk_smu "
                "after rst_cold_ni rose"
            )
        await ClockCycles(dut.clk_ref_i, self.cfg.post_reset_settle_cycles)
        await self._tap_up(jtag)
        self._log(
            f"{tag}: cold reset, primary reset low {cyc} clk_ref after the pin fell, "
            f"released {rel} clk_smu after the pin rose; J2A back"
        )

    async def _reset_and_start(self, jtag, preset: int, tag: str) -> tuple[int, int, int]:
        """Cold reset, check the timer restarted, then load ``preset`` with the first START.

        Returns the pin value and STATUS read after the reset, and the pin after START.
        """
        await self._cold_reset(jtag, tag)
        pin_reset = self._pin(f"after the {tag} cold reset")
        status_reset = await self._j2a_rd32(jtag, ADDR_STATUS, f"STATUS after {tag} reset")
        if pin_reset != 0 or status_reset & STATUS_RUNNING:
            raise AssertionError(
                f"{tag}: after the cold reset pin={pin_reset} STATUS=0x{status_reset:08x}; "
                "want count 0 and RUNNING clear"
            )
        await self._j2a_wr32(jtag, ADDR_PRESET_LO, preset & 0xFFFFFFFF, f"PRESET_LO {tag}")
        await self._j2a_wr32(jtag, ADDR_PRESET_HI, preset >> 32, f"PRESET_HI {tag}")
        await self._j2a_wr32(jtag, ADDR_START, 1, f"TIMER_START {tag}")
        await self._poll_status_running(jtag, f"after TIMER_START {tag}")
        return pin_reset, status_reset, self._pin(f"after TIMER_START {tag}")

    async def run(self) -> None:
        sb = self.test.env.scoreboard
        jtag = make_smu_jtag_tap(self.dut, self.cfg.jtag_period_ns)
        await jtag.reset_tap()
        await jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await jtag.step_tms(0)

        idcode = await jtag.read_idcode()
        if idcode != 0x1:
            raise AssertionError(f"IDCODE want 0x1 got 0x{idcode:08x}")
        sb.expect_eq("CHK-OCTS-J2A-READY", idcode, 0x1, evidence="CHK-OCTS-J2A-READY")

        # S1: primary strap (TB hardwire) ↔ SMC_ATTRIBUTES
        attrs = await self._j2a_rd32(jtag, ADDR_ATTRS, "SMC_ATTRIBUTES")
        is_primary = attrs & ATTR_PRIMARY_BM
        if is_primary != ATTR_PRIMARY_BM:
            raise AssertionError(
                f"SMC_ATTRIBUTES.chiplet_is_primary want "
                f"0x{ATTR_PRIMARY_BM:x} got 0x{is_primary:x} "
                f"(attrs=0x{attrs:08x}); OSS tb_top ties chiplet_is_primary_i=1"
            )
        self.s1_ok = True
        self._log(f"CHK-OCTS-PRIMARY-STRAP: csr=1 tb_tie=chiplet_is_primary_i attrs=0x{attrs:08x}")
        sb.expect_eq(
            "CHK-OCTS-PRIMARY-STRAP", is_primary, ATTR_PRIMARY_BM, evidence="CHK-OCTS-PRIMARY-STRAP"
        )

        # S2: preset + start; prove free-run via product pin (not J2A COUNT).
        await self._j2a_wr32(jtag, ADDR_PRESET_LO, PRESET, "PRESET_LO")
        await self._j2a_wr32(jtag, ADDR_PRESET_HI, 0, "PRESET_HI")
        preset_rb = await self._j2a_rd32(jtag, ADDR_PRESET_LO, "PRESET_LO_RB")
        if preset_rb != PRESET:
            raise AssertionError(f"PRESET_LO readback 0x{preset_rb:x} want 0x{PRESET:x}")
        await self._j2a_wr32(jtag, ADDR_START, 1, "TIMER_START")
        status = await self._poll_status_running(jtag, "after TIMER_START")
        self._log(f"OCTS STATUS RUNNING (0x{status:08x})")

        pin0 = self._sample_pin_count()
        if pin0 is None:
            raise AssertionError("tb_timer_count unobservable on OSS tb_top")
        if pin0 < PRESET:
            raise AssertionError(f"after START pin0={pin0} expected >= PRESET 0x{PRESET:x}")
        self._log(f"OCTS pin0={pin0} (after RUNNING, preset_rb=0x{preset_rb:x})")
        pin1 = await self._poll_pin_above(pin0, "primary free-run")
        if pin1 <= pin0:
            raise AssertionError(f"pin did not advance {pin0} -> {pin1}")
        self.s2_ok = True
        self.pin_ok = True
        self._log(f"CHK-OCTS-COUNT-MONOTONIC: pin {pin0} -> {pin1}")
        sb.expect_true("CHK-OCTS-COUNT-MONOTONIC", pin1 > pin0, evidence="CHK-OCTS-COUNT-MONOTONIC")
        csr_count, pin_pre, pin_post = await self._read_csr_count_bracketed(jtag)
        if not pin_pre <= csr_count <= pin_post:
            raise AssertionError(
                f"TIMER_COUNT CSR {csr_count} outside the pin bracket "
                f"[{pin_pre}, {pin_post}] taken either side of the read"
            )
        self._log(f"CHK-OCTS-CSR-COUNT: csr={csr_count} in pin bracket [{pin_pre}, {pin_post}]")
        sb.expect_true(
            "CHK-OCTS-CSR-COUNT",
            pin_pre <= csr_count <= pin_post,
            evidence="CHK-OCTS-CSR-COUNT",
        )

        # S3: a new PRESET and a second START on the running primary are ignored
        # (system_timer_octs.rdl TIMER_START.START: the first write of 1 after reset
        # loads the preset, later writes have no effect, only a reset restarts the
        # timer). The pin must keep counting from the value sampled before the
        # writes, by at most one per clk_smu_i edge, and never reach the new preset.
        slack = int(RELOAD_PIN_SLACK_10NS * 10 / self.cfg.smu_clk_period_ns)
        pin_pre = self._pin("before the second START")
        second_preset = (pin_pre + SECOND_START_OFFSET) & MASK64
        self.edges = 0
        self.count_edges = True
        counter = cocotb.start_soon(self._edge_counter())
        await self._j2a_wr32(jtag, ADDR_PRESET_LO, second_preset & 0xFFFFFFFF, "PRESET_LO_2ND")
        await self._j2a_wr32(jtag, ADDR_PRESET_HI, second_preset >> 32, "PRESET_HI_2ND")
        await self._j2a_wr32(jtag, ADDR_START, 1, "TIMER_START_2ND")
        await self._poll_status_running(jtag, "after the second TIMER_START")
        pin_2nd = self._pin("after the second START")
        edges = self.edges
        self.count_edges = False
        counter.cancel()
        # clk_smc_i is clk_smu_i (smu.sv), so the free run adds one per counted edge;
        # the +2 covers the edge of the pin_pre sample and the counter's first edge.
        continuous = pin_pre < pin_2nd <= pin_pre + edges + 2
        self._log(
            f"CHK-OCTS-SECOND-START-IGNORED: pin {pin_pre} -> {pin_2nd} over {edges} clk_smu "
            f"(second preset 0x{second_preset:x} not loaded)"
        )
        if not continuous:
            raise AssertionError(
                f"second START: pin {pin_pre} -> {pin_2nd} over {edges} clk_smu edges is not "
                f"the free run (second preset 0x{second_preset:x})"
            )
        sb.expect_true(
            "CHK-OCTS-SECOND-START-IGNORED",
            continuous,
            evidence="CHK-OCTS-SECOND-START-IGNORED",
        )

        # S3 reload and S4 high extreme: after a cold reset the first START loads a
        # preset with every bit from 13 up set, backed off by whole low-bit spans so
        # the count cannot wrap inside the reload slack before the pin sample. It lies
        # far above the count reached before the reset, so only a load puts the pin
        # in its window.
        span = 1 << LOW_BITS
        backoff = ((2 * slack + span - 1) // span) * span
        preset_high = PRESET_HIGH - backoff
        pins = []
        pin_reset, status_reset, pin_load = await self._reset_and_start(jtag, preset_high, "S3")
        pins.append((preset_high, pin_load))
        in_window = preset_high <= pin_load <= preset_high + slack
        if not in_window:
            raise AssertionError(
                f"after reset START pin={pin_load} not in [{preset_high}, {preset_high + slack}]"
            )
        pin_adv = await self._poll_pin_above(pin_load, "after the reset reload")
        self.s3_ok = True
        self._log(
            f"CHK-OCTS-PRESET-RELOAD: reset pin={pin_reset} STATUS=0x{status_reset:08x}, "
            f"START pin {pin_load} -> {pin_adv} "
            f"(window=[{preset_high},{preset_high + slack}])"
        )
        sb.expect_true(
            "CHK-OCTS-PRESET-RELOAD",
            pin_reset == 0 and not status_reset & STATUS_RUNNING and in_window,
            evidence="CHK-OCTS-PRESET-RELOAD",
        )
        sb.expect_true(
            "CHK-OCTS-PRESET-RELOAD-ADVANCE",
            pin_adv > pin_load,
            evidence="CHK-OCTS-PRESET-RELOAD-ADVANCE",
        )

        # S4 zero extreme: a second cold reset brings bits 13..63 back to 0 and the
        # first START after it, with a zero preset, starts the free run from zero.
        # A zero preset equals the reset count, so this leg shows the restart, not
        # a load; the load is shown by the all-high preset above.
        _, _, pin_zero = await self._reset_and_start(jtag, 0, "S4")
        pins.append((0, pin_zero))
        self._log(
            "CHK-OCTS-PRESET-EXTREMES "
            + " ".join(f"preset=0x{p:016x} pin=0x{v:016x}" for p, v in pins)
        )
        seen_one, seen_zero = 0, 0
        low_mask = (1 << LOW_BITS) - 1
        for _ in range(LOW_BIT_BOUND):
            await ClockCycles(self.dut.clk_smu_i, 1)
            pin = self._pin("during the free run")
            seen_one |= pin & low_mask
            seen_zero |= ~pin & low_mask
            if seen_one == low_mask and seen_zero == low_mask:
                break
        self._log(
            f"CHK-OCTS-PRESET-EXTREMES low bits seen at 1=0x{seen_one:04x} at 0=0x{seen_zero:04x}"
        )
        sb.expect_eq(
            "CHK-OCTS-PRESET-EXTREMES",
            (all(p <= v <= p + slack for p, v in pins), seen_one, seen_zero),
            (True, low_mask, low_mask),
            evidence="CHK-OCTS-PRESET-EXTREMES",
        )
        self.s4_ok = True

        self._log(
            f"PASS SYS-TIMER-OCTS s1={self.s1_ok} s2={self.s2_ok} s3={self.s3_ok} "
            f"s4={self.s4_ok} pin={self.pin_ok}"
        )
