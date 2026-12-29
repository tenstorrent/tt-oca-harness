# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for dtp_jtag_test_rst_bypass_test.

The build sets ``JTAG_TEST_RST_BYPASS_ENABLE``. While ``test_en_i`` is 1, TRST
AND the power-on reset drives the TAP resets ``rst_n`` and ``chrst_n``, and
Test-Logic-Reset by TMS resets no TAP register. The sequence checks:

1. In functional mode, a TMS reset pulls both resets low and loads IDCODE.
2. In test mode, a TMS reset leaves both resets high and keeps the instruction,
   and the next DR scan runs under that instruction. A TRST pulse, a power-on
   reset pulse, or both overlapped, load IDCODE.
3. In test mode, each scan-side debug disable keeps its STAP and its SIB closed:
   for a new request to open it, and for a TMS reset that keeps the stored
   select.
4. Back in functional mode, step 1 passes again.

``test_en_i`` changes only while TRST is 0.

Overlap: in step 2, TRST and the power-on reset overlap with drawn offsets and
holds; ``trst_por_overlap_count`` in ``tb_top`` counts them. The other steps
are serial: one TAP takes one TMS bit per TCK, and each step starts from the
TAP state that the step before it left.
Random: the instruction order, the persistence, the start state of each reset,
the reset kind, its offsets and holds, the DR scan data and width, the
multi-hot disable masks, the instrument values and the markers.
Traffic: each scan waits for the scan before it, because the TAP has one
serial port.
"""

from __future__ import annotations

import random

import cocotb
from cocotb.triggers import SimTimeoutError, Timer, with_timeout
from env.dtp_dbg_disable import STAP_DISABLE, full_dbg_disable
from env.dtp_fcov import DtpDbgDisableFcov
from env.dtp_ijtag_sib_model import IJTAG_OBSERVE_SCAN_WIDTH, SCAN_MARKER_WIDTH
from env.dtp_stap_3dcr_model import STAP_ORDER
from env.dtp_types import RESET_COUNT_CHECK_ID, DtpJtagInstr, DtpScanCtrlExpect
from ocah_jtag_vip import OcahJtagState
from ocah_lib import OcahKnobs

from .dtp_jtag_base_test_seq import BSR_SCAN_CTRL, NON_IDCODE_PRELOADS
from .dtp_scan_dbg_disable_matrix_test_seq import (
    SCAN_FIELDS,
    dtp_scan_dbg_disable_matrix_test_seq,
)

INSTRUCTION_CHECK_ID = "CHK-TEST-RST-IR"
RESET_PIN_CHECK_ID = "CHK-TEST-RST-PINS"
OVERLAP_CHECK_ID = "CHK-OVERLAP-TRST-POR"

# The two TAP resets, on the boundary-scan host scan control output.
TAP_RESETS: tuple[str, ...] = ("jtag_bsr_rst_n", "jtag_bsr_chrst_n")

# The instructions a TMS reset must keep, and what each does to the
# boundary-scan select during a DR scan.
KEPT_INSTRUCTIONS: dict[DtpJtagInstr, DtpScanCtrlExpect] = {
    DtpJtagInstr.BYPASS_00: DtpScanCtrlExpect.UNSELECTED,
    DtpJtagInstr.BYPASS_3F: DtpScanCtrlExpect.UNSELECTED,
    DtpJtagInstr.SAMPLE_PRELOAD: DtpScanCtrlExpect.SELECTED,
    DtpJtagInstr.EXTEST: DtpScanCtrlExpect.SELECTED,
    DtpJtagInstr.CLAMP: DtpScanCtrlExpect.UNSELECTED,
    DtpJtagInstr.HIGHZ: DtpScanCtrlExpect.UNSELECTED,
}

# The states a TMS reset starts from. The TMS=1 path from an IR-column state
# passes Update-IR, which loads another instruction.
TMS_RESET_START_STATES: tuple[OcahJtagState, ...] = (
    OcahJtagState.TEST_LOGIC_RESET,
    OcahJtagState.RUN_TEST_IDLE,
    OcahJtagState.SELECT_DR_SCAN,
    OcahJtagState.CAPTURE_DR,
    OcahJtagState.SHIFT_DR,
    OcahJtagState.EXIT1_DR,
    OcahJtagState.PAUSE_DR,
    OcahJtagState.EXIT2_DR,
    OcahJtagState.UPDATE_DR,
    OcahJtagState.SELECT_IR_SCAN,
)

HARD_RESETS: tuple[str, ...] = ("trst", "power_on_reset", "both")

# Offsets and holds of the two overlapped resets, in TCK periods. Every offset
# is smaller than every hold, so the two low phases always overlap.
RESET_OFFSET_TCK = (0, 3)
RESET_HOLD_TCK = (4, 8)
RESET_JOIN_TCK = 4 * (RESET_OFFSET_TCK[1] + RESET_HOLD_TCK[1])


class dtp_jtag_test_rst_bypass_test_seq(dtp_scan_dbg_disable_matrix_test_seq):
    """Run the TAP reset bypass of test mode, with the debug-disable rows under it."""

    def __init__(
        self,
        name: str = "dtp_jtag_test_rst_bypass_test_seq",
        *,
        instruction_rounds: int = 2,
        **kwargs,
    ) -> None:
        super().__init__(name, **kwargs)
        self.instruction_rounds = instruction_rounds
        self.fcov = DtpDbgDisableFcov("test_rst_bypass", SCAN_FIELDS)

    # --- test mode ---------------------------------------------------------------
    async def set_test_mode(self, enable: bool) -> None:
        """Change ``test_en_i`` in the middle of a TRST pulse.

        The reset multiplexers need both inputs at the same level when their
        select changes, and TRST holds both at 0. TCK runs before and after the
        change, so neither TRST edge is in the time step of the change.
        """
        await self.assert_trst(cycles=2)
        self.cfg.tb_if.handle("test_en").value = int(enable)
        await self.tms_step(1)
        await self.deassert_trst(cycles=1)
        self.record_tap_state(OcahJtagState.TEST_LOGIC_RESET)
        self._require_tap_checker().sync_state(OcahJtagState.TEST_LOGIC_RESET)
        self.stap_model.trst()
        self.ijtag_model.reset()

    async def tms_reset_with_window(self, rng: random.Random) -> tuple[int, dict[str, int]]:
        """TMS reset, then 1 to 3 more TCK cycles in Test-Logic-Reset, under a
        window over both TAP resets. Returns the TCK edges and the high samples."""
        window = self.start_scan_window(TAP_RESETS)
        await self.reset_tap_by_tms()
        for _ in range(rng.randint(1, 3)):
            await self.tms_expect(1)
        return window.stop()

    async def check_functional_tms_reset(self, rng: random.Random, *, context: str) -> None:
        """Functional mode: Test-Logic-Reset holds both TAP resets low and loads IDCODE."""
        await self.load_ir(rng.choice(NON_IDCODE_PRELOADS))
        start_state = rng.choice(TMS_RESET_START_STATES[1:])
        await self.goto_tap_state(start_state)
        await self.tms_reset_with_window(rng)
        for name in TAP_RESETS:
            self.family_check(
                RESET_PIN_CHECK_ID,
                f"{name} in Test-Logic-Reset",
                self._last_window.last_high[name],
                0,
                context=f"{context} start_state={start_state.name}",
            )
        await self.expect_decoded_instruction(DtpJtagInstr.IDCODE)
        await self.tms_expect(0, OcahJtagState.RUN_TEST_IDLE)

    async def check_tms_reset_keeps_instruction(
        self, instruction: DtpJtagInstr, rng: random.Random, *, context: str
    ) -> None:
        """Test mode: both TAP resets stay high through a TMS reset, and the
        loaded instruction stays. Ends in Run-Test/Idle with no IR scan."""
        edges, counts = await self.tms_reset_with_window(rng)
        for name in TAP_RESETS:
            self.family_check(
                RESET_PIN_CHECK_ID,
                f"{name} high at every TCK edge",
                counts[name],
                edges,
                context=context,
            )
        await self.check_instruction(instruction, context=f"after a TMS reset, {context}")
        await self.tms_expect(0, OcahJtagState.RUN_TEST_IDLE)

    async def check_instruction(self, instruction: DtpJtagInstr, *, context: str) -> None:
        """Record the decoded instruction that a TAP reset left."""
        item = await self.sample_observables()
        self.family_check(
            INSTRUCTION_CHECK_ID,
            "decoded instruction",
            item.decoded,
            self.decoded_mask(instruction),
            context=f"expected={instruction.name} {context}",
        )

    # --- hard resets ---------------------------------------------------------------
    async def hard_reset(self, kind: str, rng: random.Random, *, context: str) -> None:
        """Test mode: TRST, the power-on reset, or both load IDCODE, which the
        next DR scan reads with no IR scan before it."""
        if kind == "trst":
            await self.assert_trst(cycles=rng.randint(*RESET_HOLD_TCK))
            await self.deassert_trst(cycles=1)
        elif kind == "power_on_reset":
            await self.pulse_por(cycles=rng.randint(*RESET_HOLD_TCK))
        else:
            await self.overlap_trst_and_power_on_reset(rng, context=context)
        item = await self.sample_observables()
        self.check_tap_state(
            "CHK-TAP-STATE", item.result, OcahJtagState.TEST_LOGIC_RESET, context=context
        )
        self.stap_model.trst()
        self.ijtag_model.reset()
        await self.check_instruction(DtpJtagInstr.IDCODE, context=context)
        await self.tms_expect(0, OcahJtagState.RUN_TEST_IDLE)
        await self.shift_dr(rng.getrandbits(32), 32)

    async def overlap_trst_and_power_on_reset(self, rng: random.Random, *, context: str) -> None:
        """Start both resets from one point, each after a drawn offset and with a drawn hold.

        ``DTP_OVERLAP_NEGATIVE`` starts the power-on reset only after the TRST
        pulse ends, so the overlap check must fail.
        """
        tb_if = self.cfg.tb_if
        trst_offset = rng.randint(*RESET_OFFSET_TCK)
        trst_hold = rng.randint(*RESET_HOLD_TCK)
        por_offset = rng.randint(*RESET_OFFSET_TCK)
        por_hold = rng.randint(*RESET_HOLD_TCK)
        drawn = (
            f"trst_offset={trst_offset} trst_hold={trst_hold} "
            f"por_offset={por_offset} por_hold={por_hold} {context}"
        )
        overlaps_before = tb_if.sample("trst_por_overlap_count")
        resets_before = tb_if.sample("por_assert_count")
        serial = OcahKnobs.is_set("DTP_OVERLAP_NEGATIVE")
        if serial:
            self.log.warning("NEGATIVE VALIDATION: the two resets run one after the other")
            await self.pulse_trst_after(trst_offset, trst_hold)
        por_pulse = cocotb.start_soon(self.pulse_power_on_reset_after(por_offset, por_hold))
        if not serial:
            await self.pulse_trst_after(trst_offset, trst_hold)
        try:
            await with_timeout(por_pulse, RESET_JOIN_TCK * self.cfg.jtag_period_ns, "ns")
        except SimTimeoutError as error:
            raise AssertionError(
                f"TIMEOUT: the two reset pulses did not end in {RESET_JOIN_TCK} TCK periods, {drawn}"
            ) from error
        self.check_reset_counted(
            "por_assert_count", resets_before, tb_if.sample("por_assert_count"), drawn
        )
        self._require_tap_checker().expect_equal(
            OVERLAP_CHECK_ID,
            tb_if.sample("trst_por_overlap_count") - overlaps_before,
            1,
            context=f"TRST and power-on reset at 0 together {drawn}",
        )

    async def pulse_trst_after(self, offset_tck: int, hold_tck: int) -> None:
        """Hold TRST at 0 for ``hold_tck`` TCK cycles after ``offset_tck`` periods."""
        for _ in range(offset_tck):
            await Timer(self.cfg.jtag_period_ns, unit="ns")
        await self.assert_trst(cycles=hold_tck)
        await self.deassert_trst(cycles=1)

    async def pulse_power_on_reset_after(self, offset_tck: int, hold_tck: int) -> None:
        """Hold the power-on reset at 0 for ``hold_tck`` periods after ``offset_tck`` periods."""
        for _ in range(offset_tck):
            await Timer(self.cfg.jtag_period_ns, unit="ns")
        self.cfg.tb_if.por_rst_n.value = 0
        await Timer(hold_tck * self.cfg.jtag_period_ns, unit="ns")
        self.cfg.tb_if.por_rst_n.value = 1
        await Timer(self.cfg.jtag_period_ns, unit="ns")

    # --- instruction rounds ----------------------------------------------------------
    async def run_instruction_round(self, rng: random.Random, *, context: str) -> None:
        """Every kept instruction once, in a drawn order, each with a TMS reset
        and then a hard reset. Each kind of hard reset runs in every round."""
        instructions = list(KEPT_INSTRUCTIONS)
        rng.shuffle(instructions)
        repeats = len(instructions) // len(HARD_RESETS)
        hard_resets = list(HARD_RESETS) * repeats
        rng.shuffle(hard_resets)
        for instruction, kind in zip(instructions, hard_resets, strict=True):
            persistence = rng.randint(0, 1)
            start_state = rng.choice(TMS_RESET_START_STATES)
            step = (
                f"{context} ir={instruction.name} persistence={persistence} "
                f"start_state={start_state.name} hard_reset={kind}"
            )
            self.log.info("%s", step)
            if persistence:
                await self.load_ir(DtpJtagInstr.CLAMP_HOLD)
            await self.load_ir(instruction)
            await self.goto_tap_state(start_state)
            await self.check_tms_reset_keeps_instruction(instruction, rng, context=step)
            await self.check_scan_under_kept_instruction(instruction, rng, context=step)
            await self.hard_reset(kind, rng, context=step)

    async def check_scan_under_kept_instruction(
        self, instruction: DtpJtagInstr, rng: random.Random, *, context: str
    ) -> None:
        """A DR scan with no IR scan before it selects the register of ``instruction``."""
        width = rng.randint(8, 32)
        _, _, counts = await self.shift_dr_windowed(
            rng.getrandbits(width), width, self.scan_ctrl_signals(BSR_SCAN_CTRL)
        )
        self.check_scan_ctrl_counts(
            BSR_SCAN_CTRL,
            counts,
            width=width,
            mode=KEPT_INSTRUCTIONS[instruction],
            context=context,
        )

    # --- debug disables ----------------------------------------------------------------
    async def check_stap_row_after_tms_reset(
        self, mask: dict[str, int], rng: random.Random, *, context: str
    ) -> None:
        """Select all four STAPs with every gate clear, assert the mask, and
        reset by TMS. The 3DCRs and the SIB bits stay, so the disable alone
        keeps a disabled STAP from forwarding. A TRST flush then deselects the
        chain, because the iJTAG scans need TDO from the PTAP registers."""
        full = full_dbg_disable(mask)
        await self.enable_all_debug()
        await self.stap_chain_flush(context=f"{context}.flush")
        await self.stap_chain_write(
            ptap_select=1,
            ptap_config_hold=0,
            sib_en={name: 1 for name in STAP_ORDER},
            context=f"{context}.open_sibs",
        )
        await self.stap_chain_write(
            payloads={
                name: {"config_hold": 0, "stap_sel": 1, "tms_hold": 1} for name in STAP_ORDER
            },
            context=f"{context}.select_staps",
        )
        await self.set_dbg_disable_vector(mask)
        await self.check_tms_reset_keeps_instruction(DtpJtagInstr.TAP_3DCR, rng, context=context)

        watch = [signal for name in STAP_ORDER for signal in self.stap_forwarding_watch(name)]
        window = self.start_scan_window((*watch, *self.HOST_SCAN_CONTROLS))
        captured = await self.stap_chain_maintain(dbg_disable=mask, context=f"{context}.observe")
        edges, counts = self.check_scan_window(
            window,
            quiet=self.HOST_SCAN_CONTROLS if full["stap_host"] else (),
            active=() if full["stap_host"] else self.HOST_SCAN_CONTROLS,
            context=f"{context}.window",
        )
        for name in STAP_ORDER:
            self.check_stap_forwarding(
                edges,
                counts,
                stap=name,
                forwarding=not full[STAP_DISABLE[name]],
                context=f"{context}.{name}",
            )
        self.check_stap_chain_readback(captured, dbg_disable=mask, context=f"{context}.readback")
        await self.enable_all_debug()
        await self.stap_chain_flush(context=f"{context}.cleanup")

    async def check_ijtag_row_after_tms_reset(
        self, mask: dict[str, int], rng: random.Random, *, context: str
    ) -> None:
        """Open all three SIBs with every gate clear, assert the mask, and reset
        by TMS. The SIB bits stay, so the disable alone keeps a disabled SIB closed."""
        await self.check_ijtag_pattern(0b111, dbg_disable={}, context=f"{context}.open")
        await self.set_dbg_disable_vector(mask)
        await self.check_tms_reset_keeps_instruction(
            DtpJtagInstr.SELECT_IJTAG, rng, context=context
        )

        state = self.ijtag_model.state(0b111, mask)
        quiet, active = self.ijtag_window_signals(state)
        marker = rng.getrandbits(SCAN_MARKER_WIDTH) | (1 << (SCAN_MARKER_WIDTH - 1))
        window = self.start_scan_window(quiet + active)
        observed = await self.ijtag_scan(
            dbg_disable=mask,
            marker=marker,
            width=IJTAG_OBSERVE_SCAN_WIDTH,
            load_instruction=False,
            context=f"{context}.observe",
        )
        self.check_scan_window(
            window, quiet=tuple(quiet), active=tuple(active), context=f"{context}.window"
        )
        self.check_ijtag_chain_latency(
            observed, marker, state.chain_len, context=f"{context}.latency"
        )

    async def run_debug_disable_rows(self, rng: random.Random) -> int:
        """Every debug-disable row in test mode, before and after a TMS reset."""
        rows = self.build_rows()
        for idx, (label, mask) in enumerate(rows):
            self.log_iteration(idx + 1, len(rows), "row=%s mask=%s", label, mask)
            self.fcov.sample_mask({field: full_dbg_disable(mask)[field] for field in SCAN_FIELDS})
            await self.check_ijtag_row(mask, context=label)
            await self.check_stap_row(mask, context=label)
            await self.check_ijtag_row_after_tms_reset(
                mask, rng, context=f"{label}.ijtag_tms_reset"
            )
            await self.check_stap_row_after_tms_reset(mask, rng, context=f"{label}.stap_tms_reset")
        await self.enable_all_debug()
        return len(rows)

    async def body(self) -> None:
        self.log_banner("TAP reset bypass of test mode")
        # The raw TMS walks enter Shift-DR outside a scan, so the per-operation
        # monitor judges the scan lengths.
        await self.attach_family_checker(
            {
                "CHK-TAP-RESET-TLR",
                "CHK-TAP-TLR-TMS5",
                "CHK-TAP-STATE",
                "CHK-IR-DECODE",
                INSTRUCTION_CHECK_ID,
                RESET_PIN_CHECK_ID,
                OVERLAP_CHECK_ID,
                RESET_COUNT_CHECK_ID,
                "CHK-BSR-SELECT",
                "CHK-BSR-SCAN-CTRL",
                "CHK-SCAN-WIN",
                "CHK-SCAN-LEN",
                "CHK-SCAN-CHAIN",
                "CHK-SCAN-IR-LEN",
                "CHK-SCAN-DR-LEN",
            },
            use_monitor=False,
            op_scan_len=True,
        )
        rng = self.rng("test_rst_bypass")
        await self.enable_all_debug()
        await self.reset_to_tlr()

        self.log_step(1, "Functional mode: a TMS reset loads IDCODE")
        await self.check_functional_tms_reset(rng, context="before test mode")

        self.log_step(2, "Test mode: a TMS reset keeps the instruction, a hard reset loads IDCODE")
        await self.set_test_mode(True)
        for idx in range(self.instruction_rounds):
            await self.run_instruction_round(rng, context=f"round={idx}")

        self.log_step(3, "Test mode: every debug disable keeps its STAP and SIB closed")
        rows = await self.run_debug_disable_rows(rng)

        self.log_step(4, "Functional mode again: a TMS reset loads IDCODE")
        await self.set_test_mode(False)
        await self.check_functional_tms_reset(rng, context="after test mode")

        await self.finalize_family_checker()
        self.fcov.require_cells()
        self.fcov.write_artifact(seed=self.scenario_seed)
        self.log_summary(
            "TAP reset bypass of test mode",
            instruction_rounds=self.instruction_rounds,
            rows=rows,
            cells=len(self.fcov.hit_cells()),
        )
