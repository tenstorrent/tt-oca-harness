# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""``ISOLATE_REQ_VIS.cool_reset_cause`` and ``ISOLATE_REQ_ACK_CAPTURE`` across every reset kind.

``reset_unit.rdl``: ``cool_reset_cause`` is the cause of the most recent cool reset (0 none,
1 pin, 2 seq_ack, 3 seq_timeout), held through the cool reset, overwritten by the next one and
cleared only by the cold reset; ``ISOLATE_REQ_ACK_CAPTURE`` is ``isolate_req_ack_i`` as captured
when the isolation sequence asserted the cool reset, overwritten by the next isolation sequence
and cleared only by the cold reset; a trigger edge that arrives before the cool-reset hold ends
is ignored. Programmer's Guide "Identifying the Reset at Boot": a cold reset reads none with
``isolate_req_pin`` 0, a cold reset under board isolation reads none with ``isolate_req_pin`` 1,
and a JTAG cool-reset override is not recorded and leaves both registers unchanged.
``clk_rst.adoc`` "Timing and Recovery": both registers are reset only by the cold reset.

The graded legs run in one order so that each one starts from a record the leg before left and
that differs from the value the leg must produce or keep: a pin cool reset, a timed-out sequence
with a second trigger edge inside its hold while every acknowledge is high, a warm reset from
the SEP watchdog input, a JTAG cool-reset override, a pin cool reset, three sequences, a cold
reset, a pin cool reset and a cold reset under the isolation pin. ``BP_COOL_RESET_N_I`` is
``rst_cool_ni`` of the bench; its low time is longer than the 32-sample de-glitch of
``clk_rst.adoc``.

Two legs are measured and logged, not compared, because no document states their outcome: the
record after a pin fall inside the hold of an acknowledged sequence (``OBS-COOL-CAUSE-HOLD-PIN``)
and the record after a cold reset that is released while the cool-reset pin is still low
(``OBS-COOL-CAUSE-COLD-PIN-LOW``).
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import RisingEdge

from .smc_addr_map import jtag_smc_reset_ctrl_bit, reset_unit_u32
from .smc_flr_sequencer_single_pulse_test_seq import SYNC_ALLOWANCE, VIS_PIN, VIS_REG
from .smc_isolate_ack_exit_test_seq import (
    ACK_CAPTURE_REG,
    CAUSE_NAME,
    CAUSE_NONE,
    CAUSE_PIN,
    CAUSE_SEQ_ACK,
    CAUSE_SEQ_TIMEOUT,
    MASK,
    SMCEN_REG,
    SmcIsoAckSeq,
    _int,
    cause_of,
)
from .smc_isolate_pin_utils import await_skip_mem_repair, drive_isolate_pin

#: clk_ref_i cycles the cool-reset pin is held low: past the 32-sample de-glitch.
PIN_LOW_REF = 64
#: Counts of the sequence legs; the hold outlasts a de-glitched pin fall or a second trigger
#: edge placed inside it.
SEQ_N = 96
SEQ_M = 400
#: clk_ref_i edge, after the trigger edge, on which the sequence legs drive their acknowledges.
ACK_K = 20
#: Lanes the timed-out leg acknowledges: one enabled lane of four.
PARTIAL_ACK = 0x1
#: clk_ref_i cycles into the hold at which the in-hold stimulus starts.
IN_HOLD_START = 32
#: clk_ref_i cycles the trigger is held low to form the second edge.
EDGE_LOW_REF = 8
#: clk_ref_i edges watched after the release for a second, queued pulse.
REQUEUE_WATCH_REF = SEQ_N + SEQ_M + SYNC_ALLOWANCE
#: clk_ref_i cycles the cold reset and the JTAG override are held.
COLD_LOW_REF = 256
JTAG_LOW_REF = 64
#: clk_smc_i cycles the SEP watchdog reset input is held low.
WDT_LOW_SMC = 64
_WARM_FALL_BOUND_SMC = 20_000
_WARM_BACK_BOUND_SMC = 50_000

#: Reset value of ISOLATE_REQ_SMCEN_REG, from the header generated from ``reset_unit.rdl``.
SMCEN_RESET = reset_unit_u32("RESET_UNIT__ISOLATE_REQ_SMCEN_REG__ISOLATE_REQ_SMCEN_REG_reset")

CHK_PIN = "CHK-COOL-CAUSE-PIN"
OBS_HOLD_PIN = "OBS-COOL-CAUSE-HOLD-PIN"
OBS_COLD_PIN_LOW = "OBS-COOL-CAUSE-COLD-PIN-LOW"
CHK_FIRST = "CHK-COOL-CAUSE-FIRST-SEQUENCE"
CHK_PERSIST = "CHK-COOL-CAUSE-PERSIST"
CHK_OVERWRITE = "CHK-COOL-CAUSE-OVERWRITE"
CHK_COLD = "CHK-COOL-CAUSE-COLD-CLEAR"


def _rec(cause: int, capture: int) -> str:
    return f"cause={CAUSE_NAME[cause]} capture=0x{capture:08x}"


class smc_cool_reset_cause_record_test_seq(SmcIsoAckSeq):
    """The two records after each reset kind, read once the warm domain is back."""

    def __init__(self, name: str = "smc_cool_reset_cause_record_test_seq") -> None:
        super().__init__(name)
        self.resets = 0

    async def _warm_cycle(self, label: str) -> None:
        """Wait for the warm reset to fall (the monitor was armed before the cause) and return."""
        dut = cocotb.top
        mon = self.mon
        for _ in range(_WARM_FALL_BOUND_SMC):
            if mon.warm_falls:
                break
            await RisingEdge(dut.clk_smc_i)
        assert mon.warm_falls > 0, f"{label}: the warm smc-clock reset never fell"
        for _ in range(_WARM_BACK_BOUND_SMC):
            await RisingEdge(dut.clk_smc_i)
            if (_int(dut.tb_rst_warm_smc_clk_n) & 1) == 1:
                break
        else:
            raise AssertionError(f"{label}: the warm smc-clock reset did not release")
        self.resets += 1

    async def _pin_cool(self, label: str) -> tuple[int, int]:
        dut = cocotb.top
        self.mon.arm()
        dut.rst_cool_ni.value = 0
        await self.ref(PIN_LOW_REF)
        dut.rst_cool_ni.value = 1
        await self._warm_cycle(label)
        return await self.read_record(label)

    async def _wdt_warm(self, label: str) -> tuple[int, int]:
        dut = cocotb.top
        self.mon.arm()
        dut.tb_sep_wdt_reset_n.value = 0
        for _ in range(WDT_LOW_SMC):
            await RisingEdge(dut.clk_smc_i)
        dut.tb_sep_wdt_reset_n.value = 1
        await self._warm_cycle(label)
        assert not self.mon.falls, f"{label}: the watchdog warm reset pulsed the cool reset"
        return await self.read_record(label)

    async def _jtag_cool(self, label: str) -> tuple[int, int]:
        dut = cocotb.top
        ovrd = 1 << jtag_smc_reset_ctrl_bit("cool_reset_n_ovrd")
        val = 1 << jtag_smc_reset_ctrl_bit("cool_reset_n_val")
        assert _int(dut.tb_jtag_reset_ctrl) == 0, f"{label}: the JTAG override is not idle"
        self.mon.arm()
        dut.tb_jtag_reset_ctrl.value = ovrd
        await self.await_cool(0, SYNC_ALLOWANCE, f"{label}_COOL_ASSERT")
        await self.ref(JTAG_LOW_REF)
        dut.tb_jtag_reset_ctrl.value = ovrd | val
        await self.await_cool(1, SYNC_ALLOWANCE, f"{label}_COOL_RELEASE")
        dut.tb_jtag_reset_ctrl.value = 0
        await self._warm_cycle(label)
        return await self.read_record(label)

    async def _cold(self, label: str, *, cool_pin_low: bool) -> int:
        """Cold reset; returns ISOLATE_REQ_VIS. The monitor is stopped across it."""
        dut = cocotb.top
        self.mon.stop()
        dut.rst_cold_ni.value = 0
        await self.ref(COLD_LOW_REF // 2)
        if cool_pin_low:
            dut.rst_cool_ni.value = 0
        await self.ref(COLD_LOW_REF // 2)
        dut.rst_cold_ni.value = 1
        if cool_pin_low:
            # The pin is still low when the cold reset releases, and rises later.
            await self.ref(COLD_LOW_REF)
            assert (_int(dut.rst_cool_ni) & 1) == 0, f"{label}: the cool-reset pin is not low"
            dut.rst_cool_ni.value = 1
        for _ in range(_WARM_BACK_BOUND_SMC):
            await RisingEdge(dut.clk_smc_i)
            if (_int(dut.tb_rst_warm_smc_clk_n) & 1) == 1:
                break
        else:
            raise AssertionError(f"{label}: the warm smc-clock reset did not release")
        await self.wait_fuse_sense_done()
        self.resets += 1
        self.mon.arm()
        self.mon.start()
        return await self.csr_read(f"VIS_{label}", VIS_REG)

    async def _pin_in_hold(self) -> None:
        dut = cocotb.top
        dut.tb_isolate_req_ack.value = 0
        await self.ref(IN_HOLD_START)
        assert self.cool() == 0, "HOLD_PIN: the hold ended before the pin fall"
        dut.rst_cool_ni.value = 0
        await self.ref(PIN_LOW_REF)
        assert self.cool() == 0, "HOLD_PIN: the hold ended while the pin was low"
        dut.rst_cool_ni.value = 1
        await self.ref(PIN_LOW_REF)
        assert self.cool() == 0, "HOLD_PIN: the hold ended before the de-glitched pin rose"

    async def _edge_in_hold(self) -> None:
        dut = cocotb.top
        await self.ref(IN_HOLD_START)
        # Every enabled acknowledge high: a queued second sequence would end at once as seq_ack.
        dut.tb_isolate_req_ack.value = MASK
        await self.ref(EDGE_LOW_REF)
        dut.tb_isolate_sequence_trigger.value = 0
        await self.ref(EDGE_LOW_REF)
        assert self.cool() == 0, "SECOND_EDGE: the hold ended before the second trigger edge"
        dut.tb_isolate_sequence_trigger.value = 1

    async def body(self) -> None:
        dut = cocotb.top
        for name in ("tb_isolate_req_ack", "tb_jtag_reset_ctrl", "tb_sep_wdt_reset_n"):
            assert hasattr(dut, name), f"{name} missing from tb_top"
        await self.setup()
        dut.tb_isolate_req_ack.value = 0
        idle = await self.read_record("IDLE")
        assert idle == (CAUSE_NONE, 0), f"before any reset the record reads {_rec(*idle)}"

        self.mon.start()
        try:
            # 1. Pin cool reset.
            pin1 = await self._pin_cool("PIN1")
            assert pin1 == (CAUSE_PIN, 0), (
                f"{CHK_PIN} FAIL: after rst_cool_ni low for {PIN_LOW_REF} clk_ref_i cycles the "
                f"record reads {_rec(*pin1)}, want cause=pin capture=0x00000000"
            )

            # 2. Acknowledged sequence; the pin falls and rises inside its hold. No document
            #    states whether that pin fall is recorded, so the record is logged only.
            hold_pin = await self.ack_leg(
                "HOLD_PIN", SEQ_N, SEQ_M, MASK, {ACK_K: MASK}, in_hold=self._pin_in_hold
            )

            # 3. Timed-out sequence with one lane acknowledged; a second trigger edge lands in
            #    its hold with every enabled acknowledge high.
            first = await self.ack_leg(
                "SECOND_EDGE",
                SEQ_N,
                SEQ_M,
                MASK,
                {ACK_K: PARTIAL_ACK},
                in_hold=self._edge_in_hold,
                watch=REQUEUE_WATCH_REF,
            )
            got = (first["cause"], first["capture"])
            pos = [e for e, _ in first["posedges"]]
            in_hold = [e for e in pos[1:] if first["falls"][0] < e < first["rises"][0]]
            assert len(pos) == 2 and len(in_hold) == 1, (
                f"{CHK_FIRST} FAIL: want two synchronized trigger edges, the second inside the "
                f"hold; edges {pos}, cool reset low over {first['falls']}..{first['rises']}"
            )
            assert got == (CAUSE_SEQ_TIMEOUT, PARTIAL_ACK) and first["pre"] == SEQ_N + 1, (
                f"{CHK_FIRST} FAIL: a second trigger edge at clk_ref_i edge {in_hold[0]} inside "
                f"the hold (cool reset low over {first['falls']}..{first['rises']}), with every "
                f"enabled acknowledge high, left {_rec(*got)} pre={first['pre']}; want the first "
                f"sequence's cause=seq_timeout capture=0x{PARTIAL_ACK:08x} pre={SEQ_N + 1}"
            )

            # 4. Warm reset from the SEP watchdog input, then a JTAG cool-reset override.
            wdt = await self._wdt_warm("WDT")
            jtag = await self._jtag_cool("JTAG")
            assert wdt == got and jtag == got, (
                f"{CHK_PERSIST} FAIL: the record {_rec(*got)} read {_rec(*wdt)} after a warm "
                f"reset from tb_sep_wdt_reset_n and {_rec(*jtag)} after a JTAG cool-reset "
                f"override; both must leave it unchanged"
            )

            # 5. The next cool reset overwrites the cause; the next sequence the capture.
            pin2 = await self._pin_cool("PIN2")
            assert pin2[0] == CAUSE_PIN, (
                f"{CHK_OVERWRITE} FAIL: a pin cool reset after {_rec(*got)} left "
                f"{_rec(*pin2)}, want cause=pin"
            )
            seq2 = await self.ack_leg("SEQ2", SEQ_N, SEQ_M, MASK, {ACK_K: MASK})
            got2 = (seq2["cause"], seq2["capture"])
            assert got2 == (CAUSE_SEQ_ACK, MASK), (
                f"{CHK_OVERWRITE} FAIL: an acknowledged sequence after {_rec(*pin2)} left "
                f"{_rec(*got2)}, want cause=seq_ack capture=0x{MASK:08x}"
            )
            # No acknowledge is driven: nothing of the acknowledged sequence may carry over.
            seq3 = await self.ack_leg("SEQ3", SEQ_N, SEQ_M, MASK, {})
            got3 = (seq3["cause"], seq3["capture"])
            assert got3 == (CAUSE_SEQ_TIMEOUT, 0) and seq3["pre"] == SEQ_N + 1, (
                f"{CHK_OVERWRITE} FAIL: a sequence with every acknowledge low after "
                f"{_rec(*got2)} left {_rec(*got3)} pre={seq3['pre']}, want cause=seq_timeout "
                f"capture=0x00000000 pre={SEQ_N + 1}"
            )
            seq4 = await self.ack_leg("SEQ4", SEQ_N, SEQ_M, MASK, {ACK_K: MASK})
            got4 = (seq4["cause"], seq4["capture"])
            assert got4 == (CAUSE_SEQ_ACK, MASK), (
                f"{CHK_OVERWRITE} FAIL: the last sequence left {_rec(*got4)}, want cause=seq_ack "
                f"capture=0x{MASK:08x}"
            )

            # 6. Cold reset.
            vis_cold = await self._cold("COLD", cool_pin_low=False)
            cap_cold = await self.csr_read("ACK_CAPTURE_COLD", ACK_CAPTURE_REG)
            smcen_cold = await self.csr_read("SMCEN_COLD", SMCEN_REG)
            assert vis_cold == 0 and cap_cold == 0 and smcen_cold == SMCEN_RESET, (
                f"{CHK_COLD} FAIL: after a cold reset, from {_rec(*got4)} and "
                f"ISOLATE_REQ_SMCEN_REG=0x{MASK:08x}, ISOLATE_REQ_VIS=0x{vis_cold:x} "
                f"ISOLATE_REQ_ACK_CAPTURE=0x{cap_cold:08x} "
                f"ISOLATE_REQ_SMCEN_REG=0x{smcen_cold:08x}; want cause none, pin 0, capture 0 "
                f"and the mask at its reset value 0x{SMCEN_RESET:08x}"
            )

            # 7. Pin cool reset, then a cold reset with the isolation pin high.
            pin3 = await self._pin_cool("PIN3")
            assert pin3 == (CAUSE_PIN, 0), (
                f"{CHK_PIN} FAIL: after the cold reset a pin cool reset left {_rec(*pin3)}, "
                f"want cause=pin capture=0x00000000"
            )
            drive_isolate_pin(dut, 1)
            await await_skip_mem_repair(dut, 1, "isolation pin high before the cold reset")
            vis_iso = await self._cold("COLD_ISOLATED", cool_pin_low=False)
            cap_iso = await self.csr_read("ACK_CAPTURE_COLD_ISOLATED", ACK_CAPTURE_REG)
            assert vis_iso == VIS_PIN and cause_of(vis_iso) == CAUSE_NONE and cap_iso == 0, (
                f"{CHK_COLD} FAIL: after a cold reset with the isolation pin high, from "
                f"{_rec(*pin3)}, ISOLATE_REQ_VIS=0x{vis_iso:x} "
                f"ISOLATE_REQ_ACK_CAPTURE=0x{cap_iso:08x}; want cause none, isolate_req_pin 1, "
                f"capture 0"
            )
            drive_isolate_pin(dut, 0)
            await await_skip_mem_repair(dut, 0, "isolation pin low again")

            # 8. Pin cool reset, then a cold reset released with the cool-reset pin still low.
            #    No document states what that release records, so the record is logged only.
            pin4 = await self._pin_cool("PIN4")
            assert pin4 == (CAUSE_PIN, 0), (
                f"{CHK_PIN} FAIL: after the second cold reset a pin cool reset left "
                f"{_rec(*pin4)}, want cause=pin capture=0x00000000"
            )
            vis_low = await self._cold("COLD_PIN_LOW", cool_pin_low=True)
            cap_low = await self.csr_read("ACK_CAPTURE_COLD_PIN_LOW", ACK_CAPTURE_REG)
        finally:
            self.mon.stop()
            dut.tb_isolate_sequence_trigger.value = 0
            dut.tb_isolate_req_ack.value = 0
            dut.rst_cool_ni.value = 1
            dut.rst_cold_ni.value = 1
            dut.tb_sep_wdt_reset_n.value = 1
            dut.tb_jtag_reset_ctrl.value = 0
        drive_isolate_pin(dut, None)

        cocotb.log.info(
            "%s: rst_cool_ni low for %d clk_ref_i cycles recorded %s from none and, after each "
            "cold reset, %s and %s",
            CHK_PIN,
            PIN_LOW_REF,
            _rec(*pin1),
            _rec(*pin3),
            _rec(*pin4),
        )
        cocotb.log.info(
            "%s: SMCEN=0x%08x N=%d M=%d, acknowledged on edge %d (pre=%d hold=%d); rst_cool_ni "
            "fell %d cycles into the hold, stayed low %d cycles and rose inside it; the record "
            "read %s after recovery (measured, not compared)",
            OBS_HOLD_PIN,
            MASK,
            SEQ_N,
            SEQ_M,
            ACK_K,
            hold_pin["pre"],
            hold_pin["hold"],
            IN_HOLD_START,
            PIN_LOW_REF,
            _rec(hold_pin["cause"], hold_pin["capture"]),
        )
        cocotb.log.info(
            "%s: SMCEN=0x%08x N=%d M=%d with lane mask 0x%x acknowledged timed out at pre=%d; "
            "a second trigger edge reached the synchronizer at clk_ref_i edge %d, inside the hold "
            "(cool reset low over %s..%s), with every enabled acknowledge high; one pulse in the "
            "%d edges watched after the release and the record read %s",
            CHK_FIRST,
            MASK,
            SEQ_N,
            SEQ_M,
            PARTIAL_ACK,
            first["pre"],
            in_hold[0],
            first["falls"],
            first["rises"],
            REQUEUE_WATCH_REF,
            _rec(*got),
        )
        cocotb.log.info(
            "%s: the record %s read %s after a warm reset from tb_sep_wdt_reset_n (no cool pulse) "
            "and %s after a JTAG cool-reset override held %d clk_ref_i cycles",
            CHK_PERSIST,
            _rec(*got),
            _rec(*wdt),
            _rec(*jtag),
            JTAG_LOW_REF,
        )
        cocotb.log.info(
            "%s: from %s a pin cool reset read %s (capture not graded here), an acknowledged "
            "sequence %s, a sequence with every acknowledge low %s at pre=%d, and an "
            "acknowledged sequence %s",
            CHK_OVERWRITE,
            _rec(*got),
            _rec(*pin2),
            _rec(*got2),
            _rec(*got3),
            seq3["pre"],
            _rec(*got4),
        )
        cocotb.log.info(
            "%s: from %s and ISOLATE_REQ_SMCEN_REG=0x%08x a cold reset read ISOLATE_REQ_VIS=0x%x "
            "ISOLATE_REQ_ACK_CAPTURE=0x%08x ISOLATE_REQ_SMCEN_REG=0x%08x; from %s a cold reset "
            "with the isolation pin high read ISOLATE_REQ_VIS=0x%x (cause none, isolate_req_pin "
            "1) ISOLATE_REQ_ACK_CAPTURE=0x%08x",
            CHK_COLD,
            _rec(*got4),
            MASK,
            vis_cold,
            cap_cold,
            smcen_cold,
            _rec(*pin3),
            vis_iso,
            cap_iso,
        )
        cocotb.log.info(
            "%s: from %s a cold reset released with rst_cool_ni low, the pin rising %d clk_ref_i "
            "cycles later, read ISOLATE_REQ_VIS=0x%x (cause %s) ISOLATE_REQ_ACK_CAPTURE=0x%08x "
            "(measured, not compared)",
            OBS_COLD_PIN_LOW,
            _rec(*pin4),
            COLD_LOW_REF,
            vis_low,
            CAUSE_NAME[cause_of(vis_low)],
            cap_low,
        )
