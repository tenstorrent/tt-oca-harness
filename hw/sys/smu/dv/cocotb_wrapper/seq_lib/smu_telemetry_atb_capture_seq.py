# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Sequence for smu_telemetry_atb_capture_test. No force.

The ATB telemetry source interface at the SMU boundary, driven on the wrapper
pins and read back through each telemetry receiver's own registers over
JTAG2AXI. A receiver stores every accepted ATB beat as ``{atid, atdata}``; one
read of ``TELEMETRY_DATA`` returns the oldest beat with ``VALID`` set and
removes it, and a read of an empty FIFO returns 0 and removes nothing
(``telemetry_receiver.rdl``, TELEMETRY_DATA).

S1  Reset state. Receiver 0 reads ``STATUS.BUFFER_EMPTY`` set and
    ``TELEMETRY_DATA`` 0.

S2  The telemetry clock gate. ``SMC_BASE_CONFIG.CLOCK_GATE_CONTROL``'s
    ``TELEMETRY_CG_EN`` is read, cleared and read back before any beat, so a
    captured beat cannot be credited to an accidentally gated receiver.

S3  Capture. Five beats, each with an ATID and data byte no other beat
    shares, are driven on lane 0 and read back through ``TELEMETRY_DATA`` as
    the exact words, in order; the FIFO then reads empty.

S4  The ATB flush handshake. ``CTRL.TELEMETRY_TX_FLUSH`` requests the
    upstream flush over the ATB AF interface and clears itself when the flush
    completes (``regs/telemetry_receiver.rdl``; ``doc/programmer/src/smc-programming.adoc``,
    "Flush Operations"); ``afvalid_o`` is the flush request and ``afready_i``
    its acknowledgment (``doc/interface.adoc``). With ``telemetry_afready_i``
    held low the request must stay asserted at the pin and in the field, and
    raising it retires both. Lowering it again at the wrapper pin leaves the
    retired request retired.

S5  Every receiver. Each receiver takes, on its own lane, a beat with every
    ATID and data bit high, one with every bit low and one of its own, and
    returns exactly those words; every receiver then reads empty, so no beat
    reached another lane's FIFO.

S6  The flush handshake of S4 on receivers 1 and 2.

S7  Backpressure, on every receiver. ``FULL_OFFER`` beats are offered with
    no reads. The receiver holds ``BUFFER_DEPTH`` beats and the wrapper's ATB
    crossing FIFO ``ATB_CROSSING_DEPTH`` more, so ``STATUS.BUFFER_FULL`` sets,
    exactly ``HELD_CAPACITY`` beats are accepted, and ``telemetry_atready_o``
    stays low with the last beat held on the pins. Draining returns every
    offered beat in order, the held one included. ``CTRL.TELEMETRY_RX_FLUSH``
    then discards queued beats: the FIFO reads empty, and beats sent after it
    read back alone.

``TelemetryBeatSource`` holds each beat on the pins until ``atready`` takes
it, sampling ``atready`` on the falling edge of ``clk_telemetry_i``
(``clk_ref_i`` on this bench), so a beat is counted once however long it waits.
"""

from __future__ import annotations

import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, RisingEdge
from ocah_jtag_vip import OcahJtagState

from seq_lib.smu_addr_map import smc_addr, smc_indexed_addr
from seq_lib.smu_boundary_regs import smc_base_config_u32, telemetry_receiver_u32
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    J2A_STATUS_SUCCESS,
    SMC_DBG_AXSIZE_4B,
    axi64_pack32,
    axi64_unpack32,
    jtag2axi_single_read,
    jtag2axi_single_write,
    make_smu_jtag_tap,
    require_jtag_tdo_resolved,
)

CLOCK_GATE_CONTROL = smc_addr("SMC_TOP_SMC_BASE_CONFIG_CLOCK_GATE_CONTROL_BASE_ADDR")
TELEMETRY_CG_EN_BM = smc_base_config_u32("SMC_BASE_CONFIG__CLOCK_GATE_CONTROL__TELEMETRY_CG_EN_bm")

STATUS_EMPTY_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__STATUS__BUFFER_EMPTY_bm")
STATUS_FULL_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__STATUS__BUFFER_FULL_bm")
TX_FLUSH_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__CTRL__TELEMETRY_TX_FLUSH_bm")
RX_FLUSH_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__CTRL__TELEMETRY_RX_FLUSH_bm")
THRESHOLD_BP = telemetry_receiver_u32("TELEMETRY_RECEIVER__CTRL__BUFFER_THRESHOLD_bp")
INTR_THRESHOLD_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__INTR_STATUS__BUFFER_THRESHOLD_bm")
DATA_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_DATA__DATA_bm")
DATA_BP = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_DATA__DATA_bp")
ATID_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_DATA__ATID_bm")
ATID_BP = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_DATA__ATID_bp")
VALID_BM = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_DATA__VALID_bm")
ATB_DATA_BITS = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_DATA__DATA_bw")
ATB_ID_BITS = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_DATA__ATID_bw")

# smc_config_pkg::TelemetryReceiverBufferDepth and the AtFifoDepth of the
# wrapper's ATB crossing FIFO.
BUFFER_DEPTH = 32
ATB_CROSSING_DEPTH = 8
HELD_CAPACITY = BUFFER_DEPTH + ATB_CROSSING_DEPTH
FULL_OFFER = HELD_CAPACITY + 1

NUM_RECEIVERS = 3
STATUS_POLL_BOUND = 200
ATREADY_LOW_BOUND = 64
# clk_telemetry_i cycles the source is watched with the FIFOs full and no reads issued.
STALL_HOLD_CYCLES = 64
AF_SETTLE_CYCLES = 16

Beat = tuple[int, int]


def tel_addr(register: str, receiver: int = 0) -> int:
    return smc_indexed_addr(
        f"SMC_TOP_SMC_TELEMETRY_RECEIVER_WRAP_TELEMETRY_RECEIVER_{register}_BASE_ADDR", receiver
    )


# ATB message format, transcribed from the telemetry receiver specification:
# hw/ip/telemetry_receiver/doc/index.adoc "Message Format" (eight little-endian
# beats form a 64-bit packet; a message ends at the packet with ``last_packet``
# set; ``last_packet`` is bit 63 of each packet; ``probe_id`` is bits [60:56]
# of the first packet; a block is 9 bits, one valid bit and one data byte,
# seven per packet; a counter is four consecutive blocks, most-significant
# byte first, valid only when all four blocks are valid), doc/interface.adoc
# (ATB_DATA_WIDTH 8, PACKET_WIDTH 64, ``atid_i`` 7 bits) and the generated
# regs/gen/c/telemetry_receiver.h (PROBE_ID width; COUNTER_VLDS bit i is
# counter i).
ATB_BEAT_BITS = 8
ATB_PACKET_BITS = 64
ATB_BEATS_PER_PACKET = ATB_PACKET_BITS // ATB_BEAT_BITS
ATB_LAST_PACKET_BIT = 63
ATB_PROBE_ID_MSB = 60
ATB_PROBE_ID_LSB = 56
ATB_PROBE_ID_BITS = telemetry_receiver_u32("TELEMETRY_RECEIVER__TELEMETRY_PROBE_ID__PROBE_ID_bw")
ATB_PROBE_ID_MASK = (1 << ATB_PROBE_ID_BITS) - 1
ATB_BLOCK_BITS = ATB_BEAT_BITS + 1
ATB_BLOCKS_PER_PACKET = 7
ATB_BLOCKS_PER_COUNTER = 4
assert ATB_PROBE_ID_MSB - ATB_PROBE_ID_LSB + 1 == ATB_PROBE_ID_BITS
assert ATB_BLOCKS_PER_PACKET * ATB_BLOCK_BITS + 1 == ATB_PACKET_BITS

# Seven 9-bit blocks fill bits 62:0 below ``last_packet``, so block boundaries
# sit at multiples of 9 and ``probe_id`` lies inside the top block, bits 62:54.
# The specification does not say which of the seven positions is block 0,
# whether a block's valid bit is its top or its bottom bit, or which block
# begins counter 0. The frame below is DV-owned and independent of all three:
# the header block is left invalid under either orientation, and every other
# block is all ones, the only 9-bit pattern that reads valid with the same data
# byte whichever bit is the valid bit. Any four consecutive valid blocks then
# reassemble COUNTER_VALUE in either byte order, and the six valid blocks hold
# exactly one counter's worth, so byte order and block placement are not
# discriminated here.
ATB_HEADER_BLOCK_LSB = ATB_LAST_PACKET_BIT - ATB_BLOCK_BITS
ATB_BLOCK_FILL = (1 << ATB_BLOCK_BITS) - 1
COUNTER_FILL_BYTE = ATB_BLOCK_FILL & ((1 << ATB_BEAT_BITS) - 1)
COUNTERS_SENT = (ATB_BLOCKS_PER_PACKET - 1) // ATB_BLOCKS_PER_COUNTER
COUNTER_VALUE = int.from_bytes(bytes([COUNTER_FILL_BYTE]) * ATB_BLOCKS_PER_COUNTER, "big")
EXPECTED_COUNTER_VLDS = (1 << COUNTERS_SENT) - 1
assert ATB_HEADER_BLOCK_LSB <= ATB_PROBE_ID_LSB and ATB_PROBE_ID_MSB < ATB_LAST_PACKET_BIT
assert COUNTERS_SENT == 1

PROBE_ID = 0x0B
assert PROBE_ID <= ATB_PROBE_ID_MASK
ATB_ID = 0x2A
ATB_ID_ALL = 0x7F
ATB_BEAT_MASK = (1 << ATB_BEAT_BITS) - 1
NUM_RECEIVERS = 3
RECEIVER_PROBE_IDS = (0x15, 0x0A, 0x13)
# The probe id is the low bits of the top beat of the first packet. A frame assembled one or
# more beats late can have there one of the frame's lower beats (0xFF, or 0x3F beside the header
# block: all ones under the probe id mask) or a zero beat, the data S7 offers while it stalls
# the lane; which of the two depends on the beat offset. A probe id equal to either could read
# back right from a shifted frame, so no receiver's id may be one of them, and the ids differ so
# a lane swap shows.
SHIFTED_FRAME_PROBE_IDS = (0, COUNTER_FILL_BYTE & ATB_PROBE_ID_MASK)
assert not set(SHIFTED_FRAME_PROBE_IDS) & {PROBE_ID, *RECEIVER_PROBE_IDS}, (
    "a probe id equal to a zero beat or a fill beat reads back right from a shifted frame"
)
assert len(set(RECEIVER_PROBE_IDS)) == NUM_RECEIVERS, (
    "one probe id per receiver, all different, so a lane swap shows"
)
BACKPRESSURE_BEATS = 512
ATB_READY_BOUND = 64
STATUS_POLL_BOUND = 200
AF_SETTLE_CYCLES = 16


class smu_telemetry_atb_capture_seq:
    """ATB beats driven at the SMU boundary and read back from each receiver."""

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.cfg = test.cfg
        self.log = test.logger
        self.sb = test.env.scoreboard

    def _bit(self, name: str, lane: int = 0) -> int:
        pin = getattr(self.dut, name, None)
        if pin is None:
            raise AssertionError(f"{name} unobservable on this TB top")
        val = pin.value
        if not val.is_resolvable:
            raise AssertionError(f"X/Z on {name}: {val}")
        return (int(val) >> lane) & 1

    async def _rd32(self, addr: int, what: str) -> int:
        status, rdata = await jtag2axi_single_read(
            self.jtag, addr, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        require_jtag_tdo_resolved(f"{what} RD @0x{addr:08x}")
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"{what} read @0x{addr:08x} status={status}")
        return axi64_unpack32(addr, rdata)

    async def _wr32(self, addr: int, data: int, what: str) -> None:
        wstrb, beat = axi64_pack32(addr, data)
        status, _ = await jtag2axi_single_write(
            self.jtag, addr, beat, wstrb=wstrb, size=SMC_DBG_AXSIZE_4B, require_complete=True
        )
        require_jtag_tdo_resolved(f"{what} WR @0x{addr:08x}")
        if status != J2A_STATUS_SUCCESS:
            raise AssertionError(f"{what} write @0x{addr:08x} status={status}")

    async def _poll(self, receiver: int, register: str, mask: int, want: bool) -> int:
        """Poll a receiver register until ``mask`` reads ``want``; raise on expiry."""
        addr = tel_addr(register, receiver)
        value = 0
        for _ in range(STATUS_POLL_BOUND):
            value = await self._rd32(addr, f"TELEMETRY{receiver} {register}")
            if bool(value & mask) == want:
                return value
        raise AssertionError(
            f"receiver {receiver} {register} mask 0x{mask:08x} never read {int(want)} over "
            f"{STATUS_POLL_BOUND} polls (last 0x{value:08x})"
        )

    async def _drain(self, receiver: int, count: int) -> list[int]:
        """Read ``count`` beats from ``receiver``, re-reading a 0 while a beat is crossing."""
        addr = tel_addr("TELEMETRY_DATA", receiver)
        words: list[int] = []
        for _ in range(count + STATUS_POLL_BOUND):
            if len(words) == count:
                break
            word = await self._rd32(addr, f"TELEMETRY{receiver} TELEMETRY_DATA")
            if word:
                words.append(word)
        return words

    async def _empty(self, receiver: int) -> tuple[int, int]:
        """(STATUS.BUFFER_EMPTY, TELEMETRY_DATA) of ``receiver``."""
        status = await self._rd32(tel_addr("STATUS", receiver), f"TELEMETRY{receiver} STATUS")
        data = await self._rd32(
            tel_addr("TELEMETRY_DATA", receiver), f"TELEMETRY{receiver} TELEMETRY_DATA"
        )
        return status & STATUS_EMPTY_BM, data

    async def run(self) -> None:
        dut = self.dut
        await self.cfg.reset_done.wait()
        self.jtag = make_smu_jtag_tap(dut, self.cfg.jtag_period_ns)
        await self.jtag.reset_tap()
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        for _ in range(8):
            await self.jtag.step_tms(0)
        idcode = await self.jtag.read_idcode()
        if idcode != DTP_DEFAULT_IDCODE:
            raise AssertionError(f"IDCODE want 0x{DTP_DEFAULT_IDCODE:x} got 0x{idcode:08x}")
        if self._bit("tb_smc_jtag2axi_security_disable"):
            raise AssertionError("SMC JTAG2AXI still gated; no CSR leg can run")

        await self._reset_state()
        await self._ungate()
        await self._capture()
        await self._flush_handshake()
        await self._every_receiver()
        for receiver in range(1, NUM_RECEIVERS):
            await self._flush_handshake(receiver)
        await self._backpressure()

    # ------------------------------------------------------------------
    # S1 / S2
    # ------------------------------------------------------------------
    async def _reset_state(self) -> None:
        self.sb.expect_eq(
            "receiver 0 reads STATUS.BUFFER_EMPTY set and TELEMETRY_DATA 0 out of reset",
            await self._empty(0),
            (STATUS_EMPTY_BM, 0),
            evidence="CHK-SMU-TEL-RESET",
        )

    async def _ungate(self) -> None:
        cg_mask = TELEMETRY_CG_EN_BM
        before = await self._rd32(CLOCK_GATE_CONTROL, "CLOCK_GATE_CONTROL")
        await self._wr32(CLOCK_GATE_CONTROL, before & ~cg_mask, "CLOCK_GATE_CONTROL")
        after = await self._rd32(CLOCK_GATE_CONTROL, "CLOCK_GATE_CONTROL")
        self.sb.expect_eq(
            "the telemetry clock gate is open before any beat is driven",
            after & cg_mask,
            0,
            evidence="CHK-SMU-TEL-CAPTURE",
        )

    # ------------------------------------------------------------------
    # S3
    # ------------------------------------------------------------------
    async def _capture(self) -> None:
        await TelemetryBeatSource(self.dut, CAPTURE_BEATS).task
        words = await self._drain(0, len(CAPTURE_BEATS))
        self.sb.expect_eq(
            "TELEMETRY_DATA returns each captured beat as {VALID, ATID, DATA}, in order",
            [f"0x{w:08x}" for w in words],
            [f"0x{telemetry_word(b):08x}" for b in CAPTURE_BEATS],
            evidence="CHK-SMU-TEL-CAPTURE",
        )
        self.sb.expect_eq(
            "the drained FIFO reads STATUS.BUFFER_EMPTY set and TELEMETRY_DATA 0",
            await self._empty(0),
            (STATUS_EMPTY_BM, 0),
            evidence="CHK-SMU-TEL-CAPTURE",
        )

    # ------------------------------------------------------------------
    # S4
    # ------------------------------------------------------------------
    async def _flush_handshake(self, receiver: int = 0) -> None:
        dut = self.dut
        ctrl = tel_addr("CTRL", receiver)
        set_lane(dut, "tb_telemetry_afready", receiver, 1, 0)
        await ClockCycles(dut.clk_ref_i, AF_SETTLE_CYCLES)
        self.sb.expect_eq(
            "no ATB flush is requested before software asks for one",
            self._bit("tb_telemetry_afvalid", receiver),
            0,
            evidence="CHK-SMU-TEL-FLUSH",
        )
        await self._wr32(ctrl, TX_FLUSH_BM, "TELEMETRY CTRL")
        await ClockCycles(dut.clk_ref_i, AF_SETTLE_CYCLES)
        self.sb.expect_eq(
            "CTRL.TELEMETRY_TX_FLUSH raises telemetry_afvalid_o",
            self._bit("tb_telemetry_afvalid", receiver),
            1,
            evidence="CHK-SMU-TEL-FLUSH",
        )
        held = await self._rd32(ctrl, "TELEMETRY CTRL")
        self.sb.expect_eq(
            "the flush request stays asserted while telemetry_afready_i is low",
            held & TX_FLUSH_BM,
            TX_FLUSH_BM,
            evidence="CHK-SMU-TEL-FLUSH",
        )
        self.sb.expect_eq(
            "telemetry_afvalid_o is still high when telemetry_afready_i rises",
            self._bit("tb_telemetry_afvalid", receiver),
            1,
            evidence="CHK-SMU-TEL-FLUSH",
        )
        set_lane(dut, "tb_telemetry_afready", receiver, 1, 1)
        await ClockCycles(dut.clk_ref_i, AF_SETTLE_CYCLES)
        self.sb.expect_eq(
            "telemetry_afready_i retires the request at the pin",
            self._bit("tb_telemetry_afvalid", receiver),
            0,
            evidence="CHK-SMU-TEL-FLUSH",
        )
        cleared = await self._rd32(ctrl, "TELEMETRY CTRL")
        self.sb.expect_eq(
            "the acknowledged flush clears CTRL.TELEMETRY_TX_FLUSH",
            cleared & TX_FLUSH_BM,
            0,
            evidence="CHK-SMU-TEL-FLUSH",
        )
        set_lane(dut, "tb_telemetry_afready", receiver, 1, 0)
        await ClockCycles(dut.clk_ref_i, AF_SETTLE_CYCLES)
        wrapper_afready = dut.u_dut.telemetry_afready_i.value
        if not wrapper_afready.is_resolvable:
            raise AssertionError(f"X/Z on u_dut.telemetry_afready_i: {wrapper_afready}")
        self.sb.expect_eq(
            "with telemetry_afready_i low again at the wrapper the request stays retired "
            "(afready, afvalid)",
            ((int(wrapper_afready) >> receiver) & 1, self._bit("tb_telemetry_afvalid", receiver)),
            (0, 0),
            evidence="CHK-SMU-TEL-FLUSH",
        )

    # ------------------------------------------------------------------
    # S5 / S7
    # ------------------------------------------------------------------
    async def _every_receiver(self) -> None:
        observed, want = {}, {}
        for receiver, beats in enumerate(RECEIVER_BEATS):
            await TelemetryBeatSource(self.dut, beats, lane=receiver).task
            words = await self._drain(receiver, len(beats))
            empties = []
            for rx in range(NUM_RECEIVERS):
                empties.append(await self._empty(rx))
            observed[receiver] = ([f"0x{w:08x}" for w in words], empties)
            want[receiver] = (
                [f"0x{telemetry_word(b):08x}" for b in beats],
                [(STATUS_EMPTY_BM, 0)] * NUM_RECEIVERS,
            )
        self.log.info("CHK-SMU-TEL-EVERY-RECEIVER (words read, every receiver empty) %s", observed)
        self.sb.expect_eq(
            "CHK-SMU-TEL-EVERY-RECEIVER", observed, want, evidence="CHK-SMU-TEL-EVERY-RECEIVER"
        )

    async def _backpressure(self) -> None:
        observed, want = {}, {}
        for receiver in range(NUM_RECEIVERS):
            observed[receiver] = await self._backpressure_lane(receiver)
            want[receiver] = (
                STATUS_FULL_BM,
                HELD_CAPACITY,
                0,
                HELD_CAPACITY,
                [f"0x{telemetry_word(b):08x}" for b in FULL_BEATS[receiver]],
                (STATUS_EMPTY_BM, 0),
                (STATUS_EMPTY_BM, 0),
                [f"0x{telemetry_word(b):08x}" for b in RESENT_BEATS[receiver]],
            )
        self.log.info(
            "CHK-SMU-TEL-BACKPRESSURE (BUFFER_FULL, accepted at stall, atready after hold, "
            "accepted after hold, drained words, empty after drain, empty after RX flush, "
            "words sent after the flush) %s",
            observed,
        )
        self.sb.expect_eq(
            "CHK-SMU-TEL-BACKPRESSURE", observed, want, evidence="CHK-SMU-TEL-BACKPRESSURE"
        )

    async def _backpressure_lane(self, receiver: int) -> tuple:
        dut = self.dut
        full_beats = FULL_BEATS[receiver]
        source = TelemetryBeatSource(dut, full_beats, lane=receiver)
        full = await self._poll(receiver, "STATUS", STATUS_FULL_BM, True)
        for _ in range(ATREADY_LOW_BOUND):
            if not atready(dut, receiver):
                break
            await RisingEdge(dut.clk_ref_i)
        await FallingEdge(dut.clk_ref_i)
        at_stall = source.sent
        await ClockCycles(dut.clk_ref_i, STALL_HOLD_CYCLES)
        await FallingEdge(dut.clk_ref_i)
        held_ready = atready(dut, receiver)
        after_hold = source.sent
        drained = await self._drain(receiver, len(full_beats))
        await source.task
        empty_after_drain = await self._empty(receiver)

        flushed = FLUSHED_BEATS[receiver]
        await TelemetryBeatSource(dut, flushed, lane=receiver).task
        ctrl = tel_addr("CTRL", receiver)
        await self._wr32(ctrl, (len(flushed) - 1) << THRESHOLD_BP, f"TELEMETRY{receiver} CTRL")
        await self._poll(receiver, "INTR_STATUS", INTR_THRESHOLD_BM, True)
        await self._wr32(ctrl, RX_FLUSH_BM, f"TELEMETRY{receiver} CTRL")
        await ClockCycles(dut.clk_smu_i, AF_SETTLE_CYCLES)
        empty_after_flush = await self._empty(receiver)
        resent = RESENT_BEATS[receiver]
        await TelemetryBeatSource(dut, resent, lane=receiver).task
        resent_words = await self._drain(receiver, len(resent))
        return (
            full & STATUS_FULL_BM,
            at_stall,
            held_ready,
            after_hold,
            [f"0x{w:08x}" for w in drained],
            empty_after_drain,
            empty_after_flush,
            [f"0x{w:08x}" for w in resent_words],
        )
