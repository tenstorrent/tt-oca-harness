# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG access to the SMC debug module in test mode, with the SMC STAP open or disabled.

The build sets the two test-mode reset bypasses of the SMU. With ``SMC_DM_TEST_RST_BYPASS_ENABLE``,
``scan_rst_ni`` is the reset of the SMC debug module while ``test_en_i`` is 1. The module then
leaves reset although CPU_CTRL RESET_CTRL bit 24 is 0.
The SMC STAP disable of the SEP lifecycle controller is then the only control between JTAG and the
debug module interface (DMI). The eFuse image of the test selects one of two cases:

* STAP open: a DMI write sets dmactive, and dmcontrol and dmstatus read back over JTAG.
* STAP disabled (SYS_DIS CHIPLET_DBG): the same scans leave dmactive at 0, the host TMS and
  the TDO enable of the SMC STAP stay parked, and the data register is only the PTAP 3DCR and the
  SIB bits long.

With ``JTAG_TEST_RST_BYPASS_ENABLE``, a TMS reset of the primary TAP keeps its instruction while
``test_en_i`` is 1. In functional mode the same TMS reset loads IDCODE.

Each round enters test mode under ``scan_rst_ni`` and TRST low, releases both, and uses JTAG. It
then returns to functional mode, where RESET_CTRL holds the debug module again. With the STAP open, the
last step writes RESET_CTRL bit 24 to 1 and back to 0 over JTAG2AXI in functional mode, so the
debug reset must follow both levels of the functional input of the multiplexer. While the bit is 1,
``scan_rst_ni`` goes low once, and the debug reset must stay at 1.

Overlap: ``scan_rst_ni`` falls in the middle of the last DMI scan of each round, and ``_observe``
counts the TCK edges of that scan while ``scan_rst_ni`` is low. The low level also returns the STAP
disable to its closed reset value.
Random: the length of each reset phase, the TCK cycle at which ``scan_rst_ni`` falls, the number of
access attempts, the hart selection, the TCK count of the TAP resets in a round, and the marker of
each scan that measures a register.
Traffic: in the rounds the next scan starts on the next TCK. Only a DMI access waits, for the idle
TCK count that the debug transport module needs. The last step also waits for the JTAG2AXI gate and
for each RESET_CTRL write to settle.
Background check: ``_observe`` grades the reset multiplexer and the parked pins at every
``clk_ref_i`` edge after the two scans before test mode.

Sources: hw/sys/smc/doc/clk_rst.adoc (Debug-Module Reset in Test Mode), hw/sys/smc/doc/cpu.adoc
(Debug Module Configuration), hw/ip/jtag/jtag_stap/doc/architecture.adoc,
hw/sys/sep/doc/lifecycle_controller.adoc and doc/integrator/src/smu-composition.adoc (the rule for
a change of ``test_en_i``).
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass

import cocotb
from cocotb.task import Task
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, SimTimeoutError, with_timeout
from ocah_jtag_vip import OcahJtagState
from ocah_lib import OcahKnobs

from seq_lib.smu_boundary_regs import SMU_SEP_STAP_ORDER
from seq_lib.smu_dtp_sep_dm_dmi_test_seq import (
    DMCONTROL_ADDR,
    DMCONTROL_DMACTIVE,
    DMI_OP_READ,
    DMI_OP_WRITE,
    DMI_STATUS_OK,
    DMSTATUS_ADDR,
)
from seq_lib.smu_dtp_smc_dm_dmi_test_seq import (
    CONFIG_HOLD_CLEAR,
    DMSTATUS_VERSION_MASK,
    DMSTATUS_VERSION_SPEC_0_13,
    FABRIC_OP_OKAY,
    GATE_POLL_CLK,
    GATE_POLL_LIMIT,
    PTAP_3DCR_SELECT,
    RESET_CTRL_ADDR,
    RESET_DEBUG_BIT,
    RESET_DEBUG_HELD,
    RESET_DEBUG_RELEASED,
    SIBS_BEFORE_SMC,
    SIBS_FROM_SMC,
    smu_dtp_smc_dm_dmi_test_seq,
)
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    DTP_IR_TAP_3DCR,
    J2A_OP_READ,
    J2A_OP_WRITE,
    PTAP_3DCR_WIDTH,
    SMC_DBG_AXSIZE_8B,
    make_smu_jtag_tap,
    ptap_3dcr_value,
    require_jtag_tdo_resolved,
)
from seq_lib.smu_lc_export_seq import (
    FEAT_CTRL_ALL_ENABLED,
    SENSE_DONE_BOUND_CYCLES,
    STAP_TMS_PARKED,
)

LOOPS_KNOB = "SMU_SMC_DM_TEST_RST_BYPASS_TEST_LOOPS"
OVERLAP_NEGATIVE_KNOB = "SMU_OVERLAP_NEGATIVE"
#: Two rounds cover the entry to test mode, the exit, and a second entry. More rounds cost much run
#: time on the full SMU model, so the knob asks for them.
DEFAULT_ROUNDS = 2

#: hw/sys/smc/doc/cpu.adoc, SMC Debug Module capability readbacks: dtmcs.abits.
DMI_ABITS = 7
#: hw/sys/sep/doc/lifecycle_controller.adoc, Disable vector bit table: CHIPLET_DBG is bit 1.
FEAT_CTRL_CHIPLET_DBG_CLOSED = FEAT_CTRL_ALL_ENABLED & ~(1 << 1)
#: RISC-V External Debug Support 0.13, dmcontrol: hartsello starts at bit 16. The SMC cluster has
#: harts 0 to 3.
DMCONTROL_HARTSELLO_LSB = 16
SMC_HART_COUNT = 4

#: hw/sys/smc/doc/cpu.adoc, SMC debug transport module: the IDCODE instruction and its register.
#: The length scan uses this instruction. When the SMC TAP is not in the chain, its upper bits land
#: in the SIBs, and a 1 there opens a SIB and adds 3 bits to the chain.
SMC_TAP_IR_IDCODE = 0x01
SMC_TAP_IDCODE_WIDTH = 32
#: hw/ip/jtag/jtag_ptap/doc/architecture.adoc: the IDCODE register of the primary TAP.
PTAP_IDCODE_WIDTH = 32
#: Bits of the random marker that measures the length of the data register.
CHAIN_MARKER_BITS = 24
#: Data register length with the SMC STAP closed: PTAP 3DCR and one SIB bit per STAP.
CLOSED_CHAIN_BITS = PTAP_3DCR_WIDTH + len(SMU_SEP_STAP_ORDER)
#: Data register length with the SMC STAP selected and the SMC TAP on IDCODE.
OPEN_CHAIN_BITS = PTAP_3DCR_WIDTH + SIBS_BEFORE_SMC + SMC_TAP_IDCODE_WIDTH + SIBS_FROM_SMC

#: Bound of a join. The longest joined task is one IR scan and one DR scan with its idle cycles,
#: about 100 TCK.
JOIN_BOUND_TCK = 400
RESET_RELEASE_BOUND_CYCLES = 2000
#: Cycles from the end of a RESET_CTRL write to the sample of the debug reset.
RESET_CTRL_SETTLE_CYCLES = 16
FUNCTIONAL_SCAN_RESET_CYCLES = 8
RESET_RELEASE_PINS = ("rst_cold_n_o", "rst_primary_smc_clk_n_o", "rst_primary_periph_clk_no")

MODE_FUNCTIONAL = "functional"
MODE_SCAN_RESET = "test mode, scan_rst_ni low"
MODE_TEST = "test mode, scan_rst_ni high"
MODES = (MODE_FUNCTIONAL, MODE_SCAN_RESET, MODE_TEST)
VIOLATION_LOG_LIMIT = 5

CHK_MUX = "CHK-SMC-DM-TEST-RST-MUX"
CHK_LANE = "CHK-SMC-DM-TEST-RST-LANE"
CHK_GATE = "CHK-SMC-DM-TEST-RST-GATE"
CHK_CHAIN = "CHK-SMC-DM-TEST-RST-CHAIN"
CHK_ACCESS = "CHK-SMC-DM-TEST-RST-ACCESS"
CHK_IDCODE = "CHK-SMC-DM-TEST-RST-IDCODE"
CHK_TAP = "CHK-DTP-TAP-TEST-RST-TLR"
CHK_OVERLAP = "CHK-OVERLAP-JTAG-SCAN-RST"
SEQUENCE_CHECKS = (
    CHK_MUX,
    CHK_LANE,
    CHK_GATE,
    CHK_CHAIN,
    CHK_ACCESS,
    CHK_IDCODE,
    CHK_TAP,
    CHK_OVERLAP,
)


@dataclass(frozen=True)
class RoundPlan:
    """The random choices of one pass through test mode.

    Cycle counts are in ``clk_ref_i``, except the two in TCK.
    """

    enter_setup_cycles: int
    enter_hold_cycles: int
    reset_tck_cycles: int
    interrupt_tck_cycles: int
    exit_setup_cycles: int
    exit_hold_cycles: int
    harts: tuple[int, ...]

    @classmethod
    def draw(cls, rng: random.Random) -> RoundPlan:
        """Draw one round from the seeded stream of the test."""
        attempts = rng.randint(1, 3)
        return cls(
            enter_setup_cycles=rng.randint(1, 16),
            enter_hold_cycles=rng.randint(4, 40),
            reset_tck_cycles=rng.randint(5, 24),
            # The scan has 47 Shift-DR cycles after 3 cycles from Run-Test/Idle.
            interrupt_tck_cycles=rng.randint(4, 44),
            exit_setup_cycles=rng.randint(1, 16),
            exit_hold_cycles=rng.randint(4, 40),
            harts=tuple(rng.randrange(SMC_HART_COUNT) for _ in range(attempts)),
        )


class smu_smc_dm_test_rst_bypass_test_seq(smu_dtp_smc_dm_dmi_test_seq):
    """SMC debug module in test mode, reached or not reached through the SMC STAP."""

    check_order = SEQUENCE_CHECKS

    def __init__(self, test, *, is_stap_disabled: bool) -> None:
        super().__init__(test)
        self.is_stap_disabled = is_stap_disabled
        self.abits = DMI_ABITS
        self.is_overlap_negative = OcahKnobs.is_set(OVERLAP_NEGATIVE_KNOB)
        rounds = OcahKnobs.get_int_min(LOOPS_KNOB, DEFAULT_ROUNDS, 1)
        self.rng = random.Random(test.random_seed())
        self.plans = [RoundPlan.draw(self.rng) for _ in range(rounds)]
        self.steps = ("START",)
        for index in range(rounds):
            self.steps += (f"ENTER{index}", f"ACCESS{index}", f"EXIT{index}")
        if not is_stap_disabled:
            self.steps += ("RELEASE",)
        self.steps += ("FINISH",)
        self.site_kinds = {
            "sense": rounds,
            "reset_release": rounds * len(RESET_RELEASE_PINS),
            # The interrupted scan of each round, and the background check.
            "join": rounds + 1,
        }
        if not is_stap_disabled:
            dmi_accesses_per_attempt = 4
            attempts = sum(len(plan.harts) for plan in self.plans)
            self.site_kinds["dmi_retry"] = dmi_accesses_per_attempt * attempts
            # The JTAG2AXI gate, then one read and two writes of RESET_CTRL.
            self.site_kinds["gate"] = 1
            self.site_kinds["op_capture"] = 3
        self.legs: dict[str, list[tuple[str, object, object]]] = {}
        self.samples: Counter[str] = Counter()
        self.closed_samples = 0
        self.closed_test_mode_tcks = 0
        self.interrupted_scan_tcks = 0
        self.mux_errors: list[str] = []
        self.gate_errors: list[str] = []

    def _leg(self, chk: str, name: str, observed, expected) -> None:
        self.legs.setdefault(chk, []).append((name, observed, expected))

    # ---- background check --------------------------------------------------------------------

    def _mode(self) -> str:
        if not self._pin("tb_test_en"):
            return MODE_FUNCTIONAL
        return MODE_SCAN_RESET if self._pin("tb_scan_rst_assert") else MODE_TEST

    async def _observe(self) -> None:
        """Grade the debug reset and the parked STAP pins at every ``clk_ref_i`` edge."""
        previous_tck = self._pin("tb_stap_smc_tck")
        while not self.monitor_stop:
            await RisingEdge(self.dut.clk_ref_i)
            mode = self._mode()
            self.samples[mode] += 1
            self._grade_reset(mode)
            tck = self._pin("tb_stap_smc_tck")
            is_tck_edge = tck == 1 and previous_tck == 0
            previous_tck = tck
            is_scanning = is_tck_edge and self._pin("jtag_trst") == 1
            self.interrupted_scan_tcks += is_scanning and mode == MODE_SCAN_RESET
            if self._pin("lcc_dbg_disable_stap_smc_o"):
                self.closed_samples += 1
                self.closed_test_mode_tcks += is_scanning and mode == MODE_TEST
                self._grade_parked(mode)

    def _grade_reset(self, mode: str) -> None:
        expected = {
            MODE_FUNCTIONAL: self._pin("obs_smc_debug_reset_ctrl_o"),
            MODE_SCAN_RESET: 0,
            MODE_TEST: 1,
        }[mode]
        observed = self._pin("obs_smc_cpu_debug_reset_n_o")
        if observed != expected:
            self.mux_errors.append(
                f"@{self._now()}ns {mode}: debug reset_n={observed} want={expected}"
            )

    def _grade_parked(self, mode: str) -> None:
        observed = (
            self._pin("tb_stap_smc_tms"),
            self._pin("tb_stap_smc_tdo_oen"),
            self._pin("obs_smc_dmactive_o"),
        )
        expected = (STAP_TMS_PARKED, 0, 0)
        if observed != expected:
            self.gate_errors.append(
                f"@{self._now()}ns {mode}: STAP disabled, (tms, tdo_oen, dmactive)={observed} "
                f"want={expected}"
            )

    # ---- pins and TAP ------------------------------------------------------------------------

    async def _set_pin(self, name: str, value: int) -> None:
        """Change a test-mode pin half a ``clk_ref_i`` period away from the sample edge."""
        await FallingEdge(self.dut.clk_ref_i)
        getattr(self.dut, name).value = value

    async def _set_test_mode(self, value: int) -> None:
        """Change ``test_en_i`` in the middle of a TRST pulse, with ``scan_rst_ni`` held low.

        Each reset multiplexer needs settled inputs when its select changes. TCK runs before and
        after the change, so neither TRST edge is in the time step of the change.
        """
        await self.jtag.assert_trst(tck_cycles=1)
        await self._set_pin("tb_test_en", value)
        await self.jtag.step_tms(1)
        await self.jtag.release_trst(tck_cycles=1)

    async def _restart_tap(self, cycles: int) -> None:
        """Reset the primary TAP with TRST, which resets it in every mode."""
        await self.jtag.reset_tap(cycles)
        self.selected = False
        self.ir_key = None

    async def _check_idcode(self, label: str, reset_tck_cycles: int) -> None:
        """An IDCODE scan with no STAP selected shows that the primary TAP answers."""
        await self._restart_tap(reset_tck_cycles)
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        idcode = await self.jtag.read_idcode()
        require_jtag_tdo_resolved(f"IDCODE {label}")
        self.scans += 1
        self._log(f"SCAN {self.scans} IDCODE {label} out=0x{idcode:08x}")
        self._leg(CHK_IDCODE, f"IDCODE {label}", idcode, DTP_DEFAULT_IDCODE)

    async def _check_tms_reset(
        self, label: str, reset_tck_cycles: int, *, keeps_instruction: bool
    ) -> None:
        """Load BYPASS, reset the TAP with TMS alone, and scan the register that is selected.

        BYPASS is one bit, so it returns the marker one TCK late. After a reset that loads
        IDCODE, the scan returns the IDCODE.
        """
        await self._restart_tap(reset_tck_cycles)
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        await self.jtag.bypass()
        for _ in range(reset_tck_cycles):
            await self.jtag.step_tms(1)
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        marker = self.rng.getrandbits(PTAP_IDCODE_WIDTH)
        captured = await self.jtag.shift_dr(marker, PTAP_IDCODE_WIDTH, back_to_rti=True)
        require_jtag_tdo_resolved(f"TMS reset {label}")
        self.scans += 1
        expected = DTP_DEFAULT_IDCODE
        if keeps_instruction:
            expected = (marker << 1) & ((1 << PTAP_IDCODE_WIDTH) - 1)
        self._log(
            f"SCAN {self.scans} after a TMS reset {label} in=0x{marker:08x} out=0x{captured:08x}"
        )
        self._leg(CHK_TAP, f"scan after a TMS reset {label}", captured, expected)

    async def _wait_pin(
        self, kind: str, name: str, clock, *, bound: int, label: str, level: int = 1
    ) -> None:
        for used in range(bound + 1):
            value = getattr(self.dut, name).value
            if value.is_resolvable and int(value) == level:
                self._site(kind, label, bound, "cycles", used, f"{name}={level}", False)
                return
            await RisingEdge(clock)
        self._site(kind, label, bound, "cycles", bound, f"{name}={value}", True)

    async def _join(self, task: Task, label: str) -> None:
        """Wait for a parallel task inside a bound, and record the wait."""
        bound_ns = JOIN_BOUND_TCK * self.cfg.jtag_period_ns
        start_ns = self._now()
        try:
            await with_timeout(task, bound_ns, "ns")
        except SimTimeoutError:
            self._site("join", label, bound_ns, "ns", bound_ns, "task running", True)
        else:
            used_ns = round(self._now() - start_ns)
            self._site("join", label, bound_ns, "ns", used_ns, "task done", False)

    # ---- JTAG access to the debug module -----------------------------------------------------

    def _dmcontrol(self, hart: int) -> int:
        return (hart << DMCONTROL_HARTSELLO_LSB) | DMCONTROL_DMACTIVE

    async def _send_dmi(self, addr: int, data: int, op: int, label: str) -> None:
        """Shift one DMI request as if the SMC STAP is selected, and do not read a response."""
        await self._dr(
            DTP_IR_TAP_3DCR,
            ptap_3dcr_value(config_hold=CONFIG_HOLD_CLEAR, select=PTAP_3DCR_SELECT),
            PTAP_3DCR_WIDTH,
            label,
            smc_reg=self._dmi_request(addr, data, op),
            idle=self.idle,
        )

    async def _chain_lengths(self) -> list[int]:
        """Every data register length that fits the delay of a random marker from TDI to TDO."""
        await self._ir(DTP_IR_TAP_3DCR, SMC_TAP_IR_IDCODE, "length scan")
        marker = self.rng.getrandbits(CHAIN_MARKER_BITS) | 1
        ptap = ptap_3dcr_value(config_hold=CONFIG_HOLD_CLEAR, select=PTAP_3DCR_SELECT)
        ptap_scan, _ = self._network_scan(ptap, PTAP_3DCR_WIDTH, 0, SMC_TAP_IDCODE_WIDTH)
        width = OPEN_CHAIN_BITS + CHAIN_MARKER_BITS
        word = (ptap_scan << CHAIN_MARKER_BITS) | marker
        captured = await self.jtag.shift_dr(word, width, back_to_rti=True)
        require_jtag_tdo_resolved("length scan")
        self.scans += 1
        mask = (1 << CHAIN_MARKER_BITS) - 1
        lengths = [
            bits for bits in range(OPEN_CHAIN_BITS + 1) if (captured >> bits) & mask == marker
        ]
        self._log(
            f"SCAN {self.scans} DR length w={width} marker=0x{marker:06x} out=0x{captured:x} "
            f"lengths={lengths}"
        )
        return lengths

    async def _attempt(self, hart: int, label: str, reset_tck_cycles: int) -> None:
        """Select the SMC STAP, measure the data register, set dmactive and select a hart."""
        await self._restart_tap(reset_tck_cycles)
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        await self._select_smc_stap()
        lengths = await self._chain_lengths()
        expected_bits = CLOSED_CHAIN_BITS if self.is_stap_disabled else OPEN_CHAIN_BITS
        self._leg(CHK_CHAIN, f"{label} data register bits", lengths, [expected_bits])
        if self.is_stap_disabled:
            await self._attempt_closed(hart, label)
        else:
            await self._attempt_open(hart, label)

    async def _attempt_closed(self, hart: int, label: str) -> None:
        await self._send_dmi(DMCONTROL_ADDR, DMCONTROL_DMACTIVE, DMI_OP_WRITE, f"{label}_active")
        await self._send_dmi(DMCONTROL_ADDR, self._dmcontrol(hart), DMI_OP_WRITE, f"{label}_hart")
        await ClockCycles(self.dut.clk_smu_i, self.idle)
        self._leg(CHK_ACCESS, f"{label} dmactive", self._pin("obs_smc_dmactive_o"), 0)
        self._leg(
            CHK_ACCESS,
            f"{label} debug module out of reset",
            self._pin("obs_smc_cpu_debug_reset_n_o"),
            1,
        )
        self._check_reset_ctrl_held(label)

    async def _attempt_open(self, hart: int, label: str) -> None:
        # The debug module holds the other dmcontrol fields at reset while dmactive is 0.
        await self._dmi_op(
            DMCONTROL_ADDR, DMCONTROL_DMACTIVE, DMI_OP_WRITE, f"{label}_active", measure=True
        )
        written = self._dmcontrol(hart)
        await self._dmi_op(DMCONTROL_ADDR, written, DMI_OP_WRITE, f"{label}_hart", measure=True)
        dmcontrol = await self._dmi_op(
            DMCONTROL_ADDR, 0, DMI_OP_READ, f"{label}_dmcontrol", measure=True
        )
        dmstatus, status = await self._dmi_op(
            DMSTATUS_ADDR, 0, DMI_OP_READ, f"{label}_dmstatus", measure=True
        )
        self._leg(CHK_ACCESS, f"{label} dmcontrol, op", dmcontrol, (written, DMI_STATUS_OK))
        self._leg(
            CHK_ACCESS,
            f"{label} dmstatus version, op",
            (dmstatus & DMSTATUS_VERSION_MASK, status),
            (DMSTATUS_VERSION_SPEC_0_13, DMI_STATUS_OK),
        )
        self._leg(CHK_ACCESS, f"{label} dmactive", self._pin("obs_smc_dmactive_o"), 1)
        self._check_reset_ctrl_held(label)

    def _check_reset_ctrl_held(self, label: str) -> None:
        """RESET_CTRL still asks for reset, so only ``scan_rst_ni`` released the module."""
        self._leg(
            CHK_ACCESS,
            f"{label} RESET_CTRL output",
            self._pin("obs_smc_debug_reset_ctrl_o"),
            RESET_DEBUG_HELD,
        )

    # ---- steps -------------------------------------------------------------------------------

    async def run(self) -> None:
        """Run every round, and report every checker once."""
        try:
            await self._run_rounds()
        except AssertionError:
            # An expired wait ends the rounds. The checkers then grade what the run recorded.
            await self._finish()
            raise
        await self._finish()

    async def _run_rounds(self) -> None:
        """Run every round with the background check."""
        try:
            await self._start()
            monitor = cocotb.start_soon(self._observe())
            for index, plan in enumerate(self.plans):
                self._log(f"PLAN round {index}: {plan}")
                await self._enter_test_mode(index, plan)
                await self._access(index, plan)
                await self._exit_test_mode(index, plan)
            if not self.is_stap_disabled:
                await self._release_by_reset_ctrl()
            self.monitor_stop = True
            await self._join(monitor, "background check")
        finally:
            self.monitor_stop = True

    async def _start(self) -> None:
        await self._mark("START", "functional mode, primary TAP reset and IDCODE")
        self.jtag = make_smu_jtag_tap(self.dut, self.cfg.jtag_period_ns)
        reset_tck_cycles = self.plans[0].reset_tck_cycles
        await self._check_idcode("before test mode", reset_tck_cycles)
        await self._check_tms_reset("before test mode", reset_tck_cycles, keeps_instruction=False)

    async def _enter_test_mode(self, index: int, plan: RoundPlan) -> None:
        await self._mark(f"ENTER{index}", "test mode under scan_rst_ni low, then the eFuse sense")
        await self._set_pin("tb_scan_rst_assert", 1)
        await ClockCycles(self.dut.clk_ref_i, plan.enter_setup_cycles)
        await self._set_test_mode(1)
        await ClockCycles(self.dut.clk_ref_i, plan.enter_hold_cycles)
        await self._set_pin("tb_scan_rst_assert", 0)
        await self._wait_pin(
            "sense",
            "sep_fuse_sense_done_o",
            self.dut.clk_smu_i,
            bound=SENSE_DONE_BOUND_CYCLES,
            label=f"sense{index}",
        )
        label = f"in test mode, round {index}"
        await self._check_idcode(label, plan.reset_tck_cycles)
        await self._check_tms_reset(label, plan.reset_tck_cycles, keeps_instruction=True)

    async def _access(self, index: int, plan: RoundPlan) -> None:
        await self._mark(f"ACCESS{index}", "SMC STAP select and dmactive after the sense")
        await RisingEdge(self.dut.clk_smu_i)
        feature_control = FEAT_CTRL_ALL_ENABLED
        if self.is_stap_disabled:
            feature_control = FEAT_CTRL_CHIPLET_DBG_CLOSED
        self._leg(
            CHK_LANE,
            f"round {index} lcc_feat_ctrl_o, SMC STAP disable",
            (self._pin("lcc_feat_ctrl_o"), self._pin("lcc_dbg_disable_stap_smc_o")),
            (feature_control, int(self.is_stap_disabled)),
        )
        for number, hart in enumerate(plan.harts):
            await self._attempt(hart, f"r{index}a{number}", plan.reset_tck_cycles)

    async def _exit_test_mode(self, index: int, plan: RoundPlan) -> None:
        await self._mark(f"EXIT{index}", "scan_rst_ni low during a DMI scan, then functional mode")
        tcks_before = self.interrupted_scan_tcks
        scan = cocotb.start_soon(
            self._send_dmi(
                DMCONTROL_ADDR,
                self._dmcontrol(plan.harts[-1]),
                DMI_OP_WRITE,
                f"exit{index}_interrupted",
            )
        )
        if self.is_overlap_negative:
            await self._join(scan, f"exit{index}_scan")
            await self._set_pin("tb_scan_rst_assert", 1)
        else:
            await ClockCycles(self.dut.jtag_tck, plan.interrupt_tck_cycles)
            await self._set_pin("tb_scan_rst_assert", 1)
            await self._join(scan, f"exit{index}_scan")
        await ClockCycles(self.dut.clk_ref_i, plan.exit_setup_cycles)
        self._leg(
            CHK_OVERLAP,
            f"round {index} TCK edges of a scan while scan_rst_ni is low",
            self.interrupted_scan_tcks > tcks_before,
            True,
        )
        self._leg(
            CHK_LANE,
            f"round {index} SMC STAP disable while scan_rst_ni is low",
            self._pin("lcc_dbg_disable_stap_smc_o"),
            1,
        )
        await self._set_test_mode(0)
        await ClockCycles(self.dut.clk_ref_i, plan.exit_hold_cycles)
        await self._set_pin("tb_scan_rst_assert", 0)
        for pin in RESET_RELEASE_PINS:
            await self._wait_pin(
                "reset_release",
                pin,
                self.dut.clk_ref_i,
                bound=RESET_RELEASE_BOUND_CYCLES,
                label=f"exit{index}_{pin}",
            )
        label = f"after round {index}"
        await self._check_idcode(label, plan.reset_tck_cycles)
        await self._check_tms_reset(label, plan.reset_tck_cycles, keeps_instruction=False)
        self._leg(
            CHK_MUX,
            f"round {index} functional debug reset_n, dmactive",
            (self._pin("obs_smc_cpu_debug_reset_n_o"), self._pin("obs_smc_dmactive_o")),
            (0, 0),
        )

    async def _release_by_reset_ctrl(self) -> None:
        """Functional mode: the debug reset follows RESET_CTRL bit 24 to 1 and back to 0."""
        await self._mark("RELEASE", "RESET_CTRL bit 24 to 1 and back to 0 in functional mode")
        await self._wait_pin(
            "gate",
            "tb_smc_jtag2axi_security_disable",
            self.dut.clk_smu_i,
            bound=GATE_POLL_LIMIT * GATE_POLL_CLK,
            label="JTAG2AXI gate",
            level=0,
        )
        status, word, _ = await self._fabric(
            J2A_OP_READ, RESET_CTRL_ADDR, 0, SMC_DBG_AXSIZE_8B, "reset_ctrl_rd"
        )
        self._leg(CHK_MUX, "RESET_CTRL read op", status, FABRIC_OP_OKAY)
        held = word & ~(1 << RESET_DEBUG_BIT)
        for level in (RESET_DEBUG_RELEASED, RESET_DEBUG_HELD):
            status, _, _ = await self._fabric(
                J2A_OP_WRITE,
                RESET_CTRL_ADDR,
                held | (level << RESET_DEBUG_BIT),
                SMC_DBG_AXSIZE_8B,
                f"reset_ctrl_wr{level}",
            )
            await ClockCycles(self.dut.clk_smu_i, RESET_CTRL_SETTLE_CYCLES)
            self._leg(
                CHK_MUX,
                f"functional mode, RESET_CTRL bit 24 written {level}: op, RESET_CTRL output, "
                "debug reset_n",
                (
                    status,
                    self._pin("obs_smc_debug_reset_ctrl_o"),
                    self._pin("obs_smc_cpu_debug_reset_n_o"),
                ),
                (FABRIC_OP_OKAY, level, level),
            )
            if level == RESET_DEBUG_RELEASED:
                await self._pulse_scan_reset_in_functional_mode()

    async def _pulse_scan_reset_in_functional_mode(self) -> None:
        """``scan_rst_ni`` is not a source of the debug reset while ``test_en_i`` is 0."""
        await self._set_pin("tb_scan_rst_assert", 1)
        await ClockCycles(self.dut.clk_ref_i, FUNCTIONAL_SCAN_RESET_CYCLES)
        self._leg(
            CHK_MUX,
            "functional mode, RESET_CTRL bit 24 at 1, scan_rst_ni low: debug reset_n",
            self._pin("obs_smc_cpu_debug_reset_n_o"),
            RESET_DEBUG_RELEASED,
        )
        await self._set_pin("tb_scan_rst_assert", 0)

    # ---- end-of-run checks -------------------------------------------------------------------

    def _queue_checks(self) -> None:
        for error in (self.mux_errors + self.gate_errors)[:VIOLATION_LOG_LIMIT]:
            self._log(f"VIOLATION {error}")
        self._leg(CHK_MUX, "samples with a wrong debug reset", len(self.mux_errors), 0)
        self._leg(
            CHK_MUX,
            "every mode sampled",
            {mode: self.samples[mode] > 0 for mode in MODES},
            dict.fromkeys(MODES, True),
        )
        self._leg(CHK_GATE, "samples with an active disabled STAP", len(self.gate_errors), 0)
        if self.is_stap_disabled:
            self._leg(
                CHK_GATE,
                "TCK edges in test mode, scan_rst_ni high, with the STAP disabled",
                self.closed_test_mode_tcks > 0,
                True,
            )
        self._log(
            f"OBSERVATION samples={dict(self.samples)} closed_samples={self.closed_samples} "
            f"closed_test_mode_tcks={self.closed_test_mode_tcks} "
            f"interrupted_scan_tcks={self.interrupted_scan_tcks}"
        )
        for chk in self.check_order:
            legs = self.legs.get(chk, [("compares recorded", 0, "at least 1")])
            proof = "; ".join(f"{name}={got} want={want}" for name, got, want in legs)
            self._check(chk, proof, legs)
