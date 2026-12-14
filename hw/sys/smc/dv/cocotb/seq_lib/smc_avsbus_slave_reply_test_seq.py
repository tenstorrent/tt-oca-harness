# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""An AVSBus slave that answers bit by bit, and the replies no level on sdata can give.

Every other AVSBus leaf holds the sdata pad at a level, so the controller only
ever receives all-zero replies (acknowledge 0, frame valid, CRC 000) or
all-one replies (frame not valid). This leaf puts a minimal responder on the
pad instead: it watches the master subframes the DUT drives on mdata and,
during the subframe that follows each one, shifts out a reply word chosen by
the leg, one bit per AVS clock, most significant first. The frame format is
`interface.adoc` "AVSBus Slave Subframe": acknowledge in [31:30], frame valid
(0 = valid) in [29], status in [28:24], data in [23:8], reserved [7:3] and a
CRC-3 in [2:0].

`interface.adoc` gives the CRC-3 polynomial, x^3 + x + 1 over bits [31:3].
The responder does not use it: `architecture.adoc` says a reply that fails
the check does not update `AVS_LATEST_SLAVE_SUBFRAME`, and with `MAX_RETRIES`
at 0 the failing reply is still delivered to the readback FIFO. So each reply
shape is sent once with each of the eight CRC codes, and the DUT names the one
it accepts: exactly one of the eight must update `AVS_LATEST_SLAVE_SUBFRAME`,
and the other seven must reach `AVS_READBACK` without doing so. The accepted
code is then used for the legs that need a reply the controller believes.

Reply shapes and what each leg requires:

* **Good, acknowledge 0**: `AVS_READBACK`, `AVS_LATEST_SLAVE_SUBFRAME` and
  `AVS_SLAVE_STATUS` all carry the word the responder sent.
* **Acknowledge 1 (resource unavailable), every time**: with `MAX_RETRIES` at
  2 the controller sends the same command three times, `TOTAL_RETRIES` rises
  by 2 and `MAX_RETRIES_ATTEMPTED_INT` is raised. Its mask is the only one
  cleared, read back as written: the interrupt line is low before the
  replies, high once the source is set, and low again when the source is
  masked while still set.
* **Acknowledge 2 (bad CRC), then good**: one retry, then the good reply is
  delivered and no retry interrupt is raised.
* **Acknowledge 3 (bad data)**: not a retry code; delivered at once, with
  `AVS_SLAVE_STATUS` showing acknowledge 3.
* **Frame not valid**: `SLAVE_UNRESPONSIVE_INT`, again the only source
  unmasked, with the same three samples of the interrupt line.
* **A buffered reply**: two commands back to back, the first acknowledged 1,
  so its retry is made while the second one's reply waits. With the reply
  that waited good, the controller delivers it after the retry. With it
  acknowledged 1 and `MAX_RETRIES` cleared while the retry is on the wire,
  the controller has no budget left for it and delivers it as it is.
* **A full readback FIFO**: `architecture.adoc` says the master launches no
  further commands while the readback FIFO is full. With every reply left
  unread, the commands queued after it must wait with no subframe on the
  wire; a slave resync is forced while they wait and has to run on the FSM
  probe with the FIFO still full afterwards. The waiting commands may launch
  only after the first pop, and every command must complete with its reply
  intact and nothing left over.
* **A slave interrupt**: sdata held low while the bus is idle raises
  `AVS_SLAVE_ISSUED_INTERRUPT`, the only source unmasked, the interrupt line
  follows that mask, and the clear register clears it.
* **A command launched during a slave interrupt**: sdata is held low long
  enough to raise the interrupt, and a command queued while it is still low
  has to launch and read back its reply intact.
* **A readback overflow**: with one readback slot left, a retried pair's
  good retry reply takes it and the reply that waited behind the retry meets
  a full FIFO. `READBACK_OVERFLOW_INT` has to set, the interrupt line has to
  follow its mask alone, and the waiting reply is the one dropped: the FIFO
  holds exactly the prefill and the retried reply, and once the bus is idle
  nothing more has arrived and no further subframe has gone out.
* **The duty-cycle numerator alone**: with the divisor left as it reads, only
  the numerator changes, to a quarter and back to its reset value, each a
  single write, and the clock at the pad has to show the high fraction
  `interface.adoc` gives for each setting.
* **A resync requested while busy**: a slave resync is forced after the first
  commands are queued, with more queued behind it. The resync has to run on
  the FSM probe after at least one command has launched and before the last
  one has, and every command must be answered intact with nothing left over.
  `AVS_READBACK` read with the FIFO empty must then be refused.
* **Three FIFO interrupts, one at a time**: with both FIFOs full, one
  `AVS_CMD` write more has to complete with an error response
  (`architecture.adoc`), and `READBACK_FIFO_FULL`, `CMD_FIFO_FULL` and
  `CMD_FIFO_OVERFLOW` are all set. The AVSBus interrupt line has to be low
  with every source masked and high with each of the three unmasked on its
  own. Every reply then drains intact, and the refused command is dropped:
  one master subframe per accepted command and an empty readback FIFO once
  the bus is idle. The write more carries a command that differs from the
  queued ones in every field, so neither a late launch of it nor its word
  stored over a queued one can pass; the subframes are compared as a multiset,
  since no document sentence fixes the order the command FIFO gives its words
  out in.

A forced resync is told from a periodic one by its timing. `RESYNC_INTERVAL`
is held at its largest value for the whole leaf, and `architecture.adoc` counts
the interval from the end of the previous resync, so an episode that begins
sooner than that after the one before it cannot be periodic. One forced
resync at the start gives the FSM probe a first episode to count from.

The leg order is fixed and every expectation follows from the documents; the
responder's reply queue is consumed one word per master subframe it sees.
"""

from __future__ import annotations

from collections import deque

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge, Timer
from cocotb.utils import get_sim_time
from env.smc_sys_axi_agent import SmcSysAxiItem, SmcSysAxiOp

from .smc_addr_map import smc_addr
from .smc_avsbus_protocol_utils import (
    AVS_BUS_IS_IDLE_BM,
    AVS_CFG_0,
    AVS_CFG_1,
    AVS_CMD,
    AVS_FIFOS_STATUS,
    AVS_INTERRUPT,
    AVS_INTERRUPT_CLEAR,
    AVS_INTERRUPT_MASK,
    AVS_NORMAL_STATUS,
    CMD_CODE_BM,
    CMD_DATA_BM,
    CMD_FIFO_EMPTY_BM,
    CMD_GRP_BM,
    CMD_TYPE_READ,
    MASTER_IS_RETRYING_BM,
    MAX_RETRIES_ATTEMPTED_BM,
    MAX_RETRIES_BM,
    MAX_RETRIES_BP,
    R_OR_W_BM,
    RAIL_SEL_BM,
    RB_FIFO_DEPTH,
    RB_FIFO_OCCUPIED_BM,
    RB_FIFO_OCCUPIED_BP,
    READ_CMD_DATA,
    READBACK_HAS_DATA_BM,
    RESYNC_INTERVAL_BM,
    SLAVE_UNRESPONSIVE_BM,
    TOTAL_RETRIES_BM,
    TOTAL_RETRIES_BP,
    avs_field,
    build_avs_cmd,
    expected_master_subframe,
    fifo_field,
)
from .smc_avsbus_protocol_utils import AVS_READBACK as AVS_READBACK_REG
from .smc_avsbus_resync_force_test_seq import RESYNC
from .smc_avsbus_resync_force_test_seq import _Probes as AvsResyncProbes
from .smc_csr_seq_utils import SmcCsrSeq

AXI_RESP_OKAY = 0

AVS_LATEST = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_LATEST_SLAVE_SUBFRAME_BASE_ADDR")
AVS_SLAVE_STATUS = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_SLAVE_STATUS_BASE_ADDR")

SLAVE_ACK_BM = avs_field("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_ACK_bm")
SLAVE_ACK_BP = avs_field("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_ACK_bp")
SLAVE_STATUS_BM = avs_field("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_STATUS_RESPONSE_bm")
SLAVE_STATUS_BP = avs_field("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_STATUS_RESPONSE_bp")
#: The AVS_READBACK fields, in the slave subframe's own bit positions.
READBACK_FIELDS = (
    avs_field("AVSBUS_CONTROLLER__AVS_READBACK__SLAVE_ACK_bm")
    | avs_field("AVSBUS_CONTROLLER__AVS_READBACK__STATUS_RESPONSE_bm")
    | avs_field("AVSBUS_CONTROLLER__AVS_READBACK__CMD_DATA_bm")
    | avs_field("AVSBUS_CONTROLLER__AVS_READBACK__CRC_bm")
)
#: The nine interrupt sources, as `AVS_INTERRUPT_MASK` and `AVS_INTERRUPT_CLEAR` name them.
INTERRUPT_SOURCES = (
    "AVS_SLAVE_ISSUED_INTERRUPT",
    "CMD_FIFO_FULL_INT",
    "READBACK_FIFO_FULL_INT",
    "READBACK_HAS_DATA_INT",
    "SLAVE_UNRESPONSIVE_INT",
    "MAX_RETRIES_ATTEMPTED_INT",
    "CMD_FIFO_OVERFLOW_INT",
    "READBACK_UNDERFLOW_INT",
    "READBACK_OVERFLOW_INT",
)
MASK_ALL = 0
CLEAR_ALL = 0
for _source in INTERRUPT_SOURCES:
    MASK_ALL |= avs_field(f"AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_{_source}_bm")
    CLEAR_ALL |= avs_field(f"AVSBUS_CONTROLLER__AVS_INTERRUPT_CLEAR__CLEAR_{_source}_bm")
MASK_KEEP_MAX_RETRIES = MASK_ALL & ~avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_MAX_RETRIES_ATTEMPTED_INT_bm"
)
MASK_KEEP_UNRESPONSIVE = MASK_ALL & ~avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_SLAVE_UNRESPONSIVE_INT_bm"
)
MASK_KEEP_SLAVE_ISSUED = MASK_ALL & ~avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_AVS_SLAVE_ISSUED_INTERRUPT_bm"
)
SLAVE_ISSUED_BM = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__AVS_SLAVE_ISSUED_INTERRUPT_bm")
READBACK_FIFO_FULL_BM = avs_field("AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__READBACK_FIFO_FULL_bm")
FORCE_RESYNC_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__FORCE_SLAVE_RESYNC_OPERATION_bm")
CMD_FIFO_DEPTH = avs_field("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__CMD_FIFO_VACANT_SLOTS_reset")
CMD_FIFO_FULL_BM = avs_field("AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__CMD_FIFO_FULL_bm")
INT_RB_FULL = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__READBACK_FIFO_FULL_INT_bm")
INT_CMD_FULL = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__CMD_FIFO_FULL_INT_bm")
INT_CMD_OVERFLOW = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__CMD_FIFO_OVERFLOW_INT_bm")
DISABLE_RB_FULL = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_READBACK_FIFO_FULL_INT_bm"
)
DISABLE_CMD_FULL = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_CMD_FIFO_FULL_INT_bm")
DISABLE_CMD_OVERFLOW = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_CMD_FIFO_OVERFLOW_INT_bm"
)
INT_RB_OVERFLOW = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__READBACK_OVERFLOW_INT_bm")
DISABLE_RB_OVERFLOW = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_READBACK_OVERFLOW_INT_bm"
)
NUMERATOR_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_bm")
DIVIDER_BM = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_VALUE_bm")
DIVIDER_BP = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_VALUE_bp")
NUMERATOR_BP = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_bp")
#: High fraction in 1/256 units (`interface.adoc`): a quarter, and the reset
#: value of the field.
QUARTER_NUMERATOR = 0x40
RESET_NUMERATOR = avs_field("AVSBUS_CONTROLLER__AVS_CFG_1__CLK_DIVIDER_DUTY_CYCLE_NUMERATOR_reset")
#: `interface.adoc` "AVS Clock Configuration Fields": the smallest division
#: ratio, and the unit of the numerator.
MIN_DIVISOR = 2
NUMERATOR_UNITS = 256
DUTY_PERIODS = 8
#: Half of one peripheral-clock step of the smallest high time, as a fraction of
#: the longest period the divisor field can give.
DUTY_TOLERANCE = 0.5 / 255
#: The AVSBus interrupt line crosses into the SMC clock domain before the pin.
IRQ_SETTLE_CYCLES = 40
#: Commands queued behind a full readback FIFO.
STALL_EXTRA = 2
STALL_WAIT_CYCLES = 3000
#: Commands queued before the forced resync, so frames are on the wire when it lands.
BUSY_COMMANDS = 4
#: How long sdata is held low with the bus idle to signal a slave interrupt.
SLAVE_INT_CYCLES = 2000
#: The largest periodic resync interval, in `clk_reg_i` cycles.
RESYNC_INTERVAL_MAX = RESYNC_INTERVAL_BM >> avs_field(
    "AVSBUS_CONTROLLER__AVS_CFG_0__RESYNC_INTERVAL_bp"
)
#: `interface.adoc` "Slave resync": AVS clock cycles spent in AVS_SLAVE_RESYNC.
RESYNC_AVS_CYCLES = 35

# --- Slave subframe, transcribed from interface.adoc ------------------------
SUBFRAME_BITS = 32
ACK_BP = 30
FRAME_INVALID_BIT = 29
STATUS_BP = 24
DATA_BP = 8
CRC_CODES = 8
ACK_GOOD, ACK_UNAVAILABLE, ACK_BAD_CRC, ACK_BAD_DATA = 0, 1, 2, 3
#: A forced resync starts from idle once the frame in flight and its reply are
#: complete (`architecture.adoc`), two subframes at most; the bound is twice that.
RESYNC_START_AVS_CYCLES = 4 * SUBFRAME_BITS


def high_fraction(divisor: int, numerator: int) -> float:
    """The high fraction of the AVS clock that `interface.adoc` gives for a setting.

    A division ratio below 2 is treated as 2 and a numerator of 0 as 1; the high
    time is the numerator's share of the period rounded down to whole
    peripheral-clock cycles, and at least one.
    """
    period = max(divisor, MIN_DIVISOR)
    return max(period * max(numerator, 1) // NUMERATOR_UNITS, 1) / period


def reply(ack: int, status: int, data: int, crc: int = 0, invalid: bool = False) -> int:
    return (
        (ack << ACK_BP)
        | (int(invalid) << FRAME_INVALID_BIT)
        | ((status & 0x1F) << STATUS_BP)
        | ((data & 0xFFFF) << DATA_BP)
        | (crc & 0x7)
    )


SHAPES = {
    "GOOD": reply(ACK_GOOD, 0x10, 0x1234),
    "UNAVAILABLE": reply(ACK_UNAVAILABLE, 0x00, 0x5678),
    "BAD_CRC": reply(ACK_BAD_CRC, 0x08, 0x9ABC),
    "BAD_DATA": reply(ACK_BAD_DATA, 0x04, 0xDEF0),
    "GOOD_2": reply(ACK_GOOD, 0x11, 0x2468),
}
#: A reply whose frame-valid bit says the slave did not respond.
NOT_VALID = reply(ACK_GOOD, 0x00, 0x0000, invalid=True)

CMD_A = build_avs_cmd(CMD_TYPE_READ, 0, 0x0, 0x3, READ_CMD_DATA)
CMD_B = build_avs_cmd(CMD_TYPE_READ, 0, 0xE, 0x5, READ_CMD_DATA)
# interface.adoc "Command Type": 1 = hold write.
CMD_TYPE_HOLD_WRITE = 1
#: The command written into a full command FIFO. Every field of it differs from
#: CMD_A and CMD_B, so its subframe cannot be taken for one of theirs.
CMD_C = build_avs_cmd(CMD_TYPE_HOLD_WRITE, 1, 0x5, 0xA, 0x1234)
assert all(
    (CMD_C ^ other) & field
    for other in (CMD_A, CMD_B)
    for field in (R_OR_W_BM, CMD_GRP_BM, CMD_CODE_BM, RAIL_SEL_BM, CMD_DATA_BM)
), "CMD_C must differ from CMD_A and CMD_B in every AVS_CMD field"

POLL_CYCLES = 50
POP_SETTLE_CYCLES = 40
POLL_LIMIT = 400


class AvsReplyDriver:
    """Answers each master subframe on mdata with the next queued reply on sdata.

    A master subframe opens with the preamble's low bit; the line idles high,
    and a subframe that follows another without a gap starts on the boundary
    32 clocks after it. The reply to the subframe starting on clock `n` is
    shifted out on clocks `n + 32` to `n + 63`, one bit after each rising
    edge, so the controller's falling-edge capture sees it one subframe later,
    as `architecture.adoc` describes. Outside a reply sdata is held at `idle`:
    high, unless a leg pulls it low to signal a slave interrupt, which the
    controller reads as two low bits while the bus is idle.
    """

    def __init__(self, default: int) -> None:
        self.replies: deque[int] = deque()
        self.default = default
        self.idle = 1
        self.masters: list[int] = []
        self._task = cocotb.start_soon(self._run())

    def stop(self) -> None:
        self._task.cancel()
        cocotb.top.tb_avs_sdata_ext.value = 1

    async def _run(self) -> None:
        top = cocotb.top
        clk = top.tb_avs_clk_from_dut
        mdata = top.tb_avs_mdata_from_dut
        sdata = top.tb_avs_sdata_ext
        sdata.value = 1
        edge = 0
        prev = 1
        frame_end = 0
        frame_start = -1
        frame_word = 0
        schedule: list[tuple[int, int]] = []
        while True:
            await RisingEdge(clk)
            await Timer(1, unit="ns")
            raw = mdata.value
            level = int(raw) if raw.is_resolvable else 1
            if edge >= frame_end:
                if frame_start >= 0:
                    self.masters.append(frame_word)
                    frame_start = -1
                starts = level == 0 and (prev == 1 or edge == frame_end)
                if starts:
                    frame_start = edge
                    frame_end = edge + SUBFRAME_BITS
                    frame_word = 0
                    word = self.replies.popleft() if self.replies else self.default
                    schedule.append((edge + SUBFRAME_BITS, word))
            if frame_start >= 0:
                frame_word = (frame_word << 1) | level
            out = self.idle
            for start, word in schedule:
                if start <= edge < start + SUBFRAME_BITS:
                    out = (word >> (SUBFRAME_BITS - 1 - (edge - start))) & 1
            sdata.value = out
            schedule = [(s, w) for s, w in schedule if edge < s + SUBFRAME_BITS]
            prev = level
            edge += 1


class smc_avsbus_slave_reply_test_seq(SmcCsrSeq):
    """Drive shaped slave replies and check how the controller treats each."""

    def __init__(self, name: str = "smc_avsbus_slave_reply_test_seq") -> None:
        super().__init__(name)
        self.driver: AvsReplyDriver | None = None
        self.good_crc: dict[str, int] = {}
        self.cfg0 = 0
        self.cfg0_saved = 0
        self.probes = AvsResyncProbes()
        #: clk_periph_i cycles per AVS clock cycle, and the clk_periph_i period.
        self.avs_cycle = 0
        self.periph_ps = 0

    def _word(self, shape: str) -> int:
        return SHAPES[shape] | self.good_crc[shape]

    async def _set_retries(self, label: str, budget: int) -> None:
        want = (self.cfg0 & ~MAX_RETRIES_BM) | ((budget << MAX_RETRIES_BP) & MAX_RETRIES_BM)
        await self.csr_write(f"{label}_CFG0", AVS_CFG_0, want)
        await self.csr_read(f"{label}_CFG0_RB", AVS_CFG_0, expected=want)

    async def _retries(self, label: str) -> int:
        status = await self.csr_read(f"{label}_NORMAL", AVS_NORMAL_STATUS)
        return fifo_field(status, TOTAL_RETRIES_BM, TOTAL_RETRIES_BP)

    async def _occupancy(self, label: str) -> int:
        fifos = await self.csr_read(f"{label}_FIFOS", AVS_FIFOS_STATUS)
        return fifo_field(fifos, RB_FIFO_OCCUPIED_BM, RB_FIFO_OCCUPIED_BP)

    async def _await_replies(self, label: str, count: int) -> None:
        occupied = 0
        for _ in range(POLL_LIMIT):
            occupied = await self._occupancy(label)
            if occupied >= count:
                return
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        raise AssertionError(f"{label}: {occupied} of {count} replies reached the readback FIFO")

    async def _pop(self, label: str) -> int:
        await self._await_data(label)
        word = await self.csr_read(f"{label}_READBACK", AVS_READBACK_REG)
        # A pop reaches the FIFO status a few register-clock cycles after its read
        # completes; a status read issued sooner still counts the entry popped, and a
        # second pop of it would be refused on the bus.
        await ClockCycles(cocotb.top.clk_smc_i, POP_SETTLE_CYCLES)
        return word

    async def _has_data(self, label: str) -> bool:
        status = await self.csr_read(f"{label}_NORMAL", AVS_NORMAL_STATUS)
        return bool(status & READBACK_HAS_DATA_BM)

    async def _await_data(self, label: str) -> None:
        for _ in range(POLL_LIMIT):
            if await self._has_data(label):
                return
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        raise AssertionError(f"{label}: AVS_NORMAL_STATUS.READBACK_HAS_DATA never set")

    async def _drain(self, label: str) -> None:
        # READBACK_HAS_DATA, not the FIFO occupancy, says whether AVS_READBACK has a
        # word to return: a read with nothing to return is refused on the bus.
        for _ in range(16):
            if not await self._has_data(f"{label}_DRAIN"):
                return
            await self._pop(f"{label}_DRAIN")
        raise AssertionError(f"{label}: the readback FIFO did not empty")

    async def _await_idle(self, label: str) -> None:
        await ClockCycles(cocotb.top.clk_smc_i, 400)
        await self._drain(label)

    async def _await_settled(self, label: str, masters: int, sent: int) -> None:
        """Wait for an idle bus with no command queued; nothing more may have arrived.

        `masters` is the responder's master-subframe count when the leg began and
        `sent` the number of subframes the leg's accepted commands account for.
        """
        assert self.driver is not None
        status = 0
        for _ in range(POLL_LIMIT):
            status = await self.csr_read(f"{label}_SETTLED", AVS_NORMAL_STATUS)
            if status & CMD_FIFO_EMPTY_BM and status & AVS_BUS_IS_IDLE_BM:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(
                f"{label}: the bus never went idle with the command FIFO empty "
                f"(AVS_NORMAL_STATUS=0x{status:08x})"
            )
        occupied = await self._occupancy(f"{label}_SETTLED")
        launched = len(self.driver.masters) - masters
        assert not status & READBACK_HAS_DATA_BM and occupied == 0, (
            f"{label}: with the bus idle and every expected reply read, the readback FIFO "
            f"still holds {occupied} (AVS_NORMAL_STATUS=0x{status:08x})"
        )
        assert launched == sent, (
            f"{label}: {launched} master subframes went out; the accepted commands account "
            f"for {sent}"
        )

    async def _mask(self, label: str, mask: int) -> None:
        await self.csr_write(label, AVS_INTERRUPT_MASK, mask)
        await self.csr_read(f"{label}_RB", AVS_INTERRUPT_MASK, expected=mask)

    async def _irq(self, label: str) -> int:
        await ClockCycles(cocotb.top.clk_smc_i, IRQ_SETTLE_CYCLES)
        raw = cocotb.top.tb_avsbus_irq.value
        assert raw.is_resolvable, f"{label}: tb_avsbus_irq is {raw}"
        return int(raw)

    async def _unmask_only(self, label: str, name: str, keep: int) -> None:
        """Leave one source unmasked with every source cleared; the line must be low."""
        await self._mask(f"{label}_MASK", keep)
        await self.csr_write(f"{label}_CLEAR", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        assert await self._irq(f"{label}_QUIET") == 0, (
            f"{label}: the AVSBus interrupt line is high with only {name} unmasked and "
            f"every source cleared"
        )

    async def _line_follows(self, label: str, name: str, source: int) -> None:
        """With `source` set and alone unmasked the line is high; masked, it is low."""
        assert await self._irq(f"{label}_UNMASKED") == 1, (
            f"{label}: with {name} set and alone unmasked the AVSBus interrupt line stayed low"
        )
        await self._mask(f"{label}_MASK_END", MASK_ALL)
        level = await self._irq(f"{label}_MASKED")
        intr = await self.csr_read(f"{label}_INTR_MASKED", AVS_INTERRUPT)
        assert intr & source and level == 0, (
            f"{label}: with {name} masked again AVS_INTERRUPT=0x{intr:08x} and the AVSBus "
            f"interrupt line is {level}; the source stays set and the line goes low"
        )

    async def _await_probe(self, name: str, cond, cycles: int) -> None:
        for _ in range(cycles):
            assert self.probes.fault is None, f"{name}: {self.probes.fault}"
            if cond():
                return
            await RisingEdge(cocotb.top.clk_periph_i)
        raise AssertionError(
            f"{name}: not seen within {cycles} clk_periph_i cycles; the FSM probe shows "
            f"{self.probes.current} after {self.probes.resyncs} resync episodes"
        )

    async def _force_resync(self, label: str) -> tuple[int, int]:
        """Write FORCE_SLAVE_RESYNC_OPERATION; the probe event count and time before it."""
        cfg1 = await self.csr_read(f"{label}_CFG1", AVS_CFG_1)
        mark = (len(self.probes.events), int(get_sim_time("ps")))
        await self.csr_write(f"{label}_FORCE_RESYNC", AVS_CFG_1, cfg1 | FORCE_RESYNC_BM)
        return mark

    async def _resync_episode(self, label: str, mark: tuple[int, int]) -> tuple[int, int]:
        """Entry and exit time of the resync the force write at `mark` caused.

        The episode has to begin within `RESYNC_START_AVS_CYCLES` of the write, and
        sooner after the end of the episode before it than `RESYNC_INTERVAL` allows a
        periodic resync.
        """
        base, force_ps = mark
        events = self.probes.events

        def over() -> bool:
            names = [name for _, name in events[base:]]
            return RESYNC in names and names[-1] != RESYNC

        await self._await_probe(
            f"{label}_RESYNC",
            over,
            (RESYNC_START_AVS_CYCLES + 2 * RESYNC_AVS_CYCLES) * self.avs_cycle,
        )
        index = next(i for i in range(base, len(events)) if events[i][1] == RESYNC)
        entry, leave = events[index][0], events[index + 1][0]
        earlier = [i for i in range(index) if events[i][1] == RESYNC]
        assert earlier, f"{label}: the FSM probe shows no resync episode before the forced one"
        previous_end = events[earlier[-1] + 1][0]
        start_ps = RESYNC_START_AVS_CYCLES * self.avs_cycle * self.periph_ps
        assert entry - force_ps <= start_ps, (
            f"{label}: AVS_SLAVE_RESYNC began {entry - force_ps} ps after the force write, "
            f"more than the {start_ps} ps a frame in flight and its reply can take"
        )
        assert entry - previous_end < RESYNC_INTERVAL_MAX * self.periph_ps, (
            f"{label}: AVS_SLAVE_RESYNC began {entry - previous_end} ps after the previous "
            f"resync ended, no sooner than RESYNC_INTERVAL={RESYNC_INTERVAL_MAX} clk_periph_i "
            f"cycles of {self.periph_ps} ps; the episode cannot be told from a periodic one"
        )
        return entry, leave

    def _send(self, *words: int) -> None:
        assert self.driver is not None
        self.driver.replies.extend(words)

    async def _learn_crc(self, shape: str) -> None:
        """Send `shape` with each CRC code; exactly one must be accepted."""
        label = f"CRC_{shape}"
        accepted: list[int] = []
        for code in range(CRC_CODES):
            word = SHAPES[shape] | code
            before = await self.csr_read(f"{label}{code}_LATEST_BEFORE", AVS_LATEST)
            self._send(word)
            await self.csr_write(f"{label}{code}_CMD", AVS_CMD, CMD_A)
            await self._await_replies(f"{label}{code}", 1)
            got = await self._pop(f"{label}{code}")
            assert got & READBACK_FIELDS == word & READBACK_FIELDS, (
                f"{label}: with MAX_RETRIES at 0 the reply 0x{word:08x} reached AVS_READBACK "
                f"as 0x{got:08x}"
            )
            latest = await self.csr_read(f"{label}{code}_LATEST", AVS_LATEST)
            if latest == word:
                accepted.append(code)
            else:
                assert latest == before, (
                    f"{label}: CRC code {code} was not accepted, yet AVS_LATEST_SLAVE_SUBFRAME "
                    f"changed from 0x{before:08x} to 0x{latest:08x}"
                )
        assert len(accepted) == 1, (
            f"{label}: {len(accepted)} of the eight CRC codes were accepted for 0x"
            f"{SHAPES[shape]:08x} ({accepted}); a 3-bit check accepts exactly one"
        )
        self.good_crc[shape] = accepted[0]

    async def _good_leg(self) -> None:
        label = "GOOD"
        word = self._word("GOOD")
        self._send(word)
        await self.csr_write(f"{label}_CMD", AVS_CMD, CMD_B)
        await self._await_replies(label, 1)
        got = await self._pop(label)
        latest = await self.csr_read(f"{label}_LATEST", AVS_LATEST)
        status = await self.csr_read(f"{label}_SLAVE_STATUS", AVS_SLAVE_STATUS)
        ack = (status & SLAVE_ACK_BM) >> SLAVE_ACK_BP
        resp = (status & SLAVE_STATUS_BM) >> SLAVE_STATUS_BP
        assert got & READBACK_FIELDS == word & READBACK_FIELDS and latest == word, (
            f"{label}: sent 0x{word:08x}; AVS_READBACK 0x{got:08x}, LATEST 0x{latest:08x}"
        )
        assert (ack, resp) == (ACK_GOOD, 0x10), (
            f"{label}: AVS_SLAVE_STATUS shows acknowledge {ack} and status 0x{resp:02x}, not "
            f"the 0 and 0x10 sent"
        )

    async def _exhaust_leg(self) -> None:
        label = "EXHAUST"
        assert self.driver is not None
        await self._set_retries(label, 2)
        await self._unmask_only(label, "MAX_RETRIES_ATTEMPTED_INT", MASK_KEEP_MAX_RETRIES)
        retries = await self._retries(f"{label}_BEFORE")
        masters = len(self.driver.masters)
        word = self._word("UNAVAILABLE")
        self._send(word, word, word)
        await self.csr_write(f"{label}_CMD", AVS_CMD, CMD_A)
        await self._await_replies(label, 1)
        got = await self._pop(label)
        after = await self._retries(f"{label}_AFTER")
        intr = await self.csr_read(f"{label}_INTR", AVS_INTERRUPT)
        sent = [m & ~0x7 for m in self.driver.masters[masters:]]
        assert got & READBACK_FIELDS == word & READBACK_FIELDS, (
            f"{label}: after the budget ran out AVS_READBACK holds 0x{got:08x}, not the last "
            f"reply 0x{word:08x}"
        )
        assert after - retries == 2 and intr & MAX_RETRIES_ATTEMPTED_BM, (
            f"{label}: TOTAL_RETRIES rose by {after - retries} and AVS_INTERRUPT=0x{intr:08x}; "
            f"a budget of 2 against three unavailable replies retries twice and raises "
            f"MAX_RETRIES_ATTEMPTED_INT"
        )
        assert sent[:3] == [expected_master_subframe(CMD_A)] * 3, (
            f"{label}: the master subframes were {[hex(s) for s in sent]}; the same command "
            f"has to go out three times"
        )
        await self._line_follows(label, "MAX_RETRIES_ATTEMPTED_INT", MAX_RETRIES_ATTEMPTED_BM)
        await self.csr_write(f"{label}_CLEAR_END", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        await self._await_idle(label)

    async def _recover_leg(self) -> None:
        label = "RECOVER"
        await self._set_retries(label, 2)
        await self.csr_write(f"{label}_CLEAR", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        retries = await self._retries(f"{label}_BEFORE")
        good = self._word("GOOD_2")
        self._send(self._word("BAD_CRC"), good)
        await self.csr_write(f"{label}_CMD", AVS_CMD, CMD_B)
        await self._await_replies(label, 1)
        got = await self._pop(label)
        after = await self._retries(f"{label}_AFTER")
        intr = await self.csr_read(f"{label}_INTR", AVS_INTERRUPT)
        assert got & READBACK_FIELDS == good & READBACK_FIELDS, (
            f"{label}: AVS_READBACK holds 0x{got:08x}, not the good reply 0x{good:08x} that "
            f"answered the retry"
        )
        assert after - retries == 1 and not intr & MAX_RETRIES_ATTEMPTED_BM, (
            f"{label}: TOTAL_RETRIES rose by {after - retries}, AVS_INTERRUPT=0x{intr:08x}; "
            f"one bad-CRC acknowledge then a good reply is one retry and no exhaustion"
        )
        await self._await_idle(label)

    async def _bad_data_leg(self) -> None:
        label = "BAD_DATA"
        retries = await self._retries(f"{label}_BEFORE")
        word = self._word("BAD_DATA")
        self._send(word)
        await self.csr_write(f"{label}_CMD", AVS_CMD, CMD_A)
        await self._await_replies(label, 1)
        got = await self._pop(label)
        after = await self._retries(f"{label}_AFTER")
        status = await self.csr_read(f"{label}_SLAVE_STATUS", AVS_SLAVE_STATUS)
        ack = (status & SLAVE_ACK_BM) >> SLAVE_ACK_BP
        assert got & READBACK_FIELDS == word & READBACK_FIELDS and after == retries, (
            f"{label}: AVS_READBACK 0x{got:08x} (sent 0x{word:08x}), TOTAL_RETRIES "
            f"{retries}->{after}; acknowledge 3 is not a retry code"
        )
        assert ack == ACK_BAD_DATA, f"{label}: AVS_SLAVE_STATUS shows acknowledge {ack}, not 3"
        await self._await_idle(label)

    async def _not_valid_leg(self) -> None:
        label = "NOT_VALID"
        await self._set_retries(label, 0)
        await self._unmask_only(label, "SLAVE_UNRESPONSIVE_INT", MASK_KEEP_UNRESPONSIVE)
        self._send(NOT_VALID)
        await self.csr_write(f"{label}_CMD", AVS_CMD, CMD_B)
        await self._await_replies(label, 1)
        intr = await self.csr_read(f"{label}_INTR", AVS_INTERRUPT)
        assert intr & SLAVE_UNRESPONSIVE_BM, (
            f"{label}: a reply with the frame-valid bit set left SLAVE_UNRESPONSIVE_INT clear "
            f"(AVS_INTERRUPT=0x{intr:08x})"
        )
        await self._line_follows(label, "SLAVE_UNRESPONSIVE_INT", SLAVE_UNRESPONSIVE_BM)
        await self.csr_write(f"{label}_CLEAR_END", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        await self._await_idle(label)

    async def _buffered_leg(self, label: str, second: int, clear_budget: bool) -> list[int]:
        await self._set_retries(label, 1)
        await self.csr_write(f"{label}_CLEAR", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        unavailable = self._word("UNAVAILABLE")
        good = self._word("GOOD")
        self._send(unavailable, second, good)
        await self.csr_write(f"{label}_CMD_A", AVS_CMD, CMD_A)
        await self.csr_write(f"{label}_CMD_B", AVS_CMD, CMD_B)
        if clear_budget:
            for _ in range(POLL_LIMIT):
                status = await self.csr_read(f"{label}_RETRYING", AVS_NORMAL_STATUS)
                if status & MASTER_IS_RETRYING_BM:
                    break
            else:
                raise AssertionError(f"{label}: the controller never started the retry")
            await self._set_retries(f"{label}_NO_BUDGET", 0)
        await self._await_replies(label, 2)
        got = [await self._pop(f"{label}_{i}") for i in range(2)]
        await self._await_idle(label)
        return got

    async def _stall_leg(self) -> None:
        """Fill the readback FIFO, queue more, force a resync, then drain."""
        assert self.driver is not None
        label = "STALL"
        await self._set_retries(label, 0)
        good = self._word("GOOD")
        total = RB_FIFO_DEPTH + STALL_EXTRA
        self._send(*([good] * total))
        masters = len(self.driver.masters)
        subframes = len(self.probes.subframes)
        for index in range(RB_FIFO_DEPTH):
            await self.csr_write(f"{label}_CMD{index}", AVS_CMD, CMD_A)
        await self._await_replies(label, RB_FIFO_DEPTH)
        for index in range(STALL_EXTRA):
            await self.csr_write(f"{label}_EXTRA{index}", AVS_CMD, CMD_B)
        await ClockCycles(cocotb.top.clk_smc_i, STALL_WAIT_CYCLES)
        status = await self.csr_read(f"{label}_STALLED", AVS_NORMAL_STATUS)
        launched = len(self.driver.masters) - masters
        assert status & READBACK_FIFO_FULL_BM and not status & CMD_FIFO_EMPTY_BM, (
            f"{label}: AVS_NORMAL_STATUS=0x{status:08x}; with {RB_FIFO_DEPTH} replies unread "
            f"the readback FIFO is full and the {STALL_EXTRA} later commands wait"
        )
        assert launched == RB_FIFO_DEPTH, (
            f"{label}: {launched} master subframes went out with the readback FIFO full after "
            f"{RB_FIFO_DEPTH}; the master launches no further commands while it is full"
        )
        entry, leave = await self._resync_episode(label, await self._force_resync(label))
        status = await self.csr_read(f"{label}_RESYNCED", AVS_NORMAL_STATUS)
        assert status & READBACK_FIFO_FULL_BM and not status & CMD_FIFO_EMPTY_BM, (
            f"{label}: AVS_NORMAL_STATUS=0x{status:08x} after the forced resync; the readback "
            f"FIFO is still full and the {STALL_EXTRA} later commands still wait"
        )
        popped_ps = int(get_sim_time("ps"))
        got = [await self._pop(f"{label}_FIRST")]
        await self._await_replies(f"{label}_REST", RB_FIFO_DEPTH)
        for index in range(total - 1):
            got.append(await self._pop(f"{label}_DRAIN{index}"))
        assert all(w & READBACK_FIELDS == good & READBACK_FIELDS for w in got), (
            f"{label}: the {total} replies drained were {[hex(w) for w in got]}"
        )
        await self._await_settled(label, masters, total)
        late = [start for start, _ in self.probes.subframes[subframes:]][RB_FIFO_DEPTH:]
        assert len(late) == STALL_EXTRA and all(start >= popped_ps for start in late), (
            f"{label}: the master subframes after the first {RB_FIFO_DEPTH} started at {late} "
            f"ps and the first pop was issued at {popped_ps} ps; the {STALL_EXTRA} waiting "
            f"commands launch only once the readback FIFO has room"
        )
        cocotb.log.info(
            "CHK-AVS-SLAVE-STALL: with %d replies unread the readback FIFO filled and the %d "
            "commands queued after it waited with no subframe launched; the forced slave "
            "resync ran on the FSM probe for %d ps with the FIFO still full after it, the "
            "waiting commands launched only after the first pop, and all %d replies read back "
            "intact with nothing left over",
            RB_FIFO_DEPTH,
            STALL_EXTRA,
            leave - entry,
            total,
        )

    async def _slave_interrupt_leg(self) -> None:
        assert self.driver is not None
        label = "SLAVE_INT"
        await self._unmask_only(label, "AVS_SLAVE_ISSUED_INTERRUPT", MASK_KEEP_SLAVE_ISSUED)
        intr = await self.csr_read(f"{label}_BEFORE", AVS_INTERRUPT)
        assert not intr & SLAVE_ISSUED_BM, f"{label}: set before the pull (0x{intr:08x})"
        self.driver.idle = 0
        await ClockCycles(cocotb.top.clk_smc_i, SLAVE_INT_CYCLES)
        self.driver.idle = 1
        intr = await self.csr_read(f"{label}_AFTER", AVS_INTERRUPT)
        assert intr & SLAVE_ISSUED_BM, (
            f"{label}: sdata held low with the bus idle left AVS_SLAVE_ISSUED_INTERRUPT clear "
            f"(AVS_INTERRUPT=0x{intr:08x})"
        )
        await self._line_follows(label, "AVS_SLAVE_ISSUED_INTERRUPT", SLAVE_ISSUED_BM)
        await self.csr_write(f"{label}_CLEAR_END", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        for _ in range(POLL_LIMIT):
            intr = await self.csr_read(f"{label}_CLEARED", AVS_INTERRUPT)
            if not intr & SLAVE_ISSUED_BM:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(f"{label}: the clear never took (0x{intr:08x})")
        cocotb.log.info(
            "CHK-AVS-SLAVE-INTERRUPT: sdata held low while the bus was idle raised "
            "AVS_SLAVE_ISSUED_INTERRUPT as the only unmasked source; the interrupt line was "
            "low before it, high with it set and low once it was masked, and the clear "
            "register cleared it"
        )

    async def _interrupt_launch_leg(self) -> None:
        """Signal a slave interrupt, then launch a command while sdata is still low."""
        assert self.driver is not None
        label = "INT_LAUNCH"
        await self._set_retries(label, 0)
        await self.csr_write(f"{label}_CLEAR", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        word = self._word("GOOD_2")
        self._send(word)
        self.driver.idle = 0
        await ClockCycles(cocotb.top.clk_smc_i, SLAVE_INT_CYCLES)
        await self.csr_write(f"{label}_CMD", AVS_CMD, CMD_A)
        got = await self._pop(label)
        self.driver.idle = 1
        intr = await self.csr_read(f"{label}_INTR", AVS_INTERRUPT)
        assert intr & SLAVE_ISSUED_BM, (
            f"{label}: sdata held low with the bus idle left AVS_SLAVE_ISSUED_INTERRUPT clear "
            f"(0x{intr:08x})"
        )
        assert got & READBACK_FIELDS == word & READBACK_FIELDS, (
            f"{label}: the command launched while sdata was low read back 0x{got:08x}, not "
            f"0x{word:08x}"
        )
        await self.csr_write(f"{label}_CLEAR_END", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        await self._await_idle(label)
        cocotb.log.info(
            "CHK-AVS-SLAVE-INTERRUPT-LAUNCH: with sdata held low long enough to raise "
            "AVS_SLAVE_ISSUED_INTERRUPT, a command queued while it was still low launched and "
            "its reply read back intact"
        )

    async def _avs_cmd_when_full(self, label: str, word: int) -> int:
        item = SmcSysAxiItem(f"wr_{label}")
        item.op = SmcSysAxiOp.WRITE
        item.addr = AVS_CMD
        item.length = 4
        item.wdata = word
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None and item.resp_code > 1, (
            f"{label}: AVS_CMD written with the command FIFO full answered "
            f"resp={item.resp_code}; the write completes with an error response"
        )
        return item.resp_code

    async def _mask_leg(self) -> None:
        """Raise three FIFO interrupts together and unmask each one on its own."""
        assert self.driver is not None
        label = "MASKS"
        await self._set_retries(label, 0)
        await self.csr_write(f"{label}_MASK_ALL", AVS_INTERRUPT_MASK, MASK_ALL)
        await self.csr_write(f"{label}_CLEAR", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        good = self._word("GOOD")
        total = RB_FIFO_DEPTH + CMD_FIFO_DEPTH
        self._send(*([good] * total))
        masters = len(self.driver.masters)
        for index in range(RB_FIFO_DEPTH):
            await self.csr_write(f"{label}_FILL{index}", AVS_CMD, CMD_A)
        await self._await_replies(label, RB_FIFO_DEPTH)
        for index in range(CMD_FIFO_DEPTH):
            await self.csr_write(f"{label}_QUEUE{index}", AVS_CMD, CMD_B)
        status = await self.csr_read(f"{label}_QUEUED", AVS_NORMAL_STATUS)
        assert status & CMD_FIFO_FULL_BM and status & READBACK_FIFO_FULL_BM, (
            f"{label}: AVS_NORMAL_STATUS=0x{status:08x}; both FIFOs must be full"
        )
        resp = await self._avs_cmd_when_full(f"{label}_OVERFLOW", CMD_C)
        # Document-stated (architecture.adoc, Command Path): a write to AVS_CMD with
        # the command FIFO full "is dropped and completes with an error response".
        # The document names no response code, so any code but OKAY is accepted.
        assert resp != AXI_RESP_OKAY, (
            f"{label}: the AVS_CMD write with the command FIFO full was answered OKAY; "
            f"architecture.adoc states it completes with an error response"
        )
        intr = await self.csr_read(f"{label}_INTR", AVS_INTERRUPT)
        wanted = INT_RB_FULL | INT_CMD_FULL | INT_CMD_OVERFLOW
        assert intr & wanted == wanted, (
            f"{label}: AVS_INTERRUPT=0x{intr:08x} after filling both FIFOs and one write more; "
            f"READBACK_FIFO_FULL, CMD_FIFO_FULL and CMD_FIFO_OVERFLOW must all be set"
        )
        await ClockCycles(cocotb.top.clk_smc_i, IRQ_SETTLE_CYCLES)
        assert int(cocotb.top.tb_avsbus_irq.value) == 0, (
            f"{label}: the AVSBus interrupt line is high with every source masked"
        )
        for name, disable in (
            ("READBACK_FIFO_FULL", DISABLE_RB_FULL),
            ("CMD_FIFO_FULL", DISABLE_CMD_FULL),
            ("CMD_FIFO_OVERFLOW", DISABLE_CMD_OVERFLOW),
        ):
            await self.csr_write(f"{label}_ONLY_{name}", AVS_INTERRUPT_MASK, MASK_ALL & ~disable)
            await ClockCycles(cocotb.top.clk_smc_i, IRQ_SETTLE_CYCLES)
            assert int(cocotb.top.tb_avsbus_irq.value) == 1, (
                f"{label}: with only {name} unmasked the AVSBus interrupt line stayed low"
            )
            await self.csr_write(f"{label}_REMASK_{name}", AVS_INTERRUPT_MASK, MASK_ALL)
            await ClockCycles(cocotb.top.clk_smc_i, IRQ_SETTLE_CYCLES)
            assert int(cocotb.top.tb_avsbus_irq.value) == 0, (
                f"{label}: the AVSBus interrupt line stayed high once {name} was masked again"
            )
        for index in range(total):
            got = await self._pop(f"{label}_DRAIN{index}")
            assert got & READBACK_FIELDS == good & READBACK_FIELDS, (
                f"{label}: reply {index} read back 0x{got:08x}"
            )
        await self.csr_write(f"{label}_CLEAR_END", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        # The write more is dropped (architecture.adoc), so the master subframes of
        # the leg are those of the commands queued before it and no other. They are
        # sampled after STALL_WAIT_CYCLES, the bench's bound for a queued command to
        # show in the status, once the bus is idle with the command FIFO empty. No
        # document sentence fixes the order the command FIFO gives its words out in,
        # so they are compared as a multiset, with the CRC-3 bits cleared.
        await ClockCycles(cocotb.top.clk_smc_i, STALL_WAIT_CYCLES)
        await self._await_settled(label, masters, total)
        sent = [m & ~0x7 for m in self.driver.masters[masters:]]
        launched = len(sent)
        sampled = (
            f"sampled after the drain, {STALL_WAIT_CYCLES} clk_smc_i cycles and the poll "
            f"for CMD_FIFO_EMPTY with AVS_BUS_IS_IDLE"
        )
        assert launched == total, (
            f"{label}: {launched} master subframes for {total} commands queued before the "
            f"AVS_CMD write that met a full command FIFO ({sampled}); architecture.adoc "
            f"states that write is dropped"
        )
        queued = [expected_master_subframe(CMD_A)] * RB_FIFO_DEPTH
        queued += [expected_master_subframe(CMD_B)] * CMD_FIFO_DEPTH
        assert sorted(sent) == sorted(queued), (
            f"{label}: the master subframes were {[hex(s) for s in sent]} ({sampled}); they "
            f"must be {RB_FIFO_DEPTH} of 0x{expected_master_subframe(CMD_A):08x} and "
            f"{CMD_FIFO_DEPTH} of 0x{expected_master_subframe(CMD_B):08x} in any order, the "
            f"commands queued before the write that met a full command FIFO, and none may "
            f"carry that write's word 0x{expected_master_subframe(CMD_C):08x}"
        )
        cocotb.log.info(
            "CHK-AVS-SLAVE-MASKS: with both FIFOs full one AVS_CMD write more completed with "
            "an error response (code %d, not OKAY) and launched no master subframe (the %d "
            "subframes of the leg were those of the %d commands queued before it, compared "
            "as a multiset, none carrying the word of that write); READBACK_FIFO_FULL, "
            "CMD_FIFO_FULL and CMD_FIFO_OVERFLOW were all set; the interrupt line was low "
            "with every source masked and high with each of the three unmasked on its own; "
            "all %d replies then drained intact and the readback FIFO was empty with the "
            "bus idle",
            resp,
            launched,
            total,
            total,
        )

    async def _overflow_leg(self) -> None:
        """Push a buffered reply into a readback FIFO that the retried one filled."""
        assert self.driver is not None
        label = "RB_OVERFLOW"
        await self._set_retries(label, 1)
        await self.csr_write(f"{label}_MASK_ALL", AVS_INTERRUPT_MASK, MASK_ALL)
        await self.csr_write(f"{label}_CLEAR", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        good = self._word("GOOD")
        prefill = RB_FIFO_DEPTH - 1
        self._send(*([good] * prefill))
        masters = len(self.driver.masters)
        for index in range(prefill):
            await self.csr_write(f"{label}_PREFILL{index}", AVS_CMD, CMD_A)
        await self._await_replies(label, prefill)
        # The first command of the pair is answered unavailable, so its retry goes out
        # while the second one's reply waits; the retry's good reply takes the last
        # slot and the waiting reply then meets a full FIFO.
        retried = self._word("GOOD_2")
        pair = (self._word("UNAVAILABLE"), self._word("BAD_DATA"), retried)
        self._send(*pair)
        await self.csr_write(f"{label}_CMD_A", AVS_CMD, CMD_A)
        await self.csr_write(f"{label}_CMD_B", AVS_CMD, CMD_B)
        intr = 0
        for _ in range(POLL_LIMIT):
            intr = await self.csr_read(f"{label}_INTR", AVS_INTERRUPT)
            if intr & INT_RB_OVERFLOW:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(
                f"{label}: READBACK_OVERFLOW_INT never set (AVS_INTERRUPT=0x{intr:08x})"
            )
        await ClockCycles(cocotb.top.clk_smc_i, IRQ_SETTLE_CYCLES)
        assert int(cocotb.top.tb_avsbus_irq.value) == 0, (
            f"{label}: the AVSBus interrupt line is high with every source masked"
        )
        await self.csr_write(
            f"{label}_ONLY_OVERFLOW", AVS_INTERRUPT_MASK, MASK_ALL & ~DISABLE_RB_OVERFLOW
        )
        await ClockCycles(cocotb.top.clk_smc_i, IRQ_SETTLE_CYCLES)
        assert int(cocotb.top.tb_avsbus_irq.value) == 1, (
            f"{label}: with only READBACK_OVERFLOW unmasked the AVSBus interrupt line stayed low"
        )
        await self.csr_write(f"{label}_REMASK", AVS_INTERRUPT_MASK, MASK_ALL)
        got = [await self._pop(f"{label}_DRAIN{index}") for index in range(RB_FIFO_DEPTH)]
        want = [good & READBACK_FIELDS] * prefill + [retried & READBACK_FIELDS]
        assert [w & READBACK_FIELDS for w in got] == want, (
            f"{label}: the FIFO drained {[hex(w) for w in got]}; the prefill and the retried "
            f"command's good reply fill it, and the waiting reply is the one dropped"
        )
        await self._await_settled(label, masters, prefill + len(pair))
        await self.csr_write(f"{label}_CLEAR_END", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        cocotb.log.info(
            "CHK-AVS-SLAVE-RB-OVERFLOW: with one readback slot left, a retried command's good "
            "reply took it and the reply that waited behind the retry raised "
            "READBACK_OVERFLOW_INT; the interrupt line was low masked and high with only that "
            "source unmasked; the FIFO held exactly the %d prefill replies and the retried "
            "one, and with the bus idle after %d master subframes it was empty, the waiting "
            "reply dropped and not delivered later",
            prefill,
            prefill + len(pair),
        )

    async def _numerator_leg(self) -> None:
        """Change the AVS clock duty-cycle numerator and nothing else."""
        label = "NUMERATOR"
        cfg1 = await self.csr_read(f"{label}_CFG1", AVS_CFG_1)
        divisor = (cfg1 & DIVIDER_BM) >> DIVIDER_BP
        fractions = []
        # Only the numerator field differs between the settings written, and each
        # is one write: a new value takes effect at the start of the next AVS clock
        # period (`interface.adoc`), and `_duty` starts measuring four periods on.
        for step, numerator in (
            ("BEFORE", (cfg1 & NUMERATOR_BM) >> NUMERATOR_BP),
            ("SET", QUARTER_NUMERATOR),
            ("BACK", RESET_NUMERATOR),
        ):
            want = (cfg1 & ~NUMERATOR_BM) | ((numerator << NUMERATOR_BP) & NUMERATOR_BM)
            if step != "BEFORE":
                await self.csr_write(f"{label}_{step}", AVS_CFG_1, want)
                await self.csr_read(f"{label}_{step}_RB", AVS_CFG_1, expected=want)
            expected = high_fraction(divisor, numerator)
            measured = await self._duty(f"{label}_{step}")
            assert abs(measured - expected) <= DUTY_TOLERANCE, (
                f"{label}_{step}: with CLK_DIVIDER_VALUE {divisor} and "
                f"CLK_DIVIDER_DUTY_CYCLE_NUMERATOR 0x{numerator:02x} the AVS clock at the pad "
                f"was {100 * measured:.2f}% high, not {100 * expected:.2f}%"
            )
            fractions.append((numerator, measured))
        assert abs(fractions[1][1] - fractions[2][1]) > DUTY_TOLERANCE, (
            f"{label}: the quarter and the reset numerator gave the same high fraction at "
            f"the pad, so the divisor {divisor} cannot show a numerator change: {fractions}"
        )
        cocotb.log.info(
            "CHK-AVS-SLAVE-NUMERATOR: with CLK_DIVIDER_VALUE held at %d and only "
            "AVS_CFG_1.CLK_DIVIDER_DUTY_CYCLE_NUMERATOR changing, the AVS clock at the pad "
            "was %.2f%% high at 0x%02x, %.2f%% at 0x%02x and %.2f%% back at 0x%02x",
            divisor,
            100 * fractions[0][1],
            fractions[0][0],
            100 * fractions[1][1],
            fractions[1][0],
            100 * fractions[2][1],
            fractions[2][0],
        )

    async def _duty(self, label: str) -> float:
        """The high fraction of the AVS clock at the pad over several periods."""
        clk = cocotb.top.tb_avs_clk_from_dut
        for _ in range(4):
            await RisingEdge(clk)
        high = 0.0
        start = get_sim_time("ns")
        rose = start
        for _ in range(DUTY_PERIODS):
            await FallingEdge(clk)
            high += get_sim_time("ns") - rose
            await RisingEdge(clk)
            rose = get_sim_time("ns")
        assert rose > start, f"{label}: the AVS clock did not run"
        return high / (rose - start)

    async def _resync_busy_leg(self) -> None:
        """Request a slave resync while commands are still going out."""
        assert self.driver is not None
        label = "RESYNC_BUSY"
        await self._set_retries(label, 0)
        good = self._word("GOOD")
        count = 2 * BUSY_COMMANDS
        self._send(*([good] * count))
        masters = len(self.driver.masters)
        subframes = len(self.probes.subframes)
        for index in range(BUSY_COMMANDS):
            await self.csr_write(f"{label}_CMD{index}", AVS_CMD, CMD_A)
        mark = await self._force_resync(label)
        for index in range(BUSY_COMMANDS, count):
            await self.csr_write(f"{label}_MORE{index}", AVS_CMD, CMD_B)
        entry, leave = await self._resync_episode(label, mark)
        got = [await self._pop(f"{label}_DRAIN{index}") for index in range(count)]
        assert all(w & READBACK_FIELDS == good & READBACK_FIELDS for w in got), (
            f"{label}: the replies drained were {[hex(w) for w in got]}"
        )
        await self._await_settled(label, masters, count)
        before = sum(1 for start, _ in self.probes.subframes[subframes:] if start < entry)
        assert 0 < before < count, (
            f"{label}: {before} of the {count} master subframes started before the forced "
            f"resync; it has to run after the first command has launched and before the last"
        )
        empty = await self._readback_refused(f"{label}_EMPTY")
        assert empty != 0, (
            f"{label}: AVS_READBACK read with the FIFO empty was answered OKAY; the block "
            f"refuses it"
        )
        cocotb.log.info(
            "CHK-AVS-SLAVE-RESYNC-BUSY: a slave resync forced with %d commands queued and %d "
            "more queued behind it ran on the FSM probe for %d ps after %d of the %d master "
            "subframes had started; all %d commands were answered intact with nothing left "
            "over, and AVS_READBACK read empty was then refused (response %d)",
            BUSY_COMMANDS,
            BUSY_COMMANDS,
            leave - entry,
            before,
            count,
            count,
            empty,
        )

    async def _readback_refused(self, label: str) -> int:
        item = SmcSysAxiItem(f"rd_{label}")
        item.op = SmcSysAxiOp.READ
        item.addr = AVS_READBACK_REG
        item.length = 4
        item.allow_error = True
        await self.start_item(item)
        await self.finish_item(item)
        self.accesses += 1
        assert item.resp_code is not None, f"{label}: the read got no response"
        return item.resp_code

    async def body(self) -> None:
        self.cfg0_saved = await self.csr_read("AVS_CFG_0_SAVE", AVS_CFG_0)
        self.cfg0 = self.cfg0_saved | RESYNC_INTERVAL_BM
        await self._mask("MASK_ALL", MASK_ALL)
        cfg1 = await self.csr_read("AVS_CFG_1_DIVISOR", AVS_CFG_1)
        self.avs_cycle = max((cfg1 & DIVIDER_BM) >> DIVIDER_BP, MIN_DIVISOR)
        clk_periph = cocotb.top.clk_periph_i
        await RisingEdge(clk_periph)
        rose = int(get_sim_time("ps"))
        await RisingEdge(clk_periph)
        self.periph_ps = int(get_sim_time("ps")) - rose
        self.driver = AvsReplyDriver(default=reply(ACK_GOOD, 0, 0))
        self.probes.start()
        await self._set_retries("LEARN", 0)
        await self._await_idle("START")
        await self._force_resync("FIRST")
        await self._await_probe(
            "FIRST_RESYNC",
            lambda: self.probes.resyncs > 0 and self.probes.current != RESYNC,
            (RESYNC_START_AVS_CYCLES + 2 * RESYNC_AVS_CYCLES) * self.avs_cycle,
        )

        for shape in SHAPES:
            await self._learn_crc(shape)
        cocotb.log.info(
            "CHK-AVS-SLAVE-CRC-ONE-GOOD: for each of %d reply shapes exactly one of the eight "
            "CRC-3 codes updated AVS_LATEST_SLAVE_SUBFRAME (%s); the other seven reached "
            "AVS_READBACK with MAX_RETRIES at 0 and left it unchanged",
            len(SHAPES),
            ", ".join(f"{k}={v}" for k, v in self.good_crc.items()),
        )

        await self._good_leg()
        cocotb.log.info(
            "CHK-AVS-SLAVE-READBACK: a good reply 0x%08x reached AVS_READBACK and "
            "AVS_LATEST_SLAVE_SUBFRAME unchanged, and AVS_SLAVE_STATUS showed its acknowledge "
            "and status",
            self._word("GOOD"),
        )
        await self._exhaust_leg()
        await self._recover_leg()
        cocotb.log.info(
            "CHK-AVS-SLAVE-RETRY-CODES: three unavailable replies against a budget of 2 sent "
            "the same command three times, raised TOTAL_RETRIES by 2 and "
            "MAX_RETRIES_ATTEMPTED_INT as the only unmasked source; a bad-CRC acknowledge "
            "followed by a good reply cost one retry and delivered the good one"
        )
        await self._bad_data_leg()
        await self._not_valid_leg()
        cocotb.log.info(
            "CHK-AVS-SLAVE-NO-RETRY: acknowledge 3 was delivered at once with no retry and "
            "shown in AVS_SLAVE_STATUS, and a reply with the frame-valid bit set raised "
            "SLAVE_UNRESPONSIVE_INT as the only unmasked source"
        )

        good = self._word("GOOD")
        kept = await self._buffered_leg("BUFFER_GOOD", self._word("GOOD_2"), False)
        assert [w & READBACK_FIELDS for w in kept] == [
            good & READBACK_FIELDS,
            self._word("GOOD_2") & READBACK_FIELDS,
        ], (
            f"BUFFER_GOOD: the readback order was {[hex(w) for w in kept]}; the retried "
            f"command's good reply comes first, then the one that waited"
        )
        unavailable = self._word("UNAVAILABLE")
        spent = await self._buffered_leg("BUFFER_SPENT", unavailable, True)
        assert [w & READBACK_FIELDS for w in spent] == [
            good & READBACK_FIELDS,
            unavailable & READBACK_FIELDS,
        ], (
            f"BUFFER_SPENT: the readback order was {[hex(w) for w in spent]}; with MAX_RETRIES "
            f"cleared during the retry, the reply that waited is delivered unretried"
        )
        cocotb.log.info(
            "CHK-AVS-SLAVE-BUFFERED: with two commands back to back and the first retried, "
            "the second's reply waited and was delivered after the retry's good reply when "
            "it was good, and delivered as it was, unavailable, when MAX_RETRIES was cleared "
            "during the retry"
        )

        await self._stall_leg()
        await self._slave_interrupt_leg()
        await self._interrupt_launch_leg()
        await self._mask_leg()
        await self._overflow_leg()
        await self._resync_busy_leg()
        await self._numerator_leg()
        self.driver.stop()
        self.probes.stop()
        await self.csr_write("AVS_CFG_0_RESTORE", AVS_CFG_0, self.cfg0_saved)
