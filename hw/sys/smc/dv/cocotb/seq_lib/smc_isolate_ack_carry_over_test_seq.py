# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Acknowledges of one isolation sequence do not end the wait of the next one.

``clk_rst.adoc`` "Isolation Sequence and Cool Reset": the sequence asserts the cool reset when
every subsystem enabled in ``ISOLATE_REQ_SMCEN_REG`` raises ``isolate_req_ack_i``, or when
``ISOLATE_REQ_FLR_COUNTER_VALUE`` expires, whichever is first; with the acknowledges low the
delay is the full count. ``reset_unit.rdl``: the cool reset asserts N+1 reference-clock cycles
after the synchronized trigger edge, or earlier once every enabled subsystem acknowledges;
``ISOLATE_REQ_ACK_CAPTURE`` holds ``isolate_req_ack_i`` as captured when the sequence asserted
the cool reset and is overwritten by the next isolation sequence. So an acknowledge that was
high through one sequence and its cool reset, and is low when the next sequence runs, must not
shorten that next sequence, and the next sequence must record what the input carries then.

Each pair of legs leaves the acknowledge input high from the first sequence through its
cool-reset hold, the recovery and the programming of the second sequence, and drives it low a
fixed number of ``clk_ref_i`` edges before the second trigger rises. The second sequence runs
with the input low. A third sequence raises the acknowledges again inside its wait, and a fourth
starts with the input still high from the third: both must end early, which shows that the
acknowledge path is live after the legs that timed out. The record of the fourth equals the
record of the third (seq_ack, the full capture), so a last pair shows the overwrite: a sequence
times out with the input low (seq_timeout, capture 0), its acknowledges rise inside its
cool-reset hold, and the sequence after it starts with them high and must record seq_ack and
the full capture. The delay and the hold are measured on
``clk_ref_i`` between the synchronized trigger edge (``tb_flr_posedge_ref``) and the fall and
rise of ``tb_rst_cool_from_flr``.
"""

from __future__ import annotations

import cocotb

from .smc_isolate_ack_exit_test_seq import (
    ACK_SYNC_BOUND,
    CAUSE_NAME,
    CAUSE_NONE,
    CAUSE_SEQ_ACK,
    CAUSE_SEQ_TIMEOUT,
    EARLY_K,
    HOLD_M,
    LONG_N,
    MASK,
    TIMEOUT_N,
    SmcIsoAckSeq,
    _text,
)

#: clk_ref_i edges between the acknowledge input going low and the next trigger rising. A bench
#: allowance for the acknowledge synchronizer; no document states its latency.
DROP_BEFORE_TRIGGER = 64
#: Lanes left high by the sequence that times out: the enabled lanes without lane 16.
PARTIAL = MASK & ~(1 << 16)

CHK_STALE = "CHK-ISO-ACK-CARRY-NEXT-TIMEOUT"
CHK_REDRIVE = "CHK-ISO-ACK-CARRY-REDRIVE-EXIT"
CHK_LIVE = "CHK-ISO-ACK-CARRY-HELD-EXIT"


async def _leave_high() -> None:
    """Hold hook of a leg that keeps its acknowledges on the input through the cool reset."""


async def _raise_all() -> None:
    """Hold hook of a leg that timed out: every enabled acknowledge rises in the hold."""
    cocotb.top.tb_isolate_req_ack.value = MASK


class smc_isolate_ack_carry_over_test_seq(SmcIsoAckSeq):
    """Acknowledges carried across a cool reset, dropped, raised again and left high."""

    def __init__(self, name: str = "smc_isolate_ack_carry_over_test_seq") -> None:
        super().__init__(name)

    def _carried(self, row: dict, want: int) -> None:
        """The leg that sets a pair up left ``want`` on the input when it returned."""
        assert row["ack_at_fall"] == want and row["ack_left"] == want, (
            f"{row['leg']}: the acknowledge input was 0x{row['ack_at_fall']:08x} at the cool-reset "
            f"fall and 0x{row['ack_left']:08x} after the pulse, want 0x{want:08x} on both: the "
            f"leg did not carry its acknowledges across the cool reset"
        )

    def _want_stale_timeout(self, row: dict, carried: int) -> None:
        missing = row["smcen"] & ~row["capture"] & 0xFFFF_FFFF
        assert (
            row["carried"]
            and row["ack_seen"] == carried
            and row["pre_ack"] == carried
            and row["pre_ack_drop"] == DROP_BEFORE_TRIGGER
        ), f"{row['leg']}: the leg did not start from the carried acknowledges: {row}"
        assert not row["driven"] and row["ack_at_fall"] == 0, (
            f"{row['leg']}: the acknowledge input was driven during the wait: {row}"
        )
        assert (
            row["pre"] == row["N"] + 1
            and row["hold"] == row["M"]
            and row["cause"] == CAUSE_SEQ_TIMEOUT
            and row["capture"] == 0
            and missing == row["smcen"]
        ), (
            f"{CHK_STALE} FAIL: {_text(row)}; the input carried 0x{carried:08x} from the sequence "
            f"before, through its cool reset, until {DROP_BEFORE_TRIGGER} clk_ref_i edges before "
            f"this trigger, and was low from then on; want the full delay pre={row['N'] + 1}, "
            f"hold={row['M']}, cause seq_timeout, capture 0 and every enabled lane missing"
        )

    def _want_exit(self, chk: str, row: dict, k: int) -> None:
        assert (
            k < row["pre"] <= k + ACK_SYNC_BOUND
            and row["pre"] < row["N"] + 1
            and row["hold"] == row["M"]
            and row["cause"] == CAUSE_SEQ_ACK
            and row["capture"] == row["smcen"]
        ), (
            f"{chk} FAIL: {_text(row)}; want the cool reset {k + 1} to {k + ACK_SYNC_BOUND} "
            f"clk_ref_i edges after the trigger edge, before the timeout at {row['N'] + 1}, "
            f"hold={row['M']}, cause seq_ack and capture=0x{row['smcen']:08x}"
        )

    async def body(self) -> None:
        dut = cocotb.top
        assert hasattr(dut, "tb_isolate_req_ack"), "tb_isolate_req_ack missing from tb_top"
        await self.setup()
        dut.tb_isolate_req_ack.value = 0
        cause0, capture0 = await self.read_record("IDLE")
        assert cause0 == CAUSE_NONE and capture0 == 0, (
            f"before any sequence cool_reset_cause={CAUSE_NAME[cause0]} capture=0x{capture0:08x}"
        )
        self.mon.start()
        try:
            # Pair 1: a sequence that ends on its acknowledges and keeps them high, then a
            # sequence with the same mask after the input went low.
            carry_ack = await self.ack_leg(
                "CARRY_ACK",
                LONG_N,
                HOLD_M,
                MASK,
                {EARLY_K: MASK},
                in_hold=_leave_high,
                keep_ack=True,
            )
            self._want_exit(CHK_REDRIVE, carry_ack, EARLY_K)
            self._carried(carry_ack, MASK)
            stale_ack = await self.ack_leg(
                "NEXT_AFTER_ACK",
                TIMEOUT_N,
                HOLD_M,
                MASK,
                {},
                pre_ack=MASK,
                pre_ack_drop=DROP_BEFORE_TRIGGER,
                carried=True,
            )
            self._want_stale_timeout(stale_ack, MASK)

            # The subsystems drive the acknowledges again inside the wait, and the next
            # sequence starts with them still high: the path is live after the timeout.
            redrive = await self.ack_leg(
                "REDRIVE",
                LONG_N,
                HOLD_M,
                MASK,
                {EARLY_K: MASK},
                in_hold=_leave_high,
                keep_ack=True,
            )
            self._want_exit(CHK_REDRIVE, redrive, EARLY_K)
            self._carried(redrive, MASK)
            held = await self.ack_leg("HELD", LONG_N, HOLD_M, MASK, {}, pre_ack=MASK, carried=True)
            self._want_exit(CHK_LIVE, held, 0)
            assert (
                held["carried"]
                and held["ack_seen"] == MASK
                and not held["driven"]
                and held["ack_at_fall"] == MASK
            ), f"HELD: the acknowledge input changed between the two sequences: {held}"

            # Pair 2: a sequence that times out with three of four enabled lanes high and keeps
            # them high, then a sequence that enables exactly those three lanes after the input
            # went low.
            carry_to = await self.ack_leg(
                "CARRY_TIMEOUT",
                TIMEOUT_N,
                HOLD_M,
                MASK,
                {10: PARTIAL},
                in_hold=_leave_high,
                keep_ack=True,
            )
            assert (
                carry_to["pre"] == TIMEOUT_N + 1
                and carry_to["hold"] == HOLD_M
                and carry_to["cause"] == CAUSE_SEQ_TIMEOUT
                and carry_to["capture"] == PARTIAL
            ), f"CARRY_TIMEOUT: want a timeout that captured 0x{PARTIAL:08x}: {_text(carry_to)}"
            self._carried(carry_to, PARTIAL)
            stale_to = await self.ack_leg(
                "NEXT_AFTER_TIMEOUT",
                TIMEOUT_N,
                HOLD_M,
                PARTIAL,
                {},
                pre_ack=PARTIAL,
                pre_ack_drop=DROP_BEFORE_TRIGGER,
                carried=True,
            )
            self._want_stale_timeout(stale_to, PARTIAL)

            # A sequence that times out with the input low, so the record reads seq_timeout
            # and capture 0, and whose acknowledges all rise inside its cool-reset hold. The
            # next sequence starts with them high and must overwrite both record fields.
            raised = await self.ack_leg(
                "TIMEOUT_THEN_RAISE",
                TIMEOUT_N,
                HOLD_M,
                MASK,
                {},
                in_hold=_raise_all,
                keep_ack=True,
            )
            assert (
                raised["pre"] == TIMEOUT_N + 1
                and raised["hold"] == HOLD_M
                and raised["cause"] == CAUSE_SEQ_TIMEOUT
                and raised["capture"] == 0
                and raised["ack_at_fall"] == 0
                and raised["ack_left"] == MASK
            ), (
                f"TIMEOUT_THEN_RAISE: want a timeout with the input low at the cool-reset fall, "
                f"capture 0 (reset_unit.rdl: the capture holds the input as captured when the "
                f"sequence asserted the cool reset) and 0x{MASK:08x} left on the input: "
                f"{_text(raised)}, ack_at_fall=0x{raised['ack_at_fall']:08x}, "
                f"ack_left=0x{raised['ack_left']:08x}"
            )
            held_to = await self.ack_leg(
                "HELD_AFTER_TIMEOUT", LONG_N, HOLD_M, MASK, {}, pre_ack=MASK, carried=True
            )
            self._want_exit(CHK_LIVE, held_to, 0)
            assert (
                held_to["carried"]
                and held_to["ack_seen"] == MASK
                and not held_to["driven"]
                and held_to["ack_at_fall"] == MASK
            ), f"HELD_AFTER_TIMEOUT: the acknowledge input changed between the sequences: {held_to}"
        finally:
            self.mon.stop()
            dut.tb_isolate_sequence_trigger.value = 0
            dut.tb_isolate_req_ack.value = 0
        await self.clear_isolation_setup()

        cocotb.log.info(
            "%s: after the input carried the acknowledges of the sequence before through its "
            "cool reset and went low %d clk_ref_i edges before the trigger, the delay was the "
            "full N+1=%d, the cause seq_timeout and the capture 0: %s (after %s) | %s (after %s)",
            CHK_STALE,
            DROP_BEFORE_TRIGGER,
            TIMEOUT_N + 1,
            _text(stale_ack),
            _text(carry_ack),
            _text(stale_to),
            _text(carry_to),
        )
        cocotb.log.info(
            "%s: with every enabled acknowledge raised on edge %d of the wait the cool reset "
            "fell before the timeout N+1=%d and recorded seq_ack, before and after the sequence "
            "that timed out: %s | %s",
            CHK_REDRIVE,
            EARLY_K,
            LONG_N + 1,
            _text(carry_ack),
            _text(redrive),
        )
        cocotb.log.info(
            "%s: with the acknowledges left high from the sequence before, through its cool "
            "reset and up to this trigger, the cool reset fell 1 to %d clk_ref_i edges after "
            "the trigger edge and recorded seq_ack: %s. The same after a sequence that timed out "
            "with the input low (record seq_timeout, capture 0) and whose acknowledges rose "
            "inside its cool-reset hold, so the record was overwritten in both fields: %s "
            "(after %s)",
            CHK_LIVE,
            ACK_SYNC_BOUND,
            _text(held),
            _text(held_to),
            _text(raised),
        )
