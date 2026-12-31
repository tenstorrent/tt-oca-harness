# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG2AXI accesses with ``clk_smu_i`` slower than TCK, on the three bridges of the SMU.

``doc/integrator/src/smu-dtp.adoc``, "Constraints": the bridges need no minimum ratio of the
system clock to TCK. With a slower system clock, an operation needs more Run-Test/Idle cycles.

Each pass draws a TCK period and then a ``clk_smu_i`` period in one ratio band. The bands run in a
seeded order: a period of 1/4 to 1, of 1 to 3, and of 3 to 8 TCK periods.
In each pass, and on each bridge in a seeded order:

* Bus accesses: write 2 or 3 words, then read them back. The SMC fabric bridge uses SPM addresses
  and drawn access sizes, and each OTP bridge uses 4-byte spare words of its eFuse shadow map. The
  word that was written last is read last, so the first read cannot pass with the write data that
  the bridge still holds. Every operation gets the settle bound in Run-Test/Idle: DTP_DMI_SETTLE_TCK
  times ``dtp_dmi_clock_scale`` of the two periods. A read that is still in progress at the next
  capture fails, and so does a write that is still in progress at the next Update-DR.
* Status: a DMI read and a DMI write of sbaddress0 are each followed by a scan within
  DTP_DMI_BUSY_TCK cycles. That scan sets the busy status. The status stays 3 after the operation
  is complete, until ``dmireset`` or ``op`` 3, as drawn, clears it. Two captures before each clear
  show that a capture does not clear it. The write still takes effect.
  The read that shows this is captured exactly at the settle bound. This part starts no bus access.

The scenario is serial, because the TAP scans one bridge at a time. The DTP bench overlaps accesses
on different bridges (``dtp_jtag2axi_isolation_test``). The scenario waits for each response,
because a bridge carries one access at a time: a second one during ``sbbusy`` only sets
``sbbusyerror`` (``hw/ip/jtag/jtag_ptap/doc/architecture.adoc``).
"""

from __future__ import annotations

import random
from dataclasses import dataclass

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, FallingEdge
from dtp_types import (
    DMI_LEN,
    DTMCS_LEN,
    DTP_DMI_BUSY_TCK,
    DTP_DMI_SETTLE_TCK,
    JTAG2AXI_TARGETS,
    DtpDmiOp,
    DtpDmiStatus,
    DtpDmReg,
    DtpJtag2AxiTargetCfg,
    dtp_dmi_clock_scale,
    pack_dmi,
    pack_sbcs,
    unpack_dmi,
)
from env.smu_env_cfg import measure_clock_period_ns
from ocah_jtag_vip import OcahJtagState
from ocah_lib import OcahRng

from seq_lib.smu_addr_map import smc_addr
from seq_lib.smu_axil_tap import AxilTap
from seq_lib.smu_compose_helpers import hier
from seq_lib.smu_jtag_helpers import (
    J2A_OP_READ,
    J2A_OP_WRITE,
    J2A_STATUS_SUCCESS,
    SMC_OTP_AXSIZE_4B,
    Jtag2AxiScanPort,
    jtag2axi_start,
    jtag2axi_wait,
    make_smu_jtag_tap,
    require_jtag_tdo_resolved,
)
from seq_lib.smu_otp_bridges_under_dbg_disable_seq import SEP_EFUSE_SPARE0, SMC_EFUSE_SPARE0
from seq_lib.smu_tb_pins import smu_scope

SMC_FABRIC = "smc_axi"
SPM_BASE = smc_addr("SMC_TOP_SPM_MEMORY_BASE_ADDR")
SPM_SIZE = smc_addr("SMC_TOP_SPM_MEMORY_SIZE")
SPM_BEAT_BYTES = 8

#: The first of the 8 spare words that each OTP bridge can write and read.
OTP_SPARE = {"smc_otp": SMC_EFUSE_SPARE0, "sep_otp": SEP_EFUSE_SPARE0}
OTP_SPARE_WORDS = 8
OTP_LINKS = {"smc_otp": "dtp_axil_smc_otp_jtag", "sep_otp": "u_sep_dtp_wrap.dtp_axil_sep_otp_jtag"}

#: Even TCK periods of 20 ns to 48 ns. 20 ns is the highest TCK frequency in the guide, and a
#: longer period adds only run time, because the ratio sets the behavior.
TCK_PERIODS_NS = range(20, 50, 2)
#: An operation in progress is probed at these distances from its Update-DR. From Run-Test/Idle,
#: the next Capture-DR is 3 TCK cycles after it. An Update-DR with no shifted bit is 5 after it.
CAPTURE_MIN_TCK = 3
UPDATE_MIN_TCK = 5
CLEAR_WITH_DMIRESET = "dmireset"
CLEAR_WITH_OP = "op 3"
#: ``hw/ip/jtag/jtag_ptap/doc/architecture.adoc``, "PTAP JTAG2AXI DTMCS fields".
DTMCS_DMIRESET = 1 << 16
POLL_LIMIT = 32
#: Entries of one scratchpad bank (``hw/sys/smc/doc/cpu.adoc``). The zero-fill writes one entry of
#: every bank in each clk_smu_i cycle.
SCRATCHPAD_FILL_CYCLES = 4096
FILL_POLL_CYCLES = 64
PERIOD_MEASURE_IDLE_TCK = 8
#: Channels of the SMC debug port with a handshake counter in the bench.
SMC_DBG_CHANNELS = ("aw", "ar", "b", "r")

CHK_CLOCK = "CHK-J2A-RATIO-CLOCK"
CHK_ACCESS = "CHK-J2A-RATIO-ACCESS"
CHK_PORT = "CHK-J2A-RATIO-PORT"
CHK_STATUS = "CHK-J2A-RATIO-STATUS"


@dataclass(frozen=True)
class RatioBand:
    """A range of ``clk_smu_i`` periods, in quarters of a TCK period.

    A period in the band is longer than ``above_quarters`` and at most ``up_to_quarters``.
    """

    name: str
    above_quarters: int
    up_to_quarters: int

    def draw_period_ns(self, rng: random.Random, tck_ns: int) -> int:
        """Draw an even period, which exists in each band at every period of TCK_PERIODS_NS."""
        shortest_half_ns = self.above_quarters * tck_ns // 8 + 1
        longest_half_ns = self.up_to_quarters * tck_ns // 8
        return 2 * rng.randint(shortest_half_ns, longest_half_ns)


RATIO_BANDS = (
    RatioBand("1/4 to 1 TCK period", 1, 4),
    RatioBand("1 to 3 TCK periods", 4, 12),
    RatioBand("3 to 8 TCK periods", 12, 32),
)


@dataclass(frozen=True)
class BusAccess:
    """One naturally aligned access; ``size`` is log2 of its bytes."""

    addr: int
    size: int
    data: int


@dataclass(frozen=True)
class BridgePlan:
    """The random choices for one bridge in one pass."""

    target: str
    writes: tuple[BusAccess, ...]
    reads: tuple[BusAccess, ...]
    probe_address: int
    read_probe_idle_tck: int
    write_probe_idle_tck: int
    read_clear: str
    write_clear: str

    @classmethod
    def draw(cls, rng: random.Random, target: str) -> BridgePlan:
        """Draw the accesses first, then the choices of the status part."""
        count = rng.randint(2, 3)
        if target == SMC_FABRIC:
            writes = draw_spm_accesses(rng, count)
        else:
            writes = draw_otp_accesses(rng, count, OTP_SPARE[target])
        first_reads = writes[:-1]
        rng.shuffle(first_reads)
        return cls(
            target=target,
            writes=tuple(writes),
            reads=(*first_reads, writes[-1]),
            probe_address=rng.getrandbits(32),
            read_probe_idle_tck=rng.randint(0, DTP_DMI_BUSY_TCK - CAPTURE_MIN_TCK),
            write_probe_idle_tck=rng.randint(0, DTP_DMI_BUSY_TCK - UPDATE_MIN_TCK),
            read_clear=rng.choice((CLEAR_WITH_DMIRESET, CLEAR_WITH_OP)),
            write_clear=rng.choice((CLEAR_WITH_DMIRESET, CLEAR_WITH_OP)),
        )


@dataclass(frozen=True)
class PassPlan:
    """The clock periods and the bridge order of one pass."""

    band: str
    tck_ns: int
    smu_ns: int
    bridges: tuple[BridgePlan, ...]

    @classmethod
    def draw(cls, rng: random.Random, band: RatioBand) -> PassPlan:
        """Draw the TCK period, then the ``clk_smu_i`` period in the band, then the bridges."""
        tck_ns = rng.choice(TCK_PERIODS_NS)
        smu_ns = band.draw_period_ns(rng, tck_ns)
        targets = rng.sample(list(JTAG2AXI_TARGETS), len(JTAG2AXI_TARGETS))
        bridges = tuple(BridgePlan.draw(rng, target) for target in targets)
        return cls(band=band.name, tck_ns=tck_ns, smu_ns=smu_ns, bridges=bridges)


def draw_spm_accesses(rng: random.Random, count: int) -> list[BusAccess]:
    """Accesses of any size in ``count`` different beats of the upper half of the SPM."""
    accesses = []
    for beat in rng.sample(range(SPM_SIZE // 2, SPM_SIZE, SPM_BEAT_BYTES), count):
        size = rng.randint(0, 3)
        lane = rng.randrange(0, SPM_BEAT_BYTES, 1 << size)
        accesses.append(BusAccess(SPM_BASE + beat + lane, size, rng.getrandbits(8 << size)))
    return accesses


def draw_otp_accesses(rng: random.Random, count: int, base: int) -> list[BusAccess]:
    """Word accesses to ``count`` different words of the spare region at ``base``."""
    words = rng.sample(range(OTP_SPARE_WORDS), count)
    return [BusAccess(base + 4 * word, SMC_OTP_AXSIZE_4B, rng.getrandbits(32)) for word in words]


def draw_passes(seed: int) -> list[PassPlan]:
    """One pass for each ratio band, in a seeded order."""
    rng = random.Random(OcahRng.salted_seed(seed, "smu_dtp_jtag2axi_clock_ratio"))
    return [PassPlan.draw(rng, band) for band in rng.sample(RATIO_BANDS, len(RATIO_BANDS))]


class smu_dtp_jtag2axi_clock_ratio_test_seq:
    """Every JTAG2AXI access is graded at each drawn ratio of ``clk_smu_i`` to TCK."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.scoreboard = test.env.scoreboard
        self.passes = draw_passes(test.random_seed())
        self.settle_tck = DTP_DMI_SETTLE_TCK
        self.port_counts = dict.fromkeys(SMC_DBG_CHANNELS, 0)
        self.taps: dict[str, AxilTap] = {}

    async def run(self) -> None:
        await self._wait_scratchpad_fill()
        smu = smu_scope(self.dut)
        self.taps = {
            target: AxilTap(hier(smu, f"{net}_req"), hier(smu, f"{net}_resp"), self.dut.clk_smu_i)
            for target, net in OTP_LINKS.items()
        }
        for number, plan in enumerate(self.passes):
            self.log.info("Pass %d plan: %s", number, plan)
            label = f"TCK {plan.tck_ns} ns, clk_smu_i {plan.smu_ns} ns"
            await self._start_pass(plan, label)
            for bridge in plan.bridges:
                bridge_label = f"{bridge.target}, {label}"
                await self._check_accesses(bridge, bridge_label)
                await self._check_status(bridge, bridge_label)
                self._check_port_activity(bridge, bridge_label)
        for tap in self.taps.values():
            tap.stop()

    async def _wait_scratchpad_fill(self) -> None:
        """Wait for the zero-fill after reset, because the SMC holds SPM accesses until it ends."""
        done = self.dut.smc_init_mem_done_o
        for _ in range(2 * SCRATCHPAD_FILL_CYCLES // FILL_POLL_CYCLES):
            if self.test.read_int(done, "smc_init_mem_done_o"):
                return
            await ClockCycles(self.dut.clk_smu_i, FILL_POLL_CYCLES)
        raise TimeoutError(
            f"smc_init_mem_done_o is 0 after {2 * SCRATCHPAD_FILL_CYCLES} clk_smu_i cycles; "
            f"the scratchpad zero-fill takes {SCRATCHPAD_FILL_CYCLES}"
        )

    # ---- clocks and TAP ----------------------------------------------------------------------

    async def _start_pass(self, plan: PassPlan, label: str) -> None:
        """Apply the two periods of the pass while no operation is in progress."""
        await self._retime_smu_clock(plan.smu_ns)
        self.jtag = make_smu_jtag_tap(self.dut, plan.tck_ns)
        self.settle_tck = DTP_DMI_SETTLE_TCK * dtp_dmi_clock_scale(plan.tck_ns, plan.smu_ns)
        await self.jtag.reset_tap()
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        tck_period = cocotb.start_soon(measure_clock_period_ns(self.dut.jtag_tck))
        await self._idle(PERIOD_MEASURE_IDLE_TCK)
        self.scoreboard.expect_eq(
            f"measured (TCK, clk_smu_o) periods in ns, band {plan.band}: {label}",
            (await tck_period, await measure_clock_period_ns(self.dut.clk_smu_o)),
            (plan.tck_ns, plan.smu_ns),
            evidence=CHK_CLOCK,
        )

    async def _retime_smu_clock(self, period_ns: int) -> None:
        """Restart the bench clock at a falling edge, so that no short high level occurs."""
        await FallingEdge(self.dut.clk_smu_i)
        self.test.clocks["clk_smu_i"].stop()
        clock = Clock(self.dut.clk_smu_i, period_ns, unit="ns")
        clock.start(start_high=False)
        self.test.clocks["clk_smu_i"] = clock

    async def _idle(self, cycles: int) -> None:
        for _ in range(cycles):
            await self.jtag.step_tms(0)

    # ---- bus accesses ------------------------------------------------------------------------

    async def _scan(self, _opcode: int, value: int, _width: int, label: str) -> int:
        """One scan of the DMI register ``label``, for the access helpers.

        The helpers idle for DTP_DMI_SETTLE_TCK cycles after a DMI operation. This scan adds the
        rest of the settle bound. An access takes many scans, so the scoreboard gets only a status
        that is not 0.
        """
        captured = await self.jtag.read(label, shift_value=value)
        _, _, status = unpack_dmi(captured)
        if status != DtpDmiStatus.SUCCESS:
            self.scoreboard.expect_eq(
                f"{label} status after the settle bound of {self.settle_tck} TCK cycles",
                status,
                DtpDmiStatus.SUCCESS,
                evidence=CHK_ACCESS,
            )
        if unpack_dmi(value)[2] != DtpDmiOp.NOP:
            await self._idle(self.settle_tck - DTP_DMI_SETTLE_TCK)
        return captured

    async def _bus_access(self, target: str, op: int, access: BusAccess) -> tuple[int, int]:
        """Run one access; returns its status, busy after POLL_LIMIT samples, and its read data."""
        port = Jtag2AxiScanPort(self._scan, self.jtag)
        lane_lsb = 8 * (access.addr % JTAG2AXI_TARGETS[target].beat_bytes)
        data = access.data << lane_lsb if op == J2A_OP_WRITE else 0
        started = await jtag2axi_start(port, op, access.addr, data, target=target, size=access.size)
        status, beat = await jtag2axi_wait(port, started, poll_limit=POLL_LIMIT)
        return status, beat >> lane_lsb

    async def _check_accesses(self, bridge: BridgePlan, label: str) -> None:
        for access in bridge.writes:
            status, _ = await self._bus_access(bridge.target, J2A_OP_WRITE, access)
            self.scoreboard.expect_eq(
                f"status of the write at {access.addr:#x}: {label}",
                status,
                J2A_STATUS_SUCCESS,
                evidence=CHK_ACCESS,
            )
        for access in bridge.reads:
            status, data = await self._bus_access(bridge.target, J2A_OP_READ, access)
            self.scoreboard.expect_eq(
                f"(status, data) of the read at {access.addr:#x}: {label}",
                (status, hex(data)),
                (J2A_STATUS_SUCCESS, hex(access.data)),
                evidence=CHK_ACCESS,
            )

    def _check_port_activity(self, bridge: BridgePlan, label: str) -> None:
        """Compare the port of the bridge with its accesses; the status part adds no access."""
        self.scoreboard.expect_eq(
            f"each access reaches the port of the bridge one time: {label}",
            self._take_port_activity(bridge.target),
            self._expected_port_activity(bridge),
            evidence=CHK_PORT,
        )

    def _take_port_activity(self, target: str) -> list[tuple[str, int | str]]:
        """The port activity of one bridge after the last call.

        The OTP links give each address handshake in order. The SMC debug port gives the number of
        handshakes on each channel.
        """
        if target in self.taps:
            return [(direction, hex(addr)) for direction, addr in self.taps[target].take()]
        activity = []
        for channel in SMC_DBG_CHANNELS:
            name = f"dtp_smc_dbg_{channel}_count_o"
            count = self.test.read_int(getattr(self.dut, name), name)
            activity.append((channel, count - self.port_counts[channel]))
            self.port_counts[channel] = count
        return activity

    @staticmethod
    def _expected_port_activity(bridge: BridgePlan) -> list[tuple[str, int | str]]:
        if bridge.target in OTP_LINKS:
            writes = [("w", hex(access.addr)) for access in bridge.writes]
            reads = [("r", hex(access.addr)) for access in bridge.reads]
            return [*writes, *reads]
        write_count, read_count = len(bridge.writes), len(bridge.reads)
        return [("aw", write_count), ("ar", read_count), ("b", write_count), ("r", read_count)]

    # ---- DMI status --------------------------------------------------------------------------

    async def _check_status(self, bridge: BridgePlan, label: str) -> None:
        """Probe a read and a write of sbaddress0 in progress, and clear the status they leave."""
        cfg = JTAG2AXI_TARGETS[bridge.target]
        await self._load_instruction(int(cfg.dmi_instr))
        await self._dmi_operation(DtpDmReg.DMCONTROL, 1, DtpDmiOp.WRITE)
        # sbreadonaddr is 0, so a write of sbaddress0 starts no bus access.
        await self._dmi_operation(DtpDmReg.SBCS, pack_sbcs(sbaccess=cfg.data_size), DtpDmiOp.WRITE)

        observed: dict[str, int | str] = {}
        observed["before read"], _ = await self._dmi_scan(DtpDmReg.SBADDRESS0, 0, DtpDmiOp.READ)
        await self._idle(bridge.read_probe_idle_tck)
        observed["during read"], _ = await self._dmi_operation(0, 0, DtpDmiOp.NOP)
        observed["after read"], _ = await self._dmi_scan(0, 0, DtpDmiOp.NOP)
        observed["before read clear"], _ = await self._dmi_scan(0, 0, DtpDmiOp.NOP)
        await self._clear_status(cfg, bridge.read_clear)

        observed["before write"], _ = await self._dmi_scan(
            DtpDmReg.SBADDRESS0, bridge.probe_address, DtpDmiOp.WRITE
        )
        await self._idle(bridge.write_probe_idle_tck)
        await self.jtag.goto_state(OcahJtagState.UPDATE_DR)
        await self._idle(1)
        await self._idle_to_settle_bound()
        observed["after write"], _ = await self._dmi_scan(0, 0, DtpDmiOp.NOP)
        observed["before write clear"], _ = await self._dmi_scan(0, 0, DtpDmiOp.NOP)
        await self._clear_status(cfg, bridge.write_clear)

        observed["before readback"], _ = await self._dmi_operation(
            DtpDmReg.SBADDRESS0, 0, DtpDmiOp.READ
        )
        observed["after readback"], address = await self._dmi_scan(0, 0, DtpDmiOp.NOP)
        observed["sbaddress0"] = hex(address)
        self.scoreboard.expect_eq(
            f"DMI status around an operation in progress, cleared with {bridge.read_clear} and "
            f"{bridge.write_clear}: {label}",
            observed,
            {
                "before read": DtpDmiStatus.SUCCESS,
                "during read": DtpDmiStatus.BUSY,
                "after read": DtpDmiStatus.BUSY,
                "before read clear": DtpDmiStatus.BUSY,
                "before write": DtpDmiStatus.SUCCESS,
                "after write": DtpDmiStatus.BUSY,
                "before write clear": DtpDmiStatus.BUSY,
                "before readback": DtpDmiStatus.SUCCESS,
                "after readback": DtpDmiStatus.SUCCESS,
                "sbaddress0": hex(bridge.probe_address),
            },
            evidence=CHK_STATUS,
        )

    async def _load_instruction(self, opcode: int) -> None:
        await self.jtag.shift_ir(opcode, back_to_rti=True)

    async def _dmi_scan(self, address: int, data: int, op: DtpDmiOp) -> tuple[int, int]:
        """One DMI scan that ends in Run-Test/Idle; returns the captured status and data."""
        captured = await self.jtag.shift_dr(pack_dmi(address, data, op), DMI_LEN, back_to_rti=True)
        require_jtag_tdo_resolved("DMI scan")
        _, captured_data, status = unpack_dmi(captured)
        return status, captured_data

    async def _dmi_operation(self, address: int, data: int, op: DtpDmiOp) -> tuple[int, int]:
        """One DMI scan and the idle cycles that put the next capture at the settle bound."""
        captured = await self._dmi_scan(address, data, op)
        await self._idle_to_settle_bound()
        return captured

    async def _idle_to_settle_bound(self) -> None:
        await self._idle(self.settle_tck - CAPTURE_MIN_TCK)

    async def _clear_status(self, cfg: DtpJtag2AxiTargetCfg, method: str) -> None:
        """Clear the sticky status, and leave the DMI instruction loaded."""
        if method == CLEAR_WITH_OP:
            await self._dmi_scan(0, 0, DtpDmiOp.CLEAR)
            return
        await self._load_instruction(int(cfg.dtmcs_instr))
        await self.jtag.shift_dr(DTMCS_DMIRESET, DTMCS_LEN, back_to_rti=True)
        await self._load_instruction(int(cfg.dmi_instr))
