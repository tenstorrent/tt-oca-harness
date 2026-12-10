# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Raising each AVSBus FIFO interrupt source and clearing it through the write-1 register.

`AVS_INTERRUPT_CLEAR` is write-only and single-pulse, so writing a bit is only
worth anything with the matching source already raised: a write with nothing
pending clears nothing and proves nothing. The retry sources are covered by
`smc_avsbus_retry_exhaust_test`; the FIFO sources are what this leaf raises.

The mechanisms come from `hw/ip/avsbus_controller/doc/architecture.adoc`
"Command and Response FIFO System" and "Error Handling and Diagnostics":

* a write to `AVS_CMD` when the command FIFO is full "is dropped and raises
  `CMD_FIFO_OVERFLOW_INT`", and `AVS_NORMAL_STATUS.CMD_FIFO_FULL` reports the
  full condition that `CMD_FIFO_FULL_INT` accompanies,
* a response pushed while the readback FIFO is full is "dropped and raises
  `READBACK_OVERFLOW_INT`", with `READBACK_FIFO_FULL_INT` for the full
  condition and `READBACK_HAS_DATA_INT` for a response waiting to be read,
* and "read of an empty readback FIFO" raises `READBACK_UNDERFLOW_INT`.

Every source is unmasked first. At reset all nine mask fields are set, so a
raised source never reaches the block's interrupt output; with the mask
cleared the output follows the pending sources.

Each source is read clear in `AVS_INTERRUPT` before its stimulus, raised,
observed set, read set again immediately before its clear, cleared through
`AVS_INTERRUPT_CLEAR`, and observed gone. `avsbus_controller.rdl` describes an
`AVS_INTERRUPT` bit as "an interrupt has occurred" and gives the write to
`AVS_INTERRUPT_CLEAR` as the way to clear it, so a full or has-data bit is
still set once its FIFO has drained; the read before the clear grades that,
and it is what ties the bit going away to the write rather than to the FIFO.
Because a later source is raised while an earlier one is still pending, the
output's level alone cannot say which source drives it; each raised source is
therefore witnessed through the mask: with every mask bit closed the output
must read 0, and with that source's bit alone open it must read 1.

The readback FIFO is filled first, one command at a time, and left full while
the command FIFO is filled: `architecture.adoc` states "While the readback FIFO
is full the master launches no further commands", so nothing drains the
command FIFO while it fills and the full condition does not depend on winning
a race against the protocol engine. The readback FIFO is read full again after
the command-side checks, which shows the stall held across them. Depths come
from the generated register header's reset values for the vacant-slot fields,
not from the design.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

from .smc_avsbus_protocol_utils import (
    AVS_CMD,
    AVS_FIFOS_STATUS,
    AVS_INTERRUPT,
    AVS_INTERRUPT_CLEAR,
    AVS_INTERRUPT_MASK,
    AVS_NORMAL_STATUS,
    AVS_READBACK,
    CMD_FIFO_DEPTH,
    CMD_FIFO_OCCUPIED_BM,
    CMD_FIFO_OCCUPIED_BP,
    CMD_TYPE_READ,
    RB_FIFO_DEPTH,
    RB_FIFO_OCCUPIED_BM,
    RB_FIFO_OCCUPIED_BP,
    READ_CMD_DATA,
    avs_field,
    build_avs_cmd,
    fifo_field,
    set_avs_sdata,
)
from .smc_csr_seq_utils import SmcCsrSeq

CMD_FIFO_FULL_BM = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__CMD_FIFO_FULL_INT_bm")
CMD_FIFO_OVERFLOW_BM = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__CMD_FIFO_OVERFLOW_INT_bm")
READBACK_FIFO_FULL_BM = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__READBACK_FIFO_FULL_INT_bm")
READBACK_UNDERFLOW_BM = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__READBACK_UNDERFLOW_INT_bm")
READBACK_HAS_DATA_INT_BM = avs_field("AVSBUS_CONTROLLER__AVS_INTERRUPT__READBACK_HAS_DATA_INT_bm")

CLEAR_CMD_FIFO_FULL_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_CLEAR__CLEAR_CMD_FIFO_FULL_INT_bm"
)
CLEAR_CMD_FIFO_OVERFLOW_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_CLEAR__CLEAR_CMD_FIFO_OVERFLOW_INT_bm"
)
CLEAR_READBACK_FIFO_FULL_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_CLEAR__CLEAR_READBACK_FIFO_FULL_INT_bm"
)
CLEAR_READBACK_UNDERFLOW_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_CLEAR__CLEAR_READBACK_UNDERFLOW_INT_bm"
)
CLEAR_READBACK_HAS_DATA_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_CLEAR__CLEAR_READBACK_HAS_DATA_INT_bm"
)

DISABLE_CMD_FIFO_FULL_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_CMD_FIFO_FULL_INT_bm"
)
DISABLE_CMD_FIFO_OVERFLOW_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_CMD_FIFO_OVERFLOW_INT_bm"
)
DISABLE_READBACK_FIFO_FULL_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_READBACK_FIFO_FULL_INT_bm"
)
DISABLE_READBACK_UNDERFLOW_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_READBACK_UNDERFLOW_INT_bm"
)
DISABLE_READBACK_HAS_DATA_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_READBACK_HAS_DATA_INT_bm"
)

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


def _or_fields(register: str, prefix: str, suffix: str = "bm") -> int:
    value = 0
    for source in INTERRUPT_SOURCES:
        field = f"AVSBUS_CONTROLLER__{register}__{prefix}_{source}"
        if suffix == "reset":
            value |= avs_field(f"{field}_reset") << avs_field(f"{field}_bp")
        else:
            value |= avs_field(f"{field}_bm")
    return value


# Every mask field, all set at reset so every source is masked out. Clearing
# them is what lets a raised source reach the block's interrupt output.
AVS_INTERRUPT_MASK_RESET = _or_fields("AVS_INTERRUPT_MASK", "DISABLE", "reset")
# AVS_SLAVE_ISSUED_INTERRUPT (bit 0) is re-armed by the slave-interrupt
# detector from the idle level of the AVS serial data line, so it returns
# immediately after every clear and would hold the output high whatever the
# FIFO sources do. It stays masked; the other eight are opened.
AVS_INTERRUPT_SLAVE_ISSUED = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT__AVS_SLAVE_ISSUED_INTERRUPT_bm"
)
AVS_INTERRUPT_MASK_FIFO_OPEN = avs_field(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_MASK__DISABLE_AVS_SLAVE_ISSUED_INTERRUPT_bm"
)
# Every clear field, for returning the block to no-sources-pending at entry.
AVS_INTERRUPT_CLEAR_ALL = _or_fields("AVS_INTERRUPT_CLEAR", "CLEAR")

CMD_FIFO_EMPTY_STATUS_BM = avs_field("AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__CMD_FIFO_EMPTY_bm")
AVS_BUS_IS_IDLE_BM = avs_field("AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__AVS_BUS_IS_IDLE_bm")
CMD_FIFO_FULL_STATUS_BM = avs_field("AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__CMD_FIFO_FULL_bm")
READBACK_FIFO_FULL_STATUS_BM = avs_field(
    "AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__READBACK_FIFO_FULL_bm"
)


# One command word per queue slot, distinguishable on the wire.
def _cmd(rail: int) -> int:
    return build_avs_cmd(CMD_TYPE_READ, 0, 0x2, rail & 0xF, READ_CMD_DATA)


POLL_CYCLES = 200
POLL_LIMIT = 200
SETTLE_CYCLES = 200


class smc_avsbus_interrupt_sources_test_seq(SmcCsrSeq):
    """Raise each AVSBus FIFO interrupt source and clear it through the write-1 register."""

    def __init__(self, name: str = "smc_avsbus_interrupt_sources_test_seq") -> None:
        super().__init__(name)
        self.raised: list[str] = []
        self.witnessed: list[str] = []
        self.cmd_depth_seen = 0
        self.rb_depth_seen = 0

    async def _interrupt(self, label: str) -> int:
        return await self.csr_read(f"AVS_INTR_{label}", AVS_INTERRUPT)

    @staticmethod
    def _irq() -> int:
        raw = cocotb.top.tb_avsbus_irq.value
        assert raw.is_resolvable, f"AVSBus IRQ is not resolvable: {raw}"
        return int(raw)

    async def _await_irq(self, want: int, label: str) -> None:
        """Bounded wait for the block's interrupt output to reach ``want``."""
        seen = self._irq()
        for _ in range(POLL_LIMIT):
            if seen == want:
                return
            await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)
            seen = self._irq()
        raise AssertionError(
            f"{label}: the AVSBus interrupt output stayed {seen}, expected {want}; with the "
            f"mask cleared a pending source must reach it"
        )

    async def _require_clear(self, label: str, source_bm: int, before: str) -> int:
        """Require the source to read clear in ``AVS_INTERRUPT`` before its stimulus."""
        value = await self._interrupt(f"{label}_BEFORE")
        assert not value & source_bm, (
            f"{label}: AVS_INTERRUPT already reports 0x{source_bm:03x} before {before} "
            f"(AVS_INTERRUPT=0x{value:08x}); a source pending beforehand cannot be shown "
            f"to have been raised by it"
        )
        return value

    async def _output_follows(self, label: str, disable_bm: int) -> None:
        """Witness one pending source on the interrupt output through the mask.

        With every mask bit closed the output must read 0; with this source's
        bit alone open it must read 1. The FIFO mask is restored afterwards.
        """
        await self.csr_write(f"AVS_MASK_ALL_{label}", AVS_INTERRUPT_MASK, AVS_INTERRUPT_MASK_RESET)
        await self._await_irq(0, f"AVS_IRQ_{label}_MASKED")
        await self.csr_write(
            f"AVS_MASK_ONLY_{label}", AVS_INTERRUPT_MASK, AVS_INTERRUPT_MASK_RESET & ~disable_bm
        )
        await self._await_irq(1, f"AVS_IRQ_{label}")
        await self.csr_write(
            f"AVS_MASK_FIFO_OPEN_{label}", AVS_INTERRUPT_MASK, AVS_INTERRUPT_MASK_FIFO_OPEN
        )
        self.witnessed.append(label)

    async def _clear_and_check(self, label: str, clear_bm: int, source_bm: int) -> int:
        """Require the source set, write its clear bit, then require it gone.

        The read before the write is graded: `avsbus_controller.rdl` gives the
        write to `AVS_INTERRUPT_CLEAR` as what clears an `AVS_INTERRUPT` bit,
        so a raised source is still set when the clear is written, whether or
        not its condition still holds.
        """
        before = await self._interrupt(f"{label}_PRE_CLEAR")
        assert before & source_bm, (
            f"{label}: AVS_INTERRUPT no longer reports 0x{source_bm:03x} before "
            f"AVS_INTERRUPT_CLEAR was written (AVS_INTERRUPT=0x{before:08x}); the register "
            f"description gives the clear write as what clears an interrupt bit"
        )
        cocotb.log.info(
            "CTRL-AVS-INT-SET-BEFORE-CLEAR: %s read set in AVS_INTERRUPT (0x%08x) immediately "
            "before AVS_INTERRUPT_CLEAR <= 0x%03x",
            label,
            before,
            clear_bm,
        )
        await self.csr_write(f"AVS_CLR_{label}", AVS_INTERRUPT_CLEAR, clear_bm)
        after = 0
        for _ in range(POLL_LIMIT):
            after = await self._interrupt(f"{label}_CLEARED")
            if not after & source_bm:
                return after
            await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)
        raise AssertionError(
            f"{label}: AVS_INTERRUPT still reports 0x{after & source_bm:03x} after "
            f"AVS_INTERRUPT_CLEAR <= 0x{clear_bm:03x} (AVS_INTERRUPT=0x{after:08x})"
        )

    async def _wait_interrupt(self, label: str, source_bm: int, what: str) -> int:
        value = 0
        for _ in range(POLL_LIMIT):
            value = await self._interrupt(label)
            if value & source_bm:
                return value
            await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)
        raise AssertionError(
            f"{label}: AVS_INTERRUPT never raised 0x{source_bm:03x} after {what} "
            f"(AVS_INTERRUPT=0x{value:08x})"
        )

    async def _readback_occupied(self, label: str) -> tuple[int, int]:
        fifos = await self.csr_read(f"AVS_FIFOS_STATUS_{label}", AVS_FIFOS_STATUS)
        return fifo_field(fifos, RB_FIFO_OCCUPIED_BM, RB_FIFO_OCCUPIED_BP), fifos

    async def _require_readback_full(self, label: str, when: str) -> None:
        """Require the readback FIFO full: the condition that stalls command launch."""
        occupied, fifos = await self._readback_occupied(label)
        status = await self.csr_read(f"AVS_NORMAL_STATUS_{label}", AVS_NORMAL_STATUS)
        assert occupied == RB_FIFO_DEPTH and status & READBACK_FIFO_FULL_STATUS_BM, (
            f"{label}: the readback FIFO holds {occupied} of {RB_FIFO_DEPTH} entries {when} "
            f"(AVS_FIFOS_STATUS=0x{fifos:08x}, AVS_NORMAL_STATUS=0x{status:08x}); only a full "
            f"readback FIFO keeps the master from draining the command FIFO"
        )

    # --- readback FIFO has data, then full --------------------------------
    async def _readback_fifo(self) -> None:
        await self._require_clear(
            "RB_HAS_DATA", READBACK_HAS_DATA_INT_BM, "the first command is answered"
        )
        await self._require_clear("RB_FULL", READBACK_FIFO_FULL_BM, "the readback FIFO fills")
        await self._require_clear("CMD_FULL", CMD_FIFO_FULL_BM, "the command FIFO is filled")

        # One command at a time, each answered before the next is written, so
        # the command FIFO never holds more than one entry while the readback
        # FIFO fills.
        fifos = 0
        for slot in range(RB_FIFO_DEPTH):
            await self.csr_write(f"AVS_CMD_RB_FILL_{slot}", AVS_CMD, _cmd(slot))
            for _ in range(POLL_LIMIT):
                self.rb_depth_seen, fifos = await self._readback_occupied(f"RB_FILL_{slot}")
                if self.rb_depth_seen > slot:
                    break
                await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)
            assert self.rb_depth_seen == slot + 1, (
                f"readback FIFO holds {self.rb_depth_seen} entries after command {slot} was "
                f"queued against the responding pad, expected {slot + 1} "
                f"(AVS_FIFOS_STATUS=0x{fifos:08x})"
            )
            if slot == 0:
                await self._wait_interrupt(
                    "RB_HAS_DATA",
                    READBACK_HAS_DATA_INT_BM,
                    "the first command was answered by the responding pad",
                )
                self.raised.append("READBACK_HAS_DATA_INT")
                await self._output_follows("RB_HAS_DATA", DISABLE_READBACK_HAS_DATA_BM)

        await self._require_readback_full("RB_FULL", "after one answered command per slot")
        await self._wait_interrupt(
            "RB_FULL", READBACK_FIFO_FULL_BM, "the readback FIFO filled with responses"
        )
        self.raised.append("READBACK_FIFO_FULL_INT")
        await self._output_follows("RB_FULL", DISABLE_READBACK_FIFO_FULL_BM)

    # --- command FIFO full, then overflow ---------------------------------
    async def _command_fifo(self) -> None:
        await self._require_clear("CMD_FULL", CMD_FIFO_FULL_BM, "the command FIFO is filled")
        await self._require_readback_full("STALL_BEFORE", "before the command FIFO is filled")
        for slot in range(CMD_FIFO_DEPTH):
            await self.csr_write(f"AVS_CMD_FILL_{slot}", AVS_CMD, _cmd(slot))
        fifos = await self.csr_read("AVS_FIFOS_STATUS_CMD_FULL", AVS_FIFOS_STATUS)
        self.cmd_depth_seen = fifo_field(fifos, CMD_FIFO_OCCUPIED_BM, CMD_FIFO_OCCUPIED_BP)
        assert self.cmd_depth_seen == CMD_FIFO_DEPTH, (
            f"command FIFO holds {self.cmd_depth_seen} of the {CMD_FIFO_DEPTH} commands "
            f"written with the readback FIFO full (AVS_FIFOS_STATUS=0x{fifos:08x})"
        )
        status = await self.csr_read("AVS_NORMAL_STATUS_CMD_FULL", AVS_NORMAL_STATUS)
        assert status & CMD_FIFO_FULL_STATUS_BM, (
            f"AVS_NORMAL_STATUS.CMD_FIFO_FULL clear with {self.cmd_depth_seen} of "
            f"{CMD_FIFO_DEPTH} slots occupied (0x{status:08x})"
        )
        await self._wait_interrupt(
            "CMD_FULL", CMD_FIFO_FULL_BM, f"{CMD_FIFO_DEPTH} commands filled the command FIFO"
        )
        self.raised.append("CMD_FIFO_FULL_INT")
        await self._output_follows("CMD_FULL", DISABLE_CMD_FIFO_FULL_BM)

        # One more write than the FIFO can take. The block refuses it on the
        # bus as well as flagging it, so the access itself is an observable of
        # the full condition.
        await self._require_clear(
            "CMD_OVERFLOW", CMD_FIFO_OVERFLOW_BM, "the write against the full command FIFO"
        )
        await self.csr_write_expect_error("AVS_CMD_OVERFLOW", AVS_CMD, _cmd(CMD_FIFO_DEPTH))
        await self._wait_interrupt(
            "CMD_OVERFLOW",
            CMD_FIFO_OVERFLOW_BM,
            "a further AVS_CMD write against a full command FIFO",
        )
        fifos = await self.csr_read("AVS_FIFOS_STATUS_CMD_OVERFLOW", AVS_FIFOS_STATUS)
        still = fifo_field(fifos, CMD_FIFO_OCCUPIED_BM, CMD_FIFO_OCCUPIED_BP)
        assert still == CMD_FIFO_DEPTH, (
            f"command FIFO holds {still} entries after a write against a full FIFO, which the "
            f"documentation says is dropped (AVS_FIFOS_STATUS=0x{fifos:08x})"
        )
        self.raised.append("CMD_FIFO_OVERFLOW_INT")
        await self._output_follows("CMD_OVERFLOW", DISABLE_CMD_FIFO_OVERFLOW_BM)
        await self._clear_and_check(
            "CMD_OVERFLOW", CLEAR_CMD_FIFO_OVERFLOW_BM, CMD_FIFO_OVERFLOW_BM
        )
        await self._require_readback_full("STALL_AFTER", "after the command-side checks")
        cocotb.log.info(
            "CHK-AVS-CMD-FIFO-OVERFLOW-INT: a further AVS_CMD write against the full FIFO was "
            "refused on the bus and dropped -- the occupancy stayed at %d -- and raised "
            "CMD_FIFO_OVERFLOW_INT, which AVS_INTERRUPT_CLEAR then removed",
            CMD_FIFO_DEPTH,
        )

    # --- drain both FIFOs, then clear the full and has-data sources -------
    async def _drain(self) -> None:
        # Reading the readback FIFO lifts the stall: the master launches the
        # queued commands and the command FIFO leaves the full condition. Each
        # full and has-data source is cleared after its condition has ended:
        # read set with the condition gone, then cleared, it shows the bit
        # held until the write. AVS_READBACK is read only while the FIFO
        # reports entries, which keeps the underflow source clear for its own
        # leg.
        popped = 0
        cmd_full_cleared = False
        for _ in range(POLL_LIMIT):
            status = await self.csr_read("AVS_NORMAL_STATUS_DRAIN", AVS_NORMAL_STATUS)
            occupied, _ = await self._readback_occupied("DRAIN")
            for _ in range(occupied):
                await self.csr_read(f"AVS_READBACK_POP{popped}", AVS_READBACK)
                popped += 1
            if not cmd_full_cleared and not status & CMD_FIFO_FULL_STATUS_BM:
                await self._clear_and_check("CMD_FULL", CLEAR_CMD_FIFO_FULL_BM, CMD_FIFO_FULL_BM)
                cmd_full_cleared = True
            # Idle with the command FIFO empty when the status was sampled: no
            # response can arrive after it, so the pops above emptied the FIFO.
            if (
                status & CMD_FIFO_EMPTY_STATUS_BM
                and status & AVS_BUS_IS_IDLE_BM
                and popped == RB_FIFO_DEPTH + CMD_FIFO_DEPTH
            ):
                break
            await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)
        else:
            raise AssertionError(
                f"the FIFOs never drained after AVS_READBACK was read: {popped} of "
                f"{RB_FIFO_DEPTH + CMD_FIFO_DEPTH} responses read back, CMD_FIFO_FULL "
                f"{'cleared' if cmd_full_cleared else 'still set'} "
                f"(AVS_NORMAL_STATUS=0x{status:08x})"
            )
        assert cmd_full_cleared, (
            f"the command FIFO never left the full condition after the readback FIFO was read "
            f"(AVS_NORMAL_STATUS=0x{status:08x})"
        )
        occupied, fifos = await self._readback_occupied("DRAINED")
        assert occupied == 0, (
            f"readback FIFO holds {occupied} entries with the bus idle and every one of the "
            f"{popped} responses read out (AVS_FIFOS_STATUS=0x{fifos:08x})"
        )
        cocotb.log.info(
            "CHK-AVS-CMD-FIFO-FULL-INT: %d commands queued with the readback FIFO full filled "
            "the command FIFO, raising CMD_FIFO_FULL_INT with AVS_NORMAL_STATUS.CMD_FIFO_FULL "
            "set; with AVS_NORMAL_STATUS.CMD_FIFO_FULL clear again the flag still read set, and "
            "AVS_INTERRUPT_CLEAR then removed it",
            CMD_FIFO_DEPTH,
        )

        await self._clear_and_check("RB_FULL", CLEAR_READBACK_FIFO_FULL_BM, READBACK_FIFO_FULL_BM)
        cocotb.log.info(
            "CHK-AVS-READBACK-FIFO-FULL-INT: %d responses filled the readback FIFO with "
            "AVS_NORMAL_STATUS.READBACK_FIFO_FULL set, raising READBACK_FIFO_FULL_INT; with "
            "the entries read out the flag still read set, and AVS_INTERRUPT_CLEAR then "
            "removed it",
            self.rb_depth_seen,
        )

        await self._clear_and_check(
            "RB_HAS_DATA", CLEAR_READBACK_HAS_DATA_BM, READBACK_HAS_DATA_INT_BM
        )
        cocotb.log.info(
            "CHK-AVS-READBACK-HAS-DATA-INT: the response to the first command raised "
            "READBACK_HAS_DATA_INT; with all %d responses read out and the readback FIFO "
            "empty the flag still read set, and AVS_INTERRUPT_CLEAR then removed it",
            popped,
        )

    # --- readback underflow ------------------------------------------------
    async def _readback_underflow(self) -> None:
        await self._require_clear(
            "RB_UNDERFLOW", READBACK_UNDERFLOW_BM, "AVS_READBACK is read with the FIFO empty"
        )
        await self.csr_read_decerr_zero("AVS_READBACK_EMPTY", AVS_READBACK)
        await self._wait_interrupt(
            "RB_UNDERFLOW", READBACK_UNDERFLOW_BM, "AVS_READBACK was read with the FIFO empty"
        )
        self.raised.append("READBACK_UNDERFLOW_INT")
        await self._output_follows("RB_UNDERFLOW", DISABLE_READBACK_UNDERFLOW_BM)
        await self._clear_and_check(
            "RB_UNDERFLOW", CLEAR_READBACK_UNDERFLOW_BM, READBACK_UNDERFLOW_BM
        )
        cocotb.log.info(
            "CHK-AVS-READBACK-UNDERFLOW-INT: reading AVS_READBACK on an empty FIFO raised "
            "READBACK_UNDERFLOW_INT, which AVS_INTERRUPT_CLEAR then removed"
        )

    async def body(self) -> None:
        set_avs_sdata(0)
        # Unmask the FIFO sources. At reset all nine are masked, so a raised
        # source never reaches the block's interrupt output and the output
        # cannot witness anything. With the mask open the output follows the
        # pending FIFO sources, which is what the checks below read.
        await self.csr_read(
            "AVS_INTERRUPT_MASK_RESET", AVS_INTERRUPT_MASK, expected=AVS_INTERRUPT_MASK_RESET
        )
        await self.csr_write(
            "AVS_INTERRUPT_MASK_OPEN", AVS_INTERRUPT_MASK, AVS_INTERRUPT_MASK_FIFO_OPEN
        )
        await self.csr_read(
            "AVS_INTERRUPT_MASK_OPEN_RB", AVS_INTERRUPT_MASK, expected=AVS_INTERRUPT_MASK_FIFO_OPEN
        )
        # Opening the mask exposes whatever bring-up left pending, so the entry
        # state is established rather than assumed: clear everything, then
        # require the output to be low before any source is raised.
        await self.csr_write(
            "AVS_INTERRUPT_CLEAR_ENTRY", AVS_INTERRUPT_CLEAR, AVS_INTERRUPT_CLEAR_ALL
        )
        pending = await self._interrupt("ENTRY")
        assert pending & ~AVS_INTERRUPT_SLAVE_ISSUED == 0, (
            f"AVS_INTERRUPT still reports 0x{pending:08x} after every clear bit was written "
            f"with no FIFO condition holding"
        )
        await self._await_irq(0, "AVS_IRQ_ENTRY")

        await self._readback_fifo()
        await self._command_fifo()
        await self._drain()
        await self._readback_underflow()

        # Every source has been raised and cleared with the mask open, so the
        # output must now be back down.
        await self._await_irq(0, "AVS_IRQ_FINAL")
        assert self.witnessed == [
            "RB_HAS_DATA",
            "RB_FULL",
            "CMD_FULL",
            "CMD_OVERFLOW",
            "RB_UNDERFLOW",
        ], f"interrupt output witnessed for {self.witnessed}, not for every raised source"
        cocotb.log.info(
            "CHK-AVS-IRQ-UNMASKED: the block's interrupt output read low at entry with every "
            "source cleared; for each of the %d raised sources it read 0 with every mask bit "
            "closed and 1 with that source's mask bit alone open (%s); it returned low once "
            "every source had been cleared through AVS_INTERRUPT_CLEAR",
            len(self.witnessed),
            ", ".join(self.witnessed),
        )
        await self.csr_write(
            "AVS_INTERRUPT_MASK_RESTORE", AVS_INTERRUPT_MASK, AVS_INTERRUPT_MASK_RESET
        )
        await self.csr_read(
            "AVS_INTERRUPT_MASK_RESTORE_RB",
            AVS_INTERRUPT_MASK,
            expected=AVS_INTERRUPT_MASK_RESET,
        )
        set_avs_sdata(1)
        cocotb.log.info(
            "CHK-AVS-INTERRUPT-CLEAR-SOURCES: %d AVSBus FIFO interrupt sources were each "
            "read clear in AVS_INTERRUPT before their stimulus, raised, observed set, read set "
            "again immediately before the clear, cleared through the write-only "
            "AVS_INTERRUPT_CLEAR and observed gone: %s",
            len(self.raised),
            ", ".join(self.raised),
        )
