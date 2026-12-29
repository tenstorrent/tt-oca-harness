# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG2AXI bridge model: the JTAG-visible state of the three tdr2axi bridges.

Each bridge is a DTMCS TDR and a DMI TDR in front of a RISC-V Debug Module
whose System Bus Access drives the bridge port
(`hw/ip/jtag/jtag_ptap/doc/architecture.adoc`, "PTAP JTAG2AXI Support"). The
model rebuilds every bridge from the decoded DR scans on the primary TAP, or
from the DMI TDR ports in the build without the TAP, and from the transactions
the passive monitors observe on its port:

  DMI update   Without a sticky error, an update loads the scanned address and
               data; op 1 reads and op 2 writes that Debug Module register.
               Op 3 clears the sticky error; while the error is set the bridge
               ignores every other update.
  DMI capture  {address, data, status}: the last loaded address, the last
               loaded data or the read response, and the sticky status. A busy
               response from the Debug Module sets the status to BUSY and, for
               a read, the data to 0xB051B051.
  operation    A read or write is in progress from its Update-DR until the
               Debug Module's response returns. A DMI capture during a read
               sets the status to BUSY and returns the operation's own address
               and data; an update during either sets the status to BUSY, or
               to 0 for op 3, and loads nothing.
  DTMCS        Capture: version 1, abits 7, idle 7, and the DMI sticky status
               in dmistat. An update with dmireset gives the DMI an op-3 update
               carrying its own address and data.
  dmcontrol    While dmactive is 0 the Debug Module holds sbcs at its reset
               value (sbaccess 2, sbversion and sbasize 0) and sbaddress and
               sbdata at 0, and no System Bus Access starts.
  hartinfo     Bits 31:24 and 19:17 read 0. The other fields are
               implementation-specific and carry no contract.
  sbcs         A write sets sbreadonaddr, sbaccess, sbautoincrement and
               sbreadondata and clears sbbusyerror and sberror where it writes
               1. sbversion, sbasize and the sbaccess* bits publish the
               bridge's geometry. A write while a bus access is outstanding is
               a busy response that sets sbbusyerror and writes nothing.
  sbaddress    An sbaddress0 write with sbreadonaddr starts a read. The
               address holds sbasize bits; the bits above it read 0.
  sbdata       An sbdata0 write starts a write; an sbdata0 read returns the
               data and, with sbreadondata, then starts a read. An sbaddress or
               sbdata access while a bus access is outstanding or sbbusyerror
               is set is a busy response that sets sbbusyerror and leaves the
               register unchanged.
  bus access   Starts only while sberror is 0. An sbaccess above the beat width
               sets sberror 4 and an address not aligned to it sets 3, without
               a transaction. Otherwise one beat of 2**sbaccess bytes on the
               lanes the address selects; SLVERR or DECERR set sberror 2. A
               completed read loads sbdata with the beat shifted down to the
               address; a completed write loads it with the read-data lanes,
               which carry no contract. sbautoincrement advances the address
               by the size after every completion without an error response.
               With the bridge's lifecycle disable asserted the access
               completes as DECERR without reaching the port, and a read
               returns 0xBADCAB1E per word. An access launched while the
               bridge's bit of dtp_tb_if.j2a_dis_race is set, whose disable
               changes after its update, takes either path: the port's, when
               the port reports a transaction within the settle bound of the
               update, and the disabled path's otherwise; no scan of that
               bridge falls within those cycles.

The bridge reset, ``j2a_rst_n`` of dtp_tb_if, returns every bridge to its
reset state and drops the accesses in flight, whose ports reset with it; a
TAP reset leaves the bridges unchanged. Outside test mode the TCK side of
every bridge stays in reset for DTP_J2A_RESET_SYNC_TCK TCK edges after the
release, and in test mode it follows the reset. A capture on a TCK edge in
reset returns 0, and an update or a dmireset on one does nothing. Captures
and updates come from the TCK steps, so a DR scan of
any length counts: its update loads the captured value shifted by the bits
the scan shifted, and only those bits of its capture are compared. In the
build without the TAP, an external JTAG block clocks the bridges through
their DMI TDR ports instead, and the primary TAP clocks none: each rising
edge of the external TCK is a TCK cycle, a capture strobe on it a capture
compared on every bit, and an update strobe an update of the whole value.
At most one port captures on one edge. A DMI
operation is applied on the TCK cycle that leaves its Update-DR, and a bus
completion at the first update at least one TCK cycle after the port
handshake. A read or write update takes a settle bound: DTP_DMI_SETTLE_TCK
TCK cycles, times dtp_dmi_clock_scale of the ``tck_period_ns`` and the system
clock period of dtp_tb_if on its update cycle. A capture or update within
DTP_DMI_BUSY_TCK TCK cycles of the last read or write update finds that
operation in progress, and one the settle bound or more after it finds it
complete. Between the two the clock ratio decides, and the model keeps both
outcomes: a capture there expects either, and the bits its scan shifts out
must show which the bridge took. An update there is op 0, op 3 or a dmireset,
and leaves both outcomes open until the bridge's next capture, which comes
the settle bound or more after the operation's update and must show which.
The system clock stops while ``clk_stop`` of dtp_tb_if is set. An operation
whose update finds it stopped stays in progress until a TCK cycle finds it
running, and every TCK cycle that finds it stopped moves the operation's
completion to the settle bound after that cycle. No bus access is
outstanding while it is stopped. While a bus access
is outstanding only sbcs is read, unless the bridge's response hold for that
access is set, which keeps the access outstanding until the hold releases.
Such an sbcs read returns sbbusy 1 with sberror unchanged; when the port
completes the access within the settle bound of the read's
Update-DR, the Debug Module may have answered after the completion, so the
capture may instead return sbbusy 0 with the sberror of that response, and no
scan of the bridge falls between the busy and settle bounds of that read.
``DtpJtag2AxiScopeError`` reports a scan outside that scope.
Plain classes held by the JTAG2AXI reference models; no reporting. The SV-UVM
twin is ``dtp_jtag2axi_model``.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, replace
from enum import Enum

from ocah_axi_vip import OcahAxiItem, OcahAxiProtocol
from ocah_jtag_vip import OcahJtagEvent, OcahJtagScanItem, OcahJtagState

from .dtp_dmi_tdr_item import DtpDmiTdrItem
from .dtp_jtag2axi_status_item import DtpJtag2AxiStatusItem
from .dtp_jtag_ir_model import DtpJtagIrModel
from .dtp_types import (
    DMI_LEN,
    DTMCS_LEN,
    DTP_DMI_BUSY_TCK,
    DTP_DMI_SETTLE_TCK,
    DTP_EXPECTED_DTMCS,
    DTP_J2A_RESET_SYNC_TCK,
    JTAG2AXI_TARGETS,
    DtpDmiOp,
    DtpDmiStatus,
    DtpDmReg,
    DtpJtag2AxiTargetCfg,
    dtp_dmi_clock_scale,
    pack_dmi,
    pack_sbcs,
    unpack_dmi,
)

__all__ = [
    "DtpJ2aHolds",
    "DtpJ2aScanKind",
    "DtpJtag2AxiModel",
    "DtpJtag2AxiScopeError",
    "DtpJtag2AxiTracker",
    "strobe_lanes",
]

_AXI_RESP_SLVERR = 2
_DATA_BUSY = 0xB051_B051
_ERR_SLAVE_WORD = 0xBADC_AB1E
_DTMCS_DMIRESET_BIT = 16
_SBERROR_BUS = 2
_SBERROR_ALIGN = 3
_SBERROR_SIZE = 4
_SBCS_RESET_SBACCESS = 2
# Debug specification 0.13.2: hartinfo bits 31:24 and 19:17 read 0.
_HARTINFO_ZERO_FIELDS = 0xFF0E_0000
_WORD = 0xFFFF_FFFF
_DWORD = (1 << 64) - 1


class DtpJtag2AxiScopeError(RuntimeError):
    """A bridge scan outside the scope the module docstring states."""


class DtpJ2aScanKind(Enum):
    """Which JTAG2AXI register a DR scan addressed, from the active instruction."""

    NONE = "none"
    DTMCS = "dtmcs"
    DMI = "dmi"


_CLASSIFY: dict[int, tuple[DtpJ2aScanKind, DtpJtag2AxiTargetCfg]] = {
    **{int(t.dtmcs_instr): (DtpJ2aScanKind.DTMCS, t) for t in JTAG2AXI_TARGETS.values()},
    **{int(t.dmi_instr): (DtpJ2aScanKind.DMI, t) for t in JTAG2AXI_TARGETS.values()},
}
_SCAN_LEN = {DtpJ2aScanKind.DTMCS: DTMCS_LEN, DtpJ2aScanKind.DMI: DMI_LEN}


def _mask(width: int) -> int:
    return (1 << width) - 1


def strobe_lanes(strb: int) -> int:
    """The data bits of the byte lanes a strobe enables."""
    return sum(0xFF << (8 * lane) for lane in range(8) if (strb >> lane) & 0x1)


@dataclass(frozen=True)
class _Access:
    is_read: bool
    size: int
    offset: int


@dataclass(frozen=True)
class DtpJ2aHolds:
    """A bridge's response holds: ``b`` keeps write responses from it, ``r`` read responses."""

    b: bool = False
    r: bool = False

    def keep(self, access: _Access | None) -> bool:
        """Whether the hold of ``access``'s direction keeps it outstanding."""
        return access is not None and (self.r if access.is_read else self.b)


@dataclass(frozen=True)
class _Path:
    """Where an access may go: ``gated`` takes the disabled path, and ``race`` lets the
    access take either path."""

    gated: bool = False
    race: bool = False


@dataclass(frozen=True)
class _DmResponse:
    data: int = 0
    data_mask: int = 0
    busy: bool = False
    # An sbcs read with an access outstanding that no response hold keeps.
    racing: bool = False


@dataclass(frozen=True)
class _Dmi:
    """The DMI register fields a capture shows."""

    address: int
    data: int
    data_mask: int
    error: int

    def captured(self, kind: DtpJ2aScanKind) -> int:
        if kind is DtpJ2aScanKind.DTMCS:
            return DTP_EXPECTED_DTMCS | (self.error << 10)
        return pack_dmi(self.address, self.data, self.error)

    def known(self, kind: DtpJ2aScanKind) -> int:
        return _WORD if kind is DtpJ2aScanKind.DTMCS else pack_dmi(0x7F, self.data_mask, 0x3)


class _Op(Enum):
    """Where the read or write of the last update stands at a capture or update."""

    IDLE = "idle"
    IN_PROGRESS = "in progress"
    EITHER = "in progress or complete"


@dataclass
class _Bridge:
    # DMI TDR bridge.
    address: int = 0
    data: int = 0
    data_mask: int = _WORD
    # The other data a raced sbcs read may have returned, or None.
    data_alt: int | None = None
    error: int = int(DtpDmiStatus.SUCCESS)
    last_op_tck: int = 0
    op_read: bool = False
    # The settle bound of the read or write in progress, the TCK cycle from which it is
    # complete, and whether a TCK cycle since its update found the system clock running.
    settle_tck: int = DTP_DMI_SETTLE_TCK
    settle_by: int = 0
    clk_ran: bool = True
    # The Debug Module's response to the read or write in progress, applied when it returns.
    pending: _DmResponse | None = None
    # The DMI fields if the operation completed before an update between the busy and settle
    # bounds; the bridge's own fields hold the other outcome.
    done: _Dmi | None = None
    # A capture that may show either outcome: its value with the operation in progress and
    # complete, and the fields of the complete outcome.
    split: tuple[int, int, _Dmi] | None = None
    # Debug Module.
    dmactive: bool = False
    ndmreset: int = 0
    sbreadonaddr: int = 0
    sbaccess: int = _SBCS_RESET_SBACCESS
    sbautoincrement: int = 0
    sbreadondata: int = 0
    sbbusyerror: int = 0
    sberror: int = 0
    sbaddr: int = 0
    sbdata: int = 0
    sbdata_mask: int = _DWORD
    inflight: _Access | None = None
    # For an in-flight access that may take either path: the last TCK cycle a port
    # completion of it may be reported on, and its port transaction, held back until
    # the port reports one.
    either_deadline: int | None = None
    either_item: OcahAxiItem | None = None
    # Port completions not yet applied, each with the TCK cycle it was reported on.
    completed: deque[tuple[OcahAxiItem, int]] = field(default_factory=deque)

    @property
    def dmi(self) -> _Dmi:
        return _Dmi(self.address, self.data, self.data_mask, self.error)

    def load_dmi(self, dmi: _Dmi) -> None:
        self.address, self.data, self.data_mask, self.error = (
            dmi.address,
            dmi.data,
            dmi.data_mask,
            dmi.error,
        )

    def reset_dm(self) -> None:
        """The Debug Module's synchronous reset while dmactive is 0."""
        self.ndmreset = 0
        self.sbreadonaddr = 0
        self.sbaccess = _SBCS_RESET_SBACCESS
        self.sbautoincrement = 0
        self.sbreadondata = 0
        self.sbbusyerror = 0
        self.sberror = 0
        self.sbaddr = 0
        self.sbdata = 0
        self.sbdata_mask = _DWORD


class DtpJtag2AxiModel:
    """JTAG-visible state of the three bridges, from decoded scans and observed completions.

    ``negative`` leaves the status at 0 where a capture or update finds an
    operation in progress, so the captures that follow must disagree with the
    bridge.
    """

    def __init__(self, *, negative: bool = False) -> None:
        self.negative = negative
        self._bridges: dict[str, _Bridge] = {}
        self.reset()

    def reset(self) -> None:
        """Bridge reset: every bridge back to its reset state; accesses in flight are dropped."""
        self._bridges = {name: _Bridge() for name in JTAG2AXI_TARGETS}

    @staticmethod
    def classify(ir: int) -> tuple[DtpJ2aScanKind, DtpJtag2AxiTargetCfg | None]:
        """Which bridge register a DR scan under ``ir`` addresses."""
        return _CLASSIFY.get(ir, (DtpJ2aScanKind.NONE, None))

    def capture(
        self, target: DtpJtag2AxiTargetCfg, kind: DtpJ2aScanKind, tck: int
    ) -> tuple[int, int, int | None]:
        """The value a Capture-DR on TCK cycle ``tck`` loads, the mask of its known bits, and
        the other value it may load, or None: the value with the operation complete when it
        may be either, or the value after a raced sbcs read."""
        bridge = self._bridges[target.name]
        if bridge.split is not None:
            raise DtpJtag2AxiScopeError(
                f"{target.name}: capture before the last capture showed whether the DMI "
                "operation completed"
            )
        done, bridge.done = bridge.done, None
        op = self._op_state(target, bridge, tck, "capture")
        if done is not None and op is not _Op.IDLE:
            raise DtpJtag2AxiScopeError(
                f"{target.name}: capture {tck - bridge.last_op_tck} TCK after a DMI read or "
                f"write update, within its {bridge.settle_tck}-TCK settle bound, after an "
                "update that leaves its outcome open"
            )
        if op is _Op.EITHER:
            done = self._either(bridge)
        if (
            op is not _Op.IDLE
            and kind is DtpJ2aScanKind.DMI
            and bridge.op_read
            and not self.negative
        ):
            self._set_busy(bridge)
        now = bridge.dmi
        value, known = now.captured(kind), now.known(kind)
        if done is not None and done != now:
            complete = done.captured(kind)
            bridge.split = (value, complete, done)
            return value, known & done.known(kind), complete
        if kind is DtpJ2aScanKind.DTMCS or bridge.data_alt is None:
            return value, known, None
        return value, known, pack_dmi(bridge.address, bridge.data_alt, bridge.error)

    def settle(self, target: str, observed: int, mask: int) -> int | None:
        """The outcome a capture that may show either shows on the bits of ``mask``: the
        bridge takes it, and its captured value is returned. None after any other capture."""
        bridge = self._bridges[target]
        if bridge.split is None:
            return None
        in_progress, complete, done = bridge.split
        bridge.split = None
        if (in_progress ^ complete) & mask == 0:
            raise DtpJtag2AxiScopeError(
                f"{target}: capture whose shifted bits 0x{mask:x} cannot show whether the DMI "
                "operation completed"
            )
        if observed & mask != complete & mask:
            return in_progress
        bridge.load_dmi(done)
        bridge.pending = None
        return complete

    def update(
        self,
        target: DtpJtag2AxiTargetCfg,
        kind: DtpJ2aScanKind,
        value: int,
        known: int,
        tck: int,
        visible_ns: float,
        *,
        gated: bool,
        held: DtpJ2aHolds,
        settle_tck: int,
        clk_running: bool,
        race: bool = False,
    ) -> OcahAxiItem | None:
        """Update-DR of a DTMCS or DMI register on TCK cycle ``tck``; the bus transaction it
        launches, if any.

        ``value`` is the update stage's content and ``known`` the mask of its bits the model
        knows. ``visible_ns``: completions at or before it have reached the Debug Module.
        ``gated``: the bridge's lifecycle disable is asserted. ``held``: the bridge's
        response holds. ``settle_tck``: the settle bound of a read or write this update
        starts. ``clk_running``: the system clock runs on this cycle. ``race``: an access
        this update launches may take either path.
        """
        bridge = self._bridges[target.name]
        if bridge.split is not None or bridge.done is not None:
            raise DtpJtag2AxiScopeError(
                f"{target.name}: update before a capture showed whether the DMI operation completed"
            )
        if kind is DtpJ2aScanKind.DTMCS:
            self._require_known(target, known, 1 << _DTMCS_DMIRESET_BIT, "dmireset")
            if not (value >> _DTMCS_DMIRESET_BIT) & 0x1:
                return None
            address, data, op = bridge.address, bridge.data, int(DtpDmiOp.CLEAR)
            data_mask = bridge.data_mask
        else:
            self._require_known(target, known, 0x3, "op")
            address, data, op = unpack_dmi(value)
            data_mask = unpack_dmi(known)[1]
        op_state = self._op_state(target, bridge, tck, "update")
        if op_state is _Op.EITHER:
            loaded = None if kind is DtpJ2aScanKind.DTMCS else (address, data, data_mask)
            self._either_update(target, bridge, op, loaded)
        if op_state is not _Op.IDLE:
            if op == DtpDmiOp.CLEAR:
                bridge.error = int(DtpDmiStatus.SUCCESS)
            elif not self.negative:
                self._set_busy(bridge)
            return None
        self._apply_completions(target, bridge, visible_ns, tck)
        if bridge.either_deadline is not None:
            raise DtpJtag2AxiScopeError(
                f"{target.name}: update {tck - bridge.last_op_tck} TCK after an access that may "
                f"take either path, within its {bridge.settle_tck}-TCK settle bound"
            )
        if bridge.error != DtpDmiStatus.SUCCESS:
            if op == DtpDmiOp.CLEAR:
                bridge.error = int(DtpDmiStatus.SUCCESS)
            return None
        bridge.address, bridge.data, bridge.data_mask = address, data, data_mask
        bridge.data_alt = None
        if op not in (DtpDmiOp.READ, DtpDmiOp.WRITE):
            return None
        if op == DtpDmiOp.WRITE:
            self._require_known(target, data_mask, _WORD, "write data")
        bridge.last_op_tck = tck
        bridge.settle_tck = settle_tck
        bridge.settle_by = tck + settle_tck
        bridge.clk_ran = clk_running
        bridge.op_read = op == DtpDmiOp.READ
        path = _Path(gated, race)
        if bridge.op_read:
            bridge.pending, launched = self._dm_read(target, bridge, address, path, held)
        else:
            bridge.pending, launched = self._dm_write(target, bridge, address, data, path, held)
        return launched

    def complete(self, target: str, observed: OcahAxiItem, tck: int) -> OcahAxiItem | None:
        """A transaction observed on a bridge port on TCK cycle ``tck``, applied at a later
        update; the held-back transaction of an access that may take either path, when this
        completes it in time."""
        bridge = self._bridges[target]
        bridge.completed.append((observed, tck))
        if bridge.either_item is None or tck > (bridge.either_deadline or 0):
            return None
        predicted, bridge.either_item = bridge.either_item, None
        return predicted

    def clock_step(self, tck: int, *, running: bool) -> None:
        """TCK cycle ``tck`` finds the system clock ``running`` or stopped. A stopped cycle
        completes a read or write that reached its settle bound with the clock running, and
        moves the completion of every other read or write in progress to its settle bound
        after ``tck``."""
        for name, bridge in self._bridges.items():
            if not running and bridge.inflight is not None:
                raise DtpJtag2AxiScopeError(
                    f"{name}: system clock stopped with a bus access outstanding"
                )
            if bridge.pending is None:
                continue
            if running:
                bridge.clk_ran = True
            elif bridge.clk_ran and tck >= bridge.settle_by:
                self._complete(bridge)
            else:
                bridge.settle_by = max(bridge.settle_by, tck + bridge.settle_tck)

    # --- DMI operation -----------------------------------------------------------
    def _op_state(self, target: DtpJtag2AxiTargetCfg, bridge: _Bridge, tck: int, what: str) -> _Op:
        """Where the read or write of the last update stands on TCK cycle ``tck``.

        An operation found complete has its response applied first.
        """
        if bridge.pending is None:
            return _Op.IDLE
        elapsed = tck - bridge.last_op_tck
        if elapsed <= DTP_DMI_BUSY_TCK or not bridge.clk_ran:
            return _Op.IN_PROGRESS
        if tck < bridge.settle_by:
            if bridge.pending.racing or bridge.either_deadline is not None:
                raise DtpJtag2AxiScopeError(
                    f"{target.name}: {what} {elapsed} TCK after a DMI read or write update "
                    "whose response may race a bus access, between the "
                    f"{DTP_DMI_BUSY_TCK}-TCK busy and {bridge.settle_tck}-TCK settle bounds"
                )
            return _Op.EITHER
        self._complete(bridge)
        return _Op.IDLE

    def _either(self, bridge: _Bridge) -> _Dmi:
        """The DMI fields with the operation in progress complete; the bridge is unchanged."""
        in_progress, pending = bridge.dmi, bridge.pending
        self._complete(bridge)
        done = bridge.dmi
        bridge.load_dmi(in_progress)
        bridge.pending = pending
        return done

    def _either_update(
        self,
        target: DtpJtag2AxiTargetCfg,
        bridge: _Bridge,
        op: int,
        loaded: tuple[int, int, int] | None,
    ) -> None:
        """The complete outcome of an update between the busy and settle bounds, kept for the
        next capture. ``loaded`` is the address, data and data mask a DMI update loads, None
        for a dmireset. A read or write starts an operation only while the sticky status is
        0, so it is out of scope then; with a non-zero status the bridge ignores it."""
        if op in (DtpDmiOp.READ, DtpDmiOp.WRITE) and bridge.error == DtpDmiStatus.SUCCESS:
            raise DtpJtag2AxiScopeError(
                f"{target.name}: DMI read or write update between the {DTP_DMI_BUSY_TCK}-TCK busy "
                f"and {bridge.settle_tck}-TCK settle bounds of the last"
            )
        done = self._either(bridge)
        if done.error != DtpDmiStatus.SUCCESS or loaded is None:
            if op == DtpDmiOp.CLEAR:
                done = replace(done, error=int(DtpDmiStatus.SUCCESS))
        else:
            done = _Dmi(*loaded, done.error)
        bridge.done = done

    def _complete(self, bridge: _Bridge) -> None:
        """Apply the response of the operation in progress."""
        response, bridge.pending = bridge.pending, None
        if bridge.op_read:
            bridge.data, bridge.data_mask = (
                (_DATA_BUSY, _WORD) if response.busy else (response.data, response.data_mask)
            )
            bridge.data_alt = self._raced_sbcs(bridge, response)
        if response.busy:
            self._set_busy(bridge)

    @staticmethod
    def _raced_sbcs(bridge: _Bridge, response: _DmResponse) -> int | None:
        """The sbcs a raced read returns when the Debug Module answers after the completion the
        port reported within the read's settle bound of its Update-DR, or None without such
        a completion."""
        if not response.racing or not bridge.completed:
            return None
        observed, tck = bridge.completed[0]
        if tck > bridge.last_op_tck + bridge.settle_tck:
            return None
        sberror = _SBERROR_BUS if observed.resp >= _AXI_RESP_SLVERR else bridge.sberror
        return (response.data & ~pack_sbcs(sbbusy=1, sberror=0x7)) | pack_sbcs(sberror=sberror)

    @staticmethod
    def _set_busy(bridge: _Bridge) -> None:
        if bridge.error == DtpDmiStatus.SUCCESS:
            bridge.error = int(DtpDmiStatus.BUSY)

    @staticmethod
    def _require_known(target: DtpJtag2AxiTargetCfg, known: int, bits: int, field: str) -> None:
        if known & bits != bits:
            raise DtpJtag2AxiScopeError(
                f"{target.name}: Update-DR {field} comes from captured bits without a contract"
            )

    # --- Debug Module ------------------------------------------------------------
    def _sbcs(self, target: DtpJtag2AxiTargetCfg, bridge: _Bridge) -> int:
        if not bridge.dmactive:
            return pack_sbcs(sbaccess=_SBCS_RESET_SBACCESS)
        return pack_sbcs(
            sbversion=1,
            sbbusyerror=bridge.sbbusyerror,
            sbbusy=int(bridge.inflight is not None),
            sbreadonaddr=bridge.sbreadonaddr,
            sbaccess=bridge.sbaccess,
            sbautoincrement=bridge.sbautoincrement,
            sbreadondata=bridge.sbreadondata,
            sberror=bridge.sberror,
            sbasize=target.addr_width,
            sbaccess64=int(target.data_width >= 64),
            sbaccess32=1,
            sbaccess16=1,
            sbaccess8=1,
        )

    @staticmethod
    def _require_held(
        target: DtpJtag2AxiTargetCfg, bridge: _Bridge, held: DtpJ2aHolds, what: str
    ) -> None:
        """An outstanding access may complete before a DMI access reaches the Debug Module
        unless a response hold keeps it outstanding."""
        if bridge.inflight is not None and not held.keep(bridge.inflight):
            raise DtpJtag2AxiScopeError(f"{target.name}: {what} while a bus access is outstanding")

    def _sba_register(
        self, target: DtpJtag2AxiTargetCfg, bridge: _Bridge, address: int, held: DtpJ2aHolds
    ) -> _DmResponse | None:
        """The busy response of an sbaddress or sbdata access, or None when it proceeds."""
        self._require_held(target, bridge, held, f"Debug Module register 0x{address:02x} accessed")
        if bridge.inflight is not None or bridge.sbbusyerror:
            bridge.sbbusyerror = 1
            return _DmResponse(busy=True)
        return None

    def _dm_read(
        self,
        target: DtpJtag2AxiTargetCfg,
        bridge: _Bridge,
        address: int,
        path: _Path,
        held: DtpJ2aHolds,
    ) -> tuple[_DmResponse, OcahAxiItem | None]:
        if address == DtpDmReg.DMCONTROL:
            return _DmResponse(int(bridge.dmactive) | (bridge.ndmreset << 1), 0x3), None
        if address == DtpDmReg.HARTINFO:
            return _DmResponse(0, _HARTINFO_ZERO_FIELDS), None
        if address == DtpDmReg.SBCS:
            racing = (
                bridge.dmactive and bridge.inflight is not None and not held.keep(bridge.inflight)
            )
            return _DmResponse(self._sbcs(target, bridge), _WORD, racing=racing), None
        if address in (DtpDmReg.SBADDRESS0, DtpDmReg.SBADDRESS1):
            self._require_held(target, bridge, held, "sbaddress read")
            shift = 0 if address == DtpDmReg.SBADDRESS0 else 32
            return _DmResponse((bridge.sbaddr >> shift) & _WORD, _WORD), None
        if address in (DtpDmReg.SBDATA0, DtpDmReg.SBDATA1):
            busy = self._sba_register(target, bridge, address, held)
            if busy is not None:
                return busy, None
            if address == DtpDmReg.SBDATA1 and target.data_width < 64:
                # sbdata1 exists only with 64-bit data, and an absent register reads 0.
                return _DmResponse(0, _WORD), None
            shift = 0 if address == DtpDmReg.SBDATA0 else 32
            response = _DmResponse(
                (bridge.sbdata >> shift) & _WORD, (bridge.sbdata_mask >> shift) & _WORD
            )
            launched = None
            if address == DtpDmReg.SBDATA0 and bridge.sbreadondata and not bridge.sberror:
                launched = self._launch(target, bridge, is_read=True, path=path)
            return response, launched
        return _DmResponse(), None

    def _dm_write(
        self,
        target: DtpJtag2AxiTargetCfg,
        bridge: _Bridge,
        address: int,
        data: int,
        path: _Path,
        held: DtpJ2aHolds,
    ) -> tuple[_DmResponse, OcahAxiItem | None]:
        if address == DtpDmReg.DMCONTROL:
            bridge.ndmreset = (data >> 1) & 0x1 if bridge.dmactive else 0
            bridge.dmactive = bool(data & 0x1)
            if not bridge.dmactive:
                bridge.reset_dm()
            return _DmResponse(), None
        if address == DtpDmReg.SBCS:
            self._require_held(target, bridge, held, "sbcs written")
            if bridge.inflight is not None:
                bridge.sbbusyerror = 1
                return _DmResponse(busy=True), None
            if bridge.dmactive:
                written = {
                    "sbreadonaddr": (data >> 20) & 0x1,
                    "sbaccess": (data >> 17) & 0x7,
                    "sbautoincrement": (data >> 16) & 0x1,
                    "sbreadondata": (data >> 15) & 0x1,
                }
                for name, value in written.items():
                    setattr(bridge, name, value)
                if (data >> 22) & 0x1:
                    bridge.sbbusyerror = 0
                if (data >> 12) & 0x7:
                    bridge.sberror = 0
            return _DmResponse(), None
        if address not in (
            DtpDmReg.SBADDRESS0,
            DtpDmReg.SBADDRESS1,
            DtpDmReg.SBDATA0,
            DtpDmReg.SBDATA1,
        ):
            return _DmResponse(), None
        busy = self._sba_register(target, bridge, address, held)
        if busy is not None:
            return busy, None
        launched = None
        if address in (DtpDmReg.SBADDRESS0, DtpDmReg.SBADDRESS1):
            if bridge.dmactive:
                shift = 0 if address == DtpDmReg.SBADDRESS0 else 32
                sbaddr = (bridge.sbaddr & ~(_WORD << shift)) | (data << shift)
                bridge.sbaddr = sbaddr & _mask(target.addr_width)
                if address == DtpDmReg.SBADDRESS0 and bridge.sbreadonaddr and not bridge.sberror:
                    launched = self._launch(target, bridge, is_read=True, path=path)
            return _DmResponse(), launched
        shift = 0 if address == DtpDmReg.SBDATA0 else 32
        if bridge.dmactive:
            sbdata = (bridge.sbdata & ~(_WORD << shift)) | (data << shift)
            bridge.sbdata = sbdata & _mask(max(target.data_width, 32))
            bridge.sbdata_mask |= _WORD << shift
            if address == DtpDmReg.SBDATA0 and not bridge.sberror:
                launched = self._launch(target, bridge, is_read=False, path=path)
        return _DmResponse(), launched

    # --- system bus access -------------------------------------------------------
    def _launch(
        self, target: DtpJtag2AxiTargetCfg, bridge: _Bridge, *, is_read: bool, path: _Path
    ) -> OcahAxiItem | None:
        size = bridge.sbaccess
        # The alignment error takes precedence over the size error.
        if bridge.sbaddr & _mask(size):
            bridge.sberror = _SBERROR_ALIGN
            return None
        if size > target.data_size:
            bridge.sberror = _SBERROR_SIZE
            return None
        offset = bridge.sbaddr & (target.beat_bytes - 1)
        access = _Access(is_read, size, offset)
        if path.gated and not path.race:
            self._finish_gated(target, bridge, access)
            return None
        lanes = _mask(1 << size) << offset
        written = strobe_lanes(lanes)
        if not is_read and (bridge.sbdata_mask << (8 * offset)) & written != written:
            raise DtpJtag2AxiScopeError(
                f"{target.name}: bus write of sbdata bits without a contract"
            )
        bus_data = (bridge.sbdata << (8 * offset)) & _mask(target.data_width)
        protocol = OcahAxiProtocol.AXI4 if target.bus_type == 0 else OcahAxiProtocol.AXI4_LITE
        bridge.inflight = access
        item = OcahAxiItem(
            protocol=protocol,
            direction="read" if is_read else "write",
            address=bridge.sbaddr,
            size=size,
            data_words=() if is_read else (bus_data,),
            strobes=() if is_read else (lanes,),
        )
        if not path.race:
            return item
        bridge.either_deadline = bridge.last_op_tck + bridge.settle_tck
        bridge.either_item = item
        return None

    @staticmethod
    def _err_slave_beat(target: DtpJtag2AxiTargetCfg) -> int:
        return sum(_ERR_SLAVE_WORD << (32 * w) for w in range(target.data_width // 32))

    def _finish_gated(self, target: DtpJtag2AxiTargetCfg, bridge: _Bridge, access: _Access) -> None:
        """Complete ``access`` on the disabled path: DECERR with the error slave's beat."""
        self._finish(target, bridge, access, resp_error=True, rdata=self._err_slave_beat(target))

    def _finish(
        self,
        target: DtpJtag2AxiTargetCfg,
        bridge: _Bridge,
        access: _Access,
        *,
        resp_error: bool,
        rdata: int,
    ) -> None:
        bridge.inflight = None
        if not bridge.dmactive:
            return
        if resp_error:
            bridge.sberror = _SBERROR_BUS
        bridge.sbdata = (rdata >> (8 * access.offset)) & _mask(target.data_width)
        bridge.sbdata_mask = _mask(target.data_width) if access.is_read else 0
        if bridge.sbautoincrement and not resp_error:
            bridge.sbaddr = (bridge.sbaddr + (1 << access.size)) & _mask(target.addr_width)

    def _apply_completions(
        self, target: DtpJtag2AxiTargetCfg, bridge: _Bridge, visible_ns: float, tck: int
    ) -> None:
        if bridge.either_deadline is not None and tck >= bridge.either_deadline:
            # The port reported no transaction in time, so the access took the disabled path.
            if bridge.either_item is not None and bridge.inflight is not None:
                self._finish_gated(target, bridge, bridge.inflight)
            bridge.either_deadline, bridge.either_item = None, None
        while bridge.completed and (bridge.completed[0][0].end_time_ns or 0) <= visible_ns:
            observed, _ = bridge.completed.popleft()
            # A transaction nothing launched: the scoreboard reports it as unpredicted.
            if bridge.inflight is None:
                continue
            self._finish(
                target,
                bridge,
                bridge.inflight,
                resp_error=observed.resp >= _AXI_RESP_SLVERR,
                rdata=observed.first_data if observed.is_read else 0,
            )


# A bridge register capture: target, kind, value, known bits, and the other value it may load:
# the complete outcome, or the value after a raced sbcs read.
_Captured = tuple[DtpJtag2AxiTargetCfg, DtpJ2aScanKind, int, int, int | None]


class DtpJtag2AxiTracker:
    """The scan, TCK-event and port streams applied to one ``DtpJtag2AxiModel``.

    Shared by the two JTAG2AXI reference models. A bridge register captures on
    the TCK cycle that leaves Capture-DR and updates on the one that leaves
    Update-DR, whatever the scan shifted in between, and the transaction an
    update launches is returned from ``on_event`` with the bridge's name. Each
    reconstructed scan of a bridge register yields its expected capture on the
    bits it shifted out when the PTAP 3DCR select is clear, and a capture that may
    show the operation in progress or complete takes the outcome those bits show.
    The debug disable and the response holds of the bridge are read from the TB
    interface on the update cycle, and so are the bridge's bit of ``j2a_dis_race``
    and the two clock periods the settle bound scales with. ``clk_stop`` is read
    on every TCK cycle.
    A port transaction that completes an access which may take either path is
    returned from ``on_axi`` with the bridge's name. The bridge reset and its
    release come from ``j2a_rst_n``, its assertion counter and ``test_en``, read on
    every TCK edge, TRST asserted or not. In the build without the TAP,
    ``on_port_edge`` takes the edges of the external TCK on the DMI TDR ports
    instead, and ``on_event`` clocks no bridge.
    """

    def __init__(self, tb_if, *, negative: bool = False) -> None:
        self.tb_if = tb_if
        self.ir = DtpJtagIrModel()
        self.bridges = DtpJtag2AxiModel(negative=negative)
        self._target_by_source: dict[str, str] = {}
        self._j2a_rst_seen = 0
        # TCK edges the bridges' TCK side has left in reset after its release.
        self._tck_reset_edges = 0
        self._tck = 0
        self._prev_step_ns = 0.0
        # The bridge register captured in the DR scan in progress.
        self._captured: _Captured | None = None
        # (bits, tdi) the scan in progress has shifted so far.
        self._shifted = (0, 0)

    def bind_port(self, target: str, source: str) -> None:
        """Name the monitor whose items carry a bridge's transactions."""
        self._target_by_source[source] = target

    def on_scan(self, item: OcahJtagScanItem) -> DtpJtag2AxiStatusItem:
        """One reconstructed scan; its expected capture, or no contract."""
        expected = DtpJtag2AxiStatusItem(compare=False, time_ns=item.end_time_ns)
        self._sync_reset()
        if item.is_ir:
            self.ir.on_ir_scan(item)
            return expected
        self.ir.on_dr_scan(item)
        if self._captured is None:
            return expected
        target, kind, value, known, alternate = self._captured
        self._shifted = (item.bit_count, item.tdi_value)
        if not self.ir.ptap_select_clear():
            return expected
        mask = known & _mask(min(item.bit_count, _SCAN_LEN[kind]))
        taken = self.bridges.settle(target.name, item.tdo_value, mask)
        if taken is not None:
            self._captured = (target, kind, taken, known, None)
        return DtpJtag2AxiStatusItem(
            target=target.name,
            kind=kind.value,
            expected=value,
            alternate=alternate,
            mask=mask,
            context=f"{target.name} {kind.name} bits={item.bit_count} tdi=0x{item.tdi_value:x}",
            time_ns=item.end_time_ns,
        )

    def on_event(self, item: OcahJtagEvent) -> tuple[str, OcahAxiItem] | None:
        """One TCK event; the bridge and transaction an update on it launches, if any."""
        if not self.tb_if.has_tap():
            return None
        self._sync_reset()
        launched = None
        in_reset = item.kind == "STEP" and self._tck_side_in_reset()
        if item.kind == "STEP" and item.trst_n:
            self._tck += 1
            self.bridges.clock_step(self._tck, running=self._clk_running())
            state = self.ir.tap_state()
            if state is OcahJtagState.CAPTURE_DR:
                self._capture()
            elif state is OcahJtagState.UPDATE_DR and self._captured is not None:
                if in_reset:
                    self._captured = None
                else:
                    launched = self._update()
            self._prev_step_ns = item.time_ns or 0.0
        self.ir.on_event(item, tlr_rst_bypassed=self.tb_if.tlr_rst_bypassed())
        if self.ir.take_tap_reset():
            self._captured = None
        return launched

    def on_port_edge(
        self, item: DtpDmiTdrItem
    ) -> tuple[DtpJtag2AxiStatusItem, list[tuple[str, OcahAxiItem]]]:
        """One rising edge of the external TCK on the DMI TDR ports: its expected capture,
        or no contract, and the bridges and transactions that its updates launch."""
        captures = [name for name, port in item.ports.items() if port.capture]
        if len(captures) > 1:
            raise DtpJtag2AxiScopeError(
                f"{len(captures)} capture strobes on one TCK edge: {item.describe()}"
            )
        self._sync_reset()
        in_reset = self._tck_side_in_reset()
        self._tck += 1
        self.bridges.clock_step(self._tck, running=self._clk_running())
        expected = DtpJtag2AxiStatusItem(compare=False, time_ns=item.time_ns)
        launched = []
        for name, port in item.ports.items():
            target = JTAG2AXI_TARGETS[name]
            if port.capture:
                expected = self._port_capture(target, port.rsp, item.time_ns)
            if port.update and not in_reset:
                update = self._apply_update(target, DtpJ2aScanKind.DMI, port.tdr, _mask(DMI_LEN))
                if update is not None:
                    launched.append(update)
        self._prev_step_ns = item.time_ns
        return expected, launched

    def _port_capture(
        self, target: DtpJtag2AxiTargetCfg, observed: int | None, time_ns: float
    ) -> DtpJtag2AxiStatusItem:
        """A DMI capture on the port: its expected value. An ``observed`` value with no X or
        Z bit shows the outcome when the capture can show either."""
        value, known, alternate = self.bridges.capture(target, DtpJ2aScanKind.DMI, self._tck)
        mask = known & _mask(DMI_LEN)
        if observed is not None:
            self.bridges.settle(target.name, observed, mask)
        return DtpJtag2AxiStatusItem(
            target=target.name,
            kind=DtpJ2aScanKind.DMI.value,
            expected=value,
            alternate=alternate,
            mask=mask,
            context=f"{target.name} DMI port capture",
            time_ns=time_ns,
        )

    def _capture(self) -> None:
        self._captured = None
        self._shifted = (0, 0)
        if not self.ir.ir_known():
            return
        kind, target = self.bridges.classify(self.ir.ir())
        if target is None:
            return
        value, known, alternate = self.bridges.capture(target, kind, self._tck)
        self._captured = (target, kind, value, known, alternate)

    def _update(self) -> tuple[str, OcahAxiItem] | None:
        """The update stage loads the shift register: the captured value moved down by the
        bits shifted, with the shifted TDI above it."""
        target, kind, captured, known, alternate = self._captured
        self._captured = None
        if alternate is not None:
            known &= ~(captured ^ alternate)
        width = _SCAN_LEN[kind]
        bits, tdi = self._shifted
        if bits >= width:
            value, known = (tdi >> (bits - width)) & _mask(width), _mask(width)
        else:
            value = ((captured >> bits) | (tdi << (width - bits))) & _mask(width)
            known = ((known >> bits) | (_mask(bits) << (width - bits))) & _mask(width)
        return self._apply_update(target, kind, value, known)

    def _apply_update(
        self, target: DtpJtag2AxiTargetCfg, kind: DtpJ2aScanKind, value: int, known: int
    ) -> tuple[str, OcahAxiItem] | None:
        """An update of ``value`` on this TCK cycle, with the debug disable, the response
        holds and the disable race of the bridge that dtp_tb_if holds now."""
        holds = DtpJ2aHolds(
            b=bool((self.tb_if.sample("j2a_b_hold") >> target.reset_arm_bit) & 0x1),
            r=bool((self.tb_if.sample("j2a_r_hold") >> target.reset_arm_bit) & 0x1),
        )
        access = self.bridges.update(
            target,
            kind,
            value,
            known,
            self._tck,
            self._prev_step_ns,
            gated=bool(self.tb_if.dbg_field(target.dbg_disable_bit)),
            held=holds,
            settle_tck=self._settle_tck(),
            clk_running=self._clk_running(),
            race=bool((self.tb_if.sample("j2a_dis_race") >> target.reset_arm_bit) & 0x1),
        )
        return None if access is None else (target.name, access)

    def _settle_tck(self) -> int:
        """The settle bound of a DMI read or write at the two clock periods dtp_tb_if holds."""
        tck_period_ns = self.tb_if.sample("tck_period_ns")
        if tck_period_ns == 0:
            raise RuntimeError("dtp_tb_if.tck_period_ns is 0: the base test publishes it")
        return DTP_DMI_SETTLE_TCK * dtp_dmi_clock_scale(tck_period_ns, self.tb_if.clk_period_ns)

    def _clk_running(self) -> bool:
        return not self.tb_if.sample("clk_stop")

    def on_axi(self, item: OcahAxiItem) -> tuple[str, OcahAxiItem] | None:
        """One transaction a bridge port completed; the bridge and the transaction it was
        predicted as, when it completes an access that may take either path."""
        target = self._target_by_source.get(item.source)
        if target is None:
            raise RuntimeError(f"AXI item from unbound port `{item.source}`")
        predicted = self.bridges.complete(target, item, self._tck)
        return None if predicted is None else (target, predicted)

    def _sync_reset(self) -> None:
        """Power-on reset resets the TAP; the bridge reset resets every bridge."""
        self.ir.sync_power_on_reset(self.tb_if.sample("por_assert_count"))
        if self.ir.take_tap_reset():
            self._captured = None
        j2a_rst = self.tb_if.sample("j2a_rst_assert_count")
        if j2a_rst != self._j2a_rst_seen:
            self._j2a_rst_seen = j2a_rst
            self.bridges.reset()

    def _tck_side_in_reset(self) -> bool:
        """Whether the bridges' TCK side is in reset on this TCK edge."""
        if not self.tb_if.sample("j2a_rst_n"):
            self._tck_reset_edges = 0 if self.tb_if.sample("test_en") else DTP_J2A_RESET_SYNC_TCK
            return True
        if self._tck_reset_edges:
            self._tck_reset_edges -= 1
            return True
        return False
