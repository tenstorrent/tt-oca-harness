# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 Tenstorrent USA, Inc.
"""JTAG chain length with the SMC and SEP debug TAPs in the chain, SEP=1 wrapper.

Every scan of this sequence is a length measurement. The word shifted in is a
16-bit signature followed by the value each chain cell has to hold after the
scan; TDO returns the captured chain first and the signature after it, so the
bit offset at which the signature comes back is the number of cells between
TDI and TDO. The offset has to be the length the documents give for the chain
the scan runs through, and the signature may appear at that offset only. A
scan that is shorter, longer, stuck or routed around a segment fails here.

TDO is watched on every TCK rising edge of every scan. The JTAG driver reads
an X or Z on TDO as 0, so a watcher beside it counts the bits each scan shifts
and fails the scan if TDO was unresolved on any of them, or if the count is
not the scan's width.

The expected chain is laid out from the documents, TDI first:

* ``hw/ip/jtag/jtag_ptap/doc/architecture.adoc``: the instruction register is
  6 bits and captures ``6'b000001``; BYPASS is 1 bit and captures 0; IDCODE is
  32 bits; the PTAP 3DCR under TAP_3DCR is 2 bits. While the 3DCR select bit
  is set the STAP chain follows the PTAP register on every IR and DR scan, and
  ZERO_LENGTH_BYPASS "behaves exactly as BYPASS". The select bit "takes effect
  at Update-DR of the scan that writes it", so that scan covers the 3DCR alone.
* ``hw/ip/jtag/jtag_stap/doc/architecture.adoc``: "a STAP adds one bit to the
  chain while its SIB is closed and four bits while it is open", the three
  extra bits being its 3DCR (TMS-Hold, Select, Config-Hold) ahead of the SIB;
  "While the STAP is selected, the downstream TAP's scan path is also in the
  chain, between the STAP's scan input and the SIB". A 3DCR "retain[s] its
  configuration across scan operations", so a captured 3DCR reads what was
  written. "The 3DCR resets to TMS-Hold 1 with Select 0 at power-on, on TRST,
  and on Test-Logic-Reset while Config-Hold is 0", so an open 3DCR that was
  not written captures 0b100 and a deselected STAP's TAP is held in
  Test-Logic-Reset. "The scan that selects a parked STAP must go from
  Update-DR directly to Run-Test/Idle"; every scan here does.
* ``hw/sys/dtp/doc/jtag.adoc`` "STAP Secondary Scan Path" and
  ``doc/integrator/src/smu-dtp.adoc`` "STAP Scan Chain Topology": PTAP, I/O
  STAP, SMC debug STAP, SEP debug STAP, extra STAPs, return.
  ``doc/integrator/src/smu-composition.adoc`` sets ``JTAG_NUM_EXTRA_STAPS`` to
  1, so the SMU chain carries four STAPs.
* ``hw/sys/smc/doc/cpu.adoc`` "Debug Transport Module": the SMC debug TAP has a
  5-bit instruction register that resets to IDCODE; IDCODE (0x01) and dtmcs
  (0x10) are 32 bits, dmi (0x11) is ``abits`` + 34 bits with ``abits`` 7, and
  an instruction not listed selects the 1-bit bypass register.
* ``hw/sys/sep/doc/cpu.adoc`` "Debug": the SEP debug STAP reaches the VeeR EL2
  core's JTAG TAP. No document in this repository gives that TAP's register
  lengths. They come from the external VeeR EL2 Programmer's Reference Manual
  linked from ``hw/sys/sep/doc/cpu.adoc``: a 5-bit instruction register,
  IDCODE 0x01 and DTMCS 0x10 of 32 bits, DMI 0x11 of 41 bits, BYPASS 0x1F of
  1 bit.
* IEEE 1149.1: an instruction register captures ``01`` in its two least
  significant bits, bit 0 of an identification register is 1, and a bypass
  register captures 0. The PTAP page states the same for its BYPASS; for the
  two debug TAPs' bypass registers the standard is the only source.

Captured values are compared where a document gives the value: the PTAP IR
capture, the PTAP IDCODE, a bypass register's 0, the two IEEE 1149.1 bits
above, and a STAP 3DCR, which reads back what was written. The 3DCR compare
is a read-back of this leaf's own writes and of the documented reset value:
it sees 0b100 (TMS-Hold 1, the reset value) and, on the extra STAP, 0b000. A
3DCR with Select set is never captured,
because the scan that sets Select closes that STAP's SIB. No document gives
the value a STAP SIB or the PTAP 3DCR captures, bits 31 to 1 of either debug
TAP's IDCODE, or the upper three bits of a debug TAP's IR capture; dtmcs and
dmi content is out of scope. Those captures are logged on an ``OBS`` line per
scan and are not graded.

Steps:

S0  The lifecycle posture leaves every debug path open (TEST_DEV image), so no
    STAP is gated by ``dbg_disable``.
S1  PTAP alone, 3DCR select clear: IR 6, BYPASS 1, IDCODE 32, TAP_3DCR 2.
S2  Select set, every SIB closed: four SIB bits join every IR and DR scan.
    BYPASS and ZERO_LENGTH_BYPASS are 5, IDCODE 36, IR 10, TAP_3DCR 6.
S3  Each STAP's SIB opened alone, then all four: three bits per open SIB on IR
    and DR scans, and each open 3DCR captures its reset value 0b100. TMS-Hold
    of the extra STAP's 3DCR is then written to 0, captured as 0b000 on the next
    scan and written back to 1, so the 3DCR capture check has seen both values.
S4  SEP debug STAP selected: the SEP TAP's 5-bit IR joins the IR scan (15) and
    its IDCODE, bypass, dtmcs and dmi registers join the DR scan.
S5  SMC debug STAP selected as well, the full chain: IR 20; DR with both TAPs
    in bypass 7, both in IDCODE 69, both in dmi 87, and 100 with the PTAP in
    IDCODE too. The step ends with the SMC TAP in dmi (41 bits).
S6  TRST alone, from Run-Test/Idle with TMS held low: no TCK edge of the step
    sees TMS high, so the five-TMS-high path to Test-Logic-Reset is not taken
    and only the reset pin can return the chain to its reset state. The PTAP
    is alone again (IR 6, BYPASS 1); with the select set again the STAP
    chain is its four SIB bits with no TAP in it (BYPASS 5), so both STAPs
    lost their Select. Every SIB was already closed before the TRST, so the
    step does not show the reset closing a SIB.
S7  SMC debug STAP selected alone: the first scan finds its 32-bit reset
    register where S5 left the 41-bit dmi, then IR 15 and the TAP's four
    registers. After S6 the SMC TAP is reset twice over, by TRST and by the
    Test-Logic-Reset its deselected STAP parks it in (TMS-Hold 1); the leaf
    does not separate the two.

Not claimed: the content of dtmcs or dmi, a debug-module access, the I/O and
extra STAP hosts selected (``smu_dtp_scan_chain_boundary_test``), the SEP
reset-vector register, a disabled STAP's length (``JTAG_*_ENABLE=0`` builds),
ZERO_LENGTH_BYPASS with the select clear, the SEP debug TAP's instruction
after the S6 TRST (the SEP STAP is not selected again), a reset through TMS.
"""

from __future__ import annotations

from dataclasses import dataclass

import cocotb
from cocotb.triggers import ClockCycles, RisingEdge
from ocah_jtag_vip import OcahJtagMasterSequence, OcahJtagState

from seq_lib.smu_boundary_regs import SMU_SEP_STAP_ORDER
from seq_lib.smu_compose_helpers import sample
from seq_lib.smu_jtag_helpers import (
    DTP_DEFAULT_IDCODE,
    DTP_IR_WIDTH,
    PTAP_3DCR_WIDTH,
    STAP_3DCR_WIDTH,
    dtp_ir_opcode,
    make_smu_jtag_tap,
    ptap_3dcr_value,
    stap_3dcr_payload,
)
from seq_lib.smu_lifecycle_table import (
    LC_STATE_PRESENSE,
    lc_raw_from_shadow_preload,
    lc_state_name,
    posture,
)

# hw/ip/jtag/jtag_ptap/doc/architecture.adoc: PTAP register lengths by instruction.
PTAP_IR_CAPTURE = 0b000001
PTAP_IDCODE = dtp_ir_opcode("IDCODE")
PTAP_BYPASS = dtp_ir_opcode("BYPASS_3F")
PTAP_TAP_3DCR = dtp_ir_opcode("TAP_3DCR")
PTAP_ZLB = dtp_ir_opcode("ZERO_LENGTH_BYPASS")
IDCODE_WIDTH = 32
BYPASS_WIDTH = 1
PTAP_DR_WIDTH = {
    PTAP_IDCODE: IDCODE_WIDTH,
    PTAP_BYPASS: BYPASS_WIDTH,
    PTAP_TAP_3DCR: PTAP_3DCR_WIDTH,
    # Only scanned here while the 3DCR select bit is set, where it is BYPASS.
    PTAP_ZLB: BYPASS_WIDTH,
}
PTAP_NAME = {
    PTAP_IDCODE: "IDCODE",
    PTAP_BYPASS: "BYPASS",
    PTAP_TAP_3DCR: "TAP_3DCR",
    PTAP_ZLB: "ZERO_LENGTH_BYPASS",
}

# hw/sys/smc/doc/cpu.adoc "Debug Transport Module" for the SMC TAP; for the SEP
# TAP the external VeeR EL2 Programmer's Reference Manual linked from
# hw/sys/sep/doc/cpu.adoc (no in-tree document gives its lengths). Both carry
# the RISC-V debug transport registers.
DBG_TAP_IR_WIDTH = 5
DBG_TAP_IDCODE = 0x01
DBG_TAP_DTMCS = 0x10
DBG_TAP_DMI = 0x11
DBG_TAP_BYPASS = 0x1F
DMI_ABITS = 7
DBG_TAP_DR_WIDTH = {
    DBG_TAP_IDCODE: IDCODE_WIDTH,
    DBG_TAP_DTMCS: 32,
    DBG_TAP_DMI: DMI_ABITS + 34,
    DBG_TAP_BYPASS: BYPASS_WIDTH,
}
DBG_TAP_NAME = {
    DBG_TAP_IDCODE: "IDCODE",
    DBG_TAP_DTMCS: "dtmcs",
    DBG_TAP_DMI: "dmi",
    DBG_TAP_BYPASS: "bypass",
}
# IEEE 1149.1: Capture-IR loads 01 into the two least significant IR bits,
# bit 0 of a device identification register is 1, and a bypass register
# captures 0.
IR_CAPTURE_LSB_MASK = 0b11
IR_CAPTURE_LSBS = 0b01
IDCODE_MARKER_BIT = 1

# The STAPs whose downstream TAP this leaf puts in the chain.
DEBUG_STAPS = ("sep", "smc")

# Signature that leads every scan. Sixteen bits with no shorter period, so its
# offset in the returned word is unambiguous.
SIGNATURE = 0xB2E5
SIGNATURE_WIDTH = 16
SIGNATURE_MASK = (1 << SIGNATURE_WIDTH) - 1

POSTURE_SETTLE_POLLS = 500
POSTURE_FOLLOW_CYCLES = 200
SELECT_IDLE_TCKS = 2
RESET_IDLE_TCKS = 8
TRST_LOW_TCKS = 4
# hw/ip/jtag/jtag_stap/doc/architecture.adoc "STAP 3DCR fields": TMS-Hold resets to 1.
STAP_TMS_HOLD_RESET = 1
SHIFT_STATES = (OcahJtagState.SHIFT_IR, OcahJtagState.SHIFT_DR)


@dataclass(frozen=True)
class Segment:
    """One documented stretch of the scan chain and the value it keeps."""

    name: str
    width: int
    hold: int = 0


def chain_length(segments: list[Segment]) -> int:
    return sum(seg.width for seg in segments)


def compose_scan(segments: list[Segment]) -> tuple[int, int]:
    """The scan word for a chain, TDI-nearest segment first: (value, width).

    The signature is shifted first and the hold values behind it, so after
    ``width`` shifts the signature has left through TDO and each cell holds
    its segment's value.
    """
    hold = 0
    for seg in segments:
        hold = (hold << seg.width) | (seg.hold & ((1 << seg.width) - 1))
    return (hold << SIGNATURE_WIDTH) | SIGNATURE, chain_length(segments) + SIGNATURE_WIDTH


def signature_offsets(captured: int, width: int) -> list[int]:
    """Every bit offset of a ``width``-bit capture at which the signature sits."""
    return [
        offset
        for offset in range(width - SIGNATURE_WIDTH + 1)
        if (captured >> offset) & SIGNATURE_MASK == SIGNATURE
    ]


def split_capture(captured: int, segments: list[Segment]) -> dict[str, int]:
    """Each segment's captured value; the TDO-nearest segment left first."""
    out: dict[str, int] = {}
    shift = 0
    for seg in reversed(segments):
        out[seg.name] = (captured >> shift) & ((1 << seg.width) - 1)
        shift += seg.width
    return out


class SmuDtpJtagChainLengthSeq:
    """Measure every IR and DR scan against the documented chain."""

    #: Evidence tokens logged once every scan of the matching steps has held.
    EVIDENCE = (
        "SMU_JTAG_CHAIN_PTAP_LEN_OK",
        "SMU_JTAG_CHAIN_SIB_LEN_OK",
        "SMU_JTAG_CHAIN_SEP_TAP_LEN_OK",
        "SMU_JTAG_CHAIN_FULL_LEN_OK",
        "SMU_JTAG_CHAIN_TRST_LEN_OK",
        "SMU_JTAG_CHAIN_SMC_TAP_LEN_OK",
    )

    def __init__(self, test) -> None:
        self.test = test
        self.dut = cocotb.top
        self.log = test.logger
        self.jtag: OcahJtagMasterSequence | None = None
        self.scans = 0
        self.measured: dict[str, tuple[str, int]] = {}
        # Filled by _watch_tdo: TDO per shifted bit, and TCK edges with TMS high.
        self.shift_bits = 0
        self.tdo_unresolved: list[tuple[int, str]] = []
        self.tdo_bits_checked = 0
        self.tms_high_edges = 0
        self._reset_model()
        test.declare_evidence(*self.EVIDENCE)

    # ---- the documented chain ------------------------------------------------------------

    def _reset_model(self) -> None:
        """Chain state after TRST: PTAP in IDCODE, select clear, STAPs closed and deselected."""
        self.ptap_ir = PTAP_IDCODE
        self.ptap_select = 0
        self.sib = dict.fromkeys(SMU_SEP_STAP_ORDER, 0)
        self.stap_sel = dict.fromkeys(SMU_SEP_STAP_ORDER, 0)
        self.tms_hold = dict.fromkeys(SMU_SEP_STAP_ORDER, STAP_TMS_HOLD_RESET)
        self.tap_ir = dict.fromkeys(SMU_SEP_STAP_ORDER, DBG_TAP_IDCODE)

    def _stap_segments(self, kind: str, tap_ir: dict[str, int]) -> list[Segment]:
        """The STAP chain, TDI first: per STAP its TAP, its open 3DCR, its SIB."""
        if not self.ptap_select:
            return []
        segs: list[Segment] = []
        for stap in SMU_SEP_STAP_ORDER:
            if self.stap_sel[stap]:
                if kind == "IR":
                    segs.append(Segment(f"{stap}.tap_ir", DBG_TAP_IR_WIDTH, tap_ir[stap]))
                else:
                    segs.append(Segment(f"{stap}.tap_dr", DBG_TAP_DR_WIDTH[self.tap_ir[stap]]))
            if self.sib[stap]:
                payload = stap_3dcr_payload(
                    config_hold=0, stap_sel=self.stap_sel[stap], tms_hold=self.tms_hold[stap]
                )
                segs.append(Segment(f"{stap}.3dcr", STAP_3DCR_WIDTH, payload))
            segs.append(Segment(f"{stap}.sib", 1, self.sib[stap]))
        return segs

    # ---- one measured scan ---------------------------------------------------------------

    async def _watch_tdo(self) -> None:
        """Look at TDO on every TCK rising edge taken in Shift-IR or Shift-DR.

        The driver samples TDO in the TCK-low phase before the edge and moves
        its tracked state after the cycle, so at the rising edge the tracked
        state is still the one the edge is taken in and TDO is the bit the
        driver has just read. The driver turns X and Z into 0; this does not.
        """
        while True:
            await RisingEdge(self.dut.jtag_tck)
            tms = self.dut.jtag_tms.value
            if not tms.is_resolvable or int(tms):
                self.tms_high_edges += 1
            if self.jtag.tap.get_current_state() in SHIFT_STATES:
                self.shift_bits += 1
                tdo = self.dut.jtag_tdo.value
                if not tdo.is_resolvable:
                    self.tdo_unresolved.append((self.shift_bits, str(tdo)))

    async def _measure(self, kind: str, label: str, segments: list[Segment]) -> dict[str, int]:
        value, width = compose_scan(segments)
        want = chain_length(segments)
        self.shift_bits = 0
        self.tdo_unresolved = []
        if kind == "IR":
            captured = await self.jtag.shift_ir(value, width=width, back_to_rti=True)
        else:
            captured = await self.jtag.shift_dr(value, width, back_to_rti=True)
        assert self.shift_bits == width, (
            f"{kind} scan '{label}': the TDO watcher saw {self.shift_bits} shifted bits of a "
            f"{width}-bit scan, so TDO was not looked at on every bit"
        )
        assert not self.tdo_unresolved, (
            f"{kind} scan '{label}': X/Z on jtag_tdo at shifted bit(s) "
            f"{self.tdo_unresolved[:8]} of {width} (bit 1 is the first one out)"
        )
        self.tdo_bits_checked += width
        self.scans += 1
        got = signature_offsets(int(captured), width)
        layout = " ".join(f"{seg.name}:{seg.width}" for seg in segments)
        self.log.info(
            "CHAIN %d %s %s want_len=%d signature_at=%s in=0x%x out=0x%x [%s]",
            self.scans,
            kind,
            label,
            want,
            got,
            value,
            int(captured),
            layout,
        )
        assert got == [want], (
            f"{kind} scan '{label}': the documented chain [{layout}] is {want} bits, but the "
            f"signature 0x{SIGNATURE:04x} came back at offset(s) {got} of the {width}-bit scan "
            f"(out=0x{int(captured):x}); an empty list means the chain is longer than documented "
            f"or TDO does not return TDI"
        )
        assert label not in self.measured, f"scan label '{label}' used twice"
        self.measured[label] = (kind, want)
        return split_capture(int(captured) & ((1 << want) - 1), segments)

    async def _ir(self, label: str, ptap_ir: int, tap_ir: dict[str, int] | None = None) -> None:
        """Instruction scan: load ``ptap_ir`` and each selected debug TAP's instruction."""
        new_tap_ir = dict(self.tap_ir)
        new_tap_ir.update(tap_ir or {})
        segments = [Segment("ptap.ir", DTP_IR_WIDTH, ptap_ir)]
        segments += self._stap_segments("IR", new_tap_ir)
        parts = await self._measure("IR", label, segments)
        assert parts["ptap.ir"] == PTAP_IR_CAPTURE, (
            f"IR scan '{label}': PTAP IR captured 0b{parts['ptap.ir']:06b}, "
            f"want 0b{PTAP_IR_CAPTURE:06b}"
        )
        for stap in SMU_SEP_STAP_ORDER:
            if self.ptap_select and self.stap_sel[stap]:
                got = parts[f"{stap}.tap_ir"]
                assert got & IR_CAPTURE_LSB_MASK == IR_CAPTURE_LSBS, (
                    f"IR scan '{label}': the {stap} debug TAP IR captured 0b{got:05b}; "
                    f"IEEE 1149.1 puts 01 in its two least significant bits"
                )
                self.tap_ir[stap] = new_tap_ir[stap]
        graded = {"ptap.ir"} | self._check_open_3dcrs(label, parts)
        self._log_ungraded("IR", label, parts, graded)
        self.ptap_ir = ptap_ir

    async def _dr(
        self,
        label: str,
        *,
        ptap_select: int | None = None,
        sib: dict[str, int] | None = None,
        select: str | None = None,
        tms_hold: dict[str, int] | None = None,
    ) -> None:
        """Data scan under the loaded instructions.

        ``ptap_select`` writes the PTAP 3DCR select bit, ``sib`` writes SIB
        enables, ``select`` writes Select and TMS-Hold of that STAP's open
        3DCR and closes its SIB, ``tms_hold`` writes TMS-Hold of an open,
        deselected STAP's 3DCR; every other cell keeps its value.
        """
        new_ptap_select = self.ptap_select if ptap_select is None else ptap_select
        ptap_hold = 0
        if self.ptap_ir == PTAP_TAP_3DCR:
            ptap_hold = ptap_3dcr_value(config_hold=0, select=new_ptap_select)
        else:
            assert ptap_select is None, "the PTAP select is written under TAP_3DCR only"
        segments = [
            Segment(f"ptap.{PTAP_NAME[self.ptap_ir]}", PTAP_DR_WIDTH[self.ptap_ir], ptap_hold)
        ]
        segments += self._stap_segments("DR", self.tap_ir)
        new_sib = dict(self.sib)
        new_sib.update(sib or {})
        if select is not None:
            assert self.sib[select], f"the {select} STAP 3DCR is not in the chain"
            new_sib[select] = 0
        new_tms_hold = dict(self.tms_hold)
        for stap, value in (tms_hold or {}).items():
            assert self.sib[stap] and not self.stap_sel[stap], (
                f"TMS-Hold of the {stap} STAP is written through its open 3DCR while deselected"
            )
            new_tms_hold[stap] = value
        written: list[Segment] = []
        for seg in segments:
            stap, _, field = seg.name.partition(".")
            if field == "sib":
                seg = Segment(seg.name, 1, new_sib[stap])
            elif field == "3dcr" and stap == select:
                seg = Segment(
                    seg.name,
                    STAP_3DCR_WIDTH,
                    stap_3dcr_payload(config_hold=0, stap_sel=1, tms_hold=1),
                )
            elif field == "3dcr" and stap in (tms_hold or {}):
                seg = Segment(
                    seg.name,
                    STAP_3DCR_WIDTH,
                    stap_3dcr_payload(config_hold=0, stap_sel=0, tms_hold=new_tms_hold[stap]),
                )
            written.append(seg)
        parts = await self._measure("DR", label, written)

        graded: set[str] = set()
        if self.ptap_ir == PTAP_IDCODE:
            graded.add("ptap.IDCODE")
            assert parts["ptap.IDCODE"] == DTP_DEFAULT_IDCODE, (
                f"DR scan '{label}': PTAP IDCODE 0x{parts['ptap.IDCODE']:08x}, "
                f"want 0x{DTP_DEFAULT_IDCODE:08x}"
            )
        if self.ptap_ir in (PTAP_BYPASS, PTAP_ZLB):
            name = f"ptap.{PTAP_NAME[self.ptap_ir]}"
            assert parts[name] == 0, f"DR scan '{label}': {name} captured {parts[name]}, want 0"
            graded.add(name)
        for stap in SMU_SEP_STAP_ORDER:
            if not (self.ptap_select and self.stap_sel[stap]):
                continue
            got = parts[f"{stap}.tap_dr"]
            if self.tap_ir[stap] == DBG_TAP_IDCODE:
                assert got & 1 == IDCODE_MARKER_BIT, (
                    f"DR scan '{label}': the {stap} debug TAP IDCODE reads 0x{got:08x}; "
                    f"bit 0 of an identification register is 1"
                )
            if self.tap_ir[stap] == DBG_TAP_BYPASS:
                assert got == 0, (
                    f"DR scan '{label}': the {stap} debug TAP bypass captured {got}, want 0"
                )
                graded.add(f"{stap}.tap_dr")
        graded |= self._check_open_3dcrs(label, parts)
        self._log_ungraded("DR", label, parts, graded)

        self.ptap_select = new_ptap_select
        self.sib = new_sib
        self.tms_hold = new_tms_hold
        if select is not None:
            self.stap_sel[select] = 1
            self.tms_hold[select] = 1
            # The selected TAP sees the PTAP's TMS from here; idle TCKs put both
            # in Run-Test/Idle together before the next scan.
            await self._idle(SELECT_IDLE_TCKS)
        if ptap_select is not None:
            await self._idle(SELECT_IDLE_TCKS)

    def _log_ungraded(self, kind: str, label: str, parts: dict[str, int], graded: set[str]) -> None:
        """Log the captures no document gives a value for; nothing here is compared.

        A debug TAP's IR capture and IDCODE are listed in full although their
        IEEE 1149.1 bits are compared, since the remaining bits are not.
        """
        rest = [f"{name}=0x{value:x}" for name, value in parts.items() if name not in graded]
        if rest:
            self.log.info("OBS %s '%s' captured, not graded: %s", kind, label, " ".join(rest))

    def _check_open_3dcrs(self, label: str, parts: dict[str, int]) -> set[str]:
        """An open 3DCR captures the configuration it holds; returns the names compared.

        The expected value is what this leaf wrote, or the reset value: a
        read-back, not an independent value. Select is 0 in every 3DCR
        captured here, since the scan that sets it closes the SIB.
        """
        compared: set[str] = set()
        if not self.ptap_select:
            return compared
        for stap in SMU_SEP_STAP_ORDER:
            if self.sib[stap]:
                want = stap_3dcr_payload(
                    config_hold=0, stap_sel=self.stap_sel[stap], tms_hold=self.tms_hold[stap]
                )
                got = parts[f"{stap}.3dcr"]
                assert got == want, (
                    f"scan '{label}': the {stap} STAP 3DCR captured 0b{got:03b}, want 0b{want:03b}"
                )
                compared.add(f"{stap}.3dcr")
        return compared

    async def _idle(self, tcks: int) -> None:
        for _ in range(tcks):
            await self.jtag.step_tms(0)

    def _need(self, label: str, kind: str, length: int) -> None:
        """A step's scan ran, and the layout sized it as the documents state.

        The callers write ``length`` out as the documents' numbers (6-bit PTAP
        IR, four SIBs, three 3DCR bits, 5-bit debug TAP IR, 32, 41 and 1-bit
        registers), apart from the layout code, so a layout that drops or
        resizes a segment cannot agree with itself.
        """
        got = self.measured.get(label)
        assert got == (kind, length), (
            f"scan '{label}': the step states a {length}-bit {kind} chain, the layout the "
            f"scan was sized from gives {got}"
        )

    def _evidence(self, token: str, summary: str) -> None:
        self.log.info("CHK-%s: PASS (%s)", token[: -len("_OK")].replace("_", "-"), summary)
        self.log.info("EVIDENCE: %s", token)
        self.log.info("EVIDENCE:%s", token)
        self.log.info("EVIDENCE:CHK-%s", token)
        self.log.info("EVIDENCE: CHK-%s", token)

    # ---- steps ---------------------------------------------------------------------------

    async def _require_debug_open(self) -> None:
        """No STAP may be gated: the entry's lifecycle image leaves every debug path open."""
        preload = cocotb.plusargs.get("sep_shadow_reg_preload")
        assert preload is not None, (
            "+sep_shadow_reg_preload is required: it names the lifecycle state under test"
        )
        state = lc_state_name(lc_raw_from_shadow_preload(str(preload)))
        want = posture(state)
        assert want.all_open, (
            f"the entry's shadow image encodes {state}, whose posture keeps debug disabled; "
            f"the debug STAPs cannot be selected under it"
        )
        for _ in range(POSTURE_SETTLE_POLLS):
            lc_state = sample(self.dut.smc_lc_state_in_o, "smc_lc_state_in_o")
            if lc_state != LC_STATE_PRESENSE:
                break
            await ClockCycles(self.dut.clk_smu_i, 10)
        else:
            raise AssertionError(
                "lc_state never left its pre-sense value; the eFuse image was not applied"
            )
        await ClockCycles(self.dut.clk_smu_i, POSTURE_FOLLOW_CYCLES)
        lc_state = sample(self.dut.smc_lc_state_in_o, "smc_lc_state_in_o")
        dbg_disable = sample(self.dut.lcc_dbg_disable_o, "lcc_dbg_disable_o")
        assert lc_state == want.lc_state, (
            f"lc_state 0x{lc_state:02x}, want 0x{want.lc_state:02x} for {state}"
        )
        assert dbg_disable == 0, (
            f"dbg_disable 0x{dbg_disable:04x} under {state}; every debug path has to be open"
        )
        self.log.info(
            "OBS lifecycle posture %s: lc_state=0x%02x dbg_disable=0x%04x",
            state,
            lc_state,
            dbg_disable,
        )

    async def _tap_reset(self) -> None:
        """Bench reset before the first scan: TRST and TMS high together."""
        await self.jtag.reset_to_tlr()
        await self.jtag.goto_state(OcahJtagState.RUN_TEST_IDLE)
        await self._idle(RESET_IDLE_TCKS)
        self._reset_model()

    async def _trst_alone(self) -> None:
        """TRST from Run-Test/Idle with TMS low on every TCK edge of the step."""
        state = self.jtag.tap.get_current_state()
        assert state == OcahJtagState.RUN_TEST_IDLE, (
            f"TRST is asserted from Run-Test/Idle, the driver is in {state}"
        )
        await self._idle(1)
        edges = self.tms_high_edges
        await self.jtag.assert_trst(tck_cycles=TRST_LOW_TCKS, tms=0)
        await self.jtag.release_trst(tck_cycles=RESET_IDLE_TCKS, tms=0)
        seen = self.tms_high_edges - edges
        assert seen == 0, (
            f"{seen} TCK edge(s) saw TMS high across the TRST step; the reset would not be "
            f"the pin's alone"
        )
        state = self.jtag.tap.get_current_state()
        assert state == OcahJtagState.RUN_TEST_IDLE, (
            f"after TRST with TMS low the driver tracks {state}, want Run-Test/Idle"
        )
        self.log.info(
            "OBS TRST alone: %d TCKs asserted and %d after release, TMS high on 0 edges",
            TRST_LOW_TCKS,
            RESET_IDLE_TCKS,
        )
        self._reset_model()

    async def _ptap_alone(self, prefix: str) -> None:
        await self._ir(f"{prefix} IR", PTAP_BYPASS)
        await self._dr(f"{prefix} BYPASS")
        self._need(f"{prefix} IR", "IR", 6)
        self._need(f"{prefix} BYPASS", "DR", 1)

    async def _set_ptap_select(self, prefix: str) -> None:
        await self._ir(f"{prefix} TAP_3DCR IR", PTAP_TAP_3DCR)
        await self._dr(f"{prefix} TAP_3DCR select write", ptap_select=1)
        self._need(f"{prefix} TAP_3DCR select write", "DR", 2)

    async def _select_stap(self, stap: str, prefix: str) -> None:
        """Open the STAP's SIB, then write Select with the SIB closing again."""
        if self.ptap_ir != PTAP_TAP_3DCR:
            await self._ir(f"{prefix} TAP_3DCR IR", PTAP_TAP_3DCR)
        await self._dr(f"{prefix} open {stap} SIB", sib={stap: 1})
        await self._dr(f"{prefix} select {stap} STAP", select=stap)

    async def _debug_tap_registers(self, stap: str, prefix: str, others: int) -> None:
        """One selected debug TAP: its IR and each of its registers behind PTAP BYPASS.

        The first scan runs before any instruction reaches the TAP, still under
        TAP_3DCR, so the register in the chain is the one the TAP resets to.
        ``others`` is the bit count the rest of the chain adds to a DR scan
        under PTAP BYPASS: the bypass bit and the four SIBs.
        """
        await self._dr(f"{prefix} {stap} IDCODE after reset")
        self._need(f"{prefix} {stap} IDCODE after reset", "DR", 2 + 4 + 32)
        for instr in (DBG_TAP_BYPASS, DBG_TAP_DTMCS, DBG_TAP_DMI, DBG_TAP_IDCODE):
            name = DBG_TAP_NAME[instr]
            await self._ir(f"{prefix} IR {stap} {name}", PTAP_BYPASS, {stap: instr})
            await self._dr(f"{prefix} {stap} {name}")
            self._need(f"{prefix} IR {stap} {name}", "IR", 6 + 4 + 5)
            self._need(f"{prefix} {stap} {name}", "DR", others + DBG_TAP_DR_WIDTH[instr])

    async def run(self) -> None:
        self.log.info("=" * 70)
        self.log.info("TEST: JTAG chain length with the SMC and SEP debug TAPs in the chain")
        self.log.info("=" * 70)
        assert set(DEBUG_STAPS) <= set(SMU_SEP_STAP_ORDER) and len(SMU_SEP_STAP_ORDER) == 4, (
            f"this leaf is written for the four-STAP SMU chain, got {SMU_SEP_STAP_ORDER}"
        )
        await self._require_debug_open()
        self.jtag = OcahJtagMasterSequence(
            make_smu_jtag_tap(self.dut, self.test.cfg.jtag_period_ns)
        )
        cocotb.start_soon(self._watch_tdo())
        await self._tap_reset()

        # S1: PTAP alone.
        await self._dr("S1 IDCODE after reset")
        await self._ptap_alone("S1")
        await self._ir("S1 IDCODE IR", PTAP_IDCODE)
        await self._dr("S1 IDCODE")
        await self._ir("S1 TAP_3DCR IR", PTAP_TAP_3DCR)
        await self._dr("S1 TAP_3DCR")
        self._need("S1 IDCODE after reset", "DR", 32)
        self._need("S1 IDCODE", "DR", 32)
        self._need("S1 TAP_3DCR", "DR", 2)
        self._evidence("SMU_JTAG_CHAIN_PTAP_LEN_OK", "IR 6, BYPASS 1, IDCODE 32, TAP_3DCR 2")

        # S2: the STAP chain joins, every SIB closed.
        await self._set_ptap_select("S2")
        await self._dr("S2 TAP_3DCR")
        await self._ir("S2 BYPASS IR", PTAP_BYPASS)
        await self._dr("S2 BYPASS")
        await self._ir("S2 ZERO_LENGTH_BYPASS IR", PTAP_ZLB)
        await self._dr("S2 ZERO_LENGTH_BYPASS")
        await self._ir("S2 IDCODE IR", PTAP_IDCODE)
        await self._dr("S2 IDCODE")
        self._need("S2 TAP_3DCR", "DR", 2 + 4)
        self._need("S2 BYPASS IR", "IR", 6 + 4)
        self._need("S2 BYPASS", "DR", 1 + 4)
        self._need("S2 ZERO_LENGTH_BYPASS", "DR", 1 + 4)
        self._need("S2 IDCODE", "DR", 32 + 4)

        # S3: three more bits per open SIB.
        await self._ir("S3 TAP_3DCR IR", PTAP_TAP_3DCR)
        for stap in SMU_SEP_STAP_ORDER:
            await self._dr(f"S3 open {stap} SIB", sib={stap: 1})
            await self._dr(f"S3 {stap} SIB open")
            await self._ir(f"S3 IR {stap} SIB open", PTAP_TAP_3DCR)
            await self._dr(f"S3 close {stap} SIB", sib={stap: 0})
            self._need(f"S3 open {stap} SIB", "DR", 2 + 4)
            self._need(f"S3 {stap} SIB open", "DR", 2 + 4 + 3)
            self._need(f"S3 IR {stap} SIB open", "IR", 6 + 4 + 3)
            self._need(f"S3 close {stap} SIB", "DR", 2 + 4 + 3)
        await self._dr("S3 open every SIB", sib=dict.fromkeys(SMU_SEP_STAP_ORDER, 1))
        await self._dr("S3 every SIB open")
        await self._ir("S3 IR every SIB open", PTAP_TAP_3DCR)
        await self._dr("S3 write extra0 TMS-Hold 0", tms_hold={"extra0": 0})
        await self._dr("S3 extra0 TMS-Hold reads 0")
        await self._dr("S3 write extra0 TMS-Hold 1", tms_hold={"extra0": 1})
        self._need("S3 extra0 TMS-Hold reads 0", "DR", 2 + 4 + 12)
        await self._dr("S3 close every SIB", sib=dict.fromkeys(SMU_SEP_STAP_ORDER, 0))
        await self._dr("S3 every SIB closed")
        self._need("S3 every SIB open", "DR", 2 + 4 + 12)
        self._need("S3 IR every SIB open", "IR", 6 + 4 + 12)
        self._need("S3 every SIB closed", "DR", 2 + 4)
        self._evidence(
            "SMU_JTAG_CHAIN_SIB_LEN_OK",
            "four SIB bits on IR and DR scans with the select set, three more per open SIB",
        )

        # S4: the SEP debug TAP in the chain.
        await self._select_stap("sep", "S4")
        self._need("S4 open sep SIB", "DR", 2 + 4)
        self._need("S4 select sep STAP", "DR", 2 + 4 + 3)
        await self._debug_tap_registers("sep", "S4", 1 + 4)
        self._evidence(
            "SMU_JTAG_CHAIN_SEP_TAP_LEN_OK",
            "SEP debug TAP selected: IR 15; DR 5 plus IDCODE 32, bypass 1, dtmcs 32, dmi 41",
        )

        # S5: the SMC debug TAP as well; the full chain.
        await self._select_stap("smc", "S5")
        self._need("S5 open smc SIB", "DR", 2 + 4 + 32)
        self._need("S5 select smc STAP", "DR", 2 + 4 + 3 + 32)
        await self._dr("S5 smc IDCODE after reset")
        self._need("S5 smc IDCODE after reset", "DR", 2 + 4 + 32 + 32)
        both = (
            ("bypass", DBG_TAP_BYPASS, 1 + 4 + 1 + 1),
            ("IDCODE", DBG_TAP_IDCODE, 1 + 4 + 32 + 32),
            ("dmi", DBG_TAP_DMI, 1 + 4 + 41 + 41),
        )
        for name, instr, length in both:
            await self._ir(f"S5 IR both {name}", PTAP_BYPASS, {"smc": instr, "sep": instr})
            await self._dr(f"S5 both {name}")
            self._need(f"S5 IR both {name}", "IR", 6 + 4 + 5 + 5)
            self._need(f"S5 both {name}", "DR", length)
        await self._ir(
            "S5 IR all IDCODE", PTAP_IDCODE, {"smc": DBG_TAP_IDCODE, "sep": DBG_TAP_IDCODE}
        )
        await self._dr("S5 all IDCODE")
        await self._ir(
            "S5 IR smc dtmcs sep bypass",
            PTAP_BYPASS,
            {"smc": DBG_TAP_DTMCS, "sep": DBG_TAP_BYPASS},
        )
        await self._dr("S5 smc dtmcs sep bypass")
        # Leaves the SMC TAP in its 41-bit dmi, so S7 can tell a TAP that S6
        # reset (32-bit IDCODE) from one that kept its instruction.
        await self._ir(
            "S5 IR smc dmi sep dtmcs",
            PTAP_BYPASS,
            {"smc": DBG_TAP_DMI, "sep": DBG_TAP_DTMCS},
        )
        await self._dr("S5 smc dmi sep dtmcs")
        self._need("S5 all IDCODE", "DR", 32 + 4 + 32 + 32)
        self._need("S5 smc dtmcs sep bypass", "DR", 1 + 4 + 32 + 1)
        self._need("S5 smc dmi sep dtmcs", "DR", 1 + 4 + 41 + 32)
        self._evidence(
            "SMU_JTAG_CHAIN_FULL_LEN_OK",
            "SMC and SEP debug TAPs selected: IR 20; DR 7 in bypass, 69 in IDCODE, 87 in dmi, "
            "100 with the PTAP in IDCODE",
        )

        # S6: TRST alone takes the STAP chain and both TAPs out again. The SIBs
        # were closed before it; what the reset is seen to clear is the PTAP
        # select and both STAP Selects.
        await self._trst_alone()
        await self._ptap_alone("S6")
        await self._set_ptap_select("S6")
        await self._ir("S6 select set BYPASS IR", PTAP_BYPASS)
        await self._dr("S6 select set BYPASS")
        self._need("S6 select set BYPASS IR", "IR", 6 + 4)
        self._need("S6 select set BYPASS", "DR", 1 + 4)
        self._evidence(
            "SMU_JTAG_CHAIN_TRST_LEN_OK",
            "after TRST with TMS low: IR 6 and BYPASS 1, then IR 10 and BYPASS 5 with the "
            "select set again",
        )

        # S7: the SMC debug TAP alone.
        await self._select_stap("smc", "S7")
        self._need("S7 open smc SIB", "DR", 2 + 4)
        self._need("S7 select smc STAP", "DR", 2 + 4 + 3)
        await self._debug_tap_registers("smc", "S7", 1 + 4)
        self._evidence(
            "SMU_JTAG_CHAIN_SMC_TAP_LEN_OK",
            "SMC debug TAP selected: IR 15; DR 5 plus IDCODE 32, bypass 1, dtmcs 32, dmi 41",
        )
        self.log.info(
            "CHAIN scans measured: %d, TDO resolved on each of %d shifted bits",
            self.scans,
            self.tdo_bits_checked,
        )
