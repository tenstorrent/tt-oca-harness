# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""ENTDAA on I3C0 with no target, then with two, then a private write to each.

This leaf puts two pin-level targets on the I3C0 bus
(`smc_i3c_target_model.py`) and runs the dynamic address assignment the MIPI
I3C Basic specification defines for a bus with several targets.

I3C0 is brought up as the active controller the way
`smc_i3c_private_write_test_seq.py` does. DAT entries 0 and 1 are preloaded
with two different dynamic addresses, one with each value of the parity bit,
and one Address Assignment command (`CMD_ATTR` 2, CCC 0x07, `DEV_INDEX` 0,
`dev_count` 2) is queued on the PIO `COMMAND_PORT`.

Before that, the same command runs on the bus with no target on it, so nothing
acknowledges the broadcast header `7'h7E` with RnW = 0 that opens the procedure.
The DAT has no reset value, so entries 0 and 1 are already programmed, with the
same two addresses, before this first command is queued.
A private write is queued behind it while `PIO_CONTROL.RS` is 0, so both commands
wait in the queue when the controller starts.

What must hold, and where it comes from:

* The unanswered ENTDAA ends by itself: `CHANGELOG.md` states that a NACK on the
  `7E/W` header gives an `ADDRESS_HEADER` error response. The response must carry
  that status and the command's TID. Its data length is printed, not compared: no
  document in the repository gives it for this error. The HDR Exit Pattern (four
  SDA falls with SCL held low) must be on the bus once, after the unanswered
  header and before its STOP. The patterns and STOPs seen when the response was read
  are printed, not compared.
* The write queued behind it then runs with no write to `HC_CONTROL`: its own
  header is the next one on the bus and its response is an address NACK with its
  own TID. The two headers are the only ones, each followed by one STOP, and no
  CCC byte is sent.
* The two targets share the upper 44 bits of their Provisional ID, so both
  drive the bus through most of the first round and the arbitration is decided
  by the open-drain bus: the lower ID wins the first round and takes the
  address of DAT entry 0, the other target takes the address of DAT entry 1 in
  the second round. A third round finds no target and ends the procedure.
* The response descriptor reports success with the command's TID and, as the
  MIPI I3C HCI specification defines for an Address Assignment command, a data
  length of zero: no requested device is left without an address.
* `hw/ip/i3ccore_wrap/doc/index.adoc` states the DCT layout: `PID_HI` holds
  PID[47:16] (the first four PID bytes) and `PID_LO` holds PID[15:0] (the last
  two), as MIPI I3C HCI Table 131 lays them out, and `DYNAMIC_ADDRESS` holds
  the address in bits 7:1 and its odd parity in bit 0. DCT entries 0 and 1 must
  hold the two targets' PID, BCR, DCR and address in the order they won.
* Each target must then answer at its own address only: an Immediate Data
  Transfer to DAT entry 0 is acknowledged by the first target and delivers its
  byte there, one to DAT entry 1 reaches the second target, and one to a third
  address nobody was given comes back as an address NACK.

`smc_i3c_private_write_test_seq.py` grades the SDA pad gate on a transfer that
ends at the address header. The acknowledged writes here go on to a data
phase. The same document states that the wrapper drives SDA in both directions
while push-pull mode is selected (`sda_oe_o` is `sel_od_pp_o` OR the inverse
of `sda_o`), so the leaf requires, between the end of the assignment and the
last write response, samples with push-pull selected on which the output
enable is asserted with the SDA level high, and that gate equation on every
sample of the whole leaf.

Only DAT and DCT entries 0 to 2 are used; what the entries beyond the sixteen
that are backed do is not part of this leaf.
"""

from __future__ import annotations

import re

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge

from .smc_addr_map import _REPO, smc_indexed_addr
from .smc_csr_seq_utils import SmcCsrSeq
from .smc_i3c_private_write_test_seq import (
    _PIO_CONTROL,
    CMD_DEV_INDEX_SHIFT,
    CMD_TID_SHIFT,
    CMD_TOC,
    CMD_WROC,
    DAT_DYNAMIC_ADDRESS_SHIFT,
    ERR_NACK,
    PIO_RUN,
    PIO_STATUS_ENABLE,
    POLL_CYCLES,
    POLL_LIMIT,
    QUEUE_THRESHOLDS,
    RESP_ERR_SHIFT,
    RESP_READY,
    RESP_TID_SHIFT,
    STBY_ACTIVE_CONTROLLER,
    STBY_ENABLE_INIT_MASK,
    TIMING,
    _ec,
    _hc_control,
    _immediate_write,
    _pio,
)
from .smc_i3c_target_model import (
    BROADCAST_ADDR,
    CCC_ENTDAA,
    I3cTarget,
    SmcI3cTargetModel,
    odd_parity,
)
from .smc_i3c_to_fabric_test_seq import I3C_HC_CONTROL_ENABLED, I3C_HC_CONTROL_RESET

#: HCI Address Assignment command descriptor, DWORD0: CMD_ATTR[2:0] = 2,
#: TID[6:3], CMD[14:7] (the CCC), DEV_INDEX[20:16], DEV_COUNT[29:26], WROC[30],
#: TOC[31]. The DV OCCP controller driver carries the same layout.
CMD_ATTR_ADDR_ASSIGN = 0x2
CMD_CCC_SHIFT = 7
CMD_DEV_COUNT_SHIFT = 26
#: HCI response descriptor: DATA_LENGTH[15:0]; ERR_STATUS 0 is success.
RESP_LENGTH_MASK = 0xFFFF
ERR_SUCCESS = 0x0
#: HCI ERR_STATUS of a broadcast header no target acknowledged.
ERR_ADDRESS_HEADER = 0x4

#: The two targets. The Provisional IDs differ only in their low four bits.
TARGET_LOW = dict(name="low", pid=0x0246_8ACE_1357, bcr=0x01, dcr=0x5A)
TARGET_HIGH = dict(name="high", pid=0x0246_8ACE_1359, bcr=0x20, dcr=0xC3)
#: Dynamic addresses preloaded in DAT entries 0 and 1 (parity bit 0 and 1), and
#: an address in DAT entry 2 that the assignment never hands out.
DYNAMIC_ADDRS = (0x32, 0x4B)
UNASSIGNED_ADDR = 0x55
UNASSIGNED_ENTRY = 2
assert [odd_parity(a) for a in DYNAMIC_ADDRS] == [0, 1]
WRITE_BYTES = (0xA5, 0x3C)
UNASSIGNED_BYTE = 0x77
TID_ENTDAA = 0x9
#: The ENTDAA no target answers and the private write queued behind it.
TID_ENTDAA_NO_TARGET = 0x6
TID_WRITE_BEHIND = 0xB
#: Core clocks the bus is watched after the last STOP.
SETTLE_CYCLES = 2000
#: PIO_CONTROL with the queues enabled and RS clear: commands wait in the queue.
PIO_HELD = _PIO_CONTROL["ENABLE"]

_DCT_RDL = (
    _REPO
    / "vendor"
    / "chipsalliance"
    / "i3c-core"
    / "upstream"
    / "src"
    / "rdl"
    / "DCT_structure.rdl"
)
_FIELD_RE = re.compile(r"\}\s*(\w+)\s*\[(\d+):(\d+)\]\s*;")
DCT_FIELDS = {
    name: (int(msb), int(lsb))
    for name, msb, lsb in _FIELD_RE.findall(_DCT_RDL.read_text(encoding="utf-8"))
}
assert set(DCT_FIELDS) == {"DYNAMIC_ADDRESS", "BCR", "DCR", "PID_LO", "PID_HI"}, DCT_FIELDS
DCT_ENTRY_BYTES = 16
DAT_ENTRY_BYTES = 8


def dat_addr(inst: int, entry: int, word: int) -> int:
    return (
        smc_indexed_addr("SMC_TOP_OCA_I3C_WRAP_I3C_CSR_DAT_BASE_ADDR", inst)
        + DAT_ENTRY_BYTES * entry
        + 4 * word
    )


def dct_addr(inst: int, entry: int, word: int) -> int:
    return (
        smc_indexed_addr("SMC_TOP_OCA_I3C_WRAP_I3C_CSR_DCT_BASE_ADDR", inst)
        + DCT_ENTRY_BYTES * entry
        + 4 * word
    )


def entdaa_command(dev_index: int, dev_count: int, tid: int) -> tuple[int, int]:
    """HCI Address Assignment command for ENTDAA over ``dev_count`` DAT entries."""
    dword0 = (
        CMD_ATTR_ADDR_ASSIGN
        | (tid << CMD_TID_SHIFT)
        | (CCC_ENTDAA << CMD_CCC_SHIFT)
        | (dev_index << CMD_DEV_INDEX_SHIFT)
        | (dev_count << CMD_DEV_COUNT_SHIFT)
        | CMD_WROC
        | CMD_TOC
    )
    return dword0, 0


def expected_dct(target: I3cTarget, addr: int) -> dict[str, int]:
    """The DCT fields the wrapper document states for ``target`` given ``addr``."""
    return {
        "PID_LO": target.pid & 0xFFFF,
        "PID_HI": target.pid >> 16,
        "BCR": target.bcr,
        "DCR": target.dcr,
        "DYNAMIC_ADDRESS": (addr << 1) | odd_parity(addr),
    }


class SmcI3cHostSeq(SmcCsrSeq):
    """Bring an I3C instance up as the active controller and run PIO commands."""

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self._saved: dict[int, tuple[int, int]] = {}

    async def bring_up(self, inst: int, timing=TIMING) -> None:
        label = f"I3C{inst}"
        await self.csr_read(f"{label}_HC", _hc_control(inst), expected=I3C_HC_CONTROL_RESET)
        stby_reg = _ec("STDBYCTRLMODE_STBY_CR_CONTROL", inst)
        stby = await self.csr_read(f"{label}_STBY", stby_reg)
        pio_ctrl = await self.csr_read(f"{label}_PIO_CTRL_IDLE", _pio("PIO_CONTROL", inst))
        self._saved[inst] = (stby, pio_ctrl)
        await self.csr_write(f"{label}_BUS_EN", _hc_control(inst), I3C_HC_CONTROL_ENABLED)
        stby_acm = (stby & ~STBY_ENABLE_INIT_MASK) | STBY_ACTIVE_CONTROLLER
        await self.csr_write(f"{label}_STBY_ACM", stby_reg, stby_acm)
        stby_rb = await self.csr_read(f"{label}_STBY_ACM_RB", stby_reg)
        assert stby_rb & STBY_ENABLE_INIT_MASK == STBY_ACTIVE_CONTROLLER, (
            f"{label}: STBY_CR_CONTROL reads 0x{stby_rb:08x} after STBY_CR_ENABLE_INIT was "
            f"written ACM_INIT (0x{stby_acm:08x})"
        )
        for name, value in timing:
            await self.csr_write(f"{label}_{name}", _ec(f"SOCMGMTIF_{name}", inst), value)
        await self.csr_write(f"{label}_QTC", _pio("QUEUE_THLD_CTRL", inst), QUEUE_THRESHOLDS)
        await self.csr_write(
            f"{label}_PIO_SE", _pio("PIO_INTR_STATUS_ENABLE", inst), PIO_STATUS_ENABLE
        )
        await self.csr_write(f"{label}_PIO_RUN", _pio("PIO_CONTROL", inst), PIO_RUN)

    async def restore(self, inst: int, entries: int) -> None:
        label = f"I3C{inst}"
        stby, pio_ctrl = self._saved.pop(inst)
        for entry in range(entries):
            await self.csr_write(f"{label}_DAT{entry}_LO_CLR", dat_addr(inst, entry, 0), 0)
            await self.csr_read(
                f"{label}_DAT{entry}_LO_CLR_RB", dat_addr(inst, entry, 0), expected=0
            )
        await self.csr_write(f"{label}_PIO_RESTORE", _pio("PIO_CONTROL", inst), pio_ctrl)
        await self.csr_write(f"{label}_BUS_OFF", _hc_control(inst), I3C_HC_CONTROL_RESET)
        await self.csr_write(
            f"{label}_STBY_RESTORE", _ec("STDBYCTRLMODE_STBY_CR_CONTROL", inst), stby
        )

    async def set_dynamic_address(self, inst: int, entry: int, addr: int) -> None:
        label = f"I3C{inst}_DAT{entry}"
        word = addr << DAT_DYNAMIC_ADDRESS_SHIFT
        await self.csr_write(f"{label}_LO", dat_addr(inst, entry, 0), word)
        await self.csr_write(f"{label}_HI", dat_addr(inst, entry, 1), 0)
        await self.csr_read(f"{label}_LO_RB", dat_addr(inst, entry, 0), expected=word)

    async def queue(self, inst: int, tag: str, command: tuple[int, int]) -> None:
        await self.csr_write(f"I3C{inst}_{tag}_CMD0", _pio("COMMAND_PORT", inst), command[0])
        await self.csr_write(f"I3C{inst}_{tag}_CMD1", _pio("COMMAND_PORT", inst), command[1])

    async def response(self, inst: int, tag: str) -> int:
        label = f"I3C{inst}_{tag}"
        status = 0
        for _ in range(POLL_LIMIT):
            status = await self.csr_read(f"{label}_PIO_INTR", _pio("PIO_INTR_STATUS", inst))
            if status & RESP_READY:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        assert status & RESP_READY, (
            f"{label}: PIO_INTR_STATUS=0x{status:08x}; no response to the queued command"
        )
        return await self.csr_read(f"{label}_RESP", _pio("RESPONSE_PORT", inst))

    async def command(self, inst: int, tag: str, command: tuple[int, int]) -> int:
        await self.queue(inst, tag, command)
        return await self.response(inst, tag)

    async def read_dct(self, inst: int, entry: int) -> dict[str, int]:
        value = 0
        for word in range(DCT_ENTRY_BYTES // 4):
            data = await self.csr_read(f"I3C{inst}_DCT{entry}_W{word}", dct_addr(inst, entry, word))
            value |= data << (32 * word)
        return {
            name: (value >> lsb) & ((1 << (msb - lsb + 1)) - 1)
            for name, (msb, lsb) in DCT_FIELDS.items()
        }


def response_fields(resp: int) -> tuple[int, int, int]:
    """(ERR_STATUS, TID, DATA_LENGTH) of a response descriptor."""
    return (
        (resp >> RESP_ERR_SHIFT) & 0xF,
        (resp >> RESP_TID_SHIFT) & 0xF,
        resp & RESP_LENGTH_MASK,
    )


class I3c0PadGate:
    """Sample the I3C0 SDA pad gate of the wrapper on every peripheral clock."""

    def __init__(self) -> None:
        self.samples = 0
        self.pp_cycles = 0
        self.pp_high_drive_cycles = 0
        self.od_high_drive_cycles = 0
        self.gate_mismatches = 0
        #: `pp_high_drive_cycles` when `mark()` was last called.
        self.marked_pp_high_drive_cycles = 0
        self._stop = False
        self._task = None

    def start(self) -> None:
        self._stop = False
        self._task = cocotb.start_soon(self._run())

    def mark(self) -> None:
        """Start the window `pp_high_drive_since_mark` counts over."""
        self.marked_pp_high_drive_cycles = self.pp_high_drive_cycles

    @property
    def pp_high_drive_since_mark(self) -> int:
        return self.pp_high_drive_cycles - self.marked_pp_high_drive_cycles

    async def stop(self) -> None:
        self._stop = True
        await self._task

    @staticmethod
    def _bit(handle) -> int:
        value = handle.value
        assert value.is_resolvable, f"{handle._name} is not resolvable: {value}"
        return int(value)

    async def _run(self) -> None:
        dut = cocotb.top
        while not self._stop:
            await RisingEdge(dut.clk_periph_i)
            pp = self._bit(dut.tb_i3c0_sda_pp_sel)
            oe = self._bit(dut.tb_i3c0_sda_oe)
            out = self._bit(dut.tb_i3c0_sda_out)
            self.samples += 1
            self.pp_cycles += pp
            self.pp_high_drive_cycles += pp & oe & out
            self.od_high_drive_cycles += (1 - pp) & oe & out
            self.gate_mismatches += int(oe != (pp | (1 - out)))


class smc_i3c_entdaa_multi_target_test_seq(SmcI3cHostSeq):
    """Assign two targets their addresses with ENTDAA and write to each."""

    INST = 0

    def __init__(self, name: str = "smc_i3c_entdaa_multi_target_test_seq") -> None:
        super().__init__(name)
        self.low = I3cTarget(**TARGET_LOW)
        self.high = I3cTarget(**TARGET_HIGH)
        self.model = SmcI3cTargetModel([self.low, self.high])
        self.gate = I3c0PadGate()
        self.entdaa_resp = 0
        self.no_target_resps: tuple[int, int] = (0, 0)
        self.no_target_trace = ""
        self.exits_stops_at_response = (0, 0)
        self.write_resps: list[int] = []
        self.unassigned_resp = 0
        self.dct: list[dict[str, int]] = []

    async def header_nack(self) -> None:
        """ENTDAA on a bus without a target, with a private write queued behind it."""
        inst = self.INST
        bus = SmcI3cTargetModel([])
        # Bench precondition: the DAT has no reset value, and the ENTDAA below names entries 0
        # and 1, so both hold the addresses assign() uses before the command is queued.
        for entry, addr in enumerate(DYNAMIC_ADDRS):
            await self.set_dynamic_address(inst, entry, addr)
        await self.set_dynamic_address(inst, UNASSIGNED_ENTRY, UNASSIGNED_ADDR)
        await self.csr_write(f"I3C{inst}_PIO_HOLD", _pio("PIO_CONTROL", inst), PIO_HELD)
        bus.start()
        await self.queue(
            inst,
            "ENTDAA_NO_TARGET",
            entdaa_command(0, len(DYNAMIC_ADDRS), TID_ENTDAA_NO_TARGET),
        )
        await self.queue(
            inst,
            "WR_BEHIND",
            _immediate_write(UNASSIGNED_ENTRY, TID_WRITE_BEHIND, UNASSIGNED_BYTE),
        )
        assert bus.starts == 0, (
            f"I3C{inst}: {bus.starts} START conditions with PIO_CONTROL.RS 0; both commands have "
            f"to be in the queue before the first one runs"
        )
        await self.csr_write(f"I3C{inst}_PIO_RELEASE", _pio("PIO_CONTROL", inst), PIO_RUN)
        entdaa = await self.response(inst, "ENTDAA_NO_TARGET")
        exits_stops_at_response = (len(bus.hdr_exits), bus.stops)
        err, resp_tid, _length = response_fields(entdaa)
        assert (err, resp_tid) == (ERR_ADDRESS_HEADER, TID_ENTDAA_NO_TARGET), (
            f"I3C{inst}: the ENTDAA no target acknowledged came back as 0x{entdaa:08x}: error "
            f"status 0x{err:x}, TID {resp_tid}; it reports ADDRESS_HEADER "
            f"(0x{ERR_ADDRESS_HEADER:x}) with TID {TID_ENTDAA_NO_TARGET}. Bus: {bus.trace()}"
        )
        behind = await self.response(inst, "WR_BEHIND")
        err, resp_tid, _length = response_fields(behind)
        assert (err, resp_tid) == (ERR_NACK, TID_WRITE_BEHIND), (
            f"I3C{inst}: the write queued behind the unanswered ENTDAA came back as "
            f"0x{behind:08x}: error status 0x{err:x}, TID {resp_tid}; no target holds "
            f"0x{UNASSIGNED_ADDR:02x}, so it reports NACK (0x{ERR_NACK:x}) with TID "
            f"{TID_WRITE_BEHIND}. Bus: {bus.trace()}"
        )
        for _ in range(POLL_LIMIT):
            if bus.stops >= 2:
                break
            await ClockCycles(cocotb.top.clk_smc_i, POLL_CYCLES)
        # Longer than the bus-available time, so a further START would be seen.
        await ClockCycles(cocotb.top.clk_smc_i, SETTLE_CYCLES)
        await bus.stop()
        headers = [(h.addr, h.rnw) for h in bus.headers]
        assert headers == [(BROADCAST_ADDR, 0), (UNASSIGNED_ADDR, 0)], (
            f"I3C{inst}: headers on the bus without a target: {bus.trace()}; the ENTDAA sends "
            f"7e/W and ends, then the write sends {UNASSIGNED_ADDR:02x}/W"
        )
        assert (bus.starts, bus.stops, bus.cccs) == (2, 2, []), (
            f"I3C{inst}: {bus.starts} STARTs, {bus.stops} STOPs and broadcast bytes "
            f"{[hex(c) for c in bus.cccs]} on the bus without a target; each of the two "
            f"commands is one START, one unanswered header and one STOP"
        )
        assert bus.hdr_exits == [(1, 0)], (
            f"I3C{inst}: HDR Exit Patterns on the bus without a target, as (headers, STOPs) "
            f"before each: {bus.hdr_exits}; one follows the unanswered 7e/W and precedes its STOP, "
            f"and the write sends none"
        )
        self.no_target_resps = (entdaa, behind)
        self.exits_stops_at_response = exits_stops_at_response
        self.no_target_trace = bus.trace()

    async def assign(self) -> None:
        """Preload the DAT, run ENTDAA and check the response, the DCT and the targets."""
        inst = self.INST
        for entry, addr in enumerate(DYNAMIC_ADDRS):
            await self.set_dynamic_address(inst, entry, addr)
        await self.set_dynamic_address(inst, UNASSIGNED_ENTRY, UNASSIGNED_ADDR)
        self.entdaa_resp = await self.command(
            inst, "ENTDAA", entdaa_command(0, len(DYNAMIC_ADDRS), TID_ENTDAA)
        )
        fields = response_fields(self.entdaa_resp)
        assert fields == (ERR_SUCCESS, TID_ENTDAA, 0), (
            f"I3C{inst}: ENTDAA response 0x{self.entdaa_resp:08x} carries error status "
            f"0x{fields[0]:x}, TID {fields[1]} and data length {fields[2]}; with "
            f"{len(DYNAMIC_ADDRS)} targets and dev_count {len(DYNAMIC_ADDRS)} the command "
            f"succeeds with TID {TID_ENTDAA} and no device left (data length 0). Bus: "
            f"{self.model.trace()}"
        )
        assigned = [self.low.dynamic_addr, self.high.dynamic_addr]
        assert assigned == list(DYNAMIC_ADDRS), (
            f"the targets hold dynamic addresses {assigned} after ENTDAA; the lower Provisional "
            f"ID wins the first round and takes DAT entry 0, so they hold "
            f"{[hex(a) for a in DYNAMIC_ADDRS]}. Rounds: {self.model.daa_rounds}; bus: "
            f"{self.model.trace()}"
        )
        assert self.model.daa_rounds == [
            (self.low.name, DYNAMIC_ADDRS[0], True),
            (self.high.name, DYNAMIC_ADDRS[1], True),
        ], f"assignment rounds {self.model.daa_rounds}; bus: {self.model.trace()}"
        assert self.model.cccs == [CCC_ENTDAA], (
            f"broadcast CCCs on the bus: {[hex(c) for c in self.model.cccs]}; one ENTDAA "
            f"(0x{CCC_ENTDAA:02x}) was queued"
        )
        daa_reads = [h for h in self.model.headers if (h.addr, h.rnw) == (BROADCAST_ADDR, 1)]
        assert [h.acked_by for h in daa_reads] == [("low", "high"), ("high",), ()], (
            f"the 7'h7E read headers were answered by {[h.acked_by for h in daa_reads]}; both "
            f"targets answer the first round, the remaining one the second and none the third. "
            f"Bus: {self.model.trace()}"
        )
        assert self.model.controller_low_in_id == 0, (
            f"the controller pulled SDA low on {self.model.controller_low_in_id} of the ID bits "
            f"the targets send during assignment"
        )
        self.dct = [await self.read_dct(inst, entry) for entry in range(len(DYNAMIC_ADDRS))]
        for entry, (target, addr) in enumerate(zip((self.low, self.high), DYNAMIC_ADDRS)):
            want = expected_dct(target, addr)
            assert self.dct[entry] == want, (
                f"I3C{inst} DCT entry {entry} reads "
                f"{ {k: hex(v) for k, v in self.dct[entry].items()} }; target '{target.name}' "
                f"sent PID 0x{target.pid:012x}, BCR 0x{target.bcr:02x}, DCR 0x{target.dcr:02x} "
                f"and was given 0x{addr:02x}, so it holds { {k: hex(v) for k, v in want.items()} }"
            )
            decoded_pid = (self.dct[entry]["PID_HI"] << 16) | self.dct[entry]["PID_LO"]
            assert decoded_pid == target.pid, (
                f"I3C{inst} DCT entry {entry} decodes as PID 0x{decoded_pid:012x} "
                f"(PID_HI << 16 | PID_LO); target '{target.name}' sent PID 0x{target.pid:012x}"
            )

    async def write_each(self) -> None:
        """A private write to each assigned address and to one nobody holds."""
        inst = self.INST
        for entry, (target, byte) in enumerate(zip((self.low, self.high), WRITE_BYTES)):
            tid = entry + 1
            resp = await self.command(inst, f"WR{entry}", _immediate_write(entry, tid, byte))
            self.write_resps.append(resp)
            err, resp_tid, _length = response_fields(resp)
            assert (err, resp_tid) == (ERR_SUCCESS, tid), (
                f"I3C{inst}: the write to DAT entry {entry} (0x{DYNAMIC_ADDRS[entry]:02x}) came "
                f"back as 0x{resp:08x}: error status 0x{err:x}, TID {resp_tid}; target "
                f"'{target.name}' holds that address, so it succeeds with TID {tid}. Bus: "
                f"{self.model.trace()}"
            )
        self.unassigned_resp = await self.command(
            inst, "WR_NONE", _immediate_write(UNASSIGNED_ENTRY, 3, UNASSIGNED_BYTE)
        )
        err, resp_tid, _length = response_fields(self.unassigned_resp)
        assert (err, resp_tid) == (ERR_NACK, 3), (
            f"I3C{inst}: the write to 0x{UNASSIGNED_ADDR:02x}, which no target was given, came "
            f"back as 0x{self.unassigned_resp:08x}: error status 0x{err:x}, TID {resp_tid}; it "
            f"reports NACK (0x{ERR_NACK:x}) with TID 3"
        )
        got = [self.low.writes, self.high.writes]
        assert got == [[[WRITE_BYTES[0]]], [[WRITE_BYTES[1]]]], (
            f"the targets received {got}; each receives the one byte written to its own "
            f"address and nothing else. Bus: {self.model.trace()}"
        )
        errors = self.low.parity_errors + self.high.parity_errors
        assert errors == 0, f"{errors} written bytes arrived with a wrong T bit"

    def check_gate(self) -> None:
        gate = self.gate
        assert gate.gate_mismatches == 0, (
            f"I3C0's SDA output enable differed from (push-pull select OR NOT sda_o) on "
            f"{gate.gate_mismatches} of {gate.samples} peripheral clocks"
        )
        assert gate.pp_high_drive_since_mark > 0, (
            f"during the two acknowledged private writes the SDA output enable was never "
            f"asserted with the SDA level high while push-pull was selected (it was on "
            f"{gate.marked_pp_high_drive_cycles} samples before the writes; push-pull selected "
            f"on {gate.pp_cycles} of {gate.samples} samples of the whole leaf)"
        )
        assert gate.od_high_drive_cycles == 0, (
            f"I3C0 drove SDA high on {gate.od_high_drive_cycles} peripheral clocks with "
            f"push-pull not selected"
        )

    async def body(self) -> None:
        inst = self.INST
        await self.bring_up(inst)
        self.gate.start()
        await self.header_nack()
        cocotb.log.info(
            "CHK-I3C-ENTDAA-HEADER-NACK: ENTDAA on I3C0 with no target on the bus answered 0x%08x "
            "(ADDRESS_HEADER, TID %d; data length %d printed, not compared), and the private "
            "write already queued behind it then ran without a write to HC_CONTROL and answered "
            "0x%08x (NACK, TID %d); bus: %s, one STOP after each header, one HDR Exit Pattern "
            "between the first header and its STOP, no CCC byte; HDR Exit Patterns and "
            "STOPs seen when the ENTDAA response was read: %d and %d (printed, not compared)",
            self.no_target_resps[0],
            TID_ENTDAA_NO_TARGET,
            response_fields(self.no_target_resps[0])[2],
            self.no_target_resps[1],
            TID_WRITE_BEHIND,
            self.no_target_trace,
            *self.exits_stops_at_response,
        )
        self.model.start()
        await self.assign()
        cocotb.log.info(
            "CHK-I3C-ENTDAA-UNIQUE-ADDR: ENTDAA with dev_count %d on I3C0 answered 0x%08x "
            "(success, TID %d, no device left); target 'low' (PID 0x%012x) won the first round "
            "and holds 0x%02x, target 'high' (PID 0x%012x) holds 0x%02x, and DCT entries 0 and 1 "
            "hold their PID, BCR, DCR and address with its odd parity (DYNAMIC_ADDRESS 0x%02x, "
            "0x%02x); the third round was not answered",
            len(DYNAMIC_ADDRS),
            self.entdaa_resp,
            TID_ENTDAA,
            self.low.pid,
            self.low.dynamic_addr,
            self.high.pid,
            self.high.dynamic_addr,
            self.dct[0]["DYNAMIC_ADDRESS"],
            self.dct[1]["DYNAMIC_ADDRESS"],
        )
        self.gate.mark()
        await self.write_each()
        cocotb.log.info(
            "CHK-I3C-ENTDAA-OWN-ADDR: after the assignment a one-byte private write to DAT "
            "entry 0 (0x%02x) was acknowledged and delivered 0x%02x to target 'low' only, one "
            "to DAT entry 1 (0x%02x) delivered 0x%02x to target 'high' only (responses 0x%08x, "
            "0x%08x), and one to 0x%02x, which no target holds, came back as NACK (0x%08x)",
            DYNAMIC_ADDRS[0],
            self.low.writes[0][0],
            DYNAMIC_ADDRS[1],
            self.high.writes[0][0],
            self.write_resps[0],
            self.write_resps[1],
            UNASSIGNED_ADDR,
            self.unassigned_resp,
        )
        await self.gate.stop()
        await self.model.stop()
        self.check_gate()
        cocotb.log.info(
            "CHK-I3C-SDA-PP-DRIVE: during the private writes the SDA output enable was asserted "
            "with the SDA level high and push-pull selected on %d peripheral clocks (%d before "
            "the writes); over the %d clocks of the whole leaf push-pull was selected on %d, "
            "SDA was never driven high without it, and the output enable equalled "
            "push-pull-select OR NOT sda_o on every sample",
            self.gate.pp_high_drive_since_mark,
            self.gate.marked_pp_high_drive_cycles,
            self.gate.samples,
            self.gate.pp_cycles,
        )
        cocotb.log.info("I3C0 bus as the targets saw it: %s", self.model.trace())
        await self.restore(inst, UNASSIGNED_ENTRY + 1)
