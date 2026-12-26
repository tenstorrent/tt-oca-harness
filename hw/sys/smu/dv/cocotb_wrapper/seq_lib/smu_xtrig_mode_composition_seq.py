# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_xtrig_mode_composition_test.

The per-internal-CT mode vector the SMU presents to the DTP is
CFG.XTRIG_INT_CT_MODE in the SMU-exposed lanes above the SMC-reserved
wire-OR lanes. `doc/integrator/src/smu.adoc` ("Cross Trigger Parameters"
and "Debug & Test Ports (DTP) Integration") states the lane counts: 8 exposed
internal CT lanes, 10 at the DTP, the low 2 reserved for the SMC in wire-OR
mode. Those counts are the golden of the tokened S1 mask compare
and the set of lanes the live leg walks.

Reading the vector back at the DTP against the +xtrig_int_ct_mode the bench
elaborated the build with is a plumbing compare and carries no evidence token.
It decodes each lane's ctp_int_cfg_t into the mask of point-to-point lanes,
which is what +xtrig_int_ct_mode states.

The evidence is the live leg. Each external CTM lane is requested in turn and
the ack pins are sampled on every clk_smu_i: port_table.adoc states the ack
ports are "Used only by point-to-point lanes; low in wire-OR and toggle mode",
so a point-to-point lane must acknowledge and hold (``smu_xtrig_ack_hold`` cites the
handshake), with no change after the ack first reaches the level of the request, on
the request and on its release; a wire-OR lane must stay low
on every sample from its request on, and the number of lanes at which an ack was
*observed* must come to the number of point-to-point lanes. A DTP that
ignored the mode vector fails all three.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from seq_lib.smu_compose_helpers import (
    CTP_INT_CFG_BITS,
    DTP_NUM_INT_CT,
    XTRIG_NUM_INT_CT,
    XTRIG_SMC_INT_CT_LANES,
    bit_width,
    hier,
    int_ct_p2p_mask,
    parse_plusarg_int,
    sample,
)
from seq_lib.smu_tb_pins import smu_scope
from seq_lib.smu_xtrig_ack_hold import ack_hold_errors

# Bench bounds on a point-to-point lane: no hand-written document or RDL gives the
# total latency of the acknowledge. A lane that must stay low is held to 0 on every
# sample instead.
ACK_SETTLE = 64
ACK_HOLD = 8
ACK_CLEAR_BOUND = 64


class smu_xtrig_mode_composition_seq:
    """Mode vector concatenation into DTP, decoded and exercised."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.sb = test.env.scoreboard

    async def _ack_trace(self, cycles: int) -> list[int]:
        """The ack pins on each of the next ``cycles`` clk_smu_i edges."""
        trace = []
        for _ in range(cycles):
            await RisingEdge(self.dut.clk_smu_i)
            trace.append(sample(self.dut.xtrig_ctm_dst_ack, "xtrig_ctm_dst_ack"))
        return trace

    async def run(self) -> None:
        dut = self.dut
        sb = self.sb
        smu = smu_scope(dut)
        mode_contract = parse_plusarg_int("xtrig_int_ct_mode")
        await self.test.cfg.reset_done.wait()
        await ClockCycles(dut.clk_smu_i, 8)

        smu_vec = hier(smu, "DtpXtrigIntCtMode")
        dtp_vec = hier(smu, "u_sep_dtp_wrap.u_dtp.XTRIG_INT_CT_MODE")
        sb.expect_eq(
            "mode vector at the DTP holds one lane configuration per specified internal CT",
            bit_width(dtp_vec, "u_dtp.XTRIG_INT_CT_MODE"),
            DTP_NUM_INT_CT * CTP_INT_CFG_BITS,
        )
        dtp_cfg = sample(dtp_vec, "u_dtp.XTRIG_INT_CT_MODE")
        sb.expect_eq(
            "DTP receives the low lanes of the vector the SMU concatenates",
            dtp_cfg,
            sample(smu_vec, "DtpXtrigIntCtMode") & ((1 << (DTP_NUM_INT_CT * CTP_INT_CFG_BITS)) - 1),
        )
        dtp_mode = int_ct_p2p_mask(dtp_cfg, DTP_NUM_INT_CT)
        sb.expect_eq(
            "no lane in the SMC reservation presented to DTP is point-to-point",
            dtp_mode & ((1 << XTRIG_SMC_INT_CT_LANES) - 1),
            0,
            evidence="CHK-SMU-XTRIG-MODE-S1",
        )
        sb.expect_eq(
            "point-to-point lanes above the SMC reservation presented to DTP are +xtrig_int_ct_mode",
            dtp_mode >> XTRIG_SMC_INT_CT_LANES,
            mode_contract & ((1 << XTRIG_NUM_INT_CT) - 1),
        )
        self.log.info("DTP mode vector 0x%03x = {0x%02x, 2'b00}", dtp_mode, mode_contract)

        # Live: a destination request on an external lane is acknowledged only
        # when that lane is point-to-point.
        dut.xtrig_ctm_dst_req.value = 0
        dut.xtrig_ctm_src_ack.value = 0
        await ClockCycles(dut.clk_smu_i, ACK_SETTLE)
        sb.expect_eq(
            "dst_ack idle before stimulus",
            sample(dut.xtrig_ctm_dst_ack, "xtrig_ctm_dst_ack"),
            0,
        )
        # Counted from what was sampled on xtrig_ctm_dst_ack, not from the mode
        # vector the bench elaborated the DUT with: the aggregate below then
        # fails on a DTP that acknowledged the wrong set of lanes.
        observed_ack_lanes = 0
        for lane in range(XTRIG_NUM_INT_CT):
            want_ack = (1 << lane) if (mode_contract >> lane) & 1 else 0
            dut.xtrig_ctm_dst_req.value = 1 << lane
            trace = await self._ack_trace(ACK_SETTLE + ACK_HOLD)
            if any(trace):
                observed_ack_lanes += 1
            dut.xtrig_ctm_dst_req.value = 0
            release = await self._ack_trace(ACK_CLEAR_BOUND)
            stray = [
                (cycle, f"{v:#04x}")
                for cycle, v in enumerate(trace + release, start=1)
                if v & ~want_ack
            ]
            sb.expect_eq(
                f"lane {lane} (mode bit {(mode_contract >> lane) & 1}): every lane that is not a "
                f"requested point-to-point lane keeps dst_ack 0 on each of {len(trace + release)} "
                "samples from the request on",
                stray,
                [],
                evidence="CHK-SMU-XTRIG-MODE-S1",
            )
            if want_ack:
                self.log.info(
                    "OBSERVATION lane %d: dst_ack first high on sample %s after the request",
                    lane,
                    next((n for n, v in enumerate(trace, start=1) if v & want_ack), None),
                )
                hold = trace[ACK_SETTLE:]
                sb.expect_eq(
                    f"lane {lane} (mode bit 1) dst_ack holds {want_ack:#04x}",
                    next((v for v in hold if v != want_ack), want_ack),
                    want_ack,
                    evidence="CHK-SMU-XTRIG-MODE-S2",
                )
                sb.expect_eq(
                    f"lane {lane} (mode bit 1) dst_ack rises for the request and falls for "
                    "the release, and does not change again after either",
                    (
                        ack_hold_errors(trace, want_ack, want_ack, request_moved=True),
                        ack_hold_errors(release, want_ack, 0, request_moved=True),
                    ),
                    ([], []),
                    evidence="CHK-SMU-XTRIG-MODE-S2",
                )
            sb.expect_eq(f"lane {lane} dst_ack returns to idle", release[-1], 0)
        sb.expect_eq(
            "lanes observed acknowledging equals the mode vector population count",
            observed_ack_lanes,
            bin(mode_contract).count("1"),
            evidence="CHK-SMU-XTRIG-MODE-S2",
        )
        # Bench-side: the elaborated mode vector has to contain both kinds of
        # lane or the two legs above have nothing to separate.
        sb.expect_true(
            "the elaborated mode vector has a point-to-point lane and a wire-OR lane",
            0 < bin(mode_contract).count("1") < XTRIG_NUM_INT_CT,
        )
        self.log.info(
            "CTM lanes: %d observed acknowledging of %d requested, mode vector 0x%02x",
            observed_ack_lanes,
            XTRIG_NUM_INT_CT,
            mode_contract,
        )
