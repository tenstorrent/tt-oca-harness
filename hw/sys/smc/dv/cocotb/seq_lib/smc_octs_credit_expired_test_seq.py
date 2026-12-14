# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""The OCTS timer's CREDIT_EXPIRED register as a secondary that stops receiving credits.

`system_timer_octs.rdl` describes `CREDIT_EXPIRED.MAX_CYCLES_EXPIRED` as the
maximum number of clock cycles since a count credit expired, on a secondary
only: a secondary that has not received a credit pulse in a while shows a high
value. "To reset the value of this register, write anything to it."

The timer is strapped SECONDARY and given a sync and two credits, as
`smc_octs_dual_sync_test` does, and then no more credits. The register has to
grow while the credits stay away.

`hw/ip/system_timer_octs/doc/architecture.adoc`, OCTS credit management, has a
secondary's "Counting pauses once the credit limit is reached", so
`TIMER_COUNT_LO` has to read the same value at the two starved samples, which
are taken 40 and 80 credit periods after the last credit. The same document:
"On each credit edge, a secondary advances its expected count by
`CTRL.CREDIT_VAL` and replaces its actual count with that expected value" and
"The count therefore stops at the value the next credit edge sets". So one
late credit has to advance `TIMER_COUNT_LO` by exactly `CREDIT_VAL` once the
count has stopped again. That advance is what shows the late credit reached
the timer; the register has to keep its maximum through it, and a write then
has to bring it back below that maximum.

The bench helper that drives the late credit drives a sync-load pulse first.
`STATUS.SYNCED` is read set before it: "While it is 1, further sync-load
pulses are ignored" (`system_timer_octs.rdl`).

Bench bound: the count is read `LATE_SETTLE_CYCLES` `clk_smc_i` after the
helper returns. No document gives the latency from the credit pad to the
timer; the wait is the bench's allowance for the pad and the synchronizer,
as in `smc_octs_dual_sync_test`, plus the `CREDIT_VAL` cycles the count takes
to reach its new stop at `STEP` 1.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from .smc_addr_map import _field_mask, smc_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_octs_dual_sync_test_seq import (
    _OCTS_COUNT_LO,
    _OCTS_CREDIT_VAL,
    _OCTS_CTRL,
    _OCTS_CTRL_VAL,
    _OCTS_H,
    _OCTS_PRESET_HI,
    _OCTS_PRESET_LO,
    _OCTS_PRESET_VAL,
    _OCTS_PULSE_WIDTH,
    _OCTS_SETTLE_CYCLES,
    _OCTS_STATUS,
    _OCTS_STATUS_MODE,
    _OCTS_TIMER_GPIO_ENABLE,
)
from .smc_octs_sync_bfm import drive_secondary_sync_then_credits

CREDIT_EXPIRED = smc_addr("SMC_TOP_SMC_SYSTEM_TIMER_OCTS_CREDIT_EXPIRED_BASE_ADDR")
#: Bench bound, not a documented latency: how long the credits stay away before
#: and between the two starved samples, in SMC clocks. It must cover the pad, the
#: synchronizer and the CREDIT_VAL counting cycles of the last credit; it is 40
#: times CREDIT_VAL.
STARVE_CYCLES = 40 * _OCTS_CREDIT_VAL
#: Bench bound, not a documented latency: clk_smc_i cycles between the end of
#: the late credit's injection and the count read. It allows for the pad and
#: the synchronizer (the allowance smc_octs_dual_sync_test uses) and for the
#: CREDIT_VAL cycles the count takes to reach its new stop at STEP 1.
LATE_SETTLE_CYCLES = _OCTS_CREDIT_VAL + _OCTS_SETTLE_CYCLES
_STATUS_SYNCED = _field_mask(_OCTS_H, "SYSTEM_TIMER_OCTS__STATUS__SYNCED_bm")


class smc_octs_credit_expired_test_seq(SmcCsrSeq):
    """Starve a secondary of credits, watch CREDIT_EXPIRED grow, and reset it by a write."""

    async def body(self) -> None:
        dut = cocotb.top
        clk = dut.clk_smc_i
        dut.tb_chiplet_is_primary.value = 0
        dut.tb_octs_sync_load_ext.value = 0
        dut.tb_octs_cnt_credit_ext.value = 0
        await ClockCycles(clk, 8)
        await self.csr_write("OCTS_CTRL", _OCTS_CTRL, _OCTS_CTRL_VAL)
        await self.csr_write("OCTS_GPIO_ENABLE", _OCTS_TIMER_GPIO_ENABLE, 1)
        await self.csr_write("OCTS_PRESET_LO", _OCTS_PRESET_LO, _OCTS_PRESET_VAL)
        await self.csr_write("OCTS_PRESET_HI", _OCTS_PRESET_HI, 0)
        status = await self.csr_read("OCTS_STATUS", _OCTS_STATUS)
        assert status & _OCTS_STATUS_MODE, f"STATUS.MODE is not SECONDARY (0x{status:08x})"

        await drive_secondary_sync_then_credits(
            dut,
            clk,
            pulse_width=max(4, _OCTS_PULSE_WIDTH + 2),
            num_credits=2,
            credit_gap_cycles=_OCTS_CREDIT_VAL + 4,
        )
        await ClockCycles(clk, STARVE_CYCLES)
        early = await self.csr_read("EXPIRED_EARLY", CREDIT_EXPIRED)
        count_early = await self.csr_read("COUNT_EARLY", _OCTS_COUNT_LO)
        await ClockCycles(clk, STARVE_CYCLES)
        late = await self.csr_read("EXPIRED_LATE", CREDIT_EXPIRED)
        count_late = await self.csr_read("COUNT_LATE", _OCTS_COUNT_LO)
        assert count_early == count_late, (
            f"TIMER_COUNT_LO read 0x{count_early:x} then 0x{count_late:x}, {STARVE_CYCLES} and "
            f"{2 * STARVE_CYCLES} clk_smc_i after the last credit with no credit in between; a "
            f"secondary's counting pauses once the credit limit is reached"
        )
        assert 0 < early < late, (
            f"CREDIT_EXPIRED read 0x{early:x} then 0x{late:x} while no credit arrived; a "
            f"starved secondary's count grows"
        )
        # One more credit restarts the live count; the register keeps its maximum. The helper
        # drives a sync-load pulse before the credit, which a synced secondary ignores.
        synced = await self.csr_read("STATUS_SYNCED", _OCTS_STATUS)
        assert synced & _STATUS_SYNCED, (
            f"STATUS.SYNCED clear before the late credit (0x{synced:08x}); the sync-load pulse "
            f"the helper drives ahead of the credit would load the preset"
        )
        await drive_secondary_sync_then_credits(
            dut,
            clk,
            pulse_width=max(4, _OCTS_PULSE_WIDTH + 2),
            num_credits=1,
            credit_gap_cycles=_OCTS_CREDIT_VAL + 4,
        )
        await ClockCycles(clk, LATE_SETTLE_CYCLES)
        held = await self.csr_read("EXPIRED_HELD", CREDIT_EXPIRED)
        count_held = await self.csr_read("COUNT_HELD", _OCTS_COUNT_LO)
        assert count_held - count_late == _OCTS_CREDIT_VAL, (
            f"TIMER_COUNT_LO read 0x{count_late:x} before the late credit and 0x{count_held:x} "
            f"more than {LATE_SETTLE_CYCLES} clk_smc_i after its injection ended; a credit edge "
            f"advances a secondary's count by CREDIT_VAL ({_OCTS_CREDIT_VAL}) and the count "
            f"stops there. Premise (bench bound): {LATE_SETTLE_CYCLES} clk_smc_i cover the pad, "
            f"the synchronizer and the {_OCTS_CREDIT_VAL} counting cycles. DUT cause: the "
            f"credit did not reach the timer or moved the count by another amount"
        )
        assert held >= late, (
            f"CREDIT_EXPIRED dropped from 0x{late:x} to 0x{held:x} when a credit arrived; it "
            f"holds the maximum until written"
        )
        await self.csr_write("EXPIRED_RESET", CREDIT_EXPIRED, 0xFFFF_FFFF)
        after = await self.csr_read("EXPIRED_AFTER", CREDIT_EXPIRED)
        assert after < late, (
            f"CREDIT_EXPIRED read 0x{after:x} after the write, not below the 0x{late:x} maximum "
            f"it held; a write resets it"
        )
        dut.tb_chiplet_is_primary.value = 1
        await ClockCycles(clk, 8)
        cocotb.log.info(
            "CHK-OCTS-CREDIT-EXPIRED: on a SECONDARY starved of credits CREDIT_EXPIRED grew "
            "from 0x%x to 0x%x with TIMER_COUNT_LO at 0x%x on both reads, held 0x%x after a "
            "late credit (STATUS.SYNCED set before it) advanced TIMER_COUNT_LO by CREDIT_VAL to "
            "0x%x, read more than %d clk_smc_i after the injection (bench bound), and a write "
            "then brought it back to 0x%x",
            early,
            late,
            count_late,
            held,
            count_held,
            LATE_SETTLE_CYCLES,
            after,
        )
