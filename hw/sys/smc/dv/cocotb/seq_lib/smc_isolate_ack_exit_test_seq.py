# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The isolation acknowledges end the pre-reset wait early; a timeout records who was missing.

``clk_rst.adoc`` "Isolation Sequence and Cool Reset": the sequence asserts the cool reset when
every subsystem enabled in ``ISOLATE_REQ_SMCEN_REG`` raises ``isolate_req_ack_i``, or when
``ISOLATE_REQ_FLR_COUNTER_VALUE`` expires, whichever is first; with no subsystem enabled, or the
acknowledges low, the delay is the full count. ``reset_unit.rdl``: the cool reset asserts N+1
reference-clock cycles after the synchronized trigger edge, or earlier once every enabled
subsystem acknowledges, and stays asserted for M cycles; ``ISOLATE_REQ_VIS.cool_reset_cause``
reads seq_ack ("after every subsystem enabled in ISOLATE_REQ_SMCEN_REG acknowledged its isolation
request") or seq_timeout ("when ISOLATE_REQ_FLR_COUNTER_VALUE expired");
``ISOLATE_REQ_ACK_CAPTURE`` holds ``isolate_req_ack_i`` as captured when the sequence asserted
the cool reset. A leg that ends before the count expires reads seq_ack with a capture that covers
the enable mask; a leg whose capture misses an enabled lane reads seq_timeout. No document states
the cause when the acknowledges complete in the expiry cycle: that cause is logged, not compared.
Programmer's Guide "Identifying the Reset at
Boot": on a timeout each subsystem set in ``ISOLATE_REQ_SMCEN_REG`` and clear in
``ISOLATE_REQ_ACK_CAPTURE`` had not acknowledged.

Every leg programs the enable mask and the two counts, raises ``isolate_sequence_trigger_i`` and
drives ``tb_isolate_req_ack`` on chosen ``clk_ref_i`` edges counted from the synchronized trigger
edge (``tb_flr_posedge_ref``). The pre-reset delay and the hold are measured on ``clk_ref_i``
between that edge and the fall and rise of ``tb_rst_cool_from_flr``. The acknowledges are driven
back to 0 once the cool reset has asserted, so the two registers are read after recovery with the
input low: what they hold is the capture, not the live input.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from .smc_addr_map import reset_unit_u32, smc_addr
from .smc_flr_sequencer_single_pulse_test_seq import (
    SYNC_ALLOWANCE,
    VIS_CAUSE_BP,
    VIS_REG,
    SmcFlrLegSeq,
)

SMCEN_REG = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_SMCEN_REG_BASE_ADDR")
ACK_CAPTURE_REG = smc_addr("SMC_TOP_SMC_RESET_UNIT_ISOLATE_REQ_ACK_CAPTURE_BASE_ADDR")
VIS_CAUSE_BM = reset_unit_u32("RESET_UNIT__ISOLATE_REQ_VIS__COOL_RESET_CAUSE_bm")

#: ``cool_reset_cause`` encodings: ``cool_reset_cause_enum`` of ``reset_unit.rdl``, read from the
#: generated ``smc_addr.h``.
CAUSE_NONE = smc_addr("COOL_RESET_CAUSE_ENUM__NONE")
CAUSE_PIN = smc_addr("COOL_RESET_CAUSE_ENUM__PIN")
CAUSE_SEQ_ACK = smc_addr("COOL_RESET_CAUSE_ENUM__SEQ_ACK")
CAUSE_SEQ_TIMEOUT = smc_addr("COOL_RESET_CAUSE_ENUM__SEQ_TIMEOUT")
CAUSE_NAME = {
    CAUSE_NONE: "none",
    CAUSE_PIN: "pin",
    CAUSE_SEQ_ACK: "seq_ack",
    CAUSE_SEQ_TIMEOUT: "seq_timeout",
}

#: Enabled subsystems of the directed legs: lanes 0, 2, 16 and 31.
MASK = 0x8001_0005
#: clk_ref_i edges allowed between a driven acknowledge and the cool-reset fall it causes.
#: A bench bound on the acknowledge synchronizer; no document states this latency.
ACK_SYNC_BOUND = 8
#: Hold count of every leg, and the timeout of the legs that run to it.
HOLD_M = 32
TIMEOUT_N = 96
#: Timeout of the early-exit legs; the acknowledge arrives long before it.
LONG_N = 2000
#: clk_ref_i edge, after the synchronized trigger edge, on which those legs acknowledge.
EARLY_K = 40
#: Timeout of the sweep that walks the acknowledge across the expiry, and its first and last
#: drive edges. The cool reset falls on edge N+1 at the latest, so edge N is the last one on
#: which the leg still drives.
SWEEP_N = 24
SWEEP_FIRST_K, SWEEP_LAST_K = SWEEP_N - 7, SWEEP_N

CHK_EARLY = "CHK-ISO-ACK-EARLY-EXIT"
CHK_TIMEOUT = "CHK-ISO-ACK-TIMEOUT-CAPTURE"
CHK_QUALIFIED = "CHK-ISO-ACK-SMCEN-QUALIFIED"
CHK_SAME_CYCLE = "CHK-ISO-ACK-SAME-CYCLE"
#: The cause a leg records when its capture covers the mask in the expiry cycle: logged only.
OBS_TIE_CAUSE = "OBS-ISO-ACK-TIE-CAUSE"


def _int(sig) -> int:
    assert sig.value.is_resolvable, f"X/Z on {sig._name}: {sig.value}"
    return int(sig.value)


def cause_of(vis: int) -> int:
    return (vis & VIS_CAUSE_BM) >> VIS_CAUSE_BP


class SmcIsoAckSeq(SmcFlrLegSeq):
    """One isolation sequence with a timed acknowledge drive and the two records read back."""

    async def read_record(self, label: str) -> tuple[int, int]:
        """(cool_reset_cause, ISOLATE_REQ_ACK_CAPTURE) as the registers read now."""
        vis = await self.csr_read(f"VIS_{label}", VIS_REG)
        capture = await self.csr_read(f"ACK_CAPTURE_{label}", ACK_CAPTURE_REG)
        return cause_of(vis), capture

    async def ack_leg(
        self,
        label: str,
        n: int,
        m: int,
        smcen: int,
        events: dict[int, int],
        *,
        pre_ack: int = 0,
        pre_ack_drop: int | None = None,
        carried: bool = False,
        in_hold=None,
        keep_ack: bool = False,
        watch: int = 16,
    ) -> dict:
        """Run one sequence; ``events[k]`` is driven on the k-th edge after the trigger edge.

        ``pre_ack`` is on the input from before the counts are programmed, so it has crossed
        into the reference domain when the trigger rises. With ``carried`` the leg does not
        write ``pre_ack``: it reads the input before it writes anything and requires it to be
        ``pre_ack`` already, left there by the leg before. With ``pre_ack_drop`` the input is
        driven to 0 that many ``clk_ref_i`` edges before the trigger rises. ``in_hold`` runs once the cool reset has asserted
        and owns the acknowledge input until the leg ends; without it the input goes to 0
        there. ``keep_ack`` leaves the input as ``in_hold`` left it when the leg returns, so the
        next leg starts with it; without it the input is 0 from the end of the pulse.
        """
        dut = cocotb.top
        mon = self.mon
        ack_seen = _int(dut.tb_isolate_req_ack)
        if carried:
            assert ack_seen == pre_ack, (
                f"{label}: the acknowledge input reads 0x{ack_seen:08x} when the leg starts, "
                f"want the 0x{pre_ack:08x} the leg before left on it"
            )
        await self.csr_write(f"SMCEN_{label}", SMCEN_REG, smcen)
        await self.csr_read(f"SMCEN_RB_{label}", SMCEN_REG, expected=smcen)
        if carried:
            assert _int(dut.tb_isolate_req_ack) == pre_ack, (
                f"{label}: the acknowledge input changed to 0x{_int(dut.tb_isolate_req_ack):08x} "
                f"while the enable mask was programmed, want 0x{pre_ack:08x}"
            )
        else:
            dut.tb_isolate_req_ack.value = pre_ack
        await self.program(label, n, m)
        ack_now = pre_ack
        if pre_ack_drop is not None:
            ack_now = 0
            dut.tb_isolate_req_ack.value = 0
            await self.ref(pre_ack_drop)
        mon.arm()
        dut.tb_isolate_sequence_trigger.value = 1
        edge = 0
        pos = fall = None
        driven: list[tuple[int, int]] = []
        for _ in range(n + 2 * SYNC_ALLOWANCE):
            await RisingEdge(dut.clk_ref_i)
            edge += 1
            if pos is None and _int(dut.tb_flr_posedge_ref):
                pos = edge
            if self.cool() == 0:
                fall = edge
                break
            if pos is not None and (edge - pos) in events:
                ack_now = events[edge - pos]
                dut.tb_isolate_req_ack.value = ack_now
                driven.append((edge - pos, ack_now))
        assert pos is not None, f"{label}: no synchronized trigger edge in {edge} clk_ref_i edges"
        assert fall is not None, (
            f"{label}: rst_cool_from_flr did not fall within {edge} clk_ref_i edges of the trigger "
            f"(N={n}, acknowledges driven {driven})"
        )
        if in_hold is None:
            dut.tb_isolate_req_ack.value = 0
        else:
            await in_hold()
        await self.await_cool(1, m + SYNC_ALLOWANCE, f"{label}_COOL_RELEASE")
        await self.ref(watch)
        pre, hold = self.pulse(label)
        if not keep_ack:
            dut.tb_isolate_req_ack.value = 0
        ack_left = _int(dut.tb_isolate_req_ack) if keep_ack else 0
        posedges = list(mon.posedges)
        falls, rises = list(mon.falls), list(mon.rises)
        await self.recover(label)
        cause, capture = await self.read_record(label)
        row = {
            "leg": label,
            "N": n,
            "M": m,
            "smcen": smcen,
            "pre": pre,
            "hold": hold,
            "cause": cause,
            "capture": capture,
            "ack_at_fall": ack_now,
            "ack_left": ack_left,
            "pre_ack": pre_ack,
            "pre_ack_drop": pre_ack_drop,
            "carried": carried,
            "ack_seen": ack_seen,
            "driven": driven,
            "posedges": posedges,
            "falls": falls,
            "rises": rises,
        }
        assert pre == fall - pos, f"{label}: the two clk_ref_i samplers disagree: {row}"
        self.rows.append(row)
        return row

    async def clear_isolation_setup(self) -> None:
        await self.csr_write("SMCEN_CLR", SMCEN_REG, 0)
        await self.csr_read("SMCEN_CLR_RB", SMCEN_REG, expected=0)
        await self.clear_counters()


def _text(row: dict) -> str:
    return (
        f"{row['leg']}: SMCEN=0x{row['smcen']:08x} N={row['N']} M={row['M']} acks driven "
        f"{[(k, hex(v)) for k, v in row['driven']]} pre={row['pre']} hold={row['hold']} "
        f"cause={CAUSE_NAME[row['cause']]} capture=0x{row['capture']:08x}"
    )


class smc_isolate_ack_exit_test_seq(SmcIsoAckSeq):
    """Early exit, timeout capture, the enable mask as qualifier, and the same-cycle tie."""

    def __init__(self, name: str = "smc_isolate_ack_exit_test_seq") -> None:
        super().__init__(name)

    def _want_timeout(self, chk: str, row: dict, capture: int, missing: int) -> None:
        got_missing = row["smcen"] & ~row["capture"] & 0xFFFF_FFFF
        assert (
            row["pre"] == row["N"] + 1
            and row["hold"] == row["M"]
            and row["cause"] == CAUSE_SEQ_TIMEOUT
            and row["capture"] == capture
            and got_missing == missing
        ), (
            f"{chk} FAIL: {_text(row)}; want the full delay pre={row['N'] + 1}, hold={row['M']}, "
            f"cause seq_timeout, capture=0x{capture:08x} and SMCEN & ~capture=0x{missing:08x} "
            f"(got 0x{got_missing:08x})"
        )

    def _want_early(self, chk: str, row: dict, k: int, capture: int) -> None:
        assert (
            k < row["pre"] <= k + ACK_SYNC_BOUND
            and row["pre"] < row["N"] + 1
            and row["hold"] == row["M"]
            and row["cause"] == CAUSE_SEQ_ACK
            and row["capture"] == capture
            and (row["capture"] & row["smcen"]) == row["smcen"]
        ), (
            f"{chk} FAIL: {_text(row)}; want the cool reset {k + 1} to {k + ACK_SYNC_BOUND} "
            f"clk_ref_i edges after the trigger edge (the last acknowledge was driven on edge "
            f"{k}), before the timeout at {row['N'] + 1}, hold={row['M']}, cause seq_ack and "
            f"capture=0x{capture:08x}"
        )

    async def _sweep(self) -> list[dict]:
        rows = []
        for k in range(SWEEP_FIRST_K, SWEEP_LAST_K + 1):
            rows.append(await self.ack_leg(f"SWEEP_K{k}", SWEEP_N, HOLD_M, MASK, {k: MASK}))
        full = SWEEP_N + 1
        undriven = [r["leg"] for r in rows if len(r["driven"]) != 1]
        assert not undriven, f"sweep legs that did not drive their acknowledge: {undriven}"
        table = "; ".join(
            f"k={r['driven'][0][0]} pre={r['pre']} "
            f"{CAUSE_NAME[r['cause']]} capture=0x{r['capture']:08x}"
            for r in rows
        )
        setting = (
            f"SMCEN=0x{MASK:08x} N={SWEEP_N} M={HOLD_M}, every enabled acknowledge raised "
            f"together on edge k after the trigger edge: {table}"
        )
        # A leg that ends before the timeout exited on the acknowledges: seq_ack, and the
        # capture covers the mask. A leg whose capture misses an enabled lane ran to the
        # timeout: seq_timeout at the full delay. A leg with the full delay whose capture
        # covers the mask is the tie: no document states which cause it records, so the cause
        # is logged and not compared.
        kinds = []
        for r in rows:
            covered = (r["capture"] & MASK) == MASK
            ok = r["pre"] <= full and r["hold"] == HOLD_M
            if r["pre"] < full:
                kind = "early"
                ok = ok and covered and r["cause"] == CAUSE_SEQ_ACK
            elif covered:
                kind = "tie"
                ok = ok and r["cause"] in (CAUSE_SEQ_ACK, CAUSE_SEQ_TIMEOUT)
            else:
                kind = "late"
                ok = ok and r["cause"] == CAUSE_SEQ_TIMEOUT
            kinds.append(kind)
            assert ok, (
                f"{CHK_SAME_CYCLE} FAIL: {setting}; leg {r['leg']} breaks the record rules (a "
                f"leg before pre={full} records seq_ack with a capture that covers SMCEN, a "
                f"capture with an enabled lane missing lands at pre={full} as seq_timeout, a "
                f"capture that covers SMCEN at pre={full} records seq_ack or seq_timeout, the "
                f"hold is {HOLD_M} and no leg is later than the timeout)"
            )
        order = {"early": 0, "tie": 1, "late": 2}
        ranks = [order[kind] for kind in kinds]
        assert ranks == sorted(ranks) and set(kinds) == set(order), (
            f"{CHK_SAME_CYCLE} FAIL: {setting}; want acknowledge exits before the timeout first, "
            f"then legs with the full delay pre={full} whose capture covers the mask, then "
            f"timeouts with an enabled lane missing, at least one of each; got {kinds}"
        )
        tie = [r for r, kind in zip(rows, kinds) if kind == "tie"]
        cocotb.log.info(
            "%s: %s; legs with the full delay pre=%d and a capture that covers the mask recorded "
            "%s; no document states the cause of such a leg, logged and not compared",
            OBS_TIE_CAUSE,
            setting,
            full,
            ", ".join(f"k={r['driven'][0][0]} {CAUSE_NAME[r['cause']]}" for r in tie),
        )
        cocotb.log.info(
            "%s: %s; %d legs ended early as seq_ack, %d kept the full delay pre=%d with a "
            "capture that covers the mask, %d timed out with an enabled lane missing",
            CHK_SAME_CYCLE,
            setting,
            kinds.count("early"),
            len(tie),
            full,
            kinds.count("late"),
        )
        return rows

    async def body(self) -> None:
        dut = cocotb.top
        assert hasattr(dut, "tb_isolate_req_ack"), "tb_isolate_req_ack missing from tb_top"
        await self.setup()
        dut.tb_isolate_req_ack.value = 0
        cause0, capture0 = await self.read_record("IDLE")
        assert cause0 == CAUSE_NONE and capture0 == 0, (
            f"before any sequence cool_reset_cause={CAUSE_NAME[cause0]} capture=0x{capture0:08x}"
        )
        all_ones = 0xFFFF_FFFF
        extra = 0x0000_0100
        one_missing = MASK & ~(1 << 16)
        only_lane0 = 0x1
        small = 0x5
        self.mon.start()
        try:
            # Timeouts: nothing enabled and nothing acknowledged, then one, several and all
            # enabled lanes missing.
            ref = await self.ack_leg("TO_REF", TIMEOUT_N, HOLD_M, 0, {})
            self._want_timeout(CHK_TIMEOUT, ref, 0, 0)
            to_one = await self.ack_leg("TO_ONE", TIMEOUT_N, HOLD_M, MASK, {10: one_missing})
            self._want_timeout(CHK_TIMEOUT, to_one, one_missing, 1 << 16)
            to_some = await self.ack_leg("TO_SEVERAL", TIMEOUT_N, HOLD_M, MASK, {10: only_lane0})
            self._want_timeout(CHK_TIMEOUT, to_some, only_lane0, MASK & ~only_lane0)
            to_all = await self.ack_leg("TO_ALL", TIMEOUT_N, HOLD_M, MASK, {})
            self._want_timeout(CHK_TIMEOUT, to_all, 0, MASK)
            # Every enabled lane was high at some edge, never all on the same one.
            drop = await self.ack_leg(
                "TO_DROP", TIMEOUT_N, HOLD_M, MASK, {10: MASK & ~1, 30: 1, 50: 0}
            )
            self._want_timeout(CHK_TIMEOUT, drop, 0, MASK)

            # Early exits: the enabled lanes alone, with a lane outside the mask, and held high
            # from before the trigger edge.
            early = await self.ack_leg("EARLY", LONG_N, HOLD_M, MASK, {EARLY_K: MASK})
            self._want_early(CHK_EARLY, early, EARLY_K, MASK)
            wide = await self.ack_leg("EARLY_WIDE", LONG_N, HOLD_M, MASK, {EARLY_K: MASK | extra})
            self._want_early(CHK_EARLY, wide, EARLY_K, MASK | extra)
            held = await self.ack_leg("EARLY_HELD", LONG_N, HOLD_M, MASK, {}, pre_ack=MASK)
            self._want_early(CHK_EARLY, held, 0, MASK)

            # The mask qualifies the acknowledges: none enabled with every lane high, and only
            # the lanes outside the mask high.
            none_en = await self.ack_leg("EN_NONE", TIMEOUT_N, HOLD_M, 0, {}, pre_ack=all_ones)
            self._want_timeout(CHK_QUALIFIED, none_en, all_ones, 0)
            off_mask = await self.ack_leg(
                "EN_OTHER", TIMEOUT_N, HOLD_M, small, {10: all_ones & ~small}
            )
            self._want_timeout(CHK_QUALIFIED, off_mask, all_ones & ~small, small)

            sweep = await self._sweep()
        finally:
            self.mon.stop()
            dut.tb_isolate_sequence_trigger.value = 0
            dut.tb_isolate_req_ack.value = 0
        await self.clear_isolation_setup()

        cocotb.log.info(
            "%s: with every enabled acknowledge high the cool reset fell before the timeout "
            "N+1=%d and recorded seq_ack: %s | %s | %s (high from before the trigger edge)",
            CHK_EARLY,
            LONG_N + 1,
            _text(early),
            _text(wide),
            _text(held),
        )
        cocotb.log.info(
            "%s: with an enabled lane missing the delay was the full N+1=%d, the cause "
            "seq_timeout and SMCEN & ~capture the missing lanes: %s | %s | %s | %s | %s",
            CHK_TIMEOUT,
            TIMEOUT_N + 1,
            _text(ref),
            _text(to_one),
            _text(to_some),
            _text(to_all),
            _text(drop),
        )
        cocotb.log.info(
            "%s: acknowledges on lanes the mask does not enable did not end the wait (full "
            "delay N+1=%d, seq_timeout) and were captured as driven: %s | %s",
            CHK_QUALIFIED,
            TIMEOUT_N + 1,
            _text(none_en),
            _text(off_mask),
        )
        self.sweep_legs = len(sweep)
