# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""Capture a known debug bus through the CLA and DST, and decode the trace RAM.

Every address, field position, field width and reset value comes from the
generated register map through :mod:`seq_lib.smc_rdl_regmap` and
:mod:`seq_lib.smc_cla_regmap`. Every value this sequence predicts comes from
``hw/sys/smc/doc/dfd.adoc``. The vendored RTL is not a source for any value
this sequence programs or compares against.

The other trace leaves read the sink RAM back and log its words without
decoding them. This sequence decodes the words as the packet stream of
``dfd.adoc`` (Trace RAM Format) and compares every decoded packet with a
prediction.

``dfd.adoc`` (Lane Map) states that no lane of the debug bus carries the SMC
CPU program counter, so the traced content is a bus the document lets a
reader predict instead:

* **The bus.** ``dfd.adoc`` (Mux Programming): a debug-bus mux in mode 2
  drives its ID on its first output lane and 0 on the others, and from reset
  every mux is in mode 0 and drives 0; the level-2 mux with ID 3+m takes the
  outputs of two level-3 muxes and drives CLA input lanes 4m to 4m+3. A
  level-2 mux in mode 1 with its selects at 0 passes its input lanes, which
  the level-3 muxes, left at their reset, hold at 0.
  The four level-2 muxes are put in mode 2, so CLA input lanes 0, 4, 8 and 12
  carry 3, 4, 5 and 6. ``dfd.adoc`` (Debug Bus): the CLA's own stage,
  programmed through ``CDbgMuxSelLo`` with ``Dbmid`` 0, passes input lane n to
  output lane n for a select of 0, and selects 1 to 12 choose input lanes 4 to
  15. Output lanes 0 to 3 are given the selects 0, 1, 5 and 9, so the 64-bit
  bus the CLA evaluates and the DST traces is 0x0006_0005_0004_0003. The
  node 0 pair 0 debug-signal snapshot has to read that value before the trace
  starts.
* **The trace.** ``Trdstformat`` 3 carries only the bytes that changed, and a
  packet with the start flag carries every byte. The trace is started with
  CLA action code 4 on a bus that holds still. Before that action, with the
  DST already enabled, mux 4 is moved to mode 1 and back; that move belongs
  to no trace and has to leave no packet. Three level-2 mux mode writes
  then move one byte of the bus each: mux 3 to mode 1, mux 6 to mode 1 and
  mux 3 back to mode 2. Clearing ``Trdstenable`` stops the trace and
  completes the frame.
* **The stream.** The frame read back has to decode, in order, as: one data
  packet with the start flag, all eight byte enables and the bus above; one
  data packet per mux write, with only the byte enable of the byte that moved
  and its new value; one trace-information packet with the stop and
  packet-lost flags; and nothing else but null packets and fill up to the end
  of the frame. Every packet other than the fill has to carry the source ID
  programmed into ``Trdstinstfeatures.Trdstsrcid``, which is not the reset
  value, and the fill has to be ``TraceFrameFillByte``.

The sink data port is read once before any trace has run, with the write
pointer on the read pointer, and has to read 0: ``dfd_dst_sink.rdl`` states
that a read while the RAM holds no unread data returns 0. The trace RAM
itself is not initialised, so only that empty read is taken beforehand, and
it does not separate an empty read from a RAM word that holds 0. In the frame
decoded afterwards every data and trace-information packet is compared with
the prediction; the null packets are counted and logged, and of the fill only
the frame's last byte is compared.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles
from cocotb.utils import get_sim_time

from .smc_cla_regmap import cla_field, cla_register
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_dfd_trace_accumulator_fill_test_seq import (
    DBM_MODE_IDENTIFIER,
    checked_mask,
    dfd_register,
    dst_register,
    field_word,
    funnel_register,
    pack_fields,
    reg_field,
    set_dbm,
    sink_register,
    traced_bus,
)

# dfd.adoc (Mux Programming): "From reset every debug-bus mux is in mode 0 ...
# and drives 0". Written only to restore the muxes at the end.
_DBM_MODE_OFF = 0
# dfd.adoc (Debug Bus): "A mux takes Dbmmode while Dbmid equals its ID, and its
# lane selects while Dbmid equals its ID and its mode is 1."
_DBM_MODE_NORMAL = 1
# dfd.adoc (Debug Bus): "the level-2 muxes have IDs 3 to 6 and each drives four
# consecutive CLA input lanes".
_LEVEL2_IDS = (3, 4, 5, 6)
# dfd.adoc (Debug Bus): "The CLA's own stage, programmed through CDbgMuxSelLo
# with DbmId 0".
_CLA_MUX_ID = 0
# dfd.adoc (Debug Bus): "0 passes input lane n to output lane n ... 1 to 12
# select CLA input lanes 4 to 15". Output lanes 0 to 3 take CLA input lanes 0,
# 4, 8 and 12, the first output lane of each level-2 mux.
_CLA_SELECTS = (0, 1, 5, 9)
_LANE_BITS = 16

# dfd.adoc (Action Codes): "4, 5 | Trace start, trace stop".
_ACTION_NONE = 0
_ACTION_TRACE_START = 4
# dfd_cla.rdl: LogicalOp 3 is the NOR of events 0 and 1, and the event types 62
# and 63 never fire, so the pair's relation holds for as long as it is
# programmed.
_LOGICAL_OP_NOR = 3
_EVENT_NEVER = (62, 63)

# dfd.adoc (Trace RAM Format): Trdstformat "3, the reset value: only the bytes
# that changed".
_DST_FORMAT_CHANGED_BYTES = 3
# Level-2 mux moved away and back between the DST enable and the trace start.
_PRE_START_MUX = 4
# Source ID programmed into Trdstinstfeatures.Trdstsrcid; its low four bits
# travel in every packet and its reset value is 0.
_SOURCE_ID = 0xA
# dfd.adoc (Frames): "A frame is 64 x trDstImpl.Trdstvendorframelength bytes".
_FRAME_UNIT_BYTES = 64
_SINK_WINDOW_BYTES = 0x400
_SETTLE_CYCLES = 64
# Polls of the sink write pointer the completed frame may take to arrive.
_FRAME_POLLS = 16

_TERMS = ("SETUP", "BASELINE", "CAPTURE", "READOUT", "DECODE", "RESTORE")


def _bus_of(lanes: tuple[int, int, int, int]) -> int:
    value = 0
    for index, lane in enumerate(lanes):
        value |= lane << (_LANE_BITS * index)
    return value


@dataclass(frozen=True)
class DstPacket:
    """One packet of the DST stream, as dfd.adoc (Trace RAM Format) lays it out."""

    offset: int
    kind: str  # "data", "null", "timestamp", "info"
    source_id: int
    lost: bool
    start: bool
    stop: bool
    enables: int = 0
    payload: bytes = b""

    def text(self) -> str:
        flags = "".join(
            tag for tag, on in (("S", self.start), ("P", self.stop), ("L", self.lost)) if on
        )
        body = f" be=0x{self.enables:02x} data={self.payload.hex()}" if self.kind == "data" else ""
        return (
            f"@{self.offset}:{self.kind}[id={self.source_id:x}{' ' + flags if flags else ''}]{body}"
        )


def decode_dst_stream(stream: bytes) -> list[DstPacket]:
    """Decode a byte stream as back-to-back DST packets.

    dfd.adoc (Trace RAM Format): bit 7 of the first byte is 0 for a data packet
    and 1 for a support packet; bits [6:3] are the source ID and bit 2 is
    packet lost. A data packet has the start flag in bit 0 and the stop flag in
    bit 1, a byte of byte enables, then one byte per enable, lowest first. A
    support packet with bit 0 set is one null byte; with bit 1 set, byte 1
    follows with the start flag in bit 0, the stop flag in bit 1 and the form
    in bits [7:4]: form 0 is a timestamp with eight more bytes, form 1 is
    trace information.
    """
    packets: list[DstPacket] = []
    pos = 0
    while pos < len(stream):
        head = stream[pos]
        source_id = (head >> 3) & 0xF
        lost = bool(head & 0x4)
        if not head & 0x80:
            assert pos + 2 <= len(stream), (
                f"data packet at byte {pos} has no byte-enable byte inside the "
                f"{len(stream)}-byte frame"
            )
            enables = stream[pos + 1]
            count = bin(enables).count("1")
            end = pos + 2 + count
            assert end <= len(stream), (
                f"data packet at byte {pos} with byte enables 0x{enables:02x} runs to byte "
                f"{end}, past the {len(stream)}-byte frame; with frame mode on no packet "
                f"crosses a frame"
            )
            packets.append(
                DstPacket(
                    pos,
                    "data",
                    source_id,
                    lost,
                    bool(head & 0x1),
                    bool(head & 0x2),
                    enables,
                    bytes(stream[pos + 2 : end]),
                )
            )
            pos = end
            continue
        null = bool(head & 0x1)
        extended = bool(head & 0x2)
        assert null != extended, (
            f"support packet at byte {pos} is 0x{head:02x}: exactly one of the null bit and the "
            f"extended bit identifies it"
        )
        if null:
            packets.append(DstPacket(pos, "null", source_id, lost, False, False))
            pos += 1
            continue
        assert pos + 2 <= len(stream), (
            f"extended support packet at byte {pos} has no second byte inside the frame"
        )
        second = stream[pos + 1]
        form = second >> 4
        assert form in (0, 1), (
            f"support packet at byte {pos} has form {form}; the forms are 0, timestamp, and "
            f"1, trace information"
        )
        length = 10 if form == 0 else 2
        assert pos + length <= len(stream), (
            f"support packet of form {form} at byte {pos} runs past the frame"
        )
        packets.append(
            DstPacket(
                pos,
                "timestamp" if form == 0 else "info",
                source_id,
                lost,
                bool(second & 0x1),
                bool(second & 0x2),
                payload=bytes(stream[pos + 2 : pos + length]),
            )
        )
        pos += length
    return packets


class smc_dfd_trace_packet_decode_test_seq(SmcCsrSeq):
    """Trace a predicted debug bus and decode the frame the sink RAM holds."""

    def __init__(self, name: str = "smc_dfd_trace_packet_decode_test_seq") -> None:
        super().__init__(name)
        self.value_checks = 0
        self.frame_polls = 0
        self.frame_last = 0
        self.packets: list[DstPacket] = []
        self.states: list[int] = []
        # term -> [first stamp (ps), last stamp (ps), accesses at start, at end]
        self._terms: dict[str, list[int]] = {}

    def _term_start(self, term: str) -> None:
        now = int(get_sim_time("ps"))
        self._terms[term] = [now, now, self.accesses, self.accesses]

    def _term_end(self, term: str) -> None:
        entry = self._terms[term]
        entry[1] = int(get_sim_time("ps"))
        entry[3] = self.accesses

    @staticmethod
    def _short(reg) -> str:
        return reg.path.rsplit("/", 1)[1]

    async def _read(self, reg, label: str) -> int:
        return await self.csr_read(f"{self._short(reg)}:{label}", reg.addr, length=reg.width_bytes)

    async def _write(self, reg, word: int, label: str) -> None:
        await self.csr_write(f"{self._short(reg)}:{label}", reg.addr, word, length=reg.width_bytes)

    async def _write_check(self, reg, values: dict[str, int], label: str, base: int = 0) -> None:
        word = base | pack_fields(reg, values)
        await self._write(reg, word, label)
        readback = await self._read(reg, f"{label}_rb")
        mask = checked_mask(reg, values)
        assert readback & mask == word & mask, (
            f"{reg.path} @ 0x{reg.addr:08x} [{label}]: wrote 0x{word & mask:x} into its "
            f"software-writable bits, reads 0x{readback & mask:x}"
        )
        self.value_checks += 1

    async def _settle(self) -> None:
        await ClockCycles(cocotb.top.clk_smc_i, _SETTLE_CYCLES)

    async def _read_frame(self, frame_bytes: int, label: str) -> bytes:
        """Read ``frame_bytes`` bytes from the window start, earliest byte first."""
        rp = sink_register("Trdstramrplow")
        data = sink_register("Trdstramdata")
        await self._write(rp, field_word(rp, "Trdstramrplow", 0), f"{label}_seek")
        stream = bytearray()
        for index in range(frame_bytes // 4):
            word = await self._read(data, f"{label}_w{index}")
            # dfd.adoc: successive reads return successive 4-byte words of the
            # stream, "the earliest byte in bits [7:0]".
            stream += word.to_bytes(4, "little")
        return bytes(stream)

    async def body(self) -> None:
        self._term_start("SETUP")
        await self.wait_fuse_sense_done()
        await self._write_check(dfd_register("dfx_ctrl/DEBUG_CTRL"), {"force_clk_en": 1}, "force")
        await self._write_check(
            funnel_register("Trfunnelcontrol"),
            {"Trfunnelactive": 1, "Trfunnelenable": 1},
            "funnel",
        )
        for mux_id in _LEVEL2_IDS:
            await set_dbm(self, {"Dbmmode": DBM_MODE_IDENTIFIER, "Dbmid": mux_id}, f"ident{mux_id}")
        cla_mux = cla_register("CDbgMuxSelLo")
        # The mode first, then the selects: a mux takes its selects only while
        # its mode is already 1.
        await self._write_check(
            cla_mux, {"Dbmmode": _DBM_MODE_NORMAL, "Dbmid": _CLA_MUX_ID}, "mode"
        )
        selects = {f"Muxselseg{lane}": select for lane, select in enumerate(_CLA_SELECTS)}
        await self._write_check(
            cla_mux, {"Dbmmode": _DBM_MODE_NORMAL, "Dbmid": _CLA_MUX_ID, **selects}, "selects"
        )

        features = dst_register("Trdstinstfeatures")
        srcid = reg_field(features, "Trdstsrcid")
        assert (features.reset_word & srcid.mask) >> srcid.offset != _SOURCE_ID
        await self._write_check(
            features, {"Trdstsrcid": _SOURCE_ID}, "srcid", base=features.reset_word & ~srcid.mask
        )
        trace_cfg = dst_register("CDbgDebugTraceCfg")
        fill_field = reg_field(trace_cfg, "TraceFrameFillByte")
        cfg_word = await self._read(trace_cfg, "cfg")
        fill_byte = (cfg_word & fill_field.mask) >> fill_field.offset
        frame_mode = reg_field(trace_cfg, "FrameModeEnable")
        assert cfg_word & frame_mode.mask, (
            f"CDbgDebugTraceCfg reads 0x{cfg_word:x} with FrameModeEnable 0; its reset value "
            f"is 1, and the stream is aligned to frames only with frame mode on"
        )
        impl = dst_register("Trdstimpl")
        length_field = reg_field(impl, "Trdstvendorframelength")
        frame_bytes = _FRAME_UNIT_BYTES * (
            ((await self._read(impl, "impl")) & length_field.mask) >> length_field.offset
        )
        sink_impl = sink_register("Trdstramimpl")
        sink_length = reg_field(sink_impl, "Trdstramvendorframelength")
        sink_frame_bytes = _FRAME_UNIT_BYTES * (
            ((await self._read(sink_impl, "impl")) & sink_length.mask) >> sink_length.offset
        )
        assert frame_bytes == sink_frame_bytes and frame_bytes > 0, (
            f"the DST frame is {frame_bytes} bytes and the sink frame {sink_frame_bytes}; "
            f"the two frame-length fields have to hold the same value"
        )
        self.value_checks += 2

        sink_control = sink_register("Trdstramcontrol")
        await self._write(sink_control, sink_control.reset_word, "off")
        for name, value in (
            ("Trdstramstartlow", 0),
            ("Trdstramstarthigh", 0),
            ("Trdstramlimitlow", _SINK_WINDOW_BYTES),
            ("Trdstramlimithigh", 0),
            ("Trdstramwplow", 0),
            ("Trdstramrplow", 0),
        ):
            reg = sink_register(name)
            await self._write(reg, field_word(reg, name, value), "window")
        await self._write_check(
            sink_control, {"Trdstramactive": 1, "Trdstramenable": 1, "Trdstrammode": 0}, "arm"
        )
        self._term_end("SETUP")

        # The data port before any trace has run: one read of the empty buffer.
        self._term_start("BASELINE")
        baseline = await self._read_frame(4, "baseline")
        assert not any(baseline), (
            f"the sink data port reads {baseline.hex()} at the window start with the write "
            f"pointer on the read pointer and no trace started; a read while the RAM holds no "
            f"unread data returns 0"
        )
        self.value_checks += 1
        rp = sink_register("Trdstramrplow")
        wp = sink_register("Trdstramwplow")
        await self._write(rp, field_word(rp, "Trdstramrplow", 0), "baseline_rp")
        await self._write(wp, field_word(wp, "Trdstramwplow", 0), "baseline_wp")
        self._term_end("BASELINE")
        cocotb.log.info(
            "CHK-DST-DECODE-BASELINE: the sink data port reads 0x%s at the window start with "
            "the write pointer on the read pointer, the sink armed and no trace started",
            baseline.hex(),
        )

        # The CLA pair, with no action yet, and the bus it sees.
        self._term_start("CAPTURE")
        ctrl = cla_register("CDbgClaCtrlStatus")
        chain = cla_field(ctrl, "ClaChainLoopDelay")
        eap = cla_register("CDbgNode0Eap0")
        relation = {
            "LogicalOp": _LOGICAL_OP_NOR,
            "EventType0": _EVENT_NEVER[0],
            "EventType1": _EVENT_NEVER[1],
            "DestNode": 0,
        }
        await self._write(eap, pack_fields(eap, {**relation, "Action0": _ACTION_NONE}), "idle")
        await self._write(
            ctrl,
            pack_fields(
                ctrl,
                {
                    "EnableCla": 1,
                    "EnableEap": 1,
                    "DisableGlobalClockHalt": 1,
                    "DisableLocalClockHalt": 1,
                    "ClaChainLoopDelay": (ctrl.reset_word & chain.mask) >> chain.offset,
                },
            ),
            "arm",
        )
        await self._settle()
        status = cla_register("CDbgEapStatus")
        fired = await self._read(status, "fired")
        assert fired & cla_field(status, "Node0Eap0").mask, (
            f"CDbgEapStatus reads 0x{fired:x} with node 0 pair 0 programmed as the NOR of two "
            f"events that never fire; the pair is not active, so its actions cannot be driven"
        )
        self.value_checks += 1

        lanes = [3, 4, 5, 6]
        start_bus = _bus_of(tuple(lanes))
        snapshot = await traced_bus(self, "start")
        assert snapshot == start_bus, (
            f"CHK-DST-DECODE-BUS FAIL: the node 0 pair 0 debug-signal snapshot reads "
            f"0x{snapshot:016x}; with the level-2 muxes 3 to 6 in mode 2 and the CLA mux "
            f"selects {_CLA_SELECTS} the bus is 0x{start_bus:016x}"
        )
        self.value_checks += 1
        cocotb.log.info(
            "CHK-DST-DECODE-BUS: snapshot 0x%016x == 0x%016x, the IDs of level-2 muxes %s in "
            "mode %d on CLA output lanes 0..3 through CDbgMuxSelLo selects %s",
            snapshot,
            start_bus,
            _LEVEL2_IDS,
            DBM_MODE_IDENTIFIER,
            _CLA_SELECTS,
        )

        dst_control = dst_register("Trdstcontrol")
        dst_on = {"Trdstactive": 1, "Trdstenable": 1, "Trdstformat": _DST_FORMAT_CHANGED_BYTES}
        await self._write_check(dst_control, dst_on, "dst")
        await self._settle()
        # The DST is enabled and no trace-start action has been driven: a bus
        # move here, away and back, belongs to no trace. A DST that traced on
        # its enable alone would put two more data packets in the frame.
        for mode in (_DBM_MODE_NORMAL, DBM_MODE_IDENTIFIER):
            await set_dbm(self, {"Dbmmode": mode, "Dbmid": _PRE_START_MUX}, f"pre{mode}")
            await self._settle()
        await self._write(
            eap, pack_fields(eap, {**relation, "Action0": _ACTION_TRACE_START}), "start"
        )
        await self._settle()
        await self._write(eap, pack_fields(eap, {**relation, "Action0": _ACTION_NONE}), "hold")
        await self._settle()

        # One byte of the bus per write: (level-2 mux ID, mode).
        self.states = [start_bus]
        moves = ((3, _DBM_MODE_NORMAL), (6, _DBM_MODE_NORMAL), (3, DBM_MODE_IDENTIFIER))
        for mux_id, mode in moves:
            await set_dbm(self, {"Dbmmode": mode, "Dbmid": mux_id}, f"move{mux_id}_{mode}")
            lanes[mux_id - _LEVEL2_IDS[0]] = mux_id if mode == DBM_MODE_IDENTIFIER else 0
            self.states.append(_bus_of(tuple(lanes)))
            await self._settle()

        # Stop the trace, which completes the frame.
        await self._write_check(dst_control, {**dst_on, "Trdstenable": 0}, "stop")
        wp_field = reg_field(wp, "Trdstramwplow")
        for poll in range(1, _FRAME_POLLS + 1):
            await self._settle()
            self.frame_last = await self._read(wp, f"frame{poll}")
            self.frame_polls = poll
            if self.frame_last & wp_field.mask:
                break
        else:
            raise AssertionError(
                f"Trdstramwplow stayed 0 through {_FRAME_POLLS} polls after Trdstenable was "
                f"cleared; a completed frame advances the write pointer by a whole frame"
            )
        written = self.frame_last & wp_field.mask
        assert written == frame_bytes, (
            f"CHK-DST-DECODE-FRAME FAIL: Trdstramwplow reads 0x{written:x} after the trace "
            f"was stopped; the start packet, three one-byte packets and the stop fit one "
            f"frame, and the write pointer advances by a whole frame of 0x{frame_bytes:x} bytes"
        )
        self.value_checks += 1
        self._term_end("CAPTURE")

        self._term_start("READOUT")
        stream = await self._read_frame(frame_bytes, "frame")
        self._term_end("READOUT")

        self._term_start("DECODE")
        self.packets = decode_dst_stream(stream)
        text = " ".join(packet.text() for packet in self.packets if packet.kind != "null")
        nulls = [packet for packet in self.packets if packet.kind == "null"]
        cocotb.log.info(
            "DST frame %s decodes as %s plus %d null bytes", stream.hex(), text, len(nulls)
        )
        consumed = sum(
            {"null": 1, "info": 2, "timestamp": 10}.get(p.kind, 2 + len(p.payload))
            for p in self.packets
        )
        assert consumed == frame_bytes
        cocotb.log.info(
            "CHK-DST-DECODE-FRAME: wp 0x%x == one frame of %d bytes after %d poll(s) (bound "
            "%d); the frame decodes end to end as %d packets with no byte left over",
            written,
            frame_bytes,
            self.frame_polls,
            _FRAME_POLLS,
            len(self.packets),
        )

        data_packets = [p for p in self.packets if p.kind == "data"]
        assert len(data_packets) == len(self.states), (
            f"CHK-DST-DECODE-START FAIL: the frame holds {len(data_packets)} data packets "
            f"({text}); one start packet and one packet per mux write after the trace-start "
            f"action is {len(self.states)}, and the mux {_PRE_START_MUX} move before that "
            f"action leaves none"
        )
        first = data_packets[0]
        assert (
            first.start
            and not first.stop
            and not first.lost
            and first.enables == 0xFF
            and int.from_bytes(first.payload, "little") == start_bus
        ), (
            f"CHK-DST-DECODE-START FAIL: the first data packet is {first.text()}; the first "
            f"packet of a trace has the start flag and every byte, here 0x{start_bus:016x}"
        )
        before_first = [p for p in self.packets if p.offset < first.offset]
        assert all(p.kind == "null" for p in before_first), (
            f"CHK-DST-DECODE-START FAIL: {[p.text() for p in before_first]} precede the start "
            f"packet"
        )
        self.value_checks += 3
        cocotb.log.info(
            "CHK-DST-DECODE-START: first data packet %s: start flag, byte enables 0xff, "
            "payload 0x%016x == the bus the snapshot read",
            first.text(),
            int.from_bytes(first.payload, "little"),
        )

        bus = start_bus
        rebuilt = [bus]
        for index, packet in enumerate(data_packets[1:], start=1):
            want = self.states[index]
            changed = bus ^ want
            want_enables = sum(1 << b for b in range(8) if (changed >> (8 * b)) & 0xFF)
            want_payload = bytes(
                (want >> (8 * b)) & 0xFF for b in range(8) if want_enables & (1 << b)
            )
            assert (
                not packet.start
                and not packet.stop
                and not packet.lost
                and packet.enables == want_enables
                and packet.payload == want_payload
            ), (
                f"CHK-DST-DECODE-DELTA FAIL: data packet {index} is {packet.text()}; the bus "
                f"moved from 0x{bus:016x} to 0x{want:016x}, so format "
                f"{_DST_FORMAT_CHANGED_BYTES} carries byte enables 0x{want_enables:02x} and "
                f"{want_payload.hex()}"
            )
            position = 0
            for b in range(8):
                if packet.enables & (1 << b):
                    bus = (bus & ~(0xFF << (8 * b))) | (packet.payload[position] << (8 * b))
                    position += 1
            rebuilt.append(bus)
            self.value_checks += 1
        assert rebuilt == self.states
        cocotb.log.info(
            "CHK-DST-DECODE-DELTA: %d data packets after the start packet, each with only the "
            "byte enable of the byte that moved: %s; bus rebuilt from the packets %s == the "
            "bus after each mux write",
            len(data_packets) - 1,
            " ".join(p.text() for p in data_packets[1:]),
            ",".join(f"0x{value:016x}" for value in rebuilt),
        )

        others = [p for p in self.packets if p.kind in ("info", "timestamp")]
        assert len(others) == 1 and others[0].kind == "info", (
            f"CHK-DST-DECODE-STOP FAIL: the frame holds the support packets "
            f"{[p.text() for p in others]}; Trdstsyncmode is 0, so no timestamp packet is "
            f"sent, and clearing Trdstenable sends one trace-information packet"
        )
        stop = others[0]
        assert (
            stop.stop and not stop.start and stop.lost and stop.offset > data_packets[-1].offset
        ), (
            f"CHK-DST-DECODE-STOP FAIL: the trace-information packet is {stop.text()}; "
            f"clearing Trdstenable sends the stop flag in a trace-information packet with "
            f"packet lost set, after the last data packet"
        )
        self.value_checks += 2
        cocotb.log.info(
            "CHK-DST-DECODE-STOP: one trace-information packet %s after the last data packet "
            "at byte %d: stop flag and packet lost set, no start flag; no timestamp packet",
            stop.text(),
            data_packets[-1].offset,
        )

        carried = data_packets + others
        wrong = [p.text() for p in carried if p.source_id != _SOURCE_ID]
        assert not wrong, (
            f"CHK-DST-DECODE-SRCID FAIL: {wrong} do not carry source ID 0x{_SOURCE_ID:x}, the "
            f"low four bits of Trdstinstfeatures.Trdstsrcid"
        )
        tail = stream[stop.offset + 2 :]
        null_heads = sorted({stream[p.offset] for p in nulls})
        assert tail and tail[-1] == fill_byte, (
            f"CHK-DST-DECODE-SRCID FAIL: the frame ends in 0x{tail[-1:].hex()}; the bytes "
            f"after a frame's last packet hold TraceFrameFillByte 0x{fill_byte:02x}"
        )
        self.value_checks += 2
        cocotb.log.info(
            "CHK-DST-DECODE-SRCID: %d data and trace-information packets all carry source ID "
            "0x%x (reset 0); %d null bytes with first-byte values %s, the frame's last byte "
            "0x%02x == TraceFrameFillByte",
            len(carried),
            _SOURCE_ID,
            len(nulls),
            ",".join(f"0x{value:02x}" for value in null_heads),
            fill_byte,
        )
        self._term_end("DECODE")

        self._term_start("RESTORE")
        mux = dfd_register("dfx_ctrl/DEBUG_BUS_MUX")
        for mux_id in _LEVEL2_IDS:
            await set_dbm(self, {"Dbmmode": _DBM_MODE_OFF, "Dbmid": mux_id}, f"off{mux_id}")
        await self._write(
            cla_mux, pack_fields(cla_mux, {"Dbmmode": _DBM_MODE_OFF, "Dbmid": _CLA_MUX_ID}), "off"
        )
        for reg in (
            cla_mux,
            sink_register("Trdstramstartlow"),
            sink_register("Trdstramlimitlow"),
            sink_register("Trdstramwplow"),
            sink_register("Trdstramrplow"),
            dst_control,
            features,
            eap,
            ctrl,
            funnel_register("Trfunnelcontrol"),
            sink_control,
            mux,
            dfd_register("dfx_ctrl/DEBUG_CTRL"),
        ):
            await self._write(reg, reg.reset_word, "restore")
        self._term_end("RESTORE")
        self._fence()

    def _fence(self) -> None:
        missing = [t for t in _TERMS if t not in self._terms]
        assert not missing, f"fence terms never reached: {missing}"
        starts = [self._terms[t][0] for t in _TERMS]
        assert all(b >= a for a, b in zip(starts, starts[1:])), (
            f"fence terms out of order: {dict(zip(_TERMS, starts))}"
        )
        for term in _TERMS:
            if term == "DECODE":
                continue
            first, last, at_start, at_end = self._terms[term]
            assert at_end > at_start and last > first, (
                f"fence term {term} issued {at_end - at_start} accesses from {first} to {last} ps"
            )
        cocotb.log.info(
            "CHK-TIMEOUT-PATHS: 1 bounded wait, 0 expired: frame completion bound=%d "
            "Trdstramwplow polls last=0x%08x after %d; expiry raises AssertionError",
            _FRAME_POLLS,
            self.frame_last,
            self.frame_polls,
        )
        cocotb.log.info(
            "CHK-NONVAC: ordered fence %s; %d value compares; %s",
            "<".join(_TERMS),
            self.value_checks,
            " ".join(
                f"{t}=[{self._terms[t][0]}..{self._terms[t][1]}ps "
                f"{self._terms[t][3] - self._terms[t][2]} accesses]"
                for t in _TERMS
            ),
        )
