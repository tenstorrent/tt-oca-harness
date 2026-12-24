# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_xtrig_ctm_illegal_phase_test - pin-only illegal CTM corners.

This enrolled subset uses only product TB pins:

  0. live control: lane 7 is the one lane both TB tops configure in req/ack
     mode (XTRIG_INT_CT_MODE[7].mode = MODE_POINT_TO_POINT); per the Integrator
     Guide's cross-trigger section the ack is used on a point-to-point lane and
     unused on a wire-OR or toggle lane. Requesting on lane 7 must
     therefore raise ack[7] and dropping the request must clear it, each with no
     further change while the request is stable (smu_xtrig_ack_hold) -- this is
     what makes "ack stays 0" below a measurement rather than a dead wire.
  1. req drop without ack: assert then clear dst_req on wire-OR lanes ->
     TB ack stays 0 and SMC[1:0] idle on every clk_smu_i sample (no phantom handshake)
  2. double-req: change pattern mid-req without completing four-phase ->
     new pattern visible on DTP[9:2]; SMC[1:0] never polluted, on any clk_smu_i sample
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from seq_lib.smu_tb_pins import smu_scope
from seq_lib.smu_xtrig_ack_hold import ack_changes_after_settle
from smu_base_test import smu_base_test

PAT_A = 0x25
PAT_B = 0x5A
# The req/ack lane and the ack bit that answers it.
ACK_LANE_REQ = 0x80
ACK_LANE_BIT = 0x80
# Bench bound on every pin that follows a pin: no hand-written document or RDL gives
# the total latency of the acknowledge. Each leg waits this long, and the ack must
# then hold for ACK_WINDOW cycles.
SETTLE_CYCLES = 64
ACK_WINDOW = 12


def _u8(signal, name: str) -> int:
    val = signal.value
    if not val.is_resolvable:
        raise AssertionError(f"X/Z sample on {name}: {val}")
    return int(val) & 0xFF


def _bits(signal, name: str) -> int:
    val = signal.value
    if not val.is_resolvable:
        raise AssertionError(f"X/Z sample on {name}: {val}")
    return int(val)


@pyuvm.test()
class smu_xtrig_ctm_illegal_phase_test(smu_base_test):
    """Illegal CTM: abort + double-req on product pins with a live ack control; SMC[1:0] clean."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        dut = cocotb.top
        sb = self.env.scoreboard

        await self.cfg.reset_done.wait()
        dut.xtrig_ctm_dst_req.value = 0
        dut.xtrig_ctm_src_ack.value = 0
        await ClockCycles(dut.clk_smu_i, 8)

        dtp_dst_req = smu_scope(dut).u_sep_dtp_wrap.dtp_xtrig_ctm_dst_req

        async def _settle(label: str, may_ack: int = 0, cycles: int = SETTLE_CYCLES) -> list[int]:
            """Return the ack pins on each of ``cycles`` samples; bits outside ``may_ack`` are 0.

            port_table.adoc: xtrig_ctm_dst_ack_o is "low in wire-OR and toggle mode". The SMC lanes
            [1:0] into the DTP are 0 on each sample too.
            """
            trace = []
            stray = []
            changes = []
            smc_lanes = []
            last = _u8(dut.xtrig_ctm_dst_ack, "xtrig_ctm_dst_ack")
            for cycle in range(1, cycles + 1):
                await RisingEdge(dut.clk_smu_i)
                ack = _u8(dut.xtrig_ctm_dst_ack, "xtrig_ctm_dst_ack")
                trace.append(ack)
                smc = _bits(dtp_dst_req, "dtp_xtrig_ctm_dst_req") & 0x3
                if smc:
                    smc_lanes.append((cycle, smc))
                if ack & ~may_ack:
                    stray.append((cycle, f"{ack:#04x}"))
                if ack != last:
                    changes.append((cycle, f"{ack:#04x}"))
                    last = ack
            if may_ack:
                self.logger.info(
                    "OBSERVATION %s: ack changes (sample, value) %s after the drive", label, changes
                )
            sb.expect_eq(
                f"{label}: no wire-OR lane acknowledges on any of {cycles} samples",
                stray,
                [],
                evidence="XT_ILLEGAL_PHASE",
            )
            sb.expect_eq(
                f"{label}: SMC[1:0] into the DTP idle on each of {cycles} samples",
                smc_lanes,
                [],
                evidence="XT_ILLEGAL_PHASE",
            )
            return trace

        async def _ack_settles_to(want: int, label: str) -> None:
            trace = await _settle(label, may_ack=ACK_LANE_BIT, cycles=SETTLE_CYCLES + ACK_WINDOW)
            hold = trace[SETTLE_CYCLES:]
            bad = next((v for v in hold if v != want), want)
            self.logger.info("%s: ack trace %s", label, [f"{v:#04x}" for v in hold])
            sb.expect_eq(
                f"{label}: ack settles to {want:#04x} within {SETTLE_CYCLES} cycles and holds",
                bad,
                want,
                evidence="XT_ILLEGAL_PHASE",
            )
            sb.expect_eq(
                f"{label}: ack does not change again after it first reads {want:#04x}",
                ack_changes_after_settle(trace, ACK_LANE_BIT, want),
                [],
                evidence="XT_ILLEGAL_PHASE",
            )

        # 0) live control on the req/ack lane: the ack path must move at all
        dut.xtrig_ctm_dst_req.value = ACK_LANE_REQ
        await _ack_settles_to(ACK_LANE_BIT, "live-control: lane 7 req")
        dut.xtrig_ctm_dst_req.value = 0
        await _ack_settles_to(0, "live-control: lane 7 release")

        # 1) req drop without ever acking
        dut.xtrig_ctm_dst_req.value = PAT_A
        await _settle("abort: request")
        sb.expect_eq(
            "abort: DTP[9:2] == PAT_A",
            (_bits(dtp_dst_req, "dtp_xtrig_ctm_dst_req") >> 2) & 0xFF,
            PAT_A,
            evidence="XT_ILLEGAL_PHASE",
        )
        dut.xtrig_ctm_dst_req.value = 0
        await _settle("abort: release")
        sb.expect_eq(
            "abort: DTP[9:2] cleared",
            (_bits(dtp_dst_req, "dtp_xtrig_ctm_dst_req") >> 2) & 0xFF,
            0,
            evidence="XT_ILLEGAL_PHASE",
        )

        # 2) double-req pattern switch without four-phase
        dut.xtrig_ctm_dst_req.value = PAT_A
        await _settle("double-req: first request")
        dut.xtrig_ctm_dst_req.value = PAT_B
        await _settle("double-req: second request")
        sb.expect_eq(
            "double-req: DTP[9:2] == PAT_B",
            (_bits(dtp_dst_req, "dtp_xtrig_ctm_dst_req") >> 2) & 0xFF,
            PAT_B,
            evidence="XT_ILLEGAL_PHASE",
        )
        dut.xtrig_ctm_dst_req.value = 0
        await _settle("double-req: release")

        self.logger.info("smu_xtrig_ctm_illegal_phase_test: pin-only abort/double-req OK")
