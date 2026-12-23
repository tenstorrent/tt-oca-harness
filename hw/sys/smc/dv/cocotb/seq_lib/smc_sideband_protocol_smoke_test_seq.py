# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sideband representative CSR precheck.

Every OKAY status read carries an exact expected word built from the generated
PeakRDL header ``hw/ip/avsbus_controller/regs/gen/c/avsbus_controller.h``
(field masks / positions / RDL reset values) plus the RDL field descriptions of
the post-reset idle state -- never from the RTL.

AVS_DEBUG_READBACK non-destructiveness
---------------------------------------------------------
``hw/ip/avsbus_controller/doc/architecture.adoc`` "Response Inspection":
"`AVS_DEBUG_READBACK` mirrors the top of the FIFO without advancing it, and
reads 0xFFFFFFFF when the FIFO is empty." Both halves are graded.

* Empty FIFO: two debug reads return 0xFFFFFFFF and leave
  ``AVS_INTERRUPT.READBACK_UNDERFLOW_INT`` clear. The AVS_READBACK read that
  follows must raise exactly that flag, so its staying clear is a measurement.
* Two replies in the FIFO: a bit-level responder answers two commands with two
  different words. Two debug reads return the first word and the FIFO still
  counts two replies; AVS_READBACK then returns that first word, the count
  drops to one, the debug register shows the second word, and the second pop
  empties the FIFO, after which the debug register reads 0xFFFFFFFF again. A
  debug read that popped would lose a reply and fail the count and the pop.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles

# ``_REPO`` / ``_field_mask`` come from the authoritative-map module:
# it is the single place that knows the repo layout and how to read a generated
# PeakRDL C header, and AVSBus has no ``smc_addr_map`` accessor of its own.
from .smc_addr_map import _REPO, _field_mask, smc_addr
from .smc_avsbus_protocol_utils import (
    AVS_CMD,
    CMD_TYPE_READ,
    RB_FIFO_OCCUPIED_BM,
    RB_FIFO_OCCUPIED_BP,
    READ_CMD_DATA,
    build_avs_cmd,
    crc3,
    fifo_field,
)
from .smc_avsbus_slave_reply_test_seq import ACK_GOOD, CLEAR_ALL, AvsReplyDriver, reply
from .smc_csr_seq_utils import SmcCsrSeq

_AVSBUS_H = _REPO / "hw" / "ip" / "avsbus_controller" / "regs" / "gen" / "c" / "avsbus_controller.h"


def _avs(symbol: str) -> int:
    """Field mask / position / reset value from generated ``avsbus_controller.h``."""
    return _field_mask(_AVSBUS_H, symbol)


# --- Authoritative AVSBus window (PeakRDL smc_addr.h) ---
AVS_READBACK = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_READBACK_BASE_ADDR")
AVS_DEBUG_READBACK = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_DEBUG_READBACK_BASE_ADDR")
AVS_NORMAL_STATUS = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_NORMAL_STATUS_BASE_ADDR")
AVS_SLAVE_STATUS = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_SLAVE_STATUS_BASE_ADDR")
AVS_FIFOS_STATUS = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_FIFOS_STATUS_BASE_ADDR")
AVS_INTERRUPT = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_INTERRUPT_BASE_ADDR")
AVS_INTERRUPT_MASK = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_INTERRUPT_MASK_BASE_ADDR")
# avsbus_controller.rdl AVS_INTERRUPT_MASK -- nine rw fields, all masked at reset.
AVS_INTERRUPT_MASK_RESET = 0x1FF
AVS_INTERRUPT_CLEAR = smc_addr("SMC_TOP_SMC_AVSBUS_CONTROLLER_AVS_INTERRUPT_CLEAR_BASE_ADDR")

# --- Readback-pointer witness (see module docstring) ---
# ``AVS_INTERRUPT`` reset word: every interrupt field's RDL reset is 0, so the
# whole register reads 0x00000000 with nothing pending.
AVS_INTERRUPT_NONE_PENDING = 0x00000000
# The single flag the readback pointer raises when it is advanced on an empty
# FIFO (avsbus_controller.rdl AVS_INTERRUPT.READBACK_UNDERFLOW_INT). Mask by
# symbol from the generated header.
AVS_READBACK_UNDERFLOW = _avs("AVSBUS_CONTROLLER__AVS_INTERRUPT__READBACK_UNDERFLOW_INT_bm")
# Write-1 clear for the same flag (AVS_INTERRUPT_CLEAR.CLEAR_READBACK_UNDERFLOW_INT
# in avsbus_controller.rdl); leaves the block back at "no pending interrupts".
AVS_CLEAR_READBACK_UNDERFLOW = _avs(
    "AVSBUS_CONTROLLER__AVS_INTERRUPT_CLEAR__CLEAR_READBACK_UNDERFLOW_INT_bm"
)

# --- Exact expected words for the untouched, no-command-ever-issued state ---
# AVS_NORMAL_STATUS: the RDL descriptions define the idle state directly --
# command FIFO empty and neither master nor slave driving the AVS bus. Every
# other bit in the register is an activity/error indicator whose RDL reset is 0
# and which cannot have been set because no AVS_CMD was ever written.
AVS_NORMAL_STATUS_IDLE = _avs("AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__CMD_FIFO_EMPTY_bm") | _avs(
    "AVSBUS_CONTROLLER__AVS_NORMAL_STATUS__AVS_BUS_IS_IDLE_bm"
)

# AVS_SLAVE_STATUS: no slave subframe has been received, so both fields hold
# their RDL reset values.
AVS_SLAVE_STATUS_RESET = (
    _avs("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_ACK_reset")
    << _avs("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_ACK_bp")
) | (
    _avs("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_STATUS_RESPONSE_reset")
    << _avs("AVSBUS_CONTROLLER__AVS_SLAVE_STATUS__AVS_SLAVE_STATUS_RESPONSE_bp")
)

# AVS_FIFOS_STATUS: both FIFOs empty -> occupied = 0, vacant = full depth. The
# depths come from the RDL reset values of the vacant-slot fields.
AVS_FIFOS_STATUS_EMPTY = (
    (
        _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__CMD_FIFO_OCCUPIED_SLOTS_reset")
        << _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__CMD_FIFO_OCCUPIED_SLOTS_bp")
    )
    | (
        _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__CMD_FIFO_VACANT_SLOTS_reset")
        << _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__CMD_FIFO_VACANT_SLOTS_bp")
    )
    | (
        _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__READBACK_FIFO_OCCUPIED_SLOTS_reset")
        << _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__READBACK_FIFO_OCCUPIED_SLOTS_bp")
    )
    | (
        _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__READBACK_FIFO_VACANT_SLOTS_reset")
        << _avs("AVSBUS_CONTROLLER__AVS_FIFOS_STATUS__READBACK_FIFO_VACANT_SLOTS_bp")
    )
)

# architecture.adoc "Response Inspection": the word AVS_DEBUG_READBACK reads
# while the readback FIFO is empty.
AVS_DEBUG_READBACK_EMPTY = 0xFFFFFFFF


def _good_reply(status: int, data: int) -> int:
    """A valid slave subframe with acknowledge 0 and its CRC-3."""
    word = reply(ACK_GOOD, status, data)
    return word | crc3(word)


# Two commands and the two different replies the responder gives them.
LOADED_COMMANDS = (
    build_avs_cmd(CMD_TYPE_READ, 0, 0x0, 0x3, READ_CMD_DATA),
    build_avs_cmd(CMD_TYPE_READ, 0, 0xE, 0x5, READ_CMD_DATA),
)
LOADED_REPLIES = (_good_reply(0x10, 0x1234), _good_reply(0x11, 0x2468))
# A pop reaches the FIFO status a few register-clock cycles after its read
# completes, so every count is read this many clk_smc_i later.
POP_SETTLE_CYCLES = 40
POLL_CYCLES = 100
POLL_LIMIT = 200
# Accesses of the loaded-FIFO leg, its polls excluded: two commands, the debug
# pair, a count, a pop, a count, a debug read, a pop, a count, a debug read,
# the clear and the final AVS_INTERRUPT read.
SIDEBAND_LOADED_ACCESSES = 13

# Value-checked OKAY status reads. Every row carries an exact expected word, so
# the loop below needs no slice and no `expected is not None` guard: a row added
# without an expectation is a TypeError/None compare, not a silently skipped
# read.
SIDEBAND_OKAY_READS = [
    ("AVS_NORMAL_STATUS", AVS_NORMAL_STATUS, AVS_NORMAL_STATUS_IDLE),
    ("AVS_SLAVE_STATUS", AVS_SLAVE_STATUS, AVS_SLAVE_STATUS_RESET),
    ("AVS_FIFOS_STATUS", AVS_FIFOS_STATUS, AVS_FIFOS_STATUS_EMPTY),
]
SIDEBAND_ERR_READS = [
    ("AVS_READBACK", AVS_READBACK),
]
# AVS_DEBUG_READBACK is read twice (the non-destructive-mirror pair) from its own
# constant above; the rest is one access per table row. Derived from what the body
# actually performs, so the end-gate count cannot drift from the loops.
SIDEBAND_DEBUG_READBACK_ACCESSES = 2
# AVS_INTERRUPT is read four times (before the pair, after the pair, after the
# pointer-advancing AVS_READBACK, and after the write-1-clear) plus the one
# AVS_INTERRUPT_CLEAR write.
SIDEBAND_INTERRUPT_ACCESSES = 5
SIDEBAND_TOTAL_ACCESSES = (
    SIDEBAND_DEBUG_READBACK_ACCESSES
    + SIDEBAND_INTERRUPT_ACCESSES
    + len(SIDEBAND_OKAY_READS)
    + len(SIDEBAND_ERR_READS)
)


class smc_sideband_protocol_smoke_test_seq(SmcCsrSeq):
    async def body(self) -> None:
        # Entry state: no interrupt is pending, so READBACK_UNDERFLOW_INT is 0
        # and any later 1 must have been raised by something this body did.
        await self.csr_read(
            "AVS_INTERRUPT_ENTRY",
            AVS_INTERRUPT,
            expected=AVS_INTERRUPT_NONE_PENDING,
        )

        # The two AVS_DEBUG_READBACK reads of the empty FIFO: the documented empty
        # word, and a readback pointer left alone, which the AVS_INTERRUPT read
        # below measures.
        dbg = await self.csr_read(
            "AVS_DEBUG_READBACK", AVS_DEBUG_READBACK, expected=AVS_DEBUG_READBACK_EMPTY
        )
        dbg_again = await self.csr_read(
            "AVS_DEBUG_READBACK_REREAD", AVS_DEBUG_READBACK, expected=AVS_DEBUG_READBACK_EMPTY
        )
        # Exact expectation: still nothing pending. A DUT whose debug read did
        # advance/pop the readback pointer would have raised
        # READBACK_UNDERFLOW_INT here, because the readback FIFO is
        # empty in this scenario (no AVS_CMD was ever written -- AVS_FIFOS_STATUS
        # below value-compares that). The contrast leg further down proves this
        # flag can reach 1 over this same path, so this is not a stuck-at-0 pass.
        await self.csr_read(
            "AVS_INTERRUPT_AFTER_DEBUG_READBACK",
            AVS_INTERRUPT,
            expected=AVS_INTERRUPT_NONE_PENDING,
        )
        cocotb.log.info(
            "CHK-AVS-DEBUG-READBACK-EMPTY: 0x%08x read twice with the readback FIFO "
            "empty -> 0x%08X and 0x%08X, the documented empty word, and AVS_INTERRUPT "
            "@ 0x%08x still == 0x%08X, so READBACK_UNDERFLOW_INT (bm 0x%02X) stayed "
            "clear; the AVS_READBACK read further down raises it",
            AVS_DEBUG_READBACK,
            dbg,
            dbg_again,
            AVS_INTERRUPT,
            AVS_INTERRUPT_NONE_PENDING,
            AVS_READBACK_UNDERFLOW,
        )

        for name, addr, expected in SIDEBAND_OKAY_READS:
            await self.csr_read(name, addr, expected=expected)
            # csr_read passes ``expected`` to the scoreboard, which fails the run
            # on any rdata mismatch -- so reaching this line means the exact
            # expectation held.
            cocotb.log.info(
                "CHK-AVS-%s: 0x%08x resp=OKAY rdata == expected 0x%08X "
                "(from generated avsbus_controller.h)",
                name.replace("AVS_", "").replace("_", "-"),
                addr,
                expected,
            )

        for name, addr in SIDEBAND_ERR_READS:
            # AVS_READBACK is the register the RDL documents as
            # pointer-advancing ("Reading this register causes the AVS response
            # readback fifo pointer to advance"). Read on an empty FIFO it
            # returns 0 with an error response (architecture.adoc "Response
            # Inspection"); csr_read_decerr_zero asserts both halves.
            await self.csr_read_decerr_zero(name, addr)
            cocotb.log.info(
                "CHK-AVS-READBACK-EMPTY-FIFO-READ: 0x%08x resp=SLVERR/DECERR and "
                'rdata == 0 (architecture.adoc "Response Inspection": a read of an '
                "empty FIFO returns 0 with an error response)",
                addr,
            )

        # Contrast / positive-control leg for the non-destructive property
        # above: the pointer-advancing read just issued must have raised exactly
        # READBACK_UNDERFLOW_INT ("an APB read on the AVS_READBACK reg occurred
        # when the readback fifo was empty"). Exact word, so a DUT that raised
        # nothing, or raised something else too, fails.
        await self.csr_read(
            "AVS_INTERRUPT_AFTER_READBACK",
            AVS_INTERRUPT,
            expected=AVS_READBACK_UNDERFLOW,
        )
        cocotb.log.info(
            "CHK-AVS-READBACK-POINTER-ADVANCE: AVS_READBACK read on the empty "
            "readback FIFO raised AVS_INTERRUPT == 0x%08X "
            "(READBACK_UNDERFLOW_INT only). This is the positive "
            "control that makes the two AVS_INTERRUPT == 0x%08X compares above "
            "fail-capable: the witness flag is alive at 1 on this DUT and this "
            "path, so 'debug read left it clear' is a measurement.",
            AVS_READBACK_UNDERFLOW,
            AVS_INTERRUPT_NONE_PENDING,
        )

        # Documented write-1 clear (AVS_INTERRUPT_CLEAR), and the register must
        # return to "no pending interrupts" -- which also restores the entry
        # state for any later scenario sharing this block.
        await self.csr_write(
            "AVS_INTERRUPT_CLEAR_UNDERFLOW",
            AVS_INTERRUPT_CLEAR,
            AVS_CLEAR_READBACK_UNDERFLOW,
        )
        await self.csr_read(
            "AVS_INTERRUPT_AFTER_CLEAR",
            AVS_INTERRUPT,
            expected=AVS_INTERRUPT_NONE_PENDING,
        )
        cocotb.log.info(
            "CHK-AVS-INTERRUPT-W1C: AVS_INTERRUPT_CLEAR @ 0x%08x <= 0x%08X "
            "cleared READBACK_UNDERFLOW_INT; AVS_INTERRUPT back to 0x%08X "
            "(CLEAR_READBACK_UNDERFLOW_INT)",
            AVS_INTERRUPT_CLEAR,
            AVS_CLEAR_READBACK_UNDERFLOW,
            AVS_INTERRUPT_NONE_PENDING,
        )

        # AVS_INTERRUPT_MASK write/read-back/restore. Placed after them:
        # every AVS_INTERRUPT check above depends on the interrupt state being
        # untouched, and clearing a mask bit un-masks a real source into the
        # PLIC. Nothing is driven between the write and the restore, and the AVS
        # FSM is quiescent here (the same bench state in which
        # `check_sideband_observability` measures avs_irq=0 and the FSM in
        # IDLE), so the un-masked window is dead time.
        #
        # `avsbus_controller.rdl` gives AVS_INTERRUPT_MASK nine rw fields
        # with reset 0x1FF (all masked). The probe clears alternate bits so a
        # stuck-at-1 register cannot read it back, then 0x1FF is restored and
        # re-read.
        mask_probe = AVS_INTERRUPT_MASK_RESET & 0x0AA
        await self.csr_read(
            "AVS_INTERRUPT_MASK_RESET",
            AVS_INTERRUPT_MASK,
            expected=AVS_INTERRUPT_MASK_RESET,
        )
        await self.csr_write("AVS_INTERRUPT_MASK_WR", AVS_INTERRUPT_MASK, mask_probe)
        await self.csr_read("AVS_INTERRUPT_MASK_RB", AVS_INTERRUPT_MASK, expected=mask_probe)
        await self.csr_write(
            "AVS_INTERRUPT_MASK_RESTORE",
            AVS_INTERRUPT_MASK,
            AVS_INTERRUPT_MASK_RESET,
        )
        await self.csr_read(
            "AVS_INTERRUPT_MASK_RESTORE_RB",
            AVS_INTERRUPT_MASK,
            expected=AVS_INTERRUPT_MASK_RESET,
        )
        cocotb.log.info(
            "CHK-AVS-INTERRUPT-MASK: reset 0x%03X read back, probe 0x%03X "
            "written and read back, restored to 0x%03X -- nine rw mask fields "
            "proven live, un-masked only across dead time",
            AVS_INTERRUPT_MASK_RESET,
            mask_probe,
            AVS_INTERRUPT_MASK_RESET,
        )

        polls = await self._loaded_fifo_leg()

        expected = SIDEBAND_TOTAL_ACCESSES + 5 + SIDEBAND_LOADED_ACCESSES + polls
        assert self.accesses == expected, (
            f"sideband CSR precheck issued {self.accesses} accesses, expected {expected} "
            f"({polls} of them status polls)"
        )
        # Every access above goes through csr_read / csr_write /
        # csr_read_decerr_zero and leaves ``allow_timeout`` False, so
        # SmcSysAxiDriver._timed_event raises on expiry and ``self.timeouts``
        # stays 0 on this path; the driver enforces the no-hang property and the
        # test publishes ``timeouts=None``.

    async def _readback_count(self, label: str) -> int:
        await ClockCycles(cocotb.top.clk_smc_i, POP_SETTLE_CYCLES)
        word = await self.csr_read(label, AVS_FIFOS_STATUS)
        return fifo_field(word, RB_FIFO_OCCUPIED_BM, RB_FIFO_OCCUPIED_BP)

    async def _loaded_fifo_leg(self) -> int:
        """Read AVS_DEBUG_READBACK with two replies in the FIFO; return the polls used."""
        first, second = LOADED_REPLIES
        responder = AvsReplyDriver(default=first)
        responder.replies.extend(LOADED_REPLIES)
        for i, command in enumerate(LOADED_COMMANDS):
            await self.csr_write(f"AVS_CMD_LOADED{i}", AVS_CMD, command)
        polls = 0
        count = 0
        for _ in range(POLL_LIMIT):
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
            count = await self._readback_count("AVS_FIFOS_STATUS_LOADING")
            polls += 1
            if count == len(LOADED_REPLIES):
                break
        else:
            raise AssertionError(
                f"the readback FIFO holds {count} replies after {POLL_LIMIT} polls, not the "
                f"{len(LOADED_REPLIES)} the commands queued should have produced"
            )

        counts = []
        await self.csr_read("AVS_DEBUG_READBACK_TOP", AVS_DEBUG_READBACK, expected=first)
        await self.csr_read("AVS_DEBUG_READBACK_TOP_REREAD", AVS_DEBUG_READBACK, expected=first)
        counts.append(await self._readback_count("AVS_FIFOS_STATUS_AFTER_DEBUG"))
        await self.csr_read("AVS_READBACK_FIRST", AVS_READBACK, expected=first)
        counts.append(await self._readback_count("AVS_FIFOS_STATUS_AFTER_POP"))
        await self.csr_read("AVS_DEBUG_READBACK_NEXT", AVS_DEBUG_READBACK, expected=second)
        await self.csr_read("AVS_READBACK_SECOND", AVS_READBACK, expected=second)
        counts.append(await self._readback_count("AVS_FIFOS_STATUS_EMPTIED"))
        await self.csr_read(
            "AVS_DEBUG_READBACK_EMPTIED", AVS_DEBUG_READBACK, expected=AVS_DEBUG_READBACK_EMPTY
        )
        assert counts == [2, 1, 0], (
            f"the readback FIFO counted {counts} replies after two AVS_DEBUG_READBACK reads, "
            f"after one AVS_READBACK read and after a second one; the debug reads leave both "
            f"replies in place and each AVS_READBACK read takes one, so 2, 1, 0"
        )

        for _ in range(POLL_LIMIT):
            status = await self.csr_read("AVS_NORMAL_STATUS_IDLE", AVS_NORMAL_STATUS)
            polls += 1
            if status & AVS_NORMAL_STATUS_IDLE == AVS_NORMAL_STATUS_IDLE:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        else:
            raise AssertionError(
                f"the AVS bus did not return to idle (AVS_NORMAL_STATUS=0x{status:08x})"
            )
        responder.stop()
        await self.csr_write("AVS_INTERRUPT_CLEAR_LOADED", AVS_INTERRUPT_CLEAR, CLEAR_ALL)
        await self.csr_read(
            "AVS_INTERRUPT_AFTER_LOADED", AVS_INTERRUPT, expected=AVS_INTERRUPT_NONE_PENDING
        )
        cocotb.log.info(
            "CHK-AVS-DEBUG-READBACK-NONDESTRUCTIVE: with the replies 0x%08x and 0x%08x in the "
            "readback FIFO, AVS_DEBUG_READBACK read twice gave the first one and the FIFO "
            "still counted %d; AVS_READBACK then returned that same word (count %d), "
            "AVS_DEBUG_READBACK showed the second, and after the second pop (count %d) it "
            "read the documented empty word 0x%08X",
            first,
            second,
            *counts,
            AVS_DEBUG_READBACK_EMPTY,
        )
        return polls
