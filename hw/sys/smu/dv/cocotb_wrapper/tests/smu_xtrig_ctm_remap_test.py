# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""smu_xtrig_ctm_remap_test - product-pin CTM remap.

Proves SMU glue on real TB ports (same class as clock-stop remap):

  1. xtrig_ctm_dst_req[7:0] -> dtp_xtrig_ctm_dst_req[9:2]; SMC[1:0] stay 0 on
     every clk_smu_i sample from the first request to the end of the leaf
  2. xtrig_ctm_dst_ack[7] follows dst_req[7] within a settle window and holds,
     with no change after it first reaches the level of the request. Where the
     request does not change, the src_ack patterns included, ack[7] keeps the
     level of the request on every clk_smu_i sample; the src_ack patterns run
     once with dst_req[7] at 0 and once with it at 1:
     lane 7 is the one lane the TB configures for req/ack handshaking
     (XTRIG_INT_CT_MODE[7].mode = MODE_POINT_TO_POINT). Lanes 0-6 are wire-OR,
     and port_table.adoc keeps the ack "low in wire-OR and toggle mode", so
     their acks are 0 on every clk_smu_i sample from the first request to the
     end of the leaf, the src_ack patterns included
  3. xtrig_ctm_src_ack[7:0] -> dtp_xtrig_ctm_src_ack[9:2]; ack[1:0] hardwired 0
  4. TB xtrig_ctm_src_req stays idle (0) while only ack is driven (no DTP peer)
"""

from __future__ import annotations

import cocotb
import pyuvm
from cocotb.triggers import ClockCycles, RisingEdge
from seq_lib.smu_tb_pins import smu_scope
from seq_lib.smu_xtrig_ack_hold import ack_hold_errors
from smu_base_test import smu_base_test

DEST_PATS = (0x01, 0x80, 0xA5, 0x5A)
# One pattern per pin, so each of the eight DTP lanes [9:2] is seen high on its own pin and low
# on every other pin, then a multi-bit pattern.
SRC_ACK_PATS = (*(1 << lane for lane in range(8)), 0x3C)

# Lane 7 is the only lane the TB configures for req/ack handshaking (both TB
# tops set XTRIG_INT_CT_MODE[7].mode = MODE_POINT_TO_POINT). The SMU port
# table has xtrig_ctm_dst_ack_o "low in wire-OR and toggle mode", so the acks of
# lanes 0-6 are compared with 0 on every sample.
#
# The ack of lane 7 is a synchronised handshake, not a combinational remap, so the
# property is settle-and-hold: within SETTLE_CYCLES ack[7] must reach req[7]
# and must then stay there for ACK_WINDOW cycles, and from the first sample at that level
# on it must not change (smu_xtrig_ack_hold cites the handshake). While req[7] keeps its
# level, ack[7] must read that level on every sample. No hand-written
# document or RDL gives the total latency of the acknowledge, so SETTLE_CYCLES is
# a bench bound on every leg.
SETTLE_CYCLES = 64
ACK_WINDOW = 12
HANDSHAKE_LANE = 0x80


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
class smu_xtrig_ctm_remap_test(smu_base_test):
    """CTM external remap via product pins only."""

    use_shared_env = True

    async def run_scenario(self) -> None:
        dut = cocotb.top
        sb = self.env.scoreboard

        await self.cfg.reset_done.wait()
        dut.xtrig_ctm_dst_req.value = 0
        dut.xtrig_ctm_src_ack.value = 0
        await ClockCycles(dut.clk_smu_i, 8)

        dtp_dst_req = smu_scope(dut).u_sep_dtp_wrap.dtp_xtrig_ctm_dst_req
        dtp_src_ack = smu_scope(dut).u_sep_dtp_wrap.dtp_xtrig_ctm_src_ack

        async def _ack_trace(
            cycles: int, label: str, want_ack7: int = 0, *, request_moved: bool = False
        ) -> list[int]:
            """The ack pins on each of the next ``cycles`` edges.

            On every edge the acks of lanes 0-6 and the SMC lanes [1:0] into the DTP read 0.
            ``want_ack7`` is the level of the lane 7 request. If ``request_moved``, the request
            changed to it right before the call, and ack[7] reaches it and then keeps it;
            otherwise ack[7] reads it on every edge.
            """
            trace = []
            smc_lanes = []
            for number in range(1, cycles + 1):
                await RisingEdge(dut.clk_smu_i)
                trace.append(_u8(dut.xtrig_ctm_dst_ack, "xtrig_ctm_dst_ack"))
                smc = _bits(dtp_dst_req, "dtp_xtrig_ctm_dst_req") & 0x3
                if smc:
                    smc_lanes.append((number, smc))
            sb.expect_eq(
                f"{label}: SMC[1:0] into the DTP idle on each of {cycles} samples",
                smc_lanes,
                [],
                evidence="XT_CTM_REMAP",
            )
            sb.expect_eq(
                f"{label}: ack[7] reaches {want_ack7 >> 7} and does not change again"
                if request_moved
                else f"{label}: ack[7] reads {want_ack7 >> 7} on each of {cycles} samples",
                ack_hold_errors(trace, HANDSHAKE_LANE, want_ack7, request_moved=request_moved),
                [],
                evidence="XT_CTM_REMAP",
            )
            sb.expect_eq(
                f"{label}: no wire-OR lane acknowledges on any of {cycles} samples",
                [(n, f"{v:#04x}") for n, v in enumerate(trace, start=1) if v & ~HANDSHAKE_LANE],
                [],
                evidence="XT_CTM_REMAP",
            )
            return trace

        sb.expect_eq(
            "idle src_ack[1:0] hardwire",
            _bits(dtp_src_ack, "dtp_xtrig_ctm_src_ack") & 0x3,
            0,
        )

        prev_req7 = 0
        for pat in DEST_PATS:
            dut.xtrig_ctm_dst_req.value = pat
            want_ack7 = pat & HANDSHAKE_LANE
            trace = await _ack_trace(
                SETTLE_CYCLES + ACK_WINDOW,
                f"dst_req pat={pat:#x}",
                want_ack7,
                request_moved=want_ack7 != prev_req7,
            )
            prev_req7 = want_ack7
            dtp = _bits(dtp_dst_req, "dtp_xtrig_ctm_dst_req")
            sb.expect_eq(
                f"dst_req pat={pat:#x} -> DTP[9:2]",
                (dtp >> 2) & 0xFF,
                pat,
                evidence="XT_CTM_REMAP",
            )
            self.logger.info(
                "OBSERVATION dst_req pat=%#x: ack[7] first high on sample %s after the request",
                pat,
                next((n for n, v in enumerate(trace, start=1) if v & HANDSHAKE_LANE), None),
            )
            held = [v & HANDSHAKE_LANE for v in trace[SETTLE_CYCLES:]]
            bad = next((v for v in held if v != want_ack7), want_ack7)
            sb.expect_eq(
                f"dst_req pat={pat:#x} ack[7] settles to {want_ack7 >> 7} within "
                f"{SETTLE_CYCLES} cycles and holds",
                bad,
                want_ack7,
                evidence="XT_CTM_REMAP",
            )
        dut.xtrig_ctm_dst_req.value = 0
        await _ack_trace(SETTLE_CYCLES, "dst_req release", request_moved=prev_req7 != 0)

        for req7 in (0, HANDSHAKE_LANE):
            where = f"with dst_req[7]={req7 >> 7}"
            if req7:
                dut.xtrig_ctm_dst_req.value = req7
                await _ack_trace(
                    SETTLE_CYCLES, "dst_req[7] before src_ack", req7, request_moved=True
                )
            for pat in SRC_ACK_PATS:
                dut.xtrig_ctm_src_ack.value = pat
                await _ack_trace(SETTLE_CYCLES, f"src_ack pat={pat:#x} {where}", req7)
                ack = _bits(dtp_src_ack, "dtp_xtrig_ctm_src_ack")
                sb.expect_eq(
                    f"src_ack pat={pat:#x} {where} -> DTP[9:2]",
                    (ack >> 2) & 0xFF,
                    pat,
                    evidence="XT_CTM_REMAP",
                )
                sb.expect_eq(f"src_ack pat={pat:#x} {where} [1:0] hardwire 0", ack & 0x3, 0)
                sb.expect_eq(
                    f"src_ack pat={pat:#x} {where} TB src_req idle",
                    _u8(dut.xtrig_ctm_src_req, "xtrig_ctm_src_req"),
                    0,
                )
            dut.xtrig_ctm_src_ack.value = 0
            await _ack_trace(SETTLE_CYCLES, f"src_ack release {where}", req7)
        dut.xtrig_ctm_dst_req.value = 0
        await _ack_trace(SETTLE_CYCLES, "dst_req[7] release after src_ack", request_moved=True)

        self.logger.info("smu_xtrig_ctm_remap_test: product-pin CTM remap OK")
